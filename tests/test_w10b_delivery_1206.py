"""2026-12-06 W10b（TS-003，站主核准 OD-1206-01 (a)）：站主盤前／盤後報告的投遞。
設計：docs/unified/W10B_REPORT_DELIVERY_DESIGN.md v0.4（本機文件）。

第 1 步：嚴格閘門（資料庫錯誤不送、只撤自己的且只在未傳輸時撤、承接舊版 notice_log）、
報告段落的手動補送（可補 pending、傳輸前原子取得發送權）、站主頁「報告未完成段落」。
第 2 步：逐段投遞帳本（REPORT_DELIVERY_LEDGER=1）——設計第 4 節驗收 1～9、6a～6d。
"""

import threading

import pytest

import delivery
import scheduled_jobs as sj
from state_store import store


@pytest.fixture(autouse=True)
def _no_recipient_gate(monkeypatch):
    """這個檔案測投遞帳本的機制（認領、重試、補送），收件人是測試自訂的；
    「只給站主」的收件人政策檢查另見 tests/test_privacy_planb_1206.py。"""
    import delivery as _d
    monkeypatch.setattr(_d, "allowed_recipient_keys", lambda: None)



@pytest.fixture(autouse=True)
def clean(monkeypatch):
    delivery.ensure_table()
    delivery.ensure_report_snapshots()
    store._ensure_gate()
    monkeypatch.setattr(sj._time, "sleep", lambda s: None)    # 資料庫錯誤的退避重試不真的等
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
        conn.execute("DELETE FROM notice_gate")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'report_tg:%'")
        conn.execute("DELETE FROM report_snapshots")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
        conn.execute("DELETE FROM notice_gate")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'report_tg:%'")
        conn.execute("DELETE FROM report_snapshots")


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
    # 第 4 輪複審 #2：提交結果不明＋跨期限的告警改走有時間上限的 _alert_owner_bounded（去重鍵相同）
    monkeypatch.setattr(sj, "_alert_owner_bounded", lambda key, msg, level="warning", ttl_sec=1800: env["alerts"].append(key) or True)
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


# ── 12/06 複審 #1：取得發送權＋標記 started 同一交易；資料庫短暫錯誤時有上限地退避重試 ──
def test_claim_and_started_are_one_transaction():
    key = "report_tg:premarket:2099-02-08:rule"

    def boom(conn):
        raise RuntimeError("db down mid-transaction")
    assert store.claim_gate(key, 60, "h", "legacy", "v", transmit="started", extra=boom) == "error"
    assert store.gate_info(key) == ("missing", None)               # 整個回滾：沒有半套登記
    assert store.claim_gate(key, 60, "h", "legacy", "v", transmit="started") == "ok"
    assert store.gate_info(key)[1]["transmit"] == "started"


def test_transient_db_error_is_retried_then_sent(monkeypatch, tg):
    real, seq, sleeps = store.claim_gate, ["error", "error"], []
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: seq.pop(0) if seq else real(*a, **k))
    monkeypatch.setattr(sj._time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: False)
    assert sj._push_report_tg("premarket", _rep("2099-02-10")) is True
    assert sleeps == [1, 2] and len(tg["sent"]) == 1 and tg["alerts"] == []
    assert store.gate_info(sj._report_gate_key("premarket", "2099-02-10", "rule"))[1]["transmit"] == "done"


def test_persistent_db_error_retries_bounded_then_degrades_with_alert(monkeypatch, tg):
    calls, sleeps = [], []
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: calls.append(1) or "error")
    monkeypatch.setattr(sj._time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: False)
    assert sj._push_report_tg("premarket", _rep("2099-02-11")) is False
    assert len(calls) == 1 + sj._REPORT_DB_RETRIES and sleeps == [1, 2, 4]
    assert tg["sent"] == [] and tg["alerts"] == ["report_gate_err:premarket:2099-02-11"]


def test_no_retry_after_deadline(monkeypatch, tg):
    calls = []
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: calls.append(1) or "error")
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: True)
    # 第 2 輪複審 #1：第一次嘗試前就查期限，已過期連發送權都不取
    assert sj._push_report_tg("premarket", _rep("2099-02-12")) is False and len(calls) == 0


# ── 12/06 複審 #2：部署交接期 ──
def test_handover_new_gate_never_fails_open(monkeypatch, tg):
    """資料庫錯誤時：舊版 claim_notice 放行（舊程式碼行為，新版無法阻止），新版一律不送——
    所以交接期不會出現「新舊兩邊都因資料庫錯誤放行」；資料庫正常時兩邊互斥（見 test_gate_takes_over_old_claim_notice_rows、
    test_old_instance_is_blocked_by_new_gate）。"""
    class Boom:
        def __enter__(self):
            raise RuntimeError("db down")

        def __exit__(self, *a):
            return False
    with monkeypatch.context() as m:
        m.setattr(store, "_conn", lambda: Boom())
        assert store.claim_notice("report_tg:premarket:2099-02-13:rule", 60) is True      # 舊版：放行
        assert sj._push_report_tg("premarket", _rep("2099-02-13")) is False               # 新版：不送
        m.setenv("REPORT_DELIVERY_LEDGER", "1")
        assert sj._push_report_tg("premarket", _rep("2099-02-13")) is False
    assert tg["sent"] == []


# ── 12/06 複審 #3：notice_gate 在啟動時建好，使用時不跑 DDL ──
def test_gate_table_created_at_startup_and_not_at_use(monkeypatch):
    import state_store
    fresh = state_store.StateStore()
    assert fresh._gate_ready is True
    with fresh._conn() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='notice_gate'").fetchone()
    seen = []
    real = fresh._conn

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, params=()):
            seen.append(sql)
            return self.inner.execute(sql, params)
    from contextlib import contextmanager

    @contextmanager
    def spy_conn():
        with real() as c:
            yield Spy(c)
    monkeypatch.setattr(fresh, "_conn", spy_conn)
    assert fresh.claim_gate("report_tg:premarket:2099-02-14:rule", 60, "h", "legacy", "v", transmit="started") == "ok"
    fresh.gate_info("report_tg:premarket:2099-02-14:rule")
    fresh.gate_set("report_tg:premarket:2099-02-14:rule", "done")
    assert seen and not any("CREATE" in q.upper() for q in seen)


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
    assert _status(rid) == "accepted"                   # 12/06 複審 #6：原列改成補送結果，自動重試搶不到
    with store._conn() as conn:
        assert dict(conn.execute("SELECT error FROM notification_deliveries WHERE id=?", (rid,)).fetchone())["error"] \
            == "superseded_by_resend:pending"
    assert delivery.report_incomplete() == []           # 有 accepted 的補送列＝這段已完成


def test_manual_resend_loses_to_inflight_auto_send():
    """6b：自動重試已在原列取得發送權（sending），手動補送拿不到，不傳輸。"""
    rid = _seg_row("sending")
    calls = []
    assert delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"}) == \
        {"ok": False, "error": "status_sending"}
    rid2 = _seg_row("retryable", subject="rule:vabc:p3of3")

    def racing_sender(*a):                               # 補送傳輸期間另一方（自動重試）試圖搶同一段
        assert delivery._claim(("2099-02-09:premarket", "report_premarket", "rule:vabc:p3of3", "123456789")) is None
        calls.append(1)
        return {"result": "accepted"}
    assert delivery.resend(rid2, sender=racing_sender)["ok"]
    assert calls == [1]


def test_manual_resend_crash_after_transmit_leaves_unknown(monkeypatch):
    """6b 後半：傳輸後、寫回前中止——原列與補送列都停在 sending，sweep_stale 轉 unknown，之後都不自動重送。"""
    rid = _seg_row("retryable")
    sent = []

    def transmit_then_killed(*a):                        # 已傳出，寫回前程序被砍
        sent.append(1)
        raise Crash()
    with pytest.raises(Crash):
        delivery.resend(rid, sender=transmit_then_killed)
    assert sent == [1]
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


# ═════════ 第 2 步：逐段投遞帳本（REPORT_DELIVERY_LEDGER=1）═════════
import time  # noqa: E402

D = "2099-03-02"
LONG = "\n".join(["第一段文字" * 500, "第二段文字" * 500, "第三段文字" * 500])   # 切成 3 則


RETRY4 = [{"result": "retryable", "error": "connect_failed"}] * 4      # deliver 同一次呼叫內最多試 4 次


class Crash(BaseException):
    """模擬程序在某一步被砍掉（不是一般例外，不會被 except Exception 接住）。"""


@pytest.fixture
def wire(monkeypatch, tg):
    """帳本路徑：最底層傳輸 delivery.send_once 的替身。script 依序取用；用完後回 default。"""
    monkeypatch.setenv("REPORT_DELIVERY_LEDGER", "1")
    monkeypatch.setattr(delivery.time, "sleep", lambda s: None)
    monkeypatch.setattr(sj, "_report_window", lambda kind, d: "open")
    monkeypatch.setattr(sj, "_tw_market_closed_today", lambda now=None: False)
    w = {"script": [], "sent": [], "acc": [], "default": {"result": "accepted", "message_id": "1"},
         "alerts": tg["alerts"], "legacy": tg["sent"]}

    def fake(chat, text, pm="HTML"):
        w["sent"].append((chat, text))
        res = w["script"].pop(0) if w["script"] else w["default"]
        res = res() if callable(res) else dict(res)
        if res["result"] == "accepted":
            w["acc"].append(text)
        return res
    monkeypatch.setattr(delivery, "send_once", fake)
    return w


