**第 17 輪的兩項改善已落實，但規劃第 22 版仍少寫了一個截止邊界。建議補齊規劃與驗收後，再送使用者核准階段 0。** 本輪只做靜態審查與規格查證，未執行探測或測試。197 項通過採用你提供的結果。

### 第 17 輪意見核對

| 項目 | 第 18 輪判定 |
|---|---|
| 送出後跨過截止仍開始讀標頭 | 已處理。`endheaders()` 返回後，子程序在呼叫 `getresponse()` 前檢查截止並重算 socket timeout。測試 77 直接驗證兩次嘗試的 `getresponse()` 呼叫數皆為零。 [子程序](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:229) · [測試 77](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1239) |
| 讀完一段本文後跨過截止仍開始下一次讀取 | 已處理到 `read1()` 呼叫層。每次呼叫前都檢查截止並重算 timeout。測試 77 驗證每次嘗試只呼叫一次 `read1()`，並自行回報 `before_read`、`deadline_abort` 和 `partial`。主程序的停送判定仍優先，4xx、5xx 與封鎖頁維持各自的分類。 [本文迴圈](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:259) · [結果分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:587) |
| 55／58／60 秒的終止表述 | 修訂方向正確。55／58 秒是預定發出終止請求的時間，60 秒是退出確認期限。Windows 上 `kill()` 等同 `terminate()`，外部呼叫 `TerminateProcess` 屬非同步，Job 的 `KILL_ON_JOB_CLOSE` 在最後一個控制代碼關閉時觸發。**僅官方**。 [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [Python `Popen.kill()`](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.kill) · [Microsoft `TerminateProcess`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess) · [Microsoft Job Object](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-createjobobjectw) |

### 截止邊界仍需修正

1. **一次 `read1()` 內仍可能在截止後開始新的底層讀取。** CPython 3.14 對 `Transfer-Encoding: chunked` 會在同一次 `read1()` 內讀取分塊結尾、下一塊長度，再讀資料或 trailer。若呼叫在截止前通過檢查，分塊長度在截止後才讀完，同一次呼叫仍可能接著開始讀資料。§3.1 明列標頭解析內的多次底層讀取，本文只寫「單次讀取」，結尾又寫「截止後不得啟動新的網路步驟」。請在 §3.1 與對照表第 34 項明定保證適用於各次 `getresponse()`、`read1()` 的**入口檢查**，並明列分塊解析及 trailer 讀取的邊界。若階段 0 要求逐次底層讀取都受截止約束，就需要把檢查放到該層。**雙方印證**：IETF 定義分塊格式，CPython 原始碼確認實際讀取行為。 [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [對照表第 34 項](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:166) · [CPython `http.client`](https://raw.githubusercontent.com/python/cpython/3.14/Lib/http/client.py) · [IETF RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)
2. **「剩餘時間為上限」仍比程式實際行為強。** `_remain()` 至少回傳 1 毫秒，即使剩餘時間更短，或前一道檢查通過後時間已耗盡。socket timeout 也無法替一次包含多次底層讀取的 HTTP 呼叫提供共用的絕對截止。請同步修正 §3.1 和第 33 項的措辭，交代 1 毫秒下限及 timeout 的適用範圍。§3.1 開頭的「逾時即中止」和「終止請求與退出確認都在同一個 60 秒預算內」也應與本段後文一致，表述為預定處置時間、退出確認期限，以及未如期確認時的封存規則。**僅官方**。 [剩餘時間計算](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:144) · [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [Python `socket.settimeout()`](https://docs.python.org/3.14/library/socket.html#socket.socket.settimeout) · [CPython `http.client`](https://raw.githubusercontent.com/python/cpython/3.14/Lib/http/client.py)

### 額度、停送與白名單

在正式 CLI 路徑中，未發現可突破總額 6 次、各子額度或同一請求目標 2 次的路徑。每次放行前先扣額並持久化保留，重試也重走閘門。期限內未確認退出會停止本次流程並保留 `in_flight`，後續執行即使換核准 ID 也會被未結案紀錄擋下。正式子程序固定使用 `www.twse.com.tw:443`、驗證 TLS 憑證和主機名稱，只連第一個 IPv4 位址一次，也不跟隨重新導向。未發現繞過該主機白名單的正式 CLI 路徑。 [白名單](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:89) · [額度閘門](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:629) · [扣額與放行](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:766) · [未確認退出處置](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:811) · [正式 TLS 連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:93)

### 測試驗收

- **72、76 的調整恰當。** 延後子程序自身截止，才能保留「終止請求無效，期限內仍未確認退出」的情境。72 驗證已知 403 的處置，76 驗證保留 `in_flight`、扣額與後續拒送。 [測試 72](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1153) · [測試 76](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1299)
- **測試 6 接受兩種結束方式合理。** 父子程序在同一時刻進入終止流程，允許自行截止或被終止，仍保留按期確認退出、PID 已不存在、本文 `partial` 與連續失敗停送的斷言。 [測試 6](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:252)
- **73、77 足以驗收新增的呼叫入口檢查。** 測試替身直接計數 `connect()`、`getresponse()`、`read1()`，77 並驗證子程序在主程序終止前自行截止。建議補一個本機分塊回應案例，讓同一次 `read1()` 在截止前進入、在截止後才完成分塊長度讀取，直接觀測後續底層讀取，以驗收最終採用的保證邊界。 [測試 73](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1180) · [測試 77](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1239) · [呼叫計數替身](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_testchild.py:35)

F27 程式判定：需修正後再審