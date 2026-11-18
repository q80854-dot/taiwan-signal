**規劃第 32 版與程式第 28 輪暫不可送使用者核准階段 0。** 第 27 輪的兩項阻擋案例已修正。本輪另發現一條路徑會讓應立即停送的 `403`／`429` 被當成可重試的 I/O 錯誤。

## 第 27 輪修正查核

- **兩項阻擋案例均已修正。** `Content-Length` 只去除 SP／HTAB，`0\xa0` 會被拒絕。子程序也會在交付 `RESP`／`HEAD` 前拒絕 TE 與 CL 並存，以及解析後欄值並非恰為單一 `chunked` 的 TE。這些情形會回報 `ERR http_parse`，由主程序以 `response_unparsable` 封存停送。測試 92 分別檢查兩道 TE 條件，並驗證只扣一次、下次拒送與合法分塊解碼。**雙方印證**。[RFC 9110 §5.6.3](https://www.rfc-editor.org/rfc/rfc9110.html#section-5.6.3) · [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) · [CPython 回應解析原始碼](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L333-L372) · [測試 92](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1585)
- **測試 85 的調整符合攔截順序。** 整合測試驗證子程序先以 `response_unparsable` 停送且只扣一次，獨立單元測試保留主程序 `head_stop()` 對 `gzip, chunked` 的 `unexpected_transfer_encoding` 驗證。**僅官方**（CPython 的解碼條件，專案分類則依本機程式與測試）。[CPython TE 判讀原始碼](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L333-L345) · [測試 85](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1533)

## 本輪意見

1. **【阻擋】`Content-Length` 整數轉換失敗會掩蓋必須停送的狀態。** 以預設整數轉換上限的 CPython 為例，`403` 回應附上 4,301 位 ASCII 十進位數字的 `Content-Length`。`http.client` 捕捉轉換的 `ValueError` 後仍會回傳回應。子程序的 `[0-9]+` 驗證通過，隨後在交付標頭前再次呼叫 `int()`，這次落入 `ERR io`。主程序因此收不到 `403`，會判為可重試的 `io_error`，在尚有重試額度時可再送一次。請讓長度轉換失敗走 `ERR http_parse` 或其他明確停送路徑，並補測只扣一次、封存及下次拒送。**雙方印證**。[RFC 9110 §8.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.6) · [Python 整數字串轉換上限](https://docs.python.org/3.14/library/stdtypes.html#integer-string-conversion-length-limitation) · [CPython 長度解析](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L347-L365) · [子程序轉換](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:325) · [主程序分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:659)
2. **【不阻擋】驗證後的重複長度已用於短讀判定，本文定界仍未實作。** `Content-Length: 5, 5` 只收到 3 位元組時，測試 92 已確認會標為部分回應。但對同一欄值，CPython 仍把 `resp.length` 留為 `None`，而子程序的 `read1()` 仍只受讀取上限約束。如果收到超過 5 位元組後連線關閉，在未觸發其他條件時，額外位元組可隨本文一起存成完整回應。這與 §3.1 承諾將驗證後的長度用於本文定界有落差，也留下上一輪採證完整性意見的一部分。請以驗證後長度定界，保留 HTTP 無本文狀態的規則，並補一個超過宣告長度的案例。**雙方印證**。[RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) · [CPython `read1()`](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L636-L653) · [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:23) · [子程序本文讀取](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:355)

本輪僅做唯讀靜態審查。251 項連跑三次全過及反向驗證採用你提供的紀錄，未重跑。最終判定只依第 1 項阻擋。

F27 程式判定：需修正後再審