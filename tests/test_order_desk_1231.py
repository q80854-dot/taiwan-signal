"""12/31 下單台（模擬券商）：三種模式、上限、全部停止、每筆確認，以及計畫書 T0.5 的故障演練表。"""
import threading
import time

import pytest

import broker_sim as bs
import order_desk as od
import trading_auth as ta
from tests.test_trading_auth_1224 import OWNER_SUB, _client, _enroll, _get, _post, env  # noqa: F401

S = OWNER_SUB
LIM = {"per_order": 100_000, "day_count": 5, "day_amount": 300_000, "day_loss": 5_000, "codes": "1001 1002"}


@pytest.fixture()
def desk(env, monkeypatch):      # noqa: F811
    od._ready["ok"] = False
    assert od.ensure()
    with ta._store()._conn() as c:
        for t in ("trading_orders", "trading_ctl", "trading_sim"):
            c.execute(f"DELETE FROM {t}")
    od._ready["ok"] = False
    assert od.ensure()
    monkeypatch.setattr(ta, "verify_code", _codes := _Codes())
    yield _codes
    od._ready["ok"] = False


class _Codes:
    """動態密碼替身：'ok' 才算對，並記下用在哪裡（真的驗證由 test_trading_auth_1224 和下面的端點測試負責）。"""
    def __init__(self):
        self.used = []

    def __call__(self, sub, code, purpose="unlock", now=None):
        if code != "ok":
            raise ta.Denied("bad_code", "驗證碼不正確。", 401)
        self.used.append(purpose)
        return 1


def _ready(m="semi"):
    od.set_limits(S, LIM, "ok")
    od.set_mode(S, m, "ok")


def _stop(code, fn, *a, **k):
    with pytest.raises(ta.Denied) as e:
        fn(*a, **k)
    assert e.value.code == code, (e.value.code, e.value.msg)


def _buy(qty=100, price=50, code="1001", **k):
    return od.propose(code, "buy", qty, price, **k)


def _ok(o):
    return od.confirm(S, o["id"], o["mac"], "ok")


# ── 模式 ──

def test_default_is_notify_and_nothing_can_be_sent(desk):
    assert od.mode() == "notify" and od.limits() == {}
    _stop("mode", _ok, _buy())
    assert od.view()["real"] is False


def test_raising_needs_code_and_limits_lowering_does_not(desk):
    _stop("no_limits", od.set_mode, S, "semi", "ok")
    od.set_limits(S, LIM, "ok")
    _stop("bad_code", od.set_mode, S, "semi", "000000")
    od.set_mode(S, "semi", "ok")
    _stop("bad_code", od.set_mode, S, "auto", "")
    od.set_mode(S, "auto", "ok")
    n = len(desk.used)
    od.set_mode(S, "semi")
    od.set_mode(S, "notify")
    assert od.mode() == "notify" and len(desk.used) == n


def test_auto_permission_expires_back_to_notify(desk):
    _ready("auto")
    assert od.mode() == "auto" and od.mode(time.time() + od.AUTO_DAYS * 86400 + 1) == "notify"


def test_db_writer_cannot_raise_mode_or_replay_old_settings(desk):
    _ready("semi")
    old = ta._one("SELECT * FROM trading_ctl WHERE k='mode'")
    od.set_mode(S, "notify")
    ta._exec("UPDATE trading_ctl SET ver=?, body=?, mac=? WHERE k='mode'", (old["ver"], old["body"], old["mac"]))   # 整列換回舊的
    _stop("ctl_broken", od.mode)
    assert od.view()["mode"] == "notify" and od.view()["problem"]
    ta._exec("DELETE FROM trading_ctl WHERE k='mode'")
    _stop("ctl_broken", od.mode)
    od.set_mode(S, "notify")                        # 站主重設一次就恢復
    assert od.mode() == "notify"


# ── 半自動 ──

def test_semi_every_order_needs_its_own_code_and_exact_content(desk):
    _ready()
    o = _buy()
    _stop("bad_code", od.confirm, S, o["id"], o["mac"], "")
    _stop("changed", od.confirm, S, o["id"], "x" * 64, "ok")
    assert _ok(o)["state"] == "filled" and desk.used[-1] == "desk_order"
    _stop("state", _ok, o)                          # 同一筆不能再確認一次


def test_changed_content_voids_the_order(desk):
    _ready()
    o = _buy()
    ta._exec("UPDATE trading_orders SET qty=900 WHERE id=?", (o["id"],))
    _stop("tampered", _ok, o)
    assert bs.query(o["req_key"]) is None


