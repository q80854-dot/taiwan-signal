# Taiwan Signal｜資料字典（DATA_DICTIONARY）

> 治理 TS-DATA-001 / Phase 2。定義系統內「單位與欄位語意」的單一事實來源，消除
> shares/lots/現金/價格/% 的混淆。不變量由 `tests/test_unit_contracts.py` 硬性鎖住——
> 破壞任一關係 CI 即紅。相關：`SYSTEM_BASELINE.md`、`docs/UNIT_AUDIT_2026-11-06.md`。

最後更新：2026-12-23

---

## 1. 單位總表

| 概念 | 單位 | 定義 | 備註 |
|---|---|---|---|
| `shares` / `suggested_shares` | **股** | 零股整數股數 | **唯一權威的「數量」欄位**，一律以此為準 |
| `lots` | **張**（= 1000 股） | `shares / SHARES_PER_LOT` | 純顯示換算；`SHARES_PER_LOT=1000` |
| `price` / `entry_price` / `stop_loss` / `tp*` | **TWD/股** | 每股價格 | — |
| `risk_twd` | **TWD** | `shares × |entry − stop_loss|` | 單筆最大風險金額 |
| `position_value` | **TWD** | `shares × entry_price` | 部位市值（進場成本）|
| `risk_pct` | **%** | `risk_twd / 帳戶資金 × 100` | 受 `MAX_RISK_PER_TRADE`(2%) 上限約束 |
| `margin_pct` | **%** | `position_value / 帳戶資金 × 100` | 資金使用率 |
| `roundtrip_cost` | **TWD** | 來回手續費＋賣出證交稅（＋放空借券）| `calc_trade_cost` |
| `net_buy_twd`（外資） | **TWD** | 全市場外資單日淨買賣超金額 | 熔斷門檻以「億」為級距（1 億 = 1e8）|
| `foreign_net` / `trust_net`（個股） | **股** | 個股三大法人單日買賣超股數 | 顯示時 ÷1000 轉「張」|

## 2. ⚠️ 歷史命名陷阱（務必知道）

**DB `signals.suggested_lots` 欄位名叫「張」，但歷史遺留實際存「股數」。**

- 記憶體訊號 dict：`suggested_lots`＝**張**、另有 `suggested_shares`＝股。
- DB 列（原始）：`suggested_lots`＝**股**。
- **治本（TS-DATA-001，PR #124）**：`state_store` 的三個 DB 讀取邊界
  （`get_recent_signals`/`get_closed_trades`/`get_pending_signals`）一律經
  `with_share_units()` 補上明確的 `suggested_shares`（股）。
- **規則：任何讀取端要「數量」一律讀 `suggested_shares`（股），需要張就 ÷1000。
  不要再去解讀 `suggested_lots` 這個歷史欄位名。**

## 3. 部位計算不變量（`calc_position_size`，契約測試鎖定）

對任一非零部位，下列關係恆成立（見 `tests/test_unit_contracts.py`）：

1. `lots == round(shares / 1000, 3)`
2. `risk_twd == round(shares × |entry − stop_loss|, 0)`
3. `position_value == round(shares × entry_price, 0)`
4. `risk_pct == round(risk_twd / 帳戶資金 × 100, 2)`
5. `margin_pct == round(position_value / 帳戶資金 × 100, 1)`
6. **風控保證**：`risk_twd ≤ 帳戶資金 × MAX_RISK_PER_TRADE`（＋不足一股緩衝）——
   高價股也不例外（這正是 2026-08 改用零股為單位的原因）。
7. **部位上限**：`position_value ≤ 帳戶資金 ÷ MAX_SIMULTANEOUS_POSITIONS`（＋不足一股緩衝）。
8. **流動性上限**：有提供當日量時，`shares ≤ 當日成交股數 × 10%`。
9. **Fail-safe**：停損距離 ≤ 0 或價格 ≤ 0 → 不進場，所有金額欄位為 0。

## 4. 金額級距慣例

- 程式內金額一律 **TWD**；設定檔中大額門檻用科學記號標「億」：`1 億 = 1e8`，
  例：外資賣超暫停門檻 `foreign_sell_stop = -1800e8`（−1,800 億）。
- 顯示給使用者時以「億」為單位（`abs(nb)/1e8`）。

## 5. 讀取狀態旗標與標頭（API 回應，2026-12-20 載入效能；12/22 補 X-Data-Stale）

