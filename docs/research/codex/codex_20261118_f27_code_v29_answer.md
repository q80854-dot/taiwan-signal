**第 28 輪阻擋已解決。第 33 版規劃與第 29 輪程式可送使用者核准階段 0。** 本輪有兩項【不阻擋】意見，均涉及本文定界與測試 93 的驗收範圍。

## 第 28 輪阻擋複核

`403` 帶 4,301 位數的 `Content-Length` 會在交付標頭前被 `[0-9]{1,15}` 擋下。轉換時若發生 `ValueError`，也會轉成 `HTTPException`。兩條路徑都通往 `ERR http_parse`，由主程序判為 `response_unparsable` 並寫入停送紀錄。測試 93 檢查只扣 1 次及下次拒送。15 位是本案的保守接受上限，規劃 §3.1 與對照表第 45 項均有記載。**雙方印證**。[RFC 9110 §8.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.6) · [Python 整數字串轉換限制](https://docs.python.org/3.14/library/stdtypes.html#integer-string-conversion-length-limitation) · [子程序驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:322) · [主程序分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:659) · [測試 93](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1610)

## 本輪意見

**【阻擋】無。**

1. **【不阻擋】單值 `Content-Length` 案例無法驗證 `over_length`。** CPython 的 `read1()` 會依剩餘長度裁切，讀滿後關閉回應串流。因此單值 `Content-Length: 5` 即使線上送了 8 位元組，F27 的超長分支也看不到第 6 個位元組。測試 93 只要求保存 `abcde` 且結果為部分回應，其他讀取失敗也能滿足該斷言。建議把單值案例定位為「只保存宣告長度」，並讓 `5, 5` 案例直接驗證 `done.json` 的 `over_length=true` 與 `short_read=true`。規劃亦宜明確說明超長標記適用於 F27 實際讀到額外位元組時。RFC 允許客戶端丟棄完整最終回應之後的額外資料。**雙方印證**。[RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) · [CPython `read1()`](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L636-L653) · [測試斷言](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1619)
2. **【不阻擋】封鎖標記分支可能保存超過宣告長度的 1 個位元組。** 讀取迴圈先比對封鎖標記，再判斷是否超過 `lim`。若 `5, 5` 這類回應的探測位元組剛好補齊封鎖標記，程式會先回報 `BLOCK`，但該分支仍以 `cap` 裁切，可能把第 6 個位元組存入本文，並留下 `over_length=false`。停送仍會觸發。建議維持先回報 `BLOCK`，兩個分支共用 `lim` 裁切與超長記錄。**雙方印證**。[RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) · [CPython 長度解析](https://github.com/python/cpython/blob/3.14/Lib/http/client.py#L347-L365) · [本文讀取分支](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:362)

本輪採唯讀靜態審查。三次各 255 項全過及反向驗證結果採用你提供的紀錄，未重跑測試或發出探測請求。

F27 程式判定：可執行（待使用者核准）