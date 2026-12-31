"""1/1 網站端：接券商的步驟、執行端版本下限、操作紀錄核對碼、驗收表每天存一筆。"""
from datetime import datetime, timedelta, timezone

import pytest

import acceptance as A
import owner_audit as oa
import trading_bridge as tb

TPE = timezone(timedelta(hours=8))
H = {"on": True, "alive": True, "ver": "1.2.0", "skew": 0.2, "read_only": False, "halted": False, "why": "", "broker": {"ok": True, "label": "富邦", "env": "prod"},
     "recon": {"ok": True}}


@pytest.fixture
def link(monkeypatch):
    h = {**H}
    monkeypatch.setattr(tb, "health", lambda now=None: h)
    monkeypatch.setattr(tb, "env", lambda: "prod")
    monkeypatch.setattr(tb, "_exec_env", lambda: h["broker"]["env"])
    monkeypatch.setattr(tb, "_key", lambda: b"k" * 32)
    return h


def test_all_steps_done(link):
    assert all(x["ok"] for x in tb.steps()) and tb.why_not() == ""


@pytest.mark.parametrize("change,step,word", [
    ({"alive": False}, "執行端連線", "start.cmd"), ({"ver": "1.1.9"}, "執行端版本", "1.2.0"), ({"ver": ""}, "執行端版本", "沒有說明"),
    ({"broker": {"ok": True, "label": "富邦", "env": "test"}}, "環境一致", "測試環境"), ({"broker": {"ok": False, "label": "富邦", "env": "prod"}}, "登入券商", "還沒登入"),
    ({"recon": {"ok": False}}, "和券商核對", "還沒核對"), ({"read_only": True}, "可以下單", "唯讀")])
def test_stops_at_the_first_missing_step(link, change, step, word):
    link.update(change)
    s = tb.steps()
    i = next(i for i, x in enumerate(s) if x["ok"] is False)
    assert s[i]["name"] == step and word in s[i]["note"]
    assert all(x["ok"] for x in s[:i]) and all(x["ok"] is None and not x["note"] for x in s[i + 1:]), "前面沒好，後面不能說好"
    assert tb.why_not()


def test_no_key_means_the_first_step(link, monkeypatch):
    monkeypatch.setattr(tb, "_key", lambda: b"")
    assert tb.steps()[0]["ok"] is False and "install.cmd" in tb.steps()[0]["note"]


@pytest.mark.parametrize("ver,ok", [("1.2.0", True), ("1.10.0", True), ("2.0.0", True), ("1.1.9", False), ("1.2", False), ("t1", False), ("", False)])
def test_real_trading_needs_a_new_enough_executor(link, ver, ok):
    link["ver"] = ver
    assert (tb.why_not() == "") is ok
    link["broker"] = {"ok": True, "label": "練習", "env": "test"}
    assert not tb._old(link), "測試環境不擋舊版"


# ── 盤中執行端斷線要通知 ──

@pytest.fixture
def desk(monkeypatch):
    import order_desk as od
    st = {"why": "執行端沒有連線", "mode": "auto", "halted": False, "on": True, "log": []}
    monkeypatch.setattr(od, "_LK", {"since": 0, "told": False})
    monkeypatch.setattr(od, "_exec_on", lambda: st["on"])
    monkeypatch.setattr(od, "_bk_why", lambda: st["why"])
    monkeypatch.setattr(od, "mode", lambda now=None: st["mode"])
    monkeypatch.setattr(od, "halted", lambda: st["halted"])
    monkeypatch.setattr(od.ta, "_notify", st["log"].append)
    monkeypatch.setattr("freshness.is_trading_day", lambda d, *a: d.weekday() < 5)
    st["at"] = lambda h, m, day=4: od.link_watch(int(datetime(2027, 1, day, h, m, tzinfo=TPE).timestamp()))
    return st


def test_offline_during_the_session_tells_once_and_again_when_back(desk):
    assert not desk["at"](9, 0) and not desk["at"](9, 2), "閃斷不吵"
    assert "3 分鐘" in desk["at"](9, 3) and not desk["at"](9, 30)
    desk["why"] = ""
    assert "中斷約 40 分鐘" in desk["at"](9, 40) and not desk["at"](9, 41)
    assert len(desk["log"]) == 2 and "仍然有效" in desk["log"][0]


