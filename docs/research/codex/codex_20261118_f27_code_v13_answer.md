**第 12 輪指出的三條失敗路徑已修正。第 17 版與第 13 輪程式仍需修正後再審。** 目前有一條本機寫入失敗會觸發重試，另有結案寫入失敗未依規劃寫出停止紀錄的路徑。

### 需修正

1. **DNS 紀錄寫入失敗會觸發重試。** 子程序在呼叫底層解析器前直接開啟並寫入 `dns_calls.log`，這段沒有把開檔、寫入或關檔的 `OSError` 轉成 `LocalWriteError`。因此子程序會送出 `ERR io`，主程序因未取得標頭而判為可重試的 `io_error`。若重試時磁碟已恢復，第二次嘗試便會進行 DNS 並可送出 HTTP。這仍受額度限制，但違反第 17 版對照表第 29 項「所有本機紀錄寫入失敗停送」的要求。 [DNS 紀錄](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:128) · [錯誤回報](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:219) · [重試判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:577)

2. **主程序的結案 I/O 失敗會跳過當次停送紀錄。** 主程序先寫 `req_<n>.bin.gz` 和 `req_<n>.json`，之後才呼叫 `_finish_entry()` 寫停止紀錄。例如已收到 HTTP 403，但 gzip 的 `fsync()` 失敗，例外會直接離開，原本已知的 `http_403` 不會寫入停止紀錄。全域 `in_flight` 仍會保留，所以下次會先封存拒送。這條路徑目前有跨次執行的保護，但未達 §3.3 要求的當次停止紀錄。 [結案輸出](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:776) · [停止紀錄](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:642) · [下次拒送](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:590)

### 第 12 輪與驗收

- **第 12 輪各點已處理。** 本文與 `error.json` 同時寫不成、本文關檔失敗、`HEAD` 已交付後 `head.json` 寫入失敗，都有 `ERR local_write` 停送路徑。測試 64 逐一覆蓋，後續拒送檢查也同時比對 HTTP 次數與工作目錄數。以目前先建工作目錄、再啟動子程序的順序，這能檢查下次拒送是否發生在啟動子程序之前。 [子程序回報](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:198) · [測試 64](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:989) · [拒送檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:179)
- **未發現正常 CLI 路徑可超出核准的 6 次總額度、各子額度或同一請求目標 2 次上限，也未發現可對白名單外主機送出請求的路徑。** 初次與重試都經額度檢查，在放行前持久化保留。子程序固定連 `www.twse.com.tw:443`，且不跟隨重新導向。 [額度檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:590) · [放行順序](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:726) · [固定連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:85)
- **153 項全過仍不足以驗收第 17 版。** 本次依要求只做本機唯讀靜態審查，未重跑測試。除上述兩條失敗路徑外，還應直接驗證兩個新增管道分支：已交付有效 `HEAD` 後自行退出但未送 `DONE` 或 `ERR`，以及送出 `DONE` 卻缺少 `done.json`。各案例應確認當次不重試、停止原因正確、下次拒送且無 DNS 或 HTTP。 [管道結果判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:551) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:35)

F27 程式判定：需修正後再審