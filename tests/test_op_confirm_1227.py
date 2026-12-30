"""12/27 站主要求：重大操作後通知本人確認，回「不是我」就凍結帳號、保全證據、寄證據包。每一條對應一個攻擊情境或站主會遇到的狀況。"""
import csv
import io
import json
import re
import time
import uuid
import zipfile

import pytest

import admin_auth
import app as app_module
import login_watch
import members
import op_confirm as oc
import op_trace
import owner_audit
import protect
import security_center
import telegram_bot

SUB, PW = "309876543210987654321", "admin-password-for-test"
H = {"X-TS": "1", "Origin": "https://localhost"}
IP = "203.0.114.77"


@pytest.fixture()
def env(monkeypatch):
    for k, v in {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec", "OWNER_EMAILS": "owner@example.com", "ADMIN_PASSWORD": PW,
                 "PUBLIC_BASE_URL": "https://site.example", "BACKUP_SMTP_USER": "u@example.com", "BACKUP_SMTP_PASS": "x"}.items():
        monkeypatch.setenv(k, v)
    for k in ("STEPUP_ENABLED", "OWNER_UNFREEZE", "OWNER_SAFE_EMAIL", "OWNER_SUBS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    box = {"mail": [], "tg": [], "rdap": [], "mail_ok": True, "tg_ok": True}
    monkeypatch.setattr(login_watch, "send_mail", lambda to, s, b, files=None: box["mail"].append((to, s, b, files)) or box["mail_ok"])
    monkeypatch.setattr(login_watch, "on_owner_use", lambda *a: False)      # 使用中提醒另外測（test_input_rules_1231）
    monkeypatch.setattr(oc, "RETRY_WAIT", 0)
    monkeypatch.setattr(oc, "_tg_ready", lambda: True)
    monkeypatch.setattr(oc, "_telegram", lambda text, doc=None: box["tg"].append((text, doc)) or box["tg_ok"])
    monkeypatch.setattr(oc, "rdap", lambda ip, raw=None: box["rdap"].append(ip) or {"結果": "查到", "網路名稱": "TEST-NET", "國家或地區": "TW", "登記單位": ["測試電信"],
                                                                         "濫用回報信箱": ["abuse@isp.example"], "網段": "a - b", "資料來源": "x"})
    monkeypatch.setattr(op_trace, "_get", lambda url, raw, *a, **k: (None, "查詢失敗（測試不連網）", url))
    monkeypatch.setattr(oc, "_bg", lambda fn, *a: fn(*a))          # 背景工作改成當場做完
    monkeypatch.setattr(security_center, "_notify", lambda t: None)
    members._ready["ok"] = False
    protect.clear_bans()
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    with oc._conn() as c:
        c.execute("DELETE FROM op_confirm")
    with op_trace._conn() as c:
        c.execute("DELETE FROM op_trail")
    op_trace._buf.clear()
    oc._store().delete_meta(oc.FREEZE_META + SUB)
    members.upsert_member(SUB, "owner@example.com", "站主")
    with members._store()._conn() as c:
        c.execute("UPDATE member_status SET disabled=0 WHERE sub=?", (SUB,))
    members.invalidate_member(SUB)
    yield box
    oc._store().delete_meta(oc.FREEZE_META + SUB)
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_status WHERE sub=?", (SUB,))
    members.invalidate_member(SUB)
    protect.STRICT["until"] = 0.0


def _client():
    c = app_module.app.test_client()
    m, st = members.get_member(SUB), members.status_of(SUB)
    c.set_cookie(members.COOKIE, members.sign({"sub": SUB, "exp": int(time.time()) + 3600, "g": members._gen(m), "v": int(st["sess_ver"] or 0),
                                               "r": uuid.uuid4().hex}), domain="localhost")
    c.set_cookie(admin_auth.COOKIE, admin_auth.issue(), domain="localhost")
    return c


def _act(c, action="clear_bans"):
    return c.post("/api/admin/security/act", json={"action": action}, headers=dict(H, **{"CF-Connecting-IP": IP, "User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120"}),
                  base_url="https://localhost")


def _link(text):
    return re.search(r"https://site\.example(/op/\S+)", text).group(1)


def _page(path, ans=None):
    c = app_module.app.test_client()                                  # 不帶任何登入
    return c.post(path, data={"ans": ans}, base_url="https://localhost") if ans else c.get(path, base_url="https://localhost")


def _row():
    with oc._conn() as c:
        return dict(c.execute("SELECT * FROM op_confirm ORDER BY at DESC, id LIMIT 1").fetchone())


def test_operation_sends_mail_and_telegram_with_link(env):
    assert _act(_client()).status_code == 200
    (to, subj, body, _), (tg, _) = env["mail"][0], env["tg"][0]
    assert to == "owner@example.com" and "解除所有暫時封鎖" in subj and _link(body) == _link(tg)
    assert IP not in body and IP not in tg and _row()["mail"] == "sent" and _row()["tg"] == "sent"
    assert IP not in json.dumps(_row()), "來源位址要加密保存"


def test_rejected_or_exempt_operation_is_silent(env):
    c = _client()
    assert _act(c, "nope").status_code == 400
    assert _act(app_module.app.test_client()).status_code in (401, 403)
    assert _act(c, "strict_off").status_code == 200 and len(env["mail"]) == 1
    assert c.post("/api/admin/security/act", json={"action": "strict_on", "hours": 1}, headers=H, base_url="https://localhost").status_code == 200
    assert len(env["mail"]) == 1, "收緊防護不用確認"


def test_opening_link_does_nothing_and_button_records(env):
    _act(_client())
    p = _link(env["mail"][0][2])
    r = _page(p)
    assert r.status_code == 200 and "不是我，立刻凍結帳號" in r.get_data(as_text=True) and _row()["state"] == "open"
    assert r.headers["Referrer-Policy"] == "no-referrer" and "no-store" in r.headers["Cache-Control"] and "script-src" not in r.headers["Content-Security-Policy"]
    assert app_module.app.test_client().head(p, base_url="https://localhost").status_code == 200 and _row()["state"] == "open"
    assert "已記錄：是你本人" in _page(p, "yes").get_data(as_text=True) and _row()["state"] == "mine"


def test_bad_links(env):
    _act(_client())
    p = _link(env["mail"][0][2])
    for bad in (p[:-1] + ("0" if p[-1] != "0" else "1"), p.split(".")[0], "/op/x.y", "/op/" + "é" * 5):
        assert _page(bad, "no").status_code == 404
    assert _row()["state"] == "open" and not oc.frozen(SUB)
    with oc._conn() as c:
        c.execute("UPDATE op_confirm SET at = at - ?", (oc.LINK_TTL + 10,))
    assert "已超過 7 天" in _page(p, "no").get_data(as_text=True) and not oc.frozen(SUB)


def test_not_me_freezes_account_and_sends_evidence(env):
    c = _client()
    _act(c)
    p = _link(env["mail"][0][2])
    assert "站主帳號已凍結" in _page(p, "no").get_data(as_text=True)
    assert c.get("/api/me", base_url="https://localhost").get_json()["user"] is None, "既有登入立刻失效"
    assert _act(c).status_code == 401
    assert not admin_auth.valid(c.get_cookie(admin_auth.COOKIE, domain="localhost").value)
    assert env["rdap"] == [IP]
    to, subj, body, files = env["mail"][-1]
    assert "證據包" in subj and IP in body and "測試電信" in body and "警" in body and files[0][0].endswith(".zip")
    z = zipfile.ZipFile(io.BytesIO(files[0][1]))
    names = z.namelist()
    assert len(names) == 7 and z.testzip() is None
    snap = json.loads(z.read([n for n in names if "原始證據" in n][0]))
    assert snap["重大操作與登入（30 天）"][0]["ip"] == IP and "ua" in snap["重大操作與登入（30 天）"][0]
    assert all(not str(v).startswith("讀取失敗") for v in snap.values())
    rows = list(csv.reader(io.StringIO(z.read([n for n in names if n.endswith(".csv")][0]).decode("utf-8-sig"))))
    assert any(IP in r for r in rows)
    import hashlib
    sums = z.read([n for n in names if "雜湊" in n][0]).decode("utf-8-sig")
    assert all(hashlib.sha256(z.read(n)).hexdigest() in sums for n in names if "雜湊" not in n)
    assert env["tg"][-1][1][1] == files[0][1] and _row()["pack"] == "sent"
    acts = [r["action"] for r in owner_audit.recent(5)]
    assert "op_not_mine" in acts and "account_freeze" in acts


def test_evidence_cannot_be_changed_or_deleted(env):
    _act(_client())
    _page(_link(env["mail"][0][2]), "no")
    for q in ("UPDATE op_evidence SET body='x'", "DELETE FROM op_evidence"):
        with pytest.raises(Exception):
            with oc._conn() as c:
                c.execute(q)
    assert len(oc._parts(_row()["id"])) == 2


def test_not_me_still_works_after_someone_pressed_yes_but_not_the_reverse(env):
    _act(_client())
    p = _link(env["mail"][0][2])
    _page(p, "yes")
    assert "站主帳號已凍結" in _page(p, "no").get_data(as_text=True)
    n = len(env["mail"])
    assert "站主帳號已凍結" in _page(p, "yes").get_data(as_text=True) and oc.frozen(SUB)
    _page(p, "no")
    assert len(env["mail"]) == n, "重複按不會重複寄"


def test_unfreeze_needs_a_new_word_in_render(env, monkeypatch):
    monkeypatch.setenv("OWNER_UNFREEZE", "old-word-1")                # 凍結前就在的字不算
    _act(_client())
    _page(_link(env["mail"][0][2]), "no")
    assert oc.try_unfreeze(SUB) == "frozen" and members.status_of(SUB)["disabled"]
    monkeypatch.setenv("OWNER_UNFREEZE", "abc")
    assert oc.try_unfreeze(SUB) == "frozen"
    monkeypatch.setenv("OWNER_UNFREEZE", "new-word-2")
    assert oc.try_unfreeze("999") == "" and oc.try_unfreeze(SUB) == "done"
    assert not members.status_of(SUB)["disabled"] and oc.try_unfreeze(SUB) == "" and _act(_client()).status_code == 200
    _page(_link(env["mail"][-1][2]), "no")
    assert oc.try_unfreeze(SUB) == "frozen", "同一個字不能解除第二次凍結"


def test_second_report_while_frozen_keeps_the_way_out(env, monkeypatch):
    """凍結後站主設好新字，登入前又按了另一封信的「不是我」：剛設的字仍然有效，不會被鎖在外面。"""
    c = _client()
    _act(c)
    _act(c, "strict_off")
    _page(_link(env["mail"][0][2]), "no")
    monkeypatch.setenv("OWNER_UNFREEZE", "new-word-9")
    _page(_link(env["mail"][1][2]), "no")
    assert oc.try_unfreeze(SUB) == "done"


def test_interrupted_answer_can_be_pressed_again(env, monkeypatch):
    _act(_client())
    p = _link(env["mail"][0][2])
    real = oc.freeze
    monkeypatch.setattr(oc, "freeze", lambda *a: (_ for _ in ()).throw(RuntimeError()))
    r = _page(p, "no")
    assert r.status_code == 503 and "馬上再試一次" in r.get_data(as_text=True) and _row()["state"] == "open"
    monkeypatch.setattr(oc, "freeze", real)
    r = app_module.app.test_client().post(p, data={"ans": "no"}, base_url="https://localhost", headers={"Origin": "null"})   # no-referrer 頁面送出的表單
    assert "站主帳號已凍結" in r.get_data(as_text=True) and oc.frozen(SUB)


def test_google_login_is_refused_while_frozen(env, monkeypatch):
    _act(_client())
    _page(_link(env["mail"][0][2]), "no")

    class R:
        status_code = 200

        def json(self):
            return {"id_token": "x"}
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: R())
    monkeypatch.setattr(members, "verify_id_token", lambda *a, **k: {"sub": SUB, "email": "owner@example.com", "name": "站主"})

    def login():
        c = app_module.app.test_client()
        c.set_cookie(members.OAUTH_COOKIE, members.sign({"s": "st", "n": "n", "c": members.TERMS_VERSION, "exp": int(time.time()) + 300}), domain="localhost")
        return c.get("/auth/google/callback?state=st&code=c", base_url="https://localhost").headers["Location"]
    assert login().endswith("login=frozen")
    monkeypatch.setenv("OWNER_UNFREEZE", "new-word-3")
    assert login().endswith("login=ok")


