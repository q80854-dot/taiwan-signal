"""財經日曆資料層（calendar_store、calendar_sources、calendar_rules、calendar_macro、calendar_company）。全部離線。"""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import calendar_company as cc
import calendar_macro as cm
import calendar_rules as cr
import calendar_sources as src
import calendar_store as cs
from state_store import store

TPE = timezone(timedelta(hours=8))


def _dt(s):
    return datetime.fromisoformat(s + ":00+08:00")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    def wipe():
        cs._reset_for_test()
        for s in src.SOURCES:
            store.set_meta(cs.META + s, {})
        store.set_meta("cal_quota:bls", {})
        cs._state["tried"] = 0.0
    wipe()
    yield
    wipe()


@pytest.fixture()
def one(monkeypatch):
    """只留一個可控制的來源。"""
    box = {"fn": lambda old: {"rows": [{"k": i} for i in range(30)]}}
    m = {"name": "測試來源", "url": "https://example.gov", "cats": ("macro",), "fetch": lambda old: box["fn"](old), "at": ("07:00",), "max_age_h": 48, "min_rows": 5, "shrink": True}
    monkeypatch.setattr(src, "SOURCES", {"x": m})
    store.set_meta(cs.META + "x", {})
    yield box
    store.set_meta(cs.META + "x", {})


# ── 保存、失敗、筆數保護 ────────────────────────────────────────────────
def test_ok_then_failure_keeps_last_batch(one):
    assert cs.refresh() == {"x": "ok"}
    at = cs.rec("x")["at"]

    def boom(old):
        raise TimeoutError("read timed out")
    one["fn"] = boom
    assert "TimeoutError" in cs.refresh()["x"]
    r = cs.rec("x")
    assert len(r["rows"]) == 30 and r["at"] == at and r["fails"] == 1 and cs.stale("x")
    assert store.get_meta(cs.META + "x")["rows"] == r["rows"]                    # 資料庫裡也是上一批


def test_empty_and_shrunk_batches_do_not_overwrite(one):
    cs.refresh()
    one["fn"] = lambda old: {"rows": []}
    assert "低於下限" in cs.refresh()["x"]
    one["fn"] = lambda old: {"rows": [{"k": i} for i in range(12)]}
    assert "上一批 30 筆" in cs.refresh()["x"]
    assert len(cs.rec("x")["rows"]) == 30
    assert any("筆數異常" in p for p in cs.problems())
    one["fn"] = lambda old: {"rows": [{"k": i} for i in range(28)]}              # 正常的減少照收
    assert cs.refresh() == {"x": "ok"} and cs.rec("x")["fails"] == 0


def test_lasting_shrink_is_accepted_after_three_days(one, monkeypatch):
    cs.refresh()
    one["fn"] = lambda old: {"rows": [{"k": i} for i in range(12)]}
    cs.refresh()
    assert len(cs.rec("x")["rows"]) == 30 and cs.rec("x")["low"]["n"] == 12
    t = time.time()
    monkeypatch.setattr(cs.time, "time", lambda: t + 2 * 86400)
    cs.refresh()
    assert len(cs.rec("x")["rows"]) == 30
    monkeypatch.setattr(cs.time, "time", lambda: t + 3 * 86400 + 60)
    assert cs.refresh() == {"x": "ok"} and len(cs.rec("x")["rows"]) == 12


def test_restart_reads_database(one):
    cs.refresh()
    cs._reset_for_test()
    assert cs.rec("x") == {} and cs.load() and len(cs.rec("x")["rows"]) == 30


def test_db_down_does_not_fetch(one, monkeypatch):
    called = []
    one["fn"] = lambda old: called.append(1)
    monkeypatch.setattr(store, "read_metas", lambda ks: ("error", {}))
    with pytest.raises(cs.SourceError):
        cs.refresh()
    assert not called                                                            # 讀不到上一批就不抓，免得用部分資料蓋掉


def test_due_schedule_backoff_and_partial(one):
    now = _dt("2026-12-28T07:01")
    assert cs.due("x", now)                                                      # 從來沒抓過
    cs._mem["x"] = {"at": _dt("2026-12-27T07:02").timestamp(), "t": _dt("2026-12-27T07:02").timestamp(), "rows": []}
    assert cs.due("x", now)                                                      # 到了 07:00 這個時刻還是昨天的
    cs._mem["x"] = {"at": _dt("2026-12-28T07:00").timestamp(), "t": _dt("2026-12-28T07:00").timestamp(), "rows": []}
    assert not cs.due("x", now)
    cs._mem["x"].update(fails=1, err="SourceError: HTTP 500")
    assert not cs.due("x", _dt("2026-12-28T07:09")) and cs.due("x", _dt("2026-12-28T07:10"))
    cs._mem["x"]["err"] = "SourceError: HTTP 403"
    assert not cs.due("x", _dt("2026-12-28T12:00")) and cs.due("x", _dt("2026-12-28T13:00"))      # 被擋：至少隔 6 小時
    cs._mem["x"].update(fails=0, err=None, retry=1)
    assert cs.due("x", _dt("2026-12-28T07:10"))                                  # 只抓到一部分：補抓
    cs._mem["x"]["retry"] = cs.PART_MAX + 1
    assert not cs.due("x", _dt("2026-12-28T07:10"))


def test_weekend_slots_skipped(one, monkeypatch):
    src.SOURCES["x"]["weekday"] = True
    assert src.last_slot("x", _dt("2026-12-27T12:00")).strftime("%m-%d") == "12-25"


