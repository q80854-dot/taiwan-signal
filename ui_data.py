"""新版畫面用的盤後資料組裝（2026-12-28）：總覽、自選股、個股時間軸、搜尋走勢。

· 全部唯讀：只讀資料庫存檔與已在記憶體的官方回應；加權指數、成交統計沿用既有端點的同一份快取，不新增來源。
· 沒有的格子一律 None（畫面顯示「—」），不補值；每個陣列都和同一份回應的日期軸等長。
· 研究級來源（Yahoo 日 K、FinMind）只給站主（research_access.allowed()，OWNER-1226-DATA-SCOPE）。會員的歷史價讀官方日線
  （official_bars.py，未還原，跨除權息的期間另外標明）；其餘沒有官方來源的欄位留 None，
  並由 limits 列出是哪幾欄，畫面據此說明，不寫成讀取失敗。
· 一次查完整份清單，不逐檔查資料庫；日誌不寫任何股票代號（自選股屬個人資料）。
· 只給畫面顯示，掃描、訊號、評分、風控都不讀。本模組不 import app。
"""
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
DAYS, INST_DAYS, AVG_N = 60, 20, 20
PTS = DAYS + 1          # 「近 60 個交易日漲跌」要 61 個收盤（期初那天當基準），和排行、類股同一個算法
MAP_N = 150                             # 總覽類股圖畫幾檔個股
INDEX_MONTHS = 14                       # 和總覽原本的走勢圖同一份快取（開機會預熱）
SPARK_MAX = 8                           # 搜尋最多替前幾檔附走勢
WHO = ("foreign", "trust", "dealer", "total")
LIMITS_NOTE = "這幾項的歷史資料來源不開放對外提供，會員版先留空；最新一天的官方盤後數字照常顯示。"
BARS_NOTE = "官方日線還在累積，這幾檔目前還沒有存到歷史收盤；最新一天的官方盤後數字照常顯示。"


def _now() -> datetime:
    return datetime.now(_TPE).replace(tzinfo=None)


def _owner() -> bool:
    import research_access
    return research_access.allowed()


def _numv(v) -> Optional[float]:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _pct(a, b) -> Optional[float]:
    a, b = _numv(a), _numv(b)
    return round((a / b - 1) * 100, 2) if a and b and b > 0 else None


def _ymd(v) -> Optional[str]:
    s = str(v or "").replace("-", "")[:8]
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.isdigit() else None


def _open_day(s: str) -> bool:
    import freshness
    return bool(freshness.is_trading_day(datetime.strptime(s, "%Y-%m-%d")))


