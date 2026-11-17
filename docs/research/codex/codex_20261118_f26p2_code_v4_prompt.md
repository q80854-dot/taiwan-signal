# 請 Codex 審查：F26-P2 程式修正（第 4 輪）

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫入資料夾的建置）。

- 規則：`docs/research/F26_P2_RULES_20261118.md`（第 11 版；本輪只改 §2 日曆讀法、§14 第 46 項）
- 程式：`research/pipeline/evidence_tier.py`
- 測試：`research/pipeline/tests/evidence_tier_check.py`（135 項全過）
- 上一輪意見：`docs/research/codex/codex_20261118_f26p2_code_v3_answer.md`

## 第 3 輪意見的處理

| 意見 | 處理 |
|---|---|
| 1. link_conflict 範圍 | 只納入 `market is None`；成對測試：1121（market=None，窗口內）→ link_broken；1123（market="twse"，同日期）→ 不納入、linked_common、`event_conflict=[]`。 |
| 2. 失連統計口徑 | 欄名改為 `segments_snapshot_link_lost_only_by_link_conflict`，加上「快照有此碼」條件，並附口徑說明（區段層；逐列身分另計）。測試加入無區段代號 1125 的 link_conflict 事件，確認不計入。 |
| 3. 帶日期轉板測試 | 1122：轉入上櫃區段 first_seen＝2026-11-20（快照日後、晚於轉出區段 last_seen，不觸發代理日與 `transfer_overlap`），`effective_date`＝轉出區段 first_seen → 直接斷言 `event_conflict==["transfer:E15"]`、`identity_ok=1`、link_broken。1124：帶日期轉入恰在本區段起點 → `["transfer:E17"]`、link_broken。1120（無日期轉入）→ `[]`。 |
| T3 閘門隔離 | 抽出 `trial_gate(t1, t2, t3)`；端到端案例以測試替身強制 T1、T2 為 pass，驗證只因 T3 not_computable 即 `dev_trial_allowed=false`；另單元測試閘門。 |
| 通用年平均測試 | 改用獨立日曆 `CAL` 作日期集合。 |
| halt_path | 新增逐變體停牌路徑的獨立核對。 |
| §2 日曆文字 | 改為直接讀 `cal_util.CACHE` 一次、同一份位元組完成指紋、雜湊與解析。 |

## 請判定

1. 第 3 輪各點是否已正確處理；有無新引入的錯誤。
2. 測試是否足以驗收。
3. 最後一行請寫「F26-P2 程式判定：可執行」或「F26-P2 程式判定：需修正後再審」。
