"""2026-12-16 站主「指數每 30 秒；30 秒跟不上就馬上跳下一個備援」：
- index_live：MIS 成交時間落後 60 秒以內才算跟得上；index_rank 以它決定官方值是否勝過較新的備援。
- index_backup：鉅亨 → Yahoo（只有加權），只在連續交易時段，前一日收盤要能核對。
- job_index_tick：MIS 跟不上就同一輪問備援，只寫指數卡（index_last），分時線仍只收 MIS。"""
import json
from datetime import datetime

import pytest

import realtime
import scheduled_jobs

TZ = realtime.TZ
TODAY = "2026-12-16"


def _now(monkeypatch, h, m, s=0):
    t = TZ.localize(datetime(2026, 12, 16, h, m, s))
    monkeypatch.setattr(realtime, "now_tpe", lambda: t)
    return t


def _ix(price, tm, prev=36100.0, src=None, date=TODAY):
    d = {"name": "加權指數", "price": price, "prev_close": prev, "change": round(price - prev, 2),
         "change_pct": round((price / prev - 1) * 100, 2), "open": None, "high": None, "low": None,
         "time": tm, "date": date}
    if src:
        d["source"] = src
    return d


class _S:
    def __init__(self, meta=None):
        self.meta = dict(meta or {})

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.meta[k] = json.loads(json.dumps(v))

    def read_meta(self, k):
        return ("ok", self.meta[k]) if k in self.meta else ("missing", None)


# ── index_live / index_rank ──
def test_index_live_threshold_60s(monkeypatch):
    n = _now(monkeypatch, 11, 0, 50)
    assert realtime.index_live(_ix(36200.0, "11:00:00"), n)
    n = _now(monkeypatch, 11, 1, 1)
    assert not realtime.index_live(_ix(36200.0, "11:00:00"), n)
    assert realtime.index_fresh(_ix(36200.0, "11:00:00"), n)          # 10 分鐘門檻不變


def test_rank_mis_within_60s_beats_newer_backup(monkeypatch):
    _now(monkeypatch, 11, 0, 40)
    mis, cn = _ix(36200.0, "11:00:00"), _ix(36210.0, "11:00:30", src="鉅亨網（備援）")
    assert realtime.index_rank(mis) > realtime.index_rank(cn)


def test_rank_lagging_mis_loses_to_newer_backup(monkeypatch):
    _now(monkeypatch, 11, 2, 0)
    mis, cn = _ix(36200.0, "11:00:30"), _ix(36210.0, "11:01:50", src="鉅亨網（備援）")
    assert realtime.index_rank(cn) > realtime.index_rank(mis)
    old_cn = _ix(36190.0, "11:00:10", src="鉅亨網（備援）")
    assert realtime.index_rank(mis) > realtime.index_rank(old_cn)    # 備援比 MIS 舊就不取代


# ── Yahoo 解析 ──
def _yj(price=36500.0, ts=None, prev=36100.0, hi=36600.0, lo=36000.0):
    return {"chart": {"result": [{"meta": {"regularMarketPrice": price, "regularMarketTime": ts,
                                           "chartPreviousClose": prev, "regularMarketDayHigh": hi,
                                           "regularMarketDayLow": lo}}]}}


def _ts(h, m, s=0, day=16):
    return int(TZ.localize(datetime(2026, 12, day, h, m, s)).timestamp())


def test_parse_yahoo_index_accepts_today_continuous(monkeypatch):
    n = _now(monkeypatch, 11, 0, 30)
    y = realtime.parse_yahoo_index(_yj(ts=_ts(11, 0, 20)), TODAY, n)
    assert y and y["price"] == 36500.0 and y["time"] == "11:00:20" and y["source"] == realtime.YAHOO_IX_SOURCE
    assert y["prev_close"] == 36100.0 and y["change"] == 400.0


@pytest.mark.parametrize("kw,now", [
    ({"ts": _ts(11, 0, 20, day=15)}, (11, 0, 30)),              # 不是今天
    ({"ts": _ts(11, 0, 40)}, (11, 0, 30)),                      # 晚於現在
    ({"ts": _ts(13, 26, 0)}, (13, 27, 0)),                      # 收盤集合競價
    ({"ts": _ts(8, 59, 0)}, (9, 0, 30)),                        # 開盤前
    ({"ts": _ts(11, 0, 20), "price": 40000.0, "hi": 41000.0}, (11, 0, 30)),   # 距前一日收盤超過 10.5%
    ({"ts": _ts(11, 0, 20), "price": 36700.0}, (11, 0, 30)),   # 超出當日高低
    ({"ts": _ts(11, 0, 20), "price": float("nan")}, (11, 0, 30)),
])
def test_parse_yahoo_index_rejects(monkeypatch, kw, now):
    n = _now(monkeypatch, *now)
    assert realtime.parse_yahoo_index(_yj(**kw), TODAY, n) is None


