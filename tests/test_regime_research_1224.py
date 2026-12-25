"""2026-12-24 站主核准（OWNER-1224-C-DECISIONS ③）市場狀態研究分類：只研究顯示、不影響正式訊號。"""
import ast
import os

import pytest

import regime_research as rr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _dates(n):
    import numpy as np
    return [str(d) for d in np.busday_offset("2025-01-02", np.arange(n))]


def _pts(closes):
    return list(zip(_dates(len(closes)), closes))


def test_uptrend_with_breadth_is_bull_after_two_days():
    closes = [100 + i * 0.5 for i in range(120)]
    pts = _pts(closes)
    rows = rr.classify(pts, {d: 70.0 for d, _ in pts})
    assert rows[0]["raw"] == "unknown"                       # MA60 還算不出來
    first = next(i for i, r in enumerate(rows) if r["raw"] == "bull")
    assert rows[first]["confirmed"] == "unknown"             # 第一天還沒確認
    assert rows[first + 1]["confirmed"] == "bull"            # 連兩天才換類別
    assert rows[-1]["confirmed"] == "bull"


def test_uptrend_without_breadth_is_range_and_missing_breadth_is_unknown():
    closes = [100 + i * 0.5 for i in range(120)]
    pts = _pts(closes)
    rows = rr.classify(pts, {d: 30.0 for d, _ in pts})
    assert rows[-1]["raw"] == "range"
    rows = rr.classify(pts, {d: None for d, _ in pts})        # 廣度讀不到 → 未知，不用指數單獨判
    assert {r["confirmed"] for r in rows} == {"unknown"}


def test_downtrend_is_bear_and_unknown_day_resets_confirmation():
    closes = [200 - i * 0.5 for i in range(120)]
    pts = _pts(closes)
    br = {d: 20.0 for d, _ in pts}
    rows = rr.classify(pts, br)
    assert rows[-1]["confirmed"] == "bear"
    br[pts[-2][0]] = None                                     # 倒數第二天資料不足
    rows = rr.classify(pts, br)
    assert rows[-2]["confirmed"] == "unknown" and rows[-1]["confirmed"] == "unknown"   # 重新要兩天確認


def test_high_vol_flag_needs_252_days_and_detects_spike():
    import math
    closes, x = [], 100.0
    for i in range(320):
        x *= math.exp(0.002 * (1 if i % 2 else -1))           # 平穩小波動
        closes.append(x)
    for i in range(300, 320):
        closes[i] = closes[i - 1] * math.exp(0.03 * (1 if i % 2 else -1))   # 最後 20 天大波動
    pts = _pts(closes)
    rows = rr.classify(pts, {d: 50.0 for d, _ in pts})
    assert rows[100]["high_vol"] is None                      # 歷史不足 252 天
    assert rows[280]["high_vol"] is False and rows[-1]["high_vol"] is True


def test_stats_forward_returns_and_display_only():
    closes = [100 + i for i in range(130)]
    pts = _pts(closes)
    rows = rr.classify(pts, {d: 70.0 for d, _ in pts})
    s = rr.stats(rows)
    b = s["classes"]["bull"]
    assert b["valid_days"] > 0 and b["display_only"] is (b["valid_days"] < 60)
    assert b["fwd5_avg_pct"] > 0 and b["fwd20_maxdd_avg_pct"] == 0.0     # 一路上漲沒有回撤
    assert b["n_fwd20"] == b["valid_days"] - 20                           # 最後 20 天沒有未來 20 日
    assert s["classes"]["bear"]["valid_days"] == 0 and s["classes"]["bear"]["fwd20_avg_pct"] is None
    assert s["transitions"] == 0


def test_breadth_uses_point_in_time_members(monkeypatch):
    import tw50_history as h
    dates = _dates(30)

    class S:
        def get_cached_ohlcv_bars(self, t, tf, limit=300):
            up = t.startswith("A")
            return [{"bar_date": d, "close": (100 + i) if up else (100 - i)} for i, d in enumerate(dates)]
    a = {f"A{i}" for i in range(45)}
    b = {f"B{i}" for i in range(45)}
    monkeypatch.setattr(h, "members_on", lambda d: a if d < dates[25] else b)
    monkeypatch.setattr(h, "tickers", lambda m: sorted(m))
    out = rr._breadth_series(dates, store=S())
    assert out[dates[5]] is None                              # 還沒有 20 根 K 棒
    assert out[dates[22]] == 100.0 and out[dates[27]] == 0.0  # 用當時的成分股
    monkeypatch.setattr(h, "members_on", lambda d: {f"A{i}" for i in range(10)})
    assert rr._breadth_series(dates, store=S())[dates[22]] is None        # 少於 40 檔 → 未知


def test_compute_without_index_is_not_ok():
    assert rr.compute(index_points=[], breadth={})["ok"] is False


def test_not_wired_into_official_decisions():
    """研究分類不可被正式訊號、掃描、風控、凍結清單引用。"""
    for f in ("signal_engine.py", "scanner.py", "risk_manager.py", "strategy_version.py", "config.py"):
        src = open(os.path.join(ROOT, f), encoding="utf-8").read()
        assert "regime_research" not in src, f
    import strategy_version as sv
    assert sv.config_hash()[:12] == "f233cd85a876"


def test_model_card_shows_research(monkeypatch):
    import ops_center as oc
    monkeypatch.setattr(oc, "_shadow_stats", lambda ctx: {"closed_n": 0})
    monkeypatch.setattr(rr, "latest", lambda store=None: {
        "ok": True, "current_label": "空頭", "data_date": "2026-12-23",
        "current": {"breadth": 32.0, "high_vol": False}, "transitions": 3,
        "classes": {"bull": {"label": "多頭", "valid_days": 80, "fwd20_avg_pct": 1.2, "display_only": False},
                    "bear": {"label": "空頭", "valid_days": 30, "fwd20_avg_pct": -0.5, "display_only": True},
                    "range": {"label": "盤整", "valid_days": 100, "fwd20_avg_pct": None, "display_only": False}}})
    c = oc._card("model", "模型監控", "")
    oc.card_model(c, {})
    f = dict(c["facts"])
    assert f["市場狀態研究分類（不影響訊號）"].startswith("空頭（資料日 2026-12-23；廣度 32.0%；高波動 否）")
    assert "空頭 30 天、未來 20 日平均 -0.50%（少於 60 天，只展示）" in f["研究分類各類樣本"]
    monkeypatch.setattr(rr, "latest", lambda store=None: None)
    c = oc._card("model", "模型監控", "")
    oc.card_model(c, {})
    assert "尚未計算" in dict(c["facts"])["市場狀態研究分類（不影響訊號）"]
