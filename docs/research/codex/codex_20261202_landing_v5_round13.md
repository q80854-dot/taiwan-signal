**可合併。** `cd6d168..14b7d2a` 已修好上一輪唯一必修。舊版在 `scan.none → HTTP 500` 後仍顯示「第一次掃描完成後…」。新版的掃描日期與漏斗說明都顯示「掃描摘要暫時讀不到」。連續兩次 HTTP 500 後，下一次成功回應也能恢復顯示正確的 3 檔正式訊號。 [修正程式碼](/home/user/taiwan-signal/templates/dashboard.html:7664) · [回歸斷言](/home/user/taiwan-signal/tests/test_landing_browser.py:241)

用 Node VM 執行兩版實際的 `loginWall()`，列舉 **94 種初次載入、8,836 組一次更新、8,000 組兩次更新**，涵蓋 HTTP 500、掃描與定案區塊個別或同時失敗、`none`、跨日與同日備援。比對欄位的差異只出現在兩種情況：修正 `none → 500` 的誤導文字，以及 `scan.error → 500` 時移除日期欄重複的失敗提示。跨日與同日備援的檔數及「上一次讀到」標示均通過檢查。

Playwright 因唯讀檔案系統無法建立暫存目錄。本輪以 Node 模擬 DOM、計時器與 API 回應來驗證摘要邏輯，瀏覽器端到端測試未執行。

**必修：無。可選：無。**