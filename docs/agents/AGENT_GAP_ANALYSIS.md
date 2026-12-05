# Agent 平台 G0｜現況與差距分析（AGENT_GAP_ANALYSIS）

> 工單：AG-000（G0 現況核對）。狀態：**待站主核准**。本文件只做審查與規劃，**沒有改任何程式、策略、風控、排程或部署**。
> 對照規格：《Taiwan Quant Agentic AI 升級總體設計與 Claude 實作規格》v1.1（2026-12-05）與內嵌原型 `research_agent.py`。
> 姊妹文件：`AGENT_PROPOSAL.md`（方案）、`AGENT_ACCEPTANCE_MATRIX.md`（驗收）、`AGENT_BLOCKERS.md`（阻斷項）。

標記：**【事實】** 是讀原始碼確認過的，附 `檔案:行號`；**【推論】** 是依程式推得、未實際執行；**【提案】** 是本文件的建議，尚未核准。

---

## 0. 審查基準

| 項目 | 值 |
|---|---|
| 審查的 commit | `1e54c0e`（main，PR #330 合併點＝目前正式環境版本） |
| 工作樹 | 獨立 worktree，乾淨，沒有未提交修改 |
| 測試基準 | **2165 passed、1 skipped、1 deselected，363 秒**（同一 commit；指令與排除項見 §9） |
| 正式環境 | Render 單一實例 1 CPU／2 GB；gunicorn `workers=1`、`threads=12`、`timeout=120`、`max_requests=0`（`gunicorn.conf.py:7-13`）；APScheduler 在同一程序（`scheduled_jobs.py:30-31`）；每日 16:15 自己送 SIGTERM 重啟（`scheduled_jobs.py:1467-1506`） |
| config_hash | 完整 SHA-256，前 12 碼 `f233cd85a876`（凍結；本專案不會動 `strategy_version._TRACKED`） |

審查方法：逐一追蹤規格 §2 列出的 30 多個函式，確認每個函式讀什麼、寫什麼、會不會連網、成本多高、誰在呼叫、輸出有沒有敏感資料。四條追蹤線（LLM 層、平台與資安、模型與影子、維運與資料）各自讀碼後，再由我抽查關鍵說法。

---

## 1. 一頁結論

1. **規格方向正確，但第一個任務選錯了。** 規格的旗艦任務是「模型退化原因」。可是 `learning_model` 的模型**只在影子裡打分**，不影響正式訊號：掃描時只有 `shadow.capture_candidates` 會載入它來算 `model_prob`（`shadow.py:697-698, 715-716`），訓練與晉升都沒有排程（`scheduled_jobs.py:841-982` 只做資料備份）。而且它的評估口徑本身有洩漏與統計力不足的問題（§5）。讓 Agent 去解讀一個本身不可靠的指標，產出的報告會「看起來很有研究感，其實沒有價值」。
   **【提案】** 第一個任務改成「資料／排程異常分診」與「每週研究週報」。這兩項的輸入可靠、站主每天都在做、驗收容易。「模型健康」留到評估口徑修好之後再做。
2. **規格列出的工具中，沒有一個能原樣開放。**
   - 幾乎所有讀取函式第一次呼叫都會跑建表 DDL（`shadow.py:196-290`、`challenger.py:46-54`、`jobrun.py:39-49`、`research_archive.py:57-64`）。`shadow.ensure_table` 還會做一次資料回填 `UPDATE shadow_signals/shadow_runs` 並寫 meta（`shadow.py:278-289`）；旗標讀取失敗時 `get_meta` 回傳預設值（`state_store.py:989-997`），會再觸發一次。
   - 有些「查詢」其實會寫入。例如 `run_challengers` 每次呼叫都把「封存段查看次數」加一（`learning_model.py:1007-1015`）。
   - 有幾個函式會回傳站主本金：`paper.py:176-181`、`risk_manager.py:475,527`、`backtester.py:597,1014`。
   - 有一個回傳完整策略參數（`strategy_version.version_info`）。
   - 有一個會把含金鑰的網址錯誤原文放進輸出（`source_health.py:210`）。

   **【提案】** Agent 不直接呼叫這些函式。改由「可信匯出器」產生固定欄位的快照，Agent 只讀快照（同規格 §5，但要做得更嚴）。
