**第 16 輪程式與規劃第 20 版需修正後再審，暫不送使用者核准階段 0。** 第 15 輪的兩項停送順序修正已落實。子程序也已收到絕對截止時刻，但 TCP、TLS 與實際送出仍有截止缺口，暫存檔的存在性檢查也可能掩蓋讀取失敗。本輪採唯讀審查，185 項全過採用你提供的結果，未重跑測試或發送探測請求。

### 第 15 輪意見核對

| 項目 | 判定 |
|---|---|
| 1. 監看退出後先讀暫存檔 | **原路徑已修正。** `_monitor()` 只依管道判定，`attempt_once()` 先寫入已知停送原因，再進入暫存檔判讀。測試 71 用實際 `open()` 失敗驗證 403 已先落盤，以及無已知原因時寫入 `record_read_failed` 並保留 `in_flight`。規劃 §3.3 的兩處流程已對齊。暫存檔檢查另有下述缺口。[監看](research/pipeline/f27_probe.py#L503) · [結案順序](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:789) · [測試 71](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1114) |
| 2. 期限分支遺失已知停送原因 | **已處理。** 期限分支優先記錄 `stop` 並保留 `in_flight`。測試 72 驗證已知 403、無法在期限內確認退出時只扣一次額度，且下次拒送。[期限分支](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:783) · [測試 72](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1152) |
| 3. 子程序缺少絕對截止 | **部分處理。** 三段 `GO`、有限值驗證、三處檢查及 `ERR deadline` 分類已接通。測試 73、74 覆蓋新增路徑的一部分，仍不足以證明 §3.1「截止後不得啟動新的網路步驟」。[放行](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:767) · [子程序](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:130) · [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) |

### 阻擋核准的缺口

1. **截止後仍可啟動下一個 TCP 連線或 TLS 握手。** 假設解析在第 55 秒前返回，第一個 TCP 位址在第 60 秒後失敗，而主程序尚未獲得排程。`socket.create_connection()` 可接著嘗試第二個位址，過程不會再經過 `getaddrinfo()` 的截止檢查。同樣地，TCP 若跨過截止才成功，`HTTPSConnection.connect()` 會直接啟動 TLS 握手。GET 的檢查也位於 `endheaders()` 之前，若子程序在檢查通過後被暫停，恢復時仍會繼續送出。應在每個 TCP 候選、TLS 握手與實際送出入口檢查剩餘時間，並以剩餘預算限制阻塞 I/O。若保留硬截止承諾，還需有能約束已進入送出路徑的機制，並在規劃與測試中明確界定保證的邊界。[子程序連線與送出](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:159) · [Python `socket.create_connection`](https://docs.python.org/3/library/socket.html#socket.create_connection) · [CPython `HTTPSConnection.connect`](https://raw.githubusercontent.com/python/cpython/3.14/Lib/http/client.py) · [Python TLS 握手](https://docs.python.org/3/library/ssl.html#ssl.SSLContext.wrap_socket)

2. **暫存檔檢查失敗仍可能被當成檔案不存在，繼而重試或結案。** `_file_stop()` 和 `_classify()` 使用 `os.path.exists()`，所以 `stat()` 因權限無法確認時，可能直接跳過讀檔。例如 DNS 失敗後，`error.json` 的存在性檢查若回傳 `False`，分類仍可走 `io_error` 並重試，未依 §3.3 寫入 `record_read_failed`。另有一條可直接從程式確認的差異，存證階段才讀 `tls.json`、`dns_calls.log`，也再次讀 `error.json`。這些讀取若拋例外，會封存並保留 `in_flight`，但無已知原因時記為 `record_write_failed`。應將暫存檔存在性確認及讀取統一納入讀取失敗分支，並重用已讀結果。[嚴格存在性檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:74) · [暫存檔判讀](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:548) · [存證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:810) · [Python `os.path.exists`](https://docs.python.org/3/library/os.path.html#os.path.exists)

正常 CLI 路徑下，未發現可突破**帳本計數**的合計 6 次、各子額度或同一請求目標 2 次的路徑。每次放行前已有持久化保留，重試會重新通過額度檢查。若規劃的「6 次連線嘗試」也限制逐位址的 TCP `connect()` 次數，現行多位址回退可在一筆額度內啟動多次 TCP 連線，需明定計數單位。白名單方面，主程序檢查 HTTPS、精確主機與 443，正式子程序固定使用 `www.twse.com.tw:443` 並驗證 TLS 主機名，3xx 不跟隨。未見正常 CLI 路徑繞過主機白名單。[網址檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:89) · [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:601) · [扣額與保留](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:738) · [正式連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:89) · [Python 多位址連線行為](https://docs.python.org/3/library/socket.html#socket.create_connection)

### 驗收缺項

- **測試 73** 的 DNS 案例只斷言零 HTTP 請求與 `error.kind == "deadline"`。即使移除 `after_dns` 檢查，程式仍可能先建立 TCP 連線，再由 `before_send` 擋住 GET，而測試照樣通過。應直接斷言 TCP 連線次數與 `error.step`，並補上截止前開始 DNS、截止後嘗試下一個 TCP 位址、TCP 跨截止後進入 TLS，以及檢查通過後延遲實際送出的案例。[測試 73](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1175)
- **測試 71** 應補 `stat()` 失敗與只有存證階段讀取失敗的案例，驗證停止原因、保留 `in_flight` 和後續零請求。**測試 6** 的診斷有助追查偶發失敗，這次通過仍無法判定先前走了哪條分支。應另以確定性注入覆蓋「無已知停送原因、期限內未確認退出」，斷言只扣一次、保留 `in_flight`、不重試且下次拒送。測試 72 已覆蓋有已知 403 的情形。[測試 71、72](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1114) · [測試 6](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:242)

F27 程式判定：需修正後再審