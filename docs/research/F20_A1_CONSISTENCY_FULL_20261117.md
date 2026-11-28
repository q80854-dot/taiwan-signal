# F20：A1 候選欄位與 A2 母檔一致性（全量）

> build `20261117T114137Z_c48e`（建置 commit `f9b7a1ea7b3479bca6ca9037eed482e1eba44687`）；本程式 SHA-256 `53a66cc4a9fccb3e547a797474cee475c7ef8b5758d31931e3486a46743bf66e`；產生時間 2026-11-17T11:48:43.209268+00:00。
> 範圍：全部在櫃買官方行情表出現過的 4 碼數字代號（代號樣式只是篩選描述，不是普通股資格）；區間為各代號上櫃觀測區段 first_seen～last_seen（法人自 2014-12-01）。只讀，不構成訊號、訓練或回測許可。

代號數：1100；FinMind 無任何檔案的代號數：{'TaiwanStockPrice': 1, 'TaiwanStockMarginPurchaseShortSale': 1, 'TaiwanStockInstitutionalInvestorsBuySell': 1}

| 資料集 | 情況 | 代號×日 |
|---|---|---|
| TaiwanStockInstitutionalInvestorsBuySell | FinMind 有列、櫃買表未收錄 | 0 |
| TaiwanStockInstitutionalInvestorsBuySell | 兩者皆有 | 1687929 |
| TaiwanStockInstitutionalInvestorsBuySell | 櫃買表收錄、FinMind 無列 | 587530 |
| TaiwanStockMarginPurchaseShortSale | FinMind 有列、櫃買表未收錄 | 2063 |
| TaiwanStockMarginPurchaseShortSale | 兩者皆有 | 2673538 |
| TaiwanStockMarginPurchaseShortSale | 櫃買表收錄、FinMind 無列 | 614646 |
| TaiwanStockPrice | FinMind 有列、櫃買表未收錄 | 0 |
| TaiwanStockPrice | 兩者皆有 | 3279485 |
| TaiwanStockPrice | 櫃買表收錄、FinMind 無列 | 8699 |

逐年（只列非零）：

