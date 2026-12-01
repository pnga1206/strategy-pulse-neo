"""Read-only dashboard regression and independent historical reconciliation."""
import json
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app import CATEGORIES, data_metadata, open_readonly, results, saved_context, snapshots
from dashboard_history import RESEARCH_END, history_stats

ROOT = Path(__file__).resolve().parent
DB = ROOT / 'strategy_pulse.sqlite3'
UNIVERSE = json.loads((ROOT / 'vn100_20261116.json').read_text(encoding='utf8'))


class HistoryTests(TestCase):
    def test_reconcile_four_periods_against_python_counts(self):
        # Deliberately bypass the dashboard CTE/window and count the raw saved flags.
        with closing(open_readonly(DB)) as db:
            raw = db.execute("""
                SELECT s.target_date, n.symbol, n.result
                FROM historical_scans h JOIN scans s USING(scan_id)
                JOIN ns_results n USING(scan_id)
                WHERE h.source='SSI_ONLY' AND h.universe_effective_date='2026-11-16'
                AND n.threshold='1.5'
                AND EXISTS (SELECT 1 FROM pvrm_market_results m
                            WHERE m.scan_id=s.scan_id AND m.version='PVRM-1.0')
                ORDER BY s.target_date
            """).fetchall()
            for period, start in (('1 năm', '2025-11-26'), ('3 năm', '2023-11-26'),
                                  ('5 năm', '2021-11-26'), ('Toàn bộ lịch sử', '0001-01-01')):
                with self.subTest(period=period):
                    observed, seen = set(), set()
                    counts = defaultdict(lambda: [0, 0, 0, 0])
                    for day, symbol, payload in raw:
                        if not start <= day <= '2026-11-26':
                            continue
                        self.assertNotIn((day, symbol), seen)
                        seen.add((day, symbol))
                        observed.add(day)
                        saved = json.loads(payload)
                        if saved['status'] != 'OK':
                            continue
                        p, v = saved['n'], saved['s']
                        for index, value in enumerate((1, p, v, p and v)):
                            counts[symbol][index] += value
                    result = history_stats(db, UNIVERSE, period)
                    self.assertEqual(result['sessions'], len(observed))
                    self.assertEqual(result['first'], min(observed))
                    self.assertEqual(result['last'], max(observed))
                    self.assertEqual(len(result['rows']), 100)
                    for row in result['rows']:
                        count, p, v, both = counts[row['symbol']]
                        self.assertEqual([row[k] for k in ('valid', 'p', 'v', 'both')], [count, p, v, both])
                        self.assertLessEqual(both, min(p, v))
                        self.assertEqual(row['either'], p + v - both)
                        for key, value in [('p_rate', p), ('v_rate', v), ('both_rate', both),
                                           ('either_rate', p + v - both), ('coverage', count)]:
                            denominator = len(observed) if key == 'coverage' else count
                            self.assertEqual(row[key], value / denominator if count else None)
                        for k in ('p_rate', 'v_rate', 'both_rate', 'either_rate', 'coverage'):
                            if count:
                                self.assertTrue(0 <= row[k] <= 1)
                            else:
                                self.assertIsNone(row[k])
                    totals = tuple(sum(row[k] for row in result['rows']) for k in ('valid', 'p', 'v', 'both'))
                    print(start, result['first'], result['last'], result['sessions'], totals)

    def test_duplicate_day_cutoff_missing_and_incompatible(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript("""
              CREATE TABLE scans(scan_id,target_date,started_at);
              CREATE TABLE ns_results(scan_id,symbol,result,threshold);
              CREATE TABLE pvrm_market_results(scan_id,version);
              CREATE TABLE historical_scans(scan_id,source,universe_effective_date);
            """)
            for scan, day, threshold, version, source, symbols in (
                ('best', '2026-11-26', '1.5', 'PVRM-1.0', 'SSI_ONLY', ['AAA','BBB']),
                ('duplicate', '2026-11-26', '1.5', 'PVRM-1.0', 'SSI_ONLY', ['AAA']),
                ('later', '2026-11-27', '1.5', 'PVRM-1.0', 'SSI_ONLY', ['AAA']),
                ('old', '2026-11-25', '1.5', 'PVRM-0.9', 'SSI_ONLY', ['AAA']),
                ('mixed', '2026-11-24', '2.0', 'PVRM-1.0', 'SSI_ONLY', ['AAA']),
                ('neo', '2026-11-23', '1.5', 'PVRM-1.0', 'NEO_SSI', ['AAA']),
            ):
                db.execute('INSERT INTO scans VALUES(?,?,?)', (scan, day, day))
                db.execute('INSERT INTO historical_scans VALUES(?,?,?)', (scan, source, '2026-11-16'))
                db.execute('INSERT INTO pvrm_market_results VALUES(?,?)', (scan, version))
                for symbol in symbols:
                    raw = '{"status":"OK","n":true,"s":true}' if symbol == 'AAA' else '{"status":"INSUFFICIENT_DATA"}'
                    db.execute('INSERT INTO ns_results VALUES(?,?,?,?)', (scan, symbol, raw, threshold))
            result = history_stats(db, {**UNIVERSE, 'symbols':['AAA','BBB','CCC']}, '1 năm')
            self.assertEqual(result['sessions'], 1)
            self.assertEqual([r['valid'] for r in result['rows']], [1,0,0])
            self.assertEqual([r['coverage'] for r in result['rows']], [1,None,None])
            self.assertEqual([r['both_rate'] for r in result['rows']], [1,None,None])
            empty = history_stats(db, {**UNIVERSE, 'symbols':['CCC']}, '1 năm')
            self.assertEqual(empty['sessions'], 0)
            self.assertIsNone(empty['rows'][0]['coverage'])


class DashboardTests(TestCase):
    def test_date_selection_tabs_and_provenance(self):
        from datetime import date

        with patch.dict(os.environ, {'STRATEGY_PULSE_DB': str(DB)}):
            app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=45).run()
            self.assertFalse(app.exception)
            self.assertEqual([x.label for x in app.tabs],
                             ['Tổng quan','Chi tiết mã','Phân tích lịch sử','Kiểm chứng','Phương pháp'])
            self.assertEqual(app.date_input(key='sp_day').value, RESEARCH_END)
            self.assertTrue(any('Dữ liệu mới nhất' in c.value for c in app.caption))
            active = app.session_state['sp_active_scan']
            self.assertEqual(app.code[0].value, active)
            with closing(open_readonly(DB)) as db:
                scan = next(s for s in snapshots(db) if s[0] == active)
                metadata = data_metadata(db, scan, results(db, active))
                self.assertIn('CROSS_SOURCE_EOD_VERIFIED', metadata['Phương pháp xác minh'])
            app.date_input(key='sp_day').set_value(date(2026,11,19)).run()
            self.assertFalse(app.exception)
            self.assertTrue(app.session_state['sp_active_scan'].startswith('SSI_ONLY:'))
            self.assertTrue(any('19/11/2026 · SSI_ONLY' in c.value for c in app.caption))
            self.assertEqual(app.code[0].value, app.session_state['sp_active_scan'])
            app.date_input(key='sp_day').set_value(date(2026,11,22)).run()
            self.assertFalse(app.exception)
            self.assertIsNone(app.session_state['sp_active_scan'])
            self.assertTrue(any('22/11/2026' in i.value for i in app.info))
            next(b for b in app.button if b.label == 'Phiên mới nhất').click().run()
            self.assertFalse(app.exception)
            with closing(open_readonly(DB)) as db:
                self.assertIn(app.session_state['sp_active_scan'],
                              [s[0] for s in snapshots(db) if s[1] == snapshots(db)[0][1]])
            next(b for b in app.button if b.label == 'Về ngày chốt nghiên cứu').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['sp_active_scan'], active)
            self.assertEqual(app.date_input(key='sp_day').value, RESEARCH_END)
            app.date_input(key='sp_day').set_value(date(2026,11,20)).run()
            self.assertFalse(app.exception)
            with closing(open_readonly(DB)) as db:
                scan = next(s for s in snapshots(db) if s[0] == app.session_state['sp_active_scan'])
                pv = results(db, scan[0])
                self.assertEqual(sum(r['category'] != CATEGORIES[-1] for r in pv), 100)
                market, _ = saved_context(db, scan[0], scan[1])
                self.assertIsNotNone(market['previous_close'])
                self.assertIn('Chưa có bằng chứng', data_metadata(db, scan, pv)['Phương pháp xác minh'])
            for period in ('3 năm','5 năm','Toàn bộ lịch sử'):
                app.selectbox(key='sp_hist_period').select(period).run()
                self.assertFalse(app.exception)
