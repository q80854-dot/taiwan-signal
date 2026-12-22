# 資料庫備份與還原（2026-12-22，決策項 7）

結論：正式資料庫 `taiwan-signal-pg`（Render Postgres，Basic-1gb 付費方案，新加坡）已有 Render 內建的
時間點還原（PITR），不需要另外寫備份程式；另外每月手動匯出一次留存。依據：
[Render 文件 Postgres backups](https://render.com/docs/postgresql-backups)（2026-12-22 讀取）。

## Render 內建能力

| 項目 | 內容 |
|---|---|
| 時間點還原（PITR） | 付費資料庫自動持續備份；可還原到過去 3 天（Hobby 工作區）或 7 天（Pro 以上）內任一時點，不能選最近 10 分鐘內 |
| 還原方式 | 建立**新的**資料庫執行個體（新執行個體會另計費，確認後把服務的 `DATABASE_URL` 指過去，再刪除或暫停舊的） |
| 邏輯匯出 | Dashboard → 資料庫 → Recovery → Create export，手動觸發；檔案為 `.dir.tar.gz`，Render 只保留 7 天，要自己下載保存 |
| 限制 | 新執行個體會複製原本的 IP 白名單；同時間只能有一個匯出在跑 |

## 站主要做的事

1. 到 Render Dashboard 的 Workspace 設定確認方案是 Hobby 還是 Pro，決定還原時間窗是 3 天還是 7 天。
2. **每月第一個週末**（休市時）在 Recovery 頁按 Create export，下載後存到自己的雲端硬碟或隨身碟。
   匯出檔包含全部資料表（含會員資料），只供還原用途，不開啟、不分享。
3. 出事時（資料被誤刪、表損毀）：先在維運中心記下發生時間 → Recovery 頁選擇事發前的時點做 PITR →
   等新資料庫可用 → 在 Render 服務環境變數把 `DATABASE_URL` 換成新資料庫的 Internal URL → 服務重啟後檢查
   系統健檢的「資料庫連線與完整性」「資料庫讀寫」兩項為正常 → 確認無誤再刪除舊資料庫。

## 不做的事

- 不另外把資料表匯出到 Telegram 或 Google Drive：會員自選股屬於每人私有資料，自動匯出到站主可直接開啟的地方會違反「站主也不看」的規則。
- 不更動資料庫 IP 白名單。
- `taiwan-signal-pg-upgrade-clone-*` 不在此流程內，不查詢、不刪除。
