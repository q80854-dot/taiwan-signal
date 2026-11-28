"""F24C 階段 1a 離線測試（第 2 版，對應 Codex 程式審查第 1 輪）：datagov_guard、datagov_guard_release、f24c_stage1a。不連外網。
- 真實回應：本機 127.0.0.1 臨時伺服器送出原始 HTTP 位元組；守門以正式的 http.client 分階段流程連線，只把目的位址改到本機、略過 TLS。
- 連線階段例外（DNS、連線被拒、逾時、其他）：替換 _create_connection。
- 停止紀錄、請求鎖、核准紀錄、輸出目錄全部改到暫存資料夾；不碰真實核准紀錄與停止紀錄。
用法：python tests/datagov_stage1a_check.py（需 TS_DATA）。"""
import os, sys, json, gzip, time, socket, threading, tempfile, datetime
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import datagov_guard as g
import datagov_guard_release as rel
import f24c_stage1a as s1
import tpex_guard, locks

FAILS = []
REAL_TPEX = {p: os.path.exists(p) for p in tpex_guard.GUARDS}
REAL_APPROVAL_BYTES = open(s1.APPROVAL_PATH, "rb").read() if os.path.exists(s1.APPROVAL_PATH) else None
REAL_OUT_EXISTS = os.path.exists(s1.OUT_ROOT)
REAL_GUARDS = list(g.GUARDS)
REAL_GUARDS_EXIST = {p: os.path.exists(p) for p in REAL_GUARDS}
SLEEPS = []
REAL_CC = g._create_connection


def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))


def fresh():
    d = tempfile.mkdtemp()
    g.GUARDS = [os.path.join(d, "a", "_guard", "datagov_blocked.json"), os.path.join(d, "b", "_guard", "datagov_blocked.json")]
    g.REQ_LOCK = os.path.join(d, "lock", "datagov_request.lock")
    g._consec = 0; g._last_send = 0.0; g._last_connect = 0.0; g.MIN_INTERVAL = 3.0; g.LOCK_WAIT = 30.0; g.IO_TIMEOUT = 5.0; g.CONNECT_TIMEOUT = 5.0
    g._sleep = lambda x: SLEEPS.append(x); g._clock = time.monotonic
    g._create_connection = REAL_CC; g._TLS = False; g._TARGET = None
    return d


def any_guard(): return any(os.path.exists(x) for x in g.GUARDS)
def all_guard(): return all(os.path.exists(x) for x in g.GUARDS)
def guard_reason(): return json.load(open(g.GUARDS[0], encoding="utf-8"))["reason"]


class Local:
    """本機伺服器：每次連線依序送一段回應。回應可為 bytes，或 callable(conn) 自行處理（模擬逾時等）。"""
    def __init__(self, responses):
        self.responses = list(responses); self.reqs = []
        self.s = socket.socket(); self.s.bind(("127.0.0.1", 0)); self.s.listen(16); self.port = self.s.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()
        g._TARGET = ("127.0.0.1", self.port)

    def _run(self):
        for item in self.responses:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            try:
                self.reqs.append(c.recv(65536).decode("latin-1"))
                if callable(item):
                    item(c)
                else:
                    c.sendall(item); c.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            finally:
                c.close()
        self.s.close()


def resp(status, body=b"", headers=None, declared=None, chunked=False):
    headers = dict(headers or {})
    if chunked:
        headers["Transfer-Encoding"] = "chunked"
    else:
        headers.setdefault("Content-Length", str(len(body) if declared is None else declared))
    headers.setdefault("Connection", "close")
    head = f"HTTP/1.1 {status} X\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    return head.encode("latin-1") + b"\r\n" + body


REC = []
def bs(url): REC.append(("send", url))
def rc(info): REC.append(("rec", dict(info)))


def outcome(fn):
    try:
        return ("ok", fn())
    except g.Blocked as e: return ("blocked", str(e))
    except g.Stop as e: return ("stop", str(e))
    except g.TempFailure as e: return ("temp", str(e))


def F(url="https://data.gov.tw/robots.txt", **kw):
    return outcome(lambda: g.fetch(url, bs, rc, **kw))


def cc_raise(exc):
    def f(*a, **k): raise exc
    return f


# ---------- 1. 預檢（不送請求） ----------
for url, exp in [("https://data.gov.tw/", True), ("https://data.gov.tw/docs#x", True), ("http://data.gov.tw/", False),
                 ("https://data.gov.tw:8443/", False), ("https://data.gov.tw:443/", True), ("https://www.data.gov.tw/", False),
                 ("https://api.data.gov.tw/", False), ("https://data.gov.tw/?a=1", False), ("https://data.gov.tw/x?", True),
                 ("https://u:p@data.gov.tw/", False), ("https://www.tpex.org.tw/", False), ("https://DATA.GOV.TW/", True),
                 ("javascript:alert(1)", False), ("mailto:a@b", False), ("https://data.gov.tw/%64ataset/1", False),
                 ("https://data.gov.tw/a/../dataset", False), ("https://data.gov.tw/./x", False), ("https://data.gov.tw//x", False),
                 ("https://data.gov.tw/a;b", False), ("https://data.gov.tw/a\\b", False), ("https://data.gov.tw/開發者", False),
                 ("https://[::1", False)]:
    ok, why, clean = g.check_common(url)
    check(ok == exp, f"預檢 {url} → {'通過' if exp else '拒絕'}（{why}）")
check(g.check_common("https://data.gov.tw/docs#frag")[2] == "https://data.gov.tw/docs", "片段（#）不送出")
check(g.is_blocked_host("www.tpex.org.tw") and g.is_blocked_host("TPEX.ORG.TW.") and g.is_blocked_host("a.b.tpex.org.tw")
      and not g.is_blocked_host("nottpex.org.tw") and not g.is_blocked_host("tpex.org.tw.evil.com"), "封鎖主機比對（含子網域、大小寫、結尾點；不誤判相似網域）")
fresh(); g._create_connection = cc_raise(AssertionError("不應連線")); REC.clear()
r = F("https://www.tpex.org.tw/x"); check(r[0] == "blocked" and all_guard() and not REC, "請求目標為封鎖主機 → 持久停止、未送出、未扣額度")
fresh(); g._create_connection = cc_raise(AssertionError("不應連線")); REC.clear()
r = F("https://data.gov.tw/?q=1"); check(r[0] == "stop" and not any_guard() and not REC, "含查詢參數 → 停止本程式、未送出")

