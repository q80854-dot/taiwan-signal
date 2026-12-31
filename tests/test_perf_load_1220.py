"""2026-12-20 載入效能稽核：外部來源卡住時，網頁端點要在合理時間內回應（新資料／照實標日期的舊資料／明確的 503）。

故障注入：把端點會呼叫的外部抓取換成「卡住 20 秒」（用 Event 擋住，測試結束時放行，不留殘餘執行緒）。
修正前：每個端點都陪著卡 20 秒以上（實機：三大法人排行 2 分鐘、加權指數走勢約 12 分鐘）。
修正後：網頁最多等數秒（req_budget），背景繼續抓；手上有舊資料就回舊資料並照實標示，沒有就回 503＋load_failed／pending。
另外驗證：同一份資料同時只抓一次（單一航班）、背景抓完後下一個請求拿到新資料、非網頁情境（排程、掃描）照舊同步。
"""
import os
import re
import threading
import time
import uuid

import pytest

import app as A
import data_fetcher as df
import members
from state_store import store
try:
    import req_budget
except ImportError:                 # 修正前沒有這個模組：測試照樣跑（量測時間），以失敗呈現修正前的行為
    req_budget = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
H = {"X-TS": "1"}
HANG = 20.0           # 注入的外部來源延遲（秒）


class Gate:
    """卡住的外部來源：呼叫後等 HANG 秒（或測試放行）。記錄呼叫次數。"""

    def __init__(self, result=None):
        self.ev = threading.Event()
        self.calls = 0
        self.result = result
        self._lk = threading.Lock()

    def fn(self, *a, **k):
        with self._lk:
            self.calls += 1
        self.ev.wait(HANG)
        r = self.result
        return r() if callable(r) else r


@pytest.fixture()
def gates():
    made = []

    def make(result=None):
        g = Gate(result)
        made.append(g)
        return g
    yield make
    for g in made:
        g.ev.set()
    for _ in range(400):                 # 等背景工作收尾（最多 20 秒），避免影響下一個測試；逾時也連不出去（conftest 全程擋外網）
        if req_budget is None or not req_budget.status()["inflight"]:
            break
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def _real_budgets(monkeypatch):
    """量測正式環境的等待上限（conftest 為既有功能測試放大了倍數；修正前的程式沒有這個屬性，raising=False）。"""
    if req_budget is not None:
        monkeypatch.setattr(req_budget, "SCALE", 1.0, raising=False)


@pytest.fixture(autouse=True)
def _clean_state():
    def _clr():
        for k in [k for k in list(df._cache) if str(k).startswith(("twse_index_ohlc_", "twse_fmtqik_full_", "inst_",
                                                                     "market_overview", "foreign_total", "official_holiday",
                                                                     "world_board"))]:
            df._cache.pop(k, None)
        for name in ("_INDEX_LAST_GOOD", "_STATS_LAST_GOOD"):
            getattr(df, name, {}).clear()
        getattr(A, "_VIEW_LAST", {}).clear()
        df._inst_stale.clear()
        df._inst_fail_until.clear() if hasattr(df, "_inst_fail_until") else None
        df._holiday_fail_until = 0.0
        A._INST_RANK_CACHE.update(t=0.0, v=None, k=None)
        A._INST_FLOW_CACHE.update(t=0, v=None)
        A._RESP_CACHE.clear()
        A._RESP_LOCKS.clear()       # 前面瀏覽器測試留下、用放大倍數在等的請求還占著同一把鎖；它自己收尾時只清自己那把
        try:
            import calendar_events as ce
            ce._cache.clear()
        except Exception:
            pass
        try:
            import fundamentals as fu
            for k in ("material_news_risk_map", "material_news_fetch_ok", "all_news_rows", "all_news_rows_ok"):
                fu._cache.pop(k, None)
        except Exception:
            pass
        try:
            import market_extras as me
            me._cache.update(ts=0.0, v=None)
        except Exception:
            pass
    _clr()
    yield
    _clr()


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    c = A.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    # 休市表：快取一份，不讓每個測試先等休市表（休市表本身另有測試）
    df._cache_set("official_holidays", {"2026-01-01"})
    return c


