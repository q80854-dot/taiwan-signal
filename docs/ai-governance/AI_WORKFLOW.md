# Taiwan Signal｜協作工作流（AI_WORKFLOW）

> 對應雙 AI 交接文件 §4、§5 與 Phase 1（TS-GOV-002/003）。本檔定義任務狀態、標準流程、
> 分支/PR 規範、風險標籤、衝突規則與決策紀錄。角色見 `AI_ROLES.md`，正式策略保護見
> `CHANGE_CONTROL.md`。

最後更新 2026-12-23（§3、§8～§12 依 12/04 之後的現行流程更新；與 `CLAUDE.md` 衝突時以 `CLAUDE.md` 為準並回頭修正本檔）

---

## 1. 標準流程（不得跳關）

```text
需求提出
  → 工程端盤點現有程式與資料流
  → 研究端提出假設、數學規格、驗收標準
  → 工程端反向審查工程可行性與風險
  → 使用者核准開發範圍
  → 工程端獨立分支實作與測試
  → 獨立審查 diff／測試／研究定義
  → Backtest / Walk-Forward / OOS
  → Shadow → Paper
  → 雙方審查 → 使用者最終核准
  → 正式升級（若核准）
```

未通過就回到研究或修正階段。**Shadow／Paper 的結果不得以 Production 名義呈現。**

## 2. 任務狀態機

`PROPOSED` → `DISCOVERY` → `RESEARCH_REVIEW` → `APPROVED_FOR_DEV` → `IMPLEMENTING`
→ `TESTING` → `QUANT_VALIDATION` → `SHADOW` → `PAPER` → `APPROVED_FOR_RELEASE` → `PRODUCTION`

- 失敗標 `REJECTED`；回復舊版標 `ROLLED_BACK`。
- **狀態不得跳級**，須保留歷史紀錄（記於 `DECISION_LOG.md`）。

## 3. 分支與 PR

分支與合併現況（2026-12-23）：
- `main`：正式基準，**只透過 PR squash 合併**；合併到 `main`＝Render 自動部署。不 force-push、不改寫別人的歷史。
- 工作分支：目前以 `claude/<主題>-<日期>`（例：`claude/pulse-ok-fix-1222`、`claude/upgrade-1221-batch2`）對 `main` 發 PR；
  早期的 `claude/github-app-*` 單一工程分支已不是唯一做法。下列 `research/`、`feature/`、`hotfix/` 前綴為目標規範，尚未全面採用。
- `research/<task-id>-<topic>`：研究與實驗。
- `feature/<task-id>-<topic>`：核准後功能實作。
- `hotfix/<task-id>-<topic>`：經核准緊急修正。

規則：
- **不得讓兩個 AI 同時直接改 `main`。** 每項任務有唯一 owner 與 reviewer；同一檔案有人正在改時，其他人不碰那個檔案，
  改動放到各自的 PR。
- 每個 PR 必須走 `.github/pull_request_template.md`：風險標籤／任務 ID 與核准紀錄、目的與範圍、
  受影響檔案/API/資料表、diff 摘要、測試與 CI 結果、（適用時）回測與資料洩漏檢查、
  安全/效能影響、**rollback 步驟**。每項修正說明依據（實測數據、log、官方文件）。
- CI 綠燈才合併（項目見 §10.2）。

## 4. 風險標籤（PR 標題或標籤擇一標示）

| 標籤 | 意義 | 門檻 |
|---|---|---|
| `risk:none` | 文件/測試/顯示，**不碰決策** | CI 綠即可 |
| `risk:research` | 新增研究/shadow 程式，隔離於 Champion | CI 綠 + 不寫正式訊號/風控 |
| `risk:champion` | 改到被追蹤策略/風控常數 | **使用者核准** + 重產快照（見 `CHANGE_CONTROL.md`） |
| `risk:infra` | 部署/金鑰/排程/資料庫結構 | **使用者核准** |

判斷不確定時，往**高**一級標示。

## 5. 檔案修改衝突規則

- 同一任務內，Champion 決策路徑（`signal_engine`/`risk_manager`/`config` 被追蹤常數）
  與研究路徑（`shadow`/`learning*`/`regime`/`backtester` 研究用）**分開 commit**，
  好讓審查與回滾精準。
- 若兩路徑無法分離，標 `risk:champion` 從嚴處理。

## 6. 意見衝突處理

不投票、不以 AI 品牌或語氣決定。各自列出假設、資料、推導、不確定性 → 找出差異來源 →
設計**最小可區分實驗**。實驗完成前**維持 Champion、不採納爭議變更**，最後由使用者決定。

