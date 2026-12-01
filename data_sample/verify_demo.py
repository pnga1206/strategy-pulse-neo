"""Verify generated data and exercise the five tabs from an offline checkout."""

from contextlib import closing
from datetime import date
from fractions import Fraction
import json
import os
from pathlib import Path
import sqlite3
import sys

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
DEMO = Path(__file__).with_name("simulated.sqlite3")
END = date(2026, 11, 26)
URI = DEMO.as_uri() + "?mode=ro"


def verify_arithmetic(db):
    counts = [0, 0, 0]
    saved = db.execute("""
        SELECT s.target_date,n.symbol,n.result,r.result,m.result FROM ns_results n
        JOIN scans s USING(scan_id)
        JOIN pvrm_relative_results r ON r.scan_id=n.scan_id AND r.symbol=n.symbol
        JOIN pvrm_market_results m ON m.scan_id=n.scan_id
    """).fetchall()
    for day, symbol, pv, rel, market in saved:
        pv, rel, market = map(json.loads, (pv, rel, market))
        bars = db.execute("""
            SELECT close,high,volume FROM ssi_ohlcv WHERE symbol=? AND trading_date<=?
            ORDER BY trading_date DESC LIMIT 21
        """, (symbol, day)).fetchall()
        index = db.execute("""
            SELECT close FROM index_daily_closes WHERE trading_date<=?
            ORDER BY trading_date DESC LIMIT 21
        """, (day,)).fetchall()
        assert len(bars) == len(index) == 21 and pv["status"] == rel["status"] == "OK"
        close, _, volume = map(Fraction, bars[0])
        high = max(Fraction(row[1]) for row in bars[1:])
        rvol = volume * 20 / sum(Fraction(row[2]) for row in bars[1:])
        p, v = close > high, rvol >= Fraction(3, 2)
        assert (pv["n"], pv["s"]) == (p, v)
        assert abs(Fraction(pv["rvol20"]) - rvol) < Fraction(1, 10**25)
        r = 100 * (close / Fraction(bars[-1][0]) - Fraction(index[0][0]) / Fraction(index[-1][0]))
        assert abs(Fraction(rel["r20_pp"]) - r) < Fraction(1, 10**25)
        ma = sum(Fraction(row[0]) for row in index[:20]) / 20
        index_close = Fraction(index[0][0])
        state = "POSITIVE" if index_close > ma else "CAUTIOUS" if index_close < ma else "NEUTRAL"
        assert Fraction(market["ma20"]) == ma and market["status"] == state
        if day == END.isoformat():
            for i, flag in enumerate((p, v, p and v)):
                counts[i] += flag
    return len(saved), counts


def verify_dashboard():
    sys.path.insert(0,str(ROOT))
    os.environ["STRATEGY_PULSE_DB"] = str(DEMO)
    app = AppTest.from_file(str(ROOT / "src" / "app" / "app.py"), default_timeout=30).run()
    assert not app.exception and not app.error
    assert [t.label for t in app.tabs] == [
        "Tổng quan", "Chi tiết mã", "Phân tích lịch sử", "Kiểm chứng", "Phương pháp"]
    assert app.date_input(key="sp_day").value == END
    assert any("DỮ LIỆU MÔ PHỎNG" in item.value for item in app.warning)
    assert sum(len(app.get(kind)) for kind in ("arrow_vega_lite_chart", "vega_lite_chart")) == 4
    options = app.selectbox(key="sp_detail").options
    assert len(options) == 100
    app.selectbox(key="sp_detail").select(options[-1]).run()
    assert not app.exception
    for period in ("3 năm", "5 năm", "Toàn bộ lịch sử", "1 năm"):
        app.selectbox(key="sp_hist_period").select(period).run()
        assert not app.exception and len(app.selectbox(key="sp_history_metric").options) == 4
    app.date_input(key="sp_day").set_value(date(2026, 11, 25)).run()
    assert not app.exception and app.session_state["sp_active_scan"].endswith("2026-11-25")
    app.date_input(key="sp_day").set_value(date(2026, 11, 22)).run()
    assert not app.exception and app.session_state["sp_active_scan"] is None


def main():
    with closing(sqlite3.connect(URI, uri=True)) as db:
        assert db.execute("SELECT purpose FROM simulated_dataset").fetchone() == ("FUNCTIONAL_DEMO_ONLY",)
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        sessions = db.execute("SELECT count(*) FROM historical_scans").fetchone()[0]
        rows, counts = verify_arithmetic(db)
        assert rows == sessions * 100 and sessions > 1
    verify_dashboard()
    print(f"SIMULATED ONLY: {sessions} scans / {rows} stock-sessions; end date P/V/P&V={counts}")
    print("PVRM checked independently; five tabs, four charts and selectors passed AppTest.")


if __name__ == "__main__":
    main()
