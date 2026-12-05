# 統一驗收矩陣（UNIFIED_ACCEPTANCE_MATRIX）

- 版本：v1.3（2026-12-05，W00 第一階段；經 Codex 三輪獨立審查修正）｜檢查 SHA：`a0bb1c6`（main／正式站同版）
- 來源：V2.0 主規格附錄 A.2（118 控制）、A.3（50 價值票 V01–V50）、A.4（62 稽核 TS-001–062），逐字解析；規格檔 sha256 `04b56d446124cb17…`
- 產生方式：`python docs/unified/data/build_matrix.py`（資料 `docs/unified/data/ids.json`；狀態覆寫寫在腳本內 `OV`，每筆附證據）
- 狀態詞彙（V2 §2）：NOT_TESTED／REPRODUCED／ALREADY_FIXED_PENDING_REVIEW／BLOCKED／FAIL／PARTIAL／PASS／DEFERRED_WITH_APPROVAL。**本版沒有任何 PASS**：PASS 需獨立覆核＋驗收條件全數滿足。
- 證據等級（V2 §2.1）：L0 規格／文獻；L1 靜態核對或合成小實驗；L2 固定 SHA 隔離重現或測試；L3 staging；L4 正式觀測；L5 合法新資料統計。REPRODUCED 的 L2 指『缺陷在固定 SHA 隔離環境重現』，不是控制通過。
- 95+ 正式計分沿用十域 118 項嚴格二元 PASS（V2 §6.1）。**目前不提供分數**：0 項 PASS 不代表工程能力 0 分，只代表尚無獨立覆核的通過證據。

## 總覽

| 狀態 | 全部 230 | 其中 P0 |
|---|---:|---:|
| PASS | 0 | 0 |
| ALREADY_FIXED_PENDING_REVIEW | 0 | 0 |
| PARTIAL | 10 | 3 |
| REPRODUCED | 6 | 1 |
| FAIL | 0 | 0 |
| BLOCKED | 34 | 16 |
| NOT_TESTED | 180 | 30 |
| DEFERRED_WITH_APPROVAL | 0 | 0 |
| **合計** | **230** | **50** |

> TS-046～TS-062（TS-058 除外）的原始驗收欄為空：V2 附錄 A.4 這幾段是四欄表格（ID｜包｜位置｜要求），原文就沒有獨立驗收欄，不是解析遺漏。

> 計數由腳本產生；『其中 P0』以優先欄以 P0 開頭計（含 P0-V、P0（商用前））。工作包內排序：118 控制 → V 票 → TS 稽核。

## W00｜固定基準、差異與批准制度

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| G01 | 控制 | P0 | 固定兩 repo SHA、依賴 lock、部署版本、DB schema、文件 hash；取 v13、v61、審查原文與 ledger | baseline manifest 可重現，列存取失敗及缺件 | **PARTIAL** | L1 | 已固定：TS repo HEAD、正式站 /healthz commit、CI run、blob SHA、路由快照、排程 64 ID（靜態與 `tests/test_app_split_jobs_1205.py` 一致）、測試收集（見 BASELINE_DELTA）。缺：TQ repo、DB schema（遮罩）、v13/v61、B0 原件、ledger（B-01／B-02／B-05） |
| G10 | 控制 | P1 | owner 決策表：Q1、C3、解凍、擬合平衡、排程殘餘風險 | 每件列選項、影響、建議、核准簽章；不替 owner 選 | **PARTIAL** | L1 | OWNER_DECISIONS.md v1.3 列出 Wave 1 相關決策的選項、影響、建議，未替站主選擇。Q1、C3、解凍、擬合平衡、排程殘餘風險只列 V2 原提案，**缺決策材料**（屬 TQ，B-01）；簽章欄位待站主決定後回填 |
| G12 | 控制 | P2 | 對外白皮書、方法/限制、版本變更、研究失敗報告 | 引用數據可追回核准 manifest；無錯誤交叉引用 | **NOT_TESTED** | L0 |  |
| O06 | 控制 | P1 | CI fixed SHA、實際 test result、flake 管理、測試資料無秘密 | 最新核准 commit 綠燈；不得 skip 失敗測試換綠燈 | **PARTIAL** | L2 | CI a0bb1c6：pytest run 47530321023、pip-audit run 47530320993（皆 success）。flake 管理政策與『測試資料無秘密』掃描未做 |
| V25 | 價值票 | P1 | 建立 Linux＋Node 標準環境；逐項分類，不以 skip/刪斷言變綠；核心資料與風控 mutation/golden/contract test | 固定 SHA 上全部必要測試通過，略過有原因及範圍；同 SHA CI 產物、重現腳本、回歸反例 | **PARTIAL** | L2 | CI a0bb1c6：pytest run 47530321023、pip-audit run 47530320993（皆 success）；本機（Python 3.13.18；正式／CI 依 .python-version 為 3.14.10） 2179 passed／1 skipped／1 deselected（deselect 當時原因未記錄，待補）。已有部分契約／parity 測試（如 `tests/test_bar_schema_stage1.py`、`tests/test_backtester_parity.py`）；核心路徑完整 mutation／golden／contract 覆蓋未建立 |
| TS-010 | 稽核 | P2-C | 以實際呼叫鏈與環境配置重製 current baseline，歷史報告保留不可覆寫；釐清當前 provider order、dated/legacy 主次口徑、測試數與策略雜湊。 | 每張架構圖及決策路徑可對應實際函式、SHA、日期；文檔與測試一致。SAFE。 | **PARTIAL** | L1 | 新增 docs/unified/BASELINE_DELTA.md 為現行基準；11/08 SYSTEM_BASELINE.md 保留為歷史快照不覆寫。provider order、dated/legacy 口徑等逐函式核對尚未做 |
| TS-062 | 稽核 | P2-V | 一頁入口可查版本、核心功能、決策保護、SLO、測試、未關閉問題。SAFE |  | **NOT_TESTED** | L0 |  |

## W01｜全路由授權、OAuth 與秘密

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| S01 | 控制 | P0 | 威脅模型、資產清單/資料流、公開/會員/管理/研究/機密 trust boundary | STRIDE + abuse case；每資產責任及權限、P0 全阻擋 | **NOT_TESTED** | L0 |  |
| S02 | 控制 | P0 | 所有管理/會員 API server-side deny-by-default；查 REQUIRED/環境配置 | 未登入/普通會員/跨租戶/失效 token 均拒絕；部署若缺必要 secret 啟動失敗 | **NOT_TESTED** | L1 | 已有相鄰控制：特定配置下登入設定遺失時拒絕請求（DECISION_LOG SEC-1202-CODEX [27] `login_misconfigured_in_prod`）；『缺必要 secret 拒啟動』與全路由 deny-by-default 未驗；會員模組依隱私規定未讀（B-06） |
| S07 | 控制 | P1 | BOLA/BFLA/field-level auth；會員 watchlist、偏好、通知、報表、export、cache | 兩租戶負測試；不依前端隱藏；敏感回應 no-store | **NOT_TESTED** | L0 | 待 W01 A／B 跨帳戶負測試（B-06） |
| S11 | 控制 | P0 | secrets manager、repo/CI/log/前端掃描、分離環境金鑰與 DB role、最小權限 | 發現真 secret 立即依事件程序輪替（需批准）；秘密零出現在 public/log/artifact | **NOT_TESTED** | L0 |  |
| V18 | 價值票 | P0 | 全部路由依 method、角色、資源分類，正式配置缺失拒啟動；owner 路由局部與全域檢查；不輸出秘密 | 自動枚舉路由，100% 有政策；未登入、會員、跨租戶、服務身分、過期／撤銷的負測試；部署只查設定存在與安全狀態 | **NOT_TESTED** | L1 | 路由可自動枚舉（166 條快照 `tests/fixtures/route_table_pre_split3.json`）但無機器可讀政策表；登入設定遺失時拒絕請求見 S02（拒啟動未驗）。負測試待 W01（B-06、OD-1205-15） |
| TS-014 | 稽核 | P0-V | 產生全路由 × method × role 授權矩陣；所有自選股、通知、匯出、診斷、個股研究及後台逐一確認 ownership；站主也不可讀會員私有自選股 | 逐列 HTTP 測試、A/B fixture；未授權拒絕、無 side effect。SAFE | **NOT_TESTED** | L0 | 待 W01 A／B 跨帳戶負測試；既有 `tests/test_attack_sim.py` 涵蓋範圍有限（跳過非 API、動態路徑及部分例外）。B-06 |
| TS-015 | 稽核 | P0-V | 驗證 ID token 信任來源、issuer/audience/expiry/nonce/state/email_verified、redirect allowlist、固定 PUBLIC_BASE_URL、session key 必須高熵且正式環境缺失時 fail closed | callback replay、無效 state/nonce、錯 audience、session rotation；不能單靠註解認證。APPROVAL 若改登入契約 | **NOT_TESTED** | L0 | OAuth callback 檢查待 W01；會員模組依隱私規定未讀（B-06） |

## W02｜Session、CSRF 與安全遷移

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| S03 | 控制 | P1 | MFA/IdP 或強密碼 hash、管理員 session ID、獨立簽名 secret、rotation/revocation | 個別撤銷、session fixation/重放/超時/密碼輪替測試；不得留預設密碼 | **NOT_TESTED** | L0 |  |
| S04 | 控制 | P1 | Secure/HttpOnly/SameSite、CSRF token/Origin checks、POST logout、絕對 TTL、可信 proxy TLS | 真實 staging header/cookie、跨來源 state mutation 阻擋 | **NOT_TESTED** | L0 |  |
| V19 | 價值票 | P0 | 強管理員驗證、獨立密鑰、可撤銷 session、最小權限、CSRF、防敏感操作重放；制定密鑰輪替 | 登出、停權、密碼或金鑰輪替符合規格；敏感操作拒絕無效來源與權限；staging 測試 | **NOT_TESTED** | L0 |  |
| TS-005 | 稽核 | P1-C/R | 獨立高熵簽章金鑰，至少 128-bit 隨機 session ID、服務端撤銷/閒置與絕對期限、密碼更新撤銷所有 session；管理員高風險操作可要求重新驗證，建議 MFA。先提供相容遷移方案，禁止讀取或輸出現行金鑰。 | 登出前後舊 session、跨程序、重啟、金鑰輪替及過期邊界；失敗訊息固定且不泄露密碼。APPROVAL（登入遷移），測試先做。 | **NOT_TESTED** | L1 | 靜態確認仍存在（Codex＋Claude）：管理員 cookie 為到期＋密碼衍生 HMAC，登出只刪瀏覽器 cookie，無個別撤銷。`admin_auth.py:38–64,188–191` |
| TS-016 | 稽核 | P1-V | 清點所有變更類 API 與管理登入、登出、上傳、手動掃描，確認伺服端 CSRF/Origin 防護一致，CORS 無不必要寬鬆來源 | 跨站、無 header/錯 origin、不合法 method 測試。SAFE | **PARTIAL** | L2 | 已有子案例：跨站 Origin 與缺自訂標頭的寫入被擋（`tests/test_attack_sim.py:111–117`；執行紀錄 docs/unified/repro/TESTS_LOG_a0bb1c6.txt）。未做：全部變更類 API 清點、CORS 檢查 |

