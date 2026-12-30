"""2026-12-26 登入偵測（站主核准：IP＋常用裝置判斷可疑登入，並寄信提醒帳號本人）。

每次「登入成功」時比對這個帳號過去的登入習慣，給出三級判定：
  normal（常用）／notice（新環境）／suspicious（可疑）；帳號第一次登入只建立基準（baseline），不判定。
訊號（權重）：
  new_dev   新裝置：瀏覽器沒有帶這個帳號用過的裝置代號（隨機產生、HttpOnly cookie，只存雜湊）   2
  new_net   新網段：IPv4 前 24 位元／IPv6 前 48 位元，以 HMAC 雜湊比對，不存原始 IP           2
  new_kind  新的瀏覽器／作業系統組合（例如一直用 Chrome／Windows，這次是 Firefox／Linux）        1
  odd_hour  平常不登入的時段（累積 10 次以上才開始判斷，前後一小時都沒登入過才算）             1
  fast_hop  距離上次登入不到 15 分鐘就換了網段                                             1
  fails     登入前一小時內，同一個來源有 3 次以上登入失敗                                   2
  0～1 分＝常用、2～3 分＝新環境、4 分以上＝可疑。

通知（寄到該帳號登入用的信箱；沿用每月備份的 Gmail 寄件設定 BACKUP_SMTP_*，沒設就不寄、面板照實顯示）：
  站主帳號：預設每次登入都寄（站主要求「有人登入就提醒當事人」）；新環境／可疑另送 Telegram。
  會員帳號：預設只有新環境與可疑才寄（避免每天的正常登入塞滿信箱、超過 Gmail 每日上限）；站主可在面板改成每次都寄或關閉。
  同一帳號 5 分鐘內最多 1 封（常用登入 30 分鐘 1 封）；全站每天最多 MAIL_DAY_MAX 封。
  連續輸錯後台密碼（15 分鐘 3 次以上）另寄信給站主，同一網段 1 小時最多 1 封。

隱私：
  - 不存原始 IP、不存完整 User-Agent；裝置與網段只存 HMAC 雜湊。
  - 站主在資安面板只看得到自己帳號的登入明細；會員只有「幾次、哪一級」的統計，看不到是誰。
  - 會員按「登出所有裝置」時清掉他自己的常用裝置紀錄（重新學習），避免被冒用的裝置留在常用名單。
"""
import hashlib
import hmac
import ipaddress
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

DEV_COOKIE = "ts_dev"
DEV_TTL = 400 * 86400
_DEV_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
TPE = timezone(timedelta(hours=8))

W = {"new_dev": 2, "new_net": 2, "new_kind": 1, "odd_hour": 1, "fast_hop": 1, "fails": 2}
SIGNAL_NAMES = {"new_dev": "新裝置", "new_net": "新網段", "new_kind": "新的瀏覽器／作業系統",
                "odd_hour": "平常不登入的時段", "fast_hop": "短時間內換網段", "fails": "登入前有多次失敗"}
LEVEL_NAMES = {"normal": "常用", "notice": "新環境", "suspicious": "可疑", "baseline": "建立基準"}
MAX_DEVS, MAX_NETS, MAX_KINDS = 12, 20, 8
OWNER_EVENTS_MAX = 40
STATS_DAYS = 14
MAIL_DAY_MAX = 200
MAIL_GAP_RISKY = 300
MAIL_GAP_NORMAL = 1800
FAIL_BURST_N, FAIL_BURST_WIN, FAIL_MAIL_GAP = 3, 900, 3600
MAIL_MODES = {"risky": "新環境與可疑才寄", "all": "每次登入都寄", "off": "不寄"}
DEFAULT_MODE = {"owner": "all", "member": "risky"}

_META_P = "login_watch:p:"
_META_EVENTS = "login_watch:owner_events"
_META_STATS = "login_watch:stats"
_META_CFG = "login_watch:cfg"

