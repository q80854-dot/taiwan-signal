# -*- coding: utf-8 -*-
"""12/28 自選股「基本」：營收年增帶月份、累計每股盈餘帶季別、下一件事只列還沒發生的；讀不到與核對中一律留空。"""
import members


def _setup(monkeypatch, rev, stmt, held=None):
    import content_audit
    import fin_history
    import fundamentals
    monkeypatch.setitem(fundamentals._cache, "monthly_revenue", {"data": rev, "ts": 0})
    monkeypatch.setattr(fin_history, "latest_cumulative", lambda codes, limit=60: stmt)
    monkeypatch.setattr(content_audit, "held_fields", lambda c: (held or {}).get(c, set()))


def test_values_carry_their_period(monkeypatch):
    _setup(monkeypatch, {"9001": {"yoy_pct": 12.3, "period": "11511", "revenue_ly": 100}}, {"9001": {"period": "2026Q3", "eps": 4.85}})
    r = members._watch_fund(["9001", "9002"])
    assert r["9001"] == {"rev_yoy": 12.3, "rev_period": "2026-11", "eps_ytd": 4.85, "eps_period": "2026Q3"}
    assert set(r["9002"].values()) == {None}


def test_held_or_meaningless_values_are_blank(monkeypatch):
    _setup(monkeypatch, {"9001": {"yoy_pct": 5.0, "period": "11511", "revenue_ly": 100}, "9002": {"yoy_pct": 900.0, "period": "11511", "revenue_ly": 0}},
           {"9001": {"period": "2026Q3", "eps": 1.0}}, {"9001": {"yoy", "eps"}})
    r = members._watch_fund(["9001", "9002"])
    assert r["9001"]["rev_yoy"] is None and r["9001"]["eps_ytd"] is None and r["9002"]["rev_yoy"] is None


def test_missing_cache_does_not_block_or_invent(monkeypatch):
    import fundamentals
    kicked = []
    _setup(monkeypatch, None, {})
    monkeypatch.setitem(fundamentals._cache, "monthly_revenue", None)
    monkeypatch.setattr(members, "_web_kick", lambda k, fn: kicked.append(k))
    monkeypatch.setattr(fundamentals, "fetch_monthly_revenue_map", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不可在請求裡直接抓")))
    assert members._watch_fund(["9001"])["9001"]["rev_yoy"] is None and kicked == ["wl_revenue"]


def test_next_event_is_never_in_the_past(monkeypatch):
    import stock_events
    ev = lambda k, d: {"kind": k, "days": d, "date": "2026-12-%02d" % (24 + d), "text": k}
    monkeypatch.setattr(stock_events, "nearest", lambda m: {
        "9001": {"event": ev("news", 0), "events": [ev("news", 0), ev("exdiv", -2), ev("revenue_due", 5), ev("disposal", 3)], "unavailable": []},
        "9002": {"event": ev("exdiv", -1), "events": [ev("exdiv", -1)], "unavailable": ["除權息"]}})
    rows = [{"code": "9001"}, {"code": "9002"}, {"code": "9003"}]
    members._attach_events(rows)
    assert rows[0]["next_event"]["kind"] == "disposal" and rows[0]["event"]["kind"] == "news"
    assert rows[1]["next_event"] is None and rows[1]["event_unavailable"] == ["除權息"] and rows[2]["next_event"] is None
