你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料\twse_pc\mi_types_probe 與 tpex_types_probe 下的探測原始檔、manifest、請求紀錄與額度帳。

F12 階段 0 探測已由使用者核准並執行（規劃 docs/research/F12_FETCH_PLAN_20261117.md，你第 2 輪判定可送核准）。
探測程式 research/pipeline/f12_probe.py、分析程式 research/pipeline/f12_probe_analysis.py、報告 docs/research/F12_PROBE_REPORT_20261117.md。
注意：第 1 次執行因 TLS 嚴格模式全部失敗並依規則停止；經一次 TLS 診斷確認為憑證缺 Subject Key Identifier，改用 tpex_ssl 後重跑，額度跨次累計（104/170）。另發現舊腳本 UA 問題，本次未沿用、已記入追蹤表 F21。

請審：
1. 探測執行是否遵守規劃（上限、停止、重試、UA、驗證、保存、備份範圍）；TLS 處理是否恰當。
2. 報告的判讀是否恰當、有無過度推論。
3. 對階段 1 的建議（10 類非普通股分類逐日抓取、特別股另案、先補探測每年 1 日、櫃買另規劃）是否合理，哪些需修正。
4. 把「F12 階段 0 結案前必須修」與「可列後續」分開列。最後一行明確寫「F12 階段 0 判定：可結案」或「F12 階段 0 判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測；不得放行階段 1 抓取（需使用者另行核准）。