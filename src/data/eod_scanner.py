"""Scheduled and manual StrategyPulse EOD entry point."""
import argparse
import errno
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import uuid4

import requests

from src.data.paths import ROOT, UNIVERSE_PATH
from src.finance.alert_ns import WINDOW, run_scan
from src.data.eod_evidence import CROSS_SOURCE, MARKET_CLOSED, collected_after_close, read_audit, verify_pairs
from src.data.eod_storage import (ConcurrentChange, check_scan, check_windows, copy_rows, index_dates, index_row,
                         open_db, prior_result,
                         publish, reconcile_reference, require)
from src.finance.pvrm_rm import INDEX, calculate, save_index
from src.data.scan import collect_neo, collect_ssi, load_vn100
from src.neo_api.sources import (NEO, VN, SourceError, get_json, neo_headers, normalize_stock,
                     normalize_candles, ssi_headers, ssi_history, stamp, stock_rows, trading_date)
from src.data.storage import APP_ID, connect, save_neo, save_ssi

SLOTS = tuple(time(hour, minute) for hour, minute in ((15, 15), (15, 30), (15, 45), (16, 0), (16, 30)))
EFFECTIVE = date.fromisoformat(json.loads((UNIVERSE_PATH).read_text())["effective_date"])
NETWORK_CODES = {"PROXY_ERROR", "TRANSPORT_ERROR", "TIMEOUT"}
PENDING_CODES = {"STALE_TRADING_DATE", "MISSING_OR_DUPLICATE_STOCK"}


class Retry(ValueError):
    pass


class Busy(Exception):
    pass


@contextmanager
def exclusive(path):
    # OS releases the lock if the process crashes. Keep the file in place.
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise Busy from None
            raise
        yield


def log(runtime, status, target=None, **details):
    entry = dict(time=datetime.now(VN).isoformat(timespec="seconds"), status=status,
                 target_date=target.isoformat() if target else None, **details)
    line = json.dumps(entry, ensure_ascii=True)
    with (runtime / "events.jsonl").open("a", encoding="utf8") as stream:
        stream.write(line + "\n")
    print(line, flush=True)


def scheduled_attempt(runtime, day, now, *, resume=False):
    """Collapse late/missed triggers into the latest due retry slot."""
    if day != now.date() or now.weekday() >= 5 or now.time() < SLOTS[0]:
        return None, False
    slot = max(candidate for candidate in SLOTS if candidate <= now.time()).isoformat(timespec="minutes")
    path = runtime / "events.jsonl"
    if path.exists():
        with path.open(encoding="utf8") as stream:
            for line in stream:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue  # A torn final log line after power loss can be retried.
                if (entry.get("target_date") == day.isoformat() and entry.get("slot")
                        and (entry.get("status") == "FAILED"
                             or (entry.get("slot") == slot and not resume))):
                    return slot, False
    return slot, True


def source_failure(code, http, provider):
    code = (code or "UNKNOWN").removeprefix("AUTH_")
    stopped = re.fullmatch(r"STOPPED_AFTER_HTTP_(\d+)", code)
    if stopped:
        http = int(stopped[1])
    message = f"{provider}: {code}" + (f" HTTP={http}" if http else "")
    if code in NETWORK_CODES | PENDING_CODES or http == 429 or (http and 500 <= http <= 599):
        raise Retry(message)
    raise ValueError(message)


def neo_date(session, symbol, target):
    headers = neo_headers(session)
    rows = stock_rows(get_json(session, NEO + "/stock/stockDetail", headers=headers, params={
        "marketCode": "HOSE", "symbols": symbol, "stockType": "ST", "pageNo": 1, "pageSize": 1,
    }))
    raw, _, issue = normalize_stock(rows, symbol, "HOSE", target)
    if issue and issue not in ("STALE_TRADING_DATE", "FUTURE_TRADING_DATE"):
        source_failure(issue, 200, "NEO")
    return trading_date(raw.get("tradingDate")), headers


