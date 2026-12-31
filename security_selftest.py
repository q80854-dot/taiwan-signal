"""2026-12-27 每日資安自我檢查（站主專用）：每天清晨與每次上線後，逐項確認防護還在。

只讀：不連外、不改設定；檢查權限時只問「關卡放不放行」，不會執行端點本身的工作。
每項結果：ok 通過、fail 不通過（通知站主）、warn 要留意（只顯示）、unk 這次無法確認（不算通過，也不算不通過）。
結果每天存一份（meta sec_check:<日期>），保留 90 天，給面板與週報用；內容只有項目、狀態與白話說明，不含 IP 與帳號。
"""
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
PREFIX = "sec_check:"
KEEP_DAYS = 90
MARK = "taiwan_signal.selftest"          # 只存在伺服器內部的請求環境，網路上送不進來；有這個標記的請求不列入觀察
_HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN",
            "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
            "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
            "Referrer-Policy": "strict-origin-when-cross-origin"}
_CSP_MUST = ("default-src 'self'", "object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'self'")
Result = Tuple[str, str]


def _app():
    import app
    return app.app


def _env() -> Dict:
    return {MARK: True, "REMOTE_ADDR": "127.0.0.1"}


def _fill(rule: str) -> str:
    return re.sub(r"<[^>]+>", "2330", re.sub(r"<int:[^>]+>", "1", rule))


# ───────── 各項檢查（回傳 狀態, 說明；丟例外＝無法確認）─────────

def headers() -> Result:
    c = _app().test_client()
    bad = []
    for u in ("/", "/healthz", "/selftest-not-found"):
        r = c.get(u, environ_overrides=_env())
        bad += [f"{u} 缺 {k}" for k, v in _HEADERS.items() if r.headers.get(k) != v]
        if "text/html" in (r.content_type or ""):
            csp = r.headers.get("Content-Security-Policy", "")
            sc = re.search(r"script-src ([^;]*)", csp)
            if not all(x in csp for x in _CSP_MUST) or not sc or re.search(r"(^| )(\*|https?:)( |$)", sc.group(1)):
                bad.append(f"{u} 的內容來源限制不完整")
    return ("fail", "；".join(bad[:4])) if bad else ("ok", "3 個頁面的安全標頭都正確")


def access() -> Result:
    import members
    import protect
    import security_rules as R
    if not members.enabled():
        return ("fail", "正式環境沒有開啟 Google 登入") if members._in_production() else ("unk", "這個環境沒有設定登入，無法檢查")
    app, bad, n = _app(), [], 0
    for r in app.url_map.iter_rules():
        if not r.rule.startswith("/api/"):
            continue
        for m in sorted((r.methods or set()) - {"HEAD", "OPTIONS"}):
            n += 1
            pub = r.rule in (R.PUBLIC_GET if m == "GET" else R.PUBLIC_WRITE)
            with app.test_request_context(_fill(r.rule), method=m, environ_overrides=_env()):
                got = members.gate()
                if not pub and getattr(got, "status_code", 0) not in (401, 403):
                    bad.append(f"{m} {r.rule} 沒登入也能用")
                elif m == "GET" and r.rule not in protect.MEMBER_GET_RULES and \
                        getattr(protect.member_get_guard(), "status_code", 0) != 403:
                    bad.append(f"{r.rule} 沒有限制站主")
    return ("fail", f"{len(bad)} 個端點：" + "；".join(bad[:3])) if bad else ("ok", f"{n} 個資料端點逐一確認，沒登入都進不去")


def order() -> Result:
    import protect
    app = _app()
    b = [f.__name__ for f in app.before_request_funcs.get(None, [])]
    want = ["first_guard", "guard", "gate", "member_get_guard", "after_auth_guard"]
    a = app.after_request_funcs.get(None, [])
    ok = [x for x in b if x in want] == want and b[0] == "first_guard" and protect.after in a \
        and any(f.__name__ == "_security_headers" for f in a)
    return ("ok", "頻率限制、登入、站主限定依序執行") if ok else ("fail", "防護關卡的順序或數量和預期不同")


def cookies() -> Result:
    import admin_auth
    import login_watch
    import members
    from flask import Response
    from routes import trading
    bad = []
    with _app().test_request_context("/", base_url="https://localhost", environ_overrides=_env()):
        for name, fn, site in (("會員登入", lambda r: members._set_cookie(r, "a", "b", 60), "Lax"),
                               ("後台登入", lambda r: admin_auth._set(r, "b"), "Strict"),
                               ("裝置代號", lambda r: login_watch.set_device_cookie(r, "b"), "Lax"),
                               ("交易安全中心", lambda r: trading._set_cookie(r, "b"), "Strict")):
            r = Response()
            fn(r)
            v = r.headers.get("Set-Cookie", "")
            if not ("HttpOnly" in v and "Secure" in v and f"SameSite={site}" in v):
                bad.append(name)
    return ("fail", "、".join(bad) + " 的 cookie 保護不完整") if bad else ("ok", "4 種登入 cookie 都有完整保護")


