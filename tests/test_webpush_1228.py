"""瀏覽器推播（12/28）：加密照標準、只連已知推播服務、換帳號與登出後舊訂閱立刻失效、內容預設不含股票。"""
import json
import time
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives import hashes

import app as appmod
import login_watch
import members
import my_feed
import my_routes
import webpush
from tests.test_my_feed_1228 import H, client, person

UA_PUB = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


def ep():
    return "https://fcm.googleapis.com/fcm/send/" + uuid.uuid4().hex


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    members.ensure_tables()
    monkeypatch.setenv("WEBPUSH_VAPID_PRIVATE", "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    monkeypatch.delenv("WEBPUSH_VAPID_PUBLIC", raising=False)
    monkeypatch.setenv("WEBPUSH_SUBJECT", "https://example.test")
    my_routes._hits.clear()
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_push")
    monkeypatch.setattr(webpush._pool, "submit", lambda f: f())
    sent = []

    class R:
        status_code = 201
    monkeypatch.setattr(webpush.requests, "post", lambda url, **k: sent.append((url, k)) or R)
    monkeypatch.setattr(webpush, "encrypt", lambda data, p, a: data)
    monkeypatch.setattr(webpush, "in_quiet", lambda p, hm: False)
    monkeypatch.R = R
    return monkeypatch, sent


def sub_on(cl, url=None, dev="d" * 24):
    if dev:
        cl.set_cookie(login_watch.DEV_COOKIE, dev)
    r = cl.post("/api/my/push", json={"endpoint": url or ep(), "keys": {"p256dh": UA_PUB, "auth": AUTH}}, headers=H)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["devices"]


def count(sub):
    with members._store()._conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM member_push WHERE sub=?", (sub,)).fetchone()["n"]


def note(sub, title="測試股A（9901）已觸及你設的價位"):
    return members.add_note(sub, "price_up", title, "你設的上漲提醒價 1,000 元。", "9901")


def test_rfc8291_example():
    priv = webpush._load_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    out = webpush.encrypt(b"When I grow up, I want to be a watermelon", UA_PUB, AUTH, priv, webpush.unb64("DGv6ra1nlYgDCS1FRnbzlw"))
    assert webpush.b64(out) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95b"
                                "Qpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_vapid_signature_and_audience(on):
    k = webpush.key()
    h = webpush.vapid("https://web.push.apple.com/abc", k, now=1000)
    t, pub = h[len("vapid t="):].split(", k=")
    head, claims, sig = t.split(".")
    assert json.loads(webpush.unb64(claims)) == {"aud": "https://web.push.apple.com", "exp": 1000 + webpush.TTL, "sub": "https://example.test"}
    raw = webpush.unb64(sig)
    der = utils.encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.unb64(pub)).verify(der, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


@pytest.mark.parametrize("priv,pub,ok", [("", "", False), ("short", "", False), ("x" * 40, "", True), ("x" * 40, UA_PUB, False),
                                         ("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw", "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8", True)])
def test_key_settings(on, priv, pub, ok, caplog):
    mp, _ = on
    mp.setenv("WEBPUSH_VAPID_PRIVATE", priv)
    mp.setenv("WEBPUSH_VAPID_PUBLIC", pub)
    assert webpush.enabled() is ok
    _, cl = person()
    d = cl.get("/api/my/push").get_json()
    assert d["enabled"] is ok and (ok or d == {"enabled": False})
    if not ok:
        assert cl.post("/api/my/push", json={}, headers=H).status_code == 503 and webpush.flush() == 0
    assert not priv or priv not in caplog.text


@pytest.mark.parametrize("url", ["http://fcm.googleapis.com/x", "https://fcm.googleapis.com.evil.test/x", "https://evil.test/fcm.googleapis.com", "https://localhost/x",
                                 "https://169.254.169.254/latest", "https://a@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "https://evil.test\\@fcm.googleapis.com/x",
                                 "https://notify.windows.com/x", "", "https://fcm.googleapis.com/" + "a" * 1100])
def test_only_known_push_services(on, url):
    _, cl = person()
    assert webpush.endpoint_ok(url) is False
    assert cl.post("/api/my/push", json={"endpoint": url, "keys": {"p256dh": UA_PUB, "auth": AUTH}}, headers=H).status_code == 400


def test_known_services_and_bad_keys(on):
    for u in ("https://fcm.googleapis.com/fcm/send/x", "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/x", "https://wns2-sg2p.notify.windows.com/w/?token=x"):
        assert webpush.endpoint_ok(u)
    _, cl = person()
    for k in ({"p256dh": "AAAA", "auth": AUTH}, {"p256dh": UA_PUB, "auth": "AA"}, {}):
        assert cl.post("/api/my/push", json={"endpoint": ep(), "keys": k}, headers=H).status_code == 400


def test_login_header_and_ownership(on):
    (a, ca), (b, cb) = person(), person()
    body = {"endpoint": ep(), "keys": {"p256dh": UA_PUB, "auth": AUTH}}
    assert appmod.app.test_client().post("/api/my/push", json=body, headers=H).status_code == 401
    assert ca.post("/api/my/push", json=body).status_code == 403
    d = sub_on(ca)
    assert d[0]["current"] is True and set(d[0]) == {"id", "label", "created_at", "last_ok", "current"}       # 不回傳推播網址
    assert cb.get("/api/my/push").get_json()["devices"] == []
    assert cb.delete("/api/my/push", json={"id": d[0]["id"], "sub": a}, headers=H).get_json()["removed"] == 0 and count(a) == 1
    assert ca.delete("/api/my/push", json={"id": d[0]["id"]}, headers=H).get_json()["removed"] == 1 and count(a) == 0


def test_five_devices_and_rate(on):
    a, _ = person()
    for i in range(6):
        my_routes._hits.clear()
        d = sub_on(client(a), dev=f"dev{i:021d}")
    assert len(d) == 5
    my_routes._hits.clear()
    cl = client(a)
    codes = [cl.post("/api/my/push", json={"endpoint": ep(), "keys": {"p256dh": UA_PUB, "auth": AUTH}}, headers=H).status_code for _ in range(11)]
    assert codes[-1] == 429 and codes[0] == 200


def test_push_text_hides_stocks_by_default_and_sends_once(on):
    _, sent = on
    a, cl = person()
    sub_on(cl)
    note(a), note(a, "鴻海（2317）到目標價")
    assert webpush.flush([a]) == 1 and webpush.flush([a]) == 0 and len(sent) == 1
    url, k = sent[0]
    assert json.loads(k["data"]) == {"title": "你有 2 則新通知", "body": ""}
    assert k["timeout"] == 5 and k["allow_redirects"] is False and k["headers"]["Content-Encoding"] == "aes128gcm"
    my_feed.save_prefs(a, {"push_detail": True})
    note(a)
    webpush.flush()
    assert json.loads(sent[1][1]["data"]) == {"title": "測試股A（9901）已觸及你設的價位", "body": "你設的上漲提醒價 1,000 元。"}


def test_quiet_hours_hold_then_send(on):
    mp, sent = on
    a, cl = person()
    sub_on(cl)
    note(a)
    mp.setattr(webpush, "in_quiet", lambda p, hm: True)
    assert webpush.flush() == 0 and sent == []
    mp.setattr(webpush, "in_quiet", lambda p, hm: False)
    assert webpush.flush() == 1 and len(sent) == 1


def test_quiet_window():
    p = my_feed.default_prefs()
    assert [webpush.in_quiet(p, x) for x in ("21:59", "22:00", "03:00", "06:59", "07:00")] == [False, True, True, True, False]
    assert webpush.in_quiet({**p, "quiet": False}, "23:00") is False
    assert webpush.in_quiet({**p, "quiet_from": "12:00", "quiet_to": "13:00"}, "12:30") is True


def test_logout_removes_this_device_only(on):
    a, c1 = person()
    c2 = client(a)
    sub_on(c1, dev="a" * 24), sub_on(c2, dev="b" * 24)
    assert count(a) == 2
    c1.post("/auth/logout", headers=H)
    assert count(a) == 1 and c2.get("/api/my/push").get_json()["devices"][0]["current"] is True
    c2.post("/auth/logout_all", headers=H)
    assert count(a) == 0


def _google_login(mp, cl, sub):
    """走真正的登入回呼（只換掉連 Google 的那一步）。"""
    class R:
        status_code = 200

        @staticmethod
        def json():
            return {"id_token": "x"}
    mp.setattr(members.requests, "post", lambda *a, **k: R)
    mp.setattr(members, "verify_id_token", lambda *a, **k: {"sub": sub, "email": sub + "@example.com", "name": "小華"})
    mp.setattr(login_watch, "send_mail", lambda *a, **k: True)
    cl.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "st", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 300}))
    r = cl.get("/auth/google/callback?state=st&code=c")
    assert r.status_code == 302 and r.headers["Location"].endswith("login=ok")


