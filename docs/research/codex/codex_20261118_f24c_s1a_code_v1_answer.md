**需修正後再審。** 靜態審查發現可重複使用同一核准、R3 越界請求、鎖外停止判定，以及不完整回應可能被當成暫時失敗等問題，尚不適合執行。

本次僅讀取本機文件與程式，未連網、未執行主程式或測試，也未修改檔案。「96 項全過」是提供的測試結果，本次未重現。環境工具限制使我未能獨立重算 LF 正規化雜湊；程式常數及核准稽核副本所載雜湊與你提供的一致。

以下行號連結均指向本機檔案。

1. **§2 共同條件與 R1/R2/R3：不完全一致，有越界路徑。**

   HTTPS、443、GET、精確主機及非空 query 排除基本正確；空 `?` 可接受符合文件「非空查詢字串」定義。沒有跟隨 R3 頁面內新連結的流程。

   但 [select_r3](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:174) 將「說明／文件等字樣＋排除清單」直接當成確認官方 API 文件的充分條件。例如 `<a href="/privacy">隱私權說明</a>` 也會入選。文件明定關鍵字只產生候選，送出前仍須從 R1/R2 內容確認用途，這層確認缺失。

   排除規則只檢查未解碼路徑。例如 `/%64ataset/123`、`/v%31/swagger`、`/manual%2epdf` 搭配合格文字，可通過檢查並送出；伺服器解碼後可能落到明文禁止的資料集、API 或檔案路徑。應對模糊編碼採保守拒絕，並處理點路徑等別名。

   R3 五點分別為：

   - **來源**：只使用 R2 是允許來源的子集，但漏用 R1 合格連結，可能錯報找不到文件。
   - **共同條件與 robots**：有實作，但 robots 解析可靠性另有下述問題。
   - **文件字樣**：字串清單一致，但缺少候選後的用途確認。
   - **排除規則**：一般明文路徑有實作，編碼路徑可繞過。
   - **順序、四個、去重**：正常 HTML 基本正確；[_Links](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:142) 在 `</a>` 才加入連結，未閉合／巢狀 anchor 可能反轉出現順序、合併不相干文字。去重也未涵蓋 URL 路徑別名。

2. **§3 額度、間隔及大小：部分符合。**

   單一正常執行中，[before_send](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:99) 在送出前扣帳，重試計入，最多八次；逐次間隔使用 monotonic clock，設定至少三秒，基本符合。

   但同一核准可被兩個程序同時使用，因此整體可能超過八次，詳見第 7 點。

   [_read_limited](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:171) 對傳入本體有 5,242,881 位元組讀取上限，也檢查 Content-Length。解壓縮則有缺口：[_decode](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:196) 沒有檢查 `d.unused_data`，串接 gzip members 或尾隨資料會被忽略，後續內容既未受完整解壓大小檢查，也未接受封鎖判定。應拒絕尾隨資料，或完整處理所有 members 並累計上限。

3. **§4 連線方式：預設正式連線路徑基本符合。**

   UA 逐字正確；使用 `ProxyHandler({})`、`Accept-Encoding: identity`；沒有 CookieJar、cookie 標頭、JavaScript 執行、登入或金鑰取得流程。見 [build_opener](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:66) 及 [Request 建立處](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:250)。

   測試注入的 opener 不能證明正式 opener 的全部行為；目前測試另建 `NoRedir`，沒有直接驗證正式 `_NoRedirect` 組態。

4. **§5 重新導向：主要處置正確，但解析與紀錄仍有缺口。**

   正式 opener 不跟隨重新導向；相對 Location 使用請求 URL 解析，檢查 `tpex.org.tw` 及子網域。正常路徑中 R1 持久停止、R2 停止、R3 跳過且不補選，符合文件。

   [Location 處理](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:278) 的 `urljoin()` 在例外保護之外；無效 IPv6 等 Location 可能直接拋出 `ValueError`，變成一般錯誤而未寫持久停止紀錄。必須把完整解析納入「狀態未明」處理。

   指向封鎖主機時直接 `trip()`，manifest 沒有對應結果列，亦不符合完整紀錄要求。

