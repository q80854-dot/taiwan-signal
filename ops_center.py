"""站主維運中心（2026-12-04）：把分散在各站主 API 的狀態集中成 8 張卡片（2026-12-22 加第 9 張「服務水準目標」）。

原則：
- 只讀：只查記憶體與資料庫；整段在 data_fetcher.no_network() 下執行（休市表快取未命中也不連外，
  退回靜態清單），不建表、不回填、不觸發補抓或告警。
- 低耦合：資料表查詢都交給擁有該表的模組（shadow.ops_stats、members.login_fail_count、
  state_store.ops_db_stats、jobrun.status(ensure=False)）；app 只提供程序內狀態（ctx）。
  這裡只負責「判斷狀態＋呈現文字」。
- 每張卡片各自 try，一張讀不到不影響其他張；讀不到就標 unk（讀不到），缺值顯示「—」，不猜狀態。
- 尚未接上的功能照實標 part（部分接上）或 na（尚未接上），並寫出還缺什麼。
- 20 秒內重複刷新共用同一份結果；同時多個刷新只算一次（其他請求等結果，不各自查資料庫）。
- 只給站主（路由掛 owner_required + admin_required，且 /api/admin/ 在會員登入牆的站主清單內）。

狀態：ok 正常／warn 注意／fail 異常／part 部分接上／na 尚未接上／unk 讀不到。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TZ_TPE = timezone(timedelta(hours=8))
STATE_P95_WARN_MS = 3000          # 首頁資料（/api/state）最近 p95 超過 3 秒＝注意
DB_PING_WARN_MS = 500             # 資料庫往返超過 0.5 秒＝注意
LOGIN_FAIL_WARN_24H = 20          # 會員登入失敗 24 小時內 20 次以上＝注意（可能有人亂試）
GAP_MIN_PACKS = 20                 # 2026-12-24 第二批：個股研究缺漏率至少這麼多次查詢才換算比例、參與燈號
GAP_RATE_WARN_PCT = 20.0          # 個股研究資料缺漏比例超過兩成＝注意
MODEL_WINDOW_DAYS = 30
CACHE_TTL_SEC = 20
BACKUP_VERIFY_KEY = "ops_backup_verify_last"

_HB_PROBLEM_ZH = {
    "scheduler_stale": "排程器心跳停了",
    "health_fail": "最近一次健檢異常",
    "finalize_missing": "今天 08:20 正式定案（含 08:55 備援）沒完成",
}
_JOB_STATE_ZH = {"done": "完成", "zero": "完成（0 筆）", "running": "執行中", "late": "逾時未完成",
                 "missing": "沒有執行", "pending": "還沒到時間", "not_applicable": "休市不需執行",
                 "failed": "嘗試失敗", "blocked": "被擋下", "skipped": "略過"}
_LLM_ZH = {"gemini": "Gemini", "anthropic": "Claude", "groq": "Groq"}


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


def _shadow_stats(ctx: Dict) -> Dict:
    """影子統計兩張卡片共用，一次 build 只查一次。"""
    if "_shadow" not in ctx:
        import shadow
        since = (datetime.now(TZ_TPE) - timedelta(days=MODEL_WINDOW_DAYS)).strftime("%Y-%m-%d")
        try:
            ctx["_shadow"] = shadow.ops_stats(since)
        except Exception as e:
            ctx["_shadow"] = e                      # 失敗也記下，另一張卡片不再重查
    if isinstance(ctx["_shadow"], Exception):
        raise ctx["_shadow"]
    return ctx["_shadow"]


def _freshness_status(ctx: Dict) -> Dict:
    """資料新鮮度兩張卡片共用（資料品質、部署管理的資料版本），一次 build 只算一次。"""
    if "_fresh" not in ctx:
        import freshness
        try:
            ctx["_fresh"] = freshness.status()
        except Exception as e:
            ctx["_fresh"] = e
    if isinstance(ctx["_fresh"], Exception):
        raise ctx["_fresh"]
    return ctx["_fresh"]


# ───────── 版本首次上線時間（12/21 外部審查 R07） ─────────
DEPLOY_SEEN_PREFIX = "deploy_seen:"


def deploy_seen_key(commit: str) -> str:
    return f"{DEPLOY_SEEN_PREFIX}{commit}"


def record_deploy_seen(commit: Optional[str], now: Optional[float] = None) -> Optional[bool]:
    """開機時呼叫一次（app.py 啟動段）：meta `deploy_seen:<commit>`＝這一版第一次開機的時間。已有就不覆寫
    （重啟、同版本多個實例都以最先寫入者為準）。這是本模組唯一的寫入，維運中心讀取路徑不會呼叫。
    commit 取不到（本機、測試）就不寫，回 None——不拿空字串或猜的版本當鍵。回傳是否執行成功。"""
    if not commit:
        return None
    try:
        from state_store import store
        t = float(now if now is not None else time.time())
        return bool(store.set_meta_if_absent(deploy_seen_key(commit), {
            "at": t, "at_tpe": datetime.fromtimestamp(t, tz=TZ_TPE).strftime("%Y-%m-%d %H:%M:%S")}))
    except Exception as e:
        logger.warning(f"record_deploy_seen: {type(e).__name__}")
        return False


def _deploy_first_seen(commit: Optional[str]) -> Optional[str]:
    """這一版首次上線（台北時間）。沒有 commit → None（顯示「—」）；查無紀錄 → 「沒有紀錄」；資料庫讀不到 → 「讀不到」。"""
    if not commit:
        return None
    from state_store import store
    st, v = store.read_meta(deploy_seen_key(commit))
    if st == "error":
        return "無法讀取"
    if st != "ok" or not isinstance(v, dict) or not v.get("at"):
        return "沒有紀錄（這一版開機時沒寫入）"
    try:
        return datetime.fromtimestamp(float(v["at"]), tz=TZ_TPE).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "無法讀取"


def _backup_result(last: Dict) -> Optional[str]:
    """相容舊格式（{ok, match}，2026-12-04 第一版）。"""
    if last.get("result"):
        return last["result"]
    if "ok" in last:
        return "error" if not last.get("ok") else ("ok" if last.get("match") else "mismatch")
    return None


def backup_record(res: Dict, at: float) -> Dict:
    """把 shadow.verify_backup() 的結果轉成要記下的摘要。result：ok 一致／mismatch 筆數不一致／error 驗證過程出錯。"""
    if not res.get("ok"):
        result = "error"
    else:
        result = "ok" if res.get("match") else "mismatch"
    return {"at": at, "result": result, "rows_db": res.get("rows_db"), "rows_csv": res.get("rows_csv"),
            "rows_restored": res.get("rows_restored")}


def _hb_auth_text(a) -> Optional[str]:
    """2026-12-06 OD-1205-11：站外監測（/api/public/heartbeat）帶金鑰的方式。建議改用標頭；網址參數仍相容。"""
    if not isinstance(a, dict):
        return None
    if not a.get("token_set"):
        return "未設定 HEARTBEAT_TOKEN（站外監測只看得到 200／503）"
    when = _tpe(a.get("at"))
    if a.get("via") == "header":
        return f"最近一次用標頭 X-Heartbeat-Token（{when}）"
    if a.get("via") == "bearer":
        return f"最近一次用標頭 Authorization: Bearer（{when}）"
    if a.get("via") == "query":
        return (f"最近一次用網址參數 ?key=（{when}）：仍可用，但金鑰會留在存取紀錄，"
                "建議把站外監測改成帶標頭 X-Heartbeat-Token")
    return "本次部署後尚未收到帶金鑰的站外監測；建議用標頭 X-Heartbeat-Token（網址參數 ?key= 仍相容）"


# ───────── 1. 正式網站 ─────────
def card_site(c: Dict, ctx: Dict) -> None:
    hb = ctx.get("heartbeat")
    p95 = ctx.get("state_p95_ms")
    probs = list((hb or {}).get("problems") or [])
    rerr = list((hb or {}).get("read_errors") or [])
    if hb is None:
        _fact(c, "站內心跳檢查", None)
    else:
        _fact(c, "站內心跳檢查", "需要處理" if probs else ("判斷依據不完整" if rerr else "正常"))
    _fact(c, "首頁資料回應（最近 p95）", f"{p95} ms" if p95 is not None else None)
    _fact(c, "首頁資料慢請求", f"{ctx.get('state_slow', 0)}／{ctx.get('state_n', 0)} 次")
    _fact(c, "排程器心跳", f"{hb['scheduler_tick_min_ago']} 分鐘前"
          if hb and hb.get("scheduler_tick_min_ago") is not None else None)
    _fact(c, "AI 報告供應商", _llm_chain())
    _fact(c, "站外監測金鑰", _hb_auth_text(ctx.get("hb_auth")))
    cal = (hb or {}).get("calendar_source")       # 心跳判斷交易日時實際用的日曆
    _fact(c, "交易日曆", {"official": "證交所官方休市表", "static": "內建假日清單（官方休市表未載入）"}.get(cal))
    if hb is None or rerr:
        c["state"] = "unk"
        c["note"] = "心跳資料無法讀取（資料庫），無法判斷排程與定案狀態"
    elif probs:
        c["state"] = "fail"
        c["note"] = "；".join(_HB_PROBLEM_ZH.get(p, p) for p in probs)
        if cal == "static" and "finalize_missing" in probs:
            c["note"] += "（目前用內建假日清單判斷交易日；若今天是臨時休市，這項可能誤報）"
    elif p95 is not None and p95 > STATE_P95_WARN_MS:
        c["state"] = "warn"
        c["note"] = f"首頁資料最近 p95 超過 {STATE_P95_WARN_MS // 1000} 秒"
    else:
        c["state"] = "ok"


# ───────── 2. 量化研究（排程與影子佇列） ─────────
def card_research(c: Dict, ctx: Dict) -> None:
    import jobrun
    st = jobrun.status(ensure=False)
    if not st.get("db_ok", True):
        _fact(c, "今天關鍵排程", None)
        c["state"] = "unk"
        c["note"] = "排程紀錄無法讀取（資料庫）"
    else:
        jobs = st.get("jobs") or []
        bad = [j for j in jobs if j.get("state") in ("late", "missing")]
        soft = [j for j in jobs if j.get("state") in ("failed", "blocked")]
        done = sum(1 for j in jobs if j.get("state") in ("done", "zero"))
        applicable = sum(1 for j in jobs if j.get("state") != "not_applicable")
        if st.get("trading_day") is None:
            _fact(c, "今天關鍵排程", f"完成 {done}／{len(jobs)}（交易日判斷不明）")
        else:
            _fact(c, "今天關鍵排程", f"完成 {done}／{applicable}" if applicable else "休市，不需執行")
        if bad or soft:
            _fact(c, "需要注意", "；".join(f"{j.get('label')}：{_JOB_STATE_ZH.get(j.get('state'), j.get('state'))}"
                                       for j in (bad + soft)[:4]))
        if bad:
            c["state"] = "fail"
            c["note"] = "有關鍵排程逾時或沒執行；原因見 log 與 /api/admin/jobs，確認後再用系統工具的對應按鈕補跑"
        elif soft:
            c["state"] = "warn"
            c["note"] = "有排程在截止前嘗試失敗或被擋下，截止前可能還會重試"
        elif st.get("trading_day") is None:
            c["state"] = "warn"
            c["note"] = "今天是否為交易日判斷不明，排程完成數僅供參考"
        else:
            c["state"] = "ok"
    try:
        s = _shadow_stats(ctx)
        _fact(c, "影子追蹤待結算", f"{s['pending_n']} 筆" + (f"（最舊 {s['pending_oldest']}）" if s.get("pending_oldest") else ""))
    except Exception as e:
        logger.warning(f"ops_center research shadow: {e}")
        _fact(c, "影子追蹤待結算", None)


# ───────── 3. 資料庫 ─────────
def card_db(c: Dict, ctx: Dict) -> None:
    from state_store import store
    d = store.ops_db_stats()
    _fact(c, "類型", "Postgres" if d["backend"] == "postgres" else "SQLite（本機）")
    _fact(c, "往返時間", f"{d['ping_ms']} ms")
    _fact(c, "已用容量", f"{d['size_bytes'] / 1024 / 1024:.0f} MB" if d.get("size_bytes") else None)
    _fact(c, "目前連線數", d.get("connections"))
    st, last = store.read_meta(BACKUP_VERIFY_KEY)
    last = last if st == "ok" and isinstance(last, dict) else {}
    res = _backup_result(last)
    if st == "error":
        _fact(c, "最近還原驗證", None)
    elif not last.get("at"):
        _fact(c, "最近還原驗證", "尚未執行")
    else:
        zh = {"ok": "筆數一致", "mismatch": f"筆數不一致（資料庫 {last.get('rows_db')}／還原 {last.get('rows_restored')}）",
              "error": "驗證過程出錯"}.get(res, "—")
        _fact(c, "最近還原驗證", f"{_tpe(last.get('at'))}　{zh}")
    if res == "mismatch":
        c["state"] = "fail"
        c["note"] = "最近一次備份還原驗證筆數不一致；若驗證時剛好有掃描寫入，重跑一次確認"
    elif res == "error":
        c["state"] = "warn"
        c["note"] = "最近一次備份還原驗證出錯，請看 log 後重跑"
    elif st == "error":
        c["state"] = "warn"
        c["note"] = "備份還原驗證紀錄無法讀取"
    elif d["ping_ms"] > DB_PING_WARN_MS:
        c["state"] = "warn"
        c["note"] = f"資料庫往返超過 {DB_PING_WARN_MS} ms"
    else:
        c["state"] = "ok"
        c["note"] = "還原驗證按下方「備份還原驗證」執行，目前只涵蓋影子追蹤資料；會員資料表的備份驗證排在第二階段"


# ───────── 4. 資安中心 ─────────
# 2026-12-24 第一批：拆成兩欄判斷——「近期異常」（登入失敗、鎖定）與「必要控制」（是否啟用／能否在站內驗證）。
# 近期沒有異常不代表控制都啟用：必要控制有任何一項未啟用或無法驗證時，卡片不顯示「正常」。
def _vuln_control() -> Dict:
    """12/27：套件弱點改讀每日比對結果（vuln_watch），原本只能顯示「站內無法確認」。"""
    try:
        import vuln_watch
        return vuln_watch.control()
    except Exception as e:
        logger.warning(f"ops_center vuln_watch: {type(e).__name__}")
        return {"key": "ci_scan", "name": "套件弱點每日比對", "status": "unverified", "how": "無法讀取比對結果"}


def security_controls() -> List[Dict]:
    """必要控制清單：status＝on（已啟用且站內可確認）／off（站內可確認未啟用）／unverified（站內無法確認）。"""
    import admin_auth
    fs = admin_auth.fail_summary()
    return [
        {"key": "admin_pw", "name": "後台第二層密碼（ADMIN_AUTH_REQUIRED）",
         "status": "on" if fs.get("enabled") else "off",
         "how": "在 Render 環境變數把 ADMIN_AUTH_REQUIRED 設成 1，並設好管理密碼變數（至少 8 碼；變數名稱見 docs/ops/TRADING_SECURITY_SETUP.md）"},
        {"key": "google_2sv", "name": "站主 Google 帳號兩步驟驗證", "status": "unverified",
         "how": "站內無法讀取 Google 帳號設定；請在 Google 帳戶「安全性」確認已開啟"},
        _vuln_control(),
        {"key": "secret_scan", "name": "機密外洩掃描", "status": "unverified",
         "how": "CI 每次 PR 自動跑（gitleaks），結果看 GitHub 的檢查頁"},
    ]


def card_security(c: Dict, ctx: Dict) -> None:
    import admin_auth
    import members
    fs = admin_auth.fail_summary()
    # ① 近期異常
    if fs.get("enabled"):
        _fact(c, f"站主密碼登入失敗（{fs['window_min']} 分鐘內）", f"{fs['recent']} 次")
        _fact(c, "個別鎖定的來源", f"{fs['locked']} 個")
        if fs.get("global_locked"):
            _fact(c, "全域鎖定", "是（失敗次數過多，暫停所有密碼登入）")
    n_fail = None
    try:
        n_fail = members.login_fail_count(24)
    except Exception as e:
        logger.warning(f"ops_center security login_events: {e}")
    _fact(c, "會員登入失敗（24 小時）", f"{n_fail} 次" if n_fail is not None else None)
    anomaly = bool(fs.get("global_locked") or fs.get("locked") or (n_fail is not None and n_fail >= LOGIN_FAIL_WARN_24H))
    if anomaly:
        c["anomaly"] = "warn"
    elif n_fail is None:
        c["anomaly"] = "unk"
    else:
        c["anomaly"] = "none"
    _fact(c, "近期異常", {"warn": "有（見上方）", "unk": "會員登入紀錄無法讀取，無法確認", "none": "近期沒有異常"}[c["anomaly"]])
    # ② 必要控制
    ctrls = security_controls()
    c["controls"] = ctrls
    st_zh = {"on": "已啟用", "off": "未啟用", "unverified": "站內無法確認"}
    for x in ctrls:
        _fact(c, x["name"], x.get("zh") or st_zh.get(x["status"], "—"))
    off = [x for x in ctrls if x["status"] == "off"]
    unv = [x for x in ctrls if x["status"] == "unverified"]
    c["controls_ok"] = not off and not unv
    _fact(c, "必要控制", "全部已啟用且已確認" if c["controls_ok"] else
          f"{len(ctrls) - len(off) - len(unv)}／{len(ctrls)} 項已確認啟用")
    notes = []
    if anomaly:
        notes.append("有來源被鎖定或登入失敗偏多；詳細原因見「會員」頁的登入紀錄")
    elif n_fail is None:
        notes.append("會員登入紀錄無法讀取")
    if off:
        notes.append("；".join(f"{x.get('zh') or '未啟用'}：{x['name']}（{x['how']}）" for x in off))
    if unv:
        notes.append("站內無法確認：" + "、".join(x["name"] for x in unv) + "，需要你自己確認")
    if anomaly or off:
        c["state"] = "warn"
    elif n_fail is None:
        c["state"] = "unk"
    elif unv:
        c["state"] = "part"
    else:
        c["state"] = "ok"
    c["note"] = "。".join(notes) if notes else "近期沒有異常，必要控制都已啟用並確認"


# ───────── 5. 模型監控 ─────────
def card_model(c: Dict, ctx: Dict) -> None:
    s = _shadow_stats(ctx)
    _fact(c, f"近 {MODEL_WINDOW_DAYS} 天訊號中已結算", f"{s['closed_n']} 筆")
    _fact(c, "平均 R（研究口徑）",
          f"{s['research_avg_r']:+.2f}（{s['research_n']} 筆）" if s.get("research_n") and s.get("research_avg_r") is not None else None)
    _fact(c, "平均 R（正式策略分批口徑）",
          f"{s['champion_avg_r']:+.2f}（{s['champion_n']} 筆）" if s.get("champion_n") and s.get("champion_avg_r") is not None else None)
    # 2026-12-24 站主核准 ③：市場狀態研究分類（只展示，不影響訊號）
    try:
        import regime_research
        rr = regime_research.latest()
    except Exception as e:
        logger.warning(f"ops_center model regime_research: {type(e).__name__}")
        rr = None
    if rr and rr.get("ok"):
        cur = rr.get("current") or {}
        hv = cur.get("high_vol")
        _fact(c, "市場狀態研究分類（不影響訊號）",
              f"{rr.get('current_label')}（資料日 {rr.get('data_date')}；廣度 "
              f"{'—' if cur.get('breadth') is None else str(cur.get('breadth')) + '%'}；高波動 "
              f"{'是' if hv else ('否' if hv is False else '—')}）")
        parts = []
        for k in ("bull", "bear", "range"):
            e = (rr.get("classes") or {}).get(k) or {}
            f20 = e.get("fwd20_avg_pct")
            parts.append(f"{e.get('label', k)} {e.get('valid_days', 0)} 天"
                         + (f"、未來 20 日平均 {f20:+.2f}%" if f20 is not None else "")
                         + ("（少於 60 天，只展示）" if e.get("display_only") else ""))
        _fact(c, "研究分類各類樣本", "；".join(parts) + f"；轉換 {rr.get('transitions', 0)} 次")
    else:
        _fact(c, "市場狀態研究分類（不影響訊號）", "尚未計算（交易日 19:10 計算）" if rr is None else rr.get("reason"))
    c["state"] = "part"
    c["note"] = "以訊號日計算；只顯示數字，還沒有自動警報。漂移與績效警報的門檻屬於策略判斷，會先提案請你核准"


# ───────── 6. 資料品質 ─────────
def card_data(c: Dict, ctx: Dict) -> None:
    import source_health
    import official_pack
    fr = _freshness_status(ctx)
    items = fr.get("items", [])
    late = [i for i in items if i.get("status") == "late"]
    unknown = [i for i in items if i.get("status") == "unknown"]
    # 12/20 D01：日期本身有問題（未來日期、格式不合法）另列，不算進「已更新」
    abnormal = [i for i in items if i.get("status") == "abnormal"]
    cal_unsure = fr.get("calendar") == "uncertain"
    ok_n = len(items) - len(late) - len(unknown) - len(abnormal)
    _fact(c, "資料時效", f"已更新 {ok_n}、落後 {len(late)}、未知 {len(unknown)}"
                         + (f"、日期異常 {len(abnormal)}" if abnormal else ""))
    if cal_unsure:
        _fact(c, "交易日曆", "暫時無法確認（官方休市表或颱風休市紀錄無法讀取），各資料應有日期顯示未知")
    if late:
        _fact(c, "落後", "、".join(f"{i.get('name')}（{i.get('date')}，應為 {i.get('expected')}）" for i in late[:4]))
    if abnormal:
        _fact(c, "日期異常", "、".join(f"{i.get('name')}（{i.get('date')}：{i.get('detail_text') or '日期有誤'}）"
                                       for i in abnormal[:4]))
    if unknown and not cal_unsure:
        _fact(c, "未知（尚未載入）", "、".join(str(i.get("name")) for i in unknown[:4]))
    sh = source_health.snapshot()
    srcs = sh.get("sources") or []
    cnt = sh.get("counts") or {}
    kd = source_health.classify_down(sh) if srcs else {"crit": [], "off": [], "opt": [], "bak": []}
    down = [r.get("name") or r.get("host") for r in kd["crit"]]
    minor = [r.get("name") or r.get("host") for r in kd["opt"] + kd["off"] + kd["bak"] + kd.get("sec", [])]
    if srcs:
        _fact(c, "外部來源", f"正常 {cnt.get('ok', 0)}、注意 {cnt.get('warn', 0) + cnt.get('limited', 0)}、"
                             f"中斷 {cnt.get('down', 0)}、未知 {cnt.get('unknown', 0)}")
    else:
        _fact(c, "外部來源", "重啟後尚無連線紀錄")
    if down:
        _fact(c, "中斷的來源", "、".join(str(x) for x in down[:4]))
    if minor:
        _fact(c, "中斷但不影響資料", "、".join(str(x) for x in minor[:4]))
    import price_alerts
    _fact(c, "到價檢查", price_alerts.status_text())
    gp = official_pack.stats(86400)
    # 2026-12-24 第二批：樣本太少時只列「x／n 次」，不顯示百分比、不參與燈號（單次成功不代表全市場完整）
    n_packs = int(gp.get("packs") or 0)
    gap_judged = gp.get("missing_rate") is not None and n_packs >= GAP_MIN_PACKS
    if gp.get("missing_rate") is None:
        gap_txt = "24 小時內尚無查詢"
    elif gap_judged:
        gap_txt = f"{gp['missing_rate']}%（最近 {n_packs} 次查詢中 {gp['packs_with_missing']} 次，最多記 300 次）"
    else:
        gap_txt = (f"{gp['packs_with_missing']}／{n_packs} 次查詢有缺漏"
                   f"（樣本少於 {GAP_MIN_PACKS} 次，不換算比例、不判斷）")
    _fact(c, "個股研究資料缺漏", gap_txt)
    gap_warn = gap_judged and (gp.get("missing_rate") or 0) > GAP_RATE_WARN_PCT
    # 可否使用（2026-12-24 第二批）：日期、來源、缺漏分開看之後的結論，列出受影響項目，不用「已更新」概括
    blockers = [f"{i.get('name')}落後" for i in late[:3]] + [f"{i.get('name')}日期異常" for i in abnormal[:3]] + \
        [f"{x} 中斷" for x in down[:3]]
    if cal_unsure:
        usable = "無法判斷（交易日曆暫時無法確認）"
    elif blockers:
        usable = "部分受影響：" + "、".join(str(b) for b in blockers)
    elif unknown:
        usable = "部分未知：" + "、".join(str(i.get("name")) for i in unknown[:3]) + " 日期尚未載入"
    else:
        usable = "可以使用（各資料已到應有日期、關鍵來源未中斷）"
    _fact(c, "可否使用", usable)
    # 優先順序：已知中斷 > 證據不足 > 落後／不穩／部分未知 > 正常
    if down:
        c["state"] = "fail"
        c["note"] = "有外部來源中斷；備援來源是否已接手，見「抓取」分頁的來源列表"
    elif cal_unsure:
        c["state"] = "unk"
        c["note"] = "交易日曆暫時無法確認，無法判斷各資料是否已更新到應有日期（不會當成交易日硬判）"
    elif (items and len(unknown) * 2 >= len(items)) or not srcs:
        c["state"] = "unk"
        c["note"] = ("多數資料日期尚未載入" if items and len(unknown) * 2 >= len(items) else "還沒有外部來源連線紀錄") + \
            "（通常是剛重啟），稍後再看"
    elif abnormal:
        c["state"] = "warn"
        c["note"] = "有資料的日期不合理（超過今天或格式不對），已排程重抓；畫面不會把它當成最新資料"
    elif late or unknown or cnt.get("warn") or cnt.get("limited") or gap_warn:
        c["state"] = "warn"
        shaky = [str(r.get("name") or r.get("host")) for r in srcs if r.get("state") in ("warn", "limited")]
        c["note"] = "；".join(x for x in (
            f"還沒到應有日期：{'、'.join(str(i.get('name')) for i in late[:3])}（系統會繼續抓，超過公布時間 90 分鐘才另外通知）" if late else "",
            f"剛重啟、日期還沒載入：{'、'.join(str(i.get('name')) for i in unknown[:3])}（幾分鐘內會補上）" if unknown else "",
            f"最近連線不穩：{'、'.join(shaky[:3])}{f'等 {len(shaky)} 個來源' if len(shaky) > 3 else ''}（資料都已到應有日期就不影響使用）" if shaky else "",
            "個股研究資料缺漏比例偏高" if gap_warn else "") if x) or "有來源需要留意，見下方細節"
    elif minor:
        c["state"] = "warn"
        c["note"] = ("有非關鍵來源中斷（AI 報告會自動改用其他供應商或規則式；盤中報價只在交易時段使用；"
                     "備用主機在主站正常時不影響資料），訊號與資料不受影響")
    else:
        c["state"] = "ok"


# ───────── 7. 自動化測試 ─────────
def card_tests(c: Dict, ctx: Dict) -> None:
    _fact(c, "每次 PR", "自動跑全套測試")
    _fact(c, "在這裡顯示結果", "尚未接上")
    c["state"] = "na"
    c["note"] = "第二階段：需要你在 Render 設定一把唯讀的 GitHub token，這裡才能讀到最近一次 CI 結果"


# ───────── 8. 部署管理 ─────────
def card_deploy(c: Dict, ctx: Dict) -> None:
    _fact(c, "目前版本（commit）", ctx.get("commit"))
    _fact(c, "策略設定版本", ctx.get("config_version"))
    _fact(c, "本次啟動", f"{_tpe(ctx.get('proc_start'))}（已運行 {_hours(ctx.get('uptime_s'))}）" if ctx.get("proc_start") else None)
    # 12/21 R07：這一版第一次開機的時間（重啟不會改）與目前的資料版本（各資料集的資料日期）
    try:
        first = _deploy_first_seen(ctx.get("commit"))
    except Exception as e:
        logger.warning(f"ops_center deploy_seen: {type(e).__name__}")
        first = "無法讀取"
    _fact(c, "此版首次上線", first)
    try:
        dv = _freshness_status(ctx).get("version")
    except Exception as e:
        logger.warning(f"ops_center data_version: {type(e).__name__}")
        dv = "無法讀取"
    _fact(c, "資料版本", dv)
    c["state"] = "part"
    c["note"] = ("回滾：GitHub 對該次合併按 Revert，Render 會自動重新部署。"
                 "部署紀錄與一鍵回滾需要 Render API 金鑰（第二階段，由你在 Render 設定）")


# ───────── 9. 服務水準目標（2026-12-22 站主核准，決策項 8；定義與量法限制見 docs/ops/SLO.md） ─────────
# 每項回傳同一格式：目標、目前值、期間、樣本數、狀態（met 達成／missed 未達成／insufficient 資料不足／unavailable 讀不到）。
# 資料不足一律不判為達成；讀不到值為 None、畫面顯示「—」並寫出原因，不補假值。
SLO_FINAL_TARGET_PCT = 99.0       # ① 08:20 正式訊號定案成功率
SLO_FINAL_WINDOW = 30             #    近 30 個交易日
SLO_FINAL_MIN_DAYS = 20           #    至少 20 個交易日的紀錄才判定達成
SLO_FINAL_LOOKBACK_DAYS = 75      #    往回找交易日的日曆天上限（過年長假也夠湊滿 30 個交易日）
SLO_API_TARGET_MS = 3000          # ② 首頁主要 API p95
SLO_API_VALID_PCT = 95.0          #    12/26 S16：有效回應率下限（只看延遲時，全部 5xx 或全部舊資料也會「達標」）
SLO_API_MIN_N = 100               #    首頁 API 合計至少 100 次請求才判定達成
SLO_API_ROUTE_MIN_N = 20          #    單一路由至少 20 次才拿它的 p95 判定（太少的 p95 不可靠）
SLO_PUSH_TARGET_PCT = 98.0        # ③ 推播平台接受率
SLO_PUSH_DAYS = 30                #    近 30 天（日曆天，含今天）
SLO_PUSH_MIN_N = 30               #    分母（已到終局的推播）至少 30 則才判定
# 首頁（總覽）一開就打的 API（路由模板）：42-today-history.js 開頁 fetchState()（39-learning-positions.js 的 /api/state，
# 每 30 秒刷新）；41-overview.js 的 v9Pulse()（/api/market、/api/market/breadth、/api/taifex、/api/market/turnover、
# /api/index/history）。不含會員自選股（因人而異）與盤中即時報價（只在盤中、依賴 MIS）。
HOME_API_ROUTES = ("/api/state", "/api/market", "/api/market/breadth", "/api/taifex", "/api/market/turnover",
                   "/api/index/history")
_SLO_STATUS_ZH = {"met": "達成", "missed": "未達成", "insufficient": "資料不足", "unavailable": "無法讀取"}


def _ratio_meets(num: int, den: int, target_pct: float) -> bool:
    """2026-12-24 第一批：達標判定用整數比較（100×分子 ≥ 目標×分母），不先捨入成百分比再比。
    例：48／49＝97.959% 先捨入成 98.0 會誤判達到 98%；這裡判為未達。"""
    if not den:
        return False
    return 100 * int(num) * 1000 >= int(round(float(target_pct) * 1000)) * int(den)


def _pct_floor(num: int, den: int) -> float:
    """顯示用百分比：取到小數一位、無條件捨去（顯示值不會比實際高，不會出現「98.0% 卻未達成」以外的反向誤導）。"""
    return (int(num) * 1000 // int(den)) / 10 if den else None


def _on_time(t, ds: str, due: str) -> bool:
    """首次成功時間是否在當天（台北時間）due 之前，精確到秒：due＝"08:58" 表示 08:57:59 準時、08:58:00 不準時。
    （12/22 版只比到分鐘，08:58:59 也算準時，與 docs/ops/SLO.md「08:58 前」不一致。）"""
    try:
        dt = datetime.fromisoformat(str(t))
        if dt.tzinfo is not None:
            dt = dt.astimezone(TZ_TPE)
    except Exception:
        return False
    return dt.date().isoformat() == ds and dt.strftime("%H:%M:%S") < f"{due}:00"


def _slo(key: str, name: str, target, target_text: str) -> Dict:
    return {"key": key, "name": name, "target": target, "target_text": target_text, "value": None, "value_text": "—",
            "period": "—", "n": None, "n_text": "—", "status": "unavailable", "reason": None}


def _strict_trading(d: datetime) -> bool:
    """嚴格交易日判斷：休市表與颱風紀錄都無法確定時丟出例外（不當成交易日硬算）。"""
    import freshness
    return bool(freshness.is_trading_day(d, freshness._holiday_strict))


def slo_final(now: Optional[datetime] = None, history_fn: Optional[Callable] = None,
              trading_fn: Optional[Callable] = None) -> Dict:
    """① 08:20 正式訊號定案成功率：近 30 個交易日中，job_runs 的 final 在當天 08:58（含 08:55 備援）前成功
    （ok 或合法零訊號 zero）的比例。沒有紀錄、失敗、被擋、晚於 08:58 才成功都算未成功。
    紀錄開始以前的日子不算（不是失敗，是沒有量）；交易日判斷不明的日子不算，另列天數。
    first_ok_at 是 12/21 才加的欄位：更早的成功列沒有首次成功時間，只看結果，另列天數。"""
    import jobrun
    due = jobrun.EXPECTED["final"][1]
    r = _slo("final", "08:20 正式訊號定案成功率", SLO_FINAL_TARGET_PCT,
             f"≥ {SLO_FINAL_TARGET_PCT:g}%，近 {SLO_FINAL_WINDOW} 個交易日、{due} 前完成")
    now = now or datetime.now(TZ_TPE)
    today = now.date()
    since = (today - timedelta(days=SLO_FINAL_LOOKBACK_DAYS)).isoformat()
    try:
        h = (history_fn or (lambda s, u: jobrun.history("final", s, u, ensure=False)))(since, today.isoformat())
    except Exception as e:
        logger.warning(f"ops_center slo_final: {type(e).__name__}")
        r["reason"] = "排程紀錄無法讀取（資料庫）"
        return r
    rows, first = h.get("rows") or {}, h.get("first_date")
    if not first:
        r["status"], r["n"], r["n_text"] = "insufficient", 0, "0 個交易日"
        r["reason"] = "還沒有任何排程紀錄"
        return r
    trading_fn = trading_fn or _strict_trading
    days, unsure = [], 0
    d = today if now.strftime("%H:%M") >= due else today - timedelta(days=1)
    for _ in range(SLO_FINAL_LOOKBACK_DAYS + 1):
        if len(days) >= SLO_FINAL_WINDOW or d.isoformat() < first:
            break
        try:
            if trading_fn(datetime(d.year, d.month, d.day, 12, 0, tzinfo=TZ_TPE)):
                days.append(d.isoformat())
        except Exception:
            unsure += 1
        d -= timedelta(days=1)
    ok, no_time, failed = 0, 0, []
    for ds in days:
        row = rows.get(ds) or {}
        t = row.get("first_ok_at")
        good = row.get("result") in ("ok", "zero")
        if good and t:
            good = _on_time(t, ds, due)
        elif good:
            no_time += 1                    # 結果成功、準時未知（12/21 加欄前的舊紀錄）
        if good:
            ok += 1
        else:
            failed.append(ds)
    n = len(days)
    r["n"] = n
    r["n_text"] = f"{n} 個交易日" + (f"（另 {unsure} 天交易日判斷不明，不計）" if unsure else "") + \
        (f"（其中 {no_time} 天結果成功、準時未知：舊紀錄沒有首次成功時間）" if no_time else "")
    r["first_date"] = first
    r["unknown_time_days"] = no_time
    if not n:
        r["status"] = "insufficient"
        r["reason"] = f"定案紀錄自 {first} 起，期間內還沒有交易日"
        return r
    r["value"] = _pct_floor(ok, n)
    strict_ok = ok - no_time                # 嚴格口徑：準時未知的日子不算成功
    r["strict_value"] = _pct_floor(strict_ok, n)
    r["value_text"] = f"{r['value']:g}%（{ok}／{n}）" + \
        (f"；嚴格口徑 {r['strict_value']:g}%（{strict_ok}／{n}，準時未知不算）" if no_time else "") + \
        (f"；未成功：{'、'.join(failed[:3])}" if failed else "")
    r["period"] = f"{days[-1]}～{days[0]}"
    # 剩下的交易日全部成功最多能到多少（整數比較，不先捨入）
    can_reach = _ratio_meets(ok + SLO_FINAL_WINDOW - n, SLO_FINAL_WINDOW, SLO_FINAL_TARGET_PCT)
    if n >= SLO_FINAL_MIN_DAYS:
        if not _ratio_meets(ok, n, SLO_FINAL_TARGET_PCT):
            r["status"] = "missed"
        elif no_time and not _ratio_meets(strict_ok, n, SLO_FINAL_TARGET_PCT):
            r["status"] = "insufficient"
            r["reason"] = (f"現行口徑達標，但其中 {no_time} 天是舊紀錄、準時未知；"
                           "這些日子滾出 30 個交易日視窗後才能判定達成")
        else:
            r["status"] = "met"
    elif not can_reach:
        r["status"] = "missed"
        r["reason"] = f"樣本 {n} 個交易日，但已有未成功的日子，湊滿 {SLO_FINAL_WINDOW} 個交易日也達不到目標"
    else:
        r["status"] = "insufficient"
        r["reason"] = f"定案紀錄自 {first} 起才有，目前只有 {n} 個交易日（至少 {SLO_FINAL_MIN_DAYS} 個才判定）"
    return r


SLO_API_DAYS = 30                 #    2026-12-24 第一批：近 30 天跨部署累計


def _valid_rates(status: Optional[Dict]) -> Optional[Dict]:
    """12/26 S16：一支 API 的有效回應率。分母＝2xx＋沿用舊資料＋暫時沒有資料（503）＋5xx；4xx（未登入等）不算。
    沒有分類紀錄回 None（不猜）。"""
    s = status or {}
    ok, stale = int(s.get("2xx") or 0), int(s.get("2xx_stale") or 0)
    bad = int(s.get("5xx") or 0) + int(s.get("503_load_pending") or 0)
    den = ok + stale + bad
    return {"den": den, "ok": ok, "stale": stale, "bad": bad} if den else None


def slo_home_api(perf: Optional[Dict] = None) -> Dict:
    """② 首頁主要 API 伺服器端 p95。2026-12-24 第一批起讀 mem_watch.perf_history()：近 30 天、跨部署相加
    （原本只有本次啟動後，重新部署就歸零）；資料庫讀不到時退回本次啟動後的統計並在期間欄註明。
    判定：任一支樣本足夠（≥20 次）且 p95 超過 3 秒＝未達成；六支都樣本足夠且都不超過、合計 ≥100 次＝達成；其餘資料不足。"""
    r = _slo("home_api", "首頁主要 API p95", SLO_API_TARGET_MS, f"≤ {SLO_API_TARGET_MS / 1000:g} 秒且有效回應率 ≥ {SLO_API_VALID_PCT:g}%，每支首頁 API 各自計算")
    period = None
    try:
        if perf is None:
            import mem_watch
            try:
                perf = mem_watch.perf_history(SLO_API_DAYS)
                period = f"近 {SLO_API_DAYS} 天，跨部署累計（{perf.get('since') or '—'} 起，{perf.get('n_days') or 0} 天有紀錄）"
            except Exception as e:
                logger.warning(f"ops_center slo_home_api history: {type(e).__name__}")
                perf = mem_watch.perf_snapshot()
                period = f"{perf.get('since') or '—'} 起（跨部署紀錄無法讀取，只有本次啟動後）"
    except Exception as e:
        logger.warning(f"ops_center slo_home_api: {type(e).__name__}")
        r["reason"] = "延遲統計無法讀取"
        return r
    routes = perf.get("routes") or {}
    r["period"] = period or f"{perf.get('since') or '—'} 起"
    seen = [(k, routes[k]) for k in HOME_API_ROUTES if (routes.get(k) or {}).get("n")]
    total = sum(int(v.get("n") or 0) for _, v in seen)
    r["n"] = total
    r["n_text"] = f"{total} 次請求（{len(seen)}／{len(HOME_API_ROUTES)} 支 API 有紀錄）"
    if not seen:
        r["status"] = "insufficient"
        r["value_text"] = "—，部署後累積中"
        r["reason"] = "本次啟動後首頁 API 還沒有請求紀錄"
        return r
    judged = [(k, v) for k, v in seen if int(v.get("n") or 0) >= SLO_API_ROUTE_MIN_N and v.get("p95_ms") is not None]
    pool = judged or [(k, v) for k, v in seen if v.get("p95_ms") is not None]
    if not pool:
        r["status"] = "insufficient"
        r["value_text"] = "—，部署後累積中"
        r["reason"] = "首頁 API 尚無法計算 p95"
        return r
    wk, wv = max(pool, key=lambda kv: kv[1]["p95_ms"])
    r["value"] = int(wv["p95_ms"])
    short = [k for k in HOME_API_ROUTES if k not in {jk for jk, _ in judged}]
    r["routes_judged"] = len(judged)
    r["routes_short"] = short
    r["value_text"] = f"最慢 {wk} p95 {r['value']} ms（{wv.get('n')} 次）；{len(judged)}／{len(HOME_API_ROUTES)} 支樣本足夠"
    # 2026-12-24 第一批：任一支樣本足夠且超標＝未達成；要判「達成」必須六支都各有 ≥20 次且都不超標
    # （12/22 版只要一支夠樣本、合計 ≥100 次就判達成，其餘五支零樣本也會顯示達成）。
    over = [(k, v) for k, v in judged if int(v["p95_ms"]) > SLO_API_TARGET_MS]
    if over:
        ok_, ov = max(over, key=lambda kv: kv[1]["p95_ms"])
        r["value"] = int(ov["p95_ms"])
        r["value_text"] = f"{ok_} p95 {r['value']} ms（{ov.get('n')} 次）超過目標；{len(judged)}／{len(HOME_API_ROUTES)} 支樣本足夠"
        r["status"] = "missed"
    elif not short and total >= SLO_API_MIN_N:
        r["status"] = "met"
    else:
        r["status"] = "insufficient"
        r["reason"] = (f"累積中：{len(judged)}／{len(HOME_API_ROUTES)} 支達 {SLO_API_ROUTE_MIN_N} 次"
                       + (f"（還不夠：{'、'.join(short)}）" if short else "")
                       + f"；合計 {total} 次（至少 {SLO_API_MIN_N} 次）")
    # ★ 2026-12-26 S16：延遲要和「回的是不是有效的新資料」一起看。任一支樣本足夠（≥20 次有分類）且有效率不到 95%＝未達成。
    rates = {k: v for k, v in ((k, _valid_rates(x.get("status"))) for k, x in seen) if v}
    if rates:
        den = sum(v["den"] for v in rates.values())
        r["valid_pct"] = _pct_floor(sum(v["ok"] for v in rates.values()), den)
        r["stale_pct"] = _pct_floor(sum(v["stale"] for v in rates.values()), den)
        r["error_pct"] = _pct_floor(sum(v["bad"] for v in rates.values()), den)
        r["value_text"] += (f"；有效回應率 {r['valid_pct']:g}%（沿用舊資料 {r['stale_pct']:g}%、"
                            f"錯誤或暫無資料 {r['error_pct']:g}%，{den} 次有分類）")
        low = [k for k, v in rates.items()
               if v["den"] >= SLO_API_ROUTE_MIN_N and not _ratio_meets(v["ok"], v["den"], SLO_API_VALID_PCT)]
        if low:
            r["status"] = "missed"
            r["reason"] = f"有效回應率低於 {SLO_API_VALID_PCT:g}%：{'、'.join(low)}（延遲再快，回的不是有效的新資料就不算達成）"
    return r


def slo_push(now: Optional[datetime] = None) -> Dict:
    """③ 推播平台接受率：投遞帳本（逐收件人）近 30 天訊號類推播，Telegram 接受 ÷（接受＋結果不明＋被拒）。
    pending／retryable／sending 還沒到終局，不算分母。"""
    import delivery
    r = _slo("push", "推播平台接受率", SLO_PUSH_TARGET_PCT, f"≥ {SLO_PUSH_TARGET_PCT:g}%，近 {SLO_PUSH_DAYS} 天訊號推播")
    now = now or datetime.now(TZ_TPE)
    until = now.date()
    since = until - timedelta(days=SLO_PUSH_DAYS - 1)
    r["period"] = f"{since.isoformat()}～{until.isoformat()}"
    try:
        s = delivery.ledger_summary(category="signal", since=since.isoformat(), until=until.isoformat(), ensure=False)
    except Exception as e:
        logger.warning(f"ops_center slo_push: {type(e).__name__}")
        r["reason"] = "投遞帳本無法讀取（資料庫）"
        return r
    den = int(s.get("denominator") or 0)
    pend = int(s.get("pending") or 0)
    late = int(s.get("overdue_pending") or 0)      # 12/26 S16：卡住的推播不能只因「不算分母」就看不見
    r["n"], r["overdue_pending"] = den, late
    r["n_text"] = f"{den} 則（逐收件人）" + (f"，另 {pend} 則還沒到終局，不計" if pend else "") + \
        (f"（其中 {late} 則已超過 30 分鐘）" if late else "")
    if not den:
        r["status"] = "insufficient"
        r["reason"] = "期間內沒有已到終局的訊號推播"
        return r
    acc = s.get("accepted")
    if acc is None:
        r["status"], r["reason"] = "unavailable", "接受數無法讀取"
        return r
    acc = int(acc)
    # 2026-12-24 第一批：判定用原始計數（100×接受 ≥ 98×分母），不用捨入後的百分比；顯示值無條件捨去到小數一位。
    rate = _pct_floor(acc, den)
    r["value"] = rate
    r["value_text"] = f"{rate:g}%（接受 {acc}／{den}）"
    if den < SLO_PUSH_MIN_N:
        r["status"] = "insufficient"
        r["reason"] = f"樣本 {den} 則（至少 {SLO_PUSH_MIN_N} 則才判定）"
    else:
        r["status"] = "met" if _ratio_meets(acc, den, SLO_PUSH_TARGET_PCT) else "missed"
        if r["status"] == "met" and late and not _ratio_meets(acc, den + late, SLO_PUSH_TARGET_PCT):
            r["status"] = "missed"
            r["reason"] = f"有 {late} 則推播超過 30 分鐘沒有結果，把它們算成未送達就達不到目標"
    return r


SLO_CHANNEL_MIN_N = 20            # 參考指標：站主報告推播至少 20 則已到終局才判定


def slo_channel(now: Optional[datetime] = None) -> Dict:
    """2026-12-24 第二批（參考，不計入三項目標）：推播通道健康＝站主盤前／盤後報告的平台接受率。
    訊號推播在零候選期間可能長期沒有分母；報告每天固定發，可以看出 Telegram 通道本身是否正常。
    不與訊號接受率混算；報告投遞帳本要 REPORT_DELIVERY_LEDGER=1 才會寫入，沒寫入時照實顯示沒有紀錄。"""
    import delivery
    r = _slo("channel", "推播通道健康（站主報告，參考）", SLO_PUSH_TARGET_PCT,
             f"參考：≥ {SLO_PUSH_TARGET_PCT:g}%，近 {SLO_PUSH_DAYS} 天，不計入上面三項")
    now = now or datetime.now(TZ_TPE)
    until = now.date()
    since = until - timedelta(days=SLO_PUSH_DAYS - 1)
    r["period"] = f"{since.isoformat()}～{until.isoformat()}"
    try:
        s = delivery.ledger_summary(category="report", since=since.isoformat(), until=until.isoformat(), ensure=False)
    except Exception as e:
        logger.warning(f"ops_center slo_channel: {type(e).__name__}")
        r["reason"] = "投遞帳本無法讀取（資料庫）"
        return r
    den = int(s.get("denominator") or 0)
    acc = int(s.get("accepted") or 0)
    r["n"] = den
    r["n_text"] = f"{den} 則（逐段）"
    if not den:
        r["status"] = "insufficient"
        r["reason"] = "期間內帳本沒有已到終局的報告紀錄（報告要 REPORT_DELIVERY_LEDGER=1 才寫投遞帳本）"
        return r
    r["value"] = _pct_floor(acc, den)
    r["value_text"] = f"{r['value']:g}%（接受 {acc}／{den}）"
    if den < SLO_CHANNEL_MIN_N:
        r["status"] = "insufficient"
        r["reason"] = f"樣本 {den} 則（至少 {SLO_CHANNEL_MIN_N} 則才判定）"
    else:
        r["status"] = "met" if _ratio_meets(acc, den, SLO_PUSH_TARGET_PCT) else "missed"
    return r


def slo_items(ctx: Dict) -> List[Dict]:
    """三個目標各自計算；一項出錯只影響那一項（標讀不到），不影響其他兩項。"""
    out = []
    for key, name, fn in (("final", "08:20 正式訊號定案成功率", slo_final), ("home_api", "首頁主要 API p95", slo_home_api),
                          ("push", "推播平台接受率", slo_push)):
        try:
            out.append(fn())
        except Exception as e:
            logger.warning(f"ops_center slo {key}: {type(e).__name__}")
            x = _slo(key, name, None, "—")
            x["reason"] = "這一項暫時無法讀取"
            out.append(x)
    return out


def card_slo(c: Dict, ctx: Dict) -> None:
    items = slo_items(ctx)
    for it in items:
        st = _SLO_STATUS_ZH.get(it.get("status"), "無法讀取")
        parts = [st, f"目前 {it.get('value_text') or '—'}", f"期間 {it.get('period') or '—'}",
                 f"樣本 {it.get('n_text') or '—'}"]
        if it.get("reason"):
            parts.append(str(it["reason"]))
        _fact(c, f"{it.get('name')}（目標 {it.get('target_text')}）", "｜".join(parts))
    c["slo"] = items
    try:
        ch = slo_channel()
    except Exception as e:                      # 參考指標出錯不影響三項目標
        logger.warning(f"ops_center card_slo channel: {type(e).__name__}")
        ch = None
    if ch:
        parts = [_SLO_STATUS_ZH.get(ch.get("status"), "無法讀取"), f"目前 {ch.get('value_text') or '—'}",
                 f"期間 {ch.get('period') or '—'}", f"樣本 {ch.get('n_text') or '—'}"]
        if ch.get("reason"):
            parts.append(str(ch["reason"]))
        _fact(c, f"{ch.get('name')}（{ch.get('target_text')}）", "｜".join(parts))
        c["channel"] = ch
    sts = [it.get("status") for it in items]
    if "missed" in sts:
        c["state"] = "warn"
        c["note"] = "有目標未達成：" + "、".join(it["name"] for it in items if it.get("status") == "missed") + \
            "。看的是近 30 天累計，改善後會逐日回升"
    elif sts and all(s == "met" for s in sts):
        c["state"] = "ok"
        c["note"] = "三項目標皆達成。定義與量法見 docs/ops/SLO.md"
    else:
        c["state"] = "unk"
        c["note"] = "有目標資料不足或無法讀取，不判為達成（不足的不會當成正常）。定義與量法見 docs/ops/SLO.md"


# 卡片註冊表：(key, 標題, 範圍, 讀取函式)。標題與函式放一起，例外處理不必靠函式名稱反查。
CARDS: List[Tuple[str, str, str, Callable[[Dict, Dict], None]]] = [
    ("site", "正式網站", "服務健康度", card_site),
    ("research", "量化研究", "研究任務與佇列", card_research),
    ("db", "資料庫", "容量、連線及備份", card_db),
    ("security", "資安中心", "異常登入及漏洞", card_security),
    ("model", "模型監控", "漂移及績效警報", card_model),
    ("data", "資料品質", "來源、缺漏及時效", card_data),
    ("tests", "自動化測試", "測試通過與失敗", card_tests),
    ("deploy", "部署管理", "版本、紀錄及回滾", card_deploy),
    ("slo", "服務水準目標", "定案、首頁速度及推播", card_slo),     # 2026-12-22 決策項 8
]


def build(ctx: Dict) -> Dict:
    """回傳 {at, cards:[...], counts:{state:n}}。每張卡片獨立；例外時該卡標 unk 並記 log。"""
    ctx = dict(ctx or {})
    cards = []
    for key, title, scope, fn in CARDS:
        c = _card(key, title, scope)
        t0 = time.perf_counter()
        try:
            fn(c, ctx)
        except Exception as e:
            logger.warning(f"ops_center {key}: {e}")
            c = _card(key, title, scope)
            c["note"] = "這張卡片的資料暫時無法讀取"
        c["ms"] = round((time.perf_counter() - t0) * 1000)
        cards.append(c)
    counts: Dict[str, int] = {}
    for c in cards:
        counts[c["state"]] = counts.get(c["state"], 0) + 1
    return {"at": datetime.now(TZ_TPE).strftime("%Y-%m-%d %H:%M:%S"), "cards": cards, "counts": counts}


_snap_lock = threading.Lock()
_pub_lock = threading.Lock()   # 只保護「比對世代＋寫入快取／錯誤時間」與 clear_cache()，持有時間極短
# 目前快取：(取樣開始的 monotonic 時間, 結果)。整個 tuple 一次換掉，讀的人一次讀到一致的一對，不會拿 A 的結果配 B 的時間。
_cur: tuple = (0.0, None)
_gen = 0                     # 每次 clear_cache() 加一；計算開始與結束時世代不同 → 結果與錯誤都不寫回
_err_t = 0.0
LOCK_WAIT_SEC = 8.0          # 等別人算的上限；超過就先回上一份（標明舊），不讓請求一直佔住網站執行緒
ERROR_BACKOFF_SEC = 5.0      # 剛算失敗的 5 秒內不重算（避免等待者依序重試、各自卡一次）
STATEMENT_TIMEOUT_MS = 3000  # 維運中心每條 SQL 上限：被鎖住的查詢 3 秒就放棄，該卡片顯示讀不到


def _with_age(v: Dict, stale: bool = False) -> Dict:
    return {**v, "age_s": max(0, round(time.time() - v.get("computed_at", time.time()))), "stale": stale}


def _fresh(cur: tuple, ttl: float) -> Optional[Dict]:
    t, v = cur
    return v if v is not None and time.monotonic() - t < ttl else None


def snapshot(ctx_fn: Callable[[], Dict], ttl: float = CACHE_TTL_SEC) -> Dict:
    """20 秒內共用同一份結果；同時多個請求只有一個真的去查。整段在不對外連線、每條 SQL 3 秒上限的模式下執行。
    - 有效期從「開始取樣」起算（monotonic）；回傳 computed_at 與 age_s，畫面照實顯示資料時間。
    - 計算中有人 clear_cache()（例如剛完成備份驗證）：這次的結果與錯誤都不寫回，下一次會重算。
    - 等別人算超過 LOCK_WAIT_SEC：有上一份就先回上一份並標 stale；沒有就拋 TimeoutError（路由回 503）。"""
    global _cur, _err_t
    with _pub_lock:
        cur, g0 = _cur, _gen
    v = _fresh(cur, ttl)
    if v is not None:
        return _with_age(v)
    if not _snap_lock.acquire(timeout=LOCK_WAIT_SEC):
        with _pub_lock:
            still_valid = (_gen == g0)
        if cur[1] is not None and still_valid:
            return _with_age(cur[1], stale=True)
        raise TimeoutError("維運中心正在計算中")
    try:
        v = _fresh(_cur, ttl)
        if v is not None:
            return _with_age(v)
        if _err_t and time.monotonic() - _err_t < ERROR_BACKOFF_SEC:
            raise RuntimeError("維運中心剛計算失敗，稍後再試")
        gen, t0, wall = _gen, time.monotonic(), time.time()
        from data_fetcher import no_network
        from state_store import statement_timeout
        try:
            with no_network(), statement_timeout(STATEMENT_TIMEOUT_MS):
                v = build(ctx_fn())
        except Exception:
            with _pub_lock:
                if _gen == gen:
                    _err_t = time.monotonic()
            raise
        v["computed_at"] = wall
        v["at"] = datetime.fromtimestamp(wall, tz=TZ_TPE).strftime("%Y-%m-%d %H:%M:%S")
        with _pub_lock:
            if _gen == gen:
                _err_t = 0.0
                _cur = (t0, v)
        return _with_age(v)
    finally:
        _snap_lock.release()


def clear_cache() -> None:
    global _cur, _gen, _err_t
    with _pub_lock:
        _gen += 1
        _cur, _err_t = (0.0, None), 0.0
