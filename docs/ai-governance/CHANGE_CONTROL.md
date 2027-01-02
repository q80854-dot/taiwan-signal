# Taiwan Signal｜變更控管（CHANGE_CONTROL）

> 對應雙 AI 交接文件 §5、§9 與 Phase 1（TS-GOV-003）。本檔定義 Champion 正式策略如何被
> 保護、什麼變更需要使用者核准、如何升級、如何回滾。角色見 `AI_ROLES.md`，流程見
> `AI_WORKFLOW.md`。

最後更新：2026-11-08

---

## 1. Champion 是什麼、被什麼保護

**Champion＝目前決定線上訊號行為的規則式策略**（入口 `signal_engine.generate_signal_tw`，
參數來源 `config.py`；`learning_model` 的模型 champion 為 **shadow-only**，不碰正式決策，
見 `SYSTEM_BASELINE.md` §3/§5）。

三道保護：

1. **凍結（freeze）— TS-GOV-003**
   - `strategy_version.py` 把被追蹤的策略/風控常數（`_TRACKED`）集中算出穩定的
     `config_hash` 與 `strategy_version`（排除金鑰、使用者資金、時區/假日等非決策項）。
   - `docs/ai-governance/CHAMPION_SNAPSHOT.json` 凍結目前常數。
   - `tests/test_champion_freeze.py`：任何人改到被追蹤常數 → `config_hash` 與快照不符 →
     **CI 轉紅**，逼出一個有意識的 PR。這就是變更控管的硬閘門。

2. **可回溯（provenance）— TS-GOV-001**
   - 每筆訊號落盤時（`state_store.save_signal`）把當下的 `config_hash` + `strategy_version`
     寫進 `raw_json`。任何歷史訊號都能回答「這是哪一版策略產生的」。

3. **風控獨立（fail-closed）**
   - `risk_manager` 在資料不可用時阻擋，**AI 不得繞過**（見 `AI_ROLES.md` §2）。

## 2. 什麼變更需要使用者核准

| 變更 | 需核准？ | 為什麼 |
|---|---|---|
| 改 `_TRACKED` 內任一常數（如 `MAX_RISK_PER_TRADE`、`SIGNAL_THRESHOLDS`…） | ✅ | 改變線上決策行為 |
| 把 Challenger／shadow 模型升為 Champion | ✅ | 升級門檻見 §4 |
| 部署、金鑰、Render 設定、排程/資料庫結構 | ✅ | 影響正式環境 |
| 接券商、開啟實際下單 | ✅ | 最高風險 |
| 新增研究/測試/文件/顯示端點（不碰決策） | ❌ | 標 `risk:none`/`risk:research` |

## 3. 核准變更 Champion 常數的標準步驟

1. 在**獨立分支**改 `config.py` 的常數，commit（標 `risk:champion`）。
2. 跑 `python scripts/freeze_champion.py --check` 看差異；CI 此時會因快照不符而紅（預期）。
3. **取得使用者明確核准**（記入 `DECISION_LOG.md`）。
4. 核准後重新產生快照：`python scripts/freeze_champion.py`，commit 更新後的
   `CHAMPION_SNAPSHOT.json`。CI 轉綠。
5. PR 依 `.github/pull_request_template.md` 附：diff、測試、（適用時）回測/OOS、rollback。

> 未經步驟 3 的核准就重產快照＝繞過閘門，**禁止**。快照更新必須與被核准的常數變更同一個 PR。

## 4. 升級門檻（Challenger → Production）

依序不得跳關：**Backtest → Walk-Forward/OOS → Shadow → Paper → 雙方審查 → 使用者核准**。

升級證據包需含：研究假設與定義、commit/diff、資料來源與 point-in-time 證明、
單元/整合/回歸測試、樣本內與 OOS、成本敏感度、多空與分層結果、樣本數與信賴區間、
風險與失效情境、Shadow/Paper 報告、研究審查、工程審查、使用者核准、rollback 版本與步驟。

**阻止升級**的情況（任一即停）：關鍵資料缺失/延遲/衝突、回測與 Shadow/Paper 不一致、
成本超標、模型漂移或校準失效、風控資料不可用、CI 失敗、未來資料洩漏、重大樣本偏誤、
未授權修改 Champion。

> 現況：Paper 與券商閉環**未建**（`SYSTEM_BASELINE.md` §5）。在其建立前，升級鏈最多走到
> Shadow，不得宣稱可上實盤。

## 5. 回滾

- 凍結/可回溯/文件類變更：`git revert` 對應 commit 即可（純新增，無既有邏輯改動）。
- Champion 常數變更：還原 `config.py` 常數 + 還原 `CHAMPION_SNAPSHOT.json` 到前一版，
  跑 `test_champion_freeze` 確認綠燈。
- 變更前先確認可回滾版本存在；變更後跑回歸測試。

## 6. 變更紀錄（不在凍結清單內、但影響策略輸入的變更）

