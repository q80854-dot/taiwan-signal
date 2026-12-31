"""多日漲跌、創新高新低、量比、均線上方家數（2026-12-28，決策 CONTENT-1228-PRICE-RANKS）。

只用站內存的官方每日收盤（official_bars，交易所原始成交價）計算，只供畫面顯示：
掃描、選股、評分、風控、回測都不可讀這裡的結果（tests/test_price_ranks_1228.py 會擋）。

規則
- N 日漲跌幅＝今天收盤 ÷ 往前第 N 個交易日的收盤 − 1。
- 創 60 日新高＝今天收盤高於前 60 個交易日的每一個收盤；新低相反。平手不算。
- 量比＝今天成交量 ÷ 前 20 個交易日的平均成交量。
- 均線上方＝今天收盤高於最近 N 個交易日（含今天）的平均收盤。
- 期間內有除權息、減資等價格調整的股票，價格不能直接比，不列入；檔數另外寫出來。
- 期間內有任何一天沒有全市場存檔就不算，不拿較少天數代替；某檔那天沒有成交價也不算那一檔。
- 榜單排除 ETF 與當天成交未滿 500 張的股票（和漲跌幅榜同一條件）；家數統計排除 ETF，不看成交量。
- ETF 含息報酬（12/29）＝期間內每個成交日「收盤 ÷ 官方參考價」連乘 − 1。除息日官方檔不給參考價，改用前一次成交收盤減每單位配息；
  配息只用官方公布的金額（公會配息資料、交易所除權息預告），沒有金額、兩份對不上、外幣配息，或跳動太大像是分割，就不算，不猜。
"""
import json
import logging
import threading
import time
import zlib
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
META = "price_ranks_v1"
RET = (5, 20, 60)
HL = 60
VOL = 20
MA = (20, 60)
TREND = 60                     # 家數走勢最多幾個交易日
MIN_LOTS = 500
TOP = 20
ETF_JUMP = 0.25                 # 除息日扣掉配息後仍差這麼多，多半同時有分割；不算
EX_KEEP = 130                   # 除息預告的金額保留幾天（日曆日）
KINDS = {f"r{n}_{d}": n for n in RET for d in ("up", "dn")}
KINDS.update({"hi": HL, "lo": HL, "vr": VOL})
_lock = threading.Lock()
_mem: Dict = {"t": 0.0, "v": None}


def _parse(line: str) -> Tuple[str, Optional[int], int, object]:
    """「代號 收盤 開 高 低 參考價 股數」→ (代號, 收盤（分）, 股數, 參考價（分）｜"x"｜None)。"""
    code, c, _o, _h, _l, r, v = line.split(" ")
    if c == "-":
        return code, None, int(v), None
    c = int(c)
    return code, c, int(v), "x" if r == "x" else None if r == "?" else c + int(r)


def _one(c: List[Optional[int]], v: List[Optional[int]], ref: List, have: List[bool], etf: bool) -> Tuple[Dict, List]:
    """一檔股票：(榜單要用的數字, 每天的均線與新高新低旗標)。序列由舊到新，最後一格是今天；沒有列入當天檔案的是 None。"""
    n = len(c) - 1
    last_px, bad = None, []                        # bad[i]：第 i 天的價格不能和前一次成交直接比（True）、無法判斷（None）
    for i in range(n + 1):
        if not have[i]:
            bad.append(None)
            last_px = None
            continue
        if c[i] is None:
            bad.append(False if v[i] == 0 else None)       # 沒有成交，價格沒有變
            continue
        bad.append(True if ref[i] == "x" else None if ref[i] is None or last_px is None else abs(ref[i] - last_px) > 0)
        last_px = c[i]
    nb, nn = [0], [0]                              # 前綴和：價格調整的天數、無法判斷的天數
    for b in bad:
        nb.append(nb[-1] + (b is True))
        nn.append(nn[-1] + (b is None))
    out: Dict = {}
    if c[n] is None:
        return out, []

    def win(i: int, k: int) -> str:                # (i−k, i] 之間能不能直接比價
        if i < k or not all(have[i - k:i + 1]):
            return "short"
        return "adj" if nb[i + 1] - nb[i - k + 1] else "unk" if nn[i + 1] - nn[i - k + 1] else "ok"

    for k in RET:
        w = win(n, k)
        if w == "ok" and c[n - k]:
            out[f"r{k}"] = round((c[n] / c[n - k] - 1) * 100, 2)
        elif w == "adj":
            out[f"r{k}"] = "adj"
    days = []
    for i in range(max(0, n - TREND + 1), n + 1):
        w, prev = win(i, HL), [x for x in c[max(0, i - HL):i] if x is not None]
        hl = None if c[i] is None or w != "ok" or not prev else 1 if c[i] > max(prev) else -1 if c[i] < min(prev) else 0
        ma = []
        for k in MA:
            seq = c[i - k + 1:i + 1] if i >= k - 1 else []
            ok = len(seq) == k and None not in seq and win(i, k - 1) == "ok"
            ma.append(None if not ok else 1 if c[i] * k > sum(seq) else 0)
        days.append((ma[0], ma[1], hl))
        if i == n:
            if w == "adj":
                out["hl"] = "adj"
            elif hl:
                p = max(prev) if hl > 0 else min(prev)
                j = max(j for j in range(max(0, i - HL), i) if c[j] == p)
                out["hl"] = [hl, round((c[i] / p - 1) * 100, 2), p / 100, j]
    pv = v[n - VOL:n] if n >= VOL and all(have[n - VOL:n + 1]) else []
    if len(pv) == VOL and None not in pv and sum(pv) > 0:
        out["vr"] = round(v[n] / (sum(pv) / VOL), 2)
    return out, ([] if etf else days)


