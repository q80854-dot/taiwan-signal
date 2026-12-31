"""12/30 站主：FRED 的抓取要優化、不再一直逾時，並且要有備援。
少問（同一份不重複問）、斷線狀態跨重啟保留、日期用官方年度日程、數字用原始發布機關；沒有備援的照實留空。"""
import json
import time
from datetime import datetime, timedelta

import pytest
import requests

import calendar_macro as cm
import econ_calendar as ec
import us_schedule as us
from engine import client

RID = {"PAYEMS": 50, "UNRATE": 50, "CPIAUCSL": 10, "PPIFIS": 46, "ICSA": 180, "PCEPI": 54, "RSAFS": 9, "A191RL1Q225SBEA": 53, "JTSJOL": 192,
       "ADPMNUSNERSA": 194, "INDPRO": 13, "HOUST": 27, "PERMIT": 27, "HSN1F": 97, "BOPGSTB": 51}
NOW = datetime(2026, 12, 31, 12, 0, tzinfo=ec._UTC)          # 美東 07:00，公布時段之前


class _Clock(datetime):
    now_ = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.now_.astimezone(tz) if tz else cls.now_.replace(tzinfo=None)


class _Resp:
    status_code = 200

    def __init__(self, d):
        self._d = d

    def json(self):
        return self._d


@pytest.fixture
def env(monkeypatch):
    """整套假的 FRED、資料庫與時鐘；up=False 就是不回應。"""
    from state_store import store
    kept, st = {}, {"up": True, "calls": []}
    monkeypatch.setenv("FRED_API_KEY", "k")
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: json.loads(json.dumps(kept[k])) if k in kept else d)
    monkeypatch.setattr(store, "set_meta", lambda k, v: kept.update({k: json.loads(json.dumps(v))}) or True)
    monkeypatch.setattr(store, "set_meta_if_newer", lambda k, v, t: kept.update({k: json.loads(json.dumps(v))}) or True)
    monkeypatch.setattr(ec, "datetime", _Clock)
    _Clock.now_ = NOW
    monkeypatch.setattr(ec.time, "time", lambda: _Clock.now_.timestamp())

    def fred(url, **k):
        st["calls"].append(url.rsplit("/fred/", 1)[-1])
        if not st["up"]:
            raise requests.ReadTimeout("Read timed out")
        p = k["params"]
        if "series/release" in url:
            return _Resp({"releases": [{"id": RID[p["series_id"]]}]})
        if "release/dates" in url:
            return _Resp({"release_dates": [{"date": d, "release_id": p["release_id"]} for d in ("2026-12-17", "2027-01-21")]})
        if "vintagedates" in url:
            return _Resp({"vintage_dates": []})
        new = p.get("realtime_end", "9999") >= "2026-12-17"
        return _Resp({"observations": [{"date": "2026-11-01", "value": "3"}] * new + [{"date": "2026-10-01", "value": "2"}, {"date": "2026-09-01", "value": "1"}]})
    monkeypatch.setattr(ec.requests, "get", fred)
    client.reset()
    monkeypatch.setattr(client, "_trip_read", True)
    ec._cache.clear()
    yield st, kept
    ec._cache.clear()
    client.reset()


def _restart(monkeypatch):
    ec._cache.clear()
    client.reset()
    monkeypatch.setattr(client, "_trip_read", False)


def test_official_table_matches_weekdays_and_is_complete():
    for rel, days in us._DAYS.items():
        assert len(days) == 12 and all(datetime.fromisoformat(d).weekday() < 5 for d in us.dates(rel))
    assert us.dates("jobs")[:2] == ["2027-01-08", "2027-02-05"] and us.dates("cpi")[0] == "2027-01-13"
    assert set(us.ECON) <= set(ec._FRED_SERIES) and set(us.CALENDAR) <= set(cm._FROM)
    assert not {"初領失業救濟金人數", "JOLTS 職位空缺", "ADP 民間就業人數（小非農）"} & set(us.ECON)      # 官方表沒有的不列


