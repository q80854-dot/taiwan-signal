# Codex 審查請求：還原順序錯誤（restore_from_drive.py，2026-11-17 電腦端還原演練發現）

> 狀態：**只提出問題與建議修法，程式尚未修改**（使用者指示「先給 Codex 審」）。
> 本文件不含任何金鑰或會員資料。

## 1. 執行到哪裡

依 `PC_SESSION_UPDATE_20261117.md`（第 4 版）：

| 步驟 | 結果 |
|---|---|
| 0 | lock_race_test、regression_restore_backup 都印「全部通過」（後者 40 項） |
| 1 | restore run 取得憑證 `20261116T182656Z_b3ed`；publish：conflict 0、missing_both 0、manifest_extended 3；seed 完成 |
| 2 | delist 0 失敗；fm_more／fm_gap 0 失敗；tpex_extra 261 請求 0 失敗；tpex_chips 10,974 請求 0 失敗 |
| 3 | `fm_completeness_qc.py fm_more`、`fm_gap` 通過；`tpex_completeness_qc.py 2026-11-16` 通過（7 類，missing 0、invalid 0、layout_review 0）；`verify_restore.py` 結束碼 1，sha_mismatch 全部 0，未通過項目與第 1 步相同（見 §5） |
| 4 | `backup.py run`：無變更、無延後；所有 `_pc` 批次經雲端硬碟 API 核對大小一致並 `confirm`；**還原演練比對未通過**（本文件）；排程仍維持停用 |

## 2. 演練結果

演練：空資料夾 `D:\TaiwanSignalData\還原演練` 當 TS_DATA，`TS_EXPECT_HEAD=20261117_140948_01df_pc`。
`restore_from_drive.py run` 成功，憑證 `20261117T070203Z_6066`，17 組封存，177,467 檔（與正式資料夾檔數相同）。

`drill_compare.py` 最後輸出：

```
{"restore_id": "20261117T070203Z_6066", "cert_files": 177467, "missing_in_prod": 0, "differ": 1, "unbacked_in_prod": 0, "examples": {"missing": [], "differ": ["twse_pc/twse_raw/manifest.jsonl"], "unbacked": []}}
演練未通過
```

## 3. 原因（已用實際檔案查證）

| | 大小 | SHA-256 前 16 碼 | 行數 |
|---|---|---|---|
| 演練版 `twse_pc/twse_raw/manifest.jsonl` | 855,537 | ADB6A0268EB56A15 | 2,873 |
| 正式版 | 855,863 | 42641A4889ADF2D5 | 2,874 |

- 正式版前 2,873 行與演練版逐字相同，只多最後 1 行：`halt_2011`（2026-11-14 從證交所 TWTAWU 抓取的真實紀錄）。
- 帳本 `ledger.json` 記錄此檔 = 855,863 bytes、sha `42641a48…`，所在批次 `20261117_040420_18dc_pc`。
- 該批次的 `files.jsonl` 確實列出此檔（同大小、同 sha），封存內也有此檔；雲端檔案大小已核對。
- **但 `run()` 先套用全部 tar 批次（CLOUD_SETS ＋ pc_batches()），最後才呼叫 `stage_pc(stage)`**（restore_from_drive.py 第 289–330 行），
  `stage_pc` 以 `extractall` 解開 11/14 上傳的 `twse_raw_part*.zip`，其中舊版 manifest 覆蓋了 18dc 批次寫入的新版。
- 演練紀錄的步驟順序也證實：所有 `merge/extract` 之後才是 `pc_extract`（pit_upload.zip、twse_raw_part01–15、isin_raw.zip）。

影響範圍（已全面查過）：
- CLOUD_SETS 的 6 個封存都沒有 `twse_pc/` 路徑。
- 舊格式 `_pc` 批次（1559、1643、1758、1959、2159、2359、0037）中只有 1643 含 `twse_pc/`，且都在 `twse_pc/pit_raw/`，與 zip 的目的地（`twse_pc/pit`、`twse_pc/twse_raw`、`twse_pc/isin_raw`）不重疊。
- 新格式 `_pc` 批次（有 files.jsonl）與 zip 內容重疊的路徑：**全部只有 1 個**，就是此 manifest。
- 所以目前真的從雲端還原時，只會少掉 halt_2011 這 1 筆 manifest 紀錄（資料檔本身在）；其他 177,466 檔正確。
- 第 1 步正式還原沒有受害：當時雲端尚無 18dc，publish 依設計把正式版判為 manifest_extended 並保留。

## 4. 建議修法（待審，尚未套用）

語意：11/14 上傳的電腦端 zip 是「底」，之後的 `_pc` 增量批次（含移除清單）應疊在它上面。

