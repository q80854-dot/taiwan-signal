# A1：逐欄位 PIT（時點）規則草稿 第 2 版（2026-11-17，待 Codex 再審）

> 第 1 版（commit 63c5fbb）經 Codex 審查判定「需修正後再審」，原文見 `codex/codex_20261117_a1_v1_answer.md`。
> 第 2 版依審查意見重寫：**改為證據門檻制**，沒有證據的一律 `PIT 未證實`；延遲只是「研究假設」，不是證據。
> 本文件只定規則，不建系統；未修改任何程式或資料。欄位名稱與覆蓋率取自實際檔案（`D:\TaiwanSignalData\抓資料`，2026-11-17 掃描）。
> 未放行模型訓練或回測。

## 1. 每個欄位要記的五種時間

| 代號 | 名稱 | 說明 | 本庫現況 |
|---|---|---|---|
| T_ref | 歸屬時間 | 資料描述的交易日、期間或事件時間（多半是 `date`） | 有 |
| T_pub | 官方公開時間 | 交易所、櫃買、集保、公司公告首次公開的時刻 | **幾乎全部未知**；只有 Dividend 有 AnnouncementDate＋Time（可能是更正後那次） |
| T_vend | 供應商可得時間 | FinMind 入庫時間 | 只有 MonthRevenue.create_time（4.6% 列、2026 年起） |
| T_fetch | 本地擷取時間 | manifest 的 fetched_utc | 有（2026-11-13～17）；202 檔沒有 |
| V | 版本 | 同一 T_ref 的第幾個公開版本 | **全部未知**：每個請求只保存一次快照 |

規則：不得用 T_ref 或 T_fetch 代替 T_pub。未知就寫未知。

## 2. 決策時間規格

- 時區一律 Asia/Taipei（UTC+8）。
- **決策時點 T_dec**：下一個適用市場交易日的 08:30（開盤前）。「下一個交易日」用**事後實際交易日曆**（`TaiwanStockTradingDate`），這本身是假設：颱風等臨時休市當時無法預知，但只影響執行日，不影響資料可得性。
- **只有日期、沒有時刻的時間戳**：視為該日 23:59:59 才可得，所以最早只能用於下一個交易日的 T_dec。
- **同一時刻發布**：同時刻視為不可用（嚴格小於）。
- **夜盤（期貨、選擇權 trading_session）**：歸屬於下一個交易日；夜盤資料最早用於其歸屬交易日收盤後的下一個 T_dec。
- **跨市場（美股、國際原物料、匯率、債券）**：以來源市場的收盤時刻換算成台北時間後，再套用上述規則；來源收盤時刻與假日規則尚未整理 → 目前全部 `PIT 未證實`，並列入排除清單（第 6 節）。

## 3. 狀態與證據門檻

| 狀態 | 要達成的證據 | 本版有無欄位達成 |
|---|---|---|
| **已證實** | (a) 官方或供應商文件載明的 T_pub（或 T_vend）規則，附出處與適用期間；**且** (b) 版本證據：該欄位不會被事後修正，或有當時版本 | **無** |
| **PIT 未證實－假設可得** | 欄位語義明確（T_ref 清楚），可指定一個保守的「假設可得時間」A；修正風險已評估 | 見第 4 節 |
| **PIT 未證實－不可用** | 語義不明，或無法指定合理的 A | 見第 4 節 |
| **X 禁用** | 本身含未來資訊 | 見第 4 節 |
| **排除** | 不在研究範圍，PIT 未審 | 見第 6 節 |

**修正風險**（版本未知時的隔離依據）：低＝交易統計，官方一般不再改；中＝公司行動、事件起訖可能延長或更正；高＝財報、月營收、股數、衍生比率。修正風險高的欄位，即使有假設可得時間，也不得當作當時已知。

**將來取得多版本時**：選 T_pub（或 T_vend）≤ T_dec 的最新版本；沒有則為 NULL。本次不實作。

## 4. 逐欄位規則表

縮寫：A＝假設可得時間（研究假設，不是證據）；「下一 T_dec」＝T_ref 所在交易日之後的下一個 T_dec。

### 4.1 價格與交易

