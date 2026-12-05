"""2026-12-03（策略稽核 P0-1）：持有期 60 天，持倉頁／組合風險不能只看近 30 天的訊號。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import pathlib

SRC = app_source()


def test_open_signals_have_no_date_window(tmp_path, monkeypatch):
    import state_store as ss
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "t.db"))
    st = ss.StateStore()
    old = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    with st._conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)").fetchall()]
        base = {k: None for k in cols if k != "id"}
        base.update(ticker="2330.TW", generated_at=old, status="active", result="pending")
        keys = [k for k in base if k in cols]
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?'*len(keys))})",
                  [base[k] for k in keys])
    assert st.get_recent_signals(limit=60, days_back=30) == []           # 舊窗：看不到
    rows = st.get_open_signals()
    assert len(rows) == 1 and rows[0]["ticker"] == "2330.TW"             # 新：看得到
    assert "scan_slot" in rows[0]


def test_positions_and_risk_use_open_query():
    for fn in ("def api_positions", "def api_risk_portfolio"):
        i = SRC.index(fn)
        assert "store.get_open_signals(" in SRC[i:i + 1500], fn          # 12/05：組合風險改用 strict=True
