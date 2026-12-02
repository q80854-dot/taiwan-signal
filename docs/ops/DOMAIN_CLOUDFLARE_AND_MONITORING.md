# 網域＋Cloudflare 比較與外部健康監控設定（2026-11-29）

> 價格查證日期 2026-11-29，匯率約 1 USD ≈ 32.8 TWD。沒有購買或註冊任何東西。
> Cloudflare、Namecheap、GoDaddy 的官方價格頁擋自動讀取，這三家的價格來自第三方資料，**結帳前請以結帳頁為準**。

## 一、結論

| | 首選 | 備案 |
|---|---|---|
| 註冊商 | **Cloudflare Registrar** | **Porkbun** |
| 網域 | `.com` | `.com` |
| 每年 | 約 US$11.17（首年＝續約，成本價） | US$11.81（首年＝續約，官方價） |
| 5 年合計 | 約 US$56（約 NT$1,830） | 約 US$59（約 NT$1,940） |
| WHOIS 隱私 | 免費 | 免費 |
| 接 Cloudflare | 不用改 nameserver，最簡單 | 要到 Porkbun 把 nameserver 改成 Cloudflare |
| 缺點 | 綁定 Cloudflare DNS（本來就要用）；買錯不退款 | 多一個步驟 |

**不建議**：Gandi（.com 續約每年 NT$1,176）、GoDaddy（續約 US$22.99）、Namecheap（續約 US$19.98 起）——首年便宜、續約貴，5 年總成本高出 50%～170%。

**想要台灣網域**：HiNet `.tw` 每年 NT$400、個人可申請（`.com.tw` 限公司行號）。但 Cloudflare Registrar 不能註冊 `.tw`，只能在 HiNet 買、再把 DNS 交給 Cloudflare 代管（HiNet 能否改 nameserver 未查證）。

**注意**：`.com` 批發價 2026-11-01 已漲，Verisign 合約允許 2027～2029 每年 11 月再漲最多 7%，各家都會跟著漲；Cloudflare 是成本價、漲幅最小。

## 二、價格表（USD）

| 註冊商 | TLD | 首年 | 續約 | 5 年 |
|---|---|---|---|---|
| Cloudflare | .com | ~11.17 | ~11.17 | ~55.9 |
| Cloudflare | .net | 11.86 | 11.86 | 59.3 |
| Cloudflare | .app / .dev | 8.20 | 14.20 / 12.20 | 65.0 / 57.0 |
| Porkbun | .com | 11.81 | 11.81 | 59.1 |
| Porkbun | .xyz | 1.29（促銷） | 14.21 | 58.1 |
| Namecheap | .com | 6.48（新客碼） | 19.98＋0.20 | ~87 |
| GoDaddy | .com | 4.99（新客碼） | 22.99＋0.20 | ~98 |
| Gandi | .com | NT$404 | NT$1,176 | NT$5,108 |
| HiNet | .com / .tw | NT$880 / NT$400 | 同首年 | NT$4,400 / NT$2,000 |

`.app`、`.dev` 在瀏覽器 HSTS preload 清單上，只能用 HTTPS 開（Render 與 Cloudflare 都會提供憑證，不成問題）。

## 三、買完到接上 Render 的步驟（【你】＝你自己操作，【我】＝我來做）

