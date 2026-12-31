"""資料來源失敗時馬上切到備援（總帳 144，2026-12-29）。測試用假資料，不連外。"""
import io
import json
import time
import zipfile
from datetime import date

import pytest
import requests

import calendar_macro as cm
import econ_calendar as ec
import freshness
import fundamentals as fu
import us_direct as ud


# ── 美國總經：FRED → 原始發布機關 ────────────────────────────────
def _census(rows, et=True):
    head = "per_idx,cat_idx,dt_idx,et_idx,geo_idx,is_adj,val" if et else "per_idx,cat_idx,dt_idx,geo_idx,is_adj,val"
    per = "\n".join(f"{i + 1},{m}-2026" for i, m in enumerate("Sep Oct Nov".split()))
    t = ("CATEGORIES\ncat_idx,cat_code,cat_desc,cat_indent\n1,44X72,\"44X72: Retail\",0\n2,441,\"441: Cars\",0\n\n"
         "DATA TYPES\ndt_idx,dt_code,dt_desc,dt_unit\n1,SM,\"Sales\",MLN$\n\nGEO LEVELS\ngeo_idx,geo_code,geo_desc\n1,US,\"U.S. Total\"\n2,NO,\"Northeast\"\n\n"
         f"TIME PERIODS\nper_idx,per_name\n{per}\n\nNOTES\n\"一段說明\"\n\nDATA UPDATED ON\nWednesday, 16-Dec-26\n\nDATA\n{head}\n" + "\n".join(rows))
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("X-mf.csv", t)
        z.writestr("/README", "x")
    return b.getvalue()


GOOD = ["1,1,1,0,1,1,1000", "2,1,1,0,1,1,1010", "3,1,1,0,1,1,1000", "3,1,1,0,1,0,9999", "3,1,1,0,2,1,8888", "3,1,0,1,1,1,0.5", "3,2,1,0,1,1,77"]


def test_census_takes_only_national_seasonally_adjusted_values():
    got = ud.parse_census(_census(GOOD))
    assert got[("44X72", "SM")] == {"2026-09": 1000.0, "2026-10": 1010.0, "2026-11": 1000.0}
    assert got[("441", "SM")] == {"2026-11": 77.0}
    assert ud.parse_census(_census(["1,1,1,1,1,5"], et=False)) == {("44X72", "SM"): {"2026-09": 5.0}}


def test_census_changed_columns_are_refused():
    raw = _census(["1,1,1,0,1,1,5"])
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        t = z.read("X-mf.csv").decode().replace("is_adj", "adjusted")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("X-mf.csv", t)
    with pytest.raises(cm.SourceError):
        ud.parse_census(b.getvalue())


def test_g17_reads_months_and_ignores_other_series():
    raw = b'"B50001: Total index"\n"B50001"  2026  100.0  101.0  \n"B50002"  2026  1.0\n'
    assert ud.parse_g17(raw, "B50001") == {"2026-01": 100.0, "2026-02": 101.0}
    with pytest.raises(cm.SourceError):
        ud.parse_g17(b"<html>", "B50001")


@pytest.fixture
def fred(monkeypatch):
    asked = []
    monkeypatch.setattr(cm, "_want", lambda *a: set())
    monkeypatch.setattr(cm, "_today", lambda: "2026-12-29")

    def lv(sid, files):
        if sid not in ud.DIRECT:
            raise cm.SourceError("沒有備援")
        return {"2026-10": 100.0, "2026-11": 101.0}
    monkeypatch.setattr(ud, "levels", lv)

    def set_(fn):
        monkeypatch.setattr(cm, "_fred_points", lambda sid, *a: (asked.append(sid), fn(sid))[1])
        return asked
    return set_


def _raise(msg):
    raise cm.SourceError(msg)


def test_agencies_are_asked_first_and_fred_only_for_the_rest(fred):
    """12/31：數字本來就是原始機關發布的，先問它們；沒設勞工部金鑰時只有失業金問 FRED，連不上一次就不再等。"""
    asked = fred(lambda sid: _raise("連線失敗 ReadTimeout"))
    m = cm._fetch_us_fred_more(None)
    assert asked == ["ICSA"], "一次連不上就不再一項一項等"
    assert m["series"]["us_retail"] == [["2026-11", 1.0]] and m["series"]["us_starts"][-1] == ["2026-11", 10.1]
    assert m["extra"]["via"]["us_retail"] == "美國普查局" and m["extra"]["via"]["us_ip"] == "美國聯準會 G.17"
    assert "us_claims" not in m["series"] and "ICSA" in m["part"]          # 沒拿到的照實寫出來，不補值


