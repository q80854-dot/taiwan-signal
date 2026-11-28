第 5 版仍有阻擋項。已實質解決的部分包括研究手續費口徑、E3 統計護欄的定位、E5-B 的 250 筆下限，以及減資只動用已交割可用現金。其餘關鍵問題集中在歷史資料版本、公司行動入帳、成交時點，以及前瞻確認性樣本的定義。

我唯讀核對了第 5 版、第 4 版審查意見及原總計畫的相關條文，並透過網頁搜尋查證。未修改檔案、執行回測或從指令列連網。 [第 5 版](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 4 版審查](C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v4_answer.md) · [原總計畫](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DATA_TO_MODEL.md)

### 第 4 版六項阻擋的複核

| 項目 | 第 5 版判定 |
|---|---|
| 1. C2 歷史版本與前視 | **【阻擋】** R2 的隔離規則已補上。R1 的准入證據仍不足，E1 只用 R1 也會承接這個缺口。 |
| 2. D2／D3 權利時間線與訓練封存 | **【阻擋】** 全抽樣框定案才封存已解決截面提前排名。正股數變動一律進 Q，以及下市證據在 120 日內外的分支，仍會改變 NAV、標籤和重訓資格。 |
| 3. C2-3／D0-5 缺失政策 | **【阻擋】** 已分批次級與個股級，也納入下市曝險。同一名額日的切換與買單分母的計數時點仍有衝突。 |
| 4. K4～K7 交易成本 | **【不阻擋】** 0.1425%／最低 20 元已明列為使用者確認的研究成本。稅率依條例，元以下取整交 §G 核對。 |
| 5. E3-3／E4 統計與冠軍 | **【不阻擋】** DSR 與 PBO 的開發用途已寫清楚。E4 已決定舊冠軍失格時的候補順序，狀態邊界可由 §G 裁決。 |
| 6. E5-B 樣本與終態 | **【阻擋】** \(n\ge250\)、凍結時登記、期限與終態優先序已補齊。`gap_spanning` 仍使規劃與正式檢定使用不同時間尺度。 |

### 阻擋項與修正條件