_lock = threading.Lock()
_mail_last: Dict[str, float] = {}
_fail_hits: Dict[str, List[float]] = {}
_fail_mail_last: Dict[str, float] = {}
_use_seen: Dict[tuple, float] = {}


# ───────── 小工具 ─────────
def _store():
    import state_store
    return state_store.SecureStore(state_store.store)      # 12/27：安全寫入一定真的試一次（must_try）


def _key() -> bytes:
    try:
        import members
        return hashlib.sha256(b"login-watch-v1|" + members._key()).digest()
    except Exception:
        return hashlib.sha256(b"login-watch-v1|" + (os.environ.get("SESSION_SECRET", "") or "x").encode()).digest()


def _h(s: str, n: int = 16) -> str:
    return hmac.new(_key(), s.encode(), hashlib.sha256).hexdigest()[:n]


def _ip() -> str:
    try:
        import members
        return members._ip()
    except Exception:
        return ""


def net_of(ip: str) -> str:
    """IP → 網段字串（IPv4 /24、IPv6 /48）；解析不了回空字串。"""
    try:
        a = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if a.version == 4:
        return str(ipaddress.ip_network(f"{a}/24", strict=False))
    if a.ipv4_mapped:
        return str(ipaddress.ip_network(f"{a.ipv4_mapped}/24", strict=False))
    return str(ipaddress.ip_network(f"{a}/48", strict=False))


def ua_kind(ua: str) -> str:
    """User-Agent → 「瀏覽器／作業系統」大類（只取大類，不存原字串）。"""
    u = ua or ""
    os_ = ("iOS" if re.search(r"iPhone|iPad|iPod", u) else "Android" if "Android" in u
           else "Windows" if "Windows" in u else "macOS" if "Mac OS X" in u or "Macintosh" in u
           else "ChromeOS" if "CrOS" in u else "Linux" if "Linux" in u else "其他系統")
    br = ("LINE" if " Line/" in u or "LINE/" in u else "Edge" if "Edg/" in u or "EdgA/" in u or "EdgiOS" in u
          else "Samsung" if "SamsungBrowser" in u else "Opera" if "OPR/" in u
          else "Firefox" if "Firefox/" in u or "FxiOS" in u else "Chrome" if "Chrome/" in u or "CriOS" in u
          else "Safari" if "Safari/" in u else "其他瀏覽器")
    return f"{br}／{os_}"


def session_kind(ua: str) -> str:
    """登入 cookie 綁定用的「裝置種類」短碼。只分大類，切換電腦版網頁、加到主畫面、瀏覽器更新都不會變：
    iPhone／iPad／Mac 算同一類、Android／Linux 算同一類，加到主畫面後不帶 Safari 字樣的也算 Safari。"""
    br, os_ = ua_kind(ua).split("／")
    plat = {"iOS": "apple", "macOS": "apple", "Android": "linux", "Linux": "linux", "ChromeOS": "linux", "Windows": "win"}.get(os_, "other")
    return f"{plat}:{'Safari' if plat == 'apple' and br == '其他瀏覽器' else br}"


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, TPE).strftime("%Y-%m-%d")


def _hour(ts: float) -> int:
    return datetime.fromtimestamp(ts, TPE).hour


def _tpe_text(ts: float) -> str:
    return datetime.fromtimestamp(ts, TPE).strftime("%Y-%m-%d %H:%M")


# ───────── 設定 ─────────
def config() -> Dict:
    try:
        v = _store().get_meta(_META_CFG, None) or {}
    except Exception:
        v = {}
    v = v if isinstance(v, dict) else {}
    out = {}
    for who in ("owner", "member"):
        m = v.get(who)
        out[who] = m if m in MAIL_MODES else DEFAULT_MODE[who]
    return out


def set_mode(who: str, mode: str) -> bool:
    if who not in DEFAULT_MODE or mode not in MAIL_MODES:
        raise ValueError("設定值不正確")
    c = config()
    c[who] = mode
    return bool(_store().set_meta(_META_CFG, c))


