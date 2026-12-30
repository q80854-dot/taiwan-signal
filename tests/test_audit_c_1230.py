"""會員端數字稽核 C（12/30）：平盤家數、60 日算法、剛好等於均線、缺整月的指數、不列入檔數、轉載法人日。全部離線。"""
import re

import pytest

import market_history as mh
import official_bars as ob
import price_ranks as pr
import ui_data
from state_store import store
from tests._appsrc import dashboard_part
from tests.test_kline_drawings_1226 import _node
from tests.test_price_ranks_1228 import _put
from tests.test_ui_data_1228 import DS, _get, env, member, owner  # noqa: F401


def test_sector_flat_and_sixty_days(member, monkeypatch):  # noqa: F811
    d = DS[-1]
    row = lambda c, p: {"code": c, "name": f"測試{c}", "market": "TSE", "sector": "半導體業", "quote_date": d, "change_pct": p, "trade_value": 1e9, "close": 100.0}
    rows = [row("9001", 1.0), row("9002", -1.0), row("9003", 0.0), row("9004", None), row("9005", None)]
    ds = DS[-61:]
    store.set_meta("tse_sector_index", {"d": ds, "t": [1.0] * 61, "s": {"半導體類指數": [100.0] + [110.0] * 59 + [121.0]},
                                        "last": {"date": d, "taiex": [1.0, 0.5], "items": {"半導體類指數": [121.0, 1.0]}}})
    x = ui_data._sectors(rows, list(DS))["items"][0]
    assert (x["n"], x["up"], x["flat"], x["down"]) == (5, 1, 1, 1)             # 2 檔沒有漲跌幅，不算平盤
    assert x["pct60"] == 21.0 and len(x["closes"]) == 60                       # 往前第 60 個交易日是 100，不是 110
    import sector_index
    monkeypatch.setattr(mh, "prev_days", lambda day, n: [d for d in reversed(DS) if d < day][:n])
    assert sector_index.spans({"d": ds, "t": [1.0] * 61, "s": {"半導體類指數": [100.0] + [110.0] * 59 + [121.0]},
                               "last": {"date": d, "taiex": [1.0, 0.5], "items": {"半導體類指數": [121.0, 1.0]}}})["60"]["items"]["半導體類指數"] == 21.0


@pytest.fixture()
def flat(env, monkeypatch):  # noqa: F811
    ob._ensure()
    with store._conn() as c:
        c.execute("DELETE FROM official_daily_bars")
        c.execute("DELETE FROM meta WHERE key=?", (pr.META,))
    pr._reset_for_test()
    monkeypatch.setattr(mh, "prev_days", lambda day, n: [d for d in reversed(DS) if d < day][:n])

    def put(px):
        for i, d in enumerate(DS[-len(px):]):
            p = px[i]
            _put("TSE", d, {"9001": (p, p, p, p, px[i - 1] if i else p, 1000)})
    return put


def test_close_equal_to_average_is_not_a_cross(flat):
    # 兩兩抵銷，平均剛好 50.00：前一天在均線上方，今天收在均線上
    px = [5000] * 58 + [5000, 4900, 5100, 5000]
    flat(px)
    day = DS[-1]
    assert sum(px[-20:]) == 5000 * 20 and px[-2] * 20 > sum(px[-21:-1])
    assert "ma" not in pr.watch({"TSE": ["9001"], "OTC": []}, day).get("9001", {})


@pytest.mark.parametrize("last,want", [(4900, -1), (5100, None)])
def test_after_equal_day_compare_with_last_clear_side(flat, last, want):
    px = [5000] * 57 + [5000, 4900, 5100, 5000, last]                          # 上方 → 相等 → 今天
    flat(px)
    ma = {k: w for k, w, _ in pr.watch({"TSE": ["9001"], "OTC": []}, DS[-1]).get("9001", {}).get("ma", [])}
    assert ma.get(20) == want


def test_excluded_count_only_ranked_market(monkeypatch):
    r = lambda c, v: [c, f"測試{c}", "測試類", 10.0, 1.0, 900, v, None, None, None, None]
    M = {"TSE": {"date": "2026-12-24", "run": 200, "rows": [r("9001", 3.0), r("9002", "adj")]},
         "OTC": {"date": "2026-12-23", "run": 200, "rows": [r("9003", "adj"), r("9004", "adj"), r("9005", "adj")]}}
    monkeypatch.setattr(pr, "_get", lambda: {"markets": M})
    j = pr.ranking("r5_up")
    assert j["dates_mismatch"] and j["adjusted"] == 1 and j["total"] == 1
    M["OTC"]["date"] = "2026-12-24"
    assert pr.ranking("r5_up")["adjusted"] == 4


