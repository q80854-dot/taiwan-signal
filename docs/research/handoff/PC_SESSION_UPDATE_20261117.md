# 給電腦端工作階段：程式修正通知（2026-11-17，第 2 版；依 Codex 計畫審查第 1、2 輪）

**請先 `git pull`。** 本次改動很大，舊的還原樹、備份帳本與 QC 結果都要用新版重新產生。所有改動已在雲端以模擬資料測試（含失敗情境）。

## 一、先停下正在跑的抓取（不要同時跑兩份）
正在跑的 fm_more／fm_gap／tpex_* 用的是舊版程式（啟動時已載入記憶體，pull 不會改變它）。請讓它們自然跑完或停下，
確認沒有任何 python 程序在寫 TS_DATA 之後，再用新版重跑（新版會驗證既有檔案，不合格的搬到 _quarantine 後重抓，已完成的跳過）。

## 二、新的還原流程（取代之前的 merge／extract／pc）
1. `python research/pipeline/restore_from_drive.py run`
   全新空暫存區、封存雜湊寫死並與 README 交叉核對、依序解開（含你之前做的 `_pc` 批次）、證交所電腦端資料先驗後解、
   全部成功才寫 RESTORE_CERT.json 並發布為 `_restore/tree_<ID>`。失敗會留下 `staging_<ID>/FAILED.txt`，貼給我。
2. `python research/pipeline/restore_from_drive.py publish`：搬進 TS_DATA；內容不同的檔不覆寫、列衝突、非零結束。
3. `python research/pipeline/backup.py seed`：只把與還原憑證逐檔相同的檔記為已備份。
   之前用舊版 seed 的帳本：請把 `_backup/ledger.json` 改名保留（ledger_舊版_20261116.json），再跑 seed。
4. `python research/pipeline/verify_restore.py`：每份 manifest 獨立核對；貼出最後的「全部通過／未通過」清單。

## 三、補抓（新版）
`run_fetch.ps1 -Lane finmind`（fm_more → fm_gap）、`run_fetch.ps1 -Lane tpex`（tpex_extra → tpex_chips）。
- fm_more 會先建母體快照（universe/），逐檔代號變多（聯集）；每筆紀錄記快照 ID。
- 櫃買改用標題契約選表（2008～2026 七個日期實測全部符合）；終止上櫃每年原始回應存檔。
- 0 列回應記 empty_unresolved（不等於確認無資料）；失敗以非零結束碼回報，執行器不會再說「完成」。
跑完：`python research/pipeline/fm_completeness_qc.py fm_more`、`... fm_gap`，貼最後一行。

## 四、備份新規則
- 每批附 files.jsonl 與 batch.json（父批次鏈）；本機封存永久保留。
- 之前已上傳的舊 `_pc` 批次：列出每個批次資料夾名與 .tar.xz 大小給我；我用雲端硬碟 API 查檔案 ID 與大小後，
  你再執行 `backup.py confirm <批次> <檔案ID> <大小> cloud-claude` 登記。

## 五、還原演練（閘門 A 必要）
全部補抓與備份完成後：另設一個空資料夾當 TS_DATA（例如 桌面\TaiwanSignalData\還原演練），跑 restore_from_drive.py run，
把它的 RESTORE_CERT.json 逐檔清單與正式 TS_DATA 對照（憑證內每個檔都要在正式 TS_DATA 存在且雜湊相同；正式有但憑證沒有的＝未備份），結果貼給我。

## 六、仍禁止
研究設計（標籤、PIT、交易帳本、成功標準）尚未定案前，**不要開始任何模型訓練或回測**。
