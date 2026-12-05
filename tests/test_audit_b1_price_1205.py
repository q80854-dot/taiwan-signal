"""2026-12-05 全系統稽核第 1 批 NEW-08：持倉取不到現價時，不得拿進場價代替（畫面會顯示成損益 0%）。"""
import re

import app as app_module


def _row(direction="buy", entry=100, sl=95):
    return {"id": 1, "ticker": "X.TW", "code": "0001", "name": "測試", "direction": direction,
            "entry_price": entry, "stop_loss": sl, "tp1": 110, "generated_at": "2026-10-01",
            "result": "pending", "status": "active", "suggested_shares": 1000}


def test_no_price_leaves_last_and_pnl_empty(monkeypatch):
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: ({}, []))
    out = app_module._position_view(_row())
    assert out["last"] is None and out["price_unavailable"] is True and out["last_date"] is None
    for k in ("r_now", "pnl_now_pct", "cushion_pct", "breached", "progress"):
        assert k not in out, k


def test_price_from_last_close_carries_its_date(monkeypatch):
    data = {"dates": ["2026-12-03", "2026-12-04"], "closes": [101, 102], "highs": [103, 103], "lows": [99, 99]}
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: (data, [0, 1]))
    out = app_module._position_view(_row())
    assert out["last"] == 102 and out["last_date"] == "2026-12-04" and out["price_unavailable"] is False
    assert out["pnl_now_pct"] == 2.0


def test_fetch_error_counts_as_missing_price(monkeypatch):
    def boom(t, g):
        raise RuntimeError("timeout")
    monkeypatch.setattr(app_module, "_bars_since", boom)
    out = app_module._position_view(_row())
    assert out.get("last") is None
    acc = app_module._account_aggregates([out], 1_000_000)
    assert acc["price_missing"] == 1 and acc["unrealized_pnl"] is None


def test_aggregates_null_when_any_price_missing():
    ok = {"shares": 1000, "entry": 100, "last": 110, "stop": 95, "direction": "buy"}
    miss = {"shares": 1000, "entry": 50, "last": None, "stop": 45, "direction": "buy"}
    acc = app_module._account_aggregates([ok, miss], 1_000_000)
    assert acc["price_missing"] == 1
    for k in ("long_market_value", "short_notional", "unrealized_pnl", "cur_risk"):
        assert acc[k] is None, k
    assert acc["long_cost"] == 150_000 and acc["cash_available"] == 850_000 and acc["n_long"] == 2
    acc2 = app_module._account_aggregates([ok], 1_000_000)
    assert acc2["price_missing"] == 0 and acc2["unrealized_pnl"] == 10_000 and acc2["long_market_value"] == 110_000


def _h8():
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    return src, src[src.index("function h8Draw(){"):src.index("function h8Trades(")]


def test_frontend_does_not_fall_back_to_entry_price():
    src, h8 = _h8()
    assert not re.search(r"p\.last\|\|p\.entry", src)          # 整份前端都不再用進場價代替現價
    assert "pm=op.some(p=>p.last==null)" in h8
    assert "p.last==null?[!p.stop?'現價暫缺・缺停損價':'現價暫缺',!p.stop?'alert':'warn']" in h8
    assert "cost&&un!=null?" in h8                              # 未實現損益未知時不顯示 0.00%
    assert "last=p.last==null?NaN:Number(p.last)" in src        # 總覽持倉卡：Number(null)=0 會算成 −100%


def test_progress_dots_hidden_without_price():
    """審查 P3-3：沒有現價時 progress/entry_mark 不存在，不可用 ||0 畫在停損端（看起來像已到停損）。"""
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    h8 = src[src.index("function h8Draw()"):src.index("function h8Trades(")]
    assert "(p.progress||0)" not in h8 and "(p.entry_mark||0)" not in h8
    assert "p.progress==null?''" in h8 and "p.entry_mark==null?''" in h8
    ruler = src[src.index("if(p.progress!==undefined&&p.progress!==null){"):]
    assert ruler.index("(p.entry_mark||0)") < 600                    # 另一處進度尺本來就有「有 progress 才畫」的保護


def test_allocation_discloses_cost_estimate_when_price_missing():
    src = open(app_module.app.root_path + "/templates/dashboard.html", encoding="utf-8").read()
    assert "pm?'依市值（缺現價的部位以進場價估算占比）'" in src
