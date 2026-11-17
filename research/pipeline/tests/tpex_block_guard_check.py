"""F22 櫃買封鎖即停（tpex_fetch.open_json／run、tpex_chips.get）離線模擬。不連網：以假 opener 模擬回應，停止紀錄寫到暫存資料夾。
用法：python tests/tpex_block_guard_check.py（需 TS_DATA）。檔名不以 _test.py 結尾。"""
import os, sys, io, json, tempfile, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tpex_fetch as tf
import tpex_chips
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

class Hdr(dict):
    def get(self, k, d=None): return dict.get(self, k.lower(), d)

class Resp(io.BytesIO):
    status = 200
    def __init__(self, body, hdr=None):
        super().__init__(body); self.headers = Hdr({k.lower(): v for k, v in (hdr or {}).items()})
    def __enter__(self): return self
    def __exit__(self, *a): return False

class Op:
    def __init__(self, seq): self.seq = list(seq); self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1; x = self.seq.pop(0)
        if isinstance(x, Exception): raise x
        return Resp(*x) if isinstance(x, tuple) else Resp(x)

def http(code): return urllib.error.HTTPError("https://fake.invalid/", code, "x", {}, None)
U = "https://fake.invalid/www/zh-tw/afterTrading/otc?date=2026/11/13&type=EW&response=json"
def fresh():
    tf.GUARD = os.path.join(tempfile.mkdtemp(), "_guard", "tpex_blocked.json")

# 1 正常 JSON 通過、不寫紀錄
fresh(); check(tf.open_json(U, Op([b'{"stat":"ok"}'])) == b'{"stat":"ok"}' and not os.path.exists(tf.GUARD), "正常 JSON 回應通過，不寫停止紀錄")
# 2 拒絕類 → Blocked＋停止紀錄；之後一律不送請求
for x, label in [(http(403), "HTTP 403"), (http(429), "HTTP 429"), (http(401), "HTTP 401"), (http(302), "HTTP 302 重新導向"),
                 ((b"<!DOCTYPE html><html><title>Just a moment...</title></html>",), "200 但回傳 HTML 驗證頁"),
                 ((b"Access denied", ), "200 但內文為拒絕文字"),
                 ((b'{"stat":"ok"}', {"cf-mitigated": "challenge"}), "回應標頭 cf-mitigated＝challenge")]:
    fresh()
    try:
        tf.open_json(U, Op([x])); r = False
    except tf.Blocked:
        r = os.path.exists(tf.GUARD)
    check(r, f"{label} → Blocked 並寫停止紀錄")
op = Op([b"{}"])
try:
    tf.open_json(U, op); check(False, "紀錄存在時拒絕")
except tf.Blocked:
    check(op.calls == 0, "停止紀錄存在時，不送任何請求")
# 3 暫時性錯誤不寫紀錄，照常丟出由呼叫端重試
for code in (500, 522, 525):
    fresh()
    try:
        tf.open_json(U, Op([http(code)])); r = False
    except tf.Blocked:
        r = False
    except urllib.error.HTTPError:
        r = not os.path.exists(tf.GUARD)
    check(r, f"HTTP {code}（暫時性）→ 照常丟出、不寫停止紀錄")
# 4 實際 opener 不跟隨重新導向
check(any(isinstance(h, tf._NoRedirect) for h in tf.OPENER.handlers), "實際 opener 已裝不跟隨重新導向的處理器")
# 5 fetch_day：Blocked 不被一般例外攔下重試；manifest 記 blocked_stop
class Man:
    def __init__(self): self.rows = []; self.last = {}
    def append(self, r): self.rows.append(r)
tf.time.sleep = lambda s: None
fresh(); calls = {"n": 0}
def fake_open(url, opener=None):
    calls["n"] += 1; tf._trip("HTTP 403", url)
orig = tf.open_json; tf.open_json = fake_open
orig_ce = tf.store.check_existing; tf.store.check_existing = lambda *a, **k: ("missing", None)
m = Man()
try:
    tf.fetch_day(tempfile.mkdtemp(), m, "otc", "2026-11-13", 0); check(False, "fetch_day Blocked")
except tf.Blocked:
    check(calls["n"] == 1 and m.rows and m.rows[-1]["state"] == "blocked_stop", "fetch_day 遇封鎖：只請求 1 次、不重試、manifest 記 blocked_stop")
# 6 run：Blocked 中止整批；紀錄存在時 run 不執行
fresh(); calls["n"] = 0; m = Man()
try:
    tf.run(tempfile.mkdtemp(), m, {"otc": "2026-11-01"}, ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"], 0); check(False, "run Blocked")
except tf.Blocked:
    check(calls["n"] == 1, "run 遇封鎖：整批中止（4 日中只送 1 個請求）")
try:
    tf.run(tempfile.mkdtemp(), Man(), {"otc": "2026-11-01"}, ["2026-11-13"], 0); check(False, "run guard")
except tf.Blocked:
    check(calls["n"] == 1, "停止紀錄存在時 run 不執行、不送請求")
# 7 run：連續 3 日失敗即停止（暫時性錯誤，不寫紀錄）
fresh(); calls["n"] = 0
def fail_open(url, opener=None):
    calls["n"] += 1; raise http(503)
tf.open_json = fail_open
days = [f"2026-11-{x:02d}" for x in range(3, 14)]
tf.run(tempfile.mkdtemp(), Man(), {"otc": "2026-11-01"}, days, 0)
check(calls["n"] == 3 * 4 and not os.path.exists(tf.GUARD), "連續 3 日暫時性失敗即停止整批（3 日×4 次嘗試＝12 次，不再往下）")
tf.open_json = orig; tf.store.check_existing = orig_ce
# 8 tpex_chips：get 走 open_json；終止上櫃名單遇封鎖不重試
check(tpex_chips.get.__code__.co_names.count("open_json") == 1, "tpex_chips.get 使用共用 open_json")
fresh()
os.makedirs(os.path.dirname(tf.GUARD), exist_ok=True); json.dump({"reason": "test"}, open(tf.GUARD, "w"))
try:
    tpex_chips.fetch_delisted(); check(False, "delist guard")
except tf.Blocked:
    check(True, "停止紀錄存在時，終止上櫃名單抓取不執行")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
