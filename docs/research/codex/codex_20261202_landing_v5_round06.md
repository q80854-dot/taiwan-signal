**結論：不可合併。** 同日 08:55 備援已能更新頁首與摘要，但公開頁仍會給出互相矛盾的定案狀態，且會把沿用的備援說成目前應採用的結果。

### 上輪兩項

1. **同日 08:55 備援被 08:20 漏斗蓋掉：數字優先序已修。** 用 PR 的案例重現，08:20 掃描為 0、08:55 備援為 2，頁首與上方摘要都顯示 2，漏斗保留該批掃描的 0。漏斗標籤仍有下列必修問題。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7572)
2. **定案失敗與無紀錄混用：快取處理已修，畫面仍有缺口。** 定案失敗時會沿用並標示先前讀到的定案。成功回 `final: null` 會清除快取，即使同一回應的 `scan` 失敗也一樣。首次載入若 `final` 讀取失敗且沒有快取，畫面仍與 `final: null` 相同，沒有定案讀取失敗的提示。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7635)

### 必修

- **沿用的同日備援被宣告為目前應採用的結果。** 用 Node 依序餵入同日備援 2 檔，以及下一次 `final: {"error": true}` 搭配同日 08:20 漏斗 `sent: 3`。頁首仍採用快取的 2 檔，說明直接宣告「08:20 掃描的綜合定案沒有完成，正式訊號以 08:55 備援定案為準」。後面雖補上「上一次讀到」，前一句仍把本次無法確認的狀態當成事實。沿用的摘要應以歷史結果呈現，避免替本次定案下結論。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7595)
- **同一張卡片將 08:20 批次同時標成已定案和未完成。** 直接用新增的 `same_day_fallback` 案例即可重現。批次徽章仍是「盤前定案」，漏斗末列仍是「正式訊號 0 檔」，下方卻說該批綜合定案沒有完成，且備援為 2 檔。保留原批次數字時，應同步標明「08:20 掃描／未完成定案」，避免把 0 解讀成正式定案結果。新增測試目前固定了 `sent == "0"`，卻未檢查標籤。 [dashboard.html](/home/user/taiwan-signal/templates/dashboard.html:7586) · [test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:172)

### 可選

- 上輪提到的「無稽核且掃描紀錄讀取失敗」已補上測試。HEAD 在這種情況回 `scan: {"error": true}`。若「回 `none`」是字面要求，這版沒有採用該行為。 [app.py](/home/user/taiwan-signal/app.py:3570) · [test_landing_p1b.py](/home/user/taiwan-signal/tests/test_landing_p1b.py:217)
- 瀏覽器測試宜等待指定回應完成或目標 DOM 出現。目前 `next()` 等到請求發出後固定等 150 ms，執行環境較慢時可能讀到前一幀。 [test_landing_browser.py](/home/user/taiwan-signal/tests/test_landing_browser.py:85)

以 Node 執行了 HEAD 的 `loginWall()` 摘要載入與渲染邏輯，並以模擬 DOM 確認上述顯示結果。`git diff --check` 通過。完整 pytest 因唯讀環境無法建立測試用 SQLite 暫存目錄，未能執行。