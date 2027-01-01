"""1/1 期交所 OpenAPI 直接拒絕連線（403 拒絕頁，不是驗證頁）：被拒一次就停，不逐項重試；休市日手上已是最新就不問。"""
from datetime import datetime
from types import SimpleNamespace

import pytest

import taifex as T

WHO = [w for _k, w in T._HIST_WHO]
PAGE = b"<!DOCTYPE html><title>Attention Required! | Cloudflare</title>Sorry, you have been blocked"


def _resp(code=403, body=PAGE, headers=None):
    return SimpleNamespace(status_code=code, content=body, headers=headers or {"server": "cloudflare"}, json=lambda: [{"a": 1}])


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    saved = {}
    monkeypatch.setattr(T.block_cooldown, "_save", lambda st, key: saved.update({key: dict(st)}))
    monkeypatch.setattr(T, "_api_block", {"until": 0.0, "since": None, "n": 0, "loaded": True})
    monkeypatch.setattr(T, "_web_block", {"until": 0.0, "since": None, "n": 0, "loaded": True})
    monkeypatch.setattr(T.time, "sleep", lambda s: pytest.fail("被拒之後不應等一下再重試"))
    return saved


def test_one_refusal_stops_all_four_items(monkeypatch, clean):
    asked = []
    monkeypatch.setattr(T.requests, "get", lambda url, **k: asked.append(url) or _resp())
    out = {"errors": []}
    for key, path, fn in T._KEYS:
        T._from_openapi(key, path, fn, out)
    assert len(asked) == 1 and len(out["errors"]) == 4
    assert clean[T._API_BLOCK_META]["until"] > T.time.time() + 25 * 60, "停問時間要存起來，重新部署後不會又去敲"


@pytest.mark.parametrize("code", [403, 429])
def test_website_refusal_also_cools_down(monkeypatch, code):
    asked = []
    monkeypatch.setattr(T.requests, "post", lambda url, **k: asked.append(url) or _resp(code))
    day = datetime(2026, 12, 31)
    with pytest.raises(T.Blocked):
        T.fetch_futures_web(day)
    with pytest.raises(T.Cooling):
        T.fetch_futures_web(day)
    assert len(asked) == 1


def test_only_real_data_clears_the_cooldown(monkeypatch):
    T._api_block.update(until=1.0, since=T.time.time(), n=2)
    for body, js in ((b"<html>maintenance</html>", None), (b"[]", []), (b"busy", None)):
        r = _resp(200, body)
        r.json = (lambda j=js: j) if js is not None else (lambda: (_ for _ in ()).throw(ValueError("x")))
        monkeypatch.setattr(T.requests, "get", lambda url, r=r, **k: r)
        try:
            T._get("/x", tries=1)
        except RuntimeError:
            pass
        assert T._api_block["n"] == 2, body
    monkeypatch.setattr(T.requests, "get", lambda url, **k: _resp(200, b'[{"a":1}]'))
    assert T._get("/x", tries=1) == [{"a": 1}] and T._api_block["n"] == 0


def _held(day="2026-12-31", **kw):
    return {"futures": {"date": day, "items": {w: {} for w in WHO}},
            "options": {w: {"call_net_oi": 1, "put_net_oi": 2} for w in WHO}, "options_date": day,
            "pcr": [{"date": day}], "large": {"date": day}, "fetched_at": T.time.time(), "stale": [], **kw}


@pytest.fixture()
def days(monkeypatch):
    monkeypatch.setattr(T, "_trading", lambda d: d.strftime("%Y-%m-%d") in ("2026-12-30", "2026-12-31", "2027-01-04"))
    monkeypatch.setattr(T, "_pcr_date", lambda p: p[0]["date"] if p else "")


def test_closed_day_with_latest_data_does_not_ask(monkeypatch, days):
    monkeypatch.setattr(T, "_tpe_now", lambda: datetime(2027, 1, 1, 8, 45))
    monkeypatch.setattr(T, "fetch_taifex", lambda: pytest.fail("休市日手上已是最新，不應再問"))
    v = _held()
    T._cache.update(v=v, ts=0.0)
    assert T.get_taifex(force=True) is v


@pytest.mark.parametrize("now,kw", [
    (datetime(2027, 1, 1, 8, 45), {"day": "2026-12-30"}),                       # 休市但還缺最新一天
    (datetime(2027, 1, 1, 8, 45), {"fetched_at": 0}),                           # 太久沒問過
    (datetime(2027, 1, 4, 8, 45), {}),                                          # 交易日照舊
])
def test_otherwise_still_asks(monkeypatch, days, now, kw):
    monkeypatch.setattr(T, "_tpe_now", lambda: now)
    T._cache.update(v=_held(**kw), ts=0.0)
    assert not T._rest_enough()


def test_refused_on_trading_morning_saves_the_try_for_the_afternoon(monkeypatch, days):
    now = [datetime(2027, 1, 4, 8, 45)]
    monkeypatch.setattr(T, "_tpe_now", lambda: now[0])
    T._cache.update(v=_held(), ts=0.0)
    T._api_block.update(n=1, since=1.0, until=2.0)
    assert T._rest_enough(), "早上手上已是最新、對方又在拒絕：不問"
    now[0] = datetime(2027, 1, 4, 15, 1)
    assert not T._rest_enough(), "三點後要拿當天的，照常去問"


def test_log_says_kept_when_nothing_was_fetched():
    now = T.time.time()
    assert T.outcome_text({"stale": [], "fetched_at": now}, "2026-12-31") == "目前為 2026-12-31"
    assert "沿用" in T.outcome_text({"stale": ["futures", "pcr"], "fetched_at": now}, "2026-12-31")
    assert "沒有重抓" in T.outcome_text({"stale": [], "fetched_at": now - 3600}, "2026-12-31")
    assert "None" not in T.outcome_text({"stale": []}, None)


@pytest.mark.parametrize("hhmm,n,want", [((10, 0), 9, 305 * 60), ((14, 50), 0, 15 * 60), ((9, 0), 0, 30 * 60), ((15, 10), 9, 6 * 3600)])
def test_cooldown_never_covers_publication_time(monkeypatch, days, hhmm, n, want):
    monkeypatch.setattr(T, "_tpe_now", lambda: datetime(2027, 1, 4, *hhmm))
    st = {"until": T.time.time() - 1, "since": 1.0, "n": n}
    assert T.refused(st, "k") == want and abs(st["until"] - T.time.time() - want) < 5


@pytest.mark.parametrize("part", ["futures", "put", "pcr", "large"])
def test_partial_data_is_not_enough(part):
    v = _held()
    if part == "futures":
        v["futures"]["items"].pop(WHO[1])
    elif part == "put":
        v["options"][WHO[0]].pop("put_net_oi")
    else:
        v[part] = {}
    assert T._complete(_held()) and not T._complete(v)
