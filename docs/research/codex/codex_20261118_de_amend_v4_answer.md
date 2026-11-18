第 4 版已實質解決第 3 版第 1、6、12 項的核心問題。§G 的設計也成立，可以在接觸任何真實回測結果前，把細部規則裁決成可重現的規格。仍須先修正的事項集中在歷史資料版本、標籤與權利入帳、統計判定，以及前瞻資金調整。這些事項會改變策略、帳本或 PASS／FAIL，需由規格明定。

本次只讀比對了三份文件，並透過網路搜尋查證制度與方法。未修改檔案、未執行回測，指令列未連網。文件：[第 4 版](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 3 版審查](C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v3_answer.md) · [原總計畫](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DATA_TO_MODEL.md)

## 第 3 版 12 項逐項複核

| 項次 | 第 4 版判定 | 仍須處理的事項 |
|---|---|---|
| 1．全日量回填開盤成交 | 【不阻擋】已解決原問題 | 全日量只留在壓力揭露。主帳本仍以首筆成交價代理開盤成交。首輪未撮合、首筆成交延後及委託有效期間，應在 §G 驗證代理邊界。 |
| 2．現金、NAV、價位、續抱、K8 | 【阻擋】部分解決 | NAV、無漲跌幅分支、到期及 K8 時計已補。新增減資可動用未實現或未交割款，且會穿透 D1-3 的預算與交割規則。 |
| 3．零股、新股、名額 | 【阻擋】部分解決 | 永久沖銷及 60 日時計已明定，但 D2-5 與 D2-6 對應收股何時進入沖銷股數仍有兩種讀法。 |
| 4．PIT 版本、標籤與下市 | 【阻擋】部分解決 | 四個時間欄位及截面封存是進步。未證明的後收版本仍可回填決策，缺失樣本何時定案及下市終值也未閉合。 |
| 5．候選定義 | 【不阻擋】核心已解決，實作細節交 §G | 有成交日索引、S1／S2、波動窗口、L2 與截面等權已可落地。價格調整、加權求解及排名測試應補齊。PIT 證據缺口列在第 4 項。 |
| 6．E4 直接差分 | 【不阻擋】已解決 | 新舊策略同日原始報酬直接相減，各自保留其隨機基準。 |
| 7．DSR | 【阻擋】部分解決 | 公式主體與 \(N_{\rm eff}=1\) 分支已補。相關矩陣退化、偏態與峰度估計、序列相依下的門檻意義仍須固定。 |
| 8．Bootstrap、PBO、E4 | 【阻擋】部分解決 | 單次抽樣呼叫次序和 PBO 排名方向已補。跨呼叫亂數規則可交 §G。家族重算後，舊冠軍失格但其他候選仍通過時，凍結資格未定。 |
| 9．年度計票 | 【阻擋】部分解決 | 年度勝率公式及剔除最佳年已補。資料缺失時究竟取消整批還是逐檔，以及下市未決曝險能否在 Den＝0 時被清零，仍會翻轉年度資格。 |
| 10．無風險欄位 | 【不阻擋】定義已解決，來源驗收待辦 | 已指定臺銀一年期、定期存款、一般、固定。§G 可在跑 E3 前登記確切欄位並驗證全期間，缺值照既定規則不通過。 |
| 11．HAC 與判定日 | 【阻擋】部分解決 | HAC 公式與 K12 已補，但 \(n<250\)、沿用 NAV 的有效性及終態優先序仍有衝突或缺口。 |
| 12．全程序模擬與重啟 | 【不阻擋】原問題已解決 | 已如實標示全程序檢定力未估計，且只承認第一次前瞻嘗試。新增資金政策對確認性的影響另見下文。 |

## 必須修正的阻擋項

