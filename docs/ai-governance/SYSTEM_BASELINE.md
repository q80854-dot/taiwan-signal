# Taiwan Signal｜系統基準報告（SYSTEM_BASELINE）

**最後更新 2026-12-23**（台北時間；對應 `origin/main` `562c3cf`，#388 合併後）
**初版：** 2026-11-08（Phase 0，Claude）；初版內容保留在本檔「附錄 A」供追溯，過時處已加註。

> 本報告是「現況盤點」，不是實盤績效、不是 Production 稽核證明。所有數字以程式碼、git 紀錄與既有文件為據；
> 無法在沙箱確認的項目標「待確認」。本檔為**純文件**，不修改任何程式、策略、風控或部署。
> 其他治理文件：`AI_WORKFLOW.md`（流程）、`CHANGE_CONTROL.md`（凍結與核准）、`DATA_DICTIONARY.md`（欄位）、
> `DECISION_LOG.md`（決策）；維運：`docs/ops/SLO.md`、`docs/ops/BACKUP_RESTORE.md`。

---

## 0. 12/04 之後的重要變更（依合併日）

| 日期 | PR | 變更 |
|---|---|---|
| 12/05 | #330 | 排程工作本體搬到 `scheduled_jobs.py`；前端拆成 `templates/dashboard/` 分段檔＋`scripts/build_dashboard.py` 產生 `dashboard.html` |
| 12/05 | #331 | 路由第一批拆到 `routes/admin.py`、`learning.py`、`backtest.py`、`diagnostics.py` |
| 12/08～12/10 | #348～#362 | 盤中備援（鉅亨網優先、Yahoo 股市第二、富果第三，每列須過審查關卡）、今日分時、1 分 K、期交所與 T86 抓取強化、30 秒熱報價 |
| 12/20 | #364 | 自動部署閘門（`auto-deploy.yml`＋`scripts/auto_deploy.py`；站主 12/10 核准） |
| 12/20 | #378 | 路由第二批拆到 `routes/market.py`、`research.py`、`public.py` |
| 12/20 | #379 | `.html` 分段再切（11a～11c、13a、15a～15c、16a、17a、20a～20e） |
| 12/20 | #383 | `req_budget.py`：網頁請求等外部來源的時間上限、stale 回應、503 `load_pending`、開機預熱 `_WARM_STEPS` |
| 12/22 | #386 | Groq 備援模型改 `openai/gpt-oss-120b`；推播 KPI 改投遞帳本口徑；`jobrun` 加 `first_ok_at` |
| 12/22 | #387 | `intraday_access.py`：盤中 MIS 即時資料只給站主；維運中心 SLO 卡；實驗判定 Holm 校正；`mark_delivered` 帶 `bar_date`；`X-Data-Stale` 標頭；`docs/ops/SLO.md`、`BACKUP_RESTORE.md` |
| 12/22 | #388 | `/api/public/pulse`：會員版只有官方收盤（`price_type=official_close`）時也回 `ok: true` |

策略凍結未變：`strategy_version.config_hash()` 前 12 碼＝**`f233cd85a876`**（12/23 於本機執行確認），
`_TRACKED` 未增項；`tests/test_champion_freeze.py` 把關。

---

## 1. 架構

```
瀏覽器（單頁前端：templates/dashboard.html，由 templates/dashboard/ 分段檔產生；assets.py 送首頁殼＋雜湊快取檔）
   │  HTTPS
Render Web Service（gunicorn gthread：1 worker × 12 threads，timeout 120 秒；gunicorn.conf.py）
   ├─ Flask app（app.py）＋ routes/*.py（以 _core.app.route 註冊在同一個 app）
   │    請求層：mem_watch（延遲／記憶體）→ admin_auth.guard → members.gate（登入牆）→ intraday_access 綁定身分
   │            → protect（限流、短快取、5xx 不外洩）→ members.scrub_private（會員移除本金欄位）
   │            → _stale_header（沿用舊資料時加 X-Data-Stale: 1）
   ├─ APScheduler（同一程序，scheduled_jobs.py 的排程器物件；app.setup_scheduler() 接線）
   └─ req_budget 背景執行緒池（6 條，網頁請求等外部來源用）
         │
Postgres（Render，taiwan-signal-pg；state_store.py）  外部來源（§4）  Telegram（只給站主）
```