def timed_get(c, url, cap=HANG + 5):
    """在另一條執行緒打端點，最多等 cap 秒；回 (秒數, 回應或 None)。"""
    box = {}

    def go():
        t0 = time.time()
        box["r"] = c.get(url, headers=H)
        box["dt"] = time.time() - t0
    th = threading.Thread(target=go, daemon=True)
    t0 = time.time()
    th.start()
    th.join(cap)
    return box.get("dt", time.time() - t0), box.get("r")


# ───────────── 三大法人排行（實機 T86 被擋時單一請求 > 2 分鐘） ─────────────

def _fake_live(monkeypatch):
    import stock_universe as su
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [
        {"code": "2330", "name": "台積電", "close": 1000.0, "change_pct": 1.0, "sector": "半導體業", "quote_date": "2026-12-18"},
        {"code": "2317", "name": "鴻海", "close": 200.0, "change_pct": -1.0, "sector": "其他電子業", "quote_date": "2026-12-18"}])


def test_inst_rank_source_hang_answers_503_within_6s(cl, gates, monkeypatch):
    g = gates()
    monkeypatch.setattr(df, "fetch_institutional_flow_info", g.fn)
    monkeypatch.setattr(df, "_inst_db_latest_before", lambda d: (None, {}))
    dt, r = timed_get(cl, "/api/market/inst-rank")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 503                       # 沒有任何已存資料：明確的「暫時讀不到」，不回空榜


def test_inst_rank_source_hang_serves_stored_data_with_its_date(cl, gates, monkeypatch):
    _fake_live(monkeypatch)
    g = gates()
    monkeypatch.setattr(df, "fetch_institutional_flow_info", g.fn)
    rows = {"2330": {"name": "台積電", "foreign_net": 1200, "trust_net": 30, "total_net": 1300, "dealer_net": 70},
            "2317": {"name": "鴻海", "foreign_net": -800, "trust_net": -5, "total_net": -900, "dealer_net": -95}}
    # 已過期的同一份快取（資料與日期、來源在同一個快取項目裡）
    df._cache["inst_today"] = {"data": rows, "ts": time.time() - 7 * 3600,
                               "info": {"date": "20261217", "stale": False, "source": "twse_t86"}}
    dt, r = timed_get(cl, "/api/market/inst-rank")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 200
    j = r.get_json()
    assert j["date"] == "20261217" and j["stale"] is True          # 照實標原資料日期＋沿用
    assert j["foreign_buy"][0]["code"] == "2330"


def test_inst_rank_db_fallback_when_no_memory(cl, gates, monkeypatch):
    _fake_live(monkeypatch)
    g = gates()
    monkeypatch.setattr(df, "fetch_institutional_flow_info", g.fn)
    monkeypatch.setattr(df, "_inst_db_latest_before", lambda d: ("20261216", {
        "2330": {"name": "台積電", "foreign_net": 10, "trust_net": 1, "total_net": 12, "signal": "neutral"}}))
    dt, r = timed_get(cl, "/api/market/inst-rank")
    assert r is not None and dt < 6.0
    j = r.get_json()
    assert r.status_code == 200 and j["date"] == "20261216" and j["stale"] is True and j["source_kind"] == "db"


def test_inst_flow_web_single_flight(gates, monkeypatch):
    """同時 5 個網頁請求：背景只抓一次（不對證交所連打）。"""
    g = gates(result=lambda: ({}, dict(df._INST_NONE)))
    monkeypatch.setattr(df, "fetch_institutional_flow_info", g.fn)
    monkeypatch.setattr(df, "_inst_db_latest_before", lambda d: (None, {}))
    outs = []

    def one():
        with A.app.test_request_context("/api/market/inst-rank"):
            outs.append(df.fetch_institutional_flow_info_web(budget=0.5))
    ths = [threading.Thread(target=one) for _ in range(5)]
    [t.start() for t in ths]
    [t.join(5) for t in ths]
    assert len(outs) == 5 and g.calls == 1


