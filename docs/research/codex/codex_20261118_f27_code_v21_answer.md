**規劃第 25 版與第 21 輪程式需修正後再審。** 第 20 輪的三項意見均已處理。本輪有一項阻擋問題：TCP 截止檢查與實際連線之間隔著同步寫檔，寫檔跨過截止後，程式仍會開始連線。

本輪採唯讀靜態審查。未修改檔案、未從指令列連網，也未執行探測或測試。13 項突變均被抓到、修正後三次各 209 項全過，均為提交者回報的結果。

### 【阻擋】TCP 可能在截止後才開始連線

`_cut("before_tcp")` 通過後，子程序先開啟、寫入並關閉 `tcp_connects.log`，接著建立 socket、設定逾時，才呼叫 `sock.connect(sa)`。如果寫檔期間跨過截止，而父程序的終止尚未生效，`_remain()` 會回傳 1 毫秒，程式仍會呼叫 `connect()`。Python 的 socket timeout 限制連線呼叫可等待多久，無法代替呼叫前的絕對截止檢查。§3.1 已揭露這個窗口，但按本輪分級，這條路徑仍屬「截止後仍開始網路步驟」。[子程序 TCP 路徑](research/pipeline/f27_child.py#L194) · [規劃 §3.1](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L22) · [Python `connect()` 逾時說明（僅官方）](https://docs.python.org/3.14/library/socket.html#timeouts-and-the-connect-method)

把 TCP 記錄與 socket 準備移到最後一次截止檢查之前，並在 `connect()` 前再檢查一次。回歸測試應讓記錄步驟確定跨過截止，直接驗證 `connect()` 呼叫數為零。這可驗收同步寫檔造成的缺口，§3.1 仍應如實說明最後一次檢查到系統呼叫之間的排程窗口。

### 第 20 輪意見核對

| 項目 | 審查結果 |
|---|---|
| 1. 再次拒送保留原始原因與終止錯誤 | **已處理。** `trip()` 把舊紀錄及既有歷史帶入 `history`，讀取失敗時註記 `history_unreadable`。未確認退出的帳本保留項另寫入 `stop_reason` 和 `end_errors`。測試 79 在第二次拒送後重讀停止紀錄及帳本。[停止紀錄](research/pipeline/f27_probe.py#L152) · [帳本](research/pipeline/f27_probe.py#L848) · [測試 79](research/pipeline/tests/f27_probe_check.py#L1334) |
| 2. 終止失敗後如期退出及未放行清理 | **已處理。** 如期退出且曾有終止錯誤時會停送，保留已知原因，否則使用 `termination_request_failed`。停止紀錄及正式存證都帶終止錯誤。未放行清理在終止拋例外後仍嘗試等待，並記錄退出確認結果。[終止與等待](research/pipeline/f27_probe.py#L514) · [未放行清理](research/pipeline/f27_probe.py#L766) · [如期退出分支](research/pipeline/f27_probe.py#L856) |
| 3. 未確認退出的存證範圍 | **已處理。** §3.1、§3.3 與對照表第 37 項已交代例外。程式保留 `in_flight` 和 `work_<n>`，寫入停止紀錄及帳本，並在讀取暫存或產生正式 `req_<n>` 前離開。退出措辭與 socket 逾時敘述也已收窄。[程式分支](research/pipeline/f27_probe.py#L848) · [規劃 §3.3](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L48) · [對照表第 37 項](docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md#L166) |

### 【不阻擋】測試調整與後續改善

- **測試 6 調整恰當。** 將子程序截止延後至 100 秒，隔離了父子程序同時截止的競態。恢復 `killed` 斷言符合本項驗收目的，並搭配期限內確認退出、PID 已退出及部分存證的斷言。[測試 6](research/pipeline/tests/f27_probe_check.py#L257)
- **測試 80a 改用慢速 403 恰當，「必定仍在執行」應收窄。** 慢速本文提高父程序在子程序退出前看到 403 的機會，測試也會在未取得終止錯誤時失敗。但父程序若直到 1 秒截止後才獲排程，仍可能錯過 `kill()`。80b 同樣依賴 2.5 秒的 `terminate()` 先於 2.7 秒的子程序截止。後續可用測試同步事件固定順序，並分別斷言 80a 的 `kill` 錯誤和 80b 的 `terminate` 錯誤。[測試 80a、80b](research/pipeline/tests/f27_probe_check.py#L1370)
- **13 項突變與三次全過可作為所列路徑的回歸證據。** 所列突變未涵蓋「TCP 記錄寫檔跨過截止後仍呼叫 `connect()`」的情境，本輪阻擋項需有對應斷言。

F27 程式判定：需修正後再審