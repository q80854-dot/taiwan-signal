"""資料引擎階段 2：原始檔保存、版本差異、應有清單、唯讀盤點。全部離線；欄位格式取自 2026-12-24 官方回應。"""
import json
import threading
import time
from datetime import date, datetime

import pytest

from engine import audit, catalog, expect, observe, parse, prof, transport
from engine import store as es
from state_store import store

D = date(2026, 12, 24)
NIGHT = datetime(2026, 12, 24, 22, 50, tzinfo=observe._TPE)
NEXT = datetime(2026, 12, 25, 7, 20, tzinfo=observe._TPE)


def t86(rows, day="20261224", total=None):
    return json.dumps({"stat": "OK", "date": day, "fields": ["證券代號", "證券名稱"] + [f"欄{i}" for i in range(2, 19)],
                       "data": [[c, n, "0", "0", f] + ["0"] * 5 + [t] + ["0"] * 7 + [s] for c, n, f, t, s in rows],
                       "total": len(rows) if total is None else total}, ensure_ascii=False).encode()


def quotes(codes, day="1151224"):
    return json.dumps([{"Date": day, "Code": c, "Name": c, "ClosingPrice": "10.0"} for c in codes]).encode()


def resp(body, ds="inst_tse"):
    return lambda name, url: transport.Response(body, 200, url, 5, name, {})


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    es.ensure()
    with store._conn() as c:
        for t in ("engine_raw", "engine_capture", "engine_day", "engine_change", "inst_daily", "ohlcv_bars", "monthly_revenue_history"):
            c.execute(f"DELETE FROM {t}")
    store.set_meta(audit.META, {})
    monkeypatch.setattr(observe, "is_trading", lambda d: d.weekday() < 5 and d != date(2026, 12, 25))


# ── 解析 ──
def test_parse_keeps_original_text_and_date():
    p = parse.parse(catalog.get("inst_tse"), t86([("2330", "台積電", "1,234,567", "-1,000", "1,233,567")]))
    assert p.data_date == "2026-12-24" and p.declared == p.n_raw == 1
    assert list(p.rows["2330"].values())[4] == "1,234,567"          # 不換算、不去逗號


@pytest.mark.parametrize("v,per,want", [("1151224", "day", "2026-12-24"), ("20261224", "day", "2026-12-24"), ("115/12/24", "day", "2026-12-24"),
                                        ("11511", "month", "2026-11"), ("11513", "month", None), ("", "day", None), ("1151324", "day", None)])
def test_dates(v, per, want):
    assert parse.to_date(v, per) == want


def test_parse_rejects_html_mixed_dates_and_missing_key():
    ds = catalog.get("tse_quote")
    for body in (b"<html>x</html>", b"[]", json.dumps([{"Date": "1151224"}]).encode(),
                 json.dumps([{"Date": "1151224", "Code": "1"}, {"Date": "1151223", "Code": "2"}]).encode()):
        with pytest.raises(parse.ParseError):
            parse.parse(ds, body)


def test_no_data_day_is_empty_not_error():
    p = parse.parse(catalog.get("inst_tse"), json.dumps({"stat": "很抱歉，沒有符合條件的資料!"}).encode())
    assert p.empty and not p.rows


def test_hash_ignores_order_and_print_date():
    ds = catalog.get("revenue_tse")
    row = lambda c, d: {"出表日期": d, "資料年月": "11511", "公司代號": c, "營業收入-當月營收": "5"}
    a = parse.parse(ds, json.dumps([row("1", "1"), row("2", "1")]).encode())
    b = parse.parse(ds, json.dumps([row("2", "9"), row("1", "9")]).encode())
    assert a.content_hash(ds.noise) == b.content_hash(ds.noise)
    assert parse.diff(a.rows, b.rows, ds.noise) == []


# ── 應有清單 ──
def P(codes, declared=None):
    return parse.Parsed("2026-12-24", {c: {"x": "1"} for c in codes}, len(codes), 0, declared)


CO = [expect.Company("1101", "1962-02-09"), expect.Company("4804", "2000-01-01"), expect.Company("7843", "2026-12-30")]


def test_universe_explains_suspended_and_not_listed():
    v = expect.judge_universe(P(["1101", "0050"]), "2026-12-24", CO, {"4804"})
    assert v.status == "complete" and v.explained == {"停止交易": ["4804"], "尚未上市": ["7843"]}


