# Kiểm thử bàn giao

| Phạm vi | Kết quả |
|---|---|
| Clone Git local sạch từ bundle, Python 3.13 venv mới, cài từ cache wheel | 42 gói cài được và kiểm dependency tương thích. Lần chạy dùng uv với wheel cache vì môi trường thử nghiệm không tải được từ mạng và ensurepip không khởi tạo được. |
| Hồi quy từ clone, chưa có dữ liệu được cấp quyền | 34 PASS, 0 FAIL, 15 subtest PASS. Tám test phụ thuộc dữ liệu thật được giữ nguyên. |
| Demo có dữ liệu từ clone | 14 scan, 1.400 mã-lượt. P/V/R/M khớp với phép tính phân số độc lập. P/V/P&V ở 26/11/2026 là 6/11/0 cho bộ mô phỏng. |
| Dashboard từ clone | AppTest xác nhận 5 tab, 4 biểu đồ, 100 mã, các khoảng lịch sử, nhãn mô phỏng và đổi ngày. Streamlit health trả `ok`. |
| Hồi quy với kho nghiên cứu trong kiểm tra nội bộ trước đó | 42 PASS, 0 FAIL, 24 subtest PASS. |
| Kiểm tra trực quan trình duyệt | Công cụ trình duyệt chưa kết nối được để chụp ảnh. |

AppTest và pytest trả exit 0. Windows báo lỗi quyền khi dọn thư mục tạm của trình kiểm thử sau khi chạy xong. [Phương pháp đối chiếu số liệu báo cáo](REPRODUCIBILITY.md).
