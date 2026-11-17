# A2：歷史證券母檔 設計 第 6 版（2026-11-17，**Codex 第 6 輪判定：可進入實作**）

> 第 1～3 版 Codex 判定需修正（`codex/codex_20261117_a2_v1_answer.md`、`_a2_v2_answer.md`、`_a2_v3_answer.md`）。第 6 版處理第 5 輪兩項：日期解析失敗事件退出逐日關係、只走 EVENT_LINK_UNRESOLVED、範圍內日子不得輸出「無官方紀錄」；HALT_END_UNKNOWN 限起點可解析。第 5 版處理第 4 輪四項：逐事件逐日關係表涵蓋所有分支（缺時間、開盤前復牌、收盤後開始、同日起復）、狀態列舉統一為五種、設限旗標改為可計算條件並修正終止排除觸發、未指派事件三類觸發與範圍明訂。第 4 版處理第 3 輪四項：事件連結改為確定步驟、停牌事實與保守限制分開並定義日狀態優先順序、`available` 須全年全市場、排除期間全部可確定產生（含轉板無中間交易日、日期無法解析）。第 3 版處理第 2 輪五項必修：觀測區段與證券身分分離、類別按日期判定、停牌時間與空值契約、衝突與排除規則（含觸發、起訖、解除）、涵蓋矩陣初始化。中間依使用者指示先完成 A1 遺留修正（Codex 第 8 輪判定可進入 A2）。
> 第 2 版依第 1 輪四項「實作前必須修」重寫：
> - 行情表收錄改為「正向證據」，不是完整名冊。
> - 狀態拆成三層，不再用單一互斥狀態。
> - 停牌涵蓋改為逐年逐市場標示，不宣稱完整。
> - 補齊生命週期契約、證據等級、區段識別與排除清單。
>
> 本文件只是設計；未修改任何程式或資料。數字來自本地檔案（`D:\TaiwanSignalData\抓資料`，2026-11-17 掃描）。
> A1 規則照常適用：母檔只用於事後整理證券身分與交易狀態，不構成訊號、建立訓練資料、模型訓練或回測的許可。

## 1. 範圍

| 項目 | 決定 |
|---|---|
| 市場 | 證交所上市、櫃買中心上櫃 |
| 觀測期間 | 證交所 2008-01-02～2026-11-13（4,632 個交易日）；櫃買 2008-01-02～2026-11-16（4,633 個交易日） |
| **排除** | **興櫃**：只有 2026-11-14 現行名冊，沒有歷史；權證、牛熊證（證交所日行情表本身不含）。排除項目都輸出到排除清單（第 7 節） |

## 2. 來源與證據等級

### 2.1 證據等級（每筆事實都要帶一個）

| 等級 | 代碼 | 意義 |
|---|---|---|
| 官方確認 | `OFFICIAL` | 來自交易所或櫃買中心的原始回應（有 manifest、SHA-256） |
| 供應商記載 | `VENDOR` | 來自 FinMind；可用於交叉核對與列出候選，**不得單獨確認**上市、下市、轉板或停牌事件 |
| 觀測推導 | `OBSERVED` | 由官方日行情表的收錄或未收錄推導（例如首次、最後一次收錄）；只是觀測邊界，不是生效日 |
| 待查候選 | `CANDIDATE` | 推導出、但沒有官方佐證的事件（例如轉板候選） |

### 2.2 來源