def test_universe_names_each_unexplained_gap_even_if_99pct_present():
    cos = [expect.Company(str(1000 + i), None) for i in range(1000)]
    v = expect.judge_universe(P([c.code for c in cos if c.code != "1500"]), "2026-12-24", cos, set())
    assert v.status == "gaps" and v.missing == ["1500"]              # 99.9% 也不會被當成齊


def test_universe_detects_vanished_etf_and_keeps_old_gap_listed():
    v = expect.judge_universe(P(["1101"]), "2026-12-24", CO, {"4804"}, prev_codes={"1101", "0050"})
    assert v.missing == ["0050"]
    v = expect.judge_universe(P(["1101"]), "2026-12-24", CO, set(), prev_missing={"4804"})
    assert v.status == "gaps" and v.persistent == ["4804"] and not v.missing    # 上次就缺：仍是缺漏，只是分開列


def test_universe_without_reference_is_unverified():
    assert expect.judge_universe(P(["1101"]), "2026-12-24", None, None).status == "unverified"


def test_subset_absence_is_not_a_gap_but_truncation_is():
    v = expect.judge_subset(P(["1101"], 1), {"1101", "4804"}, False)
    assert v.status == "provisional" and not v.missing
    assert expect.judge_subset(P(["1101"], 1), {"1101"}, True).status == "complete"
    assert expect.judge_subset(P(["1101"], 1338), {"1101"}, True).status == "partial"


def test_filing_deadline_moves_past_holidays_and_dr_excluded():
    assert expect.filing_deadline("2026-12", lambda d: d.weekday() < 5) == date(2027, 1, 11)
    cos = CO + [expect.Company("9103", "2000-01-01")]
    assert expect.judge_filing(P(["1101"]), "2026-11", cos, date(2026, 12, 5), date(2026, 12, 10)).status == "collecting"
    v = expect.judge_filing(P(["1101"]), "2026-11", cos, date(2026, 12, 11), date(2026, 12, 10))
    assert v.status == "gaps" and v.missing == ["4804"]
    assert v.explained == {"當月底後才上市（櫃）": ["7843"], "存託憑證": ["9103"]}


# ── 擷取流程 ──
DS = catalog.get("inst_tse")
A = [("2330", "台積電", "1000", "0", "1000"), ("2317", "鴻海", "2000", "0", "2000")]
B = [("2330", "台積電", "3000", "0", "3000"), ("2317", "鴻海", "2000", "0", "2000"), ("00400A", "ETF", "5000", "0", "5000")]


def test_revision_is_recorded_per_code_and_point_in_time_readable():
    r1 = observe.capture(DS, D, "1750", NIGHT.replace(hour=17), resp(t86(A)))
    r2 = observe.capture(DS, D, "2250", NIGHT, resp(t86(B)))
    assert (r1["status"], r2["changed"], r2["versions"]) == ("provisional", 2, 2)
    ch = {(c["item"], c["kind"]): c["fields"] for c in es.changes()}
    assert ch[("2330", "changed")]["04 欄4"] == ["1000", "3000"] and ("00400A", "added") in ch
    old = observe.rows_as_of("inst_tse", "2026-12-24", NIGHT.replace(hour=18).isoformat(timespec="seconds"))
    assert set(old) == {"2330", "2317"} and list(old["2330"].values())[4] == "1000"
    assert len(observe.rows_as_of("inst_tse", "2026-12-24")) == 3
    r3 = observe.capture(DS, D, "0720", NEXT, resp(t86(B)))
    d = es.day("inst_tse", "2026-12-24")
    assert r3["settled"] and d["status"] == "complete" and d["settled_at"] and d["versions"] == 2


def test_same_content_stored_once_and_raw_verifies():
    for n in (NIGHT, NEXT):
        observe.capture(DS, D, "x", n, resp(t86(A)))
    with store._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM engine_raw").fetchone()["n"] == 1
        assert c.execute("SELECT COUNT(*) AS n FROM engine_capture").fetchone()["n"] == 2
    assert es.verify_raw() == {"checked": 1, "bad": []}
    sha = es.captures("inst_tse", "2026-12-24")[0]["body_sha"]
    assert es.body(sha) == t86(A)
    with store._conn() as c:
        import gzip
        c.execute("UPDATE engine_raw SET body=?", (gzip.compress(b"tampered"),))
    assert es.verify_raw()["bad"] == [sha]