3. **LLM 層可以重用，但缺多輪工具調用，額度保護只在單一程序內有效。**
   - `llm.complete()` 只能單輪產生文字（`llm.py:212-230`），失敗時無聲改用下一家（`llm.py:228-230`）。
   - Claude 額度已有程序內原子預留（`llm.py:434-473`），但用量帳本在 DB 上是「讀→改→寫」（`_flush_usage_locked`，`llm.py:95-125`），部署重疊時兩個程序可能互相蓋掉。
   - Claude 贈送額度 **12/11 到期**，預設之後不再呼叫（`llm.py:362-363`）。
4. **系統本身還有 P0 沒修（F-03、F-05／SYS-03）。** 規格自己也說：P0 不能被 Agent 專案掩蓋。Agent 會用到的租約機制正是 F-05 的「DB 出錯就放行」（`state_store.py:1270-1272, 1283-1285`），所以 F-05 是 Agent 工作佇列的前置條件，詳見 BLOCKERS。
5. **執行位置。** 輕量任務（讀快照＋呼叫 LLM，屬 I/O 等待）可以在同一個程序裡用單一背景 worker 跑，但要避開掃描時段、要能撐過 16:15 重啟和部署。重型研究（回測、重訓）在目前 1 CPU 的環境**不應該**放進同一個程序。
6. **規格要求的「多 Agent」現在沒有證據會帶來好處。** 規格 G5 自己也寫「無增益則維持單 Agent」。建議先把單 Agent＋確定性驗證器做紮實，多 Agent 等 A20 的對照實驗證明有用再談。

---

## 2. 規格 §2 函式逐一盤點

欄位：讀／寫／網路／成本／呼叫者／敏感輸出／能不能給 Agent。「DDL」指每個程序第一次呼叫時會跑 CREATE TABLE、ALTER TABLE 等建表語句。

### 2.1 模型與研究

| 函式 | 寫入 | 網路 | 成本 | 敏感輸出 | 判定 |
|---|---|---|---|---|---|
| `learning_model.get_champion`（`learning_model.py:946-954`） | 無 | 無 | 一次 meta 讀取 | 影子模型中繼資料（低） | 可（經匯出器） |
| `learning_model.list_model_versions`（`:646-659`） | 無 | 無 | 低 | top 5 特徵權重 | 可，但要拿掉權重；排行榜跨口徑排序、不可比（`:657-658`） |
| `learning_model.train_and_eval(persist=True)`（`:444-537`） | 沒有 champion 時寫權重與歷史（`:526-532`）＋`shadow` DDL | 無 | 約 22 次擬合，秒級 | 特徵權重 | **不可** |
| `train_and_eval(persist=False)` | 只有 `shadow` DDL | 無 | 同上 | 同上 | 只能在 G4 隔離環境用 |
| `run_competition`（`:592-619`） | 只有 DDL；路由註解說會寫紀錄但實作沒寫（`app.py:1286`，註解與程式不一致） | 無 | 30 次擬合 | 低 | 不建議：用的是沒有 purge 的舊切分（`:603`） |
| `run_challengers`（`:957-1046`） | **每次呼叫都把 meta `learning_m03_attempts` 加一**（`:1007-1015`）；路由是 GET、沒檢查 X-TS（`app.py:1320-1330`） | 無 | 約 60 次擬合 | 低 | **不可**：每呼叫一次就多看一次封存段，還會灌高治理計數 |
| `promote_champion`（`:1049-1104`） | 改權重與 champion | 無 | 重 | — | **永久不可**（A3） |
| `challenger.summary`（`challenger.py:325-378`） | DDL（`:46-54`） | 無 | 全表＋每版本 2000 次拔靴 | `model_version` 是上傳者自填字串（`:133`），屬**不可信文字** | 有條件：經匯出器，字串當資料處理 |
| `experiments.evaluate/report`（`experiments.py:450-475`） | `shadow` DDL | 無 | 偏重：全部候選 JSON＋11 個實驗×2000 次拔靴 | 濾網的確切門檻（`:55-125`）＝策略規則 | 有條件：只給 verdict 與 CI，不給門檻描述 |
| `strategy_version.config_hash/strategy_version` | 無 | 無 | 極低 | 不敏感 | 可 |
| `strategy_version.version_info`（→`/api/strategy/version`，`app.py:2460-2468`） | 無 | 無 | 極低 | **全部策略參數與門檻** | **不可** |