def _segs(date=D, kind="premarket", src="rule"):
    rows = delivery.rows_for(f"{date}:{kind}", f"report_{kind}")
    return [(r["subject_key"], r["status"]) for r in rows if not r.get("resend_of") and r["subject_key"].startswith(src + ":")]


def _sts(date=D, kind="premarket"):
    return [s for _, s in _segs(date, kind)]


def _bodies(date=D, kind="premarket"):
    rows = delivery.rows_for(f"{date}:{kind}", f"report_{kind}")
    return [r["body"] for r in rows if not r.get("resend_of")]


def test_ledger_first_send_all_accepted(wire):
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True
    assert _sts() == ["accepted"] * 3 and wire["acc"] == _bodies()
    st, g = store.gate_info(sj._report_gate_key("premarket", D, "rule"))
    assert g["path"] == "ledger" and g["transmit"] == "done"
    subj = [s for s, _ in _segs()]
    assert subj == [f"rule:v{g['version']}:p{i}of3" for i in (1, 2, 3)]
    assert wire["legacy"] == []                                  # 不經舊路徑 send_message


def test_ts003_all_retryable_then_retry_job_sends_each_once(wire):
    """驗收 1（TS-003 反例）：全部段落確定沒送出，通道恢復後重試把每段都送出，每段 accepted 恰好一次。"""
    wire["default"] = {"result": "retryable", "error": "connect_failed"}
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _sts() == ["retryable", "pending", "pending"]         # 依序停在第 1 段，後面留在 pending
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False   # 再呼叫一次首發：發送權已被登記
    wire["default"] = {"result": "accepted"}
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert _sts() == ["accepted"] * 3
    assert wire["acc"] == _bodies() and len(set(wire["acc"])) == 3
    assert sj._report_retry_one("premarket", D, "rule") == "done" and len(wire["acc"]) == 3


def test_segment2_unknown_not_auto_resent_and_segment3_still_sent(wire):
    """驗收 2：第 2 段 unknown 之後任何排程都不自動重送；站主頁列出；第 3 段照送，事件註明可能缺漏。"""
    wire["script"] = [{"result": "accepted"}, {"result": "unknown", "error": "ReadTimeout"}]
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _sts() == ["accepted", "unknown", "accepted"]
    p2 = _segs()[1][0]
    assert f"report_seg:{D}:premarket:{p2}:unknown" in wire["alerts"]
    n = len(wire["sent"])
    assert sj._report_retry_one("premarket", D, "rule") == "done"
    assert len(wire["sent"]) == n
    assert [r["subject_key"] for r in delivery.report_incomplete()] == [p2]


def test_segment1_accepted_segment2_retryable_retry_sends_rest_in_order(wire):
    """驗收 3：重試只送第 2 段起，第 1 段不重複，順序正確。"""
    wire["script"] = [{"result": "accepted"}] + RETRY4
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _sts() == ["accepted", "retryable", "pending"]
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert [t for _, t in wire["sent"]] == _bodies()[1:]


def test_crash_after_gate_before_batch_retry_rebuilds_from_snapshot(wire, monkeypatch):
    """驗收 4-1：12/06 複審 #1 之後取得閘門與登記段落已是同一交易，這個中止點只會留下「整個沒發生」；
    這裡仍模擬閘門在、段落不在（例如舊資料）的狀態，確認重試從不可變快照補建並送出。"""
    real = store.claim_gate

    def gate_only_then_die(key, ttl, holder, path, version=None, transmit="not_started", extra=None):
        real(key, ttl, holder, path, version)
        raise Crash()
    monkeypatch.setattr(store, "claim_gate", gate_only_then_die)
    with pytest.raises(Crash):
        sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _segs() == [] and wire["sent"] == []
    monkeypatch.setattr(store, "claim_gate", real)
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert _sts() == ["accepted"] * 3 and len(wire["acc"]) == 3


def test_crash_after_batch_before_send_retry_sends_pending(wire, monkeypatch):
    """驗收 4-2：批次登記後、送出前中止（留下 pending）——重試接手。"""
    real = sj._report_ledger_process
    monkeypatch.setattr(sj, "_report_ledger_process", lambda *a, **k: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _sts() == ["pending"] * 3
    monkeypatch.setattr(sj, "_report_ledger_process", real)
    assert sj._report_retry_one("premarket", D, "rule") == "complete" and len(wire["acc"]) == 3


def _fake_build(monkeypatch, narrative):
    import reports
    monkeypatch.setattr(reports, "_collect_facts", lambda kind: {"missing": []})
    monkeypatch.setattr(reports, "_ai_narrative", lambda kind, facts: narrative.get("ai"))
    monkeypatch.setattr(reports, "_rule_narrative", lambda kind, facts: narrative.get("rule"))


def test_crash_after_save_before_gate_and_ai_overwrite_retry_sends_rule_original(wire, monkeypatch):
    """驗收 4-3＋6c：規則版已存檔、還沒取得發送權就中止，之後 AI 版覆寫了當日存檔——
    重試仍從不可變副本送出規則版原本的段落（不讀會被覆寫的 report_{kind}_{date}）。"""
    import reports
    # 固定在推播時窗內：原本依實際時鐘，台北 13:30（盤前推播期限）之後或排程時間之前跑就會失敗（12/06 發現）
    monkeypatch.setattr(sj, "_report_window", lambda kind, d: "open")
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: False)
    monkeypatch.setattr(sj, "_report_seconds_left", lambda kind, d=None: 3600.0)
    monkeypatch.setattr(sj, "_report_deadline_ts", lambda kind, d=None: __import__("time").time() + 3600)
    _fake_build(monkeypatch, {"rule": "規則版原文：加權指數持平"})
    rep = sj._build_report_for_push("premarket")                 # 存檔後「中止」：沒有推播
    day = rep["date"]
    _fake_build(monkeypatch, {"ai": "AI 版：外資回補"})
    assert sj._build_report_for_push("premarket")["narrative_source"] == "ai"
    assert reports.get_report("premarket", date=day)["narrative_source"] == "ai"
    assert sj._report_retry_one("premarket", day, "rule") == "rebuilt"
    assert len(wire["acc"]) == 1 and "規則版原文：加權指數持平" in wire["acc"][0]
    assert sj._report_retry_one("premarket", day, "rule") == "done" and len(wire["acc"]) == 1


def test_manual_rebuild_is_not_auto_pushed(wire, monkeypatch):
    """站主手動重建（不在 push_intent 內）不存副本，重試排程不會把它推播出去。"""
    import reports
    _fake_build(monkeypatch, {"rule": "手動重建"})
    day = reports.build_report("premarket")["date"]
    assert sj._report_retry_one("premarket", day, "rule") == "none" and wire["sent"] == []


def test_two_new_instances_each_segment_accepted_at_most_once(wire):
    """驗收 5（新對新）：首發送第 1 段的同時，另一台的首發與重試排程都進來。"""
    inner = []

    def first():
        inner.append(sj._push_report_tg("premarket", _rep(D, text=LONG)))
        inner.append(sj._report_retry_one("premarket", D, "rule"))
        return {"result": "accepted"}
    wire["script"] = [first]
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True
    assert inner == [False, "partial"]                           # 拿不到發送權；第 1 段正在送，重試停下
    assert wire["acc"] == _bodies() and len(wire["sent"]) == 3


def test_new_and_legacy_paths_are_mutually_exclusive(wire, monkeypatch):
    """驗收 5（新對舊）＋6d：共用同一個嚴格閘門；舊路徑登記的不被自動補建。"""
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True
    monkeypatch.delenv("REPORT_DELIVERY_LEDGER")
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False and wire["legacy"] == []
    D2 = "2099-03-03"
    assert sj._push_report_tg("premarket", _rep(D2, text=LONG)) is True and len(wire["legacy"]) == 3
    monkeypatch.setenv("REPORT_DELIVERY_LEDGER", "1")
    n = len(wire["sent"])
    assert sj._push_report_tg("premarket", _rep(D2, text=LONG)) is False
    assert sj._report_retry_one("premarket", D2, "rule") == "legacy" and len(wire["sent"]) == n
    assert _segs(D2) == []


def test_gate_db_error_neither_path_sends(wire, monkeypatch):
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: "error")
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    monkeypatch.delenv("REPORT_DELIVERY_LEDGER")
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert wire["sent"] == [] and wire["legacy"] == [] and _segs() == []


