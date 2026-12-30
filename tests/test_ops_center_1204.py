"""2026-12-04 站主維運中心：只給站主、8 張卡片、一張壞掉不影響其他張、不對外連線（含休市表冷快取）、
不建表、缺資料標「讀不到」而不是正常、同時刷新只算一次、備份驗證只能 POST 且結果照實記下。"""
import os
import threading
import time
import uuid

import pytest

import members
import app as app_module
import ops_center

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = ["site", "research", "db", "security", "model", "data", "tests", "deploy", "slo"]   # 12/22 加服務水準目標
STATES = {"ok", "warn", "fail", "part", "na", "unk"}


def _client(monkeypatch, addr):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, addr, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


@pytest.fixture(autouse=True)
def _fresh_cache():
    ops_center.clear_cache()
    yield
    ops_center.clear_cache()


@pytest.fixture()
def owner(monkeypatch):
    return _client(monkeypatch, "owner-default@example.test")


@pytest.fixture()
def member(monkeypatch):
    return _client(monkeypatch, "member-" + uuid.uuid4().hex[:6] + "@example.com")


def _by(j):
    return {c["key"]: c for c in j["cards"]}


def test_member_cannot_read_ops(member):
    r = member.get("/api/admin/ops")
    assert r.status_code in (401, 403)
    assert b"cards" not in r.data


def test_owner_gets_eight_cards(owner):
    import shadow
    import jobrun
    shadow.ensure_table(); jobrun.ensure_table()     # 正式環境這些表由排程／寫入端建立；維運中心本身不建表
    r = owner.get("/api/admin/ops")
    assert r.status_code == 200
    assert r.headers.get("Cache-Control") == "no-store"
    j = r.get_json()
    assert [c["key"] for c in j["cards"]] == KEYS
    for c in j["cards"]:
        assert c["state"] in STATES and c["title"] and isinstance(c["facts"], list)
        for f in c["facts"]:
            assert len(f) == 2 and isinstance(f[1], str) and f[1] != "None"   # 缺值顯示「—」，不顯示 None
    assert sum(j["counts"].values()) == len(KEYS)
    by = _by(j)   # 尚未接上的功能照實標示，不假裝正常
    assert by["tests"]["state"] == "na" and by["deploy"]["state"] == "part" and by["model"]["state"] == "part"


def test_one_broken_card_does_not_break_others(monkeypatch):
    def boom(c, ctx):
        raise RuntimeError("db down")
    monkeypatch.setattr(ops_center, "CARDS", [(k, t, s, boom if k == "db" else fn) for k, t, s, fn in ops_center.CARDS])
    j = ops_center.build({})
    by = _by(j)
    assert len(j["cards"]) == len(KEYS) and by["db"]["state"] == "unk" and "無法讀取" in by["db"]["note"]
    assert by["db"]["title"] == "資料庫" and by["tests"]["state"] == "na"


def test_no_outbound_requests_even_with_cold_holiday_cache(owner, monkeypatch):
    """休市表快取未命中時，原本會同步打證交所 OpenAPI；維運中心必須只用靜態清單。"""
    import requests
    import data_fetcher as df
    calls = []
    monkeypatch.setattr(requests.Session, "request", lambda *a, **k: calls.append(a) or pytest.fail("不該對外連線"))
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(a) or pytest.fail("不該對外連線"))
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)          # 冷快取
    monkeypatch.setattr(df, "_holiday_fail_until", 0)
    assert owner.get("/api/admin/ops").status_code == 200
    assert not calls
    assert df._holiday_fail_until == 0          # 只讀快取模式不記成抓取失敗
    assert df.network_allowed()                 # 離開區塊後恢復


def test_no_ddl_from_ops(monkeypatch):
    import shadow
    import jobrun
    for mod, name in ((shadow, "ensure_table"), (jobrun, "ensure_table"), (members, "ensure_tables")):
        monkeypatch.setattr(mod, name, lambda *a, **k: pytest.fail("維運中心不該建表或回填"))
    # 直接呼叫（登入牆本身的既有建表檢查不在這次範圍）
    with app_module.app.test_request_context("/api/admin/ops"):
        j = ops_center.snapshot(app_module._ops_context)
    assert len(j["cards"]) == len(KEYS)


