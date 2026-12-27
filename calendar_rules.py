"""財經日曆：依公開規則推算、或依官方新聞稿登錄的日期（不連外）。每一筆都在 detail.rule／note 寫明依據。

- 期權結算：期交所商品規格（月契約＝交割月份第三個週三；週選＝週三、週五；遇休市順延到次一營業日）
- 月營收、財報申報期限：證券交易法第 36 條；期限末日遇假日依行政程序法第 48 條順延；金管會公告延長者另列 REV_EXT
- 休市：證交所開休市日期（calendar_sources 的 holidays）；美股休市依紐約證交所規則
- 封關、開紅盤：由休市表推得（春節連續休市的前一個、後一個交易日）
"""
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterator, List, Set, Tuple

import pytz

_ET = pytz.timezone("America/New_York")
_TPE = timezone(timedelta(hours=8))
SEC36 = {"name": "證券交易法第 36 條", "url": "https://law.moj.gov.tw/LawClass/LawSingle.aspx?pcode=G0400001&flno=36"}
TAIFEX = {"name": "期交所商品規格", "url": "https://www.taifex.com.tw/cht/2/tXO"}
TWSE_HOL = {"name": "證交所開休市日期", "url": "https://www.twse.com.tw/zh/trading/holiday.html"}
NYSE_HOL = {"name": "紐約證交所休市規則", "url": "https://www.nyse.com/markets/hours-calendars"}
# 月營收申報期限經金管會公告延長者：期限月份 → (截止日, 說明)；與前端 C16_REVX 相同
REV_EXT = {"2027-02": ("2027-02-15", "金管會 2026/12/03 公告：1 月營收申報期限延長至 2/15（保險業及有保險子公司者至 2/19）")}


def local_to_tpe(d: str, hhmm: str, tz) -> Tuple[str, str]:
    """當地日期＋時刻 → 台北 (日期, HH:MM)；夏令時間由時區資料決定。"""
    y, m, dd = (int(x) for x in d.split("-"))
    h, mi = (int(x) for x in hhmm.split(":"))
    t = tz.localize(datetime(y, m, dd, h, mi)).astimezone(_TPE)
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")


def et(d: str, hhmm: str) -> Tuple[str, str]:
    return local_to_tpe(d, hhmm, _ET)


def md(d: str) -> str:
    return f"{int(d[5:7])}/{int(d[8:10])}"


def _days(lo: str, hi: str) -> Iterator[date]:
    d, e = date.fromisoformat(lo), date.fromisoformat(hi)
    while d <= e:
        yield d
        d += timedelta(days=1)


def _months(lo: str, hi: str) -> Iterator[Tuple[int, int]]:
    y, m = int(lo[:4]), int(lo[5:7])
    while f"{y}-{m:02d}" <= hi[:7]:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def holidays() -> Dict:
    """休市表：排程存下的那份；還沒有就用快取與程式內建清單（不連外）。"""
    import calendar_store as cs
    x = cs.rec("holidays").get("extra")
    if isinstance(x, dict) and x.get("dates"):
        return x
    import data_fetcher as df
    with df.no_network():
        return df.tw_holiday_calendar()


def roll(d: date, closed: Set[str]) -> date:
    """順延到次一營業日（週末與休市日都跳過）。"""
    for _ in range(25):
        if d.weekday() < 5 and d.isoformat() not in closed:
            break
        d += timedelta(days=1)
    return d


def _moved(a: date, b: date):
    return a.isoformat() if a != b else None


def settlements(lo: str, hi: str, closed: Set[str]) -> List[Dict]:
    from calendar_store import event
    out, third = [], set()
    base = date.fromisoformat(lo) - timedelta(days=25)
    for y, m in _months(base.isoformat(), hi):
        f = date(y, m, 1)
        o = f + timedelta(days=(2 - f.weekday()) % 7 + 14)
        third.add(o)
        d = roll(o, closed)
        out.append(event(f"fut:TX:{y}-{m:02d}", d.isoformat(), "fut", "台指期、台指選擇權月結算", TAIFEX, time="13:30", imp=2, period=f"{m} 月契約",
                         detail={"product": "TX、TXO", "rule": "交割月份第三個星期三為最後交易日，到期契約 13:30 收盤", "moved_from": _moved(o, d)}))
    weekly: Dict[date, List[date]] = {}
    for o in _days(base.isoformat(), hi):
        if o.weekday() in (2, 4) and o not in third:
            weekly.setdefault(roll(o, closed), []).append(o)
    for d, a in weekly.items():
        one = len(a) == 1
        w = "三" if a[0].weekday() == 2 else "五"
        out.append(event(f"fut:TXO:{d}", d.isoformat(), "fut", f"台指選擇權週{w}契約結算" if one else f"台指選擇權週契約結算（{len(a)} 個）", TAIFEX,
                         time="13:30", imp=1,
                         detail={"product": "TXO", "moved_from": _moved(a[0], d) if one else None,
                                 "rule": f"星期{w}到期的週選擇權，13:30 收盤" if one else
                                 "原訂 " + "、".join(md(x.isoformat()) for x in a) + " 到期的週契約遇休市順延到同一天；實際到期以期交所公告為準"}))
    return out


