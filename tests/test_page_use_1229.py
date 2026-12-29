"""各頁每天使用次數：只有總數，不存是誰、不存股票；寫不進資料庫時不丟、讀不到時不蓋掉舊紀錄。"""
import json

import pytest

import members
import page_use as pu
from state_store import store

H = {"X-TS": "1"}


@pytest.fixture
def cl(monkeypatch):
    import app
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "y")
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")
    monkeypatch.setattr(pu, "_wait", {})
    monkeypatch.setattr(pu, "_today", lambda: "2026-12-29")
    store.set_meta(pu.META, {})
    members._ready["ok"] = False
    app.app.config["TESTING"] = True
    app._RATE.clear()
    c = app.app.test_client()
    yield c
    store.set_meta(pu.META, {})


def _as(c, owner=False):
    from tests.test_feedback import _login
    _login(c, "own-1" if owner else "u-secret", "owner@example.com" if owner else "a@example.com")


def test_counts_are_totals_without_identity(cl):
    _as(cl)
    assert cl.post("/api/my/page_use", json={"p": {"radar": 2, "2330": 5, "instrument": 1, "rank": "3", "etf": True, "news": -1}}, headers=H).status_code == 200
    _as(cl, True)
    assert cl.post("/api/my/page_use", json={"p": {"radar": 999}}, headers=H).status_code == 200
    pu.flush()
    raw = store.get_meta(pu.META)
    assert raw == {"2026-12-29": {"radar": [2, 50], "instrument": [1, 0]}} and "u-secret" not in json.dumps(raw)
    d = cl.get("/api/admin/page_use").get_json()
    assert d["days"] == [{"date": "2026-12-29", "pages": {"radar": [2, 50], "instrument": [1, 0]}}]


def test_flush_adds_to_what_is_stored_and_trims(cl):
    store.set_meta(pu.META, {"2026-01-01": {"radar": [9, 9]}, "2026-12-29": {"radar": [1, 0]}})
    pu.add({"radar": 1}, False)
    pu.flush()
    pu.flush()
    d = store.get_meta(pu.META)
    assert d["2026-12-29"] == {"radar": [2, 0]}


def test_failed_read_or_write_keeps_the_counts(cl, monkeypatch):
    store.set_meta(pu.META, {"2026-12-28": {"radar": [7, 0]}})
    pu.add({"radar": 1}, False)
    with monkeypatch.context() as m:
        m.setattr(store, "read_meta", lambda k: ("error", None))
        with pytest.raises(RuntimeError):
            pu.flush()
        _as(cl, True)
        assert cl.get("/api/admin/page_use").status_code == 503
    with monkeypatch.context() as m:
        m.setattr(store, "set_meta", lambda k, v: False)
        pu.flush()
    assert pu._wait["2026-12-29"] == {"radar": [1, 0]} and store.get_meta(pu.META)["2026-12-28"] == {"radar": [7, 0]}


def test_access(cl):
    assert cl.post("/api/my/page_use", json={"p": {"radar": 1}}, headers=H).status_code == 401
    _as(cl)
    assert cl.post("/api/my/page_use", json={"p": {"radar": 1}}).status_code == 403          # 沒有自家標頭
    assert cl.post("/api/my/page_use", json={"p": [1]}, headers=H).status_code == 400
    assert cl.get("/api/admin/page_use").status_code == 403                                   # 會員看不到
