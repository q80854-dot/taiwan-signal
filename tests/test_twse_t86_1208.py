"""2026-12-08 使用者回報：08:20 綜合定案取不到三大法人（證交所 T86），健檢只寫 FinMind 被拒。

查證（Render 日誌，台北時間）：
- 12/07 22:00 掃描已取得 12/07 T86 1,346 筆（www，24.4 秒）。
- 08:02 www.twse.com.tw 逾時 → 進入 20 分鐘冷卻；08:20 抓 T86 只試備用主機 wwwc，失敗（104.8 秒）。
- 錯誤訊息被 FinMind「帳號等級不支援全市場查詢」蓋掉，看不到證交所真正的失敗原因。
- 09:03 重試：www 逾時 → wwwc 取得 1,346 筆。
- 沙箱實測：wwwc 短時間連續請求會回 HTTP 307「因為安全性考量，您所執行的頁面無法呈現」（沒有轉址目標）。
修正：T86 兩台主機都試；同一程序已取得的某日 T86 記住，不再重抓；錯誤訊息保留證交所原因。
"""
import requests

import data_fetcher as df
import twse_http


class _Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        if isinstance(self._p, Exception):
            raise self._p
        return self._p


def _t86():
    row = ["2330", "台積電"] + ["0"] * 2 + ["3,663,783"] + ["0"] * 5 + ["1,292,673"] + ["0"] * 7 + ["5,101,731"]
    return {"stat": "OK", "date": "20261207", "data": [row]}


_BLOCK = _Resp(ValueError("not json"), 307)        # wwwc 安全阻擋頁


def test_cooldown_wwwc_blocked_then_www_succeeds(monkeypatch):
    """www 冷卻中、wwwc 被安全阻擋 → 仍改試 www 取得同一份 T86（原本只試 wwwc 就放棄）。"""
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _BLOCK if "wwwc." in url else _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", fake_get)
    twse_http.mark_down("test")
    res, st, src = df._inst_day("20261207")
    assert (st, src) == ("ok", "twse_t86") and res["2330"]["foreign_net"] == 3664
    assert "wwwc." in seen[0] and seen[1].startswith("https://www.twse.com.tw/fund/T86?")


def test_get_both_reports_each_host(monkeypatch):
    def fake_get(url, **k):
        if "wwwc." in url:
            return _BLOCK
        raise requests.exceptions.ReadTimeout("read timeout=40")
    monkeypatch.setattr(twse_http.requests, "get", fake_get)
    try:
        twse_http.get_both("https://www.twse.com.tw/fund/T86?response=json")
        raise AssertionError("應丟 HostsFailed")
    except twse_http.HostsFailed as e:
        msg = str(e)
        assert "www：ReadTimeout" in msg and "wwwc：HTTP 307" in msg and "安全阻擋" in msg
    assert twse_http.www_down()


def test_get_both_stat_not_ok_is_returned_not_switched(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _Resp({"stat": "很抱歉，沒有符合條件的資料!"})
    monkeypatch.setattr(twse_http.requests, "get", fake_get)
    r = twse_http.get_both("https://www.twse.com.tw/fund/T86?response=json")
    assert r.json()["stat"] != "OK" and len(seen) == 1 and not twse_http.www_down()


def test_day_already_fetched_is_not_refetched(monkeypatch):
    monkeypatch.setattr(df, "_INST_MEMO_MIN", 1)
    """同一程序已取得的某日 T86（定案資料）不再向證交所重抓：12/07 22:00 拿到後，12/08 08:20 回頭用 12/07 時直接沿用。"""
    calls = {"n": 0}

    def ok_get(url, **k):
        calls["n"] += 1
        return _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", ok_get)
    a, st, src = df._inst_day("20261207")
    assert st == "ok" and calls["n"] == 1

    def down(url, **k):
        calls["n"] += 1
        raise requests.exceptions.ReadTimeout("t")
    monkeypatch.setattr(df.requests, "get", down)
    b, st2, src2 = df._inst_day("20261207")
    assert (st2, src2) == ("ok", "twse_t86") and b == a and calls["n"] == 1


def test_empty_day_is_not_memoized(monkeypatch):
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp({"stat": "很抱歉，沒有符合條件的資料!"}))
    assert df._inst_day("20261208")[1] == "empty"
    assert "20261208" not in df._inst_day_memo


