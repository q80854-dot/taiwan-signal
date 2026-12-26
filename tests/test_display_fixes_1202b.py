"""第三方複測（2026-12-02）顯示層修正：—%、-0、無成交頁首、配色、K 線標籤、漲跌停日期。只影響畫面。"""
import os, re, json
import subprocess as _subprocess

SRC = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
           encoding="utf-8").read()


_V5NUM = re.search(r"const v5Num=[^\n]*", SRC).group(0)


class subprocess:                                     # 2026-12-06：被抽出執行的函式改用共用 v5Num，node 片段前自動補上定義
    @staticmethod
    def run(args, *a, **k):
        if list(args[:2]) == ["node", "-e"] and "const v5Num=" not in args[2]:
            args = [args[0], args[1], _V5NUM + "\n" + args[2]]
        return _subprocess.run(args, *a, **k)


def _fn(name):
    m = re.search(r"const " + name + r"=\(.*?\};", SRC, re.S)
    assert m, name
    out = m.group(0)
    return out


def test_number_helpers_no_dash_percent_no_negative_zero():
    js = "\n".join([_fn("v5F"), _fn("v5S"), re.search(r"const v5SP=.*?;\n", SRC).group(0)]) + """
    console.log(JSON.stringify([v5F(-0.001,2),v5S(-0.004,2),v5SP(null,1),v5FP(undefined,1),v5SP(1.234,1),v5FP(-2.5,1),v5S(3,0),v5S(-3,0)]));"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == ["0.00", "0.00", "—", "—", "+1.2%", "-2.5%", "+3", "−3"]


def test_no_raw_percent_suffix_on_helpers():
    assert not re.search(r"\$\{v5[SF]\([^{}]*\)\}%", SRC)
    assert not re.search(r"v5[SF]\((?:[^()]|\([^()]*\))*\)\+'%'", SRC)


def test_no_trade_header_and_limit_date():
    assert "今日尚無成交 · 參考價（昨收）" in SRC and "當日無成交" in SRC
    assert "const ch=info.no_trade_today||info.no_trade_date||info.close==null?null:" in SRC
    assert "交易所即時報價沒有提供漲跌停價" in SRC and " 盤）</small>" in SRC


def test_colors_follow_preference_and_tags_stay_in_chart():
    assert ".r-lv b.u{color:var(--up)}.r-lv b.d{color:var(--down)}" in SRC
    assert "rgba(200,16,46" not in SRC and "rgba(14,159,110" not in SRC
    # 12/26：主圖高度可變（全螢幕），上限改成圖底 YB＋4；12/27 桌機預設高度改 340（手機最多 360），YB 一律跟著高度算
    assert "for(let i=tg.length-1,mx=YB+4;i>=0;i--)" in SRC and "vo.m||340,YB=12+MH" in SRC


def test_no_trade_clears_change():
    import inspect, stock_universe
    assert 's2["change"] = None                 # 沒成交就沒有今天的漲跌' in inspect.getsource(stock_universe)


def test_missing_ratio_operands_and_split_periods():
    js = re.search(r"const v5Pct=[^\n]*", SRC).group(0) + "\n" + "console.log(JSON.stringify([v5Pct(null,100),v5Pct(5,0),v5Pct(5,'' ),v5Pct(25,100)]));"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == [None, None, None, 25]
    assert "v5FP(B.cash/assets" not in SRC and "v5FP(li/assets" not in SRC
    assert "借券近 ${ld.length} 個交易日" in SRC and "Math.max(ld.length,dt.length)" not in SRC
    assert "info.from_master&&!info.traded_on_quote_date&&info.quote_date?'當日無成交':'行情暫缺'" in SRC and '缺現金資料，無法畫出組成' in SRC


def _instrument(monkeypatch, info, quote, bar):
    import app as A, realtime, finmind_data, stock_universe
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setattr(stock_universe, "get_stock_info_any",
                        lambda t, include_inactive=False: dict(info) if t == "2330.TW" else None)
    monkeypatch.setattr(realtime, "get_quote", lambda c, m=None: dict(quote) if quote else None)
    monkeypatch.setattr(finmind_data, "latest_official_bar", lambda c: dict(bar) if bar else None)
    return A.app.test_client().get("/api/instruments/2330").get_json()["info"]


def _today():
    import realtime
    return realtime.now_tpe().strftime("%Y-%m-%d")


BASE = {"code": "2330", "name": "台積電", "market": "TSE", "close": 100.0, "change": 0.0, "change_pct": 0.0,
        "quote_date": "2026-11-27"}


def test_instrument_intraday_no_trade_with_prev_close(monkeypatch):
    inf = _instrument(monkeypatch, BASE, {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": _today()}, None)
    assert inf["no_trade_today"] is True and inf["close"] == 101.0 and inf["change"] is None and inf["change_pct"] is None
    assert inf["quote_date"] == _today() and inf.get("open") is None and inf.get("high") is None   # 不掛在更早的日期、不沿用舊開高低


def test_instrument_same_day_official_trade_replaces_intraday_no_trade(monkeypatch):
    d = _today()
    bar = {"date": d, "close": 103.0, "change": 2.0, "change_pct": 1.98, "open": 101, "high": 104, "low": 100, "volume_lots": 9}
    inf = _instrument(monkeypatch, BASE, {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": d}, bar)
    assert inf["close"] == 103.0 and not inf.get("no_trade_today") and inf["open"] == 101


def test_instrument_no_prev_close_does_not_use_older_official_close(monkeypatch):
    """MIS 沒給昨收、官方日線停在更早的日子：價格留空，不把較早的收盤當昨收（Codex 第 4 輪）。"""
    bar = {"date": "2026-11-30", "close": 100.0, "change": 1.0, "change_pct": 1.0, "open": 99, "high": 101, "low": 98,
           "volume_lots": 10}
    inf = _instrument(monkeypatch, BASE, {"price": None, "prev_close": None, "volume_lots": 0, "date": _today()}, bar)
    assert inf["no_trade_today"] is True and inf["close"] is None and inf["quote_date"] == _today()


def test_instrument_same_day_official_trade_replaces_master_no_trade(monkeypatch):
    """掛牌表同日標無成交、官方同日日線有成交：整組接手（Codex 第 4 輪）。"""
    d = _today()
    info = dict(BASE, close=None, change=None, change_pct=None, quote_date=d, from_master=True, traded_on_quote_date=False)
    bar = {"date": d, "close": 105.0, "change": 2.0, "change_pct": 1.94, "open": 103, "high": 106, "low": 102,
           "volume_lots": 50}
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 103.0, "volume_lots": 0, "date": d}, bar)
    assert inf["close"] == 105.0 and inf["change"] == 2.0 and inf["traded_on_quote_date"] is True
    assert not inf.get("no_trade_today")


def test_same_day_master_no_trade_uses_mis_prev_close(monkeypatch):
    d = _today()
    info = dict(BASE, close=None, change=None, change_pct=None, quote_date=d, from_master=True, traded_on_quote_date=False)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": d}, None)
    assert inf["no_trade_today"] is True and inf["close"] == 101.0 and inf["from_master"] is False


def test_older_fugle_does_not_override_mis_no_trade(monkeypatch):
    import realtime
    d = _today()
    monkeypatch.setattr(realtime, "_cache", {})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {"2330": {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": d}})
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: {"price": 99.0, "date": "2000-01-03"})
    q = realtime.get_quote("2330", "TSE")
    assert q["price"] is None and q["date"] == d
    # 同日的富果成交價照常採用（同一代號、清快取）；富果今天的列須過逐列檢查、市場相符、昨收等於官方（Codex 12/08 第 9 輪）
    import pytz
    from datetime import datetime as _dt
    _n = pytz.timezone("Asia/Taipei").localize(_dt.strptime(d, "%Y-%m-%d").replace(hour=11))
    monkeypatch.setattr(realtime, "now_tpe", lambda: _n)
    monkeypatch.setattr(realtime, "_off_cache", {"day": d, "map": {"2330": 101.0}, "at": 0})
    monkeypatch.setattr(realtime, "_bk_health", {k: dict(v, demoted_until=0) for k, v in realtime._bk_health.items()})
    monkeypatch.setattr(realtime, "fetch_fugle", lambda c: {"code": "2330", "price": 102.0, "date": d, "time": "10:59:00",
                                                            "prev_close": 101.0, "prev_raw": 101.0, "volume_lots": 10,
                                                            "high": 102.5, "low": 101.0, "market_src": "TSE"})
    monkeypatch.setattr(realtime, "_cache", {})
    assert realtime.get_quote("2330", "TSE")["price"] == 102.0


def test_same_day_fugle_trade_replaces_master_no_trade(monkeypatch):
    d = _today()
    info = dict(BASE, close=None, change=None, change_pct=None, quote_date=d, from_master=True, traded_on_quote_date=False)
    inf = _instrument(monkeypatch, info, {"price": 102.0, "prev_close": 101.0, "change": 1.0, "change_pct": 0.99, "date": d,
                                          "source": "富果 Fugle（備援）"}, None)
    assert inf["close"] == 102.0 and inf["traded_on_quote_date"] is True and not inf.get("no_trade_today")


def test_frontend_no_open_high_low_when_no_trade():
    assert "OP=_nt?null:sameQ?q.open:info.open" in SRC


def test_mis_fallback_list_marks_reference_price(monkeypatch):
    import stock_universe as su, realtime
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電", "2317": "鴻海"})
    d = _today()
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {
        "2330": {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": d},
        "2317": {"price": 150.0, "prev_close": 149.0, "date": d}})
    rows = {r["code"]: r for r in su._twse_list_from_mis()}
    assert rows["2330"]["no_trade_today"] is True and rows["2330"]["change"] is None
    assert "no_trade_today" not in rows["2317"]


def test_universe_reference_price_header_takes_same_day_trade(monkeypatch):
    d = _today()
    info = dict(BASE, close=101.0, change=None, change_pct=None, quote_date=d, no_trade_today=True)
    inf = _instrument(monkeypatch, info, {"price": 102.0, "prev_close": 101.0, "change": 1.0, "change_pct": 0.99, "date": d}, None)
    assert inf["close"] == 102.0 and not inf.get("no_trade_today") and inf["quote_applied"] is True


def test_universe_reference_price_header_stays_no_trade(monkeypatch):
    d = _today()
    info = dict(BASE, close=101.0, change=None, change_pct=None, quote_date=d, no_trade_today=True)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 101.0, "volume_lots": 0, "date": d}, None)
    assert inf["no_trade_today"] is True and inf["close"] == 101.0 and inf["quote_applied"] is True


def test_frontend_uses_quote_fields_only_when_applied():
    assert "const _sq=!!info.quote_applied||(q.date&&q.date===info.quote_date&&!info.header_official&&info.quote_applied!==false&&q.price!=null&&!info.from_master);" in SRC


def test_same_day_reference_price_kept_without_prev_close(monkeypatch):
    d = _today()
    info = dict(BASE, close=101.0, change=None, change_pct=None, quote_date=d, no_trade_today=True)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": None, "volume_lots": 0, "date": d}, None)
    assert inf["no_trade_today"] is True and inf["close"] == 101.0          # 同日已確認的參考價不清掉（Codex 第 9 輪）


def _live(monkeypatch, base, quotes):
    import stock_universe as su
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [dict(x) for x in base])
    monkeypatch.setattr(su, "_get_live_snapshot", lambda: {"quotes": quotes})
    return {r["code"]: r for r in su.build_live_universe()}


def test_live_snapshot_overrides_reference_row(monkeypatch):
    """MIS 備援盤前只有昨收的列，盤中有成交時要被覆蓋並清掉無成交標記；缺量留空（Codex 第 9、10 輪）。"""
    d = _today()
    base = [{"code": "2330", "close": 101.0, "change": None, "change_pct": None, "quote_date": d, "no_trade_today": True},
            {"code": "2317", "close": 100.0, "change": 1.0, "change_pct": 1.0, "quote_date": "2026-11-30"},
            {"code": "1301", "close": 50.0, "change": None, "change_pct": None, "quote_date": d, "no_trade_today": True}]
    r = _live(monkeypatch, base, {"2330": [102.0, 101.0, None, "10:00:00", d],
                                  "2317": [None, None, 0, "10:00:00", d],
                                  "1301": [None, None, 0, "10:00:00", d]})
    assert r["2330"]["close"] == 102.0 and "no_trade_today" not in r["2330"] and r["2330"]["volume_lots"] is None
    assert r["2317"]["close"] is None and r["2317"]["no_trade_today"] is True     # 不拿 11/30 收盤掛上今天
    assert r["1301"]["close"] == 50.0                                              # 同日已確認的參考價保留


def test_watchlist_rows_tolerate_missing_price_and_volume(monkeypatch):
    """全市場快照可能把價格或量留空：自選股列表不可因此出錯（Codex 第 11 輪連帶檢查）。"""
    import stock_universe as su, members
    row = {"code": "2330", "ticker": "2330.TW", "name": "台積電", "market": "TSE", "close": None, "change": None,
           "change_pct": None, "volume_lots": None, "quote_date": _today(), "no_trade_today": True, "sector": "半導體業"}
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [dict(row)])
    for view in ("cards", "table", None):
        out = members.build_rows([{"code": "2330", "name": "台積電", "market": "TSE"}], view)
        assert isinstance(out, list)


def test_screener_skips_missing_values(monkeypatch):
    import stock_universe as su
    rows = [{"code": "1", "ticker": "1.TW", "close": None, "volume_lots": 500, "change_pct": None},
            {"code": "2", "ticker": "2.TW", "close": 50.0, "volume_lots": None, "change_pct": 1.0},
            {"code": "3", "ticker": "3.TW", "close": 50.0, "volume_lots": 500, "change_pct": 1.0}]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [dict(r) for r in rows])
    assert [s["code"] for s in su.screen_universe({"min_price": 10})] == ["2", "3"]
    assert [s["code"] for s in su.screen_universe({"max_price": 100})] == ["2", "3"]
    assert [s["code"] for s in su.screen_universe({"min_volume_lots": 200})] == ["1", "3"]


def test_mis_fallback_old_row_not_marked_today(monkeypatch):
    import stock_universe as su, realtime
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {"2330": {"price": None, "prev_close": 100.0, "volume_lots": 0, "date": "2000-01-03"}})
    row = su._twse_list_from_mis()[0]
    assert "no_trade_today" not in row and row["no_trade_date"] == "2000-01-03"     # 較早日期：標那一天無成交


def test_old_no_trade_row_labelled_with_its_date(monkeypatch):
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date="2026-12-01", no_trade_today=True)
    inf = _instrument(monkeypatch, info, None, None)
    assert inf["no_trade_today"] is False and inf["no_trade_date"] == "2026-12-01"
    assert "info.no_trade_date?`${v5E(String(info.no_trade_date).slice(5)" in SRC


def test_old_no_trade_row_taken_over_by_same_day_trade(monkeypatch):
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date="2026-12-01", no_trade_date="2026-12-01")
    bar = {"date": "2026-12-01", "close": 102.0, "change": 2.0, "change_pct": 2.0, "open": 101, "high": 103, "low": 100,
           "volume_lots": 5}
    inf = _instrument(monkeypatch, info, None, bar)
    assert inf["close"] == 102.0 and not inf.get("no_trade_date") and inf["change"] == 2.0


def test_missing_price_with_volume_is_not_no_trade(monkeypatch):
    """MIS 這一盤缺成交價但當日已有量：不可標「尚無成交」、不可把量改成 0（Codex 第 14 輪）。"""
    d = _today()
    inf = _instrument(monkeypatch, BASE, {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": d}, None)
    assert not inf.get("no_trade_today") and inf["quote_date"] == BASE["quote_date"] and inf["close"] == 100.0


def test_live_and_fallback_keep_volume_rows(monkeypatch):
    import stock_universe as su, realtime
    d = _today()
    base = [{"code": "2330", "close": 100.0, "change": 1.0, "change_pct": 1.0, "quote_date": "2026-11-30", "volume_lots": 10}]
    r = _live(monkeypatch, base, {"2330": [None, 100.0, 1200, "10:00:00", d]})
    x = r["2330"]       # 今天的日期與量，價格與漲跌留空（不沿用 11/30 的漲跌進今天的統計；第 17 輪）
    assert x["quote_date"] == d and x["close"] is None and x["change_pct"] is None and x["volume_lots"] == 1200
    assert "no_trade_today" not in x
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {"2330": {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": d}})
    row = su._twse_list_from_mis()[0]
    assert "no_trade_today" not in row and "no_trade_date" not in row


def test_same_day_no_trade_row_revoked_when_volume_appears(monkeypatch):
    d = _today()
    base = [{"code": "2330", "close": 100.0, "change": None, "change_pct": None, "quote_date": d, "no_trade_today": True,
             "volume_lots": 0}]
    r = _live(monkeypatch, base, {"2330": [None, 100.0, 1200, "10:00:00", d]})
    assert "no_trade_today" not in r["2330"] and r["2330"]["close"] is None and r["2330"]["volume_lots"] == 1200


def test_instrument_same_day_no_trade_revoked_when_volume_appears(monkeypatch):
    d = _today()
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date=d, no_trade_today=True, volume_lots=0)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": d}, None)
    assert not inf["no_trade_today"] and inf["close"] is None and inf["volume_lots"] == 1200


def test_missing_volume_does_not_claim_no_trade(monkeypatch):
    """MIS 量欄位是 "-"（缺量）時不可說「尚無成交」；明確 "0" 才算（Codex 第 16 輪）。"""
    import realtime
    q = realtime.parse_mis_row({"c": "2330", "z": "-", "y": "100", "v": "-", "d": "20261202"})
    assert q["volume_lots"] is None
    assert realtime.parse_mis_row({"c": "2330", "z": "-", "y": "100", "v": "0", "d": "20261202"})["volume_lots"] == 0
    inf = _instrument(monkeypatch, BASE, {"price": None, "prev_close": 100.0, "volume_lots": None, "date": _today()}, None)
    assert not inf.get("no_trade_today") and inf["quote_date"] == BASE["quote_date"]


def test_revoked_no_trade_keeps_live_state(monkeypatch):
    d = _today()
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date=d, no_trade_today=True, volume_lots=0)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": d, "live": True}, None)
    assert inf["live"] is True


def test_old_no_trade_date_revoked_when_volume_appears(monkeypatch):
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date="2026-12-02", no_trade_date="2026-12-02",
                volume_lots=0)
    inf = _instrument(monkeypatch, info, {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": "2026-12-02"}, None)
    assert not inf.get("no_trade_date") and inf["volume_lots"] == 1200 and inf["close"] is None


def test_same_day_fallback_row_then_snapshot(monkeypatch):
    """MIS 備援列（今日無價、量 1200、close 用昨收）再疊今日快照（仍無價、量 1250）：價格留空、量更新（Codex 第 18 輪）。"""
    import stock_universe as su, realtime
    d = _today()
    monkeypatch.setattr(su, "_twse_codes_from_valuation", lambda: {"2330": "台積電"})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {"2330": {"price": None, "prev_close": 100.0, "volume_lots": 1200, "date": d}})
    base = su._twse_list_from_mis()
    assert base[0]["close"] == 100.0 and base[0]["price_is_ref"] is True        # 掃描池照舊看得到 close
    r = _live(monkeypatch, base, {"2330": [None, 100.0, 1250, "10:00:00", d]})
    assert r["2330"]["close"] is None and r["2330"]["volume_lots"] == 1250 and "price_is_ref" not in r["2330"]


def test_instrument_ref_price_row_not_shown_as_close(monkeypatch):
    info = dict(BASE, close=100.0, change=None, change_pct=None, quote_date=_today(), price_is_ref=True, volume_lots=1200)
    inf = _instrument(monkeypatch, info, None, None)
    assert inf["close"] is None


def test_overview_margins_use_single_quarter_and_financial_template():
    """第三方 H1／M3：總覽毛利率優先用單季並寫明口徑；金融業不顯示毛利、金控銀行改稱稅前淨利率。"""
    assert "pq.gross_margin_pct_single_q" in SRC and "'單季':'年初累計'" in SRC
    assert "不適用（金融業無毛利）" in SRC and "pre?'稅前淨利率':'營業利益率'" in SRC
    assert "_finNoGm=['bd','fh','basi','ins'].includes(" in SRC and "今年累計營收年增" not in SRC and "'1～'+(+m[2])" in SRC


def test_index_1m_axis_uses_dates():
    assert "if(_ms.length<3&&pts.length>2){" in SRC


def test_overview_margin_labels_behaviour():
    """實際執行總覽毛利率片段：單季、累計、Q1、金控、空資料（獨立審查 #292）。"""
    a = SRC.index("${(()=>{/* 第三方 H1")
    b = SRC.index("})()}", a) + len("})()}")
    body = SRC[a + 2:b - 1]                      # 去掉外層 ${ }
    helpers = "\n".join([_fn("v5F"), re.search(r"function rocP\(v\)\{[\s\S]*?return s;\}", SRC).group(0), re.search(r"const v5S=[^\n]*", SRC).group(0),
                         re.search(r"const v5SP=.*?;\n", SRC).group(0)])
    js = helpers + "\nconst v5E=x=>String(x);\nconst run=pq=>" + body + ";\nconsole.log(JSON.stringify([" + ",".join([
        "run({period:'2026Q3',gross_margin_pct:40,gross_margin_pct_single_q:45,operating_margin_pct:20,operating_margin_pct_single_q:22})",
        "run({period:'2026Q3',gross_margin_pct:40,operating_margin_pct:20})",
        "run({period:'2026Q1',gross_margin_pct:40,operating_margin_pct:20})",
        "run({period:'2026Q3',industry_type:'fh',operating_margin_pct:30})",
        "run({})"]) + "]));"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert "2026Q3 單季" in out[0] and "45.0%" in out[0] and "22.0%" in out[0]
    assert "2026Q3 年初累計" in out[1] and "40.0%" in out[1]
    assert "2026Q1 單季" in out[2]
    assert "不適用（金融業無毛利）" in out[3] and "稅前淨利率" in out[3]
    assert "年初累計" not in out[4] and "單季" not in out[4]