def test_drill_does_not_freeze_or_look_up(env):
    c = _client()
    assert _act(c, "confirm_test").get_json()["ok"]
    assert "演練完成" in _page(_link(env["mail"][0][2]), "no").get_data(as_text=True)
    assert not oc.frozen(SUB) and env["rdap"] == [] and "【演練】" in env["mail"][-1][1] and _act(c).status_code == 200


def test_partial_freeze_is_reported(env, monkeypatch):
    _act(_client())
    monkeypatch.setattr(admin_auth, "revoke_all", lambda: False)
    t = _page(_link(env["mail"][0][2]), "no").get_data(as_text=True)
    assert "失敗，請用下面的步驟手動處理" in t and oc.frozen(SUB)
    assert "登出所有後台登入：失敗" in env["mail"][-1][2]


def test_failed_mail_is_retried_without_repeating_telegram(env):
    env["mail_ok"] = False
    _act(_client())
    assert _row()["mail"] == "fail"
    oc.sweep(time.time() + 40000)
    assert _row()["tries"] == 2 and len(env["tg"]) == 1
    env["mail_ok"] = True
    oc.sweep(time.time() + 40000)
    assert _row()["mail"] == "sent" and len(env["tg"]) == 1
    n = len(env["mail"])
    oc.sweep(time.time() + 40000)
    assert len(env["mail"]) == n


