"""12/31 可支配金額：股數依金額換算、任何順序都不會超過、執行和指令逐項一致、兩段式確認。"""
import random
import threading
import time

import pytest

import broker_sim as bs
import desk_funds as df
import order_desk as od
import trading_auth as ta
from tests.test_order_desk_1231 import LIM, S, _at, _buy, _limits, _ok, _ready, _s, _stop, desk, env  # noqa: F401


OFF = {"auto_per_order": 0, "auto_day_amount": 0, "auto_day_count": 0}      # 不開放全自動


# ── 計算 ──

def test_size_never_exceeds_any_cap_over_20000_random_cases():
    rnd = random.Random(20261231)
    for _ in range(20_000):
        code = rnd.choice(["1001", "0050", "00679B"])
        p = df.align(rnd.randint(200, 300_000), code)
        stop = max(1, int(p * rnd.uniform(0.7, 0.99)))
        caps = [(f"c{i}", rnd.randint(-10_000, 30_000_000)) for i in range(4)]
        risk, lot = rnd.randint(100, 3_000_000), rnd.choice(["whole", "odd"])
        z = df.size(code, p, stop, caps, risk, lot)
        if not z["qty"]:
            assert z["why"]
            continue
        q = z["qty"]
        assert z["cost"] == df.cost(q, p) <= min(c for _, c in caps) and z["loss"] <= risk
        assert q % 1000 == 0 or (lot == "odd" and q < 1000)
        up = q + 1000 if q >= 1000 else q + 1                      # 再多一單位就會超過某一項：沒有少算
        if up <= df.MAX_QTY and (q >= 1000 or q < 999):
            assert df.cost(up, p) > min(c for _, c in caps) or df.loss_at(up, p, stop, code) > risk


def test_fee_tax_and_tick():
    assert df.fee(5_000_000, 1000) == 7_200 and df.fee(100_000, 1000) == 2_000 and df.fee(5_000, 1) == 100 and df.fee(0, 0) == 0
    assert df.tax(5_000_000, "1001") == 15_000 and df.tax(5_000_000, "0050") == 5_000
    assert [df.tick(p, "1001") for p in (999, 1000, 4999, 5000, 9999, 10000, 50000, 100000)] == [1, 5, 5, 10, 10, 50, 100, 500]
    assert df.tick(4999, "0050") == 1 and df.tick(5000, "0050") == 5
    assert df.align(5003, "1001") == 5000 and df.align(5003, "1001", True) == 5010


@pytest.mark.parametrize("k,v", [("budget", ""), ("budget", "-1"), ("budget", "1e6"), ("budget", 999), ("max_pos", 0), ("risk", 2_000_000), ("slip", 10), ("lot", ""), ("scope", "x"),
                                 ("codes", ""), ("codes", "100;1"), ("semi_per_order", 300_001), ("semi_day_count", 0), ("auto_day_amount", 1_000_001)])
def test_bad_settings_are_refused_not_guessed(k, v):
    with pytest.raises(ta.Denied):
        df.parse({**LIM, k: v})


# ── 設定：兩段式，存的就是剛才核對的 ──

def test_settings_need_review_then_code_and_save_exactly_what_was_reviewed(desk, monkeypatch):
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), [_s(0)]))
    p = od.preview_limits(LIM)
    assert od.limits() == {} and p["new"]["budget"] == 1_000_000 and p["plan"]["semi"][0]["qty"] > 0 and not od.view()["orders"], "試算不儲存、不建立委託"
    _stop("prepare", od.set_limits, S, LIM, "ok", "")
    _stop("changed", od.set_limits, S, {**LIM, "budget": 2_000_000}, "ok", p["ticket"])
    _stop("late", od.set_limits, S, LIM, "ok", p["ticket"], now=time.time() + 121)
    _stop("bad_code", od.set_limits, S, LIM, "0", p["ticket"])
    out = od.set_limits(S, LIM, "ok", p["ticket"])
    assert {k: v for k, v in out.items() if k != "since"} == p["new"]
    _stop("changed", od.set_limits, S, LIM, "ok", p["ticket"])            # 同一張憑證不能再用


def test_mode_with_zero_amount_cannot_be_turned_on(desk):
    _limits(auto_per_order=0, auto_day_amount=0, auto_day_count=0)
    od.set_mode(S, "semi", "ok")
    _stop("no_limits", od.set_mode, S, "auto", "ok")


