你是台灣股市研究資料庫的審查者，請以繁體中文回答。使用者授權「與 Codex 討論出結果即可決定」。鐵則：不繞過封鎖、研究 UA 固定、只用真實/官方權威資料、不碰正式網站部署、不放行模型訓練或回測。櫃買仍 F22 暫停，本案不碰 www.tpex.org.tw。

請審查 F24B（ISIN 官方分類實作，接 F12-c）：
- docs/research/F24B_ISIN_CLASSIFY_REPORT_20261117.md（第 1 版）
- research/pipeline/isin_classify.py
- research/pipeline/tests/isin_classify_check.py（作者端 30/30）
- 可讀 research/isin_raw/listed_tpex.html（cp950）核對；輸出在 TS_DATA/derived/isin_classify/<stamp>/（isin_classification.csv.gz、observed_tpex_unresolved.jsonl.gz、summary.json）。
- 背景：F24 第 2 版（已核准）、security_master.py 的 read_isin_types。

重點與數據：
- 以官方 section（中文大類）為主軸，CFICode 保留完整六碼交叉核對；空/衝突/未知一律「待確認」，不退回 4 碼猜測；分類≠可交易；快照(2026-11-14)非逐日。
- 上櫃快照：普通股 868、特別股 1、ETF 119、ETN 6、受益證券 4、權證 13051，無待確認。
- 觀測上櫃母體 4071：在櫃普通股 868、在櫃非普通股 126、現於上市(轉板)73、完全不在快照 3004。

請依報告第 6 節逐項判定，特別檢查：
1. section+CFI 交叉核對邏輯有無漏洞（例如 CFI 前綴集合、興櫃 section 空整批待確認是否恰當、創新板併入普通股是否正確）。
2. 轉板分流與「完全不在快照」的判讀是否正確、有無把歷史類型講過頭。
3. is_common 三態(True/False/None)與「不退回代號猜測」是否落實；測試是否足夠。
限制：不得修改檔案、不得連網。
最後一行請寫「F24B 判定：可結案」或「F24B 判定：需修正後再審」。
