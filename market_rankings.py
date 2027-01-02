"""市場排行計算（2027-01-02 從 app.py 拆出，計算內容不變）：漲跌與成交排行的列格式、爆量榜、產業熱度與成交比重、
三大法人買賣超排行（單日、多日累計、上櫃）、連買連賣清單。

app.py 以同名重新匯出，路由照舊用 `_core.名稱`。這些函式互相呼叫時走本模組：測試要替換被呼叫的函式，monkeypatch 本模組。
不可 import app。
"""
import logging
import threading
import time as _time

import req_budget
import research_access

_th = threading
logger = logging.getLogger("app")       # 沿用原本的日誌名稱

_BK_SRC = {"cnyes": "鉅亨網", "yahoo": "Yahoo", "fugle": "富果"}     # 盤中備援來源的畫面名稱（2026-12-08）


def _rk_value(s):
    """成交值（元）：有證交所／櫃買官方成交金額就用官方；盤中即時快照沒有成交金額，才用 收盤價 × 成交股數 估算。
    ★ 2026-12-04 財經觀察員 A2：原本一律估算，與官方差到 4～7%（例：致茂 12/02 官方 96.5 億、估算 89.6 億）。"""
    tv = s.get("trade_value")
    if tv:
        return float(tv), False
    c, v = s.get("close") or 0, s.get("volume_lots") or 0
    return c * v * 1000, True


def _rk_row(s):
    c, v = s.get("close") or 0, s.get("volume_lots") or 0
    val, est = _rk_value(s)
    na = bool(s.get("volume_unknown"))     # 12/27：備援列沒有成交量時留空，不顯示成 0 張、0 億
    return {"code": s.get("code"), "name": s.get("name"), "sector": s.get("sector") or "", "market": s.get("market"),
            "close": c, "change_pct": s.get("change_pct"), "volume_lots": None if na else int(v),
            "value_yi": None if na and not s.get("trade_value") else round(val / 1e8, 2), "value_est": est, "is_etf": bool(s.get("is_etf")),
            "backup": bool(s.get("live_source")), "backup_src": _BK_SRC.get(s.get("live_source"))}   # 價量來自備援（MIS 報價不足時），畫面標示來源


def _turnover_cmp(st):
    """上市成交統計最新一日，和前一交易日、前 20 個交易日平均比較要用的數字（元／股／筆）。缺任何一天就回 None，不推估。"""
    if not st:
        return None
    import market_history
    d = max(st)
    return {"date": d, **market_history.compare(d, st, ("value", "shares", "trades"))}


def _breadth_cmp(b):
    """漲跌家數和前一交易日、前 20 個交易日平均比較要用的數字：{tse, otc, all}。
    歷史取自每天收盤存的 breadth_daily；最新一筆不是收盤（盤中）、歷史不足或讀不到 → 對應欄位為 None。
    all 只在上市、上櫃同一天同一階段時才有，歷史也只用兩邊都有的日子。"""
    import market_history as mh
    from datetime import datetime as _dt, timedelta as _td
    F = mh.BREADTH_FIELDS
    out = {"tse": None, "otc": None, "all": None}
    try:
        H = {}
        for k, mk in (("tse", "TSE"), ("otc", "OTC")):
            x = b.get(k) or {}
            if x.get("phase") != "close" or not x.get("quote_date"):
                continue
            since = (_dt.strptime(x["quote_date"], "%Y-%m-%d") - _td(days=60)).strftime("%Y-%m-%d")
            H[k] = mh.breadth_history(mk, since)
            out[k] = {"date": x["quote_date"], **mh.compare(x["quote_date"], H[k], F)}
        if len(H) == 2 and not b.get("dates_mismatch") and out["tse"]["date"] == out["otc"]["date"]:
            both = {d: {f: H["tse"][d][f] + H["otc"][d][f] for f in F} for d in set(H["tse"]) & set(H["otc"])}
            out["all"] = {"date": out["tse"]["date"], **mh.compare(out["tse"]["date"], both, F)}
    except Exception as e:
        logger.warning(f"_breadth_cmp: {type(e).__name__}")
        return {"tse": None, "otc": None, "all": None}
    return out


