"""停損率 87% 改善方案的帳戶層回測（研究工具；不被 app 匯入、不影響線上行為）。

背景：2026-12-02 健檢顯示停損率 20／23＝87%。使用者決定「先回測再決定」，比較三個在
docs/research/LOSS_ATTRIBUTION_1129.md 第六節列出的方案：
  O1 弱勢市場減碼：大盤中期趨勢 bearish（data_fetcher._regime_from_closes 同一判定）時，做多部位減半；
     變體 O1s 為弱勢時不做多。
  O2 依實際停損調整部位：實際停損平均虧 1.39R（跳空穿越＋成本），部位改以「預期實際虧損」＝
     1 ＋ 該筆來回成本（cost_r）＋ 跳空平均（0.178＋0.056，見歸因報告第二節）定價，讓實際虧損接近設定的 2%。
  O3 收緊同日上限：每天最多新進 1 檔（變體 O3b：2 檔）。
  ALL：O1＋O2＋O3 同時。

輸入：research/champion_replay.py 的輸出（每筆候選訊號的淨 R，已含成本與跳空）。
帳戶規則比照正式系統（config.py／risk_manager.py／scanner.py）：
  · 每筆風險 MAX_RISK_PER_TRADE＝2%；同時最多 MAX_SIMULTANEOUS_POSITIONS＝5 檔；
  · 全部未平倉的停損風險合計 ≤ open_risk_cap()＝6%，放不下就縮小（< 0.5% 不進場），同 fit_to_cash；
  · 同一天的候選依分數由高到低（正式系統 08:20 以穩健分數排序，重播沒有 5 次掃描，故以分數代替）；
  · 同一檔已持有不重複進場；以訊號隔日開盤成交日起算持有、出場日釋放名額與風險。
報酬以「本金百分比、不複利」累加（方便和 R 對照），最大回撤以累計曲線計算。
不確定性：每筆平均 R 以「訊號日」為叢集的拔靴 95% 信賴區間（同一天的訊號高度相關）。
樣本切分：2020–2023 找規律、2024–2026 驗證（與 CHAMPION_REPLAY_2020_2026.md 相同，方案在看結果前已定）。

用法：python research/portfolio_options_1202.py replay.csv > report.md
"""
import csv
import random
import sys
from collections import defaultdict

RISK = 0.02            # config.MAX_RISK_PER_TRADE
MAX_POS = 5            # config.MAX_SIMULTANEOUS_POSITIONS
OPEN_CAP = 0.06        # risk_manager.open_risk_cap() = MAX_DAILY_RISK
MIN_SIZE = 0.005       # 縮到不足 0.5% 不進場（fit_to_cash 縮到不足一張即不發，近似）
GAP_ALLOW = 0.178 + 0.056   # 歸因報告：跳空穿越停損 0.178R＋進場跳空 0.056R
PERIODS = [("全期 2020–2026", "2020-01-01", "2099-12-31"),
           ("找規律 2020–2023", "2020-01-01", "2023-12-31"),
           ("驗證 2024–2026", "2024-01-01", "2099-12-31")]


