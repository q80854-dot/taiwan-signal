"""2026-12-16 系統審查（後端）：
1. 自選股警示單輪超過 10 則：處置／暫停交易（fail）優先推送，其餘寫通知中心並送摘要，不再靜默遺失。
2. 自選股重大訊息單輪超過 10 則：通知中心全部寫入（上限 50），Telegram 前 10 則＋摘要。
3. 未預期錯誤告警以路由樣板去重、每小時上限、背景送出。
4. 健檢讀 DB 失敗時沿用上一次狀態，不讓 6 小時節流歸零。
"""
import threading

import pytest

import app as app_module
import health
import market_extras as mx
import scheduled_jobs
import state_store
from state_store import store


def _sync_threads(monkeypatch):
    """把背景執行緒改成同步執行，方便斷言。"""
    class _T:
        def __init__(self, target=None, daemon=None, name=None, args=(), kwargs=None):
            self._t, self._a, self._k = target, args, kwargs or {}
        def start(self):
            self._t(*self._a, **self._k)
    monkeypatch.setattr(app_module.threading, "Thread", _T)


def test_watch_flags_fail_first_and_overflow_summary(monkeypatch):
    sent, ev = [], []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    monkeypatch.setattr(store, "add_event", lambda *a, **k: ev.append(a))
    # 11 檔注意股（代號小）＋1 檔處置股（代號最大）：原本處置股會被擠出前 10 則
    att = {f"90{i:02d}": {"name": f"注{i}", "period": "2026-12-16", "reason": "漲幅異常"} for i in range(11)}
    fx = {"date": "2026-12-16", "twse_disposal": {}, "twse_attention": {}}
    monkeypatch.setattr(mx, "get_flags", lambda force=False: fx)
    codes = set(att) | {"9999"}
    old = (store.get_meta("watch_flags_seen"), store.get_meta("watch_flags_seeded"))
    try:
        store.set_meta("watch_flags_seen", [])
        store.set_meta("watch_flags_seeded", {"at": "x", "n": 0})
        fx["twse_attention"] = att
        fx["twse_disposal"] = {"9999": {"name": "處", "period": "115/12/16～115/12/29", "reason": "連續三次",
                                        "measures": "第一次處置"}}
        app_module._watch_flag_alerts(codes, fx)
        assert sent[0].startswith("🚨") and "（9999）" in sent[0]          # fail 優先
        assert len(ev) == 12                                               # 12 則全部進通知中心
        assert len(sent) == 11 and "另有 2 則自選股警示" in sent[-1]          # 10 則逐則＋1 則摘要
    finally:
        store.set_meta("watch_flags_seen", old[0])
        store.set_meta("watch_flags_seeded", old[1])


def test_watch_flags_one_bad_item_does_not_drop_rest(monkeypatch):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    calls = {"n": 0}

    def _add(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db")
    monkeypatch.setattr(store, "add_event", _add)
    fx = {"date": "2026-12-16", "twse_disposal": {},
          "twse_attention": {"9001": {"name": "a", "reason": "r"}, "9002": {"name": "b", "reason": "r"}}}
    old = (store.get_meta("watch_flags_seen"), store.get_meta("watch_flags_seeded"))
    try:
        store.set_meta("watch_flags_seen", [])
        store.set_meta("watch_flags_seeded", {"at": "x", "n": 0})
        app_module._watch_flag_alerts({"9001", "9002"}, fx)
        assert len(sent) == 1 and "（9002）" in sent[0]                     # 第一則失敗不影響第二則
    finally:
        store.set_meta("watch_flags_seen", old[0])
        store.set_meta("watch_flags_seeded", old[1])


def test_overflow_note_only_when_over_cap(monkeypatch):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append((msg, k)))
    app_module._watch_overflow_note(10, "自選股重大訊息")
    assert sent == []
    app_module._watch_overflow_note(60, "自選股重大訊息")
    assert "另有 50 則" in sent[0][0] and "通知中心已列出 50 則" in sent[0][0] and "共 60 則" in sent[0][0]
    assert sent[0][1].get("private") is True                               # 只給站主


def test_unhandled_error_alert_dedup_by_rule(monkeypatch):
    _sync_threads(monkeypatch)
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    monkeypatch.setattr(app_module, "_ERR_ALERT", {})

    for code in ("1101.TW", "2330.TW", "2454.TW", "3008.TW"):
        with app_module.app.test_request_context(f"/api/instruments/{code}"):
            body, status = app_module._unhandled(ValueError("boom"))
            assert status == 500
    assert len(sent) == 1                                                  # 換參數不算新事件
    assert len(app_module._ERR_ALERT) == 1


