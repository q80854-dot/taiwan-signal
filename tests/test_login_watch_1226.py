"""2026-12-26 登入偵測（站主核准）：IP 網段＋常用裝置判斷可疑登入，寄信提醒帳號本人；資安面板只給站主、不含 IP 與會員身分。"""
import json
import time

import pytest

import login_watch as LW


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    from state_store import store
    for k in [LW._META_EVENTS, LW._META_STATS, LW._META_CFG, LW._prof_key("owner")]:
        store.set_meta(k, None)
    LW._mail_last.clear(); LW._fail_hits.clear(); LW._fail_mail_last.clear()
    sent = []
    monkeypatch.setattr(LW, "_send_async", lambda to, subj, body, who, now: sent.append((to, subj, body, who)))
    monkeypatch.setattr(LW, "mail_ready", lambda: True)
    monkeypatch.setattr(LW, "_owner_email", lambda: "owner@example.com")
    monkeypatch.setattr(LW, "_telegram", lambda ev, link="": sent.append(("telegram", ev["level"], "", "")))
    yield sent


def _login(owner, ip="203.0.113.7", ua="Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537", dev=None,
           sub="sub-a", email="a@example.com", fails=0, channel="google"):
    import app as A
    from flask import Response
    hdr = {"User-Agent": ua, "CF-Connecting-IP": ip}
    if dev:
        hdr["Cookie"] = f"{LW.DEV_COOKIE}={dev}"
    with A.app.test_request_context("/auth/google/callback", headers=hdr):
        from flask import request
        resp = Response("x")
        ev = LW.on_login(channel, resp, request, owner=owner, sub=sub,
                         email="" if channel == "admin" else email, fails=fails)   # 後台密碼登入沒有信箱 → 寄給站主
        ck = [h for h in resp.headers.getlist("Set-Cookie") if h.startswith(LW.DEV_COOKIE + "=")]
    return ev, ck


def test_net_and_kind():
    assert LW.net_of("203.0.113.77") == "203.0.113.0/24"
    assert LW.net_of("2001:db8:1234:5678::1") == "2001:db8:1234::/48"
    assert LW.net_of("::ffff:198.51.100.9") == "198.51.100.0/24"
    assert LW.net_of("not-an-ip") == ""
    assert LW.ua_kind("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit Version/17 Mobile Safari/604") == "Safari／iOS"
    assert LW.ua_kind("Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537 Edg/120") == "Edge／Windows"
    assert LW.ua_kind("Mozilla/5.0 (X11; Linux x86_64; rv:120) Gecko Firefox/120") == "Firefox／Linux"


def test_assess_levels():
    now = time.time()
    assert LW.assess({}, "d", "n", "k", now, 0)["level"] == "baseline"
    p = LW.learn({}, "d1", "n1", "Chrome／Windows", now)
    assert LW.assess(p, "d1", "n1", "Chrome／Windows", now + 3600, 0)["level"] == "normal"
    r = LW.assess(p, "d2", "n1", "Chrome／Windows", now + 3600, 0)
    assert r["level"] == "notice" and r["signals"] == ["new_dev"]
    r = LW.assess(p, "d2", "n2", "Firefox／Linux", now + 3600, 0)
    assert r["level"] == "suspicious" and set(r["signals"]) == {"new_dev", "new_net", "new_kind"}
    r = LW.assess(p, "d1", "n1", "Chrome／Windows", now + 60, 5)
    assert "fails" in r["signals"] and r["level"] == "notice"
    r = LW.assess(p, "d1", "n9", "Chrome／Windows", now + 300, 0)
    assert "fast_hop" in r["signals"]


def test_odd_hour_needs_history():
    from datetime import datetime
    base = datetime(2026, 12, 1, 9, 0, tzinfo=LW.TPE).timestamp()
    p = {}
    for i in range(10):
        p = LW.learn(p, "d1", "n1", "k", base + i * 86400)
    r = LW.assess(p, "d1", "n1", "k", datetime(2026, 12, 12, 3, 0, tzinfo=LW.TPE).timestamp(), 0)
    assert r["signals"] == ["odd_hour"] and r["level"] == "normal"


