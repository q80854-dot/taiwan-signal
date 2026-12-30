"""2026-12-26 機構級檢查清單（站主上傳，S01–S24）第一批：不動選股、評分、門檻與風控的修正。

每一項都先在修正前的程式上重現，再修正。編號對應清單。
S03 暫定日 K 不可蓋掉定案；S05 讀不到資料庫不可顯示成 0 筆／0%；S06 來源全失敗不可更新成功時間；
S07／S08 模擬帳戶逐日估值與名額；S09 相關性涵蓋率；S12 到價提醒同時觸發只留一則；S13 提醒寫出成交時間；
S16 首頁 API 有效回應率、逾時推播；S17 異常持續回報；S21 自動部署要求瀏覽器測試；S24 問題回報通知不含內容與姓名。
"""
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import members
import paper
from state_store import store

TPE = timezone(timedelta(hours=8))


def _today():
    return datetime.now(TPE).strftime("%Y-%m-%d")


# ───────── S03 ─────────
def _bar(close, final, at, open_=100.0):
    return {"date": "2026-10-05", "open": open_, "high": 102.0, "low": 98.0, "close": close, "volume": 1000,
            "is_final": final, "session": "regular", "source": "t", "source_time": at}


def _one(ticker):
    return store.get_cached_ohlcv_bars(ticker, "daily", limit=5)[-1]


def test_s03_provisional_never_overwrites_final():
    tk = "S03A.TW"
    store.upsert_ohlcv_bars(tk, "daily", [_bar(101.0, 1, "2026-10-05T14:00:00+08:00")])
    store.upsert_ohlcv_bars(tk, "daily", [_bar(99.0, 0, "2026-10-05T11:00:00+08:00", open_=None)])
    b = _one(tk)
    assert b["close"] == 101.0 and b["is_final"] == 1 and b["open"] == 100.0


def test_s03_normal_updates_still_work():
    tk = "S03B.TW"
    store.upsert_ohlcv_bars(tk, "daily", [_bar(97.0, 0, "2026-10-05T10:00:00+08:00")])
    store.upsert_ohlcv_bars(tk, "daily", [_bar(98.0, 0, "2026-10-05T11:00:00+08:00")])
    assert _one(tk)["close"] == 98.0                                    # 暫定 → 較新的暫定
    store.upsert_ohlcv_bars(tk, "daily", [_bar(101.0, 1, "2026-10-05T14:00:00+08:00")])
    assert _one(tk)["close"] == 101.0                                   # 暫定 → 定案
    store.upsert_ohlcv_bars(tk, "daily", [_bar(101.5, 1, "2026-10-05T17:00:00+08:00")])
    assert _one(tk)["close"] == 101.5                                   # 官方更正（定案 → 定案）
    legacy = {k: v for k, v in _bar(95.0, 1, None).items() if k not in ("is_final", "source_time")}
    store.upsert_ohlcv_bars(tk, "daily", [legacy])
    assert _one(tk)["close"] == 95.0                                    # 沒有標記的寫入維持原行為


# ───────── S05 ─────────
class _BadConn:
    def __enter__(self):
        raise RuntimeError("db down")

    def __exit__(self, *a):
        return False


def test_s05_paper_report_db_error_is_not_zero(monkeypatch):
    monkeypatch.setattr(store, "_conn", lambda *a, **k: _BadConn())
    r = paper.paper_report()
    assert r.get("unavailable") is True and r.get("error")
    assert "total_return_pct" not in r and "max_drawdown_pct" not in r


# ───────── S06 ─────────
def test_s06_all_sources_failed_does_not_stamp_success(monkeypatch):
    import market_extras as mx
    calls = []

    def boom(url, *a, **k):
        calls.append(url)
        raise RuntimeError("down")
    monkeypatch.setattr(mx, "_get", boom)
    monkeypatch.setattr(mx, "_load_last_good", lambda *a, **k: None)
    monkeypatch.setitem(mx._cache, "v", None)
    monkeypatch.setitem(mx._cache, "ts", 0)
    monkeypatch.setitem(mx._status, "last_ok", None)
    v = mx.get_flags()
    assert len(v["errors"]) == 10 and mx.status()["last_ok"] is None
    assert v.get("unavailable") is True                                 # 「沒有資料」和「沒有名單」分開
    assert time.time() - mx._cache["ts"] > mx._TTL - 180                # 短時間內重試，不是等滿 15 分鐘


