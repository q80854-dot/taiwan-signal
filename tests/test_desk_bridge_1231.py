"""12/31 下單台接執行端：沒開開關一律模擬；開了也從「只提醒」開始；確定沒送、晚到與過時的回報都照實處理。"""
import inspect

import pytest

import broker_sim
import order_desk as od
import trading_bridge as tb
import trading_auth as ta
from tests.test_order_desk_1231 import S, _buy, _limits, _ok, _ready, _stop, desk, env  # noqa: F401


def test_simulated_unless_owner_turns_both_on(desk, monkeypatch):      # noqa: F811
    monkeypatch.delenv("TRADING_LIVE", raising=False)
    monkeypatch.setenv("TRADING_BRIDGE_KEY", "k" * 40)
    assert od._bk() is broker_sim and not od._real()
    monkeypatch.setenv("TRADING_LIVE", "1")
    assert od._bk() is tb and od._real() and od._scenes() == {"live": "送到券商"}
    monkeypatch.delenv("TRADING_BRIDGE_KEY")
    assert od._bk() is broker_sim
    monkeypatch.setenv("TRADING_BRIDGE_KEY", "k" * 40)
    monkeypatch.setenv("TRADING_LIVE", "test")
    assert od._bk() is tb and od._env() == "test" and tb.NAME == "bridge-test" and tb.LABEL == "執行端（測試環境）"
    monkeypatch.setenv("TRADING_LIVE", "1")
    assert od._env() == "prod" and tb.NAME == "bridge" and tb.LABEL == "券商執行端"
    for v in ("true", "0", "yes"):
        monkeypatch.setenv("TRADING_LIVE", v)
        assert not od._real()


def test_bridge_signature_matches():
    for f in ("submit", "query", "orders", "cancel", "void", "ensure"):
        assert callable(getattr(tb, f)) and callable(getattr(broker_sim, f)), f
    assert "pin" in inspect.signature(od.confirm).parameters


class _Exec:
    """執行端替身：和 trading_bridge 同樣的方法，記下收到什麼。"""
    NAME, LABEL = "bridge", "券商執行端"

    def __init__(self):
        self.got, self.rows, self.why, self.fail = [], {}, "", None

    def ensure(self):
        return True

    def why_not(self):
        return self.why

    def row(self, o, **k):
        return {"req_key": o["req_key"], "v": 1, "no": "A" + o["id"][:6], "status": "accepted", "code": o["code"], "side": o["side"], "qty": int(o["qty"]),
                "price_c": int(o["price_c"]), "filled": 0, "amt": 0, "ext": False, **k}

    def submit(self, o):
        self.got.append(dict(o))
        if self.fail:
            raise self.fail
        self.rows[o["req_key"]] = r = self.row(o)
        return r

    def query(self, k):
        return self.rows.get(k)

    def orders(self):
        return list(self.rows.values())

    def cancel(self, k):
        self.rows[k].update(status="cancelled", v=self.rows[k]["v"] + 1)
        return self.rows[k]

    def void(self, k):
        return True


@pytest.fixture()
def real(desk, monkeypatch):      # noqa: F811
    x = _Exec()
    _ready("semi")
    monkeypatch.setattr(od, "_bk", lambda: x)
    return x


def _go(o, pin="123456"):
    return od.confirm(S, o["id"], o["mac"], "ok", od.prepare(o["id"], o["mac"])["ticket"], pin=pin)


def _alerts():
    return int(ta._one("SELECT COUNT(*) AS n FROM trading_alerts")["n"])


def _open():
    od.verify()
    od.set_mode(S, "semi", "ok")


def test_switching_to_real_starts_from_notify_and_unverified(real):
    assert od.mode() == "notify", "模擬時開的半自動不能帶到真的券商"
    assert not od.verified()["ok"]
    od.set_mode(S, "semi", "ok")
    _stop("verify", _go, _buy())
    od.verify()
    assert _go(_buy())["state"] == "accepted" and real.got[0]["pin"] == "123456"


def test_each_real_order_needs_the_executor_code_too(real):
    _open()
    o = _buy()
    for bad in ("", "12345", "abcdef"):
        _stop("need_pin", _go, o, bad)
    assert not real.got and od.order(o["id"])["state"] == "proposed", "網站的那一組不可以先被用掉"


def test_executor_not_ready_blocks_before_sending(real):
    _open()
    o = _buy()
    real.why = "執行端沒有連線"
    _stop("broker", _go, o)
    assert not real.got and [c for c in od.view()["checks"] if c["k"] == "broker"][0]["ok"] is False


