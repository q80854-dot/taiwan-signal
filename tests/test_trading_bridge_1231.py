"""12/31 券商執行端連線（trading_bridge）：簽章與防重放、指令只交出一次、回報不重複也不漏、報價只在記憶體、
券商資料只有解鎖後的站主拿得到。執行端在這裡是照協定寫的小替身（真的執行端不在這個 repo）。"""
import ast
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import pytest

import app as A
import last_good
import protect
import trading_auth as ta
import trading_bridge as tb
from tests.test_trading_auth_1224 import _client, _enroll, _get, _next_code, _post, env  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = "bridge-test-key-" + "z" * 24
DAY = tb._today()


@pytest.fixture()
def site(env, monkeypatch):      # noqa: F811
    monkeypatch.setenv("TRADING_BRIDGE_KEY", KEY)
    tb._ready["ok"] = False
    assert tb.ensure()
    with tb._conn() as c:
        for t in ("cmd", "orders", "nonce", "kv"):
            c.execute(f"DELETE FROM trading_bridge_{t}")
    for x in (tb._beat, tb._quotes, tb._watch, tb._fails, tb._cbs):
        x.clear()
    monkeypatch.setattr(tb, "WAIT", 3.0)
    monkeypatch.setattr(tb, "_hand", None)
    yield env
    for x in (tb._beat, tb._quotes, tb._watch, tb._fails, tb._cbs):
        x.clear()


def _mac(way, ts, nonce, head, body, key=KEY):
    return hmac.new(key.encode(), "\n".join(("ts-bridge-1", way, str(ts), nonce, head, hashlib.sha256(body).hexdigest())).encode(), hashlib.sha256).hexdigest()


BEAT = {"ver": "1.2.0", "rtt": 20, "halted": False, "read_only": False, "auto_until": 0, "broker": {"name": "fake", "label": "測試券商", "env": "test", "ok": True},
        "recon": {"ok": True, "at": 1, "bad": []}}


class Exec:
    """執行端替身：book 是它的委託帳，act(cmd) 決定怎麼回答。"""
    def __init__(self):
        self.c, self.out, self.got, self.acks, self.book, self.act, self.beat = A.app.test_client(), {"results": [], "events": []}, [], [], {}, self.answer, dict(BEAT)

    def send(self, body, ts=None, nonce=None, key=KEY, sig=None, head="POST /bridge/sync", method="POST", path="/bridge/sync", ip=None):
        ts, nonce = str(int(time.time()) if ts is None else ts), nonce or secrets.token_hex(16)
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        h = {"X-Bridge-Time": ts, "X-Bridge-Nonce": nonce, "X-Bridge-Sign": sig or _mac("req", ts, nonce, head, body, key), "Content-Type": "application/json"}
        r = self.c.open(path, method=method, data=body, headers={**h, **({"X-Forwarded-For": ip} if ip else {})})
        r.nonce = nonce
        return r

    def step(self, **more):
        out, self.out = self.out, {"results": [], "events": []}
        r = self.send({"beat": self.beat, **out, **more})
        assert r.status_code == 200, r.status_code
        assert hmac.compare_digest(_mac("resp", r.headers["X-Bridge-Time"], r.nonce, "200", r.data), r.headers["X-Bridge-Sign"])
        d = json.loads(r.data)
        self.acks += d["acks"]
        for m in d["cmds"]:
            self.got.append(m)
            a = self.act(m)
            if a is not None:
                self.out["results"].append({"id": m["id"], "ok": True, "data": a})
        return d

    def answer(self, m):
        k = m["req_key"]
        if m["kind"] == "submit":
            self.book[k] = row(k, status="filled", filled=m["qty"], amt=m["qty"] * m["price_c"], **{x: m[x] for x in ("code", "side", "qty", "price_c")})
            return {"row": self.book[k]}
        if m["kind"] == "query":
            return {"row": self.book.get(k)}
        if m["kind"] == "cancel":
            self.book[k] = {**self.book[k], "status": "cancelled", "v": self.book[k]["v"] + 1}
            return {"row": self.book[k]}
        return {"rows": list(self.book.values())} if m["kind"] == "orders" else {"gone": k not in self.book}


def row(k, **kw):
    return {"req_key": k, "day": DAY, "v": 1, "no": "B" + hashlib.md5(k.encode()).hexdigest()[:6], "status": "accepted", "code": "2330", "side": "buy", "qty": 1000, "price_c": 5000,
            "filled": 0, "amt": 0, "why": "", "told_v": 0, "ext": False, **kw}


