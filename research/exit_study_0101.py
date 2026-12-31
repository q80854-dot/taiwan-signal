"""出場方式研究第二輪（2027-01-01；研究工具，不被 app 匯入、不影響任何線上行為）。

問題：現行出場（分批停利、保本、到期 60 天）是不是太早把部位砍掉或賣掉？
文獻依據（摘要層級）：Kaminski & Lo (2014) 指出報酬沒有正自我相關時，停損規則會降低期望報酬；
台股個股的研究（臺大碩論 2015，2004–2014 全部上市股票）結論是停損降低風險、沒有提高報酬。

★ 以下設計在看到任何逐棒模擬結果之前寫死（先提交本檔、再執行），不依結果增刪：
  資料：research/stop_rate_1202 的 5,425 筆七年回放訊號（排除大盤空頭日，現行規則已不做），價格為 yfinance 還原日 K。
  基準：現行正式出場（V3：分批停利、到期 60 天）。方案共 4 個（VARIANTS）。
  R 的分母一律是訊號當時規劃的風險（同樣股數的損益可直接相減）；停損放寬的方案另列「同風險」口徑（R ÷ 放寬倍數）。
  判定：1. 2020–2023 挑「逐筆成對差」平均最高、且 Bonferroni（4 個）區塊區間下界 > 0 的一個；
        2. 2024–2026 同一方案的 95% 區塊區間下界 > 0 才算成立；
        3. 穩健性：每筆截在 ±3R、同風險口徑兩者的成對差在全期仍須 > 0，否則只當假說。
  已知限制：寫這份設計前，已用同一批資料的 20 日報酬做過粗估（固定抱 20 日比現行好約 0.2R），驗證期不是完全沒看過，
  所以即使通過也只能進影子層驗證。標的取自現在還在交易的股票，有倖存者偏差。

用法：python research/exit_study_0101.py --hist <每檔一個 JSON 的資料夾>
"""
import argparse
import csv
import gzip
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SIGNALS = os.path.join(ROOT, "research", "stop_rate_1202", "replay400_20200101_20261201.csv.gz")
SPLIT = "2024-01-01"
BARS_AFTER = 75
SHARES = 3000
BASE = {"id": "V3", "name": "現行（分批停利、到期 60 天）", "expire": 60, "ladder": True}
VARIANTS = [
    {"id": "X1", "name": "固定抱 28 個日曆天（約 20 個交易日）、不設停利、停損放寬 2 倍", "expire": 28, "ladder": False, "stop_mult": 2.0},
    {"id": "X2", "name": "固定抱 28 個日曆天、不設停利、原停損", "expire": 28, "ladder": False},
    {"id": "X3", "name": "現行分批停利＋漲到 1R 就保本", "expire": 60, "ladder": True, "be_after_r": 1.0},
    {"id": "X4", "name": "現行分批停利＋停損放寬 1.5 倍", "expire": 60, "ladder": True, "stop_mult": 1.5},
]
BONF_K = 2.4977 / 1.96          # 4 個方案的 Bonferroni：雙尾 α=0.05/4


def load(hist):
    import execution
    import shadow
    out, bad = [], {"no_hist": 0, "no_day": 0, "open_end": 0, "mismatch": 0}
    cache = {}
    with gzip.open(SIGNALS, "rt", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["direction"] == "buy" and r["status"] == "final" and r["regime"] != "bearish"]
    for r in rows:
        tk = r["ticker"]
        if tk not in cache:
            p = os.path.join(hist, f"{tk}.json")
            cache[tk] = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
            if cache[tk]:
                cache[tk]["ix"] = {d: i for i, d in enumerate(cache[tk]["dates"])}
        h = cache[tk]
        if not h:
            bad["no_hist"] += 1
            continue
        i = h["ix"].get(r["fill_date"])
        if not i:
            bad["no_day"] += 1
            continue
        fill0 = float(r["fill"])
        k = h["o"][i] / fill0                        # 之後的除權息會讓還原價整段縮放：以進場開盤價對齊
        entry, stop = h["o"][i], float(r["stop"]) * k
        risk = abs(float(r["entry_plan"]) - float(r["stop"])) * k
        tps = [float(r[x]) * k for x in ("tp1", "tp2", "tp3")]
        bars = [{"bar_date": h["dates"][j], "open": h["o"][j], "high": h["h"][j], "low": h["l"][j], "close": h["c"][j]}
                for j in range(i, min(len(h["c"]), i + BARS_AFTER))]
        fn = shadow._shadow_staged_pnl_factory(tk)
        res = {}
        for v in [BASE] + VARIANTS:
            o = execution.simulate_alt_exit(v, bars, entry, stop, *tps, "buy", SHARES, r["signal_date"], fn,
                                            prev_close=h["c"][i - 1])
            if not o or o["open_end"]:
                res = None
                break
            res[v["id"]] = (o["pnl"] / (risk * SHARES),
                            (datetime.strptime(o["exit_date"], "%Y-%m-%d") - datetime.strptime(r["signal_date"], "%Y-%m-%d")).days)
        if res is None:
            bad["open_end"] += 1
            continue
        if abs(res["V3"][0] - float(r["champion_r"])) > 0.05:
            bad["mismatch"] += 1                     # 價格資料已修訂、與原回放對不上：不用這一筆
            continue
        out.append({"d": r["signal_date"], "t": tk, "atr": float(r["sl_pct"]) / float(r["sl_atr"]), "size": r["size_cat"], "r": res})
    return out, bad, len(rows)


def by_day(rows, f):
    out = {}
    for x in rows:
        out.setdefault(x["d"], []).append(f(x))
    return out


def summarize(rows):
    import quant_stats as qs
    clip = lambda v: max(-3.0, min(3.0, v))
    days = sorted({x["d"] for x in rows})
    L = qs.overlap_days(days, [x["r"]["V3"][1] * 5 / 7 for x in rows])
    out = {"n": len(rows), "days": len(days), "overlap": L, "variants": {}}
    for v in [BASE] + VARIANTS:
        i, m = v["id"], v.get("stop_mult", 1.0)
        rs = [x["r"][i][0] for x in rows]
        e = {"name": v["name"], "avg_r": round(sum(rs) / len(rs), 3), "win": round(100 * sum(a > 0 for a in rs) / len(rs), 1),
             "p5": round(sorted(rs)[int(0.05 * len(rs))], 2), "hold": round(sum(x["r"][i][1] for x in rows) / len(rows), 1)}
        if i != "V3":
            for k, f in (("diff", lambda x: x["r"][i][0] - x["r"]["V3"][0]),
                         ("diff_clip", lambda x: clip(x["r"][i][0]) - clip(x["r"]["V3"][0])),
                         ("diff_same_risk", lambda x: x["r"][i][0] / m - x["r"]["V3"][0])):
                g = by_day(rows, f)
                est = sum(sum(a) for a in g.values()) / len(rows)
                ci = qs.block_mean_ci(g, L)
                e[k] = {"est": round(est, 3), "ci95": ci,
                        "bonf": [None, None] if ci[0] is None else [round(est - (est - ci[0]) * BONF_K, 3), round(est + (ci[1] - est) * BONF_K, 3)]}
        out["variants"][i] = e
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hist", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    rows, bad, n = load(a.hist)
    res = {"n_signals": n, "excluded": bad, "train": summarize([x for x in rows if x["d"] < SPLIT]),
           "valid": summarize([x for x in rows if x["d"] >= SPLIT]), "all": summarize(rows)}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    if a.out:
        json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