def test_expired_suggestion_is_not_sent(desk):
    _ready()
    o = _buy()
    _stop("expired", od.confirm, S, o["id"], o["mac"], "ok", now=time.time() + od.MANUAL_TTL)
    assert od.expire(time.time() + od.MANUAL_TTL) == 1 and od.order(o["id"])["state"] == "expired"


def test_limits(desk):
    _ready()
    _stop("not_listed", _ok, _buy(code="1003"))
    _stop("per_order", _ok, _buy(qty=2001, price=50))
    for _ in range(3):
        assert _ok(_buy(qty=1900, price=50))["state"] == "filled"
    _stop("day_amount", _ok, _buy(qty=1900, price=50))
    _ok(_buy()); _ok(_buy())
    _stop("day_count", _ok, _buy())


def test_cannot_sell_more_than_held_and_loss_limit(desk):
    _ready()
    _ok(_buy(qty=1000, price=50))
    _stop("no_stock", _ok, od.propose("1001", "sell", 1001, 50))
    assert _ok(od.propose("1001", "sell", 1000, "44.99"))["state"] == "filled"
    assert od.book()["day_pnl"] == -501_000
    _stop("day_loss", _ok, _buy())


@pytest.mark.parametrize("bad", [dict(qty=0), dict(qty="1e3"), dict(price="abc"), dict(price="10.001"), dict(price="NaN"), dict(price=-1),
                                 dict(code="1001;"), dict(scene="x")])
def test_bad_input(desk, bad):
    with pytest.raises(ta.Denied):
        _buy(**bad)


# ── 全部停止 ──

def test_halt_needs_no_code_voids_waiting_orders_and_resume_needs_code(desk):
    _ready()
    o = _buy()
    assert od.halt(S, True) == 1
    assert od.mode() == "notify" and od.halted() and od.order(o["id"])["state"] == "declined"
    _stop("halted", od.set_mode, S, "semi", "ok")
    _stop("bad_code", od.halt, S, False, "")
    od.halt(S, False, "ok")
    assert not od.halted() and od.mode() == "notify"


# ── 故障演練（計畫書 T0.5 表）──

def test_same_order_100_times_sends_once(desk):
    _ready("auto")
    o = _buy(req_key="k1")
    assert all(_buy(req_key="k1")["id"] == o["id"] for _ in range(100))
    _ok(o)
    for _ in range(100):
        with pytest.raises(ta.Denied):
            _ok(o)
    assert ta._one("SELECT COUNT(*) AS n FROM trading_sim")["n"] == 1


def test_12_threads_never_exceed_limits(desk):
    _ready()
    os_ = [_buy(qty=1900, price=50) for _ in range(12)]
    out = []

    def go(o):
        try:
            out.append(_ok(o)["state"])
        except ta.Denied as e:
            out.append(e.code)
        except Exception as e:                    # 測試資料庫忙碌：沒送出就是安全的
            out.append(type(e).__name__)
    ts = [threading.Thread(target=go, args=(o,)) for o in os_]
    [t.start() for t in ts]; [t.join() for t in ts]
    n = ta._one("SELECT COUNT(*) AS n FROM trading_sim")["n"]
    assert 1 <= n <= 3 and out.count("filled") == n and od.used()["amount"] <= LIM["day_amount"] * 100


@pytest.mark.parametrize("scene,after", [("lost_after", "filled"), ("lost_before", "blocked")])
def test_no_reply_is_unknown_never_resent_and_blocks_new_orders(desk, scene, after):
    _ready()
    o = _ok(_buy(scene=scene))
    assert o["state"] == "unknown"
    _stop("unknown_open", _ok, _buy())
    assert od.used()["count"] == 1, "不明的那一筆照全額占用額度"
    assert od.reconcile(o["id"])["state"] == after
    assert _ok(_buy())["state"] == "filled"


def test_crash_while_sending_only_reconciles(desk, monkeypatch):
    """送出後程式當掉：重啟後狀態是「送出中」，只能向券商查，不會再送一次。"""
    _ready()
    o = _buy()
    real = bs.submit

    def boom(x):
        real(x)
        raise SystemExit
    monkeypatch.setattr(bs, "submit", boom)
    with pytest.raises(SystemExit):
        _ok(o)
    monkeypatch.setattr(bs, "submit", lambda x: pytest.fail("不可重送"))
    assert od.order(o["id"])["state"] == "sending"
    _stop("busy", od.reconcile, o["id"])
    _stop("state", _ok, o)
    assert od.reconcile(o["id"], now=time.time() + od.STUCK + 1)["state"] == "filled"


