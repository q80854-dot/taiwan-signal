"""2027-01-01 後端完整審查的修正（OPS-0101-REVIEW）：讀取失敗不洗掉紀錄、重啟後接續 AI 重試、沒送出的通知補送等。"""
import json
import types
from datetime import datetime, timedelta, timezone

import pytest

TPE = timezone(timedelta(hours=8))


@pytest.fixture
def broken(monkeypatch):
    """讓資料庫連線真的失敗（不是換掉 get_meta），用完恢復。"""
    from state_store import store
    real = store._conn

    def off():
        def boom():
            raise RuntimeError("db down")
        monkeypatch.setattr(store, "_conn", boom)

    yield types.SimpleNamespace(store=store, off=off, on=lambda: monkeypatch.setattr(store, "_conn", real))


def test_accumulating_records_are_not_overwritten_after_a_failed_read(broken):
    s = broken.store
    s.set_meta("margin_balance_history", [{"date": "2026-12-30"}])
    s.set_meta("report_x", {"v": 1})
    broken.off()
    assert s.get_meta("margin_balance_history", []) == [] and s.get_meta("report_x", 0) == 0
    broken.on()
    assert s.set_meta("margin_balance_history", [{"date": "2026-12-31"}]) is False                    # 手上是空的：不寫
    assert s.set_meta("report_x", {"v": 2}) is True                                                   # 一般設定不受影響
    assert s.get_meta("margin_balance_history") == [{"date": "2026-12-30"}]                           # 讀成功後恢復正常
    assert s.set_meta("margin_balance_history", [{"date": "2026-12-30"}, {"date": "2026-12-31"}]) is True


def test_guarded_keys_are_really_used_and_never_scan_or_risk_state():
    import subprocess
    import state_store
    src = subprocess.run(["git", "grep", "-h", "-E", "crawler_|login_watch|meta|KEY|META", "--", "*.py", ":!tests", ":!state_store.py"],
                         capture_output=True, text=True).stdout
    for k in state_store.ACCUM_META:
        assert f'"{k}"' in src, k
    assert '"login_watch:p:"' in src
    assert not any(w in k for k in state_store.ACCUM_META for w in ("risk", "scan", "signal", "position", "breaker", "loss"))


def test_ex_dividend_hold_survives_a_failed_read(broken, monkeypatch):
    import data_fetcher as df
    s = broken.store
    monkeypatch.setattr(df, "_OBAR_HELD_KEY", "held_review_0101")
    monkeypatch.setattr(df, "_obar_held", {"load": True, "days": {}})
    s.set_meta("held_review_0101", {"2330.TW": "2026-12-30"})
    broken.off()
    with pytest.raises(RuntimeError):
        df._obar_held_day("2330.TW", "2026-12-29")
    with pytest.raises(RuntimeError):
        df._obar_hold("1101.TW", "2026-12-31")
    broken.on()
    assert df._obar_held_day("2330.TW", "2026-12-29") == "2026-12-30"
    df._obar_hold("1101.TW", "2026-12-31")
    assert s.get_meta("held_review_0101") == {"2330.TW": "2026-12-30", "1101.TW": "2026-12-31"}


def test_ai_report_retries_are_put_back_after_a_restart(monkeypatch):
    import reports
    import scheduled_jobs as sj
    got = []
    monkeypatch.setattr(sj, "_schedule_report_ai_retry_inner", lambda k, rep, n, base=None: got.append((k, n, base)))
    rep = {"date": "2027-01-04", "narrative_source": "rule", "generated_at": "2027-01-04 21:36:05"}
    monkeypatch.setattr(reports, "get_report", lambda kind, store=None, date=None: rep)
    sj._resume_report_ai_retry("postmarket", "2027-01-04")
    assert got == [("postmarket", 0, datetime(2027, 1, 4, 21, 36, 5, tzinfo=TPE))]
    rep["narrative_source"] = "ai"
    sj._resume_report_ai_retry("postmarket", "2027-01-04")
    assert len(got) == 1


