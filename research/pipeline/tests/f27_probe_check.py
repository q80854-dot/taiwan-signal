"""F27 階段 0 探測程式離線測試（F27 規劃 §3 驗收；第 14 版依 Codex 程式審查第 1–13 輪補強）。
只連本機假伺服器（127.0.0.1；明文與以測試 CA 簽發的 TLS），不連外網。用法：python tests/f27_probe_check.py"""
import os, sys, json, time, gzip, hashlib, tempfile, shutil, threading, subprocess, datetime, http.server, socketserver, ssl, collections
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import f27_probe as P
import f27_child as C
import locks

FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))


TESTCHILD = os.path.join(HERE, "tests", "f27_testchild.py")
BIG_HTML = ("<html><head><title>終止上市公司</title></head><body>" + "<p>終止上市日期 公司名稱 上市編號</p>" * 200 + "</body></html>").encode("utf-8")
HITS = collections.Counter()
FLAKY = {"n": 0}


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def _slow(self, code, first=b"", second=b""):
        self.send_response(code); self.send_header("Content-Length", "200000"); self.end_headers()
        self.wfile.write(first); self.wfile.flush()
        if second:
            time.sleep(0.3); self.wfile.write(second); self.wfile.flush()
        for _ in range(400):
            self.wfile.write(b"a"); self.wfile.flush(); time.sleep(0.05)

    def do_GET(self):
        full = self.path; p = full.split("?")[0]; HITS[full] += 1; HITS["*"] += 1
        try:
            if p == "/ok":
                self._send(200, BIG_HTML, [("Content-Type", "text/html; charset=utf-8")])
            elif p == "/500":
                self._send(500, b"err")
            elif p == "/flaky":
                FLAKY[full] = FLAKY.get(full, 0) + 1
                self._send(500, b"e") if FLAKY[full] % 2 == 1 else self._send(200, BIG_HTML)
            elif p == "/404":
                self._send(404, b"nf")
            elif p == "/403fast":
                self._send(403, b"no")
            elif p == "/429fast":
                self._send(429, b"slow down")
            elif p == "/redir_off":
                self._send(302, b"", [("Location", "https://evil.example/x")])
            elif p == "/redir_multi":
                self._send(302, b"", [("Location", "/zh/a"), ("Location", "https://evil.example/b")])
            elif p == "/redir_tab":
                self._send(302, b"", [("Location", "https://www.twse.com.tw/a\tb")])
            elif p == "/redir_https_only":
                self._send(302, b"", [("Location", "https://")])
            elif p == "/redir_proto_rel":
                self._send(302, b"", [("Location", "//evil.example/x")])
            elif p == "/redir_bad":
                self._send(302, b"", [("Location", "https://[bad")])
            elif p == "/redir_on":
                self._send(302, b"", [("Location", "/zh/other")])
            elif p == "/slowblock":
                self._slow(200, b"<html><p>" + b"y" * 70000 + b"Access Den", b"ied</p>")   # 標記跨兩次讀取
            elif p == "/gzipped":
                self._send(200, b"\x1f\x8b\x08\x00" + b"x" * 50, [("Content-Encoding", "gzip")])
            elif p == "/longblock":
                self._send(200, BIG_HTML.replace(b"</body>", b"<p>Access Denied</p></body>"))
            elif p == "/block":
                self._send(200, b"<html><title>Just a moment...</title>cf_chl</html>")
            elif p == "/big":
                self._send(200, b"x" * 5000)
            elif p == "/short":
                self.send_response(200); self.send_header("Content-Length", "1000"); self.end_headers()
                self.wfile.write(b"x" * 10); self.wfile.flush(); self.close_connection = True
            elif p == "/slowhead":
                time.sleep(8); self._send(200, BIG_HTML)
            elif p == "/slowbody":
                self._slow(200)
            elif p == "/403slow":
                self._slow(403)
            elif p == "/chunked_gap":                     # 分塊回應：第一塊立即送出，間隔後才送下一塊的長度行與資料
                self.send_response(200); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
                self.wfile.write(b"3\r\nabc\r\n"); self.wfile.flush()
                time.sleep(1.6)
                self.wfile.write(b"3\r\ndef\r\n0\r\n\r\n"); self.wfile.flush()
            elif p == "/badstatus":                        # 狀態列無法解析（伺服器有回應）
                self.wfile.write(b"XYZ garbage\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/bad_hdr503":                       # 合法狀態列 503，但有一行缺冒號的標頭
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nX-Bad-Header-Without-Colon\r\nContent-Length: 0\r\n\r\n")
                self.wfile.flush(); self.close_connection = True
            elif p == "/bad_cl":                           # 503＋無效 Content-Length
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: abc\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/dup_cl":                           # 503＋互相矛盾的重複 Content-Length
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 5\r\nContent-Length: 7\r\n\r\nhello"); self.wfile.flush(); self.close_connection = True
            elif p == "/cl_nbsp":                          # 503＋Content-Length「0」後接 0xA0（HTTP 不允許的空白）
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\xa0\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/te_space_cl":                      # 503＋「chunked 」（尾端空白）＋Content-Length: 0，分塊本文含封鎖標記
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nTransfer-Encoding: chunked \r\nContent-Length: 0\r\n\r\n"
                                 b"13\r\n<p>Access Denied</p>\r\n0\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/te_space_only":                     # 503＋「chunked 」（尾端空白），無 Content-Length
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nTransfer-Encoding: chunked \r\n\r\n0\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/te_ok_cl":                         # 503＋合法 chunked＋Content-Length 並存
                self.wfile.write(b"HTTP/1.1 503 Service Unavailable\r\nTransfer-Encoding: chunked\r\nContent-Length: 0\r\n\r\n0\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/cl_huge403":                       # 403＋4,301 位數的 Content-Length
                self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: " + b"9" * 4301 + b"\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/cl_over":                          # 200＋Content-Length: 5，實際送 8 位元組後關閉
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nabcdefgh"); self.wfile.flush(); self.close_connection = True
            elif p == "/cl_dup_over":                      # 200＋Content-Length: 5, 5（相同重複），實際送 8 位元組
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5, 5\r\n\r\nabcdefgh"); self.wfile.flush(); self.close_connection = True
            elif p == "/te_chunked_ok":                    # 合法分塊回應（200）
                self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n"); self.wfile.flush(); self.close_connection = True
            elif p == "/cl_dup_short":                     # 200＋Content-Length: 5, 5（相同重複），只送 3 位元組即關閉
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5, 5\r\n\r\nabc"); self.wfile.flush(); self.close_connection = True
            elif p == "/te_gzip":                          # Transfer-Encoding 非 chunked／identity
                self.send_response(200); self.send_header("Transfer-Encoding", "gzip, chunked"); self.end_headers()
                self.wfile.write(b"\x1f\x8b" + b"z" * 100); self.wfile.flush(); self.close_connection = True
            elif p == "/big5block":                        # Big5 編碼的封鎖頁
                self._send(200, "<html>存取被拒</html>".encode("big5"), [("Content-Type", "text/html; charset=big5")])
            elif p == "/partial_block":
                self._slow(200, b"<html>" + b"x" * 3000 + b"/cdn-cgi/challenge")
            else:
                self._send(404, b"")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, ssl.SSLError):
            pass


class TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


srv = TS(("127.0.0.1", 0), H); PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
U = lambda path: f"https://www.twse.com.tw{path}"

# ---- 測試 CA 與 TLS 伺服器（openssl，離線） ----
CERTD = tempfile.mkdtemp(prefix="f27cert_")
def ossl(*args):
    subprocess.run(["openssl", *args], cwd=CERTD, check=True, capture_output=True)
for ca in ("ca", "ca2"):
    ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{ca}.key", "-out", f"{ca}.pem", "-days", "2", "-subj", f"/CN=Test {ca}",
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
for name, dns in (("good", "www.twse.com.tw"), ("wrong", "wrong.example")):
    open(os.path.join(CERTD, f"{name}.ext"), "w").write(f"subjectAltName=DNS:{dns}\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n")
    ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN={dns}")
    ossl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", f"{name}.pem", "-days", "2",
         "-extfile", f"{name}.ext")


