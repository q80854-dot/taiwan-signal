"""由 ids.json（V2 附錄 A.2–A.4 逐字解析）＋ status_overrides 產生 UNIFIED_ACCEPTANCE_MATRIX.md。
用法：python docs/unified/data/build_matrix.py [--check]   （repo 根目錄；不加參數會覆寫 docs/unified/UNIFIED_ACCEPTANCE_MATRIX.md，--check 只比對）
未列在 OVERRIDES 的項目一律 NOT_TESTED / L0（只有規格文字，尚無本專案證據）。"""
import json, os, sys, collections
HERE = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(os.path.join(HERE, "ids.json"), encoding="utf-8"))
items = d["items"]; wp = d["wp"]
HEAD = "a0bb1c6"
R = "docs/unified/repro/"
# (狀態, 證據等級, 現況與證據)
LOG = "docs/unified/repro/RUN_LOG_a0bb1c6.txt"
TL = "docs/unified/repro/TESTS_LOG_a0bb1c6.txt"
CI = "CI a0bb1c6：pytest run 47530321023、pip-audit run 47530320993（皆 success）"
LOCAL = "本機（Python 3.13.18；正式／CI 依 .python-version 為 3.14.10）"
OV = {
 "TS-001": ("REPRODUCED", "L2", f"內外兩層鍵皆碰撞：`?a=1&b=2` 與 `?a=1%26b%3D2`（單一參數 a='1&b=2'）序列化相同；內層 handler 只執行 1 次並回給第二個請求錯的內容。`app.py:81–82`、`protect.py:143–150`。重現：{R}repro_w04_w10.py；執行紀錄 {LOG}（{LOCAL}）"),
 "TS-002": ("REPRODUCED", "L2", f"斷言兩次執行真的重疊：第一個慢請求仍持鎖時灌 520 個 key，原鎖被 `.clear()` 移出，同 key 第二個請求拿新鎖重疊執行，共 2 次（預期 1）。`app.py:86–89`。重現與紀錄同上"),
 "TS-003": ("REPRODUCED", "L2", f"第一次送出 1 則失敗 → claim 仍佔用 → 通道恢復後同版本再呼叫送出 0 則；對照組新鍵可正常送出。`scheduled_jobs.py:86–107`。重現與紀錄同上。僅涵蓋站主報告推播，不涉及正式訊號投遞帳本"),
 "TS-004": ("REPRODUCED", "L2", f"3498 字＋`&` 的段落 escape 後切成 3 段，第 2 段結尾 `&a`、第 3 段開頭 `mp;`（entity 被切斷）。結論限於「分段破壞 entity」；Telegram 實際解析結果未測（不連正式 Telegram）。`scheduled_jobs.py:90–105`。重現與紀錄同上"),
 "TS-007": ("REPRODUCED", "L2", f"輔助檢查函式層級：`check_market_circuit_breaker` 對只有 source 的 twii／vix 回 `data_available=True`、`level=normal`、chg=0、VIX=20（`risk_manager.py:88–107`；{R}repro_w08.py）。正式發訊路徑 `signal_engine.py:572–614` 直接呼叫此函式；以重現輸入（物件存在、只有 source 且不是 error）而言，熔斷分支不扣分也不擋（靜態，L1）。相鄰的既有閘門（都不涵蓋『有物件但缺數值』）：(1) STRAT-1203-REGIMEGAP（12/03 核准）以 `regime.available` 擋做多（`signal_engine.py:492–494,703–704`），處理的是大盤趨勢資料不全；(2) `market_overview.can_trade` 閘門（`signal_engine.py:411–414`）：正式值由 `data_fetcher.fetch_market_overview` 產生（`data_fetcher.py:2451`），只在 market_status 為 stop 或 data_error 時關閉；data_error 來自 `twii.source=='error'` 或 VIX 取不到且設定 `vix_missing_stop_new`（`data_fetcher.py:1027–1045`）。重現輸入的 twii.source 不是 error、缺 chg 時以 0 計，判為 normal。（`risk_manager.get_system_status` 的 can_trade 是儀表板顯示層。）REPRODUCED 只指函式層級子項"),
 "TS-005": ("NOT_TESTED", "L1", "靜態確認仍存在（Codex＋Claude）：管理員 cookie 為到期＋密碼衍生 HMAC，登出只刪瀏覽器 cookie，無個別撤銷。`admin_auth.py:38–64,188–191`"),
 "TS-006": ("NOT_TESTED", "L1", "靜態確認仍存在：IP 取 CF-Connecting-IP → XFF 最右段、`_secure()` 讀 X-Forwarded-Proto，未驗直接連線代理。`protect.py:59–65`、`app.py:896–901`、`admin_auth.py:67–74,151–152`。既有部署觀測：DECISION_LOG SEC-1202-CODEX（12/02）記錄一種 Cloudflare 標頭情境的實測，只涵蓋當時情境；現行拓撲與其他標頭路徑待確認（B-07）"),
 "TS-008": ("NOT_TESTED", "L1", "靜態確認仍存在：`shadow._run` 模組全域、無 run_id 隔離；掃描物件鎖＋跨實例 lease 降低重疊機率。`shadow.py:131–156`、`scanner.py:473–494`"),
 "TS-009": ("NOT_TESTED", "L1", "靜態確認仍存在：待推播標記寫入失敗只記 log，主掃描／備援續存訊號（`scanner.py:165–187,1381–1387,1577–1594`）。已修的相鄰子項（勿重做）：整批入帳失敗時清除標記、對帳不誤報（`19a928d`，`tests/test_audit_b1_scan_1205.py:525` 起）"),
 "TS-011": ("NOT_TESTED", "L1", "靜態：部分改善（CHANGED_PARTIAL）。回測已逐股部位；成交仍用共用 OHLC、無零股撮合資料；影子分批用名目股數。`backtester.py:306–323,521–530`、`shadow.py:1202–1221`"),
 "TS-012": ("NOT_TESTED", "L1", "靜態確認仍存在：PIT 成分查詢失敗→目前成分→硬編碼清單，標 `PIT_UNAVAILABLE`。`backtester.py:351–386`、`stock_universe.py:1702–1725`"),
 "TS-013": ("NOT_TESTED", "L1", "靜態確認仍存在：外層鍵分站主／會員，內層 `_shared_cache` 鍵不含角色或使用者；`/api/material_news` 同時套兩層（decorator `app.py:1830–1832`、外層 TTL `protect.py:25–30`）。無跨帳戶洩漏實證"),
 "V14": ("NOT_TESTED", "L1", "N01 靜態確認仍存在（Codex，Claude 核對）：`_resolve_pending_signals` 以抓到的日 K 直接組結算棒，未檢查 `is_final`；手動掃描（`app.py:3860–3862`→`scheduled_jobs.py:293–328`）可在盤中觸發。`scanner.py:1707–1728`。歷史上是否曾提前結案無資料。scanner.py 為凍結 Champion 檔，修正需核准"),
 "V17": ("REPRODUCED", "L2", f"僅子項『缺 risk_twd 當 0』：`check_margin_usage` 對缺 risk_twd 的部位回 total_risk_twd=0（{R}repro_w08.py）。正式 6% 閘門 `scanner.py:876–885` 也以 `float(p.get(\"risk_twd\") or 0)` 計算（靜態，L1）。15% 組合檢查未接入發訊流程（原碼註解）。相鄰既有測試：缺停損揭露（`tests/test_audit_b1_risk_1205.py:13–31,124–135`）。其他子項（原子預留、DB 故障補帳）未測"),
 "R01": ("PARTIAL", "L2", f"已有：6% 單一定義 `risk_manager.open_risk_cap()`（`risk_manager.py:22–27`）由正式資金閘門 `scanner.py:876–885` 與組合回測（`backtester.py:984–987`）共用（11/13 TS-AUDIT1113-BATCH1）；風控狀態讀不到時 `_risk_gate` 回 skip=True 擋新單（`tests/test_risk_gate_fail_closed.py:43–58`，固定 SHA 執行紀錄 {TL}）。未做：同日／跨日邊界、併發預留、缺 risk_twd（見 V17）"),
 "G06": ("NOT_TESTED", "L1", "既有權威來源 `risk_manager.risk_basis()`（`risk_manager.py:30–65`）供頁面引用；6%／15% 語意見 R01。跨頁一致與差異 CI 檢查未做"),
 "TS-016": ("PARTIAL", "L2", f"已有子案例：跨站 Origin 與缺自訂標頭的寫入被擋（`tests/test_attack_sim.py:111–117`；執行紀錄 {TL}）。未做：全部變更類 API 清點、CORS 檢查"),
 "TS-022": ("PARTIAL", "L2", f"已有：正式掃描租約互斥、逾時接管（`tests/test_run_lease_1202.py:9,23`）；失租後 `_lease_fence()` 拒絕並告警（第 45–59 行，未端到端斷言『沒有寫入』）。執行紀錄 {TL}。未做：其他有副作用 job、renew 失敗、新舊部署重疊"),
 "S02": ("NOT_TESTED", "L1", "已有相鄰控制：特定配置下登入設定遺失時拒絕請求（DECISION_LOG SEC-1202-CODEX [27] `login_misconfigured_in_prod`）；『缺必要 secret 拒啟動』與全路由 deny-by-default 未驗；會員模組依隱私規定未讀（B-06）"),
 "V18": ("NOT_TESTED", "L1", "路由可自動枚舉（166 條快照 `tests/fixtures/route_table_pre_split3.json`）但無機器可讀政策表；登入設定遺失時拒絕請求見 S02（拒啟動未驗）。負測試待 W01（B-06、OD-1205-15）"),
 "S07": ("NOT_TESTED", "L0", "待 W01 A／B 跨帳戶負測試（B-06）"),
 "TS-014": ("NOT_TESTED", "L0", "待 W01 A／B 跨帳戶負測試；既有 `tests/test_attack_sim.py` 涵蓋範圍有限（跳過非 API、動態路徑及部分例外）。B-06"),
 "TS-015": ("NOT_TESTED", "L0", "OAuth callback 檢查待 W01；會員模組依隱私規定未讀（B-06）"),
 "O03": ("BLOCKED", "—", "需 staging（B-03）與備份設定唯讀查詢（B-04）才能做 restore 實測"),
 "TS-025": ("BLOCKED", "—", "同 O03（B-03、B-04）"),
 "V23": ("NOT_TESTED", "L0", "restore 部分受 B-03／B-04 阻擋；DB 角色／schema 受 B-05 阻擋；PII 與刪除流程未測"),
 "G10": ("PARTIAL", "L1", "OWNER_DECISIONS.md v1.3 列出 Wave 1 相關決策的選項、影響、建議，未替站主選擇。Q1、C3、解凍、擬合平衡、排程殘餘風險只列 V2 原提案，**缺決策材料**（屬 TQ，B-01）；簽章欄位待站主決定後回填"),
 "G01": ("PARTIAL", "L1", "已固定：TS repo HEAD、正式站 /healthz commit、CI run、blob SHA、路由快照、排程 64 ID（靜態與 `tests/test_app_split_jobs_1205.py` 一致）、測試收集（見 BASELINE_DELTA）。缺：TQ repo、DB schema（遮罩）、v13/v61、B0 原件、ledger（B-01／B-02／B-05）"),
 "TS-010": ("PARTIAL", "L1", "新增 docs/unified/BASELINE_DELTA.md 為現行基準；11/08 SYSTEM_BASELINE.md 保留為歷史快照不覆寫。provider order、dated/legacy 口徑等逐函式核對尚未做"),
 "O06": ("PARTIAL", "L2", f"{CI}。flake 管理政策與『測試資料無秘密』掃描未做"),
 "V25": ("PARTIAL", "L2", f"{CI}；{LOCAL} 2179 passed／1 skipped／1 deselected（deselect 當時原因未記錄，待補）。已有部分契約／parity 測試（如 `tests/test_bar_schema_stage1.py`、`tests/test_backtester_parity.py`）；核心路徑完整 mutation／golden／contract 覆蓋未建立"),
 "I07": ("PARTIAL", "L2", "12/05 第 3 階段已拆出 57 條路由至 routes/（PR #331 合併 2e2d32a）；路由表逐筆對照快照 `tests/test_routes_split_1205.py`。service/repository、template/static 模組化未做"),
 "TS-055": ("PARTIAL", "L2", "已做：路由表（166 規則）拆分前後逐筆比對、re-export 與 monkeypatch 相容測試、排程 ID 對照（`tests/test_app_split_jobs_1205.py`）。未做：API schema、golden decisions、DB side effect 對比"),
}
TQ_UNBLOCK = "TQ repo 存取＋v13/v61/甲乙原件（見 BLOCKERS_CURRENT B-01）"
for k, v in items.items():
    if k in OV: continue
    if v["wp"] == "W12" or v["extra"].startswith("TQ"):
        OV[k] = ("BLOCKED", "—", f"依賴 TQ repo／原件，本環境無法取得。解除條件：{TQ_UNBLOCK}")
