"""2026-12-21 外部審查 R03／R07／F01：維運可觀測性缺口。

R03：排程首次成功的時間不可被之後的失敗覆寫（first_ok_at）；1830／2200／0600 掃描只登記追蹤。
R07：開機寫 meta deploy_seen:<commit>（已有不覆寫），維運中心部署卡顯示「此版首次上線」與資料版本。
F01：依路由模板累計伺服器端延遲分布（p50/p95/p99、狀態類別、冷暖），/api/admin/perf 只給站主。
"""
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from flask import Response

import jobrun
import mem_watch
import ops_center
from state_store import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPE = timezone(timedelta(hours=8))


# ───────── R03 ─────────
@pytest.fixture()
def jr(monkeypatch):
    jobrun.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs")
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    clock = {"t": datetime(2026, 12, 3, 8, 40, tzinfo=TPE)}
    monkeypatch.setattr(jobrun, "_now", lambda: clock["t"])
    yield clock
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs")


def test_first_ok_kept_after_later_failure(jr):
    jobrun.start("final", "2026-12-03")
    jobrun.finish("final", "ok", detail="sent=3", occ_date="2026-12-03")            # 08:40 成功
    jr["t"] = datetime(2026, 12, 3, 9, 10, tzinfo=TPE)
    jobrun.start("final", "2026-12-03")                                               # 重複觸發
    jobrun.finish("final", "failed", reason="dup", occ_date="2026-12-03")             # 09:10 失敗
    r = jobrun.rows("2026-12-03")["final"]
    assert r["result"] == "ok"
    assert r["finished_at"] == "2026-12-03T08:40:00+08:00"
    assert r["first_ok_at"] == "2026-12-03T08:40:00+08:00"
    assert r["reason"] is None and r["detail"] == "sent=3"                           # 失敗原因不蓋掉成功紀錄
    assert r["attempts"] == 2
    st = {j["job"]: j for j in jobrun.status(jr["t"])["jobs"]}
    assert st["final"]["first_ok_at"] == "2026-12-03T08:40:00+08:00" and st["final"]["state"] == "done"


def test_rerun_success_updates_finish_but_not_first_ok(jr):
    jobrun.finish("close_scan", "failed", reason="x", occ_date="2026-12-03")
    r = jobrun.rows("2026-12-03")["close_scan"]
    assert r["first_ok_at"] is None                                                   # 失敗不寫首次成功
    jr["t"] = datetime(2026, 12, 3, 16, 50, tzinfo=TPE)
    jobrun.finish("close_scan", "zero", occ_date="2026-12-03")                        # 合法零筆也算成功
    jr["t"] = datetime(2026, 12, 3, 17, 20, tzinfo=TPE)
    jobrun.finish("close_scan", "ok", occ_date="2026-12-03")
    r = jobrun.rows("2026-12-03")["close_scan"]
    assert r["first_ok_at"] == "2026-12-03T16:50:00+08:00"
    assert r["finished_at"] == "2026-12-03T17:20:00+08:00" and r["result"] == "ok"


def test_legacy_success_row_first_ok_not_guessed(jr):
    """加欄前就已成功的舊列：首次成功時間未知，之後再成功也不補猜。"""
    with store._conn() as conn:
        conn.execute("INSERT INTO job_runs (occ_date, job, finished_at, result, attempts) VALUES (?,?,?,?,?)",
                     ("2026-12-03", "final", "2026-12-03T08:30:00+08:00", "ok", 1))
    jr["t"] = datetime(2026, 12, 3, 9, 30, tzinfo=TPE)
    jobrun.finish("final", "ok", occ_date="2026-12-03")
    assert jobrun.rows("2026-12-03")["final"]["first_ok_at"] is None