def test_other_day_content_never_labelled_as_today():
    ds = catalog.get("tse_quote")
    r = observe.capture(ds, D, "2250", NIGHT, resp(quotes(["1101"], "1151223")))
    assert r["status"] == "not_published" and es.day("tse_quote", "2026-12-24")["status"] == "not_published"
    assert es.day("tse_quote", "2026-12-23")["n_rows"] == 1


def test_failure_keeps_previous_good_verdict():
    observe.capture(DS, D, "2250", NIGHT, resp(t86(A)))

    def boom(name, url):
        raise transport.FetchError("network", "x")
    observe.capture(DS, D, "0720", NEXT, boom)
    d = es.day("inst_tse", "2026-12-24")
    assert d["status"] == "provisional" and d["n_rows"] == 2 and "network" in d["last_error"]


def test_capacity_cap_stops_raw_but_keeps_record_and_deletes_nothing(monkeypatch):
    observe.capture(DS, D, "1750", NIGHT, resp(t86(A)))
    monkeypatch.setenv("ENGINE_RAW_MAX_MB", "0")
    r = observe.capture(DS, D, "2250", NIGHT, resp(t86(B)))
    assert r["raw_kept"] is False and r["versions"] == 2
    assert len(es.captures("inst_tse", "2026-12-24")) == 2 and es.verify_raw()["checked"] == 1
    assert "上限" in es.day("inst_tse", "2026-12-24")["detail"]["raw_skipped"]


def test_run_slot_stops_host_after_block_and_skips_holiday(monkeypatch):
    seen = []

    def f(name, url):
        seen.append(url)
        raise transport.FetchError("blocked", "HTTP 403")
    r = observe.run_slot("2250", NIGHT, f, gap=0)
    hosts = [u.split("/")[2] for u in seen]
    assert len(hosts) == len(set(hosts)) and any(x["status"] == "skipped" for x in r["results"])
    assert observe.run_slot("2250", datetime(2026, 12, 25, 22, 50, tzinfo=observe._TPE), f, gap=0)["skipped"] == "holiday"
    assert observe.target_day("0720", datetime(2026, 12, 28, 7, 20, tzinfo=observe._TPE)) == D      # 跳過 12/25 假日與週末

    def unknown(d):
        raise RuntimeError("沒有休市表")
    monkeypatch.setattr(observe, "is_trading", unknown)
    assert observe.run_slot("2250", NIGHT, f, gap=0)["skipped"] == "calendar_unknown"


def test_http_transport_treats_challenge_as_blocked_and_browser_is_off(monkeypatch):
    import requests

    class R:
        content, status_code, headers, url = b"<title>Just a moment...</title>", 200, {}, "u"
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(k["headers"]["User-Agent"]) or R())
    with pytest.raises(transport.FetchError) as e:
        transport.fetch("http", "https://openapi.twse.com.tw/v1/x")
    assert e.value.kind == "blocked" and len(calls) == 1 and "TaiwanSignal" in calls[0]     # 不換身分、不重試
    with pytest.raises(transport.FetchError) as e:
        transport.fetch("browser", "https://example.com")
    assert e.value.kind == "unavailable"


def test_catalog_is_consistent_with_crawler_registry():
    from crawler import registry
    items = {i.key if hasattr(i, "key") else i["key"] for i in registry.ITEMS}
    for d in catalog.DATASETS.values():
        assert d.item in items, d.key
        assert d.transport in transport.TRANSPORTS and set(d.slots) <= set(catalog.SLOTS)
        assert d.rule in ("universe", "subset", "filing", "present") and d.url.startswith("https://")


# ── 唯讀盤點 ──
def test_audit_refuses_writes():
    with audit._RO() as q:
        with pytest.raises(ValueError):
            q.all("DELETE FROM ohlcv_bars")


def test_audit_bars_counts_each_bad_row_once():
    with store._conn() as c:
        for i, (d, o, h, l, cl, v) in enumerate([("2026-12-24", 10, 11, 9, 10, 5), ("2026-12-23", 10, 9, 11, 10, 5),
                                                 ("2026-12-22", 0, 11, 9, 10, 5), ("2026-12-26", 10, 11, 9, 10.5, None)]):
            c.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,open,high,low,close,volume) VALUES('1101.TW','daily',?,?,?,?,?,?)",
                      (d, o, h, l, cl, v))
    r = audit.bars()
    assert r["total"] == 4 and r["distinct_bad"] == 3 and r["rules"]["最高價低於最低價"] == 1
    assert r["non_trading_rows"] == 1 and r["non_trading_days"][0]["date"] == "2026-12-26"


