"""資料引擎補登三份官方資料（只記錄）：上市估值、上櫃估值、上櫃外資持股。代號與數字都是測試用的假資料。"""
import json

import pytest

from engine import catalog, expect, parse, rules

DAY = "2026-12-24"


def _otc(n=100, pb="1.60", drop=()):
    return json.dumps([{"Date": "1151224", "SecuritiesCompanyCode": str(8000 + i), "CompanyName": f"測試股{i}", "PriceEarningRatio": "N/A",
                        "DividendPerShare": "0", "YieldRatio": "0.00", "PriceBookRatio": pb} for i in range(n) if str(8000 + i) not in drop]).encode()


def _tse(n=100, pb="1.10"):
    f = ["證券代號", "證券名稱", "收盤價", "殖利率(%)", "股利年度", "本益比", "股價淨值比", "財報年/季"]
    return json.dumps({"stat": "OK", "date": "20261224", "fields": f, "total": n,
                       "data": [[str(1000 + i), f"測試股{i}", "10.00", "0.00", 114, "-", pb, "115/3"] for i in range(n)]}, ensure_ascii=False).encode()


def _qfii(v="12.34", n=100):
    return json.dumps([{"Date": "1151224", "Rank": str(i + 1), "SecuritiesCompanyCode": str(8000 + i), "CompanyName": f"測試股{i}",
                        "PercentageOfSharesOC/FMIHeld": v} for i in range(n)]).encode()


def _check(key, body, hist=(100, 100, 100)):
    p = parse.parse(catalog.get(key), body)
    return p, rules.content_checks(key, p, lambda: list(hist))


@pytest.mark.parametrize("key,body", [("valuation_tse", _tse()), ("valuation_otc", _otc()), ("foreign_holding_otc", _qfii()),
                                      ("foreign_holding_otc", _qfii("12.34%"))])
def test_normal_file_passes(key, body):
    p, r = _check(key, body)
    assert p.data_date == DAY and len(p.rows) == 100 and r["status"] == "complete", r


def test_loss_making_companies_have_no_pe_and_that_is_not_a_fault():
    """本益比「-」「N/A」是虧損公司的正常寫法，不列入檢查；整欄淨值比空白才是抓壞。"""
    assert _check("valuation_tse", _tse())[1]["status"] == "complete"
    for key, body, col in (("valuation_tse", _tse(pb="-"), "股價淨值比"), ("valuation_otc", _otc(pb="N/A"), "PriceBookRatio")):
        r = _check(key, body)[1]
        assert r["status"] == "partial" and f"{col} 沒有數值 100／100" in "".join(r["notes"])


def test_short_file_and_impossible_ratio_are_flagged():
    assert _check("valuation_otc", _otc(60))[1]["status"] != "complete"            # 比前幾天少四成
    r = _check("foreign_holding_otc", _qfii("123.4"))[1]
    assert r["status"] == "partial" and "超出合理範圍 100 檔" in "".join(r["notes"])


def test_disappeared_code_is_listed_and_the_reason_fits_the_dataset():
    p = parse.parse(catalog.get("valuation_otc"), _otc(drop=("8005", "8006")))
    prev = {str(8000 + i) for i in range(100)}
    v = expect.judge_roster(p, prev, set(), prev - {"8006"}, "下市、下櫃或停止交易")
    assert v.status == "gaps" and v.missing == ["8005"] and "8006" in v.explained["當天沒有行情（停牌或下市）"]
    assert any("下市、下櫃" in n for n in v.notes) and not any("信用交易" in n for n in v.notes)
    assert any("信用交易" in n for n in expect.judge_roster(p, prev, set(), None).notes)       # 融資融券維持原說明


def test_rank_reshuffle_is_not_a_content_change():
    """外資持股的名次每天跟著別家公司變動，本身不算這一檔的內容修訂。"""
    ds = catalog.get("foreign_holding_otc")
    a = json.loads(_qfii())
    b = [dict(r, Rank=str(100 - i)) for i, r in enumerate(a)]
    h = [parse.parse(ds, json.dumps(x).encode()).content_hash(ds.noise) for x in (a, b)]
    assert h[0] == h[1]


def test_urls_are_the_ones_the_site_really_uses():
    """引擎要核對的是正式流程在用的那一份，不是另一份長得像的。"""
    import company_info
    import fundamentals
    assert catalog.get("foreign_holding_otc").url == company_info.TPEX_QFII_URL
    assert catalog.get("valuation_tse").url.replace("{ymd}", "{d}") == fundamentals._TWSE_WEB_VAL_URL
    from crawler import registry, speed
    items = {i["key"]: {s["id"] for s in i["sources"]} for i in registry.ITEMS}
    for k in ("valuation_tse", "valuation_otc", "foreign_holding_otc"):
        ds = catalog.get(k)
        got = speed.classify(ds.url.replace("{ymd}", "20261224"), None)
        assert got[0] == ds.item and got[1] in items[ds.item]
