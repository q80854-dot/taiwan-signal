"""多日漲跌、新高新低、量比、均線上方家數（12/28，price_ranks.py）。數字和直接照定義算的答案逐一比對；全部離線。"""
import os
import random
import re

import pytest

import market_history as mh
import official_bars as ob
import price_ranks as pr
import stock_universe as su
from state_store import store
from tests.test_ui_data_1228 import DS, _get, env, member, owner  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAYS = DS[-130:]                     # 舊到新
CODES = ["1101", "1102", "1103", "1104", "1105", "0050"]


def _put(market, day, rows):
    cols, _sha = ob._pack(rows)
    with store._conn() as c:
        names = ", ".join(ob._COLS)
        info = [r for r in c.execute("SELECT * FROM official_daily_bars LIMIT 0").description]
        extra = {d[0]: None for d in info if d[0] not in ("market", "bar_date", *ob._COLS)}
        fill = {k: (len(rows) if k in ("n", "rows", "stocks") else "t") for k in extra}
        c.execute(f"INSERT INTO official_daily_bars (market, bar_date, {names}{''.join(', ' + k for k in fill)}) "
                  f"VALUES ({', '.join('?' * (2 + len(cols) + len(fill)))})", (market, day, *cols, *fill.values()))


@pytest.fixture()
def world(env, monkeypatch):  # noqa: F811
    """6 檔 × 130 天的隨機價量；1103 在倒數第 30 天除息，1104 有一天沒成交、1105 有一天來源沒給漲跌。"""
    ob._ensure()
    with store._conn() as c:
        c.execute("DELETE FROM official_daily_bars")
        c.execute("DELETE FROM meta WHERE key=?", (pr.META,))
    pr._reset_for_test()
    monkeypatch.setattr(mh, "prev_days", lambda day, n: [d for d in reversed(DS) if d < day][:n])
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [{"code": c, "name": f"測試{c}", "sector": "測試類"} for c in CODES])
    rnd, px, vol, ref = random.Random(7), {c: [] for c in CODES}, {c: [] for c in CODES}, {c: [] for c in CODES}
    last = {c: 5000 for c in CODES}
    for i, d in enumerate(DAYS):
        for c in CODES:
            r = last[c]
            if c == "1103" and i == 100:
                r -= 200                          # 除息：參考價和前一天收盤不同
            p = max(1000, r + rnd.randint(-120, 125))
            v = rnd.randint(600, 3000) * 1000
            if c == "1104" and i == 120:
                px[c].append(None), vol[c].append(0), ref[c].append(None)
                continue
            px[c].append(p), vol[c].append(v), ref[c].append(None if c == "1105" and i == 125 else r)
            last[c] = p
        _put("TSE", d, {c: (px[c][i], px[c][i], px[c][i], px[c][i], ref[c][i], vol[c][i]) for c in CODES})
    return {"px": px, "vol": vol, "ref": ref}


def _rows():
    return {r[0]: r for r in store.read_meta(pr.META)[1]["markets"]["TSE"]["rows"]}


def test_numbers_match_plain_definitions(world):
    assert pr.refresh()["state"] == "ok" and pr.refresh()["state"] == "same"
    R = _rows()
    assert set(R) == set(CODES) - {"0050"}                     # 榜單不含 ETF
    for c in ("1101", "1102"):
        p, v = world["px"][c], world["vol"][c]
        for j, n in enumerate(pr.RET):
            assert R[c][6 + j] == round((p[-1] / p[-1 - n] - 1) * 100, 2)
        assert R[c][10] == round(v[-1] / (sum(v[-21:-1]) / 20), 2)
        prev = p[-61:-1]
        want = 1 if p[-1] > max(prev) else -1 if p[-1] < min(prev) else None
        assert (R[c][9][0] if R[c][9] else None) == want
        assert R[c][3] == p[-1] / 100


def test_adjusted_and_unknown_are_not_ranked(world):
    pr.refresh()
    R = _rows()
    assert R["1103"][6] not in (None, "adj") and R["1103"][7] not in (None, "adj")     # 除息在 30 天前：5、20 日不受影響
    assert R["1103"][8] == "adj" and R["1103"][9] == "adj"                             # 60 日跨除息：不給數字
    assert R["1105"][6] is None and R["1105"][7] is None                               # 來源沒給漲跌＝無法判斷，留空
    assert R["1104"][6] is not None and R["1104"][7] is not None                       # 沒成交那天價格沒變，期間仍可比
    j = pr.ranking("r60_up")
    assert j["adjusted"] == 1 and "1103" not in {i["code"] for i in j["items"]}