| 日期 | ID | 內容 | 核准 | 回滾 |
|---|---|---|---|---|
| 2027-01-02 | OWNER-0102-TWII-MONTH | `data_fetcher._fetch_twii()`：月初第一個交易日開盤前，證交所備援改用上個月最後兩天（日期核對不變）。影響主要來源都失敗時的大盤狀態 | 站主 1/2 核准 | 還原 `_fetch_twii()` 該段條件 |
| 2027-01-02 | OWNER-0102-VALFILL | `fundamentals._valuation_complete()`：估值檔不完整時再問官方，仍缺的沿用 5 個交易日內的上一份（原日期、標成舊資料）。影響缺檔當下的估值加減分 | 站主 1/2 核准 | `_valuation_entry()` 不呼叫 `_valuation_complete()` |
| 2027-01-02 | OWNER-0102-INTAKE | 融資融券、財報、三大法人、掛牌總表、選擇權的完整性檢查（見 DECISION_LOG）。只在來源異常時影響掃描輸入 | 站主 1/2 指示 | 還原本次提交 |
| 2027-01-02 | SEC-0102-SELFAUDIT | `inst_fix.reconcile()`：既有列被改掉超過重疊檔一半時不改、保留原值、通知站主（比照 accuracy_fix，門檻 0.5、重疊≥200）。只擋異常大量覆寫，正常修訂不受影響 | 站主 1/2 資安自審 | 還原 `inst_fix.py` 該段 |
| 2027-01-02 | OWNER-0102-REVFILL | `fundamentals._revenue_fill_short()`：月營收只抓到一部分時，缺的股票沿用上一份（保留原年月，標成舊資料）。影響缺檔當下的營收加減分 | 站主 1/2 核准 | 不呼叫 `_revenue_fill_short()` |
| 2027-01-02 | OWNER-0102-HOLIDAY-MARGIN | `data_fetcher.fetch_margin_change()` 改用 `_inst_scan_days()`：長假後第一天多問封關日的融資券；其他日子不變 | 站主 1/2 核准 | 換回 `_open_in_last_weekdays` |
| 2027-01-02 | OWNER-0102-BORROW | 放空借券費改從成交日起算，`costs.COST_VERSION` 改為 `2027-01-02`；已結案的紀錄不重算 | 站主 1/2 核准 | 還原 `borrow_start` 與 `COST_VERSION` |
| 2027-01-02 | OWNER-0102-RESEARCH | 影子與挑戰者統計四項（見 DECISION_LOG）；正式訊號與採用的模型不變 | 站主 1/2 核准 | 還原本次提交 |
| 2027-01-02 | OWNER-0102-HOLIDAY-INST | `data_fetcher._inst_scan_days()`：長假後第一天（最近 4 個平日只剩今天開市）掃描的三大法人多問封關日。影響當天 06:00、08:20 掃描的法人加減分；其他日子不變 | 站主 1/2 核准 | 把 `_inst_scan_days()` 換回 `_open_in_last_weekdays(4)` |
| 2027-01-01 | OWNER-0101-AUTOFIX | 正式資料更正（每天早上核對後自動執行）：`inst_daily_otc`、`valuation_daily`、`display_fill` 的 `margin_stk_tse`／`margin_stk_otc`，和官方不同或缺少的股票改成官方數字；上市三大法人沿用 `inst_fix.recheck`。條件與不改的情況見 `accuracy_fix.py` 開頭。不改門檻、權重、選股公式、進出場規則，config_hash `f233cd85a876` 不變。 | 站主 1/1（DECISION_LOG） | 停用：revert 該 PR；還原資料：meta `accuracy_fix` 依日期與項目存有原值（`null`＝原本沒有這一檔），保留 40 天 |
| 2027-01-01 | OWNER-0101-QUANT | 影子實驗的判定規則改為固定兩個時點（第 120、250 個滿期訊號日，各 2.5% 水準），E05／E06／E11 改看減同日對照的 E12～E14，新增 E15、E16。`execution.EXIT_CHALLENGERS` 多一個只供影子紀錄的 `stop15`，候選的特徵多記 `rev_ym`（schema fs-v3）。正式訊號、評分、門檻、風控與 config_hash `f233cd85a876` 不變。 | 站主 1/1（DECISION_LOG） | revert 該 PR；沒有新資料表，已寫入的 `alt_exits.stop15` 與 `features.rev_ym` 不影響舊程式 |
| 2026-12-31 | OWNER-1231-QUANT7 | `scanner._filter_and_rank` 的同產業去重與最終排序補上代號作為最後一個次序鍵（分數與既有排序鍵不變；凍結快照不含排序，不需更新）；`costs.trade_cost` 依賣出日套用債券 ETF 稅率 0、分批部位的進場手續費只算一次最低額，成本版本 `2026-12-31`，新結算的正式訊號會寫入版本、舊紀錄不改寫。間接影響：新結算損益會計入每日虧損上限的累計（`risk_manager.record_signal_loss`），門檻不變；下單台的股數與虧損試算沒有傳日期，維持原稅率。實驗判定與學習模型晉升條件只加嚴。不改門檻、權重、選股公式、進出場規則，`_TRACKED` 不變，config_hash `f233cd85a876` 不變。 | 站主 12/31（DECISION_LOG） | revert 該 PR（資料表只多可為空的 `cost_ver`、`champion_cost_ver` 欄位，可留著） |
| 2026-12-30 | OWNER-1230-NOTICE-GAP | 掃描排除名單：注意股名單公布後變成空的期間，沿用最近一次公布的那份（最多到公布日的下一個交易日）；處置、變更交易名單回空清單時當成沒讀到，沿用上一份。06:00、16:30 的掃描因此會多排除前一個交易日的注意股。門檻、權重、選股公式、config_hash `f233cd85a876` 不變。 | 站主 12/30（DECISION_LOG） | revert 該 PR（無資料表變更；meta `blacklist_notice_day:*` 可留著） |
| 2026-12-30 | OWNER-1230-SCAN-FIX5 | 凍結檔變更：`scanner.py` 三大法人只拿到一部分時整批不用（不改加減分公式）。其他：`data_fetcher._apply_official_bar` 除權息日不補接未還原的官方 K 棒；`fundamentals` 估值與財報比率重啟後可讀回上一份；上櫃當沖比重取最新日期；`fund_score.build_quality` 淨值為負的 ROE 不計分。門檻、權重、選股公式、config_hash `f233cd85a876` 不變。 | 站主 12/30「同意先準備這 5 項修正」「同意五項 1/1 上線」（DECISION_LOG） | revert 該 PR（無資料表變更；meta `obar_held`、`valuation_last:*`、`pq_last:*` 可留著） |
| 2026-12-30 | OWNER-1230-BACKUP-SOURCES | 月營收、除權息、重大訊息、休市表、VIX、三大法人在主要來源抓不到時的備援（新檔 `backup_sources.py`）；臺北市上午停班判定為全日休市。來源正常時輸入相同（新舊版本以同一批輸入逐項比對一致）。不改門檻、權重、選股公式，config_hash `f233cd85a876` 不變。 | 站主 12/30（DECISION_LOG） | revert 該 PR（無資料表變更；meta `monthly_revenue_last`、`official_holidays_last`、`vix_last_close` 可留著） |
| 2026-12-30 | OWNER-1230-BTSTAT | 回測顯示統計：組合回測天數與平均同時持倉不含暖身期、單檔期末估值報酬率分母改用出場前資金；`data_fetcher` 週線重抓多寫一行對照日誌（不改抓法與數值）。不改門檻、權重、選股公式、進出場規則，config_hash `f233cd85a876` 不變。 | 站主 12/30（DECISION_LOG） | revert 該 PR（無資料表變更） |
| 2026-12-29 | DATA-1229-REGIME-GAP | 大盤中期趨勢：最近 65 個交易日裡缺整個月時，補問證交所一次，仍缺就改用備援來源；都不行視為資料不全（既有規則：不發新的做多）。不改門檻、權重、選股公式，config_hash `f233cd85a876` 不變。 | 站主 12/29（DECISION_LOG） | revert 該 PR（無資料表變更） |
| 2026-12-28 | DATA-1228-MARKET-DATE | 大盤中期趨勢抓取失敗只記 5 分鐘；加權指數備用來源核對日期，日期落後視同資料缺失（不發新訊號）。不改門檻、權重、選股公式，config_hash `f233cd85a876` 不變。 | 站主 12/28（DECISION_LOG） | revert 該 PR（無資料表變更） |
| 2026-12-27 | STRAT-1227-INSMARGIN | 凍結檔變更：`scanner._filter_and_rank` 保險業 `quality_check` 記 `not_applicable`；`fundamentals.get_profitability_quality(strategy=True)` 對保險業不回單季毛利率、營益率與季變化，評分與掃描不再使用。其他產業、門檻、權重、config_hash 不變 | 使用者 12/27「好保險股的部分不計分」 | revert 該 commit |
| 2026-12-27 | OWNER-1227-INST-FIX | 正式資料更正：`inst_daily` 兩批舊列改成官方值（差超過 1 張 936 筆、2026-11-11 缺 1,088 筆），並新增隔日核對排程。掃描在 06:00 起用的是核對後的官方數字 | 使用者 12/27「你把兩批都通通補正」 | 停用：revert 該 commit；還原資料：meta `inst_fix_1227`／`inst_recheck` 的 `rows` 逐筆存有原值（`null`＝原本沒有這一列） |
| 2026-12-27 | OWNER-1227-STEPUP | 站主重大操作新增第二道驗證（預設關閉）；新增資料表 `stepup_mfa`、`stepup_recovery`、`stepup_pass`，不動既有表 | 使用者 12/27「全部你詢問的東西同意」（改進清單 C1） | Render 把 `STEPUP_ENABLED` 改成 0 立即回到只要後台密碼；或 revert 該 commit（三張新表可留著） |
| 2026-12-27 | OWNER-1227-FETCH-BACKUP | 正式資料寫入途徑新增一條：站主手動匯入官方 CSV（`inst_daily`、`taifex_last`／`taifex_hist`）。掃描用到的法人數字仍是證交所官方值 | 使用者 12/27「全部你詢問的東西同意」（改進清單 A4、A5、B9） | revert 該 commit；法人原值在 meta `inst_manual` 的 `rows`；期貨由下一次自動抓取覆蓋 |
| 2026-12-27 | OWNER-1227-MEMBER-VIEW | 會員端顯示與公告：研究分數、到價通知、每日報告、全球波動、市場風險用語、可交易狀態。策略、門檻、config_hash 不變 | 使用者 12/27「全部你詢問的東西同意」（改進清單第三節） | revert 該 commit |
| 2026-12-27 | OWNER-1227-OPS | 站主登入 7 天、盤前彙整、移除付費頻道程式、掃描候選暫存留 40 天、移除公開 repo 的研究抓取程式 | 使用者 12/27「全部你詢問的東西同意」（改進清單第三節） | revert 該 commit；`session_cands:` 已清掉的 40 天前暫存不會回來（不影響訊號與績效紀錄） |
| 2026-12-26 | OPS-1226-INSTITUTION-B | 凍結檔變更：`scanner._resolve_pending_signals` 進場日規則、`scanner._cash_risk_fit`／`signal_engine.fit_to_cash` 風險重算與無效停損拒絕、08:20／08:55 結果分類、`_session_state` 讀取失敗旗標。上限數值與選股評分不變 | 使用者 12/26「其他的通通同意」 | revert 該 commit |
| 2026-12-24 | OWNER-1224-C-DECISIONS | 站主核准市場狀態辨識升級與策略淘汰／配置規則（DECISION_LOG 同 ID）。本次只建研究／影子分類，不接進 `signal_engine`／`scanner`／`risk_manager`，`_TRACKED` 與 config_hash `f233cd85a876` 不變；要讓新分類影響正式權重或閘門，須先通過樣本外與換手成本比較，另立 PR、更新凍結快照並再次經站主確認。配置數字（5%／10%／20%）在 Signal 沒有對應程式，實際資金配置另行核准。 | 站主 12/24（DECISION_LOG） | 研究分類可直接 revert；正式決策未受影響 |
| 2026-12-22 | OWNER-1222-SCANNER-FLAGS | 凍結檔變更（只改推播對帳旗標）：scanner.py `_push_signals`（16:30）與 `_push_premarket`（08:20 定案、08:55 備援、18:30／22:00／06:00 補發）呼叫 `shadow.mark_delivered` 改帶本次掃描資料日 `bar_date=self._exp_bar_date`（與同場次 `mark_sent` 同一個值），不再把送達結果標到同一檔更早的舊列；16:30／18:30 當天尚無候選列時不標，由 22:00 `backfill_session_marks` 依同一資料日補標。定案續做（resume）不重新掃描，改用 `_expected_bar_date()` 依同一規則重算資料日；無法判定時 shadow 端沿用舊行為。`mark_sent` 位置**不改**：`sent=1` 在學習報告「實際發出」組（learning.build_report）、候選漏斗（shadow.cohort_report）與研究腳本被當成「正式發出的訊號」（含依通知偏好未逐檔推播者），改成只標交給 `push_signal` 的檔會改變績效母體；推播確認率改以投遞帳本口徑（`delivery.ledger_summary`／`shadow.ledger_reconcile`）為主。選股、評分、門檻、風控、`strategy_version._TRACKED` 不變，config_hash `f233cd85a876` 不變。測試：`tests/test_upgrade_1222_scanner_flags.py`。 | 站主 12/22「全部授權按你的建議進行」（決策項 2） | revert 本 PR（兩處 `mark_delivered` 呼叫回到不帶 `bar_date`，即該檔最新一列 sent=1 的舊行為）；只影響 shadow_signals.delivered 對帳旗標，不需資料回填，已標的列不影響訊號與結算 |
| 2026-12-22 | DATA-1221-VIX-FINAL | VIX 風控輸入（`data_fetcher._fetch_vix`，供 `risk_manager` 熔斷與每日情緒分數）：Yahoo 日線與 CBOE CSV 都排除日期晚於 `expected_us_close_date` 的列（美股盤中那一根），並略過空值；若排除後拿不到應有收盤日的值，照原規則改用 CBOE、再不行就依 `vix_missing_stop_new` 暫停新單。效果：美股盤中時段（台北約 22:30 起）不再把盤中 VIX 當收盤值。不動門檻與常數，config_hash 不變。 | 站主 12/21 指示依升級清單執行；合併前於 PR 明列請站主確認 | 還原 `data_fetcher.py` 兩處過濾（`cl = cl[...]`、`rows = [...]`） |
| 2026-12-20 | DATA-1220-NOCOMPARE | 上櫃日行情「不比價（X）」的漲跌改記「未知」（原本解析成 0、算成平盤），影響漲跌家數等市場寬度統計的分母；另 TPEx 備援帶回報表日期、抓取時間改台北時間。選股、評分、門檻、權重、風控常數不變，config_hash `f233cd85a876` 不變。 | 站主 12/20 指示全面修正 | revert 本 PR |
| 2026-12-17 | RISK-1217-SAFETYNET | 盤中停損停利安全網的現價來源（風控現價 `realtime.fresh_prices`，只發站主警示，不下單）：①「活躍股成交時間落後 10 分鐘不收」關卡不套用在成交稀疏的標的——債券 ETF（代號 00 開頭、B 結尾）與今日成交不到 300 筆（來源有提供筆數時）；12/17 11:06 00764B 因此 10 分鐘拿不到價而誤報。②MIS、富果都沒有今天的價時，改用最近一輪盤中快照（開始抓取 7 分鐘內）已通過快照全部關卡的備援價（鉅亨 → Yahoo 股市 → 富果，來源被降級時不用；活躍股成交時間距今超過 15 分鐘不收；MIS 明確回今天尚無成交的不補），警示訊息註明價格來源與成交時間；仍不用 yfinance 日線。停損、停利價位與判斷規則不變；選股、門檻、權重、`_TRACKED` 不變，config_hash `f233cd85a876` 不變。 | 站主 12/17「這 4 項通通都去修正」（DECISION_LOG RISK-1217-SAFETYNET） | revert 本 PR merge commit |
| 2026-12-08 | OWNER-1208-QTY233 | 凍結檔變更（PR #233 移植）：scanner.py 資金／風險檢查改用 quantity 股數契約（數量或進場價不明即 fail closed）、結算移除 `or 1` 捏造 1 股；signal_engine.fit_to_cash 數量／價格無效回 None；risk_manager.portfolio_risk 回報 qty_unresolved 並計入不完整旗標。缺 risk_twd 依 W08(b) 維持拒絕計算。選股、門檻、權重、`_TRACKED` 不變，config_hash `f233cd85a876` 不變。 | 站主 12/08「这些统统核准。」；上線前先以唯讀開機對帳確認正式未平倉訊號全部可解析 | revert 本 PR merge commit（無資料表結構變更；新寫入的 suggested_lots 在數量不明時為 NULL，回滾後舊程式讀到 NULL 走既有的缺值處理） |
| 2026-12-08 | DATA-1208-LIVE-BACKUP | 盤中快照備援（鉅亨→Yahoo→富果，只給盤中畫面）＋審查關卡；另含兩項**更嚴格**的資料取得修正：①風控現價 fresh_prices 的富果備援改用真正成交欄位（lastTrade／closeTime），並須通過與快照相同的逐列檢查（今天有量、真正成交時段、不超出高低價與漲跌停、回應代號與市場相符），不符就不判斷（寧可漏報）；②收盤定案日 K（day_bars_mis）存檔前確認 MIS 已反映收盤撮合（多數列成交時間 ≥ 13:30），且 13:40 前逐檔只存成交時間 ≥ 13:30 的列，其餘由 13:40 起的補抓補上（那時 MIS 已全部定案，最後成交即收盤）；③（第 8 輪）風控現價的富果備援另須標明市場、昨收等於最近一輪快照留下的官方上一交易日收盤、富果未被快照降級，任一不符即不判斷；富果所有呼叫（含 data_fetcher 指數與現價）先查共用每分鐘額度，滿了就不送。④（第 9 輪）收盤後補抓日 K：活躍股（今日 500 張以上）過半成交時間仍早於 13:30 視為 MIS 回收盤前快取，該輪不存。⑤（第 10 輪）收盤定案日 K（快照與補抓）判斷「13:40 後已全部定案」改用送出請求的時間；MIS 價格取自最近一筆成交時，成交時間也取自同一筆，沒有就當時間不明（不存成收盤）；單檔報價入口的富果今日列須過與風控現價相同的檢查。⑥（第 11 輪）收盤定案日 K（快照與補抓）成交時間不明、或開高低收自相矛盾（收盤高於最高等）的列不存；風控現價富果備援的檢查時間改在問完富果後取。⑦（第 12 輪）收盤定案日 K 成交時間須為有效的 HH:MM:SS、在 09:00～13:35 且不晚於現在；早於 13:30 的列只在 13:40 後、且是冷門股（今日不到 500 張）或鎖漲跌停才收，活躍股一律要 13:30 以後（活躍股不足 5 檔、整批判斷無從啟動時，個別一檔回收盤前快取也擋得下）；「MIS 已反映收盤」只算時間格式正確的列；風控現價富果備援另套活躍股單檔新鮮度（成交時間落後 10 分鐘以上不判斷）。⑧（第 13 輪）收盤後補抓日 K 前，全市場盤後快照須已確認 MIS 處理完收盤撮合；補抓列的成交時間比快照裡同一檔還舊就不收；鎖漲跌停的活躍股不再例外（早於 13:30 一律留缺，由證交所／櫃買官方日行情補）。⑨（第 14 輪）收盤快照合併同日已存的定案日 K 時，只有成交時間 13:30:00 以後的列可覆蓋已存值，早於 13:30 的列只補缺的代號。選股、門檻、權重、風控邏輯不變，scanner／signal_engine／risk_manager 未改，config_hash `f233cd85a876` 不變。 | 站主 12/08（「照原計畫給會員」；DECISION_LOG） | 環境變數 `CNYES_FALLBACK=0`、`YAHOO_FALLBACK=0` 關閉備援；或 revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R5 | 凍結檔變更（Codex 第 5 輪修正）：非憑證類 TLS 錯誤記 unknown 不重送（舊 retryable 列清理時轉 unknown）；投遞層每次傳送前檢查執行權，失效時還原未送出的發送權；終局／結果不明／站主漏收／付費頻道拒收通知逐檔去重，送不出去記待通知由 08:55 備援重送；續做通知分開寫定案與送達結果；時窗後的複查先重讀完成標記。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R16 | 程式變更（Codex 第 16 輪修正）：時段查詢失敗不沿用舊場次；legacy 開機補做重送待通知；legacy 告警文字更正。文件：CLAUDE.md 休市期間部署不用避開掃描時段。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05 審查修正；12/06 指示休市不用避開 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R15 | 程式變更（Codex 第 15 輪＋Claude 代理修正）：補送通知標示場次日期；跨中午時補送用本輪固定場次；legacy 模式補送不依賴定案完成標記；時窗內複查明確 120 秒寬限；告警文字更正。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R14 | 程式變更（Codex 第 14 輪修正）：時窗後讀不到完成標記改由帶原場次、永不定案的專用重讀 job_consensus_done_reread 處理；只剩通知時直接交給專用補送（6 次）；告警文字更正。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R13 | 程式變更（Codex 第 13 輪＋Claude 複審修正）：開機補做檢查今天早上與 target_session 兩個場次、讀不到完成標記交給專用補送；補送與重讀排程不因延後被略過；專用補送自己確認定案完成；保留進行中補送鏈的進度。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R12 | 程式變更（Codex 第 12 輪修正）：新增只重送通知的專用工作 job_notice_retry（認領到期後再送、最多 3 次、用完才告警），時窗內次數用完／時窗後／開機補做都交給它；時窗後讀不到完成標記 60 秒後重讀。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R11 | 程式變更（Codex 第 11 輪＋Claude 複審修正）：只剩通知未送時，複查次數用完或時窗後仍有待通知，等傳送認領到期後只重送通知、最多 2 次；備援信 QUIT 失敗仍算寄出；達上限釋放去重鍵出錯不寄。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R10 | 凍結檔變更（Codex 第 10 輪修正）：通知傳送期限從第一筆認領起算；只剩通知未送時最後一次複查可排在時窗後；備援信寄出才計額度；清理出錯仍釋放執行權。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R9 | 凍結檔變更（Codex 第 9 輪修正）：掃描鎖一定釋放；備援信登入後查執行權、沒寄出就釋放去重；總結報告失敗告警查執行權；待通知不存在才建立；已送出列不算待通知；通知傳送期限 150 秒、認領 240 秒。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R8 | 凍結檔變更（Codex 第 8 輪修正）：備援信與網頁通知、收盤掃描告警查執行權；掃描與備援入口固定進場日；完成標記寫入失敗改記已送出、先認領再查；傳送認領改 5 分鐘；告警全部管道失敗時釋放去重；站主狀態不明在收盤掃描也不列漏收。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R7 | 凍結檔變更（Codex 第 7 輪＋Claude 複審修正）：帳本標記傳送中後再查執行權；Telegram 每次 HTTP 嘗試前查執行權，終局／未推播通知與續做摘要帶執行權檢查；終局通知改短期傳送認領（15 分鐘）＋完成標記；待通知存不了又送不出時定案留待推播；開機補送失敗告警；站主狀態不明不誤報未收到。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R6 | 凍結檔變更（Codex 第 6 輪修正）：投遞帳本加「已認領／傳送中」兩段，認領回應遺失或傳送前中斷可收回；send_alert 帶執行權檢查（每位收件人、純文字降級、備援 email 前）；盤前摘要之間與主掃描通知前檢查租約；待通知每檔一列、每批 20 檔、只刪自己送出的；站主漏收與結果不明記部分完成；08:55 備援完成後、時窗過後、開機補做都補送待通知。選股、門檻、權重不變，config_hash `f233cd85a876` 不變。 | 站主 12/06 核准 F-05／NEW-04／NEW-05 的審查修正 | revert 本 PR merge commit |
| 2026-12-06 | OWNER-1206-F05-R4 | 凍結檔變更（獨立複審修正）：推播結果新增 terminal（未送達且帳本為終局）→ 定案照樣完成（consensus_done push=partial）並私訊站主一次；可續送才停在待推播；08:20 系列告警同一進場日去重、續做對帳批次號固定；08:20 前讀定案狀態重讀 3 次。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-F05-R3 | 凍結檔變更（第 3 輪審查補強）：遷移未完成時查重不引用新欄位；續做照帳本原收件人續送（telegram_bot.push_signal 加 recipients、delivery.planned_recipients）；入帳失敗告警只送站主；續做清除原批次標記；時窗截止含秒。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-F05-R2 | 凍結檔變更（第 2 輪審查補強）：租約逾期不等續約返回即停止副作用；備援候選讀取錯誤與定案計算失敗改為可複查；續做依投遞帳本續送已排入的訊號（delivery.planned_subjects）；複查次數每串計、以時窗為上限；備援告警只送站主。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-F05-R1 | 凍結檔變更（審查補強）：失去執行權後每一步入帳／推播／完成標記前停止；帳本待送收件人算部分推播；定案結果寫不進去 fail-closed；08:20 已有定案狀態時不重跑定案；telegram_bot.push_signal 回傳加 pending。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | AUDIT-1206-SYS02／LEASELONG | 孤兒背景回測開機後標失敗；另一台持有執行權時看門狗改重查、不扣補跑次數；執行權持有超過 90 分鐘通知站主一次。 | 不需核准（12/05 稽核 P2，DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-NEW04／NEW05 | 凍結檔變更：08:20 定案持久狀態（decided／persist_failed／pending_push／done），consensus_done 只在入帳與推播都走完後寫；08:55 備援依狀態續做（不重複入帳、推播走投遞帳本不重送）；備援遇原掃描在跑記待複查，時窗內（至 09:30）每 5 分鐘、最多 6 次複查；開機補掃加入 08:20。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit（`consensus_state:*`、`consensus_recheck:*` meta 可留著，無害） |
| 2026-12-06 | OWNER-1206-F05 | 凍結檔變更：執行權取得失敗重試 3 次後拒絕（fail-closed）、續約失敗超過 TTL 視為失去執行權並中止該場；signals 新增 `target_session` 欄位與部分唯一索引 `uq_signals_ticker_dir_session`。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit；欄位與索引可保留（舊程式不寫該欄，NULL 不受索引限制）；若要移除：`DROP INDEX IF EXISTS uq_signals_ticker_dir_session; ALTER TABLE signals DROP COLUMN target_session;` |
| 2026-12-06 | P2SEC-MERGE-R2 | 合併修正的複審：空白或格式不對的報告存檔列算讀不到；舊版雷達空榜時缺漏與沿用註記不重疊；報告不存在時也標出部分日期讀不到。 | 不需核准（顯示） | revert 本 PR merge commit |
| 2026-12-06 | P2SEC-MERGE-R1 | 合併後審查修正：法人板塊空結果不進共用快取；歷史報告逐日分辨缺檔與讀取失敗；雷達負本益比改沒資料、雷達不進共用快取；缺漏與沿用註記不重疊；全市場清單寫入資料庫失敗留日誌。 | 不需核准（顯示與快取） | revert 本 PR merge commit |
| 2026-12-06 | P2SEC-F02 | 資料庫連線總數上限 PG_MAX_OPEN=30、本服務連線 lock_timeout 5 秒、idle_in_transaction_session_timeout 60 秒；啟動建表維持原等鎖行為。查詢與資料不變，config_hash 不變。 | 不需核准（12/05 稽核 P2；DECISION_LOG） | Render 環境變數 `PG_MAX_OPEN=0`、`PG_LOCK_TIMEOUT_MS=0`、`PG_IDLE_TX_TIMEOUT_MS=0` 即回到原行為；或 revert 該 commit |
| 2026-12-06 | P2SEC-SEC10 | CI 新增 bandit、gitleaks（只產報告、不擋合併，版本固定）。 | 不需核准（12/05 稽核 P2；DECISION_LOG） | revert 該 commit |
| 2026-12-06 | P2SEC-SEC0304 | 非站主 /api GET 白名單；共用快取改為逐條路由明確標記（秒數不變）。 | 不需核准（12/05 稽核 P2；DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-OD120508 | 後台密碼登入改為伺服器端可撤銷的工作階段（meta admin_sess:*、admin_session_epoch）；上線時現有後台 cookie 失效一次。 | 站主 12/06（OD-1205-08；DECISION_LOG） | revert 該 commit（站主再重新登入一次；meta 殘留列無害，可刪 `admin_sess:%` 與 `admin_session_epoch`） |
| 2026-12-06 | UI5-1206-R4 | 估值取數：整批沒有任何有效本益比時算抓取失敗（上市改用 OpenAPI，仍沒有就沿用上次的值、2 分鐘後重試）。掃描輸入只在這種異常情況下不同（避免整個市場被當成虧損計分）；不改門檻與權重，config_hash 不變。 | 不需核准（資料取得修正） | revert 本 PR merge commit |
| 2026-12-06 | UI5-1206-R5 | 基本面雷達與健檢顯示：冷啟動抓不到估值的市場標成缺漏、不標「沿用舊值」；負殖利率在雷達不顯示也不計入雷達分數；舊版雷達標出沿用舊值；健檢在估值某市場抓壞時給 warn。只影響網頁與健檢，掃描輸入不變，config_hash 不變。 | 不需核准（顯示修正） | revert 本 PR merge commit |
| 2026-12-06 | UI5-1206-R6 | 基本面雷達只用本端點自己的 120 秒快取（會比對底層資料是否換新），不再進保護層 300 秒共用快取；健檢一次取得估值與失敗市場，空表時也列出失敗市場；雷達側欄本益比 0／負數顯示「—」、估值分不給分，殖利率異常值標待核對。只影響網頁與健檢，掃描輸入不變，config_hash 不變。 | 不需核准（顯示修正） | revert 本 PR merge commit |
| 2026-12-06 | UI5-1206-R3 | 估值取數：上市網站版整批沒有有效值時改用 OpenAPI，仍沒有就算失敗（沿用上次的值、2 分鐘後重試）。掃描輸入只在這種異常情況下不同；不改門檻與權重，config_hash 不變。 | 不需核准（資料取得修正） | revert 本 PR merge commit |
| 2026-12-06 | FETCH5-1206-01 | 全市場日行情：已存官方定案行情日期較新時沿用（保留原日期）；同日缺列／缺收盤價用已存同日官方列補回，不讓較舊／殘缺行情覆蓋。不改門檻與權重，config_hash 不變。 | 不需核准（12/05 稽核 P2，站主 12/06『通通趕快去處理』）（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | FETCH5-1206-02 | 風控現價：交易日 09:00 後 MIS 非當日價也問富果（只收當日）；週末與休市日一律不打富果。 | 不需核准（12/05 稽核 P2，站主 12/06『通通趕快去處理』）（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | FETCH5-1206-03 | T86 兩來源都失敗時網頁用資料庫同日資料，較早一天也只給網頁並標 stale；掃描維持原行為（獨立複審 M1）。不改門檻與權重，config_hash 不變。 | 不需核准（12/05 稽核 P2，站主 12/06『通通趕快去處理』）（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | FETCH5-1206-05 | MIS 空 msgArray 不算成功，不歸零失敗計數與斷路器。 | 不需核准（12/05 稽核 P2，站主 12/06『通通趕快去處理』）（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | FETCH5-1206-09 | 每日系統日報前檢查明年休市日曆，11 月起未載入則每週最多通知站主一次。 | 不需核准（12/05 稽核 P2，站主 12/06『通通趕快去處理』）（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | FETCH5-1206-11 | 颱風休市歷史未載入時不覆寫歷史清單（F-03 後續）。不改門檻與權重，config_hash 不變。 | 不需核准（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-F03 | 凍結檔變更（risk_manager.py；scanner.py 只改結案處：產生一次結案時間，同時交給 update_signal_result 與 record_signal_loss）：每日虧損熔斷改取 max(meta 紀錄, signals 表台北午夜起已結案虧損)，兩者都讀不到即停發新訊號並通知站主一次；熔斷延續到下一個交易日盤前場次（週末、休市日順延）。門檻數值、權重、config_hash 不變；無資料表結構變更（meta 值多一個 history 欄位）。 | 站主 2026-12-06 10:45『第三項全部同意』（Claude 盤點報告第三類）（DECISION_LOG） | revert 該 commit（meta 多出的 history 欄位舊版會忽略） |
| 2026-12-06 | OWNER-1206-W08B | 凍結檔變更：大盤漲跌幅或 VIX 缺失時不產生新多單（`macro_data`）；既有部位缺 `risk_twd` 時資金／風險檢查拒算、本次不發新訊號並通知站主。門檻、權重、config_hash 不變。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-W09A | 凍結檔變更：結算略過明確標為未定案的最後一根 K 棒。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-SCAN4 | 凍結檔變更：時段完成標記改用掃描開始時的台北日期。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-06 | OWNER-1206-CLOSURE3 | 早盤先查人事行政總處停班停課公告判斷颱風停市；11:00 起以 MIS 成交覆蓋。 | 使用者 12/06（DECISION_LOG） | revert 該 commit |
| 2026-12-05 | DATA-1205-SECTOR | 產業分類上市／上櫃分開抓，失敗市場沿用上一份官方分類（記憶體→硬碟→資料庫），日行情快取新增 `sector_fallback`。不改門檻與權重，config_hash 不變。 | 使用者 12/05（DECISION_LOG） | revert 該 commit |
| 2026-12-05 | DATA-1205-FMSCHEMA | FinMind 格式不符（非 JSON、缺 data 清單）對所有呼叫都當失敗、不寫快取；合法空清單照舊。 | 使用者 12/05（DECISION_LOG） | revert 該 commit |
| 2026-12-05 | DATA-1205-MARGIN | 大盤融資：證交所解析不到時也試 FinMind 備援；都沒有維持缺值。 | 使用者 12/05（DECISION_LOG） | revert 該 commit |
| 2026-12-03 | SEC-1203-INTERNALS | 隱私稽核（使用者：系統有什麼問題只有站主看得到）：未登入者的站外心跳只回 ok 與 HTTP 狀態碼（細節給站主或帶 HEARTBEAT_TOKEN 的監測）；公開研究快照清單不列失敗列與錯誤字串；會員拿不到即時報價來源健康／斷路器計數、FinMind 剩餘額度、掃描比對樣本、原始錯誤字串（改成一句通用說明）、站主實際成交價；說明文字不再指向會員打不開的站主頁；自選股與到價提醒的刪除改用 body，代號不進存取紀錄。 | 使用者 12/03 指示 | revert 該 commit |
| 2026-12-03 | STRAT-1203-FINGROWTH | 金融保險業：月營收門檻不適用（掃描＋回測）、成長面改用官方季報累計淨利年增（缺值不計入）、季度快照新增 cum_net_income；相關顯示改為不適用／不警示、ROA 門檻、小基期防呆。其他產業與 config_hash 不變。 | 使用者 12/03（DECISION_LOG） | revert 該 commit（新欄位保留無害） |
| 2026-12-03 | STRAT-1203-SENTIMENT | 情緒分數四項都有才算，缺值顯示「—」；降載改用保守下限；放空情緒條件缺值不放行。不改公式、門檻與權重，config_hash 不變。 | 使用者 12/03（DECISION_LOG） | revert 該 commit |
| 2026-12-03 | STRAT-1203-REGIMEGAP | 大盤中期趨勢資料不全時不發新的做多（影子記 gate_regime_missing_long），站主收到提醒。不改門檻與權重，config_hash 不變。 | 使用者 12/03（DECISION_LOG） | `config.LONG_BLOCK_WHEN_REGIME_MISSING = False` |
| 2026-12-03 | STRAT-1203-FALLBACK | 08:55 備援定案只用真的有跑完的掃描，不再把 06:00 名單重複當成一次 08:20 掃描。不改門檻與權重，config_hash 不變。 | 使用者 12/03（DECISION_LOG） | revert 該 commit |
| 2026-12-03 | STRAT-1203-UNFILLED | 正式結算：進場當日鎖漲／跌停、開盤已越過目標 1 或已穿過停損 → 記「未成交」（unresolved／unfilled），不計績效；與回測同規則。不改選股、門檻與權重，config_hash 不變。 | 使用者 12/03（DECISION_LOG） | revert 該 commit；已標未成交的訊號可用 `UPDATE signals SET status='active', result='pending' WHERE result='unfilled'` 還原，下次結算重算 |
| 2026-12-03 | DATA-1203-TPEDATE | 日期一律以臺北時間計算（使用者 12/03 指示「日期不要用 UTC」）：重啟時還原「最近訊號日」、持倉持有天數的起算日、驗證頁訊號日期、績效曲線日期、掃描紀錄日期、市場通知「資料是否過期」、盤中提醒與熔斷通知的「今天」、回測區間、前端個股訊號日與回測完成日，原本用 UTC 會在臺北 00:00–08:00 差一天。不改選股與結算規則，config_hash 不變。 | 使用者 12/03 指示 | revert 該 commit |
| 2026-12-03 | DATA-1203-FINMARGIN | 金融業財報欄位讀錯的資料修正：證交所金控損益表欄名錯位一格（原把「所得稅」當「稅前損益」，2881 稅前淨利率顯示 9.4%，正確 61.9%），改用帳務恆等式辨識排法、對不上就留空；保險業 IFRS 17 後毛利率／營益率不適用（原 2851 顯示營益率 440% 並列為多方理由）。此兩欄也是基本面評分的輸入，會改變金融股的獲利分數；不改門檻與權重，config_hash 不變。 | 資料正確性修正（使用者 12/03「資料要 100% 正確」）；回報時告知使用者 | revert 該 commit |
| 2026-12-03 | DATA-1203-SCANFRESH | 掃描輸入資料時效：融資融券 30 分鐘、估值 1 小時、季報 3 小時（原 12 小時）；上市融資融券與估值先用證交所網站當天資料；部分失敗沿用上次值或短暫重試；月營收期別不倒退；除權息空清單不覆蓋；月營收歷史寫入更正。不改門檻與權重，config_hash 不變。 | 使用者 12/03（DECISION_LOG） | revert 該 PR（無資料表變更） |
| 2026-12-02 | STRAT-1202-OTCFUND | 選股掃描與基本面評分納入上櫃獲利品質；選股用融資融券上櫃端點重試 3 次。只改資料涵蓋範圍，不改門檻與權重，config_hash 不變；訊號記 `data_scope`。 | 使用者 12/02（DECISION_LOG） | `config.OTC_FUNDAMENTALS_IN_SCAN = False` |