### 2.2 影子、Paper、風控、回測

| 函式 | 寫入 | 網路 | 成本 | 敏感輸出 | 判定 |
|---|---|---|---|---|---|
| `shadow.cohort_report`（`shadow.py:1957-2022`） | DDL | 無 | 全表＋2000 次拔靴 | 低 | 有條件；`maturity` 區塊不分版本，且含未成熟資料（`:1992-2014`） |
| `shadow.lineage_summary`（`:1822-1833`） | DDL | 無 | 低 | 低 | 可（本身就是揭露版本混用的工具） |
| `shadow.matched_control_report`（`:1910-1954`） | DDL | 無 | 中 | 只有彙總 | 有條件；不分 `config_ver`（`:1917-1920`） |
| `shadow.slo_report`（`:1836-1894`） | DDL＋回填（告警由呼叫它的排程發出，`scheduled_jobs.py:1394-1411`） | **可能**：缺漏交易日檢查走 `freshness.is_trading_day`（`:1879-1891`）→休市表 | 8 個 COUNT（含 `ABS()`，推論為全表掃描） | 低 | 可（經匯出器） |
| `shadow.mark_sent`（`:1026-1050`） | **UPDATE `shadow_signals`** | 無 | 低 | — | **永久不可** |
| `paper.paper_report`（`paper.py:170-184`） | 無 | 無 | 中 | **起始資金預設＝站主本金**（`:179`），含新台幣權益曲線與每筆損益 | 不可原樣開放；匯出時固定名目資金或只給百分比 |
| `paper.simulate_paper_portfolio`（`:82-167`） | 純函式 | 無 | 中 | **每筆部位價值與 `pnl_twd` 都是依本金算出的新台幣絕對值**（`paper.py:72-104`），換名目資金也能反推本金；資金改小還會讓入場容量檢查失效、成交集合改變 | **不可**；要開放須在匯出前以同一假設重算成 R 或百分比（G3 另案） |
| `risk_manager.portfolio_risk`（`risk_manager.py:450-542`） | 純運算 | 無 | 低 | **回傳 `balance`＝本金**（`:475, 527`），另有新台幣曝險；百分比欄位裡也有風控門檻 `max_daily_risk_pct`／`max_portfolio_risk_pct`（`:532-533`），`largest.value`＋`pct` 可反推本金（`:535`） | 只給曝險百分比，排除門檻與所有絕對金額 |
| `risk_manager.get_system_status`（`:356-429`） | 不寫 DB（讀不到時會改記憶體裡的 `last_read_error_at`，`state_store.py:306-310`） | 本身無 | 低 | `daily_loss.max_loss`＝本金×比例（`:234-248`），可反推本金 | 只給狀態旗標 |
| `backtester.*`（`backtester.py`） | **寫共用表 `ohlcv_bars`**，並淘汰共用快取（`data_fetcher.py:149-178, 1376-1514`） | **Yahoo** | 很重：TW50 數分鐘；全市場數十分鐘 | `initial_balance`＝本金（`:597, 1014`） | **G4 前不可**；之後也只能在隔離 worker 用 |

### 2.3 維運與資料

