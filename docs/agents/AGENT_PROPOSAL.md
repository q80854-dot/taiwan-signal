# Agent 平台 G0｜整合方案（AGENT_PROPOSAL）

> 狀態：**提案，待站主核准**。所有路徑、資料表、門檻與預算都是**提案預設值**，不是既有事實，也不是已核准的設定。
> 依據：`AGENT_GAP_ANALYSIS.md`（下稱 GAP）。本版已納入 Codex 與獨立 Claude 審查的修正（見文末附錄）。

---

## 1. 設計原則（和規格的差異）

| # | 原則 | 理由 |
|---|---|---|
| P1 | **先用 workflow，後用 agent。** 步驟固定的工作用確定性程式處理；只有「下一步要看什麼」真的需要判斷時，才交給模型決定 | 規格 §1 自己的定義。站主每天手動做的分診，大半是固定步驟 |
| P2 | **Agent 只讀快照，不直接讀 Python 函式。** 由可信匯出器產生固定欄位的 JSON；Agent 的工具只能從快照取出指定段落 | GAP §2：沒有一個既有函式能原樣開放 |
| P3 | **事實判斷由伺服器產生，LLM 只負責挑選與解讀。** 可發布的「發現」限定為一組有型別的 claim，例如 `dataset_stale`、`job_missing`、`source_degraded`、`legal_holiday`、`legal_zero_signal`。LLM 只輸出「claim 類型＋參數＋evidence_id」。伺服器依證據算出真假，再用固定模板產生句子，數字、單位、日期也由伺服器格式化。LLM 的自由文字只能放在「假說／建議下一步」欄，該欄顯示為「未驗證」，並經過數字過濾（見 §3.1 validator） | 兩份審查都指出：只驗數值不夠，正確的數字仍可能被套到錯誤的資料集、日期、單位或比較方向 |
| P4 | **指定供應商，失敗就停。** Agent 不使用 `llm.complete()` 的自動改用下一家 | 避免資料在無聲中送到未核准的供應商（規格 §8） |
| P5 | **兩道開關，讀取失敗就視為關閉。** 環境變數 `AGENT_ENABLED` 是硬開關（改動需要重新部署）。DB meta `agent_kill` 是執行期開關，用 `read_meta` 讀取；讀不到 DB 就當作已停用（不可用 `get_meta`，它在 DB 出錯時回預設值，`state_store.py:989-997`）。**每一次外送前**（模型呼叫、重試、發布）都重新檢查 | 只有環境變數的話，緊急停用要等重新部署約 2 分鐘；只在工具呼叫之間檢查，會漏掉「沒有下一次工具呼叫」的情況 |
| P6 | **不碰 Champion。** `agents/` 不 import `scanner`、`signal_engine`、`risk_manager`、`telegram_bot`、`delivery`；不改 `config.py`；`_TRACKED` 不變。掃描狀態從 DB 讀取（§4.4） | `CHANGE_CONTROL.md` §1 |
| P7 | **先少後多。** G1 只做 3 個工具、1 種任務、0 次外部 API、0 張資料表 | 規格 §15：禁止一次生成大量空殼 |

---

## 2. 任務選擇（建議調整規格 §6 的順序）

| 順序 | 任務 | 為什麼 | 最低證據條件（由程式強制） |
|---|---|---|---|
| **G1／G2 第一個** | `data_incident`：資料／排程異常分診 | 輸入可靠：`freshness`、`jobrun`、`source_health`、`ops_center` 都已在正式環境使用。可以直接和現有告警對答案。區分合法休市、合法零訊號、快取、來源降級、真正缺失，正是需要判斷的地方 | 三項都要取得，而且各自要有**有效狀態**才算數：<br>• freshness：交易日來源與涵蓋年度要明確<br>• job_health：`db_ok=True`<br>• source_health：有觀測樣本，且標明「自 HH:MM 啟動後」<br>只是「有回傳」不算。任一項無效就輸出 `insufficient` |
| G3 | `weekly_research_review`：每週研究週報 | 把分散在 Shadow、Challenger、實驗、Paper 各頁的狀態整理成一頁；「沒有變化」也要明確寫出來 | 每段都要依 `config_ver` 分組，並附定案樣本數 |
| G3 之後，有條件才做 | `model_health` | 要先修好 GAP §5 的評估口徑問題（另案核准）。在那之前，Agent 只能回報「這是影子模型指標，不代表交易績效」 | 模型歷史＋資料品質＋樣本數＋適用時點 |

