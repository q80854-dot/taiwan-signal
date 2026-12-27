"""2026-12-01 www.twse.com.tw 從 Render 持續逾時／回非 JSON 的備援。

- 上市處置／注意名單：主來源失敗 → 證交所 OpenAPI 同名單 ∪ 5 天內上一份（只會多排除、不會少排除）；
  備援結果不寫回「上一份成功結果」。
- 三大法人 T86：連線失敗 → FinMind 同日全市場資料（只取上市、同日期、股換算成張、外資或投信缺列整檔不放）；
  失敗後 20 分鐘內不再打 www.twse.com.tw；T86 明確回「無資料」時不改問 FinMind。
"""
import pytest
import requests

import data_fetcher as df
import stock_universe as su


class _Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        if isinstance(self._p, Exception):
            raise self._p
        return self._p


# ───────── 處置／注意名單 ─────────

@pytest.fixture(autouse=True)
def _each_failure_is_own_incident(monkeypatch):
    """12/05：通知門檻改為「6 小時內 ≥2 次失敗事件」，同一輪連續失敗算 1 次。這裡的測試是在模擬「跨多輪持續失敗」，
    瞬間連續呼叫 record() 會被併成 1 次事件，所以讓每次失敗各算一次事件。"""
    import source_health as _sh
    monkeypatch.setattr(_sh, "_INCIDENT_GAP_SEC", -1)

def _watch_env(monkeypatch, www_ok, openapi, prev):
    saved = {}
    calls = []

    def fake_get(url, **k):
        calls.append(url)
        if "www.twse.com.tw" in url or "wwwc.twse.com.tw" in url:     # 主機與備用主機
            if not www_ok:
                raise requests.exceptions.ReadTimeout("read timeout")
            return _Resp({"stat": "OK", "fields": ["編號", "證券代號"], "data": [["1", "1111"]]})
        if "openapi.twse.com.tw" in url:
            key = "punish" if "punish" in url else "notice"
            v = openapi.get(key)
            if isinstance(v, Exception):
                raise v
            return _Resp(v)
        raise AssertionError(url)

    monkeypatch.setattr(su.requests, "get", fake_get)
    monkeypatch.setattr(su, "_blk_save", lambda label, codes: saved.__setitem__(label, set(codes)))
    monkeypatch.setattr(su, "_blk_load", lambda label, max_age_sec=0: set(prev.get(label, set())))
    import market_extras
    monkeypatch.setattr(market_extras, "hard_exclude_codes", lambda: set())
    monkeypatch.setattr(market_extras, "otc_watch_codes", lambda: set())
    return saved, calls


def test_watch_lists_use_openapi_union_previous_when_www_down(monkeypatch):
    openapi = {"punish": [{"Code": "3443", "Name": "創意"}, {"Code": "3532", "Name": "台勝科"}],
               "notice": [{"Number": "0", "Code": "", "Name": "", "Date": ""}]}       # OpenAPI 無資料時的占位列
    saved, calls = _watch_env(monkeypatch, False, openapi, {"處置": {"6456"}, "注意": {"2330"}})
    codes = su._fetch_disposal_and_attention_codes()
    assert codes == {"3443", "3532", "6456", "2330"}                   # 聯集：不因換來源而少排除
    assert saved == {}                                                 # 備援結果不寫回上一份成功結果
    assert any("openapi.twse.com.tw/v1/announcement/punish" in u for u in calls)


def test_watch_lists_keep_previous_when_both_sources_fail(monkeypatch):
    openapi = {"punish": requests.exceptions.ConnectionError("x"), "notice": _Resp([]).json()}
    openapi["notice"] = [{"Foo": 1}]                                   # 欄位異常 → 視為失敗，不當成「沒有名單」
    saved, _ = _watch_env(monkeypatch, False, openapi, {"處置": {"6456"}, "注意": set()})
    assert su._fetch_disposal_and_attention_codes() == {"6456"}


