"""F24C D0-a／D0-b 離線測試（第 2 版，對應 Codex D0-b 第 1 輪）。不連外網：本機 127.0.0.1 TLS 伺服器（openssl 於暫存資料夾產生測試 CA 與 data.gov.tw 伺服器憑證）。
- D0-a：datagov_guard.fetch 遇憑證驗證失敗 → 停止紀錄與結果紀錄含 verify_code／verify_message；不安全 context 也記 tls_error。
- D0-b：f24c_d0b_tls_probe._run_impl：最多 1 次 TCP connect()（DNS 1 次、只取第 1 個位址、不換位址）；驗證失敗 → 記錄＋停止紀錄（保存失敗也一定寫）；
  信任測試 CA 時交握成功 → 保存憑證鏈；兩者伺服器都收不到任何應用層位元組；空鏈／鏈失敗結構化；一次性核准（含兩個獨立程序競爭）。
- 不碰真實核准／停止紀錄。
用法：python tests/f24c_d0b_check.py（需 TS_DATA 與 openssl）。"""
import os, sys, ssl, json, time, socket, shutil, threading, tempfile, datetime, subprocess
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import datagov_guard as g
import f24c_d0b_tls_probe as d0b
import tpex_guard

FAILS = []
REAL = {"tpex": {p: os.path.exists(p) for p in tpex_guard.GUARDS}, "dg": {p: os.path.exists(p) for p in g.GUARDS},
        "appr": open(d0b.APPROVAL_PATH, "rb").read() if os.path.exists(d0b.APPROVAL_PATH) else None, "out": os.path.exists(d0b.OUT_ROOT)}
REAL_GUARDS = list(g.GUARDS); REAL_CC = g._create_connection; REAL_CTX = g._ctx_factory
REAL_GAI = d0b._getaddrinfo; REAL_WJ = d0b._write_json_atomic


def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))


# ---------- 測試憑證（暫存資料夾） ----------
CERTD = tempfile.mkdtemp()
def ossl(*args):
    subprocess.run(["openssl", *args], cwd=CERTD, check=True, capture_output=True)
open(os.path.join(CERTD, "leaf.ext"), "w").write("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                                                 "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:data.gov.tw\nsubjectKeyIdentifier=hash\n"
                                                 "authorityKeyIdentifier=keyid\n")
ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "3", "-subj", "/CN=Test CA F24C",
     "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=data.gov.tw")
ossl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "leaf.pem", "-days", "2", "-extfile", "leaf.ext")
open(os.path.join(CERTD, "fullchain.pem"), "w").write(open(os.path.join(CERTD, "leaf.pem")).read() + open(os.path.join(CERTD, "ca.pem")).read())


class TLSServer:
    """接受 1 次連線、完成交握，記錄交握後收到的應用層位元組數；之後 1 秒內若再有連線也計入 accepts。"""
    def __init__(self):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); self.ctx.load_cert_chain(os.path.join(CERTD, "fullchain.pem"), os.path.join(CERTD, "leaf.key"))
        self.s = socket.socket(); self.s.bind(("127.0.0.1", 0)); self.s.listen(4); self.port = self.s.getsockname()[1]
        self.app_bytes = None; self.handshake = None; self.accepts = 0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self.s.settimeout(3)
        try:
            c, _ = self.s.accept(); self.accepts += 1
        except OSError:
            self.s.close(); return
        c.settimeout(3)
        try:
            ss = self.ctx.wrap_socket(c, server_side=True); self.handshake = "ok"
            data = b""
            try:
                while True:
                    part = ss.recv(4096)
                    if not part: break
                    data += part
            except (OSError, ssl.SSLError):
                pass
            self.app_bytes = len(data); ss.close()
        except Exception as e:
            self.handshake = f"fail:{type(e).__name__}"; c.close()
        try:
            self.s.settimeout(1); c2, _ = self.s.accept(); self.accepts += 1; c2.close()
        except OSError:
            pass
        self.s.close()


