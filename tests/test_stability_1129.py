"""2026-11-29 機構級審查（後端穩健）：單檔回測並發上限、錯誤不外洩、PG 連線逾時、舊限流移除。"""
import time
import types

import pytest

import app as app_module
import members


@pytest.fixture()
def owner(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    members.upsert_member("boss", "boss@example.com", "站主")
    c.set_cookie(members.COOKIE, members.sign({"sub": "boss", "exp": int(time.time()) + 3600}))
    return c


def test_single_backtest_error_does_not_leak_internal_message(owner, monkeypatch):
    import backtester
    def boom(t):
        raise RuntimeError("connection to /var/secret/db.sock failed")
    monkeypatch.setattr(backtester, "backtest_symbol_tw", boom)
    r = owner.get("/api/backtest/2330")
    assert r.status_code == 500
    body = r.get_data(as_text=True)
    assert "secret" not in body and "db.sock" not in body
    assert app_module._SINGLE_BT_SEM.acquire(blocking=False)   # 例外後名額已歸還
    app_module._SINGLE_BT_SEM.release()


def test_single_backtest_concurrency_cap_returns_503(owner, monkeypatch):
    import backtester
    called = []
    monkeypatch.setattr(backtester, "walk_forward_backtest_tw", lambda t: called.append(t) or {"ok": 1})
    assert app_module._SINGLE_BT_SEM.acquire(blocking=False)
    assert app_module._SINGLE_BT_SEM.acquire(blocking=False)        # 模擬已有 2 個回測在跑
    try:
        r = owner.get("/api/backtest/2330/walkforward")
        assert r.status_code == 503 and not called                  # 額滿直接拒絕、不進入重運算
    finally:
        app_module._SINGLE_BT_SEM.release()
        app_module._SINGLE_BT_SEM.release()
    r = owner.get("/api/backtest/2330/walkforward")
    assert r.status_code == 200 and called == ["2330.TW"]           # 名額釋放後正常


def test_pg_connect_has_timeout_and_keepalive(monkeypatch):
    import state_store
    seen = {}

    class _Stop(Exception):
        pass

    def fake_connect(dsn, **kw):
        seen.update(kw)
        raise _Stop()
    fake = types.SimpleNamespace(connect=fake_connect,
                                 extras=types.SimpleNamespace(RealDictCursor=object))
    monkeypatch.setattr(state_store, "psycopg2", fake, raising=False)
    monkeypatch.setattr(state_store, "USE_PG", True)
    with pytest.raises(_Stop):
        with state_store.store._conn():
            pass
    assert seen.get("connect_timeout") == 10
    assert seen.get("keepalives") == 1


def test_legacy_rate_guard_removed():
    names = [f.__name__ for f in app_module.app.before_request_funcs.get(None, [])]
    assert "_rate_guard" not in names                               # 限流統一由 protect.first_guard 負責
    assert "first_guard" in names