@pytest.fixture()
def ex(site):
    e = Exec()
    e.step()
    return e


class _Run:
    """背景讓執行端一直來拿指令。"""
    def __init__(self, e):
        self.e, self.stop = e, threading.Event()

    def __enter__(self):
        def go():
            while not self.stop.is_set():
                self.e.step()
                time.sleep(0.05)
        self.t = threading.Thread(target=go, daemon=True)
        self.t.start()

    def __exit__(self, *a):
        self.stop.set()
        self.t.join(5)


def O(k="s:1", **kw):       # noqa: E743
    return {"req_key": k, "code": "2330", "side": "buy", "qty": 1000, "price_c": 5000, "pin": "123456", **kw}


def test_order_is_not_handed_out_when_the_site_says_no(ex):
    """全部停止或設定改了：還在佇列裡的不交出去，而且明確是「沒送」。檢查出錯也不交。"""
    def boom(k):
        raise RuntimeError
    for i, f in enumerate((lambda k: False, boom)):
        tb.on_hand(f)
        with _Run(ex), pytest.raises(tb.NotSent):
            tb.submit(O(f"s:no{i}"))
    assert not [m for m in ex.got if m["kind"] == "submit"]
    tb.on_hand(lambda k: True)
    with _Run(ex):
        assert tb.submit(O("s:yes"))["status"] in ("accepted", "filled")


def test_command_written_straight_into_the_database_is_not_handed_out(ex, monkeypatch):
    said = []
    monkeypatch.setattr(ta, "_notify", said.append)
    now = int(time.time())
    body = json.dumps({"code": "2330", "side": "buy", "qty": 499000, "price_c": 5000, "pin": ""})
    with tb._conn() as c:
        c.execute("INSERT INTO trading_bridge_cmd (id, uniq, kind, req_key, body, state, made, until_at, mac) VALUES ('f1','submit:f','submit','f',?,'new',?,?,'')", (body, now, now + 60))
    assert ex.step()["cmds"] == [] and len(said) == 1
    cid = tb._put("submit", "s:9", {"code": "2330", "side": "buy", "qty": 1000, "price_c": 5000, "pin": ""})
    with tb._conn() as c:
        c.execute("UPDATE trading_bridge_cmd SET body=? WHERE id=?", (body, cid))
    assert ex.step()["cmds"] == [] and len(said) == 2, "改過內容的也不交"


def test_open_page_keeps_its_quotes(ex, monkeypatch):
    tb.watch(["2330"])
    end = dict(tb._watch)
    tb.keep()
    assert tb._watch == end, "30 秒內不重做"
    real = time.time
    monkeypatch.setattr(tb.time, "time", lambda: real() + 400)
    tb.keep()
    assert tb._watch["2330"] > end["2330"]


def test_audit_point_tells_when_a_row_is_gone(ex):
    for i in range(3):
        assert ta.audit("t", "", result="ok", reason=str(i))
    a = ex.step()["audit"]
    assert a["kept"] and a["n"] >= 3
    assert ta.audit_point({"n": a["n"], "h": a["h"]})["kept"]
    assert not ta.audit_point({"n": a["n"], "h": "0" * 64})["kept"] and not ta.audit_point({"n": a["n"] + 1, "h": a["h"]})["kept"]
    assert ta.audit_point({"n": "1", "h": None})["kept"], "格式不對就當成沒帶"


# ── 身分與防重放 ──

def test_absent_without_key(site, monkeypatch):
    e = Exec()
    for bad in ("", "short", "x" * 31):
        monkeypatch.setenv("TRADING_BRIDGE_KEY", bad)
        assert not tb.enabled() and e.send({}, key=bad or "x").status_code == 404
        assert tb.quote("2330") is None and tb.account() is None and tb.pending() == [] and tb.health()["on"] is False
        with pytest.raises(tb.NotSent):
            tb.submit(O())
    monkeypatch.setenv("TRADING_BRIDGE_KEY", KEY)
    monkeypatch.setenv("TRADING_ENABLED", "0")
    assert e.send({}).status_code == 404


