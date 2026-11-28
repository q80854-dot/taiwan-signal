**第 15 版規劃與第 11 輪程式目前不宜送使用者核准階段 0。** 第 10 輪列出的具體案例大多已處理，但完整網址形式的 `Location` 仍可能規避停送，暫存本文寫入失敗也可能觸發重試。

### 阻擋核准的問題

1. **完整網址形式的 `Location` 仍在檢查前被正規化。** `head_stop()` 只對 `/` 開頭的相對形式檢查原始字元。完整網址直接交給 `check_url()`，而它先呼叫 `urlsplit()`。例如 `https://www.twse.com.tw/a\tb`（中間是實際 Tab）會被解析成站內的 `/ab`，因此完整的 3xx 回應可被記為成功，下一次 `get` 仍可送出。子程序不跟隨重新導向，實際連線仍固定在白名單主機。應在解析前檢查兩種形式的原值，並補測含 Tab 的完整網址及停送後零新增嘗試。 [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:35) · [URL 檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:87) · [重新導向判定](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:471)

2. **暫存本文寫入失敗可走到可重試分支，且可能遺失已偵測到的封鎖訊號。** 子程序找到封鎖標記後，先寫入並 `flush`，才送 `BLOCK`。若寫入在該區塊落盤前失敗，而 `error.json` 可寫入，主程序會收到 `kind="io", stage="body"`。以 HTTP 200 為例，若已落盤的本文未含標記且沒有 `done.json`，主程序會將它分類為可重試的 `body_incomplete`。這與規劃要求偵測到封鎖標記即停送、讀寫失敗時寫停止紀錄不符。應讓封鎖回報先於本文寫入，並對本機暫存寫入失敗做獨立的停送分類。 [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:39) · [子程序本文處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:157) · [主程序結果分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:547)

### 第 10 輪意見核對

| 項目 | 判定 |
|---|---|
| 舊開機大值遮住本開機 DNS 基準 | **已處理。** 聚合前將大於目前單調時間的值分入 `stale_max`。測試 59 跨 C1、C2、C3 比較 C2 和 C3 的底層解析起點，涵蓋上一輪指出的路徑。 |
| `Location: https://` 被補成站內 | **具體案例已處理。** 測試 58 也覆蓋 `//evil.example/x`。完整網址原值檢查仍有上述缺口。 |
| 布林值與放行時間 | **主要欄位已處理。** `total`、各子額度、`consec_fail` 與節流欄位排除布林值，`last_go` 與 `go_utc` 共用同一個牆鐘採樣。逐筆序號 `n` 仍只比對相等，首筆 `n: true` 會通過，應一併用整數型別驗證。 [帳本驗證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:285) · [放行時間](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:739) |
| 測試 47 的競態 | **已處理。** 替身等解析起點紀錄有內容後才注入 `flush` 失敗。若等候逾時且沒有解析起點，測試的 `rs is not None` 會使斷言失敗。 [測試替身](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:711) · [測試 47](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:792) |

沿正常 CLI 路徑，未發現超出單一核准總額 6 次、各子額度或同一實際請求目標 2 次的路徑，也未發現連往白名單外主機的路徑。上述停送缺口仍可能讓程式在剩餘額度內繼續送出請求。 [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:574) · [子程序連線設定](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:79)

**回報的 139 項全過仍不足以驗收。** 應補上完整 `Location` 原值異常，以及偵測到封鎖標記後暫存寫入失敗的案例，兩者都需斷言下一次執行沒有新增 DNS 或 HTTP 動作。此次只做本機唯讀靜態審查，未執行測試、連網或修改檔案。

F27 程式判定：需修正後再審