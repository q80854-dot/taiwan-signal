"""12/31 下單台：一筆委託最多交給執行端一次。

每一項都數「執行端實際拿到幾次送單指令」，不看畫面狀態。執行端替身拿到幾次就算送到券商幾次，不幫網站去重
（真的執行端另外還會擋一次，它的測試在它自己的資料夾）。動態密碼用替身、每次都算對，也不靠它擋。
"""
import contextlib
import importlib.util
import json
import threading
import time
import types
from collections import Counter

import pytest

import order_desk as od
import trading_auth as ta
import trading_bridge as tb
from tests.test_order_desk_1231 import S, _buy, _nine, _ready, _s, _stop, desk, env  # noqa: F401
from tests.test_trading_bridge_1231 import Exec, site  # noqa: F401


QUICK = types.SimpleNamespace(time=time.time, monotonic=lambda: time.monotonic() * 3, sleep=lambda s: time.sleep(s / 40))      # 等結果時查得勤、等得短，測試才跑得快


class Line(Exec):
    """執行端替身。how：ok 正常；silent 成交了但不回；lost 沒送到券商也不回；open 收單還沒成交。結果留到網站說收到了才丟掉。"""
    def __init__(self, bridge=None):
        super().__init__()
        self.how, self.keep, self.sent, self.wire, self.off, self.bridge, self.seen, self.drop = "ok", {}, [], None, threading.Event(), bridge, [], False

    def go(self):
        """連網站一次；沒連上或回覆弄丟了就下次再來。"""
        body = {"beat": self.beat, "results": list(self.keep.values()), "events": self.out["events"]}
        try:
            if self.bridge:                                # 指定連到哪一個執行個體
                d = json.loads(json.dumps(self.bridge.sync(body, int(time.time()))))
            else:
                r = self.send(body)
                if r.status_code != 200:
                    return
                d = json.loads(r.data)
        except Exception:
            return
        self.seen.append(d)
        for k in d["acks"]:
            self.keep.pop(k, None)
        if self.drop and any(m["kind"] == "submit" for m in d["cmds"]):
            self.drop = False
            return
        for m in d["cmds"]:
            a = self.act(m)
            if a is not None:
                self.keep[m["id"]] = {"id": m["id"], "ok": True, "data": a}

    def answer(self, m):
        if m["kind"] == "submit":
            self.sent.append(m["req_key"])
            if self.how == "lost":
                return None
            a = super().answer(m)
            if self.how == "open":
                self.book[m["req_key"]].update(status="accepted", filled=0, amt=0)
            return None if self.how == "silent" else a
        return super().answer(m)

    def __enter__(self):
        self.off.clear()

        def loop():
            while not self.off.is_set():
                self.go()
                time.sleep(0.01)
        self.t = threading.Thread(target=loop, daemon=True)
        self.t.start()
        end = time.time() + 5
        while (self.bridge or tb).why_not() and time.time() < end:
            time.sleep(0.02)
        return self

    def __exit__(self, *a):
        self.off.set()
        self.t.join(10)


@pytest.fixture()
def line(site, desk, monkeypatch):      # noqa: F811
    """下單台接上執行端，核對過、開到半自動。"""
    monkeypatch.setenv("TRADING_LIVE", "test")          # 替身報的是測試環境
    monkeypatch.setattr(tb, "WAIT", 2.0)
    monkeypatch.setattr(tb, "time", QUICK)
    od._ready["ok"] = False
    with Line() as x:
        _ready("semi", semi_day_count="99", semi_day_amount="900000", auto_day_count="99", auto_day_amount="900000", max_pos="50", codes="1001 1002 1003")
        _again(od.verify)
        yield x
    od._INFLIGHT.clear(), od._PASSED.clear()


def _again(fn, *a):
    """主機忙、執行端晚回時，這次沒有核對（也不放行）；和排程一樣，下一次再核對。"""
    for left in range(4, -1, -1):
        try:
            return fn(*a)
        except od.Stop as e:
            if e.code != "no_reply" or not left:
                raise


def _go(o, ticket=None, now=None):
    return od.confirm(S, o["id"], o["mac"], "ok", ticket or od.prepare(o["id"], o["mac"], now)["ticket"], now, pin="123456")


def _many(n, fn):
    """n 個人同時做；回每個人的結果（擋下的記原因）。"""
    out, gate = [], threading.Barrier(n)

    def one(i):
        gate.wait(20)
        try:
            out.append(fn(i))
        except ta.Denied as e:
            out.append(e.code)
    ts = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join(50) for t in ts]
    assert len(out) == n
    return out


