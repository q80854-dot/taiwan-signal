"""交易安全中心（S 階段，2026-12-24）：/trading 頁面與 /api/trading/*：綁定驗證器、解鎖、上鎖、備援碼重設。
12/31 加下單台（order_desk，只接模擬券商，不會產生真的委託）。規則與威脅對照見 trading_auth.py 開頭。

· 身分不符（未設定、不是 TRADING_OWNER_SUB、沒有後台登入……）一律回 404，不透露這個功能存在或缺哪一項。
· 寫入一律要 X-TS 標頭、Origin 與本站完全相同（沒有 Origin 也拒絕）、JSON 內容。
· 本模組由 app.py 在檔案後段匯入（匯入即註冊）。
"""
import sys as _sys
if "app" not in _sys.modules:   # 先匯入本模組會讓 app 載入到一半就回頭讀本模組而失敗，所以直接拒絕
    raise ImportError("routes.* 只能由 app.py 載入：請先 import app")
import app as _core  # noqa: E402
from flask import jsonify, render_template, request  # noqa: E402

__all__ = ['trading_page', 'api_trading_status', 'api_trading_enroll_start', 'api_trading_enroll_confirm',
           'api_trading_unlock', 'api_trading_lock', 'api_trading_recover', 'api_trading_desk', 'api_trading_desk_do']


def _ta():
    import trading_auth
    return trading_auth


def _identity():
    """回傳 (sub, 會員 cookie, 後台 session id)；任一條件不成立回 None。"""
    import hmac as _hmac
    ta = _ta()
    try:
        if not ta.enabled() or not ta.ensure_tables():
            return None
        import members
        import admin_auth
        if not members.enabled():
            return None
        m = members.current_member()
        if not m or not m.get("sub") or not members.is_owner(m):
            return None
        if not _hmac.compare_digest(str(m["sub"]).encode(), ta._env("TRADING_OWNER_SUB").encode()):
            return None
        r = admin_auth._check_cached(request.cookies.get(admin_auth.COOKIE, ""))
        if not r:
            return None
        ta.break_glass(str(m["sub"]))          # Render 設了 TRADING_RESET 才會動作（同一個值只執行一次）
        # 12/31：交易登入另外綁「網路＋裝置種類」，cookie 被拿到別的地方用就無效
        return str(m["sub"]), request.cookies.get(members.COOKIE, "") + "|" + _place(ta), r[0]
    except Exception as e:
        _core.logger.warning(f"trading identity: {type(e).__name__}")
        return None


def _place(ta) -> str:
    import request_safety
    return ta.place(request_safety.client_ip(), request.headers.get("User-Agent", ""))


def _nf():
    r = jsonify({"error": "not found"})
    r.status_code = 404
    r.headers["Cache-Control"] = "no-store"
    return r


def _post_ok() -> bool:
    import urllib.parse as _up
    if request.headers.get("X-TS") != "1" or not request.is_json:
        return False
    og = request.headers.get("Origin") or ""
    u = _up.urlparse(og)
    # 通訊協定也要對：交易 cookie 是 __Host-（只在 https 送出），來源一定是 https（Render 在前面終止 TLS，
    # request.scheme 會是 http，所以直接要求 Origin 是 https）
    if not og or u.scheme != "https" or u.netloc != request.host:
        return False
    sfs = request.headers.get("Sec-Fetch-Site")
    return sfs in (None, "same-origin")


def _deny(e):
    body = {"error": e.msg, "code": e.code}
    if "wait" in e.extra:
        body["wait"] = e.extra["wait"]
    r = jsonify(body)
    r.status_code = e.status
    return r


def _json():
    """請求內容；格式奇怪（層數過深、夾特殊字元）的當成沒有內容。"""
    from request_safety import plain_values
    try:
        b = request.get_json(silent=True)
        return b if plain_values(b) else None
    except (RecursionError, ValueError):
        return None


def _code():
    body = _json()
    return str(body.get("code", ""))[:40] if isinstance(body, dict) else ""


def _set_cookie(resp, sid):
    resp.set_cookie(_ta().COOKIE, sid, httponly=True, secure=True, samesite="Strict", path="/",
                    max_age=_ta().ABS_TTL)


def _clear_cookie(resp):
    resp.delete_cookie(_ta().COOKIE, path="/", secure=True, httponly=True, samesite="Strict")


@_core.app.route("/trading")
def trading_page():
    # 只給瀏覽器直接開啟：別的頁面用程式讀取、嵌進框架都當作不存在（舊瀏覽器沒有這個標頭，照原本的檢查）
    if request.headers.get("Sec-Fetch-Dest") not in (None, "document") or not _identity():
        r = _core.app.response_class("Not Found", status=404, mimetype="text/plain")
        r.headers["Cache-Control"] = "no-store"
        return r
    import secrets as _secrets
    nonce = _secrets.token_urlsafe(18)
    r = _core.app.response_class(render_template("trading.html", nonce=nonce), mimetype="text/html")
    r.headers["Content-Security-Policy"] = _ta().PAGE_CSP.format(n=nonce)
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cross-Origin-Opener-Policy"] = "noopener-allow-popups"      # 和開啟它的頁面斷開；不認得這個值的瀏覽器也會和主站不同組
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    return r