def test_batch_failure_sends_nothing_alerts_and_leaves_no_gate(wire, monkeypatch):
    """驗收 6-1：整批登記失敗（寫到一半）——一則都不送、發告警；閘門與段落同一交易回滾，不留半份清單。"""
    real = delivery.insert_items

    def half(conn, items):
        real(conn, items[:1])
        raise RuntimeError("db down")
    monkeypatch.setattr(delivery, "insert_items", half)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert wire["sent"] == [] and _segs() == []
    assert "report_gate_err:premarket:" + D in wire["alerts"]
    assert store.gate_info(sj._report_gate_key("premarket", D, "rule")) == ("missing", None)
    monkeypatch.setattr(delivery, "insert_items", real)               # 資料庫恢復：下一次照常送
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True and len(wire["acc"]) == 3


def test_claim_failure_midway_keeps_earlier_and_retries_rest(wire, monkeypatch):
    """驗收 6-2：中途某一段 _claim 失敗——前面已送的維持 accepted，這段和後面的留待重試。"""
    real, n = delivery._claim, {"i": 0}

    def flaky(key, tok=None):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("db down")
        return real(key, tok)
    monkeypatch.setattr(delivery, "_claim", flaky)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _sts() == ["accepted", "pending", "pending"]
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert wire["acc"] == _bodies()


def test_finish_failure_after_send_becomes_unknown_never_resent(wire, monkeypatch):
    """驗收 6-3：送出後寫回失敗——該段停在 sending，sweep_stale 轉 unknown，之後不自動重送。"""
    real, n = delivery._finish, {"i": 0}

    def flaky(key, tok, res):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("db down")
        return real(key, tok, res)
    monkeypatch.setattr(delivery, "_finish", flaky)
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _sts() == ["accepted", "sending", "pending"] and len(wire["sent"]) == 2
    assert sj._report_retry_one("premarket", D, "rule") == "partial" and len(wire["sent"]) == 2
    delivery.sweep_stale(now_ts=time.time() + delivery.SENDING_STALE_SEC + 60)
    assert sj._report_retry_one("premarket", D, "rule") == "final"
    assert _sts() == ["accepted", "unknown", "accepted"]
    assert [t for _, t in wire["sent"]].count(_bodies()[1]) == 1


def test_manual_resend_then_auto_retry_skips_that_segment(wire):
    """驗收 6a：手動補送第 2 段成功後，自動重試不再送第 2 段。"""
    wire["script"] = [{"result": "accepted"}] + RETRY4
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    rid = delivery.rows_for(f"{D}:premarket", "report_premarket")[1]["id"]
    assert delivery.resend(rid)["status"] == "accepted"
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert [t for _, t in wire["sent"]] == [_bodies()[2]]


def test_manual_resend_and_auto_retry_race_sends_once(wire):
    """驗收 6b：手動補送正在傳第 2 段時重試排程進來——停在第 2 段，Telegram 只收到一次。"""
    wire["script"] = [{"result": "accepted"}] + RETRY4
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    rid = delivery.rows_for(f"{D}:premarket", "report_premarket")[1]["id"]
    inner = []

    def during():
        inner.append(sj._report_retry_one("premarket", D, "rule"))
        return {"result": "accepted"}
    wire["script"] = [during]
    wire["sent"].clear()
    assert delivery.resend(rid)["status"] == "accepted"
    assert inner == ["partial"] and [t for _, t in wire["sent"]] == [_bodies()[1]]


def test_rejected_is_not_retried_and_raises_event(wire):
    """驗收 7：rejected（例如 chat not found）不重試，產生一筆站主可見事件；後面的段落照送。"""
    wire["script"] = [{"result": "rejected", "error": "http_400:chat not found"}]
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _sts() == ["rejected", "accepted", "accepted"]
    assert any(a.endswith(":rejected") for a in wire["alerts"])
    n = len(wire["sent"])
    sj._report_retry_one("premarket", D, "rule")
    assert len(wire["sent"]) == n


def test_report_goes_to_owner_only(wire, monkeypatch):
    """驗收 8：收件人只有站主本人，訊號收件人名單（頻道、訂閱者）不會收到報告。"""
    monkeypatch.setattr(delivery, "resolve_signal_recipients",
                        lambda: [{"recipient_key": "@public", "roles": ["free_channel"]},
                                 {"recipient_key": "555", "roles": ["paid"]}])
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True
    sj._report_retry_one("premarket", D, "rule")
    assert {c for c, _ in wire["sent"]} == {"123456789"}
    assert {r["recipient_key"] for r in delivery.rows_for(f"{D}:premarket", "report_premarket")} == {"123456789"}


def test_owner_page_signal_counts_exclude_reports(wire):
    """驗收 9：站主頁的訊號統計不受報告列影響；報告另列。"""
    import app as app_module
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    delivery.deliver("o", "signal", "2330.TW:buy", "x", OWNER, sender=lambda *a: {"result": "unknown"})
    with app_module.app.test_request_context("/api/admin/deliveries"):
        j = app_module.api_admin_deliveries().get_json()
    assert j["counts"] == {"unknown": 1} and [r["message_kind"] for r in j["rows"]] == ["signal"]
    assert j["reports"]["counts"] == {"accepted": 3} and len(j["reports"]["rows"]) == 3
    assert delivery.counts_by_status() == {"accepted": 3, "unknown": 1}        # 不帶參數仍是全部


def test_expired_is_event_not_send(wire, monkeypatch):
    """過了推播期限（沿用 _past_deadline）仍未送完：不再送，記成站主可見事件。"""
    wire["default"] = {"result": "retryable", "error": "connect_failed"}
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    wire["default"] = {"result": "accepted"}
    monkeypatch.setattr(sj, "_report_window", lambda kind, d: "expired")
    n = len(wire["sent"])
    assert sj._report_retry_one("premarket", D, "rule") == "expired" and len(wire["sent"]) == n
    assert f"report_expired:{sj._report_gate_key('premarket', D, 'rule')}" in wire["alerts"]
    assert store.gate_info(sj._report_gate_key("premarket", D, "rule"))[1]["transmit"] == "expired"


def test_window_uses_main_deadlines(monkeypatch):
    """與設計的差異（依現行 main）：盤前推播到 13:30、盤後到當日 24:00；排程時間（08:35／21:35）前不動作。"""
    from datetime import datetime as _dt

    def at(h, m):
        class F(_dt):
            @classmethod
            def now(cls, tz=None):
                v = _dt(2099, 3, 2, h, m)
                return tz.localize(v) if hasattr(tz, "localize") else v.replace(tzinfo=tz)
        monkeypatch.setattr(sj, "datetime", F)
    at(8, 30)
    assert sj._report_window("premarket", "2099-03-02") == "early"
    at(13, 0)
    assert sj._report_window("premarket", "2099-03-02") == "open"
    at(13, 31)
    assert sj._report_window("premarket", "2099-03-02") == "expired"
    assert sj._report_window("postmarket", "2099-03-02") == "early"
    at(23, 50)
    assert sj._report_window("postmarket", "2099-03-02") == "open"
    assert sj._report_window("postmarket", "2099-03-01") == "expired"


def test_orphan_version_rows_are_not_sent(wire):
    wire["default"] = {"result": "retryable", "error": "connect_failed"}
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    delivery.plan(f"{D}:premarket", "report_premarket", "rule:vdeadbeef0000:p1of1", "舊版本", OWNER)
    wire["default"] = {"result": "accepted"}
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert f"report_orphan:{D}:premarket:rule" in wire["alerts"]
    assert "舊版本" not in [t for _, t in wire["sent"]]


def test_retry_job_is_noop_when_flag_off(monkeypatch):
    monkeypatch.delenv("REPORT_DELIVERY_LEDGER", raising=False)
    called = []
    monkeypatch.setattr(delivery, "sweep_stale", lambda *a, **k: called.append(1))
    assert sj.job_report_delivery_retry() == {"skipped": "off"} and called == []


def test_retry_job_sweeps_first_and_only_sends_today(wire, monkeypatch):
    order = []
    monkeypatch.setattr(delivery, "sweep_stale", lambda *a, **k: order.append("sweep") or 0)
    monkeypatch.setattr(sj, "_report_retry_one", lambda kind, day, src, can_send=True, **k: order.append((day, kind, src, can_send)) or "x")
    out = sj.job_report_delivery_retry()
    assert order[0] == "sweep" and len(out) == 8
    today = sj.datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    assert all(c == (d == today) for d, _, _, c in order[1:])
    monkeypatch.setattr(sj, "_tw_market_closed_today", lambda now=None: True)    # 休市日不送
    order.clear()
    sj.job_report_delivery_retry()
    assert not any(c for _, _, _, c in order[1:])


def test_snapshot_is_immutable():
    assert delivery.save_snapshot("2099-03-09:premarket:rule:vabc", "first") is True
    assert delivery.save_snapshot("2099-03-09:premarket:rule:vabc", "second") is False
    assert delivery.get_snapshot("2099-03-09:premarket:rule:vabc") == "first"


def test_build_for_push_writes_copy_only_when_ledger_on(monkeypatch):
    _fake_build(monkeypatch, {"rule": "x"})
    monkeypatch.delenv("REPORT_DELIVERY_LEDGER", raising=False)
    import reports
    day = sj._build_report_for_push("postmarket")["date"]
    assert delivery.get_snapshot(reports.saved_copy_key("postmarket", day, "rule")) is None


