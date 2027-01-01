"""同一天名額有限時怎麼挑（2027-01-01；研究工具，不被 app 匯入、不影響任何線上行為）。

背景：正式系統以「分數扣追高，同分依代號」排序，名額不夠時由前面的先佔。回放顯示分數和結果幾乎無關（同日相關 0.029）。
問題：換一種排序，挑到的股票會不會比「同一天隨便挑」好？

★ 以下設計在看到結果之前寫死（先提交本檔、再執行），不依結果增刪：
  資料：research/stop_rate_1202 的七年回放做多訊號（排除大盤空頭日），價格為 yfinance 還原日 K，只用到訊號日收盤為止。
  排序：S0 現行（分數高的在前）；另外五個候選
        C1 成交金額大（20 日平均收盤 × 量）
        C2 波動低（ATR%）
        C3 接近一年高點（收盤 ÷ 近 250 日最高價）
        C4 近 120 日漲幅大
        C5 離均線近（ext_atr 小，不追高）
      同值一律依代號小的在前；算不出來的排最後。
  主要終點：只看候選數大於 K 的日子，每天「前 K 檔平均淨 R − 當天全部候選平均淨 R」（後者就是隨機挑的期望值），
      每個訊號日一票，K＝2。
  判定（五個候選都要同時符合才算通過）：
      (1) 2020–2023 的 Bonferroni（5 個）區塊區間下界 > 0；(2) 2024–2026 的 95% 區塊區間下界 > 0；
      (3) K＝1 與 K＝3 全期差值也 > 0；(4) 每筆截在 ±3R 後，全期差值仍 > 0（不是靠少數大單）。
      S0 只描述，不列入多重比較。沒有通過就維持現行排序，不提案。
  輔助（只描述，不參與判定）：帳戶模擬，同時最多 5 檔、每筆 2%、未平倉風險合計 6%（放不下就不進場），
      和 1,000 次隨機排序比較落在第幾百分位。
  已知限制：
      · C2、C3、C4 的類似濾網先前測過（TRIAL_LEDGER T27、T19、T18），不是完全沒看過；C5 的分組平均也曾粗略看過（只有 C5）。
      · 回放只含現在還在交易的股票（倖存者偏差）；沒有產業、法人、營收與當時的籌碼分數，所以「分散產業」不能測，
        S0 用的也是回放分數，比正式分數少了這些加減分。
      · 正式系統同產業只留一檔、同群組最多兩檔；這裡沒有套用。

用法：python research/slot_study_0101.py --hist <每檔一個 JSON 的資料夾> [--out 結果.json]
"""
import argparse
import csv
import gzip
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SIGNALS = os.path.join(ROOT, "research", "stop_rate_1202", "replay400_20200101_20261201.csv.gz")
SPLIT = "2024-01-01"
RULES = ("S0", "C1", "C2", "C3", "C4", "C5")
BONF5 = 2.576 / 1.96
K_MAIN = 2
N_RANDOM = 1000


def features(h, day):
    """訊號日收盤為止的三個特徵；資料不足回 None。"""
    i = h["ix"].get(day)
    if i is None or i < 120:
        return None, None, None
    amt = sum(h["c"][j] * h["v"][j] for j in range(i - 19, i + 1)) / 20
    hi = max(h["h"][max(0, i - 249):i + 1])
    return amt, h["c"][i] / hi if hi > 0 else None, h["c"][i] / h["c"][i - 120] - 1 if h["c"][i - 120] > 0 else None


def load(folder):
    H = {}
    with gzip.open(SIGNALS, "rt", encoding="utf-8") as f:
        raw = [r for r in csv.DictReader(f) if r["direction"] == "buy" and r["status"] == "final"
               and r["regime"] != "bearish" and r["champion_r"]]
    for tk in {r["ticker"] for r in raw}:
        p = os.path.join(folder, f"{tk}.json")
        if os.path.exists(p):
            h = json.load(open(p, encoding="utf-8"))
            h["ix"] = {d: i for i, d in enumerate(h["dates"])}
            H[tk] = h
    out = []
    for r in raw:
        amt, hi, mom = features(H[r["ticker"]], r["signal_date"]) if r["ticker"] in H else (None, None, None)
        neg = lambda v: None if v is None else -v
        out.append({"d": r["signal_date"], "t": r["ticker"], "r": float(r["champion_r"]), "hold": float(r["hold_days"]),
                    "fill": r["fill_date"], "exit": r["exit_date"],
                    # 每個排序鍵都是「小的在前」
                    "S0": -float(r["score"]), "C1": neg(amt), "C2": float(r["sl_pct"]) / float(r["sl_atr"]), "C3": neg(hi),
                    "C4": neg(mom), "C5": float(r["ext_atr"]) if r["ext_atr"] else None})
    return out


