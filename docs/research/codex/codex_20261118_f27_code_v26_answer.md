**規劃第 30 版與程式第 26 輪暫不可送使用者核准階段 0。** ProgramData 修正了新版正常執行時因 Windows 帳號而分流的問題，測試 #88、#89 也對應上一輪的兩個具體案例。本輪仍有兩項阻擋：切換控制目錄時可能遺失既有停送狀態，以及無效的 HTTP 回應標頭仍可能觸發重試。

## 第 25 輪三項複核

| 上輪意見 | 本輪結果 |
|---|---|
| 跨帳號控制狀態分流 | **新版正常路徑已修正，舊狀態切換仍有缺口。** 主、子程序都以 `FOLDERID_ProgramData` 取得共用根目錄，`PROGRAMDATA` 不一致即拒絕。Microsoft 文件支持 ProgramData 為全機共用，並指出一般使用者可讀取其他建立者的檔案，系統管理員則有讀寫權。本機根目錄 ACL 也可見 `CREATOR OWNER`、一般使用者的繼承讀取權與目錄寫入權，以及系統管理員的完全控制權。由此可支持「一般帳號無法以寫入模式開啟另一帳號建立、且採預設繼承的既有鎖檔」。實際子目錄 ACL 仍取決於設定與繼承。**僅官方**。[Microsoft 已知資料夾](https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid) · [Microsoft ProgramData 權限表](https://learn.microsoft.com/en-us/windows/win32/dxtecharts/user-account-control-for-game-developers#where-to-store-game-data) · [Microsoft ACL 繼承規則](https://learn.microsoft.com/en-us/windows/win32/secauthz/ace-inheritance-rules) |
| `503` 加上缺冒號的標頭行 | **原案例已修正。** 子程序在 `RESP`／`HEAD` 前檢查 `resp.headers.defects`，主程序將 `ERR http_parse` 分類為 `response_unparsable` 並停送。測試 #88 檢查只扣一次且下次拒送。**雙方印證**。[RFC 9112 §5](https://www.rfc-editor.org/rfc/rfc9112.html#section-5) · [CPython 標頭解析](https://github.com/python/cpython/blob/v3.14.3/Lib/http/client.py#L196-L229) · [CPython 缺陷記錄](https://github.com/python/cpython/blob/main/Lib/email/feedparser.py) |
| `is_global` 放過 `224.0.0.5` | **已修正。** 正式路徑在建立 TCP socket 前明確排除多播。測試 #89 檢查 `non_global_address` 與零次 `connect()`。本輪未發現這項修改引入阻擋。**雙方印證**。[RFC 5771 §4](https://www.rfc-editor.org/rfc/rfc5771.html#section-4) · [CPython 3.14.3 `ipaddress`](https://github.com/python/cpython/blob/v3.14.3/Lib/ipaddress.py#L1239-L1268) |

## 本輪阻擋

1. **【阻擋】從 LocalAppData 切到 ProgramData 時，仍可能略過停送紀錄或未結案保留。** `approve()` 與 `_gate()` 只檢查新控制目錄及目前的 `TS_DATA`。若 A 的舊控制目錄有停送紀錄或 `inflight.json`，新版用空白的 `TS_DATA` 啟動時，`foreign_probe_dirs()` 會回傳空清單。在 ProgramData 尚未建立 F27 狀態時，A 或 B 都可能建立新核准，後續 `get()` 便可放行。觸發條件是舊狀態確實存在。本機可見舊 LocalAppData 專案目錄，但部分內容因權限無法讀取，未確認有 F27 舊狀態。請在 §3.3 與第 42 項加入一次性切換驗收，先確認相關舊控制位置並處理既有停送、未結案與帳本。舊狀態無法確認時應拒送。**僅官方**，Microsoft 確認兩個已知資料夾的帳號範圍，切換缺口由程式碼判定。[Microsoft 已知資料夾](https://learn.microsoft.com/en-us/windows/win32/shell/knownfolderid) · [控制路徑](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:42) · [舊輸出檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:683) · [核准入口](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:1021)
2. **【阻擋】無效的 `Content-Length` 仍可被當成一般 `503` 重試。** 在沒有 `Transfer-Encoding` 的情況下，RFC 9112 §6.3 要求將無效的 `Content-Length` 視為不可恢復的訊息框架錯誤。CPython 3.14.3 對這種欄值的整數轉換失敗會將長度設成 `None`，欄值本身也不會產生 `headers.defects`。因此子程序仍會交付 `HEAD`，主程序仍可能以 `http_5xx` 重送，違反 §3.1 的無法解析即停送規則。請在交付 `RESP`／`HEAD` 前驗證 `Content-Length`，將無效值及互相矛盾的重複值歸入 `response_unparsable`，補測只扣一次且下次拒送。**雙方印證**。[RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) · [CPython 長度處理](https://github.com/python/cpython/blob/v3.14.3/Lib/http/client.py#L322-L347) · [子程序標頭檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:313) · [主程序分類](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:673)

## 本輪不阻擋

- **【不阻擋】第 42 項可收斂 ACL 的敘述。** 將「跨帳號無法取得鎖」限定為一般帳號、既有鎖檔，以及適用的 ACL。測試 #81 驗證已知資料夾選擇與環境變數不一致時拒絕，尚未驗證兩個 Windows 帳號對正式鎖檔的有效權限。**僅官方**。[Microsoft ProgramData 權限表](https://learn.microsoft.com/en-us/windows/win32/dxtecharts/user-account-control-for-game-developers#where-to-store-game-data) · [測試 #81](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:1455)

依 §3.1 指定的兩次時間判斷驗收標準，靜態比對未發現本輪修改新增截止缺口。本輪未改檔、未執行探測或測試套件，也未透過命令列連網。另嘗試啟動只使用記憶體串流的 CPython 解析檢查，但本機直譯器未能啟動，因此 HTTP 結論來自原始碼。230 項三次全過與三項反向驗證均採用你提供的紀錄。

F27 程式判定：需修正後再審