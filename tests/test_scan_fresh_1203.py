"""2026-12-03 DATA-1203-SCANFRESH（使用者核准 (a)–(f)）：掃描輸入資料「公布後就抓、失敗不覆蓋、新的不被舊的蓋回」。
(a) 掃描用融資融券：上市先用證交所網站版（當天約 21:30 公布），快取 30 分鐘；
(b) 估值：上市先用網站版 BWIBBU_d（收盤後公布），快取 1 小時，單一市場失敗沿用上次的值；
(c) 月營收：期別不倒退；
(d) 季報（獲利品質）：快取 3 小時，子端點失敗沿用上次成功的那一類；
(e) 除權息預告：官方回空清單不覆蓋最後一份成功的預告表；
(f) 月營收歷史：內容更正（筆數不變）也寫入。"""
import time

import pytest

import fundamentals as F


class _R:
    def __init__(self, j, status=200):
        self._j, self.status_code = j, status

    def json(self):
        return self._j


@pytest.fixture(autouse=True)
def _clean_cache():
    keys = ("margin_short_map", "margin_short_map_otc3", "valuation_map", "profitability_quality_map",
            "profitability_quality_fetch_ok", "profitability_quality_map_otc", "profitability_quality_otc_fetch_ok",
            "pq_parts_L", "pq_parts_O", "monthly_revenue", "margin_short_map_disp")
    for k in keys:
        F._cache.pop(k, None)
    yield
    for k in keys:
        F._cache.pop(k, None)


# ───────── 證交所網站版 ─────────
def _patch_twse_http(monkeypatch, by_date):
    import twse_http
    seen = []

    def fake(url, **k):
        d = url.split("date=")[1][:8]
        seen.append(d)
        return _R(by_date.get(d, {"stat": "很抱歉，沒有符合條件的資料"}))
    monkeypatch.setattr(twse_http, "get", fake)
    monkeypatch.setattr(F, "_twse_web_days", lambda n=2: ["20261203", "20261202"])
    return seen


def _margin_payload(d, rows):
    return {"stat": "OK", "date": d, "tables": [
        {"title": "信用交易統計", "fields": ["項目", "買進"], "data": [["融資(交易單位)", "1"]]},
        {"title": "融資融券彙總", "fields": F._TWSE_WEB_MARGIN_FIELDS, "data": rows}]}


def test_web_margin_today_then_previous_weekday(monkeypatch):
    row = ["2330", "台積電", "1", "2", "0", "1,000", "1,100", "50,000", "0", "5", "0", "200", "260", "50,000", "0", " "]
    seen = _patch_twse_http(monkeypatch, {"20261202": _margin_payload("20261202", [row])})
    m = F._fetch_twse_margin_short_web()
    assert seen == ["20261203", "20261202"]                 # 今天還沒公布 → 上一個平日
    assert m["2330"] == {"short_balance": 260.0, "short_balance_chg": 60.0, "short_utilization_pct": 0.52,
                         "margin_balance": 1100.0, "margin_quota": 50000.0, "offsetting": None, "source": "twse_web"}


def test_web_zero_is_blank_like_openapi(monkeypatch):
    """OpenAPI 把 0 一律留空；網站版的 0 也當空值，換來源時評分輸入一模一樣。"""
    row = ["0050", "元大台灣50", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "3", "100", "0", " "]
    _patch_twse_http(monkeypatch, {"20261203": _margin_payload("20261203", [row])})
    m = F._fetch_twse_margin_short_web()["0050"]
    assert m["margin_balance"] is None and m["short_balance_chg"] is None and m["short_balance"] == 3.0
    assert F._fz("0.00") is None and F._fz("-") is None and F._fz("1,234") == 1234.0


def test_web_rejects_wrong_date_or_fields(monkeypatch):
    row = ["2330"] + ["1"] * 15
    _patch_twse_http(monkeypatch, {"20261203": _margin_payload("20261130", [row])})          # 回應日期不符
    assert F._fetch_twse_margin_short_web() == {}
    bad = _margin_payload("20261203", [row])
    bad["tables"][1]["fields"] = ["代號", "名稱"]                                              # 欄位變了
    _patch_twse_http(monkeypatch, {"20261203": bad})
    assert F._fetch_twse_margin_short_web() == {}


def test_scan_margin_prefers_web_and_short_ttl(monkeypatch):
    monkeypatch.setattr(F, "_fetch_twse_margin_short_web", lambda: {"2330": {"short_balance": 1.0, "source": "twse_web"}})
    monkeypatch.setattr(F, "_fetch_twse_margin_short", lambda: (_ for _ in ()).throw(AssertionError("不該打 OpenAPI")))
    monkeypatch.setattr(F, "_fetch_tpex_margin_short", lambda tries=1: {"6488": {"short_balance": 2.0, "source": "tpex_openapi"}})
    m = F.fetch_margin_short_map()
    assert set(m) == {"2330", "6488"}
    ck = next(k for k in ("margin_short_map", "margin_short_map_otc3") if k in F._cache)
    assert F._TTL_OVERRIDE[ck] == 1800 and time.time() - F._cache[ck]["ts"] < 5


