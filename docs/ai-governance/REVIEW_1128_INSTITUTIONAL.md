# 法人機構級全面審查報告（2026-11-28）

> 使用者指示：以「頂尖金融數據機構團隊（美編＋資安＋金融數據＋法人團隊）、最嚴格標準」完整檢查系統（程式碼＋頁面美編排版），找出問題並修正，**但不可弄壞線上系統、要越修越好**。
> 執行方式：6 名唯讀專家子代理並行深掃，證據導向（file:line、來源→sink、嚴重度、影響路徑）。**凡會改變「已顯示財務數字或策略損益」的修正，一律不自行變更，列為待使用者核准。**
> 本報告為夜間自主執行（使用者休息至 2026-11-29 10:00）之成果彙整。

---

## 0. 總評

- **整體品質遠高於一般retail系統**：OAuth、簽名 cookie、登入牆、SSRF 防護、SQL 全參數化、秘密管理、限流記憶體、研究資料管線（鎖／備份還原鏈／PIT／母體快照）、Champion `config_hash` 凍結治理——多處達法人級，且多為 fail-closed。**未發現可直接竄改資料或 RCE 的破口。**
- **訊號路徑無前視／倖存者偏誤**（金融資料審查查證）。
- **真正的缺口**集中在三類：
  1. **資訊洩漏**（非站主可反推本金）—— 已於本夜修補上線（見 §1）。
  2. **會改變顯示數字／策略損益的正確性問題**（損益表單季未反累計、除權息還原上限）—— **需你核准**（見 §2）。
  3. **可用性／DDoS／維運**（單容器、無邊緣防護、連線無逾時、前端歷史包袱）—— 多需你決策成本或確認部署拓撲（見 §3、§4）。

---

## 1. 本夜已修補並部署上線（純防禦、不改任何數字；全測試 966 passed）

| 批次 | 內容 | PR |
|---|---|---|
| 第一批 | 授權在正式環境登入設定遺失時 fail-closed（gate／viewer_is_owner） | #234 ✅ 已上線 |
| 第二批 | 關閉 `/api/watchlist` 寫入的儲存型 XSS 源頭（後端消毒）＋前端 `esc/esc2` 升級完整 HTML 實體轉義＋裸插 `${}` 以 `escH()` 包起＋`x6Get` 加 15s 逾時 | #235 ✅ 已上線 |
| 第三批 | **[High] 補齊 `_PRIVATE_KEYS`**：帳戶聚合（`long_market_value/long_cost/cash_available/unrealized_pnl/cur_risk/short_notional/short_entry_notional`）與訊號部位金額（`position_value/roundtrip_cost`）原本遺漏，使非站主會員可由 `cash_available+long_cost` 或 `position_value÷(margin_pct/100)` 反推站主本金 → 已補；**[Low]** `/api/watchlist` GET 改站主專屬 | #236（待 CI／合併） |

> 設計哲學：**藏金額（TWD 絕對值）、保留比率（%）**。`margin_pct/risk_pct` 為純比率保留（與既有設計與測試一致）。站主仍看得到全部欄位。

---

## 2. 需你核准才動（會改變「已顯示財務數字／策略損益」）

> 依治理規則與你的指示，這兩項我**沒有**變更。核准後我會補證據、加測試、以單獨 PR 處理，並更新 DECISION_LOG。

### 2-1【中】FinMind 損益表「單季」指標未反累計（de-accumulation 不一致）