def _etf_fac(c: List[Optional[int]], v: List[Optional[int]], ref: List, have: List[bool], cash: List[Optional[float]]) -> List:
    """一檔 ETF 每天相對前一次成交的含息倍數；沒成交是 1。"div"＝那天除息或分割但沒有可用的官方金額；None＝缺資料或無法判斷。"""
    n, last, fac = len(c) - 1, None, []
    for i in range(n + 1):
        if not have[i]:
            fac.append(None)
            last = None
        elif c[i] is None:
            fac.append(1.0 if v[i] == 0 else None)
            last = last if v[i] == 0 else None
        else:
            f = None
            if isinstance(ref[i], int) and ref[i] > 0:
                f = c[i] / ref[i]
            elif ref[i] == "x" and last:
                base = last - cash[i] * 100 if cash[i] else 0
                f = c[i] / base if base > 0 and abs(c[i] / base - 1) < ETF_JUMP else "div"
            fac.append(f)
            last = c[i]
    return fac


def _etf_ret(c: List[Optional[int]], v: List[Optional[int]], ref: List, have: List[bool], cash: List[Optional[float]]) -> List:
    """一檔 ETF 近 5／20／60 日含息報酬（%）。"div"＝期間有除息或分割但沒有可用的官方金額；None＝資料天數不夠或無法判斷。"""
    n, fac, out = len(c) - 1, _etf_fac(c, v, ref, have, cash), []
    for k in RET:
        w = fac[n - k + 1:] if n >= k and have[n - k] and c[n] is not None else [None]
        if None in w:
            out.append(None)
        elif "div" in w:
            out.append("div")
        else:
            p = 1.0
            for f in w:
                p *= f
            out.append(round((p - 1) * 100, 2))
    return out


def _ex_seen(old: Optional[Dict]) -> Dict[str, Dict[str, float]]:
    """交易所除權息預告裡 ETF 的每單位現金：{代號: {除息日: 元}}。預告只列今天以後的，所以每次把看到的併進上一次存的。"""
    out = {c: dict(d) for c, d in ((old or {}).get("ex") or {}).items()}
    try:
        import calendar_events
        for x in (calendar_events.get_ex_dividend() or {}).get("items") or []:
            c = str(x.get("code") or "")
            try:
                cash = float(x.get("cash") or 0)
            except (TypeError, ValueError):
                continue
            if c.startswith("00") and cash > 0:
                out.setdefault(c, {})[str(x["date"])] = cash
    except Exception as e:
        logger.warning(f"price_ranks 除息預告：{type(e).__name__}")
    from datetime import timedelta
    from realtime import now_tpe
    low = (now_tpe() - timedelta(days=EX_KEEP)).strftime("%Y-%m-%d")
    out = {c: {d: x for d, x in v.items() if d >= low} for c, v in out.items()}
    return {c: v for c, v in out.items() if v}


def ex_kept() -> Dict[str, Dict[str, float]]:
    """上次排行更新時存下的交易所除息預告（{代號: {除息日: 元}}）。"""
    return dict((_get() or {}).get("ex") or {})