| 代號 | 來源 | 等級 | 涵蓋 | 已知問題 |
|---|---|---|---|---|
| S1 | 證交所 MI_INDEX 日行情（`twse_pc/pit_raw/mi_*.json`），表「每日收盤行情(全部(不含權證、牛熊證、可展延牛熊證))」 | OFFICIAL | 4,632 日（2008-01-02 有 717 列；2026-11-13 有 1,389 列） | 表位置與數量逐年不同，須依表名選表 |
| S2 | 櫃買每日收盤行情（`tpex_daily/raw/otc_*`），表「上櫃股票每日收盤行情(不含定價)」 | OFFICIAL | 4,633 日 | 同上 |
| S3 | ISIN 現行名冊（`twse_pc/isin_raw/*.html`） | OFFICIAL（**僅 2026-11-14 時點**） | 現行證券 | 不得回填歷史 |
| S4 | 櫃買終止上櫃清單（`tpex_chips/raw/delist_*`，2000–2026） | OFFICIAL | 479 列、470 代號 | 只有上櫃 |
| S5 | FinMind TaiwanStockDelisting | VENDOR | 726 列 | 無市場別 |
| S6 | 證交所暫停交易（`twse_pc/twse_raw/halt_*`，TWTAWU） | OFFICIAL | 2011 年檔查詢範圍自 100/10/03 起 | 2008–2010 抓取失敗；2023 年 7 列（FinMind 254 列），未比對前不判定 |
| S7 | 櫃買暫停交易（`tpex/raw/halt_*`） | OFFICIAL | 2008–2026 | 2008–2010 各 0 列；2020 起多一欄「有價證券類別」 |
| S8 | FinMind TaiwanStockSuspended | VENDOR | 2011–2026 | 無市場別 |

## 3. 三層資料模型（不互斥，各自保存）

### 3.1 第一層：行情表收錄 `quote_observation`（date × market × code）

| 欄位 | 說明 |
|---|---|
| date、market、code、name_on_date | — |
| in_table | 該代號出現在當日官方行情表＝**正向證據**（OFFICIAL）。未出現**不代表**未掛牌 |
| volume_state | `positive`（成交股數 > 0）／`zero`（＝0）／`missing`（欄位空、`--`、解析失敗）三態，不合併 |
| close_state | 同上三態（有數值／0／缺） |
| source_file、source_sha256、table_title | 可追溯 |
| day_parse_status | 當日檔案是否找到正確表、解析是否成功；失敗的日子整日標 `unparsed`，不得推論任何代號狀態 |

**規則**：in_table 為真只代表「當日官方行情表收錄」。是否涵蓋停牌、零成交、全額交割、變更交易方法等證券，屬於實作後的驗證項目（第 8 節），**不先假定完整**。

### 3.2 第二層：掛牌區段 `listing_segment`

**觀測區段 ≠ 證券身分**（第 3 版）：

- **observation_segment_id**：market＋code＋序號（例 `tpex:6488:obs1`），只是「同一市場、同一代號、連續被觀測」的整理單位。
  **不代表**上市、下市、轉板、代號重用或新證券；序號不是永久證券身分，不得跨建置版本引用。
- **切分規則**：**不依缺席長度切分**。同一市場、同一代號只要出現過，就是一個觀測區段，第一次到最後一次收錄為止；所有缺席日都完整列出。
  - 缺檔與解析失敗日（`unparsed_day`）**不計**為已確認缺席。
  - 連續缺席 ≥ 20 個交易日只觸發 `long_absence_alert`（待查告警），**不切分**。門檻寫入建置 manifest。
- **身分待查**：長期缺席、跨市場先後出現、名稱改變，都只產生 `identity_candidate` 紀錄（等級 CANDIDATE），不改區段、不合併。
- **first_seen／last_seen**：觀測邊界（OBSERVED），**不是**上市或下市生效日。
  - `left_censored`＝first_seen 等於該市場第一個觀測交易日（2008-01-02）；`right_censored`＝last_seen 等於該市場最後一個觀測交易日（證交所 2026-11-13、櫃買 2026-11-16）。兩者都是可計算的布林欄，不是每個區段都成立。
- **區段內與區段外**：缺席日不補成掛牌，區段外的日子也不判為未掛牌，兩者都是 `no_observation`。
- **事件連結規則**（第 4 版）：因為不切分，**每個「市場＋代號」最多只有一個觀測區段**，所以連結步驟是確定的：
  1. 事件有市場別（OFFICIAL 的 S4、S6、S7）：找該市場該代號的區段。
     - 沒有區段 → `segment=未指派`，標 `no_segment`。
     - 有區段，依事件日 d 標位置：`d < first_seen` 標 `before_first_seen`；`first_seen ≤ d ≤ last_seen` 標 `in_segment`；`d > last_seen` 標 `after_last_seen`。三者都連結，沒有截止日，因為該市場該代號只有這一個區段。
  2. 事件沒有市場別（VENDOR 的 S5、S8）：
     - 該代號只在一個市場有區段 → 依步驟 1 連結，並標 `market_inferred`。
     - 兩個市場都有區段或都沒有 → `segment=未指派`，標 `link_conflict`，寫入排除清單（`EVENT_LINK_UNRESOLVED`）。
  3. **連結只表示「這筆事件記載的代號，在這個市場有這段觀測」，不代表已確認是同一證券身分**；身分仍依 `identity_candidate` 另審。
  4. 不得只按代號把事件套用到該代號所有區段或兩個市場。

