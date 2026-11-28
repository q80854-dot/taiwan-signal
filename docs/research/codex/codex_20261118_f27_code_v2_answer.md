第 2 輪有實質改善，但仍有可重現的漏停與放行缺口，67 項測試不足以驗收。本輪只讀取本機檔案，未修改檔案、未連網，也未執行探測或測試。67 項全過採用你提供的結果。

## 阻擋驗收的發現

1. **高｜核准換成另一個有效 ID 時，舊保留仍可放行。** `attempt_once()` 先用核准 A 扣額並寫入保留，節流後呼叫 `load_approval()`，卻丟棄回傳值。若等待期間核准檔被換成同資料根、同計畫的有效核准 B，檢查會通過，該次仍以 A 的保留送出。若回應觸發停送，`_finish_entry()` 還會用舊的 A 覆寫核准檔。放行前應確認核准仍是原先扣額的有效紀錄，核准更新也應與請求鎖協調。 [放行前重查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:395) · [停送結案](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:380)

2. **高｜已收到的停送標頭若未能落盤或讀取，可能被當成可重試錯誤。** 例如收到 403 後，子程序寫入 `head.json` 失敗，會落入一般 I/O 例外。主程序若讀不到標頭，`_classify()` 會把它判成可重試；`_read_head()` 也會把讀取或解析失敗當成沒有標頭。這會讓原本應立即停送的回應後面再發一次請求。規劃指定用管道即時交付標頭；實作至少要能區分「尚未收到標頭」與「標頭交付失敗」，後者應封存停送。 [子程序標頭發布](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:92) · [主程序標頭讀取](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:272) · [規劃 §3.1](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:22)

3. **高｜總額度與每個請求的嘗試上限仍有兩個缺口。** 正常 CLI 在同一核准下會先扣總額及子額度，未見第 7 次透過該帳本放行的路徑。但同一資料 URL 若首次 5xx、重試成功，操作者可再次用 `get data` 提交該 URL，程式只查類別餘額，因此可以出現第 3 次嘗試，超出 §3.3 的同一請求上限。正式子程序也仍可單獨接收 `GO` 並連線到固定 TWSE 主機，該入口不查核准、額度或停止紀錄。這條直接呼叫路徑仍受固定 HTTPS 主機與埠限制。 [額度檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:345) · [子程序入口](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:116) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:34)

4. **中｜五秒節流及硬期限尚未依規劃保證。** 節流用牆鐘計算上一個 `GO` 的間隔，時鐘向前校正會縮短實際間隔；子程序在 `GO` 後才載入模組、讀設定並開始 DNS，兩次 `GO` 間隔也無法直接證明兩次 DNS 開始相隔五秒。`_monitor()` 雖在迴圈頂端取時間，卻先讀標頭並處理退出，確認退出後直接返回；標頭 I/O 若跨過期限，未重新取時就可能接受晚於期限的退出。 [節流及放行](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:420) · [期限監看](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:291)

## 第 1 輪逐項核對

| 項次 | 判定 |
|---|---|
| 1．核准與重試 | **部分處理。** 末筆原始額度可先重試再結案，七天比較及等待中到期拒送已修正。仍須處理等待中換核准，以及重查遇到 `Unknown` 時目前只記 `not_released`、未寫停止紀錄的分支。 |
| 2．資料根與帳本 | **主要問題已處理。** 換 `TS_DATA` 不會重置固定控制目錄的帳本或繞過全域未結案，核准也綁定資料根。總數、分項、明細與上限已有交叉核對。規劃 §3.3 仍把帳本與全域未結案寫在 `TS_DATA` 下，須與實作及核准範圍同步。 |
| 3．標頭與阻擋頁 | **部分處理。** 退出後補讀標頭修正了原競態，強標記與標題檢查涵蓋各狀態及部分本文。長頁正文若只有一般阻擋標記，仍會被 1,500 字元條件略過；標頭交付失敗也仍可漏停。 |
| 4．白名單 | **主機限制已處理。** 正常 CLI 與正式子程序均限制 HTTPS、`www.twse.com.tw:443`，正式子程序忽略 `job.json` 的主機、埠與測試設定，且不跟隨重新導向。未見送往白名單外主機的正常 CLI 路徑。同主機的資源範圍仍靠人工選址，直接子程序入口的額度與停送缺口如上。 |
| 5．節流、期限及失敗復原 | **部分處理。** Job handle 已在 `finally` 關閉，PID 查詢未知仍會封存，正常結案達總額會寫 `quota_exhausted`。節流與期限仍有上述缺口。另有鎖檔開啟、工作目錄建立或子程序啟動失敗直接拋例外的路徑，未依 §3.3 寫停止紀錄；若最後一筆保留在放行前以 `not_released` 結案，後續額滿檢查也只拒送。 |
| 6．完整性及存證 | **主要問題已處理。** 一般 `Content-Length` 短讀會失敗，本文讀取有上限加一的探測位元組，TLS 改在送請求前記錄，gzip 原子發布，目錄與時間欄位也已調整。規劃寫的是對端憑證鏈，目前只記葉憑證，仍需對齊。 |

## 測試驗收

現有測試已覆蓋三種逾時、兩種主程序崩潰位置、兩處停止檔分別寫入失敗、快速停送訊號、部分本文、短讀及本機 TLS 正反例。再審前應補上以下端到端驗收。 [現有測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:201)

- 節流中換成另一個有效核准、收到 403 後注入標頭發布或讀取失敗，以及同一 URL 成功重試後再次提交。直接核對 DNS 與 HTTP 次數、核准檔內容及下次執行是否拒送。
- 注入牆鐘跳動與跨截止點的標頭處理延遲，用未四捨五入的單調時間檢查退出確認。現有節流測試比的是 `go_utc`，期限測試比的是已取到毫秒的 `elapsed_s`。
- 從真實放行後的崩潰產生未結案保留，再換核准 B 驗證全域封存。現有跨 ID 測試預置狀態，真實崩潰測試則沿用原核准。正式入口測試也應分開驗證「只有測試設定」和「只有替身子程序」，目前同一案例同時帶兩者。
- 走完整六筆額度並驗證第六筆寫出兩處 `quota_exhausted`、下一次零 DNS／零 HTTP，再覆蓋最後一筆保留未放行的結案路徑。 [現有核准與入口測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:275)

F27 程式判定：需修正後再審