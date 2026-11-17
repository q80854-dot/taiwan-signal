# A1：逐資料集 PIT（時點）規則草稿（2026-11-17，待 Codex 審）

> 依 Codex 判定 A1 結案標準：逐欄位列出**來源時間、可得時間、修正處理、可信度**；無法證實歷史可得時點者標 `PIT 未證實`，
> 研究不得把它當作當時已知。本文件**只定規則，不建系統**；未修改任何程式或資料。
> 欄位名稱與覆蓋率都取自實際檔案（`D:\TaiwanSignalData\抓資料`，2026-11-17 掃描）。法定期限等制度事實**本文件未查證**，
> 凡引用者都標「待核對官方來源」。

## 0. 共通前提（已查證）

1. **所有資料都是單一快照**：FinMind 資料於 2026-11-13～17 一次抓取，每個請求只保存一份回應，**沒有歷史版本**。
   → 任何會被事後修正的欄位（財報、月營收、股利、分類）拿到的都是「今天看到的版本」。
2. **「date」欄位的語義因資料集而異**：可能是交易日、所屬期間（期末或月初）、事件生效日，不能一律當成可得時間。
3. **可得時間欄位實際覆蓋**：
   | 欄位 | 覆蓋 | 說明 |
   |---|---|---|
   | TaiwanStockMonthRevenue.`create_time` | 17,883／388,570 列（4.6%）；有值的最早一列屬 2026-01 月營收（create_time 2026-04-08） | 供應商入庫日，不是公告時間；2026 年以前全部空白 → 歷史月營收無可得時間 |
   | TaiwanStockDividend.`AnnouncementDate`＋`AnnouncementTime` | 24,711／24,711（100%），最早 2007-12-13 10:19:49 | 有公告時間，但可能是最後一次（更正後）公告 |
   | TaiwanStockShareholding.`RecentlyDeclareDate` | 7,935,315／7,953,129（99.8%），但最早列的值是字串 `'0'` | 有無效值，語義待查 |
4. **盤後資料的時間**：日資料（行情、法人、融資券等）沒有發布時刻欄位；只知道屬於交易日 D。

## 1. 分級定義

| 等級 | 規則 |
|---|---|
| **P1 可用** | 屬於交易日 D 的盤後統計，**最早用於 D+1 開盤的決策**（不假設 D 收盤前已知）。不受事後修正或修正風險低 |
| **P2 有條件可用** | 有可得時間欄位或明確事件日，但可能是更正後版本；須依規則延遲，並標註「最終版本」 |
| **P3 PIT 未證實** | 只有所屬期間，沒有可得時間；只能用保守代理日期（例如法定期限＋緩衝），且研究結果須標示依賴 PIT 未證實資料 |
| **X 不得用於訊號** | 本身含未來資訊（例如全歷史還原價）或語義未明 |

## 2. 逐資料集規則（草稿）

### 2.1 價格與交易

| 資料集 | date 語義 | 可得時間（提案） | 修正處理 | 等級 |
|---|---|---|---|---|
| TaiwanStockPrice | 交易日 | D 收盤後 → D+1 使用 | 快照；A3/A4 異常列先隔離 | P1（A3 結案前，報酬計算只用確認有效列） |
| TaiwanStockPriceAdj | 交易日 | — | 全歷史回溯調整，受未來公司行動改寫 | **X**（A7：不得用於當時訊號或報酬） |
| TaiwanStockPriceLimit | 交易日（當日漲跌停） | D 開盤前已知（參考價前一日決定）——**待核對官方來源** | 快照 | P2 |
| tpex_daily（官方 otc） | 交易日 | D 收盤後 → D+1 | 原樣保存＋SHA | P1 |
| twse_pc/pit_raw（官方 mi） | 交易日 | D 收盤後 → D+1 | 原樣保存＋SHA | P1 |
| TaiwanStockAfterHoursFixedPriceTrading、tpex fix/odd | 交易日（盤後） | D 盤後 → D+1 | 快照 | P1 |
| TaiwanStockBlockTrade、tpex block | 交易日 | D 收盤後 → D+1 | 快照；整列重複 40,320 列待查 | P1（重複列結案前不得計數） |
| TaiwanStockStatisticsOfOrderBookAndTrade | 交易日＋`Time` 盤中時刻 | 僅可用 Time ≤ 決策時刻的列 | 快照 | P2（盤中資料的即時取得性未證實） |
| TaiwanFuturesKBar、TaiwanVariousIndicators5Seconds | 分鐘／5 秒 | 同上 | 快照 | P2 |

### 2.2 籌碼

