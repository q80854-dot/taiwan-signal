第 4 版仍有 **1 點需修正**：間隔問題已解決，解壓失敗時的拒絕辨識尚未完整解決。

1. **GET 間隔：已解決。**  
   `_wait_send()` 不再更新基準；`on_sending()` 後再次等待，並在 `endheaders()` 完成後更新 `_last_send`。因此第一次紀錄耗時 5 秒，也不會使第二次 GET 過早送出。新增測試亦以 `endheaders()` 完成時刻檢查間隔，符合前輪要求。

2. **解壓失敗保留內容：部分解決，仍有中等問題。**  
   [datagov_guard.py:287](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:287) 的 `d.decompress(chunk, ...)` 若拋出 `zlib.error`，該次呼叫不會回傳已產生的內容，`out += ...` 也不會完成。因此例外處理只能保留**先前成功區塊**的輸出，無法保留發生錯誤之區塊內、錯誤位置之前的內容。

   具體案例：將包含 `Access denied` 的短 gzip **破壞 CRC trailer**，整個壓縮資料小於 `ZCHUNK=16384`。第一次解壓呼叫會在檢查 CRC 時拋錯，`out` 仍為空，最終以「狀態未知」停止，漏掉可解出的拒絕原因。這也影響共用此函式的 `_partial_text()`。

   現有 [損壞測試:228](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/datagov_stage1a_check.py:228) 使用約 40KB 隨機內容、在後段破壞，拒絕文字已由前面的成功區塊保留，因此未涵蓋上述情況。建議在錯誤時，從該區塊開始前的解壓器副本重播，以更細粒度取回錯誤前可解出的內容，並補上「短 gzip、CRC 錯誤、含拒絕文字」測試。

除此之外，本次未發現其他足以阻止執行的新問題。以上為本機靜態審查；未連網、未修改檔案、未執行程式或測試。「183 項全過」為你提供的結果，本次未重新驗證。

F24C 階段 1a 程式判定：需修正後再審