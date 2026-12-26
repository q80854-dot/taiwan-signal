"""2026-12-27 會員個股頁只用官方公開資料（總帳 18，OWNER-1226-DATA-SCOPE 第二批）。"""
import pytest

import finmind_data as fm
import members
import official_pack
from tests._appsrc import dashboard_part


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
    assert "roOnly(m)" in dashboard_part("32a-research-kline-fin.js")