外部來源慢時，網頁請求不陪著等（`req_budget`，約 4～8 秒上限）。回應用下列旗標照實說明資料狀態，前端不得把它們當成「今天的新資料」或補值。
旗標跟著回應走：看得到該端點的人就看得到（`/api/*` 需登入；`/api/public/*` 免登入）。

| 欄位／標頭 | 型別 | 意義 | 出現在哪 | 前端處理 |
|---|---|---|---|---|
| `stale` | bool | 這次回的是上次成功的結果（外部來源還在背景更新） | `_bounded_payload` 的端點：`/api/health`、`/api/regime`、`/api/learning`、`/api/intraday/kline`、`/api/fundamentals/<code>`、`/api/finmind/stock/<code>`、`/api/finmind/market`、`/api/instruments/<ticker>`；各自沿用上一份的：`/api/world`、`/api/index/history`、`/api/market/turnover`、`/api/market_extras`、`/api/calendar`、`/api/fundamentals_radar`、`/api/material_news`、`/api/public/summary` | 照常顯示，日期以資料本身的日期欄位為準 |
| `stale_fetched_at` / `fetched_at` | epoch 秒 | 沿用的那份資料是什麼時候抓到／算好的 | 同上（`_bounded_payload` 系列回 `stale_fetched_at`） | 需要時顯示「幾點載入的資料」 |
| `stale_sec` | int 秒 | `/api/state` 的市場總覽過期但在 2 倍 TTL 內，回上一次資料，值為資料年齡 | `/api/state`（`_overview_for_state`） | 同 `stale` |
| `X-Data-Stale: 1`（HTTP 標頭） | 字串 | 同 `stale`：本次 2xx 回應沿用舊資料。由 `_mark_stale()` 設旗標、`_stale_header`（after_request）加標頭；同時不寫入共用回應快取 | 上列所有呼叫 `_mark_stale()` 的端點 | 前端不必依賴；`mem_watch` 延遲統計據此分出 `2xx_stale`，站外工具不解析 JSON 也能判斷 |
| `pending` | bool | 背景仍在抓，這次沒有可用資料 | 503 `load_pending` 回應 | 顯示讀取中並自動再試，不顯示空名單或 0 |
| `code: "load_pending"`（HTTP 503） | str | 同上，且手上沒有任何舊資料可回；一併帶 `load_failed: true`、`pending: true` 與固定錯誤文字（`_pending_response`）。`protect` 把它列為可回傳代碼，5xx 換固定訊息時仍保留 | 上列 `_bounded_payload` 端點，另有 `/api/world`、`/api/market_extras`（交易限制名單）、`/api/fundamentals_radar`、`/api/material_news` | 同上（前端 `/api` GET 預設 20 秒逾時，回測、學習、站主、報告類 120 秒，見 `30-core.js`） |
| `index_pending` | bool | 首頁摘要的加權日線還在抓 | `/api/public/summary` | 該區塊顯示讀取中 |

## 6. 盤中即時資料權限欄位（2026-12-22，`intraday_access.py`，DECISION_LOG OWNER-1222-MIS-OWNER-ONLY）

取得證交所授權前，盤中即時資料（MIS 快照與其衍生值）只給**站主**的網頁請求；會員與訪客拿到下列欄位。
排程、掃描不是網頁請求，不受影響。判斷失敗一律當成看不到。內容依身分不同的快取鍵加 `role_tag()`（站主 `o`／其他 `m`）。

