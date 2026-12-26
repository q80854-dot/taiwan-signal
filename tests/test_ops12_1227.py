"""2026-12-27 第十二批：重啟與部署不中斷、快取上限、預先壓縮、公司基本資料不重存。"""
import base64
import gzip
import json
import types

import pytest

import assets
import research_archive as ra
import scheduled_jobs as sj


def test_drain_waits_for_other_jobs_only(monkeypatch):
    ex = types.SimpleNamespace(_instances={"pre_scan_restart": 1, "news_watch": 1, "done": 0})
    monkeypatch.setattr(sj, "scheduler", types.SimpleNamespace(_executors={"default": ex}))
    assert sj._other_jobs_running() == 1
    n = []

    def nap(s):
        n.append(s)
        if len(n) == 3:
            ex._instances["news_watch"] = 0            # 做完的工作留下數值 0 的鍵，不算在跑
    monkeypatch.setattr(sj._time, "sleep", nap)
    sj._drain_jobs()
    assert len(n) == 3 and sj._other_jobs_running() == 0


def test_drain_gives_up_at_limit(monkeypatch):
    ex = types.SimpleNamespace(_instances={"a": 1, "b": 1})
    monkeypatch.setattr(sj, "scheduler", types.SimpleNamespace(_executors={"default": ex}))
    assert sj._drain_jobs(limit=0.05, step=0.01) < 2


def test_restart_cancelled_when_scan_starts_while_waiting(monkeypatch):
    import data_fetcher
    import scanner as sc
    calls = []
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "closed"})
    monkeypatch.setattr(sj, "scheduler", types.SimpleNamespace(pause=lambda: calls.append("pause"), resume=lambda: calls.append("resume")))
    monkeypatch.setattr(sj.os, "kill", lambda *a: calls.append("kill"))
    fake = types.SimpleNamespace(is_scanning=False)
    monkeypatch.setattr(sc, "scanner", fake)

    def drain():
        fake.is_scanning = True
        return 0.0
    monkeypatch.setattr(sj, "_drain_jobs", drain)
    monkeypatch.setattr(sj.threading, "Timer", lambda *a: types.SimpleNamespace(start=lambda: None, daemon=True))
    sj.job_pre_scan_restart()
    assert calls == ["pause", "resume"]


def test_worker_exit_pauses_scheduler(monkeypatch):
    import runpy
    ns = runpy.run_path("gunicorn.conf.py")
    calls = []
    monkeypatch.setattr(sj, "scheduler", types.SimpleNamespace(running=True, pause=lambda: calls.append(1)))
    ns["worker_exit"](None, None)
    monkeypatch.setattr(sj, "scheduler", types.SimpleNamespace(running=False, pause=lambda: calls.append(2)))
    ns["worker_exit"](None, None)
    assert calls == [1]


def test_resp_cache_has_total_size_limit(monkeypatch):
    import app as A
    monkeypatch.setattr(A, "_RESP_CACHE_MAX_BYTES", 1000)
    A._RESP_CACHE.clear()
    for i in range(6):
        A._RESP_CACHE[i] = (float(i), b"x" * 200, "application/json", [])
    A._resp_cache_trim()
    assert list(A._RESP_CACHE) == [4, 5]              # 先丟最舊的，直到剩一半
    A._RESP_CACHE.clear()


def test_assets_served_precompressed(monkeypatch):
    brotli = pytest.importorskip("brotli")
    import app as A
    monkeypatch.setattr(assets, "_br", {})
    name = "dash.0123456789ab.js"
    monkeypatch.setitem(assets._load()["assets"], name, (b"let a=1;" * 500, assets.CTYPES["js"]))
    c = A.app.test_client()
    r = c.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip, br"})
    assert r.status_code == 200 and "Content-Encoding" not in r.headers      # 還沒壓好：照送原檔
    monkeypatch.setitem(assets._br, name, brotli.compress(b"let a=1;" * 500))
    r = c.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip, br"})
    assert r.headers["Content-Encoding"] == "br" and brotli.decompress(r.data) == b"let a=1;" * 500
    assert "Accept-Encoding" in r.headers["Vary"] and "immutable" in r.headers["Cache-Control"]
    r = c.get(f"/assets/{name}", headers={"Accept-Encoding": "gzip"})
    assert "Content-Encoding" not in r.headers and r.data == b"let a=1;" * 500


