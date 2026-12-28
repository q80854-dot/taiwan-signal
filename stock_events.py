"""個股最近事件（2026-12-27 全站改版）：把除權息預告、處置／注意、重大訊息、月營收申報期限合成每檔「最近一件」。

只讀記憶體快取與資料庫（官方名單由排程抓好），不在網頁請求裡對外連線；一次查整份代號清單，不逐檔查。
分得出「沒有事件」與「讀不到」：讀不到的類別列在 unavailable，畫面不可說成沒有事件。

月營收：官方彙總檔只有製表日，沒有每家公司的公布日，所以不提供「公布日」；只在每月 1～10 日、這檔還沒出現最新一期時，
給法定申報期限（每月 10 日前公告上月營收），kind="revenue_due"、is_deadline=True，不當成公司預定的日期。
"""
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

EX_DAYS, NEWS_DAYS, ATTENTION_DAYS = 60, 30, 5
LABEL = {"disposal": "處置", "exdiv": "除權息", "attention": "注意股", "margin_stop": "停資停券", "news": "重大訊息", "revenue_due": "月營收期限"}
_ORDER = {k: i for i, k in enumerate(LABEL)}      # 同樣近時的先後
_DATE = re.compile(r"(\d{2,4})/(\d{1,2})/(\d{1,2})|(\d{4})-(\d{2})-(\d{2})|(?<!\d)(\d{3})(\d{2})(\d{2})(?!\d)")


def parse_period(text) -> Tuple[Optional[str], Optional[str]]:
    """官方起訖字串（115/12/21～115/12/28、1151224~1151231、2026-12-21）→ (起, 迄)；讀不出來回 (None, None)，不猜。"""
    out = []
    for m in _DATE.finditer(str(text or "")):
        y, mo, d = next(g for g in (m.groups()[:3], m.groups()[3:6], m.groups()[6:]) if g[0])
        y = int(y) + 1911 if int(y) < 1911 else int(y)
        try:
            out.append(datetime(y, int(mo), int(d)).strftime("%Y-%m-%d"))
        except ValueError:
            return None, None
    return (out[0], out[-1]) if out and len(out) <= 2 and out[0] <= out[-1] else (None, None)


def _today() -> str:
    from freshness import now_tpe
    return now_tpe().strftime("%Y-%m-%d")


def _add(m, code, kind, date, text, end=None, **extra):
    m.setdefault(code, []).append({"kind": kind, "label": LABEL[kind], "date": date, "end": end, "text": text, **extra})


def _exdiv(codes, today, m, miss):
    import calendar_events as ce
    c = ce._cache.get(f"ex{EX_DAYS}")
    items, bad = [], []
    if c and isinstance(c[1], dict):
        items, bad = c[1].get("items") or [], c[1].get("unavailable_markets") or []
    else:
        d0 = ce._tw_taipei_today()
        for mk in ("上市", "上櫃"):
            rows, _ = ce._load_last_good(mk, d0)
            if rows is None:
                bad.append(mk)
            items += rows or []
    hi = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=EX_DAYS)).strftime("%Y-%m-%d")
    for x in items:
        if x.get("code") in codes and today <= str(x.get("date") or "") <= hi:
            t = str(x.get("type") or "")
            nm = "除權息" if ("權" in t and "息" in t) else "除權" if "權" in t else "除息" if "息" in t else "除權息"
            try:
                cash = float(str(x.get("cash") or "").replace(",", ""))
            except ValueError:
                cash = 0.0
            _add(m, x["code"], "exdiv", x["date"], nm + (f"，現金股利 {cash:g} 元" if cash > 0 else ""))
    if bad:
        miss.append("除權息" if len(bad) == 2 else f"除權息（{bad[0]}）")


def _watch(codes, today, m, miss):
    import market_extras as mx
    v = mx._cache.get("v") or mx._load_last_good()
    if not v or v.get("unavailable"):
        miss.append("處置／注意")
        return
    since = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=ATTENTION_DAYS)).strftime("%Y-%m-%d")
    for key in ("twse_disposal", "otc_disposal"):
        for c in codes & set(v.get(key) or {}):
            d = v[key][c]
            a, b = parse_period(d.get("period"))
            if b and b < today:
                continue                          # 處置已結束
            _add(m, c, "disposal", a, "處置期間" + (f"：{d['reason']}" if d.get("reason") else ""), end=b)
    for key in ("twse_attention", "otc_attention"):
        for c in codes & set(v.get(key) or {}):
            d = v[key][c]
            a, _ = parse_period(d.get("period"))
            if a and a >= since:
                _add(m, c, "attention", a, "列為注意股" + (f"：{d['reason'][:60]}" if d.get("reason") else ""))


def _margin_stop(codes, today, m, miss):
    """停資停券（證交所預告表，只有上市）：進行中或還沒開始的。名單讀不到由 _watch 標示。"""
    import market_extras as mx
    v = mx._cache.get("v") or mx._load_last_good() or {}
    for key in ("margin_stop", "margin_stop_next"):
        for c in codes & set(v.get(key) or {}):
            d = v[key][c]
            if d.get("to") and str(d["to"]) >= today:
                _add(m, c, "margin_stop", d.get("from"), "停資停券" + (f"：{d['reason']}" if d.get("reason") else ""), end=d["to"])


