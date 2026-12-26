"""12/26 漏斗逐檔（站主唯讀）：每一關的股票、一檔股票最近停在哪一關；沒有逐檔紀錄就照實說。"""
import json
import time
import uuid

import pytest

import app as appmod
import members
import scan_funnel as sf
import shadow
from state_store import store

RID = "add1830-20261224-184000-abcdef"


@pytest.fixture(autouse=True)
def db():
    shadow.ensure_table()

    def wipe():
        with store._conn() as c:
            for t in ("shadow_signals", "shadow_runs", "shadow_selection"):
                c.execute(f"DELETE FROM {t}")
    wipe()
    with store._conn() as c:
        for d in ("2026-12-22", "2026-12-23", "2026-12-24"):
            c.execute("INSERT INTO shadow_runs (run_at,bar_date) VALUES (?,?)", (d + "T14:20:00+00:00", d))
    base = {"run_id": RID, "scan_slot": "1830", "bar_date": "2026-12-24", "direction": "buy"}
    shadow.record_selection([
        dict(base, ticker="2330.TW", code="2330", name="測甲", raw_score=80, final_score=72, status="chip_below"),
        dict(base, ticker="2317.TW", code="2317", name="測乙", raw_score=82, final_score=82, status="preview_ok"),
        dict(base, ticker="2454.TW", code="2454", name="測丙", raw_score=81, final_score=81, status="brand_new")])
    yield
    wipe()


def sh(code, day, kind, feats=None, d="buy", score=77):
    with store._conn() as c:
        c.execute("INSERT INTO shadow_signals (bar_date,ticker,code,name,kind,direction,score,features,sample_slot) VALUES (?,?,?,?,?,?,?,?,'2200')",
                  (day, code + ".TW", code, "名" + code, kind, d, score, json.dumps(feats or {})))


def test_run_groups_match_funnel_counts_and_order():
    r = sf.stocks(RID)
    assert r["total"] == 3 and [g["key"] for g in r["groups"]] == ["preview_ok", "chip_below", "brand_new"]
    assert {g["key"]: len(g["rows"]) for g in r["groups"]} == shadow.selection_status_counts(RID)
    assert r["groups"][2]["label"] == "狀態無法辨識"                     # 新狀態不可被藏起來
    assert sf.stocks("none")["groups"] == []


def test_why_lists_recorded_stages_only():
    sh("2330", "2026-12-24", "candidate"); sh("2330", "2026-12-23", "rejected", {"reject": "vol_low"}); sh("2330", "2026-12-22", "control", score=0)
    w = sf.why("2330")
    assert w["days"] == 3 and w["name"] == "測甲"
    assert [(r["date"], r["stage"]) for r in w["rows"]] == [("2026-12-24", "籌碼面扣分後未達門檻"), ("2026-12-23", "分數達標但被規則擋下"),
                                                           ("2026-12-22", "沒有成為候選")]
    assert w["rows"][0]["raw"] == 80 and w["rows"][0]["final"] == 72 and w["rows"][1]["note"] == shadow.REASONS["vol_low"]
    assert w["rows"][2]["side"] is None and w["rows"][2]["raw"] is None      # 對照組的方向與分數是假設，不當成系統判斷
    assert sf.why("9999")["rows"] == []


def test_every_reject_reason_has_text():
    sh("2330", "2026-12-23", "rejected", {}); sh("2317", "2026-12-23", "rejected", {"reject": "x_new"})
    assert [r["note"] for r in sf.why("2330")["rows"] if r["date"] == "2026-12-23"] == ["原因沒有記錄"]
    assert [r["note"] for r in sf.why("2317")["rows"] if r["date"] == "2026-12-23"] == ["x_new"]


def test_endpoint_owner_only_and_validates(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(members, "is_owner_email", lambda e: e == "boss@example.com", raising=False)
    cl = appmod.app.test_client()
    u = "/api/admin/scan_funnel/stocks"
    sub = "p-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "m-fs@example.com", "測試者")
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    assert cl.get(u + "?code=2330").status_code == 403
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    with appmod.app.test_request_context(u + "?code=2330"):
        assert appmod.app.view_functions["api_admin_scan_funnel_stocks"]().get_json()["code"] == "2330"
    for q in ("?code=<b>", "?code=1", "", "?run_id=a%27"):
        with appmod.app.test_request_context(u + q):
            assert appmod.app.view_functions["api_admin_scan_funnel_stocks"]()[1] == 400