| 資料集 | 欄位 | T_ref | 狀態 | A | 修正風險 | 備註 |
|---|---|---|---|---|---|---|
| TaiwanStockPrice | open、max、min、close、spread、Trading_Volume、Trading_money、Trading_turnover | 交易日 | 未證實－假設可得 | 下一 T_dec | 低 | A3／A4 異常列另行隔離；興櫃 `open`＝前日均價（FinMind 說明），語義不同 |
| tpex_daily（櫃買官方 otc 原始回應） | 收盤、開高低、成交股數、金額、筆數（依官方表頭） | 交易日 | 未證實－假設可得 | 下一 T_dec | 低 | 原樣保存＋SHA 只證明保存完整，不證明當時公開時間 |
| twse_pc/pit_raw（證交所 mi 原始回應） | 同上 | 交易日 | 未證實－假設可得 | 下一 T_dec | 低 | 同上 |
| TaiwanStockPriceAdj | 全部價格欄位 | 交易日 | **X 禁用** | — | — | 全歷史回溯調整（A7） |
| TaiwanStockPriceLimit | reference_price、limit_up、limit_down | 交易日 | 未證實－不可用（作訊號）；作交易可行性判定時另審 | — | 中 | 「開盤前已知」是待證假設 |
| TaiwanStockAfterHoursFixedPriceTrading | price、volume、trading_turnover、trading_money、unfilled_buy_volume、unfilled_sell_volume | 交易日（盤後定價時段） | 未證實－假設可得 | 下一 T_dec | 低 | 時段與發布時程未核對 |
| tpex_extra fix／odd | 依官方表頭 | 交易日 | 未證實－假設可得 | 下一 T_dec | 低 | 同上 |
| TaiwanStockBlockTrade、tpex_extra block | trade_type、price、volume、trading_money | 交易日 | 未證實－假設可得 | 下一 T_dec | 低 | 整列重複 40,320 列是品質問題，另案處理 |
| TaiwanStockStatisticsOfOrderBookAndTrade | Total*、Time | 交易日＋盤中時刻 | **未證實－不可用（盤中用途）**；日終彙總可用最後一列，A＝下一 T_dec | 下一 T_dec | 低 | 統計時刻≠可取得時刻 |
| TaiwanFuturesKBar、TaiwanVariousIndicators5Seconds | open、high、low、close、volume、TAIEX | 分鐘／5 秒 | 未證實－不可用（盤中用途）；日終用途同上 | 下一 T_dec | 低 | K 棒起訖、完成時間、夜盤對應未定義 |

### 4.2 籌碼

| 資料集 | 欄位 | 狀態 | A | 修正風險 | 備註 |
|---|---|---|---|---|---|
| TaiwanStockInstitutionalInvestorsBuySell、tpex insti | buy、sell、name | 未證實－假設可得 | 下一 T_dec | 低 | 法人類別名稱歷年變動待查；上市 2008–2012 缺口為 NULL |
| TaiwanStockMarginPurchaseShortSale、tpex margin | MarginPurchase*、ShortSale*、OffsetLoanAndShort、Note | 未證實－假設可得 | 下一 T_dec | 低 | Note 語義待查 |
| TaiwanDailyShortSaleBalances、tpex sbl | MarginShortSales*、SBLShortSales* | 未證實－假設可得 | 下一 T_dec | 低 | A8 恆等式未結案；不用於放空成本前可排除 |
| TaiwanStockLoanCollateralBalance、TaiwanStockMarginMaintenance | 各餘額、margin_ratio、margin_maintenance | 未證實－假設可得（餘額）；**未證實－不可用（margin_maintenance 等衍生比率）** | 下一 T_dec | 低／高 | 衍生比率算法與版本未知 |
| TaiwanStockSecuritiesLending | transaction_type、volume、fee_rate、close | 未證實－假設可得 | 下一 T_dec | 低 | — |
| 同上 | original_return_date、original_lending_period | 未證實－不可用 | — | 中 | 未來日期；需證明成交當時已知且未被改寫 |
| TaiwanStockDayTrading | BuyAfterSale、Volume、BuyAmount、SellAmount | 未證實－假設可得 | 下一 T_dec | 低 | — |
| TaiwanStockDayTradingBorrowingFeeRate | InvestorBorrowedShares、InvestorBorrowingFeeRate | 未證實－假設可得 | 下一 T_dec | 低 | 476 檔資格待查 |
| TaiwanStockBrokerDailyConcentration、TaiwanStockGovernmentBankBuySell | top_*、buy*、sell*、bank_name | **未證實－不可用** | — | 中 | 供應商衍生；產出方法與時間未知。分點資料不得上網站 |
| TaiwanStockHoldingSharesPer | HoldingSharesLevel、people、percent、unit | **未證實－不可用** | — | 中 | 集保公告時程未核對；第 1 版的「下一交易日」是任意延遲 |
| TaiwanStockShareholding | ForeignInvestment*、NumberOfSharesIssued | 未證實－假設可得（外資持股欄）；**未證實－不可用（NumberOfSharesIssued）** | 下一 T_dec | 低／高 | RecentlyDeclareDate 有 `'0'`，不使用，也不代表有其他可得時間 |

### 4.3 事件與公司行動

