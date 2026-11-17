# A1：逐欄位 PIT（時點）規則 第 6 版（2026-11-17；第 5 版經 Codex 判定 A1 可結案，第 6 版處理 A1 遺留修正，待 Codex 審）

> **第 6 版（A1 遺留修正）**：使用者要求 A1 的遺留項目修完才進 A2。
> - F11 6488 異常：兩個異常日（2015-04-10、04-22）不在所掃描的櫃買官方上櫃行情表內（E11）。處置：兩日資料維持不可用，市場身分交由 A2 查證；**異常成因未證實**。
> - F14 降級欄位：以櫃買官方原始表逐欄直接核對（E9、E10），上櫃融資券、上櫃投信（2014-12-01 起）、上櫃外資及陸資（2014-12-01～2017-12-15）恢復為候選；
>   當沖、借券、借券費率、上市法人與融資券：本地沒有官方對照來源，維持不可用（列入後續需抓官方資料的清單）。
> - F12 普通股資格：依 Codex A1 第 5 輪屬 A2 範圍。
> - F13 歷史取得時間與版本證據：本地資料無法提供，需外部官方文件或封存（第 7 節問 Codex 是否屬 A1 必修）。

> 審查紀錄：第 1～3 版 → `codex/codex_20261117_a1_v1_answer.md`、`_v2_answer.md`、`_v3_answer.md`（皆判定需修正）。
> 第 4 版處理第 3 輪「結案前必須修」三項：候選欄位補上單位、時段、存量／流量定義並附本地實證（§4.0）；
> 次日漲跌停改為不可用；語義待查的欄位（法人拆分前類別、借券、借券費率、上市價格與融資券單位）縮限或降為不可用。
> **第 5 版**（第 4 輪審查 `codex/codex_20261117_a1_v4_answer.md`，Codex 註明「A1 無須補完所有調查，降級即可消除矛盾」）：
> 法人兩組、FinMind 與櫃買融資券、當沖三欄**全部降為不可用**；§4.0 證據改分「直接核對／一致性檢查／尚待確認」。
> 降級欄位的定義與實證保留在表中，作為日後申請回到候選的起點（須另審）。
> 第 5 版當時的候選只有上櫃開高低收兩組；**第 6 版起候選見第 4 節**（另含上櫃融資券、上櫃投信 2014-12-01 起、上櫃外資及陸資 2014-12-01～2017-12-15）。
> 第 3 版依第 2 輪意見修正：比較式統一為嚴格小於、拆開「假設取得時間」與「首次決策時點」、日期精度規則限用於取得時間、
> 取得管道固定、修正風險改為「待證」、欄位全部展開、`Note` 等語義不明欄位改為不可用、事件逐類定義、公司行動僅限事後核對。
> 本文件只定規則，不建系統；未修改任何程式或資料。欄位名稱取自實際檔案（`D:\TaiwanSignalData\抓資料`，2026-11-17 掃描）。
> **本文件不構成模型訓練、建立訓練資料或回測的許可。**

## 1. 時間與版本資訊

| 代號 | 名稱 | 說明 | 本庫現況 |
|---|---|---|---|
| T_ref | 歸屬時間 | 資料描述的交易日、期間或事件時間 | 有（逐欄見第 4 節） |
| T_pub | 官方公開時間 | 交易所、櫃買、集保、公司首次公開時刻 | 幾乎全部未知；Dividend 有 AnnouncementDate＋Time（只能視為待驗證的公告紀錄時間） |
| T_vend | 供應商可得時間 | FinMind 入庫時間 | 只有 MonthRevenue.create_time（4.6% 列、2026 年起） |
| T_fetch | 本地擷取時間 | manifest 的 fetched_utc | 有（2026-11-13～17）；202 檔沒有 |
| V | 版本資訊 | 同一 T_ref 的第幾個公開版本 | 全部未知：每個請求只保存一次快照 |

不得用 T_ref 或 T_fetch 代替 T_pub／T_vend。未知就寫未知。

## 2. 決策時間規格

