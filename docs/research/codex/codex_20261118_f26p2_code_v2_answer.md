**第 11 版的 T3 判定修正合理，程式第 2 版仍需修正後再審。** 按本輪提供的實檔結果，1,590 個上市區段中，官方終止下市為 0 段。候選側與 D4 側都有有效分母時，T3 應回傳 `not_computable`，原因為 `no_official_delisted_in_candidates`，並使 `dev_trial_allowed=false`。程式已實作這條判定，但會在實際命中的分支漏報兩組占比，觀測格報告也有兩處口徑錯誤。

本次只讀本機並比對規則差異，未連網、未修改檔案、未執行會寫檔的測試或建置。現有權限下 Python 無法啟動，因此 118 項通過與真實資料計數採用你提供的結果。另確認 §8 正文未改，第 11 版首行的變更摘要仍誤列 §8，應一併更正。

### 須修正的發現

1. **T3 在真實資料會走的分支漏報轉出與原因不明占比。** `eval_t3()` 在候選側官方下市列數為 0 時提前回傳，`other_groups_pct` 只在可判定分支輸出。這使兩側分母均有效、兩組占比可算時，§9 要求的四個占比仍缺欄。零分母分支也應保留欄位，按各側分母填值或標記無法計算。整數交叉相乘本身正確，恰好 3pp 會通過。 [規則 §9](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:129) · [T3 實作](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:484)
2. **每日納入代號數漏掉沒有觀測列的交易日。** `flush_day()` 只會寫入 `daily_view` 有 `in_table=1` 列的日期，年平均也沿用這批日期。若某年兩個日曆交易日的納入數為 10 和 0，且第二天沒有任何觀測列，實作會少報一天並算出平均 10，依 §8 的日曆口徑應為 5。測試也從觀測列反推日期，會重現相同偏差。 [規則 §8](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:112) · [每日統計](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:584) · [報告測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:354)
3. **按證據路徑統計會誤標 S0、S2、S4 的納入原因。** 共用的 `type_path` 只要看到 `linked_common` 就記為 `snapshot_common`。因此靠 A2 類型納入的 S2、靠格式與身分納入的 S4，都可能被報成靠快照納入。S0 則直接沿用 A2 判定。快照狀態可以保留為描述欄，納入路徑應依各變體實際使用的證據計算。 [變體判定與證據統計](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:550)

### 規則第 11 版與真實資料門檻

- **T1 樣本量**沒有 0 對 0 會通過的路徑。無有效決策日會是 `not_computable`，有效決策日中零 D4 的日子會拉低平均，每個完整年度也必須有有效決策日才能通過。區段總數不足以判定實際會否通過 T1。 [T1 實作](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:440)
- **T2 快照敏感度**有空集合推高通過率的路徑。F6 讀取成功的日期，即使 S3、S4 同時為空，仍會同時滿足差異率與 Jaccard 條件。這符合現行規則，但只要空集合日占比夠高，門檻便可能缺乏有效比較。年度停牌原檔全數 `ok`、1,373 段 `link_seg_ok=1`，都無法推出逐日兩側非空，因為另有逐列身分、停牌涵蓋、硬阻擋與類型條件。建議先列出兩側皆空、僅一側空、兩側皆非空的有效觀測日數，再判斷真實資料是否有空洞通過問題。 [規則 §9](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:125) · [T2 實作](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:462)
- **供應商參考占比**的列級口徑恰當。它以有連結的區段為準，只計無官方終止的區段，兩側使用 T3 的有效分母，且不改生命週期和 `t_terminated`。規則宜明確寫成「供應商參考占比不參與門檻判定」。同一批供應商終止事件仍可依 §3.2 使快照連結失敗，進而影響 S3 與 T2。若「不參與任何門檻」是指事件本身也不得影響 T2，目前程式便與規則不符。 [§3.2 快照連結](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:43) · [§9 供應商參考](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:129)

### 上一輪意見與驗收

| 項目 | 本輪判定 |
|---|---|
| (a)(b) 輸入完整性與外鍵 | 固定輸入 SHA-256、F6 三類交叉核對、事件 ID、所列外鍵與上市列市場／代號核對均已實作。 |
| (c)(d)(g) S2、停牌與快照分類 | S2 已排除快照阻擋。停牌明列值域，`no_official_record_in_verified_scope` 歸 `unknown` 符合 §4 的回退條件。快照分類與 `link_broken` 優先序已修正。停牌原檔另有一個邊界：合法 JSON 若是陣列或 `null`，會在解析後呼叫 `j.get()` 而中斷，應按年度來源不合格處理。 |
| (e)(h) T3 與報告 | 整數判定、三種決策日狀態、六個方向的差集、留存率零分母標記與格式強度欄已補。其餘缺口見上。 |
| (f) 快照衝突 | 逐列 `identity_link_unconfirmed`、D3_retro 使用 t−1 那列，以及終止日等於 `last_seen` 的邊界均已修正。對固定 A2 資料，用轉入區段 `first_seen` 作無日期轉板的代理日可接受。若輸入事件已有 `effective_date`，現有程式仍一律用代理日，且嚴格下界會同樣排除恰在 `first_seen` 的轉出。應將例外限定於無日期的轉入起點，並明列於 §3.2。 |
| (i)(j) MANIFEST 與日曆 | 正常路徑已記錄 commit、未提交狀態及日曆完整雜湊，日曆也用同一份位元組驗證與解析。`git status` 若回傳非零，目前只留下 `evidence_tier_uncommitted=null`，未記失敗原因。測試注入 `cal_path` 覆蓋了檔案讀取與指紋驗證，預設快取路徑的解析仍未覆蓋。 |

**接受 `link_conflict` 終止的保守處理。** 對市場未定、無區段外鍵的事件，按同代號與日期窗列入快照衝突，適合用來撤回不確定的快照連結。它不會直接改變 D4、生命週期或 `t_terminated`，但可能透過 `snapshot_state` 改變 S3、D3_retro 與 T2，而且 `link_broken` 也會使原本的快照非普通股阻擋失效。413 筆是事件數，169 段是所有事件衝突的區段數，兩者不能用來推算這項政策單獨影響了多少區段。宜把實際命中區段數另列，並補一個在日期窗外不阻斷的反例。 [快照事件判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:314)

**現有測試仍不足以驗收。** 已補的 S2 快照獨立性、只有終止導致不可成交、其他區段停牌不污染，以及 T3 恰好 3pp 都直接覆蓋上一輪問題。再審前至少應補三個端到端斷言：官方下市候選為 0 時同時驗證 T3 原因碼、四個其他組別占比和禁止試驗；用獨立日曆驗證零觀測列日與年平均；逐變體核對類型證據路徑。再補一組 T2 空日與非空日混合案例，以及目前尚缺的 F6 MANIFEST 交叉參照與事件外鍵反例。 [門檻與報告測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:328)

F26-P2 程式判定：需修正後再審