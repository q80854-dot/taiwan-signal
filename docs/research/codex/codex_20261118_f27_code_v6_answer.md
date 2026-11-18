**規劃第 10 版與程式第 6 輪目前都需要修正，尚不宜送使用者核准階段 0。** 正常 CLI 流程會先持久化扣額再放行，並將連線固定在 `https://www.twse.com.tw:443`。本輪發現兩條可能在應停送後恢復請求的路徑，以及跨核准節流和立即停止的缺口。

### 第 5 輪意見核對

| 項目 | 判定 |
|---|---|
| 帳本缺 `target` | 原案例已處理。逐筆比對 URL 正規化後的請求目標，測試 39 驗證缺欄位即停送。整體帳本驗證仍有缺口。 |
| 兩處停止紀錄寫入失敗 | 測試 40 的案例已處理，前提是全域 `seal` 寫入成功。第三處也失敗時仍可能續送。 |
| 節流跨核准 | 完整帳本的正常路徑已處理。測試 41 直接比較底層解析開始時間。歷史帳本缺失或節流值無效時仍可能放行。 |
| gzip 封鎖頁 | 已處理。子程序要求 `identity`，主程序收到 `Content-Encoding: gzip` 即停送，測試 42 有覆蓋。 |
| GO 交付後 `flush()` 失敗、ID 登記、輸出目錄 | 測試 43 已覆蓋 GO 寫入管道後才回報失敗，驗證保留扣額、終止子程序、無重試及下一次拒送。它允許伺服器收到 0 次，因此未證明請求已開始時的節流基準會保留。測試 38 已驗證同名舊帳本刪除後，原 ID 仍因登記而拒絕重用。輸出目錄已加入核准 ID。 |

### 核准前需要修正

1. **重試退避期間，三處停止狀態都寫不成時，恢復核准後仍可續送。** 首次可重試失敗已結案並移除全域保留。退避期間若核准檔被移除，`approval_check()` 呼叫 `trip()`。若兩處停止紀錄和 `inflight.json` 都寫入失敗，當次會停止，但沒有留下可供下一次判定的狀態。原核准與寫入能力恢復後，下一次仍可放行。應在首次放行前持久化本次執行的未結案狀態，涵蓋退避和最後核准確認，確定安全結案後再清除。另有一條同類路徑，`_consume()` 發現核准異動時呼叫 `trip()` 後直接返回，`_finish_entry()` 仍可能清除保留，且沿用異動前的停止原因。應讓這條路徑也保留未結案狀態。 [退避與重試](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:727) · [停止紀錄](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:148) · [結案](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:556)

2. **節流歷史無法確認時，仍可能在 5 秒內再次放行與解析。** `pace_history()` 只掃描現存檔案，未核對已登記的核准，也會略過缺欄位、非數字和非有限值。若 N1 是最近一次請求的唯一節流來源，在建立 N2 前遺失其帳本，N2 可從空基準開始。此外，`load_ledger()` 未驗證牆鐘欄位 `last_go`，`reserved_utc` 也只驗證真值。應區分合法初始值與無法確認的歷史，後者須封存停送。GO 可能已交付但 `flush()` 失敗時，也應持久化保守的節流基準。目前該分支在更新 `last_go`、`last_net_mono` 前結案，經使用者解除封存後仍可能失去這次請求的基準。 [帳本與歷史](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:273) · [GO 與節流更新](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:665)

3. **§3.3 的封鎖頁標記未在收到時觸發停止。** 標頭規則會即時終止子程序，本文標記則要等 `_monitor()` 返回才掃描。HTTP 200 的本文若一開始就送出 `Access Denied`，隨後持續慢速傳輸，子程序仍會繼續讀取，直到結束或被逾時機制終止。這條路徑可在結案時阻止重試，但未達規劃的立即停止要求。應在讀取本文時檢查標記，並涵蓋跨讀取區塊的標記。 [標頭監控](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:440) · [本文判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:487) · [§3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:35)

在控制狀態完整的正常 CLI 路徑中，未發現超出總額度、各子額度或同一請求目標上限的路徑，也未發現連往白名單外主機的路徑。子程序固定主機和埠，且不跟隨重新導向。同主機端點與 `page`／`data` 分類仍由操作者逐筆核對，符合本輪說明。規劃的 §3.4 另需把輸出目錄更新為 `probe_<UTC>_<核准ID>`。本機文件的第 22 項位於 §10，未見提問所指的 §14。 [額度檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:514) · [固定連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:73) · [§3.4](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:47) · [第 22 項](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:163)

**目前測試不足以驗收。** 應補上三處寫入皆失敗後恢復原核准仍為 0 請求、結案時核准異動且不得清除保留、歷史帳本缺失或節流欄位無效時拒送、GO 已進入解析後才注入 `flush()` 失敗並驗證節流持久化，以及 HTTP 200 慢本文含封鎖標記時在逾時前終止。106 項全過是本輪提供的執行結果。本次僅靜態審查本機檔案，未重跑測試、未連網、未修改檔案。 [測試 39–43](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:643)

F27 程式判定：需修正後再審