def test_schedule_entries_do_not_pile_up():
    """同一時刻最多兩個來源、一輪最多抓 4 個；不需要時不連外。"""
    seen = {}
    for s, m in src.SOURCES.items():
        for t in m.get("at") or ():
            seen.setdefault(t, []).append(s)
        assert m.get("local") or (m.get("fetch") and (m.get("at") or m.get("every"))), s
        assert m["name"] and m["url"].startswith("https://") and set(m["cats"]) <= set(cs.CATS), s
    assert max(len(v) for v in seen.values()) <= 2, seen
    assert cs.TICK_MAX == 4


# ── 網頁讀取 ────────────────────────────────────────────────────────────
def _fill():
    """塞滿接近正式環境的量。"""
    now = time.time()
    d0 = datetime.now(TPE).date()
    day = lambda i: (d0 + timedelta(days=i % 90 - 30)).isoformat()
    cs._mem["ex"] = {"at": now, "t": now, "rows": [{"c": f"{1101 + i}", "n": f"公司{i}", "d": day(i), "m": "TSE", "ty": "息", "cash": 1.5, "stock": None, "pc": 50.0, "pd": day(0)}
                                                  for i in range(600)]}
    cs._mem["agm"] = {"at": now, "t": now, "rows": [{"c": f"{1101 + i}", "n": f"公司{i}", "d": day(i), "m": "OTC", "k": "常會", "pl": "台北", "el": True} for i in range(1800)]}
    cs._mem["conf"] = {"at": now, "t": now, "rows": [{"code": f"{1101 + i}", "name": f"公司{i}", "market": "上市", "date": day(i), "time": "14:00"} for i in range(500)]}
    cs._state.update(loaded=True, tried=now)


def test_feed_fast_when_every_source_is_down(monkeypatch):
    import requests

    def no(*a, **k):
        raise AssertionError("網頁請求不可以連外")
    monkeypatch.setattr(requests.sessions.Session, "request", no)
    _fill()
    for r in cs._mem.values():
        r.update(err="ConnectionError: x", fails=5)
    a, b = datetime.now(TPE).strftime("%Y-%m-%d"), (datetime.now(TPE) + timedelta(days=41)).strftime("%Y-%m-%d")
    t0 = time.perf_counter()
    f = cs.feed(a, b, {"1101"})
    ms = (time.perf_counter() - t0) * 1000
    assert ms < 300, ms
    assert f["counts"]["by_cat"]["agm"] > 500 and all(e["stale"] for e in f["events"] if e["cat"] == "agm")
    st = {s["key"]: s for s in f["sources"]}
    assert st["agm"]["status"] == "stale" and "沿用" in st["agm"]["note"]
    assert "ConnectionError" not in json.dumps(f, ensure_ascii=False)            # 錯誤原文不給會員


def test_mine_is_per_viewer_and_never_cached():
    _fill()
    a, b = datetime.now(TPE).strftime("%Y-%m-%d"), (datetime.now(TPE) + timedelta(days=41)).strftime("%Y-%m-%d")
    f1, f2, f3 = cs.feed(a, b, {"1150"}), cs.feed(a, b, {"1160"}), cs.feed(a, b)
    m = lambda f: {e["code"] for e in f["events"] if e["mine"]}
    assert m(f1) == {"1150"} and m(f2) == {"1160"} and m(f3) == set()
    assert not any(e["mine"] for e in cs._built["v"]["events"])                  # 共用的那份不帶任何人的標記
    assert f3["mine_next"] == [] and {e["code"] for e in f1["mine_next"]} == {"1150"}
    import protect
    assert protect._CACHE_TTL["/api/calendar/feed"] is None


def test_actual_hidden_until_release():
    e = cs.event("us_cpi:2027-01-13", "2027-01-13", "macro", "CPI", {}, time="21:30", actual=2.9, prev=2.7)
    assert cs._view(e, _dt("2027-01-13T21:29"), set())["actual"] is None
    v = cs._view(e, _dt("2027-01-13T21:30"), set())
    assert v["actual"] == 2.9 and v["status"] == "released"
    e["actual"] = None
    assert cs._view(e, _dt("2027-01-13T21:31"), set())["status"] == "awaiting"


# ── 規則日期：跨年、夏令時間、連假 ──────────────────────────────────────
def test_dst_and_year_rollover():
    assert cr.et("2026-07-14", "08:30") == ("2026-07-14", "20:30") and cr.et("2027-01-13", "08:30") == ("2027-01-13", "21:30")
    assert cr.et("2026-12-31", "14:00") == ("2027-01-01", "03:00")
    assert cr.et("2027-03-12", "08:30")[1] == "21:30" and cr.et("2027-03-15", "08:30")[1] == "20:30"      # 3/14 換夏令時間
    assert cr.local_to_tpe("2027-02-04", "14:15", cm._FRA) == ("2027-02-04", "21:15")
    assert cr.local_to_tpe("2027-06-10", "14:15", cm._FRA) == ("2027-06-10", "20:15")
    assert cm.shift("2026-01", -1) == "2025-12" and cm.shift("2026Q4", 1) == "2027Q1" and cm.shift("2026-12-26", 1) == "2027-01-02"
    assert src.period_text("2026-12") == "12 月"


def test_index_review_and_cci_rules():
    e = {x["id"]: x for x in cr.index_reviews("2026-12-01", "2027-03-31")}
    assert {"index:TW50:announce:2026-12-04", "index:TW50:effective:2026-12-18", "index:TW50:announce:2027-03-05", "index:TW50:effective:2027-03-19"} == set(e)
    c = cr.cci("2026-12-01", "2027-01-31")
    assert [(x["date"], x["time"]) for x in c] == [("2026-12-29", "23:00"), ("2027-01-26", "23:00")] and all(x["detail"]["no_value"] for x in c)