def test_non_web_caller_stays_synchronous(monkeypatch):
    """排程與掃描（沒有請求情境）照舊同步呼叫原函式，不經過背景、不提早放棄。"""
    seen = []
    monkeypatch.setattr(df, "fetch_institutional_flow_info", lambda: seen.append(threading.current_thread().name) or ({}, {}))
    df.fetch_institutional_flow_info_web()
    assert seen == [threading.current_thread().name]
    assert not req_budget.in_request()


# ───────────── 加權指數走勢／首頁摘要（冷快取逐月抓 12 個月） ─────────────

def _hang_df_requests(monkeypatch, gates):
    g = gates()

    def _get(*a, **k):
        g.fn()
        raise df.requests.exceptions.ReadTimeout("injected")
    monkeypatch.setattr(df.requests, "get", _get)
    monkeypatch.setattr(df, "_INDEX_BUILD_BUDGET", 0, raising=False)     # 放行後背景不再補抓缺月（測試很快收尾）
    return g


def test_index_history_hang_returns_pending_within_6s(cl, gates, monkeypatch):
    _hang_df_requests(monkeypatch, gates)
    dt, r = timed_get(cl, "/api/index/history?months=14")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert j["ok"] is False and j.get("load_failed") is True and j["series"] == []     # 不畫假的走勢


def test_index_history_hang_serves_last_good_marked_stale(cl, gates, monkeypatch):
    _hang_df_requests(monkeypatch, gates)
    pts = [("2026-12-17", 1.0, 2.0, 0.5, 1.5), ("2026-12-18", 1.5, 2.5, 1.0, 2.0)]
    df._INDEX_LAST_GOOD[14] = (time.time() - 3600, pts)
    dt, r = timed_get(cl, "/api/index/history?months=14")
    assert r is not None and dt < 6.0
    j = r.get_json()
    assert j["ok"] is True and j["stale"] is True and j["fetched_at"]
    assert [p["d"] for p in j["series"]] == ["2026-12-17", "2026-12-18"]     # 每點帶自己的日期


def _seed_prev_universe(monkeypatch, tmp_path):
    """資料庫有前幾天存的上市櫃清單、處置名單剛更新（正式環境的常態）。CI 沒有本機磁碟或資料庫裡的舊清單，
    不放的話量到的是「完全冷啟動、等清單」的時間，而不是這個測試要量的項目（12/20 CI 實測 8.0 秒）。"""
    import stock_universe as su
    rows = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 1000.0, "change": 5.0, "change_pct": 0.5,
             "volume_lots": 30000.0, "is_etf": False, "quote_date": "2026-12-16"}]
    prev = {"stocks": rows, "sector_map": {"2330": "半導體業"}, "fetched_at": time.time() - 3 * 86400,
            "fetch_ok": True, "phase_marked": True, "tse_quote_date": "2026-12-16", "otc_quote_date": "2026-12-16",
            "quote_trading_date": "2026-12-16"}
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(tmp_path / "raw.json"))
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: prev)
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"9999"})
    monkeypatch.setattr(su, "_blacklist_refreshed_at", time.time())


def test_public_summary_index_hang_within_6s(gates, monkeypatch, tmp_path):
    _hang_df_requests(monkeypatch, gates)
    _seed_prev_universe(monkeypatch, tmp_path)
    df._cache_set("official_holidays", {"2026-01-01"})
    c = A.app.test_client()
    dt, r = timed_get(c, "/api/public/summary")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert j["index"] == [] and j.get("index_pending") is True



