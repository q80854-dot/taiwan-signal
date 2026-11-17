# 請 Codex 審查：F26-P2 程式第 2 版修正（第 3 輪）

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫入資料夾的建置）。

## 要審的檔案

- 規則：`docs/research/F26_P2_RULES_20261118.md`（第 11 版，§3.2、§9 第 3、4 點、§12、§14 第 42–45 項）
- 程式：`research/pipeline/evidence_tier.py`
- 測試：`research/pipeline/tests/evidence_tier_check.py`（130 項全過）
- 你上一輪的意見：`docs/research/codex/codex_20261118_f26p2_code_v2_answer.md`

## 第 2 輪意見的處理

| 意見 | 處理 |
|---|---|
| 1. T3 not_computable 分支漏報占比 | `eval_t3` 先組 `base`（計數、兩側下市占比、四個其他組別占比、供應商參考），所有狀態都輸出；比率皆為 `{value, zero_denominator}`。端到端測試（全部終止改為 VENDOR）驗證原因碼、四組占比有值、供應商參考有值、`dev_trial_allowed=false`。 |
| 2. 每日代號數漏掉無觀測列的交易日 | 建完逐日統計後，對開發期每個日曆交易日補 0（`daily_codes` 與年平均都以日曆日為分母）。端到端測試：刪除 2026-11-11 全部 daily_view 列，驗證該日 [0]*6、日期集合＝日曆、2026 年 S4 平均以日曆日計。 |
| 3. 證據路徑誤標 | 新增 `inclusion_path(v, o)`，依 §6 各變體判定式：S0＝A2 判定；S1／S3＝快照普通股或身分＋格式；S2＝A2 型別已知；S4＝身分＋格式；S5＝快照普通股；停牌路徑同理。快照狀態另列為描述欄 `snapshot_state_desc`。測試以獨立函式核對各變體類型路徑，並確認 S2、S4 不出現 `snapshot_common`。 |
| T2 空集合 | `eval_t2` 另報 `day_emptiness`（兩側皆空、僅一側空、兩側皆非空日數）；規則不改（皆空仍計一致），實際比例在結果文件報告。混合案例單元測試。 |
| 供應商參考措辭 | §9 第 3 點改為「參考占比不參與門檻判定」，並明寫同批事件仍依 §3.2 作快照衝突（保守撤回連結，不是以供應商資料認定下市）。 |
| 停牌 JSON 非物件 | `json_not_object` → 年度來源不合格，不中斷；測試 `null`。 |
| 轉板日期 | 有 `effective_date` 用之、下界含等號；只有「無日期且轉入本區段」例外；§3.2 明列。測試：帶日期轉出恰在 first_seen → link_broken。 |
| git status 非零 | 記入 `git_error`（`status: …`），`evidence_tier_uncommitted=null`；測試以假 subprocess。 |
| 預設日曆路徑 | 測試把 `cal_util.CACHE` 指向構造檔，`cal_path=None` 走預設路徑解析成功。 |
| link_conflict | 另報 `segments_hit_by_link_conflict_terminations`、`segments_link_broken_only_by_link_conflict`、`segments_with_event_conflict`；補窗口外（2026-12-01）不阻斷的反例。 |
| 缺的反例 | 補 F6 `a2_manifest_sha256` 不符、F6 `outputs` 不符、停牌事件區段外鍵懸空（加上原有 direct_inputs 不符、轉板懸空、事件缺 id、已連結終止缺 segment_id）。 |

## 請判定

1. 第 2 輪各點是否已正確處理；有無新引入的錯誤。
2. 規則第 11 版（含 §3.2 終止事件範圍與轉板日期）是否可作為本次建置依據。
3. 測試是否足以驗收。
4. 最後一行請寫「F26-P2 程式判定：可執行」或「F26-P2 程式判定：需修正後再審」。