def test_parse_yahoo_index_bad_shape():
    assert realtime.parse_yahoo_index({"chart": {"result": None}}, TODAY) is None


# ── index_backup ──
def _cn(monkeypatch, rows):
    import cnyes_quotes
    monkeypatch.setattr(cnyes_quotes, "fetch_indices", lambda today, deadline=None: rows)


def test_backup_uses_cnyes_with_matching_prev(monkeypatch):
    _now(monkeypatch, 11, 2, 0)
    _cn(monkeypatch, {"TAIEX": _ix(36210.0, "11:01:50", src="鉅亨網（備援）"),
                      "OTC": dict(_ix(300.5, "11:01:45", prev=299.0, src="鉅亨網（備援）"), name="櫃買指數")})
    monkeypatch.setattr(realtime, "_fetch_yahoo_index", lambda today, deadline=None: pytest.fail("加權已跟得上，不問 Yahoo"))
    ref = {"TAIEX": _ix(36200.0, "11:00:30"), "OTC": dict(_ix(300.0, "11:00:30", prev=299.0), name="櫃買指數")}
    out = realtime.index_backup(["TAIEX", "OTC"], ref)
    assert out["TAIEX"]["price"] == 36210.0 and out["OTC"]["price"] == 300.5


def test_backup_rejects_prev_mismatch(monkeypatch):
    _now(monkeypatch, 11, 2, 0)
    _cn(monkeypatch, {"OTC": dict(_ix(300.5, "11:01:45", prev=298.0, src="鉅亨網（備援）"), name="櫃買指數")})
    ref = {"OTC": dict(_ix(300.0, "11:00:30", prev=299.0), name="櫃買指數")}
    assert realtime.index_backup(["OTC"], ref) == {}


def test_backup_falls_to_yahoo_when_cnyes_missing(monkeypatch):
    _now(monkeypatch, 11, 2, 0)
    _cn(monkeypatch, {})
    monkeypatch.setattr(realtime, "_fetch_yahoo_index",
                        lambda today, deadline=None: _ix(36220.0, "11:01:55", src=realtime.YAHOO_IX_SOURCE))
    out = realtime.index_backup(["TAIEX"], {"TAIEX": _ix(36200.0, "11:00:30")})
    assert out["TAIEX"]["source"] == realtime.YAHOO_IX_SOURCE and out["TAIEX"]["price"] == 36220.0


def test_backup_yahoo_needs_reference(monkeypatch):
    _now(monkeypatch, 11, 2, 0)
    _cn(monkeypatch, {})
    monkeypatch.setattr(realtime, "_fetch_yahoo_index",
                        lambda today, deadline=None: _ix(36220.0, "11:01:55", src=realtime.YAHOO_IX_SOURCE))
    assert realtime.index_backup(["TAIEX"], {}) == {}                       # 無從核對前一日收盤：不收


def test_backup_yahoo_newer_than_lagging_cnyes(monkeypatch):
    _now(monkeypatch, 11, 3, 0)
    _cn(monkeypatch, {"TAIEX": _ix(36210.0, "11:01:30", src="鉅亨網（備援）")})   # 鉅亨也落後 90 秒
    monkeypatch.setattr(realtime, "_fetch_yahoo_index",
                        lambda today, deadline=None: _ix(36230.0, "11:02:55", src=realtime.YAHOO_IX_SOURCE))
    out = realtime.index_backup(["TAIEX"], {})                              # 沒有 MIS 參考時用本輪鉅亨的前一日收盤核對
    assert out["TAIEX"]["price"] == 36230.0


def test_backup_only_in_continuous_session(monkeypatch):
    _cn(monkeypatch, {"TAIEX": _ix(36210.0, "13:24:00", src="鉅亨網（備援）")})
    _now(monkeypatch, 13, 25, 0)
    assert realtime.index_backup(["TAIEX"], {}) == {}
    _now(monkeypatch, 8, 59, 50)
    assert realtime.index_backup(["TAIEX"], {}) == {}