def test_public_summary_fully_cold_is_bounded(gates, monkeypatch, tmp_path):
    """完全冷啟動（記憶體、磁碟、資料庫都沒有清單）且外部來源全卡住：照實釘住上限（清單 8 秒＋處置名單 1.5 秒＋
    加權日線剩餘時間），不會像修正前卡到 150 秒。正式環境資料庫有上一份清單，不會走到這條。"""
    import stock_universe as su
    _hang_df_requests(monkeypatch, gates)
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(tmp_path / "none.json"))
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: None)
    df._cache_set("official_holidays", {"2026-01-01"})
    c = A.app.test_client()
    dt, r = timed_get(c, "/api/public/summary")
    assert r is not None and dt < 14.0, f"花了 {dt:.1f} 秒"

def test_turnover_hang_within_6s(cl, gates, monkeypatch):
    _hang_df_requests(monkeypatch, gates)
    dt, r = timed_get(cl, "/api/market/turnover")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert j["ok"] is False and j["days"] == [] and j.get("load_failed") is True


def test_index_build_missing_month_retry_has_budget(monkeypatch):
    """顯示用日線缺月補抓有總時間上限（原本 12 個月×2 次×逾時）。"""
    monkeypatch.setattr(df, "_twse_index_daily_ohlc", lambda m, pause=0.0: [])
    calls = []
    monkeypatch.setattr(df, "_twse_index_month", lambda ym: calls.append(ym) or {})
    monkeypatch.setattr(df.time, "sleep", lambda s: None)
    monkeypatch.setattr(df, "_INDEX_BUILD_BUDGET", -1)
    df._twse_index_history_build(12, "twse_index_ohlc_test")
    assert calls == []
    df._cache.pop("twse_index_ohlc_test", None)


# ───────────── 休市表（幾乎每個端點都會判斷交易日） ─────────────

def test_holiday_table_hang_does_not_block_request(cl, gates, monkeypatch):
    df._cache.pop("official_holidays", None)
    _hang_df_requests(monkeypatch, gates)
    dt, r = timed_get(cl, "/api/freshness")
    assert r is not None and dt < 4.0, f"花了 {dt:.1f} 秒"
    assert df._holiday_fail_until == 0.0             # 網頁不等了不算抓取失敗（背景抓完才決定）


# ───────────── 全市場清單（漲跌家數、排行、類股、篩選、個股頁共用） ─────────────

def test_universe_download_hang_serves_previous_list(cl, gates, monkeypatch, tmp_path):
    import stock_universe as su
    rows = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 1000.0, "change": 5.0, "change_pct": 0.5,
             "volume_lots": 30000.0, "is_etf": False, "quote_date": "2026-12-16"},
            {"code": "6488", "name": "環球晶", "market": "OTC", "close": 400.0, "change": -2.0, "change_pct": -0.5,
             "volume_lots": 3000.0, "is_etf": False, "quote_date": "2026-12-16"}]
    prev = {"stocks": rows, "sector_map": {"2330": "半導體業", "6488": "半導體業"}, "fetched_at": time.time() - 3 * 86400,
            "fetch_ok": True, "phase_marked": True, "tse_quote_date": "2026-12-16", "otc_quote_date": "2026-12-16",
            "quote_trading_date": "2026-12-16"}
    monkeypatch.setattr(su, "RAW_CACHE_PATH", str(tmp_path / "raw.json"))
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(su, "_load_raw_from_db", lambda: prev)          # 資料庫有前幾天存的清單，日期已落後
    monkeypatch.setattr(su, "_RAW_LAST_TRY", {})                        # 不受前面測試剛失敗的下載影響
    g = gates()
    monkeypatch.setattr(su, "_download_raw_universe", g.fn)
    monkeypatch.setattr(su, "BLACKLIST_CODES", {"9999"})
    monkeypatch.setattr(su, "_blacklist_refreshed_at", time.time())
    dt, r = timed_get(cl, "/api/market/breadth")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert r.status_code == 200
    assert j["data_sources"]["tse_quote_date"] == "2026-12-16"          # 照實帶資料日期，不當成今天
    assert g.calls == 1


