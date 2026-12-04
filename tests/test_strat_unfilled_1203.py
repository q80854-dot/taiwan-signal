"""STRAT-1203-UNFILLED（使用者 12/03 核准）：正式結算時，進場當日買不到（鎖漲停）或開盤已越過目標 1／
已穿過停損 ＝ 未成交，不計績效；規則與回測 _bt_fill_valid 相同。"""
import scanner as scanner_mod
from scanner import TWScanEngine


def _run(monkeypatch, bars):
    from state_store import store
    import data_fetcher, risk_manager
    sig = {"id": "u1", "ticker": "2330.TW", "code": "2330", "name": "測試", "direction": "buy",
           "stop_loss": 95.0, "tp1": 107.5, "tp2": 115.0, "tp3": 125.0, "entry_price": 100.0, "current_price": 100.0,
           "suggested_shares": 1000, "generated_at": "2026-10-01T08:30:00+00:00", "raw_json": "{}"}
    res, unf = [], []
    monkeypatch.setattr(store, "get_pending_signals", lambda *a, **k: [sig])
    monkeypatch.setattr(store, "update_signal_result", lambda *a, **k: res.append(a) or True)
    monkeypatch.setattr(store, "mark_signal_unfilled", lambda *a, **k: unf.append(a) or True)
    monkeypatch.setattr(store, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(risk_manager, "record_signal_loss", lambda *a, **k: None)
    monkeypatch.setattr(data_fetcher, "fetch_ohlcv", lambda t, tf: bars)
    for name in ("send_alert", "send_message", "push_signal_result", "send_signal_result"):
        monkeypatch.setattr(scanner_mod, name, lambda *a, **k: None, raising=False)
    eng = TWScanEngine()
    monkeypatch.setattr(eng, "_call_with_timeout", lambda sec, fn, *a: fn(*a))
    eng._resolve_pending_signals()
    return res, unf


def _bars(rows):
    out = {"dates": [], "opens": [], "highs": [], "lows": [], "closes": []}
    for d, o, h, l, c in rows:
        out["dates"].append(d); out["opens"].append(o); out["highs"].append(h); out["lows"].append(l); out["closes"].append(c)
    return out


def test_gap_above_tp1_is_unfilled(monkeypatch):
    res, unf = _run(monkeypatch, _bars([("2026-10-01", 100, 101, 99, 100), ("2026-10-02", 109, 112, 108, 110)]))
    assert not res and unf and "目標 1" in unf[0][1]


def test_limit_up_locked_is_unfilled(monkeypatch):
    res, unf = _run(monkeypatch, _bars([("2026-10-01", 100, 101, 99, 100), ("2026-10-02", 110, 110, 110, 110)]))
    assert not res and unf and "鎖" in unf[0][1]


def test_gap_below_stop_is_unfilled(monkeypatch):
    res, unf = _run(monkeypatch, _bars([("2026-10-01", 100, 101, 99, 100), ("2026-10-02", 94, 96, 93, 95)]))
    assert not res and unf and "停損" in unf[0][1]


def test_normal_open_is_not_unfilled(monkeypatch):
    res, unf = _run(monkeypatch, _bars([("2026-10-01", 100, 101, 99, 100), ("2026-10-02", 100.5, 109, 100, 108)]))
    assert not unf


def test_store_mark_unfilled_leaves_stats(monkeypatch, tmp_path):
    import state_store as ss
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "u.db"))
    st = ss.StateStore()
    with st._conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)").fetchall()]
        base = {k: None for k in cols}
        base.update(id="x1", ticker="2330.TW", generated_at="2026-10-01T00:00:00+00:00", status="active",
                    result="pending", raw_json="{}")
        keys = [k for k in base if k in cols]
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?'*len(keys))})", [base[k] for k in keys])
    assert st.mark_signal_unfilled("x1", "開盤價已越過目標 1", 109.0, "2026-10-02") is True
    assert st.mark_signal_unfilled("x1", "again") is False          # 只處理未結案
    assert st.get_open_signals() == []
    r = st.get_recent_signals(limit=5, days_back=9999)[0]
    assert r["status"] == "unresolved" and r["result"] == "unfilled"
    perf = st.get_performance_summary()
    assert (perf.get("total") or 0) == 0
