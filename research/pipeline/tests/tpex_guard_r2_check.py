"""F22 第 2 輪補測（Codex F22 第 2 輪必修 #1–#6、#8）。不連網：假 opener；交易日曆強制離線；停止紀錄、請求鎖、稽核都在暫存資料夾。
- 真正跨程序：子程序持鎖取得驗證內容並寫停止紀錄，主程序同時等待，確認不送請求。
- 解除：持鎖、確認對象時間、稽核先寫、稽核失敗不解除、新封鎖交錯時拒絕。
- JSON 漏網形式、內文不完整、停止紀錄位置不可寫、舊探測連網函式停用、run_daily.ps1 實跑（替身腳本）。
用法：python tests/tpex_guard_r2_check.py（需 TS_DATA）。"""
import os, sys, io, json, time, shutil, tempfile, subprocess, http.client, urllib.error
os.environ["TS_CAL_OFFLINE"] = "1"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import tpex_guard as g, tpex_guard_release as rel, locks
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

class Hdr(dict):
    def get(self, k, d=None): return dict.get(self, k.lower(), d)

class Resp(io.BytesIO):
    status = 200
    def __init__(self, body=b"", hdr=None, partial=None):
        super().__init__(body); self.headers = Hdr({k.lower(): v for k, v in (hdr or {}).items()}); self.partial = partial
    def read(self, *a):
        if self.partial is not None: raise http.client.IncompleteRead(self.partial)
        return super().read(*a)
    def __enter__(self): return self
    def __exit__(self, *a): return False

class Op:
    def __init__(self, seq): self.seq = list(seq); self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1; x = self.seq.pop(0)
        if isinstance(x, BaseException): raise x
        return x if isinstance(x, Resp) else Resp(x)

class BadFp(io.BytesIO):
    def read(self, *a): raise ConnectionResetError("錯誤內文讀取中斷")

def http_err(code, body=b"", fp=True):
    return urllib.error.HTTPError("https://fake.invalid/", code, "x", Hdr(), (BadFp() if fp == "bad" else io.BytesIO(body)) if fp else None)
U = "https://fake.invalid/www/zh-tw/afterTrading/otc?date=2026/11/13&type=EW&response=json"
def fresh():
    d = tempfile.mkdtemp(); g.GUARDS = [os.path.join(d, "a", "_guard", "tpex_blocked.json"), os.path.join(d, "b", "_guard", "tpex_blocked.json")]
    g.REQ_LOCK = os.path.join(d, "lock", "tpex_request.lock"); g._consec = 0; g.LOCK_WAIT = 30.0; return d
def any_guard(): return any(os.path.exists(x) for x in g.GUARDS)
def outcome(op):
    try:
        g.open_json(U, op); return "ok"
    except g.Blocked: return "blocked"
    except g.TooManyFailures: return "stop"
    except Exception as e: return "transient:" + type(e).__name__

# ---- #3 JSON 漏網形式
for body, label in [(b'{"stat":"ok","message":"access denied"}', "stat＝ok 但 message＝access denied"),
                    (b'["Access denied"]', "陣列形式拒絕"),
                    (b'{"stat":"ok","data":"Too many requests"}', "data 是字串（控制訊息）"),
                    (b'{"stat":"ok","tables":[{"title":"Access denied","data":[]}]}', "表格標題含拒絕字樣"),
                    (b'{"stat":"error","detail":{"msg":"verify you are human"}}', "巢狀控制欄位")]:
    fresh(); check(outcome(Op([body])) == "blocked" and any_guard(), f"JSON 漏網補強：{label} → 封鎖")