def test_minguo_ym_handles_western_six_digits():
    js = re.search(r"function fmtMinguoYM\(v\)\{.*?\n\}", SRC, re.S).group(0) + \
        "\nconsole.log(JSON.stringify([fmtMinguoYM('11510'),fmtMinguoYM('202609'),fmtMinguoYM(''),fmtMinguoYM('2026-09')]));"
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == ["2026-10", "2026-09", "—", "2026-09"]


def test_concurrent_same_url_requests_merged():
    """Codex #285 第 3 輪：同鍵請求合併——並行時只送一次，各呼叫端拿到獨立的一份。"""
    a = SRC.index("const _rsInflight={};")
    b = SRC.index("function fmtMinguoYM(v){")
    js = """let n=0;global.fetch=u=>{n++;return new Promise(r=>setTimeout(()=>r({json:()=>Promise.resolve({v:1})}),20));};
""" + SRC[a:b] + """
Promise.all([rsJson('/x'),rsJson('/x'),rsJson('/y')]).then(([a,b,c])=>{a.v=9;console.log(JSON.stringify([n,b.v]));});"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == [2, 1]
    assert "if(_x6.p[u])return _x6.p[u];" in SRC


def test_chips_missing_category_and_calendar_gap(monkeypatch):
    """Codex #285 第 3 輪：缺某類法人不當 0；期間合計要求交易日連續。"""
    import finmind_data as fd, freshness
    monkeypatch.setattr(freshness, "_is_holiday", lambda d: False)
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    def rows(dates, skip_trust_on=None):
        out = []
        for d in dates:
            for n in ("Foreign_Investor", "Investment_Trust", "Dealer_self"):
                if n == "Investment_Trust" and d == skip_trust_on:
                    continue
                out.append({"date": d, "name": n, "buy": 2000, "sell": 1000})
        return out
    week = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows(week, skip_trust_on="2026-11-25"), "stale": False})
    c = fd.sec_chips("2330")
    day = [x for x in c["days"] if x["date"] == "2026-11-25"][0]
    assert day["trust"] is None and day["total"] is None and day["foreign"] == 1
    assert c["sum5"]["trust"] is None and c["sum5"]["foreign"] == 5 and c["sum5"]["total"] is None
    gap = ["2026-11-20", "2026-11-23", "2026-11-25", "2026-11-26", "2026-11-27"]     # 缺 11/24
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows(gap), "stale": False})
    assert fd.sec_chips("2330")["sum5"] is None