1. 【你】在 Cloudflare 註冊帳號、用 Registrar 買網域（若用 Porkbun：先在 Porkbun 買，再到 Cloudflare「Add a site」選 Free 方案，到 Porkbun 把 nameserver 改成 Cloudflare 給的兩組、先關 DNSSEC，等 Cloudflare 顯示 Active）。
2. 【你】Render Dashboard → taiwan-signal → Settings → Custom Domains，新增 `你的網域` 與 `www.你的網域`。
3. 【你】Cloudflare → DNS → Records，新增兩筆 CNAME：`@` 與 `www`，目標都是 `taiwan-signal.onrender.com`，**先設灰雲（DNS only）**；刪掉所有 AAAA 紀錄（Render 不支援 IPv6）。
4. 【你】回 Render 按 Verify，等憑證簽好。
5. 【你】把兩筆 CNAME 改成**橘雲（Proxied）**。
6. 【你】Cloudflare → SSL/TLS → 模式設 **Full**（Render 文件寫法；之後可試 Full (strict)，若出現 526 錯誤就退回 Full）。開啟 Always Use HTTPS。
7. 【你＋我】**關閉 `taiwan-signal.onrender.com`**：Render 服務設定的「Render Subdomain」改為停用。**這步很重要**——不關的話，攻擊者直接打 onrender.com 就能繞過你在 Cloudflare 設的所有規則。關之前我會先確認站內沒有寫死 onrender.com 的地方（例如 Google 登入的回呼網址要同步改成新網域）。
8. 【我】更新程式：Google OAuth 回呼網址、Telegram webhook 網址、HSTS 等設定改用新網域；必要時在應用層拒絕非新網域的 Host。
9. 【你＋我】在 Cloudflare 設 Rate Limiting Rules（免費方案有 1 條）與 WAF 託管規則；被攻擊時可一鍵開「Under Attack Mode」。

## 四、外部健康監控（UptimeRobot 免費方案）

目的：本月曾發生「資料庫磁碟爆滿 → 啟動崩潰迴圈」，那種時候站內的健檢跟告警也跟著掛掉，發不出通知。外部監控是在「整台容器掛掉」時仍會響的唯一告警。

1. 【你】到 https://uptimerobot.com 註冊免費帳號（Email 即可）。
2. 【你】Add New Monitor：
   - Monitor Type：**HTTP(s)**（或 Keyword）
   - Friendly Name：`taiwan-signal healthz`
   - URL：`https://taiwan-signal.onrender.com/healthz`（換網域後改成新網域）
   - Monitoring Interval：**5 分鐘**（免費方案下限）
   - 建議改用 **Keyword** 類型、關鍵字填 `"ok":true`，這樣「回 200 但內容壞掉」也抓得到。
3. 【你】Alert Contacts：加你的 Email；手機裝 UptimeRobot App 可收推播。也可接 Telegram（Integrations → Telegram）。
4. 【你】儲存後，UptimeRobot 會每 5 分鐘從外部打一次；連續失敗就通知你。

> `/healthz` 刻意不查資料庫（避免 DB 一抖就被平台重啟成迴圈），所以它只能證明「程式活著」。資料庫磁碟用量仍由站內健檢在交易時段檢查；兩者搭配使用。

### 4-1 第二個監控：「今天該做的事有沒有做完」（2026-12-02 新增，Codex 審查 [05][06]）

`/healthz` 只能證明程式活著。程式活著但排程器停了、08:20 正式定案沒完成、或站內健檢異常但 Telegram 也送不出去時，`/healthz` 仍是 200。新增：

- 網址：`https://taiwan-signal.onrender.com/api/public/heartbeat`
- 回 **200**＝正常；回 **503**＝需要處理。內容只有狀態代碼，不含任何訊號、持倉或個資。
- `problems` 代碼：
  - `scheduler_stale`：每小時的健檢超過 2 小時 10 分沒跑（排程器停了）→ 到 Render 手動重新部署／重啟。
  - `finalize_missing`：交易日 09:00 後仍沒有今天的正式定案（08:20 與 08:55 備援都沒完成）→ 看 Telegram／網頁「系統健檢」；今天不會有正式訊號。
  - `health_fail`：站內健檢判定異常（Telegram 也失效時，這是第二條通知管道）→ 看網頁「系統健檢」。

【你】設定方式（約 2 分鐘）：UptimeRobot → New Monitor → 類型 HTTP(s) → 網址填上面那一個 → 間隔 5 分鐘 → 通知選 Email 與 Telegram（若已接）。
說明：週末與休市日不要求定案，只檢查排程器與健檢，所以不會誤報。
