"""F22 櫃買共用守門（tpex_guard）與每日抓取（tpex_fetch／tpex_chips）離線模擬。Codex F22 第 1 輪必修 #3–#9。
不連網：以假 opener 模擬回應；停止紀錄、請求鎖、manifest 都改到暫存資料夾（第 15、16 項以子程序實跑，依賴目前真實停止紀錄存在）。
用法：python tests/tpex_block_guard_check.py（需 TS_DATA）。檔名不以 _test.py 結尾。"""
import os, sys, io, json, tempfile, subprocess, urllib.error
os.environ["TS_CAL_OFFLINE"] = "1"   # 交易日曆只讀快取，不連 FinMind（Codex F22 第 2 輪 #8）
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import tpex_guard as g, tpex_fetch as tf, tpex_chips as tc, locks
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

class Hdr(dict):
    def get(self, k, d=None): return dict.get(self, k.lower(), d)

class Resp(io.BytesIO):
    status = 200
    def __init__(self, body, hdr=None, read_fail=False):
        super().__init__(body); self.headers = Hdr({k.lower(): v for k, v in (hdr or {}).items()}); self.read_fail = read_fail
    def read(self, *a):
        if self.read_fail: raise ConnectionResetError("中斷")
        return super().read(*a)
    def __enter__(self): return self
    def __exit__(self, *a): return False

class Op:
    def __init__(self, seq): self.seq = list(seq); self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1; x = self.seq.pop(0)
        if isinstance(x, BaseException): raise x
        return x if isinstance(x, Resp) else Resp(x)

def http(code, hdr=None, body=b"<html>Service Unavailable</html>"):   # 有內文的一般錯誤頁（空內文會被視為無法判定）
    return urllib.error.HTTPError("https://fake.invalid/", code, "x", Hdr({k.lower(): v for k, v in (hdr or {}).items()}), io.BytesIO(body))
U = "https://fake.invalid/www/zh-tw/afterTrading/otc?date=2026/11/13&type=EW&response=json"
REAL_GUARDS = list(g.GUARDS)
def fresh():
    d = tempfile.mkdtemp(); g.GUARDS = [os.path.join(d, "a", "_guard", "tpex_blocked.json"), os.path.join(d, "b", "_guard", "tpex_blocked.json")]
    g.REQ_LOCK = os.path.join(d, "lock", "tpex_request.lock"); g._consec = 0
def guarded(): return all(os.path.exists(x) for x in g.GUARDS)
def expect_block(op, label):
    try:
        g.open_json(U, op); check(False, label)
    except g.Blocked:
        check(guarded(), label + " → Blocked，兩處停止紀錄都寫入")
tf.time.sleep = lambda s: None; tc.time.sleep = lambda s: None

# 1 正常
fresh(); check(g.open_json(U, Op([b'{"stat":"ok","tables":[]}'])).startswith(b"{") and not any(map(os.path.exists, g.GUARDS)), "正常 JSON 通過，不寫停止紀錄")
# 2 拒絕狀態碼與重新導向
for c in (401, 403, 429, 301, 302, 307):
    fresh(); expect_block(Op([http(c)]), f"HTTP {c}")
# 3 200 但驗證內容／標頭
fresh(); expect_block(Op([b"<!DOCTYPE html><title>Just a moment...</title>"]), "200 HTML 驗證頁")
fresh(); expect_block(Op([b"Access denied"]), "200 純文字拒絕")
fresh(); expect_block(Op([Resp(b'{"stat":"ok"}', {"cf-mitigated": "challenge"})]), "標頭 cf-mitigated＝challenge")
# 4 JSON 內拒絕訊息（#3）
fresh(); expect_block(Op([b'{"stat":"access denied"}']), "JSON stat＝access denied")
fresh(); expect_block(Op([b'{"stat":"error","message":"Too many requests"}']), "JSON message＝Too many requests")
fresh(); r = g.open_json(U, Op([b'{"stat":"\xe6\x9f\xa5\xe8\xa9\xa2\xe7\x84\xa1\xe8\xb3\x87\xe6\x96\x99"}']))
check(r is not None and not any(map(os.path.exists, g.GUARDS)), "JSON stat 非 ok 但無拒絕字樣（查詢無資料）→ 交回驗證，不視為封鎖")
# 5 5xx 搭配驗證（#4）
fresh(); expect_block(Op([http(503, {"cf-mitigated": "challenge"})]), "503 搭配 cf-mitigated 標頭")
fresh(); expect_block(Op([http(503, body=b"<html><title>Just a moment...</title></html>")]), "503 搭配驗證頁")
for c in (500, 522, 525):
    fresh()
    try:
        g.open_json(U, Op([http(c, body=b"<html>Error</html>")])); ok = False
    except g.Blocked:
        ok = False
    except urllib.error.HTTPError:
        ok = not any(map(os.path.exists, g.GUARDS))
    check(ok, f"HTTP {c}（無驗證訊號）→ 暫時性錯誤照常丟出，不寫停止紀錄")
