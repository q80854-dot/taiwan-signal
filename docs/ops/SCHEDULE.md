# 排程一覽

由 `python scripts/schedule_table.py` 從程式產生，不要手改。時間都是台北時間；國定假日由各工作自己判斷跳過。

共 94 個。交易日同一秒最多同時啟動 4 個。

## 固定時刻

| 工作 | 時間 | 內容 |
|---|---|---|
| `addon_scan_0600` | 週一至五 06:00 | 一天 5 次正式掃描：18:30／22:00／06:00 補發掃描 |
| `addon_scan_1830` | 週一至五 18:30 | 一天 5 次正式掃描：18:30／22:00／06:00 補發掃描 |
| `addon_scan_2200` | 週一至五 22:00 | 一天 5 次正式掃描：18:30／22:00／06:00 補發掃描 |
| `addon_watchdog_0600` | 週一至五 06:50 | 各補發時段的看門狗：預定時間 50 分鐘後檢查完成標記，沒完成且沒有掃描在跑就補跑一次（每時段每天一次） |
| `addon_watchdog_1830` | 週一至五 19:20 | 各補發時段的看門狗：預定時間 50 分鐘後檢查完成標記，沒完成且沒有掃描在跑就補跑一次（每時段每天一次） |
| `addon_watchdog_2200` | 週一至五 22:50 | 各補發時段的看門狗：預定時間 50 分鐘後檢查完成標記，沒完成且沒有掃描在跑就補跑一次（每時段每天一次） |
| `calendar_sources` | 每天 * 時，分 2-59/5，第 50 秒 | 財經日曆：每 5 分鐘看一次哪個來源該抓（各來源自己的時刻表在 calendar_sources.py）… |
| `collect_inst` | 週一至五 17,19 時，分 40 | 收盤後把當天三大法人買賣超存進資料庫（T86 約 16:00 後陸續公布，晚上再補一次） |
| `consensus_fallback` | 週一至五 08:55 | 08:55 檢查 08:20 綜合定案是否完成 |
| `daily_health_report` | 每天 08:40 | 使用者要求「每日偵測然後回報 TG」：每天 08:40 做一次系統日報（正常也回報 |
| `daily_scan` | 週一至五 16:30 | `job_daily_scan` |
| `etf_nav` | 每天 07:14，第 20 秒 | ETF 官方淨值、費用、配息（投信投顧公會開放資料） |
| `etf_official` | 每天 20:14，第 20 秒 | ETF 官方淨值、費用、配息（投信投顧公會開放資料） |
| `fallback_recon` | 週一至六 07:27 | 備援事後對帳：FinMind 備援用過的數字，拿已存下的官方原始檔比對 |
| `final_bars` | 週一至五 13-16 時，分 */10 | 收盤後補抓當日定案 OHLCV |
| `finmind_warm` | 週一至五 8,14,15,16,17,18,20,22 時，分 50 | 預先抓 FinMind 大盤／期貨資料並補記期貨籌碼歷史，使用者開網站時直接命中快取 |
| `freshness_poll` | 週一至五 14-23 時，分 */5 | `job_freshness_poll` |
| `freshness_poll_offhours` | 週一至六 0-13 時，分 */20，第 30 秒 | `job_freshness_poll` |
| `health_watch` | 每天 * 時，分 17 | 定時健檢＋異常主動告警 |
| `hot_quotes` | 週一至五 9-13 時，分 *，第 15,45 秒 | 站主核准：重點清單每 30 秒更新盤中即時報價（只供畫面顯示 |
| `index_backfill` | 週一至五 13-15 時，分 */10，第 20 秒 | 收盤後（13:40～15:50 每 10 分鐘）抓證交所官方每 5 秒指數，把今日分時整條換成官方資料… |
| `index_tick` | 週一至五 9-13 時，分 *，第 7,37 秒 | 盤中每 30 秒嘗試取一次加權／櫃買指數（2026-12-08 站主選定每分鐘… |
| `inst_recheck` | 週一至五 5,7 時，分 44 | 站主核准：證交所晚上會修訂前一天的投信與合計，早上掃描前再核對一次 |
| `intraday_check` | 週一至五 9-13 時，分 * | `job_intraday_check` |
| `intraday_snapshot` | 週一至五 9-13 時，分 */5 | 盤中每 5 分鐘：用證交所 MIS（官方即時）抓全市場報價，整份存進資料庫… |
| `learning_backup` | 每月 1 日 18:20 | 策略學習資料保全：每月把 shadow_signals 匯出備份（異地，Render DB 之外多一份） |
| `macro_tw` | 每天 17:41，第 20 秒 | 官方總經資料（利率、殖利率、通膨、失業率、匯率、景氣燈號） |
| `macro_us` | 每天 07:36，第 20 秒 | 官方總經資料（利率、殖利率、通膨、失業率、匯率、景氣燈號） |
| `market_extras` | 週一至五 8,17,21 時，分 45 | 證交所補充資料：交易限制旗標（暫停/變更交易、停資停券…）與融券／借券賣出餘額歷史 |
| `member_events` | 週一至五 07:38 | 交易日開盤前：把會員自選股「下一個交易日除權息、今天起的法說會」彙整成一則站內通知 |
| `member_events_retry` | 週一至五 08:12 | 交易日開盤前：把會員自選股「下一個交易日除權息、今天起的法說會」彙整成一則站內通知 |
| `morning_brief` | 週一至五 08:45 | `job_morning_brief` |
| `news_watch` | 每天 * 時，分 8,23,38,53 | 每 15 分鐘巡一次重大訊息（上市＋上櫃官方，見 material_news.py）：全部存檔 |
| `official_bars_backfill` | 每天 2,3 時，分 1-6,13-15,25-35,43-46,48-51,55-58，第 50 秒 | 會員看的官方日線：每晚小量補過去的交易日，每次最多一個請求（official_bars.py） |
| `positions_warm` | 週一至五 9-13 時，分 */4 | 速度：盤中每 4 分鐘先算一次部位頁、再讀一次會員自選股的日 K（讓這些日 K 快取保持在 5 分鐘有效期內） |
| `postmarket_report` | 週一至五 21:35 | `job_postmarket_report` |
| `pre_scan_restart` | 週一至五 16:15 | `job_pre_scan_restart` |
| `premarket_cache_refresh` | 週一至五 08:00 | `job_premarket_cache_refresh` |
| `premarket_report` | 週一至五 08:35 | `job_premarket_report` |
| `premarket_scan` | 週一至五 08:20 | 盤前全市場掃描（平日 08:20）：與盤後 16:30 掃描互補 |
| `privacy_purge` | 每天 03:23 | `job_privacy_purge` |
| `prune_finmind_persist` | 週日 03:23 | 每週清理 meta 表裡 finmind_data 持久快取（fm:<雜湊>）中 40 天以上沒更新的鍵 |
| `prune_ohlcv_hourly` | 週日 03:47 | 小時 K 只保留 180 天（程式最多讀最近 220 根≈40 個交易日，180 天為 4 倍以上餘裕） |
| `refresh_universe` | 週一至五 16:00 | `job_refresh_universe` |
| `refresh_universe_stale` | 週一至五 15-21 時，分 35 | 官方日行情的日期若落後（例如 16:00 抓到時證交所還沒更新），收盤後每小時補抓 |
| `regime_research` | 週一至五 19:10 | 排程（交易日 19:10）：計算並存進 meta |
| `research_snapshot` | 週一至五 18:40 | 研究用官方資料每日快照（停牌、處置、注意股、全額交割、產業別、股權分散） |
| `revenue_watch` | 每月 1-15 日 8-23 時，分 */10，第 40 秒 | 公告期（每月 1～15 日）每 10 分鐘重抓全市場月營收 |
| `scan_watchdog` | 週一至五 17:00 | `job_scan_watchdog` |
| `security_check` | 每天 05:26 | 每日資安自我檢查（只讀） |
| `security_weekly` | 週日 10,13,16,19 時，分 33 | 週日整理一頁資安週報，存進面板並用 Telegram 給站主本人 |
| `shadow_resolve_daily` | 週一至五 17:25 | `<lambda>` |
| `twse_alt_probe` | 週一至五 08:05 | 證交所備用主機 wwwc.twse.com.tw 自我測試（主站正常時不會用到它，定期確認它連得上） |
| `typhoon_watch` | 週一至五 5-21 時，分 3,18,33,48 | `job_typhoon_watch` |
| `vuln_watch` | 每天 05:29 | 每天把正式環境裝的套件拿去比對公開弱點資料 |
| `watch_ohlcv_warm` | 每天 7-21 時，分 5,25,45 | 速度：收盤後與週末，日 K 快取 1 小時過期，之後第一位打開自選股卡片的會員要等 Yahoo |
| `weekly_review` | 週六、日 10:18 | 每週學習摘要（站主）：週六整理，週日補沒算完的 |

