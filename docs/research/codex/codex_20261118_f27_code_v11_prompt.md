# 請 Codex 審查：F27 階段 0 探測程式（第 11 輪）與規劃第 15 版

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫檔或連線的程式）。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 15 版；對照表第 27 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（139 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v10_answer.md

## 第 10 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 舊開機大值在聚合時遮住本開機的 DNS 基準 | `pace_history()` 聚合前先比對目前單調時間：大於目前值的單調欄位歸入 `stale_max`，不參與 `last_go_mono`／`last_net_mono` 的最大值；`_pace_wait()` 以 `stale_max` 判斷是否需處理舊值；`approve()` 只繼承本開機基準與 `stale_ack`。測試 59：C1 帳本為舊開機值 → C2 解析延遲 2 秒 → C3，兩次底層解析開始間隔 1.097 秒（pace=1）。 |
| 2 | `Location: https://` 被補全成站內 | `head_stop()` 先檢查原始 Location：只接受 `/` 開頭（非 `//`）且為可列印 ASCII、不含反斜線、補成站內網址後通過白名單者，或本身即完整且通過白名單的 https 網址；其餘（空值、`https://`、`https:`、`//主機`、相對片段）→ `redirect_invalid_location`，無法解析 → `redirect_unparsable`，站外完整網址 → `redirect_off_whitelist`，多個 → `redirect_multiple_location`。測試 58 加入 `https://` 與 `//evil.example/x`。 |
| 其他 | 布林當數字；last_go 可早於 go_utc 近 1 秒 | 計數與節流欄位一律排除布林（測試 57 加入 consec_fail=true、last_go_mono=true）；放行時 `last_go` 與 `go_utc` 由同一個牆鐘採樣產生，驗證改為不得早於（容許 1e-6 浮點誤差）。 |
| 測試 | 47 的競態 | 測試 47 的替身改為等到底層解析起點實際寫入後才讓 flush 失敗。 |

請判定：1. 第 10 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收；4. 規劃第 15 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
