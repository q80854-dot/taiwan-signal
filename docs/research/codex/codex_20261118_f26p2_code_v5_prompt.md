# 請 Codex 審查：F26-P2 程式修正（第 5 輪）

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫入資料夾的建置）。

- 程式：`research/pipeline/evidence_tier.py`
- 測試：`research/pipeline/tests/evidence_tier_check.py`（136 項全過）
- 上一輪意見：`docs/research/codex/codex_20261118_f26p2_code_v4_answer.md`

## 第 4 輪意見的處理

| 意見 | 處理 |
|---|---|
| 1125 驗收缺口 | 1125 改為有唯一上市區段（2011-09-30～2026-11-13）、無身分問題、無 ISIN 快照，保留窗口內 E18。斷言：`event_conflict==["termination:E18"]`、`identity_reasons==[]`、逐列 `snapshot_absent`；命中區段數 2、失連區段數 1。另做突變檢查：暫時移除 `f["isin"] is not None` 後，該斷言 FAIL；已還原。 |
| 欄名歧義 | `link_conflict_terminations_twse_or_unknown` 改名為 `link_conflict_terminations_market_unknown`。 |

## 請判定

1. 第 4 輪兩點是否已正確處理；有無新引入的錯誤。
2. 最後一行請寫「F26-P2 程式判定：可執行」或「F26-P2 程式判定：需修正後再審」。
