# Tái lập kết quả với dữ liệu nghiên cứu

## Nguồn và phạm vi dữ liệu

| Phương thức | Nguồn dữ liệu | Phạm vi |
|---|---|---|
| NEO_SSI | VPBankS NEO REST cho giá và khối lượng cổ phiếu phiên đánh giá. SSI REST cho OHLCV tham chiếu và VN-Index. | Các phiên 20, 23, 25 và 26/11/2026, tổng cộng 400 mã-lượt hợp lệ. |
| SSI_ONLY | SSI REST cho dữ liệu cổ phiếu và VN-Index. | 1.424 phiên quan sát từ 01/02/2021 đến 19/11/2026, tổng cộng 134.858 mã-lượt hợp lệ. |

Dashboard đọc giá, khối lượng, VN-Index và kết quả P/V/R/M từ SQLite. Sử dụng dữ liệu đã lưu không cần `.env` hoặc API key. API key chỉ cần khi thu thập dữ liệu mới. Khi đó, dùng thông tin xác thực do nhà cung cấp cấp cho bạn.

## Cài đặt trên Windows

Cần Git, Python 3.13 và PowerShell. Chạy các lệnh sau từ thư mục muốn đặt repository.

```powershell
git clone https://github.com/pnga1206/strategy-pulse-neo.git
if ($LASTEXITCODE -ne 0) { throw 'Không thể clone repository.' }
Set-Location -LiteralPath .\strategy-pulse-neo -ErrorAction Stop

python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'Không thể tạo môi trường Python. Xem phương án thay thế bên dưới.' }
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Không thể cài các gói trong requirements.txt.' }
```

Nếu `ensurepip` thất bại khi tạo môi trường, cài [uv](https://docs.astral.sh/uv/getting-started/installation/) rồi chạy khối sau từ thư mục repository, thay cho bước tạo môi trường và cài gói ở trên.

```powershell
python -m venv --without-pip .venv
if ($LASTEXITCODE -ne 0) { throw 'Không thể tạo môi trường Python.' }
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Không thể cài các gói trong requirements.txt.' }
```

## Xác minh và giải nén dữ liệu

Từ thư mục repository, xác minh SHA-256 của ZIP theo `SHA256SUMS.txt`, giải nén vào `research_data` và xác minh SHA-256 của SQLite. Nếu SQLite đã có sẵn, lệnh kiểm tra trực tiếp tệp đó.

```powershell
function Confirm-ResearchHash($Name) {
    $checksumFile = '.\research_data\SHA256SUMS.txt'
    $pattern = '^[0-9a-f]{64}  ' + [regex]::Escape($Name) + '$'
    $lines = @(Get-Content -LiteralPath $checksumFile -ErrorAction Stop |
        Where-Object { $_ -cmatch $pattern })
    if ($lines.Count -ne 1) { throw "Thiếu hoặc trùng checksum cho $Name." }

    $path = Join-Path '.\research_data' $Name
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $path -ErrorAction Stop).Hash
    if ($actual -ine $lines[0].Substring(0, 64)) { throw "SHA-256 không khớp cho $Name." }
}

Confirm-ResearchHash 'strategy_pulse_research.zip'
$sqlite = '.\research_data\strategy_pulse_research.sqlite3'
if (-not (Test-Path -LiteralPath $sqlite -PathType Leaf)) {
    Expand-Archive -LiteralPath .\research_data\strategy_pulse_research.zip -DestinationPath .\research_data -ErrorAction Stop
}
Confirm-ResearchHash 'strategy_pulse_research.sqlite3'
```

## Khởi chạy dashboard

Dùng cùng cửa sổ PowerShell sau khi xác minh dữ liệu. Mở [http://127.0.0.1:8501](http://127.0.0.1:8501) khi Streamlit khởi động.

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:STRATEGY_PULSE_DB = (Resolve-Path -LiteralPath .\research_data\strategy_pulse_research.sqlite3 -ErrorAction Stop).Path
& $py -B -m streamlit run src/app/app.py --server.address 127.0.0.1
```

## Đối chiếu kết quả

Trong **Tổng quan**, chọn ngày **26/11/2026** để đối chiếu **100 mã hợp lệ**, **P = 0**, **V = 32** và **P&V = 0**.

Trong **Phân tích lịch sử**, chọn khoảng thời gian tương ứng để đối chiếu dữ liệu SSI_ONLY.

| Khoảng | Số phiên | Mã-lượt hợp lệ | P | V | P&V |
|---|---:|---:|---:|---:|---:|
| 1 năm | 244 | 24.310 | 952 | 3.712 | 711 |
| 3 năm | 742 | 71.796 | 3.689 | 10.993 | 2.452 |
| 5 năm | 1.241 | 118.327 | 6.269 | 17.830 | 3.920 |
| Toàn bộ lịch sử | 1.424 | 134.858 | 7.815 | 20.393 | 4.788 |

Trong toàn bộ lịch sử SSI_ONLY, có **23.420** mã-lượt đạt ít nhất một trong hai điều kiện P hoặc V. Tại các ngưỡng RVOL 1,2, 1,5 và 2,0, số mã-lượt đạt ngưỡng lần lượt là **36.070**, **20.393** và **8.901**.