def _back(d: str, days: int) -> str:
    return (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")


def _months_ago(d: str, n: int) -> str:
    y, m, dd = int(d[:4]), int(d[5:7]) - n, int(d[8:10])
    while m <= 0:
        y, m = y - 1, m + 12
    for k in range(dd, 27, -1):
        try:
            return date(y, m, k).isoformat()
        except ValueError:
            continue
    return date(y, m, min(dd, 27)).isoformat()


# ───────── 加權指數與官方盤後行情 ─────────
def _taiex(budget: Optional[float] = None) -> Tuple[List[Tuple[str, float]], bool]:
    """([(日期, 收盤)…舊到新], 是否沿用舊資料)。完全沒有而且背景還在抓：丟 req_budget.Pending。"""
    import data_fetcher as df
    pts, lg = df.twse_index_history_web(INDEX_MONTHS, budget)
    return [(p[0], p[4]) for p in pts or []], bool(lg)


def _turnover(budget: float = 0.0) -> Tuple[Dict[str, float], bool]:
    """({日期: 成交金額（元）}, 是否沿用舊資料)；還在背景抓就丟 Pending。"""
    import data_fetcher as df
    st, lg = df.twse_market_stats_web(2, budget=budget)
    return {d: v["value"] for d, v in (st or {}).items() if _numv((v or {}).get("value"))}, bool(lg)


def _closed_rows() -> List[Dict]:
    """官方盤後行情（上市＋上櫃）。盤中取樣、階段不明的列不用，和會員版行情同一規則（build_live_universe）。"""
    from stock_universe import build_full_universe, quote_phase
    return [r for r in build_full_universe()
            if not (r.get("intraday_base") or r.get("phase_unknown") or r.get("live")) and quote_phase(r) == "close"]


def _quote(r: Optional[Dict]) -> Optional[Dict]:
    """這一列的官方收盤；沒成交、只有參考價的不算收盤。"""
    if not r or not r.get("quote_date") or not (_numv(r.get("close")) or 0) > 0:
        return None
    if r.get("no_trade_today") or r.get("no_trade_date") or r.get("price_is_ref"):
        return None
    return {"date": r["quote_date"], "close": r["close"], "change": _numv(r.get("change")), "change_pct": _numv(r.get("change_pct"))}


def _ticker(code: str, market: Optional[str]) -> str:
    return code + (".TWO" if str(market or "").upper() in ("OTC", "TPEX", "TWO") else ".TW")


def _axis(pts: List[Tuple[str, float]], extra: Iterable[Optional[str]] = ()) -> List[str]:
    """日期軸＝加權指數有收盤的日子；個股行情已經是更新的交易日、指數檔還沒跟上時，把那一天接在最後（當天的加權指數留空）。"""
    ds = [d for d, _ in pts]
    today = _now().strftime("%Y-%m-%d")
    for d in sorted({x for x in extra if x}):
        if ds and ds[-1] < d <= today and _open_day(d):
            ds.append(d)
    return ds


# ───────── 三大法人 ─────────
def _allowed_days(days: List[str]) -> set:
    """這些日子的法人資料看不看得到：會員不給研究級來源補的日子；來源無法讀取就往上拋，不把來源不明的當官方。"""
    return set(days) if _owner() or not days else set(days) - backup_days(days)


def backup_days(days: List[str]) -> set:
    """這些日子裡，上市三大法人不是證交所原檔、由轉載來源補上的是哪幾天；來源無法讀取就往上拋。"""
    from state_store import store
    st, m = store.read_metas([f"inst_source:{d}" for d in days])
    if st != "ok":
        raise RuntimeError("inst_source")
    return {d for d in days if (m.get(f"inst_source:{d}") or {}).get("source") == "finmind"}


def _inst_market(since: str, mark_partial=None) -> Dict[str, Dict]:
    """全部上市股票三大法人買賣超加總（張），{日期: {foreign, trust, dealer, total}}。"""
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute(
            "SELECT trade_date, SUM(foreign_net) AS f, SUM(trust_net) AS tr, SUM(total_net) AS t, COUNT(*) AS n FROM inst_daily "
            "WHERE trade_date>=? GROUP BY trade_date ORDER BY trade_date DESC", (since,)).fetchall()
    days = [{"date": r["trade_date"], "foreign": r["f"], "trust": r["tr"], "total": r["t"], "n": int(r["n"] or 0),
             "dealer": r["t"] - r["f"] - r["tr"] if None not in (r["t"], r["f"], r["tr"]) else None} for r in rows]
    if mark_partial:
        days = mark_partial(days)
    ok = _allowed_days([d["date"] for d in days])
    return {d["date"]: {k: (int(d[k]) if d[k] is not None else None) for k in WHO} for d in days if d["date"] in ok}


def _inst_amounts() -> Dict[str, Dict]:
    """三大法人買賣差額（億元）。只用證交所買賣金額統計表：外資有站內留存的歷史，其餘只有最新一天（記憶體裡的官方回應）。"""
    from state_store import store
    st, h = store.read_meta("bfi82u_hist")
    if st == "error":
        raise RuntimeError("bfi82u_hist")
    by = {}
    for d, v in (h or {}).items():
        if _ymd(d) and _numv(v) is not None:
            by[_ymd(d)] = {"foreign": round(v / 1e8, 1), "trust": None, "dealer": None, "total": None}
    import gap_repair
    for d, x in gap_repair.filled("inst_amt", _back(_now().strftime("%Y-%m-%d"), 90)).items():      # 指定日期補回的同一張官方表，三大法人都有
        by[d] = {k: round(x[k] / 1e8, 1) if _numv(x.get(k)) is not None else None for k in WHO}
    import data_fetcher as df
    ent = df._cache.get("foreign_total")
    c = ((ent or {}).get("data") or {}) if isinstance(ent, dict) else {}
    if c.get("source") == "twse_bfi82u" and _ymd(c.get("date")):
        am = c.get("amounts") or {}
        row = {k: round(am[k] / 1e8, 1) if _numv(am.get(k)) is not None else None for k in WHO}
        if any(v is not None for v in row.values()):
            by[_ymd(c["date"])] = row
    return by


def _inst_block(axis: List[str], mark_partial=None, streak=None) -> Dict:
    ds = axis[-INST_DAYS:]
    lots, amt = _inst_market(_back(ds[-1], 50), mark_partial), _inst_amounts()
    out = {"dates": ds, "source": "證交所三大法人買賣超日報、買賣金額統計表"}
    seq = [{"date": d, **lots[d]} for d in sorted(lots, reverse=True)]
    for k in WHO:
        a = [(lots.get(d) or {}).get(k) for d in ds]
        b = [(amt.get(d) or {}).get(k) for d in ds]
        last = next((d for d in reversed(ds) if (lots.get(d) or {}).get(k) is not None or (amt.get(d) or {}).get(k) is not None), None)
        out[k] = {"lots": a, "amt": b, "streak": streak(seq, k) if streak else 0,
                  "last": {"date": last, "lots": (lots.get(last) or {}).get(k), "amt": (amt.get(last) or {}).get(k)} if last else None}
    return out


# ───────── 類股、漲跌家數 ─────────
_ALIAS = {"觀光事業": "觀光餐旅"}          # 證交所 2023 年改名，產業代碼表仍是舊名
_NOT_SECTOR = {"其他", "未分類", "管理股票", "存託憑證", "ETF", "電子工業", ""}
_sec_mem = {"at": 0.0, "v": None}
_sec_lock = threading.Lock()


def _norm(s) -> str:
    """類股短名：半導體業／半導體 → 半導體，用來把產業分類和官方類股指數對起來。"""
    s = str(s or "").strip()
    s = _ALIAS.get(s, s)
    for t in ("工業", "業"):
        if s.endswith(t) and len(s) > len(t) + 1:
            return s[:-len(t)]
    return s


def _breadth(rows: List[Dict], market: str) -> Optional[Dict]:
    """漲跌家數：股票、不含 ETF，只算多數股票所在的那個交易日（和 stock_universe.get_market_breadth 同一口徑）。"""
    from stock_universe import dominant_quote_key, limit_state
    g = [r for r in rows if r.get("market") == market and not r.get("is_etf")]
    key = dominant_quote_key(g)
    g = [r for r in g if key and r.get("quote_date") == key[0] and _numv(r.get("change_pct")) is not None]
    if not g:
        return None
    try:
        import market_extras
        no_limit = set(((market_extras._cache.get("v") or {}).get("no_limit")) or [])      # 新上市前五日沒有漲跌停；只讀快取
    except Exception:
        no_limit = set()
    ls = [0 if r.get("code") in no_limit else limit_state(r) for r in g]
    up, dn = sum(r["change_pct"] > 0 for r in g), sum(r["change_pct"] < 0 for r in g)
    return {"date": key[0], "up": up, "down": dn, "flat": len(g) - up - dn,
            "limit_up": sum(x == 1 and r["change_pct"] > 0 for x, r in zip(ls, g)),
            "limit_down": sum(x == -1 and r["change_pct"] < 0 for x, r in zip(ls, g)),
            "scope": ("上市" if market == "TSE" else "上櫃") + "股票（不含 ETF）"}


def _weighted_pct(day: str) -> Dict[str, Tuple[float, float]]:
    """類股漲跌幅的估算（官方類股指數還沒有這一天時用）：以前一日市值加權的成分股漲跌幅。
    回 {代號: (權重, 漲跌幅%)}，沿用權值股貢獻已算好的那一份，不觸發計算。"""
    import index_contrib
    c = index_contrib._cache.get("data") or {}
    if not c.get("ok") or c.get("date") != day:
        from state_store import store
        st, c = store.read_meta("index_contrib_last")
        if st != "ok" or not isinstance(c, dict) or not c.get("ok") or c.get("date") != day:
            return {}
    return {r[0]: (r[2], r[3]) for r in c.get("all") or [] if _numv(r[2]) and _numv(r[3]) is not None}


def _sectors(rows: List[Dict], axis: List[str]) -> Optional[Dict]:
    from state_store import store
    from stock_universe import dominant_quote_key
    g = [r for r in rows if r.get("market") == "TSE" and not r.get("is_etf") and r.get("sector") not in _NOT_SECTOR]
    key = dominant_quote_key(g)
    if not key:
        return None
    day = key[0]
    g = [r for r in g if r.get("quote_date") == day]
    st, m = store.read_meta("tse_sector_index")
    if st == "error":
        raise RuntimeError("tse_sector_index")
    m = m or {}
    label = lambda n: _norm(n[:-len("類指數")]) if n.endswith("類指數") else _norm(n)
    last = m.get("last") or {}
    off = {label(n): v[1] for n, v in (last.get("items") or {}).items()} if last.get("date") == day else {}
    est = {} if off else _weighted_pct(day)
    basis = "official_index" if off else ("cap_weighted" if est else None)
    ds60, pos = axis[-DAYS:], {d: i for i, d in enumerate(m.get("d") or [])}
    hist = {label(n): v for n, v in (m.get("s") or {}).items() if len(v) == len(pos)}
    acc: Dict[str, Dict] = {}
    top: Dict[str, List[list]] = {}                     # 類股圖的個股：成交金額最大的 MAP_N 檔，其餘由畫面併成「其他」
    for r in sorted((r for r in g if (_numv(r.get("trade_value")) or 0) > 0), key=lambda r: -r["trade_value"])[:MAP_N]:
        top.setdefault(r["sector"], []).append([r["code"], r.get("name") or r["code"], _numv(r.get("change_pct")), round(r["trade_value"] / 1e8, 1)])
    for r in g:
        a = acc.setdefault(r["sector"], {"n": 0, "v": 0.0, "miss": 0, "w": 0.0, "wp": 0.0, "up": 0, "dn": 0, "flat": 0})
        c = _numv(r.get("change_pct"))
        a["up"], a["dn"] = a["up"] + (c is not None and c > 0), a["dn"] + (c is not None and c < 0)
        a["flat"] += c == 0                             # 官方註記不比價（除權息等）的沒有漲跌幅，不能算成平盤
        a["n"] += 1
        tv = _numv(r.get("trade_value"))
        a["v"], a["miss"] = a["v"] + (tv or 0), a["miss"] + (tv is None)
        if r["code"] in est:
            w, p = est[r["code"]]
            a["w"], a["wp"] = a["w"] + w, a["wp"] + w * p
    items = []
    for sec, a in acc.items():
        k = _norm(sec)
        h = hist.get(k)
        cl = [h[pos[d]] if d in pos else None for d in ds60] if h else None
        if cl and not any(x is not None for x in cl):
            cl = None
        base = h[pos[axis[-DAYS - 1]]] if cl and len(axis) > DAYS and axis[-DAYS - 1] in pos else None    # 往前第 60 個交易日，和市場總覽、排行榜同一個算法
        items.append({"name": sec, "label": k, "n": a["n"],
                      "pct": off.get(k) if off else (round(a["wp"] / a["w"], 2) if a["w"] else None),
                      "amt": round(a["v"] / 1e8, 1) if a["miss"] < a["n"] else None, "amt_miss": a["miss"],
                      "closes": cl, "pct60": _pct(cl[-1], base) if cl else None,
                      "up": a["up"], "down": a["dn"], "flat": a["flat"], "top": top.get(sec) or []})
    items.sort(key=lambda x: (x["amt"] is None, -(x["amt"] or 0)))
    return {"date": day, "scope": "上市", "pct_basis": basis, "dates": ds60, "items": items,
            "closes_since": (m.get("d") or [None])[0]}


def sector_matches(q: str) -> List[Dict]:
    """名稱含關鍵字的類股（搜尋用），附當日漲跌幅；每 60 秒最多算一次，只留最新一份。"""
    from stock_universe import INDUSTRY_CODE_MAP, _norm_q
    k = _norm_q(q)
    if not k or k.isdigit():
        return []
    hit = [n for n in INDUSTRY_CODE_MAP.values() if n not in _NOT_SECTOR and (k in _norm_q(n) or k in _norm_q(_norm(n)))]
    if not hit:
        return []
    with _sec_lock:
        if time.time() - _sec_mem["at"] > 60:
            try:
                b = _sectors(_closed_rows(), []) or {}
                _sec_mem["v"] = (b.get("date"), {i["name"]: i["pct"] for i in b.get("items") or []}, b.get("pct_basis"))
            except Exception as e:
                logger.warning(f"ui_data 類股比對: {type(e).__name__}")
                _sec_mem["v"] = (None, {}, None)
            _sec_mem["at"] = time.time()
        day, pct, basis = _sec_mem["v"]
    out = [{"name": n, "label": _norm(n), "pct": pct.get(n), "date": day if n in pct else None, "scope": "上市", "est": basis == "cap_weighted"} for n in hit]
    return sorted(out, key=lambda r: (_norm_q(r["label"]) != k, not _norm_q(r["label"]).startswith(k)))[:12]


# ───────── 總覽 ─────────
def _tx_block(axis: List[str]) -> Dict:
    """外資臺股期貨淨未平倉（大台等效，口）。會員只看有註明來源是期交所的日子；最新一天另由 taifex_last 確認來源。"""
    from state_store import store
    import taifex
    st, m = store.read_metas(["taifex_hist", "taifex_last"])
    if st != "ok":
        raise RuntimeError("taifex")
    own, today, by = _owner(), _now().strftime("%Y-%m-%d"), {}
    for d, h in (m.get("taifex_hist") or {}).items():
        if isinstance(h, dict) and (h.get("v") or 0) >= taifex.FUT_V and d <= today and (own or h.get("src") == "taifex"):
            v = _numv((h.get("equiv") or {}).get("外資及陸資"))
            if v is not None:
                by[d] = v
    import gap_repair
    for d, x in gap_repair.filled("tx", axis[-DAYS:][0]).items():     # 漏抓後從期交所網站補回的日子；已有的不動
        if d <= today and _numv(x.get("外資及陸資")) is not None:
            by.setdefault(d, x["外資及陸資"])
    f = (m.get("taifex_last") or {}).get("futures") or {}
    if f.get("date") and f["date"] <= today and (m["taifex_last"].get("rv") or 0) >= taifex.FUT_V and (own or taifex._fut_src(f) == "taifex"):
        v = _numv(((f.get("items") or {}).get("外資及陸資") or {}).get("equiv_net_oi"))
        if v is not None:
            by[f["date"]] = v
    ds = axis[-DAYS:]
    vals = [by.get(d) for d in ds]
    i = next((k for k in range(len(ds) - 1, -1, -1) if vals[k] is not None), None)
    return {"dates": ds, "foreign": vals, "date": ds[i] if i is not None else None, "last": vals[i] if i is not None else None,
            "change": vals[i] - vals[i - 1] if i and vals[i - 1] is not None else None,
            "have": sum(v is not None for v in vals), "unit": "口（大台等效）", "source": "臺灣期貨交易所"}


def margin_history(days: int = DAYS) -> List[Dict]:
    """上市融資餘額逐日序列 [{d, v 億元}]，舊到新；只用站內真的存下來的日子，缺的不補。
    會員只看確定來自證交所的（手動回填表一律是證交所；每日存檔要有來源記號），轉載或來源不明的只給站主並附 src。"""
    from state_store import store
    own, t = _owner(), _now().strftime("%Y-%m-%d")
    since, by = _back(t, days * 2), {}
    with store._conn() as conn:
        for r in conn.execute("SELECT bar_date,balance FROM margin_chg_daily_history WHERE bar_date>=? AND bar_date<=?", (since, t)).fetchall():
            if (_numv(r["balance"]) or 0) > 0:
                by[r["bar_date"]] = {"v": round(r["balance"] / 1e5, 1)}
    st, h = store.read_meta("margin_balance_history")
    if st == "error":
        raise RuntimeError("margin_balance_history")
    for x in h or []:
        d, v = _ymd((x or {}).get("date")), _numv((x or {}).get("balance"))
        ok = (x or {}).get("src") == "twse_official"
        if d and v and v > 0 and since <= d <= t and (ok or (own and d not in by)):
            by[d] = {"v": round(v / 1e5, 1), **({} if ok else {"src": x.get("src") or "unknown"})}
    import gap_repair
    for d, x in gap_repair.filled("margin", since).items():          # 漏抓後補回的官方值；已有的不動
        if d <= t and (d not in by or by[d].get("src")):
            by[d] = {"v": round(x["balance"] / 1e5, 1)}
    return [{"d": d, **by[d]} for d in sorted(by)][-days:]


def flow_days(*series, n: int = 40) -> Optional[List[str]]:
    """幾份逐日序列（[{d}]）共用的日期軸：最近 n 個官方交易日，從最早有資料那天起，舊到新。
    交易日曆確認不到整段時回 None：呼叫端只能列出有資料的日子，並說明可能有缺。"""
    import market_history as mh
    have = sorted({str(x["d"]) for s in series for x in s or [] if (x or {}).get("d")})
    if not have:
        return []
    pv = mh.prev_days(have[-1], n - 1)
    if len(pv) < n - 1 and not (pv and pv[-1] <= have[0]) and len(have) > 1:
        return None
    lo = max(have[0], pv[-1]) if len(pv) == n - 1 else have[0]
    return sorted({d for d in (*pv, *have) if d >= lo})[-n:]


def _turnover_block(val: Dict[str, float]) -> Optional[Dict]:
    ds = sorted(val)
    if not ds:
        return None
    prev = [val[d] for d in ds[:-1]][-AVG_N:]
    avg = sum(prev) / AVG_N if len(prev) == AVG_N else None
    return {"date": ds[-1], "value": round(val[ds[-1]] / 1e8, 1), "avg20": round(avg / 1e8, 1) if avg else None,
            "vs20_pct": round((val[ds[-1]] / avg - 1) * 100, 1) if avg else None, "avg20_n": len(prev)}


def market_daily(mark_partial=None, streak=None) -> Tuple[Dict, bool]:
    """總覽一次給完。回傳 (內容, 是否完整)：有區塊無法讀取或沿用舊資料時第二個值為 False，呼叫端不放進共用快取。"""
    import data_fetcher as df
    try:
        _turnover()                                    # 先在背景開抓，和指數同時進行
    except Exception:
        pass
    pts, stale = _taiex()                              # 完全沒有就丟 Pending（整份回 503，前端再試）
    if not pts:
        raise RuntimeError("加權指數沒有資料")
    all_ds, cls = [d for d, _ in pts], dict(pts)
    start = _months_ago(all_ds[-1], 12)
    ds = [d for d in all_ds if d >= start]
    cl = [cls[d] for d in ds]
    hi = max(range(len(cl)), key=lambda i: (cl[i], i))
    out = {"ok": True, "date": ds[-1], "limits": [], "limits_note": None, "partial": [], "index": {
        "dates": ds, "closes": cl, "close": cl[-1], "change": round(cl[-1] - cl[-2], 2) if len(cl) > 1 else None,
        "change_pct": _pct(cl[-1], cl[-2]) if len(cl) > 1 else None, "high": {"date": ds[hi], "close": cl[hi]},
        "missing_months": [f"{m[:4]}-{m[4:]}" for m in df._index_missing_months([(d, 0, 0, 0, c) for d, c in pts], INDEX_MONTHS)
                           if f"{m[:4]}-{m[4:]}" >= start[:7]],
        "source": "臺灣證券交易所"}}

    def take(key, fn):
        try:
            out[key] = fn()
            if out[key] is None:
                out["partial"].append(key)
        except Exception as e:                         # 含 Pending：背景還在抓
            logger.warning(f"ui_data {key}: {type(e).__name__}")
            out[key] = None
            out["partial"].append(key)

    def _to():
        nonlocal stale
        v, lg = _turnover(1.0)
        stale = stale or lg
        return _turnover_block(v)
    take("turnover", _to)
    rows = None
    try:
        rows = _closed_rows()
    except Exception as e:
        logger.warning(f"ui_data 行情: {type(e).__name__}")
    if rows is None:
        out.update(breadth=None, sectors=None)
        out["partial"] += ["breadth", "sectors"]
    else:
        def _br():
            b = {"tse": _breadth(rows, "TSE"), "otc": _breadth(rows, "OTC")}
            return b if any(b.values()) else None
        take("breadth", _br)
        take("sectors", lambda: _sectors(rows, all_ds))
    take("inst", lambda: _inst_block(all_ds, mark_partial, streak))
    take("tx", lambda: _tx_block(all_ds))
    if stale:
        out["stale"] = True
    return out, not (stale or out["partial"])


# ───────── 多檔 60 日序列（自選股、搜尋）─────────
def _bars(tickers: List[str], since: str, cols: str = "close") -> Dict[str, Dict[str, Dict]]:
    """{ticker: {日期: 列}}：研究級來源的還原日 K，只給站主。會員走 _official()。"""
    if not tickers:
        return {}
    from state_store import store
    ph = ",".join("?" * len(tickers))
    with store._conn() as conn:
        rows = conn.execute(
            f"SELECT ticker, bar_date, {cols}, source FROM ohlcv_bars WHERE tf_key='daily' AND ticker IN ({ph}) AND bar_date>=? "
            "AND close>0 AND COALESCE(is_final,1)=1", (*tickers, since)).fetchall()
    out: Dict[str, Dict[str, Dict]] = {}
    for r in rows:
        out.setdefault(r["ticker"], {})[str(r["bar_date"])[:10]] = r
    return out


def _official(tickers: Iterable[str], since: str) -> Tuple[Dict[str, Dict], Dict[str, set]]:
    """會員看的官方日線（未還原）：({ticker: {日期: Bar}}, {ticker: 那個市場有存檔的日期})。"""
    import official_bars
    at = {t: ("OTC" if t.endswith(".TWO") else "TSE", t.split(".")[0]) for t in tickers}
    mk: Dict[str, List[str]] = {}
    for m, code in at.values():
        mk.setdefault(m, []).append(code)
    got, days = official_bars.load(mk, since)
    return {t: got[m].get(code) or {} for t, (m, code) in at.items()}, {t: days[m] for t, (m, _) in at.items()}


def _coverage(dates: List[str], closes: List[Optional[float]]) -> Dict:
    """這一段實際有幾天、從哪天開始有。"""
    ds = [d for d, c in zip(dates, closes) if c is not None]
    return {"have": len(ds), "since": ds[0] if ds else None}


def _crosses(brk: Dict[str, Optional[bool]], span: List[str]) -> Optional[bool]:
    """span（期初日之後到期末日）有沒有跨過除權息、減資等參考價變動。None＝中間有日子無法判斷。"""
    v = [brk.get(d) for d in span]
    return True if True in v else None if None in v else False


def _volumes(codes: List[str], since: str) -> Dict[str, Dict[str, float]]:
    """官方每日成交量（張）{代號: {日期: 張}}。"""
    if not codes:
        return {}
    from state_store import store
    store._ensure_ov()
    with store._conn() as conn:
        rows = conn.execute(f"SELECT code, bar_date, lots FROM official_volume WHERE code IN ({','.join('?' * len(codes))}) AND bar_date>=?",
                            (*codes, since)).fetchall()
    out: Dict[str, Dict[str, float]] = {}
    for r in rows:
        if _numv(r["lots"]) is not None:
            out.setdefault(r["code"], {})[str(r["bar_date"])[:10]] = r["lots"]
    return out


def _inst_codes(codes: List[str], since: str) -> Dict[str, Dict[str, Dict]]:
    """個股三大法人買賣超（張）{代號: {日期: {foreign, trust, dealer, total}}}。上市、上櫃都是逐日存檔（上櫃自 12/27 起），再補記憶體裡官方最新一天。"""
    if not codes:
        return {}
    from state_store import store
    with store._conn() as conn:
        rows = conn.execute("SELECT code, trade_date, foreign_net AS f, trust_net AS tr, total_net AS t FROM inst_daily "
                            f"WHERE code IN ({','.join('?' * len(codes))}) AND trade_date>=?", (*codes, since)).fetchall()
    ok = _allowed_days(sorted({r["trade_date"] for r in rows}))
    out: Dict[str, Dict[str, Dict]] = {}
    for r in rows:
        if r["trade_date"] in ok:
            f, tr, t = r["f"], r["tr"], r["t"]
            out.setdefault(r["code"], {})[r["trade_date"]] = {
                "foreign": f, "trust": tr, "total": t, "dealer": t - f - tr if None not in (f, tr, t) else None}
    miss = [c for c in codes if c not in out]
    if miss:                                       # 上櫃：12/27 起每天存一份官方檔
        import market_history
        for c, days in market_history.otc_inst_since(miss, since).items():
            out[c] = {d: v for d, v in days.items() if _open_day(d)}
    import official_pack
    otc = (official_pack._cache.get("tpex_inst") or {}).get("data") or {}
    for c in codes:
        x = otc.get(c)
        if x and x.get("date") and (c in miss):
            out.setdefault(c, {}).setdefault(x["date"], {k: x.get(k) for k in WHO})
    return out


def _vol_ratio(vol: Dict[str, float], axis: List[str]) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """(最近一天成交量, 對前 20 個交易日均量的倍數, 日期)；前 20 天缺任何一天就不算倍數。"""
    i = next((k for k in range(len(axis) - 1, -1, -1) if axis[k] in vol), None)
    if i is None:
        return None, None, None
    prev = [vol.get(d) for d in axis[max(0, i - AVG_N):i]]
    avg = sum(prev) / AVG_N if len(prev) == AVG_N and None not in prev else None
    return vol[axis[i]], round(vol[axis[i]] / avg, 2) if avg else None, axis[i]


def _spark(items: List[Dict], axis: List[str], rows: Dict[str, Dict], with_inst: bool = True) -> Dict[str, Dict]:
    """items：[{code, market}]。一次查完（日 K、成交量、法人各一句 SQL），不逐檔查。"""
    own = _owner()
    ds60, ds20 = axis[-PTS:], axis[-INST_DAYS:]
    codes = list(dict.fromkeys(str(i["code"]) for i in items if i.get("code")))
    tk = {c: _ticker(c, (rows.get(c) or {}).get("market") or next((i.get("market") for i in items if str(i.get("code")) == c), None)) for c in codes}
    bars, stored = (_bars(list(tk.values()), ds60[0]), {}) if own else _official(tk.values(), ds60[0])
    vols = _volumes(codes, axis[-(AVG_N + PTS):][0])
    inst = _inst_codes(codes, ds20[0]) if with_inst else {}
    out = {}
    for c in codes:
        b, q = bars.get(tk[c]) or {}, _quote(rows.get(c))
        px = {d: r["close"] if own else r.close for d, r in b.items()}
        if q and (not own or q["date"] not in px):       # 最新一天的官方收盤：還原價在最新一天等於成交價
            px[q["date"]] = q["close"]
        cl = [px.get(d) for d in ds60]
        v = {} if own else {d: r.volume / 1000 for d, r in b.items()}
        v.update(vols.get(c) or {})
        if q and _numv((rows.get(c) or {}).get("volume_lots")) is not None:
            v[q["date"]] = rows[c]["volume_lots"]
        vol, vx, vd = _vol_ratio(v, axis)
        ex = False
        if not own:
            import official_bars
            ex = _crosses(official_bars.breaks(ds60, b, stored[tk[c]]), ds60[1:])
        p60 = _pct(cl[-1], cl[0]) if len(cl) == PTS else None
        out[c] = {"closes": cl, "adjusted": own, "adj": "back" if own else "none", **_coverage(ds60, cl), "stored": bool(b),
                  "pct60": p60, "pct60_ex": ex if p60 is not None else None,
                  "vol": int(vol) if vol is not None else None, "vol_x": vx, "vol_date": vd}
        if with_inst:
            it = [((inst.get(c) or {}).get(d) or {}).get("total") for d in ds20]
            k = next((n for n in range(len(ds20) - 1, -1, -1) if it[n] is not None), None)
            out[c].update(inst=it, inst_last=it[k] if k is not None else None, inst_date=ds20[k] if k is not None else None)
    return out


def _limits(own: bool, keys: List[str]) -> Dict:
    """會員沒有的欄位。沒有存到官方日線是還在累積，其餘是來源不開放，兩種說明不同。"""
    if own or not keys:
        return {"limits": [], "limits_note": None}
    return {"limits": keys, "limits_note": BARS_NOTE if set(keys) <= {"closes", "ohlc"} else LIMITS_NOTE}


def _take_stored(sp: Dict[str, Dict]) -> List[str]:
    """整段都沒有官方日線才算「closes 沒有」；拿掉只供內部判斷的欄位。"""
    any_stored = [x.pop("stored") for x in sp.values()]
    return ["closes"] if any_stored and not any(any_stored) else []


def watch_series(items: List[Dict], mark_partial=None) -> Dict:
    """自選股近 60 個交易日（只算傳進來的這份清單）。無法讀取就回 ok=False，不影響清單本身。"""
    import req_budget
    try:
        pts, _ = _taiex(1.5)
        if not pts:
            return {"ok": False}
        rows = {r["code"]: r for r in _closed_rows()}
        axis = _axis(pts, {(_quote(rows.get(str(i.get("code")))) or {}).get("date") for i in items})
        cls, ds20 = dict(pts), axis[-INST_DAYS:]
        try:
            to, _ = _turnover()
            days = sorted(to)
            _, tx_x, _ = _vol_ratio(to, days)
        except Exception:
            tx_x = None
        mk = amt = None
        try:
            mk = _inst_market(ds20[0], mark_partial)
            amt = _inst_amounts()
        except Exception as e:
            logger.warning(f"ui_data 大盤法人: {type(e).__name__}")
        last = next((d for d in reversed(ds20) if ((amt or {}).get(d) or {}).get("total") is not None), None)
        sp = _spark(items, axis, rows)
        miss = _take_stored(sp)
        return {"ok": True, "date": pts[-1][0], "dates": axis[-PTS:], "taiex": [cls.get(d) for d in axis[-PTS:]],
                "taiex_pct": _pct(pts[-1][1], pts[-2][1]) if len(pts) > 1 else None, "taiex_turnover_x": tx_x,
                "inst_dates": ds20,
                "market_inst": {"lots": [((mk or {}).get(d) or {}).get("total") for d in ds20],
                                "last_amt": amt[last]["total"] if last else None, "last_date": last},
                "items": sp, **_limits(_owner(), miss)}
    except req_budget.Pending:
        return {"ok": False, "pending": True}
    except Exception as e:
        logger.warning(f"ui_data 自選股序列: {type(e).__name__}")
        return {"ok": False}


def search_series(items: List[Dict]) -> Tuple[List[Dict], Dict]:
    """搜尋結果：替前幾檔附走勢。回傳 (新的列, spark 區塊)，不改傳入的物件。"""
    import req_budget
    head = items[:SPARK_MAX]
    try:
        pts, _ = _taiex(1.5)
        if not pts:
            return items, {"ok": False}
        rows = {r["code"]: r for r in _closed_rows()}
        axis = _axis(pts, {(_quote(rows.get(str(i.get("code")))) or {}).get("date") for i in head})
        sp, cls = _spark(head, axis, rows, with_inst=False), dict(pts)
        miss = _take_stored(sp)
        keep = ("closes", "pct60", "pct60_ex", "vol_x", "adjusted", "adj", "have", "since")
        out = [dict(i, **{k: sp[str(i["code"])][k] for k in keep}) if str(i.get("code")) in sp else i for i in head] + items[SPARK_MAX:]
        tx = [cls.get(d) for d in axis[-PTS:]]
        return out, {"ok": True, "dates": axis[-PTS:], "taiex": tx, "taiex_pct60": _pct(tx[-1], tx[0]) if len(tx) == PTS else None,
                     **_limits(_owner(), miss)}
    except req_budget.Pending:
        return items, {"ok": False, "pending": True}
    except Exception as e:
        logger.warning(f"ui_data 搜尋走勢: {type(e).__name__}")
        return items, {"ok": False}


# ───────── 個股時間軸：公布日與期別 ─────────
_CN = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}
_RX_Q = re.compile(r"(\d{3})\s*年度?\s*第?\s*([一二三四1-4])\s*季")
_RX_YEAR = re.compile(r"(\d{3})\s*年度")
_RX_M = re.compile(r"(\d{3})\s*年(?:度)?\s*(\d{1,2})\s*月份?.{0,8}營(?:業收入|收)")
_RX_FIN = re.compile(r"財務報(?:告|表)|財報")
_RX_SKIP = re.compile(r"更正|補充|補正|澄清|預計|將於|召開|代子公司|子公司")
_RX_DIV = re.compile(r"股利|股息|除權|除息|配息|配股")