### 3.3 第三層：事件 `event`

| 類型 | 欄位 | 區間開閉 | 規則 |
|---|---|---|---|
| 終止上市／上櫃 | effective_date、announce_ref（如有）、source、evidence_level | effective_date 當日**不交易**（區間 `[first_seen, effective_date)`） | S4＝OFFICIAL；S5＝VENDOR，只能列候選。最後交易日與生效日**分開記錄**，差距列入驗證報告 |
| 暫停交易 | halt_start_date、halt_start_time、resume_date、resume_time、resume_recorded（布林）、source、evidence_level | `[halt_start, resume)` | 見下方「停牌時間與空值契約」 |
| 轉板 | from_segment、to_segment、evidence_level | — | 只由觀測推導時一律 `CANDIDATE`；需官方轉板公告才升為 OFFICIAL（目前本地無此來源） |
| 代號重用 | code、segment 列表 | — | 只列出，不合併身分 |

**停牌時間與空值契約**（第 3 版）：

| 情況 | 處理 |
|---|---|
**第 4 版：官方時間事實與保守限制分開保存**

- **事實欄（只放來源原文解析結果，不補值）**：halt_start_date、halt_start_time（可為 NULL）、resume_date（可為 NULL）、resume_time（可為 NULL）、resume_recorded。
- **限制欄（保守推定，另存，標 `derived`）**：restrict_from、restrict_to。
  - 缺開始時間 → restrict_from＝halt_start_date 00:00。
  - 缺復牌時間 → restrict_to＝resume_date 23:59:59。
  - 沒有復牌 → restrict_to＝觀測期末。
  - 限制欄**只用來排除**，不能用來輸出「已確認」的分類。
- **交易時段參數**：09:00–13:30 是**暫定參數**，標 `session_unverified`（適用市場、年代未核對官方規定）。在核對完成前：
  - **不輸出** `halted_full_day_confirmed`。
  - 盤中與整日無法區分時，一律輸出 `halt_event_on_date`（範圍未定）。

**第 5 版：每筆官方事件對每個日子 D 的關係（逐日判定，所有分支都有輸出）**

令 S＝halt_start_date、R＝resume_date（resume_recorded=false 時不存在）。

**日期解析失敗的事件（第 6 版，先於下表判定）**：只要 halt_start_date 解析失敗，或 `resume_recorded=true` 但 resume_date 解析失敗，事件就標 `date_unparsable`：
- 保留原始事實欄原文，不補值；**退出**下表 a～f 的逐日關係計算。
- 只觸發第 7 節 `EVENT_LINK_UNRESOLVED`（**不**觸發 `HALT_END_UNKNOWN`），排除範圍依該列規則。
- 落在該排除範圍內的日子：`conflict_flags` 加 `unparsable_halt_event`；日狀態照五種規則計算，但**不得**輸出 `no_official_record_in_verified_scope`，若計算結果是它，一律改為 `coverage_unknown`。這樣不新增狀態，也不會被當成「無官方紀錄」。
o_official_record_in_verified_scope，若計算結果是它，一律改為 coverage_unknown。這樣不新增狀態，也不會被當成「無官方紀錄」。

| 情況 | 條件 | 事件對 D 的關係 |
|---|---|---|
| a | D < S，或（有 R 且 D > R） | `none`（此事件不影響 D） |
| b | resume_recorded=false 且 D ≥ S | `end_unknown` |
| c | S < D < R | `on_date` |
| d | D＝S＝R（同日停復牌） | `on_date` |
| e | D＝S < R | 有開始時刻，且開始時刻 ≥ 暫定收盤 13:30 → `on_date_session_dependent`；其他（含缺開始時刻）→ `on_date` |
| f | S < D＝R | 有復牌時刻，且復牌時刻 ≤ 暫定開盤 09:00 → `on_date_session_dependent`；其他（含缺復牌時刻）→ `on_date` |

