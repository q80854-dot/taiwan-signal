"""未登入首頁（2026-12-02 重做：使用者「很像 AI 隨便做的，人家看第一眼就不想登入；要做到像大型金融機構」）。
依 docs/research/codex/codex_20261202_landing_answer.md。保留歷次的事實與資料原則：
- 數字只用真實資料（/api/public/pulse、/api/public/summary）；載入中與未取得分開，不以 0 或估計值裝飾缺資料。
- 0 檔照實說明，不顯示鎖頭或「登入查看」。風險試算不寫成「最多虧多少」，並揭露跳空、滑價。
- 規則追蹤顯示全部結果與期間（由真實 equity 日期推得），附「不代表實際成交」揭露。
- 登入 CTA 防重送（lwGo）、bfcache 返回復原；OAuth 入口 /auth/google 不變。
"""
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def _lw():
    s = _dash()
    return s[s.index("function loginWall(){"):s.index("async function loadMembersPage(){")]


def test_headline_and_schedule_factual():
    w = _lw()
    assert '<h1 id="lp-h1">台股盤前波段研究</h1>' in w
    assert "收盤後 30 分鐘" not in w and "收盤後三小時" not in w
    assert "例行定案時間：每個交易日 08:20（台北時間）" in w and "18:30、22:00、06:00" in w


def test_login_cta_debounce_keeps_oauth_contract():
    w = _lw()
    assert "window.lwGo" in w and "lwGo(this,event)" in w
    assert "location.href='/auth/google'" in w and 'href="/auth/google"' in w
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
    assert "本次盤前定案無符合全部條件的正式訊號" in w            # 0 檔照實說明
    assert "if(x==='sent'&&!fin)v=null" in w and "於 08:20 盤前定案時產生" in w   # 盤後初掃／複掃不把 0 說成「正式訊號 0 檔」
    assert "避免和另一批掃描混用" in w                          # 五個階段必須同一批
    assert "lw-sig" not in w and "lw-blur" not in w and "🔒" not in w   # 不再用鎖頭＋模糊表格


def test_index_identity_and_dates():
    w = _lw()
    assert "d.name!=='TAIEX'" in w                              # 備援指數不冒充加權指數
    assert "d<_ixDate" in w                                     # 較舊的資料不覆蓋較新的
    assert "最近可用快照" in w                                  # 盤中只說是快照，不宣稱即時


def test_risk_and_track_disclosures():
    w = _lw()
    assert "跳空、滑價與交易成本" in w and "最多虧多少" not in w
    assert "不代表任何使用者的實際成交或報酬" in w and "虧損一併列入" in w
    assert "統計期間" in w and "isoD(eq[0].d)" in w              # 期間由真實日期推得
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
    src = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "app.py"), encoding="utf-8").read()
    i = src.index("def api_public_summary")
    blk = src[i:i + 2200]
    assert 'x.get("run_id") == rid' in blk and '"run_id_matched"' in blk


def test_page_title_matches_positioning():
    s = _dash()
    assert "<title>台股波段｜盤前研究</title>" in s and "智慧交易系統</title>" not in s


def test_scan_batch_kind_and_perf_fields():
    import app as app_module
    k = app_module._scan_batch_kind({"date": "2026-12-02 16:46"})
    assert k["name"] == "盤後初掃" and k["final"] is False and k["inferred"] is True
    assert app_module._scan_batch_kind({"slot": "0820"})["final"] is True
    w = _lw()
    assert "num(pf.pending)" in w and "pf.total-pf.closed" not in w        # 追蹤中＝尚未出場，不把逾期結案算進去
    assert "統計期間（出場日）" in w and "per.from" in w
    assert "d===_ixDate&&_ixOff&&!official" in w                           # 同日官方收盤不被快照覆蓋


def test_privacy_notice_reachable_before_login():
    w = _lw()
    assert 'id="lp-privacy"' in w and w.count('href="#lp-privacy"') >= 3          # CTA 旁、底部 CTA、頁尾都能打開
    assert "帳號識別碼、名稱與電子郵件" in w and "不會取得或保存你的 Google 密碼" in w
    assert "t.tagName==='DETAILS')t.open=true" in w


def test_inferred_batch_never_final_and_sample_scopes():
    import app as app_module
    assert app_module._scan_batch_kind({"date": "2026-12-03 08:37"})["final"] is False   # 推定的 08:20 場次不當成正式定案
    assert app_module._scan_batch_kind({"slot": "9999", "date": "2026-12-03 08:37"}) is None   # 不認得的場次不推定
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py"), encoding="utf-8").read()
    i = src.index("def api_public_summary")
    blk = src[i:i + 4000]
    assert "AND NOT (direction='sell' AND code LIKE ?)" in blk                 # 統計期間與勝率同一樣本
    assert '"curve"' in blk and '"max_trades": 100' in blk                     # 曲線與回撤範圍另列
    w = _lw()
    assert "正式訊號待盤前定案" in w and "定案狀態未確認" in w
    assert "最大回撤（上方近期結案曲線）" in w and "觸及停利／停損" in w


def test_public_contact_without_login():
    w = _lw()
    assert w.count("taiwansignalonrender@gmail.com") >= 4                     # 隱私告知與頁尾都有（連結＋文字）
    assert "（不需登入）" in w