# ───────── 判定 ─────────
def assess(prof: Dict, dev: str, net: str, kind: str, now: float, fails: int) -> Dict:
    """純函式：依帳號過去的登入習慣給分。prof 為空（第一次）→ baseline。"""
    n = int(prof.get("n") or 0)
    if n <= 0:
        return {"level": "baseline", "score": 0, "signals": []}
    sig = []
    if dev not in (prof.get("devs") or {}):
        sig.append("new_dev")
    if net and net not in (prof.get("nets") or {}):
        sig.append("new_net")
    if kind not in (prof.get("kinds") or {}):
        sig.append("new_kind")
    hrs = prof.get("hours") or [0] * 24
    if n >= 10 and len(hrs) == 24:
        h = _hour(now)
        if not (hrs[h] or hrs[(h - 1) % 24] or hrs[(h + 1) % 24]):
            sig.append("odd_hour")
    last = prof.get("last") or {}
    if net and last.get("net") and last.get("net") != net and now - float(last.get("at") or 0) < 900:
        sig.append("fast_hop")
    if fails >= 3:
        sig.append("fails")
    score = sum(W[s] for s in sig)
    lv = "normal" if score <= 1 else "notice" if score <= 3 else "suspicious"
    return {"level": lv, "score": score, "signals": sig}


def _trim(d: Dict, cap: int) -> Dict:
    if len(d) <= cap:
        return d
    keep = sorted(d.items(), key=lambda kv: float((kv[1] or {}).get("last") or 0), reverse=True)[:cap]
    return dict(keep)


def learn(prof: Dict, dev: str, net: str, kind: str, now: float) -> Dict:
    p = dict(prof or {})
    for fld, k, cap in (("devs", dev, MAX_DEVS), ("nets", net, MAX_NETS), ("kinds", kind, MAX_KINDS)):
        if not k:
            continue
        d = dict(p.get(fld) or {})
        e = dict(d.get(k) or {"first": now, "n": 0})
        e["last"], e["n"] = now, int(e.get("n") or 0) + 1
        d[k] = e
        p[fld] = _trim(d, cap)
    hrs = list(p.get("hours") or [0] * 24)
    if len(hrs) != 24:
        hrs = [0] * 24
    hrs[_hour(now)] += 1
    p["hours"] = hrs
    p["n"] = int(p.get("n") or 0) + 1
    p["last"] = {"at": now, "net": net}
    return p


def _acct(owner: bool, sub: str) -> str:
    return "owner" if owner else "m:" + _h("sub:" + (sub or ""), 20)


def _prof_key(acct: str) -> str:
    return _META_P + acct


# ───────── 對外：登入成功時呼叫 ─────────
def device_token(req) -> (str, bool):
    """回傳 (裝置代號, 是否新發)；瀏覽器沒有帶有效代號就發一個新的。"""
    tok = (req.cookies.get(DEV_COOKIE) or "").strip()
    if _DEV_RE.match(tok):
        return tok, False
    return secrets.token_urlsafe(18), True


def set_device_cookie(resp, tok: str) -> None:
    resp.set_cookie(DEV_COOKIE, tok, max_age=DEV_TTL, httponly=True, secure=True, samesite="Lax", path="/")


def admin_fails_before(ip: str) -> int:
    """後台密碼登入成功前，這個來源近 1 小時的失敗次數（admin_auth 成功後會清掉，所以要先取）。"""
    try:
        import admin_auth
        q = admin_auth._fails.get(ip) or []
        now = time.time()
        return sum(1 for t in q if now - float(t) < 3600)
    except Exception:
        return 0


def _recent_fails(channel: str, ip: str) -> int:
    try:
        if channel == "admin":
            return admin_fails_before(ip)
        import members
        cut = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with members._store()._conn() as conn:
            r = conn.execute("SELECT COUNT(*) AS n FROM login_events WHERE ok = 0 AND ip_hash = ? AND at >= ?",
                             (members._ip_hash(), cut)).fetchone()
        return int((r["n"] if hasattr(r, "keys") else r[0]) or 0)
    except Exception:
        return 0