| 函式 | 寫入 | 網路 | 成本 | 敏感輸出 | 判定 |
|---|---|---|---|---|---|
| `source_health.snapshot`（`source_health.py:281-308`） | 無（只讀記憶體） | 無 | 極低 | **`last_err` 存的是例外原文前 160 字（`:210`）**；Telegram（token 在網址路徑）、FinMind、FMP（金鑰在查詢參數）的連線錯誤原文可能含金鑰（推論，高信心） | 只能用 `summary()`（`:326-376`，用 `brief_error` 只輸出錯誤類別） |
| `source_health.summary` | 無 | 無 | 極低 | 錯誤已用 `brief_error` 消毒；但來源名稱查表沒命中時直接用原始主機名（`friendly`，`:167-168`） | 有條件：匯出固定來源代碼與計數；它是**程序內**統計，每次重啟（含每日 16:15）都會歸零（`:9`） |
| `freshness.status`（`freshness.py:144-155`） | 不寫 DB | **休市表快取沒命中時會連 openapi.twse.com.tw**（`data_fetcher.py:2622-2660`） | 中；剛重啟時每次都整份解析 `universe_raw` | 不敏感 | 可，但一定要包在 `no_network()` 裡（`data_fetcher.py:2598`） |
| `freshness.kick_background/job_poll`（`:212-372`） | 寫 `inst_daily`、更新報價、清快取 | 期交所、證交所、櫃買 | 重（最多等 240 秒） | — | **永久不可** |
| `jobrun.status(ensure=True)`（`jobrun.py:110-141`） | DDL | 可能（休市表，`ensure=False` 也一樣，`:94-107`） | 低 | 不敏感；`db_ok=False` 時仍會組出 late／missing（`:115-141`） | 只能用 `ensure=False`，並包在 `no_network()` 裡 |
| `research_archive.index/content`（`research_archive.py:141-161`） | DDL | 無 | content 可能數 MB | 內容是政府公開資料；但 `index()` 直接回傳 `url`、`status`、`error` 欄位（`:146-148`），公開路由另外過濾了失敗列與錯誤（`app.py:3123-3128`） | 有條件：只取成功列與核准欄位 |
| `research_archive.snapshot`（`:90-129`） | 寫入 | 14 個官方來源 | 最壞約 14 分鐘 | — | **永久不可** |
| `audit.run_audit/get_audit`（`audit.py:146-185`） | 只寫記憶體 | 證交所、櫃買；**快取過期時連 `get_audit(refresh=False)` 都會開背景執行緒重跑**（`:167-185`） | 30–60 秒以上 | 會透露最近有訊號的股票 | 不可；要用只能讀 `audit._cache` |
| `data_quality.*`（`data_quality.py:33-58`） | 純函式 | 無 | 極低 | 無 | 可 |
| `ops_center.snapshot`（`ops_center.py:391-433`） | 只寫 20 秒記憶體快取 | 包在 `no_network()` 裡（`:415-418`） | 中；每條 SQL 上限 3 秒 | 站主層級：資安卡含站主登入失敗、鎖定、會員登入失敗數（`:225-251`）；資料庫卡含容量與連線數；ctx 由 `app._ops_context` 提供（`app.py:1617-1634`） | 只取資料／排程類卡片的 `state` 與資料日期；**資安卡不外送** |
| `health.run_health`（`health.py:471-482`） | **寫 meta 探針**（`:376`）＋DDL | Yahoo、MOPS、Telegram getMe | 重 | 例外原文可能含 DB 主機名（`:370`，推論） | **不可** |

**重要提醒【事實】：** `data_fetcher.no_network()` 是執行緒旗標，**目前只有休市表會檢查它**（`data_fetcher.py:2598-2612`）。它不是網路沙箱，不能拿來當「保證不連外」的安全邊界。

---

## 3. LLM 層差距（規格 §8、§12、§14）

