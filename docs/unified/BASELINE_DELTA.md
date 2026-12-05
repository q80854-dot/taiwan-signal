# 基準差異（BASELINE_DELTA）

- 版本：v1.3（2026-12-05 臺北，W00 第一階段，只讀；經 Codex 三輪獨立審查修正）
- 對應 V2 ID：G01（部分）、TS-010（部分）、O06／V25（部分）
- 本文件是**現行基準**。`docs/ai-governance/SYSTEM_BASELINE.md`（11/08，e83403c）保留為歷史快照，不覆寫（V2 TS-010：歷史報告不可覆寫）。

## 1. 三個基準點

| 基準 | SHA | 來源 | 用途 |
|---|---|---|---|
| B0 稽核基準 | `cca2e8c` | 12/04 B0 稽核 | 原 95+ 審查的程式版本 |
| V2 規格基準 | `1e54c0e` | V2 主規格附錄 A.4 的行號連結 | 62 項 TS 稽核的行號所指版本 |
| **目前（本次檢查）** | **`a0bb1c6d21cb80e46577fd359337e254e062ad97`** | `git rev-parse`；main | 本矩陣所有現況判定的版本 |

註：本次檢查用的 worktree HEAD 與 `origin/main`（遠端追蹤 ref）皆為 `a0bb1c6`；本機另一個 `main` 分支 ref 可能過時，不作為依據。

正式站版本（部署觀測）：`GET /healthz` 回 `{"commit":"a0bb1c6d21cb","config_version":"f233cd85a876","ok":true}`（2026-12-05 22:40 臺北）。**正式站＝main＝本次檢查 SHA**。
策略雜湊 `config_version` 仍為 `f233cd85a876`（與凍結值一致，Champion 未變）。

## 2. 差異範圍

| 區間 | 檔案 | 增／刪行 |
|---|---:|---|
| `cca2e8c` → `1e54c0e`（B0 之後到 V2 規格基準） | 132 | +22069／−1883 |
| `1e54c0e` → `a0bb1c6`（V2 規格基準之後） | 22 | +3653／−939 |

### 2.1 `1e54c0e` 之後的提交（避免重做）

| 提交 | 內容 | 對 V2 的影響 |
|---|---|---|
| `7a03298` | Agent G0 文件（只有文件） | 無程式影響；見 `docs/agents/` |
| `7af0322` → `0fa86a5` | Agent G1 原型，**已在本分支 revert**（展示後經站主同意才恢復） | main 不含 G1 |
| `9b2906b` | SLO 草案 v0.2、Staging 設計 v0.2（待站主核准） | 對應 W22（O04/V24 規劃）、W07（staging 前置） |
| `fab57eb`／`c0dcf2a`／`97ed48e`（PR #331，合併 `2e2d32a`） | 第 3 階段路由拆分：57 條路由搬到 `routes/`，行為不變；路由表快照逐筆比對 | I07、TS-055 **部分**（見矩陣） |
| `28260a8`／`3eaefe2`（PR #332，合併 `a0bb1c6`） | 臺北時間顯示（影子 as_of、匯出檔名）、訊號血緣快取失敗不快取、休市日不發盤前／盤後總整理 | 與 230 ID 無直接對應；不影響 TS-001～013 判定 |

### 2.2 TS 稽核引用檔案的現況（blob SHA 前 12 碼）

