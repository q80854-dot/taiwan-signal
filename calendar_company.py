"""財經日曆的公司事件來源（2026-12-27）：股東會、上市櫃掛牌、重大訊息裡的發放日／停止買賣／股東臨時會。只供顯示。

- 股東會、掛牌：證交所、櫃買中心 OpenAPI（政府資料開放授權）
- 重大訊息：只讀 material_news 已存檔的公告內文，不連外。每個欄位都要整行符合公告的固定格式才收，對不上就不猜。
"""
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

import requests

import calendar_rules as cr
from calendar_store import SourceError, event, rec, stale

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (compatible; TaiwanSignal/1.0)"}
_STOCK = re.compile(r"\d{4}|00\d{2,4}[A-Z]?")
TWSE_AGM, TPEX_AGM = "https://openapi.twse.com.tw/v1/opendata/t187ap41_L", "https://www.tpex.org.tw/openapi/v1/t187ap41_O"
TWSE_IPO, TPEX_IPO = "https://openapi.twse.com.tw/v1/company/newlisting", "https://www.tpex.org.tw/openapi/v1/tpex_esb_applicant_companies"
_KEEP = 75


def _today() -> date:
    return datetime.now(_TPE).date()


def _num(v) -> Optional[float]:
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _roc8(s) -> Optional[str]:
    """1150622、115/06/22、20260622 → 2026-06-22。"""
    x = re.sub(r"\D", "", str(s or ""))
    try:
        if len(x) == 7:
            return date(int(x[:3]) + 1911, int(x[3:5]), int(x[5:])).isoformat()
        if len(x) == 8:
            return date(int(x[:4]), int(x[4:6]), int(x[6:])).isoformat()
    except ValueError:
        pass
    return None


def _json(url: str) -> List[Dict]:
    r = requests.get(url, headers=UA, timeout=(8, 45))
    if r.status_code != 200:
        raise SourceError(f"HTTP {r.status_code}")
    d = r.json()
    if not isinstance(d, list):
        raise SourceError("回應不是陣列")
    return d


def _both(old, urls: Dict[str, str], parse, second=None) -> Dict:
    """上市、上櫃各抓各的；一邊失敗先問 second（有的話），再沿用那一邊上一批，兩邊都失敗才算失敗。已經過去的留 75 天。"""
    rows, bad, part, prev, now = [], [], [], (old or {}).get("rows") or [], _today().isoformat()
    for mk, url in urls.items():
        try:
            data = _json(url)
            if not data and any(x["m"] == mk and x["d"] >= now for x in prev):       # 12/30 斷線演練：空清單不當成「全部取消」
                raise SourceError("回應是空的，上一批還有未到的日期")
            rows += parse(data, mk)
        except Exception as e:
            got = second(mk) if second else None
            if got and (any(x["d"] >= now for x in got) or not any(x["m"] == mk and x["d"] >= now for x in prev)):
                rows += got
                part.append(f"{'上市' if mk == 'TSE' else '上櫃'}改用公開資訊觀測站開放資料檔")
                continue
            bad.append(f"{'上市' if mk == 'TSE' else '上櫃'}（{type(e).__name__}: {str(e)[:60]}）")
            rows += [x for x in prev if x["m"] == mk]
    if len(bad) == len(urls):
        raise SourceError("、".join(bad))
    have, t = {(x["c"], x["d"]) for x in rows}, _today()
    lo = (t - timedelta(days=_KEEP)).isoformat()
    rows += [x for x in prev if (x["c"], x["d"]) not in have and lo <= x["d"] < t.isoformat()]
    return {"rows": [x for x in rows if x["d"] >= lo], "part": "、".join(bad + part) or None}