def tls_server(name):
    s = TS(("127.0.0.1", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(os.path.join(CERTD, f"{name}.pem"), os.path.join(CERTD, f"{name}.key"))
    s.socket = ctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, s.server_address[1]


TLS_GOOD, TLS_GOOD_PORT = tls_server("good")
TLS_WRONG, TLS_WRONG_PORT = tls_server("wrong")


def env(aid="A1", test=None, data=None, **kw):
    D = tempfile.mkdtemp(prefix="f27_")
    t = {"port": PORT, "ctl": os.path.join(D, "fixed", "_guard")}; t.update(test or {})
    cfg = P.Config(data_dir=data or os.path.join(D, "data"), fixed_dir=os.path.join(D, "fixed"), test=t, child_script=TESTCHILD,
                   pace=kw.pop("pace", 0.2), t_term=2.5, t_kill=2.8, deadline=3.0, retry_wait=0.1, max_bytes=kw.pop("max_bytes", 1_000_000))
    approve(cfg, aid, **kw)
    return D, cfg


def approve(cfg, aid, expires_s=86400, approved_s=-60, data_root=None, plan=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    P._atomic(cfg.approval_path, {"approval_id": aid, "stage": P.APPROVAL_ID, "status": "active", "plan_sha256_lf": plan or P.plan_sha(cfg.plan_doc),
                                  "caps": P.CAPS, "total": P.TOTAL, "host": P.HOST, "data_root": data_root or cfg.data_root,
                                  "approved_utc": (now + datetime.timedelta(seconds=approved_s)).isoformat(),
                                  "expires_utc": (now + datetime.timedelta(seconds=expires_s)).isoformat()})
    if not os.path.exists(P.ledger_path(cfg, aid)):        # 比照 approve()：核准存在即有初始帳本
        P._atomic(P.ledger_path(cfg, aid), P.new_ledger(cfg, aid))
    reg_p = os.path.join(cfg.ctl, "approval_ids.json")      # 比照 approve()：登記核准 ID
    reg = json.load(open(reg_p, encoding="utf-8")) if os.path.exists(reg_p) else {"ids": []}
    if aid not in reg["ids"]:
        reg["ids"].append(aid); P._atomic(reg_p, reg)


def stops(fn):
    try:
        fn(); return None
    except P.Stop as e:
        return str(e)


def ledger(cfg, aid="A1"):
    return json.load(open(P.ledger_path(cfg, aid), encoding="utf-8"))


def reqs(cfg):
    L = ledger(cfg); d = os.path.join(cfg.base, L["out_dir"])
    return [json.load(open(os.path.join(d, f"req_{e['n']}.json"), encoding="utf-8")) for e in L["entries"] if os.path.exists(os.path.join(d, f"req_{e['n']}.json"))]


def guard_reason(cfg):
    g = [x for x in cfg.guards if os.path.isfile(x)]
    return json.load(open(g[0], encoding="utf-8"))["reason"] if g else None


def _workdirs(cfg):
    n = 0
    if os.path.isdir(cfg.base):
        for root, dirs, files in os.walk(cfg.base):
            n += sum(1 for d in dirs if d.startswith("work_"))
    return n


def calls(cfg, name):
    """各工作資料夾（依嘗試序號）中測試替身記錄的實際呼叫次數。"""
    out = []
    L = ledger(cfg); d = os.path.join(cfg.base, L["out_dir"]) if L["out_dir"] else None
    for e in L["entries"]:
        p = os.path.join(d, f"work_{e['n']}", name)
        out.append(sum(1 for _ in open(p)) if os.path.exists(p) else 0)
    return out


def refused_without_request(cfg, label, path="/ok"):
    h0 = HITS["*"]; w0 = _workdirs(cfg)
    m = stops(lambda: P.get(cfg, "data", U(path)))
    check(m is not None and HITS["*"] == h0 and _workdirs(cfg) == w0, f"{label}：下一次執行拒送、0 個 HTTP 請求、未建立子程序（0 次解析）")


# 1. 網址白名單（不計額度、不送請求）
D, cfg = env()
h0 = HITS["*"]
for bad in ["http://www.twse.com.tw/x", "https://evil.example/x", "https://www.twse.com.tw:8443/x", "https://u:p@www.twse.com.tw/x",
            "https://www.twse.com.tw//x", "https://www.twse.com.tw/中文", "https://www.tpex.org.tw/x", "https://www.twse.com.tw.evil.example/x"]:
    check(stops(lambda: P.get(cfg, "page", bad)) is not None, f"白名單拒送：{bad}")
check(ledger(cfg)["total"] == 0 and HITS["*"] == h0, "白名單拒送：不計額度、伺服器收到 0 個請求")

# 2. 正常
r = P.get(cfg, "page", U("/ok"))[0]; L = ledger(cfg)
raw = gzip.open(os.path.join(cfg.base, L["out_dir"], r["raw_file"]), "rb").read()
check(r["result"] == "ok" and r["status"] == 200 and not r["partial"] and raw == BIG_HTML and r["sha256"] == hashlib.sha256(BIG_HTML).hexdigest(),
      "正常回應：原樣保存、雜湊一致、非 partial")
check(L["total"] == 1 and L["by_bucket"]["page"] == 1 and L["consec_fail"] == 0 and P.read_inflight(cfg) == [] and L["entries"][0]["state"] == "closed",
      "帳本：計 1 次、頁面子額度 1、全域未結案已清空、項目 closed")
check(P.ledger_path(cfg, "A1").startswith(cfg.ctl) and not P.ledger_path(cfg, "A1").startswith(os.path.join(D, "data")) and L["out_dir"].startswith("probe_"),
      "控制狀態在固定目錄（不隨資料根目錄）；原始回應在 probe_<UTC>")
check(r["dns_calls"] == 1 and r["go_utc"] >= r["reserved_utc"], "放行後才解析（1 次）；記錄保留與放行時間")
m = stops(lambda: P.get(cfg, "page", U("/ok")))
check(m is not None and "子額度" in m and ledger(cfg)["total"] == 1, "頁面子額度用罄 → 只禁頁面，不計額度")
r2 = P.get(cfg, "data", U("/redir_on"))[0]
check(r2["result"] == "ok" and r2["status"] == 302, "白名單內重新導向：不跟隨、記錄、不停送")
L2 = ledger(cfg)
check(datetime.datetime.fromisoformat(L2["entries"][1]["go_utc"]) - datetime.datetime.fromisoformat(L2["entries"][0]["go_utc"]) >= datetime.timedelta(seconds=0.2),
      "節流：兩次放行間隔 ≥ pace（以放行時間計）")
shutil.rmtree(D, ignore_errors=True)

# 3. 5xx：重試一次後連續 2 次失敗 → 停送
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/500")))
L = ledger(cfg)
check(m is not None and "consecutive_failures" in m and L["total"] == 2 and L["by_bucket"]["retry"] == 1 and guard_reason(cfg) == "consecutive_failures"
      and len([g for g in cfg.guards if os.path.isfile(g)]) == 2, "5xx：重試一次、連續 2 次失敗即停、兩處停止紀錄")
check(json.load(open(cfg.approval_path, encoding="utf-8"))["status"] == "consumed", "停送後核准改為 consumed")
refused_without_request(cfg, "5xx 停送後")
shutil.rmtree(D, ignore_errors=True)

# 4. 404：不重試、不停送；成功歸零
D, cfg = env()
r = P.get(cfg, "data", U("/404"))
check(len(r) == 1 and r[0]["result"] == "http_4xx" and ledger(cfg)["consec_fail"] == 1 and not any(os.path.isfile(g) for g in cfg.guards), "404：計失敗、不重試、不停送")
check(P.get(cfg, "data", U("/ok"))[0]["result"] == "ok" and ledger(cfg)["consec_fail"] == 0, "成功 → 連續失敗歸零")
shutil.rmtree(D, ignore_errors=True)

# 5. 立即停送：403／429（快、慢）、站外 3xx、封鎖頁、部分本文含封鎖標記
for path, why in (("/403fast", "http_403"), ("/429fast", "http_429"), ("/403slow", "http_403"), ("/redir_off", "redirect_off_whitelist"),
                  ("/block", "block_page"), ("/partial_block", "block_page")):
    D, cfg = env()
    t = time.time(); m = stops(lambda: P.get(cfg, "data", U(path))); el = time.time() - t
    rr = reqs(cfg)
    check(m is not None and why in m and guard_reason(cfg) == why and len(rr) == 1 and (path != "/403slow" or el < 2.5),
          f"{path} → {why} 停送、不重試" + ("（標頭一到即停、未等期限）" if path == "/403slow" else ""))
    if path == "/partial_block":
        check(rr[0]["partial"], "部分本文含封鎖標記：停送且本文標 partial")
    refused_without_request(cfg, f"{path} 停送後")
    shutil.rmtree(D, ignore_errors=True)

# 6. 總期限：標頭延遲、慢速本文、DNS 延遲（兩次嘗試的子程序都須在期限內終止並已不存在）
for path, test, label in (("/slowhead", {}, "標頭延遲"), ("/slowbody", {}, "慢速本文"), ("/ok", {"dns_delay": 8}, "DNS 延遲")):
    D, cfg = env(test=test)
    cfg.child_cutoff = 100.0                         # 本項驗收主程序的期限終止：子程序自身截止調晚，避免與 terminate 同時發生的競態
    m = stops(lambda: P.get(cfg, "data", U(path)))
    rr = reqs(cfg); pids = [e["child_pid"] for e in ledger(cfg)["entries"]]
    check(len(rr) == 2 and all(x["exit_confirm_s"] is not None and x["exit_confirm_s"] <= cfg.deadline and x["killed"] and x["partial"] for x in rr)
          and all(P.pid_alive(p) is False for p in pids),
          f"{label}：兩次嘗試的退出確認皆 ≤ 期限（未四捨五入：{[x['exit_confirm_s'] for x in rr]}）且子程序已不存在")
    check(m is not None and "consecutive_failures" in m, f"{label}：重試一次後連續失敗停送")
    if not (m is not None and "consecutive_failures" in m):   # 診斷（只在失敗時輸出）
        print("  診斷：", m, guard_reason(cfg), [(e.get("state"), e.get("result")) for e in ledger(cfg)["entries"]],
              [(x["result"], x["error"]) for x in rr])
    shutil.rmtree(D, ignore_errors=True)

# 7. 讀取上限、Content-Length 未讀足
D, cfg = env(max_bytes=1000)
stops(lambda: P.get(cfg, "data", U("/big")))
r1 = reqs(cfg)[0]
check(r1["result"] == "over_cap" and r1["partial"] and r1["bytes"] == 1000, "超過讀取上限：截斷於上限、partial、計失敗")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
stops(lambda: P.get(cfg, "data", U("/short")))
r1 = reqs(cfg)[0]
check(r1["result"] in ("short_read", "io_error") and r1["partial"] and ledger(cfg)["consec_fail"] >= 1, f"Content-Length 未讀足：不算成功（{r1['result']}）")
shutil.rmtree(D, ignore_errors=True)

# 8. 全域未結案（換用核准 ID、兩處停止紀錄都未落盤）
D, cfg = env(aid="B2")
P._atomic(cfg.inflight, {"items": [{"approval_id": "A1", "n": 3, "state": "in_flight", "child_pid": 999999}]})
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
check(m is not None and "未結案" in m and guard_reason(cfg) == "unclosed_reservation" and ledger(cfg, "B2")["total"] == 0 and HITS["*"] == h0,
      "換用核准 ID：他核准的未結案保留 → 封存停送、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 9. 同一核准切換資料根目錄 → 拒送
D, cfg = env()
P.get(cfg, "page", U("/ok"))
cfg2 = P.Config(data_dir=os.path.join(D, "data_other"), fixed_dir=os.path.join(D, "fixed"), test=cfg.test, child_script=TESTCHILD, pace=0.2,
                t_term=2.5, t_kill=2.8, deadline=3.0, retry_wait=0.1)
h0 = HITS["*"]; m = stops(lambda: P.get(cfg2, "data", U("/ok")))
check(m is not None and "資料根目錄" in m and HITS["*"] == h0 and ledger(cfg)["total"] == 1, "核准綁定資料根目錄：換目錄 → 拒送、額度不重置")
shutil.rmtree(D, ignore_errors=True)

# 10. 請求鎖被持有
D, cfg = env()
tok = locks.try_acquire(cfg.lock); h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok")))
locks.release(cfg.lock, tok)
check(m is not None and "鎖" in m and ledger(cfg)["total"] == 0 and HITS["*"] == h0, "請求鎖被持有 → 拒送、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 11. 核准檢查
D, cfg = env(plan="0" * 64)
check(stops(lambda: P.get(cfg, "data", U("/ok"))) is not None, "規劃文件雜湊與核准不符 → 拒送")
approve(cfg, "A1", approved_s=-3600, expires_s=7 * 86400)
check(stops(lambda: P.get(cfg, "data", U("/ok"))) is not None, "有效期超過 7 日（7 日＋1 小時）→ 拒送")
approve(cfg, "A1"); a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
check(stops(lambda: P.get(cfg, "data", U("/ok"))) is not None, "核准已 consumed → 拒送")
open(cfg.approval_path, "w").write("{bad")
m = stops(lambda: P.get(cfg, "data", U("/ok")))
check(m is not None and guard_reason(cfg) == "approval_unconfirmed", "核准紀錄無法解析 → 停送並寫停止紀錄")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env(); os.remove(cfg.approval_path)
check(stops(lambda: P.get(cfg, "data", U("/ok"))) is not None and not any(os.path.isfile(g) for g in cfg.guards), "無核准紀錄 → 拒送（不寫停止紀錄）")
shutil.rmtree(D, ignore_errors=True)

# 12. 節流等待期間核准逾期 → 不放行
D, cfg = env(pace=2.0, expires_s=1.5)
P.get(cfg, "page", U("/ok"))
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
L = ledger(cfg)
check(m is not None and "逾期" in m and HITS["*"] == h0 and L["total"] == 1 and P.read_inflight(cfg) == []
      and not os.path.exists(os.path.join(cfg.base, L["out_dir"], "work_2")), "節流等待中核准逾期 → 等待後重查即拒送：不建立子程序、不扣額、0 個請求")
refused_without_request(cfg, "未放行之後")
shutil.rmtree(D, ignore_errors=True)

# 13. 末筆資料額度以可重試失敗結束 → 仍可重試（核准此時尚未 consumed），重試成功後才結束階段
D, cfg = env()
P.get(cfg, "page", U("/ok")); P.get(cfg, "data", U("/ok?1")); P.get(cfg, "data", U("/ok?2"))
rr = P.get(cfg, "data", U("/flaky?last"))
L = ledger(cfg); a = json.load(open(cfg.approval_path, encoding="utf-8"))
check([x["result"] for x in rr] == ["http_5xx", "ok"] and L["by_bucket"]["retry"] == 1 and a["status"] == "consumed" and a["consumed_reason"] == "stage_done",
      "末筆額度失敗 → 重試在核准有效時送出；完成後才以 stage_done 消耗核准")
refused_without_request(cfg, "階段結束後")
shutil.rmtree(D, ignore_errors=True)

# 14. 停止紀錄寫入失敗（兩處分別）→ in_flight 保留 → 下次封存停送
for gi in (0, 1):
    D, cfg = env()
    real_atomic = P._atomic
    def failing(path, obj, _g=cfg.guards[gi]):
        if path == _g:
            raise OSError("注入：停止紀錄寫入失敗")
        return real_atomic(path, obj)
    P._atomic = failing
    try:
        m = stops(lambda: P.get(cfg, "data", U("/403fast")))
    finally:
        P._atomic = real_atomic
    check(m is not None and "寫入失敗" in m and P.read_inflight(cfg) != [] and json.load(open(cfg.approval_path, encoding="utf-8"))["status"] == "active",
          f"停止紀錄第 {gi + 1} 處寫入失敗 → in_flight 保留")
    h0 = HITS["*"]; m2 = stops(lambda: P.get(cfg, "data", U("/ok")))
    check(m2 is not None and "未結案" in m2 and HITS["*"] == h0, f"停止紀錄第 {gi + 1} 處寫入失敗後：下次封存停送、0 個請求")
    shutil.rmtree(D, ignore_errors=True)

# 15. TLS：正例（測試 CA、主機名相符）、不受信任 CA、主機名不符
D, cfg = env(test={"tls": True, "port": TLS_GOOD_PORT, "cafile": os.path.join(CERTD, "ca.pem")})
r = P.get(cfg, "page", U("/ok"))[0]
check(r["result"] == "ok" and r["tls"]["tls"] and r["tls"]["version"] and r["tls"]["verified_chain_sha256"] == [hashlib.sha256(ssl.PEM_cert_to_DER_cert(open(os.path.join(CERTD, f), encoding="ascii").read())).hexdigest() for f in ("good.pem", "ca.pem")] and ("DNS", "www.twse.com.tw") in [tuple(x) for x in r["tls"]["subjectAltName"]],
      "TLS 正例：憑證鏈與主機名驗證通過，已驗證憑證鏈雜湊＝預期的葉憑證與 CA")
shutil.rmtree(D, ignore_errors=True)
for port, ca, label in ((TLS_GOOD_PORT, "ca2.pem", "不受信任的 CA"), (TLS_WRONG_PORT, "ca.pem", "主機名不符")):
    D, cfg = env(test={"tls": True, "port": port, "cafile": os.path.join(CERTD, ca)})
    m = stops(lambda: P.get(cfg, "page", U("/ok")))
    check(m is not None and guard_reason(cfg) == "tls_verify_error" and len(reqs(cfg)) == 1, f"TLS 反例（{label}）→ 不重試、停送")
    shutil.rmtree(D, ignore_errors=True)

# 16. 主程序放行後異常退出 → 子程序被作業系統終止；下次封存停送
D, cfg = env()
drv = os.path.join(D, "driver.py")
open(drv, "w", encoding="utf-8").write(f"""import sys
sys.path.insert(0, {HERE!r})
import f27_probe as P
cfg = P.Config(data_dir={os.path.join(D, 'data')!r}, fixed_dir={os.path.join(D, 'fixed')!r}, test={{"port": {PORT}, "ctl": {os.path.join(D, 'fixed', '_guard')!r}}},
               child_script={TESTCHILD!r}, pace=0.2, t_term=50, t_kill=55, deadline=60, retry_wait=0.1)
P.get(cfg, "data", "https://www.twse.com.tw/slowbody")
""")
dp = subprocess.Popen([sys.executable, "-I", drv]); cp = None
for _ in range(150):
    time.sleep(0.1)
    try:
        it = P.read_inflight(cfg)
        if it:
            L = json.load(open(P.ledger_path(cfg, "A1"), encoding="utf-8"))
            fl = [x for x in it if x.get("state") == "in_flight"]
            if fl and L.get("out_dir") and os.path.exists(os.path.join(cfg.base, L["out_dir"], "work_1", "head.json")):
                cp = fl[0]["child_pid"]; break
    except Exception:
        pass
dp.kill(); dp.wait(10)
for _ in range(50):                                   # TerminateProcess／Job 關閉為非同步：輪詢至多 5 秒確認子程序已退出
    if cp is None or P.pid_alive(cp) is False:
        break
    time.sleep(0.1)
check(cp is not None and P.pid_alive(cp) is False, "主程序被強制結束 → Job Object 使子程序隨之終止（5 秒內確認退出）")
approve(cfg, "B2")
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
check(m is not None and guard_reason(cfg) == "unclosed_reservation" and HITS["*"] == h0 and ledger(cfg, "B2")["total"] == 0,
      "真實崩潰遺留 in_flight 後換核准 B → 全域封存停送、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 17. 子程序剛建立、未加入 Job、未放行時主程序結束 → 子程序自行結束、從未解析或連線
D, cfg = env()
wd = os.path.join(D, "wd"); os.makedirs(wd)
drv = os.path.join(D, "driver2.py")
open(drv, "w", encoding="utf-8").write(f"""import sys, os
sys.path.insert(0, {HERE!r})
import f27_probe as P
cfg = P.Config(data_dir={os.path.join(D, 'data')!r}, fixed_dir={os.path.join(D, 'fixed')!r}, test={{"port": {PORT}, "ctl": "x"}}, child_script={TESTCHILD!r})
p = P._spawn(cfg, {wd!r}, "/ok", "*/*")
print(p.pid, flush=True)
os._exit(0)
""")
h0 = HITS["*"]
cpid = int(subprocess.run([sys.executable, "-I", drv], capture_output=True, text=True, timeout=30).stdout.strip())
for _ in range(60):
    if P.pid_alive(cpid) is False:
        break
    time.sleep(0.25)
check(P.pid_alive(cpid) is False and os.path.exists(os.path.join(wd, "never_released.json")) and not os.path.exists(os.path.join(wd, "dns_calls.log"))
      and HITS["*"] == h0, "未放行即失去主程序 → 子程序自行結束、解析 0 次、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 18. 正式路徑：入口拒絕測試設定；正式子程序固定主機／埠／TLS 驗證、自驗路徑
D, cfg = env()
def refuses(c):
    try:
        P.main(["status"], config_factory=lambda: c); return False
    except SystemExit:
        return True
c_test_only = P.Config(data_dir=os.path.join(D, "data"), fixed_dir=os.path.join(D, "fixed"), test={"port": PORT})
c_child_only = P.Config(data_dir=os.path.join(D, "data"), fixed_dir=os.path.join(D, "fixed"), child_script=TESTCHILD)
check(refuses(c_test_only), "正式入口：只帶測試設定 → 拒絕執行")
check(refuses(c_child_only), "正式入口：只帶替身子程序 → 拒絕執行")
pc = C.prod_conn(5)
check(pc.host == "www.twse.com.tw" and pc.port == 443 and pc._context.verify_mode == ssl.CERT_REQUIRED and pc._context.check_hostname
      and not (pc._context.verify_flags & ssl.VERIFY_X509_STRICT), "正式子程序連線：固定 www.twse.com.tw:443、CERT_REQUIRED＋主機名驗證、只清除 STRICT")
src = open(os.path.join(HERE, "f27_child.py"), encoding="utf-8").read()
check('job["host"]' not in src and "job.get(\"test\")" not in src and "connect_host" not in src, "正式子程序不讀 job.json 的主機、埠或測試設定")
check(all(not C.path_ok(p) for p in ("x", "//a", "/a/../b", "/中", "/a;b", "/a\\b")) and C.path_ok("/zh/listed/suspend-listing.html?x=1"), "子程序自行驗證路徑")
shutil.rmtree(D, ignore_errors=True)

# 19. 節流等待中核准被換成另一個有效核准 → 不放行、不覆寫新核准
D, cfg = env(pace=2.0)
P.get(cfg, "page", U("/ok"))
def swap():
    time.sleep(0.5); approve(cfg, "B9")
th = threading.Thread(target=swap); th.start()
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok"))); th.join()
a = json.load(open(cfg.approval_path, encoding="utf-8"))
check(m is not None and HITS["*"] == h0 and a["approval_id"] == "B9" and a["status"] == "active"
      and guard_reason(cfg) in ("approval_changed_before_release", "approval_changed_during_run"), "節流中換成另一有效核准 → 不放行、0 個請求、新核准檔未被覆寫、寫停止紀錄")
refused_without_request(cfg, "換核准停送後")
shutil.rmtree(D, ignore_errors=True)

# 20. 收到 403 但標頭交付失敗 → 封存停送、不重試
D, cfg = env(test={"drop_head": True})
m = stops(lambda: P.get(cfg, "data", U("/403fast")))
check(m is not None and "head_delivery_failed" in m and len(reqs(cfg)) == 1 and guard_reason(cfg) == "head_delivery_failed",
      "已收到回應但標頭未能交付 → 停送、不重試")
refused_without_request(cfg, "標頭交付失敗後")
shutil.rmtree(D, ignore_errors=True)

# 21. 同一網址重試成功後再次提交 → 拒送
D, cfg = env()
rr = P.get(cfg, "data", U("/flaky?same"))
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", "https://www.twse.com.tw:443/flaky?same"))
check([x["result"] for x in rr] == ["http_5xx", "ok"] and m is not None and "同一網址" in m and HITS["*"] == h0 and ledger(cfg)["total"] == 2,
      "同一請求目標已嘗試 2 次 → 以等價網址（明寫 :443）再提交仍拒送、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 22. 牆鐘向前跳動 → 節流仍以單調時間保證（兩次連線開始間隔 ≥ pace）
D, cfg = env(pace=1.5)
P.get(cfg, "page", U("/ok"))
real_time = P.time.time
class _T:
    def __getattr__(self, k):
        return getattr(time, k)
    def time(self):
        return real_time() + 3600
P.time = _T()
try:
    P.get(cfg, "data", U("/ok"))
finally:
    P.time = time
rr = reqs(cfg)
check(rr[1]["net_start_mono"] - rr[0]["net_start_mono"] >= cfg.pace and rr[1]["go_mono"] - rr[0]["go_mono"] >= cfg.pace,
      f"牆鐘跳動 1 小時：兩次連線開始間隔仍 ≥ {cfg.pace} 秒（{rr[1]['net_start_mono'] - rr[0]['net_start_mono']:.3f}）")
shutil.rmtree(D, ignore_errors=True)

# 23. 標頭處理延遲跨過期限 → 不接受逾期退出，封存停送
D, cfg = env()
real_ps = P._pipe_state
state = {"slept": False}
def slow_ps(proc):
    r = real_ps(proc)
    if r[2] is not None and not state["slept"]:
        state["slept"] = True; time.sleep(cfg.deadline + 0.5)
    return r
P._pipe_state = slow_ps
try:
    m = stops(lambda: P.get(cfg, "data", U("/slowbody")))
finally:
    P._pipe_state = real_ps
check(m is not None and guard_reason(cfg) == "child_not_exited_in_time" and P.read_inflight(cfg) != [], "標頭處理跨過期限 → 封存停送、in_flight 保留")
shutil.rmtree(D, ignore_errors=True)

# 24. 走完六筆總額度 → 第六筆寫兩處 quota_exhausted；下一次 0 DNS／0 HTTP
D, cfg = env()
P.get(cfg, "page", U("/ok"))
P.get(cfg, "data", U("/flaky?a")); P.get(cfg, "data", U("/flaky?b"))
m = stops(lambda: P.get(cfg, "data", U("/ok")))
L = ledger(cfg)
check(m is not None and "quota_exhausted" in m and L["total"] == 6 and L["by_bucket"] == {"page": 1, "data": 3, "retry": 2}
      and len([g for g in cfg.guards if os.path.isfile(g)]) == 2 and guard_reason(cfg) == "quota_exhausted", "第六筆用罄總額度 → 兩處 quota_exhausted 停止紀錄")
refused_without_request(cfg, "總額度用罄後")
shutil.rmtree(D, ignore_errors=True)

# 25. 直接啟動正式子程序並送放行記號（無對應保留）→ 拒絕連線
D = tempfile.mkdtemp(prefix="f27_direct_")
wd = os.path.join(D, "wd"); os.makedirs(wd)
json.dump({"path": "/ok", "ua": "x", "max_bytes": 100, "socket_timeout": 5}, open(os.path.join(wd, "job.json"), "w"))
cp = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "f27_child.py"), wd], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
out, _ = cp.communicate(b"GO " + b"a" * 32 + b" 1e18\n", timeout=20)
check(os.path.exists(os.path.join(wd, "unauthorized.json")) and not os.path.exists(os.path.join(wd, "dns_calls.log")) and b"NET" not in out,
      "直接啟動正式子程序（無保留）→ 未授權、不解析、不連線")
shutil.rmtree(D, ignore_errors=True)

# 26. 重試退避中核准被換 → 不送重試、不覆寫
D, cfg = env()
cfg.retry_wait = 1.0
def swap2():
    time.sleep(0.5); approve(cfg, "C3")
th = threading.Thread(target=swap2); th.start()
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/500?r"))); th.join()
a = json.load(open(cfg.approval_path, encoding="utf-8"))
check(m is not None and HITS["*"] == h0 + 1 and a["approval_id"] == "C3" and a["status"] == "active" and guard_reason(cfg) == "approval_changed_during_run",
      "重試退避中換核准 → 不送重試（只 1 個請求）、新核准未被覆寫、停送")
shutil.rmtree(D, ignore_errors=True)

# 27. 無效 HEAD、管道靜默（實際有回應）→ 停送、不重試
for opt, why in (("bad_head", "head_delivery_failed"), ("silent_pipe", "head_delivery_failed")):
    D, cfg = env(test={opt: True})
    m = stops(lambda: P.get(cfg, "data", U("/ok?" + opt)))
    check(m is not None and why in m and len(reqs(cfg)) == 1 and guard_reason(cfg) == why, f"{opt} → {why} 停送、不重試")
    shutil.rmtree(D, ignore_errors=True)

# 28. 放行後到實際解析前的延遲 → 節流以實際解析開始計
for test, label in (({"pre_dns_delay": 1.0}, "放行後解析前延遲 1 秒"), ({"delay_after_say": 1.0}, "NET 回報後延遲 1 秒")):
    D, cfg = env(pace=1.5, test=test)
    P.get(cfg, "page", U("/ok")); P.get(cfg, "data", U("/ok?2"))
    od = os.path.join(cfg.base, ledger(cfg)["out_dir"])
    starts = [float(open(os.path.join(od, f"work_{i}", "resolver_start.log")).readline()) for i in (1, 2)]
    check(starts[1] - starts[0] >= cfg.pace, f"{label}：兩次底層解析實際開始間隔 ≥ pace（{starts[1] - starts[0]:.3f} 秒）")
    shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
shutil.rmtree(D, ignore_errors=True)

# 29. 節流長於子程序放行等待 → 先等再建立子程序，子程序照常放行
D, cfg = env(pace=11.0)
P.get(cfg, "page", U("/ok")); r2 = P.get(cfg, "data", U("/ok?2"))[0]
w2 = os.path.join(cfg.base, ledger(cfg)["out_dir"], "work_2")
check(r2["result"] == "ok" and not os.path.exists(os.path.join(w2, "never_released.json")), "節流 11 秒（長於子程序 10 秒放行等待）→ 先等再建立子程序、正常放行")
shutil.rmtree(D, ignore_errors=True)

# 30. GO 寫入失敗 → 不放行、停送
D, cfg = env()
real_spawn = P._spawn
class BadIn:
    def write(self, b):
        raise BrokenPipeError("注入")
    def flush(self):
        pass
def spawn_bad(*a, **k):
    pr = real_spawn(*a, **k); pr.stdin = BadIn(); return pr
P._spawn = spawn_bad
try:
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
finally:
    P._spawn = real_spawn
check(m is not None and "go_write_failed" in m and HITS["*"] == h0 and guard_reason(cfg) == "go_write_failed"
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)), "放行記號寫入失敗 → 停送、0 個請求、該筆保留不結案")
shutil.rmtree(D, ignore_errors=True)

# 31. 停止紀錄狀態無法確認、請求鎖無法確認 → 寫停止紀錄
D, cfg = env()
real_ex = P.exists_strict
def ex_bad(p):
    if p == cfg.guards[1]:
        raise P.Unknown("注入")
    return real_ex(p)
P.exists_strict = ex_bad
try:
    m = stops(lambda: P.get(cfg, "data", U("/ok")))
finally:
    P.exists_strict = real_ex
check(m is not None and guard_reason(cfg) == "guard_unconfirmed", "停止紀錄狀態無法確認 → 停送並寫停止紀錄")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
real_la = P.lock_acquire
P.lock_acquire = lambda c: (_ for _ in ()).throw(P.Unknown("注入：鎖無法確認"))
try:
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
finally:
    P.lock_acquire = real_la
check(m is not None and guard_reason(cfg) == "lock_unconfirmed" and HITS["*"] == h0, "請求鎖無法確認 → 停送並寫停止紀錄、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 32. 核准寫入工具：鎖內寫、拒絕覆寫 active、鎖被佔用時拒絕、記錄綁定資料根目錄與規劃雜湊
D, cfg = env()
os.remove(cfg.approval_path)
rec = P.approve(cfg, "Z1", 24)
check(rec["status"] == "active" and rec["data_root"] == cfg.data_root and rec["plan_sha256_lf"] == P.plan_sha(cfg.plan_doc)
      and P.load_approval(cfg)["approval_id"] == "Z1", "核准工具：寫入 active 核准（綁定資料根目錄與規劃雜湊、可通過檢查）")
check(stops(lambda: P.approve(cfg, "Z2", 24)) is not None, "核准工具：已有 active 核准 → 拒絕覆寫")
tok = locks.try_acquire(cfg.lock)
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
m = stops(lambda: P.approve(cfg, "Z3", 24)); locks.release(cfg.lock, tok)
check(m is not None and "鎖" in m, "核准工具：請求鎖被佔用 → 拒絕寫入")
check(stops(lambda: P.approve(cfg, "Z1", 24)) is not None and stops(lambda: P.approve(cfg, "Z4", 200)) is not None, "核准工具：ID 不可重複、有效時數 ≤ 168")
shutil.rmtree(D, ignore_errors=True)

# 33. 有效核准但帳本遺失 → 封存停送（不得重置額度）
D, cfg = env()
P.get(cfg, "page", U("/ok"))
os.remove(P.ledger_path(cfg, "A1"))
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?x")))
check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, "帳本遺失 → 封存停送、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 34. 重試退避中核准被移除 → 寫停止紀錄（不只拒送）
D, cfg = env()
cfg.retry_wait = 1.0
def rm_later():
    time.sleep(0.5); os.remove(cfg.approval_path)
th = threading.Thread(target=rm_later); th.start()
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/500?rm"))); th.join()
check(m is not None and HITS["*"] == h0 + 1 and guard_reason(cfg) == "approval_changed_during_run", "重試退避中核准被移除 → 停送並寫停止紀錄、不送重試")
approve(cfg, "A1"); a = json.load(open(cfg.approval_path, encoding="utf-8"))
refused_without_request(cfg, "核准恢復後（停止紀錄仍在）")
shutil.rmtree(D, ignore_errors=True)

# 35. 長篇 200 頁面正文含一般封鎖標記 → 停送
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/longblock")))
check(m is not None and "block_page" in m and guard_reason(cfg) == "block_page" and len(reqs(cfg)) == 1, "長篇 200 頁面正文含 Access Denied → 停送、不重試")
shutil.rmtree(D, ignore_errors=True)

# 36. NET 非有限值 → 停送
D, cfg = env(test={"nan_net": True})
m = stops(lambda: P.get(cfg, "data", U("/ok?nan")))
check(m is not None and guard_reason(cfg) == "head_delivery_failed", "管道回報 NET nan → 格式不符、停送")
shutil.rmtree(D, ignore_errors=True)

# 37. GO 的 flush 失敗（交付狀態不明）→ 停送、不重試
D, cfg = env()
class BadFlush:
    def write(self, b):
        return len(b)
    def flush(self):
        raise OSError("注入：flush 失敗")
def spawn_bf(*a, **k):
    pr = real_spawn(*a, **k); pr.stdin = BadFlush(); return pr
P._spawn = spawn_bf
try:
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok")))
finally:
    P._spawn = real_spawn
check(m is not None and "go_write_failed" in m and HITS["*"] == h0 and ledger(cfg)["total"] == 1 and guard_reason(cfg) == "go_write_failed",
      "放行記號 flush 失敗 → 停送、不重試、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 38. 核准 ID 在其他核准之後也不可重用
D, cfg = env(); os.remove(cfg.approval_path)
for aid in ("Q1", "Q2"):
    P.approve(cfg, aid, 1)
    a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
os.remove(P.ledger_path(cfg, "Q1"))
check(stops(lambda: P.approve(cfg, "Q1", 1)) is not None, "核准 ID 經過 Q1→Q2 後再用 Q1（同名帳本已刪除）→ 仍因 ID 登記拒絕")
shutil.rmtree(D, ignore_errors=True)

# 39. 帳本某筆缺 target（其他欄位完好）→ 封存停送
D, cfg = env()
P.get(cfg, "data", U("/flaky?t"))
L = ledger(cfg); del L["entries"][0]["target"]; P._atomic(P.ledger_path(cfg, "A1"), L)
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/flaky?t")))
check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, "帳本項目缺 target → 封存停送、0 個請求（不能藉此放寬同網址上限）")
shutil.rmtree(D, ignore_errors=True)

# 40. 重試退避中核准異動、且兩處停止紀錄都寫不成 → 全域未結案檔封存；恢復核准後仍拒送
D, cfg = env()
cfg.retry_wait = 1.0
a_orig = json.load(open(cfg.approval_path, encoding="utf-8"))
def rm2():
    time.sleep(0.5); os.remove(cfg.approval_path)
real_atomic = P._atomic
def fail_guards(path, obj):
    if path in cfg.guards:
        raise OSError("注入：停止紀錄寫入失敗")
    return real_atomic(path, obj)
th = threading.Thread(target=rm2); th.start()
P._atomic = fail_guards
try:
    m = stops(lambda: P.get(cfg, "data", U("/500?s")))
finally:
    P._atomic = real_atomic
th.join()
seal = [x for x in P.read_inflight(cfg) if x.get("state") == "seal"]
check(m is not None and not any(os.path.isfile(g) for g in cfg.guards) and len(seal) == 1 and seal[0]["reason"] == "approval_changed_during_run",
      "兩處停止紀錄都寫不成 → 全域未結案檔留下封存項")
real_atomic(cfg.approval_path, a_orig)
refused_without_request(cfg, "封存項存在、核准恢復後")
shutil.rmtree(D, ignore_errors=True)

# 41. 節流跨核准延續
D, cfg = env(pace=2.0); os.remove(cfg.approval_path)
P.approve(cfg, "N1", 1)
P.get(cfg, "page", U("/ok"))
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
P.approve(cfg, "N2", 1)
P.get(cfg, "page", U("/ok"))
st = []
for aid in ("N1", "N2"):
    od = os.path.join(cfg.base, ledger(cfg, aid)["out_dir"])
    st.append(float(open(os.path.join(od, "work_1", "resolver_start.log")).readline()))
check(st[1] - st[0] >= cfg.pace, f"新核准第一筆仍與上一核准最後一筆相隔 ≥ pace（{st[1] - st[0]:.3f} 秒）")
shutil.rmtree(D, ignore_errors=True)

# 42. 回應帶非 identity 的 Content-Encoding → 停送
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/gzipped")))
check(m is not None and "unexpected_content_encoding" in m and len(reqs(cfg)) == 1, "回應 Content-Encoding: gzip（已要求 identity）→ 停送、不重試")
shutil.rmtree(D, ignore_errors=True)

# 43. GO 已實際送達子程序後 flush 才失敗（交付狀態不明）→ 停送、不重試、子程序已終止
D, cfg = env()
class DeliverThenFail:
    def __init__(self, real, wd=None):
        self.real = real; self.wd = wd
    def write(self, b):
        return self.real.write(b)
    def flush(self):
        self.real.flush()
        if self.wd:
            rp = os.path.join(self.wd, "resolver_start.log")
            for _ in range(150):                      # 等子程序確實開始底層解析（起點已寫入）
                if os.path.exists(rp) and os.path.getsize(rp) > 0:
                    break
                time.sleep(0.02)
        raise OSError("注入：flush 回報失敗")
def spawn_df(*a, **k):
    pr = real_spawn(*a, **k); pr.stdin = DeliverThenFail(pr.stdin, pr.args[-1]); return pr
P._spawn = spawn_df
try:
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/slowbody")))
finally:
    P._spawn = real_spawn
L = ledger(cfg); pid = L["entries"][0]["child_pid"]
check(m is not None and "go_write_failed" in m and L["total"] == 1 and HITS["*"] - h0 <= 1 and P.pid_alive(pid) is False
      and guard_reason(cfg) == "go_write_failed", f"GO 送達後 flush 失敗 → 停送、額度保留、不重試、子程序已終止（請求 {HITS['*'] - h0} 個）")
refused_without_request(cfg, "flush 失敗後")
shutil.rmtree(D, ignore_errors=True)

# 44. 重試退避中核准被移除，且兩處停止紀錄與全域封存項都寫不成 → 本次執行未結案標記保留 → 恢復後仍封存
D, cfg = env()
cfg.retry_wait = 1.0
a_orig = json.load(open(cfg.approval_path, encoding="utf-8"))
FAILW = {"on": False}
def rm3():
    time.sleep(0.5); FAILW["on"] = True; os.remove(cfg.approval_path)
real_atomic = P._atomic
def fail_all(path, obj):
    if FAILW["on"] and (path in cfg.guards or path == cfg.inflight):
        raise OSError("注入：寫入失敗")
    return real_atomic(path, obj)
th = threading.Thread(target=rm3); th.start()
P._atomic = fail_all
try:
    m = stops(lambda: P.get(cfg, "data", U("/500?three")))
finally:
    P._atomic = real_atomic
th.join()
runs = [x for x in P.read_inflight(cfg) if x.get("state") == "run"]
check(m is not None and not any(os.path.isfile(g) for g in cfg.guards) and len(runs) == 1, "三處停止狀態都寫不成 → 首次放行前寫入的本次執行未結案標記仍在")
real_atomic(cfg.approval_path, a_orig)
refused_without_request(cfg, "三處寫入失敗、核准恢復後")
shutil.rmtree(D, ignore_errors=True)

# 45. 結案時（寫停止紀錄後、消耗核准前）核准被換 → 不結案、保留 in_flight
D, cfg = env()
real_trip = P.trip
def trip_then_swap(c, reason, detail=None):
    bad = real_trip(c, reason, detail)
    if reason == "http_403":
        approve(cfg, "W7")
    return bad
P.trip = trip_then_swap
try:
    m = stops(lambda: P.get(cfg, "data", U("/403fast")))
finally:
    P.trip = real_trip
inf = P.read_inflight(cfg)
a = json.load(open(cfg.approval_path, encoding="utf-8"))
check(m is not None and ("結案時發現核准紀錄被更換" in m or "結案前發現核准紀錄被更換" in m) and any(x.get("state") == "in_flight" for x in inf) and a["approval_id"] == "W7" and a["status"] == "active",
      "結案時核准被換 → 不覆寫新核准、保留 in_flight（下次封存）")
shutil.rmtree(D, ignore_errors=True)

# 46. 節流歷史無法確認 → 不得建立新核准
D, cfg = env(); os.remove(cfg.approval_path)
P.approve(cfg, "H1", 1)
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
L = ledger(cfg, "H1"); L["last_go"] = "x"; P._atomic(P.ledger_path(cfg, "H1"), L)
check(stops(lambda: P.approve(cfg, "H2", 1)) is not None, "登記核准的帳本節流欄位無效 → 拒絕建立新核准")
os.remove(P.ledger_path(cfg, "H1"))
check(stops(lambda: P.approve(cfg, "H3", 1)) is not None, "登記核准的帳本遺失 → 節流歷史無法確認、拒絕建立新核准")
shutil.rmtree(D, ignore_errors=True)

# 47. GO 送達後 flush 失敗 → 帳本保留保守節流基準
D, cfg = env()
t_before = time.monotonic()
P._spawn = spawn_df
try:
    m47 = stops(lambda: P.get(cfg, "data", U("/slowbody?pace")))
finally:
    P._spawn = real_spawn
L = ledger(cfg)
w1 = os.path.join(cfg.base, L["out_dir"], "work_1")
rs = float(open(os.path.join(w1, "resolver_start.log")).readline()) if os.path.exists(os.path.join(w1, "resolver_start.log")) else None
check(m47 is not None and "go_write_failed" in m47 and rs is not None and L["last_net_mono"] is not None and L["last_net_mono"] >= rs and L["last_go"] > 0,
      "GO 送達且子程序已進入解析後 flush 失敗 → 帳本節流基準 ≥ 實際解析開始")
shutil.rmtree(D, ignore_errors=True)

# 48. HTTP 200 慢本文含封鎖標記（跨讀取區塊）→ 讀取當下即停送（期限前）
D, cfg = env()
t = time.time(); m = stops(lambda: P.get(cfg, "data", U("/slowblock"))); el = time.time() - t
check(m is not None and "block_page" in m and el < 2.5 and len(reqs(cfg)) == 1, f"慢本文中途出現跨區塊的封鎖標記 → 即時停送（{el:.2f} 秒，期限 3 秒）")
shutil.rmtree(D, ignore_errors=True)

# 49. 標頭已收到、之後才到 BLOCK，且子程序不自行退出 → 主程序主動終止（期限前）
D, cfg = env(test={"linger_after_block": True})
t = time.time(); m = stops(lambda: P.get(cfg, "data", U("/slowblock?linger"))); el = time.time() - t
pid = ledger(cfg)["entries"][0]["child_pid"]
check(m is not None and "block_page" in m and el < 2.0 and P.pid_alive(pid) is False and len(reqs(cfg)) == 1,
      f"HEAD 後才到 BLOCK、子程序滯留 → 主程序即時終止（{el:.2f} 秒）")
shutil.rmtree(D, ignore_errors=True)

# 50. 目前帳本有嘗試紀錄但節流基準被改回初始值 → 封存
D, cfg = env()
P.get(cfg, "page", U("/ok"))
L = ledger(cfg); L["last_net_mono"] = None; P._atomic(P.ledger_path(cfg, "A1"), L)
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?p")))
check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, "帳本有嘗試紀錄但節流基準為初始值 → 封存、0 個請求")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
P.get(cfg, "page", U("/ok"))
L = ledger(cfg); L["last_go"] = 0.0; L["last_go_mono"] = None; L["last_net_mono"] = None; P._atomic(P.ledger_path(cfg, "A1"), L)
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?p3")))
check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, "帳本有嘗試紀錄但三個節流欄位都回到初始值 → 封存、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 51. 歷史帳本有放行紀錄但節流基準為初始值 → 不得建立新核准
D, cfg = env(); os.remove(cfg.approval_path)
P.approve(cfg, "G1", 1); P.get(cfg, "page", U("/ok"))
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
L = ledger(cfg, "G1"); L["last_go"] = 0.0; L["last_go_mono"] = None; L["last_net_mono"] = None; P._atomic(P.ledger_path(cfg, "G1"), L)
check(stops(lambda: P.approve(cfg, "G2", 1)) is not None, "歷史帳本有放行紀錄但節流基準被清空 → 拒絕建立新核准")
shutil.rmtree(D, ignore_errors=True)

# 52. 成功請求期間核准被更換 → 結案前發現、停送、保留 in_flight、不覆寫新核准
D, cfg = env(test={"dns_delay": 1.0})
def swap5():
    time.sleep(0.4); approve(cfg, "S5")
th = threading.Thread(target=swap5); th.start()
m = stops(lambda: P.get(cfg, "data", U("/ok?sw"))); th.join()
a = json.load(open(cfg.approval_path, encoding="utf-8")); rr = reqs(cfg)
check(m is not None and "結案前發現核准紀錄被更換" in m and rr and rr[0]["result"] == "ok" and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg))
      and a["approval_id"] == "S5" and a["status"] == "active", "成功請求期間核准被更換 → 停送、不結案、新核准未被覆寫")
shutil.rmtree(D, ignore_errors=True)

# 53. 保留兩處都落盤後、送出 GO 前核准被更換 → 不放行、0 次解析、帳本與全域檔都保留該筆、新核准未被覆寫
D, cfg = env()
real_rar = P.read_approval_raw
sw = {"done": False}
def rar_swap(c):
    if not sw["done"] and any(x.get("state") == "in_flight" for x in P.read_inflight(c)) \
            and any(e.get("state") == "in_flight" for e in json.load(open(P.ledger_path(c, "A1"), encoding="utf-8"))["entries"]):
        sw["done"] = True; approve(cfg, "R9")
    return real_rar(c)
P.read_approval_raw = rar_swap
try:
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?pre")))
finally:
    P.read_approval_raw = real_rar
L = ledger(cfg); a = json.load(open(cfg.approval_path, encoding="utf-8"))
w1 = os.path.join(cfg.base, L["out_dir"], "work_1")
check(sw["done"] and m is not None and "approval_changed_before_release" in m and HITS["*"] == h0 and not os.path.exists(os.path.join(w1, "dns_calls.log"))
      and any(x.get("state") == "in_flight" and x.get("n") == 1 for x in P.read_inflight(cfg)) and L["entries"][0]["state"] == "in_flight"
      and a["approval_id"] == "R9" and a["status"] == "active",
      "兩份保留落盤後、GO 前核准被更換 → 不放行、0 次解析、帳本與全域檔都保留該筆、新核准未被覆寫")
refused_without_request(cfg, "放行前中止後")
shutil.rmtree(D, ignore_errors=True)

# 54. 歷史帳本計數與紀錄不一致（total=1、entries=[]、節流初始值）→ 不得建立新核准；直接寫入的新核准執行時也封存
D, cfg = env(); os.remove(cfg.approval_path)
P.approve(cfg, "K1", 1); P.get(cfg, "page", U("/ok"))
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
L = ledger(cfg, "K1"); L["entries"] = []; L["last_go"] = 0.0; L["last_go_mono"] = None; L["last_net_mono"] = None
P._atomic(P.ledger_path(cfg, "K1"), L)
check(stops(lambda: P.approve(cfg, "K2", 1)) is not None, "歷史帳本 total=1 但 entries=[] → 拒絕建立新核准")
approve(cfg, "K3")
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "page", U("/ok")))
check(m is not None and guard_reason(cfg) == "state_unconfirmed" and HITS["*"] == h0, "歷史帳本不一致時以新核准執行 → 封存、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 55. 重開機：帳本已有結案紀錄、單調時間遠大於目前值 → 只等一次 pace、不封存
D, cfg = env(pace=1.0)
P.get(cfg, "page", U("/ok"))
L = ledger(cfg); big = time.monotonic() + 1e6
L.update(last_go_mono=big, last_net_mono=big); P._atomic(P.ledger_path(cfg, "A1"), L)
t = time.time(); r = P.get(cfg, "data", U("/ok?boot"))[0]; el = time.time() - t
L = ledger(cfg)
check(r["result"] == "ok" and cfg.pace <= el < 1.9 * cfg.pace and L["last_go_mono"] < big and L["stale_ack"] == big,
      f"有結案紀錄的帳本重開機 → 只等一次 pace（{el:.2f} 秒）、不封存、基準換成本開機")
shutil.rmtree(D, ignore_errors=True)

# 56. 重開機跨核准：舊核准帳本留有舊開機值，新核准第一筆只等一次 pace
D, cfg = env(pace=1.0); os.remove(cfg.approval_path)
P.approve(cfg, "B1", 1); P.get(cfg, "page", U("/ok"))
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
L = ledger(cfg, "B1"); big = time.monotonic() + 1e6
L.update(last_go_mono=big, last_net_mono=big); P._atomic(P.ledger_path(cfg, "B1"), L)
P.approve(cfg, "B2", 1)
t = time.time(); r = P.get(cfg, "page", U("/ok"))[0]; el = time.time() - t
check(r["result"] == "ok" and cfg.pace <= el < 1.9 * cfg.pace, f"跨核准：舊核准帳本為舊開機值 → 新核准第一筆只等一次 pace（{el:.2f} 秒）")
t = time.time(); r = P.get(cfg, "data", U("/ok?b2")); el2 = time.time() - t
check(r[0]["result"] == "ok" and el2 < 1.9 * cfg.pace, f"之後不再因舊值重複等待（{el2:.2f} 秒）")
shutil.rmtree(D, ignore_errors=True)

# 57. 帳本 consec_fail 無效、或有結案紀錄但單調基準為 0／負數 → 封存
for field, val, label in (("consec_fail", -1, "consec_fail=-1"), ("last_go_mono", 0.0, "last_go_mono=0"), ("last_net_mono", -5.0, "last_net_mono 為負"),
                          ("consec_fail", True, "consec_fail=true（布林）"), ("last_go_mono", True, "last_go_mono=true（布林）")):
    D, cfg = env()
    P.get(cfg, "page", U("/ok"))
    L = ledger(cfg); L[field] = val; P._atomic(P.ledger_path(cfg, "A1"), L)
    h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?v")))
    check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, f"帳本 {label} → 封存、0 個請求")
    shutil.rmtree(D, ignore_errors=True)