def _news(codes, today, m, miss):
    import material_news as mn
    from state_store import store
    poll = store.get_meta("material_news_last_poll")
    if not poll:
        miss.append("重大訊息")                    # 從來沒有巡檢過：不能說沒有公告
        return
    ok = poll.get("ok") or {}
    # 最近一次巡檢有市場沒抓到或沒存成：那個市場的股票標「讀不到」，已存的舊公告照列（各自帶日期）
    miss += [("重大訊息", mk) for mk in ("上市", "上櫃") if ok.get(mk) is not True]
    mn.ensure_table()
    since = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=NEWS_DAYS)).strftime("%Y-%m-%d")
    cs = sorted(codes)
    with store._conn() as conn:                   # 每檔只要最新一則；用一句查完整份清單
        rows = conn.execute(
            "SELECT code,date,time,subject,category,level FROM (SELECT code,date,time,subject,category,level,"
            "ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC, time DESC, id DESC) AS rn FROM material_news "
            f"WHERE code IN ({','.join('?' * len(cs))}) AND date>=? AND date<=?) t WHERE rn=1", (*cs, since, today)).fetchall()
    for r in rows:
        _add(m, r["code"], "news", r["date"], str(r["subject"] or "")[:80], time=r["time"], category=r["category"], level=r["level"])


def _revenue(codes, today, m, miss):
    import fundamentals as fu
    import ui_data
    exp = fu.expected_revenue_period(datetime.strptime(today, "%Y-%m-%d"))
    due = ui_data.revenue_deadline(f"{int(exp[:-2]) + 1911}-{exp[-2:]}")       # 法定期限遇休市順延，和時間軸同一個算法
    if today > due:
        return
    data = (fu._cache.get("monthly_revenue") or {}).get("data")
    if not data:
        miss.append("月營收期限")
        return
    for c in codes & set(data):
        p = str((data[c] or {}).get("period") or "")
        if p.isdigit() and int(p) < int(exp):
            _add(m, c, "revenue_due", due, f"{int(exp[-2:])} 月營收最晚 {int(due[5:7])}/{int(due[8:])} 前公布", is_deadline=True)


def _gap(e, today: str) -> int:
    """離今天幾天：進行中＝0；沒有日期的排最後。"""
    if not e["date"]:
        return 0 if e["kind"] == "disposal" else 999
    d = lambda s: datetime.strptime(s, "%Y-%m-%d")
    if e.get("end") and e["date"] <= today <= e["end"]:
        return 0
    return abs((d(e["date"]) - d(today)).days)


_MARKET = {"TSE": "上市", "OTC": "上櫃", "上市": "上市", "上櫃": "上櫃"}


def nearest(codes: Iterable[str]) -> Dict[str, Dict]:
    """{代號: {event: 最近一件或 None, events: 每類最多一件（近的在前）, unavailable: 這次讀不到的類別}}。
    每件：{kind, label, date, end, text, days}；days＝距今天數（正＝未來、負＝已過、0＝今天或進行中，日期不明為 None）。
    codes 可以是代號清單，或 {代號: 市場}；某類只有一個市場讀不到時，只標在那個市場的股票上（市場不明的一律標）。"""
    mks = {str(c).strip().upper(): _MARKET.get(str(v or "").strip().upper()) for c, v in codes.items()} if isinstance(codes, dict) else {}
    cs = {str(c).strip().upper() for c in codes if c}
    if not cs:
        return {}
    today = _today()
    m: Dict[str, List[Dict]] = {}
    miss: List = []                               # 類別名稱，或（類別名稱, 市場）
    for fn, nm in ((_watch, "處置／注意"), (_margin_stop, "停資停券"), (_exdiv, "除權息"), (_news, "重大訊息"), (_revenue, "月營收期限")):
        try:
            fn(cs, today, m, miss)
        except Exception as e:
            logger.warning(f"stock_events {fn.__name__}: {type(e).__name__}")
            miss.append(nm)
    out = {}
    for c in cs:
        best: Dict[str, Dict] = {}
        for e in m.get(c, []):
            k = e["kind"]
            if k not in best or _gap(e, today) < _gap(best[k], today):
                best[k] = e
        L = sorted(best.values(), key=lambda e: (_gap(e, today), e["date"] is not None and e["date"] < today, _ORDER[e["kind"]]))
        for e in L:
            on = e["date"] and e.get("end") and e["date"] <= today <= e["end"]
            e["days"] = 0 if on else ((datetime.strptime(e["date"], "%Y-%m-%d") - datetime.strptime(today, "%Y-%m-%d")).days
                                      if e["date"] else None)
        out[c] = {"event": L[0] if L else None, "events": L, "unavailable": list(dict.fromkeys(
            x if isinstance(x, str) else x[0] for x in miss if isinstance(x, str) or mks.get(c) in (None, x[1])))}
    return out
