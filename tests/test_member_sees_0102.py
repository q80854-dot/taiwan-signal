"""會員與未登入的人打遍每一條 GET 路由，都不會拿到站主限定的數字（2027-01-02 完整審查）。
做法：把站主限定的內容換成不可能自然出現的記號（訊號、持倉、VIX 與國際行情、盤中報價），逐一打過去找記號。"""
import re

import pytest

import app as A
import req_budget
from state_store import store
from tests.test_page_use_1229 import _as, cl  # noqa: F401

SIG = {"id": "zz-mark", "ticker": "9951.TW", "code": "9951", "name": "記號股票甲", "direction": "buy", "score": 81, "current_price": 7771.5,
       "entry_price": 7772.5, "stop_loss": 7773.5, "tp1": 7774.5, "tp2": 7775.5, "tp3": 7776.5, "suggested_shares": 77, "risk_twd": 7777.5,
       "sector": "測試", "target_session": "2026-12-31", "generated_at": "2026-12-31T00:20:00+00:00"}
OVERVIEW = {"market_status": "normal", "market_status_zh": "正常", "sentiment_score": 7781.5, "sentiment_zh": "記號情緒",
            "index": {"twii": {"price": 23000.0, "chg": 0.5, "source": "twse"},
                      **{k: {"price": 7790.5 + i, "chg": 7.5, "source": "yfinance"} for i, k in enumerate(("vix", "dxy", "sp500", "nasdaq", "gold", "btc"))}},
            "foreign": {"net_buy_twd": 1e9, "source": "twse"}, "margin": {"chg_pct": 0.1, "source": "twse"}}
MARK = re.compile(r"記號股票甲|記號情緒|777\d\.5|778\d\.5|779\d\.5")
SAMPLE = {"code": "2330", "ticker": "2330.TW", "date": "2026-12-31"}


def _gets():
    for r in A.app.url_map.iter_rules():
        if "GET" in r.methods and r.endpoint != "static":
            yield re.sub(r"<(?:(\w+):)?(\w+)>", lambda m: SAMPLE.get(m[2], "1" if m[1] == "int" else "x"), r.rule)


@pytest.fixture
def marked(monkeypatch):
    import data_fetcher
    monkeypatch.setattr(req_budget, "SCALE", 0.05)
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda *a, **k: OVERVIEW)
    monkeypatch.setattr(A, "_overview_for_state", lambda *a, **k: dict(OVERVIEW))
    assert store.save_signal(dict(SIG))
    A.protect._cache.clear()
    A._RESP_CACHE.clear()
    yield
    with store._conn() as c:
        c.execute("DELETE FROM signals WHERE id='zz-mark'")
    A.protect._cache.clear()
    A._RESP_CACHE.clear()


def _leaks(c):
    out, n = [], 0
    for u in sorted(set(_gets())):
        A._RATE.clear(), A.protect.clear_bans()
        for k, v in vars(A.protect).items():                      # 次數限制不在這裡測，不可讓它把後面的路由擋成 429
            if re.search(r"(?i)rate|hits|bucket", k) and hasattr(v, "clear"):
                v.clear()
        r = c.get(u)
        assert r.status_code != 429, u
        n += r.status_code == 200
        if m := MARK.findall(r.get_data().decode("utf-8", "ignore")):
            out.append((u, sorted(set(m))[:4]))
    return out, n


def test_members_and_visitors_never_get_owner_numbers(cl, marked):  # noqa: F811
    _as(cl, True)
    own, _ = _leaks(cl)
    assert "/api/state" in dict(own) and "/api/signals" in dict(own)        # 記號真的有放進去，站主看得到
    _as(cl)
    got, n = _leaks(cl)
    gotv, nv = _leaks(A.app.test_client())
    assert got == [] and gotv == []                                         # 會員與訪客都拿不到站主記號（資安斷言）
    # 會員明顯比訪客看到更多路由（存取控制）。用差值而非絕對數：CI 關外網時，需外部資料的登入路由會回
    # 503 load_pending（正確行為，不是拒絕存取），登入／未登入會同步少掉，差值仍穩定，不會卡在邊界誤判。
    assert nv < 25 and n > nv + 30


def test_missing_market_data_is_empty_not_a_neutral_number(cl, monkeypatch):  # noqa: F811
    monkeypatch.setattr(A, "_overview_for_state", lambda *a, **k: {"index": {}, "market_status": "data_error"})
    A._RESP_CACHE.clear()
    _as(cl, True)
    s = cl.get("/api/state").get_json()["system_status"]
    assert s["vix"] is None and s["twii_chg"] is None and s["can_trade"] is False
    A._RESP_CACHE.clear()


def test_streak_says_loading_while_the_stock_list_is_still_being_read(cl, monkeypatch):  # noqa: F811
    import stock_universe

    def wait(*a, **k):
        raise req_budget.Pending("x", 0.1)
    monkeypatch.setattr(stock_universe, "build_full_universe", wait)
    A._INST_STREAK_CACHE["v"] = None
    _as(cl)
    r = cl.get("/api/market/inst-streak")
    assert r.status_code == 503 and r.get_json()["code"] == "load_pending"
