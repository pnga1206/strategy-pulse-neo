"""StrategyPulse's empirical cross-source policy for a HOSE daily snapshot."""
import hashlib
import json
from datetime import datetime, time

from src.data.audit_eod_overlap import FIELDS, compare_symbol
from src.neo_api.sources import VN, normalize_candles, trading_date

CROSS_SOURCE = "CROSS_SOURCE_EOD_VERIFIED"
MARKET_CLOSED = "MARKET_CLOSED_STATUS"
# HOSE equity put-through sessions end at 15:00 Vietnam time.
HOSE_END = time(15)


def collected_after_close(value, target):
    collected = datetime.fromisoformat(value or "")
    if collected.utcoffset() is None:
        raise ValueError("capture timestamp must include a UTC offset")
    local = collected.astimezone(VN)
    if target.weekday() >= 5 or local.date() != target or local.time() <= HOSE_END:
        raise ValueError("capture must be after HOSE trading on the target date")
    return collected


def verify_pairs(target, symbols, neo, ssi):
    day = target.isoformat()
    if set(neo) != set(symbols) or set(ssi) != {*symbols, "VNINDEX"}:
        raise ValueError("cross-source coverage must be exactly VN100 plus SSI VNINDEX")
    for symbol, bar in ssi.items():
        if bar.get("date") != day or normalize_candles(
            [dict(bar, symbol=symbol, tradingDate=day)], symbol, target, target
        ) != [bar]:
            raise ValueError(f"{symbol}: invalid SSI daily OHLCV")
    for symbol in symbols:
        record = neo[symbol]
        collected_after_close(record["queried_at"], target)
        row = compare_symbol(symbol, day, record, {"bar": ssi[symbol]})
        if row["status"] != "MATCH":
            fields = [key for key in FIELDS if row["fields"].get(key, {}).get("status") != "MATCH"]
            raise ValueError(f"{symbol}: cross-source OHLCV {row['status']} ({', '.join(fields)})")


def read_audit(folder, target, symbols):
    """Recompute from the captured records. The summary is corroboration only."""
    hashes = {}

    def read(name, *, lines=False):
        data = (folder / name).read_bytes()
        hashes[name] = hashlib.sha256(data).hexdigest()
        return [json.loads(line) for line in data.splitlines()] if lines else json.loads(data)

    def unique(records, label):
        result = {}
        for record in records:
            symbol = record.get("symbol")
            if not symbol or symbol in result or record.get("error"):
                raise ValueError(f"{label}: missing, duplicate or failed record for {symbol!r}")
            result[symbol] = record
        return result

    neo = unique(read("neo_stock_detail.jsonl", lines=True), "NEO stockDetail")
    ssi = unique(read("ssi_daily_ohlcv.jsonl", lines=True), "SSI daily")
    report = read("report.json")
    done = collected_after_close(report.get("completed_at"), target)
    if report.get("target_date") != target.isoformat():
        raise ValueError("audit report target date mismatch")
    for record in neo.values():
        if (record.get("marketCode") != "HOSE" or record.get("http_status") != 200
                or record.get("matching_rows") != 1 or record.get("field_errors")):
            raise ValueError(f"{record['symbol']}: invalid NEO snapshot record")
        queried = collected_after_close(record.get("queried_at"), target)
        # NEO's response timestamp carries no offset in this export.
        response = datetime.fromisoformat(record.get("response_timestamp") or "")
        if response.utcoffset() is None:
            response = response.replace(tzinfo=VN)
        collected_after_close(response.isoformat(), target)
        if queried > done or response > done:
            raise ValueError("NEO capture occurs after audit completion")
    bars = {}
    for symbol, record in ssi.items():
        if collected_after_close(record.get("queried_at"), target) > done:
            raise ValueError("SSI capture occurs after audit completion")
        rows = record.get("provider_rows", [])
        if len(rows) != 1 or trading_date(rows[0].get("tradingDate")) != target:
            raise ValueError(f"{symbol}: expected exactly one SSI provider row for target date")
        bar, = normalize_candles(rows, symbol, target, target)
        if bar != record.get("bar"):
            raise ValueError(f"{symbol}: SSI provider row and saved bar disagree")
        bars[symbol] = bar
    verify_pairs(target, symbols, neo, bars)
    if (report.get("expected_symbols") != len(symbols) or report.get("neo_target_date") != len(symbols)
            or report.get("ssi_target_date") != len(symbols) or report.get("exact_matches") != len(symbols)
            or report.get("discrepancies") != 0 or report.get("incomplete") != 0
            or report.get("vnindex") != ssi["VNINDEX"]
            or report.get("fields") != {key: {"MATCH": len(symbols)} for key in FIELDS}
            or unique(report.get("rows", []), "audit summary") != {
                symbol: compare_symbol(symbol, target.isoformat(), neo[symbol], {"bar": bars[symbol]})
                for symbol in symbols
            }):
        raise ValueError("audit summary disagrees with recomputed evidence")
    return neo, ssi, bars, {
        "audit_directory": str(folder.resolve()), "audit_sha256": hashes,
        "audit_completed_at": done.isoformat(),
        "neo_capture_start": min(row["queried_at"] for row in neo.values()),
        "neo_capture_end": max(row["response_timestamp"] for row in neo.values()),
        "ssi_capture_start": min(row["queried_at"] for row in ssi.values()),
        "ssi_last_request": max(row["queried_at"] for row in ssi.values()),
    }
