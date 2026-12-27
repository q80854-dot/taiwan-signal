"""
管理後台登入保護（單一使用者，不做帳號系統）。

設計：
- 密碼只存在 Render 環境變數 ADMIN_PASSWORD（至少 8 碼），不在程式碼、不在 GitHub。沒設定 = 後台鎖死（fail closed）。
- 登入成功後發一張「簽名 cookie」（工作階段 cookie，關閉瀏覽器即失效；伺服器端 5 分鐘無動作即到期（有操作時網頁每分鐘心跳順延）；網頁離開策略學習頁或關閉分頁時會主動登出，所以每次進來都要重新輸入密碼）：內容是到期時間 + HMAC-SHA256 簽章，金鑰由密碼衍生，
  所以改密碼會讓所有舊登入立刻失效。cookie 為 HttpOnly（網頁腳本讀不到）、Secure、SameSite=Strict。
- 防暴力破解：同一來源 15 分鐘內錯 5 次、或全站 15 分鐘內錯 30 次就暫時鎖住；每次錯誤另延遲 0.6 秒。
- 密碼比對使用固定時間比較，避免從回應時間猜密碼。
注意：限流記在記憶體並存一份到資料庫（12/27 起重啟後鎖定照舊）；仍請使用夠長的密碼，不要只靠限流。
★ 2026-12-06 OD-1205-08（TS-005，站主核准）：登入改成「伺服器端可撤銷」的工作階段：
- cookie 內容 v2.<session id（128-bit 隨機）>.<閒置到期>.<絕對到期>.<簽章>；伺服器資料庫記一列 admin_sess:<id 雜湊>（不存原始 id）。
- 登出＝刪除該列，舊 cookie 立刻失效（即使被複製到別處也一樣）；站主工具「登出所有後台登入」＝更換撤銷世代，全部失效。
- 改密碼仍會讓全部失效（簽章金鑰由密碼＋選用的 ADMIN_SESSION_SECRET 衍生）；撤銷世代記在每一列工作階段紀錄裡比對。絕對期限 12 小時（閒置 5 分鐘照舊）。
- 先在本機驗簽章（不查資料庫），簽章對了才查撤銷狀態：偽造或過期的 cookie 不會造成資料庫查詢（Codex 12/06）。
- 資料庫讀不到撤銷狀態時一律當成未登入（fail-closed）。上線時舊格式 cookie 全部失效，站主需重新登入一次。
"""
import os, time, hmac, hashlib, threading, secrets
from functools import wraps
from flask import request, jsonify
from request_safety import json_body, same_text

# 2026-10-06：依使用者要求暫時關閉後台登入保護（預設不需密碼）。
# 要重新啟用：在 Render 環境變數設 ADMIN_AUTH_REQUIRED=1（並維持 ADMIN_PASSWORD 至少 8 碼）。
REQUIRED = os.environ.get("ADMIN_AUTH_REQUIRED", "0") == "1"
COOKIE = "ts_admin"
TTL = 5 * 60    # 5 分鐘沒有動作就失效（每次後台請求/網頁心跳會順延）；且是『工作階段 cookie』，關閉瀏覽器就消失
PROTECTED_PREFIXES = ('/api/health', '/api/settings', '/api/audit', '/api/diagnostics')
WINDOW = 15 * 60
PER_IP_MAX = 5
GLOBAL_MAX = 30
_fails = {}
_gfails = []
_lock = threading.Lock()


def _pw():
    return os.environ.get("ADMIN_PASSWORD", "")


def configured():
    return len(_pw()) >= 8


ABS_TTL = 12 * 3600       # 絕對期限：同一次登入最多 12 小時（期間有動作也一樣），之後要重新輸入密碼
_EPOCH_KEY = "admin_session_epoch"
_SESS_PREFIX = "admin_sess:"
# 撤銷狀態每次都查共用資料庫（不在記憶體快取），部署重疊時另一個實例的登出／撤銷也立即生效；
# 同一個請求內重複檢查（guard、裝飾器、after 順延）只查一次（記在 flask.g）。後台請求量很小，多兩筆查詢無妨。


def _store():
    from state_store import store
    return store


def _epoch(create=True):
    """撤銷世代（資料庫 meta）。讀不到回 None（呼叫端 fail-closed）。尚未建立時以「不存在才寫入」建立，
    兩個實例同時初始化也會讀回同一個值（Codex 12/06）。"""
    st, v = _store().read_meta(_EPOCH_KEY)
    if st == "ok" and isinstance(v, str) and v:
        return v
    if st == "error" or not create:
        return None
    if not _store().set_meta_if_absent(_EPOCH_KEY, secrets.token_hex(16)):
        return None
    st2, v2 = _store().read_meta(_EPOCH_KEY)
    return v2 if st2 == "ok" and isinstance(v2, str) and v2 else None