```python
# run() 內，原本：
#   sets = [x + (None, []) for x in CLOUD_SETS] + pc_batches()
#   for ... in sets: <合併、驗證、解壓、files.jsonl 核對、套用移除>
#   stage_pc(stage)
# 改為：
def apply_set(stage, rel, stem, mode, want, fj, deleted, chain, skipped_control): ...  # 原迴圈內容原封不動搬入
for s in [x + (None, []) for x in CLOUD_SETS]:
    apply_set(stage, *s, chain, skipped_control)
stage_pc(stage)                       # 電腦端底稿：放在雲端完整／增量之後、_pc 增量之前
for s in pc_batches():
    apply_set(stage, *s, chain, skipped_control)
```

附帶建議：
1. `stage_pc` 解壓前記錄「zip 內路徑已存在於暫存區」的數量（新順序下應為 0；不為 0 時寫進 log 與憑證，方便日後查）。
2. 新回歸測試：建一個 zip 底稿與一個 `_pc` 批次，兩者都含同路徑 `twse_pc/twse_raw/manifest.jsonl`（批次版本較新），
   斷言還原結果是批次版本；並測批次的移除清單能移除 zip 內的檔案。
3. 修正後在 Windows 重跑 lock_race_check、regression_restore_backup，全部通過後重做演練（同一個空資料夾流程）與 drill_compare。

## 5. verify_restore 結束碼 1 的明細（與第 1 步相同，皆補抓前即存在）

- `twse_pc（對照還原憑證）: official_pc_mismatch` — 即本文件的 halt_2011 manifest（正式版較新）。
- `fm/backer_market: ok_but_missing_file 3` — 3 個查無資料的空資料集。
- `fm/market: last_not_ok_no_file 38`。
- `fm: file_without_manifest 202`（92 corp_actions 相關＋110 無法驗證）。
- `pc_in/p01`、`pc_in/p15`：部分複本（ok_but_missing_file、last_not_ok_no_file）。
- `twse_pc/pit: ok_but_missing_file 4632、file_without_manifest 19`。
- `twse_pc/twse_raw: last_not_ok_no_file 366`。
- 所有資料夾 sha_mismatch＝0、read_error＝0。

## 7. 後續（2026-11-17 16:40 補記）：使用者指示先依第 4 節修正，請 Codex 事後覆核

- 修正已套用（commit 3c1106d）：`run()` 改為「CLOUD_SETS → stage_pc → pc_batches()」；`pc_extract` 紀錄新增 `overwrote_existing`。
- 回歸測試新增 W1–W4（批次新版不被 zip 蓋回、批次移除清單可移除 zip 檔、zip 解壓時無既有同名檔、演練比對通過）。
  舊版程式跑：W1–W4 全部失敗；新版：全部通過（共 44 項）。lock_race_check：normal／stale 各 240 次、違反互斥 0，全部通過。
- 重做演練（新空資料夾；第一次的演練資料夾改名保留 `還原演練_第1次_未通過_20261117`）：
  憑證 `20261117T075545Z_c1cb`，17 組、177,467 檔；所有 `pc_extract` 的 `overwrote_existing`＝0。
  ```
  {"restore_id": "20261117T075545Z_c1cb", "cert_files": 177467, "missing_in_prod": 0, "differ": 0, "unbacked_in_prod": 0, ...}
  演練通過
  ```
- 兩個排程已重新啟用（Backup_2h 下次 17:58、Daily_2337 下次 23:37）。
- 請 Codex 覆核 3c1106d；若要改用「stage_pc 遇到已存在且不同的檔即失敗」等其他做法，請指示。

## 8. 下一階段：請 Codex 先討論，再開始整理策略與研究設計

使用者指示順序：確認資料正確 → 看策略 → 測試；並要求**先與 Codex 討論完才開始整理策略**。研究設計定案前不做任何模型訓練或回測。
請 Codex 指示：
1. 資料階段（§5 的既有缺口、各資料集 empty_unresolved 逐日說明＝「B 階段」）是否須先完成，才進入策略整理。
2. 策略整理的範圍與順序：要先盤點現有線上策略（LIVE16／冠軍設定，只讀不改），還是直接從研究設計四項（標籤、PIT、交易帳本、成功標準）著手。
3. 策略整理的產出格式（例如 `docs/research/` 下的哪份文件、需要哪些欄位與證據）。
4. 遺失的 `train/e3_prereg.md`（不重寫）在研究設計中如何處理。

## 6. 請 Codex 決定（原始提問，§7 為事後補記）

1. 第 4 節修法是否核准（或改用其他方式，例如 stage_pc 對已存在且不同的檔改為失敗）。
2. 排程（TaiwanSignal_Daily_2337、TaiwanSignal_Backup_2h）目前停用中。此錯誤只影響「從雲端還原」，不影響抓取與備份；
   是否可先重新啟用，還是等修正後演練通過再啟用。
3. §5 各項是否需要在進入研究設計前另外處理。