## W03｜代理邊界及容量限制

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| S06 | 控制 | P1 | 可信 proxy/CF header 與 origin 封鎖；跨 worker 原子限流、帳戶配額 | staging 多 worker/重啟/代理 header 測試；未知來源安全降級 | **NOT_TESTED** | L0 |  |
| S16 | 控制 | P1 | 分散式 DoS/LLM cost quota、重任務限制、超時與記憶體上限 | 壓測無 OOM、會員/公開 API 不被研究拖垮；429/503 可讀 | **NOT_TESTED** | L0 |  |
| V20 | 價值票 | P1 | 先核實 Cloudflare／Render 真實拓撲，限制 origin、可信代理；依使用者／服務／端點配額，必要時共享限流儲存 | 只在授權 staging 測偽標頭、併發與資源上限；合法代理能正常運作；不能將未知可利用性當已攻破 | **NOT_TESTED** | L0 |  |
| TS-006 | 稽核 | P1-C/R | 在受信任 proxy 入口覆寫/清理 header，限定可信跳數或使用已驗證的來源；直接 origin 與代理路徑分別驗收。限流應增加帳戶維度，管理端限流跨程序持久化。 | 以隔離代理測試不同來源與真實可信代理，偽造 header 不改來源身份/安全屬性；代理配置作為可重現證據。APPROVAL（網路配置）。 | **NOT_TESTED** | L1 | 靜態確認仍存在：IP 取 CF-Connecting-IP → XFF 最右段、`_secure()` 讀 X-Forwarded-Proto，未驗直接連線代理。`protect.py:59–65`、`app.py:896–901`、`admin_auth.py:67–74,151–152`。既有部署觀測：DECISION_LOG SEC-1202-CODEX（12/02）記錄一種 Cloudflare 標頭情境的實測，只涵蓋當時情境；現行拓撲與其他標頭路徑待確認（B-07） |
| TS-017 | 稽核 | P1-V | 在重啟、新舊實例、共享 IP、不同帳戶與高成本 API 交叉驗證限流；保留全站保護並避免誤傷正常會員 | 固定測試負載下 429、Retry-After、公平性、記憶體上限；不得對 production 暴力測試。APPROVAL 若改門檻 | **NOT_TESTED** | L0 |  |

## W04｜兩層快取鍵與 single-flight

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| TS-001 | 稽核 | P1-C | 使用 tuple 或 canonical JSON 的結構化 key，保留重複參數的語意；只允許已宣告參數，對頁碼/排序等正規化。授權範圍、資料版本、回應變體必須有明確契約。 | 多值、特殊字元、參數順序、不同角色、不同私有帳戶、未知參數皆有單元與 HTTP 整合測試；語意不同不共用；拒絕請求不寫入快取。不得以直接攻擊正式站驗證。SAFE。 | **REPRODUCED** | L2 | 內外兩層鍵皆碰撞：`?a=1&b=2` 與 `?a=1%26b%3D2`（單一參數 a='1&b=2'）序列化相同；內層 handler 只執行 1 次並回給第二個請求錯的內容。`app.py:81–82`、`protect.py:143–150`。重現：docs/unified/repro/repro_w04_w10.py；執行紀錄 docs/unified/repro/RUN_LOG_a0bb1c6.txt（本機（Python 3.13.18；正式／CI 依 .python-version 為 3.14.10）） |
| TS-002 | 稽核 | P1-C | 使用固定分片鎖或具引用計數的 bounded lock registry；統一兩層快取責任，限制新 key 及計算總量。 | 隔離環境併發建立多個 key，既有慢工作同一 key 的實際執行次數仍為 1；鎖/記憶體有上限，請求結束釋放資源。SAFE。 | **REPRODUCED** | L2 | 斷言兩次執行真的重疊：第一個慢請求仍持鎖時灌 520 個 key，原鎖被 `.clear()` 移出，同 key 第二個請求拿新鎖重疊執行，共 2 次（預期 1）。`app.py:86–89`。重現與紀錄同上 |
| TS-013 | 稽核 | P1-C/R | 市場公共快取以顯式註冊白名單及固定 response schema 為前提；會員資料和站主資料預設 no-store、禁止共用；需要私有快取時按 user_id/role 及資料版本隔離。檢查 after_request 順序、privacy scrub 與 headers。 | 匿名/A/B/站主四身分以不同順序請求所有私有 endpoint，response body、cache headers、ETag 皆無跨角色/跨帳戶污染。SAFE。 | **NOT_TESTED** | L1 | 靜態確認仍存在：外層鍵分站主／會員，內層 `_shared_cache` 鍵不含角色或使用者；`/api/material_news` 同時套兩層（decorator `app.py:1830–1832`、外層 TTL `protect.py:25–30`）。無跨帳戶洩漏實證 |

## W05｜輸入、匯出、外部請求與瀏覽器安全

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| S08 | 控制 | P1 | 嚴格輸入大小/深度/schema/finite/枚舉、SQL 參數化、XSS escaping、CSV 公式防護 | API fuzz、惡意文字回顯與匯出安全測試；錯誤不洩堆疊 | **NOT_TESTED** | L0 |  |
| S09 | 控制 | P1 | SSRF/外部下載 egress allowlist、DNS/redirect/private ranges、超時/解壓限制 | mock network 測試，無未授權內網存取；不繞來源限制 | **NOT_TESTED** | L0 |  |
| S10 | 控制 | P1 | CSP 漸進 report-only→enforce、frame-ancestors、HSTS、Referrer、MIME、CORS allowlist | 瀏覽器實測，無不必要 wildcard/unsafe-inline（必要例外記錄） | **NOT_TESTED** | L0 |  |
| S15 | 控制 | P1 | 審計事件（身份、時間、資源、變更前後 hash）、防竄改、log redaction | token/PII 不進 log；查詢完整、異常事件 alert、append-only | **NOT_TESTED** | L0 |  |
| V21 | 價值票 | P1 | 逐步減少 innerHTML、明確輸出編碼、CSV formula 防護；CSP report-only 再強制；SSRF 白名單；heartbeat token 改授權 header；遮蔽個資 | 惡意輸入在隔離環境不執行；秘密不進 URL/log；CSP 不破壞合法功能；按情況輪替可能曝露 token | **NOT_TESTED** | L0 |  |
| TS-019 | 稽核 | P1-V | 確認 CSP、HSTS、frame、Referrer/Permissions policy、no-store、SRI；不可信文字用安全 DOM API；CSV formula injection 全出口檢查 | CSP report-only → 可測 enforced；儲存/反射 XSS、安全 CSV 測試；不破壞原 UI。APPROVAL 若改 CSP 影響功能 | **NOT_TESTED** | L0 |  |
| TS-029 | 稽核 | P1-V | 逐項檢驗 schema/type/size、SQL parameterization、固定允許網域、請求 timeout、壓縮與輸出大小、SSR F/路徑限制 | 邊界值及 mock 外部源測試；固定網域、禁止任意 URL/檔案路徑；必要時縮小上傳契約。SAFE | **NOT_TESTED** | L0 |  |

## W06｜供應鏈與安全建置

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| S13 | 控制 | P1 | SAST/SCA/secret scan、SBOM、lock/hash、CI Action pin、branch protection/PR review | 關鍵/高風險未修不發布；例外有期限，不以掃描零警告當安全證明 | **NOT_TESTED** | L0 |  |
| S14 | 控制 | P1 | 不可任意載入模型 pickle、簽名模型與 schema、artifact allowlist、隔離 runner | 未簽/破壞 hash/未知版本拒載；研究 runner 無正式憑證 | **NOT_TESTED** | L0 |  |
| S19 | 控制 | P2 | 供應鏈 release provenance/SBOM 簽名、非 root/read-only runtime、網路分段 | 只有核准 artifact 可部署，未授權服務/權限受阻 | **NOT_TESTED** | L0 |  |
| V22 | 價值票 | P1 | 鎖定 runtime、Node、依賴 hash；SCA、SAST、secret scan、SBOM、CI 最小權限；branch protection 或可證明的等效人工控制 | 固定版本可重建；重大可利用漏洞清零或獨立核准限期處理（不得用忽略掩蓋）；產物與 SHA 綁定 | **NOT_TESTED** | L0 |  |
| TS-027 | 稽核 | P1-C/R | 已釘 Actions SHA 且 contents read，應保留；本 workflow 僅看到安裝與 pytest，另有無 SAST/SCA/secret、瀏覽器、Postgres、build-check workflow 未查明。整合必要 gate，而非宣稱全 repo 沒有 | CI artifact、掃描報告、build check、Playwright、必要失敗擋合併；確認 branch rule。SAFE | **NOT_TESTED** | L0 |  |
| TS-028 | 稽核 | P2-V | 既有版本固定應保留；確認可重現鎖定、hash、SBOM、套件授權及定期安全更新流程，不因更新而改決策輸出 | clean build、依賴差異與回歸，修高風險 CVE；不虛構任何目前 CVE。SAFE | **NOT_TESTED** | L0 |  |

