第 13 版實質解決了「部分證明何時入帳」和「換發後零可賣股何時釋出名額」兩個核心問題。仍有三個主政策缺口會改變 NAV、訓練截面或 E3 判定，須先回寫規格，再用 §G 驗證。本次以只讀方式比對兩版及查核來源，未執行回測。

## 第 12 版三項阻擋的處理結果

| 第 12 版阻擋 | 第 13 版判斷 |
|---|---|
| 1. 部分證明的入帳時點，以及真正退出時已發現金的處理 | **核心已解決。** D2-0 明定第一個完整快照 `s*` 才一次認列現金及記錄股數。D2-8 以發放日與證據合格快照較晚者入 `C`，涵蓋已發現金。各路徑適用哪一個證明期限仍未寫全，見阻擋 1。 |
| 2. 沖銷至零股後的帳本及標籤時點 | **就換發而言已解決。** `m` 移除 `X`、釋出名額且不送單，已認列的 `D／C` 保留。公司行動排除使標籤毋須等到 `m`。合併與股份轉換是否一律走同一路徑仍有缺口，見阻擋 2。 |
| 3. 等待、搜尋時鐘與 K9 的競合 | **部分解決。** 轉板保留已計日數，分類等待暫停兩個搜尋計數，真正退出走 D2-8。K9 後才得知的排除事件與既有終態如何競合仍未解決，見阻擋 3。 |