| 規格要求 | 現況【事實】 | 差距 |
|---|---|---|
| 多輪工具調用 | `complete(system, user, max_tokens, timeout) -> str|None`，單輪文字（`llm.py:212`） | 需要新的工具調用介面；**不能改** `complete()` 的行為（報告在用：`reports.py:265, 635`） |
| 不盲目 fallback | 第一家失敗就無聲改用下一家，只寫 warning（`llm.py:228-230`）；報告上標示的模型取自 `provider_name()`，不是實際回應的那家 | Agent 必須用**指定供應商、失敗就停**；舊報告的模型標示錯誤列為獨立小修（BLOCKERS B-12） |
| 原子預算 | Claude 有程序內鎖＋在途預留（`llm.py:434-473`）；DB 帳本是讀改寫（`llm.py:95-125`）；`job_llm_usage_flush` 每 5 分鐘補寫；暫存未寫入時 Claude 額度視為「無法確認」（`llm.py:377-381`） | 跨程序（部署重疊）沒有原子保護；Agent 需要自己的 DB 單列計數器（PROPOSAL §4.3），且**不寫入** `llm_usage` |
| 計價 | 寫死 $4／$20 每百萬 token（`llm.py:350`） | Agent 預算要用同一張價目表，避免兩套數字 |
| 供應商 | Gemini、Groq 走 raw requests；Anthropic 走 SDK `anthropic==1.17.0`，`max_retries=0`（`llm.py:478`）；**沒有** openai 套件（`requirements.txt`） | 規格原型用 OpenAI Responses API，需要新增依賴與新的資料外送對象（BLOCKERS D-1） |
| 額度期限 | Claude 贈送額度 2026-11-30～**12-11**，到期後預設不呼叫（`llm.py:362-363`） | G2 開始時 Claude 可能已不能用；要站主決定付費方案（D-2） |
| 免費方案的資料使用條款 | 未查證 | Gemini、Groq 免費方案可能會把輸入拿去改進模型；在確認前，**不送任何非公開資料** |
| 文件 | 模組說明寫「全部用 requests、不綁 SDK」（`llm.py:5`），已過時 | 小修 |

---

## 4. 平台與資安差距（規格 §10、§11）

| 項目 | 現況【事實】 | 對 Agent 的意義 |
|---|---|---|
| 站主驗證 | 真正的站主判斷是 `members.is_owner`，依 `OWNER_EMAILS`，沒設時退回程式內寫死的預設值（`members.py:671-680`，NEW-10）；單人模式或明確設定 `OWNER_FAIL_OPEN=1` 時會放行（Codex 審查指出，`members.py:646-655, 787-807`） | `owner_action`（`app.py:907-918`）包含站主檢查、X-TS 標頭、稽核紀錄，但**單靠它不夠**：Agent API 另外要求「已登入＋明確站主名單＋非 fail-open 設定」，否則拒絕 |
| `admin_auth.admin_required` | 預設 `ADMIN_AUTH_REQUIRED=0`，裝飾器等於沒作用（`admin_auth.py:17-18`） | **不能把它當成一層防護** |
| 只靠 gate 擋的站主路由 | `/api/admin/deliveries`、`/jobs`、`/perf` 沒有路由裝飾器，只靠 `members.gate` 的 `_OWNER_ONLY_GET` 前綴（`members.py:664`）（已抽查） | 新的 `/api/admin/agents/*` 要同時有裝飾器與 gate，縱深防禦 |
| 寫入型站主 API 缺 X-TS | `/api/learning/backfill_champion_r`（`app.py:1207-1209`，`owner_required`＋預設無作用的 `admin_required`）、`/api/test/telegram`（`app.py:5037-5038`，只有 `owner_required`）（已抽查） | 既有小缺口，列入 BLOCKERS（B-9）；Agent API 一律用 `owner_action` |
| CSP | `script-src` 仍有 `'unsafe-inline'`（`app.py:929`） | AI 文字輸出**只能**用 `textContent`／`escH` 顯示；SEC-08（移除網址、限長、標「AI 生成」）是開放 Agent 頁面的前提 |
| 會員資料隔離 | 會員端欄位剝除只在 `after_request`、而且只對特定路徑生效（`members.py:817-848, 984-1019`） | **Agent 直接呼叫 Python 函式不會經過這層**；匯出器必須自己做欄位白名單 |
| 限流 | `protect`：每 IP 每分鐘 240 次；重型端點每分鐘 40 次、同時 6 個 | Agent API 要有自己的配額與單一 worker 上限 |
| CI 安全掃描 | `pip-audit` 每次 push、PR 都跑，每週再加跑一次（`.github/workflows/security.yml:5-9`）；**沒有** SAST、沒有密鑰掃描（SEC-10） | 新增依賴前要先補 |
| 測試隔離 | conftest 強制 SQLite（載入時移除 `DATABASE_URL`），並只在 `requests` 的 `HTTPAdapter.send` 擋網路（`tests/conftest.py:1-10, 69-86`）；anthropic SDK 走 httpx，**不在攔截範圍**；已有 anthropic 假客戶端（`tests/test_llm_claude_fallback_1203.py`） | G1 只用假供應商、不 import 任何 HTTP 客戶端，所以可以離線測試；但「0 次 HTTP」要另在 socket 層攔截才算證明；Postgres 行為（隔離等級、唯讀角色）要另跑真的 PostgreSQL |

