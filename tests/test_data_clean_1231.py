"""資料乾淨度（2026-12-31，crawler/clean.py、crawler/shapes.py）：六項檢查各自的通過、有疑問、未核對；沒做的不算通過。全部離線。"""
import json
import time

import pytest

from crawler import clean, registry, shapes, tally

DAY = 86400.0
NOW = 1_800_000_000.0


class Store:
    def __init__(self):
        self.m, self.read, self.write = {}, True, True

    def read_meta(self, k):
        return ("error", None) if not self.read else ("ok", json.loads(json.dumps(self.m[k]))) if k in self.m else ("missing", None)

    def get_meta(self, k, d=None):
        return self.m.get(k, d)

    def set_meta(self, k, v):
        if self.write:
            self.m[k] = json.loads(json.dumps(v))
        return self.write


@pytest.fixture
def st(monkeypatch):
    import state_store
    s = Store()
    monkeypatch.setattr(state_store, "store", s)
    shapes.reset()
    yield s
    shapes.reset()


class Resp:
    def __init__(self, b):
        self.content = b if isinstance(b, bytes) else json.dumps(b, ensure_ascii=False).encode()


# ── ① 來源 ──
def test_source():
    it, f = registry.get("inst"), clean.source
    ok = {"at": NOW - 60, "src": "twse_t86", "st": "ok"}
    assert f(it, [ok], NOW - DAY)["st"] == "pass"
    assert f(it, [ok, {"at": NOW, "src": "twse_t86", "st": "blocked"}], NOW - DAY)["st"] == "warn"
    assert f(it, [ok, {"at": NOW, "src": "twse_t86", "st": "empty"}], NOW - DAY)["st"] == "pass"
    assert f(it, [{"at": NOW, "src": "finmind_inst", "st": "ok"}], NOW - DAY)["st"] == "warn"               # 目前用備援
    assert f(it, [], NOW - DAY)["st"] == f(it, [ok], NOW)["st"] == "skip"                                     # 沒有紀錄、紀錄太舊
    assert f(registry.get("vix"), [{"at": NOW, "src": "yahoo_vix", "st": "ok"}], NOW - DAY)["st"] == "skip"     # 主要來源本來就不是官方
    assert f(registry.get("holidays"), [{"at": NOW, "src": "static_holiday", "st": "ok"}], NOW - DAY)["st"] == "skip"
    assert f(it, [{"at": NOW, "src": "somewhere_else", "st": "ok"}], NOW - DAY)["st"] == "skip"               # 沒登錄的來源不算數


# ── ② 資料日 ──
def test_date():
    f = clean.data_date
    assert f({"status": "ok", "date": "2027-01-04"}, [], [])["st"] == "pass"
    assert f({"status": "late", "date": "2027-01-04", "expected": "2027-01-05"}, [], [])["st"] == "none"
    assert f({"status": "abnormal", "date": "2099-01-04"}, [], [])["st"] == "warn"
    assert f({"status": "unknown", "date": "2027-01-04"}, [], [])["st"] == "skip"
    assert f({"status": None}, [], [])["st"] == "skip"
    chk = lambda s: [{"check": "資料日期", "status": s, "detail": "x"}]                                        # noqa: E731
    assert [f({"status": None}, [], chk(s))["st"] for s in ("pass", "fail", "skip")] == ["pass", "warn", "skip"]
    assert f({"status": None}, [{"name": "集保", "date": "2027-01-02"}], [])["st"] == "pass"


# ── ③ 到齊 ──
def test_full():
    e = lambda st, miss=0: {"name": "甲", "date": "2027-01-04", "status": st, "miss": miss, "note": ""}       # noqa: E731
    f = clean.full
    assert f([e("complete")])["st"] == "pass" and f([])["st"] == f([e("unverified")])["st"] == "skip"
    r = f([e("complete"), e("gaps", 3)])
    assert r["st"] == "warn" and "少 3 筆" in r["why"]
    assert f([e("complete"), e("unverified")])["st"] == "skip"                                                # 有一半沒核對，不算通過


# ── ④ 欄位 ──
def test_fields_from_json_table_and_csv():
    f = shapes.fields
    assert f(b'[{"b":1,"a":2},{"b":1') == ["a", "b"]
    assert f(json.dumps({"stat": "OK", "title": "x", "fields": ["代號", "名稱<br>", "115年12月30日餘額"], "data": []}, ensure_ascii=False).encode()) \
        == ["代號", "名稱", "#年#月#日餘額"]
    assert f("資料日期,證券代號,人數\r\n20270104,2330,1".encode("utf-8-sig")) == f("資料日期,證券代號,人數\n1,2,3".encode("cp950")) == ["資料日期", "證券代號", "人數"]
    for bad in (b"", b"<html><body>a,b,c</body>", b"PK\0\0", b"[]", b"[1,2]", b"{\"stat\":\"no\"}", b"2027,1.5,3", b"a,b", b'[{"a":'):
        assert f(bad) is None, bad


