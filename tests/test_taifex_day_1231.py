"""2026-12-31：期交所四項都要當天拿到。OpenAPI 隔天清晨才換日，網站下載檔當天 15:00 後就有。"""
from datetime import datetime
from types import SimpleNamespace

import pytest

import freshness
import taifex as T
from crawler import history, incidents, ledger, monitor

DAY, OLD = "2026-12-31", "2026-12-30"
OPT = ("日期,商品名稱,買賣權別,身份別,買方未平倉口數,賣方未平倉口數,未平倉口數買賣淨額\n"
       + "".join(f"2026/12/31,臺指選擇權,{cp},{w},9,2,{v}\n" for cp, w, v in (("CALL", "外資及陸資", 11), ("PUT", "外資及陸資", 7))))
PCR = ("日期,賣權成交量,買權成交量,買賣權成交量比率%,賣權未平倉量,買權未平倉量,買賣權未平倉量比率%\n"
       "2026/12/31,10,20,50.00,30,40,75.00,\n2026/12/30,10,20,50.00,30,50,60.00,\n")
LARGE = ("日期,商品(契約),商品名稱(契約名稱),到期月份(週別),交易人類別,前五大交易人買方,前五大交易人賣方,前十大交易人買方,前十大交易人賣方,全市場未沖銷部位數\n"
         "2026/12/31,TX     ,臺股期貨,202701  ,0,1,1,1,1,1\n2026/12/31,TX     ,臺股期貨,999999  ,0,50,20,70,30,200\n")
BODY = {"callsAndPuts": OPT, "pcRatio": PCR, "largeTrader": LARGE}


def _held(date=OLD):
    return {"futures": {"date": date, "items": {"投信": {"equiv_net_oi": 1}}, "v": T.FUT_V}, "options": {"投信": {"call_net_oi": 1}},
            "options_date": date, "pcr": [{"date": date, "oi_ratio": 60.0, "vol_ratio": 50.0}], "large": {"date": date, "top5_net": 1}}


@pytest.fixture()
def net(monkeypatch):
    calls = {"api": [], "web": []}
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, *a: d.weekday() <= 4)
    monkeypatch.setattr(T, "_tpe_now", lambda: datetime(2026, 12, 31, 15, 24))
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": _held()})
    monkeypatch.setattr(T, "_web_block", {"until": 0.0, "since": None, "n": 0, "loaded": True})
    monkeypatch.setattr(T.block_cooldown, "clear", lambda *a, **k: None)
    monkeypatch.setattr(T, "_open_data", lambda *a: None)
    monkeypatch.setattr(T, "fetch_futures_web", lambda day=None: calls["web"].append("fut") or _held(day.strftime("%Y-%m-%d"))["futures"])

    def post(url, data=None, **k):
        calls["web"].append(url.rsplit("/", 1)[1])
        calls["last"] = data
        return SimpleNamespace(status_code=200, headers={}, content=next(v for w, v in BODY.items() if w in url).encode("cp950"))
    monkeypatch.setattr(T.requests, "post", post)
    monkeypatch.setattr(T, "_get", lambda p: calls["api"].append(p) or [])
    return calls


def test_all_four_come_from_the_website_on_the_same_day(net):
    out = T.merge_keep_last(T.fetch_taifex(), _held())
    assert T.pending(out) == [] and out["stale"] == []
    assert net["api"] == [], "手上是前一天的，當天不會更新的入口就不問"
    assert out["options"]["外資及陸資"] == {"call_net_oi": 11.0, "put_net_oi": 7.0}
    assert [p["date"] for p in out["pcr"]] == [OLD, DAY] and out["pcr"][-1]["oi_ratio"] == 75.0
    assert out["large"]["top5_net"] == 30 and out["large"]["market_oi"] == 200, "採用全部月份那一列"


def test_today_in_hand_is_not_asked_again(net, monkeypatch):
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": _held(DAY)})
    out = T.merge_keep_last(T.fetch_taifex(), _held(DAY))
    assert net["api"] == net["web"] == [] and out["stale"] == [] and T.pending(out) == []


def test_finmind_futures_still_wait_for_the_official_one(net, monkeypatch):
    v = _held(DAY)
    v["futures"]["source"] = "finmind"
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": v})
    assert T.pending() == ["futures"]
    T.fetch_taifex()
    assert net["web"] == ["fut"]