def test_failed_telegram_is_retried_without_repeating_mail(env):
    """信箱被別人看到時，Telegram 是唯一可靠的通知：信寄到了也要把 Telegram 補送出去。"""
    env["tg_ok"] = False
    _act(_client())
    assert _row()["mail"] == "sent" and _row()["tg"] == "fail"
    p = _link(env["mail"][0][2])
    env["tg_ok"] = True
    oc.sweep(time.time() + 40000)
    assert _row()["tg"] == "sent" and len(env["mail"]) == 1
    env["tg_ok"] = False
    _page(p, "no")
    assert _row()["pack"] == "mail" and len(env["mail"]) == 2
    env["tg_ok"] = True
    oc.sweep(time.time() + 40000)
    assert _row()["pack"] == "sent" and len(env["mail"]) == 2 and env["tg"][-1][1]


def test_retries_back_off_and_stop(env):
    env["mail_ok"] = env["tg_ok"] = False
    _act(_client())
    _page(_link(env["mail"][0][2]), "no")
    t = [n for n in range(0, 400000, 300) if (lambda a: oc.sweep(time.time() + n) or _row()["pack_tries"] > a)(_row()["pack_tries"])]
    assert len(t) == oc.MAX_TRIES - 1 and 60000 < t[-1] < 100000


