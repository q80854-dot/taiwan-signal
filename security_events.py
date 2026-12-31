"""2026-12-27 資安觀察（站主專用）：記錄沒登入的異常請求、學習平常的量，給站主看。

這裡只觀察：不限速、不封鎖、不改任何現有防護。要不要擋由 security_block 決定（預設只觀察，站主開啟才會擋）。
辨識用的常見探測網址＝security_rules 的固定樣式加上 security_defs 的定義。SEC_AUTO=off 觀察、學習、阻擋全部停用。
- 只看沒帶有效登入的請求；會員與站主登入後的請求一律不計、不記（站主自己的動作另有操作紀錄）。
- 不保存原始來源位址：記憶體裡用每次啟動更換的隨機金鑰換成代號，資料庫只存每月換一次金鑰的代號，30 天後清掉。
- 事件只記規則、次數、時間；不記網址參數、瀏覽器字串。紀錄 180 天、每小時統計 90 天後刪除。
- 「平常值」用中位數與中位差計算，看得懂也查得到；站主按「誤報」只會記下來並產生建議，規則要改仍走 PR。
任何錯誤都不影響網站回應。
"""
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Dict, List, Optional

import security_block
import security_defs
import security_rules as R

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
SRC_MAX = 3000
EV_MAX = 1000                 # 等著寫進資料庫的事件最多這麼多筆（資料庫一直寫不進去時不可無限成長）
SWEEP = 30                    # 來源表滿了以後，最多每幾秒清一次過期的來源
DAY_ROWS = 500                # 事件一天最多存這麼多筆，超過只累計筆數
SRC_KEEP, ROW_KEEP, HOUR_KEEP = 30, 180, 90          # 天
META_LEARN = "sec_learn"
METRICS = {"n": ("沒登入的請求", "nc"), "bad": ("被拒絕的請求", "bad")}     # 名稱、統計欄位；學習與比較都用同一欄（nc＝同一來源最多計 600 次）
_DDL = """
    CREATE TABLE IF NOT EXISTS sec_hourly (hour TEXT, proc TEXT, data TEXT, PRIMARY KEY (hour, proc));
    CREATE TABLE IF NOT EXISTS sec_event (
        id TEXT PRIMARY KEY, at BIGINT, last_at BIGINT, lv TEXT, src TEXT, points INTEGER, rules TEXT, rver TEXT,
        verdict TEXT, verdict_at BIGINT DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS sec_event_at ON sec_event (at);
"""
_ready = {"ok": False}
_lock = threading.Lock()       # 每個請求都會用到：只包記憶體運算，不可包住資料庫讀寫
_flush_lock = threading.Lock()   # 一次只有一個 flush，較舊的內容才不會蓋掉較新的
_salt = secrets.token_bytes(32)
_sweep = {"at": 0.0}
_src: Dict[str, Dict] = {}     # 來源代號（_key）-> {"h": [(時間, 規則)], "own": {端點}, "ev": 進行中的事件, "at": 最後時間}
_hours: Dict[str, Dict] = {}   # 小時 -> 計數
_events: Dict[str, Dict] = {}  # 還沒寫進資料庫的事件
_day = {"d": "", "n": 0}
_PROC = f"{os.getpid()}-{secrets.token_hex(3)}"


def enabled() -> bool:
    return (os.environ.get("SEC_AUTO") or "").strip().lower() != "off"


def _store():
    from state_store import SecureStore, store
    return SecureStore(store)      # 12/27：安全寫入一定真的試一次（state_store.must_try）


def _conn():
    if not _ready["ok"]:
        with _store()._conn() as c:
            c.executescript(_DDL)
        _ready["ok"] = True
    return _store()._conn()


def _code(ip: str, now: float) -> str:
    """來源代號：每個月換金鑰的雜湊，不能還原成位址，也不能跨月串起來。"""
    import members
    k = hmac.new(members._key(), ("sec-src|" + datetime.fromtimestamp(now, TPE).strftime("%Y-%m")).encode(), hashlib.sha256).digest()
    return hmac.new(k, ip.encode(), hashlib.sha256).hexdigest()[:12]


def _key(ip: str) -> str:
    """記憶體裡用的代號：金鑰隨機產生、不保存，重啟就換。"""
    return hashlib.blake2b(ip.encode(), key=_salt, digest_size=12).hexdigest()


def _hour(now: float) -> str:
    return datetime.fromtimestamp(now, TPE).strftime("%Y-%m-%d %H")


