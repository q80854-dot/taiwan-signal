"""下單台的歷史委託、每月損益與日 K（12/31）：只讀、照存檔原樣。"""
import pytest

import order_desk as od
from tests.test_order_desk_1231 import _buy, _ok, _ready, desk, env  # noqa: F401


def test_months_add_up_and_newest_first():
    e = [{"day": "2026-11-03", "pnl": 1500}, {"day": "2026-11-20", "pnl": -500}, {"day": "2026-12-01", "pnl": -2000}]
    m = od._months(e)
    assert [x["m"] for x in m] == ["2026-12", "2026-11"]
    assert (m[1]["n"], m[1]["win"], m[1]["pnl"], m[1]["cum"]) == (2, 1, 10.0, 10.0)
    assert (m[0]["pnl"], m[0]["cum"]) == (-20.0, -10.0) and od._months([]) == []


def test_past_lists_a_whole_month(desk):      # noqa: F811
    _ready()
    o = _buy()
    _ok(o)
    v = od.view()
    assert v["order_months"] == [o["tday"][:7]]
    p = od.past(o["tday"][:7])
    assert [r["code"] for r in p["rows"]] == [o["code"]] and p["rows"][0]["filled"] == 100 and not p["more"] and not p["rows"][0]["other"]
    assert od.past("2020-01")["rows"] == []


@pytest.mark.parametrize("bad", ["", "2026", "2026-13", "2026-1", "2026-12' OR '1'='1", None])
def test_past_rejects_other_text(desk, bad):      # noqa: F811
    with pytest.raises(od.Stop):
        od.past(bad)


def test_bars_are_stored_rows_without_filling_gaps(desk):      # noqa: F811
    rows = [("1001.TW", "2026-12-28", 50, 52, 49, 51, 1000, 1), ("1001.TW", "2026-12-30", 51, 53, 50, 52, 2000, 0), ("1001.TW", "2026-12-29", None, 53, 50, 52, 5, 1)]
    with od._conn() as c:
        c.execute("DELETE FROM ohlcv_bars WHERE ticker IN ('1001.TW','1001.TWO')")
        for t, d, o, h, lo, cl, v, f in rows:
            c.execute("INSERT INTO ohlcv_bars(ticker, tf_key, bar_date, open, high, low, close, volume, is_final) VALUES(?,?,?,?,?,?,?,?,?)", (t, "daily", d, o, h, lo, cl, v, f))
    r = od.bars("1001")
    assert r["bars"] == [["2026-12-28", 50, 52, 49, 51, 1000], ["2026-12-30", 51, 53, 50, 52, 2000]] and r["open"]
    with od._conn() as c:
        c.execute("DELETE FROM ohlcv_bars WHERE ticker='1001.TW'")
    assert od.bars("1001")["bars"] == []
    with pytest.raises(od.Stop):
        od.bars("../x")