# ───────── 排行榜第三欄與爆量榜（2026-12-27）─────────
def _rank_extra():
    """排行榜每列可選的第三欄：外資、投信、三大法人（張）與本益比。只讀資料庫與已在記憶體的快取，不連外。
    上市法人＝inst_daily（證交所 T86）；上櫃法人＝櫃買中心最新一日的存檔。轉載來源（FinMind）寫入的那一天只給站主。
    查不到的股票留 None：官方日報只列當天有法人進出的股票，沒列到不等於買賣超 0。各市場的資料日期另外回傳。"""
    inst, d_inst = {"TSE": {}, "OTC": {}}, {"TSE": None, "OTC": None}
    try:
        from state_store import store
        ds = store.get_inst_dates(limit=3)
        st_, meta = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in ds])
        for d in ds if st_ == "ok" else []:        # 只抓到一部分的日子不用；往前找最近一個可用的日子，日期照實回傳
            src = (meta.get(f"inst_source:{d}") or {}).get("source")
            if d in (meta.get("inst_partial") or {}) or (src == "finmind" and not research_access.allowed()):
                continue
            inst["TSE"] = {c: (v["foreign_net"], v["trust_net"], v["total_net"])
                           for c, v in (store.get_inst_day(d) or {}).items()}
            d_inst["TSE"] = d if inst["TSE"] else None
            break
    except Exception as e:
        logger.warning(f"_rank_extra 上市法人: {type(e).__name__}")
    try:
        import market_history
        d, m = market_history.otc_inst_latest()
        inst["OTC"], d_inst["OTC"] = {c: (v["foreign"], v["trust"], v["total"]) for c, v in m.items()}, d
    except Exception as e:
        logger.warning(f"_rank_extra 上櫃法人: {type(e).__name__}")
    pe, d_pe = _pe_cached()
    return {"inst": inst, "pe": pe, "dates": {"inst": d_inst, "pe": d_pe}}


def _pe_cached():
    """記憶體裡的官方估值表（不觸發抓取）：({代號: 本益比}, {市場: 資料日})。沒有本益比（虧損等）不收。"""
    import fundamentals
    pe, dates = {}, {"TSE": None, "OTC": None}
    for c, v in ((fundamentals._cache.get("valuation_map") or {}).get("data") or {}).items():
        mk = "OTC" if str(v.get("source") or "").startswith("tpex") else "TSE"
        if fundamentals.valuation_value_ok("pe", v.get("pe")):
            pe[c] = v["pe"]
        dates[mk] = max(filter(None, (dates[mk], v.get("date"))), default=None)
    return pe, dates


def _rank_extra_of(extra, code, mk):
    f, t, a = extra["inst"][mk].get(code) or (None, None, None)
    return {"foreign": f, "trust": t, "inst_total": a, "pe": extra["pe"].get(code)}


SURGE_RULE = {"min_volume_lots": 1000, "base_days": 5, "min_ratio": 2.0, "top": 20,
              "scope": "上市、上櫃股票各自排名，不含 ETF",
              "formula": "當日成交量 ÷ 前 5 個交易日平均成交量",
              "note": "只用官方收盤成交量；當日成交量要達 1,000 張、且為 5 日均量的 2 倍以上才列入"}
_SURGE_BASE = {}              # 基期日期 → (寫入版本, 讀取時間, {代號: {日期: 張數}})
_SURGE_TTL = 600              # 同一組基期最久沿用幾秒
_SURGE_LOCK = threading.Lock()


def _surge_base(days):
    """前幾個交易日的官方成交量。那幾天的成交量有補檔或更正（store.ov_rev 變了）就重讀，不沿用舊值。"""
    from state_store import store
    k = tuple(days)
    with _SURGE_LOCK:
        rev = tuple(store.ov_rev.get(d, 0) for d in k)      # 先記版本再讀：讀的同時有人寫入，下次會重讀
        hit = _SURGE_BASE.get(k)
        if hit and hit[0] == rev and _time.time() - hit[1] < _SURGE_TTL:
            return hit[2]
        by = {}
        with store._conn() as conn:
            for r in conn.execute(f"SELECT code,bar_date,lots FROM official_volume WHERE bar_date IN ({','.join('?' * len(k))})",
                                  k).fetchall():
                by.setdefault(r["code"], {})[r["bar_date"]] = int(r["lots"])
        _SURGE_BASE.pop(k, None)
        while len(_SURGE_BASE) > 2:
            _SURGE_BASE.pop(next(iter(_SURGE_BASE)))
        _SURGE_BASE[k] = (rev, _time.time(), by)
        return by


