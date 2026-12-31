"""提議核准後，自動量前後差異（2026-12-27）。只量、只顯示，不會自動退回。

同意當下記住「程式目前的設定」；之後發現設定真的變了（PR 已部署），就把那天當成分界：
分界日之前最近 20 天是「改之前」，分界日之後是「改之後」，兩邊都滿 5 天才說變好或變差。分界日當天新舊混在一起，不算。
"""
from typing import Dict, List, Optional

from . import history, jobmem, learn_store, registry, starts
from .baseline import _median

MIN_DAYS = 5
WINDOW = 20


def setting(kind: str, item: str, rec: Optional[Dict] = None) -> str:
    """這則提議會改到的設定，現在是什麼。"""
    if kind == "learn" and item == "learn_jobmem":
        return jobmem.MODE
    if kind in ("window", "learn"):
        import freshness
        its = [i for i in registry.ITEMS if i.get("freshness") and (kind == "learn" or i["key"] == item)]
        return "、".join(f"{i['key']} {i.get('publish')} {freshness.fixed_try(i['freshness'])}" for i in its)
    if kind in ("order", "source"):
        return ",".join(s["id"] for s in registry.get(item).get("sources") or [])
    return str((rec or {}).get("pr") or "")          # 放寬檢查規則：程式看不出改了沒有，以回填的 PR 編號為準


def _series(kind: str, item: str) -> List[Dict]:
    """每天一筆 {day, v, hit}，v 越小越好。"""
    if kind == "learn" and item == "learn_jobmem":
        return [{"day": r["day"], "v": float(r.get("real") or 0)} for r in learn_store.daily(jobmem.LEARNER) if r.get("judged")]
    if kind in ("window", "learn"):
        by: Dict[str, List[Dict]] = {}
        for r in learn_store.daily(starts.LEARNER, item if kind == "window" else None):
            by.setdefault(r["day"], []).append(r)
        return [{"day": d, "v": float(sum(r["tries"] for r in rs)), "hit": _median([r["hit"] for r in rs])} for d, rs in sorted(by.items())]
    out = []
    for d, c in sorted(history.daily(item).items()):
        if kind == "loosen":
            if c.get("ck"):
                out.append({"day": d, "v": 100.0 if c["ck"] in ("warn", "fail") else 0.0})
        elif c.get("n"):
            out.append({"day": d, "v": 100.0 * c.get("fail", 0) / c["n"]})
    return out


def _unit(kind: str, item: str):
    if kind == "learn" and item == "learn_jobmem":
        return "平均一天超過記憶體警戒線", "次"
    if kind in ("window", "learn"):
        return "平均一天白試", "次"
    return ("校驗有提醒的日子占", "%") if kind == "loosen" else ("失敗的比例", "%")


def _sum(rows: List[Dict]) -> Optional[Dict]:
    if not rows:
        return None
    hits = [r["hit"] for r in rows if r.get("hit") is not None]
    return {"n": len(rows), "v": round(sum(r["v"] for r in rows) / len(rows), 1), "hit": round(_median(hits)) if hits else None}


def on_decide(rec: Dict, status: str) -> None:
    """站主決定時呼叫：同意就記住目前設定；改回待決定或不採用就清掉。"""
    if status != "approved":
        for k in ("base", "eff_day", "before"):
            rec.pop(k, None)
    elif rec.get("base") is None and rec.get("what"):
        rec["base"] = setting(rec["what"].get("type"), rec["what"].get("item"), {})


def advance(rec: Dict, today: str) -> bool:
    """每天看一次設定變了沒有；變了就記下分界日與「改之前」的數字。有更動回 True。"""
    w = rec.get("what") or {}
    if rec.get("status") != "approved" or rec.get("eff_day") or not w.get("type"):
        return False
    if rec.get("base") is None:                      # 這個功能上線前就同意的：從現在的設定開始看
        rec["base"] = setting(w["type"], w.get("item"), rec)
        return True
    if setting(w["type"], w.get("item"), rec) == rec["base"]:
        return False
    before = _sum([r for r in _series(w["type"], w.get("item")) if r["day"] < today][-WINDOW:])
    rec.update(eff_day=today, before=before)
    return True


def measure(rec: Dict) -> Optional[Dict]:
    """{state, text}；不是「已同意」的提議回 None。"""
    w = rec.get("what") or {}
    if rec.get("status") != "approved" or not w.get("type"):
        return None
    if not rec.get("eff_day"):
        return {"state": "waiting", "text": "前後對照：程式還沒改，改了之後會自動開始量。"}
    b = rec.get("before")
    a = _sum([r for r in _series(w["type"], w.get("item")) if r["day"] > rec["eff_day"]][:WINDOW])
    if not b or b["n"] < MIN_DAYS:
        return {"state": "nobase", "text": f"前後對照：{rec['eff_day']} 改了，但改之前的紀錄只有 {(b or {}).get('n', 0)} 天，比不出來。"}
    if not a or a["n"] < MIN_DAYS:
        return {"state": "collecting", "text": f"前後對照：{rec['eff_day']} 改了，改之後才 {(a or {}).get('n', 0)} 天，滿 {MIN_DAYS} 天才比。"}
    lab, unit = _unit(w["type"], w.get("item"))
    later = (a["hit"] - b["hit"]) if a.get("hit") is not None and b.get("hit") is not None else 0
    gap = max(0.1 * b["v"], 0.05)
    st = "worse" if later > 5 or a["v"] > b["v"] + gap else "better" if a["v"] < b["v"] - gap or later < -5 else "same"
    return {"state": st, "text": f"前後對照：{lab} {b['v']:g} {unit} → {a['v']:g} {unit}"
                                 + (f"，拿到的時間{'晚' if later > 0 else '早'} {abs(later)} 分鐘" if later else "")
                                 + f"（前 {b['n']} 天、後 {a['n']} 天）：{ {'worse': '變差，建議退回', 'better': '變好', 'same': '差不多'}[st]}"}
