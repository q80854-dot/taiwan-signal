"""身分 × 路由 × 快取（12/31）：站主看過的內容留在共用快取時，會員、停權、過期、竄改、未登入的請求都拿不到。

不執行端點本身，只跑請求前的檢查（登入、權限、快取），所以每一條可快取的路由都能逐一測。
"""
import time

import pytest

import app as A
import members
import protect
from tests.test_v2w01_route_policy_1206 import _concrete, cl  # noqa: F401（cl 是 fixture）

OWNER, MEMBER = b'{"mark":"owner-only-canary"}', b'{"mark":"member-canary"}'


def _cacheable():
    out = []
    for r in A.app.url_map.iter_rules():
        if "GET" in r.methods and r.endpoint != "static":
            p = _concrete(r.rule)
            if protect._ttl(p, r.rule):
                out.append(p)
    return sorted(set(out))


def _tok(sub, **kw):
    now = int(time.time())
    return members.sign({"sub": sub, "exp": now + 3600, "iat": now, "v": 0, "g": members._gen(members.get_member(sub)), **kw})


def _before(url, tok):
    protect._rate.clear(); protect._heavy_rate.clear(); protect._denies.clear(); protect._banned.clear()
    h = {"Cookie": f"{members.COOKIE}={tok}"} if tok else {}
    with A.app.test_request_context(url, headers=h):
        r = A.app.preprocess_request()
        body = A.app.make_response(r).get_data() if r is not None else b""
        A.app.do_teardown_request()
        return body


@pytest.fixture
def seeded(cl):  # noqa: F811
    members.ensure_tables()
    members.upsert_member("ci-o", "boss@example.com", "站主")
    members.upsert_member("ci-m", "ci-m@example.com", "會員")
    paths = _cacheable()
    assert len(paths) > 15
    saved = dict(protect._cache)
    protect._cache.clear()
    end = time.time() + 600
    for p in paths:
        protect._cache[("o", p, ())] = (end, "application/json", OWNER)
        protect._cache[("m", p, ())] = (end, "application/json", MEMBER)
    yield paths
    protect._cache.clear()
    protect._cache.update(saved)


def test_owner_copy_never_reaches_anyone_else(seeded):
    good, bad = _tok("ci-m"), {}
    now = int(time.time())
    owner = _tok("ci-o")
    bad = {"未登入": "", "竄改": owner[:-2] + ("aa" if owner[-2:] != "aa" else "bb"), "過期": _tok("ci-o", exp=now - 5),
           "舊版本": _tok("ci-o", v=9), "別的世代": _tok("ci-o", g="x")}
    seen = 0
    for p in seeded:
        assert OWNER not in _before(p, good), p
        for who, t in bad.items():
            b = _before(p, t)
            assert OWNER not in b, (who, p)
            if MEMBER in b:
                assert members._is_open_path(p) if hasattr(members, "_is_open_path") else p.startswith("/api/public/") or p in members._OPEN_PATHS, (who, p)
        seen += OWNER in _before(p, owner)
    assert seen > 15, "站主自己拿得到快取，代表上面真的有測到快取這一段"
