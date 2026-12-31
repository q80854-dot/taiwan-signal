"""固定判定時點與 2027-01-01 登錄的影子實驗（E12～E16）。站主 2027-01-01 核准（OWNER-0101-QUANT，總帳 241）。

為什麼要改：每天都看一次結果、湊滿 40 個訊號日就下結論，會有兩個問題：
  1. 停損通常比停利早結案，剛累積時平均偏低約 0.1R；
  2. 每天看一次，運氣好（或差）的那天就會被當成結論。真實效果為 0 時，誤判率約 15%；固定看兩次約 5%。
新規則（所有實驗一起適用，只影響研究報告）：
  · 只用滿期訊號日（experiments.MATURE_DAYS），由早到晚排；
  · 只在第 120、250 個訊號日各判定一次，每次用 2.5% 水準（97.5% 區間）；
  · 多重比較：門檻固定是 2.5% ÷ 同一組的實驗數。各實驗到達時點的日子不同，若用 Holm 逐步放寬，已經判過的結論會因為
    別的實驗後來到齊而改變；固定門檻一定不比 Holm 寬鬆，判過就不再變；
  · 第一次就有明確結論（支持或不支持）便結束，其他情形等第二次；第二次看完就結束。
原本每天計算的判定仍照算，放在 oos.daily_rule 供對照，不再當成結論。

判定用的資料是「最早的 120／250 個滿期訊號日」，之後新增的資料不會改變已經看過的那一次；只有官方更正或補資料才會。
本模組只讀資料：不改正式訊號、不寫設定、不自動採用。
"""
from statistics import NormalDist
from typing import Dict, List, Optional

import experiments as ex
import quant_stats as qs

RULE_SINCE = "2027-01-01"
LOOK_DAYS = (120, 250)
LOOK_ALPHA = 0.025
SETTLED = ("supported", "not_supported")
FAMILY = "2027-01-01"
NEW_OOS_START = "2027-01-01"
RULE_NOTE = (f"2027-01-01 起只在第 {LOOK_DAYS[0]}、{LOOK_DAYS[1]} 個滿期訊號日各判定一次，每次用 2.5% 水準；"
             "多重比較門檻＝2.5% ÷ 同組實驗數。原本每天計算的判定只供對照。")
SHARED = "區塊區間下界大於 0，且每筆截在 ±3R 後仍大於 0"

# 「減同日對照」：原本的 E05／E06／E11 看絕對淨 R，大盤漲跌會蓋過差別；改成和同一天隨機抽的股票比。
NEW_REGISTRY: List[Dict] = [
    {"id": "E12", "name": "週線不偏多的做多，有沒有比同一天的其他股票好", "kind": "control", "reject_reason": "gate_weekly_long", "replaces": "E05",
     "hypothesis": "週線不偏多而停發的做多假想單，淨 R 高於同一天隨機對照的平均。",
     "filter": "kind = rejected AND features.reject = 'gate_weekly_long' AND direction = buy", "doc": "docs/experiments/E12_weekly_vs_control.yaml"},
    {"id": "E13", "name": "65～74 分的做多，有沒有比同一天的其他股票好", "kind": "control", "reject_reason": "long_score", "replaces": "E06",
     "hypothesis": "分數 65～74 而停發的做多假想單，淨 R 高於同一天隨機對照的平均。",
     "filter": "kind = rejected AND features.reject = 'long_score' AND direction = buy", "doc": "docs/experiments/E13_score_vs_control.yaml"},
    {"id": "E14", "name": "大盤空頭時的做多，有沒有比同一天的其他股票好", "kind": "control", "reject_reason": "gate_bearish_long", "replaces": "E11",
     "hypothesis": "大盤中期空頭而停發的做多假想單，淨 R 高於同一天隨機對照的平均。",
     "filter": "kind = rejected AND features.reject = 'gate_bearish_long' AND direction = buy", "doc": "docs/experiments/E14_bearish_vs_control.yaml"},
    {"id": "E15", "name": "停損放寬 1.5 倍、部位同步縮小", "kind": "stop", "track": "stop15", "stop_mult": 1.5,
     "hypothesis": "停損距離放寬 1.5 倍並把部位縮小到同樣的風險，逐筆淨 R 高於現行停損。",
     "filter": "kind = candidate AND direction = buy AND alt_exits.stop15.status = final AND champion_status = final",
     "doc": "docs/experiments/E15_wider_stop.yaml"},
    {"id": "E16", "name": "月營收年增為正才做", "kind": "revenue",
     "hypothesis": "有營收資料的做多候選中，訊號當時最新月營收年增率大於 0 者，淨 R 高於這些候選的整體平均。",
     "filter": "features.rev_yoy > 0（須有營收月份，且不早於訊號日前兩個月）", "doc": "docs/experiments/E16_revenue_growth.yaml"},
]
# 每 √訊號日 的長期標準差（R），由七年回放估出，只用來估還要多久
PLAN_SD = {"control": ex.PLAN_SD["vs_control"], "stop": 0.57, "revenue": 0.70}
CONTROL_REVIEW = "支持只代表比同一天的其他股票好，不代表會賺錢；要恢復仍須另看絕對淨 R、回撤，並經使用者同意。"
REVIEW = "仍須人工審查回撤與可成交性，並經使用者同意，不自動採用。"


