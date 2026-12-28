"""2026-12-17 站主核准「這 4 項通通都去修正，包含 AI 財報、AI 盤前盤後報告」：

1. 盤中安全網 11:06 誤報：00764B（債券 ETF）成交稀疏但單筆量大，被「活躍股成交時間落後 10 分鐘」關卡整檔不收。
2. MIS、富果都抓不到時，安全網改用最近一輪盤中快照已過關卡的備援價（鉅亨／Yahoo 股市／富果），並標來源。
3. 資料來源「連續失敗」告警（source_watch）：AI 報告連續規則版、MIS 整批 0 檔、VIX、期交所、FRED、停班查詢。
4. AI 報告：Gemini 改低思考量（避免 90 秒逾時與截斷）；個股 AI 財報存了規則版後可以重新產生。
"""
import time
import types
from datetime import datetime

import pytest

import realtime as rt
import source_watch as sw


# ───────── 1. 稀疏成交不套活躍股落後關卡 ─────────
def _at(h, m, s=0):
    return datetime(2026, 12, 17, h, m, s, tzinfo=rt.TZ)


def test_bond_etf_not_treated_as_active_stock():
    q = {"code": "00764B", "volume_lots": 2951, "time": "10:39:46", "date": "2026-12-17"}
    assert rt._row_fresh(q, _at(11, 6)) is True          # 原本 27 分鐘沒新成交 → 不收


def test_low_trade_rate_not_active():
    q = {"code": "1234", "volume_lots": 3000, "trades": 12, "time": "10:00:00"}   # 60 分鐘 12 筆＝每分鐘 0.2 筆
    assert rt._row_fresh(q, _at(11, 0)) is True


def test_frozen_feed_does_not_become_sparse():
    """12/17 審查：富果停在 09:20（250 筆）的舊快取，到 10:30 不可因「累計筆數少」被放行。"""
    q = {"code": "1234", "volume_lots": 800, "trades": 250, "time": "09:20:00"}
    assert rt._row_fresh(q, _at(10, 30)) is False


def test_active_stock_still_rejected_when_lagging():
    q = {"code": "2330", "volume_lots": 30000, "trades": 9000, "time": "10:00:00"}
    assert rt._row_fresh(q, _at(11, 0)) is False
    q2 = {"code": "2330", "volume_lots": 30000, "time": "10:00:00"}   # 沒有筆數資料：維持原規則
    assert rt._row_fresh(q2, _at(11, 0)) is False


def test_stale_batch_ignores_sparse_traders():
    rows = {f"00{700 + i}B": {"volume_lots": 900, "time": "09:10:00", "date": "2026-12-17"} for i in range(8)}
    assert rt._stale_batch(rows, _at(11, 0), "2026-12-17") is None


def test_fugle_parse_keeps_trade_count():
    src = __import__("inspect").getsource(rt)
    assert '"trades": _int_or_none((j.get("total") or {}).get("transaction"))' in src


# ───────── 2. 安全網用快照備援價 ─────────
def _snap(age=60, rows=None, key="quotes_yahoo"):
    now = time.time()
    return {"at": now - age + 30, "started_at": now - age, "secs": 30, key: rows or {}}


def _setup_fp(monkeypatch, snap, now=_at(11, 0)):
    import stock_universe
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs: {})
    monkeypatch.setattr(rt, "fetch_fugle", lambda c: None)
    monkeypatch.setattr(rt, "now_tpe", lambda: now)
    monkeypatch.setattr(rt, "_known_closed_day", lambda n: False)
    monkeypatch.setattr(rt, "_trading_day_open", lambda n: True)
    monkeypatch.setattr(rt, "_demoted", lambda k: False)
    monkeypatch.setattr(stock_universe, "_get_live_snapshot", lambda: snap)


def test_fresh_prices_falls_back_to_snapshot_backup(monkeypatch):
    rows = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-17"]}
    _setup_fp(monkeypatch, _snap(rows=rows))
    out = rt.fresh_prices([("2330", None)])
    assert out["prices"] == {"2330": 1050.0}
    assert out["sources"]["2330"] == {"src": "yahoo", "time": "10:58:30"}
    assert "2330" not in out["reasons"]