def test_repeat_refresh_asks_nothing_new(env, monkeypatch):
    st, _ = env
    a = ec.fetch_economic_calendar(force=True)
    first = len(st["calls"])
    assert a["status"] == "ok" and not a.get("stale") and first > 20
    nfp = next(e for e in a["events"] if e["date"] == "2026-12-17" and "NFP" in e["zh"])
    assert (nfp["actual"], nfp["prev"]) == (3, 2)
    for _ in range(4):                                          # 之後兩小時，每 30 分鐘一次
        _Clock.now_ += timedelta(minutes=30)
        b = ec.fetch_economic_calendar(force=True)
    assert len(st["calls"]) == first                            # 一個請求都不用再送（原本每次約 70 個）
    assert b["events"] == a["events"]


def test_restart_does_not_ask_everything_again(env, monkeypatch):
    st, _ = env
    a = ec.fetch_economic_calendar(force=True)
    st["calls"].clear()
    _cache_rel = dict(ec._cache["reldates"]), dict(ec._cache["rid"])
    ec._cache.clear()
    ec._cache["reldates"], ec._cache["rid"] = _cache_rel        # 這兩份另存資料庫（test_failover_1229 測讀回）
    b = ec.fetch_economic_calendar(force=True)
    assert not [c for c in st["calls"] if c.startswith("release") or c == "series/release"]
    assert len(st["calls"]) <= len(ec._FRED_SERIES)             # 只剩每個數列最近一筆；已經確定的公布值不重問
    assert b["events"] == a["events"]


def test_new_value_replaces_the_remembered_one_after_release(env):
    """記住的前值不可以蓋過剛公布的新數字。"""
    st, _ = env
    asked = []
    orig = ec._fred_obs_latest

    def latest(sid, units, n=4):
        asked.append(sid)
        return orig(sid, units, n)
    ec._fred_obs_latest, t0 = latest, _Clock.now_.timestamp()
    try:
        ec._obs_latest_cached("X", "lin", 0)
        _Clock.now_ += timedelta(hours=3)
        ec._obs_latest_cached("X", "lin", 0)
        assert asked == ["X"]
        ec._obs_latest_cached("X", "lin", t0 + 3600)              # 中間公布過：重問
        assert asked == ["X"] * 2
        _Clock.now_ += timedelta(minutes=31)
        ec._obs_latest_cached("X", "lin", t0 + 3600)              # 公布後一天內 30 分鐘問一次
        assert asked == ["X"] * 3
    finally:
        ec._fred_obs_latest = orig


def test_full_outage_after_restart_uses_official_dates_and_agency_values(env, monkeypatch):
    """正式環境 12/30 的狀況：FRED 沒回應、重啟過、資料庫只有上次成功的那一份。"""
    st, kept = env
    a = ec.fetch_economic_calendar(force=True)
    kept.pop(ec._SCHED_META, None)
    st["up"] = False
    _Clock.now_ = NOW + timedelta(days=5)                         # 1/5：超過 3 天
    _restart(monkeypatch)
    st["calls"].clear()
    nfp_rows = [{"k": "us_nfp", "d": "2027-01-21", "p": "2026-12"}]
    monkeypatch.setattr(cm, "_us_rows", lambda: nfp_rows)
    monkeypatch.setattr(cm, "points", lambda k: [["2026-11", 5.0]])
    monkeypatch.setattr(cm, "values", lambda k, p, d, nd=None, now=None: {"actual": None, "prev": 5.0, "prev_revised": None, "light": None})
    import calendar_store
    monkeypatch.setattr(calendar_store, "_mem", {**calendar_store._mem, "us_bls": {"at": time.time()}})
    b = ec.fetch_economic_calendar(force=True)
    assert len(st["calls"]) <= 4                                  # 連續 3 次沒回應就停（同時送出的多一個）
    assert b["status"] == "ok" and b["stale"] and b["at"] == a["at"]
    old = {(e["date"], e["zh"]): e["actual"] for e in a["events"] if e["actual"] is not None}
    assert old and all(next(e for e in b["events"] if (e["date"], e["zh"]) == k)["actual"] == v for k, v in old.items())
    nfp = next(e for e in b["events"] if "NFP" in e["zh"] and e["date"] == "2027-01-21")
    assert nfp["prev"] == 50 and nfp["unit"] == "千人" and "勞工" in nfp["source"]          # 5.0 萬人＝50 千人，出處寫實際機關
    claims = next(e for e in b["events"] if "初領" in e["zh"] and e["date"] == "2027-01-21")
    assert claims["prev"] is None and claims["actual"] is None                              # 沒有備援的留空
    new = [e for e in b["events"] if e.get("official_date")]
    assert {(e["date"], e["zh"]) for e in new} >= {("2027-02-12", "生產者物價指數（PPI）")} and all(e["source"] == us.NAME for e in new)
    assert min(e["date"] for e in new) > a["window"]["to"]                                  # FRED 涵蓋的期間以 FRED 為準
    assert kept["econ_last_good"]["at"] == a["at"]                                          # 沿用的內容不可蓋掉上一份好的
    import calendar_sources as cs
    from calendar_store import SourceError
    with pytest.raises(SourceError):
        cs._fetch_us_fred({})