def test_fred_fills_only_what_the_agency_could_not_give(fred, monkeypatch):
    good = ud.levels
    monkeypatch.setattr(ud, "levels", lambda sid, files: _raise("HTTP 503") if sid == "RSAFS" else good(sid, files))
    asked = fred(lambda sid: [["2026-10", 1.0], ["2026-11", 2.0]])
    m = cm._fetch_us_fred_more(None)
    assert asked == ["ICSA", "CCSA", "RSAFS"]
    assert m["extra"]["via"]["us_retail"] == "" and m["extra"]["via"]["us_ip"] == "美國聯準會 G.17"


def test_waiting_for_a_new_period_takes_whoever_has_it_first(fred, monkeypatch):
    """機關檔案還是上一期、FRED 已經有新的一期：用新的；兩邊都還沒有就維持機關的。"""
    monkeypatch.setattr(cm, "_want", lambda *a: {"us_retail"})
    old = {"series": {"us_retail": [["2026-11", 1.0]]}, "extra": {"via": {"us_retail": "美國普查局"}}}
    asked = fred(lambda sid: [["2026-11", 1.0], ["2026-12", 0.4]])
    m = cm._fetch_us_fred_more(old)
    assert asked == ["RSAFS"] and m["series"]["us_retail"][-1] == ["2026-12", 0.4] and m["extra"]["via"]["us_retail"] == ""
    fred(lambda sid: [["2026-11", 1.0]])
    assert cm._fetch_us_fred_more(old)["extra"]["via"]["us_retail"] == "美國普查局"


def _dol(rows):
    return json.dumps({"data": [{"rptdate": d, "c4": 1, "c5": a, "c7": b} for d, a, b in rows]}).encode()


WEEKS = [("2026-12-26", 214000, 0), ("2026-12-19", "219000", 1901000), ("2026-12-12", 224000, 1897000), ("2026-12-05", 230000, 1880000), ("2026-11-28", 228000, 1875000)]


def test_labor_department_gives_weekly_claims(fred, monkeypatch):
    """欄位依官方說明頁：rptdate 當週結束日、c5 季調初領、c7 季調續領；續領晚一週，還沒有的不當成 0。"""
    monkeypatch.undo()
    monkeypatch.setenv("DOL_API_KEY", "SECRET-DOL")
    monkeypatch.setattr(cm, "_today", lambda: "2026-12-31")
    monkeypatch.setattr(cm, "_want", lambda *a: {"us_claims", "us_cclaims"})
    calls = []
    monkeypatch.setattr(cm, "_get", lambda url, *a, **k: calls.append((url, k["params"])) or _dol(WEEKS))
    m = cm._fetch_us_fred_more(None)
    assert m["series"]["us_claims"][-1] == ["2026-12-26", 21.4] and m["series"]["us_cclaims"][-1] == ["2026-12-19", 190.1]
    assert set(m["extra"]["via"].values()) == {"美國勞工部"} and m["part"] is None
    assert len(calls) == 1 and calls[0][1]["sort_by"] == "rptdate"         # 兩個數列同一份，只問一次；沒有問 FRED
    monkeypatch.setattr(cm, "_today", lambda: "2027-01-31")                 # 對方停更超過 25 天：不當成最新
    with pytest.raises(cm.SourceError):
        cm._direct_points("ICSA", "lin", 1e-4, {})


@pytest.mark.parametrize("bad", [[("2026-12-25", 214000, 1900000)] + WEEKS, [("2026-12-26", 214, 1900000)] + WEEKS[1:], [("2026-12-26", 215000, 0)] + WEEKS, WEEKS[:3]])
def test_labor_department_odd_values_are_refused(bad):
    with pytest.raises(cm.SourceError):
        ud.parse_dol(_dol(bad))


def test_labor_department_key_never_reaches_messages(monkeypatch):
    monkeypatch.setenv("DOL_API_KEY", "SECRET-DOL")

    def boom(url, **k):
        raise requests.ConnectionError(url + "?X-API-KEY=SECRET-DOL")
    monkeypatch.setattr(cm.requests, "get", boom)
    with pytest.raises(cm.SourceError) as e:
        ud.levels("ICSA", {})
    assert "SECRET" not in str(e.value) and e.value.__suppress_context__