# 58. 重新導向帶多個 Location、或 Location 無法解析 → 停送
for path, why in (("/redir_multi", "redirect_multiple_location"), ("/redir_bad", "redirect_unparsable"),
                  ("/redir_https_only", "redirect_invalid_location"), ("/redir_proto_rel", "redirect_invalid_location")):
    D, cfg = env()
    m = stops(lambda: P.get(cfg, "data", U(path)))
    check(m is not None and why in m and guard_reason(cfg) == why and P.read_inflight(cfg) == [], f"{path} → {why} 停送（寫停止紀錄、正常結案）")
    refused_without_request(cfg, f"{path} 停送後")
    shutil.rmtree(D, ignore_errors=True)

# 59. 舊開機值不得遮住本開機的解析基準：B1（舊開機值）→ B2（解析延遲 2 秒）→ B3，兩次底層解析開始間隔 ≥ pace
D, cfg = env(pace=1.0); os.remove(cfg.approval_path)
P.approve(cfg, "C1", 1); P.get(cfg, "page", U("/ok"))
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
L = ledger(cfg, "C1"); big = time.monotonic() + 1e6; L.update(last_go_mono=big, last_net_mono=big); P._atomic(P.ledger_path(cfg, "C1"), L)
P.approve(cfg, "C2", 1)
cfg.test["pre_dns_delay"] = 2.0
P.get(cfg, "page", U("/ok"))
cfg.test.pop("pre_dns_delay")
a = json.load(open(cfg.approval_path, encoding="utf-8")); a["status"] = "consumed"; P._atomic(cfg.approval_path, a)
P.approve(cfg, "C3", 1)
P.get(cfg, "page", U("/ok"))
st = [float(open(os.path.join(cfg.base, ledger(cfg, aid)["out_dir"], "work_1", "resolver_start.log")).readline()) for aid in ("C2", "C3")]
check(st[1] - st[0] >= cfg.pace, f"C1 舊開機值 → C2（解析延遲 2 秒）→ C3：底層解析開始間隔 ≥ pace（{st[1] - st[0]:.3f} 秒）")
shutil.rmtree(D, ignore_errors=True)

