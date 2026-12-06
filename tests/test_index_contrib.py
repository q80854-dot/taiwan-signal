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
AUX = {"refs": {}, "events": {}, "changed": set()}     # 輔助表都取得到但沒有特殊個股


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
    d = ic.compute(day, idx, prof, USED, None, AUX)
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
    d = ic.compute(day, {"close": 1010, "change": 10, "date": D}, prof, USED, None, AUX)
    reasons = {e["code"]: e["reason"] for e in d["excluded_list"]}
    assert set(reasons) == {"2317", "1101", "2303", "2002"}
    assert "無成交" in reasons["2317"] and "漲跌價差" in reasons["1101"] and "日期" in reasons["2303"] and "股數" in reasons["2002"]
    codes = [a[0] for a in d["all"]]
    assert codes == ["2330"]                     # ETF、特別股、TDR 都不算
    assert d["check"]["included"] == 1 and d["check"]["excluded"] == 4 and d["check"]["date_mismatch"] == 1


def test_warn_rows_limit_and_stale_shares():
    day = [_day("2330", 130, 30), _day("2317", 100, 1)]
    prof = {"2330": _prof(100), "2317": _prof(100, stale=True)}
    d = ic.compute(day, _exact_index(day, prof), prof, USED, None, AUX)
    wl = {x["code"]: " ".join(x["notes"]) for x in d["warn_list"]}
    assert "10%" in wl["2330"] and "沿用" in wl["2317"]
    assert d["check"]["warned"] == 2
    assert all(r["check"] == "warn" for r in d["top_weight"])


@pytest.mark.parametrize("off,status", [(0.0, "pass"), (0.02, "warn"), (0.10, "fail")])
def test_reconcile_status(off, status):
    day = [_day("2330", 110, 10), _day("2317", 99, -1)]
    prof = {"2330": _prof(1000), "2317": _prof(1000)}
    idx = _exact_index(day, prof, prev=100000)        # 漲跌點數夠大，百分比門檻才會高於 3 點下限
    idx["change"] = idx["change"] * (1 + off)
    d = ic.compute(day, idx, prof, USED, None, AUX)
    assert d["check"]["status"] == status


def test_small_move_uses_point_floor():
    day = [_day("2330", 100.1, 0.1), _day("2317", 100, 0)]
    prof = {"2330": _prof(1000), "2317": _prof(1000)}
    idx = _exact_index(day, prof, prev=20000)
    idx["change"] += 2.5                          # 差 2.5 點 < 3 點下限 → 仍算通過
    assert ic.compute(day, idx, prof, USED, None, AUX)["check"]["status"] == "pass"


def test_no_rows_is_not_ok():
    d = ic.compute([_day("2330", None, None)], {"close": 1, "change": 0, "date": D}, {"2330": _prof(1)}, USED, None, AUX)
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


def test_refresh_keeps_last_good_on_failure(monkeypatch):
    good = {"ok": True, "points_ok": True, "date": D, "check": {"status": "pass"}}
    monkeypatch.setattr(ic, "_cache", {"at": 0.0, "data": good, "ttl": 0})
    monkeypatch.setattr(ic, "_sources", lambda e: ([], None, {}))
    out = ic._refresh()
    assert out["ok"] and out["stale"] is True and out["date"] == D


def test_get_never_blocks_when_cached(monkeypatch):
    """快取過期時立刻回舊資料（refreshing），抓資料在背景執行緒。"""
    good = {"ok": True, "points_ok": True, "date": D, "check": {"status": "pass"}}
    monkeypatch.setattr(ic, "_cache", {"at": 0.0, "data": good, "ttl": 0})
    import threading
    gate = threading.Event()
    monkeypatch.setattr(ic, "_refresh", lambda: gate.wait(5))
    monkeypatch.setattr(ic, "_worker", {"t": None})
    out = ic.get()
    gate.set()
    assert out["ok"] and out.get("refreshing") is True


