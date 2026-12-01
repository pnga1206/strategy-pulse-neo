# Tái lập và đối chiếu báo cáo

Xem [hướng dẫn tái lập với dữ liệu nghiên cứu](../research_data/README.md) để cài môi trường Python, kiểm tra SHA-256, giải nén SQLite và khởi chạy dashboard.

| Mức kiểm tra | Cách thực hiện | Điều kiện |
|---|---|---|
| Xem kết quả nghiên cứu đã lưu | Chạy dashboard với SQLite nghiên cứu qua `STRATEGY_PULSE_DB`. | Dùng SQLite từ gói nghiên cứu. Không cần `.env` hoặc API key. |
| Tính lại độc lập một phiên NEO_SSI | Chạy `validation/validate_pvrm.py --db <db> --scan-id <id> --out <thư-mục-mới>` với Python trong môi trường dự án. | Chọn một scan có đủ dữ liệu đầu vào đã lưu. |
| Kiểm thử chức năng bằng dữ liệu mô phỏng | Sinh `data_sample/simulated.sqlite3`, chạy `data_sample/verify_demo.py` và Streamlit theo [hướng dẫn demo](../data_sample/README.md). | Dùng dữ liệu mô phỏng để kiểm thử phần mềm. |

## Mốc đối chiếu nghiên cứu

| Chỉ tiêu | Giá trị |
|---|---:|
| Ngày phân tích mặc định | 26/11/2026 |
| Mã hợp lệ ngày 26/11 | 100 |
| P / V / P&V ngày 26/11 | 0 / 32 / 0 |
| Ngày NEO_SSI có đủ PVRM | 4 |
| Ngày SSI_ONLY | 1.424 |
| Mã-lượt lịch sử hợp lệ | 134.858 |
| P lịch sử | 7.815 / 134.858 = 5,79% |
| V lịch sử | 20.393 / 134.858 = 15,12% |
| P&V lịch sử | 4.788 / 134.858 = 3,55% |

Khi dùng SQLite nghiên cứu, chọn **Toàn bộ lịch sử** trong dashboard. Mẫu số của các tỷ lệ là tổng mã-lượt có dữ liệu hợp lệ.

Bộ mô phỏng có 14 phiên SSI_ONLY, 1.400 mã-lượt và không có phiên NEO_SSI. Dùng số liệu mô phỏng để kiểm thử chức năng. Đối chiếu kết quả báo cáo bằng SQLite nghiên cứu.

## Chạy bộ hồi quy với SQLite công khai

Dùng một checkout kiểm thử riêng trên Windows. Từ thư mục gốc của checkout, làm theo [hướng dẫn dữ liệu nghiên cứu](../research_data/README.md) để tạo môi trường Python, cài thư viện, xác minh SHA-256 và giải nén SQLite. Có thể bỏ qua bước khởi chạy dashboard.

Cài `pytest` trong cùng môi trường. Nếu tạo môi trường bằng phương án `uv` không có `pip`, nhánh thứ hai dùng `uv` để cài vào đúng môi trường đó.

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -c "import importlib.util; raise SystemExit(importlib.util.find_spec('pip') is None)"
if ($LASTEXITCODE -eq 0) {
    & $py -m pip install pytest
} else {
    uv pip install --python $py pytest
}
if ($LASTEXITCODE -ne 0) { throw 'Không thể cài pytest.' }
```

Bộ test dùng `strategy_pulse.sqlite3` ở thư mục gốc làm fixture. Tạo bản sao riêng từ SQLite đã giải nén và xác minh SHA-256 trước khi chạy. Khối lệnh dừng nếu đường dẫn fixture đã tồn tại.

```powershell
$py = '.\.venv\Scripts\python.exe'
$source = '.\research_data\strategy_pulse_research.sqlite3'
$fixture = '.\strategy_pulse.sqlite3'
$checksum = @(Get-Content -LiteralPath .\research_data\SHA256SUMS.txt -ErrorAction Stop |
    Where-Object { $_ -cmatch '^[0-9a-f]{64}  strategy_pulse_research\.sqlite3$' })
if ($checksum.Count -ne 1) { throw 'Thiếu hoặc trùng checksum SQLite.' }
$expected = $checksum[0].Substring(0, 64)
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $source -ErrorAction Stop).Hash -ine $expected) {
    throw 'SHA-256 của SQLite nghiên cứu không khớp.'
}
if (Test-Path -LiteralPath $fixture) { throw 'Fixture đã tồn tại. Hãy dùng checkout kiểm thử riêng.' }
Copy-Item -LiteralPath $source -Destination $fixture -ErrorAction Stop
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $fixture -ErrorAction Stop).Hash -ine $expected) {
    throw 'SHA-256 của fixture SQLite không khớp.'
}

& $py -X utf8 -B -m pytest -p no:cacheprovider -q tests --ignore=tests/test_eod_evidence.py
if ($LASTEXITCODE -ne 0) { throw 'Bộ hồi quy công khai có lỗi.' }
```

Lệnh chỉ loại `tests/test_eod_evidence.py` vì bốn test trong tệp cần snapshot recovery riêng. SQLite công khai có đủ dữ liệu cho 38 test còn lại. Xem [kết quả theo phiên bản và fixture](TEST_RESULTS.md).

## Phạm vi công cụ kiểm chứng

| Công cụ | Đầu vào và phạm vi |
|---|---|
| `validation/validate_pvrm.py` | SQLite có đầu vào đã lưu và mã định danh một phiên NEO_SSI. Dùng `--db`, `--scan-id` và `--out` trỏ đến thư mục kết quả chưa tồn tại. |
| `validation/audit_db.py` | SQLite tại `strategy_pulse.sqlite3` ở gốc checkout. Kiểm tra cấu trúc và tính toàn vẹn kho. |
| `validation/audit_ns.py` | SQLite tại `strategy_pulse.sqlite3` ở gốc checkout. Kiểm tra P/V cho mốc 20/11/2026. |
| `validation/verify_historical_batch.py` | Kho batch tương ứng với checkpoint, tại `strategy_pulse.sqlite3` ở gốc checkout. Kiểm tra fingerprint và đối chiếu các phiên lịch sử được lấy mẫu. |

`validation/verify_historical_batch.py` yêu cầu fingerprint đầu vào khớp với manifest. SQLite nghiên cứu có đầu vào bổ sung sau checkpoint nên không khớp fingerprint đó. Gói nghiên cứu công khai cung cấp SQLite để xem kết quả và đối chiếu các mốc trên. Fixture snapshot phục vụ kiểm thử recovery và trình `verify_research.py` dùng để tính lại toàn bộ kho không có trong repository.