# ---------- 2. 停止紀錄、可寫、鎖 ----------
fresh(); os.makedirs(os.path.dirname(g.GUARDS[1])); open(g.GUARDS[1], "w").write("{}"); g._create_connection = cc_raise(AssertionError("x")); REC.clear()
r = F(); check(r[0] == "blocked" and not REC, "任一處停止紀錄存在 → 不送任何請求")
d = fresh(); bad = os.path.join(d, "afile"); open(bad, "w").write("x"); g.GUARDS[0] = os.path.join(bad, "s", "datagov_blocked.json"); REC.clear()
r = F(); check(r[0] == "stop" and not REC, "停止紀錄位置不可寫 → 不送請求")
d = fresh(); bad = os.path.join(d, "afile2"); open(bad, "w").write("x"); srv = Local([resp(403, b"no")])
def bs_break(url): g.GUARDS[0] = os.path.join(bad, "s", "x.json")
r = outcome(lambda: g.fetch("https://data.gov.tw/robots.txt", bs_break, rc))
check(r[0] == "blocked" and "寫入失敗" in r[1] and os.path.exists(g.GUARDS[1]), "停止紀錄一處寫入失敗仍丟 Blocked，另一處照寫")
fresh(); tok = locks.try_acquire(g.REQ_LOCK); g.LOCK_WAIT = 0.6; g._create_connection = cc_raise(AssertionError("x")); REC.clear()
r = F(); locks.release(g.REQ_LOCK, tok)
check(r[0] == "stop" and not REC, "拿不到跨程序請求鎖 → 停止、不送")
check(issubclass(g.Blocked, BaseException) and not issubclass(g.Blocked, Exception)
      and issubclass(g.Stop, BaseException) and not issubclass(g.Stop, Exception), "Blocked／Stop 不會被 except Exception 攔下")
fresh(); g._create_connection = cc_raise(AssertionError("x"))
def bs_fail(url): raise g.Stop("帳寫入失敗")
r = outcome(lambda: g.fetch("https://data.gov.tw/", bs_fail, rc)); check(r[0] == "stop", "before_send 失敗 → 不送（未呼叫連線）")

# 停止紀錄寫入時鎖仍持有（R1 失敗判定在鎖內）
fresh(); held = []
orig_trip = g.trip
def spy_trip(reason, url):
    t = locks.try_acquire(g.REQ_LOCK); held.append(t is None)
    if t: locks.release(g.REQ_LOCK, t)
    orig_trip(reason, url)
g.trip = spy_trip
srv = Local([resp(302, b"", {"Location": "/r2.txt"})]); r = F(strict=True)
check(r[0] == "blocked" and held == [True], "R1（strict）3xx → 在鎖內寫停止紀錄")
fresh(); held.clear(); g._create_connection = cc_raise(socket.gaierror(1, "x")); r = F(strict=True)
check(r[0] == "blocked" and held == [True], "R1（strict）暫時失敗 → 在鎖內持久停止、不重試")
fresh(); held.clear(); srv = Local([resp(200, b"maintenance", {"Content-Type": "text/plain"})])
def val(res): raise g._TripSig("robots 無法判定")
r = F(strict=True, validate=val); check(r[0] == "blocked" and held == [True], "R1 內容驗證失敗 → 在鎖內持久停止")
g.trip = orig_trip
# 解除程式與 R1 判定互斥：R1 持鎖期間解除程式拿不到鎖
fresh(); srv = Local([lambda c: (time.sleep(1.5), c.sendall(resp(403, b"x")))])
t0 = time.time(); th = threading.Thread(target=lambda: F(strict=True)); th.start(); time.sleep(0.3)
g.LOCK_WAIT = 30.0; rel_out = []
def do_rel():
    try: rel_out.append(("ok", rel.release("2026-11-18 測試：『解除』", s1.SCOPE_DOC, "test", "nope")))
    except SystemExit as e: rel_out.append(("exit", str(e)))
rt = threading.Thread(target=do_rel); rt.start(); th.join(); rt.join()
check(all_guard() and rel_out and rel_out[0][0] == "exit" and "不符" in rel_out[0][1], "解除程式等 R1 判定完成才進入（看到新停止紀錄、時間不符拒絕）")

# ---------- 3. 封鎖訊號 ----------
for st in (401, 403, 429):
    fresh(); srv = Local([resp(st, b"x")]); r = F(); check(r[0] == "blocked" and all_guard(), f"HTTP {st} → 持久停止（兩處停止紀錄）")
fresh(); srv = Local([resp(200, b"ok", {"cf-mitigated": "challenge"})]); r = F(); check(r[0] == "blocked", "200 但標頭 cf-mitigated＝challenge → 持久停止")
fresh(); srv = Local([resp(200, b"<html><head><title>Just a moment...</title></head><body>" + b"x" * 5000 + b"</body></html>")]); r = F()
check(r[0] == "blocked", "200 標題為驗證頁（內文很長）→ 持久停止")
fresh(); srv = Local([resp(200, b"<html><script src='/cdn-cgi/challenge-platform/h/b'></script>" + b"y" * 9000 + b"</html>")]); r = F()
check(r[0] == "blocked", "200 含 Cloudflare 驗證特有標記 → 持久停止")
fresh(); srv = Local([resp(200, b"<html><body><h1>Access denied</h1></body></html>")]); r = F()
check(r[0] == "blocked", "200 短頁只有 Access denied → 持久停止（不再漏判）")
fresh(); srv = Local([resp(200, "<html><body>拒絕存取</body></html>".encode())]); r = F(); check(r[0] == "blocked", "200 短頁中文「拒絕存取」→ 持久停止")
fresh(); srv = Local([resp(200, b"<html><body>Too many requests</body></html>")]); r = F(); check(r[0] == "blocked", "200 短頁 Too many requests → 持久停止")
fresh(); srv = Local([resp(200, b"<html><head><title>Access&#32;denied</title></head><body><h1>Access&#32;denied</h1>" + b"<p>x</p>" * 2000 + b"</body></html>")]); r = F()
check(r[0] == "blocked", "200 以字元參照寫的 Access&#32;denied（標題）→ 持久停止")
fresh(); srv = Local([resp(200, b"<html><body>&#25298;&#32085;&#23384;&#21462;</body></html>")]); r = F()
check(r[0] == "blocked", "200 以數字字元參照寫的「拒絕存取」短頁 → 持久停止")
long_doc = ("<html><head><title>API 說明</title></head><body>" + "本平臺 API 說明。" * 300 +
            "超過 rate limit 回 429 Too many requests；未授權回 403 Forbidden；表單使用 captcha 驗證碼；Just a moment 範例。</body></html>").encode()
fresh(); srv = Local([resp(200, long_doc, {"Content-Type": "text/html; charset=utf-8"})]); r = F()
check(r[0] == "ok" and r[1]["kind"] == "ok" and not any_guard(), "200 長篇說明頁引用 rate limit／403／captcha／Just a moment → 不誤判")
form_page = ("<html><head><title>政府資料開放平臺</title></head><body>" + "資料集。" * 600 +
             "<div class='g-recaptcha' data-sitekey='x'></div><script src='https://www.google.com/recaptcha/api.js'></script></body></html>").encode()
fresh(); srv = Local([resp(200, form_page, {"Content-Type": "text/html; charset=utf-8"})]); r = F()
check(r[0] == "ok", "200 正常首頁含 recaptcha 意見表單 → 不誤判")
fresh(); srv = Local([resp(404, b"<html>access denied</html>")]); r = F(); check(r[0] == "blocked" and "拒絕" in r[1], "404 含拒絕字樣 → 持久停止（封鎖原因）")
fresh(); srv = Local([resp(404, b"<html>not found</html>")]); r = F()
check(r[0] == "blocked" and "無法歸類的狀態碼" in r[1], "404 無拒絕字樣 → 依優先順序第 5 點持久停止（狀態未知）")
fresh(); srv = Local([resp(410, b"gone")]); r = F(); check(r[0] == "blocked", "410 → 持久停止")
fresh(); srv = Local([resp(200, "<html><title>說明</title>中文".encode("big5"), {"Content-Type": "text/html; charset=big5"})]); r = F()
check(r[0] == "ok" and "中文" in r[1]["text"], "宣告 big5 的頁面依宣告字集解碼")
fresh(); srv = Local([resp(200, "<html>中文說明頁</html>".encode("big5"))]); r = F()
check(r[0] == "blocked" and "解碼" in r[1], "未宣告字集且非 UTF-8 → 狀態未知持久停止")

