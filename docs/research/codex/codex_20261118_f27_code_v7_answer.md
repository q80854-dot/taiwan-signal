**規劃第 11 版與程式第 7 輪目前需修正，尚不宜送使用者核准階段 0。** 第 6 輪的退避封存案例已處理。本輪仍有三個驗收缺口，分別在本文 `BLOCK` 的監看、歷史帳本的節流驗證，以及核准異動時的結案。

| 第 6 輪意見 | 第 7 輪判定 |
|---|---|
| 退避期間三處寫入失敗、核准異動後仍結案 | **原案例已處理。** 測試 44 覆蓋三處寫入都失敗後保留 `run` 標記，恢復原核准仍拒送。測試 45 覆蓋 `_consume()` 讀到核准已更換時拋出 `Stop`，保留該筆 `in_flight`。一般結案路徑仍有缺口。 [測試 44–45](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:723) |
| 節流歷史、`reserved_utc`、GO 後 `flush()` 失敗 | **部分處理。** 已檢查登記帳本是否存在、驗證節流值的型別與有限性、解析當前帳本的 `reserved_utc`，也在 GO 交付不明時以子程序終止後的時刻更新節流基準。歷史帳本仍可能把用過的帳本當成空基準。 [帳本與歷史驗證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:274) · [GO 交付失敗](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:622) |
| 本文封鎖標記即時停止 | **子程序已處理，主程序仍有缺口。** 子程序會跨讀取區塊比對並停止讀取，主程序收到標頭後可能直到子程序退出才處理 `BLOCK`。 [子程序本文迴圈](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:153) · [主程序監看](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:459) |
| 輸出資料夾與對照表 | **已對齊。** §3.4 與實際輸出都使用 `probe_<UTC>_<核准ID>`，第 23 項位於 §10「Codex 對照」。主程式開頭的說明仍寫規劃第 6 版及 `probe_<UTC>`，應一併更新。 [規劃 §3.4](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:48) · [對照表第 23 項](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:164) · [程式說明](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:1) |

### 核准前須修正

1. **主程序收到 `HEAD` 後，可能忽略後到的 `BLOCK`。** `_monitor()` 的 `take_head()` 一看到 `head` 已設定就返回，後續輪詢因此跳過 `BLOCK` 檢查。子程序命中後仍會停止讀取，但若卡在後續 `done.json` 寫入，主程序會等到一般逾時機制才終止它。應在每輪監看獨立檢查 `BLOCK`。測試 48 只驗證整體在 2.5 秒內返回，子程序自行退出就能通過。應補測先讓主程序接收 `HEAD`，再交付 `BLOCK`，並讓子程序保持存活，以驗證主程序在逾時前主動終止它。 [主程序監看](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:464) · [測試 48](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:789)

2. **歷史帳本存在，仍可能失去跨核准節流基準。** `_check_pace_fields()` 接受 `last_go=0`，也允許兩個單調時間欄位缺失或為 `null`。`pace_history()` 未比對帳本中的嘗試紀錄。若最近一次已放行的歷史帳本仍保有該筆紀錄，但節流欄位變成初始值，新核准會接受該帳本，下一次可能在 5 秒內放行。應驗證節流欄位與帳本的放行紀錄一致，並補測建立核准和執行 `get` 時各自拒送。測試 47 也應等子程序確認已進入解析，再注入 `flush()` 失敗。目前只確認節流值已寫入，請求可能尚未開始解析。 [節流欄位與歷史彙整](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:297) · [測試 46–47](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:767)

3. **一般結案會先移除 `in_flight`，才確認核准有無更換。** `_finish_entry()` 只有在 `stop_now` 成立時才透過 `_consume()` 核對核准。若請求期間核准被更換，而請求正常成功，程式會先把該筆標為 `closed` 並移除全域保留，之後才由 `approval_check()` 發現異動並停送。這與 §3.3「結案時若發現核准紀錄被更換，停送且不結案該筆保留」不一致。另有一個較窄的時間窗，`_consume()` 比對成功後、`os.replace()` 前，未持有共用鎖的外部寫入仍可能被覆蓋。測試 45 的換檔點在比對前，未覆蓋這兩條路徑。應在一般結案前也核對綁定核准，並讓核准更換與消耗共用同一把鎖。 [核准消耗與結案](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:572) · [結案後的核准確認](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:771) · [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:42)

在**控制狀態完整的正式 CLI 路徑**中，未發現突破總額度 6 次、各子額度或同一請求目標 2 次上限的路徑，也未發現連往白名單外主機的路徑。帳本與全域保留都先於 GO 落盤，正式子程序固定連往 `https://www.twse.com.tw:443`，且不跟隨重新導向。跨核准節流與停送仍有上述缺口。 [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:554) · [保留與放行](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:664) · [固定連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:79)

**113 項全過是你提供的執行結果，現有測試仍不足以驗收上述路徑。** 本次只讀本機檔案，未執行探測或測試、未連網、未修改檔案。

F27 程式判定：需修正後再審