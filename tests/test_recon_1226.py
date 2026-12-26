"""12/26 數字對照（唯讀）：場次標示、待結算對照、兩種 R 值同樣本比較。"""
import json
import subprocess

import pytest

import recon
import shadow
from state_store import store
from tests._appsrc import dashboard_part


@pytest.fixture(autouse=True)
def db():
    shadow.ensure_table()
    with store._conn() as c:
        for t in ("shadow_signals", "shadow_runs", "signals", "scan_history"):
            c.execute(f"DELETE FROM {t}")
    store.set_meta("last_scan_audit", {"run_id": "add1830-20261224-184000-abc", "slot": "1830", "date": "2026-12-24 18:44",
                                       "expected_bar_date": "2026-12-24"})
    yield
    with store._conn() as c:
        for t in ("shadow_signals", "shadow_runs", "signals", "scan_history"):
            c.execute(f"DELETE FROM {t}")


def sh(tk, day, kind="candidate", status="pending", result=None, r=None, cr=None, cst=None, d="buy"):
    with store._conn() as c:
        c.execute("INSERT INTO shadow_signals (bar_date,ticker,code,kind,direction,status,result,r_multiple,champion_r,champion_status) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)", (day, tk, tk[:4], kind, d, status, result, r, cr, cst))


def sig(i, tk, at, d="buy"):
    with store._conn() as c:
        c.execute("INSERT INTO signals (id,ticker,code,name,direction,status,result,generated_at) VALUES (?,?,?,?,?,'active','pending',?)",
                  (i, tk, tk[:4], "名" + tk[:4], d, at))


def test_slot_from_run_id_never_guesses():
    assert recon.slot_of_run("add1830-20261224-1") == "1830" and recon.slot_of_run("scan-2026") == "1630"
    assert recon.slot_of_run("pre-2026") == "0820" and recon.slot_of_run("xx") is None and recon.slot_of_run(None) is None
    assert recon.slot_zh(None) == "—" and recon.slot_zh("unknown") == "—"


def test_scan_labels_separate_site_and_learning():
    with store._conn() as c:
        c.execute("INSERT INTO shadow_runs (run_at,bar_date,sample_slot,cand_saved,rej_saved,ctrl_saved) VALUES ('2026-12-23T14:20:00+00:00','2026-12-23','2200',5,9,9)")
        c.execute("INSERT INTO shadow_runs (run_at,bar_date,sample_slot,cand_saved,rej_saved,ctrl_saved) VALUES ('2026-12-24T10:44:00+00:00',NULL,'unknown',0,0,0)")
        c.execute("INSERT INTO scan_history (scan_date,scanned,signals_found,created_at,run_id) VALUES ('2026-12-24',1200,3,'2026-12-24T10:44:00+00:00','add1830-x')")
    s = recon.build()["scans"]
    assert s["site"] == {"slot": "晚間 18:30", "bar_date": "2026-12-24", "finished_at": "2026-12-24 18:44"}
    assert s["learning"] == {"slot": "夜間 22:00", "bar_date": "2026-12-23", "finished_at": "2026-12-23 22:20"}   # 只做結算的場次不算
    assert s["recent"][0]["slot"] == "晚間 18:30" and s["recent"][0]["finished_at"] == "2026-12-24 18:44"


def test_pending_same_definition_as_ops_and_formal_set_difference():
    for i, k in enumerate(("candidate", "rejected", "control")):
        sh(f"900{i}.TW", "2026-12-24", k)
    sh("2330.TW", "2026-12-18"); sig("a", "2330.TW", "2026-12-21T00:20:00+00:00")              # 週一 08:20 → 對到上週五
    sh("2317.TW", "2026-12-22", status="closed", result="tp1", r=1, cst="provisional"); sig("b", "2317.TW", "2026-12-22T08:40:00+00:00")
    sh("2454.TW", "2026-12-22", status="unresolved", result="unfilled_limit"); sig("c", "2454.TW", "2026-12-22T08:40:00+00:00")
    sh("2412.TW", "2026-12-22", d="sell"); sig("d", "2412.TW", "2026-12-22T08:40:00+00:00")     # 方向不同不能算同一筆
    sh("1101.TW", "2026-11-02"); sig("e", "1101.TW", "2026-12-22T08:40:00+00:00")               # 太久以前的不能硬配
    p = recon.build()["pending"]
    assert p["shadow_total"] == shadow.ops_stats("2000-01-01")["pending_n"] == 6
    assert p["formal_total"] == 5 and p["both"] == 1
    assert [x["code"] for x in p["shadow_closed"]] == ["2317"] and [x["code"] for x in p["shadow_unresolved"]] == ["2454"]
    assert {x["code"] for x in p["no_shadow"]} == {"2412", "1101"}


def test_r_compare_uses_same_sample_and_lists_the_rest():
    sh("1.TW", "2026-12-01", status="closed", result="sl", r=-1.0, cr=-1.0, cst="final")
    sh("2.TW", "2026-12-01", status="closed", result="tp1", r=1.0, cr=1.6, cst="final")
    sh("3.TW", "2026-12-01", status="closed", result="tp1", r=5.0, cst="provisional")            # 分批未定案：不可混進平均
    sh("4.TW", "2026-12-01", status="closed", result="sl", r=-1.0, cr=-9.0)                       # 舊值待重算：不可混進平均
    sh("5.TW", "2026-12-01", kind="control", status="closed", result="tp1", r=9, cr=9, cst="final")
    r = recon.build()["r_all"]
    assert (r["closed"], r["paired"], r["research_avg_r"], r["staged_avg_r"], r["diff"]) == (4, 2, 0.0, 0.3, 0.3)
    assert round(sum(x["contrib"] for x in r["by_result"]), 3) == r["diff"]
    assert {u["reason"]: u["n"] for u in r["unpaired"]} == {"分批還沒全部出場": 1, "舊紀錄，還沒重算": 1}
    assert r["all_research_avg_r"] == 1.0


def test_empty_is_none_not_zero_and_read_error_raises(monkeypatch):
    r = recon.build()["r_all"]
    assert r["paired"] == 0 and r["research_avg_r"] is None and r["diff"] is None
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    with pytest.raises(RuntimeError):
        recon.build()


def test_read_only():
    src = open(recon.__file__, encoding="utf-8").read().upper()
    assert not any(w in src for w in ("INSERT ", "UPDATE ", "DELETE ", "CREATE ", "ALTER ", "SET_META"))


def test_frontend_draws_missing_as_dash_and_escapes():
    js = dashboard_part("39a-recon.js")
    data = {"at": "2026-12-26 23:40:00", "days": 30, "scans": {"site": None, "learning": None, "recent": []},
            "pending": {"shadow_total": 10, "by_kind": [], "formal_total": 1, "both": 0, "shadow_closed": [],
                        "shadow_unresolved": [], "no_shadow": [{"code": "2330", "name": "<img>", "date": "2026-12-22"}]},
            "r_recent": {"paired": 0, "closed": 3}, "r_all": None}
    code = ("const escH=s=>String(s).replace(/</g,'&lt;'),esc2=escH;const el={dataset:{},innerHTML:''};"
            "const document={getElementById:()=>el};var _lrn={d:{progress:{pending:7},generated_at:'2026-12-26 22:00:00'}};\n" + js
            + f"\n_rcLast={json.dumps(data)};_rcDraw();console.log(el.innerHTML);")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    h = out.stdout
    assert "還沒有紀錄" in h and "差 3 筆" in h and "&lt;img>" in h and "<img>" not in h
    assert "已結束 3 筆" in h and "undefined" not in h and "NaN" not in h