def _see(rows, url="https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"):
    tally.seen(url, True, 100.0, 200, resp=Resp(rows))
    shapes.flush(force=True)


def test_shape_learns_then_reports_then_accepts(st, monkeypatch):
    day = {"i": 0}
    monkeypatch.setattr(shapes.time, "gmtime", lambda t=0: time.struct_time((2027, 1, 4 + day["i"], 0, 0, 0, 0, 1, 0)))
    j = lambda: shapes.judge("tse_quote", shapes.table(), "2027-01-01")                                       # noqa: E731
    assert j()["st"] == "skip"
    _see([{"Code": "1", "Close": "2"}])
    assert j()["st"] == "skip" and "第一次" in j()["why"]
    day["i"] = 1
    _see([{"Close": "2", "Code": "1"}])                                                                       # 鍵的順序不同不算變
    assert j()["st"] == "pass"
    for i in range(2, 6):
        day["i"] = i
        _see([{"Code": "1", "ClosingPrice": "2"}])
        r = j()
        assert r["st"] == "warn" and "多了 ClosingPrice" in r["why"] and "少了 Close" in r["why"], i
    day["i"] = 6
    _see([{"Code": "1", "ClosingPrice": "2"}])
    assert j()["st"] == "pass"
    k = next(iter(st.m[shapes.META]))
    assert st.m[shapes.META][k]["was"]["del"] == ["Close"] and "2330" not in json.dumps(st.m)
    assert shapes.judge("tse_quote", shapes.table(), "2027-02-01")["st"] == "skip"                            # 太久沒看到


def test_shape_back_to_normal_clears(st, monkeypatch):
    a, b = ["x", "y"], ["x", "z"]
    r = shapes.merge(shapes.merge(None, a, "2027-01-04"), b, "2027-01-05")
    assert r["new"]["days"] == ["2027-01-05"] and "new" not in shapes.merge(r, a, "2027-01-06")
    assert shapes.text({"f": ["a", "b"], "new": {"f": ["b", "a"]}}) == "欄位順序不同"


def test_shape_never_overwrites_when_database_is_down(st):
    _see([{"Code": "1", "Close": "2"}])
    keep = json.dumps(st.m)
    st.read = False
    _see([{"Code": "1"}])
    assert json.dumps(st.m) == keep and shapes._pend and shapes.judge("tse_quote", shapes.table(), "2000-01-01")["st"] == "skip"
    st.read = True
    shapes.flush(force=True)
    assert not shapes._pend and "new" in next(iter(st.m[shapes.META].values()))


def test_shape_ignores_third_party_hot_and_never_raises(st):
    shapes.note("inst", "finmind_inst", "https://api.finmindtrade.com/api/v4/data", Resp([{"a": 1}]))
    tally.seen("https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_2330.tw", True, 10.0, 200, resp=Resp([{"a": 1}]))
    tally.seen("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", False, 10.0, 500, resp=None)

    class Boom:
        @property
        def content(self):
            raise RuntimeError
    shapes.note("tse_quote", "twse_openapi", "https://openapi.twse.com.tw/v1/x", Boom())
    assert not shapes._pend


# ── ⑤ 內容 ⑥ 兩處一致 ──
def test_value():
    c = lambda n, s: {"check": n, "status": s, "detail": "d"}                                                 # noqa: E731
    f = clean.value
    assert f([c("檔數", "pass")], [], [])["st"] == "pass" and f([c("檔數", "pass"), c("金額範圍", "fail")], [], [])["st"] == "warn"
    assert f([], [], [])["st"] == f([c("檔數", "skip")], [], [])["st"] == "skip"
    assert f([c("資料日期", "fail"), c("抓取耗時（和過去比）", "warn")], [], [])["st"] == "skip"                 # 這兩種不屬於內容
    assert f([], [{"name": "甲", "rules": "gaps"}], [])["st"] == "warn" and f([], [{"name": "甲", "rules": "complete"}], [])["st"] == "pass"


def test_cross():
    r = clean._r
    assert clean.cross([])["st"] == "skip" and clean.cross([r("skip", "a")])["st"] == "skip"
    assert clean.cross([r("pass", "a"), r("skip", "b")])["st"] == "pass" and clean.cross([r("pass", "a"), r("warn", "b")])["st"] == "warn"