1. **C2 的版本規則仍容許前視進入開發選模。** 例如某欄位在 T 日發布 A、後來更正為 B，系統首次保存時已只有 B。C2-2 會選 B，`proxy_publish` 又可把 B 放回 T 日。`version_unproven` 和比例揭露可以描述風險，無法證明 B 當時可得。30 日內首次保存也可能已經歷更正。須在真實回測前固定哪些欄位可用不可變官方紀錄重建、哪些必須證明該**值的版本**在截止前可得。無法證明的決策或選模輸入應排除，或只進探索性帳本，其結果不得用於 E3、冠軍選擇或 E5 樣本數規劃。前瞻另須固定事後更正何時入帳，保存當時實際可讀的決策快照。**雙方印證**支持官方行情來源的存在；個別歷史版本何時可得仍須逐欄舉證。[證交所歷史開盤資料](https://eshop.twse.com.tw/zh/product/detail/cfec9a1470e448ec91bfde006db361e8) · [櫃買開盤行情資料](https://data.gov.tw/dataset/11371)

2. **D2／D3 須使用同一條權利時間線，且封存要等待原始抽樣框全員定案。** D2-5 可讀成除權生效時連 Q 一併裁切，D2-6 又要求 Q 到上市日才與原股合併裁切。若原有 1,000 股、應收 500 股，後來先賣原股或再遇公司行動，兩種讀法會產生不同權利和 NAV。§G 現有的「兩次 500 股」案例只涵蓋兩筆各自歸零，還須先指定 Q 的認列、估值、沖銷時點，及原股已賣時何者佔用名額。D3-4 的 `sealed_at` 應取**原抽樣框全體**的終態時間最大值，包含最終缺失者。`no_exit_open` 到搜尋窗屆滿才能確認；`delist_unknown` 須有事前固定的截止點，避免用 K9 才知道的缺失回填早年的訓練。D3-3 的缺失優先序只應決定報告原因，不能在進場價缺失時生成有分母的報酬。也須固定終值是否包含尚未上市的 Q，以及下市對價是否另加先前已歸屬現金，避免漏計或重複。**雙方印證**支持除權／換發、可交易與零股處理需區分；**未找到官方或權威依據**要求將零股永久沖銷，這是本案帳本政策。[證交所除權息手冊](https://investoredu.twse.com.tw/FileSystem/eBook/%E9%99%A4%E6%AC%8A%E9%99%A4%E6%81%AF%E6%89%8B%E5%86%8A.pdf) · [櫃買零股交易](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/odd-lot.html)

3. **C2-3／D0-5 的缺失政策可改變年度資格。** C2-3 寫「新買單全部不送」，D0-5／D1-7 卻按逐檔缺失計名額。須分清市場／批次級快照失敗與個別證券缺欄，固定各自的取消範圍與計數方式。另有反例：某年無新買名額、無待出場名額，但仍有上一年下市的未決對價曝險。依分子公式 Num 大於零，依 Den＝0 分支又強制 Num＝0。須固定這種情況的年度狀態，以及同一名額由待出場轉入下市曝險當天如何避免重複計數。**未找到官方或權威依據**規定這個自訂年度護欄，裁決應由本規格定義。[第 4 版 C2-3、D0-5、D1-7](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md)

4. **K4～K7 應區分券商費率與法定稅率。** 0.1425% 和最低 20 元可保留為使用者確認的未折扣研究成本，但證交所規則容許券商自訂費率，20 元也不是普遍法定下限。普通股票賣出 0.3%、股票型 ETF 賣出 0.1% 有制度依據。K7 若稱「依法」，應逐制度版本引列稅率、適用範圍及元以下處理依據。對目前寫成一律 `floor` 的通用規則，**未找到足以確認其適用於全部指定歷史情形的官方或權威依據**。稅率為**雙方印證**，手續費規則為**僅官方**。[證交所營業細則](https://twse-regulation.twse.com.tw/m/LawContent.aspx?FID=FL007304) · [證交所手續費說明](https://www.twse.com.tw/market_insights/zh/detail/ff8080818bf08529018bf6c8a5690016) · [財政部證券交易稅條例](https://law-out.mof.gov.tw/LawContent.aspx?id=FL006079) · [元大投信 0050 稅費說明](https://www.yuantafunds.com/active/ETF0050/)

5. **E3-3／E4 須先固定統計失效與冠軍失格的政策。** DSR 的日頻、非超額峰度及公式主體符合引用方法的結構。零變異候選排除後若只剩零或一個可算相關的序列，\(\bar\rho\) 仍未定義，`clip` 無法補救。須固定 \(N\) 的口徑、退化情況及偏態／峰度估計器。對少量且相關的候選，\(N_{\rm eff}\) 與最大值近似的 0.95 可保留為**事前設定的開發護欄**，不可解讀成已校準的 95% 信心水準。PBO 同樣是本案變體的開發診斷。E4 則須明定舊冠軍重算失格、仍有其他合格者、但本輪新候選未通過成對優越門檻時，究竟無可凍結者或如何重選；不能把選擇留到看見家族重算結果後。**僅權威機構**。[DSR 原論文](https://papers.ssrn.com/sol3/Delivery.cfm/SSRN_ID2460551_code87814.pdf?abstractid=2460551) · [Lo 的 Sharpe 統計研究](https://alo.mit.edu/research-page/the-statistics-of-sharpe-ratios/) · [PBO／CSCV 原論文](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)

6. **E5-B 的樣本與終態規則須一致。** HAC 可能算出 \(n<250\)，而 E3-2 拒絕計算這種樣本。可事前固定以 250 為規劃下限，或把 \(n<250\) 直接定為 `INFEASIBLE`。應在首筆前瞻報酬前鎖定規劃序列與樣本數，區分停牌沿用最後有效估值與資料缺失沿用 NAV，並寫明缺任一側 NAV 時，下一個有效點的跨日變動如何處理。跳過缺日後直接把剩下的點當相鄰交易日，會改變平穩 bootstrap 所依賴的時間結構。判定日同時觸發風控、營運中止或 K12 上限時，也須有唯一終態。80% 繼續標示為規劃近似即可。**僅權威機構**。[Newey–West HAC](https://users.ssc.wisc.edu/~behansen/718/NeweyWest1987.pdf) · [NIST 樣本數規劃](https://itl.nist.gov/div898/handbook/prc/section2/prc222.htm) · [Politis–Romano 平穩 bootstrap](https://users.ssc.wisc.edu/~behansen/718/Politis%20Romano.pdf)

## E5-D 前瞻資金調整

**【不阻擋】前一交易日登記與 TWR 原則合理。** 前一市場交易日收盤前登記、在指定換股日按固定時點生效，符合提前一天的要求。若資金流唯一有效時點為 T 日收盤估值後的 21:30，當天報酬應先用流前 NAV 算完，下一段以流後 NAV 為起點。多筆流量按各自有效時點切段並幾何鏈結。E5-A 用這條鏈結淨值算高水位，E5-B 用同一條淨值的單日報酬減基準，兩者一致。範例：流前 NAV 300 萬、純增資 150 萬，當天無損益，TWR 仍為 0%，高水位也不跳升 50%。**僅權威機構**。[CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)

**【阻擋】現行減資條款在 C 不足時無法唯一執行。** 登記的提款不能同時在 T 日 21:30 生效、依賴翌日可能不成交的賣單，又把成交款當成可立即提款的現金。最直接的固定規則是只讓足額、已交割且扣除應付與保留額後的現金在 21:30 生效，餘額不足按預定規則拒絕。若要支援遞延提款，需定義已交割現金何時扣款、是否允許部分執行、順序、失效日、賣款保留及 TWR 真正切點。D1-3 的買單預算與 E5 的撤資必須用同一套現金可用性規則。**雙方印證**。[證交所交易與交割說明](https://shl.twse.com.tw/newsArticle/library/list/4028e4f68c5cc01e018c5cc658b30001) · [櫃買交易及交割制度](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/system.html)

**【阻擋】K15 可以是淨投入上下限，仍須另訂事前容量界線。** 在 K1 為 300 萬、20 個名額滿配的簡化情境，原始每槽預算約 15 萬。900 萬時約 45 萬，若要全額下單，在 K8 為 ADV20 的 1% 下，單檔 ADV20 約需 4,500 萬；母體下限 2,000 萬只提供 20 萬名目下單額。1,000 股整張、限價與費用又會使可投入資金不同比例變動。這個算例只說明 K15 與 K8 的關係，無法估計可用容量。可在看績效前固定容量分析與拒絕條件，至少涵蓋買單截斷、現金滯留、退出集中度及開盤撮合證據。若保留 0.5～3 倍作行政區間，區間內每筆調整仍須通過預先定義的容量檢查。K15 約束的是累計投入，部位市值還會隨績效變動。**雙方印證**支持開盤與全日交易是不同撮合資訊；**未找到官方或權威依據**支持 1% ADV20 或 3 倍資金可保證本策略的開盤容量。[證交所集合競價說明](https://shl.twse.com.tw/newsArticle/library/list/4028e4f68c5cc01e018c5cc658b30001) · [櫃買開收盤資訊揭露](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/opening-closing.html)

**【阻擋】「資金異動不影響報酬與判定」需改成可驗證的命題。** TWR 消除的是入金與出金本身造成的淨值跳動。資金改變後，整張、最低費用、續抱不再平衡、K8 與待售部位仍會改變後續報酬。E5-B 還須固定同一資金指令如何進入各隨機基準帳本。若策略可提款而部分基準無可提款現金，須有事前共同的處理政策，不能事後補足或剔除基準。若使用者可依已觀察的績效任意決定金額或時點，即使提前一天登記，也不能用 TWR 推論檢定仍沿用固定資本的校準。確認性帳本應事前固定與績效無關的資金指令政策，並在策略與基準一致實施。若保留完全裁量的資金調整，可由固定資本影子帳本承擔 E5-B 的確認性判定，另在調整資金的帳本呈現 TWR 與停損。**僅權威機構**支持 TWR 的現金流處理與平穩 bootstrap 的適用條件；上述共同政策是本案所需的設計判斷。[CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/) · [Politis–Romano 平穩 bootstrap](https://users.ssc.wisc.edu/~behansen/718/Politis%20Romano.pdf)

## §G 可以裁決的細節

**【不阻擋】§G 可作為裁決機制。** 現有第 2、3 款已要求真實回測前裁決、回寫新版並經 Codex 審查。我會把通過紀錄具體化為規格版號、案例輸入與預期輸出、比對紀錄及雜湊，並寫明參考實作者與第二審查者均未使用真實策略報酬、候選排名表現或門檻結果作裁決。D4 要求兩套獨立實作，§G 另允許獨立審查者。若以人工獨立重算代替第二套程式，應寫明驗收範圍以及如何取得逐欄的獨立預期值。上列阻擋項可以在這道關卡修正並複審，修正內容須進入規格正文。**未找到官方或權威依據**規定本案必須採哪一種雙實作形式。[第 4 版 D4、§G](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md)

以下事項可由 §G 在看結果前固定：

- **E1-0 有成交日索引。** 用中途停牌、復牌、T 日零成交及歷史零股成交案例，驗證普通交易量口徑、T 只錨定當日、S1 的 55 段、波動率所需的 21 個價格及 L2 的 250 筆。C3(b) 測試應涵蓋生效日，並以 T 時點同一基礎重建整個窗口。L1／L2 對含截距的設計矩陣及標籤同乘 \(\sqrt{w}\) 後再做 `lstsq`，並用跨截面樣本數不同的例子驗證等權。**僅官方**支持市場分流與除權息事件；研究窗口屬預先登記的設計。[櫃買交易制度](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/system.html) · [證交所除權息手冊](https://investoredu.twse.com.tw/FileSystem/eBook/%E9%99%A4%E6%AC%8A%E9%99%A4%E6%81%AF%E6%89%8B%E5%86%8A.pdf) · [NumPy `lstsq`](https://numpy.org/doc/stable/reference/generated/numpy.linalg.lstsq.html)
- **E3-2 抽樣可重現性。** 現有每輪 `random(n)` 再 `integers(0,n,n)` 的次序與循環索引足以描述單輪。§G 固定 `SeedSequence(S1).spawn(3)` 的索引、`PCG64`、同用途多次呼叫是重建 Generator 還是繼續消耗、輸入型別與交易日排序。釘選 NumPy／arch 版本，保存前幾輪索引與分位數預期值，測試 `arch` 回傳非有限區塊長度時的唯一分支。**雙方印證**支持抽樣方法；**僅官方**支持 API 與亂數相容性邊界。[Politis–Romano 原論文](https://users.ssc.wisc.edu/~behansen/718/Politis%20Romano.pdf) · [arch 時序 bootstrap](https://arch.readthedocs.io/en/stable/bootstrap/timeseries-bootstraps.html) · [NumPy Generator](https://numpy.org/doc/stable/reference/random/generator.html)
- **E3-5 利率欄位與日期。** 登記臺銀原始表列名、單位、調息生效日、T0 首筆前承接值及 K9 覆蓋，並用週末／假日調息案例驗證交易日映射。定期存款與定期儲蓄存款是不同欄位。這條日鏈結是牌告利率比較基準；臺銀實際固定利率存款的契約利率依承作時點確定。**雙方印證**支持牌告資料及產品區分；本次未逐日驗證完整歷史覆蓋。[臺銀牌告利率](https://rate.bot.com.tw/twd?Lang=zh-TW) · [央行歷史牌告查詢](https://cpx.cbc.gov.tw/BIRWEB/Range/RangeSelect) · [央行固定存款利率說明](https://www.cbc.gov.tw/tw/cp-432-20659-E891B-1.html)
- **D0／D1 與揭露案例。** 驗證首輪未成交但稍後有第一筆成交、開盤延緩、無漲跌幅、跨跳動級距、已續抱股消耗一個待填名額、應收與應付跨交割日。D1-4 的影子代理應持續標明開盤容量未驗證；若報告要把成交歸因於實際開盤撮合，須有相應撮合證據。另可用 0050 的公告分割核對舊單位換發與新單位估值。**雙方印證**。[證交所開盤撮合說明](https://shl.twse.com.tw/newsArticle/library/list/4028e4f68c5cc01e018c5cc658b30001) · [櫃買開收盤制度](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/opening-closing.html) · [證交所 0050 分割公告](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信換發公告](https://api.yuantafunds.com/ECImage/ECBackstage/file/2025-06-17/ca6610a73d444bc09bc2035df79bfd25.pdf)

本判定只依上列【阻擋】項。E3 與 E5-B 的比較對象是各候選的隨機排名基準，規格也把「超越法人」列為另案。因此，即使日後通過這兩道門檻，該結果所能支持的結論仍是相對於登記基準的表現。

D／E 規格判定：需修正後再審