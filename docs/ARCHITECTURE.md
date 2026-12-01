# Kiến trúc và đối chiếu đề bài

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

## Đối chiếu mục 9–11 của đề gốc

| Yêu cầu | Bằng chứng bàn giao | Phạm vi |
|---|---|---|
| §9 cấu trúc, phân lớp | Cây thư mục trong README và sơ đồ trên | Cấu trúc `src/` trong đề là ví dụ. Mã được tổ chức theo năm lớp trong `src/` và toàn bộ test nằm trong `tests/`. |
| §9 cấu hình, lỗi, test, hướng dẫn | `.env.example`, `src/neo_api/sources.py`, `src/data/eod_scanner.py`, test suite, README | Cấu hình mẫu trống. Chế độ demo offline. |
| §10 mã nguồn và sản phẩm | GitHub và quy trình sinh SQLite/run trong README | Có thể vận hành từ mã và dữ liệu mô phỏng. |
| §10 báo cáo cuối kỳ | `report/` và tên PDF theo quy định | PDF chính thức chờ tác giả cung cấp. Theo hướng dẫn nộp hiện tại, sử dụng báo cáo có link GitHub. |
| §11 vấn đề và giá trị tài chính | Bối cảnh bài toán và mục tiêu sàng lọc trong README | Sàng lọc sự kiện kỹ thuật và đọc bối cảnh chỉ số. |
| §11 NEO và kỹ thuật dữ liệu | `src/neo_api/sources.py` và `src/data/scan.py`, `eod_*.py`, từ điển dữ liệu | Code dùng NEO REST cho giá và khối lượng phiên đánh giá. `stockDetail` và `marketStatus` cùng thuộc nhóm Thị trường. Yêu cầu luồng WebSocket lưu dữ liệu hoặc hai nhóm API liên quan trực tiếp chưa được chứng minh. |
| §11 phương pháp tài chính | P/V/R/M, phương pháp và giới hạn trong README | Các phép tính được kiểm lại độc lập với dữ liệu demo. Đối chiếu số liệu báo cáo cần dữ liệu thật được cấp quyền. |
| §11 triển khai kỹ thuật | Tách nguồn, tính toán và UI, môi trường Python, test | Cài dependency theo phiên bản ghi trong repository. |
| §11 sản phẩm và UX | Dashboard 5 tab, bộ chọn ngày, bảng, biểu đồ | Mốc và nhãn mô phỏng hiển thị rõ trên bộ demo. |
| §11 kiểm chứng | [Kết quả kiểm thử](TEST_RESULTS.md) và [Quy trình tái lập](REPRODUCIBILITY.md) | Tách ba mức quan sát, tính lại, kiểm chức năng. |
| §11 tài liệu và trình bày | README, docs, thư mục báo cáo | Chèn link GitHub vào PDF chính thức. |


## Đường dẫn và phụ thuộc

`src/data/paths.py` neo SQLite, rổ VN100 và entry point dashboard theo vị trí repository. SQLite mặc định và `.env` nằm ở thư mục gốc của checkout. Có thể mở bản sao nghiên cứu ở vị trí khác bằng `STRATEGY_PULSE_DB`. Module dữ liệu cung cấp truy vấn snapshot cho cả dashboard và EOD. Điều này cho phép EOD kiểm tra snapshot mà không import Streamlit.

Checkpoint batch ghi SHA-256 của code và đầu vào. Cơ chế này tiếp tục từ chối resume nếu fingerprint thay đổi, kể cả khi thay đổi chỉ là đóng gói module. Dùng commit tương ứng để tiếp tục một batch cũ nếu checkpoint khớp, hoặc xử lý trên bản sao có quy trình tái lập. Việc xem và kiểm chứng dữ liệu đã hoàn tất độc lập với resume.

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
├── validation/
├── scripts/
├── docs/
├── report/
├── .env.example
├── .gitignore
├── README.md
└── requirements.txt
```