## 7. 決策紀錄

每個影響策略/風控/部署的決定，追加一列到 `DECISION_LOG.md`（日期、任務 ID、決定、理由、
核准人、對應 commit）。這是事後歸因與稽核的單一事實來源。

## 8. 部署時段與自動部署

### 8.1 手動部署時段（`CLAUDE.md` 第 6 條）

- 合併到 `main`＝部署，重啟約 2 分鐘。
- **交易日**建議 14:20～16:00。避開 09:00～13:35（新舊實例重疊會讓 MIS 請求加倍）、13:30～14:10（收盤定案），
  也避開正在跑的掃描與報告（06:00、08:20、16:30、18:30、22:00 掃描，21:35 盤後報告）。
- **休市期間**（週末、官方休市表上的國定假日）不用避開上述時段（站主 12/06）。
- 颱風等**臨時休市**例外：系統偵測到停班公告才會跳過排程（公告查詢失敗時 06:00 掃描、21:35 報告仍可能照跑）；
  部署前先確認維運中心顯示「休市」，否則照交易日規則。
- 休市結束後第一個交易日：部署要在當天 06:00 掃描前完成（建議前一晚 24:00 前開始），06:00 起恢復交易日規則。

### 8.2 自動部署（站主 12/10 核准，#364 於 12/20 合併）

- `.github/workflows/auto-deploy.yml` 定時執行 main 上的 `scripts/auto_deploy.py`（不用 `pull_request` 觸發，PR 改不到閘門程式）：
  平日 UTC 06～07 時每 10 分鐘（台北 14:00～15:59）、週末每 30 分鐘，另可手動（`dry_run=1` 只檢查）。
- 以下**全部**成立才合併，一次最多 1 個 PR：
  1. PR 有 `auto-deploy` 標籤，且最後一次加標籤的人是 repo 管理員（站主）。**Agent 不得自己加 `auto-deploy` 標籤。**
  2. 必過檢查 `pytest`、`pip-audit` 成功；其他檢查都已跑完且沒有失敗（`bandit` 只產報告、不擋；`gitleaks` 找到疑似金鑰會擋）。
  3. PR 已跟上 `main`（落後只留言提醒；Dependabot 的 PR 請它自己 rebase）。
  4. 部署時段：交易日只在 14:20～15:45（台北）開始合併；休市日（週末、`config.TW_MARKET_HOLIDAYS`）任何時間。
     休市表沒有當年資料時，平日一律當交易日。臨時休市不在休市表內，閘門照交易日處理。
  5. `main` 上次變更已過 10 分鐘。
  6. 不是草稿、沒有 `hold` 標籤、目標是 `main`。
  7. 沒有改到 `.github/workflows`（這類 PR 留言請站主手動合併）。
- 暫停：PR 加 `hold` 或拿掉 `auto-deploy`；全部暫停：在 Actions 頁停用這個 workflow。
- 注意：排程只在上述 cron 時刻執行，平日的國定假日也只會在台北 14:00～15:59 被檢查（閘門判為休市即可合併）。

## 9. 前端分段檔修改流程

1. 只改 `templates/dashboard/` 底下的分段檔（`00` 頁首、`1x` 樣式、`20` 版面、`3x`～`4x` 主程式、`90` 結尾），
   改完執行 `python scripts/build_dashboard.py` 重新產生 `templates/dashboard.html`，**兩者都要提交**；
   `python scripts/build_dashboard.py --check` 只檢查是否一致。直接改 `dashboard.html` 會讓 `tests/test_dashboard_build.py` 失敗。
2. 新增 `.js` 分段時，切點要落在最上層敘述之間（每段都要能單獨通過 `node --check`）；`.html` 分段切點落在樣式規則之間或頁面區塊之間。
   大檔接著切時序號後加一個小寫字母（例：`35a-`、`35b-`，排在同號原檔之後）。分段檔一律 UTF-8（不帶 BOM）、LF 換行。
3. 站主更新紀錄寫在 `20b` 最上面；`20b`～`20d` 在 `<!--owner-only:start` … `end` 之間，整段只送給站主（伺服器端移除）。
4. 測試要讀某段時用 `tests/_appsrc.py` 的 `dashboard_part()`（連同字母段一起讀）；讀後端原始碼用 `app_source()`。
5. 合併衝突只解分段檔，`dashboard.html` 不手動解，解完重新產生；拆檔前開的分支把 diff 移植到分段檔再產生；
   審查意見寫的 `dashboard.html:行號` 要先對應到分段檔再改。