# ───────── S07／S08 ─────────
def _sig(i, gen, closed, pnl, pv=100000, entry=100.0, code="2330"):
    return {"id": i, "code": code, "ticker": f"{code}.TW", "generated_at": gen, "closed_at": closed, "pnl_twd": pnl,
            "position_value": pv, "entry_price": entry, "current_price": entry, "direction": "buy", "result": "tp1"}


def test_s07_drawdown_uses_daily_prices():
    s = _sig(1, "2026-10-05T08:00", "2026-10-09T13:30", 10000)
    px = {"2026-10-05": 100.0, "2026-10-06": 90.0, "2026-10-07": 80.0, "2026-10-08": 90.0, "2026-10-09": 110.0}
    out = paper.simulate_paper_portfolio([s], start_capital=500000, max_positions=5, prices={1: px})
    assert [p["equity"] for p in out["daily_equity_curve"]] == [500000, 490000, 480000, 490000, 510000]
    assert out["max_drawdown_pct"] == 4.0 and out["equity_basis"] == "daily_close"


def test_s07_without_prices_is_labelled_illustration():
    s = _sig(1, "2026-10-05T08:00", "2026-10-09T13:30", 10000)
    out = paper.simulate_paper_portfolio([s], start_capital=500000, max_positions=5)
    assert out["equity_basis"] == "linear_illustration" and out["max_drawdown_pct"] is None
    assert "示意" in out["note"]
    px = {"2026-10-05": 100.0, "2026-10-07": 80.0, "2026-10-09": 110.0}      # 缺兩天 → 標暫估
    p = paper.simulate_paper_portfolio([s], start_capital=500000, max_positions=5, prices={1: px})
    assert p["equity_basis"] == "daily_close_partial" and p["estimated_days"] == ["2026-10-06", "2026-10-08"]


def test_s08_open_position_occupies_slot():
    a = _sig("A", "2026-10-05T08:00", None, None)
    b = _sig("B", "2026-10-06T08:00", "2026-10-07T13:30", 5000)
    wed = paper.simulate_paper_portfolio([b], start_capital=500000, max_positions=1, open_signals=[a])
    fri = paper.simulate_paper_portfolio([b, _sig("A", "2026-10-05T08:00", "2026-10-09T13:30", 9000)],
                                         start_capital=500000, max_positions=1)
    assert wed["skipped_capacity"] == 1 and fri["skipped_capacity"] == 1     # 兩次重算，B 都沒有名額
    assert wed["open_positions"] == 1 and wed["taken"] == 1


# ───────── S09 ─────────
def _decide(n_common, tickers=("A", "B"), returns=None):
    import consensus
    import random
    rng = random.Random(3)
    base = {f"d{i:03d}": rng.gauss(0, 0.02) for i in range(n_common)}
    slots = ["1630", "1830", "2200", "0600", "0820"]
    rows = {s: {t: {"status": "sent", "rank_score": 90 - i} for i, t in enumerate(tickers)} for s in slots}
    q = [{"ticker": t, "score": 90 - i} for i, t in enumerate(tickers)]
    return consensus.decide(rows, slots, "0820", q, returns if returns is not None else {t: dict(base) for t in tickers}, {},
                            {"min_scans": 3, "min_ratio": 0.6, "conf": 0.9, "corr_max": 0.7, "corr_min_overlap": 40})


def test_s09_unknown_correlation_is_reported_without_changing_picks():
    out, rec, summ = _decide(39)
    assert [s["ticker"] for s in out] == ["A", "B"]                      # 選股行為不變
    r = {x["ticker"]: x for x in rec}["B"]
    assert r["corr_pairs"] == 1 and r["corr_checked"] == 0
    assert r["corr_unknown"] == [{"with": "A", "reason": "short_overlap", "n": 39}]
    assert summ["corr_coverage"] == {"pairs": 1, "checked": 0, "unknown": 1}
    out, rec, summ = _decide(40)
    assert [s["ticker"] for s in out] == ["A"] and summ["corr_coverage"]["checked"] == 1


def test_s09_not_loaded_and_no_data_have_own_reasons():
    _o, rec, _s = _decide(50, tickers=("A", "B"), returns={"A": {f"d{i}": 0.01 * (i % 3) for i in range(50)}})
    assert {x["ticker"]: x for x in rec}["B"]["corr_unknown"][0]["reason"] == "not_loaded"      # 超過 60 檔沒有載入
    _o, rec, _s = _decide(50, tickers=("A", "B"), returns={"A": {f"d{i}": 0.01 * (i % 3) for i in range(50)}, "B": {}})
    assert {x["ticker"]: x for x in rec}["B"]["corr_unknown"][0]["reason"] == "no_data"