def test_route_returns_503_json_when_unavailable(monkeypatch):
    import app
    monkeypatch.setattr(ic, "get", lambda force=False: {"ok": False, "error": "證交所日行情或加權指數暫時取不到"})
    app._RESP_CACHE.clear() if hasattr(app, "_RESP_CACHE") else None
    with app.app.test_request_context():
        resp = app.api_market_index_contrib()
    body, code = resp
    assert code == 503 and body.get_json()["ok"] is False


# ───────── 2026-12-06 第二輪：依證交所《發行量加權股價指數編製要點》的成分與基準價 ─────────
def _aux(refs=None, events=None, changed=None, ref_close=None):
    a = {"refs": refs if refs is not None else {}, "events": events if events is not None else {},
         "changed": changed if changed is not None else set()}
    if ref_close is not None:
        a["ref_close"] = ref_close
    return a


def test_not_compared_x_uses_opening_reference():
    """12/04 智邦：日行情漲跌價差寫 0（不比價），實際從開盤競價基準 1720 跌到 1565。"""
    day = [_day("2345", 1565, 0), _day("2330", 100, 0)]
    prof = {"2345": _prof(100), "2330": _prof(100)}
    chg = 1000 * 172000 / 182000 * (1565 / 1720 - 1)
    d = ic.compute(day, {"close": 1000 + chg, "change": chg, "date": D}, prof, USED, None, _aux(refs={"2345": 1720.0, "2330": 100.0}))
    assert d["check"]["status"] == "pass"
    r = {x["code"]: x for x in d["top_weight"]}["2345"]
    assert r["pct"] == pytest.approx((1565 / 1720 - 1) * 100, abs=0.01) and r["points"] < 0
    assert r["check"] == "warn" and any("不比價" in n for n in r["notes"])


def test_ex_dividend_uses_prev_close_and_ex_rights_uses_reference():
    """價格指數除息不調整基值 → 除息前收盤價；除權 → 除權息參考價。"""
    ev = {"3701": {"kind": "息", "prev_close": 66.8, "ref": 66.6}, "2345": {"kind": "權", "prev_close": 1720.0, "ref": 1711.19}}
    day = [_day("3701", 66.6, 0), _day("2345", 1711.19, 0)]
    prof = {"3701": _prof(100), "2345": _prof(100)}
    d = ic.compute(day, {"close": 1000, "change": -1, "date": D}, prof, USED, None, _aux(events=ev))
    r = {x["code"]: x for x in d["top_weight"]}
    assert r["3701"]["prev"] == 66.8 and r["3701"]["pct"] < 0
    assert r["2345"]["prev"] == 1711.19 and r["2345"]["pct"] == 0
    assert d["check"]["events"] == 2 and r["3701"]["check"] == "ok"


def test_no_trade_constituent_kept_at_opening_reference():
    day = [_day("2330", 110, 10), _day("1423", None, 0)]
    prof = {"2330": _prof(100), "1423": _prof(100)}
    d = ic.compute(day, {"close": 1050, "change": 50, "date": D}, prof, USED, None, _aux(refs={"2330": 100.0, "1423": 100.0}))
    r = {x["code"]: x for x in d["top_weight"]}
    assert r["1423"]["points"] == 0 and r["1423"]["weight"] == pytest.approx(50.0)
    assert d["check"]["notrade"] == 1 and d["check"]["excluded"] == 0


def test_changed_trading_method_and_new_listing_are_not_constituents():
    day = [_day("2330", 110, 10), _day("1213", 7, 0), _day("6467", 218, 5), _day("7777", 50, 1)]
    prof = {"2330": _prof(100), "1213": _prof(100), "6467": dict(_prof(100), listed="20261020"),
            "7777": dict(_prof(100), listed="20261115")}
    d = ic.compute(day, {"close": 1000, "change": 1, "date": D}, prof, USED, None, _aux(changed={"1213"}))
    nm = {x["code"]: x["reason"] for x in d["nonmember_list"]}
    assert "全額交割" in nm["1213"] and "7777" in nm and "2027-01" in nm["7777"]
    assert {a[0] for a in d["all"]} == {"2330", "6467"}          # 10/20 上市 → 12/01 起納入