- Python 版本：`.python-version`＝3.14.10（CI 與正式環境讀同一個檔）。
- 測試數：`pytest --collect-only` 收集 **5,133** 個（2026-12-23，本機）。

## 2. 模組職責

| 範圍 | 檔案 | 職責 |
|---|---|---|
| 核心 | `app.py` | 共用小工具、會員與訊號等核心路由（`/api/state`、`/api/signals`、`/api/positions`、`/api/health`、`/api/regime` 等）、`setup_scheduler()`、`_bounded_payload`／`_pending_response`／`_mark_stale`、開機預熱 `_WARM_STEPS` |
| 核心 | `market_rankings.py` | 市場排行計算（漲跌、成交、爆量、產業熱度、三大法人買賣超與連買連賣；2027-01-02 從 `app.py` 拆出，`app.py` 同名重新匯出） |
| 路由 | `routes/admin.py` | 站主 API `/api/admin/*`（ops 維運中心、deliveries 投遞帳本、jobs、perf、shadow、challenger、tools 等） |
| | `routes/learning.py` | `/api/learning*`（學習統計、factor_ic、ablation、experiments、train、promote 等，站主專用） |
| | `routes/backtest.py` | `/api/backtest/*`（單檔、WFO、組合、比較、消融等背景回測） |
| | `routes/diagnostics.py` | `/api/diagnostics*`（站主診斷） |
| | `routes/market.py` | 行情與盤中：`/api/world`、`/api/market*`、`/api/index/history`、`/api/quotes/live`、`/api/quote/<code>`、`/api/intraday/*`、`/api/taifex`、`/api/calendar`、`/api/screener` 等 |
| | `routes/research.py` | 個股研究、財報、AI 報告：`/api/instruments/<ticker>`、`/api/fundamentals*`、`/api/finmind/*`、`/api/report/*`、`/api/stock_report/<code>` 等 |
| | `routes/public.py` | 免登入：`/api/public/heartbeat`、`/api/public/summary`、`/api/public/pulse`、`/api/public/research-snapshots*`、robots／sitemap 等 |
| 排程 | `scheduled_jobs.py` | 排程工作本體 `job_*`、排程器物件、站主告警 `_notify_owner`／`_alert_once`／`_job_failed`；不可 import app |
| 請求時限 | `req_budget.py` | `run(key, fn, budget)` 單一航班背景抓、等不到丟 `Pending`；`kick()` 只排背景更新；`in_request()`／`web_job()` |
| 盤中權限 | `intraday_access.py` | 盤中即時資料誰看得到（`allowed()`、`role_tag()`、`restricted_payload()`）；不 import app |
| 維運 | `ops_center.py`、`jobrun.py`、`mem_watch.py`、`health.py`、`source_health.py`、`source_watch.py`、`tarc_report.py` | 維運中心 9 張卡（含 SLO）、排程執行紀錄 `job_runs`（`history()`、`first_ok_at`）、延遲與記憶體、健檢、來源連線、連續失敗告警、健檢回報 TARC（只在設了 `TARC_URL` 時） |
| 推播 | `telegram_bot.py`、`delivery.py` | 站主通知；投遞帳本 `notification_deliveries`、`ledger_summary()` |
| 策略（凍結） | `scanner.py`、`signal_engine.py`、`risk_manager.py`、`strategy_version.py`、`consensus.py` | 掃描、訊號、風控、凍結雜湊、08:20 綜合定案 |
| 研究（隔離） | `shadow.py`、`challenger.py`、`learning*.py`、`experiments.py`、`strategies/`、`paper.py`、`backtester.py`、`execution.py`、`costs.py` | 影子／挑戰者／實驗（Holm 校正）、策略骨架、Paper 前向模擬、回測與共用出場／成本；不影響正式訊號 |
| 資料 | `data_fetcher.py`、`realtime.py`、`cnyes_quotes.py`、`yahoo_quotes.py`、`twse_http.py`、`taifex.py`、`fundamentals.py`、`finmind*.py`、`official_pack.py`、`stock_universe.py`、`intraday_kline.py`、`index_backfill.py` | K 線、MIS 即時與盤中備援、證交所雙主機、期交所、財報、FinMind 與官方補位、全市場清單、當日 K 與分時官方回補 |
| 品質 | `freshness.py`、`data_quality.py`、`scan_funnel.py` | 資料新鮮度、品質、篩選漏斗 |
| 帳號 | `members.py`（會員模組，**依規則不讀**）、`admin_auth.py`、`protect.py`、`feedback.py` | 會員、站主登入（失敗鎖定）、存取保護、問題回報 |
| 存取 | `state_store.py` | Postgres（本機測試 SQLite）存取 |
| AI | `llm.py` | Gemini 失敗依序換 Groq（`openai/gpt-oss-120b`，可用 `GROQ_MODEL` 覆蓋）、Anthropic，需各自金鑰 |
| 前端 | `templates/dashboard/*`、`assets.py`、`scripts/build_dashboard.py` | 分段原始檔、首頁殼與 owner-only 段落伺服器端移除（`strip_owner_only`） |