def test_watch_lists_primary_ok_does_not_call_openapi(monkeypatch):
    saved, calls = _watch_env(monkeypatch, True, {}, {})
    assert su._fetch_disposal_and_attention_codes() == {"1111"}
    assert saved == {"處置": {"1111"}, "注意": {"1111"}}
    assert not any("openapi" in u for u in calls)


# ───────── 三大法人 T86 → FinMind ─────────
# FinMind 2026-11-30 實際回應節錄（單位：股）
_FM_ROWS = [
    {"date": "2026-11-30", "stock_id": "2330", "buy": 481224, "name": "Dealer_Hedging", "sell": 347849},
    {"date": "2026-11-30", "stock_id": "2330", "buy": 218000, "name": "Dealer_self", "sell": 206100},
    {"date": "2026-11-30", "stock_id": "2330", "buy": 0, "name": "Foreign_Dealer_Self", "sell": 0},
    {"date": "2026-11-30", "stock_id": "2330", "buy": 54092583, "name": "Foreign_Investor", "sell": 50428800},
    {"date": "2026-11-30", "stock_id": "2330", "buy": 1749067, "name": "Investment_Trust", "sell": 456394},
    {"date": "2026-11-30", "stock_id": "6488", "buy": 900000, "name": "Foreign_Investor", "sell": 0},      # 上櫃：不納入
    {"date": "2026-11-30", "stock_id": "6488", "buy": 0, "name": "Investment_Trust", "sell": 0},
    {"date": "2026-11-30", "stock_id": "2317", "buy": 5000000, "name": "Foreign_Investor", "sell": 1000000},  # 缺投信列
    {"date": "2026-11-27", "stock_id": "2454", "buy": 9000000, "name": "Foreign_Investor", "sell": 0},    # 日期不符
    {"date": "2026-11-27", "stock_id": "2454", "buy": 0, "name": "Investment_Trust", "sell": 0},
]
_UNIV = {"stocks": [{"code": "2330", "name": "台積電", "market": "TSE"}, {"code": "2317", "name": "鴻海", "market": "TSE"},
                    {"code": "2454", "name": "聯發科", "market": "TSE"}, {"code": "6488", "name": "環球晶", "market": "OTC"}]}


def _inst_env(monkeypatch, t86):
    import finmind_data as fd
    hits = {"www": 0, "fm": 0, "hosts": []}

    def fake_get(url, **k):
        hits["www"] += 1
        hits["hosts"].append("wwwc" if "wwwc.twse.com.tw" in url else "www")
        if t86 == "timeout":
            raise requests.exceptions.ReadTimeout("read timeout=40")
        if t86 == "nonjson":
            return _Resp(ValueError("Expecting value: line 1 column 1 (char 0)"))
        return _Resp({"stat": "很抱歉，沒有符合條件的資料!"})

    def fake_fm(ds, data_id=None, start=None, end=None, **k):
        hits["fm"] += 1
        assert ds == "TaiwanStockInstitutionalInvestorsBuySell" and data_id is None and start == end
        return {"rows": [r for r in _FM_ROWS if r["date"] == start] or [], "ok": True, "stale": False, "error": None}

    monkeypatch.setattr(df.requests, "get", fake_get)
    monkeypatch.setattr(fd, "fm_get", fake_fm)
    monkeypatch.setattr(su, "_get_raw_universe", lambda force_refresh=False: _UNIV)
    return hits


