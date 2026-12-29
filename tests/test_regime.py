"""Market Regime baseline（規格 §6）：規則式波動/流動性分級與綜合標籤、缺資料標暫無。"""
import regime as R


def test_realized_vol_computes():
    # 固定 1% 日漲跌交替 → 年化波動約 1%*sqrt(252) ≈ 15.9%
    closes = [100.0]
    for i in range(25):
        closes.append(closes[-1] * (1.01 if i % 2 == 0 else 1 / 1.01))
    v = R._realized_vol_annual(closes)
    assert v is not None and 10 < v < 25


def test_realized_vol_insufficient():
    assert R._realized_vol_annual([100, 101, 102]) is None


def test_vol_state_thresholds():
    assert R._vol_state(8)[0] == "low"
    assert R._vol_state(15)[0] == "normal"
    assert R._vol_state(30)[0] == "high"
    assert R._vol_state(None)[0] == "unknown"


def _stats(vals):
    return {f"2026-10-{i+1:02d}": {"value": v} for i, v in enumerate(vals)}


def test_liquidity_high_when_recent_surges():
    vals = [100] * 20 + [200] * 5           # 近 5 日放量
    st, zh, ratio = R._liquidity_state(_stats(vals))
    assert st == "high" and ratio >= 1.15


def test_liquidity_low_when_recent_shrinks():
    vals = [200] * 20 + [100] * 5
    st, zh, ratio = R._liquidity_state(_stats(vals))
    assert st == "low" and ratio <= 0.85


def test_liquidity_insufficient():
    assert R._liquidity_state({})[0] == "unknown"
    assert R._liquidity_state(_stats([1, 2, 3]))[0] == "unknown"


def test_compose_skips_unknown():
    assert R._compose("多頭", "高波動", "暫無") == "趨勢多頭、高波動"
    assert R._compose("暫無", "暫無", "暫無") == "市場狀態資料暫無"


def test_snapshot_structure(monkeypatch):
    # 全部資料源失敗 → 各維度標暫無、仍回 ok 結構
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "fetch_market_regime", lambda: {"available": False})
    monkeypatch.setattr(data_fetcher, "_twse_index_daily_points", lambda months=3: [])
    monkeypatch.setattr(data_fetcher, "twse_market_stats", lambda months=2: {})
    snap = R.regime_snapshot()
    assert snap["ok"] is True
    for k in ("trend", "volatility", "liquidity", "breadth"):
        assert snap["components"][k]["state"] == "unknown"
    assert snap["composite"] == "市場狀態資料暫無"
    assert snap["components"]["volatility"]["asof"] is None


def test_volatility_reports_its_data_date(monkeypatch):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "fetch_market_regime", lambda: {"available": False})
    monkeypatch.setattr(data_fetcher, "_twse_index_daily_points",
                        lambda months=3: [(f"2026-11-{i + 1:02d}", 100 + i % 3) for i in range(25)])
    monkeypatch.setattr(data_fetcher, "twse_market_stats", lambda months=2: {})
    v = R.regime_snapshot()["components"]["volatility"]
    assert v["asof"] == "2026-11-25" and v["annualized_pct"] is not None


def test_vol_series_matches_headline_and_skips_missing_month():
    """12/29：市場環境的台股波動走勢＝同一份收盤、同一個算法；中間少一段資料的日子不算、不補值。"""
    import datetime
    import regime
    d0 = datetime.date(2026, 10, 1)
    days = [d for d in (d0 + datetime.timedelta(i) for i in range(90)) if d.weekday() < 5][:60]
    pts = [(d.isoformat(), 30000 + (i * 37) % 900) for i, d in enumerate(days)]
    s = regime._vol_series(pts)
    assert len(s) == 40 and s[-1] == [pts[-1][0], regime._realized_vol_annual([c for _, c in pts])]
    assert [d for d, _ in s] == [d for d, _ in pts[-40:]]
    gap = pts[:10] + pts[31:]                    # 少了約一個月
    s2 = regime._vol_series(gap)
    assert [d for d, _ in s2] == [d for d, _ in gap[30:]]      # 只留 21 個收盤都連續的日子
    assert regime._vol_series(pts[:20]) == [] and regime._vol_series([]) == []