資料表：非會員模組原始碼中 `CREATE TABLE IF NOT EXISTS` 共 29 個表名（例：signals、shadow_signals、meta、job_runs、
notification_deliveries、report_snapshots、run_lease、llm_usage_events、static_assets）；會員模組自己的表依規則不讀，數量**待確認**。

## 3. 排程時刻表（`app.setup_scheduler()`，台北時間）

程式內共 72 個 `add_job` 註冊（含開機一次性工作；`REPORT_DELIVERY_LEDGER=1` 時另加 `report_delivery_retry` 為 73 個），
以原始碼計數。測試環境（pytest）或 `DISABLE_SCHEDULER=1` 不啟動。全域 listener：工作錯誤、漏跑、超過同時上限都通知站主；
`mem_watch` 量測每個工作前後記憶體。

### 3.1 盤中（平日 09:00～13:35）

| 工作 id | 觸發 | 工作內實際時窗與內容 | 外部來源 |
|---|---|---|---|
| `intraday_check` | 09–13 時每分鐘（:00 秒） | `market_open()`（09:00～13:35、排除國定假日）；進行中訊號到價安全網，只發站主警示 | `realtime.fresh_prices`：MIS → 富果 → 最近一輪快照已過關卡的備援價 |
| `hot_quotes` | 09–13 時每分鐘 :15、:45 秒（每 30 秒） | `hot_window()`＝09:00:00～13:24:30；公開清單（成交值前 100）＋基本清單（進行中訊號、站主自選股，≤50）每輪 ≤150 檔、整輪 ≤27 秒；只存記憶體供畫面 | MIS（≤3 批）；公開清單缺的用鉅亨補，基本清單只用 MIS |
| `index_tick` | 09–13 時每分鐘 :07、:37 秒（每 30 秒，12/16 起） | `market_open()`；加權＋櫃買合併 1 個 MIS 請求；延遲 >15 秒該輪略過 | MIS |
| `intraday_snapshot` | 09–13 時每 5 分鐘 | `market_open()`；全市場快照，整輪硬期限 230 秒、MIS 批次只送到第 150 秒；13:33 後那一輪同存定案 OHLCV | MIS → 鉅亨 → Yahoo 股市 → 富果（≤15 檔） |
| `positions_warm` | 09–13 時每 4 分鐘 | `market_open()`；預算部位頁與自選股日 K 快取 | Yahoo 日 K |
| `index_backfill` | 13–15 時每 10 分鐘 | 13:40～15:59；用證交所每 5 秒指數把今日分時換成官方 | 證交所 MI_5MINS_HIST |
| `final_bars` | 13–16 時每 10 分鐘 | 13:40～16:10；當日定案 OHLCV 沒存才補抓，16:00 後仍沒有通知站主 | MIS |

全市場快照每 5 分鐘的 MIS 批數：正式環境 12/18 日誌「要求 2321 檔」，每批 50 檔＝47 批（與 `realtime.py` 12/02 註解的 46～47 批相符）。

