# 補抓執行器（2026-11-16）。兩條線可同時跑：
#   powershell -ExecutionPolicy Bypass -File research\pipeline\run_fetch.ps1 -Lane finmind   # fm_more → fm_gap
#   powershell -ExecutionPolicy Bypass -File research\pipeline\run_fetch.ps1 -Lane tpex      # tpex_extra → tpex_chips
# 每個腳本跑完就執行 backup.py run（打包、逐檔驗證、放進雲端硬碟同步資料夾）。腳本可續跑：已存在的檔案會跳過。
param([ValidateSet("finmind", "tpex")][string]$Lane)
$ErrorActionPreference = "Continue"
# 一律以「使用者」環境變數為準：已開著的程式（例如啟動較早的終端機）可能還帶著舊值（2026-11-16 曾因此寫到錯的資料夾）
$u = [Environment]::GetEnvironmentVariable("TS_DATA", "User"); if ($u) { $env:TS_DATA = $u }
if (-not $env:FINMIND_TOKEN) { $env:FINMIND_TOKEN = [Environment]::GetEnvironmentVariable("FINMIND_TOKEN", "User") }
if (-not $env:TS_DATA) { throw "未設定 TS_DATA" }
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"; [Console]::OutputEncoding = [Text.Encoding]::UTF8   # Python 輸出 UTF-8，PowerShell 也以 UTF-8 解讀（否則紀錄檔中文成亂碼）
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$steps = if ($Lane -eq "finmind") { @("fm_more.py", "fm_gap.py") } else { @("tpex_extra.py", "tpex_chips.py") }
$failed = @()
foreach ($s in $steps) {
    Write-Host "===== $(Get-Date -Format s) 開始 $s"
    python (Join-Path $Here $s)
    $rc = $LASTEXITCODE
    if ($rc -ne 0) { $failed += "$s（結束碼 $rc）" }
    Write-Host "===== $(Get-Date -Format s) 結束 $s（結束碼 $rc），開始備份（失敗也先備份已抓到的部分）"
    python (Join-Path $Here "backup.py") run
    if ($LASTEXITCODE -ne 0) { $failed += "backup after $s（結束碼 $LASTEXITCODE）" }
}
# 2026-11-16 Codex 審查：抓取完成、備份完成、QC 通過是不同狀態；有任何失敗就不宣告完成，並以非零結束碼結束
if ($failed.Count -gt 0) {
    Write-Host "===== $(Get-Date -Format s) $Lane 未完成，失敗：$($failed -join '；')（重跑本執行器會從中斷處續抓）"
    exit 1
}
Write-Host "===== $(Get-Date -Format s) $Lane 抓取與備份完成（尚未經完整性 QC，請接著跑 fm_completeness_qc.py／verify_restore.py）"
