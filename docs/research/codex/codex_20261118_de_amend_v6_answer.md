第 6 版仍需修正。第 5 版六項阻擋中，交易成本的計算基準已實質解決，另外五項的主要改動已寫入，但仍有會改變帳本、訓練標籤或確認性判定的缺口。另有一項治理問題：開發閘門的輸入可到凍結時才登記，而 E3 結果在凍結前就會產生。

本次只讀取本機文件並查核公開來源，未修改檔案、執行回測或驗證實際 R1 覆蓋率。以下以兩份本機文件為條文依據。 [第 6 版規格](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 5 版審查](C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v5_answer.md)

### 第 5 版六項阻擋複核

| 第 5 版阻擋 | 第 6 版複核 |
|---|---|
| 1. R1 准入與版本證據 | **部分解決。** 逐來源、欄位、制度期間准入及官方生命週期交叉核對已補上。可證明版本、可證明當時可得、以及無證據時的失敗路徑，仍有互相衝突的條文。 |
| 2. 增發、換發與應收股 | **部分解決。** 逐事件 \(Q_e\)、上市才轉可賣及零股沖銷時點已寫清楚。換發仍有除零、現金權利認列及帳本狀態缺口。 |
| 3. 下市的帳本與標籤 | **部分解決。** 共用 120 日視窗、遲到證據及出場搜尋優先序已補上。視窗起點、事前公告及逾期歸零的終值仍須修正。 |
| 4. 年度缺失分子與分母 | **部分解決。** 互斥狀態、優先序、同權重與零分母規則已明定。批次缺失時如何保留買進義務及市場歸屬，仍影響 5% 年度判定。 |
| 5. 開盤委託生命週期 | **部分解決。** 首次撮合即撤、已知晚場成交一律排除、ROD 另案均已明定。未驗證代理成交仍可進入 E5-B 的確認性樣本。 |
| 6. E5-B 等距樣本與終態 | **部分解決。** 每市場交易日一筆、固定 \(n\)、同日終態優先序及 `> 5% × n` 已寫死。因果估值仍缺可用資料截止點，會影響每日報酬與停損。 |

### 【阻擋】須修改主規格

