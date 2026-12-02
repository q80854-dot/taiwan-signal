**不可合併。** `4122c25..ba005b3` 有兩項必修。同日的 08:55 備援仍可能被 08:20 漏斗蓋掉，定案讀取失敗時也可能把舊檔數當成最新結果呈現。

## 必修

1. **同日備援定案會被例行掃描蓋掉。** 用 Node 重放 `scan.date="2026-12-02 08:36"`、`batch.final=true`、`scan.sent=0`，再加上同日 `final={mode:"fallback", sent:2}`。結果頁首和摘要入口都顯示正式訊號 **0 檔**，說明還寫「本次無正式訊號」。`flNew` 只比較日期，所以同日永遠無法覆蓋。這條路在後端可達。08:20 的綜合定案計算失敗後，掃描仍可寫入稽核和歷史紀錄，08:55 備援則在沒有 `consensus_done` 時繼續執行。應以同日已完成的定案摘要顯示正式訊號，漏斗保留原掃描數字。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7571) · [scanner.py](/home/user/taiwan-signal/scanner.py:504) · [scanner.py](/home/user/taiwan-signal/scanner.py:1234)

2. **定案區塊的失敗與無紀錄在前端仍會混用。** 用 Node 先載入一筆 12/2 備援定案 0 檔，再回 HTTP 200，給有效的 `scan` 和 `final:{error:true}`。摘要入口與漏斗說明仍稱舊的 0 檔為「最近一次盤前定案」，畫面沒有定案更新失敗的提示。接著回 `scan:{error:true}, final:null`，頁面仍顯示這筆舊定案，因為掃描的備援分支也會覆寫有效的 `final:null`。這會讓讀者把可能已過時的 0 檔當成最新結果。兩個區塊應各自處理失敗，沿用定案時在定案文字旁標示，並接受成功讀取後的 `null`。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7632)

## 上輪六項判定

| 項目 | 判定 |
|---|---|
| 1. 未知／推定場次文案 | **已修。** 未知場次使用「定案狀態未確認」，推定場次加上「（推定）」，漏斗的正式訊號欄顯示「未確認」。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7567) |
| 2. HTTP 200 讀取失敗 | **部分修好。** `read_meta`、有稽核可比對時的掃描歷史失敗，以及 `final` 失敗都能回傳 `error`。若沒有稽核且掃描歷史讀取失敗，目前仍回 `scan.none`。前端定案狀態仍有上述必修問題。 [app.py](/home/user/taiwan-signal/app.py:3564) · [state_store.py](/home/user/taiwan-signal/state_store.py:1586) |
| 3. 較新的備援定案 | **部分修好。** Node 確認 12/1 漏斗 3 檔搭配 12/2 備援 0 檔時，頁首和摘要入口顯示 0 檔。同日案例仍會顯示錯誤檔數。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7571) |
| 4. 試算器 | **已修。** `BigInt` 整除移除了校正迴圈。Node 確認 `200,000` 可用、`2 00,,000` 被拒絕、大額輸入回報超過上限。資金 `0.50` 元、風險比例 2%、每股風險 `0.01` 元時，顯示預算 `0.01 元`、`1 股`。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7651) |
| 5. FAQ | **已修。** 四場預覽寫成產生候選，發訊前才檢查風險與計算股數。登入條件也已明確限於個股部位試算。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7494) |
| 6. 行為測試 | **探測位置已修，覆蓋仍有缺口。** 探測與執行共用專案根目錄和 `node -`。目前案例只測跨日備援與兩區塊同時失敗，漏掉兩項必修的重現條件。 [tests/test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:18) · [tests/test_landing_p1b.py](/home/user/taiwan-signal/tests/test_landing_p1b.py:202) |

**可選。** 慢請求測試只驗證全程 `maxActive == 1`，前面的正常請求就能把它設成 1。移除頁面的測試也只驗證移除後的請求數。可以在兩段各自確認延遲請求已開始，並檢查移除後返回的回應沒有更新 DOM。 [tests/test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:78)

驗證使用 Node 執行提交中的 `renderSum`、`loadSum` 和 `calc`，以替身提供 DOM 與 HTTP 回應。另直接執行了 16 項靜態檢查，全部通過，並用模擬依賴執行後端摘要函式。完整 pytest 和 Playwright 受唯讀環境限制，無法建立暫存目錄。