| 欄位 | 型別 | 意義 | 出現在哪 | 誰看得到 |
|---|---|---|---|---|
| `restricted` | bool（`true`） | 這次回應不含任何盤中即時數值。`restricted_payload()` 固定帶 `ok: false`、`error`（「盤中即時行情目前僅站主可見；請至證交所『基本市況報導』網站查看。」）、`link`（`https://mis.twse.com.tw/stock/index.jsp`），再加各端點的附帶欄位 | `/api/quotes/live`（附 `quotes: {}`、`market_open`）、`/api/quote/<code>`（附 `code`）、`/api/intraday/overview`、`/api/intraday/series`（附 `market_open`）、`/api/intraday/kline`（附 `market_open`、`date`、`is_today`、`trading_day`，另附全站市場公告 `notices`） | 會員；訪客在登入牆啟用時本來就拿不到 `/api/*` |
| `live_restricted` | bool（`true`） | 首頁加權指數不含盤中快照與分時（`series` 為空、`name` 固定 `TAIEX`），只用官方收盤；同時附 `link` | `/api/public/pulse` | 會員與訪客（站主回應沒有這個欄位） |
| `price_type` | `"snapshot"` \| `"official_close"` | 價格來源類型：`snapshot`＝盤中快照或備援快照；`official_close`＝證交所 MI_5MINS_HIST 官方收盤（`source: "twse_MI_5MINS_HIST"`，`date` 為收盤資料日）。收盤後，或看的人不是站主時，才去取官方收盤 | `/api/public/pulse` | 所有人 |
| `ok`（pulse 規則） | bool | `ok = 有快照值 or (price_type == "official_close" and price 不是 null)`。#388 修正：會員版快照值為空、只有官方收盤時原本回 `false`，首頁會略過整個指數 | `/api/public/pulse` | 所有人 |
| `stale`（pulse） | bool | 只對 `price_type="snapshot"`：值不是今天、或標 stale、或成交時間落後（`index_fresh` 不成立）。`official_close` 一律 `false` | `/api/public/pulse` | 所有人 |
| `feed`／`as_of` | str／時間 | 快照的來源與時間；`official_close` 時為 null | `/api/public/pulse` | 所有人 |
| `quote_restricted` | object `{note, link}` | 個股研究頁首不查 MIS（`quote` 為 null），維持官方日行情與它的資料日期 | `/api/instruments/<ticker>` | 會員 |
| `live_hidden` | bool（`true`） | 這一列是 MIS 備援抓的盤中值（`intraday_base`／`phase_unknown`／`live`），會員版的價格與漲跌欄（`close`、`change`、`change_pct`、`open`、`high`、`low`、`volume_lots`，全市場清單另含 `trade_value`）改為 null，不上排行、畫面顯示「—」 | `stock_universe.build_live_universe()` 的列（排行、法人排行、同業比較等），`/api/instruments/<ticker>` 的 `info` | 會員（站主看到即時覆蓋值） |

## 7. 研究與維運欄位（2026-12-22）

| 欄位 | 意義 | 出現在哪 | 誰看得到 |
|---|---|---|---|
| `oos.verdict` | 樣本外判定。原始判定為 `supported` 者，須在同一 family 內 Holm 校正後仍拒絕 H0 才維持；否則改為 `not_significant_after_holm` | `/api/learning/experiments`（`experiments.report()`） | 站主（`owner_required`＋`admin_required`） |
| `oos.verdict_raw` | 校正前的原始判定；每個有判定的樣本外視窗都有，讀取端一律讀這一欄比對 | 同上 | 站主 |
| `oos.verdict_raw_note` | 被改判時保留的原說明（`verdict_note` 改寫為未通過校正的說明） | 同上 | 站主 |
| `holm_ref` | 各實驗的 Holm 結果（family、m、p_approx、alpha_adj、reject 等） | 同上，每個實驗 | 站主 |
| `holm_reference` | 整份報告的校正說明（`alpha`＝0.05、method、各 family 實驗數、note） | 同上 | 站主 |
| `ledger_summary` | 投遞帳本口徑的訊號推播摘要：`accepted`／`unknown`／`rejected`／`pending`／`other`、`denominator`（接受＋結果不明＋被拒）、`accept_rate`（%，分母 0 為 null）、`basis`、`note`。平台接受不等於收件人已讀 | `/api/admin/deliveries`；讀不到時 `ledger_summary: null`＋`ledger_summary_unavailable` | 站主 |
| `slo`（SLO 卡） | 每項 `key`、`name`、`target`、`target_text`、`value`、`value_text`、`period`、`n`、`n_text`、`status`、`reason`；`status` 為 `met`（達成）／`missed`（未達成）／`insufficient`（資料不足，不判為達成）／`unavailable`（讀不到，值顯示「—」） | `/api/admin/ops` 第 9 張卡；定義見 `docs/ops/SLO.md` | 站主 |
| `shadow_signals.delivered` | 12/22 起 `mark_delivered(..., bar_date)` 只標同一資料日的候選列（不標到更早的舊列）；`sent` 標記不動 | 資料表 | 站主（研究） |

## 8. 資料引擎紀錄表（2026-12-26，`engine/store.py`；只記錄，預設關閉）