# ───────────── 法人資金流向（BFI82U 外資金額對照） ─────────────

def test_inst_flow_foreign_amount_hang_within_6s(cl, gates, monkeypatch):
    g = gates(result={})
    monkeypatch.setattr(df, "fetch_foreign_total_flow", g.fn)
    monkeypatch.setattr(store, "get_market_inst_flow", lambda limit=60: [])
    dt, r = timed_get(cl, "/api/market/inst-flow")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.get_json()["foreign_amount"] is None                        # 留空（不當 0）


# ───────────── /api/world（全球市場看板；市場頁整頁 Promise.all 會一起等它） ─────────────

def test_world_board_cold_hang_answers_503_pending_within_6s(cl, gates, monkeypatch):
    g = gates(result=None)
    monkeypatch.setattr(df, "_fetch_yf_board", g.fn)
    dt, r = timed_get(cl, "/api/world")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 503
    j = r.get_json()
    assert j.get("code") == "load_pending" and j.get("load_failed") is True


def test_world_board_hang_serves_last_board_marked_stale(cl, gates, monkeypatch):
    g = gates(result=None)
    monkeypatch.setattr(df, "_fetch_yf_board", g.fn)
    at = time.time() - 3600
    old = {"futures": [], "indices": [{"key": "sp500", "name": "標普500", "price": 6000.0, "chg": 0.5,
                                       "chg_pt": 30.0, "ok": True, "asof": "2026-12-18"}],
           "commodities": [], "fx": [], "bonds": [], "crypto": [], "at": at}
    df._cache["world_board"] = {"data": old, "ts": at}               # 一小時前那次成功的整板（已過 600 秒）
    dt, r = timed_get(cl, "/api/world")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 200
    j = r.get_json()
    assert j.get("stale") is True and abs(j.get("fetched_at") - at) < 1   # 照實標抓取時間
    assert j["indices"][0]["asof"] == "2026-12-18"                    # 每項自己的資料日期不變


# ───────────── /api/state（首頁）：市場總覽與重大訊息冷快取 ─────────────

def test_state_cold_overview_and_news_hang_within_7s(cl, gates, monkeypatch):
    import fundamentals as fu
    go = gates(result={"market_status": "normal"})
    gn = gates(result={})
    monkeypatch.setattr(df, "fetch_market_overview", go.fn)
    monkeypatch.setattr(fu, "fetch_material_news_risk_map", gn.fn)
    dt, r = timed_get(cl, "/api/state")
    assert r is not None and dt < 7.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert j["market_overview"]["market_status"] == "data_error"                 # 照實標資料錯誤，不補中性值
    assert j["material_news_ok"] is False


# ───────────── 多來源組裝的端點 ─────────────

def test_calendar_hang_uses_stored_lists_within_6s(cl, gates, monkeypatch):
    import calendar_events as ce
    g = gates()

    def _get(*a, **k):
        g.fn()
        raise ce.requests.exceptions.ReadTimeout("injected")
    monkeypatch.setattr(ce.requests, "get", _get)
    import market_extras as me
    monkeypatch.setattr(me, "get_flags", lambda *a, **k: {"errors": []})
    store.set_meta("exdiv_last_good:上市", {"as_of": df.datetime.now(df.timezone(df.timedelta(hours=8))).date().isoformat(),
                                          "items": [{"code": "2330", "name": "台積電", "date": "2099-01-01"}]})
    dt, r = timed_get(cl, "/api/calendar")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    ex = j["ex"]
    assert ex.get("pending") is True and any("上市" in s for s in ex["stale_markets"])   # 照實標沿用
    assert "上櫃" in ex["unavailable_markets"]                                         # 沒有的市場明講讀不到
    store.delete_meta("exdiv_last_good:上市")


