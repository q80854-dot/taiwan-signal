第 9 版解決了 C2-1 分組門檻的後果衝突，也保留了第 8 版已接受的 §H 封存規則。其餘修訂補上了不少必要時點，但**仍有主政策會讓兩套實作對同一輸入得到不同的成交、權利餘額、訓練標籤或確認性終態**。這些規則應先寫入主規格，再由 §G 用人工案例驗收。

本次唯讀比對兩份本機文件，並以公開來源核對市場制度。未修改檔案、未執行回測，也未驗證本專案實際取得資料的權限、欄位或到件時間。以下判定只依【阻擋】項。 [第 9 版規格](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 8 版審查](/C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v8_answer.md)

## 第 8 版四項阻擋與數量證據的複核

### 1. C2-1／D2-9

**C2-1【不阻擋，實質解決】**。全體 R1 排除率超過 1%，或任一事前定義稽核組超過 5%，都使 E3 不可計算。單一 `T_k` 的 R1 排除率超過 5%，則跳過該批、按 D0-5 記帳並繼續，該批仍會影響年度可判定性。事後完整生命週期只用於覆蓋稽核，這條界線足以禁止把未來終止或復牌資訊帶入當期排名。**雙方印證**。官方規則支持區分生命週期狀態，Shumway 支持重視下市缺漏造成的偏差。專案的 1%、5%、60 日與 5 日門檻未找到官方或權威依據。 [C2-1](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:44) · [證交所營業細則第 50-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=50-1) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

**D2-9【阻擋，部分解決】**。第 9 版已選定從首次得知的合格快照起算 120 個市場交易日，並明定部位可照常交易、賣出後仍依基準日持股認列權利、受影響標籤永久缺失。剩下兩項會直接改變帳本或開發樣本，須由主規格裁決。 [D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:144)

