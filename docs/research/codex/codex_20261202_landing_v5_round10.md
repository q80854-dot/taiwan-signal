**結論：不可合併。** `7632df1..9e2aa4a` 修正了上一輪的兩個原始案例，但整筆重整失敗仍會留下誤導文字，08:55 備援完成後也能重現錯誤的正式訊號數。

### 上輪兩項

- **沿用舊漏斗，部分修好。** HTTP 200 回傳 `scan.error` 時，`loadSum` 會設 `_scanStale`。Node 確認舊定案說明改用場次日期，捷徑改成「上一次讀到的盤前定案」。整筆請求失敗仍有漏網分支。
- **08:20 失敗且沒有 `consensus_done`，已修好。** 缺標記時 `final_confirmed=false`，頁首顯示初步候選，漏斗標「尚未完成」。讀取失敗時 `final_confirmed=null`，漏斗標「未確認」。兩條分支都沒有把原始 `sent=0` 顯示為正式訊號 0 檔。

### 必修

1. **08:55 備援完成後，定案摘要讀取失敗會把正式訊號誤報為 0 檔。** 先載入 12/2 的 08:20 失敗掃描（`found=5`、`sent=0`），定案摘要是 12/1 的 3 檔。接著讓 12/2 備援完成 2 檔，掃描區塊成功讀到同日 `consensus_done`，但獨立的 `final` 查詢回 `error`。後端只看讀取狀態，把備援標記也轉成 `final_confirmed=true`。Node 重現頁首「正式訊號 0」、捷徑「最近一次盤前定案：正式訊號 0 檔」，說明還稱「本次盤前定案」。`final_confirmed` 應確認 **08:20 這批**是否完成，備援結果應取自備援摘要。 [app.py](/home/user/taiwan-signal/app.py:3584) · [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7569)
2. **整筆摘要重整失敗時，舊漏斗仍稱「本次」和「最近一次」。** 先成功載入有日期的 0 檔定案，再讓下一次請求回 HTTP 500。`loadSum` 的 `catch` 在已有 `_good` 時直接返回。Node 確認畫面原封保留「本次盤前定案」和「最近一次盤前定案：正式訊號 0 檔」，也沒有顯示更新失敗。保留舊數字時仍須標出資料日期和沿用狀態。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7658)

### 可選

- 首載和下一次都回 `scan.error` 時，日期列會說「這是上一次讀到的結果」，即使歷次都只有錯誤狀態。可保留「掃描摘要暫時讀不到」即可。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7651)

Node 直接執行兩版 `loginWall()` 內的函式，以模擬 DOM 和 `fetch` 列舉 **98,496 組 `renderSum` 輸入**及 **3,025 組 `loadSum` 雙次載入**，涵蓋 `final_confirmed` 三態與欄位缺省、`_scanStale`、缺值、同日備援、整筆失敗、併發去重及頁面移除。新增測試涵蓋上一輪的原始案例與 API 三態。唯讀環境無法建立 `conftest.py` 所需的暫存資料庫，pytest 與 Playwright 未能跑完。另以 stub 執行 API 函式，確認一般定案和備援標記目前都回 `true`。