def on_login(channel: str, resp, req, owner: bool, sub: str = "", email: str = "",
             fails: Optional[int] = None) -> Optional[Dict]:
    """登入成功時呼叫（admin＝後台密碼、google＝Google 登入）。任何錯誤都吞掉，不影響登入本身。
    fails：呼叫端已知的「登入前失敗次數」（後台密碼成功後會清掉失敗紀錄，所以由呼叫端先算好傳進來）。"""
    try:
        now = time.time()
        tok, fresh = device_token(req)
        set_device_cookie(resp, tok)
        ip = _ip()
        dev = _h("dev:" + tok)
        net_s = net_of(ip)
        net = _h("net:" + net_s) if net_s else ""
        kind = ua_kind(req.headers.get("User-Agent", ""))
        if fails is None:
            fails = _recent_fails(channel, ip)
        acct = _acct(owner, sub)
        st = _store()
        with _lock:
            prof = st.get_meta(_prof_key(acct), None) or {}
            prof = prof if isinstance(prof, dict) else {}
            r = assess(prof, dev, net, kind, now, fails)
            # 站主的「可疑」登入先不學進常用名單（避免冒用者的裝置變成常用）；按面板「這次是我」才加入
            if not (owner and r["level"] == "suspicious"):
                st.set_meta(_prof_key(acct), learn(prof, dev, net, kind, now))
        ev = {"at": now, "via": channel, "kind": kind, "level": r["level"], "score": r["score"],
              "signals": r["signals"], "dev": dev, "net": net, "fresh_dev": fresh}
        import op_confirm
        link = op_confirm.login_link(channel, sub, dev, resp) if owner else ""      # 12/27：站主登入通知附「不是我」的凍結連結（不存進登入紀錄）
        mailed = _maybe_mail(acct, owner, email, ev, link)
        ev["mail"] = mailed
        _record(owner, ev)
        if owner and r["level"] in ("notice", "suspicious"):
            _telegram(ev, link)
        return ev
    except Exception as e:
        logger.warning(f"login_watch on_login: {type(e).__name__}")
        return None


def on_owner_use(src: Dict, sess: str, sub: str) -> bool:
    """站主帳號使用中（不是剛登入）：裝置代號不在用過的清單 → 通知站主一次。只通知，不擋。
    src＝op_confirm._source()。同一次登入＋同一裝置在這個程序裡只判斷一次；剛登入過的裝置（含待確認的）不再重複通知。"""
    k, now = (sess, src.get("dev") or ""), time.time()
    with _lock:
        if k in _use_seen:
            return False
        if len(_use_seen) > 500:
            _use_seen.clear()
        _use_seen[k] = now
    try:
        st = _store()
        prof = st.get_meta(_prof_key("owner"), None) or {}
        rows = st.get_meta(_META_EVENTS, None) or []
    except Exception:
        with _lock:                          # 讀不到就下次再判斷
            _use_seen.pop(k, None)
        return False
    known = set((prof.get("devs") or {}) if isinstance(prof, dict) else ()) | {r.get("dev") for r in rows if isinstance(r, dict)}
    if not prof or (k[1] and k[1] in known):
        return False
    import op_confirm
    link = op_confirm.login_link("use", sub, k[1])
    kind = src.get("dev_kind") or "其他瀏覽器"
    text = f"站主帳號正在一台沒有登入紀錄的裝置上使用（{kind}，{_tpe_text(now)} 台北時間）。"
    _bump(now, "owner", "use_unknown_dev")
    to = _owner_email()
    if to and config()["owner"] != "off" and mail_ready():
        _send_async(to, "【Taiwan Signal】站主帳號在沒見過的裝置上使用",
                    text + "\n\n如果是你本人（例如剛清除瀏覽器資料），重新登入一次就不會再提醒。\n如果不是你："
                    + (f"打開 {link} 按「不是我」，系統會立刻凍結站主帳號、登出所有裝置並保存證據。" if link else "到「帳號」按「登出所有裝置」。")
                    + "\n\n信中不含 IP 位址。", "owner", now)
    try:
        import scheduled_jobs
        scheduled_jobs._notify_owner("🔐 " + text + "是你本人的話重新登入一次即可；不是你就立刻按「登出所有裝置」。", "warning", private=True)
        if link:                             # 同 _telegram：凍結連結只送 Telegram，不進網頁通知中心
            op_confirm._telegram(f"🔐 不是你？打開連結按「不是我」，立刻凍結站主帳號並保存證據：\n{link}")
    except Exception as e:
        logger.debug(f"login_watch on_owner_use: {type(e).__name__}")
    return True


