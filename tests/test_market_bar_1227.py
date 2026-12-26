"""12/27 頂部市場列：數字、日期、會員與站主範圍。"""
import json
import subprocess

from _appsrc import dashboard_part


def _run(mo, expr="mkbItems(%s)"):
    core = dashboard_part("41-overview.js")
    pre = "\n".join(l for l in core.splitlines() if l.startswith(("const v3Fmt=", "const v3Cls=", "const v3Arr=")))
    js = ("const window={addEventListener(){}};\n" + pre + "\n" + dashboard_part("45-market-bar.js")
          + "\nconst escH=s=>String(s);console.log(JSON.stringify(" + expr % json.dumps(mo) + "))")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    j = json.loads(r.stdout)
    return j if isinstance(j, str) else {x["k"]: x for x in j}


def test_values_dates_and_links():
    d = _run({"index": {"twii": {"price": 38040.02, "chg": 2.06, "date": "2026-12-24"},
                        "tpex": {"price": 290.22, "chg": -0.5, "date": "2026-12-23"}},
              "foreign": {"net_buy_twd": -12.34e9, "date": "20261224"}})
    assert list(d) == ["twii", "tpex", "foreign"]                 # 會員：後端沒給的項目不出現
    assert (d["twii"]["v"], d["twii"]["c"], d["twii"]["d"]) == ("38,040.02", "▲ 2.06%", "12/24")
    assert (d["tpex"]["c"], d["tpex"]["d"]) == ("▼ 0.50%", "12/23")   # 各標各的日期
    assert (d["foreign"]["v"], d["foreign"]["d"]) == ("賣超 123.4 億", "12/24")


def test_missing_is_dash_never_zero():
    d = _run({"index": {"twii": {"price": None, "chg": None, "source": "error"}}, "foreign": {}})
    assert d["twii"]["v"] == d["tpex"]["v"] == d["foreign"]["v"] == "—"
    assert not any(x["c"] or x["d"] for x in d.values())
    d = _run({"index": {"twii": {"price": 100.0, "chg": None}}})
    assert (d["twii"]["c"], d["twii"]["d"]) == ("", "日期不明")     # 沒有日期要說，不能看起來像今天


def test_owner_items_use_taipei_date():
    d = _run({"index": {"twii": {"price": 1.0, "date": "2026-12-24"},
                        "vix": {"price": 14.82, "chg": 1.0, "asof": "2026-12-24T20:15:00+00:00"}}})
    assert d["vix"]["d"] == "12/25"


def test_only_different_dates_are_repeated():
    h = _run({"index": {"twii": {"price": 1.0, "date": "2026-12-24"}, "tpex": {"price": 2.0, "date": "2026-12-23"}},
              "foreign": {"net_buy_twd": 1e9, "date": "20261224"}}, "mkbHtml(mkbItems(%s))")
    assert h.count("12/24") == 1 and h.count("12/23") == 1
    h = _run({"index": {"twii": {"price": 1.0, "date": "2026-12-24"}, "tpex": {"price": 2.0}}}, "mkbHtml(mkbItems(%s))")
    assert "日期不明" in h


def test_wiring():
    assert 'id="mkb"' in dashboard_part("17-body-pages.html")
    assert "mkbDraw(d)" in dashboard_part("40-diagnostics.js")
    clear = dashboard_part("37-members-watchlist.js").split("function clearPrivateState(){")[1][:1200]
    assert "mkbDraw(null)" in clear                                 # 換帳號時清掉站主才有的指數
    assert "fetch(" not in dashboard_part("45-market-bar.js")        # 不另外抓資料