1. **【阻擋】C2-1／C2-5 的 R1 需證明決策時可得的歷史值。** 今日官方表只有一個版本，仍可能是覆寫後的值。C2-2「發現多版本才降為 R2」漏掉只保存到修正版的情況。官方除權息預告表、計算結果表與發行公司公告各有用途，單靠表名或制度發布時間，無法證明所取數值在歷史截止點已可得。請為 R1 建立逐來源、逐欄位、逐制度期間的准入表，接受可核驗的原始檔、具版本的歷史檔，或由已通過時點驗證的輸入確定性重建。無證據時直接走 R2。這道門檻也要涵蓋 C1 生命週期與永久 ID、C3(b) 調整事件，以及 D3-5 回溯標籤的輸入版本。母體應另以歷史掛牌、轉板、終止資料核對，揭露缺漏是否集中於下市或停牌股。**雙方印證**適用於官方表與公告用途。歷史逐值不可覆寫的保證，**未找到官方或權威依據**。 [證交所除權除息計算結果表](https://www.twse.com.tw/zh/announcement/ex-right/twt49u.html) · [櫃買中心除權除息預告表](https://www.tpex.org.tw/zh-tw/announce/market/ex/announce.html)

2. **【阻擋】D2-3／D2-5／D2-6 須區分增發應收股與整筆換發。** 兩次各 500 股配股可依各自上市日沖銷，前提是 Q 逐事件保存股數與可賣日。但正 \(q\) 一律進 Q 會把分割也當成增發。若 1,000 股在換發後變成 4,000 股，現文可讀成保留 1,000 股舊單位、另掛 3,000 股 Q，兩者再乘同一收盤價。這會影響停牌期間估值、可賣日和 0050 揭露帳。請按事件區分舊股何時失效、新單位何時入帳與可賣、停牌沿用價格如何換算，以及當日多筆 Q 是先合併還是逐筆沖銷。原部位已出場但仍有 Q 時，也須指定名額狀態、上市後每日重送及第 60 日釋出的順序。永久沖銷零股可作已登記的帳本政策。**雙方印證**適用於配股與換發的制度區別。零股永久沖銷是專案政策，**未找到官方或權威依據**要求如此處理。 [證交所除權除息手冊](https://investoredu.twse.com.tw/FileSystem/eBook/%E9%99%A4%E6%AC%8A%E9%99%A4%E6%81%AF%E6%89%8B%E5%86%8A.pdf) · [元大投信 0050 分割公告](https://api.yuantafunds.com/ECImage/ECBackstage/file/2025-06-17/ca6610a73d444bc09bc2035df79bfd25.pdf)

3. **【阻擋】D3-3 與 D2-8(c) 須共用同一套下市定案規則。** 第 90 日取得對價時，D2-8(c) 停止曝險計數，D3-3 卻只寫第 120 日按零對價定案。第 121 日取得對價時，D2-8(a) 的公告日入帳又與第 120 日「確定為無對價」衝突。若同一標籤先遇出場無開盤，再於搜尋期間下市，報告原因優先序也無法決定應在第 60 日封為缺失，還是等下市終值。請明訂 120 日前、截止當日及截止後的對價如何分別進帳與封存，定義下市發生於出場搜尋期間時的優先分支，並說明 K9 截斷下的未定案標籤。120 日是研究設計，**未找到官方或權威依據**。 [第 5 版 D2-8／D3-3～D3-5](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:120)

4. **【阻擋】D0-5 的分子、分母須從同一批可核對的名額事件產生。** D0-5 自下市日排除待出場，D2-8(c) 從次一交易日才開始計曝險。結果是下市當日可能兩邊都落空，或分子留下資料缺失日、分母卻沒有同一名額日。買方也有類似問題。若批次因缺資料完全不送，須先確定用哪個快照產生原定 \(E_k\)。若同一名額同時遇停牌與資料缺失，須先決定是否原本就有送單義務。請定義買方「預定送單名額」和賣方每日互斥狀態，再從同一事件表累計分子和分母。用下市當日、跨年、全批跳過及真正零機會年度驗證 \(0\le Num_y\le Den_y\)，且重現 5% 邊界。這是專案口徑，**未找到官方或權威依據**。 [第 5 版 C2-3／D0-5／D1-7](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:46)

5. **【阻擋】D1-4 需要可執行的開盤委託生命週期。** 官方日開盤價是第一筆成交價，可能晚於開盤集合競價首次撮合。首輪沒成交、稍後盤中才出現第一筆時，以日 `P_open` 回填已於首輪失效的委託，會給它一次當時沒有的成交機會。ROD 則是當日有效，若實盤確實採用 ROD，還須處理殘單可能在撤單確認前成交。請在正文定義允許的撮合輪次、延後開盤、撤單與部分成交，以及缺乏相應歷史證據時如何降級為影子結果。§G 可以驗證已選定的委託語義。**雙方印證**。 [證交所交易制度](https://www.twse.com.tw/zh/products/system/trading.html) · [證交所開盤價定義](https://investoredu.twse.com.tw/pages/TWSE_InvestmentQA_all.aspx?Page=1&searchText=%E9%96%8B%E7%9B%A4) · [櫃買中心逐筆交易制度](https://nweb.tpex.org.tw/tpex174/systems.html)

6. **【阻擋】E5-B 的 `gap_spanning` 改變確認性檢定的觀測單位。** 目前 \(n\) 與 HAC 按交易日規劃，正式檢定卻把跨多日的變動壓成一筆，再把剩下的觀測視為等距。中間兩日資料失效、第三日補得 NAV 時，按文義會把三日變動和普通單日變動等權抽樣。即使策略與基準都按同一跨度鏈結，日均超額的權重、自相關與樣本量仍會改變。請預先選定一個時間尺度並全程一致。例如採每日因果估值政策保留等距序列，或事前規定有缺口時何種情形使確認性檢定不可行。若保留跨期觀測，須連同估計量、重抽法、HAC 規劃及 K12 的計數一併改定。**僅權威機構**。 [Politis–Romano 平穩 bootstrap](https://doi.org/10.1080/01621459.1994.10476870) · [Newey–West HAC](https://users.ssc.wisc.edu/~behansen/718/NeweyWest1987.pdf)

### 前瞻資金調整三項

| 第 4 版事項 | 第 5 版判定 |
|---|---|
| **D-1 減資結算** | **【不阻擋】已解決。** 前一交易日收盤前登記，於 \(T_k\) 21:30 生效，減資只可用 \(C-P\)，未交割賣款 \(R\) 不可動用，超額整筆拒絕。§G 應驗證同日交割、款項生效與 TWR 切點，另驗證實際增資款於認列時已可使用。**雙方印證**交割制度，**僅權威機構**支持外部流量的 TWR 處理。 [證交所除權息與交割說明](https://investoredu.twse.com.tw/FileSystem/eBook/%E9%99%A4%E6%AC%8A%E9%99%A4%E6%81%AF%E6%89%8B%E5%86%8A.pdf) · [櫃買中心交易系統](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/system.html) · [CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/) |
| **D-2 事前容量** | **【不阻擋】已建立事前拒絕機制，但規格目前寫的是「平均單檔」。** 假設中位數門檻 20 萬元，兩筆估計買單為 5 萬元與 30 萬元，平均 17.5 萬元會通過。若本次要求是「每一筆單檔買單 ≤ 前 K2 名 ADV20 中位數的 1%」，應在 §G 回寫成逐筆比較或比較最大單筆。另須鎖定可買集合為空的處理、20% 截斷比例的分母、截斷在整股與費用計算的哪一步判斷，以及如何處理兩本帳續抱部位不同。這些可用合成案例定案。20% 與 1% 是容量篩選值，**未找到官方或權威依據**證明它們可保證開盤承載。 [第 5 版 E5-D](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:228) · [證交所撮合規則](https://www.twse.com.tw/zh/products/system/trading.html) |
| **D-3 兩本帳與確認性判定** | **【不阻擋】固定資本設計已解決第 4 版的核心問題。** 300 萬影子策略和影子基準各自運行，E5-A 風險停損與 E5-B 判定使用影子資料，實際帳另外報 TWR。§G 須明訂 E5-A 的營運失敗也以影子流程的產出判斷。實際入出金失敗、拒絕調整、券商中止或使用者停止實際交易，都應有獨立事件記錄，並以案例證明這些事件不會截斷影子樣本或改變終態。**僅權威機構**支持 TWR；兩本帳的隔離是本案設計。 [CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/) · [第 5 版 E5-A／E5-D](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:200) |

### E4 與 §G

- **【不阻擋】E4 冠軍規則已足以表達選擇政策。** 新候選通過 E3 且對原冠軍的配對差序列下界大於零時接任，否則回到通過 E3 的既有入圍者，依 E3-2 下界及登記序選擇。§G 應寫清「既有入圍者」名單何時固定、原冠軍本輪失格時是否仍是配對對手，以及一輪結束無冠軍後，下一輪如何恢復冠軍或終止。用同一輪前後的冠軍 ID 和原因碼驗收。DSR 與 PBO 可維持事前開發護欄。**僅權威機構**支持統計方法；冠軍遞補順序是本案政策。 [DSR 原論文](https://doi.org/10.3905/jpm.2014.40.5.094) · [PBO／CSCV 原論文](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf) · [第 5 版 E4](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:196)
- **【不阻擋】§G 2b／2c 足以作為盲裁決和獨立驗收框架。** 2b 要求第二套程式獨立產生預期值、逐欄比對、雜湊及未看真實策略結果的聲明，2c 已納入第 4 版的主要可裁決細節。建議在第一次執行真實資料 E3 前封存這份通過紀錄。除上列案例，還應鎖定 T0 以前訓練截面的 20 日網格錨點、證交稅取整、臺銀利率生效日，以及釘選版本的 `arch` 回傳欄名與非有限值處理。兩套程式得到相同結果可驗證一致性，R1 的歷史值證據與成交時點則須各自留下驗收依據。**僅官方**支持 API 與研究成本查核中的制度部分。 [第 5 版 §G](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:237) · [arch 官方 API](https://arch.readthedocs.io/en/stable/bootstrap/generated/arch.bootstrap.optimal_block_length.html) · [證交所營業細則第 94 條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL007304&FLNO=94) · [財政部證券交易稅條例](https://law-out.mof.gov.tw/LawContent.aspx?id=FL006079) · [財政部稅率與計算方式](https://www.etax.nat.gov.tw/etwmain/tax-info/understanding/tax-saving-manual/national/securities-transaction-tax/JNxPwlJ)

依第 5 版的研究範圍，E5-B 的 PASS 只支持固定資本影子策略相對預登記隨機排名基準的前瞻日均超額。法人比較仍依 E3 揭露段列為另案。 [第 5 版 E3／E5-B](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:193)

D／E 規格判定：需修正後再審