> **2026-11-29 結案：此項為誤判，未修改程式。** 以 FinMind API 實際回應查證，損益表（TaiwanStockFinancialStatements）每季本來就是**單季值**：2330 2024 年 EPS 8.70／9.56／12.55／14.45，四季加總 45.26＝全年 EPS；2881 Q4 EPS 2.16 低於 Q3 2.64（累計值不可能遞減），加總 10.77＝全年；2317 加總 11.01＝全年。只有現金流量表是累計值（2330 營業現金流 4,363→8,140→12,060→18,262 億），而程式本來就只對現金流量表反累計。審查依據的 `fundamentals._derive_single_quarter` 註解講的是 TWSE 季報來源，與 FinMind 不同。若照原建議反累計，反而會把正確數字改錯。已在 `finmind_data.sec_indicators` 加註解寫明口徑與證據，防止日後誤修。以下為原審查內容，保留備查。
- 位置：`finmind_data.py:786-837`（`sec_indicators`）。
- 問題：TWSE 季報 Revenue／GrossProfit／OperatingIncome／稅後淨利／EPS 皆為**當年度累計**（`fundamentals.py:1093-1101` 已載明、台積電 Q2≈單季兩倍）。但 `sec_indicators` 對損益表欄位直接取用、**未反累計**（只有現金流 fcf/ocf 有做）。
- 錯誤後果：① `fund_score.py:252`「ROE 近四季合計」把 4 個累計 YTD ROE 相加 → **嚴重灌水**（真實年化 5-6% 可能誤評「優（≥15%）」）；② `eps_ttm` 累加累計 EPS → TTM 灌水；③ Q2-Q4 單季 EPS／營收／淨利絕對值高估（Q2 約 2 倍）卻標「單季」。
- 範圍：**僅個股研究頁「財務體質體檢」(build_quality deep=True) 與 sec_indicators 顯示**；掃描／訊號評分走正確反累計的 `get_profitability_quality()`，**不受影響**。
- 待確認：FinMind 的 EPS 欄位是否確為累計（旁證：同端點 Revenue 已證累計、TWSE EPS 慣為累計 → 高度推測）。
- 建議修法：`sec_indicators` 損益表欄位比照 `_derive_single_quarter` 做同年度前季相減（Q1 不減、缺季不猜）；ROE 合計／eps_ttm 改用反累計單季值。

### 2-2【中】除權息還原的 ±40% 上限漏掉大型公司行動（分割／配股／減資）
- 位置：`scanner.py:760`、`shadow.py:1164`（`0.003 < abs(s-1) < 0.4`）。
- 問題：還原比例超過 ±40%（分割 2:1→s≈0.5、大額配股、減資）時**靜默跳過還原**，使記錄的未還原停損／停利直接比對 Yahoo 還原價 K。
- 錯誤後果：如 2:1 分割後還原 K 砍半、停損維持原價 → 幾乎必然**誤判跌破停損、損益全錯**。影響 shadow 追蹤、`resolve_pending` 結算、回測 P&L。
- 建議修法：改**無上限比例**（單一比例還原對任意倍率純比例調整皆正確），或對 >40% 情形改抓 yfinance splits/dividends 事件精確換算，**不靜默放棄**。

---

## 3. 需你決策（成本或部署拓撲）

### 3-1 DDoS 抗性（你問的重點）
- **結論：扛不住「分散式／不同 IP 狂打」。** 單一 Render 容器（約 0.5 vCPU／512MB，GIL 下 CPU-bound 實際併發 ≈ 1，非 12）＋單 worker，重運算端點幾個並發即可吃滿半核；單一慢請求超過 `timeout=120` 會殺掉唯一 worker → 全站重啟。
- **更急的前置問題（可立即改碼、見 §4）**：目前未上 Cloudflare 時，`CF-Connecting-IP` 標頭被**無條件信任**，攻擊者每個請求帶不同偽造值即可讓 per-IP 限流／封鎖／登入節流**全部失效**——**單一主機**就能打爆，連分散式都不必。
- **邊緣防護（Cloudflare 免費方案）**：技術上可行、對 L3/4/7 與 WAF 速率規則足夠，**但必須先有自己的網域**（無法對 `*.onrender.com` 子網域套用）。`.com` 約 US$10/年。
  - **你的決策點：是否買一個網域（約 US$10/年）** 以啟用 Cloudflare 免費邊緣防護＋隱藏 origin IP。團隊建議：買（對外公開的金融站，CP 值極高）。
  - 若買，我可接續：買域→Cloudflare 託管 DNS→Render 綁自訂網域 proxied→**把 Render 設成只接受 Cloudflare 來源**（否則仍可直打 origin 偽造 header）→開 Rate Limiting／Under Attack Mode。