1. **時區**：Asia/Taipei（UTC+8）。
2. **決策時點 T_dec(d)**：交易日 d 的 08:30。
3. **取得管道固定**：
   - FinMind 資料集只能用 T_vend（或 FinMind 文件載明的提供時程）判定，不能借用官方 T_pub。
   - `tpex_daily`、`tpex_extra`、`tpex_chips`、`twse_pc/pit_raw` 等官方原始回應只能用該官方來源的 T_pub。
4. **假設取得時間 A**：研究假設「最晚在此之前可取得」的時刻。不是證據；每欄都要寫出依據或註明「純假設」。
5. **使用規則**：欄位值只能用於第一個滿足 **A < T_dec(d)**（嚴格小於）的決策 d，以及之後的決策。
6. **日期精度**：本規則只適用於「發布或取得時間」本身只有日期的情況，此時把 A 設為該日 23:59:59，並另列為研究假設。
   **只有 T_ref 日期、完全沒有取得時間的欄位，不能套用這條**；它的 A 必須另寫假設（第 4 節逐欄寫明）。
7. **交易日曆**：用事後實際交易日曆（`TaiwanStockTradingDate`），只用於列出實際開市日。
   預定開市、事後臨時休市的日子（例如颱風）：原定在該日的決策**順延到下一個實際開市日**，資料截止跟著順延到新的 T_dec。
   不得把休市日當成「訊號已更新」。預知日曆不在本庫，不能推論當時的行事曆。
8. **夜盤與跨市場**：trading_session 與交易日的對應尚未確認，跨市場時區與假日規則也尚未整理 → 相關資料全部列入排除（第 6 節）。

## 3. 狀態、證據門檻與修正風險

| 狀態 | 要達成的條件 | 本版 |
|---|---|---|
| **已證實** | (1) 欄位與期間對應（欄名、單位、時段、累計或區間值、市場、歷史定義變動）；(2) 適用期間的取得時間證據（發布規則或封存紀錄；可用可靠的發布時間上界）；(3) 版本證據；(4) 今日欄值對應當時版本的來源連結；(5) 證據涵蓋的市場、年份與例外 | **無欄位達成** |
| **未證實－條件式候選** | 語義明確（T_ref、單位、時段已知），且能寫出 A 與版本假設 | 見第 4 節 |
| **未證實－不可用** | 語義不明，或寫不出合理的 A，或修正可能性已知很高 | 見第 4 節 |
| **X 禁用** | 本身含未來資訊 | 見第 4 節 |
| **排除** | 不在研究範圍，PIT 未審 | 第 6 節 |

**修正風險**：所有欄位一律為「**待證**」，沒有任何欄位因為「交易統計通常不改」而被評為低風險。
已知修正可能性高者（財報、月營收、股數、衍生比率）直接列為不可用。

**將來取得多版本時**：依第 2 節第 3 點固定的管道，選 T_pub 或 T_vend **< T_dec(d)** 的最新版本；沒有就是 NULL。本次不實作。

## 4. 逐欄位規則表

縮寫：**候選**＝未證實－條件式候選；**不可用**＝未證實－不可用；
A0＝「T_ref 交易日 23:59:59」（純假設：假設該交易日資料當晚可取得，無證據）。
所有「候選」欄位的版本假設一律是「今日快照＝當時版本（純假設，待證）」，表中不再重複。

### 4.0 語義實證（2026-11-17，以本地實際檔案計算；腳本與輸出見 `codex/a1_v4_semantics_evidence.md`）