def test_ensure_table_adds_column_to_old_table(monkeypatch):
    with store._conn() as conn:
        conn.execute("DROP TABLE IF EXISTS job_runs")
        conn.execute("""CREATE TABLE job_runs (
            occ_date TEXT NOT NULL, job TEXT NOT NULL, started_at TEXT, finished_at TEXT, result TEXT,
            reason TEXT, attempts INTEGER DEFAULT 0, detail TEXT, actor TEXT, updated_at TEXT,
            PRIMARY KEY (occ_date, job))""")
    monkeypatch.setattr(jobrun, "_ready", False)
    jobrun.ensure_table()
    with store._conn() as conn:
        cols = {dict(r)["name"] for r in conn.execute("PRAGMA table_info(job_runs)").fetchall()}
    assert "first_ok_at" in cols


def test_other_scan_slots_tracked_without_alarms(jr):
    assert {jobrun.SLOT_JOB[s] for s in ("1830", "2200", "0600")} == set(jobrun.TRACKED_ONLY)
    assert jobrun.SLOT_JOB["0820"] == "final" and jobrun.SLOT_JOB["1630"] == "close_scan"
    assert not set(jobrun.TRACKED_ONLY) & set(jobrun.EXPECTED)       # 不參與逾時判斷、不觸發告警
    jr["t"] = datetime(2026, 12, 3, 23, 0, tzinfo=TPE)
    s = jobrun.status(jr["t"])
    tr = {t["job"]: t for t in s["tracked"]}
    assert set(tr) == set(jobrun.TRACKED_ONLY) and tr["scan_2200"]["result"] is None   # 沒紀錄照實 None
    assert not set(jobrun.TRACKED_ONLY) & set(s["problems"])


def test_2200_scan_crossing_midnight_stays_on_start_date(jr):
    jr["t"] = datetime(2026, 12, 3, 22, 0, tzinfo=TPE)
    jobrun.start("scan_2200")
    jr["t"] = datetime(2026, 12, 4, 0, 20, tzinfo=TPE)
    jobrun.finish("scan_2200", "ok", detail="sent=0")
    assert jobrun.rows("2026-12-03")["scan_2200"]["first_ok_at"] == "2026-12-04T00:20:00+08:00"
    assert "scan_2200" not in jobrun.rows("2026-12-04")
    jobrun.finish("scan_2200", "failed")                     # 已取出：之後不帶日期的 finish 用當天
    assert "scan_2200" in jobrun.rows("2026-12-04")


# ───────── R07 ─────────
def _clear_meta(key):
    with store._conn() as conn:
        conn.execute("DELETE FROM meta WHERE key=?", (key,))


def test_deploy_seen_not_overwritten_on_restart():
    sha = "t" + uuid.uuid4().hex[:11]
    key = ops_center.deploy_seen_key(sha)
    try:
        t1 = datetime(2026, 12, 21, 14, 30, tzinfo=TPE).timestamp()
        assert ops_center.record_deploy_seen(sha, now=t1) is True
        assert ops_center.record_deploy_seen(sha, now=t1 + 3600) is True       # 同一版再開機
        st, v = store.read_meta(key)
        assert st == "ok" and v["at"] == t1 and v["at_tpe"] == "2026-12-21 14:30:00"
        assert ops_center.record_deploy_seen(None) is None                     # 沒有 commit 不寫
        assert ops_center.record_deploy_seen("") is None
    finally:
        _clear_meta(key)


def _boot(tmp_path, sha):
    code = ("import sys, os\n"
            "sys.path.insert(0, %r)\n"
            "import config; config.SYSTEM['db_path'] = %r\n"
            "import app\n"
            "from state_store import store\n"
            "v = store.get_meta('deploy_seen:%s')\n"
            "print('OK', v['at'] if v else None)\n"
            "sys.stdout.flush(); os._exit(0)\n") % (ROOT, str(tmp_path / "t.db"), sha)
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "PUBLIC_URL")}
    env.update(DB_PATH=str(tmp_path / "t.db"), DISABLE_SCHEDULER="1", RENDER_GIT_COMMIT=sha + "ffffffff")
    r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                       timeout=180)
    out = [x for x in r.stdout.splitlines() if x.startswith("OK ")]
    assert out, r.stderr[-2000:]
    return out[0][3:]


