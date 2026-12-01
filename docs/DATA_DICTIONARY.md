# Từ điển dữ liệu

| Bảng | Khóa | Nội dung |
|---|---|---|
| `scans` | scan_id | Ngày đích, thời điểm chạy, rổ mã và trạng thái. |
| `neo_observations` | scan_id, endpoint, symbol | Trong kho nghiên cứu, phản hồi đã chiết lọc từ `stockDetail`, `marketStatus` hoặc thông tin xác minh EOD. |
| `historical_scans` | scan_id | Phân loại SSI_ONLY và ngày hiệu lực rổ. |
| `ssi_ohlcv` | symbol, trading_date | Giá mở/cao/thấp/đóng, volume và value. Giá và lượng lưu dạng chuỗi số để giữ độ chính xác. |
| `index_daily_closes` | index_code, trading_date | Giá đóng cửa VN-Index theo điểm chỉ số. |
| `ns_results` | scan_id, symbol | Trạng thái P/V, ngưỡng, cờ P/V, H20, RVOL20 và tham chiếu. |
| `pvrm_relative_results` | scan_id, symbol, version | Hai lợi suất cùng mốc 20 phiên và chênh lệch R tính theo điểm phần trăm. |
| `pvrm_market_results` | scan_id, version | Đóng cửa chỉ số, MA20 và trạng thái M. |
| `ssi_scan_results`, `ssi_backfill_*` | Theo scan/mã hoặc mã/khoảng | Theo dõi thu thập, khoảng đã kiểm tra và ngoại lệ. |
| `simulated_dataset` | Bản ghi nhận diện | Chỉ có ở kho demo, kích hoạt nhãn **DỮ LIỆU MÔ PHỎNG**. |

Ngày giao dịch dùng ISO `YYYY-MM-DD`, dấu thời gian lưu theo UTC+7. Dữ liệu nghiên cứu dùng giá theo quy ước của nguồn, phạm vi volume và cơ sở điều chỉnh giá chưa xác minh tương đương xuyên suốt. Bộ mô phỏng tự tạo giá, volume và chỉ số. Các mã `SSI_ONLY` và `SSI_REST` bên trong demo phục vụ tương thích schema và truy vấn, không thể hiện nguồn dữ liệu thật.
