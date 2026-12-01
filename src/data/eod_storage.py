"""Run the existing StrategyPulse CLIs and publish one verified EOD scan."""
import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal

from src.finance.alert_ns import DEFAULT_THRESHOLD, WINDOW, summarize
from src.data.storage import snapshots
from src.data.eod_evidence import CROSS_SOURCE, verify_pairs
from src.finance.pvrm_rm import INDEX, VERSION
from src.data.scan import load_vn100
from src.neo_api.sources import trading_date

TABLES = {
    "scans": 1, "neo_observations": 101, "ssi_scan_results": 100,
    "ns_results": 100, "pvrm_relative_results": 100, "pvrm_market_results": 1,
}


class ConcurrentChange(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ValueError(reason)

def open_db(path, mode):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=15)

def copy_rows(source, dest, table, where, params):
    rows = source.execute(f'SELECT * FROM "{table}" WHERE {where}', params)
    cols = ", ".join(f'"{col[0]}"' for col in rows.description)
    marks = ", ".join("?" for _ in rows.description)
    return dest.executemany(f'INSERT INTO "{table}" ({cols}) VALUES ({marks})', rows).rowcount

def same_snapshot(main, backup):
    # Called under BEGIN IMMEDIATE. Compare schema and exact rows, including
    # duplicate multiplicity, independently of row order and SQLite counters.
    sql = "SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"
    schema = main.execute(sql).fetchall()
    if schema != backup.execute(sql).fetchall():
        return False
    for pragma in ("application_id", "user_version"):
        if main.execute(f"PRAGMA {pragma}").fetchone() != backup.execute(f"PRAGMA {pragma}").fetchone():
            return False
    for kind, name, _, _ in schema:
        if kind == "table":
            quoted = '"' + name.replace('"', '""') + '"'
            cursor = main.execute(f"SELECT * FROM {quoted} LIMIT 0")
            order = ", ".join(map(str, range(1, len(cursor.description) + 1)))
            sql = f"SELECT * FROM {quoted} ORDER BY {order}"
            for left, right in zip(main.execute(sql), backup.execute(sql), strict=False):
                if left != right:
                    return False
            if main.execute(f"SELECT count(*) FROM {quoted}").fetchone() != backup.execute(
                    f"SELECT count(*) FROM {quoted}").fetchone():
                return False
    return True

def index_row(db, day):
    return db.execute("""
        SELECT source,close FROM index_daily_closes WHERE index_code=? AND trading_date=?
    """, (INDEX, day)).fetchone()

def index_dates(db, day):
    return tuple(row[0] for row in db.execute("""
        SELECT trading_date FROM index_daily_closes
        WHERE index_code=? AND source='SSI_REST' AND trading_date<=?
        ORDER BY trading_date DESC LIMIT ?
    """, (INDEX, day, WINDOW + 1)))

def check_windows(db, day, symbols):
    dates = index_dates(db, day)
    require(len(dates) == WINDOW + 1 and dates[0] == day,
            f"VNINDEX window mismatch: {dates}")
    expected = dates[1:]
    missing = []
    for symbol in sorted(symbols):
        dates = tuple(row[0] for row in db.execute("""
            SELECT trading_date FROM ssi_ohlcv WHERE symbol=? AND source='SSI_REST'
            AND trading_date<? ORDER BY trading_date DESC LIMIT ?
        """, (symbol, day, WINDOW)))
        if dates != expected:
            missing.append((symbol, sorted(set(expected) - set(dates))))
    require(not missing, f"SSI stock window mismatch: {missing}")
    return expected

