# Codex 審查回覆：A2 實作 第 1 輪（2026-11-17，codex exec 唯讀直接呼叫）

> 提問全文見 codex_20261117_a2_impl1_prompt.md。以下為 Codex 最後回覆原文。

目前不能結案。核心逐日邏輯大致符合第 6 版，但事件市場歸屬、排除清單完整性與驗證證據仍有缺口。

本次只讀審閱最新 commit `135411b`、設計、程式、報告及指定建置的 manifest，並抽查原始停牌資料；未執行測試、建置、寫檔或連網。31 項測試通過是既有結果，本次未重跑。

**A2 結案前必須修**

1. **官方終止事件漏產生未連結排除。**  
   [security_master.py:452](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:452) 只處理官方 `halt`；官方 `termination` 的 `no_segment`、日期解析失敗未依第 7 節產生 `EVENT_LINK_UNRESOLVED`。報告已有 272 筆官方終止事件無區段，不能省略這些稽核列，即使它們不影響可用日。

2. **解析失敗停牌事件仍可能連到區段。**  
   [security_master.py:383](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:383) 將日期改傳 `None`，但 `link_event()` 仍回傳既有區段，違反設計明訂的「未指派」。應保留原文、未指派、標 `unparsable_halt`，另依市場與代號施加排除。  
   目前退出 a～f、不誤觸 `HALT_END_UNKNOWN`、範圍內加旗標並禁止「無官方紀錄」的處理方向正確。

3. **類別未知排除沒有涵蓋全部輸出日。**  
   [security_master.py:433](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:433) 僅排除 `first_seen～last_seen`，但 daily_view 延伸至市場期末；因此 last_seen 後仍輸出 `security_type_on_date=unknown`，卻缺少 `TYPE_UNKNOWN_ON_DATE`。應依每日類別結果產生排除，不能靠其他排除理由代替。

4. **缺少轉板身分未確認標記。**  
   [security_master.py:395](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:395) 產生候選與間隔，但未在兩區段標記 `identity_link_unconfirmed`，亦未完整實現跨市場先後出現的 `identity_candidate` 要求。尤其 84 個候選只有 1 個有間隔排除，其餘不能因無間隔而失去未確認標記。

5. **三層保存與來源追溯尚不完整。**  
   [security_master.py:220](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:220) 的觀測資料只暫存名稱、量與收盤三態；[security_master.py:529](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:529) 未輸出設計第一層 `quote_observation`，daily_view 也不能還原 `name_on_date`、`close_state`、表名及逐筆來源。  
   停牌事件亦未保存設計要求的 derived `restrict_from／restrict_to`；類別證據缺少逐筆 `source`。應補齊，或先明確修訂設計再審。

6. **停牌來源機構被直接當成事件市場。**  
   [security_master.py:254](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:254) 丟棄「有價證券類別」，再將櫃買檔所有事件標成 `tpex`；但原始檔包含興櫃。應區分來源機構、事件市場與適用範圍，保留類別原文，避免興櫃事件被當成上櫃事件。

7. **第 8 節驗證報告仍未完成。**  
   [security_master_report.py:100](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master_report.py:100) 以「全期間只在證交所行情出現」分類 2023 事件，無法證明事件當日市場。原始 `tpex/raw/halt_2023.json` 第 491、492 列明載：6885、2023-12-21／22，類別「興櫃－一般板」。因此這筆差集不能直接解讀為證交所漏列。  
   此外，[security_master_report.py:111](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master_report.py:111) 只列排除紀錄數，缺少設計要求的逐年、逐市場排除數量與比例；應同時列去重後的區段日數、分母及原因重疊。A1 三類候選的一致性核對也不能只用 6488 代替。

8. **建置來源版本無法由 manifest 單獨重現。**  
   指定建置記錄 `cddb1728…`，但該 commit 尚無 `security_master.py`。報告雖揭露工作區含未提交程式，仍須補建置時程式雜湊／完整差異，或以修正後 commit 重建，讓受審程式與產物確實對應。

上述修正須補整合驗證，尤其未連結終止、解析失敗但已有區段、last_seen 後 unknown，以及無間隔轉板案例。`possible_trade_day=0` 不能代替這些驗證。

**報告第 9 節實作選擇**

| 選擇 | 審查意見 |
|---|---|
| 櫃買分列配對 | 概念可接受；目前 FIFO 只依代號與來源順序，缺少日期先後、重複列、多個未結事件與跨年驗證，尚不能全面接受。見 [security_master.py:160](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:160)。有歧義時應保留未解，不能配成已確認事實。 |
| 欄位錯位對齊 | 已知格式修復可接受；但 [security_master.py:245](/C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:245) 條件過寬，須限已核對的櫃買年代、表頭與插入欄內容，並記錄修復。 |
| 民國 7 碼日期 | 可接受，有合法日期檢查且保留原文。 |
| `999999` 時刻 | 可接受，解析為未知並保留原文；不得補成實際時刻。 |
| VENDOR 交易日曆 | 可作觀測索引，須揭露來源與固定快照。9,265 日成功解析只證明日曆列出的日期有檔案，尚未證明沒有漏日；應補原始行情檔日期集合的反向差集。 |
| daily_view 列到期末 | 可接受，有助呈現終止及未確認期間；須同步修正類別排除範圍，並明示區段外未收錄不代表未掛牌。 |

a～f、暫定時段下不輸出 `halted_full_day_confirmed`、已知事件優先於涵蓋未知、涵蓋矩陣不升為 `available`，以及 `possible_trade_day` 的條件合取，均符合目前設計方向。類別證據也沒有回填歷史；但其排除清單仍須補齊。

**報告發現如何處理，以及可列後續的項目**

- **終止後仍收錄的 5 個代號、3,214 個代號日：**保留兩項官方證據、衝突旗標及逐日排除。結案前須提供完整可追溯清單及排除一致性驗證；實際原因調查可列後續，不必先消除所有衝突。
- **2010→2011 櫃買收錄改變：**目前只能確認代號樣式組成明顯改變，不能僅據此認定證券類別或正式收錄規則改變。修正報告措辭、附來源樣本；歷史範圍調查可列後續。
- **2023 證交所差集：**先修正事件日期市場分類，重新計算差集；6885 已有上述興櫃證據。即使差集歸零，也不足以升級全年全市場涵蓋。
- **停牌日仍有成交：**不必視為錯誤；`halt_event_on_date` 包含盤中、復牌邊界及時段未核對情況。保留成交證據與停牌狀態，補事件原文樣本，不推定整日可成交。
- **歷史普通股類別、完整停牌涵蓋、官方時段核對、轉板及代號重用身分確認：**可列後續。維持已驗證普通股子集為空、未驗證年度排除，不宣稱倖存者偏差已消除。
- **F11：**維持未證實、不可用；早於 first_seen 只能證明這份行情觀測不足，不能證明當時不存在該證券。

本審查不放行建立訓練資料、模型訓練或回測。

A2 判定：需修正後再審