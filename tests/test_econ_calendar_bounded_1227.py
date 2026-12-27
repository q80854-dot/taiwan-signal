"""2026-12-27 財經日曆端點：市場環境頁也會讀它，外部來源慢時不可占住網頁執行緒（規則：網頁請求不陪外部來源久等）。"""
import threading
import time

import pytest

import app as A
import econ_calendar as ec
import req_budget as rb


@pytest.fixture
def slow(monkeypatch):
    gate = threading.Event()
    with A._VIEW_LAST_LOCK:
        A._VIEW_LAST.pop("econ-calendar", None)
    monkeypatch.setattr(rb, "SCALE", 0.05)                    # 4 秒 → 0.2 秒
    monkeypatch.setattr(ec, "fetch_economic_calendar", lambda *a, **k: gate.wait(8) and {"status": "ok", "events": [], "at": 1.0})
    yield gate
    gate.set()
    for _ in range(200):
        if "econ-calendar" not in rb.status()["inflight"]:
            break
        time.sleep(0.02)
    with A._VIEW_LAST_LOCK:
        A._VIEW_LAST.pop("econ-calendar", None)


def _get():
    with A.app.test_request_context("/api/econ-calendar"):
        t0 = time.time()
        r = A.app.make_response(A.app.view_functions["api_econ_calendar"]())
        return r.status_code, r.get_json(), time.time() - t0


def test_cold_start_answers_pending_instead_of_waiting(slow):
    code, d, sec = _get()
    assert sec < 3 and code == 503 and d["code"] == "load_pending" and "events" not in d


def test_slow_source_returns_last_good_marked_stale(slow, monkeypatch):
    with A._VIEW_LAST_LOCK:
        A._VIEW_LAST["econ-calendar"] = (time.time() - 60, {"status": "ok", "events": [{"zh": "上一份"}], "at": 5.0})
    code, d, sec = _get()
    assert sec < 3 and code == 200 and d["events"][0]["zh"] == "上一份" and d["stale"] is True and d["at"] == 5.0


def test_failed_result_is_shown_but_not_remembered(monkeypatch):
    with A._VIEW_LAST_LOCK:
        A._VIEW_LAST.pop("econ-calendar", None)
    monkeypatch.setattr(ec, "fetch_economic_calendar", lambda *a, **k: {"status": "no_source", "events": []})
    assert _get()[:2] == (200, {"status": "no_source", "events": []})
    assert "econ-calendar" not in A._VIEW_LAST
