"""資料成績單與掃描輸入檢查（2026-12-31）：只記錄、只通知；讀不到不當成 0，少一部分要看得出來。"""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from engine import bardiff, inputwatch as iw, score
from engine import store as es
from state_store import store

TPE = timezone(timedelta(hours=8))
NOW = datetime(2027, 1, 4, 16, 36, tzinfo=TPE)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    import fundamentals as f
    import stock_universe as su
    keys = (iw.KEY, bardiff.KEY, "exdiv_last_good:上市", "exdiv_last_good:上櫃", "crawler_speed")
    old = {k: store.get_meta(k) for k in keys}
    for k in keys:
        store.set_meta(k, None)
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    monkeypatch.setattr(f, "_cache", {})
    yield
    for k, v in old.items():
        store.set_meta(k, v)


def _load(monkeypatch, tse=1000, otc=800, rev=1000, val=900, yoy=None):
    import fundamentals as f
    import stock_universe as su
    st = [{"code": str(1000 + i), "market": "TSE"} for i in range(tse)] + [{"code": str(5000 + i), "market": "OTC"} for i in range(otc)]
    monkeypatch.setattr(su, "_raw_mem_cache", {"stocks": st})
    yoy = yoy or {}
    monkeypatch.setattr(f, "_cache", {
        "monthly_revenue": {"data": {**{str(1000 + i): {"yoy_pct": yoy.get(1000 + i, 5.0), "source": "twse_openapi"} for i in range(rev)},
                                     **{str(5000 + i): {"yoy_pct": 5.0, "source": "mops_otc"} for i in range(700)}}},
        "valuation_map": {"data": {**{str(1000 + i): {"pe": 10.0, "source": "twse_web"} for i in range(val)},
                                   **{str(5000 + i): {"pe": 10.0, "source": "tpex_openapi"} for i in range(700)}}}})


def _rows():
    return {(r["k"], r["m"]): r for r in store.get_meta(iw.KEY)["runs"][-1]["rows"]}


def test_partial_quote_file_is_reported(monkeypatch):
    _load(monkeypatch)
    assert iw.run("08:20", NOW) is None                                # 第一次只建立基準
    _load(monkeypatch, tse=400)
    msg = iw.run("16:30", NOW)
    assert "上市日行情：這次 400 檔，平常 1,000 檔" in msg and "沒有被掃描" in msg and "上櫃" not in msg
    assert _rows()[("quote", "上市")]["lost"] == 600
    _load(monkeypatch)
    assert iw.run("18:30", NOW) is None and _rows()[("quote", "上市")]["base"] == 1000      # 恢復後照原本的基準


def test_revenue_loss_counts_companies_that_would_have_been_excluded(monkeypatch):
    _load(monkeypatch, yoy={1900: -45.0, 1901: -60.0, 1001: -50.0})
    iw.run("08:20", NOW)
    _load(monkeypatch, rev=300, yoy={1001: -50.0})
    msg = iw.run("16:30", NOW)
    assert "上市月營收：這次 300 檔，平常 1,000 檔" in msg and "其中 2 檔原本會因月營收年增率過低被排除" in msg


def test_small_changes_and_missing_data_are_silent(monkeypatch):
    _load(monkeypatch)
    iw.run("08:20", NOW)
    _load(monkeypatch, tse=990, rev=950, val=800)
    assert iw.run("16:30", NOW) is None
    import fundamentals as f
    monkeypatch.setattr(f, "_cache", {})                                # 完全沒有月營收：既有告警負責，不當成少一部分
    assert iw.run("18:30", NOW) is None and ("revenue", "上市") not in _rows()


def test_lower_count_becomes_normal_after_several_days(monkeypatch):
    _load(monkeypatch)
    iw.run("08:20", NOW)
    _load(monkeypatch, tse=800)
    said = [bool(iw.run("16:30", NOW + timedelta(days=i))) for i in range(iw.SETTLE_DAYS + 1)]
    assert said == [True] * iw.SETTLE_DAYS + [False]                    # 最後一次通知後改用新的檔數