# ── 台灣日程與數值 ──────────────────────────────────────────────────────
def _vue(items, year=115, month=12):
    return "<script>var VueData = " + json.dumps({"list": items, "year": year, "month": month}, ensure_ascii=False) + "</script>"


def _it(dept, name, *cells):
    return {"DeptName": dept, "name": name, "timedatas": [[{"date": d, "time": t, "notice": n} for d, t, n in c] for c in cells]}


SCHED = _vue([
    _it("行政院主計總處", "消費者物價指數", [("8", "16:00", "(11511)")], [("8", "16:00", "(11512)")]),
    _it("行政院主計總處", "國民所得概估統計", [], [("29", "16:00", "(115Q4)")]),
    _it("行政院主計總處", "國內生產毛額、國民所得、經濟成長率及平減指數", [], [], [("26日以前", "16:00", "(115Q3~115Q4)")]),
    _it("財政部", "海關進出口貿易初步統計", [("9", "16:00", "(11511)")], [], [("16", "16:00", "(11601)"), ("24", "16:00", "(115年第1次年修正)")]),
    _it("中央銀行", "全體貨幣機構存款餘額", [("23", "16:20", "(11511)")]),
    _it("內政部", "消費者物價指數", [("1", "16:00", "(11511)")]),
])


def test_tw_schedule_parse():
    rows = cm.parse_tw_sched(SCHED)
    g = lambda k: [(r["d"], r["t"], r["p"], r["by"]) for r in rows if r["k"] == k]
    assert g("tw_cpi") == g("tw_core_cpi") == [("2026-12-08", "16:00", "2026-11", False), ("2027-01-08", "16:00", "2026-12", False)]      # 跨年
    assert g("tw_gdp") == [("2027-01-29", "16:00", "2026Q4", False), ("2027-02-26", "16:00", "2026Q4", True)]
    assert g("tw_export") == [("2026-12-09", "16:00", "2026-11", False), ("2027-02-16", "16:00", "2027-01", False)]                     # 年修正不算新一期
    assert g("tw_m1b") == [("2026-12-23", "16:20", "2026-11", False)]
    for bad in ("<html></html>", "<script>var VueData = {\"list\": 1}</script>", "<script>var VueData = {oops</script>"):
        with pytest.raises(cs.SourceError):
            cm.parse_tw_sched(bad)


def test_nstatdb_parse_and_growth():
    head = '\ufeff"幣別","USD(百萬美元)/ 出口","USD(百萬美元)/ 進口"\n'
    body = '"114年"," 1","1"\n"114年11月","     64,047.106","     48,056.300"\n"115年11月","     92,731.854","     76,835.466"\n"115年12月","-","-"\n'
    lv = cm.parse_nst((head + body).encode(), cm._TW_TAB["trade"][4])
    assert set(lv["tw_export"]) == {"2025-11", "2026-11"}                       # 年合計與沒有數字的月份不收
    assert cm.growth(lv["tw_export"], 12, 1) == {"2026-11": 44.8}
    assert cm.parse_nst('"指標","經濟成長率(%)"\n"115年第3季"," 14.39"\n"115上半年"," 1"\n'.encode(), cm._TW_TAB["gdp"][4]) == {"tw_gdp": {"2026Q3": 14.39}}
    for bad in (b"", "功能代號不存在".encode(), '"指標","別的欄"\n"115年11月","1"\n'.encode(), (head).encode()):
        with pytest.raises(cs.SourceError):
            cm.parse_nst(bad, cm._TW_TAB["trade"][4])


def test_reserves_october_and_pmi():
    raw = "日期,金額\n" + "\n".join(f"{y}.{'1' if m == 10 and y == 2024 else f'{m:02d}'},{500 + m}.0" for y in (2026, 2025, 2024) for m in range(12, 0, -1))
    d = dict(cm.parse_fxr(raw.encode()))
    assert d["2024-10"] == 5100.0 and d["2024-01"] == 5010.0 and len(d) == 36
    assert dict(cm.parse_pmi(("Date,PMI,NMI\n" + "\n".join(f"{y}{m:02d},5{m % 10}.1,-" for y in (2025, 2026) for m in range(1, 13))).encode()))["2026-11"] == 51.1
    with pytest.raises(cs.SourceError):
        cm.parse_pmi(b"<html>")


def test_money_page_matches_by_title():
    items = [{"Title": "外匯存底(期底)(十億美元)", "Value": "589.64", "Remark": "115年11月"}, {"Title": "貨幣總計數(M1B)年增率(%)", "Value": "4.69", "Remark": "115年11月"},
             {"Title": "貨幣總計數(M2)年增率(%)", "Value": "6.10", "Remark": "115年11月"}]
    page = lambda x: '<input id="ContentPlaceHolder1_hidData" value="' + json.dumps(x, ensure_ascii=False).replace('"', "&quot;") + '" />'
    assert cm.parse_point_money(page(items)) == {"tw_m1b": ("2026-11", 4.69), "tw_m2": ("2026-11", 6.1)}
    with pytest.raises(cs.SourceError):
        cm.parse_point_money(page(items[:2]))


