# Codex 全面審查請求（2026-12-02）

你在 `taiwan-signal` 儲存庫根目錄（唯讀）。這是一個台股量化訊號系統（Flask＋APScheduler，部署在 Render 單一服務；前端是單頁 `templates/dashboard.html`）。

**站主的要求（原話大意）**：「看看我整體的系統有什麼問題，請幫我評估，包含美編、資安、系統的文件、速度、量化策略，還有其他問題；有什麼看法，以及對系統有什麼修正的建議。」

## 請先讀
1. `docs/reviews/CHATGPT_REVIEW_PACKAGE_1202.md`：系統概覽、資料備援、監測、近兩天事件、自我檢查結果、已知風險、12 個審查問題與回覆格式（**請沿用其中「九、回覆格式」**）。
2. `docs/ai-governance/CHANGE_CONTROL.md`、`docs/ai-governance/DECISION_LOG.md`（前 15 列即可）、`docs/research/STOP_RATE_OPTIONS_1202.md`、`docs/design/CHALLENGER_INTERFACE_1202.md`。

## 請實際讀程式碼審查（每項發現都要附「檔名:行號」證據，不要只憑文件推論）
- **穩定度／架構**：`app.py`（排程 `setup_scheduler`、開機背景工作、`job_health_watch`）、`scanner.py`（掃描主流程、逾時處理）、`realtime.py`、`twse_http.py`、`stock_universe.py`、`data_fetcher.py`、`gunicorn.conf.py`。特別是：部署時新舊兩台重疊會不會重複執行排程與推播？單一 worker 內掃描與網頁共用的風險？
- **資安**：`members.py`、`admin_auth.py`、`protect.py`、`challenger.py`（新的公開上傳端點）、`app.py` 的路由權限、`telegram_bot.py`。找出可被利用的問題（認證、授權、注入、XSS、CSRF、SSRF、敏感資訊外洩、限流）。
- **美編／UI／UX**：`templates/dashboard.html`（大型單頁；請抽查主要頁面：總覽、訊號、自選股、市場、財經日曆、資料更新狀態、系統健檢）。對照大型財經網站（TradingView、Yahoo 股市、財報狗）的資訊架構、版面密度、可讀性、無障礙、手機體驗。
- **速度／效能**：首頁 1.09 MB 且 `no-cache`、重啟後首次 `/api/state` 約 14 秒、外部來源限流。給「不重寫框架」前提下最划算的做法。
- **量化策略**：`signal_engine.py`、`consensus.py`、`risk_manager.py`、`shadow.py`、`experiments.py`、`research/champion_replay.py`、`research/portfolio_options_1202.py`。檢查前視偏誤、倖存者偏差、多重檢定、過度配適、成本與成交假設、統計推論（訊號日叢集拔靴）是否正確；7 年重播顯示一般行情優勢約 0、近兩月停損率 87%——你認為策略層面最該做什麼？
- **系統文件**：`docs/` 是否足以讓新的工程師／審查者理解與維運？缺什麼？

## 限制
- 唯讀，不要修改任何檔案。
- 用**繁體中文**回答。
- 嚴格照「九、回覆格式」逐項列出；最後給「最優先的 10 項」、「不同意本文件哪些判斷」、「沒問但應該問的問題」。
- 不確定的請標「待驗證」並說明要怎麼驗證，不要臆測成事實。
