from datetime import date, timedelta
import unittest
from unittest.mock import Mock, patch

import requests
from src.neo_api.sources import SourceError, get_json, ssi_history, ssi_page


class SSIConnectionTests(unittest.TestCase):
    def test_proxy_failure_is_sanitized(self):
        session = Mock()
        session.post.side_effect = requests.exceptions.ProxyError('WinError 10061 hidden-proxy-url')
        with self.assertRaises(SourceError) as raised:
            get_json(session, 'https://example.invalid', method='post')
        self.assertEqual(raised.exception.code, 'PROXY_ERROR')
        self.assertEqual(raised.exception.detail, 'CONNECTION_REFUSED')
        self.assertIsNone(raised.exception.http)
        self.assertNotIn('hidden-proxy-url', str(raised.exception))

    def test_rate_limit_and_no_retry_for_forbidden(self):
        with patch('src.neo_api.sources.get_json', side_effect=[SourceError('HTTP_ERROR', 429, retry_after=7), {}]), patch('src.neo_api.sources.sleep') as wait:
            self.assertEqual(ssi_page(Mock(), {}, {}, 4), {})
            wait.assert_called_once_with(7)
        with patch('src.neo_api.sources.get_json', side_effect=SourceError('HTTP_ERROR', 403)) as get:
            with self.assertRaises(SourceError):
                ssi_page(Mock(), {}, {}, 4)
            get.assert_called_once()

    def test_paginated_daily_bars_and_duplicate_pages(self):
        start = date(2026, 7, 1)
        periods = [start + timedelta(days=i) for i in range(90)]
        days = [d for d in periods if d.weekday() < 5]
        rows = [dict(symbol='HPG', tradingDate=d.isoformat(), open='10', high='11',
                     low='9', close='10', volume='20', value='200') for d in days]
        with patch('src.neo_api.sources.ssi_page', side_effect=[{'data': rows[:50]}, {'data': rows[50:]}]) as get, patch('src.neo_api.sources.sleep'):
            result = ssi_history(Mock(), 'HPG', start, periods[-1], headers={})
        self.assertEqual([r['date'] for r in result], [d.isoformat() for d in days])
        self.assertEqual([c.args[2]['pageIndex'] for c in get.call_args_list], [1, 2])
        with patch('src.neo_api.sources.ssi_page', return_value={'data': rows[:50]}), patch('src.neo_api.sources.sleep'):
            with self.assertRaisesRegex(SourceError, 'REPEATED_SSI_PAGE'):
                ssi_history(Mock(), 'HPG', start, periods[-1], headers={})

    def test_empty_shape_business_and_ohlc_diagnostics(self):
        day = date(2021, 3, 1)
        malformed = {'data': None, 'message': 'private text'}
        business = {'code': 400, 'data': []}
        bad = {'data': [dict(symbol='BMP', tradingDate=day.isoformat(),
                             open='20', close='20', high='15', low='21',
                             volume='100', value='2000')]}
        cases = [(malformed, 'INVALID_SSI_CONTENT', 0), (business, 'SSI_BUSINESS_ERROR', 0),
                 (bad, 'INVALID_OHLC_RANGE', 1)]
        for body, code, received in cases:
            with self.subTest(code=code), patch('src.neo_api.sources.ssi_page', return_value=body), patch('src.neo_api.sources.sleep'):
                with self.assertRaises(SourceError) as raised:
                    ssi_history(Mock(), 'BMP', day, day, headers={})
                error = raised.exception
                self.assertEqual((error.code, error.http, error.received), (code, 200, received))
                self.assertNotIn('private text', repr(error.evidence))
                if code == 'INVALID_OHLC_RANGE':
                    self.assertEqual(error.evidence['provider_fields']['high'], '15')
                    self.assertIn('HIGH_LT_LOW', error.evidence['rule'])
        with patch('src.neo_api.sources.ssi_page', return_value={'data': []}), patch('src.neo_api.sources.sleep'):
            self.assertEqual(ssi_history(Mock(), 'BMP', day, day, headers={}), [])

    def test_ssi_204_ends_pagination_without_discarding_prior_rows(self):
        first = date(2021, 1, 1)
        days = [first + timedelta(days=i) for i in range(90)
                if (first + timedelta(days=i)).weekday() < 5][:50]
        payload = [dict(symbol='BMP', tradingDate=d.isoformat(), open='10', close='10',
                        high='11', low='9', volume='100', value='1000') for d in days]
        with patch('src.neo_api.sources.ssi_page', side_effect=[{'data': payload}, {'code': 204}]), patch('src.neo_api.sources.sleep'):
            self.assertEqual(len(ssi_history(Mock(), 'BMP', first, days[-1], headers={})), 50)
        with patch('src.neo_api.sources.ssi_page', return_value={'code': 204}), patch('src.neo_api.sources.sleep'):
            self.assertEqual(ssi_history(Mock(), 'BMP', first, days[-1], headers={}), [])