def test_concurrent_refresh_builds_once(monkeypatch):
    n = []

    def slow_ctx():
        n.append(1)
        time.sleep(0.2)
        return {}
    monkeypatch.setattr(ops_center, "build", lambda ctx: {"cards": [], "counts": {}, "at": "x"})
    ts = [threading.Thread(target=ops_center.snapshot, args=(slow_ctx,)) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(n) == 1


def test_site_card_states():
    c = ops_center._card("site", "正式網站", "")
    ops_center.card_site(c, {"heartbeat": {"problems": ["finalize_missing"]}, "state_p95_ms": 100})
    assert c["state"] == "fail" and "08:20" in c["note"]
    c = ops_center._card("site", "正式網站", "")
    ops_center.card_site(c, {"heartbeat": {"problems": []}, "state_p95_ms": ops_center.STATE_P95_WARN_MS + 1})
    assert c["state"] == "warn"
    c = ops_center._card("site", "正式網站", "")
    ops_center.card_site(c, {"heartbeat": {"problems": []}, "state_p95_ms": None})
    assert c["state"] == "ok" and ["首頁資料回應（最近 p95）", "—"] in c["facts"]


def test_site_card_unknown_when_heartbeat_unreadable():
    for hb in (None, {"problems": ["scheduler_stale"], "read_errors": ["health_watch"]}):
        c = ops_center._card("site", "正式網站", "")
        ops_center.card_site(c, {"heartbeat": hb})
        assert c["state"] == "unk", hb
        assert ["站內心跳檢查", "正常"] not in c["facts"]


def test_heartbeat_snapshot_reports_read_errors(monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda key: ("error", None))
    with app_module.app.test_request_context("/"):
        hb = app_module._heartbeat_snapshot()
    assert hb["read_errors"] and "scheduler_stale" in hb["problems"]   # 站外監測行為不變（讀不到仍判停擺）


def test_research_card_db_error_and_soft_failures(monkeypatch):
    import jobrun
    monkeypatch.setattr(ops_center, "_shadow_stats", lambda ctx: {"pending_n": 0, "pending_oldest": None})
    monkeypatch.setattr(jobrun, "status", lambda ensure=True: {"db_ok": False, "jobs": [{"state": "missing"}]})
    c = ops_center._card("research", "量化研究", "")
    ops_center.card_research(c, {})
    assert c["state"] == "unk" and ["今天關鍵排程", "—"] in c["facts"]
    monkeypatch.setattr(jobrun, "status", lambda ensure=True: {"db_ok": True, "trading_day": True, "jobs": [
        {"label": "17:25 影子資料結算", "state": "failed"}, {"label": "08:20 正式定案", "state": "done"}]})
    c = ops_center._card("research", "量化研究", "")
    ops_center.card_research(c, {})
    assert c["state"] == "warn" and "嘗試失敗" in str(c["facts"])


def test_data_card_unknown_not_counted_as_updated(monkeypatch):
    import freshness
    import source_health
    import official_pack
    items = [{"name": n, "status": "unknown"} for n in "ABCDE"] + [{"name": "F", "status": "ok"}]
    monkeypatch.setattr(freshness, "status", lambda: {"items": items})
    monkeypatch.setattr(source_health, "snapshot", lambda: {"sources": [], "counts": {}})
    monkeypatch.setattr(official_pack, "stats", lambda w: {"missing_rate": None})
    c = ops_center._card("data", "資料品質", "")
    ops_center.card_data(c, {})
    assert c["state"] == "unk"
    assert ["資料時效", "已更新 1、落後 0、未知 5"] in c["facts"]
    assert ["外部來源", "重啟後尚無連線紀錄"] in c["facts"]


def test_backup_verify_post_only_and_recorded(owner, monkeypatch):
    import shadow
    from state_store import store
    called = []
    monkeypatch.setattr(shadow, "verify_backup", lambda: called.append(1) or {
        "ok": True, "match": False, "rows_db": 10, "rows_csv": 10, "rows_restored": 9, "columns": 3, "size_bytes": 100})
    assert owner.get("/api/admin/backup/verify").status_code == 405          # 重新整理網址不會重跑
    assert owner.post("/api/admin/backup/verify").status_code == 403         # 沒有網站按鈕標頭
    assert not called
    r = owner.post("/api/admin/backup/verify", headers={"X-TS": "1"})
    assert r.status_code == 200 and r.get_json()["recorded"] is True and called
    rec = store.get_meta(ops_center.BACKUP_VERIFY_KEY)
    assert rec["result"] == "mismatch" and rec["rows_restored"] == 9
    c = ops_center._card("db", "資料庫", "")
    ops_center.card_db(c, {})
    assert c["state"] == "fail" and "不一致" in c["note"]


def test_backup_error_is_not_reported_as_mismatch(monkeypatch):
    from state_store import store
    store.set_meta(ops_center.BACKUP_VERIFY_KEY, ops_center.backup_record({"ok": False, "error": "x"}, time.time()))
    c = ops_center._card("db", "資料庫", "")
    ops_center.card_db(c, {})
    assert c["state"] == "warn" and "出錯" in c["note"] and "不一致" not in str(c["facts"])


def test_admin_fail_summary_counts_without_ips(monkeypatch):
    import admin_auth
    monkeypatch.setattr(admin_auth, "_fails", {"1.1.1.1": [time.time()] * admin_auth.PER_IP_MAX, "2.2.2.2": [time.time()]})
    monkeypatch.setattr(admin_auth, "_gfails", [time.time()] * 6 + [time.time() - admin_auth.WINDOW - 5])
    s = admin_auth.fail_summary()
    assert s["recent"] == 6 and s["locked"] == 1 and s["global_locked"] is False
    assert "1.1.1.1" not in str(s)
    monkeypatch.setattr(admin_auth, "_gfails", [time.time()] * admin_auth.GLOBAL_MAX)
    monkeypatch.setattr(admin_auth, "_fails", {})
    assert admin_auth.fail_summary()["global_locked"] is True


def test_security_card_global_lock_warns(monkeypatch):
    import admin_auth
    monkeypatch.setattr(admin_auth, "fail_summary", lambda: {"enabled": True, "recent": 30, "locked": 0,
                                                             "global_locked": True, "window_min": 15})
    monkeypatch.setattr(members, "login_fail_count", lambda h=24: 0)
    c = ops_center._card("security", "資安中心", "")
    ops_center.card_security(c, {})
    assert c["state"] == "warn" and ["全域鎖定", "是（失敗次數過多，暫停所有密碼登入）"] in c["facts"]


def test_llm_chain_shows_fallback_without_keys(monkeypatch):
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    assert ops_center._llm_chain() == "未設定（使用規則式摘要）"
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert ops_center._llm_chain() == "Gemini（失敗時改用規則式摘要）"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "y")
    assert ops_center._llm_chain() == "Gemini → Claude → 規則式摘要"
    import llm
    assert "x" not in str(llm.configured_providers()) and "y" not in str(llm.configured_providers())


