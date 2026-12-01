"""Offline EOD scheduler and SQLite publication tests."""
import io
import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import src.data.eod_scanner as scanner
import src.data.eod_storage as storage
from src.finance.alert_ns import run_scan
from src.finance.pvrm_rm import calculate
from src.neo_api.sources import SourceError, VN
from src.data.storage import connect, save_neo


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = scanner.ROOT / f".test-eod-{uuid4().hex}"
        self.runtime.mkdir()
        self.addCleanup(self.clean_runtime)
        self.main = connect(":memory:")
        self.addCleanup(self.main.close)
        self.output = redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
        self.day = date(2026, 11, 23)

    def clean_runtime(self):
        for path in self.runtime.iterdir():
            path.unlink()
        self.runtime.rmdir()

    def at(self, hour, minute, day=None, **mode):
        day = day or self.day
        now = datetime(day.year, day.month, day.day, hour, minute, tzinfo=VN)
        return scanner.dispatch(self.main, self.runtime, now, **mode)

    def events(self):
        return [json.loads(line) for line in (self.runtime / "events.jsonl").read_text().splitlines()]

    def test_ready_first_slot_and_already_saved(self):
        with patch.object(scanner, "neo_date", return_value=(self.day, {})) as neo, \
             patch.object(scanner, "scan_day", return_value={"scan_id": "ready"}), \
             patch.object(scanner, "prior_result", side_effect=(None, {"scan_id": "ready"})):
            self.assertEqual(self.at(15, 15, scheduled=True), "SAVED")
            self.assertEqual(self.at(15, 30, scheduled=True), "ALREADY_SAVED")
        self.assertEqual(neo.call_count, 1)
        self.assertEqual(self.events()[0]["slot"], "15:15")

    def test_ready_on_retry_and_duplicate_slot(self):
        stale = date(2026, 11, 20)
        with patch.object(scanner, "neo_date", side_effect=((stale, {}), (self.day, {}))) as neo, \
             patch.object(scanner, "latest_covered", return_value=stale), \
             patch.object(scanner, "scan_day", return_value={"scan_id": "retry"}) as scan:
            self.assertEqual(self.at(15, 15, scheduled=True), "RETRY")
            self.assertEqual(self.at(15, 16, scheduled=True), "SKIPPED")
            self.assertEqual(self.at(15, 30, scheduled=True), "SAVED")
        self.assertEqual(neo.call_count, 2)
        scan.assert_called_once()

    def test_not_ready_through_1630_and_reconnect(self):
        with patch.object(scanner, "neo_date", side_effect=SourceError("PROXY_ERROR")) as neo, \
             patch.object(scanner, "scan_day") as scan:
            for hour, minute in ((15, 15), (15, 30), (15, 45), (16, 0), (16, 30)):
                self.assertEqual(self.at(hour, minute, scheduled=True), "RETRY")
            self.assertEqual(self.at(17, 0, scheduled=True), "SKIPPED")
        self.assertEqual(neo.call_count, 5)
        scan.assert_not_called()
        with patch.object(scanner, "neo_date", return_value=(self.day, {})), \
             patch.object(scanner, "scan_day", return_value={"scan_id": "reconnect"}):
            self.assertEqual(self.at(17, 1, resume=True), "SAVED")

    def test_weekend_and_unconfirmed_holiday(self):
        with patch.object(scanner, "neo_date") as neo:
            self.assertEqual(self.at(16, 0, self.day, requested=date(2026, 11, 22)), "SKIPPED")
            neo.assert_not_called()
        with patch.object(scanner, "neo_date", return_value=(self.day, {})), \
             patch.object(scanner, "ssi_history", return_value=[]), \
             patch.object(scanner, "collect_neo") as collect:
            self.assertEqual(self.at(15, 15, scheduled=True), "RETRY")
            collect.assert_not_called()
        self.assertIn("holiday is unconfirmed", self.events()[-1]["reason"])

    def test_token_and_wrong_source_date(self):
        with patch.object(scanner, "neo_date", side_effect=SourceError("HTTP_ERROR", 401)) as neo:
            self.assertEqual(self.at(15, 15, scheduled=True), "FAILED")
            self.assertEqual(self.at(15, 30, scheduled=True), "SKIPPED")
            neo.assert_called_once()
        with patch.object(scanner, "neo_date", return_value=(date(2026, 11, 20), {})), \
             patch.object(scanner, "scan_day") as scan:
            self.assertEqual(self.at(15, 30, requested=self.day), "RETRY")
            scan.assert_not_called()

    def test_retry_logs_market_evidence_before_stage_cleanup(self):
        provider_timestamp = "2026-11-23 22:56:45"

        def neo_response(_, url, *, headers, params):
            if url.endswith("/marketStatus"):
                return {"timestamp": provider_timestamp, "message": "private text",
                        "data": [{"marketCode": "HOSE", "marketStatus": "PRE"}]}
            return {"status": 1, "code": "NEOINP000000", "data": {"content": [
                {"marketCode": "HOSE", "symbol": symbol, "tradingDate": self.day.isoformat(),
                 "closePrice": 10000, "totalTradingVolume": 100}
                for symbol in params["symbols"].split(",")
            ]}}

        with patch.object(scanner, "neo_date", return_value=(self.day, {})), \
             patch.object(scanner, "ssi_history", return_value=[{"date": self.day.isoformat()}] * 21), \
             patch("src.data.scan.get_json", side_effect=neo_response), patch("src.data.scan.sleep"), \
             patch("src.data.scan.stamp", return_value=f"{self.day.isoformat()}T14:00:00+07:00"), \
             patch.object(scanner, "collect_ssi") as collect_ssi:
            self.assertEqual(self.at(22, 56, requested=self.day), "RETRY")
        collect_ssi.assert_not_called()
        event, = self.events()
        self.assertIn("capture must be after HOSE trading", event["reason"])
        self.assertNotIn("eod_verification_method", event)
        self.assertEqual(event["neo_observed_date"], self.day.isoformat())
        self.assertEqual(event["neo_market_status"], "PRE")
        self.assertEqual(event["neo_market_http_status"], 200)
        self.assertEqual(event["neo_market_response_timestamp"], provider_timestamp)
        self.assertTrue(event["neo_market_queried_at"].endswith("+07:00"))
        self.assertTrue(event["neo_market_received_at"].endswith("+07:00"))
        self.assertNotIn("private text", repr(event))
        self.assertEqual(list(self.runtime.glob("*.sqlite3")), [])
        self.assertIsNone(storage.prior_result(self.main, self.day.isoformat()))

    def test_non_closed_market_statuses_cannot_verify_eod(self):
        scan_id = "market-status-validation"
        with closing(connect(":memory:")) as staged:
            symbols = scanner.load_vn100(self.day)
            with staged:
                staged.execute("INSERT INTO scans VALUES (?, ?, NULL, ?, ?, ?, ?)",
                               (scan_id, self.day.isoformat(), "HOSE", json.dumps(symbols),
                                self.day.isoformat(), "OK"))
                for symbol in (*symbols, ""):
                    endpoint = "stockDetail" if symbol else "marketStatus"
                    save_neo(staged, scan_id, endpoint, symbol, "", "", 200, {},
                             {"volume": "100"} if symbol else {}, None)
            for code in ("ATO", "LO", "ATC", "PT", "PLO", "XYZ"):
                with self.subTest(code=code):
                    staged.execute("UPDATE neo_observations SET normalized=? WHERE symbol=''",
                                   (json.dumps({"marketCode": "HOSE", "marketStatus": code}),))
                    with self.assertRaisesRegex(scanner.Retry, "HOSE closed"):
                        scanner.verify_neo(staged, scan_id)

    def test_boot_catchup_and_late_missed_trigger(self):
        prior = date(2026, 11, 20)
        with patch.object(scanner, "neo_date", return_value=(prior, {})), \
             patch.object(scanner, "scan_day", return_value={"scan_id": "boot"}) as scan:
            self.assertEqual(self.at(9, 0, resume=True), "SAVED")
            self.assertEqual(scan.call_args.args[3], prior)
        with patch.object(scanner, "neo_date", return_value=(self.day, {})), \
             patch.object(scanner, "scan_day", return_value={"scan_id": "late"}):
            self.assertEqual(self.at(16, 51, scheduled=True), "SAVED")
        self.assertEqual(self.events()[-1]["slot"], "16:30")

    def test_cross_process_lock(self):
        script = """
from pathlib import Path
import sys
from src.data.eod_scanner import Busy, exclusive
try:
    with exclusive(Path(sys.argv[1])):
        raise SystemExit(2)
except Busy:
    raise SystemExit(0)
"""
        lock = self.runtime / "scanner.lock"
        with scanner.exclusive(lock):
            result = subprocess.run([sys.executable, "-B", "-c", script, str(lock)], cwd=scanner.ROOT)
        self.assertEqual(result.returncode, 0)
        with scanner.exclusive(lock):
            pass

    def test_scan_day_pipeline_with_archived_responses(self):
        day = date(2026, 11, 20)
        scan_id = "78ab22b1b9144909a1e959059b2f0daa"
        symbols = scanner.load_vn100(day)
        timings = {}
        closed = False
        with closing(storage.open_db(scanner.ROOT / "strategy_pulse.sqlite3", "ro")) as old:
            index = [dict(date=day, close=close) for day, close in old.execute("""
                SELECT trading_date,close FROM index_daily_closes
                WHERE index_code='VNINDEX' AND trading_date BETWEEN '2026-10-23' AND '2026-11-20'
                ORDER BY trading_date
            """)]

            def replay_neo(db, _, __, target, **kwargs):
                self.assertEqual(target, day)
                with db:
                    for table in ("scans", "neo_observations"):
                        storage.copy_rows(old, db, table, "scan_id=?", (scan_id,))
                    db.execute(
                        "UPDATE neo_observations SET normalized=? WHERE scan_id=? AND endpoint='marketStatus'",
                        (json.dumps({"marketCode": "HOSE", "marketStatus": "C" if closed else "LO"}),
                         scan_id),
                    )
                return scan_id, "OK"

            def replay_ssi(db, _, __, ___, start, end, *, fail_fast):
                self.assertTrue(fail_fast)
                self.assertEqual((start.isoformat(), end.isoformat()), ("2026-10-23", "2026-11-19"))
                with db:
                    storage.copy_rows(old, db, "ssi_scan_results", "scan_id=?", (scan_id,))
                    storage.copy_rows(old, db, "ssi_ohlcv", "trading_date BETWEEN ? AND ?",
                                      (start.isoformat(), end.isoformat()))

            with patch.object(scanner, "ssi_history", return_value=index), \
                 patch.object(scanner, "collect_neo", side_effect=replay_neo), \
                 patch.object(scanner, "collect_ssi", side_effect=replay_ssi):
                with self.assertRaisesRegex(scanner.Retry, "HOSE closed"):
                    scanner.scan_day(self.main, self.runtime, None, day, symbols, {}, timings.update)
                self.assertIsNone(storage.prior_result(self.main, day.isoformat()))
                closed = True
                result = scanner.scan_day(self.main, self.runtime, None, day, symbols, {}, timings.update)
        self.assertEqual(result["valid"], 100)
        self.assertTrue(Path(result["backup"]).is_file())
        self.assertEqual(set(timings), {"neo_ready_at", "ssi_vnindex_ready_at", "ssi_ready_at",
                                       "eod_verification_method"})
        self.assertEqual(timings["eod_verification_method"], "MARKET_CLOSED_STATUS")
        self.assertEqual(storage.prior_result(self.main, day.isoformat())["scan_id"], scan_id)