# 60. 完整網址形式的 Location 含 Tab（解析器會正規化成站內）→ 停送；CLI 網址同樣在解析前拒絕
check(not P.check_url("https://www.twse.com.tw/a\tb")[0] and not P.check_url("https://www.twse.com.tw/a b")[0]
      and not P.check_url("https://www.twse.com.tw/a\nb")[0], "網址原值含 Tab、空白、換行 → 解析前即拒絕")
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/redir_tab")))
check(m is not None and "redirect_" in m and len(reqs(cfg)) == 1, f"完整網址 Location 含 Tab → 停送（{guard_reason(cfg)}）")
refused_without_request(cfg, "Location 含 Tab 停送後")
shutil.rmtree(D, ignore_errors=True)

# 61. 偵測到封鎖標記後暫存本文寫入失敗 → 仍以 block_page 停送（BLOCK 先於寫入）
D, cfg = env(test={"fail_body_write": True})
m = stops(lambda: P.get(cfg, "data", U("/longblock?lw")))
check(m is not None and "block_page" in m and len(reqs(cfg)) == 1, "同一讀取區塊含封鎖標記且暫存寫入失敗 → BLOCK 先於寫入、以 block_page 停送、不重試")
refused_without_request(cfg, "封鎖標記＋寫入失敗後")
shutil.rmtree(D, ignore_errors=True)