### 3.2 掃描、定案、報告（平日）

| 時刻 | 工作 |
|---|---|
| 06:00、18:30、22:00 | `addon_scan_0600／1830／2200` 補發掃描；各自 50 分鐘後 `addon_watchdog_*`（06:50、19:20、22:50） |
| 08:00 | `premarket_cache_refresh` K 線快取更新 |
| 08:05 | `twse_alt_probe` 證交所備用主機測試 |
| 08:20 | `premarket_scan` 盤前掃描（含綜合定案） |
| 08:35／08:40／08:45 | `premarket_report`／`daily_health_report`（每天）／`morning_brief` |
| 08:55 | `consensus_fallback` 定案備援 |
| 16:00 | `refresh_universe` |
| 16:15 | `pre_scan_restart`（掃描前主動重啟 worker，OOM 防護） |
| 16:30／17:00 | `daily_scan` 盤後掃描／`scan_watchdog` |
| 17:25 | `shadow_resolve_daily` 影子獨立結算 |
| 17:40、19:40 | `collect_inst` 三大法人 |
| 18:40 | `research_snapshot` 研究用官方快照 |
| 21:35 | `postmarket_report` 盤後報告 |

### 3.3 資料預熱與維運

- 每分鐘 `scheduler_tick`（排程器心跳）；每小時 :17 `health_watch`（全天候）；每小時 `heartbeat` 日誌。
- 每 4 分 `market_overview_warm`；每 5 分 `llm_usage_flush`；每 10 分 `world_warm`（全天）、`warm_research_maps`；
  每 20 分 `warm_instrument`；每 30 分 `econ_warm`、`mem_summary`。
- `market_extras` 平日 08:45、17:45、21:45；`finmind_warm` 平日 08、14～18、20、22 時 :50；
  `refresh_universe_stale` 平日 15～21 時 :35；`watch_ohlcv_warm` 每天 07～21 時 :05、:25、:45。
- `freshness_poll` 平日 14～23 時每 5 分；`freshness_poll_offhours` 週一至週六 00～13 時每 20 分。
- `typhoon_watch` 平日 05～21 時每 15 分（臨時休市偵測）；`news_watch` 每天每 15 分；`revenue_watch` 每月 1～15 日 08～23 時每 10 分。
- `privacy_purge` 每天 03:23；週日 03:23／03:47 清 FinMind 持久快取與小時 K；`learning_backup` 每月 1 日 18:20。
- 開機一次性（啟動後秒數）：warm_instrument 20、boot_restart_notice 30、market_extras 45、warm_research_maps 45、
  market_overview 50、typhoon_watch 60、rescale_open_once 60、world_warm 75、finmind_warm／econ_warm 90、news_watch 100、
  report_boot_catchup 120、qty_audit 150、freshness 日誌 150、learning_backup 160、shadow_resolve 210、scan_boot_catchup 240、
  research_snapshot 300、addon_boot_catchup 360、final_boot_catchup 370、unpushed_boot_check 660、orphan_backtests 900。
- 開機另有背景預熱 `_WARM_STEPS`（官方休市表、市場總覽、全市場清單、指數走勢 14／2／1 個月、成交統計、重大訊息、
  除權息、注意股、雷達月營收與估值），依序間隔 0.5 秒，**不碰 MIS**。

## 4. 外部資料來源與節流／斷路

