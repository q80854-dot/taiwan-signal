"""輸入格式檢查、錯誤通知內容、站主帳號使用提醒（12/31）。"""
import json
import time
import uuid

import pytest

import app as appmod
import login_watch
import members
import request_safety as rs
from test_op_confirm_1227 import _client, env  # noqa: F401
from tests.test_kline_drawings_1226 import two  # noqa: F401

H = {"X-TS": "1"}
_on_owner_use = login_watch.on_owner_use
DEEP = "[" * 100000
ODD = ["\ud800abc", "abc\x00", 10 ** 400, float("nan"), float("inf")]


@pytest.fixture(autouse=True)
def _plain_500(monkeypatch):
    monkeypatch.setitem(appmod.app.config, "PROPAGATE_EXCEPTIONS", False)


@pytest.mark.parametrize("v", ODD, ids=["s", "z", "big", "nan", "inf"])
@pytest.mark.parametrize("m,url,body", [
    ("POST", "/api/my/watchlist", {"code": "2330", "grp": None}), ("PUT", "/api/my/prefs", {"sort": None}), ("PUT", "/api/my/prefs", {"theme": None}),
    ("PUT", "/api/my/records", {"code": "2330", "rev": 0, "note": None}), ("PUT", "/api/my/alerts", {"code": "2330", "target": None})])
def test_unusable_values_are_rejected(two, m, url, body, v):
    b = json.dumps({k: v if x is None else x for k, x in body.items()})
    r = two[0][1].open(url, method=m, data=b, content_type="application/json", headers=H)
    assert r.status_code == 400, (url, r.status_code)


@pytest.mark.parametrize("url", ["/api/my/prefs", "/api/my/account/delete", "/api/public/challenger/upload"])
@pytest.mark.parametrize("body", [DEEP, '{"a":' + DEEP, '{"p":' + "[" * 60 + "]" * 60 + "}", '{"p":' + "9" * 5000 + "}"], ids=["a", "b", "c", "d"])
def test_unusual_bodies_are_400(url, body):
    r = appmod.app.test_client().post(url, data=body, content_type="application/json", headers=H)
    assert 400 <= r.status_code < 500, r.status_code


def test_normal_values_pass():
    assert rs.plain_values({"名稱": "台積電😀\n第二行", "p": [["2026-12-01", 100.5, None, True, -3]], "t": 1798650000000})


@pytest.mark.parametrize("q", ["limit=²", "limit=" + "9" * 5000, "limit=0", "limit=501", "kind=a%00b", "days=" + "9" * 5000])
def test_query_values(q):
    assert appmod.app.test_client().get("/api/state?" + q).status_code == 400


def test_error_notice_and_log_only_use_route(monkeypatch, caplog):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, *a, **k: sent.append(m))
    monkeypatch.setattr(appmod, "_ERR_ALERT", {})
    for p in ("/api/x%0Afake-line", "/api/y%0Afake-line2"):
        with appmod.app.test_request_context(p):
            assert appmod._unhandled(RuntimeError("x"))[1] == 500
    time.sleep(.2)
    assert len(sent) == 1 and "fake-line" not in sent[0]
    assert "\nfake-line" not in "\n".join(r.getMessage() for r in caplog.records)


def test_owner_use_on_unknown_device_notifies_once(env, monkeypatch):
    import login_watch as lw
    import op_confirm
    import scheduled_jobs
    said = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda t, *a, **k: said.append(t))
    monkeypatch.setattr(op_confirm, "_telegram", lambda *a, **k: True)
    monkeypatch.setattr(lw, "on_owner_use", _on_owner_use)
    monkeypatch.setattr(lw, "_use_seen", {})
    tok, now = "K" * 24, time.time()
    lw._store().set_meta(lw._META_EVENTS, [])
    lw._store().set_meta(lw._prof_key("owner"), lw.learn({}, lw._h("dev:" + tok), "", "Chrome／Windows", now))
    c = _client()
    c.set_cookie(lw.DEV_COOKIE, tok, domain="localhost")
    assert c.get("/api/me", base_url="https://localhost").status_code == 200 and said == []        # 登入過的裝置：不通知
    c.delete_cookie(lw.DEV_COOKIE, domain="localhost")
    for _ in range(3):
        c.get("/api/me", base_url="https://localhost")
    assert len(said) == 1 and "沒有登入紀錄的裝置" in said[0] and "/op/" not in said[0]              # 連結不進網頁通知中心
    c.set_cookie(lw.DEV_COOKIE, "Z" * 24, domain="localhost")
    c.get("/api/me", base_url="https://localhost")
    assert len(said) == 2


def test_member_use_never_notifies(env, monkeypatch):
    import login_watch as lw
    monkeypatch.setattr(lw, "on_owner_use", lambda *a: pytest.fail("會員不應觸發"))
    sub = "m-" + uuid.uuid4().hex[:6]
    members.upsert_member(sub, sub + "@example.com", "會員")
    c = appmod.app.test_client()
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 999}), domain="localhost")
    assert c.get("/api/me", base_url="https://localhost").status_code == 200


def _together(two, n, send):
    import threading
    ck, bar, out = two[0][1].get_cookie(members.COOKIE).value, threading.Barrier(n), []

    def go(i):
        c = appmod.app.test_client()
        c.set_cookie(members.COOKIE, ck)
        bar.wait()
        out.append(send(c, i).status_code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def test_limits_hold_when_sent_together(two, monkeypatch):
    import feedback
    monkeypatch.setattr(feedback, "_notify", lambda *a: None)
    sub = two[0][0]
    got = _together(two, 20, lambda c, i: c.post("/api/my/groups", json={"name": f"清單{i}"}, headers=H))
    assert len(members.groups_of(sub)) == members.MAX_GROUPS and 400 in got
    assert _together(two, 15, lambda c, i: c.post("/api/my/feedback", json={"category": "bug", "message": f"測試回報 {i}"}, headers=H)).count(200) == feedback.PER_HOUR
    names = [g if isinstance(g, str) else g.get("name") or g.get("grp") for g in members.groups_of(sub)]
    _together(two, len(names), lambda c, i: c.delete("/api/my/groups", json={"name": names[i]}, headers=H))
    assert len(members.groups_of(sub)) == 1


def test_public_files_use_site_address(monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://site.example")
    for u in ("/robots.txt", "/sitemap.xml"):
        t = appmod.app.test_client().get(u, headers={"Host": "other.example"}).get_data(as_text=True)
        assert "https://site.example/" in t and "other.example" not in t


def test_member_state_has_no_performance_or_raw_error(two, monkeypatch):
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    r = two[0][1].get("/api/state")
    assert r.status_code == 200 and "win_rate" not in r.get_json() and "exception:" not in r.get_data(as_text=True)
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    assert "win_rate" in two[0][1].get("/api/state").get_json()
