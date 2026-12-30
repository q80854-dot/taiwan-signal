# Taiwan Signal｜給 AI 協作者的專案說明

台股波段研究網站：Flask（`app.py`）＋單頁前端（原始檔 `templates/dashboard/`，產物 `templates/dashboard.html`），部署在 Render
（gunicorn 1 worker × 12 threads，APScheduler 跑在同一程序），資料庫 Postgres。
回覆與文件一律用**繁體中文**；日期、時段一律用**台北時間**。

## 專案定位（站主 12/30；已確認，不要重複詢問）

個人自主研發的**私人金融研究系統**：AI 金融研究、量化分析、金融資訊整合。目標是免費、私人使用、最多 30 人的情境下，
做到商業級穩定性、機構級資料品質、高效能與高安全性。
- **營運**：個人研究與少數成員使用，會員上限 30 位（站主 12/31 由 15 位調整；`members.MEMBER_CAP`，額滿不收新帳號）。**不做邀請名單**（站主 12/30 後續指示）。不收會員費、訂閱費，不做付費解鎖，
  不販售行情、不以盤中報價營利、不轉售第三方行情。目前沒有商業收費計畫。
- 「商業級、機構級」指技術成熟度、穩定性、資安、資料品質、效能與研究能力，**不可推論為商業收費計畫**。
- **會員制度**只用於身分驗證、存取權限、個人化設定、自選股、個人研究紀錄、系統安全、使用量控制、防止未授權存取；
  會員不等於付費客戶。
- **優先順序（站主 12/30）**：先把穩定度、資料正確性、資安防禦做到商業級平台的水準，再加新功能。
- **盤中報價**：規劃開放給會員，依現有來源與**實際授權範圍**執行。範圍：即時行情、成交價量、漲跌幅、分時走勢、
  即時 K 線、五檔、自選股即時更新、報價異常偵測、來源與更新時間、中斷自動恢復、多人同時使用的效能。
- **授權判斷**：不得因為有會員制度就推論為商業收費平台；也不得因為免費就推論有行情再傳輸權。
  即時、延遲、歷史、衍生資料的使用權限分開確認；授權未確認的真實行情一律用功能開關關著。
- **自主解決**：不以「請自行詢問證交所」作為預設回答。先查官方規範與供應商條款、分析實際資料流向、找合法替代方案、
  比較成本與技術限制、提出可立即執行的工程方案（優先找不必額外簽約的合規做法，也評估會員自行串接本人的行情帳戶）。
  真的缺外部授權或必要資訊時才**集中一次**提問，並附：資料來源、限制條文、官方網址、受影響功能、缺少的授權、替代方案、
  是否真的需要聯絡對方。事實與規範沒變，同一個問題不再問。
- **授權確認前照樣先做**：前後端架構、會員權限、報價介面、WebSocket 通訊架構、快取、模擬行情測試、壓力測試、
  資安與異常監控、來源切換。不因單一來源的授權問題停下其他工作。
- 不得擅自刪除既有功能或降低技術能力；不得擅自購買服務、簽約或產生額外費用。回報要附實際測試結果與尚未解決的具體問題。

## 絕對規則（違反就是事故）

1. **資料不可造假。** 抓不到就顯示「—」，不補假值、不補中性值；舊資料必須照實標出資料日期，
   不可當成今天的資料呈現。資料來源以官方（證交所、櫃買中心、期交所、公開資訊觀測站）或權威來源為準。
2. **策略不可擅改。** `strategy_version._TRACKED` 內的常數、選股、評分、門檻、風控，任何改動都要
   使用者核准，並寫 `docs/ai-governance/DECISION_LOG.md` 與 `CHANGE_CONTROL.md`。
   目前 `config_hash` 應為 `f233cd85a876`；不要把新旗標加進 `_TRACKED`。
   `tests/test_champion_freeze.py` 會擋未核准的變動。
3. **會員與站主分流。** Telegram 只給站主；系統問題、告警、維運資訊只有站主看得到。
   會員只看到市場公告與自己的自選股公告；每人自選股內容彼此不可見（站主也不看）。
