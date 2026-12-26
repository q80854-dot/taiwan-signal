"""2026-12-06 站主／會員隱私分層審查（站主要求：站主能看到的資訊不能洩露給會員）。
- 滑價統計（用站主實際成交價算的）只給站主。
- 公告巡檢狀態讀取失敗時，不把例外原文回給會員。
- 帳號刪除後再註冊，刪除前的舊登入 cookie 不能復活。"""
import json
import time
import uuid

import members
import app as app_module


def test_slippage_stats_is_private_for_members():
    perf = {"win_rate": 50.0, "slippage_stats": {"count": 2, "avg_slippage_pct": 0.4,
                                                 "max_slippage_pct": 0.7, "min_slippage_pct": 0.1}}
    out = members._strip(json.loads(json.dumps(perf)))
    assert "slippage_stats" not in out and out["win_rate"] == 50.0
    assert "slippage_stats" in members._PRIVATE_KEYS


def test_material_news_status_hides_exception_text(monkeypatch):
    import material_news
    from state_store import store

    def boom(*a, **k):
        raise RuntimeError("could not connect to server db-internal-host.example:5432")
    monkeypatch.setattr(material_news, "ensure_table", boom)
    out = material_news.status()
    assert "db-internal-host" not in json.dumps(out, ensure_ascii=False)
    assert out.get("error") == "公告巡檢狀態暫時無法讀取"


def _cookie_member(cookie):
    with app_module.app.test_request_context("/", headers={"Cookie": f"{members.COOKIE}={cookie}"}):
        return members.current_member()


def test_old_cookie_does_not_survive_delete_and_reregister(monkeypatch):
    sub = "re-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "甲")
    old = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()), "v": 0})
    assert _cookie_member(old) is not None                      # 刪除前有效
    members.delete_member_data(sub)
    members.invalidate_member(sub)
    assert _cookie_member(old) is None                          # 刪除後無效
    from datetime import datetime, timedelta, timezone
    later = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    monkeypatch.setattr(members, "_now", lambda: later)         # 十分鐘後重新註冊
    members.upsert_member(sub, sub + "@example.com", "甲")      # 同一個 Google 帳號重新註冊
    members.invalidate_member(sub)
    assert _cookie_member(old) is None                          # 舊 cookie 不能復活
    new = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()) + 600, "v": 0})
    m = _cookie_member(new)
    assert m is not None and m["sub"] == sub and "created_at" not in m   # 新登入正常，且不外露內部欄位


def test_legacy_cookie_without_generation_is_rejected():
    sub = "lg-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "乙")
    legacy = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "g": ""})   # 空的帳號世代
    assert _cookie_member(legacy) is None
    import hashlib, hmac as _h                                                     # 真正沒有 g 欄位的舊格式 cookie
    body = members._b64(json.dumps({"sub": sub, "exp": int(time.time()) + 3600, "v": 0}, separators=(",", ":")).encode())
    raw = body + "." + _h.new(members._key(), body.encode(), hashlib.sha256).hexdigest()
    assert "g" not in members.unsign(raw) and _cookie_member(raw) is None
    assert _cookie_member(members.sign({"sub": sub, "exp": int(time.time()) + 3600})) is not None


def test_rapid_reregister_same_second_still_invalidates_old_cookie(monkeypatch):
    monkeypatch.setattr(members, "_now", lambda: "2026-12-06T14:00:00.000000+00:00")   # 建立時間完全相同（時鐘回撥）
    sub = "rr-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "丙")
    old = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()), "v": 0})
    members.delete_member_data(sub)
    members.invalidate_member(sub)
    members.upsert_member(sub, sub + "@example.com", "丙")                       # 不等待，立刻重建
    members.invalidate_member(sub)
    assert _cookie_member(old) is None
    assert _cookie_member(members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 0})) is not None


