"""2026-12-02 新量化（挑戰者策略）接入介面：上傳驗證、權限、存檔、與影子資料同口徑結算、比較。
設計：docs/design/CHALLENGER_INTERFACE_1202.md。"""
import pytest

import challenger
from state_store import store

TOKEN = "t" * 32


def _payload(**kw):
    p = {"strategy": "quant-v1", "model_version": "2026.12.02-a", "asof_bar_date": "2026-12-01",
         "candidates": [
             {"ticker": "2330.TW", "direction": "buy", "entry": 2280, "stop": 2200, "tp1": 2400, "score": 0.71,
              "reason": "動能＋法人", "features": {"mom20": 0.12}},
             {"ticker": "6488.TWO", "direction": "sell", "entry": 400, "stop": 420, "tp1": 380},
         ]}
    p.update(kw)
    return p


@pytest.fixture(autouse=True)
def _fixed_now(monkeypatch):
    """收件截止（下一交易日 08:30）以「現在」判斷；測試固定在 2026-11-03 18:00，早於所有測試 asof 的截止。"""
    monkeypatch.setattr(challenger, "_now", lambda: challenger.datetime(2026, 11, 3, 18, 0, tzinfo=challenger.TPE))


@pytest.fixture()
def clean():
    challenger.ensure_table()
    import shadow
    shadow.ensure_table()   # summary() 會讀 shadow_signals；單獨執行時表格尚未建立
    with store._conn() as conn:
        conn.execute("DELETE FROM challenger_signals")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM challenger_signals")


def test_validate_accepts_good_rows():
    ok, bad, err = challenger.validate(_payload(), latest_date="2026-12-01")
    assert err is None and len(ok) == 2 and bad == []
    assert ok[0]["code"] == "2330" and ok[0]["bar_date"] == "2026-12-01" and '"mom20"' in ok[0]["features"]


def test_stale_or_future_date_rejects_whole_batch():
    for d, word in (("2026-11-28", "過期"), ("2026-12-02", "未來")):
        ok, bad, err = challenger.validate(_payload(asof_bar_date=d), latest_date="2026-12-01")
        assert ok == [] and word in err                                 # 不把舊資料當今天


def test_bad_rows_rejected_with_reason():
    p = _payload(candidates=[
        {"ticker": "2330", "direction": "buy", "entry": 100, "stop": 95},          # 代號格式
        {"ticker": "2317.TW", "direction": "long", "entry": 100, "stop": 95},      # 方向
        {"ticker": "2317.TW", "direction": "buy", "entry": 100, "stop": 105},      # 停損在錯邊
        {"ticker": "2454.TW", "direction": "buy", "entry": 100, "stop": 99.8},     # 停損距離 < 0.5%
        {"ticker": "2603.TW", "direction": "buy", "entry": 100, "stop": 95, "tp1": 98},  # 停利在錯邊
        {"ticker": "1101.TW", "direction": "buy", "entry": 100, "stop": 95},       # 偏離官方收盤 > 15%
        {"ticker": "2882.TW", "direction": "buy", "entry": 50, "stop": 48},        # 正常
        {"ticker": "2882.TW", "direction": "buy", "entry": 50, "stop": 48},        # 同批重複
    ])
    ok, bad, err = challenger.validate(p, latest_date="2026-12-01",
                                      ref_close=lambda tk: {"1101.TW": 40.0, "2882.TW": 50.5}.get(tk))
    assert err is None and [r["ticker"] for r in ok] == ["2882.TW"]
    reasons = [b["reason"] for b in bad]
    assert len(bad) == 7 and any("格式" in r for r in reasons) and any("錯的一邊" in r for r in reasons)
    assert any("15%" in r for r in reasons) and any("重複" in r for r in reasons)


def test_header_fields_required():
    for kw, word in ((dict(strategy="X Y"), "strategy"), (dict(model_version=""), "model_version"),
                     (dict(asof_bar_date="12/01"), "YYYY-MM-DD"), (dict(candidates="x"), "陣列")):
        assert word in challenger.validate(_payload(**kw), latest_date="2026-12-01")[2]


def test_token_check(monkeypatch):
    monkeypatch.delenv("CHALLENGER_UPLOAD_TOKEN", raising=False)
    assert not challenger.upload_enabled() and not challenger.token_ok("Bearer " + TOKEN)
    monkeypatch.setenv("CHALLENGER_UPLOAD_TOKEN", "short")
    assert not challenger.token_ok("Bearer short")                     # 太短的 token 視為未設定
    monkeypatch.setenv("CHALLENGER_UPLOAD_TOKEN", TOKEN)
    assert challenger.token_ok("Bearer " + TOKEN) and not challenger.token_ok("Bearer " + "x" * 32)
    assert not challenger.token_ok(TOKEN)                              # 必須是 Bearer