- **開發與前瞻的得知時點須分開。** D2-9 無條件要求系統在該快照前實際取得證據。照字面套到開發期，今天才取得、但可證明當年已發布的官方原始檔，無法在歷史快照觸發缺證狀態，儘管 C2-1 允許該類 R1 檔案。應明定開發依可證明的歷史可得時點，前瞻另外要求當時實際取得並封存，或明文選定另一套一致政策。**未找到官方或權威依據**規定本專案兩種帳本的觸發方式。 [C2-1](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:39) · [D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:145) · [E5-A](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:241)
- **舊單位失效時，須定義可下單的證券、股數與權利狀態。** 缺證涵蓋換發與減資，但「照常依 D1 交易」及「待到解除才依 D2 處理」沒有說明，已知舊股停止買賣、新股已恢復交易、換發比例尚未證實時，名額應持有什麼、能否送單、何時轉入新股。另須固定解除在證據首次合格的快照生效，還是再延一個快照，以及證據於第 120 日截止前到達時由解除或逾期分支優先。這會改變成交、現金及 `sealed_at`。**僅官方**支持停止買賣、換發與恢復買賣是不同事件。缺證期間的名額、估值與 120 日政策未找到官方或權威依據。 [D2-3(B)](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:126) · [D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:146) · [證交所營業細則第 67-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=67-1) · [證交所減資恢復買賣資料](https://www.twse.com.tw/exchangeReport/TWTAUU?response=html)

### 2. D2-3(B) 換發途中的標籤

**【阻擋，部分解決】**。`d_r` 自 `X` 扣除新認列的 `D`、`H′＝0` 或零股沖銷後無可賣量時以現金權利結案，以及新單位的 60 日搜尋自 `d_n` 起算，均實質補上了原缺口。仍須固定**何時進入換發分支**。D2-3(B) 用「出場計價日」落入換發區間當條件，但該日可能要等分支確定後才找得到。若原定出場日在 `d_s` 前，當天無開盤，搜尋途中跨入換發停買，且 `d_n` 晚於原搜尋期限，一套實作可判 `no_exit_open`，另一套可等到 `d_n` 後再搜尋 60 日。主規格須規定以原定出場日、實際搜尋中的事件，或哪一個明確時點觸發，並固定與原搜尋期限及 K9 的優先序。**僅官方**，證交所與元大投信公告相互核對了 0050 的停買及新單位上市日期。標籤搜尋規則及 K9 截尾未找到官方或權威依據。 [D2-3(B)](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:131) · [D3-3](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:156) · [證交所 0050 分割新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信分割公告](https://www.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250509&fund=0050&seq=1&type=other)

### 3. D2-8 `termination_unclassified`

**【阻擋，部分解決】**。新增暫態已解決第 8 版所問的分流問題。已知終止、類別未證實時，以 `event_carry` 估值、標記缺失，優先於 D2-9，在 `d_W` 的 21:30 截止。仍須寫死**晚分類的狀態轉移**。例如第 30 日才證實是股份轉換，新股第 10 日已可賣。「自該快照起依該類別處理」禁止回寫 NAV，但同條又從換入證券可賣日起搜尋出場。主規格須分別明定帳本何時建立換入持股、套零股沖銷及首次可送單，標籤可否引用分類前的新股開盤價，以及 60 日從哪日起算。另須明定 `d_W` 仍無類別證據、但已有對價證據時，暫態的「逾期歸零」與同條的對價認列何者優先。這些選擇會改變終值、封存時間與年度名額計數。**雙方印證**支持識別終止原因與處理退出報酬。暫態估值、120 日及晚分類搜尋政策未找到官方或權威依據。 [D2-8](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:136) · [證交所營業細則第 50-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=50-1) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

### 4. E5-A／B 試驗期間、路徑與證據期限

**【阻擋，部分解決】**。第 n 日以 **21:30** 鎖定、當晚排名程序排除於試驗之外，已解決 21:30 與 23:59 的終態衝突。證據須同時證明官方版本可得、系統實際取得，且納入該快照，也已明定。`confirmatory_gap` 採策略與任一隨機基準路徑的事件聯集，每日最多計一次，範圍已清楚。仍須固定以下兩個會改變終態的規則。 [E5-A／B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:235)

- **分子與分母使用哪段期間。** E5-A 的試驗從首批 `T_k` 起，E5-0 的 `x_t` 從 `T_k+2` 起，門檻卻以整段前瞻的缺口日數除以 n。以 `n＝250` 為例，報酬窗內 12 個缺口，加上首筆報酬之前 1 個缺口，會使結果從未觸發門檻變成 `INFEASIBLE`。須明定缺口計數是否只用 n 個報酬日，或故意採更長的營運期間並保留 n 作分母。**僅權威機構**支持估值政策須建立並一致適用。這個計數期間與 5% 門檻未找到官方或權威依據。 [E5-0／A／B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:233) · [CFA Institute，GIPS Standards Handbook for Firms](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)
- **容量不足與缺證須分流。** D1-4 把「無法驗證或不滿足」一併計入 gap，E5-A 卻只列「無法驗證」。一筆有完整官方價量、`S > 10% × V_open` 的委託，依兩條都不成交，但 gap 可以是 0 或 1。應明文選定讓 `confirmatory_gap` 只衡量證據缺失，或讓它也衡量已驗證的容量拒單，並在兩條使用同一口徑。**未找到官方或權威依據**規定本專案應採哪一種終態口徑。 [D1-4](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:109) · [E5-A](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:239)

### 5. D1-4 開盤撮合量與無資料時的後果

**【阻擋，部分解決】**。第 9 版已補上首輪成交量證據、`S ≤ 10% × V_open`、全有全無，以及確認性帳本禁用 `P_open` 代理。這讓容量篩選可以重現。官方 `V_open` 證明原市場成交量。加入影子單後，集合競價仍可能因最大成交量條件改變成交價。例如原有 100 張買單限價 102 元，賣方有 100 張限價 100 元、另 10 張限價 101 元，原撮合可在 100 元成交 100 張。加入 10 張限價 102 元的買單後，101 元可成交 110 張。影子單雖符合 10% 門檻，原撮合價已不能沿用為可成交價。主規格須明定 **10% 是固定歷史價量下的影子容量篩選**，並據此限制確認性結論，或改採能支持重算價量的證據與規則。**僅官方**，證交所與櫃買均支持最大成交量的撮合原則。10% 能保證原價全量成交未找到官方或權威依據。 [D1-4](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:104) · [證交所營業細則第 58-3 條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL007304&FLNO=58-3) · [櫃買中心集合交易說明](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/continuous.html)

**【阻擋】無量源時，D1-4 宣告的 `INFEASIBLE` 也尚未由 E5-B 保證。** 缺口按**日**計，沒有合格委託的日子不一定產生 gap。以 `n＝250`、全期間只有 12 個送單日且均缺量為例，`12/250＝4.8%`，即使每筆委託都因缺證被拒，也未跨過資料門檻。主規格須選定「缺少必要的官方量源，直接判 `INFEASIBLE`」或「仍啟動，按實際缺口日數與其他規則決定終態」。證交所有成交檔商品，但商品存在尚不足以確認本專案能在 21:30 前取得涵蓋上市櫃、可辨識首輪且可彙總該輪成交量的資料。**僅官方**支持商品及交易制度存在。無來源時的終態政策未找到官方或權威依據。 [D1-4](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:109) · [E5-B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:252) · [證交所成交檔商品](https://eshop.twse.com.tw/zh/product/detail/0000000063ce6ab00163d860b694000a)

**§H【不阻擋，維持第 8 版判定】**。觸發點涵蓋任何真實資料產生的排名、帳本、診斷及等價輸出，並保留看過輸出後的開發迭代紀錄。§G 可用人工資料驗收封存順序。**僅權威機構**支持控制反覆試驗與事後選模風險。專案封存欄位與觸發時點未找到官方或權威依據。 [§H](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:284) · [Bailey 等，The Probability of Backtest Overfitting](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)

## 【不阻擋】可交 §G 的人工案例

- **C2-1／D0-5**。覆蓋率恰等於及剛超過 1%／5%、空分組與重疊分組、跨年及同日兩市缺失。驗收全域阻止 E3、批次跳過、年度記帳三種後果。**未找到官方或權威依據**規定這些專案門檻及計數細節。 [C2-1](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:44) · [D0-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:81)
- **D2／D3**。驗收 `d_s＝K9`、`d_r＝d_n`、換發後零單位、沖銷後零可賣量、已收現金只計一次、下市分類與證據同在 `d_W` 到達，以及實際取得早於、等於、晚於截止。逐欄比對 `C`、`D`、`X`、股數、名額、缺失原因及 `sealed_at`。晚分類後的交易與標籤時鐘應在上述主政策寫定後加入。**僅官方**支持市場事件日期可分開核對。帳本驗收細節未找到官方或權威依據。 [D2／D3](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:120) · [證交所 0050 分割新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf)
- **D1-4／E5**。驗收首輪無成交但稍後有首筆、延緩開盤後實際首輪、`S` 恰等於容量上限、同日多路徑缺口只計一次、晚到證據不得翻案、第 n 日晚間排名不影響終態。另將缺口分母、容量拒單及無量源分支按修訂後的主政策各做一個能翻轉終態的案例。**僅官方**支持首輪集合競價及延緩開盤的制度。專案的影子成交與終態驗收細節未找到官方或權威依據。 [D1-4](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:104) · [E5-A／B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:235) · [證交所集中市場交易制度](https://www.twse.com.tw/zh/products/system/trading.html?hl=zh-TW)

E5-B 的 `PASS` 對應固定資本影子策略相對同抽樣框隨機基準的算術日均超額。「超越法人機構」仍需另行定義法人比較對象及通過標準。本輪終判依上述規格阻擋項。**僅權威機構**支持以適合策略的基準呈現相對績效。 [E5-B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:246) · [CFA Institute，GIPS Standards Handbook for Firms](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)

D／E 規格判定：需修正後再審