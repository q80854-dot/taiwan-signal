# 目前阻擋清單（BLOCKERS_CURRENT）

- 版本：v1.3（2026-12-05，W00 第一階段；經 Codex 三輪獨立審查修正）｜檢查 SHA：`a0bb1c6`
- 兩類：**(A) 已確認缺陷**（重現或靜態確認仍存在，修正前需核准）與 **(B) 取證阻擋**（缺資料、權限或環境，無法判定）。
- 嚴重度只依目前證據；「無跨帳戶洩漏實證」等限制照寫，不誇大也不淡化。
- 與 `docs/agents/AGENT_BLOCKERS.md` 的關係：該檔只管 Agent 平台（G0/G1）範圍；本檔是 V2 230 ID 的唯一阻擋清單。

## A. 已確認缺陷（尚未修正）

| 編號 | V2 ID | 工作包 | 現況 | 證據 | 實際影響（目前已知） | 暫時處置建議 | 修正權限 |
|---|---|---|---|---|---|---|---|
| A-01 | TS-001 | W04 | 內外兩層快取鍵可碰撞 | L2 重現 `docs/unified/repro/repro_w04_w10.py` | 不同查詢參數組合可能拿到另一組的快取回應。是否跨權限取決於路由；目前共用快取限市場公開資料 | 無需緊急停用；列 Wave 1 第一個 PR | SAFE（純快取鍵） |
| A-02 | TS-002 | W04 | 鎖表滿時整表清除，single-flight 可失效 | L2 重現（同腳本：同 key 執行 2 次） | 重運算端點可能被重複計算（負載），不洩漏資料 | 同 A-01 一起修 | SAFE |
| A-03 | TS-013 | W04 | 內層快取鍵不含角色／使用者 | L1 靜態（Codex＋Claude） | 目前無跨帳戶洩漏實證；風險在日後誤套 decorator | 先加負測試鎖住現有 allowlist | SAFE |
| A-04 | TS-003 | W10 | 報告推播失敗後 claim 不釋放 | L2 重現（第二次呼叫 0 則送出） | 站主可能漏收盤前／盤後報告且不會補發（只影響站主 Telegram 報告，不是正式訊號投遞） | 報告失敗已有 log；修正前站主可在「每日報告頁」查看 | **APPROVAL**：投遞語意先交設計（WAVE1 PoC-10b、OD-1205-02b）；正式訊號投遞政策不動 |
| A-05 | TS-004 | W10 | escape 後切割造成 entity 斷裂 | L2 重現（第 2 段結尾 `&a`、第 3 段開頭 `mp;`） | 單一段落 **escape 後**超過 3500 字才會觸發（含 `&`、`<` 的較短原文也可能超過）；Telegram 實際如何處理斷裂 entity 未測（不連正式 Telegram） | 同 A-04 一起修 | SAFE |
| A-06 | TS-009 | W10 | 待推播標記寫入失敗仍繼續保存訊號 | L1 靜態 | DB 寫入失敗時，中途中斷可能無法自動發現未推播訊號 | 不改正式投遞政策前提下補持久狀態 | **APPROVAL**（scanner.py 凍結＋正式投遞政策） |
| A-07 | TS-007 | W08 | 大盤／VIX 部分欄位缺失仍判「資料可用」並代入 0／20 | L2 重現 `repro_w08.py`（函式層級）；正式發訊 `signal_engine.py:572–614` 直接呼叫同一函式（L1 靜態） | 以重現輸入（物件存在、只有 source 且不是 error）而言，正式發訊的熔斷分支不扣分也不擋。相鄰既有閘門不涵蓋此情況：STRAT-1203-REGIMEGAP 以 `regime.available` 擋做多（`signal_engine.py:492–494,703–704`）；`can_trade`（`signal_engine.py:411–414`，正式值來自 `data_fetcher.py:2451`）只在 `twii.source=="error"` 或 VIX 取不到且設定擋單時關閉（`data_fetcher.py:1027–1045`），缺 chg 時以 0 計、判 normal | 先補負測試；改判定屬風控行為變更 | **APPROVAL**（風控決策） |
| A-08 | V17 | W08 | 缺 `risk_twd` 當 0：`check_margin_usage`（L2 重現）與正式 6% 閘門 `scanner.py:876–885`（L1 靜態）皆是；15% 組合檢查未接入發訊流程 | L2／L1 | 15% 目前是警示，不是硬閘（與文案需一致，見 D5） | 先統一文案與單一來源（不改參數） | **APPROVAL** |
| A-09 | V14（N01） | W09 | 舊訊號結算未檢查 K 棒是否定案；盤中手動掃描可觸發 | L1 靜態（Codex 指出，Claude 核對 `scanner.py:1707–1728`） | 盤中手動掃描時，若暫定日 K 觸及停損／停利，訊號可能被提前結案。排程掃描時段（06:00、08:20、16:30 後）多為已定案棒 | 修正前：盤中避免手動「立即掃描」（站主操作建議，非程式變更） | **APPROVAL**（scanner.py 凍結＋結算時點，對應 D2） |
| A-10 | TS-005 | W02 | 管理員 session 無個別撤銷 | L1 靜態 | 管理員 cookie 外洩時只能等到期或改密碼 | 列 W02 | **APPROVAL**（Session 遷移） |
| A-11 | TS-006 | W03 | 代理標頭信任未限制來源 | L1 靜態 | 取決於 Render／Cloudflare 是否覆寫標頭。DECISION_LOG SEC-1202-CODEX（12/02）已有一種 Cloudflare 標頭情境的實測，只涵蓋當時情境 | 先蒐證，不先改 | **APPROVAL**（拓撲） |
| A-12 | TS-008 | W11 | 影子研究 `_run` 為模組全域 | L1 靜態 | 已有 lease 降低機率；未見實際錯歸 | 列 W11 | SAFE（不改採樣母體） |
| A-13 | TS-012 | W20 | PIT 成分查詢失敗回退靜態清單 | L1 靜態 | 已標 `PIT_UNAVAILABLE`，屬揭露完整、方法受限 | 研究範圍，不在 Wave 1 | 研究治理 |
| A-14 | N08 | W01/W03 | Heartbeat token 走 URL query | L1 靜態（`app.py:1011–1026`） | token 可能出現在存取紀錄；正式監控是否使用 query token 未知 | 先確認站外監控設定 | **APPROVAL**（監控設定） |