def filings(lo: str, hi: str, closed: Set[str], rev: Dict) -> List[Dict]:
    """月營收與財報申報期限。rev：{"period": "2026-11", "done", "total"}（目前這一期的公布進度，可為空）。"""
    from calendar_store import event
    out = []
    for y, m in _months((date.fromisoformat(lo) - timedelta(days=20)).isoformat(), hi):
        o = date(y, m, 10)
        py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
        ext = REV_EXT.get(f"{y}-{m:02d}")
        d = date.fromisoformat(ext[0]) if ext else roll(o, closed)
        per = f"{py}-{pm:02d}"
        cur = rev if rev.get("period") == per else {}
        out.append(event(f"rev:{per}", d.isoformat(), "rev", "月營收申報截止", SEC36, period=f"{pm} 月", imp=2,
                         detail={"period": per, "done": cur.get("done"), "total": cur.get("total"), "moved_from": _moved(o, d),
                                 "rule": ext[1] if ext else "每月 10 日前申報上月營收，遇假日順延"}))
        if m in (3, 5, 8, 11):
            o = {3: date(y, 3, 31), 5: date(y, 5, 15), 8: date(y, 8, 14), 11: date(y, 11, 14)}[m]
            d = roll(o, closed)
            q = {3: None, 5: 1, 8: 2, 11: 3}[m]
            p = f"{y}Q{q}" if q else str(y - 1)
            out.append(event(f"report:{p}", d.isoformat(), "report", "季報申報截止" if q else "年報申報截止", SEC36, imp=2,
                             period=f"第 {q} 季" if q else f"{y - 1} 年",
                             detail={"period": p, "who": "上市、上櫃公司；金融保險業另有規定", "moved_from": _moved(o, d),
                                     "rule": "每季終了後 45 日內" if q else "會計年度終了後 3 個月內"}))
    return out


def closures(hol: Dict, lo: str, hi: str) -> List[Dict]:
    from calendar_store import event
    names, out = hol.get("names") or {}, []
    closed = set(hol.get("dates") or [])
    official = hol.get("source") or {}
    for d in sorted(closed):
        src = dict(TWSE_HOL) if official.get(d[:4]) == "official" else {**TWSE_HOL, "name": "證交所開休市日期（程式內建清單）"}
        out.append(event(f"hol:TW:{d}", d, "hol", "台股休市" + (f"（{names[d]}）" if names.get(d) else ""), src, imp=2,
                         detail={"kind": "closed", "market": "TW"}))
    for d in hol.get("us_dates") or []:
        out.append(event(f"hol:US:{d}", d, "hol", "美股休市", NYSE_HOL, country="US", imp=1,
                         detail={"kind": "closed", "market": "US", "rule": "依紐約證交所例行休市規則推算"}))
    for y in sorted({int(d[:4]) for d in closed}):           # 春節：1～2 月連續休市 5 個平日以上的那一段
        run: List[date] = []
        for x in _days(f"{y}-01-01", f"{y}-03-05"):
            if x.weekday() >= 5:
                continue
            if x.isoformat() in closed:
                run.append(x)
                continue
            if len(run) >= 5:
                last = run[0] - timedelta(days=1)
                while last.weekday() >= 5 or last.isoformat() in closed:
                    last -= timedelta(days=1)
                for d, k, t in ((last, "last_day", "春節前最後交易日（封關）"), (x, "first_day", "春節後第一個交易日（開紅盤）")):
                    out.append(event(f"hol:TW:{k}:{y}", d.isoformat(), "hol", t, TWSE_HOL, imp=2,
                                     detail={"kind": k, "market": "TW", "rule": "依休市表推得"}))
                break
            run = []
    return out


def events(lo: str, hi: str) -> List[Dict]:
    import calendar_store as cs
    hol = holidays()
    closed = set(hol.get("dates") or [])
    return settlements(lo, hi, closed) + filings(lo, hi, closed, cs.rec("revenue").get("extra") or {}) + closures(hol, lo, hi)
