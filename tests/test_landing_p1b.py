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
    assert "先讀一份" in w and "台股波段研究" in w
    assert "收盤後 30 分鐘" not in w and "收盤後三小時" not in w
    assert "08:20 開盤前定案" in w and "18:30、22:00、06:00" in w


def test_login_cta_debounce_keeps_oauth_contract():
    w = _lw()
    assert "window.lwGo" in w and "lwGo(this)" in w
    assert "location.href='/auth/google'" in w and 'href="/auth/google"' in w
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
    assert "條件不會為了湊數而放寬" in w                       # 0 檔照實說明
    assert "lw-sig" not in w and "lw-blur" not in w and "🔒" not in w   # 不再用鎖頭＋模糊表格


def test_index_identity_and_dates():
    w = _lw()
    assert "d.name!=='TAIEX'" in w                              # 備援指數不冒充加權指數
    assert "最近可用快照" in w                                  # 盤中只說是快照，不宣稱即時


def test_risk_and_track_disclosures():
    w = _lw()
    assert "跳空、滑價與交易成本" in w and "最多虧多少" not in w
    assert "不代表任何使用者的實際成交或報酬" in w and "包含虧損" in w
    assert "期間 ${String(eq[0].d).slice(0,10)}" in w           # 期間由真實日期推得
    assert "不構成個人化投資建議" in w


def test_accessibility_and_motion():
    w = _lw()
    assert "c.inert=true" in w and "data-lw-inert" in w          # 背後儀表板不可被 Tab／讀屏器讀到
    assert "prefers-reduced-motion:reduce" in w and ":focus-visible" in w
    assert 'aria-label="頁內導覽"' in w and "<main" in w and "<footer" in w


def test_no_template_tells():
    w = _lw()
    for bad in ("FEATURES", "HOW IT WORKS", "TRACK RECORD", "lw-flow", "lw-fl-pause"):
        assert bad not in w
