**第 17 輪程式與第 21 版規劃需修正後再審，現階段不宜送使用者核准階段 0。** 第 16 輪指出的多位址回退和暫存檔讀取問題已處理。剩下的阻擋項目是讀取回應的截止缺口，以及 §3.1 對終止時限的承諾超出程式能確認的範圍。本輪採唯讀靜態審查，未執行會寫檔或連線的測試。195 項全過採用提報結果。

### 第 16 輪意見核對

| 意見 | 第 17 輪判定 |
|---|---|
| 截止後可能回退至下一個 TCP 位址、啟動 TLS 或送出 GET | 多位址回退已移除。子程序只解 IPv4、只取第一筆、只呼叫一次 `connect()`，並在解析前後、TCP、TLS 與送出入口檢查截止。GET 檢查已移到 `conn.send` 包裝內。檢查與實際呼叫之間仍有窗口，規劃已揭露，但對終止機制的描述仍須修正。**僅官方**。 [子程序](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:162) · [CPython `HTTPConnection.send`](https://raw.githubusercontent.com/python/cpython/3.14/Lib/http/client.py) |
| `stat()` 失敗可能被視為檔案不存在，存證階段另讀暫存檔 | 已處理。主程序用 `exists_strict()` 檢查暫存檔，`_read_work()` 集中讀取判讀及存證所需資料，存證重用結果。已由監看取得的停送原因先落盤。讀取失敗會保留原原因或封存為 `record_read_failed`，並保留 `in_flight`。§3.3 與程式相符。 [嚴格存在性檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:74) · [集中讀取](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:551) · [結案流程](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:809) |

### 阻擋核准的兩項問題

1. **截止後仍可開始讀取回應。** `endheaders()` 若跨過截止才返回，程式會直接設定 timeout 並呼叫 `getresponse()`。此時 `_remain()` 仍回傳至少 1 毫秒。即使回應標頭在截止前讀完，寫入 `head.json` 或上一輪本文寫入若跨過截止，下一次 `resp.read1()` 也會照常開始。送出後設定一次 socket timeout，無法替後續逐次讀取提供共同的絕對截止。應在開始讀標頭及每次開始讀本文前檢查截止並重算剩餘時間。若 §3.1 的承諾涵蓋標頭解析內部的每次底層讀取，還須把檢查放到該層，或在規劃中明確限定保證範圍。§3.1 與對照表第 33 項都應與實作一致。**僅官方**。 [剩餘時間計算](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:145) · [標頭與本文讀取](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:225) · [Python socket timeout](https://docs.python.org/3/library/socket.html#socket.socket.settimeout) · [CPython `HTTPResponse` 的緩衝讀取](https://raw.githubusercontent.com/python/cpython/3.14/Lib/http/client.py)
2. **規劃應將 55／58 秒表述為預定發出終止請求的時間，將 60 秒表述為退出確認期限。** 例如子程序在 55 秒前通過送出檢查後被暫停，若主程序也尚未獲排程執行終止，子程序可以在 55 秒後恢復並送出。TCP 路徑在檢查後還有記錄寫入和 socket 建立，同樣存在這個窗口。Windows 上 `Popen.kill()` 是 `terminate()` 的別名，外部呼叫 `TerminateProcess` 是非同步的。Job Object 的 `KILL_ON_JOB_CLOSE` 在最後一個控制代碼關閉時觸發，程式在 `finally` 才關閉它。未確認退出時封存並保留已扣額度是正確的處置，但無法追回已開始的網路操作。§3.1 應明訂入口只依**檢查當下**的單調時鐘拒絕放行，並說明已通過檢查的操作可能跨過截止，終止生效時間取決於排程及作業系統。**僅官方**。 [監看迴圈](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:503) · [Job 清理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:914) · [Python `Popen.kill`](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.kill) · [Microsoft `TerminateProcess`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess) · [Microsoft Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

### 額度、停送與白名單

正式 CLI 路徑未發現可突破總額 6 次、各子額度或同一實際請求目標 2 次的路徑。每次放行前先扣額並持久化保留，重試重新過閘門。每筆至多一次 TCP `connect()` 及一次 GET。期限內未確認退出時，程式停止當次流程、保留該筆 `in_flight`，下次也會拒送。正式子程序固定使用 `www.twse.com.tw:443`、驗證 TLS 憑證及主機名稱，且不跟隨重導向。白名單以 HTTPS 主機與埠為準，TCP 使用該主機的第一筆 IPv4 解析結果。未發現正式 CLI 繞過這個白名單。 [額度閘門](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:627) · [放行前保留與扣額](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:764) · [網址檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:89) · [正式 TLS 連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:83)

### 驗收判定

- **測試 73** 已補上 DNS、TCP 跨截止、首位址失敗及送出窗口的回歸覆蓋。3 秒延遲案例驗證主程序在測試排程下能先終止子程序。它沒有涵蓋主程序延遲排程時的行為。另 `tcp_connects.log` 在 `connect()` 前寫入，該值應解讀為嘗試記錄。若用來驗收實際呼叫次數，應另在測試替身觀測 `connect()` 入口。 [測試 73](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1175) · [TCP 記錄位置](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:188)
- **測試 75／76** 足以覆蓋本次指定的讀檔失敗及未確認退出分支。75 驗證 `record_read_failed` 與後續拒送。76 在無已知停送原因時驗證只扣一次、保留 `in_flight`、不重試及下次拒送。測試 72 另覆蓋已知 403 時應保留原停送原因。 [測試 75](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1227) · [測試 76](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1261) · [測試 72](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1153)
- **核准前仍需驗收讀取截止。** 至少補兩案，分別在送出返回之後、下一次讀本文之前讓時鐘跨過截止，並直接斷言 `getresponse()` 或下一次 `read1()` 未被呼叫。測試應讓主程序終止排在更晚，才能驗證是子程序自己的截止檢查阻止了讀取。

F27 程式判定：需修正後再審