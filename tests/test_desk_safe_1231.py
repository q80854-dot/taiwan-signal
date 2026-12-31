"""12/31 下單台：三種方式各自的安全設定、站主通知（Telegram → Gmail）、手續費設定、試算和實際送出一致。"""
import threading
import time

import pytest

import desk_funds as df
import order_desk as od
import trading_alert as al
import trading_auth as ta
from tests.test_order_desk_1231 import LIM, S, _at, _buy, _limits, _ok, _ready, _stop, desk, env  # noqa: F401
from tests.test_trading_auth_1224 import _client, _enroll, _post


def _raw(**k):
    return {**{f"{m}_{a}": v for m, x in od.safe().items() for a, v in x.items()}, **k}


# ── 安全設定 ──

def test_each_mode_has_its_own_settings_and_every_change_needs_a_code(desk):
    _stop("bad_code", od.set_safe, S, _raw(semi_ticket="60"), "000000")
    assert od.safe()["semi"]["ticket"] == 120
    od.set_safe(S, _raw(semi_ticket="60"), "ok")
    v = od.safe()
    assert v["semi"]["ticket"] == 60 and v["auto"]["days"] == 7 and v["notify"]["detail"] == "full"
    _stop("same", od.set_safe, S, _raw(), "ok")
    for k, bad in (("semi_ticket", "600"), ("auto_days", "30"), ("semi_wrong", "0"), ("auto_from", ""), ("semi_from", "9:00"), ("notify_route", "none")):
        _stop("bad_safe", od.set_safe, S, _raw(**{k: bad}), "ok")


def test_changed_by_the_database_stops_everything(desk):
    od.set_safe(S, _raw(auto_bad="1"), "ok")
    _ready()
    ta._exec("UPDATE trading_ctl SET body=? WHERE k='safe'", ('{"semi":{"ticket":9999}}',))
    _stop("ctl_broken", _ok, _buy())
    assert od.view()["problem"]
    od.set_mode(S, "notify")                       # 站主自己走得出來：不用碰資料庫，也不會卡在「和目前相同」
    od.set_safe(S, {f"{m}_{a}": v for m, x in od.ds.DEFAULT.items() for a, v in x.items()}, "ok")
    assert not od.view()["problem"] and od.set_mode(S, "semi", "ok") == "semi"


def test_hours_apply_to_each_mode_separately(desk):
    od.set_safe(S, _raw(semi_from="09:00", semi_to="13:25"), "ok")
    _ready()
    o = _buy(now=_at(8))
    _stop("hours", od.prepare, o["id"], o["mac"], _at(8))
    o = _buy(now=_at(10))
    assert od.prepare(o["id"], o["mac"], _at(10))["ttl"] == 120


def test_big_order_needs_two_different_codes(desk):
    od.set_safe(S, _raw(semi_big="4000"), "ok")
    _ready()
    small, big = _buy(10), _buy(100)
    assert _ok(small)["state"] == "filled"
    j = od.prepare(big["id"], big["mac"])
    assert j["twice"] and j["ttl"] >= 90
    n = len(desk.used)
    assert od.confirm(S, big["id"], big["mac"], "ok", j["ticket"]) == {"again": True}
    assert od.order(big["id"])["state"] == "proposed"
    assert od.confirm(S, big["id"], big["mac"], "ok", j["ticket"])["state"] == "filled" and len(desk.used) == n + 2


def test_first_code_does_not_carry_over_to_another_order_or_ticket(desk):
    od.set_safe(S, _raw(semi_big="1000"), "ok")
    _ready()
    a, b = _buy(100), _buy(100, code="1002")
    ja, jb = od.prepare(a["id"], a["mac"]), od.prepare(b["id"], b["mac"])
    assert od.confirm(S, a["id"], a["mac"], "ok", ja["ticket"])["again"]
    assert od.confirm(S, b["id"], b["mac"], "ok", jb["ticket"])["again"]
    assert od.confirm(S, a["id"], a["mac"], "ok", ja["ticket"])["again"]