def test_every_bad_request_gets_the_same_404(site, monkeypatch):
    e = Exec()
    now = int(time.time())
    good = e.send({"beat": BEAT}, nonce="a" * 32)
    assert good.status_code == 200 and good.headers["Cache-Control"] == "no-store"
    bad = [e.send({"beat": BEAT}, nonce="a" * 32),                                   # 同一個請求再送一次
           e.send({}, ts=now - 61), e.send({}, ts=now + 62),                         # 時間差太多
           e.send({}, key="w" * 40), e.send({}, sig="0" * 64), e.send({}, sig="x"),  # 簽章不對
           e.send({}, head="GET /bridge/sync"), e.send({}, head="POST /other"),      # 簽的是別的方法或路徑
           e.send({}, nonce="short"), e.send(b""), e.send({"x": "y" * tb.BODY_MAX}),
           e.send({}, path="/bridge/sync?x=1"), e.c.get("/bridge/sync"), e.c.post("/bridge/sync"), e.c.options("/bridge/sync"), e.c.delete("/bridge/sync")]
    assert {(r.status_code, r.data, r.headers["Cache-Control"]) for r in bad} == {(404, b"Not Found", "no-store")}
    n = tb.ta._one("SELECT COUNT(*) AS n FROM trading_bridge_nonce")["n"]
    assert n == 1, "驗證沒過的請求不寫資料庫"


def test_tampered_body_is_refused(site):
    e = Exec()
    ts, nonce = str(int(time.time())), "b" * 32
    sig = _mac("req", ts, nonce, "POST /bridge/sync", b'{"beat":{}}')
    assert e.send(b'{"beat":{"halted":false}}', ts=ts, nonce=nonce, sig=sig).status_code == 404
    assert tb.health()["alive"] is False


def test_repeated_failures_are_throttled_per_source(site):
    e = Exec()
    for _ in range(20):
        assert e.send({}, key="w" * 40, ip="203.0.113.9").status_code == 404
    assert e.send({}, ip="203.0.113.9").status_code == 404
    assert e.send({}, ip="203.0.113.10").status_code == 200, "別的來源不受影響"
    assert tb.throttled("203.0.113.9") and not tb.throttled("203.0.113.9", now=time.time() + 301)


def test_nonce_table_is_cleaned(site):
    e = Exec()
    e.step()
    with tb._conn() as c:
        c.execute("UPDATE trading_bridge_nonce SET at=at-1000")
    tb._clean["at"] = 0
    e.step()
    assert ta._one("SELECT COUNT(*) AS n FROM trading_bridge_nonce")["n"] == 1


# ── 指令 ──

def test_submit_round_trip_and_pin_is_not_kept(ex):
    with _Run(ex):
        r = tb.submit(O())
        assert (r["status"], r["filled"], r["amt"], r["code"], r["side"], r["qty"], r["price_c"]) == ("filled", 1000, 5_000_000, "2330", "buy", 1000, 5000)
        assert tb.query("s:1")["no"] == r["no"] and tb.query("s:none") is None
        assert [x["req_key"] for x in tb.orders()] == ["s:1"]
    sub = [m for m in ex.got if m["kind"] == "submit"]
    assert len(sub) == 1 and sub[0]["pin"] == "123456" and sub[0]["until"] - sub[0]["made"] <= 8
    with tb._conn() as c:
        assert "123456" not in str([dict(x) for x in c.execute("SELECT * FROM trading_bridge_cmd").fetchall()])
    assert tb.pending() == []


def test_pin_never_touches_the_database_even_while_queued(ex):
    """半自動 6 位數：從排進佇列到交出去的那段時間，資料庫裡都不該有它；交出的指令仍帶著它。"""
    res = {}

    def go():
        try:
            res["r"] = tb.submit(O("s:pin"))
        except Exception as e:                    # noqa: BLE001
            res["e"] = repr(e)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    row = None
    for _ in range(100):                          # 等指令進佇列（還沒被執行端領走）
        with tb._conn() as c:
            row = c.execute("SELECT body, state FROM trading_bridge_cmd WHERE uniq='submit:s:pin'").fetchone()
        if row:
            break
        time.sleep(0.02)
    assert row is not None and row["state"] == "new"
    assert "123456" not in str(row["body"]), "排隊中的指令內容不含 6 位數"
    with tb._conn() as c:                         # 整張表、任何欄位都不該出現
        assert "123456" not in str([dict(x) for x in c.execute("SELECT * FROM trading_bridge_cmd").fetchall()])
    with _Run(ex):                                # 讓執行端來拿：交出的指令才帶 6 位數
        t.join(6)
    assert "e" not in res and res["r"]["status"] == "filled"
    sub = [m for m in ex.got if m["kind"] == "submit" and m["req_key"] == "s:pin"]
    assert sub and sub[0]["pin"] == "123456"