def test_eligible_from_rule():
    assert ic._eligible_from("20261020") == "2026-12-01"
    assert ic._eligible_from("20261130") == "2027-01-01"
    assert ic._eligible_from("20261215") == "2027-02-01"
    assert ic._eligible_from("") is None


def test_fail_withholds_points_and_rankings():
    day = [_day("2330", 110, 10), _day("2317", 99, -1)]
    prof = {"2330": _prof(1000), "2317": _prof(1000)}
    idx = _exact_index(day, prof)
    idx["change"] *= 1.5
    d = ic.compute(day, idx, prof, USED, None, AUX)
    assert d["check"]["status"] == "fail" and d["points_ok"] is False
    assert d["gainers"] == [] and d["losers"] == [] and all(r["points"] is None for r in d["top_weight"])
    assert all(a[4] is None for a in d["all"]) and d["summary"]["up_points"] is None


def test_missing_constituent_market_cap_fails():
    day = [_day("2330", 110, 10), _day("2317", 50, 1, date="2026-12-03")]
    prof = {"2330": _prof(100), "2317": _prof(100)}
    d = ic.compute(day, _exact_index(day[:1], prof), prof, USED, None, AUX)
    assert d["check"]["status"] == "fail" and d["check"]["missing_mcap_pct"] > 0.5


def test_missing_aux_tables_downgrade_to_warn():
    day = [_day("2330", 110, 10)]
    prof = {"2330": _prof(100)}
    d = ic.compute(day, _exact_index(day, prof), prof, USED, None, {"refs": None, "events": None, "changed": None})
    assert d["check"]["status"] == "warn" and len(d["check"]["gaps"]) == 3 and d["points_ok"] is True


def test_reference_table_from_other_day_is_rejected():
    day = [_day(str(1100 + i), 10 + i, 0) for i in range(10)]
    prof = {x["code"]: _prof(100) for x in day}
    rc = {x["code"]: x["close"] + 1 for x in day}                 # 表上的收盤價全部對不上
    d = ic.compute(day, {"close": 1000, "change": 0, "date": D}, prof, USED, None,
                   _aux(refs={x["code"]: 5.0 for x in day}, ref_close=rc))
    assert any("TWT84U" in g for g in d["check"]["gaps"]) and d["top_weight"][0]["pct"] == 0


def test_sign_parsing_is_strict():
    assert ic._sign("<p style= color:green>-</p>") == -1 and ic._sign("<p>+</p>") == 1
    assert ic._sign("<p> </p>") == 0
    assert ic._sign("<p>X</p>") == "X" and ic._sign("x") == "X"
    assert ic._sign("&minus;") == -1 and ic._sign("－") == -1          # HTML 實體與全形減號都算下跌
    assert ic._sign(None) == 0 and ic._sign("++") is None and ic._sign("+-") is None
    assert ic._sign("?") is None
    assert ic._apply_sign(5.0, "X") == (None, "X")
    assert ic._apply_sign(5.0, 0) == (None, None)                 # 價差不是 0 卻沒有方向 → 方向不明
    assert ic._apply_sign(0.0, 0) == (0.0, None)
    assert ic._apply_sign(-5.0, 1) == (None, None)                # 符號衝突
    assert ic._apply_sign(5.0, None) == (None, None)
    assert ic._signed_index(10.0, 1, -0.5) is None                # 方向和百分比矛盾 → 換來源
    assert ic._signed_index(10.0, None, None) is None and ic._signed_index(0.0, None, None) == 0.0


def test_report_json_x_flag_is_not_treated_as_up():
    rj = ic._day_rows_report_json({"stat": "OK", "date": "20261204", "fields": ["證券代號", "證券名稱", "收盤價", "漲跌(+/-)", "漲跌價差"],
                                   "data": [["2345", "智邦", "1,565.00", "<p>X</p>", "0.00"]]})
    assert rj[0]["change"] is None and rj[0]["flag"] == "X"
    d = ic.compute(rj, {"close": 1000, "change": -1, "date": D}, {"2345": _prof(100)}, USED, None, _aux(refs={"2345": 1720.0}))
    assert d["top_weight"][0]["pct"] < 0


