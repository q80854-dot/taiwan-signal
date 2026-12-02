| 項目 | 判定 | 複查結果 |
|---|---|---|
| **PR #287 合併結論** | **不可合併** | 上一輪的三態錯標仍可重現，且 `faf15d4` 新增的快照寫入條件會使無毛利科目的上櫃金融業失去單季營益率。 |
| 上一輪高｜獲利品質三態 | **部分修正，仍阻擋** | 上櫃辨識已使用 `.TWO` 或 `market == "OTC"`。逐股取數拋錯、有財報列但缺可評分值，也會標為 `unavailable`。但五個分類各有至少一筆資料時，`_otc_ok` 就會為真。此時，應涵蓋的上櫃股若恰好缺列，仍會落入 `not_covered` 並漏掉獲利品質警示。應依個股的適用分類判定涵蓋範圍，並用同一批資料判定可用性。現有三態測試只比對原始碼字串，未覆蓋這個分支。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1213)、[scanner.py](/home/user/taiwan-signal/scanner.py:2215) |
| 上一輪高｜非正分母誤扣分 | **已修** | 單季營收或收益分母為零、負值或非有限值時，比率留空，依賴該比率的趨勢也留空。以上一輪的數值重跑，累計營收 2,000 → 1,900、累計營業利益 60 → 70，單季營益率與趨勢均為空。上櫃策略的累計營益率欄位也已清空，因此掃描器的回退取值不會觸發原先的虧損扣分。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1277)、[scanner.py](/home/user/taiwan-signal/scanner.py:2255) |
| 新增高｜金融業快照無法寫入 | **阻擋合併** | 新條件要求營收、毛利及營業利益三欄都有值，但證券期貨、金控及銀行的解析器固定將 `gross_profit` 設為 `None`。以空快照重現證券業案例，Q1 收益 1,000、營業利益 100，可算出 10% 卻未存檔。Q2 累計收益 2,000、營業利益 300，應反推得 20%，實際回傳空值。應依分類要求適用欄位，允許無毛利科目的快照寫入，同時保留防止缺值覆寫的保護。 [證券期貨解析](/home/user/taiwan-signal/fundamentals.py:1055)、[金控解析](/home/user/taiwan-signal/fundamentals.py:1098)、[銀行解析](/home/user/taiwan-signal/fundamentals.py:1132)、[快照寫入](/home/user/taiwan-signal/fundamentals.py:1309) |
| 中｜既有設計 | **可列後續，不阻擋合併** | 上市 `_f` 接受 `NaN`／`Inf`、影子另行計算與樣本追溯、失敗冷卻與部分成功快取，以及個股首次進入候選時可能缺前季快照。 |

本輪只審閱上一輪報告、`faf15d4` 與 `origin/main...HEAD` 的已提交差異。三態與季度計算以提交差異中的程式片段及記憶體替身重跑，未執行完整測試套件。