def test_full_auto_submit_carries_an_empty_pin(ex):
    """全自動不帶 6 位數：交出的指令仍有 pin 欄位（空字串），wire 格式和半自動一致。"""
    with _Run(ex):
        tb.submit(O("s:auto", pin=""))
    sub = [m for m in ex.got if m["kind"] == "submit" and m["req_key"] == "s:auto"]
    assert sub and sub[0]["pin"] == "" and "pin" in sub[0]


def test_same_req_key_is_handed_out_once(ex):
    with _Run(ex):
        a, b = tb.submit(O()), tb.submit(O(qty=2000))
    assert a == b and sum(m["kind"] == "submit" for m in ex.got) == 1


def test_no_result_is_unknown_and_never_sent_again(ex, monkeypatch):
    """領走之後沒有回報（執行端當掉、回應在路上遺失）：結果不明，之後只能查。"""
    monkeypatch.setattr(tb, "WAIT", 2.0)
    ex.act = lambda m: None if m["kind"] == "submit" else ex.answer(m)
    with _Run(ex):
        with pytest.raises(tb.NoReply) as e:
            tb.submit(O())
        assert not isinstance(e.value, tb.NotSent)
        assert [(p["kind"], p["state"]) for p in tb.pending()] == [("submit", "taken")]
        with pytest.raises(tb.NoReply):
            tb.submit(O())
        assert sum(m["kind"] == "submit" for m in ex.got) == 1
        assert tb.query("s:1") is None
        assert tb.void("s:1") is True, "執行端確定從來沒送到券商"
        with pytest.raises(tb.NoReply):
            tb.submit(O())
    assert sum(m["kind"] == "submit" for m in ex.got) == 1 and tb.pending() == []


def test_site_restart_keeps_queue_state(ex, monkeypatch):
    monkeypatch.setattr(tb, "WAIT", 1.0)
    ex.act = lambda m: None
    with _Run(ex), pytest.raises(tb.NoReply):
        tb.submit(O())
    tb._beat.clear()                       # 網站重啟：記憶體沒了，資料庫還在
    tb._ready["ok"] = False
    with pytest.raises(tb.NotSent):
        tb.submit(O("s:2"))
    ex.act = ex.answer
    n = len(ex.got)
    ex.step()
    assert len(ex.got) == n, "重啟後不會把領過的指令再交出去"
    ex.out["events"] = [{"eid": "e1", "row": row("s:1", status="filled", filled=1000, amt=5_000_000)}]
    ex.step()
    assert ta._one("SELECT status FROM trading_bridge_orders WHERE req_key='s:1'")["status"] == "filled"


def test_void_before_pickup_and_not_sent_when_nobody_comes(ex, monkeypatch):
    monkeypatch.setattr(tb, "WAIT", 0.6)
    with pytest.raises(tb.NotSent):
        tb.submit(O())                     # 沒有人來拿：直接作廢，之後也不會被領走
    assert tb.void("s:1") is True and tb.void("s:never") is True
    ex.step()
    assert ex.got == []
    with pytest.raises(tb.NoReply):
        tb.submit(O("s:never"))


def test_void_is_refused_when_executor_cannot_be_sure(ex):
    with _Run(ex):
        tb.submit(O())
        assert tb.void("s:1") is False


@pytest.mark.parametrize("change,why", [({"halted": True, "why": "站主停止"}, "停止中"), ({"read_only": True}, "唯讀"), ({"broker": {"ok": False}}, "券商"),
                                        ({"recon": {"ok": False}}, "核對"), ({"halted": None}, "")])
def test_executor_state_blocks_submit(ex, change, why):
    ex.beat = {**BEAT, **change}
    if change.get("halted", 0) is None:
        ex.beat.pop("halted")              # 沒說有沒有停止＝當成停止
        why = "停止中"
    ex.step()
    with pytest.raises(tb.NotSent) as e:
        tb.submit(O())
    assert why in e.value.why
    ex.step()
    assert not ex.got


