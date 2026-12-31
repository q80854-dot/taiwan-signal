"""盤中 MIS 一次只送一個請求、快照避開整分（12/30）。"""
import re
import threading
import time
from pathlib import Path

import pytest

import realtime as rt

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(rt, "_mis_slot", threading.Semaphore(1))
    monkeypatch.setattr(rt, "_mis_fly", 0)
    monkeypatch.setattr(rt, "_mis_tally", {"day": None, "n": {}})
    monkeypatch.setattr(rt, "_MIS_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(rt, "_mis_last_req", 0.0)
    old = dict(rt._stats)
    rt._stats.update(mis_consec_fail=0, mis_breaker_until=None)
    yield
    rt._stats.clear()
    rt._stats.update(old)


class _R:
    status_code, headers = 200, {"Content-Type": "application/json"}

    def __init__(self, text=None):
        self.text = text if text is not None else "{}"
        self._bad = text is not None

    def json(self):
        if self._bad:
            raise ValueError("x")
        return {"msgArray": [{"c": "2330", "z": "100", "y": "99", "d": "20261230", "t": "10:00:00", "ex": "tse", "v": "1"}]}


def _run(monkeypatch, hot, get, n=3, size=1, deadline=None):
    seen = {"now": 0, "max": 0}
    lk = threading.Lock()

    class S:
        def get(self, *a, **k):
            with lk:
                seen["now"] += 1
                seen["max"] = max(seen["max"], seen["now"])
            try:
                return get()
            finally:
                with lk:
                    seen["now"] -= 1
    monkeypatch.setattr(rt, "hot_window", lambda n=None: hot)
    monkeypatch.setattr(rt, "_get_session", lambda: S())
    ts = [threading.Thread(target=rt._fetch_batch, args=([f"tse_{2330 + i}.tw" for i in range(size)], deadline and time.time() + deadline)) for _ in range(n)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert not any(t.is_alive() for t in ts)
    return seen["max"]


def _slow():
    time.sleep(0.1)
    return _R()


def _sum(busy=None):
    """當日合計 (成功, 失敗)；測試可能剛好跨過 10 秒的分格，要加總再比。busy＝只看重疊或不重疊的。"""
    v = [c for (_, b, _g), c in rt._mis_tally["n"].items() if busy is None or b == busy]
    return sum(x[0] for x in v), sum(x[1] for x in v)


def test_one_request_at_a_time_only_in_session(monkeypatch):
    assert _run(monkeypatch, True, _slow) == 1
    assert rt._mis_fly == 0 and rt._mis_slot.acquire(blocking=False)
    assert _sum() == (3, 0) and "成功" in rt.mis_tally_text() and "重疊" not in rt.mis_tally_text()
    monkeypatch.setattr(rt, "_mis_slot", threading.Semaphore(1))
    assert _run(monkeypatch, False, _slow) > 1                    # 收盤後要全市場，照舊並行


def test_stuck_request_does_not_block_others(monkeypatch):
    """前一個卡住時最多等一小段就照送（到價檢查不能被拖住），並記成重疊。"""
    monkeypatch.setattr(rt, "_MIS_WAIT_PREV", 0.05)

    def stuck():
        time.sleep(0.4)
        return _R()
    t0 = time.time()
    assert _run(monkeypatch, True, stuck, 2) == 2
    assert time.time() - t0 < 0.75 and "（重疊） 成功 1" in rt.mis_tally_text()


def test_deadline_caps_the_wait(monkeypatch):
    monkeypatch.setattr(rt, "hot_window", lambda n=None: True)
    a = rt._MisFlight()
    t0 = time.time()
    b = rt._MisFlight(time.time() + 0.05)
    assert a.held and not b.held and time.time() - t0 < 1
    b.close(), a.close()
    assert rt._MisFlight().held


def test_failures_release_and_are_logged(monkeypatch, caplog):
    assert _run(monkeypatch, True, lambda: _R("abc"), 1) == 1
    assert rt._mis_fly == 0 and rt._mis_slot.acquire(blocking=False)
    assert "內容 3 字" in caplog.text and _sum()[1] == 2


def test_snapshot_starts_off_the_minute():
    s = (ROOT / "app.py").read_text(encoding="utf8")
    assert re.search(r'job_intraday_snapshot, CronTrigger\(hour="9-13", minute="\*/5", second=22', s)


def test_index_request_is_counted(monkeypatch):
    class S:
        def get(self, *a, **k):
            r = _R()
            r.json = lambda: {"msgArray": []}
            return r
    monkeypatch.setattr(rt, "hot_window", lambda n=None: True)
    monkeypatch.setattr(rt, "_get_session", lambda: S())
    rt._fetch_indices_inner(fallback=False)
    assert _sum() == (1, 0) and rt._mis_fly == 0


def test_big_batches_queue_instead_of_piling_up(monkeypatch):
    """大批次卡住時後面的不疊上去：等得到就接著送，期限內等不到就不送，也不算失敗。"""
    monkeypatch.setattr(rt, "_MIS_WAIT_PREV", 0.05)

    def stuck():
        time.sleep(0.4)
        return _R()
    assert _run(monkeypatch, True, stuck, 2, size=50, deadline=3) == 1
    assert _sum() == (2, 0) and "大批 成功" in rt.mis_tally_text()
    n = rt._stats.get("mis_busy_skip", 0)
    def longer():
        time.sleep(1.8)
        return _R()
    assert _run(monkeypatch, True, longer, 2, size=50, deadline=1.4) == 1      # 剩不到 1 秒就不送，所以期限要大於 1 秒
    assert rt._stats["mis_busy_skip"] == n + 1 and rt._stats["mis_consec_fail"] == 0
    assert rt._mis_fly == 0 and rt._mis_slot.acquire(blocking=False)


def test_one_stall_is_one_failure(monkeypatch):
    """一次卡頓只記一次失敗，不會因為後面疊上去的請求一起逾時而跳閘；下一輪再失敗才跳。"""
    import requests

    class S:
        def get(self, *a, **k):
            time.sleep(0.3)
            raise requests.ReadTimeout("x")
    monkeypatch.setattr(rt, "hot_window", lambda n=None: True)
    monkeypatch.setattr(rt, "_get_session", lambda: S())
    part = [f"tse_{2330 + i}.tw" for i in range(50)]
    end = time.time() + 1.25                   # 前一批失敗後剩不到 1 秒：後面的都不再送
    ts = [threading.Thread(target=rt._fetch_batch, args=(part, None if i == 0 else end)) for i in range(3)]
    ts[0].start(), time.sleep(0.05), [t.start() for t in ts[1:]]
    [t.join(20) for t in ts]
    assert rt._stats["mis_consec_fail"] <= 1 and not rt._stats.get("mis_breaker_until")


def test_price_check_is_not_held_by_a_stuck_batch(monkeypatch):
    monkeypatch.setattr(rt, "_MIS_WAIT_PREV", 0.05)
    monkeypatch.setattr(rt, "hot_window", lambda n=None: True)
    a, t0 = rt._MisFlight(None, 50), time.time()
    b = rt._MisFlight(None, 1)
    assert a.held and not b.skip and time.time() - t0 < 1
    b.close(), a.close()
