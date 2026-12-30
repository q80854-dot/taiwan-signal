"""學習卡（2026-12-27）：每一種學習一張，寫明跟哪個固定做法比、用什麼數字比、要累積多少才能下結論。

CARDS 是先登記的規則：要改門檻或指標就改這裡並走 PR，不可看了結果再改。
狀態只有三種：累積中（樣本不足，或還沒有東西可比，一律不下結論）、可提案（達到登記的贏法）、沒贏（樣本夠了但沒有比較好）。
可提案也只是列入提議；核准、開 PR、部署之後才會真的改，改完由 effect.py 自動量前後差異。
"""
import logging
from typing import Callable, Dict, List, Optional

from . import baseline, incidents, jobmem, learn_store, planner, registry, starts

logger = logging.getLogger(__name__)
NEED_DAYS = 20
STATE_ZH = {"collecting": "還在累積", "ready": "可提案", "lost": "沒贏", "unknown": "無法讀取"}

CARDS = (
    {"key": "publish", "name": "公布時間", "learns": "每份資料實際上幾點拿得到", "need": NEED_DAYS, "unit": "個交易日",
     "fixed": "程式裡寫死的公布時間", "metric": "猜的時間和實際差幾分鐘，越少越好",
     "win": "滿 20 個交易日，而且通常比固定的少差 5 分鐘以上"},
    {"key": "start", "name": "幾點開始抓", "learns": "每份資料從幾點開始試才不會白試", "need": NEED_DAYS, "unit": "個交易日",
     "fixed": "固定的開始時間，之後每 5 分鐘試一次", "metric": "白試幾次，越少越好，而且不能比較晚拿到",
     "win": "滿 20 個交易日，白試少 4 成以上，晚拿到的日子最多 1 天"},
    {"key": "jobmem", "name": "每個工作吃多少記憶體", "learns": "哪個工作會把記憶體吃滿", "need": NEED_DAYS, "unit": "天",
     "fixed": "開跑前已經用到 60% 就當作會超過", "metric": "猜錯幾次（猜會超過卻沒有，加上沒猜到），越少越好",
     "win": "滿 20 天、真的超過至少 5 次，猜錯比固定做法少、漏掉的不增加，而且 9 成以上的用量在預估內"},
    {"key": "range", "name": "數字的正常範圍", "learns": "檔數、比率平常在哪個範圍", "need": baseline.WINDOW, "unit": "個有紀錄的日子",
     "fixed": "目前沒有", "metric": "你標「誤報」的次數，越少越好", "win": "還沒有可以對照的固定做法，不判斷輸贏"},
    {"key": "order", "name": "來源快慢排名", "learns": "同一份資料先問哪個來源比較好", "need": 30, "unit": "次（每個來源）",
     "fixed": "程式裡寫的來源順序", "metric": "成功率、拿到新日期的比例和速度合成的分數",
     "win": "每個來源各滿 30 次，後面的來源分數高出 0.2 以上"},
)


def _med(xs) -> Optional[float]:
    return baseline._median(list(xs)) if xs else None


def _hm(m: int) -> str:
    return planner._hm(int(m))


def _publish(rows: List[Dict], **_) -> Dict:
    xs = [r for r in rows if r.get("median") is not None and r.get("pub") is not None]
    have = len({r["day"] for r in xs})
    if not xs:
        return {"have": 0, "lines": [f"每份資料先收集 {starts.MIN_DAYS} 個交易日，之後才開始比。"]}
    lw, fw = _med([abs(r["hit"] - r["median"]) for r in xs]), _med([abs(r["hit"] - r["pub"]) for r in xs])
    return {"have": have, "win": lw <= fw - 5, "lines": [f"通常差幾分鐘：學到的 {lw:.0f} 分、固定的 {fw:.0f} 分。"]}


def _start(rows: List[Dict], **_) -> Dict:
    ready = [r for r in rows if r.get("start") is not None]
    xs = [r for r in ready if not r.get("unk")]
    more = []
    for it in registry.ITEMS:
        if not it.get("freshness") or it["cadence"] != "daily":
            continue
        hits = [h[1] for h in (planner._load().get(it["key"]) or []) if planner.usable(h)]
        ln = starts.learned(hits)
        import freshness
        more.append(f"{it['name']}：現在 {freshness.first_try(it['freshness'])} 開始，"
                    + (f"學到的是 {_hm(ln['start'])}" if ln else f"還在累積（{len(hits)}／{starts.MIN_DAYS} 天）"))
    if not ready:
        days = len({r["day"] for r in rows})
        ln = [f"每份資料先收集 {starts.MIN_DAYS} 個交易日，之後才開始比。"]
        if days:
            ln.append(f"固定做法目前平均一天白試 {sum(r['fb'] for r in rows) / days:.0f} 次。")
        return {"have": 0, "lines": ln, "more": more}
    fb, lb = sum(r["fb"] for r in xs), sum(r["lb"] for r in xs)
    late = [r for r in xs if r["late"]]
    late_days = len({r["day"] for r in late})
    lines = [f"白試次數：學到的 {lb} 次、固定的 {fb} 次。",
             f"因為開始得太晚而晚拿到：{late_days} 天" + (f"，最多晚 {max(r['late'] for r in late)} 分鐘。" if late else "。")]
    if len(ready) > len(xs):
        lines.append(f"另有 {len(ready) - len(xs)} 次在固定時間第一次試就拿到，更早有沒有還不知道，不算輸贏。")
    return {"have": len({r["day"] for r in xs}), "win": bool(fb) and lb <= 0.6 * fb and late_days <= 1, "lines": lines, "more": more}


