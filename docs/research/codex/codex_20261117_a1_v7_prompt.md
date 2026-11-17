你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。

你第 6 輪審查 A1 遺留修正，判定需修正後再審（docs/research/codex/codex_20261117_a1_v6_answer.md），列了四項「進 A2 前必須修正」。Claude 已修正：docs/research/PIT_FIELD_RULES_DRAFT_20261117.md、docs/research/DATA_GAP_REGISTER_20261117.md 第 8 節、docs/research/codex/a1_v6_fix_evidence.md（新增 E11 可重現掃描方法）。可用 git diff HEAD~1 對照。

請逐項確認四項是否已處理，檢查文件內是否還有同一欄位同一期間狀態矛盾之處。最後一行明確寫「A1 遺留判定：可進入 A2」或「A1 遺留判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。