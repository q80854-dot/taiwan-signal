你是台灣股市研究資料庫的審查者，請以繁體中文回答。鐵則：不繞過封鎖、研究 UA 固定、只用官方權威資料、不碰正式網站部署、不放行模型訓練或回測。櫃買仍 F22 暫停，不碰 www.tpex.org.tw。

這是 F24B 第 2 輪審查。第 1 輪你的判定「需修正後再審」，必修集中在：解析漏非 TW(KYG) ISIN、CFI 只比前綴無六碼/編碼核對、存託憑證收全 E/ETN 收全 D/ETF 擴充無據、section 子字串優先命中、73/3004 措辭過頭、測試覆蓋不足/load 缺檔/CSV 三態。對照見報告 §7（docs/research/codex/codex_20261117_f24b_v1_answer.md）。

請讀：
- docs/research/F24B_ISIN_CLASSIFY_REPORT_20261117.md 第 2 版（§7 逐項對照）
- research/pipeline/isin_classify.py
- research/pipeline/tests/isin_classify_check.py（作者端全通過）
- `git show e6994e0`
修正重點：ISIN 以 `^[A-Z]{2}[A-Z0-9]{9}[0-9]$` 判列（含 KYG）；上櫃普通股 868→898；CFI 驗六碼英文字母＋證據型接受集（普通股ES/特別股EP,EF/ETF CE/ETN CM/權證RW/受益DA,CB/TDR ED）；section 明確列舉；涵蓋改「快照同代號見於上市77/未於所讀快照找到2970」；CSV is_common 三態 true/false/unknown；inputs_complete 與缺檔標示；A2 同 bug 記 F25。

請判定：
1. 第 1 輪必修是否已落實；有無新缺口。
2. 程式與測試是否足夠。
3. 最後一行請寫「F24B 判定：可結案」或「F24B 判定：需修正後再審」。
限制：不得修改檔案、不得連網。
