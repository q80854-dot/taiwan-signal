# 請 Codex 審查：F27 階段 0 探測程式（第 14 輪）與規劃第 18 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為（例如 Python 標準函式庫、Windows Job Object、HTTP／TLS 規範、證交所公開說明），但：
- **只採信權威機構與官方資訊**：官方文件、標準文件（如 RFC）、主管機關與交易所官網。每一項以網路資料為依據的判斷都要附來源網址。
- 部落格、論壇、彙整網站等非官方來源最多只能當線索，不得當判斷依據。
- 查不到官方依據就寫「未找到官方依據」，不得推測或補寫。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 18 版；§3.3「立即停止」「結案順序」；對照表第 30 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（161 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v13_answer.md

## 第 13 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | DNS 紀錄（dns_calls.log）寫入失敗被當成 `ERR io` 而可重試 | 子程序解析器入口的 DNS 紀錄寫入改經 `_local()`：任何 OSError 轉為 `LocalWriteError` → 管道送 `ERR local_write` → 主程序 `local_write_failed` 停送、不重試。規劃 §3.3「立即停止」列入 DNS 解析紀錄。 |
| 2 | 主程序先寫存證、後寫停止紀錄；存證失敗時漏寫當次停止紀錄 | `_classify()` 判定出停送原因後**立即** `trip()` 寫停止紀錄，再寫 `req_<n>.bin.gz`／`req_<n>.json`；存證區段整段 try/except：失敗即 `trip(停送原因或 record_write_failed)`、存帳本、`in_flight` 保留不結案、raise Stop。規劃新增 §3.3「結案順序」。 |
| 測試 | 需直接驗證兩個管道新分支 | 測試 65：HEAD 已交付後自行結束且無 DONE／ERR → `child_outcome_unconfirmed`；送 DONE 卻缺 done.json → `local_write_failed`；DNS 紀錄寫入失敗 → `local_write_failed`。各案確認當次不重試、停止原因正確、下次拒送且無 DNS／HTTP（`refused_without_request` 同比 HTTP 次數與工作資料夾數）。測試 66：已收到 403、gzip 存證寫入失敗 → 停止紀錄原因為 `http_403`、`in_flight` 保留、下次封存拒送。 |

請判定：1. 第 13 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收；4. 規劃第 18 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
