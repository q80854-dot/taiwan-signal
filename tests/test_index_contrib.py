"""權值股貢獻點數（index_contrib）：逐筆檢核、權重、貢獻點數、與官方指數對帳、官方格式解析。不連網。"""
import pytest

import index_contrib as ic

D = "2026-12-04"


def _day(code, close, chg, name=None, date=D):
    return {"code": code, "name": name or code, "close": close, "change": chg, "vol": 1000, "date": date}


def _prof(sh, ind="24", market="TSE", stale=False):
    p = {"issued_shares": sh, "industry": ind, "market": market}
    if stale:
        p["stale"] = True
    return p


USED = {"day": "openapi_day", "idx": "openapi_idx"}


def _exact_index(day, prof, prev=1000.0):
    """依同一套公式算出「完全一致」的官方漲跌點數，用來測對帳通過。"""
    rows = [(x["close"] - x["change"], x["close"], prof[x["code"]]["issued_shares"]) for x in day
            if ic._is_common(x["code"]) and x["close"]]
    tot = sum(p0 * s for p0, _, s in rows)
    chg = sum(prev * p0 * s / tot * (c / p0 - 1) for p0, c, s in rows)
    return {"close": prev + chg, "change": chg, "date": D, "change_pct": None}


def test_weights_points_and_reconcile_pass():
    day = [_day("2330", 110, 10), _day("2317", 95, -5), _day("1101", 50, 0)]
    prof = {"2330": _prof(100), "2317": _prof(100), "1101": _prof(200)}
    idx = _exact_index(day, prof)
    d = ic.compute(day, idx, prof, USED)
    assert d["ok"] and d["check"]["status"] == "pass"
    assert d["check"]["weight_sum"] == pytest.approx(100.0)
    w = {r["code"]: r for r in d["top_weight"]}
    # 參考價×股數：2330 100×100、2317 100×100、1101 50×200 → 各 1/3
    assert w["2330"]["weight"] == pytest.approx(33.3333, abs=1e-3)
    assert w["2330"]["points"] == pytest.approx(1000 / 3 * 0.10, abs=0.01)
    assert w["2317"]["points"] == pytest.approx(-1000 / 3 * 0.05, abs=0.01)
    assert d["check"]["resid"] == pytest.approx(0, abs=0.01)
    assert [g["code"] for g in d["gainers"]] == ["2330"] and [g["code"] for g in d["losers"]] == ["2317"]


def test_row_exclusions_have_reasons_and_etf_tdr_preferred_skipped():
    day = [_day("2330", 110, 10), _day("2317", None, None), _day("1101", 50, None), _day("2303", 50, 1, date="2026-12-03"),
           _day("2002", 30, 1), _day("0050", 200, 2), _day("2881A", 60, 0), _day("910322", 10, 0), _day("9105", 5, 0, name="泰金寶-DR")]
    prof = {"2330": _prof(100), "2317": _prof(100), "1101": _prof(100), "2303": _prof(100), "2002": {"industry": "10", "market": "TSE"},
            "9105": _prof(100, ind="91")}
    d = ic.compute(day, {"close": 1010, "change": 10, "date": D}, prof, USED)
    reasons = {e["code"]: e["reason"] for e in d["excluded_list"]}
    assert set(reasons) == {"2317", "1101", "2303", "2002"}
    assert "無成交" in reasons["2317"] and "漲跌價差" in reasons["1101"] and "日期" in reasons["2303"] and "股數" in reasons["2002"]
    codes = [a[0] for a in d["all"]]
    assert codes == ["2330"]                     # ETF、特別股、TDR 都不算
    assert d["check"]["included"] == 1 and d["check"]["excluded"] == 4 and d["check"]["date_mismatch"] == 1


def test_warn_rows_limit_and_stale_shares():
    day = [_day("2330", 130, 30), _day("2317", 100, 1)]
    prof = {"2330": _prof(100), "2317": _prof(100, stale=True)}
    d = ic.compute(day, _exact_index(day, prof), prof, USED)
    wl = {x["code"]: " ".join(x["notes"]) for x in d["warn_list"]}
    assert "10%" in wl["2330"] and "沿用" in wl["2317"]
    assert d["check"]["warned"] == 2
    assert all(r["check"] == "warn" for r in d["top_weight"])


@pytest.mark.parametrize("off,status", [(0.0, "pass"), (0.08, "warn"), (0.30, "fail")])
def test_reconcile_status(off, status):
    day = [_day("2330", 110, 10), _day("2317", 99, -1)]
    prof = {"2330": _prof(1000), "2317": _prof(1000)}
    idx = _exact_index(day, prof)
    idx["change"] = idx["change"] * (1 + off)
    d = ic.compute(day, idx, prof, USED)
    assert d["check"]["status"] == status


def test_small_move_uses_point_floor():
    day = [_day("2330", 100.1, 0.1), _day("2317", 100, 0)]
    prof = {"2330": _prof(1000), "2317": _prof(1000)}
    idx = _exact_index(day, prof, prev=20000)
    idx["change"] += 2.5                          # 差 2.5 點 < 3 點下限 → 仍算通過
    assert ic.compute(day, idx, prof, USED)["check"]["status"] == "pass"