def test_t86_timeout_falls_back_to_finmind_same_day(monkeypatch):
    hits = _inst_env(monkeypatch, "timeout")
    res, st, src = df._inst_day("20261130")
    assert (st, src) == ("ok", "finmind")
    assert set(res) == {"2330"}                                          # 上櫃不納入、缺投信不補 0、別日不混入
    r = res["2330"]
    assert r["foreign_net"] == 3664 and r["trust_net"] == 1293           # (54092583−50428800)/1000、(1749067−456394)/1000
    # 所有身分別加總後才換算成張（=T86 三大法人買賣超股數）：3663783+1292673+133375+11900+0＝5101731 股
    assert r["total_net"] == 5102
    assert r["name"] == "台積電" and r["signal"] == "strong_buy"
    assert df._twse_www_down()                                           # 進入冷卻
    # 第一次：www 失敗 → 備用主機 wwwc 失敗 → 重試一次（主機冷卻中先打 wwwc，wwwc 失敗再試 www）＝4 次
    # （12/08 改：冷卻中 wwwc 也失敗時仍要再試 www，見 twse_http.get_both）
    assert hits["www"] == 4 and hits["hosts"] == ["www", "wwwc", "wwwc", "www"]
    df._inst_day("20261130")
    assert hits["hosts"][4:] == ["wwwc", "www", "wwwc", "www"]          # 冷卻中一律先試備用主機


def test_t86_nonjson_also_triggers_fallback(monkeypatch):
    _inst_env(monkeypatch, "nonjson")
    res, st, src = df._inst_day("20261130")
    assert st == "ok" and src == "finmind" and "2330" in res


def test_t86_explicit_empty_does_not_use_finmind(monkeypatch):
    hits = _inst_env(monkeypatch, "empty")
    res, st, src = df._inst_day("20261130")
    assert (res, st, src) == ({}, "empty", "twse_t86") and hits["fm"] == 0


def test_finmind_failure_is_error_not_zero(monkeypatch):
    import finmind_data as fd
    _inst_env(monkeypatch, "timeout")
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"rows": [], "ok": False, "error": "HTTP 402"})
    res, st, src = df._inst_day("20261130")
    assert (res, st) == ({}, "error")


def test_fetch_institutional_flow_records_source(monkeypatch):
    _inst_env(monkeypatch, "timeout")
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_cache_set", lambda k, v, *extra: v)       # 12/06：_cache_set 可帶附帶資訊
    df._inst_fail_until.clear()
    monkeypatch.setattr(df, "_inst_try", lambda ds: ({}, "error"))       # 今天、前幾天 T86 都連不上
    out = df.fetch_institutional_flow("20261130")
    assert "2330" in out and df.inst_status()["source"] == "finmind" and df.inst_status()["date"] == "20261130"


def test_inst_crosscheck_compares_t86_day(monkeypatch):
    _inst_env(monkeypatch, "timeout")

    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args):
            class R:
                def fetchall(_s):   # 模擬正式環境 Postgres RealDictCursor：列是 dict
                    return [{"code": "2330", "foreign_net": 3664, "trust_net": 1293, "total_net": 5102},
                            {"code": "2317", "foreign_net": 4000, "trust_net": 0, "total_net": 4000}]
            return R()

    class _Store:
        meta = {}
        def get_inst_dates(self, limit=10): return ["2026-11-30"]
        def get_meta(self, k, d=None): return self.meta.get(k, d)
        def set_meta(self, k, v): self.meta[k] = v
        def _conn(self): return _Conn()

    st = _Store()
    out = df.inst_crosscheck(st)
    assert out["ok"] and out["n_common"] == 1 and out["foreign_match"] == 1 and out["trust_match"] == 1
    assert out["total_match"] == 1 and out["only_t86"] == 1 and st.meta["inst_crosscheck"] is out
    assert df.inst_crosscheck(st) is None                                # 每個程序只跑一次


# ───────── 融資餘額 MI_MARGN → FinMind ─────────
def _margin_env(monkeypatch, rows, fm_ok=True):
    import finmind_data as fd
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.ReadTimeout("t")))
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_cache_set", lambda k, v: v)
    monkeypatch.setattr(fd, "fm_get", lambda ds, d=None, a=None, b=None, **k: {
        "ok": fm_ok, "rows": [r for r in rows if r["date"] == a], "error": None if fm_ok else "HTTP 402"})