def test_second_mailbox_failure_is_retried(env, monkeypatch):
    monkeypatch.setenv("OWNER_SAFE_EMAIL", "safe@example.com")
    got = []
    monkeypatch.setattr(login_watch, "send_mail", lambda to, *a: got.append(to) or not (to == "safe@example.com" and got.count(to) == 1))
    assert oc._mail("s", "b") == "sent" and got == ["owner@example.com", "safe@example.com", "safe@example.com"]


def test_temporary_read_failure_does_not_lose_evidence(env, monkeypatch):
    real, n = admin_auth.fail_summary, []
    monkeypatch.setattr(admin_auth, "fail_summary", lambda: n.append(1) or (real() if len(n) > 1 else (_ for _ in ()).throw(OSError())))
    _act(_client())
    _page(_link(env["mail"][0][2]), "no")
    assert "讀取失敗" not in oc._parts(_row()["id"])["snapshot"]["body"]


def test_seen_count_does_not_double_count_logins(env):
    now = int(time.time())
    ev = [{"at": now - 3600.4, "dev": "d9", "net": "n9"}, {"at": now + 0.2, "dev": "d9", "net": "n9"}]
    oc._store().set_meta(login_watch._META_EVENTS, ev)
    ids = []
    for at in (now - 3600, now):
        with app_module.app.test_request_context("/", headers={"CF-Connecting-IP": IP}):
            ids.append(oc.create("用 Google 登入網站", "login", "ok", SUB, "d9"))
        oc._set(ids[-1], at=at, net="n9")
    try:
        assert oc.trace(ids[1])["同一個裝置"]["紀錄中出現次數（不含這一次）"] == 1
    finally:
        oc._store().set_meta(login_watch._META_EVENTS, None)


def test_pack_resumes_after_restart_and_keeps_first_evidence(env, monkeypatch):
    _act(_client())
    monkeypatch.setattr(oc, "_bg", lambda fn, *a: None)               # 按下後程序重啟：背景工作沒做
    _page(_link(env["mail"][0][2]), "no")
    assert oc._parts(_row()["id"]) == {}
    env["mail_ok"] = False
    oc.sweep(time.time() + 40000)
    first = oc._parts(_row()["id"])["snapshot"]["sha256"]
    assert _row()["pack"] == "tg"
    docs = sum(1 for _, d in env["tg"] if d)
    env["mail_ok"] = True
    oc.sweep(time.time() + 40000)
    assert _row()["pack"] == "sent" and oc._parts(_row()["id"])["snapshot"]["sha256"] == first and sum(1 for _, d in env["tg"] if d) == docs == 1


