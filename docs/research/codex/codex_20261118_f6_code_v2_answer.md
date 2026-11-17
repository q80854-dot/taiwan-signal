**判定：第 1 輪的輸出與追溯問題大多已補上，但抽樣核對仍不足以支持 D10 驗收，需修正後再審。** 本次依要求只讀本機，未執行測試或建置；68 項全過採用題述，未自行驗證。

需要修正的問題：

1. **抽樣核對可能在證據不完整時通過。** [price_check.py](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:363) 的 V／E 核對只逐筆檢查輸出的 `official_rows`；空陣列不會進入迴圈，也沒有失敗檢查。E3 只要求至少一列，沒有從原表重新搜尋並比對「全部同鍵列」，因此漏掉第二、第三列仍可能通過。應獨立重建同鍵列集合並核對完整性。

2. **F2 與 U2 的核對沒有充分重現異常。** [F2](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:404) 只檢查 `reasons` 非空，並未核對原始異常值；而 `reasons` 也可能包含官方狀態等其他原因。[U2](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:380) 對雙檔衝突或雙檔失敗只確認兩檔存在，對 `header_mismatch`／`date_mismatch` 甚至直接接受記錄的狀態，沒有獨立核實具體原因。這些情況可能產生通過的核對紀錄，但沒有驗證分類所依據的事實。

3. **U3／U4 的 A2 證據核對不完整。** [U3](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:376) 重讀了兩市場代號，但未核對 A2 一致性；[U4](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:392) 核對了 `daily_view`，卻未重讀 `quote_observation` 或獨立計算兩側雜湊狀態。若重讀官方資料失敗，U4 還會略過該市場的出現與否檢查。這些都不足以驗證設計要求的衝突原因。

4. **抽中筆數與實際核對筆數沒有守恆檢查。** [verify_samples](/C:/Users/user/Documents/taiwan-signal/research/pipeline/price_check.py:335) 只處理在 reconciliation 中找到的抽樣列；若某筆未找到，結果會少一筆，但 `failed` 不會增加。應將未找到、重複或數量不符列為失敗，並讓建置進入 `blockers`。

已確認的改善包括完整輸出 v3 差異及不一致提示、面板逐欄 raw／state／num、壞 FinMind 檔的 `INCOMPLETE` 與 blocker、雙檔完整表內容比較、輸出 `fm_stock_id`，以及補記直接輸入雜湊。v3 不一致列為「須說明」而非程式失敗，是題述明確指定的處理方式；實際結果仍須逐類說明差異，不能視為設計原本要求的完全一致已達成。

建議補測以**故意破壞抽樣證據**為主：漏掉 E3 同鍵列、V／E 空證據、錯誤 F2 原因、偽造 U2 狀態、U3／U4 A2 或雜湊不一致，以及抽中列找不到；各例都應使核對失敗並進入 blocker。

F6 程式判定：需修正後再審