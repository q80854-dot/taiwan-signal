你是資深台股資料工程審查員。這是第 2 輪複查，請以「唯讀」方式檢查目前未提交的改動是否已正確處理你第 1 輪的意見（docs/research/codex/codex_20261202_data_completeness_answer.md）。全部用繁體中文。

本輪的處理方式（請逐條驗證是否真的做到、有無新問題）：
1. 董監持股（company_info._build_board_holding_map）：只取每家公司最新資料年月；同名同值算一次、同名不同值→持股留空；任一合格列持股缺值→持股與比率留空；設質缺值→設質比率留空；官方 0 照實。
2. company_info._cached 部分市場失敗：只保留「失敗市場」的舊列並標 stale，成功市場的新表整批替換，fetched_at 不更新成現在；董監/外資/公司概況的列帶 market 欄位。
3. 策略輸入不變：fetch_margin_short_map() 恢復原行為（上櫃只打一次、照原本快取），新增 fetch_margin_short_map_display() 給個股頁；fetch_profitability_quality_map()（上市、掃描用）恢復原本逐一抓、不重試；上櫃改為獨立的 fetch_profitability_quality_map_otc()，只在 include_otc=True 時使用；ETN 日 K 改為 data_fetcher.display_ohlcv_from_finmind()，不寫入共用 ohlcv 表，且只在 info 存在時呼叫。
4. 新聞：recent_news 回傳 complete/partial，只有全部日期查成功（或湊滿）且非 stale、非額度提早停止才 complete；前端只有 complete 才說「沒有相關新聞」；finmind.news lookback 上限改為 7，partial 只快取 2 分鐘。fm_get 遇到 HTTP 200 但不是 FinMind JSON 改為失敗。
5. Revenue=0 不當缺值；比率只在分母>0 時算；近四季 EPS 必須連續四季。
6. 冷門 ETF/ETN 搜尋：stock_universe 新增「掛牌名冊」（最近 45 天出現過的標的，存 DB meta），screen_universe 單純搜尋時補上今天沒成交的標的；get_stock_info_any 預設不回名冊（include_inactive=True 才回，只有個股頁與報告使用），避免舊價被 challenger 等當成今天的價。
7. 前端：v5 財務分頁 null 不再顯示 0；外資卡依來源標示；網路提示時間改用畫面實際套用時間、fetchState 加請求序號。

請找出：仍未修好的項目、新引入的錯誤、任何仍會間接改變 scanner/fund_score/shadow 輸入的路徑、任何「舊資料當成新資料」或「缺值變成 0」的路徑。每項附檔名:行號、嚴重度與修正建議；確認無誤的請明說。