def _month_gap(ym: str, day: str) -> int:
    return (int(day[:4]) - int(ym[:4])) * 12 + int(day[5:7]) - int(ym[5:7])


def rev_positive(r: Dict) -> Optional[bool]:
    """月營收年增是否為正；沒有數字、沒有月份、或月份太舊（早於訊號日前兩個月）一律回 None，不猜。"""
    f = r.get("f") or {}
    try:
        gap = _month_gap(f["rev_ym"], r["bar_date"])
        return float(f["rev_yoy"]) > 0 if 0 <= gap <= 2 else None
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _usable(r: Dict, cut: str) -> bool:
    import shadow
    return (NEW_OOS_START <= (r.get("bar_date") or "") <= cut and r.get("direction") == "buy" and r.get("champion_status") == "final"
            and r.get("champion_r") is not None and shadow.counts_as_filled(r))


def _pairs(exp: Dict, rows: List[Dict], controls: List[Dict], cut: str) -> Dict:
    """三種實驗整理成同一個形狀：每個訊號日的「方案」與「基準」（control／stop 是逐筆差，revenue 是留下組與全部）。"""
    clip = lambda x: max(-ex.WINSOR_R, min(ex.WINSOR_R, x))
    miss = 0
    if exp["kind"] == "control":
        src = [r for r in rows if r.get("kind") == "rejected" and r["f"].get("reject") == exp["reject_reason"] and _usable(r, cut)]
        use, hit, by, ctrl = ex.control_diffs(src, controls, cut)
        wins = ex.control_diffs(src, controls, cut, clip=ex.WINSOR_R)[2]
        days = {r["bar_date"] for r in hit}
        legs = [(r["bar_date"], r.get("champion_exit_date")) for r in hit + [c for c in controls if c.get("bar_date") in days]]
        return {"used": hit, "legs": legs, "a": by, "b": None, "wa": wins, "wb": None, "missing": len(use) - len(hit),
                "treat": [float(r["champion_r"]) for r in hit], "base": [ex._mean(ctrl[r["bar_date"]]) for r in hit]}
    cand = [r for r in rows if r.get("kind") == "candidate" and _usable(r, cut)]
    a, b, wa, wb, used, treat, base, legs = {}, {}, {}, {}, [], [], [], []
    for r in cand:
        d, c = r["bar_date"], float(r["champion_r"])
        if exp["kind"] == "stop":
            t = (r.get("alt") or {}).get(exp["track"]) or {}
            if t.get("status") != "final" or t.get("r") is None:
                miss += 1
                continue
            x = float(t["r"]) / exp["stop_mult"]            # 部位縮小到同樣的風險
            a.setdefault(d, []).append(x - c)
            wa.setdefault(d, []).append(clip(x) - clip(c))
            treat.append(x)
            legs.append((d, t.get("exit_date")))
        else:
            k = rev_positive(r)
            if k is None:
                miss += 1
                continue
            b.setdefault(d, []).append(c)
            wb.setdefault(d, []).append(clip(c))
            if k:
                a.setdefault(d, []).append(c)
                wa.setdefault(d, []).append(clip(c))
                treat.append(c)
        base.append(c)
        used.append(r)
        legs.append((d, r.get("champion_exit_date")))
    rev = exp["kind"] == "revenue"
    return {"used": used, "legs": legs, "a": a, "b": b if rev else None, "wa": wa, "wb": wb if rev else None, "missing": miss, "treat": treat, "base": base}