def test_tw_stat_partial_failure_keeps_old_table(monkeypatch):
    old = {"series": {k: [["2026-10", 1.0], ["2026-11", 2.0]] for x in cm._TW_TAB.values() for k, *_ in x[4]}}

    def nst(tab):
        if tab == "orders":
            raise cs.SourceError("HTTP 500")
        return {k: [["2026-11", 2.0], ["2026-12", 3.0]] for k, *_ in cm._TW_TAB[tab][4]}
    monkeypatch.setattr(cm, "_nst", nst)
    monkeypatch.setattr(cm, "_get", lambda *a, **k: b"")                         # M1B 當月值的頁面格式不符：其他照常
    got = cm._fetch_tw_stat(old)
    assert got["series"]["tw_orders"][-1] == ["2026-11", 2.0] and got["series"]["tw_ip"][-1] == ["2026-12", 3.0] and "orders" in got["part"]
    monkeypatch.setattr(cm, "_nst", lambda tab: (_ for _ in ()).throw(cs.SourceError("HTTP 500")))
    with pytest.raises(cs.SourceError):
        cm._fetch_tw_stat(old)


def test_awaiting_then_values_and_revision(monkeypatch):
    rows = [{"k": "tw_orders", "d": "2026-12-22", "t": "16:00", "p": "2026-11", "s": None, "by": False}, {"k": "tw_orders", "d": "2027-01-20", "t": "16:00", "p": "2026-12", "s": None, "by": False}]
    cs._mem["tw_sched"] = {"at": 1, "rows": rows}
    cs._mem["tw_stat"] = {"at": 1, "t": 0, "series": {"tw_orders": [["2026-10", 78.3], ["2026-11", 79.4]]}, "extra": {"log": {"tw_orders": {"2026-10": [["", 78.3]], "2026-11": [["", 79.4]]}}}}
    assert cm.awaiting("tw_stat", _dt("2027-01-20T15:59")) == [] and cm.awaiting("tw_stat", _dt("2027-01-20T16:00")) == [("tw_orders", "2026-12")]
    assert cm._pending("tw_stat")({"t": _dt("2027-01-20T16:00").timestamp()}, _dt("2027-01-20T16:05")) is False                       # 每 10 分鐘一次
    assert cm._pending("tw_stat")({"t": _dt("2027-01-20T16:00").timestamp()}, _dt("2027-01-20T16:10")) is True
    # 公布當天：新的一期 55.0，前一期由 79.4 修正為 80.1
    monkeypatch.setattr(cm, "_today", lambda: "2027-01-20")
    s = {"tw_orders": [["2026-11", 80.1], ["2026-12", 55.0]]}
    cs._mem["tw_stat"] = {"at": 1, "series": s, "extra": {"log": cm.merge_log(cs._mem["tw_stat"]["extra"]["log"], s)}}
    v = cm.values("tw_orders", "2026-12", "2027-01-20")
    assert (v["actual"], v["prev"], v["prev_revised"]) == (55.0, 79.4, 80.1)
    assert cm.values("tw_orders", "2026-11", "2026-12-22", now="2027-01-20")["actual"] == 79.4                                       # 舊的那次仍是當時的公布值
    assert cm.awaiting("tw_stat", _dt("2027-01-20T16:10")) == []


def test_gdp_stages_do_not_mix(monkeypatch):
    log = {"tw_gdp": {"2026Q3": [["", 14.39]], "2026Q4": [["2027-01-29", 12.0], ["2027-02-26", 12.4]]}}
    cs._mem["tw_stat"] = {"at": 1, "series": {"tw_gdp": [["2026Q3", 14.39], ["2026Q4", 12.4]]}, "extra": {"log": log}}
    assert cm.values("tw_gdp", "2026Q4", "2027-01-29", "2027-02-26", "2027-03-01")["actual"] == 12.0
    assert cm.values("tw_gdp", "2026Q4", "2027-02-26", None, "2027-03-01")["actual"] == 12.4
    assert cm.values("tw_gdp", "2026Q3", "2026-10-30", "2026-11-27", "2027-03-01")["actual"] is None                                  # 建檔前的概估值不知道，不拿修正值冒充


# ── 美國 ────────────────────────────────────────────────────────────────
def test_bea_schedule_and_gdp_stage():
    j = {"Gross Domestic Product": {"release_dates": ["2026-12-23T13:30:00+00:00", "2027-01-28T13:30:00+00:00", "2027-02-25T13:30:00+00:00", "2027-04-29T12:30:00+00:00"]},
         "Personal Income and Outlays": {"release_dates": ["2026-02-20T13:30:00+00:00", "2027-01-28T13:30:00+00:00"]}}
    r = {(x["k"], x["d"]): x for x in cm.parse_bea(json.dumps(j).encode())}
    assert [(r["us_gdp", d]["p"], r["us_gdp", d]["s"], r["us_gdp", d]["t"]) for d in ("2026-12-23", "2027-01-28", "2027-02-25", "2027-04-29")] == [
        ("2026Q3", "終值", "21:30"), ("2026Q4", "初值", "21:30"), ("2026Q4", "二次估計", "21:30"), ("2027Q1", "初值", "20:30")]
    assert r["us_core_pce", "2027-01-28"]["p"] == "2026-12" and r["us_pce", "2026-02-20"]["p"] is None                                 # 停擺改期那幾次不標資料期
    with pytest.raises(cs.SourceError):
        cm.parse_bea(b"{}")


