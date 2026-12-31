"""籌碼排行（2026-12-28，決策 CONTENT-1228-CHIP-RANKS）：法人買賣超占成交量、融資增減、千張大戶每週增減。

只用站內存的官方資料，只供畫面顯示：掃描、選股、評分、風控、回測都不可讀這裡的結果（tests/test_chip_ranks_1228.py 會擋）。

規則
- 占成交量＝買賣超張數 ÷ 同一天官方成交張數。兩份資料不是同一天就不算；官方日報沒列到的股票不當成 0。
- 融資增減＝官方同一份報表裡的今日餘額 − 前日餘額（張）；增減幅以前日餘額為分母，前日餘額 0 就不給幅度。
- 千張大戶增減＝集保最新一週比率 − 上一週比率（百分點）。中間少一週就不算，不拿更早的一週代替。
- 排除 ETF；當天成交未滿 500 張不列入。轉載來源（非官方）寫入的法人日不用，往前找最近一個官方的日子。
- 結果由排程算好存進 meta；網頁請求只讀。
"""
import json
import logging
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
META = "chip_ranks_v1"
MARGIN_KIND = {"TSE": "margin_stk_tse", "OTC": "margin_stk_otc"}          # display_fill 的種類；一天一列 {代號: [今日, 前日]}（張）
MARGIN_MIN = {"TSE": 800, "OTC": 500}                                      # 少於這個檔數就當成格式變了或只拿到一部分，不存
MIN_LOTS, TOP = 500, 20
STREAK_MAX = 10                                                            # 連續買賣天數最多數到幾天
WEEK_MAX = 10                                                              # 兩份集保資料最多相隔幾天才算「上一週」（連假會順延）
KINDS = {"iv_fb": ("iv", 0, 1), "iv_fs": ("iv", 0, -1), "iv_tb": ("iv", 1, 1), "iv_ts": ("iv", 1, -1),
         "mg_up": ("mg", 0, 1), "mg_dn": ("mg", 0, -1), "bg_up": ("bg", 0, 1), "bg_dn": ("bg", 0, -1)}
_lock = threading.Lock()
_mem: Dict = {"t": 0.0, "v": None}


# ───────── 個股融資：從本來就有抓的那份報表順手存 ─────────
def _int(v) -> Optional[int]:
    try:
        return int(str(v).replace(",", "").strip())
    except ValueError:
        return None


def parse_margin_report(j: Dict) -> Tuple[Optional[str], Dict[str, List[int]]]:
    """證交所 MI_MARGN（selectType=ALL）→ (資料日, {代號: [今日餘額, 前日餘額]})。日期以回應為準；認不得回 (None, {})。"""
    from fundamentals import _TWSE_WEB_MARGIN_FIELDS as F
    d = str((j or {}).get("date") or "")
    t = next((t for t in (j or {}).get("tables") or [] if isinstance(t, dict) and [str(f).strip() for f in t.get("fields") or []] == F), None)
    if not (len(d) == 8 and d.isdigit()) or j.get("stat") != "OK" or not t:
        return None, {}
    out = {}
    for r in t.get("data") or []:
        code = str(r[0]).strip() if r else ""
        if code and len(r) > 6:
            now, prev = _int(r[6]), _int(r[5])
            if now is not None and prev is not None and now >= 0 and prev >= 0:
                out[code] = [now, prev]
    return f"{d[:4]}-{d[4:6]}-{d[6:]}", out


def save_margin(market: str, day: Optional[str], rows: Dict[str, List[int]]) -> bool:
    """存一天的個股融資；內容沒變就不寫。任何失敗都不影響呼叫端。"""
    try:
        if not day or len(rows) < MARGIN_MIN[market]:
            if rows:
                logger.warning(f"chip_ranks：{market} 融資只有 {len(rows)} 檔（{day}），不存")
            return False
        import gap_repair
        k = MARGIN_KIND[market]
        if gap_repair.filled(k, day).get(day) == rows:
            return False
        gap_repair._put(k, day, rows, "twse_mi_margn" if market == "TSE" else "tpex_openapi")
        return True
    except Exception as e:
        logger.warning(f"chip_ranks 融資存檔：{type(e).__name__}")
        return False


def record_margin_report(j: Dict) -> bool:
    try:
        return save_margin("TSE", *parse_margin_report(j))
    except Exception as e:
        logger.warning(f"chip_ranks 融資解析：{type(e).__name__}")
        return False


