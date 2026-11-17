# F24C 階段 1a 執行結果 第 2 版（2026-11-18，✅ Codex 第 2 輪判定：同意——先離線完成 D0-a，再另提 D0-b 範圍）

> 依 `F24C_STAGE1_SCOPE_20261118.md` 第 3 版執行一次。程式 commit `c921fe5`（Codex 程式審查第 5 輪判定可執行）。
> 輸出：`TS_DATA/datagov/stage1a/`（summary.json、manifest.jsonl、ledger.json）。
> 第 1 版經 Codex 審（`codex/codex_20261118_f24c_s1a_result_v1_*`）：需修正——「非封鎖」語氣過度、根因假設不完整、證據來源須區分。本版對照見 §6。

## 1. 結果

| 項目 | 內容 | 證據 |
|---|---|---|
| 認領核准 | 2026-11-17T18:03:39Z（UTC；台灣 11-18 02:03），核准已消耗 | summary.json `claim_token`；核准紀錄 `consumed=true` |
| 計數帳 | 1（**已計入額度的嘗試**，不是實際送出的 GET） | ledger.json |
| 停止階段 | 階段 B（TLS 交握），例外 `SSLCertVerificationError` | manifest 結果列 `phase=B_tls`、`status=null`、`sent_utc=null`，且無 `sending` 列 |
| 是否送出 HTTP GET | **否**：依程式順序，`sending` 列與 putrequest 都在 TLS 成功之後；本次無 `sending` 列 | manifest；`datagov_guard.py` 階段順序 |
| 是否取得 HTTP 回應 | 否 | manifest `status=null` |
| 停止處置 | 依範圍文件 §6「狀態未知」→ 持久停止，兩處寫入 `datagov_blocked.json` | 見 §4 |
| 是否接觸櫃買 | 否 | — |
| R2／R3 | 未執行 | summary.json |

**判讀**：**未觀察到 HTTP 層封鎖訊號；本次因 TLS 憑證驗證失敗而停止，無法判定網站是否有存取限制。**
結論措辭：在本次 1a 請求範圍內，未取得任何 data.gov.tw 內容；官方 API 說明尚未讀到（未讀到不代表不存在）。

## 2. 原因判讀（未證實）

**程式紀錄缺口**：守門只記錄例外類型，**沒記錄** `verify_code`／`verify_message`，因此無法從執行輸出判定原因。須補（§3 D0-a）。

**離線查核（另行查核所得，非執行輸出；2026-11-18 於同一台電腦，未連網）**：
- `python -c "import ssl,sys; ..."`：Python 3.14.3；`ssl.create_default_context()` 的 `VERIFY_X509_STRICT`＝開啟。
- PowerShell `Get-ChildItem Cert:\LocalMachine\Root, Cert:\CurrentUser\Root, Cert:\LocalMachine\CA | Where Subject -match 'C=TW'`：有 TWCA Root／TWCA Global Root、Chunghwa ePKI／ePKI G2／HiPKI G1、TaiCA Secure Root 等；**未見**台灣政府 Government Root Certification Authority（GRCA）。（Windows 根憑證可能於需要時才自動下載，Python 不會觸發。）
- `tpex_ssl.py` 顯示專案曾因櫃買憑證缺 SKI 而只關閉嚴格格式檢查；**只能佐證曾有此處理方式，不能證明本次原因相同。**

**待驗證假設（非完整清單，不得當結論）**：
- H1：憑證鏈需 Python 可見信任庫中沒有的根憑證（例如 GRCA，但**不得預設**）。
- H2：鏈至已信任根，但憑證格式不符嚴格模式。
- H3：伺服器未送出完整中繼憑證鏈。
- H4：憑證有效期或本機時間問題。
- H5：主機名稱不符。
- H6：本機或網路環境的 TLS 攔截（例如防毒或代理憑證替換）。

## 3. 下一步（依證據選擇；任何連網都須新範圍文件＋Codex 審＋核准）

**D0-a（離線，可先做）**：守門於 TLS 失敗時記錄 `verify_code`、`verify_message`（及例外字串），補測試，送 Codex 程式審查。