def test_monitor_shows_each_side(fred, monkeypatch):
    """12/29：FRED 補登記到抓取監控；另一邊成功時，失敗的那一邊仍要看得到。"""
    import crawler
    from crawler import registry
    seen = []
    monkeypatch.setattr(crawler, "note", lambda item, sid, st, **k: seen.append((item, sid, st, k.get("err"))))
    fred(lambda sid: _raise("連線失敗 ReadTimeout"))
    cm._fetch_us_fred_more(None)
    assert [x[:3] for x in seen] == [("cal_us_fred", "us_direct", "ok"), ("cal_us_fred", "fred", "error")] and "ReadTimeout" in seen[1][3]
    assert [x["id"] for x in registry.get("cal_us_fred")["sources"]] == ["us_direct", "fred"]


def test_old_file_is_not_used_as_backup(fred, monkeypatch):
    fred(lambda sid: _raise("連線失敗 ReadTimeout"))
    monkeypatch.setattr(ud, "levels", lambda sid, files: {"2026-06": 1.0, "2026-07": 2.0})
    with pytest.raises(cm.SourceError):
        cm._fetch_us_fred_more(None)


def test_backup_does_not_replace_newer_values(fred):
    fred(lambda sid: _raise("連線失敗 ReadTimeout"))
    old = {"series": {"us_retail": [["2026-11", 1.0], ["2026-12", 3.0]]}, "extra": {"via": {"us_retail": ""}}}
    m = cm._fetch_us_fred_more(old)
    assert m["series"]["us_retail"][-1] == ["2026-12", 3.0] and m["extra"]["via"]["us_retail"] == ""


def test_one_file_is_downloaded_once(monkeypatch):
    n = []
    monkeypatch.setattr(cm, "_get", lambda url, *a, **k: n.append(url) or _raise("HTTP 503"))
    files = {}
    for sid in ("HOUST", "PERMIT"):
        with pytest.raises(cm.SourceError):
            ud.levels(sid, files)
    assert len(n) == 1


def test_source_shown_is_the_one_actually_used(monkeypatch):
    import calendar_sources as cs
    r = {"at": 1.0, "extra": {"via": {"us_retail": "美國普查局", "us_ip": ""}}}
    monkeypatch.setattr(cm, "rec", lambda k: r)
    monkeypatch.setattr(cs, "rec", lambda k: r)
    assert cm._vsrc("us_retail", "us_sched")["name"] == "美國普查局"
    assert "FRED" in cm._vsrc("us_ip", "us_sched")["name"]


# ── 美國發布排程：重啟後 FRED 沒回應，日期還在 ─────────────────────
def test_schedule_survives_restart(monkeypatch):
    kept = {}
    from state_store import store
    monkeypatch.setattr(store, "set_meta", lambda k, v: kept.update({k: json.loads(json.dumps(v))}))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: kept.get(k, d))
    monkeypatch.setattr(ec, "_fred_key", lambda: "k")
    monkeypatch.setattr(ec, "_cache", {"rid": {"ICSA": (time.time(), 180)}})
    monkeypatch.setattr(ec, "_fred_release_dates_one", lambda key, rid, f, t: [("2027-01-08", rid, "Employment")])
    assert ec._fred_future_releases("2026-12-01", "2027-01-31", [50]) == [("2027-01-08", 50, "Employment")]

    monkeypatch.setattr(ec, "_cache", {})                      # 重啟：20 小時內的直接用，不送請求
    monkeypatch.setattr(ec, "_fred_release_dates_one", lambda *a: pytest.fail("不該再問"))
    assert ec._fred_future_releases("2026-12-01", "2027-01-31", [50]) and not ec._cache["reldates_stale_at"]

    kept[ec._SCHED_META]["rel"]["50"][0] -= 86400
    monkeypatch.setattr(ec, "_cache", {})
    monkeypatch.setattr(ec, "_fred_release_dates_one", lambda *a: None)
    monkeypatch.setattr(ec, "_fred_series_release", lambda s: None)
    assert ec._release_id_cached("ICSA") == 180
    assert ec._fred_future_releases("2026-12-01", "2027-01-31", [50]) == [("2027-01-08", 50, "Employment")]
    assert ec._cache["reldates_stale_at"]                      # 畫面會標「沿用幾點的排程」

    kept[ec._SCHED_META]["rel"]["50"][0] -= 21 * 86400         # 超過 21 天就不用
    monkeypatch.setattr(ec, "_cache", {})
    assert ec._fred_future_releases("2026-12-01", "2027-01-31", [50]) is None


# ── 上櫃融資券 ────────────────────────────────────────────────
class R:
    def __init__(self, j):
        self.status_code, self._j = 200, j

    def json(self):
        return self._j


