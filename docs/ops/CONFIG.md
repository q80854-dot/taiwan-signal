# 設定一覽（環境變數）

金鑰與密碼只由站主在 Render 設定，這裡只寫名稱與用途。`.env.example` 已經寫過的不重複。**策略參數（最後一節）改動前要站主核准**，改了 `config_hash` 會變。

## 登入、資安、加密

| 變數 | 預設 | 用途 |
|---|---|---|
| `OWNER_SUBS` | 無 | 站主的 Google 帳號編號。開啟欄位加密前一定要先設 |
| `OWNER_LOGIN_TOTP` | 關 | `1`＝站主每次登入網站都要 6 位數。**先綁好驗證器再打開**，步驟見 `STEPUP_SETUP.md` |
| `DATA_KEY`、`DATA_ENC`、`DATA_KEY_OLD` | 關 | 會員欄位加密。打開前先看 `BACKUP_RESTORE.md`「有加密時的還原」 |
| `ADMIN_SESSION_SECRET` | 無 | 選填：額外混入後台登入簽章的字串；換掉＝所有後台登入失效 |
| `SEC_AUTO` | 開 | `off`＝資安觀察、防護定義學習、自動阻擋全部停用（自動阻擋預設本來就是只觀察，在「系統工具 → 資安」開關） |
| `USAGE_WARN_CODES`、`USAGE_LIMIT_CODES` | 400、1000 | 單一帳號一天查詢的不同股票數：提醒、暫停。站主在「系統工具」的「設定」調過後，以設定頁為準 |
| `WEBHOOK_ALLOWED_HOSTS` | 無 | 選填：額外允許的通知接收主機，逗號分隔 |
| `TRADING_*` | 關 | 下單台，見 `TRADING_SECURITY_SETUP.md` |

## 推播與人工智慧用量

| 變數 | 預設 | 用途 |
|---|---|---|
| `OFFLINE_PAGE` | 1 | 連不上網站時顯示說明頁並自動重試；設 0 關閉 |
| `WEBPUSH_VAPID_PUBLIC`、`WEBPUSH_VAPID_PRIVATE`、`WEBPUSH_SUBJECT` | 無 | 手機推播；三個都設才會開 |
| `ANTHROPIC_MONTHLY_BUDGET_USD` | 90 | 每月用量上限（美元） |
| `ANTHROPIC_CREDIT_START`、`ANTHROPIC_CREDIT_EXPIRES` | 見程式 | 額度起算日與到期日，只影響站主頁的顯示 |
| `GEMINI_FALLBACK_MODEL`、`GEMINI_THINKING` | 無、`low` | 備用模型（逗號分隔）、思考量 |
| `LLM_USAGE_SPOOL` | 無 | 用量紀錄暫存檔位置，資料庫不通時用 |

## 資料抓取

| 變數 | 預設 | 用途 |
|---|---|---|
| `CNYES_FALLBACK`、`YAHOO_FALLBACK`、`BACKUP_FRESH_PICK` | 開 | 盤中備援價；`0`＝關 |
| `MIS_SNAPSHOT_BATCHES` | 見程式 | 盤中快照每輪向證交所抽查幾批 |
| `GAP_REPAIR`、`REVENUE_BACKFILL`、`OFFICIAL_BARS_BACKFILL` | 開 | 自動補缺漏、月營收歷史、上市官方日行情歷史 |
| `OFFICIAL_BARS_OTC_BACKFILL`、`TPEX_WEB_FALLBACK` | 關 | 上櫃歷史回補、櫃買網站報表備援。**要站主另外同意並審過範圍說明才可以打開** |
| `YF_TRIP_ON_EMPTY` | 關 | 維持關閉 |
| `ENGINE_TUNE_OFF` | 空 | 設 `1` 強制關閉抓取時間自動調整，全部用固定值 |
| `CONTENT_AUDIT` | 開 | 會員數字核對；`off`＝不核對 |
| `DATA_ENGINE_OBSERVE`、`DATA_ENGINE_PROFILE`、`ENGINE_RAW_MAX_MB` | 關、關、見程式 | 資料引擎：只記錄、掃描取樣、原始檔上限 |
| `TARC_URL`、`TARC_INGEST_TOKEN` | 無 | 把策略研究紀錄送到私有系統 |

## 效能與資料庫

| 變數 | 預設 | 用途 |
|---|---|---|
| `MEMORY_LIMIT_MB` | 讀主機上限 | 記憶體上限，用來算警戒線 |
| `PG_POOL_MAX`、`PG_MAX_OPEN`、`PG_OPEN_WAIT_S` | 5、30、15 | 保留連線數、同時連線上限、等空位秒數 |
| `PG_LOCK_TIMEOUT_MS`、`PG_IDLE_TX_TIMEOUT_MS` | 5000、60000 | 等鎖、閒置交易逾時 |
| `PG_WEB_CONNECT_S`、`PG_WEB_OPEN_WAIT_S`、`PG_WEB_PING_S`、`PG_WEB_BREAK_S` | 3、3、2、3 | 網頁請求的連線等待與斷路秒數 |
| `PG_WEB_STMT_S`、`PG_WEB_STMT_BG_S`、`PG_WEB_STMT_OWNER_S` | 5、20、60 | 單一查詢上限：一般頁、背景組裝、站主維運頁 |
| `DB_BOOT_RETRY_S` | 70 | 啟動時資料庫不通，最多重試幾秒 |
| `DASH_LAZY`、`DASH_SLIM`、`DASH_SPLIT_SHELL` | 開 | 首頁分批載入與瘦身；`0`＝退回舊做法 |
| `LIVE_WS_URL` | 無 | 只給測試用，正式環境會忽略 |
| `RESEARCH_BACKTEST_ONLINE` | 關 | `1`＝開放線上研究回測（吃資源） |

## 策略與統計（改動前要核准）

| 變數 | 預設 | 用途 |
|---|---|---|
| `MAX_PORTFOLIO_RISK`、`EVENT_EXDIV_BLOCK_DAYS`、`EVENT_MATERIAL_NEWS_PENALTY`、`YIELD_ANOMALY_PCT` | 見 `config.py` | 正式策略參數 |
| `STRATEGY_SHADOW` | 開 | 影子策略紀錄；`0`＝停 |
| `ORPHAN_ALERT_THRESHOLD` | 8 | 找不到行情的持倉超過幾檔才通知 |
| `PERF_RISK_FREE_ANNUAL` | 無 | 績效計算的無風險利率 |

由 Render 自動提供、不用設定：`RENDER_GIT_COMMIT`、`RENDER_GIT_REPO_SLUG`、`RENDER_INSTANCE_ID`、`RENDER_SERVICE_ID`。
