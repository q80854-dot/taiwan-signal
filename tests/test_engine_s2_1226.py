"""資料引擎階段 2：原始檔保存、版本差異、應有清單、唯讀盤點。全部離線；欄位格式取自 2026-12-24 官方回應。"""
import json
import threading
import time
from datetime import date, datetime, timedelta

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
    store.set_meta("engine_scan_profile", [])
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


def test_raw_full_in_uses_recent_growth_only(monkeypatch):
    from datetime import timedelta
    import realtime
    now = datetime(2026, 12, 28, 22, 0, tzinfo=observe._TPE)
    monkeypatch.setattr(realtime, "now_tpe", lambda: now)
    observe.capture(DS, D, "1750", NIGHT, resp(t86(A)))
    observe.capture(DS, D, "2250", NIGHT, resp(t86(B)))
    with es._db() as c:
        c.execute("UPDATE engine_raw SET stored=20000000, created_at=?", ((now - timedelta(days=4)).isoformat(),))
    used = es.raw_usage_mb()
    assert es.raw_full_in(used + 100) is None                                        # 紀錄不滿 5 天：不推估
    with es._db() as c:
        c.execute("UPDATE engine_raw SET created_at=?", ((now - timedelta(days=10)).isoformat(),))
    assert es.raw_full_in(used + 100) == round(100 / (used / 10))
    assert es.raw_full_in(used) is None                                              # 已滿
    with es._db() as c:
        c.execute("UPDATE engine_raw SET created_at=?", ((now - timedelta(days=30)).isoformat(),))
    assert es.raw_full_in(used + 100) is None                                        # 最近沒有新增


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


def test_run_slot_retries_failed_once_but_never_a_refused_host():
    seen = []

    def f(name, url):
        seen.append(url)
        kind = "network" if "tpex.org.tw" in url else "blocked" if "taifex" in url else "http"
        raise transport.FetchError(kind, "x")
    r = observe.run_slot("2250", NIGHT, f, gap=0)
    n = {h: [u for u in seen if h in u] for h in ("tpex.org.tw", "taifex", "twse.com.tw")}
    assert len(n["taifex"]) == 1                                                     # 被拒絕就停手
    for h in ("tpex.org.tw", "twse.com.tw"):
        assert n[h] and all(seen.count(u) == 2 for u in n[h])                       # 每份只補一次
    assert len({x["dataset"] for x in r["results"]}) == len(r["results"]) and any(x.get("retried") for x in r["results"])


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
        assert d.rule in ("universe", "subset", "filing", "roster", "grid", "sum", "present") and d.url.startswith("https://")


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


def test_bar_detail_lists_bad_bars_and_explains_non_trading_days():
    def put(t, d, o, h, l, cl, v, src="yahoo"):
        c.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,open,high,low,close,volume,source) VALUES(?,'daily',?,?,?,?,?,?,?)",
                  (t, d, o, h, l, cl, v, src))
    with store._conn() as c:
        for t in ("1101.TW", "1102.TW", "1103.TW", "1104.TWO"):
            put(t, "2026-12-24", 10, 11, 9, 10, 500)
        put("1101.TW", "2026-12-26", 10, 11, 9, 10, 500)          # 週六：和前一個交易日完全相同
        put("1102.TW", "2026-12-26", 10, 10, 10, 10, 0)           # 沒有成交量
        put("1103.TW", "2026-12-26", 12, 13, 11, 12, 900)         # 都不同
        put("1105.TW", "2026-12-23", 10, 9, 11, None, -1)
    before = _dump_bars()
    r = audit.bar_detail()
    x, = r["off"]
    assert (x["date"], x["weekday"], x["n"]) == ("2026-12-26", 5, 3) and r["off_total"] == 3 and r["off_days"] == 1
    assert x["kinds"] == {"same_prev": 1, "same_next": 0, "flat": 1, "other": 1} == r["kinds"] and x["examples"] == ["1103"]
    b, = r["bad"]
    assert b["code"] == "1105" and set(b["why"]) == {"最高價低於最低價", "開盤價在高低價之外", "價格缺值", "成交量為負或缺值"}
    assert not r["bad_more"] and audit.bar_detail(limit=0)["bad_more"]
    assert _dump_bars() == before                                 # 只讀


def _dump_bars():
    with store._conn() as c:
        return [tuple(r) for r in c.execute("SELECT * FROM ohlcv_bars ORDER BY ticker, bar_date").fetchall()]