def _next_open(d: str) -> str:
    x = datetime.strptime(d, "%Y-%m-%d")
    for _ in range(15):
        if _open_day(x.strftime("%Y-%m-%d")):
            break
        x += timedelta(days=1)
    return x.strftime("%Y-%m-%d")


def revenue_deadline(period: str) -> str:
    """月營收法定公布期限：次月 10 日，遇休市日順延；金管會公告延長的月份照公告（和財經日曆同一份）。"""
    from calendar_rules import REV_EXT
    y, m = int(period[:4]), int(period[5:7]) + 1
    if m > 12:
        y, m = y + 1, 1
    if f"{y}-{m:02d}" in REV_EXT:
        return REV_EXT[f"{y}-{m:02d}"][0]
    return _next_open(f"{y}-{m:02d}-10")


def next_revenue_deadline(today: Optional[str] = None) -> Dict:
    """今天起下一次月營收法定期限：{period, date}。"""
    today = today or _now().strftime("%Y-%m-%d")
    p = _months_ago(today[:7] + "-01", 1)[:7]              # 這個月要公布的是上個月
    d = revenue_deadline(p)
    if today > d:
        p = today[:7]
        d = revenue_deadline(p)
    return {"period": p, "date": d}


def quarter_deadline(period: str, sector: Optional[str]) -> Optional[str]:
    """季報、年報法定公布期限（一般業）；金融保險業期限不同，不猜，回 None。"""
    if _norm(sector) == "金融保險":
        return None
    y, q = int(period[:4]), int(period[-1])
    return _next_open({1: f"{y}-05-15", 2: f"{y}-08-14", 3: f"{y}-11-14", 4: f"{y + 1}-03-31"}[q])


