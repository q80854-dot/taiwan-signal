"""2026-12-26 OWNER-1226-DATA-SCOPE：會員與訪客只看得到公開資料與有開放授權的資料。

第一批收掉三處直接顯示研究級來源的內容：國際行情看板、市場總覽裡的國際報價（VIX、美元指數、標普、
那斯達克、黃金、比特幣）、個股研究的分析師共識。站主、排程、掃描不變。
會員拿到的是 research_only 標記，畫面顯示說明，不顯示成缺值或讀取失敗。"""
import copy
import os
import re

import pytest

import intraday_access
import members
import req_budget
import research_access
from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MARKET = {
    "fetched_at": "2031-03-03T06:00:00+00:00",
    "index": {
        "twii": {"price": 21000.5, "prev": 20900.0, "chg": 0.48, "chg_pt": 100.5, "source": "twse"},
        "tpex": {"price": 250.1, "prev": 249.0, "chg": 0.44, "chg_pt": 1.1, "source": "tpex"},
        "vix": {"price": 18.4, "chg": -1.2, "asof": "2031-03-02"},
        "dxy": {"price": 103.2, "chg": 0.1}, "sp500": {"price": 6100.0, "chg": 0.3},
        "nasdaq": {"price": 20100.0, "chg": 0.5}, "gold": {"price": 2900.0, "chg": -0.2},
        "btc": {"price": 91000.0, "chg": 1.1}, "vix_unavailable": False, "market_status": "normal",
    },
    "foreign": {"net_buy_twd": 1.2e9, "date": "20310303"},
    "margin": {"chg_pct": 0.2, "balance": 3.1e11, "date": "20310303"},
    "sentiment_score": 61, "sentiment_zh": "中性偏多",
}


@pytest.fixture
def mk_client(monkeypatch):
    import app as app_module

    def _mk(owner):
        app_module.app.config["TESTING"] = True
        app_module._RATE.clear()
        monkeypatch.setattr(members, "viewer_is_owner", lambda: owner)
        monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: owner, raising=False)
        return app_module.app.test_client()
    return _mk


def test_scheduler_and_scans_keep_everything(monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    assert req_budget.in_request() is False
    assert research_access.allowed() is True          # 排程、掃描、報告不在網頁請求裡，照舊使用全部資料


def test_strip_market_removes_only_research_quotes_and_keeps_official():
    src = copy.deepcopy(MARKET)
    out = research_access.strip_market(src)
    assert set(out["index"]) == {"twii", "tpex", "market_status"}
    assert out["index"]["twii"]["price"] == 21000.5 and out["index"]["tpex"]["price"] == 250.1
    assert out["research_only"] == list(research_access.INDEX_KEYS) and out["research_only_note"] == research_access.NOTE
    assert out["foreign"] == MARKET["foreign"]
    # 12/28：單日情緒分數的組成含美國 VIX，分數、文字與缺項清單都不給會員，只留「不顯示」的註記
    assert not {"sentiment_score", "sentiment_zh", "sentiment_missing"} & set(out) and out["sentiment_hidden"] is True
    assert src == MARKET                              # 內部物件不動（掃描與風控共用同一份）


def test_member_market_has_no_research_quotes(mk_client, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "_overview_for_state", lambda: copy.deepcopy(MARKET))
    j = mk_client(False).get("/api/market").get_json()
    for k in research_access.INDEX_KEYS:
        assert k not in j["index"], k
    assert "vix_unavailable" not in j["index"]
    assert j["index"]["twii"]["price"] == 21000.5
    assert j["research_only"] == list(research_access.INDEX_KEYS)
    assert not {"sentiment_score", "sentiment_zh", "sentiment_missing"} & set(j) and j["sentiment_hidden"] is True   # 12/28：分數含 VIX，整組不給會員
    body = mk_client(False).get("/api/market").get_data(as_text=True)
    for raw in ("18.4", "6100", "20100", "2900", "91000", "103.2"):
        assert raw not in body, raw


def test_owner_market_keeps_research_quotes(mk_client, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "_overview_for_state", lambda: copy.deepcopy(MARKET))
    j = mk_client(True).get("/api/market").get_json()
    assert j["index"]["vix"]["price"] == 18.4 and j["index"]["btc"]["price"] == 91000.0
    assert "research_only" not in j


def test_real_gap_is_reported_to_owner_only(monkeypatch):
    """12/28 起單日分數整組不給會員：VIX 真的抓不到時也一樣，不透露數值也不列缺項；站主仍看得到缺了哪一項。"""
    import app as app_module
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False, raising=False)
    m = copy.deepcopy(MARKET)
    m["index"]["vix"] = {"price": None}
    with app_module.app.test_request_context("/api/market"):
        tok = intraday_access._LIVE.set(False)
        try:
            out = app_module._market_for_display(m)
        finally:
            intraday_access._LIVE.reset(tok)
    assert "sentiment_missing" not in out and out["sentiment_hidden"] is True and "vix" not in out["index"]
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: True, raising=False)
    with app_module.app.test_request_context("/api/market"):
        assert "VIX" in app_module._market_for_display(copy.deepcopy(m))["sentiment_missing"]


