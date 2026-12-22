"""站主維運中心（2026-12-04）：把分散在各站主 API 的狀態集中成 8 張卡片。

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
        return "讀不到"
    if st != "ok" or not isinstance(v, dict) or not v.get("at"):
        return "沒有紀錄（這一版開機時沒寫入）"
    try:
        return datetime.fromtimestamp(float(v["at"]), tz=TZ_TPE).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "讀不到"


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
        c["note"] = "心跳資料讀不到（資料庫），無法判斷排程與定案狀態"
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
        c["note"] = "排程紀錄讀不到（資料庫）"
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
        c["note"] = "備份還原驗證紀錄讀不到"
    elif d["ping_ms"] > DB_PING_WARN_MS:
        c["state"] = "warn"
        c["note"] = f"資料庫往返超過 {DB_PING_WARN_MS} ms"
    else:
        c["state"] = "ok"
        c["note"] = "還原驗證按下方「備份還原驗證」執行，目前只涵蓋影子追蹤資料；會員資料表的備份驗證排在第二階段"


# ───────── 4. 資安中心 ─────────
def card_security(c: Dict, ctx: Dict) -> None:
    import admin_auth
    import members
    fs = admin_auth.fail_summary()
    if fs.get("enabled"):
        _fact(c, f"站主密碼登入失敗（{fs['window_min']} 分鐘內）", f"{fs['recent']} 次")
        _fact(c, "個別鎖定的來源", f"{fs['locked']} 個")
        if fs.get("global_locked"):
            _fact(c, "全域鎖定", "是（失敗次數過多，暫停所有密碼登入）")
    else:
        _fact(c, "站主密碼登入", "未啟用（後台只靠站主身分判斷）")
    n_fail = None
    try:
        n_fail = members.login_fail_count(24)
    except Exception as e:
        logger.warning(f"ops_center security login_events: {e}")
    _fact(c, "會員登入失敗（24 小時）", f"{n_fail} 次" if n_fail is not None else None)
    _fact(c, "套件漏洞掃描", "CI 每次 PR、每週一自動跑")
    if fs.get("global_locked") or fs.get("locked") or (n_fail is not None and n_fail >= LOGIN_FAIL_WARN_24H):
        c["state"] = "warn"
        c["note"] = "有來源被鎖定或登入失敗偏多；詳細原因見「會員」頁的登入紀錄"
    elif n_fail is None:
        c["state"] = "unk"
        c["note"] = "會員登入紀錄讀不到"
    else:
        c["state"] = "ok"
        c["note"] = "漏洞掃描結果目前在 GitHub 的 security 檢查；要在這裡顯示，需要唯讀 GitHub token（第二階段）"


# ───────── 5. 模型監控 ─────────
def card_model(c: Dict, ctx: Dict) -> None:
    s = _shadow_stats(ctx)
    _fact(c, f"近 {MODEL_WINDOW_DAYS} 天訊號中已結算", f"{s['closed_n']} 筆")
    _fact(c, "平均 R（研究口徑）",
          f"{s['research_avg_r']:+.2f}（{s['research_n']} 筆）" if s.get("research_n") and s.get("research_avg_r") is not None else None)
    _fact(c, "平均 R（正式策略分批口徑）",
          f"{s['champion_avg_r']:+.2f}（{s['champion_n']} 筆）" if s.get("champion_n") and s.get("champion_avg_r") is not None else None)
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
        _fact(c, "交易日曆", "暫時無法確認（官方休市表或颱風休市紀錄讀不到），各資料應有日期顯示未知")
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
    minor = [r.get("name") or r.get("host") for r in kd["opt"] + kd["off"] + kd["bak"]]
    if srcs:
        _fact(c, "外部來源", f"正常 {cnt.get('ok', 0)}、注意 {cnt.get('warn', 0) + cnt.get('limited', 0)}、"
                             f"中斷 {cnt.get('down', 0)}、未知 {cnt.get('unknown', 0)}")
    else:
        _fact(c, "外部來源", "重啟後尚無連線紀錄")
    if down:
        _fact(c, "中斷的來源", "、".join(str(x) for x in down[:4]))
    if minor:
        _fact(c, "中斷但不影響資料", "、".join(str(x) for x in minor[:4]))
    gp = official_pack.stats(86400)
    _fact(c, "個股研究資料缺漏",
          f"{gp['missing_rate']}%（最近 {gp['packs']} 次查詢中 {gp['packs_with_missing']} 次，最多記 300 次）"
          if gp.get("missing_rate") is not None else "24 小時內尚無查詢")
    # 優先順序：已知中斷 > 證據不足 > 落後／不穩／部分未知 > 正常
    if down:
        c["state"] = "fail"
        c["note"] = "有外部來源中斷；備援來源是否已接手，見「系統診斷」的來源列表"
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
    elif late or unknown or cnt.get("warn") or cnt.get("limited") or (gp.get("missing_rate") or 0) > GAP_RATE_WARN_PCT:
        c["state"] = "warn"
        c["note"] = "有資料落後、日期未載入或來源不穩；資料落後超過公布時間 90 分鐘會自動通知站主"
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
        first = "讀不到"
    _fact(c, "此版首次上線", first)
    try:
        dv = _freshness_status(ctx).get("version")
    except Exception as e:
        logger.warning(f"ops_center data_version: {type(e).__name__}")
        dv = "讀不到"
    _fact(c, "資料版本", dv)
    c["state"] = "part"
    c["note"] = ("回滾：GitHub 對該次合併按 Revert，Render 會自動重新部署。"
                 "部署紀錄與一鍵回滾需要 Render API 金鑰（第二階段，由你在 Render 設定）")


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
            c["note"] = "這張卡片的資料暫時讀不到"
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
