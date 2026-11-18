# 請 Codex 審查：F27 階段 0 探測程式（第 27 輪）與規劃第 31 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**。來源規則：官方（主管機關、交易所、軟體與平台原廠文件與原始碼）與權威機構（IETF RFC、ISO、學術與研究機構）；只有官方即可採信，**盡量雙方印證**；每項附網址並標「雙方印證／僅官方／僅權威機構」；部落格與論壇只當線索；查不到寫「未找到官方或權威依據」。

**意見分級**：【阻擋】＝會讓請求超出額度、送往白名單外、該停送卻未停送、截止後仍開始網路 API 呼叫（依 §3.1）、或停送狀態無法持久；【不阻擋】＝其餘。最終判定只依【阻擋】項。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 31 版；§3.1、§3.3；對照表第 43 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（240 項）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v26_answer.md

## 第 26 輪意見的處理

| # | 分級 | 意見 | 處理 |
|---|---|---|---|
| 1 | 【阻擋】 | 從 LocalAppData 切到 ProgramData 時，可能略過舊位置的停送紀錄或未結案保留 | `Config` 新增 `legacy_roots`（正式設定＝目前帳號 `LocalAppData\taiwan-signal`；測試以 fixed_dir 建立時為空、可另指定）。新增 `legacy_f27_state()`：以 `exists_strict` 檢查各舊位置的 `_guard/f27_blocked.json`、`_guard/f27/`、`_approvals/f27_stage0.json`。`approve()` 與 `_gate()`（未結案檢查之後、資料夾端檢查之前）：任一存在 → `approve` 拒絕／`_gate` 封存停送 `legacy_f27_state`；無法確認 → 拒絕／封存 `legacy_state_unconfirmed`。**2026-11-18 實查本帳號舊位置：只有 data.gov.tw 與櫃買的停止紀錄、無任何 F27 狀態**；F27 從未實際執行（僅測試在暫存目錄執行）。§3.3 寫入一次性切換驗收。 |
| 2 | 【阻擋】 | 無效 `Content-Length` 可被當一般 503 重試 | 子程序在標頭缺陷檢查之後、送出 `RESP`／`HEAD` 之前：無 `Transfer-Encoding` 時，所有 `Content-Length` 欄值以逗號拆分去空白後須**全部為 `[0-9]+` 且只有一個相異值**，否則 `HTTPException` → `ERR http_parse` → `response_unparsable` 停送（RFC 9112 §6.3）。 |
| 不阻擋 | — | ACL 敘述收斂 | §3.3 與第 42 項改為「一般帳號依 ProgramData 預設繼承權限……以實際 ACL 為準」。 |

**新增測試**：90（503＋`Content-Length: abc`；503＋`Content-Length: 5` 與 `7` 並存 → 皆 `response_unparsable`、只扣 1 次、下次拒送）；91（舊位置有 `f27_blocked.json`／`f27/inflight.json`／`f27_stage0.json` → `get` 封存停送 `legacy_f27_state`、0 請求、未建立子程序；舊位置有 `f27/` → `approve` 拒絕；舊位置無法確認 → `legacy_state_unconfirmed`；正式設定的舊位置＝本帳號 `LocalAppData\taiwan-signal`）。

**驗證**：反向驗證 3 項（拿掉 Content-Length 驗證、拿掉 `_gate` 的舊位置檢查、拿掉 `approve` 的舊位置檢查）全部被抓到，對照組 0 失敗；連跑 3 次皆 240 項全過。

請判定：1. 第 26 輪兩項阻擋是否已解決、修正是否引入新問題；2. 依分級列出本輪意見；3. 規劃第 31 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