def test_unhandled_error_alert_hourly_cap(monkeypatch):
    _sync_threads(monkeypatch)
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg))
    import time as _t
    now = _t.time()
    monkeypatch.setattr(app_module, "_ERR_ALERT",
                        {f"GET /x{i} E": now - 10 for i in range(app_module._ERR_ALERT_HOURLY)})

    with app_module.app.test_request_context("/api/calendar"):
        app_module._unhandled(KeyError("k"))
    assert sent == []                                                      # 已達每小時上限


class _FlakyMem:
    def __init__(self):
        self.box, self.fail_read = {}, False
    def read_meta(self, k):
        if self.fail_read:
            return ("error", None)
        return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, default=None): return self.box.get(k, default)
    def set_meta(self, k, v):
        if self.fail_read:
            return False
        self.box[k] = v
        return True
    def claim_notice(self, k, ttl): return True


def test_health_watch_keeps_throttle_when_db_read_fails(monkeypatch):
    mem = _FlakyMem()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(scheduled_jobs, "_HEALTH_WATCH_LAST", {})
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    items = [{"name": "資料庫", "status": "fail", "detail": "連線逾時"}]
    monkeypatch.setattr(health, "run_health",
                        lambda: {"verdict": "fail", "counts": {"fail": 1}, "sections": [{"title": "x", "items": items}]})
    app_module.job_health_watch()
    assert len(alerts) == 1
    mem.fail_read = True                                                   # DB 故障：讀不到上一份狀態
    app_module.job_health_watch()
    app_module.job_health_watch()
    assert len(alerts) == 1                                                # 不重複告警


# ── 12/16 系統審查（抓取速度）──────────────────────────────────────────────

def test_tpex_index_cached_by_date_and_negative_cache(monkeypatch):
    import data_fetcher as D
    from datetime import datetime, timedelta, timezone
    today = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")
    calls = []
    monkeypatch.setattr(D, "_fetch_tpex_uncached", lambda: calls.append(1) or {"price": 300.0, "date": today})
    D._cache.pop("tpex_index", None)
    assert D._fetch_tpex()["price"] == 300.0 and D._fetch_tpex()["date"] == today
    assert len(calls) == 1 and D._cache["tpex_index"]["ttl"] == D._TPEX_TTL_TODAY
    D._cache.pop("tpex_index", None)
    monkeypatch.setattr(D, "_fetch_tpex_uncached", lambda: calls.append(1) or None)
    assert D._fetch_tpex() is None and D._fetch_tpex() is None
    assert len(calls) == 2 and D._cache["tpex_index"]["ttl"] == D._TPEX_TTL_FAIL      # 失敗 5 分鐘內不重打
    D._cache.pop("tpex_index", None)
    monkeypatch.setattr(D, "_fetch_tpex_uncached", lambda: {"price": 299.0, "date": "2000-01-03"})
    D._fetch_tpex()
    assert D._cache["tpex_index"]["ttl"] == D._TPEX_TTL_OLD                            # 舊日期：15 分鐘後再試
    D._cache.pop("tpex_index", None)


def test_market_overview_warm_refreshes_before_ttl(monkeypatch):
    import data_fetcher as D
    import time as _t
    calls = []
    monkeypatch.setattr(D, "_fetch_market_overview_uncached", lambda: calls.append(1) or {"x": 1})
    monkeypatch.setattr(D, "_overview_ttl", lambda: 300)
    monkeypatch.setattr(scheduled_jobs, "_offhours_skip", lambda *a, **k: False)
    D._cache["market_overview"] = {"data": {"x": 0}, "ts": _t.time() - 240}
    assert D.fetch_market_overview() == {"x": 0}                       # 一般呼叫：240 秒仍新鮮
    scheduled_jobs.job_market_overview_warm()
    assert calls == [1]                                                # 預熱：超過 TTL−90 就重抓
    D._cache.pop("market_overview", None)


def test_api_market_uses_swr_not_sync_cold_fetch(monkeypatch):
    import data_fetcher as D
    import time as _t
    monkeypatch.setattr(D, "_overview_ttl", lambda: 300)
    D._cache["market_overview"] = {"data": {"twii": {"price": 1.0}, "fetched_at": "old"}, "ts": _t.time() - 400}
    queued = []
    monkeypatch.setattr(app_module, "_swr_refresh", lambda k, fn: queued.append(k) or True)
    monkeypatch.setattr(D, "fetch_market_overview", lambda *a, **k: pytest.fail("頁面不該同步冷抓"))
    r = app_module.app.test_client().get("/api/market")
    assert r.status_code == 200 and queued == ["market_overview"]
    D._cache.pop("market_overview", None)


# ── 12/16 系統審查（資料正確性：缺值不補 0）────────────────────────────────

