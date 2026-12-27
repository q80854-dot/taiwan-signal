"""2026-12-27 即時報價跳閘後的恢復：照排程整串跑（主執行緒問狀態 → 並行執行緒送請求）。

test_mis_probe_1223.py 只測單一函式，沒測到「問狀態的人把試探權拿走、送請求的人被擋」。這裡用假的 MIS 與假時鐘，
從熱報價、全市場快照的入口往下跑，不連外。
"""
import ast
import datetime as dt
import pathlib
import threading
import time as real_time
import types

import pytest
import requests

import realtime as rt

DAY = "2026-12-24"
BASE = rt.TZ.localize(dt.datetime(2026, 12, 24, 10, 0, 0))


class _Mis:
    """假的 MIS：ok=True 每檔都回；ok=False 一律逾時。"""

    def __init__(self, clk):
        self.clk, self.ok, self.sent, self.lock = clk, True, [], threading.Lock()

    def get(self, url, params=None, **k):
        chans = params["ex_ch"].split("|")
        with self.lock:
            self.sent.append(len(chans))
        if not self.ok:
            raise requests.ReadTimeout("Read timed out. (read timeout=10.0)")
        hms = rt.now_tpe().strftime("%H:%M:%S")

        class R:
            status_code, headers, text = 200, {"Content-Type": "application/json"}, ""

            def json(self_):
                return {"msgArray": [{"c": e.split("_")[1].split(".")[0], "ex": "tse", "z": "100", "y": "99", "v": "1000",
                                      "t": hms, "d": DAY.replace("-", ""), "o": "99", "h": "101", "l": "98",
                                      "u": "108.9", "w": "89.1"} for e in chans]}

            def close(self_):
                pass
        return R()


