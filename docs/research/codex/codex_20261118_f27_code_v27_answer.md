**規劃第 31 版與程式第 27 輪暫不可送使用者核准階段 0。** 靜態審查確認目前帳號的舊狀態檢查已補上，但有兩條 HTTP 回應處理路徑仍可能在 §3.1 要求停送時觸發重試。

## 第 26 輪兩項阻擋的處理

- **舊位置狀態遺失：本次切換範圍內已解決。** 正式 `Config` 取得目前帳號的 LocalAppData，`approve()` 和 `_gate()` 都檢查三個舊位置。發現舊狀態或無法確認時，核准拒絕，送出入口也會拒絕並嘗試封存停送。我唯讀核對了本帳號的三個指定位置，均未見 F27 狀態，與 §3.3 的切換驗收記載相符。執行期檢查範圍是目前帳號。若曾由其他帳號執行舊版，仍須以切換驗收確認該帳號的舊狀態，因為 LocalAppData 是每帳號各自的目錄。**僅官方**。[Microsoft Known Folder 說明](https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid) · [舊狀態檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:687) · [核准入口](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:1044)
- **無效 `Content-Length` 觸發重試：原兩個案例已修正，整項仍未解決。** `abc` 和互相矛盾的 `5`、`7` 現在會在交付標頭前進入 `ERR http_parse`，由主程式歸類為 `response_unparsable` 並停送。第 90 項覆蓋這兩例。新驗證的空白處理仍會放過部分無效欄值。**雙方印證**。[RFC 9112 §6.3](https://datatracker.ietf.org/doc/html/rfc9112#section-6.3) · [CPython 回應長度解析](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L333-L365) · [子程序驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:313)

## 本輪意見

1. **【阻擋】`Content-Length` 驗證會先移除 HTTP 不允許的空白。** 子程序用無參數的 `str.strip()` 正規化欄值。沒有 `Transfer-Encoding` 時，`503` 的 `Content-Length` 若為 ASCII `0` 後接位元組 `0xA0`，CPython 會以 Latin-1 將該位元組解為不換行空白，`strip()` 再將它去掉，讓欄值通過 `[0-9]+`。HTTP 的可選空白只允許 SP 和 HTAB，因此該回應應進入 `response_unparsable`，實際程式路徑卻可交付 `HEAD` 並以 `http_5xx` 重試。請將去空白限定為 `.strip(" \t")`，並補測只扣一次、持久封存和下次拒送。**雙方印證**。[RFC 9110 §5.6.3](https://datatracker.ietf.org/doc/html/rfc9110#section-5.6.3) · [RFC 9112 §6.3](https://datatracker.ietf.org/doc/html/rfc9112#section-6.3) · [Python `str.strip()`](https://docs.python.org/3/library/stdtypes.html#str.strip) · [子程序驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:316)
2. **【阻擋】主、子程序對 `Transfer-Encoding` 的判讀不一致，可能漏掉封鎖頁標記。** 以 `503` 回應、`Transfer-Encoding: chunked` 值尾端帶一個 SP、同時附 `Content-Length: 0` 為例，主程式去掉尾端空白後接受 `chunked`，CPython 卻直接比較原欄值，未啟用 chunked 解碼，轉而採用長度 0。即使實際 chunked 本文含封鎖頁標記，子程序也可能把本文視為空，主程式隨後以 `http_5xx` 重試。RFC 9112 規定兩欄並存時以 `Transfer-Encoding` 為準，並建議將並存視為錯誤。請在交付 `HEAD` 前拒絕兩欄並存，並確認主程式允許的 `chunked` 值確實會啟用子程序的解碼。**雙方印證**。[RFC 9112 §6.3](https://datatracker.ietf.org/doc/html/rfc9112#section-6.3) · [CPython 回應定界](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L338-L365) · [主程式標頭判斷](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:499)
3. **【不阻擋】驗證接受的相同重複長度，未一致用於本文完整性檢查。** 比方說 `Content-Length: 5, 5` 通過新驗證，但 CPython 對整串做整數轉換會失敗，子程序後段的 `isdigit()` 也會失敗。若 `200` 回應只送三個位元組就關閉連線，可能被記成完整。請將驗證後的單一長度一致用於定界和短讀檢查，並補上截短本文案例。這一項影響採證完整性，依指定分級列為不阻擋。**雙方印證**。[RFC 9112 §6.3](https://datatracker.ietf.org/doc/html/rfc9112#section-6.3) · [CPython 長度處理](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L347-L372) · [子程序短讀判斷](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:371)

§3.1、§3.3 與對照表第 43 項已記載本輪兩項修正。待兩項阻擋修正後，應同步更新 §3.1 與第 43 項的驗收描述再送審。本輪只做唯讀查核。240 項與反向驗證結果採用你提供的紀錄，未重跑測試。

F27 程式判定：需修正後再審