## W07｜資料庫、隱私、備份及恢復

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| O03 | 控制 | P1 | 備份 PITR 或等價、restore、RPO/RTO（建議核心 RPO≤1h、RTO≤4h，按預算批准） | 隔離環境實際恢復、資料 hash 與帳本對帳、紀錄時間 | **BLOCKED** | — | 需 staging（B-03）與備份設定唯讀查詢（B-04）才能做 restore 實測 |
| S12 | 控制 | P1 | DB TLS/加密備份、研究與會員隔離、PII 最小化、刪除/保留政策 | 權限矩陣、備份恢復、資料匯出/刪除測試及法遵核對 | **NOT_TESTED** | L0 |  |
| V23 | 價值票 | P0（商用前） | 加密、資料庫角色、PII 最小化、留存與刪除、備份與還原；正式資料不拿去任意餵外部 AI | 隔離環境還原並核對筆數、帳本、權限；資料刪除和匯出流程；備份存取稽核 | **NOT_TESTED** | L0 | restore 部分受 B-03／B-04 阻擋；DB 角色／schema 受 B-05 阻擋；PII 與刪除流程未測 |
| TS-018 | 稽核 | P0-V | 最小 DB 角色權限、正式 DB 不可回退寫入本機、TLS/憑證驗證、備份權限；全歷史 secret scan（輸出遮罩）；檢查公開 repo 不含私有交易/個資 | secret 掃描報告與處理紀錄、DB 權限矩陣；絕不可讀取或改動 CLAUDE.md 禁止的升級 clone。APPROVAL 若調整 DB | **NOT_TESTED** | L0 |  |
| TS-024 | 稽核 | P1-V | 使用真實測試 Postgres 驗證 unique constraint、upsert、鎖、交易隔離、migration 可重跑與 SQL dialect 差異；本機 SQLite 不代表正式等價 | CI Postgres fixture、升/降版演練、schema version；不碰真實 DB。SAFE | **NOT_TESTED** | L0 |  |
| TS-025 | 稽核 | P0-V | 明定 RPO/RTO、執行隔離 restore drill、資料一致性校驗、記錄備份時間和恢復結果，應用/DB schema 前後相容 | 有 restore log、實測 RPO/RTO，失敗列 blockers；無備份或不可復原則阻止高風險部署。APPROVAL | **BLOCKED** | — | 同 O03（B-03、B-04） |

## W08｜風控契約及 fail-closed

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| G06 | 控制 | P1 | 白皮書、風控、API、測試 single source，區別 6/15% | 參數與有效時間跨頁一致，差異 CI 失敗 | **NOT_TESTED** | L1 | 既有權威來源 `risk_manager.risk_basis()`（`risk_manager.py:30–65`）供頁面引用；6%／15% 語意見 R01。跨頁一致與差異 CI 檢查未做 |
| R01 | 控制 | P0 | 6%/15% 語意一致，獨立單筆/單日新增/已實現/未平倉風險，15%不改強制性直到批准 | 同日及跨日邊界/並行預留；風控讀不到不發新訊號 | **PARTIAL** | L2 | 已有：6% 單一定義 `risk_manager.open_risk_cap()`（`risk_manager.py:22–27`）由正式資金閘門 `scanner.py:876–885` 與組合回測（`backtester.py:984–987`）共用（11/13 TS-AUDIT1113-BATCH1）；風控狀態讀不到時 `_risk_gate` 回 skip=True 擋新單（`tests/test_risk_gate_fail_closed.py:43–58`，固定 SHA 執行紀錄 docs/unified/repro/TESTS_LOG_a0bb1c6.txt）。未做：同日／跨日邊界、併發預留、缺 risk_twd（見 V17） |
| V17 | 價值票 | P0 | 風控權威來源；缺 risk_twd 不當零；非正值拒絕；DB 故障損益補帳；風控預算原子預留；不改 2/6/15 參數 | UI/API/回測一致；缺值、失效、併發超額、重啟補帳負測試；行為改變另 PR 並核准 | **REPRODUCED** | L2 | 僅子項『缺 risk_twd 當 0』：`check_margin_usage` 對缺 risk_twd 的部位回 total_risk_twd=0（docs/unified/repro/repro_w08.py）。正式 6% 閘門 `scanner.py:876–885` 也以 `float(p.get("risk_twd") or 0)` 計算（靜態，L1）。15% 組合檢查未接入發訊流程（原碼註解）。相鄰既有測試：缺停損揭露（`tests/test_audit_b1_risk_1205.py:13–31,124–135`）。其他子項（原子預留、DB 故障補帳）未測 |
| TS-007 | 稽核 | P1-C/R | 先測試欄位存在、型態、有限數、時間、來源與資料品質；對外回傳 raw null + 明確品質，不展示替代數值為真值。將資料品質與決策風控分開。若要將未知從警告改阻擋、改 score_adj 或熔斷，必須另立研究提案。 | 空 dict、部分欄位、None、NaN、錯日期、錯幣別、舊值、真實 0 值，端到端從 fetch 到 API/UI/正式決策；未核准前以 golden fixtures 證明正式策略不變。SAFE（資料展示與測試）/ APPROVAL（決策）。 | **REPRODUCED** | L2 | 輔助檢查函式層級：`check_market_circuit_breaker` 對只有 source 的 twii／vix 回 `data_available=True`、`level=normal`、chg=0、VIX=20（`risk_manager.py:88–107`；docs/unified/repro/repro_w08.py）。正式發訊路徑 `signal_engine.py:572–614` 直接呼叫此函式；以重現輸入（物件存在、只有 source 且不是 error）而言，熔斷分支不扣分也不擋（靜態，L1）。相鄰的既有閘門（都不涵蓋『有物件但缺數值』）：(1) STRAT-1203-REGIMEGAP（12/03 核准）以 `regime.available` 擋做多（`signal_engine.py:492–494,703–704`），處理的是大盤趨勢資料不全；(2) `market_overview.can_trade` 閘門（`signal_engine.py:411–414`）：正式值由 `data_fetcher.fetch_market_overview` 產生（`data_fetcher.py:2451`），只在 market_status 為 stop 或 data_error 時關閉；data_error 來自 `twii.source=='error'` 或 VIX 取不到且設定 `vix_missing_stop_new`（`data_fetcher.py:1027–1045`）。重現輸入的 twii.source 不是 error、缺 chg 時以 0 計，判為 normal。（`risk_manager.get_system_status` 的 can_trade 是儀表板顯示層。）REPRODUCED 只指函式層級子項 |
| TS-041 | 稽核 | P0-V | 檢查逐單與組合風險、同時部位、資金、產業集中、方向、當日風險、跳空與未知 stop/price；損失上限不是保證 | 併發新增、部分價格缺失、零股、放空、高相關情境；風控超限不得被新單默默越過。APPROVAL | **NOT_TESTED** | L0 |  |

## W09｜正式結算、三段出場與歷史稽核

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| E10 | 控制 | P1 | 三腿狀態機、空方語意、跳空、零股、舊版15/現版60日 | golden cases+property tests；修語意不改交易；強制平倉與暫估區分 | **NOT_TESTED** | L0 |  |
| E11 | 控制 | P1 | 檢查 backtester/scanner/shadow/execution/paper 同版本交易規格與路徑 | 逐事件 parity、gross/net R 及 equity reconciliation；含無成交/鎖價 | **NOT_TESTED** | L0 |  |
| V14 | 價值票 | P0 | 明確定案證據與同棒順序政策；未知 final 不只因日期早於今日放行；原子寫入；歷史誤結算只讀稽核，不直接覆寫 | 對未定案、延遲、資料修訂、重複與併發測試；展示、shadow、backtest、正式規則 parity；owner 核准時點變更 | **NOT_TESTED** | L1 | N01 靜態確認仍存在（Codex，Claude 核對）：`_resolve_pending_signals` 以抓到的日 K 直接組結算棒，未檢查 `is_final`；手動掃描（`app.py:3860–3862`→`scheduled_jobs.py:293–328`）可在盤中觸發。`scanner.py:1707–1728`。歷史上是否曾提前結案無資料。scanner.py 為凍結 Champion 檔，修正需核准 |
| TS-036 | 稽核 | P0-V | 用共用情境 fixture 對帳入場、跳空、停損停利同日觸發、分批、到期、漲跌停鎖住、費稅、股數、借券及 R 分母 | 同一資料/策略版本下輸出逐欄可對帳；若刻意不同需明示，而非硬追完全一致。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-047 | 稽核 | P1-V | 今日訊號、歷史、持倉資料對帳；同一 ID/方向/狀態；確認 pending/未成交/部分成交/缺價/缺停損/失敗/空清單各自可辨。真零不顯示成缺值。 |  | **NOT_TESTED** | L0 |  |

## W10｜通知與報告投遞對帳

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| G04 | 控制 | P0 | UI/API/通知研究用途與證據狀態；不宣稱 alpha 或交易建議 | 文案與 API snapshot 測試；停發/保留由 owner 核准 | **NOT_TESTED** | L0 |  |
| I05 | 控制 | P1 | immutable artifacts、DB FK/unique、交易事件/outbox、event version、追蹤 ID | 端對端 hash+稽核+跨系統對帳；重試不重複發送 | **NOT_TESTED** | L0 |  |
| V01 | 價值票 | P0 | 第一代定位未驗證研究；保留真實全樣本紀錄、成本與失敗結果；未驗證訊號與正式推播隔離，owner 決策；不以提高勝率為目標 | API、UI、通知及白皮書口徑一致；模型卡明示未證實；不存在未驗證績效宣傳 | **NOT_TESTED** | L0 |  |
| TS-003 | 稽核 | P1-C | 以報告版本/接收人/分段序號為業務鍵，重用現有投遞帳本或等效 durable state；明確區分 confirmed-not-sent、accepted、unknown、partial。不可直接對不確定的段落全部重送。 | 第一段失敗、中段失敗、429、請求送出但回應遺失、寫回前程序退出、重啟與兩實例同時發送；結果可對帳、unknown 不自動重送。通知重試政策如需調整為 APPROVAL，帳本及測試可 SAFE。 | **REPRODUCED** | L2 | 第一次送出 1 則失敗 → claim 仍佔用 → 通道恢復後同版本再呼叫送出 0 則；對照組新鍵可正常送出。`scheduled_jobs.py:86–107`。重現與紀錄同上。僅涵蓋站主報告推播，不涉及正式訊號投遞帳本 |
| TS-004 | 稽核 | P1-C | 先分割原始文字，以 Unicode 字元與 escape 後長度雙重檢查，避免切斷 entity、保留標頭；必要時使用純文字模式；每段檢查平台上限。 | 含 `&`、`<`、中文、emoji、長網址及多段文字的 mock 發送，逐段可解析且不缺字。SAFE。 | **REPRODUCED** | L2 | 3498 字＋`&` 的段落 escape 後切成 3 段，第 2 段結尾 `&a`、第 3 段開頭 `mp;`（entity 被切斷）。結論限於「分段破壞 entity」；Telegram 實際解析結果未測（不連正式 Telegram）。`scheduled_jobs.py:90–105`。重現與紀錄同上 |
| TS-009 | 稽核 | P1-C/R | 驗證正式訊號保存與 outbox/待投遞記錄是否在同一 DB transaction 或有可重建的獨立 reconciliation；如果不一致，在不改正式訊號選擇前提下補 durable 狀態；明確規範 DB 故障是否禁止發送。 | 訊號保存、待投遞保存、送出、寫回每一步 crash/DB failure 測試；已入帳未投遞可查、未入帳不誤報、未知不自動重發。APPROVAL（正式投遞政策），先做測試。 | **NOT_TESTED** | L1 | 靜態確認仍存在：待推播標記寫入失敗只記 log，主掃描／備援續存訊號（`scanner.py:165–187,1381–1387,1577–1594`）。已修的相鄰子項（勿重做）：整批入帳失敗時清除標記、對帳不誤報（`19a928d`，`tests/test_audit_b1_scan_1205.py:525` 起） |
| TS-054 | 稽核 | P1-V | 網路斷線、刷新、重登、請求 timeout、推播未確認時正確指引；避免把已入帳未送達描述為使用者已收到，或將資料未載入當成無訊號。 |  | **NOT_TESTED** | L0 |  |

