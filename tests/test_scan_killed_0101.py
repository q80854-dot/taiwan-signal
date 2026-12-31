"""故障演練第二輪（1/1）：08:20 定案做到一半，程序被強制關掉（SIGKILL，不是例外）。
重開後依定案狀態續做：三檔訊號各入帳一次、每一檔最多送出一次；送出後來不及記帳的那一檔不重送，改通知站主。"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHILD = r'''
import json, os, signal, sys
from datetime import datetime, timezone
kill, out = sys.argv[1], sys.argv[2]
import config; config.SYSTEM["db_path"] = os.environ["DRILL_DB"]
import state_store
import delivery, telegram_bot, scanner
from scanner import TWScanEngine
store = state_store.store
T = "2027-01-04"
sig = lambda i: {"id": f"drill-{i}", "ticker": f"{9000+i}.TW", "code": str(9000+i), "name": f"測試股{i}", "direction": "buy", "score": 80 + i,
                 "current_price": 100.0, "entry_price": 100.0, "tp1_pct": 7.5, "tp2_pct": 12.0, "tp3_pct": 18.0, "sl_pct": -5.0, "rr1": 1.5, "rr2": 2.4, "rr3": 3.6, "grade": "A", "atr": 2.0, "risk_pct": 1.0, "risk_twd": 5000, "expire_days": 15, "stop_loss": 95.0, "tp1": 107.5, "tp2": 112.0, "tp3": 118.0, "generated_at": datetime.now(timezone.utc).isoformat(),
                 "target_session": T, "result": "pending", "suggested_shares": 1000, "suggested_lots": 1000}
die = lambda: os.kill(os.getpid(), signal.SIGKILL)
log = lambda k, t: (lambda f: (f.write(json.dumps([k, t], ensure_ascii=False) + "\n"), f.flush(), os.fsync(f.fileno()), f.close()))(open(out, "a", encoding="utf-8"))
n = {"save": 0, "send": 0}
_save = store.save_signal
def save(s):
    r = _save(s); n["save"] += 1
    if kill == "save" and n["save"] == 2: die()
    return r
store.save_signal = save
def send(chat_id, text, parse_mode="HTML"):
    log("signal", text); n["send"] += 1
    if kill == "send" and n["send"] == 2: die()          # 對方已收到、我們還沒記帳
    return {"result": "accepted", "message_id": n["send"]}
delivery.send_once = send
telegram_bot.send_alert = lambda msg, lvl="info", **k: log("alert", msg) or True
scanner.time.sleep = lambda s: None
delivery.ensure_table()
e = TWScanEngine()
st, cur = store.read_meta(e.CSTATE_PREFIX + T)
if st != "ok":
    e._cstate_set(T, "decided", mode="final", slot="0820", run_id="drill", signals=[sig(i) for i in (1, 2, 3)])
    st, cur = store.read_meta(e.CSTATE_PREFIX + T)
if kill == "late":                                      # 過了一陣子的複查：先把卡在傳送中的列判為狀態不明
    import time; delivery.sweep_stale(time.time() + 3600)
if kill == "mark":
    e._cstate_after_push = lambda *a, **k: die()
if cur.get("state") != "done":
    print(json.dumps(e._consensus_resume(store, T, cur), ensure_ascii=False, default=str))
with store._conn() as c:
    rows = [r["id"] for r in c.execute("SELECT id FROM signals WHERE id LIKE ?", ("drill-%",)).fetchall()]
    led = [dict(r) for r in c.execute("SELECT subject_key, status FROM notification_deliveries").fetchall()]
print("RESULT" + json.dumps({"rows": sorted(rows), "ledger": led, "state": store.read_meta(e.CSTATE_PREFIX + T)[1]["state"]}))
'''


def _run(tmp, kill):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DATABASE_URL", "TELEGRAM_"))}
    env.update(PYTHONPATH=ROOT, DRILL_DB=str(tmp / "drill.db"), DISABLE_SCHEDULER="1", TELEGRAM_BOT_TOKEN="1:t", TELEGRAM_CHAT_ID="1001", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-c", CHILD, kill, str(tmp / "sent.jsonl")], cwd=tmp, env=env, capture_output=True, text=True, timeout=90)


def _sent(tmp):
    p = tmp / "sent.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.mark.parametrize("where", ["save", "send", "mark"])
def test_killed_midway_then_resumed_without_duplicates(tmp_path, where):
    a = _run(tmp_path, where)
    assert a.returncode == -9, "要真的被強制關掉：" + a.stderr[-600:]
    b = _run(tmp_path, "none")
    assert b.returncode == 0, b.stderr[-1200:]
    d = json.loads(b.stdout.split("RESULT")[1])
    assert d["rows"] == ["drill-1", "drill-2", "drill-3"], "每一檔剛好入帳一次"
    if where == "send":
        assert [x["status"] for x in d["ledger"]].count("accepted") == 2 and d["state"] == "pending_push", "有一檔不確定，先不當成完成"
        c = _run(tmp_path, "late")
        assert c.returncode == 0, c.stderr[-1200:]
        d = json.loads(c.stdout.split("RESULT")[1])
        assert sorted(x["status"] for x in d["ledger"]) == ["accepted", "accepted", "unknown"]
        assert any("測試股2" in t for k, t in _sent(tmp_path) if k == "alert"), "不確定有沒有送到的那一檔要告訴站主"
    assert d["state"] == "done" and d["rows"] == ["drill-1", "drill-2", "drill-3"]
    got = [t for k, t in _sent(tmp_path) if k == "signal"]
    assert [sum(f"測試股{i}" in t for t in got) for i in (1, 2, 3)] == [1, 1, 1], "每一檔剛好送出一次：不漏、不重複"