# ── 12/06 複審 #4：report_snapshots 不在共用 ensure_table 裡 ──
def test_ensure_table_does_not_create_report_snapshots(monkeypatch):
    with store._conn() as conn:
        conn.execute("DROP TABLE IF EXISTS report_snapshots")
    monkeypatch.setattr(delivery, "_ready", False)
    monkeypatch.setattr(delivery, "_snap_ready", False)
    delivery.ensure_table()
    delivery.deliver("o", "signal", "2330.TW:buy", "x", OWNER, sender=lambda *a: {"result": "accepted"})
    with store._conn() as conn:
        assert not conn.execute("SELECT name FROM sqlite_master WHERE name='report_snapshots'").fetchone()
    delivery.ensure_report_snapshots()
    with store._conn() as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='report_snapshots'").fetchone()


# ── 12/06 複審 #5：報告路徑的 sweep_stale 只掃報告列 ──
def _stale(kind, subject):
    delivery.plan("2099-03-20:x", kind, subject, "t", OWNER)
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status='sending', updated_at='2000-01-01T00:00:00+00:00' "
                     "WHERE subject_key=?", (subject,))


def test_report_sweep_does_not_touch_signal_rows(wire):
    _stale("signal", "2330.TW:buy")
    _stale("report_premarket", "rule:vx:p1of1")
    sj.job_report_delivery_retry()
    assert delivery.counts_by_status(category="signal") == {"sending": 1}
    assert delivery.counts_by_status(category="report") == {"unknown": 1}
    delivery.deliver("2099-03-20:y", "report_premarket", "rule:vy:p1of1", "t", OWNER)   # 報告的 deliver 也只掃報告
    assert delivery.counts_by_status(category="signal") == {"sending": 1}
    delivery.deliver("o", "signal", "2317.TW:buy", "t", OWNER, sender=lambda *a: {"result": "accepted"})
    assert delivery.counts_by_status(category="signal") == {"unknown": 1, "accepted": 1}    # 訊號路徑維持全表掃描


# ── 12/06 複審 #6：手動補送與自動重試（拿著補送前的舊資料）不會把同一段送兩次 ──
def test_stale_read_retry_does_not_resend_segment_taken_by_manual_resend(wire):
    wire["script"] = list(RETRY4)
    sj._push_report_tg("premarket", _rep(D, text=LONG))           # 第 1 段 retryable，2、3 段 pending
    p2 = delivery.rows_for(f"{D}:premarket", "report_premarket")[1]["id"]

    def seg1_then_manual():                                       # 重試送第 1 段時，站主手動補送了第 2 段
        assert delivery.resend(p2)["status"] == "accepted"
        return {"result": "accepted"}
    wire["script"] = [seg1_then_manual]
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    texts = [t for _, t in wire["sent"]]
    assert texts.count(_bodies()[1]) == 1 and texts == _bodies()       # 每段剛好一次


# ── 12/06 複審 #7：報告的 SSL 錯誤歸為結果不明，不自動重送、只告警 ──
def test_report_ssl_error_is_unknown_not_retried(monkeypatch, tg):
    import requests
    monkeypatch.setenv("REPORT_DELIVERY_LEDGER", "1")
    monkeypatch.setattr(sj, "_report_window", lambda kind, d: "open")
    calls = []

    def ssl_post(*a, **k):                      # 不替換 send_once：走真正的分類
        calls.append(1)
        raise requests.exceptions.SSLError("tls reset after write")
    monkeypatch.setattr(requests, "post", ssl_post)
    assert delivery.send_once("1", "t")["result"] == "unknown"                       # P0 租約 Codex 第 5 輪：正式訊號也不重送
    assert delivery.send_once_report("1", "t") == {"result": "unknown", "error": "ssl:SSLError"}
    calls.clear()
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _sts() == ["unknown"] * 3 and len(calls) == 3                            # 每段只試一次，不在同一次呼叫內重試
    assert sum(a.endswith(":unknown") for a in tg["alerts"]) == 3
    assert sj._report_retry_one("premarket", D, "rule") == "done"                   # 每段都到最終狀態
    assert len(calls) == 3 and _sts() == ["unknown"] * 3                            # 之後也不自動重送


# ═════════ 第 2 輪複審（12/06 二審）═════════
def _clock(monkeypatch, left0):
    """假時鐘：距推播期限剩 left0 秒；_time.sleep 會讓時間前進（資料庫退避的等待也算進去）。"""
    t = [0.0]
    monkeypatch.setattr(sj, "_report_seconds_left", lambda kind, d=None: left0 - t[0])
    # time.sleep 是整個程序共用的：只有測試這條執行緒的等待才推進假時鐘，其他背景執行緒照常睡（12/27 平行跑時偶爾不過的原因）
    me, real = threading.get_ident(), sj._time.sleep
    monkeypatch.setattr(sj._time, "sleep", lambda s: t.__setitem__(0, t[0] + s) if threading.get_ident() == me else real(s))
    return t


# ── #1 截止時間：重試前、退避後、實際發送入口都查期限 ──
def test_half_second_left_and_first_db_error_sends_nothing(monkeypatch, tg):
    _clock(monkeypatch, 0.5)
    real, calls = store.claim_gate, []
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: calls.append(1) or ("error" if len(calls) == 1 else real(*a, **k)))
    assert sj._push_report_tg("premarket", _rep("2099-04-01")) is False
    assert calls == [1] and tg["sent"] == []                       # 退避 1 秒後已過期：不再取發送權、不送
    assert store.gate_info(sj._report_gate_key("premarket", "2099-04-01", "rule")) == ("missing", None)


def test_half_second_left_and_first_db_error_ledger_sends_nothing(wire, monkeypatch):
    _clock(monkeypatch, 0.5)
    real, calls = store.claim_gate, []
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: calls.append(1) or ("error" if len(calls) == 1 else real(*a, **k)))
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert calls == [1] and wire["sent"] == [] and wire["legacy"] == []


def test_expired_between_claim_and_telegram_is_not_sent(monkeypatch, tg):
    """取得閘門花的時間（資料庫慢）跨過期限：發送入口再查一次，不送、閘門標 expired、站主可見事件。"""
    t = _clock(monkeypatch, 0.5)
    real = store.claim_gate

    def slow_claim(*a, **k):
        t[0] += 1                                                 # 這次資料庫操作花了 1 秒
        return real(*a, **k)
    monkeypatch.setattr(store, "claim_gate", slow_claim)
    key = sj._report_gate_key("premarket", "2099-04-02", "rule")
    assert sj._push_report_tg("premarket", _rep("2099-04-02")) is False and tg["sent"] == []
    assert store.gate_info(key)[1]["transmit"] == "expired" and tg["alerts"] == [f"report_expired:{key}"]


def test_expired_between_claim_and_first_segment_ledger_not_sent(wire, monkeypatch):
    t = _clock(monkeypatch, 0.5)
    real = store.claim_gate

    def slow_claim(*a, **k):
        t[0] += 1
        return real(*a, **k)
    monkeypatch.setattr(store, "claim_gate", slow_claim)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert wire["sent"] == [] and _sts() == ["pending"] * 3       # 段落已登記但一段都沒送；過期由重試排程記成事件


# ── #2 Postgres 提交結果不明：同一個 holder 重試時冪等重取 ──
def test_commit_succeeded_but_raised_retry_reclaims_and_sends_once(monkeypatch, tg):
    real, calls = store.claim_gate, []

    def commit_then_raise(*a, **k):                               # 第一次：交易已提交，但用戶端收到例外（claim_gate 回 error）
        calls.append(1)
        st = real(*a, **k)
        return "error" if len(calls) == 1 else st
    monkeypatch.setattr(store, "claim_gate", commit_then_raise)
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: False)
    assert sj._push_report_tg("premarket", _rep("2099-04-03")) is True
    assert len(calls) == 2 and len(tg["sent"]) == 1 and tg["alerts"] == []
    assert store.gate_info(sj._report_gate_key("premarket", "2099-04-03", "rule"))[1]["transmit"] == "done"


def test_commit_succeeded_but_raised_ledger_sends_each_segment_once(wire, monkeypatch):
    real, calls = store.claim_gate, []

    def commit_then_raise(*a, **k):
        calls.append(1)
        st = real(*a, **k)
        return "error" if len(calls) == 1 else st
    monkeypatch.setattr(store, "claim_gate", commit_then_raise)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is True
    assert len(calls) == 2 and _sts() == ["accepted"] * 3 and wire["acc"] == _bodies() and len(wire["sent"]) == 3