| 資料集 | 年 | 情況 | 代號×日 |
|---|---|---|---|
| TaiwanStockInstitutionalInvestorsBuySell | 2014 | 櫃買表收錄、FinMind 無列 | 7339 |
| TaiwanStockInstitutionalInvestorsBuySell | 2015 | 櫃買表收錄、FinMind 無列 | 67386 |
| TaiwanStockInstitutionalInvestorsBuySell | 2016 | 櫃買表收錄、FinMind 無列 | 61839 |
| TaiwanStockInstitutionalInvestorsBuySell | 2017 | 櫃買表收錄、FinMind 無列 | 59993 |
| TaiwanStockInstitutionalInvestorsBuySell | 2018 | 櫃買表收錄、FinMind 無列 | 71437 |
| TaiwanStockInstitutionalInvestorsBuySell | 2019 | 櫃買表收錄、FinMind 無列 | 71566 |
| TaiwanStockInstitutionalInvestorsBuySell | 2020 | 櫃買表收錄、FinMind 無列 | 62727 |
| TaiwanStockInstitutionalInvestorsBuySell | 2021 | 櫃買表收錄、FinMind 無列 | 43259 |
| TaiwanStockInstitutionalInvestorsBuySell | 2022 | 櫃買表收錄、FinMind 無列 | 39895 |
| TaiwanStockInstitutionalInvestorsBuySell | 2023 | 櫃買表收錄、FinMind 無列 | 32973 |
| TaiwanStockInstitutionalInvestorsBuySell | 2024 | 櫃買表收錄、FinMind 無列 | 19695 |
| TaiwanStockInstitutionalInvestorsBuySell | 2025 | 櫃買表收錄、FinMind 無列 | 28411 |
| TaiwanStockInstitutionalInvestorsBuySell | 2026 | 櫃買表收錄、FinMind 無列 | 21010 |
| TaiwanStockMarginPurchaseShortSale | 2008 | FinMind 有列、櫃買表未收錄 | 3 |
| TaiwanStockMarginPurchaseShortSale | 2008 | 櫃買表收錄、FinMind 無列 | 33933 |
| TaiwanStockMarginPurchaseShortSale | 2009 | FinMind 有列、櫃買表未收錄 | 12 |
| TaiwanStockMarginPurchaseShortSale | 2009 | 櫃買表收錄、FinMind 無列 | 35443 |
| TaiwanStockMarginPurchaseShortSale | 2010 | FinMind 有列、櫃買表未收錄 | 4 |
| TaiwanStockMarginPurchaseShortSale | 2010 | 櫃買表收錄、FinMind 無列 | 33093 |
| TaiwanStockMarginPurchaseShortSale | 2011 | FinMind 有列、櫃買表未收錄 | 4 |
| TaiwanStockMarginPurchaseShortSale | 2011 | 櫃買表收錄、FinMind 無列 | 40362 |
| TaiwanStockMarginPurchaseShortSale | 2012 | FinMind 有列、櫃買表未收錄 | 6 |
| TaiwanStockMarginPurchaseShortSale | 2012 | 櫃買表收錄、FinMind 無列 | 42930 |
| TaiwanStockMarginPurchaseShortSale | 2013 | FinMind 有列、櫃買表未收錄 | 11 |
| TaiwanStockMarginPurchaseShortSale | 2013 | 櫃買表收錄、FinMind 無列 | 33690 |
| TaiwanStockMarginPurchaseShortSale | 2014 | FinMind 有列、櫃買表未收錄 | 20 |
| TaiwanStockMarginPurchaseShortSale | 2014 | 櫃買表收錄、FinMind 無列 | 30133 |
| TaiwanStockMarginPurchaseShortSale | 2015 | FinMind 有列、櫃買表未收錄 | 17 |
| TaiwanStockMarginPurchaseShortSale | 2015 | 櫃買表收錄、FinMind 無列 | 30335 |
| TaiwanStockMarginPurchaseShortSale | 2016 | FinMind 有列、櫃買表未收錄 | 23 |
| TaiwanStockMarginPurchaseShortSale | 2016 | 櫃買表收錄、FinMind 無列 | 32295 |
| TaiwanStockMarginPurchaseShortSale | 2017 | FinMind 有列、櫃買表未收錄 | 26 |
| TaiwanStockMarginPurchaseShortSale | 2017 | 櫃買表收錄、FinMind 無列 | 31745 |
| TaiwanStockMarginPurchaseShortSale | 2018 | FinMind 有列、櫃買表未收錄 | 27 |
| TaiwanStockMarginPurchaseShortSale | 2018 | 櫃買表收錄、FinMind 無列 | 33704 |
| TaiwanStockMarginPurchaseShortSale | 2019 | FinMind 有列、櫃買表未收錄 | 47 |
| TaiwanStockMarginPurchaseShortSale | 2019 | 櫃買表收錄、FinMind 無列 | 32820 |
| TaiwanStockMarginPurchaseShortSale | 2020 | FinMind 有列、櫃買表未收錄 | 368 |
| TaiwanStockMarginPurchaseShortSale | 2020 | 櫃買表收錄、FinMind 無列 | 31603 |
| TaiwanStockMarginPurchaseShortSale | 2021 | FinMind 有列、櫃買表未收錄 | 467 |
| TaiwanStockMarginPurchaseShortSale | 2021 | 櫃買表收錄、FinMind 無列 | 31219 |
| TaiwanStockMarginPurchaseShortSale | 2022 | FinMind 有列、櫃買表未收錄 | 180 |
| TaiwanStockMarginPurchaseShortSale | 2022 | 櫃買表收錄、FinMind 無列 | 30359 |
| TaiwanStockMarginPurchaseShortSale | 2023 | FinMind 有列、櫃買表未收錄 | 329 |
| TaiwanStockMarginPurchaseShortSale | 2023 | 櫃買表收錄、FinMind 無列 | 29135 |
| TaiwanStockMarginPurchaseShortSale | 2024 | FinMind 有列、櫃買表未收錄 | 149 |
| TaiwanStockMarginPurchaseShortSale | 2024 | 櫃買表收錄、FinMind 無列 | 29442 |
| TaiwanStockMarginPurchaseShortSale | 2025 | FinMind 有列、櫃買表未收錄 | 160 |
| TaiwanStockMarginPurchaseShortSale | 2025 | 櫃買表收錄、FinMind 無列 | 31528 |
| TaiwanStockMarginPurchaseShortSale | 2026 | FinMind 有列、櫃買表未收錄 | 210 |
| TaiwanStockMarginPurchaseShortSale | 2026 | 櫃買表收錄、FinMind 無列 | 20877 |
| TaiwanStockPrice | 2008 | 櫃買表收錄、FinMind 無列 | 1864 |
| TaiwanStockPrice | 2009 | 櫃買表收錄、FinMind 無列 | 1205 |
| TaiwanStockPrice | 2010 | 櫃買表收錄、FinMind 無列 | 1556 |
| TaiwanStockPrice | 2011 | 櫃買表收錄、FinMind 無列 | 1302 |
| TaiwanStockPrice | 2012 | 櫃買表收錄、FinMind 無列 | 973 |
| TaiwanStockPrice | 2013 | 櫃買表收錄、FinMind 無列 | 95 |
| TaiwanStockPrice | 2014 | 櫃買表收錄、FinMind 無列 | 143 |
| TaiwanStockPrice | 2015 | 櫃買表收錄、FinMind 無列 | 309 |
| TaiwanStockPrice | 2016 | 櫃買表收錄、FinMind 無列 | 133 |
| TaiwanStockPrice | 2017 | 櫃買表收錄、FinMind 無列 | 12 |
| TaiwanStockPrice | 2018 | 櫃買表收錄、FinMind 無列 | 108 |
| TaiwanStockPrice | 2019 | 櫃買表收錄、FinMind 無列 | 100 |
| TaiwanStockPrice | 2026 | 櫃買表收錄、FinMind 無列 | 899 |