def verify_neo(staged, scan_id):
    rows = staged.execute("""
        SELECT symbol,error_code,http_status,normalized FROM neo_observations WHERE scan_id=?
    """, (scan_id,)).fetchall()
    require(len(rows) == 101, "NEO observations below 100 stocks plus marketStatus")
    market = next((json.loads(raw) for symbol, _, _, raw in rows if not symbol), {})
    is_live_pre = market == {"marketCode": "HOSE", "marketStatus": "PRE"}
    issues = [(code, http, symbol) for symbol, code, http, raw in rows if code]
    # Configuration/data errors take priority over temporary errors in another batch.
    pending = []
    for code, http, symbol in issues:
        try:
            source_failure(code, http, f"NEO {symbol or 'HOSE'}")
        except Retry as exc:
            pending.append(str(exc))
        except ValueError as exc:
            if not is_live_pre:
                raise
            pending.append(str(exc))
    if pending:
        raise Retry("; ".join(pending))
    # VPBankS documents C as the closed market session.
    if market.get("marketCode") != "HOSE" or market.get("marketStatus") not in {"C", "PRE"}:
        raise Retry("NEO marketStatus has not confirmed HOSE closed (C)")
    missing = [symbol for symbol, _, _, raw in rows if symbol and json.loads(raw).get("volume") is None]
    if missing:
        raise Retry(f"NEO volume missing: {missing}")
    return market["marketStatus"]


def save_verification(staged, scan_id, bars, provenance):
    now = stamp()
    with staged:
        staged.execute("INSERT INTO neo_observations VALUES "
                       "(?,'eodVerification','','STRATEGYPULSE',?,?,NULL,?,?,NULL)",
                       (scan_id, now, now, json.dumps(bars), json.dumps(provenance)))


def finalize(main, staged, backup, day, scan_id, symbols):
    with closing(sqlite3.connect(backup)) as destination:
        main.backup(destination)
        require(destination.execute("PRAGMA quick_check").fetchall() == [("ok",)], "invalid backup")
        require(not destination.execute("PRAGMA foreign_key_check").fetchone(), "invalid backup foreign keys")
    with closing(open_db(backup, "ro")) as verified:
        reconcile_reference(verified, staged, day, set(symbols))
        run_scan(staged, scan_id)
        calculate(staged, scan_id)
        result = publish(main, verified, staged, day, scan_id)
    return dict(result, backup=str(backup))


def daily_bar(session, headers, symbol, day):
    received = []
    bars = ssi_history(session, symbol, day, day, headers=headers, observe_rows=received.extend)
    if len(received) != 1 or len(bars) != 1 or bars[0]["date"] != day.isoformat():
        raise Retry(f"SSI {symbol}: expected one daily bar for {day}")
    return bars[0]


def verify_live_pre(staged, scan_id, session, target, symbols, index_close):
    try:
        requested = staged.execute("""SELECT requested_at FROM neo_observations
            WHERE scan_id=? AND endpoint='marketStatus'""", (scan_id,)).fetchone()[0]
        collected_after_close(requested, target)
        neo = {}
        for symbol, raw, stamp_at in staged.execute("""SELECT symbol,raw_market,requested_at
            FROM neo_observations WHERE scan_id=? AND endpoint='stockDetail'""", (scan_id,)):
            fields = json.loads(raw)
            neo[symbol] = dict(tradingDate=trading_date(fields.get("tradingDate")).isoformat(),
                               fields=fields, queried_at=stamp_at)
            collected_after_close(stamp_at, target)
        headers = ssi_headers(session)
        bars = {symbol: daily_bar(session, headers, symbol, target) for symbol in (INDEX, *symbols)}
        verify_pairs(target, symbols, neo, bars)
        require(bars[INDEX]["close"] == index_close, "SSI target VNINDEX changed during collection")
    except (ValueError, TypeError) as exc:
        raise Retry(f"PRE cross-source verification failed: {exc}") from exc
    save_verification(staged, scan_id, bars, dict(method=CROSS_SOURCE, mode="LIVE",
                      neo_source="NEO_REST", ssi_source="SSI_REST", verified_at=stamp()))


