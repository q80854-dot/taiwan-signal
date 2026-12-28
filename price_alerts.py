"""到價提醒的判斷層（2026-12-27）：要抓哪些代號、當日高低怎麼判斷、檢查落後幾秒、每段延遲多久。

- 只處理「代號」與「價格門檻」，不知道是誰設的；日誌與狀態只有檔數、秒數，不含代號與帳號。
- 抓取在 realtime.hot_refresh（提醒清單那一段），寫通知在 members.check_member_alerts。
- 狀態都在記憶體：重啟後第一次看到的報價只當基準，不拿來判斷「剛剛碰到」。

當日高低的規則（observe、touched）：
1. 只和「同一個來源、同一天」先前看過的高低比；換來源、換日都重新建立基準，不同來源的高低不混用。
2. 高點變高（或低點變低）時，累計成交量必須同時增加（來源沒給量就看成交時間有沒有往前），而且高低要包住看過的成交價；
   不符合就不發、只記件數。各來源的高低欄是否含試撮價沒有查證過，這一條用來擋「沒有成交、高低卻變動」。
3. 開盤前與收盤集合競價（13:24:30 起）不判斷高低。
4. 基準要在設定提醒之後才看到；設定之前就到過的不算。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("price_alerts")

ROTATE = 0.2                 # 超過上限時，保留兩成名額給最久沒排到的
_OPEN, _HL_END = 9 * 3600, 13 * 3600 + 24 * 60 + 45      # 高低判斷的時段（最後一輪 13:24:15 開始抓）
# 各來源報價最多可能落後幾秒：和「活躍股落後 10 分鐘就不收」同一個數字（寧可晚一點開始判斷，不誤報）。
# 12/28（找錯，審查 6）：MIS 原本只抓 180 秒，但熱報價容許落後到 600 秒，設定前的高點可能被算成設定後碰到
_LAG = {"mis": 600, "cnyes": 600, "yahoo": 600}
KEEP_DAYS = 400

_lock = threading.Lock()
_codes: Dict[str, Dict] = {}         # 今天還沒通知的門檻：{代號: {"mk": 市場, "up": [價…], "down": [價…]}}，沒有帳號
_px: Dict[str, float] = {}           # 各代號最近一次取得的成交價（算離門檻多遠）
_asked: Dict[str, float] = {}        # 各代號上次排進清單的時間（輪流用）
_track: Dict[Tuple[str, str], Dict] = {}   # (代號, 來源) → 今天看過的高低、量、成交時間、開始抓的時間
_tick: Dict[str, Tuple[int, float]] = {}   # 各代號今天採用過的最新成交（時間秒, 累計張數）：之後拿到更舊的不再拿來判斷
_seen: Dict[str, float] = {}         # 各代號最近一次有效報價是台北當天第幾秒開始抓的
_stat: Dict = {"day": None, "checked": None, "unsure": 0, "reset": 0}

# 掛點：通知設定與手機推播由另一個模組接上，預設什麼都不做。
#   want(sub) -> bool           這位會員要不要收到價提醒（False 就不發、也不記觸發）
#   in_tx(conn, sub, nid, day)  和通知同一個資料庫交易內要一起寫的東西；失敗時整則一起回復，下一輪再試
#   after(subs)                 這一輪通知都寫好之後（例如送手機推播）；失敗不影響已寫好的站內通知
HOOKS: Dict[str, Optional[Callable]] = {"want": None, "in_tx": None, "after": None}


def hook(name: str, *args, default=None):
    fn = HOOKS.get(name)
    return default if fn is None else fn(*args)


def _rt():
    import realtime
    return realtime


def now_sec() -> int:
    r = _rt()
    return r._dsec(r.now_tpe())


def day_sec(epoch: float) -> float:
    """時間戳 → 台北當天第幾秒（以現在的台北時間往回推）。"""
    return now_sec() - (_rt().time.time() - float(epoch))


def _roll(day: str) -> None:
    """（持有 _lock）換日：基準、落後秒數與件數重新開始。"""
    if _stat["day"] != day:
        _track.clear()
        _seen.clear()
        _tick.clear()
        _stat.update(day=day, checked=None, unsure=0, reset=0)


def roll(day: str) -> None:
    with _lock:
        _roll(day)


# ───────── 要抓哪些代號 ─────────
def publish(rows: Iterable[Tuple[str, str, str, float]]) -> None:
    """用資料庫目前的提醒整份換掉清單。rows＝(代號, 市場, "up"／"down", 門檻)，只放今天還沒通知的方向；同代號同價只留一份。"""
    new: Dict[str, Dict] = {}
    for code, mk, way, price in rows:
        d = new.setdefault(code, {"mk": mk, "up": [], "down": []})
        if price not in d[way]:
            d[way].append(price)
    with _lock:
        _codes.clear()
        _codes.update(new)
        for d in (_px, _asked, _seen):
            for c in [c for c in d if c not in new]:
                d.pop(c, None)
        # _tick 留到換日才清：今天已通知的代號離開清單後，較舊的報價不可讓它重新等待（12/28 獨立複查 14）
        for k in [k for k in _track if k[0] not in new]:
            _track.pop(k, None)


def note_set(code: str, market: str, up: Optional[float], down: Optional[float]) -> None:
    """剛設好的提醒立刻排進下一輪，不等下一次讀資料庫。"""
    with _lock:
        d = _codes.setdefault(code, {"mk": market or "TSE", "up": [], "down": []})
        for way, p in (("up", up), ("down", down)):
            if p and p not in d[way]:
                d[way].append(p)


def _urgency(code: str, d: Dict, now: float) -> Optional[float]:
    """（持有 _lock）越小越該先問：離最近門檻的距離 ÷ √(多久沒看)。已在門檻外是 0；還沒有價格是 None。"""
    p = _px.get(code)
    if not p:
        return None
    gap = min([max(0.0, (t - p) / p) for t in d["up"]] + [max(0.0, (p - t) / p) for t in d["down"]], default=1.0)
    return gap / max(30.0, now - _seen.get(code, _OPEN)) ** 0.5


def choose(have: Iterable[str] = ()) -> List[Tuple[str, str]]:
    """這一輪要抓的提醒代號 [(代號, 市場)]；have（這一輪已有報價的）不佔名額。
    超過上限時八成給最可能碰到門檻的（離得近、又久沒看），兩成給最久沒排到的（從沒取得價格的排最前面）。"""
    limit = _rt().HOT_ALERT_MAX
    have, now, t = set(have), now_sec(), time.time()
    with _lock:
        todo = [c for c in _codes if c not in have]
        if len(todo) > limit:
            u = {c: _urgency(c, _codes[c], now) for c in todo}
            first = sorted((c for c in todo if u[c] is not None), key=lambda c: (u[c], c))[:limit - int(limit * ROTATE)]
            left = set(todo) - set(first)
            todo = first + sorted(left, key=lambda c: (_asked.get(c, 0.0), u[c] is not None, c))[:limit - len(first)]
        for c in todo:
            _asked[c] = t
        return [(c, _codes[c]["mk"]) for c in todo]


# ───────── 當日高低 ─────────
def _inside(h: float, l: float, vals) -> bool:
    return all(l - 1e-6 <= v <= h + 1e-6 for v in vals if v)


def observe(code: str, src: str, q: Dict, at: float, day: str) -> None:
    """記下一筆已通過檢查的報價。at＝開始抓的時間（台北當天第幾秒）。q：price／open／high／low／volume_lots／time。"""
    r = _rt()
    num = r._num
    price, t = num(q.get("price")), r.hms_sec(q.get("time"))
    if not price:
        return
    now = now_sec()
    with _lock:
        _roll(day)
        if at >= _seen.get(code, 0):
            _px[code], _seen[code] = price, at
        h, l, v = num(q.get("high")), num(q.get("low")), num(q.get("volume_lots"))
        if not h or not l or t is None or not (_OPEN <= t < 13 * 3600 + 25 * 60) or not (_OPEN <= now < _HL_END):
            return
        if not _inside(h, l, (price, num(q.get("open")))):
            return
        old = _track.get((code, src))
        if old and (t < old["t"] or (v is not None and old["v"] is not None and v < old["v"])):
            return                                              # 比已看過的舊（快照比熱報價慢抓到）：不倒退
        if old is None or h < old["h"] or l > old["l"] or not _inside(h, l, (old["pmax"], old["pmin"])):
            if old is not None:
                _stat["reset"] += 1                             # 來源把高低改小了（更正）：以新的為基準
            # 今天第一次看到：只當基準。若高低已到過門檻，touched 會記一件「無法確認」
            _track[(code, src)] = {"h": h, "l": l, "v": v, "t": t, "at": at, "pmax": price, "pmin": price,
                                   "up": _move(h, None, t, None, False), "down": _move(l, None, t, None, False)}
            return
        traded = v > old["v"] if v is not None and old["v"] is not None else t > old["t"]
        new = {"h": h, "l": l, "v": v, "t": t, "at": at, "pmax": max(price, old["pmax"]), "pmin": min(price, old["pmin"]),
               "up": old["up"], "down": old["down"]}
        if h > old["h"]:
            new["up"] = _move(h, old["t"], t, old["at"], traded)
        if l < old["l"]:
            new["down"] = _move(l, old["t"], t, old["at"], traded)
        _track[(code, src)] = new


def behind(code: str, t: Optional[int], vol, day: str, src: str = "") -> bool:
    """這一筆比今天已採用過的成交還舊嗎（來源切換時會發生）。不舊就記下來。時間較新但累計張數明顯較少的不記、也不算舊。"""
    with _lock:
        _roll(day)
        old = _tick.get(code)
        if t is None:
            return old is not None
        v = float(vol or 0)
        if old and t < old[0]:
            # 同一來源：較舊的時間配較多的量，先前那筆不可信，照用這一筆；不同來源的張數算法不同，只看成交時間
            return not (old[2] == src and v > old[1] + 1)
        if not old or old[2] != src or v + 1 >= old[1]:
            _tick[code] = (t, v, src)
        return False


def _move(level, t0, t1, at0, ok) -> Dict:
    return {"level": level, "t0": t0, "t1": t1, "at0": at0, "ok": ok, "counted": False}


def touched(code: str, way: str, price: float, set_sec: Optional[int]) -> Optional[Dict]:
    """兩次抽樣之間高點（或低點）有沒有碰到門檻。set_sec＝今天幾秒時設定的；今天開盤前就設好的傳 None。
    成立回 {"t0", "t1", "src"}（碰到的時間在這兩筆成交之間）；無法確認的只記件數、回 None。"""
    with _lock:
        for src in _LAG:
            m = (_track.get((code, src)) or {}).get(way)
            if not m or not (m["level"] >= price if way == "up" else m["level"] <= price):
                continue
            if m["t0"] is None:                                 # 今天第一次看到就已經到過：不知道何時、也無從核對
                if set_sec is None:
                    _unsure(m)
                continue
            if set_sec is not None and not (m["t0"] >= set_sec or m["at0"] >= set_sec + _LAG[src]):
                continue                                        # 基準可能早於設定的時間：不能說是設定之後才碰到
            if not m["ok"]:
                _unsure(m)
                continue
            return {"t0": m["t0"], "t1": m["t1"], "src": src}
    return None


def _unsure(m: Dict) -> None:
    if not m["counted"]:
        m["counted"] = True
        _stat["unsure"] += 1


# ───────── 延遲紀錄與站主狀態 ─────────
# 只存彙總：每天、每種判斷方式、每一段、每個秒數區間有幾則；沒有單則紀錄，更沒有代號與帳號。
DDL = """
        CREATE TABLE IF NOT EXISTS alert_latency (
            day TEXT, how TEXT, seg TEXT, sec INTEGER, n INTEGER, PRIMARY KEY (day, how, seg, sec)
        );
