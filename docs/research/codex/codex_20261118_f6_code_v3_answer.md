**判定：第 2 輪指出的幾項缺口已有實質改善，但抽樣核對仍有漏驗，尚不能判定已解決。**本次只讀取本機檔案，未執行測試；76 項全過採用題述結果。

1. **FinMind 身分與日期未對回原始資料。**[verify_samples](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:472) 取出原始列後，只逐一比對五個數值欄位；`code`、`date` 卻取自輸出列，`fm_stock_id` 也未與原始 `stock_id` 比對。後續官方資料與 A2 查找使用輸出的 `code`、`date`。因此這些欄位被改寫後，只要所指向的證據仍產生相同分類，就可能通過核對。應從檔名與原始列獨立確定代號、日期及 stock ID，並比對輸出及 `samples.json` 的抽樣身分。

2. **官方證據只核對列索引與檔案，未核對列內容。**[官方列檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:538) 已補上非空及索引集合完整性，但沒有比對每筆 `official_rows` 的 `market`、`table_index` 和 `raw`。即使輸出的官方價格原文遭竄改，只要索引與檔案不變，仍可通過；分類重算使用的是獨立重讀的資料，不會發現輸出證據內容錯誤。應按市場、檔案、表索引及列索引逐筆對照原始欄位。

3. **獨立日期解析比主流程寬鬆，可能造成誤報。**[_iv_one](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:345) 使用的正規式接受任意非數字分隔符，也未要求櫃買日期字串完整符合格式；主流程則對格式有較嚴格限制。異常日期字串可能被主流程判為 `date_mismatch`、獨立核對卻判為 `ok`，使合法的失敗狀態被誤判為抽樣核對失敗。兩者應獨立實作，但遵循相同日期規格。

建議補測輸出代號、日期、`fm_stock_id`、官方 `raw`／表索引遭改寫，以及格式錯誤但含相同年月日的官方日期；前者應核對失敗，後者應與主流程得到相同狀態。

F6 程式判定：需修正後再審