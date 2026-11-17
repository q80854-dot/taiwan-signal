**需修正後再審。** D4 的候選母體、前一交易日選取，以及決策與事後證據的隔離符合第 10 版。主要阻擋項是輸入完整性未強制驗證、S2 誤用快照、快照事件連結偏離規則，以及下市占比門檻在恰好 3 個百分點時可能誤判。

本次只讀本機，未連網、未修改檔案、未重跑會寫入暫存產物的測試或全量建置。已核對本機交易日曆 SHA-256 前 12 碼為 `fe2d3ba3fbc8`，F6 兩個輸入檔的 SHA-256 也都與 F6 MANIFEST 相符。

| 規則 | 判定 |
|---|---|
| §2 輸入契約 | **不完整。** 上市資料主要鍵的去重、候選區段未解析例外、停牌原檔降級與 `price_ok` 規則均已實作。程式只記錄多數輸入的當前雜湊，未比對 F6 MANIFEST 已有的輸出雜湊及 A2 MANIFEST 指紋，也未為 A2 產物與 ISIN CSV 建立可信的預期指紋。事件缺 `event_id` 會被略過，終止或轉板事件的區段外鍵欠驗證，`daily_view` 也只檢查 `segment_id` 存在，未核對市場與代號。這些缺口可讓壞資料進入建置，甚至讓漏掉的終止事件使帳本輸出 `t_terminated=0`。 |
| §3 類型證據 | **部分符合。** 快照四級優先序、代號格式及可核對誤納率的分子分母符合。快照事件連結與逐列身分口徑仍需修正，詳見下方。輸出也應明標「格式推定（弱）」。 |
| §4 停牌證據 | **年度來源判定符合，停牌狀態有誤分類邊界。** 缺檔、雜湊不符、JSON 解析失敗會按年度降級，且判定不讀價量。`known_halt()` 將所有非 `coverage_unknown` 的值當成已知停牌，連 A2 定義的 `no_official_record_in_verified_scope` 和空值都會阻擋，並影響 §7 帳本。本機固定 A2 建置的 MANIFEST 未列出前一種狀態，因此這是輸入邊界問題。 |
| §5 硬阻擋 | **有一處範圍錯誤。** 三個 A2 原因碼及已知停牌已納入。`linked_noncommon` 依規則只適用 S1、S3、S5，程式卻透過共用的 `hard_ok` 一併阻擋 S2。 |
| §6 觀測資格 | **S2 需修正。** 若 A2 類型已知、停牌來源合格、無其他硬阻擋，但快照為 `linked_noncommon`，S2 按規則應為 1，程式會給 0。固定建置預期 S2 為零，無法驗出這個錯誤。其餘變體公式、S4 的快照獨立性，以及獨立輸出 `price_ok` 的做法符合。 |
| §7 決策與交接 | **D4 核心符合。** 只取日曆上的 t−1，F6 缺列與讀取失敗分開記錄，均不回退。候選由 t−1 報價表產生，區段、快照、t 日價量、停牌與終止均不改變 D4。已正確記錄 `assumed`，D3 回顧欄與帳本依候選區段查找也符合公式。帳本仍受 §2 的外鍵驗證及 §4 的停牌狀態問題影響。 |
| §8 報告 | **不完整。** 生命週期優先序、D4 留存率基本分母，以及兩類未解析候選的另計方式正確。缺 S0–S5 每日納入代號數，以及按原因的納入列數。雙向增減只有 S3↔S4、S3↔S5，缺 S4↔S5。`decision_days.csv.gz` 提供各狀態日期，但 `loss_report.json` 只列缺表類日期。零分母未標 `zero_denominator`，全年無候選的年份甚至會直接缺項。 |
| §9 事前門檻 | **主要分母正確，第三項有實質判定錯誤。** 樣本量只用 `decision_state=ok` 並計入正常零日，T2 用當日 F6 讀取成功的觀測日且未套價格。T3 正確從兩側排除未解析候選，但以浮點百分比相減。D4 側 `1/12`、候選側 `4/75` 恰差 3 個百分點，現有算式會得到 `3.000000000000001` 並判 `fail`。應以整數交叉相乘判門檻，並另報兩側「轉出」及「原因不明」占比。 |
| §10 產物 | **主要產物與重現設計符合。** 有規定的七個檔案、固定排序、gzip `mtime=0`、輸入與產物指紋，以及回顧標記。輸入指紋驗證仍須補齊。目前 Git 指令失敗也能留下空的 `git_commit`，應讓 MANIFEST 明確反映版本定位失敗。 |
| §11 驗收 | **75 項全過仍不足以驗收。** 已涵蓋主要候選與帳本路徑、快照替換、缺表、重複價格列、代號重用、無法計算及小型建置重現性。仍缺下列會改變判定的案例。 |

