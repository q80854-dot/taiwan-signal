# 給電腦端工作階段：執行順序（2026-11-17，第 4 版；依 Codex 計畫審查第 1～4 輪）

> 本文件取代第 1～3 版，也取代 HANDOFF_PC_20261116.md 附錄裡的舊程式說明（舊附錄停用）。
> **2026-11-17 Codex 第 8 輪審查：批准依本文件執行 A（還原、補抓、備份、演練）與 B 校對；模型訓練與回測仍未放行。**

## 第 0 步：停下一切寫入
1. 停用 Windows 工作排程器中本專案的所有排程（每日 23:37、每 2 小時備份）——停用，不刪除。
2. 讓正在跑的 python 抓取程式結束或停止；確認沒有任何 python 程序在寫 TS_DATA。
3. `git pull`。
4. **先在這台 Windows 電腦上跑兩個測試**（Windows 的檔案鎖分支尚未實測）：在 `research\pipeline` 下執行
   `python tests\lock_race_check.py %TEMP%\ts_lock_test` 與 `python tests\regression_restore_backup.py %TEMP%\ts_regress`（資料夾須不存在或為空），
   兩者最後都要印「全部通過」。任何失敗：停下，把輸出貼給雲端工作階段。

## 第 1 步：還原到全新暫存區並發布（取代之前所有 merge／extract／pc／seed 的結果）
1. 把舊的備份帳本與還原結果**搬到 TS_DATA 之外**保留（不刪；留在 TS_DATA 內會被當成資料再備份、污染核對）：
   在 `桌面\TaiwanSignalData\` 下建 `舊版保留_20261116\`，把 `抓資料\_backup\` 與 `抓資料\_restore\` 整個資料夾搬進去。
2. `python research/pipeline/restore_from_drive.py run` → 成功會印 certified；失敗把 `staging_*/FAILED.txt` 貼給我。
3. `python research/pipeline/restore_from_drive.py publish` → 預檢有 conflict 或 missing_both 會完全不動正式資料夾並停止：
   **不要自行覆寫或拼接**，把 conflict_examples 貼給我。正式資料夾裡較新的 manifest（以還原版為開頭、後面多了紀錄）會自動保留。
4. `python research/pipeline/backup.py seed`（只認還原憑證；同時登記第一個新批次的基底）。
5. `python research/pipeline/verify_restore.py` → 貼最後一行。

## 第 2 步：補抓（同一時間每個資料夾只會有一支程式在寫；每支程式持有資料夾鎖）
1. `python research/pipeline/tpex_chips.py delist`（先更新櫃買終止上櫃名單；母體快照需要它）。
2. `python research/pipeline/tpex_daily.py`（櫃買每日行情補到最新已收盤日）。
3. 兩條線可同時跑：`run_fetch.ps1 -Lane finmind`（fm_more → fm_gap，fm_more 開頭會建母體快照並記在 runs/）、
   `run_fetch.ps1 -Lane tpex`（tpex_extra → tpex_chips）。每支跑完會備份；正在寫的資料夾備份會延到下一批。
4. 任何一支以非零結束碼結束：重跑同一指令即可續抓（已完成的會驗證後沿用；不合格的會隔離後重抓）。

## 第 3 步：檢查
`python research/pipeline/fm_completeness_qc.py fm_more`、`... fm_gap`、`python research/pipeline/tpex_completeness_qc.py <截止日>`（截止日＝第 2 步抓取當天的最新已收盤交易日，不給則自動取同值；之後的檔另列 after_end）、
`python research/pipeline/verify_restore.py`，各貼最後一行。完整報告在 `<TS_DATA>/qc/` 與各資料夾的 completeness_qc.json。

## 第 4 步：最終備份與還原演練（閘門 A）
1. 確認沒有任何抓取程式在跑 → `python research/pipeline/backup.py run`（這一批不應有 deferred）。
2. 把 `02_每日增量備份` 下所有批次資料夾名稱與 .tar.xz 大小列給我；我用雲端硬碟 API 查檔案 ID 與大小，
   你再逐批執行 `python research/pipeline/backup.py confirm <批次> <檔案ID> <大小> cloud-claude`。
3. 還原演練：另設空資料夾 `桌面\TaiwanSignalData\還原演練`，以它為 TS_DATA，並設 `TS_EXPECT_HEAD=<雲端核對過的最新批次>` 跑 `restore_from_drive.py run`；
   再跑 `python research/pipeline/drill_compare.py <演練資料夾> <正式 TS_DATA>`（排除規則與備份相同），貼最後一行。
4. 重新啟用排程。

## 仍禁止
研究設計（標籤、PIT、交易帳本、成功標準）定案前，不要開始任何模型訓練或回測。