| 檔案 | `1e54c0e` | `a0bb1c6` | 結論 |
|---|---|---|---|
| `protect.py` | 3fff92c0145a | 3fff92c0145a | 相同：TS-001 外層、TS-006、TS-013 行號仍有效 |
| `risk_manager.py` | 47c80e8389c0 | 47c80e8389c0 | 相同：TS-007、V17 |
| `scanner.py` | 76cddaa86ec4 | 76cddaa86ec4 | 相同：TS-009、V14（凍結 Champion 檔） |
| `signal_engine.py` | 51effa97cf2b | 51effa97cf2b | 相同（凍結 Champion 檔） |
| `admin_auth.py` | 09da48bb351f | 09da48bb351f | 相同：TS-005、TS-006 |
| `shadow.py` | 1c939132f19a | 1c939132f19a | 相同：TS-008 |
| `members.py` | caca73a2ebbd | caca73a2ebbd | 相同（隱私限制：本輪未讀內容，只比對 blob） |
| `app.py` | 60688462afa1 | 15434468956e | **變更**：路由拆分＋時區；內層快取 `_shared_cache` 程式本體與起始行（67）皆未變 |
| `scheduled_jobs.py` | d269d7effca1 | 5161583675f5 | **變更**：只加休市日跳過；`_push_report_tg` 本體未變（74–111） |
| `state_store.py` | ccb038ba09ba | 824be6bc38fa | **變更**：只改血緣快取失敗處理 |

結論：V2 附錄 A.4 的 TS-001～TS-013 位置在目前 HEAD 仍適用（行號差異已在矩陣註明）。

## 3. 結構與環境（只列存在與數量，不列設定值）

| 項目 | 目前值 | 取得方式 |
|---|---|---|
| 追蹤檔案數 | 930 | `git ls-files \| wc -l` |
| HTTP 路由規則 | 166 條（規則×業務方法 171 組，不含 HEAD／OPTIONS）；分布 app 80、members 24、routes.admin 19、routes.backtest 17、routes.learning 13、routes.diagnostics 8、feedback 4、static 1 | 以 `DISABLE_SCHEDULER=1`、暫存 SQLite 匯入 app 後列舉 `url_map`；快照 `tests/fixtures/route_table_pre_split3.json` |
| 排程工作 | 64 個 ID | 靜態展開 `setup_scheduler()` 得 64 個 ID，與 `tests/test_app_split_jobs_1205.py:142–168` 的清單一致（Codex 12/05 核對）；正式站 12/05 拆分部署後日誌亦為 64；`a0bb1c6` 未改排程註冊（`git diff 2e2d32a a0bb1c6 -- app.py` 無 `add_job` 變動）。本機 `DISABLE_SCHEDULER=1` 匯入不建立排程，故不以執行期重數 |
| `app.py` 行數 | 4458（V2 引用 5,371 → 拆分後） | `wc -l` |
| `scanner.py`／`scheduled_jobs.py` | 3096／1706 | `wc -l` |
| Python | 正式（Render）與 CI：**3.14.10**（`.python-version`、`runtime.txt`；CI 讀 `.python-version`）。**本機重現與本機測試：3.13.18**（版本不同，本機結果不等於正式環境結果） | 檔案內容、`python --version`、`.github/workflows/tests.yml:12–17` |
| 依賴鎖定 | `requirements.txt`（`==` 釘選）＋ `-c constraints.txt` | 檔案存在 |
| CI | `.github/workflows/tests.yml`（pytest）、`security.yml`（pip-audit）；`a0bb1c6` 兩項 **success**：pytest Actions run 47530321023（14:30:36Z 完成）、pip-audit run 47530320993（14:24:33Z） | `gh api repos/q80854-dot/taiwan-signal/commits/a0bb1c6d21cb80e46577fd359337e254e062ad97/check-runs` |
| Render 服務 | web service 1 個（`srv-da8l…`，主機時區 UTC）；正式 Postgres 1 個 | 先前部署紀錄；**升級 clone DB 依規定不查詢、不讀取、不刪除** |
| DB schema | **未取得**（需站主同意以唯讀方式查 `information_schema`，只輸出表名與欄位型別） | 見 BLOCKERS_CURRENT B-05 |

## 4. 測試基準

