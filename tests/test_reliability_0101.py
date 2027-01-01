"""1/1 審查：資料庫短暫讀不到、同時執行、跨日與排隊時的修正。每一項都先在修正前的程式重現過。"""
import concurrent.futures as cf
import threading
import time
from datetime import datetime

import pytest
import requests

import req_budget
import state_store
from crawler import history, ledger, planner, tune, validate
from state_store import store

T = time.time()
_REAL_SEND = requests.adapters.HTTPAdapter.send       # conftest 在每個測試裡擋掉對外連線；這裡只連本機的測試伺服器


@pytest.fixture(autouse=True)
def _clean():
    yield
    history.reset()
    planner.reset()
    state_store._unread_meta.clear()
    getattr(state_store._unread_here, "keys", set()).clear()


def _cell(**k):
    return {"n": 0, "ok": 0, "stale": 0, "fail": 0, "blocked": 0, "empty": 0, "first_ok": None, "src": None, "backup": False,
            "ms": [], "ck": None, "x": None, "m": {}, **k}


def test_history_merges_same_day_after_database_returns(monkeypatch):
    day = history._day(T)
    saved = {"crawler_daily": {"margin": {day: _cell(n=20, ok=19, fail=1, first_ok=900, ck="fail", k={"timeout": 1})}},
             "crawler_recent": {"margin": [{"at": T - 60, "src": "a"}], "foreign": [{"at": T - 90, "src": "b"}]}}
    wrote = {}
    monkeypatch.setattr(store, "set_meta", lambda k, v: wrote.update({k: v}) or True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    history._st.update(loaded=False, dirty=False, flushed=0.0, load_err=False)
    history.on_note("margin", "twse", "ok", {"at": T, "ms": 5}, "twse", "證交所")
    history.flush(True)
    assert not wrote                                     # 還是讀不到：不寫
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", saved[k]))
    history.flush(True)
    c = wrote["crawler_daily"]["margin"][day]
    assert (c["n"], c["ok"], c["fail"], c["ck"], c["k"]) == (21, 20, 1, "fail", {"timeout": 1}) and c["first_ok"] <= 900
    assert [r["src"] for r in wrote["crawler_recent"]["margin"]] == ["a", "twse"] and wrote["crawler_recent"]["foreign"]
    history.on_note("margin", "twse", "ok", {"at": T}, "twse", "證交所")
    history.flush(True)
    assert wrote["crawler_daily"]["margin"][day]["n"] == 22 and wrote["crawler_recent"]["foreign"]      # 下一次寫入沒有再丟


def test_failbook_adds_up_after_database_returns(monkeypatch):
    wrote = {}
    monkeypatch.setattr(store, "set_meta", lambda k, v: wrote.update({k: v}) or True)
    monkeypatch.setattr(ledger, "_fb", {"loaded": True, "v": {}, "dirty": False, "flushed": 0.0, "load_err": True})
    monkeypatch.setattr(ledger, "_read", lambda s, k: {"a|b|timeout": {"n": 100, "first": 5.0, "last": 9.0, "days": ["2026-12-30"]}})
    ledger._fail("a", "b", "timeout", {"at": T})
    ledger.flush(True)
    e = wrote["crawler_failbook"]["a|b|timeout"]
    assert e["n"] == 101 and e["first"] == 5.0 and e["last"] == T and e["days"][0] == "2026-12-30" and len(e["days"]) == 2


def test_cross_result_belongs_to_the_compared_day(monkeypatch):
    got = []
    monkeypatch.setattr(history, "on_cross", lambda item, st, day=None: got.append((st, day)))
    monkeypatch.setattr(ledger, "event", lambda *a, **k: None)
    monkeypatch.setattr(ledger, "note_failure_only", lambda *a, **k: None)
    monkeypatch.setattr(validate, "_cross", {})
    row = lambda d, v: {"date": d, "values": {"x": v}}                      # noqa: E731
    monkeypatch.setattr(validate, "_seen", {("foreign", "twse"): [row("2026-12-30", 100), row("2026-12-31", 120)],
                                            ("foreign", "finmind"): [row("2026-12-30", 500)]})
    validate._compare("foreign")
    assert got == [("fail", "2026-12-30")]
    monkeypatch.setattr(validate, "check_foreign", lambda d: [])
    last = validate.run_all()["foreign"][-1]
    assert last["status"] == validate.SKIP and "不一致" in last["detail"]       # 舊的不一致照樣列出，但不算到今天


def test_pcr_missing_date_does_not_hide_other_checks():
    out = validate.check_taifex({"pcr": [{"date": "2026-12-30", "oi_ratio": 90}, {"date": None, "oi_ratio": 91}]})
    assert {"taifex_pcr", "taifex_large", "taifex_options"} <= set(out)
    assert validate.FAIL in [c["status"] for c in out["taifex_pcr"]]


def test_near_covers_arrivals_around_midnight(monkeypatch):
    from crawler import registry
    it = next(i for i in registry.ITEMS if i.get("freshness"))
    monkeypatch.setattr(planner, "_load", lambda: {it["key"]: [["2026-12-28", 1435], ["2026-12-29", 1445], ["2026-12-30", 1450]]})
    at = lambda h, m: planner.near(it["freshness"], datetime(2026, 12, 31, h, m))      # noqa: E731
    assert at(23, 50) and at(0, 5) and not at(12, 0) and not at(3, 0)


def test_tune_keeps_owner_choice_made_during_a_read(monkeypatch):
    new = {"mode": "off"}

    def slow():
        with tune._mlock:
            tune._mem.update(v=new, at=time.time() + 300, gen=tune._mem.get("gen", 0) + 1)      # 讀到一半，站主存了新設定
        return {"mode": "auto"}
    monkeypatch.setattr(tune, "_mem", {"at": 0.0, "v": None, "bad": False})
    monkeypatch.setattr(tune, "_read", slow)
    assert tune._state() is new and tune._state() is new


def test_block_cooldown_retries_after_failed_read(monkeypatch):
    import block_cooldown as bc
    st, until = {}, time.time() + 600
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    bc.load(st, "k")
    assert not st.get("loaded") and not st.get("until")
    st["retry"] = 0
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"until": until, "since": 1.0, "n": 3}))
    bc.load(st, "k")
    assert st["loaded"] and st["until"] == until and st["n"] == 3