def test_memo_keeps_only_recent_days(monkeypatch):
    import re
    monkeypatch.setattr(df, "_INST_MEMO_MIN", 1)

    def by_date(url, **k):
        p = _t86(); p["date"] = re.search(r"date=(\d{8})", url).group(1)
        return _Resp(p)
    monkeypatch.setattr(df.requests, "get", by_date)
    for d in range(1, 11):
        df._inst_day(f"202612{d:02d}")
    assert sorted(df._inst_day_memo) == [f"202612{d:02d}" for d in range(5, 11)]


def test_error_keeps_twse_reason_and_finmind_level_note(monkeypatch):
    """兩台都失敗、FinMind 因帳號等級不可用 → 錯誤訊息先寫證交所原因，FinMind 只附註，且不呼叫 FinMind。"""
    import finmind_data as fd
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _BLOCK if "wwwc." in url
                        else (_ for _ in ()).throw(requests.exceptions.ReadTimeout("read timeout=40")))
    monkeypatch.setattr(fd, "level_denied", lambda ds: True)
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不應呼叫 FinMind")))
    res, st, src = df._inst_day("20261207")
    assert res == {} and st == "error"
    err = df._inst_meta["err"]
    assert err.startswith("證交所 T86 20261207 兩台主機都取不到") and "HTTP 307" in err and "ReadTimeout" in err
    assert "FinMind 備援在目前帳號等級無法使用" in err and "None" not in err


def test_t86_retries_with_pause(monkeypatch):
    sleeps, n = [], {"c": 0}
    monkeypatch.setattr(df, "_INST_RETRY_PAUSE", 5)
    monkeypatch.setattr(df._time_mod, "sleep", lambda s: sleeps.append(s))

    def flaky(url, **k):
        n["c"] += 1
        return _BLOCK if n["c"] <= 2 else _Resp(_t86())          # 第一輪兩台都失敗，隔 5 秒第二輪成功
    monkeypatch.setattr(df.requests, "get", flaky)
    res, st = df._inst_try("20261207")
    assert st == "ok" and sleeps == [5]


def test_health_summary_notes_backup_host_ok(monkeypatch):
    import source_health as sh
    snap = {"sources": [
        {"host": "www.twse.com.tw", "name": "證交所 TWSE", "state": "warn", "fail_incidents": 3},
        {"host": "wwwc.twse.com.tw", "name": "證交所 TWSE 備用主機", "state": "ok", "fail_incidents": 0}],
        "counts": {}}
    monkeypatch.setattr(sh, "snapshot", lambda: snap)
    lvl, msg = sh.summary()
    assert lvl == "warn" and "證交所 TWSE" in msg and "備用主機近期連線正常" in msg


def test_small_response_used_but_not_memoized(monkeypatch):
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp(_t86()))
    res, st, src = df._inst_day("20261207")
    assert st == "ok" and res and "20261207" not in df._inst_day_memo        # 1 筆 < 1,000：照用、不記住


def test_wrong_date_in_response_is_rejected(monkeypatch):
    p = _t86(); p["date"] = "20261204"
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp(p))
    res, st = df._inst_try("20261207")
    assert (res, st) == ({}, "error") and "回傳日期 20261204" in df._inst_meta["err"]


def test_busy_stat_tries_other_host(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _Resp({"stat": "系統忙碌中"}) if "//www." in url else _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st = df._inst_try("20261207")
    assert st == "ok" and len(seen) == 2


def test_busy_on_both_hosts_is_error_not_empty(monkeypatch):
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp({"stat": "系統忙碌中"}))
    assert df._inst_try("20261207")[1] == "error"