@_core.app.route("/api/trading/status")
def api_trading_status():
    idn = _identity()
    if not idn:
        return _nf()
    ta = _ta()
    sub, mtok, asid = idn
    row = ta.mfa_row(sub)
    ls = ta.lock_state(row)
    sess = ta.check_session(request.cookies.get(ta.COOKIE, ""), sub, mtok, asid, touch=False)
    keyed = _keyed(ta)
    moved = not sess and ta.moved(request.cookies.get(ta.COOKIE, ""))
    enrolled = bool(row and row.get("state") == "active")
    return jsonify({"enrolled": enrolled, "pending": bool(row and row.get("state") == "pending"),
                    "enroll_open": ta.enroll_open(), "locked": ls["locked"], "hard_locked": ls["hard"],
                    "wait": ls["wait"], "unlocked": bool(sess) and keyed,
                    "expires_in": (sess or {}).get("expires_in", 0) if keyed else 0, "abs_left": (sess or {}).get("abs_left", 0) if keyed else 0,
                    "moved": moved,
                    "device": _device(),
                    "recovery_left": ta.recovery_remaining(sub) if enrolled else 0,
                    "audit_ok": bool(ta.audit_verify(cached=True).get("ok")), "audit_head": ta.head()})


def _device() -> str:
    import login_watch
    return login_watch.ua_kind(request.headers.get("User-Agent", ""))


def _guarded(fn):
    idn = _identity()
    if not idn:
        return _nf()
    if not _post_ok():
        return jsonify({"error": "請求來源不正確", "code": "bad_origin"}), 403
    ta = _ta()
    try:
        return fn(ta, *idn)
    except ta.Denied as e:
        return _deny(e)


@_core.app.route("/api/trading/enroll/start", methods=["POST"])
def api_trading_enroll_start():
    return _guarded(lambda ta, sub, mtok, asid: jsonify(ta.enroll_start(sub)))


@_core.app.route("/api/trading/enroll/confirm", methods=["POST"])
def api_trading_enroll_confirm():
    return _guarded(lambda ta, sub, mtok, asid: jsonify({"ok": True, "recovery_codes": ta.enroll_confirm(sub, _code())}))


@_core.app.route("/api/trading/unlock", methods=["POST"])
def api_trading_unlock():
    def run(ta, sub, mtok, asid):
        ta.verify_code(sub, _code(), "unlock")
        here, last = _place(ta), ta.last_place()
        sid = ta.open_session(sub, mtok, asid, place=here)
        ta._notify(f"交易已解鎖，{_device()}" + ("，和上次解鎖的網路或裝置不同" if last and last != here else "") + f"（閒置 {ta.IDLE_TTL // 60} 分鐘、最長 {ta.ABS_TTL // 60} 分鐘自動上鎖）。"
                   "不是你本人操作的話，請立刻按交易頁的「上鎖」或更換後台密碼並登出所有裝置。")
        resp = jsonify({"ok": True, "expires_in": ta.IDLE_TTL, "key": ta.page_key(sid)})
        resp.headers["Cache-Control"] = "no-store"
        _set_cookie(resp, sid)
        return resp
    return _guarded(run)


@_core.app.route("/api/trading/lock", methods=["POST"])
def api_trading_lock():
    def run(ta, sub, mtok, asid):
        if ta.close_session(request.cookies.get(ta.COOKIE, "")):
            ta.audit("lock", sub, result="ok")             # 真的關掉一個交易登入才寫稽核（避免被灌大）
        resp = jsonify({"ok": True})
        _clear_cookie(resp)
        return resp
    return _guarded(run)


@_core.app.route("/api/trading/recover", methods=["POST"])
def api_trading_recover():
    def run(ta, sub, mtok, asid):
        ta.recover(sub, _code())
        resp = jsonify({"ok": True})
        _clear_cookie(resp)
        return resp
    return _guarded(run)


# ───────── 下單台（12/31，模擬券商）：規則在 order_desk.py ─────────

def _keyed(ta) -> bool:
    return ta.page_ok(request.cookies.get(ta.COOKIE, ""), request.headers.get("X-TK", ""))


def _unlocked(ta, sub, mtok, asid, touch=True) -> bool:
    return _keyed(ta) and bool(ta.check_session(request.cookies.get(ta.COOKIE, ""), sub, mtok, asid, touch=touch))


def _names(codes) -> dict:
    """公司名稱（既有的官方清單）；一秒內拿不到就只顯示代號。"""
    import req_budget as _rb
    from stock_universe import build_full_universe
    try:
        return {str(s.get("code")): s.get("name") or "" for s in _rb.run("full_universe_names", build_full_universe, 1) or [] if str(s.get("code")) in codes}
    except Exception:
        return {}


