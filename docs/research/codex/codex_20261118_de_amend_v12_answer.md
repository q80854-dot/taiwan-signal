第 12 版解決了「同一快照取得完整證明」時的入帳與送單順序，也補上晚分類時已發放現金的處理。第 11 版三項阻擋中，第 1、2 項仍未完整解決，第 3 項在原反例範圍內已解決。D2-0 目前還無法涵蓋所有晚證明情形。以下以條文和人工時序反例審查，未修改檔案，也未執行回測。 [第 12 版規格](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md) · [第 11 版審查意見](/C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v11_answer.md)

## 第 11 版三項阻擋的複核

| 第 11 版問題 | 第 12 版結果 |
|---|---|
| 1. 換發解除及晚分類轉換缺少統一估值 | **部分解決。** 同一快照 `s` 已具備完整證明時，`X` 延續至 `m`、現金在 `s` 認列、新股到 `m` 才計值並套 D2-5，最早在 `m` 送單。分批證明和沖銷後零持股的路徑仍有缺口。 |
| 2. 永久缺失、250 日上限及 K9 的優先序 | **部分解決。** D2-9 已明定 `event_unverified` 優先於換發搜尋與其他終值，D3-3 也明定 D2-8 尚在等待時豁免 250 日上限。①～⑤ 仍無法依「取第一個成立者」得到一致的 K9 終態，且一般搜尋上限與 D2-8 接管後的搜尋尚未接合。 |
| 3. 晚分類為真正退出時，已發放現金如何入帳 | **原反例已解決。** D2-8 晚分類分支已指定已發放者於 `s` 入 `C`、尚未發放者保留 `D`，且 `d_W` 同拍僅有對價證據時也適用。已先分類為真正退出、對價證明才晚到的平行路徑，仍需套用同一規則。 |

## 【阻擋】須修正的主規格

1. **D2-0 用一個 `s` 同時觸發現金認列、換入股數與可賣日，分批證明時沒有唯一且因果的結果。** 人工反例是 `s₁` 證明類別及已發放的現金、`s₂` 才證明換股比例、`s₃` 才證明可賣日。依「類別、比例或對價首次合格」，`s₁` 已觸發，但當時無法記錄 `H′` 或計算 `m`。若等到 `s₃` 才觸發，已可證明的現金推遲入帳。反過來，先取得股票端證明、轉換後才取得現金端證明時，也須定義 `X` 已移除後如何補認列，以及同一筆對價如何防止重複入帳。請在 D2-0 定義股票端、各筆現金端與發放證據各自的觸發條件，並明定已知但未證明的欄位是否阻止轉換。D2-8 第 149 行的「已分類、晚得對價」也應引用同一現金規則，否則發放日早於認列日時，仍有一筆 `D` 錯過轉入 `C` 的時點。**雙方印證**，證交所與櫃買均區分換股率與現金退還；分批證明的帳本時序未找到官方或權威依據。 [D2-0](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:122) · [D2-8](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:149) · [證交所第 67-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=67-1) · [櫃買減資恢復交易參考價](https://www.tpex.org.tw/zh-tw/announce/market/reduction/reference.html)

2. **晚證明且沖銷後為零股時，帳本轉換日與標籤定案日仍會分離。** D2-0 要到 `m` 才建立持股並套 D2-5，D2-3(B) 卻仍要求零可賣股的標籤在 `d_n` 定案。若 `s > d_n`，在 `d_n` 尚無法知道沖銷結果。D3-5 能擋住過早封存，仍未指定應在 `s` 或 `m` 定案，也未統一零股時 `X` 消滅及名額釋出的時點。若走 D2-8 晚分類轉換且未觸發 D2-9，D2-8 又把標籤定在換入證券的出場計價日，即使實際上已無股可賣。請把「轉換後可賣股為零」的 `X`、名額、現金終值及標籤時點寫入共用規則。**僅官方**，證交所公告有每千股換發 700 股的實例；整張沖銷後的帳本與標籤時點未找到官方或權威依據。 [D2-3(B)](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:133) · [D2-8 權利轉換](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:145) · [證交所臺產現金減資公告](https://accessibility.twse.com.tw/zh/announcement/announcement/detail.html?id=C76257119FFC11F0AC832D9568472C08)

3. **D3-3 把「等待」和「截至 K9 的終態」放進同一個先命中序列，並漏掉 D2-8 接管後的計時規則。** 若 K9 當晚已有 D2-9 缺證，但要到 K9 後才解除或滿 120 日，①命中 `event_unverified`，⑤與第 (4) 款則要求 `unresolved_at_K9`。對仍待分類的下市樣本，②命中「等待」，D2-8 卻已指定 K9 當晚輸出 `unresolved_at_K9`。另一個反例是第 250 日仍在等待分類、第 251 日證明為轉板、第 252 日首度可搜尋。現文未決定完成分類後應立即套用已過的上限，還是續查新市場的價格。這些分支會改變標籤、`sealed_at` 或訓練樣本。請明定 K9 截點如何套用於尚未定案的狀態，並寫清 D2-8 接管時哪些時計保留、轉板或轉換後如何恢復、真正退出如何直接產生終值。**僅權威機構**，Shumway 支持下市報酬處理會影響估計；本案的 K9、時計與終態優先序未找到官方或權威依據。 [D3-3 至 D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:167) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

## 【不阻擋】納入 §G 的人工案例

下列案例可在主規則修正後，由兩套實作逐欄驗收。`X`、`D`、`C`、持股、名額、委託、缺失原因及封存時刻都應列入預期輸出。

- **公告日與交易日映射。** 測 `s < d_n`、`s = d_n` 且證明在晚間、`s > d_n`，加上圓整後仍有整張和只剩零股兩種部位。逐日核對 `m`、D2-5、估值及首筆可送委託。**僅官方**，證交所新聞稿與元大投信公告互證 0050 的停買與恢復日期；本案送單規則未找到官方或權威依據。 [證交所 0050 新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信換發公告](https://wwwc.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250617&fund=0050&seq=1&type=all)
- **證明與發放邊界。** 測已發放、同日發放、未來發放、分批證明及重複收到同一公告。另測第 120 日剛好 21:30 合格、晚一秒，以及官方時間相同但前瞻實際封存時刻不同。逐欄核對現金只入帳一次、舊 NAV 不回寫，以及 `confirmatory_gap` 的日數。案例切點未找到官方或權威依據。 [D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:153) · [E5-A](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:246)
- **標籤競合。** 測第 60 個可搜尋日有價與無價、第 250 日同拍取得終止證據、`d_W` 同拍只有對價、K9 當晚與下一快照才取得證明，以及 `no_entry_open` 與權利事件重疊。驗收每筆標籤只有一個終態，並核對截面 `sealed_at` 及訓練納入結果。案例切點未找到官方或權威依據。 [D3-3 至 D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:167) · [§G](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:285)

D／E 規格判定：需修正後再審