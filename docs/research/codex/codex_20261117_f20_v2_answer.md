# Codex 審查回覆：F20 第 2 版（2026-11-17，codex exec 唯讀直接呼叫）

> 提問全文見 codex_20261117_f20_v2_prompt.md。以下為 Codex 最後回覆原文。

逐項審查結果：

1. **建置相依程式追溯：已處理。** 新 build `20261117T114137Z_c48e` 的 manifest 記錄五個本地相依程式之 SHA-256、最後 commit 與未提交狀態；五檔雜湊均與目前檔案相符。A2 報告也已指向新 build。

2. **FinMind 輸入證據：已補上。** A1 程式記錄實際讀取檔案的路徑、大小與 SHA-256，報告引用 6,375 檔清單及彙總雜湊；清單檔存在。本輪未逐檔重算原始資料雜湊。

3. **結論與驗證範圍措辭：尚未完整處理。** A1 全量報告已修正，但 [A2 報告第 260 行](C:/Users/user/Documents/taiwan-signal/docs/research/A2_VERIFICATION_REPORT_20261117.md:260) 仍斷言差異日「不屬於上櫃觀測」及欄位「不可用」。其產生程式 [第 189 行](C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master_report.py:189) 仍以市場期末而非 `last_seen` 截止，第 198 行也保留舊措辭，重產仍會帶回問題。

**必修：** 修正 A2 報告產生程式及第 8 節，或明確撤回該節、改引用修正後的 A1 全量報告，避免兩份有效報告留下矛盾結論。

本輪只讀，未修改檔案或連網；不放行模型訓練或回測。

F20 判定：需修正後再審