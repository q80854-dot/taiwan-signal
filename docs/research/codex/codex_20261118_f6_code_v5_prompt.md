請審查 F6 程式 **第 5 版**（只讀本機、不連網、不執行會連網的指令）。

你第 4 輪：docs/research/codex/codex_20261118_f6_code_v4_answer.md（需修正 2 點）。
程式：research/pipeline/price_check.py；測試：research/pipeline/tests/price_check_check.py（91 項全過）。

處理：
1. 主流程 parse_one 的兩個日期正規式改為只接受 ASCII 數字 [0-9]（與 _iv_one 一致）；補測全形數字日期（上市表名、上櫃表內）兩者皆 date_mismatch。真實官方檔皆為 ASCII 數字。
2. verify_samples 獨立重算預期使用市場（E3／V／E 類＝唯一出現市場，其他類＝空），分別與輸出 market_used 及 samples.json 抽樣身分比對；補測 U1 的使用市場在輸出與抽樣身分同時被改成相同錯值 → 核對失敗。

請判定是否已解決、有無新問題；最後一行寫「F6 程式判定：可執行」或「F6 程式判定：需修正後再審」。