def test_offline_and_clock_skew_block_submit(ex):
    now = time.time()
    assert tb.why_not() == "" and tb.why_not(now + 11) == "執行端沒有連線"
    ex.send({"beat": BEAT}, ts=int(now) - 40)
    assert abs(tb.health()["skew"] - 40) < 3 and "時鐘" in tb.why_not()


def test_rejected_locally_carries_reason_and_wrong_row_is_not_trusted(ex):
    ex.act = lambda m: {"row": row(m["req_key"], status="rejected", no="", why="超過執行端的單筆上限")}
    with _Run(ex):
        r = tb.submit(O())
        assert r["status"] == "rejected" and "單筆" in r["why"]
        ex.act = lambda m: {"row": row("s:other", status="filled", filled=1000, amt=5_000_000)}
        with pytest.raises(tb.NoReply):
            tb.submit(O("s:3"))
        ex.act = lambda m: {"row": row(m["req_key"], status="unknown")}
        with pytest.raises(tb.NoReply):
            tb.submit(O("s:4"))


def test_cancel_and_old_orders_in_list(ex):
    ex.act = lambda m: {"row": row(m["req_key"])} if m["kind"] == "submit" else ex.answer(m)
    ex.book["s:1"] = row("s:1")
    with _Run(ex):
        tb.submit(O())
        assert tb.cancel("s:1")["status"] == "cancelled"
        ex.out["events"].append({"eid": "old", "row": row("s:old", day="2026-01-05", status="filled", filled=1000, amt=5_000_000)})
        time.sleep(0.3)
        ex.book["ext:77"] = row("ext:77", ext=True)
        got = {r["req_key"]: r["ext"] for r in tb.orders()}
    assert got == {"s:old": False, "s:1": False, "ext:77": True}
    assert ta._one("SELECT 1 AS x FROM trading_bridge_orders WHERE req_key='ext:77'") is None


# ── 回報 ──

def test_reports_out_of_order_duplicated_and_late(ex):
    seen = []
    tb.on_report(lambda r: seen.append((r["status"], r["filled"], r["amt"])))
    ev = [row("s:9", v=1), row("s:9", v=2, status="partial", filled=300, amt=1_500_000), row("s:9", v=3, status="partial", filled=700, amt=3_490_000),
          row("s:9", v=4, status="cancelled", filled=700, amt=3_490_000)]
    import itertools
    for n, p in enumerate(itertools.permutations(ev)):
        k = f"s:p{n}"
        for x in p + p[:2]:
            ex.out["events"].append({"eid": secrets.token_hex(4), "row": {**x, "req_key": k}})
        ex.step()
        r = ta._one("SELECT * FROM trading_bridge_orders WHERE req_key=?", (k,))
        assert (r["status"], r["filled"], r["amt"]) == ("cancelled", 700, 3_490_000), p
    assert set(seen) == {("cancelled", 700, 3_490_000)} and len(seen) == 24
    assert len(ex.acks) == 24 * 6


def test_merge_never_loses_fills():
    a, b = row("k", v=5, status="cancelled", filled=0), row("k", v=3, status="partial", filled=200, amt=1_000_000)
    assert tb.merge(a, b) == tb.merge(b, a) and tb.merge(a, b)["filled"] == 200 and tb.merge(a, b)["status"] == "cancelled"
    assert tb.merge(row("k", status="cancelled"), row("k", v=2, filled=1000, amt=5_000_000, status="partial"))["status"] == "filled"


def test_callback_failure_is_retried_and_told_flag(ex):
    n = {"n": 0}

    def cb(r):
        n["n"] += 1
        if n["n"] == 1:
            raise RuntimeError("資料庫剛好斷線")
        n["row"] = r
    tb.on_report(cb)
    ex.out["events"] = [{"eid": "e", "row": row("s:1", v=7, status="filled", filled=1000, amt=5_000_000, told_v=7)}]
    ex.step()
    ex.step()
    ex.step()
    assert n["n"] == 2 and n["row"]["told"] is True


def test_callback_can_ask_to_be_called_later(ex):
    got = []
    tb.on_report(lambda r: got.append(r["filled"]) or len(got) > 1)
    ex.out["events"] = [{"eid": "e", "row": row("s:1", status="filled", filled=1000, amt=5_000_000)}]
    for _ in range(4):
        ex.step()
    assert got == [1000, 1000]


