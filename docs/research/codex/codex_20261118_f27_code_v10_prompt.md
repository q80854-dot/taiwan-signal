# 請 Codex 審查：F27 階段 0 探測程式（第 10 輪）與規劃第 14 版

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫檔或連線的程式）。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 14 版；對照表第 26 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（132 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v9_answer.md

## 第 9 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 測試 53 注入時點早於保留落盤 | 改為包裝 `read_approval_raw()`：只有在全域檔與帳本都已有該筆 in_flight 後（即放行前的核准檢查）才換核准；斷言帳本與全域檔都保留該筆 in_flight、0 次解析、0 請求、新核准未被覆寫、下次拒送。 |
| 2 | 驗證器未檢查 consec_fail；單調基準 0／負數 | `_validate_ledger()` 另驗：`consec_fail` 為 0～2 的整數；各分項與 total 為非負整數；有已放行或已結案紀錄時，兩個單調基準須為正數（`last_go` 另須不早於最後一次放行）。測試 57：consec_fail=-1、last_go_mono=0、last_net_mono 負數 → 各自封存、0 請求。 |
| 3 | 重開機修復寫出驗證器拒收的帳本；測試 55 用空帳本 | 改為：尚未處理過的一批舊開機值出現時，把本帳本兩個單調基準設為「現在」並記 `stale_ack`（舊值上限）後寫回——基準仍為正數、可通過驗證，效果是只等一次 pace；其他帳本中大於目前值的舊值不併入；已處理過、仍殘留在記憶體的舊值保守視為「現在」。不再使用 `pace_reset_until_mono`。測試 55 改用已有結案紀錄的帳本（1.18 秒，pace=1，上限 1.9×pace 以排除等兩次）；測試 56 跨核准（舊核准帳本為舊開機值、新核准第一筆 1.19 秒，之後 1.08 秒不再重複等待）。 |
| 4 | 多個或無法解析的 Location | `head_stop()`：多個 Location → `redirect_multiple_location`；`urljoin` 例外 → `redirect_unparsable`，都走停送並正常寫停止紀錄。測試 58。 |

請判定：1. 第 9 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收；4. 規劃第 14 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