def test_v5inst_uses_trading_calendar():
    """研究主頁法人合計：有交易日曆時要求連續交易日；缺一天就不算（Codex #285 第 3 輪、獨立審查 #293）。"""
    a = SRC.index("function v5Inst(){")
    b = SRC.index("\n}\n", a) + 2
    td = ["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    def run(days):
        js = "var _v5={d:{trading_days:%s,inst:{days:%s}},fm:{}};\n%s\nconsole.log(JSON.stringify(v5Inst().sum5));" % (
            json.dumps(td), json.dumps([{"date": d, "foreign": 1, "trust": 1, "dealer": 1, "total": 3} for d in days]), SRC[a:b])
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert run(td[1:])["total"] == 15                                   # 11/23～11/27 連續
    assert run(["2026-11-20", "2026-11-23", "2026-11-25", "2026-11-26", "2026-11-27"]) == {}   # 缺 11/24


def test_chips_missing_buy_or_sell_is_missing(monkeypatch):
    import finmind_data as fd
    rows = [{"date": "2026-11-27", "name": "Foreign_Investor", "buy": 2000, "sell": None},
            {"date": "2026-11-27", "name": "Investment_Trust", "buy": 2000, "sell": 1000},
            {"date": "2026-11-27", "name": "Dealer_self", "buy": 2000, "sell": 1000}]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    day = fd.sec_chips("2330")["days"][0]
    assert day["foreign"] is None and day["trust"] == 1 and day["total"] is None


def test_instrument_returns_trading_days(monkeypatch):
    import app as A, realtime, finmind_data, stock_universe
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setattr(stock_universe, "get_stock_info_any", lambda t, include_inactive=False: dict(BASE) if t == "2330.TW" else None)
    monkeypatch.setattr(realtime, "get_quote", lambda c, m=None: None)
    monkeypatch.setattr(finmind_data, "latest_official_bar", lambda c: None)
    j = A.app.test_client().get("/api/instruments/2330").get_json()
    td = j["trading_days"]
    assert isinstance(td, list) and td == sorted(td) and len(td) >= 30


def test_inst_streak_stops_at_missing_or_gap(monkeypatch):
    """連買連賣：缺值或交易日不連續就停（Codex #285 第 3 輪、獨立審查 #294）。"""
    import app as A, freshness, finmind_data as fd
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    seq = [{"date": "2026-11-27", "foreign": 5}, {"date": "2026-11-26", "foreign": 3},
           {"date": "2026-11-25", "foreign": None}, {"date": "2026-11-24", "foreign": 9}]
    assert A._inst_streak(seq, "foreign") == 2
    gap = [{"date": "2026-11-27", "foreign": 5}, {"date": "2026-11-25", "foreign": 3}, {"date": "2026-11-24", "foreign": 1}]
    assert A._inst_streak(gap, "foreign") == 1                       # 缺 11/26
    wk = [{"date": "2026-11-23", "foreign": -2}, {"date": "2026-11-20", "foreign": -1}]   # 跨週末仍連續
    assert A._inst_streak(wk, "foreign") == -2
    rows = []
    for d in ("2026-11-18", "2026-11-19", "2026-11-20", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"):   # 缺 11/23
        for n in ("Foreign_Investor", "Investment_Trust", "Dealer_self"):
            rows.append({"date": d, "name": n, "buy": 2000, "sell": 1000})
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    assert fd.sec_chips("2330")["streak"]["foreign"] == 4             # 11/24～11/27，不跨過缺的 11/23


def test_window_complete_rejects_non_trading_dates(monkeypatch):
    import finmind_data as fd, freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    assert fd._chips_window_complete(["2026-10-02", "2026-10-05", "2026-10-06"]) is True
    assert fd._chips_window_complete(["2026-10-02", "2026-10-03", "2026-10-06"]) is False   # 週六混入、缺 10/5


def test_v5inst_streak_from_merged_days():
    """Codex #295：研究頁連買天數由合併後的明細計算，與合計一致；跨缺日即停。"""
    a = SRC.index("function v5Inst(){")
    b = SRC.index("\n}\n", a) + 2
    td = ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"]
    def run(inst_days, fm_days, fm_streak):
        js = "var _v5={d:{trading_days:%s,inst:{days:%s}},fm:{chips:{days:%s,streak:%s}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
            json.dumps(td), json.dumps(inst_days), json.dumps(fm_days), json.dumps(fm_streak), SRC[a:b])
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    full = [{"date": d, "foreign": 5, "trust": 2, "dealer": 1, "total": 8} for d in td]
    assert run(full, full[-2:], {"foreign": 2, "trust": 2})["foreign"] == 7      # 不採用 FinMind 單獨算的 2
    gap = [x for x in full if x["date"] != "2026-11-27"]
    assert run(gap, [], {})["foreign"] == 3                                      # 11/30～12/02，不跨過缺的 11/27


def test_v5inst_streak_without_calendar_and_header_tag():
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    def run(dates):
        days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in dates]
        js = "var _v5={d:{inst:{days:%s}},fm:{}};\n%s\nconsole.log(JSON.stringify([v5Inst().streak.foreign,v5StfTag()]));" % (
            json.dumps(days), SRC[a:b])
        return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    ok = run(["2026-11-21", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"])     # 沒有日曆：只認前一個平日
    assert ok[0] == 4 and "外資連買 4 日" in ok[1]                                       # 11/21 是週六 → 不連續
    assert run(["2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"])[0] == 5   # 跨週末連續
    assert run(["2026-11-19", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26"])[0] == 4   # 缺 11/20（平日）截斷
    assert 'id="v5-stf"' in SRC and "t.innerHTML=v5StfTag()" in SRC


def test_v5inst_streak_uses_backend_when_detail_runs_out():
    """FinMind 明細只回傳最近 10 筆：明細用完時採用後端以完整資料算出、同方向且更長的天數（Codex #295 第 4 輪）。"""
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-%02d" % d for d in (17, 18, 19, 20, 23, 24, 25, 26, 27)] + ["2026-11-30", "2026-12-01", "2026-12-02"]
    fm_days = [{"date": d, "foreign": 5, "trust": -1, "dealer": 1, "total": 5} for d in td[-10:]]
    js = "var _v5={d:{trading_days:%s,inst:{days:[]}},fm:{chips:{days:%s,streak:{foreign:20,trust:-15}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
        json.dumps(td), json.dumps(fm_days), SRC[a:b])
    st = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert st["foreign"] == 20 and st["trust"] == -15
    # T86 只有一筆較舊的同方向資料（合併後中間缺日）：仍採用 FinMind 以完整資料確認的 20 日（Codex #295 第 5 輪）
    js2 = js.replace("inst:{days:[]}", 'inst:{days:[{"date":"2026-11-09","foreign":3,"trust":-1,"dealer":0,"total":2}]}')
    assert json.loads(subprocess.run(["node", "-e", js2], capture_output=True, text=True, timeout=60).stdout)["foreign"] == 20
    # 缺日之後的舊資料是賣超或 0：不影響（先判斷日期相鄰；Codex #295 第 6 輪）
    for old in (-5, 0):
        js4 = js.replace("inst:{days:[]}", 'inst:{days:[{"date":"2026-11-04","foreign":%d,"trust":-1,"dealer":0,"total":0}]}' % old)
        assert json.loads(subprocess.run(["node", "-e", js4], capture_output=True, text=True, timeout=60).stdout)["foreign"] == 20
    # 延伸區間內有已知的反向（T86 優先）：只能算到那天之前（Codex #295 第 7 輪）
    js5 = js.replace("inst:{days:[]}", 'inst:{days:[{"date":"2026-11-18","foreign":-4,"trust":-1,"dealer":0,"total":-5}]}')
    assert json.loads(subprocess.run(["node", "-e", js5], capture_output=True, text=True, timeout=60).stdout)["foreign"] == 10
    # 最新一天是反向（真的斷了）：不採用後端的舊天數
    fm2 = [dict(x) for x in fm_days]; fm2[-1]["foreign"] = -2
    js3 = js.replace(json.dumps(fm_days), json.dumps(fm2))
    assert json.loads(subprocess.run(["node", "-e", js3], capture_output=True, text=True, timeout=60).stdout)["foreign"] == -1


def test_v5inst_no_calendar_does_not_extend_with_backend():
    """沒有交易日曆：不採用後端延伸天數（無法核對平日休市與區間內的反向；Codex #295 第 8 輪）。"""
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-%02d" % d for d in (17, 18, 19, 20, 23, 24, 25, 26, 27)] + ["2026-11-30"]
    fm_days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td]
    js = "var _v5={d:{trading_days:null,inst:{days:[{date:'2026-11-02',foreign:-3,trust:0,dealer:0,total:-3}]}},fm:{chips:{days:%s,streak:{foreign:20,trust:3}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
        json.dumps(fm_days), SRC[a:b])
    st = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert st["foreign"] == 10


def test_v5inst_joins_backend_streak_ending_earlier():
    """FinMind 晚一天：來源末日在合併明細已走過的同向交易日裡，就接上（Codex #295 第 10 輪）。"""
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-%02d" % d for d in (17, 18, 19, 20, 23, 24, 25, 26, 27)] + ["2026-11-30", "2026-12-01"]
    fm_days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td[:-1]]
    t86 = [{"date": "2026-12-01", "foreign": 4, "trust": 2, "dealer": 0, "total": 6}]
    js = "var _v5={d:{trading_days:%s,inst:{days:%s}},fm:{chips:{days:%s,streak:{foreign:20,trust:20}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
        json.dumps(td), json.dumps(t86), json.dumps(fm_days), SRC[a:b])
    st = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert st["foreign"] == 21 and st["trust"] == 21