def test_turnover_colour_skips_missing_month():
    src = dashboard_part("34f-market-pages.js")
    fn = src[src.index("function mpTurn("):src.index("/* 指到哪一天")]
    js = ("const v5Num=v=>v==null||isNaN(v)?null:+v,v5F=String,ovSd=String,ovIso=String;var _x6={};" + fn
          + "const D=[{d:'2026-12-01',value:1e11},{d:'2026-12-02',value:1e11}],H=[{d:'2026-10-30',c:20000},{d:'2026-12-01',c:22000},{d:'2026-12-02',c:22100}];"
            "mpTurn(D,H,['2026-11']);const a=_x6.tnD.map(x=>x[2]??null);mpTurn(D,H,[]);console.log(JSON.stringify([a,_x6.tnD.map(x=>x[2]??null)]));")
    assert _node(js) == [[None, 100], [2000, 100]]
    assert "mpTurn(tdays,H,(hist||{}).missing_months)" in dashboard_part("34-radar-market.js")


def test_two_equal_days_then_break_sixty_day_average(flat):
    px = [5000] * 62 + [5000] * 6 + [4900, 5100] + [5000, 5000, 4900]           # 上方 → 連兩天相等 → 跌破
    flat(px)
    ma = {k: w for k, w, _ in pr.watch({"TSE": ["9001"], "OTC": []}, DS[-1]).get("9001", {}).get("ma", [])}
    assert ma == {20: -1, 60: -1}


def _flow(monkeypatch, client, q="", ft=None):
    import app as A
    import data_fetcher as df
    monkeypatch.setattr(df, "fetch_foreign_total_flow_web", lambda *a, **k: dict(ft or {}))
    A._INST_FLOW_CACHE.update(t=0, v=None)
    try:
        return client.get("/api/market/inst-flow" + q)
    finally:
        A._INST_FLOW_CACHE.update(t=0, v=None)


@pytest.mark.parametrize("who", ["member", "owner"])
def test_relay_day_hidden_from_member(who, request, monkeypatch):
    c = request.getfixturevalue(who)["c"]
    days = [{"date": d, "foreign": 10, "trust": 1, "dealer": 1, "total": 12, "n": 1000} for d in reversed(DS[-6:])]
    monkeypatch.setattr(store, "get_market_inst_flow", lambda limit=60: [dict(d) for d in days])
    request.addfinalizer(lambda: [store.delete_meta(k) for k in (f"inst_source:{DS[-1]}", "inst_partial")])     # 不留給後面的測試
    store.set_meta(f"inst_source:{DS[-1]}", {"source": "finmind"})
    store.set_meta("inst_partial", {DS[-2]: 5})
    ft = {"date": DS[-1], "net_buy_twd": 1e9, "amounts": {"foreign": 1e9}, "source": "finmind"}
    j = _flow(monkeypatch, c, ft=ft).get_json()
    assert j["days"][1]["partial"] is True and j["days"][1]["foreign"] is None and j["headline"]["foreign"]["sum5"] is None
    assert (j["foreign_amount"] is None) == (who == "member")
    store.set_meta("inst_partial", {})
    j = _flow(monkeypatch, c, "?again=2").get_json()
    assert j["days"][0]["relay"] is True and "relay" not in j["days"][1]
    if who == "member":
        assert j["days"][0]["foreign"] is None and j["headline"]["foreign"] == {"d1": None, "sum5": None, "sum20": None}
        real = store.read_metas
        monkeypatch.setattr(store, "read_metas", lambda ks, *a, **k: ("error", {}) if any("inst_source" in x for x in ks) else real(ks, *a, **k))
        r = _flow(monkeypatch, c, "?again=1")                                  # 換網址，不吃保護層的 20 秒快取
        assert r.status_code == 503 and "days" not in r.get_json()             # 來源不明不當成官方資料
    else:
        assert j["days"][0]["foreign"] == 10 and j["headline"]["foreign"]["sum5"] == 50