@pytest.fixture
def mis(monkeypatch):
    clk = {"t": BASE.timestamp()}
    shim = types.ModuleType("time")
    shim.__dict__.update({k: v for k, v in vars(real_time).items() if not k.startswith("__")})
    shim.time, shim.sleep = (lambda: clk["t"]), (lambda s: None)
    m = _Mis(clk)
    monkeypatch.setattr(rt, "time", shim)
    monkeypatch.setattr(rt, "now_tpe", lambda: dt.datetime.fromtimestamp(clk["t"], rt.TZ))
    monkeypatch.setattr(rt, "_mis_throttle", lambda: None)
    monkeypatch.setattr(rt, "_mis_health", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_read_capped", lambda r, d: r)
    monkeypatch.setattr(rt, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(rt, "_get_session", lambda: m)
    import cnyes_quotes
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: False)
    stats, probe, pool, hot = dict(rt._stats), dict(rt._probe), dict(rt._hot_pool), dict(rt._hot_stats)
    rows, brows = dict(rt._hot_rows), dict(rt._hot_brows)
    rt._probe.update(tid=None, at=0.0)
    rt._hot_pool.update(pairs=[(str(1101 + i), "TSE") for i in range(100)], at=clk["t"], day=DAY)
    yield m
    for cur, old in ((rt._stats, stats), (rt._probe, probe), (rt._hot_pool, pool), (rt._hot_stats, hot),
                     (rt._hot_rows, rows), (rt._hot_brows, brows)):
        cur.clear()
        cur.update(old)


def _half_open(m):
    now = m.clk["t"]
    rt._stats.update(mis_consec_fail=2, mis_breaker_until=now - 1, mis_last_trip_at=now - 301, mis_trips=1)


def test_hot_quotes_recover_on_first_round_after_cooldown(mis):
    _half_open(mis)
    out = rt.hot_refresh([])
    assert out["pub_ok"] == 100                          # 冷卻結束後的第一輪就拿得到
    assert rt._stats["mis_breaker_until"] is None and rt._probe["tid"] is None
    assert out["mis_paused"] is False


def test_hot_quotes_base_list_recovers_too(mis):
    _half_open(mis)
    out = rt.hot_refresh([("2330", "TSE"), ("2317", "TSE")])
    assert out["pub_ok"] == 100 and out["base_ok"] == 2


def test_many_batches_send_one_probe_first(mis):
    """半開時先送一批，成功才展開其餘；失敗就只有那一次請求。"""
    pairs = [(str(1101 + i), "TSE") for i in range(500)]
    _half_open(mis)
    assert len(rt.fetch_mis(pairs, deadline=mis.clk["t"] + 150)) == 500
    assert len(mis.sent) == 10
    mis.sent.clear()
    mis.ok = False
    _half_open(mis)
    assert rt.fetch_mis(pairs, deadline=mis.clk["t"] + 150) == {}
    assert len(mis.sent) == 1 and rt._mis_cooling() and rt._probe["tid"] is None


def test_still_down_then_back(mis):
    """MIS 還沒好：每次冷卻結束只多送一個請求；好了以後下一輪熱報價就恢復。"""
    mis.ok = False
    for _ in range(3):
        _half_open(mis)
        mis.sent.clear()
        assert rt.hot_refresh([])["pub_ok"] == 0
        assert len(mis.sent) == 1 and rt._mis_cooling()
        mis.clk["t"] += 330
        rt._hot_pool["at"] = mis.clk["t"]
    mis.ok = True
    assert rt.hot_refresh([])["pub_ok"] == 100


def test_asking_status_never_takes_the_probe(mis):
    _half_open(mis)
    assert rt._mis_paused() is False and rt._probe["tid"] is None
    rt._stats["mis_breaker_until"] = mis.clk["t"] + 100
    rt._stats["mis_last_trip_at"] = mis.clk["t"]
    assert rt._mis_paused() is True                      # 冷卻中
    _half_open(mis)
    rt._probe.update(tid=-1, at=mis.clk["t"])
    assert rt._mis_paused() is True                      # 別的執行緒正在試探
    rt._probe.update(tid=-1, at=mis.clk["t"] - rt._PROBE_STALE - 1)
    assert rt._mis_paused() is False                     # 試探者太久沒回報，可以接手


def test_only_senders_may_claim_the_probe():
    """_mis_breaker_open 會登記試探權：只有送請求的流程可以呼叫，其他地方一律用 _mis_paused。"""
    src = (pathlib.Path(rt.__file__)).read_text(encoding="utf-8")
    users = set()
    for fn in ast.walk(ast.parse(src)):
        if isinstance(fn, ast.FunctionDef):
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_mis_breaker_open":
                    users.add(fn.name)
    assert users == {"_fetch_batch_inner", "_mis_note_batch_failure", "_fetch_indices_inner"}


def test_empty_probe_does_not_send_the_rest(mis, monkeypatch):
    """試探回空陣列：不知道來源好了沒，其餘批次不送（不增加請求），也放掉試探權。"""
    class Empty:
        def get(self, url, params=None, **k):
            mis.sent.append(1)

            class R:
                status_code, headers, text = 200, {}, ""

                def json(self_):
                    return {"msgArray": []}
            return R()
    monkeypatch.setattr(rt, "_get_session", lambda: Empty())
    pairs = [(str(1101 + i), "TSE") for i in range(500)]
    for kw in ({"deadline": mis.clk["t"] + 150}, {}):
        _half_open(mis)
        mis.sent.clear()
        assert rt.fetch_mis(pairs, **kw) == {}
        assert len(mis.sent) == 1 and rt._probe["tid"] is None


def test_no_deadline_path_recovers_all_batches(mis):
    pairs = [(str(1101 + i), "TSE") for i in range(500)]
    _half_open(mis)
    assert len(rt.fetch_mis(pairs)) == 500 and len(mis.sent) == 10


def test_index_releases_probe_before_slow_backup(mis, monkeypatch):
    """指數試探做完 MIS 那一段就放掉試探權：備援慢的時候，個股批次不會被擋。"""
    import cnyes_quotes
    seen = []
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: seen.append(rt._probe["tid"]) or False)
    mis.ok = False
    _half_open(mis)
    rt.fetch_indices(deadline=mis.clk["t"] + 20)
    assert seen and set(seen) == {None}
