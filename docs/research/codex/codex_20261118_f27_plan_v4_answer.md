第 4 版已補上逐年抓取的事前上限、G0 優先順序與 197 個區段的互斥分類。階段 0 仍有兩個阻塞：主程序崩潰後，子程序可能繼續連線，而下一次執行可能在立即停止條件尚未寫入時放行。60 秒硬期限也和目前的終止流程不一致。本輪僅審查本機文件與程式碼，未連網、未修改檔案。

1. **§3.3 帳本與鎖未涵蓋主程序崩潰。** `locks.held` 的作業系統鎖會隨持鎖程序結束而釋放，但規劃沒有保證網路子程序隨之終止。若主程序在子程序仍連線時崩潰，新程序可拿到鎖並啟動另一個請求。若已收到 403 或 429，但停止紀錄尚未落盤，重啟又只把未補記的保留算作一次普通失敗，也可能繼續送出。請明定在確認舊子程序已退出前一律拒送，且未結案保留或未完成的停止狀態更新須先封存停送，經使用者確認才可恢復。停止紀錄的寫入失敗也須保留可供下次執行辨識的停送狀態。 [F27 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:38) · [跨程序鎖](/C:/Users/user/Documents/taiwan-signal/research/pipeline/locks.py:25) · [停止紀錄先例](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:130)

2. **§3.1 的 60 秒硬期限與驗收條件不一致。** 規劃在第 60 秒才呼叫 `terminate`，並允許再等 2 秒才 `kill`，同時要求子程序在 60 秒內已退出。請把終止與確認退出納入同一個 60 秒預算，並補一項主程序異常退出的離線驗收。子程序一取得 HTTP 狀態與標頭就應交給主程序，讓 403、429 或白名單外的重新導向即使本文讀取逾時，也會觸發停送。§3.3 的 `partial=true` 應限制本文作為資料證據，已取得的狀態與標頭仍用於執行停送規則。 [F27 §3.1–§3.4](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:19)

3. **其餘階段 0 控制與全量額度。** 專用 TLS context 保留憑證驗證並避開 `tpex_ssl` 的全域 opener。6 次總額度、5 秒節流、同一請求最多重試一次、5 MB 上限與原始回應留存均屬保守，子額度用罄也已改為只禁止該類嘗試。§4 已處理逐年模式事前定額、超額另核准及兩輪差異審查。階段 1 核准書仍應明列各輪如何分配重試額度，避免「同 §3」被解讀為沿用階段 0 的重試子額度。 [F27 §3–§4](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:25) · [TLS 先例](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tpex_ssl.py:7)

4. **§5 足以審查名單是否可作為官方事件來源，仍需補齊無效列的處置。** 分頁、去重前計數、生效日語意、原始證據追溯與區段衝突均已有檢查。§5.1 對不可解析日期只要求列出，§5.3 的 197 段分類卻沒有涵蓋「代號命中、唯一官方列的日期不可解析」的情況。請明定這類列不得產生可採用的連結，並納入分類或明列為阻擋該段結論的例外。A2 現行櫃買讀取流程已有 `date_unparsable` 且不指派區段的先例。F26-P2 的 T3 仍須待 A2 採用規則另審並重建後判定。 [F27 §5](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:57) · [A2 官方終止事件處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:413) · [F26-P2 結果](/C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RESULTS_20261118.md:52)

F27 規劃判定：需修正後再審