`on_date_session_dependent` 的意思是「依暫定交易時段，此事件可能不影響 D，但時段未核對」。**時段核對前，它和 `on_date` 一樣處理**（保守），不會因為無法判定交集而落入「無官方紀錄」。時段核對後，才可改判為 `none`。

**日狀態（每日每區段只取一個；已知事件永不被未知覆蓋）**：

| 優先 | 狀態 | 條件 |
|---|---|---|
| 1 | `halted_full_day_confirmed` | 交易時段已核對，且某事件的事實起訖時刻完全覆蓋當日交易時段（**時段未核對前不產生**） |
| 2 | `halt_event_on_date` | 任一事件關係為 `on_date` 或 `on_date_session_dependent` |
| 3 | `halt_end_unknown` | 任一事件關係為 `end_unknown`（且無優先 1、2） |
| 4 | `coverage_unknown` | 沒有任何事件關係不是 `none`，且該年該市場涵蓋不是 `available` |
| 5 | `no_official_record_in_verified_scope` | 沒有任何事件關係不是 `none`，且涵蓋為 `available` |

狀態只有這 5 種，所有命中事件的 id 都列在 `halt_event_ids`。限制欄（restrict_from／to）只用於第 7 節排除，不參與日狀態。
日期無法解析的事件：保留原文，`segment=未指派`，標 `unparsable_halt`，依第 7 節排除。

### 3.4 停牌涵蓋矩陣 `halt_coverage`（year × market × source）

| 值 | 初始化條件（第 3 版） |
|---|---|
| `none` | 該年該市場沒有官方檔，或抓取失敗（證交所 2008–2010） |
| `zero_rows_unverified` | 官方檔存在且回 0 列（櫃買 2008–2010） |
| `partial_or_unverified` | 官方檔存在且有非零列，但完整性未驗證（初始時所有非零年度） |
| `available` | 只有驗證後才可升級，且**必須涵蓋該年度該市場的全部交易日與全部證券**。只驗證部分日期或部分證券時，**不得升級**，維持 `partial_or_unverified`。升級時記錄核對方法與結果。不能只以「無明顯矛盾」判定 |

**規則**：
- 已取得的官方停牌事件一律保留為正向證據，不受涵蓋等級影響。
- 涵蓋不是 `available` 的年度：沒有停牌紀錄**不得**判為未停牌，查詢結果是 `halt_status=coverage_unknown`。
- 第一層行情觀測**不會**因為停牌涵蓋未知而改成未知。
- **不宣稱 2011-10-03 起完整涵蓋**；初始化依上表條件，`available` 只能經驗證升級。

### 3.5 回接契約（實作後補記，Codex 實作審查第 2 輪後續項）

- `quote_observation` 主鍵＝(date, market, code)，每鍵至多一列（同日同市場表內代號唯一；建置時以 dict 收錄，重複代號以表內最後一列為準，驗證報告應列出重複數）。
- `daily_view` 以同一主鍵回接 `quote_observation`：`in_table=1` 的列必有對應第一層紀錄（名稱、收盤狀態、來源檔、SHA-256、表名）；`in_table=0` 無對應；`in_table` 為空（unparsed_day）不得回接。
- `daily_view.segment_id`＝market＋code＋`obs1`，回接 `observation_segments`；`halt_event_ids` 以分號分隔，回接 `events.event_id`。

## 4. 查詢介面 `daily_view`（由三層組合，不是互斥狀態）

每個 date × segment 回傳三個獨立欄位：

| 欄位 | 值 |
|---|---|
| in_table | 布林（當日官方行情表是否收錄）；當日 `unparsed_day` 時為 NULL |
| termination_evidence | `none`／`official_terminated`（有 OFFICIAL 終止事件且日期 ≥ effective_date）／`vendor_candidate`（只有 VENDOR） |
| trade_evidence | `volume_positive`／`volume_zero`／`volume_missing`／`n/a`（未收錄） |
| halt_status | 依 3.3「日狀態」五種之一：`halted_full_day_confirmed`／`halt_event_on_date`／`halt_end_unknown`／`coverage_unknown`／`no_official_record_in_verified_scope`；另附 `halt_event_ids` |
| conflict_flags | 集合：`in_table_after_official_termination`、`cross_market_same_day`、`link_conflict` 等 |

