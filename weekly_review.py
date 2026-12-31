"""2026-12-27 每週學習摘要與策略提案卡（總帳 20；只有站主看得到）。

每週六由系統自己整理：預先登錄的實驗走到哪、近期表現有沒有偏離長期、分數有沒有鑑別力、因子有沒有變化。
達到條件的才列成「提案卡」。提案卡只是待辦：站主按「同意研究」或「不採用」都只記下決定，
不會改任何策略常數、選股、評分或風控；真的要改仍要走核准、PR、測試、部署（DECISION_LOG／CHANGE_CONTROL）。

判定全部沿用既有研究模組的規則（experiments 的樣本外判定與 Holm 校正、learning 的訊號日叢集拔靴），這裡不另立門檻去放寬。
"""
import gc
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
KEY = "weekly_review"
DECIDE_KEY = "weekly_review_decisions"
KEEP_WEEKS = 12
RECENT_DAYS = 20            # 近期＝最近 20 個「已結算完整」的訊號日
DAY_DONE = 0.9              # 當天做多候選至少 9 成定案才算完整（剛發出的日子只有先停損的會定案，直接拿來比會偏差）
MIN_N = 30
VERDICT_ZH = {"supported": "支持", "not_supported": "不支持", "inconclusive": "尚無法判定", "insufficient": "樣本不足",
              "exploratory_only": "探索期", "fragile": "不穩健", "tail_dependent": "靠少數極端值",
              "not_significant_after_holm": "多重比較校正後不顯著",
              "overlap_unconfirmed": "考慮跨日重疊後證據不足", "replaced": "改看新的實驗"}
STATUS_ZH = {"approved": "同意研究", "rejected": "不採用", "pending": "待決定"}


def _store():
    from state_store import store
    return store


def week_id(now: Optional[datetime] = None) -> str:
    y, w, _ = (now or datetime.now(TPE)).isocalendar()
    return f"{y}-W{w:02d}"


def _read(key: str, default):
    st, v = _store().read_meta(key)
    if st == "error":
        raise RuntimeError(f"{key} 讀取失敗")
    return v if isinstance(v, type(default)) else default


def _experiments() -> List[Dict]:
    import experiments
    from experiment_looks import LOOK_DAYS
    out = []
    for ev in experiments.report().get("experiments") or []:
        o = ev.get("oos") or {}
        est, lo, hi = experiments._primary_oos(ev)
        t = ev.get("type")
        n = o.get("n_final") if t == "blocked_rule" else o.get("n_pairs") if t in ("alt_exit", "paired") else o.get("n_kept")
        days = o.get("n_days") if t in ("blocked_rule", "alt_exit", "paired") else o.get("n_days_baseline")
        j = o.get("judged")
        if j:                                       # 已經判定過：寫判定當時的那組數字，不混用之後新增的資料
            est, (lo, hi), n, days = j["estimate"], j["ci"], j["n_rows"], j["n"]
        out.append({"id": ev.get("id"), "name": ev.get("name"), "verdict": o.get("verdict"), "note": o.get("verdict_note"),
                    "est": est, "lo": lo, "hi": hi, "n": n, "days": days,
                    "need_n": ev.get("min_oos_trades") or experiments.MIN_OOS_TRADES,
                    "need_days": LOOK_DAYS[0], "judged": bool(j),
                    "adopted": bool(ev.get("champion_is_treatment")), "cohort": o.get("cohort")})
    return out


def performance(rows: List[Dict]) -> Dict:
    """做多候選、和正式訊號相同的分批出場淨 R：最近 20 個結算完整的訊號日，和更早的比。"""
    import learning
    import shadow
    days: Dict[str, List] = {}
    for r in rows:
        # 12/31 B2：與正式訊號相同，開盤已過目標 1 或已破停損的假想單不算成交
        if r.get("kind") == "candidate" and r.get("direction") == "buy" and r.get("status") != "unresolved" \
                and shadow.counts_as_filled(r):
            days.setdefault(r.get("bar_date") or "", []).append(r.get("champion_r"))
    done = sorted(d for d, xs in days.items() if d and sum(x is not None for x in xs) >= DAY_DONE * len(xs))
    pack = lambda ds: [{"bar_date": d, "r_multiple": float(x)} for d in ds for x in days[d] if x is not None]
    rec, old = pack(done[-RECENT_DAYS:]), pack(done[:-RECENT_DAYS])
    avg = lambda xs: round(sum(x["r_multiple"] for x in xs) / len(xs), 3) if xs else None
    out = {"recent_n": len(rec), "recent_avg_r": avg(rec), "recent_from": done[-RECENT_DAYS:][0] if done else None,
           "recent_to": done[-1] if done else None, "older_n": len(old), "older_avg_r": avg(old),
           "waiting_days": len([d for d in days if d]) - len(done), "diff": None, "p": None}
    if len(rec) >= MIN_N and len(old) >= MIN_N and len(done) >= RECENT_DAYS * 2:
        out["diff"], out["p"], _ = learning._boot_diff(rec, old)
    return out


