"""【歷史證據，已不可執行】F22（2026-11-17，Codex 第 4 輪）後，探測程式的連網入口（get／run）已無條件停用，本測試的模擬路徑不再可達。
結果保存在當時的 commit 與報告（F12-d：11/11；F12-e：36/36）。勿再當作現行測試執行。"""
"""F12-d 探測程式保護機制離線模擬（Codex F12-d 審查第 1 輪 #1–#4）。不連網：以假 opener 模擬各種回應。
用法：python tests/f12d_probe_check.py（在 research/pipeline 下執行，需 TS_DATA）。檔名不以 _test.py 結尾。"""
import os, sys, io, json, tempfile, ssl, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import f12d_tpex_otc_probe as p
p.time.sleep = lambda s: None; p.PACE = 0
FAILS = []
FAKE_URL = "https://fake.invalid/otc"   # 假 opener 不連網；只為讓 Request 物件可建立
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

class Resp(io.BytesIO):
    status = 200
    def geturl(self): return "u"
    def __enter__(self): return self
    def __exit__(self, *a): return False

class FakeOpener:
    def __init__(self, seq): self.seq = list(seq); self.calls = 0
    def open(self, req, timeout=60):
        self.calls += 1
        x = self.seq.pop(0)
        if isinstance(x, Exception): raise x
        return Resp(x)

def http(code): return urllib.error.HTTPError("u", code, "x", {}, None)
def budget():
    d = tempfile.mkdtemp(); return p.Budget(os.path.join(d, "ledger.json")), d

# 1 連續 3 次 5xx：第 3 次 HTTP 嘗試立即停止（不是重試耗盡後才算一次）
B, _ = budget(); op = FakeOpener([http(500), http(502), http(503), b"{}"])
try:
    p.get(B, FAKE_URL, op); check(False, "5xx 連續 3 次停止")
except p.Stop as e:
    check(op.calls == 3 and B.total == 3 and "連續 3" in str(e), f"5xx 連續 3 次即停止（實際 HTTP 嘗試 {op.calls}）")
# 2 跨請求連續失敗：URLError 兩次後成功 → 歸零
B, _ = budget(); op = FakeOpener([urllib.error.URLError("timeout"), urllib.error.URLError("timeout"), b"{}"])
check(p.get(B, FAKE_URL, op) == b"{}" and B.fail == 0, "暫時性錯誤重試後成功，連續失敗歸零")
# 3 403／429 立即停止
for code in (403, 429):
    B, _ = budget(); op = FakeOpener([http(code)])
    try:
        p.get(B, FAKE_URL, op); check(False, f"{code} 停止")
    except p.Stop:
        check(op.calls == 1, f"HTTP {code} 第 1 次即停止、不重試")
# 4 重新導向：不自動跟隨，3xx 立即停止且計入額度
B, _ = budget(); op = FakeOpener([http(302)])
try:
    p.get(B, FAKE_URL, op); check(False, "302 停止")
except p.Stop as e:
    check(B.total == 1 and "重新導向" in str(e), "HTTP 302 不跟隨、立即停止、計入額度 1")
check(p.OPENER is None, "F22 後本模組已無真實連線器（只保留離線模擬）")
# 5 TLS 錯誤立即停止
B, _ = budget(); op = FakeOpener([urllib.error.URLError(ssl.SSLCertVerificationError("bad"))])
try:
    p.get(B, FAKE_URL, op); check(False, "TLS 停止")
except p.Stop:
    check(op.calls == 1, "TLS／憑證錯誤第 1 次即停止")
# 6 上限：達 30 即停止，跨重啟累計（重新建立 Budget 讀回總數與最後請求時間）
B, d = budget(); B.total = p.CAP - 1; B.take()
try:
    B.take(); check(False, "上限停止")
except p.Stop:
    check(True, "達上限 30 時下一個請求被拒")
B2 = p.Budget(os.path.join(d, "ledger.json"))
check(B2.total == p.CAP and B2.last > 0, "重啟後讀回總數 30 與最後請求時間（不重置額度與間隔）")
# 7 非 JSON 與封鎖頁
for body in (b"<html>hello</html>", b"<html>captcha</html>"):
    try:
        p.check(body, "2026-11-13"); check(False, "非 JSON 停止")
    except p.Stop:
        check(True, f"非 JSON 回應停止（{body[:12]!r}）")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