def test_trend_counts_match_brute_force(world):
    pr.refresh()
    s = pr.trend("TSE")["series"]
    assert [x["d"] for x in s] == DAYS[-60:]
    p = {c: world["px"][c] for c in CODES if c != "0050"}

    def broken(c, a, b):                                       # (a, b] 有沒有除息或無法判斷
        return (c == "1103" and a < 100 <= b) or (c == "1105" and a < 125 <= b)
    for k in (1, 7, 40, 60):
        i = len(DAYS) - k
        x = s[-k]
        for n, up, tot in ((20, "above20", "n20"), (60, "above60", "n60")):
            seq = {c: q[i - n + 1:i + 1] for c, q in p.items() if None not in q[i - n + 1:i + 1] and not broken(c, i - n + 1, i)}
            assert (x[up], x[tot]) == (sum(q[-1] > sum(q) / n for q in seq.values()), len(seq)), (k, n)
        hi = [c for c, q in p.items() if q[i] is not None and not broken(c, i - 60, i)]
        assert x["nhl"] == len(hi)
        assert x["high60"] == sum(p[c][i] > max(v for v in p[c][i - 60:i] if v is not None) for c in hi)
        assert x["low60"] == sum(p[c][i] < min(v for v in p[c][i - 60:i] if v is not None) for c in hi)


def test_missing_day_is_not_papered_over(world):
    """缺一天全市場存檔：跨過那天的期間不給數字，走勢那天留空；補回來就自動重算。"""
    gap = DAYS[-10]
    with store._conn() as c:
        row = dict(c.execute("SELECT * FROM official_daily_bars WHERE bar_date=?", (gap,)).fetchone())
        c.execute("DELETE FROM official_daily_bars WHERE bar_date=?", (gap,))
    pr.refresh()
    j = pr.ranking("r20_up")
    assert j["items"] == [] and j["markets"]["TSE"] == {"date": DAYS[-1], "have": 9, "need": 21}
    assert pr.ranking("r5_up")["markets"]["TSE"]["have"] == 6 and pr.ranking("r5_up")["total"] + pr.ranking("r5_dn")["total"] >= 3
    x = {r["d"]: r for r in pr.trend("TSE")["series"]}
    assert x[gap]["above20"] is None and x[DAYS[-9]]["above20"] is None and x[DAYS[-11]]["above20"] is not None
    with store._conn() as c:
        c.execute(f"INSERT INTO official_daily_bars ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    assert pr.refresh()["state"] == "ok"
    assert pr.ranking("r20_up")["markets"]["TSE"]["have"] == 21
    assert all(r["above20"] is not None for r in pr.trend("TSE")["series"])


def test_member_endpoints(world, member):  # noqa: F811
    pr.refresh()
    c = member["c"]
    j = _get(c, "/api/market/price-ranks?kind=vr&market=TSE")
    v = [i["v"] for i in j["items"]]
    assert v == sorted(v, reverse=True) and j["date"] == DAYS[-1] and j["source"] == "official"
    assert c.get("/api/market/price-ranks?kind=__x").status_code == 400
    assert len(_get(c, "/api/market/breadth-trend")["series"]) == 60


def test_sector_filter_runs_before_top20(world):
    pr.refresh()
    assert pr.ranking("vr", sector="沒有這一類")["items"] == [] and pr.ranking("vr", sector="測試類")["total"] == pr.ranking("vr")["total"]


def test_watch_same_as_definition(world):
    """會員彙整用的均線穿越與 60 日新高新低，和直接照定義算的答案相同；期間內有價格調整或資料不明的不列。"""
    px, seen = world["px"], 0
    broken = {"1103": 100, "1104": None, "1105": 125}
    for t in range(-12, 0):
        i = len(DAYS) + t
        got = pr.watch({"TSE": CODES, "OTC": ["5483"]}, DAYS[i])
        for c in ("1101", "1102", "0050"):
            q, want = px[c], {}
            ma = []
            for k in (20, 60):
                a, b = q[i] * k > sum(q[i - k + 1:i + 1]), q[i - 1] * k > sum(q[i - k:i])
                if a != b:
                    ma.append((k, 1 if a else -1, round(sum(q[i - k + 1:i + 1]) / k) / 100))
            if ma:
                want["ma"] = ma
            if q[i] > max(q[i - 60:i]):
                want["hl"] = (1, max(q[i - 60:i]) / 100)
            elif q[i] < min(q[i - 60:i]):
                want["hl"] = (-1, min(q[i - 60:i]) / 100)
            assert got.get(c, {}) == want, (c, DAYS[i])
            seen += bool(want)
        assert "hl" not in got.get("1103", {}) and "5483" not in got      # 60 天內除息過；沒有存檔
        if i > broken["1105"]:
            assert "1105" not in got
    assert seen >= 3
    assert pr.watch({"TSE": ["1101"]}, "2030-01-02") == {} and pr.watch({}, DAYS[-1]) == {}


def test_strategy_code_never_reads_price_ranks():
    """只供畫面：除了路由與排程，任何程式都不可讀。"""
    seen = set()
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "node_modules", "__pycache__") and not d.startswith(".")]
        for f in files:
            if f.endswith(".py") and re.search(r"\bprice_ranks\b", open(os.path.join(base, f), encoding="utf-8").read()):
                seen.add(os.path.relpath(os.path.join(base, f), ROOT))
    assert seen == {"price_ranks.py", "app.py", "scheduled_jobs.py", os.path.join("routes", "market.py"),
                    "my_notify.py"}                        # 12/29：會員收盤後彙整的文字（只通知，不進選股）