def test_tdcc_expected_day_uses_the_last_trading_day_of_the_week(monkeypatch):
    import company_info as ci
    import data_fetcher as df
    monkeypatch.setattr(df, "_closure_reason", lambda d: "休市" if d.strftime("%Y-%m-%d") == "2027-01-01" else None)
    at = lambda s: datetime.strptime(s, "%Y-%m-%d %H").replace(tzinfo=TPE)
    assert ci.tdcc_expected(at("2027-01-04 10"), 20) == "2026-12-31"
    assert ci.tdcc_expected(at("2027-01-01 18"), 17) == "2026-12-31" and ci.tdcc_expected(at("2027-01-01 10"), 17) == "2026-12-25"
    assert ci.tdcc_expected(at("2027-01-09 10"), 20) == "2027-01-08"
    from crawler import arrivals
    assert arrivals._friday(at("2027-01-04 10")) == "2026-12-31"


def test_watch_alerts_are_skipped_when_the_told_list_cannot_be_read(monkeypatch):
    import app
    from state_store import store
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: sent.append(a) or True)
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    app._watch_flag_alerts({"2330"}, {"date": "2027-01-04", "twse_attention": {"2330": {"name": "測試股A"}}})
    assert sent == []


def test_unsent_morning_findings_are_sent_next_time(monkeypatch):
    import scheduled_jobs as sj
    from state_store import store
    store.set_meta(sj._UNSENT, [])
    up, sent = {"ok": False}, []
    monkeypatch.setattr(sj, "_notify_owner", lambda m, *a, **k: (sent.append(m) or True) if up["ok"] else False)
    sj._tell_owner_or_keep("兩邊不一致：甲")
    sj._resend_unsent()
    kept = store.get_meta(sj._UNSENT)          # 前面帶原本的時間（月/日 時:分）
    assert len(kept) == 1 and kept[0][12:] == "兩邊不一致：甲" and sent == []
    up["ok"] = True
    sj._resend_unsent()
    sj._resend_unsent()
    assert len(sent) == 1 and "甲" in sent[0] and store.get_meta(sj._UNSENT) == []


def test_acceptance_drop_is_seen_across_unreadable_days(monkeypatch):
    import acceptance
    from state_store import store
    hist = {"2026-12-30": {"a": {"s": "met"}}, "2026-12-31": {"a": {"s": "unk"}}, "2027-01-01": {"a": {"s": "short"}}}
    monkeypatch.setattr(acceptance, "history", lambda n=30: hist)
    monkeypatch.setattr(store, "set_meta", lambda k, v: True)
    monkeypatch.setattr(store, "prune_meta_prefix", lambda *a: None)
    d = {"at": "2027-01-02T07:00", "rows": [{"key": "a", "status": "missed", "value": 1}]}
    assert [x["key"] for x in acceptance.save_day(d)] == ["a"]
    hist["2027-01-01"]["a"]["s"] = "missed"
    assert acceptance.save_day(d) == []


def test_frequent_jobs_do_not_flood_the_owner_when_the_host_is_busy():
    import scheduled_jobs as sj
    assert {"index_tick", "freshness_quick", "op_confirm_sweep", "warm_research_maps", "mem_summary"} <= sj._MISSED_QUIET
    assert "desk_alerts" not in sj._MISSED_QUIET                      # 下單台的提醒漏一輪要讓站主知道


def test_backup_vs_official_institutional_check_is_listed():
    import cross_check
    r = cross_check._inst_backup({"date": "2026-12-31", "ok": True, "n_common": 1000, "foreign_match": 1000, "trust_match": 998, "total_match": 999})
    assert r["checked"] == 1000 and r["n_bad"] == 2 and r["skip"] is None
    assert cross_check._inst_backup({"ok": False, "status": "error"})["skip"] and cross_check._inst_backup(None) is None


def test_telegram_command_can_be_retried_after_an_error(monkeypatch):
    import telegram_bot as tb
    from state_store import store
    u = {"update_id": 990101}
    assert tb.seen_update(u) is False and tb.seen_update(u) is True
    tb.forget_update(u)
    assert tb.seen_update(u) is False
    store.release_notice("tgu:990101")