def _open_rows(day="1151228", n=400):
    return [{"Date": day, "SecuritiesCompanyCode": f"{1000 + i}", "ShortSaleBalancePreviousDay": "21", "ShortSaleBalance": "25",
             "ShortSaleQuota": "119769", "ShortSaleUtilizationRate": "0.01", "MarginPurchaseBalance": "32601",
             "MarginPurchaseQuota": "119769", "Offsetting": "3"} for i in range(n)]


def _web(day="115/12/28", n=400, total=None):
    f = ["代號", "名稱", "前資餘額(張)", "資買", "資賣", "現償", "資餘額", "資屬證金", "資使用率(%)", "資限額", "前券餘額(張)", "券賣", "券買",
         "券償", "券餘額", "券屬證金", "券使用率(%)", "券限額", "資券相抵(張)", "備註"]
    d = [[f"{1000 + i}", "測試股", "26,203", "6,470", "72", "0", "32,601", "99", "27.21", "119,769", "21", "0", "0", "0", "25", "0", "0.01",
          "119,769", "3", ""] for i in range(n)]
    return {"date": "20261228", "tables": [{"title": "融資融券餘額", "date": day, "totalCount": total or n, "fields": f, "data": d}]}


@pytest.fixture
def otc(monkeypatch):
    kept, calls = {}, []
    from state_store import store
    monkeypatch.setattr(store, "set_meta", lambda k, v: kept.update({k: json.loads(json.dumps(v))}))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: kept.get(k, d))
    monkeypatch.setattr(fu, "_otc_margin_good", {})
    monkeypatch.setattr(fu, "_RETRY_SLEEP", 0)
    monkeypatch.setenv("TPEX_WEB_FALLBACK", "on")
    monkeypatch.setattr(freshness, "expected_date", lambda *a, **k: "2026-12-28")

    def use(fn):
        monkeypatch.setattr(fu.source_client, "get", lambda url, **k: calls.append("web" if "/www/" in url else "open") or fn(url))
        return calls
    use.kept = kept
    return use


def _down(url):
    raise fu.requests.ReadTimeout("x")


def test_web_table_gives_the_same_numbers_as_open_data(otc):
    calls = otc(lambda u: R(_open_rows()))
    a = fu._fetch_tpex_margin_short(3)
    fu._otc_margin_good = {}
    otc.kept.clear()
    otc(lambda u: R(_web()) if "/www/" in u else _down(u))
    assert fu._fetch_tpex_margin_short(3) == a and len(a) == 400
    assert calls == ["open", "open", "web"], "開放資料版一失敗，下一個就問網站版"


def test_same_period_is_not_downloaded_again_and_survives_outage(otc, monkeypatch):
    calls = otc(lambda u: R(_open_rows()))
    a = fu._fetch_tpex_margin_short(3)
    otc(_down)
    assert fu._fetch_tpex_margin_short(3) == a and len(calls) == 1
    fu._otc_margin_good = {}                                   # 重啟：從資料庫讀回
    assert fu._fetch_tpex_margin_short(3) == a and len(calls) == 1
    fu._otc_margin_good["at"] -= 7 * 3600                      # 放太久：再問一次，對方沒回應才用同一期的
    assert fu._fetch_tpex_margin_short(3) == a and len(calls) == 4


def test_previous_period_is_never_used_as_todays(otc, monkeypatch):
    otc(lambda u: R(_open_rows()))
    fu._fetch_tpex_margin_short(3)
    monkeypatch.setattr(freshness, "expected_date", lambda *a, **k: "2026-12-29")
    otc(_down)
    assert fu._fetch_tpex_margin_short(3) == {}

    def unsure(*a, **k):
        raise RuntimeError("休市表不確定")
    monkeypatch.setattr(freshness, "expected_date", unsure)
    assert fu._fetch_tpex_margin_short(3) == {}


def test_cut_off_or_renamed_web_table_is_refused(otc):
    otc(lambda u: R(_web(total=931)) if "/www/" in u else _down(u))
    assert fu._fetch_tpex_margin_short(3) == {}
    bad = _web()
    bad["tables"][0]["fields"][14] = "券餘"
    otc(lambda u: R(bad) if "/www/" in u else _down(u))
    assert fu._fetch_tpex_margin_short(3) == {} and not otc.kept