def test_market_pack_inst_missing_category_is_none(monkeypatch):
    import finmind_data as fd
    rows = [
        {"date": "2026-12-15", "name": "Foreign_Investor", "buy": 3e10, "sell": 2e10},
        {"date": "2026-12-15", "name": "Foreign_Dealer_Self", "buy": 4e9, "sell": 1e9},
        {"date": "2026-12-15", "name": "Investment_Trust", "buy": 2e9, "sell": 1e9},
        {"date": "2026-12-15", "name": "Dealer_self", "buy": 1e9, "sell": 2e9},
        {"date": "2026-12-16", "name": "Foreign_Investor", "buy": 5e9, "sell": None},     # 缺賣出：不算
        {"date": "2026-12-16", "name": "Investment_Trust", "buy": 2e9, "sell": 1e9},
    ]

    def fake(ds, *a, **k):
        return {"ok": True, "rows": rows if ds == "TaiwanStockTotalInstitutionalInvestors" else []}
    monkeypatch.setattr(fd, "fm_get", fake)
    d = {x["date"]: x for x in fd.market_pack()["inst"]["days"]}
    # 口徑與 T86 一致：外資不含外資自營商，自營商含外資自營商
    assert d["2026-12-15"] == {"date": "2026-12-15", "foreign": 100.0, "trust": 10.0, "dealer": 20.0, "total": 130.0}
    assert d["2026-12-16"]["foreign"] is None and d["2026-12-16"]["dealer"] is None
    assert d["2026-12-16"]["trust"] == 10.0 and d["2026-12-16"]["total"] is None


def test_futures_oi_missing_is_none(monkeypatch):
    import finmind_data as fd
    rows = [{"date": "2026-12-16", "contract_date": "202612", "close": 23000, "volume": 100000, "open_interest": None,
             "trading_session": "position"}]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows})
    assert fd.futures_price()["latest"]["oi"] is None


def test_stock_inst_single_side_missing_not_counted(monkeypatch):
    import finmind
    monkeypatch.setattr(finmind, "enabled", lambda: True)
    monkeypatch.setattr(finmind, "_db_get", lambda k: None)
    finmind._cache.pop("inst2:9991", None)
    rows = [
        {"date": "2026-12-15", "name": "Foreign_Investor", "buy": 1_000_000, "sell": 0},
        {"date": "2026-12-15", "name": "Investment_Trust", "buy": 0, "sell": 0},
        {"date": "2026-12-15", "name": "Dealer_self", "buy": 0, "sell": 0},
        {"date": "2026-12-16", "name": "Foreign_Investor", "buy": None, "sell": 1_000_000},   # 缺買進：該腿不算 → 略過該日
        {"date": "2026-12-16", "name": "Investment_Trust", "buy": 0, "sell": 0},
        {"date": "2026-12-16", "name": "Dealer_self", "buy": 0, "sell": 0},
        {"date": "2026-12-14", "name": "Foreign_Investor", "buy": 1_000_000, "sell": 0},     # 自營商完全沒資料 → 略過該日
        {"date": "2026-12-14", "name": "Investment_Trust", "buy": 0, "sell": 0},
    ]
    monkeypatch.setattr(finmind, "_fetch", lambda *a, **k: rows)
    out = finmind.institutional("9991") or []
    assert [r["date"] for r in out] == ["2026-12-15"] and out[0]["foreign"] == 1000
    finmind._cache.pop("inst2:9991", None)


def test_dividend_summary_missing_cash_not_zero():
    import finmind_data as fd
    s = fd._dividend_summary([{"period": "114年", "cash": None, "stock": 1.0}])
    assert s["latest_cash"] is None and s["latest_stock"] == 1.0 and s["consecutive_cash"] == 0


def test_market_flags_reused_info_keeps_original_date(monkeypatch):
    import market_extras as me
    prev = {"date": "2026-12-15", "daytrade_ok": ["2330"], "daytrade_suspended": [], "sbl_avail": {"2330": 50000},
            "halt": {}, "altered": [], "errors": []}
    now = {"date": "2026-12-16", "daytrade_ok": [], "daytrade_suspended": [], "sbl_avail": {"2330": 60000},
           "halt": {}, "altered": [], "errors": ["當沖標的: timeout"]}
    out = me._merge_prev(now, prev)
    assert out["daytrade_ok"] == ["2330"] and out["key_dates"] == {"daytrade_ok": "2026-12-15", "daytrade_suspended": "2026-12-15"}
    assert out["sbl_avail"] == {"2330": 60000}                          # 本次成功的欄位不動、不標舊日期
    monkeypatch.setattr(me, "get_flags", lambda *a, **k: out)
    f = me.stock_flags("2330")
    assert f["data_date"] == "2026-12-16" and f["daytrade_date"] == "2026-12-15" and "sbl_date" not in f