# ── job_index_tick ──
def _tick_env(monkeypatch, store, h, m, s, mis, bk=None):
    import data_fetcher
    import state_store
    _now(monkeypatch, h, m, s)
    monkeypatch.setattr(realtime, "market_open", lambda *a: True)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "open"})
    monkeypatch.setattr(state_store, "store", store)
    monkeypatch.setattr(realtime, "fetch_indices", lambda fallback=True, deadline=None: mis)
    calls = []

    def _bk(need, ref, deadline=None):
        calls.append((list(need), sorted(ref)))
        return bk or {}
    monkeypatch.setattr(realtime, "index_backup", _bk)
    return calls


def test_tick_mis_live_no_backup(monkeypatch):
    st = _S()
    mis = {"TAIEX": _ix(36200.0, "11:00:05"), "OTC": dict(_ix(300.0, "11:00:05", prev=299.0), name="櫃買指數")}
    calls = _tick_env(monkeypatch, st, 11, 0, 7, mis)
    scheduled_jobs.job_index_tick()
    assert calls == []
    assert st.meta["index_last"]["TAIEX"]["price"] == 36200.0


def test_tick_mis_failed_uses_backup_for_card_only(monkeypatch):
    st = _S({"index_last": {"TAIEX": _ix(36200.0, "11:00:05")}})
    bk = {"TAIEX": _ix(36230.0, "11:01:30", src="鉅亨網（備援）")}
    calls = _tick_env(monkeypatch, st, 11, 1, 37, {}, bk)
    scheduled_jobs.job_index_tick()
    assert calls == [(["TAIEX", "OTC"], ["TAIEX"])]                      # 同一天較早的 MIS 值當核對參考
    assert st.meta["index_last"]["TAIEX"]["price"] == 36230.0 and st.meta["index_last"]["TAIEX"]["source"]
    assert "index_intraday" not in st.meta                                # 分時線不收備援


def test_tick_lagging_mis_series_keeps_mis_card_takes_newer_backup(monkeypatch):
    st = _S()
    mis = {"TAIEX": _ix(36200.0, "11:00:00"), "OTC": dict(_ix(300.0, "11:01:30", prev=299.0), name="櫃買指數")}
    bk = {"TAIEX": _ix(36230.0, "11:01:30", src="鉅亨網（備援）")}
    calls = _tick_env(monkeypatch, st, 11, 1, 37, mis, bk)
    scheduled_jobs.job_index_tick()
    assert calls and calls[0][0] == ["TAIEX"]                             # 只有落後的加權問備援
    assert st.meta["index_last"]["TAIEX"]["price"] == 36230.0
    assert st.meta["index_last"]["OTC"]["price"] == 300.0
    ser = st.meta["index_intraday"]["series"]["TAIEX"]
    assert [p[1] for p in ser] == [36200.0]                               # 分時線仍是 MIS 值


def test_tick_backup_does_not_override_live_mis_in_card(monkeypatch):
    st = _S({"index_last": {"TAIEX": _ix(36200.0, "11:01:20")}})          # 卡上已有 17 秒前的 MIS 值
    bk = {"TAIEX": _ix(36230.0, "11:01:30", src="鉅亨網（備援）")}
    _tick_env(monkeypatch, st, 11, 1, 37, {}, bk)
    scheduled_jobs.job_index_tick()
    assert st.meta["index_last"]["TAIEX"]["price"] == 36200.0             # MIS 仍跟得上：備援晚 10 秒也不取代


# ── Codex 12/16 審查補測 ──
def test_index_live_boundary_and_first_minutes(monkeypatch):
    n = _now(monkeypatch, 11, 1, 0)
    assert realtime.index_live(_ix(1.0, "11:00:00"), n)                    # 剛好 60 秒仍算跟得上
    n = _now(monkeypatch, 11, 1, 1)
    assert not realtime.index_live(_ix(1.0, "11:00:00"), n)
    n = _now(monkeypatch, 9, 3, 0)
    assert not realtime.index_live(_ix(1.0, "09:00:05"), n)                # 開盤後前 5 分鐘也比落後秒數
    assert realtime.index_fresh(_ix(1.0, "09:00:05"), n)                   # 10 分鐘門檻的既有行為不變


def test_tick_keeps_newer_mis_over_older_backup(monkeypatch):
    st = _S()
    mis = {"TAIEX": _ix(36200.0, "11:00:50"), "OTC": dict(_ix(300.0, "11:01:55", prev=299.0), name="櫃買指數")}
    bk = {"TAIEX": _ix(36100.0, "10:59:30", src="鉅亨網（備援）")}        # MIS 落後 70 秒，但備援更舊
    _tick_env(monkeypatch, st, 11, 2, 0, mis, bk)
    scheduled_jobs.job_index_tick()
    assert st.meta["index_last"]["TAIEX"]["price"] == 36200.0 and not st.meta["index_last"]["TAIEX"].get("source")