def test_boot_twice_same_commit_keeps_first_seen(tmp_path):
    sha = "b" + uuid.uuid4().hex[:11]                      # 12 碼（開機時取 RENDER_GIT_COMMIT 前 12 碼）
    first = _boot(tmp_path, sha)
    assert first != "None"
    time.sleep(1.1)
    assert _boot(tmp_path, sha) == first


def test_deploy_card_shows_first_seen_and_data_version(monkeypatch):
    import freshness
    sha = "c" + uuid.uuid4().hex[:11]
    key = ops_center.deploy_seen_key(sha)
    monkeypatch.setattr(freshness, "status", lambda *a, **k: {"items": [], "version": "twse_daily=2026-12-19|taifex=2026-12-19"})
    try:
        ops_center.record_deploy_seen(sha, now=datetime(2026, 12, 21, 14, 30, tzinfo=TPE).timestamp())
        c = ops_center._card("deploy", "部署管理", "x")
        ops_center.card_deploy(c, {"commit": sha})
        f = dict(c["facts"])
        assert f["此版首次上線"] == "2026-12-21 14:30"
        assert f["資料版本"] == "twse_daily=2026-12-19|taifex=2026-12-19"
        assert c["state"] == "part"
        c = ops_center._card("deploy", "部署管理", "x")
        ops_center.card_deploy(c, {"commit": "nosuch" + uuid.uuid4().hex[:6]})
        assert dict(c["facts"])["此版首次上線"].startswith("沒有紀錄")                   # 沒紀錄不冒充時間
        c = ops_center._card("deploy", "部署管理", "x")
        ops_center.card_deploy(c, {})
        assert dict(c["facts"])["此版首次上線"] == "—"
    finally:
        _clear_meta(key)


def test_deploy_card_db_error_and_freshness_error_marked_unreadable(monkeypatch):
    import freshness

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(freshness, "status", boom)
    monkeypatch.setattr(store, "read_meta", lambda key: ("error", None))
    c = ops_center._card("deploy", "部署管理", "x")
    ops_center.card_deploy(c, {"commit": "abc"})
    f = dict(c["facts"])
    assert f["此版首次上線"] == "無法讀取" and f["資料版本"] == "無法讀取"


def test_freshness_computed_once_per_build(monkeypatch):
    import freshness
    n = []
    monkeypatch.setattr(freshness, "status", lambda *a, **k: n.append(1) or {"items": [], "version": "v"})
    ops_center.build({})
    assert len(n) == 1                                   # 資料品質卡與部署卡共用一次計算


# ───────── F01 ─────────
def _client(monkeypatch, addr):
    import app as app_module
    import members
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


@pytest.fixture()
def perf_clean():
    mem_watch.perf_reset()
    yield
    mem_watch.perf_reset()


def test_admin_perf_routes_by_template(monkeypatch, perf_clean):
    owner = _client(monkeypatch, "owner-default@example.test")
    for _ in range(4):
        assert owner.get("/healthz").status_code == 200
    owner.get("/no/such/page-" + uuid.uuid4().hex[:6])
    r = owner.get("/api/admin/perf")
    assert r.status_code == 200
    j = r.get_json()
    assert isinstance(j["routes"], dict)
    h = j["routes"]["/healthz"]
    assert h["n"] == 4 and isinstance(h["p95_ms"], int) and h["p50_ms"] <= h["p95_ms"] <= h["p99_ms"]
    assert h["status"]["2xx"] == 4 and h["cold"]["n"] + h["warm"]["n"] == 4
    assert "<unmatched>" in j["routes"]                                  # 404 只記成 <unmatched>，不記實際路徑
    assert not any("no/such" in k for k in j["routes"])
    assert "req_budget_stats" in j and "protect_stats" in j
    assert j["state_requests"] is not None and "resources" in j          # 既有欄位不變


