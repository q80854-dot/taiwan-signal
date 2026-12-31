"""個股筆記與持股成本（12/27）：只存取自己的、兩台裝置不互蓋、讀不到不當成空的、沒有價格不當成 0。"""
import json
import subprocess

import pytest

import app as appmod
import members
import records
from tests._appsrc import app_source, dashboard_part
from tests.test_kline_drawings_1226 import H, two  # noqa: F401


@pytest.fixture(autouse=True)
def _quotes(monkeypatch):
    monkeypatch.setattr(members, "build_rows", lambda items, view="quote": [
        {"code": i["code"], "name": "測試", "price": 110.0, "change": 1.0, "quote_date": "2026-12-24", "live": False, "signal": {"score": 9}}
        for i in items])


def put(cl, code, rev, **kw):
    return cl.put("/api/my/records", json=dict({"code": code, "rev": rev}, **kw), headers=H)


def get(cl):
    return cl.get("/api/my/records").get_json()


def test_isolated_and_quotes_only_for_holdings(two):  # noqa: F811
    (a, ca), (_, cb) = two
    assert get(ca) == {"items": [], "quotes": {}, "quotes_failed": False}
    assert put(ca, "2330", 0, note="第一行\n第二行", q=1000, p=100.5).get_json()["item"] == {
        "note": "第一行\n第二行", "q": 1000, "p": 100.5, "code": "2330", "rev": 1}
    put(ca, "2317", 0, note="只有筆記")
    d = get(ca)
    assert [x["code"] for x in d["items"]] == ["2317", "2330"] and list(d["quotes"]) == ["2330"]
    assert "signal" not in d["quotes"]["2330"]                       # 訊號不從這裡流出去
    assert get(cb)["items"] == []
    put(cb, "2330", 1, note="x", sub=a)
    assert cb.get(f"/api/my/records?sub={a}").get_json()["items"] == [] and get(ca)["items"][1]["note"].startswith("第一行")


def test_login_and_header_required(two):  # noqa: F811
    cl = appmod.app.test_client()
    assert cl.get("/api/my/records").status_code == 401 and put(cl, "2330", 0, note="x").status_code == 401
    assert two[0][1].put("/api/my/records", json={"code": "2330", "rev": 0, "note": "x"}).status_code == 403


def test_conflict_and_clear_keep_version(two):  # noqa: F811
    _, cl = two[0]
    put(cl, "2330", 0, note="A")
    assert put(cl, "2330", 1, note="B").get_json()["item"]["rev"] == 2
    r = put(cl, "2330", 1, note="C")
    assert r.status_code == 409 and r.get_json()["item"] == {"note": "B", "code": "2330", "rev": 2}
    assert put(cl, "2330", 0, note="D").status_code == 409
    assert put(cl, "2330", 2).get_json()["item"] == {"code": "2330", "rev": 3}      # 清空也留版本號
    assert get(cl)["items"] == [{"code": "2330", "rev": 3}]


@pytest.mark.parametrize("bad", [{"q": 1000}, {"p": 10}, {"q": 0, "p": 1}, {"q": 1.5, "p": 1}, {"q": True, "p": 1}, {"q": 1, "p": 0},
                                 {"q": 1, "p": -1}, {"q": 1, "p": "9"}, {"q": 1, "p": 0.00001}, {"note": "字" * 1001}, {"note": 5}])
def test_bad_values_rejected(two, bad):  # noqa: F811
    _, cl = two[0]
    assert put(cl, "2330", 0, **bad).status_code == 400 and get(cl)["items"] == []


def test_limit_counts_only_non_empty(two, monkeypatch):  # noqa: F811
    _, cl = two[0]
    monkeypatch.setattr(records, "MAX_CODES", 1)
    assert put(cl, "2330", 0, note="a").status_code == 200 and put(cl, "2317", 0, note="b").status_code == 400
    assert put(cl, "2330", 1).status_code == 200 and put(cl, "2317", 0, note="b").status_code == 200
    assert put(cl, "2330", 2, note="c").status_code == 400                       # 清空後再填回也算在上限內