def test_repeated_reports_count_once_and_cancel_releases_the_rest(desk):
    _ready()
    o = _ok(_buy(qty=1000, price=50, scene="partial"))
    assert o["state"] == "partial" and o["filled"] == 500 and od.used()["amount"] == 5_000_000
    for _ in range(5):
        od.reconcile(o["id"])
    assert od.book()["pos"]["1001"][0] == 500
    assert od.cancel(S, o["id"])["state"] == "cancelled" and od.used()["amount"] == 2_500_000


def test_broken_audit_or_database_stops_new_orders(desk, monkeypatch):
    _ready()
    o = _buy()
    monkeypatch.setattr(ta, "audit_verify", lambda cached=False: {"ok": False})
    _stop("audit_broken", _ok, o)
    monkeypatch.undo()


def test_audit_write_failure_sends_nothing(desk, monkeypatch):
    _ready()
    o = _buy()
    real = ta.audit
    monkeypatch.setattr(ta, "audit", lambda a, *x, **k: False if a == "desk_send" else real(a, *x, **k))
    _stop("audit_failed", _ok, o)
    assert bs.query(o["req_key"]) is None and od.order(o["id"])["state"] == "blocked"


def test_unreadable_halt_state_counts_as_halted(desk, monkeypatch):
    _ready()
    o = _buy()
    monkeypatch.setattr(od, "_ctl_read", lambda k: (_ for _ in ()).throw(RuntimeError("db")))
    assert od.halted() is True
    with pytest.raises(Exception):
        _ok(o)
    assert bs.query(o["req_key"]) is None


# ── 排程：正式訊號 ──

def _sig(monkeypatch, n=2):
    monkeypatch.setattr(od, "_signal_orders", lambda now: [{"id": f"x{i}", "code": "1001", "qty": 100, "price": 50.0} for i in range(n)])


def _nine():
    import datetime as dt
    return int(dt.datetime.now(ta._TPE).replace(hour=8, minute=40, second=0).timestamp())


def test_signals_follow_the_mode(desk, monkeypatch):
    _sig(monkeypatch)
    assert od.run_signals(_nine())["made"] == 0 and not od.view()["orders"], "只提醒：什麼都不建"
    _ready("semi")
    assert od.run_signals(_nine())["made"] == 2 and ta._one("SELECT COUNT(*) AS n FROM trading_sim")["n"] == 0
    od.set_mode(S, "auto", "ok")
    r = od.run_signals(_nine())
    assert r["sent"] == 2 and od.run_signals(_nine())["sent"] == 0, "同一個訊號只處理一次"


def test_auto_stops_at_first_unknown(desk, monkeypatch):
    _sig(monkeypatch, 3)
    _ready("auto")
    monkeypatch.setattr(bs, "submit", lambda o: (_ for _ in ()).throw(bs.NoReply()))
    r = od.run_signals(_nine())
    assert r["sent"] == 1 and r["stopped"] == 2 and od.order(ta._one("SELECT id FROM trading_orders WHERE state='unknown'")["id"])


def test_signal_filter_reads_only_todays_final_buys(desk, monkeypatch):
    from state_store import store
    t = od._today()
    base = {"id": "a", "ticker": "1001.TW", "direction": "BUY", "status": "active", "target_session": t, "suggested_shares": 100, "entry_price": 50.0}
    rows = [base, dict(base, id="b", target_session="2020-01-02"), dict(base, id="c", status="closed"), dict(base, id="d", direction="SELL"),
            dict(base, id="e", suggested_shares=None)]
    monkeypatch.setattr(store, "get_recent_signals", lambda **k: rows)
    assert [x["id"] for x in od._signal_orders(time.time())] == ["a"]


# ── 端點：真的動態密碼、解鎖、只有站主 ──

