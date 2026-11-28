# 請 Codex 審查：F27 階段 0 探測程式（第 17 輪）與規劃第 21 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為（例如 Python 標準函式庫、Windows Job Object、HTTP／TLS 規範、證交所公開說明）。來源規則：
- **官方來源**：主管機關、交易所官網、軟體與平台原廠文件與原始碼（如 docs.python.org、CPython 官方儲存庫、learn.microsoft.com）。
- **權威機構來源**：標準組織（如 IETF RFC、ISO）、學術與研究機構、具公信力的專業機構。
- 只有官方來源即可採信；**盡量同時找官方與權威機構來源互相印證**。每一項以網路資料為依據的判斷都附來源網址，並標示「雙方印證」「僅官方」或「僅權威機構」。
- 部落格、論壇、彙整網站等最多只能當線索，不得當判斷依據。查不到上述來源就寫「未找到官方或權威依據」，不得推測或補寫。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 21 版；§3.1「請求硬上限」計數單位、「子程序截止防線」保證邊界；§3.3「結案順序」；對照表第 33 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（195 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v16_answer.md

## 第 16 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 截止後仍可啟動下一個 TCP 位址、TLS 交握；GET 檢查在 `endheaders()` 前，檢查後被暫停仍會送出 | 子程序不再呼叫 `conn.connect()`／`socket.create_connection()`，改自行連線：`getaddrinfo(host, port, AF_INET, SOCK_STREAM)`（經解析前後的截止檢查）→ **只取第一個位址、只連一次**（不回退）→ `_cut("before_tcp")` → 記錄 `tcp_connects.log` → `settimeout(截止前剩餘時間)` 後 `connect` → HTTPS 時 `_cut("before_tls")`、再設剩餘時間後 `conn._context.wrap_socket(..., server_hostname)` 交握。送出改以 `conn.send` 包裝：**入口** `_cut("before_send")`、設剩餘時間後才呼叫原 `send`（緊接 `sendall`）。送出後等待回應與讀本文的 socket 逾時也設為剩餘時間。規劃 §3.1 明定計數單位（一次嘗試＝至多一次 TCP 連線）與**保證邊界**：入口檢查保證截止後不開始下一步；檢查通過後、系統呼叫前被暫停的殘餘窗口由主程序 terminate／kill（Job Object）約束，且該次已計入額度。 |
| 2 | `os.path.exists()` 吞掉 stat 失敗；存證階段另讀 `tls.json`／`dns_calls.log`／`error.json` | 新增 `_read_work()`：在已知停送原因落盤後**一次讀完**所有暫存檔，存在性一律用 `exists_strict()`（無法確認 → `Unknown`）；`_file_stop()`、`_classify()` 與存證都用這份結果，存證階段只寫不讀。任何讀取或存在性例外 → 暫存檔讀取失敗封存（`record_read_failed` 或保留已知原因）。存證另記 `tcp_connects`。 |
| 測試 | 需補 | 73 改寫：解析跨截止 → `error.step=after_dns`、TCP 0 次；TCP 連上後跨截止 → HTTP 為 `before_send`、HTTPS 為 `before_tls`，TCP 各 1 次；皆 0 個 HTTP 請求、未被主程序終止、重試 1 次後連敗停送。新增殘餘窗口案例：送出入口檢查通過後延遲 3 秒 → 主程序依期限終止、0 個 HTTP 請求。多位址：第一個位址不通 → 每次嘗試 TCP 1 次、不回退、0 個 HTTP 請求。正常請求存證 `dns_calls`=1、`tcp_connects`=1。75：錯誤紀錄 `stat` 無法確認 → `record_read_failed`、只用 1 次額度、保留 `in_flight`、下次拒送；TLS 紀錄讀取失敗 → `record_read_failed`（不是 `record_write_failed`）。76：無已知停送原因、終止無效以致期限內未確認退出 → `child_not_exited_in_time`、只扣 1 次、保留 `in_flight`、不重試、下次拒送。 |

請判定：1. 第 16 輪各點是否已處理；2. 有無會讓請求超出額度、未停送、超過截止仍**開始**網路步驟或繞過白名單的路徑；3. 規劃所定的保證邊界是否誠實、充分；4. 測試是否足以驗收；5. 規劃第 21 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