def test_frontend_panel_escapes_and_loads_on_diag():
    html = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "if(id==='diag'){fetchOps();" in html
    i = html.index("async function fetchOps(){")
    body = html[i:i + 3000]
    assert "fetch('/api/admin/ops'" in body and "if(_opsBusy){_opsAgain=true;return;}" in body
    assert "escH(k.note)" in body and "escH(k.title" in body
    # 12/26：每組「標題：數值」改由 _opsFact 產生（長內容換到標題下方）；標題、數值與每一段都要跳脫
    assert "(k.facts||[]).map(_opsFact)" in body
    j = html.index("function _opsFact(f){")
    fact = html[j:html.index("async function fetchOps(){")]
    assert "escH(k)" in fact and "escH(v)" in fact and "escH(segs[0])" in fact and "escH(x)" in fact
    assert "${k}" not in fact and "${v}" not in fact and "${x}" not in fact      # 沒有未跳脫的插值
    assert "fetch('/api/admin/backup/verify',{method:'POST',cache:'no-store',headers:TS_H})" in html


# ── 第二輪審查（Codex 12/04）──
def test_holiday_fetch_cold_cache_no_network(monkeypatch):
    import requests
    import data_fetcher as df
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: None)
    monkeypatch.setattr(df, "_holiday_fail_until", 0)
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("不該對外連線"))
    with df.no_network():
        assert df._fetch_official_holiday_set() is None
        assert df.holiday_calendar_source() == "static"
    assert df._holiday_fail_until == 0 and df.network_allowed()