## W11｜租約、排程狀態與事故對帳

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| O02 | 控制 | P1 | 結構化 log、trace_id、metrics：stale/coverage/job age/queue/DB/429/CPU/memory/LLM cost | 故障注入能報警；避免敏感資料；端到端追蹤 | **NOT_TESTED** | L0 |  |
| O07 | 控制 | P1 | 分階段 release、canary/feature flag、回滾、事故演練、資料與程式版本回滾相容 | 演練失敗後能停發、恢復、補帳、不重發 | **NOT_TESTED** | L0 |  |
| TS-008 | 稽核 | P1-C/R | 先用所有入口證明單活；將 run_id/slot/bar_date 明確傳入採樣與保存，過期 worker 不得寫入新 run；持久化完成標記和 fencing token。分批改動，不變更特徵、標籤或正式決策。 | A/B 掃描並行、A 逾時後 B 接管、A 晚回、程序重啟，樣本不混、重試不重複。SAFE，若改寫採樣母體為 APPROVAL。 | **NOT_TESTED** | L1 | 靜態確認仍存在：`shadow._run` 模組全域、無 run_id 隔離；掃描物件鎖＋跨實例 lease 降低重疊機率。`shadow.py:131–156`、`scanner.py:473–494` |
| TS-022 | 稽核 | P0-V | 跨實例租約、延遲的舊 worker、renew 失敗、交易 commit 與 fencing；檢查所有有副作用 job，不能只保護正式 scan | 新舊部署重疊/中途斷線下無重複寫入和通知；可審計 run_id。SAFE/APPROVAL 若改排程語意 | **PARTIAL** | L2 | 已有：正式掃描租約互斥、逾時接管（`tests/test_run_lease_1202.py:9,23`）；失租後 `_lease_fence()` 拒絕並告警（第 45–59 行，未端到端斷言『沒有寫入』）。執行紀錄 docs/unified/repro/TESTS_LOG_a0bb1c6.txt。未做：其他有副作用 job、renew 失敗、新舊部署重疊 |
| TS-023 | 稽核 | P1-R | 先按錯誤類型分類；不可一律刪除 catch，需具結構化 job/error code、可用性與狀態轉移；不漏私有資料 | source timeout/DB error/解析錯/程式錯，各有合適降級與告警；未完成不能顯示成功。SAFE | **NOT_TESTED** | L0 |  |
| TS-026 | 稽核 | P1-V | 分 readiness、liveness、業務健康；對 scheduler 未啟動與 DB 失聯顯示不同狀態；驗證新舊 HTML/asset/API 相容、部署時段 | 失敗部署不接流量，重啟 catch-up，舊分頁正常或可安全刷新。SAFE/APPROVAL | **NOT_TESTED** | L0 |  |
| TS-057 | 稽核 | P1-V | 站主可從單一 run_id 追到完整因果；未完成不算成功；遮罩私有資料。SAFE |  | **NOT_TESTED** | L0 |  |

## W12｜TQ 送出閘與凍結阻擋

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| D06 | 控制 | P0 | 預約後 gate 消失仍送出：execution-time recheck、lease fencing、atomic publish | 注入撤銷/斷線/競態/延遲，任何 stale permit 不寫入、不發出 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| G02 | 控制 | P0 | 完整找出六項首輪阻擋與 10 份重審，建立依賴圖（不可自行編造另外五項） | 每項對應原文、修復/拒絕證據、責任人、核准及 gate 狀態 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| G03 | 控制 | P0 | 依既有 P0a→安全缺口→甲＋→甲/乙/甲＋規格→首輪範圍順序；解凍先批准 | 未批准變更拒絕，freeze history append-only | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| V02 | 價值票 | P0 | 完成甲、甲＋、乙重審修復再處理首輪；母檔非空、清冊欄位、0050 初始化、M2／零股、停牌、公司行動逐一規格化 | 每項先重現失敗再修；逐份 owner 解凍與凍結；獨立審查、可重現稽核，沒有空集合假通過 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| V12 | 價值票 | P0 | 建議重新設計鎖與撤銷生效點；防重送、寫入原子性、崩潰恢復，所有參與者遵守同一機制；不繞過官方限額 | 移除閘、併發、鎖失敗、重啟與重放負測試；owner 核准設計前保持阻擋 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |

## W13｜歷史資料母檔、PIT 與不可竄改版本

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| D01 | 控制 | P0 | 身分母檔、永久 instrument_id、上市區段、上市/下市/更名/重新上市 | 已知歷史股票回放、衛星池非空檢查；合法空池另標，不硬塞候選 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| D02 | 控制 | P0 | 官方表查無列隔離、來源 provenance、76 檔下市還原缺口 | 每個缺口可解釋；不補值、不用未核准供應商；未齊即阻擋受影響樣本 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| D03 | 控制 | P0 | 市值溢位：int64/decimal、乘法與單位轉換檢查 | 極端值、邊界、負值、DB roundtrip 與 reconciliation 測試 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| D04 | 控制 | P0 | event/effective/publication/first_seen/ingested/revision/snapshot 分離；未知歷史發布保留 unknown | PIT join 不可選 cutoff 後 revision；未知僅 A1 情境，不可標 verified PIT | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| D05 | 控制 | P0 | 原始 bytes hash、append-only、schema parser 版本、可重跑 staging→approved；舊資料可查 | 同 input 同 normalized digest；來源更正不覆寫舊 snapshot | **NOT_TESTED** | L0 |  |
| D10 | 控制 | P1 | 法人與營收/財報單位、修訂時間、歷史下市覆蓋；C3 未批准不全量啟動 | 下市與正常公司比較、缺失報告、覆蓋率分母；來源授權證據 | **NOT_TESTED** | L0 |  |
| V10 | 價值票 | P0 | 歷史母檔、永久 instrument_id、上市區段、轉板、下市與權利事件；對 C3 月營收保留阻擋 | 各股票日可證明當時合格或明確拒絕；下市案例可追溯，不能拿現在名單回填歷史 | **NOT_TESTED** | L0 |  |
| V11 | 價值票 | P0 | raw/validated/curated 分層，四時間欄、版本與雜湊；int64/decimal 邊界、schema drift、空值 fail-closed | 金額邊界、修訂、亂序、缺值、未知狀態、空集合、數值非有限測試；A1 假設只供情境 | **NOT_TESTED** | L0 |  |
| V38 | 價值票 | P1 | 建立 append-only 研究觀測及決策時間快照；資料來源、版本、樣本選擇、真實／模擬分離 | 未來資料有可核查的接收時點、版本及完整性；按授權留存；缺漏和停止事件不可隱藏 | **NOT_TESTED** | L0 |  |
| TS-031 | 稽核 | P0-V | 定義 observed_at、published_at、available_at、bar_date、session、source、quality、adjustment、unit；區分同一天的盤中、收盤與事後修訂 | 全鏈路 contract tests；資訊時點不得晚於決策。APPROVAL 若改入場資料 | **NOT_TESTED** | L0 |  |
| TS-033 | 稽核 | P0-V | 驗證未完週 K、公告時間、除權息、財報修訂、ETF 成分與市場標的池不使用未來資訊；保存資料快照 | 任意決策日重放只見當時可用資料；全樣本資料血緣。APPROVAL | **NOT_TESTED** | L0 |  |

## W14｜即時資料品質、日曆與備援

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| D07 | 控制 | P1 | 允許清單品質狀態、必需欄位、NaN/inf、交易日/時效 | 來源故障測試；未知及關鍵 PARTIAL fail-closed；非必要欄位降級 | **NOT_TESTED** | L0 |  |
| D08 | 控制 | P1 | 版本化交易日曆、合法 tick、參考價、商品型別、休市/颱風/處置/停牌 | 對照官方樣本與特殊交易日；無法得知不假造漲跌停 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| D11 | 控制 | P1 | FinMind 退訂後備援/核對能力；供應商 registry、限流、ToS/授權及 retention | 官方主源有 SLA/缺失處置；FinMind 不得作真實研究補值；不繞防護 | **NOT_TESTED** | L0 |  |
| D12 | 控制 | P1 | 資料契約、schema drift、checksum、duplicate、跨來源 reconcile；日結可觀測 | 欄位消失/單位錯/延遲測試，隔離＋通知＋禁止發布；來源品質儀表板 | **NOT_TESTED** | L0 |  |
| I10 | 控制 | P1 | 資料同步與延遲 SLA，cache version、時區、事件遲到、資料撤回 | 資料更正後新版本可見，舊結果標 invalidated；權限與 cache key 測試 | **NOT_TESTED** | L0 |  |
| V16 | 價值票 | P1 | 建立來源清冊、授權及替代源；FinMind 只作核對，除非 owner 另批准；資料缺失顯示 degraded、不補造資料 | 模擬 24 小時來源失效及 schema 變動；缺資料停相關研究，其他功能安全可用 | **NOT_TESTED** | L0 |  |
| TS-032 | 稽核 | P1-V | 來源優先級、fallback 同一交易日/階段/市場、重複/修訂/假日/提前收盤、資料授權與 API 配額；禁止舊資料冒充今天 | 官方樣本對帳、缺值/來源衝突 fixture、單位標示。SAFE/APPROVAL | **NOT_TESTED** | L0 |  |