def test_member_never_gets_raw_object_when_display_cleanup_fails(monkeypatch):
    import app as app_module
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False, raising=False)
    bad = {"index": {"twii": {"price": 1.0, "chg": 0.1}, "vix": 18.4, "sp500": {"price": 6100.0}}}   # vix 不是 dict → 整理時出例外
    with app_module.app.test_request_context("/api/market"):
        tok = intraday_access._LIVE.set(False)
        try:
            out = app_module._market_for_display(bad)
        finally:
            intraday_access._LIVE.reset(tok)
    assert "vix" not in out.get("index", {}) and "sp500" not in out.get("index", {})


def test_member_world_board_is_research_only_and_not_fetched(mk_client, monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "fetch_world_board_web",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("會員不可觸發國際行情抓取")))
    r = mk_client(False).get("/api/world")
    j = r.get_json()
    assert r.status_code == 200 and j["ok"] is False and j["research_only"] is True and j["error"] == research_access.NOTE
    for k in ("indices", "futures", "fx", "commodities", "crypto", "bonds", "at"):
        assert k not in j


def test_owner_world_board_unchanged(mk_client, monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "fetch_world_board_web",
                        lambda *a, **k: {"at": 1, "indices": [{"key": "sp500", "price": 6100.0}]})
    j = mk_client(True).get("/api/world").get_json()
    assert j["indices"][0]["price"] == 6100.0 and "research_only" not in j


def test_instrument_build_skips_analyst_consensus_for_members():
    """個股研究：會員的查詢不送出分析師共識（不是抓了再丟），回應標 research_only。"""
    with open(os.path.join(ROOT, "routes", "research.py"), encoding="utf-8") as f:
        src = f.read()
    body = src[src.index("def _instrument_build("):]
    gate = body.index('_ro = [] if _core.research_access.allowed() else ["analyst_consensus", "news_items", "efficiency_days"]')
    submit = body.index("_futs = {k: _core._rsubmit(fn) for k, fn in _jobs.items()}")
    pop = body.index("_jobs.pop(_k, None)")
    assert gate < pop < submit                        # 身分在送進執行緒池之前就決定（池裡的執行緒沒有請求身分）
    assert 'out["research_only"] = list(_ro)' in body
    res = body[body.index("def _resolve("):]
    assert re.search(r"if key in _ro:.*?\n\s+out\[key\] = default\n\s+return", res, re.S)


def test_cache_keys_are_split_by_role():
    """回應快取依身分分開存：站主的完整回應不會被會員拿到。"""
    import protect
    src = open(protect.__file__, encoding="utf-8").read()
    assert 'role = "o" if members.viewer_is_owner() else "m"' in src
    assert research_access.allowed.__code__.co_names == ("intraday_access", "allowed")   # 與盤中資料同一套身分判斷與背景沿用


def test_frontend_shows_note_instead_of_gaps():
    core = dashboard_part("30-core.js")
    assert "function roOnly(j)" in core and "function roHas(mo,k)" in core
    ov = dashboard_part("41-overview.js")
    assert "/api/world" not in ov and "_worldD" not in ov       # 12/27：總覽不再放國際行情，只在市場總覽（下面檢查）
    mk = dashboard_part("34-radar-market.js")
    assert "if(ro||!live(k))return x6Mini(" in mk and "x=m&&!roOnly(w)?m6IxRow(w,k):null" in mk   # 指數小卡、主圖：會員不出現國際指數
    assert "j.restricted||j.research_only===true" in mk          # 「僅供站主」不算讀取失敗，不進失敗提示
    assert "roOnly(W)?[]:[['費城半導體'" in mk and "own=!roOnly(w)" in mk and "!own?''" in mk and "mem?no:x6Get('/api/world'" in mk   # 12/28：會員這一頁沒有國際段落，也不發那個請求
    assert "roHas(mo,'vix')?[]:[[" in mk and "波動一項沒有可公開的官方資料，不計入" in mk
    th = dashboard_part("42-today-history.js")
    assert "/api/world" not in th and "vix" not in th.lower()             # 12/28：總覽隱藏區塊已移除，不再抓也不再寫國際行情


def test_registry_reflects_first_batch():
    from crawler import registry
    assert registry.MEMBER_C["vix"][0] == "guarded"
    assert registry.audience("vix")["member"]["on"] == "i"
    joined = "｜".join(registry.MEMBER_C_OTHER)
    assert "國際行情看板" not in joined and "分析師共識" not in joined