| 來源 | 用途 | 節流／斷路／上限（程式常數） |
|---|---|---|
| 證交所 MIS（`realtime.py`，本表只讀不改） | 盤中即時報價、指數 | 全域節流 `_MIS_MIN_INTERVAL`＝1.7 秒（跨執行緒）；`fetch_mis` 預設 3 條並行、每批 `BATCH`＝50 檔、失敗批重試一次；連續 `_MIS_TRIP_AFTER`＝2 批失敗跳斷路，冷卻 `_MIS_COOLDOWN_SEC`＝300 秒起漸進加倍，盤外封頂 1,800 秒、盤中（`_in_mis_session` 平日 09:00～13:35）封頂 `_MIS_COOLDOWN_MAX_SESSION`＝300 秒；個股批次與指數取點共用斷路；**12/23 起冷卻結束改「半開試探」**：只放一個請求試探（`_mis_breaker_open` 以執行緒記試探權，45 秒沒回報可接手），試探只送一次不重試，失敗直接重新冷卻、成功才全部恢復；session 重建最短間隔 300 秒；報價快取 10 秒；**12/29 起連續交易時段每輪快照只抽樣 `MIS_SNAPSHOT_BATCHES`＝4 批**（0＝全市場），其餘由備援提供。雲端沙箱 IP 會被 MIS WAF 擋，只能做單元測試 |
| 鉅亨網（`cnyes_quotes.py`） | 盤中快照第一備援、熱報價補缺 | 每批 60 檔、2 條並行；一輪連續 3 批失敗就停；明確被拒（429／403）冷卻 300 秒 |
| Yahoo 股市（`yahoo_quotes.py`） | 盤中快照第二備援（只供畫面，不進定案日 K） | 每次 50 檔、請求間隔 ≥0.6 秒、一輪 ≤240 秒、類股掃描 ≤60 秒、被拒冷卻 300 秒 |
| 富果 Fugle | 單檔即時備援、快照第三備援 | 免費每分鐘 60 次；快照每輪最多補 15 檔，並保留 30 次給單檔報價與風控 |
| 證交所報表（`twse_http.py`） | 日行情、T86、MI_5MINS_HIST 等 | 主機 www 失敗（連線錯、逾時、非 200、非 JSON）改用 wwwc，之後 1,200 秒內直接走 wwwc |
| 櫃買中心、期交所 OpenAPI、公開資訊觀測站 | 上櫃行情、期貨／選擇權籌碼、財報公告 | 期交所快取 1,800 秒；提早試抓只用「指定日期、未公布回空」的端點 |
| FinMind（`finmind.py`） | 財報、法人補位 | 快取 24 小時；失敗冷卻 900 秒；無 `FINMIND_TOKEN` 時略過 |
| yfinance | K 線備援 | 被拒回殘缺資料時判為限流退避（12/08） |
| FMP、FRED | 財經日曆、官方校正 | 預熱每 30 分鐘 |
| Gemini → Groq → Anthropic | 可選 AI 報告 | 依序備援，需各自金鑰；用量暫存每 5 分補寫 |
| Telegram | 站主通知 | 只給站主；投遞帳本記錄每則結果 |

上表常數以 `main` `562c3cf` 加上 12/23 半開試探（OPS-1223-MIS-PROBE）為準。正式環境 12/18～12/23 盤中 MIS 只有約 4～5% 時間取得到資料（連線建得起來但等滿 10 秒讀取逾時，沒有 403／429／WAF 頁面），盤中快照主要由鉅亨、Yahoo 補到約 94%；根因在證交所對雲端主機的限制，見 DECISION_LOG OPS-1223-MIS-PROBE。

網頁請求路徑上的外部抓取一律經 `req_budget`（約 4～8 秒上限，背景 6 條執行緒）；等不到回上次成功資料並標 `stale`＋取得時間，
沒有就回 503 `load_pending`（欄位見 `DATA_DICTIONARY.md` §5、§6）。

## 5. 權限分流（站主／會員／訪客）

| 內容 | 站主 | 會員（登入） | 訪客（未登入） |
|---|---|---|---|
| 盤中 MIS 即時值（`/api/quotes/live`、`/api/quote/<code>`、`/api/intraday/overview`、`/api/intraday/series`、`/api/intraday/kline` 的 K 線） | ✅ | ❌ 回 `restricted` 內容＋證交所「基本市況報導」連結 | ❌ 同左（且 `/api/*` 需登入，見下） |
| 排行、類股、篩選、廣度、同業的盤中覆蓋值（`stock_universe`） | ✅ | ❌ 改用官方日行情；MIS 備援列價格留空並標 `live_hidden` | — |
| 個股研究頁首 MIS 報價 | ✅ | ❌ 頁首用官方日行情與其資料日期，回 `quote_restricted` | — |
| 首頁加權指數（`/api/public/pulse`） | 盤中快照＋分時 | 只有官方收盤（`price_type=official_close`）、無分時，`live_restricted` | 同會員 |
| 當日 K 線頁的全站市場公告（kind='market'） | ✅ | ✅ | — |
| 系統告警、維運中心（`/api/admin/*`）、學習與實驗（`/api/learning*`）、Telegram | ✅（`owner_required`＋`admin_required`） | ❌ | ❌ |
| 站主更新紀錄（`20b`～`20d` 的 owner-only 段） | ✅ | ❌ 伺服器端整段移除 | ❌ |
| 本金相關欄位 | ✅ | ❌ `members.scrub_private` 移除 | — |
| 自選股內容 | 只看自己的 | 只看自己的（彼此不可見，站主也不看） | — |

