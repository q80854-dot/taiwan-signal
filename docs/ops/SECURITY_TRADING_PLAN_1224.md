# 資安優先的完整規劃：TOTP、交易隔離、LINE 通知、富邦 API 半自動／全自動下單

> 2026-12-24（台北時間）草案。依站主 12/24 指示：**先把資安做好 → 再做 LINE → 再做半自動 → 最後全自動**。
> 本文件只是規劃，不改程式、不動策略（`config_hash` `f233cd85a876` 不變）。每一階段開工前仍要站主核准；
> 碰到下單、風控的部分另寫 DECISION_LOG／CHANGE_CONTROL。
>
> 依據：① 現有程式盤點（附檔案:行號，見第 2 節）；② 外部資料查證（附來源，見第 9 節；查不到的標「未證實」）；
> ③ Codex 獨立威脅模型（見附錄 A）。

---

## 1. 結論先講

1. **交易要和網站其他部分完全隔離**：只認站主一個 Google 帳號 ID（不是 email），進交易頁要重新 Google 登入＋後台密碼＋6 位數 30 秒滾動碼（TOTP），
   每一筆下單再驗一次碼；交易頁是獨立頁面、最嚴格的瀏覽器安全設定（不允許頁面內嵌腳本）。
2. **券商憑證不放雲端**（建議）：富邦 API 登入一定要 .pfx 憑證；Render 對外 IP 是同區共用網段，IP 白名單擋不住同區其他用戶；
   要固定 IP 得付費。建議**下單程式放在站主自己在台灣的電腦**（舊筆電、迷你電腦或樹莓派都行），雲端只發「待確認的指令」，
   本機程式主動來拿、驗簽、自己再檢查一次限額才送單。憑證不出家門、不用開任何對外連入的埠、台灣 IP 也順便解決 MIS 被擋。
3. **先補現有缺口**：盤點出 10 項，其中 3 項嚴重（後台第二層預設是關的、站主用 email 判定、全站允許內嵌腳本）。這些不補，加 TOTP 也擋不住。
4. **LINE 用官方帳號 Messaging API**（LINE Notify 已於 2025-03-31 停止）。免費方案每月只有 200 則（整個帳號共用），要省著用；
   綁定用 LINE 官方的 Account Link 流程；收訊入口一定要驗簽章。
5. **法規風險要先處理**：替別人下單＝全權委託（代客操作）；收費（含贊助）提供個股建議可能被認定為投顧業務，
   有判例認定「程式自動篩選排序」也算推介。**自動下單只限站主本人帳戶**；開放給其他人之前要先請律師評估，並重新檢視贊助模式。

---

## 2. 現況盤點：加入下單前必須先補的缺口

（唯讀盤點，行號以 2026-12-24 main 為準）

