"""W04／W10 缺陷重現（合成資料、暫存 SQLite、mock Telegram、外連封鎖）。
用法（repo 根目錄）：python docs/unified/repro/repro_w04_w10.py .  [--any-sha]
注意：本腳本會匯入 app（與既有 pytest 相同，含會員模組的程式碼），但只用合成請求，不讀、不輸出任何會員或站主資料。
結束碼：全部重現＝0，任一項未重現＝1。"""
import os, sys, re, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolate
_isolate.setup(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else ".")
import app
_isolate.verify()
from flask import jsonify, request
R = _isolate.Results()

# ── TS-001 內層：?a=1&b=2 與 ?a=1%26b%3D2（單一參數 a 的值是 "1&b=2"）語意不同，卻共用快取
calls = []
@app._shared_cache(60)
def _probe_ts001():
    calls.append(request.args.to_dict(flat=False)); return jsonify(args=request.args.to_dict(flat=False))
with app.app.test_request_context("/x?a=1&b=2"):
    r1 = _probe_ts001().get_json()
with app.app.test_request_context("/x?a=1%26b%3D2"):
    r2 = _probe_ts001().get_json()
R.check("TS-001_inner_collision", len(calls) == 1 and r2 == {"args": {"a": ["1"], "b": ["2"]}},
        f"handler 執行 {len(calls)} 次；第二個請求（a='1&b=2'）拿到 {r2}")

# ── TS-001 外層：protect._cache_key()（角色判定用合成值固定，不依賴登入設定）
import protect, members
_orig = members.viewer_is_owner
members.viewer_is_owner = lambda: False
try:
    with app.app.test_request_context("/api/x?a=1&b=2"):
        k1 = protect._cache_key()
    with app.app.test_request_context("/api/x?a=1%26b%3D2"):
        k2 = protect._cache_key()
finally:
    members.viewer_is_owner = _orig
R.check("TS-001_outer_collision", k1 == k2, f"k1={k1!r} k2={k2!r}")

# ── TS-002：慢請求持鎖中，鎖表超過 512 被整表 clear，同 key 第二個請求拿到新鎖、重複執行
st = {"n": 0, "first_active": False, "first_timeout": False, "first_active_when_second": None}
first_in = threading.Event(); second_in = threading.Event(); release = threading.Event(); errs = []
@app._shared_cache(60)
def _probe_ts002():
    if request.args.get("k") == "slow":
        st["n"] += 1
        if st["n"] == 1:
            st["first_active"] = True; first_in.set()
            if not release.wait(10):
                st["first_timeout"] = True          # 第一個逾時離開＝不能算重疊
            st["first_active"] = False
        else:
            st["first_active_when_second"] = st["first_active"]   # 第二個進入時，第一個是否仍在受保護區段內
            second_in.set()
    return jsonify(ok=True)
def call(q):
    try:
        with app.app.test_request_context("/y?" + q):
            _probe_ts002()
    except Exception as e:
        errs.append(repr(e))
def _slow_key():
    return next((k for k in app._RESP_LOCKS if "k=slow" in k), None)
t1 = threading.Thread(target=call, args=("k=slow",)); t1.start()
entered1 = first_in.wait(5)
held = app._RESP_LOCKS.get(_slow_key()) if entered1 else None
for i in range(520):
    call(f"k=f{i}")
cleared = held is not None and app._RESP_LOCKS.get(_slow_key()) is not held
t2 = threading.Thread(target=call, args=("k=slow",)); t2.start()
entered2 = second_in.wait(5)
release.set(); t1.join(15); t2.join(15)
overlap = bool(entered2 and st["first_active_when_second"] is True)
R.check("TS-002_lock_clear_double_exec",
        entered1 and held is not None and cleared and overlap and not st["first_timeout"] and st["n"] == 2 and not errs,
        f"第一次進入={entered1} 原鎖已被清出鎖表={cleared} 第二次進入時第一次仍在執行={overlap} "
        f"第一次逾時={st['first_timeout']} 執行次數={st['n']}（預期 1） 例外={errs}")

# ── W10 共用：mock Telegram
import scheduled_jobs, telegram_bot
from state_store import store
telegram_bot.TELEGRAM_CHAT_ID = "1"; telegram_bot.TELEGRAM_BOT_TOKEN = "dummy-not-a-real-token"
sent = []; attempts = {"n": 0}
def ok_sender(chat, t):
    attempts["n"] += 1; sent.append(t); return True
def fail_sender(chat, t):
    attempts["n"] += 1; return False

# ── TS-004：先 escape 再以 3500 字切割 → entity 被切斷
telegram_bot.send_message = ok_sender
para = "甲" * 3498 + "&" + "乙" * 10        # escape 後 & → &amp;，剛好跨在 3500 邊界
scheduled_jobs._push_report_tg("pre", {"date": "2099-01-01", "narrative": para, "narrative_source": "rule"})
p = [t.rstrip("\n") for t in sent]
R.check("TS-004_entity_split", len(p) == 3 and p[1].endswith("&a") and p[2].startswith("mp;"),
        f"段數={len(p)}；第 2 段結尾={p[1][-4:] if len(p) > 1 else None!r}；第 3 段開頭={p[2][:4] if len(p) > 2 else None!r}")

# ── TS-003：全部段落送失敗後 claim 不釋放；通道恢復後同版本被去重擋下
# 以「包一層、只記錄」的方式觀察 claim_notice 的呼叫與回傳值（不額外呼叫、不寫入）
claims = []
_real_claim = store.claim_notice
def _spy_claim(key, ttl):
    r = _real_claim(key, ttl); claims.append((key, r)); return r
store.claim_notice = _spy_claim
sent.clear(); attempts["n"] = 0
rep = {"date": "2099-01-02", "narrative": "測試", "narrative_source": "rule"}
key = "report_tg:post:2099-01-02:rule"
telegram_bot.send_message = fail_sender
first = scheduled_jobs._push_report_tg("post", rep); first_attempts = attempts["n"]; c1 = list(claims)
telegram_bot.send_message = ok_sender; attempts["n"] = 0; claims.clear()
second = scheduled_jobs._push_report_tg("post", rep); second_attempts = attempts["n"]; c2 = list(claims)
claims.clear()
ctrl = scheduled_jobs._push_report_tg("post", {**rep, "date": "2099-01-03"})   # 對照：新鍵在通道正常時可送出
store.claim_notice = _real_claim
R.check("TS-003_claim_not_released",
        first is False and first_attempts >= 1 and c1 == [(key, True)]
        and second is False and second_attempts == 0 and c2 == [(key, False)] and ctrl is True,
        f"第一次：claim 取得={c1} 送出 {first_attempts} 則且全失敗；第二次（通道已恢復）：claim 回傳={c2} 送出 {second_attempts} 則；"
        f"對照新鍵送出成功={ctrl}")
R.finish()
