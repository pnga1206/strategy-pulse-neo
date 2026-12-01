# Tái lập với dữ liệu nghiên cứu

Gói này được bổ sung sau thời điểm nộp bài để giảng viên tái lập kết quả. Gói bảo toàn phạm vi dữ liệu và kết quả đã báo cáo. Mã nguồn, thuật toán và tag `v1.0.0` được giữ nguyên. SQLite vận hành gốc và các fixture recovery vẫn được lưu riêng.

Dùng PowerShell và Python 3.13. Các bước giải nén và đặt `STRATEGY_PULSE_DB` theo Phụ lục A.3 của báo cáo.

```powershell
git clone https://github.com/pnga1206/strategy-pulse-neo.git
Set-Location strategy-pulse-neo
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
if ($LASTEXITCODE) { throw 'Cài đặt dependencies thất bại.' }

function Confirm-ResearchHash($Name) {
    $line = @(Get-Content -LiteralPath .\research_data\SHA256SUMS.txt |
        Where-Object { $_ -cmatch ('^[0-9a-f]{64}  ' + [regex]::Escape($Name) + '$') })
    if ($line.Count -ne 1) { throw "Thiếu hoặc trùng checksum cho $Name." }
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path research_data $Name)).Hash
    if ($actual -ine $line[0].Substring(0, 64)) { throw "Sai SHA-256 cho $Name." }
}

Confirm-ResearchHash 'strategy_pulse_research.zip'
Expand-Archive -LiteralPath .\research_data\strategy_pulse_research.zip -DestinationPath .\research_data
Confirm-ResearchHash 'strategy_pulse_research.sqlite3'
$env:STRATEGY_PULSE_DB = (Resolve-Path .\research_data\strategy_pulse_research.sqlite3).Path
& $py -B -m streamlit run src/app/app.py --server.address 127.0.0.1
```

Mở `http://127.0.0.1:8501`. Dashboard đọc dữ liệu cục bộ. Quy trình này không cần `.env` hay API key. API key chỉ cần khi thu thập dữ liệu mới. Khi đó, dùng thông tin xác thực do nhà cung cấp cấp cho chính mình.

Ở phiên 26/11/2026, đối chiếu 100 mã hợp lệ và P/V/P&V bằng 0/32/0. Chọn **Toàn bộ lịch sử** để đối chiếu 1.424 phiên SSI_ONLY và 134.858 mã-lượt hợp lệ. Các tổng P/V/P&V lần lượt là 7.815/20.393/4.788. Gói có bốn phiên NEO_SSI với 400 mã-lượt hợp lệ.

Hai trường metadata lưu đường dẫn nội bộ đã được chuyển thành đường dẫn tương đối. Giá, khối lượng, chỉ số và kết quả P/V/R/M giữ nguyên. Các fixture snapshot riêng phục vụ kiểm thử recovery được mô tả trong README chính.