# ── 股東會 ──────────────────────────────────────────────────────────────
def parse_agm(data: List[Dict], mk: str) -> List[Dict]:
    out = []
    for r in data:
        c, d = str(r.get("公司代號") or "").strip(), _roc8(r.get("開會日期"))
        k = next((str(v or "") for n, v in r.items() if n.startswith("股東常") and "會" in n), "")
        if d and _STOCK.fullmatch(c):
            out.append({"c": c, "n": str(r.get("公司名稱") or "").strip(), "d": d, "m": mk, "k": "臨時會" if "臨" in k else "常會",
                        "pl": str(r.get("開會地點") or "").strip()[:80] or None, "el": {"是": True, "否": False}.get(str(r.get("是否改選董監") or "").strip())})
    if data and not out:
        raise SourceError(f"欄位對不上：{list(data[0])[:6]}")
    return out


def _agm_second(mk: str) -> Optional[List[Dict]]:
    """公開資訊觀測站開放資料檔裡的同一張股東會彙整表（12/30）：證交所或櫃買抓不到時才問。每筆標出處。"""
    try:
        import backup_tw
        got = [dict(x, s="mops") for x in parse_agm(backup_tw.mops_table("t187ap41", mk, keep=True) or [], mk)]
    except Exception as e:
        logger.warning(f"股東會備援（{mk}）：{type(e).__name__}: {str(e)[:100]}")
        return None
    try:
        import crawler
        if got:
            crawler.note("cal_agm", "mops_agm_csv", "ok")
    except Exception:
        pass
    return got or None


def _fetch_agm(old) -> Dict:
    return _both(old, {"TSE": TWSE_AGM, "OTC": TPEX_AGM}, parse_agm, _agm_second)


def ev_agm(lo: str, hi: str) -> List[Dict]:
    from calendar_sources import _src
    out, seen = [], set()
    for x in rec("agm").get("rows") or []:
        seen.add((x["c"], x["d"]))
        topic = {True: "改選董事", False: "未改選董事"}.get(x.get("el"))
        out.append(event(f"agm:{x['c']}:{x['d']}", x["d"], "agm", f"{x['n']} 股東{x['k'] if x['k'] == '臨時會' else '常會'}",
                         _src("agm", "公開資訊觀測站開放資料（股東會彙整表）" if x.get("s") == "mops" else ""), code=x["c"], name=x["n"],
                         stale=stale("agm"), detail={"kind": x["k"], "place": x.get("pl"), "topic": topic, "market": x["m"]}))
    for x in (rec("news").get("extra") or {}).get("egm") or []:          # 官方彙整表還沒列、公告已經出來的
        if (x["c"], x["d"]) not in seen:
            out.append(event(f"agm:{x['c']}:{x['d']}", x["d"], "agm", f"{x['n']} 股東{x['k']}", _src("news"), code=x["c"], name=x["n"], stale=stale("news"),
                             detail={"kind": x["k"], "place": x.get("pl"), "topic": None, "market": x["m"], "announced": x["a"]}))
    return out


# ── 上市、上櫃掛牌 ──────────────────────────────────────────────────────
def _pick(r: Dict, *names) -> str:
    return next((str(r[n]).strip() for n in names if str(r.get(n) or "").strip()), "")


def parse_ipo(data: List[Dict], mk: str) -> List[Dict]:
    """只收官方已排定掛牌日的。上市欄位依證交所 OpenAPI 說明；沙箱連不到，上線後核對。"""
    if data and not any(k in data[0] for k in ("ListingDate", "ApprovedListingDate")):
        raise SourceError(f"欄位對不上：{list(data[0])[:6]}")
    out = []
    for r in data:
        c, d = _pick(r, "SecuritiesCompanyCode", "Code"), _roc8(_pick(r, "ListingDate"))
        if d and _STOCK.fullmatch(c):
            out.append({"c": c, "n": _pick(r, "CompanyName", "Company"), "d": d, "m": mk, "px": _num(_pick(r, "OfferingPrice", "UnderwritingPrice")) or None,
                        "nt": _pick(r, "Note")[:60] or None})
    return out


def _fetch_ipo(old) -> Dict:
    return _both(old, {"TSE": TWSE_IPO, "OTC": TPEX_IPO}, parse_ipo)


