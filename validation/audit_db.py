
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "strategy_pulse.sqlite3"

if not DB.exists():
    raise SystemExit(f"Không tìm thấy database: {DB.resolve()}")

con = sqlite3.connect(f"file:{DB.resolve()}?mode=ro", uri=True)
con.row_factory = sqlite3.Row

print("=== DATABASE AUDIT ===")
print("Database:", DB.resolve())

integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
print("SQLite integrity:", integrity)

tables = con.execute("""
    SELECT name FROM sqlite_master
    WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
    ORDER BY name
""").fetchall()

for row in tables:
    name = row["name"]
    quoted = '"' + name.replace('"', '""') + '"'
    print(f"\n=== TABLE: {name} ===")

    columns = con.execute(f"PRAGMA table_info({quoted})").fetchall()
    print("Columns:")
    for c in columns:
        print(f"  {c['name']} ({c['type']})")

    count = con.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
    print("Rows:", count)

    if count:
        sample = con.execute(f"SELECT * FROM {quoted} LIMIT 1").fetchone()
        print("Sample (field names and value types):")
        for key in sample.keys():
            value = sample[key]
            print(f"  {key}: {type(value).__name__}")

con.close()
print("\nAudit hoàn tất. Không có dữ liệu nào bị thay đổi.")