---

## 5. 量化研究漏洞（Agent 會讀到的資料本身的問題）

這些不是 Agent 造成的，但 Agent 會把它們包裝成看起來很可信的報告。**它們不修，「模型退化」類報告就沒有意義。** 修正屬研究程式變更，要另外走核准，不在 G1 範圍。

1. **晉升只看 AUC，門檻比雜訊小。** 推薦條件是封存段 AUC 比基準高 ≥0.01（`learning_model.py:926-929`）；封存段只要求 ≥100 筆、≥8 天（`:730-731`）。【推論】n=100 時 AUC 的標準誤約 0.05。
2. **封存段被反覆查看。** 程式自己註明封存段其實是「開發測試資料」（`:941-943`），而且每次 GET 都會遞增查看次數。
3. **有洩漏的舊切分還在用。** `run_competition`、`factor_ablation`、最終權重擬合都用沒有 purge 的 `_walkforward_eval`（`:420-425, 603, 1069`）。舊 holdout 把缺出場日的列留在訓練段（`:783-784, 797-798`），而出場日缺漏時又用訊號日代替（`:122`）。
4. **標籤時間長度不一致。** 到期 15 天和 60 天的標籤混在一起（`shadow.py:105-113`）；embargo 3 天用的是日曆天（`learning_model.py:729, 743-748`）。
5. **截尾偏誤。** 訓練、實驗、挑戰者都只取已結案的列（`learning_model.py:59, 64`；`experiments.py:398`；`challenger.py:314`）。【推論】最近幾天只剩「很快出場」的單（多半是停損），而封存段剛好是最近 20%。
6. **版本混用。** learning、experiments、`matched_control_report`、`challenger.summary` 的對照組、paper，都沒有依 `config_ver` 過濾。12/02 Champion 換過版本（`DECISION_LOG.md:63`）。
7. **多重比較沒有校正。** 只回報 `family_size`（`experiments.py:469`）；程式算出 11，YAML 寫的是 10＋1，兩邊口徑不一致。預登錄內容寫死在程式裡（`:55-145`），程式和測試都不讀 `docs/experiments/*.yaml`。
8. **存活者偏誤。** `no_new_bars`、`no_fresh_price` 會被標成 unresolved，從所有已結案統計中消失（`shadow.py:1519-1541`）。
9. **競態。** `train_and_eval` 的「先檢查再寫入」不是原子操作；和 `promote_champion` 同時執行時，可能出現中繼資料與權重不一致。沒有 champion 時，第一次手動訓練就會直接影響影子評分，等於繞過晉升關卡（`learning_model.py:518-526`）。
10. **E11 是抽樣資料。** `gate_bearish_long` 不在全數保留的類別裡（`shadow.py:646`），受每原因 50 筆、總計 220 筆的抽樣上限影響（`:29-30, 805-813`）。

**【提案】Agent 這邊的對策（不改研究程式）：**
- 匯出器一律帶出 `config_ver` 分組、定案狀態、樣本數，以及「本指標的已知限制」欄位。
- 驗證器發現樣本不足或版本混用時，強制把結論降成「假說」或「資料不足」。
- 永遠不給 Agent 封存段的明細；AUC 只能以「影子模型指標，不代表交易績效」的身分出現。

---

## 6. 功能重複與可重用

