"""雷達條件的收盤後通知（2026-12-29）：會員在「我存的條件」按了通知的那幾組，有新的公司符合就列進收盤後彙整。

· 名單、預設條件、數值條件與雷達頁相同（templates/dashboard/34-radar-market.js 的 F7_P、34a-radar.js 的 F7_C、F7_COLS）；
  tests/test_my_radar_1229.py 拿同一份名單讓兩邊各算一次比對。只是名單篩選，不碰選股、評分與風控。
· 第一次比對只記下目前符合的公司，不通知。之後只通知最近 30 天沒有符合過的，避免在門檻上下來回的公司每天通知。
· 條件要用的資料那天不齊就不比較，也不更新紀錄。
· 只有 my_notify.send_close 會呼叫。日誌不寫代號、條件與帳號。
"""
import hashlib
import json
from collections import Counter
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Tuple

SOURCE: Dict[str, Optional[Callable]] = {"rows": None}     # app.py 接上：算一份和雷達頁相同的名單
KEEP_DAYS = 30
SHOW = 10                                                 # 每組條件最多列幾檔，其餘寫總數
_MIN_ROWS = 100                                           # 上市、上櫃各自少於這個檔數就當成名單不完整


def _pos(v) -> bool:
    return v is not None and v > 0


def _ge(v, x) -> bool:
    return v is not None and v >= x


PRESETS = {
    "all": lambda r: True,
    "growth": lambda r: _ge(r["yoy"], 20) and (r["cum_yoy"] is None or r["cum_yoy"] >= 10),
    "accel": lambda r: _ge(r["yoy"], 15) and r["cum_yoy"] is not None and r["yoy"] - r["cum_yoy"] >= 8 and (r["mom"] is None or r["mom"] > 0),
    "yield": lambda r: _ge(r["yield"], 4) and not r["yield_anomaly"] and _pos(r["yoy"]),
    "value": lambda r: _pos(r["pe"]) and r["pe"] <= 15 and _pos(r["yoy"]),
    "garp": lambda r: _pos(r["pe"]) and _pos(r["yoy"]) and r["pe"] / r["yoy"] < 1,
}
_FIRST = ("y", "c", "e", "r", "b", "d", "g", "w", "q", "v")   # 12/29 最初的十個條件，順序不可改（紀錄的鍵靠它）
PRESET_NEED = {"yield": {"d"}, "value": {"e"}, "garp": {"e"}}
# 儲存代號（members._RADAR_NUM）→（是否下限, 取值）
NUMS = {
    "y": (True, lambda r, med: r["yoy"]),
    "c": (True, lambda r, med: r["cum_yoy"]),
    "e": (False, lambda r, med: r["pe"]),
    "r": (False, lambda r, med: r["pe"] / med[r["sector"]] if _pos(r["pe"]) and med.get(r["sector"]) else None),
    "b": (False, lambda r, med: r["pb"]),
    "d": (True, lambda r, med: None if r["yield_anomaly"] else r["yield"]),
    "g": (True, lambda r, med: r.get("gm")),
    "w": (True, lambda r, med: r.get("om")),
    "q": (True, lambda r, med: r.get("eps")),
    "v": (True, lambda r, med: r.get("cap")),
    "t": (True, lambda r, med: r.get("m20")),
    "u": (True, lambda r, med: r.get("m60")),
    "h": (True, lambda r, med: r.get("h60")),
    "x": (True, lambda r, med: r.get("vr")),
    "i": (True, lambda r, med: r.get("fs")),
    "j": (True, lambda r, med: r.get("ts")),
}


# 每天收盤後才有的欄位：條件涵蓋的市場都要是今天的資料才拿來比較，不用昨天的均線通知今天的事
_DAILY = {"tech_dates": (("t", "m20"), ("u", "m60"), ("h", "h60"), ("x", "vr")), "chip_dates": (("i", "fs"), ("j", "ts"))}