def test_fresh_prices_snapshot_too_old_not_used(monkeypatch):
    rows = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-17"]}
    _setup_fp(monkeypatch, _snap(age=rt._SNAP_FB_MAX_AGE + 30, rows=rows))
    out = rt.fresh_prices([("2330", None)])
    assert out["prices"] == {} and out["reasons"]["2330"] == "source_missing"


def test_fresh_prices_snapshot_row_wrong_day_or_old_trade_rejected(monkeypatch):
    rows = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-16"],     # 昨天
            "2317": [200.0, 199.0, 30000, "10:30:00", "2026-12-17"],       # 活躍股 30 分鐘前
            "00764B": [27.53, 27.5, 2951, "10:39:46", "2026-12-17"]}       # 債券 ETF：稀疏成交照收
    _setup_fp(monkeypatch, _snap(rows=rows))
    out = rt.fresh_prices([("2330", None), ("2317", None), ("00764B", "OTC")])
    assert out["prices"] == {"00764B": 27.53}


def test_fresh_prices_no_trade_from_mis_not_backfilled(monkeypatch):
    rows = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-17"]}
    _setup_fp(monkeypatch, _snap(rows=rows))
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs: {"2330": {"code": "2330", "price": None, "date": "2026-12-17", "vol_zero": True}})
    out = rt.fresh_prices([("2330", None)])
    assert out["prices"] == {} and out["reasons"]["2330"] == "no_trade"


def test_fresh_prices_prefers_cnyes_then_yahoo(monkeypatch):
    snap = _snap(rows={"2330": [1049.0, 1040.0, 25000, "10:58:00", "2026-12-17"]}, key="quotes_yahoo")
    snap["quotes_cnyes"] = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-17"]}
    _setup_fp(monkeypatch, snap)
    out = rt.fresh_prices([("2330", None)])
    assert out["prices"]["2330"] == 1050.0 and out["sources"]["2330"]["src"] == "cnyes"


def test_fresh_prices_skips_demoted_source(monkeypatch):
    rows = {"2330": [1050.0, 1040.0, 25000, "10:58:30", "2026-12-17"]}
    _setup_fp(monkeypatch, _snap(rows=rows))
    monkeypatch.setattr(rt, "_demoted", lambda k: k == "yahoo")
    assert rt.fresh_prices([("2330", None)])["prices"] == {}


def test_safety_net_alert_names_backup_source():
    import scanner
    src = __import__("inspect").getsource(scanner)
    assert "價格來源：" in src and "_src_note" in src


# ───────── 3. 連續失敗告警 ─────────
@pytest.fixture
def sent(monkeypatch):
    import scheduled_jobs as sj
    sw._reset_for_tests()
    got = []
    monkeypatch.setattr(sj, "_alert_once", lambda key, msg, level="error", ttl_sec=1800, private=False, **k: got.append(("bad", key, msg, private)) or True)
    monkeypatch.setattr(sj, "_notify_owner", lambda msg, level="info", private=False: got.append(("ok", None, msg, private)) or True)
    yield got
    sw._reset_for_tests()


def test_watch_alerts_once_at_threshold_then_recovers(sent):
    sw.outcome("ai_report", False, "盤前重試後仍是規則版")
    assert sent == []                                    # 門檻 2
    sw.outcome("ai_report", False, "盤後重試後仍是規則版")
    assert len(sent) == 1 and sent[0][0] == "bad" and sent[0][1] == "srcwatch:ai_report" and sent[0][3] is True
    assert "連續 2 次" in sent[0][2] and "GROQ_API_KEY" in sent[0][2]
    sw.outcome("ai_report", False)
    assert len(sent) == 1                                # 不重複通知
    sw.outcome("ai_report", True)
    assert sent[-1][0] == "ok" and "已恢復" in sent[-1][2]
    sw.outcome("ai_report", True)
    assert len(sent) == 2


def test_watch_success_resets_count(sent):
    sw.outcome("mis_snapshot", False)
    sw.outcome("mis_snapshot", False)
    sw.outcome("mis_snapshot", True)
    sw.outcome("mis_snapshot", False)
    sw.outcome("mis_snapshot", False)
    assert sent == []                                    # 門檻 3，中間成功過就重算


def test_watch_unknown_key_ignored(sent):
    for _ in range(5):
        sw.outcome("nope", False)
    assert sent == []


def test_watch_message_has_no_secrets_or_urls(sent):
    for _ in range(3):
        sw.outcome("taifex", False, "期貨三大法人：OpenAPI 與網站 CSV 都沒有資料")
    assert sent and "http" not in sent[0][2]


