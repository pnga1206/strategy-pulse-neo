# Kết quả kiểm thử

Các kết quả dưới đây gắn với phiên bản và dữ liệu của từng lần chạy.

| Phạm vi | Commit | Dữ liệu kiểm thử | Test đạt | Subtest đạt | Test lỗi |
|---|---|---|---:|---:|---:|
| Hồi quy không cần fixture thị trường | `30b4e29` | Các fixture tổng hợp trong bộ test. Loại 8 test cần SQLite nghiên cứu hoặc snapshot recovery. | 34 | 15 | 0 |
| Hồi quy với dữ liệu nghiên cứu công khai | `2c15341` | SQLite giải nén từ gói nghiên cứu công khai. Loại 4 test cần snapshot recovery riêng. | 38 | 19 | 0 |
| Hồi quy đầy đủ | `30b4e29` | SQLite nghiên cứu và snapshot recovery được cấp quyền sử dụng cho lần kiểm thử. | 42 | 24 | 0 |

## Kiểm thử mô phỏng và dashboard

- Bộ sinh offline tạo 14 phiên SSI_ONLY và 1.400 mã-lượt. Phép tính độc lập bằng phân số khớp P/V/R/M. Tại phiên mô phỏng 26/11/2026, P/V/P&V là 6/11/0.
- AppTest với dữ liệu mô phỏng xác nhận 5 tab, 4 biểu đồ, 100 mã, lựa chọn khoảng lịch sử, thao tác đổi ngày và nhãn **DỮ LIỆU MÔ PHỎNG**.
- Với SQLite công khai, AppTest xác nhận 5 tab, 4 biểu đồ, phiên mặc định 26/11/2026, 100 mã và lựa chọn **Toàn bộ lịch sử**. Trang dashboard trả HTTP 200 và điểm kiểm tra sức khỏe trả `ok`.
- Các kết quả trên xác nhận hành vi qua HTTP và AppTest. Bố cục trực quan trong trình duyệt chưa được xác minh trong các lần kiểm thử này.

## Kiểm chứng dữ liệu nghiên cứu

Phép tính độc lập từ SQLite công khai khớp P/V/R cho 400 mã-lượt NEO_SSI và 134.858 mã-lượt SSI_ONLY, cùng 1.428 trạng thái M. Ngày 26/11/2026 có 100 mã hợp lệ và P/V/P&V là 0/32/0. Kết quả trên bốn khoảng lịch sử và ba ngưỡng RVOL khớp các mốc nghiên cứu.

Xem [cách chạy bộ hồi quy công khai](REPRODUCIBILITY.md) và [các mốc đối chiếu chi tiết](../research_data/README.md).
