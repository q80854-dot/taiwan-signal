"""基本面雷達名單的補充欄位（2026-12-28）：累計毛利率、營業利益率、每股盈餘、市值；1/1 加技術與籌碼。

· 只給雷達頁顯示與排序；雷達分數、預設條件、掃描、選股都不讀這裡。
· 只讀站內已經存好的官方資料，網頁請求不連外。整份名單用同一季：取最多公司已公布的那一季，
  沒有那一季的公司留空，不拿別季的數字並排。
· 市值＝官方收盤價 × 已發行普通股數。臺灣存託憑證（91 開頭）的股數是原股，不能直接相乘，不算。
"""
import logging
import threading
import time
from collections import Counter
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

TTL = 600.0
_lock = threading.Lock()
_mem: Dict = {"t": 0.0, "v": None, "k": None}


def _finance() -> Tuple[Optional[str], Dict[str, Dict]]:
    """(季別, {代號: {gm, om, eps}})。數字都是今年累計。"""
    import content_audit
    import fin_history as fh
    rows = fh.latest_periods(2)
    n = Counter(r["period"] for r in rows if r.get("eps") is not None or r.get("revenue") is not None)
    if not n:
        return None, {}
    p = max(n, key=lambda k: (n[k], k))
    out = {}
    for r in rows:
        if r["period"] != p:
            continue
        code, held = str(r["code"]), content_audit.held_fields(str(r["code"]))
        v = {"gm": None if "gross" in held else fh.ratio(r.get("gross"), r.get("revenue")),
             "om": fh.ratio(r.get("op"), r.get("revenue")), "eps": None if "eps" in held else r.get("eps")}
        v = {k: x for k, x in v.items() if x is not None}
        if v:
            out[code] = v
    return p, out


def _caps() -> Tuple[Dict[str, str], Dict[str, float]]:
    """({市場: 收盤日}, {代號: 市值（億元）})。公司基本資料還沒載入就先不算，並排一次背景載入。"""
    import company_info as ci
    import official_bars as ob
    import req_budget
    ent = ci._cache.get("profile")
    if not ci._fresh("profile", ent):
        req_budget.kick("company_info:profile", lambda: ci._cached_sync("profile", ci._build_profile_map))
    prof = (ent or {}).get("data") or {}
    if not prof:
        return {}, {}
    dates, out = {}, {}
    for m, d in ob.latest_days().items():
        dates[m] = d
        for code, b in ob.day_rows(m, d).items():
            p = prof.get(code) or {}
            sh = p.get("issued_shares")
            if b.close and sh and sh > 0 and p.get("market") == m and not code.startswith(("00", "91")):
                out[code] = round(b.close * sh / 1e8, 1)
    return dates, out


def _tech() -> Tuple[Dict[str, str], Dict[str, Dict]]:
    """({市場: 收盤日}, {代號: {m20, m60, h60, vr}})：官方日 K 算好的結果；1＝符合、0＝不符合，資料不足的不列。"""
    import price_ranks
    dates, out = {}, {}
    for m, (d, rows) in price_ranks.tech().items():
        dates[m] = d
        for c, (a, b, h, vr) in rows.items():
            v = {"m20": a, "m60": b, "h60": None if h is None else int(h > 0), "vr": vr}
            out[c] = {k: x for k, x in v.items() if x is not None}
    return dates, out


def _chips() -> Tuple[Dict[str, str], Dict[str, Dict]]:
    """({市場: 資料日}, {代號: {fs, ts}})：外資、投信連續買超（正）或賣超（負）的交易日數。"""
    import chip_ranks
    dates, out = {}, {}
    for m, (d, rows) in chip_ranks.streaks().items():
        dates[m] = d
        for c, (f, t) in rows.items():
            out[c] = {k: x for k, x in (("fs", f), ("ts", t)) if x is not None}
    return dates, out


def _soft(name, fn):
    try:
        return fn()
    except Exception as e:
        logger.warning(f"radar_extra {name}：{type(e).__name__}")
        return None


def get() -> Dict:
    """{period, cap_dates, tech_dates, chip_dates, rows:{代號: {gm, om, eps, cap, m20, m60, h60, vr, fs, ts}}}；十分鐘算一次。任一部分讀不到就留空，不影響名單。"""
    import market_history as mh
    k = mh._db_key()
    with _lock:
        if _mem["v"] is not None and _mem["k"] == k and time.time() - _mem["t"] < TTL:
            return _mem["v"]
    ok, period, fin, dates, caps = True, None, {}, {}, {}
    try:
        period, fin = _finance()
    except Exception as e:
        ok = False
        logger.warning(f"radar_extra 財報：{type(e).__name__}")
    try:
        dates, caps = _caps()
    except Exception as e:
        ok = False
        logger.warning(f"radar_extra 市值：{type(e).__name__}")
    rows = {c: dict(v) for c, v in fin.items()}
    for c, x in caps.items():
        rows.setdefault(c, {})["cap"] = x
    tech, chip = _soft("技術", _tech), _soft("籌碼", _chips)
    for part in (tech, chip):
        for c, x in (part or ({}, {}))[1].items():
            rows.setdefault(c, {}).update(x)
    v = {"period": period, "cap_dates": dates, "tech_dates": (tech or ({},))[0], "chip_dates": (chip or ({},))[0], "rows": rows}
    if ok and fin and caps and tech is not None and chip is not None:                        # 缺一部分的結果不留，下次再試
        with _lock:
            _mem.update(t=time.time(), v=v, k=k)
    return v


def _reset_for_test() -> None:
    with _lock:
        _mem.update(t=0.0, v=None, k=None)