def test_last_good_does_not_overwrite_before_restore(monkeypatch):
    import last_good as lg
    wrote = []
    monkeypatch.setattr(lg, "_mem", type(lg._mem)({"k": [time.time(), "{}", 2]}))
    monkeypatch.setattr(lg, "_st", {**lg._st, "loaded": False, "sig": "", "wrote": 0.0})
    monkeypatch.setattr(store, "set_meta", lambda k, v: wrote.append(k) or True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert lg.flush() is False and not wrote
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    assert lg.flush() is True and wrote
    assert lg.INCOMPLETE.search(b'{"stale" : true}') and not lg.INCOMPLETE.search(b'{"stale": false}')


def test_office_calendar_is_kept_per_year(monkeypatch):
    import backup_sources as bs
    monkeypatch.setattr(bs, "_mem", {})
    asked = []
    monkeypatch.setattr(bs, "_get", lambda u, t=12: (_ for _ in ()).throw(ValueError("x")) if asked.append(u) else b"")
    bs._mem["calendar:2026"] = (time.time() + 999, {"year": 2026, "days": {"2026-01-01"}})
    assert bs.office_holidays(2026) == {"2026-01-01"} and not asked
    bs.office_holidays(2027)
    assert asked                                          # 換年度要真的去問


def test_macro_backup_drops_expired(monkeypatch):
    import macro_backup as mb
    monkeypatch.setattr(mb, "_mem", {"https://x.test/old": (time.time() - 1, {"a": 1}, "")})
    monkeypatch.setattr(mb, "_note", lambda *a, **k: None)
    mb.ask("ofr", "https://x.test/new", fetch=lambda: {"2026-12-31": 1.0})
    assert list(mb._mem) == ["https://x.test/new"]


def test_reader_that_failed_cannot_write_even_if_another_succeeds(monkeypatch):
    key = "margin_balance_history"
    assert store.set_meta(key, [1, 2, 3])
    real = store._conn
    with monkeypatch.context() as m:
        m.setattr(store, "_conn", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
        assert store.get_meta(key, []) == []
    assert store._conn == real
    th = threading.Thread(target=store.get_meta, args=(key,))
    th.start()
    th.join()
    assert store.set_meta(key, [9]) is False and store.read_meta(key)[1] == [1, 2, 3]
    assert store.get_meta(key) == [1, 2, 3] and store.set_meta(key, [1, 2, 3, 4])


def test_prune_prefix_is_literal():
    old = "2020-01-01T00:00:00+00:00"
    with store._conn() as c:
        for k in ("abc_1", "abcX1"):
            c.execute("INSERT INTO meta(key,value,updated_at) VALUES(?,?,?)", (k, "1", old))
    assert store.prune_meta_prefix("abc_", 30) == 1 and store.read_meta("abcX1")[0] == "ok"
    store.delete_meta("abcX1")


def test_lease_expiry_counts_from_when_it_was_granted():
    now = int(time.time())
    with store._conn() as c:
        store._ensure_lease()
        c.execute("DELETE FROM run_lease WHERE k=?", ("t0101",))
        c.execute("INSERT INTO run_lease(k,holder,expires,acquired) VALUES(?,?,?,?)", ("t0101", "me", now - 10, now - 190))
        store._extend_lease(c, "t0101", "me", now - 190, 180)
        got = c.execute("SELECT expires FROM run_lease WHERE k=?", ("t0101",)).fetchone()["expires"]
        c.execute("DELETE FROM run_lease WHERE k=?", ("t0101",))
    assert got >= now + 180


def test_timeout_raised_by_the_job_is_not_pending():
    def boom():
        raise TimeoutError("job")
    with pytest.raises(TimeoutError) as e:
        req_budget.run("t0101:boom", boom, 5)
    assert not isinstance(e.value, req_budget.Pending)


def test_stock_queue_limit_applies_to_kick(monkeypatch):
    pool, gate = cf.ThreadPoolExecutor(max_workers=1), threading.Event()
    monkeypatch.setattr(req_budget, "_STOCK_POOL", pool)
    monkeypatch.setattr(req_budget, "STOCK_QUEUE_MAX", 2)
    try:
        took = [req_budget.kick(f"fund:t{i}", gate.wait) for i in range(6)]
        assert took.count(True) <= 4 and took[-1] is False
    finally:
        gate.set()
        pool.shutdown(wait=True)


def test_client_always_has_a_timeout_and_rechecks_after_queueing(monkeypatch):
    from engine import client
    client.reset()
    seen = []

    def fake(url, k):
        seen.append(k["timeout"])
        r = requests.Response()
        r.status_code, r._content = 200, b"ok"
        return r
    monkeypatch.setattr(client, "_send", fake)
    client.get("https://x.test/a", total=8)
    client.get("https://x.test/a", total=8, timeout=(5, 60))
    assert all(x is not None and x <= 8 for t in seen for x in t) and seen[1][0] == 5
    slot = threading.BoundedSemaphore(1)
    slot.acquire()
    monkeypatch.setitem(client._slots, "x.test", slot)
    err = []

    def queued():
        try:
            client.get("https://x.test/b", total=8)
        except client.Stopped as e:
            err.append(e.kind)
    th = threading.Thread(target=queued)
    th.start()
    time.sleep(0.2)
    with client._lock:
        client._host_until["x.test"] = time.monotonic() + 60
    slot.release()
    th.join(5)
    client.reset()
    assert err == ["limited"] and len(seen) == 2 and slot.acquire(blocking=False)


def test_accuracy_day_with_missing_files_is_not_done(monkeypatch):
    from engine import accuracy
    m = {"days": [{"day": "2026-12-31", "n": 1, "bad": 0, "todo": ["inst_otc"]}, {"day": "2026-12-30", "n": 1, "bad": 0, "todo": []},
                  {"day": "2026-12-29", "n": 1, "bad": 0}]}
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", m))
    assert [accuracy.done(d) for d in ("2026-12-31", "2026-12-30", "2026-12-29")] == [False, True, True]


def test_accuracy_fix_skips_rows_updated_meanwhile(monkeypatch):
    import accuracy_fix as af
    put, off = [], {str(1000 + i): (float(i),) for i in range(4)}
    monkeypatch.setitem(af.WAYS, "t", (lambda d: off, lambda d, rows: put.append(rows)))
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    wrong = {"1001": (9.0,), "1002": (8.0,)}
    reads = [dict(wrong), {"1001": (9.0,), "1002": (2.0,)}]
    af.apply("t", "2026-12-31", wrong, off, lambda a, b: [0] if a != b else [], lambda: reads.pop(0))
    assert put == [{"1001": (1.0,)}]


def test_grid_expected_counts_vanished_products():
    from engine import expect, parse
    p = parse.Parsed("2026-12-31", {"TX|a": {}, "TX|b": {}}, 2, 0, None)
    v = expect.judge_grid(p, ("a", "b"), {"TX|a", "MTX|a", "TE|a", "TF|a"})
    assert v.n_expected == 5 and len(v.missing) == 3


# ── 大量註冊（1/1 站主要求的高壓測試找到的兩點） ──
def test_login_slots_keep_room_for_people_who_logged_in_before(monkeypatch):
    import members
    import security_block
    from app import app
    monkeypatch.setattr(members, "_ask_new", threading.BoundedSemaphore(1))
    monkeypatch.setattr(members, "_ask_known", threading.BoundedSemaphore(1))
    monkeypatch.setattr(security_block, "owner_net", lambda ip: False)
    members.ensure_tables()
    try:
        with app.test_request_context("/", headers={"X-Forwarded-For": "203.0.113.9"}):
            first = members._login_slot()
            assert first is members._ask_new and members._login_slot() is None          # 滿了：新來源請他稍後再試
            members.record_login("known-0101", "", True, "ok")
            second = members._login_slot()
            assert second is members._ask_known and members._login_slot() is None       # 登入過的來源另有名額，也有上限
            first.release()
            second.release()
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM login_events WHERE sub=?", ("known-0101",))


def test_callback_is_turned_away_without_asking_google_when_full(monkeypatch):
    import members
    from app import app
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "t")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "t")
    monkeypatch.setattr(members, "_login_slot", lambda: None)
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: pytest.fail("名額滿了還去問 Google"))
    c = app.test_client()
    ck = members.sign({"s": "st", "n": "no", "c": members.TERMS_VERSION, "exp": int(time.time()) + 60})
    c.set_cookie(members.OAUTH_COOKIE, ck)
    r = c.get("/auth/google/callback?state=st&code=x", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r.headers["Location"].endswith("login=crowd")


def test_failed_login_rows_are_capped_and_the_rest_counted(monkeypatch):
    import members
    from app import app
    rows = []
    monkeypatch.setattr(members, "_sec_write", lambda sql, row: rows.append(row))
    monkeypatch.setattr(members, "FAIL_ROWS_PER_HOUR", 3)
    hour = [500000]
    monkeypatch.setattr(members, "_FAIL_ROWS", {"h": 0, "n": 0, "skip": 0})
    monkeypatch.setattr(members.time, "time", lambda: hour[0] * 3600.0)
    monkeypatch.setattr(members, "purge_expired", lambda *a, **k: False)
    with app.test_request_context("/"):
        for _ in range(10):
            members.record_login("", "", False, "state_or_error")
        assert len(rows) == 3
        assert members.record_login("u", "", True, "ok") and len(rows) == 4              # 成功的登入照存，不受上限影響
        hour[0] += 1
        members.record_login("", "", False, "state_or_error")
    assert [r[5] for r in rows[-2:]] == ["skipped_7", "state_or_error"]


def _resp(code=200, body=b"[]"):
    r = requests.Response()
    r.status_code, r._content = code, body
    return r


def test_short_disconnect_is_asked_once_more(monkeypatch):
    from engine import client
    u, plan, n = "https://www.tpex.org.tw/openapi/v1/x0101", [], []

    def fake(url, k):
        n.append(url)
        x = plan.pop(0)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(client, "_send", fake)
    monkeypatch.setattr(client, "AGAIN_WAIT", 0.0)
    monkeypatch.setattr(client.lastfile, "covers", lambda *a: False)
    monkeypatch.setattr(req_budget, "in_request", lambda: False)

    def go(*p, url=u):
        client.reset()
        plan[:], n[:] = p, []
        try:
            return client.get(url, timeout=5, total=20).status_code, len(n)
        except requests.RequestException as e:
            return type(e).__name__, len(n)
    reset = requests.ConnectionError("reset")
    assert go(reset, _resp()) == (200, 2) and go(_resp(525), _resp()) == (200, 2)
    assert go(reset, reset) == ("ConnectionError", 2)                            # 只補問一次
    assert go(requests.ReadTimeout("slow"), _resp()) == ("ReadTimeout", 1)
    assert go(_resp(403), _resp()) == (403, 1) and go(_resp(429), _resp()) == (429, 1)      # 被拒絕、限流不補問
    assert go(reset, _resp(), url="https://example.test/a") == ("ConnectionError", 1)
    client.reset()
    plan[:], n[:] = [reset, _resp()] * 4, []
    for _ in range(3):
        assert client.get(u, timeout=5, total=20).status_code == 200
    with pytest.raises(requests.ConnectionError):
        client.get(u, timeout=5, total=20)                                       # 同一台主機 5 分鐘內最多補問 3 次
    client.reset()
    plan[:], n[:] = [reset] * 9, []
    with pytest.raises(requests.ConnectionError):
        client.twice(lambda: client.get(u, timeout=5, total=20), u)              # 裡面補問過，外面不再補第二輪
    assert len(n) == 2
    client.reset()
    plan[:], n[:] = [requests.ReadTimeout("slow"), reset, _resp()], []
    with pytest.raises(requests.ConnectionError):
        client.twice(lambda: client.get(u, timeout=5, total=20), u)              # 外面補問的那一次，裡面也不再補
    assert len(n) == 2
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    assert go(reset, _resp()) == ("ConnectionError", 1)                          # 有人在等的網頁請求不補問
    client.reset()


def test_plain_requests_get_a_total_time_limit(monkeypatch):
    """沒有走共用入口的呼叫：對方每隔一下吐一點時，整次也有時間上限；而且不會動到共用入口的停手紀錄。"""
    import http.server
    import source_health as sh
    from engine import client

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(403 if self.path == "/no" else 200)
            self.send_header("Content-Length", "50" if self.path == "/drip" else "2")
            self.end_headers()
            try:
                for _ in range(50 if self.path == "/drip" else 2):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1 if self.path == "/drip" else 0)
            except OSError:
                pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    u = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", _REAL_SEND)
    monkeypatch.setattr(sh, "_total_for", lambda t: 1.0)
    monkeypatch.setattr(requests, "get", requests.api.get)
    monkeypatch.setattr(requests, "post", requests.api.post)
    monkeypatch.setattr(requests, "_sh_installed", False, raising=False)
    monkeypatch.setattr(sh, "_installed", False)
    client.reset()
    try:
        sh.install()
        assert requests.get(u + "/ok", timeout=5).content == b"xx"
        t0 = time.monotonic()
        with pytest.raises(requests.RequestException):
            requests.get(u + "/drip", timeout=5)
        assert time.monotonic() - t0 < 3
        assert requests.get(u + "/no", timeout=5).status_code == 403 and not client._url_until
    finally:
        srv.shutdown()


