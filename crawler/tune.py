"""自動調整抓取時間（2026-12-31，OPS-1231-ENGINE-TUNE）。

只調「幾點開始試、最多等幾秒」，不碰用哪個來源、哪個數字，也不碰任何門檻。能調的項目、上下限、每次幅度都寫在 PARAMS，
學習程式只能在裡面選；要改 PARAMS 或 RULES 必須走 PR，連同 EXPECTED_HASH 一起換（tests/test_engine_tune_1231.py 會擋）。

做法：每天凌晨看一次紀錄 → 夠清楚才動一項、動一格 → 滿 5 個交易日用同一份紀錄比前後 → 變差或沒有比較好就退回，停 20 個交易日。
資料庫無法讀取、紀錄不足、計算出錯，一律用程式原本的固定值。

沒有列入的項目：
  盤中即時報價   節流與冷卻是和來源約定的上限，不調。
  三大法人       15:00 就開始試，已遠早於平常公布時間，再早只會白試。
  外資買賣超金額 抓取程式依「應有日期」取資料，提早問只會拿到前一天。
  收盤行情       會連動整份股票清單與 15:30 的定案流程。
  其他主機的等待秒數  都有備援來源，等更久反而較晚換到備援。
  忙線時段的試抓間隔  掃描用的資料不可放寬；不給掃描用的那一項由開始時間處理。
"""
import hashlib
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from .baseline import _median

logger = logging.getLogger(__name__)
META = "engine_tune"
MODES = {"off": "關閉", "suggest": "只建議", "auto": "自動"}

# kind start：幾點開始試（台北分鐘），fixed 等於 freshness.fixed_try；wait：背景工作最多等幾秒，fixed 等於 engine.client.HOST_READ。
# to 是唯一允許的方向。scan＝掃描會用到，只准提早。
PARAMS: Dict[str, Dict] = {
    "start:margin": {"kind": "start", "name": "融資餘額：開始試抓時間", "item": "margin", "fixed": 1290, "to": 1260, "step": 10, "scan": True},
    "start:taifex": {"kind": "start", "name": "期貨三大法人：開始試抓時間", "item": "taifex_futures", "fixed": 890, "to": 870, "step": 10, "scan": True},
    "start:foreign_holding": {"kind": "start", "name": "外資持股比率：開始試抓時間", "item": "foreign_holding", "fixed": 1080, "to": 1200, "step": 60, "scan": False},
    "wait:www.tpex.org.tw": {"kind": "wait", "name": "櫃買中心：背景抓取最多等幾秒", "host": "www.tpex.org.tw", "fixed": 30, "to": 40, "step": 5, "scan": True},
}
RULES = {"need": 10, "hits": 8, "judge": 5, "gap": 5, "off": 20, "give_up": 15, "look": 45,      # 交易日數；look 是日曆日
         "later_min": 5, "gain_min": 3, "poll_slack": 4, "margin_min": 40, "tries_ratio": 0.8, "fail_add": 1.0, "fail_ratio": 0.2,
         "to_days": 3, "to_n": 3, "near": 0.7, "near_days": 2, "rate_add": 0.01, "rate_ratio": 0.9, "first_ok": 2}
KEEP = 200
TTL, RETRY = 300.0, 30.0

_wlock = threading.Lock()
_mem: Dict = {"at": 0.0, "v": None, "bad": False}
_ran = {"day": None}
_mlock = threading.Lock()                                      # 只護 _mem 的更新；不可在裡面讀寫資料庫


