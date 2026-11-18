**第 13 輪的 DNS 寫入問題已修正，停止紀錄與存證的順序只修正了部分路徑。第 18 版規劃與第 14 輪程式目前需修正後再審，暫不可送使用者核准階段 0。**

### 第 13 輪意見的處理

1. **DNS 紀錄寫入失敗會停送。** `dns_calls.log` 的開檔、寫入及關檔都在 `_local()` 的保護範圍內。`OSError` 會在呼叫底層解析器前轉成 `LocalWriteError`，子程序回報 `ERR local_write`，主程序判定 `local_write_failed` 並禁止重試。規劃 §3.3 與對照表第 30 項也已納入此要求。 [子程序](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:128) · [主程序分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:564) · [規劃第 30 項](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:165)
2. **403 後 gzip 寫入失敗的案例已修正。** `_classify()` 正常返回 `http_403` 時，主程序會先寫停止紀錄。gzip 或嘗試紀錄寫入失敗時，當次保留 `http_403`，且 `in_flight` 不結案。但下列路徑仍違反 §3.3 的結案順序或停送要求。 [主程序結案流程](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:776) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:43)

### 送核准前需修正

- **已判定 403 等停送原因後，讀取暫存檔失敗仍可使當次漏寫停止紀錄。** `_monitor()` 已從標頭判定 `http_403`，但 `_classify()` 先讀 `body.part`、`done.json` 和 `error.json`，之後才處理傳入的 `stop`。例如 `body.part` 開檔失敗，例外會在 `trip()` 及存證的 `try` 區段之前離開。`in_flight` 仍會擋住下次請求，但當次沒有寫下已知的 `http_403`。此外，總額度用罄及連續兩次失敗也在存證後才計算，因此存證失敗時會記成 `record_write_failed`。應把已知停止原因的持久化移到可能失敗的暫存檔讀取或存證之前，並讓讀檔異常走同一套封存處理。 [標頭判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:506) · [分類前讀檔](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:551) · [額度與連敗判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:805)
- **一般網路錯誤後，`error.json` 寫入失敗仍可觸發重試。** 例如底層解析器先拋出 `OSError`，子程序送出 `ERR io`，接著寫 `error.json` 失敗。該寫入例外被吞掉，主程序在沒有標頭時判定為可重試的 `io_error`，額度允許就會再啟動一次嘗試。這違反規劃對本機紀錄寫入失敗的停送要求。若以第二則管道訊息回報 `ERR local_write`，主程序也須調整目前只取第一則 `ERR` 的邏輯。 [子程序錯誤處理](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:221) · [主程序分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:553)
- **第一次寫停止紀錄失敗後，程式仍可能在同一次執行中結案。** 分類後第一次 `trip()` 的回傳值未檢查。若其中一處暫時寫不成，存證成功後，`_finish_entry()` 會再呼叫 `trip()`。第二次成功就會將該筆改為 `closed` 並移除 `in_flight`。備援封存項或執行標記仍可阻止下次送出，但該筆已違反 §3.3「任一處寫入失敗即保留未結案」的要求。應以第一次寫入的結果決定是否可結案。 [第一次寫入](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:776) · [結案時再次寫入](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:642) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:44)

### 額度、白名單與驗收

- **額度及主機白名單：** 在正常 CLI 路徑中，未發現超過總額度 6 次、各子額度或同一實際請求目標 2 次上限的路徑。首次嘗試和重試都經過額度檢查，並在 `GO` 前寫入帳本及全域保留。也未發現送往白名單外主機的路徑。主程序檢查 URL，正式子程序固定連線 `www.twse.com.tw:443`，且不跟隨重新導向。上述 `ERR io` 問題會造成**額度內本應禁止的重試**。 [額度檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:590) · [放行前扣額](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:726) · [正式連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:85)
- **測試 65、66 有覆蓋指定案例，仍不足以驗收。** 測試 65 覆蓋三個指定分支，並以 HTTP 次數和工作目錄數驗證下次在建立工作目錄前就拒送。DNS 案可再直接斷言當次底層解析未開始、HTTP 次數未增加，現有替身已有 `resolver_start.log` 可供核對。測試 66 驗證 gzip 失敗後的最終狀態，但即使只在 gzip 例外處理中補寫停止紀錄，測試也會通過。應讓故障注入當下就檢查 `http_403` 已落盤，並補測暫存檔讀取失敗、`ERR io` 後 `error.json` 寫入失敗，以及第一次停止紀錄寫入失敗後該筆仍未結案。161 項全過採用你提供的結果，本次依唯讀限制未重跑。 [拒送檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:179) · [測試 65、66](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1000) · [解析器觀測點](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_testchild.py:77)

F27 程式判定：需修正後再審