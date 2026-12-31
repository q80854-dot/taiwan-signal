"""資料乾淨度：每份資料當天的六項檢查與結論（2026-12-31，OPS-1231-ENGINE-TUNE）。

只把已經存在的紀錄整理成一張表：抓取紀錄、新鮮度、數字校驗、資料引擎、跨處核對、欄位紀錄。不連外、不改任何數字、不擋掃描。
每項只有三種結果：通過、有疑問、未核對。沒有做的檢查一律寫「未核對」，不當成通過。
結論：任一項有疑問＝有疑問；資料還沒到＝未取得；六項都通過＝乾淨；其餘＝尚未核對。
"""
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import registry, shapes

logger = logging.getLogger(__name__)
CHECKS = (("source", "來源"), ("date", "資料日"), ("full", "完整"), ("shape", "格式"), ("value", "內容"), ("cross", "兩處比對"))
STATE_ZH = {"clean": "乾淨", "doubt": "有疑問", "partial": "尚未核對", "missing": "未取得"}
PASS, WARN, SKIP, NONE = "pass", "warn", "skip", "none"            # none 只用在資料日：應有的資料還沒到
# 多久內的紀錄算數（日曆日）
_FRESH_DAYS = {"intraday": 5, "daily": 5, "weekly": 14, "monthly": 45, "quarterly": 120, "event": 45, "yearly": 400}
# 數字核對（content_audit）的規則字首 → 哪份資料；cross_check 的項目 → 哪份資料
_AUDIT = {"monthly_revenue": (("R",), "revenue"), "financials": (("F", "B"), "income"), "valuation": (("V",), "valuation"),
          "valuation_otc": (("V",), "valuation")}
_CROSS = {"monthly_revenue": "revenue", "inst": "inst", "tse_quote": "close", "otc_quote": "close"}
_ENGINE_ITEM = {"tdcc": ("tdcc",), "financials": ("income_tse", "income_otc"), "sector_index": ("sector_index",)}


def _r(st: str, why: str) -> Dict:
    return {"st": st, "why": why}


def _worst(rs: List[Dict], none: str) -> Dict:
    """多個結果合成一個：有疑問優先，其次有一項沒核對就不算通過。"""
    if not rs:
        return _r(SKIP, none)
    for st in (WARN, SKIP):
        hit = [r for r in rs if r["st"] == st]
        if hit:
            return _r(st, "；".join(dict.fromkeys(r["why"] for r in hit[:3])))
    return _r(PASS, "；".join(dict.fromkeys(r["why"] for r in rs[:3])))


def source(it: Dict, recent: List[Dict], since: float) -> Dict:
    srcs = {s["id"]: s for s in it["sources"]}
    rows = sorted((r for r in recent if r.get("src") in srcs and (r.get("at") or 0) >= since), key=lambda r: r["at"])
    good = [r for r in rows if r.get("st") in ("ok", "stale")]
    if not good:
        return _r(SKIP, "近期沒有成功的抓取紀錄")
    s = srcs[good[-1]["src"]]
    if rows[-1].get("st") in ("blocked", "bad", "invalid"):
        return _r(WARN, "最近一次拿到的是驗證頁或格式不對的內容，沒有採用")
    if s.get("domain") == "local":
        return _r(SKIP, f"目前用{s['name']}")
    if s["tier"] != "official":
        return _r(SKIP, f"主要來源 {s['name']} 不是官方") if it["sources"][0]["id"] == s["id"] else _r(WARN, f"目前用備援來源 {s['name']}")
    return _r(PASS, f"{s['name']}（{s['host']}）")


def data_date(row: Dict, eng: List[Dict], chk: List[Dict]) -> Dict:
    st, d = row.get("status"), row.get("date")
    if st == "ok":
        return _r(PASS, f"資料日 {d}")
    if st == "late":
        return _r(NONE, f"應為 {row.get('expected')}，目前是 {d or '無'}")
    if st == "abnormal":
        return _r(WARN, f"資料日期異常：{d}")
    if st == "unknown":
        return _r(SKIP, "休市表無法確定，不判斷")
    rs = [_r({"pass": PASS, "warn": WARN, "fail": WARN}.get(c["status"], SKIP), c["detail"]) for c in chk if "日期" in c["check"]]
    if not rs:
        rs = [_r(PASS, f"{e['name']}資料日 {e['date']}") for e in eng if e.get("date")]
    return _worst(rs, "沒有可對照的應有日期")