def test_admin_perf_owner_only(monkeypatch, perf_clean):
    member = _client(monkeypatch, "member-" + uuid.uuid4().hex[:6] + "@example.com")
    member.get("/healthz")
    r = member.get("/api/admin/perf")
    assert r.status_code in (401, 403)
    assert b"routes" not in r.data and b"p95_ms" not in r.data


def test_route_template_not_actual_path(monkeypatch, perf_clean):
    import app as app_module
    rule = next(r.rule for r in app_module.app.url_map.iter_rules() if "<" in r.rule and r.rule.startswith("/api/"))
    path = rule.split("<")[0] + "2330"
    with app_module.app.test_request_context(path):
        mem_watch.before_request()
        mem_watch.after_request(path)
    snap = mem_watch.perf_snapshot()["routes"]
    assert path not in snap and any("<" in k for k in snap)


def test_status_classes():
    import app as app_module
    c = mem_watch._classify
    with app_module.app.app_context():
        from flask import jsonify
        assert c(jsonify({"a": 1})) == "2xx"
        assert c(jsonify({"a": 1, "stale": True, "stale_fetched_at": 1})) == "2xx_stale"
        r = jsonify({"code": "load_pending", "pending": True}); r.status_code = 503
        assert c(r) == "503_load_pending"
        r = jsonify({"error": "x"}); r.status_code = 503
        assert c(r) == "5xx"
        r = jsonify({"error": "x"}); r.status_code = 500
        assert c(r) == "5xx"
        r = jsonify({"error": "x"}); r.status_code = 404
        assert c(r) == "4xx"
    big = Response(b'{"stale":true,"x":"' + b"a" * (300 * 1024) + b'"}', mimetype="application/json")
    assert c(big) == "2xx"                               # 大回應不掃描
    hdr = Response(b"x", mimetype="text/plain", headers={"X-Data-Stale": "1"})
    assert c(hdr) == "2xx_stale"


def test_teardown_with_exception_counts_5xx_and_unknown(perf_clean):
    import app as app_module
    with app_module.app.test_request_context("/healthz"):
        from flask import request
        request.url_rule = next(r for r in app_module.app.url_map.iter_rules() if r.rule == "/healthz")
        mem_watch.before_request()
        mem_watch.after_request("/healthz", RuntimeError("x"))             # 未處理例外
        mem_watch.before_request()
        mem_watch.after_request("/healthz")                                # 沒經過 note_response
    st = mem_watch.perf_snapshot()["routes"]["/healthz"]["status"]
    assert st["5xx"] == 1 and st["unknown"] == 1 and st["2xx"] == 0


def test_percentiles_cold_warm_and_bounded_memory(perf_clean, monkeypatch):
    t0 = mem_watch._perf_t0["proc"]
    for ms in [1] * 90 + [400] * 9 + [5000]:
        mem_watch._perf_add("/r", ms, "2xx", now=t0 + 3600)
    mem_watch._perf_add("/r", 50, "2xx", now=t0 + 5)                     # 開機 10 分鐘內＝冷
    r = mem_watch.perf_snapshot()["routes"]["/r"]
    assert r["warm"]["n"] == 100 and r["cold"]["n"] == 1 and r["n"] == 101
    assert r["warm"]["p50_ms"] == 2 and r["warm"]["p95_ms"] == 500 and r["warm"]["p99_ms"] == 500
    assert r["warm"]["max_ms"] == 5000 and r["cold"]["p95_ms"] == 50
    monkeypatch.setattr(mem_watch, "PERF_ROUTE_MAX", 5)
    for i in range(50):
        mem_watch._perf_add(f"/x{i}", 3, "2xx")
    snap = mem_watch.perf_snapshot()["routes"]
    assert len(snap) <= 6 and snap["<other>"]["n"] >= 45                # 路由數有上限，其餘併入 <other>
