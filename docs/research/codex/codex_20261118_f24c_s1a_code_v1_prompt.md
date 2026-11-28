請審查 F24C 階段 1a 程式碼（執行前程式審查；只讀本機、不連網、不執行任何會連網的指令）。

範圍文件（使用者已核准，LF 正規化 SHA-256 b59b9812605353ca75914d6bcd8b5294b3f65a553643d9525d717b6670f784f9）：
docs/research/F24C_STAGE1_SCOPE_20261118.md 第 3 版。核准紀錄稽核副本：docs/research/F24C_STAGE1A_APPROVAL_20261118.json。

程式：
- research/pipeline/datagov_guard.py（守門：白名單預檢、不跟隨重新導向、判定優先順序、停止紀錄兩處、跨程序鎖、讀取限制與壓縮、間隔）
- research/pipeline/datagov_guard_release.py（解除）
- research/pipeline/f24c_stage1a.py（1a 主程式：核准核對與消耗、計數帳、R1/R2/R3、R3 選取規則、manifest）
- research/pipeline/tests/datagov_stage1a_check.py（離線測試，本機 127.0.0.1 伺服器＋假連線器；96 項全過）
參考：research/pipeline/tpex_guard.py、tpex_guard_release.py。

請逐項判定程式是否忠實實作範圍文件：
1. §2 共同條件與 R1/R2/R3（含 R3 選取規則五點）是否完全一致，有無可送出範圍外請求的路徑。
2. §3 額度（≤8 含重試）、間隔 ≥3 秒、5,242,880 位元組讀取時限制與壓縮前後限制。
3. §4 連線方式（UA 逐字、無 cookie、無環境代理、Accept-Encoding identity、無 JavaScript、無金鑰）。
4. §5 不跟隨重新導向、Location 解析與封鎖主機檢查、R1/R2/R3 各自處置。
5. §6 判定優先順序（封鎖→已收狀態列後不完整/無法判定→R1 任何失敗→暫時失敗限未收狀態列或完整 5xx→其他未知持久停止）、停止紀錄兩處、可寫確認、同一跨程序鎖、BaseException、與 tpex_guard 分離、解除程式。
6. §7 保存（本機檔名、manifest 預定列與結果列、只當資料）。
7. §9 核准核對（雜湊、逾期、消耗）、送出前消耗、寫入失敗不送、中止不續跑、重啟不重置。
8. 測試是否足以支撐上述；有無遺漏的必要測試。
9. 任何會導致誤判封鎖（例如說明頁提到 rate limit）或漏判封鎖的問題。
最後一行請寫「F24C 階段 1a 程式判定：可執行」或「F24C 階段 1a 程式判定：需修正後再審」。