- 判斷在請求開始時記在 contextvar（`intraday_access.bind_request`），背景組裝沿用；判斷失敗一律當看不到。
  排程、掃描、開機暖機不是網頁請求，照舊使用即時資料（只給站主的訊號與告警）。依據：DECISION_LOG `OWNER-1222-MIS-OWNER-ONLY`。
- 內容依身分不同的快取鍵都加 `role_tag()`（`_shared_cache`、法人排行、個股研究組裝）。
- 登入牆：`members.gate`，登入功能啟用後 `/api/*` 需登入（DECISION_LOG OPS-1202-CODEX-B1 記正式站實測匿名 401）；
  `/api/public/*` 免登入。
- **待確認**：會員自選股模組與會員到價提醒是否另外讀盤中快照（DECISION_LOG 記為未處理，需站主同意讀會員模組後另案）；
  會員對訊號頁的可見範圍（個股研究頁對會員顯示「本站訊號紀錄不對會員公開」，其他頁面未逐一核對）。

## 6. 部署與維運

- 合併到 `main`＝Render 自動部署（重啟約 2 分鐘）；`main` 只透過 PR squash 合併，不 force-push。
- 部署時段：交易日建議 14:20～16:00，避開 09:00～13:35、13:30～14:10 與掃描／報告時刻；休市日不用避開；
  休市結束後第一個交易日要在 06:00 前完成。細則見 `CLAUDE.md` 第 6 條、`AI_WORKFLOW.md` §8。
- 自動部署：`.github/workflows/auto-deploy.yml`（平日 UTC 06～07 時每 10 分＝台北 14:00～15:59、週末每 30 分、可手動），
  執行 main 上的 `scripts/auto_deploy.py`；條件見 `AI_WORKFLOW.md` §8.2。
- 版本紀錄：開機時以 `RENDER_GIT_COMMIT` 前 12 碼寫 `deploy_seen:<commit>`（維運中心「部署管理」卡）。
  Render 實際部署 commit：12/22 23:12 起為 main `562c3cf`（#388），以 Render 部署紀錄確認（12/23 查）。
- 維運中心（`/api/admin/ops`）9 張卡：正式網站、量化研究、資料庫、資安中心、模型監控、資料品質、自動化測試、部署管理、
  服務水準目標（SLO：08:20 定案成功率 ≥99%／30 交易日、首頁 API p95 ≤3 秒、推播平台接受率 ≥98%／30 天；定義見 `docs/ops/SLO.md`）。
- 備份：Render Postgres 內建 PITR＋每月手動匯出（`docs/ops/BACKUP_RESTORE.md`）；工作區方案（PITR 3 天或 7 天）**待確認**。
  `taiwan-signal-pg-upgrade-clone-*` 不查詢、不刪除。
- 用到才載入（12/28）：分段檔的 `lazy:start` 段落各自成檔，`DASH_LAZY=0` 退回一次載完。主程式不可直接呼叫這些段落裡的函式，要先列進 `30-core.js` 的 `lazy:entry`（`tests/test_lazy_1228.py` 會檢查）。
- 回滾：首頁殼可用 `DASH_SPLIT_SHELL=0` 退回整份內嵌版；程式回滾以 revert PR 合併。

## 7. 仍未建置／限制