def test_wrong_codes_drop_back_to_notify(desk):
    od.set_safe(S, _raw(semi_wrong="2"), "ok")
    _ready()
    o = _buy()
    t = od.prepare(o["id"], o["mac"])["ticket"]
    _stop("bad_code", od.confirm, S, o["id"], o["mac"], "1", t)
    assert od.mode() == "semi"
    _stop("bad_code", od.confirm, S, o["id"], o["mac"], "2", t)
    assert od.mode() == "notify"


def test_auto_needs_two_codes_and_lasts_the_chosen_days(desk):
    od.set_safe(S, _raw(auto_twice="1", auto_days="2"), "ok")
    _limits()
    t = int(time.time())
    assert od.set_mode(S, "auto", "ok", t) == "again" and od.mode() == "notify"
    assert od.set_mode(S, "auto", "ok", t + 40) == "auto"
    assert od.mode(t + 40 + 2 * 86400 - 1) == "auto" and od.mode(t + 40 + 2 * 86400) == "notify"
    od.set_mode(S, "notify")
    assert od.set_mode(S, "auto", "ok", t) == "again"
    _stop("late", od.set_mode, S, "auto", "ok", t + 200)


def _auto_send(code="1001", scene="fill"):
    o = _buy(code=code, scene=scene)
    assert od._move(o["id"], "proposed", "confirmed", int(time.time()))
    return od._send(o["id"], int(time.time()), auto=True)


def test_auto_stops_after_bad_results_until_reopened(desk):
    _ready("auto")
    for _ in range(2):
        assert _auto_send(scene="reject")["state"] == "rejected"
    _stop("bad_run", _auto_send)
    ta._exec("UPDATE trading_orders SET created_at=created_at-5")
    od.set_mode(S, "auto", "ok")
    assert _auto_send()["state"] == "filled"


def test_auto_pauses_after_an_upgrade_until_reopened(desk, monkeypatch):
    """系統升級到新版本：全自動先停、畫面寫出原因，站主重新開啟才繼續；半自動每筆本來就要本人輸入，不受影響。"""
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    _ready("auto")
    assert _auto_send()["state"] == "filled" and od.view()["paused"] == ""
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    _stop("release", _auto_send)
    assert "升級" in od.view()["paused"]
    od.set_mode(S, "auto", "ok")
    assert od.view()["paused"] == "" and _auto_send()["state"] == "filled"


def test_auto_pauses_when_the_owner_cannot_be_told(desk, monkeypatch):
    od.set_safe(S, _raw(auto_alert="1"), "ok")
    _ready("auto")
    monkeypatch.setattr(al, "ready", lambda: {"tg": False, "mail": False, "push": True})
    _stop("no_alert", _auto_send)
    monkeypatch.setattr(al, "ready", lambda: {"tg": True, "mail": False, "push": False})
    ta._exec("UPDATE trading_alerts SET sent_ms=1")
    assert _auto_send()["state"] == "filled"
    ta._exec("UPDATE trading_alerts SET sent_ms=NULL, made=made-70000")
    _stop("no_alert", _auto_send)
    od.set_mode(S, "semi")
    assert _ok(_buy())["state"] == "filled"            # 半自動是站主自己在按，不受這項影響


def test_wrong_code_does_not_break_the_settings(env, monkeypatch):      # noqa: F811
    """真的驗證碼：改設定時輸錯，之後仍能照常使用（以前會被當成設定遭竄改）。"""
    monkeypatch.setattr(al, "kick", lambda: None)
    od._ready["ok"] = False
    c = _client()
    _enroll(c)
    assert od.ensure()
    ta._exec("DELETE FROM trading_ctl WHERE k<>'gate'")
    raw = LIM
    t = od.preview_limits(raw)["ticket"]
    for fn, a in ((od.set_limits, (S, raw, "000000", t)), (od.set_safe, (S, _raw(auto_days="3"), "000000"))):
        with pytest.raises(ta.Denied) as e:
            fn(*a)
        assert e.value.code == "bad_code"
    assert od.limits() == {} and od.safe()["auto"]["days"] == 7 and od.mode() == "notify"
    od._ready["ok"] = False


# ── 通知 ──