def test_margin_falls_back_to_finmind_in_thousands(monkeypatch):
    from datetime import datetime, timedelta, timezone
    d = datetime.strptime(df.recent_open_days(1)[0], "%Y%m%d")          # 12/27：最近一個交易日（休市日不問）
    iso = d.strftime("%Y-%m-%d")
    _margin_env(monkeypatch, [   # FinMind 2026-11-30 實際值（元）
        {"date": iso, "name": "MarginPurchaseMoney", "TodayBalance": 431064581000, "YesBalance": 430171978000},
        {"date": iso, "name": "MarginPurchase", "TodayBalance": 8711811, "YesBalance": 8724916}])
    out = df.fetch_margin_change()
    assert out["source"] == "finmind" and out["balance"] == 431064581 and out["date"] == d.strftime("%Y%m%d")
    assert out["chg_pct"] == round((431064581 - 430171978) / 430171978 * 100, 2)
    assert df._twse_www_down()


def test_margin_finmind_failure_stays_failed(monkeypatch):
    _margin_env(monkeypatch, [], fm_ok=False)
    out = df.fetch_margin_change()
    assert out.get("source") != "finmind" and out.get("chg_pct") is None


# ───────── 外資持股比率 MI_QFIIS → FinMind（僅顯示用） ─────────
def test_foreign_holding_falls_back_to_finmind(monkeypatch):
    import company_info as ci
    import finmind_data as fd
    monkeypatch.setattr(ci.requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.ReadTimeout("t")))
    seen = []

    def fake_fm(ds, d=None, a=None, b=None, **k):
        seen.append(a)
        rows = [{"date": a, "stock_id": "2330", "ForeignInvestmentSharesRatio": 67.56,
                 "ForeignInvestmentUpperLimitRatio": 100.0, "ForeignInvestmentShares": 17520674437},
                {"date": a, "stock_id": "00631L", "ForeignInvestmentSharesRatio": 1.0}] if len(seen) >= 2 else []
        return {"ok": True, "rows": rows}
    monkeypatch.setattr(fd, "fm_get", fake_fm)
    m = ci._build_foreign_holding_map()
    assert set(m) == {"2330"} and m["2330"]["ratio"] == 67.56 and m["2330"]["source"] == "finmind"
    assert m["2330"]["date"] == seen[-1].replace("-", "")          # 用的是 FinMind 真正有資料的那一天


def test_foreign_holding_finmind_error_returns_empty(monkeypatch):
    import company_info as ci
    import finmind_data as fd
    monkeypatch.setattr(ci.requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.ReadTimeout("t")))
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": False, "rows": [], "error": "HTTP 402"})
    assert ci._build_foreign_holding_map() == {}



# ───────── 證交所備用主機 wwwc.twse.com.tw（twse_http） ─────────
import twse_http


def test_alt_url_mapping():
    assert twse_http.alt_url("https://www.twse.com.tw/fund/T86?response=json&date=20261130&selectType=ALLBUT0999") == \
        "https://wwwc.twse.com.tw/rwd/zh/fund/T86?response=json&date=20261130&selectType=ALLBUT0999"   # 舊 /fund/ 在 wwwc 會轉址
    assert twse_http.alt_url("https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json&date=20261130&selectType=ALL") == \
        "https://wwwc.twse.com.tw/exchangeReport/MI_MARGN?response=json&date=20261130&selectType=ALL"
    assert twse_http.alt_url("https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?response=json") == \
        "https://wwwc.twse.com.tw/rwd/zh/fund/MI_QFIIS?response=json"
    assert twse_http.alt_url("https://openapi.twse.com.tw/v1/announcement/punish") is None
    assert twse_http.alt_url("https://mis.twse.com.tw/stock/api/getStockInfo.jsp") is None


def _t86_payload():
    row = ["2330", "台積電"] + ["0"] * 2 + ["3,663,783"] + ["0"] * 5 + ["1,292,673"] + ["0"] * 7 + ["5,101,731"]
    return {"stat": "OK", "date": "20261130", "data": [row]}


