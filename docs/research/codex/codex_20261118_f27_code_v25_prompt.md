# 請 Codex 審查：F27 階段 0 探測程式（第 25 輪）與規劃第 29 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為。來源規則：
- **官方來源**：主管機關、交易所官網、軟體與平台原廠文件與原始碼（如 docs.python.org、CPython 官方儲存庫、learn.microsoft.com）。
- **權威機構來源**：標準組織（如 IETF RFC、ISO）、學術與研究機構、具公信力的專業機構。
- 只有官方來源即可採信；**盡量同時找官方與權威機構來源互相印證**。每一項以網路資料為依據的判斷都附來源網址，並標示「雙方印證」「僅官方」或「僅權威機構」。
- 部落格、論壇、彙整網站等最多只能當線索，不得當判斷依據。查不到上述來源就寫「未找到官方或權威依據」，不得推測或補寫。

**意見分級**：
- **【阻擋】**：會讓請求超出額度、送往白名單外、該停送卻未停送、截止後仍開始網路 API 呼叫（以規劃 §3.1「截止的驗收標準」為準）、或停送狀態無法持久（下次可能誤送）。
- **【不阻擋】**：診斷完整性、措辭精確度、測試可再加強但不影響上述安全性質。
最終判定只依【阻擋】項。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 29 版；§3.1「其他停送與防護」、§3.3「控制狀態位置」；對照表第 41 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（227 項）
- 上一輪：docs/research/codex/codex_20261118_f27_code_v24_answer.md（你判定可執行；之後本機提交 16044b9）

## 第 24 輪之後：獨立第二審的意見與處理

第 24 輪判定可執行後，依新流程另請一位**全新脈絡的獨立審查者**唯讀審查，提出 1 項【阻擋】、6 項【不阻擋】：

| # | 分級 | 意見 | 處理 |
|---|---|---|---|
| 1 | 【阻擋】 | 「固定控制目錄」取自環境變數 `LOCALAPPDATA`（未設定退回家目錄）；換環境或換 Windows 帳號後看不到前次的未結案保留與停止紀錄，可重新核准並送出 | 子程序新增 `local_appdata()`：以 Windows 已知資料夾 API `SHGetKnownFolderPath(FOLDERID_LocalAppData)`（ctypes）取得、不讀環境變數；`control_root()`：環境變數有設定且與已知資料夾不一致 → 拒絕；**不退回家目錄**。主程序 `Config` 預設控制目錄改用 `_CH.control_root()`（失敗 → Stop；命令列回傳 3）；子程序 `authorized()` 也改用同一函式。另加**資料夾端前次跡象**：`foreign_probe_dirs()` 列出 TS_DATA 輸出資料夾中核准 ID 不在本控制目錄登記檔的 `probe_*` 目錄（無法確認 → Unknown）；`approve` 拒絕、`_gate` 封存停送（`foreign_probe_history`）。 |
| 2 | 【不阻擋】 | 子程序放行後沒有任何回報即結束（未授權、run 之前失敗）被當可重試；venv 啟動器使 PID 不符 | `_classify()`：無標頭、未被終止、管道沒有任何 NET／ERR／DONE → `child_no_outcome` 停送不重試。子程序改以 `sys._base_executable` 啟動（專案有 .venv；Windows venv 的 python.exe 是轉向啟動器）。 |
| 3 | 【不阻擋】 | 伺服器有回應但狀態列／標頭無法解析時當一般錯誤重試 | 子程序：`await_response` 階段的 `http.client.HTTPException`（不含 `ConnectionError` 子類，如 RemoteDisconnected）→ `ERR http_parse`；主程序 → `response_unparsable` 停送。 |
| 4 | 【不阻擋】 | `Transfer-Encoding: gzip, chunked` 時本文為壓縮位元組、標記比對失效；Big5 封鎖頁比對不到 | `head_stop()`：TE 非 `chunked`／`identity` → `unexpected_transfer_encoding`。中文標記加 Big5 位元組版本（子程序邊讀邊比對＋主程序事後比對兩層）。 |
| 5 | 【不阻擋】 | DNS 結果未過濾位址類型 | 子程序：第一個 IPv4 位址 `ipaddress.ip_address(...).is_global` 為假 → `NonGlobalAddress` → `ERR addr` → `non_global_address` 停送、不連線（測試替身以 `TEST_ALLOW_LOOPBACK` 放寬本機假伺服器）。 |
| 6 | 【不阻擋】 | `SSL_CERT_FILE`／`SSL_CERT_DIR` 可加入受信任憑證來源 | 子程序 `run()` 在匯入 `ssl` 之前清除這兩個環境變數。 |
| 7 | 【不阻擋】 | 同一網址以字串計數 | 與規劃「以路徑＋查詢計」一致、仍受總額度約束，未修改（列入改善清單候選）。 |

## 驗證過程中發現並修正的實際錯誤（需揭露）

- **Big5 邊讀邊比對失效**：子程序比對前把本文 `.lower()`；Big5 第二位元組可能落在 0x41–0x5A（例如「被」＝`0xB3 0x51`，`0x51`＝「Q」），轉小寫後字元被破壞，**子程序層對 Big5 中文標記從未生效**（主程序事後比對仍會攔下，未漏放）。已改為：UTF-8 標記比對小寫後的本文、Big5 標記比對**原始位元組**，跨區塊尾端保留原始位元組。測試改以 `result == "stopped"`（子程序即時回報，主程序事後比對會是 `block_page`）驗證子程序層，另加主程序層 `is_block_page()` 的 Big5 單元測試。
- **測試 16 等待過短**：「主程序被強制結束 → Job Object 使子程序隨之終止」原本 kill 後固定等 0.5 秒；TerminateProcess／Job 關閉為非同步，在一次連跑中失敗 1 次。改為輪詢至多 5 秒確認退出（只改測試的等待方式，不改程式）。

## 驗證步驟與結果

- **反向驗證**：8 項新防護逐一改壞——控制目錄環境變數不一致即拒絕、資料夾端未登記前次探測、子程序無回報即停送、回應無法解析即停送、非 chunked 傳輸編碼即停送、Big5 子程序層（原始位元組比對）、Big5 主程序層、非公網位址即停送、清除 SSL_CERT_FILE —— **全部被對應測試抓到**；對照組 0 失敗。
- **連跑 3 次**：3 次皆 227 項全過。
- 測試輔助的核准建立已比照 `approve()` 登記核准 ID（否則新的資料夾端檢查會把測試自己的輸出當成未登記）。

請判定：1. 獨立第二審的阻擋項是否已解決、修正是否引入新問題；2. 依分級列出本輪意見；3. 規劃第 29 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
