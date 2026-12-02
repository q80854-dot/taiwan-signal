建議第一批做 **8 項**。先把主題、裝置版型、資訊密度、自選股樣式與排序集中到「個人設定」，再加入行情閃動開關、漲跌配色、色弱友善配色。前六項可拆成小改動交付。後兩項共用一套配色實作，驗收時要一起覆蓋 K 線、迷你走勢、熱力圖、漲跌家數與成交量柱。

本次唯讀檢查 `templates/dashboard.html` 與 `app.py`，未修改檔案。下方前端行號均指 `templates/dashboard.html`。

## 1. 個人化清單與優先順序

「半天內」以單項純前端改動估算。共用設定頁、帳號同步修補、跨圖表驗收另計。

| 難度 | 設定 | 常見做法與使用價值 |
|---|---|---|
| 簡單 ★ 1 | 淺色／深色主題 | TradingView 提供介面與圖表的明暗主題，方便在不同光線下閱讀。[TradingView 主題](https://www.tradingview.com/support/solutions/43000478062-how-to-enable-disable-dark-theme/) |
| 簡單 ★ 2 | 自動／手機／電腦版型 | 券商看盤工具提供預設版面，本站可利用既有裝置判斷與手動覆寫，讓橫放手機或小視窗仍能選到合適版型。[元大交易系統](https://friendly.yuanta.com.tw/Index/IntroTrading) |
| 簡單 ★ 3 | 舒適／緊湊密度 | 券商 App 有多欄位與區塊報價等呈現方式，本站可先用列距控制同屏能看多少檔股票。[投資先生報價模式](https://www.yuanta.com.tw/eyuanta/webfile/resourcesFile/d715530e-872e-4b7b-b5a5-bfe410767a29.pdf#page=12) |
| 簡單 ★ 4 | 自選股預設樣式 | 券商 App 提供多種報價模式，預設樣式可讓使用者直接進入最常看的報價、基本或籌碼視圖。[投資先生報價模式](https://www.yuanta.com.tw/eyuanta/webfile/resourcesFile/72949ec5-7bb9-475e-a6e5-b7c8a9394ef8.pdf#page=11) |
| 簡單 ★ 5 | 自選股預設排序 | 報價清單常提供欄位與排序控制，記住排序可省去每次重選，並讓使用者快速找到常看的標的。[鉅亨欄位設定](https://traderoom.cnyes.com/global/setup.htm) |
| 簡單 ★ 6 | 行情更新閃動 | 專業圖表常讓使用者調整畫面提示，本站可從現成的報價底色動畫著手，降低密集更新時的視覺干擾。[TradingView 圖表設定](https://www.tradingview.com/support/solutions/43000748166-how-to-configure-your-supercharts/) |
| 中等 ★ 7 | 紅漲綠跌／綠漲紅跌 | XQ 與 TradingView 提供 K 棒配色設定，切換整套行情配色可配合台股或海外市場的閱讀習慣。[XQ K 棒設定](https://www.xq.com.tw/learn/beginner/candlestick-color/) · [TradingView 圖表設定](https://www.tradingview.com/support/solutions/43000748166-how-to-configure-your-supercharts/) |
| 中等 ★ 8 | 色弱友善配色 | XQ 示範橘藍 K 棒與空心樣式，本站可用橘藍配合符號、線型和文字，提高漲跌辨識度。[XQ 配色與即時預覽](https://www.xq.com.tw/learn/beginner/candlestick-color/) |
| 中等 | 自選股欄位顯示與順序 | Yahoo 股市 VIP、鉅亨與券商 App 提供自訂報價欄位，使用者可把有限的螢幕空間留給常看的數字。[Yahoo 股市 VIP](https://tw.stock.yahoo.com/subscription/) · [鉅亨欄位設定](https://traderoom.cnyes.com/global/setup.htm) · [投資先生欄位設定](https://www.yuanta.com.tw/eyuanta/webfile/resourcesFile/d715530e-872e-4b7b-b5a5-bfe410767a29.pdf#page=26) |
| 中等 | 預設 K 線週期、主副圖與成交量顯示 | XQ、TradingView 支援週期與指標配置，可減少每次開圖都要重設的操作。[XQ 手機版手冊](https://www.xq.com.tw/xqapp/manual.pdf#page=61) · [TradingView 版面指南](https://www.tradingview.com/support/solutions/43000746975-tradingview-layouts-a-quick-guide/) |
| 中等 | 熱力圖面積、著色指標與分組 | TradingView 熱力圖可切換面積、顏色與群組，方便看成交集中度或類股強弱，本站可先用已有資料做選項。[TradingView 熱力圖設定](https://www.tradingview.com/support/solutions/43000794279-heatmap-view-mode/) |
| 困難 | 多套看盤工作區、拖曳面板與多圖聯動 | XQ、TradingView 支援儲存版面與多圖配置，可分別保留盤中監控與盤後分析的工作區。[XQ 自設畫面](https://www.xq.com.tw/learn/advanced/customscreen03/) · [TradingView 多圖版面](https://www.tradingview.com/support/solutions/43000692404-layouts-charts-drawings-indicators-and-their-interaction/) |
| 困難 | 擴充到價與事件通知 | Yahoo 股市與券商 App 的到價提醒可減少盯盤時間，擴充到新事件、投遞管道或排程需另立功能規格。[Yahoo 股市 VIP](https://tw.stock.yahoo.com/subscription/) · [投資先生到價警示](https://www.yuanta.com.tw/file-repository/content/mr_invest/video.html) |

## 2. 首批 8 項的落地做法

| 項目 | 預設與儲存 | 程式落點與首次繪製 |
|---|---|---|
| **1. 主題** | **淺色**。訪客用 `dashTheme`，登入同步 `prefs.theme`。 | 把 [`toggleTheme()`：7869](/home/user/taiwan-signal/templates/dashboard.html:7869) 與 `MyPrefs.apply()` 共用的套用動作收成 `applyTheme()`，統一更新 `data-theme`、`theme-color`、控制項與已掛載圖表。保留 [head：12](/home/user/taiwan-signal/templates/dashboard.html:12) 的預載與 `dashThemeV3` 遷移。統一深色 `theme-color`，並將讀取 localStorage 失敗時目前的深色 fallback 改成淺色。 |
| **2. 裝置版型** | **自動**。訪客與登入者均存本機 `dashViewMode`，手機與電腦可各自保留選擇。 | 在設定頁提供三選一，接 [`applyForcedMode()`：7822](/home/user/taiwan-signal/templates/dashboard.html:7822) 與 `resetViewMode()`。先更新 class、`__dev.manual` 並執行 `__devGeo()`，再更新控制項。首次繪製沿用 [head 的 `geo()`：31](/home/user/taiwan-signal/templates/dashboard.html:31)，保留橫放、平板觸控與安全區判斷。 |
| **3. 資訊密度** | **舒適**。首批沿用本機 `dashDensity`，跨裝置同步可獨立排期。 | 將 [`toggleDensity()`：7862](/home/user/taiwan-signal/templates/dashboard.html:7862) 拆成可明確指定值的套用動作，復用 [`.density-compact`：2805](/home/user/taiwan-signal/templates/dashboard.html:2805)。[head：14](/home/user/taiwan-signal/templates/dashboard.html:14) 繼續先套 class，按鈕掛載後依實際值補 `aria-pressed`。緊湊模式縮列距，保留字級與觸控目標。 |
| **4. 自選股樣式** | **報價 `quote`**，另有 `basic`、`chips`。本機 `mwPref.view`，登入同步 `prefs.view`。 | 復用 [`mwLoadPref()`／`mwSavePref()`：7388](/home/user/taiwan-signal/templates/dashboard.html:7388) 與 [`mwView()`：7619](/home/user/taiwan-signal/templates/dashboard.html:7619)。登入後第一次進自選股時，若同步仍在進行，可先顯示清單骨架。若樣式在首次請求後改變，依 [`mwFetch()`：7486](/home/user/taiwan-signal/templates/dashboard.html:7486) 的 `view` 參數重抓一次，並丟棄舊樣式的遲到回應。訪客可先試看樣式，實際自選清單目前需要登入。 |
| **5. 自選股排序** | **代碼升冪** `{k:'code',d:1}`。本機 `mwPref.sort`，登入同步 `prefs.sort`。 | 接 [`mwSort()`／`mwSortSel()`／`mwSortDir()`：7616](/home/user/taiwan-signal/templates/dashboard.html:7616)，欄位依目前樣式的可排序欄位驗證，失效時回到代碼升冪。帳號排序套用後，已載入清單只需 `mwDraw(true)`，可保留位置且省一次請求。首次排序沿用第 4 項的清單載入流程。 |
| **6. 行情閃動** | **開啟**，作業系統要求減少動態時停用。首批用本機 `dashQuoteFlash`。 | 在 [head：12–15 附近](/home/user/taiwan-signal/templates/dashboard.html:12) 預先套用 `data-quote-flash`，由 [`.ts-flash-up/down`：2788](/home/user/taiwan-signal/templates/dashboard.html:2788) 決定動畫是否執行。保留 [`mwDraw()` 的 `pxFlash`：7565](/home/user/taiwan-signal/templates/dashboard.html:7565) 的價格比較。`--c-up-soft`、`--c-down-soft` 已映射到漲跌底色，可跟隨第 7、8 項。 |
| **7. 漲跌配色** | **紅漲綠跌 `tw`**，另有 **綠漲紅跌 `intl`**。訪客用 `dashMarketPalette`，登入建議同步 `prefs.marketPalette`。 | 在 head 驗證列舉值並先套 `data-market-palette`。以 [主題 token：1957 起](/home/user/taiwan-signal/templates/dashboard.html:1957) 為主，定義各主題的文字、底色、邊框、圖形與反相表面配色。同步處理 [`.ticker`：2047](/home/user/taiwan-signal/templates/dashboard.html:2047)、[`.v4-dark`：2256](/home/user/taiwan-signal/templates/dashboard.html:2256) 和 `--hero-up/down` 的局部覆寫。圖表覆蓋見下表。 |
| **8. 色弱友善配色** | 預設同第 7 項，另提供 **橘漲藍跌 `accessible`**。與第 7 項共用同一組單選及儲存欄位。 | 復用配色預載與重繪路徑。為淺底、深底及反相卡片各定義橘藍色階。報價保留 `+`／`−` 或「漲／跌」，熱力圖顯示有符號百分比，漲跌家數直接標數字。K 棒和方向性量柱可用空心／實心或描邊提供第二種辨識方式，圖例寫清楚陽線與陰線的判定基準。 |

### 帳號同步與避免閃爍

[`MyPrefs`：7398–7413](/home/user/taiwan-signal/templates/dashboard.html:7398) 目前以 GET 讀取、以 PUT 送出整份 `prefs`，防抖 600 ms。GET 回 401 時保留本機設定，但 `set()` 仍可排入 PUT。`apply()` 會更新主題與 `_mw`，未呼叫 `toggleTheme()` 的圖表更新邏輯，也未重繪已顯示的自選股。慢速 GET 還可能覆蓋使用者剛改的值。

- **先畫本機，登入後合併。** 同帳號的本機快取在 head 同步套用。帳號已有的欄位以帳號值為準，本次載入後使用者剛改的欄位優先。帳號缺少的欄位可用本機偏好或預設補齊。訪客模式停在本機，已確認登入後才送 PUT。
- **一次套用並重繪。** 將「套用」與「儲存」拆開，讓 GET 回填、手動選擇與重設走同一套畫面更新。PUT 依序送出，只在成功時顯示已同步。登出或切換帳號時應隔離帳號快取。若後端實際採整包取代，多分頁或多裝置同時編輯要靠欄位合併或版本檢查。
- **首訪跨裝置有可見限制。** [`app.py`：1374](/home/user/taiwan-signal/app.py:1374) 可見首頁在 fallback 路徑直接送靜態 HTML，[`app.py`：1768–1769](/home/user/taiwan-signal/app.py:1768) 則掛載會員 blueprint。這兩個檔案能確認前端契約，後端是否接受 `marketPalette`、如何驗證及合併仍待核對。已有本機快取時可避免畫出預設色再切換。新裝置只有非同步 GET 時，可能看到一次切色。若產品要求新裝置也零閃爍，需將已驗證的帳號偏好放進首屏 HTML，並處理個人化回應的快取隔離。

### 五類圖表的配色驗收

下表的「跟隨」適用於第 7、8 項。主題切換則同時更新圖表背景、文字、格線，以及對應主題的漲跌色。

| 元件 | 首批行為與程式落點 |
|---|---|
| **K 線** | **跟隨**。個股原生 Canvas 的 [`klDraw()`：4371](/home/user/taiwan-signal/templates/dashboard.html:4371) 讀取 CSS 色值，換色後需主動重畫並保留週期、區間與游標。個股 SVG [`v5Chart()`：6161](/home/user/taiwan-signal/templates/dashboard.html:6161) 和首頁 [`v4Candles()`：9111](/home/user/taiwan-signal/templates/dashboard.html:9111) 的棒身與影線可走 `--chart-up/down`，首頁樣式見 [`.v4k`：2245](/home/user/taiwan-signal/templates/dashboard.html:2245)。`v5Chart()` 目前也把這對 token 用於訊號三角形、壓力與停損標籤，應先改接各自的語意 token，再開放行情反色。 |
| **迷你走勢** | **方向著色的走勢跟隨**。[`sparkSvg()`：6683](/home/user/taiwan-signal/templates/dashboard.html:6683) 與 [`wlxSpark()`：9368](/home/user/taiwan-signal/templates/dashboard.html:9368) 已用 `--up/down`，也要檢查市場卡片 [`x6Mini()`：5908](/home/user/taiwan-signal/templates/dashboard.html:5908) 的顏色映射。首頁備援 [`v3Spark()`：9105](/home/user/taiwan-signal/templates/dashboard.html:9105) 維持主題中性色，讓缺少 OHLC 的純走勢仍可讀。 |
| **熱力圖** | **跟隨**。將 [`.x6-t.u1–u3`／`.d1–d3`：2455](/home/user/taiwan-signal/templates/dashboard.html:2455) 的硬編碼色改成六級背景與對應文字 token。保留 [熱力圖：6048](/home/user/taiwan-signal/templates/dashboard.html:6048) 的漲跌分級、成交比重排序與百分比，平盤維持中性色。 |
| **漲跌家數** | **跟隨**。檢查 [`x6BarHtml()`：5905](/home/user/taiwan-signal/templates/dashboard.html:5905)、[`fetchMarketBreadth()`：6755](/home/user/taiwan-signal/templates/dashboard.html:6755) 與 [`v9Pulse()` 家數區：9453](/home/user/taiwan-signal/templates/dashboard.html:9453) 的色條、漲跌停文字和圖例。保留上市／上櫃日期、跨日期提醒、平盤段及原本各段寬度。 |
| **成交量柱** | **K 線下方依方向著色的量柱跟隨**。[`klDraw()`：4371](/home/user/taiwan-signal/templates/dashboard.html:4371) 與 [`v5Chart()`：6161](/home/user/taiwan-signal/templates/dashboard.html:6161) 目前沿用 K 棒方向色。可另設量柱 token 控制透明度，尤其要驗收 SVG 目前 `.28` 的柱色在深底是否清楚。[市場「資金與量能」：6045](/home/user/taiwan-signal/templates/dashboard.html:6045) 的成交金額柱表達量級及最新一日，維持主題中性色。 |

## 3. 風險與自動化驗收

- **鎖住資料與決策。** 首批 8 項都走顯示層。訊號方向、評分、進出場價、停損停利、結案、風控門檻、回測績效、掃描池與掃描結果完全依原資料。自選股排序只作用於自選清單。`MyNotif`、`mwAlertSave()` 與 [`app.py` 的管理員通知偏好：2400](/home/user/taiwan-signal/app.py:2400) 屬於通知流程，個人顯示設定不得寫入這些路徑。
- **固定同一份行情，比對換色前後。** 自動化測試應斷言 OHLC、成交量、標籤、數字正負、圖形位置、熱力級距、漲跌家數、訊號標記位置與風控價位相同。另用一筆「收盤高於開盤但低於昨收」的資料，確認陽線、報價漲跌、迷你走勢各自沿用原有比較基準。
- **覆蓋首屏與同步的失敗情境。** 用瀏覽器測試重載、慢速 GET、GET 401、PUT 失敗、GET 進行中修改、連續切換、登出換帳號、舊版 `mwPref`、非法值、localStorage 不可用。驗證可見畫面與控制項狀態一致，訪客沒有 PUT，帳號同步失敗仍可在本機使用。版型覆蓋手機直橫放、平板與恢復自動。
- **以實際疊色量對比。** 驗收淺色、深色與反相卡片上的三種配色。一般文字以 **4.5:1**、大文字及必要非文字圖形以 **3:1** 為目標，量測實際背景疊上透明度之後的顏色。測試熱力圖深淺六級、量柱、細影線和焦點框，並確認關閉動畫或模擬常見色覺差異後，仍可由符號、文字或形狀讀出方向。[WCAG 2.2](https://www.w3.org/TR/WCAG22/)

## 4. 設定頁介面

- **入口。** 在側欄「使用說明」附近加「個人設定」，訪客也可進入。登入後在帳號選單加捷徑。沿用 [`go()`：4090](/home/user/taiwan-signal/templates/dashboard.html:4090)、[側欄：2892](/home/user/taiwan-signal/templates/dashboard.html:2892) 與[帳號選單產生處：7739](/home/user/taiwan-signal/templates/dashboard.html:7739)。頂欄現有主題、密度與版型快捷鍵可共用同一份設定狀態。
- **分組。** 「外觀與版面」放主題、裝置版型、密度。「行情與圖表」放三種漲跌配色與行情閃動。「自選股」放樣式與排序。每項可標示「此裝置」或「登入後同步」，同步失敗時就地顯示狀態。
- **即時預覽。** 配色選項旁用固定範例顯示一漲、一跌、一平、兩根 K 棒、對應量柱與三段家數條。選擇時立即更新預覽與畫面。版型切換後保留設定頁焦點，讓手機使用者能立即切回自動。
- **恢復預設。** 提供各群組與整頁重設。明確寫回淺色、自動、舒適、紅漲綠跌、行情閃動開啟、報價樣式、代碼升冪。帳號同步欄位一併寫回預設值，避免下次 GET 又帶回舊設定。清單內容、分組、警示與其他會員資料維持原值。