def forget_member(sub: str) -> None:
    """會員「登出所有裝置」：清掉他的常用裝置紀錄，下次登入重新建立基準。"""
    try:
        _store().set_meta(_prof_key(_acct(False, sub)), None)
    except Exception as e:
        logger.debug(f"login_watch forget_member: {e}")


def on_admin_fail(ip: str) -> None:
    """後台密碼輸錯：同一網段 15 分鐘內 3 次以上 → 寄信給站主（1 小時最多 1 封）。"""
    try:
        now = time.time()
        k = _h("net:" + (net_of(ip) or ip or "?"))
        with _lock:
            q = [t for t in _fail_hits.get(k, []) if now - t < FAIL_BURST_WIN] + [now]
            _fail_hits[k] = q
            if len(_fail_hits) > 2000:
                for kk in [kk for kk, v in list(_fail_hits.items()) if not v or now - v[-1] > FAIL_BURST_WIN]:
                    _fail_hits.pop(kk, None)
            burst = len(q) >= FAIL_BURST_N and now - _fail_mail_last.get(k, 0) > FAIL_MAIL_GAP
            if burst:
                _fail_mail_last[k] = now
        if not burst:
            return
        _bump(now, "owner", "fail_burst")
        to = _owner_email()
        if to and config()["owner"] != "off":
            body = (f"有人在 {_tpe_text(now)}（台北時間）前後 15 分鐘內，連續輸錯後台密碼 {len(q)} 次。\n\n"
                    "系統已依規則暫時鎖住該來源。如果不是你本人，建議：\n"
                    "1. 到網站「系統工具 → 資安風控」按「登出所有後台登入」。\n"
                    "2. 到 Render 更換 ADMIN_PASSWORD。\n"
                    "3. 必要時開啟「嚴格防護」。\n\n"
                    "這封信不含任何 IP 或密碼內容。")
            _send_async(to, "【Taiwan Signal】後台密碼連續輸錯", body, "owner", now)
    except Exception as e:
        logger.debug(f"login_watch on_admin_fail: {e}")


# ───────── 紀錄與統計 ─────────
def _bump(now: float, who: str, field, n: int = 1) -> None:
    """統計加一；field 可以是一個欄位或欄位清單（一次寫入）。"""
    fields = [field] if isinstance(field, str) else list(field)
    try:
        st = _store()
        with _lock:
            s = st.get_meta(_META_STATS, None) or {}
            s = s if isinstance(s, dict) else {}
            d = _day(now)
            day = dict(s.get(d) or {})
            w = dict(day.get(who) or {})
            for f in fields:
                w[f] = int(w.get(f) or 0) + n
            day[who] = w
            s[d] = day
            for old in sorted(s)[:-STATS_DAYS]:
                s.pop(old, None)
            st.set_meta(_META_STATS, s)
    except Exception as e:
        logger.debug(f"login_watch bump: {e}")


def _record(owner: bool, ev: Dict) -> None:
    who = "owner" if owner else "member"
    _bump(ev["at"], who, [ev["level"]] + ["sig_" + s for s in ev["signals"]])
    if not owner:
        return
    try:
        st = _store()
        with _lock:
            rows = st.get_meta(_META_EVENTS, None) or []
            rows = rows if isinstance(rows, list) else []
            rows.append(ev)
            st.set_meta(_META_EVENTS, rows[-OWNER_EVENTS_MAX:])
    except Exception as e:
        logger.debug(f"login_watch record: {e}")