# 62. 一般回應的暫存本文寫入失敗 → local_write_failed 停送、不重試
D, cfg = env(test={"fail_body_write": True})
m = stops(lambda: P.get(cfg, "data", U("/ok?lw")))
check(m is not None and "local_write_failed" in m and len(reqs(cfg)) == 1 and guard_reason(cfg) == "local_write_failed", "暫存本文寫入失敗 → 停送、不重試")
refused_without_request(cfg, "暫存寫入失敗後")
shutil.rmtree(D, ignore_errors=True)

# 63. 帳本逐筆序號為布林 → 封存
D, cfg = env()
P.get(cfg, "page", U("/ok"))
L = ledger(cfg); L["entries"][0]["n"] = True; P._atomic(P.ledger_path(cfg, "A1"), L)
h0 = HITS["*"]; m = stops(lambda: P.get(cfg, "data", U("/ok?nb")))
check(m is not None and guard_reason(cfg) == "ledger_unconfirmed" and HITS["*"] == h0, "帳本序號 n=true → 封存、0 個請求")
shutil.rmtree(D, ignore_errors=True)

# 64. 本機寫入失敗的組合：本文＋error.json 都寫不成、本文檔關閉失敗、HEAD 已交付後 head.json 寫入失敗 → 停送、不重試
for test, label in (({"fail_body_write": True, "fail_error_json": True}, "本文與 error.json 都寫不成"),
                    ({"fail_body_close": True}, "本文檔關閉失敗"),
                    ({"fail_head_json": True}, "HEAD 已交付後 head.json 寫入失敗")):
    D, cfg = env(test=test)
    m = stops(lambda: P.get(cfg, "data", U("/ok?" + "_".join(test))))
    check(m is not None and "local_write_failed" in m and len(reqs(cfg)) == 1 and guard_reason(cfg) == "local_write_failed",
          f"{label} → local_write_failed 停送、不重試")
    refused_without_request(cfg, label)
    shutil.rmtree(D, ignore_errors=True)

# 65. 管道結果分支：HEAD 後自行結束但無 DONE／ERR、送 DONE 卻缺 done.json、DNS 紀錄寫入失敗 → 停送、不重試
for test, why, label in (({"silent_after_head": True}, "child_outcome_unconfirmed", "HEAD 後無 DONE／ERR"),
                         ({"skip_done_json": True}, "local_write_failed", "DONE 但缺 done.json"),
                         ({"fail_dns_log": True}, "local_write_failed", "DNS 紀錄寫入失敗")):
    D, cfg = env(test=test)
    h0 = HITS["*"]
    m = stops(lambda: P.get(cfg, "data", U("/ok?" + "_".join(test))))
    check(m is not None and why in m and len(reqs(cfg)) == 1 and guard_reason(cfg) == why, f"{label} → {why} 停送、不重試")
    if test.get("fail_dns_log"):
        rs = [r_ for r_, ds_, fs_ in os.walk(cfg.base) if "resolver_start.log" in fs_]
        check(HITS["*"] == h0 and not rs, "DNS 紀錄寫入失敗：當次底層解析未開始、0 個 HTTP 請求")
    refused_without_request(cfg, label)
    shutil.rmtree(D, ignore_errors=True)