def test_precompress_covers_current_assets(monkeypatch):
    brotli = pytest.importorskip("brotli")
    monkeypatch.setattr(assets, "_br", {"dash.old.js": b"x"})
    monkeypatch.setattr(assets, "_load", lambda: {"assets": {"dash.a.css": (b"b{}" * 99, "text/css")}})
    assert assets.precompress() == 1 and list(assets._br) == ["dash.a.css"]
    assert brotli.decompress(assets._br["dash.a.css"]) == b"b{}" * 99


def _z(rows):
    return base64.b64encode(gzip.compress(json.dumps(rows).encode())).decode()


def test_company_snapshot_ignores_report_date_only():
    a = [{"出表日期": "1151225", "公司代號": "1101", "董事長": "甲"}]
    b = [{"出表日期": "1151226", "公司代號": "1101", "董事長": "甲"}]
    c = [{"出表日期": "1151226", "公司代號": "1101", "董事長": "乙"}]
    j = lambda r: json.dumps(r).encode()
    assert ra._same_content("twse_company", j(b), _z(a))
    assert not ra._same_content("twse_company", j(c), _z(a))
    assert not ra._same_content("twse_company", j(b), "壞掉")
    assert not ra._same_content("twse_disposal", j(b), _z(a))      # 其他來源的日期是內容，照舊逐份保存


def test_finmind_cache_pruned_when_loaded_from_db(monkeypatch):
    import finmind_data as fd
    monkeypatch.setattr(fd, "_MAX_CACHE", 60)
    fd._cache.clear()
    fd._cache.update({("d", str(i), None, None): {"ts": float(i), "rows": []} for i in range(60)})
    import time
    monkeypatch.setattr(fd, "_persist_load", lambda key: {"ts": time.time(), "rows": [1]})
    assert fd.fm_get("TaiwanStockPER", "2330", "2026-12-01")["rows"] == [1]
    assert len(fd._cache) <= 60
    fd._cache.clear()


def test_engine_audit_job_stops_reading_after_done(monkeypatch):
    from engine import audit
    from state_store import store
    store.set_meta("engine_audit_closed", None)
    n = []
    monkeypatch.setattr(sj, "_mem_hold", lambda *_a: False)
    monkeypatch.setattr(audit, "step", lambda: n.append(1) or {"done": "t" if len(n) > 1 else None, "inst_brief": {"near": 0}})
    for _ in range(4):
        sj.job_data_engine_audit()
    assert len(n) == 2
    store.set_meta("engine_audit_closed", None)


def test_engine_raw_store_warns_at_80_percent(monkeypatch):
    from engine import observe, store as es
    got = []
    monkeypatch.delenv("ENGINE_RAW_MAX_MB", raising=False)
    monkeypatch.setattr(sj, "_mem_hold", lambda *_a: False)
    monkeypatch.setattr(observe, "run_slot", lambda slot: {})
    monkeypatch.setattr(sj, "_alert_once", lambda k, *a, **kw: got.append(k))
    for mb in (300.0, 330.0):
        monkeypatch.setattr(es, "raw_usage_mb", lambda mb=mb: mb)
        sj.job_data_engine("1750")
    assert got == ["engine_raw_80"]


def test_revenue_audit_ignores_two_decimal_truncation():
    from engine import audit, report
    rows = [{"code": "1102", "db": [10.539883934588234, 19.796293455717343], "official": [10.53, 19.79]},
            {"code": "1103", "db": [-9.759, -3.85], "official": [-9.75, -3.85]},
            {"code": "9999", "db": [10.55, 1.0], "official": [10.53, 1.0]},
            {"code": "8888", "db": [None, 1.0], "official": [10.53, 1.0]}]
    assert [c["code"] for c in audit.rev_changed(rows)] == ["9999", "8888"]
    assert report.audit({"revenue": [{"period": "2026-11", "changed": rows, "missing": [], "extra": []}]})["revenue"][0]["changed"] == 2
