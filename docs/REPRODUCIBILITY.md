# Tái lập và đối chiếu báo cáo

| Mức kiểm tra | Cách thực hiện | Điều kiện |
|---|---|---|
| Xem kết quả đã lưu | Chạy Streamlit với SQLite nghiên cứu qua `STRATEGY_PULSE_DB` | Cần kho được cấp quyền sử dụng. |
| Tính lại độc lập | Chạy `validation/validate_pvrm.py --db <db> --scan-id <id> --out <thư-mục-mới>` cho phiên NEO; dùng trình `verify_research.py` trong hồ sơ bàn giao với kho nghiên cứu đã cấp quyền để kiểm toàn bộ | Cần dữ liệu đầu vào và tính toán đã lưu trong kho được cấp quyền. |
| Kiểm thử chức năng clone offline | Sinh `data_sample/simulated.sqlite3`, chạy `data_sample/verify_demo.py` và Streamlit | Không cần dữ liệu thị trường, token hay IP whitelist. |

## Mốc đối chiếu nghiên cứu khi có quyền dữ liệu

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

Đối chiếu các tỷ lệ bằng phép chia trên tổng mã-lượt đủ dữ liệu. Chọn **Toàn bộ lịch sử** trong dashboard khi dùng kho nghiên cứu. Log, snapshot, SQLite thật và backup chỉ được bàn giao qua kênh được phép sau khi xác minh điều khoản quyền dữ liệu. Bộ mô phỏng do chương trình sinh riêng, có 14 scan SSI_ONLY, 1.400 mã-lượt và không có phiên NEO_SSI. So sánh chỉ báo trong demo với đầu vào mô phỏng để xác nhận chức năng, không dùng các giá trị mô phỏng làm kết quả báo cáo.

`validation/verify_historical_batch.py` dùng với bản kho batch có fingerprint đầu vào như manifest đã lưu. Kho nghiên cứu cuối kỳ có các đầu vào bổ sung sau checkpoint batch. Bộ kiểm fingerprint báo không khớp trên cả bố cục cũ và mới. Kiểm chứng toàn bộ kho cuối kỳ bằng `verify_research.py` trong hồ sơ bàn giao.
