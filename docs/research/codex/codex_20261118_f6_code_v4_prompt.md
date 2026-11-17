請審查 F6 程式 **第 4 版**（只讀本機、不連網、不執行會連網的指令）。

你第 3 輪：docs/research/codex/codex_20261118_f6_code_v3_answer.md（需修正 3 點）。
程式：research/pipeline/price_check.py（verify_samples、_iv_one）；測試：research/pipeline/tests/price_check_check.py（88 項全過）。

第 3 輪處理：
1. 身分：代號由檔名、日期與 stock_id 由 FinMind 原始列獨立取得，後續官方與 A2 查找改用獨立值；並與輸出 code／date／fm_stock_id、samples.json 抽樣身分（日期、使用市場、代號）逐一比對。
2. 官方證據：official_rows 每筆核對 market＝使用市場、file＝獨立採用檔、table_index＝獨立表索引、row_index 在重算同鍵集合內，且 raw 的開高低收量與原始列逐欄相同。
3. _iv_one 日期規格改為與主流程相同（上市表名開頭 2–3 位民國年「年月日」；上櫃表內 date 全字串「年/月/日」可前後空白），獨立撰寫。
補測：輸出代號、日期、fm_stock_id、官方原始收盤、表索引被改 → 核對失敗；6 種日期字串（含格式錯誤與正常）主流程與獨立核對狀態一致；第二組資料抽樣核對全部通過。

請判定是否已解決、有無新問題；最後一行寫「F6 程式判定：可執行」或「F6 程式判定：需修正後再審」。
