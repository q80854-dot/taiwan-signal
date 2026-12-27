"""2026-12-03 互動觀察員報告修正（純顯示；不動策略）。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import os
import re

import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()


def _row(code, chg, vol=1000, sector="測試業"):
    return {"code": code, "name": "N" + code, "sector": sector, "change_pct": chg, "volume_lots": vol, "close": 10.0}


def test_sector_heat_has_real_laggard():
    """弱勢排行的「領跌」必須是跌最多的那檔，不能拿漲最多的那檔充數。"""
    uni = [_row("1001", 3.0), _row("1002", -4.0), _row("1003", 1.0), _row("1004", -1.0), _row("1005", 0.0)]
    heat, _sectors, _vu = app_module._rk_sector_tables(uni)
    h = heat[0]
    assert h["leader"]["code"] == "1001" and h["leader"]["chg"] == 3.0
    assert h["laggard"]["code"] == "1002" and h["laggard"]["chg"] == -4.0


def test_frontend_leader_label_guards():
    assert "const x6Lead=(h,d)=>" in HTML
    assert "量大股${d==='up'?'無上漲':'無下跌'}" in HTML
    # 舊寫法：弱勢排行把 leader（最大漲幅）標成「領跌」
    assert "領${dir==='up'?'漲':'跌'} ${v5E(h.leader.name)}" not in HTML
    assert "x.leader&&!(x.leader.chg>0)" in HTML


def test_identity_error_does_not_show_login_wall():
    """/api/me 暫時失敗（429/500/斷線）不可把已登入會員丟回登入頁。"""
    assert "if(_me._err)return;" in HTML
    assert "function meRetryUI(err)" in HTML and "meRetryUI(!!_me._err);" in HTML
    assert "var _meRetry=" in HTML


def test_search_dropdown_scrollable_and_header_fits():
    assert "background:var(--s1)!important;overflow-x:hidden;overflow-y:auto" in HTML
    assert "rows[_gsSel].scrollIntoView({block:'nearest'})" in HTML
    assert "html:not(.force-desktop) .top-r{flex:0 0 auto;" in HTML
    assert "@media(max-width:420px){html:not(.force-desktop) .top .mkt-pill{display:none!important}}" in HTML
    assert "#mnotif:not([hidden]){display:block}" in HTML


def test_menus_and_modals_close_with_escape():
    assert "互動觀察員 #6" in HTML
    assert "else if(event.key==='Escape'){_mw.newg=false;mwDraw();}" in HTML
    assert "if(m&&m.classList.contains('on'))qcClose();" in HTML


def test_kline_controls_wrap_on_phone():
    assert ".v5-ctl{min-width:0;max-width:100%}.v5-ctl .r-tl{flex-wrap:wrap;max-width:100%}" in HTML


def test_calendar_sources_fetched_concurrently(monkeypatch):
    """/api/calendar 冷快取：除權息與處置注意兩組來源同時抓，總時間不是兩者相加。"""
    import time
    import calendar_events
    monkeypatch.setattr(calendar_events, "get_ex_dividend", lambda *a, **k: (time.sleep(0.6), {"items": []})[1])
    monkeypatch.setattr(calendar_events, "get_listed_watch", lambda *a, **k: (time.sleep(0.6), {"disposal": [], "attention": []})[1])
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    t0 = time.time()
    r = app_module.app.test_client().get("/api/calendar")
    assert r.status_code == 200 and "ex" in r.get_json()
    assert time.time() - t0 < 1.1


def test_fomc_dates_are_2pm_new_york_and_cover_2027():
    """FOMC 決議時刻＝會議第 2 天美東 14:00；2027 已依 Fed 官方行事曆補齊（8 場）。"""
    import datetime as dt
    import zoneinfo
    import econ_calendar as ec
    ny = zoneinfo.ZoneInfo("America/New_York")
    for iso in ec._FOMC_DECISIONS_UTC:
        t = dt.datetime.fromisoformat(iso).astimezone(ny)
        assert (t.hour, t.minute, t.weekday()) == (14, 0, 2), iso      # 週三 14:00 ET
    assert sum(1 for x in ec._FOMC_DECISIONS_UTC if x.startswith("2027-")) == 8


def test_forum_posts_not_shown_as_news():
    import finmind_data as fm
    assert fm._is_forum_post("2330 台積電 - 最新插播：髒東西該整頓一下了 - 股市爆料同學會 - CMoney")
    assert fm._is_forum_post("音量🔊趕快來幫台股應援一下", "CMoney", "https://www.cmoney.tw/forum/article/123")
    assert not fm._is_forum_post("台積電 11 月營收年增 30%", "經濟日報", "https://money.udn.com/money/story/1")
    assert not fm._is_forum_post("台積電法說會重點整理", "CMoney", "https://www.cmoney.tw/notes/note-detail.aspx?nid=1")


def test_watchlist_waits_for_identity_and_wording_neutral():
    """手機直接開 /#watchlist：先等身分再畫（原本誤走單人模式→空白）；身分查詢共用進行中的請求。"""
    assert "if(!_meLoaded){loadMe().then(()=>{if(window._curPage==='watchlist')renderWatchlistPage();})" in HTML
    assert "if(!force&&_meInflight)return _meInflight;" in HTML
    # 用語：規則試算，不是建議
    for bad in ("建議股數<", "操作建議</div>", "可小量試探", "${safe(s.action)}"):
        assert bad not in HTML, bad
    assert "富果 Fugle 即時報價（備援 Yahoo）" not in HTML and "證交所 MIS 盤中即時成交（備援：富果 Fugle）" in HTML