def test_order_review_is_void_after_settings_change_or_two_minutes(desk):
    _ready()
    o = _buy()
    t = od.prepare(o["id"], o["mac"])
    assert t["total"] == 5008 and t["left"] == 1_000_000 - 5008
    _stop("late", od.confirm, S, o["id"], o["mac"], "ok", t["ticket"], now=time.time() + 121)
    _limits(risk=10_000)
    _stop("changed", od.confirm, S, o["id"], o["mac"], "ok", t["ticket"])
    o2 = _buy()
    _stop("changed", od.confirm, S, o2["id"], o2["mac"], "ok", od.prepare(o["id"], o["mac"])["ticket"])   # 別筆的憑證不能用
    assert _ok(o)["state"] == "filled"


# ── 永遠不超過可支配金額 ──

def _used_up():
    m = od.money(int(time.time()), od.limits())
    return m["held"] + m["going"] + m["lost"], m["budget"]


def test_budget_holds_over_random_buys_sells_and_failures(desk, monkeypatch):
    monkeypatch.setattr(ta, "audit_verify", lambda cached=False: {"ok": True, "rows": 1})
    rnd = random.Random(7)
    _ready(**OFF, budget=200_000, semi_per_order=60_000, semi_day_amount=200_000, semi_day_count=100, day_loss=200_000, risk=200_000, codes="1001 1002 1003 1004", max_pos=3)
    ok = refused = 0
    for i in range(70):
        code, sell = f"100{rnd.randint(1, 4)}", rnd.random() < .35
        have = od.book()["pos"].get(code, (0, 0))[0]
        q = rnd.choice([rnd.randint(1, 999), 1000]) if not sell else max(1, have if have < 1000 else 1000)
        o = od.propose(code, "sell" if sell else "buy", q, rnd.choice(["30", "35", "48.5"]), scene=rnd.choice(["fill", "fill", "better", "partial", "reject", "lost_after"]))
        try:
            r = _ok(o)
            ok += 1
            if r["state"] == "unknown":
                od.reconcile(r["id"])
        except ta.Denied:
            refused += 1
        a, b = _used_up()
        assert a <= b, (i, a, b)
        assert len(od.money(int(time.time()), od.limits())["codes"]) <= 3
    assert ok > 10 and refused > 5 and od.verify()["ok"] == 1


def test_parallel_confirms_cannot_overspend(desk):
    _ready(**OFF, budget=100_000, semi_per_order=50_000, semi_day_amount=100_000, risk=50_000)
    os_ = [_buy(qty=900, price=50) for _ in range(8)]
    ts = [threading.Thread(target=lambda o=o: _quiet(o)) for o in os_]
    [t.start() for t in ts]; [t.join() for t in ts]
    a, b = _used_up()
    assert a <= b and 1 <= len(bs.orders()) <= 2


def _quiet(o):
    try:
        _ok(o)
    except Exception:
        pass


def test_losses_shrink_what_can_be_used_until_the_owner_sets_a_new_amount(desk):
    _ready(**OFF, budget=100_000, risk=50_000, day_loss=50_000, semi_day_amount=100_000)
    _ok(_buy(qty=1000, price=50)); _ok(od.propose("1001", "sell", 1000, "30"))
    m = od.money(int(time.time()), od.limits())
    assert m["lost"] == (50_072 - (30_000 - 43 - 90)) * 100 and m["left"] == m["budget"] - m["lost"]
    _limits(**OFF, budget=100_000, risk=40_000, day_loss=50_000, semi_day_amount=100_000)
    assert od.money(int(time.time()), od.limits())["lost"] == m["lost"], "只改別的欄位，虧損不會歸零"
    _limits(**OFF, budget=90_000, risk=40_000, day_loss=50_000, semi_per_order=80_000, semi_day_amount=90_000)
    assert od.money(int(time.time()), od.limits())["lost"] == 0


def test_semi_and_auto_have_their_own_amounts(desk):
    _ready("auto", semi_per_order=10_000, semi_day_amount=10_000, auto_per_order=80_000, auto_day_amount=80_000)
    _stop("per_order", _ok, _buy(qty=300, price=50))                      # 全自動開著時，站主自己逐筆確認的仍用半自動的金額
    o = _buy(qty=999, price=50)
    od._move(o["id"], "proposed", "confirmed", int(time.time()))
    assert od._send(o["id"], int(time.time()), auto=True)["state"] == "filled"
    assert od.used(via="auto")["count"] == 1 and od.used(via="semi")["count"] == 0


# ── 搭配量化訊號 ──

