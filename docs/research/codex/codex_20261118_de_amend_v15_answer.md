第 14 版指出的兩項阻擋，**就原來的問題均已實質解決**。第 15 版仍有一項主政策須先寫明：D2-0 如何處理在權利歸屬或舊股停買前就已齊備的完整證據。這會改變現金認列日與 NAV，足以影響經濟結果。本次僅唯讀審查規格與前版意見，未執行回測。

## 第 14 版兩項阻擋的複核

- **【不阻擋｜已解決】D2-8 的對價分支不能繞過 `s*`。** 第 15 版將提前公告、視窗內公告及逾期歸零的對價分支限定於真正退出。唯一例外是 `d_W` 快照仍無類別證明、已有合格對價證據。若同一快照已證明屬權利轉換，即使附現金，也走 D2-0，現金依 `s*` 認列。證交所規則支持區分停買、終止上市與換入證券上市等時點。**僅官方**。`s*` 與 `d_W` 分支屬專案政策，未找到官方或權威依據指定這些入帳規則。[第 15 版 D2-8](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:142) · [證交所營業細則] (https://twse-regulation.twse.com.tw/TW/law/DAT0201.aspx?FLCODE=FL007304)
- **【不阻擋｜已解決】標籤定案與等待時鐘已統一。** D2-3(B)、D2-8 的權利轉換及 D2-9 均交由 D3-3 決定標籤。`termination_unclassified` 等待日同時排除在 60 個可搜尋日及 250 個市場交易日上限之外，停止等待後保留已計日數。K9 當日 21:30 的合格證據仍按終態優先序處理，定案後證據只進稽核紀錄。**僅權威機構**。Shumway 的研究支持保留下市結果以免產生偏誤，未找到官方或權威依據指定本案的雙時鐘與優先序。[第 15 版 D3-3](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:168) · [Shumway，《The Delisting Bias in CRSP Data》](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)

## 仍須先寫明的主政策

**【阻擋】D2-0 將「證據齊備」直接定為「權利入帳」，缺少權利尚未歸屬、`X` 尚未建立時的生效門檻。** D2-0 把 `s*` 定為全部欄位首次合格的快照，並要求當拍認列 `D`、扣減 `X`。D2-1 卻要依 `d_s` 前一日收盤持股確認歸屬，`X` 也要等舊股停買或進入暫態才建立。D2-3(B) 另列 `d_r` 為一般換發的現金認列日，但 D2-0 明定抵觸時由其優先。

以人工時序為例：第 1 日公告已完整證明換發比例、可賣日與附帶現金，第 4 日才是歸屬判定日，第 5 日停買，第 7 日為 `d_r`。若部位在第 3 日賣出，第 1 日按 `s*` 入帳會認列最終未取得的現金權利。若部位一直持有，規格也沒有明定應在第 5 日或第 7 日認列現金並扣 `X`。兩者會產生不同的每日 NAV，並可能影響 E5-A 停損及 E5-B 判定。請在 D2-0 明定提前齊備的證據何時可首次入帳、同日先確認歸屬還是先建立 `X`、以及 `m` 採證據快照或實際入帳快照起算，再同步 D2-3(B) 的 `d_r` 條文。這需要先決定認列政策，§G 再據以驗收。**僅官方**。證交所規則可核對公司行動各日期，未找到官方或權威依據替本案決定影子帳本的認列日。[第 15 版 D2-0 至 D2-3(B)](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:122) · [E5-A 至 E5-B](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:250) · [證交所營業細則](https://twse-regulation.twse.com.tw/TW/law/DAT0201.aspx?FLCODE=FL007304)

## §G 可用人工案例裁決與驗收

- **【不阻擋】`d_W` 同拍分流。** 用相同的已發放現金，分別測試「同拍證明權利轉換且證據齊備」、「只證明是權利轉換」、「只有合格對價證據」及「兩者皆無」。逐欄核對 `X`、`D`、`C`、名額、最早送單日及標籤。未找到官方或權威依據指定本案的 `d_W` 分流。[D2-8](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:142)
- **【不阻擋】等待與搜尋邊界。** 讓樣本累積到第 249 個計入上限的市場交易日後進入暫態。測試原定出場日有新市場開盤價、但分類證據到當晚才合格的情形，確認該價格不被採用。另測試第 60 個可搜尋日有價與無價，以及退出對價於 K9 21:30 同拍合格或晚一拍，逐筆驗證終態、`label_available_at` 和 `sealed_at`。**僅權威機構**。下市缺漏的偏誤有研究支持，這些邊界屬專案政策。[D3-3 至 D3-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:168) · [Shumway，《The Delisting Bias in CRSP Data》](https://doi.org/10.1111/j.1540-6261.1997.tb03818.x)
- **【不阻擋】單一視窗與認列後的交接。** 主政策補明後，用提前齊備、分批補證、末日 21:30 齊備及晚一拍四組輸入，搭配已發放現金和換入 700 股，驗證只認列一次現金、`m` 日移除 `X` 並沖銷零股、名額釋出後不送單。未找到官方或權威依據指定本案的 120 日視窗與零股沖銷政策。[D2-0、D2-5](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:122) · [§G](/C:/Users/user/Documents/taiwan-signal/docs/research/MASTER_PLAN_DE_AMENDMENT_20261118.md:289)

D／E 規格判定：需修正後再審