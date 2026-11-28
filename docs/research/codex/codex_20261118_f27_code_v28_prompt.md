# 請 Codex 審查：F27 階段 0 探測程式（第 28 輪）與規劃第 32 版

你是本專案的審查者。本機檔案只讀（不修改檔案、不跑會寫檔或連線的程式；指令列不得連網）。

**可以使用網路搜尋**。來源規則：官方（主管機關、交易所、軟體與平台原廠文件與原始碼）與權威機構（IETF RFC、ISO、學術與研究機構）；只有官方即可採信，**盡量雙方印證**；每項附網址並標「雙方印證／僅官方／僅權威機構」；部落格與論壇只當線索；查不到寫「未找到官方或權威依據」。

**意見分級**：【阻擋】＝會讓請求超出額度、送往白名單外、該停送卻未停送、截止後仍開始網路 API 呼叫（依 §3.1）、或停送狀態無法持久；【不阻擋】＝其餘。最終判定只依【阻擋】項。

- 規劃：docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md（第 32 版；§3.1；對照表第 44 項）
- 程式：research/pipeline/f27_probe.py、research/pipeline/f27_child.py
- 測試：research/pipeline/tests/f27_probe_check.py、tests/f27_testchild.py（251 項）
- 上一輪意見：docs/research/codex/codex_20261118_f27_code_v27_answer.md

## 第 27 輪意見的處理

| # | 分級 | 意見 | 處理 |
|---|---|---|---|
| 1 | 【阻擋】 | `Content-Length` 驗證用無參數 `strip()`，會去掉 HTTP 不允許的空白（如 0xA0） | 改為 `.strip(" \t")`（只去 SP、HTAB）。 |
| 2 | 【阻擋】 | TE 與 CL 並存、TE 寫法（如尾端空白）使主、子程序判讀不一致 | 子程序在交付 `RESP`／`HEAD` 前：TE 與 CL **並存即停送**；TE 存在時須恰為單一欄且 `value.lower() == "chunked"`（不容任何前後空白、與 http.client 啟用分塊解碼的條件一致），否則停送；兩者皆 `ERR http_parse` → `response_unparsable`。 |
| 3 | 【不阻擋】 | 相同重複長度（`5, 5`）未一致用於短讀判定 | 驗證後的唯一長度 `cl_val` 一律用於短讀判定。 |

**新增測試 92**：503＋`Content-Length: 0\xa0` → `response_unparsable`；503＋`chunked `（尾端空白）＋`Content-Length: 0`（含封鎖標記的分塊本文）→ `response_unparsable`；503＋`chunked `（無 CL）→ 停送（TE 寫法這一層單獨驗證）；503＋合法 `chunked`＋`Content-Length: 0` → 停送（並存這一層單獨驗證）；合法分塊 200 → 正常解碼；`Content-Length: 5, 5` 只收 3 位元組 → 不算完整。

**需揭露的測試調整**：測試 85（`Transfer-Encoding: gzip, chunked`）原預期主程序 `unexpected_transfer_encoding`；子程序新的框架檢查在交付標頭前即攔下，改預期 `response_unparsable`（仍只扣 1 次、不重試）；另加主程序 `head_stop()` 對 `gzip, chunked` 仍回 `unexpected_transfer_encoding` 的單元測試（第二層）。

**驗證**：反向驗證——只去 SP／HTAB、TE 與 CL 並存、TE 恰為 chunked、兩道 TE 都拿掉、長度來源改回原始標頭（還原舊短讀錯誤）—— 全部被對應測試抓到（第一次設計的「只改短讀那行」突變不是有效突變，已改為還原原始錯誤）；對照組 0 失敗；連跑 3 次皆 251 項全過。

請判定：1. 第 27 輪兩項阻擋是否已解決、修正是否引入新問題；2. 依分級列出本輪意見；3. 規劃第 32 版與程式是否可送使用者核准階段 0。
最後一行請寫「F27 程式判定：可執行（待使用者核准）」或「F27 程式判定：需修正後再審」。
