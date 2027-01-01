"""籌碼排行（chip_ranks.py）與類股指數回補、多日強弱（sector_index.py）。數字和照定義直接算的答案比對；全部離線。"""
import json
import os
import re

import pytest

import chip_ranks as cr
import company_info as ci
import gap_repair as gr
import market_history as mh
import official_bars as ob
import sector_index as si
import stock_universe as su
from fundamentals import _TWSE_WEB_MARGIN_FIELDS as MF
from state_store import store
from tests.test_price_ranks_1228 import _put
from tests.test_ui_data_1228 import DS, _get, env, member, owner  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY, PREV = DS[-1], DS[-2]


@pytest.fixture()
def w(env, monkeypatch):  # noqa: F811
    for f in (ob._ensure, gr._ensure, mh.ensure_tables):
        f()
    with store._conn() as c:
        for t in ("official_daily_bars", "display_fill", "inst_daily", "inst_daily_otc"):
            c.execute(f"DELETE FROM {t}")
        for k in (cr.META, si.META, "inst_partial", f"inst_source:{DAY}", f"inst_source:{PREV}"):
            c.execute("DELETE FROM meta WHERE key=?", (k,))
    cr._reset_for_test(), si._reset_for_test()
    monkeypatch.setattr(mh, "prev_days", lambda day, n: [d for d in reversed(DS) if d < day][:n])
    monkeypatch.setattr(cr, "MARGIN_MIN", {"TSE": 1, "OTC": 1})
    monkeypatch.setattr(ci, "_dispersion_history", lambda: {})
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [{"code": c, "name": f"測試{c}", "sector": "甲" if c < "1103" else "乙"} for c in ("1101", "1102", "1103", "1104", "6101")])
    #                      收盤（分）、開、高、低、參考價、股數
    _put("TSE", DAY, {"1101": (5000, 5000, 5000, 5000, 4900, 2_000_000), "1102": (3000, 3000, 3000, 3000, 3000, 10_000_000),
                      "1103": (2000, 2000, 2000, 2000, 2100, 499_000), "1104": (1000, 1000, 1000, 1000, 1000, 800_000), "0050": (9000, 9000, 9000, 9000, 9000, 50_000_000)})
    _put("OTC", DAY, {"6101": (8000, 8000, 8000, 8000, 7900, 1_000_000)})


def _inst(day, rows):
    assert store.upsert_inst_daily(day, {c: {"name": c, "foreign_net": f, "trust_net": t, "total_net": f + t} for c, (f, t) in rows.items()}) == len(rows)


def _k(kind, **a):
    return [(i["code"], i["v"]) for i in cr.ranking(kind, **a)["items"]]


def test_share_of_volume_is_net_over_same_day_volume(w):
    _inst(DAY, {"1101": (300, -100), "1102": (-2500, 10), "1103": (400, 400), "1104": (0, 80), "0050": (30000, 0)})
    assert cr.refresh()["state"] == "ok"
    assert _k("iv_fb") == [("1101", 15.0)]                 # 300 ÷ 2,000 張；1103 量不到 500 張、0050 是 ETF、1104 是 0 都不列
    assert _k("iv_fs") == [("1102", -25.0)] and _k("iv_ts") == [("1101", -5.0)]
    assert _k("iv_tb") == [("1104", 10.0), ("1102", 0.1)] and _k("iv_tb", sector="甲") == [("1102", 0.1)]
    x = cr.ranking("iv_fb")
    assert x["date"] == DAY and x["items"][0]["net"] == 300 and x["items"][0]["change_pct"] == 2.04 and x["items"][0]["name"] == "測試1101"
    assert cr.refresh()["state"] == "same"


def test_partial_or_relayed_days_are_skipped_and_other_day_volume_is_never_used(w):
    _inst(DAY, {"1101": (300, 0)}), _inst(PREV, {"1101": (100, 0)})
    store.set_meta(f"inst_source:{DAY}", {"source": "finmind"})
    cr.refresh(force=True)
    x = cr.ranking("iv_fb", "TSE")                         # 退回前一天，但前一天沒有官方成交量：不列，也不拿今天的量去除
    assert x["items"] == [] and x["markets"]["TSE"]["date"] == PREV and x["markets"]["TSE"]["why"] == "no_bars" and x["date"] is None


