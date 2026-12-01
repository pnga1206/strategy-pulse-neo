"""Import dated SSI VNINDEX bars and calculate saved PVRM-1.0 R/M results."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path

from src.data.paths import RESEARCH_DB
from src.neo_api.sources import VN, SourceError, number, ssi_history, stamp
from src.data.storage import connect

INDEX = 'VNINDEX'
VERSION = 'PVRM-1.0'


def price(value):
    return Decimal(number(value, positive=True))


def market_regime(target, history):
    result = {'date': target, 'index': INDEX, 'source': 'SSI_REST', 'status': 'INSUFFICIENT_DATA'}
    dates = tuple(history)
    if len(dates) < 20 or dates[0] != target:
        return {**result, 'reason': 'MISSING_INDEX_TARGET_OR_WINDOW'}
    try:
        closes = [price(history[d]) for d in dates[:20]]
    except SourceError:
        return {**result, 'reason': 'INVALID_INDEX_CLOSE'}
    with localcontext() as ctx:
        ctx.prec = 50
        total = sum(closes)
        close = closes[0]
        state = 'POSITIVE' if close * 20 > total else 'CAUTIOUS' if close * 20 < total else 'NEUTRAL'
        return {**result, 'status': state, 'close': str(close), 'ma20': str(total / 20),
                'window_start': dates[19], 'window_end': target, 'window_dates': dates[:20]}


def relative_performance(target, observation, stock_history, index_history, *, end_source="NEO_REST"):
    result = {'date': target, 'status': 'INSUFFICIENT_DATA',
              'stock_end_source': end_source, 'stock_start_source': 'SSI_REST', 'index_source': 'SSI_REST'}
    dates = tuple(index_history)
    if len(dates) != 21 or dates[0] != target:
        return {**result, 'reason': 'MISSING_INDEX_TARGET_OR_21_SESSIONS'}
    reference = dates[-1]
    result.update(reference_date=reference, index_code=INDEX)
    if any(day not in stock_history for day in dates[1:]):
        return {**result, 'reason': 'STOCK_INDEX_SESSIONS_DO_NOT_MATCH'}
    label = 'SSI' if end_source == 'SSI_REST' else 'NEO'
    if (observation is None or observation[0] != end_source or observation[3]
            or (end_source == 'NEO_REST' and observation[1] != 200)):
        return {**result, 'reason': f'MISSING_OR_UNUSABLE_{label}_CLOSE'}
    try:
        payload = json.loads(observation[2])
        if not isinstance(payload, dict) or payload.get('date') != target:
            return {**result, 'reason': f'{label}_CLOSE_DATE_MISMATCH'}
        stock_end = price(payload.get('close'))
        stock_closes = [price(stock_history[day]) for day in dates[1:]]
        index_closes = [price(index_history[day]) for day in dates]
    except (TypeError, ValueError, SourceError):
        return {**result, 'reason': 'INVALID_CLOSE_OR_PAYLOAD'}
    stock_start, index_start, index_end = stock_closes[-1], index_closes[-1], index_closes[0]
    with localcontext() as ctx:
        ctx.prec = 50
        stock_return = stock_end / stock_start - 1
        index_return = index_end / index_start - 1
        return {**result, 'status': 'OK', 'stock_close_start': str(stock_start), 'stock_close_end': str(stock_end),
                'index_close_start': str(index_start), 'index_close_end': str(index_end),
                'stock_return_20': str(stock_return), 'index_return_20': str(index_return),
                'r20_pp': str((stock_return - index_return) * 100)}


def save_index(conn, bars, collected_at):
    with conn:
        conn.executemany("""
            INSERT INTO index_daily_closes VALUES (?, ?, 'SSI_REST', ?, ?)
            ON CONFLICT(index_code, trading_date) DO UPDATE SET
                collected_at=excluded.collected_at, close=excluded.close
            """, ((INDEX, row['date'], collected_at, row['close']) for row in bars))


def calculate(conn, scan_id):
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM historical_scans WHERE scan_id=?', (scan_id,)).fetchone():
            raise ValueError('USE_HISTORICAL_SCAN_COMMAND')
        scan = conn.execute('SELECT target_date,symbols,status FROM scans WHERE scan_id=?', (scan_id,)).fetchone()
        if not scan or scan[2] not in ('OK', 'PARTIAL', 'FAILED'):
            raise ValueError('SCAN_MISSING_OR_NOT_FINISHED')
        target, raw_symbols, _ = scan
        if date.fromisoformat(target).isoformat() != target:
            raise ValueError('INVALID_SCAN_DATE')
        symbols = json.loads(raw_symbols)
        if not isinstance(symbols, list) or not symbols or any(type(s) is not str for s in symbols):
            raise ValueError('INVALID_SCAN_SYMBOLS')
        if len(set(symbols)) != len(symbols):
            raise ValueError('DUPLICATE_SCAN_SYMBOLS')
        index = dict(conn.execute("""
            SELECT trading_date,close FROM index_daily_closes
            WHERE index_code=? AND source='SSI_REST' AND trading_date<=?
            ORDER BY trading_date DESC LIMIT 21
            """, (INDEX, target)))
        if any(date.fromisoformat(day).isoformat() != day or date.fromisoformat(day).weekday() >= 5 for day in index):
            index = {}
        market = market_regime(target, index)
        computed = stamp()
        conn.execute("""
            INSERT INTO pvrm_market_results VALUES (?,?,?,?)
            ON CONFLICT(scan_id,version) DO UPDATE SET
                calculated_at=excluded.calculated_at,result=excluded.result
            """, (scan_id, VERSION, computed, json.dumps(market)))
        counts = Counter()
        for symbol in symbols:
            stock = dict(conn.execute("""
                SELECT trading_date,close FROM ssi_ohlcv
                WHERE symbol=? AND source='SSI_REST' AND trading_date>=? AND trading_date<?
                """, (symbol, next(reversed(index), target), target)))
            neo = conn.execute("""
                SELECT source,http_status,normalized,error_code FROM neo_observations
                WHERE scan_id=? AND symbol=? AND endpoint='stockDetail'
                """, (scan_id, symbol)).fetchone()
            result = relative_performance(target, neo, stock, index)
            conn.execute("""
                INSERT INTO pvrm_relative_results VALUES (?,?,?,?,?)
                ON CONFLICT(scan_id,symbol,version) DO UPDATE SET
                    calculated_at=excluded.calculated_at,result=excluded.result
                """, (scan_id, symbol, VERSION, computed, json.dumps(result)))
            counts[result['status']] += 1
        return market, dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=RESEARCH_DB)
    commands = parser.add_subparsers(dest='command', required=True)
    fetch = commands.add_parser('import-index')
    fetch.add_argument('--from', dest='start', type=date.fromisoformat, required=True)
    fetch.add_argument('--to', dest='end', type=date.fromisoformat, required=True)
    run = commands.add_parser('calculate')
    run.add_argument('--scan-id', required=True)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('SQLite file does not exist.')
    try:
        if args.command == 'import-index':
            if not args.start <= args.end < datetime.now(VN).date():
                parser.error('Require from <= to < today in UTC+7.')
            import requests
            with requests.Session() as session:
                bars = ssi_history(session, INDEX, args.start, args.end)
            if not bars:
                raise ValueError('SSI_INDEX_EMPTY')
            with closing(connect(args.db)) as conn:
                save_index(conn, bars, stamp())
            output = {'index': INDEX, 'sessions': len(bars), 'from': bars[0]['date'], 'to': bars[-1]['date']}
        else:
            with closing(connect(args.db)) as conn:
                market, counts = calculate(conn, args.scan_id)
            output = {'scan_id': args.scan_id, 'version': VERSION, 'R20': counts, 'M': market}
    except (ValueError, OSError, sqlite3.Error) as exc:
        # The transport only exposes sanitized codes. Do not emit underlying I/O errors.
        if isinstance(exc, SourceError):
            parser.exit(1, f'{exc.code} HTTP={exc.http}\n')
        parser.exit(1, 'R/M import or calculation failed. Check scan ID, dates and SQLite.\n')
    print(json.dumps(output))


if __name__ == '__main__':
    main()