def test_save_first_upload_wins(clean):
    ok, _, _ = challenger.validate(_payload(), latest_date="2026-12-01")
    assert challenger.save(ok) == {"inserted": 2, "duplicate": 0}
    ok2, _, _ = challenger.validate(_payload(candidates=[{"ticker": "2330.TW", "direction": "buy", "entry": 2300,
                                                           "stop": 2100}]), latest_date="2026-12-01")
    assert challenger.save(ok2) == {"inserted": 0, "duplicate": 1}       # 不允許事後改答案
    with store._conn() as conn:
        assert conn.execute("SELECT entry FROM challenger_signals WHERE ticker='2330.TW'").fetchone()[0] == 2280


def test_resolve_uses_shadow_settlement(clean, monkeypatch):
    import shadow
    ok, _, err = challenger.validate(_payload(asof_bar_date="2026-11-03"), latest_date="2026-11-03")
    assert err is None and len(ok) == 2
    challenger.save(ok)
    bars = {"2330.TW": [{"bar_date": "2026-11-03", "open": 2270, "high": 2290, "low": 2260, "close": 2280},
                        {"bar_date": "2026-11-04", "open": 2285, "high": 2300, "low": 2190, "close": 2195}]}
    monkeypatch.setattr(shadow, "_load_bars", lambda tickers, since: bars)
    seen = []

    def fake_track(row, b, exp):
        seen.append(row["ticker"])
        return {"r": -1.12, "status": "final", "exit_date": "2026-11-04"}
    monkeypatch.setattr(shadow, "_champion_track", fake_track)
    out = challenger.resolve_pending()
    assert out["final"] == 1 and seen == ["2330.TW"]                    # 6488 沒有日 K：未逾期前保留 pending
    with store._conn() as conn:
        r = dict(conn.execute("SELECT * FROM challenger_signals WHERE ticker='2330.TW'").fetchone())
    assert r["status"] == "closed" and r["champion_r"] == -1.12 and r["exit_date"] == "2026-11-04"


def test_summary_and_upload_route(clean, monkeypatch):
    import app as app_module
    client = app_module.app.test_client()
    monkeypatch.delenv("CHALLENGER_UPLOAD_TOKEN", raising=False)
    assert client.post("/api/public/challenger/upload", json=_payload()).status_code == 403   # 預設關閉
    monkeypatch.setenv("CHALLENGER_UPLOAD_TOKEN", TOKEN)
    assert client.post("/api/public/challenger/upload", json=_payload()).status_code == 401
    monkeypatch.setattr(challenger, "latest_trading_date", lambda: "2026-12-01")
    import stock_universe
    monkeypatch.setattr(stock_universe, "get_stock_info_any", lambda tk: {"close": {"2330.TW": 2275, "6488.TWO": 401}[tk]})
    r = client.post("/api/public/challenger/upload", json=_payload(), headers={"Authorization": "Bearer " + TOKEN})
    assert r.status_code == 200 and r.get_json()["accepted"] == 2
    r = client.post("/api/public/challenger/upload", json=_payload(asof_bar_date="2026-11-30"),
                    headers={"Authorization": "Bearer " + TOKEN})
    assert r.status_code == 422 and "過期" in r.get_json()["error"]
    s = challenger.summary()["quant-v1"]
    assert s["rows"] == 2 and s["pending"] == 2 and s["promotion_gate"]["ready"] is False


# ───────── 2026-12-02 Codex 審查 [25][29][30] ─────────
def test_submit_cutoff_next_trading_day_0830(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "_is_holiday", lambda d: False)
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    assert challenger.submit_cutoff("2026-12-01").strftime("%Y-%m-%d %H:%M") == "2026-12-02 08:30"   # 週二→週三
    assert challenger.submit_cutoff("2026-12-04").strftime("%Y-%m-%d %H:%M") == "2026-12-07 08:30"   # 週五→下週一


def test_upload_after_next_open_rejected(monkeypatch):
    """官方日行情還沒更新到今天的盤中時段，最新交易日仍是昨天——此時才上傳昨天的候選＝可能已看到今天走勢，整批拒收。"""
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    monkeypatch.setattr(challenger, "_now", lambda: challenger.datetime(2026, 12, 2, 10, 0, tzinfo=challenger.TPE))
    ok, bad, err = challenger.validate(_payload(), latest_date="2026-12-01")
    assert ok == [] and err and "截止" in err
    monkeypatch.setattr(challenger, "_now", lambda: challenger.datetime(2026, 12, 2, 8, 29, tzinfo=challenger.TPE))
    ok, bad, err = challenger.validate(_payload(), latest_date="2026-12-01")
    assert err is None and len(ok) == 2


def test_save_duplicate_is_atomic_no_error(clean):
    ok, _, _ = challenger.validate(_payload(), latest_date="2026-12-01")
    assert challenger.save(ok) == {"inserted": 2, "duplicate": 0}
    assert challenger.save(ok) == {"inserted": 0, "duplicate": 2}     # 重送不報錯、不多寫


def test_export_csv_neutralizes_formulas(clean):
    p = _payload()
    p["candidates"][0]["reason"] = "=HYPERLINK(\"http://x\",\"y\")"
    ok, _, _ = challenger.validate(p, latest_date="2026-12-01")
    challenger.save(ok)
    text, n = challenger.export_csv()
    assert n == 2 and "'=HYPERLINK" in text and "\n=HYPERLINK" not in text and ",=HYPERLINK" not in text