| 規格提議 | 已存在 | 建議 |
|---|---|---|
| Data Quality Agent | `ops_center.py`（8 張卡片、20 秒快取、`no_network`、每條 SQL 3 秒上限）、`freshness`、`jobrun`、`source_health.summary`、`health_watch` 每小時跑（`scheduled_jobs.py:1618-1677`） | **不新建資料品質 Agent。** 第一個任務直接讀 `ops_center` 的快照，Agent 只負責「解讀＋分診＋寫給站主」 |
| `agents/audit.py` | 根目錄已有 `audit.py`（資料對帳） | 新模組改名 `agent_audit`，避免 import 混淆（規格自己也提到） |
| Research Memory 8 張表 | `job_runs`、`delivery`、`notice_log`、`run_lease`、meta | G1 先用 3 張表（runs、events、artifacts），其他等需要再加（見 PROPOSAL §4） |
| 報告 | `reports.py` 盤前／盤後／個股 AI 報告 | 不取代。Agent 週報是**站主專用的研究文件**，不推給會員、不進正式推播 |
| 外部 AI 審查 | 目前由使用者人工把 diff／報告交給 ChatGPT、Codex（`AI_ROLES.md` §3） | 雙 AI 審查在 G5 之前維持人工 |

---

## 7. 效能與資源

- 【事實】記憶體平常 200–460 MB，高峰約 1.07 GB（掃描時），已設 `MALLOC_ARENA_MAX=2`。2 GB 上限扣掉高峰後還有餘裕，但不大。
- 【事實】全市場掃描每次約 30 分鐘、平均 0.25 CPU、高峰約 315 MB（`docs/ops/SCAN_5X_DESIGN_1129.md:72`），8 條執行緒（`scanner.py:1069`）；**平日** 5 次：06:00、08:20、16:30、18:30、22:00（`app.py:206, 213-214, 312`），另有 06:50、19:20、22:50 看門狗補跑。
- 【事實】APScheduler 沒有另外設定 executor，用預設 10 條執行緒的執行緒池（`scheduled_jobs.py:30-31`）。
- 【推論】Agent 的輕量任務主要是在等 LLM 回應（I/O），CPU 很低。真正的風險是：
  1. 占住 gunicorn 的請求執行緒（12 條）。
  2. 匯出器的全表查詢和掃描搶資料庫。
  3. 被 16:15 重啟或部署中斷。
- 【事實】`scanner.is_scanning` 是 property（`scanner.py:456-458`），而且只看本程序的鎖，部署重疊時看不到另一台的掃描。
- 【事實】所謂空檔其實不空：10:00–12:50 有每分鐘的 `intraday_check`（`app.py:232`）；14:00–15:45 有 `freshness_poll` 每 5 分鐘、`final_bars`、14:50 `finmind_warm`、15:35 `refresh_universe_if_stale`（`app.py:234, 236, 283, 293`）；每天 03:23 `privacy_purge`（`app.py:263`）；22:50 看門狗可能補掃到 23:00 之後。
- 【提案】Agent worker 是一條**獨立的背景執行緒**，不在請求執行緒或 APScheduler 執行緒池裡；掃描狀態改以 DB（`run_lease`／`job_runs`）判斷，時段見 PROPOSAL §4.4。

---

## 8. 對規格與原型的審查意見

### 8.1 規格層面
1. **「九個角色」是組織圖，不是架構。** 規格 §4 自己也說不需要十個模型實例。建議文件裡只保留「單 Agent＋確定性驗證器＋（G5 以後）獨立審查者」三個實體，其他角色等有實際任務再加。
2. **G3 的「原正式訊號與風控對相同凍結輸入保持一致」（A13）應該從 G1 就開始測。** 做法很簡單：在 flag 關閉和開啟兩種狀態下各跑一次現有全套測試，結果必須相同。
3. **規格 §12 的預算預設為 0 是對的。** 但要補一條：**站主核准的不只是金額，還有「哪些資料類別可以送給哪一家」**，而且要記進 DECISION_LOG。目前 `AI_ROLES.md` §3 寫的是「外部 AI 沒有自動化串接」，Agent 送資料給外部 AI 等於改變這條治理規則。
4. **時效判斷不能用單一 24 小時。** 規格自己也說了。現有 `freshness.DATASETS`（`freshness.py:22-32`）已經有各資料集的公布時間與交易日曆，應直接重用。
5. **報告裡的數字與結論。** 規格要求「server 校對數值」。只驗數值不夠：正確的數字仍可能被配到錯的資料集、日期、單位或比較方向（兩份審查都指出）。【提案】**可發布的判斷改成有限、有型別的 claim**（例如 `dataset_stale(dataset, expected_date, observed_date)`），由伺服器依證據計算真假並產生文字；LLM 只負責挑選要檢查哪些 claim、排序與寫「假說」欄的自由文字，假說欄明確標示「未驗證」。詳見 PROPOSAL P3。
6. **OpenAI vs 現有供應商。** 規格原型用 OpenAI。專案現有付費管道是 Anthropic（SDK 已鎖版本，有假客戶端可測），免費管道是 Gemini／Groq。建議 G1 只做「供應商介面＋假供應商」，G2 由站主選一家（D-1）。

