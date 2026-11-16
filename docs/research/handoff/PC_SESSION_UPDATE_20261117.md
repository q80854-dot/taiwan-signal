# 給電腦端工作階段：程式修正通知（2026-11-17，依 Codex 計畫審查第 1 輪）

請先 `git pull`，再依下列項目檢查已做過的步驟。所有修正都已在雲端以模擬資料測試。

| 程式 | 修正 | 你需要做的 |
|---|---|---|
| restore_from_drive.py | merge：SHA-256 與 README 不符時**不再成為正式封存**（改名 .UNVERIFIED）；找不到分卷也算失敗。extract：解壓前重新核對每個封存的 SHA-256，不符就停止、不跳過。pc()：pit_upload 驗證失敗不發布。新增 `20261116_2337`（fm_daily 11/16）到還原清單。任何失敗 → 非零結束碼 | 看 `_restore/restore_log.jsonl`：之前每一筆 merge／pc_merge 的 ok 是否都是 true。只要有一筆 false 卻已解壓，回報並重做該組。補還原 20261116_2337。 |
| verify_restore.py | 自動找出所有含 manifest 的資料夾（不再只靠固定清單，新增 fm_daily）；同名不同格式（.json 與 .json.gz）**全部都驗**；任何不一致 → 非零結束碼 | 重跑一次，貼出最後一行（全部通過／未通過清單）。 |
| backup.py | 批次名含秒＋隨機碼，已存在就停止；**本機封存永久保留**在 `_backup/archives/`（不再刪）；新增 `batches.jsonl` 狀態（copied_to_sync_folder → remote_confirmed）與 `confirm` 指令；seed 只認與 `_restore/tree` 逐位元組相同的檔案 | 之前的批次在 `batches.jsonl` 沒有紀錄：請列出 `02_每日增量備份` 下所有 `_pc` 批次的資料夾名與封存大小，雲端工作階段會用雲端硬碟 API 逐一確認已上傳。若之前用過 seed，回報 seed 了幾個檔、當時 `_restore/tree` 是否還在。 |
| fm_daily.py | 逐日資料驗證每列日期＝查詢日；0 列不立即定案（10 個交易日內每次重查）；HTTP 402 例外也等待；改用全期交易日曆（跨年不漏） | 無（下次每日執行自動生效）。 |
| fm_more.py | 應抓代號改為 PriceAdj 代號 ∪ TaiwanStockInfo（上市櫃）∪ TaiwanStockDelisting，寫 `fm_more/universe.json`；有失敗 → 非零結束碼 | 會多抓一些代號（約數百個 × 2 資料集），屬正常。 |
| fm_gap.py | 有失敗 → 非零結束碼 | 無。 |
| fm_completeness_qc.py | 應有天數用規格起始日（不再用第一個實有檔）；規格有但完全沒檔的資料集也列出；逐檔資料集對 universe.json 列出缺少／多出的代號 | 補抓完後重跑。 |
| tpex_chips.py | 終止上櫃：每年原始回應存檔（manifest 雜湊可驗），今年每次重抓並以抓取日命名；delist_all 由原始回應重建；已存在的 .json（還原原檔）視為已抓；有失敗 → 非零結束碼 | 舊的 delist_all.json.gz 保留不刪，下次執行會重建（先把舊檔改名為 delist_all_舊版_20261116.json.gz 保留）。 |
| run_fetch.ps1 | 失敗也先備份已抓到的部分，但有任何失敗就**不宣告完成**、以非零結束碼結束 | 無。 |

尚未修、之後處理（不擋目前的還原與補抓）：抓取速率的跨程式共同上限、備份鎖改用程序存活判斷、tpex_extra 的表格欄位契約驗證、月營收／財報更早期間的更正回查。

研究設計部分（標籤、PIT、資料切分、成功標準）正在改總計畫 v2，**定案前不要開始任何模型訓練或回測**。