def test_twt84u_reference_day_logic():
    rows = [{"Code": "2330", "LastTradingDay": "1151204", "PreviousDayOpeningRefPrice": "2315.00", "PreviousDayPrice": "2260.00",
             "TodayOpeningRefPrice": "2260.00"},
            {"Code": "00400A", "LastTradingDay": "1151204", "PreviousDayOpeningRefPrice": "1"}]
    assert ic._refs_from_twt84u(rows, D) == {"2330": 2315.0}      # 收盤後表已換到下一日 → 讀 PreviousDay
    assert ic._refs_from_twt84u(rows, "2026-12-07") == {"2330": 2260.0}   # 表還在描述 12/07 → 讀 Today
    assert ic._refs_from_twt84u(rows, "2026-12-03") is None       # 表比資料日新兩天以上 → 不用


def test_exright_rows_parse():
    d = {"stat": "OK", "fields": ["資料日期", "股票代號", "股票名稱", "除權息前收盤價", "除權息參考價", "權值+息值", "權/息"],
         "data": [["115年12月04日", "3701", "大眾控", "66.80", "66.60", "0.199892", "息"],
                  ["115年12月03日", "1437", "勤益控", "30.05", "29.42", "0.62", "息"]]}
    out = ic._exright_rows(d, D)
    assert out == {"3701": {"kind": "息", "prev_close": 66.8, "ref": 66.6, "open_ref": None, "rv": 0.199892}}


def test_reports_do_not_go_through_twse_http(monkeypatch):
    """報表 STOCK_DAY_ALL 回 CSV；不能經過 twse_http（它會把主站判定故障並全站切備援 20 分鐘）。"""
    import twse_http

    def boom(*a, **k):
        raise AssertionError("不應經過 twse_http.get")
    monkeypatch.setattr(twse_http, "get", boom)

    class R:
        status_code = 200
        content = ('日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數\n'
                   '"1151204","2330","台積電","1","1","1","1","1","2,260.00","-55.0000","1"\n').encode("utf-8")

        def json(self):
            raise ValueError("not json")
    monkeypatch.setattr(ic.requests, "get", lambda *a, **k: R())
    rows = ic._fetch_day("report")
    assert rows and rows[0]["change"] == -55.0
    assert ic._fetch_index("report") is None                     # 指數報表也不經 twse_http（這裡回 CSV 解析失敗而已）


def test_sources_reject_missing_dates(monkeypatch):
    nodate = [dict(_day("2330", 1, 0), date=None)]
    monkeypatch.setattr(ic, "_fetch_day", lambda k: nodate)
    monkeypatch.setattr(ic, "_fetch_index", lambda k: {"close": 1, "change": 0, "date": None})
    assert ic._sources(D) == ([], None, {})


def test_refresh_does_not_replace_newer_with_older(monkeypatch):
    newer = {"ok": True, "points_ok": True, "date": "2026-12-05", "check": {"status": "pass"}}
    monkeypatch.setattr(ic, "_cache", {"at": 0.0, "data": newer, "ttl": 0})
    day = [_day("2330", 110, 10)]
    prof = {"2330": _prof(100)}
    monkeypatch.setattr(ic, "_sources", lambda e: (day, _exact_index(day, prof), USED))
    monkeypatch.setattr(ic, "_profiles", lambda: (prof, None))
    monkeypatch.setattr(ic, "_fetch_aux", lambda d: AUX)
    out = ic._refresh()
    assert out["date"] == "2026-12-05" and out["stale"] is True


def test_signed_index_rejects_raw_sign_conflict():
    assert ic._signed_index(-5.0, 1, None) is None                # 原值 -5 卻標「+」→ 不可變成 +5
    assert ic._signed_index(-5.0, -1, -0.2) == -5.0
    assert ic._signed_index(5.0, -1, -0.2) == -5.0                # 報表以符號欄＋絕對值表示
    assert ic._signed_index(5.0, 1, 0.0) == 5.0                   # 百分比四捨五入成 0 不算矛盾


