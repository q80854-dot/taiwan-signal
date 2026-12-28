# 資料作業流程（SOP）

適用範圍：網站上所有來自官方或權威來源的市場資料，從官方公布到會員看到為止。
目前每種資料走到哪一步，看「系統工具 → 資料作業流程」（`/api/admin/data-sop`，只有站主看得到）。
下表的程式與測試名稱由 `tests/test_data_sop_1228.py` 核對：改名或刪掉而沒有更新這份文件，測試會失敗。

## 原則

1. 抓不到就顯示「—」。不補估計值，不把舊資料當成今天的。
2. 每個數字帶著自己的資料日期。日期不是今天，畫面要看得出來。
3. 官方數字彼此對不上時，先不給會員看，再查原因。確認前不改數字。
4. 遵守來源網站的規則。被拒絕就停下來、改用已核可的備援來源，不換方式硬抓。
5. 沒有核對過的資料寫「還沒核對」，不寫成通過。

## 八個步驟

| 步驟 | 做什麼 | 程式 | 測試 |
|---|---|---|---|
| 1 排時間 | 每種資料列出官方大約公布時間，再從每天的紀錄學「平常幾點到齊」 | `freshness.py:expected_date`、`crawler/planner.py:learn_from_freshness` | `tests/test_freshness.py::test_expected_date_before_and_after_publish`、`tests/test_early_close_1228.py::test_learns_real_arrival_before_listed_time` |
| 2 抓取 | 14:00～23:59 每 5 分鐘檢查；接近平常到齊的時間，法人、外資金額、期交所改為每 2 分鐘。已經到的不重抓 | `freshness.py:job_poll`、`freshness.py:job_quick`、`stock_universe.py:early_refresh` | `tests/test_freshness.py::test_job_poll_only_refetches_late`、`tests/test_early_close_1228.py::test_quick_only_near_learned_time` |
| 3 進件檢查 | 檢查日期、欄位、範圍、加總。回來的不是資料（驗證頁、改版）就記成失敗，不解析 | `crawler/validate.py:run_all`、`source_health.py:block_page` | `tests/test_crawler_stage1_1225.py::test_validate_dates`、`tests/test_crawler_stage1_1225.py::test_block_page_detection` |
| 4 存檔 | 連同資料日期寫入資料庫；存檔失敗要回報，不當成成功。官方原始檔另外保存，供日後比對 | `state_store.py:upsert_inst_daily`、`engine/observe.py:capture` | `tests/test_engine_s1_1226.py::test_inst_write_failure_reports_zero_and_not_ok`、`tests/test_data_quality_1227.py::test_capture_keeps_status_and_records_content_check` |
| 5 比對來源 | 同一天有兩個來源就逐項比；用過備援的數字，隔天拿官方原始檔對一次 | `crawler/validate.py:daily_cross`、`fallback_recon.py:run` | `tests/test_crawler_stage1_1225.py::test_cross_source_agree_and_disagree`、`tests/test_fallback_recon_1227.py::test_match_mismatch_and_waiting` |
| 6 顯示前核對 | 用官方自己的其他數字重算一次（例如年增率對金額、資產對負債加權益）。對不上的欄位，會員看到「核對中」 | `content_audit.py:evaluate`、`content_audit.py:apply_instrument` | `tests/test_content_audit_1228.py::test_revenue_pct_against_amounts`、`tests/test_content_audit_1228.py::test_held_only_changes_the_response_copy` |
| 7 上站 | 開著的頁面發現有新資料會自動更新。來源太慢時先給上次成功的資料，並標出那份資料的日期 | `freshness.py:status`、`req_budget.py:run` | `tests/test_freshness.py::test_status_marks_late_and_ok`、`tests/test_chart_truth_1228.py::test_missing_points_break_the_line_instead_of_becoming_zero` |
| 8 異常處理 | 過了表列時間 90 分鐘還沒到就通知站主；失敗原因記下來，累積後提出改進建議 | `freshness.py:overdue`、`crawler/ledger.py:note`、`crawler/planner.py:improvements` | `tests/test_crawler_stage1_1225.py::test_failbook_persists_and_counts_days`、`tests/test_crawler_stage1_1225.py::test_improvements_reason_by_kind` |

每天 07:27 另外跑一次整體核對（`scheduled_jobs.py:job_fallback_recon`）：步驟 5 的隔日比對，加上步驟 6 的全部規則。
只有新的不通過、規則異常或讀不到資料時，才通知站主。

## 出現異常時怎麼處理

| 面板顯示 | 代表什麼 | 處理 |
|---|---|---|
| 等官方公布 | 上一個交易日的資料正常，今天的還沒到公布時間 | 不用處理 |
| 還沒到 | 表列時間已過，還沒拿到 | 系統會繼續試。超過 90 分鐘先到官方網站看是不是官方延後；官方已經有檔案時，可用「手動匯入」放進官方原檔 |
| 日期不對 | 來源給的日期比應有的新，或格式不對 | 查抓取紀錄裡的回應內容，修正解析後補測試 |
| 沒通過 | 加總、範圍、兩個來源或官方數字彼此對不上 | 到官方網頁逐一核對：官方原文就是這樣，在「數字核對」放行那一個值；是我們解析錯，修程式並補測試；是備援錯，改回官方數字 |
| 規則一次命中太多檔 | 多半是官方改格式，或規則寫錯 | 系統會自動停用那條規則的隱藏動作。先查格式，修好再恢復 |
| 讀不到 | 這組狀態沒有讀出來 | 不當成沒事。重新整理一次，仍讀不到就查程式紀錄 |

正式資料庫的舊數字要更正，先留下原值，再由站主同意後執行。

## 更新速度怎麼量

- 「上站」是系統第一次看到當天資料的時間，精確度等於檢查間隔（2～5 分鐘）。官方沒有提供實際公布時刻，所以不寫「官方公布後幾分鐘」。
- 近 20 個交易日的中位數，和表列時間差 30 分鐘以上時，面板會提出調整建議；調整時間要改程式、過測試再上線。
- 加快只能靠「在對的時間試」，不能靠提高整體請求量。每個來源都有最短間隔與被拒絕後的冷卻時間。

## 新增一種資料時要做完的事

1. 確認來源可以這樣使用，登記在 `crawler/registry.py`（名稱、來源、會員能不能看）。
2. 寫解析，附一份官方原始檔當測試資料；日期不對、欄位改名、空檔都要有測試。
3. 每日資料加進 `freshness.py:status` 的清單；財報類加進 `content_audit.py:evaluate`。
4. 會員頁面要顯示資料日期與來源。
5. 會改變選股或評分的，先由站主核准，並寫進 `docs/ai-governance/DECISION_LOG.md`。
