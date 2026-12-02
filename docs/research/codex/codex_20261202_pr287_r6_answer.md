| 核對項目 | 判定 | 第 6 輪複查 |
|---|---|---|
| 第 5 輪阻擋：財報修正版本混用 | **已修** | Q2 累計營收由 2,000 修正為 2,500 且缺毛利時，HEAD 保留原快照，單季毛利率與季增均留空，單季營益率仍按修正值算為 20%。上一輪誤算的毛利率季減 3.33 個百分點已消除。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1310) |
| 本輪新增評分錯誤 | **未發現** | 僅營業利益修正時也會停用舊毛利。營收與營業利益均相同時，仍可沿用已存毛利，原案例的 Q2 毛利率季增維持 10 個百分點。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1313) |
| 跨季反推與版本辨識 | **可列後續** | 缺毛利的修正版保留舊快照，下一季沿用舊累計值反推時，單季毛利率、營益率及其趨勢可能偏移。若修正只涉及毛利，現有欄位也無法辨識版本，毛利率趨勢可能沿用舊值。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1313) |
| **PR #287 合併結論** | **可合併** | 上輪阻擋已排除，本輪未發現新增的評分錯誤。 |

已比對 `git show HEAD` 與 `git diff origin/main...HEAD`，並以記憶體快照重現關鍵案例。未執行完整測試套件，未開啟 `members.py`。