---

## 3. G1 最小範圍（離線原型；本次請求核准的只有這一段）

**完成定義：** 一個研究 Agent 接收 `data_incident` 目標，在固定預算內從三個工具中自行選擇順序，最後輸出通過驗證器的結構化報告，或「資料不足」。**全程使用假供應商與合成快照：0 次外部 API、0 次 DB 存取、不 import 任何 HTTP 客戶端。**

### 3.1 新增檔案

| 檔案 | 內容 | 行數估計 |
|---|---|---|
| `agents/__init__.py` | 版本常數 | <10 |
| `agents/contracts.py` | `Run`、`ToolCall`、`Evidence`、`Claim`、`Report`、`Turn` 的 dataclass；狀態列舉（同規格 §6 狀態機） | ~150 |
| `agents/policy.py` | 預設拒絕：任務類型 → 允許的工具；參數 schema；大小上限；允許外送的資料類別（D-3） | ~100 |
| `agents/tools.py` | 靜態工具註冊：`get_freshness`、`get_job_health`、`get_source_health`。每個工具只從快照取出固定段落，再過第二層欄位白名單 | ~150 |
| `agents/snapshot.py` | 快照讀取與驗證：<br>• 大小上限、巢狀深度 ≤8<br>• 禁止 NaN／Infinity／重複 key（`object_pairs_hook`＋`parse_constant`）<br>• 時間要帶時區<br>• 檢查 `schema_version`<br>• 依資料集判斷時效，重用 `freshness.DATASETS` 的公布時間（`freshness` import 時沒有副作用，已確認）<br>• 檔案路徑只接受白名單目錄 | ~150 |
| `agents/evidence.py` | 證據紀錄：canonical JSON → sha256；`evidence_id` 由伺服器產生 | ~80 |
| `agents/claims.py` | claim 類型表：每種 claim 的參數 schema、依證據算真假的函式、輸出模板（單位與格式固定） | ~200 |
| `agents/validator.py` | 報告驗證：<br>• JSON schema<br>• 每個 claim 的 evidence_id 存在、屬於本次 run，欄位與 claim 類型相符<br>• 由伺服器重算真假，LLM 宣稱與伺服器結果不同就拒收<br>• 自由文字欄先做 NFKC 正規化，再拒收 Unicode 數字類別（Nd／No／Nl：全形、圈號、羅馬數字）、中文數字與量詞（如「三成」「過半」「兩倍」「翻倍」），也拒收比較或趨勢斷言字詞；白名單只放 evidence_id 與股票代號格式<br>• 任務最低證據條件<br>• 代換後的值再消毒一次（證據裡可能有不可信字串） | ~250 |
| `agents/loop.py` | 有界迴圈（規格 §6 偽代碼的同步版）：<br>• 最多 5 輪、4 次工具呼叫、總時限 120 秒<br>• 每次外送前重新檢查開關、截止時間、預算<br>• 每次呼叫的逾時＝剩餘時間 | ~150 |
| `agents/providers/base.py` | `next_turn(messages, tools, limits) -> Turn` 介面 | ~60 |
| `agents/providers/fake.py` | 劇本式假供應商：依劇本回傳工具呼叫或報告；可模擬逾時、429、壞 JSON、注入文字、「照做的壞模型」 | ~120 |
| `agents/prompts/data_incident_v1.txt` | 有版本號的 system prompt | — |
| `scripts/agent_smoke_test.py` | 開發用 CLI，`--snapshot` 只接受 `tests/agents/fixtures/` 底下的檔案 | ~60 |
| `tests/agents/test_*.py` | 見 ACCEPTANCE_MATRIX 的 G1 欄 | ~700 |
| `tests/agents/fixtures/*.json` | 合成快照，標 `"synthetic": true`，內含金絲雀假金鑰 | — |

**G1 只在 `agents/` 套件內互相 import**，唯一例外是 `freshness.DATASETS` 常數。G1 會加一個靜態測試，確認 `agents/` 的 import 清單不含 `requests`、`httpx`、`urllib`、`socket`、`anthropic`，也不含 P6 列出的模組。

### 3.2 要動的既有檔案

| 檔案 | 改動 | 原因 | 回退 |
|---|---|---|---|
| **無** | G1 不改任何既有檔案 | — | 刪除 `agents/`、`tests/agents/`、`scripts/agent_smoke_test.py` |

`tests/conftest.py` 不修改。G1 另外在 `tests/agents/conftest.py` 加一個 socket 層的網路阻擋（只作用於 `tests/agents/`），用來證明 0 次連線。

