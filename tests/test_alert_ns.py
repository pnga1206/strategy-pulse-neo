import json
import unittest
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal

from src.finance.alert_ns import evaluate, run_scan
from src.data.storage import connect, save_neo, save_ssi

TARGET = date(2026, 11, 20)
DAYS = [TARGET - timedelta(days=n) for n in range(1, 32)
        if (TARGET - timedelta(days=n)).weekday() < 5][:20]
HISTORY = [(day.isoformat(), '100', '200') for day in DAYS]


def observation(close='101', volume='300', day=TARGET.isoformat()):
    return ('NEO_REST', 200, json.dumps({'date': day, 'close': close, 'volume': volume}), None)


class AlertTests(unittest.TestCase):
    def test_breakout_high_rvol_and_current_day_excluded(self):
        result = evaluate(TARGET, observation(), HISTORY + [(TARGET.isoformat(), '999', '999')], Decimal('1.5'))
        self.assertEqual((result['n'], result['s'], result['rvol20']), (True, True, '1.5'))
        self.assertEqual(result['previous_20d_high'], '100')
        self.assertEqual(result['average_20d_volume'], '200')

    def test_equal_high_and_low_rvol(self):
        result = evaluate(TARGET, observation(close='100', volume='299'), HISTORY, Decimal('1.5'))
        self.assertEqual((result['status'], result['n'], result['s']), ('OK', False, False))

    def test_missing_or_invalid_has_no_false_signal(self):
        for obs, bars, status, reason in (
            (observation(), HISTORY[:-1], 'INSUFFICIENT_DATA', 'SSI_SESSIONS_19_OF_20'),
            (observation(), [(d, h, '0') for d, h, v in HISTORY], 'INVALID_DATA', 'ZERO_AVERAGE_SSI_VOLUME'),
            (observation(day='2026-11-19'), HISTORY, 'INVALID_DATA', 'NEO_DATE_MISMATCH'),
            (observation(volume=None), HISTORY, 'INSUFFICIENT_DATA', 'MISSING_NEO_VOLUME'),
            (observation(close='NaN'), HISTORY, 'INVALID_DATA', 'INVALID_NEO_CLOSE'),
            (observation(), HISTORY[:-1] + HISTORY[:1], 'INVALID_DATA', 'DUPLICATE_SSI_SESSION'),
        ):
            with self.subTest(reason=reason):
                result = evaluate(TARGET, obs, bars, Decimal('1.5'))
                self.assertEqual((result['status'], result['reason'], result['n'], result['s']),
                                 (status, reason, None, None))

    def test_run_upserts_existing_scan_and_records_missing_symbol(self):
        with closing(connect(':memory:')) as conn:
            with conn:
                conn.execute('INSERT INTO scans VALUES (?,?,?,?,?,?,?)',
                             ('scan', 'start', 'end', 'HOSE', '["HPG","FPT"]', TARGET.isoformat(), 'OK'))
                save_neo(conn, 'scan', 'stockDetail', 'HPG', 'start', 'end', 200, {},
                         json.loads(observation()[2]), None)
            save_ssi(conn, 'HPG', [dict(date=d, open=h, high=h, low=h, close=h, volume=v, value='20000')
                                  for d, h, v in HISTORY], 'now')
            first = run_scan(conn, 'scan')
            second = run_scan(conn, 'scan', '2')
            self.assertTrue(first['HPG']['s'])
            self.assertFalse(second['HPG']['s'])
            self.assertIsNone(second['FPT']['s'])
            self.assertEqual(conn.execute('SELECT count(*) FROM ns_results').fetchone()[0], 2)
            self.assertEqual(conn.execute('SELECT DISTINCT threshold FROM ns_results').fetchall(), [('2',)])
