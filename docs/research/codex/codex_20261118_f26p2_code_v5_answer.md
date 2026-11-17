第 4 輪兩項意見均已正確處理。本輪唯讀審查未發現新引入的錯誤。

- **1125 驗收缺口已補上。** 1125 有唯一上市區段、無身分問題、無 ISIN 快照，且 E18 落在衝突窗口內。測試確認 `event_conflict == ["termination:E18"]`、`identity_reasons == []`，以及 2011-10-03 的逐列輸出為 `snapshot_absent`。依現有程式與測資推演，移除 ISIN 存在條件會讓失連區段數從 1 變成 2，因此統計斷言確實能抓到這項回歸。 [程式](/C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:416) · [測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:267)
- **欄名已與計數範圍一致。** `link_conflict_terminations_market_unknown` 對應 `market is None` 的終止事件分支，測試也已改讀新欄名並驗證事件數為 3。 [計數條件](/C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:349) · [輸出欄位](/C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:422)

136 項全過與突變測試結果採用你提供的紀錄。本輪未重跑會寫入暫存目錄的測試。

F26-P2 程式判定：可執行