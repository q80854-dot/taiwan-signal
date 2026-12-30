"""12/30 總經第二官方來源：主要來源這次抓不到才問；值與出處照實標；比手上舊不覆蓋；被拒絕停 6 小時；正常時不問。
樣本是當天實際下載的官方檔案裁剪而成（tests/data/macro_backup）。"""
import json
import os
from datetime import date, datetime, timedelta, timezone

import pytest
import requests

import calendar_macro as cm
import calendar_store as cs
import macro_backup as mb
import macro_official as mo
from crawler import ledger, speed
from tests.test_macro_official_1227 import _Store

HERE = os.path.dirname(os.path.abspath(__file__))
HTML, JSON, CSV = "text/html; charset=utf-8", "application/json", "application/octet-stream"
PAGES = {"/releases/h15/": ("h15.html", HTML), "openmarket.htm": ("openmarket.html", HTML), "FNYR-EFFR-A": ("ofr_effr.json", JSON),
         "DailyForeignExchangeRates": ("taifex_fx.json", CSV), "sid=t.11": ("point_signal.html", HTML), "sid=t.10": ("point_fxr.html", HTML),
         "funid=A040107010": ("nst_unemp.csv", CSV), "web02.mof.gov.tw": ("mof_trade.csv", CSV), "service.moea.gov.tw": ("moea_orders.csv", CSV),
         "excluding-food-and-energy": ("bea_core.html", HTML), "consumption-expenditures-price-index": ("bea_pce.html", HTML),
         "gross-domestic-product": ("bea_gdp.html", HTML), "key_ecb_interest_rates": ("ecb_rates.html", HTML)}
BLOCKED = b"<!DOCTYPE html><html><title>Attention Required</title><body>captcha</body></html>"


def _raw(name, d="macro_backup"):
    with open(os.path.join(HERE, "data", d, name), "rb") as f:
        return f.read()


def _boom(msg="HTTP 503"):
    def f(*a, **k):
        raise mo.SourceError(msg)
    return f


@pytest.fixture
def net(monkeypatch):
    """備援網址的回應；box["say"] 可改成 (狀態碼, 內容)。"""
    import state_store
    from engine import client
    box = {"calls": [], "say": {}, "notes": [], "diff": [], "now": datetime(2026, 12, 30, 18, tzinfo=timezone(timedelta(hours=8))).timestamp()}

    def get(url, **k):
        box["calls"].append(url)
        key = next(x for x in PAGES if x in url)
        name, ct = PAGES[key]
        code, body = box["say"].get(key, (200, None))
        r = requests.Response()
        r.status_code, r._content, r._content_consumed, r.url = code, body if body is not None else _raw(name), True, url
        r.headers["Content-Type"] = ct
        return r
    monkeypatch.setattr(client, "get", get)
    monkeypatch.setattr(state_store, "store", _Store())
    monkeypatch.setattr(mo, "_today", lambda: date(2026, 12, 30))
    for m in (mb, cm):
        monkeypatch.setattr(m, "_today", lambda: "2026-12-30")
    monkeypatch.setattr(cm, "_start", lambda: "2023-01-01")
    monkeypatch.setattr(mb.time, "time", lambda: box["now"])
    import crawler
    monkeypatch.setattr(crawler, "note", lambda item, sid, st, **k: box["notes"].append((item, sid, st)))
    monkeypatch.setattr(ledger, "note_failure_only", lambda item, sid, kind, err="": box["diff"].append((item, sid, err)))
    for m in (mo, cs):
        m._reset_for_test()
    mb._reset_for_tests()
    yield box
    for m in (mo, cs):
        m._reset_for_test()
    mb._reset_for_tests()


def _seed(src, series, **k):
    mo._mem[src] = {"at": 1_798_500_000, "t": 1_798_500_000, "got": {x: 1_798_500_000 for x in series}, "err": None, "miss": [], "series": series, **k}
    mo._state.update(loaded=True, tried=mb.time.time())


def _only(monkeypatch, src, fn):
    monkeypatch.setattr(mo, "SOURCES", {src: mo.SOURCES[src]})
    monkeypatch.setattr(mo, "FETCH", {src: fn})