def _later(x, o):
    """之後的一切照常發生：兩次整理與核對、再按一次、執行端繼續連。"""
    for dt in (0, od.STUCK + 10):
        _again(od.tend, ta._t() + dt)
    if od.order(o["id"])["state"] != "proposed":
        _stop("state", _go, o, "x")
    time.sleep(0.1)


# ── 手動確認 ──

def test_one_order_pressed_100_times(line):
    o = _buy()
    t = [od.prepare(o["id"], o["mac"])["ticket"] for _ in range(2)]          # 兩個分頁各自核對過
    got = _many(100, lambda i: _go(o, t[i % 2]))
    assert line.sent == [o["req_key"]] and sum(isinstance(g, dict) for g in got) == 1
    _later(line, o)
    assert len(line.sent) == 1


def test_same_request_number_with_other_content(line):
    o = _buy(100, req_key="same")
    assert _buy(200, 60, req_key="same")["id"] == o["id"], "同一個編號只有第一份內容"
    _go(o)
    p = {"req_key": "same", "code": "1002", "side": "sell", "qty": 5, "price_c": 9900, "pin": "123456"}
    out = _many(20, lambda i: tb.submit({**p, "qty": 5 + i}))
    assert line.sent == ["same"] and {(r["code"], r["qty"]) for r in out} == {("1001", 100)}, "回的是第一次那一筆"


def test_revised_order_replaces_the_old_one(line):
    o = _buy()
    t = od.prepare(o["id"], o["mac"])["ticket"]
    n = od.revise(S, o["id"], 110, 50)
    _stop("state", _go, o, t)
    _go(n)
    assert line.sent == [n["req_key"]]


# ── 回覆沒來、晚到、重複、順序顛倒 ──

def test_command_lost_on_the_way(line):
    line.drop = True
    o = _buy()
    assert _go(o)["state"] == "unknown"
    _stop("unknown_open", od.prepare, *(lambda b: (b["id"], b["mac"]))(_buy(110)))
    _later(line, o)
    assert line.sent == [] and od.order(o["id"])["state"] == "blocked"


@pytest.mark.parametrize("how,end", [("silent", "filled"), ("lost", "unknown")])
def test_no_answer_after_sending(line, how, end):
    """券商沒回（其實成立了，或真的沒收到）：只查詢，不重送。"""
    if how == "lost":
        line.act = lambda m: {"gone": False} if m["kind"] == "void" else line.answer(m)
    line.how = how
    o = _buy()
    assert _go(o)["state"] == "unknown"
    line.how = "ok"
    _later(line, o)
    assert line.sent == [o["req_key"]] and od.order(o["id"])["state"] == end


def test_late_repeated_and_reordered_answers(line):
    line.how, o = "silent", _buy()
    _go(o)
    k, full = o["req_key"], dict(line.book[o["req_key"]])
    cid = ta._one("SELECT id FROM trading_bridge_cmd WHERE uniq=?", ("submit:" + k,))["id"]
    old = {**full, "status": "accepted", "filled": 0, "amt": 0}
    half = {**full, "status": "partial", "filled": 50, "amt": 50 * 5000}
    rows = [{**full, "v": 9}, {**old, "v": 1}, {**half, "v": 5}, {**full, "v": 9}, {**old, "v": 1}]
    line.out["events"] = [{"eid": f"e{i}", "row": r} for i, r in enumerate(rows)] * 3
    line.keep.update({cid: {"id": cid, "ok": True, "data": {"row": full}}})
    time.sleep(0.4)
    line.out["events"] = []
    _later(line, o)
    x = od.order(o["id"])
    assert len(line.sent) == 1 and (x["state"], x["filled"], x["fill_amt"]) == ("filled", 100, 500000)


# ── 全自動 ──

def _today_has(monkeypatch, *sigs):
    monkeypatch.setattr(od, "_signals", lambda now, today_only=True: (od._today(now), list(sigs)))


def _auto():
    od.set_mode(S, "auto", "ok")


def test_schedule_fires_100_times(line, monkeypatch):
    _today_has(monkeypatch, _s(0), _s(1, "1002"))
    _auto()
    for _ in range(20):
        od.run_signals(_nine())
    assert Counter(line.sent) == {"s:x0": 1, "s:x1": 1}
    _today_has(monkeypatch, _s(2, "1003"), _s(0), _s(1, "1002"))      # 又多一檔，這次 8 個同時跑
    _many(8, lambda i: [od.run_signals(_nine()) for _ in range(10)] and 1)
    assert max(Counter(line.sent).values()) == 1