4. **不要求使用者貼上金鑰。** 金鑰由使用者自己在 Render 設定；程式只讀環境變數。
5. **不 force-push、不改寫別人的歷史。** `main` 只透過 PR squash 合併。
6. **部署時段。** 合併到 `main`＝部署（重啟約 2 分鐘）。交易日建議 14:20–16:00：避開 09:00–13:35
   （新舊實例重疊會讓 MIS 請求加倍）與 13:30–14:10（收盤定案時段），也避開正在跑的掃描與報告
   （06:00、08:20、16:30、18:30、22:00 掃描，21:35 盤後報告）。
   **休市期間（週末、官方休市表上的國定假日）不用避開上述時段**（站主 12/06）：排程只在週一至週五，
   國定假日由官方休市表判斷，這些掃描與報告都不執行，可以照常部署。
   颱風等**臨時休市**例外：要系統偵測到停班公告才會跳過（公告查詢失敗時 06:00 掃描、21:35 報告仍可能照跑），
   部署前先確認維運中心顯示「休市」，否則照交易日規則避開。
   唯一要留意的是休市結束後第一個交易日：部署要在當天 06:00 掃描前完成（建議前一晚 24:00 前開始），
   06:00 起恢復交易日規則。
   **穩定度與資安的修正（站主 12/30）**：不計入每日部署次數上限（其他變更交易日一天最多 5 次），只要避開盤中
   （09:00–14:10，含收盤定案）與上述掃描、報告時段，任何時間都可以上線；檢查全綠、間隔 10 分鐘、上線後驗證照舊。
   **自動部署（站主 12/10 核准）**：PR 加上 `auto-deploy` 標籤＝站主批准；`.github/workflows/auto-deploy.yml` 定時執行
   `scripts/auto_deploy.py`，在 CI 全綠（pytest、pip-audit、browser 都要存在且成功）、已跟上 main、部署時段內（交易日 14:20–15:45 開始，休市日任何時間）、
   main 上次變更已過 10 分鐘時，一次合併 1 個。只有 repo 管理員加的標籤才算；加 `hold` 標籤可暫停；改到 `.github/workflows`
   的 PR 不會自動合併。Agent 不得自己加 `auto-deploy` 標籤。
   **批准綁定版本（12/24）**：標籤必須加在該分支最後一次推送之後（以 GitHub 推送事件時間判斷）；加標籤後再有推送
   （含 Update branch、Dependabot rebase）就要重新加標籤；fork 來的 PR 一律不自動部署。
7. **不碰 `taiwan-signal-pg-upgrade-clone-*` 這個資料庫**（不查詢、不刪除）。

## 常用指令

```bash
# 全套測試（約 3 分鐘；瀏覽器測試與一項需要外網的測試另外跑）
python -m pytest -q -p no:warnings --ignore=tests/test_landing_browser.py \
  --deselect tests/test_finmind_data.py::test_stock_pack_rejects_bad_code_and_survives_empty
```

CI：`.github/workflows/tests.yml`，每次 push／PR 跑 pytest，綠燈才可合併。

```bash
# 改首頁：只改 templates/dashboard/ 底下的分段檔，改完重新產生 dashboard.html（兩者都要提交）
python scripts/build_dashboard.py           # --check 只檢查是否一致
```
直接改 `templates/dashboard.html` 會讓 `tests/test_dashboard_build.py` 失敗。新增 `.js` 分段時，
切點要落在最上層敘述之間（每段都要能單獨通過 `node --check`）。大檔接著切時序號後加一個小寫字母
（例如 `35a-`、`35b-`，排在同號原檔之後）；測試要讀某段時用 `tests/_appsrc.py` 的 `dashboard_part()`（連同字母段一起讀）。分段檔一律 UTF-8（不帶 BOM）、LF 換行。
`.html` 分段也照這個規則切（12/20：`11a`～`11c`、`13a`、`15a`～`15b`、`17a`、`20a`～`20e`），切點落在樣式規則之間或頁面區塊之間；
樣式段可能接續上一段的 `<style>`。12/20 另新增：`15c`（基本面雷達專屬樣式，選擇器一律 `#page-radar` 開頭）、
`16a`（全站質感層，只覆蓋不改舊層）、`34a-radar.js`（雷達名單、摘要面板）。站主更新紀錄在 `20b`～`20d`（新的一條寫在 `20b` 最上面），
`<!--owner-only:start` 在 `20b`、`end` 在 `20d`，中間這幾段整段都只送給站主。
- 12/28 新介面新增的分段（站主同意補進這裡）：`16b-style-frame`（全站變數、頂列、手機底部列、「更多」面板、搜尋視窗，class 用 `nv-`）、
  `16c-style-overview`（總覽，`ovk-`）、`16d-style-stock`（個股頁）、`16e-style-market`（市場各頁與自選股，`mp-`、`wt-`）、`16f-style-feed`（與我相關，`mf-`）、
  `16g-style-rest`（其餘會員頁，頁面 div 加 `rs`，文字頁再加 `rs-tx`）、`16h-style-owner`（站主頁，頁面 div 加 `rs ow`，整段只送給站主）、
  `16i-style-stage`（滿版黑段：每頁一張主圖，區塊加 `sg`；色彩變數在這段內換成深色值，圖表一律讀變數）。
  `</head>` 全站只能有一個，放在最後一個樣式段（目前 16i）的最後一行、站主標記之外；之後再加樣式段要把它移到新的最後一段。
