"""2026-12-06 V2 Wave 1 W04（站主核准 OWNER-1206-W1／OD-1205-01、OD-1205-15）：兩層快取鍵與鎖表。

TS-001：查詢參數串成字串當鍵，值含 & 或 = 時不同請求共用同一份快取（內層 app._shared_cache、外層 protect）。
TS-002：鎖表超過 512 整表清空，正在計算中的鎖被清掉，同 key 重複計算。
TS-013：以合成身分（匿名、站主、會員 A、會員 B）交錯請求，檢查快取不跨角色、不跨帳戶。

兩類測試（第 1 輪審查後分開標示）：
- 【重現】修正前會失敗：鍵碰撞（含同名多值換序）、鎖表洪泛重複執行、鎖表未清空。
- 【防退化】修正前後都通過：相同請求仍命中、角色分開、不同鍵不互等、個人端點不共用快取、交錯身分不外洩。
"""
import threading
import time
import uuid

import pytest
from flask import jsonify, request

import app as A
import protect


# ── TS-001 內層 ──────────────────────────────────────────────
def _probe(name, ttl=60):
    calls = []

    def view():
        calls.append(dict(request.args.lists()))
        return jsonify(args=dict(request.args.lists()))
    view.__name__ = view.__qualname__ = name        # 快取以 模組＋qualname 區分函式
    return A._shared_cache(ttl)(view), calls


def _call(fn, qs):
    with A.app.test_request_context("/x?" + qs):
        return fn().get_json()


@pytest.mark.parametrize("q1,q2", [
    ("a=1&b=2", "a=1%26b%3D2"),          # 值裡有 & 與 =
    ("a=1&a=2", "a=1%26a%3D2"),          # 多值參數 vs 單值含 &=
    ("a=&b=", "a=%26b%3D"),              # 空值
    ("a%3D1=2", "a=1%3D2"),              # 名稱含 =
    ("a=2&a=1", "a=1&a=2"),              # 同名多值換序：端點以 .get() 取第一個值，結果不同
])
def test_inner_cache_keys_do_not_collide(q1, q2):
    fn, calls = _probe("probe_inner_" + uuid.uuid4().hex[:6])
    r1, r2 = _call(fn, q1), _call(fn, q2)
    assert len(calls) == 2, "不同參數組合必須各自計算"
    assert r1 != r2


def test_inner_cache_key_includes_positional_args_and_module():
    """第 2 輪審查：直接鎖住「位置參數」與「模組」都在鍵裡（日後拿掉任何一個，這裡會失敗）。"""
    calls = []
    name = "probe_pos_" + uuid.uuid4().hex[:6]

    def view(x):
        calls.append(x)
        return jsonify(x=x)
    view.__name__ = view.__qualname__ = name
    fn = A._shared_cache(60)(view)
    with A.app.test_request_context("/x"):
        fn(1); fn(2); fn(1)
    assert calls == [1, 2], "不同位置參數各自計算、相同參數命中"

    def other(x):
        calls.append(("other", x))
        return jsonify(m="other", x=x)
    other.__name__ = other.__qualname__ = name
    other.__module__ = "someone_else"
    fo = A._shared_cache(60)(other)
    with A.app.test_request_context("/x"):          # 第 3 輪審查：同名、同參數、同查詢，只差模組
        r1 = fn(5).get_json(); r2 = fo(5).get_json()
    assert calls == [1, 2, 5, ("other", 5)] and r1 != r2, "同名同參數、不同模組的函式不可共用快取"


def test_inner_cache_still_hits_same_request():
    fn, calls = _probe("probe_hit_" + uuid.uuid4().hex[:6])
    _call(fn, "b=2&a=1"); _call(fn, "a=1&b=2")         # 參數順序不同但內容相同 → 同一個鍵（命中率不變）
    assert len(calls) == 1


