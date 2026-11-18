**第 2 輪意見已有多項修正，但仍有會讓請求在應停送時放行的路徑。80 項通過是提交者提供的結果。本輪只讀本機檔案，未連網、未修改檔案，也未執行探測或測試。**

### 第 2 輪逐點判定

| 項目 | 判定 |
|---|---|
| 1. 核准換檔與覆寫 | **部分處理。** 測試 19 涵蓋節流等待期間換成 B，但放行、重試與消耗核准仍有競態。 |
| 2. 標頭交付失敗 | **部分處理。** 測試 20 涵蓋收到 `RESP` 後缺少 `HEAD`。讀取執行緒吞掉的管道錯誤，以及可解析但結構無效的 `HEAD`，仍未完整納入停送。 |
| 3. 同一網址上限與子程序入口 | **部分處理。** 完全相同的 URL 字串第三次會被拒絕，無保留的正式子程序也會拒送。等價 URL 仍可取得額外嘗試。 |
| 4. 節流與期限 | **部分處理。** 牆鐘前跳、逾期確認退出與 `in_flight` 封存均有補強。`NET` 仍是連線前的回報，測試 22 只比較回報時間，無法證明實際開始解析的間隔。 |
| 其他 | 固定控制目錄、有效憑證鏈擷取、崩潰後換核准、分開拒絕兩種測試入口及六筆用罄均已補上。測試 15 驗證有兩筆指紋，未比對兩張憑證的預期 SHA-256。鎖檔開啟與子程序建立例外已有停送處理，鎖定錯誤及 `GO` 寫入失敗仍有缺口。 |

### 阻擋驗收的發現

1. **核准 A 的請求可在換檔後放行，A 的自動重試也可直接用 B 的額度。** 放行時 `_same_approval()` 比對一次，接著 `load_approval()` 重新讀檔但丟棄回傳值。若兩次讀取之間換成有效 B，程式仍送出 A 的 `GO`。若 A 的首筆回傳可重試錯誤，退避後的 `_gate()` 會直接採用當時的 B。`_consume()` 的比對與原子換檔同樣是兩步，B 若在中間落盤，仍可能被 A 的 `consumed` 覆寫。核准更新與放行／消耗需要共同的序列化機制，同一次 `get` 也應綁定原核准。 [放行重查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:491) · [重試](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:570) · [消耗核准](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:426)

2. **同一實際請求能送三次。** 帳本直接比對輸入的 URL 字串。省略預設埠與明寫 `:443` 會得到同一個 HTTPS 主機、埠與請求路徑，卻分開計次。首次失敗、重試成功後，改用另一寫法提交便可送出第三次。固定核准與控制狀態下，總額度 6 和各子額度仍有獨立檢查。應以實際送出的請求目標計次。 [URL 解析](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:85) · [每網址額度](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:407)

3. **管道故障仍可能被當成可重試。** 讀取執行緒吞掉例外。若它在交付 `RESP` 前失敗，使主程序既無 `RESP` 也無 `HEAD`，主程序可把嘗試當成一般 I/O 錯誤並重試。另如 `HEAD null` 或 JSON 結構不符，解析器也未一致轉成 `head_delivery_failed`。應區分乾淨 EOF 與讀取故障，驗證訊息格式，並在判定可重試前確認管道已讀完。 [管道讀取與解析](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:274) · [退出確認](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:337) · [重試分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:354)

4. **節流與等待放行的順序仍有缺口。** 子程序在 `conn.connect()` 前發 `NET`，之後才進入解析，解析包裝器還會先寫檔。前一次若在這段被排程或 I/O 延遲，兩次 `NET` 相隔五秒仍可能讓實際解析開始相隔不足五秒。另因程式先啟動只等 10 秒的子程序才節流，牆鐘倒退所需的等待可超過 10 秒。子程序自行退出後，`GO` 寫入可拋出例外，當次沒有寫停止紀錄，僅靠保留讓下次封存。 [連線開始回報](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:99) · [等待放行](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:33) · [節流與送出 GO](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:448)

另有兩處規劃與實作不一致。§3.3 說子額度用完只禁止該類，`stage_done()` 卻會在頁面與資料額度用完後消耗核准，即使重試額度尚餘，測試 13 也固定了此行為。§3.3 同時要求狀態無法確認時寫停止紀錄，但 `_gate()` 遇到停止檔狀態不明時只拒送，鎖實作也把所有鎖定 `OSError` 當成拿不到鎖。 [規劃 §3.3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:30) · [階段完成判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:201) · [停止檔檢查](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:391) · [鎖實作](C:/Users/user/Documents/taiwan-signal/research/pipeline/locks.py:27)

**白名單方面**，正常 CLI 與正式子程序都把連線限制在 `https://www.twse.com.tw:443`，且不跟隨重新導向。我未發現正常 CLI 可連到其他主機的路徑。同主機的資源範圍仍如程式說明所述，由操作者逐筆核對。 [CLI 白名單](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:85) · [正式子程序連線](C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:72)

**驗收與送核准判定**：現有測試不足。再審前應補上放行重查與消耗寫入之間換檔、重試退避中換檔、等價 URL、`RESP` 前管道讀取失敗、無效 `HEAD`、實際解析開始延遲，以及節流超過子程序等待期限等案例。第 7 版的固定控制目錄與全域封存方向可保留，但目前程式尚未達到 §3 的承諾，且子額度結案規則仍須對齊，因此第 7 版目前不宜送使用者核准階段 0。 [測試 19–25](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:399) · [規劃 §3](C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:16)

F27 程式判定：需修正後再審