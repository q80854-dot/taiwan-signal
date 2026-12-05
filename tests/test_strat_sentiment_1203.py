"""STRAT-1203-SENTIMENT（使用者 12/03 核准）：市場情緒分數缺值不再當成中性。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import data_fetcher as df


def test_full_inputs_same_formula():
    o = df.sentiment_from_inputs({"chg": 0.8}, {"price": 18}, {"net_buy_twd": 20e8}, {"chg_pct": 0.5})
    assert o["sentiment_score"] == 50 + 8 + 5 + 8 + 0 and o["sentiment_missing"] == [] and o["sentiment_zh"] == "樂觀"
    assert o["sentiment_floor"] == o["sentiment_score"]


def test_missing_input_gives_no_score_and_pessimistic_floor():
    o = df.sentiment_from_inputs({"chg": 0.8}, {"price": 18}, {"net_buy_twd": 20e8}, {"chg_pct": None})
    assert o["sentiment_score"] is None and o["sentiment_zh"] == "資料不全"
    assert o["sentiment_missing"] == ["融資餘額變化"] and o["sentiment_floor"] == 50 + 8 + 5 + 8 - 12
    o = df.sentiment_from_inputs({"source": "error", "chg": 0}, {"price": 0}, {}, {})
    assert o["sentiment_missing"] == ["加權指數漲跌", "VIX", "外資買賣超", "融資餘額變化"] and o["sentiment_floor"] == 0


def test_scanner_and_engine_do_not_assume_neutral():
    src = open("scanner.py", encoding="utf-8").read()
    assert 'market_overview.get("sentiment_score", 50) or 50' not in src and 'get("sentiment_floor")' in src
    se = open("signal_engine.py", encoding="utf-8").read()
    assert 'get("sentiment_score", 50)' not in se and "_ss is None or _ss >= SHORT_MAX_SENTIMENT" in se
    app = app_source()
    assert 'market.get("sentiment_score", 50)' not in app
    html = open("templates/dashboard.html", encoding="utf-8").read()
    assert "sentiment_score??50" not in html and "以中性計" not in html


def test_nan_and_inf_inputs_count_as_missing():
    """2026-12-04 Codex 審查：上游給 NaN／無限大時不可被當成數字算進情緒分數。"""
    from data_fetcher import sentiment_from_inputs
    r = sentiment_from_inputs({"chg": 0.5}, {"price": 15.0}, {"net_buy_twd": float("nan")}, {"chg_pct": float("inf")})
    assert r["sentiment_score"] is None
    assert len(r["sentiment_missing"]) == 2
