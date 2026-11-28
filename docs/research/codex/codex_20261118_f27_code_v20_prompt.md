# 請 Codex 審查：F27 階段 0 探測程式（第 20 輪）與規劃第 24 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為。來源規則：
- **官方來源**：主管機關、交易所官網、軟體與平台原廠文件與原始碼（如 docs.python.org、CPython 官方儲存庫、learn.microsoft.com）。
- **權威機構來源**：標準組織（如 IETF RFC、ISO）、學術與研究機構、具公信力的專業機構。
- 只有官方來源即可採信；**盡量同時找官方與權威機構來源互相印證**。每一項以網路資料為依據的判斷都附來源網址，並標示「雙方印證」「僅官方」或「僅權威機構」。
- 部落格、論壇、彙整網站等最多只能當線索，不得當判斷依據。查不到上述來源就寫「未找到官方或權威依據」，不得推測或補寫。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 24 版；§3.1；對照表第 36 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（203 項全過）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v19_answer.md

## 第 19 輪意見的處理

| # | 意見 | 處理 |
|---|---|---|
| 1 | 終止 API（`kill()`／`terminate()`）拋例外會跳過當次封存、遺失已知停送原因 | 新增 `_end(proc, how, wait=None)`：發出終止請求並（必要時）等待，**任何例外（含 OSError、TimeoutExpired）都不外拋**，記入 `proc.end_errors`。`_monitor()` 的停送終止與定時 terminate／kill、`attempt_once()` 未確認退出分支、`_abort_unreleased()`、加入 Job 失敗與保留寫入失敗的清理，全部改用 `_end()`；未確認退出分支照常 `trip(stop or "child_not_exited_in_time")`，細節記入 `end_errors`。規劃 §3.1 寫明終止請求失敗不得跳過當次封存。 |
| 2 | 措辭：socket 逾時受原設定限制；`run()` docstring；驗收分兩情境 | §3.1 改為 socket 逾時＝min(原設定〔正式 30 秒〕, 當下剩餘時間)、下限 1 毫秒。`run()` docstring 改寫（作用於每次底層阻塞操作、非共用絕對截止；保證只依檢查當下的單調時鐘）。§3.1 本機驗收分 (i) 正常排程下確認退出、(ii) 未如期確認退出（終止無效或拋例外 → 當次封存、已知原因優先、保留 in_flight、下次拒送）兩情境，並註明 Windows 終止為非同步、退出另行觀察確認。對照表第 36 項。 |
| 測試 | 78 斷言不足；72／76 未覆蓋終止拋例外 | 78 加驗：兩次嘗試都已保存第一塊 `abc`，錯誤皆為 `stage=body` 的 `TimeoutError`。新增 79：`kill()` 與 `terminate()` 都拋 `OSError`、子程序截止調晚——已知 403 → 當次停止紀錄 `http_403`；無已知原因 → `child_not_exited_in_time`；兩者停止紀錄細節含終止錯誤、只扣 1 次、保留 `in_flight`、下次拒送且 0 個請求。 |

請判定：1. 第 19 輪各點是否已處理；2. 有無會讓請求超出額度、未停送或繞過白名單的路徑；3. 規劃的保證邊界是否誠實、充分且與程式一致；4. 測試是否足以驗收；5. 規劃第 24 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
