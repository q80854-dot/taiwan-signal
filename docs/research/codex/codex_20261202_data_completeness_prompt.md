你是資深台股資料工程審查員。請以「唯讀」方式審查本 repo 目前「未提交」的改動（git diff，主要檔案：finmind_data.py、finmind.py、company_info.py、fundamentals.py、data_fetcher.py、app.py、reports.py、templates/dashboard.html、tests/test_data_completeness_1202.py）。全部用繁體中文回答。

背景：使用者回報「冷門股資料比熱門股少很多（安泰銀 2849 vs 中信金 2891）、冷門 ETF 找不到」。本次修正：
1. FinMind 銀行業財報沒有 Revenue → 以 NetInterestIncome+NetNonInterestIncome 當淨收益（已實測 2891/5880 的 Revenue 與兩者相加完全相等），不再整季丟掉。
2. FinMind TaiwanStockNews 一次只回 start_date 當天 → 改從今天逐日往回最多 7 天；單日資料集不做月初對齊。
3. 董監持股：官方 t187ap11 為逐人明細 → 職稱為 董事長/副董事長/常務董事/董事/獨立董事/監察人「本人」者加總，除以公司概況已發行普通股數。
4. 上櫃外資持股新增 tpex_3insti_qfii；上櫃融資融券重試＋部分失敗不快取整段；上櫃獲利品質（TPEx 同格式損益表）只給顯示用（include_otc=True），掃描/評分維持只看上市（策略不變）。
5. ETF/ETN 的估值/月營收/財報標 na、不查詢。
6. 搜尋找不到時查興櫃名單給提示；Yahoo 沒有的 ETN 用 FinMind 日行情補 K 線。

鐵律：缺資料必須是 NULL，不可編造；過期資料不可當成最新；策略行為（scanner、fund_score、shadow）不得改變，除非使用者核准。

請逐項找出：
(a) 正確性錯誤（例如計算公式、單位、民國年轉換、重複計算、職稱漏列或誤列、快取鍵、競態、例外吞掉導致顯示錯誤）；
(b) 是否有任何路徑會「間接」改變策略/掃描結果（例如 fetch_margin_short_map 的部分失敗沿用舊值是否影響 scanner；fetch_profitability_quality_map 合併上櫃後 profitability_quality_fetch_ok 或其他呼叫者行為是否改變）；
(c) FinMind 額度風險（新聞逐日查詢、ETN 補 K 線）；
(d) 前端顯示是否可能出現誤導（例如董監比率在缺發行股數時、銀行毛利率「—」、ETF 區塊隱藏）；
(e) 測試是否有漏洞。
每項請附檔名:行號、嚴重度（高/中/低）、具體修正建議。沒有問題的項目請明說「已檢查無誤」。