def esc(s): return (s or "").replace("|", "\\|").replace("\n", " ")
order = {w: i for i, w in enumerate(sorted(wp))}
rows = sorted(items.values(), key=lambda v: (order[v["wp"]], {"118": 0, "50": 1, "TS": 2}.get(v["cat"], 2), v["id"]))
cnt = collections.Counter(); cntp = collections.Counter()
out = []
out.append("# 統一驗收矩陣（UNIFIED_ACCEPTANCE_MATRIX）\n")
out.append(f"- 版本：v1.3（2026-12-05，W00 第一階段；經 Codex 三輪獨立審查修正）｜檢查 SHA：`{HEAD}`（main／正式站同版）")
out.append(f"- 來源：V2.0 主規格附錄 A.2（118 控制）、A.3（50 價值票 V01–V50）、A.4（62 稽核 TS-001–062），逐字解析；規格檔 sha256 `{d['sha256'][:16]}…`")
out.append("- 產生方式：`python docs/unified/data/build_matrix.py`（資料 `docs/unified/data/ids.json`；狀態覆寫寫在腳本內 `OV`，每筆附證據）")
out.append("- 狀態詞彙（V2 §2）：NOT_TESTED／REPRODUCED／ALREADY_FIXED_PENDING_REVIEW／BLOCKED／FAIL／PARTIAL／PASS／DEFERRED_WITH_APPROVAL。**本版沒有任何 PASS**：PASS 需獨立覆核＋驗收條件全數滿足。")
out.append("- 證據等級（V2 §2.1）：L0 規格／文獻；L1 靜態核對或合成小實驗；L2 固定 SHA 隔離重現或測試；L3 staging；L4 正式觀測；L5 合法新資料統計。REPRODUCED 的 L2 指『缺陷在固定 SHA 隔離環境重現』，不是控制通過。")
out.append("- 95+ 正式計分沿用十域 118 項嚴格二元 PASS（V2 §6.1）。**目前不提供分數**：0 項 PASS 不代表工程能力 0 分，只代表尚無獨立覆核的通過證據。\n")
body = []
cur = None
for v in rows:
    st, lv, note = OV.get(v["id"], ("NOT_TESTED", "L0", ""))
    cnt[st] += 1
    if v["pri"].startswith("P0"): cntp[st] += 1
    if v["wp"] != cur:
        cur = v["wp"]
        body.append(f"\n## {cur}｜{wp[cur]['title']}\n")
        body.append("| ID | 類 | 優先 | 原始要求 | 原始驗收 | 狀態 | 證據 | 現況／證據／解除條件 |")
        body.append("|---|---|---|---|---|---|---|---|")
    cat = {"118": "控制", "50": "價值票"}.get(v["cat"], "稽核")
    body.append(f"| {v['id']} | {cat} | {esc(v['pri'])} | {esc(v['req'])} | {esc(v['acc'])} | **{st}** | {lv} | {esc(note)} |")