def fresh():
    d = tempfile.mkdtemp()
    g.GUARDS = [os.path.join(d, "a", "_guard", "datagov_blocked.json"), os.path.join(d, "b", "_guard", "datagov_blocked.json")]
    g.REQ_LOCK = os.path.join(d, "lock", "datagov_request.lock")
    g._consec = 0; g._last_send = 0.0; g._last_connect = 0.0; g._sleep = lambda x: None; g._TLS = True; g._TARGET = None
    g._create_connection = REAL_CC; g._ctx_factory = REAL_CTX; g.IO_TIMEOUT = 5.0; g.CONNECT_TIMEOUT = 5.0
    d0b._getaddrinfo = REAL_GAI; d0b._write_json_atomic = REAL_WJ
    return d


def trust_test_ca():
    def f():
        c = ssl.create_default_context(); c.load_verify_locations(os.path.join(CERTD, "ca.pem")); return c
    return f


def outcome(fn):
    try: return ("ok", fn())
    except g.Blocked as e: return ("blocked", str(e))
    except g.Stop as e: return ("stop", str(e))
    except g.TempFailure as e: return ("temp", str(e))


def all_guard(): return all(os.path.exists(x) for x in g.GUARDS)
def any_guard(): return any(os.path.exists(x) for x in g.GUARDS)


# ---------- D0-a：守門記錄驗證失敗原因 ----------
fresh(); srv = TLSServer(); g._TARGET = ("127.0.0.1", srv.port); REC = []
r = outcome(lambda: g.fetch("https://data.gov.tw/robots.txt", lambda u: None, lambda i: REC.append(dict(i)), strict=True))
time.sleep(0.3)
te = (REC[-1].get("tls_error") if REC else None) or {}
check(r[0] == "blocked" and "verify_code=" in r[1] and all_guard(), f"D0-a：驗證失敗 → 持久停止，原因含 verify_code（{r[1][:120]}）")
check(te.get("verify_code") is not None and te.get("verify_message") and te.get("openssl") and "verify_x509_strict" in te,
      f"D0-a：結果紀錄含 verify_code／verify_message／OpenSSL／verify_flags（{ {k: te.get(k) for k in ('verify_code', 'verify_message')} }）")
check("verify_code=" in json.load(open(g.GUARDS[0], encoding="utf-8"))["reason"], "D0-a：停止紀錄原因含 verify_code")
check(te.get("str") and len(te["str"]) >= len(te.get("verify_message") or ""), "D0-a：保存例外字串全文")
fresh(); srv = TLSServer(); g._ctx_factory = lambda: ssl._create_unverified_context(); g._TARGET = ("127.0.0.1", srv.port); REC = []
r = outcome(lambda: g.fetch("https://data.gov.tw/", lambda u: None, lambda i: REC.append(dict(i))))
check(r[0] == "blocked" and "未要求憑證與主機名稱驗證" in r[1] and REC and (REC[-1].get("tls_error") or {}).get("type") == "UnsafeContext",
      "D0-a：context 未要求驗證 → 拒絕，且結果紀錄有 tls_error")

# ---------- D0-b ----------
def mk_approval(d, **kw):
    now = datetime.datetime.now(datetime.timezone.utc)
    a = {"approval_id": "F24C_D0B", "scope_sha256_lf": d0b.scope_sha(), "user_confirmation": "2026-11-18 使用者：『同意解除並診斷』",
         "approved_utc": now.isoformat(), "expires_utc": (now + datetime.timedelta(days=7)).isoformat(), "max_connections": 1,
         "host": "data.gov.tw", "consumed": False, "consumed_utc": None}
    a.update(kw); p = os.path.join(d, "approval.json"); json.dump(a, open(p, "w", encoding="utf-8"), ensure_ascii=False); return p
SHA = d0b.scope_sha()


def closed_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); pt = s.getsockname()[1]; s.close(); return pt


GAI_CALLS = []
def gai_fixed(*ports):
    def f(host, port, *a, **k):
        GAI_CALLS.append((host, port))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", pt)) for pt in ports]
    return f


def gai_raise(exc):
    def f(*a, **k):
        GAI_CALLS.append(a); raise exc
    return f