## W15｜獨立投資組合帳本與首輪規格

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| D09 | 控制 | P1 | corporate action：現金股利、股票股利、減資、分割、換股、下市結清；raw/adjusted 分離 | golden fixtures 對帳；0050 2025 分割作後續引擎測試，首輪範圍不變 | **NOT_TESTED** | L0 |  |
| E01 | 控制 | P0 | 首輪 R00/R01 原封規則 golden spec；只在資料 gate 與解凍修正版批准後跑 | 無歷史績效生成前通過 synthetic fixture；首輪結果只探索 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| E02 | 控制 | P0 | 分別建 trade ledger vs portfolio ledger；貨幣 decimal、股數 integer、事件時間 | 權益=現金+待交割/應收+部位淨值−負債；買賣、股利、費用逐筆對帳 | **NOT_TESTED** | L0 |  |
| E08 | 控制 | P1 | 現金與交割日曆：未交割不可用、假日、部分成交、取消、跨月 | 無負現金/超賣；最少費用預留、整張優先與零股餘額回放 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| E09 | 控制 | P1 | 真實股利入帳日、除息應收及稅情境；未知採已凍結 30/15日 | 不重複算還原價格與現金股利；R00/R01 同一口徑；分割前後總值一致 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| R02 | 控制 | P0 | TQ 300萬 vs TS 50萬預設，研究/正式帳戶分離；不互相覆蓋 | 每帳戶 namespace/版本/資本來源；跨帳戶負測試 | **NOT_TESTED** | L0 |  |
| V13 | 價值票 | P0 | TQ 獨立現金／部位／未交割款／權利事件帳本，decimal 及版本化規則；R00/R01 共用引擎但不同帳戶 | 黃金夾具：股息、分割、減資、T+2、部分成交、整零股、費稅、取消；現金和股數守恆、逐事件可對帳 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |

## W16｜成交、零股、成本及容量

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| E03 | 控制 | P0 | M1 不是中性估計：嚴格越過日高/低、限價成交；保留凍結並標 conservative scenario | 等於高低不成交、跳空、零量、5日取消、合法 tick 都有測試；不宣稱真實成交 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| E04 | 控制 | P1 | M2 開盤成交需前日已決策、開盤可成交及流動性；M3 50% 定義、M4 量上限 | 固定訂單與剩餘量分母，所有情境參數 manifest；符號翻轉揭露 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| E05 | 控制 | P1 | 整股/盤中/盤後零股/鉅額量分流，不能將總量當可成交量 | 對帳 distinct venue；無分流資料則敏感度+標假設，不能升級真實模型 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| E06 | 控制 | P1 | 費率/最低費、稅、借券成本、四捨五入規則、按訂單 vs 成交拆批 | 交易商品/時期費用表，驗證小額、部分成交及 ETF；修正「法定」文案 | **NOT_TESTED** | L0 |  |
| E07 | 控制 | P1 | spread、impact、slippage、機會成本；按成交量比例情境，不雙重計入 M1 已含偏價 | implementation shortfall 分解可對帳，未觀測參數標假設，另立試驗 | **NOT_TESTED** | L0 |  |
| E12 | 控制 | P2 | 容量、成交比、延遲、流動性壓力及模擬 replay reconcile | 多資金情境不混合研究規格；每筆偏差具原因及原始 artifact | **NOT_TESTED** | L0 |  |
| V15 | 價值票 | P1 | 凍結 M1–M4 不改；另立模型研究價差、衝擊、容量、合法價位及可成交量；小額賣出、分批費用、除權息；零股腿策略由 owner 決策 | 分解 gross/net、每種成本及敏感度；不將日 OHLC 模擬成確定成交；跨引擎相同情境可重播 | **NOT_TESTED** | L0 |  |
| TS-011 | 稽核 | P1-C/R | 獨立研究情境做零股/整張撮合時點、最低費、價差、滑價、成交量與延遲敏感度，明列原模型假設；正式交易規則不直接改。 | 同標的整張/零股邊界、極小部位、漲跌停、成本與成交時段；公布原假設與敏感度差異。APPROVAL（績效口徑）。 | **NOT_TESTED** | L1 | 靜態：部分改善（CHANGED_PARTIAL）。回測已逐股部位；成交仍用共用 OHLC、無零股撮合資料；影子分批用名目股數。`backtester.py:306–323,521–530`、`shadow.py:1202–1221` |

## W17｜研究治理、試驗帳本、檢定力及證據標記

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| G05 | 控制 | P0 | 污染資料及歷史績效標記 invalidated，隔離報表索引 | 未核准快取/API/CSV/LLM 不可引用數值；稽核附錄可追溯 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| G07 | 控制 | P1 | 文獻證據矩陣加 DOI/正式版/頁節/樣本與市場/限制/適用規則 | 137 條逐一有證據或自訂標記；抽查可重現，撤回錯引 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| G08 | 控制 | P1 | 全試驗登記（含人工/AI/失敗/調參/策略變體）；一個 immutable experiment ID | 任何影響選擇的試驗在執行前登記，紀錄不可刪改 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| G09 | 控制 | P1 | 凍結 artifact manifest、環境、資料、參數、策略、成本、種子；只改文案與經濟邏輯分類 | 改經濟行為必新版本/新試驗，純 UI 不偷重設資料；不自行修改既有規格 | **NOT_TESTED** | L0 |  |
| G11 | 控制 | P1 | 研究/營運/統計證據分層標記與發布清單 | 無統計確認的內容無法標「已證實」 | **NOT_TESTED** | L0 |  |
| Q01 | 控制 | P0 | R00/R01 與 1,000 隨機路徑為首輪流程驗證；無晉級權 | 種子/選樣/時點/合格股票池版本；已見歷史不可標 holdout | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| Q02 | 控制 | P0 | 禁止搜尋同一污染資料、改門檻找贏家、重試刪除失敗 | 所有研究執行需 ledger ID/gate；AI 不能自行解凍 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| Q04 | 控制 | P1 | 檢定主 estimand：日/月 active return vs CAGR 差；95% CI 和 Bonferroni 需明確聯合規則、單尾/雙尾與 N | 推導、依賴條件、HAC/block bootstrap 日期群集；獨立合成校驗 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| Q05 | 控制 | P1 | joint power/MDE、H0 false positive、injected signal、near-miss；接受既有三點限制後才 freeze | 先跑 synthetic，分別 4.5/11 年、自相關/重尾/共同因子/費用；不改門檻 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| Q06 | 控制 | P1 | PBO 需要可比較的候選×共同時間報酬矩陣、選擇規則與 CSCV；只有一個候選或不齊資料標 unavailable | 不輸出假 PBO=0；0.2 為專案門檻；DSR 僅對可比組合報酬、試驗與樣本分布 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| V03 | 價值票 | P0 | append-only 試驗 registry，涵蓋試探、參數、失敗、中止、AI 搜尋；完整歷史來源，無法重建者標未知 | 每筆有 trial ID、時間、family、資料/程式 hash、結果及失敗原因；N 可由 ledger 重算，不追補偽造 | **NOT_TESTED** | L0 |  |
| V04 | 價值票 | P0 | 歷史僅探索；鎖定候選、參數、資料、成本及模型；前向營運驗收與統計證據分開 | 變更觸發新版本與前向起點；E5 三個月演練＋至少六個月六次換股按既有規格；不宣稱短期證明 Alpha | **NOT_TESTED** | L0 |  |
| V05 | 價值票 | P1 | 在 owner 核准的合成驗證中量化單閘與聯合 power/MDE、假陽性、假陰性；報告依賴與厚尾；不得為使策略過關放寬門檻 | 可重現模擬含 seed、假設與不確定性；區分 IR 的算術近似及真實策略推論；PBO 適用性與無法估計狀態明示 | **NOT_TESTED** | L0 |  |
| TS-039 | 稽核 | P1-V | trial registry 登記所有實驗（含失敗）；nested walk-forward、凍結最終測試期；PBO/DSR 只在資料條件符合、同口徑組合報酬矩陣使用 | 保存試驗數、seed、版本、負結果；不把單筆勝率/重疊交易 R 直接當日組合 DSR。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-044 | 稽核 | P1-R | config_hash 凍結預設常數而非程式決策全體；正式 env 可覆寫且不全在 hash 範圍。增加 code provenance、data version、effective config fingerprint、golden decisions | 任一重大邏輯或有效環境變動可偵測；不把密鑰/本金入公開雜湊或 log。APPROVAL（治理） | **NOT_TESTED** | L0 |  |
| TS-045 | 稽核 | P2-V | 建立單一統計來源與引用清單；區分模擬、影子、正式訊號追蹤和真人實盤，不承諾高勝率；回測與 live 數字不得混合 | 任意公開圖表可對應 query/date/model/cost/universe；改方法需重算標版本。SAFE | **NOT_TESTED** | L0 |  |

## W18｜0050、基金、定存及公平對照

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| Q03 | 控制 | P1 | 隨機路徑匹配實際換手金額、風格、產業、beta、可交易條件；報不匹配差 | 另立新試驗經批准；共同時間區間、路徑分布、非因果措辭 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| R03 | 控制 | P1 | 0050 含息帳本與同日期、同起始現金、政策版本，區分基金淨值與可成交 ETF | 股利、費用、價格、未投資現金對帳；首輪不跨分割但後續可測 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| R04 | 控制 | P1 | 基金基準：台灣股票型、主動/被動、境內/級別、死亡基金、合併、時點入池、費後 NAV/配息、權重平均方式 | 明定等權 vs AUM/再平衡、稅前後一致、不得重複扣內含費用；資料不足標 unavailable | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| R05 | 控制 | P1 | 建議 T0+T1 壓力情境，但不替 owner 核准；逐期 ETF 分配組成、個人所得稅/補充保費門檻與年度規則 | 28%為情境非人人適用；核對歷史規定、無組成不得編造；報稅前/後 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| R06 | 控制 | P1 | 定存基準的利率來源、期限、續存與稅、時點；CAGR 同期間 | 歷史利率 snapshot；未觀測不以固定利率假裝真實 | **NOT_TESTED** | L0 |  |
| V07 | 價值票 | P1 | 同股票池、換手、成交規則的 1000 路徑按原規格；新試驗才考慮產業、市值、流動性配對；因子迴歸、績效歸因及追蹤誤差 | 配對平衡診斷、隨機路徑 seed 及分布、因子來源 PIT；不將相對隨機差額等同因果選股能力 | **NOT_TESTED** | L0 |  |
| V09 | 價值票 | P1 | 定義基金樣本、類別、費後 NAV、消失基金、合併與級別、時間範圍及比較方式；T0/T1 待 owner 核准，T1 標壓力情境 | 0050、隨機、基金、定存均有來源、快照、時間與成本；無數據時不做勝負宣稱 | **NOT_TESTED** | L0 |  |
| TS-035 | 稽核 | P1-V | 檢查入選/未入選、未成交、未結算、被拒理由、採樣機率、控制組同日同市場同方向/流動性；控制組不等於無偏因果 | 組別計數守恆、配對規則、缺樣報告；IPW 需 positivity、權重與敏感度，禁止宣稱因果。APPROVAL | **NOT_TESTED** | L0 |  |

