"""Explicit market-data collection commands. No scheduling or trading."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import requests

from src.data.paths import RESEARCH_DB, UNIVERSE_PATH
from src.neo_api.sources import (NEO, VN, SourceError, get_json, neo_headers, neo_response_timestamp, normalize_status,
                     normalize_stock, ssi_headers, ssi_history, stamp, stock_rows, symbol_code)
from src.data.storage import connect, save_neo, save_ssi



def collect_neo(conn, session, symbols, target, market='HOSE', *, authenticate=neo_headers,
                history_window=None, market_evidence=None):
    scan_id = uuid4().hex
    started = stamp()
    with conn:
        conn.execute('INSERT INTO scans VALUES (?, ?, NULL, ?, ?, ?, ?)',
                     (scan_id, started, market, json.dumps(symbols), target.isoformat(), 'STARTED'))
    outcomes = []
    try:
        headers = authenticate(session)
        auth_error = None
    except SourceError as exc:
        auth_error = exc

    neo_errors = {}
    missing_fields = {}
    market_issue = None
    batches = [symbols[offset:offset + 10] for offset in range(0, len(symbols), 10)]
    requests_to_make = [('marketStatus', '/market/marketStatus', {'marketCode': market}, ('',))]
    requests_to_make.extend(
        ('stockDetail', '/stock/stockDetail',
         {'marketCode': market, 'symbols': ','.join(batch), 'stockType': 'ST',
          'pageNo': 1, 'pageSize': len(batch)}, batch)
        for batch in batches
    )
    for endpoint, path, params, members in requests_to_make:
        if not auth_error:
            sleep(.25)
        begin, http, error, raw, rows = stamp(), None, None, {}, []
        response_timestamp = None
        try:
            if auth_error:
                raise SourceError('AUTH_' + auth_error.code, auth_error.http)
            body = get_json(session, NEO + path, headers=headers, params=params)
            http = 200
            if endpoint == 'stockDetail':
                rows = stock_rows(body)
            else:
                response_timestamp = neo_response_timestamp(body)
                raw = normalize_status(body, market)
        except SourceError as exc:
            http, error = exc.http if http is None else http, exc.code
            if exc.http in (401, 403, 429) and not auth_error:
                auth_error = SourceError('STOPPED_AFTER_HTTP_' + str(exc.http))
        received = stamp()
        if endpoint == 'marketStatus' and market_evidence is not None:
            market_evidence(neo_market_status=raw.get('marketStatus'),
                            neo_market_http_status=http, neo_market_response_timestamp=response_timestamp,
                            neo_market_queried_at=begin, neo_market_received_at=received)
        with conn:
            for symbol in members:
                if error or not symbol:
                    projection, normalized, issue = raw, raw, error
                else:
                    projection, normalized, issue = normalize_stock(rows, symbol, market, target)
                save_neo(conn, scan_id, endpoint, symbol, begin, received, http, projection, normalized, issue)
                outcomes.append(issue is None)
                if not symbol:
                    market_issue = issue
                elif issue:
                    neo_errors[symbol] = issue
                else:
                    absent = [key for key in ('totalTradingVolume', 'bidPrice1', 'bidVol1', 'askPrice1', 'askVol1')
                              if key not in projection]
                    if absent:
                        missing_fields[symbol] = absent

    if history_window:
        history = collect_ssi(conn, session, scan_id, symbols, *history_window)
        outcomes.extend(history.values())
        print(json.dumps({'neo_valid': len(symbols) - len(neo_errors),
                          'neo_errors': neo_errors, 'neo_missing_fields': missing_fields,
                          'market_status_error': market_issue,
                          'ssi_at_least_20': sum(history.values()),
                          'ssi_insufficient_or_error': [s for s, ok in history.items() if not ok]}))


    state = 'OK' if all(outcomes) else 'PARTIAL' if any(outcomes) else 'FAILED'
    with conn:
        conn.execute('UPDATE scans SET status=?, finished_at=? WHERE scan_id=?', (state, stamp(), scan_id))
    return scan_id, state


def collect_ssi(conn, session, scan_id, symbols, start, cutoff, *, fail_fast=False):
    outcomes = {}
    stop = None
    try:
        headers = ssi_headers(session)
    except SourceError as exc:
        stop = exc
    for symbol in symbols:
        bars, error, http = [], None, None
        try:
            if stop is not None:
                raise stop
            bars = ssi_history(session, symbol, start, cutoff, headers=headers)
            http = 200
        except SourceError as exc:
            error, http = exc.code, exc.http
            if http in (401, 403, 429):
                stop = SourceError('STOPPED_AFTER_HTTP_' + str(http))
        status = 'ERROR' if error else 'OK' if len(bars) >= 20 else 'INSUFFICIENT_HISTORY'
        received = stamp()
        with conn:
            if bars:
                save_ssi(conn, symbol, bars, received)
            conn.execute('INSERT INTO ssi_scan_results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                         (scan_id, symbol, 'SSI_REST', received, bars[0]['date'] if bars else None,
                          bars[-1]['date'] if bars else None, len(bars), status, error, http))
        outcomes[symbol] = status == 'OK'
        if fail_fast and status != 'OK':
            break
    return outcomes


def load_vn100(target):
    config = json.loads((UNIVERSE_PATH).read_text(encoding='utf8'))
    symbols = tuple(symbol_code(s) for s in config['symbols'])
    if len(symbols) != 100 or len(set(symbols)) != 100 or target < date.fromisoformat(config['effective_date']):
        raise SourceError('INVALID_VN100_SNAPSHOT')
    return symbols


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=RESEARCH_DB)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init-db')
    neo = sub.add_parser('neo')
    neo.add_argument('--symbols', required=True)
    neo.add_argument('--date', type=date.fromisoformat, required=True)
    vn100 = sub.add_parser('vn100')
    vn100.add_argument('--date', type=date.fromisoformat, required=True)
    vn100.add_argument('--from', dest='start', type=date.fromisoformat, required=True)
    vn100.add_argument('--to', dest='cutoff', type=date.fromisoformat, required=True)
    ssi = sub.add_parser('ssi')
    ssi.add_argument('--symbol', required=True)
    ssi.add_argument('--from', dest='start', type=date.fromisoformat, required=True)
    ssi.add_argument('--to', dest='cutoff', type=date.fromisoformat, required=True)
    args = parser.parse_args()
    today = datetime.now(VN).date()
    try:
        if args.command == 'neo':
            symbols = tuple(dict.fromkeys(symbol_code(s.strip().upper()) for s in args.symbols.split(',')))
            if len(symbols) > 10 or args.date > today or args.date.weekday() >= 5:
                parser.error('Use 1-10 HOSE symbols and a non-future weekday.')
        if args.command == 'vn100':
            if not args.start <= args.cutoff < args.date <= today or args.date.weekday() >= 5:
                parser.error('Require from <= to < target <= today and a weekday target.')
            symbols = load_vn100(args.date)
        if args.command == 'ssi':
            symbol = symbol_code(args.symbol.strip().upper())
            if not args.start <= args.cutoff < today:
                parser.error('Require from <= to < today in UTC+7.')
        with closing(connect(args.db)) as conn:
            if args.command == 'init-db':
                print('DB_READY')
                return 0
            with requests.Session() as session:
                if args.command == 'vn100':
                    began = monotonic()
                    key, state = collect_neo(conn, session, symbols, args.date, history_window=(args.start, args.cutoff))
                    print(f'{state} scan_id={key} seconds={monotonic()-began:.2f}')
                    return 0 if state == 'OK' else 1
                if args.command == 'neo':
                    key, state = collect_neo(conn, session, symbols, args.date)
                    print(f'{state} scan_id={key}')
                    return 0 if state == 'OK' else 1
                bars = ssi_history(session, symbol, args.start, args.cutoff)
                save_ssi(conn, symbol, bars, stamp())
                print(f'SSI_STORED symbol={symbol} rows={len(bars)}')
                return 0 if bars else 1
    except SourceError as exc:
        print(f'{exc.code} http={exc.http or "-"}')
        return 1
    except (OSError, ValueError, sqlite3.Error) as exc:
        print('FOREIGN_DATABASE' if str(exc) == 'FOREIGN_DATABASE' else 'INVALID_INPUT_OR_STORAGE')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