def probe(ctx=None, gai=None, approval_kw=None, pre=None):
    d = fresh(); srv = TLSServer(); g._TARGET = ("127.0.0.1", srv.port); GAI_CALLS.clear()
    if ctx: g._ctx_factory = ctx
    if gai: d0b._getaddrinfo = gai
    ap = mk_approval(d, **(approval_kw or {})); out = os.path.join(d, "out")
    if pre: pre(d, ap, out)
    r = outcome(lambda: d0b._run_impl(ap, d0b.SCOPE_DOC, out, SHA)); time.sleep(0.5)
    d0b._write_json_atomic = REAL_WJ
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8")) if os.path.exists(os.path.join(out, "result.json")) else None
    return r, srv, res, json.load(open(ap, encoding="utf-8")), out


r, srv, res, a, out = probe()
check(r[0] == "blocked" and res and res["outcome"] == "tls_failed" and res["tls_error"].get("verify_code") is not None and all_guard(),
      f"D0-b：驗證失敗 → 記錄 verify_code 並寫停止紀錄（{res and res.get('tls_error', {}).get('verify_message')}）")
check(res and res["verify_x509_strict"] is True and res["check_hostname"] is True and res["verify_mode"] == int(ssl.CERT_REQUIRED), "D0-b：紀錄當時驗證設定（嚴格、主機名稱、CERT_REQUIRED）")
check(srv.accepts == 1 and srv.app_bytes in (None, 0), f"D0-b：只連 1 次、伺服器未收到任何應用層位元組（accepts={srv.accepts}, app={srv.app_bytes}）")
check(a["consumed"] is True and json.load(open(os.path.join(out, "ledger.json"), encoding="utf-8"))["connections"] == 1, "D0-b：核准已消耗、計數帳 1")
check(res and res["addresses_returned"] >= 1 and res["address_used"][0] == "127.0.0.1", "D0-b：記錄使用的位址與 DNS 回傳數")

r, srv, res, a, out = probe(ctx=trust_test_ca())
check(r == ("ok", 0) and res["outcome"] == "tls_ok" and not any_guard(), f"D0-b：信任測試 CA → 交握成功、不寫停止紀錄（{r}）")
ch = res.get("verified_chain") or []
check(len(ch) == 2 and "data.gov.tw" in ch[0]["subject"] and "Test CA F24C" in ch[0]["issuer"] and all(os.path.exists(os.path.join(out, c["saved_as"])) for c in ch),
      f"D0-b：保存已驗證憑證鏈（{[c['subject'] for c in ch]}）")
check(srv.handshake == "ok" and srv.app_bytes == 0 and res["http_bytes_sent"] == 0 and srv.accepts == 1,
      f"D0-b：交握成功後未送任何 HTTP 位元組、只連 1 次（伺服器收到 {srv.app_bytes}，accepts={srv.accepts}）")

# 多位址：第 1 個被拒，不得改連第 2 個
cp = closed_port()
d = fresh(); srv2 = TLSServer(); out = os.path.join(d, "out"); ap = mk_approval(d); GAI_CALLS.clear()
d0b._getaddrinfo = gai_fixed(cp, srv2.port); g._TARGET = ("127.0.0.1", srv2.port)
r = outcome(lambda: d0b._run_impl(ap, d0b.SCOPE_DOC, out, SHA)); time.sleep(1.2)
res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
check(r[0] == "stop" and srv2.accepts == 0 and res["outcome"] == "temp_failure" and res["addresses_returned"] == 2 and not any_guard(),
      f"D0-b：DNS 回傳 2 個位址、第 1 個被拒 → 不換位址、不重試（第 2 個位址被連 {srv2.accepts} 次）")
check(len(GAI_CALLS) == 1, f"D0-b：DNS 只解析 1 次（{len(GAI_CALLS)}）")
r, srv, res, a, out = probe(gai=gai_raise(socket.gaierror(11001, "x")))
check(r[0] == "stop" and res["outcome"] == "temp_failure" and res["phase"] == "A_dns" and not any_guard() and srv.accepts == 0, "D0-b：DNS 失敗 → 記錄、不重試、不寫停止紀錄")
r, srv, res, a, out = probe(gai=lambda *x, **k: [])
check(r[0] == "blocked" and all_guard() and srv.accepts == 0, "D0-b：DNS 回傳空清單 → 持久停止")
r, srv, res, a, out = probe(gai=lambda *x, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 99999))])
check(r[0] == "blocked" and all_guard() and res and res["outcome"] == "blocked", "D0-b：連線階段其他錯誤（位址無效）→ 持久停止")

