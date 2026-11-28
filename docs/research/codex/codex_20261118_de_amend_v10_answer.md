第 9 版的五項阻擋中，**E5-A 的 gap 計數與 D1-4 的影子容量篩選已實質解決；D2-9、D2-3(B)、D2-8 仍有三項阻擋**。剩餘問題會讓兩套實作對同一份輸入得到不同的 NAV、標籤或封存時點，應先在主規格定案，再由 §G 用人工案例驗收。本次只讀檔與查閱公開來源，未修改檔案、未執行回測。 [第 10 版規格](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 9 版審查](/C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v9_answer.md)

## 第 9 版五項阻擋的複審

1. **【阻擋】D2-9 的帳本別得知時點已補齊，解除與換發逾期仍有歧義。** 第 146 行明定證據在**首次合格的快照**解除，第 151 行卻寫取得證明的**下一個快照**起處理，E5-A 也沿用「下一個快照」。例如發放日已過，證據恰好在第 120 日 21:30 首次合格，規格雖指定解除優先，仍有當日入帳與次日入帳兩種讀法。換發缺證時停止送單是正確修補，但第 149 行只寫證明快照後的次一交易日可送單，未與正常分支的 `d_n` 明確合併。若證明早於 `d_n`，須等新單位可賣；若逾期時新股比例仍未知，第 152 行的「改以市價（或最後收盤）估值」也沒有定義 `X` 的計價單位、名額是否繼續佔用、以及仍能否送單。主規格應統一解除快照，並寫死換發最早可送單日與逾期後 `X`、名額和委託的終態。**僅官方**。證交所與元大公告相互核對停買與新單位上市日期；內部快照及逾期政策未找到官方或權威依據。 [D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:145) · [E5-A](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:241) · [證交所 0050 新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大分割公告](https://www.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250509&fund=0050&seq=1&type=other)

2. **【阻擋】D2-3(B) 已明定換發觸發與暫停，但與 D3-3 的一般出場時鐘仍衝突。** 第 131 行寫搜尋只計**該證券可交易的市場交易日**，第 159 行仍寫最多 **60 個市場交易日**。例如原定出場日無開盤，前 60 個市場交易日有停牌，第 61 個市場交易日才出現首筆可用開盤，兩條規則可分別產生有效終值與 `no_exit_open`。此外，已知 `d_n` 但換發比例直到其後才證明時，D2-3(B) 允許自 `d_n` 搜價，D2-9 則禁止在證明前建立新單位。應在主規格指定唯一倒數規則，明定一般停牌、換發暫停及缺證延續至 `d_n` 之後各如何計日，並禁止以證明前的新單位價格補作標籤。保留 K9 先到時的 `unresolved_at_K9`。**僅官方**。官方資料支持停買與復牌日期的區分；60 日倒數與標籤終態未找到官方或權威依據。 [D2-3(B)](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:126) · [D3-3](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:159) · [證交所交易制度](https://www.twse.com.tw/zh/products/system/trading.html) · [元大分割公告](https://www.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250509&fund=0050&seq=1&type=other)

3. **【阻擋】D2-8 已補上晚分類轉移點與 `d_W` 對價優先，仍未統一估值、可賣日及分類後的處理。** 第 138 行令 `termination_unclassified` 以最後收盤價沿用，第 143–144 行卻對未定案期間及跨 K9 情形給出零估值，沒有明文排除該暫態。假設 K9 位於 `d₀` 與分類快照 `s` 之間，同一部位可按最後收盤估值，也可按零估值。另若 `s` 早於新單位可賣日，第 138 行在 `s` 建立持股、套 D2-5，從次一交易日開始搜尋；第 139 行則依換入證券可賣日開始。若晚證明的類別是單純轉板，第 138 行也可能沖銷零股，第 139 行卻要求原持股與標籤延續。應把暫態估值及 K9 優先序寫明，並分別規定轉板、權利轉換及真正退出在 `s` 如何入帳、何時沖銷及何時起算搜尋。`d_W` 同拍且類別仍未證明時，已有對價證據優先於歸零，這部分已解決。**雙方印證**。官方資料支持區分掛牌終止與換發；Shumway 的研究說明遺漏下市報酬會造成偏差。具體的估值、時鐘及截止規則未找到官方或權威依據。 [D2-8](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:137) · [證交所營業細則第 50-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=50-1) · [證交所 0050 新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

4. **【不阻擋】E5-A gap 的分子與分母已對齊。** 從 `T_k+2` 的首筆報酬算到第 `n` 筆；同一天策略或任一基準路徑有多項缺證仍只計一天。價量證據齊全時，因價格條件或 10% 容量上限未成交，屬影子政策結果。第 `n` 日 21:30 鎖定終態，後續取得的證據不能翻案。此處剩餘的入帳邊界取決於第 1 項解除規則。**僅權威機構**。GIPS 支持一致適用估值政策；本案計數區間與 5% 門檻未找到官方或權威依據。 [E5-A／B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:238) · [CFA Institute，GIPS Standards Handbook for Firms](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)

5. **【不阻擋】D1-4 的 10% 定義與量源啟動條件已補齊。** 10% 是固定歷史撮合價量下的影子容量篩選。確認性試驗啟動前須核准並確立唯一官方量源，驗證市場與標的覆蓋、第一筆開盤集合競價成交量的辨識方式，以及每日能否在 21:30 前取得。量源未確立即直接 `INFEASIBLE`，試驗運行中才發生的個別缺口依 gap 規則處理。證交所資訊商店的歷史成交檔排除最近一年且須客製產製，該商品本身無法滿足每日 21:30 的條件。本次未驗證專案實際可用的量源。**僅官方**。證交所規則確認集合競價採最大成交量原則；10% 作為本案篩選比例未找到官方或權威依據。 [D1-4](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:104) · [證交所營業細則第 58-3 條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL007304&FLNO=58-3) · [證交所成交檔商品說明](https://eshop.twse.com.tw/zh/product/detail/0000000063ce6ab00163d860b694000a)

## §G 可納入的人工案例

以下可用人工輸入驗收。涉及前三項阻擋的預期值，應以修正後的主規格為據。這些邊界測例未找到官方或權威依據。 [§G 驗收規則](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:272)

- **D2-9**　同一份公告在開發帳本可證明歷史可得、前瞻帳本次日才取得；另測第 120 日截止前、同刻與截止後到件，逐日比對 `C`、`X`、NAV、名額與 `sealed_at`。
- **D2-3(B)**　出場搜尋中依序遇一般停牌與換發，分別測換發證據早於及晚於 `d_n`、新單位沖銷後為零，以及 K9 先於定案。預期輸出應逐日列出剩餘搜尋天數。
- **D2-8**　同一終止事件分別晚證明為轉板、權利轉換、真正退出；另測 K9 仍未分類，以及 `d_W` 同拍只有對價證據。核對持股、零股、現金權利與標籤各入帳一次。
- **D1-4／E5-A**　核對 `S = 10% × V_open`、超限一張、價量缺證、同日多路徑缺證、第 `n` 日截止後到件。以 `n = 250` 驗收 12 個缺口日未越線、13 個缺口日為 `INFEASIBLE`；另測量源未確立時，啟動前即定案。

E5-B 的 `PASS` 確認的是固定資本影子策略相對自身隨機基準的正算術日均超額。規格目前沒有法人機構比較基準，因此「超越法人機構」仍是策略目標，無法由此 `PASS` 推得。**僅權威機構**。 [E5-B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:249) · [CFA Institute，GIPS Standards Handbook for Firms](https://www.gipsstandards.org/standards/gips-standards-for-firms/gips-standards-handbook-for-firms/)

D／E 規格判定：需修正後再審