@_core.app.route("/api/trading/desk")
def api_trading_desk():
    idn = _identity()
    if not idn:
        return _nf()
    ta = _ta()
    import order_desk as od
    if not _unlocked(ta, *idn, touch=False):       # 頁面自動更新不算操作，不能讓閒置上鎖失效
        return jsonify({"error": "請先解鎖", "code": "locked_out"}), 401
    if not od.ensure():
        return jsonify({"error": "下單台暫時無法使用", "code": "db"}), 503
    d = od.view()
    codes = {o["code"] for o in d["orders"]} | {p["code"] for p in d["pos"]}
    d["names"] = _names(codes) if codes else {}
    od.NAMES.update({k: v for k, v in d["names"].items() if v})
    r = jsonify(d)
    r.headers["Cache-Control"] = "no-store"
    return r


@_core.app.route("/api/trading/desk/<act>", methods=["POST"])
def api_trading_desk_do(act):
    """act：mode、preview、limits、halt、resume、propose、revise、prepare、confirm、decline、query、accept、settle（人工結案）、verify、cancel、safe（安全設定）、trial（只試算）、past（某個月的委託）、bars（日 K）、ping（測試通知）。
    兩段式：preview → limits、prepare → confirm；第一段只核對、回傳憑證，第二段要憑證加新的動態密碼。
    「全部停止」和「調回只提醒」不必先解鎖（出事時要能馬上停）；其餘都要解鎖，調高權限與每筆確認另要新的動態密碼。"""
    def run(ta, sub, mtok, asid):
        import order_desk as od
        b = _json()
        b = b if isinstance(b, dict) else {}
        s = {k: str(b.get(k, ""))[:2000 if k == "codes" else 80] for k in
             ("mode", "id", "mac", "code", "ticker", "side", "qty", "price", "scene", "stop", "month", "codes", *od.df.FIELDS, *od.ds.FIELDS)}
        s["ticket"] = str(b.get("ticket", ""))[:120]
        s["pin"] = str(b.get("pin", ""))[:6]
        out = {}
        if not od.ensure():
            raise ta.Denied("db", "下單台暫時無法使用。", 503)
        if not (act == "halt" or (act == "mode" and s["mode"] == "notify")) and not _unlocked(ta, sub, mtok, asid):
            raise ta.Denied("locked_out", "請先解鎖。", 401)
        if act == "mode":
            out = {"again": od.set_mode(sub, s["mode"], s["code"]) == "again"}
        elif act == "limits":
            od.set_limits(sub, s, s["code"], s["ticket"])
        elif act == "safe":
            od.set_safe(sub, s, s["code"])
        elif act == "preview":
            out = od.preview_limits(s)
        elif act == "prepare":
            out = od.prepare(s["id"], s["mac"])
        elif act == "revise":
            out = {"id": od.revise(sub, s["id"], s["qty"], s["price"])["id"]}
        elif act == "accept":
            od.accept(sub, s["id"], s["code"])
        elif act == "settle":
            od.settle(sub, s["id"], s["qty"], s["price"], s["code"])
        elif act == "verify":
            od.tend()
        elif act in ("halt", "resume"):
            od.halt(sub, act == "halt", s["code"])
        elif act == "trial":
            out = od.trial(s["ticker"], s["side"], s["qty"], s["price"], stop=s["stop"])
            nm = _names([out["code"]])
            od.NAMES.update({k: v for k, v in nm.items() if v})
            out["name"] = nm.get(out["code"], "")
        elif act == "past":
            out = od.past(s["month"])
            out["names"] = _names({r["code"] for r in out["rows"]}) if out["rows"] else {}
        elif act == "bars":
            out = od.bars(s["ticker"])
        elif act == "ping":
            import trading_alert
            if not ta._one("SELECT 1 AS x FROM trading_alerts WHERE id LIKE ? AND made>? LIMIT 1", ("test:%", (ta._t() - 30) * 1000)):
                trading_alert.send("測試通知", "這是一則測試，確認 Telegram 和 Gmail 都收得到。", major=True, key="test:" + str(ta._t()))
        elif act == "propose":
            out = {"id": od.propose(s["ticker"], s["side"], s["qty"], s["price"], "manual", s["scene"] or "fill",
                                    stop_c=od.price_c(s["stop"]) if s["side"] == "buy" and s["stop"].strip() else 0)["id"]}
        elif act == "confirm":
            out = {"again": bool(od.confirm(sub, s["id"], s["mac"], s["code"], s["ticket"], pin=s["pin"]).get("again"))}
        elif act == "decline":
            od.decline(sub, s["id"])
        elif act == "query":
            od.reconcile(s["id"])
        elif act == "cancel":
            od.cancel(sub, s["id"])
        else:
            return _nf()
        r = jsonify({**out, "ok": True})
        r.headers["Cache-Control"] = "no-store"
        return r
    return _guarded(run)