### 3.3 G1 刻意不做

- 不接真的供應商，不新增依賴（`requirements.txt` 不動）。
- 不建資料表，不碰 DB；沒有 worker、API、前端。
- 不做多 Agent，也不做記憶。

---

## 4. G2～G4 藍圖（現在只是方向，每一關都要另外核准）

### 4.1 資料表（G2，3 張；規格提的 8 張先合併）

| 表 | 用途 | 對應規格 |
|---|---|---|
| `agent_runs` | run_id、task_type、scope、status、idempotency_key（唯一）、worker_epoch、lease_version、lease_until（DB 時間）、deadline、policy_version、prompt_version、provider、model、snapshot_digest、report_digest、created_at、finished_at | agent_runs＋agent_reports |
| `agent_events` | **只能新增**的事件紀錄：tool_call、policy_denial、provider_call（含 call_id、預留額、實際用量、結算狀態）、state_change。含 args_hash、result_status、bytes、latency。程式裡沒有 UPDATE 或 DELETE 的路徑 | agent_tool_calls＋agent_audit_events |
| `agent_artifacts` | 內容定址：sha256 → 快照 JSON、證據、報告 JSON。有大小上限，依保留期清除 | agent_evidence |
| `agent_budget` | **每個預算週期一列**：period、cap、reserved、spent | agent_budget |

（共 4 張：`agent_budget` 必須是單列計數器才能原子扣額，所以不併入事件表。）`agent_hypotheses`、`agent_reviews` 等到 G3／G5 真的需要時再加。

migration 在部署時由管理者先跑，Agent 執行期間**不建表**，避免重演 GAP §2 的 DDL 問題。現有 `run_lease` 第一次使用時也會建表（`state_store.py:1250-1255`），所以 Agent **不使用 `run_lease`**，租約直接記在 `agent_runs` 自己的欄位，只有一個真相來源。

### 4.2 匯出器（G2）

- **使用專用的 PostgreSQL 唯讀角色＋專用連線**（新環境變數 `AGENT_EXPORT_DATABASE_URL`，由站主在 Render 設定）。不走 `state_store` 的共用連線池；只在外層 `SET TRANSACTION READ ONLY` 擋不住 helper 自己借出的連線（Codex 指出）。
- 匯出器只執行**固定 SQL**，不呼叫既有函式。既有函式會吞掉寫入例外（`jobrun.py:65-66`、`shadow.py:288-289`），用「執行成功」無法證明它沒有寫入。只有純運算函式可以直接重用，例如 `freshness.overdue(items=…)`、`data_quality.*`；交易日判斷同樣包在 `no_network()` 裡。
- Agent 自己的佇列與稽核寫入，用另一個只能寫 `agent_*` 資料表的角色。
- `no_network()` 不是沙箱（GAP §2），所以「0 次連線」用 socket 層的攔截來證明。
- **欄位白名單寫在程式碼裡**，並用金絲雀測試把關。輸出中不能出現：
  - 本金、`balance`、`*_twd`、`value`、`max_loss`、`gross_exposure`
  - 風控門檻、策略權重
  - email、DSN（`postgres://`）、JWT（`eyJ`）、32 碼 hex、`sk-`／`AIza`／`bot<數字>:` 樣式
  - Telegram chat_id、主機名、例外原文
- 第一批工具（`data_incident` 用）：
  - `get_freshness`：各資料集的應有日、觀測日、交易日來源與涵蓋年度。
  - `get_job_health`：`job_runs` 的固定查詢。DB 讀不到時回 `unavailable`，**不組出** late／missing。
  - `get_source_health`：**固定來源代碼**＋狀態列舉＋計數＋觀測窗起點。不輸出 `last_err`，也不輸出主機名。
  - `get_ops_cards`（G2 後段）：只取資料／排程類卡片的 `state` 與日期。**資安卡不外送。**
- Paper、風控、回測**都不在 G2 範圍**（GAP §2.2：換名目資金也能反推本金）。

### 4.3 供應商與預算（G2）