def order(rows, rule):
    return sorted(rows, key=lambda x: (x[rule] is None, x[rule] if x[rule] is not None else 0, x["t"]))


def days_of(rows):
    by = {}
    for x in rows:
        by.setdefault(x["d"], []).append(x)
    return by


def edge(by, rule, k, clip=None):
    """{日: [前 K 檔平均 − 當天全部平均]}，只含候選數大於 K 的日子。"""
    v = (lambda x: max(-clip, min(clip, x["r"]))) if clip else (lambda x: x["r"])
    return {d: [sum(map(v, order(rows, rule)[:k])) / k - sum(map(v, rows)) / len(rows)] for d, rows in by.items() if len(rows) > k}


def _mean(e):
    return round(sum(v[0] for v in e.values()) / len(e), 3)


def account(rows, key):
    """5 個名額、每筆 2%、合計 6%。回傳 (筆數, 總 R, 每筆平均 R)。當天收盤後挑，隔日進場；已出場的名額才空出來。"""
    open_, got = [], []
    for d, cands in sorted(days_of(rows).items()):
        open_ = [p for p in open_ if p[0] > d]
        for x in sorted(cands, key=key):
            if len(open_) >= 5 or (len(open_) + 1) * 0.02 > 0.06 + 1e-9:
                break
            if any(p[1] == x["t"] for p in open_):
                continue
            open_.append((x["exit"], x["t"]))
            got.append(x["r"])
    return len(got), round(sum(got), 1), round(sum(got) / len(got), 3)


def run(rows):
    import quant_stats as qs
    L = qs.overlap_days([x["d"] for x in rows], [x["hold"] * 5 / 7 for x in rows])
    parts = {"train": [x for x in rows if x["d"] < SPLIT], "valid": [x for x in rows if x["d"] >= SPLIT], "all": rows}
    by = {k: days_of(v) for k, v in parts.items()}
    res = {"n": len(rows), "days": len(by["all"]), "overlap": L, "missing": {c: sum(x[c] is None for x in rows) for c in RULES},
           "rules": {}}
    for c in RULES:
        o = {}
        for p in parts:
            e = edge(by[p], c, K_MAIN)
            m, ci = _mean(e), qs.block_mean_ci(e, L)
            sd = qs.day_sd(ci, m, len(e), L)
            o[p] = {"days": len(e), "diff": m, "ci95": ci, "bonf": qs.scale_ci(ci, m, BONF5),
                    "detectable": qs.min_detectable(sd, len(e), L) if sd else None}
        o["k1"], o["k3"] = _mean(edge(by["all"], c, 1)), _mean(edge(by["all"], c, 3))
        o["clip3"] = _mean(edge(by["all"], c, K_MAIN, 3))
        o["pass"] = bool(c != "S0" and o["train"]["bonf"][0] > 0 and o["valid"]["ci95"][0] > 0
                         and min(o["k1"], o["k3"], o["clip3"]) > 0)
        res["rules"][c] = o
    rnd, sims = random.Random(20270101), []
    for _ in range(N_RANDOM):
        salt = {id(x): rnd.random() for x in rows}
        sims.append(account(rows, lambda x: salt[id(x)])[2])
    sims.sort()
    res["account_random"] = {"p5": sims[49], "p50": sims[499], "p95": sims[949]}
    for c in RULES:
        n, tot, avg = account(rows, lambda x: (x[c] is None, x[c] if x[c] is not None else 0, x["t"]))
        res["rules"][c]["account"] = {"n": n, "total_r": tot, "avg_r": avg, "pct": round(sum(s < avg for s in sims) / len(sims) * 100)}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hist", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    res = run(load(a.hist))
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
