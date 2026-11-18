**規劃第 12 版與程式第 8 輪尚不可送使用者核准階段 0。** 第 7 輪的 `BLOCK` 監看已修正，一般結案也已補上核准比對，但放行前中止仍可能清除規劃要求保留的 `in_flight`。另有歷史帳本驗證與重開機節流問題。

### 第 7 輪意見的處理

| 項目 | 判定 |
|---|---|
| 收到 `HEAD` 後忽略後到的 `BLOCK` | **已處理。** `_monitor()` 每輪獨立查 `BLOCK`，命中即要求終止子程序。測試 49 讓子程序送出 `BLOCK` 後滯留，並驗證 2 秒內返回且 PID 已不存在。 [監看程式](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:467) · [測試 49](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:804) |
| 節流初始值與測試 47 | **部分處理。** 有已放行或已結案紀錄時，初始節流值會被拒絕。歷史帳本的結構驗證仍有缺口。測試 47 也仍允許 `resolver_start.log` 不存在時通過。 [節流驗證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:297) · [測試 47](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:783) |
| 結案前核對核准與消耗時的競態 | **部分處理。** `_finish_entry()` 已先比對核准，測試 52 覆蓋請求成功期間換檔。`approve()` 與 `_consume()` 共用請求鎖，工具內的寫入競態已被序列化。放行前中止仍走另一條結案路徑。 [結案與消耗](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:587) · [核准工具](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:810) · [測試 52](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:828) |
| 程式說明與輸出目錄 | **已處理。** 程式說明已更新版次，輸出目錄與 §3.4 一致。 [程式說明](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:1) · [規劃 §3.4](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:48) |

### 仍須修正

1. **保留寫妥後、送出 `GO` 前發現核准異動，仍會結案。** `attempt_once()` 發現核准更換或移除時會呼叫 `_abort_unreleased()`。若兩處停止紀錄寫入成功，該函式會將該筆設為 `closed` 並移除全域 `in_flight`，違反 §3.3 與對照表第 24 項。這條路徑會拒送當次請求，缺口在於未保留該筆未結案紀錄。應補測在保留落盤後、送出 `GO` 前更換或移除核准，確認零 DNS、舊筆仍未結案、新核准未被覆寫。 [放行前檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:693) · [中止結案](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:633) · [規劃 §3.3](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:42)

2. **歷史帳本結構不一致時，仍可能接受已清空的節流基準。** `pace_history()` 只呼叫 `_check_pace_fields()`，未核對嘗試數與 `entries`。例如歷史帳本仍有 `total=1`，但 `entries=[]` 且節流欄位回到初始值，歷史掃描會接受。若該帳本提供最近一次解析的唯一基準，下一次放行便可能少等。應驗證歷史帳本計數與紀錄的一致性，並測試建立新核准及現行 `get` 都能拒絕這種狀態。 [現行帳本驗證](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:274) · [歷史掃描](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:315)

3. **重開機後可能持鎖等到舊開機的單調時間追平。** `_pace_wait()` 偵測倒退時，仍以本輪讀到的舊 `refs` 算等待時間。下一輪又從歷史帳本載入舊值，並重設五秒截止點。若上次開機已持續數天，等待可能遠超過規劃要求的五秒。應補測舊單調時間遠大於目前值的情形，確認五秒等待只設定一次，且重讀歷史時不會重新套用舊值。 [節流等待](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:614) · [規劃 §3.1](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:21)

### 額度、白名單與驗收

正式 CLI 路徑中，未發現超出總額度 6 次、各類子額度或同一請求目標 2 次上限的路徑。放行前會持鎖扣額並持久化保留，正式子程序固定連 `https://www.twse.com.tw:443`，也不跟隨重新導向。上述缺口影響停送後的保留狀態與跨核准節流。 [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:561) · [放行順序](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:675) · [正式連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:79)

**現有測試不足以驗收。** 除上述回歸案例外，測試 47 應要求底層解析起點必須存在，並驗證確實走到 `go_write_failed`。測試 50 實際只將 `last_net_mono` 改為 `None`，應另覆蓋目前帳本三個節流欄位全部回到初始值的情況。117 項全過是本輪提供的結果。本次只讀本機檔案，未重跑測試、連網或修改檔案。 [測試 47](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:783) · [測試 50–51](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:812)

F27 程式判定：需修正後再審