def load(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("status") != "final" or not r.get("champion_r") or not r.get("exit_date") or not r.get("fill_date"):
                continue
            try:
                r["R"] = float(r["champion_r"])
                r["score"] = float(r.get("score") or 0)
                r["cost_r"] = float(r.get("cost_r") or 0)
            except ValueError:
                continue
            rows.append(r)
    return rows


def simulate(rows, start, end, weak="none", realized=False, day_cap=None, seed=7):
    """回傳成交清單（每筆含 size、pnl）與每日累計曲線。"""
    rnd = random.Random(seed)
    by_day = defaultdict(list)
    for r in rows:
        if start <= r["signal_date"] <= end:
            by_day[r["signal_date"]].append(r)
    open_pos = []            # (exit_date, ticker, risk_budget)
    trades, curve, cum = [], [], 0.0
    for day in sorted(by_day):
        # 釋放「出場日早於今天進場日」的部位（今天的候選於明日開盤成交，出場日 ≤ 今天者名額已空出）
        open_pos = [p for p in open_pos if p[0] > day]
        cands = by_day[day][:]
        rnd.shuffle(cands)                                   # 同分時隨機，避免代碼順序偏誤
        cands.sort(key=lambda x: -x["score"])
        new_today = 0
        for r in cands:
            if len(open_pos) >= MAX_POS or (day_cap is not None and new_today >= day_cap):
                break
            if any(p[1] == r["ticker"] for p in open_pos):
                continue
            size = RISK
            if weak != "none" and r["direction"] == "buy" and r.get("regime") == "bearish":
                if weak == "skip":
                    continue
                size *= 0.5
            exp_loss_mult = (1 + max(0.0, r["cost_r"]) + GAP_ALLOW) if realized else 1.0
            size = size / exp_loss_mult                      # 讓「預期實際虧損」≈ 原設定風險
            budget_used = sum(p[2] for p in open_pos)
            room = OPEN_CAP - budget_used
            need = size * exp_loss_mult if realized else size
            if need > room:
                size = room / exp_loss_mult if realized else room
                need = room
            if size < MIN_SIZE / (exp_loss_mult if realized else 1.0) or need <= 0:
                continue
            open_pos.append((r["exit_date"], r["ticker"], need))
            pnl = r["R"] * size
            trades.append({"day": day, "R": r["R"], "size": size, "pnl": pnl, "result": r.get("result"),
                           "dir": r["direction"], "exit": r["exit_date"]})
            new_today += 1
        day_pnl = sum(t["pnl"] for t in trades if t["day"] == day)
        cum += day_pnl
        curve.append(cum)
    return trades, curve


def curve_by_exit(trades):
    """★ 2026-12-02 Codex 審查 [21]：simulate() 的曲線把整筆最終損益記在「訊號日」（事先知道結果），
    回撤會被低估、時點也不對。這裡改在「出場日」才認列損益，較接近帳戶實際看到的權益變化。
    仍非逐日盯市（重播沒有每日收盤估值），分批停利也一律記在最終出場日——是近似值，報告須標明。"""
    by_exit = defaultdict(float)
    for t in trades:
        by_exit[t["exit"]] += t["pnl"]
    cum, curve = 0.0, []
    for d in sorted(by_exit):
        cum += by_exit[d]
        curve.append(cum)
    return curve


def max_dd(curve):
    peak, dd = 0.0, 0.0
    for x in curve:
        peak = max(peak, x)
        dd = min(dd, x - peak)
    return dd


def boot_ci(trades, n=2000, seed=11):
    days = defaultdict(list)
    for t in trades:
        days[t["day"]].append(t["R"])
    keys = list(days)
    if not keys:
        return (None, None)
    rnd = random.Random(seed)
    means = []
    for _ in range(n):
        smp = [x for k in (rnd.choice(keys) for _ in keys) for x in days[k]]
        means.append(sum(smp) / len(smp))
    means.sort()
    return means[int(0.025 * n)], means[int(0.975 * n)]


def summarize(trades, curve):
    n = len(trades)
    if not n:
        return None
    avg_r = sum(t["R"] for t in trades) / n
    win = sum(1 for t in trades if t["R"] > 0) / n
    stop = sum(1 for t in trades if t["result"] == "sl") / n
    ret = sum(t["pnl"] for t in trades)
    dd = max_dd(curve)
    dd_exit = max_dd(curve_by_exit(trades))
    lo, hi = boot_ci(trades)
    return {"n": n, "avg_r": avg_r, "ci": (lo, hi), "win": win, "stop": stop, "ret": ret, "dd": dd, "dd_exit": dd_exit,
            "ret_dd": (ret / -dd) if dd < 0 else None, "avg_size": sum(t["size"] for t in trades) / n}


SCENARIOS = [
    ("基準（現行規則）", dict()),
    ("O1 弱勢市場做多減半", dict(weak="half")),
    ("O1s 弱勢市場不做多", dict(weak="skip")),
    ("O2 依實際停損調整部位", dict(realized=True)),
    ("O3 每天最多 1 檔", dict(day_cap=1)),
    ("O3b 每天最多 2 檔", dict(day_cap=2)),
    ("ALL O1＋O2＋O3", dict(weak="half", realized=True, day_cap=1)),
]


def main(path):
    rows = load(path)
    longs = [r for r in rows if r["direction"] == "buy"]
    print(f"# 停損率改善方案：帳戶層回測\n\n輸入：`{path.split('/')[-1]}`，已定案候選 {len(rows)} 筆"
          f"（做多 {len(longs)}、放空 {len(rows) - len(longs)}），{len({r['ticker'] for r in rows})} 檔。\n")
    for title, s, e in PERIODS:
        print(f"\n## {title}\n")
        print("| 方案 | 交易數 | 每筆平均 R（95% CI） | 勝率 | 停損率 | 累計報酬（本金%） | 最大回撤（訊號日歸因） "
              "| 最大回撤（出場日認列） | 報酬／回撤 | 平均部位風險 |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for name, kw in SCENARIOS:
            tr, cv = simulate(rows, s, e, **kw)
            m = summarize(tr, cv)
            if not m:
                print(f"| {name} | 0 | — | — | — | — | — | — | — | — |")
                continue
            ci = f"{m['ci'][0]:+.3f}～{m['ci'][1]:+.3f}" if m["ci"][0] is not None else "—"
            rd = f"{m['ret_dd']:.2f}" if m["ret_dd"] is not None else "—"
            print(f"| {name} | {m['n']} | {m['avg_r']:+.3f}（{ci}） | {m['win']:.0%} | {m['stop']:.0%} | "
                  f"{m['ret'] * 100:+.1f}% | {m['dd'] * 100:.1f}% | {m['dd_exit'] * 100:.1f}% | {rd} | "
                  f"{m['avg_size'] * 100:.2f}% |")


if __name__ == "__main__":
    main(sys.argv[1])
