"""Generate an offline SQLite demo without reading market data or calling APIs."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.analytics.dashboard_history import RESEARCH_END
from src.analytics.historical_scan import historical, universe
from src.data.storage import connect

OUTPUT = Path(__file__).with_name("simulated.sqlite3")


def main():
    symbols, effective = universe()
    sessions = sorted(RESEARCH_END - timedelta(days=n) for n in range(48)
                      if (RESEARCH_END - timedelta(days=n)).weekday() < 5)
    end = sessions[-1].isoformat()
    stamp = end + "T16:00:00+07:00"

    # Reserve only the demo path. A second invocation leaves the existing file intact.
    try:
        OUTPUT.touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit("Demo already exists: data_sample/simulated.sqlite3")

    try:
        with closing(connect(OUTPUT)) as db:
            with db:
                db.execute("CREATE TABLE simulated_dataset (purpose TEXT NOT NULL)")
                db.execute("INSERT INTO simulated_dataset VALUES ('FUNCTIONAL_DEMO_ONLY')")
                for step, session in enumerate(sessions):
                    day = session.isoformat()
                    db.execute("INSERT INTO index_daily_closes VALUES ('VNINDEX',?,'SSI_REST',?,?)",
                               (day, stamp, str(1000 + 2 * step + step % 5)))
                    bars = []
                    for rank, symbol in enumerate(symbols):
                        baseline = 10000 + 125 * rank + 15 * step
                        price = baseline + (1800 if (step + 2 * rank) % 17 == 0 else 0)
                        volume = 10000 + rank * 70
                        if (step + rank) % 9 == 0:
                            volume *= 3
                        bars.append((symbol, day, 'SSI_REST', stamp, str(price - 25), str(price + 100),
                                     str(price - 100), str(price), str(volume), str(price * volume)))
                    db.executemany("INSERT INTO ssi_ohlcv VALUES (?,?,?,?,?,?,?,?,?,?)", bars)
            historical(db, symbols, effective, sessions[20].isoformat(), end, save=True)
            assert db.execute("PRAGMA quick_check").fetchall() == [('ok',)]
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    except BaseException:
        OUTPUT.unlink()
        raise
    print("Created data_sample/simulated.sqlite3 (simulated functional demo only).")


if __name__ == "__main__":
    main()
