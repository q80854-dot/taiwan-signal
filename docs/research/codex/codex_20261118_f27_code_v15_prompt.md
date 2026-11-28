# 請 Codex 審查：F27 階段 0 探測程式（第 15 輪）與規劃第 19 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為（例如 Python 標準函式庫、Windows Job Object、HTTP／TLS 規範、證交所公開說明），但：
- **只採信權威機構與官方資訊**：官方文件、標準文件（如 RFC）、主管機關與交易所官網。每一項以網路資料為依據的判斷都要附來源網址。
- 部落格、論壇、彙整網站等非官方來源最多只能當線索，不得當判斷依據。
- 查不到官方依據就寫「未找到官方依據」，不得推測或補寫。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 19 版；§3.3「結案順序」「錯誤紀錄」；對照表第 31 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（174 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v14_answer.md

## 第 14 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 已知 403 等停送原因，但 `_classify()` 讀暫存檔失敗 → 當次漏寫停止紀錄；連敗與總額度停送在存證後才判定 | `attempt_once()`：監看階段的 `stop` 一有值，**在呼叫 `_classify()` 之前** `trip()`；`_classify()` 包 try/except：例外 → `trip(stop or "record_read_failed")`、存帳本、`in_flight` 保留、raise Stop。`consec_fail` 更新與 `stop_now`（含 `consecutive_failures`、`quota_exhausted`）移到**存證之前**判定並寫停止紀錄；存證失敗時停止原因用 `stop_now or "record_write_failed"`。 |
| 2 | `ERR io` 後 `error.json` 寫不成 → 可重試 | 子程序：一般錯誤與 TLS 驗證錯誤分支，`error.json` 寫入失敗即再送一則 `ERR local_write`。主程序 `_classify()`：只要管道任何一則是 `ERR local_write` 就以它為準（不再只取第一則 ERR）。 |
| 3 | 第一次 `trip()` 回傳值未檢查，第二次寫成功就結案 | 存證前那一次 `trip()` 的失敗清單 `trip_bad` 傳入 `_finish_entry()`；`_finish_entry()` 有 `trip_bad` 時不再重寫，非空即保留 `in_flight`、raise Stop。 |
| 測試 | 需補強 | 測試 65 的 DNS 紀錄案另斷言當次無 `resolver_start.log`（底層解析未開始）且 HTTP 次數未增加。測試 66 在 gzip 故障注入**當下**檢查停止紀錄已是 `http_403`。新增：67 暫存檔讀取失敗（已知 403 → `http_403`；無已知原因 → `record_read_failed`；皆不重試、保留 `in_flight`、下次拒送）；68 解析失敗（`ERR io`）後 `error.json` 寫不成 → `local_write_failed`、只用 1 次額度，另有對照組（寫得成 → 重試 1 次後連敗停送）；69 第一次停止紀錄寫入失敗、之後可寫 → 該筆仍為 `in_flight`；70 連續第 2 次 500 的存證失敗 → 故障當下停止紀錄已是 `consecutive_failures`。 |

## 需揭露的測試現象

修正後第一次跑全部測試時，既有的測試 6「DNS 延遲」（解析延遲 8 秒 → 期限內終止、重試 1 次後連敗停送）有 2 項失敗：只記到 1 次嘗試、停送原因不是 `consecutive_failures`（當時未輸出停送訊息）。單獨重跑此情境 4 次皆通過；加入失敗時的診斷輸出後再跑全部，174 項全過、未重現。原因未確認，可能與整套測試負載下的時序有關。請一併評估：這個現象是否可能代表正式程式在某種時序下有不安全的行為（超額、未停送），或只是測試本身的時序敏感。

請判定：1. 第 14 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收（含上述偶發失敗）；4. 規劃第 19 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
