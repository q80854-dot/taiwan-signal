第 6 版規劃 §3 尚未全部落實，現有 42 項測試也不足以驗收。一般 `get` 路徑會檢查 HTTPS 主機與連接埠，且子程序不跟隨重新導向。主要風險是重試可以繼續使用已失效的核准、跨資料根目錄可以重置額度，以及部分停送訊號會漏判。本輪僅做本機靜態審查，未連網、未修改檔案、未執行探測或測試。

### 第 1 輪審查發現

1. **高｜重試可能在核准已消耗或過期後發出。** 最後一個 `page` 或 `data` 額度若以可重試失敗結束，`attempt_once()` 會因兩類原始額度都已滿而把核准寫成 `consumed`，但 `get()` 仍可能在等 10 秒後送出重試。重試只檢查剩餘額度與連續失敗數。首次請求也可能在節流等待期間過期。此外，`.days > 7` 會接受超過七天但未滿八天的效期。每次放行前應重新確認核准和停送狀態，並明確處理最後一個原始名額仍可重試時的結案順序。[核准檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:135) · [結案與重試](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:333)

2. **高｜同一核准可因 `TS_DATA` 改變而重置額度與全域未結案檢查。** 核准與鎖在固定目錄，帳本和 `inflight.json` 卻跟著 `TS_DATA`。核准仍為 `active` 時，換到空的資料根目錄就會讀到空帳本和空的未結案清單，也可能漏掉舊目錄裡因崩潰留下的保留。另有兩個失敗開放的情形，`exists()` 會把部分無法查詢的狀態當成不存在，帳本也未核對計數與分項、明細是否一致。應固定控制狀態的位置或將核准綁定資料根目錄，並對無法確認或互相矛盾的狀態封存停送。[路徑配置](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:32) · [狀態讀取](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:125)

3. **高｜回應標頭與阻擋頁有漏停路徑。** `_monitor()` 先查 `head.json`，再查子程序是否已退出。若子程序在兩步之間發布標頭並退出，主程序會帶著 `head=None` 返回，把原可立即停送的 403、429 或白名單外重新導向當成可重試的 I/O 錯誤。應在確認退出後補讀標頭並套用停送規則。阻擋頁目前只在完整 2xx 回應上檢查，已收到的部分本文、其他狀態碼，以及可見文字超過 1,500 字元而只含一般標記的頁面，都可能漏停。[標頭監看](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:230) · [回應分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:263)

4. **高｜正常 CLI 的主機白名單有效，但子程序本身可繞過控制。** `f27_child.py` 接受 stdin 的 `GO` 後，直接採用可寫 `job.json` 的主機與測試連線設定。直接啟動子程序或在放行前改動該檔，可使連線脫離核准、帳本與固定主機限制。正式子程序應獨立強制 HTTPS、固定主機與 443，並把假伺服器連線能力移出正式執行路徑。CLI 也只依呼叫者指定的 `page`／`data` 分類，無法約束同主機上的其他資源或規劃所列的互斥資料選項。目前逐一人工選 URL 的流程仍須負責這部分範圍控制。[CLI 檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:349) · [子程序連線設定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:31)

5. **中｜期限、節流與失敗復原仍有缺口。** 五秒間隔以寫入保留前的 wall clock 時間計算，前一次保留寫入若較慢，實際兩次放行可相隔不到五秒。期限監看在確認退出後才判斷是否已到截止時間，也未在標頭讀取後重新取時。`Job` 沒有明確關閉 handle，`get()` 因例外返回但宿主仍活著時，不能依賴 `KILL_ON_JOB_CLOSE` 清理。另有幾條鎖、核准解析或寫檔失敗路徑直接拋例外，未按規劃立即寫停送紀錄。未結案保留可擋住部分後續執行，但 `pid_alive()` 也會把 Windows 查詢失敗當成已退出。總額用盡時會消耗核准，卻未寫規劃列出的兩份停送紀錄。[PID 查詢](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:105) · [Job Object](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:173) · [計時與結案](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:288)

6. **中｜本文完整性與 §3.4 存證不足。** `read1()` 回傳空值即寫入 `done.json`，未核對已知的 `Content-Length` 是否讀足，提早斷線的 2xx 可能被當成完整成功並歸零連續失敗數。每次先讀最多 65,536 bytes 再截斷，實際讀取可超過規劃上限。TLS 資料在 `getresponse()` 後才從 `conn.sock` 擷取，遇到關閉式回應時可能已失去 socket，因而留下空的 TLS 欄位。gzip 直接寫最終檔名，目錄採 `probe_<approval_id>`，記錄的開始時間也早於實際放行。規劃中的人工探測報告應在獲准執行並取得資料後驗收。[本文與 TLS 擷取](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:62) · [原樣保存](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:319)

### 測試驗收

現有案例有覆蓋三種 deadline 情境與四項附加驗收，但 deadline 案例接受超出設定 0.3 秒，且只查第一次嘗試的子程序。跨 ID 案例靠手寫 `inflight.json`，正式入口停用測試設定則只查原始碼字串。假伺服器一律使用明文 HTTP，因此無法驗證憑證錯誤停送、主機名稱驗證或 TLS 存證。[測試設定](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:67) · [期限與跨 ID 測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:160) · [正式入口檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:262)

再審至少應補上末筆額度失敗與等待中核准到期、同一核准切換資料根目錄、快速 403／429 與站外 3xx、含標記的部分本文、短於 `Content-Length` 的回應、本機 TLS 正反例，以及兩處停送檔分別寫入失敗的案例。對拒送與停送案例，應直接驗證解析與請求次數，並確認下一次執行仍會拒送。

F27 程式判定：需修正後再審