def test_account_aggregates_missing_entry_not_zero_cost():
    acc = app_module._account_aggregates(
        [{"direction": "buy", "shares": 1000, "entry": None, "last": 50.0, "stop": 45.0}], 100000)
    assert acc["long_cost"] is None and acc["cash_available"] is None and acc["unrealized_pnl"] is None
    assert acc["entry_missing"] == 1
    ok = app_module._account_aggregates(
        [{"direction": "buy", "shares": 1000, "entry": 48.0, "last": 50.0, "stop": 45.0}], 100000)
    assert ok["long_cost"] == 48000 and ok["cash_available"] == 52000 and ok["unrealized_pnl"] == 2000


def test_cache_not_refilled_with_pre_revocation_read(monkeypatch):
    """讀資料庫期間有人撤銷：這次讀到的舊資料不能寫回快取。"""
    sub = "cr-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "丁")
    members.invalidate_member(sub)
    real = members.get_member

    def slow_get(s):
        m = real(s)
        members.invalidate_member(s)          # 模擬另一個執行緒在讀取途中撤銷
        return m
    monkeypatch.setattr(members, "get_member", slow_get)
    members._member_cached(sub)
    assert sub not in members._MCACHE


def test_signal_governance_fields_private_for_members():
    st = {"active_signals": [{"code": "2330", "direction": "buy", "score": 80, "strategy_version": "v9",
                              "config_hash": "abc", "behavior_flags": {"x": 1}, "code_commit": "deadbeef",
                              "cash_capped": True, "liquidity_capped": False}]}
    out = members._strip(json.loads(json.dumps(st)))["active_signals"][0]
    assert out == {"code": "2330", "direction": "buy", "score": 80}


def test_revocation_during_read_rejects_inflight_request(monkeypatch):
    """讀資料庫途中帳號被刪：這個請求本身也不能用撤銷前的資料放行。"""
    sub = "rv-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "戊")
    tok = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "v": 0})
    members.invalidate_member(sub)
    real, fired = members.get_member, []

    def racing_get(s):
        m = real(s)
        if not fired:
            fired.append(1)
            members.delete_member_data(s)
            members.invalidate_member(s)
        return m
    monkeypatch.setattr(members, "get_member", racing_get)
    assert _cookie_member(tok) is None
    assert members._MCACHE.get(sub, (0, None, {}))[1] is None      # 快取裡也只會是「查無此人」


def _fake_callback(monkeypatch, sub):
    """模擬 Google 登入回呼（不連網）：回傳 callback 的轉址位置。"""
    class _R:
        status_code = 200
        def json(self):
            return {"id_token": "x"}
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(members, "auth_rate_ok", lambda: True)
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: _R())
    monkeypatch.setattr(members, "verify_id_token", lambda tok, n: {"sub": sub, "name": "己"})
    ck = members.sign({"s": "st1", "n": "nn", "c": members.TERMS_VERSION, "exp": int(time.time()) + 600})   # 12/26：已勾選同意
    with app_module.app.test_request_context(
            "/auth/callback?state=st1&code=c1", headers={"Cookie": f"{members.OAUTH_COOKIE}={ck}"}):
        resp = members.auth_callback()
    _LAST["cookies"] = [h for h in resp.headers.getlist("Set-Cookie") if h.startswith(members.COOKIE + "=")]
    return resp.headers.get("Location", "")


_LAST = {}


def test_temporarily_suspended_member_cannot_login(monkeypatch):
    """Codex 第 4 輪 HIGH：暫時停權期間走 Google 登入不能拿到 cookie（否則解除後直接有效）。"""
    from datetime import datetime, timedelta, timezone
    sub = "ts-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "己")
    until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    with members._store()._conn() as conn:
        conn.execute("UPDATE member_status SET disabled_until=? WHERE sub=?", (until, sub))
    members.invalidate_member(sub)
    assert "login=banned" in _fake_callback(monkeypatch, sub)
    assert not _LAST["cookies"]                                  # 沒有發出會員 cookie
    with members._store()._conn() as conn:                      # 停權解除後可以正常登入
        conn.execute("UPDATE member_status SET disabled_until=NULL WHERE sub=?", (sub,))
    loc = _fake_callback(monkeypatch, sub)
    assert "login=banned" not in loc and "login=failed" not in loc