| 表／欄位 | 意義 |
|---|---|
| `engine_raw` | 官方原始檔（gzip），主鍵為內容 SHA-256；不覆寫、不自動刪除，達上限（`ENGINE_RAW_MAX_MB`，預設 400）就停止新增 |
| `engine_capture` | 每次擷取一列，只新增；`raw_sha`＝當次收到的位元組，`body_sha`＝保存的那一份（內容相同時指向先前那份；因上限沒存為 NULL）。以 `captured_at` 篩選即可重建某時間點看得到的版本 |
| `engine_day.status` | `complete` 該有的都有／`gaps` 有說不出原因的缺漏（`detail.missing` 新出現、`detail.persistent` 前次也缺）／`partial` 筆數與官方宣告不符／`provisional` 尚未通過隔天複查／`collecting` 申報期限未到／`unverified` 沒有對照清單或規則／`not_published`／`error` |
| `engine_change` | 同一資料日兩次擷取之間，逐檔逐欄的舊值與新值 |
| `engine_bar_diff` | 官方行情和資料庫那一根日 K 不同的股票（12/27；留 60 天）。主鍵 `data_date, ticker, source`；`kind`＝`price` 收盤不同／`volume` 只有成交量不同（每天最多留差最多的 200 檔）／`scaled` 四個價格同比例，可能是還原價；`official_close`／`stored_close` 元；`official_volume`／`stored_volume` 張；`source_time` 那一根的取得時間；`first_seen`／`last_seen` |
| `engine_day.detail.rules` | 第二層內容檢查（`engine/rules.py`）：`status`、`notes`、`missing`、`explained`。和 `engine_day.status` 分開，不互相影響 |

12/27 相關 meta（站主專用，只記錄）：`bar_diff_days` 每日各來源的根數（`same`／`price`／`volume`／`scaled`／`ex` 資料日之後已除權息／`no_official`）、`close_max_pct`、`volume_median_pct`（%），60 天；
`engine_checks` 內容檢查的最近結果與 30 天狀態；`engine_statement_codes` 六張綜合損益表各有哪些代號；`engine_index_last` 類股指數成員；`engine_rounds` 盤中每輪「7 分鐘內拿到過今日報價」的股票比例，30 天。
站主 API `/api/admin/engine` 對應欄位：`bar_diff`、`checks`、`datasets[].last.rules`、`datasets[].last.quality`（`available`／`pending`／`degraded`／`missing`，只供顯示）。

`inst_daily.dealer_net`（12/27）：自營商（含外資自營商）買賣超，張；股數相減後換算，全站算法在 `inst_dealer.py`。NULL＝加欄位以前存的日子，顯示時用合計−外資−投信的張數推算，最多差 1 張。

判定規則（`engine/catalog.py` 的 `rule`）：`universe` 上市櫃公司名冊（日行情、外資持股）／`subset` 官方宣告筆數＋隔天複查（三大法人）／`filing` 申報期限（月營收）／`roster` 和前 5 個資料日比（融資融券，無官方名冊）／`grid` 每個商品的固定項目（期貨、選擇權、大額交易人）／`sum` 各項相加等於官方合計（買賣金額）。

抓取耗時（`crawler/speed.py`，meta `crawler_speed`，站主專用）：日期 → `資料|來源` → `n` 次數／`ok` 成功（連得上、回應可讀，不代表資料正確）／`bad` 失敗／`to` 逾時；
當天留毫秒原始值（成功 60 筆、失敗 20 筆），過去的日子收成 `p50`／`p90`／`max`（毫秒，只算成功的），保留 30 天。

## 9. 未落地（待後續，Phase 2 剩餘）

- **Point-in-time 欄位**（`available_time`/`event_time`/`data_version`/`quality_status` 等）
  尚未全面落地；目前訊號 provenance 已有 `config_hash`/`strategy_version`（TS-GOV-001）。
- 全球市場的多市場單位適配（`SHARES_PER_LOT`、幣別、合約乘數）尚未抽象化（Phase 6）。

## 會員 K 線畫線（2026-12-26，`member_drawings`）

每人每檔一列，主鍵 `sub`＋`code`；`GET`／`PUT /api/my/drawings`，只讀寫登入者自己的，沒有站主讀取端點；刪除帳號時一起刪。

