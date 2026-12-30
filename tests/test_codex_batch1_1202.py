"""2026-12-02 Codex 審查第一批：站外心跳端點 [05]、正式環境設定自檢 [04][27]、Challenger 版本分開與配對差值 [25][26]。"""
from datetime import datetime, timedelta, timezone

import pytest

from state_store import store


@pytest.fixture(autouse=True)
def _hb_token(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_TOKEN", "hb-test")      # 心跳細節只給站主或帶 token 的監測服務



@pytest.fixture()
def client():
    import app as app_module
    return app_module.app.test_client()


def _set_watch(minutes_ago, verdict="ok"):
    import app as app_module
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    store.set_meta(app_module._HEALTH_WATCH_KEY, {"verdict": verdict, "checked_at": at})


def _freeze(monkeypatch, y, mo, d, h, mi, trading=True):
    import app as app_module
    import freshness
    fixed = datetime(y, mo, d, h, mi, tzinfo=timezone(timedelta(hours=8)))

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is not None and tz is not timezone.utc else datetime.now(tz)
    monkeypatch.setattr(app_module, "datetime", _DT)
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: trading)
    return fixed.strftime("%Y-%m-%d")


def test_heartbeat_ok_and_no_sensitive_fields(client, monkeypatch):
    today = _freeze(monkeypatch, 2026, 12, 3, 10, 0)
    _set_watch(20)
    store.set_meta(f"consensus_done:{today}", {"mode": "final", "sent": ["2330.TW"], "summary": {}})
    r = client.get("/api/public/heartbeat?key=hb-test")
    j = r.get_json()
    assert r.status_code == 200 and j["ok"] and j["finalize_done_today"] is True and j["finalize_mode"] == "final"
    assert "2330" not in r.get_data(as_text=True)                       # 不外流訊號內容


def test_heartbeat_finalize_missing_after_0900(client, monkeypatch):
    today = _freeze(monkeypatch, 2026, 12, 4, 9, 5)
    _set_watch(20)
    store.set_meta(f"consensus_done:{today}", None)
    r = client.get("/api/public/heartbeat?key=hb-test")
    assert r.status_code == 503 and "finalize_missing" in r.get_json()["problems"]


def test_heartbeat_before_due_or_holiday_is_ok(client, monkeypatch):
    _freeze(monkeypatch, 2026, 12, 7, 8, 40)
    _set_watch(20)
    assert client.get("/api/public/heartbeat?key=hb-test").status_code == 200       # 08:40 還沒到期
    _freeze(monkeypatch, 2026, 12, 7, 10, 0, trading=False)
    assert client.get("/api/public/heartbeat?key=hb-test").status_code == 200       # 休市日不要求定案


def test_heartbeat_scheduler_stale_and_health_fail(client, monkeypatch):
    _freeze(monkeypatch, 2026, 12, 5, 20, 0, trading=False)
    _set_watch(200)
    assert "scheduler_stale" in client.get("/api/public/heartbeat?key=hb-test").get_json()["problems"]
    _set_watch(10, verdict="fail")
    j = client.get("/api/public/heartbeat?key=hb-test").get_json()
    assert j["problems"] == ["health_fail"]


def test_prod_db_guard(monkeypatch):
    import state_store
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(state_store, "USE_PG", False)
    assert state_store.prod_db_misconfigured()
    import health
    item = health._check_prod_config()
    assert item["status"] == "fail" and "DATABASE_URL" in item["detail"]
    from scanner import TWScanEngine
    import telegram_bot
    alerts = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: alerts.append(m))
    assert not TWScanEngine()._lease_fence("測試") and "DATABASE_URL" in alerts[0]
    monkeypatch.delenv("RENDER")
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    assert not state_store.prod_db_misconfigured()


def test_owner_fail_open_defaults_closed_in_prod(monkeypatch):
    import members as m
    monkeypatch.setattr(m, "enabled", lambda: True)
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.delenv("OWNER_FAIL_OPEN", raising=False)
    import app as app_module
    with app_module.app.test_request_context("/api/x"):
        monkeypatch.setenv("RENDER", "true")
        assert m.viewer_is_owner() is False                             # 正式環境：關登入不等於人人是站主
        monkeypatch.setenv("OWNER_FAIL_OPEN", "1")
        assert m.viewer_is_owner() is False                             # 12/26：正式環境設了也沒用（站主只認登入的帳號）
        monkeypatch.delenv("OWNER_FAIL_OPEN")
        monkeypatch.delenv("RENDER")
        monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
        assert m.viewer_is_owner() is True                              # 本機維持原行為


def test_challenger_paired_diff_and_versions():
    import challenger
    mine = {"2026-12-01": [1.0, 0.0], "2026-12-02": [0.5], "2026-12-03": [-1.0]}
    champ = {"2026-12-01": [0.0], "2026-12-02": [0.5, 0.5], "2026-12-04": [2.0]}
    d = challenger._paired_diff_ci(mine, champ)
    assert d["days"] == 2 and d["mean_diff_r"] == 0.25                  # (0.5-0 + 0.5-0.5)/2
    assert d["ci95"] == [None, None]                                    # 12/31：少於 5 個共同日不給區間
    d5 = challenger._paired_diff_ci({f"d{i}": [1.0 + i % 2] for i in range(6)}, {f"d{i}": [0.5] for i in range(6)})
    assert d5["days"] == 6 and d5["ci95"][0] <= d5["mean_diff_r"] <= d5["ci95"][1]
    assert challenger._paired_diff_ci({"a": [1]}, {"a": [0]}) is None


def test_challenger_summary_splits_versions(monkeypatch):
    import challenger
    import shadow
    challenger.ensure_table()
    shadow.ensure_table()   # summary() 會讀 shadow_signals；單獨執行此檔時表格尚未建立
    with store._conn() as conn:
        conn.execute("DELETE FROM challenger_signals")
    monkeypatch.setattr(challenger, "_now", lambda: datetime(2026, 11, 3, 18, 0, tzinfo=challenger.TPE))
    for ver, day in (("v1", "2026-11-03"), ("v2", "2026-11-03")):
        p = {"strategy": "quant-x", "model_version": ver, "asof_bar_date": day,
             "candidates": [{"ticker": "2330.TW" if ver == "v1" else "2317.TW", "direction": "buy",
                             "entry": 100, "stop": 95, "tp1": 110}]}
        ok, _, err = challenger.validate(p, latest_date=day)
        assert err is None
        challenger.save(ok)
    s = challenger.summary("quant-x")["quant-x"]
    assert s["versions"] == ["v1", "v2"] and s["mixed_versions"] is True
    assert set(s["by_version"]) == {"v1", "v2"} and s["by_version"]["v1"]["rows"] == 1
    assert s["promotion_gate"]["sample_ready"] is False and "使用者核准" in s["promotion_gate"]["note"]
    with store._conn() as conn:
        conn.execute("DELETE FROM challenger_signals")


def test_heartbeat_anonymous_gets_status_only(client, monkeypatch):
    """2026-12-03 隱私稽核：沒登入、沒帶 token 只拿到 ok 與 HTTP 狀態碼，不含原因代碼與排程器狀態。"""
    import members
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    _freeze(monkeypatch, 2026, 12, 4, 9, 5)
    _set_watch(20)
    r = client.get("/api/public/heartbeat")
    assert r.status_code == 503 and r.get_json() == {"ok": False}
    assert client.get("/api/public/heartbeat?key=wrong").get_json() == {"ok": False}
