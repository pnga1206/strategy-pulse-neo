"""Calculate and save EOD N/S signals using stored market data only."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

from storage import connect

WINDOW = 20
DEFAULT_THRESHOLD = '1.5'
ROOT = Path(__file__).resolve().parent


def decimal_value(value, *, positive=False, integral=False):
    if type(value) not in (int, float, str, Decimal) or len(str(value)) > 40:
        raise ValueError('INVALID_NUMBER')
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('INVALID_NUMBER') from None
    if (not result.is_finite() or result.adjusted() > 24 or result.as_tuple().exponent < -12
            or result < 0 or (positive and result == 0)
            or (integral and result != result.to_integral_value())):
        raise ValueError('INVALID_NUMBER')
    return result


def session_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value or parsed.weekday() >= 5:
        raise ValueError('INVALID_SESSION_DATE')
    return parsed


def evaluate(target, observation, history, threshold, *, end_source="NEO_REST"):
    result = dict.fromkeys(('close', 'previous_20d_high', 'volume', 'average_20d_volume',
                            'rvol20', 'n', 's', 'window_start', 'window_end'))

    def finish(status, reason):
        return {**result, 'status': status, 'reason': reason}

    label = 'SSI' if end_source == 'SSI_REST' else 'NEO'
    if observation is None:
        return finish('INSUFFICIENT_DATA', f'MISSING_{label}_OBSERVATION')
    source, http, payload, issue = observation
    if source != end_source or (end_source == 'NEO_REST' and http != 200):
        return finish('INVALID_DATA', f'{label}_SOURCE_OR_HTTP_INVALID')
    if issue:
        status = 'INSUFFICIENT_DATA' if issue == 'MISSING_OR_DUPLICATE_STOCK' else 'INVALID_DATA'
        return finish(status, issue)
    try:
        data = json.loads(payload)
    except (ValueError, TypeError):
        return finish('INVALID_DATA', f'INVALID_{label}_JSON')
    if not isinstance(data, dict):
        return finish('INVALID_DATA', f'INVALID_{label}_JSON')
    if data.get('date') is None:
        return finish('INSUFFICIENT_DATA', f'MISSING_{label}_DATE')
    try:
        if session_date(data['date']) != target:
            return finish('INVALID_DATA', f'{label}_DATE_MISMATCH')
    except (ValueError, TypeError):
        return finish('INVALID_DATA', f'INVALID_{label}_DATE')
    for key in ('close', 'volume'):
        if data.get(key) is None:
            return finish('INSUFFICIENT_DATA', f'MISSING_{label}_' + key.upper())
        try:
            value = decimal_value(data[key], positive=key == 'close', integral=key == 'volume')
        except ValueError:
            return finish('INVALID_DATA', f'INVALID_{label}_' + key.upper())
        result[key] = format(value, 'f')

    try:
        recent = sorted(((session_date(day), high, volume) for day, high, volume in history
                         if day < target.isoformat()), key=lambda row: row[0], reverse=True)[:WINDOW]
    except (ValueError, TypeError):
        return finish('INVALID_DATA', 'INVALID_SSI_DATE')
    if len({row[0] for row in recent}) != len(recent):
        return finish('INVALID_DATA', 'DUPLICATE_SSI_SESSION')
    if len(recent) < WINDOW:
        return finish('INSUFFICIENT_DATA', f'SSI_SESSIONS_{len(recent)}_OF_{WINDOW}')
    result.update(window_start=recent[-1][0].isoformat(), window_end=recent[0][0].isoformat())
    try:
        previous_high = max(decimal_value(row[1], positive=True) for row in recent)
    except ValueError:
        return finish('INVALID_DATA', 'INVALID_SSI_HIGH')
    with localcontext() as ctx:
        ctx.prec = 80
        try:
            average = sum(decimal_value(row[2], integral=True) for row in recent) / WINDOW
        except ValueError:
            return finish('INVALID_DATA', 'INVALID_SSI_VOLUME')
        result.update(previous_20d_high=format(previous_high, 'f'),
                      average_20d_volume=format(average, 'f'))
        if average <= 0:
            return finish('INVALID_DATA', 'ZERO_AVERAGE_SSI_VOLUME')
        volume = Decimal(result['volume'])
        result.update(rvol20=format(volume / average, 'f'),
                      n=Decimal(result['close']) > previous_high, s=volume >= average * threshold)
    n_reason = 'CLOSE_ABOVE_20D_HIGH' if result['n'] else 'CLOSE_NOT_ABOVE_20D_HIGH'
    s_reason = 'RVOL_AT_OR_ABOVE_THRESHOLD' if result['s'] else 'RVOL_BELOW_THRESHOLD'
    return finish('OK', f'{n_reason}; {s_reason}')


def run_scan(conn, scan_id, threshold=DEFAULT_THRESHOLD):
    threshold = decimal_value(threshold, positive=True)
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM historical_scans WHERE scan_id=?', (scan_id,)).fetchone():
            raise ValueError('USE_HISTORICAL_SCAN_COMMAND')
        scan = conn.execute('SELECT target_date, symbols, status FROM scans WHERE scan_id=?',
                            (scan_id,)).fetchone()
        if not scan:
            raise ValueError('SCAN_NOT_FOUND')
        if scan[2] not in ('OK', 'PARTIAL', 'FAILED'):
            raise ValueError('SCAN_NOT_FINISHED')
        target = session_date(scan[0])
        symbols = json.loads(scan[1])
        if (not isinstance(symbols, list) or not symbols
                or any(not isinstance(s, str) or not s for s in symbols)
                or len(set(symbols)) != len(symbols)):
            raise ValueError('INVALID_SCAN_SYMBOLS')
        collected = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec='seconds')
        results = {}
        for symbol in symbols:
            observation = conn.execute("""
                SELECT source, http_status, normalized, error_code FROM neo_observations
                WHERE scan_id=? AND endpoint='stockDetail' AND symbol=?
                """, (scan_id, symbol)).fetchone()
            history = conn.execute("""
                SELECT trading_date, high, volume FROM ssi_ohlcv
                WHERE symbol=? AND source='SSI_REST' AND trading_date<?
                ORDER BY trading_date DESC LIMIT ?
                """, (symbol, target.isoformat(), WINDOW)).fetchall()
            result = evaluate(target, observation, history, threshold)
            results[symbol] = result
            conn.execute("""
                INSERT INTO ns_results(scan_id,symbol,calculated_at,threshold,result) VALUES (?,?,?,?,?)
                ON CONFLICT(scan_id,symbol) DO UPDATE SET calculated_at=excluded.calculated_at,
                    threshold=excluded.threshold,result=excluded.result
                """, (scan_id, symbol, collected, format(threshold, 'f'), json.dumps(result)))
    return results


def summarize(results):
    return {'symbols': len(results), 'n_true': sum(r['n'] is True for r in results.values()),
            's_true': sum(r['s'] is True for r in results.values()),
            'both_true': sum(r['n'] is True and r['s'] is True for r in results.values()),
            'statuses': dict(Counter(r['status'] for r in results.values()))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=ROOT / 'strategy_pulse.sqlite3')
    parser.add_argument('--scan-id', required=True)
    parser.add_argument('--threshold', default=DEFAULT_THRESHOLD,
                        help='Design threshold for S (inclusive), not empirically validated.')
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('SQLite file does not exist.')
    try:
        with closing(connect(args.db)) as conn:
            results = run_scan(conn, args.scan_id, args.threshold)
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps({'scan_id': args.scan_id, 'threshold': args.threshold, **summarize(results)}))


if __name__ == '__main__':
    main()