def _key():
    extra = os.environ.get("ADMIN_SESSION_SECRET", "")
    return hashlib.sha256(("taiwan-signal-admin-v2|" + _pw() + "|" + extra).encode()).digest()


def _sign(sid, exp, abs_exp):
    return hmac.new(_key(), f"v2|{sid}|{exp}|{abs_exp}".encode(), hashlib.sha256).hexdigest()


def _sid_key(sid):
    return _SESS_PREFIX + hashlib.sha256(sid.encode()).hexdigest()[:32]


def _parse(tok):
    """回傳 (sid, exp, abs_exp, sig)；格式不對回 None。"""
    try:
        v, sid, exp, abs_exp, sig = str(tok).split(".")
        if v != "v2" or not sid or len(sid) > 64:
            return None
        return sid, int(exp), int(abs_exp), sig
    except Exception:
        return None


def _make(sid, abs_exp):
    exp = min(int(time.time()) + TTL, abs_exp)
    return f"v2.{sid}.{exp}.{abs_exp}.{_sign(sid, exp, abs_exp)}"


def issue():
    """建立一個新的後台工作階段（資料庫記一列，綁定建立當下的撤銷世代）並回傳 cookie 值；資料庫寫不進去回 None。"""
    if not configured():
        return None
    ep = _epoch()
    if not ep:
        return None
    sid = secrets.token_urlsafe(16)
    abs_exp = int(time.time()) + ABS_TTL
    if not _store().set_meta(_sid_key(sid), {"abs": abs_exp, "at": int(time.time()), "epoch": ep}):
        return None
    return _make(sid, abs_exp)


def _check(tok):
    """驗證並回傳 (sid, abs_exp)；無效回 None。先在本機驗格式、期限與簽章（不碰資料庫），
    再查撤銷世代與工作階段紀錄：紀錄不在（已登出）或紀錄的世代不是目前世代（已「撤銷全部」）一律無效，
    並行的續期也無法讓舊世代的工作階段復活。"""
    if not configured() or not tok:
        return None
    p = _parse(tok)
    if not p:
        return None
    sid, exp, abs_exp, sig = p
    now = time.time()
    if exp <= now or abs_exp <= now or exp > abs_exp:
        return None
    try:
        if not same_text(sig, _sign(sid, exp, abs_exp)):
            return None
        ep = _epoch(create=False)
        if not ep:
            return None
        st, row = _store().read_meta(_sid_key(sid))
        if st != "ok" or not isinstance(row, dict) or row.get("epoch") != ep:
            return None                   # 已登出／撤銷、屬於舊世代，或讀取失敗：一律當成未登入
        return sid, abs_exp
    except Exception:
        return None


def _check_cached(tok):
    try:
        from flask import g, has_request_context
        if has_request_context():
            memo = g.setdefault("_admin_chk", {})
            if tok not in memo:
                memo[tok] = _check(tok)
            return memo[tok]
    except Exception:
        pass
    return _check(tok)


def valid(tok):
    return _check_cached(tok) is not None


def refresh(tok):
    """順延閒置期限（同一個 session id、絕對期限與世代不變）。無效回 None。"""
    r = _check_cached(tok)
    if not r:
        return None
    sid, abs_exp = r
    return _make(sid, abs_exp)


def revoke(tok):
    """登出：刪除這個工作階段的伺服器端紀錄。回傳 "done"（已撤銷）、"none"（本來就不是有效的工作階段）、
    "unknown"（資料庫寫不進去，撤銷狀態未知）。簽章不對的 cookie 不能拿來刪別人的列。"""
    p = _parse(tok or "")
    if not p or not configured():
        return "none"
    sid, exp, abs_exp, sig = p
    if not same_text(sig, _sign(sid, exp, abs_exp)):
        return "none"
    return "done" if _store().delete_meta(_sid_key(sid)) else "unknown"


def revoke_all():
    """站主工具：更換撤銷世代，所有後台登入（含目前這一個）立即失效。回傳是否成功。"""
    ok = bool(_store().set_meta(_EPOCH_KEY, secrets.token_hex(16)))
    if ok:
        try:
            _store().prune_meta_prefix(_SESS_PREFIX, 7)
        except Exception:
            pass
    return ok