# ---------- 4. 重新導向：不跟隨、預檢 Location ----------
fresh(); srv = Local([resp(302, b"", {"Location": "https://www.tpex.org.tw/x"})]); REC.clear(); r = F()
check(r[0] == "blocked" and len(srv.reqs) == 1 and any(x[0] == "rec" and x[1]["outcome"] == "blocked" for x in REC), "3xx 指向封鎖主機 → 持久停止、不跟隨、有結果紀錄")
fresh(); srv = Local([resp(301, b"", {"Location": "//sub.tpex.org.tw/y"})]); r = F(); check(r[0] == "blocked", "3xx 協定相對網址指向封鎖子網域 → 解析後持久停止")
fresh(); srv = Local([resp(302, b"", {"Location": "/zh-tw/"})]); r = F("https://data.gov.tw/")
check(r[0] == "ok" and r[1]["kind"] == "redirect" and r[1]["location"] == "https://data.gov.tw/zh-tw/" and len(srv.reqs) == 1, "3xx 相對網址 → 解析為完整網址回傳、不跟隨")
fresh(); srv = Local([resp(302, b"", {"Location": "https://other.example/"})]); r = F("https://data.gov.tw/")
check(r[0] == "ok" and r[1]["kind"] == "redirect" and len(srv.reqs) == 1, "3xx 指向白名單外主機 → 不跟隨")
fresh(); srv = Local([resp(302, b"", {"Location": "http://[::1"})]); r = F("https://data.gov.tw/")
check(r[0] == "blocked" and "Location 無法解析" in r[1], "無效 Location → 狀態未知持久停止")
fresh(); srv = Local([resp(302, b"<html>Access denied</html>", {"Location": "/x"})]); r = F("https://data.gov.tw/")
check(r[0] == "blocked", "3xx 內文含拒絕字樣 → 持久停止")