def test_surely_not_sent_is_not_unknown(real):
    _open()
    real.fail = tb.NotSent("執行端沒有來拿這筆指令")
    a = _go(_buy())
    assert a["state"] == "blocked" and "沒有來拿" in a["note"]
    real.fail = tb.NoReply("送出後沒有收到結果")
    assert _go(_buy(110))["state"] == "unknown"


def test_reports_old_late_and_early(real, monkeypatch):
    _open()
    a = _go(_buy())
    k = dict(real.rows[a["req_key"]])
    od._on_report({**k, "v": 5, "status": "partial", "filled": 60, "amt": 60 * 5000})
    assert od.order(a["id"])["filled"] == 60
    od._on_report({**k, "v": 3, "status": "accepted", "filled": 0, "amt": 0})
    assert (od.order(a["id"])["state"], od.order(a["id"])["filled"]) == ("partial", 60) and not od.halted(), "比較舊的回報不理會，也不可以誤觸全部停止"
    od._on_report({**k, "v": 6, "status": "cancelled", "filled": 60, "amt": 60 * 5000})
    od._on_report({**k, "v": 7, "status": "cancelled", "filled": 100, "amt": 100 * 5000})
    assert (od.order(a["id"])["state"], od.order(a["id"])["filled"]) == ("cancelled", 100), "撤單前就成交、晚到的回報要補進帳"
    od._INFLIGHT.add(a["id"])
    try:
        assert od._on_report({**k, "v": 8}) is False, "還在送出中：下次再給"
    finally:
        od._INFLIGHT.discard(a["id"])
    assert od._on_report({**k, "req_key": "nobody"}) is None


def test_told_by_executor_is_not_sent_twice(real):
    _open()
    a = _go(_buy())
    n = _alerts()
    k = real.rows[a["req_key"]]
    od._on_report({**k, "v": 2, "status": "filled", "filled": 100, "amt": 500000, "told": True})
    assert _alerts() == n


def test_owner_app_orders_do_not_trip_the_check(real):
    _open()
    a = _go(_buy())
    real.rows["app-1"] = real.row({"req_key": "app-1", "id": "zzzzzzz", "code": "1002", "side": "buy", "qty": 10, "price_c": 100}, ext=True)
    assert od.verify()["ok"] and not od.halted() and od.order(a["id"])["state"] == "accepted"
    real.rows["ghost"] = real.row({"req_key": "ghost", "id": "yyyyyyy", "code": "1002", "side": "buy", "qty": 10, "price_c": 100})
    assert not od.verify()["ok"] and od.halted()


def test_order_made_on_the_simulator_never_goes_to_the_real_broker(desk, monkeypatch):      # noqa: F811
    _ready("semi")
    o, x = _buy(), _Exec()
    monkeypatch.setattr(od, "_bk", lambda: x)
    _open()
    _stop("broker", _go, o)
    assert not x.got


def test_unknown_real_order_is_never_judged_by_the_simulator(real, monkeypatch):
    """真的送出去、結果不明的那一筆，換回模擬之後不能因為模擬券商「沒有這一筆」就改成沒送出。"""
    _open()
    real.fail = tb.NoReply("送出後沒有收到結果")
    a = _go(_buy())
    monkeypatch.setattr(od, "_bk", lambda: broker_sim)
    _stop("broker", od.reconcile, a["id"], now=ta._t() + 999)
    od.tend(ta._t() + 999)
    assert od.order(a["id"])["state"] == "unknown"
    _stop("unknown_open", _go_any, _buy(110))


def _go_any(o):
    od.set_mode(S, "semi", "ok")
    return od._gate(o, ta._t(), auto=False)


def test_simulator_order_can_still_be_settled_after_switching(desk, monkeypatch):      # noqa: F811
    _ready("semi")
    o = _buy(scene="silent") if "silent" in broker_sim.SCENES else _buy()
    a = od.confirm(S, o["id"], o["mac"], "ok", od.prepare(o["id"], o["mac"])["ticket"])
    monkeypatch.setattr(od, "_bk", lambda: _Exec())
    assert od._bk_of(a) is broker_sim and od._label(a) == broker_sim.LABEL


def test_last_look_when_the_executor_collects(real):
    """檢查通過之後才按全部停止、改金額或改下單方式：執行端來拿的那一刻就不交。"""
    _open()
    seen, orig = {}, real.submit

    def submit(o):
        k = o["req_key"]
        seen["ok"] = od._still_ok(k)
        od.halt(S, True)
        seen["halted"] = od._still_ok(k)
        return orig(o)
    real.submit = submit
    a = _go(_buy())
    assert seen == {"ok": True, "halted": False} and od._still_ok(a["req_key"]) is False, "送完就不再放行"