def test_vanished_exdiv_rows(monkeypatch):
    rows = [{"date": f"2027-01-{d:02d}", "code": str(2000 + d)} for d in range(5, 25)]
    store.set_meta("exdiv_last_good:上市", {"as_of": "2027-01-04", "items": rows})
    assert iw.run("08:20", NOW) is None
    store.set_meta("exdiv_last_good:上市", {"as_of": "2027-01-04", "items": rows[:5]})
    assert "15 筆還沒到期就從名單消失" in iw.run("16:30", NOW)
    store.set_meta("exdiv_last_good:上市", {"as_of": "2027-01-15", "items": rows[11:]})
    assert iw.run("16:30", NOW + timedelta(days=11)) is None            # 已過除權息日的本來就會離開名單
    assert _rows()[("exdiv", "上市")]["lost"] == 0


def test_unreadable_history_is_not_overwritten(monkeypatch):
    _load(monkeypatch)
    iw.run("08:20", NOW)
    before = store.get_meta(iw.KEY)
    with monkeypatch.context() as m:
        m.setattr(store, "read_meta", lambda k: ("error", None))
        _load(monkeypatch, tse=10)
        assert iw.run("16:30", NOW) is None
    assert store.get_meta(iw.KEY) == before


@pytest.fixture
def ledger():
    es.ensure()
    with es._db() as c:
        c.execute("DELETE FROM engine_day")
        c.execute("DELETE FROM engine_change")
    yield
    with es._db() as c:
        c.execute("DELETE FROM engine_day")
        c.execute("DELETE FROM engine_change")


def _day(ds, d, status, exp, miss):
    es.set_day(ds, d, status=status, n_rows=exp, n_expected=exp, n_missing=miss, checked_at="x")


def test_score_adds_up_and_never_rounds_to_100(ledger):
    _day("tse_quote", "2027-01-04", "gaps", 100000, 1)
    _day("inst_tse", "2027-01-04", "complete", 50000, 0)
    _day("otc_quote", "2027-01-04", "error", None, None)
    _day("revenue_tse", "2026-12", "complete", 900, 0)
    store.set_meta(bardiff.KEY, [{"date": "2027-01-04", "by_source": {"yahoo": {"n": 20, "same": 15, "price": 2, "volume": 1, "ex": 1, "scaled": 1}}}])
    s = score.build(NOW + timedelta(days=1))
    d = s["days"][0]
    assert len(s["days"]) == 1 and d["expected"] == 150000 and d["missing"] == 1
    assert d["complete_pct"] == 99.99 and d["sets_bad"] == 1 and s["days_ok"] == 0          # 有一份沒拿齊，不算達標
    assert (d["compared"], d["diff"]) == (18, 2)
    assert d.get("req") is None and d.get("scans") is None                                   # 沒有紀錄就留空，不寫 0


