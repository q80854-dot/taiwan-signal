你是台灣股市研究資料庫的審查者。請以繁體中文回答。本輪為 F12-d 櫃買 otc 分類參數探測結果的第 2 輪審查。

第 1 輪你的判定是「需修正後再審」，必修四項：
1. 停止條件計數不符文字規劃（應按每次 HTTP 嘗試計數，連續第 3 次立即停止）。
2. 重新導向未納入硬上限（應停用自動跟隨或每跳計額度）。
3. 跨程序額度讀取應移入鎖內，並保存最後請求時間。
4. 報告應區分實測結果與保護機制保證（可用離線模擬驗證，不需新抓取）。

本輪修正在 commit d684519（`git show d684519` 或 `git diff HEAD~1`）：
- research/pipeline/f12d_tpex_otc_probe.py：_NoRedirect + OPENER；Budget 讀寫 last_request_epoch、failed() 每次失敗嘗試計數；get() 3xx／403／429／TLS 立即停止；main() 在鎖內建立 Budget。
- research/pipeline/tests/f12d_probe_check.py：假 opener 離線模擬（不連網），作者端執行 11/11 通過。
- docs/research/F12D_PROBE_REPORT_20261117.md 第 2 版：新增 §1.1。

請：
1. 逐項核對四項必修是否已落實，並檢查修正有無引入新問題（例如計數、額度帳格式相容於既有 12/30 帳、重試邏輯）。
2. 若環境許可，可執行 `python research/pipeline/tests/f12d_probe_check.py`（需環境變數 TS_DATA；不連網）；若無法執行請註明。
3. 判斷 F12-d 是否可結案。

限制：不得修改任何檔案、不得連網抓取。本審查不構成抓取許可，不放行模型訓練或回測。
最後一行請寫「F12-d 判定：可結案」或「F12-d 判定：需修正後再審」。
