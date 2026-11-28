**規劃第 16 版與程式第 12 輪目前不宜送使用者核准階段 0。** 第 11 輪的 Tab 與布林序號問題已修正，封鎖標記也改為先回報再寫入，但暫存寫入失敗仍有路徑會觸發重試。

### 第 11 輪意見核對

| 項目 | 判定 |
|---|---|
| 完整網址形式的 `Location` 在檢查前被 `urlsplit()` 正規化 | **已處理。** CLI 網址與兩種 `Location` 形式都在 URL 解析前檢查字元。測試 60 涵蓋原先的內嵌 Tab。 [網址檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:87) · [重新導向檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:473) |
| 暫存本文寫入失敗可重試，且可能遺失封鎖訊號 | **部分處理。** 子程序在命中標記的讀取區塊先送 `BLOCK`，主程序會停送。一般暫存寫入失敗則仍依賴 `error.json` 成功落盤。 [子程序本文處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:163) |
| 逐筆序號 `n` 可為布林 | **已處理。** 帳本明確拒絕布林，測試 63 驗證 `n=true` 會封存且無新增 HTTP 請求。 [帳本驗證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:303) · [測試 63](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:973) |

### 仍需修正的停送路徑

1. **本文與錯誤紀錄都無法寫入時，仍可重試。** 例如工作目錄所在磁碟空間不足，HTTP 200 已透過管道交付標頭，接著 `body.part` 寫入或 `flush()` 失敗，寫 `error.json` 也失敗。子程序吞掉後者並正常退出。主程序收到有效標頭，卻沒有 `done.json` 或 `local_write` 記錄，於是判為可重試的 `body_incomplete`。此外，`body.part` 關檔若拋出 `OSError`，目前也會落入一般 `io` 分支。應把本機寫入失敗經管道交付，並涵蓋開檔、寫入、flush 與關檔。 [子程序錯誤處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:163) · [主程序分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:549) · [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:35)
2. **已交付標頭後，`head.json` 寫入失敗也可重試。** 子程序先送 `HEAD`，再寫 `head.json`。若寫入失敗，子程序回報一般 `io`、階段為 `deliver_head`。監看器已有有效標頭，分類器也未把這個本機錯誤視為停送。對一般 HTTP 200，結果同樣是可重試的 `body_incomplete`，與規劃 §3.3 的讀寫失敗停送規則不符。 [子程序標頭處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:153) · [主程序分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:549) · [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:39)

依正常 CLI 路徑，未發現突破總額度 6 次、各子額度或同一實際請求目標 2 次的路徑。每次都在送出 `GO` 前扣額並寫入保留，重試也重新過閘。未發現把請求送往白名單外的路徑，子程序固定連向 `www.twse.com.tw:443`，且不跟隨重新導向。上述缺陷會在**仍有額度時**送出原應停送的請求。 [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:589) · [放行流程](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:715) · [固定連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:86)

**回報的 147 項全過仍不足以驗收。** 測試 62 注入本文寫入失敗，但保留了 `error.json` 成功寫入的路徑。應補測本文與 `error.json` 同時寫入失敗、本文關檔失敗，以及有效 `HEAD` 已交付後 `head.json` 寫入失敗。各情境都應驗證本次不重試，下一次執行新增 DNS 與 HTTP 請求均為零。目前的「下次零請求」共用檢查只比對假伺服器的 HTTP 命中數。此次僅做本機唯讀審查，未連網、未修改檔案，也未執行測試。 [測試 62](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:966) · [共用拒送檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:171)

F27 程式判定：需修正後再審