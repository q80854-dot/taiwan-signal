"""LIVE01（第三階段審查）：持倉現價已到/穿越出場線 → breached（已觸及待確認），不與「近出場線」混淆。

2026-12-04：持倉狀態改由正式結算的逐棒規則產生（Codex 網站出場線 r1）。
- 日線 K 棒本身已穿越出場線 → 依結算規則已出場（exited），不再顯示 breached；
- 日線未穿越、但盤中現價（current_price）已到/穿越出場線 → breached，並給穿越幅度 breach_pct。
"""
import app as app_module


def _patch_bars(monkeypatch, o, h, l, c, sig_close, final=0):
    """比照 fetch_ohlcv：current_price＝末棒收盤；final=0 表示末棒是盤中未收盤（即時觸及看當日最不利價）。"""
    rows = [("2026-10-01", sig_close, sig_close, sig_close, sig_close), ("2026-10-02", o, h, l, c)]
    data = {"current_price": c, "dates": [r[0] for r in rows], "opens": [r[1] for r in rows],
            "highs": [r[2] for r in rows], "lows": [r[3] for r in rows], "closes": [r[4] for r in rows],
            "last_bar_final": final}
    monkeypatch.setattr(app_module, "_bars_since", lambda ticker, gen: (data, [1]))


def _row(direction, entry, sl, tp1, tp2, tp3):
    return {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": direction,
            "entry_price": entry, "current_price": entry, "stop_loss": sl, "tp1": tp1, "tp2": tp2, "tp3": tp3,
            "suggested_shares": 3000, "generated_at": "2026-10-01T08:30:00Z", "result": "pending",
            "status": "active"}


SHORT = ("sell", 668, 721.44, 600, 560, 520)
LONG = ("buy", 100, 95, 106, 108, 110)


def test_short_breached_when_price_at_or_above_stop(monkeypatch):
    _patch_bars(monkeypatch, 668, 729, 660, 690, 668)          # 盤中空單最高 729 ≥ 停損 721.44 → 已觸及待確認
    out = app_module._position_view(_row(*SHORT))
    assert out["breached"] is True
    assert out["breach_pct"] == round((729 - 721.44) / 721.44 * 100, 2)


def test_short_not_breached_when_price_below_stop(monkeypatch):
    _patch_bars(monkeypatch, 668, 700, 660, 690, 668)
    out = app_module._position_view(_row(*SHORT))
    assert out["breached"] is False
    assert "breach_pct" not in out


def test_long_breached_when_price_at_or_below_stop(monkeypatch):
    _patch_bars(monkeypatch, 100, 101, 94, 97, 100)            # 盤中多單最低 94 ≤ 停損 95 → 已觸及待確認
    out = app_module._position_view(_row(*LONG))
    assert out["breached"] is True
    assert out["breach_pct"] == round((95 - 94) / 95 * 100, 2)


def test_long_not_breached_when_price_above_stop(monkeypatch):
    _patch_bars(monkeypatch, 100, 101, 96, 98, 100)
    out = app_module._position_view(_row(*LONG))
    assert out["breached"] is False


def test_daily_bar_through_stop_is_exited_not_breached(monkeypatch):
    _patch_bars(monkeypatch, 100, 101, 93, 94, 100, final=1)   # 已收盤日線低點 93 已穿停損 → 依結算規則已出場
    out = app_module._position_view(_row(*LONG))
    assert out.get("exited") is True and "breached" not in out