| 資料集 | date 語義 | 可得時間（提案） | 等級 |
|---|---|---|---|
| InstitutionalInvestorsBuySell、tpex insti | 交易日 | D 盤後 → D+1 | P1（上市 2008–2012 缺口不得填 0） |
| MarginPurchaseShortSale、tpex margin、DailyShortSaleBalances、tpex sbl、LoanCollateralBalance、MarginMaintenance | 交易日 | D 盤後 → D+1 | P1（借券恆等式見 A8） |
| SecuritiesLending | 交易日（另有 original_return_date＝約定還券日，屬未來日期但為成交當時已知條件） | D 盤後 → D+1 | P1 |
| DayTrading、DayTradingBorrowingFeeRate | 交易日 | D 盤後 → D+1 | P1 |
| BrokerDailyConcentration、GovernmentBankBuySell | 交易日 | D 盤後 → D+1 | P1（分點資料不得上網站） |
| HoldingSharesPer（集保分級） | 週資料日期 | 集保公告日——**待核對官方公告時程**；暫以 date 後下一個交易日之後才可用 | P2（級距異常週標為無效） |
| Shareholding（外資持股） | 交易日；RecentlyDeclareDate 有 `'0'` 無效值 | D 盤後 → D+1 | P1（RecentlyDeclareDate 不使用） |
| MarginShortSaleSuspension、DayTradingSuspension、DispositionSecuritiesPeriod、Suspended | 事件起日（另有 end_date／period_end） | 公告時間欄位不存在；事件起訖可能在公告後才生效 | P2（只用於「當日可否交易」判定時，以事件生效日為準；用於訊號時須證明公告早於使用日） |

### 2.3 公司行動

| 資料集 | 欄位 | 可得時間（提案） | 等級 |
|---|---|---|---|
| TaiwanStockDividend | date、AnnouncementDate、AnnouncementTime、除權息交易日 | 以 AnnouncementDate＋AnnouncementTime 為可得時間；若晚於 13:30 則下一交易日才可用（13:30 收盤時間——待核對） | P2（可能是更正後公告；18 列公告晚於除權息日待查） |
| TaiwanStockDividendResult | 除權息交易日（結果） | 除權息當日開盤前已知參考價 | P2（3454 異常列隔離；101 檔無抓取紀錄） |
| CapitalReductionReferencePrice、ParValueChange、SplitPrice | 恢復交易日 | 恢復交易日開盤前 | P2（減資參考價 101 檔無抓取紀錄） |

### 2.4 基本面（最高風險）

| 資料集 | date 語義 | 可得時間（提案） | 等級 |
|---|---|---|---|
| TaiwanStockMonthRevenue | 次月 1 日（例：2013 年 12 月營收 date＝2014-01-01） | 歷史無公告時間（create_time 只有 2026 年起、且為入庫日）→ 代理：法定申報期限次月 10 日後的下一個交易日——**期限待核對官方來源** | **P3**；且為最終版本，更正無法辨識 |
| FinancialStatements、BalanceSheet、CashFlowsStatement | 所屬季末（例：2017-06-30） | 無公告時間 → 代理：法定期限後下一個交易日——**各年度、各類公司期限待核對官方來源**；2011-12-31 等 IFRS 轉換期資料不得回填 | **P3** |
| TaiwanStockPER（本益比、淨值比、殖利率） | 交易日 | D 盤後；但分母（EPS、淨值）來自財報，口徑未知 | **P3**（交易所計算方式待查） |
| TaiwanStockMarketValue | 交易日 | D 盤後 | P2（股數來源與更新時點待查） |

### 2.5 名冊與分類

| 資料集 | 等級 | 理由 |
|---|---|---|
| TaiwanStockInfo（含產業、type） | **X**（作為歷史分類） | 只有一份 2026-11-16 快照；用於歷史會造成倖存者偏差。A2 證券母檔完成前不得當歷史身分 |
| TaiwanStockIndustryChain | **X**（作為歷史分類） | 單一快照 2026-09-17 |
| TaiwanStockDelisting、tpex delist | P2 | 下市日期為事件日；不能壓成單一生命週期（Codex 11/15） |

### 2.6 總體與市場

| 資料集 | 等級 | 備註 |
|---|---|---|
| TaiwanStockTradingDate、TotalReturnIndex、TotalInstitutionalInvestors、TotalMarginPurchaseShortSale、期貨／選擇權日資料與法人 | P1（D 盤後 → D+1） | — |
| TaiwanExchangeRate、GovernmentBondsYield、CrudeOilPrices、GoldPrice、USStockPrice | P2 | 跨時區；GoldPrice 有時刻（例 06:32），美股收盤在台灣時間次日清晨——對齊規則待定 |
| TaiwanBusinessIndicator（景氣指標） | **P3** | date 為所屬月份；發布日與修正未知 |
| InterestRate、CnnFearGreedIndex | P2／C | 不在目前範圍 |

## 3. 交給研究設計的硬規則（提案）

1. 訊號只能使用「可得時間 ≤ 決策時刻」的資料；日資料一律 D+1 才可用，除非有發布時刻證據。
2. P3 欄位：若要使用，必須另跑「不含 P3 欄位」的對照，並在結果標示依賴 PIT 未證實資料。
3. X 欄位：不得用於訊號或報酬。報酬以原始價＋當時已知公司行動計算（A7）。
4. 所有快照資料皆為最終版本：研究報告須揭露「未模擬資料修正」。
5. 未知、缺值、無效列一律 NULL，不補零、不向前填。

## 4. 請 Codex 審

1. 第 1 節分級與第 3 節硬規則是否足以讓 A1 結案。
2. 標「待核對官方來源」的制度事實（月營收與財報申報期限、收盤時間、集保公告時程、漲跌停參考價決定時點），是否要求在 A1 結案前逐一附官方出處。
3. TaiwanStockPER、TaiwanStockMarketValue 的等級是否同意。
