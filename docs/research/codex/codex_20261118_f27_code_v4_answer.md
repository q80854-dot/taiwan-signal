**第 8 版與第 4 輪程式目前不宜送使用者核准階段 0。** 正常帳本下，總額度 6 次、各子額度及同一請求目標最多 2 次都在放行前檢查。正常 CLI 也將連線限於 `https://www.twse.com.tw:443`，且不跟隨重新導向。仍有帳本遺失後重置額度、核准異常未封存，以及封鎖回應未停送的路徑。

本輪只讀本機檔案，未連網、未修改檔案，也未執行探測或測試。91 項全過是提報結果，本輪驗收判斷來自程式與測試原始碼。

### 第 3 輪意見核對

| 項目 | 判定 |
|---|---|
| 1. 核准重查、重試綁定、`consumed` 覆寫 | **部分處理。** 放行前改為單次載入，正常核准寫入同鎖序列化。有效核准 B 取代 A 時，重試會停送。但核准缺檔或被換成無效紀錄時，部分路徑會在比對前退出，省略停止紀錄。 |
| 2. 等價網址分開計次 | **已處理上一輪案例。** 帳本以實際送出的路徑與查詢計次，明寫 `:443` 和省略埠共用額度。主機白名單由父、子程序分別限制。同主機的端點及 `page`／`data` 分類仍由操作員依規劃核對。 |
| 3. 管道讀取故障、無效 HEAD | **主要路徑已處理。** 乾淨 EOF 與讀取例外已分開，`HEAD null` 和管道靜默但留有回應證據時會停送。`NET` 仍接受 `NaN` 和無限值，測試 27 也未注入父程序的管道讀取例外。 |
| 4. NET 時點、節流、GO 寫入 | **部分處理。** 長節流移到建立子程序前，GO 寫入例外有中止分支。`NET` 已移到解析包裝器入口，但在呼叫底層解析器前仍有管道輸出與檔案 I/O。測試 28 量到的是同一個 `NET` 回報點，無法驗證底層解析開始的間隔。 |
| 其他 | **階段結束規則已對齊。** 頁面與資料子額度用罄且無待重試時結束。停止檔查詢異常已納入停送測試，TLS 正例已比對葉憑證與 CA 的預期 SHA-256，節流後核准逾期的拒送也有測試。規劃仍寫 `locks.held`，實作已使用 F27 專用鎖。 |

### 送核准前須修正

1. **帳本遺失可使同一核准重新取得額度。** 每筆正常結案後，全域 `inflight.json` 會清空。若此時仍有效的核准所對應的帳本遺失，`load_ledger()` 會把缺檔當作首次執行，將總額度、子額度、每目標次數及節流歷史全部歸零。輸出資料夾名稱隨時間變動，既有原始檔也無法可靠阻擋下一次放行。應在核准建立時持久化初始帳本，並對有效核准缺帳本封存停送。另，`approve()` 只比對目前核准檔的 ID，因此 A、B 結束後可再次核發 A，違反 §3.3 的 ID 不可重複。 [帳本載入](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:223) · [結案](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:495) · [核准寫入](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:675)

2. **執行中核准異動仍可能只拒送當次，未留下停止紀錄。** `_gate()` 在比對 `bound` 前先呼叫 `load_approval()`。若 A 在重試退避中被移除，或被換成狀態無效的紀錄，`load_approval()` 會直接拋出 `Stop`，跳過 `approval_changed_during_run`。`get()` 結尾也有同樣的順序。此時上一筆可能已結案，後續恢復有效紀錄即可繼續送。應以同一次讀取區分紀錄異動與原紀錄自然逾期，並在異動時封存。 [核准載入](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:195) · [重試檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:456) · [結尾檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:659)

3. **長篇 HTTP 200 封鎖頁可被判成功。** §3.3 要求回應含封鎖頁標記即停送。實作對可見文字達 1,500 字元的 2xx 回應，若 `Access Denied` 等一般標記只出現在正文，且沒有命中標題或強標記，就會將完整回應判成 `ok` 並清零連續失敗。應讓偵測條件與規劃一致，並以長篇 200 封鎖頁驗證停送。 [封鎖頁判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:289) · [結果分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:413) · [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:30)

4. **節流驗收尚未證明底層解析的實際起點。** 子程序送出 `NET` 後，還會開啟並寫入 `dns_calls.log`，才呼叫底層解析器。若第一筆在這段延遲，父程序仍以較早的回報時間計算下一次放行。應把解析前的額外 I/O 移出這個間隙，並在測試替身的底層解析入口獨立記時，再注入回報後的延遲驗證。 [子程序解析包裝器](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:105) · [測試 28](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:503)

現有測試足以確認多項上一輪回歸案例，仍不足以驗收。除上述情境，測試 30 只覆蓋 `write()` 在交付前失敗，應另外覆蓋 `flush()` 失敗且交付狀態不明的情況，確認確實停送且不重試。規劃 §14 第 20 項可保留已對齊的階段結束規則，核准工具及執行中綁定則應待修正後一併複驗。 [測試 27–32](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:496) · [規劃 §14 第 20 項](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:162)

F27 程式判定：需修正後再審