def test_member_flow_mails_only_on_risky_and_keeps_device(_clean):
    sent = _clean
    ev, ck = _login(False)
    assert ev["level"] == "baseline" and ck, "第一次登入建立基準並發裝置代號"
    tok = ck[0].split(";")[0].split("=", 1)[1]
    assert "HttpOnly" in ck[0] and "Secure" in ck[0]
    assert sent == []                                    # 會員預設：基準與常用都不寄
    ev2, _ = _login(False, dev=tok)
    assert ev2["level"] == "normal" and ev2["mail"] == "skip_mode" and sent == []
    ev3, _ = _login(False, ip="198.51.100.20", ua="Mozilla/5.0 (X11; Linux x86_64) Firefox/120")
    assert ev3["level"] == "suspicious" and ev3["mail"] == "queued"
    to, subj, body, who = sent[-1]
    assert to == "a@example.com" and who == "member" and "可疑" in subj
    assert "198.51.100" not in body and "203.0.113" not in body   # 信中不含 IP
    assert "登出所有裝置" in body and "不會要求你回信提供密碼" in body
    # 同一帳號 5 分鐘內不重寄
    ev4, _ = _login(False, ip="192.0.2.50", ua="Mozilla/5.0 (Android 14) Chrome/120 Mobile")
    assert ev4["mail"] == "skip_gap"


def test_owner_mails_every_login_and_suspicious_not_learned(_clean):
    sent = _clean
    ev, ck = _login(True, channel="admin")
    tok = ck[0].split(";")[0].split("=", 1)[1]
    assert ev["level"] == "baseline" and ev["mail"] == "queued" and sent[-1][0] == "owner@example.com"
    LW._mail_last.clear()
    ev2, _ = _login(True, ip="198.51.100.20", ua="Mozilla/5.0 (X11; Linux x86_64) Firefox/120", channel="admin")
    assert ev2["level"] == "suspicious"
    assert ("telegram", "suspicious", "", "") in sent
    from state_store import store
    prof = store.get_meta(LW._prof_key("owner"))
    assert ev2["dev"] not in prof["devs"] and prof["n"] == 1     # 可疑的不學進常用
    s = LW.summary()
    assert s["pending_trust"] and s["owner_susp_24h"] == 1
    r = LW.trust_recent()
    assert r["ok"] and "加入常用" in r["msg"]
    prof = store.get_meta(LW._prof_key("owner"))
    assert ev2["dev"] in prof["devs"]
    s = LW.summary()
    assert not s["pending_trust"] and s["owner_susp_24h"] == 0
    LW._mail_last.clear()
    ev3, _ = _login(True, dev=tok, channel="admin")
    assert ev3["level"] == "normal"


def test_mail_modes_and_cap(_clean, monkeypatch):
    sent = _clean
    LW.set_mode("member", "all")
    ev, _ = _login(False)
    assert ev["mail"] == "queued"                        # 每次都寄：連基準那次也寄
    LW.set_mode("member", "off")
    LW._mail_last.clear()
    ev, _ = _login(False, ip="198.51.100.9", ua="Mozilla/5.0 (X11; Linux) Firefox/1")
    assert ev["mail"] == "skip_mode"
    with pytest.raises(ValueError):
        LW.set_mode("member", "spam")
    LW.set_mode("member", "risky")
    LW._mail_last.clear()
    monkeypatch.setattr(LW, "_day_mail_count", lambda now: LW.MAIL_DAY_MAX)
    ev, _ = _login(False, ip="192.0.2.9", ua="Mozilla/5.0 (Macintosh; Mac OS X) Safari/605")
    assert ev["mail"] == "skip_cap"


def test_no_mail_setup_is_reported(_clean, monkeypatch):
    monkeypatch.setattr(LW, "mail_ready", lambda: False)
    ev, _ = _login(True, channel="admin")
    assert ev["mail"] == "no_mail"
    assert LW.summary()["today"]["owner"]["mail_unset"] == 1


