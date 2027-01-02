"""1/2 全系統檢查後的改善：資料只回一部分、舊資料混入、通知漏送、久沒人看時等太久、統計名次。"""
import datetime as dt
import threading
import time

import pytest

import fundamentals as fu
import last_good as L
import market_extras as mx
import req_budget as rb
import scheduled_jobs as sj
from state_store import store
from tests.test_learning_model import _synth_rows_dated
from tests.test_scan_keep_1230 import _r, _src, rev  # noqa: F401


# ───────── 資料 ─────────

def _full(n=100, src="twse_openapi", base=1000, **k):
    return {str(base + i): {**_r(1.0, src=src), **k} for i in range(n)}


def test_partial_revenue_file_is_noticed_and_keeps_the_full_copy(rev):
    tw, tp = _full(), _full(50, "tpex_openapi", 5000)
    _src(rev, tw, tp)
    fu.fetch_monthly_revenue_map(force=True)
    assert len(store.get_meta(fu._REV_LAST_KEY)) == 150 and fu._rev_state["short"] == []
    _src(rev, dict(list(tw.items())[:40]), tp)
    out = fu.fetch_monthly_revenue_map(force=True)
    assert fu._rev_state["short"] == ["上市"] and len(store.get_meta(fu._REV_LAST_KEY)) == 150
    assert len(out) == 150                                      # 站主 1/2 核准：缺的 60 檔沿用上一份、標明是舊的
    assert sum(1 for v in out.values() if v.get("stale")) == 60
    _src(rev, tw, tp)
    fu.fetch_monthly_revenue_map(force=True)
    assert fu._rev_state["short"] == []


def test_unknown_baseline_never_overwrites(rev):
    """剛重啟、資料庫又讀不到存檔：不知道完整時有幾檔，就不覆蓋。"""
    _src(rev, _full(), _full(50, "tpex_openapi", 5000))
    fu.fetch_monthly_revenue_map(force=True)
    fu._cache.clear(); fu._rev_state.clear()
    real = store.read_meta
    rev.setattr(store, "read_meta", lambda k: ("error", None) if k == fu._REV_LAST_KEY else real(k))
    _src(rev, _full(30), _full(50, "tpex_openapi", 5000))
    fu.fetch_monthly_revenue_map(force=True)
    assert len(store.get_meta(fu._REV_LAST_KEY)) == 150


def test_new_month_rolling_in_is_not_an_alarm(rev):
    """每月初官方檔只列已公布的公司：存檔一樣不蓋掉，但不算異常。"""
    _src(rev, _full(period="11511"), _full(50, "tpex_openapi", 5000))
    fu.fetch_monthly_revenue_map(force=True)
    rev.setattr(fu, "expected_revenue_period", lambda now=None: "11512")
    rev.setattr(fu, "_taipei_now", lambda: dt.datetime(2027, 1, 6, 12, 0))
    _src(rev, _full(20, period="11512"), _full(10, "tpex_openapi", 5000, period="11512"))
    out = fu.fetch_monthly_revenue_map(force=True)
    assert fu._rev_state["short"] == [] and len(store.get_meta(fu._REV_LAST_KEY)) == 150
    old = [v for v in out.values() if v["period"] == "11511"]
    assert len(out) == 150 and len(old) == 120 and all(v["stale"] for v in old)      # 還沒公布的公司：上個月的數字，照標上個月


def test_carried_over_rows_are_not_written_back_to_history(rev):
    saved = []
    rev.setattr(fu, "_history_save", lambda f, rows: saved.append(rows))
    store.set_meta(fu._REV_LAST_KEY, {"9002": _r(1.0, "11511", "tpex_openapi")})
    _src(rev, {"9001": _r(2.0)}, {})
    out = fu.fetch_monthly_revenue_map(force=True)
    assert out["9002"]["stale"] is True and [set(x) for x in saved] == [{"9001"}]


def test_correction_of_another_field_updates_the_kept_copy(rev):
    _src(rev, {"9001": _r(2.0)}, {"9002": _r(1.0, src="tpex_openapi")})
    fu.fetch_monthly_revenue_map(force=True)
    _src(rev, {"9001": {**_r(2.0), "mom_pct": 7.7}}, {"9002": _r(1.0, src="tpex_openapi")})
    fu.fetch_monthly_revenue_map(force=True)
    assert store.get_meta(fu._REV_LAST_KEY)["9001"]["mom_pct"] == 7.7