# 66. 已收到 403，但主程序存證寫入（gzip）失敗 → 當次仍寫 http_403 停止紀錄、保留 in_flight
D, cfg = env()
real_gz = P.gzip.GzipFile
SEEN66 = {}
class BadGz:
    def __init__(self, *a, **k):
        SEEN66["guard_at_fault"] = guard_reason(cfg)      # 存證失敗當下，停止紀錄是否已落盤
        raise OSError("注入：存證寫入失敗")
P.gzip.GzipFile = BadGz
try:
    m = stops(lambda: P.get(cfg, "data", U("/403fast?gz")))
finally:
    P.gzip.GzipFile = real_gz
check(SEEN66.get("guard_at_fault") == "http_403", "403：存證寫入之前 http_403 停止紀錄已落盤")
check(m is not None and "存證寫入失敗" in m and guard_reason(cfg) == "http_403" and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "403 後存證寫入失敗 → 當次寫 http_403 停止紀錄、保留 in_flight")
refused_without_request(cfg, "存證寫入失敗後")
shutil.rmtree(D, ignore_errors=True)

# 67. 暫存檔讀取失敗（_classify 讀檔例外）：已知 403 → 當次 http_403；無已知原因 → record_read_failed；都不重試、保留 in_flight
real_cl = P._classify
def bad_classify(*a, **k):
    raise OSError("注入：暫存檔讀取失敗")
for path, why, label in (("/403fast?rd", "http_403", "已知 403"), ("/ok?rd", "record_read_failed", "無已知停送原因")):
    D, cfg = env()
    h0 = HITS["*"]
    P._classify = bad_classify
    try:
        m = stops(lambda: P.get(cfg, "data", U(path)))
    finally:
        P._classify = real_cl
    check(m is not None and "暫存檔讀取失敗" in m and guard_reason(cfg) == why and HITS["*"] == h0 + 1
          and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
          f"暫存檔讀取失敗（{label}）→ 停止紀錄 {why}、不重試、保留 in_flight")
    refused_without_request(cfg, f"暫存檔讀取失敗（{label}）後")
    shutil.rmtree(D, ignore_errors=True)

# 68. 一般網路錯誤（ERR io）後 error.json 寫不成 → local_write_failed 停送、不重試
D, cfg = env(test={"dns_raise": True, "fail_error_json": True})
m = stops(lambda: P.get(cfg, "data", U("/ok?dnsraise")))
L = ledger(cfg)
check(m is not None and "local_write_failed" in m and guard_reason(cfg) == "local_write_failed" and L["total"] == 1,
      "ERR io 後錯誤紀錄寫不成 → local_write_failed 停送、只用 1 次額度（不重試）")
refused_without_request(cfg, "ERR io 後錯誤紀錄寫不成")
shutil.rmtree(D, ignore_errors=True)
# 對照：同樣解析失敗但 error.json 寫得成 → 仍屬可重試的一般錯誤（共 2 次嘗試後連敗停送）
D, cfg = env(test={"dns_raise": True})
m = stops(lambda: P.get(cfg, "data", U("/ok?dnsraise2")))
L = ledger(cfg)
check(m is not None and guard_reason(cfg) == "consecutive_failures" and L["total"] == 2, "對照：解析失敗且錯誤紀錄寫得成 → 重試 1 次後連敗停送")
shutil.rmtree(D, ignore_errors=True)

# 69. 第一次停止紀錄寫入失敗（之後可寫）→ 不得在同一次執行結案該筆
D, cfg = env()
real_at = P._atomic
F69 = {"left": 1}
def fail_guard_once(path, obj):
    if path == cfg.guards[0] and F69["left"] > 0:
        F69["left"] -= 1
        raise OSError("注入：停止紀錄暫時寫不成")
    return real_at(path, obj)
P._atomic = fail_guard_once
try:
    m = stops(lambda: P.get(cfg, "data", U("/403fast?once")))
finally:
    P._atomic = real_at
items = P.read_inflight(cfg)
check(m is not None and F69["left"] == 0 and any(x.get("state") == "in_flight" for x in items)
      and ledger(cfg)["entries"][0]["state"] == "in_flight",
      "第一次停止紀錄寫入失敗 → 該筆保留 in_flight（不因後續寫入成功而結案）")
refused_without_request(cfg, "第一次停止紀錄寫入失敗後")
shutil.rmtree(D, ignore_errors=True)

# 70. 連敗停送原因在存證前寫入：第 2 次 500 的存證寫入失敗 → 停止紀錄仍為 consecutive_failures
D, cfg = env()
G70 = {"n": 0, "at_fault": None}
class BadGz2:
    def __init__(self, *a, **k):
        G70["n"] += 1
        if G70["n"] == 2:
            G70["at_fault"] = guard_reason(cfg)
            raise OSError("注入：第 2 次存證寫入失敗")
        self._g = real_gz(*a, **k)
    def __enter__(self):
        return self._g.__enter__()
    def __exit__(self, *a):
        return self._g.__exit__(*a)
P.gzip.GzipFile = BadGz2
try:
    m = stops(lambda: P.get(cfg, "data", U("/500?c70")))
finally:
    P.gzip.GzipFile = real_gz
check(G70["at_fault"] == "consecutive_failures" and guard_reason(cfg) == "consecutive_failures" and m is not None and "存證寫入失敗" in m,
      "連敗：存證寫入失敗之前 consecutive_failures 已落盤、停止紀錄不被改成 record_write_failed")
refused_without_request(cfg, "連敗存證失敗後")
shutil.rmtree(D, ignore_errors=True)

# 71. 監看階段的實際讀檔失敗：已知 403（管道）→ 停止紀錄在讀取任何暫存檔之前落盤；讀取失敗 → 封存、不結案
D, cfg = env()
import builtins
SEEN71 = {"guard": "unset", "n": 0}
def bad_open71(f, *a, **k):
    fs = str(f)
    if fs.startswith(cfg.base) and os.path.basename(fs) in ("error.json", "body.part", "done.json", "head.json", "tls.json", "dns_calls.log", "tcp_connects.log"):
        SEEN71["n"] += 1
        if SEEN71["guard"] == "unset":
            SEEN71["guard"] = guard_reason(cfg)
        raise OSError("注入：暫存檔讀取失敗")
    return builtins_open(f, *a, **k)
builtins_open = builtins.open
P.open = bad_open71                                   # 只影響主程序模組內的 open
try:
    m = stops(lambda: P.get(cfg, "data", U("/403fast?rd71")))
finally:
    del P.open
check(SEEN71["n"] >= 1 and SEEN71["guard"] == "http_403" and guard_reason(cfg) == "http_403" and m is not None and "暫存檔讀取失敗" in m
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "403：讀取任何暫存檔之前停止紀錄已是 http_403；實際讀檔失敗 → 停送、保留 in_flight")
refused_without_request(cfg, "監看後讀檔失敗")
shutil.rmtree(D, ignore_errors=True)
# 無已知原因時的實際讀檔失敗（暫存檔存在性與錯誤紀錄讀取）→ record_read_failed、不重試
D, cfg = env(test={"dns_raise": True})
h0 = HITS["*"]
SEEN71 = {"guard": "unset", "n": 0}
P.open = bad_open71
try:
    m = stops(lambda: P.get(cfg, "data", U("/ok?rd71b")))
finally:
    del P.open
check(m is not None and guard_reason(cfg) == "record_read_failed" and ledger(cfg)["total"] == 1
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "錯誤紀錄讀取失敗（無已知原因）→ record_read_failed、只用 1 次額度、保留 in_flight")
refused_without_request(cfg, "錯誤紀錄讀取失敗後")
shutil.rmtree(D, ignore_errors=True)

# 72. 已收到 403，但期限內無法確認子程序退出（終止無效）→ 停止紀錄保留 http_403、in_flight 保留、下次拒送
D, cfg = env()
SP72 = []
def spawn_nokill(*a, **k):
    pr = real_spawn(*a, **k); pr._real_kill = pr.kill
    pr.kill = lambda: None; pr.terminate = lambda: None
    SP72.append(pr); return pr
P._spawn = spawn_nokill
try:
    cfg.child_cutoff = 100.0                         # 子程序自身截止調晚：模擬「終止無效、子程序仍在執行」
    m = stops(lambda: P.get(cfg, "data", U("/403slow?t72")))
finally:
    P._spawn = real_spawn
    for pr in SP72:
        try:
            pr._real_kill(); pr.wait(5)
        except Exception:
            pass
check(m is not None and "未能在期限內確認退出" in m and guard_reason(cfg) == "http_403"
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)) and ledger(cfg)["total"] == 1,
      "已收到 403 但期限內未確認退出 → 停止紀錄 http_403、保留 in_flight、不重試")
refused_without_request(cfg, "403 且未確認退出後")
shutil.rmtree(D, ignore_errors=True)

# 73. 子程序截止：主程序終止較晚（模擬主程序未及時排程），子程序自行在截止後不啟動下一個網路步驟
TLS_T = {"tls": True, "port": TLS_GOOD_PORT, "cafile": os.path.join(CERTD, "ca.pem")}
for test, step, tcp, label in (({"dns_delay": 1.5}, "after_dns", 0, "解析耗時跨過截止 → 不建立 TCP 連線"),
                               ({"after_tcp_delay": 1.5}, "before_send", 1, "TCP 連上後跨過截止 → 不送出請求"),
                               (dict(TLS_T, after_tcp_delay=1.5), "before_tls", 1, "TCP 連上後跨過截止（HTTPS）→ 不做 TLS 交握")):
    D, cfg = env(test=test)
    cfg.child_cutoff = 0.8; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
    h0 = HITS["*"]
    m = stops(lambda: P.get(cfg, "data", U("/ok?c73_" + "_".join(k for k in test if k not in ("port", "cafile")))))
    rr = reqs(cfg)
    cc = calls(cfg, "connect_calls.log")
    check(HITS["*"] == h0 and len(rr) == 2 and cc == [tcp, tcp] and all(x["result"] == "deadline_abort" and not x["killed"] and (x["error"] or {}).get("kind") == "deadline"
                                                    and (x["error"] or {}).get("step") == step and x["tcp_connects"] == tcp for x in rr)
          and m is not None and "consecutive_failures" in m,
          f"子程序截止：{label}（error.step={step}、每次 TCP 連線 {tcp} 次、0 個 HTTP 請求、未被主程序終止、重試 1 次後連敗停送）")
    shutil.rmtree(D, ignore_errors=True)
# TCP 連線紀錄寫入跨過截止 → 不呼叫 connect()（最後一次檢查緊接 connect）
D, cfg = env(test={"tcp_log_delay": 1.5})
cfg.child_cutoff = 0.8; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?c73_tcplog")))
rr = reqs(cfg)
check(HITS["*"] == h0 and len(rr) == 2 and calls(cfg, "connect_calls.log") == [0, 0]
      and all(x["result"] == "deadline_abort" and not x["killed"] and (x["error"] or {}).get("step") == "before_tcp" for x in rr)
      and m is not None and "consecutive_failures" in m,
      "TCP 連線紀錄寫入跨過截止 → connect() 0 次、error.step=before_tcp、0 個 HTTP 請求、未被主程序終止、重試 1 次後連敗停送")
shutil.rmtree(D, ignore_errors=True)
# 入口檢查通過後才跨過截止（模擬檢查後被暫停）→ 設定逾時時的第二次判斷中止：不呼叫 connect()／不送出
for step, label, conn_n in (("before_tcp", "TCP 入口檢查後跨過截止 → connect() 0 次", 0), ("before_send", "送出入口檢查後跨過截止 → 未送出", 1),
                            ("before_dns", "解析入口檢查後跨過截止 → 底層解析 0 次、connect() 0 次", 0)):
    D, cfg = env(test={"after_cut": {step: 1.5}})
    cfg.child_cutoff = 0.8; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
    h0 = HITS["*"]
    m = stops(lambda: P.get(cfg, "data", U("/ok?c73_ac_" + step)))
    rr = reqs(cfg)
    check(HITS["*"] == h0 and len(rr) == 2 and calls(cfg, "connect_calls.log") == [conn_n, conn_n]
          and all(x["result"] == "deadline_abort" and not x["killed"] and (x["error"] or {}).get("step") == f"{step}:remain" for x in rr)
          and (step != "before_dns" or calls(cfg, "resolver_start.log") == [0, 0])
          and m is not None and "consecutive_failures" in m,
          f"{label}（error.step={step}:remain、0 個 HTTP 請求、未被主程序終止、重試 1 次後連敗停送）")
    shutil.rmtree(D, ignore_errors=True)
# 送出入口檢查後、第二次判斷前被延遲，且主程序終止早於延遲結束 → 主程序依期限終止子程序、未送出（驗證主程序終止這道後備）
D, cfg = env(test={"send_delay": 3.0})
cfg.child_cutoff = 0.8; cfg.t_term = 1.2; cfg.t_kill = 1.5; cfg.deadline = 2.5
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?c73_send")))
rr = reqs(cfg)
check(HITS["*"] == h0 and len(rr) == 2 and all(x["killed"] and x["tcp_connects"] == 1 for x in rr) and m is not None and "consecutive_failures" in m,
      "送出入口檢查後、第二次判斷前被延遲：主程序依期限終止、0 個 HTTP 請求（主程序終止後備）")
