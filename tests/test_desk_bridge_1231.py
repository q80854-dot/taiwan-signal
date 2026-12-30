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