### 8.2 原型 `research_agent.py` 的問題（補充規格 §14 沒列到的）
1. `json.loads` 預設接受 `NaN`／`Infinity`，也接受重複的 key（後者靜默覆蓋前者）。`load_snapshot` 沒擋，要等到 `dispatch` 時 `allow_nan=False` 才炸。
2. `data['generated_at']` 缺欄位時拋出 `KeyError`，沒有被接住，CLI 直接崩潰。
3. API 例外（逾時、429、5xx）完全沒有處理，任何一次失敗都直接崩潰，也沒有記錄。
4. `include=['reasoning.encrypted_content']` 只有推理模型支援；換成一般模型會直接回 400。
5. `dispatch` 只要該段不是 `None`、也不是 `ok: False` 就算成功；`{}`、`[]`、`{"ok": true, "data": []}` 都會被算成「有效證據」。
6. `evidence` 只記錄「哪一段被讀過」，不記錄內容雜湊，所以報告無法回溯「當時看到的是什麼」。
7. 最後回傳的是自由文字，沒有任何結構，也沒有驗證；數字完全由 LLM 自己寫。
8. 目標字串直接當成使用者訊息送出，只有長度限制。
9. `--allow-external-ai` 只是 CLI 參數，任何能執行指令的人都能加。

---

## 9. 測試基準

同一 commit（`1e54c0e`）執行專案標準全套測試指令（`CLAUDE.md` 常用指令）：

- 指令：`python -m pytest -q -p no:warnings -x --ignore=tests/test_landing_browser.py --deselect tests/test_finmind_data.py::test_stock_pack_rejects_bad_code_and_survives_empty`
- 收集與排除：忽略 `tests/test_landing_browser.py`（需要瀏覽器）、取消選取 1 項需要外網的測試；`-x` 遇錯即停
- 環境：沙箱、SQLite（conftest 強制）、網路由 conftest 攔截
- 結果：**2165 passed、1 skipped、1 deselected，0 failed，363.54 秒**

這是 G1 的回歸基準：G1 之後在 flag 關閉時，這份結果必須完全相同（A01、A13）。

---

## 附錄 B：交叉審查紀錄（2026-12-05）

本文件初稿由 Codex（唯讀）與另一個獨立 Claude 審查者各審一次，逐條對照原始碼查證後修正。主要修正：
- `shadow.ensure_table` 除了 DDL 還有資料回填 UPDATE 與 meta 寫入；`slo_report`、`jobrun.status(ensure=False)` 也可能碰到休市表網路。
- `paper.simulate_paper_portfolio`、`portfolio_risk`、`research_archive.index`、`source_health.summary`、`ops_center` 的敏感欄位判定改嚴。
- `audit.get_audit` 在快取過期時會連外。
- 站主判定有 fail-open 分支，`owner_action` 不足以單獨把關。
- conftest 的網路攔截只涵蓋 `requests`；SQLite 測不出 Postgres 的並行問題。
- 掃描時段、`is_scanning` 是 property、「安靜時段」其實有工作。
- 行號與出處更正：`llm.py:95-125`、掃描耗時出處、CI 掃描頻率、`backfill_champion_r` 的裝飾器、config_hash 是前 12 碼。
