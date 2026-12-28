"""12/28 交易限制清單：處置期間取較晚結束的那段、讀不到不等於沒有、權證另計、會員可讀、不影響掃描排除名單。"""
from datetime import datetime

import pytest

import market_extras as mx
import trade_limits as tl

NOW = datetime(2026, 12, 28, 12, 0)
P = lambda code, name, per, det="": {"Date": "1151223", "SecuritiesCompanyCode": code, "CompanyName": name, "DispositionPeriod": per,
                                     "DispositionReasons": "連續3個營業日", "DisposalCondition": det}
SRC = {
    "announcement/punish": [
        {"Date": "1151224", "Code": "9901", "Name": "測試股A", "ReasonsOfDisposition": "連續三次", "DispositionPeriod": "115/12/28～115/12/31",
         "DispositionMeasures": "第一次處置", "Detail": "３處置措施：\nａ以人工管制之撮合終端機執行撮合作業（約每二分鐘撮合一次）。"},
        {"Date": "1151224", "Code": "059999", "Name": "測試購01", "DispositionPeriod": "115/12/28～115/12/31", "Detail": ""},
        {"Date": "1151210", "Code": "9902", "Name": "測試股B", "DispositionPeriod": "115/12/11～115/12/24", "Detail": ""},
        {"Date": "1151228", "Code": "9903", "Name": "測試股C", "DispositionPeriod": "115/12/29～116/01/05", "Detail": "約每二十五分鐘撮合一次"}],
    "tpex_disposal_information": [P("9911", "測試櫃A", "1151223~1151230", "約每25分鐘撮合一次"), P("9911", "測試櫃A", "1151218~1151224")],
    "tpex_trading_warning_information": [{"Date": "1151224", "SecuritiesCompanyCode": "9912", "CompanyName": "測試櫃B", "TradingInformation": "原因" * 70}],
    "exchangeReport/TWT85U": [{"Code": "9904", "Name": "測試股D", "PeriodicCallAuctionTrading": "  "}],
    "tpex_cmode": [{"Date": "1151224", "SecuritiesCompanyCode": "9913", "CompanyName": "測試櫃C", "AlteredTrading": "Ｙ", "MatchingFrequency": "030"},
                   {"Date": "1151224", "SecuritiesCompanyCode": "9914", "CompanyName": "測試櫃D", "SuspensionOfTrading": "Ｙ"}],
    "exchangeReport/BFI84U": [{"Code": "9905", "Name": "測試股E", "StartDate": "1151225", "EndDate": "1151230", "Reason": "股東常會"},
                              {"Code": "9906", "Name": "測試股F", "StartDate": "1160104", "EndDate": "1160107", "Reason": "除息"}],
}


def _flags(monkeypatch, fail=()):
    def get(url, timeout=20):
        if any(url.endswith(x) for x in fail):
            raise RuntimeError("timeout")
        return next((v for k, v in SRC.items() if url.endswith(k)), [])
    monkeypatch.setattr(mx, "_get", get)
    return mx.build_flags(NOW)


def _g(f):
    return {g["key"]: g for g in tl.view(f, "2026-12-28")}


def test_later_disposal_period_wins_whatever_the_order(monkeypatch):
    f = _flags(monkeypatch)
    assert f["otc_disposal"]["9911"]["period"] == "1151223~1151230"
    monkeypatch.setitem(SRC, "tpex_disposal_information", SRC["tpex_disposal_information"][::-1])
    assert _flags(monkeypatch)["otc_disposal"]["9911"]["period"] == "1151223~1151230"


def test_groups(monkeypatch):
    g = _g(_flags(monkeypatch))
    d = {r["code"]: r for r in g["disposal"]["items"]}
    assert [r["code"] for r in g["disposal"]["items"]] == ["9911", "9901", "9903"]           # 先結束的在前，還沒開始的在後；已結束的不列
    assert d["9901"]["every"] == 2 and d["9903"]["every"] == 25 and d["9911"]["every"] == 25 and d["9903"]["next"] is True
    assert "next" not in d["9901"] and d["9901"]["from"] == "2026-12-28" and g["disposal"]["others"] == 1    # 權證另計
    a = g["attention"]["items"][0]
    assert a["date"] == "2026-12-24" and len(a["reason"]) == 140                               # 官方原因不截斷
    assert {(r["code"], r["name"], r["market"], r.get("every")) for r in g["altered"]["items"]} == {("9904", "測試股D", "TSE", None), ("9913", "測試櫃C", "OTC", 30)}
    assert g["halt"]["items"] == [{"code": "9914", "name": "測試櫃D", "market": "OTC", "from": None, "to": None}]   # 名單日期不當成暫停起日
    assert [(r["code"], r.get("next")) for r in g["margin_stop"]["items"]] == [("9905", None), ("9906", True)]
    assert all(x["fail"] == [] for x in g.values())


def test_failed_source_is_reported_not_shown_as_none(monkeypatch):
    f = _flags(monkeypatch, fail=("tpex_disposal_information", "exchangeReport/BFI84U"))
    g = _g(f)
    assert g["disposal"]["fail"] == ["上櫃"] and g["margin_stop"] == {"key": "margin_stop", "label": "停資停券", "items": [], "others": 0, "fail": ["上市"]}
    assert g["altered"]["fail"] == []
    m = mx._merge_prev(f, dict(_flags(monkeypatch), date="2026-12-25"))
    g = _g(m)
    assert g["margin_stop"]["as_of"] == "2026-12-25" and len(g["margin_stop"]["items"]) == 2 and "9911" in {r["code"] for r in g["disposal"]["items"]}
    assert m["names"]["9905"] == ["測試股E", "TSE"]


def test_scan_exclusion_lists_are_unchanged(monkeypatch):
    f = _flags(monkeypatch)
    assert f["altered"] == ["9904", "9913"] and set(f["halt"]) == {"9914"}
    assert set(f["twse_disposal"]) == {"9901", "059999", "9902", "9903"} and set(f["otc_disposal"]) == {"9911"}


@pytest.mark.parametrize("state,code", [("ok", 200), ("stale", 200), ("pending", 503), ("unavailable", 503)])
def test_route(monkeypatch, state, code):
    import app as appmod
    f = _flags(monkeypatch)
    monkeypatch.setattr(mx, "get_flags_web", lambda budget=0: (f, {"state": state, "date": f["date"]}))
    r = appmod.app.test_client().get("/api/market/trade-limits")
    assert r.status_code == code
    if code == 200:
        j = r.get_json()
        assert j["stale"] is (state == "stale") and [g["key"] for g in j["groups"]] == list(tl.KINDS)