### 3-2 容量與可用性
- **web 容器升 1GB/1CPU 再開 2 workers**：目前 512MB 容不下第 2 worker，單 worker＝單點。要提升可用性，垂直升級比硬調參數有效（約 +US$7–25/月級距）。**需你決策。**
- **DB 方案**：目前 web plan 顯示 `1c-2g`（先前提到的 DB `1c-4g 待降回` 請另在 Render 後台確認）。降級前先查 `pg_database_size` 現值與尖峰連線數；`prune` 目前僅每週日跑一次，建議改每日。

### 3-3 備份（production DB）
- 「每日 Google Drive 備份」是**研究資料 pipeline**（跑在你的 Windows 電腦），**不是 production Postgres 的異地備份**。production 端唯一異地備份是**每月一次** `shadow_signals` CSV（且需設 `BACKUP_SMTP_*` 或 Telegram 才會送）。
  - **你的決策點**：(1) 到 Render 確認 Postgres 內建備份／PITR 保留天數；(2) 是否加**每日 `pg_dump` 全庫**異地備份；(3) 確保每月 CSV 的寄送管道已設定。
- 研究資料 pipeline 的備份還原鏈設計**非常嚴謹**（增量 tar.xz、實際位元組 SHA-256、逐檔解壓比對、父批次鏈、不覆寫、空間不足即停、遠端確認前本機永久保留）——查證無虞。唯「原始檔一週後刪本機副本」目前僅**人工政策**、遠端僅核對大小未驗雜湊；建議做成「遠端雜湊確認且滿 7 天才允許刪」的受保護工具。
- **注意**：每日備份排程目前為了還原／訓練階段**刻意停用**，訓練完成後需重新啟用並補跑 `confirm`。

---

## 4. 我可立即安全執行（零成本、純防禦、不改數字）——待你一句話核准

> 這些我沒有在夜間自行做，因為其中幾項的「正確行為」取決於你知道的部署事實（例如是否在 Cloudflare 之後），或牽涉核心 DB／IP 邏輯，想先讓你拍板，避免「越修越亂」。

1. **CF-Connecting-IP 只在確認 Cloudflare 在前時才信任**（`protect.py:55`、`members.py:525`、`admin_auth.py:67`、`app.py:1403`）：改為僅當環境變數 `TRUST_CF_HEADER=1`（或來源屬 CF 網段）才採用，否則用 Render 的 XFF 最右段（既有邏輯、已有測試）。→ 關閉「偽造 IP 繞過限流」。**需你確認目前正式站是否在 Cloudflare 之後**（若否，預設關閉最安全）。
2. **gunicorn 硬化**（`gunicorn.conf.py`，零成本）：`HEAVY_CONCURRENCY` 6→2-3（實際 CPU 併發 ≈1）；`max_requests=800~1500 + jitter`（避免週末記憶體碎片 OOM）；重端點 timeout 下修。
3. **Postgres 連線加 `connect_timeout=5`**（`state_store.py:159`）：避免 DB 停滯時卡到 120s 殺 worker。（`statement_timeout` 需先確認不會砍掉合法批次 upsert，故暫不動。）
4. **單檔回測路由背景化或加硬逾時**（`app.py:3803-3819`）：比照既有全市場回測的背景執行緒模式，避免請求執行緒跑 CPU 重工拖垮 worker。
5. **移除 app.py 舊 `_rate_guard`／`_RATE`**（`app.py:1398-1430`）：與 protect.py 新限流重複，且舊版仍有「表滿整個歸零」的歷史漏洞。
6. **前端低風險速修**（`dashboard.html`）：Chart.js 加 `defer`＋SRI；`updateStatusBar` 加 `document.hidden` 守衛；無 `href` 的 `<a>` 補 href／改 button；輔助文字 9px→11-12px；清掉多餘 Google Fonts。
7. **明設 `SESSION_SECRET`**（Render 後台一個 env）：與 Google client secret 脫鉤，避免輪換憑證時全員登出。
8. **外部 uptime 監控打 `/healthz`**（UptimeRobot 免費）：本月磁碟爆滿崩潰迴圈時，in-process 健檢無法發告警；外部監控是「整個容器掛掉也會響」的唯一告警。

