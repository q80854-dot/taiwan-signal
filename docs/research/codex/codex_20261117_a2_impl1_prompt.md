你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料 下的資料與建置結果（D:\TaiwanSignalData\抓資料\derived\security_master\20261117T104356Z_7edd）。

你第 6 輪判定 A2 設計可進入實作（docs/research/codex/codex_20261117_a2_v6_answer.md）。Claude 已實作（最新 commit）：
- research/pipeline/security_master.py（建置）
- research/pipeline/tests/security_master_check.py（31 項單元測試，Windows 已全部通過）
- research/pipeline/security_master_report.py 與 docs/research/A2_VERIFICATION_REPORT_20261117.md（設計第 8 節驗證報告）

請審：
1. 實作是否忠實符合設計第 6 版（特別是事件連結、逐日關係 a～f、五種日狀態、解析失敗事件、涵蓋矩陣、類別按日期、排除清單觸發與範圍、possible_trade_day 條件）；指出不符之處（附檔案與行號）。
2. 驗證報告第 9 節列的實作選擇（櫃買停牌分列配對、欄位錯位對齊、民國 7 碼日期、999999 時刻、交易日曆來源、daily_view 列到期末）是否可接受。
3. 報告中的發現（終止後仍收錄 5 個代號、2010→2011 櫃買收錄範圍改變、2023 證交所差集 1 筆、停牌日當日仍有成交等）該如何處理才符合 A2 結案標準。
4. 把「A2 結案前必須修」與「可列後續」分開列。最後一行明確寫「A2 判定：可結案」或「A2 判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。