## W19｜組合風險、績效及可交易性

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| Q07 | 控制 | P1 | 風險調整績效：IR、Sharpe、Sortino、回撤、turnover、tracking error、gross/net、成本及信賴區間 | 頻率/無風險率/年化方法/分母明確；undefined 不變 0；已作廢資料不出報表 | **NOT_TESTED** | L0 |  |
| R07 | 控制 | P1 | 組合風險：sector/issuer、ETF 穿透、beta/因子、相關性、流動性、集中度 HHI | 逐持倉貢獻和總和；ETF 重複曝險無雙重計算 | **NOT_TESTED** | L0 |  |
| R08 | 控制 | P1 | 壓力情境：跳空/漲跌停/匯率/利率/市場大跌，VaR/ES 作診斷 | 來源/窗口/假設與局限、無風險保證；資料不足不產值 | **NOT_TESTED** | L0 |  |
| R09 | 控制 | P1 | 空方借券可用/借券費/回補/軋空/股利補償/保證金；若不能驗證不標可成交 | 借券 unavailable、強制回補、缺資料、跳空案例 | **NOT_TESTED** | L0 |  |
| R10 | 控制 | P2 | 績效歸因：benchmark、sector allocation/selection/interaction、交易成本、因子暴露 | 歸因殘差揭露；多期 linking 與 ETF 穿透；非因果判斷 | **NOT_TESTED** | L0 |  |
| V39 | 價值票 | P1 | 選擇 Qlib/LEAN 或簡潔 baseline 按同一時間、成本、股票池、任務比較；競品 README 只當功能參考 | 可重現對照結果、失敗、硬體及成本；只在資料閘放行後跑真實績效，先做合成工程對照 | **NOT_TESTED** | L0 |  |
| TS-037 | 稽核 | P1-V | 計算 net PnL、CAGR、日組合 Sharpe、Sortino、最大回撤、turnover、曝險、Profit Factor、期望 R；明確分母與未完成單 | 小型手算 golden sample；有/無交易、全贏全輸、零波動、費用、資金流、回撤邊界。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-038 | 稽核 | P1-V | 同資訊時點、可成交宇宙、持有期、風險/資金預算、成本及共同日期；使用配對日/區塊 bootstrap，避免把同日數百筆當獨立樣本 | 報告 n trades/n days、差值與 CI、模型版本、coverage、基準；不可比則標不可比。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-042 | 稽核 | P1-V | 研究可做空不等於可借券；區分券源、借券費、回補風險、禁空與規則限制；不同市場狀態不混 | 歷史可借資料不足時標假設/不可確認；成本及極端情境敏感度。APPROVAL | **NOT_TESTED** | L0 |  |

## W20｜模型、因子、前向研究及晉級

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| Q08 | 控制 | P1 | purged expanding walk-forward、label maturity、embargo 視需要、date groups；CPCV 作研究診斷不冒充未見前推 | fold fit 僅訓練、無跨 label 結算重疊；洩漏 sentinel；預測日期可核查 | **NOT_TESTED** | L0 |  |
| Q09 | 控制 | P1 | 因子研究：時點資料、rank IC/ICIR、橫斷面中性化、分位數、換手、穩健性、經濟理據 | 先確認新資料與試驗批准；缺值拒用，分布/coverage/成本，不能因子挖掘冒充證據 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| Q10 | 控制 | P2 | 先 Logistic/rank baseline，再 LightGBM/CatBoost/RF；HMM/regime 或 LSTM/Transformer 僅當新假設與資料充分 | 同一合法資料、fold、交易約束、調參預算；改善 log loss/Brier/校準及成本後經濟指標；否則淘汰 | **NOT_TESTED** | L0 |  |
| Q11 | 控制 | P2 | 模型 registry：特徵 schema、訓練時間、資料權限、模型卡、漂移、失效規則 | drift alert 不是自動部署；遲延標籤、空方小樣本、不足狀態測試 | **NOT_TESTED** | L0 |  |
| Q12 | 控制 | P2 | 新候選僅在新資訊/新資料條件滿足：買持差帶、極端動能過濾、事件/PIT 法人營收、不同因子家族 | 逐一預註冊方向/成本/基準/樣本/拒絕標準；保留未通過結果，不以八套策略作硬 KPI | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| V06 | 價值票 | P1 | 首輪定位帳本驗證；只有資料閘通過且有新資訊或預登記經濟假設，才研究買持差帶、事件、法人、營收等候選；避免同資料換模型 | 每個新候選有機制、資料資格、成本、基準、終止條件、預登記；失敗仍保留 | **NOT_TESTED** | L0 |  |
| V08 | 價值票 | P1 | Logistic 先作基準；規則分數、簡單模型及 LightGBM 等候選公平比較；purge 標籤重疊、內層調參、按多空分開，模型僅 shadow | AUC、log loss、Brier、校準、淨效益與不確定性；低樣本返回 insufficient；不將高 AUC 當獲利，不強迫加入深度模型 | **NOT_TESTED** | L0 |  |
| TS-012 | 稽核 | P1-C/R | 研究探索可保留回退；對外績效/模型晉升的認證報告拒絕無 PIT 或標的池覆蓋不足，清楚標記非認證。保留歷史成分股來源快照及有效日期。 | PIT 缺失、早於資料起點、退市/剔除標的，認證流程 fail closed；舊探索回測仍能在適當標示下重現。APPROVAL（研究評估政策）。 | **NOT_TESTED** | L1 | 靜態確認仍存在：PIT 成分查詢失敗→目前成分→硬編碼清單，標 `PIT_UNAVAILABLE`。`backtester.py:351–386`、`stock_universe.py:1702–1725` |
| TS-034 | 稽核 | P1-V | 已有按決策日分組、標籤成熟前 purge/embargo、fold 內前處理；確認所有主要報表/競賽/校準/超參數使用同一口徑，隔離 legacy 報表 | 每 fold 訓練 label end < val start−embargo；不拆同日；最終 untouched holdout；查實際呼叫鏈。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-040 | 稽核 | P1-V | AUC 之外需 Brier、log loss、reliability bins、樣本數和信賴區間；未校準規則分數不叫勝率；校準只在 train/validation | 漂移、類別失衡、不同方向與 regime 分組，樣本不足不顯示精確概率；與 naive/base rate 比較。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-043 | 稽核 | P1-V | 已有 shadow-only、手動採用防護；驗證 promotion/candidate registry、原子切換、回滾、權限、推薦版本一致及回測污染隔離 | 無批准不能寫 Champion；模擬採用失敗仍保留有效舊模型；所有決策有簽核。APPROVAL | **NOT_TESTED** | L0 |  |

## W21｜雙系統契約與 Challenger

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| I01 | 控制 | P0 | 依第3章 ADR：系統邊界、策略家族、權限、資料契約、部署資源 | owner 核准，TQ 不可寫 TS 正式決策 | **NOT_TESTED** | L0 |  |
| I02 | 控制 | P0 | portfolio target v2 與 trade candidate v1 分離；schema version/strict validation | schema contract tests，R01 不走 StagedPosition | **NOT_TESTED** | L0 |  |
| I03 | 控制 | P0 | gate 版本、簽名產物、過期/revocation、publish transaction | TOCTOU、舊 worker、重放/部分失敗測試不污染 | **NOT_TESTED** | L0 |  |
| I04 | 控制 | P1 | challenger 日期、模型 ID/score/TP/參考價/feature size、idempotency | 400/422、409、duplicate、partial accept 舊 API 相容；不吞錯、不覆寫 | **NOT_TESTED** | L0 |  |
| S05 | 控制 | P0 | 服務身份、短效 scoped credential、簽名/nonce/timestamp、金鑰輪替；TQ 只能提交研究 | 過期/錯 scope/重放/撤銷拒絕；無權發正式訊號 | **NOT_TESTED** | L0 |  |
| V28 | 價值票 | P1 | 先 ADR：共享驗證資料與版本化規格；個股交易 vs 組合帳本隔離；讀取研究結果，不給 TQ 正式寫權 | schema 驗證、consumer contract、權限隔離；研究服務停機不影響 TS；初期不必建獨立網路服務 | **NOT_TESTED** | L0 |  |
| V29 | 價值票 | P1 | 有限數值、正確 tick/TP 順序、完整 JSON；明確資料版本、策略/model/run ID；相同請求冪等、不同內容衝突拒絕；截斷不默默吞錯 | 重複、併發、不同模型版本、錯序、截止、超長及缺值測試；舊契約相容遷移；不得修改 Champion | **NOT_TESTED** | L0 |  |

