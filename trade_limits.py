"""交易限制清單（2026-12-28，決策 CONTENT-1228-TRADE-LIMITS）：處置、注意、變更交易、暫停交易、停資停券，一頁看完。

只把 market_extras 已經抓好的官方名單整理成畫面要的樣子，不另外連線、不存檔、不影響掃描排除名單。
- 權證與可轉債另外計數，不列在清單裡（官方名單裡有）。
- 哪個市場的來源這次沒讀到，寫在該類的 fail：空的清單只有在 fail 也是空的時候才代表「沒有」。
"""
import re
from typing import Dict, List, Optional

from stock_events import parse_period

_STOCK = re.compile(r"^(\d{4}|00\d{2,4}[A-Z]?)$")
_EVERY = re.compile(r"每(.{1,4}?)分鐘撮合")
_CN = {"二": 2, "五": 5, "十": 10, "二十": 20, "二十五": 25, "三十": 30, "四十五": 45, "六十": 60}
# 類別 → (名稱, {負責的來源: 市場})；來源名稱同 market_extras.build_flags
KINDS = {
    "disposal": ("處置", {"上市處置注意": "上市", "上櫃處置注意": "上櫃"}),
    "attention": ("注意", {"上市處置注意": "上市", "上櫃處置注意": "上櫃"}),
    "halt": ("暫停交易", {"暫停交易": "上市", "上櫃變更交易": "上櫃", "上櫃暫停交易": "上櫃"}),
    "altered": ("變更交易", {"變更交易": "上市", "上櫃變更交易": "上櫃"}),
    "margin_stop": ("停資停券", {"停資停券": "上市"}),
}


def every(text) -> Optional[int]:
    """處置措施裡的撮合間隔（分鐘）。「約每二分鐘」「約每25分鐘」；認不得回 None。"""
    m = _EVERY.search(str(text or ""))
    if not m:
        return None
    t = m[1].strip()
    return int(t) if t.isdecimal() else _CN.get(t)


def _item(code, name, mk, a=None, b=None, today="", **x) -> Dict:
    o = {"code": code, "name": name or "", "market": mk, "from": a, "to": b}
    if a and a[:10] > today:
        o["next"] = True                       # 已公告、還沒開始
    o.update({k: v for k, v in x.items() if v not in (None, "", False)})
    return o


def view(f: Dict, today: str) -> List[Dict]:
    names = f.get("names") or {}
    bad = {str(e).split(":", 1)[0].strip() for e in (f.get("errors") or [])}
    nm = lambda c: (names.get(c) or ["", None])
    rows: Dict[str, List[Dict]] = {k: [] for k in KINDS}
    for key, mk in (("twse_disposal", "TSE"), ("otc_disposal", "OTC")):
        for c, d in (f.get(key) or {}).items():
            a, b = parse_period(d.get("period"))
            if b and b < today:
                continue
            rows["disposal"].append(_item(c, d.get("name"), mk, a, b, today, reason=d.get("reason"), measures=d.get("measures"),
                                          every=every(d.get("detail")), detail=d.get("detail"), period=None if a else d.get("period")))
    for key, mk in (("twse_attention", "TSE"), ("otc_attention", "OTC")):
        for c, d in (f.get(key) or {}).items():
            rows["attention"].append(_item(c, d.get("name"), mk, reason=d.get("reason"), date=parse_period(d.get("period"))[0]))
    for c, d in (f.get("halt") or {}).items():
        n, mk = nm(c)
        rows["halt"].append(_item(c, n, mk, d.get("from") if d.get("since") is not False else None, d.get("to"), today))
    info = f.get("altered_info") or {}
    for c in f.get("altered") or []:
        n, mk = nm(c)
        i = info.get(c) or {}
        rows["altered"].append(_item(c, n, mk, every=i.get("every"), managed=i.get("managed")))
    for key in ("margin_stop", "margin_stop_next"):
        for c, d in (f.get(key) or {}).items():
            if d.get("to") and str(d["to"]) >= today:
                rows["margin_stop"].append(_item(c, nm(c)[0], "TSE", d.get("from"), d.get("to"), today, reason=d.get("reason")))
    out = []
    for k, (label, src) in KINDS.items():
        L = [r for r in rows[k] if _STOCK.match(r["code"])]
        L.sort(key=lambda r: (bool(r.get("next")), r["from"] or "" if r.get("next") else r["to"] or "9999", r["code"]))
        g = {"key": k, "label": label, "items": L, "others": len(rows[k]) - len(L),
             "fail": sorted({m for s, m in src.items() if s in bad})}
        asof = (f.get("key_dates") or {}).get(k)
        if asof and asof != f.get("date"):
            g["as_of"] = asof
        out.append(g)
    return out
