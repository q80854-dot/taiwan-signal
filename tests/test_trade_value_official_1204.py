"""財經觀察員 A2（12/04）：成交值用官方成交金額；盤中即時快照沒有成交金額才估算並標示。"""
import app as app_module
import stock_universe as su


def test_rk_row_prefers_official_trade_value():
    s = {"code": "2360", "name": "致茂", "close": 1250.0, "volume_lots": 7168, "trade_value": 9650351845.0}
    r = app_module._rk_row(s)
    assert r["value_yi"] == 96.5 and r["value_est"] is False


def test_rk_row_estimates_without_official():
    r = app_module._rk_row({"code": "2360", "close": 1250.0, "volume_lots": 7168})
    assert r["value_yi"] == round(1250 * 7168 * 1000 / 1e8, 2) and r["value_est"] is True


def test_twse_openapi_and_csv_carry_trade_value(monkeypatch):
    csv = ("日期,證券代號,證券名稱,成交股數,成交金額,開盤價,最高價,最低價,收盤價,漲跌價差,成交筆數\n"
           "1151202,2360,致茂,\"7,168,180\",\"9,650,351,845\",1415.00,1415.00,1230.00,1250.00,-40.0000,\"8,733\"\n")
    rows = su._parse_stock_day_all_csv(csv)
    assert rows and rows[0]["trade_value"] == 9650351845.0


def test_live_overlay_drops_stale_trade_value(monkeypatch):
    import realtime
    import datetime as dt
    today = realtime.now_tpe().strftime("%Y-%m-%d")
    base = [{"code": "2360", "close": 1250.0, "volume_lots": 7168, "trade_value": 9.6e9, "quote_date": "2000-01-01",
             "market": "TSE"}]
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: base)
    snap = {"at": 1e12, "secs": 1, "quotes": {"2360": (1260.0, 1250.0, 100, "10:00:00", today)}}
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: snap)
    monkeypatch.setattr(su, "snap_is_final", lambda *a, **k: False)
    out = su.build_live_universe()
    assert out[0]["close"] == 1260.0 and "trade_value" not in out[0]


def _html():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[1].joinpath("templates", "dashboard.html").read_text(encoding="utf-8")


def test_labels_tell_the_truth():
    s = _html()
    assert "≈ 為盤中估算" in s                                   # 成交值估算標示
    assert "不含 ETF、注意股與處置股" in s                          # 漲跌家數範圍（財經 A1，暫以揭露處理）
    assert "' · 排除 ETF 與成交量未滿 500 張':' · 含 ETF'" in s       # 篩選只套用在漲跌幅（A11）
    assert "篩選只在全市場前 20 名內進行" in s                       # A12
    assert "x6OtherDay(tx.pcr&&tx.pcr.date,tx.date)" in s          # 期貨卡各區塊日期（A5）
    assert "成交筆數（上市）" in s                                  # 成交統計市場範圍（A14）


def test_large_trader_has_date():
    import taifex
    rows = [{"Date": "20261202", "Contract": "TX", "SettlementMonth": "999912", "TypeOfTraders": "0",
             "Top5Buy": "10", "Top5Sell": "5", "Top10Buy": "20", "Top10Sell": "8", "OIOfMarket": "100"}]
    r = taifex.parse_large(rows)
    assert r["date"] == "2026-12-02" and r["top10_net"] == 12


def test_backtest_ticker_resolves_otc(monkeypatch):
    import stock_universe as su2
    idx = {"6488.TWO": {"code": "6488"}, "2330.TW": {"code": "2330"}}
    monkeypatch.setattr(su2, "get_stock_info_any", lambda t, include_inactive=False: idx.get(t))
    assert app_module._bt_ticker("6488") == "6488.TWO"
    assert app_module._bt_ticker("2330") == "2330.TW"
    assert app_module._bt_ticker("6488.two") == "6488.TWO"


def test_cache_eviction_survives_concurrent_pops(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df, "_CACHE_MAX_ENTRIES", 3)
    monkeypatch.setattr(df, "_cache", {f"ohlcv_{i}": {"data": i, "ts": i} for i in range(5)})
    df._cache_set("ohlcv_new", 1)
    assert len(df._cache) <= 3 and "ohlcv_new" in df._cache


def test_frontend_small_fixes():
    s = _html()
    assert "isNaN(t)?'':new Date(t+8*3600e3)" in s
    assert "['quote','trend','basic','chips'].includes(p.view)" in s
    assert "Date.now()-_rk.at<60e3" in s and "_rk.at=Date.now()" in s


def test_source_attribution_is_honest():
    import pathlib
    s = _html()
    assert "國際行情、匯率、VIX 為 Yahoo Finance 延遲報價" in s
    assert "上市融資金額日增減" in s and "依產生當時可取得的資料自動產生" in s
    rp = pathlib.Path(__file__).resolve().parents[1].joinpath("reports.py").read_text(encoding="utf-8")
    assert "數字皆取自官方" not in rp


def test_background_tabs_do_not_poll():
    s = _html()
    assert "tick();if(!document.hidden&&_due())loadSum();" in s
    assert "if(!document.hidden&&_mktOpenNow())liveQuote(code);" in s


def test_market_env_score_contrast_and_statusbar_fit():
    """設計觀察員 #4：市場環境分數文字依高低用深色（達對比），狀態列左側不換行、來源說明過長時省略。"""
    s = open("templates/dashboard.html", encoding="utf-8").read()
    assert "const E9t=" in s
    assert 'style="color:${E9t(score)}"' in s
    assert ".statusbar>span{white-space:nowrap;flex:none}" in s
    assert ".statusbar>.sb-r{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis}" in s
    assert '<span class="sb-r own-only" title="台股資料來源' in s