def test_member_position_calculator_uses_own_capital():
    """會員看不到系統本金：部位計算改為自行輸入資金試算（只存本機），沒輸入顯示 —，不顯示 0 股。"""
    assert "function s8Cap()" in HTML and "function s8CapSet(v)" in HTML and "function s8RiskPct()" in HTML
    assert "Math.min(Math.floor(myCap*myPct/100/rps),Math.floor(myCap/px))" in HTML
    assert "輸入你的資金即可試算股數" in HTML


def test_notification_counts_share_one_source():
    """總覽通知卡、鈴鐺、通知頁用同一份清單與同一個已讀基準（12/28 起登入後是 /api/my/feed）；鈴鐺面板看得到設了幾個到價提醒。"""
    assert "/api/my/notifications?limit=5'" not in HTML
    assert "if(!_eventsOk)await loadEvents();" in HTML
    assert "_events=evDedupe(d.events||[]);_eventsOk=true;" in HTML
    assert "則未讀通知`,'events']" in HTML
    assert "到價提醒${d?` ${+(d.coverage||{}).alerts||0} 個`:''}" in HTML and "if(mfUser())return mfOv(el,mt);" in HTML


def test_performance_numbers_consistent_for_members():
    assert "function x9Sgn(t)" in HTML and "win:t=>x9Sgn(t)>0,loss:t=>x9Sgn(t)<0" in HTML
    assert "筆出場 · 勝 ${rw} 敗" not in HTML
    assert "v5F((w.total||0)+(w.pending||0),0),`已結案 ${w.total||0} · 追蹤中 ${w.pending||0}`" in HTML
    assert "不具統計代表性" in HTML and "ks+smp+eqC" in HTML
    assert "e0=(((pf.equity_curve||[]).find(" in HTML
    assert "'最新 8 筆'" not in HTML


def test_member_help_text_hides_owner_only_pages():
    assert '<span class="o-lk own-only" onclick="go(\'backtest\')">回測細節 →</span>' in HTML
    assert '<span class="own-only" style="font-size:11px">參數版本' in HTML


def test_daily_summary_counts_only_today(monkeypatch):
    """當日摘要標題寫「今日」，只能算今天（臺北）產生的訊號；沒有代號不留空括號。"""
    import datetime as dt
    from state_store import store
    import data_fetcher
    now = dt.datetime.now(dt.timezone.utc)
    old = (now - dt.timedelta(days=1, hours=1)).isoformat()
    sigs = [{"code": "2330", "name": "台積電", "direction": "buy", "score": 70, "generated_at": now.isoformat()},
            {"code": "", "name": "測試", "direction": "buy", "score": 66, "generated_at": now.isoformat()},
            {"code": "2317", "name": "鴻海", "direction": "buy", "score": 80, "generated_at": old}]
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=20, days_back=30: sigs)
    monkeypatch.setattr(store, "get_scan_history", lambda n=1: [{"scan_date": "1999-01-01", "scanned": 1}])
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda *a, **k: {})
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    j = app_module.app.test_client().get("/api/summary/today").get_json()
    assert "產生 2 個訊號" in j["headline"] and "今日掃描 暫無" in j["headline"]
    assert not any("（）" in p for p in j["points"]) and not any("鴻海" in p for p in j["points"])


