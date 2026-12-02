建議先做三件事：**讓版面依可用空間即時調整、讓鍵盤與安全區內的操作始終可達、讓背景更新保留使用者正在看的位置。** 目前手機排版主要由 `640px` 決定，橫放手機可能因此進入桌面版。搜尋面板又固定在 `top:52px`，頂欄卻已經會加上頂部安全區。這兩處應和 `viewport-fit=cover` 一起處理。

本次只讀取程式碼與瀏覽器文件，未修改檔案、未執行瀏覽器測試。以下工作量以單人工作日估算，含該項回歸測試，跨項共用的工作不重複加總。

## A. 裝置與螢幕偵測

### A1. 用可用空間決定版面，用能力決定操作

**現況**　CSS 有 `640px` 斷點及手動覆寫，`effectiveViewMode()` 與 `sb9Mobile()` 各自判斷手機版。強制桌面版刻意保留 `1180px` 最小寬度。[dashboard.html:65](/home/user/taiwan-signal/templates/dashboard.html:65) · [dashboard.html:7623](/home/user/taiwan-signal/templates/dashboard.html:7623) · [dashboard.html:7685](/home/user/taiwan-signal/templates/dashboard.html:7685)

**做法**　版面優先順序採「手動指定 → 自動」。在自動模式先保留 `≤640px`，另加「橫向、佈局高度 `<500px`、有粗指標或主要指標無 hover」的短橫向分支。面板欄數依實際容器寬度排版。把兩個 JS 判斷收斂成一個，讓側欄、搜尋與按鈕文字讀取 CSS 實際生效的模式，例如讀取根節點的 `--layout-mode`。以下信號各有用途。[W3C Media Queries Level 5](https://www.w3.org/TR/mediaqueries-5/)

| 維度 | API 與採用方式 |
|---|---|
| 寬、高、比例、橫直向 | CSS `width`／`height`／`aspect-ratio`／`orientation` 和容器查詢。JS 有互動分支時讀同一份版面結果。`screen.orientation.type`、`angle` 可用時記入診斷，CSS 仍依視窗形狀排版。 |
| 觸控、滑鼠、混合輸入 | `(pointer:coarse)` 決定主要指標的目標尺寸，`(hover:hover)` 開啟額外 hover 效果，`any-pointer`／`any-hover` 補充混合裝置。`maxTouchPoints` 是觸控能力線索。鍵盤焦點樣式及基本操作在所有模式可用。 |
| 系統與瀏覽器 | 診斷先用 `userAgentData` 可取得的低熵欄位，再用 UA。Mac 類識別加 `maxTouchPoints > 1` 標「可能是 iPadOS」。Android 的 `mobile` 或 UA `Mobile` 只提供手機／平板線索。`SamsungBrowser` 標「可能是 Samsung Internet」。模糊時顯示「未確認」。 |
| 安裝與全螢幕 | 分別監聽 `display-mode: standalone`、`fullscreen`、`minimal-ui`，其餘顯示瀏覽器模式。`navigator.standalone === true` 作 iOS 補充，`document.fullscreenElement` 可另外區分網頁發起的全螢幕。manifest 已宣告 `standalone`。 [app.py:1930](/home/user/taiwan-signal/app.py:1930) |
| 可見區、安全區、密度 | `visualViewport` 提供寬高、位移與 `scale`。安全區診斷用隱藏探針，四邊 `padding` 套 `env()` 後讀 computed style。`devicePixelRatio` 用於畫布及診斷；Windows 125%／150%、瀏覽器縮放和 Mac Retina 都可能改變數值，單靠 DPR 無法拆解來源。 |
| 折疊與分割視窗 | 先按目前容器重排，涵蓋折疊後變窄與分割視窗。跨鉸鏈時再以瀏覽器有回報的 viewport segments 增強，讓控制項留在單一區段。支援與真機回報 **待驗證**。 |

**風險**　觸控 Windows 筆電、接滑鼠的 iPad、Android 桌面網站模式都可能提供混合信號。只讓能力線索控制對應的呈現，側欄與搜尋則跟著同一個版面結果。

**驗證**　同寬視窗換 UA，版面應相同。縮窄、橫放或改變輸入能力時，核對側欄、搜尋、底欄和切換按鈕。用觸控與鍵盤交替操作。**工作量**　1.5–2 日。

### A2. 首屏與後續重算

**現況**　第 12 行是內嵌主題初始化，`dashViewMode` 從主程式讀取。`assets.py` 保留第一段 `<style>`，合併後續 head 樣式，並抽出 body 最大的腳本。[dashboard.html:12](/home/user/taiwan-signal/templates/dashboard.html:12) · [dashboard.html:7766](/home/user/taiwan-signal/templates/dashboard.html:7766) · [assets.py:47](/home/user/taiwan-signal/assets.py:47)

**做法**　把已儲存的 `mobile`／`desktop` class 套用移進現有 head 初始化，在第一次繪製前完成。自動模式由 CSS 直接完成首屏。主程式統一監聽 `resize`、`screen.orientation.change`（舊環境用 `orientationchange`）、`visualViewport.resize/scroll`、各能力與 `display-mode` 的媒體查詢變化、`fullscreenchange` 及 `focusin/focusout`。DPR 需要追蹤時，以目前 `(resolution: …dppx)` 監聽一次變化後重新掛載。用一個待執行的 `requestAnimationFrame` 合併事件，同一幀先讀後寫，值有變才更新。重排期間保留查詢、焦點與捲動錨點，診斷讀值延後到下一個穩定幀。 [CSSOM View 規範](https://drafts.csswg.org/cssom-view/)

**風險**　用 `visualViewport.height` 決定手機／桌面模式，會讓鍵盤和捏合縮放觸發換版。將其影響限制在可見區內的覆層與編輯控制項。切換模式時，如果開啟中的側欄或搜尋觸發器消失，焦點移到仍可見的對應按鈕。

**驗證**　延遲雜湊 JS，確認首次載入就套用已儲存的版型。連續拖拉視窗、橫直轉換與開關鍵盤，檢查只出現預期的重排，並跑資產拆分回歸測試。[test_assets_split_1202.py:9](/home/user/taiwan-signal/tests/test_assets_split_1202.py:9) **工作量**　1 日。

### A3. 安全區、固定元素與鍵盤

**現況**　viewport 尚未設定 `cover`。部分手機規則已有上下安全區，搜尋與內容底部仍依賴固定偏移，側欄同時在容器及 footer 套用底部安全區。強制手機版與寬度斷點的規則也有落差。[dashboard.html:5](/home/user/taiwan-signal/templates/dashboard.html:5) · [dashboard.html:1113](/home/user/taiwan-signal/templates/dashboard.html:1113) · [dashboard.html:1121](/home/user/taiwan-signal/templates/dashboard.html:1121) · [dashboard.html:1362](/home/user/taiwan-signal/templates/dashboard.html:1362)

**做法**　先統一四邊 `--safe-*`，來源為 `env(safe-area-inset-*, 0px)`，再在同一個 PR 啟用 `viewport-fit=cover`。安全區屬於實體四邊，橫放時左右分別處理。背景可以延伸至外緣，按鈕與文字放在安全區內。以 CSS 變數或 `ResizeObserver` 提供實際頂欄／底欄高度，讓覆層共用同一份尺寸。動態島、瀏海、挖孔的可用空間依瀏覽器當下回報，含工具列、模式、方向與裝置差異。零 inset 也可能出現在有挖孔的裝置上。[WebKit 安全區指南](https://webkit.org/blog/7929/designing-websites-for-iphone-x/)

| 區塊 | 具體處理 |
|---|---|
| `.top`、主內容、`.statusbar` | 頂欄內側加上、左、右安全區。內容左右各保留安全區和必要間距；若外層已套用，內層沿用。桌面底部狀態列也要驗證短橫向和全螢幕。 |
| `.tabbar`、`.content` | 底欄內側避開左、右、下。內容及 `scroll-padding-bottom` 依底欄實高留空，安全區計入一次，確保末列及焦點可達。 |
| `.side`、`.sfoot` | 讓抽屜內部可捲，頂端、靠螢幕兩側及末端各有相應安全區。底部由一個容器負責，短橫向也要露出關閉與最後一項。 |
| `.toast`、`#view-auto-btn` | 使用實際底欄高度及右側安全區定位。檢查兩者同時出現、強制桌面版整頁橫捲，以及鍵盤開著時的遮擋。 |
| `.amodal`、`.qc-modal`、登入／管理覆層 | 遮罩可鋪滿，內框四邊留安全距離並限制可見高度。內容過長時框內可捲，關閉和提交操作須能到達。覆層位置見 [dashboard.html:428](/home/user/taiwan-signal/templates/dashboard.html:428) · [dashboard.html:1060](/home/user/taiwan-signal/templates/dashboard.html:1060) · [dashboard.html:6829](/home/user/taiwan-signal/templates/dashboard.html:6829) · [dashboard.html:9868](/home/user/taiwan-signal/templates/dashboard.html:9868)。 |
| `.gs.m-open`／未來的全螢幕搜尋 | 現況是頂欄下的固定搜尋面板。用實際頂欄底緣取代 `52px`，結果區以可見剩餘高度限高並內捲。若擴成全螢幕搜尋，同樣保留四邊與可見區，關閉控制置於可達位置。 |

**鍵盤決策**　第一版保留預設 viewport 策略。只有當編輯控制項聚焦、`visualViewport.scale` 接近 1，且可見區明顯縮小或位移時，才對目前的搜尋／彈窗／表單套用可見區限高，並在必要時讓聚焦欄位捲入；退焦或可見區恢復時解除。這是遮擋判斷，硬體鍵盤與工具列開合也要覆蓋。`interactive-widget=resizes-content` 會使支援它的 Chromium 隨鍵盤改變 layout viewport，會影響 shell、短高度斷點與固定底欄。等 Chrome／Samsung Internet 實機結果需要時，再以獨立變更驗證。Samsung Internet 與 Safari 的版本行為 **待驗證**。 [Chrome viewport 與鍵盤行為](https://developer.chrome.com/blog/viewport-resize-behavior)

**風險**　最容易出現雙重 padding、搜尋結果落在鍵盤下、固定底欄蓋住最後一列。**驗證**　Chromium 注入非對稱安全區做幾何斷言，再依 C 的實機清單驗證 OS 真實回報。**工作量**　2–3 日。

### A4. 平台及視窗尺寸的具體調整

**現況**　已用 `100vh`／`100dvh`、手機輸入 `16px`、針對 Safari 的固定 body 與 sticky 頂欄、中文字型堆疊及全站細捲軸。[dashboard.html:39](/home/user/taiwan-signal/templates/dashboard.html:39) · [dashboard.html:1120](/home/user/taiwan-signal/templates/dashboard.html:1120) · [dashboard.html:1189](/home/user/taiwan-signal/templates/dashboard.html:1189) · [dashboard.html:1356](/home/user/taiwan-signal/templates/dashboard.html:1356)

| 情境 | 做法 | 風險／驗證 | 工作量 |
|---|---|---|---|
| iOS Safari | 緊湊及短橫向版的表單維持計算後 `16px`，保留捏合縮放。shell 使用 `100vh` fallback 和 `100dvh`，需要穩定高度的覆層可用 `100svh` 搭配可見區。只在確實需要隔離的捲動容器用 `overscroll-behavior`。原生按鈕提供 `:active`／`:focus-visible`，需要的控制項才加 `touch-action: manipulation`，若收淡 tap highlight，要保留等效回饋。 | 工具列伸縮、焦點自動放大、橡皮筋回彈和手勢返回 **待實機驗證**。 | 1 日，部分與 A3 共用 |
| Android Chrome／三星 | 讓根節點 `color-scheme` 與 `data-theme` 一致，核對表單、系統控制項與圖表在淺深色的對比；系統／瀏覽器強制深色 **待驗證**。以可換行和可長高的容器容納文字放大，局部若明顯遭文字自動調整撐破才評估 `text-size-adjust:100%`。鍵盤用 A3 策略。 | Chrome 與 Samsung Internet 分別驗證大字、強制深色、鍵盤及 IME 候選列。 | 0.5–1 日 |
| Windows／Mac | 在主要縱向捲動容器用 `scrollbar-gutter:stable`，對局部寬表顯示可辨識的捲軸，將全域 5px 規則收窄到適合的區塊。保留閱讀區字重及行高，於 Windows 看實際中文字型回退與 ClearType，於 Mac 看覆蓋式捲軸和觸控板橫向捲動。用有足夠對比的 CSS `1px` 邊線，高密度 canvas 才按 DPR 調背板。 | Windows 125%／150%、Mac「永遠顯示捲軸」、外接螢幕轉移均 **待實機驗證**。覆蓋式捲軸下不會預留同樣的 gutter。 | 0.5–1 日 |
| `<360px`／iPhone SE、20:9、短橫向 | 測 320、359、360、375 CSS px。將低頻頂欄控制移入「更多」，關鍵標題可省略但可從頁首讀到全名，KPI 容器放不下時改單欄。長螢幕讓中段吸收新增高度，保持底欄可及。短橫向縮減裝飾及次要資訊，讓搜尋、抽屜和對話框可內捲。 | 測兩種主題、長台股名稱、末列可達及每個觸控目標。部分 SE 尺寸大於 360，需單獨測。 | 1–1.5 日 |
| 平板／`≥1600px` | 依容器寬度決定欄數，中寬時允許窄側欄或抽屜。超寬時限制敘述正文行長，將新增空間交給表格、圖表或並排面板。 | 測平板直橫向及分割視窗，桌面 1600／1920／2560 寬維持可讀行長與穩定欄寬。 | 1 日 |

### A5. 讓站主看得到當前狀態

**現況**　`fbSubmit()` 會附 UA、視窗尺寸、主題和部分手動模式資訊；強制桌面目前回報不到明確的 `desktop` 值。[dashboard.html:9807](/home/user/taiwan-signal/templates/dashboard.html:9807)

**做法**　在帳號選單放「顯示資訊」，登入與訪客都有可達入口。在面板顯示例如「可能是 iPhone／Safari · App 模式」「視窗 393×852 CSS px · DPR 3」「安全區 上 47／右 0／下 34／左 0 CSS px」「自動 · 緊湊版」，數值一律讀當下結果。提供「複製顯示資訊」，附加到回報前讓人預覽。避免把安全區上緣寫成「瀏海高度」。

**風險**　UA 分類可能誤判，診斷資訊維持粗粒度且可見。**驗證**　改變寬度、方向、手動版型和顯示模式後，複製內容和畫面一致。**工作量**　0.5–1 日。

## B. 符合人性的操作

下列 13 項按使用者價值排序。現況欄的行號均指向 `templates/dashboard.html`。

| 優先 | 項目與現況 | 做法 | 風險／驗證 | 工作量 |
|---|---|---|---|---|
| 1 | **刷新不中斷閱讀或輸入。** `fetchState()` 每 30 秒呼叫 `renderAll()`，另有行情、新訊與總覽刷新。[8496](/home/user/taiwan-signal/templates/dashboard.html:8496) · [8753](/home/user/taiwan-signal/templates/dashboard.html:8753) · [9842](/home/user/taiwan-signal/templates/dashboard.html:9842) | 分開抓取與套用。時間、連線及新鮮度可更新；排行重排和大區塊替換遇到選字、編輯、視窗覆層、圖表拖曳或捲動時延後。保留最新一批待套用資料，顯示「有更新」，可立即套用。停止快速操作後再套用，焦點、選字或未送出的表單仍在時繼續保留。 | 新鮮度要對應畫面可見資料。模擬兩輪更新、同時選字與輸入，核對 DOM 焦點及可見資料時間。 | 2–3 日 |
| 2 | **返回原本看到的位置。** `go()` 每次進頁先將捲動歸零，PR #278 已有 hash、歷史及選單換頁焦點。[3991](/home/user/taiwan-signal/templates/dashboard.html:3991) · [7657](/home/user/taiwan-signal/templates/dashboard.html:7657) | 用 `history.state` 記錄歷史項目的捲動與篩選，列表優先記首個可見項目 ID 加相對位移，內容渲染後還原。新目的頁從頂部開始，返回時找回原位置；安全時把焦點還給原連結。 | 避免與瀏覽器原生還原互相覆寫。測列表→個股→返回、再前進，以及延遲載入和列表已重排。 | 1.5–2 日 |
| 3 | **慢網路與離線有可理解狀態。** `fetchState()` 失敗以 toast 回報，已有 `dbWarn()` 橫幅。[8496](/home/user/taiwan-signal/templates/dashboard.html:8496) | 初次載入、正在更新、上次成功、載入失敗分開呈現。保留上次成功資料並標示時間，提供「重試」，GET 合併請求、退避及避免舊回應覆蓋。離線或請求失敗時保留草稿。 | 無快取時顯示載入失敗，避免呈現為空資料或 0。測慢回應、離線、5xx、恢復，以及持續故障時只出現一個狀態。 | 1.5–2 日 |
| 4 | **防連點和重複送出。** `fbSubmit()` 已停用按鈕，`forceScan()` 未判斷 HTTP 成功才安排刷新。提醒和自選也有寫入動作。[9807](/home/user/taiwan-signal/templates/dashboard.html:9807) · [8515](/home/user/taiwan-signal/templates/dashboard.html:8515) · [7329](/home/user/taiwan-signal/templates/dashboard.html:7329) · [7564](/home/user/taiwan-signal/templates/dashboard.html:7564) | 在 handler 入口按操作／標的鎖定請求，搭配可見忙碌狀態及 `finally` 解鎖。掃描需依 API 成功狀態呈現；若伺服器已接受但回應中斷，先查狀態再重試。後端是否已有冪等或併發保護 **待驗證**。 | 同時 tap、Enter、二次送出，攔截確認每個意圖只送一次；另測伺服器完成後斷線。 | 1–2 日，後端若需新增另估 |
| 5 | **觸控目標夠大，拇指能抵達。** 抽屜列已有 44px，頂欄部分按鈕為 34–36px，常用分頁已在底部。[1121](/home/user/taiwan-signal/templates/dashboard.html:1121) · [1368](/home/user/taiwan-signal/templates/dashboard.html:1368) · [2788](/home/user/taiwan-signal/templates/dashboard.html:2788) | 緊湊版核心控制以至少 `44×44` CSS px 為專案目標，先覆蓋搜尋、通知、漢堡、底欄、關閉、表單提交。圖示可維持原尺寸，320px 以「更多」收納次要控制。 | 擴大命中區時避免互相重疊。用中心與邊緣 tap、單手實機檢查。 | 1 日 |
| 6 | **搜尋適合中文、鍵盤與單手。** `mSearch()` 延遲 50ms 聚焦，`gsQuery()/gsKey()` 管理輸入與結果。[7604](/home/user/taiwan-signal/templates/dashboard.html:7604) · [3907](/home/user/taiwan-signal/templates/dashboard.html:3907) | 使用者 tap 開啟時，在同一次事件中顯示並聚焦。IME 組字期間避免 Enter 選取，組字結束再查詢；取消過時查詢，保留失敗時的文字。支援方向鍵、Enter、Esc、清除及觸控選取。 | Safari 軟鍵盤及中文候選列 **待實機驗證**。測快速打字、舊回應晚到、選取結果及關閉還焦。 | 1–1.5 日 |
| 7 | **按下立刻有回饋。** 已有按鈕樣式與暫態 toast。[dashboard.html:210](/home/user/taiwan-signal/templates/dashboard.html:210) · [9836](/home/user/taiwan-signal/templates/dashboard.html:9836) | 同步切換按下、忙碌、選中樣式，保留控制項寬度。操作中的文字留在按鈕或附近；完成後才顯示成功。`aria-pressed` 用於真正的切換按鈕。 | 失敗時要解除忙碌，避免按下效果被看成成功。延遲 API 並斷言回應前已有狀態。 | 0.5–1 日 |
| 8 | **錯誤說明下一步。** `fbSubmit()` 和 `fbSave()` 有 toast 及後端錯誤字串。[9807](/home/user/taiwan-signal/templates/dashboard.html:9807) · [9831](/home/user/taiwan-signal/templates/dashboard.html:9831) | 欄位錯誤放在欄位旁並連結 `aria-describedby`。例如「回報尚未送出，文字已保留。請確認連線後重試。」登入逾時附登入入口。背景刷新失敗使用可持續閱讀的狀態列。 | 有效空資料、離線、401、403、逾時需各有明確狀態。測重試及重複告警。 | 0.5–1 日 |
| 9 | **鍵盤與觸控可以交替使用。** 側欄已有 Esc，帳號選單外點關閉未同步 `aria-expanded`，提醒彈窗關閉主要靠 `hidden`。[7657](/home/user/taiwan-signal/templates/dashboard.html:7657) · [7593](/home/user/taiwan-signal/templates/dashboard.html:7593) · [7327](/home/user/taiwan-signal/templates/dashboard.html:7327) | 以共用關閉路徑同步狀態和焦點，Esc 先關最上層。真正的模態對話框需要背景不可操作、Tab 限制、明確初始焦點與還焦。使用原生按鈕，維持 PR #278 的頁首焦點行為。 | 旋轉後觸發器可能隱藏，要選可見替代。依序測滑鼠、鍵盤、tap 及多層覆蓋。 | 1–1.5 日 |
| 10 | **可逆的自選移除可以撤銷。** `mwRemove()`、`mwDelGroup()`、`mwAlertDelete()` 各有寫入流程。[7523](/home/user/taiwan-signal/templates/dashboard.html:7523) · [7515](/home/user/taiwan-signal/templates/dashboard.html:7515) · [7337](/home/user/taiwan-signal/templates/dashboard.html:7337) | 先在單筆自選移除提供「復原」。確認 API 能還原群組、排序和必要欄位後再上線。刪整組、會帶來通知副作用的操作沿用明確確認。 | 恢復能力 **待驗證**。測連續移除兩筆、跨頁、復原失敗及原群組消失。 | 1–1.5 日 |
| 11 | **調整閱讀密度。** `toggleDensity()` 已有切換入口，自選也有表格／卡片及排序偏好。[7717](/home/user/taiwan-signal/templates/dashboard.html:7717) · [7273](/home/user/taiwan-signal/templates/dashboard.html:7273) | 將密度入口放到版面偏好，舒適模式提高行高與區塊留白，緊湊模式減少資料列留白。兩者保留觸控命中區，窄表的橫捲留在表格容器。 | 檢查長名稱、負數、放大字體、排序及卡片／表格切換後的位置。 | 1 日 |
| 12 | **減少動態干擾。** 已有全域 `prefers-reduced-motion` CSS 與部分個別元件規則。[699](/home/user/taiwan-signal/templates/dashboard.html:699) · [2739](/home/user/taiwan-signal/templates/dashboard.html:2739) | 盤點 JS 平滑捲動、圖表動畫及行情閃動，偏好減少動畫時直接更新。以文字及可讀的靜態狀態呈現變動。 | JS 可能仍主動動起來。以 Playwright `reducedMotion:'reduce'` 測跳頁、抽屜及刷新。 | 0.5–1 日 |
| 13 | **手勢補充按鈕。** `toggleSide()/closeSide()` 已有開關，ticker 與圖表已有橫向互動。[7646](/home/user/taiwan-signal/templates/dashboard.html:7646) · [869](/home/user/taiwan-signal/templates/dashboard.html:869) · [4232](/home/user/taiwan-signal/templates/dashboard.html:4232) | 最後才加抽屜內向左滑關閉。手勢從已開啟的抽屜內起始，判斷橫向意圖、設距離門檻、處理 `pointercancel`，保留關閉按鈕與 Esc。第一版用「更新」按鈕處理手動刷新，下拉手勢待實機確認內部捲動與系統手勢後再決定。 | 測抽屜縱捲、斜滑、外緣返回、圖表橫滑和多指取消。系統手勢衝突 **待實機驗證**。 | 0.5–1 日 |

## C. 「像真人一樣」的驗證

### C1. 裝置矩陣與啟動方式

**現況**　現有 `test_mobile_touch.py` 和 `test_nav_u1_1202.py` 以模板斷言為主，另有雜湊資產路徑測試。本次依題示使用 Chromium 作為自動化執行環境。[test_mobile_touch.py:17](/home/user/taiwan-signal/tests/test_mobile_touch.py:17) · [test_nav_u1_1202.py:8](/home/user/taiwan-signal/tests/test_nav_u1_1202.py:8) · [test_assets_split_1202.py:73](/home/user/taiwan-signal/tests/test_assets_split_1202.py:73)

**做法**　Playwright 對本機測試站的正式 `/` 入口開頁，至少一組確認實際載入 `/assets/dash.*.css` 與 `.js`。固定市場資料與登入狀態，攔截會寫入的 API，讓測試可重跑。所有專案明確指定 Chromium，保留裝置描述的 viewport、觸控、DPR 和 UA。缺少命名預設時，用明確記錄的自訂 CSS viewport 和 DPR。下表數字是測試夾具，型號對應的實際瀏覽器可用區 **待驗證**。[Playwright 裝置模擬](https://playwright.dev/docs/emulation)

| 組別 | 測試描述 |
|---|---|
| iPhone | SE 375×667、15 393×852、15 Pro Max 430×932；每組測直向與橫向，另加 320px 極窄案例。 |
| Android | Pixel 7 約 412×915；Galaxy S 自訂 360×800 加 Samsung Internet 診斷 UA 案例。加一組同尺寸不同 UA，及一組狹窄／展開切換模擬折疊。 |
| 平板 | iPad 810×1080 直向、橫向及窄分割視窗；另跑 Mac 類 UA、有觸控的案例，確認只影響診斷文字。 |
| Windows | 1366×768、DPR 1；另用約 1093×614／DPR 1.25 和 911×512／DPR 1.5 近似同一實體螢幕縮放前後的可用 CSS 空間。桌面瀏覽器工具列和系統縮放在實機確認。 |
| Mac 與大螢幕 | Retina 類 viewport 1440×900、DPR 2；另測 1600、1920、2560 寬。手動覆寫在極窄與超寬各跑一次。 |

**風險／驗證**　emulation 驗證版面和輸入能力；iPhone 描述仍由 Blink 渲染。每次 PR 先跑 SE、Pixel、短橫向和桌面縮放近似組；完整矩陣跑主要流程。失敗保留 trace、截圖與 CSS viewport／DPR。**工作量**　1–1.5 日。

### C2. 用瀏覽器輸入路徑測完整行為

**現況**　入口涵蓋 hash 換頁、側欄、搜尋及輪詢。使用者的焦點、捲動位置和網路狀態需要在同一趟流程觀察。[dashboard.html:7657](/home/user/taiwan-signal/templates/dashboard.html:7657) · [dashboard.html:7604](/home/user/taiwan-signal/templates/dashboard.html:7604) · [dashboard.html:9842](/home/user/taiwan-signal/templates/dashboard.html:9842)

| 操作劇本 | Playwright 做法與通過條件 |
|---|---|
| 點擊、tap、鍵盤混用 | `locator.click()`、`locator.tap()`、`Tab`、`Enter`、`Escape`，用正常命中檢查。開抽屜→點分頁→核對 hash、標題焦點→返回／前進。觸控目標另用邊緣 tap 檢查旁邊按鈕未觸發。 |
| 滑動與捲動 | 桌面 `mouse.wheel()`；Chromium CDP `Input.dispatchTouchEvent` 傳連續觸點做直滑、橫滑與斜滑。核對主內容 `scrollTop`、ticker／表格 `scrollLeft`、最後一列可達；抽屜直滑維持開啟，實作關閉手勢後才測有效橫滑。 |
| 閱讀、選取與輸入中刷新 | 捲到訊號中段，拖曳選取文字，或點搜尋逐字輸入、在回報框留草稿。釋放攔截的更新回應。檢查可見首列相對位置、焦點、選取範圍、查詢和草稿；套用更新後用新資料時間驗證。 |
| 慢速、離線、重複送出 | 用 `route` 延遲指定 API，或用 Chromium CDP 模擬高延遲及低頻寬；用 `context.setOffline(true)` 測已載入後斷線及無資料冷啟動。連點提交／快速按 Enter，計數寫入請求；恢復連線後檢查重試及草稿。 |
| 旋轉與縮放代理 | 在同一頁用 `setViewportSize()` 改直橫尺寸；需要驗證 orientation 值時用 CDP 明確覆寫。旋轉前先開搜尋／側欄或捲到末列，核對旋轉後重排、焦點及內容可達。另測 639／640／641 和短高度臨界值。 |
| 安全區及鍵盤代理 | 在測試覆寫 CSS 安全區變數，包含零 inset、頂部 inset、左右不對稱。用幾何及實際點擊確認頂欄、底欄、搜尋、彈窗、toast 和返回自動版都可達。對鍵盤分支用受控可見區數值測試遮擋判斷，真實軟鍵盤留給 C3。 |

**風險**　尺寸代理、合成方向資訊與觸點序列各自只覆蓋相應的瀏覽器輸入和應用邏輯；OS 工具列、原生鍵盤及手勢留給實機。Playwright 的 `Touchscreen` API 本身提供 tap，滑動走 Chromium CDP。**驗證**　以可見狀態和請求計數斷言，測試用受控網路回應觸發時序，避免靠固定等待猜測完成。**工作量**　2–3 日，隨各 PR 增量完成。[Playwright Touchscreen](https://playwright.dev/docs/api/class-touchscreen) · [Chromium CDP Input](https://chromedevtools.github.io/devtools-protocol/tot/Input/)

### C3. 站主五分鐘實機補驗

**現況**　目前 `skin-ios` 已記載先前實機遇到的頂欄、側欄、溢出與點擊高亮問題。Chromium 無法驗證 Safari／WebKit 的真實工具列、16px 焦點放大行為、鍵盤與 IME、standalone 安全區、橡皮筋或系統返回手勢。[dashboard.html:1356](/home/user/taiwan-signal/templates/dashboard.html:1356)

**做法與驗證**　先用一台有動態島或瀏海的 iPhone Safari。測試站預先提供登入狀態，並將站點加到主畫面，五分鐘從開頁起算。

| 時間 | 實際操作與通過條件 |
|---|---|
| 0:00–1:00 | 直向開站，往下捲再往上，讓 Safari 工具列展開／收合。點底欄，確認頂欄、底欄、最後一筆和 Home 指示條附近的控制可達。 |
| 1:00–2:00 | 橫放，開抽屜、行情詳情或提醒彈窗，再轉回直向。左右邊緣沒有被裁切，關閉與最後一項都按得到。 |
| 2:00–3:00 | 點搜尋、用中文鍵盤組字、選結果，再到回報欄輸入並收起鍵盤。確認焦點可見、頁面沒有突兀放大、鍵盤收起後版面回復，草稿仍在。 |
| 3:00–4:00 | 以前後頁返回訊號清單，確認位置還原。做一次短暫斷線，確認舊資料附時間、輸入仍在，復線可重試。同時試側邊返回手勢與內容回彈。 |
| 4:00–5:00 | 從主畫面開啟 App，確認診斷顯示 App 模式；直橫各點一次頂、底欄。複製診斷，若有異常附截圖、系統／瀏覽器版本與重現步驟。 |

**風險**　一台 iPhone 只證明該機型、系統版本和測過的顯示模式。Android Chrome／Samsung Internet 可各重跑第 2、3、5 分鐘；Windows 另看 125%／150% 與捲軸；Mac 另看 Retina、觸控板和「永遠顯示捲軸」。未覆蓋的裝置與行為標 **待驗證**。**工作量**　站主 5 分鐘／主要 iPhone，整理結果與修正另估。

## PR 拆分與順序

| 順序 | PR 內容 | 合併條件 |
|---|---|---|
| 1 | **首屏及自適應版型。** 移動手動模式初始化、統一 CSS 與 JS 模式、加短橫向及窄視窗規則，建立 Chromium 測試入口。 | 冷載入無可見換版，手動覆寫與返回自動可用，PR #278 路由及焦點回歸通過。 |
| 2 | **安全區、鍵盤及顯示資訊。** 同步調整固定元素後加入 `viewport-fit=cover`。 | 非對稱安全區幾何測試通過，iPhone Safari 與主畫面 App 完成五分鐘實機檢查。 |
| 3 | **刷新、歷史位置與連線狀態。** 完成 B1–B3。 | 輪詢期間焦點、選取、草稿與閱讀位置可保留；返回、離線及復線流程通過。 |
| 4 | **關鍵操作及鍵盤。** 完成 B4–B9，包含觸控目標、中文搜尋、送出回饋與覆層焦點。 | 真實 tap／click／鍵盤流程通過，延遲寫入請求時無重送，中文軟鍵盤完成實機複驗。 |
| 5 | **閱讀偏好、復原與輔助手勢。** 完成 B10–B13。可獨立合併密度與減少動畫；復原與手勢依各自驗證結果交付。 | 自選復原保留必要欄位，減少動畫覆蓋 JS，抽屜滑動通過實機手勢檢查。 |

**最擔心出錯的三件事**

1. **安全區加兩次，或鍵盤把搜尋與關閉按鈕遮住。** `1121`、`1122` 和 `1362` 有重疊規則，應先統一頂／底欄實高和各容器的安全區責任，再啟用 `cover`。
2. **輪詢替換 DOM，使用者回到錯誤的列，或畫面時間比資料更新。** 務必用慢回應與重排交錯測試，並以畫面目前顯示的資料決定更新時間。
3. **橫放、強制模式與返回鍵切換時，CSS 已變版但 JS 還在舊模式。** 側欄、搜尋、焦點與按鈕文字應共用實際版面結果，並在同一頁中測旋轉、手動切換與返回。