# 診斷保存失敗仍寫停止紀錄
def wj_fail(p, obj):
    if p.endswith("result.json"): raise OSError("disk full")
    return REAL_WJ(p, obj)
def pre_wj(d, ap, out): d0b._write_json_atomic = wj_fail
r, srv, res, a, out = probe(pre=pre_wj)
check(r[0] == "blocked" and "診斷保存失敗" in r[1] and all_guard(), "D0-b：TLS 失敗且 result.json 寫入失敗 → 仍寫兩處停止紀錄")
r, srv, res, a, out = probe(gai=gai_raise(ValueError("weird")), pre=pre_wj)
check(r[0] == "blocked" and "診斷保存失敗" in r[1] and all_guard(), "D0-b：DNS 階段其他錯誤且保存失敗 → 仍寫停止紀錄")
r, srv, res, a, out = probe(gai=lambda *x, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 99999))], pre=pre_wj)
check(r[0] == "blocked" and "診斷保存失敗" in r[1] and all_guard(), "D0-b：連線階段其他錯誤且保存失敗 → 仍寫停止紀錄")


# 鏈為空／鏈取得失敗 → 結構化結果
class FakeSS:
    def __init__(self, inner, chain): self.inner = inner; self.chain = chain
    def get_verified_chain(self):
        if self.chain == "raise": raise ssl.SSLError("chain fail")
        return self.chain
    def __getattr__(self, k): return getattr(self.inner, k)


def ctx_wrapping(chain):
    def f():
        c = trust_test_ca()(); orig = c.wrap_socket
        class W:
            verify_mode = c.verify_mode; check_hostname = c.check_hostname; verify_flags = c.verify_flags
            def wrap_socket(self, *a, **k): return FakeSS(orig(*a, **k), chain)
        return W()
    return f
r, srv, res, a, out = probe(ctx=ctx_wrapping([])); check(r == ("ok", 0) and res["outcome"] == "tls_ok_chain_empty", "D0-b：已驗證鏈為空 → tls_ok_chain_empty")
r, srv, res, a, out = probe(ctx=ctx_wrapping("raise")); check(r == ("ok", 0) and res["outcome"] == "tls_ok_chain_save_failed" and res["chain_error"], "D0-b：鏈取得失敗 → tls_ok_chain_save_failed")

# 核准與前置檢查：任一不符都不連線（DNS 都不查）
now = datetime.datetime.now(datetime.timezone.utc)
for label, kw in [("已消耗", {"consumed": True}), ("雜湊不符", {"scope_sha256_lf": "0" * 64}), ("連線次數不符", {"max_connections": 2}),
                  ("逾期", {"expires_utc": "2020-01-01T00:00:00+00:00"}), ("識別碼不符", {"approval_id": "F24C_STAGE1A"}),
                  ("核准時間在未來", {"approved_utc": (now + datetime.timedelta(hours=1)).isoformat()}),
                  ("有效期超過 7 日", {"expires_utc": (now + datetime.timedelta(days=7, seconds=5)).isoformat()}),
                  ("缺時區", {"approved_utc": now.replace(tzinfo=None).isoformat()})]:
    r, srv, res, a, out = probe(gai=gai_fixed(1), approval_kw=kw)
    check(r[0] == "stop" and not GAI_CALLS and not os.path.exists(out) and srv.accepts == 0, f"D0-b：核准{label} → 不連線、不建輸出")
def guard_present(d, ap, out):
    os.makedirs(os.path.dirname(g.GUARDS[0])); open(g.GUARDS[0], "w").write("{}")
r, srv, res, a, out = probe(gai=gai_fixed(1), pre=guard_present)
check(r[0] == "blocked" and not GAI_CALLS and a["consumed"] is False, "D0-b：停止紀錄存在 → 不認領、不連線")
def out_exists(d, ap, out): os.makedirs(out)
r, srv, res, a, out = probe(gai=gai_fixed(1), pre=out_exists); check(r[0] == "stop" and a["consumed"] is False and not GAI_CALLS, "D0-b：輸出目錄已存在 → 不認領")
def ro(d, ap, out): os.chmod(ap, 0o444)
r, srv, res, a, out = probe(gai=gai_fixed(1), pre=ro); check(r[0] == "stop" and not GAI_CALLS, "D0-b：核准無法標為已消耗 → 不連線")
def ledger_fail(d, ap, out):
    def w(p, obj):
        if p.endswith("ledger.json"): raise OSError("disk")
        return REAL_WJ(p, obj)
    d0b._write_json_atomic = w
