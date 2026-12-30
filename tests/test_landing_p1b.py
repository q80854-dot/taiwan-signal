"""未登入首頁（2026-12-02 重做：使用者「很像 AI 隨便做的，人家看第一眼就不想登入；要做到像大型金融機構」）。
依 docs/research/codex/codex_20261202_landing_answer.md。保留歷次的事實與資料原則：
- 數字只用真實資料（/api/public/pulse、/api/public/summary）；載入中與未取得分開，不以 0 或估計值裝飾缺資料。
- 0 檔照實說明，不顯示鎖頭或「登入查看」。風險試算不寫成「最多虧多少」，並揭露跳空、滑價。
- 規則追蹤顯示全部結果與期間（由真實 equity 日期推得），附「不代表實際成交」揭露。
- 登入 CTA 防重送（lwGo）、bfcache 返回復原；OAuth 入口 /auth/google 不變。
"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def _lw():
    s = _dash()
    return s[s.index("function loginWall(){"):s.index("async function loadMembersPage(){")]


def test_headline_and_schedule_factual():
    w = _lw()
    assert '<h1 id="lp-h1">台股波段研究<s>，</s><br>數據標明出處。</h1>' in w
    assert "收盤後 30 分鐘" not in w and "收盤後三小時" not in w
    assert "例行定案時間：每個交易日 08:20（台北時間）" in w and "18:30、22:00、06:00" in w


def test_login_cta_debounce_keeps_oauth_contract():
    w = _lw()
    assert "window.lwGo" in w and "lwGo(this,event)" in w
    # 12/26：按下登入先過同意視窗（37a-login-consent.js），勾選後才帶條款版本前往；連結本身仍是 /auth/google（沒有 JS 時由伺服器送回首頁）
    assert "location.href=loginUrl()" in w and 'href="/auth/google"' in w and "location.href='/auth/google'" not in w
    assert "if(!window._lwAgreed){loginConsent(" in w
    assert "if(window._lwPending)return false" in w                       # 鍵盤 Enter 也不會重送
    assert "pageshow" in w
    assert "使用 Google 帳號登入" in w


def test_loading_vs_unavailable_no_fake_zero():
    w = _lw()
    assert "載入中…" in w and "未取得" in w and "lwFin" in w
    assert "不以 0 或估計值代替" in w


def test_funnel_real_numbers_and_zero_state():
    w = _lw()
    for k in ("universe", "examined", "passed", "found", "sent"):
        assert f"stage('{k}'" in w
    assert "無符合全部條件的正式訊號" in w and "本次盤前定案" in w            # 0 檔照實說明
    assert "if(x==='sent'&&!fin)v=null" in w and "setT('lp-fn-sent',pre?'未定案':finPend" in w   # 盤後初掃／複掃不把 0 說成「正式訊號 0 檔」
    assert "避免和另一批掃描混用" in w                          # 五個階段必須同一批
    assert "lw-sig" not in w and "lw-blur" not in w and "🔒" not in w   # 不再用鎖頭＋模糊表格


def test_index_identity_and_dates():
    w = _lw()
    assert "d.name!=='TAIEX'" in w                              # 備援指數不冒充加權指數
    assert "d<_ixDate" in w                                     # 較舊的資料不覆蓋較新的
    assert "最近可用快照" in w                                  # 盤中只說是快照，不宣稱即時


def test_risk_disclosures_and_no_track_record_on_landing():
    """2026-12-02 使用者：「未登入頁的規則追蹤結果刪除，換成別的」→ 不放績效；改放審核關卡、風控規格、試算器。"""
    w = _lw()
    assert "實際虧損可能超過試算" in w and "最多虧多少" not in w
    assert "lp-track" not in w and "lp-trk" not in w and "規則追蹤結果" not in w and "勝率" not in w
    assert "/^\\d{4}-\\d{2}-\\d{2}$/.test(m)" in w                  # 只接受完整日期，避免不安全插值
    assert "不構成個人化投資建議" in w


def test_accessibility_and_motion():
    w = _lw()
    assert "c.inert=true" in w and "data-lw-inert" in w          # 背後儀表板不可被 Tab／讀屏器讀到
    assert "prefers-reduced-motion:no-preference" in w and "prefers-reduced-motion: reduce" in w and ":focus-visible" in w
    assert 'aria-label="頁內導覽"' in w and "<main" in w and "<footer" in w
    assert "跳到主要內容" in w and "t.focus({preventScroll:true})" in w   # 跳轉後焦點跟著移動
    assert "Promise.allSettled([pPulse,pSum]).then(lwFin)" in w


def test_no_template_tells():
    w = _lw()
    for bad in ("FEATURES", "HOW IT WORKS", "TRACK RECORD", "lw-flow", "lw-fl-pause"):
        assert bad not in w


def test_public_summary_same_scan_run():
    import os as _os
    src = app_source()
    i = src.index("def api_public_summary")
    blk = src[i:i + 2200]
    assert 'x.get("run_id") == rid' in blk and '"run_id_matched"' in blk


def test_page_title_matches_positioning():
    s = _dash()
    assert "<title>台股波段｜盤前研究</title>" in s and "智慧交易系統</title>" not in s


def test_scan_batch_kind_and_perf_fields():
    import app as app_module
    k = app_module._scan_batch_kind({"date": "2026-12-02 16:46"})
    assert k["name"] == "盤後初篩" and k["final"] is False and k["inferred"] is True
    assert app_module._scan_batch_kind({"slot": "0820"})["final"] is True
    w = _lw()
    assert "d===_ixDate&&_ixOff&&!official" in w                           # 同日官方收盤不被快照覆蓋


def test_privacy_notice_reachable_before_login():
    w = _lw()
    # CTA 旁、底部 CTA、頁尾都能打開（2026-12-03 CTA 旁改連到獨立的 /privacy 隱私說明頁）
    assert 'id="lp-privacy"' in w and w.count('href="#lp-privacy"') + w.count('href="/privacy"') >= 3
    assert "帳號識別碼、名稱與電子郵件" in w and "不會取得或保存你的 Google 密碼" in w
    assert "t.tagName==='DETAILS')t.open=true" in w


def test_inferred_batch_never_final_and_sample_scopes():
    import app as app_module
    assert app_module._scan_batch_kind({"date": "2026-12-03 08:37"})["final"] is False   # 推定的 08:20 場次不當成正式定案
    assert app_module._scan_batch_kind({"slot": "9999", "date": "2026-12-03 08:37"}) is None   # 不認得的場次不推定
    src = app_source()
    i = src.index("def api_public_summary")
    blk = src[i:i + 4000]
    assert "get_performance_summary" not in blk and 'out["perf"]' not in blk   # 未登入頁移除績效：公開摘要不回傳
    w = _lw()
    assert "正式訊號待盤前定案" in w and "定案狀態未確認" in w



def test_public_contact_without_login():
    w = _lw()
    assert w.count("taiwansignalonrender@gmail.com") >= 4                     # 隱私告知與頁尾都有（連結＋文字）
    assert "（不需登入）" in w


def test_landing_v5_showcase_sections():
    w = _lw()
    for sec in ('id="lp-checks"', 'id="lp-rspec"', 'id="lp-cal"', 'id="lp-faq"', "我們不做的事"):
        assert sec in w, sec
    chk = w[w.index('id="lp-chk"'):w.index('id="lp-chk-b"')]
    assert chk.count("<li><b>") == 8                                           # 8 道關卡（12/28 起不編號：不是先後順序）
    assert "rs.per_trade_pct" in w and "rs.exdiv_block_days" in w              # 規格表讀系統實際設定
    assert "capC*bp/1000000n" in w and "停損價需低於進場價" in w and "不是交易建議" in w                    # 試算器公式與標示
    assert "s.next_scan" in w and "clearInterval(_tk)" in w                    # 倒數用後端排程、頁面移除即停止
    assert "w.setAttribute('data-ud',b.dataset.ud)" in w                       # 漲跌配色即時切換


def test_next_scan_skips_weekends_and_holidays():
    from datetime import datetime, timedelta, timezone
    import app as app_module
    tz = timezone(timedelta(hours=8))
    f = lambda t: app_module._next_scan_info(datetime.strptime(t, "%Y-%m-%d %H:%M").replace(tzinfo=tz))
    assert f("2026-12-02 17:00")["slot"] == "1830"
    assert f("2026-12-04 23:00")["at"].startswith("2026-12-07T06:00")          # 週五夜 → 下週一清晨
    assert f("2026-12-31 23:00")["at"].startswith("2027-01-04T06:00")          # 元旦與週末跳過


def test_v5_review_risk_wording_matches_enforcement():
    """Codex v5 審查：15% 只是組合風險面板警示，發訊前以未平倉合計上限為準；8 項檢查不寫成逐關淘汰；補 08:55 備援。"""
    w = _lw()
    assert "組合風險警示門檻" in w and "超過就暫停新單" not in w and "最壞情況上限" not in w
    assert "發訊前未平倉風險上限" in w
    assert "盤前定案的 8 項檢查" in w and "任何一關資料不足或不符合" not in w
    assert "08:55" in w and "已到排程時間，等待掃描結果" in w and "nextAt&&Date.now()>=nextAt?g>60000:g>300000" in w
    assert "未檢查資金是否足以買入" in w


def test_landing_v5c_refresh_and_copy():
    """Codex 複審（12/02）：排程時間到或每 5 分鐘重新取得整份摘要並重畫掃描卡；文案與實作一致。"""
    w = _lw()
    assert "const renderSum=s=>{" in w and "if(_inflight)return _inflight;" in w            # 單一調度、同時間只有一筆
    assert "if(!w.isConnected){clearInterval(_tk)" in w and "if(!w.isConnected)return;" in w # 離開頁面就停、回應也忽略
    assert "if(s.scan&&s.scan.error&&_good.scan&&!_good.scan.error" in w                               # HTTP 200 部分失敗保留上一份
    assert "mini.textContent='查看掃描摘要'" in w                                           # 重畫先清回初始狀態
    assert "stage('found','初步候選'" in w and "到隔天清晨掃描 5 次" not in w
    assert "資料不完整的股票不會產生訊號" not in w and "不單獨淘汰" not in w
    assert "部分基本面條件不符時直接排除" in w and "嘗試備援定案" in w
    assert "綜合 5 次掃描產生" not in w and "未通過風險上限檢查" not in w
    assert 'href="#lp-rspec">風控規格</a>' in w


def test_risk_basis_15pct_is_warning_only():
    import risk_manager, inspect
    src = inspect.getsource(risk_manager)
    assert "超過即暫停新單" not in src and "組合風險面板警示" in src


def test_public_summary_reports_fallback_final(monkeypatch):
    """Codex 複審：08:55 備援定案不寫掃描稽核 → 公開摘要另給「最近一次盤前定案」（只有檔數，不含個股）。"""
    import app as A, freshness
    from datetime import datetime
    from state_store import store
    tpe = freshness.now_tpe().tzinfo
    now = datetime(2026, 12, 2, 9, 30, tzinfo=tpe)   # 週三
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, *a, **k: d.weekday() < 5)
    store.set_meta("consensus_done:2026-12-02", {"at": "2026-12-02T00:56:00+00:00", "mode": "fallback_0600",
                                                 "sent": ["2330.TW", "6488.TWO"], "summary": {}})
    f = A._latest_final_public(now)
    assert f == {"session": "2026-12-02", "mode": "fallback", "sent": 2, "at": "2026-12-02T00:56:00+00:00"}
    # 08:20 前不可能有當天定案：往前找上一個交易日
    store.set_meta("consensus_done:2026-12-01", {"at": "x", "mode": "final", "sent": [], "summary": {}})
    f2 = A._latest_final_public(datetime(2026, 12, 2, 7, 0, tzinfo=tpe))
    assert f2["session"] == "2026-12-01" and f2["mode"] == "final" and f2["sent"] == 0
    assert "2330" not in str(f)                       # 不公開個股


def test_public_summary_read_failure_is_error_not_none(monkeypatch):
    """Codex 複審：資料庫讀取失敗要回 error（前端保留上一份），不能偽裝成「尚無紀錄」或「沒有定案」。"""
    import app as A
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    # 12/26：前面的測試可能還有背景請求正在算公開摘要（持有同一把鎖，算完會寫進快取，且是用真的資料庫算的）。
    # 先等那些在途的計算結束，再清掉兩層共用快取，讓這次一定用上面替換過的讀取函式重算（不受執行順序影響）。
    import time as _t, protect
    _end = _t.time() + 30
    while _t.time() < _end and any(k[0][1] == "api_public_summary" for k in list(A._RESP_LOCKS)):
        _t.sleep(0.05)
    A._RESP_CACHE.clear()
    protect.clear_cache()
    j = A.app.test_client().get("/api/public/summary").get_json()
    assert j["scan"] == {"error": True} and j["final"] == {"error": True}
    # 稽核讀得到、掃描紀錄讀不到：同樣是 error，不公開只有一半的漏斗
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {"date": "2026-12-02 08:36", "run_id": "r1", "universe": 10,
                                                                "examined": 9, "passed": 8}) if k == "last_scan_audit" else ("missing", None))
    monkeypatch.setattr(store, "read_scan_history", lambda n=5: ("error", []))
    A._RESP_CACHE.clear()                             # 公開摘要共用 30 秒；同一測試換資料要先清掉
    j = A.app.test_client().get("/api/public/summary").get_json()
    assert j["scan"] == {"error": True} and j["final"] is None


def test_public_summary_hist_read_failure_without_audit(monkeypatch):
    """沒有稽核紀錄、但掃描紀錄也讀不到：是讀取失敗，不是「尚無紀錄」。"""
    import app as A
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    monkeypatch.setattr(store, "read_scan_history", lambda n=5: ("error", []))
    A._RESP_CACHE.clear()
    j = A.app.test_client().get("/api/public/summary").get_json()
    assert j["scan"] == {"error": True}


def test_public_summary_final_confirmed_flag(monkeypatch):
    """Codex 複審第 9 輪：08:20 這批的綜合定案是否完成，由 consensus_done 確認（完成／尚未完成／讀取失敗）。"""
    import app as A
    from state_store import store
    audit = {"date": "2026-12-02 08:36", "slot": "0820", "run_id": "r1", "universe": 10, "examined": 9, "passed": 8}
    monkeypatch.setattr(store, "read_scan_history", lambda n=5: ("ok", [{"run_id": "r1", "signals_found": 5, "signals_sent": 0}]))
    for cons, want in ((("ok", {"mode": "final"}), True), (("ok", {"mode": "fallback_0600"}), "fallback"),
                       (("missing", None), False), (("error", None), None)):
        monkeypatch.setattr(store, "read_meta", lambda k, cons=cons: ("ok", audit) if k == "last_scan_audit"
                            else (cons if k == "consensus_done:2026-12-02" else ("missing", None)))
        A._RESP_CACHE.clear()
        j = A.app.test_client().get("/api/public/summary").get_json()
        assert j["scan"]["final_confirmed"] == want and type(j["scan"]["final_confirmed"]) is type(want), cons


def test_hero_images_1228():
    """12/28 首屏山脊圖：四個固定檔名、長期快取、其他檔名 404；前後端版本一致；只對沒登入的訪客預載。"""
    import re
    import app as A
    import members
    w = _lw()
    v = re.search(r"LP_IMG_V='([^']+)'", w).group(1)
    assert v == A.LANDING_HERO_V
    c = A.app.test_client()
    for n, ct, cap in (("ridge-d.avif", "image/avif", 70), ("ridge-m.avif", "image/avif", 45),
                       ("ridge-d.webp", "image/webp", 70), ("ridge-m.webp", "image/webp", 45)):
        r = c.get(f"/hero/{n}?v={v}")
        assert r.status_code == 200 and r.content_type == ct and "immutable" in r.headers["Cache-Control"]
        assert 5_000 < len(r.data) < cap * 1024, (n, len(r.data))
        assert f"/hero/{n}?v=${{LP_IMG_V}}" in w
    for bad in ("x.avif", "..%2fdashboard.html", "ridge-d.png"):
        assert c.get("/hero/" + bad).status_code == 404
    old = members.enabled
    try:
        members.enabled = lambda: True
        ls = c.get("/").headers.getlist("Link")
        assert len(ls) == 2 and all(f"?v={v}>" in x and "rel=preload" in x for x in ls)
        c.set_cookie(members.COOKIE, "x")
        assert not c.get("/").headers.getlist("Link")
        members.enabled = lambda: False
        assert not A.app.test_client().get("/").headers.getlist("Link")
    finally:
        members.enabled = old


def test_hero_states_data_and_antifraud():
    """圖上的歷史收盤都要標日期；圖的資料範圍寫清楚；防詐提醒在首屏。"""
    w = _lw()
    for x in ("4,089.93", "2008/11/20", "8,681.34", "2020/3/19", "17,391.76", "2025/4/9", "1999 年到 2026/12/24"):
        assert x in w, x
    hero = w[w.index('class="lp-hero'):w.index('class="lp-edge')]
    assert "防詐提醒" in hero and "165" in hero and "驗證碼" in hero
    assert "勝率" not in w and "報酬率" not in hero
