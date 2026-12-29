"""12/29 資料引擎：盤中 MIS 省量抽樣、熱報價隔輪、櫃買同時連線上限與等待秒數。"""
import threading
import time
from datetime import datetime

import pytest
import requests

import cnyes_quotes
import realtime
import req_budget
import scheduled_jobs as sj
from engine import client

DAY = "2026-12-29"
UNI = [(f"{1000 + i}", "TSE") for i in range(1000)]


def _at(h, m, s=5):
    return realtime.TZ.localize(datetime(2026, 12, 29, h, m, s))


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("MIS_SNAPSHOT_BATCHES", raising=False)
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n: True)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    realtime._mis_rot.update(day=None, i=0)
    client.reset()
    yield
    client.reset()


def test_sample_covers_everything_once_per_lap():
    k = realtime.MIS_SAMPLE_DEFAULT * realtime.BATCH
    seen = []
    for _ in range(len(UNI) // k):
        got = realtime.mis_sample(UNI, _at(10, 0))
        assert len(got) == k
        seen += got
    assert sorted(seen) == sorted(UNI)                       # 走一圈剛好每檔一次
    assert len(realtime.mis_sample(UNI[:k], _at(10, 0))) == k


@pytest.mark.parametrize("h,m", [(8, 59), (13, 25), (13, 30), (13, 40)])
def test_outside_continuous_trading_asks_for_all(h, m):
    assert realtime.mis_sample(UNI, _at(h, m)) == UNI        # 收盤定案日 K 要全市場


def test_switch_and_bad_value(monkeypatch):
    monkeypatch.setenv("MIS_SNAPSHOT_BATCHES", "0")
    assert realtime.mis_sample(UNI, _at(10, 0)) == UNI
    monkeypatch.setenv("MIS_SNAPSHOT_BATCHES", "x")
    assert realtime.mis_sample_batches() == realtime.MIS_SAMPLE_DEFAULT


def test_rotation_waits_while_mis_is_paused(monkeypatch):
    a = realtime.mis_sample(UNI, _at(10, 0))
    realtime._mis_rot.update(day=None, i=0)
    monkeypatch.setattr(realtime, "_mis_cooling", lambda: True)
    assert realtime.mis_sample(UNI, _at(10, 0)) == a
    assert realtime.mis_sample(UNI, _at(10, 5)) == a         # 沒送出去的那一段，恢復後還會要到


def test_backup_trouble_means_full_mis(monkeypatch):
    st = {"last_mode": "ok", "blocked_until": None, "last_n": 9, "last_req": 10}
    monkeypatch.setattr(realtime, "now_tpe", lambda: _at(10, 0))
    monkeypatch.setattr(cnyes_quotes, "status", lambda: st)
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setattr(realtime, "_demoted", lambda k: False)
    assert realtime._cn_ready()
    for bad in ({"last_mode": "stopped"}, {"blocked_until": 9e9}):
        monkeypatch.setattr(cnyes_quotes, "status", lambda bad=bad: {**st, **bad})
        assert not realtime._cn_ready()
    monkeypatch.setattr(cnyes_quotes, "status", lambda: st)
    monkeypatch.setattr(realtime, "_demoted", lambda k: True)
    assert not realtime._cn_ready()


def test_opening_round_is_not_mistaken_for_a_broken_backup(monkeypatch):
    """開盤第一輪：鉅亨上一輪每檔都還停在前一日（正常），不可因此退回全市場都向 MIS 要。"""
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setattr(cnyes_quotes, "_blocked", lambda: False)
    monkeypatch.setattr(realtime, "_demoted", lambda k: False)
    monkeypatch.setattr(cnyes_quotes, "_get", lambda sess, syms, end=None: [s.split(":")[1] for s in syms])
    monkeypatch.setattr(cnyes_quotes, "parse_row", lambda x, today: {"code": x, "date": "2026-12-28", "price": 9.0, "volume_lots": 3})
    monkeypatch.setattr(realtime, "now_tpe", lambda: _at(9, 2))
    assert cnyes_quotes.fetch({"2001": "OTC", "2002": "OTC"}, DAY, time.time() + 30) == {}
    assert cnyes_quotes._stats["last_mode"] == "ok" and realtime._cn_ready()
    monkeypatch.setattr(realtime, "now_tpe", lambda: _at(9, 20))
    assert not realtime._cn_ready()                          # 開盤 20 分鐘還全是昨天的：不能當主要來源


@pytest.mark.parametrize("ready,want", [(True, 200), (False, 1000)])
def test_snapshot_asks_only_the_sample_when_backup_is_ready(monkeypatch, ready, want):
    asked = []
    monkeypatch.setattr(realtime, "now_tpe", lambda: _at(10, 0))
    monkeypatch.setattr(realtime, "fetch_mis", lambda p, deadline=None, raw=None: asked.extend(p) or {})
    monkeypatch.setattr(realtime, "fetch_indices", lambda deadline=None: {})
    monkeypatch.setattr(realtime, "_official_prev_closes", lambda u, d: {})
    monkeypatch.setattr(realtime, "_cn_ready", lambda: ready)
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setattr(cnyes_quotes, "fetch", lambda want, today, deadline: {})
    monkeypatch.setattr(realtime, "_fugle_fill", lambda *a, **k: ({}, {"checked": 0, "bad": 0}))
    import yahoo_quotes
    monkeypatch.setattr(yahoo_quotes, "enabled", lambda: False)
    monkeypatch.setattr(realtime, "_cn_fut", None)
    snap = realtime.snapshot([{"code": c, "market": m} for c, m in UNI])
    assert len(asked) == want and snap["n_mis_req"] == want and snap["n_req"] == 1000


class _Busy:
    def done(self):
        return False


def _hot(monkeypatch, sec, ready=True, busy=False):
    calls = []
    monkeypatch.setattr(realtime, "_cn_fut", _Busy() if busy else None)

    def part(pairs, st0, t0, today, cn_dl, mis_dl=None, use_mis=True, locked_ok=False):
        calls.append(("alert" if locked_ok else pairs[0][0], use_mis))
        return {}, {"cnyes": 0, "cnyes_skip": None}
    monkeypatch.setattr(realtime, "now_tpe", lambda: _at(10, 0, sec))
    monkeypatch.setattr(realtime, "_hot_part", part)
    monkeypatch.setattr(realtime, "_cn_ready", lambda: ready)
    monkeypatch.setitem(realtime._hot_pool, "pairs", [("1001", "TSE")])
    realtime.hot_refresh(base=[("1002", "TSE")], alerts=lambda have: [("1003", "TSE")])
    return dict(calls)


def test_hot_lists_ask_mis_once_a_minute_but_alerts_every_round(monkeypatch):
    assert _hot(monkeypatch, 15)["1001"] is True
    r = _hot(monkeypatch, 45)
    assert r["1001"] is False and r["1002"] is False and r["alert"] is True       # 到價判斷不省
    assert _hot(monkeypatch, 45, ready=False)["1001"] is True                      # 備援不可用：照舊每輪問
    assert _hot(monkeypatch, 45, busy=True)["1001"] is True                        # 備援正忙：不讓這一輪沒有來源


def test_low_check_uses_what_was_asked(monkeypatch):
    base = {"n_ok": 900, "n_req": 1000, "coverage": 0.9, "coverage_mis": 0.2, "n_mis_req": 200}
    monkeypatch.setitem(sj._MIS_LOW, "streak", 0)
    sj._mis_low_check({**base, "n_mis_today": 190}, _at(10, 0))
    assert sj._MIS_LOW["streak"] == 0
    sj._mis_low_check({**base, "n_mis_today": 0}, _at(10, 5))
    assert sj._MIS_LOW["streak"] == 1
    sj._mis_low_check({**base, "n_mis_req": 1000, "n_mis_today": 190}, _at(10, 10))
    assert sj._MIS_LOW["streak"] == 2


def test_cnyes_idle_codes_are_only_observed(monkeypatch):
    rows = {"2001": {"date": DAY, "price": 10.0, "volume_lots": 5}, "2002": {"date": "2026-12-28", "price": 9.0, "volume_lots": 3}}
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setattr(cnyes_quotes, "_blocked", lambda: False)
    monkeypatch.setattr(cnyes_quotes, "_get", lambda sess, syms, end=None: [s.split(":")[1] for s in syms])
    monkeypatch.setattr(cnyes_quotes, "parse_row", lambda x, today: dict(rows[x], code=x))
    out = cnyes_quotes.fetch({"2001": "OTC", "2002": "OTC"}, DAY, time.time() + 30)
    assert set(out) == {"2001"} and cnyes_quotes.last_idle["codes"] == {"2002"}


TP = "https://www.tpex.org.tw/openapi/v1/"


def test_tpex_never_more_than_two_at_once(monkeypatch):
    now, peak, lk = [0], [0], threading.Lock()

    def slow(url, **k):
        with lk:
            now[0] += 1
            peak[0] = max(peak[0], now[0])
        time.sleep(0.05)
        with lk:
            now[0] -= 1
        r = requests.Response()
        r.status_code, r._content = 200, b"[]"
        return r
    monkeypatch.setattr(requests, "get", slow)
    ts = [threading.Thread(target=client.get, args=(TP + f"x{i}",), kwargs={"timeout": 5}) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert peak[0] == client.HOST_SLOTS["www.tpex.org.tw"]


def test_slot_is_returned_after_errors_and_not_held_while_waiting(monkeypatch):
    held = []

    def boom(url, **k):
        raise requests.ConnectTimeout("x")
    monkeypatch.setattr(requests, "get", boom)
    monkeypatch.setattr(client.time, "sleep", lambda s: held.append(client._slots["www.tpex.org.tw"]._value))
    for _ in range(4):
        with pytest.raises(requests.ConnectTimeout):
            client.get(TP + "a", timeout=5, tries=2)
    assert held == [2] * 4 and client._slots["www.tpex.org.tw"]._value == 2


def test_only_background_waits_longer_for_tpex(monkeypatch):
    seen = []

    def ok(url, **k):
        seen.append(k["timeout"])
        r = requests.Response()
        r.status_code, r._content = 200, b"[]"
        return r
    monkeypatch.setattr(requests, "get", ok)
    client.get(TP + "a", timeout=10)
    client.get(TP + "a", timeout=(3, 40))
    client.get("https://openapi.twse.com.tw/v1/a", timeout=10)
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    client.get(TP + "a", timeout=10)
    assert seen == [(10, 30.0), (3, 40), 10, 10]