def full(eng: List[Dict]) -> Dict:
    rs = []
    for e in eng:
        st = e["status"]
        rs.append(_r(PASS, f"{e['name']} {e.get('date') or ''} 到齊".replace("  ", " ")) if st == "complete" else
                  _r(WARN, f"{e['name']}少 {e['miss']} 筆" if e["miss"] else f"{e['name']}不完整" + (f"（{e['note']}）" if e["note"] else ""))
                  if st in ("gaps", "partial") else _r(SKIP, f"{e['name']}還在收件或無法判定"))
    return _worst(rs, "這份資料沒有應有清單")


def value(chk: List[Dict], eng: List[Dict], audit: List[Dict]) -> Dict:
    cs = [c for c in chk if not any(w in c["check"] for w in ("日期", "跨來源", "耗時"))]
    done = [c for c in cs if c["status"] in ("pass", "warn", "fail")]
    bad = [c for c in done if c["status"] != "pass"]
    rs = [_r(WARN, "；".join(f"{c['check']}：{c['detail']}" for c in bad[:2]))] if bad else [_r(PASS, f"{len(done)} 項數字檢查通過")] if done else []
    for e in eng:
        if e.get("rules") in ("gaps", "partial"):
            rs.append(_r(WARN, f"{e['name']}的內容檢查有提醒"))
        elif e.get("rules") == "complete":
            rs.append(_r(PASS, f"{e['name']}內容檢查通過"))
    return _worst(rs + audit, "沒有設定數字檢查")


def cross(rs: List[Dict]) -> Dict:
    """兩處比對：有任何一種比過而且一致就算通過（沒比成的另外寫出來），有一種不一致就是有疑問。"""
    ok, bad = [r for r in rs if r["st"] == PASS], [r for r in rs if r["st"] == WARN]
    return _worst(bad or ok or rs, "沒有第二處可以比")


def verdict(ck: Dict[str, Dict]) -> str:
    sts = [c["st"] for c in ck.values()]
    return "doubt" if WARN in sts else "missing" if NONE in sts else "clean" if all(s == PASS for s in sts) else "partial"


# ── 取得已存的紀錄 ──
def _engine(today: str) -> Dict[str, List[Dict]]:
    """資料引擎每份資料最近一天的完整性結果：項目 → [{name, date, status, miss, note, rules}]。"""
    from engine import catalog, checks, store as es
    import macro_official as mo
    out: Dict[str, List[Dict]] = {}
    lo = (date.fromisoformat(today) - timedelta(days=45)).isoformat()
    seen = set()
    for r in es.days(400):
        ds = catalog.DATASETS.get(r["dataset"])
        # 當天沒公布或還在收的那一筆不代表沒核對過：往前找最近一次有結論的
        if not ds or ds.key in seen or r["data_date"] < lo or r["status"] in ("not_published", "error", "collecting", "provisional"):
            continue
        seen.add(ds.key)
        out.setdefault(ds.item, []).append({"name": ds.name, "date": r["data_date"], "status": r["status"], "miss": int(r.get("n_missing") or 0),
                                            "note": "", "rules": ((r["detail"] or {}).get("rules") or {}).get("status")})
    last = (checks.snapshot().get("last") or {})
    if str(last.get("at") or "")[:10] >= (date.fromisoformat(today) - timedelta(days=5)).isoformat():
        its = last.get("items") or {}
        pairs = [(k, x) for k, xs in _ENGINE_ITEM.items() for x in xs] + [(mo.SOURCES[v[3]]["item"], f"macro_{k}") for k, v in mo.SERIES.items()]
        for item, x in pairs:
            e = its.get(x)
            if e:
                out.setdefault(item, []).append({"name": e.get("name") or x, "date": e.get("data_date"), "status": e.get("status"), "rules": None,
                                                 "miss": int(e.get("n_missing") or 0), "note": "；".join((e.get("notes") or [])[:1])})
    return out