def trust_recent() -> Dict:
    """站主確認「最近一次可疑登入是我」：把那次的裝置、網段、瀏覽器加入常用。"""
    st = _store()
    with _lock:
        rows = st.get_meta(_META_EVENTS, None) or []
        rows = rows if isinstance(rows, list) else []
        tgt = next((r for r in reversed(rows) if isinstance(r, dict) and r.get("level") == "suspicious"
                    and not r.get("trusted")), None)
        if not tgt:
            return {"ok": True, "msg": "沒有待確認的可疑登入"}
        prof = st.get_meta(_prof_key("owner"), None) or {}
        st.set_meta(_prof_key("owner"), learn(prof if isinstance(prof, dict) else {},
                                              tgt.get("dev", ""), tgt.get("net", ""), tgt.get("kind", ""), float(tgt.get("at") or time.time())))
        tgt["trusted"] = True
        st.set_meta(_META_EVENTS, rows)
    return {"ok": True, "msg": f"已把 {_tpe_text(float(tgt.get('at') or 0))} 那次登入（{tgt.get('kind')}）加入常用裝置"}


def forget_owner() -> Dict:
    ok = bool(_store().set_meta(_prof_key("owner"), {}))
    return {"ok": ok, "msg": "已清除站主的常用裝置紀錄，下一次登入會重新建立基準" if ok else "清除失敗（資料庫無法寫入）"}


# ───────── 通知 ─────────
def _owner_email() -> str:
    try:
        import members
        es = sorted(members.owner_emails())
        return es[0] if es else ""
    except Exception:
        return ""


def mail_ready() -> bool:
    return bool(os.environ.get("BACKUP_SMTP_USER", "").strip() and os.environ.get("BACKUP_SMTP_PASS", "").strip())


def _maybe_mail(acct: str, owner: bool, email: str, ev: Dict, link: str = "") -> str:
    """回傳寄信結果代碼：sent／queued／skip_mode／skip_gap／skip_cap／no_mail／no_addr／baseline_skip。"""
    who = "owner" if owner else "member"
    mode = config()[who]
    lv = ev["level"]
    if mode == "off":
        return "skip_mode"
    risky = lv in ("notice", "suspicious")
    if mode == "risky" and not risky:
        return "skip_mode"
    if lv == "baseline" and mode != "all":
        return "baseline_skip"
    to = (email or "").strip() or (_owner_email() if owner else "")
    if not to or "@" not in to:
        return "no_addr"
    if not mail_ready():
        _bump(ev["at"], who, "mail_unset")
        return "no_mail"
    now = ev["at"]
    gap = MAIL_GAP_RISKY if risky else MAIL_GAP_NORMAL
    with _lock:
        if now - _mail_last.get(acct, 0) < gap:
            return "skip_gap"
        _mail_last[acct] = now
    if _day_mail_count(now) >= MAIL_DAY_MAX:
        _bump(now, who, "mail_cap")
        return "skip_cap"
    subj, body = _compose(ev, owner, link)
    _send_async(to, subj, body, who, now)
    return "queued"


def _day_mail_count(now: float) -> int:
    try:
        s = _store().get_meta(_META_STATS, None) or {}
        day = (s.get(_day(now)) or {}) if isinstance(s, dict) else {}
        return sum(int((day.get(w) or {}).get("mail_sent") or 0) + int((day.get(w) or {}).get("mail_fail") or 0)
                   for w in ("owner", "member"))
    except Exception:
        return 0