# ───────── 記錄（每個請求呼叫，只動記憶體）─────────

def _who() -> str:
    """"" ＝沒登入；"skip" ＝不看（有有效或剛過期的登入、登入功能沒開）；"bad" ＝登入憑證簽章不對。"""
    import members
    from flask import request
    if not members.enabled():
        return "skip"
    tok = request.cookies.get(members.COOKIE, "")
    if not tok:
        return ""
    if members.unsign(tok):
        return "skip"
    body, _, sig = tok.rpartition(".")
    good = hmac.new(members._key(), body.encode(), hashlib.sha256).hexdigest()
    return "skip" if hmac.compare_digest(sig.encode(), good.encode()) else "bad"


def _classify(status: int) -> List[str]:
    import protect
    from flask import request
    p, rule = request.path, request.url_rule.rule if request.url_rule is not None else None
    if rule is None and (R.is_probe(p) or security_defs.match(p)):
        return ["R1"]
    if not p.startswith(("/api/", "/auth/")):
        return []
    if status == 429:
        return ["R7"]
    if rule is None:
        return ["R2"] if p.startswith("/api/") else []
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        import urllib.parse
        og = request.headers.get("Origin")
        if status in (401, 403) and (request.headers.get("X-TS") != "1" or (og and urllib.parse.urlparse(og).netloc != request.host)):
            return ["R5"]
        return []
    if status == 400:
        return ["R6"]
    if status in (401, 403) and rule not in protect.MEMBER_GET_RULES and rule not in R.PUBLIC_GET:
        return ["R3"]
    return []


def note(status: int, now: Optional[float] = None) -> None:
    """protect.after 呼叫：每個回應一次。"""
    try:
        if not enabled():
            return
        import protect
        import security_selftest
        from flask import request
        if request.environ.get(security_selftest.MARK):
            return
        hits = _classify(status)
        p, gone = request.path, request.url_rule is None and status == 404
        data = bool(hits) or p.startswith(("/api/", "/auth/"))
        if not data and not gone:
            return
        who = _who()
        if who == "skip":
            return
        if who == "bad":
            hits = hits + ["R4"]
        now = now or time.time()
        ip = protect._ip()
        d = security_defs.learned(p) if "R1" in hits else ""
        if gone:                                  # 本站沒有的網址：留給定義學習（只記去掉參數的路徑）
            security_defs.saw(_key(ip), ip, p, "R1" in hits and not d, now)
        if not data:
            return
        with _lock:
            _count(ip, status, now)
            own = request.url_rule.rule if hits and "R3" in hits else "def:" + d if d else None
            _add(ip, hits, own, now)
    except Exception as e:
        logger.debug(f"security_events note: {type(e).__name__}")


def note_login_fail(now: Optional[float] = None) -> None:
    """Google 登入沒有完成、而且還不知道是誰（知道是哪位會員的不記在這裡）。"""
    try:
        if enabled():
            import protect
            with _lock:
                _add(protect._ip(), ["R8"], None, now or time.time())
    except Exception as e:
        logger.debug(f"security_events login: {type(e).__name__}")


def _new_hour(now: float) -> Dict:
    return {"n": 0, "bad": 0, "over": 0, "codes": {}, "rules": {}, "hi": 0, "wb": 0, "wl": 0, "by": {}, "td": _trading(now)}     # wb、wl：見 security_block


def _trading(now: float) -> int:
    d = datetime.fromtimestamp(now, TPE)
    try:
        import config
        return int(d.weekday() < 5 and d.strftime("%Y-%m-%d") not in config.TW_MARKET_HOLIDAYS.get(d.year, ()))
    except Exception:
        return int(d.weekday() < 5)


def _bucket(now: float) -> Dict:
    h = _hour(now)
    if h not in _hours:
        for k in sorted(_hours)[:-3]:            # 記憶體最多留 4 個小時（正常每 10 分鐘就會寫出去）
            _hours.pop(k, None)
        _hours[h] = _new_hour(now)
    return _hours[h]


def _count(ip: str, status: int, now: float) -> None:
    b = _bucket(now)
    b["n"] += 1
    b["codes"][str(status)] = b["codes"].get(str(status), 0) + 1
    if status >= 400 and status != 401:
        b["bad"] += 1
    k = _key(ip)
    if k in b["by"] or len(b["by"]) < SRC_MAX:
        b["by"][k] = b["by"].get(k, 0) + 1


