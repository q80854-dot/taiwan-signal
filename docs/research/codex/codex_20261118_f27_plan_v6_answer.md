第 6 輪規劃可送使用者核准階段 0。審查僅讀取指定的本機文件與程式，未連網、未修改檔案。

1. **§9.1｜第 1 輪三項要求與第 5 輪兩項意見均已處理。** 專用 TLS context 保留憑證鏈與主機名驗證，僅在該 context 清除 `VERIFY_X509_STRICT`。全域未結案檔在共用鎖內先於個別核准與帳本檢查，換用核准 ID 仍會停送。子程序須先加入 Windows Job Object，且兩處 `in_flight` 保留均已持久化，才可開始 DNS 或連線。兩個情境均已列入離線驗收。階段 1 另行核准，並固定各輪、合計及各輪獨立的重試額度。 [階段 0](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:18>) · [帳本與停送](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:38>) · [階段 1](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:50>)

2. **§9.2｜階段 0 限制完整且保守。** 含重試最多 6 次，DNS 或連線前即扣額，兩次請求開始至少相隔 5 秒。單次 60 秒涵蓋終止與退出確認，無法確認即封存停送。白名單限定證交所指定主機，重新導向不跟隨。已收到的部分本文仍留存並標記 `partial=true`，已取得的狀態與標頭照常觸發停送。這些控制仍須在實作後通過規劃所列的離線驗收。 [請求限制與驗收](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:18>) · [停止規則與保存](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:30>)

3. **§9.3｜驗證項目足以供後續審查 A2 是否採用。** §5 涵蓋分頁完整性、去重前後計數、生效日語意、原始證據追溯，以及 197 個疑似終止區段的互斥分類。不可解析日期不產生連結候選，區段內事件列為衝突，G0–G2 僅列候選。實際採用仍須等抓取後確認來源完整性與生效日語意，再經 A2 設計審查。 [來源與連結驗證](</C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:61>) · [A2 既有終止事件處理](</C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:413>)

F27 規劃判定：可送使用者核准階段 0