# ── TS-001 外層 ──────────────────────────────────────────────
@pytest.mark.parametrize("q1,q2", [("a=1&b=2", "a=1%26b%3D2"), ("a=1&a=2", "a=1%26a%3D2"), ("a%3D1=2", "a=1%3D2"),
                                   ("limit=10&limit=20", "limit=20&limit=10")])
def test_outer_cache_keys_do_not_collide(monkeypatch, q1, q2):
    import members
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    with A.app.test_request_context("/api/x?" + q1):
        k1 = protect._cache_key()
    with A.app.test_request_context("/api/x?" + q2):
        k2 = protect._cache_key()
    assert k1 != k2


def test_outer_cache_key_keeps_role_and_order_insensitivity(monkeypatch):
    import members
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    with A.app.test_request_context("/api/x?b=2&a=1"):
        km = protect._cache_key()
    with A.app.test_request_context("/api/x?a=1&b=2"):
        assert protect._cache_key() == km
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    with A.app.test_request_context("/api/x?a=1&b=2"):
        assert protect._cache_key() != km              # 站主與會員分開存


# ── TS-002 鎖表 ──────────────────────────────────────────────
def test_lock_table_flood_does_not_cause_duplicate_execution():
    """第一個慢請求持鎖期間灌入大量不同 key，第二個同 key 請求必須拿到「同一把鎖」並等待，不可重算。
    以鎖表項目的引用計數觀察第二個請求確實在等同一把鎖（不靠 sleep 猜時間）。"""
    st = {"n": 0}
    first_in, release = threading.Event(), threading.Event()
    errs = []

    def view():
        if request.args.get("k") == "slow":
            st["n"] += 1
            first_in.set()
            release.wait(10)
        return jsonify(ok=True)
    name = "probe_lock_" + uuid.uuid4().hex[:6]
    view.__name__ = view.__qualname__ = name
    fn = A._shared_cache(60)(view)

    def go(q):
        try:
            _call(fn, q)
        except Exception as e:          # pragma: no cover
            errs.append(repr(e))

    def slow_entries():
        return [v for k, v in list(A._RESP_LOCKS.items()) if name in repr(k) and "slow" in repr(k)]
    t1 = threading.Thread(target=go, args=("k=slow",)); t2 = None
    t1.start()
    shared = False
    try:
        assert first_in.wait(5)
        ent = slow_entries()
        assert len(ent) == 1 and ent[0][1] == 1
        ent = ent[0]
        for i in range(600):                                   # 原本超過 512 就整表清空
            _call(fn, f"k=f{i}")
        t2 = threading.Thread(target=go, args=("k=slow",)); t2.start()
        deadline = time.time() + 5
        while time.time() < deadline and not shared:
            shared = ent[1] == 2 and slow_entries() == [ent]  # 第二個請求排在同一把鎖上
            time.sleep(0.01)
    finally:
        release.set(); t1.join(15)
        if t2:
            t2.join(15)
    assert shared, "第二個同 key 請求沒有等第一個的鎖（鎖被清掉、換了新鎖）"
    assert st["n"] == 1 and not errs, "第二個同 key 請求必須等第一個算完並命中結果，不能重算"


def test_lock_table_empties_after_requests_and_on_error():
    def boom():
        raise RuntimeError("x")
    boom.__name__ = boom.__qualname__ = "probe_err_" + uuid.uuid4().hex[:6]
    fn = A._shared_cache(60)(boom)
    with A.app.test_request_context("/x?a=1"):
        with pytest.raises(RuntimeError):
            fn()
    assert not [k for k in A._RESP_LOCKS if boom.__name__ in repr(k)], "例外時也要釋放並移除鎖"
    ok, _ = _probe("probe_clean_" + uuid.uuid4().hex[:6])
    for i in range(50):
        _call(ok, f"i={i}")
    assert not [k for k in A._RESP_LOCKS if "probe_clean_" in repr(k)]


