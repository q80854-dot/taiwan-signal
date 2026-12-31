"""學習提議與站主決定（2026-12-25 v2）。「一代比一代聰明」的升級管道，但正式環境不自己改程式：

  系統從資料學 → 提出提議（附依據數字與預期效果）→ 站主在監控頁按「同意」或「不採用」並可寫備註
  → 同意的由開發者開 PR、跑測試、在部署時段合併（PR 編號回填）→ 下一輪再看指標有沒有變好；不好就回退 PR。

提議來源（全部規則式、可解釋）：
  order    來源排名：同層級（官方對官方、第三方對第三方）的後順位分數明顯較高且樣本夠（planner.ranking）
  window   公布時間：近 N 個交易日實際到齊時間的中位數和程式設定差 30 分鐘以上（planner.window）
  loosen   檢查規則：同一項資料的校驗被站主標「誤報」2 次以上 → 提議放寬（學出來的範圍已自動放寬一級）
  learn    學習卡達到先登記的贏法（cards.py）→ 提議改用學到的做法
  source   接第二來源：單一來源的資料近期失敗 2 天以上，且有已查證的合法候選來源（registry.CANDIDATES）
同意之後由 effect.py 自動量改動前後的差異（程式設定真的變了才開始量）。
決定存 meta crawler_proposals（上限 100 筆），只有站主能寫。提議本身每次即時算，條件消失就不再出現（已決定的保留紀錄）。
"""
import hashlib
import threading
import time
from typing import Dict, List, Optional

from . import effect, incidents, ledger, planner, registry

MAX = 100
STATUS_ZH = {"pending": "待決定", "approved": "已同意（等 PR）", "rejected": "不採用", "applied": "已套用"}
TYPE_ZH = {"order": "調換來源順序", "window": "調整試抓時間", "loosen": "放寬檢查規則", "source": "接上第二來源", "learn": "改用學到的做法", "stop": "停用來源"}
_lock = threading.Lock()
_mem = {"loaded": False, "v": {}}


def pid(kind: str, item: str, core: str) -> str:
    return hashlib.sha1(f"{kind}|{item}|{core}".encode("utf-8"), usedforsecurity=False).hexdigest()[:10]


def _decisions() -> Dict:
    with _lock:
        if not _mem["loaded"]:
            try:
                from state_store import store
                v = store.get_meta("crawler_proposals") or {}
                _mem["v"], _mem["ok"] = (v if isinstance(v, dict) else {}), True
            except Exception:
                _mem["v"], _mem["ok"] = {}, False
            _mem["loaded"] = True
        return {k: dict(v) for k, v in _mem["v"].items()}


def decide(prop_id: str, status: str, note: str = "", pr: Optional[int] = None, snapshot: Optional[Dict] = None) -> Dict:
    if status not in ("approved", "rejected", "pending"):
        raise ValueError("status")
    with _wlock:                       # 讀-改-寫整段排隊（12/26 健檢）
        return _decide(prop_id, status, note, pr, snapshot)


_wlock = threading.Lock()


def _decide(prop_id: str, status: str, note: str, pr: Optional[int], snapshot: Optional[Dict]) -> Dict:
    d = _decisions()
    rec = dict(d.get(prop_id) or {})
    rec.update({"status": status, "note": str(note or "")[:300], "at": time.time()})
    if pr:
        rec["pr"] = int(pr)
    if snapshot:
        rec["what"] = {k: snapshot.get(k) for k in ("type", "item", "item_name", "text", "evidence")}
    effect.on_decide(rec, status)
    d[prop_id] = rec
    if len(d) > MAX:
        for k in sorted(d, key=lambda k: d[k].get("at") or 0)[:len(d) - MAX]:
            d.pop(k, None)
    with _lock:
        _mem["v"] = d
    from state_store import store
    store.set_meta("crawler_proposals", d)
    ledger.event("decide", f"站主{STATUS_ZH.get(status, status)}提議：{(snapshot or {}).get('text') or prop_id}")
    return rec


_eff_day = {"v": ""}


def track_effect(today: str) -> None:
    """freshness.job_poll 每輪呼叫，一天做一次：看已同意的提議有沒有真的改了，改了就開始量。"""
    if _eff_day["v"] == today:
        return
    with _wlock:
        d = _decisions()
        if not _mem.get("ok", True):                 # 舊決定讀不到：下一輪再試，不用空的蓋掉
            return
        if any([effect.advance(rec, today) for rec in d.values()]):
            with _lock:
                _mem["v"] = d
            from state_store import store
            store.set_meta("crawler_proposals", d)
        _eff_day["v"] = today


def _effect(rec: Dict) -> Optional[Dict]:
    try:
        return effect.measure(rec)
    except Exception:
        return {"state": "unknown", "text": "前後對照：紀錄暫時無法讀取。"}