def _margin_report(rows, date=DAY, fields=None, stat="OK"):
    return {"stat": stat, "date": date.replace("-", ""), "tables": [{"title": "信用交易統計", "fields": ["項目"], "data": [["融資"]]},
            {"title": "融資融券彙總", "fields": fields or MF, "data": [[c, c, "0", "0", "0", p, n] + ["0"] * 8 + [""] for c, p, n in rows]}]}


def test_margin_change_uses_both_balances_of_the_same_report(w):
    assert cr.record_margin_report(_margin_report([("1101", "1,000", "1,250"), ("1102", "0", "40"), ("1104", "900", "300"), ("0050", "1", "9999")]))
    assert not cr.record_margin_report(_margin_report([("1101", "1,000", "1,250"), ("1102", "0", "40"), ("1104", "900", "300"), ("0050", "1", "9999")]))   # 內容相同不重寫
    cr.refresh()
    up = cr.ranking("mg_up")["items"]
    assert [(i["code"], i["v"], i["pct"], i["balance"]) for i in up] == [("1101", 250, 25.0, 1250), ("1102", 40, None, 40)]
    assert _k("mg_dn") == [("1104", -600)]
    for bad in (_margin_report([("1101", "1", "2")], fields=["代號"]), _margin_report([("1101", "1", "2")], stat="沒有資料"), {}, None, _margin_report([("1101", "", "x")])):
        assert not cr.record_margin_report(bad)


def test_two_markets_on_different_days_are_not_mixed(w):
    cr.save_margin("TSE", PREV, {"1101": [5, 1]}), cr.save_margin("OTC", DAY, {"6101": [90, 100]})
    _put("TSE", PREV, {"1101": (5000, 5000, 5000, 5000, 4900, 2_000_000)})
    cr.refresh()
    x = cr.ranking("mg_dn")
    assert x["dates_mismatch"] and x["date"] == DAY and [i["code"] for i in x["items"]] == ["6101"] and cr.ranking("mg_up")["items"] == []
    assert _k("mg_up", market="TSE") == [("1101", 4)]


def test_too_few_rows_means_incomplete_and_is_not_saved(w, monkeypatch):
    monkeypatch.setattr(cr, "MARGIN_MIN", {"TSE": 800, "OTC": 500})
    assert not cr.record_margin_report(_margin_report([("1101", "1", "2")])) and gr.filled(cr.MARGIN_KIND["TSE"], DAY) == {}


def test_big_holder_change_needs_the_previous_week(w, monkeypatch):
    from datetime import datetime, timedelta
    d = lambda n: (datetime.fromisoformat(DAY) - timedelta(days=n)).strftime("%Y%m%d")  # noqa: E731
    H = {"1101": f"{d(14)}:60,50,5,100;{d(7)}:60,51.2,5,100;{d(0)}:60,52.45,5,100", "1102": f"{d(7)}:60,40,5,1;{d(0)}:60,39.9,5,1", "1104": f"{d(14)}:60,10,5,1;{d(0)}:60,30,5,1", "6101": f"{d(7)}:1,,1,1;{d(0)}:1,5,1,1"}
    monkeypatch.setattr(ci, "_dispersion_history", lambda: H)
    cr.refresh()
    assert _k("bg_up") == [("1101", 1.25)] and _k("bg_dn") == [("1102", -0.1)]      # 1104 上週沒有、6101 上週缺值：不列
    x = cr.ranking("bg_up")
    assert x["markets"]["TSE"]["prev"] == f"{d(7)[:4]}-{d(7)[4:6]}-{d(7)[6:]}" and x["items"][0]["k1000_prev"] == 51.2
    monkeypatch.setattr(ci, "_dispersion_history", lambda: {"1101": f"{d(14)}:60,50,5,1;{d(0)}:60,52,5,1"})
    cr.refresh(force=True)
    x = cr.ranking("bg_up")
    assert x["items"] == [] and x["date"] is None and x["markets"]["TSE"]["why"] == "no_prev_week"