# ---------- 5. 狀態未知：讀取、長度、上限、壓縮、階段 ----------
fresh(); srv = Local([resp(200, b"User-agent: *", declared=1000)]); r = F(); check(r[0] == "blocked" and "狀態未知" in r[1], "真實截斷 → 持久停止（狀態未知）")
fresh(); srv = Local([resp(200, b"<html><title>Just a moment", declared=5000)]); r = F()
check(r[0] == "blocked" and "已讀部分含拒絕" in r[1], "截斷但已讀部分為驗證頁 → 以封鎖為原因（優先序正確）")
fresh(); srv = Local([resp(200, b"5\r\nabcde\r\n", chunked=True)]); r = F(); check(r[0] == "blocked" and "狀態未知" in r[1], "分塊傳輸中斷 → 持久停止")
fresh(); g.IO_TIMEOUT = 1.0; REC.clear()
srv = Local([lambda c: (c.sendall(resp(200, b"<html><title>Access denied</title>" + b"x" * 70000, declared=200000)), time.sleep(2.5))]); r = F()
recs = [x[1] for x in REC if x[0] == "rec"]
check(r[0] == "blocked" and "已讀部分含拒絕" in r[1] and recs and len(recs[-1].get("raw") or b"") > 65536, "內文讀到一半逾時 → 保留已讀內容（> 64KB）並以拒絕為原因")
fresh(); srv = Local([resp(200, "<html><title>拒絕存取</title>".encode("big5"), {"Content-Type": "text/html; charset=big5"}, declared=5000)]); r = F()
check(r[0] == "blocked" and "已讀部分含拒絕" in r[1], "不完整內文依宣告字集（big5）辨識拒絕字樣")
gzpart = gzip.compress(b"<html><title>Just a moment...</title>" + os.urandom(3000))
fresh(); srv = Local([resp(200, gzpart[:600], {"Content-Encoding": "gzip"}, declared=len(gzpart))]); r = F()
check(r[0] == "blocked" and "已讀部分含拒絕" in r[1], "不完整的 gzip 內文先解壓已讀部分再辨識拒絕字樣")
gzd = gzip.compress(b"<html><title>Access denied</title>" + os.urandom(2000))[:-8]   # 去掉 gzip trailer
fresh(); srv = Local([resp(200, gzd, {"Content-Encoding": "gzip"})]); r = F()   # Content-Length 正確＝HTTP 層完整
check(r[0] == "blocked" and "已解出部分含拒絕" in r[1], "HTTP 完整但 gzip 串流不完整 → 以已解出的拒絕內容為原因")
gzz = bytearray(gzip.compress(b"<html><title>Too many requests</title>" + os.urandom(40000))); gzz[len(gzz) * 3 // 4] ^= 0xFF
fresh(); srv = Local([resp(200, bytes(gzz), {"Content-Encoding": "gzip"})]); r = F()
check(r[0] == "blocked" and ("已解出部分含拒絕" in r[1]), "gzip 中途損壞 → 分段解壓保留已解出部分並辨識拒絕原因")
gzc = bytearray(gzip.compress(b"<html><title>Access denied</title><body>blocked</body></html>")); gzc[-6] ^= 0xFF   # 短 gzip（< 16KB），破壞 CRC
fresh(); srv = Local([resp(200, bytes(gzc), {"Content-Encoding": "gzip"})]); r = F()
check(r[0] == "blocked" and "已解出部分含拒絕" in r[1], "短 gzip CRC 錯誤（錯誤發生在第一段內）→ 逐位元組重播取回拒絕內容")
fresh(); srv = Local([resp(200, bytes(gzc), {"Content-Encoding": "gzip"}, declared=len(gzc) + 50)]); r = F()
check(r[0] == "blocked" and "已讀部分含拒絕" in r[1], "短 gzip CRC 錯誤且 HTTP 內文不完整 → _partial_text 也取回拒絕內容")
fresh(); srv = Local([resp(200, gzip.compress(b"plain ok " * 100)[:-8], {"Content-Encoding": "gzip"})]); r = F()
check(r[0] == "blocked" and "狀態未知" in r[1], "gzip 不完整且無拒絕內容 → 狀態未知")
fresh(); srv = Local([resp(200, b"5\r\nabcde\r\n0\r\n\r\n", chunked=True)]); r = F(); check(r[0] == "ok" and r[1]["body"] == b"abcde", "完整分塊傳輸 → 正常")
fresh(); srv = Local([resp(200, b"a" * (g.MAX_BYTES + 10))]); r = F(); check(r[0] == "blocked" and "上限" in r[1], "超過 5,242,880 位元組 → 持久停止")
fresh(); srv = Local([resp(200, b"a" * g.MAX_BYTES)]); r = F(); check(r[0] == "ok" and len(r[1]["body"]) == g.MAX_BYTES, "剛好 5,242,880 位元組 → 允許")
gz = gzip.compress(b"User-agent: *\nAllow: /\n")
fresh(); srv = Local([resp(200, gz, {"Content-Encoding": "gzip"})]); r = F(); check(r[0] == "ok" and r[1]["body"].startswith(b"User-agent") and r[1]["raw"] == gz, "伺服器仍回 gzip → 解壓後判定、保留原始位元組")
fresh(); srv = Local([resp(200, gzip.compress(b"\0" * (g.MAX_BYTES + 100)), {"Content-Encoding": "gzip"})]); r = F(); check(r[0] == "blocked" and "解壓後" in r[1], "解壓後超過上限 → 持久停止")
fresh(); srv = Local([resp(200, gz[:-6], {"Content-Encoding": "gzip"})]); r = F(); check(r[0] == "blocked", "壓縮內容不完整 → 持久停止")
fresh(); srv = Local([resp(200, gz + gzip.compress(b"<title>Access denied</title>"), {"Content-Encoding": "gzip"})]); r = F()
check(r[0] == "blocked" and "串接或尾隨" in r[1], "串接第二個 gzip（含拒絕內容）→ 持久停止（不忽略）")
fresh(); srv = Local([resp(200, gz + b"JUNK", {"Content-Encoding": "gzip"})]); r = F(); check(r[0] == "blocked" and "串接或尾隨" in r[1], "gzip 後有尾隨資料 → 持久停止")
fresh(); srv = Local([resp(200, b"x", {"Content-Encoding": "br"})]); r = F(); check(r[0] == "blocked" and "未知的內容壓縮" in r[1], "未知壓縮方式 → 持久停止")
fresh(); g.IO_TIMEOUT = 1.0; srv = Local([lambda c: (c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"), time.sleep(2.5))]); r = F()
check(r[0] == "blocked" and "未取得完整狀態列與標頭" in r[1] and g._consec == 0, "已收到狀態列、讀標頭時逾時 → 持久停止（不當暫時失敗、不重試）")
fresh(); g.IO_TIMEOUT = 1.0; srv = Local([lambda c: time.sleep(2.5)]); r = F()
check(r[0] == "blocked" and "狀態未知" in r[1], "已送出請求、等待回應逾時 → 持久停止（只有連線階段失敗算暫時失敗）")
fresh(); g.IO_TIMEOUT = 1.0; srv = Local([lambda c: (c.sendall(resp(200, b"abc", declared=10)), time.sleep(2.5))]); r = F()
check(r[0] == "blocked" and "狀態未知" in r[1], "讀內文時逾時 → 持久停止")
fresh(); srv = Local([b"GARBAGE\r\n\r\n"]); r = F(); check(r[0] == "blocked" and "狀態列" in r[1], "狀態列格式錯誤 → 持久停止")
fresh(); srv = Local([resp(200, b"ok")]); r = F()
req = srv.reqs[0].lower()
check(f"user-agent: {g.UA.lower()}\r\n" in req and "accept-encoding: identity" in req and "host: data.gov.tw" in req and "cookie" not in req
      and req.startswith("get /robots.txt http/1.1"), "實際送出：GET、Host data.gov.tw、UA 逐字、Accept-Encoding identity、無 cookie")
fresh(); os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"; os.environ["HTTP_PROXY"] = "http://127.0.0.1:9"
srv = Local([resp(200, b"ok")]); r = F(); del os.environ["HTTPS_PROXY"]; del os.environ["HTTP_PROXY"]
check(r[0] == "ok" and len(srv.reqs) == 1, "設了環境代理也不使用（直接連目的地）")

# ---------- 6. 暫時失敗 ----------
fresh(); g._create_connection = cc_raise(socket.gaierror(11001, "x")); r = F(); check(r[0] == "temp" and g._consec == 1 and not any_guard(), "DNS 解析失敗 → 暫時失敗（計數 1）")
g._create_connection = cc_raise(ConnectionRefusedError()); r = F(); check(r[0] == "temp" and g._consec == 2, "連線被拒 → 暫時失敗（計數 2）")
g._create_connection = cc_raise(TimeoutError()); r = F(); check(r[0] == "stop" and not any_guard(), "第 3 次（連線逾時）→ 停止本程式、不寫停止紀錄")
fresh(); g._create_connection = cc_raise(OSError(10051, "unreachable")); r = F(); check(r[0] == "blocked", "連線階段其他錯誤 → 無法歸類，持久停止")
fresh(); srv = Local([resp(503, b"<html>" + b"busy " * 400 + b"</html>")]); r = F(); check(r[0] == "temp" and g._consec == 1 and not any_guard(), "503 完整讀取無封鎖訊號 → 暫時失敗")
fresh(); srv = Local([resp(503, b"<html>Just a moment...</html>")]); r = F(); check(r[0] == "blocked", "503 驗證頁 → 持久停止")
fresh(); srv = Local([resp(503, b"<html>Service", declared=500)]); r = F(); check(r[0] == "blocked" and "狀態未知" in r[1], "503 已收到狀態列後讀取中斷 → 持久停止")
fresh(); g._create_connection = cc_raise(socket.gaierror(1, "x")); REC.clear(); r = F()
check(any(x[0] == "rec" and x[1]["outcome"] == "temp_failure" and x[1]["phase"] == "A_connect" for x in REC), "暫時失敗也寫結果紀錄（含階段）")

# ---------- 7. 間隔 ----------
# 連線很慢（第 1 次連線花 5 秒）、回應很快、第 2 次連線很快：GET 實際送出仍須相隔 ≥ 3 秒
fresh(); t = [100.0]; g._clock = lambda: t[0]; sends = []; slept = []
def slow_sleep(x): slept.append(x); t[0] += x
g._sleep = slow_sleep
srv = Local([resp(200, b"a"), resp(200, b"b")]); port = srv.port; first = [True]
def cc_timed(addr, timeout=None):
    if first[0]: t[0] += 5.0; first[0] = False
    return REAL_CC(("127.0.0.1", port), timeout=timeout)
g._create_connection = cc_timed
g.fetch("https://data.gov.tw/", bs, rc, on_sending=lambda u: sends.append(t[0]))
g.fetch("https://data.gov.tw/", bs, rc, on_sending=lambda u: sends.append(t[0]))
check(len(sends) == 2 and sends[1] - sends[0] >= 3.0 - 1e-9, f"GET 實際送出間隔 ≥ 3 秒（量到送出時刻，非連線開始）（{sends}，等待 {slept}）")
# 送出前紀錄寫入耗時 5 秒（第 1 次）、回應與第 2 次連線都快：兩次 GET 實際送出（endheaders 完成）仍須相隔 ≥ 3 秒
import http.client as _hc
fresh(); t = [100.0]; g._clock = lambda: t[0]; g._sleep = lambda x: t.__setitem__(0, t[0] + x); sent_at = []; firstw = [True]
orig_eh = _hc.HTTPConnection.endheaders
def eh(self, *a, **k):
    r = orig_eh(self, *a, **k); sent_at.append(t[0]); return r
_hc.HTTPConnection.endheaders = eh
def slow_log(u):
    if firstw[0]: t[0] += 5.0; firstw[0] = False
srv = Local([resp(200, b"a"), resp(200, b"b")])
g.fetch("https://data.gov.tw/", bs, rc, on_sending=slow_log); g.fetch("https://data.gov.tw/", bs, rc, on_sending=slow_log)
_hc.HTTPConnection.endheaders = orig_eh
check(len(sent_at) == 2 and sent_at[1] - sent_at[0] >= 3.0 - 1e-9, f"送出前紀錄耗時 5 秒時，兩次 GET 實際送出仍相隔 ≥ 3 秒（{sent_at}）")
order = []
fresh(); t = [100.0]; g._clock = lambda: t[0]; g._sleep = lambda x: (order.append("sleep"), t.__setitem__(0, t[0] + x))
srv = Local([resp(200, b"a"), resp(200, b"b")])
for _ in range(2):
    g.fetch("https://data.gov.tw/", lambda u: order.append("before_send"), rc, on_sending=lambda u: order.append("sending"))
check(order[:2] == ["before_send", "sending"] and order[2] == "before_send" and order.index("sleep", 3) < order.index("sending", 3),
      f"順序：預定列（連線前）→間隔等待→送出前紀錄→送出（{order}）")
fresh(); srv = Local([resp(200, b"a")]); g._create_connection = REAL_CC
def sending_fail(u): raise g.Stop("寫不進去")
r = outcome(lambda: g.fetch("https://data.gov.tw/", bs, rc, on_sending=sending_fail)); time.sleep(0.2)
check(r[0] == "stop" and srv.reqs in ([], [""]), f"送出時刻紀錄寫入失敗 → 不送出 GET（伺服器收到 {srv.reqs!r}）")

# ---------- 8. robots 解析 ----------
def rb_ok(txt):
    try: s1.Robots(txt); return True
    except ValueError: return False
check(rb_ok("") and rb_ok("# only comment\n"), "空 robots 或只有註解 → 可判定（無規則）")
check(not rb_ok("maintenance"), "非 robots 文字（maintenance）→ 無法判定")
check(not rb_ok("Foo: bar\n"), "非空但無任何已知指令 → 無法判定")
check(not rb_ok("Disallow: /x\nUser-agent: *\n"), "規則在 User-agent 之前 → 無法判定")
check(not rb_ok("User-agent: *\nCrawl-delay: soon\n"), "Crawl-delay 非數值 → 無法判定")
rb = s1.Robots("User-agent: *\nDisallow: /admin\nAllow: /admin/public\nUser-agent: other\nDisallow: /\n")
check(rb.allowed("https://data.gov.tw/") and not rb.allowed("https://data.gov.tw/admin/x") and rb.allowed("https://data.gov.tw/admin/public/y"),
      "最長匹配：Allow 較長者勝；其他 UA 群組不影響本程式")
rb = s1.Robots("User-agent: *\nAllow: /p\nDisallow: /p\n"); check(not rb.allowed("https://data.gov.tw/p"), "同長度 Allow／Disallow 衝突 → 保守視為禁止")
rb = s1.Robots("User-agent: *\nDisallow: /*.php$\n"); check(not rb.allowed("https://data.gov.tw/a.php") and rb.allowed("https://data.gov.tw/a.php5"), "萬用字元 * 與結尾 $")
rb = s1.Robots("User-agent: taiwan-signal-research\nDisallow: /docs\nUser-agent: *\nAllow: /\n"); check(not rb.allowed("https://data.gov.tw/docs"), "本 UA 群組禁止 → 不允許（即使 * 允許）")
rb = s1.Robots("User-agent: taiwan-signal-research\nAllow: /\nUser-agent: *\nDisallow: /docs\n"); check(not rb.allowed("https://data.gov.tw/docs"), "* 群組禁止 → 不允許（兩者都須允許）")
rb = s1.Robots("User-agent: a\nUser-agent: *\nDisallow: /x\n"); check(not rb.allowed("https://data.gov.tw/x"), "多個 User-agent 同一群組")
rb = s1.Robots("User-agent: *\nDisallow: /%64eveloper\n"); check(not rb.allowed("https://data.gov.tw/developer"), "規則 %64eveloper 正規化為 developer → 禁止")
rb = s1.Robots("User-agent: *\nDisallow: /a%2Fb\n"); check(rb.allowed("https://data.gov.tw/a/b"), "保留字元 %2F 不還原（a%2Fb ≠ a/b）")
check(not rb_ok("User-agent: *\nDisallow: /%zz\n"), "規則含格式錯誤的 % → 無法判定")
rb = s1.Robots("User-agent: *\nDisallow: /a*\nAllow: /ab\n"); check(rb.allowed("https://data.gov.tw/abc"), "具體度不計萬用字元：Allow /ab（2）勝 Disallow /a*（1）")
rb = s1.Robots("User-agent: *\nDisallow: /ab*\nAllow: /ab\n"); check(not rb.allowed("https://data.gov.tw/abc"), "具體度相同（/ab* 與 /ab）→ 保守禁止")
rb = s1.Robots("User-agent: *\nCrawl-delay: 5\nSitemap: https://data.gov.tw/sitemap.xml\n"); check(rb.delay == 5.0 and rb.sitemaps == ["https://data.gov.tw/sitemap.xml"], "crawl-delay 與 sitemap 解析")

# ---------- 9. R3 選取 ----------
allow_all = lambda u: not u.endswith("/blocked")
c = [("R2", "https://data.gov.tw/", h, t) for h, t in [
    ("/developer", "開發者專區"), ("/api-doc", "API"), ("/privacy", "隱私權說明"), ("/help", "使用說明"), ("/dataset/123", "API 說明"),
    ("/%64ataset/1", "API 說明"), ("/a/../dataset", "API 說明"), ("/a/../apidev", "API 說明"), ("./apidoc2", "API 說明"), ("/v%31/swagger", "Swagger 說明"), ("/manual%2epdf", "API 說明"),
    ("/docs?x=1", "API 文件"), ("/v2/swagger", "Swagger"), ("/files/guide", "API 說明"), ("/manual.pdf", "API 操作說明"),
    ("https://www.tpex.org.tw/docs", "API 說明"), ("https://api.data.gov.tw/docs", "API 說明"), ("/Developer/", "開發者"),
    ("/apiguide", "API 使用指南文件"), ("/openapi-intro", "OpenAPI 介紹"), ("/blocked", "API 說明"), ("/介接", "介接說明"),
    ("/swagger-ui", "Swagger UI docs"), ("/x5", "API docs"), ("http://data.gov.tw/d", "API 說明"), ("/", "API 說明")]]
c = [("R1", "https://data.gov.tw/robots.txt", "https://data.gov.tw/sitemap.xml", "")] + c
chosen, dec = s1.select_r3(c, allow_all)
check(chosen == ["https://data.gov.tw/developer", "https://data.gov.tw/apiguide", "https://data.gov.tw/openapi-intro", "https://data.gov.tw/swagger-ui"],
      f"R3 依規則選 4 頁（{chosen}）")
dm = {x["href"]: x["decision"] for x in dec}
check("無連結文字" in dm["https://data.gov.tw/sitemap.xml"], "R1 sitemap 網址有評估，但無連結文字無法確認 → 排除")
check("無說明文件字樣" in dm["/api-doc"], "僅含「API」不足以入選")
check("未指向 API" in dm["/privacy"] and "未指向 API" in dm["/help"], "一般說明連結（隱私權說明、使用說明）→ 無法確認為 API 說明，排除")
check(all("編碼" in dm[k] for k in ("/%64ataset/1", "/a/../dataset", "/a/../apidev", "./apidoc2", "/v%31/swagger", "/manual%2epdf")),
      "編碼與點路徑別名（含解析後看似正常的 /a/../apidev、./apidoc2）→ 依原始 href 排除")
check("資料集" in dm["/dataset/123"] and "查詢參數" in dm["/docs?x=1"] and "版本段" in dm["/v2/swagger"] and "資料集" in dm["/files/guide"]
      and "副檔名" in dm["/manual.pdf"] and "封鎖主機" in dm["https://www.tpex.org.tw/docs"] and "白名單" in dm["https://api.data.gov.tw/docs"]
      and "重複" in dm["/Developer/"] and "robots" in dm["/blocked"] and "已滿" in dm["/x5"] and "HTTPS" in dm["http://data.gov.tw/d"]
      and "重複" in dm["/"] and "編碼" in dm["/介接"], "R3 其餘排除理由各自正確（含大小寫／結尾斜線去重、非 ASCII 路徑）")
lk = s1.extract_links('<a href="/a">開發<b>者</b></a><script>var s="<a href=/evil>x</a>"</script><a href="/x">開發者 API<a href="/y">API 說明</a><a href="/z">z')
check(lk == [("/a", "開發者"), ("/x", "開發者 API"), ("/y", "API 說明"), ("/z", "z")], f"連結抽取：依開始標籤順序、未閉合 <a> 不合併文字、script 內不算（{lk}）")

# ---------- 10. 核准紀錄 ----------
def mk_approval(d, **kw):
    now = datetime.datetime.now(datetime.timezone.utc)
    a = {"approval_id": "F24C_STAGE1A", "scope_sha256_lf": s1.EXPECTED_SHA, "user_confirmation": "2026-11-18 使用者：『核准 1a』",
         "approved_utc": now.isoformat(), "expires_utc": (now + datetime.timedelta(days=7)).isoformat(), "max_requests": 8,
         "host": "data.gov.tw", "consumed": False, "consumed_utc": None}
    a.update(kw); p = os.path.join(d, "approval.json"); json.dump(a, open(p, "w", encoding="utf-8"), ensure_ascii=False); return p
d = tempfile.mkdtemp()
check(s1.scope_sha() == s1.EXPECTED_SHA, "範圍文件（LF 正規化）雜湊＝核准雜湊")
crlf = os.path.join(d, "crlf.md"); open(crlf, "wb").write(open(s1.SCOPE_DOC, "rb").read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
check(s1.scope_sha(crlf) == s1.EXPECTED_SHA, "範圍文件改成 CRLF 換行雜湊仍相同")
mod = os.path.join(d, "mod.md"); open(mod, "wb").write(open(s1.SCOPE_DOC, "rb").read() + b"\nx")
now = datetime.datetime.now(datetime.timezone.utc)
for label, kw, doc in [("找不到核准紀錄", None, s1.SCOPE_DOC), ("範圍文件被改", {}, mod), ("核准已消耗", {"consumed": True}, s1.SCOPE_DOC),
                       ("consumed 不是明確的 false", {"consumed": None}, s1.SCOPE_DOC), ("consumed 為字串", {"consumed": "false"}, s1.SCOPE_DOC),
                       ("核准已逾期", {"expires_utc": "2020-01-01T00:00:00+00:00"}, s1.SCOPE_DOC), ("額度不符", {"max_requests": 9}, s1.SCOPE_DOC),
                       ("核准雜湊不符", {"scope_sha256_lf": "0" * 64}, s1.SCOPE_DOC), ("識別碼不符", {"approval_id": "X"}, s1.SCOPE_DOC),
                       ("核准時間在未來", {"approved_utc": (now + datetime.timedelta(days=1)).isoformat()}, s1.SCOPE_DOC),
                       ("有效期超過 7 日", {"expires_utc": (now + datetime.timedelta(days=30)).isoformat()}, s1.SCOPE_DOC),
                       ("時間缺時區", {"approved_utc": now.replace(tzinfo=None).isoformat()}, s1.SCOPE_DOC),
                       ("核准時間在未來 2 秒", {"approved_utc": (now + datetime.timedelta(seconds=2)).isoformat(),
                                            "expires_utc": (now + datetime.timedelta(days=6)).isoformat()}, s1.SCOPE_DOC),
                       ("有效期 7 日又 1 微秒", {"approved_utc": (now - datetime.timedelta(hours=1)).isoformat(),
                                             "expires_utc": (now - datetime.timedelta(hours=1) + datetime.timedelta(days=7, microseconds=1)).isoformat()}, s1.SCOPE_DOC),
                       ("核准時間等於到期時間", {"approved_utc": (now - datetime.timedelta(hours=1)).isoformat(),
                                             "expires_utc": (now - datetime.timedelta(hours=1)).isoformat()}, s1.SCOPE_DOC)]:
    p = os.path.join(d, "none.json") if kw is None else mk_approval(d, **kw)
    r = outcome(lambda: s1.load_approval(p, doc)); check(r[0] == "stop", f"{label} → 拒絕執行")
p = mk_approval(d); check(outcome(lambda: s1.load_approval(p))[0] == "ok", "有效核准紀錄 → 通過")
p = mk_approval(d, approved_utc=(now - datetime.timedelta(hours=1)).isoformat(),
                expires_utc=(now - datetime.timedelta(hours=1) + datetime.timedelta(days=7)).isoformat())
check(outcome(lambda: s1.load_approval(p))[0] == "ok", "有效期恰好 7 日 → 通過")

# 兩個程序（執行緒）同時認領同一核准：只有一個成功
d = fresh(); ap = mk_approval(d); outs = [os.path.join(d, "o1"), os.path.join(d, "o2")]; res_claim = [None, None]
def cl(i):
    try: res_claim[i] = ("ok", s1.claim(ap, s1.SCOPE_DOC, outs[i]))
    except g.Stop as e: res_claim[i] = ("stop", str(e))
ths = [threading.Thread(target=cl, args=(i,)) for i in (0, 1)]; [x.start() for x in ths]; [x.join() for x in ths]
check(sorted(x[0] for x in res_claim) == ["ok", "stop"] and sum(os.path.exists(o) for o in outs) == 1, "兩個執行同時認領 → 只有一個成功、只建立一份額度")
d = fresh(); ap = mk_approval(d); out = os.path.join(d, "out"); os.makedirs(out)
r = outcome(lambda: s1.claim(ap, s1.SCOPE_DOC, out)); a = json.load(open(ap, encoding="utf-8"))
check(r[0] == "stop" and a["consumed"] is False, "輸出目錄已存在 → 不認領、不消耗")
d = fresh(); ap = mk_approval(d); os.makedirs(os.path.dirname(g.GUARDS[0])); open(g.GUARDS[0], "w").write("{}")
r = outcome(lambda: s1.claim(ap, s1.SCOPE_DOC, os.path.join(d, "out"))); check(r[0] == "blocked" and json.load(open(ap, encoding="utf-8"))["consumed"] is False, "有停止紀錄 → 不認領")

# ---------- 11. 整段流程 ----------
ROBOTS_OK = b"User-agent: *\nDisallow: /admin\n"
HOME = ('<html><head><title>政府資料開放平臺</title></head><body>' + "資料。" * 600 + '<a href="/developer">開發者專區</a><a href="/dataset/1">資料集</a>'
        '<a href="/api">API</a><a href="/privacy">隱私權說明</a><a href="/apidoc">API 說明文件</a></body></html>').encode()
DOC = ("<html><head><title>API 說明</title></head><body>" + "說明。" * 600 + "</body></html>").encode()

def flow(responses, approval_kw=None, pre=None, cc=None):
    d = fresh(); out = os.path.join(d, "out"); ap = mk_approval(d, **(approval_kw or {}))
    srv = Local(responses) if responses is not None else None
    if cc: g._create_connection = cc
    if pre: pre(d, ap, out)
    r = outcome(lambda: s1._run_impl(ap, s1.SCOPE_DOC, out))
    summ = json.load(open(os.path.join(out, "summary.json"), encoding="utf-8")) if os.path.exists(os.path.join(out, "summary.json")) else None
    man = [json.loads(x) for x in open(os.path.join(out, "manifest.jsonl"), encoding="utf-8")] if os.path.exists(os.path.join(out, "manifest.jsonl")) else []
    return r, srv, json.load(open(ap, encoding="utf-8")), summ, man, out, ap

r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK, {"Content-Type": "text/plain"}), resp(200, HOME, {"Content-Type": "text/html; charset=utf-8"}),
                                     resp(200, DOC), resp(200, DOC)])
check(r == ("ok", 0) and summ["status"] == "done" and summ["requests_sent"] == 4, f"正常流程：R1＋R2＋2 頁 R3＝4 個請求（{r}，{summ and summ['status']}）")
paths_sent = [q.split(" ")[1] for q in srv.reqs]
check(paths_sent == ["/robots.txt", "/", "/developer", "/apidoc"], f"請求順序與路徑正確（不請求資料集、僅 API、隱私權說明）（{paths_sent}）")
check(a["consumed"] is True and a["claim_token"] == summ["claim_token"], "核准已標為消耗並記錄認領碼")
pl = [m for m in man if m["event"] == "planned"]; rs = [m for m in man if m["event"] == "result"]
sd = [m for m in man if m["event"] == "sending"]
check(len(pl) == 4 and len(rs) == 4 and len(sd) == 4 and all(m["host"] == "data.gov.tw" and m["method"] == "GET" and m["precheck"].startswith("通過") for m in pl)
      and all(m.get("sent_utc") for m in rs), "manifest：每個請求有預定列（主機、方法、預檢）、送出時刻列與結果列")
check(all(os.path.exists(os.path.join(out, m["raw_saved_as"])) and
          __import__("hashlib").sha256(open(os.path.join(out, m["raw_saved_as"]), "rb").read()).hexdigest() == m["raw_sha256"] for m in rs),
      "原始位元組已保存，可由落盤檔重算雜湊")
check(sorted(os.listdir(out)) == ["ledger.json", "manifest.jsonl", "r3_candidates.json", "raw", "summary.json"], "輸出位置為 stage1a/ 下的 raw/ 與 manifest（無 run_ 子目錄）")
check(json.load(open(os.path.join(out, "ledger.json"), encoding="utf-8"))["sent"] == 4, "請求計數帳＝4")
check(outcome(lambda: s1.load_approval(ap))[0] == "stop", "同一核准再執行 → 拒絕")

r, srv, a, summ, man, out, ap = flow([resp(302, b"", {"Location": "/robots2.txt"})])
check(r[0] == "blocked" and all_guard() and len(srv.reqs) == 1 and summ["status"] == "blocked" and any(m["event"] == "result" and m["outcome"] == "blocked" for m in man),
      "R1 任何 3xx → 持久停止、不跟隨、manifest 有結果列")
r, srv, a, summ, man, out, ap = flow([resp(404, b"nf")]); check(r[0] == "blocked" and all_guard(), "R1 404 → 持久停止")
r, srv, a, summ, man, out, ap = flow([resp(200, b"<html>index</html>", {"Content-Type": "text/html"})]); check(r[0] == "blocked" and "HTML" in r[1], "R1 回 HTML → 持久停止")
r, srv, a, summ, man, out, ap = flow([resp(200, b"maintenance", {"Content-Type": "text/plain"})]); check(r[0] == "blocked" and "robots 無法判定" in r[1], "R1 內容不是 robots → 持久停止")
r, srv, a, summ, man, out, ap = flow(None, cc=cc_raise(socket.gaierror(1, "x")))
check(r[0] == "blocked" and all_guard() and any(m["event"] == "result" and m["outcome"] == "temp_failure" for m in man), "R1 暫時失敗（DNS）→ 持久停止、不重試、有結果列")
r, srv, a, summ, man, out, ap = flow([resp(200, b"User-agent: *\nDisallow: /\n")])
check(r == ("ok", 1) and len(srv.reqs) == 1 and summ["status"] == "stopped_robots_disallow_home", "robots 禁止首頁 → 不送 R2")
r, srv, a, summ, man, out, ap = flow([resp(200, b"User-agent: taiwan-signal-research\nDisallow: /\n")]); check(r == ("ok", 1) and len(srv.reqs) == 1, "robots 對本 UA 禁止 → 不送 R2")
r, srv, a, summ, man, out, ap = flow([resp(200, b"User-agent: *\nCrawl-delay: 120\n")]); check(r == ("ok", 1) and summ["status"] == "stopped_crawl_delay", "crawl-delay 超過 60 秒 → 停止回報")
SLEEPS.clear(); r, srv, a, summ, man, out, ap = flow([resp(200, b"User-agent: *\nCrawl-delay: 7\n"), resp(200, HOME), resp(200, DOC), resp(200, DOC)])
check(r == ("ok", 0) and summ["r1"]["interval_used"] == 7.0, "crawl-delay 7 秒 → 間隔改用 7 秒")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(301, b"", {"Location": "/zh-tw"})])
check(r == ("ok", 1) and len(srv.reqs) == 2 and summ["status"] == "stopped_r2_not_ok", "R2 3xx → 不跟隨、停止回報")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(200, b"<html><head><title>x</title></head><body><div id=app></div>" + "載入中。".encode() * 600 + b"<script src=/a.js></script></body></html>")])
check(r == ("ok", 0) and summ["status"] == "done_no_r3" and len(srv.reqs) == 2, "首頁需 JavaScript、無合格連結 → 不猜路徑，回報未找到")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(200, HOME), resp(302, b"", {"Location": "/dataset/9"}), resp(200, DOC)])
check(r == ("ok", 0) and len(srv.reqs) == 4 and summ["r3_results"][0]["result"].startswith("放棄"), "R3 3xx → 放棄該頁、不跟隨、不補選")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(200, HOME), resp(404, b"nf")])
check(r[0] == "blocked" and len(srv.reqs) == 3, "R3 404 → 依優先順序持久停止")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(200, HOME), resp(302, b"", {"Location": "https://www.tpex.org.tw/"})])
check(r[0] == "blocked" and len(srv.reqs) == 3, "R3 3xx 指向封鎖主機 → 持久停止")
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK)] + [resp(503, b"<html>" + b"busy " * 400 + b"</html>")] * 3)
check(r[0] == "stop" and len(srv.reqs) == 4 and not all_guard() and len([m for m in man if m.get("outcome") == "temp_failure"]) == 3, "R2 連續 3 次 503 → 停止本程式、每次都有結果列")
busy = resp(503, b"<html>" + b"busy " * 400 + b"</html>")
MANY = ('<html><head><title>t</title></head><body>' + "資料。" * 600 + "".join(f'<a href="/doc{i}">API 說明{i}</a>' for i in range(10)) + "</body></html>").encode()
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK), resp(200, MANY)] + [busy, resp(200, DOC)] * 3)
check(r == ("ok", 0) and len(srv.reqs) == 8 and summ["requests_sent"] == 8 and json.load(open(os.path.join(out, "ledger.json"), encoding="utf-8"))["sent"] == 8
      and any(m["event"] == "quota_exhausted" for m in man), f"重試計入額度：8 個請求後停止、第 4 頁不送（實際 {len(srv.reqs)}）")
