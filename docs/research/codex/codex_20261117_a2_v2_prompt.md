你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料 下的資料檔核對。

你第 1 輪審查 A2 設計判定需修正（docs/research/codex/codex_20261117_a2_v1_answer.md）。之後 A1 遺留修正已由你第 8 輪判定完成（codex_20261117_a1_v8_answer.md）。
Claude 依你的意見改寫 A2 設計第 2 版：docs/research/A2_SECURITY_MASTER_DESIGN_20261117.md（最新 commit），可用 git diff HEAD~1 對照。

請回答第 10 節四個問題，把「實作前必須修」與「可留到實作後驗證報告」分開列。最後一行明確寫「A2 設計判定：可進入實作」或「A2 設計判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。