def _pipe(monkeypatch, tg="ok", mail="ok", push="off", slow=0.0):
    log = []

    def one(k, r, wait=0.0):
        def run(title, body):
            if wait:
                time.sleep(wait)
            log.append(k)
            return r() if callable(r) else r
        return run
    monkeypatch.setattr(al, "_tg", one("tg", tg, slow))
    monkeypatch.setattr(al, "_mail", one("mail", mail))
    monkeypatch.setattr(al, "_push", one("push", push))
    return log


def _put(key="k", major=False):
    with ta._store()._conn() as c:
        al.put(c, key, "標題", "內容", major)


def test_every_result_is_told_once_with_the_real_numbers(desk):
    _ready()
    o = _ok(_buy(1000, 50, scene="partial"))
    assert o["state"] == "partial"
    od._apply(o["id"], {**od.broker_sim.query(o["req_key"])}, int(time.time()))          # 同一份回報再來一次
    a = [r for r in al.recent() if r["title"].startswith("部分成交")]
    assert len(a) == 1 and "成交 500 股，均價 50.00 元" in a[0]["body"] and "還有 500 股沒有成交" in a[0]["body"] and "模擬券商" in a[0]["body"]
    od.cancel(S, o["id"])
    assert any(r["title"].startswith("已撤單") for r in al.recent())
    r = _ok(_buy(scene="reject"))
    assert r["state"] == "rejected" and any(x["title"].startswith("券商退回") for x in al.recent())
    u = _ok(_buy(scene="lost_before"))
    m = [x for x in al.recent() if x["title"].startswith("沒有收到券商回覆")]
    assert u["state"] == "unknown" and len(m) == 1 and m[0]["major"]


def test_auto_goes_to_both_and_semi_uses_failover(desk):
    _ready("auto")
    _auto_send()
    assert [r["major"] for r in al.recent() if r["title"].startswith("全部成交")] == [True]
    od.set_mode(S, "semi")
    _ok(_buy())
    assert sorted(r["major"] for r in al.recent() if r["title"].startswith("全部成交")) == [False, True]


