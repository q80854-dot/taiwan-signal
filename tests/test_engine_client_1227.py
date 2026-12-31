"""資料引擎階段 3：共用抓取入口。用本機的小伺服器實際走一次網路，不用替身。"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from engine import client

_REAL_SEND = requests.adapters.HTTPAdapter.send       # conftest 在每個測試裡擋掉對外連線；這裡只連本機的測試伺服器

ROWS = [{"Code": str(i), "Name": "公司"} for i in range(2000)]
BODY = json.dumps(ROWS, ensure_ascii=False).encode()


@pytest.fixture
def srv(monkeypatch):
    hits = []

    def send(self, req, **k):
        assert req.url.startswith("http://127.0.0.1:"), "測試只能連本機"
        return _REAL_SEND(self, req, **k)
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body=b"[]", ctype="application/json", **hd):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            for k, v in hd.items():
                self.send_header(k.replace("_", "-"), v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            hits.append(self.path)
            p = self.path
            try:
                if p.startswith("/ok"):
                    self._send(200, BODY)
                elif p == "/slow-share":
                    time.sleep(0.3); self._send(200, BODY)
                elif p == "/403":
                    self._send(403)
                elif p == "/307":
                    self._send(307)
                elif p == "/429":
                    self._send(429, Retry_After="7")
                elif p == "/503":
                    self._send(503)
                elif p == "/challenge":
                    self._send(200, b"<html>Just a moment... cf-chl</html>", "text/html")
                elif p == "/garbage":
                    self._send(200, b"\xff\xfe not json")
                elif p == "/drip":                         # 每次都在讀取逾時內吐一點，整體卻很久
                    self.send_response(200); self.end_headers()
                    for _ in range(100):
                        self.wfile.write(b"x" * 70000); self.wfile.flush(); time.sleep(0.1)
                elif p == "/trickle":                      # 每次只吐一點點：湊不滿一塊也要停得下來
                    self.send_response(200); self.end_headers()
                    for _ in range(60):
                        self.wfile.write(b"x" * 10); self.wfile.flush(); time.sleep(0.05)
                elif p == "/cut":
                    self._send(200, b'[{"Code":')
                elif p == "/empty":
                    self._send(200, b"[]")
                elif p == "/short":
                    self.send_response(200); self.send_header("Content-Length", "100"); self.end_headers()
                    self.wfile.write(b"[1]")
                elif p == "/429-hang":
                    self.send_response(429); self.send_header("Retry-After", "30"); self.send_header("Content-Length", "9")
                    self.end_headers(); self.wfile.flush(); threading.Event().wait(1)
                elif p == "/gzip":
                    import gzip
                    self._send(200, gzip.compress(BODY), Content_Encoding="gzip")
                elif p == "/slow-fail":
                    time.sleep(0.5); self._send(500)
                elif p == "/hang":
                    self.send_response(200); self.send_header("Content-Length", "10"); self.end_headers()
                    self.wfile.write(b"[1"); self.wfile.flush(); threading.Event().wait(2)
            except (BrokenPipeError, ConnectionResetError):
                pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    client.reset()
    yield f"http://127.0.0.1:{s.server_port}", hits
    client.reset()
    s.shutdown(); s.server_close()


def test_same_response_as_requests(srv):
    u, _ = srv
    a, b = requests.get(u + "/ok", timeout=5), client.get(u + "/ok", timeout=5)
    assert isinstance(b, requests.Response)
    assert (a.status_code, a.content, a.text, a.json()) == (b.status_code, b.content, b.text, b.json())
    assert b.json() == ROWS and b.ok


@pytest.mark.parametrize("path", ["/403", "/307", "/challenge"])
def test_refused_stops_that_url_only(srv, path):
    u, hits = srv
    r = client.get(u + path, timeout=5)                    # 第一次照原樣交回，呼叫端看得到狀態碼
    assert r.status_code in (403, 307, 200)
    for _ in range(3):
        with pytest.raises(client.Stopped) as e:
            client.get(u + path, timeout=5, tries=3)
        assert e.value.kind == "refused" and isinstance(e.value, requests.RequestException)
    assert hits.count(path) == 1                           # 沒有再送出去
    assert client.get(u + "/ok", timeout=5).ok


def test_rate_limit_waits_as_told_for_whole_host(srv, monkeypatch):
    u, hits = srv
    assert client.get(u + "/429", timeout=5).status_code == 429
    with pytest.raises(client.Stopped) as e:
        client.get(u + "/ok", timeout=5)
    assert e.value.kind == "limited" and "/ok" not in hits
    real = time.monotonic
    monkeypatch.setattr(client.time, "monotonic", lambda: real() + 7.5)   # 過了對方說的 7 秒
    assert client.get(u + "/ok", timeout=5).ok


def test_plain_5xx_does_not_stop_and_is_not_retried(srv):
    u, hits = srv
    assert client.get(u + "/503", timeout=5, tries=3).status_code == 503
    assert client.get(u + "/503", timeout=5).status_code == 503
    assert hits.count("/503") == 2


def test_retry_after_forms():
    class R:
        headers = {}
    r = R()
    for v, lo, hi in (("", 60, 60), ("5", 5, 5), ("99999", 900, 900), ("0", 1, 1), ("nan", 60, 60), ("壞掉", 60, 60),
                      ("Wed, 21 Oct 2015 07:28:00 GMT", 1, 1)):
        r.headers = {"Retry-After": v}
        assert lo <= client._retry_after(r) <= hi, v


def test_total_time_and_size_are_capped(srv):
    u, _ = srv
    t0 = time.monotonic()
    with pytest.raises(client.Stopped) as e:
        client.get(u + "/drip", timeout=5, total=0.6)
    assert e.value.kind == "deadline" and time.monotonic() - t0 < 2
    with pytest.raises(client.Stopped) as e:
        client.get(u + "/drip", timeout=5, max_bytes=100_000)
    assert e.value.kind == "too_large"


def test_read_timeout_is_not_retried_but_connect_failure_is(srv, monkeypatch):
    u, hits = srv
    waits, me, real = [], threading.get_ident(), time.sleep
    # time.sleep 是全程式共用的：前一個測試的假伺服器執行緒可能還在等，只記自己這條執行緒
    monkeypatch.setattr(client.time, "sleep", lambda s: waits.append(s) if threading.get_ident() == me else real(s))
    with pytest.raises(requests.Timeout):
        client.get(u + "/hang", timeout=(2, 0.3), tries=3)
    assert hits.count("/hang") == 1 and waits == []
    with pytest.raises(requests.ConnectionError):
        client.get("http://127.0.0.1:9/x", timeout=1, tries=3)
    assert waits == [1, 2]                                 # 間隔逐次拉長
    waits.clear()
    with pytest.raises(requests.ConnectionError):
        client.get("http://127.0.0.1:9/x", timeout=1)
    assert waits == []                                     # 預設不重試，請求數和原本一樣


def test_tiny_drips_still_stop_on_time(srv):
    u, _ = srv
    t0 = time.monotonic()
    with pytest.raises(client.Stopped):
        client.get(u + "/trickle", timeout=5, total=0.4)
    assert time.monotonic() - t0 < 1


def test_gzip_and_short_body(srv):
    u, _ = srv
    assert client.get(u + "/gzip", timeout=5).json() == ROWS
    with pytest.raises(requests.exceptions.ChunkedEncodingError):       # 說好 100 個位元組只來 3 個：和 requests 一樣算失敗
        client.get(u + "/short", timeout=5)


def test_rate_limit_is_kept_even_if_body_fails(srv):
    u, hits = srv
    with pytest.raises(requests.ReadTimeout):
        client.get(u + "/429-hang", timeout=(2, 0.2))
    with pytest.raises(client.Stopped) as e:
        client.get(u + "/ok", timeout=5)
    assert e.value.kind == "limited" and "/ok" not in hits


@pytest.mark.parametrize("path", ["/cut", "/empty"])
def test_broken_or_empty_json_is_not_shared(srv, path):
    u, hits = srv
    for _ in range(2):
        client.get(u + path, timeout=5, share=60)
    assert hits.count(path) == 2


def test_waiting_for_same_file_counts_in_total(srv):
    u, _ = srv
    out = []

    def go():
        t = time.monotonic()
        try:
            client.get(u + "/slow-fail", timeout=5, share=60, total=0.7)
        except client.Stopped:
            pass
        out.append(time.monotonic() - t)
    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(out) == 4 and max(out) < 1.5                # 不會一個接一個各自重新計時


def test_garbage_is_left_to_the_parser(srv):
    u, hits = srv
    r = client.get(u + "/garbage", timeout=5, share=60)
    with pytest.raises(ValueError):
        r.json()
    client.get(u + "/garbage", timeout=5, share=60)
    assert hits.count("/garbage") == 2                     # 不像 JSON 的內容不共用


def test_share_single_flight_and_expiry(srv, monkeypatch):
    u, hits = srv
    got = []
    ts = [threading.Thread(target=lambda: got.append(client.get(u + "/slow-share", timeout=5, share=60).json())) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(got) == 6 and all(g == ROWS for g in got) and hits.count("/slow-share") == 1
    real = time.monotonic
    monkeypatch.setattr(client.time, "monotonic", lambda: real() + 61)
    client.get(u + "/slow-share", timeout=5, share=60)
    assert hits.count("/slow-share") == 2


def test_share_memory_is_bounded(srv, monkeypatch):
    u, _ = srv
    monkeypatch.setattr(client, "SHARE_BYTES", int(len(BODY) * 2.5))
    for i in range(5):
        client.get(f"{u}/ok{i}", timeout=5, share=60)
    assert len(client._shared) == 2


def test_health_wrapper_records_full_time_and_block_page(srv, monkeypatch):
    import source_health
    u, _ = srv
    source_health.install()
    seen = []
    monkeypatch.setattr(source_health, "record", lambda url, ok, ms, *a: url.startswith(u) and seen.append((ok, ms)))   # 只數這項測試自己的連線
    client.get(u + "/slow-share", timeout=5)
    client.get(u + "/challenge", timeout=5)
    with pytest.raises(client.Stopped):
        client.get(u + "/drip", timeout=5, total=0.5)
    assert [x[0] for x in seen] == [True, False, False]     # 驗證頁、超過總時間都照樣記成失敗
    assert seen[0][1] >= 290 and seen[2][1] >= 480          # 耗時算到內容收完，不是只算到標頭


def test_first_host_wait_is_shortened_only_for_the_first(monkeypatch):
    import twse_http
    seen = []

    def fake(url, **k):
        seen.append((url.split("/")[2], k["timeout"]))
        raise requests.ReadTimeout("x")
    monkeypatch.setattr(twse_http, "_down_until", 0.0)
    monkeypatch.setattr(twse_http.requests, "get", fake)
    with pytest.raises(twse_http.HostsFailed):
        twse_http.get_both("https://www.twse.com.tw/fund/T86?x=1", timeout=(5, 40), first_read=20)
    assert seen == [("www.twse.com.tw", (5, 20)), ("wwwc.twse.com.tw", (5, 40))]


def test_batch_bar_write_same_result_as_one_by_one():
    from state_store import store
    mk = lambda d, c, f: {"date": d, "open": 1.0, "high": 9.0, "low": 1.0, "close": c, "volume": 5, "is_final": f}
    t = "ZZ99.TW"
    try:
        store.upsert_ohlcv_bars(t, "daily", [mk("2031-01-02", 2.0, 1), mk("2031-01-03", 3.0, 0), mk("2031-01-02", 4.0, 0), mk("2031-01-03", 5.0, 1)])
        rows = store.get_cached_ohlcv_bars(t, "daily")
        assert [(r["bar_date"], r["close"], r["is_final"]) for r in rows] == [("2031-01-02", 2.0, 1), ("2031-01-03", 5.0, 1)]   # 同批重複照順序、定案不被暫定蓋掉
        store.upsert_ohlcv_bars(t, "daily", [])
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM ohlcv_bars WHERE ticker=?", (t,))