def test_total_limit_never_shorter_than_the_caller_wants():
    import source_health as sh
    assert sh._total_for(10) == 120 and sh._total_for((5, 240)) == 300 and sh._total_for(None) == 120


def test_self_restart_has_a_deadline(monkeypatch):
    import runpy
    import scheduled_jobs as sj
    conf = runpy.run_path("gunicorn.conf.py")
    made = []
    monkeypatch.setattr(threading, "Timer", lambda s, f, a=(): made.append(s) or type("T", (), {"start": lambda self: None, "daemon": False})())
    monkeypatch.setattr(sj, "scheduler", None)
    conf["worker_exit"](None, object())
    assert not made                                        # 一般部署：照舊
    monkeypatch.setattr(sj, "_self_restart", True)
    conf["worker_exit"](None, object())
    assert made == [10]


def test_known_lane_is_taken_before_asking_the_database(monkeypatch):
    """一般名額滿了之後，同時最多兩個請求去查資料庫確認資格；資料庫慢的時候也不會占滿全站執行緒。"""
    import members
    import security_block
    from app import app
    busy, known = threading.BoundedSemaphore(1), threading.BoundedSemaphore(1)
    busy.acquire()
    known.acquire()
    monkeypatch.setattr(members, "_ask_new", busy)
    monkeypatch.setattr(members, "_ask_known", known)
    monkeypatch.setattr(security_block, "owner_net", lambda ip: pytest.fail("沒有名額就不該再查"))
    with app.test_request_context("/"):
        assert members._login_slot() is None
    known.release()
    monkeypatch.setattr(security_block, "owner_net", lambda ip: False)
    with app.test_request_context("/", headers={"X-Forwarded-For": "203.0.113.77"}):
        assert members._login_slot() is None and known.acquire(blocking=False)          # 資格不符：名額有還回去


def test_learned_day_is_saved_later_when_saving_fails(monkeypatch):
    wrote = {}
    rows = [["2026-12-30", 1000, 990, 995, 1]]
    monkeypatch.setattr(planner, "_learn_mem", {"loaded": True, "v": {"margin": rows}, "open": {}, "owed": True})
    monkeypatch.setattr(planner, "_trading", lambda now: False)

    def boom(k):
        raise RuntimeError("db")
    monkeypatch.setattr(planner, "_read", boom)
    planner.learn_from_freshness({"items": []}, datetime(2026, 12, 31, 20, 0))
    assert planner._learn_mem["owed"] is True
    monkeypatch.setattr(planner, "_read", lambda k: (True, {}))
    monkeypatch.setattr(store, "set_meta", lambda k, v: wrote.update({k: v}) or True)
    planner.learn_from_freshness({"items": []}, datetime(2026, 12, 31, 20, 5))
    assert wrote["crawler_learn"]["margin"] == rows and planner._learn_mem["owed"] is False