def test_event_base_uses_twt48u_ratios_and_checks_reference():
    # 前收 100、現金 2 元、無償配股 10%：除權息參考價 = 98/1.1；指數基準價 = 100/1.1（現金部分算入漲跌）
    ev = {"kind": "權息", "prev_close": 100.0, "ref": round(98 / 1.1, 2), "rv": round(100 - 98 / 1.1, 6)}
    ed = {"cash": 2.0, "stock": 0.1, "sub": 0.0, "sub_px": 0.0}
    p0, why, approx = ic._event_base(ev, ed)
    assert p0 == pytest.approx(100 / 1.1) and why.startswith("除權息：") and not approx
    # 智邦 2345（115/12/04 實際資料）：現金增資 0.01782156 股、認購價 1217，無現金股利 → 基準價＝除權息參考價
    pc, r, R = 1720.0, 0.01782156, 1217.0
    ref = round((pc + R * r) / (1 + r), 2)
    p0, why, approx = ic._event_base({"kind": "權", "prev_close": pc, "ref": ref, "rv": 8.807286},       # TWT49U 權值+息值
                                     {"cash": 0.0, "stock": 0.0, "sub": r, "sub_px": R})
    assert p0 == pytest.approx((pc + R * r) / (1 + r)) and why.startswith("除權：") and not approx
    # 預告表與參考價對不上（即使只差 0.05 元的現金股利）→ 不用，退回參考價並標近似
    p0, why, approx = ic._event_base(ev, {"cash": 1.95, "stock": 0.1, "sub": 0.0, "sub_px": 0.0})
    assert p0 == ev["ref"] and approx
    p0, why, approx = ic._event_base(dict(ev, kind="權"), {"cash": 1.95, "stock": 0.1, "sub": 0.0, "sub_px": 0.0})
    assert approx                                                  # 純除權核對失敗也標近似
    assert ic._event_base({"kind": "息", "prev_close": 50.0, "ref": 49.0}, None)[:2][0] == 50.0
    assert ic._event_base({"kind": "權", "prev_close": None, "ref": 45.0}, None)[0] == 45.0
    assert ic._event_base({"kind": "?", "prev_close": 100.0, "ref": 99.0}, None) == (None, None, False)


def test_exdiv_rows_parse():
    rows = [{"Date": "1151204", "Code": "2345", "Exdividend": "權", "StockDividendRatio": "", "SubscriptionRatio": "0.01782156",
             "SubscriptionPricePerShare": "1217.0000", "CashDividend": "0"},
            {"Date": "1151208", "Code": "00400A", "CashDividend": "0.06"}]
    assert ic._exdiv_rows(rows, D) == {"2345": {"cash": 0.0, "stock": 0.0, "sub": 0.01782156, "sub_px": 1217.0}}
    assert ic._exdiv_rows(None, D) is None
    assert ic._exdiv_rows([{"Date": "1151204", "Code": "1101", "CashDividend": "abc"}], D) == {}     # 讀不懂的欄位整列不用


def test_cash_plus_stock_event_counts_cash_drop_in_points():
    # 只有一檔：前收 100、現金 2、配股 10%，今收 = 除權息參考價（平盤）→ 指數應下跌（現金部分），配股部分不影響
    ref = round(98 / 1.1, 2)
    day = [_day("2330", ref, 0.0)]
    aux = {"refs": {}, "events": {"2330": {"kind": "權息", "prev_close": 100.0, "ref": ref, "rv": round(100 - 98 / 1.1, 6)}}, "changed": set(),
           "exdiv": {"2330": {"cash": 2.0, "stock": 0.1, "sub": 0.0, "sub_px": 0.0}}}
    base = 100 / 1.1
    exp = 1000 * (ref / base - 1)
    d = ic.compute(day, {"close": 1000 + exp, "change": exp, "date": D}, {"2330": _prof(110)}, USED, None, aux)
    r = d["top_weight"][0]
    assert d["check"]["status"] == "pass" and r["points"] == pytest.approx(exp, abs=0.01)
    assert any(n.startswith("除權息：") for n in r["notes"])          # 另有「股數可能尚未反映配股」注意


