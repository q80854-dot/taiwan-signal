"""F22 第 3 輪補測（Codex F22 第 3 輪必修 #1–#3）。不連外網：只連本機 127.0.0.1 的臨時測試伺服器；交易日曆強制離線。
- 真實 HTTP 截斷：伺服器宣告 Content-Length 卻提早關閉連線，確認不會被當成完整內文。
- Content-Length 與實際位元組數不符。
- 不完整且非 JSON 開頭的不明內容 → 停止本程式。
- 舊探測：傳入真實 urllib 連線器也拒絕（含 F12-e 的 run）。
用法：python tests/tpex_guard_r3_check.py（需 TS_DATA）。"""
import os, sys, io, socket, threading, tempfile, urllib.request, urllib.error
os.environ["TS_CAL_OFFLINE"] = "1"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import tpex_guard as g
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))
def fresh():
    d = tempfile.mkdtemp(); g.GUARDS = [os.path.join(d, "a", "_guard", "tpex_blocked.json"), os.path.join(d, "b", "_guard", "tpex_blocked.json")]
    g.REQ_LOCK = os.path.join(d, "lock", "tpex_request.lock"); g._consec = 0; g.LOCK_WAIT = 30.0
def any_guard(): return any(os.path.exists(x) for x in g.GUARDS)

def serve_once(status, declared_len, body):
    """本機臨時伺服器：回一次指定狀態碼，宣告 Content-Length＝declared_len，實際只送 body 後關閉連線。"""
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1); port = s.getsockname()[1]
    def run():
        c, _ = s.accept(); c.recv(65536)
        reason = {200: "OK", 503: "Service Unavailable"}[status]
        c.sendall(f"HTTP/1.1 {status} {reason}\r\nContent-Type: text/plain\r\nContent-Length: {declared_len}\r\nConnection: close\r\n\r\n".encode() + body)
        c.shutdown(socket.SHUT_WR); c.close(); s.close()
    threading.Thread(target=run, daemon=True).start()
    return f"http://127.0.0.1:{port}/www/zh-tw/afterTrading/otc"

class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
def outcome(status, declared, body):
    url = serve_once(status, declared, body)
    try:
        g.open_json(url, urllib.request.build_opener(NoRedir())); return "ok"
    except g.Blocked: return "blocked"
    except g.TooManyFailures: return "stop"
    except Exception as e: return "transient:" + type(e).__name__

# 真實 HTTP 截斷（宣告長度未讀滿、伺服器提早關閉）
fresh(); r = outcome(200, 1000, b'{"stat":"ok","tables":[')
check(r.startswith("transient") and g._consec == 1 and not any_guard(), f"200 宣告 1000 位元組只送 JSON 開頭片段 → 不當作完整；暫時性錯誤並計數（{r}）")
fresh(); r = outcome(200, 1000, b"<html><title>Just a moment...")
check(r == "blocked" and any_guard(), f"200 截斷且片段為驗證頁 → 封鎖（{r}）")
fresh(); r = outcome(200, 1000, b"abc")
check(r == "stop" and not any_guard(), f"200 截斷且片段為不明內容 → 無法判定，停止本程式（{r}）")
fresh(); r = outcome(200, 1000, b"")
check(r == "stop", f"200 截斷且沒有任何內容 → 停止本程式（{r}）")
fresh(); r = outcome(503, 1000, b"<html><body>Service")
check(r == "stop" and not any_guard(), f"503 截斷且已讀部分無驗證字樣 → 不當作已確認無驗證訊號，停止本程式（{r}）")
fresh(); r = outcome(503, 1000, b"<html><title>Just a moment...")
check(r == "blocked", f"503 截斷但已讀部分含驗證字樣 → 封鎖（{r}）")
full = b"<html><body>Service Unavailable</body></html>"
fresh(); r = outcome(503, len(full), full)
check(r == "transient:HTTPError" and not any_guard(), f"503 內文完整且無驗證訊號 → 暫時性錯誤（{r}）")
okb = b'{"stat":"ok","tables":[]}'
fresh(); r = outcome(200, len(okb), okb)
check(r == "ok", f"200 內文完整的 JSON → 通過（{r}）")
# Content-Length 與實際位元組數不符（替身：不丟例外但長度不足）
class H(dict):
    def get(self, k, d=None): return dict.get(self, k, d)
class R(io.BytesIO):
    def __init__(self, b, cl): super().__init__(b); self.headers = H({"Content-Length": str(cl)})
    def __enter__(self): return self
    def __exit__(self, *a): return False
class O:
    def __init__(self, r): self.r = r
    def open(self, req, timeout=60): return self.r
fresh()
try:
    g.open_json("https://fake.invalid/x", O(R(b'{"stat":"ok"}', 999))); r = "ok"
except g.TooManyFailures: r = "stop"
except Exception as e: r = "transient:" + type(e).__name__
check(r == "transient:ConnectionError", f"讀取沒丟例外但長度少於 Content-Length → 視為不完整（{r}）")
# 舊探測：真實 urllib 連線器也拒絕
import f12d_tpex_otc_probe as d12, f12e_tpex_options_probe as e12
real = urllib.request.build_opener()
for name, fn in [("f12d.get(真實連線器)", lambda: d12.get(d12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), "https://www.tpex.org.tw/x", real)),
                 ("f12e.get(真實連線器)", lambda: e12.get(e12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), "https://www.tpex.org.tw/x", real)),
                 ("f12e.run(真實連線器)", lambda: e12.run(1, out=tempfile.mkdtemp(), opener=real))]:
    try:
        fn(); check(False, name)
    except SystemExit as e:
        check("F22" in str(e), f"{name} → 拒絕，不送請求")
check(d12.OPENER is None and e12.OPENER is None, "舊探測模組已無真實連線器")
# Codex 第 4 輪 #2：一般包裝物件（open() 可委派到任何連線方式）也必須在其 open() 被呼叫前拒絕
class Recorder:
    """無網路能力的記錄替身：只記錄 open() 是否被呼叫。"""
    def __init__(self): self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1; raise AssertionError("不應被呼叫")
for name, mk in [("f12d.get(包裝物件)", lambda o: d12.get(d12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), "https://www.tpex.org.tw/x", o)),
                 ("f12e.get(包裝物件)", lambda o: e12.get(e12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), "https://www.tpex.org.tw/x", o)),
                 ("f12e.run(包裝物件)", lambda o: e12.run(1, out=tempfile.mkdtemp(), opener=o))]:
    rec = Recorder()
    try:
        mk(rec); ok = False
    except SystemExit as e:
        ok = "F22" in str(e) and rec.calls == 0
    check(ok, f"{name} → 在 open() 被呼叫前拒絕（open 呼叫次數 {rec.calls}）")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