| # | 嚴重度 | 缺口 | 證據 | 修法 |
|---|---|---|---|---|
| G1 | 嚴重 | 後台第二層 `ADMIN_AUTH_REQUIRED` 預設 `"0"`，沒開時 `authed()` 一律通過 | admin_auth.py:24 | 交易功能另設獨立的第二層，**一律 fail-closed**，不沿用這個開關 |
| G2 | 嚴重 | 站主用 email 判定，沒綁 Google sub；OAuth 沒要求重新登入 | members.py:815、826、1276 | 新增 `OWNER_SUB`（交易用 `TRADING_OWNER_SUB`），email 與 sub 都吻合才算；進交易頁用 `max_age`／`prompt=login` 強制重新登入 |
| G3 | 嚴重 | CSP 的 script-src 含 `'unsafe-inline'`，前端有 353 處 innerHTML | app.py:1320 | 交易頁獨立模板、nonce 型 CSP、不用 innerHTML；全站逐步移除 unsafe-inline |
| G4 | 高 | 會員單次登出只刪瀏覽器 cookie，複製出去的 cookie 還能用 30 天 | members.py:1370–1374 | 單次登出也在伺服器端作廢；交易用 cookie 加 `__Host-` 前綴、短效期 |
| G5 | 高 | 後台 cookie 簽章金鑰＝sha256(字首\|密碼\|ADMIN_SESSION_SECRET)，沒慢速雜湊；未設 secret 時可離線猜密碼 | admin_auth.py:70–72 | 強制設定 `ADMIN_SESSION_SECRET`（或伺服器隨機金鑰）；健檢缺設定時判定失敗 |
| G6 | 高 | 稽核紀錄只寫 log，沒存 DB、無法防竄改；會員停權／後台登入沒紀錄 | app.py:1276、members.py:1489–1625 | 新增只能新增的稽核表（雜湊鏈），涵蓋後台登入、會員管理、所有交易動作，不寫金鑰 |
| G7 | 中 | IP 判斷優先信任 `CF-Connecting-IP`，若 Render 邊緣不覆寫可被偽造、繞過每 IP 限制 | protect.py:91、admin_auth.py:198 | 先實測，再統一成一個 `client_ip()` |
| G8 | 中 | 少數寫入端點沒有 `X-TS` 防跨站：`/api/watchlist` POST/DELETE、`/api/admin/ping`、`/api/admin/logout` | app.py:1685、routes/admin.py:129、134 | 補上 |
| G9 | 中 | Telegram 檢查 `chat.id` 不是 `from.id`；`/api/webhook/set` 未設 `WEBHOOK_ADMIN_SECRET` 時用 bot token 當憑證 | telegram_bot.py:1166、app.py:4150 | 改檢查 `from.id`＋只收私訊；`WEBHOOK_ADMIN_SECRET` 必填；**Telegram 永遠不加下單指令** |
| G10 | 低 | 心跳端點接受 `?key=`（金鑰進平台請求日誌）；`_unhandled` 把例外字串送 Telegram 可能夾帶金鑰 | app.py:1450 | 停用 `?key=`；送 Telegram 前遮蔽 |

已檢查、無缺口：Google `email_verified` 必須為 true；每次登入重發 cookie（無 fixation）；後台 cookie 旗標與撤銷；
全域錯誤處理回固定訊息；日誌遮蔽 bot token；requirements 版本已固定、CI 跑 pip-audit。

---

## 3. 目標架構

```
┌────────────── 雲端（Render，新加坡）──────────────┐        ┌──── 站主家中（台灣 IP）────┐
│ 網站（會員頁、站主頁）                               │        │ 本機下單程式（trade-agent） │
│   └ 交易頁（獨立模板＋嚴格 CSP，只給 TRADING_OWNER_SUB）│        │  - 富邦 .pfx 憑證只在這裡   │
│ 交易服務層 trade_*.py                               │ ◀────  │  - 每 2～5 秒主動來拿指令   │
│   - 待確認指令表（站主 TOTP 確認後才變成「可執行」）   │  HTTPS │  - 驗雲端簽章、檢查到期時間  │
│   - 簽章（Ed25519），指令有效期 60 秒、唯一 ID        │  只出不進│  - 本機再檢查一次限額       │
│   - 稽核表（只能新增、雜湊鏈）                        │ ────▶  │  - 送富邦、回報成交／庫存   │
│   - 一鍵全停（雲端）                                  │  回報   │  - 本機一鍵全停（拔網路也算）│
└────────────────────────────────────────────────┘        └──────────────────────────┘
```

**為什麼這樣切**
- 雲端被入侵 → 攻擊者最多能產生「指令」，但沒有站主 TOTP 就無法變成「可執行」；就算偽造了，本機程式還有自己的限額，而且雲端沒有憑證可偷。
- 本機程式只對外連線、不開任何埠，家裡路由器不用設定。
- 富邦行情（如果連得上）也在本機抓，只回傳給站主自己看（**富邦條款禁止轉給第三人**）。

**替代方案（不建議，列出來供比較）**：雲端直接下單。需要把 .pfx 放 Render Secret Files，且要付費買 Dedicated IP 才能做到真正的 IP 白名單（Pro 方案＋另外月費）。
富邦是否擋海外 IP 也還沒證實。

