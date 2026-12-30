"""站主 12/30 核准：組合回測天數與平均持倉不含暖身期、期末估值報酬率分母、週線對照日誌。"""
import logging

import pandas as pd

import data_fetcher as df
from tests.test_bt_audit_1220 import _stock, env  # noqa: F401


def test_portfolio_days_and_average_skip_warmup(env):  # noqa: F811
    env.feed = {"X": _stock(n=200)}
    env.engine = "port"
    r = env.bt.portfolio_backtest_tw(tickers=["X"], min_score=60)
    total, warm = len(r["dates"]), r["n_warmup_days"]
    assert warm == 130 and r["n_days"] == total - warm == 200 - warm
    assert str(r["n_days"]) in str(r["metrics_basis"])                 # 和口徑說明寫的天數相同
    assert r["trades"] and r["avg_concurrent"] > 0
    held = r["avg_concurrent"] * r["n_days"]
    assert abs(held - round(held)) < 0.005 * r["n_days"] + 1e-9 and r["avg_concurrent"] <= r["max_concurrent"]
    assert r["avg_concurrent"] > held / total                        # 不再被暖身期攤薄


def test_portfolio_without_tradable_days_shows_no_average(env):  # noqa: F811
    env.feed = {"X": _stock(n=130)}
    env.engine = "port"
    r = env.bt.portfolio_backtest_tw(tickers=["X"], min_score=60)
    if not r.get("error"):
        assert r["n_days"] == 0 and r["avg_concurrent"] is None


def test_terminal_value_return_uses_capital_before_exit(env):  # noqa: F811
    f = _stock(n=153)
    f["closes"][-1], f["highs"][-1] = 104, 104.5
    env.feed, env.shares = {"X": f}, 5000
    t = env.single()["trades"][-1]
    assert t["result"] == "forced_close" and t["pnl_twd"] > 0
    assert t["pnl_pct"] == t["return_pre_exit_pct"]


def _frame(rows):
    return pd.DataFrame([{"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1000} for _, c in rows], index=pd.to_datetime([d for d, _ in rows]))


def test_weekly_diag_only_logs(caplog, monkeypatch):
    monkeypatch.setattr(df, "_WK_DIAG", {"day": "", "n": 0})
    inc, full = _frame([("2026-12-21", 16.75), ("2026-12-28", 16.9)]), _frame([("2026-12-17", 15.3), ("2026-12-24", 16.8)])
    with caplog.at_level(logging.INFO, logger=df.logger.name):
        df._weekly_diag("9001.TW", [{"bar_date": "2026-12-21", "close": 15.3}], inc, full)
    m = caplog.records[-1].getMessage()
    assert "快取 2026-12-21（一）15.3" in m and "指定起始日 2026-12-21（一）16.75" in m and "整段 2026-12-17（四）15.3" in m and "共 2 根" in m
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=df.logger.name):
        for _ in range(40):
            df._weekly_diag("9001.TW", None, None, None)
    assert len(caplog.records) == 19                                   # 一天最多 20 筆
    monkeypatch.setattr(df, "_WK_DIAG", {"day": "", "n": 0})
    df._weekly_diag("9001.TW", object(), object(), object())             # 壞輸入也不丟例外


def test_weekly_redo_writes_the_same_bars(monkeypatch):
    """加了日誌，寫進快取的仍是整段抓回來的那一份。"""
    import state_store
    full = _frame([(d.strftime("%Y-%m-%d"), 20.0 + i / 10) for i, d in enumerate(pd.date_range(end="2026-12-28", periods=30, freq="7D"))])
    inc = _frame([("2026-12-21", 99.0), ("2026-12-28", 99.0)])
    wrote, last = [], {}

    class Store:
        def get_ohlcv_last_date(self, t, k):
            return (df.datetime.now(df.timezone.utc) + df.timedelta(hours=8)).strftime("%Y-%m-%d")

        def get_cached_ohlcv_bars(self, t, k, limit=300):
            if wrote:
                return [dict(b, bar_date=b["date"], volume=1) for b in wrote[-1]]
            return [{"bar_date": "2026-12-21", "close": 22.8, "volume": 1}, {"bar_date": "2026-12-28", "close": 22.9, "volume": 1}]

        def upsert_ohlcv_bars(self, t, k, bars):
            wrote.append(bars)
    monkeypatch.setattr(state_store, "store", Store())
    monkeypatch.setattr(df, "YFINANCE_OK", True)
    monkeypatch.setattr(df, "_yf_history", lambda t, **kw: last.setdefault("full", full) if "period" in kw else inc)
    for boom in (False, True):
        wrote.clear()
        if boom:
            monkeypatch.setattr(df.logger, "info", lambda *a, **k: None)
        out = df._fetch_ohlcv_incremental("9001.TW", "weekly")
        assert "full" in last and out["closes"][-1] == 22.9 and len(wrote[-1]) == 30
