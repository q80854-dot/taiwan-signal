"""2026-12-03 互動觀察員報告修正（純顯示；不動策略）。"""
import os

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