def test_no_network_flag_is_per_thread():
    import data_fetcher as df
    seen = []
    with df.no_network():
        t = threading.Thread(target=lambda: seen.append(df.network_allowed()))
        t.start(); t.join()
        assert not df.network_allowed()
    assert seen == [True] and df.network_allowed()


def test_public_heartbeat_http_shape_unchanged(monkeypatch):
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False)
    r = c.get("/api/public/heartbeat")
    assert r.status_code in (200, 503) and set(r.get_json()) == {"ok"}
    monkeypatch.setenv("HEARTBEAT_TOKEN", "tok123")
    r = c.get("/api/public/heartbeat?key=tok123")
    j = r.get_json()
    assert "problems" in j and "read_errors" not in j and "calendar_source" not in j
    assert r.status_code == (503 if j["problems"] else 200)


def test_heartbeat_tick_read_error_recorded(monkeypatch):
    import jobrun
    from state_store import store
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda key: ("error", None) if key == jobrun.TICK_KEY else real(key))
    with app_module.app.test_request_context("/"):
        hb = app_module._heartbeat_snapshot()
    assert "scheduler_tick" in hb["read_errors"]


def test_clear_during_compute_is_not_overwritten(monkeypatch):
    """A 正在算（讀到舊備份結果）時 B 完成驗證並清快取：A 的舊結果不能寫回快取。"""
    started, release = threading.Event(), threading.Event()

    def slow_build(ctx):
        started.set(); release.wait(2)
        return {"cards": [], "counts": {}, "v": "old"}
    monkeypatch.setattr(ops_center, "build", slow_build)
    t = threading.Thread(target=ops_center.snapshot, args=(dict,))
    t.start(); started.wait(2)
    ops_center.clear_cache()
    release.set(); t.join()
    assert ops_center._cur[1] is None
    monkeypatch.setattr(ops_center, "build", lambda ctx: {"cards": [], "counts": {}, "v": "new"})
    assert ops_center.snapshot(dict)["v"] == "new"


def test_ttl_expiry_and_age(monkeypatch):
    n = []
    monkeypatch.setattr(ops_center, "build", lambda ctx: n.append(1) or {"cards": [], "counts": {}})
    a = ops_center.snapshot(dict, ttl=0.2)
    ops_center.snapshot(dict, ttl=0.2)
    assert len(n) == 1 and a["age_s"] == 0 and a["stale"] is False and a["computed_at"]
    time.sleep(0.25)
    ops_center.snapshot(dict, ttl=0.2)
    assert len(n) == 2


def test_build_error_releases_lock_and_backs_off(monkeypatch):
    n = []

    def bad(ctx):
        n.append(1)
        raise RuntimeError("pg stuck")
    monkeypatch.setattr(ops_center, "build", bad)
    with pytest.raises(RuntimeError):
        ops_center.snapshot(dict)
    with pytest.raises(RuntimeError):
        ops_center.snapshot(dict)                   # 5 秒內不重算
    assert len(n) == 1 and not ops_center._snap_lock.locked()


