請審查 F24C 階段 1a 程式碼 **第 3 版**（執行前程式審查；只讀本機、不連網、不執行會連網的指令）。

你第 2 輪審查：docs/research/codex/codex_20261118_f24c_s1a_code_v2_answer.md（需修正 6 點）。
範圍文件：docs/research/F24C_STAGE1_SCOPE_20261118.md 第 3 版（使用者已核准）。
程式：research/pipeline/datagov_guard.py、f24c_stage1a.py、datagov_guard_release.py（未改）、tests/datagov_stage1a_check.py（離線 179 項全過）。

第 2 輪 6 點處理：
1. robots 規則正規化（normalize_pattern）：%XX 為未保留字元則還原（%64→d），其餘 %XX 大寫；非 ASCII 依 UTF-8 編碼；格式錯誤的 % → 無法判定（持久停止）。請求路徑不含 %（預檢拒絕），故殘留 %XX 的規則只對應保留／非 ASCII 字元、不會匹配本程式請求。具體度改為字面字元數（不計 * 與結尾 $），同具體度保守視為禁止。補測 /%64eveloper、%2F 不還原、格式錯誤 %、萬用字元具體度。
2. 間隔：_pace_connect（連線嘗試之間 ≥3 秒）＋ _pace_send（連線完成、TLS 之後、putrequest 之前，量 GET 實際送出時刻 ≥3 秒）。新增 on_sending 回呼在送出前寫 sending 列（實際送出時刻），失敗則不送 GET。補測：第 1 次連線慢 5 秒、回應快、第 2 次連線快 → 兩次 GET 送出仍相隔 ≥3 秒。
3. _visible／_title 以 html.unescape 解碼字元參照；_marks_in 同時比對原文與解碼後文字。補測 Access&#32;denied 標題、數字參照「拒絕存取」短頁。
4. _read_limited 改為分段 read1（有多少先拿多少），中斷／逾時保留已讀內容；不完整內文依宣告字集解碼、必要時先解壓已讀部分再辨識拒絕字樣。補測：讀到一半逾時保留 >64KB 並以拒絕為原因、big5 不完整、gzip 不完整。
5. 核准時間：移除 5 分鐘寬限與 1 秒寬限；要求 approved ≤ now、approved < expires、expires − approved ≤ 7 日。補測未來 2 秒、7 日又 1 微秒、相等、恰好 7 日通過。（真實核准紀錄 expires＝approved＋7 日整。）
6. 正式入口 run() 不接受任何參數，測試掛鉤（_TARGET、_TLS、_create_connection）未復原一律拒絕，移除環境變數放行；離線測試改用 _run_impl(...) 注入暫存路徑。補測三個掛鉤各自未復原（並設舊環境變數）皆拒絕。

請逐項判定第 2 輪 1–6 點是否已解決，並檢查有無新引入的問題；最後一行寫「F24C 階段 1a 程式判定：可執行」或「F24C 階段 1a 程式判定：需修正後再審」。
