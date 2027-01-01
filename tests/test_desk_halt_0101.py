"""01/01 資安測試：全部停止在寫入失敗時也要停；日期邊界與代號型別錯誤回 400，不是 500。"""
import pytest

import order_desk as od, trading_auth as ta
import broker_sim as bs
from tests.test_order_desk_1231 import desk, env, _ready, _buy, S, _stop  # noqa: F401
from tests.test_page_use_1229 import H, _as, cl  # noqa: F401


def _try_auto(o):
    od._move(o["id"], "proposed", "confirmed", ta._t())
    try:
        od._send(o["id"], ta._t(), auto=True)
    except ta.Denied:
        pass
    return bs.query(o["req_key"])


def test_halt_works_even_when_audit_cannot_be_written(desk, monkeypatch):
    """按下全部停止時稽核剛好寫不進去：照樣停，恢復後也不會自己繼續送；解除後是只提醒。"""
    _ready("auto")
    waiting = _buy()
    with monkeypatch.context() as m:
        m.setattr(ta, "audit", lambda *a, **k: False)
        od.halt(S, True)
    assert od.halted() is True and od.order(waiting["id"])["state"] == "declined"
    assert _try_auto(_buy(qty=200)) is None
    assert od.view()["halted"] is True            # 交易頁照樣打得開，看得到停止中，也才按得到解除
    od.halt(S, False, "ok")
    assert od.halted() is False and od.mode() == "notify"


def test_halt_holds_when_the_database_write_fails(desk, monkeypatch):
    """資料庫整個寫不進去：這個程序先停，並明確告訴站主要再按一次；再按一次成功後由資料庫接手。"""
    _ready("auto")
    o = _buy()
    with monkeypatch.context() as m:
        m.setattr(od, "_exclusive", lambda: (_ for _ in ()).throw(RuntimeError("db")))
        _stop("halt_partial", od.halt, S, True)
    assert od.halted() is True and _try_auto(o) is None
    od.halt(S, True)
    assert od._stop_now["on"] is False and od.halted() is True
    od.halt(S, False, "ok")
    assert od.halted() is False and od.mode() == "notify"


def test_halt_normal_still_records(desk):
    _ready("semi")
    od.halt(S, True)
    assert od._ctl_read("halt")[1] == {"on": 1} and od.mode() == "notify" and ta.audit_verify()["ok"]


def test_bad_dates_and_types_are_400_not_500(cl):      # noqa: F811
    _as(cl)
    for q in ("from=9999-12-31", "to=0001-01-01", "from=abc"):
        assert cl.get("/api/calendar/feed?" + q).status_code == 400, q
    _as(cl, True)
    for v in (1, ["2330.TW"], {"a": 1}, True):
        for f in (cl.post, cl.delete):
            assert f("/api/watchlist", json={"ticker": v}, headers=H).status_code == 400, v


def test_resume_voids_orders_left_by_a_failed_halt(desk, monkeypatch):
    """按下停止時資料庫寫不進去，恢復後直接解除：舊委託要先作廢才解除。"""
    _ready("auto")
    o = _buy()
    with monkeypatch.context() as m:
        m.setattr(od, "_exclusive", lambda: (_ for _ in ()).throw(RuntimeError("db")))
        _stop("halt_partial", od.halt, S, True)
    with monkeypatch.context() as m:
        m.setattr(od, "_void", lambda *a: (_ for _ in ()).throw(RuntimeError("db")))
        with pytest.raises(RuntimeError):
            od.halt(S, False, "ok")
        assert od.halted() is True                # 作廢失敗就不解除
    od.halt(S, False, "ok")
    assert od.halted() is False and od.order(o["id"])["state"] == "declined"


def test_halt_pressed_while_resuming_is_not_lost(desk, monkeypatch):
    """解除做到一半時又按下停止：最後一定是停止。"""
    import threading
    _ready("semi")
    od.halt(S, True)
    real, t = od._ctl_write, []

    def write(k, v, sub, stop=False):
        r = real(k, v, sub, stop)
        if k == "halt" and v == {"on": 0} and not t:
            t.append(threading.Thread(target=lambda: od.halt("system", True)))
            t[0].start()
            t[0].join(0.3)
            assert od._stop_now["on"] is True     # 不等解除做完就已經停了
        return r
    monkeypatch.setattr(od, "_ctl_write", write)
    od.halt(S, False, "ok")
    t[0].join(10)
    assert od.halted() is True