def test_gdp_reestimate_previous_is_same_quarter(monkeypatch):
    """二次估計、終值的「前次」＝同一季上次估計；上一次還沒公布或分不出是哪個版本時留空，不拿前一季頂替。"""
    rows = [cm._et_row("us_gdp", d, "08:30", "2026Q4", s) for d, s in (("2027-01-28", "初值"), ("2027-02-25", "二次估計"), ("2027-03-25", "終值"))]
    src = cm._FROM["us_gdp"]
    pts = [["2026Q3", 3.0], ["2026Q4", 2.1]]

    def run(today, log, fp=None):
        monkeypatch.setattr(cm, "_today", lambda: today)
        cs._mem[src] = {"at": 1, "series": {"us_gdp": pts if today >= "2027-01-28" else pts[:1]}, "extra": {"log": {"us_gdp": log}}}
        rs = [dict(r, **({"fp": fp} if fp is not None and r["d"] >= today else {})) for r in rows]
        return [(e["prev"], (e["detail"] or {}).get("prev_note")) for e in cm._events_of(rs, "us_sched")]
    same = "同一季上次估計"
    log = {"2026Q3": [["", 3.0]], "2026Q4": [["2027-01-28", 2.0], ["2027-02-25", 2.1]]}
    assert run("2027-03-01", log) == [(3.0, None), (2.0, same), (2.1, same)]
    # 初值還沒公布：FRED 給的前次是前一季，只有初值可以用
    assert run("2027-01-10", {"2026Q3": [["", 3.0]]}, fp=3.0) == [(3.0, None), (None, None), (None, None)]
    # 建檔時已經公布過：分不出 2.1 是二次估計前還是後的值
    assert run("2027-03-01", {"2026Q3": [["", 3.0]], "2026Q4": [["", 2.1]]})[1:] == [(None, None), (2.1, same)]


def test_census_schedule():
    row = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
    t = row("Advance Monthly Sales for Retail and Food Services", "January 15, 2027", "8:30 AM", "December 2026") + row(
        "New Residential Construction (Building Permits, Housing Starts,<br> and Housing Completions)", "January 20, 2027", "8:30 AM", "December 2026") + row(
        "Advance Report on Durable Goods--Manufacturers' Shipments", "January 27, 2027", "8:30 AM", "December 2026") + row(
        "New Residential Sales", "January 27, 2027", "10:00 AM", "December 2026") + row(
        "U.S. International Trade in Goods and Services", "January 7, 2027", "8:30 AM", "November 2026") + row("Housing Vacancies", "February 2, 2027", "10:00 AM", "Fourth Quarter 2026")
    r = {x["k"]: (x["d"], x["t"], x["p"]) for x in cm.parse_census("<table>" + t + "</table>")}
    assert r["us_retail"] == ("2027-01-15", "21:30", "2026-12") and r["us_newhome"] == ("2027-01-27", "23:00", "2026-12") and r["us_trade"][2] == "2026-11" and len(r) == 6
    with pytest.raises(cs.SourceError):
        cm.parse_census("<table></table>")


def test_us_sched_one_side_down(monkeypatch):
    monkeypatch.setattr(cm, "parse_census", lambda t: [cm._et_row("us_retail", "2099-01-15", "08:30", "2098-12")])

    def get(url, *a, **k):
        if "bea" in url:
            raise cs.SourceError("連線失敗 ReadTimeout")
        return b""
    monkeypatch.setattr(cm, "_get", get)
    got = cm._fetch_us_sched({"rows": [cm._et_row("us_gdp", "2099-01-28", "08:30", "2098Q4", "初值")]})
    assert {r["k"] for r in got["rows"]} == {"us_gdp", "us_retail"} and "BEA" in got["part"]