`in_table` 與 `termination_evidence` **分開保存**。兩者同時成立（終止生效日當天或之後仍被收錄）時，兩項證據都保留，`conflict_flags` 加 `in_table_after_official_termination`，該日依第 7 節排除。

**交易帳本使用限制**：
- `volume_positive` **最多**證明當日該證券有成交，**不證明**特定時間、價格或策略訂單可以成交。
- 只有同時符合以下條件的日子，才可以列為「可能有成交」：in_table＝真、termination_evidence＝`none`、trade_evidence＝`volume_positive`、halt_status＝`no_official_record_in_verified_scope`、conflict_flags 為空、且該日不在排除清單。成交價格與數量另由交易帳本規則審查（本文件不決定）。
- 其餘組合一律**不得**假設可成交。

## 5. 證券類別與普通股母體

類別按**日期**判定（第 3 版）：

- `security_type_evidence` 表：code、market、type（CFI 與名冊類別原文）、evidence_date（S3＝2026-11-14）、source、**valid_from、valid_to**。
  - S3 只能證明「2026-11-14 這一天」的類別：valid_from＝valid_to＝2026-11-14。
  - **不得**把快照類別套用到同一區段的其他日期；沒有其他證據的日期，`security_type=unknown`。
- 每日查詢：`security_type_on_date`＝該日落在某筆證據 [valid_from, valid_to] 內的類別，否則 `unknown`。
- **已驗證普通股子集**：只收錄 `security_type_on_date` 經證實為普通股的 date × code。
  在目前來源下，有類別證據的**只有 2026-11-14 當日**；而 2026-11-14 是星期六，不在證交所或櫃買任何觀測交易日內，所以**目前沒有任何交易日能取得已驗證的普通股資格**，也就是**目前的資料無法建立任何歷史普通股母體**。
  `unknown` 一律排除並寫入排除清單（`TYPE_UNKNOWN_ON_DATE`）。代號樣式只能當描述欄。
- 產出名稱一律是「已驗證普通股子集」，**不得**稱為完整歷史普通股母體。
- 這等於 A2 若要支援歷史研究，必須另外取得**有日期效力的官方類別證據**（例如歷年官方名冊或公告）。抓取需另行核准，列入待抓清單。報告量化排除程度，但不聲稱偏差已消除。

## 6. 衝突處理

| 衝突 | 處理 |
|---|---|
| 同日同代號同時出現在兩市場 | 兩筆都保留，兩區段該日 `conflict_flags` 加 `cross_market_same_day`，該日兩區段都排除（`CROSS_MARKET_CONFLICT`）；人工核對前不判轉板 |
| S4 終止生效日當天或之後仍出現在 S2 | 保留觀測與終止事件，`conflict_flags` 加 `in_table_after_official_termination`，這些日子排除（`TERMINATION_CONFLICT`） |
| S5 與 S4 或觀測邊界不一致 | S5 只列差異，不改任何狀態 |
| 同一代號名稱改變 | 記錄 name_on_date 變化並產生 `identity_candidate`；不切區段 |

## 7. 排除清單 `exclusions`（可輸出）

| 欄位 | 說明 |
|---|---|
| scope | segment_id／market／code／整個市場 |
| period_start、period_end | 排除期間 |
| reason_code | 見下表 |
| source、evidence_level、note | — |