def test_idempotent_reclaim_rules_and_rewrites_missing_segments():
    key = "report_tg:premarket:2099-04-04:rule"
    assert store.claim_gate(key, 60, "me", "ledger", "v1", transmit="started") == "ok"       # 段落沒寫進去（模擬）
    items = [{"occurrence_key": "2099-04-04:premarket", "message_kind": "report_premarket", "subject_key": "rule:vv1:p1of1",
              "recipient": {"recipient_key": "123456789", "roles": ["owner"]}, "body": "b"}]
    ins = lambda conn: delivery.insert_items(conn, items)          # noqa: E731
    assert store.claim_gate(key, 60, "other", "ledger", "v1", transmit="started", extra=ins) == "taken"
    assert delivery.rows_for("2099-04-04:premarket", "report_premarket") == []
    assert store.claim_gate(key, 60, "me", "ledger", "v1", transmit="started", extra=ins) == "ok"   # 自己的：補寫段落
    assert [r["status"] for r in delivery.rows_for("2099-04-04:premarket", "report_premarket")] == ["pending"]
    assert store.claim_gate(key, 60, "me", "ledger", "v1", transmit="started", extra=ins) == "ok"   # 再一次也不重複
    assert len(delivery.rows_for("2099-04-04:premarket", "report_premarket")) == 1
    assert store.claim_gate(key, 60, "me", "ledger", "v2", transmit="started") == "taken"           # 版本不同不算
    store.gate_set(key, "done", holder="me")
    assert store.claim_gate(key, 60, "me", "ledger", "v1", transmit="started") == "taken"           # 已 done 不重取
    k2 = "report_tg:premarket:2099-04-04:ai"
    assert store.claim_notice(k2, 60) is True                                                        # 舊版登記（沒有 gate 列）
    assert store.claim_gate(k2, 60, "me", "legacy", "v1", transmit="started") == "taken"


# ── #3 帳本重試整輪時間預算；429 的等待計入預算 ──
def test_budget_exhausted_leaves_rest_for_next_round(wire, monkeypatch):
    wire["script"] = list(RETRY4)
    sj._push_report_tg("premarket", _rep(D, text=LONG))             # 第 1 段 retryable，2、3 段 pending
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule", budget_until=time.time() - 1) == "budget"
    assert wire["sent"] == []
    real_time, off = time.time, [0.0]
    monkeypatch.setattr(sj._time, "time", lambda: real_time() + off[0])

    def seg1_slow():
        off[0] += 400                                               # 第 1 段花掉整輪預算
        return {"result": "accepted"}
    wire["script"] = [seg1_slow]
    res = sj._report_ledger_process("premarket", D, "rule", store.gate_info(sj._report_gate_key("premarket", D, "rule"))[1]["version"],
                                    budget_until=real_time() + sj._REPORT_RUN_BUDGET_SEC)
    assert res["reason"] == "budget" and res["stopped_at"] == 2 and len(wire["sent"]) == 1
    assert _sts() == ["accepted", "pending", "pending"]
    monkeypatch.setattr(sj._time, "time", real_time)
    assert sj._report_retry_one("premarket", D, "rule") == "complete"      # 下一輪送完
    assert [t for _, t in wire["sent"]] == _bodies()


def test_429_wait_counts_against_budget(wire, monkeypatch):
    sleeps = []
    # delivery.time 就是全域 time 模組：別的測試留下的背景執行緒（例如期交所抓取重試 sleep 2、4 秒）也會被記進來，
    # 只記本測試執行緒的等待，背景執行緒的 sleep 直接略過（CI 偶發 [2, 4, ..., 30]）。
    _me = threading.get_ident()
    monkeypatch.setattr(delivery.time, "sleep", lambda s: sleeps.append(s) if threading.get_ident() == _me else None)
    wire["script"] = [{"result": "retryable", "retry_after": 30, "error": "429"}]
    sj._push_report_tg("premarket", _rep(D, text=LONG))             # 首發：預算 300 秒，等 30 秒可以
    assert sleeps == [30] and _sts() == ["accepted"] * 3
    with store._conn() as conn:
        conn.execute("DELETE FROM notification_deliveries")
        conn.execute("DELETE FROM notice_gate")
        conn.execute("DELETE FROM notice_log WHERE k LIKE 'report_tg:%'")
    wire["script"] = list(RETRY4)
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    wire["sent"].clear()
    sleeps.clear()
    wire["script"] = [{"result": "retryable", "retry_after": 30, "error": "429"}]
    ver = store.gate_info(sj._report_gate_key("premarket", D, "rule"))[1]["version"]
    res = sj._report_ledger_process("premarket", D, "rule", ver, budget_until=time.time() + 10)
    assert sleeps == [] and len(wire["sent"]) == 1 and res["stopped_at"] == 1     # 等 30 秒會超過預算：不等，留到下一輪
    assert _sts() == ["retryable", "pending", "pending"]


def test_deliver_without_deadline_keeps_signal_behaviour(monkeypatch):
    sleeps, seq = [], [{"result": "retryable", "retry_after": 30, "error": "429"}, {"result": "accepted"}]
    # delivery.time 就是全域 time 模組：別的測試留下的背景執行緒（例如期交所抓取重試 sleep 2、4 秒）也會被記進來，
    # 只記本測試執行緒的等待，背景執行緒的 sleep 直接略過（CI 偶發 [2, 4, ..., 30]）。
    _me = threading.get_ident()
    monkeypatch.setattr(delivery.time, "sleep", lambda s: sleeps.append(s) if threading.get_ident() == _me else None)
    out = delivery.deliver("o", "signal", "2330.TW:buy", "x", OWNER, sender=lambda *a: seq.pop(0))
    assert sleeps == [30] and out["by_recipient"]["123456789"] == "accepted"


# ── #4 補送：已有 accepted 補送子列就拒絕；子列結果＋原列更新同一交易 ──
def _child(parent_id, status, n=1):
    with store._conn() as conn:
        p = dict(conn.execute("SELECT * FROM notification_deliveries WHERE id=?", (parent_id,)).fetchone())
    delivery.plan(p["occurrence_key"], p["message_kind"], f"{p['subject_key']}#resend{n}", "第二段", OWNER, resend_of=parent_id)
    with store._conn() as conn:
        conn.execute("UPDATE notification_deliveries SET status=? WHERE resend_of=?", (status, parent_id))


def test_resend_refused_when_accepted_child_exists_old_data():
    """修正前留下的舊資料：原列仍是 unknown，但已有 accepted 的補送子列 → 不再補送。"""
    rid = _seg_row("unknown")
    _child(rid, "accepted")
    calls = []
    assert delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"}) == \
        {"ok": False, "error": "already_resent_accepted"}
    assert calls == [] and _status(rid) == "unknown"


def test_resend_allowed_when_only_failed_children_exist():
    rid = _seg_row("unknown")
    _child(rid, "rejected")
    calls = []
    assert delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"}) == {"ok": True, "status": "accepted"}
    assert calls == [1] and _status(rid) == "accepted"
    assert delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"})["ok"] is False
    assert calls == [1]


def _failing_conn(monkeypatch, needle):
    """store._conn 的替身：SQL 含 needle 時丟例外（交易回滾）。"""
    from contextlib import contextmanager
    real = store._conn

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, params=()):
            if needle in sql:
                raise RuntimeError("db down mid-transaction")
            return self.inner.execute(sql, params)

    @contextmanager
    def spy_conn():
        with real() as c:
            yield Spy(c)
    monkeypatch.setattr(store, "_conn", spy_conn)


def test_resend_writeback_is_one_transaction(monkeypatch):
    """寫回時原列更新失敗：子列的結果也一起回滾，兩列都留在 sending（之後 sweep 成 unknown，不自動重送）。"""
    rid = _seg_row("retryable")
    with monkeypatch.context() as m:
        _failing_conn(m, "WHERE id=? AND attempt_token=?")
        with pytest.raises(RuntimeError):
            delivery.resend(rid, sender=lambda *a: {"result": "accepted"})
    with store._conn() as conn:
        assert sorted(dict(r)["status"] for r in conn.execute("SELECT status FROM notification_deliveries")) == ["sending", "sending"]


def test_resend_claim_and_child_insert_are_one_transaction(monkeypatch):
    rid = _seg_row("unknown")
    calls = []
    with monkeypatch.context() as m:
        _failing_conn(m, "INSERT INTO notification_deliveries")
        with pytest.raises(RuntimeError):
            delivery.resend(rid, sender=lambda *a: calls.append(1) or {"result": "accepted"})
    assert calls == [] and _status(rid) == "unknown"                  # 原列沒有卡在 sending
    with store._conn() as conn:
        assert dict(conn.execute("SELECT COUNT(*) AS n FROM notification_deliveries").fetchone())["n"] == 1


# ── #5 舊表缺 resend_of：補欄位失敗不標記完成；管理查詢降級不 503 ──
def test_ensure_table_column_failure_keeps_not_ready(monkeypatch):
    monkeypatch.setattr(delivery, "_ready", False)
    with monkeypatch.context() as m:
        _failing_conn(m, "PRAGMA table_info")
        delivery.ensure_table()
        assert delivery._ready is False
    delivery.ensure_table()
    assert delivery._ready is True