def scan_day(main, runtime, session, target, symbols, headers, emit):
    day = target.isoformat()
    try:
        bars = ssi_history(session, INDEX, target - timedelta(days=60), target)
    except SourceError as exc:
        source_failure(exc.code, exc.http, "SSI VNINDEX")
    dates = [bar["date"] for bar in bars]
    if not dates or dates[-1] != day:
        raise Retry("SSI VNINDEX target unavailable; trading holiday is unconfirmed")
    index_ready = datetime.now(VN).isoformat(timespec="seconds")
    emit(ssi_vnindex_ready_at=index_ready)
    if len(dates) < WINDOW + 1:
        raise Retry("SSI VNINDEX has fewer than 21 sessions including the target")
    ref = dates[-(WINDOW + 1):]
    start, end = date.fromisoformat(ref[0]), target - timedelta(days=1)
    token = uuid4().hex
    stage = runtime / f"stage_{day}_{token}.sqlite3"
    backup = runtime / f"backup_{day}_{token}.sqlite3"
    try:
        with closing(connect(stage)) as staged:
            scan_id, _ = collect_neo(staged, session, symbols, target, authenticate=lambda _: headers,
                                     market_evidence=emit)
            market_status = verify_neo(staged, scan_id)
            method = MARKET_CLOSED
            if market_status == "PRE":
                verify_live_pre(staged, scan_id, session, target, symbols, bars[-1].get("close"))
                method = CROSS_SOURCE
            neo_ready = datetime.now(VN).isoformat(timespec="seconds")
            emit(neo_ready_at=neo_ready, eod_verification_method=method)
            save_index(staged, bars[-(WINDOW + 1):], index_ready)
            collect_ssi(staged, session, scan_id, symbols, start, end, fail_fast=True)
            for symbol, status, code, http in staged.execute(
                "SELECT symbol,status,error_code,http_status FROM ssi_scan_results WHERE scan_id=?", (scan_id,)
            ):
                if code:
                    source_failure(code, http, f"SSI {symbol}")
                if status != "OK":
                    raise Retry(f"SSI {symbol}: {status}")
            try:
                check_scan(staged, day, scan_id, calculated=False)
                check_windows(staged, day, set(symbols))
            except ValueError as exc:
                if method == CROSS_SOURCE:
                    raise Retry(str(exc)) from exc
                raise
            emit(ssi_ready_at=datetime.now(VN).isoformat(timespec="seconds"))
            return finalize(main, staged, backup, day, scan_id, symbols)
    finally:
        try:
            stage.unlink(missing_ok=True)
        except OSError:
            pass  # A Windows reader can temporarily hold a handle; the unique stage is never reused.


def latest_covered(main, cutoff):
    # Include previous official-size completed scans but exclude probe scans.
    for day, basket in main.execute("""
        SELECT s.target_date,s.symbols FROM scans s
        JOIN pvrm_market_results m ON m.scan_id=s.scan_id
        LEFT JOIN historical_scans h ON h.scan_id=s.scan_id
        WHERE h.scan_id IS NULL AND s.status='OK' AND s.target_date<=?
        ORDER BY s.target_date DESC
    """, (cutoff.isoformat(),)):
        if len(json.loads(basket)) == 100:
            return date.fromisoformat(day)
    return EFFECTIVE - timedelta(days=1)