def test_cooldown_www_success_ends_cooldown_and_failure_does_not_extend(monkeypatch):
    twse_http.mark_down("x")
    until = twse_http._down_until
    monkeypatch.setattr(twse_http.time, "time", lambda: until - 600)        # 冷卻剩 10 分鐘
    monkeypatch.setattr(twse_http.requests, "get", lambda url, **k: _BLOCK if "wwwc." in url
                        else (_ for _ in ()).throw(requests.exceptions.ReadTimeout("t")))
    try:
        twse_http.get_both("https://www.twse.com.tw/fund/T86?response=json")
    except twse_http.HostsFailed:
        pass
    assert twse_http._down_until == until                                   # 補試失敗不延長冷卻
    monkeypatch.setattr(twse_http.requests, "get", lambda url, **k: _BLOCK if "wwwc." in url else _Resp(_t86()))
    twse_http.get_both("https://www.twse.com.tw/fund/T86?response=json")
    assert twse_http._down_until == 0.0                                     # 補試成功結束冷卻


def test_budget_stops_new_requests(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(df.time, "time", lambda: clock["t"])
    monkeypatch.setattr(twse_http.time, "time", lambda: clock["t"])
    monkeypatch.setattr(df._time_mod, "sleep", lambda s: None)
    n = {"c": 0}

    def slow_fail(url, **k):
        n["c"] += 1
        clock["t"] += 45                                                    # 每次請求都逾時 45 秒
        raise requests.exceptions.ReadTimeout("t")
    monkeypatch.setattr(twse_http.requests, "get", slow_fail)
    assert df._inst_try("20261207")[1] == "error"
    assert n["c"] == 2                                                      # 75 秒上限：第 1 輪兩台後就停，不再第 2 輪


def test_scan_today_error_before_publish_uses_memo_of_previous_day(monkeypatch):
    """掃描（wait=-1）在 15:00 前：今天這次請求失敗 → 用本程序已取得的前一交易日 T86，日期照實標前一日。"""
    days = df._inst_today_days()
    df._inst_day_memo[days[1]] = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2,
                                           "dealer_net": 0, "signal": "neutral"}}
    monkeypatch.setattr(df, "_inst_before_publish", lambda: True)
    monkeypatch.setattr(df, "_inst_try", lambda ds: ({}, "error"))
    monkeypatch.setattr(df, "_inst_fm", lambda ds: ({}, "unavailable"))
    df._cache_clear("inst_today"); df._inst_fail_until.clear()
    monkeypatch.setattr(df, "_tpe_today_str", lambda: days[0])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert "2330" in data and info["date"] == days[1] and info["source"] == "twse_t86"


def test_scan_today_error_after_publish_time_stays_empty(monkeypatch):
    days = df._inst_today_days()
    df._inst_day_memo[days[1]] = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2,
                                           "dealer_net": 0, "signal": "neutral"}}
    monkeypatch.setattr(df, "_inst_before_publish", lambda: False)
    monkeypatch.setattr(df, "_inst_try", lambda ds: ({}, "error"))
    monkeypatch.setattr(df, "_inst_fm", lambda ds: ({}, "unavailable"))
    df._cache_clear("inst_today"); df._inst_fail_until.clear()
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert data == {} and info["date"] is None


def test_first_finmind_denial_still_keeps_twse_reason(monkeypatch):
    import finmind_data as fd
    import stock_universe as su
    called = []
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _BLOCK)
    monkeypatch.setattr(fd, "level_denied", lambda ds: False)
    monkeypatch.setattr(su, "_get_raw_universe", lambda force_refresh=False:
                        {"stocks": [{"code": "2330", "name": "台積電", "market": "TSE"}]})
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: called.append(1) or {
        "rows": [], "ok": False, "error": "帳號等級不支援全市場查詢（register）"})
    res, st, src = df._inst_day("20261207")
    err = df._inst_meta["err"]
    assert called and st == "error" and err.startswith("證交所 T86 20261207") and "HTTP 307" in err
    assert "register" in err