- 券商／實盤下單、成交回報閉環未建置（`paper.py` 是依已結算訊號的前向 Paper 帳戶模擬，不是實際成交）。
- PIT 歷史資料庫、Feature Store、多市場適配未建置（見 `DATA_DICTIONARY.md` §8）。
- 回測對真實市場的正確性無法在沙箱驗證；MIS 不能在沙箱做線上測試。
- 首頁 API p95 統計重新部署即歸零（`docs/ops/SLO.md` ②）。

---

## 附錄 A：2026-11-08 Phase 0 基準（歷史快照，保留供追溯）

> 以下為 11/08 原文重點。標「12/23 註」者為已過時、以本檔上方為準。

### A.1 當時 main commit

- `q80854-dot/taiwan-signal` `main` SHA `e83403ca55831fcf9627cfa031d73faf6d8ac693`（2026-11-08），458 個測試。
  （12/23 註：現為 5,133 個。）

### A.2 正式訊號流

```
排程 job_daily_scan（平日 16:30；12/23 註：另有 08:20 盤前與 06:00／18:30／22:00 補發掃描，見 §3.2）
  → scanner.TWScanEngine.run_scan()
     → stock_universe.build_universe()                 # 掃描池
     → 逐檔 data_fetcher.fetch_ohlcv() + indicators     # 多週期技術指標
     → signal_engine.generate_signal_tw()               # ★ Champion 訊號產生
        → event_filter.check()                          # 除權息擋單 / 重大訊息扣分
        → risk_manager.run_all_checks()                 # 風控閘門（fail-closed）
     → scanner 篩選/排序/fit_to_cash
     → shadow.*（candidate/rejected/control 平行記錄，不影響推播）
     → telegram_bot.push_signal()                       # 推播（12/23 註：只給站主；送達以投遞帳本為準）
     → state_store.save_signal()
```

待結算 → 績效：`scanner._resolve_pending_signals()` → `execution.simulate_staged_exit()` → `state_store.update_signal_result()`。
研究：backtester（分批出場、`calc_tw_pnl`）、`shadow.resolve_pending()`（單次出場供 R 標籤）、`learning_model`（shadow-only）。

### A.3 Champion 與凍結

- 線上 Champion＝規則式訊號引擎 `signal_engine.generate_signal_tw()`，參數來自 `config.py`；
  學習模型 `learning_model_v1` 為 shadow-only，不參與決策；`risk_manager` 為獨立 fail-closed 層。
- 12/23 註：11/08 時「沒有凍結機制」已過時。現有 `strategy_version.py`（`_TRACKED`、`config_hash`）、
  `docs/ai-governance/CHAMPION_SNAPSHOT.json`、`tests/test_champion_freeze.py`，流程見 `CHANGE_CONTROL.md`。

### A.4 交易路徑差異

- 正式追蹤與回測用同一套分批出場（`execution`）；Shadow 用單次出場供 R 標籤（刻意不同口徑）。
- 12/23 註：Paper 層已有 `paper.py`（2026-11-09，前向模擬、不動真錢）；券商成交仍未建置。
- `sent`≠`delivered`：#111 起對帳；12/22 起 `mark_delivered` 帶 `bar_date` 只標同一資料日，推播 KPI 改用投遞帳本。

### A.5 單位

DB `signals.suggested_lots` 實存股數（歷史命名），讀取端一律讀 `suggested_shares`；詳見 `DATA_DICTIONARY.md` §2、
`docs/UNIT_AUDIT_2026-11-06.md`。

### A.6 當時的未知與決策事項（狀態更新）

- 「Render 部署 commit 是否＝main」：12/23 以 Render 部署紀錄確認為 `562c3cf`（§6）。
- 「Production 用 SQLite 或 PostgreSQL」：12/02 起正式環境沒有 `DATABASE_URL` 時健檢判 fail、掃描不寫不推（DECISION_LOG OPS-1202-CODEX-B1）；
  `BACKUP_RESTORE.md` 記正式資料庫為 Render Postgres `taiwan-signal-pg`。
- 「Champion 凍結機制」：已建立（A.3）。
- 「雙 AI 工作流程文件」：已建立（`AI_ROLES.md`、`AI_WORKFLOW.md`、`CHANGE_CONTROL.md` 等）。
- 放空券源／借券費率、回測真實正確性：仍無法確認。