| 欄位 | 型別 | 意義 |
|---|---|---|
| `sub`、`code` | TEXT | 會員識別碼、股票代號 |
| `data` | TEXT（JSON 陣列） | 圖形清單，最多 50 個、16 KB |
| `rev` | INTEGER | 版本號，從 1 起每次存檔加 1；`PUT` 帶的版本和資料庫不同時回 409，不覆蓋 |
| `updated_at` | TEXT | 最後存檔時間 |

每個圖形：`t` 種類（`tl` 趨勢線、`ray` 射線、`h` 水平線、`v` 垂直線、`ch` 平行通道、`rect` 矩形、`fib` 斐波那契、`txt` 文字）、
`p` 錨點 `[[日期, 價格], …]`、`c` 顏色編號 0～8、`w` 粗細 1～3、`x` 文字（只有 `txt`，最多 80 字）、
`r` 畫的當下第一個錨點那天的收盤（圖上那一份還原價；錨點在最新一根時不存）。之後同一天的收盤和 `r` 差超過 0.2%，
代表還原價因除權息重算過，前端只提醒，不自動移動使用者畫的線。

圖表範本也存在這張表：`code` 固定為 `__LAYOUTS`（不可能是股票代號），`GET`／`PUT /api/my/layouts`，最多 10 組。
每組：`n` 名稱（1～20 字、不重複）、`k` K 線設定字串（和 `member_prefs` 的 `kline` 同一格式與清洗規則）、`per` 週期 `d`／`w`／`m`、
`zn` 顯示根數（`null` 預設、`0` 全部、其餘 10～5000）、`cmp` 比較對象 `{id, n}`（`TAIEX` 或股票代號）或 `null`。

## 會員個股筆記與持股成本（2026-12-27，`member_records`）

每人每檔一列，主鍵 `sub`＋`code`；`GET`／`PUT /api/my/records`，只讀寫登入者自己的，沒有站主讀取端點；刪除帳號時一起刪。每人最多 300 檔。

| 欄位 | 型別 | 意義 |
|---|---|---|
| `sub`、`code` | TEXT | 會員識別碼、股票代號 |
| `data` | TEXT（JSON） | `note` 筆記（最多 1000 字）、`q` 股數（整數）、`p` 平均成本（元）；`q`、`p` 要一起填；`{}` 代表已清空 |
| `rev` | INTEGER | 版本號，規則和 `member_drawings` 相同（不同時回 409，不覆蓋） |
| `updated_at` | TEXT | 最後存檔時間 |

未實現損益不存，由前端用（現價 − 平均成本）× 股數計算，未含手續費、交易稅與股利。

## 法說會行事曆（2026-12-27，`/api/calendar` 的 `conferences`）

由 `material_news`（證交所、櫃買中心官方重大訊息存檔，近 130 天）整理，不另外抓來源；讀不到時整個欄位為 `null`。

| 欄位 | 意義 |
|---|---|
| `items[].date`、`end`、`time` | 公告內文「召開法人說明會之日期／時間」；多日才有 `end`；時間沒填為空字串 |
| `items[].announced` | 公告日 |
| `items[].changed` | 同公司之後又發了更正、取消、延期等公告，要以最新公告為準 |
| `unparsed[]` | 日期寫法對不上固定格式、或取消公告：不猜日期，只列公司與主旨 |
| `since` | 整理範圍的起始公告日 |

## 官方總經資料（2026-12-27，`macro_official.py`；站主 12/27 授權上線）

存在 `meta`，一個來源一個鍵 `macro_official:<來源>`：`{"at": 上次成功的 epoch 秒, "t": 上次嘗試, "got": {鍵: 該序列上次取得}, "err": 失敗原因或 null, "miss": [這次沒解析到的鍵], "series": {鍵: [[期別, 值], …]}}`；失敗狀態一起存，重啟後仍標沿用。`macro_official_bls_day` 記 BLS 今天是否已送過請求（每天一次）。
`GET /api/macro`（總覽）、`GET /api/macro/<鍵>`（完整歷史）只讀已存資料，會員可讀。

