**規劃第 13 版與程式第 9 輪目前不可送使用者核准階段 0。** 重開機後的節流修復會把已有請求紀錄的帳本寫成驗證器拒收的狀態。帳本驗證與停送也各有缺口。

### 第 8 輪三項意見

1. **放行前中止不結案，程式已處理，測試時序仍需修正。** `_abort_unreleased()` 終止子程序、更新保守節流基準、寫停止紀錄，並保留 `in_flight`。測試 30 涵蓋 GO 寫入失敗。測試 53 在 `_spawn()` 返回前就換掉核准，此時 `in_flight` 尚未落盤，因此只證明放行前能偵測異動。應把注入移到兩份保留都寫妥後、GO 前，並核對帳本與全域檔都保留該筆。 [中止與保留流程](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:662) · [測試 30](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:532) · [測試 53](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:845)
2. **歷史帳本驗證部分處理。** 現行與歷史帳本已共用 `_validate_ledger()`，測試 54 涵蓋 `total=1`、`entries=[]`。但驗證器未檢查 `consec_fail`，且接受 `0` 或負數的單調時間作為已放行紀錄的節流基準，只用牆鐘欄位核對 `go_utc`。例如，`consec_fail=-1` 可通過驗證，並讓兩次實際連續失敗後的計數仍低於停送門檻。第 13 版承諾的完整驗證尚未達成。 [共用驗證器](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:285) · [失敗計數與停送](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:765) · [測試 54](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:862)
3. **重開機節流未修好。** 若目前帳本已有一筆 `closed` 嘗試，重開機後兩個舊單調時間都大於目前值，`_pace_wait()` 會將它們清為 `None`，連同 `stale_ack` 和等待截止點寫回。等待迴圈下一次呼叫 `pace_history()` 時，驗證器會因該帳本已有結案紀錄、單調基準卻為 `None` 而拒收，導致封存停送。測試 55 使用空帳本，避開了這個條件。它以 1 秒為節流、接受小於 4 秒的耗時，也無法排除等了兩次。應以有結案紀錄的帳本驗證重開機恢復，再加跨核准案例，確認重新讀取歷史時只建立一次等待。 [節流修復](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:621) · [帳本驗證條件](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:304) · [測試 55](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:874)

### 額度、白名單與停送

- **額度與對外白名單。** 循正常 CLI 路徑，未發現超出單一核准合計 6 次、子額度或同一請求目標 2 次上限的路徑。父程序會先驗 URL、在鎖內扣額並持久化保留，再送 GO。正式子程序固定使用 `https://www.twse.com.tw:443`，也不跟隨重新導向。 [URL 檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:87) · [額度檢查](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:551) · [正式連線](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_child.py:79)
- **白名單外重新導向可漏掉停送。** `head_stop()` 只看第一個 `Location`。若 3xx 先給站內位置、再給站外位置，程式不會跟隨其中任何位置，但仍可能接受下一次 `get`。此外，無法解析的 `Location` 可使 `urljoin()` 拋出 `ValueError`，跳過當次寫停止紀錄的流程，只留下 `in_flight` 供下次封存。應讓多個或無法解析的 `Location` 都走明確停送分支。 [重新導向判定](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:460) · [標頭監看](/C:/Users/user/Documents/taiwan-signal/research/pipeline/f27_probe.py:479)

### 驗收

測試 47 已要求實際走到 `go_write_failed`、存在底層解析起點，且保守基準不早於該起點。測試 50 已涵蓋三個節流欄位全回初始值。整體仍不足以驗收，需補上有結案紀錄的重開機案例、兩份保留落盤後的核准異動、失敗計數及非初始但無效的節流值，以及異常重新導向。規劃第 13 版 §3.1 與 §3.3 對應的承諾應在這些案例通過後再審。124 項通過是提供的結果，本輪只做本機唯讀審查，未重跑測試、連網或修改檔案。 [測試 47](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:783) · [測試 50](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/f27_probe_check.py:812) · [規劃第 13 版](/C:/Users/user/Documents/taiwan-signal/docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md:18)

F27 程式判定：需修正後再審