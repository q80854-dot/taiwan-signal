第 3 輪要求的程式修正已落實，唯讀審查未發現本輪引入的判定錯誤。測試仍缺一個能驗收失連統計修正的反例。

| 項目 | 審查結果 |
|---|---|
| `link_conflict` 範圍 | 程式只納入無區段外鍵且 `market is None` 的 `link_conflict` 終止事件。1121 與 1123 的同日案例分別驗證納入與排除。 |
| 失連統計 | 新欄位正確要求快照有該代號、其餘區段連結條件成立，且所有衝突都來自這類終止事件。說明也清楚標示採區段口徑。 |
| 帶日期轉板 | 1122 的代理日在快照日後，也不會觸發 `transfer_overlap`，因此精確斷言 `["transfer:E15"]` 能驗證採用了 `effective_date`。1124 與 1120 分別覆蓋帶日期及無日期轉入本區段的差異。 |
| T3 閘門 | 端到端案例強制 T1、T2 通過，隔離出 T3 `not_computable` 對 `dev_trial_allowed` 的影響。單元測試另覆蓋全數通過及任一門檻失敗。 |
| 年平均與 `halt_path` | 年平均以測試日曆 `CAL` 取分母，另有零觀測日案例。`halt_path` 依逐列納入結果獨立核對各變體的路徑計數。 |
| 日曆 | §2、§14 第 46 項與實作一致。程式直接讀取 `cal_util.CACHE` 一次，指紋核對、完整雜湊與日期解析都使用該次讀取的位元組。 |

**驗收缺口在 1125。** 它沒有上市區段，所以無法進入 `lc_hit`。即使移除程式中的 `f["isin"] is not None`，現有統計斷言仍會通過。請讓 1125 有唯一上市區段、末日為 `2026-11-13`、身分條件成立，且仍無 ISIN 快照。保留窗口內的 `E18`，斷言該區段有 `termination:E18`、逐列為 `snapshot_absent`，命中區段數增至 2，而失連區段數維持 1。這樣才能直接驗收本輪新增的快照存在條件。 [統計實作](/C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:415) · [現有測試](/C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:265)

另有一處欄名歧義。`link_conflict_terminations_twse_or_unknown` 現在只計市場未定的事件，欄名仍暗示包含 `twse`。 [事件統計欄位](/C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:422)

本輪只讀本機檔案。135 項通過採用你提供的結果，測試腳本會寫入暫存目錄，因此未重跑。

F26-P2 程式判定：需修正後再審