def _sh(n=900, date="20261230", v=1000):
    row = lambda i: [str(1000 + i), "測試股"] + [f"{v:,}"] * 14
    return {"stat": "OK", "date": date, "data": [row(i) for i in range(n)]}


def test_short_balance_rejects_wrong_day_and_half_tables(monkeypatch):
    hist = {"2026-12-29": {str(i): [1, 1, 1, 1] for i in range(900)}}
    assert len(mx._short_rows(_sh(), "2026-12-30", hist)) == 900
    assert mx._short_rows(_sh(date="20261229"), "2026-12-30", hist) == {}          # 給了別天的資料
    assert mx._short_rows(_sh(600), "2026-12-30", hist) == {}                       # 超過 500 檔，但明顯少一截
    assert mx._short_rows(_sh(600), "2026-12-30", {}).keys()                        # 沒有可比的就照原本的門檻
    assert mx._short_rows(_sh(600), "2026-12-29", hist) == {}                       # 重新核對同一天：不用少一截的換掉完整的


def test_halt_without_a_start_date_says_so(monkeypatch):
    f = {"date": "2027-01-04", "halt": {"9001": {"from": "2027/01/04", "to": "", "since": False}, "9002": {"from": "2026/12/01", "to": "", "since": True}}}
    monkeypatch.setattr(mx, "get_flags_web", lambda *a, **k: (f, {"state": "ok", "date": f["date"]}))
    say = lambda c: next(x["text"] for x in mx.stock_flags(c)["flags"] if x["key"] == "halt")
    assert "沒有提供起始日" in say("9001") and "01/04 起" not in say("9001") and "2026/12/01 起" in say("9002")


def test_revenue_pack_names_its_real_source(monkeypatch):
    import official_pack as op
    monkeypatch.setattr(fu, "fetch_monthly_revenue_map", lambda *a, **k: {
        "9001": {**_r(1.0, src="mops_sii"), "stale": True}, "9002": _r(1.0, "11513")})
    r = op.revenue("9001")
    assert r["source"].startswith("公開資訊觀測站") and r["stale"] is True
    assert not [x for x in (op.revenue("9002") or {}).get("rows") or [] if str(x.get("ym", "")).endswith("-13")]


# ───────── 等待與穩定度 ─────────

@pytest.fixture
def clean_budget(monkeypatch):
    monkeypatch.setattr(rb, "SCALE", 0.1)
    monkeypatch.setattr(rb, "_SLOW", {})
    return monkeypatch


def _waited(key, budget=6.0):
    t, done = time.monotonic(), threading.Event()
    try:
        rb.run(key, lambda: done.wait(1.5), budget)
    except rb.Pending:
        pass
    done.set()
    return time.monotonic() - t


def test_first_visitor_gets_the_saved_copy_quickly(clean_budget):
    mp = clean_budget
    mp.setattr(rb, "_busy_hours", lambda now=None: False)
    mp.setattr(rb, "_have_saved", lambda: True)
    assert _waited("imp-a") < 0.35                      # 1.2 秒 ×0.1，不是 6 秒 ×0.1
    mp.setattr(rb, "_have_saved", lambda: False)
    assert _waited("imp-b") > 0.55                      # 沒有上一份可給：照舊等滿
    mp.setattr(rb, "_have_saved", lambda: True)
    mp.setattr(rb, "_busy_hours", lambda now=None: True)
    assert _waited("imp-c") > 0.55                      # 盤中與公布時段：照舊等滿


def test_busy_hours():
    at = lambda d, h, m: rb._busy_hours(dt.datetime(2027, 1, d, h, m, tzinfo=dt.timezone(dt.timedelta(hours=8))).timestamp())
    assert at(4, 9, 0) and at(4, 15, 30) and not at(4, 8, 0) and not at(4, 20, 0) and not at(2, 10, 0)