def _cash(need: Dict[str, List[str]], ex: Dict[str, Dict[str, float]]) -> Dict[Tuple[str, str], float]:
    """{(代號, 除息日): 元}。公會的配息資料為主，還沒公布的用交易所預告；兩份都有但差 0.01 元以上就不用。"""
    from etf_official import _HIST
    from state_store import store
    out, codes = {}, sorted(need)
    for i in range(0, len(codes), 60):
        st, got = store.read_metas([_HIST + c for c in codes[i:i + 60]])
        for c in codes[i:i + 60]:
            pub = {r[0]: r for r in ((got or {}).get(_HIST + c) or {}).get("div") or []} if st == "ok" else {}
            for d in need[c]:
                a, b = pub.get(d), (ex.get(c) or {}).get(d)
                if a and (a[2] != "TWD" or (b and abs(a[1] - b) >= 0.01)):
                    continue
                x = a[1] if a else b
                if x and c[-1:] not in ("K", "C"):
                    out[(c, d)] = float(x)
    return out


def _market(market: str, names: Dict[str, Dict], ex: Optional[Dict] = None) -> Optional[Dict]:
    """一個市場的結果；沒有存檔回 None。一次只解開八分之一的股票，記憶體用量固定。"""
    import market_history as mh
    import official_bars as ob
    from state_store import store
    ob._ensure()
    with store._conn() as cx:
        stored = sorted(str(r["bar_date"])[:10] for r in cx.execute("SELECT bar_date FROM official_daily_bars WHERE market=?", (market,)).fetchall())
    if not stored:
        return None
    day = stored[-1]
    span = HL + TREND
    axis = [day] + mh.prev_days(day, span)
    axis = axis[::-1]
    idx = {d: i for i, d in enumerate(axis)}
    has = set(stored)
    here = [d in has for d in axis]
    run = 0                                        # 從今天往回，連續有存檔的交易日數
    for h in reversed(here):
        if not h:
            break
        run += 1
    rows, trend, etfs, tech = [], [[0] * 7 for _ in axis], {}, {}
    for col in ob._COLS:
        with store._conn() as cx:
            got = cx.execute(f"SELECT bar_date, {col} AS b FROM official_daily_bars WHERE market=? AND bar_date>=?", (market, axis[0])).fetchall()
        S: Dict[str, List] = {}
        for r in got:
            i = idx.get(str(r["bar_date"])[:10])
            if i is None:
                continue
            for ln in zlib.decompress(bytes(r["b"])).decode().split("\n"):
                if ln:
                    code, c, vol, ref = _parse(ln)
                    s = S.get(code)
                    if s is None:
                        s = S[code] = [[None] * len(axis), [None] * len(axis), [None] * len(axis), [False] * len(axis)]
                    s[0][i], s[1][i], s[2][i], s[3][i] = c, vol, ref, True
        fund = {k: s for k, s in S.items() if k.startswith("00") and s[3][-1]}
        cash = _cash({k: ds for k, s in fund.items() for ds in [[axis[i] for i in range(len(axis) - RET[-1], len(axis)) if s[2][i] == "x"]] if ds}, ex or {})
        for code, (c, v, ref, hv) in fund.items():
            z = _etf_ret(c, v, ref, hv, [cash.get((code, d)) for d in axis])
            if any(x is not None for x in z):
                etfs[code] = z
        for code, (c, v, ref, hv) in S.items():
            if not hv[-1]:
                continue
            etf = code.startswith("00")
            o, days = _one(c, v, ref, hv, etf)
            for k, (a, b, h) in enumerate(days):
                t = trend[len(axis) - len(days) + k]
                if a is not None:
                    t[0] += a
                    t[1] += 1
                if b is not None:
                    t[2] += b
                    t[3] += 1
                if h is not None:
                    t[4] += h > 0
                    t[5] += h < 0
                    t[6] += 1
            if not etf and days:                   # 雷達條件用（1/1）：全部公司都留，成交量少的也算；不能判斷的是 None
                tech[code] = [*days[-1], o.get("vr")]
            if etf or c[-1] is None or (v[-1] or 0) < MIN_LOTS * 1000 or not o:
                continue
            m = names.get(code) or {}
            hl = o.get("hl")
            rows.append([code, m.get("name") or "", m.get("sector") or "", c[-1] / 100,
                         round((c[-1] / ref[-1] - 1) * 100, 2) if isinstance(ref[-1], int) and ref[-1] > 0 else None,
                         round(v[-1] / 1000), *(o.get(f"r{k}") for k in RET),
                         [*hl[:3], axis[hl[3]]] if isinstance(hl, list) else hl, o.get("vr")])
    tr = []
    for i, d in enumerate(axis):
        t = trend[i]
        if here[i] and (t[1] or t[3] or t[6]):
            tr.append([d, *(t[j] if t[k] else None for j, k in ((0, 1), (1, 1), (2, 3), (3, 3), (4, 6), (5, 6), (6, 6)))])
        elif tr:
            tr.append([d] + [None] * 7)            # 這一天沒有存檔：留空，不補
    return {"date": day, "run": run, "rows": rows, "trend": tr[-TREND:], "etf": etfs, "tech": tech}


