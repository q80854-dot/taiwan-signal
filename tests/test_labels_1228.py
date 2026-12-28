"""顯示的數字要寫清楚是什麼：不滿一年不叫 52 週、盤中的量不和整天比、查不到更早就寫至少。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import data_fetcher  # noqa: E402
import finmind_data as fd  # noqa: E402
import members  # noqa: E402


def _k(n, final, last_vol):
    c = [100 + i % 7 for i in range(n)]
    return {"closes": c, "highs": [x + 1 for x in c], "lows": [x - 1 for x in c], "volumes": [1000] * (n - 1) + [last_vol],
            "dates": [f"d{i}" for i in range(n)], "last_bar_final": final}


@pytest.mark.parametrize("n,final,vol,exp", [(25, 1, 2000, (25, 2.0, False)), (300, 0, 100, (250, 1.0, True))])
def test_card_metrics(monkeypatch, n, final, vol, exp):
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda *a, **k: _k(n, final, vol))
    m = members._card_metrics("9999", "TSE")
    assert (m["n52"], m["vol_ratio"], m["vol_prev"]) == exp


def test_dividend_streak_says_at_least_when_window_is_full():
    rows = [{"period": str(y), "cash": 1.0, "stock": 0.0} for y in range(2019, 2027)]
    s = fd._dividend_summary(rows)
    assert s["consecutive_cash"] == 8 and s["consecutive_floor"] is True and s["latest_open"] is True
    assert any("至少連續 8 年" in str(x) for x in fd.insights({"dividend": {"ok": True, "summary": s}}))
    s = fd._dividend_summary([{"period": "2018", "cash": 0.0, "stock": 1.0}] + rows)
    assert s["consecutive_floor"] is False