def due_month(today: Optional[str] = None) -> str:
    """法定期限已過、應該看得到的最新一個月營收（YYYY-MM）。比這更早的不能當成最新一期。"""
    today = today or _now().strftime("%Y-%m-%d")
    p = _months_ago(today[:7] + "-01", 1)[:7]
    return p if today > revenue_deadline(p) else _months_ago(today[:7] + "-01", 2)[:7]


def due_quarter(today: Optional[str] = None, grace: int = 20) -> str:
    """應該看得到的最新一季（YYYYQn）：一般業法定期限再加 grace 天（金融保險業較晚，站內存檔也要時間）。"""
    from datetime import date, timedelta
    day = (date.fromisoformat(today) if today else _now().date()) - timedelta(days=grace)
    y, q = day.year, 4
    while quarter_deadline(f"{y}Q{q}", None) >= day.isoformat():
        y, q = (y, q - 1) if q > 1 else (y - 1, 4)
    return f"{y}Q{q}"


def _q_range(p: str) -> Tuple[str, str]:
    y, q = int(p[:4]), int(p[-1])
    return f"{y}-{q * 3 - 2:02d}-01", f"{y}-{q * 3:02d}-{(31, 30, 30, 31)[q - 1]}"


def _next_q(p: str) -> str:
    y, q = int(p[:4]), int(p[-1])
    return f"{y}Q{q + 1}" if q < 4 else f"{y + 1}Q1"