def _measure(exp: Dict, rows: List[Dict], controls: List[Dict], cut: str, alpha: float = 0.05) -> Dict:
    p = _pairs(exp, rows, controls, cut)
    flat = lambda by: [v for xs in by.values() for v in xs]

    def est_ci(a, b, L):
        if not flat(a) or (b is not None and not flat(b)):
            return None, [None, None]
        if b is None:
            return round(ex._mean(flat(a)), 3), qs.block_mean_ci(a, L, alpha=alpha)
        return round(ex._mean(flat(a)) - ex._mean(flat(b)), 3), qs.block_diff_ci(a, b, L, alpha=alpha)
    days = sorted({r["bar_date"] for r in p["used"]})
    L = qs.overlap_days(days, [qs.hold_trading_days(d, x) for d, x in p["legs"]]) if days else None
    est, ci = est_ci(p["a"], p["b"], L) if days else (None, [None, None])
    wins, wci = est_ci(p["wa"], p["wb"], L) if days else (None, [None, None])
    r3 = lambda xs: round(ex._mean(xs), 3) if xs else None
    return {"window": "oos", "n_pairs": len(p["treat"]), "n_missing": p["missing"], "n_days": len(days), "_days": days,
            "alt_avg_r": r3(p["treat"]), "champion_avg_r": r3(p["base"]), "diff": est, "diff_ci95": ci,
            "diff_winsorized": wins, "diff_winsorized_ci95": wci,
            "overlap": {"estimate": est, "ci95": ci, "overlap_days": L, "segments": qs.segments(len(days), L) if days else 0.0,
                        "stat_ver": qs.STAT_VERSION, "used_in_verdict": True}}


def _shared_verdict(exp: Dict, m: Dict) -> None:
    lo, hi = m["diff_ci95"]
    wlo = m["diff_winsorized_ci95"][0]
    if lo is None or wlo is None:
        m.update(verdict="insufficient", verdict_note="獨立的行情段太少，算不出區間。")
    elif lo > 0 and wlo > 0:
        m.update(verdict="supported", verdict_note=f"{SHARED}。" + (CONTROL_REVIEW if exp["kind"] == "control" else REVIEW))
    elif lo > 0:
        m.update(verdict="tail_dependent", verdict_note="差距為正，但每筆截在 ±3R 後不成立：優勢集中在少數大漲的單。")
    elif hi < ex.MIN_EFFECT_R:
        m.update(verdict="not_supported", verdict_note=f"區間上界低於 {ex.MIN_EFFECT_R}R：沒有看到實用的差別。")
    else:
        m.update(verdict="inconclusive", verdict_note="區間含 0，還無法判定。")


def _evaluate_new(exp: Dict, rows: List[Dict], controls: List[Dict]) -> Dict:
    m = _measure(exp, rows, controls, ex.mature_cutoff())
    ov = m["overlap"]
    sd = qs.day_sd(ov["ci95"], m["diff"], m["n_days"], ov["overlap_days"])
    m["power"] = qs.outlook(m["n_days"], ov["overlap_days"], sd, PLAN_SD[exp["kind"]], ex.PLAN_OVERLAP, crit_scale=CRIT)
    m["fill_rule"] = {"version": _fill_version(), "n_excluded": None}
    return {"ok": True, "type": "paired", "direction": "buy", "family": FAMILY, "oos_start": NEW_OOS_START,
            "threshold_source": "登錄前寫死，不依樣本外結果調整", **exp, "exploratory": None, "oos": m}


def _fill_version() -> str:
    import shadow
    return shadow.FILL_RULE_VERSION


CRIT = qs.z_crit(LOOK_ALPHA) / 1.96


def _looks_of(ev: Dict, rows: List[Dict], controls: List[Dict]) -> List[Dict]:
    """依時間排序的滿期訊號日中，前 120／250 天各算一次。還沒到的只列天數。"""
    cut = ex.mature_cutoff()
    if ev.get("type") == "paired":
        days = ev["oos"].pop("_days")

        def at(last):
            m = _measure(ev, rows, controls, last, alpha=LOOK_ALPHA)
            _shared_verdict(ev, m)
            return m
    else:
        import shadow
        window, reg = {"blocked_rule": (ex._blocked_window, ex.BLOCKED_REGISTRY),
                       "alt_exit": (ex._alt_window, ex.ALT_EXIT_REGISTRY)}.get(ev.get("type"), (ex._window, ex.REGISTRY))
        exp = next(e for e in reg if e["id"] == ev["id"])
        kept = [r for r in rows if (r.get("bar_date") or "") <= cut and shadow.counts_as_filled(r)]
        days = window(exp, kept, True, light=True)["_days"]
        at = lambda last: window(exp, [r for r in kept if r["bar_date"] <= last], True, alpha=LOOK_ALPHA)
    out = []
    for n in LOOK_DAYS:
        lk: Dict = {"n": n, "reached": len(days) >= n, "days": len(days)}
        if lk["reached"]:
            m = at(days[n - 1])
            est, lo, hi = ex._primary_oos({"type": ev.get("type"), "oos": m})
            if ev.get("type") == "paired":               # 原值與截尾都要成立：校正時拿證據比較弱的那一個
                lk["weak"] = min(((est, lo, hi), (m["diff_winsorized"], *m["diff_winsorized_ci95"])), key=_strength)
            lk.update(last_day=days[n - 1], estimate=est, ci=[lo, hi], ci_block=m["overlap"]["ci95"], n_rows=m.get("n_final", m.get("n_pairs")),
                      verdict=m["verdict"], note=m["verdict_note"].replace("95%", "97.5%"))
        out.append(lk)
    return out


