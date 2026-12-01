
import sqlite3
from pathlib import Path
import json
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

DB = Path(__file__).resolve().parents[1] / "strategy_pulse.sqlite3"
TARGET = "2026-11-20"

def number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None

con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
con.row_factory = sqlite3.Row

print("=== KIỂM TRA SSI ===")

rows = con.execute("""
    SELECT symbol, trading_date, high, volume
    FROM ssi_ohlcv
    WHERE trading_date < ?
    ORDER BY symbol, trading_date DESC
""", (TARGET,)).fetchall()

history = {}
for row in rows:
    history.setdefault(row["symbol"], []).append(row)

eligible = []
problems = []

for symbol, sessions in history.items():
    recent = sessions[:20]
    valid = (
        len(recent) == 20
        and len({r["trading_date"] for r in recent}) == 20
        and all(
            number(r["high"]) is not None
            and number(r["high"]) > 0
            and number(r["volume"]) is not None
            and number(r["volume"]) >= 0
            for r in recent
        )
    )
    if valid:
        eligible.append(symbol)
    else:
        problems.append(symbol)

print("Mã có dữ liệu SSI:", len(history))
print("Mã đủ 20 phiên hợp lệ:", len(eligible))
print("Mã chưa đạt:", problems[:20])

print("\n=== KIỂM TRA NEO ===")

scan = con.execute("""
    SELECT scan_id, target_date, status
    FROM scans
    WHERE target_date = ?
    ORDER BY started_at DESC
    LIMIT 1
""", (TARGET,)).fetchone()

if not scan:
    raise SystemExit("Không tìm thấy scan ngày " + TARGET)

print("Scan ID:", scan["scan_id"])
print("Scan status:", scan["status"])

neo_rows = con.execute("""
    SELECT symbol, endpoint, normalized, http_status
    FROM neo_observations
    WHERE scan_id = ?
""", (scan["scan_id"],)).fetchall()

print("Endpoint:", dict(Counter(r["endpoint"] for r in neo_rows)))

valid_neo = set()
sample_count = 0

for row in neo_rows:
    if "stockdetail" not in (row["endpoint"] or "").lower().replace("_", "").replace("-", ""):
        continue

    try:
        obj = json.loads(row["normalized"] or "{}")
    except json.JSONDecodeError:
        continue

    if sample_count < 2:
        print("\nMẫu normalized:", row["symbol"])
        print(json.dumps(obj, ensure_ascii=False, indent=2)[:1500])
        sample_count += 1

    if row["http_status"] != 200:
        continue

    # Chưa kết luận cấu trúc JSON cho đến khi xem mẫu.
    valid_neo.add(row["symbol"])

print("\nMã có bản ghi NEO HTTP 200:", len(valid_neo))
print("Mã có SSI 20 phiên và NEO HTTP 200:",
      len(set(eligible) & valid_neo))

print("\nLƯU Ý: Chưa xác minh giá, volume, ngày giao dịch")
print("và tính tương thích đơn vị NEO–SSI.")

print("\n=== SO SANH NEO / SSI ===")

for symbol in ["ACB", "ANV", "FPT", "HPG", "VPB"]:
    neo = con.execute("""
        SELECT normalized
        FROM neo_observations
        WHERE scan_id = ?
          AND symbol = ?
          AND endpoint = 'stockDetail'
        LIMIT 1
    """, (scan["scan_id"], symbol)).fetchone()

    ssi = con.execute("""
        SELECT trading_date, close, high, volume
        FROM ssi_ohlcv
        WHERE symbol = ? AND trading_date < ?
        ORDER BY trading_date DESC
        LIMIT 1
    """, (symbol, TARGET)).fetchone()

    if not neo or not ssi:
        print(symbol, "THIẾU DỮ LIỆU")
        continue

    obj = json.loads(neo["normalized"])

    neo_close = number(obj.get("close"))
    neo_volume = number(obj.get("volume"))
    ssi_close = number(ssi["close"])
    ssi_volume = number(ssi["volume"])

    print(f"\n{symbol}")
    print("NEO:", obj.get("date"),
          "close =", neo_close,
          "volume =", neo_volume)
    print("SSI:", ssi["trading_date"],
          "close =", ssi_close,
          "volume =", ssi_volume)

    if neo_close and ssi_close:
        print("Tỷ lệ giá NEO/SSI:",
              round(neo_close / ssi_close, 4))

    if neo_volume is not None and ssi_volume:
        print("Tỷ lệ volume NEO/SSI:",
              round(neo_volume / ssi_volume, 4))
con.close()
