"""2026-12-31 自動阻擋（站主專用，預設只觀察）：沒登入、又達到「高」等級的來源，暫時擋 15 分鐘。

- 只觀察（預設）：名單照樣算，只數「如果開著會擋下幾次」，回應和沒有這個功能時完全相同。
- 自動阻擋：站主在系統工具開啟（本人驗證＋操作紀錄）。名單只在記憶體，最多 200 個來源，重啟就清空。
- 不會擋：有登入的人、站主近 30 天登入用過的網路、登入流程、首頁與所有正式頁面、健康檢查、公開狀態與通知連結。
  被擋的來源只是不能呼叫要登入的資料端點、不能開本站沒有的網址；登入後立刻恢復。
- 站主的網路無法確認、設定無法讀取時不擋。SEC_AUTO=off 會整個停用。
任何錯誤都當成不擋。
"""
import json
import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger(__name__)
META = "sec_block_mode"
SECS, MAX, OWNER_DAYS = 900, 200, 30
MODES = {"observe": "只觀察", "block": "自動阻擋"}
_lock = threading.Lock()
_st: Dict = {"mode": "observe", "nets": None}      # nets＝站主近期網路的雜湊（login_watch 存的，不是位址）；None＝還沒確認
_b: Dict[str, Dict] = {}                           # 來源代號（security_events._key）-> {"until", "ev"}


def _store():
    from state_store import SecureStore, store
    return SecureStore(store)


def on() -> bool:
    return _st["mode"] == "block"


def load(now: Optional[float] = None) -> bool:
    """從資料庫讀模式與站主近期的網路。無法讀取就維持原本的。"""
    import login_watch
    now, s = now or time.time(), _store()
    a, v = s.read_meta(META)
    b, prof = s.read_meta(login_watch._prof_key("owner"))
    if a != "error":
        _st["mode"] = v["mode"] if isinstance(v, dict) and v.get("mode") in MODES else "observe"
    if b != "error":
        nets = (prof or {}).get("nets") if isinstance(prof, dict) else None
        _st["nets"] = {k for k, x in (nets or {}).items() if now - float((x or {}).get("last") or 0) < OWNER_DAYS * 86400}
    return a != "error" and b != "error"


def set_mode(mode: str) -> bool:
    if mode not in MODES:
        raise ValueError("設定值不正確")
    if not _store().set_meta(META, {"mode": mode, "at": time.time()}):
        return False
    _st["mode"] = mode
    load()
    return True


def _count(field: str) -> None:
    import security_events as E
    with E._lock:
        b = E._bucket(time.time())
        b[field] = b.get(field, 0) + 1


def owner_net(ip: str) -> bool:
    """這個來源是不是站主近 30 天登入用過的網路；還沒讀到就回 False。"""
    import login_watch
    return bool(_st["nets"]) and login_watch._h("net:" + (login_watch.net_of(ip) or ip)) in _st["nets"]


def add(key: str, ip: str, ev: str, now: float) -> bool:
    """security_events 判定為「高」時呼叫。"""
    if _st["nets"] is None or owner_net(ip):
        return False
    with _lock:
        if key in _b and _b[key]["until"] > now:
            return False
        if len(_b) >= MAX:
            for k in [k for k, v in _b.items() if v["until"] <= now]:
                _b.pop(k, None)
            if len(_b) >= MAX:
                return False
        _b[key] = {"until": now + SECS, "ev": ev}
        return True


def open_path(path: str, real: bool) -> bool:
    """永遠不擋的網址：登入流程、健康檢查、公開狀態，以及所有正式頁面（real＝本站有這個網址）。"""
    import members
    return path.startswith(members._OPEN_PATHS) or (real and not path.startswith("/api/"))


def check(now: Optional[float] = None) -> int:
    """protect.first_guard 呼叫。要擋就回傳還要幾秒，否則 0。名單是空的時候只看一眼就結束。"""
    if not _b:
        return 0
    try:
        import protect
        import security_events as E
        from flask import request
        if open_path(request.path, request.url_rule is not None):
            return 0
        now, key = now or time.time(), E._key(protect._ip())
        x = _b.get(key)
        if x is None:
            return 0
        if x["until"] <= now:
            _b.pop(key, None)
            return 0
        if not E.enabled() or E._who() == "skip":
            return 0
        _count("wb")
        return int(x["until"] - now) + 1 if on() else 0
    except Exception as e:
        logger.debug(f"security_block: {type(e).__name__}")
        return 0


def logged_in() -> None:
    """登入成功：這個來源是真人，解除並記一次（給站主判斷會不會誤擋）。"""
    if not _b:
        return
    try:
        import protect
        import security_events as E
        x = _b.pop(E._key(protect._ip()), None)
        if x and x["until"] > time.time():
            _count("wl")
    except Exception as e:
        logger.debug(f"security_block login: {type(e).__name__}")


def release(ev: str) -> None:
    """站主把這筆標成誤報：立刻解除。"""
    for k in [k for k, v in list(_b.items()) if v["ev"] == ev]:
        _b.pop(k, None)


def clear() -> int:
    n = active() if on() else 0
    _b.clear()
    return n


def active(now: Optional[float] = None) -> int:
    now = now or time.time()
    return sum(1 for v in list(_b.values()) if v["until"] > now)


def preview(now: Optional[float] = None, days: int = 14) -> Dict:
    """近 14 天：達到「高」的來源數（既有事件）、會擋下的請求數與之後登入成功的次數（這一版上線後才開始數，之前沒有就是 None）。"""
    import security_events as E
    now = now or time.time()
    a = now - days * 86400
    with E._conn() as c:
        src = int(c.execute("SELECT COUNT(DISTINCT src) AS n FROM sec_event WHERE lv = 'high' AND at >= ?", (int(a),)).fetchone()["n"])
        rows = c.execute("SELECT hour, data FROM sec_hourly WHERE hour >= ? ORDER BY hour", (E._hour(a),)).fetchall()
    since, req, login = None, 0, 0
    for r in rows:
        d = json.loads(r["data"])
        if "wb" in d:
            since = since or r["hour"]
            req, login = req + int(d["wb"]), login + int(d.get("wl") or 0)
    return {"days": days, "src": src, "since": since, "req": req if since else None, "login": login if since else None}


def status(now: Optional[float] = None) -> Dict:
    st, v = _store().read_meta(META)
    if st == "error":
        raise RuntimeError("無法讀取阻擋設定")
    v = v if isinstance(v, dict) else {}
    return {"mode": _st["mode"], "name": MODES[_st["mode"]], "at": v.get("at"), "active": active(now) if on() else 0, "preview": preview(now)}