def _next_month(p: str) -> str:
    y, m = int(p[:4]), int(p[5:7])
    return f"{y}-{m + 1:02d}" if m < 12 else f"{y + 1}-01"


def _announcements(code: str) -> Tuple[Dict[str, str], List[Dict]]:
    """站內重大訊息存檔：({期別: 最早公布日}, 股利相關公告)。主旨沒寫明期別就不算，不猜。"""
    import material_news
    pub, div = {}, []
    for r in sorted(material_news.query([code], days=400, limit=300), key=lambda x: (x["date"], x.get("time") or "")):
        s, d = str(r.get("subject") or ""), str(r.get("date") or "")[:10]
        if _RX_DIV.search(s) and "子公司" not in s:
            div.append({"date": d, "kind": "announce", "text": s[:120], "cash": None, "stock": None, "status": "done"})
        if _RX_SKIP.search(s):
            continue
        if (m := _RX_M.search(s)) and 1 <= int(m.group(2)) <= 12:
            pub.setdefault(f"{int(m.group(1)) + 1911}-{int(m.group(2)):02d}", d)
        elif _RX_FIN.search(s):
            if m := _RX_Q.search(s):
                pub.setdefault(f"{int(m.group(1)) + 1911}Q{_CN[m.group(2)]}", d)
            elif m := _RX_YEAR.search(s):
                pub.setdefault(f"{int(m.group(1)) + 1911}Q4", d)
    # 公布日不可能早於期末：對不上的（例如主旨在講去年同期）不採用
    ends = {p: (_q_range(p)[1] if "Q" in p else f"{p}-28") for p in pub}
    return {p: d for p, d in pub.items() if d > ends[p]}, div[-20:]