def ev_ipo(lo: str, hi: str) -> List[Dict]:
    from calendar_sources import _src
    out = []
    for x in rec("ipo").get("rows") or []:
        k = "創新板" if "創新板" in (x.get("nt") or "") else ("上市" if x["m"] == "TSE" else "上櫃")
        out.append(event(f"ipo:{x['c']}:{x['d']}", x["d"], "ipo", f"{x['n']} {'創新板上市' if k == '創新板' else k}掛牌", _src("ipo"), code=x["c"], name=x["n"], unit="元",
                         stale=stale("ipo"), detail={"kind": k, "price": x.get("px"), "market": x["m"], "note": x.get("nt")}))
    return out


# ── 重大訊息 ────────────────────────────────────────────────────────────
_R = r"(\d{2,3})[/年.](\d{1,2})[/月.](\d{1,2})日?"
_EXD = re.compile(r"除權[（(]?息[）)]?交易日\s*[:：]\s*" + _R)
_PAY = re.compile(r"現金股利發放日(?:期)?\s*[:：]\s*" + _R)
_EGM = re.compile(r"(?:股東(?:臨時|常)?會召開日期|召開股東(?:臨時|常)?會(?:之)?日期|(?:股東(?:臨時|常)會)日期)\s*[:：]\s*" + _R)
_PLACE = re.compile(r"(?:股東(?:臨時|常)?會召開地點|召開地點|開會地點)\s*[:：]\s*(\S[^\r\n]{1,80})")
_HALT = re.compile(r"(?:舊股票|股票|有價證券)?(?:於(?:集中市場|市場|櫃檯買賣市場))?停止(?:在市場)?(?:市場)?(?:買賣|交易)(?:之)?(?:期間|日期|起訖日期?)?\s*[:：]?\s*(?:自)?(?:民國)?"
                   + _R + r"\s*(?:起)?\s*[~～\-–至到]\s*(?:民國)?" + _R)
_BACK = re.compile(r"(?:新股(?:票)?(?:恢復|開始)?(?:上市|上櫃|掛牌|買賣)(?:買賣)?日(?:期)?|恢復(?:買賣|交易)日(?:期)?)\s*[:：]\s*(?:民國)?" + _R)


def _d(g) -> Optional[str]:
    try:
        return date(int(g[0]) + 1911, int(g[1]), int(g[2])).isoformat()
    except (ValueError, TypeError):
        return None


def _near(d: Optional[str], ann: str, back: int = 40, ahead: int = 400) -> Optional[str]:
    """日期離公告日太遠就當成讀錯，不收。"""
    if not d:
        return None
    n = (date.fromisoformat(d) - date.fromisoformat(ann)).days
    return d if -back <= n <= ahead else None