def check_scan(db, day, scan_id, *, calculated):
    target = date.fromisoformat(day)
    symbols = set(load_vn100(target))
    row = db.execute("""
        SELECT market,symbols,status,finished_at FROM scans WHERE scan_id=? AND target_date=?
    """, (scan_id, day)).fetchone()
    require(row and row[0] == "HOSE" and row[2] == "OK" and row[3], "invalid HOSE scan")
    basket = json.loads(row[1])
    require(len(basket) == 100 and set(basket) == symbols, "wrong VN100 basket")
    require(not db.execute("SELECT 1 FROM historical_scans WHERE scan_id=?", (scan_id,)).fetchone(),
            "target scan is SSI_ONLY")

    row = db.execute("""
        SELECT normalized FROM neo_observations WHERE scan_id=? AND endpoint='marketStatus'
        AND symbol='' AND source='NEO_REST' AND http_status=200 AND error_code IS NULL
    """, (scan_id,)).fetchone()
    hose = json.loads(row[0]) if row else {}
    evidence = db.execute("""SELECT raw_market,normalized FROM neo_observations
        WHERE scan_id=? AND endpoint='eodVerification' AND symbol='' AND source='STRATEGYPULSE'
        AND http_status IS NULL AND error_code IS NULL""", (scan_id,)).fetchone()
    provenance = json.loads(evidence[1]) if evidence else {}
    if evidence:
        require(provenance.get("method") == CROSS_SOURCE and (
            (hose == {} and provenance.get("mode") == "RECOVERY")
            or (hose == {"marketCode": "HOSE", "marketStatus": "PRE"}
                and provenance.get("mode") == "LIVE")), "invalid cross-source provenance")
    else:
        # Previously collected scans include statuses from before the EOD gate.
        require(hose.get("marketCode") == "HOSE" and hose.get("marketStatus"), "invalid HOSE marketStatus")
    rows = db.execute("""
        SELECT symbol,source,http_status,raw_market,normalized,error_code,requested_at
        FROM neo_observations WHERE scan_id=? AND endpoint='stockDetail'
    """, (scan_id,)).fetchall()
    require({row[0] for row in rows} == symbols, "NEO coverage below 100/100")
    for symbol, source, http, raw, normalized, error, requested in rows:
        payload = json.loads(normalized)
        require(source == "NEO_REST" and http == 200 and not error
                and payload.get("date") == day and payload.get("volume") is not None
                and trading_date(json.loads(raw).get("tradingDate")) == target,
                f"{symbol}: NEO {error or 'date/volume/source/HTTP mismatch'}")
    if evidence:
        daily = json.loads(evidence[0])
        verify_pairs(target, symbols, {
            symbol: dict(tradingDate=day, fields=json.loads(raw), queried_at=requested)
            for symbol, _, _, raw, _, _, requested in rows
        }, daily)
        require(index_row(db, day) == ("SSI_REST", daily[INDEX]["close"]),
                "verified SSI VNINDEX differs from scan input")
        for symbol, _, _, _, normalized, _, _ in rows:
            values = json.loads(normalized)
            require(all(Decimal(values[key]) == Decimal(daily[symbol][key]) for key in ("close", "volume")),
                    f"{symbol}: verified snapshot differs from scan input")

    expected = index_dates(db, day)[1:]
    require(len(expected) == WINDOW, "SSI VNINDEX reference window incomplete")
    rows = db.execute("""
        SELECT symbol,first_date,last_date,sessions,status,error_code,http_status,source
        FROM ssi_scan_results WHERE scan_id=?
    """, (scan_id,)).fetchall()
    require({row[0] for row in rows} == symbols, "SSI coverage below 100/100")
    for symbol, first, last, sessions, status, error, http, source in rows:
        require(first and first <= expected[-1] and last == expected[0]
                and sessions >= WINDOW and status == "OK" and not error
                and http == 200 and source == "SSI_REST", f"{symbol}: SSI {error or status}")
    if not calculated:
        return

    expected = check_windows(db, day, symbols)
    pv = {}
    for symbol, threshold, raw in db.execute(
        "SELECT symbol,threshold,result FROM ns_results WHERE scan_id=?", (scan_id,)
    ):
        r = json.loads(raw)
        require(threshold == DEFAULT_THRESHOLD and r.get("status") == "OK"
                and type(r.get("n")) is bool and type(r.get("s")) is bool
                and (r.get("window_start"), r.get("window_end")) == (expected[-1], expected[0]),
                f"{symbol}: invalid P/V {r.get('reason')}")
        pv[symbol] = r
    relative = {}
    for symbol, raw in db.execute("""
        SELECT symbol,result FROM pvrm_relative_results WHERE scan_id=? AND version=?
    """, (scan_id, VERSION)):
        r = json.loads(raw)
        require(r.get("date") == day and r.get("status") == "OK"
                and r.get("reference_date") == expected[-1] and r.get("r20_pp") is not None
                and r.get("stock_end_source") == "NEO_REST"
                and r.get("stock_start_source") == r.get("index_source") == "SSI_REST",
                f"{symbol}: invalid R {r.get('reason')}")
        relative[symbol] = r
    require(set(pv) == set(relative) == symbols, "P/V/R coverage below 100/100")

    row = db.execute("""
        SELECT result FROM pvrm_market_results WHERE scan_id=? AND version=?
    """, (scan_id, VERSION)).fetchone()
    market = json.loads(row[0]) if row else {}
    require(index_row(db, day) == ("SSI_REST", market.get("close"))
            and market.get("date") == day and market.get("index") == INDEX
            and market.get("source") == "SSI_REST"
            and market.get("window_dates") == [day, *expected[:WINDOW - 1]]
            and market.get("status") in {"POSITIVE", "CAUTIOUS", "NEUTRAL"}, "invalid VNINDEX/M")
    options = snapshots(db)
    require(any(option[:2] == (scan_id, day) for option in options), "scan missing from dashboard")
    summary = summarize(pv)
    return dict(date=day, scan_id=scan_id, valid=len(pv), P=summary["n_true"],
                V=summary["s_true"], P_and_V=summary["both_true"], R20_valid=len(relative),
                M=market, HOSE_status_at_request=hose.get("marketStatus"), data_errors=[],
                **({"eod_provenance": provenance} if evidence else {}),
                dashboard_latest_date=options[0][1], dashboard_latest_scan_id=options[0][0])