fresh(); check(outcome(Op([b'{"stat":"ok","tables":[{"title":"x","data":[["access denied co"]]}]}'])) == "ok", "資料列內文字不視為控制訊息（不誤判）")
# ---- #4 內文不完整
fresh(); check(outcome(Op([Resp(partial=b"<html><title>Just a moment...")])) == "blocked", "200 讀取中斷、部分內文為驗證頁 → 封鎖")
fresh(); r = outcome(Op([Resp(partial=b'{"stat":"ok","tab')])); check(r == "transient:ConnectionError" and g._consec == 1, "200 讀取中斷、部分內文為 JSON → 暫時性錯誤並計數")
fresh(); check(outcome(Op([Resp(partial=b"")])) == "stop" and not any_guard(), "200 讀取中斷且無任何內容 → 無法判定，停止本程式")
fresh(); check(outcome(Op([http_err(503, fp="bad")])) == "stop", "503 錯誤內文讀取中斷 → 無法判定，停止本程式")
fresh(); check(outcome(Op([http_err(503, fp=None)])) == "stop", "503 沒有內文 → 無法判定，停止本程式")
fresh(); check(outcome(Op([http_err(503, b"<html>Service Unavailable</html>")])).startswith("transient") and not any_guard(), "503 完整內文且無驗證訊號 → 暫時性錯誤")
# ---- #5 停止紀錄位置不可寫 → 不送請求
d = fresh(); f = os.path.join(d, "file"); open(f, "w").close(); g.GUARDS[1] = os.path.join(f, "_guard", "tpex_blocked.json"); op = Op([b"{}"])
check(outcome(op) == "stop" and op.calls == 0, "任一停止紀錄位置不可寫 → 送出前停止，不送請求")
# ---- #1 真正跨程序：A 持鎖讀到驗證頁並寫停止紀錄；B 等鎖後不送請求
d = fresh()
child = f'''
import sys, os, io, time, json; sys.path.insert(0, {HERE!r}); os.environ["TS_CAL_OFFLINE"]="1"
import tpex_guard as g
g.GUARDS = {g.GUARDS!r}; g.REQ_LOCK = {g.REQ_LOCK!r}
class R(io.BytesIO):
    headers = {{}}
    def read(self, *a):
        open({os.path.join(d, "a_reading")!r}, "w").close(); time.sleep(2.0); return b"<html><title>Just a moment...</title></html>"
    def __enter__(self): return self
    def __exit__(self, *a): return False
class O:
    def open(self, req, timeout=60): return R()
try:
    g.open_json("https://fake.invalid/x", O()); sys.exit(10)
except g.Blocked:
    sys.exit(3)
'''
pa = subprocess.Popen([sys.executable, "-c", child], env=dict(os.environ, PYTHONUTF8="1"))
for _ in range(100):
    if os.path.exists(os.path.join(d, "a_reading")): break
    time.sleep(0.05)
op = Op([b'{"stat":"ok"}']); t0 = time.time(); r = outcome(op); waited = time.time() - t0; rc = pa.wait(30)
check(rc == 3 and r == "blocked" and op.calls == 0 and waited > 1.0,
      f"跨程序：A 持鎖判定封鎖並寫紀錄期間，B 等鎖（{waited:.1f} 秒）後讀到停止紀錄，不送請求")
# ---- #2 解除流程
def mkguard(utc):
    for x in g.GUARDS:
        os.makedirs(os.path.dirname(x), exist_ok=True); json.dump({"reason": "t", "utc": utc}, open(x, "w", encoding="utf-8"))
scope = os.path.join(tempfile.mkdtemp(), "scope.md"); open(scope, "w").write("範圍判定")
CONF = "2026-11-18 使用者：『確認 F22 解釋』（測試）"
fresh(); mkguard("U1")
try:
    rel.release(CONF, scope, "test", "U2"); check(False, "時間不符")
except SystemExit:
    check(all(os.path.exists(x) for x in g.GUARDS), "解除：停止紀錄時間與確認對象不符（新封鎖事件）→ 拒絕，停止紀錄保留")
fresh(); mkguard("U1")
for x in g.GUARDS:
    open(os.path.join(os.path.dirname(x), "released"), "w").close()   # 讓稽核資料夾無法建立
try:
    rel.release(CONF, scope, "test", "U1"); check(False, "稽核失敗")
except Exception:
    check(all(os.path.exists(x) for x in g.GUARDS), "解除：稽核寫入失敗 → 不解除，停止紀錄保留")
fresh(); mkguard("U1")
try:
    rel.release("太短", scope, "test", "U1"); check(False, "確認太短")
except SystemExit:
    check(all(os.path.exists(x) for x in g.GUARDS), "解除：缺少有效使用者確認 → 拒絕")