def test_different_keys_do_not_wait_for_each_other():
    """慢請求持鎖期間，另一個 key 的請求要能先完成（以完成順序判斷，不用時間門檻）。"""
    hold, entered, other_done = threading.Event(), threading.Event(), threading.Event()

    def view():
        if request.args.get("k") == "slow":
            entered.set(); hold.wait(10)
        return jsonify(ok=True)
    view.__name__ = view.__qualname__ = "probe_par_" + uuid.uuid4().hex[:6]
    fn = A._shared_cache(60)(view)
    t = threading.Thread(target=lambda: _call(fn, "k=slow")); t.start()
    o = None
    try:
        assert entered.wait(5)
        o = threading.Thread(target=lambda: (_call(fn, "k=other"), other_done.set())); o.start()
        finished_first = other_done.wait(5)
    finally:
        hold.set(); t.join(15)
    if o:
        o.join(15)
    assert finished_first, "不同 key 被同一個慢請求擋住"


# ── TS-013 角色／帳戶交錯（合成身分；不讀出會員資料） ─────────────────
H = {"X-TS": "1"}


@pytest.fixture()
def cl(monkeypatch):
    import members
    import data_fetcher
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda *a, **k: {"can_trade": True})
    yield A.app.test_client()


def _as(c, sub, email):
    import members
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _anon(c):
    import members
    c.delete_cookie(members.COOKIE)


def _owner(c):
    _as(c, "boss", "boss@example.com")


def _member(c, tag):
    _as(c, "m-" + tag, "m-" + tag + "@example.com")


def _keys(o, pre=""):
    """遞迴取出 JSON 結構的欄位路徑（值會隨時間變，只比結構，用來偵測站主專屬欄位外洩）。"""
    out = set()
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(pre + "." + k); out |= _keys(v, pre + "." + k)
    elif isinstance(o, list) and o:
        out |= _keys(o[0], pre + "[]")
    return out


def _role_path(k):
    """同時支援舊字串鍵（"m|/path?..."）與新 tuple 鍵，前後比較才公平。"""
    if isinstance(k, tuple):
        return k[0], k[1]
    role, rest = k.split("|", 1)
    return role, rest.split("?", 1)[0]


def _clear():
    protect.clear_cache(); A._RESP_CACHE.clear()


# 同時有內層或外層快取、且在測試環境不需外部資料就能回 200 的端點
_ENDPOINTS = ["/api/state"]
# 2026-12-06 隱私方案 B：今日訊號、持倉只給站主；站主先暖快取後，會員仍必須 403 且拿不到任何快取內容
_OWNER_ONLY = ["/api/signals", "/api/positions", "/api/performance"]      # 12/28：績效也改為只有站主


@pytest.mark.parametrize("path", _ENDPOINTS)
def test_role_interleaving_does_not_leak(cl, path):
    tag = uuid.uuid4().hex[:6]
    _member(cl, tag + "a"); _clear()
    cold = cl.get(path)
    assert cold.status_code == 200, f"{path} 在測試環境應回 200（{cold.status_code}）"
    cold_keys = _keys(cold.get_json())

    _clear()
    _owner(cl); own = cl.get(path); assert own.status_code == 200
    _anon(cl); assert cl.get(path).status_code == 401, "匿名不得拿到快取內容"
    for who in ("a", "b", "a"):
        _member(cl, tag + who)
        r = cl.get(path)
        assert r.status_code == 200
        assert _keys(r.get_json()) == cold_keys, f"{path}：站主先暖快取後，會員看到的欄位不同（疑似站主欄位外洩）"
        if own.get_data() != r.get_data() and own.headers.get("ETag"):
            assert own.headers.get("ETag") != r.headers.get("ETag"), "內容不同時 ETag 也必須不同"
    _anon(cl); assert cl.get(path).status_code == 401
    _owner(cl); assert _keys(cl.get(path).get_json()) == _keys(own.get_json()), "會員請求不得改變站主看到的內容"
    if protect._ttl(path):
        roles = {r for r, p in map(_role_path, protect._cache) if p == path}
        assert roles <= {"o", "m"} and len(roles) == 2, "外層快取應依角色分開存"



