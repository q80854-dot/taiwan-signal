"""2026-12-09 站主回報「可用現金 79 萬＋持股市值，跟權益曲線對不起來」：
- 可用現金＝起始資金＋全部已實現損益−多單成本（原本沒加已實現損益）；已實現讀不到時留空，不當成 0。
- 帳戶淨值＝起始資金＋已實現＋未實現。
- 權益曲線用全部已平倉（原本只用最近 100 筆，超過 100 筆時起點從中途開始卻以全部本金起算）。"""
from datetime import datetime, timedelta

import pytest

import app as app_module


def _v(direction, shares, entry, last, stop):
    return {"direction": direction, "shares": shares, "entry": entry, "last": last, "stop": stop}


def test_cash_includes_realized_and_equity_total():
    views = [_v("buy", 1000, 200, 206, 190), _v("buy", 1000, 22, 22.3, 21)]          # 成本 222,000；市值 228,300
    acc = app_module._account_aggregates(views, balance=1_000_000, realized=-124_000)
    assert acc["cash_available"] == 1_000_000 - 124_000 - 222_000
    assert acc["realized_pnl_total"] == -124_000
    assert acc["equity_total"] == 1_000_000 - 124_000 + 6_300
    assert acc["equity_total"] == acc["cash_available"] + acc["long_market_value"]   # 現金＋持股市值＝帳戶淨值（只有多單時）


def test_realized_unreadable_leaves_cash_and_equity_blank():
    acc = app_module._account_aggregates([_v("buy", 100, 100, 101, 95)], balance=1_000_000, realized=None)
    assert acc["cash_available"] is None and acc["equity_total"] is None and acc["realized_pnl_total"] is None
    assert acc["long_cost"] == 10_000                                                  # 其他欄位照算


def test_short_unrealized_counts_in_equity_not_cash():
    acc = app_module._account_aggregates([_v("sell", 100, 600, 610, 630)], balance=500_000, realized=5_000)
    assert acc["cash_available"] == 505_000 and acc["equity_total"] == 505_000 - 1_000


@pytest.fixture
def real_store(monkeypatch, tmp_path):
    import state_store as ss
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "eq.db"))
    st = ss.StateStore()
    monkeypatch.setattr(ss, "store", st)
    return st


def _closed(st, sid, day, pnl, code="2330", direction="buy"):
    utc = (datetime.strptime(day, "%Y-%m-%d") + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    with st._conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)").fetchall()]
        row = {k: None for k in cols}
        row.update(id=sid, ticker=f"{code}.TW", code=code, name="x", direction=direction, score=80, current_price=100,
                   entry_price=100, stop_loss=95, tp1=110, generated_at="2026-09-01T00:00:00+00:00", status="closed",
                   result="sl" if pnl < 0 else "tp1", pnl_twd=pnl, closed_at=utc, raw_json="{}")
        keys = [k for k in row if k in cols]
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})", [row[k] for k in keys])


def test_curve_uses_all_closed_trades_and_matches_realized_total(real_store, monkeypatch):
    import config
    monkeypatch.setattr(config, "ACCOUNT_BALANCE_TWD", 1_000_000)
    d0 = datetime(2026, 9, 1)
    for i in range(130):                                                   # 超過 100 筆
        _closed(real_store, i + 1, (d0 + timedelta(days=i % 90)).strftime("%Y-%m-%d"), -1000 if i % 3 else 500)
    _closed(real_store, 999, "2026-10-05", -50_000, code="00679B", direction="sell")   # ETF 放空：研究用途，不計
    pf = real_store.get_performance_summary()
    assert pf["equity_curve_basis"] == "all"
    assert len(pf["equity_curve"]) == 131                                  # 起始點＋130 筆（ETF 放空不計）
    st, tot = real_store.realized_pnl_total()
    assert st == "ok" and tot == pf["total_pnl"]
    assert pf["equity_curve"][-1]["balance"] == 1_000_000 + tot            # 曲線終點＝起始資金＋全部已實現
    assert pf["equity_curve"][1]["date"] == "2026-09-01"


def test_realized_total_error_is_not_zero(real_store, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(real_store, "_conn", boom)
    assert real_store.realized_pnl_total() == ("error", None)


def test_frontend_uses_backend_cash_and_shows_net_worth():
    src = open("templates/dashboard.html", encoding="utf-8").read()
    assert "cash=cashA!=null?Math.max(0,cashA):0" in src and "bal-longCost" not in src
    assert "kpi('帳戶淨值'" in src and "起始資金＋已實現損益−多單成本" in src
    assert "只計已平倉的已實現損益" in src


# ── Codex 第 4 輪 B1～B3 ──
def test_open_etf_short_not_in_equity_total():
    """B2：ETF 放空只算研究用途；已實現不計，未持倉的未實現也不可算進帳戶淨值。"""
    v = [dict(_v("sell", 1000, 30, 28, 32), code="00679B"), dict(_v("sell", 100, 600, 610, 630), code="2330")]
    acc = app_module._account_aggregates(v, balance=500_000, realized=0)
    assert acc["equity_total"] == 500_000 - 1_000                         # 只含 2330 空單的 −1,000
    assert acc["unrealized_pnl"] == 2_000 - 1_000                         # 未實現欄位照舊含全部部位


def _raw_closed(st, sid, pnl, closed_at, code, direction):
    with st._conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)").fetchall()]
        row = {k: None for k in cols}
        row.update(id=sid, ticker="x", code=code, name="x", direction=direction, score=80, current_price=100,
                   entry_price=100, stop_loss=95, tp1=110, generated_at="2026-09-01T00:00:00+00:00", status="closed",
                   result="tp1", pnl_twd=pnl, closed_at=closed_at, raw_json="{}")
        keys = [k for k in row if k in cols]
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})", [row[k] for k in keys])