def test_clock_goes_back_or_past_midnight(line, monkeypatch):
    _today_has(monkeypatch, _s(0))
    _auto()
    for dt in (0, 960, -3600, 86400, 2 * 86400, -86400, 0):
        od.run_signals(_nine() + dt)
    assert line.sent == ["s:x0"]


def test_rescan_with_a_new_price_is_the_same_signal(line, monkeypatch):
    _auto()
    for p in (50, 51, 49.5):
        _today_has(monkeypatch, _s(0, price=p))
        od.run_signals(_nine())
    assert line.sent == ["s:x0"]


@pytest.mark.parametrize("how", ["ok", "open"])
def test_two_signals_for_one_stock_buy_once(line, monkeypatch, how):
    _auto()
    line.how = how
    for i in range(3):                                    # 編號不同、同一檔：同一次、下一次排程都一樣
        _today_has(monkeypatch, _s(i), _s(i + 10))
        od.run_signals(_nine() + 960 * i)
    assert line.sent == ["s:x0"] and not od.halted()


def test_bought_by_hand_then_switched_to_auto(line, monkeypatch):
    """半自動時依訊號買過，當天切成全自動後，同一檔換編號也不再買。"""
    _today_has(monkeypatch, _s(0))
    at = _nine() + 30                          # 訊號的委託只到當天收盤有效：固定用早上的時間，測試幾點跑都一樣
    od.run_signals(_nine())
    o = next(x for x in od.view(at)["orders"] if x["code"] == "1001")
    _go(od.order(o["id"]) if "mac" not in o else o, now=at)
    assert line.sent == ["s:x0"]
    _auto()
    _today_has(monkeypatch, _s(5))
    od.run_signals(_nine() + 960)
    assert line.sent == ["s:x0"] and not od.halted()


def test_answer_missing_in_the_middle_of_a_run(line, monkeypatch):
    _today_has(monkeypatch, _s(0), _s(1, "1002"))
    _auto()
    line.how = "silent"
    od.run_signals(_nine())
    assert line.sent == ["s:x0"], "第一筆結果不明，後面的不送"
    line.how = "ok"
    for i in range(3):
        od.run_signals(_nine() + 60 * i)
    assert Counter(line.sent)["s:x0"] == 1


# ── 部署時新舊兩個執行個體同時在跑 ──

def _copy(name):
    m = importlib.util.module_from_spec(s := importlib.util.find_spec(name))
    s.loader.exec_module(m)
    return m


@pytest.fixture()
def twin(line):
    """第二個執行個體：同一個資料庫，記憶體裡的東西（鎖、心跳、送出中）各自一份。"""
    b, o = _copy("trading_bridge"), _copy("order_desk")
    b.WAIT, b.time = 2.0, QUICK
    b.on_report(o._on_report), b.on_hand(o._still_ok)
    o._bk = lambda: b
    o._signals = lambda *a, **k: od._signals(*a, **k)
    assert o._LOCK is not od._LOCK and b._beat is not tb._beat
    with Line(b) as x:
        x.book, x.sent = line.book, line.sent        # 同一個執行端，輪流連到兩邊
        yield o


def test_two_instances_same_order_and_same_schedule(line, twin, monkeypatch):
    orders = [_buy(100 + i) for i in range(2)]
    for o in orders:
        t = od.prepare(o["id"], o["mac"])["ticket"]
        _many(10, lambda i: (od if i % 2 else twin).confirm(S, o["id"], o["mac"], "ok", t, pin="123456"))
    _today_has(monkeypatch, _s(0, "1002"))
    _auto()
    _many(6, lambda i: [(od if i % 2 else twin).run_signals(_nine()) for _ in range(3)] and 1)
    assert max(Counter(line.sent).values(), default=0) <= 1 and set(line.sent) <= {o["req_key"] for o in orders} | {"s:x0"}


# ── 舊封包、佇列、資料庫 ──

def test_replayed_packets_and_stuffed_queue(line, monkeypatch):
    monkeypatch.setattr(ta, "_notify", lambda m: None)
    o, raw = _buy(), []
    orig = line.send
    line.send = lambda body, **k: raw.append((body, k)) or orig(body, **k)
    _go(o)
    line.off.set(), line.t.join(5)
    line.send = orig
    ts, nonce = str(int(time.time())), "ab" * 16
    assert line.send({"beat": line.beat}, ts=ts, nonce=nonce).status_code == 200
    assert {line.send({"beat": line.beat}, ts=ts, nonce=nonce).status_code for _ in range(15)} == {404}
    r = ta._one("SELECT * FROM trading_bridge_cmd WHERE uniq=?", ("submit:" + o["req_key"],))
    body = json.dumps({"code": "1001", "side": "buy", "qty": 100, "price_c": 5000, "pin": "123456"})
    with tb._conn() as c:                                 # 改回「還沒拿」、整列複製 200 份
        c.execute("UPDATE trading_bridge_cmd SET state='new', until_at=? WHERE id=?", (int(time.time()) + 60, r["id"]))
        for i in range(200):
            c.execute("INSERT INTO trading_bridge_cmd (id, uniq, kind, req_key, body, state, made, until_at, mac) VALUES (?,?,'submit',?,?,'new',?,?,?)",
                      (f"d{i}", f"submit:d{i}", o["req_key"], body, r["made"], int(time.time()) + 60, r["mac"]))
    for _ in range(15):
        line.go()
    assert tb._put("submit", o["req_key"], {}) == "" and line.sent == [o["req_key"]]


