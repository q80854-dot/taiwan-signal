你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料 下的資料檔來核對。

背景：A1 PIT 規則已結案（docs/research/PIT_FIELD_RULES_DRAFT_20261117.md、docs/research/codex/codex_20261117_a1_v5_answer.md）。依你的判定（docs/research/DATA_GAP_REGISTER_20261117.md 第 7 節），下一項是 A2 歷史證券母檔，結案標準：日期有效的證券狀態表，至少涵蓋代號、上市櫃／興櫃狀態、起訖、下市／轉板、停復牌來源；未涵蓋者明確排除。

請審 docs/research/A2_SECURITY_MASTER_DESIGN_20261117.md（最新 commit），回答第 6 節五個問題。請把「實作前必須修」與「可留到實作後驗證報告」分開列。最後一行明確寫「A2 設計判定：可進入實作」或「A2 設計判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。