def recover_audit(main, runtime, target, folder):
    day = target.isoformat()
    saved = prior_result(main, day)
    if saved:
        log(runtime, "ALREADY_SAVED", target, **saved)
        return "ALREADY_SAVED"
    symbols = load_vn100(target)
    neo, ssi, bars, provenance = read_audit(folder, target, symbols)
    recovery_at = stamp()
    scan_id = uuid4().hex
    stage = runtime / f"stage_{day}_{scan_id}.sqlite3"
    backup = runtime / f"backup_{day}_{scan_id}.sqlite3"
    try:
        with closing(connect(stage)) as staged, requests.Session() as session:
            dates = tuple(value for value in index_dates(main, day) if value < day)[:WINDOW]
            require(len(dates) == WINDOW, "local SSI VNINDEX reference window incomplete")
            with staged:
                copy_rows(main, staged, "index_daily_closes",
                          "index_code=? AND source='SSI_REST' AND trading_date BETWEEN ? AND ?",
                          (INDEX, dates[-1], dates[0]))
                require(index_row(main, day) in (None, ("SSI_REST", bars[INDEX]["close"])),
                        "saved VNINDEX differs from audit")
                save_index(staged, [bars[INDEX]], ssi[INDEX]["queried_at"])
                staged.execute("INSERT INTO scans VALUES (?, ?, NULL, 'HOSE', ?, ?, 'STARTED')",
                               (scan_id, recovery_at, json.dumps(symbols), day))
                for symbol, record in neo.items():
                    stock = dict(record["fields"], symbol=symbol, marketCode="HOSE", tradingDate=day)
                    raw, normalized, issue = normalize_stock([stock], symbol, "HOSE", target)
                    require(not issue, f"{symbol}: failed NEO snapshot normalization")
                    response_at = datetime.fromisoformat(record["response_timestamp"])
                    if response_at.utcoffset() is None:
                        response_at = response_at.replace(tzinfo=VN)
                    save_neo(staged, scan_id, "stockDetail", symbol, record["queried_at"],
                             response_at.isoformat(), 200, raw, normalized, None)
                save_verification(staged, scan_id, bars, dict(provenance, method=CROSS_SOURCE,
                                  mode="RECOVERY", recovered_at=recovery_at,
                                  neo_source="NEO_REST_SAVED_SNAPSHOT", ssi_source="SSI_REST"))
            headers = None
            history_fetched = 0
            for symbol in symbols:
                with staged:
                    copy_rows(main, staged, "ssi_ohlcv", """symbol=? AND source='SSI_REST'
                              AND trading_date BETWEEN ? AND ?""", (symbol, dates[-1], dates[0]))
                rows = staged.execute("""SELECT trading_date,open,high,low,close,volume,value,collected_at
                    FROM ssi_ohlcv WHERE symbol=?""", (symbol,)).fetchall()
                seen = {row[0] for row in rows}
                require(seen <= set(dates), f"{symbol}: local SSI dates differ from index calendar")
                normalize_candles([dict(zip(("tradingDate", "open", "high", "low", "close", "volume", "value"),
                                            row[:7]), symbol=symbol) for row in rows],
                                  symbol, date.fromisoformat(dates[-1]), date.fromisoformat(dates[0]))
                recent = max((row[-1] for row in rows), default="")
                for missing in reversed(dates):
                    if missing in seen:
                        continue
                    if headers is None:
                        headers = ssi_headers(session)
                    bar = daily_bar(session, headers, symbol, date.fromisoformat(missing))
                    recent = stamp()
                    save_ssi(staged, symbol, [bar], recent)
                    history_fetched += 1
                with staged:
                    staged.execute("""INSERT INTO ssi_scan_results VALUES
                        (?,?,'SSI_REST',?,?,?,?, 'OK',NULL,200)""",
                        (scan_id, symbol, recent, dates[-1], dates[0], WINDOW))
            with staged:
                staged.execute("UPDATE scans SET status='OK',finished_at=? WHERE scan_id=?", (stamp(), scan_id))
            check_scan(staged, day, scan_id, calculated=False)
            check_windows(staged, day, set(symbols))
            result = finalize(main, staged, backup, day, scan_id, symbols)
        log(runtime, "SAVED", target, eod_verification_method=CROSS_SOURCE,
            ssi_history_rows_fetched=history_fetched, **result)
        return "SAVED"
    finally:
        try:
            stage.unlink(missing_ok=True)
        except OSError:
            pass