# ───────── S12／S13 ─────────
def _wipe(sub):
    members.ensure_tables()
    with members._store()._conn() as conn:
        conn.execute("DELETE FROM member_alerts")
        conn.execute("DELETE FROM member_notes WHERE sub=?", (sub,))


@pytest.mark.parametrize("n", [2, 10, 30])
def test_s12_parallel_checks_leave_one_note(monkeypatch, n):
    sub = f"g-s12-{n}"
    _wipe(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "105", None)
    gate = threading.Barrier(n)

    def prices(*a, **k):
        gate.wait(20)
        return {"2330": (110.0, "mis", "10:31:00")}
    monkeypatch.setattr(members, "_alert_prices", prices)
    got, errs = [], []

    def run():
        try:
            got.append(members.check_member_alerts(network=False))
        except Exception as e:
            errs.append(e)
    ts = [threading.Thread(target=run) for _ in range(n)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert not errs and sum(got) == 1 and members.unread_count(sub) == 1


def test_s12_failed_note_can_retry_and_directions_are_independent(monkeypatch):
    sub = "g-s12-retry"
    _wipe(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "105", "90")
    monkeypatch.setattr(members, "_alert_prices", lambda *a, **k: {"2330": (110.0, "mis", "10:31:00")})
    real = members._insert_note
    monkeypatch.setattr(members, "_insert_note", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk")))
    assert members.check_member_alerts(network=False) == 0 and members.unread_count(sub) == 0
    monkeypatch.setattr(members, "_insert_note", real)
    assert members.check_member_alerts(network=False) == 1               # 通知沒寫成，觸發紀錄也沒留下，下一輪補發
    monkeypatch.setattr(members, "_alert_prices", lambda *a, **k: {"2330": (89.0, "mis", "11:02:00")})
    assert members.check_member_alerts(network=False) == 1               # 另一個方向各自計算


def test_s13_note_says_which_moment_the_price_is_from(monkeypatch):
    import realtime
    sub = "g-s13"
    _wipe(sub)
    members.set_alert(sub, "2330", "台積電", "TSE", "1050", None)
    monkeypatch.setattr(realtime, "alert_get", lambda codes=None, **k: {})
    snap = {"quotes_cnyes": {"2330": [1080.0, 1000.0, 5, "09:01:07", _today()]}}
    assert members.check_member_alerts(snap=snap, network=False) == 1
    body = members.notes_of(sub)[0]["body"]
    assert "成交在 09:01:07" in body and "鉅亨" not in body and "1080" not in body      # 12/27 B3：會員通知不寫現價與來源


# ───────── S16 ─────────
def _six(ok, stale=0, err=0, ms=100):
    import ops_center as oc
    return {"since": "2026-12-01", "n_days": 5,
            "routes": {r: {"n": ok + stale + err, "p95_ms": ms, "status": {"2xx": ok, "2xx_stale": stale, "5xx": err}}
                       for r in oc.HOME_API_ROUTES}}


def test_s16_fast_errors_or_stale_are_not_met():
    import ops_center as oc
    assert oc.slo_home_api(_six(20))["status"] == "met"
    r = oc.slo_home_api(_six(0, err=20))
    assert r["status"] == "missed" and r["valid_pct"] == 0.0 and "有效回應率" in r["value_text"]
    r = oc.slo_home_api(_six(0, stale=20))
    assert r["status"] == "missed" and r["stale_pct"] == 100.0


def test_s16_status_counts_survive_deploys(monkeypatch):
    import mem_watch as mw
    monkeypatch.setattr(mw, "_daily", {})
    now = datetime(2026, 12, 24, 12, 0, tzinfo=TPE)
    for cls in ("2xx", "2xx", "5xx", "2xx_stale"):
        mw._perf_add("/api/state", 50.0, cls, now=now.timestamp())

    class St:
        def list_meta_prefix(self, p):
            return "ok", {"k": {"date": "2026-12-23", "proc": "other", "bounds_ms": list(mw.PERF_BOUNDS_MS), "routes": {
                "/api/state": {**mw._new_hist(), "n": 5, "b": [5] + [0] * len(mw.PERF_BOUNDS_MS)}}}}      # 舊紀錄沒有狀態
    h = mw.perf_history(30, now=now, store=St())["routes"]["/api/state"]
    assert h["n"] == 9 and h["status"] == {"2xx": 2, "2xx_stale": 1, "5xx": 1}


# ───────── S21 ─────────
def _runs(**kw):
    return [{"name": k.replace("_", "-"), "status": "completed", "conclusion": v, "started_at": "1"} for k, v in kw.items()]


def test_s21_auto_deploy_requires_browser_job():
    import importlib.util
    import os
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "auto_deploy.py")
    spec = importlib.util.spec_from_file_location("auto_deploy_s21", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.checks_ok(_runs(pytest="success", pip_audit="success", browser="success", gitleaks="success"))[0] is True
    assert m.checks_ok(_runs(pytest="success", pip_audit="success", browser="success"))[0] is False    # 12/31：缺金鑰掃描
    assert m.checks_ok(_runs(pytest="success", pip_audit="success", gitleaks="success"))[0] is False                       # 缺少
    assert m.checks_ok(_runs(pytest="success", pip_audit="success", browser="skipped", gitleaks="success"))[0] is False    # 略過
    assert m.checks_ok(_runs(pytest="success", pip_audit="success", browser="failure", gitleaks="success"))[0] is False    # 失敗


# ───────── S24 ─────────
def test_s24_feedback_notice_has_no_content_or_name(monkeypatch):
    import feedback
    import telegram_bot
    box = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: box.append(msg))

    class Now:
        def __init__(self, target, daemon=None, **k):
            self.t = target

        def start(self):
            self.t()
    monkeypatch.setattr(feedback.threading, "Thread", Now)
    cat = next(iter(feedback.CATEGORIES))
    feedback._notify(cat, "ab12cd34ef56ab78")
    assert len(box) == 1 and "ab12cd34" in box[0] and feedback.CATEGORIES[cat] in box[0]


# ───────── S16（推播） ─────────
def test_s16_stuck_push_is_visible_and_blocks_met(monkeypatch):
    import delivery
    import ops_center as oc
    base = {"denominator": 100, "accepted": 99, "pending": 3, "overdue_pending": 0}
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: dict(base))
    assert oc.slo_push()["status"] == "met"                                 # 剛送出、還在等的不影響
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: dict(base, overdue_pending=3))
    r = oc.slo_push()
    assert r["status"] == "missed" and "3 則已超過 30 分鐘" in r["n_text"]
    now = datetime.now(timezone.utc)
    assert delivery._is_overdue((now - timedelta(minutes=31)).isoformat()) is True
    assert delivery._is_overdue((now - timedelta(minutes=5)).isoformat()) is False
    assert delivery._is_overdue(None) is True