def ro(d, ap, out): os.chmod(ap, 0o444)
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK)], pre=ro); os.chmod(ap, 0o666)
check(r[0] == "stop" and len(srv.reqs) == 0, "核准紀錄無法標為已消耗 → 不送任何請求")
ORIG_BS = s1.Run.before_send
def tamper(d, ap, out):
    orig = ORIG_BS
    def bs2(self, url):
        a = json.load(open(ap, encoding="utf-8")); a["claim_token"] = "other"; json.dump(a, open(ap, "w", encoding="utf-8")); s1.Run.before_send = orig; orig(self, url)
    s1.Run.before_send = bs2
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK)], pre=tamper); s1.Run.before_send = ORIG_BS
check(r[0] == "stop" and len(srv.reqs) == 0, "送出前核准認領碼被改 → 不送")
ORIG_W = s1._write_json_atomic
def ledger_break(d, ap, out):
    orig = ORIG_W
    def w(p, obj):
        if p.endswith("ledger.json") and obj.get("sent", 0) >= 1: raise OSError("disk")
        return orig(p, obj)
    s1._write_json_atomic = w
r, srv, a, summ, man, out, ap = flow([resp(200, ROBOTS_OK)], pre=ledger_break)
s1._write_json_atomic = ORIG_W
check(r[0] == "stop" and len(srv.reqs) == 0, "請求計數帳寫入失敗 → 不送")
def flow2(responses):
    d = fresh(); out = os.path.join(d, "out"); ap = mk_approval(d); srv = Local(responses)
    orig = s1.Run.record
    def rec2(self, info):
        import shutil; shutil.rmtree(os.path.join(self.dir, "raw")); open(os.path.join(self.dir, "raw"), "w").write("file"); orig(self, info)
    s1.Run.record = rec2
    r = outcome(lambda: s1._run_impl(ap, s1.SCOPE_DOC, out)); s1.Run.record = orig
    return r, srv
