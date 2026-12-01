import unittest
from datetime import date, timedelta
from unittest.mock import Mock, patch

from src.analytics.historical_scan import backfill, historical, windows
from src.data.storage import connect


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.conn = connect(':memory:')
        self.addCleanup(self.conn.close)
        first = date(2026, 9, 1)
        self.days = [(first + timedelta(days=i)).isoformat()
                     for i in range(32) if (first + timedelta(days=i)).weekday() < 5]
        for day in self.days:
            self.conn.execute("INSERT INTO index_daily_closes VALUES ('VNINDEX',?,'SSI_REST','x','100')", (day,))
            for symbol in ('FPT', 'HPG'):
                self.conn.execute("INSERT INTO ssi_ohlcv VALUES (?,?,'SSI_REST','x','10','10','10','10','100','1000')",
                                  (symbol, day))
        self.conn.commit()

    def test_aligned_as_of_and_no_overwrite(self):
        target = self.days[20]
        self.conn.execute("UPDATE ssi_ohlcv SET close='11',volume='150' WHERE trading_date=? AND symbol='FPT'", (target,))
        self.conn.execute("UPDATE ssi_ohlcv SET high='999' WHERE trading_date>?", (target,))
        self.conn.execute("DELETE FROM ssi_ohlcv WHERE symbol='HPG' AND trading_date=?", (self.days[15],))
        self.conn.execute("INSERT INTO scans VALUES ('official','x','x','HOSE','[]',?,'OK')", (target,))
        self.conn.execute("INSERT INTO ns_results VALUES ('official','FPT','x','1.5','{}')")
        self.conn.commit()
        for _ in range(2):
            result = historical(self.conn, ('FPT','HPG'), '2026-11-16', target, target, save=True)
            self.assertEqual(result['coverage'][0]['missing'], ['HPG'])
        official, historical_row, missing = self.conn.execute(
            "SELECT result FROM ns_results ORDER BY scan_id='official' DESC,symbol").fetchall()
        self.assertEqual(official[0], '{}')
        self.assertIn('"n": true, "s": true', historical_row[0])
        self.assertIn('"n": null', missing[0])

    def test_backfill_preserves_existing_dates(self):
        first = date.fromisoformat(self.days[0])
        bar = dict(date=self.days[0], open='90', high='90', low='90', close='90', volume='1', value='90')
        with patch('src.analytics.historical_scan.ssi_headers'), patch('src.analytics.historical_scan.ssi_history', return_value=[bar]) as get, patch('builtins.print'):
            backfill(self.conn, Mock(), ('FPT',), first, first)
            backfill(self.conn, Mock(), ('FPT',), first, first)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(self.conn.execute("SELECT close FROM ssi_ohlcv WHERE symbol='FPT' AND trading_date=?",
                                         (self.days[0],)).fetchone(), ('10',))
        self.assertEqual(len(tuple(windows(first, first + timedelta(days=90)))), 2)

    def test_late_arriving_symbol_stays_in_denominator(self):
        target = self.days[20]
        self.conn.execute("DELETE FROM ssi_ohlcv WHERE symbol='HPG' AND trading_date<?", (target,))
        result = historical(self.conn, ('FPT','HPG'), '2026-11-16', target, target, save=True)
        self.assertEqual(result['coverage'][0]['eligible'], 1)
        self.assertEqual(result['coverage'][0]['missing'], ['HPG'])
        row = self.conn.execute("SELECT result FROM ns_results WHERE symbol='HPG'").fetchone()[0]
        self.assertIn('SSI_SESSIONS_0_OF_20', row)