def test_admin_deliveries_ok_when_table_lacks_resend_of(monkeypatch):
    import app as app_module
    delivery.plan("o", "signal", "2330.TW:buy", "x", OWNER)
    with store._conn() as conn:
        conn.execute("ALTER TABLE notification_deliveries RENAME TO nd_w10b_bak")
        conn.execute("""CREATE TABLE notification_deliveries (id INTEGER PRIMARY KEY AUTOINCREMENT,
            occurrence_key TEXT NOT NULL, message_kind TEXT NOT NULL, subject_key TEXT NOT NULL,
            recipient_key TEXT NOT NULL, roles TEXT, status TEXT NOT NULL, attempt_token TEXT,
            attempts INTEGER DEFAULT 0, message_id TEXT, error TEXT, text_hash TEXT, ref TEXT, body TEXT,
            created_at TEXT, updated_at TEXT)""")
        conn.execute("INSERT INTO notification_deliveries (occurrence_key, message_kind, subject_key, recipient_key, status) "
                     "VALUES ('o','signal','2330.TW:buy','123456789','unknown'), "
                     "('2099-04-09:premarket','report_premarket','rule:vx:p1of1','123456789','unknown')")
    try:
        monkeypatch.setattr(delivery, "_ready", True)                 # 模擬補欄位失敗後程序以為表已就緒的舊版本行為
        with app_module.app.test_request_context("/api/admin/deliveries"):
            resp = app_module.api_admin_deliveries()
        assert not isinstance(resp, tuple)                            # 沒有 503
        j = resp.get_json()
        assert j["counts"] == {"unknown": 1} and [r["message_kind"] for r in j["rows"]] == ["signal"]
        assert [r["subject_key"] for r in j["report_incomplete"]] == ["rule:vx:p1of1"]
        monkeypatch.setattr(delivery, "report_incomplete", lambda *a, **k: 1 / 0)    # 報告區塊整個失敗也只降級
        with app_module.app.test_request_context("/api/admin/deliveries"):
            j = app_module.api_admin_deliveries().get_json()
        assert j["counts"] == {"unknown": 1} and j["report_incomplete"] == [] and j["report_incomplete_unavailable"]
    finally:
        with store._conn() as conn:
            conn.execute("DROP TABLE notification_deliveries")
            conn.execute("ALTER TABLE nd_w10b_bak RENAME TO notification_deliveries")


# ── #6 SSL：憑證驗證失敗（握手階段）＝確定沒送出 → retryable；其他 SSL 中斷 → 報告 unknown ──
def _ssl_exc(inner):
    import requests
    from urllib3.exceptions import MaxRetryError, SSLError as U3SSLError
    u = U3SSLError(inner)
    u.__cause__ = inner
    m = MaxRetryError(None, "https://api.telegram.org/x", u)
    return requests.exceptions.SSLError(m)


def test_ssl_cert_verify_failure_is_retryable_for_reports(monkeypatch):
    import ssl
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)

    def post(*a, **k):
        raise _ssl_exc(ssl.SSLCertVerificationError(1, "certificate verify failed"))
    monkeypatch.setattr(requests, "post", post)
    assert delivery.send_once("1", "t") == {"result": "retryable", "error": "ssl_cert:SSLCertVerificationError"}
    assert delivery.send_once_report("1", "t") == {"result": "retryable", "error": "ssl_cert:SSLCertVerificationError"}


def test_ssl_other_failure_is_unknown_for_reports_with_type_kept(monkeypatch):
    import ssl
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)

    def post(*a, **k):
        raise _ssl_exc(ssl.SSLEOFError(8, "EOF occurred in violation of protocol"))
    monkeypatch.setattr(requests, "post", post)
    # P0 租約 Codex 第 5 輪 HIGH：可能已送出（讀回應時 TLS 中斷），正式訊號也記 unknown、不自動重送
    assert delivery.send_once("1", "t") == {"result": "unknown", "error": "ssl:SSLEOFError"}
    assert delivery.send_once_report("1", "t") == {"result": "unknown", "error": "ssl:SSLEOFError"}


# ═════════ 第 3 輪複審（12/06 三審）═════════
class _FakeTime:
    """只替換單一模組的 time（不動全域 time 模組）：sleep 讓假時鐘前進。"""
    def __init__(self, t=0.0):
        self.t, self.slept = t, []

    def time(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


# ── #1 旗標關閉：每一段、每次實際 HTTP 嘗試前都守期限 ──
def test_legacy_deadline_checked_before_every_segment(monkeypatch, tg):
    import telegram_bot
    t = _clock(monkeypatch, 1.5)
    deadlines = []

    def slow_send(chat, text, *a, **k):                 # 每段花 1 秒
        deadlines.append(k.get("deadline_ts"))
        tg["sent"].append((chat, text))
        t[0] += 1
        return True
    monkeypatch.setattr(telegram_bot, "send_message", slow_send)
    key = sj._report_gate_key("premarket", "2099-05-01", "rule")
    assert sj._push_report_tg("premarket", _rep("2099-05-01", text=LONG)) is False
    assert len(tg["sent"]) == 2 and all(d is not None for d in deadlines)      # 第 3 段時已過期：不送
    assert tg["alerts"] == [f"report_tg_cut:{key}"]
    assert store.gate_info(key)[1]["transmit"] == "done"


def test_send_message_deadline_after_dedupe_and_each_attempt(monkeypatch):
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    ft = _FakeTime(100.0)
    monkeypatch.setattr(telegram_bot, "time", ft)
    posts = []

    class R:
        def __init__(self, code, body=None):
            self.status_code, self._b, self.text = code, body or {}, ""

        def json(self):
            return self._b
    seq = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posts.append(ft.t) or seq.pop(0))
    # ① 去重查詢之後就已過期：一次 HTTP 都不打，並撤回去重登記（之後可再送）
    assert telegram_bot.send_message("c1", "w10b-dl-1", deadline_ts=99.0) is False and posts == []
    assert store.claim_notice("tg:c1:" + __import__("hashlib").sha1("w10b-dl-1".encode()).hexdigest(), 600) is True
    # ② 5xx 退避 1 秒後醒來已過期：不再打第二次
    seq[:] = [R(502)]
    assert telegram_bot.send_message("c1", "w10b-dl-2", deadline_ts=100.5) is False
    assert posts == [100.0] and ft.slept == []                 # 等 1 秒會超過期限：不等
    posts.clear()
    seq[:] = [R(502), R(200)]
    assert telegram_bot.send_message("c1", "w10b-dl-3", deadline_ts=102.0) is True     # 期限內照常重試
    assert posts == [100.0, 101.0]
    # ③ 429 要等 30 秒但期限只剩 5 秒：不等、不再打
    posts.clear()
    seq[:] = [R(429, {"parameters": {"retry_after": 30}})]
    assert telegram_bot.send_message("c1", "w10b-dl-4", deadline_ts=ft.t + 5) is False and len(posts) == 1


def test_send_message_without_deadline_is_unchanged(monkeypatch):
    """正式訊號等呼叫不帶 deadline_ts：傳輸層呼叫方式與重試完全照舊。"""
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    got = []
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda chat, text, pm, mr: got.append((chat, text, pm, mr)) or True)
    assert telegram_bot.send_message("c2", "w10b-nodl") is True and got == [("c2", "w10b-nodl", "HTML", 3)]


def test_ledger_deliver_rechecks_deadline_after_claim(monkeypatch):
    ft = _FakeTime(0.0)
    monkeypatch.setattr(delivery, "time", ft)
    real_claim, calls = delivery._claim, []

    def slow_claim(key, tok=None):                        # 搶發送權（資料庫）花了 2 秒
        ft.t += 2
        return real_claim(key, tok)
    monkeypatch.setattr(delivery, "_claim", slow_claim)
    out = delivery.deliver("2099-05-02:premarket", "report_premarket", "rule:vx:p1of1", "t", OWNER,
                           sender=lambda *a: calls.append(ft.t) or {"result": "accepted"}, deadline_ts=1.0)
    assert calls == [] and out["by_recipient"]["123456789"] == "retryable"
    r = delivery.rows_for("2099-05-02:premarket", "report_premarket")[0]
    assert r["error"] == "deadline_before_send" and r["attempts"] == 0


def test_ledger_deliver_rechecks_deadline_after_backoff(monkeypatch):
    ft = _FakeTime(0.0)
    monkeypatch.setattr(delivery, "time", ft)
    ft.sleep = lambda s: ft.slept.append(s) or setattr(ft, "t", ft.t + 2)      # 退避醒來時已過期
    calls = []
    out = delivery.deliver("2099-05-03:premarket", "report_premarket", "rule:vx:p1of1", "t", OWNER,
                           sender=lambda *a: calls.append(ft.t) or {"result": "retryable", "retry_after": 1, "error": "429"},
                           deadline_ts=1.5)
    assert calls == [0.0] and ft.slept == [1] and out["by_recipient"]["123456789"] == "retryable"


# ── #2 提交結果不明＋跨期限：查回自己的閘門、標 expired、告警 ──
def _commit_then_error(monkeypatch, t, advance=0):
    real, calls = store.claim_gate, []

    def f(*a, **k):
        calls.append(1)
        st = real(*a, **k)
        return "error" if len(calls) == 1 else st
    monkeypatch.setattr(store, "claim_gate", f)
    return calls


def test_commit_unclear_then_deadline_marks_own_gate_expired_and_alerts(monkeypatch, tg):
    t = _clock(monkeypatch, 0.5)
    calls = _commit_then_error(monkeypatch, t)
    key = sj._report_gate_key("premarket", "2099-05-04", "rule")
    assert sj._push_report_tg("premarket", _rep("2099-05-04")) is False
    assert calls == [1] and tg["sent"] == []
    assert store.gate_info(key)[1]["transmit"] == "expired"
    assert tg["alerts"] == [f"report_unclear_expired:{key}"]