def test_rights_event_without_twt48u_is_flagged():
    day = [_day("2330", 90.0, 0.0)]
    aux = {"refs": {}, "events": {"2330": {"kind": "權息", "prev_close": 100.0, "ref": 90.0}}, "changed": set(), "exdiv": None}
    d = ic.compute(day, {"close": 1000, "change": 0.0, "date": D}, {"2330": _prof(110)}, USED, None, aux)
    assert d["top_weight"][0]["check"] == "warn"
    assert any("TWT48U" in g for g in d["check"]["gaps"])


def test_constituent_missing_from_day_counts_as_gap():
    day = [_day("2330", 110, 10)]
    prof = {"2330": _prof(100), "2317": _prof(100)}
    aux = {"refs": {"2330": 100.0, "2317": 100.0}, "events": {}, "changed": set()}
    d = ic.compute(day, _exact_index(day, prof), prof, USED, None, aux)
    assert d["check"]["status"] == "fail"                         # 2317 整列沒出現，市值 50% 缺漏
    assert any("2317" == e["code"] for e in d.get("excluded_list") or d.get("nonmember_list") or []) or d["check"]["missing_mcap_pct"] > 40


def test_constituent_missing_without_shares_is_unknown_gap():
    day = [_day("2330", 110, 10), _day("2317", 95, -5)]
    prof = {"2330": _prof(100), "2317": _prof(100), "1101": _prof(None), "1102": _prof(None), "1103": _prof(None), "1104": _prof(None)}
    aux = {"refs": {"2330": 100.0, "2317": 100.0, "1101": 10.0, "1102": 10.0, "1103": 10.0, "1104": 10.0}, "events": {}, "changed": set()}
    d = ic.compute(day, _exact_index(day, {k: prof[k] for k in ("2330", "2317")}), prof, USED, None, aux)
    assert d["check"]["missing_unknown"] == 4 and d["check"]["status"] == "fail" and not d["points_ok"]


def test_twt84u_table_rejected_when_it_disagrees_with_close_minus_change():
    day = [_day(str(1000 + i), 110, 10) for i in range(30)]
    prof = {x["code"]: _prof(100) for x in day}
    aux = {"refs": {x["code"]: 95.0 for x in day}, "events": {}, "changed": set()}       # 讀錯一天的表
    d = ic.compute(day, _exact_index(day, prof), prof, USED, None, aux)
    assert d["check"]["status"] == "warn" and d["warn_reason"] == "gaps"   # 不採用這張表，改用 收盤−漲跌；對帳一致但標資料不全
    assert d["check"]["resid"] == pytest.approx(0, abs=1e-6) and d["points_ok"]
    assert aux.get("refs_rejected") is True


def test_fail_withholds_sum_and_residual_too():
    day = [_day("2330", 110, 10), _day("2317", 95, -5)]
    prof = {"2330": _prof(100), "2317": _prof(100)}
    d = ic.compute(day, {"close": 1500, "change": 500, "date": D}, prof, USED, None, AUX)
    c = d["check"]
    assert c["status"] == "fail" and not d["points_ok"]
    assert c["sum_points"] is None and c["resid"] is None and c["resid_pct"] is None
    assert d["summary"]["up_n"] is None and d["summary"]["up_points"] is None
    assert c["problems"] and c["official_points"] == 500


def test_stamp_orders_trade_date_before_compute_time():
    a = ic._stamp({"date": "2026-12-04", "computed_at": 1796342400 + 86400 * 300})   # 很晚才重算的舊交易日
    b = ic._stamp({"date": "2026-12-07", "computed_at": 1796342400 + 86400 * 3 + 30000})
    c = ic._stamp({"date": "2026-12-04", "computed_at": 1796342400 + 86400 * 301})
    assert a < b and a < c
    import datetime as dt
    dt.datetime.fromtimestamp(b, dt.timezone.utc)                  # 可轉成時間字串，不溢位


def test_changed_stock_missing_everywhere_is_not_unknown_gap():
    day = [_day("2330", 110, 10)]
    prof = {"2330": _prof(100)}
    aux = {"refs": {"2330": 100.0, "1213": 5.0}, "events": {}, "changed": {"1213"}}
    d = ic.compute(day, _exact_index(day, prof), prof, USED, None, aux)
    assert d["check"]["missing_unknown"] == 0