def test_plan_total_stays_inside_the_budget_and_says_why(desk, monkeypatch):
    sigs = [_s(i, code=f"20{i:02d}", price=50, stop=46) for i in range(8)]
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), sigs))
    _ready("auto", budget=120_000, max_pos=5, risk=3_000, scope="signals", codes="", auto_per_order=60_000, auto_day_amount=120_000, auto_day_count=20, semi_day_amount=120_000)
    rows = od.view()["plan"]
    assert [bool(r["qty"]) for r in rows] == [True] * 5 + [False] * 3 and sum(r["cost"] for r in rows) <= 120_000
    assert all(r["loss"] <= 3_000 for r in rows) and "最多 5 檔" in rows[-1]["why"]
    r = od.run_signals(_at(8, 42))
    a, b = _used_up()
    assert r["sent"] == 5 and a <= b and [o["qty"] for o in reversed(od.view()["orders"])] == [x["qty"] for x in rows[:5]], "試算多少就下多少"
    assert od.run_signals(_at(8, 58))["made"] == 0


def test_signal_scope(desk, monkeypatch):
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), [_s(0, code="3001")]))
    _ready("semi")
    assert od.run_signals(_at(8, 42))["made"] == 0 and "名單" in od.view()["plan"][0]["why"]
    _limits(scope="signals")
    assert od.run_signals(_at(8, 42))["made"] == 1
    _stop("not_listed", _ok, _buy(code="3001"))                           # 自己打的代號仍要在名單內


def _signal_row(status="active", result="pending", bar=None, close=48.0):
    from state_store import store
    with store._conn() as c:
        c.execute("DELETE FROM signals WHERE id='x0'"); c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")
        c.execute("INSERT INTO signals (id, ticker, code, direction, status, result, generated_at) VALUES ('x0','1001.TW','1001','BUY',?,?,'2026-01-01')", (status, result))
        if bar:
            c.execute("INSERT INTO ohlcv_bars (ticker, tf_key, bar_date, close) VALUES ('1001.TW','daily',?,?)", (bar, close))


def test_closed_signal_becomes_a_sell_with_the_same_shares(desk, monkeypatch):
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), [_s(0)]))
    _ready("auto", auto_day_count=1)
    _signal_row()
    try:
        od.run_signals(_at(8, 42))
        q = od.book()["pos"]["1001"][0]
        assert q == 1000 and od.run_signals(_at(8, 58))["made"] == 0, "訊號還有效就不賣"
        _signal_row("closed", "stop", bar="2020-01-02")
        assert od.run_signals(_at(8, 58))["made"] == 0 and od.book()["pos"], "找不到前一個交易日的收盤就不猜價格"
        _signal_row("closed", "stop", bar=od._prev_tday(_at(8)))
        r = od.run_signals(_at(8, 58))
        o = od.view()["orders"][0]
        assert (r["sell"], r["sent"]) == (1, 1) and (o["side"], o["qty"], o["price"], o["memo"]) == ("sell", q, 46.55, "碰到停損"), "收盤 48 讓 3% 再對齊 0.05"
        assert not od.book()["pos"] and od.run_signals(_at(8, 58))["made"] == 0
    finally:
        from state_store import store
        with store._conn() as c:
            c.execute("DELETE FROM signals WHERE id='x0'"); c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")


def test_revise_makes_a_new_order_and_still_checks_risk(desk):
    _ready(risk=5_000)
    o = od.propose("1001", "buy", 500, 50, "signal", sid="x9", stop_c=4500)
    n = od.revise(S, o["id"], "1000", "50")
    assert od.order(o["id"])["state"] == "declined" and (n["qty"], n["sid"], n["stop_c"], n["src"]) == (1000, "x9", 4500, "signal")
    _stop("risk", _ok, n)
    _stop("state", od.revise, S, o["id"], "1", "50")


# ── 指令和實際執行一致 ──

def test_broker_record_that_differs_stops_everything(desk):
    _ready()
    o = _ok(_buy(qty=100, scene="wrong"))
    assert o["state"] == "unknown" and "股數指令 100、券商 200" in o["note"] and od.halted() and od.mode() == "notify"
    v = od.view()["orders"][0]
    assert v["bad"] and v["echo"]["qty"] == 200 and v["echo"]["same"] is False
    assert od.reconcile(o["id"])["state"] == "unknown" and not od.book()["pos"], "再查一次也不會被當成正常成交"
    _stop("bad_code", od.accept, S, o["id"], "")
    assert od.accept(S, o["id"], "ok")["state"] == "filled" and od.book()["pos"]["1001"][0] == 200
    assert od.verify()["ok"] == 1 and od.halted(), "帳補正後仍是停止，要站主自己解除"
    _stop("state", od.accept, S, o["id"], "ok")