def test_bad_why_agrees_with_sql():
    """逐根說明的判斷要和計數用的 SQL 完全一致，否則站主看到的明細和總數對不起來。"""
    import itertools
    vals = [(o, h, l, cl, v) for o, h, l, cl in itertools.product((None, 0, 5, 10), repeat=4) for v in (None, -1, 0)]
    with store._conn() as c:
        for i, x in enumerate(vals):
            c.execute("INSERT INTO ohlcv_bars(ticker,tf_key,bar_date,open,high,low,close,volume) VALUES(?,'daily','2026-12-24',?,?,?,?,?)", (f"T{i:04d}", *x))
        for name, w in audit.BAR_RULES.items():
            sql = {r["ticker"] for r in c.execute(f"SELECT ticker FROM ohlcv_bars WHERE {w}").fetchall()}
            mine = {f"T{i:04d}" for i, x in enumerate(vals) if name in audit._bad_why(dict(zip(("open", "high", "low", "close", "volume"), x)))}
            assert sql == mine, name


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


def test_profiler_ticks_do_not_flood_the_log():
    import logging
    job = lambda i: type("Job", (), {"id": i})()
    rec = lambda lv, j: logging.LogRecord("apscheduler.executors.default", lv, "", 0, 'Job "%s"', (j,), None)
    assert prof.quiet(rec(logging.INFO, job("data_engine_prof"))) is False
    assert prof.quiet(rec(logging.ERROR, job("data_engine_prof"))) is True
    assert prof.quiet(rec(logging.INFO, job("daily_scan"))) is True


# ── 站主頁面彙整 ──
def test_owner_report_summarises_without_inventing(monkeypatch):
    from engine import report
    monkeypatch.setattr(observe, "companies", lambda m, d: [expect.Company(c, "2000-01-01") for c in ("2330", "2317", "6674")])
    monkeypatch.setattr(observe, "suspended", lambda m, d: {"2317"})
    observe.capture(catalog.get("tse_quote"), D, "2250", NIGHT, resp(quotes(["2330", "0050"])))
    observe.capture(catalog.get("inst_tse"), D, "2250", NIGHT, resp(t86([("2330", "台積電", "1000", "0", "1000")])))
    observe.capture(catalog.get("inst_tse"), D, "0720", NEXT, resp(t86([("2330", "台積電", "9000", "0", "9000")])))
    s = report.summary()
    by = {d["key"]: d for d in s["datasets"]}
    q = by["tse_quote"]["last"]
    assert q["status"] == "gaps" and q["missing"] == ["6674"] and q["n_missing"] == 1 and q["explained"] == {"停止交易": 1}
    assert by["inst_tse"]["last"]["versions"] == 2 and by["margin_tse"]["last"] is None
    assert [c["item"] for c in s["changes"]] == ["2330"] and s["changes"][0]["name"] == "三大法人買賣超（上市）"
    assert s["audit"] is None and s["profile"] is None              # 還沒跑就是空的，不給 0
    json.dumps(s)


def test_owner_report_audit_counts_and_unknown_parts():
    from engine import report
    store.set_meta(audit.META, {"local": {"bars": {"total": 10, "distinct_bad": 2, "rules": {"a": 2}}, "close": {"error": "X"}}})
    a = report.audit(store.get_meta(audit.META, None))
    assert a["bars"]["distinct_bad"] == 2 and a["close"]["missing_total"] is None and a["close"]["error"] == "X" and a["inst"] is None
    s = {"local": {}, "inst": [{"date": "2026-12-23", "error": "timeout"}, {"date": "2026-12-23", "missing": ["1"], "extra": [], "changed": []},
                               {"date": "2026-12-22", "error": "timeout"}, {"date": "2026-12-21", "missing": [], "extra": [], "changed": []}],
         "inst_scope": [None, {"shadow_rows": 3, "shadow_closed": 1, "signals": 0}]}
    i = report.audit(s)["inst"]
    assert (i["compared"], i["failed"], i["days_affected"], i["missing"]) == (2, 1, 1, 1)     # 後來補比到的那天不算失敗
    assert i["scope"] == {"shadow_rows": 3, "shadow_closed": 1, "signals": 0} and report.audit(s)["bars"] is None


def test_audit_separates_rounding_from_real_differences(caplog):
    from engine import report
    ch = lambda c, a, b: {"code": c, "db": a, "official": b}
    det = [{"date": "2026-10-01", "missing": [], "extra": [], "changed": [ch("1", [1, 0, -1], [2, 0, -2]), ch("2", [5, 0, 5], [9, 0, 9])]},
           {"date": "2026-11-02", "missing": ["7", "8", "9"], "extra": [], "changed": []}, {"date": "2026-11-03", "error": "timeout"}]
    i = report.audit({"local": {}, "inst": det})["inst"]
    assert (i["changed"], i["near"], i["real"]) == (2, 1, 1)
    assert i["top"] == [{"date": "2026-11-02", "missing": 3, "real": 0}, {"date": "2026-10-01", "missing": 0, "real": 1}]
    store.set_meta(audit.META, {"local": {"x": 1}, "inst": det, "inst_done": True, "done": "t"})       # 已完成的也補整理一次
    assert audit.step()["inst_brief"]["near"] == 1 and store.get_meta(audit.META, None)["inst_brief"]["real"] == 1
    store.set_meta(audit.META, {})


