"""12/27 來源識別合一：IPv4 的判斷、限流、封鎖、登入偵測結果和合一之前完全相同；IPv6 以 /64 為一個來源。"""
import itertools
import time
import uuid

import pytest
from flask import request

import admin_auth
import app as app_module
import login_watch
import members
import protect
import request_safety as rs

app = app_module.app


# 合一之前四個模組各自的寫法（逐字保留，當作對照）
def _old_protect():
    xff = request.headers.get("X-Forwarded-For", "")
    return (request.headers.get("CF-Connecting-IP") or (xff.split(",")[-1].strip() if xff else "")
            or request.remote_addr or "?")


def _old_members():
    cf = (request.headers.get("CF-Connecting-IP") or "").strip()
    if cf:
        return cf
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        return xff.split(",")[-1].strip()
    return request.remote_addr or "?"


def _old_admin():
    xff = request.headers.get("X-Forwarded-For", "")
    return (request.headers.get("CF-Connecting-IP") or xff.split(",")[-1].strip() or request.remote_addr or "?")


CF = (None, "198.51.100.7")
XFF = (None, "203.0.113.9", "203.0.113.9, 10.0.0.1", "1.1.1.1,2.2.2.2, 9.9.9.9")
REMOTE = ("127.0.0.1", "192.0.2.4", None)


@pytest.mark.parametrize("cf,xff,remote", list(itertools.product(CF, XFF, REMOTE)))
def test_ipv4_same_as_before(cf, xff, remote):
    h = {k: v for k, v in (("CF-Connecting-IP", cf), ("X-Forwarded-For", xff)) if v}
    with app.test_request_context("/", headers=h, environ_overrides={"REMOTE_ADDR": remote}):
        assert protect._ip() == _old_protect() == app_module._client_ip()
        assert members._ip() == _old_members() == login_watch._ip()
        assert admin_auth._ip() == _old_admin()


def test_order_of_trust_unchanged():
    with app.test_request_context("/", headers={"CF-Connecting-IP": "198.51.100.7", "X-Forwarded-For": "1.1.1.1, 2.2.2.2"}):
        assert rs.client_ip() == "198.51.100.7"
    with app.test_request_context("/", headers={"X-Forwarded-For": "1.1.1.1, 2.2.2.2"}):
        assert rs.client_ip() == "2.2.2.2"


def test_rate_key_forms():
    k = rs.rate_key
    assert k("203.0.113.9") == "203.0.113.9" and k("?") == "?" and k("abc") == "abc"
    assert k("2001:db8:0:1::5") == k("2001:DB8:0:1:ffff::9") == "2001:db8:0:1::"
    assert k("2001:db8:0:2::5") != k("2001:db8:0:1::5")
    assert k("::ffff:203.0.113.9") == "203.0.113.9"


def test_login_watch_network_unchanged():
    for ip in ("203.0.113.9", "2001:db8:0:1::5", "2001:db8:abcd:12::1"):
        assert login_watch.net_of(rs.rate_key(ip)) == login_watch.net_of(ip) != ""      # 後台登入傳的是來源鍵，換算出的網段要一樣
    with app.test_request_context("/", headers={"CF-Connecting-IP": "2001:db8:0:1::5"}):
        assert login_watch._ip() == members._ip() == "2001:db8:0:1::5"                   # 登入紀錄仍看完整位址


@pytest.fixture()
def clean(monkeypatch):
    def reset():
        for d in (protect._rate, protect._heavy_rate, protect._denies, protect._banned, members._AUTH_RATE):
            d.clear()
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(protect, "limits", lambda: {"rate": 20, "heavy": 20, "ban_denies": 10, "ban_secs": 600, "strict": False})
    reset()
    yield
    reset()


def _codes(addrs, path="/api/me", method="GET"):
    c = app.test_client()
    return [c.open(path, method=method, headers={"CF-Connecting-IP": a}).status_code for a in addrs]


def test_rate_limit_ipv4_and_ipv6(clean):
    assert _codes(["203.0.113.9"] * 25).count(429) == 5
    assert _codes([f"203.0.113.{i}" for i in range(20, 45)]).count(429) == 0            # 不同 IPv4 各算各的
    assert _codes([f"2001:db8:0:1::{i:x}" for i in range(25)]).count(429) == 5          # 同一 /64 合併計算
    assert _codes(["2001:db8:0:2::1"]) == [200]                                         # 隔壁 /64 不受影響


def test_block_ipv4_and_ipv6(clean):
    for bad, same, other in (("203.0.113.9", "203.0.113.9", "203.0.113.10"), ("2001:db8:0:5::1", "2001:db8:0:5::77", "2001:db8:0:6::1")):
        protect._denies.clear()
        sub = "u-" + uuid.uuid4().hex[:8]
        members.upsert_member(sub, sub + "@example.test", "u")
        c = app.test_client()
        c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        for _ in range(12):
            c.get("/api/nope", headers={"CF-Connecting-IP": bad})
        assert _codes([same]) == [429] and _codes([other]) == [200]


def test_login_entry_limit(clean):
    def n(addrs):
        members._AUTH_RATE.clear()
        out = []
        for a in addrs:
            with app.test_request_context("/", headers={"CF-Connecting-IP": a}):
                out.append(members.auth_rate_ok(limit=5))
        return out.count(False)
    assert n(["203.0.113.9"] * 8) == 3 and n([f"203.0.113.{i}" for i in range(8)]) == 0
    assert n([f"2001:db8:0:1::{i:x}" for i in range(8)]) == 3 and n([f"2001:db8:0:{i:x}::1" for i in range(8)]) == 0


def test_admin_fail_count_reaches_login_watch(monkeypatch):
    monkeypatch.setattr(admin_auth, "_fails", {"2001:db8:0:1::": [time.time()] * 3, "203.0.113.9": [time.time()] * 2})
    for addr, want in (("2001:db8:0:1::abcd", 3), ("203.0.113.9", 2)):
        with app.test_request_context("/", headers={"CF-Connecting-IP": addr}):
            assert login_watch.admin_fails_before(admin_auth._ip()) == want


def test_only_one_place_reads_source_headers():
    import pathlib
    root = pathlib.Path(app_module.__file__).parent
    hits = [p.name for p in list(root.glob("*.py")) + list((root / "routes").glob("*.py"))
            if '.get("CF-Connecting-IP")' in p.read_text(encoding="utf-8")]
    assert hits == ["request_safety.py"]
