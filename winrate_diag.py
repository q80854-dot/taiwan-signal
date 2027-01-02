"""勝率診斷（2026-12-31，站主專用）：用影子紀錄回答「正式訊號的勝率為什麼是這樣」。

只讀 shadow_signals（經 learning._rows()），不改訊號、評分、門檻或任何正式績效數字。只看做多（放空已停發）。
2026-12-31 B2（站主核准 OWNER-1231-QUANT7）：各組改用正式的未成交規則（開盤已過目標 1 或已破停損的假想單不計入），
舊口徑的筆數、勝率、平均 R 列在 fill_v1。
  1. 比較：真的發出的訊號／同日通過門檻但沒選上的候選／同日隨機對照／同日被規則擋下的；
  2. 每筆平均 R 拆成三段：同日對照（大盤）＋（候選－對照）（策略篩選）＋（發出－候選）（最後挑選）；
     v3 另有 edge：全部合格候選減同日對照（分批淨 R、滿期訊號日）；
  3. 損平勝率；4. 停損結構；5. 因子每日 IC；6. 依上面數字與固定規則產生的結論。
「勝」＝扣成本後淨 R > 0。95% 區間用 quant_stats 的區塊重抽（相鄰訊號日的持有期重疊，不能把每天當獨立）。
訊號日或獨立區段不夠時 readiness.enough=False：數字照列，但不說原因、不下結論。
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Dict, List, Optional

import learning
import quant_stats as qs

logger = logging.getLogger("winrate_diag")

SCHEMA = "winrate-v3-2027-01-01"
MIN_SIGNAL_DAYS = 60            # 真的發出且已結算的訊號日至少要這麼多天
MIN_SEGMENTS = 5                # 約略獨立區段至少要這麼多段
WEEKLY_OK = "bullish"
N_BOOT = 1000
COST_BAND = (-1.5, 0.02)        # 單筆成本折算成 R 的合理範圍；超出代表價格欄位的還原基準不一致，該筆不拆
TPE = timezone(timedelta(hours=8))


def _r(x, n=3):
    return None if x is None else round(float(x), n)


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _day_map(rows, val):
    out: Dict[str, list] = {}
    for r in rows:
        v = val(r)
        if v is not None:
            out.setdefault(r["bar_date"], []).append(v)
    return out


def _closed(r):
    return r.get("status") == "closed" and r.get("r_multiple") is not None


def _min_score():
    import config
    return float(config.LONG_SIGNAL_THRESH["min_score"])


def _current_rule(r):
    """符合現行做多門檻（分數、週線偏多）。沒結案的列沒有載入特徵，不能用這個判斷。"""
    return (r.get("score") or 0) >= _min_score() and (r.get("f") or {}).get("weekly_bias") == WEEKLY_OK


def _overlap(rows):
    return qs.overlap_days([r["bar_date"] for r in rows], [r.get("bars_held") for r in rows])


def _group(rows: List[Dict], L: int, pending: Optional[int] = None) -> Dict:
    rs = [r["r_multiple"] for r in rows]
    by = _day_map(rows, lambda r: r["r_multiple"])
    win = _day_map(rows, lambda r: 100.0 if r["r_multiple"] > 0 else 0.0)
    ch = [r["champion_r"] for r in rows if r.get("champion_status") == "final" and r.get("champion_r") is not None]
    return {"n": len(rs), "days": len(by), "pending": pending,
            "win_rate": _r(100 * _mean([x > 0 for x in rs]), 1) if rs else None,
            "win_rate_ci95": [_r(x, 1) for x in qs.block_mean_ci(win, L, N_BOOT)],
            "avg_r": _r(_mean(rs)), "median_r": _r(median(rs)) if rs else None,
            "avg_r_ci95": qs.block_mean_ci(by, L, N_BOOT),
            "staged_n": len(ch), "staged_win_rate": _r(100 * _mean([x > 0 for x in ch]), 1) if ch else None,
            "staged_avg_r": _r(_mean(ch))}


def _attribution(sent, pool_by, ctrl_by, L) -> Dict:
    """每一筆：實際 R ＝ 同日對照平均 ＋（同日候選平均 － 對照平均）＋（實際 － 候選平均）。缺任一邊的那天不拆。"""
    parts = {"market": {}, "screening": {}, "selection": {}, "total": {}}
    n = miss = 0
    for r in sent:
        d, x = r["bar_date"], r["r_multiple"]
        if not pool_by.get(d) or not ctrl_by.get(d):
            miss += 1
            continue
        n += 1
        p, c = _mean(pool_by[d]), _mean(ctrl_by[d])
        for k, v in (("market", c), ("screening", p - c), ("selection", x - p), ("total", x)):
            parts[k].setdefault(d, []).append(v)
    out = {"n": n, "n_missing": miss, "days": len(parts["total"])}
    for k, by in parts.items():
        vals = [v for xs in by.values() for v in xs]
        out[k] = {"avg_r": _r(_mean(vals)), "ci95": qs.block_mean_ci(by, L, N_BOOT)}
    return out


def _breakeven(rows) -> Dict:
    w = [r["r_multiple"] for r in rows if r["r_multiple"] > 0]
    l = [-r["r_multiple"] for r in rows if r["r_multiple"] <= 0]
    aw, al = _mean(w), _mean(l)
    need = 100 * al / (aw + al) if w and l and aw + al > 0 else None
    act = 100 * len(w) / len(rows) if rows else None
    return {"n_win": len(w), "n_loss": len(l), "avg_win_r": _r(aw), "avg_loss_r": _r(al),
            "need_win_rate": _r(need, 1), "actual_win_rate": _r(act, 1),
            "gap_pp": None if need is None else _r(act - need, 1)}


def _stops(rows) -> Dict:
    sl = [r for r in rows if r.get("result") == "sl"]
    mf = [r["mfe_r"] for r in sl if r.get("mfe_r") is not None]
    held = [r["bars_held"] for r in sl if r.get("bars_held")]
    out = {"n": len(sl), "share": _r(100 * len(sl) / len(rows), 1) if rows else None, "n_mfe": len(mf),
           "reached_half_r": _r(100 * _mean([x >= 0.5 for x in mf]), 1) if mf else None,
           "reached_one_r": _r(100 * _mean([x >= 1.0 for x in mf]), 1) if mf else None,
           "median_days": median(held) if held else None}
    slip, beyond, cost, tot, bad, nofield = [], [], [], [], 0, 0
    for r in sl:
        try:
            entry, stop, gap, ex = (float(r[k]) for k in ("entry", "stop", "gap_pct", "exit_price"))
        except (KeyError, TypeError, ValueError):
            nofield += 1
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            nofield += 1
            continue
        fill = entry * (1 + gap / 100)
        c = r["r_multiple"] - (ex - fill) / risk
        b = (ex - stop) / risk
        if not COST_BAND[0] <= c <= COST_BAND[1] or b > 0.02:
            bad += 1
            continue
        slip.append((entry - fill) / risk); beyond.append(b); cost.append(c); tot.append(r["r_multiple"])
    out["loss_split"] = {"n": len(tot), "n_missing_fields": nofield, "n_price_basis_mismatch": bad, "plan": -1.0 if tot else None,
                         "entry_gap": _r(_mean(slip)), "through_stop": _r(_mean(beyond)), "cost": _r(_mean(cost)),
                         "total": _r(_mean(tot)), "n_through_stop": sum(1 for b in beyond if b < -0.01)}
    return out


def _factors(rows) -> Dict:
    """每日橫斷面 IC（全部已結算做多候選）。決策衍生欄不列入；BH-FDR 只在這裡列出的因子之間校正。"""
    keys = sorted({k for r in rows for k, v in (r.get("f") or {}).items()
                   if k not in learning._IC_SKIP and not learning._is_derived(k) and learning._num_or_none(v) is not None})
    L = _overlap(rows)
    days = {r["bar_date"] for r in rows}
    enough = len(days) >= max(MIN_SIGNAL_DAYS, MIN_SEGMENTS * L)      # 天數不夠時照列數字、不判定通過
    by_day = learning._rows_by_day(rows, "r_multiple")
    recs = [x for x in (learning._daily_ic_one(rows, k, "r_multiple", L, by_day) for k in keys) if x]
    tested = [x for x in recs if x.get("p_nw") is not None]
    for x, ok in zip(tested, learning._bh_reject([x["p_nw"] for x in tested], learning.FDR_Q)):
        x["fdr"] = bool(ok)
    items = [{"factor": x["factor"], "days": x["n_days"], "ic": x["mean_ic"], "ci95": x["ci95"], "p": x["p_nw"],
              "first_half": x["first_half_ic"], "second_half": x["second_half_ic"], "consistent": x["consistent"],
              "passed": bool(enough and x.get("fdr") and x["consistent"])} for x in recs]
    items.sort(key=lambda x: (not x["passed"], x["p"] if x["p"] is not None else 2.0, x["factor"]))
    return {"n": len(rows), "days": len(days), "enough": enough, "overlap_days": L, "segments": qs.segments(len(days), L),
            "n_factors": len(recs), "n_tested": len(tested), "n_passed": sum(x["passed"] for x in items), "items": items}


def _readiness(sent, all_days, L) -> Dict:
    days = {r["bar_date"] for r in sent}
    need = max(MIN_SIGNAL_DAYS, MIN_SEGMENTS * L)
    short = max(0, need - len(days))
    recent = sorted(all_days)[-60:]
    rate = sum(d in days for d in recent) / len(recent) if recent else 0
    return {"signal_days": len(days), "need_signal_days": need, "short_days": short, "overlap_days": L,
            "segments": qs.segments(len(days), L) if days else 0.0, "need_segments": MIN_SEGMENTS, "enough": short == 0,
            "est_trading_days": math.ceil(short / rate) if short and rate > 0 else None}


PART_ZH = {"market": "大盤（同日隨機買）", "screening": "策略篩選（候選比隨機）", "selection": "最後挑選（發出比候選）"}


def _sg(x, n=2):
    return f"{x:+.{n}f}"


def conclusions(d: Dict) -> List[Dict]:
    """依數字與固定規則產生的白話結論。level：wait＝還不能判斷、fact＝單純換算、bad／good＝區間不含 0、unclear＝看不出來。"""
    rd, g, be, at, st, fa = (d[k] for k in ("readiness", "groups", "breakeven", "attribution", "stops", "factors"))
    out: List[Dict] = []
    add = lambda level, text: out.append({"level": level, "text": text})
    s = g["sent"]
    if not s["n"]:
        add("wait", "還沒有已結算的正式做多訊號，沒有東西可以分析。")
        return out
    if not rd["enough"]:
        more = f"，照最近的發訊頻率約還要 {rd['est_trading_days']} 個交易日" if rd["est_trading_days"] else ""
        add("wait", f"資料還不夠下結論：發出訊號的日子只有 {rd['signal_days']} 天（約 {rd['segments']} 段互相獨立的行情），"
                    f"至少要 {rd['need_signal_days']} 天，還差 {rd['short_days']} 天{more}。下面是目前的紀錄，不代表原因。")
    if be["need_win_rate"] is not None:
        rel = "高" if be["gap_pp"] >= 0 else "低"
        add("fact", f"平均賺 {be['avg_win_r']:.2f}R、賠 {be['avg_loss_r']:.2f}R，勝率要 {be['need_win_rate']:.1f}% 才打平；"
                    f"目前 {be['actual_win_rate']:.1f}%，{rel} {abs(be['gap_pp']):.1f} 個百分點。")
    if s["pending"] and s["pending"] / (s["pending"] + s["n"]) >= 0.2:
        add("fact", f"還有 {s['pending']} 筆發出的訊號沒結案。停損通常比停利早結案，現在的勝率可能偏低。")
    if not rd["enough"]:
        return out
    if not at["n"]:
        add("unclear", "沒有任何一天同時有候選與對照，無法拆解是哪一段造成的。")
    else:
        seg = [(k, at[k]["avg_r"], at[k]["ci95"]) for k in PART_ZH]
        bad = sorted((x for x in seg if x[2][1] is not None and x[2][1] < 0), key=lambda x: x[1])
        good = [x for x in seg if x[2][0] is not None and x[2][0] > 0]
        for i, (k, v, ci) in enumerate(bad):
            add("bad", f"{'最大的拖累是' if i == 0 else '另一個拖累是'}{PART_ZH[k]}：每筆平均 {_sg(v)}R，95% 區間 {_sg(ci[0])}～{_sg(ci[1])}。")
        for k, v, ci in good:
            add("good", f"{PART_ZH[k]}有幫助：每筆平均 {_sg(v)}R，95% 區間 {_sg(ci[0])}～{_sg(ci[1])}。")
        if not bad and not good:
            add("unclear", "三段的 95% 區間都包含 0，看不出是大盤、篩選還是最後挑選造成的。")
    e = (d.get("edge") or {})
    e = dict(e, **(e.get("matched") or {}))          # 結論用同產業同規模的配對對照，不用隨機對照
    if e.get("n") and e["segments"] >= MIN_SEGMENTS and e["ci95_block"][0] is not None:
        lo, hi = e["ci95_block"]
        lv, word = ("good", "比較好") if lo > 0 else ("bad", "比較差") if hi < 0 else ("unclear", "看不出差別")
        cover = "，但平均仍是虧損" if lv == "good" and e["avg_r"] <= 0 else ""
        add(lv, f"全部合格候選和同一天、同產業同規模的股票相比{word}：每筆差 {_sg(e['diff'])}R，95% 區間 {_sg(lo)}～{_sg(hi)}{cover}。")
    if st["n_mfe"] >= learning.MIN_N and st["reached_one_r"] is not None and st["reached_one_r"] >= 25:
        add("fact", f"停損的單有 {st['reached_one_r']:.0f}% 曾經漲到 +1R 以上才跌回停損，獲利沒有守住的比例不低。")
    sp = st["loss_split"]
    if sp["n"] >= learning.MIN_N and sp["total"] <= -1.15:
        k, v = min((("買進時跳空", sp["entry_gap"]), ("跳空跌破停損", sp["through_stop"]), ("成本", sp["cost"])), key=lambda x: x[1])
        add("fact", f"停損平均賠 {abs(sp['total']):.2f}R，比規劃的 1R 多，多出來的部分以{k}最多（{_sg(v)}R）。")
    if not fa["n_tested"] or not fa["enough"]:
        add("wait", "因子的資料天數還不夠，不判定有沒有效。")
    elif fa["n_passed"]:
        top = [x for x in fa["items"] if x["passed"]][:3]
        add("good", f"{fa['n_tested']} 個因子裡有 {fa['n_passed']} 個通過檢定而且前後期方向一致："
                    + "、".join(f"{x['factor']}（IC {_sg(x['ic'], 3)}）" for x in top) + "。")
    else:
        add("bad", f"檢定了 {fa['n_tested']} 個因子，沒有任何一個通過。現有因子看不出能分辨同一天哪一檔會比較好。")
    return out


def _edge(cand: List[Dict], ctrl: List[Dict]) -> Dict:
    """★ 2027-01-01：全部符合現行門檻的候選（不只發出的）減同日對照，用分批出場淨 R、只算滿期訊號日。
    大盤漲跌兩邊相抵，七年回放中波動約是直接看平均 R 的一半，是最快能看出策略有沒有優勢的比法。"""
    import experiments
    use = [r for r in cand if _closed(r) and _current_rule(r)]
    out = experiments.paired_vs_control(use, ctrl)
    # 隨機對照的產業與規模和訊號股不同，會高估優勢（2026-11-12 配對研究高估近一半）；另列只用配對對照的結果
    m = experiments.paired_vs_control(use, [r for r in ctrl if r["kind"] == "matched"])
    out["matched"] = {k: m[k] for k in ("n", "days", "control_avg_r", "diff", "ci95_block", "segments")}
    return out


def _fill_v1(buy: List[Dict]) -> Dict:
    """舊口徑（含照正式規則不會成交的假想單）的四組筆數、勝率、平均 R，只供對照。"""
    sent = [r for r in buy if r["kind"] == "candidate" and r.get("sent") and _closed(r)]
    days = {r["bar_date"] for r in sent}
    same = [r for r in buy if r["bar_date"] in days and not r.get("sent") and _closed(r)]
    sets = {"sent": sent, "pool": [r for r in same if r["kind"] == "candidate" and _current_rule(r)],
            "control": [r for r in same if r["kind"] in ("control", "matched")], "rejected": [r for r in same if r["kind"] == "rejected"]}
    out = {}
    for k, xs in sets.items():
        rs = [r["r_multiple"] for r in xs]
        out[k] = {"n": len(rs), "win_rate": _r(100 * _mean([x > 0 for x in rs]), 1) if rs else None, "avg_r": _r(_mean(rs))}
    return out


def build(rows: Optional[List[Dict]] = None) -> Dict:
    import shadow
    rows = learning._rows() if rows is None else rows
    every = [r for r in rows if r.get("direction") == "buy" and r.get("bar_date")]
    buy = [r for r in every if shadow.counts_as_filled(r)]
    cand = [r for r in buy if r["kind"] == "candidate"]
    sent_all = [r for r in cand if r.get("sent")]
    sent = [r for r in sent_all if _closed(r)]
    days = {r["bar_date"] for r in sent}
    same = [r for r in buy if r["bar_date"] in days and not r.get("sent")]
    pool = [r for r in same if r["kind"] == "candidate" and _closed(r) and _current_rule(r)]
    ctrl = [r for r in same if r["kind"] in ("control", "matched") and _closed(r)]
    rej = [r for r in same if r["kind"] == "rejected" and _closed(r)]
    L = _overlap(sent) if sent else qs.DEFAULT_HOLD_DAYS
    pend = lambda f: sum(1 for r in same if r.get("status") == "pending" and f(r))
    groups = {
        "sent": _group(sent, L, sum(r.get("status") == "pending" for r in sent_all)),
        # 沒結案的候選沒有載入週線特徵，未結案數只能依分數算
        "pool": _group(pool, L, pend(lambda r: r["kind"] == "candidate" and (r.get("score") or 0) >= _min_score())),
        "control": _group(ctrl, L, pend(lambda r: r["kind"] in ("control", "matched"))),
        "rejected": _group(rej, L, pend(lambda r: r["kind"] == "rejected"))}
    rule = [r for r in sent if _current_rule(r)]
    by = lambda xs: _day_map(xs, lambda r: r["r_multiple"])
    old = _fill_v1(every)
    pend_days = {r["bar_date"] for r in sent_all if r.get("status") == "pending"}
    d = {"ok": True, "schema": SCHEMA, "stat_ver": qs.STAT_VERSION,
         "computed_at": datetime.now(TPE).strftime("%Y-%m-%d %H:%M"),
         "data_through": max((r["bar_date"] for r in buy), default=None),
         "sent_first": min(days, default=None), "sent_last": max(days, default=None),
         "readiness": _readiness(sent, {r["bar_date"] for r in buy}, L), "groups": groups,
         "sent_detail": {"current_rule": _group(rule, L), "n_old_rule": len(sent) - len(rule),
                         "n_unfillable": old["sent"]["n"] - len(sent),
                         "mature": _group([r for r in sent if r["bar_date"] not in pend_days], L)},
         "fill_rule": shadow.fill_rule_info([r for r in every if _closed(r)]), "fill_v1": old,
         "attribution": _attribution(sent, by(pool), by(ctrl), L),
         "edge": _edge(cand, [r for r in buy if r["kind"] in ("control", "matched")]),
         "breakeven": _breakeven(sent), "stops": _stops(sent),
         "factors": _factors([r for r in cand if _closed(r)])}
    d["conclusions"] = conclusions(d)
    log_summary(d)
    return d


def log_summary(d: Dict) -> str:
    """一行彙總（只有數字，不含個股）：站外無法直接查資料庫，靠這行 log 看結果。"""
    f = lambda x: "-" if x is None else (f"{x:g}" if isinstance(x, (int, float)) else str(x))
    ci = lambda c: f"[{f(c[0])},{f(c[1])}]"
    g, a, b, s, fa, rd = (d[k] for k in ("groups", "attribution", "breakeven", "stops", "factors", "readiness"))
    parts = [f"through={f(d['data_through'])}", f"enough={int(rd['enough'])}", f"days={rd['signal_days']}/{rd['need_signal_days']}",
             f"L={rd['overlap_days']}", f"seg={f(rd['segments'])}"]
    parts += [f"{k}:n={v['n']},d={v['days']},pend={f(v['pending'])},win={f(v['win_rate'])}{ci(v['win_rate_ci95'])},"
              f"avgR={f(v['avg_r'])}{ci(v['avg_r_ci95'])},medR={f(v['median_r'])},stgR={f(v['staged_avg_r'])}/{v['staged_n']}"
              for k, v in g.items()]
    m = d["sent_detail"]
    parts += [f"cur_rule:n={m['current_rule']['n']},win={f(m['current_rule']['win_rate'])},avgR={f(m['current_rule']['avg_r'])}",
              f"mature:n={m['mature']['n']},win={f(m['mature']['win_rate'])}", f"unfillable={m['n_unfillable']}"]
    parts += [f"attr:n={a['n']}," + ",".join(f"{k}={f(a[k]['avg_r'])}{ci(a[k]['ci95'])}" for k in PART_ZH)]
    e = d["edge"]
    parts += [f"edge:n={e['n']},d={e['days']},cand={f(e['avg_r'])},ctrl={f(e['control_avg_r'])},diff={f(e['diff'])}{ci(e['ci95_block'])},"
              f"matched={f(e['matched']['diff'])}{ci(e['matched']['ci95_block'])}/{e['matched']['days']}d,"
              f"mde={f(e['power']['min_detectable'])},need02={f(e['power']['days_needed']['0.2'])}"]
    parts += [f"be:W={f(b['avg_win_r'])},L={f(b['avg_loss_r'])},need={f(b['need_win_rate'])},act={f(b['actual_win_rate'])}"]
    sp = s["loss_split"]
    parts += [f"stop:share={f(s['share'])},half={f(s['reached_half_r'])},one={f(s['reached_one_r'])},days={f(s['median_days'])},"
              f"gap={f(sp['entry_gap'])},through={f(sp['through_stop'])},cost={f(sp['cost'])},n={sp['n']}"]
    parts += [f"factor:enough={int(fa['enough'])},tested={fa['n_tested']},passed={fa['n_passed']},days={fa['days']},top="
              + ";".join(f"{x['factor']}={f(x['ic'])}(p={f(x['p'])})" for x in fa["items"][:5])]
    line = "[WINRATE] " + " | ".join(parts)
    logger.info(line)
    return line