def test_telegram_ok_means_no_mail_and_failure_moves_to_mail(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    log = _pipe(monkeypatch)
    _put("a")
    assert al.flush() == 1 and log == ["tg"]
    log = _pipe(monkeypatch, tg="fail")
    _put("b")
    al.flush()
    r = al.recent()[0]
    assert log == ["tg", "mail"] and r["done"] == 1 and r["ch"]["mail"] == "ok" and r["ms"] is not None


def test_slow_telegram_does_not_hold_up_the_mail(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    monkeypatch.setattr(al, "HEDGE", 0.05)
    log = _pipe(monkeypatch, slow=0.6)
    _put("a")
    al.flush()
    assert log == ["mail", "tg"] and al.recent()[0]["done"] == 1


def test_major_goes_to_both_and_retries_only_the_missing_one(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    log = _pipe(monkeypatch, mail="fail")
    _put("a", major=True)
    al.flush()
    assert sorted(log) == ["mail", "tg"] and al.recent()[0]["done"] == 0
    assert al.flush() == 0                                   # 還沒到下次重送的時間
    ta._exec("UPDATE trading_alerts SET next_at=0")
    log = _pipe(monkeypatch)
    al.flush()
    assert log == ["mail"] and al.recent()[0]["done"] == 1


def test_all_channels_down_then_recovers_after_restart(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    log = _pipe(monkeypatch, tg="fail", mail="fail", push="fail")
    _put("a")
    al.flush()
    assert log == ["tg", "mail", "push"] and al.waiting() == 1 and al.recent()[0]["done"] == 0
    al._ready["ok"] = False                                    # 程式重啟
    ta._exec("UPDATE trading_alerts SET next_at=0")
    _pipe(monkeypatch)
    assert al.flush() == 1 and al.waiting() == 0


def test_two_workers_never_send_the_same_alert_twice(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    log = _pipe(monkeypatch, slow=0.05)
    for i in range(4):
        _put(f"a{i}")
    ts = [threading.Thread(target=al.flush) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert log.count("tg") == 4


def test_alert_is_saved_with_the_state_or_not_at_all(desk, monkeypatch):
    _ready()
    o = _buy()
    monkeypatch.setattr(al, "put", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        _ok(o)
    assert od.order(o["id"])["state"] == "sending"               # 狀態和通知一起寫；寫不進去就等對帳，不會悄悄變成交


def test_alerts_never_enter_the_site_notice_board(desk, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "add_event", lambda *a, **k: pytest.fail("不可寫入網站通知中心"))
    _pipe(monkeypatch)
    _ready()
    _ok(_buy())
    al.flush()


def test_resend_job_is_quiet_when_the_desk_is_off(desk, monkeypatch):
    import scheduled_jobs as sj
    ta._exec("DELETE FROM trading_alerts")
    log = _pipe(monkeypatch)
    _put("a")
    monkeypatch.setattr(ta, "enabled", lambda: False)
    assert sj.job_desk_alerts() is None and log == []
    monkeypatch.setattr(ta, "enabled", lambda: True)
    assert sj.job_desk_alerts() == 1 and log == ["tg"]


# ── 手續費 ──

def test_fee_plan_from_the_owner(desk):
    v = df.parse({**LIM, "fee_disc": "2.8", "fee_min": "1", "fee_odd": "1"})
    fp = df.plan_of(v)
    assert df.fee(10_000_000, 1000, fp) == 4_000                     # 100,000 × 0.1425% × 0.28 = 39.9 → 40 元
    assert df.fee(100_000, 1000, fp) == 100
    assert df.plan_of(df.parse({**LIM, "fee_disc": "2.8", "fee_back": "later"}))[0] == 1000      # 月底才退：當下照全額準備
    assert df.plan_of(df.parse(LIM)) == df.STD
    for bad in ("0", "11", "abc", "2.888"):
        with pytest.raises(ta.Denied):
            df.parse({**LIM, "fee_disc": bad})


def test_break_even_is_the_first_price_that_does_not_lose(desk):
    for fp in (df.STD, (280, 1, 1)):
        for q, pc, code in ((1000, 5000, "1001"), (37, 61_800, "1001"), (1000, 2_345, "00878"), (3000, 98_900, "2330")):
            c = df.cost(q, pc, fp)
            p = df.reach(q, c, 0, code, fp)
            assert df.net(q, p, code, fp) >= c > df.net(q, p - df.tick(p - 1, code), code, fp)


def test_price_band_uses_exchange_ticks():
    assert df.band(10_000, "1001") == (11_000, 9_000)
    assert df.band(4_995, "1001") == (5_490, 4_500)
    assert df.band(10_000, "00878") is None


def test_paid_fee_is_kept_when_the_plan_changes(desk):
    _ready()
    _ok(_buy(1000, 50))
    c = od.book()["pos"]["1001"]
    assert c == (1000, 5_000_000 + 7_200)
    _limits({**LIM, "fee_disc": "2.8"})
    assert od.book()["pos"]["1001"] == c


def test_trial_matches_what_is_sent(desk):
    _ready()
    t = od.trial("1001", "buy", "1000", "50", stop="49.5")
    o = _buy(1000, 50)
    j = od.prepare(o["id"], o["mac"])
    assert t["why"] == "" and t["max"] == 1000 and all(t["bill"][k] == j[k] for k in ("amount", "fee", "total", "even", "left"))
    assert od.trial("1001", "buy", "1000", "50.02")["why"].startswith("這個價位的升降單位")
    assert od.trial("1001", "buy", "2000", "60", stop="59")["why"] == "超過單筆金額上限。"
    _ok(o)
    s = od.trial("1001", "sell", "1000", "55")
    assert s["have"] == 1000 and s["bill"]["pnl"] == s["bill"]["total"] - 50_072
    v = od.view()
    assert v["pos"][0]["even"] == j["even"] and v["due"][0]["amt"] == -50_072 and v["sum"]["fee"] == 72


def test_no_stop_means_the_whole_amount_is_at_risk(desk):
    _ready()
    _stop("risk", _ok, _buy(1000, 50, stop_c=0))
    assert _ok(_buy(100, 50, stop_c=0))["state"] == "filled"         # 整筆 5,007 元都在上限內，可以
    _stop("bad_stop", _ok, _buy(100, 50, stop_c=5000))
    assert "沒有填停損價" in od.trial("1001", "buy", "1000", "50")["why"]


def test_whole_lot_setting_also_applies_to_orders_typed_by_hand(desk):
    _limits({**LIM, "lot": "whole"})
    od.set_mode(S, "semi", "ok")
    _stop("whole", _ok, _buy(100))
    assert _ok(_buy(1000))["state"] == "filled"


def test_unreadable_broker_echo_does_not_break_the_page(desk):
    _ready()
    o = _ok(_buy())
    ta._exec("UPDATE trading_orders SET echo='{壞掉' WHERE id=?", (o["id"],))
    v = od.view()
    assert v["pos"][0]["qty"] == 100 and v["orders"][0]["echo"] is None


def test_mode_cannot_be_raised_by_two_requests_at_once(desk):
    """一個要求看到「全自動→半自動是調降」，另一個同時改成只提醒：最後不可以變成沒有密碼的半自動。"""
    for _ in range(8):
        _ready("auto")
        ts = [threading.Thread(target=od.set_mode, args=(S, "notify")), threading.Thread(target=lambda: _quiet(od.set_mode, S, "semi", "bad"))]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert od.mode() == "notify"


def _quiet(fn, *a):
    try:
        return fn(*a)
    except (od.Stop, ta.Denied):
        return None


def test_given_up_alerts_do_not_block_auto_forever(desk, monkeypatch):
    ta._exec("DELETE FROM trading_alerts")
    _pipe(monkeypatch, tg="fail", mail="fail", push="fail")
    _put("a")
    ta._exec("UPDATE trading_alerts SET made=made-90000000")
    al.flush()
    assert al.recent()[0]["done"] == 2 and al.waiting() == 0


def test_view_and_new_actions_need_unlock(desk, monkeypatch):
    c = _client()
    for a in ("trial", "ping", "safe"):
        assert _post(c, f"/api/trading/desk/{a}", {}).status_code in (401, 404)


def test_reference_close_ignores_the_unfinished_bar_and_only_hints(desk, monkeypatch):      # noqa: F811
    """參考收盤只用已收盤的那一根；不是最近一個交易日的收盤就不推算漲跌停；超出範圍只提醒，不擋。"""
    from state_store import store
    import freshness
    now = time.time()
    monkeypatch.setattr(od, "_last_close_day", lambda n: "2026-12-30")

    def bars(*rows):
        with store._conn() as c:
            c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")
            for d, v, f in rows:
                c.execute("INSERT INTO ohlcv_bars(ticker, tf_key, bar_date, close, is_final) VALUES('1001.TW','daily',?,?,?)", (d, v, f))
    try:
        bars(("2026-12-30", 50, 1), ("2026-12-31", 54, 0))
        t = od.trial("1001", "sell", "1000", "46", now)
        assert (t["ref"], t["day"], t["band"]) == (50.0, "2026-12-30", [55.0, 45.0]) and "漲跌停" not in t["why"] + t["hint"]
        t = od.trial("1001", "sell", "1000", "56", now)
        assert "漲跌停" in t["hint"] and "漲跌停" not in t["why"] and t["bill"]
        bars(("2026-11-20", 40, 1))
        t = od.trial("1001", "sell", "1000", "46", now)
        assert t["day"] == "2026-11-20" and t["band"] is None and t["hint"] == ""
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")
    assert "以券商為準" in od._tax_hint("020001") and "以券商為準" in od._tax_hint("9103") and "以券商為準" in od._tax_hint("01001T")
    assert not any(map(od._tax_hint, ("2330", "0050", "00679B", "1101")))


@pytest.mark.parametrize("at,want", [("2026-12-31 10:00", "2026-12-30"), ("2026-12-31 14:05", "2026-12-31"), ("2027-01-02 10:00", "2026-12-31")])
def test_last_close_day(at, want):
    from datetime import datetime
    import trading_auth as ta
    assert od._last_close_day(datetime.strptime(at, "%Y-%m-%d %H:%M").replace(tzinfo=ta._TPE).timestamp()) == want
