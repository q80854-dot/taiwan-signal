**不可合併。** 上一輪的跨日零檔問題已修好，但完整列舉發現兩條仍會誤導讀者的路徑。

12/1 漏斗有 5 檔初步候選、正式訊號 0 檔，12/2 備援定案有 2 檔。定案摘要讀取失敗後，說明會將零檔結果歸給「12/1 盤前定案」，頁首與捷徑仍顯示 12/2 的 2 檔並標為「上一次讀到」。本輪新增測試涵蓋這條路徑。 [摘要渲染](/home/user/taiwan-signal/templates/dashboard.html:7600) · [回歸測試](/home/user/taiwan-signal/tests/test_landing_browser.py:198)

### 必修

1. **沿用舊漏斗時，說明仍稱「本次」。** 先載入 12/1 的例行定案，漏斗 `found=5, sent=0`，`final` 也是 12/1 的例行定案。隔日讓 `scan` 與 `final` 都回 `{error: true}`。日期列顯示「這是上一次讀到的結果」，說明卻仍寫「本次盤前定案有 5 檔初步候選」，捷徑仍寫「最近一次盤前定案」。掃描沿用狀態只在渲染後加到日期列，`fnLbl` 和捷徑都讀不到。 [場次標籤](/home/user/taiwan-signal/templates/dashboard.html:7577) · [錯誤回退](/home/user/taiwan-signal/templates/dashboard.html:7642)
2. **當天綜合定案失敗時，頁面會宣稱已定案且正式訊號 0 檔。** 讓 12/2 的 08:20 綜合計算拋錯，保留 12/1 已完成的定案，並在 08:55 備援完成前讀取摘要。掃描器的失敗路徑可留下 `slot=0820, found=5, sent=0`，當天沒有定案完成標記。前端僅憑場次認定 `fin`，又因 `final.session` 較舊而使 `flNew=false`，結果頁首顯示「正式訊號 0 檔」，捷徑稱「最近一次盤前定案」。這會把「綜合定案未完成」呈現為零檔定案。 [掃描器失敗路徑](/home/user/taiwan-signal/scanner.py:502) · [場次判定](/home/user/taiwan-signal/app.py:3513) · [頁首與捷徑渲染](/home/user/taiwan-signal/templates/dashboard.html:7594)

### 分支核對

| 分支 | 核對結果 |
|---|---|
| `head`／`fin` | 涵蓋正數、候選大於零但正式零檔、兩者皆零及缺值。跨日有較新定案時，漏斗與頁首各自對應其場次。`flNew=false` 時有上述兩項必修。 |
| `head`／預覽、推定、未知 | 頁首顯示初步候選。明確預覽的漏斗末欄為「未定案」，推定與未知為「未確認」。另有可用定案時，說明和捷徑會標出定案日期。 |
| `universe=0`／`none`／`error` | 分別說明掃描池零檔、尚無掃描紀錄、暫時讀不到。漏斗數字清回 `—`。可用的定案另附日期與檔數。掃描錯誤若有快取，會回到 `head`，觸發第一項必修。 |
| `flNew`／`flStale`／`flErr`／`sameDayFb` | 較新或同日備援的定案有自己的日期與檔數。沿用的備援標為「上一次讀到」。同日備援將 08:20 漏斗末欄標為「未完成」。首次讀取定案失敗會提示暫時讀不到。 |

**可選** · 新增的跨日回歸測試可再斷言漏斗末欄為 `0`，以及頁首的 `2` 明確標為 `12/2 08:55 備援定案（上一次讀到）`，直接鎖定兩組數字的歸屬。 [回歸測試](/home/user/taiwan-signal/tests/test_landing_browser.py:198)

用 Node 執行實際的 `renderSum()` 與 `loadSum()`，以替代 DOM 和摘要回應列舉了 392 組情境。Playwright 測試因唯讀環境無法建立測試暫存目錄，未能執行。