[第 10 版規則](C:/Users/user/Documents/taiwan-signal/docs/research/F26_P2_RULES_20261118.md:13) · [輸入載入與驗證](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:94) · [資格判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:449) · [報告與門檻](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:592)

### 實作說明逐項判定

- **交易日曆。** 正式路徑在匯入 `cal_util` 前設 `TS_CAL_OFFLINE=1`，核對 A2 指紋並記完整 SHA-256，符合離線要求。指紋檢查、日期解析、完整雜湊分三次讀檔，若另一個程序恰好更新快取，可能把不同版本混在一起。測試成功建置均注入 `cal_dates`／`cal_sha`，現有日曆測試只驗證指紋不符時會失敗，未走過真實離線快取的成功路徑。 [日曆載入](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:104) · [離線快取分支](C:/Users/user/Documents/taiwan-signal/research/pipeline/cal_util.py:17)
- **代號變更與快照衝突。** 固定 A2 建置確實沒有 `code_change`，保留構造支援合理。A2 官方終止來源是上櫃，供應商終止事件則是 `market=None`，但可能已用 `segment_id` 連到上市。程式以 `market=="twse"` 先篩終止事件，因此會漏掉這類已連到上市且生效日落在窗口的 A2 終止證據。它們可影響 §3.2 的快照連結，官方終止下市與 `t_terminated` 仍應維持官方證據限制。轉板方面，程式只看 `from_segment` 且有轉出就判衝突，未檢查生效日窗口，也未處理同代號轉入。A2 的 `transfer_candidate` 只有區段端點與 `gap`，沒有 `effective_date`，需要明定日期來源或無日期時的處理。構造 `code_change` 也應驗證市場及日期窗口。 [A2 事件產生](C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:408) · [快照事件判定](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:247)
- **身分與區段起訖。** 說明大致對應實作，但官方終止日恰等於 `last_seen` 時有漏判邊界。A2 以 `d >= effective_date` 判定仍在表的列與終止衝突，程式的日期檢查卻用 `< last_seen`，只能仰賴另一條 `TERMINATION_CONFLICT` 已填妥才擋住。同時，§3.1 的 `identity_link_unconfirmed` 是逐列條件，目前快照把任一列疑義擴及整段，其他身分合格列也會變成 `link_broken`。固定 A2 由區段標記生成逐列旗標，這個差異主要會由混合旗標的合法構造輸入暴露。 [A2 終止與身分旗標](C:/Users/user/Documents/taiwan-signal/research/pipeline/security_master.py:589) · [身分與快照連結](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:268)
- **快照非普通股。** 對指定 `isin_classify` 的合法 `flag=ok` 輸出，現有判定相符，包括 `sec_type` 可能是「普通股」、仍須依區段排除的創新板。建議用明確的「股票」區段與 `ES` 作為 `linked_common` 的正向條件，避免欄位不一致時，把未知區段判成普通股或把缺漏的 `sec_type` 判成已知非普通股。 [ISIN 區段契約](C:/Users/user/Documents/taiwan-signal/research/pipeline/isin_classify.py:34) · [P2 快照分類](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:320)
- **一次載入記憶體。** 第 10 版容許這個做法。峰值包含 A2 全部上市列（含 `in_table!=1`）、去重集合、報價與價格面板索引，以及觀測排序和代號集合。40 GB 是機器容量，峰值用量與全量建置時間本次均未驗證。 [輸入索引](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:116) · [觀測排序](C:/Users/user/Documents/taiwan-signal/research/pipeline/evidence_tier.py:437)

### 再審前應補的測試

優先補上輸入雜湊被竄改、事件缺鍵或懸空外鍵、S2 在切換快照時不變，以及 T3 恰差 3 個百分點。節文已指定的案例也應補齊，包括日曆離線成功、同雜湊但停牌 JSON 解析失敗、`halt_end_unknown`／`halted_full_day_confirmed`、末次觀測日與快照日之間的事件、`link_broken` 優先於 `pending`、快照命中但末日不符，以及單列 `price_fields_ok=0`。

現有終止交接案例同時讓 t 日不在表，所以即使終止條件從成交公式漏掉，該筆仍會是不可成交。應另建 t 日在表、價格有效且唯一阻擋是終止的案例，並斷言原因碼。多區段的整體建置也應讓另一區段實際帶停牌旗標，驗證它不會污染候選。最後用獨立的預期值核對報告欄位、門檻分母與零分母標記。 [現有構造測試](C:/Users/user/Documents/taiwan-signal/research/pipeline/tests/evidence_tier_check.py:138)

F26-P2 程式判定：需修正後再審