def test_positions_never_hold_a_request_for_long(monkeypatch):
    import app as A
    import protect
    gate = threading.Event()
    monkeypatch.setattr(rb, "SCALE", 0.02)
    monkeypatch.setattr(A, "_positions_payload", lambda: gate.wait(5) and {"open": [1]})
    A._POS_CACHE.update(at=0.0, data=None)
    protect.clear_cache()
    c, t = A.app.test_client(), time.monotonic()
    try:
        r = c.get("/api/positions")
        assert r.status_code == 503 and r.get_json()["code"] == "load_pending" and time.monotonic() - t < 2
        A._POS_CACHE.update(at=time.time() - 100, data={"open": []})
        protect.clear_cache()
        assert c.get("/api/positions").status_code == 503                       # 過期的持倉不拿來充數
    finally:
        gate.set()
        for _ in range(100):
            if not rb.running("positions"):
                break
            time.sleep(0.02)
        A._POS_CACHE.update(at=0.0, data=None)
        protect.clear_cache()


def test_slow_restore_does_not_queue_everyone(monkeypatch):
    L.clear()
    n, gate = [], threading.Event()
    monkeypatch.setattr(L, "_restore", lambda: n.append(1) or gate.wait(5) or 0)
    a = threading.Thread(target=L.restore)
    a.start()
    while not n:
        time.sleep(0.01)
    t = time.monotonic()
    assert L.restore() == 0 and time.monotonic() - t < 1.5
    gate.set()
    a.join()
    L.restore()
    assert len(n) == 1                                   # 剛失敗過，15 秒內不再各試一次
    L.clear()


def test_restart_flag_is_only_set_when_really_restarting(monkeypatch):
    src = open(sj.__file__, encoding="utf-8").read()
    body = src[src.index("def job_pre_scan_restart"):]
    body = body[:body.index("\ndef ", 10)]
    assert body.count("_mark_planned_restart(_time.time())") == 1
    i = body.index("_mark_planned_restart(_time.time())")
    assert "return" not in body[i:body.index("os.kill(")] and "_mark_planned_restart(0)" in body[i:]
    sj._mark_planned_restart(5)
    assert store.get_meta("planned_restart_ts") == 5
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    sj._mark_planned_restart(6)                          # 寫不進去不影響重啟


def test_inst_rows_are_written_in_one_batch(monkeypatch):
    rows = {str(1000 + i): {"name": "測試", "foreign_net": i, "trust_net": 1, "total_net": i + 1} for i in range(1200)}
    assert store.upsert_inst_daily("2026-12-31", rows) == 1200
    assert store.upsert_inst_daily("2026-12-31", {"1000": {"foreign_net": "壞的"}}) == 0
    assert len(store.get_inst_day("2026-12-31")) == 1200


def test_health_does_not_guess_the_trading_day(monkeypatch):
    import freshness
    import health
    assert health._expected_trade_date()
    monkeypatch.setattr(freshness, "expected_date", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert health._expected_trade_date() is None


# ───────── 通知 ─────────

def test_backup_mail_is_sent_when_delivery_is_unknown(monkeypatch):
    """登記了但程式在送出前被重啟：下一次不可以當成已送達。"""
    import telegram_bot as tb
    monkeypatch.setattr(tb, "TELEGRAM_CHAT_ID", "111")
    monkeypatch.setattr(tb, "TELEGRAM_BOT_TOKEN", "t")
    mails, posts = [], []
    monkeypatch.setattr(tb, "_email_alert", lambda *a, **k: mails.append(a) or True)

    class R:
        status_code = 200
        text = "{}"

        def json(self):
            return {"ok": True, "result": {"message_id": 1}}
    monkeypatch.setattr(tb.requests, "post", lambda *a, **k: posts.append(a) or R())
    claimed = []
    real = store.claim_notice
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: claimed.append(k) or real(k, ttl))
    assert tb.send_alert("測試：送出成功", "warning", web_event=False, private=True) and len(posts) == 1
    assert tb.send_alert("測試：送出成功", "warning", web_event=False, private=True) and len(posts) == 1 and mails == []
    ok = [k for k in claimed if k.startswith("ok:")]
    assert ok
    store.release_notice(ok[0])                          # 等同「只登記、沒有收下的記號」
    assert tb.send_alert("測試：送出成功", "warning", web_event=False, private=True)
    assert len(posts) == 1 and len(mails) == 1