def test_better_fill_is_booked_at_the_real_price(desk):
    _ready()
    o = _ok(_buy(qty=100, price=50, scene="better"))
    assert o["fill_amt"] == 495_000 and od.view()["orders"][0]["avg"] == 49.5 and od.book()["pos"]["1001"] == (100, 495_800)


@pytest.mark.parametrize("sql", ["INSERT INTO trading_sim (req_key, broker_no, status, qty, filled, price_c, at, code, side, amt) VALUES ('other','Z9','filled',10,10,100,1,'1001','buy',1000)",
                                 "UPDATE trading_sim SET filled=50, amt=250000", "DELETE FROM trading_sim"])
def test_daily_check_finds_orders_we_did_not_send_or_wrong_fills(desk, sql):
    _ready()
    _ok(_buy())
    assert od.verify()["ok"] == 1
    ta._exec(sql)
    v = od.verify()
    assert v["ok"] == 0 and v["bad"] and od.halted()
    od.halt(S, False, "ok"); od.set_mode(S, "semi", "ok")
    _stop("verify", od.prepare, *(lambda o: (o["id"], o["mac"]))(_buy()))


def test_no_broker_answer_means_no_orders_this_run(desk, monkeypatch):
    _ready("auto")
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), [_s(0)]))
    monkeypatch.setattr(bs, "orders", lambda: (_ for _ in ()).throw(bs.NoReply()))
    _stop("no_reply", od.run_signals, _at(8, 42))
    assert not od.view()["orders"]


def test_unfilled_rest_is_closed_the_next_day(desk):
    _ready()
    o = _ok(_buy(qty=1000, scene="partial"))
    od.tend()
    assert od.order(o["id"])["state"] == "partial"
    t = int(time.time()) + 86400
    od.tend(t)
    x = od.order(o["id"])
    assert x["state"] == "cancelled" and x["filled"] == 500 and od.money(t, od.limits())["going"] == 0


# ── 送出前最後一刻的重新檢查（交叉審查找到的十種情況）──

def _during_audit(monkeypatch, fn):
    """在「已保留額度、還沒送出」的空檔插入別的動作。"""
    real, hit = ta.audit, []

    def audit(action, *a, **k):
        r = real(action, *a, **k)
        if action == "desk_send" and not hit:
            hit.append(1)
            fn()
        return r
    monkeypatch.setattr(ta, "audit", audit)


@pytest.mark.parametrize("change", [dict(budget=4_000, risk=4_000, day_loss=4_000, semi_per_order=4_000, semi_day_amount=4_000), dict(codes="1002"), dict(risk=19_000)])
def test_settings_changed_after_reserving_stop_the_order(desk, monkeypatch, change):
    _ready(**OFF)
    o = _buy()
    _during_audit(monkeypatch, lambda: _limits(**{**OFF, **change}))
    with pytest.raises(ta.Denied):
        _ok(o)
    assert od.order(o["id"])["state"] == "blocked" and not bs.orders()


def test_lowering_auto_to_semi_stops_the_reserved_auto_order(desk, monkeypatch):
    _ready("auto")
    o = _buy()
    od._move(o["id"], "proposed", "confirmed", int(time.time()))
    _during_audit(monkeypatch, lambda: od.set_mode(S, "semi"))
    _stop("mode", od._send, o["id"], int(time.time()), auto=True)
    assert not bs.orders()


def test_second_order_waits_when_the_first_result_is_unknown(desk, monkeypatch):
    _ready()
    a, b = _buy(scene="lost_after"), _buy()
    t = od.prepare(a["id"], a["mac"])["ticket"]
    _during_audit(monkeypatch, lambda: od.confirm(S, a["id"], a["mac"], "ok", t))
    _stop("unknown_open", _ok, b)
    assert od.order(a["id"])["state"] == "unknown" and len(bs.orders()) == 1


def test_waiting_past_the_deadline_stops_the_order(desk, monkeypatch):
    _ready()
    o, t0, skew = _buy(), time.monotonic(), []
    real = time.monotonic
    monkeypatch.setattr(od.time, "monotonic", lambda: real() + sum(skew))
    _during_audit(monkeypatch, lambda: skew.append(121))
    _stop("late", _ok, o)
    assert not bs.orders()


