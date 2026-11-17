# F25：A2 讀 ISIN 漏境外註冊證券 修正報告 第 1 版（2026-11-17，待 Codex 審）

> 起因：F24B 建 ISIN 分類時發現 A2 `security_master.read_isin_types` 與舊 `isin_classify` 同一個 bug——以 `tds[1].startswith("TW")` 判 ISIN 資料列，漏掉境外註冊（開曼 KYG 等）證券。A2 已 Codex 結案，故本修正另案、重建、驗證、送審。
> 只讀本機資料、不連網、不碰櫃買。

## 1. Bug 與影響

- `read_isin_types`（`security_master.py`）原以 `tds[1].startswith("TW")` 認 ISIN 資料列。台灣上櫃/上市有境外註冊公司，ISIN 以 `KYG…`（開曼）等開頭，被整批排除。
- 後果：
  - 這些證券**不在** A2 的 `security_type_evidence`（官方類型證據不完整）。
  - 已證實上櫃普通股 1591、4966、6741 不在類型證據中。
- F24B 的 `isin_classify` 已改用 ISIN 格式判定；本案把 A2 一併修正，並**共用同一個判定**（單一來源）。

## 2. 修正

- `security_master.py`：
  - 匯入 `isin_classify`，用其 `ISIN_RE`（`^[A-Z]{2}[A-Z0-9]{9}[0-9]$`）判資料列，取代 `startswith("TW")`。
  - 建置相依清單（manifest `build_time_dependencies`）加入 `isin_classify.py`。
- 不改其他邏輯。

## 3. 重建與驗證

重建：`20261117T152140Z_9b16`（與舊 `20261117T114137Z_c48e` 對照）。

**類型證據補全**：
| | 修正前（c48e） | 修正後（9b16） |
|---|---|---|
| security_type_evidence 總筆數 | 57,034 | 57,157（＋123） |
| 其中上櫃 | 14,049 | 14,079（＋30 KYG） |
| 1591／4966／6741 在內 | 否 | **是** |

**無回歸**：segments 5,661、全部 8 類排除數、各事件數、daily_view 21,351,778 列——**修正前後完全相同**，唯一差異是類型證據補全。

**檢查**：
- A2 測試 `tests/security_master_check.py` 全部通過。
- A2 驗證報告 `security_master_report.py` 8 項整合檢查全部通過（含「類別未知但無 TYPE_UNKNOWN_ON_DATE 的區段日＝0」）。

## 4. 一個要講清楚的既有特性（非本修正造成）

- `TYPE_UNKNOWN_ON_DATE` 排除數＝區段數 5,661（修正前後相同）：**每個區段整段都標類型未知**。
- 原因：ISIN 快照擷取於 **2026-11-14（星期六，非交易日）**，其證據日不對應任何交易日，故無法把任一交易日移出「類型未知」範圍。這對**所有**代號一致，是既有行為，**不是**本修正引入。
- 意義：本修正讓官方類型證據**完整**（含境外註冊），但 A2 目前仍**沒有逐交易日的類型涵蓋**；逐日類型要能生效，需有對應交易日或多日的官方快照（呼應 F24 §5、F24B 的快照非逐日限制）。此點維持保守、未誇大。

## 5. 提交與狀態

- 程式修正提交後，9b16 這版建置是以修正後程式產出（manifest 記 `isin_classify.py` 相依；建置當下 security_master.py 為未提交狀態，提交後程式雜湊固定）。
- 衍生建置在 `TS_DATA/derived/security_master/`（不進 git）。

## 6. 請 Codex 判定

1. 修正（改用 ISIN 格式判列、共用 isin_classify.ISIN_RE、加建置相依）是否恰當、有無副作用。
2. 第 3 節「無回歸、僅類型證據補全」的驗證是否足夠。
3. 第 4 節對「TYPE_UNKNOWN 不變＝快照為非交易日」的說明是否正確、無誇大。
4. 最後一行請寫「F25 判定：可結案」或「F25 判定：需修正後再審」。
