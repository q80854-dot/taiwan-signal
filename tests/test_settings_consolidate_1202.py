"""2026-12-02 使用者：「每個人都可以調的東西，先移到設定那邊去調整」（深色模式、手機版／電腦版、資訊密度）。
頁首與帳號選單不再各放一顆切換鈕，改成一顆「個人設定」；主題多一個「跟隨系統」。只影響畫面。"""
import os


def _dash():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html")
    return open(p, encoding="utf-8").read()


def test_header_has_single_settings_button():
    s = _dash()
    # 12/28：頂列不再放設定鈕，入口在「更多」面板（一個）與帳號選單
    panel = s[s.index('id="side"'):s.index('id="content"')]
    assert panel.count('data-go="settings"') == 1 and "個人設定" in panel
    for gone in ('id="theme-btn"', 'id="density-btn" onclick', 'id="view-toggle-btn" onclick'):
        assert gone not in s


def test_account_menu_no_scattered_toggles():
    s = _dash()
    assert "it('toggleTheme()','深色／淺色模式')" not in s and "it('toggleViewMode()','切換電腦版／手機版')" not in s
    assert "it(\"go('settings')\",'個人設定')" in s


def test_theme_follow_system():
    s = _dash()
    assert "['system','跟隨系統']" in s and "function applyThemeMode(mode,fromServer)" in s
    assert "if(t==='system'){t=(window.matchMedia" in s                       # 首次繪製前就套用，避免閃色
    assert "matchMedia('(prefers-color-scheme: dark)').addEventListener('change'" in s
    assert "['dark','light','system'].includes(p.theme)" in s                 # 帳號同步也認得跟隨系統
