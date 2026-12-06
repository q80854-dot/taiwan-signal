"""2026-12-06 W10b（TS-003，站主核准 OD-1206-01 (a)）：站主盤前／盤後報告的投遞。
設計：docs/unified/W10B_REPORT_DELIVERY_DESIGN.md v0.4（本機文件）。

第 1 步：嚴格閘門（資料庫錯誤不送、只撤自己的且只在未傳輸時撤、承接舊版 notice_log）、
報告段落的手動補送（可補 pending、傳輸前原子取得發送權）、站主頁「報告未完成段落」。
"""

import pytest

import delivery
import scheduled_jobs as sj
from state_store import store


@pytest.fixture(autouse=True)
def clean():
    delivery.ensure_table()
    store._ensure_gate()
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
        conn.execute("DELETE FROM notice_gate")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'report_tg:%'")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
        conn.execute("DELETE FROM notice_gate")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'report_tg:%'")


@pytest.fixture
def tg(monkeypatch):
    """Telegram 設定與傳輸替身；alerts 收集站主可見事件（_alert_once）。"""
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    env = {"sent": [], "alerts": [], "ok": True}
    monkeypatch.setattr(telegram_bot, "send_message",
                        lambda chat, t, *a, **k: env["sent"].append((chat, t)) or env["ok"])
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, level="error", ttl_sec=1800: env["alerts"].append(key) or True)
    return env


def _rep(date, src="rule", text="今日重點：大盤 <走高> & 量增"):
    return {"date": date, "narrative_source": src, "narrative": text}


# ───────── 第 1 步：嚴格閘門 ─────────
def test_gate_db_error_sends_nothing_and_alerts(monkeypatch, tg):
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: "error")
    assert sj._push_report_tg("premarket", _rep("2099-02-01")) is False
    assert tg["sent"] == [] and tg["alerts"] == ["report_gate_err:premarket:2099-02-01"]


def test_gate_real_db_error_is_fail_closed(monkeypatch):
    """claim_notice 在資料庫錯誤時放行；嚴格閘門不放行。"""
    class Boom:
        def __enter__(self):
            raise RuntimeError("db down")

        def __exit__(self, *a):
            return False
    with monkeypatch.context() as m:                      # 只在這段替換：fixture 收尾還要用資料庫
        m.setattr(store, "_conn", lambda: Boom())
        assert store.claim_gate("report_tg:x:2099-02-02:rule", 60, "h", "legacy", "v") == "error"
        assert store.gate_info("report_tg:x:2099-02-02:rule") == ("error", None)
        assert store.release_gate("report_tg:x:2099-02-02:rule", "h") is False
        assert store.claim_notice("whatever", 60) is True           # 對照：舊閘門放行


def test_legacy_push_records_path_version_transmit(tg):
    assert sj._push_report_tg("premarket", _rep("2099-02-03")) is True
    st, g = store.gate_info(sj._report_gate_key("premarket", "2099-02-03", "rule"))
    assert st == "ok" and g["path"] == "legacy" and g["transmit"] == "done" and len(g["version"]) == 12
    assert all(c == "123456789" for c, _ in tg["sent"])
    n = len(tg["sent"])
    assert sj._push_report_tg("premarket", _rep("2099-02-03")) is False and len(tg["sent"]) == n   # 同版本不重送


def test_legacy_push_failure_keeps_gate_and_alerts(tg):
    """舊路徑無法確定對方是否收到：不撤登記（避免重複），但寫一筆站主可見事件。"""
    tg["ok"] = False
    assert sj._push_report_tg("postmarket", _rep("2099-02-04")) is False
    assert tg["alerts"] == ["report_tg_fail:report_tg:postmarket:2099-02-04:rule"]
    st, g = store.gate_info(sj._report_gate_key("postmarket", "2099-02-04", "rule"))
    assert g["transmit"] == "done"


def test_gate_takes_over_old_claim_notice_rows(tg):
    """上線當天舊版已用 claim_notice 登記：新版視為「舊路徑已處理」，不重送。"""
    key = sj._report_gate_key("premarket", "2099-02-05", "rule")
    assert store.claim_notice(key, 2 * 86400) is True
    assert store.gate_info(key)[1]["path"] == "legacy"
    assert sj._push_report_tg("premarket", _rep("2099-02-05")) is False and tg["sent"] == []


def test_old_instance_is_blocked_by_new_gate(tg):
    """反方向：新版先取得閘門，舊版的 claim_notice 也拿不到（共用 notice_log 的同一個鍵）。"""
    assert sj._push_report_tg("premarket", _rep("2099-02-06")) is True
    assert store.claim_notice(sj._report_gate_key("premarket", "2099-02-06", "rule"), 2 * 86400) is False


def test_release_only_own_and_only_before_transmit():
    key = "report_tg:premarket:2099-02-07:rule"
    assert store.claim_gate(key, 60, "me", "legacy", "v1") == "ok"
    assert store.claim_gate(key, 60, "other", "legacy", "v1") == "taken"
    assert store.release_gate(key, "other") is False                       # 不是自己的不撤
    assert store.gate_set(key, "started", holder="other") is False         # 不是自己的不改
    assert store.gate_set(key, "started", holder="me") is True
    assert store.release_gate(key, "me") is False                          # 已開始傳輸就不撤
    assert store.gate_info(key)[0] == "ok"
    key2 = "report_tg:premarket:2099-02-07:ai"
    assert store.claim_gate(key2, 60, "me", "legacy", "v2") == "ok"
    assert store.release_gate(key2, "me") is True
    assert store.gate_info(key2) == ("missing", None)
    assert store.claim_gate(key2, 60, "x", "legacy", "v2") == "ok"         # 撤銷後別人可以再取得


