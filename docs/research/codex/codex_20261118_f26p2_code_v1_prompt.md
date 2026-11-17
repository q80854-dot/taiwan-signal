請審查 F26-P2 程式（只讀本機、不連網、不執行會連網的指令）。

規則：docs/research/F26_P2_RULES_20261118.md 第 10 版（你判可實作）。
程式：research/pipeline/evidence_tier.py；測試：research/pipeline/tests/evidence_tier_check.py（75 項全過，構造 A2／F6／ISIN／停牌原檔／交易日曆）。
參考：research/pipeline/cal_util.py、security_master.py、price_check.py、isin_classify.py。

實作說明（請一併判定）：
- 交易日曆：程式開頭設定 TS_CAL_OFFLINE=1，以 cal_util.snapshot_id() 核對 fe2d3ba3fbc8、MANIFEST 記快取完整 SHA-256。
- 「代號變更事件」：A2 events 無此類型；程式支援 type=code_change（測試用），真實資料中衝突事件為終止（同代號、上市市場，任何區段）與轉出（from_segment＝該區段）。
- 身分「區段起訖與終止／轉板事件不衝突」實作為：區段內有 A2 TERMINATION_CONFLICT 列、連結該區段的官方終止生效日早於 last_seen、或轉出至另一區段且其 first_seen ≤ 本區段 last_seen。
- 快照非普通股：CFI 非 ES、區段標題含特別股／ETF／ETN／受益證券／存託憑證／創新板、或 sec_type 非普通股。
- 全部上市列一次載入記憶體（本機 40GB）。

請逐項判定程式是否忠實實作規則 §2–§11，有無錯誤或可能誤分類；測試是否足夠。最後一行寫「F26-P2 程式判定：可執行」或「F26-P2 程式判定：需修正後再審」。