def test_endpoints_end_to_end(env):      # noqa: F811
    with ta._store()._conn() as c:
        c.executescript(od._DDL + bs._DDL)
        for t in ("trading_orders", "trading_ctl", "trading_sim"):
            c.execute(f"DELETE FROM {t}")
    od._ready["ok"] = False
    c = _client()
    seed, _ = _enroll(c)
    k, now = ta._seed_bytes(seed), int(time.time() // 30)
    assert _get(c, "/api/trading/desk").status_code == 401
    assert _post(c, "/api/trading/desk/propose", {}).status_code == 401
    assert _post(c, "/api/trading/desk/halt").status_code == 200, "還沒解鎖也能全部停止"
    ta._exec("UPDATE trading_mfa SET last_step=0")
    assert _post(c, "/api/trading/unlock", {"code": ta.hotp(k, now)}).status_code == 200
    v = _get(c, "/api/trading/desk")
    assert v.status_code == 200 and v.get_json()["halted"] is True and v.headers["Cache-Control"] == "no-store"
    assert _post(c, "/api/trading/desk/resume", {"code": ta.hotp(k, now)}).status_code == 401, "解鎖用過的那一組不能再用"
    assert _post(c, "/api/trading/desk/nothing").status_code == 404
    assert _post(c, "/api/trading/desk/halt", headers={}).status_code == 403, "別的網站送來的不收"
    m = _client(sub="222222222222222222222", email="member@example.com", admin=False)
    assert _get(m, "/api/trading/desk").status_code in (401, 403, 404)
    assert _post(m, "/api/trading/desk/halt").status_code in (401, 403, 404)


def test_no_path_to_a_real_broker():
    """公開的網站程式不得持有實盤下單憑證，也不得能連到真的券商。"""
    import re
    src = open(od.__file__, encoding="utf-8").read() + open(bs.__file__, encoding="utf-8").read()
    assert not re.search(r"^\s*(import|from)\s+(requests|httpx|socket|urllib|shioaji|fubon)", src, re.M | re.I)


def test_page_hides_what_should_be_hidden_and_has_no_inline_html():
    import os
    t = open(os.path.join(os.path.dirname(od.__file__), "templates", "trading.html"), encoding="utf-8").read()
    assert "[hidden]{display:none!important}" in t, "section／label 設了 display:grid 會蓋掉 hidden"
    assert "innerHTML" not in t and "onclick" not in t and "模擬券商" in t


def test_job_does_nothing_when_disabled(env, monkeypatch):      # noqa: F811
    import scheduled_jobs as sj
    monkeypatch.setenv("TRADING_ENABLED", "0")
    monkeypatch.setattr(od, "run_signals", lambda *a: pytest.fail("沒開就不該執行"))
    assert sj.job_order_desk() is None


# ── 12/31 外部審查找到的情境 ──

def test_halt_between_reserve_and_send_wins(desk, monkeypatch):
    """額度保留好、還沒送出的那一刻按下全部停止：不能送出。"""
    _ready()
    o = _buy()
    real = ta.audit

    def audit(a, *x, **k):
        r = real(a, *x, **k)
        if a == "desk_send":
            od.halt(S, True)
        return r
    monkeypatch.setattr(ta, "audit", audit)
    _stop("halted", _ok, o)
    assert bs.query(o["req_key"]) is None and od.order(o["id"])["state"] == "declined" and od.used()["count"] == 0


def test_reconcile_cannot_run_while_we_are_still_waiting(desk, monkeypatch):
    _ready()
    o, real, got = _buy(), bs.submit, []

    def slow(x):
        try:
            od.reconcile(o["id"], now=time.time() + 9999)
        except ta.Denied as e:
            got.append(e.code)
        return real(x)
    monkeypatch.setattr(bs, "submit", slow)
    assert _ok(o)["state"] == "filled" and got == ["busy"]


def test_late_report_is_not_lost(desk):
    """判定券商沒收到之後，券商才回報成交：要補進帳，額度也要算回來。"""
    _ready()
    o = _ok(_buy(scene="lost_before"))
    assert od.reconcile(o["id"])["state"] == "blocked" and od.used()["count"] == 0
    assert od._apply(o["id"], {"no": "X1", "status": "filled", "filled": 100}, int(time.time()))["state"] == "filled"
    assert od.used()["count"] == 1 and od.book()["pos"]["1001"][0] == 100


def test_crash_after_reserving_frees_the_quota(desk, monkeypatch):
    _ready()
    o, real = _buy(), ta.audit

    def boom(a, *x, **k):
        if a == "desk_send":
            raise SystemExit
        return real(a, *x, **k)
    monkeypatch.setattr(ta, "audit", boom)
    with pytest.raises(SystemExit):
        _ok(o)
    assert od.order(o["id"])["state"] == "reserved" and od.used()["count"] == 1
    od.expire(time.time() + od.STUCK + 1)
    assert od.order(o["id"])["state"] == "blocked" and od.used()["count"] == 0


def test_auto_cannot_be_extended_without_a_code(desk):
    _ready("auto")
    _stop("bad_code", od.set_mode, S, "auto", "")


def test_cost_is_rounded_once(desk):
    _ready()
    _ok(_buy(qty=1, price="0.01")); _ok(_buy(qty=1, price="0.02"))
    _ok(od.propose("1001", "sell", 1, "0.03"))
    b = od.book()
    assert b["day_pnl"] == b["pos"]["1001"][1], "總成本 3 分、賣得 3 分：損益要等於剩下那股的成本，兩邊用同一個取整"
