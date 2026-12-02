"""2026-12-02 Codex 實作規劃 P1：/api/state 分段計時與掃描資源觀測（只量測、不改行為）。"""
import concurrent.futures
import time

import pytest


def test_state_timing_recorded_and_admin_perf(monkeypatch):
    import app as app_module
    before = app_module._STATE_TIMING["n"]
    app_module._state_timing_note({"overview": 12.3, "performance_db": 4.0}, 20.0)
    assert app_module._STATE_TIMING["n"] == before + 1
    rec = app_module._STATE_TIMING["recent"][-1]
    assert rec["total_ms"] == 20 and rec["overview"] == 12 and "up_s" in rec
    with app_module.app.test_request_context("/api/admin/perf"):
        j = app_module.api_admin_perf().get_json()
    assert j["state_requests"] >= 1 and "resources" in j and j["state_p95_ms_recent"] is not None


def test_timed_out_work_is_tracked_until_it_finishes():
    import scanner
    with pytest.raises(concurrent.futures.TimeoutError):
        scanner.TWScanEngine._call_with_timeout(0.05, time.sleep, 0.4)
    snap = scanner.resource_snapshot()
    assert snap["orphans_alive"] >= 1 and snap["orphans_peak"] >= 1 and snap["threads"] >= 1
    time.sleep(0.6)
    assert scanner.resource_snapshot()["orphans_alive"] == 0