TaiwanStockPrice「櫃買表收錄、FinMind 無列」最多的 10 個代號：[(1299, '4801'), (1102, '1107'), (806, '5204'), (805, '2381'), (779, '5318'), (524, '2396'), (425, '6199'), (374, '2341'), (319, '2410'), (254, '5207')]
TaiwanStockMarginPurchaseShortSale「櫃買表收錄、FinMind 無列」最多的 10 個代號：[(4633, '8921'), (4633, '8092'), (4633, '8084'), (4628, '3067'), (4626, '5348'), (4626, '3115'), (4618, '5205'), (4617, '4419'), (4616, '8067'), (4616, '6198')]
TaiwanStockInstitutionalInvestorsBuySell「櫃買表收錄、FinMind 無列」最多的 10 個代號：[(2828, '6236'), (2808, '5205'), (2783, '6103'), (2699, '8921'), (2665, '5878'), (2619, '4419'), (2592, '8077'), (2585, '8291'), (2558, '3629'), (2514, '5348')]

判讀：
- 「FinMind 有列、櫃買表未收錄」：上櫃觀測區段內、該日**未取得**櫃買官方收錄證據（不推定該日不屬上櫃，也不推定原因）。依保守排除政策，A1 候選欄位在這些日子**暫不使用**；這是證據不足下的政策，不是證明欄位必然不可用。
- 「櫃買表收錄、FinMind 無列」：為 NULL，不補值。
- **本次驗證範圍只有資料列的日期涵蓋關係**。未驗證欄位值一致性、同日多列（集合運算會合併同日多列）、法人類別完整性、證券身分連續性與缺列成因。

輸入證據：實際讀取 FinMind 檔 6375 個，清單與逐檔 SHA-256 見 `F20_A1_CONSISTENCY_FULL_20261117_inputs.csv.gz`；清單彙總雜湊 `f90240b01843668a7b3c3acda2fd1c6eea68f12fe5b4b1157b9b988e861854fd`。A2 母檔輸入見 build `20261117T114137Z_c48e` 的 MANIFEST.json。

## 補充說明（Claude，2026-11-17，第 2 版）

- **第一次執行口徑錯誤（已修正）**：原區間 first_seen～資料期末，把轉上市後 FinMind 同代號的上市資料算成「FinMind 有列、櫃買表未收錄」。改為上櫃觀測區段 first_seen～last_seen 後，股價與法人該項為 0。
- **股價「櫃買表收錄、FinMind 無列」8,699 代號日**：最多的代號為 4801、5204、5318、5207（F18 終止衝突代號）、2381、2396、2341（F19a 上市→上櫃轉板候選）與 1107、6199、2410。只列出，原因未調查（列後續）。
- **融資券「櫃買表收錄、FinMind 無列」614,646 代號日**、**法人 587,530 代號日**：原因未證實，維持 NULL。
- **建置追溯（F20 第 2 部分）**：A2 重建為 build `20261117T114137Z_c48e`，manifest 在**建置當下**記錄 `security_master.py`、`cal_util.py`、`finmind_auth.py`、`paths.py`、`locks.py` 的 SHA-256、最後 commit 與未提交狀態（五者皆無未提交變更）。A2 驗證報告已以此 build 重新產生，整合驗證全部通過。
- **輸入證據**：本報告讀取的 FinMind 檔案清單與逐檔雜湊見 `F20_A1_CONSISTENCY_FULL_20261117_inputs.csv.gz`。

## 請 Codex 判定

1. 第 1 輪三項必修是否已處理。
2. 最後一行請寫「F20 判定：可結案」或「F20 判定：需修正後再審」。