"""
SEGS = ("recv", "judge", "write", "total")      # 成交→收到、收到→判斷、判斷→寫好通知、成交→寫好通知


def _bucket(s: float) -> int:
    """秒數往上歸到區間上界：5 分鐘內每 5 秒一格，之後每分鐘一格。"""
    s = max(0, s)
    step = 5 if s <= 300 else 60
    return int(-(-s // step) * step)


def record(store, day: str, items: List[Tuple[str, float, float, float, float]]) -> None:
    """items＝[(how, 成交, 收到, 判斷, 寫好)]，時間都是台北當天第幾秒。how：price（目前已到）、range（盤中曾到；成交時間取前一筆
    看過的成交，所以秒數是上限）。失敗不影響通知。"""
    if not items:
        return
    try:
        import datetime as dt
        old = (dt.date.fromisoformat(day) - dt.timedelta(days=KEEP_DAYS)).isoformat()
        with store._conn() as conn:
            for how, t, got, judged, wrote in items:
                for seg, s in zip(SEGS, (got - t, judged - got, wrote - judged, wrote - t)):
                    conn.execute("INSERT INTO alert_latency (day, how, seg, sec, n) VALUES (?, ?, ?, ?, 1) "
                                 "ON CONFLICT (day, how, seg, sec) DO UPDATE SET n=alert_latency.n+1", (day, how, seg, _bucket(s)))
            conn.execute("DELETE FROM alert_latency WHERE day<?", (old,))
    except Exception as e:
        logger.warning(f"到價提醒延遲紀錄寫入失敗 {type(e).__name__}")


def latency(store, day: str, seg: str = "total") -> Dict:
    """某一天某一段的延遲：則數、P50、P95、最久（區間上界）。沒有資料時秒數是 None，不補 0。"""
    with store._conn() as conn:
        rows = [(int(r["sec"]), int(r["n"])) for r in conn.execute(
            "SELECT sec, SUM(n) AS n FROM alert_latency WHERE day=? AND seg=? GROUP BY sec ORDER BY sec", (day, seg)).fetchall()]
    n = sum(k for _s, k in rows)
    out = {"n": n, "p50": None, "p95": None, "max": rows[-1][0] if rows else None}
    for key, need in (("p50", n * 0.5), ("p95", n * 0.95)):
        acc = 0
        for s, k in rows:
            acc += k
            if acc >= need:
                out[key] = s
                break
    return out


def checked() -> None:
    with _lock:
        _stat["checked"] = now_sec()


def status() -> Dict:
    """站主看的檢查狀態：只有檔數與秒數。behind＝距離上次開始抓到有效報價幾秒；none＝今天還沒取得成交價的檔數。"""
    r = _rt()
    n = r.now_tpe()
    now, day = r._dsec(n), n.strftime("%Y-%m-%d")
    active = r.hot_window(n) or r.alert_close_window(n)
    with _lock:
        _roll(day)
        ages = sorted(max(0, round(now - _seen[c])) for c in _codes if c in _seen)
        return {"active": active, "codes": len(_codes), "none": len(_codes) - len(ages),
                "behind50": ages[len(ages) // 2] if ages else None, "behind_max": ages[-1] if ages else None,
                "over120": sum(a > 120 for a in ages),
                "last_check": None if _stat["checked"] is None else max(0, now - _stat["checked"]),
                "unsure": _stat["unsure"], "reset": _stat["reset"]}


def status_text() -> str:
    s = status()
    tail = f"；高低價無法確認而沒發 {s['unsure']} 件" if s["unsure"] else ""
    if not s["active"]:
        return "非交易時段，不檢查" + tail
    last = "還沒檢查過" if s["last_check"] is None else f"{s['last_check']} 秒前檢查"
    if not s["codes"]:
        return f"目前沒有待檢查的提醒（{last}）"
    if s["behind50"] is None:
        return f"{s['codes']} 檔都還沒取得今天的成交價（{last}）"
    return (f"落後中位數 {s['behind50']} 秒、最久 {s['behind_max']} 秒；{s['codes']} 檔中 {s['over120']} 檔超過 120 秒、"
            f"{s['none']} 檔還沒有今天的成交價（{last}）" + tail)


def reset() -> None:
    """清掉記憶體狀態（測試用）。"""
    with _lock:
        for d in (_codes, _px, _asked, _track, _seen):
            d.clear()
        _stat.update(day=None, checked=None, unsure=0, reset=0)