def test_commit_unclear_then_deadline_ledger(wire, monkeypatch):
    _clock(monkeypatch, 0.5)
    _commit_then_error(monkeypatch, None)
    key = sj._report_gate_key("premarket", D, "rule")
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert wire["sent"] == [] and store.gate_info(key)[1]["transmit"] == "expired"
    assert f"report_unclear_expired:{key}" in wire["alerts"]
    assert sj._report_retry_one("premarket", D, "rule") == "expired" and wire["sent"] == []    # 重試排程也不送


def test_error_then_deadline_db_still_down_still_alerts(monkeypatch, tg):
    _clock(monkeypatch, 0.5)
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: "error")
    monkeypatch.setattr(store, "gate_info", lambda key: ("error", None))
    assert sj._push_report_tg("premarket", _rep("2099-05-05")) is False and tg["sent"] == []
    assert tg["alerts"] == [f"report_unclear_expired:{sj._report_gate_key('premarket', '2099-05-05', 'rule')}"]


def test_error_then_deadline_other_holder_no_alert(monkeypatch, tg):
    _clock(monkeypatch, 0.5)
    key = sj._report_gate_key("premarket", "2099-05-06", "rule")
    assert store.claim_gate(key, 60, "someone-else", "legacy", "v", transmit="started") == "ok"
    monkeypatch.setattr(store, "claim_gate", lambda *a, **k: "error")
    assert sj._push_report_tg("premarket", _rep("2099-05-06")) is False
    assert tg["alerts"] == [] and store.gate_info(key)[1]["transmit"] == "started"     # 不動別人的閘門


# ── #3 _report_expired_after_claim 只改自己的閘門 ──
def test_expired_after_claim_only_touches_own_gate(tg):
    key = "report_tg:premarket:2099-05-07:rule"
    assert store.claim_gate(key, 60, "other", "legacy", "v", transmit="started") == "ok"
    sj._report_expired_after_claim("premarket", "2099-05-07", "rule", key, "me")
    assert store.gate_info(key)[1]["transmit"] == "started" and tg["alerts"] == []
    sj._report_expired_after_claim("premarket", "2099-05-07", "rule", key, "other")
    assert store.gate_info(key)[1]["transmit"] == "expired" and tg["alerts"] == [f"report_expired:{key}"]


# ── #4 管理頁顯示報告區塊的讀取失敗 ──
def test_dashboard_shows_report_read_errors():
    import os
    import re
    import shutil
    import subprocess
    import json as _json
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "templates", "dashboard", "38-misc-fundamentals.js"), encoding="utf-8").read()
    built = open(os.path.join(root, "templates", "dashboard.html"), encoding="utf-8").read()
    fn = src[src.index("function dlReportIncomplete"):src.index("async function resendDelivery")]
    assert fn in built                                                   # 已重建 dashboard.html
    assert "dlReportIncomplete(d.report_incomplete||[],(d.reports||{}).counts||{},d)" in src
    node = shutil.which("node")
    if not node:
        assert "報告投遞紀錄讀取失敗" in fn and "報告未完成段落讀取失敗" in fn
        return
    core = open(os.path.join(root, "templates", "dashboard", "30-core.js"), encoding="utf-8").read()
    js = ("const reBtn='';" + re.search(r"const escH=.*?;\n", core).group(0) + re.search(r"const DL_ZH=.*?;\n", src).group(0) + fn +
          "console.log(JSON.stringify([dlReportIncomplete([], {}, {reports:{counts:{},rows:[],error:'報告投遞紀錄暫時無法讀取'},"
          "report_incomplete:[],report_incomplete_unavailable:'報告未完成段落暫時無法讀取'}), dlReportIncomplete([], {}, {})]));")
    out = _json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert "報告投遞紀錄讀取失敗：報告投遞紀錄暫時無法讀取" in out[0] and "報告未完成段落讀取失敗：報告未完成段落暫時無法讀取" in out[0]
    assert out[1] == ""


# ═════════ 第 4 輪複審（12/06 四審）═════════
class _TickClock:
    """每讀一次鐘時間前進 step 秒（模擬兩次讀鐘之間的暫停）；以 0.1 秒為單位存整數，避免浮點誤差。"""
    def __init__(self, start_tenths, step_tenths=1):
        self.n, self.step, self.slept = start_tenths, step_tenths, []

    def peek(self):
        return self.n / 10

    def time(self):
        self.n += self.step
        return self.n / 10

    def sleep(self, s):
        self.slept.append(s)


class _Resp:
    def __init__(self, code, body=None):
        self.status_code, self._b, self.text = code, body or {}, ""

    def json(self):
        return self._b


# ── #1 期限是由報告日期＋場次算出的固定 epoch ──
def test_report_deadline_ts_is_fixed_epoch_from_date():
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    tw = _tz(_td(hours=8))
    assert sj._report_deadline_ts("premarket", "2099-03-02") == _dt(2099, 3, 2, 13, 30, tzinfo=tw).timestamp()
    assert sj._report_deadline_ts("postmarket", "2099-03-02") == _dt(2099, 3, 3, 0, 0, tzinfo=tw).timestamp()


def test_legacy_http_never_called_after_deadline_with_ticking_clock(monkeypatch):
    """Codex 四審重現：截止 100.0，舊寫法（剩餘秒數＋稍後讀的時鐘）換算出 100.1，HTTP 在 100.0（已截止）仍被呼叫。"""
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, level="error", ttl_sec=1800: alerts.append(key) or True)
    monkeypatch.setattr(sj, "_alert_owner_bounded", lambda key, msg, level="warning", ttl_sec=1800: alerts.append(key) or True)
    monkeypatch.setattr(store, "claim_notice", lambda *a, **k: True)      # 訊息去重不受前次執行殘留影響
    monkeypatch.setattr(store, "release_notice", lambda *a, **k: None)
    # 每讀一次鐘 +0.1；取得發送權前讀兩次（入口查期限、資料庫嘗試的等待上限），每段送出前讀一次，傳輸層 HTTP 前讀一次
    clk = _TickClock(995)                                         # 99.5
    monkeypatch.setattr(sj, "_time", clk)
    monkeypatch.setattr(telegram_bot, "time", clk)
    monkeypatch.setattr(sj, "_report_seconds_left", lambda kind, d=None: 100.0 - clk.time())
    monkeypatch.setattr(sj, "_report_deadline_ts", lambda kind, d=None: 100.0, raising=False)
    posts = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posts.append(clk.peek()) or _Resp(200))
    sj._push_report_tg("premarket", _rep("2099-06-01"))
    assert posts and all(p < 100.0 for p in posts)                # 截止（100.0）後不打 HTTP；舊寫法在 100.0 仍打
    # 第二次：再晚 0.1 秒開始——傳輸層讀到的時間已達 100.0，一次 HTTP 都不打，閘門標 expired
    posts.clear()
    clk.n = 996
    key = sj._report_gate_key("premarket", "2099-06-02", "rule")
    sj._push_report_tg("premarket", _rep("2099-06-02"))
    assert posts == [] and store.gate_info(key)[1]["transmit"] == "expired" and alerts == [f"report_expired:{key}"]


def test_ledger_passes_fixed_deadline_epoch_to_deliver(wire, monkeypatch):
    wire["script"] = list(RETRY4)
    sj._push_report_tg("premarket", _rep(D, text=LONG))             # 第 1 段 retryable，留待重試
    got, real = [], delivery.deliver
    monkeypatch.setattr(delivery, "deliver", lambda *a, **k: got.append(k.get("deadline_ts")) or real(*a, **k))
    jump = [0.0]
    real_time = __import__("time").time
    monkeypatch.setattr(sj._time, "time", lambda: real_time() + jump[0])
    jump[0] = 3600.0                                                # 讀鐘之間跳了一小時：期限不跟著移
    ver = store.gate_info(sj._report_gate_key("premarket", D, "rule"))[1]["version"]
    sj._report_ledger_process("premarket", D, "rule", ver)
    assert got and all(g == sj._report_deadline_ts("premarket", D) for g in got)


# ── #2 提交結果不明＋跨期限：資料庫卡住時告警仍送到站主 Telegram ──
def test_unclear_expired_alert_reaches_telegram_when_db_hangs(monkeypatch):
    import threading
    import time as _t
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    monkeypatch.setattr(sj, "_OWNER_ALERT_DB_SEC", 0.2)
    release = threading.Event()

    def hang(*a, **k):                                              # 查詢掛住（不是立即報錯）
        release.wait(30)
        raise RuntimeError("db hung")
    for name in ("gate_info", "gate_set", "claim_notice", "release_notice", "add_event", "get_subscribers", "get_meta"):
        monkeypatch.setattr(store, name, hang)
    posts = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posts.append((_t.monotonic(), k["json"])) or _Resp(200))
    t0 = _t.monotonic()
    try:
        sj._report_unclear_expired("premarket", "2099-06-02", "rule", "report_tg:premarket:2099-06-02:rule", "me")
        took = _t.monotonic() - t0
    finally:
        release.set()
    assert len(posts) == 1 and posts[0][1]["chat_id"] == "123456789"      # 直接送設定的站主 chat，不查訂閱名單
    assert "已存檔" in posts[0][1]["text"] and "無法確認登記狀態" in posts[0][1]["text"]
    assert posts[0][0] - t0 < 2.0 and took < 3.0                           # 每個資料庫步驟只等 0.2 秒