def test_realized_curve_and_total_pnl_same_population(real_store, monkeypatch):
    """B1：缺平倉時間、方向／代碼空值的列，已實現、績效總損益、曲線三者口徑一致。"""
    import config
    monkeypatch.setattr(config, "ACCOUNT_BALANCE_TWD", 1_000_000)
    _closed(real_store, 1, "2026-09-02", 3_000)
    _raw_closed(real_store, 2, 700, None, "2317", "buy")                  # 缺平倉時間
    _raw_closed(real_store, 3, -400, "2026-09-03T06:00:00+00:00", "0050", None)   # 方向空值、代碼 00 開頭
    pf = real_store.get_performance_summary()
    st, tot = real_store.realized_pnl_total()
    assert st == "ok" and tot == 3_000 + 700 - 400 == pf["total_pnl"]
    assert pf["equity_curve_undated"] == 1 and pf["equity_curve_undated_pnl"] == 700
    assert pf["equity_curve"][-1]["balance"] + pf["equity_curve_undated_pnl"] == 1_000_000 + tot
    assert len(pf["equity_curve"]) == 3                                   # 起始＋兩筆有日期


def test_all_rows_unreadable_marks_curve_unavailable(real_store, monkeypatch):
    """B3：全部已平倉讀不到時不退回最近 100 筆（起點會錯），曲線留空並標示。"""
    _closed(real_store, 1, "2026-09-02", 3_000)

    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(real_store, "closed_pnl_rows", boom)
    pf = real_store.get_performance_summary()
    assert pf["equity_curve_basis"] == "unavailable" and pf["equity_curve"] == [] and pf["max_drawdown"] is None


def test_frontend_shows_unavailable_and_undated_note():
    src = open("templates/dashboard.html", encoding="utf-8").read()
    assert src.count("equity_curve_basis==='unavailable'") >= 2 and "資金曲線暫時無法讀取" in src
    assert "筆平倉缺日期" in src


# ── Codex 第 5 輪 ──
def test_missing_shares_not_treated_as_zero():
    v = [_v("buy", None, 100, 101, 95)]
    acc = app_module._account_aggregates(v, balance=1_000_000, realized=0)
    assert acc["cash_available"] is None and acc["equity_total"] is None and acc["long_cost"] is None
    assert acc["long_market_value"] is None and acc["unrealized_pnl"] is None


def test_research_short_missing_price_does_not_blank_equity():
    v = [_v("buy", 1000, 100, 101, 95), dict(_v("sell", 1000, 30, None, 32), code="00679B")]
    acc = app_module._account_aggregates(v, balance=1_000_000, realized=0)
    assert acc["equity_total"] == 1_000_000 + 1_000                      # ETF 放空不計入，缺價也不讓淨值留空
    assert acc["unrealized_pnl"] is None                                  # 全部部位的未實現照舊留空


def test_unavailable_curve_not_cached(real_store, monkeypatch):
    import app as app_module
    monkeypatch.setattr(app_module, "_PERF_CACHE", {"t": 0.0, "v": None})
    monkeypatch.setattr(real_store, "get_performance_summary", lambda: {"equity_curve_basis": "unavailable"})
    app_module._perf_summary_cached(real_store)
    assert app_module._PERF_CACHE["v"] is None


# ── Codex 第 6 輪 ──
def test_unknown_direction_is_a_gap_not_research_short():
    v = [dict(_v(None, 1000, 30, 31, 28), code="0050")]
    acc = app_module._account_aggregates(v, balance=1_000_000, realized=0)
    assert acc["equity_total"] is None                                   # 方向不明：無法判斷是否研究部位，淨值留空


def test_frontend_uses_backend_null_and_skips_unavailable_cache():
    src = open("templates/dashboard.html", encoding="utf-8").read()
    assert "const mvLong=aH('long_market_value')?acc.long_market_value" in src   # 後端回 null 就照 null，不在前端以 0 股重算
    assert "j.equity_curve_basis==='unavailable'" in src                         # 曲線讀不到的績效不進前端快取


def test_unknown_direction_blanks_all_direction_dependent_amounts():
    v = [_v("buy", 1000, 100, 101, 95), dict(_v(None, 1000, 50, 51, 48), code="2317")]
    acc = app_module._account_aggregates(v, balance=1_000_000, realized=0)
    for k in ("cash_available", "equity_total", "unrealized_pnl", "cur_risk", "short_notional", "long_cost"):
        assert acc[k] is None, k
    assert acc["n_long"] == 1 and acc["n_short"] == 0 and acc["direction_missing"] == 1