def authed():
    if not REQUIRED:
        return True
    return valid(request.cookies.get(COOKIE, ""))


def _ip():
    # 優先用 Cloudflare 覆寫的 CF-Connecting-IP；X-Forwarded-For 第一段可由用戶端偽造，不能拿來做限流
    xff = request.headers.get("X-Forwarded-For", "")
    return (request.headers.get("CF-Connecting-IP") or xff.split(",")[-1].strip() or request.remote_addr or "?")


def _secure():
    return request.headers.get("X-Forwarded-Proto", request.scheme) == "https"


# ★ 2026-12-27：失敗紀錄另存一份到資料庫（來源只存雜湊），重啟或部署後鎖定照舊；原本重啟就歸零，等於多送 5 次機會。
_FAIL_KEY = "admin_fail_state"
_fail_load = {"ok": False, "try": 0.0}
_restored = {}                     # 來源雜湊 → 失敗時間（重啟前留下、還沒對應到這次的來源）


def _fh(ip):
    return hmac.new(_key(), ("fail|" + str(ip)).encode(), hashlib.sha256).hexdigest()[:20]


def _load_fails():
    """啟動後第一次用到時載入一次；資料庫讀不到就先用記憶體的（不擋站主登入），30 秒後再試。"""
    now = time.time()
    if _fail_load["ok"] or now - _fail_load["try"] < 30:
        return
    _fail_load["try"] = now
    try:
        st, v = _store().read_meta(_FAIL_KEY)
        if st == "error":
            return
        v = v if isinstance(v, dict) else {}
        live = lambda ts: [float(t) for t in ts or [] if 0 <= now - float(t) < WINDOW]
        with _lock:
            _gfails[:] = sorted(live(v.get("g")) + _gfails)
            _restored.update({str(h): live(ts) for h, ts in (v.get("ip") or {}).items() if live(ts)})
            _fail_load["ok"] = True
    except Exception:
        pass


def _save_fails():
    if not _fail_load["ok"]:
        _load_fails()
    if not _fail_load["ok"]:           # 還沒讀到重啟前的紀錄：先不寫回，免得用這次的幾筆蓋掉資料庫裡的鎖定（讀到之後會一起寫）
        return
    now = time.time()
    with _lock:
        ips = {h: list(ts) for h, ts in _restored.items()}
        for ip, ts in list(_fails.items())[-300:]:
            h = _fh(ip)
            ips[h] = ips.get(h, []) + ts
        doc = {"g": [round(t, 1) for t in _gfails if now - t < WINDOW][-200:],
               "ip": {h: [round(t, 1) for t in ts if now - t < WINDOW][-20:] for h, ts in ips.items()}}
        doc["ip"] = {h: ts for h, ts in doc["ip"].items() if ts}
    try:
        _store().set_meta(_FAIL_KEY, doc)
    except Exception:
        pass


def _retry_after(ip):
    _load_fails()
    now = time.time()
    with _lock:
        if _restored:
            old = _restored.pop(_fh(ip), None)
            if old:
                _fails[ip] = sorted(old + _fails.get(ip, []))
        _gfails[:] = [t for t in _gfails if now - t < WINDOW]
        lst = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        # ★ 2026-11-12（承接 security/hardening-auth-rate-limits 分支）：沒有失敗紀錄的來源不留空殼，
        # 否則每個查詢過的 IP 都會永久佔一格（記憶體只增不減）。
        if lst:
            _fails[ip] = lst
        else:
            _fails.pop(ip, None)
        if len(lst) >= PER_IP_MAX:
            return int(WINDOW - (now - lst[0])) + 1
        if len(_gfails) >= GLOBAL_MAX:
            return int(WINDOW - (now - _gfails[0])) + 1
    return 0


def fail_summary():
    _load_fails()
    return _fail_summary()


