# Kiến trúc hệ thống

```mermaid
flowchart LR
    N[NEO REST] --> E[Auto-EOD và staging]
    S[SSI REST] --> E
    S --> H[Backfill và batch SSI_ONLY]
    E --> F[Engine PVRM-1.0]
    H --> F
    F --> Q[(SQLite)]
    G[Bộ sinh OHLCV mô phỏng] --> F
    Q --> D[Streamlit đọc SQLite]
```

- Kết nối và chuẩn hóa ở `src/neo_api/sources.py` và `src/data/scan.py`. Luồng EOD thực dùng `src/data/eod_scanner.py`, `src/data/eod_evidence.py` và `src/data/eod_storage.py` để xác minh và xuất bản kết quả.
- P/V ở `src/finance/alert_ns.py`, R/M ở `src/finance/pvrm_rm.py`. `src/analytics/historical_scan.py` và `src/analytics/historical_batch.py` áp dụng các phép tính lên cửa sổ lịch sử. Kho lưu bằng SQLite, dashboard và thống kê dùng truy vấn chỉ đọc.
- `data_sample/generate_demo.py` tạo chuỗi tổng hợp, sau đó gọi đường tính lịch sử hiện có. Nhánh offline này độc lập với thu thập NEO/SSI và không thực hiện giao dịch.

## Điểm vào vận hành

| Tác vụ | Điểm vào | Điều kiện |
|---|---|---|
| Đọc dữ liệu đã lưu | Dashboard Streamlit tại `src/app/app.py` theo [hướng dẫn dữ liệu nghiên cứu](../research_data/README.md) hoặc [hướng dẫn demo](../data_sample/README.md). | Đặt `STRATEGY_PULSE_DB` trỏ đến SQLite. Không cần API key. Khi dùng ảnh từ dashboard mô phỏng, giữ nhãn **DỮ LIỆU MÔ PHỎNG** trong khung hình. Trước khi chia sẻ ảnh, loại thông tin nhận dạng và cấu hình riêng. Chỉ chia sẻ ảnh dữ liệu thật khi có quyền công bố. |
| Thu thập dữ liệu mới | `python -m src.data.scan --help` hoặc `python -m src.data.eod_scanner --help` để xem tham số. | Cấu hình thông tin xác thực của người vận hành theo `.env.example`. Dữ liệu NEO được lấy từ REST, qua `stockDetail` và `marketStatus`. Phạm vi triển khai hiện tại là REST. |
| Lập lịch trên Windows | `scripts/Auto-EOD.ps1` với thao tác `Status`, `Install`, `Run` hoặc `Remove`. | Cần môi trường Python, cấu hình nguồn dữ liệu và tài khoản Windows phù hợp khi đăng ký tác vụ. |
| Khôi phục từ snapshot | `scripts/Auto-EOD.ps1 Run -Date <ngày> -RecoverAudit <thư-mục-snapshot>` chuyển yêu cầu đến bộ xử lý EOD. | Cần snapshot đáp ứng kiểm tra của `src/data/eod_evidence.py` và dữ liệu tham chiếu phù hợp. Nếu thiếu dữ liệu tham chiếu cục bộ, quá trình khôi phục có thể gọi SSI và cần thông tin xác thực SSI. Xem [phạm vi kiểm chứng](REPRODUCIBILITY.md). |

## Đường dẫn và phụ thuộc

`src/data/paths.py` neo SQLite, rổ VN100 và entry point dashboard theo vị trí repository. SQLite mặc định và `.env` nằm ở thư mục gốc của checkout. Có thể mở bản sao nghiên cứu ở vị trí khác bằng `STRATEGY_PULSE_DB`. Module dữ liệu cung cấp truy vấn snapshot cho cả dashboard và EOD. Điều này cho phép EOD kiểm tra snapshot mà không import Streamlit.

Checkpoint batch ghi SHA-256 của code và đầu vào. Cơ chế này tiếp tục từ chối resume nếu fingerprint thay đổi, kể cả khi thay đổi cách tổ chức module. Dùng commit tương ứng để tiếp tục một batch cũ nếu checkpoint khớp, hoặc xử lý trên bản sao có quy trình tái lập. Việc xem và kiểm chứng dữ liệu đã hoàn tất độc lập với resume.

```text
strategy-pulse-neo/
├── .streamlit/
├── src/
│   ├── neo_api/
│   ├── data/
│   ├── finance/
│   ├── analytics/
│   └── app/
├── tests/
├── data_sample/
├── research_data/
├── validation/
├── scripts/
├── docs/
├── report/
├── .env.example
├── .gitignore
├── README.md
└── requirements.txt
```