| 代號 | 證據類型 | 檢查 | 結果 | 能支持什麼 |
|---|---|---|---|---|
| E1 | **直接核對** | FinMind TaiwanStockPrice 與櫃買官方 otc「不含定價」表，上櫃 4 碼代號，2008–2026 每年約 40 列抽樣 | open、max、min、close **804／804 列逐值相同** | 兩來源價格一致；不證明取得時間、版本，4 碼篩選也不等於普通股資格驗證 |
| E2 | **直接核對** | 同上，成交股數 | FinMind 較大 677 列、相同 127 列、較小 0 列（例 2008-01-02 4527：18,493 對 18,000） | FinMind 成交量口徑≠官方一般交易時段 |
| E3 | 一致性檢查 | spread＝close−前一日 close | 2330 4,592 符合、39 不符；6488 2,693 符合、240 不符 | spread 基準不固定 |
| E4 | 一致性檢查（尚待確認） | 法人「各類別取最大值」／Trading_Volume | 中位數 0.74（2330）、0.53（2317）、0.35（6488）；6488 有一日 7.97 | 只顯示量級；未分別驗證各類別、買或賣的單位與時段 |
| E5 | 描述 | 法人 name 首末日（5,592 檔全掃） | Foreign_Investor、Investment_Trust 2008-01-02 起；Dealer_self、Dealer_Hedging 2014-12-01 起；Foreign_Dealer_Self 2017-12-18 起；Dealer 2008-01-02～2026-10-28 | 名稱出現期間；**不能**確認各類別的實際含義 |
| E6 | **直接核對**（僅一欄） | FinMind MarginPurchaseTodayBalance 與櫃買官方「資餘額」 | 上櫃抽樣 309／309 相同 | 只支持這一欄兩來源數值一致；不能外推其他欄的單位 |
| E7 | 一致性檢查 | 融資券恆等式（2330、2409、6488、3008） | 融資、融券各 16,489／16,489 列成立 | 欄位間關係一致；不證明單位 |
| E8 | 一致性檢查（尚待確認） | 當沖 BuyAmount／Volume／收盤 | 中位數 0.9989（2330）、1.0012（6488） | 只支持相對尺度；不確立計數方式、單雙邊或涵蓋範圍 |

**第 6 版新增（A1 遺留修正，2026-11-17；腳本與輸出見 `codex/a1_v6_fix_evidence.md`）**

| 代號 | 證據類型 | 檢查 | 結果 | 能支持什麼 |
|---|---|---|---|---|
| E9 | **直接核對** | FinMind 法人各類別 (buy, sell) 對櫃買官方三大法人表（只計 FinMind 非零列），2014-12～2026 約 40 日抽樣 | 16 欄版（2014-12～2017-12，官方有欄名）：Foreign_Investor＝外資及陸資 120／120、Investment_Trust＝投信 24／24、Dealer_self＝自營自行 51／51、Dealer_Hedging＝自營避險 35／35。24 欄版（無組名）：Foreign_Investor＝第 0 組（且＝第 2 組）281／281、Investment_Trust＝第 3 組 18／18、Dealer_self＝第 4 組 93／93、Dealer_Hedging＝第 5 組 96／96 | 上櫃各類別與官方逐值一致；官方副標題載明涵蓋「普通股、鉅額、零股、綜合帳戶」。24 欄版組名是依數值對應，不是官方標示 |
| E10 | **直接核對**（逐欄） | FinMind 融資券 13 欄對櫃買官方融資融券餘額表對應欄，2008–2026 每年抽樣 | **每欄 610／610 列相同** | 上櫃融資券各欄與官方一致；官方合計列標「合計(張)」 |
| E11 | **直接核對**（可重現掃描） | 6488 法人異常（2015-04-10、2015-04-22 外資買進 8,859,766、7,303,908 股，超過 FinMind 當日成交量）；掃描 `tpex_daily/raw` 全部 otc 檔（2008-01-02～2026-11-16，依日期排序逐檔找第一欄代號＝6488） | 第一個含 6488 的檔是 `otc_2015-09-25.json`；兩個異常日的官方上櫃表都沒有 6488 | 只支持「兩異常日不在所查上櫃官方表」與首次出現日期；**不足以證明當時為興櫃，也不證明 FinMind 數值無誤**。兩日資料不可用，市場身分交由 A2 |

以上是語義（單位、口徑）證據，**不是** PIT 取得時間或版本證據。

### 4.1 價格與交易

