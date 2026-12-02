你是資深台股資料工程與前端審查員。請以「唯讀」方式審查目前分支相對 origin/main 的改動（`git diff origin/main...HEAD`），重點檔案：official_pack.py、finmind_data.py、stock_universe.py、app.py、realtime.py、indicators.py、data_fetcher.py、health.py、templates/dashboard.html。請不要開啟 members.py。全部用繁體中文。

本 PR 內容：個股研究資料完整度（全上市櫃掛牌總表、銀行淨收益、新聞逐日、董監、上櫃外資）、FinMind 失敗時「官方自動補位」(official_pack.py)、第三方審查修正（日期對齊：加權指數卡、排行榜與漲跌家數不跨日、個股頁頁首以官方較新日行情更新、昨收同日基準、一年報酬基準日、研究摘要、評分同步、搜尋 Enter）、個人設定（漲跌配色）、圖表修正。

鐵律：缺值留空不可編造；舊資料不可當最新；選股策略（scanner、fund_score、shadow、_fetch_twii 的數值）不得被改變；只用官方或權威來源。

請找出：
1. 任何會「間接改變策略或掃描輸入」的路徑（特別是 indicators.interpret 文字、realtime limit 佔位值改 None、get_market_breadth 回傳改變、_fetch_twii 多加 date、stock_universe 掛牌總表）。
2. official_pack 的單位、口徑、欄位對照錯誤；把舊資料當新資料的情形；快取或例外處理錯誤。
3. 前端可能的執行錯誤（undefined 變數、作用域、括號）、在資料缺漏時顯示 0／NaN／誤導文字的地方。
4. 日期對齊修正（v4oIndex、api_market_rankings、get_market_breadth、api_instrument latest_official_bar、v5Render prev）是否正確且不會在其他情境（盤中、假日、上市上櫃同日）出錯。
每項附檔名:行號、嚴重度（高／中／低）、修正建議；沒問題的明說「已檢查無誤」。最後給「可否合併」的結論。
