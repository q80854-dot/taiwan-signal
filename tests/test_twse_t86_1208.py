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
    return {"stat": "OK", "data": [row]}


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
    monkeypatch.setattr(df.requests, "get", lambda url, **k: _Resp(_t86()))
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
