請審查 F24C 階段 1a 程式碼 **第 4 版**（執行前程式審查；只讀本機、不連網、不執行會連網的指令）。

你第 3 輪審查：docs/research/codex/codex_20261118_f24c_s1a_code_v3_answer.md（需修正 2 點，其餘 4 點已解決）。
程式：research/pipeline/datagov_guard.py、f24c_stage1a.py、tests/datagov_stage1a_check.py（離線 183 項全過）。

第 3 輪 2 點處理：
1. 間隔：_pace_send 拆為 _wait_send（只等待）與 _mark_sent（更新基準）。順序：_wait_send → on_sending（寫送出前紀錄）→ 再 _wait_send（補足紀錄耗時）→ _mark_sent → putrequest…endheaders → 再 _mark_sent（送出完成時刻為下次基準，較保守）→ info["sent_utc"]＝送出完成時刻；送出失敗也 _mark_sent。sending 列註明為送出前紀錄、實際完成時刻見 result 列 sent_utc。補測：第 1 次 on_sending 耗時 5 秒、回應與第 2 次連線皆快，以 endheaders 完成時刻量兩次 GET 間隔 ≥3 秒。
2. _decompress 改為分段解壓並回傳 (body, 問題, 已解出部分)；任何問題（不完整、尾隨、串接、超限、zlib 錯誤）都保留已解出內容。_exchange 遇解壓問題時，若已解出部分（依宣告字集寬鬆解碼）含拒絕／驗證字樣，以封鎖為原因，否則狀態未知。_partial_text 也改用同一分段解壓。補測：HTTP 完整（Content-Length 正確）但 gzip 缺 trailer 且含 Access denied → 以拒絕為原因；gzip 中途損壞 → 保留已解出部分並辨識；gzip 不完整無拒絕內容 → 狀態未知。

請判定這 2 點是否已解決、有無新引入問題；最後一行寫「F24C 階段 1a 程式判定：可執行」或「F24C 階段 1a 程式判定：需修正後再審」。
