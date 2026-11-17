第 5 版已把終止子程序與確認退出納入同一個 60 秒預算，也補上即時傳遞 HTTP 狀態與標頭、階段 1 各輪重試額度，以及無效日期的分類。依 §9，階段 0 仍有兩個需要修正的停送缺口。我僅審查本機文件與程式碼，未連網或修改檔案。

1. **§9.1 仍須明定跨核准 ID 的崩潰復原。** §3.3 的帳本按核准 ID 分檔，但前置檢查只明列讀取當次核准的帳本。若核准 A 留下 `in_flight` 時主程序崩潰，且兩處停止紀錄都尚未落盤，核准 B 取得共用鎖後可能看不到 A 的未結案保留。請明定在共用鎖內，任何核准 ID 都須先檢查全域未結案狀態。發現未結案保留即封存停送，確認舊子程序已退出並經使用者確認後才可恢復。離線驗收應涵蓋換用核准 ID、兩處停止紀錄都未落盤的情境。 [F27 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:38)
2. **§9.1 與 §9.2 仍須明定子程序何時可以開始連線。** 規劃要求先持久化含 PID 與建立時間的 `in_flight`，再啟動子程序。請將「建立子程序」與「允許開始 DNS」寫成兩個明確步驟。例如先以暫停狀態建立子程序，確認已加入設有 `KILL_ON_JOB_CLOSE` 的 Job Object，並持久化含子程序身分的保留紀錄，再放行。加入 Job Object 或寫入紀錄失敗時須停止，並確認子程序退出。離線驗收應涵蓋子程序剛建立、尚未加入 Job Object 時主程序異常退出的情境，確認子程序從未開始 DNS 或連線。 [F27 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [F27 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:39)

**§9.2 其餘控制可接受。** 白名單、6 次連線嘗試、至少 5 秒節流、單一請求最多重試一次、5 MB 上限及原始回應留存均有明確規則。專用 TLS context 保留憑證鏈與主機名驗證，並避開 `tpex_ssl` 的全域 opener。部分本文排除於資料證據之外，已取得的狀態與標頭仍適用停送規則。 [F27 §3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:16) · [TLS 先例](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tpex_ssl.py:7)

**§9.3 的驗證設計足以供後續審查。** §5 涵蓋分頁完整性、去重前計數、生效日語意、原始證據追溯與區段衝突。`date_unparsable` 已明定不得產生連結候選，並納入 197 個區段的互斥分類，符合現行櫃買官方終止事件的處理先例。實際來源能否採用，仍須看抓取後的驗證結果。T3 須待 A2 採用設計另審並重建後判定。 [F27 §5](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:60) · [A2 官方終止事件處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:413) · [F26-P2 結果](/C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RESULTS_20261118.md:52)

F27 規劃判定：需修正後再審