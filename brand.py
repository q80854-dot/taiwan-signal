"""站台標誌（2026-12-28 站主選定）：中文引號「」圈住一段波，意思是在很多資料裡圈出真正重要的那一段。
favicon、手機主畫面圖示與頁面上的標誌都從這裡取同一組形狀；小尺寸（24px 以下）用加粗版。"""
from urllib.parse import quote

NAVY, YELLOW, WHITE = "#12313D", "#F4CE5A", "#F4F8F9"
# (viewBox, 引號路徑, 引號粗細, 波段路徑, 波段粗細)
MARK = ("6 6 52 52", "M9 28V9H22M55 36V55H42", 6, "M6 52.5H9C38.12 52.5 25.88 11.5 55 11.5H58", 11)
MARK_SMALL = ("3 3 58 58", "M7 24V7H21M57 40V57H43", 8, "M3 54H7C36 54 28 10 57 10H61", 14)


def icon_svg(small: bool = True, radius: int = 14) -> str:
    """深色方塊底的圖示（64×64 座標）。small＝分頁用的加粗版；手機主畫面用一般版並留較多邊。"""
    _, q, qw, w, ww = MARK_SMALL if small else MARK
    k, off = (0.80, 6.4) if small else (0.62, 12.16)
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' rx='{radius}' fill='{NAVY}'/>"
            f"<g transform='translate({off} {off}) scale({k})' fill='none'>"
            f"<path d='{q}' stroke='{WHITE}' stroke-width='{qw}'/><path d='{w}' stroke='{YELLOW}' stroke-width='{ww}'/></g></svg>")


def icon_data_uri(**kw) -> str:
    return "data:image/svg+xml," + quote(icon_svg(**kw), safe=" ='/:,-.()")