class Cut(BaseException):
    """程式在這一刻被關掉。"""


class Watch:
    """數一個執行緒的每一筆寫入交易，在第 at 筆生效前或生效後出事。"""
    def __init__(self, monkeypatch, who, at, after, err):
        self.n, self.hit, real = 0, False, ta._store
        me = self

        class Spy:
            def __init__(self, c):
                self.c, self.w = c, False

            def execute(self, q, a=()):
                self.w |= q.split()[0] in ("INSERT", "UPDATE", "DELETE")
                return self.c.execute(q, a)

            def __getattr__(self, k):
                return getattr(self.c, k)

        class Box:
            def __getattr__(self, k):
                return getattr(real(), k)

            @contextlib.contextmanager
            def _conn(self):
                with real()._conn() as c:
                    s = Spy(c)
                    yield s
                    hot = s.w and who() and me.tick(at)
                    if hot and not after:
                        raise err
                if hot:
                    raise err
        self.undo = monkeypatch.context()
        self.undo.__enter__().setattr(ta, "_store", Box)

    def tick(self, at):
        self.n += 1
        self.hit |= self.n == at
        return self.n == at

    def close(self):
        self.undo.__exit__(None, None, None)


def _restart():
    """重啟後記憶體全空，只剩資料庫。"""
    od._INFLIGHT.clear(), od._PASSED.clear(), od._half.clear()
    od._checking["on"] = od._ready["ok"] = tb._ready["ok"] = False
    for x in (tb._beat, tb._quotes, tb._watch):
        x.clear()


@pytest.mark.parametrize("err", [Cut(), RuntimeError("資料庫寫不進去")], ids=["cut", "fail"])
@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
def test_trouble_at_every_write(line, monkeypatch, err, after):
    """確認送出的途中，在每一個寫入點各出事一次，重啟後照常整理、再按一次。"""
    o, seen = _buy(1), set()
    for at in range(1, 40):
        t, before = od.prepare(o["id"], o["mac"])["ticket"], len(line.sent)
        w = Watch(monkeypatch, lambda me=threading.get_ident(): threading.get_ident() == me, at, after, err)
        try:
            _go(o, t)
        except (Cut, RuntimeError, ta.Denied):
            pass
        finally:
            w.close()
        if isinstance(err, Cut):
            _restart()
            while tb.why_not():
                time.sleep(0.02)
        _later(line, o)
        assert len(line.sent) - before <= 1 and max(Counter(line.sent).values(), default=0) <= 1, at
        seen.add(len(line.sent) - before)
        if not w.hit:
            assert at > 6 and seen == {0, 1}
            return
        o = _buy(1 + at)
        if od.halted() or od.mode() != "semi":
            od.halt(S, False, "ok"), od.set_mode(S, "semi", "ok")
        _again(od.verify)
    raise AssertionError("寫入點比預期多")


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
def test_trouble_while_handing_out(line, monkeypatch, after):
    """換成執行端來拿指令、交回結果的那一邊出事：每一筆寫入各一次。主機慢時等不到回覆會作廢不送，所以不看送出幾筆，
    改為確認錯誤真的發生過，而且之後的單照常送出一次。"""
    hits = 0
    for at in range(1, 6):
        o = _buy(at)
        t = od.prepare(o["id"], o["mac"])["ticket"]
        w = Watch(monkeypatch, lambda: threading.get_ident() == line.t.ident and bool(od._INFLIGHT), at, after, RuntimeError("資料庫寫不進去"))
        try:
            _go(o, t)
        finally:
            w.close()
        _later(line, o)
        hits += w.hit
        assert line.sent.count(o["req_key"]) <= 1 and od.order(o["id"])["state"] in ("filled", "blocked"), at
        _again(od.verify)
    assert hits
    o = _buy(9)
    _go(o)
    _later(line, o)
    assert line.sent.count(o["req_key"]) == 1 and max(Counter(line.sent).values()) == 1