def test_upsert_member_rows_are_atomic(monkeypatch):
    """Codex 第 4 輪 MEDIUM：預設群組寫入失敗時，不留下只有會員列、沒有群組與狀態列的不完整帳號。"""
    sub = "at-" + uuid.uuid4().hex[:8]
    st = members._store()
    real_conn = type(st)._conn

    class _C:                                                     # 讓預設群組寫入失敗
        def __init__(self, c): self.c = c
        def __enter__(self):
            inner = self.c.__enter__()
            class _W:
                def execute(_s, sql, *a):
                    if "member_groups" in sql:
                        raise RuntimeError("inject")
                    return inner.execute(sql, *a)
                def __getattr__(_s, k): return getattr(inner, k)
            return _W()
        def __exit__(self, *e): return self.c.__exit__(*e)
    monkeypatch.setattr(type(st), "_conn", lambda self: _C(real_conn(self)))
    try:
        members.upsert_member(sub, sub + "@example.com", "庚")
    except Exception:
        pass
    monkeypatch.setattr(type(st), "_conn", real_conn)
    assert members.get_member(sub) is None



def test_suspension_after_status_read_voids_issued_cookie(monkeypatch):
    """Codex 第 5 輪 HIGH：callback 讀完狀態後才被停權，簽出的 cookie 版本已過期，解除停權後也不能用。"""
    from datetime import datetime, timedelta, timezone
    sub = "sr-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "辛")
    real_status, calls = members.status_of, []

    def status_then_suspend(s_):                                  # callback 最後一次讀狀態「之後」，管理員暫時停權（遞增 sess_ver）
        snap = real_status(s_)
        calls.append(1)
        if len(calls) == 2:
            until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            with members._store()._conn() as conn:
                conn.execute("UPDATE member_status SET disabled_until=?, sess_ver=sess_ver+1 WHERE sub=?", (until, sub))
            members.invalidate_member(sub)
        return snap
    monkeypatch.setattr(members, "status_of", status_then_suspend)
    loc = _fake_callback(monkeypatch, sub)
    monkeypatch.setattr(members, "status_of", real_status)
    assert len(calls) == 2 and "login=ok" in loc and _LAST["cookies"]   # 這張 cookie 確實簽出了
    cookies = _LAST["cookies"]
    with members._store()._conn() as conn:                      # 停權解除
        conn.execute("UPDATE member_status SET disabled_until=NULL WHERE sub=?", (sub,))
    members.invalidate_member(sub)
    for h in cookies:
        assert _cookie_member(h.split(";", 1)[0].split("=", 1)[1]) is None


def test_upsert_member_legacy_path_initialises_all_rows(monkeypatch):
    """gen 欄位確認不在時走舊版寫入：會員列、預設群組、狀態列仍一次建好。"""
    sub = "lp-" + uuid.uuid4().hex[:8]
    members.ensure_tables()
    monkeypatch.setitem(members._GENCOL, "ok", False)
    monkeypatch.setattr(members, "_gen_probe", lambda: "missing")  # 每次探測都確認缺欄 → 真的走舊版分支
    seen = []
    real_conn = type(members._store())._conn

    class _Spy:                                                   # 記錄實際執行的 SQL，確認寫入的是舊版（不含 gen）
        def __init__(self, c): self.c = c
        def __enter__(self):
            inner = self.c.__enter__()
            class _W:
                def execute(_s, sql, *a):
                    seen.append(sql)
                    return inner.execute(sql, *a)
                def __getattr__(_s, k): return getattr(inner, k)
            return _W()
        def __exit__(self, *e): return self.c.__exit__(*e)
    monkeypatch.setattr(type(members._store()), "_conn", lambda self: _Spy(real_conn(self)))
    members.upsert_member(sub, sub + "@example.com", "壬")
    ins = [q for q in seen if q.startswith("INSERT INTO members ")]
    assert ins and all(", gen)" not in q for q in ins)             # 走的是舊版寫入
    assert not any(q.startswith("ALTER") for q in seen)            # 請求路徑不跑 DDL（Codex 第 8 輪）
    assert members.get_member(sub) is not None
    assert members.status_of(sub)["login_count"] == 1
    with members._store()._conn() as conn:
        grps = [dict(r)["grp"] for r in conn.execute("SELECT grp FROM member_groups WHERE sub=?", (sub,)).fetchall()]
    assert grps == [members.DEFAULT_GROUP]