| 資料集（管道） | 欄位 | T_ref | 狀態 | A |
|---|---|---|---|---|
| TaiwanStockPrice（FinMind） | open、max、min、close（**限上櫃普通股**） | 交易日 | 候選。定義：整股一般交易時段（不含盤後定價）的開高低收，單位元／股。依據：§4.0 實證 E1（804／804 列與櫃買官方「不含定價」表逐值相同） | A0 |
| 同上 | open、max、min、close（上市） | 交易日 | 不可用：尚未與證交所官方行情核對（A3 處理） | — |
| 同上 | open、max、min、close（興櫃） | 交易日 | 不可用：`open`＝前日均價（FinMind 說明），語義不同 | — |
| 同上 | Trading_Volume、Trading_money、Trading_turnover | 交易日 | **不可用**：實證 E2 顯示成交量**大於**官方一般交易時段（677／804 列較大、0 列較小），含其他時段（盤後定價、零股等），組成未完整確認 | — |
| 同上 | spread | 交易日 | 不可用：比較基準不一定是前一日收盤（E3：2330 有 39／4,631 日不符） | — |
| tpex_daily（櫃買官方） | 收盤、開盤、最高、最低 | 交易日 | 候選。定義：表名「上櫃股票每日收盤行情(不含定價)」的整股一般交易時段價格，單位元 | A0 |
| 同上 | 漲跌 | 交易日 | 不可用：比較基準未確認（同 E3 問題） | — |
| 同上 | 成交股數、成交金額(元)、成交筆數 | 交易日 | 不可用：表名只寫「不含定價」，是否含盤中零股（2020-10-26 起）未確認 | — |
| 同上 | 最後買價、最後買量、最後賣價、最後賣量 | 交易日 | 不可用：觀測時點未定義 | — |
| 同上 | 發行股數 | 交易日 | 不可用（股數，修正可能性高） | — |
| 同上 | 次日漲停價、次日跌停價 | 來源紀錄日 D；限制適用日＝D 的下一交易日 | 不可用：無法確認是 D 日預先公布值或事後重算值；「D 日發布」只是待證假設 | — |
| twse_pc/pit_raw（證交所官方） | 依各年 mi 表頭；欄位對應尚未逐年整理 | 交易日 | **不可用**，待逐年表頭整理後再審 | — |
| TaiwanStockPriceAdj | 全部 | 交易日 | **X 禁用**（全歷史回溯調整） | — |
| TaiwanStockPriceLimit | reference_price、limit_up、limit_down | 交易日 | 不可用 | — |
| TaiwanStockAfterHoursFixedPriceTrading | market、price、volume、trading_turnover、trading_money、unfilled_buy_volume、unfilled_sell_volume | 交易日（盤後定價時段） | 不可用：時段、統計完成條件與發布時程未核對 | — |
| tpex_extra fix（櫃買官方） | 委買筆數、委買張數、委賣筆數、委賣張數、成交價(元)、成交筆數、成交張數、成交金額、委買未成交張數、委賣未成交張數 | 交易日 | 不可用（同上） | — |
| tpex_extra odd（櫃買官方） | 成交股數、成交筆數、成交金額、成交價格(元)、未成交買價、未成交買量、未成交賣價、未成交賣量 | 交易日 | 不可用（同上） | — |
| TaiwanStockBlockTrade | trade_type、price、volume、trading_money | 交易日 | 不可用（同上；另有整列重複 40,320 列） | — |
| tpex_extra block（櫃買官方） | 交易型態、交割期別、成交價格(元)、成交股數、成交值(元)、成交時間 | 交易日 | 不可用（同上） | — |
| TaiwanStockStatisticsOfOrderBookAndTrade | Time、TotalBuyOrder、TotalBuyVolume、TotalSellOrder、TotalSellVolume、TotalDealOrder、TotalDealVolume、TotalDealMoney | 交易日＋盤中時刻 | 不可用（盤中與日終用途都是；累計或區間、完整性、排序未確認） | — |

### 4.2 籌碼