UST = {k: [["2026-12-24", v]] for k, v in (("ust_3m", 4.46), ("ust_2y", 4.85), ("ust_5y", 4.86), ("ust_10y", 5.04), ("ust_30y", 5.43))}
FED = {"effr": [["2026-12-23", 4.14]], "fed_target": [["2026-12-23", 4.25]], "fed_lower": [["2026-12-23", 4.0]]}
# 來源 → (手上的, 要看的鍵, 備援後的最新一點, 出處, 主要與備援的登錄表 id)
CASES = {
    "ust": (UST, "ust_10y", ["2026-12-28", 5.04], "美國聯準會 H.15", "us_treasury", "fed_h15"),
    "nyfed": (FED, "fed_target", ["2026-12-28", 4.25], "美國聯準會", "nyfed", "fed_omo"),
    "cbc_fx": ({"usdtwd": [["2026-12-24", 33.0]]}, "usdtwd", ["2026-12-29", 33.025], "臺灣期貨交易所", "cbc_fx", "taifex_fx"),
    "tw_unemp": ({"tw_unemp": [["2026-10", 3.35]]}, "tw_unemp", ["2026-11", 3.31], "主計總處總體統計資料庫", "dgbas_unemp", "nst_unemp"),
    "tw_signal": ({"tw_signal": [["2026-10", 38, "紅"]]}, "tw_signal", ["2026-11", 39, "紅"], "行政院主計總處", "ndc", "stat_signal"),
}


@pytest.mark.parametrize("why", ["error", "empty"])
@pytest.mark.parametrize("src", list(CASES))
def test_primary_down_uses_backup_with_its_own_label(net, monkeypatch, src, why):
    held, key, want, who, sid, bk = CASES[src]
    if src == "cbc_fx":
        held = {"usdtwd": [["2026-12-24", dict(map(tuple, mb._pts(mb.parse_taifex(_raw("taifex_fx.json")))))["2026-12-24"]]]}
    _seed(src, held)
    _only(monkeypatch, src, _boom() if why == "error" else lambda: {k: [] for k in held})
    r = mo.refresh()
    assert r[src].startswith("備援（") and who in r[src]
    item = mo.SOURCES[src]["item"]
    assert (item, bk, "ok") in net["notes"] and (item, sid, "error" if why == "error" else "empty") in net["notes"]
    for restart in (False, True):
        if restart:                                          # 重啟後從資料庫讀回，出處還在
            mo._reset_for_test()
            assert mo._load(True)
        assert mo._have(src, key)[-1] == want and mo._have(src, key)[0] == held[key][0]
        e = mo._entry(key)
        assert (e["value"], e["period"], e["source"], e["stale"]) == (want[1], want[0], who, False)
        assert e["source_from"] == {"since": e["source_from"]["since"], "before": mo.SOURCES[src]["name"]}
        assert e["source_from"]["since"] > held[key][-1][0]
        assert any(who == c["l"] for c in mo.backup_credits([key]))
    from calendar_sources import _macro_src
    assert _macro_src(key)["name"] == who
    if src == "nyfed":
        assert mo._entry("effr")["source"].startswith("美國財政部金融研究辦公室") and e["low"] == 4.0
    if src == "tw_signal":
        assert e["light"] == "紅"


@pytest.mark.parametrize("src", list(CASES))
def test_primary_ok_never_asks_backup(net, monkeypatch, src):
    held = CASES[src][0]
    _seed(src, held)
    _only(monkeypatch, src, lambda: held)
    assert mo.refresh() == {src: "ok"} and net["calls"] == [] and mo._mem[src]["via"] == {}


def test_primary_going_backwards_counts_as_failure(net, monkeypatch):
    _seed("tw_unemp", {"tw_unemp": [["2026-10", 3.35]]})
    _only(monkeypatch, "tw_unemp", lambda: {"tw_unemp": [["2026-08", 3.4]]})
    assert "備援" in mo.refresh()["tw_unemp"]
    assert mo._have("tw_unemp", "tw_unemp") == [["2026-10", 3.35], ["2026-11", 3.31]]


def test_older_backup_never_overwrites(net, monkeypatch):
    held = [["2026-12-29", 33.025], ["2026-12-30", 33.1]]
    _seed("cbc_fx", {"usdtwd": held})
    _only(monkeypatch, "cbc_fx", _boom())
    assert "備援只到 2026-12-29" in mo.refresh()["cbc_fx"]
    e = mo._entry("usdtwd")
    assert mo._have("cbc_fx", "usdtwd") == held and e["stale"] is True and e["source"] == "中央銀行" and "source_from" not in e
    assert e["fetched_at"] == 1_798_500_000                  # 取得時間也不動