def _jobmem(rows: List[Dict], **_) -> Dict:
    t = {k: sum(int(r.get(k) or 0) for r in rows) for k in
         ("runs", "est", "cover", "judged", "real", "l_false", "l_miss", "f_false", "f_miss")}
    more = [f"{x['job']}：最多約再吃 {x['p95']:.0f} MB（{x['n']} 次）" for x in jobmem.top()]
    if not t["judged"]:
        return {"have": 0, "lines": [f"每個工作先量 {jobmem.MIN_RUNS} 次，之後才開始猜。"
                                     + (f"目前量到 {t['runs']} 次。" if t["runs"] else "")], "more": more}
    lw, fw = t["l_false"] + t["l_miss"], t["f_false"] + t["f_miss"]
    cover = 100.0 * t["cover"] / t["est"] if t["est"] else 0.0
    lines = [f"猜了 {t['judged']} 次，真的超過 {t['real']} 次。猜錯：學到的 {lw} 次、固定的 {fw} 次。",
             f"實際用量在預估內的有 {cover:.0f}%。"]
    enough = t["real"] >= 5
    if not enough:
        lines.append("真的超過至少要遇到 5 次，才比得出來。")
    return {"have": len([r for r in rows if r.get("judged")]), "enough": enough, "lines": lines, "more": more,
            "win": lw < fw and t["l_miss"] <= t["f_miss"] and cover >= 90}


def _range(rows, daily=None, **_) -> Dict:
    n = max([sum(1 for c in days.values() if c.get("m")) for days in (daily or {}).values()] or [0])
    fa = sum(incidents.false_alarm_rules().values())
    return {"have": n, "enough": False, "lines": [f"你標過 {fa} 次誤報。還沒有固定做法可以對照，不能說有沒有比較準。"]}


def _order(rows, items=None, **_) -> Dict:
    best, win, lines = 0, False, []
    for i in items or []:
        rs = (i.get("ranking") or {}).get("rows") or []
        for a in rs:
            for b in rs:
                if b["order"] > a["order"] and a["tier"] == b["tier"] and a["stats"] and b["stats"]:
                    n = min(a["stats"]["n"], b["stats"]["n"])
                    best = max(best, n)
                    if n >= 30 and b["stats"]["score"] - a["stats"]["score"] > planner.SWAP_GAP:
                        win = True
                        lines.append(f"{i['name']}：「{b['name']}」{b['stats']['score']} 分，排在前面的「{a['name']}」{a['stats']['score']} 分。")
    return {"have": best, "win": win, "lines": lines or ["同等級的兩個來源都要有足夠紀錄才能比；重開機後重新累積。"]}


_EVAL: Dict[str, Callable] = {"publish": _publish, "start": _start, "jobmem": _jobmem, "range": _range, "order": _order}
_LEARNER = {"publish": starts.LEARNER, "start": starts.LEARNER, "jobmem": jobmem.LEARNER}


def judge(card: Dict, r: Dict) -> str:
    """樣本不足或還沒有東西可比＝累積中；夠了才分可提案、沒贏。"""
    if r["have"] < card["need"] or not r.get("enough", True):
        return "collecting"
    return "ready" if r.get("win") else "lost"


def build(items: Optional[List[Dict]] = None, daily: Optional[Dict] = None) -> List[Dict]:
    out, rows = [], {}
    for c in CARDS:
        ln = _LEARNER.get(c["key"])
        try:
            if ln and ln not in rows:
                rows[ln] = learn_store.daily(ln)
            r = _EVAL[c["key"]](rows.get(ln) or [], items=items, daily=daily)
            st = judge(c, r)
        except Exception as e:
            logger.warning(f"學習卡 {c['key']}：{type(e).__name__}: {e}")
            r, st = {"have": None, "lines": ["紀錄暫時無法讀取，稍後再看。"]}, "unknown"
        out.append({**c, "have": r["have"], "state": st, "state_zh": STATE_ZH[st], "lines": r["lines"], "more": r.get("more") or []})
    return out
