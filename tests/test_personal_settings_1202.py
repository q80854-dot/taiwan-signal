"""2026-12-02 個人設定第一批（使用者：參考大型金融網站，讓使用者自行調整；Codex 建議 8 項）。
只改顯示：漲跌配色（紅漲綠跌／綠漲紅跌／橘漲藍跌）、行情閃動、主題、版型、密度、自選股樣式與排序。"""
import os
import re


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_palette_preloaded_before_first_paint():
    s = _dash()
    head = s[:s.index("</head>")]
    i = head.index("dashMarketPalette")
    assert i < head.index('<style id="ux-palette">')               # 頁首腳本先套 data-mp，不會先紅後綠閃一下
    assert "setAttribute('data-mp'" in head[:i + 300] and "dashQuoteFlash" in head


def test_palette_css_covers_all_themes_and_local_scopes():
    s = _dash()
    css = s[s.index('<style id="ux-palette">'):s.index("</style>", s.index('<style id="ux-palette">'))]
    for mp in ("intl", "acc"):
        for th in ("light", "dark"):
            assert f"html[data-mp={mp}][data-theme={th}]" in css
        assert f"html[data-mp={mp}] .v4-dark" in css                  # 首頁深色卡片的局部 token
    for tok in ("--up:", "--down:", "--chart-up:", "--chart-down:", "--hero-up:", "--up-soft:", "--hm-u3:"):
        assert tok in css
    assert "--up-c:var(--up)" not in css                              # 跑馬燈不可自我參照（CSS 變數循環會失效）
    assert ".x6-t.u3{background:var(--hm-u3)}" in css                 # 熱力圖改走 token
    assert "html[data-qflash=off] .ts-flash-up" in css


def test_js_charts_use_palette_not_hardcoded_hex():
    s = _dash()
    assert "function _pal()" in s
    for frag in ("const segs=[[0,20,'#18a957']", "bull:['#e5484d','多頭排列']", "[Math.PI*.2,0,'#e5484d']"):
        assert frag not in s, frag


def test_settings_page_wired():
    s = _dash()
    assert 'id="page-settings"' in s and "go('settings')" in s and "settings:'個人設定'" in s
    assert "if(id==='settings'){try{stRender();}" in s
    for label in ("紅漲綠跌", "綠漲紅跌", "橘漲藍跌", "行情更新閃動", "資訊密度", "預設樣式", "預設排序", "恢復全部預設"):
        assert label in s, label
    assert "不會影響任何訊號、評分、風控、推播或掃描結果" in s


def test_ui_prefs_validates_values_and_syncs_account():
    s = _dash()
    i = s.index("const UiPrefs={")
    blk = s[i:s.index("function uiRepaint()", i)]
    assert "['tw','intl','acc'].includes(v)?v:'tw'" in blk               # 非法值回預設
    assert "MyPrefs.set({marketPalette:v})" in blk and "if(!fromServer)" in blk
    assert "DEF:{theme:'light',view:'auto',density:'comfort',mp:'tw',qflash:'on'" in blk
    ap = s[s.index("const MyPrefs={"):s.index("try{MyPrefs.load();}catch(e){}")]
    assert "p.marketPalette" in ap and "UiPrefs.setMp(p.marketPalette,true)" in ap


def test_settings_options_are_accessible_radios_with_touch_size():
    s = _dash()
    assert 'role="radiogroup"' in s and 'role="radio" aria-checked=' in s
    m = re.search(r"\.st-opt\{min-height:(\d+)px", s)
    assert m and int(m.group(1)) >= 44


def test_display_only_never_touches_strategy_modules():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fn in ("scanner.py", "shadow.py", "fund_score.py", "telegram_bot.py", "delivery.py"):
        src = open(os.path.join(root, fn), encoding="utf-8").read()
        assert "marketPalette" not in src and "dashMarketPalette" not in src, fn
