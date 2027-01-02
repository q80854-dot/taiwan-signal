"""「與我相關」的事件來源（2026-12-27）：給一組股票代號，整理出官方公開事件。這裡不認得帳號，也不讀會員資料。

- 網頁請求會走到這裡：只讀記憶體與資料庫，不對外連線。會連外的只有排程呼叫的 scan()。
- 只用官方公開資料（證交所、櫃買中心、公開資訊觀測站）；MIS 即時報價、FinMind、Yahoo 都不讀。
- 讀不到的種類列在 missing，不可當成「沒有事件」；沒有的值寫「—」或整句省略，不推估。

- 除權息、法說會、處置、股東會、減資換發、重要總經與財經日曆是同一份資料（calendar_store），不另外抓。

事件：{kind, code, name, title, detail, date, time, end, importance, source, as_of, stale, tab, url, dkey}
importance：3＝要留意、2＝一般、1＝其他。
dkey＝種類|代號|日期（同一天可能多件的再加識別碼），之後由 my_feed 加上帳號算出通知編號，避免重複發送。
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
KEEP_SEEN_DAYS = 420                    # 財報要留到隔年同期才能比較

# 種類 → (名稱, 預設開啟, 什麼時候會收到)。順序就是設定頁的順序。
KINDS: Dict[str, tuple] = {
    "price": ("到價提醒", True, "盤中觸及你設定的價位時立刻通知；同一個價位一天最多一次，價格要先回到另一側才會再通知"),
    "news": ("重大訊息", True, "重要的在公司公告後約 15 到 30 分鐘通知，其餘列入早上或收盤後的彙整"),
    "watch": ("處置股、注意股", True, "列為處置股時立刻通知；列為注意股、處置開始與最後一天列入彙整"),
    "halt": ("停止買賣、減資、下市", True, "公告後立刻通知；停止與恢復買賣當天再列入早上彙整"),
    "ex": ("除權息", True, "除權息前一個交易日、當天，以及現金股利發放日的早上"),
    "conf": ("法說會", True, "法說會前一個交易日與當天早上"),
    "agm": ("股東會", True, "股東會前一個交易日與當天早上"),
    "revenue": ("月營收", True, "本站取得新一期月營收後，列入最近一次彙整"),
    "quarter": ("季報", True, "本站取得新一季財報後，列入最近一次彙整"),
    "move": ("收盤漲跌幅", True, "收盤漲跌超過你選的幅度時，列入收盤後彙整"),
    "high52": ("創 52 週新高或新低", False, "收盤價是一年來最高或最低時，列入收盤後彙整"),
    "ma": ("站上或跌破均線", False, "收盤價當天站上或跌破 20 日、60 日均線時，列入收盤後彙整。用官方收盤價計算，期間內有除權息或減資的股票不判斷；上櫃的官方日線從 2026/12/28 起累積，天數不夠時不判斷"),
    "high60": ("創 60 日新高或新低", False, "收盤價高於或低於前 60 個交易日的每一個收盤價時，列入收盤後彙整。不判斷的情況和均線相同"),
    "inst": ("法人連續買賣超", False, "外資或投信連續 5 個交易日買超或賣超時，列入收盤後彙整"),
    "volume": ("成交量放大", False, "成交量超過前 20 個交易日平均的 3 倍時，列入收盤後彙整"),
    "macro": ("重要經濟數據", False, "公布當天早上，含央行利率會議"),
}
CLOSE_KINDS = ("move", "ma", "high60", "high52", "inst", "volume")      # 只在收盤整理時算，不在網頁請求裡算

DDL = """
    CREATE TABLE IF NOT EXISTS feed_seen (
        kind TEXT, code TEXT, period TEXT, seen_on TEXT, data TEXT, PRIMARY KEY (kind, code, period)
    );
