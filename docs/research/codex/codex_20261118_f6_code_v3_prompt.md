請審查 F6 程式 **第 3 版**（只讀本機、不連網、不執行會連網的指令）。

你第 2 輪：docs/research/codex/codex_20261118_f6_code_v2_answer.md（需修正：抽樣核對不足）。
程式：research/pipeline/price_check.py（verify_samples 與 _iv_* 函式）；測試：research/pipeline/tests/price_check_check.py（76 項全過）。

第 2 輪處理：verify_samples 改為每筆樣本**從原始證據獨立重算**（不共用 parse_one／cell／official_row／classify／read_market_day）：
- FinMind 原值五欄逐一相符；F1 獨立計數同代號所有價格檔同日列數；F2 原因獨立重算並與紀錄的 fm_* 原因集合完全相等。
- 兩市場以 _iv_one／_iv_market 獨立重讀（.json 與 .gz、表定位、必要欄位、頂層與表內日期、完整表比較），重算摘要與各檔狀態並比對（parse_error 只比前綴）。
- 本次出現、A2 in_table（daily_view）、A2 雜湊狀態（quote_observation）獨立重算並比對；讀取失敗時要求出現標 unknown。
- 依 D4 優先序以 _iv_expected 獨立重算類別並比對；E3／V／E 另核對官方同鍵列索引集合完整、採用檔一致（空證據即失敗）。
- 抽中列在輸出中須恰出現 1 次，否則失敗；picked 與 checked 不等列入 blockers。
補測 8 種故意破壞證據（E3 漏列、V1 證據清空、F2 原因被改、U2 狀態偽造、U3 A2 被改、U4 雜湊偽造、抽中列刪除、類別被改），皆使核對失敗。

請判定是否已解決、有無新問題；最後一行寫「F6 程式判定：可執行」或「F6 程式判定：需修正後再審」。