def test_answers_are_never_older_than_reports(ex):
    """送單的回覆是「已收單」，但成交回報先到了：呼叫端拿到的要是成交後的狀態。"""
    def act(m):
        ex.out["events"].append({"eid": "f", "row": row("s:1", v=5, status="partial", filled=300, amt=1_500_000)})
        return {"row": row("s:1", v=1)} if m["kind"] != "orders" else {"rows": [row("s:1", v=1)]}
    ex.act = act
    with _Run(ex):
        tb.submit(O())
        time.sleep(0.2)
        for r in (tb.submit(O()), tb.query("s:1"), tb.cancel("s:1"), tb.orders()[0]):
            assert (r["status"], r["filled"]) == ("partial", 300)


def test_malformed_reports_are_dropped_not_stored(ex):
    bad = [row("s:1", qty="1000"), row("s:1", status="ok"), row("s:1", side="short"), row("s:1", filled=-1), row("bad key"), row("s:1", code="<b>"), None, "x"]
    ex.out["events"] = [{"eid": str(i), "row": b} for i, b in enumerate(bad)]
    ex.step()
    assert ta._one("SELECT COUNT(*) AS n FROM trading_bridge_orders")["n"] == 0


# ── 帳務、報價 ──

ACC = {"at": int(time.time()), "cash": 123456, "positions": [{"code": "2330", "qty": 1000, "odd": 5, "tradable": 1000, "account": "9809268", "name": "王小明"}],
       "unrealized": None, "realized": [{"code": "1101", "qty": 1000, "pnl": -203, "start": "20261230", "end": "20261230"}], "settle": [{"day": "2026-12-31", "pay_day": "", "amount": None}],
       "missing": ["unrealized"], "personal_id": "A123456789", "manual": {"label": "國泰（手動登錄，不是券商回報）", "at": 5, "positions": [{"code": "0050", "qty": 10, "cost": 1500}]}}


def test_account_snapshot_keeps_only_known_fields_and_marks_age(ex):
    assert tb.account() is None
    now = int(time.time())
    ex.step(account={**ACC, "at": now})
    ex.step(account={**ACC, "at": now - 50, "cash": 1})           # 晚到的舊快照不能蓋掉新的
    a = tb.account(now=now + 10)
    assert a["cash"] == 123456 and a["age"] == 10 and a["stale"] is False and a["unrealized"] is None and a["missing"] == ["unrealized"]
    assert a["settle"][0]["amount"] is None and "手動登錄" in a["manual"]["label"]
    assert tb.account(now=now + 181)["stale"] is True
    raw = ta._one("SELECT body FROM trading_bridge_kv WHERE k='account:test'")["body"]
    assert "A123456789" not in raw and "9809268" not in raw and "王小明" not in raw


def Q(at=None, **k):
    return {"at": time.time() if at is None else at, "last": 1085.5, "open": 1080, "high": 1090, "low": 1075, "prev": 1070, "up": 1175, "down": 963, "vol": 8123,
            "bids": [[1085, 12], [1080, 5]], "asks": [[1090, 9]], "trial": False, **k}


def test_quote_only_for_watched_codes_and_marks_stale(ex):
    now = time.time()
    assert tb.quote("2330") is None
    assert tb.watch(["2330", "2330", "bad!", "00981a"] + [str(1000 + i) for i in range(60)])[:2] == ["2330", "00981A"] and len(tb._watch) == tb.WATCH_MAX
    tb.watch(["2330"])
    assert ex.step(quotes={"2330": Q(now), "9999": Q(now)})["watch"] == ["2330"]
    q = tb.quote("2330", now=now)
    assert q["last"] == 1085.5 and q["bids"][0] == [1085, 12] and q["stale"] is False and tb.quote("9999") is None
    ex.step(quotes={"2330": Q(now - 5, last=1)})
    assert tb.quote("2330")["last"] == 1085.5, "晚到的舊報價不能蓋掉新的"
    assert tb.quote("2330", now=now + 11)["stale"] is True
    tb._watch["2330"] = now - 1                  # 沒有人在看
    assert ex.step()["watch"] == [] and tb.quote("2330") is None


