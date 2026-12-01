import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import requests

from src.neo_api.diagnose_neo import diagnose


class DiagnoseNeoTests(unittest.TestCase):
    target = date(2026, 11, 26)

    def response(self, body, http=200):
        response = MagicMock(status_code=http)
        response.json.return_value = body
        response.__enter__.return_value = response
        return response

    def stock(self, trading_day="26/11/2026"):
        return self.response({"status": 1, "code": "NEOINP000000", "data": {"content": [
            {"marketCode": "HOSE", "symbol": "ACB", "tradingDate": trading_day}
        ]}})

    @patch("src.neo_api.diagnose_neo.neo_headers", return_value={"Authorization": "Bearer private-token"})
    def test_hose_status_and_stock_date(self, _):
        session = MagicMock()
        session.get.side_effect = [
            self.response({"timestamp": "2026-11-26 22:56:45", "message": "private-payload",
                           "data": [{"marketCode": "HNX", "marketStatus": "C"},
                                    {"marketCode": "HOSE", "marketStatus": "PRE"}]}),
            self.stock(),
        ]
        result = diagnose(session, self.target, "ACB")
        market = result["marketStatus"]
        self.assertEqual(market["http_status"], 200)
        self.assertEqual(market["hose_raw"], ["PRE"])
        self.assertEqual(market["parser"], {"marketCode": "HOSE", "marketStatus": "PRE"})
        self.assertEqual(market["response_timestamp"], "2026-11-26 22:56:45")
        self.assertEqual(result["stockDetail"]["parser"]["tradingDate"], "2026-11-26")
        self.assertTrue(result["stockDetail"]["matches_target_date"])
        self.assertTrue(market["queried_at"].endswith("+07:00"))
        self.assertEqual(session.get.call_args_list[0].kwargs["params"], {"marketCode": "HOSE"})
        self.assertNotIn("private", repr(result))

    @patch("src.neo_api.diagnose_neo.neo_headers", return_value={})
    def test_parser_errors_and_timestamp_redaction(self, _):
        session = MagicMock()
        session.get.side_effect = [
            self.response({"timestamp": "private text", "data": [
                {"marketCode": "HOSE", "marketStatus": "C "}
            ]}),
            self.stock("bad-date"),
        ]
        result = diagnose(session, self.target, "ACB")
        market = result["marketStatus"]
        self.assertEqual(market["hose_raw"], ["C "])
        self.assertEqual(market["error"], "MISSING_DUPLICATE_OR_INVALID_MARKET_STATUS")
        self.assertIsNone(market["response_timestamp"])
        self.assertEqual(result["stockDetail"]["error"], "INVALID_TRADING_DATE")

    @patch("src.neo_api.diagnose_neo.neo_headers", return_value={})
    def test_proxy_stops_and_hides_details(self, _):
        session = MagicMock()
        session.get.side_effect = requests.exceptions.ProxyError("10061 private-proxy-url")
        result = diagnose(session, self.target, "ACB")
        self.assertEqual(result["marketStatus"]["error"], "PROXY_ERROR")
        self.assertEqual(result["marketStatus"]["detail"], "CONNECTION_REFUSED")
        self.assertIsNone(result["marketStatus"]["http_status"])
        self.assertNotIn("private-proxy-url", repr(result))
        self.assertNotIn("stockDetail", result)
        session.get.assert_called_once()
