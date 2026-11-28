**規劃第 28 版與 F27 探測程式可送使用者核准階段 0。** 依 §3.1 的截止驗收標準，本輪未發現阻擋項。

### 第 23 輪意見核對

1. **【阻擋】DNS 缺第二次截止判斷，已處理。** `gai()` 的首次與後續解析路徑都先執行 `_cut("before_dns")`，再於底層解析呼叫前執行 `_last("before_dns")`。第二次判斷達到截止時會回報 `before_dns:remain`，兩者之間沒有其他 I/O。新增測試在兩次判斷間注入延遲，逐筆檢查兩次嘗試均為底層解析 0 次、TCP `connect()` 0 次、HTTP 請求 0 次，且子程序自行截止，重試一次後因連敗停送。解析計數由替身在底層解析入口記錄。[子程序 DNS 路徑](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:178) · [DNS 回歸測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1219) · [解析替身](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_testchild.py:94)
2. **【不阻擋】API 邊界、排程措辭與測試命名，已處理。** §3.1、對照表第 40 項及 `run()` 說明對齊 API 呼叫入口，明列 `getresponse()`／`read1()` 內部的底層讀取不逐次檢查截止。送出延遲測試已改名，符合其實際驗證的主程序終止後備行為。[規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [對照表第 40 項](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:166) · [主程序終止測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1233)

**雙方印證（搶占與排程窗口）**：Microsoft 說明 Windows 可搶占執行緒並於稍後恢復，威斯康辛大學教材說明計時器中斷可觸發內容切換。依此推論，最後一次時間判斷與後續 API 呼叫之間仍有排程窗口，兩份來源皆未給出該窗口的延遲上限。[Microsoft Context Switches](https://learn.microsoft.com/en-us/windows/win32/procthread/context-switches) · [威斯康辛大學 OSTEP 第 6 章](https://pages.cs.wisc.edu/~remzi/OSTEP/cpu-mechanisms.pdf)

**僅官方（終止與 socket 模式）**：跨程序呼叫 `TerminateProcess` 會非同步啟動終止，退出須另行確認。CPython 3.14 在 Windows 的 `settimeout()` 路徑包含 socket 模式設定，規劃已將這段納入最後判斷到 API 呼叫之間的窗口。[Microsoft TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess) · [CPython `settimeout()` 原始碼](https://github.com/python/cpython/blob/3.14/Modules/socketmodule.c#L3049-L3087) · [CPython Windows socket 模式設定](https://github.com/python/cpython/blob/3.14/Modules/socketmodule.c#L744-L779)

### 本輪意見

- **【阻擋】無。** 靜態檢查確認六個網路 API 入口都有兩次截止判斷。正式請求先檢查白名單及額度，並在放行前持久化保留紀錄。未如期確認退出時，程式執行封存停送並保留未結案紀錄。[白名單檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:89) · [額度閘門](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:666) · [放行前保留](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:803) · [退出未確認處置](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:848)
- **【不阻擋】可補強第二次判斷的直接測試。** 新增 DNS 案的兩筆請求各由獨立子程序執行，因此兩筆都驗證首次解析分支。可另測 `gai()` 的後續解析分支，以及 TLS、`getresponse()`、`read1()` 在兩次判斷之間跨過截止時的呼叫次數。這些入口的第二次判斷已由程式碼核對。[DNS 兩條分支](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:178) · [延遲注入測試組](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1219)

本輪採唯讀靜態審查，未修改檔案、未執行探測或測試。反向驗證及定稿後三輪各 213 項全過，均引用你提供的結果。中途改動規劃的那次執行不計入驗證。

F27 程式判定：可執行（待使用者核准）