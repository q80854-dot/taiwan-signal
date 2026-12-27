"""12/27 頁面內嵌腳本改用雜湊允許清單：首頁三種身分、整份內嵌版、條款頁、確認頁都要能對得上實際送出的內容。
瀏覽器實際載入的檢查在 tests/test_landing_requests_1206.py。"""
import base64
import hashlib
import re
import time
import uuid

import pytest

import app as app_module
import assets
import members


def _dir(csp, name):
    return next((d.split()[1:] for d in csp.split("; ") if d.split()[0] == name), None)


def _inline(html):
    return ["'sha256-" + base64.b64encode(hashlib.sha256(b.encode()).digest()).decode() + "'"
            for a, b in re.findall(r"<script([^>]*)>(.*?)</script>", html, re.S) if "src=" not in a]


def _client(email=None):
    c = app_module.app.test_client()
    if email:
        sub = "u-" + uuid.uuid4().hex[:8]
        members.upsert_member(sub, email, "u")
        c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


@pytest.mark.parametrize("split", ["1", "0"])
@pytest.mark.parametrize("email", [None, "m-csp@example.test", "owner-default@example.test"])
def test_home_header_matches_the_page(monkeypatch, split, email):
    monkeypatch.setenv("DASH_SPLIT_SHELL", split)
    monkeypatch.setattr(members, "enabled", lambda: True)
    r = _client(email).get("/")
    csp, hs = r.headers["Content-Security-Policy"], _inline(r.get_data(as_text=True))
    elem = _dir(csp, "script-src-elem")
    assert r.status_code == 200 and len(hs) >= 3 and set(hs) == {x for x in elem if x.startswith("'sha256-")}
    assert "'unsafe-inline'" not in elem and "'self'" in elem
    assert _dir(csp, "script-src-attr") == ["'unsafe-inline'"]
    assert [x for x in elem if x.startswith("https:")] == [x for x in _dir(csp, "script-src") if x.startswith("https:")]
    for d in ("default-src", "style-src", "connect-src", "object-src", "base-uri", "form-action", "frame-ancestors"):
        assert _dir(csp, d) == _dir(app_module._CSP, d)


def test_not_modified_response_keeps_the_same_list():
    c = _client()
    a = c.get("/")
    b = c.get("/", headers={"If-None-Match": a.headers["ETag"]})
    assert b.status_code == 304 and b.headers["Content-Security-Policy"] == a.headers["Content-Security-Policy"]


@pytest.mark.parametrize("path", ["/privacy", "/terms"])
def test_legal_pages_allow_no_inline_script(path):
    r = _client().get(path)
    elem = _dir(r.headers["Content-Security-Policy"], "script-src-elem")
    assert _inline(r.get_data(as_text=True)) == [] and "'unsafe-inline'" not in elem and not any("sha256" in x for x in elem)


def test_confirm_page_keeps_its_own_policy():
    csp = _client().get("/op/x.y").headers["Content-Security-Policy"]
    assert csp.startswith("default-src 'none'") and "script-src" not in csp


def test_fallback_page_still_works(monkeypatch):
    """首頁拆檔讀取失敗、改直接送原始檔時沒有雜湊可用：沿用原本的規則，頁面不能因此打不開。"""
    monkeypatch.setattr(assets, "inline_script_hashes", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    r = _client().get("/")
    assert r.status_code == 200 and r.headers["Content-Security-Policy"] == app_module._CSP


def test_switch_back(monkeypatch):
    monkeypatch.setenv("CSP_SCRIPT_HASH", "0")
    assert _client().get("/").headers["Content-Security-Policy"] == app_module._CSP