def test_scan_margin_falls_back_to_openapi(monkeypatch):
    monkeypatch.setattr(F, "_fetch_twse_margin_short_web", lambda: {})
    monkeypatch.setattr(F, "_fetch_twse_margin_short", lambda: {"2330": {"source": "twse_openapi"}})
    monkeypatch.setattr(F, "_fetch_tpex_margin_short", lambda tries=1: {"6488": {"source": "tpex_openapi"}})
    assert set(F.fetch_margin_short_map()) == {"2330", "6488"}


def test_short_availability_accepts_web_source():
    from scanner import TWScanEngine as MarketScanner
    m = {"2330": {"source": "twse_web", "short_utilization_pct": 10.0}}
    assert MarketScanner._short_availability({"ticker": "2330.TW", "code": "2330"}, m) == "ok"
    assert MarketScanner._short_availability({"ticker": "2317.TW", "code": "2317"}, m) == "not_marginable"
    assert MarketScanner._short_availability({"ticker": "6488.TWO", "code": "6488"}, m) == "unknown"


# ───────── (b) 估值 ─────────
def test_valuation_prefers_web(monkeypatch):
    monkeypatch.setattr(F, "_fetch_twse_valuation_web", lambda: {"2330": {"pe": 20.0, "source": "twse_web"}})
    monkeypatch.setattr(F, "_fetch_twse_valuation", lambda: (_ for _ in ()).throw(AssertionError("不該打 OpenAPI")))
    monkeypatch.setattr(F, "_fetch_tpex_valuation", lambda: {"6488": {"pe": 9.0, "source": "tpex_openapi"}})
    v = F.fetch_valuation_map()
    assert v["2330"]["pe"] == 20.0 and v["6488"]["pe"] == 9.0
    assert F._TTL_OVERRIDE["valuation_map"] == 3600


def test_valuation_one_market_fails_keeps_old_and_retries(monkeypatch):
    F._cache["valuation_map"] = {"data": {"2330": {"pe": 1.0, "source": "twse_openapi"},
                                          "6488": {"pe": 8.0, "source": "tpex_openapi"}}, "ts": 0}
    monkeypatch.setattr(F, "_fetch_twse_valuation_web", lambda: {"2330": {"pe": 20.0, "source": "twse_web"}})
    monkeypatch.setattr(F, "_fetch_tpex_valuation", lambda: {})
    v = F.fetch_valuation_map()
    assert v["2330"]["pe"] == 20.0 and v["6488"]["pe"] == 8.0            # 上櫃沿用上次
    assert time.time() - F._cache["valuation_map"]["ts"] > 3600 - 130     # 2 分鐘後重試


def test_valuation_all_fail_no_old_not_cached(monkeypatch):
    monkeypatch.setattr(F, "_fetch_twse_valuation_web", lambda: {})
    monkeypatch.setattr(F, "_fetch_twse_valuation", lambda: {})
    monkeypatch.setattr(F, "_fetch_tpex_valuation", lambda: {})
    assert F.fetch_valuation_map() == {} and "valuation_map" not in F._cache


# ───────── (c) 月營收期別不倒退 ─────────
def _rev(period, yoy, src):
    return {"period": period, "yoy_pct": yoy, "mom_pct": 1.0, "source": src, "name": "x", "sector_name": ""}


def test_monthly_revenue_never_goes_backwards(monkeypatch):
    class _D(F._dt):
        @classmethod
        def now(cls, tz=None):
            return F._dt(2026, 12, 20, 2, 0, tzinfo=tz)       # 台北 12/20：已過 15 日，不再向 MOPS 補
    monkeypatch.setattr(F, "_dt", _D)
    F._cache["monthly_revenue"] = {"data": {"2330": _rev("11511", 30.0, "mops_sii"),
                                            "2317": _rev("11510", 5.0, "twse_openapi")}, "ts": 0}
    monkeypatch.setattr(F, "_fetch_twse_monthly_revenue", lambda: {"2330": _rev("11510", 10.0, "twse_openapi"),
                                                                     "2317": _rev("11510", 6.0, "twse_openapi")})
    monkeypatch.setattr(F, "_fetch_tpex_monthly_revenue", lambda: {"6488": _rev("11511", 1.0, "tpex_openapi")})
    monkeypatch.setattr(F, "_fetch_mops_period", lambda p: {})
    m = F.fetch_monthly_revenue_map(force=True)
    assert m["2330"]["period"] == "11511" and m["2330"]["yoy_pct"] == 30.0     # 新一期不被舊一期蓋回
    assert m["2317"]["yoy_pct"] == 6.0                                          # 同一期以新抓的為準（更正）
    assert F._period_int("") == -1 and F._period_int("11511") > F._period_int("11412")