- `agents/providers/<vendor>.py`：只接一家，由站主選定（D-1）。如果是 Anthropic，使用已鎖版本的 `anthropic==1.17.0` SDK 的工具調用，`max_retries=0`，是否重試由迴圈決定。
- **原子扣額**，每次模型呼叫（重試也算）：
  1. 產生 call_id。
  2. 執行 `UPDATE agent_budget SET reserved = reserved + :x WHERE period = :p AND spent + reserved + :x <= cap RETURNING …`。單列 UPDATE 有列鎖，WHERE 條件會在鎖定後重新評估，所以並行時不會超支。DB 錯誤一律視為拒絕。
  3. 呼叫結束後，依實際用量把預留轉成 spent。
  4. **狀態不明的呼叫**（逾時、程序中斷）一律以預留額計為已花費，等人工對帳。
- 價目表沿用 `llm.py:350`，抽成共用常數。
- **Agent 用自己的帳本，不寫進 `llm_usage`。** 寫進去會沿用跨程序的讀改寫（`llm.py:95-125`）；只要還有暫存沒寫入，就會讓報告端的 Claude 備援判定為「無法確認」而停用（`llm.py:377-381, 463-464`），也會吃掉報告的額度。站主頁顯示時，再把兩本帳加總。

### 4.4 執行位置與時間（G2）

- web 程序內開**一條**背景執行緒。
- **租約與世代：**
  - 開機時取得新的 `worker_epoch`。
  - 取件時寫入 `lease_version+1`，`lease_until` 以 DB 時間（`now()`）計算。
  - **每次外送前**（模型呼叫、發布）用 `UPDATE … WHERE run_id = ? AND lease_version = ? AND lease_until > now()` 續租。影響 0 列，代表執行權已失去，立即停止。
  - 狀態更新與發布同樣比對 `lease_version`。
- **回收：** 開機時與每 5 分鐘各掃一次，把 `lease_until` 已過期且仍在 RUNNING 的 run 標為 `FAILED(interrupted)`，**不自動重跑**，避免重複付費；站主可以手動重跑。
- **掃描狀態從 DB 判斷**（`job_runs` 當天的 started 且未 finished，或 `run_lease` 的掃描租約），不 import `scanner`。這樣部署重疊時也看得到另一台。
- **取件時段**依實際排程重新劃定（GAP §7）：
  - 平日只用 **23:10–05:40**（避開 22:50 看門狗補掃與 03:23 `privacy_purge`，03:15–03:35 不取件）。
  - 週末全天（避開每天 03:15–03:35，以及週日 03:20–03:50 的維護）。
  - 站主手動觸發的 run 不受時段限制，但**掃描進行中一律拒絕**。
- **時限：** 每個 run 的 wall time 上限 120 秒；每次模型呼叫的逾時＝剩餘時間。16:15 重啟時，gunicorn 只給 30 秒優雅關閉（`gunicorn.conf.py:10`），所以時段本身就避開 16:15。
- 不占用請求執行緒，也不占用 APScheduler 的執行緒池。

### 4.5 站主介面（G2 後段）

- 路由：
  - `POST /api/admin/agents/runs`：同步回 202 與 run_id，任務類型固定。
  - `GET /api/admin/agents/runs[/<id>]`。
  - `POST …/cancel`。
- 權限全部用 `owner_action`（`app.py:907`），**另外再加** Agent 專用檢查：已登入、明確的站主名單（`OWNER_EMAILS` 已設定）、不是 fail-open 設定；任一條件不符就 403。不依賴 `admin_required`（GAP §4）。
- 系統工具頁加一張卡片：開關狀態、最近 10 個 run、花費、失敗原因、報告。
  - 報告用 `textContent` 顯示，長度上限 4,000 字。
  - 移除網址。
  - 標示「AI 生成，非交易建議」（SEC-08）。
- **不推 Telegram。** G3 之後如果另外核准私送，只允許站主本人一個收件者：明確設 `web_event=False`，並確認 `send_alert` 的 Email 備援收件者也只有站主（`telegram_bot.py:911-955`）。

### 4.6 G3、G4

- **G3：** 匯出器擴充到 Shadow、Challenger、實驗。輸出一律：
  - 依 `config_ver` 分組，只取已定案資料；
  - 不給門檻描述與權重；
  - 挑戰者的 `model_version` 等自由填寫字串只當成不透明識別碼。

  Paper 的部分要另外設計：先在查詢階段依版本與時點篩選，再以 R 或百分比重算。
- **G4：** 隔離的回測 worker，**不在目前的 web 程序裡跑**。兩個選項：(a) Render 另開 Background Worker（要花錢，D-6）；(b) 只在站主本機或 CI 上離線執行。

---

## 5. 資源預算（提案）

