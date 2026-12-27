"""2026-12-27 全站樣式改版：共用樣式層（templates/dashboard/16a-style-polish.html）的規則。

- token 深淺色各一組、名稱相同；文字對底色的對比 ≥ 4.5（由 token 直接計算）
- 字級只用 12 級階梯（K 線圖 SVG 內的文字除外）
- 圓角只有三層（卡片 8／卡內與控制項 6／標籤 4），不另寫數字
- 共用層不寫死紅色或綠色，漲跌一律用 --up／--down（才能跟著漲跌配色設定換色）
- 不外加字型與圖片；減少動態、鍵盤焦點的規則都在
"""
import colorsys
import os
import re

import pytest

PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard")
SCALE = {11, 12, 13, 14, 16, 18, 20, 24, 28, 32, 36, 44}
LAYER = "16a-style-polish.html"
# 這次一起對齊字級的樣式段（15e、15h 是 K 線專屬，由 K 線那邊的測試管）
STYLE_PARTS = ["13-style-v9.html", "13a-style-v9-calendar-report.html", "14-style-v3.html", "15-style-v4.html",
               "15a-style-v4-markets.html", "15b-style-v4-signals.html", "15c-style-radar.html",
               "15d-style-crawler.html", "15f-style-security.html", "15g-style-uiux.html", "15i-style-compare.html",
               "16-style-tokens.html", LAYER]


def _raw(name):
    # 只讀這一個檔（tests/_appsrc.dashboard_part 會連同字母段一起讀，含 K 線專屬段）
    with open(os.path.join(PARTS, name), encoding="utf-8") as f:
        return f.read()


def _css(name=LAYER):
    return re.sub(r"/\*.*?\*/", "", _raw(name), flags=re.S)


def _tokens(selector, css):
    body = css[css.index(selector + "{") + len(selector) + 1:]
    return dict(re.findall(r"(--[\w-]+):([^;}]+)", body[:body.index("}")]))


LIGHT_SEL = "html[data-theme=light],html:not([data-theme=dark])"


def _themes():
    v3 = _css("14-style-v3.html")
    layer = _css()
    base = {}
    for m in re.finditer(r"([^{}]+)\{([^{}]*--up:#[^{}]*)\}", v3):
        key = "dark" if "data-theme=dark" in m.group(1) and ":not" not in m.group(1) else "light"
        base.setdefault(key, {}).update(re.findall(r"(--[\w-]+):([^;}]+)", m.group(2)))
    return {"light": {**base["light"], **_tokens(LIGHT_SEL, layer)},
            "dark": {**base["dark"], **_tokens("html[data-theme=dark]", layer)}}


def _lum(hex_):
    h = hex_.strip().lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    ch = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    ch = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in ch]
    return .2126 * ch[0] + .7152 * ch[1] + .0722 * ch[2]


def _contrast(a, b):
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + .05) / (y + .05)


def test_layer_tokens_have_light_and_dark():
    css = _css()
    light, dark = _tokens(LIGHT_SEL, css), _tokens("html[data-theme=dark]", css)
    need = {"--bg", "--s2", "--s3", "--line", "--line2", "--ink", "--t1", "--t2", "--t3", "--acc-soft",
            "--sel", "--sel-strong", "--seg-on", "--pop-sh"}
    assert need <= set(light), need - set(light)
    assert need <= set(dark), need - set(dark)
    assert all(light[k] != dark[k] for k in need)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_text_tokens_contrast(theme):
    t = _themes()[theme]
    bad = []
    for fg in ("--ink", "--t2", "--t3", "--up", "--down"):
        for bg in ("--bg", "--s1", "--s2"):
            c = _contrast(t[fg], t[bg])
            if c < 4.5:
                bad.append((fg, bg, round(c, 2)))
    assert not bad, (theme, bad)


@pytest.mark.parametrize("name", STYLE_PARTS)
def test_font_sizes_only_from_scale(name):
    bad = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", _css(name)):
        if re.search(r"\btext\b|svg", sel) or "fill:" in body:       # 圖表 SVG 內的文字
            continue
        sizes = re.findall(r"font-size:([\d.]+)px", body) + re.findall(r"font:[^;}]*?\s([\d.]+)px", " " + body)
        bad += [(sel.strip()[-60:], v) for v in sizes if float(v) and float(v) not in SCALE]
    assert not bad, (name, bad[:10])


def test_three_radii_only():
    css = _css()
    for tok in ("--rad-card:8px", "--rad-inset:6px", "--rad-sm:4px"):
        assert tok in css, tok
    raw = {v.strip() for v in re.findall(r"border-radius:([^;}]+)", css)}
    raw = {v.replace("!important", "").strip() for v in raw}
    allowed = {"0", "50%", "var(--rad-card)", "var(--rad-inset)", "var(--rad-sm)", "var(--card-r)"}
    assert raw <= allowed, raw - allowed


def test_no_hardcoded_up_down_colour():
    bad = []
    for h in re.findall(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b(?![\w-]*[ ,.:>{])", _css()):
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        hue, _, sat = colorsys.rgb_to_hls(r, g, b)
        deg = hue * 360
        if sat > .35 and max(r, g, b) - min(r, g, b) > .15 and (deg < 25 or deg > 335 or 90 < deg < 170):
            bad.append("#" + h)
    assert not bad, bad


def test_no_new_external_assets():
    css = _css()
    assert "url(" not in css and "@import" not in css and "@font-face" not in css
    assert "Geist+Mono" not in _raw("14-style-v3.html")      # 已不使用的字型不再下載


def test_motion_focus_and_touch_rules_kept():
    css = _css()
    assert "@media(prefers-reduced-motion:reduce)" in css
    assert ":focus-visible{outline:2px solid var(--focus)" in css
    assert "outline:none" not in css and "outline:0" not in css
    assert "min-height" not in css                                       # 不覆蓋 44px 觸控規則


def test_numbers_are_tabular_everywhere():
    assert "font-variant-numeric:tabular-nums!important" in _css()
