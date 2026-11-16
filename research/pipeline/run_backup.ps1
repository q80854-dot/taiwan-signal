# 定時備份（Windows 工作排程器每 2 小時呼叫）：python backup.py run，紀錄附加到 <TS_DATA>\_backup\backup.log
$u = [Environment]::GetEnvironmentVariable("TS_DATA", "User"); if ($u) { $env:TS_DATA = $u }   # 以使用者環境變數為準
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"; [Console]::OutputEncoding = [Text.Encoding]::UTF8   # Python 輸出 UTF-8，PowerShell 也以 UTF-8 解讀（否則紀錄檔中文成亂碼）
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $env:TS_DATA "_backup\backup.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
"===== $(Get-Date -Format s)" | Out-File $log -Append -Encoding utf8
python (Join-Path $Here "backup.py") run 2>&1 | ForEach-Object { "$_" } | Out-File $log -Append -Encoding utf8
$rc = $LASTEXITCODE
if ($rc -ne 0) { "===== 備份失敗（結束碼 $rc）" | Out-File $log -Append -Encoding utf8; exit $rc }
