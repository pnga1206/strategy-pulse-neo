import io
import json
import unittest
from contextlib import closing, redirect_stdout
from datetime import date
from unittest.mock import patch
from uuid import uuid4

import src.data.eod_scanner as scanner
import src.data.eod_storage as storage
from src.data.eod_evidence import CROSS_SOURCE, read_audit, verify_pairs
from src.data.storage import connect, save_neo


class CrossSourceTests(unittest.TestCase):
    target = date(2026, 11, 26)
    audit = scanner.ROOT / "reports" / "neo_ssi_audit_2026-11-26_27a8702e93ae"

    def setUp(self):
        self.symbols = scanner.load_vn100(self.target)
        self.neo, _, self.bars, _ = read_audit(self.audit, self.target, self.symbols)

    def test_actual_capture_and_rejected_inputs(self):
        verify_pairs(self.target, self.symbols, self.neo, self.bars)
        symbol = self.symbols[0]
        invalid = [
            ({**self.neo, symbol: dict(self.neo[symbol], tradingDate="2026-11-25")}, self.bars),
            ({**self.neo, symbol: dict(self.neo[symbol], queried_at="2026-11-26T08:00:00+07:00")},
             self.bars),
            (self.neo, {key: bar for key, bar in self.bars.items() if key != symbol}),
            (self.neo, {**self.bars, symbol: dict(self.bars[symbol], low="0")}),
            (self.neo, {**self.bars, symbol: dict(self.bars[symbol], volume="1")}),
        ]
        for position, (neo, ssi) in enumerate(invalid):
            with self.subTest(position=position), self.assertRaises(ValueError):
                verify_pairs(self.target, self.symbols, neo, ssi)

    def test_archive_rejects_duplicate_and_invalid_snapshot(self):
        folder = scanner.ROOT / f".test-evidence-{uuid4().hex}"
        folder.mkdir()
        try:
            for path in self.audit.iterdir():
                (folder / path.name).write_bytes(path.read_bytes())
            path = folder / "neo_stock_detail.jsonl"
            rows = path.read_text(encoding="utf-8").splitlines()
            path.write_text("\n".join([*rows, rows[0]]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_audit(folder, self.target, self.symbols)
            first = json.loads(rows[0])
            first["http_status"] = 201
            path.write_text("\n".join([json.dumps(first), *rows[1:]]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid NEO"):
                read_audit(folder, self.target, self.symbols)
        finally:
            for path in folder.iterdir():
                path.unlink()
            folder.rmdir()

    def test_live_pre_verifies_and_preserves_actual_status(self):
        scan_id = "live-pre"
        day = self.target.isoformat()
        with closing(connect(":memory:")) as staged, staged:
            staged.execute("INSERT INTO scans VALUES (?, ?, ?, 'HOSE', ?, ?, 'OK')",
                           (scan_id, day, day, json.dumps(self.symbols), day))
            status = {"marketCode": "HOSE", "marketStatus": "PRE"}
            captured = f"{day}T23:30:00+07:00"
            save_neo(staged, scan_id, "marketStatus", "", captured, captured, 200, status, status, None)
            for symbol, row in self.neo.items():
                raw = dict(row["fields"], tradingDate=day)
                save_neo(staged, scan_id, "stockDetail", symbol, row["queried_at"], row["queried_at"],
                         200, raw, {"volume": raw["totalTradingVolume"]}, None)
            self.assertEqual(scanner.verify_neo(staged, scan_id), "PRE")
            with patch.object(scanner, "ssi_headers", return_value={}), \
                 patch.object(scanner, "daily_bar", side_effect=lambda _, __, symbol, ___: self.bars[symbol]):
                scanner.verify_live_pre(staged, scan_id, None, self.target, self.symbols,
                                        self.bars["VNINDEX"]["close"])
            rows = dict(staged.execute("SELECT endpoint,normalized FROM neo_observations WHERE symbol=''"))
            self.assertEqual(json.loads(rows["marketStatus"]), status)
            self.assertEqual(json.loads(rows["eodVerification"])["method"], CROSS_SOURCE)

    def test_recovery_rollback_then_idempotent_publish(self):
        folder = scanner.ROOT / f".test-recovery-{uuid4().hex}"
        folder.mkdir()
        day = self.target.isoformat()
        try:
            with closing(connect(":memory:")) as main, closing(storage.open_db(
                scanner.ROOT / "strategy_pulse.sqlite3", "ro"
            )) as fixture, redirect_stdout(io.StringIO()):
                dates = tuple(d for d in storage.index_dates(fixture, day) if d < day)[:20]
                with main:
                    for table in ("index_daily_closes", "ssi_ohlcv"):
                        storage.copy_rows(fixture, main, table, "trading_date BETWEEN ? AND ? AND trading_date<>?",
                                          (dates[-1], dates[0], "2026-11-25") if table == "ssi_ohlcv"
                                          else (dates[-1], dates[0], day))
                real_check = storage.check_scan

                def fail_post_insert(db, target, scan_id, *, calculated):
                    if db is main and calculated:
                        raise ValueError("forced rollback")
                    return real_check(db, target, scan_id, calculated=calculated)

                def mock_bar(_, __, symbol, missing):
                    self.assertEqual(missing.isoformat(), "2026-11-25")
                    return dict(self.bars[symbol], date=missing.isoformat())

                with patch.object(scanner, "ssi_headers", return_value={}), \
                     patch.object(scanner, "daily_bar", side_effect=mock_bar) as fetch:
                    with patch.object(storage, "check_scan", side_effect=fail_post_insert), \
                         self.assertRaisesRegex(ValueError, "forced rollback"):
                        scanner.recover_audit(main, folder, self.target, self.audit)
                    self.assertIsNone(storage.prior_result(main, day))
                    self.assertIsNone(storage.index_row(main, day))
                    self.assertEqual(scanner.recover_audit(main, folder, self.target, self.audit), "SAVED")
                    self.assertEqual(scanner.recover_audit(main, folder, self.target, self.audit), "ALREADY_SAVED")
                    self.assertEqual(fetch.call_count, 200)
                result = storage.prior_result(main, day)
                self.assertIsNone(result["HOSE_status_at_request"])
                self.assertEqual(result["eod_provenance"]["method"], CROSS_SOURCE)
                self.assertEqual(result["dashboard_latest_date"], day)
                self.assertEqual(result["valid"], 100)
        finally:
            for path in folder.iterdir():
                path.unlink()
            folder.rmdir()
