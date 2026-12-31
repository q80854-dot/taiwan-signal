"""進場鑑別力研究（2027-01-01；研究工具，不被 app 匯入、不影響任何線上行為）。

問題 A：現行做多訊號，比「同一天隨便挑一檔、用同一套停損停利」好多少？（扣掉大盤之後的真本事）
問題 B：三個大盤／波動濾網，能不能讓留下的訊號更好？

★ 以下設計在看到結果之前寫死（先提交本檔、再執行），不依結果增刪：
  資料：research/stop_rate_1202 的七年回放做多訊號（排除大盤空頭日），價格為 yfinance 還原日 K。
  A：每筆訊號配 3 檔同日對照。從回放清單中「當天沒有訊號、20 日均量 ≥ 200 張」的股票，依 sha256(日|訊號股|對照股) 取最小的
     3 檔；停損＝收盤 − 同一個 ATR 倍數 × 該股自己的 ATR14（停損距離 >12% 的跳過，與正式規則相同）；停利倍數與訊號相同；
     隔日開盤進場、正式分批出場、60 天到期、同一套成本。主要終點＝訊號淨 R − 同日對照平均淨 R。
     對照只從 340 檔抽樣，不限產業規模，所以差距含規模與產業組成的影響。
  B：F1 加權指數近 20 日報酬 ≥ 0 才做；F2 加權指數近 20 日波動 ≤ 過去 250 日中位數才做；F3 只做同日候選中 ATR% 較低的一半
     （含中位數，當天只有 1 檔時照留）。終點＝留下組平均 − 全部平均。
     判定：2020–2023 的 Bonferroni（3 個）區塊區間下界 > 0，且 2024–2026 的 95% 區塊區間下界 > 0。
  已知限制：寫設計前已看過 ATR%、同期指數波動與結果的粗略分組（F2、F3 不是完全沒看過）；倖存者偏差同前。

★ 看到結果之後才加的穩健性檢查（--same-size）：對照只從同一個規模分類抽。理由是 2026-11-12 的配對研究發現隨機對照會高估
  選股優勢近一半（產業與規模組成不同）。這份資料沒有產業欄，只能配規模；事後加的檢查不能當成確認。

用法：python research/entry_study_0101.py --hist <每檔一個 JSON 的資料夾> [--out 結果.json]
"""
import argparse
import csv
import gzip
import hashlib
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SIGNALS = os.path.join(ROOT, "research", "stop_rate_1202", "replay400_20200101_20261201.csv.gz")
SPLIT = "2024-01-01"
K = 3
SHARES = 3000
EXPIRE = 60
BARS_AFTER = 75
MIN_VOL = 200 * 1000           # 200 張（yfinance 成交量單位為股）
BONF3 = 2.394 / 1.96
SPEC = {"expire": EXPIRE, "ladder": True}


def _hist(folder):
    out = {}
    for fn in sorted(os.listdir(folder)):
        if fn.endswith(".json"):
            h = json.load(open(os.path.join(folder, fn), encoding="utf-8"))
            h["ix"] = {d: i for i, d in enumerate(h["dates"])}
            out[fn[:-5]] = h
    return out


def _control(h, day, sl_atr, rr, tk):
    """這檔在 day 收盤後照同一套規則做多的淨 R；不符合流動性、停損過寬、隔日鎖漲停或沒走完都回 None。"""
    import execution
    import shadow
    from indicators import calc_atr
    i = h["ix"].get(day)
    if i is None or i < 60 or i + 1 >= len(h["c"]) or sum(h["v"][i - 19:i + 1]) / 20 < MIN_VOL:
        return None
    a = max(0, i - 249)
    atr = calc_atr(h["h"][a:i + 1], h["l"][a:i + 1], h["c"][a:i + 1])
    px = h["c"][i]
    if not atr.get("valid") or px <= 0:
        return None
    risk = sl_atr * atr["value"]
    if not 0.005 < risk / px <= 0.12:
        return None
    bars = [{"bar_date": h["dates"][j], "open": h["o"][j], "high": h["h"][j], "low": h["l"][j], "close": h["c"][j]}
            for j in range(i + 1, min(len(h["c"]), i + 1 + BARS_AFTER))]
    if execution.entry_blocked_by_limit("buy", bars[0], px):
        return None
    o = execution.simulate_alt_exit(SPEC, bars, bars[0]["open"], px - risk, *(px + m * risk for m in rr), "buy", SHARES, day,
                                    shadow._shadow_staged_pnl_factory(tk), prev_close=px)
    return None if not o or o["open_end"] else o["pnl"] / (risk * SHARES)