def _compose(ev: Dict, owner: bool, link: str = ""):
    lv = ev["level"]
    sig = "、".join(SIGNAL_NAMES.get(s, s) for s in ev["signals"]) or "沒有異常訊號"
    head = {"suspicious": "【Taiwan Signal】可疑登入提醒", "notice": "【Taiwan Signal】新環境登入提醒"}.get(
        lv, "【Taiwan Signal】登入通知")
    where = "後台密碼" if ev["via"] == "admin" else "Google 登入"
    lines = [f"你的帳號在 {_tpe_text(ev['at'])}（台北時間）透過{where}登入。",
             f"裝置：{ev['kind']}",
             f"判定：{LEVEL_NAMES.get(lv, lv)}（{sig}）", ""]
    if owner:
        lines += ["如果是你本人，不用處理；若是新裝置，可在「系統工具 → 資安風控」按「是本人操作」。",
                  "如果不是你：",
                  f"1. 打開 {link} 按「不是我」：系統會立刻凍結站主帳號、登出所有裝置、保存證據並寄給你。" if link
                  else "1. 到「系統工具 → 資安風控」按「登出所有後台登入」。",
                  "2. 到 Render 更換 ADMIN_PASSWORD，並檢查 Google 帳戶安全性（https://myaccount.google.com/security）。"]
    else:
        lines += ["如果是你本人，不用處理。",
                  "如果不是你：",
                  "1. 登入網站後到「帳號」按「登出所有裝置」。",
                  "2. 到 Google 帳戶檢查安全性並更改密碼（https://myaccount.google.com/security）。"]
    lines += ["", "這封信由系統自動寄出，不會要求你回信提供密碼或驗證碼；任何要你提供密碼的來信都是詐騙。",
              "信中不含 IP 位址。"]
    return head, "\n".join(lines)


def _send_async(to: str, subj: str, body: str, who: str, now: float) -> None:
    def run():
        ok = send_mail(to, subj, body)
        _bump(now, who, "mail_sent" if ok else "mail_fail")
    threading.Thread(target=run, daemon=True, name="login-watch-mail").start()


def send_mail(to: str, subject: str, body: str, files=None) -> bool:
    """用每月備份的 Gmail 寄件設定寄一封純文字信（files＝[(檔名, 內容)] 附件）；失敗回 False（不記收件人到日誌）。"""
    user = os.environ.get("BACKUP_SMTP_USER", "").strip()
    pwd = os.environ.get("BACKUP_SMTP_PASS", "").strip()
    if not (user and pwd and to):
        return False
    try:
        import smtplib
        import ssl
        from email.message import EmailMessage
        from email.utils import formataddr
        host = os.environ.get("BACKUP_SMTP_HOST", "").strip() or "smtp.gmail.com"
        port = int(os.environ.get("BACKUP_SMTP_PORT", "465") or "465")
        msg = EmailMessage()
        msg["From"] = formataddr(("Taiwan Signal 安全通知", user))
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        for name, data in files or []:
            msg.add_attachment(data, maintype="application", subtype="zip", filename=name)
        s = smtplib.SMTP_SSL(host, port, timeout=60 if files else 20, context=ssl.create_default_context())
        try:
            s.login(user, pwd)
            s.send_message(msg)
        finally:
            try:
                s.quit()
            except Exception:
                s.close()
        return True
    except Exception as e:
        logger.warning(f"login_watch mail: {type(e).__name__}")
        return False


def _telegram(ev: Dict, link: str = "") -> None:
    try:
        import scheduled_jobs
        sig = "、".join(SIGNAL_NAMES.get(s, s) for s in ev["signals"]) or "—"
        where = "後台密碼" if ev["via"] == "admin" else "Google"
        scheduled_jobs._notify_owner(
            f"🔐 站主帳號{LEVEL_NAMES.get(ev['level'])}登入（{where}）：{ev['kind']}；{sig}。"
            "是你就到資安風控按「是本人操作」；不是你就立刻「登出所有後台登入」並更換後台密碼。",
            "warning", private=True)
        if link:      # 上面那則也會進網頁通知中心，凍結連結不能放那裡，另外只送 Telegram
            import op_confirm
            op_confirm._telegram(f"🔐 剛才的登入不是你？打開連結按「不是我」，立刻凍結站主帳號並保存證據：\n{link}")
    except Exception as e:
        logger.debug(f"login_watch telegram: {e}")