def _factors(ic: Dict) -> Optional[List[Dict]]:
    side = (((ic or {}).get("daily") or {}).get("research") or {}).get("buy") or {}
    fs = side.get("factors")
    return None if fs is None else [{"factor": f["factor"], "icir": f.get("icir"), "days": f.get("n_days")}
                                    for f in fs if f.get("significant") and not f.get("derived")][:10]


def _cohort_text(c: Optional[Dict]) -> str:
    """結案偏差提醒：判定用的是全部已結案樣本，未滿期的訊號日偏向停損單。只補說明，不改判定。"""
    if not c or not c.get("days_not_mature"):
        return ""
    est = "還算不出來" if c.get("estimate") is None else f"{c['estimate']:+.3f} R（{c['days']} 個訊號日）"
    return f"。其中 {c['days_not_mature']} 個訊號日還沒滿期，停損通常先結案，數字可能偏低；只看滿期的是 {est}"


def cards(exps: List[Dict], perf: Dict, score: Dict) -> List[Dict]:
    out = []
    num = lambda v: "—" if v is None else f"{v:+.3f}"
    for e in exps or []:
        ev = (f"估計 {num(e['est'])} R，{'97.5' if e.get('judged') else '95'}% 區間 {num(e['lo'])}～{num(e['hi'])}，樣本 {e['n']} 筆、{e['days']} 個訊號日"
              + ("（只用滿期訊號日）" if e.get("judged") else _cohort_text(e.get("cohort"))))
        if e["verdict"] == "supported" and not e["adopted"]:
            out.append({"id": f"exp{e['id']}", "title": f"{e['id']} {e['name']}", "kind": "實驗達標", "evidence": ev,
                        "ask": "樣本外通過全部檢查。同意後，下一步是人工檢查回撤、尾端風險與可成交性，再提出正式變更。"})
        elif e["verdict"] == "not_supported" and e["adopted"]:
            out.append({"id": f"rev{e['id']}", "title": f"{e['id']} {e['name']}", "kind": "已採用的決定沒有得到支持", "evidence": ev,
                        "ask": "這項已經在用，但樣本外看不出實用好處。同意後，下一步是檢討要不要改回原本的做法。"})
    if perf and perf.get("p") is not None and perf["p"] < 0.05 and (perf.get("diff") or 0) < 0:
        out.append({"id": "drift", "title": "近期表現明顯低於長期", "kind": "表現偏離",
                    "evidence": f"最近 {RECENT_DAYS} 個結算完整的訊號日平均 {num(perf['recent_avg_r'])} R（{perf['recent_n']} 筆），"
                                f"更早 {num(perf['older_avg_r'])} R（{perf['older_n']} 筆），p={perf['p']}",
                    "ask": "同意後，下一步是分市場狀態與產業找原因；不會因此直接改門檻。"})
    if score and score.get("spearman") is not None and score.get("n", 0) >= 200 \
            and score["spearman"] < 0 and abs(score["spearman"]) * (score["n"] - 1) ** 0.5 > 1.96:
        out.append({"id": "score", "title": "分數越高、結果沒有越好", "kind": "分數鑑別力",
                    "evidence": f"做多 {score['n']} 筆，分數與淨 R 的等級相關 {score['spearman']:+.3f}",
                    "ask": "同意後，下一步是檢查哪些加分項造成；評分公式不會自動改。"})
    return out


def build(now: Optional[datetime] = None, prev: Optional[Dict] = None) -> Dict:
    now = now or datetime.now(TPE)
    out: Dict = {"week": week_id(now), "at": now.strftime("%Y-%m-%d %H:%M"), "failed": []}

    def part(name, fn):
        try:
            return fn()
        except Exception as e:
            logger.warning(f"weekly_review {name}: {type(e).__name__}: {e}")
            out["failed"].append(name)
            return None
        finally:
            gc.collect()

    import learning
    out["experiments"] = part("實驗", _experiments)
    out["performance"] = part("近期表現", lambda: performance(learning._rows()))

    def ok(d):
        if not d.get("ok"):
            raise RuntimeError(d.get("error") or "not ok")
        return d
    c = part("分數鑑別力", lambda: ok(learning.score_calibration())) or {}
    b = c.get("buy") or {}
    out["score"] = {k: b.get(k) for k in ("n", "spearman", "verdict", "note")} if b else None
    out["factors"] = part("因子", lambda: _factors(ok(learning.factor_ic_report())))
    import quarter_card
    qc = part("每季成績單", quarter_card.build) or {}
    done = [x["q"] for x in qc.get("quarters") or [] if not x["open"]]
    out["quarter"] = done[-1] if done else (prev or {}).get("quarter")
    out["quarter_line"] = quarter_card.line(qc, (prev or {}).get("quarter")) if qc else None
    # 和上週比（只比兩週都有的部分；上週沒有就不寫變化）
    prev = prev or {}
    ch = []
    pv = {e["id"]: e["verdict"] for e in prev.get("experiments") or []}
    for e in out["experiments"] or []:
        if e["id"] in pv and pv[e["id"]] != e["verdict"]:
            ch.append(f"{e['id']} {e['name']}：{VERDICT_ZH.get(pv[e['id']], '—')} → {VERDICT_ZH.get(e['verdict'], '—')}")
    if prev.get("factors") is not None and out["factors"] is not None:
        a, z = {f["factor"] for f in prev["factors"]}, {f["factor"] for f in out["factors"]}
        ch += [f"因子 {x} 變成穩定" for x in sorted(z - a)] + [f"因子 {x} 不再穩定" for x in sorted(a - z)]
    out["changes"] = ch
    out["prev_week"] = prev.get("week")
    out["cards"] = cards(out["experiments"], out["performance"] or {}, out["score"] or {})
    return out