## 固定間隔

| 工作 | 時間 | 內容 |
|---|---|---|
| `econ_warm` | 每 30 分鐘 | 預熱首頁美國財經日曆（FMP＋FRED），讓訪客開首頁直接命中快取 |
| `llm_usage_flush` | 每 5 分鐘 | `job_llm_usage_flush` |
| `market_overview_warm` | 每 4 分鐘 | （載入加速）：背景預熱大盤總覽快取 |
| `mem_summary` | 每 30 分鐘 | 排程每 30 分鐘呼叫：記一行記憶體概況＋前五大快取，供事後比對記憶體曲線 |
| `op_confirm_sweep` | 每 5 分鐘 | 重大操作本人確認：補寄失敗的信、接著做沒做完的證據包、清掉到期的來源資料 |
| `perf_daily_flush` | 每 10 分鐘 | 排程呼叫：把這個程序的每日分布寫進 meta |
| `scheduler_tick` | 每 1 分鐘 | `_scheduler_tick` |
| `security_learn` | 每 10 分鐘 | 每 10 分鐘把資安觀察的計數寫進資料庫 |
| `warm_instrument` | 每 20 分鐘 | 預熱個股研究頁會用到的資料（估值、月營收、重大訊息、掃描池），避免部署或重啟後第一位使用者等一兩分鐘 |
| `warm_research_maps` | 每 10 分鐘 | 記憶體／效能計畫 Step 2（站主核准）：個股研究頁要等的兩張全市場表提前換新 |
| `world_warm` | 每 10 分鐘 | 預熱首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券），讓訪客開首頁直接命中快取 |

