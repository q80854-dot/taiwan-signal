"""12/26 站主截圖：抓取監控 6 件「只拿到舊日期／被擋」全從 12/25（行憲紀念日休市）開始。
根因：taifex._expected_dt 只排除週末、不看休市表。"""
import json
import time
from datetime import datetime

import pytest

import crawler.incidents as inc
import freshness
import protect
import taifex as T


@pytest.fixture(autouse=True)
def _cal(monkeypatch):
    monkeypatch.setattr(freshness, "_is_holiday", lambda d: d.strftime("%Y-%m-%d") == "2026-12-25")
    monkeypatch.setattr(freshness.is_trading_day, "__defaults__", (freshness._is_holiday,))


@pytest.mark.parametrize("now,want", [
    (datetime(2026, 12, 25, 23, 12), "2026-12-24"),      # 休市日晚上（原本 12-25）
    (datetime(2026, 12, 26, 18, 20), "2026-12-24"),      # 週六（原本 12-25）
    (datetime(2026, 12, 28, 10, 0), "2026-12-24"),       # 週一盤中
    (datetime(2026, 12, 28, 15, 1), "2026-12-28"),       # 正常交易日公布後：對照
    (datetime(2026, 12, 24, 14, 59), "2026-12-23"),
])
def test_expected_date_skips_official_holiday(now, want):
    assert T._expected_date(now) == want


def test_need_newer_on_holiday_still_catches_real_lag():
    now = datetime(2026, 12, 26, 18, 20)
    assert T._need_newer("2026-12-24", now) is False
    assert T._need_newer("2026-12-23", now) is True       # 真的落後照樣抓


def test_cooldown_is_not_counted_as_a_failure(monkeypatch):
    notes = []
    import crawler
    monkeypatch.setattr(crawler, "note", lambda item, src, st, **k: notes.append((item, src, st)))
    monkeypatch.setattr(T, "_get", lambda p: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: pytest.fail("冷卻中不可連線"))
    old = dict(T._web_block)
    T._web_block.update(until=time.time() + 600, since=time.time(), n=1, loaded=True)
    try:
        T.fetch_taifex()
    finally:
        T._web_block.clear(); T._web_block.update(old)
    assert not [n for n in notes if n[1] == "taifex_web"]
    assert issubclass(T.Cooling, T.Blocked)


def _build(monkeypatch, rings, label=None):
    now = time.time()
    book = {"taifex_futures|taifex_web|blocked": {"n": 1, "first": now - 9000, "last": now - 7200, "days": ["2026-12-25"]}}
    monkeypatch.setattr(inc.ledger, "failbook", lambda: book)
    from crawler import history
    monkeypatch.setattr(history, "recent", lambda *a, **k: [])      # 不受別的測試留下的抓取歷史影響
    iid = inc.inc_id(next(iter(book)))
    monkeypatch.setattr(inc, "_feedback", lambda: {iid: {"label": label, "at": now - 9000}} if label else {})
    return inc.build(now, {"rings": rings(now)}, {})[0]


def test_blocked_backup_is_covered_when_main_source_is_current(monkeypatch):
    ok = lambda n: {"taifex_futures|taifex_openapi": [{"at": n - 60, "status": "ok"}]}
    x = _build(monkeypatch, ok)
    assert x["state"] == "covered" and x["hidden"] and "OpenAPI" in x["covered_by"]
    assert _build(monkeypatch, ok, "real")["state"] == "open"        # 站主標真問題：照列


@pytest.mark.parametrize("ring", [
    lambda n: {"taifex_futures|taifex_openapi": [{"at": n - 60, "status": "stale"}]},
    lambda n: {"taifex_futures|taifex_openapi": [{"at": n - 90, "status": "ok"}, {"at": n - 60, "status": "error"}]},
    lambda n: {"taifex_futures|taifex_openapi": [{"at": n - 8000, "status": "ok"}]},          # 失敗之前的成功不算
    lambda n: {"taifex_pcr|taifex_openapi": [{"at": n - 60, "status": "ok"}]},                # 別項資料不算
    lambda n: {},
])
def test_not_covered_stays_open(monkeypatch, ring):
    x = _build(monkeypatch, ring)
    assert x["state"] == "open" and not x["hidden"]


def test_ops_controls_text_survives_leak_guard():
    import ops_center
    rows = ops_center.security_controls()
    assert protect._redact(rows) == rows and not protect._SENSITIVE.search(json.dumps(rows, ensure_ascii=False))
