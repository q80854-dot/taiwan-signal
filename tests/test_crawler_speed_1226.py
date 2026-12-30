"""12/26 每份資料的抓取速度紀錄：對照表、統計、合併、變慢判定、接線。全部離線。"""
import time

import pytest

import source_health
from crawler import monitor, registry, speed
from state_store import store

DAY = "2026-12-24"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    speed.reset()
    store.set_meta(speed.META, {})
    yield
    speed.reset()
    store.set_meta(speed.META, {})


def test_every_rule_points_to_registered_source():
    pairs = {(r[2], r[3]) for r in speed._RULES} | set(speed._FINMIND.values()) | set(speed._YAHOO.values()) | {("ohlcv", "yahoo_ohlcv")}
    ids = {(it["key"], s["id"]) for it in registry.ITEMS for s in it["sources"]}
    assert pairs <= ids
    assert {it["key"] for it in registry.ITEMS} == {p[0] for p in pairs}          # 22 項全部有紀錄
    # 沒有對照的只剩：本機來源，以及和盤中報價共用同一網址的 MIS 補價（無法分辨，算在盤中報價）
    left = {(it["key"], s["id"]) for it in registry.ITEMS for s in it["sources"] if s["domain"] != "local"} - pairs
    assert left == {("tse_quote", "twse_mis")}


@pytest.mark.parametrize("url,hint,want", [
    ("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", None, ("tse_quote", "twse_openapi")),
    ("https://www.twse.com.tw/fund/T86?date=20261224&response=json", None, ("inst", "twse_t86")),
    ("https://wwwc.twse.com.tw/rwd/zh/fund/T86?date=20261224", None, ("inst", "twse_t86")),
    ("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261224&type=ALLBUT0999&response=json", None, ("official_hist", "twse_mi_index")),
    ("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?response=json&type=IND", None, None),       # 大盤指數，不是個股日線
    ("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20261230&type=IND&response=json", None, ("sector_index", "twse_report")),
    ("https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN", None, None),            # 個股融資，不是大盤融資餘額
    ("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes", None, ("otc_quote", "tpex_openapi")),
    ("https://openapi.taifex.com.tw/v1/PutCallRatio", None, ("taifex_pcr", "taifex_openapi")),
    ("https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote/IX0001", None, ("taiex", "fugle")),
    ("https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote/2330", None, ("intraday", "fugle_rt")),
    ("https://api.finmindtrade.com/api/v4/data", "TaiwanStockShareholding", ("foreign_holding", "finmind_qfiis")),
    ("https://api.finmindtrade.com/api/v4/data", "TaiwanStockNews", None),
    ("https://query1.finance.yahoo.com/", "^VIX", ("vix", "yahoo_vix")),
    ("https://query1.finance.yahoo.com/", "2330.TW", ("ohlcv", "yahoo_ohlcv")),
    ("https://query1.finance.yahoo.com/", None, None),
    ("https://evil.example/fund/T86", None, None),
])
def test_classify(url, hint, want):
    assert speed.classify(url, hint) == want


U = "https://www.twse.com.tw/fund/T86"


def _row(item="inst", sid="twse_t86"):
    return next(r for r in speed.rows(item, speed.table()) if r["id"] == sid)


def test_counts_percentiles_and_timeouts():
    for ms in (100, 200, 300, 400, 5000):
        speed.note(U, True, ms)
    speed.note(U, False, 20000, "Read timed out")
    speed.note(U, False, 50, "HTTP 503")
    speed.note(U, True, 0)                                   # 沒有真的送出的不算
    r = _row()
    assert (r["n"], r["ok"], r["bad"], r["to"]) == (7, 5, 2, 1)
    assert (r["p50"], r["max"]) == (300, 5000) and r["p90"] == 5000      # 失敗的耗時不混進成功的分位數


def test_bad_content_moves_last_success_to_failure():
    speed.note(U, True, 100)
    speed.mark_bad(U)
    r = _row()
    assert (r["ok"], r["bad"], r["p50"]) == (0, 1, None)


def test_flush_merges_with_other_process_and_survives_restart():
    speed.note(U, True, 100)
    speed.flush(True)
    speed.reset()                                            # 重新啟動
    speed.note(U, True, 300)
    speed.flush(True)
    assert _row()["n"] == 2 and speed._cur == {}


def test_flush_failure_keeps_records(monkeypatch):
    speed.note(U, True, 100)
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db")))
    speed.flush(True)
    speed.note(U, True, 200)
    monkeypatch.setattr(store, "set_meta", real)
    speed.flush(True)
    assert _row()["n"] == 2


def _hist(p50s, today_ms):
    old = {f"2026-12-{10 + i:02d}": {"inst|twse_t86": {"n": 5, "ok": 5, "bad": 0, "to": 0, "p50": p, "p90": p, "max": p}}
           for i, p in enumerate(p50s)}
    cur = {"2026-12-24": {"inst|twse_t86": {**speed._new(), "n": len(today_ms), "ok": len(today_ms), "ms": today_ms}}}
    t = speed._combine(old, cur, "2026-12-24")
    return speed.rows("inst", {d: {k: speed._close(c) for k, c in v.items()} for d, v in t.items()})[0]


def test_slow_needs_both_ratio_and_one_second():
    assert _hist([800] * 5, [2500, 2500, 2600])["slow"] is True
    assert _hist([100] * 5, [400, 400, 400])["slow"] is False       # 4 倍但只差 0.3 秒
    assert _hist([800] * 5, [2500])["slow"] is False                # 只有 1 次
    assert _hist([800] * 2, [2500] * 3)["base"] is None             # 紀錄不夠不比


def test_history_is_bounded_and_past_days_are_summaries():
    old = {time.strftime("%Y-%m-%d", time.gmtime(86400 * (20000 + i))): {"inst|twse_t86": {**speed._new(), "n": 1, "ok": 1, "ms": [5]}}
           for i in range(50)}
    t = speed._combine(old, {}, "2099-01-01")
    assert len(t) == speed.KEEP_DAYS and all("ms" not in c for d in t.values() for c in d.values())
    for _ in range(500):
        speed.note(U, True, 10)
    c = speed._cur[speed._day()]["inst|twse_t86"]
    assert c["n"] == 500 and len(c["ms"]) == speed.OK_KEEP


def test_source_health_and_monitor_wiring(monkeypatch):
    source_health.record("https://api.finmindtrade.com/api/v4/data", True, 120.0, 200, None, "TaiwanStockShareholding")
    source_health.record(U, True, 90.0, 200)
    source_health.mark_bad_content(U, "HTML")
    assert _row("foreign_holding", "finmind_qfiis")["ok"] == 1
    assert _row()["bad"] == 1
    items = {i["key"]: i for i in monitor.snapshot()["items"]}
    assert all("speed" in i for i in items.values())
    assert items["ohlcv"]["speed"] and [s["id"] for s in items["ohlcv"]["speed"]] == ["yahoo_ohlcv"]    # 本機快取不列


def test_speed_never_breaks_fetching(monkeypatch):
    monkeypatch.setattr(speed, "classify", lambda *a: 1 / 0)
    speed.note(U, True, 1)
    speed.mark_bad(U)
    source_health.record(U, True, 1.0, 200)