def _drop_old(now: float) -> None:
    for k in [k for k, v in _src.items() if now - v["at"] > R.WINDOW]:
        _src.pop(k, None)


def _add(ip: str, hits: List[str], own: Optional[str], now: float) -> None:
    if not hits:
        return
    key = _key(ip)
    s = _src.get(key)
    if s is None:
        if len(_src) >= SRC_MAX and abs(now - _sweep["at"]) >= SWEEP:
            _sweep["at"] = now
            _drop_old(now)
        if len(_src) >= SRC_MAX:
            _bucket(now)["over"] += 1
            return
        s = _src[key] = {"h": [], "own": {}, "ev": None, "at": now}
    s["at"] = now
    s["h"] = [x for x in s["h"] if now - x[0] <= R.WINDOW][-120:]
    s["own"] = {k: t for k, t in s["own"].items() if now - t <= R.WINDOW}
    b = _bucket(now)
    for r in hits:
        b["rules"][r] = b["rules"].get(r, 0) + 1
        if own and r in ("R3", "R1"):              # 同一個站主端點、同一條學到的定義只算一次（重新整理打錯的網址不會累加）
            if own in s["own"]:
                continue
            s["own"][own] = now
        s["h"].append((now, r))
    cnt: Dict[str, int] = {}
    for _, r in s["h"]:
        cnt[r] = cnt.get(r, 0) + 1
    if "R7" in cnt:                                 # 每 10 次算 1 次
        cnt["R7"] //= 10
    total, by = R.score(cnt.items())
    lv = R.level(total, by)
    ev = s["ev"]
    if ev and now - ev["last_at"] > R.WINDOW:
        ev = s["ev"] = None
    if not lv:
        return
    if len(_events) >= EV_MAX and (ev is None or ev["id"] not in _events):
        b["over"] += 1
        return
    if ev is None:
        d = datetime.fromtimestamp(now, TPE).strftime("%Y-%m-%d")
        if _day["d"] != d:
            _day.update(d=d, n=0)
        if _day["n"] >= DAY_ROWS:
            b["over"] += 1
            return
        _day["n"] += 1
        ev = s["ev"] = {"id": secrets.token_hex(8), "at": now, "last_at": now, "lv": lv, "src": _code(ip, now), "points": 0, "rules": {}, "defs": []}
    if lv == "high":
        ev["lv"] = "high"
    if ev["lv"] == "high" and ev.get("hi") != _hour(now):       # 跨到下一個小時還在持續：那個小時也不拿來學平常值
        ev["hi"] = _hour(now)
        b["hi"] += 1
    ev["last_at"] = now
    ev["points"] = max(ev["points"], total)
    ev["rules"] = {k: max(v, ev["rules"].get(k, 0)) for k, v in {**ev["rules"], **by}.items()}
    ev["defs"] = sorted(set(ev["defs"]) | {k[4:] for k in s["own"] if k.startswith("def:")})[:20]
    _events[ev["id"]] = ev
    if lv == "high":
        security_block.add(key, ip, ev["id"], now)


# ───────── 寫入、清理 ─────────

def flush(now: Optional[float] = None) -> int:
    """每 10 分鐘：把計數與事件寫進資料庫。寫不進去就留在記憶體，下次再寫。"""
    with _flush_lock:
        return _flush(now or time.time())


def _flush(now: float) -> int:
    cap = R.LEARN["per_source"]
    with _lock:
        hrs = {h: {**{k: v for k, v in b.items() if k != "by"}, "src": len(b["by"]), "nc": sum(min(v, cap) for v in b["by"].values()),
                   "codes": dict(b["codes"]), "rules": dict(b["rules"])} for h, b in _hours.items()}
        evs = [dict(e, rules=dict(e["rules"])) for e in _events.values()]
        _drop_old(now)
    if not hrs and not evs:
        return 0
    with _conn() as c:
        for h, d in hrs.items():
            c.execute("INSERT INTO sec_hourly (hour, proc, data) VALUES (?, ?, ?) ON CONFLICT (hour, proc) DO UPDATE SET data=EXCLUDED.data",
                      (h, _PROC, json.dumps(d, ensure_ascii=False)))
        for e in evs:
            c.execute("INSERT INTO sec_event (id, at, last_at, lv, src, points, rules, rver, verdict, verdict_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 0) "
                      "ON CONFLICT (id) DO UPDATE SET last_at=EXCLUDED.last_at, lv=EXCLUDED.lv, points=EXCLUDED.points, rules=EXCLUDED.rules",
                      (e["id"], int(e["at"]), int(e["last_at"]), e["lv"], e["src"], e["points"],
                       json.dumps({**e["rules"], **({"_defs": e["defs"]} if e["defs"] else {})}), R.EXPECTED_HASH))
    cur = _hour(now - 120)                    # 整點剛過時晚到的請求還會記到上一個小時，等 2 分鐘再移出記憶體
    with _lock:
        for h in [h for h in hrs if h < cur]:
            _hours.pop(h, None)
        for e in evs:
            live = _events.get(e["id"])
            if live and live["last_at"] == e["last_at"]:
                _events.pop(e["id"], None)
    return len(evs)