# 6 讀取中斷前已收到驗證標頭（#4）
fresh(); expect_block(Op([Resp(b"", {"cf-mitigated": "challenge"}, read_fail=True)]), "讀內文前先檢查標頭（內文讀取中斷）")
# 7 停止紀錄寫入失敗仍停止（#5）
fresh(); blocker = tempfile.mktemp(); open(blocker, "w").close()
g.GUARDS = [os.path.join(blocker, "x", "tpex_blocked.json")] * 2     # 父路徑是檔案 → 無法建立
orig_pf = g.preflight; g.preflight = lambda: None    # 模擬「送出前可寫、封鎖時寫入卻失敗」的極端情況
try:
    g.open_json(U, Op([http(403)])); check(False, "寫入失敗仍停止")
except g.Blocked as e:
    check("寫入失敗" in str(e), "停止紀錄寫入失敗 → 仍丟 Blocked（訊息註明寫入失敗）")
g.preflight = orig_pf
# 8 Blocked 不被一般例外攔下（#5）
fresh()
try:
    try:
        g.open_json(U, Op([http(403)]))
    except Exception:
        check(False, "except Exception 攔下 Blocked")
except g.Blocked:
    check(True, "Blocked 繼承 BaseException，一般 except Exception 攔不下")
# 9 任一處停止紀錄存在 → 不送請求（#7）
for i in (0, 1):
    fresh(); os.makedirs(os.path.dirname(g.GUARDS[i])); open(g.GUARDS[i], "w").write("{}")
    op = Op([b"{}"])
    try:
        g.open_json(U, op); check(False, "guard")
    except g.Blocked:
        check(op.calls == 0, f"第 {i + 1} 處停止紀錄存在（{'TS_DATA' if i == 0 else '固定位置'}）→ 不送請求")
check(REAL_GUARDS[1].startswith(os.environ.get("LOCALAPPDATA", "~")) and not REAL_GUARDS[1].startswith(os.environ.get("TS_DATA", "?")),
      "固定位置停止紀錄不在 TS_DATA 下（換資料根目錄或還原舊資料不會解除）")
# 10 跨程序請求鎖（#7）
fresh(); tok = locks.try_acquire(g.REQ_LOCK); g.LOCK_WAIT = 0.3; op = Op([b"{}"])
try:
    g.open_json(U, op); check(False, "lock")
except g.TooManyFailures:
    check(op.calls == 0, "請求鎖被其他程序持有 → 等待逾時停止，不送請求")
locks.release(g.REQ_LOCK, tok); g.LOCK_WAIT = 300.0
# 11 連續 3 次 HTTP 嘗試失敗（#8）
fresh(); op = Op([ConnectionResetError(), ConnectionResetError(), b"{}", ConnectionResetError(), ConnectionResetError(), ConnectionResetError()])
n = 0
for _ in range(6):
    try:
        g.open_json(U, op); n = 0
    except ConnectionResetError:
        pass
    except g.TooManyFailures:
        break
check(op.calls == 6, "成功會歸零；連續第 3 次失敗嘗試即丟 TooManyFailures（共 6 次：2 敗、1 成、3 敗）")
# 12 fetch_day（#5、#8）
class Man:
    def __init__(self, fail=False): self.rows = []; self.last = {}; self.fail = fail
    def append(self, r):
        if self.fail: raise OSError("manifest 寫入失敗")
        self.rows.append(r)
orig_ce = tf.store.check_existing; tf.store.check_existing = lambda *a, **k: ("missing", None)
fresh(); g.OPENER = Op([http(403)]); m = Man()
try:
    tf.fetch_day(tempfile.mkdtemp(), m, "otc", "2026-11-13", 0); check(False, "fetch_day")
except g.Blocked:
    check(g.OPENER.calls == 1 and m.rows[-1]["state"] == "blocked_stop", "fetch_day 遇封鎖：1 次、不重試、manifest 記 blocked_stop")