def build(items: List[Dict], incs: Optional[List[Dict]] = None, cards: Optional[List[Dict]] = None, rev: Optional[Dict] = None) -> Dict:
    out: List[Dict] = []
    for r in (rev or {}).get("rows") or []:
        if r["state"] == "bad":
            out.append({"type": "stop", "item": "review_" + r["key"], "item_name": f"{r['name']}（{r['use']}）",
                        "text": f"「{r['name']}」用在{r['use']}的資料審查不合格，建議停用或換來源",
                        "evidence": f"近 {r['days']} 天和官方比 {r['n']:,} 筆，{r['bad']:,} 筆不同（{r['rate']}%）；對照：{r['basis']}",
                        "effect": "停用後，官方也抓不到時會顯示「—」，不再用這個來源補", "core": "stop"})
    for c in cards or []:
        if c["state"] == "ready" and c["key"] in ("start", "jobmem"):       # 公布時間、來源順序有逐項的提議，不重複
            out.append({"type": "learn", "item": "learn_" + c["key"], "item_name": c["name"],
                        "text": f"「{c['name']}」學到的做法已經比固定做法好，建議改用",
                        "evidence": " ".join(c["lines"]), "effect": f"現在是{c['fixed']}；改了之後會自動量前後差異", "core": "v1"})
    for i in items:
        rk = i.get("ranking") or {}
        if rk.get("suggest"):
            rows = {r["name"]: r for r in rk.get("rows") or []}
            ev = "；".join(f"{n}：{(r.get('stats') or {}).get('n', 0)} 次、成功率 {round(100 * (r.get('stats') or {}).get('success', 0))}%、"
                           f"分數 {(r.get('stats') or {}).get('score', '—')}" for n, r in rows.items() if r.get("stats"))
            out.append({"type": "order", "item": i["key"], "item_name": i["name"], "text": rk["suggest"], "evidence": ev,
                        "effect": "主來源失敗時少等一輪逾時，資料更快到齊", "core": rk["suggest"].split("（")[0]})
        ln = i.get("learned") or {}
        if ln.get("suggest"):
            out.append({"type": "window", "item": i["key"], "item_name": i["name"], "text": ln["suggest"],
                        "evidence": f"近 {ln.get('days')} 個交易日到齊時間：P10 {ln.get('p10')}、中位數 {ln.get('p50')}、P90 {ln.get('p90')}；程式設定 {i.get('publish') or '—'}",
                        "effect": "少做「還沒公布」的空抓，或更早拿到資料", "core": f"{ln.get('p50')}"})
    fa = incidents.false_alarm_rules()
    for x in incs or []:
        if x["source"] == "_validate" and fa.get(x["id"], 0) >= 2:
            out.append({"type": "loosen", "item": x["item"], "item_name": x["item_name"],
                        "text": f"「{x['item_name']}」的校驗被標誤報 {fa[x['id']]} 次，建議檢討規則門檻",
                        "evidence": f"最近一次：{x.get('err') or '—'}", "effect": "減少誤報，站主只看到真正要處理的事",
                        "core": "loosen"})
    seen_src = set()
    for x in incs or []:
        it = registry.get(x["item"])
        if x["source"] in ("_validate", "_reconcile") or x["item"] in seen_src or registry.independent_backup(it):
            continue
        c = registry.CANDIDATES.get(x["item"]) or []
        if x["days"] >= 2 and c and "沒有找到" not in c[0]:
            seen_src.add(x["item"])
            out.append({"type": "source", "item": x["item"], "item_name": x["item_name"],
                        "text": f"「{x['item_name']}」只有一個來源，近 {x['days']} 天有失敗，建議接上第二來源：{c[0]}",
                        "evidence": f"{x['source_name']} 累計 {x['count']} 次失敗，原因：{x.get('err') or x['kind']}",
                        "effect": "主來源壞掉時仍有資料（照實標來源與日期）", "core": c[0][:40]})
    dec = _decisions()
    live = set()
    for p in out:
        p["id"] = pid(p["type"], p["item"], p.pop("core"))
        live.add(p["id"])
        d = dec.get(p["id"]) or {}
        p["status"] = d.get("status") or "pending"
        p["status_zh"] = STATUS_ZH[p["status"]]
        p["type_zh"] = TYPE_ZH[p["type"]]
        p["decided_at"], p["note"], p["pr"] = d.get("at"), d.get("note"), d.get("pr")
        p["after"] = _effect(d)
    decided = []
    for k, d in dec.items():
        if k in live or d.get("status") == "pending":
            continue
        w = d.get("what") or {}
        decided.append({"id": k, "type": w.get("type"), "type_zh": TYPE_ZH.get(w.get("type"), "提議"),
                        "item": w.get("item"), "item_name": w.get("item_name") or "—", "text": w.get("text") or "（條件已消失）",
                        "evidence": w.get("evidence"), "status": d.get("status"), "status_zh": STATUS_ZH.get(d.get("status"), "—"),
                        "decided_at": d.get("at"), "note": d.get("note"), "pr": d.get("pr"), "after": _effect(d), "gone": True})
    decided.sort(key=lambda x: -(x["decided_at"] or 0))
    return {"open": [p for p in out if p["status"] == "pending"],
            "decided": [p for p in out if p["status"] != "pending"] + decided[:20]}


def find(prop_id: str, items: List[Dict], incs: List[Dict], cards: Optional[List[Dict]] = None,
         rev: Optional[Dict] = None) -> Optional[Dict]:
    b = build(items, incs, cards, rev)
    for p in b["open"] + b["decided"]:
        if p["id"] == prop_id:
            return p
    return None


def reset() -> None:
    with _lock:
        _mem.update({"loaded": True, "v": {}, "ok": True})
    _eff_day["v"] = ""
