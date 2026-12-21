# Dung VIKI OS / Viki OS cuc bo - chi dung tien trinh thuoc thu muc nay va port $port (mac dinh 7778).
$port = if ($env:JAVIS_PORT) { [int]$env:JAVIS_PORT } else { 7778 }
$root = $PSScriptRoot
$killed = $false

Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object {
  $_.CommandLine -like "*$root*" -or $_.ExecutablePath -like "$root*"
} | ForEach-Object {
  Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  Write-Host "  - Da tat python PID $($_.ProcessId)"
  $killed = $true
}

# Phong ho: chi dung tien trinh dang nghe dung $port (mac dinh 7778, khong bao gio cham 7777)
Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
  Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
  Write-Host "  - Da tat PID $($_.OwningProcess) (chu port $port)"
  $killed = $true
}

if (-not $killed) { Write-Host '  (Khong thay server nao dang chay)' }

$stateDir = $env:JAVIS_STATE_DIR
if (-not $stateDir) { $stateDir = Join-Path $root "server" }
try { Set-Content -Path (Join-Path $stateDir "stopped-on-purpose") -Value (Get-Date -Format s) -Encoding ASCII -ErrorAction Stop } catch { }
exit 0