@pytest.mark.parametrize("path", _OWNER_ONLY)
def test_owner_only_cache_never_served_to_member(cl, path):
    _clear()
    _owner(cl); own = cl.get(path); assert own.status_code == 200
    assert cl.get(path).status_code == 200                       # 站主第二次（可能命中快取）
    tag = uuid.uuid4().hex[:6]
    for who in ("a", "b"):
        _member(cl, tag + who)
        r = cl.get(path)
        assert r.status_code == 403, f"{path}：會員應 403（{r.status_code}）"
        assert r.headers.get("X-Cache") != "HIT", "會員不得拿到快取內容"
        assert own.get_data() != r.get_data()
    _anon(cl); assert cl.get(path).status_code == 401
    if protect._ttl(path):
        roles = {r for r, p in map(_role_path, protect._cache) if p == path}
        assert roles <= {"o"}, "會員不應產生這個端點的快取"

def test_personal_endpoints_never_shared_cached():
    """依登入者個人資料產生的端點，兩層都不得共用快取（快取鍵只分角色，不分帳戶）。"""
    personal = ("/api/my/", "/api/news/watch", "/api/events", "/api/watchlist")
    bad = []
    for rule in A.app.url_map.iter_rules():
        if "GET" not in (rule.methods or ()) or not rule.rule.startswith(personal):
            continue
        view = A.app.view_functions[rule.endpoint]
        chain, f = [], view
        while f is not None and len(chain) < 10:
            chain.append(f); f = getattr(f, "__wrapped__", None)
        if any(getattr(x, "_shared_cache_ttl", None) for x in chain) or protect._ttl(rule.rule):
            bad.append(rule.rule)
    assert not bad, f"個人端點被共用快取：{bad}"


def test_member_watchlists_do_not_cross_accounts(cl, monkeypatch):
    """個人資料端點以兩個合成帳戶各放不同標記，交錯請求（含站主），各自只看得到自己的內容。"""
    import stock_universe as su
    tag = uuid.uuid4().hex[:6]
    hdr = {"X-TS": "1", "Origin": "http://localhost"}
    uni = [{"code": c, "name": n, "market": "TSE", "close": 100.0, "change_pct": 1.0, "volume_lots": 5000, "sector": "x"}
           for c, n in [("2330", "台積電"), ("3008", "大立光")]]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)     # 合成股票清單（測試環境不連外）
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: uni)

    def codes(r):
        assert r.status_code == 200, r.status_code
        j = r.get_json() or {}
        return {str(x.get("code") or str(x.get("ticker", "")).split(".")[0]) for x in (j.get("items") or j.get("watchlist") or [])}
    _member(cl, tag + "a"); assert cl.post("/api/my/watchlist", json={"code": "2330"}, headers=hdr).status_code == 200
    _member(cl, tag + "b"); assert cl.post("/api/my/watchlist", json={"code": "3008"}, headers=hdr).status_code == 200
    seen = {}
    for who in ("a", "b", "owner", "a", "b", "a"):
        if who == "owner":            # 站主用本測試專屬的 sub（共用暫存 DB 裡別的測試可能替 "boss" 加過自選股）
            _as(cl, "boss-" + tag, "boss@example.com"); seen.setdefault("owner", []).append(codes(cl.get("/api/my/watchlist")))
        else:
            _member(cl, tag + who); seen.setdefault(who, []).append(codes(cl.get("/api/my/watchlist")))
    assert all("2330" in c and "3008" not in c for c in seen["a"]), seen["a"]
    assert all("3008" in c and "2330" not in c for c in seen["b"]), seen["b"]
    assert all(not ({"2330", "3008"} & c) for c in seen["owner"]), "站主也不得看到會員的自選股"
