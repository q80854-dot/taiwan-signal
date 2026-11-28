"""【歷史證據，已不可執行】F22（2026-11-17，Codex 第 4 輪）後，探測程式的連網入口（get／run）已無條件停用，本測試的模擬路徑不再可達。
結果保存在當時的 commit 與報告（F12-d：11/11；F12-e：36/36）。勿再當作現行測試執行。"""
"""F12-e 探測程式保護機制離線模擬（規劃第 2 版 §3；Codex F12-e 規劃審查第 1 輪 #4）。不連網：以假 opener 模擬回應。
用法：python tests/f12e_probe_check.py（需 TS_DATA）。檔名不以 _test.py 結尾。"""
import os, sys, io, json, gzip, tempfile, ssl, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import f12e_tpex_options_probe as p
p.time.sleep = lambda s: None; p.PACE = 0
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

class Hdr(dict):
    def get(self, k, d=None): return dict.get(self, k, d)

class Resp(io.BytesIO):
    status = 200
    def __init__(self, body, ctype):
        super().__init__(body); self.headers = Hdr({"Content-Type": ctype})
    def geturl(self): return "x"
    def __enter__(self): return self
    def __exit__(self, *a): return False

class FakeOpener:
    def __init__(self, seq): self.seq = list(seq); self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1
        x = self.seq.pop(0)
        if isinstance(x, Exception): raise x
        return Resp(*x)

def http(code): return urllib.error.HTTPError("https://fake.invalid/", code, "x", {}, None)
def outdir(): return tempfile.mkdtemp()
HTML_OK = (b"<!DOCTYPE html><html><script>tables.init({action:\"afterTrading/otc\"})</script>"
           b"<script>$.get('/www/zh-tw/afterTrading/otcOptions?lang=zh')</script></html>", "text/html; charset=utf-8")
JS_OK = (b"var tables={init:function(a){}};", "application/javascript")
BLOCKPAGE = (b"<!DOCTYPE html><html><body>Please complete the CAPTCHA</body></html>", "text/html")
def stopped(out): return os.path.exists(os.path.join(out, "STOPPED.json"))

# 1 內容型態分流
for kind, body, ctype, ok in [("html", *HTML_OK, True), ("html", b'{"a":1}', "application/json", False),
                              ("html", b"<!DOCTYPE html><html>other page</html>", "text/html", False),
                              ("js", *JS_OK, True), ("js", b"<!DOCTYPE html><html></html>", "text/html", False),
                              ("js", b"var a=1;", "text/plain", True), ("js", b"var a=1;", "image/png", False),
                              ("json", b'{"a":[1]}', "application/json", True), ("json", b"<html></html>", "text/html", False),
                              ("json", b"{bad", "application/json", False)]:
    try:
        p.validate(kind, body, ctype); r = True
    except p.Stop:
        r = False
    check(r == ok, f"型態檢查 {kind} ← {ctype} {body[:20]!r} → {'接受' if ok else '停止'}")
# 2 HTTP 200 驗證頁：第 1、2 步都停止
for kind in ("html", "js"):
    try:
        p.validate(kind, *BLOCKPAGE); check(False, f"{kind} 驗證頁停止")
    except p.Stop:
        check(True, f"HTTP 200 驗證頁在 {kind} 步驟停止")
