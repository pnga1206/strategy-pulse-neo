"""Fetch SSI history in bounded windows and save separately labelled historical scans."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

import requests

from src.data.paths import RESEARCH_DB, UNIVERSE_PATH
from src.finance.alert_ns import DEFAULT_THRESHOLD, evaluate, session_date
from src.finance.pvrm_rm import INDEX, VERSION, market_regime, relative_performance
from src.neo_api.sources import OHLCV, VN, SourceError, ssi_headers, ssi_history, stamp, symbol_code
from src.data.storage import connect

SOURCE = 'SSI_REST'


def universe():
    config = json.loads((UNIVERSE_PATH).read_text(encoding='utf8'))
    symbols = tuple(sorted(symbol_code(s) for s in config['symbols']))
    if len(symbols) != 100 or len(set(symbols)) != 100:
        raise ValueError('INVALID_VN100_SNAPSHOT')
    return symbols, config['effective_date']


def windows(start, end):
    while start <= end:
        stop = min(start + timedelta(days=89), end)
        yield start, stop
        start = stop + timedelta(days=1)


def backfill(conn, session, symbols, start, end, *, retry_empty=False, repair_gaps=False, only_pending=False):
    headers = ssi_headers(session)
    unverified = 0
    for symbol in (INDEX, *symbols):
        counts = Counter()
        seen = set(stored_dates(conn, symbol))
        reference = (set().union(*(stored_dates(conn, s) for s in symbols)) if symbol == INDEX
                     else set(stored_dates(conn, INDEX))) if repair_gaps else set()
        for first, last in windows(start, end):
            key = (symbol, first.isoformat(), last.isoformat())
            prior = conn.execute("""SELECT status FROM ssi_backfill_windows
                WHERE symbol=? AND start_date=? AND end_date=?""", key).fetchone()
            gap = bool(repair_gaps and seen and any(
                max(key[1], min(seen)) <= day <= key[2] for day in reference - seen))
            if prior and only_pending and prior[0] != 'ERROR':
                continue
            if prior and prior[0] in ('FETCHED', 'EMPTY') and not (
                    retry_empty and prior[0] == 'EMPTY' or gap):
                counts['resumed_windows'] += 1
                continue
            try:
                try:
                    bars = ssi_history(session, symbol, first, last, headers=headers, attempts=4)
                except SourceError as exc:
                    if exc.http != 401:
                        raise
                    headers = ssi_headers(session)
                    bars = ssi_history(session, symbol, first, last, headers=headers, attempts=4)
            except SourceError as exc:
                with conn:
                    checkpoint(conn, key, exc.received or 0, 'ERROR', f'{exc.code}:HTTP={exc.http}')
                    conn.execute("""
                        INSERT INTO ssi_backfill_issues VALUES (?,?,?,?,?)
                        ON CONFLICT(symbol,start_date,end_date) DO UPDATE SET
                        observed_at=excluded.observed_at,evidence=excluded.evidence
                        """, (*key, stamp(), json.dumps(
                            {'received': exc.received, 'detail': exc.detail, **(exc.evidence or {})})))
                counts[f'{exc.code}:HTTP={exc.http}'] += 1
                unverified += 1
                if exc.http in (401, 403, 429) or exc.code in (
                        'PROXY_ERROR', 'TLS_ERROR', 'TIMEOUT', 'TRANSPORT_ERROR'):
                    print(json.dumps({'symbol': symbol, **counts}), flush=True)
                    raise
                continue
            collected = stamp()
            with conn:
                if symbol == INDEX:
                    cur = conn.executemany("""
                        INSERT INTO index_daily_closes VALUES (?, ?, 'SSI_REST', ?, ?)
                        ON CONFLICT(index_code,trading_date) DO NOTHING
                        """, ((symbol, b['date'], collected, b['close']) for b in bars))
                else:
                    cur = conn.executemany("""
                        INSERT INTO ssi_ohlcv VALUES (?, ?, 'SSI_REST', ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(symbol,trading_date) DO NOTHING
                        """, ((symbol, b['date'], collected, *(b[k] for k in OHLCV)) for b in bars))
                checkpoint(conn, key, len(bars), 'FETCHED' if bars else 'EMPTY')
            counts['received'] += len(bars)
            counts['inserted'] += cur.rowcount
            counts['empty_windows'] += not bars
            seen.update(b['date'] for b in bars)
        print(json.dumps({'symbol': symbol, **counts}), flush=True)
    return unverified


def checkpoint(conn, key, rows, status, error=None):
    conn.execute("""INSERT INTO ssi_backfill_windows VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(symbol,start_date,end_date) DO UPDATE SET
        checked_at=excluded.checked_at, returned_rows=excluded.returned_rows,
        status=excluded.status,error=excluded.error""", (*key, stamp(), rows, status, error))


def stored_dates(conn, symbol):
    if symbol == INDEX:
        query = "SELECT trading_date FROM index_daily_closes WHERE index_code=? AND source=?"
    else:
        query = "SELECT trading_date FROM ssi_ohlcv WHERE symbol=? AND source=?"
    return tuple(row[0] for row in conn.execute(query, (symbol, SOURCE)))


def calculations(conn, symbols, start, end, *, targets=None):
    index = dict(conn.execute("""SELECT trading_date,close FROM index_daily_closes
        WHERE index_code=? AND source=? AND trading_date<=? ORDER BY trading_date DESC""",
        (INDEX, SOURCE, end)))
    by_symbol = {s: {} for s in symbols}
    for symbol, day, high, close, volume in conn.execute("""
        SELECT symbol,trading_date,high,close,volume FROM ssi_ohlcv
        WHERE source=? AND trading_date<=?""", (SOURCE, end)):
        if symbol in by_symbol:
            by_symbol[symbol][day] = (high, close, volume)
    sessions = set(index)
    for stock in by_symbol.values():
        sessions.update(stock)
    days = tuple(sorted(sessions, reverse=True))
    for day in days:
        session_date(day)
    for i, target in reversed(tuple(enumerate(days))):
        if target < start or (targets is not None and target not in targets):
            continue
        window = days[i:i+21]
        index_window = {day: index[day] for day in window if day in index}
        if any(day not in index for day in window[:20]):
            index_window = {}
        relative_index = index_window if len(index_window) == 21 else {}
        market = market_regime(target, index_window)
        target_date = session_date(target)
        pv, relative = {}, {}
        for symbol, stock in by_symbol.items():
            bar = stock.get(target)
            observation = (SOURCE, None, json.dumps({'date': target, 'close': bar[1],
                            'volume': bar[2]}), None) if bar else None
            prior = [day for day in window[1:] if day in stock]
            pv[symbol] = evaluate(target_date, observation,
                                  [(day, stock[day][0], stock[day][2]) for day in prior],
                                  Decimal(DEFAULT_THRESHOLD), end_source=SOURCE)
            relative[symbol] = relative_performance(target, observation,
                                                   {day: stock[day][1] for day in prior},
                                                   relative_index, end_source=SOURCE)
        yield target, market, pv, relative


def historical(conn, symbols, effective, start, end, *, save=False):
    coverage = []
    has_history = conn.execute("SELECT 1 FROM sqlite_master WHERE name='historical_scans'").fetchone()
    for target, market, pv, relative in calculations(conn, symbols, start, end):
        valid = [s for s in symbols if pv[s]['status'] == relative[s]['status'] == 'OK'
                 and market['status'] != 'INSUFFICIENT_DATA']
        scan_id = f'SSI_ONLY:{effective}:{target}'
        existing = has_history and conn.execute(
            'SELECT 1 FROM historical_scans WHERE scan_id=?', (scan_id,)).fetchone()
        if save and valid and not existing:
            stamp_at = stamp()
            with conn:
                conn.execute('INSERT INTO scans VALUES (?,?,?,?,?,?,?)',
                             (scan_id, stamp_at, stamp_at, 'HOSE', json.dumps(symbols), target,
                              'OK' if len(valid) == len(symbols) else 'PARTIAL'))
                conn.execute('INSERT INTO historical_scans VALUES (?,?,?)',
                             (scan_id, effective, 'SSI_ONLY'))
                conn.executemany('INSERT INTO ns_results VALUES (?,?,?,?,?)',
                                 ((scan_id,s,stamp_at,DEFAULT_THRESHOLD,json.dumps(pv[s])) for s in symbols))
                conn.executemany('INSERT INTO pvrm_relative_results VALUES (?,?,?,?,?)',
                                 ((scan_id,s,VERSION,stamp_at,json.dumps(relative[s])) for s in symbols))
                conn.execute('INSERT INTO pvrm_market_results VALUES (?,?,?,?)',
                             (scan_id,VERSION,stamp_at,json.dumps(market)))
        coverage.append({'date': target, 'eligible': len(valid), 'missing': sorted(set(symbols)-set(valid)),
                         'market': market['status'], 'saved_before': bool(existing)})
    complete = [r['date'] for r in coverage if r['eligible'] == len(symbols)]
    return {'first_complete': min(complete, default=None), 'last_complete': max(complete, default=None),
            'complete_sessions': len(complete), 'coverage': coverage, 'source': 'SSI_ONLY',
            'universe_effective_date': effective}


def compare_observation(neo, ssi, *, integral=False):
    """Compare provider values exactly as reported, without unit conversion."""
    from src.finance.alert_ns import decimal_value
    left = decimal_value(neo, positive=not integral, integral=integral)
    right = decimal_value(ssi, positive=not integral, integral=integral)
    return left, right, left - right


def overlap(conn):
    rows = conn.execute("""
        SELECT n.scan_id,n.symbol,s.target_date,n.normalized,b.close,b.volume
        FROM neo_observations n JOIN scans s ON s.scan_id=n.scan_id
        JOIN ssi_ohlcv b ON b.symbol=n.symbol AND b.trading_date=s.target_date
        WHERE n.endpoint='stockDetail' AND n.source='NEO_REST' AND n.http_status=200
          AND n.error_code IS NULL AND b.source='SSI_REST'
        ORDER BY s.target_date,n.scan_id,n.symbol""")
    for scan_id, symbol, day, raw, close, volume in rows:
        try:
            neo = json.loads(raw)
            if neo.get('date') != day:
                continue
            nc, sc, close_delta = compare_observation(neo.get('close'), close)
            nv, sv, volume_delta = compare_observation(neo.get('volume'), volume, integral=True)
        except (ValueError, AttributeError):
            continue
        yield dict(scan_id=scan_id,symbol=symbol,date=day,neo_close=str(nc),ssi_close=str(sc),
                   neo_volume=str(nv),ssi_volume=str(sv),close_delta=str(close_delta),
                   volume_delta=str(volume_delta))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=RESEARCH_DB)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('backfill', 'calculate', 'coverage'):
        command = commands.add_parser(name)
        command.add_argument('--from', dest='start', type=date.fromisoformat, required=True)
        command.add_argument('--to', dest='end', type=date.fromisoformat, required=True)
    fetch = commands.choices['backfill']
    fetch.add_argument('--only-pending', action='store_true')
    fetch.add_argument('--retry-empty', action='store_true')
    fetch.add_argument('--repair-gaps', action='store_true')
    commands.add_parser('overlap')
    args = parser.parse_args()
    if args.command != 'overlap' and not args.start <= args.end < datetime.now(VN).date():
        parser.error('Require from <= to < today in UTC+7.')
    try:
        symbols, effective = universe()
        if args.command in ('overlap', 'coverage'):
            import sqlite3
            conn = sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True)
        else:
            conn = connect(args.db)
        with closing(conn):
            if args.command == 'backfill':
                with requests.Session() as session:
                    failed = backfill(conn, session, symbols, args.start, args.end,
                                      retry_empty=args.retry_empty, repair_gaps=args.repair_gaps,
                                      only_pending=args.only_pending)
                    print(json.dumps({'error_windows': failed, 'history_depth': 'UNVERIFIED'}))
                    if failed:
                        raise SystemExit(1)
            elif args.command == 'overlap':
                matches = list(overlap(conn))
                print(json.dumps({'pairs': len(matches), 'rows': matches}))
            else:
                print(json.dumps(historical(conn, symbols, effective, args.start.isoformat(),
                                            args.end.isoformat(), save=args.command == 'calculate')))
    except SourceError as exc:
        parser.exit(1, f'{exc.code} HTTP={exc.http} detail={exc.detail}\n')


if __name__ == '__main__':
    main()