def test_quote_stays_in_memory_only(ex, caplog):
    """報價不寫資料庫、不進共用快取、不進日誌。"""
    caplog.set_level("DEBUG")
    tb.watch(["2330"])
    c, _ = _unlocked_owner()
    ex.step(quotes={"2330": Q(last=7654.25)})
    r = _get(c, "/api/trading/live")
    assert r.status_code == 200 and r.get_json()["quotes"]["2330"]["last"] == 7654.25
    with tb._conn() as k:
        from state_store import USE_PG
        names = [x["name"] for x in k.execute("SELECT table_name AS name FROM information_schema.tables WHERE table_schema='public'" if USE_PG
                                              else "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        assert len(names) > 5
        for t in names:
            assert "7654.25" not in str([tuple(dict(x).values()) for x in k.execute(f'SELECT * FROM "{t}"').fetchall()]), t
    assert "7654.25" not in caplog.text and "7654.25" not in str(protect._cache) and "7654.25" not in str(last_good._mem)
    for p in ("/api/trading/live", "/api/trading/watch", tb.PATH):
        assert protect._ttl(p) is None and p not in last_good.KEEP and p not in protect.MEMBER_GET_RULES


# ── 隔離：會員、未登入、沒解鎖都拿不到 ──

def _unlocked_owner():
    c = _client()
    seed, _ = _enroll(c)
    assert _post(c, "/api/trading/unlock", {"code": _next_code(seed)}).status_code == 200
    return c, seed


def test_only_unlocked_owner_sees_broker_data(ex):
    owner, _ = _unlocked_owner()
    tb.watch(["2330"])
    ex.step(quotes={"2330": Q()}, account={**ACC, "at": int(time.time())})
    d = _get(owner, "/api/trading/live").get_json()
    assert d["quotes"]["2330"]["last"] == 1085.5 and d["account"]["cash"] == 123456 and d["health"]["alive"]
    assert _post(owner, "/api/trading/watch", {"codes": ["2317"]}).get_json()["codes"] == ["2317", "2330"], "持股會自動加上"
    tb.watch(["2330"])
    ex.step(quotes={"2330": Q()})
    member, anon, locked = _client(sub="222222222222222222222", email="member@example.com", admin=False), A.app.test_client(), _client()
    half = _client(admin=False)                # 站主 Google 登入了，但沒有後台登入
    for who, c in (("會員", member), ("未登入", anon), ("站主未解鎖", locked), ("站主沒有後台登入", half)):
        for r in (_get(c, "/api/trading/live"), _post(c, "/api/trading/watch", {"codes": ["2330"]}), _get(c, "/bridge/sync"), _post(c, "/bridge/sync", {}),
                  _get(c, "/api/trading/desk"), _get(c, "/api/trading/live?x=1")):
            assert r.status_code in (401, 403, 404), (who, r.status_code)
            assert "no-store" in r.headers.get("Cache-Control", ""), who
            assert not re.search(r"1085\.5|123456|2330|測試券商", r.get_data(as_text=True)), who
    assert sorted(tb._watch) == ["2330"], "沒有權限的人不能改訂閱"


def test_member_market_pages_do_not_carry_broker_data(ex):
    """會員平常用的端點不會出現券商資料。"""
    tb.watch(["2330"])
    ex.step(quotes={"2330": Q(last=7654.25)}, account={**ACC, "at": int(time.time()), "cash": 87654321})
    m = _client(sub="222222222222222222222", email="member@example.com", admin=False)
    for p in ("/api/me", "/api/my/watchlist", "/api/my/notifications", "/api/my/export", "/api/quote_status"):
        r = _get(m, p)
        assert "7654.25" not in r.get_data(as_text=True) and "87654321" not in r.get_data(as_text=True), p


ALLOWED = {"trading_bridge.py", "order_desk.py", "scheduled_jobs.py"}


def _may(path):
    return path in ALLOWED or re.fullmatch(r"routes/trading\w*\.py", path)


def test_only_trading_modules_may_touch_the_bridge():
    """硬性規則：只有下單相關模組可以匯入 trading_bridge 或讀它的表；行情、掃描、會員、告警一律不可。"""
    files = [os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True)]
    files = [f.replace(os.sep, "/") for f in files if not f.startswith(("tests", "."))]
    assert {"realtime.py", "data_fetcher.py", "scanner.py", "members.py", "routes/market.py", "routes/research.py", "routes/public.py", "price_alerts.py"} <= set(files)
    bad, users = [], set()
    for f in files:
        for n in ast.walk(ast.parse(open(os.path.join(ROOT, f), encoding="utf-8").read())):
            names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] + [f"{n.module or ''}.{a.name}" for a in n.names] if isinstance(n, ast.ImportFrom) else []
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and not n.value.startswith("routes."):
                names += re.findall(r"trading_bridge\w*", n.value)          # importlib、sys.modules、SQL 表名
            hit = [x for x in names if x.split(".")[0].startswith("trading_bridge")]
            if hit:
                users.add(f)
                if not _may(f):
                    bad.append((f, n.lineno, hit))
            if any(x.split(".")[0] == "order_desk" for x in names if isinstance(n, (ast.Import, ast.ImportFrom))) and not _may(f):
                bad.append((f, n.lineno, "order_desk"))
    assert not bad, bad
    assert {"trading_bridge.py", "routes/trading_bridge.py"} <= users, "掃描器有真的看到引用"


