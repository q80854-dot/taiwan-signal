"""2027-01-02 OWNER-0102-VALFILL：估值官方檔只回一部分時，先補問官方，還缺的才沿用上一份；來源正常時完全不變。"""
import pytest

import fundamentals as fu
from state_store import store

OLD, DAY = "2026-12-30", "2026-12-31"


def _rows(n, src, day, pe=10.0, start=1000):
    return {str(start + i): {"pe": pe, "yield_pct": 2.0, "pb": 1.0, "source": src, "date": day} for i in range(n)}


@pytest.fixture
def env(monkeypatch):
    calls = []
    monkeypatch.setattr(fu, "_cache", {})
    monkeypatch.setattr(fu, "_history_save", lambda *a, **k: None)
    monkeypatch.setattr(fu, "_trading_days_ago", lambda n: "2026-12-24")
    box = {"web": [], "api": [], "otc": []}

    def src(name):
        def f(*a, **k):
            calls.append((name, k))
            return dict(box[name].pop(0)) if box[name] else {}
        return f
    monkeypatch.setattr(fu, "_fetch_twse_valuation_web", src("web"))
    monkeypatch.setattr(fu, "_fetch_twse_valuation", src("api"))
    monkeypatch.setattr(fu, "_fetch_tpex_valuation", src("otc"))
    store.set_meta(fu._VAL_LAST_KEY + "上市", _rows(100, "twse_web", OLD, 9.0))
    store.set_meta(fu._VAL_LAST_KEY + "上櫃", _rows(50, "tpex_openapi", OLD, 8.0, 6000))
    yield box, calls
    for m in ("上市", "上櫃"):
        store.set_meta(fu._VAL_LAST_KEY + m, None)


def test_normal_day_asks_once_and_changes_nothing(env):
    box, calls = env
    tw, tp = _rows(100, "twse_web", DAY), _rows(50, "tpex_openapi", DAY, start=6000)
    box["web"], box["otc"] = [tw], [tp]
    assert fu.fetch_valuation_map_status() == ({**tw, **tp}, [])
    assert [c[0] for c in calls] == ["web", "otc"]
    assert store.get_meta(fu._VAL_LAST_KEY + "上市")["1000"]["date"] == DAY


def test_second_ask_completes_the_file(env):
    box, calls = env
    full = _rows(50, "tpex_openapi", DAY, start=6000)
    box["web"], box["otc"] = [_rows(100, "twse_web", DAY)], [_rows(20, "tpex_openapi", DAY, start=6000), full]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == [] and {c: v for c, v in val.items() if c >= "6000"} == full
    assert calls[-1] == ("otc", {"share": 0})                         # 補問是真的重新問，不是拿共用的那一份
    assert store.get_meta(fu._VAL_LAST_KEY + "上櫃")["6049"]["date"] == DAY


def test_other_official_source_fills_listed_stocks(env):
    box, _ = env
    half = _rows(40, "twse_web", DAY)
    box["web"], box["api"], box["otc"] = [half, half], [_rows(100, "twse_openapi", DAY, 99.0)], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == [] and val["1000"]["pe"] == 10.0 and val["1099"]["pe"] == 99.0 and not any(v.get("stale") for v in val.values())


def test_still_short_keeps_last_official_values_with_their_date(env):
    box, _ = env
    half = _rows(40, "twse_web", DAY)
    box["web"], box["otc"] = [half, half], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == ["上市"] and len(val) == 150
    assert val["1000"] == half["1000"]
    assert val["1099"] == {**_rows(100, "twse_web", OLD, 9.0)["1099"], "stale": True}
    assert store.get_meta(fu._VAL_LAST_KEY + "上市")["1000"]["date"] == OLD           # 不完整的不蓋掉完整的那份
    assert fu._cache["valuation_map"]["ts"] < fu.time.time() - fu._TTL_OVERRIDE["valuation_map"] + fu._PARTIAL_RETRY_SEC + 1   # 2 分鐘後再問


def test_old_extras_in_the_saved_copy_do_not_raise_the_bar(env):
    box, _ = env
    store.set_meta(fu._VAL_LAST_KEY + "上市", {**_rows(100, "twse_web", OLD), **_rows(30, "twse_web", "2026-12-29", start=3000)})
    tw, tp = _rows(100, "twse_web", DAY), _rows(50, "tpex_openapi", DAY, start=6000)
    box["web"], box["otc"] = [tw], [tp]
    assert fu.fetch_valuation_map_status() == ({**tw, **tp}, [])


