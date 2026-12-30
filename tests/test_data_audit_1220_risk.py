"""2026-12-20 工程審查 D04：風控每日虧損兩個來源（meta 紀錄、signals 表已結案虧損）的狀態讓站主看得見。

- 只新增唯讀狀態輸出（health.risk_daily_loss_status），不改 risk_manager 的判斷與單來源放行規則（站主決定事項）。
- 四組對帳：同筆虧損兩邊都記（不重複相加）、只有一邊可讀（partial 降級）、兩邊都讀不到、前一交易日熔斷。
- 每一組都和 check_daily_loss_limit() 的判斷一致；唯讀狀態不發任何通知。
- 只有站主看得到：/api/diagnostics（站主）多這個欄位；會員與訪客的 API 不多出來。"""
from datetime import datetime, timedelta, timezone

import pytest

import risk_manager as rm

TPE = timezone(timedelta(hours=8))
MAX = rm.ACCOUNT_BALANCE_TWD * rm.MAX_DAILY_RISK


@pytest.fixture()
def env(monkeypatch):
    notes = []
    monkeypatch.setattr(rm, "_strict_holiday", lambda d: False)
    monkeypatch.setattr(rm, "_daily_loss", {"date": "", "loss_twd": 0.0, "signal_count": 0})
    monkeypatch.setattr(rm, "_notify_unavailable_once", lambda day, detail: notes.append(detail) or True)

    def set_sources(meta, sig):
        monkeypatch.setattr(rm, "_meta_losses", lambda: meta)
        monkeypatch.setattr(rm, "_signal_losses", lambda days: sig)
    return set_sources, notes


def _both(now):
    import health
    st = health.risk_daily_loss_status(now)
    ref = rm.check_daily_loss_limit(now)
    return st, ref


def test_d04_same_loss_in_both_sources_not_double_counted(env):
    set_sources, notes = env
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)          # 週五晚上
    set_sources((True, {"2026-12-18": 5000.0}), ("ok", {"2026-12-18": 5000.0}))
    st, ref = _both(now)
    assert st["state"] == "ok" and st["by_day"]["2026-12-18"] == 5000
    assert st["decision_source"]["2026-12-18"] == "both"
    assert st["exceeded"] == ref["exceeded"] and st["unavailable"] == ref.get("unavailable", False)
    assert {s["key"]: s["state"] for s in st["sources"]} == {"meta": "ok", "signals": "ok"}


def test_d04_only_one_source_is_partial(env):
    set_sources, notes = env
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    set_sources((False, {}), ("ok", {"2026-12-18": 3000.0}))
    st, ref = _both(now)
    assert st["state"] == "partial" and ref["partial"] is True
    assert {s["key"]: s["state"] for s in st["sources"]} == {"meta": "error", "signals": "ok"}
    assert st["by_day"]["2026-12-18"] == 3000 and st["decision_source"]["2026-12-18"] == "signals"
    assert st["exceeded"] is False and ref["exceeded"] is False            # 單來源放行規則不變（站主決定事項）


def test_d04_both_sources_down_is_unavailable_without_notifying(env):
    set_sources, notes = env
    import health
    now = datetime(2026, 12, 18, 19, 0, tzinfo=TPE)
    set_sources((False, {}), ("error", {}))
    st = health.risk_daily_loss_status(now)
    assert st["state"] == "unavailable" and st["unavailable"] is True and notes == []   # 唯讀：不發通知
    ref = rm.check_daily_loss_limit(now)
    assert ref["unavailable"] is True


def test_d04_previous_trading_day_breaker(env):
    set_sources, notes = env
    now = datetime(2026, 12, 21, 7, 0, tzinfo=TPE)            # 週一 06:00 後盤前：週五虧損達上限仍熔斷
    set_sources((True, {"2026-12-18": MAX + 1}), ("ok", {"2026-12-18": 100.0}))
    st, ref = _both(now)
    assert ref["exceeded"] is True and st["exceeded"] is True
    assert st["blocking_day"] == ref["blocking_day"] == "2026-12-18"
    assert st["decision_source"]["2026-12-18"] == "meta"
    assert st["window_days"] == ref["window_days"]


def test_d04_calendar_uncertain_is_shown(env, monkeypatch):
    import health

    def boom(d):
        raise RuntimeError("休市表無法讀取")
    monkeypatch.setattr(rm, "_strict_holiday", boom)
    st = health.risk_daily_loss_status(datetime(2026, 12, 18, 19, 0, tzinfo=TPE))
    assert st["state"] == "calendar_uncertain" and st["unavailable"] is True and env[1] == []


def _client(monkeypatch):
    import members
    import app as app_module
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    return app_module


def test_d04_owner_only_visibility(monkeypatch, env):
    import uuid
    from test_admin_tools import _login
    set_sources, _ = env
    set_sources((True, {}), ("ok", {}))
    A = _client(monkeypatch)
    owner = A.app.test_client()
    _login(owner, "owner-default@example.test")
    body = owner.get("/api/diagnostics").get_json()
    assert body["risk_daily_loss"]["state"] in ("ok", "partial", "unavailable", "calendar_uncertain")
    member = A.app.test_client()
    _login(member, "member-" + uuid.uuid4().hex[:6] + "@example.com")
    assert member.get("/api/diagnostics").status_code in (401, 403)
    guest = A.app.test_client()
    for c in (member, guest):
        r = c.get("/api/freshness")
        txt = r.get_data(as_text=True)
        assert "risk_daily_loss" not in txt and "decision_source" not in txt
