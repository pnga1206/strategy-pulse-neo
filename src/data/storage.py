"""StrategyPulse SQLite only. Never opens PHC/PRG/OCM evidence for writes."""
import json
import sqlite3

APP_ID = 0x53504E31
SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    scan_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
    market TEXT NOT NULL, symbols TEXT NOT NULL, target_date TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ssi_backfill_windows (
    symbol TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
    checked_at TEXT NOT NULL, returned_rows INTEGER NOT NULL,
    status TEXT NOT NULL, error TEXT,
    PRIMARY KEY(symbol,start_date,end_date)
);
CREATE TABLE IF NOT EXISTS ssi_backfill_issues (
    symbol TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
    observed_at TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY(symbol,start_date,end_date)
);
CREATE TABLE IF NOT EXISTS historical_scans (
    scan_id TEXT PRIMARY KEY REFERENCES scans(scan_id),
    universe_effective_date TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source = 'SSI_ONLY')
);
CREATE TABLE IF NOT EXISTS neo_observations (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id),
    endpoint TEXT NOT NULL, symbol TEXT NOT NULL, source TEXT NOT NULL,
    requested_at TEXT NOT NULL, collected_at TEXT NOT NULL, http_status INTEGER,
    raw_market TEXT NOT NULL, normalized TEXT NOT NULL, error_code TEXT,
    PRIMARY KEY (scan_id, endpoint, symbol)
);
CREATE TABLE IF NOT EXISTS ssi_scan_results (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id), symbol TEXT NOT NULL,
    source TEXT NOT NULL, collected_at TEXT NOT NULL, first_date TEXT, last_date TEXT,
    sessions INTEGER NOT NULL, status TEXT NOT NULL, error_code TEXT, http_status INTEGER,
    PRIMARY KEY (scan_id, symbol)
);
CREATE TABLE IF NOT EXISTS ns_results (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id), symbol TEXT NOT NULL,
    calculated_at TEXT NOT NULL, threshold TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY (scan_id, symbol)
);
CREATE TABLE IF NOT EXISTS index_daily_closes (
    index_code TEXT NOT NULL, trading_date TEXT NOT NULL, source TEXT NOT NULL,
    collected_at TEXT NOT NULL, close TEXT NOT NULL,
    PRIMARY KEY (index_code, trading_date)
);
CREATE TABLE IF NOT EXISTS pvrm_market_results (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id), version TEXT NOT NULL,
    calculated_at TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY (scan_id, version)
);
CREATE TABLE IF NOT EXISTS pvrm_relative_results (
    scan_id TEXT NOT NULL REFERENCES scans(scan_id), symbol TEXT NOT NULL, version TEXT NOT NULL,
    calculated_at TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY (scan_id, symbol, version)
);
CREATE TABLE IF NOT EXISTS ssi_ohlcv (
    symbol TEXT NOT NULL, trading_date TEXT NOT NULL, source TEXT NOT NULL,
    collected_at TEXT NOT NULL, open TEXT NOT NULL, high TEXT NOT NULL, low TEXT NOT NULL,
    close TEXT NOT NULL, volume TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (symbol, trading_date)
);
"""


def connect(path):
    conn = sqlite3.connect(path)
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        app_id = conn.execute('PRAGMA application_id').fetchone()[0]
        if app_id != APP_ID:
            populated = conn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
            if app_id != 0 or populated:
                raise ValueError('FOREIGN_DATABASE')
            conn.execute(f'PRAGMA application_id={APP_ID}')
        conn.executescript(SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def save_neo(conn, scan_id, endpoint, symbol, started, ended, http, raw, normalized, error):
    conn.execute('INSERT INTO neo_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                 (scan_id, endpoint, symbol, 'NEO_REST', started, ended, http,
                  json.dumps(raw, allow_nan=False), json.dumps(normalized, allow_nan=False), error))


def save_ssi(conn, symbol, bars, collected):
    # A refreshed provider bar replaces the same symbol/date instead of adding a duplicate.
    with conn:
        conn.executemany("""
            INSERT INTO ssi_ohlcv VALUES (?, ?, 'SSI_REST', ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, trading_date) DO UPDATE SET
                collected_at=excluded.collected_at, open=excluded.open, high=excluded.high,
                low=excluded.low, close=excluded.close, volume=excluded.volume, value=excluded.value
            """, ((symbol, bar['date'], collected, *(bar[k] for k in
                   ('open', 'high', 'low', 'close', 'volume', 'value'))) for bar in bars))


def snapshots(conn):
    has_history = conn.execute("SELECT 1 FROM sqlite_master WHERE name='historical_scans'").fetchone()
    label = "COALESCE(h.source, 'NEO_SSI')" if has_history else "'NEO_SSI'"
    join = 'LEFT JOIN historical_scans h USING(scan_id)' if has_history else ''
    return conn.execute(f"""
        SELECT scan.scan_id,target_date,started_at,finished_at,status,{label}
        FROM scans AS scan {join}
        WHERE EXISTS (SELECT 1 FROM ns_results WHERE scan_id=scan.scan_id)
        ORDER BY target_date DESC, (6) DESC, started_at DESC, scan.scan_id DESC
        """).fetchall()
