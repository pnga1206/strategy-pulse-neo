# StrategyPulse NEO

StrategyPulse NEO là đồ án học thuật sàng lọc sự kiện kỹ thuật cuối phiên trên rổ VN100 cố định. Dashboard giúp người dùng tìm mã có giá vượt đỉnh hoặc khối lượng nổi bật, rồi xem hiệu suất tương đối và bối cảnh chỉ số để đọc kết quả.

## Chức năng

- **Tổng quan** hiển thị VN-Index, số mã đủ P/V, phân bố sự kiện và bảng theo dõi VN100 có bộ lọc.
- **Chi tiết mã** trình bày giá, cửa sổ tham chiếu và bốn thành phần P/V/R/M.
- **Phân tích lịch sử** tổng hợp kết quả SSI_ONLY đã lưu theo 1, 3, 5 năm lịch hoặc toàn bộ lịch sử, kết thúc tại 26/11/2026. Tỷ lệ dựa trên số phiên P/V hợp lệ, độ phủ dựa trên phiên SSI_ONLY quan sát được.
- **Kiểm chứng** trình bày độ phủ, nguồn, phương pháp xác minh và phân phối RVOL20.
- **Phương pháp** giải thích quy tắc tính toán và giới hạn diễn giải.

## Kiến trúc và nguồn dữ liệu

```mermaid
flowchart LR
    N[VPBankS NEO REST] --> E[Thu thập và xác minh EOD]
    S[SSI REST] --> E
    S --> H[Backfill và batch SSI_ONLY]
    E --> P[Engine PVRM và ghi staging]
    P --> D[(SQLite)]
    H --> D
    D --> A[Streamlit chỉ đọc]
```

NEO cung cấp dữ liệu cổ phiếu ở phiên đánh giá qua `stockDetail` và trạng thái HOSE qua `marketStatus`. SSI cung cấp OHLCV tham chiếu và chuỗi VN-Index. `NEO_SSI` dùng NEO cho giá và khối lượng cổ phiếu phiên đánh giá, còn `SSI_ONLY` dùng SSI cho mọi phiên. Recovery xác minh snapshot lưu sẵn và giữ provenance theo kết quả lưu. Đối chiếu giữa hai nguồn là quy tắc nội bộ của dự án.

## Phương pháp PVRM-1.0

| Thành phần | Quy tắc |
|---|---|
| P | Giá đóng cửa phiên T lớn hơn mức High cao nhất trong 20 phiên trước T. |
| V | RVOL20 bằng volume(T) chia trung bình volume 20 phiên trước T. Sự kiện V đạt khi RVOL20 ≥ 1,5. |
| R | Chênh lệch lợi suất giá 20 phiên giữa cổ phiếu và VN-Index trên cùng mốc ngày, tính theo điểm phần trăm. |
| M | So close VN-Index với MA20 gồm T. Trên, dưới và bằng MA20 lần lượt được mô tả là tích cực, thận trọng và trung tính. |

P và V là hai sự kiện riêng. R và M cung cấp bối cảnh. Dữ liệu thiếu được phản ánh trong độ phủ và không tính vào mẫu số tỷ lệ sự kiện.

## Cài đặt trên Windows