def test_audit_close_coverage():
    store.upsert_official_volumes([("1101", "2026-12-23", 5), ("1101", "2026-12-24", 5), ("1101", "2026-12-22", 5), ("9999", "2026-12-23", 5)])
    with store._conn() as c:
        for d in ("2026-12-22", "2026-12-24"):
            c.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,close) VALUES('1101.TW','daily',?,1)", (d,))
    r = {x["date"]: x["missing"] for x in audit.close_coverage()["days"]}
    assert r["2026-12-23"] == 1 and r["2026-12-24"] == 0


def test_audit_steps_compare_with_official_without_touching_production_rows():
    with store._conn() as c:
        c.execute("INSERT INTO inst_daily(trade_date,code,name,foreign_net,trust_net,total_net) VALUES('2026-12-24','2330','台積電',1,0,1)")
        c.execute("INSERT INTO monthly_revenue_history(ticker,period,yoy_pct,mom_pct,market) VALUES('2330','2026-11',10.0,1.0,'sii')")
    import shadow
    shadow.ensure_table()
    before = store.get_inst_day("2026-12-24")
    fm = lambda y, m, mk: [{"ticker": "2330", "period": "2026-11", "yoy_pct": 12.0, "mom_pct": 1.0, "market": mk}]
    f = resp(t86(B))
    for _ in range(5):
        s = audit.step(f, 0, 12, fm)
    assert s["done"]
    x = s["inst"][0]
    assert x["missing"] == ["00400A", "2317"] and x["changed"] == [{"code": "2330", "db": [1, 0, 1], "official": [3, 0, 3]}]
    assert s["revenue"][0]["changed"][0]["code"] == "2330"
    assert store.get_inst_day("2026-12-24") == before                 # 正式資料沒被改
    assert es.captures("inst_tse", "2026-12-24")                      # 證據已保存


# ── 剖析、排程 ──
def test_profiler_separates_threads_and_waiting():
    stop = threading.Event()

    def burn():
        while not stop.is_set():
            sum(range(2000))
    a = threading.Thread(target=burn, name="Burn_0")
    b = threading.Thread(target=stop.wait, name="Idle_0")
    a.start(); b.start()
    t0 = time.monotonic()
    r = prof.sample(lambda: time.monotonic() - t0 < 1.0, every=0.02)
    stop.set(); a.join(); b.join()
    assert r["cpu_by_thread"].get("Burn", 0) > 0.3 and r["cpu_by_thread"].get("Idle", 0) < 0.1
    assert any(x["thread"] == "Burn" and x["where"].endswith(":burn") for x in r["own_functions"])


def test_engine_is_off_by_default_and_isolated(monkeypatch):
    monkeypatch.delenv("DATA_ENGINE_OBSERVE", raising=False)
    monkeypatch.delenv("DATA_ENGINE_PROFILE", raising=False)
    assert not observe.enabled() and not prof.enabled()
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "data_fetcher.py", "realtime.py"):
        src = open(os.path.join(root, f), encoding="utf-8").read()
        assert "from engine" not in src and "import engine" not in src


def test_profiler_tick_returns_at_once_and_runs_one_at_a_time(monkeypatch):
    import scanner as sc

    class Fake:
        is_scanning = True
    monkeypatch.setattr(sc, "scanner", Fake)
    monkeypatch.setenv("DATA_ENGINE_PROFILE", "1")
    store.set_meta("engine_scan_profile", [])
    t0 = time.monotonic()
    assert prof.tick() is True and prof.tick() is False           # 掃描中只有一份在取樣，排程工作不等它
    assert time.monotonic() - t0 < 0.5
    time.sleep(0.3)
    Fake.is_scanning = False
    for _ in range(50):
        if store.get_meta("engine_scan_profile"):
            break
        time.sleep(0.05)
    assert store.get_meta("engine_scan_profile")[0]["samples"] >= 1
    assert prof.tick() is False                                   # 沒有掃描就不取樣