| 資料集 | 欄位 | 狀態 | 備註 |
|---|---|---|---|
| MarginShortSaleSuspension、DayTradingSuspension、DispositionSecuritiesPeriod、Suspended | date（起）、end_date／period_end／resumption_date、reason、condition、measure | **未證實－不可用（訊號）**；「事後交易可行性」用途：只用起日判定當日不可交易，結束日不得預先使用 | 無公告時間；結束日可能是延長或解除後的最終值 |
| TaiwanStockDividend | AnnouncementDate＋AnnouncementTime | 未證實－假設可得：A＝公告時刻之後的下一 T_dec | 只約束該次公告版本 |
| 同上 | 金額、除權息交易日、發放日等其餘欄位 | **未證實－不可用** | 無法證明與公告時間屬同一版本（18 列公告晚於除權息日） |
| TaiwanStockDividendResult、CapitalReductionReferencePrice、ParValueChange、SplitPrice | 參考價、前後價格、漲跌停 | **未證實－不可用（訊號）**；作報酬計算的公司行動調整：限事件發生後使用 | 預告值與事後結果未分；減資參考價、除權息結果各 101 檔無擷取紀錄 |
| TaiwanStockDelisting、tpex delist | date（下市生效日） | **未證實－不可用（訊號）**；可用於事後生命週期整理（A2） | 生效日≠公告可得日 |

### 4.4 基本面

| 資料集 | 欄位 | 狀態 | 備註 |
|---|---|---|---|
| TaiwanStockMonthRevenue | revenue（T_ref＝revenue_year／revenue_month） | **未證實－不可用**（修正風險高） | create_time 只有 2026 年起且為入庫日；法定期限只是代理，不能解除版本不確定性 |
| TaiwanStockFinancialStatements、BalanceSheet、CashFlowsStatement | type／value（T_ref＝季末） | **未證實－不可用**（修正風險高） | 2011-12-31 等 IFRS 轉換期不得回填 |
| TaiwanStockPER | PER、PBR、dividend_yield | **未證實－不可用** | 歷史每日發布版本、口徑、修正方式未證實；三欄分別待審 |
| TaiwanStockMarketValue | market_value | **未證實－不可用** | 股數來源與更新時點未知；與官方當日發布市值未區分 |

### 4.5 名冊與日曆

| 資料集 | 欄位 | 狀態 | 備註 |
|---|---|---|---|
| TaiwanStockInfo、TaiwanStockIndustryChain | industry_category、type、industry | **X 禁用（作歷史分類）** | 只有 2026-11-16／2026-09-17 單一快照 |
| TaiwanStockTradingDate | date | 事後實際日曆，只用於「下一交易日」計算（第 2 節）；不作預知日曆 | — |

## 5. 研究可用性規則（取代第 1 版第 3 節）

1. **沒有任何欄位是「已證實」**。研究報告不得宣稱嚴格 PIT。
2. 「未證實－假設可得」的欄位，**是否可以在研究設計中以假設可得時間 A 使用**，請 Codex 判定（第 7 節問題 1）。若允許，研究報告必須逐欄列出所依賴的假設。
3. 「未證實－不可用」與「X 禁用」：不得用於訊號、特徵或報酬計算。
4. 所有資料版本未知：不只是揭露，修正風險「高」的欄位一律歸為不可用；「中」的只限第 4 節註明的事後用途。
5. 缺值、無效列一律 NULL，不補零、不向前填。

## 6. 排除清單（不在研究範圍，PIT 未審）

TaiwanExchangeRate、GovernmentBondsYield、CrudeOilPrices、GoldPrice、USStockPrice、InterestRate、CnnFearGreedIndex、TaiwanBusinessIndicator、
可轉債全部資料集（ConvertibleBond*）、TaiwanFuturesSpreadTrading、TaiwanOptionFinalSettlementPrice、期貨與選擇權大額交易人、TaiwanSecuritiesTraderInfo、
TaiwanStockActiveETFHolding／Change、TaiwanStockIndustryChainMoneyFlow、TaiwanStockTotalReturnIndex、
TaiwanStockTotalInstitutionalInvestors、TaiwanStockTotalMarginPurchaseShortSale、TaiwanTotalExchangeMarginMaintenance、
期貨／選擇權日資料與法人（含夜盤）、TaiwanOptionVix。
任何一項要納入研究，須先依第 3 節補齊欄位規則再審。

## 7. 請 Codex 再審

1. **關鍵結構問題**：依第 3 節門檻，目前沒有任何欄位能「已證實」（因為只有今日快照、多數資料沒有官方公開時刻）。
   若規則不允許「未證實－假設可得」欄位在研究中以假設可得時間 A 使用，研究將沒有任何可用資料。
   是否允許第 5 節第 2 點（逐欄列出假設、不宣稱嚴格 PIT），或是否要求先為交易統計類欄位補官方發布時程出處，才能進入研究設計？
2. 第 2 節決策時間規格是否足夠。
3. 第 4 節逐欄位分級是否還有過度樂觀之處。
4. 最後一行請寫「A1 判定：可結案」或「A1 判定：需修正後再審」。