"""
_ready = {"db": None}
_sig: Dict[str, object] = {}            # 上一輪看過的版本；官方彙總沒有變就不重讀整份


def _store():
    from state_store import store
    return store


def ensure_tables() -> None:
    from config import SYSTEM
    k = str(SYSTEM.get("db_path"))
    if _ready["db"] == k:
        return
    with _store()._conn() as conn:
        conn.executescript(DDL)
    _ready["db"] = k


def now() -> datetime:
    return datetime.now(_TPE)


def md(iso: str) -> str:
    return f"{int(iso[5:7])}/{int(iso[8:10])}"


def day(iso: str, n: int) -> str:
    return (datetime.strptime(iso, "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


def next_open(iso: str) -> str:
    """下一個交易日；連續 15 天都判斷不出來就回隔天（只影響提醒的早晚，不影響日期本身）。"""
    from freshness import is_trading_day
    for n in range(1, 16):
        d = day(iso, n)
        if is_trading_day(datetime.strptime(d, "%Y-%m-%d")):
            return d
    return day(iso, 1)


def num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").strip())
        return f if f == f and abs(f) != float("inf") else None
    except (TypeError, ValueError):
        return None


def money(v: float) -> str:
    """元 → 億或萬元。"""
    return f"{v / 1e8:,.2f} 億元" if abs(v) >= 1e8 else f"{v / 1e4:,.0f} 萬元" if abs(v) >= 1e4 else f"{v:,.0f} 元"


def pct(a: Optional[float], b: Optional[float]) -> str:
    """a 相對 b 的增減；基期沒有、是 0 或負數時寫「—」。"""
    if a is None or not b or b <= 0:
        return "—"
    x = round((a - b) / b * 100, 1)
    return f"{x:+.1f}%" if x else "0.0%"


def ev(kind, code, name, title, date, source, detail="", key="", **k) -> Dict:
    e = {"kind": kind, "code": code or "", "name": name or "", "title": title, "detail": detail, "date": date, "time": None, "end": None,
         "importance": 2, "source": source, "as_of": None, "tab": "ov", "url": None, "stale": False}
    e.update(k)
    e["dkey"] = f"{kind}|{code or ''}|{date}" + (f"|{key}" if key else "")
    return e


def _iso(ts) -> Optional[str]:
    return datetime.fromtimestamp(float(ts), _TPE).isoformat(timespec="minutes") if ts else None


def _miss(out: List[Dict], kind: str, note: str, state: str = "missing") -> None:
    """state：missing＝讀不到；stale＝這次沒有更新，列出的是上次取得的內容。"""
    out.append({"kind": kind, "name": KINDS[kind][0], "note": note, "state": state})


# ───────── 各來源 ─────────
_CATS = {"ex": ("ex",), "conf": ("conf",), "disp": ("watch",), "agm": ("agm",), "cap": ("halt",), "macro": ("macro",), "cb": ("macro",)}


def _calendar(codes, lo, hi, miss, want_macro=True):
    """除權息、發放日、法說會、處置、股東會、減資換發、重要總經：和財經日曆同一份資料（排程已存好），不另外抓。"""
    import calendar_store as cs
    d = cs.pick(codes, lo, hi, macro=want_macro)
    if d is None:
        for k in ("ex", "conf", "watch", "agm", "halt") + (("macro",) if want_macro else ()):
            _miss(miss, k, f"{KINDS[k][0]}暫時無法讀取")
        return
    for s in d["sources"]:
        if s["status"] not in ("missing", "stale"):
            continue
        for k in sorted({k for c in s["cats"] for k in _CATS.get(c, ())}):
            if s["key"] == "news" and k == "ex":
                _miss(miss, k, "現金股利發放日" + ("還沒有取得" if s["status"] == "missing" else s["note"]), s["status"])
            elif k != "macro" or want_macro:
                _miss(miss, k, f"{s['name']}{s['note']}", s["status"])
    for x in d["events"]:
        e = _cal_event(x)
        if e:
            yield e


def _cal_event(x: Dict) -> Optional[Dict]:
    c, dt, note, k = x["cat"], x.get("detail") or {}, [], {"importance": 2, "tab": "co"}
    if c == "ex" and dt.get("kind") == "pay":
        kind, t = "ex", "現金股利發放"
        note = [f"每股 {dt['cash']:g} 元" if dt.get("cash") else "", f"除息日 {md(dt['ex_date'])}" if dt.get("ex_date") else ""]
        k["pay"] = True
    elif c == "ex":
        kind, t = "ex", "除" + (dt.get("type") or "權息")
        note = [f"每股現金股利 {dt['cash']:g} 元" if dt.get("cash") else "", f"每股股票股利 {dt['stock']:g} 元" if dt.get("stock") else "",
                f"殖利率 {dt['yield_pct']:.2f}%（以 {md(dt['prev_close_date'])} 收盤價 {dt['prev_close']:,.2f} 元計算）"
                if dt.get("yield_pct") and dt.get("prev_close_date") else "", f"現金股利 {md(dt['pay_date'])} 發放" if dt.get("pay_date") else ""]
    elif c == "conf":
        kind, t, end = "conf", "法說會", dt.get("end")
        note = [f"到 {md(end)} 為止" if end and end != x["date"] else "", ("線上，" if dt.get("online") else "") + (dt.get("place") or "") if dt.get("place") else "",
                "公司之後另有更正或取消的公告，以最新公告為準" if dt.get("changed") else ""]
        k.update(end=end, url=dt.get("url"))
    elif c == "disp":
        if dt.get("kind") != "start":                        # 開始與最後一天是同一件事，合成一筆
            return None
        kind, t = "watch", "處置股"
        note = [f"處置期間 {md(dt['from'])} 到 {md(dt['to'])}", str(dt.get("reason") or "")[:60]]
        k.update(end=dt["to"], importance=3, disp=True)
    elif c == "agm":
        kind, t = "agm", "股東臨時會" if "臨時" in str(dt.get("kind") or "") else "股東常會"
        note = [str(dt.get("place") or ""), "改選董事" if dt.get("topic") == "改選董事" else ""]
    elif c == "cap":
        back = dt.get("kind") == "resume"
        kind, t = "halt", f"{dt.get('reason') or '換發股票'}，{'恢復買賣' if back else '停止買賣'}"
        note = [] if back else [f"停止買賣 {md(dt['from'])} 到 {md(dt['to'])}", f"{md(dt['resume'])} 恢復買賣" if dt.get("resume") else "官方還沒有公告恢復買賣日"]
        k.update(end=None if back else dt["to"], importance=3)
    elif c in ("macro", "cb"):
        kind, t = "macro", (f"{x['period']} " if x.get("period") else "") + x["title"]
        note = [str(dt.get("what") or "")]
        k.update(importance=3, tab=None)
    else:
        return None
    key = "" if c in ("ex", "conf") and not k.get("pay") else hashlib.sha1(x["id"].encode(), usedforsecurity=False).hexdigest()[:10]
    return ev(kind, x.get("code") or "", x.get("name"), t[:80], x["date"], x["source"]["name"], "，".join(n for n in note if n)[:220], key=key,
              time=x.get("time"), as_of=x["source"].get("as_of"), stale=bool(x.get("stale")), cash=None if k.get("pay") else dt.get("cash"), **k)


def _news(codes, lo, hi, miss):
    import material_news as mn
    poll = _store().get_meta("material_news_last_poll")
    if not poll:
        _miss(miss, "news", "重大訊息還沒有取得")
        return
    bad = [m for m in ("上市", "上櫃") if (poll.get("ok") or {}).get(m) is not True]
    if bad:
        _miss(miss, "news", f"最近一次沒有取得{'、'.join(bad)}公司的重大訊息，已存的公告照列", "stale")
    mn.ensure_table()
    cs = sorted(codes)
    with _store()._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT uid,code,name,date,time,subject,category,level,first_seen FROM material_news "
            f"WHERE code IN ({','.join('?' * len(cs))}) AND date>=? AND date<=? ORDER BY date DESC, time DESC LIMIT 300",
            (*cs, lo, hi)).fetchall()]
    for r in rows:
        yield ev("halt" if r["category"] == "下市／停止買賣" else "news", r["code"], r["name"], r["category"] or "重大訊息", r["date"],
                 "公開資訊觀測站重大訊息", str(r["subject"] or "")[:160], key=str(r["uid"] or "")[:12], time=str(r["time"] or "")[:5] or None,
                 as_of=r["first_seen"], importance={"high": 3, "medium": 2}.get(r["level"], 1), first_seen=r["first_seen"])


def _watch(codes, lo, hi, miss):
    """注意股、暫停交易：官方當日名單。處置股由財經日曆提供。"""
    import market_extras as mx
    from stock_events import parse_period
    v = mx._cache.get("v") or mx._load_last_good()
    if not v or v.get("unavailable"):
        _miss(miss, "watch", "注意股名單暫時無法讀取")
        _miss(miss, "halt", "停止買賣名單暫時無法讀取")
        return
    bad = mx._failed_names(v)
    if bad & {"上市處置注意", "上櫃處置注意"}:
        _miss(miss, "watch", "這次沒有更新注意股名單，沿用上一次的內容", "stale")
    if bad & {"暫停交易", "上櫃變更交易", "上櫃暫停交易"}:
        _miss(miss, "halt", "這次沒有更新停止買賣名單，沿用上一次的內容", "stale")
    at = _iso(v.get("at"))
    for key, src in (("twse_attention", "證交所注意公告"), ("otc_attention", "櫃買中心注意公告")):
        for c in codes & set(v.get(key) or {}):
            d = v[key][c]
            a, _b = parse_period(d.get("period"))
            if a and lo <= a <= hi:
                yield ev("watch", c, d.get("name"), "列為注意股", a, src, str(d.get("reason") or "")[:100], key="attn", as_of=at)
    for c in codes & set(v.get("halt") or {}):
        h = v["halt"][c]
        a, b = parse_period(h.get("from"))[0], parse_period(h.get("to"))[0]
        if a and a <= hi and (b or "9999") >= lo:
            yield ev("halt", c, "", "暫停交易", a, "證交所、櫃買中心暫停交易名單", f"{md(a)} 起" + (f"，預計 {md(b)} 恢復" if b else "，官方尚未公布恢復日期"),
                     key="halt", end=b, open_end=not b, as_of=at, importance=3)


def _seen(codes, lo, hi, miss):
    """月營收與季報：官方彙總檔沒有每家公司的公布日，日期用本站第一次取得的日子，並照實寫明。"""
    ensure_tables()
    st = _store().get_meta("feed_seen_state") or {}
    for k in ("revenue", "quarter"):
        if not st.get(k):
            _miss(miss, k, f"{KINDS[k][0]}彙總還沒有取得")
    cs = sorted(codes)
    with _store()._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT kind,code,period,seen_on,data FROM feed_seen WHERE code IN ({','.join('?' * len(cs))}) AND seen_on>=? AND seen_on<=?",
            (*cs, lo, hi)).fetchall()]
    for r in rows:
        yield seen_event(r)


def seen_event(r: Dict) -> Dict:
    d = json.loads(r["data"] or "{}")
    if r["kind"] == "revenue":
        y, m = r["period"].split("-")
        t = f"{int(y)} 年 {int(m)} 月營收 {money(d['revenue'] * 1000)}"
        detail = f"年增率 {pct(d['revenue'], d.get('ly'))}，月增率 {pct(d['revenue'], d.get('pm'))}"
        detail += f"，連續 {d['streak']} 個月年增" if (d.get("streak") or 0) >= 2 else ""
        src = "證交所、櫃買中心每月營業收入彙總"
    else:
        y, q = r["period"].split("Q")
        cum = "" if q == "1" else f"前 {q} 季累計 "
        t = f"{y} 年第 {q} 季財報，{cum}EPS " + (f"{d['eps']:g} 元" if d.get("eps") is not None else "—")
        detail = f"去年同期 {d['eps_ly']:g} 元" if d.get("eps_ly") is not None else "去年同期 —，官方彙總檔只提供最新一期"
        src = "證交所、櫃買中心綜合損益表彙總"
    return ev(r["kind"], r["code"], d.get("name"), t, r["seen_on"], src, f"{detail}。本站 {md(r['seen_on'])} 取得",
              key=r["period"], as_of=r["seen_on"], tab="fin")


def collect(codes, lo: str, hi: str, macro: bool = True) -> Tuple[List[Dict], List[Dict]]:
    """這些代號在 lo～hi 的事件與讀不到的種類。某一種讀取出錯只影響那一種。"""
    cs = {str(c).strip().upper() for c in codes if c}
    out: List[Dict] = []
    miss: List[Dict] = []
    jobs = [(("ex", "conf", "watch", "agm", "halt") + (("macro",) if macro else ()), lambda m: _calendar(cs, lo, hi, m, macro))] if cs or macro else []
    if cs:
        jobs += [(k, lambda m, f=f: f(cs, lo, hi, m)) for k, f in (
            (("news",), _news), (("watch", "halt"), _watch), (("revenue", "quarter"), _seen))]
    for kinds, fn in jobs:
        try:
            out += list(fn(miss))
        except Exception as e:                       # 不記代號
            logger.warning(f"my_events {kinds[0]}: {type(e).__name__}")
            for k in kinds:
                _miss(miss, k, f"{KINDS[k][0]}暫時無法讀取")
    uniq = {e["dkey"]: e for e in reversed(out)}
    return (sorted(uniq.values(), key=lambda e: (e["date"], e["time"] or "99", -e["importance"], e["dkey"])),
            list({(m["kind"], m["note"]): m for m in miss}.values()))


# ───────── 首次取得日（只有排程會呼叫）─────────
def _revenue_now() -> Dict:
    """最新一期、公司自己公告的月營收，附往回連續年增的月數（最多看 12 個月）。"""
    import market_history as mh
    mh.ensure_tables()
    with _store()._conn() as conn:
        p = conn.execute("SELECT MAX(period) AS p FROM revenue_monthly WHERE own=1").fetchone()["p"]
        if not p:
            return {}
        ps = [mh._shift(p, -i) for i in range(12)]
        hist: Dict[str, Dict] = {}
        for x in conn.execute("SELECT code,period,revenue,revenue_pm,revenue_ly,own FROM revenue_monthly "
                              f"WHERE period IN ({','.join('?' * len(ps))})", tuple(ps)).fetchall():
            hist.setdefault(x["code"], {})[x["period"]] = dict(x)
    out = {}
    for c, h in hist.items():
        x = h.get(p)
        if not x or not x["own"] or x["revenue"] is None:
            continue
        n = 0
        for q in ps:
            y = h.get(q)
            if not y or not y["revenue_ly"] or y["revenue"] is None or y["revenue"] <= y["revenue_ly"]:
                break
            n += 1
        out[(c, p)] = {"revenue": x["revenue"], "pm": x["revenue_pm"], "ly": x["revenue_ly"], "streak": n}
    return out


def _rev_sig():
    import market_history as mh
    mh.ensure_tables()
    with _store()._conn() as conn:
        r = conn.execute("SELECT period, COUNT(*) AS n FROM revenue_monthly WHERE own=1 GROUP BY period ORDER BY period DESC LIMIT 1").fetchone()
    return (r["period"], r["n"]) if r else None


def _quarter_sig():
    import official_pack as op
    op._cached_meta("income", op._FIN_TTL, op._income_map, empty_ok=True)      # 逾 6 小時才會重抓；只在排程裡
    return (op._cache.get("income") or {}).get("at")


def _quarter_now() -> Dict:
    import official_pack as op
    rows, _st = op._cached_meta("income", op._FIN_TTL, op._income_map, empty_ok=True)
    out = {}
    for c, r in (rows or {}).items():
        end = op._qend(r.get("年度") or r.get("Year"), str(r.get("季別") or r.get("Season") or "").strip())
        if end:
            out[(c, f"{end[:4]}Q{int(end[5:7]) // 3}")] = {
                "eps": num(r.get("基本每股盈餘（元）")), "name": str(r.get("公司名稱") or r.get("CompanyName") or "")[:20]}
    return out


def scan(today: Optional[str] = None) -> Dict[str, int]:
    """比對官方彙總，記下每家公司新一期月營收與季報第一次取得的日子。
    某一種第一次執行時全部只當底稿（seen_on 留空），不當成新公布。回傳各種新公布的家數（沒有變動的不列），-1＝這一種失敗。"""
    ensure_tables()
    today = today or now().strftime("%Y-%m-%d")
    st = _store().get_meta("feed_seen_state") or {}
    out, changed = {}, False
    for kind, sig, fn in (("revenue", _rev_sig, _revenue_now), ("quarter", _quarter_sig, _quarter_now)):
        try:
            ver = sig()
            if not ver or (st.get(kind) and _sig.get(kind) == ver):
                continue
            cur = fn()
            if not cur:
                continue
            ps = sorted({p for _c, p in cur})
            back = lambda p: f"{int(p[:4]) - 1}{p[4:]}"
            with _store()._conn() as conn:
                marks = ",".join("?" * len(ps))
                have = {(r["code"], r["period"]) for r in conn.execute(
                    f"SELECT code,period FROM feed_seen WHERE kind=? AND period IN ({marks})", (kind, *ps)).fetchall()}
                new = {k: v for k, v in cur.items() if k not in have}
                if kind == "quarter" and new:
                    old = {(r["code"], r["period"]): json.loads(r["data"] or "{}").get("eps") for r in conn.execute(
                        f"SELECT code,period,data FROM feed_seen WHERE kind=? AND period IN ({marks})", (kind, *map(back, ps))).fetchall()}
                    for (c, p), v in new.items():
                        v["eps_ly"] = old.get((c, back(p)))
                rows = [(kind, c, p, today if st.get(kind) else "", json.dumps(v, ensure_ascii=False)) for (c, p), v in new.items()]
                for i in range(0, len(rows), 150):
                    part = rows[i:i + 150]
                    conn.execute(f"INSERT INTO feed_seen (kind,code,period,seen_on,data) VALUES {','.join(['(?,?,?,?,?)'] * len(part))} "
                                 "ON CONFLICT (kind,code,period) DO NOTHING", tuple(x for r in part for x in r))
            out[kind] = len(new) if st.get(kind) else 0
            st[kind], _sig[kind], changed = now().isoformat(timespec="minutes"), ver, True
        except Exception as e:
            logger.warning(f"my_events scan {kind}: {type(e).__name__}")
            out[kind] = -1
    if changed:
        _store().set_meta("feed_seen_state", st)
    return out


def prune(today: Optional[str] = None) -> int:
    """刪掉太久以前的紀錄；每家公司最新一期不刪（否則會被當成新公布）。"""
    ensure_tables()
    cut = day(today or now().strftime("%Y-%m-%d"), -KEEP_SEEN_DAYS)
    with _store()._conn() as conn:
        return int(conn.execute("DELETE FROM feed_seen WHERE seen_on<>'' AND seen_on<? AND period < (SELECT MAX(s.period) FROM feed_seen s "
                                "WHERE s.kind=feed_seen.kind AND s.code=feed_seen.code)", (cut,)).rowcount or 0)