@pytest.mark.parametrize("raw,want", [("1151228", "2026-12-28"), ("115/12/28", "2026-12-28"), ("20261228", "2026-12-28"), ("", ""), ("x", "")])
def test_roc_date(raw, want):
    assert fu._roc_iso(raw) == want


def test_every_backup_has_a_source_name():
    assert ud.fresh_enough("2026-12-12", date(2026, 12, 29)) and not ud.fresh_enough("2026-11-28", date(2026, 12, 29))
    assert set(ud.DIRECT) == set(cm._FRED)
    assert all(v[0][1].startswith("https://") for v in ud.DIRECT.values()) and ud.fresh_enough("2026-10", date(2026, 12, 29))


def test_health_check_knows_the_switch():
    import source_health as sh
    rows = [{"host": "api.stlouisfed.org", "state": "down"}, {"host": "www.census.gov", "state": "ok"}]
    assert "api.stlouisfed.org" in sh._secondary_covered(rows)
    assert "api.stlouisfed.org" not in sh._secondary_covered(rows[:1]), "還沒切過去就照舊通知"
    assert "勞工部金鑰" in sh.playbook("api.stlouisfed.org")[1]


# ── 上櫃日行情：開放資料版失敗 → 網站版同一張表 ─────────────────────
def _otc_web(n=400, total=None, change="+0.11"):
    f = ["代號", "名稱", "收盤 ", "漲跌", "開盤 ", "最高 ", "最低", "成交股數  ", " 成交金額(元)", " 成交筆數 ", "最後買價", "最後買量<br>(張數)"]
    d = [[f"{3000 + i}", "測試股", "9.89", change, "9.78", "9.90", "9.77", "5,471,000", "53,829,310", "609", "9.88", "2"] for i in range(n)]
    return {"tables": [{"title": "上櫃股票每日收盤行情(不含定價)", "date": "115/12/29", "totalCount": total or n, "fields": f, "data": d}]}


def _otc_open(n=400):
    return [{"Date": "1151229", "SecuritiesCompanyCode": f"{3000 + i}", "CompanyName": "測試股", "Close": "9.89", "Change": "0.11", "Open": "9.78",
             "High": "9.90", "Low": "9.77", "TradingShares": "5471000", "TransactionAmount": "53829310"} for i in range(n)]


@pytest.fixture
def otcq(monkeypatch):
    import stock_universe as su
    calls, kept = [], []
    monkeypatch.setattr(su.time, "sleep", lambda s: None)
    monkeypatch.setenv("TPEX_WEB_FALLBACK", "on")
    monkeypatch.setattr(su, "_keep_official", lambda m, k, p: kept.append((m, k, len(p))))

    def use(fn):
        monkeypatch.setattr(su.source_client, "get", lambda url, **k: calls.append("web" if "/www/" in url else "open") or fn(url))
        return su
    use.calls, use.kept = calls, kept
    return use


def test_otc_list_web_table_equals_open_data(otcq):
    a = otcq(lambda u: R(_otc_open()))._fetch_tpex_list()
    b = otcq(lambda u: R(_otc_web()) if "/www/" in u else _down(u))._fetch_tpex_list()
    assert a == b and len(a) == 400 and a[0]["quote_date"] == "2026-12-29" and a[0]["change"] == 0.11
    assert otcq.calls == ["open", "open", "web"] and otcq.kept == [("OTC", "openapi", 400)] * 2


def test_cut_off_otc_table_is_refused_then_asks_open_data_again(otcq):
    n = []

    def f(u):
        n.append(1)
        return R(_otc_web(total=1028)) if "/www/" in u else R(_otc_open()) if len(n) == 3 else _down(u)
    assert len(otcq(f)._fetch_tpex_list()) == 400 and otcq.calls == ["open", "web", "open"]


def test_otc_rows_without_comparable_change_stay_blank(otcq):
    rows = otcq(lambda u: R(_otc_web(change="除息 ")) if "/www/" in u else _down(u))._fetch_tpex_list()
    assert rows and rows[0]["change"] is None and rows[0]["change_pct"] is None


def test_otc_all_down_returns_empty(otcq):
    assert otcq(_down)._fetch_tpex_list() == [] and otcq.calls == ["open", "web", "open"]


def test_website_tables_are_off_by_default(otc, otcq, monkeypatch):
    monkeypatch.delenv("TPEX_WEB_FALLBACK")
    calls = otc(_down)
    assert fu._fetch_tpex_margin_short(3) == {} and set(calls) == {"open"} and len(calls) == 3
    assert otcq(_down)._fetch_tpex_list() == [] and otcq.calls == ["open"] * 3
