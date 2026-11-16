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
foreach ($s in $steps) {
    Write-Host "===== $(Get-Date -Format s) 開始 $s"
    python (Join-Path $Here $s)
    Write-Host "===== $(Get-Date -Format s) 結束 $s（結束碼 $LASTEXITCODE），開始備份"
    python (Join-Path $Here "backup.py") run
}
Write-Host "===== $(Get-Date -Format s) $Lane 全部完成"