def test_full_copy_older_than_five_days_is_neither_used_nor_compared(env):
    box, _ = env
    store.set_meta(fu._VAL_LAST_KEY + "上市", _rows(100, "twse_web", "2026-12-20", 9.0))
    box["web"], box["otc"] = [_rows(40, "twse_web", DAY)], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == [] and len(val) == 90


def test_patrol_does_not_swap_in_a_partial_file(env):
    box, _ = env
    fu._cache["valuation_map"] = {"data": _rows(100, "twse_web", OLD, 9.0), "ts": 1.0, "failed": []}
    box["web"] = [_rows(40, "twse_web", DAY), _rows(100, "twse_web", DAY)]
    assert fu.refresh_valuation("TSE") == OLD and fu._cache["valuation_map"]["data"]["1000"]["pe"] == 9.0
    assert fu.refresh_valuation("TSE") == DAY and fu._cache["valuation_map"]["data"]["1000"]["pe"] == 10.0


def test_other_official_source_still_on_yesterday_is_marked_old(env):
    box, _ = env
    half = _rows(40, "twse_web", DAY)
    fu._cache["valuation_map"] = {"data": _rows(60, "twse_web", DAY, 7.0), "ts": 1.0, "failed": []}
    box["web"], box["api"], box["otc"] = [half, half], [_rows(100, "twse_openapi", OLD, 99.0)], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == ["上市"] and val["1000"] == half["1000"]
    assert val["1050"]["pe"] == 7.0 and not val["1050"].get("stale")          # 手上已有今天的：用今天的
    assert val["1099"]["date"] == OLD and val["1099"]["stale"]


def test_history_gets_the_completed_file_without_old_values(env, monkeypatch):
    box, _ = env
    got = []
    monkeypatch.setattr(fu, "_history_save", lambda fn, mk, rows: got.append((mk, len(rows))))
    half = _rows(40, "twse_web", DAY)
    box["web"], box["otc"] = [half, half], [_rows(20, "tpex_openapi", DAY, start=6000), _rows(50, "tpex_openapi", DAY, start=6000)]
    fu.fetch_valuation_map_status()
    assert got == [("TSE", 40), ("OTC", 50)]


def test_database_failure_compares_with_the_copy_in_memory(env, monkeypatch):
    box, _ = env
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    fu._cache["valuation_map"] = {"data": _rows(100, "twse_web", OLD, 9.0), "ts": 1.0, "failed": []}
    half = _rows(40, "twse_web", DAY)
    box["web"], box["otc"] = [half, half], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == ["上市"] and len(val) == 150 and val["1099"]["stale"]


def test_database_failure_without_any_copy_keeps_the_old_behaviour(env, monkeypatch):
    box, calls = env
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    box["web"], box["otc"] = [_rows(40, "twse_web", DAY)], [_rows(50, "tpex_openapi", DAY, start=6000)]
    val, failed = fu.fetch_valuation_map_status()
    assert failed == [] and len(val) == 90 and len(calls) == 2


def test_otc_blank_after_restart_uses_the_saved_copy(monkeypatch):
    """剛重啟、官方暫時只回空白列：資料庫還有上一份就沿用並稍後再問，不當成「這一類沒有公司」。"""
    import time
    fn = fu._fetch_twse_income_statement_fh
    monkeypatch.setitem(fu._income_none, fu._income_url("fh", "O"), time.time())
    monkeypatch.setattr(fu, "_pq_last_good", lambda key: {fn.__name__: {"9901": {"period": "115Q3"}}})
    fu._cache.pop("pq_t", None)
    parts, failed = fu._pq_parts_fetch("pq_t", [fn], lambda f: {}, market="O")
    assert failed == [fn.__name__] and "9901" in parts[fn.__name__]
    monkeypatch.setattr(fu, "_pq_last_good", lambda key: {})
    fu._cache.pop("pq_t", None)
    assert fu._pq_parts_fetch("pq_t", [fn], lambda f: {}, market="O") == ({fn.__name__: {}}, [])
    fu._cache.pop("pq_t", None)