---

## 4. 階段與驗收條件

每一階段都：先寫測試 → 全套測試與 CI 綠燈 → 站主核准 → 部署時段合併。驗收條件都能寫成自動測試。

### S 階段：資安地基（最先做，不涉及交易）

| 步驟 | 內容 | 驗收條件 |
|---|---|---|
| S1 | 站主綁 Google sub：`OWNER_SUB`／`TRADING_OWNER_SUB` | email 對但 sub 不對 → 不是站主；sub 未設定 → 交易功能整個關閉（fail-closed） |
| S2 | TOTP 模組 `trade_auth.py`（pyotp，SHA1、6 位、30 秒） | 正確碼通過；同一碼第二次拒絕（存最後接受的時間步，Postgres 原子更新）；只接受目前與前 1 步；連錯 5 次鎖 15 分鐘並通知站主 |
| S3 | TOTP 種子加密保存（金鑰在環境變數 `TOTP_ENC_KEY`）；綁定要先驗一次才啟用；10 組備援碼只存雜湊、用過即失效 | 資料庫裡看不到明文種子；種子綁定後任何 API 都不再回傳；備援碼第二次使用被拒 |
| S4 | 交易用 step-up session：伺服器端保存、綁定 sub＋會員 sess_ver、閒置 5 分鐘、絕對 15 分鐘 | 會員登出／強制登出所有裝置 → step-up 立即失效；cookie 複製到另一個瀏覽器（不同 sess_ver）無效 |
| S5 | 補 G4～G10 | 各自一條測試（例如：單次登出後舊 cookie 401；`/api/watchlist` 無 X-TS 被拒；Telegram 群組成員下 `/fill` 被拒） |
| S6 | 稽核表 `audit_log`（只能新增、每列含上一列雜湊） | 竄改任一列 → 驗證程式找得到斷點；紀錄裡沒有金鑰、TOTP 碼、憑證密碼 |
| S7 | 交易頁骨架：獨立模板、nonce CSP、無 innerHTML、非站主一律 404 | 會員、未登入、站主但沒過 TOTP → 都拿不到交易頁 HTML；回應標頭的 CSP 不含 `unsafe-inline` |
| S8 | 之後加綁 passkey（WebAuthn，py_webauthn）作為更強的因子 | 選做 |

### L 階段：LINE 到價提醒

| 步驟 | 內容 | 驗收條件 |
|---|---|---|
| L1 | LINE 官方帳號（免費輕用量）＋Messaging API；channel secret／token 由站主設在 Render | — |
| L2 | 收訊入口驗 `x-line-signature`（對原始 body 做 HMAC-SHA256、base64、固定時間比較） | 簽章錯或缺 → 400 且不處理；body 被改一個字 → 拒絕 |
| L3 | 綁定用 LINE 官方 Account Link：linkToken 10 分鐘、nonce ≥128 bit 一次性；會員先在本站登入 | 同一 nonce 第二次使用被拒；未登入不能綁；解除綁定後不再推播 |
| L4 | 額度管理：同時到價合併一則、每人每日上限、本月用量顯示在站主頁、額度不足改網頁通知並照實標示 | 額度用完時不送 LINE、網頁通知標「LINE 額度已滿」 |
| L5 | 個資告知：綁定頁寫明蒐集目的（到價通知）、保存期間、如何解除 | 頁面文字存在；解除綁定會刪除 userId |
| L6 | 通知內容：股票代號、到價方向、時間、價格來源（是否顯示 MIS 價格由站主決定，見第 7 節） | — |

### T0 階段：富邦唯讀（庫存、未實現損益、餘額、行情）

| 步驟 | 內容 | 驗收條件 |
|---|---|---|
| T0-1 | 站主申請富邦 API：憑證、API 風險聲明書、連線測試；API Key **只開帳務＋行情** | 先在富邦測試環境跑通 |
| T0-2 | 本機程式：登入、讀庫存／餘額／未實現損益，簽章後回傳雲端；雲端只給站主看 | 會員 API 拿不到任何帳務資料；回傳資料標資料時間，超過 2 分鐘標「過期」 |
| T0-3 | 富邦行情只給站主（不轉會員） | 會員頁面的報價來源不含富邦 |
| T0-4 | 遵守富邦限制：帳務查詢 ≤5 次/秒、行情 HTTP ≤300 次/分 | 本機節流器測試 |