- `38a-frame.js`：導覽對應、面板、快捷鍵。新增頁面要登記 `NV_GRP`／`NV_MAIN`，並在 `17-body-pages.html` 的「更多」面板放入口；站主頁加 `own-only`、登記 `_OWN_PAGES`（31），並用站主標記包住。
- `41b-overview-daily.js` 讀 `/api/market/daily`，舊版後端退回原本幾支。選取狀態：主選單用底線，分頁用淡色底（`--pill`），金色只給「目前位置」；中文字型用裝置內建，不下載。
- 頁面標題旁的一句話用 `pgSay(id, html)`（外部文字先過 `v5E`）；站主頁共用 `dgTodo()`（需要處理的事）、`owT()`（手機表格一筆一塊）、`.ow-d`（收合）。最上層的函式與常數不可重名。
- 會員版不含站主標記內的內容：兩種身分都會用到的函式要放在標記外面，否則會員頁會缺函式。
- 新的瀏覽器測試檔名不以 `test_` 開頭，由 `tests/test_ux_devices_1220_browser.py` 匯入；`__all__` 放在檔尾。
- 合併衝突：只解分段檔的衝突，`dashboard.html` 不要手動解，解完分段後重新產生。
- 拆檔前開的分支（只改了 `dashboard.html`）：把它的 diff 移植到對應的分段檔再重新產生，不可直接覆蓋產物。
- 審查意見或舊紀錄寫的 `dashboard.html:行號`，要先對應到分段檔再改；測試失敗時要改的是分段檔。

## 架構地圖