def dispatch(main, runtime, now, *, requested=None, scheduled=False, resume=False):
    today = now.date()
    eligible_today = now.weekday() < 5 and now.time() >= SLOTS[0]
    cutoff = today if eligible_today else today - timedelta(days=1)
    target = requested or cutoff
    slot = None
    details = {}

    def emit(**event):
        details.update(event)

    def outcome(status, reason, actual=None, **result):
        log(runtime, status, actual or target, reason=reason, slot=slot, **details, **result)
        return status

    try:
        if requested and requested.weekday() >= 5:
            return outcome("SKIPPED", "outside the Monday-Friday collection schedule")
        if not EFFECTIVE <= target <= cutoff:
            return outcome("SKIPPED", "date outside supported basket or before 15:15 Vietnam time")
        saved = prior_result(main, target.isoformat())
        if saved:
            return outcome("ALREADY_SAVED", "verified scan already exists", **saved)
        if (scheduled or resume) and eligible_today:
            slot, due = scheduled_attempt(runtime, today, now, resume=resume)
            if not due:
                return outcome("SKIPPED", "retry slot already completed or requires intervention", **{"slot_checked": slot})
        watermark = latest_covered(main, cutoff)
        if not requested and cutoff <= watermark:
            return outcome("SKIPPED", "no date beyond the latest saved EOD scan")
        if not requested and not eligible_today and not any(
            (watermark + timedelta(days=offset)).weekday() < 5
            for offset in range(1, min((cutoff - watermark).days, 7) + 1)
        ):
            return outcome("SKIPPED", "no scheduled weekday since the last saved scan")
        with requests.Session() as session:
            symbols = load_vn100(target)
            try:
                observed, headers = neo_date(session, symbols[0], target)
            except SourceError as exc:
                source_failure(exc.code, exc.http, "NEO")
            emit(neo_observed_date=observed.isoformat(),
                 neo_probe_at=datetime.now(VN).isoformat(timespec="seconds"))
            require(observed <= today, "NEO reported a future tradingDate")
            if observed > cutoff or (requested and observed > requested):
                return outcome("SKIPPED", "NEO snapshot advanced beyond eligible target; historical stockDetail unavailable")
            if requested and observed != requested:
                raise Retry("NEO still returns an older tradingDate")
            if not requested and observed <= watermark:
                raise Retry("NEO has no newer session; holiday versus delayed data is unconfirmed")
            require(observed.weekday() < 5 and observed >= EFFECTIVE, "NEO date outside supported schedule/basket")
            result = scan_day(main, runtime, session, observed, load_vn100(observed), headers, emit)
        status = outcome("SAVED", "verified NEO and SSI inputs committed", observed, **result)
        if (scheduled or resume) and eligible_today and observed != today:
            outcome("RETRY", "previous session recovered; current session is not ready", today)
        return status
    except (Retry, ConcurrentChange) as exc:
        return outcome("RETRY", str(exc))
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) or 0
        status = "RETRY" if code & 0xff in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) else "FAILED"
        return outcome(status, str(exc))
    except (ValueError, OSError) as exc:
        return outcome("FAILED", str(exc))


def run(root, *, requested=None, scheduled=False, resume=False, audit_folder=None):
    runtime = root / ".eod"
    runtime.mkdir(exist_ok=True)
    try:
        with exclusive(runtime / "scanner.lock"), closing(open_db(root / "strategy_pulse.sqlite3", "rw")) as main:
            main.execute("PRAGMA foreign_keys=ON")
            require(main.execute("PRAGMA application_id").fetchone() == (APP_ID,), "wrong StrategyPulse database")
            if audit_folder is not None:
                try:
                    require(requested is not None and requested <= datetime.now(VN).date(),
                            "recovery requires a non-future target date")
                    return recover_audit(main, runtime, requested, audit_folder)
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    log(runtime, "RETRY", requested, reason=str(exc))
                    return "RETRY"
            return dispatch(main, runtime, datetime.now(VN), requested=requested,
                            scheduled=scheduled, resume=resume)
    except Busy:
        log(runtime, "SKIPPED", requested or datetime.now(VN).date(), reason="another EOD process holds the lock")
        return "SKIPPED"
    except (OSError, ValueError, sqlite3.Error) as exc:
        log(runtime, "FAILED", requested or datetime.now(VN).date(), reason=str(exc))
        return "FAILED"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scheduled", action="store_true")
    modes.add_argument("--resume", action="store_true")
    modes.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--recover-audit", type=Path)
    args = parser.parse_args()
    if args.recover_audit and not args.date:
        parser.error("--recover-audit requires --date")
    status = run(ROOT, requested=args.date, scheduled=args.scheduled, resume=args.resume,
                 audit_folder=args.recover_audit)
    raise SystemExit(1 if status == "FAILED" else 0)