def test_t86_uses_wwwc_when_www_times_out(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        if "//www.twse.com.tw" in url:
            raise requests.exceptions.ReadTimeout("read timeout=40")
        return _Resp(_t86_payload())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st, src = df._inst_day("20261130")
    assert (st, src) == ("ok", "twse_t86")                              # 仍是證交所 T86，不必動用 FinMind
    assert res["2330"]["foreign_net"] == 3664 and res["2330"]["trust_net"] == 1293 and res["2330"]["total_net"] == 5102
    assert seen[1].startswith("https://wwwc.twse.com.tw/rwd/zh/fund/T86?")
    df._inst_day("20261130")
    assert all("wwwc" in u for u in seen[2:])                            # 冷卻中直接走備用主機


def test_non_json_from_www_also_switches(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        if "//www.twse.com.tw" in url:
            return _Resp(ValueError("Expecting value"))                  # 防爬蟲頁、不是 JSON
        return _Resp(_t86_payload())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st, src = df._inst_day("20261130")
    assert st == "ok" and "2330" in res and len(seen) == 2


def test_stat_not_ok_does_not_switch_host(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _Resp({"stat": "很抱歉，沒有符合條件的資料!"})           # 主機正常、該日尚無資料
    monkeypatch.setattr(df.requests, "get", fake_get)
    assert twse_http.get("https://www.twse.com.tw/fund/T86?response=json").json()["stat"] != "OK"
    assert len(seen) == 1 and not twse_http.www_down()


def test_watch_lists_use_wwwc_before_openapi(monkeypatch):
    calls = []

    def fake_get(url, **k):
        calls.append(url)
        if "//www.twse.com.tw" in url:
            raise requests.exceptions.ReadTimeout("t")
        if "wwwc.twse.com.tw" in url:
            return _Resp({"stat": "OK", "fields": ["編號", "證券代號"], "data": [["1", "3443"]]})
        raise AssertionError(url)
    saved = {}
    monkeypatch.setattr(su.requests, "get", fake_get)
    monkeypatch.setattr(su, "_blk_save", lambda label, codes: saved.__setitem__(label, set(codes)))
    import market_extras
    monkeypatch.setattr(market_extras, "hard_exclude_codes", lambda: set())
    monkeypatch.setattr(market_extras, "otc_watch_codes", lambda: set())
    assert su._fetch_disposal_and_attention_codes() == {"3443"}
    assert saved == {"處置": {"3443"}, "注意": {"3443"}}                 # 備用主機是證交所正式來源，照常存成上一份
    assert not any("openapi" in u for u in calls)


def test_probe_records_result_without_touching_cooldown(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        if "punish" in url:
            return _Resp({"stat": "OK", "data": [["1"], ["2"]]})
        return _Resp({"stat": "很抱歉，沒有符合條件的資料!"})           # 當天尚未公布：連線成功，照實記 stat
    monkeypatch.setattr(twse_http.requests, "get", fake_get)
    out = twse_http.probe()
    assert out["ok"] and all(u.startswith("https://wwwc.twse.com.tw/") for u in seen)
    assert seen[1].startswith("https://wwwc.twse.com.tw/rwd/zh/fund/BFI82U?")
    assert out["items"][0]["rows"] == 2 and out["items"][1]["stat"].startswith("很抱歉")
    assert not twse_http.www_down() and twse_http.status()["last_probe"]["ok"]


def test_probe_failure_is_reported(monkeypatch):
    monkeypatch.setattr(twse_http.requests, "get",
                        lambda url, **k: (_ for _ in ()).throw(requests.exceptions.ConnectionError("refused")))
    out = twse_http.probe()
    assert not out["ok"] and all("ConnectionError" in i["err"] for i in out["items"])


def test_health_backup_host_down_alone_is_warn_not_fail(monkeypatch):
    import source_health as sh
    monkeypatch.setattr(sh, "_hosts", {})
    monkeypatch.setattr(sh, "_closed_day", lambda now=None: False)     # 交易日口徑（休市日只在畫面註記，見 test_closed_days_1227）
    for _ in range(5):
        sh.record("https://wwwc.twse.com.tw/announcement/punish", False, 100, err="ConnectionError")
        sh.record("https://www.twse.com.tw/announcement/punish", True, 100, code=200)
    level, msg = sh.summary()
    assert level == "warn" and "備用主機" in msg
    for _ in range(5):
        sh.record("https://www.twse.com.tw/announcement/punish", False, 100, err="ReadTimeout")
    level, msg = sh.summary()
    assert level == "fail" and "證交所 TWSE" in msg                       # 主站壞了照舊紅燈


# ───────── 上市日行情：OpenAPI 落後時改用證交所報表（CSV）；全市場清單單一航班 ─────────
_SDA_CSV = ("日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數\n"
            '"1151201","2330","台積電","40249937","92405821913","2270.00","2335.00","2270.00","2280.00","0.0000","104751"\n'
            '"1151201","2317","鴻海","35458636","8033531602","226.00","228.50","224.00","226.50","-1.0000","27124"\n'
            '"1151201","1101","台泥","0","0","--","--","--","--","0.0000","0"\n')


def test_parse_stock_day_all_csv():
    st = {s["code"]: s for s in su._parse_stock_day_all_csv(_SDA_CSV)}
    assert set(st) == {"2330", "2317"}                                  # 沒有收盤價的不收
    assert st["2317"]["change"] == -1.0 and st["2317"]["change_pct"] == round(-1 / 227.5 * 100, 2)
    assert st["2330"]["quote_date"] == "2026-12-01" and st["2330"]["volume_lots"] == 40250
    assert su._parse_stock_day_all_csv("代號,名稱\n1,2\n") == []           # 表頭不符 → 空（不顯示錯誤資料）


class _CsvResp:
    status_code = 200
    def __init__(self, text): self.content = text.encode("utf-8")
    def json(self): raise ValueError("not json")


def test_openapi_stale_switches_to_newer_report(monkeypatch):
    monkeypatch.setattr(su, "_twse_list_openapi", lambda: [{"code": "2330", "quote_date": "2026-11-30"}])
    monkeypatch.setattr(su, "_expected_latest_date", lambda now=None: "2026-12-01")
    monkeypatch.setattr(twse_http, "get", lambda url, **k: _CsvResp(_SDA_CSV))
    out = su._fetch_twse_list()
    assert out and out[0]["quote_date"] == "2026-12-01" and len(out) == 2


def test_openapi_current_does_not_call_report(monkeypatch):
    monkeypatch.setattr(su, "_twse_list_openapi", lambda: [{"code": "2330", "quote_date": "2026-12-01"}])
    monkeypatch.setattr(su, "_expected_latest_date", lambda now=None: "2026-12-01")
    monkeypatch.setattr(su, "_twse_list_from_report", lambda: (_ for _ in ()).throw(AssertionError("不該呼叫")))
    assert su._fetch_twse_list()[0]["quote_date"] == "2026-12-01"


def test_report_not_newer_keeps_openapi(monkeypatch):
    monkeypatch.setattr(su, "_twse_list_openapi", lambda: [{"code": "2330", "quote_date": "2026-11-30"}])
    monkeypatch.setattr(su, "_expected_latest_date", lambda now=None: "2026-12-01")
    monkeypatch.setattr(su, "_twse_list_from_report", lambda: [{"code": "2330", "quote_date": "2026-11-30"}])
    assert su._fetch_twse_list() == [{"code": "2330", "quote_date": "2026-11-30"}]


def test_raw_universe_download_is_single_flight(monkeypatch):
    import threading
    import time as _t
    calls = []

    def slow_download():
        calls.append(1)
        _t.sleep(0.2)
        payload = {"stocks": [], "fetched_at": _t.time()}
        su._raw_mem_cache = payload
        return payload
    monkeypatch.setattr(su, "_download_raw_universe", slow_download)
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    ts = [threading.Thread(target=su._download_raw_universe_once) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1                                               # 8 個執行緒只下載 1 次
