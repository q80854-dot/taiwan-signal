"""2026-12-27 會員個股頁只用官方公開資料（總帳 18，OWNER-1226-DATA-SCOPE 第二批）。"""
import pytest

import finmind_data as fm
import members
import official_pack
from tests._appsrc import dashboard_part

pytestmark = pytest.mark.usefixtures("settled_pack")


@pytest.fixture
def no_finmind(monkeypatch):
    calls = []
    for n in ("fm_get", "sec_chips", "sec_margin", "sec_valuation", "sec_income", "sec_balance", "sec_dividend"):
        if hasattr(fm, n):
            monkeypatch.setattr(fm, n, lambda *a, _n=n, **k: calls.append((_n, a)) or {"ok": False, "rows": []})
    return calls


@pytest.fixture
def official(monkeypatch):
    def fill(code, out):
        out["valuation"] = {"ok": True, "fallback": "official", "date": "2031-03-03", "per": {"cur": 12.3}, "stale": False}
        return ["valuation"]
    monkeypatch.setattr(official_pack, "fill", fill)


def test_public_pack_never_asks_finmind_and_lists_what_is_missing(no_finmind, official):
    p = fm.public_pack("2330")
    assert no_finmind == []
    assert p["public_only"] is True and "FinMind" not in p["source"]
    assert p["valuation"]["per"]["cur"] == 12.3 and p["latest_date"] == "2031-03-03"
    assert set(p["research_only"]) == {"lending", "daytrade", "cashflow", "news", "indicators"}
    for k in p["research_only"]:
        assert p[k] == {"ok": False, "error": None, "research_only": True}      # 標記，不補值
    assert "valuation" not in p["failed"] and "balance" in p["failed"]          # 官方該有卻抓不到的才算失敗
    assert not set(p["failed"]) & set(p["research_only"])


def test_public_pack_bad_code_and_etf(no_finmind, official):
    assert "error" in fm.public_pack("../etc")
    p = fm.public_pack("0050")
    assert p["is_fund"] is True and p["income"]["na"] is True and "indicators" not in p["research_only"]


@pytest.fixture
def ask(monkeypatch):
    import app as app_module

    def _ask(url, owner):
        app_module.app.config["TESTING"] = True
        app_module._RATE.clear()
        monkeypatch.setattr(members, "viewer_is_owner", lambda: owner)
        monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: owner, raising=False)
        return app_module.app.test_client().get(url).get_json()
    return _ask


def test_endpoint_picks_pack_by_role_and_never_shares_cache(ask, monkeypatch):
    monkeypatch.setattr(fm, "stock_pack", lambda code: {"code": code, "who": "owner"})
    monkeypatch.setattr(fm, "public_pack", lambda code: {"code": code, "who": "public"})
    assert ask("/api/finmind/stock/2330", True)["who"] == "owner"
    assert ask("/api/finmind/stock/2330", False)["who"] == "public"
    assert ask("/api/finmind/stock/2330", True)["who"] == "owner"


def test_market_pack_is_owner_only_and_not_fetched_for_members(ask, monkeypatch):
    hit = []
    monkeypatch.setattr(fm, "market_pack", lambda: hit.append(1) or {"source": "FinMind"})
    j = ask("/api/finmind/market", False)
    assert j["research_only"] is True and not hit
    assert ask("/api/finmind/market", True)["source"] == "FinMind" and hit


def test_member_page_does_not_blame_finmind():
    js = dashboard_part("35b-research-v5-data.js")
    assert "const V5_PUB=" in js and "if(fm.public_only){" in js
    # 12/27：只給站主的 FinMind 大盤附加區（fmMarketAppend）已移除，前端不再讀 /api/finmind/market
    from pathlib import Path
    assert not any("/api/finmind/market" in p.read_text(encoding="utf-8") for p in Path("templates/dashboard").glob("*.js"))


def test_tpex_blank_table_means_no_company_not_failure(monkeypatch):
    """12/27：上櫃沒有銀行、金控、保險，櫃買回「只有日期的一列」；不可當成失敗（會讓整份財報表每 10 分鐘重抓）。"""
    import official_pack as op
    blank = [{"Date": "1151226", "Year": "", "Season": "", "SecuritiesCompanyCode": "", "CompanyName": ""}]
    good = [{"Date": "1151226", "Year": "115", "Season": "3", "SecuritiesCompanyCode": "1240", "CompanyName": "X"}]
    monkeypatch.setattr(op, "_get_list", lambda url, **k: good if url.endswith("_ci") else blank)
    assert op._fin_rows("basi", "t187ap06", "O") == []
    m = op._fin_map("t_blank", "t187ap06")
    assert not m.partial and set(m) == {"1240"}
    # 有公司代號卻缺年季、多列空白、沒有日期：仍然是格式異常
    for bad in ([dict(blank[0], SecuritiesCompanyCode="5864")], blank * 2, [dict(blank[0], Date="")]):
        monkeypatch.setattr(op, "_get_list", lambda url, _b=bad, **k: _b)
        assert op._fin_rows("basi", "t187ap06", "O") is None


def test_boot_warms_member_pack():
    import app
    assert "official_pack" in [n for n, _ in app._WARM_STEPS]


def test_margin_history_is_single_quarter_not_cumulative():
    """官方季報是年初累計；「單季毛利率」要用相減反推，缺上一季就留空。"""
    from state_store import store
    code = "ZQ27"
    try:
        for p, rev, gp, oi in (("114Q4", 400, 100, 40), ("115Q1", 100, 20, 10), ("115Q2", 300, 100, 50), ("115Q3", 600, 190, 80)):
            store.save_quarterly_margin(code, p, round(gp / rev * 100, 2), round(oi / rev * 100, 2), rev, gp, oi)
        got = [(x["period"], x["gross_margin_pct"], x["operating_margin_pct"]) for x in store.get_quarterly_margin_series(code)]
        assert got == [("114Q4", None, None), ("115Q1", 20.0, 10.0), ("115Q2", 40.0, 20.0), ("115Q3", 30.0, 10.0)]
        assert [x["period"] for x in store.get_quarterly_margin_series(code, 1)] == ["115Q3"]
        assert store.get_quarterly_margin_series(code, 1)[0]["gross_margin_pct"] == 30.0      # 取一季時也找得到上一季
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM quarterly_margin_snapshot WHERE code=?", (code,))