r, srv = flow2([resp(200, ROBOTS_OK)])
check(r[0] == "stop" and "保存失敗" in r[1] and len(srv.reqs) == 1, "回應保存失敗 → 停止本程式（不繼續送下一個）")

# ---------- 12. 解除程式 ----------
d = fresh(); r = F("https://www.tpex.org.tw/")
u = json.load(open(g.GUARDS[0], encoding="utf-8"))["utc"]
for label, args in [("確認出處太短", ("短", s1.SCOPE_DOC, "t", u)), ("時間不符", ("2026-11-18 測試：『解除』", s1.SCOPE_DOC, "t", "1999")),
                    ("範圍文件不存在", ("2026-11-18 測試：『解除』", os.path.join(d, "none.md"), "t", u))]:
    try: rel.release(*args); ok = False
    except SystemExit: ok = True
    check(ok and all_guard(), f"解除：{label} → 拒絕、停止紀錄不動")
bad = os.path.join(os.path.dirname(g.GUARDS[0]), "released"); open(bad, "w").write("not a dir")
try: rel.release("2026-11-18 測試：『解除』", s1.SCOPE_DOC, "t", u); ok = False
except (SystemExit, OSError): ok = True
check(ok and all_guard(), "解除：稽核紀錄寫不進去 → 不解除（兩處停止紀錄都還在）")
os.remove(bad)
orig_replace = os.replace; calls = []
def rep_fail(a, b):
    calls.append(a)
    if len([c for c in calls if c.endswith("datagov_blocked.json")]) == 2 and a.endswith("datagov_blocked.json"): raise OSError("disk")
    return orig_replace(a, b)