def test_waiter_gets_previous_result_marked_stale(monkeypatch):
    monkeypatch.setattr(ops_center, "LOCK_WAIT_SEC", 0.1)
    monkeypatch.setattr(ops_center, "build", lambda ctx: {"cards": [], "counts": {}})
    ops_center.snapshot(dict, ttl=0.01)
    time.sleep(0.02)
    ops_center._snap_lock.acquire()
    try:
        r = ops_center.snapshot(dict, ttl=0.01)
    finally:
        ops_center._snap_lock.release()
    assert r["stale"] is True


def _data_card(monkeypatch, items, srcs, counts):
    import freshness
    import source_health
    import official_pack
    monkeypatch.setattr(freshness, "status", lambda: {"items": items})
    monkeypatch.setattr(source_health, "snapshot", lambda: {"sources": srcs, "counts": counts})
    monkeypatch.setattr(official_pack, "stats", lambda w: {"missing_rate": None})
    c = ops_center._card("data", "資料品質", "")
    ops_center.card_data(c, {})
    return c


def test_data_card_priority(monkeypatch):
    unk = [{"name": n, "status": "unknown"} for n in "ABCD"]
    down = [{"name": "證交所", "state": "down"}]
    assert _data_card(monkeypatch, unk, down, {"down": 1})["state"] == "fail"            # 已知中斷優先
    okk = [{"name": "A", "status": "ok"}, {"name": "B", "status": "ok"}, {"name": "C", "status": "unknown"}]
    assert _data_card(monkeypatch, okk, [], {})["state"] == "unk"                         # 沒有來源紀錄不算正常
    assert _data_card(monkeypatch, okk, [{"name": "x", "state": "ok"}], {"ok": 1})["state"] == "warn"   # 部分未知
    allok = [{"name": "A", "status": "ok"}]
    assert _data_card(monkeypatch, allok, [{"name": "x", "state": "ok"}], {"ok": 1})["state"] == "ok"


def test_old_backup_record_format_still_alarms():
    from state_store import store
    store.set_meta(ops_center.BACKUP_VERIFY_KEY, {"at": time.time(), "ok": True, "match": False, "rows_db": 5, "rows_restored": 4})
    c = ops_center._card("db", "資料庫", "")
    ops_center.card_db(c, {})
    assert c["state"] == "fail"


def test_research_unknown_trading_day_not_ok(monkeypatch):
    import jobrun
    monkeypatch.setattr(ops_center, "_shadow_stats", lambda ctx: {"pending_n": 0, "pending_oldest": None})
    monkeypatch.setattr(jobrun, "status", lambda ensure=True: {"db_ok": True, "trading_day": None, "jobs": []})
    c = ops_center._card("research", "量化研究", "")
    ops_center.card_research(c, {})
    assert c["state"] == "warn"


# ── 第三輪審查（Codex 12/04）──
def test_old_generation_error_does_not_block_new_refresh(monkeypatch):
    """A 計算中被 clear_cache()，A 之後失敗：不該讓新世代的刷新進入 5 秒退避。"""
    started, release = threading.Event(), threading.Event()

    def slow_bad(ctx):
        started.set(); release.wait(2)
        raise RuntimeError("old gen fails")
    monkeypatch.setattr(ops_center, "build", slow_bad)
    errs = []
    t = threading.Thread(target=lambda: errs.append(pytest.raises(RuntimeError, ops_center.snapshot, dict)))
    t.start(); started.wait(2)
    ops_center.clear_cache()
    release.set(); t.join()
    monkeypatch.setattr(ops_center, "build", lambda ctx: {"cards": [], "counts": {}, "v": "new"})
    assert ops_center.snapshot(dict)["v"] == "new"


def test_cache_entry_is_one_consistent_pair():
    """結果與時間存成同一個 tuple，一次讀到一致的一對。"""
    ops_center.clear_cache()
    assert isinstance(ops_center._cur, tuple) and ops_center._cur == (0.0, None)


def test_snapshot_runs_with_statement_timeout(monkeypatch):
    import state_store
    seen = []
    monkeypatch.setattr(ops_center, "build", lambda ctx: seen.append(getattr(state_store._STMT_TLS, "ms", None)) or {"cards": [], "counts": {}})
    ops_center.snapshot(dict)
    assert seen == [ops_center.STATEMENT_TIMEOUT_MS] and getattr(state_store._STMT_TLS, "ms", None) is None


