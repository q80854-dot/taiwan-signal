你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料 下的資料檔核對。

背景：你在第 5 輪判定 A1 可結案（docs/research/codex/codex_20261117_a1_v5_answer.md），並列出「可留到後續」的項目。使用者隨後要求：A1 的遺留修正要先修完，才進入 A2。
Claude 因此做了 A1 第 6 版：docs/research/PIT_FIELD_RULES_DRAFT_20261117.md（最新 commit），實證腳本與輸出在 docs/research/codex/a1_v6_fix_evidence.md，待修追蹤在 docs/research/DATA_GAP_REGISTER_20261117.md 第 8 節。可用 git diff HEAD~1 對照。

請回答第 6 版第 7 節五個問題，把「進 A2 前必須修」與「可正式列為後續、不阻擋 A2」分開列。最後一行明確寫「A1 遺留判定：可進入 A2」或「A1 遺留判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。