| 檔案 | 職責 |
|---|---|
| `app.py` | 共用小工具、會員與訊號等核心路由、排程接線 `setup_scheduler()`（哪個工作幾點跑） |
| `routes/*.py` | 從 app.py 搬出的路由：`admin`（站主 API）、`learning`、`backtest`、`diagnostics`、`market`（行情／盤中）、`research`（個股研究／財報／AI 報告）、`public`（免登入端點）。全域名稱一律寫 `_core.名稱`（呼叫當下才查 app），模組層級只放函式；新增模組要登記到 app.py 匯入清單、`tests/_appsrc.py` 的 `_ROUTE_FILES` 與 `tests/test_routes_split_1205.py` 的 `ROUTE_MODULES` |
| `live_quote.py`、`48-live-quote.js` | 盤中即時報價（12/30）：每個人用自己的富果金鑰，瀏覽器直連，行情與金鑰不經過本站；後端只管開關（meta `live_quote_mode`，預設 off）與首頁安全標頭。價格用 `closePrice`，`lastPrice`／`change` 含試撮不可用。測試用 `tests/fugle_sim.py` 模擬富果，正式環境不會連模擬伺服器 |
| `req_budget.py` | 網頁請求等外部來源的時間上限（12/20）：`run(key, fn, budget)` 背景抓、同一份資料同時只抓一份，等不到丟 `Pending`；`kick()` 只排背景更新；`in_request()` 判斷是否網頁請求（排程、掃描照舊同步）。app.py 的 `_bounded_payload`／`_pending_response` 是端點用的外殼 |
| `scheduled_jobs.py` | 排程工作本體（`job_*`）、排程器物件、站主告警小工具（`_notify_owner`／`_alert_once`／`_job_failed`）。app.py 以同名重新匯出；本模組不可 import app。測試要替換工作裡呼叫的函式時 monkeypatch `scheduled_jobs`；測試讀程式原始碼用 `tests/_appsrc.py` 的 `app_source()` |
| `templates/dashboard/*` | 全部前端的**原始檔**，依段落分檔（`00` 頁首、`1x` 樣式、`20` 版面、`3x`～`4x` 主程式、`90` 結尾） |
| `templates/dashboard.html` | 由上列分段檔串接產生的**產物**（會員頁、站主「系統工具」頁 `page-diag`）；正式環境與測試讀它 |
| `scanner.py`、`signal_engine.py`、`risk_manager.py` | 掃描、訊號、風控（Champion，受凍結保護） |
| `data_fetcher.py`、`realtime.py`、`taifex.py`、`fundamentals.py`、`finmind*.py`、`official_pack.py` | 資料抓取（K 線、MIS 即時報價、期交所、財報、FinMind 與官方補位） |
| `engine/*.py` | 資料引擎（12/26，階段 2，只記錄、預設關閉）：官方原始檔、版本差異、資料日帳本、應有清單、唯讀盤點、掃描取樣。不寫正式資料表；掃描、訊號、會員頁不可讀它。新增資料集只在 `engine/catalog.py` 加一筆。開關：`DATA_ENGINE_OBSERVE`、`DATA_ENGINE_PROFILE` |
| `freshness.py`、`health.py`、`data_quality.py` | 資料新鮮度、健檢、品質檢查 |
| `members.py`、`admin_auth.py`、`protect.py` | 會員、站主登入（失敗鎖定）、存取保護 |
| `security_rules.py`、`security_selftest.py`、`security_events.py`、`security_weekly.py`、`vuln_watch.py` | 資安自我檢查與學習（12/27，站主）：固定規則與上限（改了要換 `EXPECTED_HASH`、附站主核准）、每日防護檢查、沒登入請求的觀察與平常值（**只觀察，不封鎖**，`SEC_AUTO=off` 可關）、週報、套件弱點比對（OSV.dev，只送套件名與版本）。新的不用登入的端點要同步 `security_rules.PUBLIC_GET` |
| `op_confirm.py` | 重大操作本人確認（12/27）：`stepup.required` 做完就通知站主，回「不是我」凍結站主帳號、存證據（`op_evidence` 只能新增）、寄證據包。新的重大操作掛 `stepup.required` 就會一起通知；連結只能放在信與站主 Telegram，不可寫進網頁通知。說明見 `docs/ops/OWNER_CONFIRM.md` |
| `op_trace.py`、`op_report.py` | 本人確認的來源線索、站主使用足跡（`op_trail`，只記路由與次數）、公開登記資料查詢（官方登記機構、RIPE NCC、Tor 出口名單）；證據包排版 |
| `state_store.py` | Postgres 存取（meta、訊號、快照） |
| `llm.py` | LLM 呼叫，Gemini 失敗依序換下一家（Groq、Anthropic，需金鑰） |
| `shadow.py`、`challenger.py`、`learning_model.py` | 影子／挑戰者策略，只記錄、不影響正式訊號 |
| `telegram_bot.py`、`delivery.py` | 站主通知、推播投遞帳本 |

## 外部來源注意事項

- **MIS（即時報價）**：全域節流 1.7 秒、3 個 worker、每批 50 檔；連續 2 批失敗跳斷路，
  盤中冷卻最多 5 分鐘。雲端開發環境的 IP 會被 MIS WAF 擋，**不能在沙箱做線上測試**，只能用單元測試。
- 期交所、證交所資料有公布時間；提早試抓只用「指定日期、未公布回空」的端點，不誤存舊資料。
- **網頁請求不陪外部來源久等（12/20）**：端點要抓外部資料時走 `req_budget`（或 `_bounded_payload`），等待上限約 4～8 秒；
  等不到回上次成功的資料並標 `stale`＋取得時間（資料日期照實保留），沒有就回 503 `load_pending`（前端自動再試），不回空值或假值。
  新的外部抓取若在請求路徑上，比照辦理並在 `_WARM_STEPS` 評估是否預熱；預熱不可碰 MIS。前端 `/api` GET 預設 20 秒逾時（`30-core.js`）。

## 治理文件

`docs/ai-governance/`：`AI_WORKFLOW.md`（流程、風險標籤）、`CHANGE_CONTROL.md`（凍結與核准）、
`DECISION_LOG.md`、`DATA_DICTIONARY.md`、`STRATEGY_ARCHITECTURE.md`、`SYSTEM_BASELINE.md`。
`docs/ops/`：資料備援稽核、監控設定。

## PR 格式

依 `.github/pull_request_template.md`：風險標籤／目的與範圍／受影響檔案、API、資料表／
測試與 CI／安全、效能影響／Rollback 步驟。每項修正說明依據（實測數據、log、官方文件）。
