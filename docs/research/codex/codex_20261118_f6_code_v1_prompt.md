請審查 F6 程式（只讀本機、不連網、不執行會連網的指令）。

設計：docs/research/F6_A3A4_PRICE_DESIGN_20261118.md 第 5 版（你判可實作）。
程式：research/pipeline/price_check.py；測試：research/pipeline/tests/price_check_check.py（離線構造資料，48 項全過）。
參考：research/pipeline/security_master.py（read_quotes）、D:\TaiwanSignalData\抓資料\qc_v3.py（num／numl／股價篩選）。

實作說明（請一併判定是否可接受）：
- 依年份分桶處理（FinMind 與 A2 daily_view in_table=1 先寫暫存桶），控制記憶體。
- F2 另含 FinMind 日期無效（fm_date_invalid）與 stock_id 與檔名不符（fm_stock_id_mismatch）兩個原因碼（設計只列四價／量）。
- 抽樣順序：類別內依輸出檔順序（年份遞增、無效日期桶最後；年內依 日期、使用市場、代號、檔名、列索引），以 random.Random(int(sha256(類別)[:16],16)).sample(range(n), min(10,n)) 選序號。
- v3 重現：照 qc_v3 的 num／numl 與篩選；OHLC 不一致的相位不重現、合併為單一類比較；鍵＝(類別, 檔名, 日期, 值元組) 多重集合。
- 非交易日（兩市場皆無檔）的 FinMind 列為 U2。

請逐項判定程式是否忠實實作設計 D2–D10，有無錯誤、遺漏或可能誤分類；測試是否足夠。最後一行寫「F6 程式判定：可執行」或「F6 程式判定：需修正後再審」。