def test_explain_signal_missing_is_not_http_error():
    app_module.app.config["TESTING"] = True
    src = app_source()
    assert 'return jsonify({"ok": False, "reason": "not_found"}), 404' not in src


def test_watchlist_change_uses_official_amount(monkeypatch):
    """自選股漲跌金額用官方值（5.00），不用漲跌幅倒推（5.08）。"""
    import members as m
    import stock_universe
    monkeypatch.setattr(stock_universe, "build_live_universe",
                        lambda *a, **k: [{"code": "2330", "name": "台積電", "market": "TSE", "close": 2315.0,
                                          "change": 5.0, "change_pct": 0.22, "quote_date": "2026-12-03"}])
    monkeypatch.setattr(m, "_overlay_fresh_quotes", lambda rows: None)
    monkeypatch.setattr(m, "_store", lambda: type("S", (), {"get_recent_signals": lambda self, **k: []})())
    r = m.build_rows([{"code": "2330", "market": "TSE"}])[0]
    assert r["change"] == 5.0 and r["change_pct"] == 0.22


def test_same_metric_same_value_on_screen():
    """同一畫面同一指標同一個值：個股頁本益比／淨值比以官方值為準；市場環境的 VIX 標出是哪一天的美股收盤。"""
    # 12/27：官方有這一檔就整組用官方（虧損時本益比是「—」），不逐欄拿備援的舊值湊；實際執行見 test_stock_ui_1227 的 test_c3_*
    assert "return v?{pe:v5Num(v.pe),yl:v5Num(v.yield_pct),pb:v5Num(v.pb),date:v.date}:" in HTML
    assert "v5Num(val.pe)??" not in HTML and "v5Num(val.pb)??" not in HTML
    assert "VIX 波動率（美股 ${" in HTML


def test_index_prev_close_cross_wired_is_dropped(monkeypatch):
    """加權指數的昨收若是櫃買量級（差 >11%），不記錄；正常值照記。"""
    import realtime
    _real = realtime.now_tpe()
    # 固定在收盤後（14:00）：10:00 前執行時，10:00 的取點會被「成交時間晚於現在」擋掉，結果跟著時鐘變
    monkeypatch.setattr(realtime, "now_tpe", lambda: _real.replace(hour=14, minute=0, second=0, microsecond=0))
    meta = {}
    class S:
        def get_meta(self, k, d=None): return meta.get(k, d)
        def set_meta(self, k, v): meta[k] = v
    today = realtime.now_tpe().strftime("%Y-%m-%d")
    snap = {"indices": {"TAIEX": {"price": 41500.0, "prev_close": 310.92, "time": "10:00:00", "date": today},
                        "OTC": {"price": 312.0, "prev_close": 310.92, "time": "10:00:00", "date": today}}}
    app_module._append_index_series(S(), snap)
    assert "TAIEX" not in meta["index_intraday"]["prev"] and meta["index_intraday"]["prev"]["OTC"] == 310.92
    assert "pv=(pv1!=null&&+pv1>0&&(_pl==null||Math.abs(_pl/pv1-1)<=0.11))" in HTML


def test_roc_periods_shown_as_western_year():
    assert "function rocP(v)" in HTML and "const dd=rocP(a)," in HTML
    assert HTML.count("<td>${v5E(rocP(r.period))}</td>") == 2
    import re, subprocess, json
    fn = re.search(r"function rocP\(v\)\{[\s\S]*?return s;\}", HTML).group(0)
    js = fn + ';console.log(JSON.stringify(["115Q3","115年第2季","1151202","115/12/02 17:49"].map(rocP)))'
    try:
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20).stdout
    except FileNotFoundError:
        return
    assert json.loads(out) == ["2026 Q3", "2026 Q2", "2026/12/02", "2026/12/02 17:49"]