def collect() -> Dict[str, str]:
    """應該已公布的最新一天還沒有個股融資，就各送一次請求去拿（證交所指定日期的報表、櫃買中心 OpenAPI 最新一期）。
    平常掃描抓融資總額時就已順手存下上市這一份，這裡只補沒存到的；回應日期不對就不存，下一輪再試。"""
    import freshness
    import gap_repair
    want, out = freshness.expected_date("21:30"), {}
    for mk, k in MARGIN_KIND.items():
        try:
            if want in gap_repair.filled(k, want):
                out[mk] = "have"
                continue
            if mk == "TSE":
                import twse_http
                if twse_http.www_down():               # 主站冷卻中不加請求
                    out[mk] = "cooldown"
                    continue
                ok = record_margin_report(gap_repair._twse(gap_repair.MARGIN.format(d=want.replace("-", "")), want))
            else:
                import official_pack as op
                rows = op._margin_rows("OTC")
                days = {x["date"] for x in rows.values()}
                ok = save_margin("OTC", days.pop() if len(days) == 1 else None,
                                 {c: [int(x["mb"]), int(x["mp"])] for c, x in rows.items() if x["mb"] is not None and x["mp"] is not None})
            out[mk] = "ok" if ok else "none"
        except Exception as e:
            out[mk] = type(e).__name__
            logger.warning(f"chip_ranks：{mk} 個股融資 {want} 沒取到（{type(e).__name__}: {str(e)[:60]}）")
    return out


# ───────── 來源：各自的最新官方日 ─────────
def _inst() -> Dict[str, Tuple[str, Dict[str, Tuple]]]:
    """{市場: (資料日, {代號: (外資, 投信)})}（張）。只抓到一部分、或由轉載來源寫入的日子不用。"""
    import market_history as mh
    from state_store import store
    out = {}
    ds = store.get_inst_dates(limit=5)
    st, m = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in ds])
    if st == "error":
        raise RuntimeError("meta")
    for d in ds:
        if d in (m.get("inst_partial") or {}) or (m.get(f"inst_source:{d}") or {}).get("source") == "finmind":
            continue
        rows = {c: (v["foreign_net"], v["trust_net"]) for c, v in (store.get_inst_day(d) or {}).items()}
        if rows:
            out["TSE"] = (d, rows)
            break
    d, rows = mh.otc_inst_latest()
    if d and rows:
        out["OTC"] = (str(d)[:10], {c: (v["foreign"], v["trust"]) for c, v in rows.items()})
    return out


def _streaks() -> Dict[str, Dict]:
    """{市場: {date, rows: {代號: [外資, 投信]}}}：到最新官方日為止連續幾個交易日同方向（買超為正、賣超為負，最多數到 STREAK_MAX）。
    往回遇到休市判斷不出、沒有存檔、只抓到一部分或轉載來源的日子就停：天數只會少算，不會跨過不知道的那天。"""
    import market_history as mh
    from state_store import store
    out = {}
    for mk, (day, now) in _inst().items():
        days = [day] + mh.prev_days(day, STREAK_MAX - 1)
        table = "inst_daily" if mk == "TSE" else "inst_daily_otc"
        bad = set()
        if mk == "TSE":
            st, m = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in days])
            if st == "error":
                raise RuntimeError("meta")
            bad = {d for d in days if d in (m.get("inst_partial") or {}) or (m.get(f"inst_source:{d}") or {}).get("source") == "finmind"}
        cur = {c: [[0, True], [0, True]] for c in now}             # [天數（帶正負）, 還在連續]
        for d in days:
            with store._conn() as c:                               # 一天一天讀，記憶體用量固定
                got = {} if d in bad else {r["code"]: (r["foreign_net"], r["trust_net"]) for r in
                                           c.execute(f"SELECT code, foreign_net, trust_net FROM {table} WHERE trade_date=?", (d,)).fetchall()}
            if not got:
                break
            for code, two in cur.items():
                v = got.get(code) or (None, None)
                for i in (0, 1):
                    n, on = two[i]
                    if on and v[i] and (not n or (v[i] > 0) == (n > 0)):
                        two[i][0] = n + (1 if v[i] > 0 else -1)
                    else:
                        two[i][1] = False
        out[mk] = {"date": day, "rows": {c: [None if now[c][i] is None else two[i][0] for i in (0, 1)] for c, two in cur.items() if not c.startswith("00")}}
    return out


def _margin() -> Dict[str, Tuple[str, Dict]]:
    import gap_repair
    from state_store import store
    gap_repair._ensure()
    out = {}
    with store._conn() as c:
        for mk, k in MARGIN_KIND.items():
            r = c.execute("SELECT trade_date, val FROM display_fill WHERE kind=? ORDER BY trade_date DESC LIMIT 1", (k,)).fetchone()
            if r:
                out[mk] = (str(r["trade_date"])[:10], json.loads(r["val"]))
    return out


_MD: Dict = {"t": 0.0, "v": None}          # 自選股用的個股融資（最近一天），5 分鐘重讀一次