## 開機後執行一次

| 工作 | 時間 | 內容 |
|---|---|---|
| `addon_boot_catchup` | 開機後一次 | 部署或重啟打斷補發掃描的補救 |
| `boot_restart_notice` | 開機後一次 | 每次啟動約 30 秒後檢查 |
| `calendar_boot` | 開機後一次 | 財經日曆：每 5 分鐘看一次哪個來源該抓（各來源自己的時刻表在 calendar_sources.py）… |
| `econ_warm_boot` | 開機後一次 | 預熱首頁美國財經日曆（FMP＋FRED），讓訪客開首頁直接命中快取 |
| `etf_boot` | 開機後一次 | ETF 官方淨值、費用、配息（投信投顧公會開放資料） |
| `final_boot_catchup` | 開機後一次 | NEW-05：開機補掃加入 08:20 |
| `finmind_warm_boot` | 開機後一次 | 預先抓 FinMind 大盤／期貨資料並補記期貨籌碼歷史，使用者開網站時直接命中快取 |
| `freshness_boot_log` | 開機後一次 | `<lambda>` |
| `inst_fix_once` | 開機後一次 | 站主核准的兩批法人舊資料補正，只做一次（meta inst_fix_1227 有完成時間就不再跑） |
| `learning_backup_boot` | 開機後一次 | 資料源備援總檢查 A10：開機時若本月 1 日 18:20 已過、但本月備份尚未成功（例如排程時剛好停機） |
| `macro_boot` | 開機後一次 | 官方總經資料（利率、殖利率、通膨、失業率、匯率、景氣燈號） |
| `market_extras_boot` | 開機後一次 | 證交所補充資料：交易限制旗標（暫停/變更交易、停資停券…）與融券／借券賣出餘額歷史 |
| `market_overview_warm_boot` | 開機後一次 | （載入加速）：背景預熱大盤總覽快取 |
| `news_watch_boot` | 開機後一次 | 每 15 分鐘巡一次重大訊息（上市＋上櫃官方，見 material_news.py）：全部存檔 |
| `orphan_backtests` | 開機後一次 | 回傳被標成失敗的進度鍵 |
| `qty_audit_boot` | 開機後一次 | 開機後跑一次 |
| `report_boot_catchup` | 開機後一次 | 部署／重啟後的補發：若今天某份報告的排程時間已過、但 DB 裡還沒有今天這份 |
| `rescale_open_once` | 開機後一次 | 使用者要求：把舊規則（單檔 30%）開出的追蹤部位，依新規則（單檔 ≤ 資金÷持倉上限、 |
| `research_snapshot_boot` | 開機後一次 | 重啟後補做：平日 18:40 之後、今天尚未快照才執行（不在盤中或掃描時段補） |
| `scan_boot_catchup` | 開機後一次 | 啟動時補跑被砍掉的盤後掃描 |
| `security_boot` | 開機後一次 | 上線後 10 分鐘檢查一次：這一版有沒有把防護弄壞 |
| `shadow_resolve_boot` | 開機後一次 | `<lambda>` |
| `typhoon_watch_boot` | 開機後一次 | `job_typhoon_watch` |
| `unpushed_boot_check` | 開機後一次 | 開機對帳 |
| `warm_instrument_boot` | 開機後一次 | 預熱個股研究頁會用到的資料（估值、月營收、重大訊息、掃描池），避免部署或重啟後第一位使用者等一兩分鐘 |
| `world_warm_boot` | 開機後一次 | 預熱首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券），讓訪客開首頁直接命中快取 |