def limits_hash() -> str:
    return hashlib.sha256(json.dumps([PARAMS, RULES], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


EXPECTED_HASH = "3fc8a5adee49"        # PARAMS、RULES 任何一個值改了就要一起換，並附站主核准


# ── 目前狀態 ──
def forced_off() -> bool:
    return os.environ.get("ENGINE_TUNE_OFF", "").strip().lower() in ("1", "true", "on", "yes")


def _clean(v) -> Dict:
    v = v if isinstance(v, dict) else {}
    st = {k: v.get(k) if isinstance(v.get(k), dict) else {} for k in ("cur", "off", "since")}
    st.update({k: v.get(k) if isinstance(v.get(k), list) else [] for k in ("todo", "log")})
    return dict(st, mode=v.get("mode") if v.get("mode") in MODES else "auto", changed=v.get("changed"), ran=v.get("ran"))


def _read() -> Dict:
    """直接讀資料庫；無法讀取時丟例外，不可當成沒有紀錄。"""
    from state_store import store
    s, v = store.read_meta(META)
    if s == "error":
        raise RuntimeError("狀態無法讀取")
    return _clean(v)


def _state() -> Optional[Dict]:
    """抓取時用的狀態，5 分鐘重讀一次；無法讀取時回 None，30 秒後再試。"""
    if time.time() < _mem["at"]:
        return _mem["v"]
    gen = _mem.get("gen", 0)
    try:
        v, wait = _read(), TTL
    except Exception:
        v, wait = None, RETRY
    with _mlock:
        if _mem.get("gen", 0) != gen:                          # 讀的時候站主剛改過設定：用新的，不拿讀到的舊值蓋回去
            return _mem["v"]
        _mem.update(v=v, at=time.time() + wait)
    return v


def _valid(p: Dict, v) -> bool:
    lo, hi = sorted((p["fixed"], p["to"]))
    return type(v) is int and lo <= v <= hi and (v - p["fixed"]) % p["step"] == 0


def value(param: str, fixed: int) -> int:
    """這個項目現在用多少。fixed 是呼叫端的固定值；任何一點不確定都回 fixed。"""
    p = PARAMS.get(param)
    if not p or p["fixed"] != fixed or forced_off():
        return fixed
    try:
        st = _state()
        if not st or st["mode"] != "auto" or _mem["bad"]:
            return fixed
        v = (st["cur"].get(param) or {}).get("v")
        return v if _valid(p, v) else fixed
    except Exception:
        return fixed


# ── 紀錄 ──
def _series(p: Dict, tab: Optional[Dict] = None) -> List[Dict]:
    """每天一筆，舊→新。start：{day, hit, miss, tries, fail}；wait：{day, n, bad, to, max}。"""
    if p["kind"] == "start":
        from . import history, learn_store
        cells = history.daily(p["item"])
        return [{"day": r["day"], "hit": r["hit"], "miss": r.get("miss"), "tries": int(r.get("tries") or 0),
                 "fail": int((cells.get(r["day"]) or {}).get("fail") or 0)} for r in learn_store.daily("start", p["item"], 60)]
    from . import registry, speed
    keys = {f"{i['key']}|{s['id']}" for i in registry.ITEMS for s in i["sources"] if s["host"] == p["host"]}
    out = []
    for d, pairs in sorted((speed.table() if tab is None else tab).items()):
        cs = [c for k, c in pairs.items() if k in keys and c.get("n")]
        if cs and date.fromisoformat(d).weekday() < 5:
            out.append({"day": d, **{x: sum(int(c.get(x) or 0) for c in cs) for x in ("n", "bad", "to")}, "max": max(int(c.get("max") or 0) for c in cs)})
    return out


def _at_value(p: Dict, rows: List[Dict], since: Optional[str], day: str) -> List[Dict]:
    """同一個設定值底下的紀錄。改動都在凌晨，所以「開始時間」當天就算新的；等待秒數從隔天算起。今天還沒過完，不算。"""
    lo = (date.fromisoformat(day) - timedelta(days=RULES["look"])).isoformat()
    return [r for r in rows if lo <= r["day"] < day and (not since or r["day"] > since or (p["kind"] == "start" and r["day"] == since))]


def _sum(p: Dict, rows: List[Dict]) -> Dict:
    n = len(rows)
    if p["kind"] == "wait":
        tot = sum(r["n"] for r in rows)
        return {"n": n, "rate": round(sum(r["bad"] for r in rows) / tot, 4) if tot else 0.0, "to": sum(r["to"] for r in rows)}
    return {"n": n, "hit": round(_median([r["hit"] for r in rows])), "tries": round(sum(r["tries"] for r in rows) / n, 1),
            "fail": round(sum(r["fail"] for r in rows) / n, 1)}


def _first_ok(rows: List[Dict], v: int) -> List[Dict]:
    """在開始時間（或更早）第一次試就拿到的日子。"""
    return [r for r in rows if r["hit"] < v or (r["miss"] is None and r["hit"] <= v + RULES["poll_slack"])]


def fmt(p: Dict, v: int) -> str:
    from .planner import _hm
    return _hm(v) if p["kind"] == "start" else f"{v} 秒"


def propose(p: Dict, v: int, rows: List[Dict]) -> Optional[Dict]:
    """紀錄夠清楚時回下一個值與依據，否則 None。rows 是目前設定值底下的紀錄。"""
    rows = rows[-RULES["need"]:] if p["kind"] == "wait" or p["to"] < p["fixed"] else rows[-20:]
    nv = v + (p["step"] if p["to"] > p["fixed"] else -p["step"])
    if len(rows) < RULES["need"] or not _valid(p, nv):
        return None
    n = len(rows)
    if p["kind"] == "wait":
        to, days = sum(r["to"] for r in rows), sum(1 for r in rows if r["to"])
        near = sum(1 for r in rows if r["max"] >= RULES["near"] * v * 1000)
        if to < RULES["to_n"] or days < RULES["to_days"] or near < RULES["near_days"]:
            return None
        return {"v": nv, "why": f"近 {n} 天逾時 {to} 次、分布在 {days} 天，另有 {near} 天成功的那次也接近上限"}
    if nv < v:
        k = len(_first_ok(rows, v))
        return {"v": nv, "why": f"近 {n} 個交易日有 {k} 天在 {fmt(p, v)} 或更早就拿到"} if k >= RULES["hits"] else None
    first = min(r["hit"] for r in rows)
    if first - RULES["margin_min"] < nv:
        return None
    return {"v": nv, "why": f"近 {n} 個交易日最早 {fmt(p, first)} 才拿到，平均一天白試 {_sum(p, rows)['tries']:g} 次"}


def compare(p: Dict, v: int, old: Dict, rows: List[Dict]) -> Dict:
    """改動前後比較：{state: worse／same／better, text}。"""
    a = _sum(p, rows)
    if p["kind"] == "wait":
        text = f"失敗比例 {old['rate'] * 100:.1f}% → {a['rate'] * 100:.1f}%（後 {a['n']} 天）"
        worse = a["rate"] > old["rate"] + max(RULES["rate_add"], RULES["fail_ratio"] * old["rate"])
        return {"state": "worse" if worse else "better" if a["rate"] < RULES["rate_ratio"] * old["rate"] else "same", "text": text}
    text = (f"拿到時間 {fmt(p, old['hit'])} → {fmt(p, a['hit'])}，一天白試 {old['tries']:g} → {a['tries']:g} 次，"
            f"失敗 {old['fail']:g} → {a['fail']:g} 次（後 {a['n']} 天）")
    worse = a["hit"] > old["hit"] + RULES["later_min"] or a["fail"] > old["fail"] + max(RULES["fail_add"], RULES["fail_ratio"] * old["fail"])
    if p["to"] > p["fixed"]:                       # 延後的項目：一開始試就有，代表可能更早就公布了
        worse = worse or len(_first_ok(rows, v)) >= RULES["first_ok"]
        good = a["tries"] <= RULES["tries_ratio"] * old["tries"]
    else:
        good = old["hit"] - a["hit"] >= RULES["gain_min"]
    return {"state": "worse" if worse else "better" if good else "same", "text": text}


# ── 每天一次 ──
def _tdays(a: Optional[str], b: str) -> int:
    """a 之後到 b（含）有幾個交易日；日曆不確定時回 0，也就是繼續等。"""
    import freshness
    if not a:
        return 10 ** 6
    try:
        d, end, n = datetime.fromisoformat(a), datetime.fromisoformat(b), 0
        while d < end:
            d += timedelta(days=1)
            n += freshness.is_trading_day(d, freshness._holiday_strict)
        return n
    except Exception:
        return 0


def _end(st: Dict, param: str, result: str, effect: Optional[str], every: bool = False) -> None:
    """把結果寫回這次調整的那一筆紀錄；every＝這一項還在用的每一筆。"""
    for r in reversed(st["log"]):
        if r.get("param") == param and r.get("result") in ("watching", "kept"):
            r.update(result=result, effect=effect or r.get("effect"), end=time.time())
            if not every:
                return


def _back(st: Dict, param: str, day: str, effect: str, result: str = "rolled", to: Optional[int] = None) -> None:
    """退回；to 是上一個驗證過的值，沒有就回固定值。"""
    c = st["cur"].pop(param)
    if to is not None and to != PARAMS[param]["fixed"]:
        st["cur"][param] = {"v": to, "day": day, "ok": True, "base": c["base"]}
        _end(st, param, result, effect)
    else:
        _end(st, param, result, effect, every=True)
    st["off"][param] = st["since"][param] = st["changed"] = day


def _step(st: Dict, day: str) -> None:
    """依紀錄更新狀態（只改傳進來的 st）。先看已經改的有沒有變差，再看要不要動下一項。"""
    for param, c in list(st["cur"].items()):
        p = PARAMS.get(param)
        if not p or not _valid(p, c.get("v")) or c["v"] == p["fixed"]:
            st["cur"].pop(param)                               # 上下限改過、存的值已不適用
            _end(st, param, "rolled", "設定範圍已變更，恢復固定值", every=True)
            st["since"][param] = day
            continue
        rows = _at_value(p, _series(p), c["day"], day)
        if len(rows) < RULES["judge"]:
            if not c.get("ok") and _tdays(c["day"], day) > RULES["give_up"]:
                _back(st, param, day, "紀錄不足，無法比較", to=c.get("back"))
            continue
        if c.get("ok"):                                        # 保留後繼續看最近幾天，和最原本的固定值比
            r = compare(p, c["v"], c["base"], rows[-RULES["judge"]:])
            if r["state"] == "worse":
                _back(st, param, day, r["text"])
            continue
        r = compare(p, c["v"], c["before"], rows)
        if r["state"] == "better":
            c["ok"] = True
            _end(st, param, "kept", r["text"])
        else:
            _back(st, param, day, ("" if r["state"] == "worse" else "沒有比較好：") + r["text"], to=c.get("back"))
    st["todo"] = []
    if any(not c.get("ok") for c in st["cur"].values()):
        return                                                 # 一次只觀察一項
    free = _tdays(st.get("changed"), day) >= RULES["gap"]
    for param, p in PARAMS.items():
        if param in st["off"]:
            if _tdays(st["off"][param], day) < RULES["off"]:
                continue
            st["off"].pop(param)
        c = st["cur"].get(param) or {}
        v = c.get("v", p["fixed"])
        rows = _at_value(p, _series(p), st["since"].get(param), day)
        nx = propose(p, v, rows)
        if not nx:
            continue
        if st["mode"] != "auto" or not free:
            st["todo"].append({"param": param, "from": v, "to": nx["v"], "why": nx["why"]})
            continue
        old = _sum(p, rows[-RULES["need"]:])
        st["cur"][param] = {"v": nx["v"], "day": day, "ok": False, "back": v, "before": old, "base": c.get("base") or old}
        st["since"][param] = st["changed"] = day
        st["log"].append({"at": time.time(), "param": param, "from": v, "to": nx["v"], "why": nx["why"], "result": "watching", "effect": None})
        free = False
        return


def _save(st: Dict) -> bool:
    from state_store import store
    st["log"] = st["log"][-KEEP:]
    if not store.set_meta(META, st):
        return False                                           # 沒寫成功就不套用
    with _mlock:
        _mem.update(v=st, at=time.time() + TTL, gen=_mem.get("gen", 0) + 1)
    return True


def daily(now: Optional[datetime] = None) -> bool:
    """freshness.job_poll 每輪呼叫，一天只做一次，而且只在 14:00 前（今天的試抓還沒開始）。有做完回 True。"""
    import freshness
    now = now or freshness.now_tpe()
    day = now.strftime("%Y-%m-%d")
    if now.hour >= 14 or _ran["day"] == day or forced_off():
        return False
    with _wlock:
        try:
            st = _read()
        except Exception:
            return False                                       # 下一輪再試
        if st["mode"] == "off" or st["ran"] == day:
            _ran["day"] = day
            return False
        try:
            _step(st, day)
            st["ran"] = day
        except Exception as e:
            if not _mem["bad"]:
                logger.warning(f"自動調整計算出錯，先用固定值：{type(e).__name__}: {e}")
            _mem["bad"] = True
            return False
        if not _save(st):
            return False
        _mem["bad"], _ran["day"] = False, day
    for param, c in st["cur"].items():
        logger.info(f"自動調整：{PARAMS[param]['name']} 目前 {fmt(PARAMS[param], c['v'])}")
    return True


# ── 站主操作 ──
def set_mode(mode: str, today: Optional[str] = None) -> bool:
    """切換模式；離開「自動」時全部恢復固定值。"""
    import freshness
    if mode not in MODES:
        raise ValueError(mode)
    day = today or freshness.now_tpe().strftime("%Y-%m-%d")
    with _wlock:
        st = _read()
        if mode != "auto":
            for param in list(st["cur"]):
                st["cur"].pop(param)
                _end(st, param, "reset", "站主切換模式，恢復固定值", every=True)
                st["since"][param] = st["changed"] = day
            st["todo"] = []
        st["mode"] = mode
        return _save(st)


def reset_param(param: str, today: Optional[str] = None) -> bool:
    """單項恢復固定值，20 個交易日內不再調。"""
    import freshness
    day = today or freshness.now_tpe().strftime("%Y-%m-%d")
    with _wlock:
        st = _read()
        if param not in PARAMS or param not in st["cur"]:
            raise ValueError(param)
        _back(st, param, day, "站主還原", "reset")
        return _save(st)


def view(tab: Optional[Dict] = None) -> Dict:
    """站主「抓取監控」用。"""
    import freshness
    day = freshness.now_tpe().strftime("%Y-%m-%d")
    try:
        st = _read()
    except Exception:
        return {"error": True}
    on = st["mode"] == "auto" and not forced_off() and not _mem["bad"]
    items = []
    for param, p in PARAMS.items():
        c = st["cur"].get(param) or {}
        off = max(0, RULES["off"] - _tdays(st["off"][param], day)) if param in st["off"] else 0
        try:
            have = len(_at_value(p, _series(p, tab), st["since"].get(param), day))
        except Exception:
            have = None
        need = RULES["judge"] if c and not c.get("ok") else RULES["need"]
        now_v = c["v"] if on and _valid(p, c.get("v")) else p["fixed"]
        items.append({"param": param, "name": p["name"], "fixed": fmt(p, p["fixed"]), "now": fmt(p, now_v), "limit": fmt(p, p["to"]),
                      "state": "off" if off else "unknown" if have is None else "watching" if c and not c.get("ok") else "kept" if c
                      else "collecting" if have < need else "steady", "have": have, "need": need, "off_left": off, "tuned": bool(c)})
    name = lambda r: PARAMS.get(r.get("param")) or {"name": r.get("param"), "kind": ""}       # noqa: E731
    row = lambda r: dict(r, name=name(r)["name"], **{k: fmt(name(r), r[k]) for k in ("from", "to")})      # noqa: E731
    return {"mode": st["mode"], "mode_zh": MODES[st["mode"]], "forced_off": forced_off(), "bad": _mem["bad"], "items": items,
            "todo": [row(r) for r in st["todo"]], "log": [row(r) for r in reversed(st["log"][-12:])], "total": len(st["log"])}


def reset() -> None:
    """測試用：清掉記憶體裡的狀態。"""
    _mem.update(at=0.0, v=None, bad=False)
    _ran["day"] = None