| 鍵 | 來源（登錄表 id） | 頻率 | 單位與口徑 |
|---|---|---|---|
| `ust_3m`、`ust_2y`、`ust_5y`、`ust_10y`、`ust_30y` | 美國財政部 Daily Par Yield Curve（`us_treasury`） | 日，留約 5 年 | %，官方值 |
| `fed_target`、`fed_lower`、`effr` | 紐約聯邦準備銀行（`nyfed`） | 日，留約 5 年 | %；目標區間上緣、下緣、有效利率 |
| `us_unemp`、`us_cpi_yoy` | BLS `LNS14000000`、`CUUR0000SA0`（`bls`） | 月 | %；CPI 年增率由未季調指數自算、四捨五入到 1 位；缺月不補 |
| `usdtwd` | 中央銀行，資料集 7232（`cbc_fx`） | 日，2008 起 | 1 美元兌新臺幣元；數字上升＝台幣貶值 |
| `cbc_rate` | 中央銀行，資料集 6022＋新聞稿（`cbc_rate`、`static_cbc`） | 不定期 | %，重貼現率，日期是生效日 |
| `tw_cpi_yoy` | 主計總處，資料集 6019（`dgbas_cpi`） | 月，1982 起 | %，官方附的總指數年增率 |
| `tw_unemp` | 主計總處，資料集 6637（`dgbas_unemp`） | 月，1978 起 | %，未季調總計 |
| `tw_signal` | 國發會，資料集 6099（`ndc`） | 月 | 綜合分數 9–45，第三欄為官方燈號（藍、黃藍、綠、黃紅、紅） |

| 回應欄位 | 意義 |
|---|---|
| `period`、`prev_period` | 資料期別（日資料是日期、月資料是 `YYYY-MM`），不是公布日；月資料缺前一個月時 `prev`、`prev_period` 是 `null`，不拿更早的月份代替 |
| `fetched_at` | 這個序列上次取得的時間；同一來源只拿到一部分時，沒拿到的保留原時間 |
| `since` | 不定期調整的利率：目前水準從哪天開始 |
| `stale`、`curve.stale` | 逐序列判斷：這次沒抓到、超過 36 小時沒成功，或來源內容停止更新；值與期別照上次成功的原樣 |
| `pending` | 央行會議已過、結果還沒對過新聞稿；此時 `value` 為 `null`、`last_known` 是上一次的利率 |
| `d20`、`y1` | 20 筆日資料前的值；最近一年最低與最高（不足 200 筆為 `null`） |
| `curve.m1`、`curve.y1` | 該日或之前 10 天內最近一筆；沒有就是 `null`，不拿別天代替 |

## 資安自我檢查與學習（2026-12-27，站主專用）

都不含會員資料與原始 IP；寫入與清理都在排程，任何一步失敗都不影響網站回應。

| 位置 | 內容 | 保留 |
|---|---|---|
| meta `sec_check:<日期>` | 每日自我檢查：項目、狀態（ok／fail／warn／unk）、白話說明、程式版本 | 90 天 |
| `sec_hourly` | 每小時沒登入請求的統計：次數、狀態碼、規則次數、來源數（沒有位址） | 90 天 |
| `sec_event` | 可疑來源：時間、級別、分數、命中規則、來源代號（每月換金鑰的雜湊）、站主是否判為誤報 | 180 天，來源代號 30 天後清空 |
| meta `sec_learn` | 每個時段（交易日／休市日 × 幾點）的平常值與提醒線 | 只留最新 |
| meta `sec_weekly` | 資安週報 | 最近 8 份 |
| `vuln_item`、meta `vuln_watch:last` | 套件弱點：編號、套件、版本、嚴重度、是否已被利用、修好的版本、第一次看到與結案時間；上次比對的時間與結果 | 不刪（套件版本資料） |

## 到價提醒（2026-12-27，`price_alerts.py`）

| 位置 | 內容 |
|---|---|
| `member_alerts.fired` | JSON：`target`、`stop`＝最近一次通知的日期；`_set`＝各方向的設定時間（不回給畫面）。舊資料沒有 `_set` 時用 `created_at` |
| `alert_latency` | 每日彙總：`day`、`how`（`price` 目前已到／`range` 盤中曾到）、`seg`（`recv` 成交→收到、`judge` 收到→判斷、`write` 判斷→寫好、`total` 全部）、`sec`（區間上界：5 分鐘內每 5 秒、之後每分鐘）、`n` 則數。沒有單則、代號、帳號；保留 400 天。`range` 的秒數從前一筆看過的成交算起，是上限；設定時就已到價的不列入 |
| `/api/quote_status` 的 `alerts`（站主） | `codes` 待檢查檔數、`none` 今天還沒有成交價、`behind50`／`behind_max` 報價落後秒數、`over120` 超過 120 秒的檔數、`last_check` 幾秒前檢查、`unsure` 高低價無法確認而沒發的件數、`reset` 來源更正高低的次數 |

