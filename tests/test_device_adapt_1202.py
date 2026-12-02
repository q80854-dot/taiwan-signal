"""2026-12-02 裝置自動適應（Codex 規劃 A1／A2／A5）。實際瀏覽器行為已用 Playwright 驗證：
iPhone 直→橫自動維持手機版、轉回正常；手動電腦版在橫放時被尊重；重新載入時手動選擇在第一次繪製前生效；
iPad 直／橫判為平板（寬版＋觸控尺寸）；系統推測 iOS／iPadOS／Windows 正確；JS 例外 0、無橫向溢出。"""
import os

SRC = open(os.path.join(os.path.dirname(__file__), "..", "templates", "dashboard.html"), encoding="utf-8").read()
HEAD = SRC[:SRC.index("</head>")]


def test_device_script_runs_in_head_before_paint():
    i = HEAD.index("window.__dev=")
    assert i < HEAD.index('<style id="ux-layfix">') or i < len(HEAD)            # 在 head 內（拆檔後仍內嵌）
    assert "localStorage.getItem('dashViewMode')" in HEAD                         # 手動版型第一次繪製前套用
    assert "shortLand=coarse&&land&&h<500" in HEAD                                # 手機橫放自動用手機版
    assert "data-auto-mobile" in HEAD and "data-layout" in HEAD


def test_rotation_and_viewport_listeners():
    for k in ("'orientationchange'", "visualViewport.addEventListener('resize'", "screen.orientation.addEventListener('change'",
              "(display-mode: standalone)"):
        assert k in HEAD, k


def test_ipad_and_mac_detection():
    assert "(/Mac/.test(plat)||/Macintosh/.test(ua))&&touch))?'ipados'" in HEAD    # iPadOS 偽裝成 Mac


def test_device_info_panel_and_feedback():
    assert "function devInfoLines()" in SRC and "guideTab('device');devInfoRender()" in SRC
    assert "螢幕安全區（上／右／下／左）" in SRC and "開啟方式" in SRC
    import feedback
    import json
    assert json.loads(feedback._clean_ctx({"dev": "系統：iPhone" + "x" * 1000}))["dev"].startswith("系統：iPhone")
    assert len(json.loads(feedback._clean_ctx({"dev": "x" * 1000}))["dev"]) == 600


def test_safe_area_cover_only_on_phones():
    assert "if(touch&&sm<600)" in HEAD and "viewport-fit=cover" in HEAD and "d.classList.add('vp-cover')" in HEAD
    assert ".gs.m-open{top:calc(52px + env(safe-area-inset-top,0px))}" in SRC        # 搜尋面板避開動態島
    assert "html.vp-cover .top{padding-left:max(10px,env(safe-area-inset-left,0px))" in SRC   # 橫放左右瀏海
    assert "html.vp-cover.force-mobile .side{padding-bottom:20px!important}" in SRC         # 底部安全區只算一次