def _strength(x) -> float:
    est, lo, hi = x
    return -1.0 if None in x or hi <= lo else abs(est) / (hi - lo)


def _fixed_ref(ev: Dict, k: Dict, m: int) -> Dict:
    """固定門檻的多重比較校正：p ≤ 2.5% ÷ 同組實驗數。欄位與 experiments._holm_reference 相同，畫面共用。"""
    fam = ev.get("family") or ex.FROZEN_AT
    est, lo, hi = k.pop("weak", None) or (k["estimate"], *k["ci"])
    a = LOOK_ALPHA / m
    out = {"family": fam, "m": m, "alpha_adj": a, "p_approx": None, "reject": False, "estimate": est, "ci95_raw": [lo, hi], "ci_adj": [None, None]}
    if None not in (est, lo, hi) and hi > lo:
        nd = NormalDist()
        z = nd.inv_cdf(1 - LOOK_ALPHA / 2)
        p = min(1.0, 2 * (1 - nd.cdf(abs(est) / ((hi - lo) / (2 * z)))))
        out.update(p_approx=round(p, 4), reject=p <= a, ci_adj=qs.scale_ci([lo, hi], est, nd.inv_cdf(1 - a / 2) / z))
    return out


def _settle(ev: Dict, looks: List[Dict]) -> Dict:
    """依序看：第一個有明確結論的時點就定案；否則等下一次，兩次都看完就結束。"""
    seen = [k for k in looks if k["reached"]]
    if not seen:
        d = looks[0]["days"]
        return {"verdict": "insufficient", "note": f"滿期 {d} 個{ev.get('day_label', '訊號日')}，第 {LOOK_DAYS[0]} 個時才第一次判定。", "judged": None}
    pick = next((k for k in seen if k["verdict"] in SETTLED), seen[-1])
    note = f"第 {pick['n']} 個滿期訊號日的判定（資料到 {pick['last_day']}）：{pick['note']}"
    if pick["verdict"] not in SETTLED:
        note += "兩次都看完了，這個實驗結束。" if len(seen) == len(LOOK_DAYS) else f"下一次在第 {LOOK_DAYS[1]} 個。"
    return {"verdict": pick["verdict"], "note": note, "judged": pick}


DAILY_KEYS = ("verdict", "verdict_note", "verdict_raw", "verdict_raw_note", "verdict_before_block", "verdict_before_block_note")


def apply(exps: List[Dict], rows: List[Dict], controls: List[Dict]) -> List[Dict]:
    """加上新登錄的實驗，並把所有實驗的判定改成固定時點。原本每天算的判定移到 oos.daily_rule。"""
    exps = exps + [_evaluate_new(e, rows, controls) for e in NEW_REGISTRY]
    replaced = {e["replaces"]: e["id"] for e in NEW_REGISTRY if e.get("replaces")}
    live = [ev for ev in exps if ev.get("ok") and ev["id"] not in replaced]
    looks = {ev["id"]: _looks_of(ev, rows, controls) for ev in live}
    size: Dict[str, int] = {}                             # 同組實驗數：被接手的、還沒到時點的都算進去（保守）
    for ev in exps:
        fam = ev.get("family") or ex.FROZEN_AT
        size[fam] = size.get(fam, 0) + 1
    for ev in exps:
        o = ev.get("oos")
        if not isinstance(o, dict):
            continue
        old = {k: o.pop(k) for k in DAILY_KEYS if k in o}
        if old:
            o["daily_rule"] = {**old, "holm_ref": ev.get("holm_ref")}
        if ev["id"] in replaced:
            ev["replaced_by"] = replaced[ev["id"]]
            o.update(verdict="replaced", verdict_note=f"2027-01-01 起改看 {ev['replaced_by']}（減同一天的隨機對照），原本的數字照算、只供參考。")
            ev["holm_ref"] = None
            continue
        for k in looks[ev["id"]]:
            if not k["reached"]:
                continue
            k["holm_ref"] = _fixed_ref(ev, k, size[ev.get("family") or ex.FROZEN_AT])
            if k["verdict"] in ex.HOLM_GATED_VERDICTS and not k["holm_ref"]["reject"]:
                k.update(verdict_raw=k["verdict"], verdict=ex.HOLM_FAIL_VERDICT, note="同時看好幾個實驗，校正後還不夠明確，不視為通過。")
        s = _settle(ev, looks[ev["id"]])
        o.update(verdict=s["verdict"], verdict_note=s["note"], looks=looks[ev["id"]], judged=s["judged"])
        if s["judged"] and s["judged"].get("verdict_raw"):
            o["verdict_raw"] = s["judged"]["verdict_raw"]
        ev["holm_ref"] = (s["judged"] or {}).get("holm_ref")
    return exps