6. 後端路由：新增 `routes/*.py` 模組要登記到 app.py 匯入清單、`tests/_appsrc.py` 的 `_ROUTE_FILES` 與
   `tests/test_routes_split_1205.py` 的 `ROUTE_MODULES`；全域名稱寫 `_core.名稱`。排程工作放 `scheduled_jobs.py`（不可 import app），
   測試替換工作內函式時 monkeypatch `scheduled_jobs`。
7. 請求路徑上的新外部抓取走 `req_budget`（或 `_bounded_payload`），等不到回 `stale` 或 503 `load_pending`，並評估是否加進 `_WARM_STEPS`（預熱不可碰 MIS）。
   盤中 MIS 衍生資料的新端點要經 `intraday_access.allowed()` 判斷，快取鍵加 `role_tag()`。

## 10. 測試與 CI

### 10.1 本機測試指令（與 `CLAUDE.md` 相同）

```bash
# 全套測試（約 3 分鐘；瀏覽器測試與一項需要外網的測試另外跑）
python -m pytest -q -p no:warnings --ignore=tests/test_landing_browser.py \
  --deselect tests/test_finmind_data.py::test_stock_pack_rejects_bad_code_and_survives_empty
```

- 測試環境不啟動排程器與開機背景工作（偵測 pytest 或 `DISABLE_SCHEDULER=1`）。
- MIS 會擋雲端開發環境 IP：**不能在沙箱做 MIS 線上測試**，只用單元測試。
- 2026-12-23 本機收集 5,133 個測試。

### 10.2 CI 項目

| workflow | job | 內容 | 擋合併 |
|---|---|---|---|
| `tests.yml`（push／PR） | `pytest-part` ×3 | 全套測試分 3 組同時跑（`scripts/ci_shard.py` 自動分配），Python 版本讀 `.python-version`，測試工具版本固定在 `requirements-ci.txt` | 由 `pytest` 彙總 |
| `tests.yml` | `pytest` | 彙總：3 組都成功才成功 | ✅ 必過 |
| `tests.yml` | `browser-part` ×3 | 安裝 Playwright＋chromium，設 `REQUIRE_BROWSER=1`（略過＝失敗），瀏覽器測試檔分 3 組 | 由 `browser` 彙總 |
| `tests.yml` | `browser` | 彙總：3 組都成功才成功 | ✅ 必過（auto-deploy） |
| `security.yml`（push／PR／每週一 09:17） | `pip-audit` | `pip-audit -r requirements.txt` 套件漏洞掃描 | ✅ 必過 |
| `security.yml` | `bandit` | 靜態資安掃描（中、高風險），`continue-on-error` | ❌ 只產報告 |
| `security.yml` | `gitleaks` | 完整歷史祕密掃描（`--redact`），測試用假字串逐字列在 `.gitleaks.toml` | 找到就失敗（12/27 起） |

## 11. 會員模組不可讀

- 依站主規則（DECISION_LOG 多處記「會員模組，依規則不讀」），AI 不讀會員模組：`members*.py`、`members_routes.py`、
  `templates/dashboard/37-members-watchlist.js`；`grep`／搜尋時要排除這些檔案。
- `templates/dashboard.html` 是串接產物、含上述分段內容，也不讀；要看前端就讀其他分段檔。
- 需要改到會員模組的項目（例：會員自選股是否另讀盤中快照、會員到價提醒）列為「未處理」，等站主同意讀取後另案處理，不猜測其內容。
- `docs/unified` 也不讀（站主常設規則）。

## 12. 其他常設規則摘要（細節以 `CLAUDE.md` 為準）

- 資料不可造假：抓不到顯示「—」，舊資料照實標資料日期。
- 策略不可擅改：`strategy_version._TRACKED` 內常數、選股、評分、門檻、風控的改動需使用者核准並寫
  `DECISION_LOG.md`、`CHANGE_CONTROL.md`；目前 `config_hash`＝`f233cd85a876`，不把新旗標加進 `_TRACKED`。
- 會員與站主分流：Telegram、系統告警、維運資訊只給站主；盤中 MIS 即時資料目前也只給站主（OWNER-1222-MIS-OWNER-ONLY）。
- 不要求使用者貼金鑰（金鑰由使用者在 Render 設定，程式只讀環境變數）；不碰 `taiwan-signal-pg-upgrade-clone-*` 資料庫。
- 回覆與文件一律繁體中文；日期、時段一律台北時間。