def prior_result(db, day):
    # The database can contain a historical SSI_ONLY scan or a small NEO probe.
    # Only an official-size NEO_SSI scan owns this target in the auto workflow.
    found = [scan_id for scan_id, basket in db.execute("""
        SELECT s.scan_id,s.symbols FROM scans s
        LEFT JOIN historical_scans h USING(scan_id)
        WHERE s.target_date=? AND h.scan_id IS NULL
    """, (day,)) if len(json.loads(basket)) == 100]
    require(len(found) <= 1, f"multiple official target scans: {found}")
    return check_scan(db, day, found[0], calculated=True) if found else None

def reconcile_reference(verified, staged, day, symbols):
    # First test the actual provider window before reusing verified values.
    expected = check_windows(staged, day, symbols)
    start, end = expected[-1], expected[0]
    cutoff = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    for table, where, params, dates in (
        ("ssi_ohlcv", "source='SSI_REST' AND trading_date BETWEEN ? AND ?", (start, cutoff), expected),
        ("index_daily_closes", "index_code=? AND source='SSI_REST' AND trading_date BETWEEN ? AND ?",
         (INDEX, start, day), (day, *expected)),
    ):
        rows = verified.execute(f'SELECT DISTINCT trading_date FROM {table} WHERE {where}', params)
        require(all(row[0] in dates for row in rows), f"{table}: verified session missing from LIVE index calendar")
    with staged:
        # Keep the original verified rows as inputs even when a provider has
        # subsequently revised prices. Only previously absent keys are appended.
        for table, keys, where, params in (
            ("ssi_ohlcv", ("symbol", "trading_date"), "trading_date BETWEEN ? AND ?", (start, end)),
            ("index_daily_closes", ("index_code", "trading_date"),
             "index_code=? AND trading_date BETWEEN ? AND ?", (INDEX, start, day)),
        ):
            rows = verified.execute(f"SELECT * FROM {table} WHERE {where}", params)
            columns = [col[0] for col in rows.description]
            assignments = ", ".join(f"{col}=?" for col in columns if col not in keys)
            selector = " AND ".join(f"{key}=?" for key in keys)
            order = [columns.index(col) for col in columns if col not in keys]
            order.extend(columns.index(key) for key in keys)
            for row in rows:
                require(row[columns.index("source")] == "SSI_REST", f"{table}: unexpected verified source")
                if table == "index_daily_closes" and row[columns.index("trading_date")] == day:
                    require(index_row(staged, day) == (row[columns.index("source")], row[columns.index("close")]),
                            "existing target VNINDEX close differs from LIVE")
                staged.execute(f"UPDATE {table} SET {assignments} WHERE {selector}",
                               tuple(row[pos] for pos in order))
        check_windows(staged, day, symbols)

def append_reference(source, destination, day, expected):
    # Use plain INSERT for absent keys. All existing rows are left intact.
    for table, keys, where, params in (
        ("index_daily_closes", ("index_code", "trading_date"),
         "index_code=? AND trading_date BETWEEN ? AND ?", (INDEX, expected[-1], day)),
        ("ssi_ohlcv", ("symbol", "trading_date"),
         "trading_date BETWEEN ? AND ?", (expected[-1], expected[0])),
    ):
        rows = source.execute(f"SELECT * FROM {table} WHERE {where}", params)
        columns = [col[0] for col in rows.description]
        condition = " AND ".join(f"{key}=?" for key in keys)
        names = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        for row in rows:
            key_values = tuple(row[columns.index(key)] for key in keys)
            if not destination.execute(f"SELECT 1 FROM {table} WHERE {condition}", key_values).fetchone():
                destination.execute(f"INSERT INTO {table} ({names}) VALUES ({placeholders})", row)

def publish(main, verified, staged, day, scan_id):
    check_scan(staged, day, scan_id, calculated=True)
    with main:
        main.execute("BEGIN IMMEDIATE")
        if not same_snapshot(main, verified):
            raise ConcurrentChange("main database changed since backup; run again")
        require(prior_result(main, day) is None, "target already exists")
        for table, expected in TABLES.items():
            if table == "neo_observations":
                expected += staged.execute("""SELECT count(*) FROM neo_observations
                    WHERE scan_id=? AND endpoint='eodVerification' AND EXISTS (
                        SELECT 1 FROM neo_observations WHERE scan_id=? AND endpoint='marketStatus')""",
                    (scan_id, scan_id)).fetchone()[0]
            count = copy_rows(staged, main, table, "scan_id=?", (scan_id,))
            require(count == expected, f"{table}: inserted {count}, expected {expected}")
        append_reference(staged, main, day, index_dates(staged, day)[1:])
        require(main.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite integrity check failed")
        require(not main.execute("PRAGMA foreign_key_check").fetchone(), "foreign key violation")
        result = check_scan(main, day, scan_id, calculated=True)
    return result