def test_partial_outage_keeps_saved_schedule(env, monkeypatch):
    """排程在、數字問不到：狀態正常顯示、標出取得時間，不存成新的一份。"""
    st, kept = env
    a = ec.fetch_economic_calendar(force=True)
    st["up"] = False
    _Clock.now_ = NOW + timedelta(days=2)
    client.reset()
    monkeypatch.setattr(ec, "_official_values", lambda ev: 0)
    b = ec.fetch_economic_calendar(force=True)
    assert b["status"] == "ok" and b["stale"] and abs(b["at"] - NOW.timestamp()) < 1 and b["stale_sources"]["fred"] == b["at"]
    assert kept["econ_last_good"]["at"] == a["at"] and kept["econ_src_good:fred"]["at"] == a["at"]
    pub = [e for e in b["events"] if e["date"] == "2026-12-17"]
    assert pub and all(e["actual"] == 3 for e in pub)
    assert all(e["prev"] is None for e in b["events"] if e["date"] == "2027-01-21")          # 超過 12 小時的前值不沿用


def test_one_release_missing_keeps_the_complete_copy(env, monkeypatch):
    """只有 CPI 的排程問不到：CPI 用官方日程，其他照 FRED；不拿缺一項的這一輪蓋掉上一份完整的。"""
    st, kept = env
    a = ec.fetch_economic_calendar(force=True)
    one = ec._fred_release_dates_one
    _Clock.now_ += timedelta(days=1)
    ec._cache["reldates"].pop(10)

    def f(key, rid, frm, to):
        if rid == 10:
            return ec._tally(False)
        return one(key, rid, frm, to)
    monkeypatch.setattr(ec, "_fred_release_dates_one", f)
    monkeypatch.setattr(ec, "_official_values", lambda ev: 0)
    b = ec.fetch_economic_calendar(force=True)
    cpi = [e["date"] for e in b["events"] if "CPI" in e["zh"]]
    assert cpi == ["2027-01-13", "2027-02-11"] and {e["date"] for e in b["events"] if "PPI" in e["zh"]} == {"2026-12-17", "2027-01-21"}
    assert b["status"] == "ok" and not b.get("stale")
    assert kept["econ_src_good:fred"]["at"] == a["at"] == kept["econ_last_good"]["at"]


def test_fmp_answering_does_not_disable_the_backup(env, monkeypatch):
    st, _ = env
    st["up"] = False
    monkeypatch.setattr(ec, "_fmp_events", lambda f, t: [])
    monkeypatch.setattr(ec, "_official_values", lambda ev: 0)
    b = ec.fetch_economic_calendar(force=True)
    assert ("2027-01-08", "失業率") in {(e["date"], e["zh"]) for e in b["events"]}


def test_no_previous_copy_still_lists_official_dates(env, monkeypatch):
    st, kept = env
    st["up"] = False
    _Clock.now_ = datetime(2027, 1, 5, 12, tzinfo=ec._UTC)
    monkeypatch.setattr(ec, "_official_values", lambda ev: 0)
    b = ec.fetch_economic_calendar(force=True)
    assert b["status"] == "ok" and b["stale"]
    got = {(e["date"], e["time"], e["zh"]) for e in b["events"]}
    assert ("2027-01-08", "21:30", "非農就業人數（NFP）") in got and ("2027-01-15", "22:15", "工業生產") in got
    assert all(e["actual"] is None and e["prev"] is None for e in b["events"]) and "econ_last_good" not in kept