shutil.rmtree(D, ignore_errors=True)
# 多位址：第一個位址不通 → 不回退到第二個位址（一次嘗試至多一次 TCP 連線）
import socket
dead = socket.socket(); dead.bind(("127.0.0.1", 0)); DEAD_PORT = dead.getsockname()[1]; dead.close()
D, cfg = env(test={"multi_addr_dead": True, "dead_port": DEAD_PORT})
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?c73_multi")))
rr = reqs(cfg)
check(HITS["*"] == h0 and len(rr) == 2 and calls(cfg, "connect_calls.log") == [1, 1] and all(x["tcp_connects"] == 1 and x["result"] == "io_error" for x in rr) and m is not None and "consecutive_failures" in m,
      "第一個位址不通 → 不回退到其他位址：每次嘗試 TCP 連線 1 次、0 個 HTTP 請求")
shutil.rmtree(D, ignore_errors=True)
# 正常請求的存證：TCP 連線次數 1
D, cfg = env()
r73 = P.get(cfg, "data", U("/ok?c73_ok"))[0]
check(r73["result"] == "ok" and r73["tcp_connects"] == 1 and r73["dns_calls"] == 1, "正常請求：解析 1 次、TCP 連線 1 次（存證記錄）")
shutil.rmtree(D, ignore_errors=True)

# 74. 放行記號格式：缺截止時刻或非有限值 → 子程序視同未放行（不解析、不連線）
for line, label in ((b"GO " + b"a" * 32 + b"\n", "缺截止時刻"), (b"GO " + b"a" * 32 + b" nan\n", "截止時刻非有限值"),
                    (b"GO " + b"a" * 32 + b" x\n", "截止時刻非數字")):
    D = tempfile.mkdtemp(prefix="f27_go_")
    wd = os.path.join(D, "wd"); os.makedirs(wd)
    json.dump({"path": "/ok", "ua": "x", "max_bytes": 100, "socket_timeout": 5}, open(os.path.join(wd, "job.json"), "w"))
    cp = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "f27_child.py"), wd], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    out, _ = cp.communicate(line, timeout=20)
    check(os.path.exists(os.path.join(wd, "never_released.json")) and not os.path.exists(os.path.join(wd, "dns_calls.log")) and b"NET" not in out,
          f"放行記號{label} → 視同未放行、不解析")
    shutil.rmtree(D, ignore_errors=True)

# 77. 讀取回應的截止：送出返回後跨過截止 → 不開始讀標頭（getresponse 未被呼叫）；
#     讀完第一段本文後跨過截止 → 不開始下一次讀本文（read1 只呼叫 1 次）。主程序終止排在更晚（由子程序自行阻止）
D, cfg = env(test={"after_send_delay": 1.5})
cfg.child_cutoff = 0.8; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?c77_head")))
rr = reqs(cfg)
check(len(rr) == 2 and calls(cfg, "getresponse_calls.log") == [0, 0] and calls(cfg, "connect_calls.log") == [1, 1] and HITS["*"] == h0 + 2
      and all(x["result"] == "deadline_abort" and not x["killed"] and (x["error"] or {}).get("step") == "before_response" for x in rr)
      and m is not None and "consecutive_failures" in m,
      "送出後跨過截止 → 不開始讀回應（getresponse 0 次）、未被主程序終止、重試 1 次後連敗停送")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env(test={"body_read_delay": 1.5})
cfg.child_cutoff = 0.8; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
m = stops(lambda: P.get(cfg, "data", U("/slowbody?c77_body")))
rr = reqs(cfg)
check(len(rr) == 2 and calls(cfg, "read1_calls.log") == [1, 1]
      and all(x["result"] == "deadline_abort" and not x["killed"] and x["partial"] and (x["error"] or {}).get("step") == "before_read" for x in rr)
      and m is not None and "consecutive_failures" in m,
      "讀完第一段本文後跨過截止 → 不開始下一次讀本文（read1 1 次）、partial、未被主程序終止、重試 1 次後連敗停送")
shutil.rmtree(D, ignore_errors=True)

# 78. 分塊回應跨截止：第二次 read1() 在截止前進入、阻塞於下一塊長度行 → 該次底層讀取以剩餘時間為逾時、於截止附近逾時，
#     截止後不再開始新的 read1()；主程序終止排在更晚（由子程序自身的逾時約束）
D, cfg = env()
cfg.child_cutoff = 1.0; cfg.t_term = 4.0; cfg.t_kill = 4.5; cfg.deadline = 5.0
m = stops(lambda: P.get(cfg, "data", U("/chunked_gap?c78")))
rr = reqs(cfg); rc = calls(cfg, "read1_calls.log")
raws78 = [gzip.open(os.path.join(cfg.base, ledger(cfg)["out_dir"], x["raw_file"]), "rb").read() for x in rr]
check(raws78 == [b"abc", b"abc"] and all((x["error"] or {}).get("stage") == "body" and (x["error"] or {}).get("type") == "TimeoutError" for x in rr),
      f"分塊回應跨截止：兩次都已保存第一塊 abc、錯誤為本文階段的 TimeoutError（{[(x['error'] or {}).get('type') for x in rr]}）")
check(len(rr) == 2 and rc == [2, 2] and all(not x["killed"] and x["partial"] and x["result"] != "ok" and x["elapsed_s"] < 1.6 for x in rr)
      and m is not None and "consecutive_failures" in m,
      f"分塊回應跨截止：read1 各 2 次（{rc}）、阻塞的長度行讀取於截止附近逾時（< 1.6 秒，未等到下一塊）、未被主程序終止、partial、連敗停送")
shutil.rmtree(D, ignore_errors=True)

# 75. 暫存檔存在性無法確認（stat 失敗）→ 不得當成不存在：record_read_failed、不重試、保留 in_flight
D, cfg = env(test={"dns_raise": True})
real_ex = P.exists_strict
def ex75(p):
    if p.startswith(cfg.base) and os.path.basename(p) == "error.json":
        raise P.Unknown(f"{p}：PermissionError（注入）")
    return real_ex(p)
P.exists_strict = ex75
try:
    m = stops(lambda: P.get(cfg, "data", U("/ok?st75")))
finally:
    P.exists_strict = real_ex
check(m is not None and guard_reason(cfg) == "record_read_failed" and ledger(cfg)["total"] == 1
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "錯誤紀錄存在性無法確認 → record_read_failed、只用 1 次額度、保留 in_flight")
refused_without_request(cfg, "存在性無法確認後")
shutil.rmtree(D, ignore_errors=True)
# 原先只在存證階段讀的 TLS 紀錄：讀取失敗 → 暫存檔讀取失敗（record_read_failed），不是 record_write_failed
D, cfg = env(test=TLS_T)
def bad_tls_open(f, *a, **k):
    if str(f).startswith(cfg.base) and os.path.basename(str(f)) == "tls.json":
        raise OSError("注入：TLS 紀錄讀取失敗")
    return builtins_open(f, *a, **k)
P.open = bad_tls_open
try:
    m = stops(lambda: P.get(cfg, "data", U("/ok?tls75")))
finally:
    del P.open
check(m is not None and guard_reason(cfg) == "record_read_failed" and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "TLS 紀錄讀取失敗 → record_read_failed、保留 in_flight")
refused_without_request(cfg, "TLS 紀錄讀取失敗後")
shutil.rmtree(D, ignore_errors=True)

# 76. 無已知停送原因、期限內未能確認退出（終止無效）→ child_not_exited_in_time、只扣 1 次、保留 in_flight、不重試、下次拒送
D, cfg = env()
SP72 = []
P._spawn = spawn_nokill
try:
    cfg.child_cutoff = 100.0                         # 子程序自身截止調晚：模擬「終止無效、子程序仍在執行」
    m = stops(lambda: P.get(cfg, "data", U("/slowbody?t76")))
finally:
    P._spawn = real_spawn
    for pr in SP72:
        try:
            pr._real_kill(); pr.wait(5)
        except Exception:
            pass
check(m is not None and guard_reason(cfg) == "child_not_exited_in_time" and ledger(cfg)["total"] == 1
      and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
      "無已知原因且期限內未確認退出 → child_not_exited_in_time、只扣 1 次、保留 in_flight、不重試")
refused_without_request(cfg, "未確認退出（無已知原因）後")
shutil.rmtree(D, ignore_errors=True)

# 79. 終止請求拋出例外（terminate／kill 皆 OSError）→ 不得跳過當次封存：已知 403 優先、無已知原因 → child_not_exited_in_time；
#     皆保留 in_flight、只扣 1 次、下次拒送
SP79 = []
def spawn_raise(*a, **k):
    pr = real_spawn(*a, **k); pr._real_kill = pr.kill
    def boom(*_a, **_k):
        raise OSError("注入：終止請求失敗")
    pr.kill = boom; pr.terminate = boom
    SP79.append(pr); return pr
for path, why, label in (("/403slow?t79", "http_403", "已知 403"), ("/slowbody?t79", "child_not_exited_in_time", "無已知原因")):
    D, cfg = env()
    cfg.child_cutoff = 100.0                         # 子程序自身截止調晚：模擬終止失敗後子程序仍在執行
    P._spawn = spawn_raise
    try:
        m = stops(lambda: P.get(cfg, "data", U(path)))
    finally:
        P._spawn = real_spawn
        for pr in SP79:
            try:
                pr._real_kill(); pr.wait(5)
            except Exception:
                pass
        SP79.clear()
    gd = json.load(open([g for g in cfg.guards if os.path.isfile(g)][0], encoding="utf-8")) if guard_reason(cfg) else {}
    check(m is not None and "未能在期限內確認退出" in m and guard_reason(cfg) == why and "終止請求失敗" in str(gd.get("detail"))
          and ledger(cfg)["total"] == 1 and any(x.get("state") == "in_flight" for x in P.read_inflight(cfg)),
          f"終止請求拋例外（{label}）→ 當次封存 {why}、記錄終止錯誤、只扣 1 次、保留 in_flight")
    refused_without_request(cfg, f"終止請求拋例外（{label}）後")
    g2 = json.load(open(cfg.guards[0], encoding="utf-8"))
    hist = g2.get("history") or []
    e79 = [x for x in ledger(cfg)["entries"] if x.get("state") == "in_flight"]
    check(any(h.get("reason") == why and "終止請求失敗" in str(h.get("detail")) for h in hist)
          and e79 and e79[0].get("stop_reason") == why and e79[0].get("end_errors"),
          f"終止請求拋例外（{label}）：下次拒送後停止紀錄歷史仍保有原始原因 {why} 與終止錯誤；帳本保留項帶原始原因與終止錯誤")
    shutil.rmtree(D, ignore_errors=True)

# 80. 終止請求失敗但子程序隨後如期退出
#   (a) 收到 403、kill 拋例外、子程序自行結束 → 停止紀錄 http_403 且細節含終止錯誤；存證 end_errors 非空
D, cfg = env()
cfg.child_cutoff = 1.0                               # 慢速 403：安排為主程序看到 403 時子程序仍在讀本文（kill 拋例外），1 秒後子程序自行截止退出（排程波動下仍可能錯過，同步事件改善列入清單）
P._spawn = spawn_raise
try:
    m = stops(lambda: P.get(cfg, "data", U("/403slow?t80")))
finally:
    P._spawn = real_spawn
    for pr in SP79:
        try:
            pr._real_kill(); pr.wait(5)
        except Exception:
            pass
    SP79.clear()
g80 = json.load(open(cfg.guards[0], encoding="utf-8")) if guard_reason(cfg) else {}
rr = reqs(cfg)
check(m is not None and guard_reason(cfg) == "http_403" and "終止請求失敗" in str(g80.get("detail")) and len(rr) == 1 and rr[0].get("end_errors"),
      "403 後 kill 拋例外、子程序如期退出 → 停止紀錄 http_403 含終止錯誤、存證 end_errors 非空")
refused_without_request(cfg, "403 且終止失敗（如期退出）後")
shutil.rmtree(D, ignore_errors=True)
#   (b) 無其他停送原因、定時 terminate 拋例外、子程序隨後如期自行截止 → termination_request_failed 停送、不重試
D, cfg = env()
cfg.child_cutoff = 2.7                               # terminate（2.5 秒，拋例外）之後、kill（2.8 秒）之前子程序自行截止
P._spawn = spawn_raise
try:
    m = stops(lambda: P.get(cfg, "data", U("/slowbody?t80b")))
finally:
    P._spawn = real_spawn
    for pr in SP79:
        try:
            pr._real_kill(); pr.wait(5)
        except Exception:
            pass
    SP79.clear()
rr = reqs(cfg)
check(m is not None and guard_reason(cfg) == "termination_request_failed" and ledger(cfg)["total"] == 1 and len(rr) == 1
      and any("terminate" in e for e in rr[0].get("end_errors") or []),
      f"terminate 拋例外、子程序如期退出、無其他停送原因 → termination_request_failed 停送、只扣 1 次（不重試）")
refused_without_request(cfg, "terminate 失敗（如期退出）後")
shutil.rmtree(D, ignore_errors=True)

# 81. 固定控制目錄：取自 Windows 已知資料夾 ProgramData（整台電腦共用，不隨帳號改變）；PROGRAMDATA 與之不一致 → 拒絕；
#     未設定 → 仍用已知資料夾；與每帳號的 LocalAppData 不同
kf = C.known_folder(C.FOLDERID_PROGRAMDATA)
old_env = os.environ.get("PROGRAMDATA")
try:
    os.environ["PROGRAMDATA"] = os.path.join(tempfile.gettempdir(), "f27_fake_pd")
    e81 = None
    try:
        C.control_root()
    except RuntimeError as e:
        e81 = str(e)
    m81 = None
    try:
        P.Config(data_dir=tempfile.gettempdir())
    except P.Stop as e:
        m81 = str(e)
    os.environ.pop("PROGRAMDATA", None)
    r81 = C.control_root()