@pytest.mark.parametrize("change,day,hour", [({"mode": "notify"}, 4, 9), ({"halted": True}, 4, 9), ({"on": False}, 4, 9), ({}, 3, 9), ({}, 4, 14), ({}, 4, 7)])
def test_offline_is_silent_when_nothing_would_be_sent(desk, change, day, hour):
    desk.update(change)
    assert not desk["at"](hour, 0, day) and not desk["at"](hour, 20, day) and desk["log"] == []


# ── 操作紀錄核對碼 ──

def test_yesterdays_code_goes_into_the_daily_report(monkeypatch):
    oa._ensure()
    assert oa.write("scan", "/x")
    now = datetime.now(TPE)
    with oa._store()._conn() as c:
        r = c.execute("SELECT n, h FROM owner_audit ORDER BY n DESC LIMIT 1").fetchone()
    assert f"第 {r['n']} 筆" not in oa.report_line(now), "今天還沒結束，不能當成定案"
    monkeypatch.setattr(oa, "verify", lambda: {"ok": True})
    t = oa.report_line(now + timedelta(days=1))
    assert f"第 {r['n']} 筆" in t and str(r["h"])[:8] in t and "不通過" not in t
    assert oa.points()[0] == {"day": now.strftime("%Y-%m-%d"), "n": r["n"], "code": str(r["h"])[:8]}
    monkeypatch.setattr(oa, "verify", lambda: {"ok": False})
    assert "驗證不通過" in oa.report_line(now)
    monkeypatch.setattr(oa, "verify", lambda: {"ok": None})
    assert "無法確認" in oa.report_line(now)


# ── 驗收表每天一筆 ──

class Mem:
    def __init__(self):
        self.d, self.ok = {}, True

    def set_meta(self, k, v):
        self.d.update({k: v} if self.ok else {})
        return self.ok

    def list_meta_prefix(self, p):
        return ("ok", {k: v for k, v in self.d.items() if k.startswith(p)}) if self.ok else ("error", {})

    def prune_meta_prefix(self, p, n):
        return 0


def _day(d, **st):
    return {"at": f"2027-01-{d:02d} 07:00", "rows": [{"key": k, "name": k, "target": "t", "status": s, "value": s} for k, s in st.items()]}


@pytest.fixture
def mem(monkeypatch):
    import state_store
    m = Mem()
    monkeypatch.setattr(state_store, "store", m)
    return m


def test_only_met_to_missed_is_told_once(mem, monkeypatch):
    seen = {}
    monkeypatch.setattr(A, "build", lambda: seen["d"])
    monkeypatch.setattr(A, "log_line", lambda d=None: "")

    def go(*a, **k):
        seen["d"] = _day(*a, **k)
        return A.daily()
    assert go(4, up="missed", api="met", desk="met") is None, "第一天沒有前一天可比"
    t = go(5, up="missed", api="missed", desk="missed")
    assert "api" in t and "up" not in t and "desk" not in t, "一直未達成的不重複；交易那一項不送到通知"
    assert go(5, up="missed", api="missed", desk="missed") is None, "同一天重跑不再通知"
    assert go(6, up="missed", api="missed") is None
    assert go(7, api="short") is None and go(8, api="missed") is None, "紀錄不足不算達成"
    assert list(A.history()) == [f"2027-01-0{i}" for i in (4, 5, 6, 7, 8)]


def test_unreadable_history_is_not_no_history(mem, monkeypatch):
    mem.ok = False
    assert A.history() is None and A.save_day(_day(4, up="met")) is None
    monkeypatch.setattr(A, "build", lambda: _day(4, up="met"))
    monkeypatch.setattr(A, "log_line", lambda d=None: "")
    with pytest.raises(RuntimeError):
        A.daily()


def test_view_lists_saved_days_only(mem, monkeypatch):
    monkeypatch.setattr(A, "build", lambda: _day(6, up="met", api="missed"))
    monkeypatch.setitem(A._cache, "v", None)
    A.save_day(_day(4, up="met"))
    A.save_day(_day(5, up="missed", api="met"))
    v = A.view()
    assert [x["trend"] for x in v["rows"]] == [[["2027-01-04", "met", "met"], ["2027-01-05", "missed", "missed"]], [["2027-01-05", "met", "met"]]]