def _published(p: str, ann: Dict[str, str], deadline: Optional[str]) -> Dict:
    if p in ann:
        return {"pub": ann[p], "pub_kind": "announced"}
    return {"pub": deadline, "pub_kind": "deadline" if deadline else None}


def _fm_has(dataset: str, code: str) -> bool:
    """這一檔的研究級資料在不在記憶體；不在就不去讀，由個股頁原本的請求載入。"""
    import finmind_data as fm
    return any(k[0] == dataset and k[1] == code for k in list(fm._cache))


def _fm(dataset: str, code: str, fn) -> Dict:
    """站主：只讀記憶體裡已經抓好的 FinMind 資料，不送新請求。"""
    import finmind_data as fm
    return fm.research_call(fn, code, cache_only=True) or {} if _fm_has(dataset, code) else {}


def _yi(k: Optional[float]) -> Optional[float]:
    """千元 → 億元；不到 1 億的小公司多留幾位，不會變成 0.0。"""
    return None if k is None else round(k / 1e5, 1 if abs(k) >= 1e5 else 5)


def _revenue(code: str, ann: Dict[str, str], own: bool) -> Tuple[List[Dict], bool]:
    """(月營收 舊到新, 官方最新一期這次有未取得)。金額只有官方最新一期與它附的去年同月；其餘月份站內只存年增、月增。"""
    from state_store import store
    import fundamentals as fu
    with store._conn() as conn:
        rows = conn.execute("SELECT period, yoy_pct, mom_pct FROM monthly_revenue_history WHERE ticker=? ORDER BY period DESC LIMIT 14",
                            (code,)).fetchall()
    by = {str(r["period"]): {"value": None, "yoy": _numv(r["yoy_pct"]), "mom": _numv(r["mom_pct"])}
          for r in rows if re.fullmatch(r"\d{4}-\d{2}", str(r["period"]))}
    ent = fu._cache.get("monthly_revenue") or {}
    cur = (ent.get("data") or {}).get(code) or {}
    p = str(cur.get("period") or "")
    if p.isdigit() and len(p) == 5:
        k = f"{int(p[:3]) + 1911}-{p[3:]}"
        rev, ly = _numv(cur.get("revenue")), _numv(cur.get("revenue_ly"))
        old = by.get(k) or {}
        by[k] = {"value": _yi(rev),
                 "yoy": _numv(cur.get("yoy_pct")) if _numv(cur.get("yoy_pct")) is not None else old.get("yoy"),
                 "mom": _numv(cur.get("mom_pct")) if _numv(cur.get("mom_pct")) is not None else old.get("mom")}
        import content_audit
        for f, n in (("yoy", "yoy"), ("mom", "mom")):
            if f in content_audit.held_fields(code):
                by[k][n] = None
        lk = f"{int(k[:4]) - 1}{k[4:]}"
        if ly is not None and lk in by:
            by[lk]["value"] = _yi(ly)
    import market_history                            # 12/28：站內逐月存的官方金額（含回補），補上只有百分比的月份
    try:
        for r in market_history.revenue_series(code, 15):
            x = by.get(r["period"])
            if x is not None and x["value"] is None:
                x["value"] = _yi(r.get("revenue"))
    except Exception as e:
        logger.warning(f"時間軸 {code} 月營收金額：{type(e).__name__}")
    if own:
        import finmind_data as fm
        for m in _fm("TaiwanStockMonthRevenue", code, fm.sec_revenue).get("months") or []:
            x = by.setdefault(m["ym"], {"value": None, "yoy": m.get("yoy"), "mom": m.get("mom")})
            if x["value"] is None and _numv(m.get("revenue")) is not None:
                x["value"] = _yi(m["revenue"] / 1e3)
    if not by:
        return [], bool(ent.get("data"))
    today, exp = _now().strftime("%Y-%m-%d"), fu.expected_revenue_period(_now())
    exp = f"{int(exp[:3]) + 1911}-{exp[3:]}"
    out = [{"period": k, **by[k], **_published(k, ann, revenue_deadline(k)), "status": "published"} for k in sorted(by)[-14:]]
    k = out[-1]["period"]
    while k < exp:                                     # 應該要有、但站內還沒有的月份：照實列出，不補值
        k = _next_month(k)
        pb = _published(k, ann, revenue_deadline(k))
        out.append({"period": k, "value": None, "yoy": None, "mom": None, **pb,
                    "status": "unpublished" if pb["pub_kind"] == "deadline" and today <= pb["pub"] else "unknown"})
    return out[-14:], bool(ent.get("data"))