def test_instruments_hang_answers_within_10s(cl, gates, monkeypatch):
    import realtime
    g = gates()
    monkeypatch.setattr(realtime, "get_quote", g.fn)
    dt, r = timed_get(cl, "/api/instruments/2330")
    assert r is not None and dt < 10.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 503
    j = r.get_json()
    assert j.get("load_failed") is True and j.get("pending") is True and j.get("code") == "load_pending"


@pytest.mark.parametrize("url,mod,attr", [
    ("/api/finmind/stock/2330", "finmind_data", "stock_pack"),
    ("/api/finmind/market", "finmind_data", "market_pack"),
    ("/api/fundamentals/2330", "fund_score", "build_fundamental_profile"),
    ("/api/regime", "regime", "regime_snapshot"),
    ("/api/market_extras", "market_extras", "get_flags"),
    ("/api/intraday/kline", "intraday_kline", "build"),
])
def test_aggregate_endpoints_hang_answer_503_pending_within_6s(cl, gates, monkeypatch, url, mod, attr):
    import importlib
    m = importlib.import_module(mod)
    g = gates()
    monkeypatch.setattr(m, attr, g.fn)
    if mod == "market_extras":
        monkeypatch.setattr(m, "_load_last_good", lambda *a, **k: None)
    if url.startswith("/api/finmind/"):      # 12/27：FinMind 內容只給站主（會員版走官方資料，見 test_member_official_pack_1227）
        monkeypatch.setattr(importlib.import_module("research_access"), "allowed", lambda: True)
    dt, r = timed_get(cl, url)
    assert r is not None and dt < 6.0, f"{url} 花了 {dt:.1f} 秒"
    assert r.status_code == 503 and r.get_json().get("pending") is True


def test_quote_hang_within_6s_no_old_price(cl, gates, monkeypatch):
    import realtime
    import stock_universe as su
    g = gates()
    monkeypatch.setattr(realtime, "get_quote", g.fn)
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: [{"code": "2330", "market": "TSE"}])
    dt, r = timed_get(cl, "/api/quote/2330")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    j = r.get_json()
    assert j["ok"] is False and "price" not in j


def test_material_news_and_watch_news_hang_within_6s(cl, gates, monkeypatch):
    import fundamentals as fu
    g1, g2 = gates(), gates()
    monkeypatch.setattr(fu, "fetch_material_news_risk_map", g1.fn)
    monkeypatch.setattr(fu, "fetch_all_news_rows_with_status", g2.fn)
    dt, r = timed_get(cl, "/api/material_news")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.status_code == 503
    dt, r = timed_get(cl, "/api/news/watch")
    assert r is not None and dt < 6.0, f"花了 {dt:.1f} 秒"
    assert r.get_json()["source_ok"] is False and r.get_json()["news"] == []   # 讀不到≠沒有公告


def test_bounded_payload_retry_gets_background_result(gates):
    """背景組好之後，下一個請求（前端重試）直接拿到新資料。"""
    g = gates(result={"ok": True, "v": 1})
    with A.app.test_request_context("/x"):
        with pytest.raises(req_budget.Pending):
            A._bounded_payload("t:retry", g.fn, 0.2)
    g.ev.set()
    for _ in range(50):
        if not req_budget.running("t:retry"):
            break
        time.sleep(0.02)
    with A.app.test_request_context("/x"):
        out, lg = A._bounded_payload("t:retry", g.fn, 0.2)
    assert out == {"ok": True, "v": 1} and lg is None and g.calls == 1


# ───────────── 保護層、暖機、前端 ─────────────

def test_protect_keeps_load_pending_flags_on_503():
    import protect
    assert "load_pending" in protect._SAFE_5XX_CODES


def test_warm_steps_cover_home_and_skip_mis():
    names = [n for n, _ in A._WARM_STEPS]
    for need in ("official_holidays", "market_overview", "universe", "index_history_14", "index_history_2",
                 "market_stats", "material_news"):
        assert need in names
    src = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    block = src[src.index("_WARM_STEPS = ("):src.index(")\n", src.index("_WARM_STEPS = (") + 20) + 400]
    assert "realtime" not in block and "get_quote" not in block                # 暖機不打 MIS


