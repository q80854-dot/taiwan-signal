# 統一文件索引（V2 整改與驗收）

- 版本：v1.3（2026-12-05；經 Codex 三輪獨立審查修正）｜檢查 SHA：`a0bb1c6`（main＝正式站）
- 依據：《Taiwan Signal × Taiwan Quant 統一整改、實證驗收與價值提升主規格 V2.0》（站主 12/05 以附件提供，全文 sha256 `04b56d446124cb174d31757ea8dadc14cbf6c036aee603fab0e891b2fa8d1a3a`）。**規格原件不在 repo**（含未修正弱點細節，且 repo 是公開的）；`data/ids.json` 是附錄 A.2–A.4 的解析結果，第三方要覆核解析需向站主取得原件並比對 sha256。
- 原則：一個主題只有一份「目前有效」的文件。舊文件保留為歷史，不覆寫；需要時在這裡指向它。

## 目前有效（本資料夾）

| 文件 | 用途 | 怎麼更新 |
|---|---|---|
| [BASELINE_DELTA.md](BASELINE_DELTA.md) | 現行基準：SHA、部署、CI、測試、路由、差異、缺件 | 每次固定新基準時改版本號，舊版留在 git 歷史 |
| [UNIFIED_ACCEPTANCE_MATRIX.md](UNIFIED_ACCEPTANCE_MATRIX.md) | 230 個 ID（118 控制＋50 價值票＋62 稽核）的狀態、證據等級、現況 | **不要手改**：改 `data/build_matrix.py` 的 `OV` 後重新產生 |
| [BLOCKERS_CURRENT.md](BLOCKERS_CURRENT.md) | 已確認缺陷與取證阻擋（含解除條件） | 解除或新增時改版本號 |
| [OWNER_DECISIONS.md](OWNER_DECISIONS.md) | 待站主決定事項（含 V2 D1–D14 現況） | 站主決定後同步寫入 DECISION_LOG |
| [WAVE1_POC_PLAN.md](WAVE1_POC_PLAN.md) | W04／W10／W08／W09／W01／W07／W12 的最小重現與 PoC 計畫 | 每包核准、完成或停止時更新 |
| `repro/` | 合成重現腳本（不是 repo 測試，不影響 CI）；`_isolate.py` 負責隔離（停用 dotenv、清空外部設定、封鎖外連、斷言暫存 SQLite）；`RUN_LOG_a0bb1c6.txt` 是重現執行紀錄、`TESTS_LOG_a0bb1c6.txt` 是矩陣引用的既有測試執行紀錄 | PoC 核准後改寫成 `tests/` 回歸測試 |
| `data/` | `ids.json`（規格附錄解析）、`parse_ids.py`、`build_matrix.py`（`--check` 只讀比對） | 規格改版時重新解析並比對 sha256 |

## 相關的既有文件（不重複維護，這裡只指向）

| 文件 | 與本資料夾的關係 |
|---|---|
| `docs/ai-governance/SYSTEM_BASELINE.md` | 11/08 歷史基準（e83403c），保留不改；現行基準看 BASELINE_DELTA |
| `docs/ai-governance/DECISION_LOG.md`、`CHANGE_CONTROL.md` | 決策與變更的正式紀錄。OWNER_DECISIONS 只是待決清單，決定後寫回這兩份 |
| `docs/ai-governance/DATA_DICTIONARY.md`、`PIT_FEASIBILITY.md` | W13／W14 的資料定義與 PIT 限制來源 |
| `docs/ai-governance/CHAMPION_SNAPSHOT.json` | 凍結 Champion；`config_version` 必須維持 `f233cd85a876` |
| `docs/agents/AGENT_ACCEPTANCE_MATRIX.md`、`AGENT_BLOCKERS.md` | 只管 Agent 平台（G0／G1）範圍；V2 230 ID 一律以本資料夾為準 |
| `docs/ops/SLO_DRAFT.md`、`STAGING_DESIGN.md`（v0.2，待核准） | W22（SLO）與 W07／W01 的 L3 前置（staging） |
| `CLAUDE.md` | 部署時段、凍結檔、隱私規則等工作守則 |

## 本輪沒有做的事

- 沒有改任何正式程式、沒有合併 main、沒有部署、沒有動 Champion、沒有解除研究凍結、沒有跑真實資料回測、沒有降低任何驗收標準。
- 沒有給 95+ 分數（V2 §6.1：0 項 PASS 不代表工程能力 0 分）。
- 沒有推送到 GitHub：repo 是公開的，本資料夾含尚未修正的弱點細節，放哪裡由站主決定（OWNER_DECISIONS OD-1205-16）。

## 審查紀錄

- v1.0 → v1.1：Codex 獨立審查（只讀）提出 18 項（高 4、中 12、低 2），包括重現腳本隔離不足、判定過寬、Python 版本誤記（正式為 3.14.10）、PoC 範圍與批准等級。修正後第 2 輪覆核判定 6 項已修、11 項部分、1 項修錯（TS-007 把 STRAT-1203-REGIMEGAP 接錯閘門）。
- v1.1 → v1.2：依第 2 輪修正：隔離改為乾淨環境重新執行、網路全面封鎖（含 DNS、loopback、AF_UNIX）、明確檢查取代 assert、核對受測程式未被修改；TS-002 改為證明兩次真的重疊；TS-003 改以包裝觀察 claim 回傳值（不額外寫入）；更正 TS-007 的閘門引用；補既有測試執行紀錄；統一三層批准門檻；收斂 W04 鎖上限、W10a 驗收、W09 `None` 範圍；新增 OD-1205-18。重跑結果 7/7 重現。
- 第 3 輪（最後一輪）覆核：上述 7 項中 2 項 FIXED（TS-002、TS-003）、5 項 PARTIAL，另提 4 項。全部查證屬實並修正（v1.3）：(1) 隔離核對 -I 與環境白名單、git 失敗即中止、未追蹤檔也算不乾淨、DB 路徑以 realpath 比較，並把「全面封鎖」改為已攔截的 API 範圍；(2) TS-007 的 can_trade 來源改正為 `data_fetcher.py:2451`（第 2 輪仍接錯）；(3) OD-1205-15 改為逐項列出核准範圍，並揭露本輪紀錄是在決策前執行；(4) W04 TS-013 負測試補匿名身分、所有私有端點、交錯順序、快取標頭與 ETag；另 TQ 數量 33 更正為 32、W08 腳本改列「不匯入 app」組、B-06 連結 OD-1205-15。依 V2 §7.1 不再開第 4 輪；v1.3 的修正未經第 3 方再覆核，列為已知限制（BLOCKERS C 節）。