def test_source_health_counts_final_3xx_as_failure(monkeypatch):
    import source_health as sh
    rec = []
    monkeypatch.setattr(sh, "record", lambda url, ok, ms, code=None, err=None, hint=None: rec.append((ok, code)))
    inner = None
    import requests as rq
    orig, orig_post = rq.get, rq.post
    try:
        monkeypatch.setattr(rq, "_sh_installed", False, raising=False)
        monkeypatch.setattr(sh, "_installed", False)
        monkeypatch.setattr(rq, "get", lambda url, *a, **k: _Resp(ValueError("x"), 307))
        sh.install()
        rq.get("https://wwwc.twse.com.tw/x")
    finally:
        rq.get, rq.post = orig, orig_post
    assert rec and rec[-1] == (False, 307)


def _memo(d):
    df._inst_day_memo[d] = {"2330": {"name": "台積電", "foreign_net": 1, "trust_net": 1, "total_net": 2,
                                     "dealer_net": 0, "signal": "neutral"}}


def _scan_err_env(monkeypatch, today_is_day0=True):
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: False)      # 先固定成沒有休市日，測試結果不隨執行日期改變
    days = df._inst_today_days()
    monkeypatch.setattr(df, "_inst_before_publish", lambda: True)
    monkeypatch.setattr(df, "_tpe_today_str", lambda: days[0] if today_is_day0 else "19990101")
    monkeypatch.setattr(df, "_inst_try", lambda ds: ({}, "error"))
    monkeypatch.setattr(df, "_inst_fm", lambda ds: ({}, "unavailable"))
    df._cache_clear("inst_today"); df._inst_fail_until.clear()
    return days


def test_weekend_days0_is_not_today_no_memo_fallback(monkeypatch):
    """週末：days[0] 是上週五（早已公布），不是「今天」→ 不套用 15:00 前的記憶規則（第 2 輪審查）。"""
    days = _scan_err_env(monkeypatch, today_is_day0=False)
    _memo(days[1])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert data == {}


def test_memo_fallback_only_previous_trading_day(monkeypatch):
    """前一交易日沒有記憶時，不跳到更早的日子（第 2 輪審查）。"""
    days = _scan_err_env(monkeypatch)
    _memo(days[2])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert data == {}


def test_memo_fallback_skips_official_holiday(monkeypatch):
    days = _scan_err_env(monkeypatch)
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds == days[1])
    _memo(days[2])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert "2330" in data and info["date"] == days[2]


def test_other_non_ok_stat_still_empty(monkeypatch):
    """「查詢日期大於可查詢最大日期」等非忙碌 stat 照舊當該日無資料（黑名單，不是白名單）。"""
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp({"stat": "查詢日期大於可查詢最大日期，請重新查詢!"}))
    assert df._inst_try("20261208") == ({}, "empty")


def test_wrong_date_on_one_host_tries_other(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        p = _t86()
        if "//www." in url:
            p["date"] = "20261204"
        return _Resp(p)
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st = df._inst_try("20261207")
    assert st == "ok" and len(seen) == 2 and "wwwc." in seen[1]


def test_response_without_date_used_but_not_memoized(monkeypatch):
    monkeypatch.setattr(df, "_INST_MEMO_MIN", 1)
    p = _t86(); p.pop("date")
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp(p))
    res, st, src = df._inst_day("20261207")
    assert st == "ok" and res and "20261207" not in df._inst_day_memo


