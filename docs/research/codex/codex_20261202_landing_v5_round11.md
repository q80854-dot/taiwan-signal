**結論：不可合併。** 上輪第一項已修正。第二項只修到新增測試涵蓋的例行定案路徑，備援定案與部分失敗路徑仍會顯示誤導文字。

### 必修

1. **整筆更新失敗後，舊定案仍被稱為「最近一次」。** 先成功載入 12/2 的 08:55 備援定案 2 檔，再回 HTTP 500。頁首與短摘要會標「上一次讀到」，漏斗說明卻仍稱「最近一次盤前定案（12/2，08:55 備援定案）」。另一條雙載入路徑是先回 `scan: {none: true}`，再回 HTTP 500，頁面仍無條件顯示「尚無掃描紀錄」，也沒有顯示更新失敗。兩條路徑都應將畫面上的舊資訊標為上次讀取結果。現有 HTTP 500 測試使用同日例行定案，沒有走到 `flTxt` 輸出定案檔數的分支。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7587) · [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7662) · [test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:232)
2. **掃描讀取失敗時，沿用的定案狀態與本次讀到的備援結果互相矛盾。** 第一次載入 12/2 的 08:20 漏斗，`final_confirmed: false`、初步候選 5 檔。第二次回 `scan: {error: true}`，但 `final` 成功回傳同日備援 2 檔。頁首仍寫「綜合定案尚未完成」，下方卻顯示同日備援已有 2 檔正式訊號。`fnSess` 受舊漏斗的 `fin` 限制，導致 `sameDayFb` 無法辨識同日備援。應以掃描日期比對同日備援，並在頁首清楚區分 08:20 掃描未完成與 08:55 備援已定案。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7578) · [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7606)

### 驗證

- **上輪第一項已修正。** 後端的 `final`、`fallback_*`、缺紀錄和讀取失敗分別得到 `true`、`"fallback"`、`false`、`null`。同日備援摘要讀取失敗時，頁首顯示「本批初步候選 5 檔」，漏斗標「未完成」。同日備援摘要成功回傳 2 檔時，頁首顯示正式訊號 2 檔。 [app.py](/home/user/taiwan-signal/app.py:3584)
- **Node 列舉已完成。** 直接執行 PR 的 `renderSum` 和 `loadSum`，以模擬 DOM 與 `fetch` 跑了 **55,536 組渲染、8,649 組雙次載入**，涵蓋四態、缺欄位、HTTP 500、網路及 JSON 失敗。缺 `final_confirmed` 時仍走舊版相容分支，搭配 `final` 讀取失敗可重現正式訊號 0 檔。這版後端對判定為 08:20 的批次會填入該欄位，因此未把這個相容分支另列必修。
- **Python 測試套件受環境限制。** 唯讀環境無法建立 pytest 所需的暫存目錄。另以替身直接執行後端函式，驗證四態與未知 `mode` 的回傳型別和值。`git diff --check` 通過。

**可選**　同日備援已有 2 檔且 `found: 5` 可顯示時，若原漏斗缺 `sent`，說明仍會把候選數一起寫成「暫未確認」。可依欄位分別描述，讓說明與已顯示的數字一致。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7609)