| 項目 | 結果 |
|---|---|
| 測試收集 | 2181 項（12/05 本輪本機執行 `pytest --collect-only -q --ignore=tests/test_landing_browser.py` 的結果；原始輸出未另存） |
| 本機全套（Python 3.13.18） | **2179 passed、1 skipped、1 deselected**（12/05 PR #332 驗證時；本輪加入 docs/unified 後重跑結果相同，173 秒） |
| 排除項目與原因 | `tests/test_landing_browser.py`：需要 node＋playwright（CI 沒有時檔內自動略過），本機全套另跑以縮短時間；`test_finmind_data.py::test_stock_pack_rejects_bad_code_and_survives_empty`：本機環境排除；**當時排除原因未記錄**（測試本身已 mock FinMind 與官方補位，不足以反推原因），列為待補；CI 全套不排除且同 SHA 通過 |
| `scripts/build_dashboard.py --check` | 一致（前端拆檔產物與原始檔相符） |
| CI 同 SHA | pytest success、pip-audit success |

V2 引用的「本機 20 fail／17 skip」（B0 §2.1）**已不是現況**；但 V25 要求的 mutation／golden／contract 測試仍未建立，故矩陣標 PARTIAL 而非 PASS。

## 5. 無法取得的基準（列存取失敗，不推測）

| 缺件 | 狀態 | 解除條件 |
|---|---|---|
| Taiwan Quant（TQ）repo、v13／v61、甲／乙／甲＋規格、最新研究分支 | 本 session 無權限 | 站主把 TQ repo 加入 session 或提供唯讀副本 |
| B0 原件（BASELINE.md、BLOCKERS.md、B1_PROPOSAL.md、ACCEPTANCE_MATRIX.md） | repo 與上傳檔中都找不到 | 站主提供原件或指出位置 |
| 95 Master Review、Value plan、Dual Perspective 原文、白皮書 v14 | 同上 | 同上 |
| 正式 DB schema（遮罩） | 未查 | 站主同意唯讀查詢 |
| 研究 ledger（試驗帳本 N=34 等） | 屬 TQ | 同 TQ |

## 6. 重現方式

**A. 只讀、不匯入專案程式（任何人可直接跑）**

```bash
git rev-parse HEAD                              # a0bb1c6d21cb80e46577fd359337e254e062ad97
git diff --stat 1e54c0e a0bb1c6
for f in protect.py risk_manager.py scanner.py; do git rev-parse 1e54c0e:$f a0bb1c6:$f; done
python scripts/build_dashboard.py --check
python docs/unified/data/build_matrix.py --check   # 只讀比對矩陣是否與資料一致（不加參數會覆寫矩陣）
```

**B. 本機隔離腳本，只匯入風控模組（不匯入 app、不執行會員模組）**

```bash
python docs/unified/repro/repro_w08.py .       # -I 乾淨環境、dotenv 替身、socket 連線與 DNS 攔截、暫存 SQLite；結束碼 0＝全部重現
```

**C. 會匯入 app（因此會執行會員模組程式碼）——依 OWNER_DECISIONS OD-1205-15 的核准範圍，在隔離環境執行**

```bash
python docs/unified/repro/repro_w04_w10.py .   # 同上隔離；結束碼 0＝全部重現、1＝有項目未重現、2＝隔離失敗
# pytest 收集／測試：tests/conftest.py 會移除 DATABASE_URL，但 config 仍會讀 .env，網路 mock 在 fixture 階段才生效。
# 請在沒有 .env、沒有正式憑證的環境執行，且不要接 `| tail`（會吃掉 pytest 的結束碼）：
env -u DATABASE_URL -u TELEGRAM_BOT_TOKEN -u TELEGRAM_CHAT_ID python -m pytest --collect-only -q --ignore=tests/test_landing_browser.py
```

既有紀錄：`docs/unified/repro/RUN_LOG_a0bb1c6.txt`（重現）、`docs/unified/repro/TESTS_LOG_a0bb1c6.txt`（矩陣引用的既有測試子案例，74 passed）。