@pytest.mark.parametrize("dev", ["d" * 24, None])
def test_switching_account_on_same_device_kills_old_subscription(on, dev):
    """沒有登出就直接換帳號登入：舊帳號的訂閱在登入完成那一刻就刪除；之後舊帳號的通知送不到這台。
    dev=None：瀏覽器沒有裝置 cookie 時，用前一次登入的 cookie 認出同一台。"""
    mp, sent = on
    (a, cl), (b, _) = person(), person()
    sub_on(cl, dev=dev)
    assert count(a) == 1
    post = webpush.requests.post
    _google_login(mp, cl, b)
    mp.setattr(webpush.requests, "post", post)
    assert cl.get("/api/my/feed").get_json()["account"]["email_masked"] and count(a) == 0
    note(a)
    webpush.flush()
    assert sent == [] and cl.get("/api/my/push").get_json()["devices"] == []


def test_same_browser_subscribed_by_another_account_moves(on):
    _, sent = on
    (a, ca), (b, cb) = person(), person()
    u = ep()
    sub_on(ca, u, dev="a" * 24), sub_on(cb, u, dev="c" * 24)
    assert (count(a), count(b)) == (0, 1)
    note(a)
    webpush.flush()
    assert sent == []


@pytest.mark.parametrize("how", ["revoked", "sess_ver", "expired", "suspended"])
def test_ended_login_is_checked_again_before_sending(on, how):
    _, sent = on
    a, cl = person()
    sub_on(cl)
    note(a)
    with members._store()._conn() as c:
        if how == "revoked":
            members.revoke_cookie(cl.get_cookie(members.COOKIE).value)
        elif how == "sess_ver":
            c.execute("UPDATE member_status SET sess_ver=sess_ver+1 WHERE sub=?", (a,))
        elif how == "expired":
            c.execute("UPDATE member_push SET exp=? WHERE sub=?", (int(time.time()) - 1, a))
        else:
            c.execute("UPDATE member_status SET disabled=1 WHERE sub=?", (a,))
    assert webpush.flush() == 0 and sent == [] and count(a) == 0