def test_sources_of_unreported_operations_expire(env):
    _act(_client())
    oc.sweep(time.time() + oc.SRC_KEEP + 60)
    assert _row()["src_enc"] == ""
    oc.sweep(time.time() + oc.ROW_KEEP + 60)
    with oc._conn() as c:
        assert dict(c.execute("SELECT COUNT(*) AS n FROM op_confirm").fetchone())["n"] == 0


def test_no_smtp_still_uses_telegram_and_panel_says_so(env, monkeypatch):
    monkeypatch.delenv("BACKUP_SMTP_PASS")
    c = _client()
    _act(c)
    assert not env["mail"] and _row()["mail"] == "unset" and _row()["tg"] == "sent"
    p = oc.panel()
    assert p["mail_ready"] is False and p["rows"][0]["mail"] == "沒有設定寄件信箱"
    assert "/op/" not in json.dumps(p) and IP not in json.dumps(p) and _row()["id"] not in json.dumps(p), "面板不可以露出連結"
    _page(_link(env["tg"][0][0]), "no")
    assert _row()["pack"] == "sent" and env["tg"][-1][1]


def test_second_mailbox(env, monkeypatch):
    monkeypatch.setenv("OWNER_SAFE_EMAIL", "safe@example.com")
    _act(_client())
    assert [m[0] for m in env["mail"]] == ["owner@example.com", "safe@example.com"]


def test_owner_login_mail_has_link_and_member_does_not(env):
    ev = {"at": time.time(), "via": "google", "kind": "Chrome／Windows", "level": "suspicious", "signals": [], "score": 5}
    with app_module.app.test_request_context("/auth/google/callback", headers={"CF-Connecting-IP": IP}):
        link = oc.login_link("google", SUB, "d1")
    assert link in login_watch._compose(ev, True, link)[1] and "/op/" not in login_watch._compose(ev, False)[1]
    assert not [r for r in oc.panel()["rows"]]
    assert "站主帳號已凍結" in _page(link.replace("https://site.example", ""), "no").get_data(as_text=True)


def test_host_header_cannot_change_link(env, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://site.example")
    with app_module.app.test_request_context("/", base_url="https://evil.example"):
        assert oc._base() == "https://site.example"


def test_every_guarded_endpoint_confirms(env):
    """掛了兩步驟驗證的端點都會通知（同一個裝飾器）；資安處置裡放寬防護的動作也都在內。"""
    import inspect
    import stepup
    src = inspect.getsource(stepup.required)
    assert src.count("return _then_confirm(f, label, a, k)") == 2 and "confirm_test" not in security_center.TWO_STEP


class _Resp:
    def __init__(self, code, body=None, loc=""):
        self.status_code, self._b, self.headers = code, body, {"Location": loc}

    def json(self):
        return self._b


def test_rdap_only_follows_registries(monkeypatch):
    import requests
    seen = []
    body = {"startAddress": "1.0.0.0", "endAddress": "1.0.0.255", "name": "NET", "country": "TW", "entities": [
        {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "測試電信"]]],
         "entities": [{"roles": ["abuse"], "vcardArray": ["vcard", [["email", {}, "text", "abuse@isp.example"]]]}]}, "壞資料"]}

    def get(url, **k):
        seen.append(url)
        assert k["allow_redirects"] is False
        return _Resp(302, loc="https://rdap.apnic.net/ip/1.0.0.1") if "arin" in url else _Resp(200, body)
    monkeypatch.setattr(requests, "get", get)
    r = oc.rdap("1.0.0.1")
    assert r["登記單位"] == ["測試電信"] and r["濫用回報信箱"] == ["abuse@isp.example"] and len(seen) == 2
    monkeypatch.setattr(requests, "get", lambda url, **k: seen.append(url) or _Resp(302, loc="http://169.254.169.254/"))
    seen.clear()
    assert "名單外" in oc.rdap("1.0.0.1")["結果"] and len(seen) == 1
    seen.clear()
    for bad in ("10.0.0.1", "127.0.0.1", "", "x", "?"):
        assert oc.rdap(bad)["結果"] != "查到"
    assert not seen
    monkeypatch.setattr(requests, "get", lambda url, **k: (_ for _ in ()).throw(requests.Timeout()))
    assert "查詢失敗" in oc.rdap("1.0.0.1")["結果"]


def test_telegram_link_never_goes_to_web_notifications():
    import inspect
    src = inspect.getsource(oc)
    assert "send_alert" not in src and "add_event" not in src and "_notify_owner" not in src
    assert telegram_bot.send_document and telegram_bot.send_message
