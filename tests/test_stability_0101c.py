"""2027-01-01 穩定度：慢滴流有總時間上限、自我重啟不被卡住的工作拖住、一次短暫斷線會再問一次。"""
import socket
import subprocess
import sys
import threading
import time

import pytest
import requests

from engine import client, lastfile


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    client.reset()
    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    yield
    client.reset()


@pytest.fixture
def drip():
    """接受連線後每 0.1 秒吐 1 個位元組，永遠不會讓讀取逾時。"""
    srv, stop = socket.create_server(("127.0.0.1", 0)), threading.Event()

    def one(c):
        try:
            c.recv(65536)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 500000\r\n\r\n[")
            while not stop.wait(0.1):
                c.sendall(b" ")
        except OSError:
            pass
        finally:
            c.close()

    def loop():
        while True:
            try:
                c = srv.accept()[0]
            except OSError:
                return
            threading.Thread(target=one, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    yield f"http://127.0.0.1:{srv.getsockname()[1]}/x"
    stop.set()
    srv.close()


def test_slow_drip_is_cut_off_for_plain_requests_get(drip, monkeypatch):
    import source_health as sh
    import urllib3

    def get(url, timeout=None, stream=False, **k):        # conftest 擋掉所有對外連線，這裡直接連本機伺服器
        r = requests.Response()
        r.status_code, r.url = 200, url
        r.raw = urllib3.PoolManager().request("GET", url, timeout=timeout, preload_content=False, retries=False)
        if not stream:
            r.content
        return r
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", requests.post)
    monkeypatch.setattr(requests, "_sh_installed", False, raising=False)
    monkeypatch.setattr(sh, "_installed", False)
    monkeypatch.setattr(sh, "_total_for", lambda t: 1.0)
    sh.install()
    t0 = time.monotonic()
    with pytest.raises(client.Stopped) as e:
        requests.get(drip, timeout=5)
    assert e.value.kind == "deadline" and time.monotonic() - t0 < 4


def test_total_is_never_shorter_than_what_the_caller_waits():
    import source_health as sh
    assert sh._total_for(None) == sh._total_for(15) == sh._total_for((5, 15)) == sh.TOTAL_S >= 90
    assert sh._total_for((5, 300)) == 360


def test_self_restart_does_not_wait_for_a_stuck_job():
    """worker_exit 之後還有不會結束的執行緒：自我重啟時限期結束，一般部署照舊等。"""
    code = ("import importlib.util,sys,threading,time,types\n"
            "sj=types.ModuleType('scheduled_jobs'); sj._self_restart=%s; sys.modules['scheduled_jobs']=sj\n"
            "T=threading.Timer; threading.Timer=lambda s,f,a=(),k=None: T(0.3,f,a,k)\n"
            "sp=importlib.util.spec_from_file_location('gc','gunicorn.conf.py'); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)\n"
            "threading.Thread(target=time.sleep,args=(4,)).start()\n"
            "m.worker_exit(None,object())\n")
    took = []
    for flag in ("True", "False"):
        t0 = time.monotonic()
        subprocess.run([sys.executable, "-c", code % flag], timeout=30, check=False)
        took.append(time.monotonic() - t0)
    assert took[0] < 3 < 3.9 < took[1]


TPEX = "https://www.tpex.org.tw/openapi/v1/x"


@pytest.mark.parametrize("err", [requests.ConnectionError("reset"), requests.ReadTimeout("12"), requests.exceptions.ChunkedEncodingError("half")])
def test_one_blip_is_asked_again_once(err):
    n = []

    def fn():
        n.append(1)
        if len(n) == 1:
            raise err
        return "ok"
    assert client.twice(fn, TPEX) == "ok" and len(n) == 2


def test_refusals_and_stops_are_not_asked_again():
    for kind in ("refused", "limited", "down", "deadline"):
        n = []

        def fn():
            n.append(1)
            raise client.Stopped(kind, "x")
        with pytest.raises(client.Stopped):
            client.twice(fn, TPEX)
        assert len(n) == 1


def test_host_down_adds_at_most_three_requests_per_five_minutes():
    n = []

    def fn():
        n.append(1)
        raise requests.ConnectionError("down")
    for _ in range(10):
        with pytest.raises(requests.ConnectionError):
            client.twice(fn, TPEX)
    assert len(n) == 10 + client.AGAIN_MAX


def test_web_request_does_not_wait_for_a_second_try(monkeypatch):
    import req_budget
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    n = []

    def fn():
        n.append(1)
        raise requests.ReadTimeout("x")
    with pytest.raises(requests.ReadTimeout):
        client.twice(fn, TPEX)
    assert len(n) == 1


def test_fred_down_sends_no_more_than_before(monkeypatch):
    """FRED 整台沒回應：補問也算進「連續 3 次就停」，十個數列仍然只送 3 次。"""
    import econ_calendar as ec
    n = []
    monkeypatch.setattr(ec, "_fred_key", lambda: "k")
    monkeypatch.setattr(ec.requests, "get", lambda u, **k: (n.append(1), (_ for _ in ()).throw(requests.ReadTimeout("12")))[1])
    for i in range(10):
        assert ec._fred_obs_latest(f"S{i}") == []
    assert len(n) == 3


def test_half_a_file_falls_back_to_the_copy_confirmed_within_the_hour(monkeypatch):
    kept = requests.Response()
    kept.status_code = 200
    monkeypatch.setattr(lastfile, "ask", lambda u, k: k)
    monkeypatch.setattr(lastfile, "recent", lambda u: kept)

    def half(u, **k):
        raise requests.exceptions.ChunkedEncodingError("回應不完整")
    monkeypatch.setattr(requests, "get", half)
    assert client.get(TPEX, timeout=5) is kept


@pytest.fixture
def etf(monkeypatch):
    import etf_official as eo
    import scheduled_jobs as sj

    class Sched:
        running, jobs = True, []

        def add_job(self, fn, kind, **k):
            self.jobs.append((fn, k["args"]))
    Sched.jobs = []
    monkeypatch.setattr(sj, "scheduler", Sched())
    monkeypatch.setattr(sj, "_mem_hold", lambda *a, **k: False)
    monkeypatch.setattr(eo, "_load", lambda force=False: True)
    monkeypatch.setattr(eo, "problems", lambda: [])
    return eo, sj, Sched.jobs


@pytest.mark.parametrize("why,again", [("只有 23 筆，檔案可能不完整", 1), ("HTTP 403", 0), ("HTTP 429", 0)])
def test_etf_nav_that_failed_is_asked_once_more_the_same_evening(etf, monkeypatch, why, again):
    eo, sj, jobs = etf
    monkeypatch.setattr(eo, "refresh", lambda *a, **k: {"nav": f"SourceError: {why}", "fnav": "ok"})
    sj.job_etf_official()
    assert len(jobs) == again
    for fn, args in list(jobs):
        fn(*args)                                          # 補問那次又失敗也不再排下一次
    assert len(jobs) == again


def test_etf_second_ask_skips_what_already_succeeded(etf, monkeypatch):
    eo, sj, jobs = etf
    now, asked = time.time(), []
    monkeypatch.setattr(eo, "_mem", {"nav": {"at": now - 13 * 3600}, "fnav": {"at": now - 2400}})
    monkeypatch.setattr(eo, "_REFRESH", {k: (lambda old, k=k: asked.append(k) or {"period": "2026-12-31"}) for k in eo.SOURCES})
    sj.job_etf_official("nav", again_h=2)
    assert asked == ["nav"] and not jobs


def test_incomplete_otc_margin_is_not_kept_as_the_current_one(monkeypatch):
    """欄位改名（整欄空）或只有一半的融資券，不可以留成當期那份連用 6 小時；完整的一份照留。"""
    import fundamentals as fu
    from state_store import store
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: True)
    # conftest 在這個檔案以外的測試把留存函式換成空殼，這裡從原始碼取真的那一個
    src = open(fu.__file__, encoding="utf-8").read()
    body = src[src.index("def _otc_margin_keep("):src.index("def _fetch_tpex_margin_short(")]
    exec(compile(body, fu.__file__, "exec"), fu.__dict__)
    full = {str(4000 + i): {"margin_balance": 1.0} for i in range(850)}
    good = {"date": "2026-12-30", "at": 1.0, "data": full}
    for bad in ({c: {"margin_balance": None} for c in full}, dict(list(full.items())[:425])):
        monkeypatch.setattr(fu, "_otc_margin_good", dict(good))
        fu._otc_margin_keep("2026-12-31", bad)
        assert fu._otc_margin_good["date"] == "2026-12-30"
    fu._otc_margin_keep("2026-12-31", dict(full))
    assert fu._otc_margin_good["date"] == "2026-12-31"