def purge(now: Optional[float] = None) -> None:
    now = now or time.time()
    with _conn() as c:
        c.execute("UPDATE sec_event SET src = '' WHERE src <> '' AND last_at < ?", (int(now - SRC_KEEP * 86400),))
        c.execute("DELETE FROM sec_event WHERE at < ?", (int(now - ROW_KEEP * 86400),))
        c.execute("DELETE FROM sec_hourly WHERE hour < ?", (_hour(now - HOUR_KEEP * 86400),))
    security_defs.purge(now)


# ───────── 學習平常值 ─────────

def _rows(a: float, b: float) -> Dict[str, Dict]:
    """[a, b) 之間每小時的統計；同一小時有多個程序時相加。"""
    out: Dict[str, Dict] = {}
    with _conn() as c:
        rows = c.execute("SELECT hour, data FROM sec_hourly WHERE hour >= ? AND hour < ? ORDER BY hour", (_hour(a), _hour(b))).fetchall()
    for r in rows:
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        o = out.setdefault(r["hour"], {"n": 0, "nc": 0, "bad": 0, "src": 0, "hi": 0, "over": 0, "td": d.get("td", 1), "rules": {}})
        for k in ("n", "nc", "bad", "src", "hi", "over"):
            o[k] += int(d.get(k) or 0)
        for k, v in (d.get("rules") or {}).items():
            o["rules"][k] = o["rules"].get(k, 0) + int(v)
    return out


def threshold(xs: List[int], floor: float) -> Dict:
    """中位數＋6 倍離散程度；離散程度取「中位差」與「中位數一成」較大者。"""
    m = median(xs)
    mad = median([abs(x - m) for x in xs])
    return {"med": m, "raw": max(m + R.LEARN["k"] * max(1.4826 * mad, 0.1 * m, 1), floor), "samples": len(xs)}


def learn(now: Optional[float] = None) -> Dict:
    """每天一次：重算每個時段的平常值。出現「高」事件的小時不拿來學；門檻一週最多升兩成、最多到第一次的 3 倍。"""
    now = now or time.time()
    L = R.LEARN
    prev = _store().get_meta(META_LEARN, None)
    prev = prev.get("slots") if isinstance(prev, dict) else {}
    by: Dict[str, List[Dict]] = {}
    for h, d in _rows(now - L["days"] * 86400, now - L["delay_h"] * 3600).items():
        if not d["hi"] and not d["over"]:
            by.setdefault(f"{'t' if d['td'] else 'h'}{h[-2:]}", []).append(d)
    slots = dict(prev or {})
    for k, rows in by.items():
        rows = rows[-L["max_samples"]:]
        if len(rows) < L["min_samples"]:
            continue
        old, new = slots.get(k) or {}, {}
        for m, (_name, col) in METRICS.items():
            t, o = threshold([r[col] for r in rows], L["floor"][m]), old.get(m) or {}
            base, ref, ref_at = o.get("base") or t["raw"], o.get("ref") or t["raw"], o.get("ref_at") or now
            thr = max(min(t["raw"], ref * L["week_up"], base * L["max_up"]), L["floor"][m])
            if now - ref_at >= 7 * 86400:
                ref, ref_at = thr, now
            new[m] = {"med": t["med"], "thr": round(thr), "samples": t["samples"], "base": base, "ref": ref, "ref_at": ref_at}
        slots[k] = new
    _store().set_meta(META_LEARN, {"at": now, "slots": slots})
    return slots