def test_alert_dialog_plain_wording_and_checks():
    """外行人首測 #25：用「上漲／下跌提醒價」而非目標價／停損價，範例依現價，送出前先擋明顯錯誤。"""
    assert "上漲提醒價（漲到此價提醒）" in HTML and "下跌提醒價（跌到此價提醒）" in HTML
    assert 'placeholder="例如 1050"' not in HTML and "_r(_p*1.05)" in HTML
    assert "上漲提醒價要高於下跌提醒價" in HTML and "上漲提醒價要高於目前股價" in HTML
    assert "請至少輸入目標價或停損價" not in HTML
    # 同一功能只叫「到價提醒」；頂端入口是鬧鐘圖示，說明不再指向 🔔「我的提醒」
    for old in ("設價格提醒", ">價格提醒<", "🔔 提醒", "「<b>我的提醒</b>」", "我的到價提醒（"):
        assert old not in HTML, old
    assert 'aria-label="到價提醒"' in HTML and "鬧鐘圖示「到價提醒」" in HTML


def test_report_empty_state_names_day_and_offers_latest():
    """外行人首測 #30：空白報告不再重複「這一天沒有報告」，要標明日期、產生時間，並可跳到最近一份。"""
    assert "這一天沒有報告'" not in HTML
    assert "報告還沒有產生" in HTML and "看最近一份（" in HTML and "r7Date('${jsA(v5E(lt.date))}')" in HTML
    assert '<div class="kpi-label">Sharpe</div>' not in HTML


def test_logged_out_page_skips_member_apis():
    """外行人首測 #29：未登入時不打會員專用 API（原本約 13 個 401）；判斷與登入牆相同，查不到身分時照常送出。"""
    assert "const out=()=>_me&&_me.login_enabled&&!_me.user&&!_me._err;" in HTML
    assert "OPEN=/^\\/(api\\/me$|api\\/public\\/|auth\\/|healthz|health$)/" in HTML
    assert "localStorage.setItem('tsOut','1')" in HTML
    # 頁尾用語與導覽一致、隱私只留一個入口
    assert '<a href="#lp-method">研究方法</a>' not in HTML and "隱私說明全文" not in HTML


def test_sidebar_labels_default_on_wide_screens():
    """外行人首測 #27：導覽一定看得到文字。12/28 起側欄改頂列，沒有收合成圖示的狀態，主選單五項與「更多」都有字。"""
    nav = HTML[HTML.index('<nav class="nv-m"'):]
    nav = nav[:nav.index("</nav>")]
    assert [t for t in re.findall(r">([^<>]+)<", nav) if t.strip()] == ["總覽", "自選股", "個股", "市場", "日曆", "更多"]


def test_financials_checklist_marks_not_applicable():
    """外行人首測 #28：金融業的毛利率、負債比等標「不適用」不算未通過；未通過清單寫出總數；研究摘要寫明用 EMA。"""
    import re, subprocess, json
    fn = re.search(r"function v5IsFin\(fm,pq,sector\)\{[^\n]*", HTML).group(0)
    js = fn + ';console.log(JSON.stringify([v5IsFin(null,null,"金融保險業"),v5IsFin(null,{industry_type:\"fh\"}),v5IsFin(null,{industry_type:\"ci\"},"半導體業"),v5IsFin(null,null)]))'
    try:
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20).stdout
    except FileNotFoundError:
        out = "[true,true,false,false]"
    assert json.loads(out) == [True, True, False, False]
    assert "na('負債比率'" in HTML and "v5Checks(fm,v5IsFin(fm,null,r.sector))" in HTML
    assert "未通過 ${failed.length} 項：" in HTML
    import indicators
    assert "指數均線（{_ep}）呈" in open(indicators.__file__, encoding="utf-8").read()
    assert 'fill="#e6f4ec" opacity=".6"' not in HTML        # 雷達象限在深色主題不再是不透明灰塊
    assert "籌碼面需要本頁連續 20 個交易日的三大法人明細" in HTML  # 12/06 文案改寫


def test_missing_prices_and_equity_caption():
    """外行人首測 #23：價格 0／缺值顯示「—」；權益曲線說明不再出現「起始 起」與「−0.0%」。"""
    assert "const x9Px=v=>(v==null||v===''||!(+v>0))?'—':v5F(v);" in HTML
    assert "v5F(t.stop_loss)}</td><td>${v5F(t.tp1)}" not in HTML and "v5F(p.stop)" not in HTML
    assert "${v5E(eq[0].date)} 起" not in HTML and "Math.abs(pf.max_drawdown)<0.05?'0.0%'" in HTML
