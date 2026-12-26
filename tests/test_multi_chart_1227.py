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
    w = "[{d:'2026-12-04'},{d:'2026-12-11'},{d:'2026-12-24'}]"                    # 12/14 那一週整週停牌；12/25 休市
    f = lambda d, p="w", b=w: _node(f"mcAt({b},'{d}','{p}')")
    assert f("2026-12-11") == 1 and f("2026-12-09") == 1 and f("2026-11-30") == 0 and f("2026-12-25") == 2
    assert f("2026-11-20") == -1 and f("2026-12-16") == -1 and f("2026-12-28") == -1      # 那一週沒有交易就是沒有
    m = "[{d:'2026-10-30'},{d:'2026-12-24'}]"
    assert f("2026-12-01", "m", m) == 1 and f("2026-11-16", "m", m) == -1
    d = "[{d:'2026-12-14'},{d:'2026-12-16'}]"                                      # 12/15 停牌：不顯示 12/16 的價格
    assert f("2026-12-15", "d", d) == -1 and f("2026-12-16", "d", d) == 1 and f("2026-12-11", "d", d) == -1
    assert _node("mcAt([],'2026-12-01','d')") == -1


def test_one_stock_shows_three_periods():
    assert _node("mcCells(['2330']).map(x=>x.p)") == ["d", "w", "m"]
    assert _node("mcCells(['2330','2317']).map(x=>[x.c,x.p])") == [["2330", "d"], ["2317", "d"]]


def test_no_extra_requests():
    assert "fetch(" not in SRC and "rsJson" not in SRC