def limits() -> Result:
    import admin_auth
    import protect
    import security_rules as R
    diff = [k for k, v in R.HARD.items() if getattr(protect if hasattr(protect, k) else admin_auth, k, None) != v]
    if diff:
        return "fail", "上限和核准的值不同：" + "、".join(diff)
    box: Dict = {}                                 # 用自己的計數表試，不影響正式的計數
    got = [protect._hit(box, "x", protect.RATE_LIMIT) for _ in range(protect.RATE_LIMIT + 1)]
    return ("ok", f"第 {protect.RATE_LIMIT + 1} 次請求確實被擋下") if all(got[:-1]) and not got[-1] else ("fail", "頻率限制沒有作用")


_TRIGGERS = {"owner_audit": ("owner_audit_no_change", "owner_audit_no_truncate", "owner_audit_no_update", "owner_audit_no_delete"),
             "op_evidence": ("op_evidence_no_change", "op_evidence_no_truncate", "op_evidence_no_update", "op_evidence_no_delete")}


def _missing_triggers() -> List[str]:
    from state_store import USE_PG, store
    out = []
    with store._conn() as c:
        for t, names in _TRIGGERS.items():
            if USE_PG:
                has = {r["n"] for r in c.execute("SELECT g.tgname AS n FROM pg_trigger g JOIN pg_class k ON k.oid = g.tgrelid "
                                                 "WHERE k.relname = ? AND NOT g.tgisinternal AND g.tgenabled <> 'D'", (t,)).fetchall()}
                exists = c.execute("SELECT to_regclass(?) AS n", (t,)).fetchone()["n"] is not None
            else:
                has = {r["name"] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name = ?", (t,)).fetchall()}
                exists = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (t,)).fetchone() is not None
            need = names[:2] if USE_PG else names[2:]
            if exists and not set(need) <= has:
                out.append(t)
    return out


def audit() -> Result:
    import owner_audit
    miss = _missing_triggers()                     # 先看現況再驗證（驗證時會順便補建）
    v = owner_audit.verify()
    if v.get("ok") is False:
        return "fail", f"站主操作紀錄從第 {v.get('broken_at')} 筆起對不上"
    if miss:
        return "fail", "紀錄的「只能新增」保護不見了：" + "、".join(miss)
    return ("ok", f"{v['rows']} 筆操作紀錄完整，證據與紀錄都只能新增") if v.get("ok") else ("unk", "這次無法確認操作紀錄是否完整")


def freeze() -> Result:
    import op_confirm
    from state_store import store
    st, _ = store.read_meta(op_confirm.FREEZE_META + "selftest")
    if st == "error":
        return "unk", "資料庫無法讀取凍結狀態"
    if (os.environ.get("OWNER_UNFREEZE") or "").strip():
        return "warn", "Render 還留著 OWNER_UNFREEZE，用完請刪掉"
    return "ok", "凍結狀態讀得到，沒有留下解除凍結的設定"


def settings() -> Result:
    import admin_auth
    import members
    if not members._in_production():
        return "unk", "不是正式環境，不檢查設定"
    off = [n for n, ok in (("後台第二層密碼", admin_auth.REQUIRED and admin_auth.configured()),
                           ("登入才能看資料", not members.login_wall_off()),
                           ("登入簽章金鑰（至少 32 字元）", len((os.environ.get("SESSION_SECRET") or "").strip()) >= 32)) if not ok]
    return ("warn", "還沒設定：" + "、".join(off)) if off else ("ok", "後台密碼、登入牆、簽章金鑰都已設定")


def owner() -> Result:
    """站主帳號的加強保護（12/31）：重大操作的動態密碼、站主帳號編號、備用信箱，以及用完該刪掉的綁定開關。
    只回報「有沒有設定」，不讀出任何值。"""
    import members
    import owner_login
    import stepup
    if not members._in_production():
        return "unk", "不是正式環境，不檢查設定"
    env = lambda k: (os.environ.get(k) or "").strip()
    if stepup.enroll_open():
        return "warn", "Render 還留著 STEPUP_ENROLL，綁定驗證器後請刪掉"
    off = [n for n, ok in (("登入的六位數動態密碼", owner_login.on()), ("重大操作的六位數動態密碼", stepup.on()),
                           ("站主帳號編號（OWNER_SUBS）", bool(env("OWNER_SUBS"))),
                           ("備用信箱（OWNER_SAFE_EMAIL）", "@" in env("OWNER_SAFE_EMAIL"))) if not ok]
    return ("warn", "還沒設定：" + "、".join(off)) if off else ("ok", "動態密碼、站主帳號編號、備用信箱都已設定")


def keys() -> Result:
    import control_room
    import vault
    a, b = control_room.keys(), vault.check()
    rank = ("ok", "unk", "warn", "fail")
    return max(a[0], b[0], key=rank.index), a[1] + "；" + b[1]


def rules() -> Result:
    import security_rules as R
    return ("ok", f"規則版本 {R.EXPECTED_HASH}，和核准的相同") if R.rules_hash() == R.EXPECTED_HASH else ("fail", "觀察規則和核准的版本不同")