def test_read_timeout_capped_by_remaining_budget(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(twse_http.time, "time", lambda: clock["t"])
    got = []

    def fake_get(url, **k):
        got.append(k.get("timeout"))
        clock["t"] += 30
        raise requests.exceptions.ReadTimeout("t")
    monkeypatch.setattr(twse_http.requests, "get", fake_get)
    try:
        twse_http.get_both("https://www.twse.com.tw/fund/T86?response=json", timeout=(5, 40), deadline=1000 + 40)
    except twse_http.HostsFailed as e:
        assert "超過時間上限未試" not in str(e)
    assert got[0] == (5, 35) and got[1] == (5, 5)                 # 第二台：剩 10 秒 → 讀取最多 5 秒


def test_ok_without_rows_tries_other_host_and_is_not_success(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _Resp({"stat": "OK", "date": "20261207"}) if "//www." in url else _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st = df._inst_try("20261207")
    assert st == "ok" and res and len(seen) == 2
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp({"stat": "OK", "date": "20261207", "data": []}))
    assert df._inst_try("20261207")[1] == "error" and "沒有資料列" in df._inst_meta["err"]


def test_finmind_empty_after_t86_error_stays_error(monkeypatch):
    """T86 取不到、FinMind 該日也沒資料 → 仍是取不到（不當成該日無資料而往前一天找；第 3 輪審查）。"""
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _BLOCK)
    monkeypatch.setattr(df, "_inst_fm", lambda ds: ({}, "empty"))
    res, st, src = df._inst_day("20261207")
    assert (res, st) == ({}, "error") and "FinMind 備援該日也沒有資料" in df._inst_meta["err"]


def test_budget_skip_keeps_first_round_reason(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(df.time, "time", lambda: clock["t"])
    monkeypatch.setattr(twse_http.time, "time", lambda: clock["t"])
    monkeypatch.setattr(df._time_mod, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(df, "_INST_RETRY_PAUSE", 5)

    def slow(url, **k):
        clock["t"] += 33                                                    # 第 1 輪兩台共 66 秒
        return _BLOCK
    monkeypatch.setattr(twse_http.requests, "get", slow)
    assert df._inst_try("20261207")[1] == "error"
    assert "HTTP 307" in df._inst_meta["err"] and "超過時間上限未試" not in df._inst_meta["err"]


def test_unparseable_rows_try_other_host_then_error(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return _Resp({"stat": "OK", "date": "20261207", "data": [[]]}) if "//www." in url else _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st = df._inst_try("20261207")
    assert st == "ok" and res and len(seen) == 2
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp({"stat": "OK", "date": "20261207", "data": [[]]}))
    assert df._inst_try("20261207")[1] == "error"


def test_memo_fallback_skips_two_consecutive_holidays(monkeypatch):
    days = _scan_err_env(monkeypatch)
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in (days[1], days[2]))
    _memo(days[3])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert "2330" in data and info["date"] == days[3]


def test_short_rows_are_dropped_not_zero_filled(monkeypatch):
    p = _t86(); p["data"] = p["data"] + [["2317", "鴻海"]]
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp(p))
    res, st = df._inst_try("20261207")
    assert st == "ok" and "2330" in res and "2317" not in res


def test_non_numeric_fields_try_other_host(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        if "//www." in url:
            p = _t86(); p["data"][0][4] = "N/A"
            return _Resp(p)
        return _Resp(_t86())
    monkeypatch.setattr(df.requests, "get", fake_get)
    res, st = df._inst_try("20261207")
    assert st == "ok" and res["2330"]["foreign_net"] == 3664 and len(seen) == 2


def test_memo_fallback_long_holiday(monkeypatch):
    """前三個平日都休市（例如春節）：仍找到再往前的交易日記憶。"""
    days = _scan_err_env(monkeypatch)
    older = df._inst_prev_weekdays(days[0], 4)
    monkeypatch.setattr(df, "_inst_is_holiday", lambda ds: ds in older[:3])
    _memo(older[3])
    data, info = df.fetch_institutional_flow_info(wait=-1)
    assert "2330" in data and info["date"] == older[3]


def test_row_check_rejects_malformed_numbers_and_name():
    row = _t86()["data"][0]
    assert df._t86_row_ok(row)
    for i, v in ((4, "--1"), (10, "1-2"), (18, "+"), (4, "1.5")):
        r = list(row); r[i] = v
        assert not df._t86_row_ok(r), v
    r = list(row); r[1] = None
    assert not df._t86_row_ok(r)
    r = list(row); r[4] = "-1,234"; r[10] = "+5"; r[18] = " - "
    assert df._t86_row_ok(r)