def usual(now: Optional[float] = None) -> Dict:
    """上一個整點小時和平常比。樣本不夠時 ready=False。"""
    now = now or time.time()
    a = now - 3600
    cur = _rows(a, now).get(_hour(a))
    v = _store().get_meta(META_LEARN, None)
    s = ((v or {}).get("slots") or {}).get(f"{'t' if _trading(a) else 'h'}{_hour(a)[-2:]}") if isinstance(v, dict) else None
    out = {"hour": _hour(a), "ready": bool(s), "slots": len((v or {}).get("slots") or {}) if isinstance(v, dict) else 0, "rows": []}
    for m, (name, col) in METRICS.items():
        x, o = (cur or {}).get(col), (s or {}).get(m) or {}
        out["rows"].append({"name": name, "now": x, "all": (cur or {}).get(m), "usual": o.get("med"), "limit": o.get("thr"), "samples": o.get("samples"),
                            "over": bool(o and x is not None and x > o["thr"])})
    return out


# ───────── 給面板與週報 ─────────

def _ev(r) -> Dict:
    d = dict(r)
    try:
        by = json.loads(d["rules"] or "{}")
    except ValueError:
        by = {}
    by.pop("_defs", None)
    return {"id": d["id"], "at": d["at"], "last_at": d["last_at"], "lv": d["lv"], "lv_name": R.LEVEL_NAMES.get(d["lv"], "—"),
            "src": (d["src"] or "")[:4].upper(), "points": d["points"], "verdict": d["verdict"] or "", "keys": list(by),
            "rules": [R.RULES[k]["name"] for k in sorted(by, key=lambda k: -by[k]) if k in R.RULES]}


def events(a: float, b: float, limit: int = 50) -> List[Dict]:
    with _conn() as c:
        return [_ev(r) for r in c.execute("SELECT * FROM sec_event WHERE at >= ? AND at < ? ORDER BY at DESC LIMIT ?",
                                          (int(a), int(b), int(limit))).fetchall()]


def counts(a: float, b: float) -> Dict:
    with _conn() as c:
        rows = c.execute("SELECT lv, COUNT(*) AS n FROM sec_event WHERE at >= ? AND at < ? GROUP BY lv", (int(a), int(b))).fetchall()
        fp = c.execute("SELECT COUNT(*) AS n FROM sec_event WHERE at >= ? AND at < ? AND verdict = 'fp'", (int(a), int(b))).fetchone()["n"]
    d = {r["lv"]: int(r["n"]) for r in rows}
    return {"notice": d.get("notice", 0), "high": d.get("high", 0), "fp": int(fp)}


def mark_fp(eid: str, now: Optional[float] = None) -> bool:
    """站主說這筆是誤報：記下來、解除這個來源、停用造成這筆的學到定義。固定規則與內建定義不改，只提出建議（advice）。"""
    flush(now)
    eid = str(eid)[:32]
    with _conn() as c:
        r = c.execute("SELECT rules FROM sec_event WHERE id = ? AND verdict = ''", (eid,)).fetchone()
    if r is None:
        return False
    ids = json.loads(r["rules"] or "{}").get("_defs") or []
    if ids:                                       # 先停用再記：停用沒成功就丟例外，站主可以再按一次
        security_defs.disable(ids, now)
    with _conn() as c:
        ok = int(c.execute("UPDATE sec_event SET verdict = 'fp', verdict_at = ? WHERE id = ? AND verdict = ''",
                           (int(now or time.time()), eid)).rowcount or 0) > 0
    security_block.release(eid)
    return ok


def advice(now: Optional[float] = None) -> List[str]:
    """近 30 天同一規則被判誤報 3 次以上 → 建議檢討（要改規則仍需站主同意並走 PR）。"""
    now = now or time.time()
    with _conn() as c:
        rows = c.execute("SELECT * FROM sec_event WHERE verdict = 'fp' AND verdict_at >= ?", (int(now - 30 * 86400),)).fetchall()
    n: Dict[str, int] = {}
    for r in rows:
        for k in _ev(r)["keys"]:
            n[k] = n.get(k, 0) + 1
    return [f"「{R.RULES[k]['name']}」30 天內有 {v} 次被你判為誤報，建議檢討這條規則" for k, v in sorted(n.items()) if v >= 3 and k in R.RULES]


def panel(now: Optional[float] = None) -> Dict:
    now = now or time.time()
    if not enabled():
        return {"on": False}
    flush(now)
    return {"on": True, "block": security_block.on(), "today": counts(now - 86400, now + 1), "events": events(now - 7 * 86400, now + 1, 12), "usual": usual(now),
            "advice": advice(now), "rules": [{"name": r["name"], "fp": r["fp"]} for r in R.RULES.values()]}