def test_partial_fill_does_not_add_a_second_minimum_fee(desk):
    _ready(**OFF, budget=10_020, risk=10_020, day_loss=10_020, semi_per_order=10_020, semi_day_amount=10_020)
    _ok(_buy(qty=2000, price=5, scene="partial"))
    a, b = _used_up()
    assert a == b == 1_002_000 and od.used(via="semi")["amount"] == 1_002_000


def test_selling_more_than_held_never_frees_money(desk):
    _ready()
    _ok(_buy(qty=1000, price=50))
    s = od.propose("1001", "sell", 1000, 50)
    _ok(s)
    ta._exec("UPDATE trading_orders SET qty=2000, filled=2000, fill_amt=10000000 WHERE id=?", (s["id"],))
    b, m = od.book(), od.money(int(time.time()), od.limits())
    assert b["short"] == ["1001"] and not b["pos"] and m["held"] == 0 and m["left"] <= m["budget"]
    _stop("short", _ok, _buy(code="1002"))


def test_yesterdays_order_keeps_its_money_until_the_broker_cancels(desk, monkeypatch):
    _ready()
    o = _ok(_buy(qty=1000, scene="partial"))
    t = int(time.time()) + 86400
    real = bs.cancel
    monkeypatch.setattr(bs, "cancel", lambda k: (_ for _ in ()).throw(bs.NoReply()))
    od.tend(t)
    assert od.order(o["id"])["state"] == "partial" and od.money(t, od.limits())["going"] > 0
    monkeypatch.setattr(bs, "cancel", real)
    od.tend(t)
    assert od.order(o["id"])["state"] == "cancelled" and bs.orders()[0]["status"] == "cancelled"


def test_accepted_difference_becomes_the_new_baseline(desk):
    _ready()
    o = _ok(_buy(qty=100, scene="wrong"))
    od.accept(S, o["id"], "ok")
    assert od.verify()["ok"] == 1
    ta._exec("UPDATE trading_sim SET qty=300, filled=300, amt=1500000")
    assert od.verify()["ok"] == 0


def test_status_difference_and_missing_unfilled_order_are_found(desk):
    _ready()
    _ok(_buy(scene="reject"))
    ta._exec("UPDATE trading_sim SET status='accepted'")
    assert od.verify()["ok"] == 0
    ta._exec("UPDATE trading_sim SET status='rejected'")
    assert od.verify()["ok"] == 1
    ta._exec("DELETE FROM trading_sim")
    assert od.verify()["ok"] == 0


def test_failed_check_does_not_reuse_the_last_good_result(desk, monkeypatch):
    _ready()
    _ok(_buy())
    od.verify()
    real = bs.orders
    monkeypatch.setattr(bs, "orders", lambda: (_ for _ in ()).throw(bs.NoReply()))
    _stop("no_reply", od.verify)
    _stop("verify", _ok, _buy())
    monkeypatch.setattr(bs, "orders", real)
    assert od.verify()["ok"] == 1 and not od.halted() and _ok(_buy())["state"] == "filled"


def test_new_day_needs_a_new_check(desk):
    _ready()
    _ok(_buy())
    ta._exec("UPDATE trading_orders SET tday='2020-01-02'")
    v = {**od.verified(), "at": 1577900000}
    od._ctl_write("verify", v, "system")
    o = _buy()
    _stop("verify_old", od.prepare, o["id"], o["mac"])


def test_same_settings_ticket_cannot_be_used_twice_at_once(desk, monkeypatch):
    t = od.preview_limits(LIM)["ticket"]
    real, res = ta.verify_code, []

    def vc(*a, **k):
        if not res:
            res.append(1)
            od.set_limits(S, LIM, "ok", t)
        return real(*a, **k)
    monkeypatch.setattr(ta, "verify_code", vc)
    _stop("changed", od.set_limits, S, LIM, "ok", t)


def test_expired_auto_stays_off_and_clock_going_back_stops_orders(desk, monkeypatch):
    _ready("auto")
    od._lapse(int(time.time()) + od.AUTO_DAYS * 86400 + 1)
    assert od.mode() == "notify"
    od.set_mode(S, "semi", "ok")
    o, real = _buy(), time.time
    monkeypatch.setattr(od.time, "time", lambda: real() - 3600)
    _stop("clock", od.prepare, o["id"], o["mac"], now=int(real()))


