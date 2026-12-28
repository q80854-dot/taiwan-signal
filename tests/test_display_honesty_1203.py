"""2026-12-03（資管稽核 P0）：畫面不把佔位值、快取時間當成真實行情。"""
import os

import app as appmod


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_twii_error_placeholder_nulled_for_display_only():
    inner = {"index": {"twii": {"price": 0, "prev": 0, "chg": 0, "chg_pt": 0, "source": "error"}, "vix": {"price": 20.1}},
             "foreign": {"net_buy_twd": 1.0}, "margin": {"chg_pct": 0.5}, "sentiment_score": 47}
    out = appmod._market_for_display(inner)
    assert out["index"]["twii"]["price"] is None and out["index"]["twii"]["chg"] is None
    assert inner["index"]["twii"]["price"] == 0 and inner["index"]["twii"]["source"] == "error"   # 內部物件不動（保護判斷仍用它）
    assert out["sentiment_missing"] == ["加權指數漲跌"]
    assert out["sentiment_score"] == 47                                                       # 分數算法不改


def test_missing_sentiment_inputs_listed():
    out = appmod._market_for_display({"index": {"twii": {"price": 1, "chg": 0.3, "source": "twse"}}, "foreign": {}, "margin": {"chg_pct": None}})
    assert out["sentiment_missing"] == ["VIX", "外資買賣超", "融資餘額變化"]
    full = appmod._market_for_display({"index": {"twii": {"price": 1, "chg": 0.3, "source": "twse"}, "vix": {"price": 18}},
                                       "foreign": {"net_buy_twd": -3e9}, "margin": {"chg_pct": 0.0}})
    assert full["sentiment_missing"] == []
    assert appmod._market_for_display(None) is None


def test_frontend_labels():
    s = _dash()
    assert "updateFreshBadge(d.market_overview?.fetched_at,d)" in s
    assert "'行情 '+qd+' 收盤'" in s and '已確認' not in s.split("'行情 '+qd+' 收盤'")[1][:120]      # 12/28：讀到的是這個時間的收盤，不寫「已確認」
    assert "(_open?('報價 '+(toTaipeiHM(mo.fetched_at)||'最新')):(_ixd?_ixd+' 收盤':'收盤'))" in s
    assert "分數不計算" in s and "以中性計" not in s   # STRAT-1203-SENTIMENT：缺值不再以中性計
    assert "(mo.foreign&&mo.foreign.net_buy_twd)||0" not in s


def test_nonpositive_index_prices_hidden():
    """2026-12-03 第一眼觀察員：加權指數曾顯示 0.00／0.00%；≤0 的報價一律不顯示。"""
    out = appmod._market_for_display({"index": {"twii": {"price": 0, "prev": 41252.0, "chg": 0.0, "source": "mis"},
                                                "otc": {"price": 310.9, "prev": 0, "chg": 0.0}}, "foreign": {}, "margin": {}})
    assert out["index"]["twii"]["price"] is None and out["index"]["twii"]["chg"] is None
    assert out["index"]["otc"]["price"] == 310.9 and out["index"]["otc"]["chg"] is None