def test_report_outcome_counts_final_rule_only(monkeypatch, sent):
    import scheduled_jobs as sj
    calls = []
    monkeypatch.setattr(sw, "outcome", lambda key, ok, detail="": calls.append((key, ok)))
    monkeypatch.setattr(sj, "_schedule_report_ai_retry_inner", lambda *a, **k: True)
    sj._schedule_report_ai_retry("premarket", {"narrative_source": "rule", "date": "2026-12-18"}, 0)
    assert calls == []                                   # 還會重試：先不計
    monkeypatch.setattr(sj, "_schedule_report_ai_retry_inner", lambda *a, **k: None)
    sj._schedule_report_ai_retry("premarket", {"narrative_source": "rule", "date": "2026-12-18"}, 2)
    sj._schedule_report_ai_retry("postmarket", {"narrative_source": "ai", "date": "2026-12-18"}, 1)
    assert calls == [("ai_report", False), ("ai_report", True)]


def test_hooks_present_in_sources():
    import inspect
    import data_fetcher, econ_calendar, scheduled_jobs, taifex
    assert 'outcome("vix"' in inspect.getsource(data_fetcher)
    assert '_dgpa_watch(False' in inspect.getsource(data_fetcher._dgpa_check)
    assert 'outcome("econ_us"' in inspect.getsource(econ_calendar)
    # 12/25：判定移到 FinMind 補位之後（taifex._watch_outcome），get_taifex 每次刷新都會呼叫它
    assert '_watch_outcome(f, v)' in inspect.getsource(taifex.get_taifex)
    assert 'outcome("taifex"' in inspect.getsource(taifex._watch_outcome)
    assert 'outcome("mis_snapshot"' in inspect.getsource(scheduled_jobs._take_snapshot)


# ───────── 4. AI 報告 ─────────
def test_gemini_requests_low_thinking(monkeypatch):
    import llm
    llm._GEMINI_NO_THINK_CFG.clear()
    monkeypatch.delenv("GEMINI_THINKING", raising=False)
    assert llm._gemini_thinking_cfg("gemini-3.8-flash") == {"thinkingLevel": "low"}
    assert llm._gemini_thinking_cfg("gemini-2.5-flash") == {"thinkingBudget": 1024}
    assert llm._gemini_thinking_cfg("gemini-2.0-flash") is None
    monkeypatch.setenv("GEMINI_THINKING", "off")
    assert llm._gemini_thinking_cfg("gemini-3.8-flash") is None


def test_gemini_retries_without_thinking_cfg_on_400(monkeypatch):
    import requests
    import llm
    llm._GEMINI_NO_THINK_CFG.clear()
    monkeypatch.delenv("GEMINI_THINKING", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(json)
        if "thinkingConfig" in json["generationConfig"]:
            return types.SimpleNamespace(status_code=400, text='{"error":{"message":"thinking_level is not supported"}}')
        return types.SimpleNamespace(status_code=200, text="", json=lambda: {
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "報告內容"}]}}], "usageMetadata": {}})
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(llm, "_record_usage", lambda *a, **k: None)
    text, _rm, _tr = llm._gemini_once("gemini-3.8-flash", "sys", "user", 16000, 30)
    assert text == "報告內容" and len(bodies) == 2
    assert bodies[0]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "gemini-3.8-flash" in llm._GEMINI_NO_THINK_CFG
    llm._GEMINI_NO_THINK_CFG.clear()


def test_stock_report_rebuilds_when_cached_rule():
    import inspect
    import app
    src = inspect.getsource(app.api_stock_report)
    assert 'rep.get("narrative_source") != "ai"' in src and "rep = None" in src


# ───────── 12/17 審查修正 ─────────
def test_watch_deduped_alert_does_not_trigger_recovery(monkeypatch):
    """6 小時去重擋下的故障告警不算已通知，之後也不發「已恢復」。"""
    import scheduled_jobs as sj
    sw._reset_for_tests()
    got = []
    monkeypatch.setattr(sj, "_alert_once", lambda *a, **k: got.append("bad") and False)
    monkeypatch.setattr(sj, "_notify_owner", lambda *a, **k: got.append("ok") or True)
    for _ in range(3):
        sw.outcome("ai_report", False)
    sw.outcome("ai_report", True)
    assert got == ["bad"]                                # 只試發一次，被擋下後不補發恢復