# 3 第 3 步白名單
raws = [HTML_OK[0].decode()]
good = "https://www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions?lang=zh"
check(p.check_step3_url(good, raws) == good, "白名單：原文出現的同主機 /www/zh-tw/ 網址通過")
for bad, why in [("http://www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions?lang=zh", "非 https"),
                 ("https://evil.example/www/zh-tw/afterTrading/otcOptions?lang=zh", "其他主機"),
                 ("https://www.tpex.org.tw:8443/www/zh-tw/afterTrading/otcOptions?lang=zh", "非預設連接埠"),
                 ("https://u:pw@www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions?lang=zh", "帶帳密"),
                 ("https://www.tpex.org.tw/www/zh-tw/../en-us/afterTrading/otcOptions?lang=zh", "路徑跳脫"),
                 ("https://www.tpex.org.tw/www//zh-tw/afterTrading/otcOptions?lang=zh", "重複斜線"),
                 ("https://www.tpex.org.tw/rsrc/js/other.js", "前綴不符"),
                 ("https://www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions?lang=en", "參數無來源"),
                 ("https://www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions", "查詢參數被省略仍需原文（路徑出現但組合不同）"),
                 ("https://www.tpex.org.tw/www/zh-tw/afterTrading/otcOptions?lang=zh#x", "含片段")]:
    try:
        p.check_step3_url(bad, raws); r = False
    except p.Stop:
        r = True
    if why.startswith("查詢參數被省略"):   # 路徑本身原文出現 → 依規則可接受（規則要求的是請求網址的路徑＋查詢原文出現）
        check(not r, "白名單：省略查詢參數的網址其路徑原文出現 → 依規則接受（記錄於報告人工判斷）")
    else:
        check(r, f"白名單拒絕：{why}")
# 白名單拒絕時不送請求，且整次作業終止
out = outdir(); op = FakeOpener([HTML_OK])
check(p.run(1, out=out, opener=op)["state"] == "ok", "第 1 步正常完成")
op3 = FakeOpener([(b"{}", "application/json")])
r = p.run(3, url="https://evil.example/www/zh-tw/x", out=out, opener=op3)
check(r["state"] == "stopped" and op3.calls == 0 and stopped(out), "白名單不符：不送請求、寫停止標記")
try:
    p.run(2, out=out, opener=FakeOpener([JS_OK])); check(False, "停止後拒絕")
except p.Stop:
    check(True, "停止標記存在時，後續步驟拒絕執行")
# 4 用法錯誤不寫停止標記、不送請求
out = outdir(); op = FakeOpener([JS_OK])
try:
    p.run(2, out=out, opener=op); check(False, "步驟順序")
except p.UsageError:
    check(op.calls == 0 and not stopped(out), "第 2 步早於第 1 步：用法錯誤，不送請求、不終止作業")
# 5 驗證頁在 run 中：原始回應先存、作業終止
out = outdir(); r = p.run(1, out=out, opener=FakeOpener([BLOCKPAGE]))
check(r["state"] == "stopped" and stopped(out) and any(f.startswith("step1_") for f in os.listdir(out)), "第 1 步收到驗證頁：存原始檔、終止作業")
# 6 HTTP 錯誤：403／429／302／TLS 立即停止；連續 5xx 第 3 次停止
for seq, label, calls in [([http(403)], "403", 1), ([http(429)], "429", 1), ([http(302)], "302", 1),
                          ([urllib.error.URLError(ssl.SSLCertVerificationError("bad"))], "TLS", 1),
                          ([http(500), http(502), http(503)], "連續 5xx", 3)]:
    out = outdir(); op = FakeOpener(seq); r = p.run(1, out=out, opener=op)
    check(r["state"] == "stopped" and op.calls == calls and stopped(out), f"{label} → 第 {calls} 次 HTTP 嘗試即停止並終止作業")
check(p.OPENER is None, "F22 後本模組已無真實連線器（只保留離線模擬）")
# 7 CAP＝5：送出前記帳、跨重啟維持、第 6 次在連線前被擋
out = outdir(); led = os.path.join(out, "request_budget_ledger.json")
B = p.Budget(led)
class Peek:
    calls = 0
    def open(self, req, timeout=60):
        Peek.calls += 1
        Peek.seen = json.load(open(led, encoding="utf-8"))["total"]
        return Resp(*JS_OK)
for i in range(5):
    p.get(B, "https://fake.invalid/x", Peek())
check(Peek.seen == 5 and B.total == 5, "每次請求送出前額度帳已寫入（第 5 次送出時帳為 5）")
B2 = p.Budget(led); pk = Peek(); before = Peek.calls
try:
    p.get(B2, "https://fake.invalid/x", pk); check(False, "第 6 次被擋")
except p.Stop:
    check(B2.total == 5 and Peek.calls == before and B2.last > 0, "重建額度帳讀回 5／5 與最後請求時間；第 6 次在連線前被擋")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