def test_limits_changed_after_the_check_are_not_handed_out(real):
    _open()
    seen, orig = {}, real.submit

    def submit(o):
        _limits(max_pos="2")
        seen["ok"] = od._still_ok(o["req_key"])
        return orig(o)
    real.submit = submit
    _go(_buy())
    assert seen["ok"] is False


def test_check_does_not_hold_the_lock_while_waiting(real):
    """等執行端回清單時，執行端帶來的成交回報要能照常寫入，不能互相卡住。"""
    import threading
    _open()
    a = _go(_buy())
    free, orig = [], real.orders

    def orders():
        def report():
            free.append(od._LOCK.acquire(timeout=2))
            if free[0]:
                od._LOCK.release()
                od._on_report({**real.rows[a["req_key"]], "v": 9, "status": "filled", "filled": 100, "amt": 500000})
        out = [dict(r) for r in orig()]
        t = threading.Thread(target=report)
        t.start(), t.join(10)
        return out
    real.orders = orders
    assert od.verify()["ok"] and free == [True] and not od.halted(), "清單比回報舊，不算不一致"
    assert od.order(a["id"])["state"] == "filled"


def _stuck(real):
    """結果不明，執行端又一直查不到（例如它的帳本不見了）。"""
    _open()
    real.fail = tb.NoReply("送出後沒有收到結果")
    a = _go(_buy())
    real.void = lambda k: False
    return a


def test_unknown_order_has_a_way_out_without_resending(real):
    a = _stuck(real)
    later = ta._t() + 999
    _stop("no_reply", od.reconcile, a["id"], now=later)
    for q, p in (("101", "50"), ("-1", "50"), ("x", ""), ("50", ""), ("50", "0"), ("50", "51")):
        assert _denied(q, p, a, later) in ("bad_qty", "bad_price")
    o = od.settle(S, a["id"], "60", "49.95", "ok", now=later)
    assert (o["state"], o["filled"], o["fill_amt"]) == ("cancelled", 60, 60 * 4995) and len(real.got) == 1, "只記帳，沒有重送"
    assert od.verify()["ok"] and not od.halted()
    real.fail = None
    assert _go(_buy(110))["state"] == "accepted", "可以繼續下單"


def _denied(q, p, a, now):
    with pytest.raises(ta.Denied) as e:
        od.settle(S, a["id"], q, p, "ok", now=now)
    return e.value.code


def test_settled_by_hand_gives_way_to_the_broker_record(real):
    a = _stuck(real)
    od.settle(S, a["id"], "0", "", "ok", now=ta._t() + 999)
    assert od.order(a["id"])["state"] == "cancelled"
    real.rows[a["req_key"]] = real.row(a, v=3, status="filled", filled=100, amt=100 * 4990)
    assert od.verify()["ok"] and not od.halted()
    o = od.order(a["id"])
    assert (o["state"], o["filled"], o["fill_amt"]) == ("filled", 100, 499000)
    assert od.verify()["ok"], "換成券商記錄後，之後照常逐筆比對"
    real.rows[a["req_key"]].update(v=4, filled=90, amt=90 * 4990)
    assert not od.verify()["ok"] and od.halted()


def test_only_unknown_orders_can_be_settled_by_hand(real):
    _open()
    a = _go(_buy())
    _stop("state", od.settle, S, a["id"], "0", "", "ok")


def test_same_broker_number_on_another_day_is_fine(real):
    _open()
    orig = real.submit
    real.submit = lambda o: {**orig(o), "no": "A0001"}
    assert [_go(_buy(q))["state"] for q in (100, 110)] == ["accepted", "accepted"]


def test_going_live_starts_from_a_clean_book(desk, monkeypatch):      # noqa: F811
    """12/31：測試環境的成交、核對結果、下單方式都不能帶進正式。"""
    class T(_Exec):
        NAME, LABEL = "bridge-test", "執行端（測試環境）"
    t, p = T(), _Exec()
    _ready("semi")
    monkeypatch.setattr(od, "_bk", lambda: t)
    od._ctl_write("mode", {"m": "semi", "at": 1, "bk": t.NAME}, S)
    assert od.mode() == "semi" and od._env() == "test" and od._real()
    o = od.propose("1001", "buy", 1000, 50)
    assert o["broker"] == "bridge-test"
    monkeypatch.setattr(od, "_bk", lambda: p)
    assert od.mode() == "notify" and od._env() == "prod"             # 退回只提醒，要站主重新開
    assert od._sent(p.NAME) == {} and od._label(o) == "執行端（測試環境）"
    with pytest.raises(od.Stop) as e:
        od._bk_of(o)
    assert "測試環境" in e.value.msg
