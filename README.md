# StrategyPulse NEO

StrategyPulse NEO là công cụ nghiên cứu sự kiện kỹ thuật cuối phiên trên rổ VN100 cố định. Dashboard tổng hợp các sự kiện kỹ thuật về giá và khối lượng, hiệu suất tương đối của cổ phiếu và trạng thái VN-Index.

## Chức năng

- **Tổng quan** hiển thị VN-Index, độ phủ dữ liệu, phân bố sự kiện P/V và bảng theo dõi VN100.
- **Chi tiết mã** trình bày giá, cửa sổ tham chiếu và các thành phần P/V/R/M.
- **Phân tích lịch sử** tổng hợp kết quả SSI_ONLY theo 1, 3, 5 năm lịch hoặc toàn bộ lịch sử.
- **Kiểm chứng** hiển thị nguồn dữ liệu, độ phủ, phương pháp xác minh và phân phối RVOL20.
- **Phương pháp** giải thích quy tắc tính toán và giới hạn diễn giải.

## Kiến trúc và nguồn dữ liệu

```mermaid
flowchart LR
    N[VPBankS NEO REST] --> E[Thu thập và xác minh cuối phiên]
    S[SSI REST] --> E
    S --> H[Xử lý lịch sử SSI_ONLY]
    E --> P[Tính P/V/R/M]
    P --> D[(SQLite)]
    H --> D
    D --> A[Dashboard Streamlit chỉ đọc]
```

- **NEO_SSI** sử dụng VPBankS NEO REST cho giá và khối lượng cổ phiếu ở phiên đánh giá. SSI REST cung cấp dữ liệu OHLCV tham chiếu và chuỗi VN-Index.
- **SSI_ONLY** sử dụng SSI REST cho dữ liệu cổ phiếu và VN-Index ở cả phiên đánh giá và cửa sổ tham chiếu.

## Phương pháp PVRM-1.0

| Thành phần | Quy tắc |
|---|---|
| P | Giá đóng cửa phiên T vượt mức giá cao nhất của 20 phiên trước T. |
| V | RVOL20 là khối lượng phiên T chia cho khối lượng bình quân của 20 phiên trước T. Sự kiện V đạt khi RVOL20 ≥ 1,5. |
| R | Chênh lệch lợi suất giá 20 phiên giữa cổ phiếu và VN-Index, tính theo điểm phần trăm trên cùng mốc ngày. |
| M | So sánh giá đóng cửa VN-Index với MA20 có tính phiên T. Trên, dưới hoặc bằng MA20 tương ứng với tích cực, thận trọng hoặc trung tính. |

P và V là hai sự kiện riêng. R và M cung cấp bối cảnh. Tỷ lệ sự kiện được tính trên các mã-lượt có dữ liệu P/V hợp lệ.

## Tái lập kết quả với dữ liệu nghiên cứu

Gói SQLite bao gồm bốn phiên NEO_SSI trong tháng 11/2026 và 1.424 phiên lịch sử SSI_ONLY. Tại phiên 26/11/2026, có 100 mã hợp lệ với số sự kiện P/V/P&V lần lượt là 0/32/0.

[Hướng dẫn tái lập với SQLite nghiên cứu](research_data/README.md) trình bày cách cài môi trường Python, xác minh SHA-256, giải nén và chạy dashboard. Dữ liệu đã lưu có thể sử dụng mà không cần `.env` hoặc API key. Khi thu thập dữ liệu mới, người dùng cần cấu hình thông tin xác thực của mình.

## Chạy thử với dữ liệu mô phỏng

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

Không dùng Auto-EOD hay lệnh thu thập khi kiểm demo offline.

Mở một terminal tại checkout và chạy `& .\.venv\Scripts\python.exe -X utf8 -B data_sample/verify_demo.py` để tính lại độc lập từ đầu vào mô phỏng và kiểm tra AppTest với dữ liệu có sẵn.

## Kiểm tra và vận hành

- [Phương pháp tái lập](docs/REPRODUCIBILITY.md) mô tả cách đối chiếu các chỉ tiêu định lượng.
- [Kiến trúc](docs/ARCHITECTURE.md) và [từ điển dữ liệu](docs/DATA_DICTIONARY.md) mô tả các thành phần xử lý và schema SQLite.
- [Kết quả kiểm thử](docs/TEST_RESULTS.md) ghi nhận phạm vi hồi quy và yêu cầu dữ liệu kiểm thử.
- Từ thư mục repository, dùng `python -B -m src.data.scan --help`, `python -B -m src.data.eod_scanner --help` hoặc `python -B -m src.analytics.historical_batch --help` để xem cách chạy các module thu thập và xử lý.

## Giới hạn nghiên cứu

Rổ VN100 hiệu lực ngày 16/11/2026 được áp dụng hồi cứu, có thể gây thiên lệch sống sót và lựa chọn. Độ phủ được tính trên các phiên quan sát được. Quy ước điều chỉnh giá và phạm vi khối lượng giữa hai nguồn chưa được xác nhận đồng nhất. Dữ liệu và các chỉ tiêu phục vụ nghiên cứu sự kiện kỹ thuật, không đưa ra khuyến nghị đầu tư.
