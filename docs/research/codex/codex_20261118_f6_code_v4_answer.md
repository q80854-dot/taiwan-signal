第 3 輪的身分欄位與官方證據修正大致到位：抽中列的輸出代號、日期和 `fm_stock_id` 會對照原始資料；`official_rows` 也會核對市場、檔案、表索引、完整列索引集合及原始開高低收量。不過，獨立日期核對仍有一個規格不一致，另外使用市場的核對仍有缺口。

1. **日期正規表示式對 Unicode 數字的接受範圍不同。** [主流程](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:145) 使用 `\d`，Python 的 `\d` 也接受全形等 Unicode 十進位數字；[_iv_one](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:345) 使用 `[0-9]`，只接受 ASCII 數字。例如上櫃表內日期 `１０９/０１/１５`，主流程可轉成整數並判定日期相符，獨立核對則判定 `date_mismatch`。上市表名也有相同差異。應統一兩者的字元規格，並補測 Unicode 數字。

2. **使用市場沒有對獨立重算結果直接核對。** [verify_samples](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:485) 將 `samples.json` 的市場與輸出 `market_used` 比對；對 E／V 類還會藉官方列間接核對。但對 F1、F2、U1–U4，若抽樣身分和輸出列的市場同時被改成相同錯值，仍可能通過，因為獨立分類結果只回傳類別，沒有核對預期的空市場。建議獨立重算預期市場，並分別比對輸出與抽樣身分。

本次依要求只讀本機，沒有連網或重新執行測試；因此「88 項全過」採用題述結果，未自行驗證。

F6 程式判定：需修正後再審