---

## 5. 前端美編／排版／無障礙（你特別在意）

- **好的部分（查證無虞）**：有正式 token 層與文件、語意色紀律（紅漲綠跌一致）、skip-link、`prefers-reduced-motion` 全域關動畫、數字 tabular-nums＋千分位＋缺值顯示「—」、表格 `overflow-x:auto`、toast `aria-live`、手機 tabbar 用真 `<button>`、99 個 aria-label。**生效層 `--t3` 淺色文字對比其實通過 AA**（淺 5.2:1／深 5.0:1；你擔心的對比在實際呈現是合格的）。
- ~~**最該修（High 無障礙）**：桌面主側欄是 34 個 `<div onclick>`，無法用鍵盤／讀屏操作。~~
  **2026-11-29 更正：此項為誤判。** 審查以靜態分析判斷，漏看執行期的 `a11yClickables`（dashboard.html 約 7617 行），它在載入時已替所有只有 onclick 的 div/span（含側欄）加上 `role=button`、`tabindex=0` 與 Enter／空白鍵操作；Playwright 實測可用 Tab 聚焦側欄並以 Enter 換頁。真正的缺口只有：(1) 沒有 href 的 `<a onclick>`（7 個，`a11yClickables` 刻意排除 `<a>`）不在 Tab 順序；(2) 當前頁沒有 `aria-current`。兩者已於 PR（UI-1129-C）補上。
- **歷史包袱（維護性）**：約 20+ 個被覆蓋的死 skin（1MB 單檔主因）、1,287 個 `!important`、263 色票、8 套徽章並存。建議「一次刪一層死 skin、每層雙主題截圖回歸」逐步瘦身。**風險高、無前端測試**，需謹慎分批，不宜夜間自動動。

---

## 6. 其餘低風險建議（資料治理可追溯性）

- `spec`（應抓規格）**無凍結測試**，不像 Champion 有 CI 硬閘門——建議加一個對 `spec.FINMIND/TPEX` 做 canonical 雜湊斷言的 pytest。
- 研究管線的 `regression_restore_backup`／`lock_race_check`／各 `*_check.py` **未納入 CI**（CI 只跑 pytest）——建議包成 pytest（`tmp_path`）納入，讓「不能再資料遺失」有硬性回歸保護。
- `evidence_tier` 允許從未提交（dirty）工作樹建置——建議 dirty 即中止。
- Windows 平台的鎖（`msvcrt`）未被回歸覆蓋——建議在你的電腦跑一次 `lock_race_check`。

---

## 7. 決策清單（請你明早回覆，我就接續）

1. **是否買網域（~US$10/年）** 以啟用 Cloudflare 免費邊緣防護？（DDoS 的真正解方）
2. **是否升級 web 容器 1GB/1CPU + 2 workers？**（解單點與 OOM）
3. **是否建立 production Postgres 每日全庫異地備份？** 並請確認 Render 內建備份保留天數。
4. **是否核准 §4 的零成本安全硬化清單（1-8）？**（其中 #1 需你告知正式站是否在 Cloudflare 之後）
5. **是否核准修 §2 的兩項財務正確性問題？**（會改變顯示數字／回測損益，我會補證據＋測試＋單獨 PR）
6. 前端：是否要我排程處理「主側欄鍵盤無障礙」（單獨 PR）與「死 skin 瘦身」（高風險、分批）？

> 完整各專家原始報告存於本次工作階段；需要時可整理成附錄。所有會動到策略／風控／`config_hash`／財務數字的項目，均未在未經你核准前變更。
