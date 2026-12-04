"""站主維運中心（2026-12-04 第一階段）：把分散在各站主 API 的狀態集中成 8 張卡片。

原則：
- 只讀：只查記憶體與資料庫，不打任何外部來源，不觸發補抓或告警。
- 每張卡片各自 try，一張讀不到不影響其他張；讀不到就標 unk（讀不到），不猜狀態。
- 尚未接上的功能照實標 part（部分接上）或 na（尚未接上），並寫出還缺什麼。
- 只給站主（路由掛 owner_required + admin_required，且 /api/admin/ 在會員登入牆的站主清單內）。

狀態：ok 正常／warn 注意／fail 異常／part 部分接上／na 尚未接上／unk 讀不到。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

TZ_TPE = timezone(timedelta(hours=8))
STATE_P95_WARN_MS = 3000          # 首頁資料（/api/state）最近 p95 超過 3 秒＝注意
DB_PING_WARN_MS = 500             # 資料庫往返超過 0.5 秒＝注意
LOGIN_FAIL_WARN_24H = 20          # 會員登入失敗 24 小時內 20 次以上＝注意（可能有人亂試）
GAP_RATE_WARN_PCT = 20.0          # 個股研究資料 24 小時內有缺漏的比例超過兩成＝注意
BACKUP_VERIFY_KEY = "ops_backup_verify_last"

_HB_PROBLEM_ZH = {
    "scheduler_stale": "排程器心跳停了",
    "health_fail": "最近一次健檢異常",
    "finalize_missing": "今天 08:20 正式定案（含 08:55 備援）沒完成",
}
_JOB_STATE_ZH = {"done": "完成", "zero": "完成（0 筆）", "running": "執行中", "late": "逾時未完成",
                 "missing": "沒有執行", "pending": "還沒到時間", "not_applicable": "休市不需執行"}


def _card(key: str, title: str, scope: str) -> Dict:
    return {"key": key, "title": title, "scope": scope, "state": "unk", "facts": [], "note": ""}


def _fact(c: Dict, label: str, value) -> None:
    c["facts"].append([label, "—" if value is None or value == "" else str(value)])


def _tpe(ts: Optional[float]) -> Optional[str]:
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=TZ_TPE).strftime("%m/%d %H:%M")
    except Exception:
        return None


def _hours(sec: Optional[float]) -> Optional[str]:
    if sec is None:
        return None
    h = sec / 3600
    return f"{h:.1f} 小時" if h < 48 else f"{h / 24:.1f} 天"


_LLM_ZH = {"gemini": "Gemini", "anthropic": "Claude", "groq": "Groq"}


def _llm_chain() -> str:
    """依序嘗試的 AI 供應商；全部失敗或沒設定時，報告自動改用規則式摘要（reports.py）。"""
    try:
        import llm
        ps = llm.configured_providers()
    except Exception:
        return "—"
    if not ps:
        return "未設定（使用規則式摘要）"
    chain = " → ".join(_LLM_ZH.get(p, p) for p in ps)
    return chain + ("（失敗時改用規則式摘要）" if len(ps) == 1 else " → 規則式摘要")


# ───────── 1. 正式網站 ─────────
def card_site(ctx: Dict) -> Dict:
    c = _card("site", "正式網站", "服務健康度")
    hb = ctx.get("heartbeat") or {}
    probs = list(hb.get("problems") or [])
    p95 = ctx.get("state_p95_ms")
    _fact(c, "站外存活檢查", "正常" if not probs else "需要處理")
    _fact(c, "首頁資料回應（最近 p95）", f"{p95} ms" if p95 is not None else None)
    _fact(c, "首頁資料慢請求", f"{ctx.get('state_slow', 0)}／{ctx.get('state_n', 0)} 次")
    _fact(c, "排程器心跳", f"{hb['scheduler_tick_min_ago']} 分鐘前" if hb.get("scheduler_tick_min_ago") is not None else None)
    _fact(c, "AI 報告供應商", _llm_chain())
    if probs:
        c["state"] = "fail"
        c["note"] = "；".join(_HB_PROBLEM_ZH.get(p, p) for p in probs)
    elif p95 is not None and p95 > STATE_P95_WARN_MS:
        c["state"] = "warn"
        c["note"] = f"首頁資料最近 p95 超過 {STATE_P95_WARN_MS // 1000} 秒"
    else:
        c["state"] = "ok"
    return c


# ───────── 2. 量化研究（排程與影子佇列） ─────────
def card_research(ctx: Dict) -> Dict:
    c = _card("research", "量化研究", "研究任務與佇列")
    import jobrun
    st = jobrun.status()
    jobs = st.get("jobs") or []
    bad = [j for j in jobs if j.get("state") in ("late", "missing")]
    done = sum(1 for j in jobs if j.get("state") in ("done", "zero"))
    applicable = sum(1 for j in jobs if j.get("state") != "not_applicable")
    _fact(c, "今天關鍵排程", f"完成 {done}／{applicable}" if applicable else "休市，不需執行")
    if bad:
        _fact(c, "未完成", "、".join(f"{j.get('label')}（{_JOB_STATE_ZH.get(j.get('state'), j.get('state'))}）" for j in bad[:4]))
    try:
        import shadow
        shadow.ensure_table()
        from state_store import store
        with store._conn() as conn:
            r = conn.execute("SELECT COUNT(*) AS n, MIN(bar_date) AS d FROM shadow_signals WHERE status='pending'").fetchone()
        r = dict(r) if r else {}
        _fact(c, "影子追蹤待結算", f"{r.get('n') or 0} 筆" + (f"（最舊 {r['d']}）" if r.get("d") else ""))
    except Exception as e:
        logger.warning(f"ops_center research shadow: {e}")
        _fact(c, "影子追蹤待結算", None)
    if not st.get("db_ok", True):
        c["state"] = "unk"
        c["note"] = "排程紀錄讀不到（資料庫）"
    elif bad:
        c["state"] = "fail"
        c["note"] = "有關鍵排程逾時或沒執行，可用下方「立即全市場掃描」補跑"
    else:
        c["state"] = "ok"
    return c


# ───────── 3. 資料庫 ─────────
def card_db(ctx: Dict) -> Dict:
    c = _card("db", "資料庫", "容量、連線及備份")
    from state_store import store, USE_PG
    t0 = time.perf_counter()
    with store._conn() as conn:
        conn.execute("SELECT 1").fetchone()
        ping = round((time.perf_counter() - t0) * 1000)
        size = conns = None
        if USE_PG:
            try:
                size = dict(conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()).get("b")
                conns = dict(conn.execute("SELECT COUNT(*) AS n FROM pg_stat_activity "
                                          "WHERE datname = current_database()").fetchone()).get("n")
            except Exception as e:
                logger.warning(f"ops_center db stats: {e}")
    _fact(c, "類型", "Postgres" if USE_PG else "SQLite（本機）")
    _fact(c, "往返時間", f"{ping} ms")
    _fact(c, "已用容量", f"{size / 1024 / 1024:.0f} MB" if size else None)
    _fact(c, "目前連線數", conns)
    last = store.get_meta(BACKUP_VERIFY_KEY, None) or {}
    if last.get("at"):
        _fact(c, "最近還原驗證", f"{_tpe(last.get('at'))}　" + ("筆數一致" if last.get("match") else "筆數不一致"))
    else:
        _fact(c, "最近還原驗證", "尚未執行")
    if last.get("at") and not last.get("match"):
        c["state"] = "fail"
        c["note"] = "最近一次備份還原驗證筆數不一致"
    elif ping > DB_PING_WARN_MS:
        c["state"] = "warn"
        c["note"] = f"資料庫往返超過 {DB_PING_WARN_MS} ms"
    else:
        c["state"] = "ok"
        c["note"] = "還原驗證按下方「備份還原驗證」執行，目前只涵蓋影子追蹤資料；會員資料表的備份驗證排在第二階段"
    return c


# ───────── 4. 資安中心 ─────────
def card_security(ctx: Dict) -> Dict:
    c = _card("security", "資安中心", "異常登入及漏洞")
    import admin_auth
    fs = admin_auth.fail_summary()
    _fact(c, "站主密碼登入失敗（15 分鐘內）", f"{fs['recent']} 次")
    _fact(c, "目前被鎖定的來源", f"{fs['locked']} 個")
    n_fail = None
    try:
        import members
        members.ensure_tables()
        from state_store import store
        cut = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        with store._conn() as conn:
            r = conn.execute("SELECT COUNT(*) AS n FROM login_events WHERE ok = 0 AND at >= ?", (cut,)).fetchone()
        n_fail = int(dict(r).get("n") or 0) if r else 0
    except Exception as e:
        logger.warning(f"ops_center security login_events: {e}")
    _fact(c, "會員登入失敗（24 小時）", f"{n_fail} 次" if n_fail is not None else None)
    _fact(c, "套件漏洞掃描", "CI 每次 PR、每週一自動跑")
    if fs["locked"] or (n_fail is not None and n_fail >= LOGIN_FAIL_WARN_24H):
        c["state"] = "warn"
        c["note"] = "有來源被鎖定或登入失敗偏多；詳細原因見「會員」頁的登入紀錄"
    elif n_fail is None:
        c["state"] = "unk"
        c["note"] = "會員登入紀錄讀不到"
    else:
        c["state"] = "ok"
        c["note"] = "漏洞掃描結果目前在 GitHub 的 security 檢查；要在這裡顯示，需要唯讀 GitHub token（第二階段）"
    return c


# ───────── 5. 模型監控 ─────────
def card_model(ctx: Dict) -> Dict:
    c = _card("model", "模型監控", "漂移及績效警報")
    import shadow
    shadow.ensure_table()
    from state_store import store
    since = (datetime.now(TZ_TPE) - timedelta(days=30)).strftime("%Y-%m-%d")
    with store._conn() as conn:
        r = conn.execute("SELECT COUNT(*) AS n, AVG(r_multiple) AS rr, AVG(champion_r) AS cr FROM shadow_signals "
                         "WHERE kind='candidate' AND status='closed' AND bar_date >= ?", (since,)).fetchone()
    r = dict(r) if r else {}
    n = int(r.get("n") or 0)
    _fact(c, "影子候選近 30 天已結算", f"{n} 筆")
    _fact(c, "平均 R（研究口徑）", f"{float(r['rr']):+.2f}" if n and r.get("rr") is not None else None)
    _fact(c, "平均 R（正式策略分批口徑）", f"{float(r['cr']):+.2f}" if n and r.get("cr") is not None else None)
    c["state"] = "part"
    c["note"] = "目前只顯示數字，還沒有自動警報；漂移與績效警報的門檻屬於策略判斷，會先提案請你核准"
    return c


# ───────── 6. 資料品質 ─────────
def card_data(ctx: Dict) -> Dict:
    c = _card("data", "資料品質", "來源、缺漏及時效")
    import freshness
    import source_health
    import official_pack
    fr = freshness.status()
    late = [i for i in fr.get("items", []) if i.get("status") == "late"]
    _fact(c, "資料時效", f"{len(fr.get('items', [])) - len(late)}／{len(fr.get('items', []))} 項已更新")
    if late:
        _fact(c, "落後", "、".join(f"{i.get('name')}（{i.get('date') or '無'}，應為 {i.get('expected')}）" for i in late[:4]))
    sh = source_health.snapshot()
    cnt = sh.get("counts") or {}
    down = [s.get("name") or s.get("host") for s in sh.get("sources", []) if s.get("state") == "down"]
    _fact(c, "外部來源", f"正常 {cnt.get('ok', 0)}、注意 {cnt.get('warn', 0) + cnt.get('limited', 0)}、中斷 {cnt.get('down', 0)}")
    if down:
        _fact(c, "中斷的來源", "、".join(str(x) for x in down[:4]))
    gp = official_pack.stats(86400)
    _fact(c, "個股研究資料缺漏（24 小時）",
          f"{gp['missing_rate']}%（{gp['packs_with_missing']}／{gp['packs']} 次）" if gp.get("missing_rate") is not None else "尚無查詢")
    if down:
        c["state"] = "fail"
        c["note"] = "有外部來源中斷；備援來源是否已接手，見「系統診斷」的來源列表"
    elif late or cnt.get("warn") or cnt.get("limited") or (gp.get("missing_rate") or 0) > GAP_RATE_WARN_PCT:
        c["state"] = "warn"
        c["note"] = "有資料落後或來源不穩；資料落後超過公布時間 90 分鐘會自動通知站主"
    else:
        c["state"] = "ok"
    return c


# ───────── 7. 自動化測試 ─────────
def card_tests(ctx: Dict) -> Dict:
    c = _card("tests", "自動化測試", "測試通過與失敗")
    _fact(c, "每次 PR", "自動跑全套測試")
    _fact(c, "在這裡顯示結果", "尚未接上")
    c["state"] = "na"
    c["note"] = "第二階段：需要你在 Render 設定一把唯讀的 GitHub token，這裡才能讀到最近一次 CI 結果"
    return c


# ───────── 8. 部署管理 ─────────
def card_deploy(ctx: Dict) -> Dict:
    c = _card("deploy", "部署管理", "版本、紀錄及回滾")
    _fact(c, "目前版本（commit）", ctx.get("commit"))
    _fact(c, "策略設定版本", ctx.get("config_version"))
    _fact(c, "本次啟動", f"{_tpe(ctx.get('proc_start'))}（已運行 {_hours(ctx.get('uptime_s'))}）" if ctx.get("proc_start") else None)
    c["state"] = "part"
    c["note"] = "回滾：GitHub 對該次合併按 Revert，Render 會自動重新部署。部署紀錄與一鍵回滾需要 Render API 金鑰（第二階段，由你在 Render 設定）"
    return c


CARDS: List[Callable[[Dict], Dict]] = [card_site, card_research, card_db, card_security,
                                       card_model, card_data, card_tests, card_deploy]
_TITLES = {"card_site": ("site", "正式網站", "服務健康度"), "card_research": ("research", "量化研究", "研究任務與佇列"),
           "card_db": ("db", "資料庫", "容量、連線及備份"), "card_security": ("security", "資安中心", "異常登入及漏洞"),
           "card_model": ("model", "模型監控", "漂移及績效警報"), "card_data": ("data", "資料品質", "來源、缺漏及時效"),
           "card_tests": ("tests", "自動化測試", "測試通過與失敗"), "card_deploy": ("deploy", "部署管理", "版本、紀錄及回滾")}


def build(ctx: Dict) -> Dict:
    """回傳 {at, cards:[...], counts:{state:n}}。每張卡片獨立；例外時該卡標 unk 並記 log。"""
    cards = []
    for fn in CARDS:
        t0 = time.perf_counter()
        try:
            c = fn(ctx)
        except Exception as e:
            logger.warning(f"ops_center {fn.__name__}: {e}")
            key, title, scope = _TITLES[fn.__name__]
            c = _card(key, title, scope)
            c["note"] = "這張卡片的資料暫時讀不到"
        c["ms"] = round((time.perf_counter() - t0) * 1000)
        cards.append(c)
    counts: Dict[str, int] = {}
    for c in cards:
        counts[c["state"]] = counts.get(c["state"], 0) + 1
    return {"at": datetime.now(TZ_TPE).strftime("%Y-%m-%d %H:%M:%S"), "cards": cards, "counts": counts}
