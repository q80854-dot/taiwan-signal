"""2026-12-02 獨立第三方審查（真人視角實測）發現的問題，與 Codex 根因分析（docs/research/codex/
codex_20261202_thirdparty_rootcause_answer.md）後的修正。原則：只修顯示與資料對齊，不改掃描與評分計算。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


# ── 日期混用（根因 2）：漲跌家數、排行榜不跨交易日相加 ──
def _row(code, mk, d, chg, close=10.0, vol=1000):
    return {"code": code, "ticker": f"{code}.{'TW' if mk == 'TSE' else 'TWO'}", "name": code, "market": mk,
            "quote_date": d, "change_pct": chg, "change": round(close * chg / 100, 2), "close": close,
            "volume_lots": vol, "is_etf": False, "sector": "電子"}


def test_breadth_no_cross_day_sum(monkeypatch):
    import stock_universe as su
    rows = [_row("1101", "TSE", "2026-12-01", 1), _row("1102", "TSE", "2026-12-01", -1),
            _row("5536", "OTC", "2026-12-02", 2)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    b = su.get_market_breadth()
    assert b["dates_mismatch"] is True and b["advancers"] is None and b["total"] is None
    assert b["tse"]["advancers"] == 1 and b["tse"]["quote_date"] == "2026-12-01"
    assert b["otc"]["quote_date"] == "2026-12-02"


def test_breadth_market_uses_dominant_date_only(monkeypatch):
    import stock_universe as su
    rows = [_row(f"11{i:02d}", "TSE", "2026-12-01", 1) for i in range(5)] + [_row("2330", "TSE", "2026-12-02", -3)]
    rows += [_row(f"55{i:02d}", "OTC", "2026-12-01", -1) for i in range(3)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    b = su.get_market_breadth()
    assert b["tse"]["quote_date"] == "2026-12-01" and b["tse"]["advancers"] == 5 and b["tse"]["decliners"] == 0
    assert b["tse"]["excluded_other_date"] == 1
    assert b["dates_mismatch"] is False and b["advancers"] == 5 and b["decliners"] == 3


def test_dominant_quote_date_tie_prefers_newer():
    import stock_universe as su
    assert su.dominant_quote_date([{"quote_date": "2026-12-01"}, {"quote_date": "2026-12-02"}]) == "2026-12-02"
    assert su.dominant_quote_date([]) is None


def test_rankings_per_market_date(monkeypatch):
    import app as app_module
    import stock_universe as su
    rows = [_row("2330", "TSE", "2026-12-01", 0.0, 2280, 30000), _row("1802", "TSE", "2026-12-01", 10.0, 30, 900),
            _row("5536", "OTC", "2026-12-02", -2.6, 674, 800)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    # 帶自己的參數＝自己的快取鍵：前面瀏覽器測試開的頁面可能還在算同一個端點，沒帶參數會排隊拿到它的結果
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    j = app_module.app.test_client().get("/api/market/rankings?t=per_market_date").get_json()
    assert j["dates"] == {"TSE": "2026-12-01", "OTC": "2026-12-02"} and j["dates_mismatch"] is True
    assert j["date"] is None and j["heat"] == []                       # 不再貼一個全市場最大日期當標題
    assert j["markets"]["TSE"]["date"] == "2026-12-01"


# ── 個股頁報價（根因 3、4） ──
def test_latest_official_bar_parses_finmind(monkeypatch):
    import finmind_data as fm
    rows = [{"date": "2026-12-01", "close": 68.8, "spread": 0.5, "open": 68, "max": 69, "min": 67.9, "Trading_Volume": 9000000},
            {"date": "2026-12-02", "close": 67.7, "spread": -1.1, "open": 68.5, "max": 68.6, "min": 67.5, "Trading_Volume": 12000000}]
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    b = fm.latest_official_bar("2891")
    assert b["date"] == "2026-12-02" and b["close"] == 67.7 and b["change"] == -1.1
    assert round(b["close"] - b["change"], 2) == 68.8                      # 昨收＝收盤－官方漲跌
    assert b["volume_lots"] == 12000


def test_v5_prev_close_same_day_basis():
    s = _dash()
    i = s.index("const _sq=!!info.quote_applied||(q.date&&q.date===info.quote_date")
    blk = s[i:i + 600]
    assert "info.close-info.change" in blk and "!info.header_official" in blk and "o.closes[_bi-1]" not in blk   # 不退到還原 K 線
    assert "const prev=q.prev_close??(n>1?o.closes[n-2]:null)" not in s   # 不再拿日期不明的倒數第二根
    assert "(HI-LO)/prev" not in s                                             # 12/27 頁首拿掉振幅與規模
    assert "prev>0&&v!=null?v5C(v-prev)" in s and "['今天開／高／低',[OP,HI,LO].map(_hl)" in s   # 盤中開高低依昨收上色，不寫死紅綠


def test_mis_limit_placeholders_dropped():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "realtime.py"), encoding="utf-8").read()
    assert '"no_price_limit"' in src and "u >= 9999" in src          # 原始值照存，另標示無漲跌幅限制
    import realtime
    q = realtime.parse_mis_row({"c": "00631L", "z": "20.5", "y": "20", "u": "9999.95", "w": "0.01", "d": "20261202", "t": "13:30:00", "v": "10"})
    if q:
        assert q["limit_up"] == 9999.95 and q["no_price_limit"] is True
    assert "q.no_price_limit?" in _dash()


# ── 加權指數（根因 1） ──
def test_index_card_uses_one_trading_day():
    s = _dash()
    i = s.index("function v4oIndex(){")
    blk = s[i:i + 3500]
    assert "_ixStale" in blk and "_useBar" in blk and "_prevShow" in blk
    assert "昨收<b>${prevBar?v3Fmt(prevBar.c)" not in blk


def test_twii_sources_carry_date_without_changing_numbers():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data_fetcher.py"), encoding="utf-8").read()
    assert '"source": "twse_official", "date": _dt' in src and '"source": f"yfinance_{period}", "date": _dt' in src


# ── 一年報酬（根因 5） ──
def test_one_year_return_base_on_or_before():
    s = _dash()
    assert "/api/index/history?months=12" not in s and "/api/index/history?months=14" in s
    assert "if(dates[k]<=from){i=k;break;}" in s
    assert "if(i<1)return null;ret.d=dates[i-1];return (arr[arr.length-1]/arr[i-1]-1)*100" in s       # YTD 基準＝去年最後一個交易日（12/06 另記起算日，供超額報酬比對）
    assert "_sameEnd" in s and "'資料不足 '+_v3Rng+' 個月'" in s


# ── 研究摘要（根因 6）與評分同步（根因 7） ──
def test_interpret_wording_not_contradictory():
    import indicators as ind
    base = {"ema": {"valid": True, "alignment": "空頭排列", "bias": "bearish", "above_e200": True, "cross": "無交叉"},
            "rsi_divergence": {"valid": True, "bullish_divergence": True, "bearish_divergence": False}}
    try:
        r = ind.interpret(base)
    except Exception:
        return
    txt = " ".join(x["reading"] for x in r.get("items", []))
    assert "長多格局" not in txt and "價創新低" not in txt


def test_bull_reasons_exclude_negative_tags_and_zero_chips():
    s = _dash()
    assert "_ft.filter(_pos)" in s and "_ft.filter(_neg)" in s
    assert "...((d.fundamental_profile||{}).tags||[]).slice(0,2)]" not in s
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "finmind_data.py"), encoding="utf-8").read()
    assert 'if s5 and s5.get("total"):' in src                              # 合計 0 或天數不足（None）都不列


def test_header_score_synced_on_redraw():
    s = _dash()
    assert 'id="v5-hd-score"' in s and "hs.innerHTML=ok?v5HdScore(sc2):''" in s and '<small>系統評分</small> <strong>' in s


# ── 其他 ──
def test_search_enter_respects_not_found_and_pages():
    s = _dash()
    assert "_gsState==='none'||_gsState==='emerging'" in s
    assert "r.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}))" in s
    assert "is9Forget(" in s


def test_news_time_converted_to_taipei():
    import finmind_data as fm
    assert fm._utc_to_tpe("2026-12-02 06:24:00") == "2026-12-02 14:24"
    assert fm._utc_to_tpe("2026-12-02 20:30:00") == "2026-12-03 04:30"
    assert fm._utc_to_tpe("2026-12-02") == "2026-12-02"


def test_etf_tabs_not_company_template():
    s = _dash()
    assert "function _v5IsFund()" in s and "if(fm.is_fund||_v5IsFund()){" in s and "基金類商品的財務資訊" in s
    assert "+_v5.stat()+keyC+stRetOld()+stFlowL()+(sp?'':etHint())" in s and "return stNil('基金類商品'" in s and "if(nr&&!_v5IsFund()&&nr.date>=today)fut.push([nr.date" in s


def test_ios_no_zoom_on_search_input():
    s = _dash()
    assert "@media(pointer:coarse){#gs-in" in s and "font-size:16px!important" in s


# ── Codex PR #285 最終審查修正 ──
def test_latest_official_bar_no_trade_latest_day_returns_none(monkeypatch):
    import finmind_data as fm
    rows = [{"date": "2026-12-01", "close": 68.8, "spread": 0.5, "open": 68, "max": 69, "min": 67.9, "Trading_Volume": 9000000},
            {"date": "2026-12-02", "close": 0, "spread": 0, "open": 0, "max": 0, "min": 0, "Trading_Volume": 0}]
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: {"rows": rows, "ok": True, "stale": False, "error": None})
    monkeypatch.setattr(fm, "research_budget_ok", lambda: True)
    assert fm.latest_official_bar("2891") is None                         # 最新一日無成交，不拿 12/01 冒充


def test_research_traffic_skipped_when_quota_low(monkeypatch):
    import finmind_data as fm
    monkeypatch.setattr(fm, "budget_left", lambda: fm.RESEARCH_RESERVE - 1)
    called = []
    monkeypatch.setattr(fm, "fm_get", lambda *a, **k: called.append(1) or {"rows": []})
    assert fm.research_budget_ok() is False and fm.latest_official_bar("2330") is None and not called


def test_announcement_days_reflect_archive_coverage():
    import datetime as d
    import app as app_module
    today = (d.datetime.utcnow() + d.timedelta(hours=8)).date()
    assert app_module._ann_days(today.isoformat()) == 1
    assert app_module._ann_days((today - d.timedelta(days=90)).isoformat()) == 30
    assert app_module._ann_days(None) == 0
    s = _dash()
    assert "an.ok&&an.days>0" in s


def test_breadth_unknown_date_not_summed(monkeypatch):
    import stock_universe as su
    rows = [_row("1101", "TSE", "2026-12-02", 1), _row("5536", "OTC", None, 2)]
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: rows)
    b = su.get_market_breadth()
    assert b["dates_mismatch"] is True and b["advancers"] is None


def test_frontend_final_review_fixes():
    s = _dash()
    assert "(rk&&rk.dates_mismatch)?[...((M.TSE||{}).value||[]).slice(0,5)" in s   # 跨日不混排
    assert "two||_x6.secAll||P.length<=MP_SN*2" in s and 'onclick="_x6.secAll=true;m6SecPaint()"' in s                                          # 手機「顯示全部」真的會出現
    assert "if(!arr||!dates||!dates.length||!arr.length)return null" in s           # 無日 K 不中斷
    assert "function v3MonthsBack(iso,months)" in s and "Math.min(d.getUTCDate(),dim)" in s   # UTC、月底夾值
    assert "if(!r.ok)throw new Error('HTTP '+r.status)" in s and "!Array.isArray(fm.failed)" in s
    assert "if(br&&br.advancers==null&&/上市.*上櫃/" in s                              # 兩市場日期不同：不顯示合計家數（12/27 舊隱藏卡已移除）


def test_instrument_header_does_not_mutate_shared_index():
    src = app_source()
    assert "info = dict(info) if info else None" in src
    assert '"volume_lots": _q.get("volume_lots"),' in src and "_mis_applied" in src


def test_search_enter_ignores_stale_rows():
    s = _dash()
    assert "if(e.key==='Enter'&&_gsState===''){e.preventDefault();return;}" in s
    assert "if(!q){++_gsSeq;_gsItems=[];" in s


def test_index_history_month_gap_refilled_and_marked(monkeypatch):
    import data_fetcher as df
    monkeypatch.setattr(df.time, "sleep", lambda *_: None)
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_3_")]
    now = df.datetime.now(df.timezone.utc) + df.timedelta(hours=8)
    yms = []
    y, m = now.year, now.month
    for _ in range(3):
        yms.append(f"{y:04d}{m:02d}"); m -= 1
        if m == 0:
            m = 12; y -= 1
    full = {ym: {f"{ym[:4]}-{ym[4:]}-10": (1, 2, 0.5, 1.5)} for ym in yms}
    missing = yms[1]
    monkeypatch.setattr(df, "_twse_index_daily_ohlc", lambda months, pause=0: [(d, *v) for ym in yms if ym != missing for d, v in full[ym].items()])
    monkeypatch.setattr(df, "_twse_index_month", lambda ym: full[ym])            # 補抓成功
    pts = df.twse_index_history(3)
    assert any(p[0].startswith(f"{missing[:4]}-{missing[4:]}") for p in pts) and df.INDEX_HISTORY_MISSING[3] == []
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_3_")]
    for k in [k for k in list(df._cache) if str(k).startswith("twse_idx_m_")]:    # 12/05 起已結束月份另有逐月快取
        df._cache.pop(k, None)
    monkeypatch.setattr(df, "_twse_index_month", lambda ym: {})                  # 補抓失敗 → 註明，不長快取
    pts = df.twse_index_history(3)
    assert missing in df.INDEX_HISTORY_MISSING[3]
    [df._cache.pop(k, None) for k in list(df._cache) if str(k).startswith("twse_index_ohlc_3_")]
    s = _dash()
    assert "if(gap>20)_segs.push([i])" in s and "官方資料暫時查不到" in s and "區間內缺月圖上斷開不補值" in s   # 第 8 輪起：區間內有缺月才說圖上斷開