def test_unsent_alerts_survive_a_database_outage(monkeypatch):
    up, sent = {"ok": False}, []
    monkeypatch.setattr(sj, "_notify_owner", lambda m, *a, **k: bool(up["ok"] and (sent.append(m) or True)))
    monkeypatch.setattr(sj, "_unsent_mem", [])
    store.set_meta(sj._UNSENT, [])
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: False)
    sj._tell_owner_or_keep("甲")
    monkeypatch.setattr(store, "set_meta", real)
    sj._tell_owner_or_keep("乙")
    up["ok"] = True
    sj._resend_unsent()
    sj._resend_unsent()
    assert len(sent) == 2 and "乙" in sent[0] and "甲" in sent[1]
    assert store.get_meta(sj._UNSENT) == [] and sj._unsent_mem == []


def test_merging_both_queues_drops_nothing(monkeypatch):
    monkeypatch.setattr(sj, "_notify_owner", lambda m, *a, **k: False)
    monkeypatch.setattr(sj, "_unsent_mem", [f"記{i}" for i in range(5)])
    store.set_meta(sj._UNSENT, [f"庫{i}" for i in range(50)])
    sj._resend_unsent()
    assert len(store.get_meta(sj._UNSENT)) == 55 and sj._unsent_mem == []
    store.set_meta(sj._UNSENT, [])


def test_resend_stops_at_the_first_failure(monkeypatch):
    tries = []
    monkeypatch.setattr(sj, "_notify_owner", lambda m, *a, **k: tries.append(m) and False)
    monkeypatch.setattr(sj, "_unsent_mem", [])
    store.set_meta(sj._UNSENT, ["甲", "乙", "丙"])
    sj._resend_unsent()
    assert len(tries) == 1 and store.get_meta(sj._UNSENT) == ["甲", "乙", "丙"]
    store.set_meta(sj._UNSENT, [])


def test_vulnerability_score_needs_todays_run(monkeypatch):
    import acceptance
    import vuln_watch
    now = dt.datetime(2027, 1, 4, 9, 0, tzinfo=acceptance._TPE)
    s = {"ok": True, "part": False, "today": False, "ok_at": (now - dt.timedelta(days=3)).timestamp(), "hits": [], "high": 0, "n": 50}
    monkeypatch.setattr(vuln_watch, "summary", lambda *a, **k: s)
    f = acceptance.vuln
    r = f(now)
    assert r["status"] == "unk" and "01/01" in r["period"]


# ───────── 研究紀錄 ─────────

def test_halted_candidate_is_closed_as_unresolved(monkeypatch):
    import challenger
    import shadow
    from tests.test_challenger_1202 import _payload
    challenger.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM challenger_signals")
    with monkeypatch.context() as m:
        m.setattr(challenger, "_now", lambda: dt.datetime(2026, 6, 3, 18, 0, tzinfo=challenger.TPE))
        ok, _, err = challenger.validate(_payload(asof_bar_date="2026-06-03"), latest_date="2026-06-03")
    assert err is None
    challenger.save(ok)
    old = [{"bar_date": "2026-06-03", "open": 2270, "high": 2290, "low": 2260, "close": 2280}]
    monkeypatch.setattr(shadow, "_load_bars", lambda tickers, since: {t: old for t in tickers})
    out = challenger.resolve_pending()
    assert out["no_new_bars"] == len(ok) and out["final"] == 0
    with store._conn() as conn:
        assert {r[0] for r in conn.execute("SELECT status FROM challenger_signals").fetchall()} == {"unresolved"}
        conn.execute("DELETE FROM challenger_signals")


def test_only_date_split_results_get_a_rank(monkeypatch):
    import learning_model as lm
    monkeypatch.setattr(lm, "_rows", lambda direction="buy": _synth_rows_dated(n=800, days=120))
    real, n = lm._primary_eval, []

    def one_falls_back(*a, **k):
        ev = real(*a, **k)
        n.append(1)
        return {**ev, "eval_method": "time_series_walkforward", "model_auc": 0.99} if len(n) == 1 else ev
    monkeypatch.setattr(lm, "_primary_eval", one_falls_back)
    L_ = lm.run_competition()["entries"]
    assert L_[-1]["rank"] is None and L_[-1]["model_auc"] == 0.99        # 數字最高也不給名次，排在最後
    assert [e["rank"] for e in L_[:-1]] == list(range(1, len(L_)))