def test_v5inst_ignores_official_fallback_streak():
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-%02d" % d for d in (17, 18, 19, 20, 23, 24, 25, 26, 27)] + ["2026-11-30"]
    fm_days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td[-5:]]
    js = "var _v5={d:{trading_days:%s,inst:{days:[]}},fm:{chips:{fallback:'official',days:%s,streak:{foreign:12,trust:12}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
        json.dumps(td), json.dumps(fm_days), SRC[a:b])
    assert json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)["foreign"] == 5


def test_v5inst_field_merge_and_bad_dates():
    """同日逐欄合併（T86 缺值不蓋掉 FinMind）；無效日期不採用、不拋例外（Codex #295 第 12 輪）。"""
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-%02d" % d for d in (17, 18, 19, 20, 23, 24, 25, 26, 27)] + ["2026-11-30"]
    t86 = [{"date": d, "foreign": 4, "trust": 2, "dealer": 0, "total": 6} for d in td]
    t86[-1]["foreign"] = None
    fm_days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td]
    def run(tdx, inst, fmd):
        js = "var _v5={d:{trading_days:%s,inst:{days:%s}},fm:{chips:{days:%s,streak:{}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
            json.dumps(tdx), json.dumps(inst), json.dumps(fmd), SRC[a:b])
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)
    assert run(td, t86, fm_days)["foreign"] == 10                     # 最新一天用 FinMind 補上
    bad = fm_days + [{"date": "bad", "foreign": 5, "trust": 1, "dealer": 1, "total": 7},
                     {"date": "None", "foreign": 5, "trust": 1, "dealer": 1, "total": 7}]
    assert run(None, [], bad)["foreign"] >= 1                         # 無日曆＋無效日期：不拋例外
    nonexist = fm_days + [{"date": "2026-11-31", "foreign": -9, "trust": -1, "dealer": 0, "total": -10}]
    assert run(td, [], nonexist)["foreign"] == 10                     # 不存在的日期（11/31）不採用
    garbage = fm_days[:-1] + [dict(fm_days[-1], date=fm_days[-1]["date"] + "garbage")]
    assert run(td, [], garbage)["foreign"] == 9                       # 尾巴夾雜其他字的日期不採用
    tz = fm_days[:-1] + [dict(fm_days[-1], date=fm_days[-1]["date"] + "T00:00:00+24:00")]
    assert run(td, [], tz)["foreign"] == 9                            # 時區偏移 +24:00 不收（與後端相同）
    t24 = fm_days[:-1] + [dict(fm_days[-1], date=fm_days[-1]["date"] + "T24:00:00")]
    assert run(td, [], t24)["foreign"] == 9                           # 24:00 與後端一樣不收
    ts = fm_days[:-1] + [dict(fm_days[-1], date=fm_days[-1]["date"] + "T00:00:00")]
    assert run(td, [], ts)["foreign"] == 10                           # 帶時間的正常格式照收