def test_bls_values_and_quota(monkeypatch):
    y = lambda sid, f: {"seriesID": sid, "data": [{"year": str(2025 + i // 12), "period": f"M{i % 12 + 1:02d}", "value": str(f(i))} for i in range(23)] + [{"year": "2025", "period": "M13", "value": "1"}]}
    raw = json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": [y("CUUR0000SA0L1E", lambda i: 300 + i), y("CES0000000001", lambda i: 159000 + 64 * i), y("JTS000000000000000JOL", lambda i: 7000 + i)]}}).encode()
    g = {k: dict(v) for k, v in cm.parse_bls(raw).items()}
    assert g["us_core_cpi"]["2026-11"] == round((322 / 310 - 1) * 100, 1) and g["us_nfp"]["2026-11"] == 6.4 and g["us_jolts"]["2026-11"] == 702.2
    with pytest.raises(cs.SourceError):
        cm.parse_bls(json.dumps({"status": "REQUEST_NOT_PROCESSED", "message": ["daily threshold"]}).encode())
    assert [cm._quota("bls", 2) for _ in range(3)] == [True, True, False]
    monkeypatch.setattr(cm, "_BLS_MAX", 0)
    assert cm._fetch_us_bls({}) is None                                          # 額度用完就不送


def test_nipa_stream_filter():
    lines = [b"%SeriesCode,Period,Value", b'DPCERG,2025M11,"127.939"', b'DPCERG,2026M11,"132.847"', b'DPCERGX,2026M11,"1"', b'A191RL,2026Q3,"4.3"']
    assert cm.parse_nipa(iter(lines), ("DPCERG",)) == {"DPCERG": {"2025-11": 127.939, "2026-11": 132.847}}
    with pytest.raises(cs.SourceError):
        cm.parse_nipa(iter(lines), ("DPCCRG",))


def test_us_rows_merge_and_periods(monkeypatch):
    now = time.time()
    monkeypatch.setattr(cm, "_today", lambda: "2026-12-27")
    cs._mem["us_sched"] = {"at": now, "rows": [cm._et_row("us_pce", "2026-12-23", "08:30", "2026-11"), cm._et_row("us_pce", "2027-01-28", "08:30", "2026-12")]}
    cs._mem["us_bls"] = {"at": _dt("2026-12-27T08:00").timestamp(), "series": {"us_core_cpi": [["2026-10", 3.0], ["2026-11", 3.1]]}}
    cs._mem["us_fred"] = {"at": now, "rows": [{"k": "us_pce", "d": "2026-12-23", "t": "21:30", "et": "08:30 ET", "p": 2.7, "a": 2.8}, {"k": "us_pce", "d": "2026-12-24", "t": "21:30", "et": "08:30 ET", "p": 2.7, "a": None},
                                             {"k": "us_cpi", "d": "2027-01-13", "t": "21:30", "et": "08:30 ET", "p": 2.7, "a": None}, {"k": "us_claims", "d": "2026-12-24", "t": "21:30", "et": "08:30 ET", "p": 21.0, "a": 22.4}]}
    r = {(x["k"], x["d"]): x for x in cm._us_rows()}
    assert ("us_pce", "2026-12-24") not in r                                     # 官方日程涵蓋的期間以官方為準
    assert r["us_pce", "2026-12-23"]["fa"] == 2.8 and r["us_core_cpi", "2027-01-13"]["p"] == "2026-12"
    assert r["us_claims", "2026-12-24"]["p"] == "2026-12-19" and r["us_cclaims", "2026-12-24"]["p"] == "2026-12-12"
    ev = {e["id"]: e for e in cm.ev_us("2026-12-01", "2027-02-28")}
    assert "FRED" in ev["us_pce:2026-12-23"]["source"]["name"]                   # 用到 FRED 的值一定標出來，頁面才會附聲明
    assert ev["us_pce:2026-12-23"]["actual"] == 2.8 and ev["us_claims:2026-12-24"]["period"] == "12/19 當週"
    # 手上的序列和慣例對不上（例如停擺改期）：不寫資料期
    cs._mem["us_bls"]["series"]["us_core_cpi"] = [["2026-07", 3.0], ["2026-08", 3.1]]
    assert cm._rule_period("us_core_cpi", "2027-01-13", "21:30") is None


def test_fred_values_stay_in_memory_and_hide_key(monkeypatch):
    import requests
    monkeypatch.setenv("FRED_API_KEY", "SECRETKEY")
    r = {"at": 1, "retry": 0, "series": {"us_claims": [["2026-12-19", 21.4]], "us_ip": [["2026-11", 0.2]]},
         "extra": {"via": {"us_claims": "", "us_ip": "美國聯準會 G.17"}, "log": {"us_claims": {}, "us_ip": {}}}}
    kept = cs._to_db(src.SOURCES["us_fred_more"], r)                    # 存資料庫的只有原始機關的數列；FRED 的重啟後再問
    assert list(kept["series"]) == ["us_ip"] == list(kept["extra"]["via"]) == list(kept["extra"]["log"]) and kept["retry"] == 1
    assert r["series"]["us_claims"] and r["retry"] == 0                 # 記憶體那一份不動

    def boom(*a, **k):
        raise requests.ConnectionError("https://api.stlouisfed.org/?api_key=SECRETKEY")
    monkeypatch.setattr(cm.requests, "get", boom)
    msg = cs.refresh(["us_fred_more"])["us_fred_more"]
    assert "ConnectionError" in msg and "SECRETKEY" not in msg
    assert "SECRETKEY" not in json.dumps(store.get_meta(cs.META + "us_fred_more") or {})


def test_fed_calendar_and_umich():
    e = [{"title": "Speech"}] * 100 + [{"title": "Beige Book", "month": "2027-01", "days": "13", "time": "2:00 p.m."},
                                       {"title": "FOMC Minutes", "month": "2026-12", "days": "30", "time": "2:00 p.m.", "description": "&lt;p&gt;Meeting of December 8-9&lt;/p&gt;"}]
    r = {x["k"]: x for x in cm.parse_fed_json(json.dumps({"events": e}).encode("utf-8-sig"))}
    assert (r["us_beige"]["d"], r["us_beige"]["t"]) == ("2027-01-14", "03:00") and (r["us_fomc_min"]["d"], r["us_fomc_min"]["mt"]) == ("2026-12-31", 12)
    with pytest.raises(cs.SourceError):
        cm.parse_fed_json(b'{"events": []}')
    u = cm.parse_umich("<b>Next data release: Friday, January 08, 2027 for Preliminary January data at 10am ET</b>")
    assert (u["d"], u["t"], u["p"], u["s"]) == ("2027-01-08", "23:00", "2027-01", "初值")
    with pytest.raises(cs.SourceError):
        cm.parse_umich("<html>maintenance</html>")


# ── 其他央行 ────────────────────────────────────────────────────────────
def test_cb_parsers():
    assert cm.parse_ecb(b"KEY,TIME_PERIOD,OBS_VALUE\nx,2026-12-22,2.5\nx,2026-12-23,2.75\n") == [("2026-12-22", 2.5), ("2026-12-23", 2.75)]
    assert cm.parse_boe(b"DATE,IUDBEDR\n22 Dec 2026,4\n23 Dec 2026,4\n") == [("2026-12-22", 4.0), ("2026-12-23", 4.0)]
    assert cm.parse_boj("The Bank will encourage the uncollateralized overnight call rate to remain at around 1.5 percent.") == 1.5
    lst = '<a href="/a/2026122108/index.html" x>2026年12月21日全国银行间同业拆借中心受权公布贷款市场报价利率（LPR）公告</a><a href="/b">全国银行间同业拆借中心受权发布贷款市场报价利率报价行名单</a>'
    assert cm.parse_lpr_list(lst) == [("2026-12-21", "/a/2026122108/index.html")]
    assert cm.parse_lpr("<p>LPR）为：1年期LPR为3.0%，5年期以上LPR为3.5%。</p>") == (3.0, 3.5)
    for f, x in ((cm.parse_ecb, b"<html>"), (cm.parse_boe, b"<html>"), (cm.parse_boj, "x"), (cm.parse_lpr_list, "x"), (cm.parse_lpr, "x")):
        with pytest.raises(cs.SourceError):
            f(x)


def test_cb_actual_only_after_effective():
    cs._mem["cb_ecb"] = {"at": 1, "series": {"r": [["2026-06-17", 2.5], ["2026-12-23", 2.75]]}, "extra": {"last": "2026-12-27"}}
    assert cm.cb_actual("ecb", "2026-12-17") == (2.5, 2.75) and cm.cb_actual("ecb", "2027-02-04") == (2.75, None)
    cs._mem["cb_boj"] = {"at": 1, "series": {"r": [["2026-12-27", 1.5]]}, "extra": {"last": "2026-12-27"}}
    assert cm.cb_actual("boj", "2026-12-18") == (None, 1.5)                       # 建檔前的前值不知道
    assert cm.cb_actual("boj", "2026-10-30") == (None, None) and cm.cb_actual("boj", "2027-01-22") == (1.5, None)


def test_cb_dates_registered_and_expiry_reminder():
    for c in cm.CB_DATES.values():
        assert c["days"] == sorted(set(c["days"])) and len([d for d in c["days"] if d[:4] == "2027"]) == 8
        assert all(datetime.fromisoformat(d).weekday() < 5 for d in c["days"])
    assert cm.dates_running_out(_dt("2026-12-28T08:00")) == [] and len(cm.dates_running_out(_dt("2027-10-01T08:00"))) == 3


def test_lpr_future_date_rolls_weekend():
    cs._mem["cb_lpr"] = {"at": time.time(), "series": {"r": [["2026-11-20", 3.0, 3.5], ["2026-12-21", 3.0, 3.5]]}, "extra": {"last": "2026-12-21"}}
    e = {x["date"]: x for x in cm.ev_cb("2026-12-01", "2027-02-28") if x["country"] == "CN"}
    assert set(e) == {"2026-12-21", "2027-01-20", "2027-02-22"} and e["2026-12-21"]["actual"] == 3.0 and e["2027-02-22"]["actual"] is None and e["2027-02-22"]["detail"]["rule"]


# ── 公司事件 ────────────────────────────────────────────────────────────
def test_agm_ipo_parse():
    a = cc.parse_agm([{"公司代號": "6488", "公司名稱": "環球晶", "股東常(臨時)會": "臨時會", "開會日期": "1151221", "開會地點": "新竹", "是否改選董監": "否"}, {"公司代號": "1234", "開會日期": ""}], "OTC")
    assert a == [{"c": "6488", "n": "環球晶", "d": "2026-12-21", "m": "OTC", "k": "臨時會", "pl": "新竹", "el": False}]
    i = cc.parse_ipo([{"SecuritiesCompanyCode": "7801", "CompanyName": "華芸科技", "ListingDate": "20261218", "OfferingPrice": "45.20", "Note": ""},
                      {"SecuritiesCompanyCode": "7789", "CompanyName": "開展", "ListingDate": "", "OfferingPrice": "", "Note": "1151113自撤"}], "OTC")
    assert [(x["c"], x["d"], x["px"]) for x in i] == [("7801", "2026-12-18", 45.2)]
    for f in (cc.parse_agm, cc.parse_ipo):
        assert f([], "OTC") == []
        with pytest.raises(cs.SourceError):
            f([{"foo": 1}], "OTC")


def test_company_one_market_down(monkeypatch):
    def js(url):
        if "twse" in url:
            raise TimeoutError("read")
        return [{"公司代號": "6488", "公司名稱": "環球晶", "股東常(臨時)會": "常會", "開會日期": "20990620"}]
    monkeypatch.setattr(cc, "_json", js)
    got = cc._fetch_agm({"rows": [{"c": "2330", "n": "台積電", "d": "2099-06-03", "m": "TSE", "k": "常會"}]})
    assert {x["c"] for x in got["rows"]} == {"2330", "6488"} and "上市" in got["part"]


def test_news_details():
    n = lambda code, sub, txt, d="2026-12-20": {"code": code, "name": "測試", "market": "上市", "date": d, "time": "17:00", "subject": sub, "detail": txt}
    g = cc.parse_news([
        n("2330", "公告本公司現金股利除息基準日", "4.除權（息）交易日:116/01/14\n5.最後過戶日:116/01/17\n9.現金股利發放日期:116/02/11"),
        n("1101", "董事會決議召開115年第一次股東臨時會", "1.董事會決議日期:115/12/20\n2.股東臨時會召開日期:116/02/05\n3.股東臨時會召開地點:台北市測試路1號\n"),
        n("1102", "公告減資換發股票作業", "停止買賣期間:116年01月18日至116年01月27日\n新股上市日期:116/01/28"),
        n("1103", "公告減資換發股票作業", "停止買賣期間:116年13月18日至116年01月27日"),
        n("1104", "取消召開股東臨時會", "股東臨時會召開日期:116/02/05"),
        n("1105", "公告除息", "除權（息）交易日:116/01/14\n現金股利發放日期:不適用"),
        n("1106", "公告除息", "除權（息）交易日:116/01/14\n現金股利發放日期:115/02/11"),                       # 發放日早於除息日：當成寫錯
    ])
    assert g["pay"] == {"2330:2027-01-14": "2027-02-11"}
    assert [(x["c"], x["d"], x["k"], x["pl"]) for x in g["egm"]] == [("1101", "2027-02-05", "臨時會", "台北市測試路1號")]
    assert [(x["c"], x["a"], x["b"], x["r"]) for x in g["cap"]] == [("1102", "2027-01-18", "2027-01-27", "2027-01-28")]


def test_pay_date_joins_ex_event():
    cs._mem["ex"] = {"at": time.time(), "rows": [{"c": "2330", "n": "台積電", "d": "2027-01-14", "m": "TSE", "ty": "息", "cash": 5.0, "stock": None, "pc": 1000.0, "pd": "2026-12-25"}]}
    cs._mem["news"] = {"at": time.time(), "rows": [], "extra": {"pay": {"2330:2027-01-14": "2027-02-11"}}}
    e = {x["id"]: x for x in src._ev_ex("2026-12-01", "2027-03-01")}
    assert e["ex:2330:2027-01-14"]["detail"]["pay_date"] == "2027-02-11" and e["ex:2330:2027-01-14"]["detail"]["yield_pct"] == 0.5
    assert e["pay:2330:2027-02-11"]["date"] == "2027-02-11"


# ── FMP 402 ─────────────────────────────────────────────────────────────
def test_fmp_402_remembered_across_restart(monkeypatch):
    import econ_calendar as ec
    calls = []

    class R:
        status_code = 402
    monkeypatch.setenv("FMP_API_KEY", "key-a")
    monkeypatch.setattr(ec.requests, "get", lambda *a, **k: calls.append(1) or R())
    store.set_meta(ec._FMP_PLAN_META, {})
    monkeypatch.setattr(ec, "_fmp_plan_skip_until", 0.0)
    monkeypatch.setattr(ec, "_fmp_plan_read", False)
    assert ec._fmp_events("2026-12-01", "2026-12-02") is None and len(calls) == 1
    ec._fmp_plan_skip_until, ec._fmp_plan_read = 0.0, False                      # 模擬重啟
    assert ec._fmp_events("2026-12-01", "2026-12-02") is None and len(calls) == 1
    assert "key-a" not in json.dumps(store.get_meta(ec._FMP_PLAN_META))
    monkeypatch.setenv("FMP_API_KEY", "key-b")                                   # 換金鑰：重啟後重新試一次
    ec._fmp_plan_skip_until, ec._fmp_plan_read = 0.0, False
    ec._fmp_events("2026-12-01", "2026-12-02")
    assert len(calls) == 2
    store.set_meta(ec._FMP_PLAN_META, {})


def test_history_shapes():
    cs._mem["tw_stat"] = {"at": time.time(), "series": {"tw_ip": [[cm.shift("2026-11", -i), float(i)] for i in range(39, -1, -1)]}}
    cs._mem["tw_sched"] = {"at": time.time(), "rows": [{"k": "tw_ip", "d": "2026-12-23", "t": "16:00", "p": "2026-11", "s": None, "by": False}]}
    cs._state.update(loaded=True, tried=time.time())
    h = cs.history("tw_ip")
    assert len(h["points"]) == cs.HIST_MAX and h["points"][-1] == {"period": "2026-11", "value": 0.0, "released_at": "2026-12-23"} and h["unit"] == "%"
    assert cs.history("no_such") == {}


def test_every_event_says_how_it_was_checked():
    e = lambda **k: cs.event("us_cpi:2026-12-10", "2026-12-10", "macro", "CPI 年增率", {"name": "FRED", "as_of": "2026-12-10T21:40:00+08:00"}, k.pop("detail", None), **{"digits": 1, **k})
    s = lambda ev, st="scheduled": cs.check(ev, st)["state"]
    assert s(e()) == "official" and s(e(), "awaiting") == "waiting" and s(e(actual=2.7), "released") == "official"
    x = {"cross": {"name": "勞工統計局", "value": 2.7}}
    assert s(e(actual=2.7, detail=x), "released") == "matched"
    r = cs.check(e(actual=2.8, detail=x), "released")
    assert r["state"] == "differs" and "勞工統計局是 2.7" in r["note"] and "FRED" in r["note"]
    assert s(e(detail={"date_note": "x"})) == "tentative" and s(e(detail={"rule": "x"})) == "rule"
    assert "2026-12-10" in cs.check(e(stale=True), "scheduled")["note"] and s(e(stale=True), "awaiting") == "carried"
    fomc = cs.event("us_fomc:2027-01-28", "2027-01-28", "cb", "聯準會利率決議", {"name": "聯準會"})
    assert s(fomc) == "listed"
    d = cs.feed("2026-12-20", "2027-02-27", set())
    assert d["events"] and all(v["check"]["label"] and v["source"]["name"] and v["source"]["url"] for v in d["events"])


def test_two_sources_are_compared_and_old_values_say_so(monkeypatch):
    now = time.time()
    monkeypatch.setattr(cm, "_today", lambda: "2026-12-27")
    cs._mem["us_sched"] = {"at": now, "rows": [cm._et_row("us_pce", "2026-12-23", "08:30", "2026-11"), cm._et_row("us_pce", "2027-01-28", "08:30", "2026-12")]}
    cs._mem["us_fred"] = {"at": now, "rows": [{"k": "us_pce", "d": "2026-12-23", "t": "21:30", "et": "08:30 ET", "p": 2.7, "a": 2.8}]}
    monkeypatch.setattr(cm, "values", lambda k, p, d, nd: {"actual": 2.9 if d < "2026-12-27" else None, "prev": 2.7, "prev_revised": None, "light": None})
    cs._mem["us_bea"] = {"at": now - 86400, "err": "HTTP 500", "series": {"us_pce": [["2026-11", 2.9]]}}
    ev = {e["id"]: e for e in cm.ev_us("2026-12-01", "2027-02-28")}
    a, b = ev["us_pce:2026-12-23"], ev["us_pce:2027-01-28"]
    assert a["actual"] == 2.8 and a["detail"]["cross"]["value"] == 2.9 and not a["stale"]
    assert cs.check(a, "released")["state"] == "differs"
    assert b["stale"] and b["detail"]["carried"].startswith("前值沿用") and cs.check(b, "scheduled")["state"] == "carried"