# ───────── (d) 季報（獲利品質） ─────────
def _pq_fns(monkeypatch, results):
    names = ("ci", "ins", "bd", "fh", "basi")
    for n in names:
        fn = (lambda n=n: (lambda market="L": results.get(n, {})))()
        fn.__name__ = f"_fetch_twse_income_statement_{n}"
        monkeypatch.setattr(F, fn.__name__, fn)


def test_quality_part_failure_uses_old_part_and_retries(monkeypatch):
    _pq_fns(monkeypatch, {"ci": {"2330": {"period": "115Q3"}}, "fh": {"2881": {"period": "115Q3"}}})
    m1 = F.fetch_profitability_quality_map()
    assert set(m1) == {"2330", "2881"}
    F._cache["profitability_quality_map"]["ts"] = 0                       # 過期
    _pq_fns(monkeypatch, {"ci": {"2330": {"period": "115Q3", "n": 2}}})   # 金控這次失敗
    m2 = F.fetch_profitability_quality_map()
    assert m2["2330"]["n"] == 2 and m2["2881"] == {"period": "115Q3"}    # 金控沿用上次
    assert F.profitability_quality_fetch_ok() is True
    assert time.time() - F._cache["profitability_quality_map"]["ts"] > 3 * 3600 - 130


def test_quality_all_fail_cached_briefly_no_refetch_per_stock(monkeypatch):
    calls = []
    for n in ("ci", "ins", "bd", "fh", "basi"):
        fn = (lambda n=n: (lambda market="L": calls.append(n) or {}))()
        fn.__name__ = f"_fetch_twse_income_statement_{n}"
        monkeypatch.setattr(F, fn.__name__, fn)
    assert F.fetch_profitability_quality_map() == {}
    assert F.fetch_profitability_quality_map() == {}                      # 第二次命中 2 分鐘短暫快取
    assert len(calls) == 5 and F.profitability_quality_fetch_ok() is False


def test_quality_otc_part_failure_uses_old(monkeypatch):
    _pq_fns(monkeypatch, {n: {f"9{i}": {"source": "twse_openapi_" + n}} for i, n in enumerate(("ci", "ins", "bd", "fh", "basi"))})
    F.fetch_profitability_quality_map_otc()
    assert F.profitability_quality_otc_fetch_ok() is True
    F._cache["profitability_quality_map_otc"]["ts"] = 0
    _pq_fns(monkeypatch, {"ci": {"90": {"source": "twse_openapi_ci", "n": 2}}})
    m = F.fetch_profitability_quality_map_otc()
    assert m["90"]["n"] == 2 and set(m) == {"90", "91", "92", "93", "94"}
    assert m["91"]["source"] == "tpex_openapi_ins"
    assert F.profitability_quality_otc_fetch_ok() is True                 # 五類都有資料（含沿用）


def test_scanner_prefetches_listed_quality_before_flag():
    src = open("scanner.py", encoding="utf-8").read()
    i = src.index("_pq_map_fn()")
    assert i < src.index("_quality_ok = profitability_quality_fetch_ok()")


# ───────── (e) 除權息預告 ─────────
def test_exdiv_empty_list_does_not_overwrite_last_good(monkeypatch):
    import calendar_events as ce
    saved = []
    monkeypatch.setattr(ce, "_save_last_good", lambda m, rows, today: saved.append((m, rows)))
    monkeypatch.setattr(ce, "_fetch_ex", lambda url, m, *a: ([], None) if m == "上市" else
                        ([{"date": "2099-01-01", "code": "6488"}], None))
    ce._cache.clear()
    ce.get_ex_dividend()
    assert saved == [("上櫃", [{"date": "2099-01-01", "code": "6488"}])]   # 上市空表沒存


# ───────── (f) 月營收歷史更正 ─────────
def test_revenue_history_writes_corrections(monkeypatch):
    import fund_score
    from state_store import store
    meta, writes = {}, []
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: meta.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v))
    monkeypatch.setattr(store, "upsert_monthly_revenue_history", lambda rows: writes.append(len(rows)))
    rm = {"2330": {"period": "11510", "yoy_pct": 10.0, "mom_pct": 1.0, "source": "twse_openapi"},
          "2317": {"period": "11510", "yoy_pct": 5.0, "mom_pct": 2.0, "source": "twse_openapi"}}
    fund_score._persist_current_period(rm)
    fund_score._persist_current_period(rm)                                # 沒變 → 不重寫
    assert writes == [2]
    rm["2330"]["yoy_pct"] = 12.5                                          # 公司更正，筆數不變
    fund_score._persist_current_period(rm)
    assert writes == [2, 2] and meta["rev_hist_n_2026-10"] == 2
    rm["2330"]["source"] = "mops_sii"                                     # 只換來源 → 不重寫
    fund_score._persist_current_period(rm)
    assert writes == [2, 2]