def test_sec_chips_drops_invalid_dates(monkeypatch):
    """後端先剔除無效日期，再算連買與裁切明細（Codex #295 第 14 輪）。"""
    import finmind_data as fd, freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    from datetime import date, timedelta
    days, t = [], date(2026, 11, 2)
    while len(days) < 20:
        if t.weekday() < 5:
            days.append(t.isoformat())
        t += timedelta(days=1)
    rows = []
    for d in days + ["2026-11-31", "None", "2026-12-01garbage"]:
        for n in ("Foreign_Investor", "Investment_Trust", "Dealer_self"):
            rows.append({"date": d, "name": n, "buy": 3000, "sell": 1000})
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    c = fd.sec_chips("2330")
    assert c["streak"]["foreign"] == 20 and c["date"] == days[-1] and all(x["date"] in days for x in c["days"])


def test_garbage_dated_source_not_used_for_extension():
    """被日期驗證剔除的來源資料，也不可用來延長連買（Codex #295 第 16 輪）。"""
    a = SRC.index("function v5StfTag(){")
    b = SRC.index("\n}\n", SRC.index("function v5Inst(){")) + 2
    td = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    t86 = [{"date": d + "garbage", "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td]
    fm_days = [{"date": d, "foreign": 5, "trust": 1, "dealer": 1, "total": 7} for d in td[-2:]]
    js = "var _v5={d:{trading_days:%s,inst:{days:%s,streak:{foreign:5,trust:5}}},fm:{chips:{days:%s,streak:{foreign:2,trust:2}}}};\n%s\nconsole.log(JSON.stringify(v5Inst().streak));" % (
        json.dumps(td), json.dumps(t86), json.dumps(fm_days), SRC[a:b])
    assert json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)["foreign"] == 2


def test_valid_raw_date_rejects_bad_time():
    import finmind_data as fd
    assert fd._valid_raw_date("2026-11-30") and fd._valid_raw_date("2026-11-30T00:00:00")
    assert not fd._valid_raw_date("2026-11-30T99:99") and not fd._valid_raw_date("2026-11-31")
    assert not fd._valid_raw_date("2026-11-30garbage") and not fd._valid_raw_date(None)


def test_finmind_institutional_validates_raw_date(monkeypatch):
    import finmind
    monkeypatch.setattr(finmind, "enabled", lambda: True)
    monkeypatch.setattr(finmind, "_cache", {})
    monkeypatch.setattr(finmind, "_db_put", lambda *a, **k: None)          # 不寫入本機資料庫，避免污染其他測試
    monkeypatch.setattr(finmind, "_db_get", lambda *a, **k: None)
    rows = []
    for d in ("2026-11-23garbage", "2026-11-24garbage", "2026-11-26", "2026-11-27"):
        rows += [{"date": d, "name": "Foreign_Investor", "buy": 3000, "sell": 1000},
                 {"date": d, "name": "Investment_Trust", "buy": 2000, "sell": 1000},
                 {"date": d, "name": "Dealer_self", "buy": 1000, "sell": 1000}]
    monkeypatch.setattr(finmind, "_fetch", lambda *a, **k: rows)
    out = finmind.institutional("98765", days=20) or []          # 用其他測試不會用到的代號（結果會寫入 DB 快取）
    assert [x["date"] for x in out] == ["2026-11-27", "2026-11-26"]


def test_tday_reads_calendar_every_time(monkeypatch):
    """交易日判斷不跨請求快取：底層日曆更新（例如補入颱風休市）後立即反映（Codex #295 第 19 輪）。"""
    import finmind_data as fd, freshness
    from datetime import timedelta
    old = freshness.now_tpe().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=5)
    state = {"v": True}
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: state["v"])
    assert fd._tday(old) is True
    state["v"] = False
    assert fd._tday(old) is False