fresh(); g.OPENER = Op([http(403)])
try:
    tf.fetch_day(tempfile.mkdtemp(), Man(fail=True), "otc", "2026-11-13", 0); check(False, "fetch_day manifest fail")
except g.Blocked:
    check(True, "manifest 寫入失敗不掩蓋封鎖：仍丟 Blocked")
fresh(); g.OPENER = Op([http(503) for _ in range(5)]); m = Man()
try:
    tf.fetch_day(tempfile.mkdtemp(), m, "otc", "2026-11-13", 0); check(False, "fetch_day consec")
except g.TooManyFailures:
    check(g.OPENER.calls == 3 and m.rows[-1]["state"] == "failure_stop", "fetch_day 連續 3 次 503 → 停止（3 次，非 4 次），記 failure_stop")
# 13 run（#8）
fresh(); g.OPENER = Op([http(429)] + [b"{}"] * 5)
try:
    tf.run(tempfile.mkdtemp(), Man(), {"otc": "2026-11-01"}, ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"], 0); check(False, "run")
except g.Blocked:
    check(g.OPENER.calls == 1, "run 遇封鎖：整批中止（4 日只送 1 個請求）")
op = Op([b"{}"]); g.OPENER = op
try:
    tf.run(tempfile.mkdtemp(), Man(), {"otc": "2026-11-01"}, ["2026-11-13"], 0); check(False, "run guard")
except g.Blocked:
    check(op.calls == 0, "停止紀錄存在時 run 不送請求")
fresh(); g.OPENER = Op([http(522) for _ in range(10)])
try:
    tf.run(tempfile.mkdtemp(), Man(), {"otc": "2026-11-01"}, [f"2026-11-{x:02d}" for x in range(3, 14)], 0); check(False, "run consec")
except g.TooManyFailures:
    check(g.OPENER.calls == 3 and not any(map(os.path.exists, g.GUARDS)), "run 連續 3 次 522 → 停止整批（共 3 次 HTTP 嘗試），不寫停止紀錄")
tf.store.check_existing = orig_ce
# 14 終止上櫃名單路徑（#8）
tmp = tempfile.mkdtemp(); tc.MAN = os.path.join(tmp, "manifest.jsonl"); tc.RAW = os.path.join(tmp, "raw"); os.makedirs(tc.RAW)
fresh(); g.OPENER = Op([ConnectionResetError()] * 10)
try:
    tc.fetch_delisted(); check(False, "delist consec")
except g.TooManyFailures:
    check(g.OPENER.calls == 3, "終止上櫃名單：連續 3 次失敗即停止（不再逐年各試 4 次）")
fresh(); os.makedirs(os.path.dirname(g.GUARDS[1])); open(g.GUARDS[1], "w").write("{}"); op = Op([b"{}"]); g.OPENER = op
try:
    tc.fetch_delisted(); check(False, "delist guard")
except g.Blocked:
    check(op.calls == 0, "終止上櫃名單：停止紀錄存在時不送請求")
# 15 主程式結束碼 3（實跑子程序；依賴真實停止紀錄存在，不連網）
env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", TS_CAL_OFFLINE="1")
if any(os.path.exists(x) for x in REAL_GUARDS):
    for s in ("tpex_daily.py", "tpex_extra.py", "tpex_chips.py"):
        p = subprocess.run([sys.executable, os.path.join(HERE, s)], env=env, capture_output=True, text=True, timeout=600)
        check(p.returncode == 3, f"{s}：真實停止紀錄存在 → 結束碼 3（實際 {p.returncode}）")
else:
    print("SKIP 第 15 項：目前沒有真實停止紀錄")
# 16 已結案探測停用（#6）
for s in ("f12_probe.py", "f12d_tpex_otc_probe.py", "f12e_tpex_options_probe.py"):
    p = subprocess.run([sys.executable, os.path.join(HERE, s), "--step", "1"], env=env, capture_output=True, text=True, timeout=120)
    check(p.returncode != 0 and "F22" in p.stderr, f"{s} 已停用（不送請求即結束）")
# 17 run_daily.ps1 會在結束碼 3 後跳過其餘櫃買程式
t = open(os.path.join(HERE, "run_daily.ps1"), encoding="utf-8-sig").read()
check("$LASTEXITCODE -eq 3" in t and "$tpexBlocked" in t, "run_daily.ps1：任一櫃買程式結束碼 3 → 其餘櫃買程式跳過")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