def test_no_rows_is_not_ok():
    d = ic.compute([_day("2330", None, None)], {"close": 1, "change": 0, "date": D}, {"2330": _prof(1)}, USED)
    assert d["ok"] is False


def test_parsers_openapi_report_csv():
    rows = ic._day_rows_openapi([{"Date": "1151204", "Code": "2330", "Name": "台積電", "TradeVolume": "1",
                                  "ClosingPrice": "2260.00", "Change": "-55.0000"},
                                 {"Date": "1151204", "Code": "1423", "Name": "利華", "TradeVolume": "0",
                                  "ClosingPrice": "", "Change": "0.0000"}])
    assert rows[0] == {"code": "2330", "name": "台積電", "close": 2260.0, "change": -55.0, "vol": 1.0, "date": D}
    assert rows[1]["close"] is None
    csv = ('日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數\n'
           '"1151204","2330","台積電","29,037,807","1","2330.00","2335.00","2255.00","2,260.00","-55.0000","1"\n')
    r2 = ic._day_rows_csv(csv)
    assert r2[0]["close"] == 2260.0 and r2[0]["change"] == -55.0 and r2[0]["date"] == D
    assert ic._day_rows_csv("壞掉的表頭\n1,2") == []
    rj = ic._day_rows_report_json({"stat": "OK", "date": "20261204", "fields": ["證券代號", "證券名稱", "成交股數", "收盤價", "漲跌(+/-)", "漲跌價差"],
                                   "data": [["2330", "台積電", "1", "2,260.00", "<p style= color:green>-</p>", "55.00"],
                                            ["2317", "鴻海", "1", "223.00", "<p style= color:red>+</p>", "5.00"]]})
    assert rj[0]["change"] == -55.0 and rj[1]["change"] == 5.0 and rj[0]["date"] == D


def test_index_parsers():
    o = ic._index_openapi([{"日期": "1151204", "指數": "寶島股價指數", "收盤指數": "1", "漲跌": "-", "漲跌點數": "1"},
                           {"日期": "1151204", "指數": "發行量加權股價指數", "收盤指數": "40963.46", "漲跌": "-",
                            "漲跌點數": "1,079.63", "漲跌百分比": "-2.57"}])
    assert o == {"close": 40963.46, "change": -1079.63, "date": D, "change_pct": -2.57}
    r = ic._index_report({"date": "20261204", "tables": [{"fields": ["指數", "收盤指數", "漲跌(+/-)", "漲跌點數", "漲跌百分比(%)", "特殊處理註記"],
                                                         "data": [["發行量加權股價指數", "40,963.46", "<p style ='color:green'>-</p>", "1,079.63", "-2.57", ""]]}]})
    assert r["close"] == 40963.46 and r["change"] == -1079.63 and r["date"] == D
    assert ic._index_openapi([{"指數": "發行量加權股價指數", "收盤指數": "--", "漲跌點數": "1"}]) is None


def test_sources_prefers_report_when_openapi_behind(monkeypatch):
    old = [_day("2330", 1, 0, date="2026-12-03")]
    new = [_day("2330", 1, 0)]
    monkeypatch.setattr(ic, "_fetch_day", lambda k: old if k == "openapi" else new)
    monkeypatch.setattr(ic, "_fetch_index", lambda k: {"close": 1, "change": 0, "date": "2026-12-03" if k == "openapi" else D})
    day, idx, used = ic._sources(D)
    assert day[0]["date"] == D and idx["date"] == D and used == {"day": "report_day", "idx": "report_idx"}


def test_sources_mixed_dates_fall_back_to_matching_pair(monkeypatch):
    monkeypatch.setattr(ic, "_fetch_day", lambda k: [_day("2330", 1, 0)] if k == "openapi" else [])
    monkeypatch.setattr(ic, "_fetch_index", lambda k: {"close": 1, "change": 0, "date": "2026-12-03" if k == "openapi" else D})
    day, idx, used = ic._sources(D)
    assert idx["date"] == D and used["idx"] == "report_idx" and used["day"] == "openapi_day"


def test_get_keeps_last_good_on_failure(monkeypatch):
    good = {"ok": True, "date": D, "check": {"status": "pass"}}
    monkeypatch.setattr(ic, "_cache", {"at": 0.0, "data": good, "ttl": 0})
    monkeypatch.setattr(ic, "_sources", lambda e: ([], None, {}))
    out = ic.get()
    assert out["ok"] and out["stale"] is True and out["date"] == D


def test_route_returns_503_json_when_unavailable(monkeypatch):
    import app
    monkeypatch.setattr(ic, "get", lambda force=False: {"ok": False, "error": "證交所日行情或加權指數暫時取不到"})
    app._RESP_CACHE.clear() if hasattr(app, "_RESP_CACHE") else None
    with app.app.test_request_context():
        resp = app.api_market_index_contrib.__wrapped__()
    body, code = resp
    assert code == 503 and body.get_json()["ok"] is False