def test_gate_set_failure_before_transmit_releases_and_sends_nothing(monkeypatch, tg):
    monkeypatch.setattr(store, "gate_set", lambda *a, **k: False)
    assert sj._push_report_tg("premarket", _rep("2099-02-08")) is False
    assert tg["sent"] == []
    assert store.gate_info(sj._report_gate_key("premarket", "2099-02-08", "rule")) == ("missing", None)


# ───────── 第 1 步：報告段落的手動補送與未完成清單 ─────────
OWNER = [{"recipient_key": "123456789", "roles": ["owner"]}]


def _seg_row(status, subject="rule:vabc:p2of3", occ="2099-02-09:premarket", kind="report_premarket"):
    delivery.plan(occ, kind, subject, "第二段", OWNER)
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status=? WHERE subject_key=?", (status, subject))
        return dict(conn.execute("SELECT id FROM notification_deliveries WHERE subject_key=?", (subject,)).fetchone())["id"]


def _status(rid):
    with store._conn() as conn:
        return dict(conn.execute("SELECT status FROM notification_deliveries WHERE id=?", (rid,)).fetchone())["status"]


def test_manual_resend_of_pending_report_segment():
    rid = _seg_row("pending")
    calls = []
    r = delivery.resend(rid, sender=lambda chat, t, pm: calls.append(t) or {"result": "accepted"})
    assert r == {"ok": True, "status": "accepted"} and calls == ["第二段"]
    assert _status(rid) == "pending"                    # 原列還原（對帳用），補送列 accepted
    assert delivery.report_incomplete() == []           # 有 accepted 的補送列＝這段已完成


def test_manual_resend_loses_to_inflight_auto_send():
    """6b：自動重試已在原列取得發送權（sending），手動補送拿不到，不傳輸。"""
    rid = _seg_row("sending")
    calls = []
    assert delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"}) == \
        {"ok": False, "error": "status_sending"}
    rid2 = _seg_row("retryable", subject="rule:vabc:p3of3")
    real = delivery.deliver

    def racing_deliver(*a, **k):                         # 補送期間另一方（自動重試）試圖搶同一段
        assert delivery._claim(("2099-02-09:premarket", "report_premarket", "rule:vabc:p3of3", "123456789")) is None
        return real(*a, **k)
    import unittest.mock as um
    with um.patch.object(delivery, "deliver", racing_deliver):
        assert delivery.resend(rid2, sender=lambda *a: calls.append(1) or {"result": "accepted"})["ok"]
    assert calls == [1]


def test_manual_resend_crash_after_transmit_leaves_unknown(monkeypatch):
    """6b 後半：傳輸後、寫回前中止——原列與補送列都停在 sending，sweep_stale 轉 unknown，之後都不自動重送。"""
    rid = _seg_row("retryable")

    def crash_finish(key, tok, res):
        raise RuntimeError("killed")
    monkeypatch.setattr(delivery, "_finish", crash_finish)
    with pytest.raises(RuntimeError):
        delivery.resend(rid, sender=lambda *a: {"result": "accepted"})
    import time
    delivery.sweep_stale(now_ts=time.time() + delivery.SENDING_STALE_SEC + 60)
    with store._conn() as conn:
        sts = sorted(dict(r)["status"] for r in conn.execute("SELECT status FROM notification_deliveries"))
    assert sts == ["unknown", "unknown"]


def test_signal_resend_policy_unchanged():
    """正式訊號的補發規則不變：pending 不能補發。"""
    delivery.plan("o", "signal", "2330.TW:buy", "x", OWNER)
    with store._conn() as conn:
        rid = dict(conn.execute("SELECT id FROM notification_deliveries").fetchone())["id"]
    assert delivery.resend(rid)["error"] == "status_pending"


def test_report_incomplete_lists_only_report_segments():
    _seg_row("unknown")
    _seg_row("retryable", subject="rule:vabc:p3of3")
    _seg_row("accepted", subject="rule:vabc:p1of3")
    delivery.plan("o", "signal", "2330.TW:buy", "x", OWNER)          # 訊號列不列入
    inc = delivery.report_incomplete()
    assert sorted(r["subject_key"] for r in inc) == ["rule:vabc:p2of3", "rule:vabc:p3of3"]
    assert all("body" not in r and r["recipient_key"] == "…6789" for r in inc)


def test_admin_route_exposes_report_incomplete():
    import app as app_module
    _seg_row("unknown")
    with app_module.app.test_request_context("/api/admin/deliveries"):
        j = app_module.api_admin_deliveries().get_json()
    assert [r["subject_key"] for r in j["report_incomplete"]] == ["rule:vabc:p2of3"]


def test_dashboard_shows_report_incomplete_with_resend():
    import os
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard",
                            "38-misc-fundamentals.js"), encoding="utf-8").read()
    seg = src[src.index("function dlReportIncomplete"):][:1500]
    assert "resendDelivery(" in seg and "report_incomplete" in src
