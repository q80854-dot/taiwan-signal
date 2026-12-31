"""站主可以自己調整的系統設定與站內公告（2026-12-31 站主要求）。

存在 app_meta（site_settings），程式與環境變數裡的值當預設。每一項都有固定範圍，超出就拒絕，不會自動改成最接近的值。
讀不到資料庫時沿用上一次讀到的；從沒讀到過就用預設，不會因此放寬或中斷登入。
登入天數只能縮短，不能比程式的上限長；縮短後立刻套用到已經登入的裝置。
"""
import hashlib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
KEY = "site_settings"
TTL = 20.0
RETRY = 5.0
NOTICE_MAX = 3               # 同時最多幾則
KEEP = 20                    # 留幾則舊公告給站主看
_TPE = timezone(timedelta(hours=8))
_lock = threading.Lock()
_mem: Dict[str, Any] = {"at": 0.0, "v": None}


def _usage(which: str) -> int:
    import usage_watch
    return usage_watch.env_codes()[which]


# 代號: (名稱, 說明, 單位, 可選的值, 預設)
ITEMS = {
    "cap": ("會員人數上限", "已加入的不受影響，滿了就不再接受新帳號。", "位", (5, 10, 15, 20, 30, 40, 50), lambda: 30),
    "member_days": ("會員登入多久要重新登入", "縮短後，已經超過天數的裝置要重新登入。", "天", (1, 3, 7, 14, 30), lambda: 30),
    "owner_days": ("站主登入多久要重新登入", "只影響你自己。", "天", (1, 3, 7), lambda: 7),
    "warn_codes": ("單一會員一天查幾檔就提醒你", "用來發現有人大量抓資料。", "檔", (100, 200, 400, 600), lambda: _usage("warn")),
    "limit_codes": ("單一會員一天最多查幾檔", "查過的可以再看，隔天重新計算。", "檔", (300, 500, 1000, 2000), lambda: _usage("limit")),
}


def _store():
    from state_store import store
    return store


def _clean(raw) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    s = raw.get("set") if isinstance(raw.get("set"), dict) else {}
    n = raw.get("notices") if isinstance(raw.get("notices"), list) else []
    return {"set": {k: s[k] for k in ITEMS if type(s.get(k)) is int and s[k] in ITEMS[k][3]},
            "notices": [x for x in n if isinstance(x, dict) and all(isinstance(x.get(k), str) for k in ("id", "t", "b", "until", "at"))][:KEEP]}


def _load(fresh: bool = False) -> Dict[str, Any]:
    now = time.monotonic()
    with _lock:
        if not fresh and _mem["v"] is not None and now - _mem["at"] < TTL:
            return _mem["v"]
    try:
        st, v = _store().read_meta(KEY)
    except Exception as e:
        st, v = "error", None
        logger.warning(f"site_settings: {type(e).__name__}")
    if st == "error" and fresh:
        raise RuntimeError("設定讀不到")
    with _lock:
        if st == "error":                              # 沿用上一次的，過幾秒再試
            _mem.update(at=now - TTL + RETRY, v=_mem["v"] if _mem["v"] is not None else _clean({}))
        else:
            _mem.update(at=now, v=_clean(v))
        return _mem["v"]


def get(k: str) -> int:
    return _load()["set"].get(k, ITEMS[k][4]())


def _day(now: Optional[float] = None) -> str:
    return datetime.fromtimestamp(now or time.time(), _TPE).strftime("%Y-%m-%d")


def notices(now: Optional[float] = None) -> List[Dict]:
    """現在要顯示給登入會員看的公告，新的在前。"""
    d = _day(now)
    return [{k: x[k] for k in ("id", "t", "b", "at")} for x in _load()["notices"] if x["until"] >= d][:NOTICE_MAX]


def view() -> Dict:
    cur, d = _load(), _day()
    return {"items": [{"k": k, "name": n, "d": t, "unit": u, "choices": sorted({*c, x()}), "v": cur["set"].get(k, x()), "base": x(), "changed": k in cur["set"]}
                      for k, (n, t, u, c, x) in ITEMS.items()],
            "notices": [{**x, "on": x["until"] >= d} for x in cur["notices"]], "today": d, "max": NOTICE_MAX}


def _save(change) -> Dict:
    """讀最新的一份、改、寫回；讀不到就不寫，不可蓋掉別的設定。"""
    with _lock_write:
        v = _clean(_load(True))
        out = change({"set": dict(v["set"]), "notices": list(v["notices"])})
        if _store().set_meta(KEY, out) is False:
            raise RuntimeError("設定沒有存成功")               # 不可畫面顯示已存、重啟後卻回到舊值
        with _lock:
            _mem.update(at=time.monotonic(), v=_clean(out))
    return view()


_lock_write = threading.Lock()


def put(k: str, v) -> Dict:
    if k not in ITEMS or type(v) is not int or v not in (*ITEMS[k][3], ITEMS[k][4]()):
        raise ValueError("沒有這個選項")
    if k == "limit_codes" and v < get("warn_codes") or k == "warn_codes" and v > get("limit_codes") > 0:
        raise ValueError("提醒的檔數不能比上限多")

    def go(s):
        s["set"].pop(k, None)
        if v != ITEMS[k][4]():
            s["set"][k] = v
        return s
    return _save(go)


def _text(v, n: int, lines: bool = False) -> str:
    s = "".join(c for c in str(v or "") if c >= " " or lines and c == "\n").strip()
    if len(s) > n:
        raise ValueError(f"最多 {n} 個字")
    return s


def post_notice(title, body, days) -> Dict:
    t, b = _text(title, 40), _text(body, 400, True)
    if not t or not b:
        raise ValueError("標題和內容都要填")
    if type(days) is not int or days not in (1, 3, 7, 14, 30):
        raise ValueError("請選擇顯示幾天")
    now = time.time()
    x = {"id": hashlib.sha256(f"{now}{t}{b}".encode()).hexdigest()[:12], "t": t, "b": b, "at": _day(now), "until": _day(now + (days - 1) * 86400)}

    def go(s):
        if sum(y["until"] >= x["at"] for y in s["notices"]) >= NOTICE_MAX:
            raise ValueError(f"同時最多 {NOTICE_MAX} 則，請先收回舊的")
        s["notices"] = [x, *s["notices"]][:KEEP]
        return s
    return _save(go)


def end_notice(nid) -> Dict:
    y = _day(time.time() - 86400)

    def go(s):
        if not any(x["id"] == nid and x["until"] > y for x in s["notices"]):
            raise ValueError("這一則已經沒有顯示了")
        s["notices"] = [{**x, "until": y} if x["id"] == nid else x for x in s["notices"]]
        return s
    return _save(go)
