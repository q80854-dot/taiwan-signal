"""2026-10-16 法人資金流向板塊圖：/api/market/inst-flow-sectors 依產業板塊加總
三大法人（T86）淨買賣超。以假資料驗證板塊加總、自營商＝合計−外資−投信、
分類不明或樣本太少不納入。"""
import pytest

import app as app_module


@pytest.fixture()
def client():
    return app_module.app.test_client()


def test_inst_flow_sectors_aggregates_by_sector(client, monkeypatch):
    import state_store
    import stock_universe as su

    dates = ["2026-10-15", "2026-10-14"]
    rows = [      # 資料庫已依代號加總：f 外資、t 投信、d 自營商、a 合計
        {"code": "2330", "f": 1000, "t": 100, "d": 100, "a": 1200, "n": 2},
        {"code": "2454", "f": 500, "t": 50, "d": 50, "a": 600, "n": 2},
        {"code": "2379", "f": -200, "t": 10, "d": 40, "a": -150, "n": 1},
        {"code": "2603", "f": 9999, "t": 0, "d": 0, "a": 9999, "n": 2},      # 航運業只有 1 檔（< 3，應被濾除）
        {"code": "0050", "f": 8888, "t": 0, "d": 0, "a": 8888, "n": 2},      # ETF 不算產業
    ]
    sect = {"2330": "半導體業", "2454": "半導體業", "2379": "半導體業", "2603": "航運業"}

    monkeypatch.setattr(state_store.store, "get_inst_dates", lambda limit=60: dates)
    monkeypatch.setattr(state_store.store, "get_inst_sums", lambda days: rows)
    monkeypatch.setattr(su, "build_full_universe",
                        lambda force_refresh=False: [{"code": c, "sector": s} for c, s in sect.items()]
                        + [{"code": "0050", "sector": "ETF", "is_etf": True}])
    app_module._INST_SECTOR_CACHE["m"].clear()

    d = client.get("/api/market/inst-flow-sectors?days=5").get_json()
    assert d["unit"] == "張" and d["latest_date"] == "2026-10-15"
    secs = {s["sector"]: s for s in d["sectors"]}
    assert "航運業" not in secs, "樣本不足的板塊應被濾除"
    semi = secs["半導體業"]
    assert semi["foreign"] == 1300 and semi["trust"] == 160    # 1000+500-200, 100+50+10
    assert semi["total"] == 1650
    assert semi["dealer"] == semi["total"] - semi["foreign"] - semi["trust"]
    assert semi["n"] == 3


def test_inst_flow_sectors_empty_when_no_data(client, monkeypatch):
    import state_store
    monkeypatch.setattr(state_store.store, "get_inst_dates", lambda limit=60: [])
    app_module._INST_SECTOR_CACHE["m"].clear()
    d = client.get("/api/market/inst-flow-sectors").get_json()
    assert d["sectors"] == [] and d["latest_date"] is None


def test_markets_and_days_are_kept_apart(client, monkeypatch):
    """上市、上櫃各讀各的存檔；1、5、20 日分開快取；不認得的天數用 5 日。"""
    import market_history as mh
    import state_store
    import stock_universe as su
    app_module._INST_SECTOR_CACHE["m"].clear()
    asked = []
    one = lambda v: [{"code": c, "f": v, "t": -v, "d": 0, "a": 0, "n": 1} for c in ("1", "2", "3")]
    monkeypatch.setattr(state_store.store, "get_inst_dates", lambda limit=60: asked.append(("TSE", limit)) or ["2026-12-28"])
    monkeypatch.setattr(state_store.store, "get_inst_sums", lambda days: one(10))
    monkeypatch.setattr(mh, "otc_inst_dates", lambda limit: asked.append(("OTC", limit)) or ["2026-12-28"])
    monkeypatch.setattr(mh, "otc_inst_sums", lambda days: one(7))
    monkeypatch.setattr(su, "build_full_universe", lambda force_refresh=False: [{"code": c, "sector": "甲業"} for c in ("1", "2", "3")])
    get = lambda q: client.get("/api/market/inst-flow-sectors" + q).get_json()
    a, b, c = get("?days=1"), get("?days=20&market=OTC"), get("?days=7")
    assert a["market"] == "TSE" and a["sectors"][0]["foreign"] == 30 and a["sectors"][0]["trust"] == -30
    assert b["market"] == "OTC" and b["sectors"][0]["foreign"] == 21 and "櫃買中心" in b["source"] and b["days"] == 20
    assert c["days"] == 5 and asked == [("TSE", 1), ("OTC", 20), ("TSE", 5)]
    assert set(app_module._INST_SECTOR_CACHE["m"]) == {("TSE", 1, True), ("OTC", 20, True), ("TSE", 5, True)}      # 第三格：站主或會員各存一份
    app_module._INST_SECTOR_CACHE["m"].clear()