def _fail_summary():
    """2026-12-04 維運中心：近 15 分鐘站主密碼登入失敗次數、目前被鎖定的來源數（只回數字，不回 IP）。唯讀。"""
    now = time.time()
    with _lock:
        recent = sum(1 for t in _gfails if now - t < WINDOW)
        locked = sum(1 for times in list(_fails.values()) + list(_restored.values()) if sum(1 for t in times if now - t < WINDOW) >= PER_IP_MAX)
    return {"enabled": bool(REQUIRED and configured()), "recent": recent, "locked": locked,
            "global_locked": recent >= GLOBAL_MAX, "window_min": WINDOW // 60}


def clear_locks() -> int:
    """2026-12-26 資安風控面板：站主手動解除後台密碼的鎖定（例如自己在別台裝置輸錯被鎖）。回傳清掉幾個來源。
    只有已經通過後台密碼的站主呼叫得到；清掉後失敗計數重新開始，上限規則不變。"""
    with _lock:
        n = len(_fails) + len(_restored)
        _fails.clear()
        _restored.clear()
        _gfails.clear()
    _save_fails()
    return n


def _record_fail(ip):
    now = time.time()
    with _lock:
        if ip not in _fails and len(_fails) >= 5000:
            for key, times in list(_fails.items()):
                live = [t for t in times if now - t < WINDOW]
                if live:
                    _fails[key] = live
                else:
                    _fails.pop(key, None)
            if len(_fails) >= 5000:
                _gfails.append(now)          # 表仍滿：不再新增來源，全域限流照常累計（記憶體有上限）
                return
        _fails.setdefault(ip, []).append(now)
        _gfails.append(now)


def _notify_fail():
    """2026-12-24 資安 PR-B（黑帽審查）：後台密碼輸錯原本只在維運中心顯示數字，站主不會即時知道。
    能送出後台密碼的人一定已經有站主的 Google 登入，所以輸錯就值得通知；10 分鐘內只發一次（附近 15 分鐘次數），
    背景送出，不拖慢請求、不洩漏 IP 或輸入的內容。"""
    def run():
        try:
            import scheduled_jobs
            n = fail_summary().get("recent", 0)
            scheduled_jobs._alert_once("admin_login_fail", f"🔐 後台密碼輸入錯誤（近 15 分鐘 {n} 次）。"
                                       "不是你本人的話，代表你的 Google 登入可能外洩：請到 Google 帳號登出所有裝置，並更換後台密碼。",
                                       "warning", ttl_sec=600, private=True)
        except Exception:
            pass
    _bg(run)


def _bg(fn):
    threading.Thread(target=fn, daemon=True, name="admin-fail-alert").start()


def _owner_audit(action, result):
    try:
        import owner_audit
        owner_audit.write(action, "/api/admin/" + ("logout" if action == "admin_logout" else "login"), result)
    except Exception:
        pass


def status():
    return jsonify({"configured": configured() or not REQUIRED, "authed": authed(), "required": REQUIRED})


def password_ok(given) -> bool:
    """固定時間比對後台密碼（沒設定密碼一律不通過）。次數限制由呼叫端先檢查 _retry_after。"""
    return configured() and hmac.compare_digest(hashlib.sha256(str(given or "").encode()).digest(), hashlib.sha256(_pw().encode()).digest())


def login():
    if not REQUIRED:
        return jsonify({"ok": True, "required": False})
    if not request.is_json:
        return jsonify({"error": "格式錯誤"}), 400
    if not configured():
        return jsonify({"error": "後台尚未啟用：請先在 Render 設定環境變數 ADMIN_PASSWORD（至少 8 碼）", "configured": False}), 503
    ip = _ip()
    wait = _retry_after(ip)
    if wait:
        return jsonify({"error": f"嘗試次數過多，請 {wait // 60 + 1} 分鐘後再試", "locked": True}), 429
    given = str(json_body().get("password", ""))
    ok = password_ok(given)
    if not ok:
        _record_fail(ip)
        _save_fails()
        _owner_audit("admin_login_fail", "http 401")
        _notify_fail()
        try:   # 12/26 登入偵測：同一網段連續輸錯 → 寄信給站主（背景寄、1 小時 1 封）
            import login_watch
            login_watch.on_admin_fail(ip)
        except Exception:
            pass
        time.sleep(0.6)
        return jsonify({"error": "密碼不正確"}), 401
    try:   # 12/26 登入偵測：成功後失敗紀錄會清掉，先記下「登入前失敗幾次」
        import login_watch
        _fails_before = login_watch.admin_fails_before(ip)
    except Exception:
        _fails_before = 0
    with _lock:
        _fails.pop(ip, None)
    _save_fails()
    # Codex 12/06 第 3 輪：瀏覽器還帶著上一次的登入（例如上次登出沒成功）→ 先撤銷舊的，撤銷不了就不發新的，
    # 避免舊 cookie 的副本在重新登入後仍然有效。
    if revoke(request.cookies.get(COOKIE, "")) == "unknown":
        return jsonify({"error": "後台登入暫時無法使用（資料庫無法寫入），請稍後再試"}), 503
    tok = issue()
    if not tok:
        return jsonify({"error": "後台登入暫時無法使用（資料庫無法寫入），請稍後再試"}), 503
    try:
        _store().prune_meta_prefix(_SESS_PREFIX, 7)        # 清掉一週前的舊工作階段紀錄（12 小時絕對期限早已過）
    except Exception:
        pass
    _owner_audit("admin_login", "ok")
    resp = jsonify({"ok": True})
    _set(resp, tok)
    resp.headers["Cache-Control"] = "no-store"
    try:   # 12/26 登入偵測：比對常用裝置／網段，必要時寄信與 Telegram 通知站主（失敗不影響登入）
        import login_watch
        login_watch.on_login("admin", resp, request, owner=True, fails=_fails_before)
    except Exception:
        pass
    return resp


def _set(resp, tok):
    resp.set_cookie(COOKIE, tok, httponly=True, secure=_secure(), samesite="Strict", path="/")


def _deny():
    resp = jsonify({"error": "需要登入", "auth": False, "configured": configured()})
    resp.status_code = 401
    resp.headers["Cache-Control"] = "no-store"
    return resp


# 2026-12-20 資安稽核：/api/admin/*（推播帳本、排程、補發、掃描漏斗等）原本不在第二層密碼保護內。
# 登入／登出／狀態本身要能在未登入時呼叫，排除。ADMIN_AUTH_REQUIRED 沒開時 authed() 恆為 True，行為不變。
_ADMIN_OPEN = ("/api/admin/login", "/api/admin/logout", "/api/admin/status")


def guard():
    """before_request：系統檢查／設定／稽核／診斷、/api/admin/* 等後台 API 一律需登入。"""
    p = request.path
    if (p.startswith(PROTECTED_PREFIXES) or (p.startswith("/api/admin/") and p not in _ADMIN_OPEN)) and not authed():
        return _deny()
    return None


def after(resp):
    """after_request：後台 API 回應一律不快取；已登入的請求順延 5 分鐘無動作期限。"""
    try:
        # 12/24：交易安全中心（/api/trading/*）的「按鈕操作」（POST）也算後台操作、順延閒置期限；
        # 狀態查詢（GET，頁面每 30 秒自動輪詢）不順延，否則開著交易頁沒人操作，後台登入也永遠不會過期。
        trading = request.path.startswith("/api/trading/")
        if request.path.startswith(PROTECTED_PREFIXES) or request.path.startswith("/api/admin/") or trading:
            resp.headers["Cache-Control"] = "no-store"
            if REQUIRED and request.path not in ("/api/admin/logout", "/api/admin/login") \
                    and not (trading and request.method != "POST") \
                    and COOKIE not in _cookies_set(resp):
                nt = refresh(request.cookies.get(COOKIE, ""))
                if nt:
                    _set(resp, nt)
    except Exception:
        pass
    return resp


def ping():
    """網頁有操作時每分鐘呼叫一次，順延無動作期限；未登入回 401。"""
    if not authed():
        return _deny()
    return jsonify({"ok": True, "ttl": TTL})


def _cookies_set(resp):
    """這個回應已經設定（或刪除）的 cookie 名稱（例如撤銷全部時已刪除後台 cookie，after 不能再順延發回去）。"""
    out = set()
    for h in resp.headers.getlist("Set-Cookie"):
        out.add(h.split("=", 1)[0].strip())
    return out


def logout():
    if REQUIRED:
        try:
            r = revoke(request.cookies.get(COOKIE, ""))     # 伺服器端刪除：舊 cookie 即使被複製也不能再用
        except Exception:
            r = "unknown"
        if r == "unknown":
            # 撤銷狀態未知（資料庫寫不進去）：不刪瀏覽器 cookie，讓使用者可以再按一次登出（Codex 12/06）
            resp = jsonify({"ok": False, "code": "admin_logout_failed",
                            "error": "登出未完成（資料庫暫時無法寫入），請稍後再按一次登出"})
            resp.status_code = 503
            resp.headers["Cache-Control"] = "no-store"
            return resp
        if r == "done":
            _owner_audit("admin_logout", "ok")
    resp = jsonify({"ok": True})
    resp.delete_cookie(COOKIE, path="/")
    return resp


def admin_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not authed():
            return _deny()
        out = f(*a, **kw)
        try:
            if hasattr(out, "headers"):
                out.headers["Cache-Control"] = "no-store"
        except Exception:
            pass
        return out
    return wrapper
