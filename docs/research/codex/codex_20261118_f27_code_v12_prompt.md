# 請 Codex 審查：F27 階段 0 探測程式（第 12 輪）與規劃第 16 版

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫檔或連線的程式）。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 16 版；對照表第 28 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（147 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v11_answer.md

## 第 11 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 完整網址形式的 Location 在檢查前被正規化（Tab） | `check_url()` 在 `urlsplit()` 之前先檢查原值：含 0x21～0x7e 以外字元（控制字元、空白、Tab、換行、非 ASCII）或反斜線即拒；CLI 網址與兩種形式的 Location 都經此檢查。測試 60：`check_url` 對 Tab／空白／換行拒絕；伺服器回 `Location: https://www.twse.com.tw/a<Tab>b` → 停送（redirect_off_whitelist）、下次 0 請求。 |
| 2 | 暫存本文寫入失敗走可重試分支、可能遺失封鎖訊號 | 子程序：命中封鎖標記時先送 BLOCK、再寫入；本文寫入（含開檔）失敗改拋 `LocalWriteError`，`error.json` 記 `kind=local_write`（與網路讀取失敗分開）；主程序 `_classify()` 對 `local_write` 一律停送（`local_write_failed`，不重試）。測試 61：同一讀取區塊含封鎖標記且寫入失敗 → block_page 停送；測試 62：一般回應寫入失敗 → local_write_failed 停送、不重試、下次 0 請求。 |
| 其他 | 逐筆序號 n 可為布林 | `_validate_ledger()` 要求 n 為非布林整數；測試 63：n=true → 封存、0 請求。 |

請判定：1. 第 11 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 測試是否足以驗收；4. 規劃第 16 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