def test_bridge_does_not_feed_shared_caches():
    src = open(os.path.join(ROOT, "trading_bridge.py"), encoding="utf-8").read() + open(os.path.join(ROOT, "routes/trading_bridge.py"), encoding="utf-8").read()
    mods = {a.name.split(".")[0] for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {
        n.module.split(".")[0] for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
    assert not mods & {"protect", "last_good", "req_budget", "realtime", "data_fetcher", "live_quote", "state_store"}, mods


def test_no_reserved_words_or_percent_in_sql():
    src = open(os.path.join(ROOT, "trading_bridge.py"), encoding="utf-8").read()
    sql = [n.value for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE)\b", n.value)]
    assert len(sql) > 10 and not [s for s in sql if "%" in s]
    cols = set(re.findall(r"(\w+) (?:TEXT|BIGINT)", tb._DDL))
    assert not cols & {"user", "order", "group", "limit", "offset", "table", "end", "desc", "asc", "all", "when", "then", "to", "from", "check", "column", "default", "references"}


def _as(ex, env):
    ex.beat = {**BEAT, "broker": {**BEAT["broker"], "env": env}}


def test_wrong_environment_gets_no_orders_and_loses_no_reports(ex, monkeypatch):
    """12/31：網站開正式、執行端卻接測試（或反過來）：不交指令，也不收它的回報；接對了才繼續。"""
    monkeypatch.setenv("TRADING_LIVE", "1")
    monkeypatch.setattr(tb, "_hand", lambda k: True)
    cid = tb._put("orders", ttl=30)
    _as(ex, "test")
    now = int(time.time())
    d = ex.step(account={**ACC, "at": now})
    assert d["cmds"] == [] == d["acks"] and "測試環境" in tb.why_not() and "正式環境" in tb.why_not() and tb.account() is None
    _as(ex, "")
    ex.step()
    assert "沒有說明環境" in tb.why_not()
    _as(ex, "prod")
    d = ex.step(account={**ACC, "at": now})
    assert [m["id"] for m in d["cmds"]] == [cid] and tb.why_not() == "" and tb.account()["cash"] == 123456
    monkeypatch.setenv("TRADING_LIVE", "test")
    assert tb.account() is None, "正式帳戶的數字不能出現在測試環境"


def test_orders_queued_before_the_switch_are_never_handed_over(ex, monkeypatch):
    told = []
    monkeypatch.setattr(ta, "_notify", lambda *a, **k: told.append(a))
    monkeypatch.setattr(tb, "_hand", lambda k: True)
    monkeypatch.setenv("TRADING_LIVE", "test")
    tb._put("submit", "k" * 24, {"code": "1001"}, ttl=30)
    monkeypatch.setenv("TRADING_LIVE", "1")
    _as(ex, "prod")
    ex.step()
    assert ex.step()["cmds"] == [] and tb.pending() == [] and not told


def test_old_table_gets_the_environment_column(ex):
    with ta._store()._conn() as c:
        c.execute("DROP TABLE trading_bridge_orders")
        c.execute("CREATE TABLE trading_bridge_orders (req_key TEXT PRIMARY KEY, day TEXT)")
        c.execute("INSERT INTO trading_bridge_orders (req_key, day) VALUES ('a','2026-12-31')")
    tb._add_env()
    tb._add_env()
    assert ta._one("SELECT env FROM trading_bridge_orders WHERE req_key='a'")["env"] == "test"
    with ta._store()._conn() as c:
        c.execute("DROP TABLE trading_bridge_orders")
    tb._ready["ok"] = False
    assert tb.ensure()