def test_same_day_but_different_is_reported_not_used(net, monkeypatch):
    held = [["2026-12-29", 33.0]]
    _seed("cbc_fx", {"usdtwd": held})
    _only(monkeypatch, "cbc_fx", _boom())
    mo.refresh()
    assert mo._have("cbc_fx", "usdtwd") == held and mo._entry("usdtwd")["stale"] is True
    assert net["diff"] == [("macro_usdtwd", "_reconcile", "臺灣期貨交易所 對 手上的值：2026-12-29 33.025 對 33.0")]


@pytest.mark.parametrize("say", [(403, b""), (429, b""), (200, BLOCKED)])
def test_refusal_rests_the_host_six_hours(net, monkeypatch, say):
    _seed("ust", UST)
    _only(monkeypatch, "ust", _boom())
    net["say"]["/releases/h15/"] = say
    assert "備援：" in mo.refresh()["ust"] and mo._entry("ust_10y")["stale"] is True
    assert ("macro_ust", "fed_h15", "blocked") in net["notes"]
    net["now"] += 5.9 * 3600
    mo.refresh()
    with pytest.raises(mb.Unusable):                         # 同一台主機的另一頁也不問
        mb.ask("fed_omo", mb.URL["omo"], mb.parse_omo)
    assert len(net["calls"]) == 1
    net["now"] += 0.2 * 3600
    net["say"].clear()
    assert "備援（" in mo.refresh()["ust"] and len(net["calls"]) == 2


def test_plain_failure_rests_thirty_minutes(net, monkeypatch):
    _seed("ust", UST)
    _only(monkeypatch, "ust", _boom())
    net["say"]["/releases/h15/"] = (200, b"<html><body>new layout</body></html>")
    mo.refresh()
    net["now"] += 1700
    mo.refresh()
    assert len(net["calls"]) == 1 and mo._have("ust", "ust_10y") == UST["ust_10y"] and ("macro_ust", "fed_h15", "error") in net["notes"]
    net["now"] += 200
    mo.refresh()
    assert len(net["calls"]) == 2


def test_recovery_checks_the_borrowed_days_and_clears_label(net, monkeypatch):
    _seed("ust", UST)
    _only(monkeypatch, "ust", _boom())
    mo.refresh()
    late = {k: v + [["2026-12-24", v[-1][1]]] for k, v in UST.items()}
    mo.FETCH["ust"] = lambda: late                           # 恢復但只到 12/24：備援的 12/28 先留著，也不算主要來源失敗
    n = len(net["calls"])
    assert mo.refresh()["ust"] == "ok" and mo._entry("ust_10y")["source"] == "美國聯準會 H.15" and mo._entry("ust_10y")["period"] == "2026-12-28"
    full = {k: v + [["2026-12-28", mo._have("ust", k)[-1][1]], ["2026-12-29", 5.0]] for k, v in UST.items()}
    full["ust_10y"][1] = ["2026-12-28", 5.05]
    mo.FETCH["ust"] = lambda: full
    assert mo.refresh()["ust"] == "ok" and len(net["calls"]) == n
    e = mo._entry("ust_10y")
    assert e["source"] == "美國財政部" and "source_from" not in e and ["2026-12-28", 5.05] in mo._have("ust", "ust_10y")
    assert [d[0] for d in net["diff"]] == ["macro_ust"] and "2026-12-28 5.04 對 5.05" in net["diff"][0][2]


def test_partial_backup_keeps_the_rest_stale(net, monkeypatch):
    _seed("nyfed", FED)
    _only(monkeypatch, "nyfed", _boom())
    net["say"]["openmarket.htm"] = (503, b"")
    assert "備援：" in mo.refresh()["nyfed"] and set(mo._mem["nyfed"]["miss"]) == {"fed_target", "fed_lower"}
    assert mo._entry("effr")["stale"] is False and mo._entry("effr")["period"] == "2026-12-28"
    assert mo._entry("fed_target")["stale"] is True and mo._entry("fed_target")["period"] == "2026-12-23"


