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

## Chạy ngay sau khi clone trên Windows

```powershell
git clone https://github.com/pnga1206/strategy-pulse-neo.git
Set-Location strategy-pulse-neo
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt pytest
& $py -B data_sample/generate_demo.py
$env:STRATEGY_PULSE_DB = (Resolve-Path data_sample/simulated.sqlite3).Path
& $py -B -m streamlit run src/app/app.py --server.address 127.0.0.1
```

Dùng Python 3.13. Trình duyệt mở tại `http://127.0.0.1:8501`. Bộ sinh chỉ cần chạy một lần và không ghi đè SQLite có sẵn. Bản demo có dữ liệu cho 100 mã, ngày mặc định 26/11/2026 và đầy đủ năm tab. Dashboard hiển thị nhãn **DỮ LIỆU MÔ PHỎNG**. Sau khi cài thư viện, quy trình trên không cần API key hoặc IP whitelist.

Để xem kết quả nghiên cứu, đặt `STRATEGY_PULSE_DB` trỏ tới bản SQLite được cấp quyền. SQLite thật, backup và raw snapshot được giữ ngoài GitHub. Chỉ thu thập NEO/SSI khi có quyền và cấu hình cần thiết. Sao chép `.env.example` thành `.env` cục bộ để cấu hình thu thập. Không dùng Auto-EOD hay lệnh thu thập khi kiểm demo offline.

## Tái lập với dữ liệu nghiên cứu thật

Gói dữ liệu này bổ sung bản SQLite nghiên cứu đã làm sạch sau thời điểm nộp bài để giảng viên tái lập kết quả. Bản bổ sung giữ nguyên mã nguồn và kết quả nghiên cứu. SQLite vận hành gốc và các fixture recovery vẫn được lưu riêng.

[Hướng dẫn chạy dashboard với dữ liệu nghiên cứu](research_data/README.md) trình bày cách clone repository, cài dependencies, kiểm tra SHA-256 và giải nén theo Phụ lục A.3. Dashboard chạy offline với `STRATEGY_PULSE_DB` và không cần API key.

## Kiểm thử và tái lập

Mở một terminal tại checkout và chạy `& .\.venv\Scripts\python.exe -X utf8 -B data_sample/verify_demo.py` để tính lại độc lập từ đầu vào mô phỏng và kiểm tra AppTest với dữ liệu có sẵn.

Bộ test được giữ nguyên. Chạy tập offline không cần fixture nhà cung cấp từ checkout sạch:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m pytest -p no:cacheprovider -q tests --ignore=tests/test_eod_evidence.py `
    --deselect=tests/test_eod_scanner.py::RuntimeTests::test_scan_day_pipeline_with_archived_responses `
    --deselect=tests/test_eod_scanner.py::PublicationTests::test_replay_missing_symbol_rollback_and_history `
    --deselect=tests/test_dashboard_refinement.py::HistoryTests::test_reconcile_four_periods_against_python_counts `
    --deselect=tests/test_dashboard_refinement.py::DashboardTests::test_date_selection_tabs_and_provenance
```

Để chạy bộ đầy đủ, cần snapshot và SQLite gốc được phép sử dụng. Đặt SQLite ở `strategy_pulse.sqlite3` và ba tệp fixture ở `reports/neo_ssi_audit_2026-11-26_27a8702e93ae/` theo các đường dẫn test. Để chạy toàn bộ test sau khi đặt fixture, dùng lệnh sau từ thư mục checkout:

```powershell
.\.venv\Scripts\python.exe -X utf8 -B -m pytest -p no:cacheprovider -q tests
```

Với dữ liệu được phép và một scan NEO phù hợp, `validation/validate_pvrm.py --db <db> --scan-id <id> --out <thư-mục-mới>` đối chiếu từ đầu vào đã lưu. Dùng `--help` để xem đối số. `validation/verify_historical_batch.py` dành cho bản kho batch có manifest và fingerprint đầu vào khớp. Xem tài liệu tái lập để đối chiếu bản kho nghiên cứu chốt 26/11. Mở dashboard là xem kết quả đã ghi, còn phép đối chiếu độc lập tính lại từ dữ liệu đầu vào.

## Cấu trúc

| Đường dẫn | Vai trò |
|---|---|
| `src/neo_api/` | Kết nối NEO/SSI và chẩn đoán nguồn. |
| `src/data/` | Rổ VN100, đường dẫn dữ liệu, SQLite, thu thập, xuất bản EOD và recovery. |
| `src/finance/` | Tính P/V và R/M. |
| `src/analytics/` | Xử lý lịch sử và thống kê chỉ đọc. |
| `src/app/`, `.streamlit/` | Dashboard và cấu hình giao diện. |
| `scripts/`, `validation/`, `tests/` | Vận hành PowerShell, kiểm chứng độc lập và hồi quy. |
| `data_sample/` | Sinh và kiểm tra SQLite mô phỏng offline. |
| `docs/`, `report/` | Kiến trúc, hướng dẫn tái lập và báo cáo. |

Đối chiếu các mốc định lượng trong báo cáo theo [hướng dẫn tái lập](docs/REPRODUCIBILITY.md). Xem [đối chiếu đề bài](docs/ARCHITECTURE.md), [từ điển dữ liệu](docs/DATA_DICTIONARY.md) và [kết quả kiểm thử](docs/TEST_RESULTS.md).

## CLI vận hành

Chạy module từ thư mục repository với `python -m`. Ví dụ, `python -B -m src.data.scan --help`, `python -B -m src.data.eod_scanner --help` và `python -B -m src.analytics.historical_batch --help`. Các script PowerShell giữ nguyên tham số. Task Scheduler đã cài từ bố cục cũ vẫn trỏ entry point cũ và cần đăng ký lại nếu chuyển máy vận hành sang bố cục mới. Hướng dẫn về checkpoint batch có trong [kiến trúc](docs/ARCHITECTURE.md).

## Giới hạn và mục đích học thuật

Rổ VN100 hiệu lực 16/11/2026 được áp dụng hồi cứu, nên có thiên lệch sống sót và lựa chọn. Độ phủ dựa trên phiên quan sát được. Quy ước điều chỉnh giá và phạm vi volume giữa hai nguồn chưa được xác nhận đồng nhất. Tần suất lịch sử mô tả các sự kiện kỹ thuật. Dự án phục vụ nghiên cứu và minh họa phương pháp, không đưa ra khuyến nghị đầu tư hoặc thực hiện giao dịch.