def message(r: Dict) -> str:
    ex, p = r.get("experiments") or [], r.get("performance") or {}
    n_ok = sum(1 for e in ex if e["verdict"] == "supported")
    L = [f"📘 每週學習摘要（{r['week']}）"]
    if r["cards"]:
        L.append(f"有 {len(r['cards'])} 張提案卡等你決定：")
        L += [f"• {c['title']}（{c['kind']}）" for c in r["cards"][:5]]
    else:
        L.append("沒有需要你決定的提案。")
    if ex:
        L.append(f"實驗 {len(ex)} 個：{n_ok} 個支持，{sum(1 for e in ex if e['verdict'] in ('insufficient', 'exploratory_only'))} 個還在累積樣本")
    if p.get("recent_avg_r") is not None:
        L.append(f"最近 {RECENT_DAYS} 個結算完整的訊號日：平均 {p['recent_avg_r']:+.3f} R（{p['recent_n']} 筆）"
                 + (f"，更早 {p['older_avg_r']:+.3f} R" if p.get("older_avg_r") is not None else ""))
    if r.get("quarter_line"):
        L.append(r["quarter_line"])
    if r["changes"]:
        L.append("和上週不同：" + "；".join(r["changes"][:4]))
    if r["failed"]:
        L.append("本週未完成計算：" + "、".join(r["failed"]))
    return "\n".join(L + ["詳細在「策略學習」頁最上面。提案不會自動套用。"])


def run(now: Optional[datetime] = None, force: bool = False) -> Optional[Dict]:
    """算一次並存檔；這週已經有完整結果就不重算（回 None）。"""
    now = now or datetime.now(TPE)
    weeks = _read(KEY, [])
    cur = weeks[0] if weeks and weeks[0].get("week") == week_id(now) else None
    if cur and not cur.get("failed") and not force:
        return None
    older = [w for w in weeks if w.get("week") != week_id(now)]
    r = build(now, older[0] if older else None)
    if len(r["failed"]) == 5:
        raise RuntimeError("五個部分都沒算出來")
    if not _store().set_meta(KEY, ([r] + older)[:KEEP_WEEKS]):
        raise RuntimeError("每週學習摘要沒有存成功")
    r["again"] = cur is not None
    return r


def snapshot() -> Dict:
    weeks, dec = _read(KEY, []), _read(DECIDE_KEY, {})
    cur = dict(weeks[0]) if weeks else None
    if cur:
        cur["cards"] = [dict(c, **{k: (dec.get(c["id"]) or {}).get(k) for k in ("status", "decided_at")}) for c in cur["cards"]]
        for e in cur.get("experiments") or []:
            e["verdict_zh"] = VERDICT_ZH.get(e["verdict"], "—")
    return {"latest": cur, "history": [{"week": w["week"], "at": w["at"], "cards": len(w["cards"]), "changes": w["changes"]}
                                       for w in weeks[1:]]}


def decide(cid: str, status: str) -> Dict:
    """只記決定，不改任何設定。"""
    if status not in STATUS_ZH:
        raise ValueError("參數不正確")
    weeks = _read(KEY, [])
    if not weeks or cid not in {c["id"] for c in weeks[0]["cards"]}:
        raise ValueError("找不到這張提案卡（可能已被新的一週取代）")
    dec = _read(DECIDE_KEY, {})
    dec[cid] = {"status": status, "decided_at": datetime.now(TPE).strftime("%Y-%m-%d %H:%M"), "week": weeks[0]["week"]}
    if not _store().set_meta(DECIDE_KEY, dec):
        raise RuntimeError("決定沒有存成功")
    return {"ok": True, "status": status, "status_zh": STATUS_ZH[status], "decided_at": dec[cid]["decided_at"]}