def test_statement_timeout_is_per_thread_and_restored():
    import state_store
    seen = []
    with state_store.statement_timeout(1234):
        t = threading.Thread(target=lambda: seen.append(getattr(state_store._STMT_TLS, "ms", None)))
        t.start(); t.join()
        assert state_store._STMT_TLS.ms == 1234
        from state_store import store
        assert store.read_meta("nope_key_1204")[0] == "missing"     # SQLite 下無作用、照常可讀
    assert seen == [None] and getattr(state_store._STMT_TLS, "ms", None) is None


def test_corrupt_meta_value_is_not_a_db_failure():
    from state_store import store
    with store._conn() as conn:
        conn.execute("INSERT INTO meta(key,value) VALUES(?,?)", ("ops_bad_json_1204", "{not json"))
    before = store.last_read_error_at
    assert store.read_meta("ops_bad_json_1204") == ("error", None)
    assert store.last_read_error_at == before


def test_holiday_source_requires_current_year(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_cache_get", lambda *a, **k: {"2027-01-01", "2027-02-10"})
    assert df.holiday_calendar_source(2026) == "static"
    assert df.holiday_calendar_source(2027) == "official"


def test_site_card_uses_calendar_source_from_heartbeat():
    c = ops_center._card("site", "正式網站", "")
    ops_center.card_site(c, {"heartbeat": {"problems": [], "read_errors": [], "calendar_source": "static"}, "state_n": 0, "state_slow": 0})
    assert ["交易日曆", "內建假日清單（官方休市表未載入）"] in c["facts"]


def test_backup_verify_tolerates_insert_during_export(monkeypatch):
    import shadow
    from state_store import store
    shadow.ensure_table()
    real = shadow.export_csv

    def export_then_insert(*a, **k):
        out = real(*a, **k)
        with store._conn() as conn:
            conn.execute("INSERT INTO shadow_signals (bar_date,ticker,code,name,kind,direction,score,entry,stop,status,features,created_at)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("2026-12-04", "9998.TW", "9998", "測試", "candidate", "buy", 70, 100.0, 95.0, "pending", "{}", "2026-12-04"))
        return out
    monkeypatch.setattr(shadow, "export_csv", export_then_insert)
    out = shadow.verify_backup()
    assert out["ok"] and out["match"] is True and out["rows_db_after"] == out["rows_db"] + 1


def test_frontend_age_uses_server_age_not_client_clock():
    html = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
    i = html.index("function _opsAgeText(")
    body = html[i:i + 1200]
    assert "performance.now()" in body and "Date.now()" not in body and "_OPS_OLD_SEC" in body


def test_heartbeat_survives_non_dict_health_meta(monkeypatch):
    from state_store import store
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda key: ("ok", ["x"]) if key == app_module._HEALTH_WATCH_KEY else real(key))
    with app_module.app.test_request_context("/"):
        hb = app_module._heartbeat_snapshot()
    assert "problems" in hb


# ── 第四輪審查（Codex 12/04）──
def test_ops_read_failure_does_not_flag_site_db():
    import state_store
    from state_store import store
    before = store.last_read_error_at
    with state_store.statement_timeout(3000):
        store._read_failed()
    assert store.last_read_error_at == before
    store._read_failed()
    assert store.last_read_error_at > before


def test_lock_timeout_does_not_return_invalidated_snapshot(monkeypatch):
    monkeypatch.setattr(ops_center, "LOCK_WAIT_SEC", 0.3)
    monkeypatch.setattr(ops_center, "build", lambda ctx: {"cards": [], "counts": {}, "v": "A"})
    ops_center.snapshot(dict, ttl=0.01)
    time.sleep(0.02)
    ops_center._snap_lock.acquire()
    try:
        out = []
        t = threading.Thread(target=lambda: out.append(_try(lambda: ops_center.snapshot(dict, ttl=0.01))))
        t.start(); time.sleep(0.1)
        ops_center.clear_cache()                 # 等待中，備份驗證清了快取
        t.join()
    finally:
        ops_center._snap_lock.release()
    assert isinstance(out[0], TimeoutError)


def _try(fn):
    try:
        return fn()
    except Exception as e:
        return e


def test_backup_verify_catches_missing_csv_row(monkeypatch):
    import shadow
    shadow.ensure_table()
    shadow._insert([{"bar_date": "2026-12-01", "ticker": "8871.TW", "code": "8871", "name": "T", "kind": "candidate",
                     "direction": "buy", "score": 80, "entry": 100, "stop": 95, "tp1": 110, "tp2": 115, "tp3": 125,
                     "size_cat": "中型股", "sector": "半導體業", "created_at": "2026-12-01T00:00:00",
                     "features": {}, "model_prob": None}])
    real = shadow.export_csv
    from state_store import store

    def drop_last(*a, **k):
        with store._conn() as conn:     # 第一次計數後、匯出前有新訊號寫入，且匯出內容少了一列
            conn.execute("INSERT INTO shadow_signals (bar_date,ticker,code,name,kind,direction,score,entry,stop,status,features,created_at)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         ("2026-12-04", "9997.TW", "9997", "測試", "candidate", "buy", 70, 100.0, 95.0, "pending", "{}", "2026-12-04"))
        body, n = real(*a, **k)
        return "\n".join(body.rstrip("\r\n").splitlines()[:-1]) + "\n", n
    monkeypatch.setattr(shadow, "export_csv", drop_last)
    out = shadow.verify_backup()
    assert out["ok"] and out["match"] is False


def test_frontend_retries_after_stale_response():
    html = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
    assert "if(d.stale&&_opsRetry<3)" in html


def test_heartbeat_reports_calendar_used(monkeypatch):
    import data_fetcher as df
    seq = iter(["official", "static"])           # 判斷前官方、判斷後到期 → 標內建清單
    monkeypatch.setattr(df, "holiday_calendar_source", lambda *a: next(seq, "static"))
    with app_module.app.test_request_context("/"):
        hb = app_module._heartbeat_snapshot()
    assert hb["calendar_source"] == "static"


# ── 12/04 晚間（站主截圖）：可選 AI 報告來源中斷時，資料品質卡不該標紅色異常 ──
def test_data_card_optional_source_down_is_warn_not_fail(monkeypatch):
    import source_health
    allok = [{"name": "A", "status": "ok"}]
    gem = {"host": "generativelanguage.googleapis.com", "name": "Google Gemini（AI 報告，可選）", "state": "down"}
    ok = {"host": "openapi.twse.com.tw", "name": "證交所", "state": "ok"}
    c = _data_card(monkeypatch, allok, [gem, ok], {"ok": 1, "down": 1})
    assert c["state"] == "warn"
    assert ["中斷但不影響資料", "Google Gemini（AI 報告，可選）"] in c["facts"]
    assert not any(f[0] == "中斷的來源" for f in c["facts"])
    # 關鍵來源中斷仍標異常
    twse = {"host": "openapi.twse.com.tw", "name": "證交所", "state": "down"}
    c = _data_card(monkeypatch, allok, [gem, twse], {"down": 2})
    assert c["state"] == "fail" and ["中斷的來源", "證交所"] in c["facts"]
    # 盤中專用來源在非交易時段中斷：留意
    monkeypatch.setattr(source_health, "_in_trading_window", lambda now=None: False)
    mis = {"host": "mis.twse.com.tw", "name": "證交所即時報價", "state": "down"}
    assert _data_card(monkeypatch, allok, [mis], {"down": 1})["state"] == "warn"
    monkeypatch.setattr(source_health, "_in_trading_window", lambda now=None: True)
    assert _data_card(monkeypatch, allok, [mis], {"down": 1})["state"] == "fail"


def test_health_and_ops_share_down_classification():
    import inspect
    import source_health
    assert "classify_down(" in inspect.getsource(source_health.summary)
    assert "classify_down(" in inspect.getsource(ops_center.card_data)
