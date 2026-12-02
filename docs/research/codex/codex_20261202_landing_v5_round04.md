## 結論：不可合併

| 上輪必修項 | 第四輪判定 |
|---|---|
| 1. 刷新清除上一批畫面 | 部分修好。重畫會清除 `lp-mini`、列說明、標籤、數字與長條。`batch=null` 和推定批次的正式訊號列會寫「未確認」，但頁首仍可能顯示「定案前」。 |
| 2. 刷新節流、失敗與卸載 | 部分修好。已有單一調度、摘要請求去重、卸載後忽略摘要回應，以及 `Date.parse` 有限值檢查。實際資料庫讀取失敗仍可能清掉上一份資料。 |
| 3. 08:55 備援反映在首頁 | 部分修好。後端能回傳備援日期、方式與檔數，包含 0 檔。前端仍可能用舊的 08:20 漏斗遮掉新的備援結果。 |
| 4. 試算精度與輸入驗證 | 部分修好。Node 確認 `200,000 × 2% ÷ (100.01 − 100)` 得到 **400,000 股**。大額輸入會卡住，錯置的分隔符也會被接受。 |
| 5. 文案與註解 | 部分修好。「初步候選」、`risk_basis` 的警示門檻，以及公開摘要的備援與快取說明已更新。FAQ 仍有兩處與實際行為不符。 |
| 6. 行為測試 | 部分修好。已新增瀏覽器測試和備援資料測試，但瀏覽器測試的套件探測與執行位置不同，備援測試也只呼叫 helper。 |

### 必修

1. **未知場次的頁首文案仍暗示已知順序。** `batch=null` 且有候選數、沒有獨立定案摘要時，`lp-mini` 會寫「定案前」。推定批次在頁首也會省略「推定」。兩處應沿用同一個場次狀態，分別顯示「定案狀態未確認」及「（推定）」。 [templates/dashboard.html:7589](/home/user/taiwan-signal/templates/dashboard.html:7589) · [templates/dashboard.html:7598](/home/user/taiwan-signal/templates/dashboard.html:7598)

2. **HTTP 200 保留舊資料的分支接不到部分真實讀取失敗。** `get_meta()` 讀取失敗會回傳預設值，摘要因此可能回 `scan.none`。`get_scan_history()` 失敗會回空陣列，摘要仍會送出缺少候選和正式檔數的掃描資料。新加的 `final` 也把讀取失敗和找不到紀錄都表示成 `null`，前端只有掃描同時報錯時才保留舊 `final`。掃描稽核改用 `read_meta()`，掃描歷史也應回傳可辨識的讀取狀態。`scan` 與 `final` 各自區分無紀錄和讀取失敗，並在各自失敗時保留上一份成功資料。 [app.py:3561](/home/user/taiwan-signal/app.py:3561) · [app.py:3579](/home/user/taiwan-signal/app.py:3579) · [app.py:3622](/home/user/taiwan-signal/app.py:3622) · [state_store.py:752](/home/user/taiwan-signal/state_store.py:752) · [state_store.py:1568](/home/user/taiwan-signal/state_store.py:1568) · [templates/dashboard.html:7630](/home/user/taiwan-signal/templates/dashboard.html:7630)

3. **新加入的備援摘要會被舊漏斗蓋掉。** 用 Node 執行 `renderSum()`，給它 **12/1 08:20 定案 3 檔**的漏斗，以及 **12/2 08:55 備援定案 0 檔**的 `final`。頁首仍顯示「最近一次盤前定案」3 檔，卡片說明也完全沒有 12/2 備援。應獨立顯示 `final` 的日期、方式和檔數，讓 `scan` 繼續負責同批漏斗。 [templates/dashboard.html:7590](/home/user/taiwan-signal/templates/dashboard.html:7590) · [templates/dashboard.html:7595](/home/user/taiwan-signal/templates/dashboard.html:7595)

4. **新加入的試算校正迴圈可卡死主執行緒。** Node 重現資金 `4503599627370496`、進場 `100.01`、停損 `100`、風險 `2%` 時執行逾時。此時股數超過安全整數範圍，`sh + 1 === sh` 讓 `while` 無法前進。另外，`2 00,,000` 被當成 `200000`，而資金 `0.50` 會同時顯示預算「0 元」與「1 股」。應先驗證分隔符與數值範圍，再用精確定點整數做一次向下除法，並讓預算顯示精度與計算一致。 [templates/dashboard.html:7646](/home/user/taiwan-signal/templates/dashboard.html:7646) · [templates/dashboard.html:7654](/home/user/taiwan-signal/templates/dashboard.html:7654) · [templates/dashboard.html:7658](/home/user/taiwan-signal/templates/dashboard.html:7658)

5. **FAQ 把定案檢查套到所有預覽場次，也把公開試算器寫成需登入。** 新文案稱五場「都套用」八項檢查，但第八項包含控管正式發訊的停損風險，掃描器也分開處理預覽和定案。應寫清楚預覽產生候選、定案綜合多場結果並執行發訊風控，並區分公開公式試算與登入後的個股部位試算。 [templates/dashboard.html:7441](/home/user/taiwan-signal/templates/dashboard.html:7441) · [templates/dashboard.html:7457](/home/user/taiwan-signal/templates/dashboard.html:7457) · [templates/dashboard.html:7494](/home/user/taiwan-signal/templates/dashboard.html:7494) · [templates/dashboard.html:7496](/home/user/taiwan-signal/templates/dashboard.html:7496) · [scanner.py:473](/home/user/taiwan-signal/scanner.py:473)

6. **行為測試需要共用模組解析位置，並覆蓋上述失敗路徑。** `_have_playwright()` 從專案目錄探測，測試卻從 `/tmp` 的腳本載入套件。Node 的模組搜尋路徑確認，Playwright 只裝在專案 `node_modules` 時會通過探測、執行時卻載入失敗。應從相同位置執行探測與測試，以指定回應和 DOM 變化取代固定等待，並驗證公開 API 的讀取失敗、舊漏斗搭配新備援、未知場次、慢請求去重與卸載後回應，以及大額試算。現有備援測試只驗證 `_latest_final_public()` 的回傳值。 [tests/test_landing_browser.py:18](/home/user/taiwan-signal/tests/test_landing_browser.py:18) · [tests/test_landing_browser.py:49](/home/user/taiwan-signal/tests/test_landing_browser.py:49) · [tests/test_landing_browser.py:90](/home/user/taiwan-signal/tests/test_landing_browser.py:90) · [tests/test_landing_p1b.py:183](/home/user/taiwan-signal/tests/test_landing_p1b.py:183)

Node 已直接執行目標 commit 的試算與摘要重畫程式。兩個 pytest 檔案因唯讀環境無法建立 `conftest.py` 所需的暫存目錄，未能執行。