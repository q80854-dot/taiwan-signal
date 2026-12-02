**不可合併。** 整份摘要已能重新抓取，但背景刷新仍可能顯示舊批次的數字、讓較舊的回應覆蓋新資料。試算器也仍會把應得的 400,000 股算成 399,999 股。

### 上一輪逐項複審

| 項目 | 判定 | 核對結果 |
|---|---|---|
| 1. `refetchNext` 只更新排程 | **部分修正** | 現在會重抓整份摘要並重畫掃描卡。例行掃描的新批次能顯示，但缺值時會殘留舊摘要，08:55 備援結果也仍進不了公開摘要。 |
| 2. 掃描文案 | **部分修正** | 已移除「資料不完整就不發訊」、「基本面不單獨淘汰」及「零訊號一定是風險超限」的說法。08:55 改成「嘗試備援」符合實作。摘要已改寫為「綜合多場」，FAQ 仍把包含 08:20 的五個例行時段寫成「到隔天清晨掃描 5 次」。有推定結果時會顯示「未確認」，`batch=null` 時仍會寫成「未定案」。 |
| 3. 15% 是否擋單 | **正式發訊的說法已修，仍有錯誤註解** | 全庫搜尋確認，`check_margin_usage()` 由 `run_all_checks()` 呼叫，超限確實會加入 `blockers`，但目前呼叫 `run_all_checks()` 的只有測試。08:20 與 08:55 正式流程都走 `_cash_risk_fit()`，其 `open_risk_cap()` 取 `MAX_DAILY_RISK`，目前為 6%。預設 15% 由組合面板用於警示。 [risk_manager.py:22](/home/user/taiwan-signal/risk_manager.py:22) · [risk_manager.py:307](/home/user/taiwan-signal/risk_manager.py:307) · [scanner.py:638](/home/user/taiwan-signal/scanner.py:638) · [scanner.py:1038](/home/user/taiwan-signal/scanner.py:1038) · [scanner.py:1295](/home/user/taiwan-signal/scanner.py:1295) |
| 4. 試算器錯誤提示與浮點 | **部分修正** | 正價格的停損價大於或等於進場價已有提示，即使風險比例還沒讀到也會顯示。空白、非數字或非正值仍只顯示破折號。固定加 `1e-9` 仍會少算，也可能把略低於整數的商數進位。 |
| 5. 離開頁面後計時 | **部分修正** | 原登入牆卸載後，下一個 interval 回合會用 `w.isConnected` 停掉舊計時器，即使已有另一個同 ID 的登入牆。卸載前已送出的摘要請求仍可能在回應後透過 `renderSum → tick → loadSum` 再發請求。 |
| 6. 首屏風控捷徑 | **已修** | 首屏 CTA 已加入指向 `#lp-rspec` 的連結。 [templates/dashboard.html:7383](/home/user/taiwan-signal/templates/dashboard.html:7383) |
| 7. 績效註解 | **已修** | 首頁和 API 註解已移除績效欄位的舊描述，公開摘要也確實沒有回傳績效。 [templates/dashboard.html:7069](/home/user/taiwan-signal/templates/dashboard.html:7069) · [app.py:3552](/home/user/taiwan-signal/app.py:3552) |

### 合併前必修

1. **刷新後清除上一批的畫面。** `lp-mini` 只在本批有可顯示數字時覆寫。先收到「正式訊號 3 檔」，再收到 `scan.none`、掃描池為 0，或本批 `sent=null`，首屏連結仍會寫 3 檔。無完整漏斗時，最後一列的說明也沿用上一批。每次依本批狀態重設連結、列說明、標籤和數字。只有明確場次且確認為預覽場時才顯示「未定案」，`batch=null` 或推定場次應顯示「定案狀態未確認」。 [templates/dashboard.html:7565](/home/user/taiwan-signal/templates/dashboard.html:7565) · [templates/dashboard.html:7579](/home/user/taiwan-signal/templates/dashboard.html:7579) · [templates/dashboard.html:7589](/home/user/taiwan-signal/templates/dashboard.html:7589) · [app.py:3518](/home/user/taiwan-signal/app.py:3518)