r, srv, res, a, out = probe(gai=gai_fixed(1), pre=ledger_fail)
check(r[0] == "stop" and not GAI_CALLS and srv.accepts == 0, "D0-b：計數帳寫入失敗 → 不連線")

# 兩個獨立程序競爭同一核准：只有一個認領
d = fresh(); ap = mk_approval(d); outs = [os.path.join(d, "o1"), os.path.join(d, "o2")]; go = os.path.join(d, "go")
helper = os.path.join(d, "helper.py"); cport = closed_port()
open(helper, "w", encoding="utf-8").write("\n".join([
    "import sys, os, time, socket",
    f"sys.path.insert(0, {HERE!r})",
    "import datagov_guard as g, f24c_d0b_tls_probe as d0b",
    f"g.GUARDS = {g.GUARDS!r}; g.REQ_LOCK = {g.REQ_LOCK!r}",
    f"d0b._getaddrinfo = lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', {cport}))]",
    f"while not os.path.exists({go!r}): time.sleep(0.01)",
    "try:",
    f"    d0b._run_impl({ap!r}, d0b.SCOPE_DOC, sys.argv[1], {SHA!r}); print('ok')",
    "except g.Stop as e: print('stop', e)",
    "except g.Blocked as e: print('blocked', e)",
]) + "\n")
procs = [subprocess.Popen([sys.executable, helper, o], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ, PYTHONIOENCODING="utf-8")) for o in outs]
time.sleep(1.5); open(go, "w").write("1")
outs_txt = [p.communicate(timeout=120)[0].decode("utf-8", "replace") for p in procs]
check(sum(os.path.exists(o) for o in outs) == 1 and json.load(open(ap, encoding="utf-8"))["consumed"] is True,
      f"D0-b：兩個獨立程序同時執行 → 只有一個認領並取得連線資格（{[t.strip()[:30] for t in outs_txt]}）")

# 正式入口防呆
for label, setup in [("_TARGET", lambda: setattr(g, "_TARGET", ("127.0.0.1", 1))), ("_TLS", lambda: setattr(g, "_TLS", False)),
                     ("_create_connection", lambda: setattr(g, "_create_connection", lambda *a, **k: None)),
                     ("_ctx_factory", lambda: setattr(g, "_ctx_factory", trust_test_ca())),
                     ("_getaddrinfo", lambda: setattr(d0b, "_getaddrinfo", gai_fixed(1)))]:
    g._TARGET = None; g._TLS = True; g._create_connection = REAL_CC; g._ctx_factory = REAL_CTX; d0b._getaddrinfo = REAL_GAI; setup()
    r = outcome(lambda: d0b.run()); check(r[0] == "stop" and "測試掛鉤" in r[1], f"D0-b：測試掛鉤 {label} 未復原 → 正式入口拒絕")

g._TARGET = None; g._TLS = True; g._create_connection = REAL_CC; g._ctx_factory = REAL_CTX; d0b._getaddrinfo = REAL_GAI; g.GUARDS = REAL_GUARDS
check({p: os.path.exists(p) for p in tpex_guard.GUARDS} == REAL["tpex"], "tpex_guard 停止紀錄未被讀改")
check({p: os.path.exists(p) for p in g.GUARDS} == REAL["dg"], "真實 data.gov.tw 停止紀錄狀態未變")
check((open(d0b.APPROVAL_PATH, "rb").read() if os.path.exists(d0b.APPROVAL_PATH) else None) == REAL["appr"], "真實 D0-b 核准紀錄未被改動")
check(os.path.exists(d0b.OUT_ROOT) == REAL["out"], "真實 D0-b 輸出目錄未被建立")
shutil.rmtree(CERTD, ignore_errors=True)
print(f"\n{'全部通過' if not FAILS else f'失敗 {len(FAILS)} 項'}")
sys.exit(1 if FAILS else 0)
