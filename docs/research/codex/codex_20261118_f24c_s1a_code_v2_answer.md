**需修正後再審。** 第 2 版已修復多項主要缺口，但仍有 robots 禁止規則可能被略過、實際送出間隔不足，以及拒絕頁漏判等問題。

本次僅靜態讀取本機檔案，未連網、未執行程式或測試、未修改檔案。「162 項全過」為你提供的結果，本次未獨立重跑；LF 正規化雜湊也未獨立重算。

以下依你本次列出的 1–9 點判定。

| 點次 | 判定 | 審查結果 |
|---|---|---|
| 1 | 主要已解決 | 已增加 API／開發者用途文字條件、原始路徑別名排除、小寫及結尾斜線去重；R1 sitemap 納入評估；anchor 順序及 script／style 文字處理已補上。但 robots 資格判定仍有下述缺口。 |
| 2 | 已解決 | 解壓縮檢查 `eof`、`unconsumed_tail`、`unused_data`，拒絕串接 gzip 及尾隨資料。 |
| 3 | 主要已解決 | A–E 分階段處理清楚；正式流程使用 `http.client`，沒有代理、cookie 或重新導向機制。測試確實使用正式交換流程連本機。但實際送出間隔仍不可靠。 |
| 4 | 已解決 | Location 合併及主機解析已置於例外保護內；交換過程的封鎖及暫時失敗均在鎖內嘗試寫結果列，再停止。 |
| 5 | 部分解決 | R1 strict＋validate 已在同鎖完成；其他 4xx 已持久停止。但 robots 比對仍可能錯誤放行，內文中斷時的拒絕原因優先序也不完整。 |
| 6 | 部分解決 | 輸出位置、原始與解壓內容保存、預定列欄位已補齊；但預定列時間仍在 DNS／TCP／TLS 之前，不能代表實際送出時間。 |
| 7 | 部分解決 | 鎖內重讀、一次認領、建帳、送出前核對 token 已完成；時間驗證卻仍允許未來五分鐘及超過七日一秒。 |
| 8 | 部分解決 | 已改善長篇文件誤判及普通 recaptcha 表單誤判；但 HTML 字元參照可讓明確拒絕文字漏判。 |
| 9 | 部分解決 | 已補解除失敗、部分搬移及並行解除測試；但環境變數仍可略過測試掛鉤未復原檢查。 |

需修正的具體問題如下。

1. **高：robots 未正規化百分比編碼，可能請求被禁止的路徑。**  
   [robots 比對實作](</C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:247>)直接把規則轉為 regex，與請求路徑原字串比較。例如：

   ```text
   User-agent: *
   Disallow: /%64eveloper
   ```

   候選 `/developer` 會被目前程式允許；規則中的 `%64` 應與未保留字元 `d` 等價。禁止請求 URL 含 `%` 並不能解決 robots 規則本身的編碼。應正規化後比對，或對無法可靠處理的規則持久停止。此外，`len(pat)` 把萬用字元及結尾 `$` 一起計入優先長度，也需要依匹配規則處理。

2. **高：三秒限制量到連線開始，沒有保證兩次 GET 實際送出相隔三秒。**  
   [_pace](</C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:180>)在 [連線前](</C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:383>)更新 `_last_send`，接著才 DNS、TCP、TLS，最後 `endheaders()`。若第一次連線耗時超過三秒、回應很快，下一次便不等待；第二次連線若很快，兩次 GET 可以幾乎連續送出。  
   應將送出間隔控制及送出時間紀錄放到連線完成、真正送出 HTTP 請求之前，同時保留送出前扣帳及寫預定列的要求。

3. **中：明確拒絕頁可因 HTML 字元參照而漏判。**  
   [_visible／_title](</C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:199>)沒有解碼 HTML 字元參照。例如：

   ```html
   <title>Access&#32;denied</title><h1>Access&#32;denied</h1>
   ```

   可見內容明確是 `Access denied`，但目前比對找不到，200 回應會被當成正常頁。應在擷取標題與可見文字時解碼字元參照，再進行拒絕頁判定，並補上此類案例。

4. **中：內文逾時可能丟失已讀內容，拒絕原因優先序仍未完整落實。**  
   [_read_limited](</C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:222>)遇一般讀取例外直接回傳 `b""`；一次大量 `read()` 途中已收到的拒絕內容可能因此無法保存或辨識。另 [partial_txt](</C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:319>)固定以 UTF-8 replacement 解碼原始資料，未依宣告字集處理，也不能辨識壓縮資料內的拒絕文字。  
   目前仍會持久停止，故不是繼續送出的漏洞，但「優先留下已知拒絕原因」及原始資料保存尚未完全達成。

5. **中：核准時間檢查自行放寬核准條件。**  
   [時間驗證](</C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:80>)接受 `approved_utc <= now + 5 分鐘`，有效期則接受七日加一秒。這與本次要求的「核准時間不在未來、有效期 ≤ 七日」不一致。應移除寬限，並明確要求 `approved_utc < expires_utc`；補測未來一秒及七日加微秒的邊界。

6. **中：測試掛鉤未復原仍可被環境變數放行。**  
   [run 的防護](</C:/Users/user/Documents/taiwan-signal/research/pipeline/f24c_stage1a.py:372>)在 `TS_DATAGOV_TEST` 為任何非空值時，允許 `_TARGET`、`_TLS` 或 `_create_connection` 保持測試狀態。這不符合「正式執行時若測試掛鉤未復原則拒絕」的無條件要求。應讓正式入口一律拒絕，離線測試另使用明確的測試入口。

現有測試對主要流程、鎖內停止、認領及解除失敗已有實質補強，但尚未涵蓋上述反例，不能據此給予執行通過判定。

F24C 階段 1a 程式判定：需修正後再審