def test_owner_panel_is_owner_only():
    import assets
    from tests._appsrc import dashboard_part
    html = dashboard_part("20e-body-diag-members.html")
    assert 'id="eng-box"' in html and 'id="eng-box"' not in assets.strip_owner_only(html)


# ── 沒有公司名冊的資料：前幾天、固定組合、合計 ──
def _P(rows, **kw):
    return parse.Parsed("2026-12-24", rows, kw.pop("n_raw", len(rows)), 0, kw.pop("declared", None))


def test_roster_lists_disappeared_codes_and_explains_no_quote():
    j = expect.judge_roster
    p = _P({"2330": {}, "2317": {}})
    assert j(p, None, None, None).status == "unverified"                                # 第一次沒得比，不當成齊
    assert j(p, {"2330", "2317"}, set(), {"2330", "2317"}).status == "complete"
    v = j(p, {"2330", "2317", "1101", "9999", "6674"}, {"6674"}, {"2330", "2317", "1101", "6674"})
    assert v.status == "gaps" and v.missing == ["1101"] and v.persistent == ["6674"] and list(v.explained.values()) == [["9999"]]
    assert j(_P({"2330": {}}, declared=2), {"2330"}, set(), None).status == "partial"


def test_grid_needs_every_member_and_ignores_expired_months():
    j, m = expect.judge_grid, ("0", "1")
    full = _P({"TX|202701|0": {}, "TX|202701|1": {}})
    assert j(full, m, {"TX|202612|0", "TX|202612|1"}).status == "complete"               # 到期月份下架不算缺
    v = j(_P({"TX|202701|0": {}}), m, {"TX|202701|0", "TE|202701|0"})
    assert v.status == "gaps" and v.missing == ["TX|202701|1", "TE"]


def test_sum_checks_official_total():
    m = ("甲", "乙", "合計")
    r = lambda a, b, t: _P({k: {"0": k, "1": v} for k, v in zip(m, (a, b, t))})
    assert expect.judge_sum(r("1,000", "-200", "800"), m).status == "complete"
    assert expect.judge_sum(r("1,000", "-200", "801"), m).status == "partial"
    assert expect.judge_sum(r("1,000", "--", "800"), m).status == "partial"
    assert expect.judge_sum(_P({"甲": {"0": "甲", "1": "1"}}), m).missing == ["乙", "合計"]


def test_roster_uses_last_five_days(monkeypatch):
    monkeypatch.setattr(observe, "_quote_codes", lambda m, d: None)
    ds = catalog.get("margin_otc")
    b = lambda codes, d: json.dumps([{"Date": f"11512{d}", "SecuritiesCompanyCode": c, "CompanyName": c} for c in codes]).encode()
    got = []
    for d, codes in ((21, ["1", "2"]), (22, ["1"]), (23, ["1"]), (24, ["1", "2"])):
        got.append(observe.capture(ds, date(2026, 12, d), "2250", datetime(2026, 12, d, 22, 50, tzinfo=observe._TPE), resp(b(codes, d), ds.key))["status"])
    assert got == ["unverified", "gaps", "gaps", "complete"]
    assert es.day(ds.key, "2026-12-23")["detail"]["persistent"] == ["2"]


def test_capture_time_is_when_it_arrived_and_versions_recover(monkeypatch):
    """1/1 審查：擷取時間是收完的時間；擷取紀錄存了、帳本沒寫成功，下一次版本數要算得回來。"""
    clock = [100.0]
    monkeypatch.setattr(observe.time, "monotonic", lambda: clock[0])
    real = observe.store.set_day

    def slow(name, url):
        clock[0] += 40
        return resp(t86(A))(name, url)
    monkeypatch.setattr(observe.store, "set_day", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db")))
    with pytest.raises(RuntimeError):
        observe.capture(DS, D, "2250", NIGHT, slow)
    start, got = NIGHT.isoformat(timespec="seconds"), (NIGHT + timedelta(seconds=40)).isoformat(timespec="seconds")
    assert not observe.store.captures(DS.key, D.isoformat(), start) and observe.store.captures(DS.key, D.isoformat(), got)
    monkeypatch.setattr(observe.store, "set_day", real)
    assert observe.capture(DS, D, "0720", NEXT, resp(t86(A)))["versions"] == 1
