## 必修

- **跨日漏斗為 0 檔時，首頁仍會寫「本次無正式訊號」。** 用 Node 重現：先回傳 12/1 漏斗（初步候選 5 檔、正式訊號 0 檔）與 12/2 備援定案 2 檔，再以 HTTP 200 回傳相同漏斗及 `final: {"error": true}`。頁首正確保留 2 檔並標示「上一次讀到」，漏斗說明卻先寫「本次無正式訊號」，接著又寫 12/2 備援有 2 檔。這個分支漏用 `fnLbl`，應把 0 檔明確歸到「12/1 盤前定案」，並加入回歸測試。[dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7606)

## 複審結果

上一輪指定的兩個數字倒退都已修好。Node 重現確認，同日備援 2 檔遇到摘要讀取失敗時仍顯示 2 檔，12/2 備援 2 檔也優先於 12/1 漏斗的 3 檔。頁首、摘要連結與說明皆標示「上一次讀到」。[dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7575)

Node 也驗證了同日備援優先、未知／推定場次標籤、HTTP 200 部分失敗時保留資料及成功回傳 `null` 時清除舊定案、同時僅一筆摘要請求、卸載後在途摘要不更新且不再發送請求，以及試算器的 0.01 元精度與資金、價格上限。唯讀環境無法建立暫存目錄，pytest／Chromium 瀏覽器測試未能執行。

## 可選

- 跨日回歸測試目前用 12/2 備援 **0 檔**，可另加上一輪原始的 **2 檔**案例。測試資料上方也仍留著「舊備援不可覆蓋」的註解，與本輪預期相反。[test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:58) [test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:192)

**結論：不可合併。**