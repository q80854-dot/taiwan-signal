第 4 輪剩餘問題已解決；本次靜態審查未發現此修正新引入、足以阻止執行的問題。

- [datagov_guard.py:287](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:287)：每段解壓前保存狀態，該段拋出 `zlib.error` 時從副本逐位元組重播，可保留短 gzip 在 CRC 驗證失敗前已解出的拒絕內容。原失敗呼叫未完成 `out +=`，因此重播不會重複加入內容。
- 重播持續限制解壓輸出量，超限即停止，回傳部分裁切至 5,242,880 位元組；仍回傳解壓失敗，不會將損壞資料當成成功。
- [_partial_text():324](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:324) 共用修正後的解壓函式；[補測:231](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/datagov_stage1a_check.py:231) 涵蓋短 gzip CRC 損壞，以及同一資料搭配 HTTP 內文不完整，並分別檢查拒絕內容成為停止原因。

本次僅讀取本機檔案，未連網、未修改檔案、未執行程式或測試。「185 項全過」為你提供的結果，本次未重新驗證。

F24C 階段 1a 程式判定：可執行