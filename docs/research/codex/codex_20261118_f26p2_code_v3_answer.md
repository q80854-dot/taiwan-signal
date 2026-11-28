**程式第 2 版需修正後再審。** 上一輪要求的 T3 報告、零觀測日和證據路徑均已修正。這輪仍有兩處 §3.2 實作問題，以及一個會掩蓋轉板日期回歸的測試。

### 須修正

1. **`link_conflict` 終止事件的納入範圍比規則寬。** §3.2 限定無區段外鍵、且市場未定的 `link_conflict` 終止事件。程式另接受 `market="twse"`。若這類事件的日期落在窗口內，就可能撤回原本有效的快照連結，進而改變 S3、`D3_retro` 和 T2。我核對了 A2 產生器，現行終止事件的這類 `link_conflict` 使用 `market: null`，所以這是規則與實作不一致，尚無證據顯示鎖定輸入的結果已受影響。應以成對測試確認相同事件在 `market=null` 時納入、在 `market="twse"` 時排除。 [規則 §3.2](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:51) · [事件篩選](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:345) · [A2 事件連結](C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:108)

2. **`segments_link_broken_only_by_link_conflict` 會把沒有快照的區段算成連結破裂。** 目前只檢查區段層級的衝突、身分與末日條件。若代號沒有 ISIN 快照，`row_snapshot()` 會一律回傳 `snapshot_absent`，該區段卻仍可能計入此欄。若欄位要表示實際轉成 `link_broken` 的區段，應依快照存在與逐列身分條件計數。若要衡量區段層級的連結條件，應改用反映該口徑的欄名。 [區段統計](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:416) · [快照狀態優先序](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:427)

3. **帶日期轉板的測試無法證明實際採用了 `effective_date`。** §3.2 的日期選擇、含等號下界和無日期轉入例外，在快照衝突迴圈中均已實作。但 `1122` 的轉入區段 `first_seen=2026-11-11`，既落在快照窗口內，也早於轉出區段的 `last_seen=2026-11-13`。即使忽略 `effective_date`，代理日仍會命中，而 `transfer_overlap` 也足以讓快照顯示 `link_broken`。應把代理日放在快照日之後，將 `effective_date` 設為轉出區段的 `first_seen`，再直接核對衝突事件或快照狀態。另補帶日期轉入恰在起點的案例，驗證例外只適用於無日期轉入。 [日期判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:353) · [身分與快照衝突](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:383) · [現有測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:244)

### 上一輪其餘項目

| 項目 | 本輪判定 |
|---|---|
| T3 `not_computable` 漏報 | 已修正。所有分支共用計數、兩側下市占比、四個其他組別占比及兩側供應商參考占比。零分母輸出 `null` 並加標記。 |
| 每日代號數與年度平均 | 已補齊無觀測列的日曆日，新增的端到端測試核對日期集合及年平均。原通用測試仍從觀測列推導日期，宜一併改用獨立日曆。 |
| 證據路徑 | `inclusion_path()` 符合各變體判定式，快照狀態另作描述。測試已獨立核對類型路徑，尚可用有實際納入列的案例核對 `halt_path`。 |
| T2 空集合 | 已補三種日數，混合案例維持雙空計一致的規則。實際空日占比仍待建置結果文件報告。 |
| 供應商參考措辭 | 已對齊。參考占比不進入 T3 判定，同批事件仍依 §3.2 用於快照連結。 |
| 停牌 JSON、git、預設日曆、外鍵反例 | 非物件 JSON、`git status` 非零及預設快取路徑均有對應測試。F6 三種交叉參照與所列事件外鍵反例也已覆蓋。 |
| `link_conflict` 窗口外反例 | 已補，測試同時驗證窗口內命中及窗口外不阻斷。納入範圍與統計口徑仍需按上述兩點修正。 |

**第 11 版可作為本次建置依據。** §3.2 已明定終止事件範圍及轉板日期優先序。§9 第 3、4 點、§12 和 §14 第 42–45 項的口徑一致。依規則記載的鎖定輸入，兩側分母有效時，T3 應為 `not_computable`，原因是 `no_official_delisted_in_candidates`，因此不得進行開發試驗。另有一處文件與實作差異，§2 指定呼叫 `cal_util.trading_days()`，程式實際直接讀取 `cal_util.CACHE`，以同一份位元組完成核驗及解析。離線行為符合目的，文件應與採用的讀法一致。 [規則 §2](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:13) · [日曆讀取](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:157) · [規則 §9](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:126)

**現有測試仍不足以驗收。** 至少要補能區分生效日與代理日的轉板案例、已知市場的 `link_conflict` 排除案例，以及無快照時的影響計數。T3 無官方終止的端到端案例已驗證原因碼及占比欄位，但其構造資料的 T1 也不會通過，單看 `dev_trial_allowed=false` 無法證明 T3 本身能阻止試驗。可用 T1、T2 均通過的構造案例隔離這條驗收條件。 [T3 測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:461) · [試驗閘門](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:739)

本輪只讀本機檔案，未連網、未修改檔案、未執行會寫檔的測試或建置。130 項全過採用你提供的結果。

F26-P2 程式判定：需修正後再審