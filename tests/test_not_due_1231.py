"""2026-12-31：官方還沒公布不列入「需要你處理」；截短的連線錯誤照樣看得懂；15:00 前網頁不去問今天的三大法人。"""
import logging

import pytest

import data_fetcher as df
import protect
from crawler import history, incidents, ledger, monitor

NOW = 1_798_700_000.0
KEY = "inst|twse_t86|empty"


@pytest.fixture()
def book(monkeypatch):
    b = {KEY: {"n": 83, "first": NOW - 3 * 86400, "last": NOW - 60, "days": ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"], "err": None}}
    monkeypatch.setattr(ledger, "failbook", lambda: b)
    monkeypatch.setattr(history, "recent", lambda item: [])        # 別的測試可能留下成功紀錄
    incidents.reset()
    yield b
    incidents.reset()


def _one(**k):
    return next(x for x in incidents.build(NOW, {"rings": {}, "last": {}, "inflight": []}, {}, **k) if x["kind"] in ("empty", "error"))


def test_waiting_for_the_official_release_is_not_a_task(book):
    x = _one(current={"inst"})
    assert x["state"] == "waiting" and x["hidden"] and x["advice"].startswith("不用處理")


def test_overdue_still_asks_for_attention(book):
    x = _one(current=set())
    assert x["state"] == "open" and not x["hidden"] and "往後調" in x["advice"]
    assert not _one()["hidden"]


def test_real_problem_label_and_other_failures_stay(book):
    incidents._fb_mem["v"] = {incidents.inc_id(KEY): {"label": "real", "at": NOW}}
    assert _one(current={"inst"})["state"] != "waiting"
    book["inst|twse_t86|error"] = dict(book.pop(KEY), err="逾時")
    incidents.reset()
    x = _one(current={"inst"})
    assert x["state"] == "open" and not x["hidden"], "連線失敗不因為資料是最新的就藏起來"


FULL = "HTTPSConnectionPool(host='api.example.com', port=443): Read timed out. (read timeout=20)"


def test_cut_off_connection_errors_never_trip_the_filter():
    assert monitor.readable(FULL) == "api.example.com Read timed out. (read timeout=20)"
    head = "逾時 "
    for n in range(len("HTTPSConnection"), len(FULL) + 1):
        out = monitor.readable(head + FULL[:n])
        assert not protect.has_sensitive(out), out
        assert out.startswith(head)
        if n >= FULL.index("',"):
            assert "api.example.com" in out
    assert monitor.readable({"a": ["Connection reset by peer", 3, None]}) == {"a": ["Connection reset by peer", 3, None]}


def test_filter_log_names_the_word_not_the_content(caplog):
    import app
    with app.app.test_request_context("/api/x"), caplog.at_level(logging.WARNING):
        r = app.app.response_class('{"a":"host=10.0.0.9 secret-text"}', content_type="application/json")
        protect._scrub_internal(r)
    msg = " ".join(x.getMessage() for x in caplog.records)
    assert "命中 host=" in msg and "10.0.0.9" not in msg and "secret-text" not in msg
    assert "10.0.0.9" not in r.get_data(as_text=True)


@pytest.mark.parametrize("before, days, want", [
    (True, ["20261231", "20261230", "20261229", "20261228", "20261224"], ["20261230", "20261229", "20261228", "20261224"]),
    (False, ["20261231", "20261230", "20261229", "20261228", "20261224"], ["20261231", "20261230", "20261229", "20261228"]),
    (True, ["20261230", "20261229", "20261228", "20261224", "20261223"], ["20261230", "20261229", "20261228", "20261224"]),   # 今天休市
])
def test_web_does_not_ask_for_today_before_release(monkeypatch, before, days, want):
    monkeypatch.setattr(df, "recent_open_days", lambda n: days[:n])
    monkeypatch.setattr(df, "_tpe_today_str", lambda: "20261231")
    monkeypatch.setattr(df, "_inst_before_publish", lambda: before)
    assert df._inst_ask_days() == want and df._inst_today_days() == days[:4]


def test_scan_still_asks_for_the_same_days(monkeypatch):
    """掃描找日子的規則不變：不看公布時間。"""
    monkeypatch.setattr(df, "_inst_before_publish", lambda: pytest.fail("掃描不走這個判斷"))
    assert df._open_in_last_weekdays(4)