def test_tick_reference_survives_backup_rounds(monkeypatch):
    # 前幾輪已寫入備援（index_last 帶來源），今日分時仍存 MIS 前一日收盤：仍當核對基準
    st = _S({"index_last": {"TAIEX": _ix(36230.0, "11:01:30", src="鉅亨網（備援）")},
             "index_intraday": {"date": TODAY, "series": {}, "prev": {"TAIEX": 36100.0}, "last": {}}})
    calls = _tick_env(monkeypatch, st, 11, 3, 7, {}, {})
    scheduled_jobs.job_index_tick()
    assert calls and calls[0][1] == ["TAIEX"]


def test_backup_reference_from_intraday_rejects_mismatch(monkeypatch):
    _now(monkeypatch, 11, 3, 0)
    _cn(monkeypatch, {"TAIEX": _ix(36210.0, "11:02:50", prev=36000.0, src="鉅亨網（備援）")})
    monkeypatch.setattr(realtime, "_fetch_yahoo_index", lambda today, deadline=None: None)
    assert realtime.index_backup(["TAIEX"], {"TAIEX": {"date": TODAY, "prev_close": 36100.0}}) == {}


def test_merge_index_last_rejects_backup_with_wrong_prev(monkeypatch):
    _now(monkeypatch, 11, 3, 0)
    st = _S({"index_last": {"TAIEX": _ix(36200.0, "11:00:30")}})
    scheduled_jobs._merge_index_last(st, {"TAIEX": _ix(36210.0, "11:02:50", prev=36000.0, src="鉅亨網（備援）")})
    assert st.meta["index_last"]["TAIEX"]["price"] == 36200.0
    scheduled_jobs._merge_index_last(st, {"TAIEX": _ix(36210.0, "11:02:50", src="鉅亨網（備援）")})
    assert st.meta["index_last"]["TAIEX"]["price"] == 36210.0               # 前一日收盤一致：較新的備援取代落後的 MIS


def test_parse_yahoo_rejects_bad_high_low_and_symbol(monkeypatch):
    n = _now(monkeypatch, 11, 0, 30)
    j = _yj(ts=_ts(11, 0, 20))
    j["chart"]["result"][0]["meta"]["regularMarketDayLow"] = "bad"
    assert realtime.parse_yahoo_index(j, TODAY, n) is None
    j = _yj(ts=_ts(11, 0, 20), hi=36000.0, lo=None)
    assert realtime.parse_yahoo_index(j, TODAY, n) is None                   # 只有最高價也要檢查
    j = _yj(ts=_ts(11, 0, 20))
    j["chart"]["result"][0]["meta"]["symbol"] = "^TWOII"
    assert realtime.parse_yahoo_index(j, TODAY, n) is None


class _R:
    status_code = 200

    def __init__(self, j):
        self._j = j

    def json(self):
        return self._j

    def close(self):
        pass


def test_fetch_yahoo_rejects_response_finished_in_auction(monkeypatch):
    times = iter([TZ.localize(datetime(2026, 12, 16, 13, 24, 20)), TZ.localize(datetime(2026, 12, 16, 13, 24, 31))])
    monkeypatch.setattr(realtime, "now_tpe", lambda: next(times))
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: _R(_yj(ts=_ts(13, 24, 15))))
    assert realtime._fetch_yahoo_index(TODAY) is None


def test_fetch_yahoo_429_blocks_ten_minutes(monkeypatch):
    _now(monkeypatch, 11, 0, 30)
    r = _R({})
    r.status_code = 429
    hits = []
    monkeypatch.setattr(realtime.requests, "get", lambda *a, **k: hits.append(1) or r)
    assert realtime._fetch_yahoo_index(TODAY) is None
    assert realtime._fetch_yahoo_index(TODAY) is None
    assert hits == [1]


def test_series_skips_future_mis_time(monkeypatch):
    st = _S()
    mis = {"TAIEX": _ix(36200.0, "13:30:00"), "OTC": dict(_ix(300.0, "11:00:05", prev=299.0), name="櫃買指數")}
    _tick_env(monkeypatch, st, 11, 0, 7, mis, {})
    scheduled_jobs.job_index_tick()
    ser = (st.meta.get("index_intraday") or {}).get("series") or {}
    assert "TAIEX" not in ser and "TAIEX" not in (st.meta.get("index_last") or {})
