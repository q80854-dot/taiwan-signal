"""關注理由（12/29）：記下當天日期與官方收盤，之後對照；有除權息或缺日不算漲跌幅；內容只有本人讀得到。"""
import pytest

import members
import official_bars as ob
import realtime
import reasons
from tests.test_kline_drawings_1226 import H, two  # noqa: F401
from datetime import datetime, timezone, timedelta

URL = "/api/my/records"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(members, "build_rows", lambda items, view="quote": [
        {"code": i["code"], "name": "測試", "price": 999.0, "change": 1.0, "quote_date": "2026-12-24", "live": False} for i in items])
    monkeypatch.setattr(realtime, "now_tpe", lambda: datetime(2026, 12, 29, 0, 30, tzinfo=timezone(timedelta(hours=8))))
    reasons._cache.clear()
    yield
    reasons._cache.clear()


def bars(monkeypatch, d, market="TSE"):
    """d：{日期: (收盤, 參考價)}"""
    B = {k: ob.Bar(c, c, c, c, 1000, r) for k, (c, r) in d.items()}
    def load(codes, since):
        got = {k: v for k, v in B.items() if k >= since}
        return {m: ({c: got for c in codes[m]} if m == market and got else {}) for m in codes}, {m: set(got) if m == market else set() for m in codes}
    monkeypatch.setattr(ob, "load", load)


def put(cl, rev, code="2330", **kw):
    return cl.put(URL, json=dict({"code": code, "rev": rev}, **kw), headers=H)


def test_records_taipei_date_and_official_close_then_compares(two, monkeypatch):  # noqa: F811
    (_, ca), (_, cb) = two
    bars(monkeypatch, {"2026-12-25": (98.0, 97.0), "2026-12-28": (100.0, 98.0)})
    r = put(ca, 0, why_add="月營收連三個月\n年增").get_json()["item"]
    assert r["why"] == [{"d": "2026-12-29", "t": "月營收連三個月 年增", "px": 100.0, "pd": "2026-12-28"}]      # 不是 999（即時價），不是 UTC 日期
    d = ca.get(URL).get_json()
    assert d["since"] == {"2330": [None]}                             # 還沒有新的收盤
    reasons._cache.clear()
    bars(monkeypatch, {"2026-12-28": (100.0, 98.0), "2026-12-29": (105.0, 100.0)})
    assert ca.get(URL).get_json()["since"]["2330"] == [{"px": 105.0, "d": "2026-12-29", "pct": 5.0}]
    x = cb.get(URL).get_json()
    assert x["items"] == [] and "since" not in x


@pytest.mark.parametrize("ref", [97.0, ob.REF_X, None])
def test_adjustment_or_gap_gives_no_percentage(ref, monkeypatch):
    bars(monkeypatch, {"2026-12-28": (100.0, 98.0), "2026-12-29": (95.0, ref)})
    assert reasons.since([{"code": "2330", "why": [{"d": "2026-12-28", "t": "a", "px": 100.0, "pd": "2026-12-28"}]}]) == {
        "2330": [{"px": 95.0, "d": "2026-12-29", "pct": None}]}


def test_start_day_must_match_exactly(monkeypatch):
    bars(monkeypatch, {"2026-12-29": (95.0, 95.0), "2026-12-30": (96.0, 95.0)})
    w = {"d": "2026-12-28", "t": "a", "px": 100.0, "pd": "2026-12-28"}
    assert reasons.since([{"code": "2330", "why": [w, dict(w, px=None, pd=None)]}]) == {"2330": [None, None]}


def test_old_page_without_reason_fields_does_not_erase_them(two, monkeypatch):  # noqa: F811
    _, cl = two[0]
    bars(monkeypatch, {"2026-12-28": (100.0, 98.0)})
    put(cl, 0, why_add="甲")
    r = put(cl, 1, note="舊頁面只送筆記").get_json()["item"]
    assert r["why"][0]["t"] == "甲" and r["note"] == "舊頁面只送筆記"
    assert [w["t"] for w in put(cl, 2, why_add="乙", note="x").get_json()["item"]["why"]] == ["乙", "甲"]
    assert [w["t"] for w in put(cl, 3, why_del=[1]).get_json()["item"]["why"]] == ["乙"]
    assert put(cl, 3, why_del=[0]).status_code == 409                 # 版本舊了：回衝突，不刪別台寫的
    assert put(cl, 4, clear=True).get_json()["item"] == {"code": "2330", "rev": 5}


@pytest.mark.parametrize("bad", [{"why_add": 5}, {"why_add": "字" * 201}, {"why_del": [0]}, {"why_del": "0"}, {"why_del": [True]}])
def test_bad_input_rejected(two, monkeypatch, bad):  # noqa: F811
    _, cl = two[0]
    bars(monkeypatch, {})
    assert put(cl, 0, **bad).status_code == 400 and cl.get(URL).get_json()["items"] == []


def test_limit_and_missing_price_kept_empty(two, monkeypatch):  # noqa: F811
    _, cl = two[0]
    monkeypatch.setattr(ob, "load", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    r = put(cl, 0, why_add="1").get_json()["item"]
    assert r["why"][0]["px"] is None and r["why"][0]["pd"] is None    # 讀不到就留空，不用別的價格代替
    for i in range(1, reasons.MAX_WHY):
        assert put(cl, i, why_add=str(i + 1)).status_code == 200
    assert put(cl, reasons.MAX_WHY, why_add="多一則").status_code == 400


def test_export_has_own_text_but_no_price(two, monkeypatch):  # noqa: F811
    _, cl = two[0]
    bars(monkeypatch, {"2026-12-28": (123.45, 98.0)})
    put(cl, 0, why_add="想看毛利率")
    t = cl.get("/api/my/export").get_data(as_text=True)
    assert "關注理由" in t and "想看毛利率" in t and "2026-12-29" in t and "123.45" not in t
