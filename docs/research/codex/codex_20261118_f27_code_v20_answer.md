**第 24 版與第 20 輪程式暫不建議送階段 0 核准。** 終止 API 拋例外後，程式已能在當次寫入停止紀錄，但仍有兩個缺口：子程序後來如期退出時，終止錯誤可能未寫入任何持久紀錄。子程序未如期退出時，下一次拒送又會覆寫原有的 `http_403` 和終止錯誤細節。

本次僅做本機唯讀審查與網路規格查證。未修改檔案，未執行探測或測試。203 項全過採用你提供的結果。

### 第 19 輪意見核對

| 項目 | 判定 |
|---|---|
| 終止 API 拋例外會跳過當次封存 | **當次封存路徑已修正，錯誤留存仍不完整。** `_end()` 攔截終止與等待例外。未如期確認退出時，`attempt_once()` 會以已知停送原因優先呼叫 `trip()`，寫入終止錯誤並保留 `in_flight`。但如期退出分支的 `trip(cfg, stop, url)` 和 `req_<n>.json` 都沒有寫入 `end_errors`。`_abort_unreleased()` 也只把錯誤留在程序物件。 |
| socket 逾時、`run()` docstring 與驗收分流 | **主要修正已完成。** §3.1、對照表第 36 項與 `_remain()` 都反映原設定與剩餘時間取小、下限 1 毫秒。規劃與 docstring 也都把截止保證限於各呼叫入口的檢查當下，並區分如期確認退出與未如期確認退出。 |
| 測試 78、79 | **已覆蓋上一輪指定的核心情境。** 78 驗兩次都保存 `abc`，且皆為 `stage=body` 的 `TimeoutError`。79 驗終止拋例外時的兩種原因、終止錯誤細節、只扣一次、保留 `in_flight` 和下次零請求。仍有下列驗收缺口。 |

相關程式與規劃。[`_end()`](research/pipeline/f27_probe.py#L503) · [未放行清理](research/pipeline/f27_probe.py#L743) · [退出與封存分支](research/pipeline/f27_probe.py#L825) · [`run()`](research/pipeline/f27_child.py#L134) · [規劃 §3.1](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L22) · [對照表第 36 項](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L166)

### 送核准前須修正

1. **拒送時保留原始停送原因與終止錯誤。** 第一次若以 `http_403` 封存並保留 `in_flight`，第二次 `get` 會先在 `_gate()` 命中未結案保留，再以 `unclosed_reservation` 重寫兩處停止紀錄。該筆保留沒有存入原停送原因或 `end_errors`，因此第二次雖確實拒送，原始診斷仍會遺失。§3.3 可以保留第二次拒送的原因，同時保全第一次的停止紀錄。測試 79 目前在第二次呼叫**前**讀取紀錄，應再驗拒送後仍可取得原始原因及錯誤。 [原始封存](research/pipeline/f27_probe.py#L825) · [拒送分支](research/pipeline/f27_probe.py#L643) · [測試 79](research/pipeline/tests/f27_probe_check.py#L1333)
2. **明定終止失敗後如期退出的處置，並對齊程式。** 如果收到 403、`kill()` 拋例外、子程序隨後自行退出，現有程式會寫 `http_403`，但會丟失終止錯誤。如果僅定時 `terminate()` 拋例外、子程序隨後如期退出、沒有其他停送原因，程式可能照常分類或重試。§3.1 目前寫的是終止請求失敗即記錄錯誤並照常寫停止紀錄。應明定「如期退出但曾有終止錯誤」是否一律停送，並驗收相應分支。加入 Job 或寫入保留失敗時，規劃也應寫成「不放行、嘗試終止並觀察退出、記錄未能確認的結果」。目前 `_end(..., wait=5)` 若在終止呼叫先拋例外，會直接跳過等待。 [監看與終止](research/pipeline/f27_probe.py#L503) · [放行前清理](research/pipeline/f27_probe.py#L775) · [退出後分類](research/pipeline/f27_probe.py#L831)
3. **說清楚未確認退出時的存證範圍。** 該分支先寫停止紀錄、保留帳本與 `in_flight`，接著直接返回錯誤。它不讀取可能仍在變動的暫存檔，也不產生正式 `req_<n>.bin.gz`／`req_<n>.json`。§3.1 和 §3.3 的部分回應承諾應明列這個例外，說明此時留下停止紀錄、保留及當下已有的 `work_<n>` 暫存檔。 [未確認退出分支](research/pipeline/f27_probe.py#L825) · [部分回應規則](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L48)

### 額度、白名單與保證邊界

- **正式 CLI 路徑未發現超額、封存後續送或繞過主機白名單的路徑。** 首次與重試都經請求鎖、核准、總額度、子額度和同一實際請求目標上限檢查。帳本與全域保留均寫妥才發出 `GO`。正式子程序固定連 `www.twse.com.tw:443`，驗證 TLS 憑證及主機名，只嘗試第一個 IPv4 位址，且不跟隨重新導向。同站路徑與查詢參數是否屬於本次研究範圍，仍依規劃由操作者逐一確認。 [URL 檢查](research/pipeline/f27_probe.py#L89) · [額度檢查](research/pipeline/f27_probe.py#L643) · [持久化與放行](research/pipeline/f27_probe.py#L780) · [子程序連線](research/pipeline/f27_child.py#L93)
- **截止時間的主要邊界成立。** Windows 的 `TerminateProcess` 可失敗，對其他程序的終止為非同步，因此須另行觀察退出。§3.1 宜把「確認子程序已不存在」精確寫成「確認子程序已退出」，因為退出後仍可能有開啟的控制代碼。**僅官方。** [Microsoft `TerminateProcess`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)
- **HTTP 讀取的說明成立，socket 措辭可再收窄。** 單次分塊 `read1()` 確實可能讀取分塊結尾、下一塊長度或 trailer，不能把一次呼叫視為共用絕對截止。**雙方印證。** [CPython 3.14 `http.client`](https://github.com/python/cpython/blob/3.14/Lib/http/client.py) · [IETF RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)
- §3.1 和 docstring 的「每一次底層阻塞操作」宜限定在此處所說的 HTTP 讀取。TLS 交握有整次交握的 socket 逾時，`socket.sendall()` 的文件也把逾時定義為整次傳送的上限。**僅官方。** [Python `SSLSocket.do_handshake()`](https://docs.python.org/3.14/library/ssl.html#ssl.SSLSocket.do_handshake) · [Python `socket.sendall()`](https://docs.python.org/3.14/library/socket.html#socket.socket.sendall)

**驗收結論。** 測試 78 足以驗收上一輪的斷言缺口。測試 79 足以驗收當次封存與下次拒送，但尚不足以驗收停止紀錄的持久性及終止失敗後如期退出的處置。補齊這兩條回歸斷言，並讓規劃與實作對未確認退出、未放行清理及部分回應存證的承諾一致後，再送審。

F27 程式判定：需修正後再審