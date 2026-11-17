你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。

A1 PIT 規則已進入第 5 版：docs/research/PIT_FIELD_RULES_DRAFT_20261117.md（最新 commit）。你前兩輪的審查原文在 docs/research/codex/codex_20261117_a1_v1_answer.md 與 codex_20261117_a1_v2_answer.md、codex_20261117_a1_v3_answer.md、codex_20261117_a1_v4_answer.md。可用 git diff HEAD~1 -- docs/research/PIT_FIELD_RULES_DRAFT_20261117.md 對照第 4 版。第 4 版新增的語義實證腳本與輸出在 docs/research/codex/a1_v4_semantics_evidence.md。

請：
1. 逐條確認你第 4 輪列出的「結案前必須修」四項（你曾註明降級即可消除矛盾）是否已處理（已處理／部分處理／未處理）。
2. 檢查第 4 節標為「候選」的每一組欄位：是否仍有語義不明、修正可能性高、或不該列入條件式候選者；若有，指名欄位與理由。
3. 確認第 5 節是否已明確不構成訓練資料、模型訓練或回測的許可。
4. 若仍有問題，請只列出「結案前必須修」的項目，並把「可留到後續 A2 以後處理」的建議分開列。
5. 最後一行明確寫「A1 判定：可結案」或「A1 判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測。
