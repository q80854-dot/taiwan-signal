"""12/30 盤中即時報價：每個人用自己的富果帳戶、瀏覽器直連。後端只管開關與安全標頭，行情與金鑰都不經過伺服器。
瀏覽器行為（連線、換頁、斷線、錯誤碼、舊資料、登出刪金鑰）在 tests/live_quote_page_1230.py，協定模擬在 tests/fugle_sim.py。"""
import json
import pathlib
import re
import threading
import time

import pytest

import live_quote
import members
from tests.test_kline_drawings_1226 import H, two  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSP = "Content-Security-Policy"


@pytest.fixture(autouse=True)
def _off():
    members._store().set_meta(live_quote.KEY, "off")
    yield
    members._store().set_meta(live_quote.KEY, "off")


def test_off_by_default_and_fail_closed(two, monkeypatch):  # noqa: F811
    _, c = two[0]
    assert c.get("/api/me").get_json()["live"] == ""
    assert "fugle" not in c.get("/").headers[CSP]
    members._store().set_meta(live_quote.KEY, "everything")          # 看不懂的值當成關閉
    assert live_quote.mode() == "off"

    class Bad:
        def get_meta(self, *a):
            raise RuntimeError("db")
    with monkeypatch.context() as m:
        m.setattr(members, "_store", lambda: Bad())
        assert live_quote.mode() == "off" and live_quote.url_for(True, True) == ""


def test_all_opens_members_only_on_the_page(two):  # noqa: F811
    _, c = two[0]
    members._store().set_meta(live_quote.KEY, "all")
    assert c.get("/api/me").get_json()["live"] == live_quote.WS
    h = c.get("/").headers[CSP]
    assert "connect-src 'self' wss://api.fugle.tw;" in h and h.count("fugle") == 1
    assert "fugle" not in (c.get("/legal").headers.get(CSP) or "")  # 其他頁面不放寬
    import app
    out = app.app.test_client()
    assert "fugle" not in (out.get("/").headers.get(CSP) or "") and not out.get("/api/me").get_json().get("live")


def test_owner_mode_is_not_for_members(two):  # noqa: F811
    _, c = two[0]
    members._store().set_meta(live_quote.KEY, "owner")
    assert c.get("/api/me").get_json()["live"] == "" and "fugle" not in c.get("/").headers[CSP]
    assert live_quote.url_for(True, True) == live_quote.WS


def test_only_the_owner_can_switch(two, monkeypatch):  # noqa: F811
    _, c = two[0]
    assert c.post("/api/admin/live_quote", json={"mode": "all"}, headers=H).status_code == 403 and live_quote.mode() == "off"
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    import app
    with app.app.test_request_context("/api/admin/live_quote", method="POST", json={"mode": "x"}, headers=H):
        assert live_quote.admin_live_quote.__wrapped__.__wrapped__()[1] == 400
    with app.app.test_request_context("/api/admin/live_quote", method="POST", json={"mode": "all"}):
        assert live_quote.admin_live_quote.__wrapped__.__wrapped__()[1] == 403
    with app.app.test_request_context("/api/admin/live_quote", method="POST", json={"mode": "all"}, headers=H):
        assert live_quote.admin_live_quote.__wrapped__.__wrapped__().get_json()["mode"] == "all"


def test_production_always_uses_the_real_address(monkeypatch):
    monkeypatch.setenv("LIVE_WS_URL", "ws://127.0.0.1:1/x")
    assert live_quote.url().startswith("ws://127")
    monkeypatch.setattr(members, "_in_production", lambda: True)
    assert live_quote.url() == live_quote.WS


def test_key_never_goes_to_this_site():
    """金鑰只出現在送給富果的認證訊息和這台裝置的儲存空間；模組裡沒有任何送回本站的請求。"""
    js = (ROOT / "templates/dashboard/48-live-quote.js").read_text(encoding="utf-8")
    assert not re.search(r"fetch\(|sendBeacon|XMLHttpRequest|/api/", js) and js.count("apikey:_lv.k") == 1
    for f in ("live_quote.py", "members.py", "app.py"):
        assert "apikey" not in (ROOT / f).read_text(encoding="utf-8").lower()


def test_fifteen_members_at_once():
    """15 人同時連線、各訂 5 個、每秒推播：全部收到、沒有互相影響（模擬伺服器；本站伺服器不在這條路上）。"""
    ws = pytest.importorskip("websockets.sync.client")
    from tests.fugle_sim import Sim, aggregate
    s = Sim({f"K{i}": 5 for i in range(15)}, conns=1)
    got, errs, ready = {}, [], threading.Barrier(16)

    def one(i):
        try:
            with ws.connect(s.url) as w:
                w.send(json.dumps({"event": "auth", "data": {"apikey": f"K{i}"}}))
                assert json.loads(w.recv())["event"] == "authenticated"
                for n in range(6):                              # 第 6 個超過方案上限
                    w.send(json.dumps({"event": "subscribe", "data": {"channel": "aggregates", "symbol": f"900{n + 1}"}}))
                ev = [json.loads(w.recv(timeout=10)) for _ in range(11)]
                assert [e["event"] for e in ev].count("snapshot") == 5 and ev[-1]["code"] == 1001
                ready.wait(20)
                got[i] = [json.loads(w.recv(timeout=10))["data"]["lastUpdated"] for _ in range(20)]
        except Exception as e:
            errs.append(repr(e))
            ready.abort()
    T = [threading.Thread(target=one, args=(i,)) for i in range(15)]
    [t.start() for t in T]
    ready.wait(20)
    t0 = time.time()
    for n in range(20):
        assert s.push("aggregates", aggregate("9001", n)) == 15
    [t.join(20) for t in T]
    s.close()
    assert not errs and len(got) == 15 and s.peak == 15 and time.time() - t0 < 10
    assert all(v == sorted(v) and len(set(v)) == 20 for v in got.values())