def margin_latest(code: str) -> Optional[Dict]:
    """單檔最近一天的融資餘額與較前一日增減（張，官方個股融資融券存檔）；沒有回 None。資料庫讀不到往上拋。"""
    if _MD["v"] is None or time.time() - _MD["t"] > 300:
        _MD.update(v=_margin(), t=time.time())
    for d, m in _MD["v"].values():
        x = m.get(code)
        if x and x[0] is not None:
            return {"date": d, "bal": x[0], "chg": x[0] - x[1] if x[1] is not None else None}
    return None


def _weeks() -> Tuple[Optional[str], Optional[str], Dict[str, Tuple[float, float]]]:
    """(最新一週, 上一週, {代號: (本週千張比率, 上週)})；缺上一週時第二個是 None、名單是空的。"""
    import company_info as ci
    H = ci._dispersion_history()
    last = sorted({p.split(":")[0] for v in H.values() for p in v.split(";")[-2:] if p})[-2:]
    if not last:
        return None, None, {}
    iso = [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in last]
    if len(last) < 2 or (datetime.fromisoformat(iso[1]) - datetime.fromisoformat(iso[0])).days > WEEK_MAX:
        return iso[-1], None, {}
    out = {}
    for code, s in H.items():
        w = dict(p.split(":") for p in s.split(";")[-2:] if p)
        a, b = (w.get(d, ",,,").split(",")[1] for d in (last[1], last[0]))
        if a and b:
            out[code] = (float(a), float(b))
    return iso[1], iso[0], out


# ───────── 計算 ─────────
def _bars(cache: Dict, market: str, day: str) -> Dict:
    import official_bars as ob
    k = (market, day)
    if k not in cache:
        cache[k] = ob.day_rows(market, day)
    return cache[k]


def _base(code: str, b, names: Dict) -> Optional[List]:
    """[代號, 名稱, 類股, 收盤, 漲跌幅, 成交張數]；ETF、沒有成交價、量太小的不列。"""
    if code.startswith("00") or b is None or b.close is None or (b.volume or 0) < MIN_LOTS * 1000:
        return None
    m = names.get(code) or {}
    ok = isinstance(b.ref, float) and b.ref > 0
    return [code, m.get("name") or "", m.get("sector") or "", b.close, round((b.close / b.ref - 1) * 100, 2) if ok else None, round(b.volume / 1000)]


def _signature() -> str:
    """任何一份來源換日就變；只讀日期，不解開內容。"""
    from state_store import store
    import gap_repair
    import market_history as mh
    import official_bars as ob
    ob._ensure()
    gap_repair._ensure()
    mh.ensure_tables()
    with store._conn() as c:
        q = [("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM inst_daily WHERE trade_date=(SELECT MAX(trade_date) FROM inst_daily)", ()),
             ("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM inst_daily_otc WHERE trade_date=(SELECT MAX(trade_date) FROM inst_daily_otc)", ()),
             ("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM display_fill WHERE kind=?", (MARGIN_KIND["TSE"],)),
             ("SELECT MAX(trade_date) AS d, COUNT(*) AS n FROM display_fill WHERE kind=?", (MARGIN_KIND["OTC"],)),
             ("SELECT MAX(bar_date) AS d, COUNT(*) AS n FROM official_daily_bars", ()),
             ("SELECT MAX(id) AS d, COUNT(*) AS n FROM research_snapshots WHERE source='tdcc_holding_dist' AND status='ok'", ())]
        s = []
        for sql, a in q:
            try:
                r = c.execute(sql, a).fetchone()
                s.append([str(r["d"]), int(r["n"] or 0)])
            except Exception:                       # 快照表還沒建立（全新資料庫）
                s.append(None)
                break
    return json.dumps(s + ["st1"])