def test_gap_after_long_outage_hides_day_counts(net, monkeypatch):
    days = [(date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(30)]
    _seed("ust", {k: [[d, 5.0] for d in days] for k in UST})
    _only(monkeypatch, "ust", _boom())
    mo.refresh()
    e = mo._entry("ust_10y")
    assert e["period"] == "2026-12-28" and e["d20"] is None and e["y1"] is None


def test_owner_hears_about_long_backup_use(net, monkeypatch):
    _seed("ust", UST)
    _only(monkeypatch, "ust", _boom())
    mo.refresh()
    assert mo.problems() == []
    net["now"] += 37 * 3600
    mo.refresh()
    assert any("目前用備援" in p and "HTTP 503" in p for p in mo.problems())


# ── CPI：平常抓小檔，整份檔案當備援 ──
def test_cpi_small_file_matches_the_published_rate(net, monkeypatch):
    monkeypatch.setattr(cm, "_get", lambda u, *a, **k: _raw("nst_cpi.csv") if "funid=A030101015" in u else pytest.fail(u))
    small = dict(map(tuple, mo._fetch_tw_cpi()["tw_cpi_yoy"]))
    full = dict(map(tuple, mo.parse_tw_cpi([_raw("tw_cpi.xml", "macro")])["tw_cpi_yoy"]))
    both = set(small) & set(full)
    assert len(both) >= 3 and all(small[p] == full[p] for p in both) and small["2026-11"] == 2.53


def test_cpi_falls_back_to_the_full_file(net, monkeypatch):
    _seed("tw_cpi", {"tw_cpi_yoy": [["2026-10", 2.35]]})
    _only(monkeypatch, "tw_cpi", _boom())
    monkeypatch.setattr(mo, "_fetch_tw_cpi_file", lambda: mo.parse_tw_cpi([_raw("tw_cpi.xml", "macro")]))
    assert "備援" in mo.refresh()["tw_cpi"] and mo._have("tw_cpi", "tw_cpi_yoy") == [["2026-10", 2.35], ["2026-11", 2.53]]
    assert mo._entry("tw_cpi_yoy")["source_title"] == "消費者物價基本分類指數"


# ── 財經日曆 ──
def _cal(monkeypatch, src, old, now=1_798_600_000):
    cs._mem[src] = {"at": now, "t": now, "n": 3, **old}
    cs._state.update(loaded=True, tried=mb.time.time())
    return cs.refresh([src])[src]


def _nst_fixture(tab):
    f = {"trade": "nst_trade.csv", "orders": "nst_orders.csv"}[tab]
    return cm._from_levels(tab, cm.parse_nst(_raw(f), cm._TW_TAB[tab][4]))


@pytest.mark.parametrize("tab,who", [("trade", "財政部"), ("orders", "經濟部")])
def test_trade_and_orders_from_the_ministry(net, monkeypatch, tab, who):
    want = _nst_fixture(tab)
    old = {k: v[:-1] for k, v in want.items()}
    monkeypatch.setattr(cm, "_TW_TAB", {tab: cm._TW_TAB[tab]})
    monkeypatch.setattr(cm, "_nst", _boom())
    assert _cal(monkeypatch, "tw_stat", {"series": old}) == "ok"
    r = cs.rec("tw_stat")
    assert r["series"] == want and r["down"]["err"].startswith(tab)      # 年增率與金額都和資料庫的下一期相同
    for k in (x for x in want if ":" not in x):
        assert cm._vsrc(k, "tw_sched")["name"] == who and cm.history(k)["source"]["name"] == who
    if tab == "trade":
        e = mo._more_entry("tw_export")
        assert e["source"] == "財政部" and e["source_from"] == {"since": "2026-11", "before": "主計總處總體統計資料庫"}
    assert ("cal_tw_stat", "nstatdb", "error") in net["notes"]
    n = len(net["calls"])
    monkeypatch.setattr(cm, "_nst", _nst_fixture)
    assert _cal(monkeypatch, "tw_stat", cs.rec("tw_stat")) == "ok"        # 恢復：不再問備援，出處改回來
    assert len(net["calls"]) == n and "bk" not in cs.rec("tw_stat")["extra"] and "down" not in cs.rec("tw_stat") and not net["diff"]


def test_fx_reserve_from_statistics_page(net, monkeypatch):
    held = [[f"{y}-{m:02d}", 58900.0] for y in (2025, 2026) for m in range(1, 13)][:22]
    monkeypatch.setattr(cm, "_get", _boom())
    assert _cal(monkeypatch, "tw_fxr", {"series": {"tw_fxr": held}}) == "ok"
    assert cs.rec("tw_fxr")["series"]["tw_fxr"] == held + [["2026-11", 5896.4]] and cm.backup_of("tw_fxr")["name"] == "行政院主計總處"
    raw = "\n".join(f"{p[:4]}.{p[5:]},{v / 10}" for p, v in cs.rec("tw_fxr")["series"]["tw_fxr"] + [["2026-12", 58000.0]]).encode()
    monkeypatch.setattr(cm, "_get", lambda *a, **k: raw)
    assert _cal(monkeypatch, "tw_fxr", cs.rec("tw_fxr")) == "ok"
    assert cm.backup_of("tw_fxr") is None and cs.rec("tw_fxr")["series"]["tw_fxr"][-1] == ["2026-12", 58000.0] and not net["diff"]


def test_bea_pages_and_one_bad_page(net, monkeypatch):
    old = {"us_pce": [["2026-09", 3.7], ["2026-10", 3.9]], "us_core_pce": [["2026-10", 3.3]], "us_gdp": [["2026Q2", 2.2]]}
    monkeypatch.setattr(cm, "_nipa", _boom())
    monkeypatch.setattr(cm, "_want", lambda *a: set())
    net["say"]["gross-domestic-product"] = (200, b"<html><body>redesigned</body></html>")
    assert _cal(monkeypatch, "us_bea", {"series": old}).startswith("部分")
    s = cs.rec("us_bea")["series"]
    assert s["us_pce"][-1] == ["2026-11", 3.8] and s["us_core_pce"][-1] == ["2026-11", 3.4] and s["us_gdp"] == old["us_gdp"]
    assert cm._vsrc("us_pce", "us_sched")["name"] == "美國經濟分析局網站" and cm._vsrc("us_gdp", "us_sched")["name"] == "美國經濟分析局 NIPA"
    net["say"].clear()
    net["now"] += 1900
    assert _cal(monkeypatch, "us_bea", cs.rec("us_bea")) == "ok" and cs.rec("us_bea")["series"]["us_gdp"][-1] == ["2026Q3", 4.3]


def test_ecb_rate_table(net, monkeypatch):
    held = [["2023-01-01", 2.0], ["2026-06-17", 2.25], ["2026-09-16", 2.5]]
    monkeypatch.setattr(cm, "_get", _boom())
    assert _cal(monkeypatch, "cb_ecb", {"series": {"r": held}, "extra": {"last": "2026-12-17"}}) == "ok"
    r = cs.rec("cb_ecb")
    assert r["series"]["r"] == held + [["2026-12-23", 2.75]] and r["extra"]["last"] == "2026-12-30"
    assert cm.cb_actual("ecb", "2026-12-17") == (2.5, 2.75) and cm.history("ecb_rate")["source"]["name"] == "歐洲央行網站"
    monkeypatch.setattr(cm, "_get", lambda *a, **k: b"TIME_PERIOD,OBS_VALUE\n2026-12-21,2.5\n2026-12-22,2.5\n")
    _cal(monkeypatch, "cb_ecb", r)                                        # 資料庫只回到生效日之前：不可把已知的調整弄丟
    assert cs.rec("cb_ecb")["series"]["r"][-1] == ["2026-12-23", 2.75]
    monkeypatch.setattr(cm, "_get", lambda *a, **k: b"TIME_PERIOD,OBS_VALUE\n2026-12-22,2.5\n2026-12-23,2.7\n2026-12-30,2.7\n")
    _cal(monkeypatch, "cb_ecb", cs.rec("cb_ecb"))
    assert cs.rec("cb_ecb")["series"]["r"][-1] == ["2026-12-23", 2.7] and "bk" not in cs.rec("cb_ecb")["extra"]
    assert net["diff"] and "2026-12-23 2.75 對 2.7" in net["diff"][-1][2]


def test_ecb_hold_is_not_claimed_from_the_table(net, monkeypatch):
    """會議維持不變時，利率表看不出來：不可寫成已確認。"""
    monkeypatch.setattr(cm, "_today", lambda: "2027-02-20")
    monkeypatch.setattr(cm, "_get", _boom())
    _cal(monkeypatch, "cb_ecb", {"series": {"r": [["2026-12-23", 2.75]]}, "extra": {"last": "2027-01-15"}})
    assert cs.rec("cb_ecb")["extra"]["last"] == "2027-01-15" and cm.cb_actual("ecb", "2027-02-04")[1] is None


def test_calendar_all_down_keeps_old(net, monkeypatch):
    old = {"tw_fxr": [["2026-10", 5900.0]]}
    monkeypatch.setattr(cm, "_get", _boom())
    net["say"]["sid=t.10"] = (403, b"")
    assert "備援" in _cal(monkeypatch, "tw_fxr", {"series": old})
    assert cs.rec("tw_fxr")["series"] == old and cs.rec("tw_fxr")["err"]


def test_calendar_asks_primary_again_after_six_hours(net, monkeypatch):
    now = datetime(2026, 12, 30, 18, tzinfo=timezone(timedelta(hours=8)))
    t = now.timestamp()
    cs._mem["us_bea"] = {"at": t - 7 * 3600, "t": t - 7 * 3600, "series": {}, "down": {"t": t - 7 * 3600, "err": "HTTP 503"}}
    monkeypatch.setattr(cm, "awaiting", lambda *a: [])
    assert cs.due("us_bea", now) is True
    cs._mem["us_bea"].pop("down")
    assert cs.due("us_bea", now) is False


# ── 解析與登錄 ──
def test_holiday_and_blank_cells_are_not_values():
    d = mb.parse_h15(_raw("h15.html"))
    assert set(d) == set(UST) and all("2026-12-25" not in v and len(v) == 4 for v in d.values())


@pytest.mark.parametrize("fn", [mb.parse_h15, mb.parse_omo, mb.parse_ecb, mb.parse_gdp, lambda b: mb.parse_pce(b, True), lambda b: mb.parse_point(b, "x")])
def test_changed_layout_is_a_failure(fn):
    for b in (b"", BLOCKED, _raw("bea_pce.html")):
        with pytest.raises(mb.Unusable):
            fn(b)


def test_light_follows_the_official_bands():
    pts = mo.parse_tw_signal(_raw("tw_signal.zip", "macro"))["tw_signal"]
    assert pts and all(mb.light(s) == n for _p, s, n in pts)
    assert [mb.light(x) for x in (16, 17, 22, 23, 31, 32, 37, 38)] == ["藍", "黃藍", "黃藍", "綠", "綠", "黃紅", "黃紅", "紅"]


def test_every_backup_is_registered():
    from crawler import registry
    urls = {**{k: u for k, u in mb.URL.items()}}
    want = {"h15": "fed_h15", "omo": "fed_omo", "us_pce": "bea_web", "us_core_pce": "bea_web", "us_gdp": "bea_web"}
    for k, u in urls.items():
        sid = want.get(k, k)
        assert speed.classify(u) == (mb.SRC[sid][3], sid)
    for sid, x in mb.SRC.items():
        ids = [s["id"] for s in registry.get(x[3])["sources"]]
        assert sid in ids[1:] and registry.LICENCE[sid][0] == "A"        # 備援不排第一個
    nst = lambda f: cm._NST.format(f=f, c=41, fld="1", cod="", a="1", b="2")
    assert speed.classify(nst("A030101015")) == ("macro_tw_cpi", "nst_cpi") and speed.classify(nst("A040107010")) == ("macro_tw_unemp", "nst_unemp")
    assert speed.classify(nst("A050105010")) == ("cal_tw_stat", "nstatdb")
    assert json.dumps(mb.credits([{"src": s} for s in mb.SRC]), ensure_ascii=False).count("政府資料開放授權條款") == 7


# ── 12/30 複查補上 ──
def test_backup_without_a_newer_period_does_not_change_the_label(net, monkeypatch):
    held = {"tw_unemp": [["2026-10", 3.35], ["2026-11", 3.31]]}
    _seed("tw_unemp", held)
    _only(monkeypatch, "tw_unemp", _boom())
    assert mo.refresh()["tw_unemp"] == "備援確認沒有更新的一期"
    e = mo._entry("tw_unemp")
    assert mo._have("tw_unemp", "tw_unemp") == held["tw_unemp"] and e["source"] == "行政院主計總處" and "source_from" not in e and e["stale"] is False


def test_primary_older_than_its_own_last_day_is_a_failure_even_on_backup(net, monkeypatch):
    _seed("tw_unemp", {"tw_unemp": [["2026-10", 3.35]]})
    _only(monkeypatch, "tw_unemp", _boom())
    mo.refresh()
    mo.FETCH["tw_unemp"] = lambda: {"tw_unemp": [["2026-08", 3.4]]}
    mo.refresh()
    assert "資料日比手上舊" in mo._mem["tw_unemp"]["down"]["err"] and mo._entry("tw_unemp")["period"] == "2026-11"


def test_unreadable_latest_rate_row_drops_the_page():
    omo, ecb = _raw("openmarket.html").decode(), _raw("ecb_rates.html").decode()
    top = max(mb.parse_omo(omo.encode()).items())[1]
    lv = next(x for x in (f"{top[0]:.2f}-{top[1]:.2f}", f"{top[0]:.2f} - {top[1]:.2f}") if x in omo)
    with pytest.raises(mb.Unusable):
        mb.parse_omo(omo.replace(lv, "see note", 1).encode())
    with pytest.raises(mb.Unusable):
        mb.parse_omo(omo.replace("Level (%)", "Range", 1).encode())
    assert mb.parse_omo(b"<h4>2027</h4><p>No changes.</p>" + omo.encode()) == mb.parse_omo(omo.encode())      # 新年度還沒有表：不可拿下一年的表充數
    with pytest.raises(mb.Unusable):
        mb.parse_ecb(ecb.replace("<strong>2026</strong>", "<strong>2026*</strong>", 1).encode())


def test_ecb_primary_catching_up_halfway_keeps_the_newer_step(net, monkeypatch):
    monkeypatch.setattr(cm, "_get", _boom())
    held = [["2023-01-01", 2.0], ["2026-06-17", 2.25]]
    _cal(monkeypatch, "cb_ecb", {"series": {"r": held}, "extra": {"last": "2026-08-01"}})
    r = cs.rec("cb_ecb")
    steps = [p for p in r["series"]["r"] if p[0] > "2026-06-17"]
    assert len(steps) >= 2
    day = steps[0]
    monkeypatch.setattr(cm, "_get", lambda *a, **k: f"TIME_PERIOD,OBS_VALUE\n2026-06-17,2.25\n{day[0]},{day[1]}\n".encode())
    _cal(monkeypatch, "cb_ecb", r)
    r2 = cs.rec("cb_ecb")
    assert r2["series"]["r"][-1] == steps[-1] and r2["extra"]["bk"]["r"]["since"] == steps[1][0] and r2["extra"]["last"] == r["extra"]["last"]
    e = next(x for x in cm.ev_cb("2026-12-17", "2026-12-18") if x["hist_key"] == "ecb_rate")
    assert e["actual"] == steps[-1][1] and e["source"]["name"] == "歐洲央行網站"
    old = [x for x in cm.ev_cb("2026-01-01", "2026-06-30") if x["hist_key"] == "ecb_rate" and x["actual"] is not None]
    assert all(x["source"]["name"] != "歐洲央行網站" for x in old)


def test_label_belongs_to_the_borrowed_period_only_and_primary_is_asked_again(net, monkeypatch):
    want = _nst_fixture("orders")
    monkeypatch.setattr(cm, "_TW_TAB", {"orders": cm._TW_TAB["orders"]})
    monkeypatch.setattr(cm, "_nst", _boom())
    _cal(monkeypatch, "tw_stat", {"series": {k: v[:-1] for k, v in want.items()}})
    last, prev = want["tw_orders"][-1][0], want["tw_orders"][-2][0]
    assert cm._vsrc("tw_orders", "tw_sched", last)["name"] == "經濟部" and cm._vsrc("tw_orders", "tw_sched", prev)["name"] != "經濟部"
    assert cm.history("tw_orders")["source_from"]["since"] == last
    monkeypatch.setattr(cm, "awaiting", lambda *a: [("tw_export", "x")])
    assert "tw_orders" in cm._want("tw_stat", cs.rec("tw_stat"))