def test_watch_mis_recovery_needs_consecutive_successes(sent):
    for _ in range(3):
        sw.outcome("mis_snapshot", False)
    assert len(sent) == 1
    sw.outcome("mis_snapshot", True)
    sw.outcome("mis_snapshot", True)
    sw.outcome("mis_snapshot", False)                    # 時有時無：不算恢復、也不重發故障
    sw.outcome("mis_snapshot", True)
    sw.outcome("mis_snapshot", True)
    assert len(sent) == 1
    sw.outcome("mis_snapshot", True)                     # 連續 3 次成功才算恢復
    assert len(sent) == 2 and sent[-1][0] == "ok"


def test_watch_recovery_releases_dedupe(monkeypatch, sent):
    from state_store import store
    rel = []
    monkeypatch.setattr(store, "release_notice", lambda k: rel.append(k))
    sw.outcome("vix", False)
    sw.outcome("vix", False)
    sw.outcome("vix", True)
    assert rel == ["alert:srcwatch:vix"]


def test_watch_since_shows_date_when_not_today(sent):
    sw.outcome("vix", False)
    with sw._lock:
        sw._state["vix"]["since"] = time.time() - 2 * 86400
    sw.outcome("vix", False)
    assert "/" in sent[0][2].split("起")[0]


def test_snapshot_watch_judges_what_users_get_1224():
    """2026-12-24 站主指示：看使用者實際拿到的資料（MIS＋已核對備援的股票今日涵蓋率），不再只看 MIS。"""
    import scheduled_jobs as sj
    assert 'outcome("mis_snapshot", _ok_users' in __import__("inspect").getsource(sj._take_snapshot)
    # 12/23 10:30 實際一輪：MIS 少、備援補到 91%：不算失敗
    assert sj._snapshot_users_ok({"n_ok": 2097, "coverage": 0.9138, "n_mis_today": 300, "n_yahoo": 1638})[0]
    ok, why = sj._snapshot_users_ok({"n_ok": 400, "coverage": 0.17, "n_mis_today": 0, "n_yahoo": 400, "mis_skipped": True})
    assert not ok and "17%" in why and "Yahoo 400" in why and "暫停中" in why
    assert not sj._snapshot_users_ok({"n_ok": 0, "coverage": None})[0]


def test_report_retry_give_up_paths_report_failure(monkeypatch):
    import scheduled_jobs as sj
    import reports
    calls = []
    monkeypatch.setattr(sw, "outcome", lambda key, ok, detail="": calls.append((key, ok)))
    today = sj.datetime.now(sj.TZ_TAIPEI).strftime("%Y-%m-%d")
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: {"narrative_source": "rule", "date": date})
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d: True)
    sj._report_ai_retry("premarket", today, 1)
    assert calls == [("ai_report", False)]
    calls.clear()
    monkeypatch.setattr(sj, "_past_deadline", lambda kind, d: False)
    monkeypatch.setattr(sj, "_report_seconds_left", lambda kind, d: 10 ** 6)
    monkeypatch.setattr(sj, "_build_report_for_push", lambda kind: (_ for _ in ()).throw(RuntimeError("x")))
    sj._report_ai_retry("premarket", today, 1)
    assert calls == [("ai_report", False)]


def test_llm_complete_budget_stops_trying(monkeypatch):
    """2026-12-20：個股 AI 財報在網頁請求當下產生，整體時間上限用完就不再改試下一家。"""
    import llm
    seen = []
    monkeypatch.setattr(llm, "_candidates", lambda: ["gemini", "groq"])
    monkeypatch.setattr(llm, "_gemini", lambda *a, **k: seen.append(("gemini", k.get("budget_sec"))) or None)
    monkeypatch.setattr(llm, "_groq", lambda *a, **k: seen.append(("groq", a[3])) or "ok")
    assert llm.complete("s", "u", budget_sec=100) == "ok"
    assert seen[0][0] == "gemini" and 99 <= seen[0][1] <= 100 and seen[1][0] == "groq" and seen[1][1] <= 100
    seen.clear()
    assert llm.complete("s", "u", budget_sec=5) is None and seen == []   # 不到最低嘗試秒數：一家都不試


def test_stock_report_uses_budget():
    import inspect, reports
    assert "budget_sec=100" in inspect.getsource(reports)