def test_collect_only_asks_for_what_is_missing(w, monkeypatch):
    import freshness
    import official_pack as op
    import twse_http
    seen = []
    monkeypatch.setattr(freshness, "expected_date", lambda *a, **k: DAY)
    monkeypatch.setattr(twse_http, "www_down", lambda: False)
    monkeypatch.setattr(gr, "_twse", lambda u, d: seen.append(u) or _margin_report([("1101", "1", "2")]))
    monkeypatch.setattr(op, "_margin_rows", lambda m: seen.append(m) or {"6101": {"date": PREV, "mb": 3.0, "mp": 1.0}})
    assert cr.collect() == {"TSE": "ok", "OTC": "ok"} and len(seen) == 2 and DAY.replace("-", "") in seen[0]
    assert cr.collect() == {"TSE": "have", "OTC": "none"}                            # 上櫃回的是前一天：照它的日期存，下一輪再問
    assert gr.filled(cr.MARGIN_KIND["OTC"], PREV) == {PREV: {"6101": [3, 1]}}
    monkeypatch.setattr(gr, "_twse", lambda u, d: (_ for _ in ()).throw(ob.NoData("x")))
    with store._conn() as c:
        c.execute("DELETE FROM display_fill")
    assert cr.collect()["TSE"] == "NoData"


# ───────── 類股指數 ─────────
NAMES = [f"{c}{c}類指數" for c in "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥天地"]


def _index_report(day, base=100.0, chg=1.0, title_day=None):
    y, m, d = (title_day or day).split("-")
    row = lambda n, c: [n, f"{c:,.2f}", "<p style ='color:red'>+</p>", f"{chg:.2f}", f"{chg / (c - chg) * 100:.2f}", ""]  # noqa: E731
    return {"stat": "OK", "date": day.replace("-", ""), "tables": [
        {"title": f"{int(y) - 1911}年{m}月{d}日 價格指數(臺灣證券交易所)", "fields": ["指數", "收盤指數", "漲跌(+/-)", "漲跌點數", "漲跌百分比(%)", "特殊處理註記"],
         "data": [row("發行量加權股價指數", base * 100)] + [row(n, base + i) for i, n in enumerate(NAMES)]},
        {"title": f"{int(y) - 1911}年{m}月{d}日 報酬指數(臺灣證券交易所)", "fields": ["報酬指數", "收盤指數", "漲跌(+/-)", "漲跌點數", "漲跌百分比(%)", "特殊處理註記"], "data": [["發行量加權股價報酬指數", "9", "", "0", "0", ""]]}]}


def test_past_day_report_joins_history_without_replacing_the_latest(w):
    assert si.record_report(_index_report(DS[-1], 200), DS[-1]) and si.record_report(_index_report(DS[-6], 100), DS[-6])
    v = store.read_meta(si.META)[1]
    assert v["d"] == [DS[-6], DS[-1]] and v["last"]["date"] == DS[-1] and v["t"] == [10000.0, 20000.0] and v["s"][NAMES[3]] == [103.0, 203.0]
    assert not si.record_report(_index_report(DS[-3]), DS[-4]) and not si.record_report(_index_report(DS[-3], title_day=DS[-4]), DS[-3])     # 日期對不上不存
    assert not si.record_report({"stat": "很抱歉，沒有符合條件的資料!"}, DS[-3]) and si.stored_days() == {DS[-6], DS[-1]}


def test_multi_day_strength_needs_the_exact_base_day(w):
    for i, b in ((-1, 220), (-6, 200), (-20, 150)):
        si.record_report(_index_report(DS[i], b), DS[i])
    si._reset_for_test()
    p = si.payload()
    assert set(p["spans"]) == {"5"} and p["spans"]["5"]["from"] == DS[-6] and p["spans"]["5"]["taiex"] == 10.0          # 第 20 個交易日前是 DS[-21]：沒存到就不給
    assert p["spans"]["5"]["items"][NAMES[0]] == 10.0 and p["spans"]["5"]["items"][NAMES[10]] == round((230 / 210 - 1) * 100, 2)