os.replace = rep_fail
try: rel.release("2026-11-18 測試：『解除』", s1.SCOPE_DOC, "t", u); ok = False
except OSError: ok = True
os.replace = orig_replace
check(ok and any_guard() and outcome(lambda: g.check())[0] == "blocked", "解除：第二處搬移失敗 → 仍有停止紀錄、仍然禁送")
d = fresh(); F("https://www.tpex.org.tw/"); u = json.load(open(g.GUARDS[0], encoding="utf-8"))["utc"]; outs2 = []
def rr():
    try: outs2.append(len(rel.release("2026-11-18 測試：『解除』", s1.SCOPE_DOC, "t", u)))
    except SystemExit as e: outs2.append(str(e))
ths = [threading.Thread(target=rr) for _ in range(2)]; [x.start() for x in ths]; [x.join() for x in ths]
check(sorted(map(str, outs2)) == ["0", "2"] and not any_guard(), f"解除：兩個同時執行 → 只有一個搬移、另一個看到沒有停止紀錄（{outs2}）")

# ---------- 13. 正式執行防呆與未碰真實檔案 ----------
os.environ["TS_DATAGOV_TEST"] = "1"   # 舊版的放行環境變數：新版不得因此放行
for label, setup in [("_TARGET", lambda: setattr(g, "_TARGET", ("127.0.0.1", 1))), ("_TLS", lambda: setattr(g, "_TLS", False)),
                     ("_create_connection", lambda: setattr(g, "_create_connection", cc_raise(OSError())))]:
    g._TARGET = None; g._TLS = True; g._create_connection = REAL_CC; setup()
    r = outcome(lambda: s1.run())
    check(r[0] == "stop" and "測試掛鉤" in r[1], f"測試掛鉤 {label} 未復原 → 正式入口拒絕（設了環境變數也一樣）")
del os.environ["TS_DATAGOV_TEST"]
g._TARGET = None; g._TLS = True; g._create_connection = REAL_CC; g.GUARDS = REAL_GUARDS
check({p: os.path.exists(p) for p in tpex_guard.GUARDS} == REAL_TPEX, "tpex_guard 停止紀錄未被讀改")
check((open(s1.APPROVAL_PATH, "rb").read() if os.path.exists(s1.APPROVAL_PATH) else None) == REAL_APPROVAL_BYTES, "真實核准紀錄未被改動（仍未消耗）")
check(os.path.exists(s1.OUT_ROOT) == REAL_OUT_EXISTS, "真實輸出目錄未被建立")
check({p: os.path.exists(p) for p in REAL_GUARDS} == REAL_GUARDS_EXIST, "真實 data.gov.tw 停止紀錄狀態未變")

print(f"\n{'全部通過' if not FAILS else f'失敗 {len(FAILS)} 項'}")
sys.exit(1 if FAILS else 0)
