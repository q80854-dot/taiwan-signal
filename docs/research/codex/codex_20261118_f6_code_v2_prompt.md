請審查 F6 程式 **第 2 版**（只讀本機、不連網、不執行會連網的指令）。

你第 1 輪：docs/research/codex/codex_20261118_f6_code_v1_answer.md（需修正）。
設計：docs/research/F6_A3A4_PRICE_DESIGN_20261118.md 第 5 版。
程式：research/pipeline/price_check.py；測試：research/pipeline/tests/price_check_check.py（68 項全過，含第二組邊界資料）。

第 1 輪處理：
1. v3：新增 v3_diff.csv.gz 完整逐鍵列出 v3_more／ours_more（含次數）；summary.v3.exact_multiset_match；不相等時 acceptance.needs_explanation（v3 與重現不同可能有合理原因，列為須說明而非程式失敗）。
2. 抽樣：新增 verify_samples（獨立讀檔函式 _raw_table／_codes_in，不共用 parse_one）逐筆回原始證據重查：V／E 類核對官方列代號與收盤原值、E3 全部同鍵列；U1／U3 兩市場重讀；U2 依狀態（無檔、雙檔存在、重讀失敗）；U4 重現本次出現與 A2 daily_view；F1 重查重複；結果寫 samples_verification.json，失敗列入 blockers。
3. 面板：四價與量、筆數、金額逐欄 raw／state／num。
4. 壞 FinMind 檔：acceptance.build_complete=False、blockers、寫 INCOMPLETE 檔。
5. 雙檔相同判斷改比完整表（頂層日期、標題、表日期、原始 fields、全部原始 data、表索引）。
6. 輸出 fm_stock_id；stock_id 缺值→F2 fm_stock_id_missing（明訂政策）。
其他：無效日期列官方狀態為 not_queried；官方重複列 volume_match＝incomparable_official_duplicate；無代號官方列入面板並標 missing_code、摘要列出；MANIFEST.direct_inputs 記 v3_detail 與 A2 兩檔雜湊。
補測：雙檔只差非比較欄、a2_multiple、兩市場互換、三列重複、1e-9 邊界兩側、NaN／Inf、stock_id 不符／缺值、壞檔 INCOMPLETE、v3 差異 250 筆完整輸出、抽樣序號完全依規則、抽樣核對全部通過、MANIFEST 除時間與目錄外相同。

請判定是否已解決、有無新問題；最後一行寫「F6 程式判定：可執行」或「F6 程式判定：需修正後再審」。