def _rank_surge(L, date, phase):
    """爆量榜：(列, 說明)。基期五天缺任何一天的全市場成交量、或今天還沒收盤 → 列為 None 並說明原因，不拿較少天數湊。
    個別股票五天裡有一天沒有成交量紀錄（新上市、停牌）就不列入。"""
    if not date or phase != "close":
        return None, {"date": date, "base": None, "reason": "收盤資料出來後才計算"}
    try:
        import market_history
        n = SURGE_RULE["base_days"]
        days = market_history.prev_days(date, n)
        if len(days) < n:
            return None, {"date": date, "base": None, "reason": "查不到前 5 個交易日"}
        info = {"date": date, "base": [days[-1], days[0]], "reason": None}
        base = _surge_base(days)
        stocks = [s for s in L if not s.get("is_etf")]
        miss = [d for d in days if sum(1 for s in stocks if d in base.get(s.get("code"), {})) < 300]
        if miss:
            return None, {**info, "reason": f"缺 {miss[-1]} 的全市場成交量"}
        rows = []
        for s in stocks:
            v, b = s.get("volume_lots"), base.get(s.get("code"), {})
            if s.get("volume_unknown") or (v or 0) < SURGE_RULE["min_volume_lots"] or len(b) < n:
                continue
            avg = sum(b.values()) / n
            if avg > 0 and v / avg >= SURGE_RULE["min_ratio"]:
                rows.append({**_rk_row(s), "vol_ratio": round(v / avg, 2), "avg_vol_5d": round(avg)})
        rows.sort(key=lambda r: -r["vol_ratio"])
        return rows[:SURGE_RULE["top"]], info
    except Exception as e:
        logger.warning(f"_rank_surge: {type(e).__name__}")
        return None, {"date": date, "base": None, "reason": "成交量歷史暫時無法讀取"}


def _rank_val_yi(u):
    """法人排行用的成交值（億）：成交量未知或沒有成交就留空，不寫成 0。"""
    if u.get("volume_unknown") or (u.get("volume_lots") is None and not u.get("trade_value")) or not u.get("close"):
        return None
    return round(_rk_value(u)[0] / 1e8, 2)


def _rank_vol(u):
    """法人排行用的成交量（張）：未知就留空，不寫成 0。"""
    return None if u.get("volume_unknown") else u.get("volume_lots")