# ───────── S17 ─────────
def test_s17_failure_and_recovery_are_resent_until_received(monkeypatch):
    import tarc_report as tr
    monkeypatch.setenv("TARC_URL", "https://tarc.example.invalid")
    monkeypatch.setenv("TARC_INGEST_TOKEN", "t" * 40)
    store.set_meta(tr._OPEN_KEY, {"open": False})
    box, up = [], {"ok": False}
    monkeypatch.setattr(tr, "send", lambda ev: box.append(ev) or {"sent": up["ok"]})
    tr.report_health("fail", True, False, ["資料庫"])                        # 第一則沒送到
    up["ok"] = True
    tr.report_health("fail", False, False, ["資料庫"])                       # 仍在異常：再送，不是心跳
    assert box[1].get("fingerprint") == "health-fail" and not box[1].get("resolved")
    up["ok"] = False
    tr.report_health("ok", False, True, [])                                  # 「已恢復」沒送到
    up["ok"] = True
    tr.report_health("ok", False, False, [])                                 # 補送
    tr.report_health("ok", False, False, [])
    assert box[2]["resolved"] and box[3]["resolved"] and box[4] == {"heartbeat": True}


def test_s09_unknown_reasons_are_stored_per_ticker():
    import json
    import consensus
    base = dict(k=3, mean=80, sd=1, se=1, t=1, lcb=79, slope=0, final_ok=True, eligible=True, reason=None, per_scan={})
    recs = [dict(base, ticker="S09A.TW", corr_pairs=2, corr_checked=1, corr_unknown=[["S09B.TW", "short_overlap"]]),
            dict(base, ticker="S09C.TW")]                                    # 沒有走到相關性檢查的：留空，不補 0
    tgt = "2099-01-02"
    consensus.save(tgt, "test", recs, {"m": 3}, [], [])
    with store._conn() as conn:
        rows = {dict(r)["ticker"]: dict(r)["extra"] for r in
                conn.execute("SELECT ticker, extra FROM session_consensus WHERE target_session=?", (tgt,)).fetchall()}
        conn.execute("DELETE FROM session_consensus WHERE target_session=?", (tgt,))
    assert json.loads(rows["S09A.TW"])["corr_unknown"][0][1] == "short_overlap" and rows["S09C.TW"] is None