**D0-b（連網診斷，須另訂範圍並核准）**：
- 主機僅 `data.gov.tw`、連接埠 443、**連線 1 次、不重試**。
- **只做 TLS 交握，驗證保持開啟（CERT_REQUIRED＋主機名稱驗證）**，不送任何 HTTP 位元組。
- 記錄：`verify_code`、`verify_message`、例外字串、本機時間（UTC）、Python／OpenSSL 版本、當時 verify_flags；若交握成功，記錄對方憑證鏈摘要（主旨、簽發者、有效期、SHA-256 指紋），之後立即關閉。
- 守門規則照舊（停止紀錄、鎖、封鎖主機檢查）。**不關閉驗證取得憑證鏈。**

**依 D0-b 結果的處置（各自另訂範圍、Codex 審、核准；本文件不授權）**：

| 原因 | 處置 | 條件 |
|---|---|---|
| H2 嚴格格式 | **T1**：data.gov.tw **專用** SSL context，只關閉 `VERIFY_X509_STRICT`，保留 `CERT_REQUIRED` 與主機名稱驗證 | 須 D0-b 明確顯示為嚴格格式問題；**不匯入 `tpex_ssl.py`**（它會安裝全域 urllib opener） |
| H1 缺根憑證 | **T2**：從官方來源取得**實際需要的**根憑證，以獨立官方公告的指紋核對，只加入本程式專用 context（不改系統信任庫） | 須先確認實際憑證鏈需要哪張根；取得主機、請求額度、指紋核對來源皆須明列 |
| H3 缺中繼鏈 | 由官方來源取得該中繼憑證並核對後加入專用 context，或確認後放棄 | 同 T2 條件 |
| H4 時間 | 修正本機時間後重試 | — |
| H5／H6 | 停止並回報，不設法繞過 | H6 需檢查本機環境 |
| ✗ | 關閉憑證驗證（CERT_NONE）、改用其他主機或代理 | **不採用** |

## 4. 停止紀錄現況

- `D:\TaiwanSignalData\抓資料\_guard\datagov_blocked.json` 與 `%LOCALAPPDATA%\taiwan-signal\_guard\datagov_blocked.json`：**兩處皆由我於 2026-11-17T18:06:20Z 實際讀取核對**，內容相同（SHA-256 `314501a4…28b3ff`，兩檔一致），`utc` 為 `2026-11-17T18:03:39.730822+00:00`、原因「狀態未知：TLS 交握失敗（SSLCertVerificationError）」。
  （Codex 審查環境因權限無法讀取第二處；此為我方現況查核，非 Codex 獨立確認。）
- 任何 data.gov.tw 請求都被拒。**解除須使用者確認**（範圍 §6 與解除程式要求；TLS 原因不構成例外）；解除須綁定本次停止時間、新範圍文件與稽核紀錄。
- 解除**不會恢復**已消耗的 `F24C_STAGE1A` 核准；D0-b 與重跑 1a 都要新核准。
- `tpex_guard` 停止紀錄未被讀改。

## 5. 請 Codex 判定

1. §1 改為「未觀察到 HTTP 層封鎖訊號、無法判定存取限制」是否恰當；證據欄是否正確。
2. §2 假設清單與「另行查核」標示是否足夠。
3. §3 D0-a／D0-b 與依結果的處置表是否恰當、符合鐵則。
4. §4 停止紀錄證據表述與解除條件是否正確。
5. 最後一行請寫「F24C 1a 結果判定：同意（建議下一步：…）」或「F24C 1a 結果判定：需修正」。

## 6. Codex 第 1 輪必修對照

| # | 必修 | 本版處理 |
|---|---|---|
| 1 | 「非封鎖」改為未觀察到 HTTP 層封鎖、無法判定存取限制；帳本 1 是嘗試非 GET | §1 |
| 2 | 假設非完整、補其他可能原因；離線查核須附或標明另行查核；tpex_ssl 僅佐證 | §2 |
| 3 | D0 須訂主機、443、次數、禁 HTTP、禁重試、紀錄內容；T1 專用 context、不匯入 tpex_ssl；T2 先確認實際鏈；補中繼鏈、時間等方案 | §3 |
| 4 | 解除仍須使用者確認、綁定停止時間與新範圍；不恢復已消耗核准；第二處紀錄證據區分 | §4 |
