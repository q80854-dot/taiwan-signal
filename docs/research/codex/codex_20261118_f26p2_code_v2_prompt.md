# 請 Codex 審查：F26-P2 程式第 2 版（evidence_tier v2）與規則第 11 版修正

你是本專案的審查者。請只讀本機檔案（唯讀、不連網、不修改檔案、不跑會寫入資料夾的建置）。

## 要審的檔案

- 規則：`docs/research/F26_P2_RULES_20261118.md`（第 11 版；第 10 版你已判定可實作，第 11 版只改 §9 第 3、4 點、§8 不變、§12、§14 第 42 項）
- 程式：`research/pipeline/evidence_tier.py`（第 2 版）
- 測試：`research/pipeline/tests/evidence_tier_check.py`（118 項全過）
- 你上一輪的意見：`docs/research/codex/codex_20261118_f26p2_code_v1_answer.md`

## 第 1 輪意見的處理

| 意見 | 處理 |
|---|---|
| (a) 輸入完整性 | `EXPECTED` 鎖定 A2 六個檔、F6 MANIFEST 與兩個產物、ISIN CSV 的 SHA-256；另交叉核對：F6 MANIFEST 的 `a2_manifest_sha256`＝A2 MANIFEST 實際雜湊；F6 `direct_inputs` 的 daily_view／quote_observation＝實際雜湊；F6 `outputs` 的兩個產物＝實際雜湊。任一不符 → BuildError。 |
| (b) 事件與區段驗證 | 事件缺 `event_id` → BuildError；終止／停牌事件有 `segment_id` 但不存在、轉板 from/to、身分候選 segments 懸空 → BuildError；終止事件缺 `segment_id` 而 link 不屬 `{no_segment, link_conflict}` → BuildError（真實資料有 413 筆 `link_conflict` 終止，無 segment_id、market=None）。daily_view 上市列的區段 market／code 必須與列一致。 |
| (c) S2 | 改用 `hard_ok_p`（不含 §3.4 快照阻擋）。測試：快照非普通股但 A2 型別已知 → S2=1；換快照 S2 完全不變。 |
| (d) 停牌狀態 | 已知停牌＝`{halt_event_on_date, halt_end_unknown, halted_full_day_confirmed}`；非停牌＝`{coverage_unknown, no_official_record_in_verified_scope}`；其他值（上市列）→ BuildError。`no_known_halt_in_source` 只在 A2 狀態為 `coverage_unknown`、來源年度 ok、涵蓋非 none、日期 ≥ 2011-10-03 時成立（依規則字面；`no_official_record_in_verified_scope` 目前固定建置不存在，若出現則歸 `unknown`，偏保守）。 |
| (e) T3 | 整數交叉相乘；另報兩側轉出、原因不明占比；測 1/12 對 4/75 恰 3pp → pass、1/12 對 3/75 → fail。 |
| (f) 快照衝突事件 | 終止：連到該代號任一上市區段的任何證據等級終止事件＋上市 `no_segment` 終止＋市場未定（None）的 `link_conflict` 終止（保守納入），生效日在 [first_seen, 2026-11-14]。轉板無日期：以 to_segment.first_seen 為代理日，落在 (first_seen, 2026-11-14] 才算（轉入本區段的起點不算）。code_change：上市或市場未標、日期窗口內。身分「終止日 ≤ last_seen」改用 ≤（與 A2 `d ≥ 生效日` 一致）。`identity_link_unconfirmed` 逐列判定：`link = 區段條件 ∧ 該列 identity_ok`，snapshot_state 改為逐列；D3_retro 用 t−1 那一列。 |
| (g) 快照分類 | `linked_common` 只在 section＝「股票」且 CFI 以 ES 開頭；section 含非普通股標題或 CFI 非空且非 ES → `linked_noncommon`；其餘 → `snapshot_pending`。 |
| (h) 報告 | 新增：S0–S5 逐日不重複代號數（`variant_daily_codes`）與年平均；各變體按證據路徑（快照狀態、停牌狀態、類型路徑）的納入列數；S3↔S4、S3↔S5、S4↔S5 雙向；三種決策日狀態的天數與日期；全部比率以 `{value, zero_denominator}` 輸出，無候選年度也列出；`code_format_strength`＝「格式推定（弱）」欄（觀測格與決策格）。 |
| (i) MANIFEST | git 失敗 → `git_commit=None` 並記 `git_error`；另記 `evidence_tier_uncommitted`。測試以假 subprocess 驗證。 |
| (j) 日曆 | 同一份位元組做指紋、解析、完整雜湊；新增 `cal_path`、`cal_short` 參數供測試；測試走真實快取檔讀取路徑（離線）。 |
| (k) 補測 | 雜湊竄改、F6 交叉參照不符、事件缺 id、懸空外鍵、已連結終止缺 segment_id、daily_view 區段代號不符、停牌狀態不在值域、同雜湊但停牌 JSON 解析失敗、halt_end_unknown／halted_full_day_confirmed、last_seen 與快照日之間的終止、link_broken 優先於 pending、快照命中但 last_seen≠末日、轉出代理日、轉入不算、link_conflict 終止、單列 price_fields_ok=0、只因終止而不可成交（t 在表、價格 ok、原因碼只有 t_terminated）、多區段另一段帶停牌旗標不污染、報告欄位以獨立計算核對。 |

## 實作時新發現（規則第 11 版，請一併判定）

以真實輸入執行 `load_inputs` 與 `segment_facts`（只讀、未建置）：載入 124 秒、全部驗證通過（停牌原檔 2011–2026 全部 ok）。上市 1,590 個區段的生命週期：存續 1,389、原因不明 197、轉出 4、**官方終止下市 0**。原因：A2 的官方終止事件只來自上櫃（`security_master.py` 的 tpex_chips 終止上櫃）；連到上市區段的終止事件只有 162 筆，全是 `VENDOR`（FinMind TaiwanStockDelisting，market_inferred）。

因此第 10 版 §9 第 3 點會以 0 對 0 判 `pass`，沒有檢定力。第 11 版改為：候選側組 (1) 列數為 0 → `not_computable`（`no_official_delisted_in_candidates`），開發試驗不進行；供應商終止連結區段的兩側占比只報告、不改生命週期、不設 `t_terminated`、不參與判定。這比第 10 版嚴格，不放寬權威來源鐵則。補齊證交所官方終止上市資料屬另案。

另：連結衝突快照判定的 413 筆 `link_conflict` 終止（無 segment_id、market=None）以代號保守納入，真實資料上市區段中有事件衝突者 169 段、`link_seg_ok`=1 者 1,373 段。

## 請判定

1. 第 1 輪各點是否已正確處理；有無新引入的錯誤。
2. 第 11 版 §9 第 3、4 點修正與供應商參考報告是否恰當；是否還有其他門檻在真實資料上會空洞通過（請依程式與上述真實資料數字判斷）。
3. `link_conflict` 終止的保守處理是否可接受。
4. 測試是否足以驗收。
5. 最後一行請寫「F26-P2 程式判定：可執行」或「F26-P2 程式判定：需修正後再審」。