def test_owner_alert_only_when_a_published_number_is_missing(env, monkeypatch):
    """12/31 站主：FRED 沒回應但數字都在，不通知；真的有已公布、到現在還沒有的數字才算。"""
    import source_watch
    st, _ = env
    seen = []
    monkeypatch.setattr(source_watch, "outcome", lambda k, ok, d="": seen.append((ok, d)))
    ec.fetch_economic_calendar(force=True)
    ec.fetch_economic_calendar(force=True)                      # 沒有送請求：不算成功也不算失敗
    assert [x[0] for x in seen] == [True]
    st["up"] = False
    _Clock.now_ += timedelta(days=1)
    ec.fetch_economic_calendar(force=True)                      # 沒回應，但這幾天沒有缺數字
    assert [x[0] for x in seen] == [True, True]
    ev = {"zh": "初領失業救濟金人數", "actual": None}
    now = _Clock.now_
    at = lambda h: (now - timedelta(hours=h)).isoformat()      # noqa: E731
    assert ec._missing_values([{**ev, "dt": at(5)}]) == ["初領失業救濟金人數"]
    assert ec._missing_values([{**ev, "dt": at(1)}, {**ev, "dt": at(100)}, {**ev, "dt": at(-5)}, {**ev, "dt": at(5), "actual": 1}, {**ev, "zh": "別的", "dt": at(5)}]) == []
    ec._watch({"events": [{**ev, "dt": at(5)}]}, 0, 3)
    assert seen[-1] == (False, "還沒有取得：初領失業救濟金人數")


def test_pause_survives_restart_and_clears_on_answer(monkeypatch):
    from state_store import store
    kept, calls, U = {}, [], "https://api.stlouisfed.org/fred/x"
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: kept.get(k, d))
    monkeypatch.setattr(store, "set_meta", lambda k, v: kept.update({k: json.loads(json.dumps(v))}) or True)
    up = {"v": False}
    ok = requests.Response()
    ok.status_code, ok._content = 200, b"{}"

    def get(url, **k):
        calls.append(url)
        if up["v"]:
            return ok
        raise requests.ReadTimeout("x")
    client.reset()
    monkeypatch.setattr(client, "_trip_read", False)
    for _ in range(5):
        with pytest.raises(requests.RequestException):
            client.guarded(get, U)
    assert len(calls) == 3 and kept[client._TRIP_META]["api.stlouisfed.org"][1] == 1
    client.reset()                                               # 重啟
    monkeypatch.setattr(client, "_trip_read", False)
    with pytest.raises(client.Stopped):
        client.guarded(get, U)
    assert len(calls) == 3                                       # 不重新等三次
    client.reset()
    monkeypatch.setattr(client, "_trip_read", False)
    kept[client._TRIP_META]["api.stlouisfed.org"][0] = time.time() - 1      # 停完了：只放一個出去試
    with pytest.raises(requests.ReadTimeout):
        client.guarded(get, U)
    with pytest.raises(client.Stopped):
        client.guarded(get, U)
    assert len(calls) == 4 and kept[client._TRIP_META]["api.stlouisfed.org"][1] == 2     # 停得更久
    client.reset()
    monkeypatch.setattr(client, "_trip_read", False)
    kept[client._TRIP_META]["api.stlouisfed.org"][0] = time.time() - 1
    up["v"] = True
    client.guarded(get, U)
    client.guarded(get, U)
    assert kept[client._TRIP_META] == {} and len(calls) == 6
    client.reset()


def test_calendar_page_gets_official_dates(monkeypatch):
    rows = {"us_fred": [{"k": "us_nfp", "d": "2027-01-08", "t": "21:30", "p": None, "a": None}]}
    monkeypatch.setattr(cm, "rec", lambda s: {"rows": rows.get(s) or []})
    got = {(r["k"], r["d"]): r for r in cm._us_rows()}
    assert not got[("us_nfp", "2027-01-08")].get("off") and got[("us_nfp", "2027-02-05")]["off"]
    assert got[("us_cpi", "2027-01-13")]["t"] == "21:30" and got[("us_cpi", "2027-04-13")]["t"] == "20:30"      # 夏令時間
    assert got[("us_ip", "2027-01-15")]["t"] == "22:15" and ("us_claims", "2027-01-07") not in got
