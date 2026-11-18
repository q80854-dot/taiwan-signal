**規劃第 14 版與程式第 10 輪目前不可送使用者核准階段 0。** 對照表第 26 項仍有兩個缺口。跨核准節流可能遺失最近一次 DNS 基準，部分格式不合法的 `Location` 也可能通過停送檢查。

### 第 9 輪意見逐項核對

| 項目 | 判定 |
|---|---|
| 1. 兩份保留落盤後、GO 前更換核准 | **已處理。** 測試 53 在帳本及全域檔都有 `in_flight` 時才換核准，並檢查兩份保留、零 DNS、零請求、新核准仍有效，以及下次拒送。[測試 53](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:849) |
| 2. 失敗計數與單調基準驗證 | **大致處理。** 測試 57 涵蓋三種指定壞值並檢查封存、零請求。另有兩個驗證差異。`total`、分項及單調基準仍可接受 JSON 布林值充當數字，`last_go` 也可比最後一筆 `go_utc` 早近 1 秒。若要嚴格符合「不早於」，放行時間與紀錄時間可從同一個採樣值產生。[驗證器](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:285) · [測試 57](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:908) |
| 3. 重開機後的節流修復 | **原問題已修，跨核准仍有缺口。** 測試 55 已使用有結案紀錄的帳本。測試 56 檢查舊值下的新核准首筆，後續請求仍在同一核准內，沒有覆蓋新基準再次跨核准的情況。[測試 55–56](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:884) |
| 4. 多個或無法解析的 `Location` | **測試 58 的兩個案例已處理，停送規則仍有缺口。** 多欄位及 `urljoin()` 拋例外會停送，但解析器可以把格式不合法的值補成站內 URL。[停送判斷](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:465) · [測試 58](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:917) |

### 阻擋核准的兩條路徑

1. **舊開機的大值會遮住本次開機的 DNS 基準。** `pace_history()` 先取各欄位的最大值，`_pace_wait()` 才排除大於目前單調時間的值。假設 B1 留著舊開機的大值，B2 已記下本次開機的 DNS 基準並正常結案，B3 建立時仍會繼承 B1 的最大值。B1 的值被排除時，B2 的基準已在聚合時丟失。若 B2 從 GO 到 DNS 完成超過 5 秒，`last_go` 的牆鐘備援也已到期，B3 就可能在 B2 的 DNS 開始後不到 5 秒再次開始解析。應在聚合前辨識並排除舊開機值，並驗證 B1 → B2 → B3 的跨核准 DNS 間隔。[歷史聚合](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:327) · [節流判斷](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:632) · [新核准繼承](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:855)
2. **`Location: https://` 可避過異常重新導向的停送規則。** 這個值明示 HTTPS 卻沒有主機。`urljoin()` 會沿用基底 URL 的主機，後續 `check_url()` 因而可放行該回應，且下一次 `get` 仍可送出。應先檢查原始 `Location` 的結構，再解析相對參照，並補測「解析器未拋例外但值不合法」仍會封存、下次零請求。[停送判斷](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:465)

循正式 CLI 路徑，未發現超出單一核准總額度 6 次、各分項額度或同一實際請求目標 2 次的路徑。父程式先檢查 URL 並保留額度，子程式固定連 `www.twse.com.tw:443`，也不跟隨重新導向。上述 `Location` 缺口影響的是停送，沒有造成站外連線。[URL 檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:87) · [額度關卡](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:562) · [子程式連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:79)

**132 項全過仍不足以驗收。** 測試 56 的後續請求只有耗時上限，應直接比對兩次 DNS 起點，並加入第三個核准的案例。測試 58 則應補上會被 `urljoin()` 容錯補全的輸入。本輪僅唯讀審閱本機檔案，未重跑測試、連網或修改檔案。

F27 程式判定：需修正後再審