**雙方印證。** 證交所與元大投信的 0050 資料都區分停止交易、換發及恢復買賣，支持按事件日期分開處理。`s*`、`m` 與名額釋出屬專案帳本政策。 [第 12 版審查](/C:/Users/user/Documents/taiwan-signal/docs/research/codex/codex_20261118_de_amend_v12_answer.md) · [證交所新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信申報公告](https://wwwc.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250617&fund=0050&seq=1&type=all)

## 必須回寫的主政策

1. **【阻擋】D2-0 的 120 日起算點及逾期優先序未對每條路徑定義。** D2-0 寫「自各條起算點」，D2-3(B) 列出 `d_s／d_r／d_n`，卻未指定一般換發從哪一天起算。D2-8 從 `d₀` 起算的是分類視窗，D2-9 從得知時點起算的是缺證視窗。假設第 119 日取得轉換類別、第 121 日才取得最後一欄證明，沿用原視窗會沖銷 `X` 並釋出名額，另開視窗則會保留 `X` 並在 `m` 建倉。請逐路徑指定起算點、分類後是否延續原期限，以及多個期限同時適用時的優先序。人工案例可以驗證結果，但無法從現文決定採哪一套期限。**僅官方**，證交所條文支持區分現金返還、換股比例及新股開始買賣，未找到官方或權威依據可決定本案的 120 日政策。 [D2-0](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:122) · [D2-8／D2-9](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:142) · [證交所營業細則第 67-1 條](https://twse-regulation.twse.com.tw/tw/law/DOC01.aspx?FLCODE=FL007304&FLNO=67-1)
2. **【阻擋】同一合併或股份轉換仍有兩條帳本路徑。** `d₀` 尚未分類、後來取得權利轉換類別時，D2-8 明確導向 D2-0。若同一事件在 `d₀` 前已證明類別，D2-8 三類區分仍指向 D2-4，而 D2-4 只寫按公告比例換入、認列現金、沿用名額，未明確引用 `s*／m` 與 D2-5。D2-0 的優先條款可以處理已納入的事件，但 D2-4 自身是否全數納入，仍會改變結果。例如取得 700 股及現金時，套 D2-0 會在 `m` 沖銷並釋出名額，照 D2-4 字面則可能繼續持有該名額。請明定 D2-4 的適用範圍，並讓已知分類與晚取得分類兩條路徑明確引用同一帳本規則，或列出有意保留的差異。**未找到官方或權威依據**可決定本案的零股沖銷及名額政策。 [D2-4／D2-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:138) · [D2-8 三類區分](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:147)
3. **【阻擋】公司行動排除尚未受單一、不可改寫的標籤終態規則約束。** 例：樣本到 K9 21:30 仍為 `termination_unclassified`，次日才首次證明是權利轉換。D3-3 要求在 K9 記 `unresolved_at_K9`，也要求公司行動在得知時永久排除且「不受 K9」影響。若次日排除能覆蓋既有終態，缺失原因及 `sealed_at` 就可能改變。類似地，已於第 250 日定案的 `no_exit_open`，也需要明定晚知事件能否重開。建議寫成單一規則：只對仍未定案、且在 K9 21:30（含）前有合格證據的樣本立即排除。已定案樣本及 K9 之後的證據只記稽核紀錄。再明定同一快照同時遇上排除、真正退出或搜尋屆限時誰優先，並移除 D3-3 末尾重複的舊分支。**僅權威機構**，研究支持保留退出報酬及避免系統性遺漏。未找到官方或權威依據可決定本案的 K9 與封存優先序。 [D3-3～D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:167) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

## 選擇偏差與應納入 §G 的細節

**【不阻擋】公司行動排除會改變訓練目標的母體。** 依當時可證明的資訊即時排除，在終態規則修正後可避免回填。L1／L2 的 `y` 仍是在有標籤的子樣本內重新排名。即使被排除的個股只有一檔，其餘個股的百分位也可能改變。換發、權利轉換及缺證也可能集中於特定市值、流動性或財務狀況的公司，偏差方向無法先驗判定。保留真正退出的標籤可減少傳統下市偏差。E3 帳本仍照常納入這些事件，因此標籤排除本身可以成立為預先指定的訓練政策。E3 的比較對象是候選各自的隨機排名基準，「超越法人機構」仍是研究目標。**僅權威機構。** [D3-4／E3-0](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:169) · [樣本選擇偏差研究](https://research.ibm.com/publications/on-sample-selection-bias-and-its-efficient-correction-via-model-averaging-and-unlabeled-examples) · [Shumway，下市偏差研究](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

**【不阻擋】逐期排除比例足以提示有排除，單一總比率不足以辨識集中性。** §G 宜先固定分母為原抽樣框，分列換發、權利轉換、`event_unverified`、其他缺失及真正退出保留數，並用既有決策時特徵的十分位呈現排除集中度。人工案例應核對 `y` 的分母只含有標籤樣本，`sealed_at` 則取原抽樣框全體終態時刻的最大值。這些是揭露與驗收細節，可在看任何真實結果前確定，毋須新增通過門檻。**僅權威機構**，研究支持檢視選擇機制與特徵分布。未找到官方或權威依據要求本案採特定揭露格式。 [D3-4～D3-6](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:169) · [Zadrozny，樣本選擇偏差下的學習與評估](https://www.math.kth.se/matstat/gru/sf2935/zadrozny.pdf)

主政策回寫後，§G 可用人工案例驗收以下邊界：

- **換發帳本。** 分批證明、明確無現金對價、數筆不同發放日、已發現金、證據恰在期限日 21:30 合格，以及 `m` 恰落在待填集合鎖定日前後。逐欄核對 `X／D／C`、可賣股、名額及首次可送單日。**雙方印證**，官方資料支持換發時序。上述帳本時鐘為專案政策。 [證交所新聞稿](https://www.twse.com.tw/staticFiles/news/news/tsecnews/8a8216d696b406fc0196ce27c2e90063.pdf) · [元大投信申報公告](https://wwwc.twse.com.tw/zh/ETFortune/announcement?company=A00005&date=20250617&fund=0050&seq=1&type=all)
- **搜尋與標籤。** 第 60 個可搜尋日有價或無價、第 250 日落在分類等待期間、轉板後恢復原計數、真正退出在 `d_W` 同拍取得對價、K9 同拍與次拍才取得證據，以及無進場開盤後又公告公司行動。每例核對唯一終態、`label_available_at`、`sealed_at` 及是否入訓練。**未找到官方或權威依據**可決定這些專案邊界。 [D3-3～D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:167) · [§G](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:286)

D／E 規格判定：需修正後再審