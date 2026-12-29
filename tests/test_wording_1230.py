"""12/30 站主：名詞要專業。畫面文字不再出現口語、比喻的說法（更新紀錄是歷史，不檢查）。"""
import re
from pathlib import Path

GONE = ("帶盤", "停損解剖", "逐筆解剖", "市場體質", "財務體質", "六面向體質", "被洗出去", "讀不到", "畫不出來", "白抓",
        "贏過大盤", "輸給大盤", "怎麼算的", "委買委賣力道", "資金明顯進駐", "被盯著", "怎麼運作")


def _shown(path):
    t = path.read_text(encoding="utf-8")
    t = re.sub(r"/\*.*?\*/|<!--.*?-->", "", t, flags=re.S)
    return re.sub(r"(?m)(^|[;{}\s])//[^\n]*", r"\1", t)


def test_screens_use_standard_terms():
    bad = [(f.name, w) for f in sorted(Path("templates/dashboard").glob("*"))
           if f.suffix in (".js", ".html") and not re.match(r"20[bcd]-", f.name) for w in GONE if w in _shown(f)]
    assert bad == []


def test_no_arrow_after_link_text():
    """連結文字後面不加「→」。"""
    bad = [f.name for f in sorted(Path("templates/dashboard").glob("[34]*.js")) if re.search(r"[\u4e00-\u9fff] →</(?:button|a|span)>", _shown(f))]
    assert bad == []


def test_no_template_style_decoration():
    """12/30 站主：符號、樣式不要像範本。項目之間用留白或逗號，不用「·」「・」；圖示用自己的 SVG；不用膠囊形外框與全大寫標籤。"""
    pat = re.compile(r" · |[◆✓✕・]|border-radius:\s*9{2,3}px|text-transform:\s*uppercase")
    bad = [(f.name, m.group(0)) for f in sorted(Path("templates/dashboard").glob("*"))
           if f.suffix in (".js", ".html") and not re.match(r"20[bcd]-", f.name) for m in pat.finditer(_shown(f))]
    assert bad == []


def test_page_header_numbers_share_one_layout():
    """各頁頁首的數字用同一個排版（hdK）：日期一欄、每個數字一欄。"""
    n = sum(_shown(f).count("hdK(") for f in Path("templates/dashboard").glob("[34]*.js"))
    assert n >= 20
    css = Path("templates/dashboard/16e-style-market.html").read_text(encoding="utf-8")
    assert ".hk i{" in css and ".tsi{" in css      # 圖示一定要有尺寸，否則會撐大版面