def test_frontend_fetch_has_default_timeout():
    from tests._appsrc import dashboard_part
    core = dashboard_part("30-core.js")
    assert "AbortController" in core and "window.fetch=function" in core and "20000" in core
    res = dashboard_part("32-research.js")
    assert "d.pending" in res                                            # 個股頁讀取中自動再試
    built = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "__tsFetchTO" in built


def test_req_budget_run_join_and_pending():
    ev = threading.Event()
    n = []

    def slow():
        n.append(1)
        ev.wait(5)
        return 7
    try:
        with pytest.raises(req_budget.Pending):
            req_budget.run("t:jp", slow, 0.1)
        t0 = time.time()
        with pytest.raises(req_budget.Pending):
            req_budget.run("t:jp", slow, 5.0, join_budget=0.0)            # 有舊資料時不陪等
        assert time.time() - t0 < 0.5 and len(n) == 1
    finally:
        ev.set()
    for _ in range(50):
        if not req_budget.running("t:jp"):
            break
        time.sleep(0.02)
    assert req_budget.run("t:jp", lambda: 7, 2.0) == 7


# ---- 12/20 整合：基本面雷達（重啟後第一次冷抓月營收＋估值，本機實測 40 秒，前端 15 秒就放棄、整頁空白） ----
def _radar_hang(monkeypatch, gates):
    import fundamentals as fu
    g = gates({"2330": {"yoy_pct": 10.0, "cum_yoy_pct": 5.0, "mom_pct": 1.0, "revenue": 2_000_000,
                        "revenue_ly": 1_800_000, "sector_name": "半導體業", "name": "台積電"}})
    monkeypatch.setattr(fu, "fetch_monthly_revenue_map", g.fn)
    monkeypatch.setattr(fu, "fetch_valuation_map_status", lambda: ({}, []))
    A._RADAR_CACHE.clear()
    return g


def test_radar_source_hang_answers_pending_within_10s(cl, gates, monkeypatch):
    g = _radar_hang(monkeypatch, gates)
    t0 = time.time()
    r = cl.get("/api/fundamentals_radar?kind=all", headers=H)
    took = time.time() - t0
    assert took < 10, f"雷達等外部來源 {took:.1f} 秒"
    assert r.status_code == 503
    j = r.get_json()
    assert j.get("load_failed") and j.get("pending") and j.get("code") == "load_pending"
    assert not j.get("rows"), "讀取中不可回空名單或假資料"
    assert g.calls == 1


def test_radar_source_hang_serves_previous_list_with_its_time(cl, gates, monkeypatch):
    _radar_hang(monkeypatch, gates)
    old = {"ok": True, "rows": [{"code": "2330"}], "generated_at": "2026-12-20 08:00"}
    at = time.time() - 3600
    A._RADAR_CACHE["all"] = (at, old, object(), object())
    t0 = time.time()
    r = cl.get("/api/fundamentals_radar?kind=all", headers=H)
    assert time.time() - t0 < 10
    assert r.status_code == 200
    j = r.get_json()
    assert j["stale"] is True and j["rows"] == old["rows"]
    assert j["generated_at"] == "2026-12-20 08:00", "沿用的名單要保留原本的整理時間，不可改成現在"
    assert abs(j["stale_fetched_at"] - at) < 1


def test_radar_sources_are_prewarmed():
    names = [n for n, _ in A._WARM_STEPS]
    assert "radar_revenue" in names and "radar_valuation" in names


def test_radar_frontend_retries_pending_instead_of_failing():
    from tests._appsrc import dashboard_part
    js = dashboard_part("34-radar-market.js")
    i = js.index("async function f7Load(rt)")
    body = js[i:i + 1500]
    assert "rt<(wt===503?12:2)" in body and "setTimeout" in body and "_curPage==='radar'" in body
    assert "j.stale||" in body, "沿用的舊名單不可在瀏覽器留 10 分鐘"
