第 1 輪必修大多已落實，但 **section 明確列舉仍未完成**，程式與報告 §7 不一致，尚不足以結案。

1. **必修：未知 section 仍會被確定分類。**  
   [isin_classify.py:34](C:/Users/user/Documents/taiwan-signal/research/pipeline/isin_classify.py:34) 只有股票、創新板、ETF、ETN 使用完全比對；特別股、權證、受益證券及 TDR 仍使用 `in s` 子字串判斷，且依順序先命中先回傳。依程式分支：
   - `未知特別股分組＋EPNRAR` 會得到「特別股／False／ok」。
   - `未知權證分組＋RWSCCA` 會得到「權證／False／ok」。
   - `ETF TDR＋EDSTAR` 會得到「存託憑證／False／ok」。

   以上均應依「未列即待確認」處理。請以本機官方快照實際標題建立完整名稱對照表；必要正規化後仍須完全比對，並同步修正報告 §1、§7。

2. **其他修正已在實作或提交中確認。**
   - ISIN 改用指定格式，涵蓋 KYG。
   - CFI 增加六碼大寫字母檢查，接受前綴收斂為指定集合。
   - 涵蓋輸出改成「快照同代號見於……」「未於所讀快照找到」，不再逕判轉板或下市。
   - CSV 明確輸出 `true／false／unknown`。
   - `load()` 回傳缺檔清單，摘要包含 `inputs_complete`。
   - `e6994e0` 已將 A2 同類問題登錄 F25，未擅自修改 A2。

   **CFI 檢核的精確範圍是「六碼格式＋前兩碼接受集」**，並非完整六碼合法編碼驗證；例如 `ESZZZZ` 仍會通過。報告應保持這項界線。

3. **測試有改善，但仍不足以支持結案。**  
   [測試檔](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/isin_classify_check.py:11) 已補 KYG、創新板、CFI 非法字元、跨類衝突、缺檔與 CSV；但缺少上述「未知標題含既有關鍵字」及混合標題反例，因而未攔住尚存必修。CSV 斷言也宜直接驗證各代表列分別為 `true／false／unknown`；目前僅確認值域合法且包含 `unknown`。

另有輸入完整性的界線：目前 `inputs_complete` 只代表三個 HTML 存在；manifest 缺失、日期缺失或空 HTML 仍可能顯示 `True`。建議明確命名或另列來源日期、解析有效性狀態，避免被解讀為證據完整。

本次為靜態審查；未重跑會建立暫存及輸出檔的作者測試，因此不將作者端全通過視為獨立驗證。898／77／2,970 的報告數字亦未獨立重算。全程未修改檔案、未連網、未碰正式部署；F22 持續暫停，未放行訓練或回測。

F24B 判定：需修正後再審