@pytest.mark.parametrize("code,left", [(404, 0), (410, 0), (500, 1), (429, 1)])
def test_dead_subscription_removed(on, code, left):
    mp, _ = on
    a, cl = person()
    sub_on(cl)
    mp.setattr(mp.R, "status_code", code)
    r = cl.post("/api/my/push/test", json={}, headers=H)
    assert r.status_code == (409 if not left else 502) and count(a) == left


def test_delete_account_clears_devices(on):
    a, cl = person()
    sub_on(cl)
    assert cl.post("/api/my/account/delete", json={"confirm": "刪除"}, headers=H).status_code == 200 and count(a) == 0


def test_logs_never_contain_endpoint_or_key(on, caplog):
    mp, _ = on
    a, cl = person()
    sub_on(cl)
    note(a)

    def boom(url, **k):
        raise webpush.requests.exceptions.ConnectionError(url)
    mp.setattr(webpush.requests, "post", boom)
    webpush.flush()
    assert "ConnectionError" in caplog.text and "fcm.googleapis.com" not in caplog.text and "9901" not in caplog.text and a not in caplog.text


def test_without_key_nothing_starts(on, caplog):
    """站主沒設定金鑰：不收訂閱、不送、不提供背景程式，頁面拿不到按鈕需要的資料。"""
    mp, sent = on
    a, ca = person()
    sub_on(ca)
    mp.delenv("WEBPUSH_VAPID_PRIVATE")
    note(a)
    mp.setattr(webpush, "_send", lambda *k: sent.append(k))
    assert webpush.flush() == 0 and webpush.flush([a]) == 0 and sent == []
    assert ca.get("/api/my/push").get_json() == {"enabled": False}
    assert ca.post("/api/my/push", json={"endpoint": ep(), "keys": {"p256dh": UA_PUB, "auth": AUTH}}, headers=H).status_code == 503
    assert ca.post("/api/my/push/test", json={}, headers=H).status_code == 503
    assert ca.get("/sw.js").status_code == 200                # 說明頁和推播金鑰無關
    assert "WEBPUSH" not in caplog.text                       # 沒設定是正常狀態，不當錯誤記


def test_service_worker_stores_nothing(on):
    r = appmod.app.test_client().get("/sw.js")
    js = r.get_data(as_text=True)
    assert r.status_code == 200 and r.mimetype == "text/javascript" and "no-cache" in r.headers["Cache-Control"]
    assert "'push'" in js and "'notificationclick'" in js and "caches" not in js and "indexedDB" not in js
    assert "worker-src 'self'" in appmod._CSP
