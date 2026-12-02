### 必修｜定案摘要讀取失敗後，首頁倒退顯示錯誤結果

`ed388e5` 的 `!flStale` 同時關閉了備援結果的選用與 `sameDayFb` 的判定。只要這輪定案摘要讀取失敗，頁面就可能把掃描漏斗的數字宣告為最新正式結果，連讀取失敗的提示也一起消失。用 Node 執行兩版的 `loadSum()` 與渲染邏輯，重現了兩種情況。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7572)

| 第一次載入 | 下一輪只把 `final` 改成 `{"error":true}` |
|---|---|
| 12/2 的 08:20 掃描漏斗 `sent: 0`，同日 08:55 備援正式訊號 **2 檔** | 頁首從 **2 檔變成 0 檔**，徽章從「08:20 掃描（未完成定案）」變回「盤前定案」，說明宣稱「本次無正式訊號」。 |
| 12/1 的定案漏斗 **3 檔**，12/2 的備援正式訊號 **2 檔** | 頁首從 **2 檔變成 3 檔**，摘要把 12/1 的結果稱為「最近一次盤前定案」，漏斗說明也改稱「本次」。 |

定案摘要讀取失敗應保留上次確認的結果及其日期，明示「上一次讀到」，並維持已確認未完成的 08:20 批次狀態。若本輪讀到可獨立確認的定案結果，仍應採用該結果。回歸測試應加入上表兩種轉換。

### 上一輪複審

- **沿用的同日備援被宣告為本次應採用的結果：原案例已修。** 本輪讀到同日定案 **3 檔**、定案摘要讀取失敗時，頁首顯示 **3 檔**，說明也移除了「以 08:55 備援定案為準」。 [測試](/home/user/taiwan-signal/tests/test_landing_browser.py:179)
- **08:20 同時標成已定案與未完成：成功讀取備援時已修。** 徽章顯示「08:20 掃描（未完成定案）」並移除定案樣式，漏斗末欄顯示「未完成」。下一輪讀取失敗仍會觸發上述回歸。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7589)
- **首次載入定案摘要讀取失敗無提示：已修。** HTTP 200 回傳 `final.error` 且無可沿用摘要時，漏斗說明會顯示「最近一次盤前定案的摘要暫時讀不到」。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7577)

### 可選｜移除瀏覽器測試的固定等待

`next()` 仍使用 `waitForTimeout(150)`。`st.active` 在 `r.fulfill()` 前就遞減，輪詢逾時也會繼續讀 DOM，因此測試仍可能取到前一輪畫面。改成等待該案例預期的 DOM 狀態，逾時直接讓測試失敗。這次驗證使用 Node 與模擬 DOM，未執行完整 Playwright 套件。 [tests/test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:76)

**結論：不可合併。**