| reason_code | 觸發條件 | 排除起訖（含端點） | 解除條件 |
|---|---|---|---|
| `EMERGING_NO_HISTORY` | 興櫃市場 | 整個觀測期間 | 取得官方歷史興櫃資料並另審 |
| `TYPE_UNKNOWN_ON_DATE` | 該日 `security_type_on_date=unknown` | 每個 unknown 日 | 取得涵蓋該日的官方類別證據 |
| `TRANSFER_UNCONFIRMED` | 有轉板 `CANDIDATE`（同代號在 A 市場 last_seen 後、於 B 市場 first_seen） | A 市場 last_seen 的次一交易日起，至 B 市場 first_seen 的前一交易日。**若兩者之間沒有交易日（B 的 first_seen 就是 A 的 last_seen 的次一交易日，或兩區段重疊），不產生排除區間**，只在兩區段標 `identity_link_unconfirmed` | 官方轉板公告佐證 |
| `TERMINATION_UNCONFIRMED` | `right_censored=false`（觀測期末前停止收錄）**且**沒有連結到 OFFICIAL 終止事件（只有 VENDOR 紀錄或完全沒有紀錄）。不據此確認下市 | last_seen 的次一交易日起至該市場觀測期末（這些日子不得當作「仍掛牌」或「已下市」使用） | 取得 OFFICIAL 終止事件 |
| `TERMINATION_CONFLICT` | `in_table_after_official_termination` | 衝突日 | 人工核對官方來源後另審 |
| `HALT_COVERAGE_UNKNOWN` | 該 year × market 的停牌涵蓋不是 `available`（**以年度市場為單位觸發，與是否有事件無關**） | 該年該市場全部交易日、該市場全部區段（已知事件照樣記錄，只是那些日子同時被排除） | 涵蓋矩陣經全年全市場驗證升為 `available` |
| `HALT_END_UNKNOWN` | 官方停牌事件 `resume_recorded=false`，**且 halt_start_date 可解析**（日期解析失敗的事件只走 `EVENT_LINK_UNRESOLVED`） | halt_start_date 至觀測期末 | 取得復牌紀錄 |
| `UNPARSED_DAY` | 當日行情檔缺或解析失敗 | 該日該市場 | 修復解析或補檔 |
| `CROSS_MARKET_CONFLICT` | 同日同代號兩市場收錄 | 衝突日 | 人工核對 |
| `EVENT_LINK_UNRESOLVED` | 下列任一：(1) `link_conflict`（VENDOR 事件無法判定市場）；(2) `no_segment`（已知市場，但該市場該代號沒有觀測區段）；(3) `unparsable_halt` 或任何日期欄解析失敗 | **範圍市場**：已知市場（OFFICIAL 事件）只排除該市場；市場未知只能是 VENDOR，排除兩個市場。**範圍期間**：開始日可解析 → 從開始日（停牌取 halt_start_date，終止取 effective_date）到復牌日（無或無法解析則觀測期末）；開始日無法解析 → 從該市場觀測期初到復牌日（無或無法解析則觀測期末）。(2) 因為沒有觀測區段，排除列只是紀錄，不影響可用日數 | 人工核對 |

注意：`HALT_COVERAGE_UNKNOWN` 會排除停牌涵蓋未驗證的所有年度。初始時所有年度都未驗證，所以在涵蓋矩陣驗證之前，研究可用日數會是 0。這是刻意的保守設定，驗證報告會列出各年升級的依據。

研究母體＝第 5 節普通股母體，扣掉排除清單的期間。排除的數量與比例，在驗證報告中按年與市場列出。

## 8. 實作後驗證報告（不手改資料）

1. 每日解析成功率、缺檔、`unparsed` 日清單、表名與列數時間序列。
2. 各年代行情表是否收錄停牌、零成交、全額交割、變更交易方法證券：用官方停牌事件日對照收錄與三態成交量。
3. 重複鍵、代號格式、跨市場衝突清單。
4. S4 終止日與 last_seen 的逐筆差距；S5 與觀測邊界的逐筆差異；轉板候選與代號重用清單。
5. 證交所 2023 年 7 列 vs FinMind 254 列：先統一事件單位與證券範圍並去重，再比差集，不以列數直接判漏。
6. 停牌涵蓋矩陣（第 3.4 節）的實際判定結果與依據。
7. 未知、排除的數量與比例（按年、市場）。
8. 與 A1 候選欄位（上櫃開高低收、上櫃融資券、上櫃法人）的一致性與矛盾清單；並接手 F11（6488 兩異常日的市場身分）。

## 9. 產出位置

`<TS_DATA>/derived/security_master/<build_id>/`（parquet 或 jsonl＋manifest，含輸入檔 SHA-256 清單與程式 commit）。
只讀取原始資料，不修改原始資料。衍生資料會隨既有備份流程備份。

## 10. 請 Codex 再審

1. 第 5 輪兩項「實作前必須修」是否已處理。
2. 是否還有無法確定產生的規則或狀態矛盾。
3. 最後一行請寫「A2 設計判定：可進入實作」或「A2 設計判定：需修正後再審」。