out.append("## 總覽\n")
out.append("| 狀態 | 全部 230 | 其中 P0 |")
out.append("|---|---:|---:|")
for s in ["PASS", "ALREADY_FIXED_PENDING_REVIEW", "PARTIAL", "REPRODUCED", "FAIL", "BLOCKED", "NOT_TESTED", "DEFERRED_WITH_APPROVAL"]:
    out.append(f"| {s} | {cnt[s]} | {cntp[s]} |")
out.append(f"| **合計** | **{sum(cnt.values())}** | **{sum(cntp.values())}** |")
out.append("\n> TS-046～TS-062（TS-058 除外）的原始驗收欄為空：V2 附錄 A.4 這幾段是四欄表格（ID｜包｜位置｜要求），原文就沒有獨立驗收欄，不是解析遺漏。")
out.append("\n> 計數由腳本產生；『其中 P0』以優先欄以 P0 開頭計（含 P0-V、P0（商用前））。工作包內排序：118 控制 → V 票 → TS 稽核。")
text = "\n".join(out + body) + "\n"
target = os.path.join(HERE, "..", "UNIFIED_ACCEPTANCE_MATRIX.md")
if "--check" in sys.argv:          # 只讀比對，不覆寫
    same = os.path.exists(target) and open(target, encoding="utf-8").read() == text
    print("一致" if same else "不一致：請重新產生")
    raise SystemExit(0 if same else 1)
open(target, "w", encoding="utf-8").write(text)
print(dict(cnt), dict(cntp))