def compute(names: Dict) -> Dict:
    """各榜的完整名單（還沒排名）；哪一種資料缺了，就只少那一種並寫明原因。"""
    out: Dict = {}
    bars: Dict = {}

    def sec(key, fn):
        try:
            out[key] = fn()
        except Exception as e:
            logger.warning(f"chip_ranks {key}：{type(e).__name__}: {str(e)[:80]}")
            out[key] = {}

    def iv():
        r = {}
        for mk, (day, rows) in _inst().items():
            B = _bars(bars, mk, day)
            L = []
            for code, nets in rows.items():
                x = _base(code, B.get(code), names)
                if x:
                    v = B[code].volume / 1000
                    L.append(x + [[None if n is None else round(n / v * 100, 2) for n in nets], list(nets)])
            r[mk] = {"date": day, "rows": L} if B else {"date": day, "rows": [], "why": "no_bars"}
        return r

    def mg():
        r = {}
        for mk, (day, rows) in _margin().items():
            B = _bars(bars, mk, day)
            L = []
            for code, (now, prev) in rows.items():
                x = _base(code, B.get(code), names)
                if x and now != prev:
                    L.append(x + [[now - prev], round((now - prev) / prev * 100, 2) if prev else None, now])
            r[mk] = {"date": day, "rows": L} if B else {"date": day, "rows": [], "why": "no_bars"}
        return r

    def bg():
        import market_history as mh
        now, prev, W = _weeks()
        if not now:
            return {}
        if not prev:
            return {mk: {"date": now, "rows": [], "why": "no_prev_week"} for mk in ("TSE", "OTC")}
        nxt = (datetime.fromisoformat(now).replace(hour=0)).strftime("%Y-%m-%d")
        r = {}
        for mk in ("TSE", "OTC"):
            day = nxt if _bars(bars, mk, nxt) else next((d for d in mh.prev_days(nxt, 3) if _bars(bars, mk, d)), None)      # 集保資料日可能是休市的週六
            B = _bars(bars, mk, day) if day else {}
            L = []
            for code, (a, b) in W.items():
                x = _base(code, B.get(code), names)
                if x and a != b:
                    L.append(x + [[round(a - b, 2)], a, b])
            r[mk] = {"date": now, "prev": prev, "px_date": day, "rows": L} if B else {"date": now, "prev": prev, "rows": [], "why": "no_bars"}
        return r
    sec("iv", iv)
    sec("mg", mg)
    sec("bg", bg)
    sec("st", _streaks)
    return out


def refresh(force: bool = False) -> Dict:
    """重算並存起來；來源沒有換日就不算。"""
    from state_store import store
    sig = _signature()
    st, old = store.read_meta(META)
    if st == "error":
        return {"state": "db"}
    if not force and isinstance(old, dict) and old.get("sig") == sig:
        return {"state": "same"}
    try:
        from stock_universe import build_full_universe
        names = {str(s.get("code")): {"name": s.get("name"), "sector": s.get("sector")} for s in build_full_universe()}
    except Exception as e:
        logger.warning(f"chip_ranks 名稱：{type(e).__name__}")
        names = {}
    if not names:
        return {"state": "names"}
    t0 = time.time()
    v = {"sig": sig, "at": int(t0), "sec": compute(names)}
    if not store.set_meta(META, v):
        return {"state": "db"}
    with _lock:
        _mem.update(t=time.time(), v=v)
    logger.info("chip_ranks：" + "、".join(f"{k} {m} {x['date']} {len(x['rows'])} 檔" + (f"（{x['why']}）" if x.get("why") else "")
                                        for k, s in v["sec"].items() for m, x in s.items()) + f"，{time.time() - t0:.1f} 秒")
    return {"state": "ok"}


def _get() -> Dict:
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


def ranking(kind: str, market: str = "ALL", sector: str = "") -> Dict:
    """一個榜的前 20 名；市場與類股條件先套用再排名。兩市場資料日不同時只排較新的那一個。"""
    key, i, sg = KINDS[kind]
    S = (_get().get("sec") or {}).get(key) or {}
    want = [m for m in ("TSE", "OTC") if market in ("ALL", m)]
    out = {"kind": kind, "group": key, "min_lots": MIN_LOTS, "source": "official", "items": [],
           "markets": {m: {k: (S.get(m) or {}).get(k) for k in ("date", "prev", "px_date", "why")} for m in want}}
    dates = {S[m]["date"] for m in want if (S.get(m) or {}).get("rows")}
    out["date"] = max(dates) if dates else None
    out["dates_mismatch"] = len(dates) > 1
    for m in want:
        x = S.get(m) or {}
        if x.get("date") != out["date"] or not out["date"]:
            continue
        for r in x["rows"]:
            v = r[6][i]
            if v is None or v * sg <= 0 or (sector and r[2] != sector):
                continue
            it = {"code": r[0], "name": r[1], "sector": r[2], "market": m, "close": r[3], "change_pct": r[4], "volume_lots": r[5], "v": v}
            it.update({"net": r[7][i]} if key == "iv" else {"pct": r[7], "balance": r[8]} if key == "mg" else {"k1000": r[7], "k1000_prev": r[8]})
            out["items"].append(it)
    out["items"].sort(key=lambda x: (-x["v"] * sg, x["code"]))
    out["total"] = len(out["items"])
    out["items"] = out["items"][:TOP]
    return out


def streaks() -> Dict[str, Tuple[str, Dict[str, List]]]:
    """{市場: (資料日, {代號: [外資連續天數, 投信連續天數]})}；買超為正、賣超為負。"""
    return {m: (x["date"], x["rows"]) for m, x in ((_get().get("sec") or {}).get("st") or {}).items() if x.get("rows")}


def _reset_for_test() -> None:
    _MD.update(t=0.0, v=None)
    _mem.update(t=0.0, v=None)