def test_foreign_definition_matches_t86(monkeypatch):
    """外資不含外資自營商（與 T86 同口徑），外資自營商歸入自營商（Codex #295 第 20 輪）。"""
    import finmind_data as fd, finmind
    rows = [{"date": "2026-11-27", "name": "Foreign_Investor", "buy": 1000, "sell": 2000},
            {"date": "2026-11-27", "name": "Foreign_Dealer_Self", "buy": 3000, "sell": 0},
            {"date": "2026-11-27", "name": "Investment_Trust", "buy": 1000, "sell": 0},
            {"date": "2026-11-27", "name": "Dealer_self", "buy": 0, "sell": 1000}]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    d = fd.sec_chips("2330")["days"][0]
    assert d["foreign"] == -1 and d["dealer"] == 2 and d["total"] == 2
    monkeypatch.setattr(finmind, "enabled", lambda: True)
    monkeypatch.setattr(finmind, "_cache", {})
    monkeypatch.setattr(finmind, "_db_put", lambda *a, **k: None)
    monkeypatch.setattr(finmind, "_db_get", lambda *a, **k: None)
    monkeypatch.setattr(finmind, "_fetch", lambda *a, **k: rows)
    x = (finmind.institutional("98766", days=20) or [None])[0]
    assert x and x["foreign"] == -1 and x["dealer"] == 2 and x["total"] == 2