# ───────── 給資安面板 ─────────
def summary() -> Dict:
    """面板用：站主自己的近期登入明細＋全站（含會員）只有數字的統計。不含 IP、不含會員身分。"""
    st = _store()
    try:
        rows = st.get_meta(_META_EVENTS, None) or []
    except Exception:
        rows = None
    try:
        stats = st.get_meta(_META_STATS, None) or {}
    except Exception:
        stats = None
    try:
        prof = st.get_meta(_prof_key("owner"), None) or {}
    except Exception:
        prof = {}
    now = time.time()
    recent = []
    for r in reversed(rows or []):
        if not isinstance(r, dict):
            continue
        recent.append({"at": r.get("at"), "via": r.get("via"), "kind": r.get("kind"), "level": r.get("level"),
                       "level_name": LEVEL_NAMES.get(r.get("level"), "—"), "score": r.get("score"),
                       "signals": [SIGNAL_NAMES.get(s, s) for s in (r.get("signals") or [])],
                       "net_code": (r.get("net") or "")[:4] or None, "dev_code": (r.get("dev") or "")[:4] or None,
                       "mail": r.get("mail"), "trusted": bool(r.get("trusted"))})
        if len(recent) >= 12:
            break
    days = []
    if isinstance(stats, dict):
        for i in range(STATS_DAYS - 1, -1, -1):
            d = _day(now - i * 86400)
            v = stats.get(d) or {}
            days.append({"d": d, "owner": v.get("owner") or {}, "member": v.get("member") or {}})

    def tot(who, f, n_days):
        return sum(int((x[who] or {}).get(f) or 0) for x in days[-n_days:]) if days else None

    def block(who, n_days):
        if not days:
            return None
        b = {k: tot(who, k, n_days) for k in ("normal", "notice", "suspicious", "baseline",
                                                 "mail_sent", "mail_fail", "mail_unset", "mail_cap", "fail_burst")}
        b["total"] = sum(b[k] for k in ("normal", "notice", "suspicious", "baseline"))
        judged = b["normal"] + b["notice"] + b["suspicious"]
        b["risky_pct"] = round((b["notice"] + b["suspicious"]) * 100.0 / judged, 1) if judged else None
        b["signals"] = {SIGNAL_NAMES[s]: tot(who, "sig_" + s, n_days) for s in W}
        return b

    pending = next((r for r in recent if r["level"] == "suspicious" and not r["trusted"]), None)
    owner_susp_24h = sum(1 for r in (rows or []) if isinstance(r, dict) and r.get("level") == "suspicious"
                         and not r.get("trusted") and now - float(r.get("at") or 0) < 86400)
    return {
        "ok": rows is not None and stats is not None,
        "recent": recent,
        "today": {"owner": block("owner", 1), "member": block("member", 1)},
        "week": {"owner": block("owner", 7), "member": block("member", 7)},
        "days": [{"d": x["d"], "owner": sum(int((x["owner"] or {}).get(k) or 0) for k in ("normal", "notice", "suspicious", "baseline")),
                  "member": sum(int((x["member"] or {}).get(k) or 0) for k in ("normal", "notice", "suspicious", "baseline")),
                  "risky": sum(int((x[w] or {}).get(k) or 0) for w in ("owner", "member") for k in ("notice", "suspicious"))}
                 for x in days],
        "known": {"devices": len((prof or {}).get("devs") or {}), "nets": len((prof or {}).get("nets") or {}),
                  "logins": int((prof or {}).get("n") or 0)} if isinstance(prof, dict) else None,
        "owner_susp_24h": owner_susp_24h,
        "pending_trust": bool(pending),
        "mail_ready": mail_ready(),
        "mail_mode": config(),
        "mail_modes": MAIL_MODES,
        "weights": {SIGNAL_NAMES[k]: v for k, v in W.items()},
    }