def test_nightly_backfill_keeps_the_sector_indices_of_the_same_response():
    src = open(os.path.join(ROOT, "official_bars.py"), encoding="utf-8").read()
    assert "rows = parse_mi_index(raw, day)" in src and "sector_index.record_report(raw, day)" in src
    assert gr.GOAL["sector"] == 61 and set(gr.GOAL) - {"breadth"} == set(gr.FETCH) and set(gr.GOAL) == set(gr.NAMES)


# ───────── 權限與邊界 ─────────
def test_endpoint_is_read_only_and_member_visible(w, member):  # noqa: F811
    c = member["c"]
    cr.save_margin("TSE", DAY, {"1101": [5, 1]})
    cr.refresh()
    j = _get(c, "/api/market/chip-ranks?kind=mg_up&market=TSE")
    assert j["items"][0]["code"] == "1101" and j["group"] == "mg"
    assert c.get("/api/market/chip-ranks?kind=x").status_code == 400 and c.get("/api/market/chip-ranks?kind=mg_up&market=X").status_code == 400


def test_streaks_match_plain_count_and_never_cross_an_unknown_day(w):
    import random
    rnd, D, codes = random.Random(3), DS[::-1][:12], [str(1101 + i) for i in range(30)]
    net = {d: {c: (rnd.choice([-5, 0, 7, 9, 9, 9]), rnd.choice([4, 4, 4, -3])) for c in codes} for d in D}
    for d in D:
        _inst(d, net[d])

    def want(c, i, days):
        n = 0
        for d in days:
            x = net[d][c][i]
            if not x or n and (x > 0) != (n > 0):
                break
            n += 1 if x > 0 else -1
        return n
    cr.refresh(force=True)
    day, R = cr.streaks()["TSE"]
    assert day == DAY and R == {c: [want(c, i, D[:10]) for i in (0, 1)] for c in codes} and max(abs(x) for v in R.values() for x in v) >= 4
    store.set_meta("inst_partial", {D[3]: 1})                      # 第 4 天只抓到一部分：只數得到前 3 天
    cr.refresh(force=True)
    assert cr.streaks()["TSE"][1] == {c: [want(c, i, D[:3]) for i in (0, 1)] for c in codes}


def test_only_display_code_touches_chip_ranks():
    """掃描、選股、評分、風控、回測都不可讀；抓資料的程式只能順手寫入。"""
    seen = {}
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "node_modules", "__pycache__") and not d.startswith(".")]
        for f in files:
            if f.endswith(".py"):
                s = open(os.path.join(base, f), encoding="utf-8").read()
                if re.search(r"\bchip_ranks\b|margin_stk_", s):
                    seen[os.path.relpath(os.path.join(base, f), ROOT)] = set(re.findall(r"\bchip_ranks\.(?!py\b)(\w+)", s))
    seen.pop("chip_ranks.py")
    assert seen == {"scheduled_jobs.py": {"collect", "refresh"}, "gap_repair.py": {"record_margin_report", "MARGIN_KIND"}, "data_fetcher.py": {"record_margin_report"},
                    os.path.join("routes", "market.py"): {"KINDS", "ranking"}, "members.py": {"margin_latest"},
                    "radar_extra.py": {"streaks"},          # 12/29 自選股「籌碼」欄，只供顯示
                    os.path.join("engine", "accuracy.py"): set(),      # 1/1 每天和官方原始檔核對，只讀
                    "accuracy_fix.py": {"parse_margin_report", "MARGIN_KIND"}}      # 1/1 站主核准：和官方不同時改正融資存檔


def test_old_per_stock_margin_is_pruned(w):
    cr.save_margin("TSE", "2025-12-01", {"1101": [5, 1]}), cr.save_margin("TSE", DAY, {"1101": [5, 1]})
    assert gr.prune() >= 1 and set(gr.filled(cr.MARGIN_KIND["TSE"], "2025-01-01")) == {DAY}


def test_saved_blob_stays_small(w):
    cr.save_margin("TSE", DAY, {"1101": [5, 1]})
    cr.refresh()
    assert len(json.dumps(store.read_meta(cr.META)[1])) < 5000