class PublicationTests(unittest.TestCase):
    """Replay real historical inputs from a read-only fixture into SQLite memory."""

    def test_replay_missing_symbol_rollback_and_history(self):
        day = "2026-11-20"
        scan_id = "78ab22b1b9144909a1e959059b2f0daa"
        path = scanner.ROOT / "strategy_pulse.sqlite3"
        with closing(storage.open_db(path, "ro")) as old, closing(connect(":memory:")) as stage, \
             closing(sqlite3.connect(":memory:")) as main, closing(sqlite3.connect(":memory:")) as backup:
            golden = storage.prior_result(old, day)
            self.assertIsNotNone(golden)
            absent_key = ("ACB", "2026-11-19")
            old.backup(main)
            main.execute("PRAGMA foreign_keys=ON")
            with main:
                for table in reversed(storage.TABLES):
                    main.execute(f"DELETE FROM {table} WHERE scan_id=?", (scan_id,))
                main.execute("DELETE FROM index_daily_closes WHERE index_code='VNINDEX' AND trading_date=?", (day,))
                main.execute("DELETE FROM ssi_ohlcv WHERE symbol=? AND trading_date=?", absent_key)
            main.backup(backup)
            with stage:
                for table in ("scans", "neo_observations", "ssi_scan_results"):
                    storage.copy_rows(old, stage, table, "scan_id=?", (scan_id,))
                storage.copy_rows(old, stage, "ssi_ohlcv", "trading_date BETWEEN ? AND ?",
                                  ("2026-10-19", "2026-11-19"))
                storage.copy_rows(old, stage, "index_daily_closes", "trading_date BETWEEN ? AND ?",
                                  ("2026-10-19", day))
                bad = stage.execute("""
                    SELECT symbol,trading_date FROM ssi_ohlcv WHERE trading_date='2026-11-18' LIMIT 1
                """).fetchone()
                stage.execute("DELETE FROM ssi_ohlcv WHERE symbol=? AND trading_date=?", bad)
            symbols = set(scanner.load_vn100(date.fromisoformat(day)))
            with self.assertRaisesRegex(ValueError, "SSI stock window mismatch"):
                storage.reconcile_reference(backup, stage, day, symbols)
            with stage:
                storage.copy_rows(old, stage, "ssi_ohlcv", "symbol=? AND trading_date=?", bad)
            storage.reconcile_reference(backup, stage, day, symbols)
            run_scan(stage, scan_id)
            calculate(stage, scan_id)

            with main:
                main.execute("UPDATE ssi_ohlcv SET close='1' WHERE symbol=? AND trading_date=?", bad)
            with self.assertRaisesRegex(ValueError, "changed since backup"):
                storage.publish(main, backup, stage, day, scan_id)
            backup.backup(main)
            original = storage.copy_rows

            def fail_after_inserts(source, dest, table, where, params):
                if table == "pvrm_market_results":
                    raise sqlite3.OperationalError("test rollback")
                return original(source, dest, table, where, params)

            with patch.object(storage, "copy_rows", side_effect=fail_after_inserts):
                with self.assertRaisesRegex(sqlite3.OperationalError, "test rollback"):
                    storage.publish(main, backup, stage, day, scan_id)
            self.assertTrue(storage.same_snapshot(main, backup))

            result = storage.publish(main, backup, stage, day, scan_id)
            self.assertEqual(result, golden)
            for table in ("ns_results", "pvrm_relative_results", "pvrm_market_results"):
                self.assertEqual(old.execute(
                    f"SELECT result FROM {table} WHERE scan_id=? ORDER BY result", (scan_id,)
                ).fetchall(), main.execute(
                    f"SELECT result FROM {table} WHERE scan_id=? ORDER BY result", (scan_id,)
                ).fetchall())
            self.assertEqual(storage.prior_result(main, day), result)
            self.assertIsNotNone(main.execute(
                "SELECT 1 FROM ssi_ohlcv WHERE symbol=? AND trading_date=?", absent_key
            ).fetchone())
            with main:
                for table in reversed(storage.TABLES):
                    main.execute(f"DELETE FROM {table} WHERE scan_id=?", (scan_id,))
                main.execute("DELETE FROM index_daily_closes WHERE index_code='VNINDEX' AND trading_date=?", (day,))
                main.execute("DELETE FROM ssi_ohlcv WHERE symbol=? AND trading_date=?", absent_key)
            self.assertTrue(storage.same_snapshot(main, backup))


if __name__ == "__main__":
    unittest.main()
