**第 15 輪程式與第 19 版規劃需修正後再審，暫不送使用者核准階段 0。** 第 14 輪的三項修正已進入對應程式路徑，但監看階段仍有暫存檔讀取、已知停送原因保存及總期限的缺口。本輪為唯讀靜態審查。174 項全過採用你提供的結果，未重新執行測試或發送探測請求。

## 第 14 輪意見核對

| 項目 | 判定 |
|---|---|
| 1. 先寫已知停送原因，再讀暫存檔或存證 | **部分處理。** `_classify()` 前先寫監看傳回的停送原因。分類讀檔例外會停送並保留 `in_flight`，連敗及總額度也已移到存證前判定。監看器本身仍會提前讀取 `error.json`，且超過期限的分支會捨棄監看器已取得的原因。 [監看器](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:519) · [結案流程](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:772) |
| 2. `ERR io` 後錯誤紀錄寫不成仍須停送 | **已處理。** 一般錯誤及 TLS 驗證錯誤分支都會補送 `ERR local_write`，分類會在多則 `ERR` 中優先採用它。測試 68 同時驗證寫入失敗只扣一次額度，以及寫入成功可重試一次。 [子程序錯誤處理](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:211) · [分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:551) · [測試 68](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1054) |
| 3. 第一次停止紀錄寫入失敗即不得結案 | **已處理。** `_finish_entry()` 採用傳入的第一次 `trip()` 結果，失敗清單非空即保留該筆。測試 69 核對帳本和全域未結案檔，並驗證下次拒送。 [結案判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:643) · [測試 69](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1069) |

## 核准前須修正

1. **把 `error.json` 納入統一的暫存檔讀取與封存流程。** `_monitor()` 在子程序退出後仍先開啟並解析 `error.json`，即使已從管道判定 `http_403`，也要等這段讀取回來才會寫停止紀錄。若讀取卡住，已知的停送原因就尚未落盤。若讀取只暫時失敗，監看器會吞下例外，後續分類讀取成功時仍可能結案，違反 §3.3 所定的讀取失敗即保留 `in_flight`。測試 67 替換整個 `_classify()`，因此看不到這條較早的讀檔路徑。另請把 §3.3「帳本與鎖」的流程順序與「結案順序」對齊。 [提前讀檔](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:523) · [測試 67](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1036) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:39)

2. **期限分支須同時保留已知停送原因及退出確認結果。** `_monitor()` 到達期限時會呼叫 `take_head()`，因此可能回傳已知的 `http_403` 或 `block_page`。但 `attempt_once()` 在檢查 `stop` 前，會先因 `exited=False` 寫入 `child_not_exited_in_time` 並離開。這條路徑會封存且不重試，但會遺失已知原因。請以確定性的測試覆蓋「已收到 403，但期限內無法確認退出」，核對停止紀錄、`in_flight` 和下次拒送。 [期限分支](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:518) · [停止紀錄分支](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:772)

3. **60 秒總期限目前依賴主程序及時獲得排程。** 子程序只取得最早解析時刻及 socket 逾時，沒有收到本次嘗試的絕對截止時刻。如果主程序在截止前未獲排程，而子程序仍在執行，DNS 返回後仍可繼續連線及送出 GET。主程序恢復後會封存，但無法追回已發出的請求。這是依程式控制流程推導出的超時後送出路徑，與這次 DNS 偶發失敗的成因尚無法連結。若保留 §3.1 的硬期限承諾，需補上子程序的截止防線及相應測試，並區分「截止後不得啟動新的網路步驟」與「期限內已確認程序退出」。 [子程序連線與送出](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:128) · [主程序期限控制](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:518) · [規劃 §3.1](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22)

## 額度、白名單與 DNS 偶發失敗

- **額度與白名單。** 在正常 CLI 及控制檔由工具維護的前提下，未發現超過總額度 6 次、類別額度或同一請求目標 2 次的路徑。每次嘗試與重試都經同一閘門，且帳本與全域保留均先於 `GO` 寫入。主程序檢查 HTTPS、精確主機與連接埠，正式子程序固定連至 `www.twse.com.tw:443`，也沒有跟隨重新導向的路徑。上述期限缺口可能在**已扣額度的那一次**發出逾時請求。 [額度閘門](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:591) · [保留與放行](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:728) · [網址檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:86) · [正式連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:85)
- **測試 6 的現象與保守停送相容，根因仍未確認。** 測試在 2.5 秒呼叫 terminate、2.8 秒呼叫 kill、3.0 秒要求確認退出。如果任一次嘗試到了 3.0 秒仍未確認退出，程式會以 `child_not_exited_in_time` 封存，且該筆不產生 `req_*.json`。因此只看到一筆存證，也可能是**第二次已扣額度但未結案**。須以帳本和全域未結案檔區分。Python 在 Windows 上的 `kill()` 和 `terminate()` 使用同一個終止機制，Microsoft 說明該呼叫是非同步，待處理 I/O 仍須完成或取消。這支持時序敏感的解釋，但目前的紀錄不足以判定實際走的是哪一條分支，也沒有顯示超額或封存後仍重試。 [測試參數](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:135) · [測試 6](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:242) · [Python subprocess](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.kill) · [Microsoft TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)
- **驗收仍缺期限邊界的驗證。** 測試 65、66、68–70 已補到本輪申報的案例，測試 67 則須再注入監看階段的實際讀檔失敗。DNS 測試應分別驗證「期限內確認退出後可重試一次」與「未及確認退出即封存」，並逐筆記錄扣額、退出確認、停止原因及 HTTP 次數。後一情境應驗證保留 `in_flight`、當次停止及下次拒送。單獨四次通過與整套一次 174 項通過，都未驗證原先偶發失敗實際走過的路徑。 [測試 6](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:242) · [測試 65–70](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1003)

F27 程式判定：需修正後再審