def test_chips_sum_shares_before_rounding(monkeypatch):
    import finmind_data as fd
    rows = []
    for n, b in (("Foreign_Investor", 1000), ("Investment_Trust", 1000), ("Dealer_self", 600), ("Foreign_Dealer_Self", 600),
                 ("Dealer_Hedging", 0)):
        rows.append({"date": "2026-11-27", "name": n, "buy": b, "sell": 0})
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    d = fd.sec_chips("2330")["days"][0]
    assert d["dealer"] == 1 and d["total"] == 3                      # 600＋600 股＝1.2 張→1，不是 1＋1


def test_finmind_inst_cache_is_versioned():
    import inspect, finmind
    src = inspect.getsource(finmind.institutional)
    assert 'dbkey = f"finmind_inst_v2_{code}"' in src and 'ck = f"inst2:{code}"' in src


def test_chips_total_from_raw_shares(monkeypatch):
    import finmind_data as fd
    rows = [{"date": "2026-11-27", "name": n, "buy": b, "sell": 0} for n, b in
            (("Foreign_Investor", 600), ("Foreign_Dealer_Self", 400), ("Dealer_self", 400), ("Investment_Trust", 0), ("Dealer_Hedging", 0))]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    assert fd.sec_chips("2330")["days"][0]["total"] == 1             # 1,400 股＝1 張（不是 1＋0＋1）