# ── 結論 ──
def test_verdict_never_calls_unchecked_clean():
    ck = lambda *s: {str(i): {"st": x} for i, x in enumerate(s)}                                              # noqa: E731
    assert clean.verdict(ck(*["pass"] * 6)) == "clean"
    assert clean.verdict(ck(*["pass"] * 5, "skip")) == "partial"
    assert clean.verdict(ck(*["pass"] * 5, "none")) == "missing" and clean.verdict(ck("warn", "none")) == "doubt"


def test_board_puts_it_together(st, monkeypatch):
    monkeypatch.setattr(clean, "_engine", lambda today: {"inst": [{"name": "法人", "date": "2027-01-14", "status": "complete", "miss": 0, "note": "",
                                                                   "rules": "complete"}]})
    st.m["cross_check"] = {"at": NOW - 100, "rows": [{"key": "inst", "name": "三者相加", "n_bad": 0, "skip": "", "checked": 900}]}
    st.m[shapes.META] = {"inst|twse_t86|/fund/T86": {"f": ["a"], "since": "2027-01-01", "last": "2027-01-15"}}
    rows = [{"key": k, "name": registry.get(k)["name"], "status": "ok" if k == "inst" else None, "date": "2027-01-14", "checks": [],
             "_recent": [{"at": NOW - 60, "src": "twse_t86", "st": "ok"}] if k == "inst" else []} for k in registry.keys()]
    b = clean.board(rows, {}, None, NOW)
    r = {x["key"]: x for x in b["rows"]}
    assert r["inst"]["state"] == "clean" and [c["key"] for c in r["inst"]["checks"]] == [k for k, _n in clean.CHECKS], r["inst"]
    assert len(b["rows"]) == len(registry.ITEMS) and sum(b["counts"].values()) == len(b["rows"])
    assert all(x["state"] == "partial" for k, x in r.items() if k != "inst")                                  # 沒有紀錄的一律是尚未核對
    b = clean.board(rows, {"inst": {"date": "2027-01-14", "status": "fail"}}, {"checked": 100, "diff": 2}, NOW)
    r = {x["key"]: x for x in b["rows"]}
    assert r["inst"]["state"] == r["ohlcv"]["state"] == "doubt" and b["rows"][0]["state"] == "doubt"


def test_board_survives_broken_records(st, monkeypatch):
    def boom(*a):
        raise RuntimeError
    monkeypatch.setattr(clean, "_engine", boom)
    monkeypatch.setattr(clean, "_elsewhere", boom)
    st.read = False
    b = clean.board([{"key": "inst", "name": "x", "status": None, "checks": [], "_recent": []}], {}, None, NOW)
    assert b["rows"][0]["state"] == "partial" and b["rows"][0]["n_pass"] == 0


def test_real_database_and_snapshot():
    """用真的資料庫（SQLite，Postgres 另外跑）走一次整份快照。"""
    from crawler import monitor, tune
    from engine import store as es
    day = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))
    es.set_day("inst_tse", day, status="complete", n_rows=1, n_expected=1, n_missing=0, detail={"rules": {"status": "complete"}}, checked_at=day)
    got = clean._engine(day)["inst"][0]
    with es._db() as c:
        c.execute("DELETE FROM engine_day WHERE dataset=? AND data_date=?", ("inst_tse", day))
    assert got["status"] == got["rules"] == "complete"
    clean._elsewhere(time.time())
    assert tune.daily() in (True, False)
    tune.set_mode("suggest")
    s = monitor.snapshot()
    json.dumps(s, ensure_ascii=False)
    assert s["tune"]["mode"] == "suggest" and len(s["clean"]["rows"]) == len(registry.ITEMS) and not any("_recent" in i for i in s["items"])
    tune.set_mode("auto")
    assert tune.view()["mode_zh"] == "自動" and len(tune.view()["items"]) == len(tune.PARAMS)


# ── 畫面 ──
def test_panel_is_owner_only():
    import assets
    from tests._appsrc import dashboard_part
    html, js = dashboard_part("20e-body-diag-members.html"), dashboard_part("40n-crawler-tune.js")
    pub = assets.strip_owner_only(html)
    for x in ('id="crw-tune"', 'id="crw-clean"'):
        assert x in html and x not in pub
    assert "crawler/tune" in js and "_crwTune" not in assets.strip_owner_only(js)
    assert "'#crw-panel .crw-chip[data-f]'" in dashboard_part("40b-crawler-grid.js")                          # 資料篩選不會改到模式按鈕的文字


def test_scan_never_reads_these_results():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py", "data_fetcher.py", "realtime.py", "backtester.py", "routes/research.py", "routes/market.py"):
        s = (root / f).read_text(encoding="utf-8")
        assert not any(w in s for w in ("crawler.tune", "crawler.clean", "crawler import tune", "crawler import clean", "engine_tune", "crawler_shapes")), f
