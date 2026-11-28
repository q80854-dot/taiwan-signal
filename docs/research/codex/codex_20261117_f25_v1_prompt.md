你是台灣股市研究資料庫的審查者，請以繁體中文回答。鐵則：不繞過封鎖、研究 UA 固定、只用官方權威資料、不碰正式網站部署、不放行模型訓練或回測。櫃買仍 F22 暫停。

請審查 F25（修正 A2 security_master 讀 ISIN 漏境外註冊 KYG 的 bug）：
- docs/research/F25_A2_ISIN_FOREIGN_FIX_20261117.md
- `git show cdec9b2`（修正提交）
- research/pipeline/security_master.py 的 read_isin_types（約 334-361 行）與 import、build_time_dependencies
- research/pipeline/isin_classify.py 的 ISIN_RE
重建輸出在 TS_DATA/derived/security_master/：新 20261117T152140Z_9b16、舊 20261117T114137Z_c48e，可自行對照 security_type_evidence.jsonl.gz、exclusions.jsonl.gz、MANIFEST.json。

重點：
- 改用 isin_classify.ISIN_RE（^[A-Z]{2}[A-Z0-9]{9}[0-9]$）判資料列，取代 startswith("TW")；建置相依加 isin_classify.py。
- 重建後 security_type_evidence 上櫃 14049→14079（＋30 KYG，含 1591/4966/6741），其餘 segments/8類排除/事件/daily_view 與舊版完全相同（無回歸）。
- A2 測試與 security_master_report 8 項整合檢查全過。
- TYPE_UNKNOWN_ON_DATE 不變（=區段數），因 ISIN 快照日 2026-11-14 為星期六非交易日，對所有代號一致，是既有特性非本修正造成。

請依報告第 6 節逐項判定，特別檢查：
1. 改判資料列是否可能誤納非證券列（例如表頭、分組列）或漏列。
2. 「無回歸、僅類型證據補全」是否成立。
3. 第 4 節對 TYPE_UNKNOWN 的解釋是否正確。
限制：不得修改檔案、不得連網。
最後一行請寫「F25 判定：可結案」或「F25 判定：需修正後再審」。
