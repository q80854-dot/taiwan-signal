**第 18 輪兩項意見已在第 23 版規劃中處理，但目前不宜送階段 0 核准。** 終止 API 若拋出例外，主程序會跳過當次封存，已知的 403／429 等停送原因也可能遺失。這次僅做唯讀審查與網路查證，未執行探測或測試。198 項全過採用你提供的結果。

### 第 18 輪意見與保證邊界

1. **HTTP 讀取邊界已補齊。** §3.1 與對照表第 35 項把檢查限定在各次 `getresponse()`、`read1()` 的入口，也明說同一次呼叫內的底層讀取可能在截止後才開始或完成。程式確實在各次呼叫前檢查截止，沒有在 HTTP 解析器內逐次檢查。分塊格式及其讀取行為有雙方印證，IETF 說明格式，CPython 原始碼確認 `_get_chunk_left()` 可能觸發多次讀取。 [規劃 §3.1](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L22) · [子程序](research/pipeline/f27_child.py#L234) · [IETF RFC 9112 §7.1](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1) · [CPython 3.14 `http.client`](https://github.com/python/cpython/blob/3.14/Lib/http/client.py)
2. **逾時措辭已大致對齊。** §3.1 開頭及第 33、35 項已區分預定終止時間、退出確認期限和 socket 逾時。`_remain()` 實際採用 `max(0.001, min(base, cutoff - time.monotonic()))`，因此正文還應寫明受原 socket 逾時設定限制，正式值為 30 秒。`run()` 的 docstring 仍稱剩餘時間是上限，應同步改掉。§3.1 的本機驗收也應把「正常排程下確認退出」與「未如期確認時封存停送」寫成兩個情境。Windows 終止是非同步的，確認退出需要另行觀察。僅官方依據。 [子程序 `_remain()`](research/pipeline/f27_child.py#L148) · [正式設定](research/pipeline/f27_probe.py#L41) · [Python `socket.settimeout()`](https://docs.python.org/3.14/library/socket.html#socket.socket.settimeout) · [Microsoft `TerminateProcess`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)

### 額度、白名單與停送

- **正式 CLI 路徑未發現超額或跨主機送出的路徑。** 主程序持請求鎖，在 `GO` 前核對總額、類別子額度、同一請求目標上限並持久化扣額及保留。重試也經過同一套閘門。子程序固定使用 `www.twse.com.tw:443`，驗證 TLS 憑證與主機名，只取第一個 IPv4 位址嘗試一次 TCP 連線，且沒有跟隨轉址的分支。 [URL 檢查](research/pipeline/f27_probe.py#L89) · [額度閘門](research/pipeline/f27_probe.py#L629) · [放行流程](research/pipeline/f27_probe.py#L740) · [子程序](research/pipeline/f27_child.py#L93)
- **須修正終止失敗時的當次封存。** `_monitor()` 在辨識停送原因後先呼叫 `kill()`，定時分支也直接呼叫 `terminate()`／`kill()`。任一呼叫拋出 `OSError`，都會在回傳 `stop` 前中斷。即使 `_monitor()` 正常回報未確認退出，`attempt_once()` 仍在 `trip()` 前再呼叫一次 `kill()`，同樣可能跳過封存。`finally` 會嘗試關閉 Job，未結案的 `in_flight` 和已扣額仍會保留，所以下次呼叫會先拒送。但當次未依規劃封存，已知停送原因也可能退化為下次才記錄的 `unclosed_reservation`。應保留原始停送原因，記錄終止錯誤，並確保未確認退出時仍走 `trip()`。Windows API 明列終止可能失敗，僅官方依據。 [監控流程](research/pipeline/f27_probe.py#L503) · [未確認退出分支](research/pipeline/f27_probe.py#L811) · [下次呼叫閘門](research/pipeline/f27_probe.py#L629) · [Microsoft `TerminateProcess`](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)

### 測試驗收

- **測試 77 足以驗收呼叫入口。測試 78 涵蓋分塊等待，但斷言還不足以確認逾時原因。** 目前驗證每次 `read1()` 呼叫兩次、未被主程序終止、`partial`、耗時小於 1.6 秒及重試後連敗停送。第二次讀取若因其他 I/O 錯誤提早返回，也可能通過。建議加驗兩次均已保存第一塊 `abc`，且錯誤為 `stage=body` 的 `TimeoutError`，以直接確認第二次讀取因 socket 逾時結束。 [測試 77、78](research/pipeline/tests/f27_probe_check.py#L1244) · [子程序錯誤紀錄](research/pipeline/f27_child.py#L310)
- **測試 72、76 應補上終止 API 拋例外的案例。** 現有替身讓 `kill()`／`terminate()` 無效果但正常回傳，涵蓋期限內未退出，卻未覆蓋會跳過封存的例外路徑。補測應確認當次寫入封存、已知 403 原因優先、`in_flight` 和扣額保留，以及後續呼叫不增加請求。 [測試 72](research/pipeline/tests/f27_probe_check.py#L1167) · [測試 76](research/pipeline/tests/f27_probe_check.py#L1310)

F27 程式判定：需修正後再審