"""美國主要經濟指標的官方年度公布日程（2026-12-30 起，FRED 沒有回應時的日期備援）。

來源：美國白宮管理預算局（OMB）「Schedule of Release Dates for Principal Federal Economic Indicators for 2027」
https://www.whitehouse.gov/wp-content/uploads/2026/10/FY2027-PFEI.pdf （2026-12-30 逐列抄錄並用程式核對）
每年秋天公布下一年度，屆時補上新的一年；沒有列到的年度就不列日期，不推算。
初領失業金、JOLTS、ADP 不在這份日程裡，只能沿用上次向 FRED 取得的日期。
政府停擺等臨時改期不會反映在年度日程：FRED 或各機關日程抓得到時，一律以那邊為準。
"""
from typing import Dict, List, Tuple

NAME = "美國白宮管理預算局 2027 年主要經濟指標公布日程"
URL = "https://www.whitehouse.gov/wp-content/uploads/2026/10/FY2027-PFEI.pdf"
YEAR = 2027

# 每列是 1～12 月的公布日（美東日期）
_DAYS: Dict[str, Tuple[int, ...]] = {
    "jobs": (8, 5, 5, 2, 7, 4, 2, 6, 3, 8, 5, 3),                      # The Employment Situation
    "ppi": (14, 12, 12, 14, 13, 11, 15, 10, 10, 15, 12, 15),           # Producer Price Indexes
    "cpi": (13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10),           # Consumer Price Index
    "g17": (15, 17, 15, 15, 17, 16, 16, 17, 16, 18, 17, 16),           # Industrial Production and Capacity Utilization
    "pio": (28, 25, 31, 29, 27, 25, 29, 25, 30, 28, 24, 22),           # Personal Income and Outlays
    "gdp": (28, 25, 31, 29, 27, 25, 29, 25, 30, 28, 24, 22),           # Gross Domestic Product
    "trade": (7, 4, 9, 6, 5, 9, 7, 5, 8, 6, 4, 7),                     # U.S. International Trade in Goods and Services
    "retail": (15, 17, 16, 16, 14, 16, 16, 16, 16, 15, 16, 15),        # Advance Monthly Sales for Retail and Food Services
    "resconst": (20, 18, 17, 20, 18, 17, 20, 17, 21, 19, 17, 16),      # New Residential Construction
    "ressales": (27, 24, 23, 23, 25, 24, 26, 24, 24, 26, 24, 22),      # New Residential Sales
}
# econ_calendar 的事件名 → 哪一份發布
ECON = {"非農就業人數（NFP）": "jobs", "失業率": "jobs", "消費者物價指數（CPI）": "cpi", "生產者物價指數（PPI）": "ppi",
        "PCE 物價指數（Fed 最看重）": "pio", "GDP 國內生產毛額": "gdp", "零售銷售": "retail", "新屋開工": "resconst", "營建許可": "resconst",
        "新屋銷售": "ressales", "貿易收支": "trade", "工業生產": "g17"}
# 日曆頁的指標 → （哪一份發布, 美東時刻）；商務部的已有各機關自己的日程（us_sched），這裡只列勞工部與聯準會
CALENDAR = {**{k: ("jobs", "08:30") for k in ("us_nfp", "us_unemp", "us_ahe")}, **{k: ("cpi", "08:30") for k in ("us_cpi", "us_core_cpi")},
            "us_ppi": ("ppi", "08:30"), "us_ip": ("g17", "09:15")}


def dates(release: str) -> List[str]:
    return [f"{YEAR}-{m:02d}-{d:02d}" for m, d in enumerate(_DAYS[release], 1)]
