"""2026-12-03 隱私稽核（使用者：系統有什麼問題只有站主看得到）：會員與未登入者拿不到系統內部狀態。"""
import time
import uuid

import pytest

import members
import app as app_module


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    yield app_module.app.test_client()


def _as(c, email):
    sub = "p-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def test_strip_internal_keys_and_errors():
    d = {"budget_left": 150, "rows": [{"mis_fail": 3, "close": 1.0}], "errors": ["上櫃處置注意: HTTP 525"],
         "scan": {"errors": 2, "recon_samples": [1]}, "flags": {"errors": []}}
    out = members._strip_internal(d)
    assert "budget_left" not in out and out["rows"] == [{"close": 1.0}]
    assert out["errors"] == [members._GENERIC_ERR]
    assert out["scan"] == {"errors": 2} and out["flags"] == {"errors": []}


def test_actual_entry_price_is_private():
    assert "actual_entry_price" in members._PRIVATE_KEYS


def test_member_quote_status_minimal(cl):
    _as(cl, "m1@example.com")
    j = cl.get("/api/quote_status").get_json()
    assert set(j) <= {"market_open", "snapshot_at"}


def test_member_finmind_market_has_no_budget(cl, monkeypatch):
    import finmind_data
    monkeypatch.setattr(finmind_data, "market_pack", lambda: {"budget_left": 99, "inst": [], "errors": ["x: Expecting value"]})
    _as(cl, "m2@example.com")
    j = cl.get("/api/finmind/market").get_json()
    assert j["research_only"] is True and set(j) == {"ok", "research_only", "error"}   # 12/27：整包只給站主，額度與錯誤原文自然也不外流


def test_public_snapshots_hide_errors(cl, monkeypatch):
    import research_archive
    monkeypatch.setattr(research_archive, "index", lambda lim: [
        {"id": 1, "source": "twse", "status": "ok", "error": None},
        {"id": 2, "source": "tpex", "status": "error", "error": "Expecting value: line 1 column 1 (char 0)"}])
    # 12/24 站主決定：會員與訪客不可匯出／下載資料 → 清單與內容都只給站主（站主看得到失敗列）
    r = cl.get("/api/public/research-snapshots")
    assert r.status_code == 403 and "snapshots" not in r.get_json()
    assert cl.get("/api/public/research-snapshots/1").status_code == 403


def test_watchlist_delete_accepts_json_body(cl, monkeypatch):
    """代號與清單名稱放 body，不放網址（網址會進存取紀錄）。"""
    import stock_universe as su
    uni = [{"code": "3008", "name": "大立光", "market": "TSE"}]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    _as(cl, "m3@example.com")
    H = {"X-TS": "1"}
    assert cl.post("/api/my/watchlist", json={"code": "3008"}, headers=H).status_code == 200
    assert "3008" in str(cl.get("/api/my/watchlist").get_json())
    assert cl.delete("/api/my/watchlist", json={"code": "3008"}, headers=H).status_code == 200
    assert "3008" not in str(cl.get("/api/my/watchlist").get_json().get("items"))
    assert cl.delete("/api/my/alerts", json={"code": "3008"}, headers=H).status_code == 200
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "/api/my/watchlist?code=" not in html and "/api/my/alerts?code=" not in html and "/api/my/groups?name=" not in html


def test_scan_audit_and_run_ids_member_safe():
    d = {"scan_audit": {"run_id": "20261203-0820-abc", "date": "2026-12-03 08:20", "universe": 1900, "examined": 1100,
                        "passed": 300, "skipped": 800, "duration_sec": 420, "audited": 40, "mismatch": 1,
                        "recon_checked": 50, "recon_fixed": 2, "bar_final_summary": {"x": 1}, "expected_bar_date": "2026-12-02"},
         "scan_history": [{"scan_date": "2026-12-03", "run_id": "20261203-0820-abc", "errors": 3,
                           "errors_detail": [{"ticker": "1234.TW", "err": "HTTP 500"}], "signals_found": 5}],
         "active_signals": [{"code": "2330", "scan_run_id": "20261203-0820-abc"}]}
    out = members._strip_internal(d)
    a = out["scan_audit"]
    assert set(a) == {"run_id", "date", "universe", "examined", "passed", "skipped", "duration_sec"}
    assert a["run_id"] != "20261203-0820-abc" and a["run_id"].startswith("b")
    h = out["scan_history"][0]
    assert "errors" not in h and "errors_detail" not in h and h["signals_found"] == 5
    # 同一批次 → 同一個代稱（前端仍能比對漏斗與訊號卡是否同批）
    assert h["run_id"] == a["run_id"] == out["active_signals"][0]["scan_run_id"]


def test_member_state_has_no_raw_run_id(cl, monkeypatch):
    from state_store import store
    store.set_meta("last_scan_audit", {"run_id": "RAW-RUN-XYZ", "date": "2026-12-03 08:20", "audited": 9, "universe": 10})
    try:
        _as(cl, "m9@example.com")
        txt = cl.get("/api/state").get_data(as_text=True)
        assert "RAW-RUN-XYZ" not in txt and '"audited"' not in txt
        _as(cl, "boss@example.com")
        txt2 = cl.get("/api/state").get_data(as_text=True)
        assert "RAW-RUN-XYZ" in txt2
    finally:
        store.set_meta("last_scan_audit", None)
