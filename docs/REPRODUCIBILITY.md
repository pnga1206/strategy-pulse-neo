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

`validation/verify_historical_batch.py` áp dụng cho kho batch có fingerprint đầu vào khớp với manifest. SQLite nghiên cứu có đầu vào bổ sung sau checkpoint nên không khớp fingerprint đó. Gói nghiên cứu công khai cung cấp SQLite để xem kết quả và đối chiếu các mốc trên. Fixture snapshot phục vụ kiểm thử recovery và trình `verify_research.py` dùng để tính lại toàn bộ kho không có trong repository.