2. **統一刷新節流、失敗和卸載處理。** 排程到期使用 `_lastRefetch`，週期刷新使用 `_lastLoad`，且沒有進行中請求的防護。若五分鐘刷新剛送出，下一秒碰上到期，仍會再送一筆，較晚抵達的舊回應可以蓋掉新批次。另有實際的部分失敗路徑，API 以 HTTP 200 回 `scan.error` 或空的 `risk`，會繞過 `catch`，將上一份有效資料清空。應集中調度、同時間只允許一筆摘要請求，卸載時取消或忽略回應，並按區塊保留最後有效資料及標示刷新失敗。`Date.parse()` 也應先驗證有限值，避免倒數顯示 `NaN`。這段沒有 TDZ，`fetch` 的 Promise 回呼執行前，同步宣告已完成。 [templates/dashboard.html:7603](/home/user/taiwan-signal/templates/dashboard.html:7603) · [templates/dashboard.html:7610](/home/user/taiwan-signal/templates/dashboard.html:7610) · [templates/dashboard.html:7634](/home/user/taiwan-signal/templates/dashboard.html:7634) · [app.py:3574](/home/user/taiwan-signal/app.py:3574) · [app.py:3596](/home/user/taiwan-signal/app.py:3596)

3. **讓 08:55 備援成功能反映在首頁。** 備援路徑寫入 `consensus_done` 並推播，沒有寫入公開摘要所讀的掃描歷史及 `last_scan_audit`。因此即使備援已發訊，重抓摘要仍可能只顯示清晨複掃和「待盤前定案」。公開摘要應另讀同一目標交易日的已確認定案結果，以彙總欄位呈現備援狀態和數量，同時保留漏斗的同批次配對。 [scanner.py:531](/home/user/taiwan-signal/scanner.py:531) · [scanner.py:1313](/home/user/taiwan-signal/scanner.py:1313) · [app.py:3562](/home/user/taiwan-signal/app.py:3562) · [templates/dashboard.html:7583](/home/user/taiwan-signal/templates/dashboard.html:7583)

4. **修正試算精度與輸入驗證。** 用預設 2% 和資金 200,000 元，輸入進場 `100.01`、停損 `100`，JavaScript 算出的商為 `399999.99999979534`，現有補償後仍顯示 `399999`。用精確十進位運算，或先將有效輸入轉成按精度縮放的整數再做除法與無條件捨去。空白、非數字及非正值也應在對應欄位提示。 [templates/dashboard.html:7619](/home/user/taiwan-signal/templates/dashboard.html:7619)

5. **修正仍會誤導讀者的文案與註解。** FAQ 應寫明例行時段為四場預覽與 08:20 定案掃描，定案採多場結果。漏斗的 `found` 是 `len(all_signals)`，後面才進入 `_filter_and_rank()`，所以「符合候選條件」應改為「初步候選」。`risk_basis()` 的 docstring 應把 `MAX_PORTFOLIO_RISK` 放在警示門檻的說明旁，明寫正式未平倉上限取 `open_risk_cap()`。`app.py` 的公開摘要 docstring 也應移除「全部讀快取」，因為日線快取未命中時會向證交所取數。 [templates/dashboard.html:7494](/home/user/taiwan-signal/templates/dashboard.html:7494) · [templates/dashboard.html:7585](/home/user/taiwan-signal/templates/dashboard.html:7585) · [scanner.py:976](/home/user/taiwan-signal/scanner.py:976) · [scanner.py:1134](/home/user/taiwan-signal/scanner.py:1134) · [risk_manager.py:34](/home/user/taiwan-signal/risk_manager.py:34) · [app.py:3552](/home/user/taiwan-signal/app.py:3552) · [data_fetcher.py:301](/home/user/taiwan-signal/data_fetcher.py:301)

6. **補上能抓到上述回歸的行為測試。** 目前新增測試用字串斷言確認分支存在，仍會放行舊數字殘留、刷新競速和浮點反例。至少驗證完整批次轉缺值、HTTP 200 部分失敗、併發刷新、卸載後回應及 `100.01 − 100` 的試算結果。 [tests/test_landing_p1b.py:135](/home/user/taiwan-signal/tests/test_landing_p1b.py:135) · [tests/test_landing_p1b.py:163](/home/user/taiwan-signal/tests/test_landing_p1b.py:163)

驗證方面，`git diff --check` 通過。略過 `conftest` 後，首頁與 `risk_basis` 測試共 **22 項通過**。正常測試設定需要建立暫存資料庫，唯讀環境無法執行；浮點反例已用 Node 重現。