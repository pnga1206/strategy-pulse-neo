import json
import unittest
from contextlib import closing
from datetime import date
from unittest.mock import Mock, patch

from src.data.scan import collect_neo, load_vn100
from src.neo_api.sources import SourceError, normalize_candles, normalize_status, normalize_stock
from src.data.storage import connect, save_ssi

DAY = date(2026, 11, 20)
STOCK = {'symbol': 'HPG', 'marketCode': 'HOSE', 'closePrice': '20450',
         'tradingDate': '20/11/2026', 'bidPrice1': '20400', 'bidVol1': 500,
         'unrelated': 'SYNTHETIC_SECRET'}
CANDLE = {'symbol': 'HPG', 'tradingDate': '2026/11/20 00:00:00',
          'open': '20000', 'high': '21000', 'low': '19900', 'close': '20450',
          'volume': '1000', 'value': '20450000'}


class Tests(unittest.TestCase):
    def test_stock_projection_duplicate_and_stale(self):
        raw, data, error = normalize_stock([STOCK], 'HPG', 'HOSE', DAY)
        self.assertEqual(data, {'date': '2026-11-20', 'close': '20450'})
        self.assertIsNone(error)
        self.assertNotIn('unrelated', raw)
        self.assertEqual(normalize_stock([STOCK, STOCK], 'HPG', 'HOSE', DAY)[2],
                         'MISSING_OR_DUPLICATE_STOCK')
        self.assertEqual(normalize_stock([STOCK], 'HPG', 'HOSE', date(2026, 11, 23))[2],
                         'STALE_TRADING_DATE')

    def test_market_status_rejects_missing_wrong_and_bad_envelope(self):
        row = {'marketCode': 'HOSE', 'marketStatus': 'LO'}
        self.assertEqual(normalize_status({'data': [row]}, 'HOSE'), row)
        for body in ({'data': [row, row]}, {'data': [{'marketCode': 'HNX'}]},
                     {'status': 0, 'data': [row]}, {'data': {'content': [row]}}):
            with self.assertRaises(SourceError):
                normalize_status(body, 'HOSE')

    def test_scan_real_control_flow_uses_two_mock_gets_and_records_invalid_200(self):
        http = Mock()
        def reply(body):
            response = Mock(status_code=200)
            response.json.return_value = body
            ctx = Mock()
            ctx.__enter__ = Mock(return_value=response)
            ctx.__exit__ = Mock(return_value=False)
            return ctx
        http.get.side_effect = [
            reply({'data': [{'marketCode': 'HOSE', 'marketStatus': 'ATC', 'token': 'SYNTHETIC_SECRET'}]}),
            reply({'status': 1, 'code': 'NEOINP000000', 'data': {'content': [STOCK]}}),
            reply({'data': []}),
            reply({'status': 0, 'data': {'content': [STOCK]}}),
        ]
        with closing(connect(':memory:')) as db, patch('src.data.scan.sleep'):
            auth = lambda _: {'Authorization': 'SYNTHETIC_SECRET'}
            first, state = collect_neo(db, http, ('HPG', 'FPT'), DAY, authenticate=auth)
            self.assertEqual(state, 'PARTIAL')
            second, state = collect_neo(db, http, ('HPG',), DAY, authenticate=auth)
            self.assertEqual(state, 'FAILED')
            rows = db.execute('SELECT symbol, raw_market, error_code FROM neo_observations WHERE scan_id=?',
                              (first,)).fetchall()
            self.assertIn(('FPT', '{}', 'MISSING_OR_DUPLICATE_STOCK'), rows)
            self.assertNotIn('SYNTHETIC_SECRET', '\n'.join(db.iterdump()))
            self.assertEqual(json.loads(next(r[1] for r in rows if r[0] == 'HPG'))['closePrice'], '20450')
            self.assertEqual(db.execute('SELECT http_status,error_code FROM neo_observations WHERE scan_id=? ORDER BY endpoint',
                                        (second,)).fetchall(),
                             [(200, 'MISSING_DUPLICATE_OR_INVALID_MARKET_STATUS'), (200, 'INVALID_STOCK_ENVELOPE')])
        self.assertEqual(http.get.call_count, 4)

    def test_ssi_date_validation_and_idempotent_storage(self):
        bars = normalize_candles([CANDLE, CANDLE], 'HPG', DAY, DAY)
        self.assertEqual(len(bars), 1)
        self.assertEqual(normalize_candles([CANDLE], 'HPG', DAY, date(2026, 11, 19)), [])
        with self.assertRaises(SourceError):
            normalize_candles([CANDLE, {**CANDLE, 'close': '20300'}], 'HPG', DAY, DAY)
        with closing(connect(':memory:')) as db:
            save_ssi(db, 'HPG', bars, 'first')
            save_ssi(db, 'HPG', [{**bars[0], 'close': '20300'}], 'second')
            self.assertEqual(db.execute('SELECT symbol,trading_date,close,collected_at FROM ssi_ohlcv').fetchall(),
                             [('HPG', '2026-11-20', '20300', 'second')])



    def test_vn100_batches_missing_symbol_and_rerun(self):
        symbols = load_vn100(DAY)
        calls = []
        def market(_session, url, **kwargs):
            if url.endswith('marketStatus'):
                return {'data': [{'marketCode': 'HOSE', 'marketStatus': 'PRE'}]}
            batch = kwargs['params']['symbols'].split(',')
            calls.append(batch)
            return {'status': 1, 'code': 'NEOINP000000', 'data': {'content': [
                {**STOCK, 'symbol': symbol, 'totalTradingVolume': '10000'}
                for symbol in batch if symbol != symbols[0]]}}

        bars = [{'date': '2026-11-19', **{key: CANDLE[key] for key in
                 ('open', 'high', 'low', 'close', 'volume', 'value')}}]
        def history(_session, symbol, *_args, **_kwargs):
            if symbol == symbols[1]:
                raise SourceError('INVALID_SSI_CONTENT', 200)
            return bars

        with closing(connect(':memory:')) as db, patch('src.data.scan.sleep'), patch('builtins.print'), \
                patch('src.data.scan.get_json', side_effect=market), patch('src.data.scan.ssi_headers', return_value={}), \
                patch('src.data.scan.ssi_history', side_effect=history):
            runs = [collect_neo(db, None, symbols, DAY, authenticate=lambda _: {},
                                history_window=(DAY, DAY)) for _ in range(2)]
            self.assertEqual([state for _, state in runs], ['PARTIAL', 'PARTIAL'])
            self.assertNotEqual(runs[0][0], runs[1][0])
            self.assertEqual([len(batch) for batch in calls], [10] * 20)
            self.assertEqual(db.execute('SELECT count(*) FROM ssi_ohlcv').fetchone()[0], 99)
            self.assertEqual(db.execute("SELECT count(*) FROM ssi_scan_results WHERE status='ERROR'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM neo_observations WHERE error_code='MISSING_OR_DUPLICATE_STOCK'").fetchone()[0], 2)
            raw = db.execute("SELECT normalized FROM neo_observations WHERE symbol=? LIMIT 1", (symbols[2],)).fetchone()[0]
            self.assertEqual(json.loads(raw)['volume'], '10000')

if __name__ == '__main__':
    unittest.main()
