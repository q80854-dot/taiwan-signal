第 21 輪指出的 TCP 寫檔問題已解決。第 26 版規劃與第 22 輪程式仍需修正後再審，因為目前實作允許網路步驟在最後一次檢查通過後、實際呼叫前跨過截止時刻。

### 第 21 輪阻擋項

`tcp_connects.log` 寫入與 socket 建立已移到 `_cut("before_tcp")` 之前，與對照表第 38 項一致。新增測試在 TCP 紀錄流程注入 1.5 秒延遲，讓它跨過 0.8 秒子程序截止。測試直接在 `socket.connect()` 入口計數，並要求兩次嘗試均為零次連線呼叫、零筆 HTTP 請求、`error.step=before_tcp`，且子程序自行截止後依連敗規則停送。這涵蓋了上一輪指出的失敗路徑。[TCP 實作](research/pipeline/f27_child.py#L194) · [測試替身](research/pipeline/tests/f27_testchild.py#L28) · [回歸測試](research/pipeline/tests/f27_probe_check.py#L1208) · [對照表第 38 項](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L166)

### 本輪意見

1. **【阻擋】最後一次檢查通過後，仍可在截止後開始網路步驟。** 以 TCP 為例，子程序可在第 55 秒前通過 `_cut("before_tcp")`，隨即被暫停。若它在截止後恢復、主程序尚未發出終止請求，`_remain()` 會把已耗盡的時間設為 1 毫秒，接著仍呼叫 `connect()`。即使主程序已發出請求，Windows 的 `TerminateProcess` 也採非同步終止。§3.1 已揭露這個窗口，同時仍將「截止後不得啟動新的網路步驟」列為驗收條件。依本輪分級，這個可達路徑屬阻擋。建議先讓 `_remain()` 在剩餘時間耗盡時直接中止，並加入「檢查通過後才跨過截止」的回歸測試。若驗收仍要求絕對禁止截止後啟動，還需處理最後一次時間判斷與網路呼叫之間的排程窗口。Windows 行為依據為**僅官方**。[子程序截止與 TCP 實作](research/pipeline/f27_child.py#L148) · [主程序終止迴圈](research/pipeline/f27_probe.py#L557) · [規劃 §3.1](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L22) · [Microsoft TerminateProcess 文件](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)
2. **【不阻擋】§3.1 的保證邊界仍把紀錄寫入與 socket 建立列為檢查後操作。** 同段前文與對照表第 38 項已正確描述新的 TCP 順序。建議同步刪除這兩個舊例子，避免讀者誤以為上一輪路徑仍存在。[規劃 §3.1](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L22) · [對照表第 38 項](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L166)
3. **【不阻擋】延續 80a／80b 的測試改善。** 將 80a「必定仍在執行」改為描述測試安排，並在下一階段以同步事件固定終止與退出順序，降低排程波動對測試結果的影響。[測試 80a／80b](research/pipeline/tests/f27_probe_check.py#L1370)

本輪採唯讀靜態審查。210 項連跑三次及反向驗證結果均引用你提供的紀錄，未獨立重跑。階段 0 暫不送使用者核准，判定依據為第 1 項。

F27 程式判定：需修正後再審