## B. 取證阻擋（無法判定，不推測）

| 編號 | 阻擋 | 影響 ID | 解除條件 | 負責 |
|---|---|---|---|---|
| B-01 | TQ repo 不在本 session（含 v13、v61、甲／乙／甲＋、最新研究分支、試驗帳本） | W12 全部（G02、G03、D06、V02、V12）等標 TQ 的 ID，共 32 項（含 W12 這 5 項；矩陣 BLOCKED 34 項中另 2 項為 O03、TS-025） | 站主把 TQ repo 加入 session（唯讀即可） | 站主 |
| B-02 | B0 原件（BASELINE／BLOCKERS／B1_PROPOSAL／ACCEPTANCE_MATRIX）、95 Master Review、Value plan、雙視角原文、白皮書 v14 找不到 | G01、G02、G12、V01、W17 文件類 | 站主提供原件或位置 | 站主 |
| B-03 | 無 staging（V2 L3 證據前提） | W01／W02／W07 的 L3、O03／TS-025 restore drill | 站主核准 `docs/ops/STAGING_DESIGN.md` v0.2（含費用） | 站主 |
| B-04 | 備份／PITR 能力與方案未知 | O03、V23、TS-025 | 站主同意以 Render 主控台或 API 唯讀查詢備份設定（**不碰升級 clone DB**）：OD-1205-18 | 站主 |
| B-05 | 正式 DB schema 未取 | G01、TS-024、S12 | 站主同意唯讀查 `information_schema`（只輸出表名／欄位型別，不讀資料列） | 站主 |
| B-06 | `members.py`（OAuth、會員）內容依隱私規定本輪未讀；W04／W10 重現腳本（`repro_w04_w10.py`）與既有 pytest 會匯入（執行）該模組，但不讀出或輸出其內容；W08 腳本不匯入 | W01（S02、S07、TS-014、TS-015） | 依 WAVE1_POC_PLAN W01 的遮罩方法（以測試 fixture 驗證行為，不輸出擁有者識別資料）：OD-1205-15 | Claude（需站主同意方法） |
| B-07 | 代理拓撲證據：現行拓撲下 `X-Forwarded-*`、`CF-Connecting-IP` 是否由上游覆寫（12/02 SEC-1202-CODEX 已測過的情境不必重做） | TS-006、W03 | 站主提供網域與 Cloudflare 設定截圖，或同意以合成請求在 staging 測 | 站主 |
| B-08 | 正式 log 中 heartbeat 呼叫方式 | N08 | 站主確認站外監控（UptimeRobot 等）設定是否帶 `?key=` | 站主 |

## C. 不是阻擋，但需要記住的限制

- 本輪所有重現只用合成資料；腳本共用 `repro/_isolate.py`：以 -I 與環境白名單重新執行、dotenv 替身、socket 連線與 DNS 攔截、匯入後以明確條件檢查走暫存 SQLite（Codex 三輪審查逐輪收緊）。**未連正式站做攻擊性驗證，也沒有讀正式 DB 或會員資料**。執行紀錄：`repro/RUN_LOG_a0bb1c6.txt`（本機 Python 3.13.18；正式為 3.14.10）。
- scanner.py、signal_engine.py、risk_manager.py 為凍結 Champion 相關檔；A-06／A-07／A-08／A-09 的修正都要先經站主批准，並寫入 DECISION_LOG＋CHANGE_CONTROL。
- 12/07（週一）展示前不部署任何修正。
- **審查輪數已用完**：依 V2 §7.1，Codex 覆核最多 3 輪；v1.3 依第 3 輪所做的修正沒有再經獨立覆核。站主或另一位審查者可再看一次，或在 Wave 1 開工前由新一輪審查一併覆核。
- **GitHub repo 是公開的**：本資料夾含尚未修正的弱點位置與重現腳本。是否推到公開分支、或改放私有位置，由站主決定（OWNER_DECISIONS OD-1205-16）；決定前只做本機提交。