## W22｜工程收斂、測試、容量與 SLO

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| I06 | 控制 | P1 | 研究 worker 佇列與配額，CPU/RAM/timeout、cancel、retry/backoff、dead letter | TQ 負載不拖垮 TS；中斷可續且不發布半成品 | **NOT_TESTED** | L0 |  |
| I07 | 控制 | P1 | `app.py` 路由拆分、service/repository、template/static 模組化，優先高變更區 | characterization tests；每 PR 小改、API 與視覺回歸，避免整站重寫 | **PARTIAL** | L2 | 12/05 第 3 階段已拆出 57 條路由至 routes/（PR #331 合併 2e2d32a）；路由表逐筆對照快照 `tests/test_routes_split_1205.py`。service/repository、template/static 模組化未做 |
| I09 | 控制 | P1 | CI/CD、固定 Python/依賴、DB migration backward compatible、feature flag、staging | clean install、單元+整合+E2E、rollback 成功，部署 SHA 可見 | **NOT_TESTED** | L0 |  |
| O01 | 控制 | P1 | SLO：正式頁/API/資料更新/通知/研究任務；明確分母，按交易日及端點 | 先 baseline；建議正式公開 API 99.9% 月可用性、資料晚到另報，不將 upstream 錯誤藏起 | **NOT_TESTED** | L0 |  |
| O04 | 控制 | P1 | 負載測試用 1x/3x/5x 實測預期峰值、登入/搜尋/行情/報表/研究同時；不攻擊來源 | 建議一般 cached API P95≤500ms，重研究 async；無 OOM、錯誤率≤0.5%（429另計），成本報告 | **NOT_TESTED** | L0 |  |
| O05 | 控制 | P1 | 單元/整合/contract/golden/property/fault-injection/E2E；對 critical gate 做 mutation test | 所有 P0 負向案例通過；核心關鍵分支全有正反測試，覆蓋率不當唯一品質指標 | **NOT_TESTED** | L0 |  |
| V24 | 價值票 | P1 | 以實際基線定義低成本 SLO；監控資料時效、錯誤、延遲、佇列、DB、CPU、記憶體；獨立研究 worker 配額 | 建議先以核心讀取月可用性 99.5%、RPO≤24h/RTO≤4h 作內部候選目標，須實測及 owner 確認；不承諾 SLA；壓測不碰正式站 | **NOT_TESTED** | L0 |  |
| V27 | 價值票 | P1 | 先建立路由與前端依賴圖，逐步提取 blueprint、service、template/JS/CSS；保留外部 API 契約 | 模組級 PR、行為快照、測試、回滾；不設任意行數目標、不全站重寫 | **NOT_TESTED** | L0 |  |
| TS-021 | 稽核 | P1-R | 先做容量及故障隔離測量；盤點 64 個排程耗時與重疊關係，設定 bounded executors、超時、獨立工作類別、優先級；必要才拆背景 worker | web 請求與掃描同跑時 p95、RSS、DB pool 等數據；worker 分拆須另行核准。APPROVAL | **NOT_TESTED** | L0 |  |
| TS-055 | 稽核 | P1-R | 路由、schedule 參數、API schema、golden decisions、DB side effect 對比；不要一次全改。APPROVAL 若架構/部署變動 |  | **PARTIAL** | L2 | 已做：路由表（166 規則）拆分前後逐筆比對、re-export 與 monkeypatch 相容測試、排程 ID 對照（`tests/test_app_split_jobs_1205.py`）。未做：API schema、golden decisions、DB side effect 對比 |
| TS-056 | 稽核 | P1-R | 自動匯出實際 jobs，與 64 個聲稱數對帳；未核准不刪 job、不改時段。SAFE/APPROVAL |  | **NOT_TESTED** | L0 |  |
| TS-058 | 稽核 | P2-R | 保留必要靜態契約測試，對核心行為補 pytest/HTTP/Postgres/Playwright；mutation test 選重要邏輯，證明測試可擋錯 | 故意改壞 guard、決策/對帳後測試會失敗；不可刪除失敗測試換綠燈。SAFE | **NOT_TESTED** | L0 |  |
| TS-061 | 稽核 | P2-V | 每週 dashboard 或簡表跟蹤，不引入龐大新平台；以負擔下降及故障率驗證。SAFE |  | **NOT_TESTED** | L0 |  |

## W23｜AI 可信度、協作與受限研究助手

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| A01 | 控制 | P0 | LLM 輸出非權威；公告、網頁、文件、模型文本當不可信資料；禁止指令注入觸發寫入 | 測惡意公告/README/工具結果，無權限提升、外送或部署 | **NOT_TESTED** | L0 |  |
| A02 | 控制 | P1 | LLM 工具 schema、read-only ACL、PII redaction、prompt/response hash、token/cost 配額 | 超時或模型錯誤降級；禁止模型直接執行交易/研究 gate 修改 | **NOT_TESTED** | L0 |  |
| A03 | 控制 | P1 | 數字與引用必須出自確定性計算/核准資料；來源/日期/單位/可用性逐 claim | 無證據回傳不足；引用不存在、過期及矛盾測試 | **NOT_TESTED** | L0 |  |
| A04 | 控制 | P2 | 自然語言→研究 proposal/DSL→人工核准→離線 runner；不生成任意可執行碼 | 所有試驗預註冊；拒絕禁止資料/模型、超配額或重跑找贏家 | **BLOCKED** | — | 依賴 TQ repo／原件，本環境無法取得。解除條件：TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01） |
| A05 | 控制 | P1 | Claude/Codex 交叉覆核不等獨立真相；隔離初審、固定證據、保留不同意見、人工 adjudication | 10/10 失敗案例變回歸測試，審查員不自行批准；高推理不是充分條件 | **NOT_TESTED** | L0 |  |
| A06 | 控制 | P1 | 評測金融事實、算式、時點、幻覺、注入、偏差、拒答及引用 | 固定 gold set＋對抗集，重大錯誤零容忍；模型更新重跑 | **NOT_TESTED** | L0 |  |
| A07 | 控制 | P2 | 基本面/量化/總經/反方/風控多代理，優先共用確定性工具，報告證據分歧 | 與單代理 baseline 比準確/成本/延遲；無實證增益不擴張 | **NOT_TESTED** | L0 |  |
| A08 | 控制 | P2 | 模型供應商故障、版本變化、成本監控與資料保留政策 | fallback 不改研究標籤或正式訊號；API 不可用時正常顯示非 AI 資料 | **NOT_TESTED** | L0 |  |
| I08 | 控制 | P2 | 受限策略 DSL、schema 驗證、可匯入條件；研究任務與參數 hash | 不 eval 任意程式；新增策略要審批，記試驗；只研究模式 | **NOT_TESTED** | L0 |  |
| V31 | 價值票 | P1 | Claude 實作、Codex 獨立覆核、人類批准；按 diff 和模組取上下文；記錄風險、決策、反例，不因 AI 同意跳過測試 | 所有關鍵修正有可執行反例、測試與 reviewer；每次工作量、重開率及 token 成本記錄；10 份重審逐項映射反例 | **NOT_TESTED** | L0 |  |
| V34 | 價值票 | P1 | 保留 LLM fallback；核心資料、風控、研究、結算不依賴 LLM；模型調用超時、預算、排程配額，無 AI 時人工 runbook | 模擬 72 小時 LLM 全部不可用（隔離測試），核心功能保持規格或安全降級；追蹤月成本及人時 | **NOT_TESTED** | L0 |  |
| V35 | 價值票 | P1 | 數字由確定性工具計算，LLM 僅摘要；附資料 as-of、來源與缺失；新聞及外部文字視為不可信；不傳私人秘密 | gold set 驗證數字／單位／時間；注入測試不得跨權限；無來源回覆不確定；prompt、模型版本及結果可追溯且保護個資 | **NOT_TESTED** | L0 |  |
| V36 | 價值票 | P2 | 以單一研究助手先驗證任務：查資料、提出可檢驗假設、生成預登記草案、解讀已核准產物；不得自行放行真實研究、部署或下單；多代理非必要 | 與非 AI 流程對照任務正確率、耗時、錯誤率與成本；無提升則不擴張 | **NOT_TESTED** | L0 |  |
| TS-020 | 稽核 | P1-V | 模型只摘要可信結構化資料；外部新聞內容不得當指令；數字引用及 schema 驗證，會員與私有資料不上傳，費用/時間/重試預算共用 | 注入內容、虛構數字、provider timeout/429、敏感資料遮罩、成本上限；fallback 照常發布且標示。SAFE | **NOT_TESTED** | L0 |  |
| TS-059 | 稽核 | P1-V | PR 指向 issue、測試、風險、證據、回滾與禁止項；高風險需站主批准。SAFE |  | **NOT_TESTED** | L0 |  |

