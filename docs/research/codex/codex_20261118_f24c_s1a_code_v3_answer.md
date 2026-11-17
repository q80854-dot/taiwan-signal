第 3 版仍有 **2 點需修正**：送出間隔仍可能不足，以及部分不完整壓縮內文仍會漏記已知拒絕原因。

本次僅靜態閱讀本機文件、程式與測試碼；未連網、未執行程式或測試、未修改檔案。「179 項全過」為你提供的結果，本次未重新驗證。

| 第 2 輪項目 | 判定 | 核對結果 |
|---|---|---|
| 1. robots 正規化與具體度 | 已解決 | 未保留字元還原、其餘百分比編碼大寫、非 ASCII 編碼及錯誤 `%` 拒絕均已實作；具體度排除 `*` 與結尾 `$`，同具體度禁止優先。 |
| 2. 實際 GET 間隔與紀錄 | **尚未完整解決** | 已移至 TLS 完成之後，但計時仍早於可能耗時的紀錄寫入，詳見下方。 |
| 3. HTML 字元參照 | 已解決 | `_visible`、`_title` 已解碼；`_marks_in` 同時比對原文與解碼文字，指定案例已有補測。 |
| 4. 中斷內容保留與拒絕辨識 | **部分解決** | `read1` 保留已讀資料及依宣告字集辨識已補上；HTTP 內文完整但壓縮串流不完整的情況仍有缺口。 |
| 5. 核准時間 | 已解決 | 已移除寬限，明確要求 `approved ≤ now`、`approved < expires`、有效期最多 7 日，並拒絕已到期核准。 |
| 6. 正式入口測試掛鉤 | 已解決 | `run()` 無參數，三個指定掛鉤未復原均拒絕；舊環境變數不再放行，測試改走 `_run_impl(...)`。 |

需修正的具體問題：

1. **高：`sending` 寫入延遲仍可造成兩次 GET 間隔不足 3 秒。**  
   [datagov_guard.py:331](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:331) 先執行 `_pace_send()`、更新 `_last_send`，才呼叫 `on_sending()`；後者會寫檔、`flush()`、`fsync()`。

   例如第一次計時為 `t=100`，紀錄同步耗時 5 秒，GET 於 `t=105` 送出；回應及第二次連線很快，第二次檢查仍以 `t=100` 為基準，因此可立即送出第二個 GET。新增的慢連線測試未涵蓋這種情況。`sending.utc` 也可能比送出時間早數秒。

   建議將紀錄成功寫入後的時間納入節流，並以 `endheaders()` 完成時間更新下一次等待基準，保守保證間隔。補測「第一次 `on_sending` 耗時 5 秒、回應與第二次連線皆快」，觀察實際傳送時間。

2. **中：HTTP framing 完整、gzip 串流不完整時，仍未優先記錄已知拒絕內容。**  
   [datagov_guard.py:363](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:363) 只在 `_read_limited()` 判定不完整時建立 `partial_txt`；[datagov_guard.py:382](/C:/Users/user/Documents/taiwan-signal/research/pipeline/datagov_guard.py:382) 遇到解壓問題則直接以「狀態未知」停止。

   具體案例：gzip 內容包含 `Access denied`，移除末尾 trailer，並讓 `Content-Length` 正確等於截短後長度。HTTP 讀取會判定完整，但 `_decompress()` 因 `d.eof` 為假而丟棄已解出的文字，未辨識拒絕原因。現有 gzip 補測使用較大的宣告長度，只覆蓋 HTTP 內文不完整的分支。

   建議解壓失敗／不完整時也對可取得的解壓內容進行拒絕辨識，再決定停止原因。此問題仍會持久停止，沒有繼續送出的漏洞，但未滿足已知拒絕原因優先的要求。

除上述缺口外，本次未發現其他足以阻擋執行的新問題；未改動的解除程式亦未見本輪修正造成的介面不相容。

F24C 階段 1a 程式判定：需修正後再審