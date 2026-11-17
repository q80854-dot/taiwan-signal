# A2：歷史證券母檔 設計草稿 第 2 版（2026-11-17，待 Codex 再審）

> 第 1 版 Codex 判定「需修正後再審」（`codex/codex_20261117_a2_v1_answer.md`）；中間依使用者指示先完成 A1 遺留修正（Codex 第 8 輪判定可進入 A2）。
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

- **segment_id**：market＋code＋區段序號（例 `tpex:6488:1`）。轉板、代號重用、長期缺席後再出現都開新區段；**不得只靠代號或名稱串接成同一證券**。
- **first_seen／last_seen**：觀測邊界（OBSERVED），**不是**上市或下市生效日。
  - first_seen＝2008-01-02 → 標 `left_censored`（研究期初已存在，真正上市日未知）。
  - last_seen＝該市場最後一個觀測日 → 標 `right_censored`（研究期末仍存在）。
- **區段切分**：連續缺席超過 N 個交易日（N 待定，提案 20）就開新區段；缺席日數與日期全部列出。區段內的缺席日**不補成掛牌**，區段外的日子**不判為未掛牌**，兩者都是 `no_observation`。
- **事件連結**：每個區段可連到第三層的事件（終止、轉板候選等），並帶證據等級。

### 3.3 第三層：事件 `event`

| 類型 | 欄位 | 區間開閉 | 規則 |
|---|---|---|---|
| 終止上市／上櫃 | effective_date、announce_ref（如有）、source、evidence_level | effective_date 當日**不交易**（區間 `[first_seen, effective_date)`） | S4＝OFFICIAL；S5＝VENDOR，只能列候選。最後交易日與生效日**分開記錄**，差距列入驗證報告 |
| 暫停交易 | halt_start（日期＋時間）、resume（日期＋時間或 NULL）、source、evidence_level | `[halt_start, resume)` | resume 為空＝**未復牌，開放區間**，直到資料截止都視為停牌事件持續、交易可行性 `unknown`。盤中停牌與當日有成交**可以同時成立** |
| 轉板 | from_segment、to_segment、evidence_level | — | 只由觀測推導時一律 `CANDIDATE`；需官方轉板公告才升為 OFFICIAL（目前本地無此來源） |
| 代號重用 | code、segment 列表 | — | 只列出，不合併身分 |

### 3.4 停牌涵蓋矩陣 `halt_coverage`（year × market × source）

| 值 | 意義 |
|---|---|
| `available` | 有官方檔，列數與交叉核對無明顯矛盾 |
| `partial_or_unverified` | 有官方檔，但完整性未證（例：證交所 2011 年自 10/03 起、2023 年 7 列） |
| `none` | 無官方檔或抓取失敗（證交所 2008–2010） |
| `zero_rows_unverified` | 官方檔回 0 列，無法分辨是真的沒有或端點不提供（櫃買 2008–2010） |

**規則**：
- 已取得的官方停牌事件一律保留為正向證據，不受涵蓋等級影響。
- 涵蓋不是 `available` 的年度：沒有停牌紀錄**不得**判為未停牌，查詢結果是 `halt_status=unknown`。
- 第一層行情觀測**不會**因為停牌涵蓋未知而改成未知。
- **不宣稱 2011-10-03 起完整涵蓋**；所有年度一開始都標 `partial_or_unverified`，驗證後才可升級。

## 4. 查詢介面 `daily_view`（由三層組合，不是互斥狀態）

每個 date × segment 回傳三個獨立欄位：

| 欄位 | 值 |
|---|---|
| listing_evidence | `in_table`／`no_observation`／`after_official_termination`（有 OFFICIAL 終止事件且日期 ≥ effective_date）／`unparsed_day` |
| trade_evidence | `volume_positive`／`volume_zero`／`volume_missing`／`n/a`（未收錄） |
| halt_status | `halted_official`（官方事件涵蓋）／`unknown`（涵蓋不是 available 且無事件）／`no_official_record_in_available_coverage` |

**交易帳本使用限制**：
- `volume_positive` **最多**證明當日該證券有成交，**不證明**特定時間、價格或策略訂單可以成交。
- 只有 listing_evidence＝`in_table`、trade_evidence＝`volume_positive`，且 halt_status 不是 `halted_official` 的日子，才可以列為「可能有成交」。成交價格與數量另由交易帳本規則審查（本文件不決定）。
- 其餘組合一律**不得**假設可成交。

## 5. 證券類別與普通股母體

- S3 現行名冊的 CFI 代碼與類別**只**套用到 2026-11-14 仍在名冊、且屬同一 segment 的代號，並標「現行快照」。**不得回填**到已下市證券或較早的區段。
- 已下市或無法連結的區段：`security_type=unknown`。
- **普通股研究母體**：只收錄「security_type 經證實為普通股」的區段。`unknown` 一律**明確排除**，並寫入排除清單。
  代號樣式（例如 4 碼數字）只能當描述欄，不能當資格。
- 這會讓已下市普通股大量排除，產生倖存者偏差。此風險在報告中必須量化（排除區段數、交易日數、市值，若可得）；要補救，必須另外取得官方歷史類別來源，需另行核准。

## 6. 衝突處理

| 衝突 | 處理 |
|---|---|
| 同日同代號同時出現在兩市場 | 兩筆都保留，標 `cross_market_conflict`，該日兩個 segment 的 listing_evidence 都附註；人工核對前不判轉板 |
| S4 終止日之後仍出現在 S2 | 保留觀測，標衝突；終止事件與觀測都不刪 |
| S5 與 S4 或觀測邊界不一致 | S5 只列差異，不改任何狀態 |
| 同一代號名稱改變 | 記錄 name_on_date 變化；不自動開新 segment，除非伴隨缺席或跨市場 |

## 7. 排除清單 `exclusions`（可輸出）

| 欄位 | 說明 |
|---|---|
| scope | segment_id／market／code／整個市場 |
| period_start、period_end | 排除期間 |
| reason_code | `EMERGING_NO_HISTORY`、`TYPE_UNKNOWN_NOT_COMMON_VERIFIED`、`TRANSFER_UNCONFIRMED`、`TERMINATION_UNCONFIRMED`、`HALT_COVERAGE_UNKNOWN`、`UNPARSED_DAY`、`CROSS_MARKET_CONFLICT` 等 |
| source、evidence_level、note | — |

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

1. 第 1 輪四項「實作前必須修」是否已處理。
2. 3.2 區段切分的缺席門檻 N 該怎麼定（提案 20 個交易日），或改成不切分、只列缺席。
3. 第 5 節「unknown 類別一律排除」會造成大量已下市普通股被排除：是否接受先以此保守規則實作，並在報告量化偏差。
4. 最後一行請寫「A2 設計判定：可進入實作」或「A2 設計判定：需修正後再審」。
