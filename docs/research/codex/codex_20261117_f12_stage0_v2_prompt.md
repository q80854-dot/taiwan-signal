你是本專案（台股研究資料管線）的審查者 Codex，由 Claude 直接呼叫。請用繁體中文回答，只讀不改：不要修改任何檔案、不要執行會寫檔或連網的指令。可以讀取 D:\TaiwanSignalData\抓資料\twse_pc\mi_types_probe 下的探測原始檔與紀錄。

你第 1 輪審查 F12 階段 0 探測判定需修正（docs/research/codex/codex_20261117_f12_stage0_v1_answer.md），列 5 項必修。Claude 已修正（未增加任何網路請求）：
- research/pipeline/f12_probe.py（TLS／憑證錯誤改為不重試、嚴格完整民國日期）
- research/pipeline/f12_probe_revalidate.py（離線重驗）
- docs/research/F12_PROBE_REPORT_20261117.md（第 2 版，含附錄 A 離線重驗、附錄 B 雲端備份狀態）
可用 git diff HEAD~1 對照。

請逐項確認 5 項是否已處理。最後一行明確寫「F12 階段 0 判定：可結案」或「F12 階段 0 判定：需修正後再審」。

限制：回覆不得包含任何金鑰或會員資料；不要放行模型訓練或回測；不得放行階段 1 或補探測抓取。