| 資料集（管道） | 欄位 | 狀態 | A／理由 |
|---|---|---|---|
| TaiwanStockInstitutionalInvestorsBuySell（**限上櫃，2014-12-01 起**） | buy、sell（name＝Investment_Trust） | **候選（第 6 版恢復）** | A0。定義：櫃買官方「三大法人日交易資訊（含普通股、鉅額、零股、綜合帳戶之投信買賣成交量）」中投信的買進股數、賣股數（D 日流量），單位股。依據 E9：2014-12～2017-12 官方欄名「投信買進股數／投信賣股數」24／24 非零列相同；2017-12-18 後官方 JSON 無組名，與第 3 組 18／18 非零列相同（組名屬依數值對應，非官方標示）|
| 同上（上市；上櫃 2014-12-01 前） | buy、sell（name＝Investment_Trust） | 不可用 | 未與官方核對（櫃買官方法人資料 2014-12-01 起；證交所官方 2008–2012 檔 twt44u 尚未比對） |
| 同上（**限上櫃，2014-12-01～2017-12-15**） | buy、sell（name＝Foreign_Investor） | **候選（第 6 版恢復）** | A0。定義：官方欄名「外資及陸資買股數／賣股數」（D 日流量），單位股。依據 E9：120／120 非零列相同。是否含外資自營商依官方當時欄名語義，未另證 |
| 同上（2017-12-18 起；上市） | buy、sell（name＝Foreign_Investor） | 不可用 | 2017-12-18 起官方 JSON 無組名；與第 0 組 281／281 相同，但抽樣中外資自營商皆為 0，第 0 組與合計組無法區分 |
| 同上 | buy、sell（name＝Foreign_Investor：上市全期間、上櫃 2014-12-01 前、上櫃 2017-12-18 起；以及 Foreign_Dealer_Self、Dealer、Dealer_self、Dealer_Hedging 全期間） | 不可用 | 類別在 2014-12-01、2017-12-18 拆分；`Dealer` 在拆分後仍零星出現至 2026-10-28（E5），語義不一致。**上櫃 Foreign_Investor 2014-12-01～2017-12-15 已恢復候選（見上列），不在本列** |
| tpex_chips insti（櫃買官方） | 各組買進股數、賣出股數、買賣超股數（共 7 組）、三大法人買賣超股數合計 | 不可用 | 表頭沒有組別名稱，各組對應哪一類法人尚未確認 |
| TaiwanStockMarginPurchaseShortSale（**限上櫃**） | 流量（D 日當日發生）：MarginPurchaseBuy、MarginPurchaseSell、MarginPurchaseCashRepayment、ShortSaleSell、ShortSaleBuy、ShortSaleCashRepayment、OffsetLoanAndShort；存量（D 日終）：MarginPurchaseTodayBalance、ShortSaleTodayBalance；存量（D 前一交易日終，隨 D 日紀錄取得，A 以 D 日紀錄為準）：MarginPurchaseYesterdayBalance、ShortSaleYesterdayBalance | **候選（第 6 版恢復）** | A0。單位張。依據 E10：13 欄逐欄與櫃買官方對應欄（前資餘額(張)、資買、資賣、現償、資餘額、前券餘額(張)、券賣、券買、券償、券餘額、資券相抵(張)、資限額、券限額）2008–2026 每年抽樣，**每欄 610／610 列相同**；官方表合計列標「合計(張)」 |
| 同上（上市） | 同上 | 不可用 | 單位尚未與證交所官方核對 |
| 同上 | OffsetLoanAndShort | （併入上列候選） | 見上列 E10 |
| 同上 | MarginPurchaseLimit、ShortSaleLimit | 不可用 | 限額計算基礎（股數）與更新時點未知 |
| 同上 | Note | 不可用 | 語義待查 |
| tpex_chips margin（櫃買官方） | 存量：前資餘額(張)、資餘額、前券餘額(張)、券餘額；流量：資買、資賣、現償、券賣、券買、券償、資券相抵(張) | **候選（第 6 版恢復）** | A0。單位張：官方表 summary 列「合計(張)」涵蓋上述各欄（例 2015-04-10：前資餘額合計 3,218,204、資買 90,188…）；且 E10 與 FinMind 逐欄相同 |
| 同上 | 資券相抵(張) | （併入上列候選） | — |
| 同上 | 資屬證金、券屬證金、資使用率(%)、券使用率(%)、資限額、券限額、備註 | 不可用 | 衍生比率、限額或語義未明 |
| TaiwanDailyShortSaleBalances | MarginShortSalesPreviousDayBalance、MarginShortSalesShortSales、MarginShortSalesShortCovering、MarginShortSalesStockRedemption、MarginShortSalesCurrentDayBalance、SBLShortSalesPreviousDayBalance、SBLShortSalesShortSales、SBLShortSalesReturns、SBLShortSalesAdjustments、SBLShortSalesCurrentDayBalance、SBLShortSalesShortCovering | 不可用 | A8：恆等式 230 列不成立、ShortCovering 正負號未證實 |
| 同上 | MarginShortSalesQuota、SBLShortSalesQuota | 不可用 | 限額 |
| tpex_chips sbl（櫃買官方） | 前日餘額、賣出、買進、現券、當日餘額、限額、當日賣出、當日還券、當日調整數額、次一營業日可借券賣出限額、備註 | 不可用 | 表頭有兩組同名「前日餘額／當日餘額」，分組語義未確認；A8 未結案 |
| TaiwanStockLoanCollateralBalance | 五類（Margin、SecuritiesFirmLoan、UnrestrictedLoan、SecuritiesFinanceSecuredLoan、SettlementMargin）× PreviousDayBalance、Buy、Sell、CashRedemption、Replacement、CurrentDayBalance、NextDayQuota；market | 不可用 | 五類借貸的定義與歷年變動未查 |
| TaiwanStockMarginMaintenance | margin_balance、margin_cost、margin_ratio、margin_maintenance | 不可用 | 皆為供應商衍生或算法未知 |
| TaiwanStockSecuritiesLending | transaction_type、volume、fee_rate、close | 不可用 | transaction_type 類別、各類下 volume／fee_rate／close 的含義、費率單位與計息期間未定義 |
| 同上 | original_return_date、original_lending_period | 不可用 | 約定條件；需證明成交當時已知且未被改寫（未來日期本身不等於洩漏） |
| TaiwanStockDayTrading | Volume、BuyAmount、SellAmount | **不可用（第 5 版降級）** | A0。定義：D 日當沖成交股數與買進、賣出金額（流量）；單位待驗證（E8 只支持相對尺度：BuyAmount／Volume／收盤 中位數 0.9989（2330）、1.0012（6488））。涵蓋範圍（是否含零股）未確認，列為待補證據 |
| 同上 | BuyAfterSale | 不可用 | 樣本值為空字串，語義待查 |
| TaiwanStockDayTradingBorrowingFeeRate | InvestorBorrowedShares、InvestorBorrowingFeeRate | 不可用 | 費率是實際成交、公告或計算結果未區分；單位、期間、彙總方式未定義。476 檔缺資料不推定為零或不具資格 |
| TaiwanStockBrokerDailyConcentration、TaiwanStockGovernmentBankBuySell | 全部 | 不可用 | 供應商衍生；分點資料不得上網站 |
| TaiwanStockHoldingSharesPer | 全部 | 不可用 | 集保公告時程未核對 |
| TaiwanStockShareholding | ForeignInvestmentShares、ForeignInvestmentSharesRatio、ForeignInvestmentRemainingShares、ForeignInvestmentRemainRatio | 不可用 | 比率分母為發行股數，股數更新與版本未知；剩餘可投資股數依限額計算 |
| 同上 | ForeignInvestmentUpperLimitRatio、ChineseInvestmentUpperLimitRatio、NumberOfSharesIssued、RecentlyDeclareDate、note、InternationalCode、stock_name | 不可用 | 限額、股數、`'0'` 無效值或語義未明 |