finally:
    if old_env is not None:
        os.environ["PROGRAMDATA"] = old_env
check(e81 is not None and m81 is not None and "固定控制目錄無法確認" in m81 and r81 == os.path.join(kf, "taiwan-signal")
      and os.path.normcase(kf) == os.path.normcase(old_env or kf)
      and os.path.normcase(kf) != os.path.normcase(C.local_appdata()),
      "固定控制目錄取自 ProgramData 已知資料夾（整台電腦共用、非每帳號）：環境變數不一致 → 主程序與子程序都拒絕；未設定 → 仍用已知資料夾")
def bad_cfg81():
    raise P.Stop("固定控制目錄無法確認（注入）")
check(P.main(["status"], config_factory=bad_cfg81) == 3,
      "命令列：控制目錄無法確認 → 回傳停止碼 3（不送請求）")

# 82. 輸出資料夾有本控制目錄未登記的前次探測（換控制目錄後的前次跡象）→ approve 與 get 皆拒絕
D, cfg = env()
os.makedirs(os.path.join(cfg.base, "probe_20261101T000000Z_OTHER1", "work_1"))
h0 = HITS["*"]; w0 = _workdirs(cfg)
m82 = stops(lambda: P.get(cfg, "data", U("/ok?fp82")))
check(m82 is not None and "未登記的前次探測" in m82 and guard_reason(cfg) == "foreign_probe_history" and HITS["*"] == h0 and _workdirs(cfg) == w0,
      "輸出資料夾有未登記核准 ID 的前次探測 → get 封存停送、0 個請求、未建立子程序")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env(); os.remove(cfg.approval_path)
os.makedirs(os.path.join(cfg.base, "probe_20261101T000000Z_OTHER2"))
check(stops(lambda: P.approve(cfg, "NEW82", 1)) is not None and not os.path.exists(cfg.approval_path),
      "輸出資料夾有未登記核准 ID 的前次探測 → approve 拒絕、不寫核准")
shutil.rmtree(D, ignore_errors=True)

# 83. 子程序放行後沒有任何回報就結束 → child_no_outcome 停送、不重試
D, cfg = env(test={"force_no_outcome": True})
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?no83")))
check(m is not None and guard_reason(cfg) == "child_no_outcome" and ledger(cfg)["total"] == 1 and HITS["*"] == h0,
      "子程序無任何回報即結束 → child_no_outcome 停送、只扣 1 次（不重試）、0 個請求")
refused_without_request(cfg, "子程序無回報後")
shutil.rmtree(D, ignore_errors=True)

# 84. 伺服器有回應但狀態列無法解析 → response_unparsable 停送、不重試
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/badstatus?b84")))
check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
      "狀態列無法解析 → response_unparsable 停送、只扣 1 次（不重試）")
refused_without_request(cfg, "回應無法解析後")
shutil.rmtree(D, ignore_errors=True)

# 85. Transfer-Encoding 非 chunked／identity → 停送；Big5 封鎖頁 → block_page
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/te_gzip?t85")))
check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
      "Transfer-Encoding: gzip, chunked → 子程序在交付標頭前即判框架不明確（response_unparsable）停送、不重試")
check(P.head_stop({"status": 200, "headers": [["Transfer-Encoding", "gzip, chunked"]]}) == "unexpected_transfer_encoding",
      "主程序第二層：標頭若已交付，Transfer-Encoding 非 chunked／identity → unexpected_transfer_encoding")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/big5block?t85")))
check(m is not None and guard_reason(cfg) == "block_page" and ledger(cfg)["total"] == 1,
      "Big5 編碼的封鎖頁（存取被拒）→ block_page 停送、不重試")
rr85 = reqs(cfg)
check(len(rr85) == 1 and rr85[0]["result"] == "stopped",
      f"Big5 封鎖頁：子程序讀取時即自行偵測並經管道回報（result=stopped；主程序事後比對會是 block_page；實得 {[x['result'] for x in rr85]}）")
check(P.is_block_page("<html>存取被拒</html>".encode("big5")) and P.is_block_page("<p>驗證碼</p>".encode("big5")),
      "主程序事後比對也認得 Big5 編碼的中文封鎖標記（第二層）")
shutil.rmtree(D, ignore_errors=True)

# 86. 解析到非公網位址（127.0.0.1）且未放寬 → non_global_address 停送、connect() 0 次、不重試
D, cfg = env(test={"enforce_global": True})
h0 = HITS["*"]
m = stops(lambda: P.get(cfg, "data", U("/ok?g86")))
check(m is not None and guard_reason(cfg) == "non_global_address" and ledger(cfg)["total"] == 1 and calls(cfg, "connect_calls.log") == [0]
      and HITS["*"] == h0,
      "解析到非公網位址 → non_global_address 停送、connect() 0 次、只扣 1 次")
shutil.rmtree(D, ignore_errors=True)

# 88. 標頭有解析缺陷（狀態列合法 503、某行缺冒號）→ 不當 5xx 重試：response_unparsable 停送
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/bad_hdr503?h88")))
check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
      "503＋缺冒號的標頭行 → response_unparsable 停送、只扣 1 次（不當 5xx 重試）")
refused_without_request(cfg, "標頭缺陷後")
shutil.rmtree(D, ignore_errors=True)

# 89. 解析到多播位址（224.0.0.5，is_global 可能放過）→ non_global_address 停送、connect() 0 次
D, cfg = env(test={"enforce_global": True, "fake_addr": "224.0.0.5"})
m = stops(lambda: P.get(cfg, "data", U("/ok?mc89")))
check(m is not None and guard_reason(cfg) == "non_global_address" and ledger(cfg)["total"] == 1 and calls(cfg, "connect_calls.log") == [0],
      "解析到本地鏈路多播位址 224.0.0.5 → non_global_address 停送、connect() 0 次")
shutil.rmtree(D, ignore_errors=True)

# 90. 無效或互相矛盾的 Content-Length（503）→ 不當 5xx 重試：response_unparsable 停送
for path, label in (("/bad_cl?c90", "無效 Content-Length"), ("/dup_cl?c90", "互相矛盾的重複 Content-Length")):
    D, cfg = env()
    m = stops(lambda: P.get(cfg, "data", U(path)))
    check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
          f"503＋{label} → response_unparsable 停送、只扣 1 次（不當 5xx 重試）")
    refused_without_request(cfg, f"{label}後")
    shutil.rmtree(D, ignore_errors=True)

# 92. 訊息框架：不允許的空白、TE 與 CL 並存、TE 非單純 chunked → response_unparsable 停送；合法分塊正常；相同重複長度的短讀不算完整
for path, label in (("/cl_nbsp?f92", "Content-Length 含不換行空白"), ("/te_space_cl?f92", "Transfer-Encoding 尾端空白且與 Content-Length 並存"),
                    ("/te_space_only?f92", "Transfer-Encoding 尾端空白（無 Content-Length）"), ("/te_ok_cl?f92", "合法 chunked 與 Content-Length 並存")):
    D, cfg = env()
    m = stops(lambda: P.get(cfg, "data", U(path)))
    check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
          f"503＋{label} → response_unparsable 停送、只扣 1 次（不當 5xx 重試）")
    refused_without_request(cfg, f"{label}後")
    shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
r92 = P.get(cfg, "data", U("/te_chunked_ok?f92"))[0]
raw92 = gzip.open(os.path.join(cfg.base, ledger(cfg)["out_dir"], r92["raw_file"]), "rb").read()
check(r92["result"] == "ok" and raw92 == b"hello", f"合法分塊回應 → 正常解碼（{r92['result']}、本文 {raw92!r}）")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
stops(lambda: P.get(cfg, "data", U("/cl_dup_short?f92")))
r92b = reqs(cfg)[0]
check(r92b["result"] != "ok" and r92b["partial"], f"Content-Length: 5, 5 但只收到 3 位元組 → 不算完整（{r92b['result']}、partial）")
shutil.rmtree(D, ignore_errors=True)

# 93. 超長 Content-Length（403 帶 4,301 位數）→ 不得變成可重試的 io_error：response_unparsable 停送、只扣 1 次
D, cfg = env()
m = stops(lambda: P.get(cfg, "data", U("/cl_huge403?h93")))
check(m is not None and guard_reason(cfg) == "response_unparsable" and ledger(cfg)["total"] == 1,
      "403＋超長 Content-Length → response_unparsable 停送、只扣 1 次（不被當 io_error 重試）")
refused_without_request(cfg, "超長 Content-Length 後")
shutil.rmtree(D, ignore_errors=True)
# 以驗證後長度定界：實收超過宣告長度 → 不算完整（含 http.client 不定界的相同重複長度）
for path, label in (("/cl_over?d93", "Content-Length: 5 實送 8 位元組"), ("/cl_dup_over?d93", "Content-Length: 5, 5 實送 8 位元組")):
    D, cfg = env()
    stops(lambda: P.get(cfg, "data", U(path)))
    rr93 = reqs(cfg)
    raw93 = gzip.open(os.path.join(cfg.base, ledger(cfg)["out_dir"], rr93[0]["raw_file"]), "rb").read() if rr93 else None
    check(rr93 and rr93[0]["result"] != "ok" and rr93[0]["partial"] and raw93 == b"abcde",
          f"{label} → 只保存宣告長度內 5 位元組、不算完整（{rr93[0]['result'] if rr93 else None}）")
    shutil.rmtree(D, ignore_errors=True)

# 91. 舊控制位置（LocalAppData）有 F27 狀態 → approve 拒絕、get 封存停送；無法確認亦拒絕
for name, label in (("_guard/f27_blocked.json", "舊停止紀錄"), ("_guard/f27/inflight.json", "舊未結案檔"), ("_approvals/f27_stage0.json", "舊核准檔")):
    D, cfg = env()
    old = os.path.join(D, "old_lad", "taiwan-signal")
    os.makedirs(os.path.dirname(os.path.join(old, name)), exist_ok=True)
    open(os.path.join(old, name), "w").write("{}")
    cfg.legacy_roots = [old]
    h0 = HITS["*"]; w0 = _workdirs(cfg)
    m = stops(lambda: P.get(cfg, "data", U("/ok?lg91")))
    check(m is not None and "舊控制位置有 F27 狀態" in m and guard_reason(cfg) == "legacy_f27_state" and HITS["*"] == h0 and _workdirs(cfg) == w0,
          f"舊控制位置有{label} → get 封存停送、0 個請求、未建立子程序")
    shutil.rmtree(D, ignore_errors=True)
D, cfg = env(); os.remove(cfg.approval_path)
old = os.path.join(D, "old_lad", "taiwan-signal"); os.makedirs(os.path.join(old, "_guard", "f27"))
cfg.legacy_roots = [old]
check(stops(lambda: P.approve(cfg, "NEW91", 1)) is not None and not os.path.exists(cfg.approval_path), "舊控制位置有 F27 控制子目錄 → approve 拒絕、不寫核准")
shutil.rmtree(D, ignore_errors=True)
D, cfg = env()
real_ex91 = P.exists_strict
def ex91(p):
    if "old_lad" in p:
        raise P.Unknown(f"{p}：PermissionError（注入）")
    return real_ex91(p)
cfg.legacy_roots = [os.path.join(D, "old_lad", "taiwan-signal")]
P.exists_strict = ex91
try:
    m = stops(lambda: P.get(cfg, "data", U("/ok?lg91b")))
finally:
    P.exists_strict = real_ex91
check(m is not None and guard_reason(cfg) == "legacy_state_unconfirmed", "舊控制位置狀態無法確認 → 封存停送")
shutil.rmtree(D, ignore_errors=True)
check(os.path.normcase(P.Config(data_dir=tempfile.gettempdir()).legacy_roots[0]) == os.path.normcase(os.path.join(C.local_appdata(), "taiwan-signal")),
      "正式設定的舊控制位置＝目前帳號的 LocalAppData\\taiwan-signal")

# 87. 環境變數 SSL_CERT_FILE 指向測試 CA、未另給 cafile → 子程序清除該變數：測試 CA 不被信任 → TLS 驗證錯誤停送
old_scf = os.environ.get("SSL_CERT_FILE")
os.environ["SSL_CERT_FILE"] = os.path.join(CERTD, "ca.pem")
try:
    D, cfg = env(test={"tls": True, "port": TLS_GOOD_PORT, "cafile": os.path.join(CERTD, "ca.pem"), "tls_no_cafile": True})
    m = stops(lambda: P.get(cfg, "data", U("/ok?scf87")))
finally:
    if old_scf is None:
        os.environ.pop("SSL_CERT_FILE", None)
    else:
        os.environ["SSL_CERT_FILE"] = old_scf
check(m is not None and guard_reason(cfg) == "tls_verify_error", "SSL_CERT_FILE 指向非系統 CA → 子程序清除、不信任 → tls_verify_error 停送")
shutil.rmtree(D, ignore_errors=True)

for s_ in (srv, TLS_GOOD, TLS_WRONG):
    s_.shutdown()
shutil.rmtree(CERTD, ignore_errors=True)
print(f"\n{'全部通過' if not FAILS else f'失敗 {len(FAILS)} 項'}")
sys.exit(1 if FAILS else 0)