def test_alert_owner_bounded_returns_real_delivery_result(monkeypatch):
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    for v in ("BACKUP_SMTP_USER", "BACKUP_SMTP_PASS", "BACKUP_EMAIL_TO"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda *a, **k: False)
    assert sj._alert_owner_bounded("w10b4-fail", "x", "warning", 60) is False      # 兩種格式都送不出去、沒有 Email
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda *a, **k: True)
    assert sj._alert_owner_bounded("w10b4-ok", "y", "warning", 60) is True
    assert sj._alert_owner_bounded("w10b4-ok", "y", "warning", 60) is False        # 去重：ttl 內不再送


def test_notify_owner_returns_send_alert_result(monkeypatch):
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, l="info", **k: False)
    assert sj._notify_owner("x") is False
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, l="info", **k: True)
    assert sj._notify_owner("x") is True
    monkeypatch.setattr(telegram_bot, "send_alert", lambda m, l="info", **k: 1 / 0)
    assert sj._notify_owner("x") is False


# ── #3 429 等待會跨過期限：視為截止截斷（不走一般失敗告警），措辭為「未確認送達」──
def test_legacy_429_wait_crossing_deadline_is_cut_not_failure(monkeypatch):
    import time as _t
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    alerts = []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, level="error", ttl_sec=1800: alerts.append((key, msg)) or True)
    monkeypatch.setattr(sj, "_report_deadline_ts", lambda kind, d=None: _t.time() + 5)   # 期限剩 5 秒，429 要等 30 秒
    monkeypatch.setattr(store, "claim_notice", lambda *a, **k: True)
    monkeypatch.setattr(store, "release_notice", lambda *a, **k: None)
    posts = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posts.append(1) or _Resp(429, {"parameters": {"retry_after": 30}}))
    key = sj._report_gate_key("premarket", "2099-06-03", "rule")
    assert sj._push_report_tg("premarket", _rep("2099-06-03")) is False
    assert len(posts) == 1                                          # 不等 30 秒、不再打
    assert [k for k, _ in alerts] == [f"report_tg_cut:{key}"]       # 不是 report_tg_fail
    assert "未確認送達" in alerts[0][1] and "沒有送出" not in alerts[0][1]
    assert store.gate_info(key)[1]["transmit"] == "done"


def test_send_message_outcome_reports_deadline_cut(monkeypatch):
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    ft = _FakeTime(100.0)
    monkeypatch.setattr(telegram_bot, "time", ft)
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(502))
    info = {}
    assert telegram_bot.send_message("c3", "w10b4-oc-1", deadline_ts=100.5, outcome=info) is False
    assert info == {"http_attempts": 1, "deadline_cut": True}
    info = {}
    assert telegram_bot.send_message("c3", "w10b4-oc-2", deadline_ts=99.0, outcome=info) is False
    assert info == {"http_attempts": 0, "deadline_cut": True}
    monkeypatch.setattr(requests, "post", lambda *a, **k: _Resp(400))
    info = {}
    assert telegram_bot.send_message("c3", "w10b4-oc-3", deadline_ts=200.0, outcome=info) is False
    assert info == {"http_attempts": 1, "deadline_cut": False}                 # 一般失敗


# ═════════ 第 5 輪複審（12/06 五審）═════════
def _owner_tg(monkeypatch):
    """真的 telegram_bot（只替換 HTTP）：記下每次請求的時間、chat 與文字。"""
    import time as _t
    import requests
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    posts = []
    monkeypatch.setattr(requests, "post", lambda *a, **k: posts.append((_t.monotonic(), k["json"]["chat_id"], k["json"]["text"]))
                        or _Resp(200))
    return posts


def _hanging_claim(monkeypatch, release, on_hang=None):
    """第一次 claim_gate 回 error（未提交）；第二次卡住，release 之後才真的執行並提交（交易延遲提交）。"""
    real, calls = store.claim_gate, []

    def f(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            return "error"
        if on_hang:
            on_hang()
        release.wait(30)
        return real(*a, **k)
    monkeypatch.setattr(store, "claim_gate", f)
    return calls, real


def _wait_gate(key, transmit, sec=5.0):
    import time as _t
    end = _t.monotonic() + sec
    while _t.monotonic() < end:
        st, g = store.gate_info(key)
        if st == "ok" and g and g.get("transmit") == transmit:
            return True
        _t.sleep(0.02)
    return False


def test_legacy_claim_hangs_across_deadline_alerts_owner_before_db_unblocks(monkeypatch):
    """Codex 五審重現：第一次取得發送權回 error、第二次卡住且替身時鐘跨過截止——DB 還沒解卡就要送出站主告警，
    報告本身不送；解卡後（交易延遲提交）閘門標 expired，不補送、不再告警。"""
    import threading
    import time as _t
    posts = _owner_tg(monkeypatch)
    monkeypatch.setattr(sj, "_REPORT_DB_ATTEMPT_SEC", 0.3)
    monkeypatch.setattr(sj, "_OWNER_ALERT_DB_SEC", 0.3)
    t = _clock(monkeypatch, 3.0)
    release = threading.Event()
    calls, real = _hanging_claim(monkeypatch, release, on_hang=lambda: t.__setitem__(0, t[0] + 5))   # 卡住期間跨過截止
    key = sj._report_gate_key("premarket", "2099-07-01", "rule")
    t0 = _t.monotonic()
    try:
        assert sj._push_report_tg("premarket", _rep("2099-07-01")) is False
        took = _t.monotonic() - t0
        assert not release.is_set() and calls == [1, 1]
        assert len(posts) == 1 and posts[0][1] == "123456789" and "沒有推播 Telegram" in posts[0][2]   # DB 未解卡就已告警
        assert "已存檔" in posts[0][2] and "市場報告" not in posts[0][2]
        assert took < 3.0
    finally:
        release.set()
    assert _wait_gate(key, "expired")                                  # 延遲提交後自己的閘門標成 expired
    _t.sleep(0.1)
    assert len(posts) == 1                                             # 解卡後不補送報告、不重複告警
    monkeypatch.setattr(store, "claim_gate", real)
    assert sj._push_report_tg("premarket", _rep("2099-07-01")) is False and len(posts) == 1


def test_legacy_claim_hangs_before_deadline_is_unclear_not_sent(monkeypatch):
    """卡住但還沒到期限：每次嘗試的等待有上限，結果不明就不推播並告警；解卡後同一份報告也取不到發送權。"""
    import threading
    posts = _owner_tg(monkeypatch)
    monkeypatch.setattr(sj, "_REPORT_DB_ATTEMPT_SEC", 0.3)
    monkeypatch.setattr(sj, "_OWNER_ALERT_DB_SEC", 0.3)
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d=None: False)
    release = threading.Event()
    calls, real = _hanging_claim(monkeypatch, release)
    key = sj._report_gate_key("premarket", "2099-07-02", "rule")
    try:
        assert sj._push_report_tg("premarket", _rep("2099-07-02")) is False
        assert calls == [1, 1] and len(posts) == 1 and "沒有回應" in posts[0][2] and "市場報告" not in posts[0][2]
    finally:
        release.set()
    assert _wait_gate(key, "expired")
    monkeypatch.setattr(store, "claim_gate", real)
    assert sj._push_report_tg("premarket", _rep("2099-07-02")) is False          # 取不到發送權（taken）：不補送
    assert len(posts) == 1                                                       # 也不再告警


def test_report_db_call_reraises_and_returns_result():
    assert sj._report_db_call("premarket", "2099-07-03", lambda: "ok") == "ok"
    with pytest.raises(RuntimeError):
        sj._report_db_call("premarket", "2099-07-03", lambda: (_ for _ in ()).throw(RuntimeError("x")))


def test_alert_owner_bounded_existing_dedupe_key_is_not_delivered(monkeypatch):
    """五審 #2：訊息去重鍵已存在＝有人登記過（可能仍在傳送），不算送達；不重送 Telegram，改走 Email 備援。"""
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "123456789", raising=False)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok", raising=False)
    real = store.claim_notice
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: False if k.startswith("tg:") else real(k, ttl))
    http, mails = [], []
    monkeypatch.setattr(telegram_bot, "_send_with_retry", lambda *a, **k: http.append(1) or True)
    monkeypatch.setattr(telegram_bot, "_email_alert", lambda subj, body: mails.append(body) or False)
    assert sj._alert_owner_bounded("w10b5-dup", "z", "warning", 60) is False and http == [] and [m.split("\n")[:2] for m in mails] == [["留意｜系統", "z"]]
    monkeypatch.setattr(telegram_bot, "_email_alert", lambda subj, body: mails.append(body) or True)
    assert sj._alert_owner_bounded("w10b5-dup2", "z2", "warning", 60) is True and http == []
