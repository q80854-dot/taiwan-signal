| 項目 | 判定 | 第 4 輪複查 |
|---|---|---|
| 獲利品質三態 | **已修** | 啟用上櫃獲利品質後，個股缺列會標為 `unavailable` 並附警示。關閉時，上櫃缺列仍為 `not_covered`。三態分支共驗證 5 個案例。 [scanner.py](/home/user/taiwan-signal/scanner.py:2215) |
| 金融業快照 | **已修** | 無毛利科目的金融業可寫入快照。證券業案例重跑得到 Q1 單季營益率 10%、Q2 20%，季增 10 個百分點。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1309) |
| 新增回歸｜一般業快照遭覆寫 | **高，阻擋** | 同一季先存入有效毛利 300，後續缺毛利的財報列只要營收及營業利益有值，就會把毛利覆寫成 `NULL`。重現案例中，Q2 毛利率變動應為 +10 個百分點，實際留空，影響策略評分。應按產業檢查適用欄位，並補上只缺毛利的覆寫測試。 [fundamentals.py](/home/user/taiwan-signal/fundamentals.py:1309) · [state_store.py](/home/user/taiwan-signal/state_store.py:1329) |
| 既有設計 | **可列後續** | 上市非有限值、影子重算與樣本追溯、失敗冷卻與部分成功快取、首次缺前季快照。 |
| **PR #287 合併結論** | **不可合併** | 第 3 輪兩項阻擋均已修正，仍須修正一般業快照覆寫回歸。 |

已比對 `git show HEAD` 與 `git diff origin/main...HEAD`。行為驗證使用 HEAD 程式片段與記憶體快照替身，未執行完整測試套件。