### T1 階段：半自動（每一筆都要站主確認）

| 步驟 | 內容 | 驗收條件 |
|---|---|---|
| T1-1 | 系統依訊號產生「建議委託」，**不會自己送出** | 沒有站主確認的指令永遠不會被本機程式執行 |
| T1-2 | 站主在交易頁確認：顯示股票、方向、價格、股數、金額，輸入 TOTP 才變成「可執行」 | TOTP 錯 → 不可執行；同一指令確認兩次只產生一筆 |
| T1-3 | 指令：唯一 ID、雲端 Ed25519 簽章、60 秒有效 | 過期、簽章錯、ID 重複 → 本機拒絕並寫稽核 |
| T1-4 | 下單前風控（雲端與本機各做一次）：單筆金額、每日筆數、每日金額、每日虧損上限；白名單股票；價格偏離今日參考價過大拒單；09:00–09:05、13:25 之後不送 | 每個上限一條測試；超限一律拒單、不自動改量 |
| T1-5 | 一鍵全停：雲端按鈕＋本機開關；全停時撤銷所有掛單 | 全停後任何指令都被拒，直到站主用 TOTP 解除 |
| T1-6 | 回報與對帳：成交回報即時回傳；盤後與券商帳務對帳，不一致就全停並 Telegram 通知站主 | 模擬對帳不一致 → 自動全停 |
| T1-7 | 斷線保護：本機與雲端失聯超過 N 秒 → 本機停止接新指令 | 模擬斷線測試 |

T1 會碰到風控邏輯：依 CHANGE_CONTROL，上限數字、白名單、哪些訊號可以產生建議，都要站主核准並記 DECISION_LOG。

### T2 階段：全自動（限額內）

- 先在**影子模式**跑至少 20 個交易日：只記錄「如果自動會下什麼單」，和實際訊號、實際成交比對，不送單。
- 上線後只在限額內自動送單；任何超限、異常、對帳不一致都退回半自動並通知站主。
- 上限比半自動更嚴（建議從單筆小額開始），每次放寬都要站主核准。

### T3 階段：其他會員（先不做）

- **前置條件：律師評估**（見第 6 節）。
- 做法只採「會員在自己電腦跑本機程式、憑證留在他那邊」，伺服器不保存任何會員的券商憑證、不替會員下單。
- 每位會員的設定與紀錄都綁自己的帳號 ID，互相不可見，站主也不看（與自選股原則一致）。

---

## 5. 金鑰與秘密

| 秘密 | 放哪裡 | 誰能讀 |
|---|---|---|
| 富邦 .pfx 憑證、憑證密碼、API Key／Secret | **站主本機**（建議方案）；替代方案才放 Render Secret Files | 只有本機程式 |
| `TOTP_ENC_KEY`（加密 TOTP 種子） | Render 環境變數 | 只有 trade_auth 模組 |
| 雲端簽章私鑰（Ed25519） | Render 環境變數 | 只有交易服務層；本機程式只存公鑰 |
| 本機程式回報用金鑰 | 兩邊各存一份（環境變數／本機檔案） | — |
| LINE channel secret／access token | Render 環境變數 | 只有 LINE 模組 |

原則：都由站主自己設定，不貼到對話裡；程式不印出、不寫日誌；健檢只顯示「已設定／未設定」。
新增套件：`pyotp`、`cryptography`（固定版本，CI 跑 pip-audit）。

---

## 6. 法規提醒（不是法律意見）

