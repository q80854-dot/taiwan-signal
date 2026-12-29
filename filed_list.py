"""新公布的月營收與季報：依「本站第一次取得的日子」列出是哪幾家（資料是 my_events.scan 已經記下的官方彙總）。

只讀資料庫、不向外抓；只供顯示，選股、評分、回測不讀。官方彙總檔沒有每家公司的公布日期，
所以日期一律寫「本站取得日」，不寫成公布日。沒有基期（去年同月、上個月）的不算年增、月增，回 None。
"""
import json
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional

KINDS = ("revenue", "quarter")
DAYS = 45                     # 日期清單往回看幾天
SINCE = "2026-12-28"          # my_events.scan 上線、開始逐日記錄的日子；更早公布的只當底稿，沒有取得日


def _growth(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or not b or b <= 0:
        return None
    return round((a - b) / b * 100, 1)


def _item(kind: str, code: str, period: str, d: Dict, names: Dict) -> Dict:
    n = names.get(code) or {}
    out = {"code": code, "name": n.get("name") or d.get("name") or "", "sector": n.get("sector") or "", "period": period}
    if kind == "revenue":
        r = d.get("revenue")
        out.update(revenue=None if r is None else r * 1000, yoy=_growth(r, d.get("ly")), mom=_growth(r, d.get("pm")),
                   streak=d.get("streak") or 0)
    else:
        out.update(eps=d.get("eps"), eps_ly=d.get("eps_ly"))
    return out


def listing(kind: str, day: str = "", names: Optional[Callable[[], Dict]] = None, today: Optional[str] = None) -> Dict:
    """某一天取得的清單；沒有指定日期或那天沒有資料時用最近一天。names 只在有資料時才呼叫。"""
    import my_events
    kind = kind if kind in KINDS else "revenue"
    my_events.ensure_tables()
    today = today or my_events.now().strftime("%Y-%m-%d")
    lo = (date.fromisoformat(today) - timedelta(days=DAYS)).isoformat()
    st = my_events._store()
    with st._conn() as c:
        days: List[Dict] = [{"day": r["seen_on"], "n": int(r["n"])} for r in c.execute(
            "SELECT seen_on, COUNT(*) AS n FROM feed_seen WHERE kind=? AND seen_on>=? AND seen_on<=? GROUP BY seen_on ORDER BY seen_on DESC",
            (kind, lo, today)).fetchall()]
        pick = day if any(x["day"] == day for x in days) else days[0]["day"] if days else None
        rows = [dict(r) for r in c.execute("SELECT code,period,data FROM feed_seen WHERE kind=? AND seen_on=? ORDER BY code",
                                           (kind, pick)).fetchall()] if pick else []
    nm = (names() if names and rows else None) or {}
    checked = (st.get_meta("feed_seen_state") or {}).get(kind)
    return {"kind": kind, "days": days, "day": pick, "checked_at": checked, "since": SINCE,
            "items": [_item(kind, r["code"], r["period"], json.loads(r["data"] or "{}"), nm) for r in rows]}