def test_failures_are_said_not_hidden(two, monkeypatch):  # noqa: F811
    sub, cl = two[0]
    put(cl, "2330", 0, q=1, p=1)
    monkeypatch.setattr(members, "build_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    d = get(cl)
    assert d["quotes_failed"] is True and d["items"][0]["q"] == 1
    monkeypatch.setattr(records, "load_all", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    assert cl.get("/api/my/records").status_code == 503
    members.delete_member_data(sub)
    with members._store()._conn() as c:
        assert c.execute("SELECT 1 FROM member_records WHERE sub=?", (sub,)).fetchone() is None


def test_no_owner_read_path_and_js_clears_on_account_change():
    assert "member_records" not in app_source() and "import records" not in app_source()
    assert "recClear()" in dashboard_part("37-members-watchlist.js").split("function clearPrivateState(){")[1][:1200]


def test_js_never_treats_missing_price_as_zero():
    src = dashboard_part("46-records.js")
    fn = src[src.index("function recPL("):src.index("const recMd=")]
    js = fn + """const R=(q,p)=>({q,p});console.log(JSON.stringify([recPL(R(1000,100),null),recPL(R(1000,100),0),recPL(R(1000,100),110),
      recSum([{r:R(1000,100),q:{price:110,quote_date:'2026-12-24'}},{r:R(5,9),q:{}}]),recSum([{r:R(5,9),q:{}}])]))"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    a = json.loads(r.stdout)
    assert a[0] is None and a[1] is None and a[2]["mv"] == 110000 and a[2]["pl"] == 10000 and abs(a[2]["pc"] - 10) < 1e-9
    assert (a[3]["n"], a[3]["miss"], a[3]["pl"], a[3]["ds"]) == (1, 1, 10000, ["2026-12-24"])
    assert a[4]["pl"] is None and a[4]["pc"] is None


def test_toast_text_contrasts_with_background_in_both_themes():
    css = dashboard_part("15i-style-compare.html")
    assert ".toast{background:var(--ink);color:var(--s1)}" in css        # 深色模式的 --navy 是淺色，配固定白字會看不到


def test_holdings_mix_matches_hand_calculation():
    """1/1 持股分布：十檔手算；沒有價格的不當成 0、不算進去；一檔不顯示；名稱要跳脫。"""
    src = dashboard_part("46-records.js")
    fn = src[src.index("function recPL("):src.index("const recMd=")] + src[src.index("function recMix("):src.index("/* 自選股頁：我的持股")]
    rows = [("1101", 1000, 50, "水泥工業"), ("1102", 1000, 50, "水泥工業"), ("2330", 100, 1000, "半導體業"), ("2303", 2000, 50, "半導體業"), ("0050", 500, 200, "其他"),
            ("2881", 1000, 100, "金融保險"), ("2882", 2000, 50, "金融保險"), ("9999", 100, 500, None), ("2603", 1000, 350, "航運業"), ("1216", 1000, None, "食品工業")]
    js = fn + "const v3Fmt=(v,d)=>v.toFixed(d),escH=s=>s.replace(/</g,'&lt;');const L=" + json.dumps(
        [{"r": {"code": c, "q": q, "p": 10}, "q": {"price": p, "name": f"<{c}", "sector": s}} for c, q, p, s in rows]) + \
        ";console.log(JSON.stringify([recMix(L),recMix(L.slice(0,1)),recMix([L[0],L[9]]),recMixHtml(L)]))"
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    m, one, half, html = json.loads(r.stdout)
    assert m["n"] == 9 and m["top"]["code"] == "2603" and abs(m["top"]["pc"] - 35) < 1e-9        # 合計 100 萬
    assert {x["k"]: (x["n"], round(x["pc"], 6)) for x in m["rows"]} == {
        "航運業": (1, 35), "半導體業": (2, 20), "金融保險": (2, 20), "水泥工業": (2, 10), "ETF": (1, 10), "沒有分類": (1, 5)}
    assert one is None and half is None and "食品工業" not in html and "&lt;2603" in html and "<2603" not in html and "9 檔" in html