### 4.3 事件（逐類定義受限行為；目前全部不可用於訊號）

| 資料集 | 受限的交易行為（待核對官方定義） | 狀態 |
|---|---|---|
| TaiwanStockMarginShortSaleSuspension（date、end_date、reason） | 暫停**融資買進或融券賣出**；不代表停止一般交易 | 不可用（訊號與事後判定）；起訖可能是延長或解除後的最終值 |
| TaiwanStockDayTradingSuspension（date、end_date、reason） | 暫停**當日沖銷**；不代表停止一般交易 | 不可用（同上） |
| TaiwanStockDispositionSecuritiesPeriod（date、period_start、period_end、disposition_cnt、condition、measure） | **處置措施**（例如分盤撮合、預收款券），仍可交易但成交方式受限 | 不可用（同上） |
| TaiwanStockSuspended（date、suspension_time、resumption_date、resumption_time） | **停止交易** | 不可用（同上）；A2 證券母檔將另審「事後整理停復牌期間」的用途 |

四類不得混用；任何一類用於交易帳本前，須先完成受限行為的官方定義與版本處理，另案審查。

### 4.4 公司行動（目前僅限事後核對，不構成報酬計算放行）

| 資料集 | 欄位 | 狀態 |
|---|---|---|
| TaiwanStockDividend | AnnouncementDate＋AnnouncementTime | 不可用（目前）；只能視為待驗證的公告紀錄時間 |
| 同上 | 其餘全部欄位（金額、除權息交易日、發放日、員工分紅、現增等） | 不可用；無法證明與公告時間屬同一版本 |
| TaiwanStockDividendResult、TaiwanStockCapitalReductionReferencePrice、TaiwanStockParValueChange、TaiwanStockSplitPrice | 全部 | 不可用（訊號、特徵、報酬計算）；僅可用於事後核對（例如 A5、A7 的價格口徑研究） |
| TaiwanStockDelisting、tpex delist | date（下市生效日） | 不可用（訊號）；僅可用於 A2 事後生命週期整理 |