def test_revising_is_one_step_and_a_signal_is_bought_once(desk):
    _ready()
    o = od.propose("1001", "buy", 100, 50, "signal", sid="sx", stop_c=4900)
    _stop("bad_tick", od.revise, S, o["id"], "100", "50.03")
    assert od.order(o["id"])["state"] == "proposed", "新的不合格，舊的照留"
    n = od.revise(S, o["id"], "200", "50")
    with ta._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM trading_orders WHERE sid='sx' AND state='proposed'").fetchone()["n"] == 1
    _ok(n)
    _stop("dup_signal", _ok, od.propose("1001", "buy", 100, 50, "signal", sid="sx", stop_c=4900))


def test_budget_cannot_be_lowered_under_a_working_order(desk):
    _ready(**OFF, semi_per_order=60_000)
    o = _ok(_buy(qty=1000, scene="partial"))
    _stop("room", _limits, **OFF, budget=30_000, risk=10_000, semi_per_order=30_000, semi_day_amount=30_000)
    od.cancel(S, o["id"])
    _limits(**OFF, budget=20_000, risk=10_000, semi_per_order=20_000, semi_day_amount=20_000)      # 只剩持股：可以調低，之後停止買進
    assert od.money(int(time.time()), od.limits())["left"] < 0
    with pytest.raises(ta.Denied):
        _ok(_buy(code="1002", qty=100))


def test_late_fill_is_not_sorted_after_the_sale(desk):
    _ready()
    o = _ok(_buy(qty=1000, scene="partial"))
    _ok(od.propose("1001", "sell", 500, 50))
    ta._exec("UPDATE trading_sim SET status='filled', filled=1000, amt=5000000 WHERE req_key=?", (o["req_key"],))
    od.reconcile(o["id"])
    b = od.book()
    assert b["pos"]["1001"][0] == 500 and not b["short"] and od.verify()["ok"] == 1


def test_slow_request_after_we_gave_up_cannot_become_an_order(desk):
    _ready()
    o = _ok(_buy(scene="lost_before"))
    assert od.reconcile(o["id"])["state"] == "blocked"
    with pytest.raises(bs.NoReply):
        bs.submit({**dict(od.order(o["id"])), "scene": "fill"})
    assert not bs.orders() and od.verify()["ok"] == 1


def test_broker_without_void_keeps_it_unknown(desk, monkeypatch):
    _ready()
    o = _ok(_buy(scene="lost_before"))
    monkeypatch.setattr(bs, "void", lambda k: False)
    _stop("no_reply", od.reconcile, o["id"])
    assert od.order(o["id"])["state"] == "unknown" and od.money(int(time.time()), od.limits())["going"] > 0


def test_local_read_failure_during_check_blocks_orders(desk, monkeypatch):
    _ready()
    _ok(_buy())
    real = od._conn
    monkeypatch.setattr(od, "_conn", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(Exception):
        od.verify()
    monkeypatch.setattr(od, "_conn", real)
    with pytest.raises(ta.Denied):
        _ok(_buy())
    assert od.verify()["ok"] == 1 and _ok(_buy())["state"] == "filled"


def test_same_shares_with_another_amount_is_a_difference(desk):
    _ready()
    o = _ok(_buy(qty=1000, price=50, scene="partial"))
    ta._exec("UPDATE trading_orders SET fill_amt=2490000 WHERE id=?", (o["id"],))
    assert od.verify()["ok"] == 0 and od.order(o["id"])["state"] == "unknown" and od.halted()


def test_shares_the_owner_already_sold_are_not_sold_again(desk, monkeypatch):
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), [_s(0)]))
    _ready("auto", auto_day_count=1)
    _signal_row()
    try:
        od.run_signals(_at(8, 42))
        _ok(od.propose("1001", "sell", 1000, 50))
        _ok(_buy(qty=1000, price=50))
        _signal_row("closed", "stop", bar=od._prev_tday(_at(8)))
        assert od.run_signals(_at(8, 58))["sell"] == 0 and od.book()["pos"]["1001"][0] == 1000
    finally:
        from state_store import store
        with store._conn() as c:
            c.execute("DELETE FROM signals WHERE id='x0'"); c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")


def test_bond_etf_sells_without_tax():
    import desk_funds as df
    assert df.tax(3_000_000, "00679B", "2026-12-31") == 0 and df.tax(3_000_000, "00679B") == 0
    assert df.tax(3_000_000, "0050", "2026-12-31") == 3000 and df.tax(3_000_000, "2330", "2026-12-31") == 9000