def _rk_sector_tables(uni):
    """產業熱度＋類股表現（同一份對齊資料；平均漲跌與成交比重同源）。回傳 (heat, sectors, vol_unknown)。"""
    by, by_all = {}, {}
    for s in uni:
        if s.get("is_etf"):
            continue
        by_all.setdefault(s.get("sector") or "其他", []).append(s)       # 成交比重：同一份對齊資料的全部列
        if s.get("change_pct") is not None:
            by.setdefault(s.get("sector") or "其他", []).append(s)       # 平均漲跌：只用有漲跌幅的列
    # 成交比重：只用成交量已知的列；分母為 0 或未知時比重留空，不寫成 0%（Codex 排行榜審查）
    _vk = lambda s: s.get("volume_lots") is not None and not s.get("volume_unknown") and s.get("close")
    vals = {sec: [_rk_value(s)[0] for s in LA if _vk(s)] for sec, LA in by_all.items()}      # 各產業有效成交額，兩張表共用
    tot = sum(v for a in vals.values() for v in a)
    vol_unknown = sum(len(LA) - len(vals[sec]) for sec, LA in by_all.items())
    share = {sec: round(sum(a) / tot * 100, 1) if tot > 0 and a else None for sec, a in vals.items()}
    # 各產業的平均漲跌與漲跌家數：兩張表共用
    chg = {sec: (round(sum(s["change_pct"] for s in L) / len(L), 2), sum(1 for s in L if s["change_pct"] > 0),
                 sum(1 for s in L if s["change_pct"] < 0)) for sec, L in by.items()}
    heat = []
    for sec, L in by.items():
        if len(L) < 5 or sec == "其他":
            continue
        liq = [s for s in L if (s.get("volume_lots") or 0) >= 500] or L
        lead = max(liq, key=lambda s: s["change_pct"])
        lag = min(liq, key=lambda s: s["change_pct"])     # 領跌（弱勢排行用；不能拿最大漲幅那檔當領跌）
        avg, up, down = chg[sec]
        heat.append({"sector": sec, "n": len(L), "avg": avg, "up": up, "down": down, "share": share[sec],
                     # 價格來自盤中備援時帶來源名稱，畫面標示（Claude 審查 12/08）
                     "leader": {"code": lead["code"], "name": lead["name"], "chg": lead["change_pct"],
                                "src": _BK_SRC.get(lead.get("live_source"))},
                     "laggard": {"code": lag["code"], "name": lag["name"], "chg": lag["change_pct"],
                                 "src": _BK_SRC.get(lag.get("live_source"))}})
    heat.sort(key=lambda x: -x["avg"])
    # 類股表現（全部類股；與熱度同一份對齊資料，漲跌與成交比重同源）
    # 以全部列分組：整個類股都缺漲跌幅時仍保留成交比重，平均漲跌留空（Codex 排行榜審查第 4 輪）
    sectors = []
    for sec, LA in by_all.items():
        avg, up, down = chg.get(sec, (None, 0, 0))
        sectors.append({"sector": sec, "n": len(LA), "n_change": len(by.get(sec, [])),
                        "avg_change_pct": avg, "up": up, "down": down, "share": share[sec]})
    sectors.sort(key=lambda x: -(x["share"] if x["share"] is not None else -1))
    return heat, sectors, vol_unknown


_INST_RANK_CACHE = {"t": 0.0, "v": None, "k": None}
_INST_RANK_LOCK = threading.Lock()


