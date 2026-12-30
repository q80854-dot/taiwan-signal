"""reasons.py — 會員寫下的「關注理由」（2026-12-29）：記下寫的那天與當時官方收盤，之後對照漲跌。

內容和筆記放在同一列（member_records.data 的 why），只有本人讀得到；這裡不寫日誌、不印代號。
收盤只用 official_bars 存的交易所原始收盤價（未還原）：期間內有除權息、調整或缺日就不算漲跌幅，只列兩個價格。只供顯示。
"""
import threading
import time
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

MAX_WHY, MAX_LEN = 10, 200
_TTL, _KEEP = 600, 500
_lock = threading.Lock()
_cache: Dict[Tuple[str, str], Tuple[float, Optional[dict]]] = {}      # (代號, 起算日) → (時間, 結果)，不含帳號


def _series(codes: List[str], since: str) -> Dict[str, dict]:
    """{代號: {days: 有存檔的日期, bars: {日期: Bar}}}；代號只會在其中一個市場。"""
    import official_bars as ob
    got, days = ob.load({m: list(codes) for m in ob.MARKETS}, since)
    out = {}
    for m in ob.MARKETS:
        for code, bars in got.get(m, {}).items():
            if code not in out or max(bars) > max(out[code]["bars"]):
                out[code] = {"days": days[m], "bars": bars}
    return out


def last_close(code: str, today: str) -> Tuple[Optional[float], Optional[str]]:
    """最近一個有成交的官方收盤與日期；兩週內都沒有就回 (None, None)。"""
    x = _series([code], (date.fromisoformat(today) - timedelta(days=14)).isoformat()).get(code)
    for d in sorted(x["bars"], reverse=True) if x else ():
        if x["bars"][d].close is not None:
            return x["bars"][d].close, d
    return None, None


def _one(x: Optional[dict], start: str) -> Optional[dict]:
    """從 start 那天收盤到最新一天。pct 是 None＝期間內有除權息、調整或缺日，不能直接相減。"""
    import official_bars as ob
    if not x:
        return None
    ds = [d for d in sorted(x["bars"]) if d >= start and x["bars"][d].close is not None]
    if not ds or ds[0] != start or ds[-1] == start:
        return None                                                   # 還沒有更新的收盤可以比
    axis = [d for d in sorted(x["days"]) if start <= d <= ds[-1]]
    a, b = x["bars"][start].close, x["bars"][ds[-1]].close
    ok = a > 0 and all(v is False for v in ob.breaks(axis, x["bars"], x["days"]).values())
    return {"px": b, "d": ds[-1], "pct": round((b / a - 1) * 100, 2) if ok else None}


def since(items: List[dict]) -> Dict[str, List[Optional[dict]]]:
    """{代號: [每則理由到最新收盤的結果]}，順序同 why。"""
    want = {(r["code"], w["pd"]) for r in items for w in r.get("why") or () if w.get("pd")}
    now = time.time()
    with _lock:
        miss = sorted(k for k in want if k not in _cache or now - _cache[k][0] > _TTL)
    got = {}
    if miss:
        s = _series(sorted({c for c, _ in miss}), min(d for _, d in miss))
        got = {(c, d): _one(s.get(c), d) for c, d in miss}
        with _lock:
            _cache.update({k: (now, v) for k, v in got.items()})
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:max(0, len(_cache) - _KEEP)]:
                del _cache[k]
    with _lock:
        look = {k: got[k] if k in got else (_cache.get(k) or (0, None))[1] for k in want}
    return {r["code"]: [look.get((r["code"], w.get("pd"))) for w in r["why"]] for r in items if r.get("why")}


def edit(old: List[dict], add, drop, today: str, price) -> List[dict]:
    """在原本的清單上刪除與新增；舊的內容和日期不改。price() 只在真的要新增時才呼叫。"""
    import records
    if drop is not None and not (isinstance(drop, list) and all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(old) for i in drop)):
        raise records.Bad("要刪除的理由已經不在了，請重新整理")
    if add is not None and not isinstance(add, str):
        raise records.Bad("理由格式不正確")
    out = [w for i, w in enumerate(old) if i not in set(drop or ())]
    text = " ".join(records._CTRL.sub("", add or "").split())
    if not text:
        return out
    if len(text) > MAX_LEN:
        raise records.Bad(f"理由最多 {MAX_LEN} 個字")
    if len(out) >= MAX_WHY:
        raise records.Bad(f"每檔最多 {MAX_WHY} 則理由，請先刪掉一則")
    px, pd = price()
    return [{"d": today, "t": text, "px": px, "pd": pd}] + out        # 新的在最前面
