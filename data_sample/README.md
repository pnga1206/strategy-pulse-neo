# Dữ liệu mô phỏng offline

Chạy `python -B data_sample/generate_demo.py` ở thư mục checkout để tạo `data_sample/simulated.sqlite3`. File này được tạo cục bộ và Git bỏ qua. Các phiên ngày trong tuần, giá, khối lượng và chỉ số đều do công thức tổng hợp tạo ra. Mã VN100 dùng theo cấu hình rổ của ứng dụng. Dữ liệu mô phỏng không đại diện cho lịch giao dịch thực tế và không tái lập kết quả báo cáo.

Đặt `STRATEGY_PULSE_DB` trỏ tới file trên để xem năm tab. Chạy `python -B data_sample/verify_demo.py` nếu đã cài pytest và muốn kiểm tra AppTest cùng phép tính P/V/R/M độc lập.