def _medians(rows: List[Dict]) -> Dict[str, float]:
    """各產業本益比中位數；有效資料未滿 5 檔的產業不算。"""
    by: Dict[str, List[float]] = {}
    for r in rows:
        if r["sector"] and _pos(r["pe"]):
            by.setdefault(r["sector"], []).append(r["pe"])
    out = {}
    for s, a in by.items():
        a.sort()
        n = len(a)
        if n >= 5:
            out[s] = a[n // 2] if n % 2 else (a[n // 2 - 1] + a[n // 2]) / 2
    return out


def matches(rows: List[Dict], f: Dict) -> List[Dict]:
    pre, med = PRESETS[f["p"]], _medians(rows)
    nums = [(up, get, f[k]) for k, (up, get) in NUMS.items() if f.get(k) is not None]

    def ok(r):
        if not pre(r) or (f.get("s") and r["sector"] != f["s"]) or (f.get("m") and r["mk"] != f["m"]):
            return False
        for up, get, x in nums:
            v = get(r, med)
            if v is None or not (v >= x if up else 0 < v <= x):
                return False
        return True
    return [r for r in rows if ok(r)]


def load() -> Optional[Dict]:
    """{rows, gaps}；gaps＝今天不齊的條件代號。名單讀不到或缺一個市場回 None。"""
    fn = SOURCE["rows"]
    j = fn() if fn else None
    rows = (j or {}).get("rows") or []
    n = Counter(r.get("mk") for r in rows)
    if min(n["TSE"], n["OTC"]) < _MIN_ROWS:
        return None
    gaps = {k for k, c in (("g", "gm"), ("w", "om"), ("q", "eps"), ("v", "cap")) if all(r.get(c) is None for r in rows)}
    miss, stale = j.get("valuation_missing_fields") or {}, j.get("valuation_stale_markets")
    for field, ks in (("pe", "er"), ("pb", "b"), ("yield_pct", "d")):
        if stale or miss.get(field):
            gaps |= set(ks)
    # 每個市場各看各的：那個市場整欄沒有值，等同沒有日期
    has = {(k, r["mk"]) for r in rows for ks in _DAILY.values() for k, c in ks if r.get(c) is not None}
    asof = {k: {m: (j.get(name) or {}).get(m) if (k, m) in has else None for m in ("TSE", "OTC")} for name, ks in _DAILY.items() for k, _ in ks}
    return {"rows": rows, "gaps": gaps, "asof": asof}


def key(f: Dict) -> str:
    """只看條件本身：改名稱、改排序不會重新開始記；後來才加的條件有填才算進來，舊條件的紀錄不會因為改版失效。"""
    return hashlib.sha256(json.dumps([f.get(k) for k in ("p", "s", "m", *_FIRST)] + [[k, f[k]] for k in NUMS if k not in _FIRST and f.get(k) is not None], ensure_ascii=False).encode()).hexdigest()[:16]


def wanted(conn, clean: Callable) -> Dict[str, List[Dict]]:
    """{sub: [開了通知的條件]}"""
    out = {}
    for r in conn.execute("SELECT sub, prefs FROM member_prefs").fetchall():
        try:
            raw = json.loads(r["prefs"] or "{}")
        except ValueError:
            continue
        fs = {key(f): f for f in clean(raw.get("radar") if isinstance(raw, dict) else None) if f.get("a") == 1 and f["p"] in PRESETS}
        if fs:
            out[r["sub"]] = list(fs.values())
    return out


def compare(conn, sub: str, filters: List[Dict], data: Optional[Dict], today: str) -> Tuple[List[Dict], List[str], List[tuple], bool]:
    """（新符合的 [{row, name}], 說明, 要寫回的紀錄, 有沒有因資料不齊而沒比較的）"""
    cut = (date.fromisoformat(today) - timedelta(days=KEEP_DAYS)).isoformat()
    old = {r["k"]: r for r in conn.execute("SELECT k, data, day FROM member_radar_seen WHERE sub=?", (sub,)).fetchall()}
    got, notes, save, skipped = [], [], [], []
    for f in filters:
        need = {k for k in NUMS if f.get(k) is not None} | PRESET_NEED.get(f["p"], set())
        if data is None or need & data["gaps"] or any(d != today for k in need for m, d in data.get("asof", {}).get(k, {}).items() if f.get("m") in (None, m)):
            skipped.append(f["n"])
            continue
        hit, k = matches(data["rows"], f), key(f)
        prev = old.get(k)
        seen = {c: d for c, d in json.loads(prev["data"]).items() if d >= cut} if prev and prev["day"] >= cut else None
        if seen is not None:
            new = sorted((r for r in hit if str(r["code"]) not in seen), key=lambda r: -(r.get("score") or 0))
            got += [{"row": r, "name": f["n"]} for r in new[:SHOW]]
            if len(new) > SHOW:
                notes.append(f"新符合「{f['n']}」的共 {len(new)} 檔，這裡列 {SHOW} 檔，其餘請到基本面雷達看")
        save.append((sub, k, json.dumps({**(seen or {}), **{str(r["code"]): today for r in hit}}), today))
    if skipped:
        notes.append(f"雷達條件「{'」「'.join(skipped)}」今天資料不齊，沒有比較")
    return got, notes, save, bool(skipped)


def commit(conn, sub: str, filters: List[Dict], save: List[tuple]) -> None:
    keep = [key(f) for f in filters]
    conn.execute(f"DELETE FROM member_radar_seen WHERE sub=? AND k NOT IN ({','.join('?' * len(keep))})", (sub, *keep))
    for r in save:
        conn.execute("INSERT INTO member_radar_seen (sub, k, data, day) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT (sub, k) DO UPDATE SET data=EXCLUDED.data, day=EXCLUDED.day", r)
