**第 15 版唯一的【阻擋】已實質解決。第 16 版未發現新增【阻擋】。** 本次採唯讀審查，未修改檔案或執行回測。剩餘事項可在 §G 用人工案例裁決、回寫規格並複審。

## 第 15 版阻擋複核

第 16 版把**證據齊備、權利歸屬、入帳、可送單**分成四個時點。沿用第 15 版的人工案例，假設第 1 日證據齊備、第 4 日收盤判定歸屬、第 5 日停買賣、第 7 日為 `d_r`。若第 3 日已賣清，第 4 日收盤持股為零，全程不建立 `X`，也不認列換發對價。若第 4 日收盤仍持有，第 5 日先判定歸屬、再建立 `X`，於當日 21:30 的 `r` 認列現金並記錄換入股數。第 7 日只記錄官方日期。換入部位最早自 `m＝max（r 的次一交易日，可賣日）` 建立及送單。若證據在停買賣後才齊備，`r` 隨之順延，先前 NAV 不回寫。**僅官方**。官方資料支持停買賣、換發與恢復買賣是可分開的日期。`s*`、`r`、`m` 的帳本時序未找到官方或權威依據，屬本案政策。[第 15 版意見](/C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v15_answer.md) · [第 16 版 D2-0](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:122) · [證交所營業細則第 53-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=53-1)

## 【不阻擋】納入 §G 的案例與文字回寫

1. **統一各分支的 `r`、`m`。** D2-4 已直接採 `r`／`m`。D2-8 與 D2-9 的 `m` 公式也已同步，但現金或股數的敘述仍殘留 `s`／`s*`。D2-3(B) 第 136 行仍保留以比例是否在 `d_r` 前證明來分流的舊句。D2-0 已明訂抵觸時以本條為準，因此主政策可以確定。請用「比例在 `d_r` 前已知，但其餘必要證據於 `d_n` 當日 21:30 才齊備」驗收。預期 `r` 為 `d_n` 當晚，當日開盤無換入持股、無委託、無零股沖銷。三者最早於 `m` 生效。同步清理 D2-5 與 E5-A 的引用，並測試 `m` 日沖銷後可賣股為零時，名額在 `m` 釋出。**僅官方**。證交所與元大投信公告可核對 0050 的停止買賣和恢復買賣日期。人工案例中的晚到證據與帳本動作屬本案政策，未找到官方或權威依據。[D2-3(B) 至 D2-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:133) · [D2-8、D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:143) · [證交所 0050 新聞稿](https://wwwc.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信 0050 公告](https://www.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250509&fund=0050&seq=1&type=other)

2. **逐欄驗收歸屬與現金時序。** 至少涵蓋 `s*` 早於、等於、晚於 `X` 建立日，以及建立日前一交易日收盤持股為零。保留持股的案例放入兩筆現金，一筆發放日早於 `r`，一筆晚於 `r`。核對 `r` 扣減 `X`、各筆只入 `C` 一次，以及當日 21:30 認列的現金不回流至當日開盤。另用非交易日的官方生效日或發放日，裁決如何映射至市場交易日快照，逐日驗收 NAV。**專案快照與現金入帳時序未找到官方或權威依據。** [D1-3 與 D2-0](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:97) · [§G](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:290)

3. **驗收晚分類、期限及標籤交界。** 用同一個 `termination_unclassified` 部位，分別測試 `d_W` 當日 21:30 取得完整轉換證據、僅取得類別證據、僅取得合格對價證據，以及兩者均無。另測次日才取得證據、K9 落在暫態，以及進入暫態前已累積 249 個計入搜尋上限的市場交易日。兩套實作逐欄比對 `X/D/C`、名額、60／250 日計數、`confirmatory_gap`、標籤終態及 `sealed_at`。**僅權威機構**。Shumway 的研究支持特別檢查下市事件造成的報酬偏差。這些視窗與優先序屬本案政策，未找到官方或權威依據。[D2-8 至 D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:143) · [Shumway，*The Delisting Bias in CRSP Data*](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

主政策已足以進入獨立審查。上述案例與文字同步應依 §G 在第一次真實資料回測前完成，並讓兩套實作對同一輸入產生一致的帳本和終態。

D／E 規格判定：可進入獨立審查