def parse_news(rows: List[Dict]) -> Dict:
    """新到舊的公告 → {"pay": {"代號:除息日": 發放日}, "egm": [...], "cap": [...]}。同一家、同一件事以最新的公告為準。"""
    pay: Dict[str, str] = {}
    egm: Dict[tuple, Dict] = {}
    cap: Dict[str, Dict] = {}
    dead = set()
    for r in rows:
        c, ann, sub, txt = r["code"], r["date"], r.get("subject") or "", r.get("detail") or ""
        mk = {"上市": "TSE", "上櫃": "OTC"}.get(str(r.get("market") or ""), r.get("market"))
        if not _STOCK.fullmatch(str(c)):
            continue
        if "取消" in sub and "股東" in sub:
            dead.add(c)
            continue
        x, p = _EXD.search(txt), _PAY.search(txt)
        xd, pd_ = _near(_d(x.groups()), ann) if x else None, _near(_d(p.groups()), ann) if p else None
        if xd and pd_ and pd_ >= xd:
            pay.setdefault(f"{c}:{xd}", pd_)
        m = _EGM.search(txt)
        if m and "股東" in sub and c not in dead and "子公司" not in sub and "代" not in sub[:1]:
            d = _near(_d(m.groups()), ann, 5, 300)
            k = "臨時會" if "臨時" in sub + m[0] else "常會"
            if d and not any(q[0] == c and q[1] == k for q in egm):      # 同一家同一種會：只收最新公告的日期（改期會重新公告）
                pl = _PLACE.search(txt)
                egm[(c, k)] = {"c": c, "n": r["name"], "d": d, "k": k, "m": mk, "a": ann, "pl": pl[1].strip()[:80] if pl else None}
        if re.search(r"減資|換發|分割|面額", sub):
            h = _HALT.search(txt)
            if h and c not in cap:
                a, b, k = _near(_d(h.groups()[:3]), ann), _near(_d(h.groups()[3:]), ann), _BACK.search(txt)
                if a and b and a <= b and (date.fromisoformat(b) - date.fromisoformat(a)).days <= 60:
                    why = "減資換發新股" if "減資" in sub + txt[:300] else ("股票面額變更換發" if "面額" in sub else "換發新股")
                    cap[c] = {"c": c, "n": r["name"], "m": mk, "a": a, "b": b, "w": why, "ann": ann, "r": _near(_d(k.groups()), ann) if k else None}
    return {"pay": pay, "egm": list(egm.values()), "cap": list(cap.values())}


def _fetch_news(_old) -> Dict:
    import material_news as mn
    from state_store import store
    mn.ensure_table()
    since = (_today() - timedelta(days=130)).isoformat()
    with store._conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT code,name,market,date,time,subject,detail FROM material_news WHERE date>=? AND "
            "(detail LIKE ? OR detail LIKE ? OR subject LIKE ? OR subject LIKE ? OR subject LIKE ? OR subject LIKE ?) ORDER BY date DESC, time DESC",
            (since, "%現金股利發放日%", "%交易日%股利%", "%股東%會%", "%減資%", "%換發%", "%面額%")).fetchall()]
    got = parse_news(rows)
    return {"rows": [], "extra": got}


def ev_cap(lo: str, hi: str) -> List[Dict]:
    from calendar_sources import _src
    out, old = [], stale("news")
    for x in (rec("news").get("extra") or {}).get("cap") or []:
        det = {"reason": x["w"], "from": x["a"], "to": x["b"], "resume": x.get("r"), "market": x["m"], "announced": x["ann"]}
        for k, d, t in (("halt", x["a"], "停止買賣"), ("resume", x.get("r"), "恢復買賣")):
            if d:
                out.append(event(f"cap:{x['c']}:{x['a']}:{k}", d, "cap", f"{x['n']} {'減資' if '減資' in x['w'] else '換發股票'}{t}", _src("news"), code=x["c"], name=x["n"],
                                 stale=old, imp=2, detail={**det, "kind": k}))
    return out


SOURCES: Dict[str, Dict] = {
    "agm": {"name": "股東會彙整表（證交所、櫃買中心）", "url": "https://mops.twse.com.tw/mops/#/web/t108sb31_new", "cats": ("agm",), "fetch": _fetch_agm, "events": ev_agm,
            "at": ("07:50",), "weekday": True, "max_age_h": 24 * 5, "shrink": True, "item": "cal_agm", "sid": "agm_openapi"},
    "ipo": {"name": "新股掛牌（證交所、櫃買中心）", "url": "https://www.twse.com.tw/zh/listed/new-listing.html", "cats": ("ipo",), "fetch": _fetch_ipo, "events": ev_ipo,
            "at": ("07:55", "17:40"), "weekday": True, "max_age_h": 24 * 5, "item": "cal_ipo", "sid": "ipo_openapi"},
    "news": {"name": "公開資訊觀測站重大訊息", "url": "https://mops.twse.com.tw/mops/#/web/t05sr01_1", "cats": ("ex", "agm", "cap"), "fetch": _fetch_news, "events": ev_cap,
             "every": 3600, "max_age_h": 26},
}
