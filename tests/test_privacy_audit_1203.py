"""2026-12-03 上線前隱私／資安稽核（12/07 外部人士以一般會員身分試用前）：
- 會員、未登入訪客不能直接拿到或反推站主本金：account_balance_twd、raw_json（訊號原文）、新台幣損益、
  當日虧損上限、「建議約 N 張」文字一律移除；資金曲線改為以 100 起算的指數，盈虧比改給比率。
- 系統內部狀態（資料來源錯誤、FinMind 額度、資料庫狀態）只給站主。
- 會員不能用 probe 直接打證交所 MIS；自選股報價 15 秒內共用；AI 財報產生要 X-TS、每位會員有上限。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import json
import time
import uuid

import pytest

import members
import app as app_module

H = {"X-TS": "1"}


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    import protect
    protect.clear_cache()
    yield app_module.app.test_client()
    protect.clear_cache()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _owner(c):
    _as(c, "boss", "boss@example.com")


def _member(c):
    s = "m-" + uuid.uuid4().hex[:8]
    _as(c, s, s + "@example.com")
    return s


PERF = {"total": 10, "closed": 4, "wins": 3, "losses": 1, "win_rate": 75.0, "max_drawdown": -3.2, "sharpe": 1.1,
        "total_pnl": 36000, "avg_win": 18000, "avg_loss": -9000,
        "equity_curve": [{"date": "起始", "balance": 500000}, {"date": "2026-12-01", "balance": 520000},
                         {"date": "2026-12-02", "balance": 536000}],
        "recent_trades": [{"code": "2330", "result": "tp1", "pnl_twd": 12000, "suggested_shares": 200,
                           "raw_json": json.dumps({"suggested_shares": 200, "risk_twd": 10000, "position_value": 200000})}]}


# ───────── 純函式 ─────────
def test_strip_removes_capital_and_reindexes_curve():
    out = members._strip(PERF)
    s = json.dumps(out, ensure_ascii=False)
    for bad in ("raw_json", "total_pnl", "avg_win", "avg_loss", "pnl_twd", "suggested_shares", "500000", "536000"):
        assert bad not in s, bad
    assert [p["balance"] for p in out["equity_curve"]] == [100.0, 104.0, 107.2]
    assert out["pl_ratio"] == 2.0
    assert out["win_rate"] == 75.0 and out["max_drawdown"] == -3.2


def test_strip_text_and_system_fields():
    o = {"checks": [{"msg": "建議約 2.0 張，占當日成交 0.1%（2000 張）"}],
         "system_status": {"daily_loss": {"max_loss": 30000, "today_loss": 0, "remaining": 30000},
                           "data_issues": ["風控狀態暫時無法讀取（資料庫）"], "level": "ok"},
         "db_ok": False, "source": {"last_error": "HTTP 307", "ok": True},
         "risk": {"account_balance_twd": 500000, "per_trade_pct": 2.0}}
    out = members._strip(o)
    assert out["checks"][0]["msg"] == "占當日成交 0.1%（2000 張）"
    assert out["system_status"] == {"level": "ok"}
    assert "db_ok" not in out and out["source"] == {"ok": True}
    assert out["risk"] == {"per_trade_pct": 2.0}


def test_strip_curve_handles_numbers_and_missing():
    assert members._equity_index([200.0, 210.0, None]) == [100.0, 105.0, None]
    assert members._equity_index([]) == []
    assert members._equity_index([{"date": "a", "balance": None}]) == [{"date": "a", "balance": None}]


# ───────── 端點（實際以會員身分請求） ─────────
def test_member_performance_has_no_twd(cl, monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "get_performance_summary", lambda *a, **k: json.loads(json.dumps(PERF)))
    _member(cl)
    assert cl.get("/api/performance").status_code == 403                      # 12/28（OWNER-1228-OK 第 16 項）：只有站主
    j = members._strip(json.loads(json.dumps(PERF)))                          # 清理函式仍要把金額拿掉（之後要開放給會員時的底線）
    s = json.dumps(j, ensure_ascii=False)
    assert "500000" not in s and "raw_json" not in s and "risk_twd" not in s and "36000" not in s
    assert j["equity_curve"][0]["balance"] == 100.0 and j["pl_ratio"] == 2.0
    _owner(cl)
    import protect
    protect.clear_cache()
    j = cl.get("/api/performance").get_json()
    assert j["total_pnl"] == 36000 and j["equity_curve"][0]["balance"] == 500000   # 站主不受影響


def test_member_signal_check_hides_lots(cl, monkeypatch):
    import health
    seen = []
    monkeypatch.setattr(health, "check_signal", lambda k, owner=True: seen.append(owner) or {"checks": [{"name": "流動性", "msg": "建議約 2.0 張，占當日成交 0.1%（2000 張）"}]})
    _member(cl)
    r = cl.get("/api/signal_check/2330")
    s = r.get_data(as_text=True)
    assert "建議約" not in s
    # 2026-12-06 隱私方案 B：訊號檢核只給站主，會員 403，且根本不會呼叫 health 產生內容
    assert r.status_code == 403 and seen == []
    _owner(cl)
    import protect
    protect.clear_cache()
    assert cl.get("/api/signal_check/2330").status_code == 200 and seen == [True]


def test_public_summary_has_no_capital(cl):
    r = cl.get("/api/public/summary")
    assert r.status_code == 200
    j = r.get_json()
    assert "account_balance_twd" not in json.dumps(j)
    assert (j.get("risk") or {}).get("per_trade_pct") is not None


def test_system_status_endpoints_owner_only(cl):
    _member(cl)
    for p in ("/api/finmind/status", "/api/source_health"):
        assert cl.get(p).status_code == 403, p


def test_quote_probe_owner_only(cl, monkeypatch):
    import realtime
    calls = []
    monkeypatch.setattr(realtime, "probe", lambda *a, **k: calls.append(a) or {"ok": True})
    _member(cl)
    assert cl.get("/api/quote_status?probe=2330").status_code == 403
    assert calls == []
    _owner(cl)
    assert cl.get("/api/quote_status?probe=2330").status_code == 200 and len(calls) == 1


def test_watchlist_mis_shared_for_15s(monkeypatch):
    import realtime
    calls = []
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: calls.append(list(pairs)) or {p[0]: {"price": 1.0} for p in pairs})
    members._MIS_CACHE.clear()
    a = members._mis_cached([("2330", "TSE"), ("2317", "TSE")])
    b = members._mis_cached([("2330", "TSE"), ("2317", "TSE")])
    assert a == b and len(calls) == 1
    members._mis_cached([("2330", "TSE"), ("1101", "TSE")])
    assert calls[-1] == [("1101", "TSE")]            # 只補抓沒快取的那一檔
    members._MIS_CACHE.clear()


def test_stock_report_build_needs_header_and_member_quota(cl, monkeypatch):
    import reports
    monkeypatch.setattr(reports, "get_stock_report", lambda code: None)
    built = []
    monkeypatch.setattr(reports, "build_stock_report", lambda code: built.append(code) or {"code": code})
    import stock_universe as su
    monkeypatch.setattr(su, "get_stock_info_any", lambda *a, **k: {"name": "x"})
    app_module._RPT_BUILDS.clear()
    _member(cl)
    assert cl.get("/api/stock_report/2330?build=1").status_code == 403          # 沒有 X-TS（跨站連結）不產生
    assert built == []
    for i in range(6):
        assert cl.get("/api/stock_report/2330?build=1", headers=H).status_code == 200
    assert cl.get("/api/stock_report/2330?build=1", headers=H).status_code == 429
    assert len(built) == 6
    app_module._RPT_BUILDS.clear()


def test_member_admin_delete_button_not_inline_js():
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "memberDelete('${escA(" not in html
    assert 'onclick="memberDelete(this.dataset.s,this.dataset.l)"' in html


def test_shared_cache_flood_keeps_recent_entries():
    src = app_source()
    i = src.index("def _shared_cache(")
    assert "_RESP_CACHE.clear()" not in src[i:i + 3000]