try:
    rel.release(CONF, os.path.join(tempfile.mkdtemp(), "none.md"), "test", "U1"); check(False, "缺範圍文件")
except SystemExit:
    check(all(os.path.exists(x) for x in g.GUARDS), "解除：缺少範圍判定文件 → 拒絕")
d = fresh(); mkguard("U1")
holder = f'''
import sys, time; sys.path.insert(0, {HERE!r})
import tpex_guard as g
g.REQ_LOCK = {g.REQ_LOCK!r}
with g.request_lock():
    open({os.path.join(d, "held")!r}, "w").close(); time.sleep(2.0)
'''
ph = subprocess.Popen([sys.executable, "-c", holder], env=dict(os.environ, PYTHONUTF8="1"))
for _ in range(100):
    if os.path.exists(os.path.join(d, "held")): break
    time.sleep(0.05)
t0 = time.time(); plan = rel.release(CONF, scope, "test", "U1"); waited = time.time() - t0; ph.wait(30)
audits = [p + ".release.json" for _, p in plan]
check(waited > 1.0 and len(plan) == 2 and not any_guard() and all(os.path.exists(a) for a in audits)
      and all(json.load(open(a, encoding="utf-8"))["user_confirmation"] == CONF for a in audits),
      f"解除：等待其他程序釋放請求鎖（{waited:.1f} 秒）後才進行；稽核含使用者確認，停止紀錄移到 released/")
check(len({os.path.basename(p) for _, p in plan}) == 1 and "_" in os.path.basename(plan[0][1]).split("Z", 1)[1], "解除：留存檔名含時間、程序與隨機碼")
# ---- #6 舊探測連網函式停用（匯入後呼叫也拒絕）
import f12d_tpex_otc_probe as d12, f12e_tpex_options_probe as e12, f12_probe as p12
for name, fn in [("f12d.get", lambda: d12.get(d12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), U)),
                 ("f12e.get", lambda: e12.get(e12.Budget(os.path.join(tempfile.mkdtemp(), "l.json")), U)),
                 ("f12_probe.get", lambda: p12.get(None, U, "x", "json"))]:
    try:
        fn(); check(False, name)
    except SystemExit as e:
        check("F22" in str(e), f"{name}：匯入後呼叫真實連網 → 拒絕")
# ---- #5／#8 run_daily.ps1 實跑（替身腳本，資料夾在暫存區，不碰真實資料與紀錄）
tmp = tempfile.mkdtemp(); data = os.path.join(tmp, "data"); os.makedirs(data)
src = open(os.path.join(HERE, "run_daily.ps1"), encoding="utf-8-sig").read()
src = src.replace('[Environment]::GetEnvironmentVariable("TS_DATA", "User")', '$null').replace('[Environment]::GetEnvironmentVariable("FINMIND_TOKEN", "User")', '$null')
open(os.path.join(tmp, "run_daily.ps1"), "w", encoding="utf-8-sig").write(src)
stubs = {"fm_daily.py": "0", "tpex_daily.py": "3", "tpex_extra.py": "0", "tpex_chips.py": "0", "backup.py": "0"}
for s, rc in stubs.items():
    open(os.path.join(tmp, s), "w", encoding="utf-8").write(f"import sys, os\nopen(os.path.join({tmp!r}, 'ran_{s}'), 'w').close()\nsys.exit({rc})\n")
p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(tmp, "run_daily.ps1")],
                   env=dict(os.environ, TS_DATA=data, FINMIND_TOKEN=""), capture_output=True, text=True, timeout=300)
ran = {s for s in stubs if os.path.exists(os.path.join(tmp, f"ran_{s}"))}
st = json.loads(open(os.path.join(data, "_backup", "last_daily_status.json"), encoding="utf-8-sig").read())
check(ran == {"fm_daily.py", "tpex_daily.py", "backup.py"} and len(st["skipped"]) == 2 and st["ok"] is False,
      f"run_daily.ps1 實跑：tpex_daily 結束碼 3 → tpex_extra、tpex_chips 未執行，備份照跑，狀態記失敗（實際執行：{sorted(ran)}）")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