- 投信投顧法：收取報酬並提供分析意見或推介建議＝投顧業務；替客戶執行交易＝全權委託；未經許可最重 5 年徒刑併科罰金（第 4、5、107 條）。
- 判例（雲林地院 114 金簡 161，2025-10-28）：收費看盤平台用程式自動篩選、排序個股，被認定具實質推介功能。
- 最高法院見解：贊助、訂閱也可能被認定為報酬。
- 因此：**自動下單只限站主本人帳戶**；T3 開放前、以及現有「贊助」模式，都建議先請律師評估。
- 個人用自己帳戶以 API 交易：簽券商 API 風險聲明書、完成連線測試即可；程式錯誤造成的錯帳由投資人自負。

---

## 7. 要站主決定的事

1. 下單程式放哪：**本機（建議，免費、憑證不上雲）**還是雲端（要付費固定 IP）？本機的話用哪台電腦？
2. 富邦是否限制海外 IP、白名單是否接受網段：建議寫信問富邦（pm.trading.sec@fubon.com）。
3. LINE 通知要不要寫實際價格（MIS 盤中價送出網站外，與 12/22「MIS 只給站主」的決定較不一致）。
4. T1 的各項上限數字（單筆金額、每日筆數、每日金額、每日虧損、白名單）。
5. 是否請律師評估贊助模式與 T3。

---

## 8. 時程建議

| 順序 | 內容 | 前置 |
|---|---|---|
| 1 | S1～S7 資安地基 | 站主核准本規劃 |
| 2 | L1～L6 LINE | S 完成；站主建好 LINE 官方帳號 |
| 3 | T0 富邦唯讀 | S 完成；站主申請富邦 API、決定第 7 節第 1 點 |
| 4 | T1 半自動 | T0 穩定 2 週；站主核准上限數字 |
| 5 | T2 全自動 | T1 穩定＋影子模式 20 個交易日 |
| 6 | T3 其他會員 | 律師評估 |

---

## 9. 來源

- RFC 6238（TOTP）：https://www.rfc-editor.org/rfc/rfc6238
- OWASP MFA Cheat Sheet：https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html
- pyotp 文件（verify_and_get_timecode 防重放）：https://pyauth.github.io/pyotp/
- 富邦新一代 API 文件：https://www.fbs.com.tw/TradeAPI/docs/welcome/ ；登入（API Key 仍需憑證）：https://www.fbs.com.tw/TradeAPI/docs/trading/library/python/login/loginAPIKey ；
  API Key 管理：https://www.fbs.com.tw/TradeAPI/docs/key/ ；交易限制：https://www.fbs.com.tw/TradeAPI/docs/trading/trade-rate-limit ；
  行情限制：https://www.fbs.com.tw/TradeAPI/docs/market-data/rate-limit ；行情授權聲明：https://www.fbs.com.tw/TradeAPI/docs/market-data/intro#statement ；
  相容性：https://www.fbs.com.tw/TradeAPI/docs/install-compatibility
- 富邦 API 升級新聞（權限分開、IP 限定）：https://money.udn.com/money/story/5613/9494806
- Render 對外 IP：https://render.com/docs/outbound-ip-addresses ；Dedicated IPs：https://render.com/docs/dedicated-ips ；
  Secret Files：https://render.com/docs/configure-environment-variables
- 投信投顧法：https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0400121
- 判例報導：https://n.yam.com/Article/20261222808675
- LINE Notify 結束服務：https://www.bnext.com.tw/article/88845/ ；LINE 官方帳號 2026 方案：https://tw.linebiz.com/column/LINEOA-2026-Price-Plan/ ；
  計費：https://developers.line.biz/en/docs/messaging-api/pricing/ ；簽章驗證：https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/ ；
  帳號連結：https://developers.line.biz/en/docs/messaging-api/linking-accounts/
- SEC Rule 15c3-5：https://www.law.cornell.edu/cfr/text/17/240.15c3-5

未證實（動工前要確認）：富邦 API 費用、是否限制海外 IP、白名單是否接受網段、測試環境是否完整模擬成交；
Render Secret Files 能否直接放二進位 .pfx；ASVS 5.0 相關章節原文。

---

## 附錄 A：Codex 威脅模型

（待補）