def load(folder, same_size=False):
    H = _hist(folder)
    tw = H.pop("^TWII")
    with gzip.open(SIGNALS, "rt", encoding="utf-8") as f:
        raw = [r for r in csv.DictReader(f) if r["direction"] == "buy"]
    busy = {}
    for r in raw:
        busy.setdefault(r["signal_date"], set()).add(r["ticker"])
    size = {r["ticker"]: r["size_cat"] for r in raw}
    rows = [r for r in raw if r["status"] == "final" and r["regime"] != "bearish"]
    out, n_ctrl = [], 0
    atr_day = {}
    for r in rows:
        atr_day.setdefault(r["signal_date"], []).append(float(r["sl_pct"]) / float(r["sl_atr"]))
    for r in rows:
        d, tk = r["signal_date"], r["ticker"]
        e, s = float(r["entry_plan"]), float(r["stop"])
        rr = [(float(r[x]) - e) / (e - s) for x in ("tp1", "tp2", "tp3")]
        got = []
        for _, t in sorted((hashlib.sha256(f"{d}|{tk}|{t}".encode()).hexdigest(), t) for t in H
                           if t not in busy[d] and (not same_size or size.get(t) == r["size_cat"])):
            v = _control(H[t], d, float(r["sl_atr"]), rr, t)
            if v is not None:
                got.append(v)
                if len(got) == K:
                    break
        i = tw["ix"].get(d)
        f1 = f2 = None
        if i is not None and i >= 21:
            c = tw["c"]
            f1 = c[i] >= c[i - 20]
            rv = [statistics.pstdev([c[j] / c[j - 1] - 1 for j in range(k - 19, k + 1)]) for k in range(max(21, i - 249), i + 1)]
            f2 = rv[-1] <= statistics.median(rv) if len(rv) >= 60 else None
        a = float(r["sl_pct"]) / float(r["sl_atr"])
        n_ctrl += len(got)
        out.append({"d": d, "t": tk, "r": float(r["champion_r"]), "c": sum(got) / len(got) if len(got) == K else None,
                    "F1": f1, "F2": f2, "F3": a <= statistics.median(atr_day[d]) + 1e-12, "score": float(r["score"]),
                    "hold": float(r["hold_days"])})
    return out, n_ctrl


def _by(rows, f):
    out = {}
    for x in rows:
        out.setdefault(x["d"], []).append(f(x))
    return out


def summarize(rows):
    import quant_stats as qs
    L = qs.overlap_days([x["d"] for x in rows], [x["hold"] * 5 / 7 for x in rows])
    m = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    A = [x for x in rows if x["c"] is not None]
    diff = _by(A, lambda x: x["r"] - x["c"])
    ci = qs.block_mean_ci(diff, L)
    est = sum(sum(v) for v in diff.values()) / len(A)
    nd = len(diff)
    lvl = qs.block_mean_ci(_by(A, lambda x: x["r"]), L)
    out = {"overlap": L, "A": {"n": len(A), "days": nd, "signal_r": m([x["r"] for x in A]), "signal_ci95": lvl,
                               "control_r": m([x["c"] for x in A]), "diff": round(est, 3), "diff_ci95": ci,
                               "day_sd_level": qs.day_sd(lvl, m([x["r"] for x in A]), nd, L), "day_sd_diff": qs.day_sd(ci, est, nd, L)}}
    for k in ("F1", "F2", "F3"):
        base = [x for x in rows if x[k] is not None]
        kept = [x for x in base if x[k]]
        e = m([x["r"] for x in kept]) - m([x["r"] for x in base])
        c = qs.block_diff_ci(_by(kept, lambda x: x["r"]), _by(base, lambda x: x["r"]), L)
        out[k] = {"n_kept": len(kept), "n": len(base), "kept_r": m([x["r"] for x in kept]), "base_r": m([x["r"] for x in base]),
                  "diff": round(e, 3), "ci95": c, "bonf": qs.scale_ci(c, e, BONF3), "day_sd": qs.day_sd(c, e, len({x["d"] for x in base}), L)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hist", required=True)
    ap.add_argument("--out")
    ap.add_argument("--same-size", action="store_true")
    a = ap.parse_args()
    rows, n_ctrl = load(a.hist, a.same_size)
    res = {"n": len(rows), "n_controls": n_ctrl, "train": summarize([x for x in rows if x["d"] < SPLIT]),
           "valid": summarize([x for x in rows if x["d"] >= SPLIT]), "all": summarize(rows)}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
