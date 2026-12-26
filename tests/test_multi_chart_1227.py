"""12/27 同畫面多圖：同一天對到正確的那一根、一檔看三個週期、不另外發請求。"""
import json
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

SRC = dashboard_part("36b-multi-chart.js")


def _node(expr):
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node")
    out = subprocess.run([node, "-e", SRC + f"\nconsole.log(JSON.stringify({expr}))"], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[:500]
    return json.loads(out.stdout)


def test_date_maps_to_the_bar_that_contains_it():
    w = "[{d:'2026-12-04',p0:'2026-11-27'},{d:'2026-12-11',p0:'2026-12-04'},{d:'2026-12-18',p0:'2026-12-11'}]"
    f = lambda d: _node(f"mcAt({w},'{d}')")
    assert f("2026-12-11") == 1 and f("2026-12-09") == 1 and f("2026-11-30") == 0
    assert f("2026-11-20") == -1 and f("2026-12-21") == -1      # 範圍外不硬套最近的一根
    assert _node("mcAt([],'2026-12-01')") == -1


def test_one_stock_shows_three_periods():
    assert _node("mcCells(['2330']).map(x=>x.p)") == ["d", "w", "m"]
    assert _node("mcCells(['2330','2317']).map(x=>[x.c,x.p])") == [["2330", "d"], ["2317", "d"]]


def test_no_extra_requests():
    assert "fetch(" not in SRC and "rsJson" not in SRC