def test_admin_fail_burst_mails_owner_once(_clean):
    sent = _clean
    for _ in range(5):
        LW.on_admin_fail("203.0.113.40")
    mails = [x for x in sent if x[0] == "owner@example.com"]
    assert len(mails) == 1 and "後台密碼連續輸錯" in mails[0][1] and "203.0.113" not in mails[0][2]
    assert LW.summary()["today"]["owner"]["fail_burst"] == 1


def test_summary_has_no_ip_and_no_member_identity(_clean):
    _login(False, sub="secret-sub-123", email="member-private@example.com")
    _login(False, sub="secret-sub-123", email="member-private@example.com", ip="198.51.100.3",
           ua="Mozilla/5.0 (X11; Linux) Firefox/1")
    _login(True, channel="admin")
    blob = json.dumps(LW.summary(), ensure_ascii=False)
    for bad in ("203.0.113", "198.51.100", "secret-sub-123", "member-private", "owner@example.com"):
        assert bad not in blob
    s = LW.summary()
    assert s["today"]["member"]["total"] == 2 and s["today"]["member"]["suspicious"] == 1
    assert s["today"]["owner"]["total"] == 1 and len(s["recent"]) == 1
    assert len(s["days"]) == LW.STATS_DAYS


def test_forget_member_resets_baseline(_clean):
    _login(False)
    LW.forget_member("sub-a")
    ev, _ = _login(False, ip="198.51.100.3", ua="Mozilla/5.0 (X11; Linux) Firefox/1")
    assert ev["level"] == "baseline"


def test_errors_never_break_login(monkeypatch):
    import app as A
    from flask import Response, request

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(LW, "_store", boom)
    with A.app.test_request_context("/x", headers={"User-Agent": "UA"}):
        assert LW.on_login("google", Response("x"), request, owner=False, sub="s") is None


def test_hooks_are_wired():
    import inspect
    import admin_auth
    import members
    src = inspect.getsource(admin_auth.login)
    assert "login_watch.on_login(\"admin\"" in src and "admin_fails_before" in src and "on_admin_fail" in src
    assert src.index("admin_fails_before") < src.index("_fails.pop(ip, None)")   # 先記失敗次數再清
    assert "login_watch.on_login(\"google\"" in inspect.getsource(members._finish_login)
    assert "forget_member" in inspect.getsource(members.auth_logout_all)


def test_security_center_actions_and_snapshot(_clean):
    import security_center as SC
    with pytest.raises(ValueError):
        SC.act("mail_mode", who="member", mode="bad")
    r = SC.act("mail_mode", who="owner", mode="risky")
    assert r["ok"] and "新環境與可疑才寄" in r["msg"]
    assert LW.config()["owner"] == "risky"
    assert SC.act("trust_login")["msg"] == "沒有待確認的可疑登入"
    assert SC.act("forget_devices")["ok"]
    _login(True, channel="admin")
    LW._mail_last.clear()
    _login(True, ip="198.51.100.20", ua="Mozilla/5.0 (X11; Linux x86_64) Firefox/120", channel="admin")
    snap = SC.snapshot()
    assert snap["logins"]["owner_susp_24h"] == 1
    assert snap["level"] == "alert" and any("可疑登入" in i["text"] for i in snap["issues"])
    assert "198.51.100" not in json.dumps(snap, ensure_ascii=False)


def test_dashboard_section_owner_only_and_escaped():
    from tests._appsrc import dashboard_part
    html = dashboard_part("20e-body-diag-members.html")
    i = html.index('id="sec-lw"')
    assert html.rfind("<!--owner-only:start", 0, i) > html.rfind("<!--owner-only:end", 0, i)
    js = dashboard_part("40e-security-center.js")
    body = js[js.index("function _secLw("):js.index("const _secArm")]
    assert "escH(" in body and "innerHTML" not in body
    assert "body.who=btn.dataset.who" in js
