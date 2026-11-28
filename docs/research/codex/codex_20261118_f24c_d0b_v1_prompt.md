請一併審查 F24C **D0-b 範圍文件** 與 **D0-a／D0-b 程式**（執行前審查；只讀本機、不連網、不執行會連網的指令）。

背景：1a 於 TLS 交握階段 SSLCertVerificationError 停止（docs/research/F24C_STAGE1A_RESULTS_20261118.md 第 2 版，你第 2 輪同意：先 D0-a 離線補記錄，再提 D0-b 範圍）。
使用者已於對話中回覆「同意解除並診斷」，條件是 D0-b 範圍經你審過。

檔案：
- 範圍：docs/research/F24C_D0B_SCOPE_20261118.md（第 1 版）
- D0-a：research/pipeline/datagov_guard.py（新增 tls_context：CERT_REQUIRED＋check_hostname 否則拒絕；tls_error_info／tls_reason：verify_code、verify_message、例外字串、OpenSSL、verify_flags；B 階段失敗寫入 info["tls_error"] 與停止原因；_ctx_factory 測試掛鉤）、research/pipeline/f24c_stage1a.py（結果列含 tls_error；正式入口加查 _ctx_factory）
- D0-b：research/pipeline/f24c_d0b_tls_probe.py（EXPECTED_SHA 待範圍定稿後填入）
- 測試：research/pipeline/tests/f24c_d0b_check.py（30 項全過；openssl 產生測試 CA 與 data.gov.tw 憑證、本機 TLS 伺服器）、research/pipeline/tests/datagov_stage1a_check.py（185 項全過）

請判定：
1. 範圍文件 §7 的 1–4。
2. 程式是否忠實實作範圍：1 次連線、不重試、驗證保持開啟、不送任何 HTTP 位元組、核准一次性認領、TLS 失敗寫停止紀錄、成功保存憑證鏈、正式入口防呆。
3. D0-a 是否不改變 1a 既有行為（除記錄更詳細外）、有無新問題。
4. 測試是否足夠。
最後一行寫「F24C D0-b 判定：可執行」或「F24C D0-b 判定：需修正後再審」。