def test_lots_rounding_matches_finmind():
    """兩條法人路徑的「股→張」半張進位規則相同（Codex #295 第 23 輪）。"""
    import finmind_data as fd, finmind
    for v in (2500, -2500, 1500, -1500, 499, 500, -500, 1400, 0, 999.9):
        assert fd._inst_lots(v) == finmind._lots(v), v
    assert fd._lots(500) == 0                                         # 借券、當沖維持原本的進位


def test_finmind_inst_falls_back_to_v1_cache_without_dealer(monkeypatch):
    """v2 快取尚未寫入、FinMind 又取不到：沿用 v1 歷史，自營商留空（Codex #295 第 24 輪）。"""
    import finmind
    monkeypatch.setattr(finmind, "enabled", lambda: True)
    monkeypatch.setattr(finmind, "_cache", {})
    monkeypatch.setattr(finmind, "_fetch", lambda *a, **k: [])
    store = {"finmind_inst_6488": {"at": 1, "data": [{"date": "2026-11-27", "foreign": 3, "trust": 1, "dealer": 2, "total": 6}]}}
    monkeypatch.setattr(finmind, "_db_get", lambda k: store.get(k))
    monkeypatch.setattr(finmind, "_db_put", lambda *a, **k: None)
    out = finmind.institutional("6488", days=20)
    assert out == [{"date": "2026-11-27", "foreign": 3, "trust": 1, "dealer": None, "total": 6}]


def test_dealer_derived_like_t86(monkeypatch):
    """自營商＝合計張數−外資張數−投信張數（與 T86 同算法；Codex #295 第 25 輪）。"""
    import finmind_data as fd
    rows = [{"date": "2026-11-27", "name": n, "buy": b, "sell": s} for n, b, s in
            (("Foreign_Investor", 400, 0), ("Investment_Trust", 0, 0), ("Dealer_self", 600, 0), ("Dealer_Hedging", 0, 200),
             ("Foreign_Dealer_Self", 0, 0))]
    monkeypatch.setattr(fd, "fm_get", lambda *a, **k: {"ok": True, "rows": rows, "stale": False})
    d = fd.sec_chips("2330")["days"][0]
    assert d["total"] == 1 and d["foreign"] == 0 and d["dealer"] == 1     # 800 股合計＝1 張；1−0−0＝1


def test_inst_window_sum_requires_consecutive_trading_days(monkeypatch):
    import app as A, freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)
    full = [{"date": d, "foreign": 1} for d in ("2026-11-27", "2026-11-26", "2026-11-25", "2026-11-24", "2026-11-23")]
    assert A._inst_window_sum(full, 5, "foreign") == 5
    gap = [{"date": d, "foreign": 1} for d in ("2026-11-27", "2026-11-26", "2026-11-25", "2026-11-23", "2026-11-20")]
    assert A._inst_window_sum(gap, 5, "foreign") is None              # 缺 11/24
    assert A._inst_window_sum(full[:4], 5, "foreign") is None


def test_profit_chart_zero_axis_and_pref_sync_notice():
    """季度獲利負值以零軸往下畫；個人設定寫回帳號失敗時提示（Codex #285 第 2 輪）。"""
    assert "hNeg=pNeg>0?hNegIn+1:0" in SRC                              # 有虧損就保留負值區（含零軸）
    assert "Math.max(2,Math.abs(v)*pk)" in SRC                          # 同一比例尺、非零值至少 2px
    assert "設定沒能同步到帳號，已先存在這台瀏覽器" in SRC and "MyPrefs.syncErr?" in SRC


def test_pref_sync_status_follows_latest_request():
    """較早送出的同步失敗，不可覆蓋較新的成功狀態（Codex #297）。"""
    a = SRC.index("const MyPrefs={")
    b = SRC.index("try{MyPrefs.load();}catch(e){}", a)
    js = """var toasts=[];function toast(m){toasts.push(m);}var TS_H={};var _mw={};var window={_curPage:''};
let calls=0;global.fetch=(u,o)=>{calls++;const n=calls;return new Promise(r=>setTimeout(()=>r({ok:n!==1,status:n===1?500:200}),n===1?80:10));};
""" + SRC[a:b] + """
(async()=>{MyPrefs._server={a:1};const p1=MyPrefs._flush();const p2=MyPrefs._flush();await Promise.all([p1,p2]);
console.log(JSON.stringify({err:MyPrefs.syncErr,toasts:toasts.length}));})();"""
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60).stdout)
    assert out == {"err": False, "toasts": 0}
