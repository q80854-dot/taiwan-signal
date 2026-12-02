# Codex 實作規劃請求（2026-12-02）：裝置自適應＋符合人性的操作

你在 `taiwan-signal` 儲存庫根目錄（唯讀，不要修改檔案）。請用**繁體中文**回答。

## 站主的要求（原話）
1. 「手機的部分需要包含安卓跟 iPhone 的不同差異，還有電腦的部分可能會有 Apple 的跟 Windows 的，可能看起來也會不一樣，所以你必須做一個偵測，隨時調整。如果偵測到電腦的比例或手機的比例的螢幕不一樣，要去做一個適應調整。」
2. 「每一隻手機的大小、螢幕的 size，或者是有沒有浮動島（動態島／瀏海／挖孔）之類的，或者是是否為全螢幕，這都會影響到觀看的體驗。」
3. 「你必須去想一些比較符合人性的操作，因為有時候機器的操作跟人的操作是不太一樣，你必須去做比較符合人性的操作方式。」

## 現況（請讀程式碼確認）
- 前端：`templates/dashboard.html`（單頁，原生 JS）。啟動時 `assets.py` 把 head 的 CSS 與 body 主程式拆成雜湊檔（`/assets/dash.*.css|js`），head 前段的主題初始化腳本仍內嵌。
- `<meta name="viewport" content="width=device-width,initial-scale=1">`（**沒有** `viewport-fit=cover`，但 CSS 已多處使用 `env(safe-area-inset-*)`，見約 108、1000、1113、1363～1371 行）。
- 已有：`html.force-mobile／force-desktop` 手動切換、`@media(max-width:640px)` 手機樣式、`.shell{height:100dvh}`、手機底部分頁 `.tabbar`、側欄抽屜、`/manifest.webmanifest`（display: standalone）、字型堆疊（PingFang TC／Noto Sans TC／Microsoft JhengHei）、5px 細捲軸。
- 剛完成（PR #278）：`go()` 換頁寫入 `#頁面`、上一頁／下一頁、換頁焦點到標題、漢堡選單 `<button>` 與 Esc。
- 測試環境只有 Chromium（Playwright），**沒有 WebKit／Safari 實機**。

## 請給「可以直接照做」的計畫
### A. 裝置與螢幕偵測（隨時調整）
1. 要偵測哪些維度、用什麼 API（userAgentData／UA／maxTouchPoints、`matchMedia('(pointer:coarse)')`、`(hover:hover)`、`display-mode`（standalone／fullscreen／minimal-ui）、`navigator.standalone`、`visualViewport`、`devicePixelRatio`、`screen.orientation`、量測 `env(safe-area-inset-*)`）。iPadOS 偽裝成 Mac、Android 平板、折疊機、三星瀏覽器、Windows 125%／150% 縮放、Mac Retina 各怎麼判斷？哪些應該用 CSS 媒體查詢而**不要**用 UA 判斷？
2. 在哪裡執行（head 內嵌、要在第一次繪製前）、何時重算（resize、orientationchange、visualViewport resize、display-mode 變化、鍵盤開合），怎麼節流，避免版面跳動。
3. 加 `viewport-fit=cover` 的影響：哪些固定元素（頂欄、底部分頁、側欄、toast、彈窗、全螢幕搜尋）要補 `env(safe-area-inset-*)`，橫放時左右瀏海怎麼處理，動態島／瀏海／挖孔的高度差異。要不要加 `interactive-widget=resizes-content`（Android 鍵盤）？
4. 各平台差異的具體 CSS 調整：iOS Safari（輸入框 16px 防放大、100vh／工具列伸縮、橡皮筋捲動、點擊延遲、tap highlight）、Android Chrome／三星（強制深色、文字自動放大、鍵盤遮住輸入框）、Windows（佔寬度的捲軸、scrollbar-gutter、ClearType 與字重、縮放下 1px 線）、Mac（覆蓋式捲軸、觸控板）、小螢幕（<360px、iPhone SE）、長螢幕（20:9）、橫放手機（高度 <500）、平板、超寬螢幕（≥1600px）。
5. 偵測結果要不要讓站主看得到（例如設定頁顯示「目前偵測：iPhone／Safari／瀏海 47px／App 模式」），方便回報問題？

### B. 符合人性的操作
請列出這個網站最該做的 10～15 項（依使用者價值排序），例如：觸控目標大小與拇指可及區、防連點與重複送出、按下的即時回饋、慢網路時的狀態、自動刷新不打斷正在閱讀／輸入／捲動的人、保留捲動位置與選取、手勢（側欄滑動關閉、下拉重新整理？）、可撤銷取代確認、錯誤訊息的語氣與下一步、單手操作、閱讀節奏與資訊密度、減少動畫（prefers-reduced-motion）、鍵盤與觸控並存。每項請指出 `dashboard.html` 要改的函式或區塊。

### C. 「像真人一樣」的驗證方式
請設計 Playwright 測試：用真實點擊、觸控 tap、滑動、捲動、輸入、慢速網路、離線、裝置旋轉、不同裝置描述（iPhone SE／15／15 Pro Max、Pixel 7、Galaxy S 系列、iPad、Windows 1366×768 與 125%／150%、Mac 1440×900 Retina、1920／2560 寬）。在只有 Chromium 的限制下，哪些 Safari 特有問題無法模擬、要怎麼請站主用實機補驗（列出 5 分鐘檢查清單）？

## 回覆格式
依 A／B／C 分章：每項包含「現況（檔名:行號）／做法（給建議）／風險／驗證方式／工作量」。最後給：拆成哪幾個 PR 與順序、最擔心出錯的 3 件事。不確定的標「待驗證」。
