你是嚴格的程式審查員。用繁體中文回答。不要開啟 members.py（含隱私資料）。
請只審查 `git diff 5da668e..HEAD`（針對 docs/research/codex/codex_20261202_pr285_r2_answer.md 的修正）。
逐條核對 r2 表格中的「高」項目是否已修好、修法有沒有新 bug；確認 scanner、shadow、fund_score、config、大盤多空判斷（_twse_index_daily_ohlc／regime）、掃描用 fm_get 呼叫的行為與 origin/main 相同（鐵律：策略輸入不可變，config_hash 維持 f233cd85a876）。
特別檢查：finmind_data 的 contextvars 研究情境（research_call）在 ThreadPoolExecutor 中是否正確傳遞、會不會漏套或誤套到掃描呼叫；
data_fetcher.twse_index_history 補抓缺月與短快取；前端 v3MonthsBack、斷線繪圖、v5Inst 合計、header_official。
格式：表格（嚴重度｜file:line｜問題｜建議），最後給「可否合併」結論；中低嚴重度若屬既有問題、非本 PR 引入，請標明「可列後續」。