def test_not_published_keeps_yesterday_and_its_date(net, monkeypatch):
    monkeypatch.setitem(BODY, "callsAndPuts", OPT.splitlines()[0] + "\n")
    monkeypatch.setitem(BODY, "largeTrader", "<html>查無資料</html>")
    monkeypatch.setitem(BODY, "pcRatio", "\n".join([PCR.splitlines()[0], PCR.splitlines()[2]]) + "\n")
    out = T.merge_keep_last(T.fetch_taifex(), _held())
    assert out["options_date"] == OLD and out["large"]["date"] == OLD and T._pcr_date(out["pcr"]) == OLD
    assert set(T.pending(out)) == {"options", "pcr", "large"} and len(net["api"]) == 3, "網站沒有才問 OpenAPI"


def test_website_challenge_stops_the_other_requests(net, monkeypatch):
    def post(url, **k):
        net["web"].append(url)
        T._web_block["until"] = T.time.time() + 600
        return SimpleNamespace(status_code=403, headers={"cf-mitigated": "challenge"}, content=b"Just a moment")
    monkeypatch.setattr(T.block_cooldown, "hit", lambda *a, **k: 600)
    monkeypatch.setattr(T.requests, "post", post)
    T.fetch_taifex()
    assert len([w for w in net["web"] if w != "fut"]) == 1


def test_morning_reads_openapi_and_leaves_the_website_alone(net, monkeypatch):
    monkeypatch.setattr(T, "_tpe_now", lambda: datetime(2027, 1, 4, 8, 0))
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": _held("2027-01-01")})      # 1/1 當成交易日，手上已是最新
    T.fetch_taifex()
    assert len(net["api"]) == 4 and [w for w in net["web"] if w != "fut"] == []


def test_poll_goes_on_until_all_four_arrive(net, monkeypatch):
    v = _held(DAY)
    v["large"]["date"] = OLD
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": v})
    assert T.pending() == ["large"]
    st = {"items": [{"key": k, "status": "ok", "date": DAY, "expected": DAY} for k, *_ in freshness.DATASETS]}
    monkeypatch.setattr(freshness, "status", lambda *a, **k: st)
    monkeypatch.setattr(freshness, "_last_try", {})
    monkeypatch.setattr(freshness, "_inflight", {})
    monkeypatch.setattr(freshness, "now_tpe", lambda: datetime(2026, 12, 31, 15, 40, tzinfo=freshness.TZ_TPE))
    got = []
    monkeypatch.setattr(T, "get_taifex", lambda force=False: got.append(force) or v)
    monkeypatch.setattr(T, "update_hist", lambda *a, **k: None)
    freshness.job_poll()
    assert got == [True]
    v["large"]["date"] = DAY
    monkeypatch.setattr(freshness, "_last_try", {})
    freshness.job_poll()
    assert got == [True]


@pytest.mark.parametrize("now, held, waiting", [
    (datetime(2026, 12, 31, 15, 10), OLD, True),      # 剛過公布時間：還不算晚
    (datetime(2026, 12, 31, 16, 45), OLD, False),     # 超過 16:30 還是舊的：照列
    (datetime(2026, 12, 31, 16, 45), DAY, True),
])
def test_old_date_is_a_task_only_when_we_are_late(net, monkeypatch, now, held, waiting):
    monkeypatch.setattr(T, "_tpe_now", lambda: now)
    monkeypatch.setattr(T, "_cache", {"ts": 0.0, "v": _held(held)})
    t = 1_798_700_000.0
    monkeypatch.setattr(ledger, "failbook", lambda: {"taifex_large|taifex_openapi|stale": {
        "n": 133, "first": t - 9e4, "last": t - 60, "days": [OLD, DAY], "err": None}})
    monkeypatch.setattr(history, "recent", lambda item: [])
    incidents.reset()
    x = incidents.build(t, {"rings": {}, "last": {}, "inflight": []}, {}, monitor._tx_current())[0]
    assert (x["state"] == "waiting" and x["hidden"]) is waiting
    incidents.reset()


def test_data_card_names_what_is_late(monkeypatch):
    import ops_center as oc
    import source_health
    monkeypatch.setattr(oc, "_freshness_status", lambda ctx: {"items": [
        {"key": "inst", "name": "三大法人", "status": "late", "date": OLD, "expected": DAY}, {"key": "taifex", "name": "期交所", "status": "ok", "date": DAY, "expected": DAY}]})
    monkeypatch.setattr(source_health, "snapshot", lambda *a, **k: {"sources": [{"name": "某來源", "host": "h", "state": "warn"}], "counts": {"warn": 1}})
    c = {"facts": []}
    oc.card_data(c, {})
    assert c["state"] == "warn" and "三大法人" in c["note"] and "某來源" in c["note"] and "期交所" not in c["note"]