5. **§6 判定優先順序與守門：不符合，有數項必要修正。**

   - **R1 判定與寫停止紀錄在鎖外。** [fetch](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:239) 離開請求鎖後，主程式才將 R1 暫時失敗、3xx、其他失敗轉為 `trip()`，並解析 robots。見 [R1 流程](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:235)。另一程序或解除程式可在這個空窗進入，不符合全程同一跨程序鎖。
   - **不能可靠區分「尚未收狀態列」。** [_is_pre_status](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:227) 僅依例外型別判定。`opener.open()` 可能在已讀取狀態列、讀取 headers 時逾時，卻仍被歸為暫時失敗並重試。
   - **robots 無法判定時可能放行。** [parse_robots](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:208) 只拒絕非 UTF-8 或明顯 HTML；例如 `maintenance` 等無法確認為 robots 的文字仍交給寬鬆 parser，可能得到全部允許。
   - **未知 4xx 被當一般結果。** [_handle_status](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:303) 對其他 4xx 回傳 `http_error`，主程式停止或跳頁，未依第 5 優先序持久停止。若要將完整 404 等列為可跳過結果，應先明文修訂範圍，不能由測試自行建立例外。
   - **封鎖內容優先序不完整。** 本體必須完整讀完、解壓後才檢查；若已收到明確驗證內容但後續中斷，只留下「狀態未明」原因。雖然仍停止，原因優先序不忠實。

   兩處停止紀錄、任一存在即拒送、寫入失敗仍停止、`Blocked/Stop` 繼承 `BaseException`，以及與 tpex 停止檔分離，均有實作。

   解除程式使用同一請求鎖，核對 UTC、先寫稽核再移到 `released/`，方向符合；仍應增加稽核寫入失敗、部分搬移失敗及並行解除測試。

6. **§7 保存與 manifest：不完全符合。**

   [Run](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:80) 使用本機序號與 SHA 前綴命名，內容只當資料，符合。

   但保存位置實為 `stage1a/run_<…>/raw/`，與文件指定的 `stage1a/raw/` 不同，應對齊或修訂範圍。

   預定列缺主機、方法及預檢結果；結果列同樣缺部分欄位。UTC 在間隔等待前寫入，不能直接視為實際送出時間。

   更關鍵的是，[get](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:122) 只替正常回傳值寫 `result`。封鎖、讀取失敗、5xx 重試及第三次暫時失敗沒有完整 HTTP／Location／內容資訊的結果列。原始壓縮位元組也只計算雜湊，未保存，無法從落盤內容重驗該 raw hash。

7. **§9 核准核對與消耗：存在阻擋執行的競爭條件。**

   [run](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:222) 的讀核准、建立新帳、消耗核准全部在請求鎖外。兩程序可同時讀到 `consumed=false`，各自消耗自己的舊副本、建立八次額度，之後輪流取得請求鎖送出。請求鎖無法防止同一核准被使用兩次。

   應將核准重新讀取、有效性核對、不可重複認領與計數帳建立做成同一鎖內交易，並在認領後禁止其他執行使用。

   此外，[load_approval](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:48) 只檢查目前未超過 `expires_utc`，沒有驗證 `approved_utc`、七天有效期上限或核准時間是否在未來；也未要求 `consumed` 明確為 `false`。

   正常單程序路徑確實在首次送出前消耗，消耗或帳本寫入失敗不送；已消耗核准再次啟動會拒絕。但上述競爭條件使「不續跑、重啟不重置」尚未完整成立。

8. **測試：覆蓋一般流程，但不足以支持可執行判定。**

   現有測試涵蓋一般白名單、狀態碼、截斷、大小邊界、單一 gzip、額度及 R1/R2/R3 重新導向，具有價值。至少須補：

   - 兩程序同時認領同一核准，總送出數不得超過八。
   - R1 失敗判定與解除程序的鎖競爭。
   - 已收狀態列後 headers 逾時，禁止重試。
   - 無法辨識的 robots、衝突／不完整規則。
   - 編碼與點路徑、一般「說明」連結、異常 anchor 順序。
   - 串接 gzip、尾隨資料及後續 member 超限／含封鎖內容。
   - 無效 Location、正式 opener 不跟隨重新導向及不使用環境代理。
   - 每種失敗的 manifest 完整結果列。
   - 消耗、帳本、manifest、保存、解除稽核各步驟的寫入失敗。

   現有「404 不持久停止」測試反而固定了與文件第 5 優先序不一致的行為。

9. **誤判與漏判封鎖：兩者都有。**

   [內容判定](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:292) 已避免因正常 200 文件提到 `rate limit` 或 `403 Forbidden` 而停止，這一點正確。

   但 200 文件只要引用 `captcha`、`驗證碼`、`just a moment`、`attention required` 等任何字串，就會持久停止，仍可能誤判文件範例。

   相反，200 回應若實際只有 `Access denied`、`Forbidden`、`Too many requests` 或中文拒絕存取內容，卻沒有 `CHALLENGE_MARK` 字串，就會被接受。另以 UTF-8 replacement 解碼全部頁面，其他編碼的中文封鎖訊息也可能漏判。

   應綜合狀態、標頭及頁面結構辨識實際阻擋頁；不能僅靠全頁任意子字串，也不能對 200 忽略明確拒絕內容。無法可靠判定時依文件持久停止。

F24C 階段 1a 程式判定：需修正後再審