### 4.5 基本面與名冊

| 資料集 | 欄位 | 狀態 |
|---|---|---|
| TaiwanStockMonthRevenue | revenue、revenue_year、revenue_month、country、create_time | 不可用（修正可能性高；歷史無取得時間） |
| TaiwanStockFinancialStatements、BalanceSheet、CashFlowsStatement | type、value、origin_name | 不可用（同上） |
| TaiwanStockPER | PER、PBR、dividend_yield（三欄各自待審） | 不可用 |
| TaiwanStockMarketValue | market_value | 不可用 |
| TaiwanStockInfo、TaiwanStockIndustryChain | 全部（作歷史分類） | X 禁用（單一現行快照） |
| TaiwanStockTradingDate | date | 只用於第 2 節第 7 點列出實際開市日 |

## 5. 研究可用性規則

1. 沒有任何欄位是「已證實」，研究不得宣稱嚴格 PIT。
2. **「未證實－條件式候選」僅可列入研究設計的條件式候選清單**：逐欄記錄語義、適用市場與期間、假設取得時間 A、版本假設及待補證據。
   不得標示為已驗證可用，**亦不構成建立訓練資料、模型訓練或回測的許可**。
3. 「不可用」與「X 禁用」：不得列入候選清單，不得用於訊號、特徵或報酬計算。事後核對用途只限第 4 節明文寫出的項目。
4. 延後 A 不能消除修正風險；發布延遲與事後修正是兩個問題，分開處理。
5. 缺值、無效列一律 NULL，不補零、不向前填。

## 6. 排除清單（不在研究範圍，PIT 未審）

TaiwanExchangeRate、GovernmentBondsYield、CrudeOilPrices、GoldPrice、USStockPrice、InterestRate、CnnFearGreedIndex、TaiwanBusinessIndicator、
可轉債全部資料集（ConvertibleBond*）、TaiwanFuturesSpreadTrading、TaiwanFuturesKBar、TaiwanVariousIndicators5Seconds、
TaiwanOptionFinalSettlementPrice、期貨與選擇權大額交易人、TaiwanSecuritiesTraderInfo、TaiwanStockActiveETFHolding／Change、
TaiwanStockIndustryChainMoneyFlow、TaiwanStockTotalReturnIndex、TaiwanStockTotalInstitutionalInvestors、TaiwanStockTotalMarginPurchaseShortSale、
TaiwanTotalExchangeMarginMaintenance、期貨／選擇權日資料與法人（含夜盤）、TaiwanOptionVix。
任何一項要納入，須先依第 3 節補齊欄位規則再審。

## 7. 請 Codex 再審

1. 第 6 版恢復為候選的三組（上櫃融資券、上櫃投信 2014-12-01 起、上櫃外資及陸資 2014-12-01～2017-12-15）證據是否足夠；
   特別是 24 欄版官方無組名、組別靠數值對應這一點，是否接受。
2. 6488 異常（E11）是否可結案。
3. F13（歷史取得時間與版本證據）本地無法提供：是否屬 A1 必修，或可正式列為後續、不阻擋 A2。
4. 你第 5 輪「可留到後續」的項目中，還有哪些應在進 A2 前完成。
5. 最後一行請寫「A1 遺留判定：可進入 A2」或「A1 遺留判定：需修正後再審」。