Từ thư mục checkout, dùng Python 3.13 trong môi trường riêng:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest
```

Dashboard chỉ cần SQLite có schema của dự án. Credential trong `.env` chỉ cần khi thu thập dữ liệu được cấp quyền. Khi có quyền, sao chép `.env.example` thành `.env` ở máy cá nhân và điền các biến tương ứng với nhà cung cấp. Giữ file này ngoài Git. Auto-EOD và script chẩn đoán có thể gọi API khi chạy ở chế độ thu thập.

## Chạy dashboard và bàn giao dữ liệu

SQLite nghiên cứu, backup và raw snapshot không được phân phối qua GitHub. Phương án demo là trình diễn trên máy có dữ liệu đã được cấp quyền, hoặc cung cấp ảnh/video và bảng tổng hợp trong báo cáo sau khi rà điều khoản chia sẻ. Chỉ bàn giao SQLite hoặc fixture qua kênh riêng khi quyền phân phối đã được xác nhận.

Với một SQLite được phép sử dụng, trỏ biến môi trường vào bản được bàn giao:

```powershell
$env:STRATEGY_PULSE_DB = (Resolve-Path 'path-to-authorized.sqlite3').Path
.\.venv\Scripts\python.exe -B -m streamlit run app.py --server.address 127.0.0.1
```

Có thể bỏ biến môi trường nếu dùng tên mặc định `strategy_pulse.sqlite3` ở thư mục dự án. Để nghiệm thu trạng thái rỗng từ checkout, chạy `.\.venv\Scripts\python.exe -B scan.py init-db` **chỉ khi chưa có** `strategy_pulse.sqlite3`, sau đó mở dashboard. Kho khởi tạo rỗng chỉ dùng để kiểm tra cài đặt. Bộ chọn mặc định ở 26/11/2026, có chế độ xem phiên mới nhất trong kho và báo rõ khi ngày được chọn không có kết quả.

## Kiểm thử và tái lập

Bộ test được giữ nguyên. Chạy tập offline không cần fixture nhà cung cấp từ checkout sạch:

```powershell
$tests = (Get-ChildItem test_*.py | Where-Object Name -ne 'test_eod_evidence.py').Name
.\.venv\Scripts\python.exe -X utf8 -B -m pytest -p no:cacheprovider -q @tests `
    --deselect=test_eod_scanner.py::RuntimeTests::test_scan_day_pipeline_with_archived_responses `
    --deselect=test_eod_scanner.py::PublicationTests::test_replay_missing_symbol_rollback_and_history `
    --deselect=test_dashboard_refinement.py::HistoryTests::test_reconcile_four_periods_against_python_counts `
    --deselect=test_dashboard_refinement.py::DashboardTests::test_date_selection_tabs_and_provenance
```

Để chạy bộ đầy đủ, cần snapshot và SQLite gốc được phép sử dụng. Đặt SQLite ở `strategy_pulse.sqlite3` và ba tệp fixture ở `reports/neo_ssi_audit_2026-11-26_27a8702e93ae/` theo các đường dẫn test. Để chạy toàn bộ test sau khi đặt fixture, dùng lệnh sau từ thư mục checkout:

```powershell
$tests = (Get-ChildItem test_*.py).Name
.\.venv\Scripts\python.exe -X utf8 -B -m pytest -p no:cacheprovider -q @tests
```

Với dữ liệu được phép và một scan NEO phù hợp, `validation/validate_pvrm.py --db <db> --scan-id <id> --out <thư-mục-mới>` đối chiếu từ đầu vào đã lưu. Dùng `--help` để xem đối số. `validation/verify_historical_batch.py` kiểm kho batch đã lưu. Mở dashboard là xem kết quả đã ghi, còn phép đối chiếu độc lập tính lại từ dữ liệu đầu vào.

## Cấu trúc

| Đường dẫn | Vai trò |
|---|---|
| `app.py`, `dashboard_history.py`, `.streamlit/` | Giao diện và truy vấn thống kê chỉ đọc. |
| `alert_ns.py`, `pvrm_rm.py` | Tính P/V và R/M. |
| `sources.py`, `scan.py`, `storage.py` | Giao tiếp nguồn, chuẩn hóa và lưu trữ. |
| `eod_*.py`, `scripts/` | Điều phối EOD, xác minh, publish và recovery. |
| `historical_*.py`, `vn100_20261116.json` | Tính và chạy batch lịch sử trên rổ cố định. |
| `validation/`, `test_*.py` | Đối chiếu độc lập và hồi quy. |

## Giới hạn và mục đích học thuật

Rổ VN100 hiệu lực 16/11/2026 được áp dụng hồi cứu, nên có thiên lệch sống sót và lựa chọn. Độ phủ dựa trên phiên quan sát được. Quy ước điều chỉnh giá và phạm vi volume giữa hai nguồn chưa được xác nhận đồng nhất. Tần suất lịch sử mô tả các sự kiện kỹ thuật. Dự án phục vụ nghiên cứu và minh họa phương pháp, không đưa ra khuyến nghị đầu tư hoặc thực hiện giao dịch.
