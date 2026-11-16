# 每日增量（Windows 工作排程器，台北 23:37）：FinMind 每日資料、櫃買每日行情、櫃買盤後與籌碼延伸到最新已收盤交易日，最後備份。
# 正在被其他程序執行的腳本（例如補抓中的 tpex_extra.py）這次跳過，避免同時寫同一份資料。紀錄：<TS_DATA>\_backup\daily.log
$u = [Environment]::GetEnvironmentVariable("TS_DATA", "User"); if ($u) { $env:TS_DATA = $u }
if (-not $env:FINMIND_TOKEN) { $env:FINMIND_TOKEN = [Environment]::GetEnvironmentVariable("FINMIND_TOKEN", "User") }
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"; [Console]::OutputEncoding = [Text.Encoding]::UTF8   # Python 輸出 UTF-8，PowerShell 也以 UTF-8 解讀（否則紀錄檔中文成亂碼）
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $env:TS_DATA "_backup\daily.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
foreach ($s in @("fm_daily.py", "tpex_daily.py", "tpex_extra.py", "tpex_chips.py")) {
    $busy = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*$s*" }
    if ($busy) { "===== $(Get-Date -Format s) 跳過 $s（正在執行中）" | Out-File $log -Append -Encoding utf8; continue }
    "===== $(Get-Date -Format s) 開始 $s" | Out-File $log -Append -Encoding utf8
    python (Join-Path $Here $s) 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
}
"===== $(Get-Date -Format s) 備份" | Out-File $log -Append -Encoding utf8
python (Join-Path $Here "backup.py") run 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
