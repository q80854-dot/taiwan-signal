# 請 Codex 審查：F27 階段 0 探測程式（第 13 輪）與規劃第 17 版

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫檔或連線的程式）。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 17 版；對照表第 29 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（153 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v12_answer.md

## 第 12 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1、2 | 本文與 error.json 都寫不成、本文關檔失敗、HEAD 已交付後 head.json 寫入失敗 → 可重試 | 子程序：所有本機紀錄（tls.json、head.json、本文開檔／寫入／flush／關檔、done.json）的 OSError 一律轉為 `LocalWriteError`；三種例外分支都**先經管道**送 `ERR local_write`／`ERR tls_verify`／`ERR io`，再嘗試寫 error.json；完成時（done.json 落盤後）送 `DONE`。主程序 `_classify()` 以管道為準：`ERR local_write` → 停送；子程序自行結束且已交付標頭，卻沒有 DONE 也沒有 ERR → `child_outcome_unconfirmed` 停送；有 DONE 卻沒有 done.json → 停送。管道驗證接受這幾種行，其餘仍視為格式不符。測試 64：本文＋error.json 都寫不成、本文檔關閉失敗、HEAD 已交付後 head.json 寫入失敗 → 各自 local_write_failed 停送、不重試。 |
| 測試 | 「下次零請求」只比 HTTP 次數 | 共用檢查 `refused_without_request()` 另比對工作資料夾數（沒有建立子程序＝沒有任何解析）。 |

請判定：1. 第 12 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收；4. 規劃第 17 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
