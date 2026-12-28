"""2026-12-03 五大面向稽核（速度、資料來源）回歸測試。
速度：同一份資料同時只抓一次（single-flight）、公開 API 短暫共用結果；資料來源：200 非 JSON 記失敗、
備援價日期不明不採用、缺值不當 0、定案日 K 不被後一輪不完整資料蓋掉、上櫃月營收單邊失敗補 MOPS。
都不影響選股評分與門檻。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import threading
import time

import pytest


# ── 速度：處置／注意名單 ──
def test_blacklist_refresh_single_flight_and_serves_stale(monkeypatch):
    import stock_universe as su
    calls = []
    gate = threading.Event()

    def slow_fetch():
        calls.append(1)
        gate.wait(2)
        return {"9999"}
    monkeypatch.setattr(su, "_fetch_disposal_and_attention_codes", slow_fetch)
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"1111"})
    monkeypatch.setattr(su, "_blacklist_refreshed_at", time.time() - su._BLACKLIST_TTL - 5)
    t0 = time.time()
    for _ in range(5):                                 # 網頁請求：有舊名單 → 立刻返回、背景只開一條更新
        su._refresh_blacklist_if_stale()
    assert time.time() - t0 < 0.5
    assert su.BLACKLIST_CODES == {"1111"}
    gate.set()
    for _ in range(50):
        if su.BLACKLIST_CODES == {"9999"}:
            break
        time.sleep(0.02)
    assert su.BLACKLIST_CODES == {"9999"} and len(calls) == 1


def test_blacklist_scan_waits_for_fresh(monkeypatch):
    import stock_universe as su
    monkeypatch.setattr(su, "_fetch_disposal_and_attention_codes", lambda: {"8888"})
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"1111"})
    monkeypatch.setattr(su, "_blacklist_refreshed_at", time.time() - su._BLACKLIST_TTL - 5)
    su._refresh_blacklist_if_stale(sync=True)          # 掃描：同步等到最新名單
    assert su.BLACKLIST_CODES == {"8888"}


def test_blacklist_too_old_is_not_served_stale(monkeypatch):
    import stock_universe as su
    monkeypatch.setattr(su, "_fetch_disposal_and_attention_codes", lambda: {"7777"})
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"1111"})
    monkeypatch.setattr(su, "_blacklist_refreshed_at", time.time() - su._BLACKLIST_STALE_OK - 5)
    su._refresh_blacklist_if_stale()                   # 舊名單超過 1 小時：網頁請求也同步更新
    assert su.BLACKLIST_CODES == {"7777"}


# ── 速度：市場旗標 ──
def test_get_flags_single_flight(monkeypatch):
    import market_extras as me
    n = []
    gate = threading.Event()

    def build():
        n.append(1)
        gate.wait(2)
        return {"errors": [], "halt": {}, "altered": [], "margin_stop": {}, "no_limit": [], "daytrade_ok": [],
                "sbl_avail": {}, "otc_disposal": {}, "otc_attention": {}}
    monkeypatch.setattr(me, "build_flags", build)
    monkeypatch.setattr(me, "_save_last_good", lambda v: None)
    me._cache["v"], me._cache["ts"] = {"old": True, "errors": []}, time.time() - me._TTL - 5
    out = []
    ts = [threading.Thread(target=lambda: out.append(me.get_flags())) for _ in range(6)]
    [t.start() for t in ts]
    time.sleep(0.3)
    assert sum(1 for v in out if v.get("old")) == 5    # 其他 5 個請求不等，直接用舊資料
    gate.set()
    [t.join() for t in ts]
    assert len(n) == 1                                  # 只抓一輪
    me._cache["v"], me._cache["ts"] = None, 0.0


# ── 速度：公開 API 共用結果 ──
def test_shared_cache_reuses_success_and_skips_errors(monkeypatch):
    import app as A
    calls = []

    @A._shared_cache(30)
    def _t_ok():
        calls.append(1)
        return A.jsonify({"n": len(calls)})

    @A._shared_cache(30)
    def _t_err():
        calls.append(2)
        return A.jsonify({"error": "x"}), 500

    with A.app.test_request_context("/"):
        assert _t_ok().get_json() == {"n": 1}
        assert _t_ok().get_json() == {"n": 1}           # 30 秒內共用
        _t_err(); _t_err()
    assert calls == [1, 2, 2]                           # 失敗不快取
    with A.app.test_request_context("/?market=TSE"):
        assert _t_ok().get_json() == {"n": 4}           # 不同查詢參數各自一份，不互相借用
    A._RESP_CACHE.clear()


def test_public_endpoints_use_shared_cache_but_member_ones_do_not():
    import inspect
    import app as A
    src = app_source()
    for fn in ("api_market_breadth", "api_market_rankings", "api_public_summary", "api_material_news", "api_learning"):
        i = src.index(f"def {fn}(")
        assert "@_shared_cache(" in src[i - 200:i], fn
    for fn in ("api_positions",):                       # 內容依身分不同的端點不可共用
        i = src.index(f"def {fn}(")
        assert "@_shared_cache(" not in src[i - 200:i], fn


# ── 資料來源：證交所主站 200 非 JSON ──
def test_source_health_marks_200_non_json_as_failure():
    import source_health as sh
    url = "https://unit-test-host.example/x"
    sh.record(url, True, 10, 200)
    sh.mark_bad_content(url, "HTTP 200 但回應不是 JSON")
    h = sh._hosts[sh._host_of(url)]
    assert h["ring"][-1] == 0 and "JSON" in h["last_err"]
    sh._hosts.pop(sh._host_of(url), None)


def test_twse_http_non_json_reports_bad_content(monkeypatch):
    import twse_http as th
    import source_health as sh
    bad = []
    monkeypatch.setattr(sh, "mark_bad_content", lambda url, why: bad.append(url))
    monkeypatch.setattr(th, "_down_until", 0.0)

    class R:
        def __init__(self, ok): self.status_code, self._ok = 200, ok
        def json(self):
            if not self._ok:
                raise ValueError("no json")
            return {"stat": "OK"}
    monkeypatch.setattr(th.requests, "get", lambda url, **k: R("wwwc" in url))
    r = th.get("https://www.twse.com.tw/exchangeReport/MI_MARGN?response=json")
    assert r.json() == {"stat": "OK"} and bad and "www.twse.com.tw" in bad[0]


# ── 資料來源：富果備援價日期 ──
def test_fresh_prices_rejects_fugle_without_today_date(monkeypatch):
    import realtime as rt
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs: {})
    monkeypatch.setattr(rt, "fetch_fugle", lambda c: {"code": c, "price": 100.0, "date": None})
    out = rt.fresh_prices([("2330", "TSE")])
    assert "2330" not in out["prices"]


# ── 資料來源：融資前日餘額缺漏 ──
def test_margin_prev_zero_is_none_not_zero(monkeypatch):
    import data_fetcher as df
    src = __import__("inspect").getsource(df.fetch_margin_change)
    assert "if prev_bal else None" in src


# ── 資料來源：櫃買指數取不到時不顯示 0 ──
def test_tpex_index_missing_is_none(monkeypatch):
    import data_fetcher as df
    src = __import__("inspect").getsource(df.fetch_market_index)
    assert '"price": None, "prev": None, "chg": None' in src


# ── 資料來源：上櫃月營收單邊失敗補 MOPS ──
def test_revenue_cold_start_one_side_failure_backfills_from_mops(monkeypatch):
    import fundamentals as f
    f._cache.pop("monthly_revenue", None)
    f._REV_FAIL_UNTIL[0] = 0.0
    exp = f.expected_revenue_period()
    monkeypatch.setattr(f, "_fetch_twse_monthly_revenue",
                        lambda: {"2330": {"yoy_pct": 10, "period": exp, "source": "twse_openapi"}})
    monkeypatch.setattr(f, "_fetch_tpex_monthly_revenue", lambda: {})          # 上櫃失敗、無舊資料
    monkeypatch.setattr(f, "_fetch_mops_period", lambda per: {
        "6488": {"yoy_pct": 5, "period": per, "source": "mops_otc"},
        "2330": {"yoy_pct": 99, "period": per, "source": "mops_sii"}})
    out = f.fetch_monthly_revenue_map(force=True)
    assert out["6488"]["source"] == "mops_otc"          # 上櫃由 MOPS 補上
    assert out["2330"]["yoy_pct"] == 10                 # 上市維持 OpenAPI，不被 MOPS 蓋掉
    f._cache.pop("monthly_revenue", None)


# ── 資料來源：定案日 K 不被後一輪不完整資料蓋掉 ──
def test_day_bars_merge_keeps_earlier_complete_round(monkeypatch):
    import app as A
    import realtime as rt
    from datetime import datetime
    saved = {}

    class _S:
        def get_meta(self, k, d=None): return saved.get(k, d)
        def read_meta(self, k): return ("ok", saved[k]) if k in saved else ("missing", None)
        def set_meta(self, k, v): saved[k] = v
    import state_store
    monkeypatch.setattr(state_store, "store", _S())
    now = datetime(2026, 12, 3, 13, 40, tzinfo=rt.TZ)
    monkeypatch.setattr(rt, "now_tpe", lambda: now)
    monkeypatch.setattr(rt, "quality_check", lambda q, u: {})
    import stock_universe as su
    monkeypatch.setattr(su, "build_full_universe", lambda: [])
    T = "2026-12-03"

    def snap(quotes):
        return {"quotes": quotes, "n_ok": len(quotes), "n_req": 3, "at": "x", "secs": 1, "indices": {}}
    full = {c: [10, 9, 100, "13:30:00", T, None, None, 10, 11, 9] for c in ("A", "B", "C")}
    monkeypatch.setattr(rt, "snapshot", lambda u: snap(full))
    A._take_snapshot(save_live=False, save_bars=True)
    assert set(saved["day_bars_mis"]["bars"]) == {"A", "B", "C"}
    part = {"B": [10, 9, 120, "13:30:00", T, None, None, 10, 11, 9]}       # 後一輪被限流，只拿到 1 檔
    monkeypatch.setattr(rt, "snapshot", lambda u: snap(part))
    A._take_snapshot(save_live=False, save_bars=True)
    bars = saved["day_bars_mis"]["bars"]
    assert set(bars) == {"A", "B", "C"}                 # 前一輪完整資料保留
    assert bars["B"][4] == 120 and bars["A"][4] == 100  # 這一輪有拿到的覆蓋，其他保留
    saved.clear()
    novol = {c: [10, 9, None if c == "A" else 50, "13:30:00", T, None, None, 10, 11, 9] for c in "ABCDEFGHIJ"}
    monkeypatch.setattr(rt, "snapshot", lambda u: snap(novol))
    A._take_snapshot(save_live=False, save_bars=True)
    assert "A" not in saved["day_bars_mis"]["bars"]     # 成交量缺值不存成 0 張


# ── 審查補強：舊旗標超過 1 小時不直接沿用；single-flight 等待有上限；AI 財報不佔共用重運算名額 ──
def test_get_flags_too_old_stale_waits_for_fresh(monkeypatch):
    import market_extras as me
    monkeypatch.setattr(me, "build_flags", lambda: {"errors": [], "fresh": True})
    monkeypatch.setattr(me, "_save_last_good", lambda v: None)
    me._cache["v"], me._cache["ts"] = {"old": True, "errors": []}, time.time() - 3700
    assert me._build_lock.acquire(blocking=False)
    out = []
    t = threading.Thread(target=lambda: out.append(me.get_flags()))
    t.start(); time.sleep(0.3)
    assert not out                                        # 舊資料太舊：排隊等，不拿前一晚的名單
    me._build_lock.release(); t.join(5)
    assert out and out[0].get("fresh")
    me._cache["v"], me._cache["ts"] = None, 0.0


def test_single_flight_wait_is_bounded():
    import data_fetcher as df
    lk = df._sf_lock("unit-test-key")
    lk.acquire()
    try:
        t0 = time.time()
        with df._sf_hold("unit-test-key", timeout=0.2) as held:
            assert held is False
        assert time.time() - t0 < 1.0
    finally:
        lk.release()


def test_stock_report_not_in_shared_heavy_pool():
    import protect
    assert not any(p.startswith("/api/stock_report") for p in protect._HEAVY)
