"""2026-12-06 W10b（TS-003，站主核准 OD-1206-01 (a)）：站主盤前／盤後報告的投遞。
設計：docs/unified/W10B_REPORT_DELIVERY_DESIGN.md v0.4（本機文件）。

第 1 步：嚴格閘門（資料庫錯誤不送、只撤自己的且只在未傳輸時撤、承接舊版 notice_log）、
報告段落的手動補送（可補 pending、傳輸前原子取得發送權）、站主頁「報告未完成段落」。
第 2 步：逐段投遞帳本（REPORT_DELIVERY_LEDGER=1）——設計第 4 節驗收 1～9、6a～6d。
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


# ═════════ 第 2 步：逐段投遞帳本（REPORT_DELIVERY_LEDGER=1）═════════
import time  # noqa: E402

D = "2099-03-02"
LONG = "\n".join(["第一段文字" * 500, "第二段文字" * 500, "第三段文字" * 500])   # 切成 3 則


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
    wire["script"] = [{"result": "accepted"}, {"result": "retryable", "error": "ssl:SSLError"}]
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _sts() == ["accepted", "retryable", "pending"]
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert [t for _, t in wire["sent"]] == _bodies()[1:]


def test_crash_after_gate_before_batch_retry_rebuilds_from_snapshot(wire, monkeypatch):
    """驗收 4-1：取得閘門後、批次登記前中止——重試從不可變快照補建並送出。"""
    real = sj._report_ledger_plan

    def die(*a, **k):
        raise Crash()
    monkeypatch.setattr(sj, "_report_ledger_plan", die)
    with pytest.raises(Crash):
        sj._push_report_tg("premarket", _rep(D, text=LONG))
    assert _segs() == [] and wire["sent"] == []
    monkeypatch.setattr(sj, "_report_ledger_plan", real)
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


def test_batch_failure_sends_nothing_alerts_and_releases_gate(wire, monkeypatch):
    """驗收 6-1：整批登記失敗——一則都不送、發告警，閘門由持有者撤銷。"""
    def boom(items, extra=None):
        raise RuntimeError("db down")
    monkeypatch.setattr(delivery, "plan_batch", boom)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert wire["sent"] == [] and _segs() == []
    assert f"report_ledger_fail:{sj._report_gate_key('premarket', D, 'rule')}" in wire["alerts"]
    assert store.gate_info(sj._report_gate_key("premarket", D, "rule")) == ("missing", None)


def test_batch_is_atomic_when_gate_update_fails(wire, monkeypatch):
    """批次登記與閘門更新同一交易：閘門更新失敗時一列都不留（不會留下半份清單）。"""
    monkeypatch.setattr(store, "gate_set", lambda *a, **k: False)
    assert sj._push_report_tg("premarket", _rep(D, text=LONG)) is False
    assert _segs() == [] and wire["sent"] == []


def test_claim_failure_midway_keeps_earlier_and_retries_rest(wire, monkeypatch):
    """驗收 6-2：中途某一段 _claim 失敗——前面已送的維持 accepted，這段和後面的留待重試。"""
    real, n = delivery._claim, {"i": 0}

    def flaky(key):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("db down")
        return real(key)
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
    wire["script"] = [{"result": "accepted"}, {"result": "retryable", "error": "ssl:SSLError"}]
    sj._push_report_tg("premarket", _rep(D, text=LONG))
    rid = delivery.rows_for(f"{D}:premarket", "report_premarket")[1]["id"]
    assert delivery.resend(rid)["status"] == "accepted"
    wire["sent"].clear()
    assert sj._report_retry_one("premarket", D, "rule") == "complete"
    assert [t for _, t in wire["sent"]] == [_bodies()[2]]


def test_manual_resend_and_auto_retry_race_sends_once(wire):
    """驗收 6b：手動補送正在傳第 2 段時重試排程進來——停在第 2 段，Telegram 只收到一次。"""
    wire["script"] = [{"result": "accepted"}, {"result": "retryable", "error": "ssl:SSLError"}]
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
    wire["default"] = {"result": "retryable", "error": "ssl:SSLError"}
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
    wire["default"] = {"result": "retryable", "error": "ssl:SSLError"}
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
    monkeypatch.setattr(sj, "_report_retry_one", lambda kind, day, src, can_send=True: order.append((day, kind, src, can_send)) or "x")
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