def _elsewhere(now: float) -> Dict[str, Dict[str, List[Dict]]]:
    """content_audit、cross_check 已存的結果：{"value": {項目: [...]}, "cross": {項目: [...]}}。"""
    import content_audit
    import cross_check
    from state_store import store
    val: Dict[str, List[Dict]] = {}
    crs: Dict[str, List[Dict]] = {}
    a = store.get_meta(content_audit.DAILY_KEY)
    if isinstance(a, dict) and now - float(a.get("at") or 0) < 5 * 86400:
        for item, (pre, base) in _AUDIT.items():
            n = int((a.get("checked") or {}).get(base) or 0)
            cs = [(content_audit.RULES[k][1], int(c["n"])) for k, c in (a.get("counts") or {}).items() if k in content_audit.RULES and k.startswith(pre)]
            bad, tip = (sum(x for act, x in cs if (act == content_audit.HOLD) is hold) for hold in (True, False))      # 只是提醒的規則不算有疑問
            if n:
                val.setdefault(item, []).append(_r(WARN, f"公式核對有 {bad} 筆對不上") if bad else
                                                _r(PASS, f"公式核對 {n} 家都對得上" + (f"，另有 {tip} 筆提醒" if tip else "")))
    c = cross_check.view()
    if c and now - float(c.get("at") or 0) < 5 * 86400:
        by = {r["key"]: r for r in c["rows"]}
        for item, k in _CROSS.items():
            r = by.get(k)
            if r:
                crs.setdefault(item, []).append(_r(WARN, f"{r['name']}：{r['n_bad']} 檔不一致") if r["n_bad"] else
                                                _r(SKIP, r["skip"]) if r["skip"] else _r(PASS, f"{r['name']}，{r['checked']} 檔一致"))
    return {"value": val, "cross": crs}


def board(items: List[Dict], cross_now: Dict[str, Dict], recon: Optional[Dict], now: Optional[float] = None) -> Dict:
    """items：monitor 已整理好的每份資料（要有 key、status、date、expected、checks、_recent）。"""
    now = now or time.time()
    today = datetime.fromtimestamp(now, timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    try:
        eng = _engine(today)
    except Exception as e:
        logger.warning(f"資料乾淨度 引擎紀錄：{type(e).__name__}")
        eng = {}
    try:
        els = _elsewhere(now)
    except Exception as e:
        logger.warning(f"資料乾淨度 核對紀錄：{type(e).__name__}")
        els = {"value": {}, "cross": {}}
    tab = shapes.table()
    out = []
    for row in items:
        k, it = row["key"], registry.get(row["key"])
        days = _FRESH_DAYS.get(it.get("cadence"), 5)
        chk, e = row.get("checks") or [], eng.get(k) or []
        crs = list(els["cross"].get(k) or [])
        c = cross_now.get(k)
        if c:
            say = {"pass": "一致", "skip": "沒有共同欄位可比"}.get(c["status"], "不一致")
            crs.append(_r({"pass": PASS, "skip": SKIP}.get(c["status"], WARN), f"{c['date']} 兩個來源{say}"))
        if k == "ohlcv" and recon and recon.get("checked"):
            crs.append(_r(WARN if recon["diff"] else PASS, f"掃描時和官方收盤核對 {recon['checked']} 檔，{recon['diff']} 檔不同"))
        ck = {"source": source(it, row.get("_recent") or [], now - days * 86400), "date": data_date(row, e, chk), "full": full(e),
              "shape": shapes.judge(k, tab, (date.fromisoformat(today) - timedelta(days=days)).isoformat()),
              "value": value(chk, e, els["value"].get(k) or []), "cross": cross(crs)}
        out.append({"key": k, "name": row["name"], "state": verdict(ck), "checks": [dict(ck[x], key=x, name=n) for x, n in CHECKS],
                    "n_pass": sum(c["st"] == PASS for c in ck.values())})
    order = {"doubt": 0, "missing": 1, "partial": 2, "clean": 3}
    out.sort(key=lambda r: (order[r["state"]], -r["n_pass"]))
    return {"rows": out, "counts": {s: sum(r["state"] == s for r in out) for s in STATE_ZH}, "names": STATE_ZH}
