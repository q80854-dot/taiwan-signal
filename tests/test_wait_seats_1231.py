"""2026-12-31：等外部來源的網頁請求最多占一半處理位置，其餘先回「讀取中」，一般頁面不被拖住。"""
import threading
import time

import pytest

import app as appmod
import req_budget as rb


@pytest.fixture
def hang(monkeypatch):
    monkeypatch.setattr(rb, "SCALE", 1.0)
    ev = threading.Event()
    yield ev
    ev.set()
    for _ in range(100):
        if not rb.status()["inflight"]:
            break
        time.sleep(0.02)


def _go(n, ev, budget, web=True, tag="instrument:s"):
    took, bar = [], threading.Barrier(n)

    def one(i):
        def call():
            bar.wait()
            t = time.monotonic()
            try:
                rb.run(f"{tag}{i}", lambda: ev.wait(10), budget)
            except rb.Pending:
                pass
            took.append(time.monotonic() - t)
        if web:
            with appmod.app.test_request_context("/api/instruments/1101"):
                call()
        else:
            call()
    th = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    [t.start() for t in th]
    [t.join(15) for t in th]
    return sorted(took)


def test_only_half_of_the_threads_may_wait(hang):
    assert rb.WAIT_SEATS * 2 <= 12
    took = _go(10, hang, 1.5)
    assert sum(t < 1.0 for t in took) == 10 - rb.WAIT_SEATS, took     # 超過的很快就先回應
    assert sum(t >= 1.4 for t in took) == rb.WAIT_SEATS, took         # 位置內的照舊等滿
    assert rb._WAITING == 0                                          # 位置一定歸還
    assert rb.status()["crowded"] >= 4


def test_background_job_still_finishes_for_the_early_answer(hang):
    hang.set()                                                       # 來源很快就有：不受影響，全部拿到結果
    took = _go(10, hang, 5, tag="instrument:ok")
    assert max(took) < 2 and rb._WAITING == 0


def test_schedules_and_scans_are_not_limited(hang):
    took = _go(9, hang, 0.8, web=False, tag="instrument:bg")
    assert min(took) >= 0.75, took


def test_shared_data_is_not_limited(hang):
    """一個人剛重啟時打開總覽就會同時要十幾份共用資料，不可以因此提早看到讀取失敗。"""
    took = _go(9, hang, 0.8, tag="twse_index_history:")
    assert min(took) >= 0.75, took


def test_pages_reading_a_stock_retry_by_themselves():
    from pathlib import Path
    d = Path(__file__).resolve().parents[1] / "templates" / "dashboard"
    for f in ("33-signals-holdings.js", "35e-kline-compare.js", "36a-compare.js"):
        t = (d / f).read_text(encoding="utf-8")
        assert "rsWait('/api/instruments/'" in t and "rsJson('/api/instruments/'" not in t, f


def test_seat_is_returned_when_the_source_raises(hang):
    with appmod.app.test_request_context("/api/x"):
        with pytest.raises(ValueError):
            rb.run("instrument:boom", lambda: (_ for _ in ()).throw(ValueError("x")), 2)
    assert rb._WAITING == 0


def test_cold_stocks_do_not_block_shared_sources(hang):
    """6 檔以上的個股同時卡住時，大家共用的資料仍然馬上抓得到。"""
    for i in range(12):
        rb.start(f"instrument:z{i}", lambda: hang.wait(10))
    t = time.monotonic()
    assert rb.run("market_extras_flags", lambda: "ok", 3) == "ok"
    assert time.monotonic() - t < 1


def test_stock_page_does_not_take_shared_heavy_slots(monkeypatch):
    import protect
    from flask import g

    class Never:
        def acquire(self, timeout=None):
            return False
    monkeypatch.setattr(protect, "_sem", Never())
    monkeypatch.setattr(protect, "_ttl", lambda *a: None)
    with appmod.app.test_request_context("/api/instruments/1101"):
        assert protect.after_auth_guard() is None and not getattr(g, "_pc_sem", False)
    with appmod.app.test_request_context("/api/news/market"):
        assert protect.after_auth_guard().status_code == 503
    assert protect._is_heavy("/api/instruments/1101")           # 每 IP 每分鐘的次數上限照舊


def test_queue_of_cold_stocks_is_bounded(hang, monkeypatch):
    monkeypatch.setattr(rb, "STOCK_QUEUE_MAX", 2)
    for i in range(6 + 2):
        rb.start(f"instrument:q{i}", lambda: hang.wait(10))
    with pytest.raises(rb.Pending):
        rb.run("instrument:q99", lambda: "x", 5)
    assert not rb.running("instrument:q99")                      # 沒有排進去，稍後再查時才排
    assert rb.run("market_extras_flags", lambda: "ok", 3) == "ok"


def test_retry_schedule_stays_under_the_per_minute_limit():
    """一次比較 4 檔、每檔都要再查到底，也不超過每 IP 每分鐘的重端點上限。"""
    import re
    from pathlib import Path

    import protect
    t = (Path(__file__).resolve().parents[1] / "templates/dashboard/31-search.js").read_text(encoding="utf-8")
    gap = [int(x) for x in re.search(r"const RS_GAP=\[([\d,]+)\]", t).group(1).split(",")]
    assert (len(gap) + 1) * 4 <= protect.HEAVY_LIMIT and 35 <= sum(gap) <= 45
