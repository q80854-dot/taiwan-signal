"""2026-12-06 隱私方案 B（站主選定）：會員只看已結案績效彙總；
今日訊號、持倉、進出場價、逐筆交易只給站主（站主＝贊助）。"""
import json
import time

import pytest

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


def _login(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


SIGNAL_ROUTES = ["/api/signals", "/api/positions", "/api/summary/today", "/api/autopsy"]


@pytest.mark.parametrize("path", SIGNAL_ROUTES)
def test_signal_routes_forbidden_for_members(cl, path):
    _login(cl, "pb-mem", "member-pb@example.com")
    assert cl.get(path).status_code == 403


def test_planb_member_view_strips_signal_fields():
    body = {"active_signals": [{"code": "2330", "entry": 100}], "today_final": {"state": "done", "sent": 2},
            "win_rate": {"win_rate": 55.0, "closed": 10, "recent_trades": [{"code": "2330", "entry": 100}]},
            "active_signal": {"code": "2330"}, "signal_history": [{"code": "2330"}],
            "failed_blocks": [{"block": "active_signal", "label": "訊號"}, {"block": "news", "label": "新聞"}]}
    out = members._planb_member_view(json.loads(json.dumps(body)))
    s = json.dumps(out, ensure_ascii=False)
    assert out["active_signals"] == [] and "today_final" not in out
    assert "recent_trades" not in s and "signal_history" not in out and "active_signal" not in out
    assert out["win_rate"]["win_rate"] == 55.0 and out["win_rate"]["closed"] == 10   # 已結案彙總保留
    assert [b["block"] for b in out["failed_blocks"]] == ["news"]