def watch(codes_by_market: Dict[str, List[str]], day: str) -> Dict[str, Dict]:
    """指定股票在 day 這天有沒有越過均線、創 60 日新高新低（會員收盤後彙整用；規則與上面的家數統計同一份）。
    {代號: {"ma": [(20|60, 1 站上|-1 跌破, 均線價)], "hl": (1 新高|-1 新低, 之前的最高|最低價)}}；資料不足或期間內有價格調整的不列。"""
    import market_history as mh
    import official_bars as ob
    axis = ([day] + mh.prev_days(day, HL + 10))[::-1]          # 多取幾天：連續幾天剛好等於均線時，還找得到之前在哪一邊
    if len(axis) < max(MA) + 1 or not any(codes_by_market.values()):
        return {}
    got, stored = ob.load(codes_by_market, axis[0])
    cents = lambda x: x if x is None or x == ob.REF_X else int(round(x * 100))
    out: Dict[str, Dict] = {}
    for m, by in got.items():
        if day not in stored.get(m, ()):
            continue
        for code, bars in by.items():
            b = [bars.get(d) for d in axis]
            if b[-1] is None or b[-1].close is None:
                continue
            c = [cents(x.close) if x else None for x in b]
            o, days = _one(c, [x.volume if x else None for x in b], [cents(x.ref) if x else None for x in b], [x is not None for x in b], False)
            if len(days) < 2:
                continue
            ma = []
            for i, k in enumerate(MA):
                # 高於 1、低於 −1、剛好等於 0（不算站上也不算跌破）、無法判斷 None；由新到舊
                s = [None if days[-j][i] is None else (lambda x: (x > 0) - (x < 0))(c[-j] * k - sum(c[len(c) - j + 1 - k:len(c) - j + 1]))
                     for j in range(1, len(days) + 1)]
                before = next((x for x in s[1:] if x != 0), None)      # 前一天剛好等於均線時，往前找最近一次分得出高低的那天
                if s[0] and before and before != s[0]:
                    ma.append((k, s[0], round(sum(c[-k:]) / k) / 100))
            hl = o.get("hl")
            r = {**({"ma": ma} if ma else {}), **({"hl": (hl[0], hl[2])} if isinstance(hl, list) else {})}
            if r:
                out[code] = r
    return out


def _signature() -> Optional[str]:
    import official_bars as ob
    from state_store import store
    ob._ensure()
    with store._conn() as c:
        r = [dict(x) for x in c.execute("SELECT market, MAX(bar_date) AS d, COUNT(*) AS n FROM official_daily_bars GROUP BY market ORDER BY market").fetchall()]
    return json.dumps([[x["market"], str(x["d"])[:10], int(x["n"])] for x in r] + ["etf1", "tech1"]) if r else None


def refresh(force: bool = False) -> Dict:
    """重算並存起來；日線存檔沒有變動就不算。"""
    from state_store import store
    sig = _signature()
    if not sig:
        return {"state": "empty"}
    st, old = store.read_meta(META)
    if st == "error":
        return {"state": "db"}
    if not force and isinstance(old, dict) and old.get("sig") == sig:
        return {"state": "same"}
    names = {}
    try:
        from stock_universe import build_full_universe
        names = {str(s.get("code")): {"name": s.get("name"), "sector": s.get("sector")} for s in build_full_universe()}
    except Exception as e:
        logger.warning(f"price_ranks 名稱：{type(e).__name__}")
    if not names:
        return {"state": "names"}                  # 沒有名稱與類股就先不更新，留著上一份（有標日期）
    t0 = time.time()
    ex = _ex_seen(old if isinstance(old, dict) else None)
    v = {"sig": sig, "at": int(t0), "ex": ex, "markets": {m: x for m in ("TSE", "OTC") for x in [_market(m, names, ex)] if x}}
    if not store.set_meta(META, v):
        return {"state": "db"}
    with _lock:
        _mem.update(t=time.time(), v=v)
    logger.info("price_ranks：" + "、".join(f"{m} {x['date']} 連續 {x['run']} 天、{len(x['rows'])} 檔" for m, x in v["markets"].items())
                + f"，{time.time() - t0:.1f} 秒")
    return {"state": "ok"}


