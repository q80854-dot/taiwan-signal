"""12/28 總經頁「台灣景氣與出口」：直接用財經日曆已存的官方統計；負值往零軸下畫、長度照比例；季資料寫第幾季。"""
import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import calendar_store as cs  # noqa: E402
import macro_official as M  # noqa: E402
from tests.test_macro_ui_1227 import _e, _js  # noqa: E402


@pytest.fixture
def mem(monkeypatch):
    now = time.time()
    m = {"tw_stat": {"at": now, "series": {"tw_gdp": [["2026Q1", 5.0], ["2026Q2", 6.1], ["2026Q3", 7.2]],
                                           "tw_export": [["2026-08", 12.0], ["2026-10", -4.5], ["2026-11", 9.3]], "tw_ip": [["2026-09", 1.0], ["2026-11", 2.0]]}},
         "tw_sched": {"at": now, "rows": [{"k": "tw_export", "d": "2099-01-07", "t": "16:00", "p": "2098-12"},
                                          {"k": "tw_cpi", "d": "2020-01-05", "t": "16:00", "p": "2019-12"}]}}
    monkeypatch.setattr(cs, "_mem", m)
    monkeypatch.setattr(cs, "load", lambda force=False: True)
    return m


def test_entries_come_from_calendar_and_never_fill_gaps(mem):
    s, nxt = M._more()
    assert set(s) == {"tw_gdp", "tw_export", "tw_ip"}                     # 還沒抓到的不放，不補假值
    assert (s["tw_gdp"]["value"], s["tw_gdp"]["prev"], s["tw_gdp"]["prev_period"], s["tw_gdp"]["freq"]) == (7.2, 6.1, "2026Q2", "Q")
    assert s["tw_export"]["prev"] == -4.5 and [p[0] for p in s["tw_export"]["spark"]] == ["2026-08", "2026-10", "2026-11"]
    assert s["tw_ip"]["value"] == 2.0 and s["tw_ip"]["prev"] is None      # 缺上個月就不拿更早的當前期
    assert nxt["tw_export"] == {"d": "2099-01-07", "t": "16:00", "by": False} and "tw_cpi_yoy" not in nxt
    assert M._more_entry("tw_export", True)["points"][-1] == ["2026-11", 9.3]


def test_calendar_failure_does_not_break_macro(monkeypatch):
    monkeypatch.setattr(cs, "load", lambda force=False: (_ for _ in ()).throw(RuntimeError("x")))
    assert M._more() == ({}, {})


def test_negative_bars_hang_below_zero_in_proportion():
    s = _e(digits=1, value=-5.0, prev=10.0, spark=[["2026-09", 20.0], ["2026-10", 10.0], ["2026-11", -5.0]])
    h = _js("macSpark('tw_export',_mac.d.series.tw_export)", {"series": {"tw_export": s}})
    r = [(float(y), float(k)) for y, k in re.findall(r'<rect [^>]*?y="([\d.]+)"[^>]*?height="([\d.]+)"', h)]
    zero = float(re.search(r'd="M0 ([\d.]+) H', h).group(1))
    assert len(r) == 3 and abs(r[0][1] / r[1][1] - 2) < .01 and abs(r[1][1] / r[2][1] - 2) < .01
    assert all(abs(y + k - zero) < .02 for y, k in r[:2]) and abs(r[2][0] - zero) < .02


def test_quarter_and_next_release_wording():
    g = _e(freq="Q", period="2026Q3", value=7.2, prev=6.1, prev_period="2026Q2", spark=[["2026Q2", 6.1], ["2026Q3", 7.2]], next={"d": "2027-01-29", "t": "16:00", "by": False})
    f = _e(unit="億美元", digits=1, period="2026-11", value=6000.1, next={"d": "2027-01-05", "t": None, "by": True})
    a, b, y = _js("[macCard('tw_gdp'),macCard('tw_fxr'),macYa({period:'2026Q3',value:1,freq:'Q',points:[['2025Q3',4],['2026Q3',1]]})]", {"series": {"tw_gdp": g, "tw_fxr": f}})
    assert "第 3 季資料" in a and "較前季 +1.10 百分點" in a and "下次 1/29" in a and "前公布" in b and y == ["2025Q3", 4]
    h = _js("macCards()", {"series": {"tw_gdp": g}})
    assert "台灣景氣與出口" in h and "利率、通膨與就業" not in h and h.count("尚未取得") == 1       # 整段都沒資料就不放空標題