def test_transient_gen_probe_failure_does_not_force_legacy_path(monkeypatch):
    """Codex 第 6 輪：gen 欄位探測遇到暫時性錯誤（不是缺欄）時，不能判定為缺欄而改走舊版。"""
    members.ensure_tables()
    monkeypatch.setitem(members._GENCOL, "ok", False)
    st = members._store()
    real_conn = type(st)._conn

    class _Boom:
        def __enter__(self): raise RuntimeError("server closed the connection unexpectedly")
        def __exit__(self, *e): return False
    monkeypatch.setattr(type(st), "_conn", lambda self: _Boom())
    assert members._gen_col() is True                              # 暫時性錯誤不判定缺欄
    assert members._gen_col() is True                              # 再一次也一樣（不沿用任何舊判定）
    monkeypatch.setattr(type(st), "_conn", real_conn)
    assert members._gen_col() is True and members._GENCOL["ok"] is True


def test_startup_runs_member_migration_and_login_path_has_no_ddl(monkeypatch):
    """Codex 第 9 輪：會員表建立與 gen 補欄位在啟動時完成；之後的登入請求不跑任何 DDL。"""
    import inspect
    src = inspect.getsource(app_module)
    tail = src[src.index("\napp.register_blueprint(members.bp)\n"):][:600]
    assert "\ntry:\n    members.ensure_tables()\n" in tail          # 模組最外層（匯入時一定執行），不在任何分支裡
    members._ready["ok"] = False
    members.ensure_tables()                                       # 模擬啟動
    assert members._ready["ok"] is True
    seen = []
    st = members._store()
    real_conn = type(st)._conn

    class _Spy:
        def __init__(self, c): self.c = c
        def __enter__(self):
            inner = self.c.__enter__()
            class _W:
                def execute(_s, sql, *a):
                    seen.append(sql.strip().upper())
                    return inner.execute(sql, *a)
                def executescript(_s, sql, *a):
                    seen.append(sql.strip().upper())
                    return inner.executescript(sql, *a)
                def __getattr__(_s, k): return getattr(inner, k)
            return _W()
        def __exit__(self, *e): return self.c.__exit__(*e)
    monkeypatch.setattr(type(st), "_conn", lambda self: _Spy(real_conn(self)))
    sub = "nd-" + uuid.uuid4().hex[:8]
    assert "login=ok" in _fake_callback(monkeypatch, sub)
    assert seen and not any(q.startswith(("ALTER", "CREATE")) for q in seen)



def test_ensure_tables_not_ready_when_disabled_until_missing(monkeypatch):
    """Codex 第 10 輪：status_of 必查的 disabled_until 欄位探測失敗時，不標記就緒，下次再試。"""
    st = members._store()
    real_conn = type(st)._conn

    class _C:
        def __init__(self, c): self.c = c
        def __enter__(self):
            inner = self.c.__enter__()
            class _W:
                def execute(_s, sql, *a):
                    if sql.startswith("SELECT disabled_until FROM member_status WHERE 1=0"):
                        raise RuntimeError("lock timeout")
                    return inner.execute(sql, *a)
                def __getattr__(_s, k): return getattr(inner, k)
            return _W()
        def __exit__(self, *e): return self.c.__exit__(*e)
    members._ready["ok"] = False
    monkeypatch.setattr(type(st), "_conn", lambda self: _C(real_conn(self)))
    members.ensure_tables()
    assert members._ready["ok"] is False
    monkeypatch.setattr(type(st), "_conn", real_conn)
    members.ensure_tables()
    assert members._ready["ok"] is True