def _get() -> Optional[Dict]:
    with _lock:
        if _mem["v"] is not None and time.time() - _mem["t"] < 300:
            return _mem["v"]
    from state_store import store
    st, v = store.read_meta(META)
    if st == "error":
        raise RuntimeError("meta")
    v = v if isinstance(v, dict) else {}
    with _lock:
        _mem.update(t=time.time(), v=v)
    return v


def _need(kind: str) -> int:
    return KINDS[kind] + 1                         # 含今天


def ranking(kind: str, market: str = "ALL", sector: str = "") -> Dict:
    """一個榜的前 20 名。市場與類股條件先套用再排名。資料天數不夠回 need／have，不給較短期間的數字。"""
    M = (_get() or {}).get("markets") or {}
    want = [m for m in ("TSE", "OTC") if market in ("ALL", m)]
    out = {"kind": kind, "days": KINDS[kind], "markets": {}, "items": [], "adjusted": 0, "total": 0, "min_lots": MIN_LOTS}
    dates, adj = set(), {}
    for m in want:
        x = M.get(m)
        have = min((x or {}).get("run") or 0, _need(kind))
        out["markets"][m] = {"date": (x or {}).get("date"), "have": have, "need": _need(kind)}
        if not x or have < _need(kind):
            continue
        dates.add(x["date"])
        for r in x["rows"]:
            if sector and r[2] != sector:
                continue
            val = r[6 + RET.index(KINDS[kind])] if kind[0] == "r" else r[9] if kind in ("hi", "lo") else r[10]
            if val == "adj":
                adj[m] = adj.get(m, 0) + 1
                continue
            if val is None or (kind in ("hi", "lo") and val[0] != (1 if kind == "hi" else -1)):
                continue
            it = {"code": r[0], "name": r[1], "sector": r[2], "market": m, "close": r[3], "change_pct": r[4], "volume_lots": r[5]}
            if kind in ("hi", "lo"):
                it.update(over=val[1], prev=val[2], prev_date=val[3])
            else:
                it["v"] = val
            out["items"].append(it)
    if kind[0] == "r":                             # 漲幅榜只列上漲、跌幅榜只列下跌
        out["items"] = [i for i in out["items"] if (i["v"] > 0) == kind.endswith("up") and i["v"] != 0]
    out["dates_mismatch"] = len(dates) > 1
    out["date"] = max(dates) if dates else None
    if out["dates_mismatch"]:                      # 兩市場資料日不同：只排較新的那一個，不混在一起
        out["items"] = [i for i in out["items"] if M[i["market"]]["date"] == out["date"]]
    out["adjusted"] = sum(n for m, n in adj.items() if M[m]["date"] == out["date"])     # 沒參加排名的市場不算進來
    key = "over" if kind in ("hi", "lo") else "v"
    out["items"].sort(key=lambda i: (i[key] if kind.endswith("dn") or kind == "lo" else -i[key], i["code"]))
    out["total"] = len(out["items"])
    out["items"] = out["items"][:TOP]
    out["source"] = "official"
    return out


def etf_returns() -> Dict:
    """ETF 專區用：{"dates": {市場: 資料日}, "days": {市場: 連續存檔天數}, "items": {市場: {代號: [5 日, 20 日, 60 日]}}}。"""
    M = (_get() or {}).get("markets") or {}
    return {"dates": {m: x.get("date") for m, x in M.items()}, "days": {m: x.get("run") or 0 for m, x in M.items()},
            "items": {m: x.get("etf") or {} for m, x in M.items()}}


def tech() -> Dict[str, Tuple[str, Dict[str, List]]]:
    """{市場: (收盤日, {代號: [站上 20 日線, 站上 60 日線, 60 日新高 1／新低 -1／都不是 0, 量比]})}；資料不足的欄位是 None。"""
    return {m: (x["date"], x["tech"]) for m, x in ((_get() or {}).get("markets") or {}).items() if x.get("tech")}


def trend(market: str = "TSE") -> Dict:
    """每天站上 20／60 日均線的家數、創 60 日新高與新低的家數（由舊到新）。沒有存檔的日子是空的。"""
    x = ((_get() or {}).get("markets") or {}).get(market)
    keys = ("d", "above20", "n20", "above60", "n60", "high60", "low60", "nhl")
    return {"market": market, "date": (x or {}).get("date"), "run": (x or {}).get("run") or 0,
            "series": [dict(zip(keys, r)) for r in (x or {}).get("trend") or []]}


def _reset_for_test() -> None:
    _mem.update(t=0.0, v=None)