1. **C2-1／C2-2／D2-9／D3-5｜R1 必須對每次用途證明當時可得，必要事件缺證不得當成零。** 官方歷史檔有版本標示，只能證明檔案標了版本。仍須證明該值的這個版本在用途截止前已發布。D3-5 又准回溯級以 `proxy_publish` 計算封存時刻，可能讓已驗證但較晚發布的值提前進入訓練。D2-9 的「無官方來源的事件不入帳（0）」也會讓已知存在但無法證實金額或時點的事件繞過 E3 不可計算。主規格須統一規則：標籤封存不得早於所用版本的可證明可得時刻。已知必要事件缺證須走覆蓋失敗流程。對從母體剔除的未驗證證券，也須以獨立官方生命週期母表核對後判定覆蓋，避免先剔除再宣稱覆蓋充足。**僅官方。** 兩市場都有歷史查詢，但查詢頁面本身無法證明逐值原始版本與發布時刻。 [證交所除權除息計算結果](https://www.twse.com.tw/zh/announcement/ex-right/twt49u.html) · [櫃買中心除權除息計算結果](https://www.tpex.org.tw/zh-tw/announce/market/ex/cal.html) · [櫃買中心終止上櫃公司](https://www.tpex.org.tw/zh-tw/mainboard/listed/delisted.html)

2. **D2-3／D1-3／D3-2｜換發須有獨立的待換發權利與完整現金生命週期。** \(H'=\lfloor H\times換發比例\rfloor\) 可以是 0，停牌估值公式此時除以 0。即使 \(H'>0\)，舊股出帳到新股可賣之間的權利未明載於 D1-3 的 NAV 欄位。減資返還目前只寫付款日入現金，D3-2 卻只計已認列的現金。出場計價早於付款時，標籤可能漏掉已取得的返還權利。須明定待換發部位的 NAV 欄位、零新單位與不足一股對價、返還現金何時認列及沖銷，並區分停買、權利換發與恢復交易日期。0050 就有分開的停買日與正式換發日。逐事件 \(Q_e\) 的結構可保留。**僅官方。** 證交所與發行機構交叉核對 0050 時程。 [證交所 0050 分割公告](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信分割公告](https://www.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250617&fund=0050&seq=1&type=other) · [櫃買中心減資預告表](https://www.tpex.org.tw/zh-tw/announce/market/reduction.html)

3. **D2-8／D3-2／D3-3｜下市視窗須從正式生效日開始，並涵蓋已知對價及逾期歸零。** 長期停牌後終止上市時，最後交易日的次一市場交易日可能比正式終止日早數月。現行寫法會提早歸零、計入曝險，甚至提早關閉視窗。另按條文字面，下市前已取得的正式收購公告不在視窗內。到了 \(d_W\) 無證據而歸零時，D3-2 也只列 (a) 與 (b)，漏列「逾期歸零」的標籤終值。須用官方終止生效日，指定已取得對價自權利生效時納入，明列逾期分支的終值與封存時刻，並確定 D2-3／D2-4 換發或股份轉換優先時，同一事件不再走下市歸零。**僅官方。** 120 個市場交易日是專案政策，未找到官方或權威依據要求此長度。 [證交所先停買、後終止上市案例](https://investoredu.twse.com.tw/FileSystem/FileUpload/d0048d9a-e912-42ee-9c32-7a5bbff1d010.pdf) · [證交所股份轉換規則](https://twse-regulation.twse.com.tw/TW/GetFile.ashx?FileID=0000358050)

4. **C2-3／D0-5／D1-1｜批次缺失本身不能抹掉年度缺失機會。** \(E_k\) 由 \(T_k+1\) 收盤帳本產生，但帳本受 \(T_k\) 排名、續抱和出場決策影響。若某市場整份排名輸入缺失，空名額沒有可稽核的市場歸屬。若缺失也使出場清單無法產生，名額甚至可能保持 `other`。因此 \(0\le Num_y\le Den_y\) 仍成立，整批缺失卻可能得到零分子、甚至適用 `Den_y=0` 的可判定分支。主規格須給排名階段批次缺失一個可由當時資訊計算、且不依賴補資料後排名的計數或直接不可判定規則。另須統一賣單必要輸入缺失究竟是「未送」或「已送但無法判定」，目前 C2-3 與 D0-5 會讓兩者落在不同計數。**未找到官方或權威依據。** 這是專案內部計數矛盾。 [第 6 版 C2-3](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:47) · [第 6 版 D0-5](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:80)

5. **D1-4／E5-B｜`open_match_unverified` 需要約束確認性成交。** 假設首輪沒有成交，稍後第一筆成交價低於買進限價一檔。若缺首輪紀錄，第 6 版會容許全額代理成交，儘管依影子委託生命週期，該筆委託當時已撤。事後加旗標無法改變它已進入 NAV 與 PASS 判定。須固定確認性帳本對無法驗證的事件採不成交，或按事先寫死的證據缺失規則使該次試驗不可判定。開發用代理可另行揭露。即使驗證了首輪，成交仍是影子推估，K8 的全日金額限制未證明該次撮合容量。**僅官方。** [證交所營業細則第 58-3 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=58-3) · [證交所開盤價定義](https://investoredu.twse.com.tw/pages/TWSE_InvestmentQA_all.aspx?Page=1&searchText=%E9%96%8B%E7%9B%A4) · [櫃買中心開收盤制度](https://www.tpex.org.tw/zh-tw/mainboard/trading/rules/opening-closing.html)

6. **E5-A／E5-B｜因果估值須有固定截止點，停損與檢定須共用當日估值。** 條文明定判定日為第 \(n\) 日收盤，但未定義當日收盤資料最晚何時取得、何時算作缺失，以及晚到資料是否改寫既有 \(x_t\) 或 `carried_valuation`。例如第 \(n\) 日官方行情收盤後才取得，同一筆資料能否進入第 \(n\) 日估值，可能改變終態。須鎖定每日估值快照截止點、封存及更正政策，並明確區分正常停牌沿用與資料缺失沿用。E5-A 的停損須使用與 E5-B 同一套因果 NAV，避免一條整本沿用、另一條只沿用缺值部位。每日等距、固定 \(n\)、跨路徑按日去重與嚴格大於 5% 的設計可以保留。**僅權威機構。** 文獻支持相依平穩序列的區塊重抽，以及事先定義估值政策。未找到官方或權威依據支持 5% 是通用界線。 [Politis–Romano 平穩 bootstrap](https://doi.org/10.1080/01621459.1994.10476870) · [CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)

7. **K9／K10／K11／§G｜開發閘門的自由度須在第一次真實 E3 前鎖定。** K9 截止日和 K10 的 S0 目前寫凍結時登記，§G 明文要求第一次真實 E3 前封存的是黃金案例通過紀錄。若先看 E3，再鎖 K9 或隨機基準與重抽種子，即可改變期間、比較基準或信賴下界。須在第一次真實 E3 前，以時間戳封存 K9、資料版本與准入表、S0／S1、初始 F1 家族及全部影響閘門的規則。E4 可繼續依既定登記治理擴充家族，保留每次嘗試與結果。**僅權威機構。** [DSR 原論文](https://doi.org/10.3905/jpm.2014.40.5.094) · [PBO／CSCV 原論文](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)

### 【不阻擋】可由 §G 裁決並回寫

- **E5-D 逐筆容量檢查。** 第 5 版指出的平均值掩蓋單筆超限已修正。現版有逐檔 20% 比例檢查與任一筆超過前 20 名 ADV20 中位數 1% 的拒絕條件。§G 須釘選 \(T_k\) 參考價欄位、排名不足 20 名或部分 ADV20 缺失時的分母與中位數、股數計算與金額換算是否使用同一價格，以及同一生效點多筆調整按何順序更新實際帳本。用「僅一檔超中位數上限」、「恰 4 檔／5 檔需截斷」和「兩筆個別合格但合計碰 K15」驗收。**未找到官方或權威依據**支持 1%／20% 是可成交容量。TWR 的外部現金流切段方法有**僅權威機構**依據。 [第 6 版 E5-D](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:236) · [CFA Institute GIPS 手冊](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)
- **K4–K7 成本文字與取整。** 0.1425% 與 20 元可保留為使用者確定的研究成本。K4 的「上限費率」應改為「研究採用費率」，因為證交所第 94 條容許超過此值，並要求事前通知。K7 按官方適用版本核對。就本次查核，普通新臺幣逐筆證交稅採 `floor` **未找到官方或權威依據**，可照現有安排在 §G 核對並記錄專案取整規則。費率及通知規定為**僅官方**。 [證交所營業細則第 94 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=94) · [財政部證券交易稅條例](https://law-out.mof.gov.tw/LawContent.aspx?id=FL006079)
- **其餘黃金案例。** 主規格修正後，§G 可裁決同日多筆 \(Q_e\) 的穩定排序、定案日與跨年歸屬、無既有收盤價時的估值分支、恰等於 5% 的測試、E4 冠軍名單時間點、數值套件版本及亂數重建細節。公告日期與交易日的測試可用官方制度，專案內同日排序與 5% 邊界**未找到官方或權威依據**。 [第 6 版 §G](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:251) · [櫃買中心除權除息預告表](https://www.tpex.org.tw/zh-tw/announce/market/ex/announce.html) · [arch 官方 API](https://arch.readthedocs.io/en/stable/bootstrap/generated/arch.bootstrap.optimal_block_length.html)

依目前的主比較定義，即使 E5-B 得到 PASS，確認的也是固定資本影子策略相對自身隨機排名基準的正算術日均超額。0050 與現任冠軍目前屬揭露項目。「超越法人機構」仍是研究目標，現有 PASS 本身無法回答該比較。這一點未列入本次阻擋。 [第 6 版 E3-0、E3 揭露與 E5-B](C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:169)

D／E 規格判定：需修正後再審