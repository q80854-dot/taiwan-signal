請審查 F24C 階段 1a 程式碼 **第 2 版**（執行前程式審查；只讀本機、不連網、不執行任何會連網的指令）。

你第 1 輪審查：docs/research/codex/codex_20261118_f24c_s1a_code_v1_answer.md（需修正後再審）。
範圍文件（使用者已核准）：docs/research/F24C_STAGE1_SCOPE_20261118.md 第 3 版（LF 正規化 SHA-256 b59b9812…f784f9）。

程式（皆已改寫）：
- research/pipeline/datagov_guard.py
- research/pipeline/datagov_guard_release.py（未改）
- research/pipeline/f24c_stage1a.py
- research/pipeline/tests/datagov_stage1a_check.py（離線；162 項全過）

第 1 輪各點處理：
1. R3：除範圍文件的說明文件字樣外，另要求連結文字同時指向 API／開發者（只減不增，「隱私權說明」「使用說明」被排除）；原始 href 有百分比編碼、點路徑、反斜線、//、;、非 ASCII 即排除（不先解析）；去重以小寫並去結尾斜線；R1 的 sitemap 網址也評估（無連結文字→排除）；連結依 <a> 開始標籤順序、新 <a> 結束前一個、script／style 內文字不計。
2. 解壓縮拒絕 unused_data（串接 gzip、尾隨資料）。
3. 連線改用 http.client 分階段：A（create_connection）DNS／連線被拒／連線逾時→暫時失敗，其他→狀態未知；B TLS 失敗、C 送出失敗、D 狀態列／標頭失敗或逾時、E 內文問題→持久停止。不使用 urllib，天然不跟隨、不讀環境代理、無 cookie；測試以正式流程連本機（只換目的位址、略過 TLS），並測環境代理不生效。
4. Location 解析全部在例外保護內；所有結果（含封鎖、暫時失敗）皆在鎖內寫 manifest 結果列。
5. R1 以 strict＋validate 在 fetch 的同一把鎖內完成判定與寫停止紀錄；robots 自行依 RFC 9309 嚴格解析（無法辨識的行、規則在 UA 前、非空無已知指令、crawl-delay 非數值→無法判定→持久停止；最長匹配、同長度保守視為禁止；本 UA 與 * 皆須允許）；其他 4xx（含 404）依優先順序第 5 點持久停止；內文不完整時先看已讀部分是否含拒絕字樣以決定原因。
6. 輸出改為 TS_DATA/datagov/stage1a/{raw/, manifest.jsonl, ledger.json, r3_candidates.json, summary.json}（執行前不得存在）；預定列含主機、方法、預檢、實際送出時刻（間隔等待之後）；保存原始位元組（.raw）與解壓後內容（.body，不同時）。
7. 核准認領在跨程序請求鎖內：重讀核對（consumed 須為 False、核准時間不在未來、有效期 ≤ 7 日、時區）、輸出目錄不得存在、寫入 consumed＋claim_token、建帳；每次送出前再核對認領碼。兩執行緒同時認領測試只有一個成功。
8. 2xx 封鎖頁辨識改為：Cloudflare 驗證特有標記（任何位置）、標題含拒絕／驗證字樣、短頁（可見文字 < 1,500 字）含拒絕／驗證字樣；長篇說明頁引用 rate limit／403／captcha 不停止；一般表單的 recaptcha 不列為特有標記（避免誤判首頁）；依宣告字集解碼，無法解碼→狀態未知。
9. 解除程式補測：稽核寫入失敗、第二處搬移失敗仍禁送、兩個同時解除只有一個搬移。正式執行時若測試掛鉤未復原則拒絕。

請逐項判定第 1 輪 1–9 點是否已解決，並檢查有無新引入的問題；最後一行寫「F24C 階段 1a 程式判定：可執行」或「F24C 階段 1a 程式判定：需修正後再審」。
