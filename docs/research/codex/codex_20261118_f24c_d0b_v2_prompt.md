請審查 F24C D0-b 範圍文件與 D0-a／D0-b 程式 **第 2 版**（執行前審查；只讀本機、不連網、不執行會連網的指令）。

你第 1 輪：docs/research/codex/codex_20261118_f24c_d0b_v1_answer.md（需修正）。
範圍：docs/research/F24C_D0B_SCOPE_20261118.md 第 2 版（對照見 §8）。
程式：research/pipeline/f24c_d0b_tls_probe.py、research/pipeline/datagov_guard.py；測試 research/pipeline/tests/f24c_d0b_check.py（45 項全過）、tests/datagov_stage1a_check.py（185 項全過）。

第 1 輪處理：
1. 連線改為 _getaddrinfo 1 次、只取 infos[0]、socket.socket＋settimeout＋connect 1 次；失敗不換位址、不重試。測試：DNS 回傳 2 位址、第 1 個被拒 → 第 2 個 accepts=0、DNS 只解析 1 次；DNS 失敗、空清單、位址無效。
2. save_then_trip：保存失敗仍 G.trip（原因附保存失敗）。測試：TLS 失敗／DNS 其他錯誤／連線其他錯誤 × result.json 寫入失敗 → 仍寫兩處停止紀錄。
3. 範圍 §5 補 --by 與「範圍雜湊＝Codex 定稿版＝EXPECTED_SHA＝核准紀錄」三方核對；EXPECTED_SHA 於本輪判可執行後以定稿雜湊填入（目前占位值會使程式拒絕執行）。
4. 範圍 §6 補 H6 與「本次結果不必然證明 1a 當時根因」。
5. 空鏈 → tls_ok_chain_empty；鏈取得／保存失敗 → tls_ok_chain_save_failed（含 chain_error）；D0-a 保存例外字串全文、不安全 context 也記 tls_error（type=UnsafeContext）。
6. 補測：兩個獨立程序（subprocess）競爭同一核准只有一個認領；核准未來時間、>7 日、缺時區；計數帳寫入失敗不連線；_getaddrinfo 測試掛鉤未復原時正式入口拒絕。

請判定是否已解決、有無新問題；最後一行寫「F24C D0-b 判定：可執行」或「F24C D0-b 判定：需修正後再審」。