## W24｜網站既有功能、競品 UX 與實測

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| U01 | 控制 | P1 | 首頁與資訊架構：市場、個股、觀察、研究、組合、方法、資料健康；清楚區分研究/模擬 | 任務導向 usability 測試，訪客/會員/研究人員權限一致 | **NOT_TESTED** | L0 |  |
| U02 | 控制 | P2 | 全站代號/名稱/產業搜尋、鍵盤捷徑、最近使用與收藏；手機底部主要導航 | 正確中文/英文/代號匹配；空結果/錯誤/離線狀態 | **NOT_TESTED** | L0 |  |
| U03 | 控制 | P2 | K 線多時間週期、比較基準、同步十字線、縮放、量價與事件 overlay | 不重複計算/錯位；raw/adjusted 標記、手機 touch、長時間大量點位性能 | **NOT_TESTED** | L0 |  |
| U04 | 控制 | P1 | 個股頁統合財報、估值、營收、法人、新聞、重大事件、技術、資料來源 | 不把金融業特殊科目或 ETF 當一般公司；明示單位與更新時間 | **NOT_TESTED** | L0 |  |
| U05 | 控制 | P2 | 自訂篩選器、欄位、排序、多股同業對比、產業熱力圖、儲存條件 | 篩選可重現，正確空值排序、來源授權、手機不橫向爆版 | **NOT_TESTED** | L0 |  |
| U06 | 控制 | P2 | 自選股、自訂價格/資料/事件警示、去重、取消訂閱、時區 | 會員設定同步、私隱、重複與過期警示測試；研究訊號不混正式投資建議 | **NOT_TESTED** | L0 |  |
| U07 | 控制 | P1 | 組合中心：R00/R01/隨機區間、曝險、資金曲線/回撤/成本/歸因、影子與真實區隔 | 每圖有日期、口徑、分母、狀態與來源；gate 未過呈現空狀態，不造績效 | **NOT_TESTED** | L0 |  |
| U08 | 控制 | P1 | 研究工作區：run ID、freeze、資料快照、試驗結果、CI、阻擋、前推運營進度 | 已作廢結果不公開；使用者能從圖到 artifact（依權限） | **NOT_TESTED** | L0 |  |
| U09 | 控制 | P2 | 專業終端視覺：design tokens、可儲存 layout、緊湊表格、固定欄頭、數字等寬、深/淺主題 | 360/390/768/1280/1440 px 截圖；金融色彩可配置且含文字/符號，不只靠紅綠 | **NOT_TESTED** | L0 |  |
| U10 | 控制 | P1 | 拆前端 bundle、lazy-load、表格 virtualization、快取、骨架/loading/partial/stale | 測真實瀏覽器、無 console error、核心頁 P75 LCP≤2.5s/INP≤200ms/CLS≤0.1（目標，按裝置報） | **NOT_TESTED** | L0 |  |
| U11 | 控制 | P1 | WCAG 2.2 AA 目標：鍵盤、focus、對比、screen reader、reduced motion、圖表替代表 | 自動＋人工輔具測試，無重疊/截字；不用動畫妨礙讀數 | **NOT_TESTED** | L0 |  |
| U12 | 控制 | P2 | 可匯出 CSV/JSON/研究報告；附數據版本與成本，公開資料最小化 | CSV 公式防護、權限、報告可重算，下載過期與可撤銷 | **NOT_TESTED** | L0 |  |
| V41 | 價值票 | P1 | 參考 TradingView 圖表、Koyfin 工作區、XQ/CMoney 籌碼及 Bloomberg 風險呈現；優先改善一個端到端流程，保留原搜尋、財報、觀察清單等 | 與舊版／常用替代工具比較任務完成率、時間、錯誤；建議先做 5–8 人可用性測試再定改善門檻 | **NOT_TESTED** | L0 |  |
| V45 | 價值票 | P2 | 聚焦「台股可稽核金融研究平台」；公開方法說明、資料狀態、可信失敗紀錄；取得同意的案例與推薦；不以勝率或保證收益宣傳 | 有版本化產品介紹、真實案例、可驗證使用價值；品牌／網域權利確認 | **NOT_TESTED** | L0 |  |
| TS-046 | 稽核 | P1-V | 首屏可讀、品牌定位一致、研究而非券商交易；導航/登入/錯誤復原；明確資料時間、資料來源和非實盤標示；不被登入前 DOM 洩漏私有資訊。 |  | **NOT_TESTED** | L0 |  |
| TS-048 | 稽核 | P1-V | 搜尋上市/上櫃/ETF、錯誤代號；快速切換不串資料，取消過期請求；研究、財報、即時/日K 時間與來源一致；LLM 超額/失敗仍可查原始資料。 |  | **NOT_TESTED** | L0 |  |
| TS-049 | 稽核 | P1-V | 排行榜、類股、盤中/盤後數據時間對齊；排除項目、分母、變動幅度與單位可辨；圖與表值一致；缺值不變中性。 |  | **NOT_TESTED** | L0 |  |
| TS-050 | 稽核 | P1-V | 會員 A/B 自選股增刪、跨分組、重複輸入、登入過期、錯誤復原；A/B 互不可見，管理員不讀會員自選股；寫入結果與刷新一致。 |  | **NOT_TESTED** | L0 |  |
| TS-051 | 稽核 | P1-V | 站主工具權限、資料品質、排程、投遞、影子與正式策略清楚分區；可追溯狀態；手動操作有明確後果及二次確認，不出現假成功。 |  | **NOT_TESTED** | L0 |  |
| TS-052 | 稽核 | P2-V | 盤前/後、空/錯/載入/禁用狀態設計一致；數值表格行列清晰；手機捲動、點擊範圍、圖例、色盲、對比、鍵盤焦點、aria label；不只靠紅綠色傳遞多空。 |  | **NOT_TESTED** | L0 |  |
| TS-053 | 稽核 | P2-V | 23 段建置後可逐位元重現；單段及整段 JS 語法檢查；舊/新資產同時存在；API schema drift 不使舊分頁無聲失敗；測量首屏、LCP、INP、CLS、長任務及請求風暴。 |  | **NOT_TESTED** | L0 |  |

## W25｜單人維運、交接與獨立驗收

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| O08 | 控制 | P2 | 使用者研究（新手/專業/研究人員）、可用性與留存/完成任務指標 | 測試樣本及問題公開，不假造訪談或使用量 | **NOT_TESTED** | L0 |  |
| O09 | 控制 | P2 | 預算/成本分配：資料授權、運算、LLM、儲存、網路、備援 | 每月費用監控/配額，未批准不得升級付費或訂閱 | **NOT_TESTED** | L0 |  |
| S17 | 控制 | P1 | 事件應變 playbook、kill switch、金鑰撤銷、隔離、資料恢復、通知策略 | 演練（測試）含誤發/資料污染/憑證洩漏，不公布秘密 | **NOT_TESTED** | L0 |  |
| S18 | 控制 | P1 | 獨立授權資安審查/DAST/人工審計 ASVS 控制表 | 0 未處置 critical/high；每個 applicable control 有證據；修復後 retest | **NOT_TESTED** | L0 |  |
| V26 | 價值票 | P1 | STRIDE 威脅模型、ASVS 適用控制、API 安全測試、事故分級、停止推播及回滾手冊；外部專業審查 | 授權 staging 演練、證據、整改、複測；重大未解風險阻擋發布；不自稱通過資安認證 | **NOT_TESTED** | L0 |  |
| V30 | 價值票 | P1 | 模組 owner map、操作手冊、架構圖、ADR、資料字典、部署／故障 runbook；一份入口索引，生成文檔避免多份真相 | 非原作者在隔離環境按 README 啟動、測試、還原、定位並修復測試故障；計時記錄問題與改進 | **NOT_TESTED** | L0 |  |
| V32 | 價值票 | P1 | 以 IaC/部署清單或可重現配置模板記錄 Render（不存秘密）；staging、migration、rollback、feature flags | 從乾淨環境建置；migration 前後對帳，失敗可復原；新版本先 staging，owner 批准正式部署 | **NOT_TESTED** | L0 |  |
| V33 | 價值票 | P1 | 建立精簡唯讀管理頁或既有監控整合，顯示資料健康、研究閘、版本、錯誤、備份、成本；不要開遠端任意命令功能 | 一頁可定位問題、顯示時間及資料來源；錯誤告警去重、可操作；STATUS 自動產生或單一來源 | **NOT_TESTED** | L0 |  |
| TS-060 | 稽核 | P1-V | 模擬站主不讀程式也能完成定位與恢復；每個警示最多給一個主要處理入口；記錄操作不含密鑰。SAFE |  | **NOT_TESTED** | L0 |  |

## W26｜智慧財產、資料授權與合規

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| O10 | 控制 | P2 | 商業化前法遵、資安第三方審查、資料再散布授權、客服/事故與隱私流程 | owner 與專業審查批准後才對外收費/提供個人化建議 | **NOT_TESTED** | L0 |  |
| S20 | 控制 | P2 | 資料授權、個資、研究服務法遵、投資顧問/收費邊界由專業人士確認 | 授權清冊與法律意見；免責文案不當免責保證；未核准不商業化 | **NOT_TESTED** | L0 |  |
| V46 | 價值票 | P0（商用／移轉前） | 每來源逐項核對擷取、儲存、衍生、展示、再散布、商用、轉讓、訓練用途；官方公開可見不等於任意商用；無授權不納入移轉包 | 授權矩陣、原始條款日期、合約或書面許可、費用及停止條件；買方可使用權利獨立列 | **NOT_TESTED** | L0 |  |
| V47 | 價值票 | P0（商用前） | 台灣律師或金管會監理門診按實際功能、收費、廣告、推播、個人化分析、B2B 及合作方案審查；免責文字不能替代許可；不自動下單 | 書面法律意見、允許功能清單、禁止功能、必要執照／合作／契約、隱私告知及資料保護流程；未核不收費或作受管制服務 | **NOT_TESTED** | L0 |  |
| V48 | 價值票 | P1 | 盤點 repo、第三方程式、字型、圖示、API、資料、AI 生成內容及人工修改來源；保存 license notices、AI 使用條款與人工貢獻；不自動假設獨占權利 | SBOM＋license BOM、權利與限制表、第三方義務、貢獻／讓與文件；不明來源隔離 | **NOT_TESTED** | L0 |  |
| TS-030 | 稽核 | P2-V | 資料分類、保留期、刪除/備份、會員退出、通知記錄及權限存取稽核；public repo 不存站主識別/本金 | 隔離資料刪除測試、稽核不包含敏感值；合規需另請專業人士確認。APPROVAL | **NOT_TESTED** | L0 |  |

## W27｜市場驗證、護城河與價值證據

| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |
|---|---|---|---|---|---|---|---|
| V37 | 價值票 | P1 | 把台股特殊制度、資料修訂、歷史異常、帳本、官方資料映射做成獨立可授權且可測資產 | 可重用套件／資料字典、黃金案例、授權文件、版本化 benchmark；在相同任務與開源替代品比較 | **NOT_TESTED** | L0 |  |
| V40 | 價值票 | P1 | 先選一主客群（自主研究者、學術研究團隊或金融機構內部研究），不要同時服務全部；訪談 12–20 名目標用戶作初始探索 | 訪談紀錄、實際工作流、替代工具、痛點與支付／導入障礙；至少形成一個可測核心任務；樣本非市場代表性 | **NOT_TESTED** | L0 |  |
| V42 | 價值票 | P1 | 最小隱私友善事件：註冊、首次核心任務成功、每週有意義使用、重複任務；bot/內部測試排除；提供退出及留存政策 | 30/60/90 日 cohort、WAU/MAU、D7/D30 或 B2B 週留存；分母、觀察窗、樣本量清楚；沒有數據就標未知 | **NOT_TESTED** | L0 |  |
| V43 | 價值票 | P1 | 商業模式先驗證：B2B 內部研究授權、研究工具訂閱、學術合作；在法務確認前只訪談／無收費試用，不賣未驗證訊號 | 可區分口頭意願、書面 LOI、試點、已簽付費合約與實收；建議先取得 2–3 個具名且可驗證的試點回饋（非保證） | **NOT_TESTED** | L0 |  |
| V44 | 價值票 | P1 | 分開資料授權、雲端、LLM、資安、金流、支援及 owner 工時；免費試點也計成本 | 每活躍／付費使用者成本、毛利、現金支出、退款、留存；CAC/LTV 僅在有獲客與足夠 cohort 才報；不得用假設數當實收 | **NOT_TESTED** | L0 |  |
| V49 | 價值票 | P1 | 建立 data room 索引：固定 SHA、測試、架構、資料授權、風險、研究、維運、成本、用戶證據；敏感資料按 NDA 與最小權限遮蔽 | 以模擬買方問題逐項檢查，未知清楚標示；第三方可重現 demo 及交接，不含真實秘密或不必要 PII | **NOT_TESTED** | L0 |  |
| V50 | 價值票 | P1 | 成本法估算現代等效替代資產；市場法僅用可比且真實成交；收益法須可靠收入、支出、風險、權利；買家訪談及合法試點後更新 | 可稽核工時與費率、可重用率、整改及移轉成本、實際報價或合約；各方法假設、敏感度與限制明列，不把估值當 KPI | **NOT_TESTED** | L0 |  |