## 個股研究 `/api/instruments/<代號>` 補充欄位（2026-12-27）

| 欄位 | 意義 |
|---|---|
| `ohlcv.adjusted`、`ohlcv_long.adjusted` | `true`＝還原價；`false`＝交易所原始成交價（沒有還原除權息與分割）。`false` 時畫面標「未還原價」，不計算期間報酬與區間漲跌 |
| `ohlcv`（會員） | Yahoo 沒有日線時不改用 FinMind 備援（只給站主），值為 `null`，畫面照實顯示沒有資料 |
| `inst.latest_market_date` | 全市場三大法人的最新資料日；比這一檔的最新日新，畫面就標「落後」 |
| `fin_series.margin` | 上市快照與上櫃快照（`代號@OTC`）擇一、不混用：取最新一個有數字的季度較新的那份，一樣新用現在所屬市場 |

## 新版畫面盤後資料（2026-12-28，`ui_data.py`、`sector_index.py`）

只讀站內存檔與記憶體裡的官方回應，只供畫面顯示；掃描、訊號、評分、風控都不讀。端點：`/api/market/daily`、`/api/timeline/<code>`、
`/api/my/watchlist?series=1`、`/api/screener?q=…&spark=1`。會員看不到研究級來源（Yahoo 日 K、FinMind）；個股歷史價改讀下面的官方日線，其餘對應欄位為 null 並列在 `limits`。

- meta `tse_sector_index`：上市官方類股指數，`{d: [日期], t: [加權指數收盤], s: {名稱: [收盤]}, last: {date, taiex, items}}`，最多 400 天。
  收盤後更新清單的排程（16:00、15～21 時每小時 35 分）在當天還沒存到時向證交所 OpenAPI 取一次；權值股貢獻抓同一份時也順手存。沒存到的日子不補。
- meta `taifex_hist` 每一天多一個 `src`：`taifex`＝期交所、`finmind`＝FinMind 補的；沒有這個欄位＝加記號之前存的，來源不明，不給會員。

### 官方日線 `official_daily_bars`（`official_bars.py`）

交易所公布的原始成交價，**未還原**，只給會員畫面用。掃描、選股、評分、風控、回測、結算都不讀（`tests/test_official_bars_1228.py` 會擋）。

| 欄位 | 意義 |
|---|---|
| `market`、`bar_date` | 主鍵：TSE／OTC、官方回應裡的資料日期。每市場每日一列 |
| `n` | 檔數（含當天沒有成交的） |
| `source` | `twse_openapi`、`tpex_openapi`、`twse_report`＝收盤後順手存；`twse_mi_index`、`tpex_otc_day`＝回補 |
| `first_at`、`updated_at` | 第一次取得、最近一次更新的時間（台北） |
| `sha` | 內容雜湊；和別天完全相同就不存（換了日期的舊資料） |
| `b0`～`b7` | 代號依 CRC32 除以 8 的餘數分組，各自壓縮。每行「代號 收盤 開-收 高-收 低-收 參考價-收 成交股數」，價格單位 0.01 元；沒有成交價是 `-`；參考價 `x`＝官方標示不比價、`?`＝來源沒給 |

- 不存：日期不明、不是交易日、當天還沒收盤、有價格的檔數少於上市 900／上櫃 600、比相鄰日少一成五以上、超過 1% 的列開高低收自相矛盾、欄名不符。權證不收。
- 已有資料的那天，日期相同且檔數不少於舊檔才更新；回補只補沒有的。
- 容量：模擬資料約每日 35 KB、每年 8.5 MB（不含資料庫本身的額外空間）。不自動刪除。
- 回補進度在 meta `official_bars_backfill`：`night`、`used`（當晚請求數，上限 40）、`fails`、`stop`、`skip`（不同晚上兩次沒資料或格式不符的日子不再試）。
- 開關：`OFFICIAL_BARS_BACKFILL=off` 關掉回補；`OFFICIAL_BARS_OTC_BACKFILL=on` 才會補上櫃（預設關，需站主本人確認，見 `docs/research/F22_TPEX_CLOUDFLARE_20261117.md`）。
- 端點欄位：`adj`（`none` 未還原／`back` 還原）、`have`、`since`、`breaks`（官方參考價和前一天收盤不同的日子）、`ex`／`pct60_ex`（期間有沒有跨過這種日子，`null`＝無法判斷）。