def defs() -> Result:
    """12/31：防護定義與自動阻擋不可以碰到自己的網站。"""
    import security_block
    import security_defs
    bad = security_defs.conflicts(security_defs._mem["items"])
    if bad:
        return "fail", f"防護定義會誤判 {len(bad)} 個本站網址"
    shut = [p for p in ("/", "/healthz", "/health", "/trading", "/api/me", "/auth/google", "/auth/owner-code", "/auth/logout")
            if not security_block.open_path(p, True)]
    return ("fail", "自動阻擋會擋到：" + "、".join(shut)) if shut else ("ok", f"對本站 {len(security_defs.site_paths())} 個網址都沒有誤判，登入與首頁永遠可用")


CHECKS = (("headers", "網頁安全標頭", headers), ("access", "登入與站主權限", access), ("order", "防護關卡順序", order),
          ("cookies", "登入 cookie", cookies), ("limits", "頻率限制", limits), ("audit", "操作紀錄與證據", audit),
          ("freeze", "帳號凍結", freeze), ("settings", "必要設定", settings), ("owner", "站主帳號保護", owner), ("keys", "加密金鑰與備援碼", keys), ("rules", "觀察規則", rules), ("defs", "防護定義", defs))
NAMES = {k: n for k, n, _ in CHECKS}


# ───────── 執行、保存、讀取 ─────────

def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, TPE).strftime("%Y-%m-%d")


def run(why: str = "daily", now: Optional[float] = None) -> Dict:
    """跑完所有檢查並存檔。一天跑很多次時存最後一次，並累計「今天曾經不通過／要留意」的項目。"""
    from state_store import store
    now = now or time.time()
    items = []
    for k, name, fn in CHECKS:
        try:
            s, d = fn()
        except Exception as e:
            logger.warning(f"資安自我檢查 {k}：{type(e).__name__}")
            s, d = "unk", "檢查沒有跑完，這次無法確認"
        items.append({"k": k, "name": name, "s": s, "d": d})
    commit = (os.environ.get("RENDER_GIT_COMMIT") or "")[:12]
    fails = [i["k"] for i in items if i["s"] == "fail"]
    prev = last(now)
    pf = {i["k"] for i in (prev or {}).get("items", []) if i["s"] == "fail"}
    fresh = [k for k in fails if prev and k not in pf and commit and commit != prev.get("commit")]
    key = PREFIX + _day(now)
    st, old = store.read_meta(key)
    old = old if st == "ok" and isinstance(old, dict) else {}
    res = {"at": now, "why": why, "commit": commit, "items": items, "fresh": fresh, "runs": int(old.get("runs") or 0) + 1,
           "bad": sorted(set(old.get("bad") or []) | set(fails)),
           "warn": sorted(set(old.get("warn") or []) | {i["k"] for i in items if i["s"] == "warn"})}
    res["saved"] = bool(store.set_meta(key, res))
    try:
        import control_room
        control_room.record(res)
        if why == "daily":
            store.prune_meta_prefix(control_room.VER, control_room.KEEP_DAYS)
    except Exception as e:
        logger.warning(f"control_room record: {type(e).__name__}")
    if why == "daily":
        store.prune_meta_prefix(PREFIX, KEEP_DAYS)
    return res


def last(now: Optional[float] = None) -> Optional[Dict]:
    """最近一次結果（今天沒有就往前找 7 天）；沒有回 None。"""
    from state_store import store
    now = now or time.time()
    for i in range(8):
        v = store.get_meta(PREFIX + _day(now - i * 86400), None)
        if isinstance(v, dict) and v.get("items"):
            return v
    return None


def week(end: float, days: int = 7) -> Dict:
    """end 當天往前 days 天：有跑的天數、全部通過的天數、曾經不通過與要留意的項目、最後仍無法確認的項目。"""
    from state_store import store
    ran = good = 0
    bad, warn, unk = set(), set(), set()
    for i in range(days):
        v = store.get_meta(PREFIX + _day(end - i * 86400), None)
        if not isinstance(v, dict) or not v.get("items"):
            continue
        ran += 1
        bad |= set(v.get("bad") or [])
        warn |= set(v.get("warn") or [])
        unk |= {x["k"] for x in v["items"] if x["s"] == "unk"}
        good += not v.get("bad") and not v.get("warn") and all(x["s"] == "ok" for x in v["items"])
    return {"days": days, "ran": ran, "good": good, **{n: [NAMES.get(k, k) for k in sorted(s)] for n, s in (("bad", bad), ("warn", warn), ("unk", unk))}}


def message(items: List[Dict], fresh: List[str]) -> str:
    out = ["🛡 資安自我檢查有項目沒通過"] + [f"• {i['name']}：{i['d']}" for i in items]
    if any(i["k"] in fresh for i in items):
        out.append("上一版還正常，是這一版上線後才出現。可以到 Render 的 Deploys 回復上一版（回復後自動部署會關閉，處理完要再打開）。")
    out.append("細節在「系統工具 → 資安 → 自我檢查與學習」。同一個問題一天只通知一次。")
    return "\n".join(out)