def _eps(code: str, sector: Optional[str], ann: Dict[str, str], own: bool) -> Tuple[List[Dict], bool]:
    """(每股盈餘 舊到新, 官方累計表這次有未取得)。官方表是今年累計，只有第 1 季等於單季；不拿累計冒充單季。"""
    import official_pack as op
    ent = op._cache.get("income") or {}
    r = (ent.get("data") or {}).get(code) or {}
    by: Dict[str, Dict] = {}
    q = str(r.get("季別") or r.get("Season") or "").strip()
    end = op._qend(str(r.get("年度") or r.get("Year") or "").strip(), q) if q in ("1", "2", "3", "4") else None
    ytd = op._num(r.get("基本每股盈餘（元）"))
    if end and ytd is not None:
        by[f"{end[:4]}Q{q}"] = {"value": ytd if q == "1" else None, "ytd": ytd}
    if own:
        import finmind_data as fm
        for x in _fm("TaiwanStockFinancialStatements", code, fm.sec_income).get("quarters") or []:
            d = str(x.get("date"))
            if _numv(x.get("eps")) is not None and op._qend(int(d[:4]) - 1911, str((int(d[5:7]) + 2) // 3)) == d:
                by.setdefault(f"{d[:4]}Q{(int(d[5:7]) + 2) // 3}", {"value": None, "ytd": None})["value"] = x["eps"]
    if not by:
        return [], bool(ent.get("data"))
    row = lambda p, v, st: {"period": p, "start": _q_range(p)[0], "end": _q_range(p)[1], **v,
                            **_published(p, ann, quarter_deadline(p, sector)), "status": st}
    out = [row(p, by[p], "published") for p in sorted(by)]
    today, p = _now().strftime("%Y-%m-%d"), _next_q(out[-1]["period"])
    while len(out) < 12 and out[-1]["status"] != "unpublished":      # 列到下一個還沒公布的季為止；期限已過卻沒有數字＝不明
        x = row(p, {"value": None, "ytd": None}, "unpublished")
        if x["start"] > today:
            break
        if x["end"] < today and not (x["pub_kind"] == "deadline" and today <= x["pub"]):
            x["status"] = "unknown"
        out.append(x)
        p = _next_q(p)
    return out[-6:], bool(ent.get("data"))


def _events(code: str, market: Optional[str], div: List[Dict], own: bool) -> List[Dict]:
    """股利公告與除權息。官方預告表只有未來的除權息日；過去的除權息日站內沒有官方存檔（站主另有研究級資料）。"""
    import calendar_events as ce
    today, ev = _now().strftime("%Y-%m-%d"), list(div)
    items, _ = ce._load_last_good("上櫃" if market == "OTC" else "上市", ce._tw_taipei_today())
    seen = set()

    def ex(d, text, cash, stock):
        if d and (d, text) not in seen:
            seen.add((d, text))
            ev.append({"date": d, "kind": "ex", "text": text, "cash": cash, "stock": stock, "status": "done" if d <= today else "upcoming"})
    for i in items or []:
        if i.get("code") == code and _ymd(i.get("date")):
            t = str(i.get("type") or "")
            try:
                cash = float(str(i.get("cash")).replace(",", ""))
            except ValueError:
                cash = None                            # 待公告
            ex(_ymd(i["date"]), "除權息" if ("權" in t and "息" in t) else "除權" if "權" in t else "除息" if "息" in t else "除權息", cash if cash else None, None)   # 類別不明不猜
    if own:
        import finmind_data as fm
        for r in _fm("TaiwanStockDividend", code, fm.sec_dividend).get("records") or []:
            if r.get("ex_cash") and _ymd(r["ex_cash"]):
                ex(r["ex_cash"], "除息", r.get("cash"), None)
            if r.get("ex_stock") and _ymd(r["ex_stock"]) and r.get("stock"):
                ex(r["ex_stock"], "除權", None, r.get("stock"))
    return sorted(ev, key=lambda x: (x["date"], x["kind"]))


def _returns(axis: List[str], px: List[Optional[float]], tx: List[Optional[float]], q: Optional[Dict], own: bool,
             brk: Optional[Dict[str, Optional[bool]]] = None) -> Dict:
    """各期間漲跌幅與同期加權指數。基準日＝期初當天或之前最近的交易日；當日漲跌一律用官方漲跌幅（已照參考價算）。
    ex：未還原價的期間有沒有跨過除權息、減資（None＝無法判斷）；還原價與當日漲跌不受影響，恆為 False。"""
    end = axis[-1]

    def base(d):
        return next((i for i in range(len(axis) - 1, -1, -1) if axis[i] <= d), None)
    at = {"d1": len(axis) - 2, "d5": len(axis) - 6, "m1": base(_months_ago(end, 1)), "m3": base(_months_ago(end, 3)),
          "m6": base(_months_ago(end, 6)), "ytd": base(f"{int(end[:4]) - 1}-12-31"), "y1": base(_months_ago(end, 12))}
    out = {"taiex_date": end if tx[-1] is not None else None}
    for k, i in at.items():
        ok = i is not None and i >= 0
        p, ex = _pct(px[-1], px[i]) if ok else None, False
        if k == "d1":
            p = q["change_pct"] if q and q["date"] == end else None
        elif ok and not own:
            ex = _crosses(brk or {}, axis[i + 1:])
        out[k] = {"pct": p, "ex": ex if p is not None else None, "taiex": _pct(tx[-1], tx[i]) if ok else None, "from": axis[i] if ok else None}
    return out


def timeline(info: Dict) -> Tuple[Dict, bool]:
    """個股時間軸：同一組交易日對齊的價、量、法人、融資，加上月營收、每股盈餘、股利與各期間漲跌幅。
    info＝股票清單裡的那一列。回傳 (內容, 是否完整)；不完整的不放進共用快取。"""
    own, code, market = _owner(), str(info["code"]), info.get("market")
    pts, stale = _taiex()
    if not pts:
        raise RuntimeError("加權指數沒有資料")
    from stock_universe import quote_phase
    row = info if not (info.get("intraday_base") or info.get("phase_unknown") or info.get("live")) and quote_phase(info) == "close" else None
    q = _quote(row)
    axis_all = _axis(pts, [q["date"]] if q else [])
    lo = _months_ago(axis_all[-1], 12)
    k0 = next((i for i in range(len(axis_all) - 1, -1, -1) if axis_all[i] <= lo), 0)
    axis, cls = axis_all[k0:], dict(pts)
    fund = bool(info.get("is_etf"))
    out = {"ok": True, "code": code, "name": info.get("name"), "market": market, "sector": info.get("sector"),
           "sector_label": _norm(info.get("sector")), "date": pts[-1][0], "quote": q, "dates": axis,
           "taiex": [cls.get(d) for d in axis], "adjusted": own, "adj": "back" if own else "none", "partial": []}
    full = not stale

    def take(key, fn, empty):
        nonlocal full
        try:
            return fn()
        except Exception as e:
            logger.warning(f"ui_data 時間軸 {key}: {type(e).__name__}")
            out["partial"].append(key)
            full = False
            return empty
    tk = _ticker(code, market)
    stored: set = set()
    if own:
        bars = take("ohlc", lambda: _bars([tk], axis[0], "open, high, low, close, volume"), {}).get(tk) or {}
    else:
        got, days = take("ohlc", lambda: _official([tk], axis[0]), ({}, {}))
        stored = days.get(tk) or set()
        raw = got.get(tk) or {}
        bars = {d: {**b._asdict(), "volume": b.volume / 1000} for d, b in raw.items()}
    px = {f: {d: _numv(r[f]) for d, r in bars.items()} for f in ("open", "high", "low", "close")}
    if q and (not own or q["date"] not in px["close"]):
        for f in px:
            v = _numv(row.get(f))
            px[f][q["date"]] = v if v else None
    for f in px:
        out[f] = [px[f].get(d) for d in axis]
    vol = {d: r["volume"] for d, r in bars.items() if _numv(r["volume"]) or (not own and r["volume"] == 0)}
    vol.update(take("volume", lambda: _volumes([code], axis[0]), {}).get(code) or {})
    if q and _numv(row.get("volume_lots")) is not None:
        vol[q["date"]] = row["volume_lots"]
    # 每天的官方漲跌幅（照當天參考價算，除權息日也對）；官方沒給參考價的日子是 null，前端才用前一天收盤算。站主是還原價，不用這一欄
    chg = {} if own else {d: round((b.close / b.ref - 1) * 100, 2) for d, b in raw.items() if b.close and isinstance(b.ref, (int, float)) and b.ref > 0}
    if q and _numv(q.get("change_pct")) is not None:
        chg[q["date"]] = q["change_pct"]
    out["change_pct"] = [chg.get(d) for d in axis]
    out["volume"] = [int(vol[d]) if d in vol else None for d in axis]
    out.update(_coverage(axis, out["close"]))
    ins = dict(take("inst", lambda: _inst_codes([code], axis[0]), {}).get(code) or {})
    if own:
        import finmind_data as fm
        for r in take("inst", lambda: _fm("TaiwanStockInstitutionalInvestorsBuySell", code, fm.sec_chips), {}).get("days") or []:
            ins.setdefault(r["date"], r)
    for k in ("foreign", "trust", "dealer"):
        out[k] = [(ins.get(d) or {}).get(k) for d in axis]
    out["margin"], out["margin_last"] = take("margin", lambda: _margin(code, market, axis, own), ([None] * len(axis), None))
    ann, div = take("events", lambda: _announcements(code), ({}, []))
    out["revenue"], out["eps"] = [], []
    if not fund:
        out["revenue"], r_ok = take("revenue", lambda: _revenue(code, ann, own), ([], True))
        out["eps"], e_ok = take("eps", lambda: _eps(code, info.get("sector"), ann, own), ([], True))
        for k, got in (("revenue", r_ok), ("eps", e_ok)):
            if not got:                                # 官方最新一期還沒載入（剛重啟）：這次先回有的，不進快取
                out["partial"].append(k)
                full = False
    out["events"] = take("events", lambda: _events(code, market, div, own), div)
    out["partial"] = list(dict.fromkeys(out["partial"]))
    brk: Dict[str, Optional[bool]] = {}
    if not own:
        import official_bars
        brk = official_bars.breaks(axis, raw, stored)
        for e in out["events"]:                          # 官方參考價看不出來、但有公告的除權息日也算
            if e["kind"] == "ex" and e["date"] in brk:
                brk[e["date"]] = True
    out["breaks"] = [d for d in axis if brk.get(d)]
    out["returns"] = _returns(axis, out["close"], out["taiex"], q, own, brk)
    out["owner_pending"] = own and not all(_fm_has(s, code) for s in (
        "TaiwanStockMarginPurchaseShortSale", *(() if fund else ("TaiwanStockMonthRevenue", "TaiwanStockFinancialStatements"))))
    out.update(_limits(own, ([] if bars else ["ohlc"]) + (["margin", "events"] if fund else ["margin", "revenue_value", "eps", "events"])))
    if stale:
        out["stale"] = True
    return out, full and not out["owner_pending"]


def _margin(code: str, market: Optional[str], axis: List[str], own: bool) -> Tuple[List, Optional[Dict]]:
    """融資餘額（張）。官方只有最新一期；上市那份沒有附資料日期，放不進日期軸，只能放 margin_last。只讀記憶體，不觸發抓取。"""
    import official_pack as op
    by, last = {}, None
    x = ((op._MARGIN_CACHE.get("OTC" if market == "OTC" else "TSE") or {}).get("data") or {}).get(code)
    if x and _numv(x.get("mb")) is not None:
        last = {"value": int(x["mb"]), "date": x.get("date"), "source": x.get("source")}
        if x.get("date"):
            by[x["date"]] = int(x["mb"])
    if own and _fm_has("TaiwanStockMarginPurchaseShortSale", code):
        import finmind_data as fm
        for r in fm.research_call(fm.fm_get, "TaiwanStockMarginPurchaseShortSale", code, fm._day(-30), cache_only=True).get("rows") or []:
            v = _numv(fm._f(r.get("MarginPurchaseTodayBalance")))
            if v is not None:
                by.setdefault(str(r.get("date"))[:10], int(v))
    return [by.get(d) for d in axis], last