def _inst_rank_compute(flow, info=None):
    from stock_universe import build_live_universe
    info = info or {}
    f_date, f_src = info.get("date") or None, info.get("source") or None
    if f_src not in ("finmind", "twse_t86", "db"):
        f_src = None
    if f_date is None:
        f_src = None             # 日期無法確認時來源也標「—」（UI5 合併審查 12/06）
    meta_ok = f_date is not None and f_src is not None
    # 缺日期時日期與來源都標「—」、結果不快取。不用 inst_status()：那是最近一次抓取的狀態，可能是另一份資料
    # （UI5 合併審查第 2 輪 12/06）。
    px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
    pe, pe_dates = _pe_cached()
    rows = []
    for code, v in flow.items():
        u = px.get(code) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        fo, tr, to = v.get("foreign_net", 0), v.get("trust_net", 0), v.get("total_net", 0)
        de = v.get("dealer_net")    # 股數相減後換算（inst_dealer）。沒有這個值（12/27 加欄位以前存的日子只有各自進位的張數）：
        # 不用相減推算（可能差 1 張，淨額 0 會被排進買超或賣超），顯示「—」、不列入自營商排行（UI5 合併審查 12/06）
        rows.append({"code": code, "name": v.get("name") or u.get("name"), "sector": u.get("sector") or "",
                     "close": u.get("close"), "change_pct": u.get("change_pct"),
                     "backup": bool(u.get("live_source")), "backup_src": _BK_SRC.get(u.get("live_source")),
                     "foreign": fo, "trust": tr, "dealer": de, "total": to,
                     "value_yi": _rank_val_yi(u), "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(code)})

    def top(k, buy):
        L = [r for r in rows if r.get(k) is not None and (r[k] > 0 if buy else r[k] < 0)]
        return sorted(L, key=lambda r: r[k], reverse=buy)[:20]
    # 2026-12-04 財經觀察員 #13：收盤價／漲跌取自即時母體，日期可能晚於 T86（13:30～約 16:00 之間是不同天），
    # 另外回傳股價日期，前端與法人日期不同時分開標示。
    from collections import Counter
    _pd = Counter((px.get(r["code"]) or {}).get("quote_date") for r in rows if (px.get(r["code"]) or {}).get("quote_date"))
    px_date = _pd.most_common(1)[0][0] if _pd else None
    src = ("FinMind 轉載（證交所 T86 暫時取不到時的備援）" if f_src == "finmind"
           else "證交所 T86 三大法人買賣超日報" if f_src == "twse_t86"
           else "資料庫已存的三大法人日報（證交所與 FinMind 暫時都取不到時沿用）" if f_src == "db"
           else "—")   # 來源不明時寫「—」，不預設成 T86（UI5 審查 12/06）
    return {"date": f_date, "px_date": px_date, "pe_date": pe_dates["TSE"], "n": len(rows),
            "foreign_buy": top("foreign", True), "foreign_sell": top("foreign", False),
            "trust_buy": top("trust", True), "trust_sell": top("trust", False),
            "dealer_buy": top("dealer", True), "dealer_sell": top("dealer", False),
            "total_buy": top("total", True), "total_sell": top("total", False),
            "source": src + "（僅上市，單位：張）", "source_kind": f_src,
            "stale": bool(info.get("stale")),
            # 這份資料有任何一檔沒有自營商明細（全部或部分缺），自營商空榜改說明缺漏（UI5 第 2 輪審查 12/06）；
            # 缺的是哪幾檔（代號→產業），前端套用產業／自選股篩選後據此判斷缺的股票在不在範圍內（第 3 輪）
            "dealer_missing": any(r["dealer"] is None for r in rows),
            "dealer_missing_codes": {r["code"]: r["sector"] for r in rows if r["dealer"] is None},
            "_meta_ok": meta_ok}


INST_CUM_DAYS = (3, 5, 10, 20)
_INST_CUM_CACHE = {}          # 天數 → (到期時間, 結果)；只存成功結果，每種身分 4 筆


def _inst_cum_compute(n: int):
    """最近 n 個連續交易日的法人買賣超累計（張，僅上市、不含 ETF）。中間缺任何一天就不湊合計，回報實際連續幾天。
    資料庫只存有法人進出的股票；某檔在區間內少幾天，照實標出有資料的天數，不補 0。"""
    from state_store import store
    from stock_universe import build_live_universe
    raw = store.get_inst_dates(limit=n + 1)
    st_, meta = store.read_metas(["inst_partial"] + [f"inst_source:{d}" for d in raw])
    if not raw or st_ != "ok":
        return {"error": "法人資料暫時無法讀取", "load_failed": True}
    # 只抓到一部分的日子不算完整；轉載來源（FinMind）寫進來的日子只有站主可以用——兩種都當成缺那一天，不湊合計
    bad = set(meta.get("inst_partial") or {})
    if not research_access.allowed():
        bad |= {d for d in raw if (meta.get(f"inst_source:{d}") or {}).get("source") == "finmind"}
    dates = [d for d in raw if d not in bad]
    if not dates:
        return {"days": n, "date": None, "have": 0, "insufficient": True, "missing_day": raw[0]}
    chain, gap = _inst_trading_chain(dates)
    if len(chain) < n:
        return {"days": n, "date": chain[0], "have": len(chain), "insufficient": True, "missing_day": gap}
    chain = chain[:n]
    tot = store.get_inst_sums(chain)
    if not tot:
        return {"error": "法人資料暫時無法讀取", "load_failed": True}
    px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
    pe, pe_dates = _pe_cached()
    rows = []
    for r in tot:
        u = px.get(r["code"]) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        f, t, a = int(r["f"] or 0), int(r["t"] or 0), int(r["a"] or 0)
        rows.append({"code": r["code"], "name": u.get("name"), "sector": u.get("sector") or "", "close": u.get("close"),
                     "change_pct": u.get("change_pct"), "backup": bool(u.get("live_source")),
                     "backup_src": _BK_SRC.get(u.get("live_source")),
                     "foreign": f, "trust": t, "dealer": int(r["d"] or 0), "total": a, "n_days": int(r["n"]),
                     "value_yi": _rank_val_yi(u), "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(r["code"])})
    from collections import Counter
    pd_ = Counter((px.get(r["code"]) or {}).get("quote_date") for r in rows if (px.get(r["code"]) or {}).get("quote_date"))
    out = {"days": n, "date": chain[0], "from": chain[-1], "px_date": pd_.most_common(1)[0][0] if pd_ else None, "pe_date": pe_dates["TSE"],
           "n": len(rows), "source": "證交所三大法人買賣超日報，逐日累加（僅上市，單位：張）"}
    for k in ("foreign", "trust", "dealer", "total"):
        out[k + "_buy"] = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:20]
        out[k + "_sell"] = sorted((r for r in rows if r[k] < 0), key=lambda r: r[k])[:20]
    return out


def _inst_otc_rank(n: int = 1) -> dict:
    """上櫃法人買賣超排行（12/29）：櫃買中心每天的存檔，最近 n 個連續交易日累計（1＝單日），股票不含 ETF。
    與上市同規則：中間缺一天就不湊合計。只讀資料庫，讀不到回 failed，不影響上市那一半。"""
    try:
        import market_history as mh
        from stock_universe import build_live_universe
        dates = mh.otc_inst_dates(n + 1)
        if not dates:
            return {"date": None, "have": 0, "insufficient": True}
        chain = [dates[0]] if n == 1 else _inst_trading_chain(dates)[0][:n]
        if len(chain) < n:
            return {"date": chain[0], "have": len(chain), "insufficient": True}
        px = {s.get("code"): s for s in build_live_universe(include_backup=True)}
        pe, _ = _pe_cached()
        rows = []
        for r in mh.otc_inst_sums(chain):
            u = px.get(r["code"]) or {}
            if u.get("is_etf") or not u.get("close") or None in (r["f"], r["t"], r["a"]):
                continue
            rows.append({"code": r["code"], "name": u.get("name"), "sector": u.get("sector") or "", "close": u.get("close"),
                         "change_pct": u.get("change_pct"), "backup": bool(u.get("live_source")),
                         "backup_src": _BK_SRC.get(u.get("live_source")), "foreign": int(r["f"]), "trust": int(r["t"]),
                         "dealer": int(r["d"]), "total": int(r["a"]), "n_days": int(r["n"]), "value_yi": _rank_val_yi(u),
                         "value_est": _rk_value(u)[1], "volume_lots": _rank_vol(u), "pe": pe.get(r["code"])})
        out = {"date": chain[0], "from": chain[-1], "n": len(rows), "source": "櫃買中心三大法人買賣超日報（單位：張）"}
        for k in ("foreign", "trust", "dealer", "total"):
            out[k + "_buy"] = sorted((r for r in rows if r[k] > 0), key=lambda r: -r[k])[:20]
            out[k + "_sell"] = sorted((r for r in rows if r[k] < 0), key=lambda r: r[k])[:20]
        return out
    except Exception as e:
        logger.warning(f"_inst_otc_rank: {type(e).__name__}")
        return {"failed": True}


_INST_FLOW_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


_INST_SECTOR_CACHE = {"m": {}, "lock": _th.Lock()}      # m：{(市場, 天數): (時間, 回應)}，最多 6 份


_INST_STREAK_CACHE = {"t": 0, "v": None, "lock": _th.Lock()}


def _inst_streak_lists(rows, chain, gap, px):
    """連買／連賣名單：上市（inst_daily）與上櫃（inst_daily_otc）共用同一套規則。rows 為 chain 期間的逐日逐檔列。"""
    by = {}
    for r in rows:
        by.setdefault(r["code"], {})[r["trade_date"]] = r
    out = []
    for code, dd in by.items():
        u = px.get(code) or {}
        if u.get("is_etf") or not u.get("close"):
            continue
        rec = {"code": code, "name": u.get("name") or next(iter(dd.values())).get("name"),
               "sector": u.get("sector") or "", "close": u.get("close"), "change_pct": u.get("change_pct")}
        for key, tag in (("foreign_net", "f"), ("trust_net", "t")):
            # 新到舊。該檔當天沒有列（或欄位缺值）＝不知道，不當 0：連買遇到就停，標未確認（12/06 Codex 審查）
            seq = [(dd.get(d) or {}).get(key) for d in chain]
            v0 = seq[0]
            sign = 1 if (v0 or 0) > 0 else -1 if (v0 or 0) < 0 else 0
            n = 0; cum = 0; hit_unknown = False
            if sign:
                for v in seq:
                    if v is None:
                        hit_unknown = True
                        break
                    if (v > 0) == (sign > 0) and v != 0:
                        n += 1; cum += v
                    else:
                        break
            rec[tag + "_streak"] = n * sign
            rec[tag + "_cum"] = cum
            # 連買一路延續到缺口（資料庫缺的交易日、該檔缺列的那天，或可用資料的最舊一天）：實際天數可能更長，標未確認
            rec[tag + "_unconfirmed"] = bool(sign and (hit_unknown or n == len(chain)))
            _f5 = seq[:5]                                                   # 不足 5 個連續交易日或有缺值時不湊合計
            rec[tag + "_5d"] = sum(_f5) if len(chain) >= 5 and all(v is not None for v in _f5) else None
            rec[tag + "_today"] = v0
        out.append(rec)
    def top(tag, sign):
        c = [r for r in out if r[tag + "_streak"] * sign >= 2]
        c.sort(key=lambda r: (abs(r[tag + "_streak"]), abs(r[tag + "_cum"])), reverse=True)
        return c[:30]
    return {"days": len(chain), "dates": chain[:5], "latest": chain[0], "missing_day": gap,
            "foreign_buy": top("f", 1), "foreign_sell": top("f", -1),
            "trust_buy": top("t", 1), "trust_sell": top("t", -1)}


def _inst_streak_compute():
    try:
        from state_store import store
        from stock_universe import build_full_universe
        dates = store.get_inst_dates(limit=30)            # 新到舊
        px = {s.get("code"): s for s in build_full_universe()}
        otc = _inst_streak_otc(px)
        if dates:                                         # 1/2：轉載來源補上的日子不給會員；那一天當缺日，連買天數到缺口為止並標未確認
            import ui_data
            ok = ui_data._allowed_days(dates)
            dates = [d for d in dates if d in ok]
        if not dates:
            return {"days": 0, "dates": [], "msg": "尚未累積資料", "otc": otc}
        # 12/06（NEW-13）：依交易日曆逐日判定。資料庫缺某個交易日時，原本直接跳過那天、把前後兩天當成連續，
        # 連買天數會跨過不知道買賣的那一天。改成只用「從最新一天往前、逐日都有資料」的那一段；
        # 連買一路延續到缺口前就停，標「未確認」（缺的那天可能中斷，也可能延續）。只影響排行榜顯示，不影響選股。
        chain, gap = _inst_trading_chain(dates)
        return {**_inst_streak_lists(store.get_inst_since(chain[-1]), chain, gap, px), "otc": otc}
    except req_budget.Pending:                            # 股票名單還在讀：由端點回「讀取中」，不是程式錯誤
        raise
    except Exception as e:
        return {"error": str(e)}


def _inst_streak_otc(px):
    """上櫃法人連買（12/29）：櫃買中心每天的存檔。讀不到回 failed，不影響上市那一半。"""
    try:
        import market_history as mh
        dates = mh.otc_inst_dates(30)
        if not dates:
            return {"days": 0, "latest": None}
        chain, gap = _inst_trading_chain(dates)
        return _inst_streak_lists(mh.otc_inst_rows(chain[-1]), chain, gap, px)
    except Exception as e:
        logger.warning(f"_inst_streak_otc: {type(e).__name__}")
        return {"failed": True}


def _inst_trading_chain(dates):
    """dates：資料庫已有的法人資料日（新到舊，YYYY-MM-DD）。從最新一天往前逐個交易日比對，
    回傳 (連續都有資料的日期清單（新到舊）, 第一個缺資料的交易日或 None)。查不到交易日曆時保守只用最新一天。"""
    from datetime import datetime as _dt, timedelta as _td
    chain = [dates[0]]
    try:
        from finmind_data import _tday
        for d in dates[1:]:
            want = _dt.strptime(chain[-1], "%Y-%m-%d") - _td(days=1)
            for _ in range(15):                                   # 往前找上一個交易日（跳過週末、休市日）
                if _tday(want):
                    break
                want -= _td(days=1)
            w = want.strftime("%Y-%m-%d")
            if w != d:
                return chain, w
            chain.append(d)
        return chain, None
    except Exception as e:
        logger.warning(f"_inst_trading_chain: {type(e).__name__}")
        return chain, ("unknown" if len(dates) > 1 else None)   # 判斷不了是否連續：只用最新一天，其餘當缺口
