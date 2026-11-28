# 請 Codex 審查：F27 階段 0 探測程式（第 26 輪）與規劃第 30 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**查證相關規格與行為。來源規則：官方來源（主管機關、交易所、軟體與平台原廠文件與原始碼，如 docs.python.org、CPython 官方儲存庫、learn.microsoft.com）與權威機構來源（IETF RFC、ISO、學術與研究機構）；只有官方即可採信，**盡量雙方印證**；每項附網址並標「雙方印證／僅官方／僅權威機構」；部落格與論壇只當線索；查不到寫「未找到官方或權威依據」。

**意見分級**：【阻擋】＝會讓請求超出額度、送往白名單外、該停送卻未停送、截止後仍開始網路 API 呼叫（依 §3.1 驗收標準）、或停送狀態無法持久；【不阻擋】＝其餘。最終判定只依【阻擋】項。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 30 版；§3.1、§3.3；對照表第 42 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（230 項）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v25_answer.md

## 第 25 輪意見的處理

| # | 分級 | 意見 | 處理 |
|---|---|---|---|
| 1 | 【阻擋】 | 跨 Windows 帳號仍看不到前次狀態（LocalAppData 每帳號一份） | 控制根目錄改為 `SHGetKnownFolderPath(FOLDERID_ProgramData)`（`C:\ProgramData\taiwan-signal`，**整台電腦共用**）：帳本、未結案檔、核准、停止紀錄（固定處）、ID 登記檔與**請求鎖**都在同一處，跨帳號一致；其他帳號依 ProgramData 預設權限（建立者擁有、其他使用者唯讀）無法開鎖檔寫入或改寫 → 鎖或寫入失敗 → 拒送。環境變數 `PROGRAMDATA` 有設定且與已知資料夾不一致 → 主程序與子程序都拒絕；不退回其他目錄。`local_appdata()` 保留僅供診斷。資料夾端未登記前次探測檢查保留。請判斷 ProgramData 預設權限的依據是否成立（官方來源），以及是否仍有跨帳號路徑。 |
| 2 | 【阻擋】 | 合法狀態列＋缺冒號標頭行 → 可能被當 5xx 重試 | 子程序在 `getresponse()` 後、送出 `RESP`／`HEAD` **之前**檢查 `resp.headers.defects`；有缺陷 → `http.client.HTTPException` → `ERR http_parse` → `response_unparsable` 停送。新增測試 88：503＋缺冒號標頭行 → `response_unparsable`、只扣 1 次、下次拒送。 |
| 3 | 【阻擋】 | `is_global` 放過 224.0.0.5 等多播 | 位址判定改為：非 `is_global`，或 `is_multicast`、`is_reserved`、`is_loopback`、`is_link_local`、`is_unspecified`、`is_private` 任一為真 → `non_global_address`（測試替身只放寬 loopback）。本機實測 CPython 3.14 下 `ip_address('224.0.0.5').is_global` 確為 True。新增測試 89：首位址換成 224.0.0.5 → 停送、`connect()` 0 次。 |
| 不阻擋 | — | 對照表第 41 項措辭；反向驗證項數 | 第 41 項改為「傳輸編碼非 chunked／identity」；上一輪反向驗證實際為 9 項（含 Big5 兩層），全部抓到。 |

## 驗證

- **反向驗證**：控制目錄改回 LocalAppData、拿掉標頭缺陷檢查、拿掉多播排除 —— 3 項全部被對應測試抓到；對照組 0 失敗。
- **連跑 3 次**：3 次皆 230 項全過。

請判定：1. 第 25 輪三項阻擋是否已解決、修正是否引入新問題；2. 依分級列出本輪意見；3. 規劃第 30 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
