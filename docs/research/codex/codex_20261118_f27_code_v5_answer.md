**規劃第 9 版與第 5 輪程式目前不宜送使用者核准階段 0。** 正常 CLI 會在放行前扣除額度，將連線固定在 `https://www.twse.com.tw:443`，且不跟隨重新導向。仍有帳本缺欄可放寬同網址額度、停止紀錄寫入失敗後可恢復送出，以及跨核准節流中斷的路徑。

### 第 4 輪意見核對

| 項目 | 判定 |
|---|---|
| 1. 帳本遺失、核准 ID 重用 | **原案例已處理。** `approve()` 先登記 ID、再寫初始帳本、最後發布核准。有效核准缺帳本時會拒送並嘗試封存。測試 33 覆蓋缺帳本，測試 38 覆蓋舊 ID 再申請，但保留了同名帳本，因此單靠該測試無法證明 ID 登記檔生效。 |
| 2. 執行中核准遭移除或替換 | **部分處理。** 讀到缺檔或內容不同時，會先判定異動再驗證內容。無法解析的紀錄也會拒送並嘗試封存。測試 34 覆蓋刪檔及恢復核准後的拒送。停止紀錄寫入失敗時仍有缺口。 |
| 3. 長篇 HTTP 200 封鎖頁 | **原案例已處理。** 測試 35 涵蓋正文後段的 `Access Denied`。目前掃描的是以 UTF-8 解讀的原始本文，若伺服器仍回傳帶 `Content-Encoding: gzip` 的封鎖頁，程式沒有解碼或拒絕該編碼，完整的 200 回應可能被判為成功。 |
| 4. NET 回報與節流 | **同一核准內已處理。** 子程序在解析器返回後才回報 `NET`，且在解析入口遵守 `not_before_mono`。測試 28 獨立記錄測試解析器入口，涵蓋兩種延遲。解析器回報的非有限值會被拒絕，測試 36 覆蓋 `NaN`。跨核准仍有缺口。 |
| 其他 | **鎖已對齊，flush 驗收仍不完整。** §3.3 已改為 F27 專用 `lock_acquire`。測試 37 的替身不會把 GO 寫入真實管道，只驗證了 GO 未送達時的 `flush()` 例外。 |

### 送核准前須修正

1. **帳本缺少 `target` 仍可通過檢查，使同一網址送出第三次。** `load_ledger()` 核對總數、各類次數和項目數，卻未驗證每筆項目的 `target`。例如兩筆同網址的資料請求已結案，若其中一筆遺失 `target`、其他欄位完好，帳本仍會被接受，下一次 `_gate()` 只算到一次。這條路徑仍受總額度和子額度約束，但突破了 §3.3 的每網址上限。應驗證計次與節流依賴的欄位，並以缺欄帳本驗收封存及零新增請求。 [帳本驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:263) · [同網址檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:503)

2. **重試退避期間發現核准異動，若兩處停止紀錄都寫不成，恢復原核准後仍可續送。** 第一筆失敗已結案並清空全域未結案檔。重試前 `approval_check()` 察覺異動時會呼叫 `trip()`，但忽略其回傳的寫入失敗清單。當次會中止。原核准恢復後，由於沒有停止紀錄或未結案保留，下次仍可放行。應讓這條異常路徑也有可持久化的拒送狀態，並注入兩處停止紀錄都無法寫入的情境驗收。 [核准異動處理](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:237) · [結案與清除保留](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:524) · [重試退避](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:683)

3. **新核准會清空節流基準。** §3.1 要求任兩次放行與底層解析開始都至少相隔 5 秒。頁面與資料子額度用罄後，核准可正常轉成 `consumed`，且不留停止紀錄。隨後建立新核准時，初始帳本的放行及解析時間都是空值，因此新核准的第一筆可能在上一筆結束後不到 5 秒就放行。節流基準應跨核准延續，並以兩個連續核准驗收。 [規劃 §3.1](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:21) · [初始帳本](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:258) · [節流檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:538)

主機白名單方面，正常 CLI 的父程序驗證 HTTPS、主機與埠，正式子程序也固定使用該主機及 443，未見藉 URL 或重新導向連到白名單外的路徑。§3.1 的同主機端點與 `page`／`data` 分類由操作員核對，CLI 接受符合白名單的其他路徑，因此不能以目前測試證明端點範圍由程式強制。 [URL 驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:87) · [正式子程序連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:73) · [CLI 操作範圍](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:4)

**測試尚不足以驗收。** 除上述缺口，應補上可實際交付 GO 後才拋出 `flush()` 例外的案例，確認子程序已退出、額度保留、持久停送且無重試。此情境下請求可能已開始，測試 37 的零請求結果只適用於目前的未交付替身。99 項全過是提報結果。本輪只讀本機檔案，未連網、未修改檔案，也未執行探測或測試。 [測試 37–38](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:614)

F27 程式判定：需修正後再審