**規劃第 27 版與程式需修正後再審，暫不送階段 0 核准。** 第 22 輪指出的 `_remain()` 缺陷已修正。這輪的阻擋項是 §3.1 明確把 DNS 納入雙重截止判斷，但子程序在呼叫底層解析器前只做一次判斷。

### Windows 截止保證

- **雙方印證｜搶占式排程。** Microsoft 文件說明 Windows 可搶占執行緒、保存其執行狀態，之後再恢復。威斯康辛大學的作業系統教材也說明計時器中斷如何讓核心收回控制權。據此可推論，F27 使用的「讀時鐘、判斷、呼叫 API」序列無法在使用者層做成不可分割的操作。即使把最後一次判斷移到呼叫前，執行緒仍可能在兩者之間被暫停。排程延遲也沒有文件保證的微秒級上限。[Microsoft Context Switches](https://learn.microsoft.com/en-us/windows/win32/procthread/context-switches) · [威斯康辛大學 Operating Systems: Three Easy Pieces §6.3](https://pages.cs.wisc.edu/~remzi/OSFEP/cpu-mechanisms.pdf)
- **僅官方｜外部終止。** `TerminateProcess` 從另一程序呼叫時會非同步啟動終止，Microsoft 要求另行等待程序控制代碼來確認退出。F27 因此可驗收「最後一次受控判斷已到截止就中止」及「另行確認退出」，無法靠主程序在預定時刻發出終止請求，保證子程序在該時刻起絕對不會開始網路呼叫。對 F27 現用的 Windows API，未找到官方或權威依據支持這種使用者層絕對做法。[Microsoft TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)

### 第 22 輪處理結果

| 項次 | 核對結果 |
|---|---|
| 1 | 原缺陷已修正。`_remain()` 在剩餘時間 `≤ 0` 時立即拋出 `DeadlineError`，僅在剩餘時間為正且不足 1 毫秒時套用下限。TCP、TLS、送出、讀標頭及讀本文均有這道判斷。最後一次判斷後仍可能遭搶占，依修訂後的驗收標準，這個殘餘窗口本身不構成阻擋。 |
| 2 | 已處理。§3.1 的保證邊界已移除兩個過時例子，TCP 紀錄寫入與 socket 建立仍位於 `before_tcp` 檢查之前。 |
| 3 | 已處理措辭。80a 已改為描述測試如何安排子程序仍在讀本文，並註明排程波動仍可能讓測試錯過該狀態。同步事件改善仍列入清單。 |
| 回歸測試 | 兩項新增案例確實在入口判斷通過後注入延遲，並檢查兩次嘗試的 `:remain` 錯誤、`connect()` 次數、零 HTTP 請求、子程序自行退出及連敗停送。 |

[子程序截止實作](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:150) · [新增回歸測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1219) · [80a 測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1396)

### 本輪意見

1. **【阻擋】DNS 缺少 §3.1 與對照表第 39 項要求的第二次截止判斷。** `gai()` 兩條路徑都是 `_cut("before_dns")` 後呼叫 `inner()`。若用現有的 `after_cut` 測試鉤子，在 DNS 入口判斷通過後延遲至截止，恢復後就會直接呼叫底層解析器。`_cut("after_dns")` 要等解析完成才會執行。這個缺口可以用使用者層程式修正，屬於 §3.1 指定的驗收情境。建議在兩條 DNS 路徑共用的解析呼叫點前補上最後一次單調時鐘判斷，並在 §3.1 寫明 DNS 的第二次判斷方式。新增案例應驗證入口檢查後跨過截止時，底層解析器呼叫為 0 次，且子程序自行回報截止。[DNS 呼叫路徑](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:171) · [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22) · [對照表第 39 項](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:166)
2. **【不阻擋】把截止邊界寫成明確的 API 呼叫入口，並刪除「微秒級」。** §3.1 已另外說明 `getresponse()` 和 `read1()` 內部的底層讀取不逐次檢查，驗收段應沿用同一層級。CPython 3.14 在 Windows 的 `settimeout()` 也會經 `ioctlsocket(FIONBIO)` 設定 socket 模式，因此 `_remain()` 之後仍有 socket 設定操作。另有一個測試標為「殘餘窗口」，實際延遲點在 `_remain()` **之前**，驗證的是主程序在該處終止子程序的行為。CPython 行為依據為**僅官方**。[CPython `settimeout()` 原始碼](https://github.com/python/cpython/blob/3.14/Modules/socketmodule.c#L3049-L3087) · [CPython Windows socket 模式實作](https://github.com/python/cpython/blob/3.14/Modules/socketmodule.c#L744-L779) · [主程序終止測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1231)

本輪採唯讀靜態審查。反向驗證及三次 212 項全過均引用你提供的結果，未重跑測試。最終判定只依 DNS 的阻擋項。

F27 程式判定：需修正後再審