def test_score_today_is_not_judged_and_failure_is_named(ledger, monkeypatch):
    _day("tse_quote", "2027-01-04", "complete", 1000, 0)
    assert score.build(NOW)["days"] == [] and score.log_line(NOW) is None
    monkeypatch.setattr(score, "_bars", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    s = score.build(NOW + timedelta(days=1))
    assert s["failed"] == ["收盤核對"] and s["complete_pct"] == 100.0
    assert "收盤不符 —／—" in score.log_line(NOW + timedelta(days=1))


def test_every_scan_job_checks_inputs_and_failure_is_harmless(monkeypatch):
    import scheduled_jobs as sj
    src = open(sj.__file__, encoding="utf-8").read()
    assert len(re.findall(r"scanner\.run_daily_scan\([^\n]*\)\n        _check_scan_inputs\(", src)) == len(re.findall(r"^        scanner\.run_daily_scan\(", src, re.M)) == 3
    monkeypatch.setattr(iw, "run", lambda slot: (_ for _ in ()).throw(RuntimeError("x")))
    sj._check_scan_inputs("16:30")
    said = []
    monkeypatch.setattr(iw, "run", lambda slot: "少了")
    monkeypatch.setattr(sj, "_alert_once", lambda k, m, *a, **kw: said.append((k, m, kw.get("private"))))
    sj._check_scan_inputs("16:30")
    assert said == [("scan_input_short", "少了", True)]


def test_page_shows_blank_not_zero():
    from tests._appsrc import dashboard_part
    from tests.test_ui_audit_1220_browser import _node
    js = dashboard_part("40f-engine.js")
    fn = js[js.index("const _engP="):js.index("async function fetchEngine")]
    out = _node("const escH=x=>String(x),_engN=v=>v==null?'—':Number(v).toLocaleString();" + fn +
                "const s={target_pct:99.5,need_days:20,n_days:1,days_ok:0,complete_pct:99.99,compared:0,diff:0,days:[{date:'2027-01-04',complete_pct:null,expected:0,missing:0,sets_bad:1,changed:0}]};"
                "console.log(JSON.stringify([_engScore(s),_engInputs({runs:[{at:'2027-01-04T16:36:00',slot:'16:30',rows:[{k:'quote',m:'上市',n:400,base:1000,lost:600,short:true}]}],n_runs:1,short_runs:1})]))")
    out = json.loads(out.stdout)
    assert "<td>—</td><td>—</td><td>1 份</td><td>—</td><td>0</td><td>—</td><td>—</td>" in out[0]
    assert "還沒有核對紀錄" in out[0] and "400 檔，平常 1,000 檔（偏少）" in out[1]


# ---- 網站錯誤率（12/31：目標 0.03% 以下）----
@pytest.fixture
def http(monkeypatch):
    import mem_watch as mw
    monkeypatch.setattr(mw, "_http", {})
    monkeypatch.setattr(mw, "_daily", {})
    st, rows = store.list_meta_prefix(mw.PERSIST_PREFIX)
    for k in rows:
        store.set_meta(k, {"date": "2000-01-01"})
    return mw


def _flask(mw, monkeypatch):
    from flask import Flask, jsonify
    a = Flask("t")
    a.before_request(mw.before_request)
    a.after_request(mw.note_response)
    a.teardown_request(lambda e: mw.after_request("x", e))
    a.add_url_rule("/healthz", "h", lambda: "ok")
    a.add_url_rule("/api/ok/<c>", "o", lambda c: "ok")
    a.add_url_rule("/api/bad/<c>", "b", lambda c: 1 / 0)
    a.add_url_rule("/api/wait", "w", lambda: (jsonify({"code": "load_pending"}), 503))
    return a.test_client()


def test_errors_are_counted_by_route_template_without_paths(http, monkeypatch, caplog):
    c = _flask(http, monkeypatch)
    with caplog.at_level("WARNING"):
        [c.get("/healthz") for _ in range(5)]
        [c.get("/api/ok/2330") for _ in range(3)]
        c.get("/api/bad/2330?q=secret")
        c.get("/api/wait")
        c.get("/api/wait", headers={http.RETRY_HEADER: "1"})
    d = list(http._http.values())[0]
    assert (d["n"], d["err"], d["retry"], d["retry_err"]) == (6, 3, 1, 1)              # 健康檢查不算
    assert d["by"] == {"/api/bad/<c>|500": 1, "/api/wait|503（資料準備中）": 2}
    txt = " ".join(r.getMessage() for r in caplog.records if "伺服器錯誤" in r.getMessage())
    assert "/api/bad/<c>" in txt and "2330" not in txt and "secret" not in txt and "自動再試後仍失敗" in txt


def test_error_rate_survives_restart_and_needs_enough_requests(http, monkeypatch):
    t = NOW.timestamp()
    [http._http_add("/api/ok", "2xx", 200, 12, False, t) for _ in range(5)]
    http._http_add("/api/x", "5xx", 500, 900, False, t)
    assert http.flush_daily(store) == 1
    monkeypatch.setattr(http, "_http", {})
    monkeypatch.setattr(http, "_PROC_ID", "another-process")
    http._http_add("/api/ok", "2xx", 200, 12, False, t)
    w = score.web(NOW)
    assert (w["n"], w["err"], w["pct"]) == (7, 1, 14.29) and not w["enough"] and not w["ok"]
    monkeypatch.setattr(score, "ERR_MIN_N", 5)
    assert not score.web(NOW)["ok"]
    monkeypatch.setattr(http, "_http", {"2027-01-04": {**http._new_http(), "n": 9994, "err": 2}})
    w = score.web(NOW)
    assert w["n"] == 10000 and w["err"] == 3 and w["pct"] == 0.03 and w["ok"]           # 剛好 0.03% 算達標
    monkeypatch.setattr(http, "_http", {"2027-01-04": {**http._new_http(), "n": 9994, "err": 3}})
    assert score.web(NOW)["pct"] == 0.04 and not score.web(NOW)["ok"]


def test_error_rate_unreadable_is_not_zero(http, monkeypatch):
    from engine import report
    monkeypatch.setattr(store, "list_meta_prefix", lambda p: ("error", {}))
    assert report._safe(score.web) == {"error": True}


def test_item_success_counts_backup_as_success(ledger, monkeypatch):
    from crawler import speed
    monkeypatch.setattr(speed, "table", lambda: {"2027-01-04": {"a|main": {"n": 3, "ok": 0, "bad": 3}, "a|backup": {"n": 1, "ok": 1, "bad": 0}, "b|main": {"n": 2, "ok": 0, "bad": 2}}})
    _day("tse_quote", "2027-01-04", "complete", 1000, 0)
    s = score.build(NOW + timedelta(days=1))
    assert (s["items"], s["items_ok"], s["items_pct"]) == (2, 1, 50.0) and s["days"][0]["items_bad"] == ["b"]


def test_browser_retries_reads_once_only():
    """502、資料準備中、斷線：讀取自動再試一次；寫入、較重的端點、其他錯誤不重送。"""
    from tests._appsrc import dashboard_part
    from tests.test_ui_audit_1220_browser import _node
    js = dashboard_part("30-core.js")
    js = js[js.index("(function(){"):js.index("/* 12/28 載入速度")]
    out = _node("""
const log=[];let plan=[];globalThis.document={hidden:false};globalThis.window=globalThis;
Object.defineProperty(globalThis,'navigator',{value:{onLine:true},configurable:true});
const st=globalThis.setTimeout;globalThis.setTimeout=(f,ms)=>ms>=10000?0:st(f,1);
globalThis.fetch=(u,o)=>{const p=plan.shift()||[200];log.push([(o&&o.method)||'GET',!!(o&&o.headers&&o.headers.get&&o.headers.get('X-Auto-Retry'))]);
  return p[0]==='net'?Promise.reject(new TypeError('x')):Promise.resolve({status:p[0],headers:new Headers(p[1]||{}),json:()=>Promise.resolve({})});};
""" + js + """
(async()=>{const out={};const run=async(k,p,u,o)=>{log.length=0;plan=p;let s;try{s=(await fetch(u,o)).status}catch(e){s='throw'}out[k]=[s,log.map(x=>x[1])];};
await run('gw',[[502],[200]],'/api/state');await run('wait',[[503,{'Retry-After':'2'}],[200]],'/api/market');await run('net',[['net'],[200]],'/api/state');
await run('twice',[[502],[502],[200]],'/api/state');await run('plain503',[[503],[200]],'/api/state');await run('e500',[[500],[200]],'/api/state');
await run('post',[[502],[200]],'/api/x',{method:'POST'});await run('heavy',[[502],[200]],'/api/backtest');console.log(JSON.stringify(out));process.exit(0);})();""")
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r == {"gw": [200, [False, True]], "wait": [200, [False, True]], "net": [200, [False, True]], "twice": [502, [False, True]],
                 "plain503": [503, [False]], "e500": [500, [False]], "post": [502, [False]], "heavy": [502, [False]]}