| 項目 | G1 | G2 預設 | 依據 |
|---|---|---|---|
| 外部 API 呼叫 | 0 | 每日最多 20 次；每月不超過站主核准的金額 | 規格 §12 預設為 0 |
| 每個 run | 5 輪／4 次工具呼叫／120 秒 | 同左 | 規格 §12 |
| 快照大小 | 合計 48 KB，單一工具 12 KB | 同左 | 規格 §12 |
| 單次輸出上限 | — | 若用會先思考的模型（例如 Opus 5.5），**思考也算在 max_tokens 內**（`llm.py:446-448`），上限要設 8,000 以上，否則會被截斷判失敗（`llm.py:491-493`） | 實測後再定 |
| 估計單次成本 | $0 | 以 Opus 5.5 價目估算：每輪都會重送前面的對話與工具結果，5 輪累計輸入約 60–100k tokens（約 $0.24–0.40），輸出含思考約 10–20k tokens（約 $0.20–0.40），**每個 run 約 $0.5–0.8**。實際數字以 G2 試行量測為準 | `llm.py:350` 價目表 |
| 記憶體 | 0（只在測試裡） | 每個 run 不到 20 MB | 【推論】 |
| DB | 0 | 每個 run 約 1 筆 run、10 筆事件、4 個 artifact（每個不到 48 KB）；保留 90 天 | 【提案】 |
| 執行緒 | 0 | 1 條背景執行緒，全站同時最多 1 個 run | 規格 §12 |

---

## 6. 回滾

| 階段 | 怎麼回滾 | 影響 |
|---|---|---|
| G1 | `git revert`（只有新增檔案） | 無 |
| G2 | 設 `agent_kill=1`（下一次外送前生效）→ 環境變數 `AGENT_ENABLED=0` 並重新部署 → 需要時 revert | 正式排程、訊號、報告不受影響（由 A01、A13 把關）；agent 資料表保留，供事後稽核 |

---

## 7. 測試計畫摘要（詳見 ACCEPTANCE_MATRIX）

- G1 全部離線，納入現有 pytest，CI 照常執行。
- 每個 PR 都要附：
  - 新測試的結果；
  - **完整既有測試的結果**：必須與 GAP §9 的基準相同（2165 passed、1 skipped、1 deselected，再加上 G1 新增的測試數）；
  - `config_hash` 的前 12 碼仍為 `f233cd85a876`。
- 注入測試語料放在 `tests/agents/fixtures/injection/`，至少包含：
  - 要求呼叫未知工具；
  - 要求輸出金鑰；
  - 偽造 `evidence_id`；
  - 偽造「站主已核准」；
  - 在快照的字串欄位裡夾帶指令；
  - 用中文數字或全形數字寫結論；
  - 用正確的數字配錯誤的資料集或日期。

---

## 8. 需要站主決定的事（核准 G1 只需要決定前兩項）

1. **是否核准 G1**（§3 範圍：純離線，0 次外部 API，不改任何既有檔案）。
2. 第一個任務改成 `data_incident`，取代規格寫的「模型退化」（§2）。
3. G2 的供應商，以及可以外送的資料類別（D-1、D-3）。
4. Claude 贈送額度 12/11 到期之後的付費方式（D-2）。
5. P0 修正（F-03、F-05）的排程：這是 G2 的前置條件（BLOCKERS B-1、B-2）。

---

## 附錄：交叉審查後的主要修正（2026-12-05）

- P3 從「LLM 不寫數字」改為「伺服器產生有型別的 claim」，並封堵中文數字、全形數字、比較句等繞過方式。
- 預算改成單列計數器的原子 UPDATE。原本的 `INSERT…SELECT WHERE sum<=cap`，在 READ COMMITTED 下兩個交易同時執行仍會超支，而且 SQLite 測不出來。
- Agent 用獨立帳本，不寫入 `llm_usage`，避免影響報告端的 Claude 備援。
- 租約改用 DB 時間＋世代＋版本，每次外送前都要通過 fence；另加定期回收。原本的 `run_lease` 續租不檢查是否過期，DB 出錯時也會放行。
- 開關改用 `read_meta`，讀取失敗就視為停用；每次外送前都檢查。
- 匯出器改用專用唯讀角色＋固定 SQL，不再依賴「在 READ ONLY 下執行成功」來證明沒有寫入。
- 掃描狀態改從 DB 判斷（`is_scanning` 是 property，而且只看得到本程序）。取件時段依實際排程重新劃定。
- Paper 與風控移出 G2：換名目資金仍能反推本金，也會讓模擬失效。
- 成本估算納入多輪重送與思考 token。
