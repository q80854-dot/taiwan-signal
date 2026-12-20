"""2026-12-20 外部工程審查：背景回測工作流程（app 這一側）B01～B06。

· B01：結果寫入失敗＝工作失敗；進度與結果都帶 run_id，讀取 API 只在兩者 run_id 一致時才回「完成」；上一個成功報告標「上次成功」。
· B02：區分 insufficient_data／partial／failed／ok_no_trades／ok；回測函式回 {"error": ...} 時狀態不可是 done。
· B03：完整股票池來源回空陣列時不可改跑台灣 50，回報「來源無資料」並記錄請求範圍與實際範圍。
· B04：先在鎖內取得工作權再啟動執行緒；10 個並行請求只建立一個同類工作；啟動失敗釋放。
· B05：進度固定 requested／processed／succeeded／insufficient／failed／skipped，完成時分母不縮小。
· B06：報表標頭（run_id、code_sha、config_hash、data_snapshot_id、universe_asof、cost_version、execution_version、cut_off、result_schema），
  缺的一律 "unknown"，不用現在的設定回填舊報告。
全部離線：回測函式以替身取代，資料庫是測試用暫存 SQLite（conftest）。
"""
import threading
import time
import uuid

import pytest

import app as A
import backtester
import members
from state_store import store

H = {"X-TS": "1"}
_KEYS = ("full_backtest_progress", "full_backtest_result", "portfolio_backtest_progress", "portfolio_backtest_result")


@pytest.fixture(autouse=True)
def _clean():
    for k in _KEYS:
        store.delete_meta(k)
    A._full_backtest_running.clear()
    A._portfolio_backtest_running.clear()
    yield
    for k in _KEYS:
        store.delete_meta(k)
    A._full_backtest_running.clear()
    A._portfolio_backtest_running.clear()


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    A._RATE.clear()
    c = A.app.test_client()
    _login(c)
    return c


def _login(c, email="owner-default@example.test"):
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


@pytest.fixture()
def alerts(monkeypatch):
    out = []

    def _fake(key, message, level="error", ttl_sec=1800, private=False, release_on_fail=False):
        out.append({"key": key, "message": message, "private": private})
        return True
    monkeypatch.setattr(A, "_alert_once", _fake)
    return out


def _full_result(marker, n=5, trades=3):
    return {"total": n, "marker": marker, "n_trades_total": trades, "overall_win_rate": 50.0,
            "completed_at": "2026-12-20T06:00:00+00:00", "leaderboard": [], "details": []}


def _fake_full(marker, n=5, trades=3, coverage=None, requested=None, calls=None):
    def run(tickers=None, min_score=65.0, progress_cb=None, **kw):
        if calls is not None:
            calls.append(tickers)
        req = requested if requested is not None else n
        for i in range(req):
            if progress_cb:
                progress_cb(i + 1, req, f"T{i}.TW")
        r = _full_result(marker, n, trades)
        if coverage is not None:
            r["coverage"] = coverage
        return r
    return run


# ───────────────────────── B01 ─────────────────────────
def test_full_result_write_failure_not_done(monkeypatch, cl, alerts):
    """先存 A 成功報告；B 運算正常回傳 5 檔，但結果保存失敗、進度可寫 → B 未成功，A 只可標「上次成功」，忙碌旗標釋放。"""
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("A"))
    A._run_full_backtest_bg(65.0)
    a = cl.get("/api/backtest/full/result").get_json()
    assert a["result"]["marker"] == "A"
    a_run = a["progress"].get("run_id")
    assert a_run and a["result"].get("run_id") == a_run          # A：進度與結果是同一輪

    real_set = store.set_meta

    def _set(key, value):
        if key == "full_backtest_result":
            return False                                             # 結果寫入失敗（不寫入）
        return real_set(key, value)

    def _set_many(items):
        if "full_backtest_result" in items:
            return False
        return all(real_set(k, v) for k, v in items.items())
    monkeypatch.setattr(store, "set_meta", _set)
    monkeypatch.setattr(store, "set_meta_many", _set_many, raising=False)
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("B"))
    A._run_full_backtest_bg(65.0)

    b = cl.get("/api/backtest/full/result").get_json()
    p = b["progress"]
    assert p["status"] != "done", p                                  # 舊版：done 5/5（結果其實是 A）
    assert p.get("outcome") == "failed"
    assert p.get("run_id") and p["run_id"] != a_run
    assert b["result"] is None                                       # 不可把 A 當成 B 的完成結果
    assert b["last_success"]["marker"] == "A" and b["last_success"]["run_id"] == a_run
    assert not A._full_backtest_running.is_set()                     # 忙碌旗標已釋放
    assert len(alerts) == 1 and alerts[0]["private"] is True         # 只通知站主本人
    assert "寫入" in alerts[0]["message"]


def test_progress_write_also_fails_still_reports_failure(monkeypatch, cl, alerts):
    """結果與「失敗狀態」都寫不進去：同程序的讀取 API 仍不可回完成，且站主有告警。"""
    real_set = store.set_meta
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("B"))
    state = {"fail": False}

    def _set(key, value):
        if state["fail"] and key.startswith("full_backtest_"):
            return False
        return real_set(key, value)
    monkeypatch.setattr(store, "set_meta", _set)
    monkeypatch.setattr(store, "set_meta_many", lambda items: False, raising=False)

    def run(tickers=None, min_score=65.0, progress_cb=None, **kw):
        progress_cb(1, 1, "T0.TW")
        state["fail"] = True                                         # 執行中途資料庫開始拒寫
        return _full_result("B", 1)
    monkeypatch.setattr(backtester, "run_full_backtest_tw", run)
    A._run_full_backtest_bg(65.0)
    b = cl.get("/api/backtest/full/result").get_json()
    assert b["progress"]["status"] != "done" and b["progress"]["status"] != "running"
    assert b["result"] is None
    assert alerts and all(x["private"] for x in alerts)


def test_read_api_requires_matching_run_id(cl):
    """進度 done 但結果的 run_id 不同（或結果缺 run_id）：不回「完成」，結果只當上次成功。"""
    store.set_meta("full_backtest_result", dict(_full_result("old"), run_id="r-old"))
    store.set_meta("full_backtest_progress", {"status": "done", "run_id": "r-new", "done": 5, "total": 5})
    b = cl.get("/api/backtest/full/result").get_json()
    assert b["result"] is None and b["last_success"]["run_id"] == "r-old"
    assert b["state"] != "done"
    # 舊版存檔：兩邊都沒有 run_id → 無從確認是同一輪，只能當「上次成功」，run_id 標 unknown
    store.set_meta("full_backtest_result", _full_result("legacy"))
    store.set_meta("full_backtest_progress", {"status": "done", "done": 5, "total": 5})
    b = cl.get("/api/backtest/full/result").get_json()
    assert b["result"] is None and b["last_success"]["marker"] == "legacy"
    assert b["last_success"]["run_id"] == "unknown"


# ───────────────────────── B02 ─────────────────────────
@pytest.mark.parametrize("ret,outcome", [
    ({"error": "資料不足以進行組合級回測"}, "insufficient_data"),
    ({"error": "來源無資料：歷史成分股 0 檔"}, "insufficient_data"),
    ({"error": "計算失敗"}, "failed"),
])
def test_portfolio_error_is_not_done(monkeypatch, cl, alerts, ret, outcome):
    store.set_meta("portfolio_backtest_result", {"n_tickers": 3, "n_trades": 2, "marker": "A", "run_id": "r-a",
                                                 "completed_at": "2026-12-19T06:00:00+00:00"})
    monkeypatch.setattr(backtester, "portfolio_backtest_tw", lambda **kw: dict(ret))
    A._run_portfolio_backtest_bg(65.0)
    b = cl.get("/api/backtest/portfolio/result").get_json()
    assert b["progress"]["status"] != "done", b["progress"]          # 舊版：done 0/0
    assert b["progress"]["outcome"] == outcome
    assert ret["error"] in b["progress"]["error"]
    assert b["result"] is None and b["last_success"]["marker"] == "A"   # 錯誤不覆蓋上一個成功報告
    assert not A._portfolio_backtest_running.is_set()


def test_portfolio_ok_no_trades_and_partial(monkeypatch, cl):
    monkeypatch.setattr(backtester, "portfolio_backtest_tw",
                        lambda **kw: {"n_tickers": 3, "n_trades": 0, "universe_requested": 3, "universe_no_data": []})
    A._run_portfolio_backtest_bg(65.0)
    b = cl.get("/api/backtest/portfolio/result").get_json()
    assert b["progress"]["status"] == "done" and b["progress"]["outcome"] == "ok_no_trades"
    assert b["result"]["n_trades"] == 0 and b["state"] == "done"

    cov = {"requested": 3, "processed": 3, "succeeded": 2, "insufficient": 0, "failed": 1, "skipped": 0,
           "items": [{"ticker": "C.TW", "status": "failed", "reason": "抓取逾時"}]}
    monkeypatch.setattr(backtester, "portfolio_backtest_tw",
                        lambda **kw: {"n_tickers": 2, "n_trades": 4, "coverage": cov})
    A._run_portfolio_backtest_bg(65.0)
    b = cl.get("/api/backtest/portfolio/result").get_json()
    assert b["progress"]["outcome"] == "partial" and b["result"]["n_trades"] == 4


def test_full_zero_valid_is_insufficient(monkeypatch, cl):
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("Z", n=0, trades=0, requested=4))
    A._run_full_backtest_bg(65.0)
    p = cl.get("/api/backtest/full/result").get_json()["progress"]
    assert p["status"] != "done" and p["outcome"] in ("insufficient_data", "failed")


# ───────────────────────── B03 ─────────────────────────
def test_full_universe_empty_source_does_not_fall_back_to_tw50(monkeypatch, cl):
    import stock_universe
    calls = []
    monkeypatch.setattr(stock_universe, "build_universe", lambda *a, **k: [])
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("X", calls=calls))
    A._run_full_backtest_bg(65.0, "full")
    assert calls == []                                               # 舊版：tickers=[] → 改跑台灣 50
    p = cl.get("/api/backtest/full/result").get_json()["progress"]
    assert p["status"] != "done" and p["outcome"] == "insufficient_data"
    assert "來源無資料" in p["error"]
    assert p["universe_requested"] == "full" and p["requested"] == 0


def test_full_universe_none_and_one(monkeypatch, cl):
    import stock_universe
    calls = []
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("X", n=1, calls=calls))
    A._run_full_backtest_bg(65.0)                                    # tw50：None 交給回測函式取預設
    monkeypatch.setattr(stock_universe, "build_universe", lambda *a, **k: [{"ticker": "2330.TW"}])
    A._run_full_backtest_bg(65.0, "full")
    assert calls == [None, ["2330.TW"]]
    b = cl.get("/api/backtest/full/result").get_json()
    assert b["progress"]["universe_requested"] == "full" and b["progress"]["requested"] == 1
    assert b["result"]["universe_actual_count"] == 1


# ───────────────────────── B04 ─────────────────────────
def test_ten_concurrent_run_requests_create_one_job(monkeypatch):
    """10 個並行請求：只啟動一個同類工作，其他回 already_running 與同一個 run_id。"""
    started, gate = [], threading.Event()

    def _bg(*a, **k):
        started.append(k.get("run_id"))
        gate.wait(5)
    monkeypatch.setattr(A, "_run_full_backtest_bg", _bg)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    A._RATE.clear()
    clients = []
    for _ in range(10):
        c = A.app.test_client()
        _login(c)
        clients.append(c)
    bar = threading.Barrier(10)
    out = [None] * 10

    def _hit(i):
        bar.wait(5)
        out[i] = clients[i].post("/api/backtest/full/run", headers=H).get_json()
    ts = [threading.Thread(target=_hit, args=(i,)) for i in range(10)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    time.sleep(0.2)
    try:
        st = [o["status"] for o in out]
        assert st.count("started") == 1, st                          # 舊版：路由先查旗標、背景才設 → 多個 started
        assert len(started) == 1
        rid = next(o["run_id"] for o in out if o["status"] == "started")
        assert all(o.get("run_id") == rid for o in out if o["status"] == "already_running")
    finally:
        gate.set()
        A._full_backtest_running.clear()


def test_thread_start_failure_releases_claim(monkeypatch, cl):
    class _Boom:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(A.threading, "Thread", _Boom)
    r = cl.post("/api/backtest/portfolio/run", headers=H)
    assert r.status_code >= 500
    monkeypatch.undo()
    assert not A._portfolio_backtest_running.is_set()


def test_claim_is_atomic_under_threads():
    res = []
    bar = threading.Barrier(10)

    def _c():
        bar.wait(5)
        res.append(A._bt_try_claim("portfolio"))
    ts = [threading.Thread(target=_c) for _ in range(10)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(5)
    try:
        assert sum(1 for ok, _ in res if ok) == 1
        assert len({rid for _, rid in res}) == 1
    finally:
        A._bt_release("portfolio", res[0][1])
    assert not A._portfolio_backtest_running.is_set()


# ───────────────────────── B05 ─────────────────────────
def test_progress_denominator_fixed_with_coverage(monkeypatch, cl):
    cov = {"requested": 10, "processed": 10, "succeeded": 7, "insufficient": 2, "failed": 1, "skipped": 0,
           "items": [{"ticker": "A.TW", "status": "insufficient", "reason": "日線不足 60 根"},
                     {"ticker": "B.TW", "status": "insufficient", "reason": "日線不足 60 根"},
                     {"ticker": "C.TW", "status": "failed", "reason": "抓取逾時"}]
           + [{"ticker": f"OK{i}.TW", "status": "ok", "reason": ""} for i in range(7)]}
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("C", n=7, coverage=cov, requested=10))
    A._run_full_backtest_bg(65.0)
    p = cl.get("/api/backtest/full/result").get_json()["progress"]
    assert (p["requested"], p["processed"], p["succeeded"], p["insufficient"], p["failed"], p["skipped"]) == (10, 10, 7, 2, 1, 0)
    assert p["done"] == 10 and p["total"] == 10                     # 舊版：完成時 done/total 縮成 7/7
    assert p["outcome"] == "partial"
    bad = {x["ticker"]: x for x in p["items"]}
    assert set(bad) == {"A.TW", "B.TW", "C.TW"} and bad["C.TW"]["reason"] == "抓取逾時"


def test_progress_denominator_fixed_without_coverage(monkeypatch, cl):
    """回測引擎還沒有 coverage（舊版）：分母用進度回呼看到的總數，缺的分類標 None，不猜。"""
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("C", n=7, requested=10))
    A._run_full_backtest_bg(65.0)
    p = cl.get("/api/backtest/full/result").get_json()["progress"]
    assert p["requested"] == 10 and p["processed"] == 10 and p["succeeded"] == 7
    assert p["done"] == 10 and p["total"] == 10
    assert p["insufficient"] is None and p["failed"] is None and p["unclassified"] == 3
    assert p["outcome"] == "partial"


def test_frontend_shows_coverage_and_last_success():
    from tests._appsrc import dashboard_part
    js = dashboard_part("34-radar-market.js")
    assert "b7Cov" in js and "有效" in js and "缺資料" in js and "失敗" in js
    assert "上次成功" in js
    assert "_error" not in js


# ───────────────────────── B06 ─────────────────────────
_HDR = ("run_id", "code_sha", "config_hash", "data_snapshot_id", "universe_asof", "cost_version",
        "execution_version", "cut_off", "result_schema")


def test_report_header_fields(monkeypatch, cl):
    import costs
    import execution
    import strategy_version
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc123def4567890")
    monkeypatch.setattr(costs, "COST_VERSION", "cost-t1", raising=False)
    monkeypatch.delattr(execution, "EXECUTION_VERSION", raising=False)
    monkeypatch.delattr(backtester, "RESULT_SCHEMA", raising=False)
    monkeypatch.setattr(backtester, "portfolio_backtest_tw",
                        lambda **kw: {"n_tickers": 2, "n_trades": 1, "dates": ["2026-12-17", "2026-12-18"]})
    A._run_portfolio_backtest_bg(65.0)
    b = cl.get("/api/backtest/portfolio/result").get_json()
    h = b["result"]["report_header"]
    assert set(_HDR) <= set(h)
    assert h["run_id"] == b["progress"]["run_id"] == b["result"]["run_id"]
    assert h["code_sha"] == "abc123def4567890"
    assert h["config_hash"] == strategy_version.config_hash()[:12]
    assert h["cost_version"] == "cost-t1"
    assert h["execution_version"] == "unknown" and h["result_schema"] == "unknown"
    assert h["data_snapshot_id"] == "unknown"
    assert h["cut_off"] == "2026-12-18"


def test_report_header_unknown_without_env(monkeypatch, cl):
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    monkeypatch.setattr(backtester, "run_full_backtest_tw", _fake_full("H"))
    A._run_full_backtest_bg(65.0)
    h = cl.get("/api/backtest/full/result").get_json()["result"]["report_header"]
    assert h["code_sha"] == "unknown" and h["universe_asof"] == "unknown"


def test_legacy_report_header_not_backfilled(cl):
    """舊報告沒有標頭：讀取時一律 unknown，不可用現在的 config_hash／commit 回填。"""
    store.set_meta("portfolio_backtest_result", {"n_tickers": 2, "n_trades": 1})
    store.set_meta("portfolio_backtest_progress", {"status": "done", "done": 2, "total": 2})
    b = cl.get("/api/backtest/portfolio/result").get_json()
    h = b["last_success"]["report_header"]
    assert all(h[k] == "unknown" for k in _HDR), h


# ───────────────────────── U03 後半 ─────────────────────────
def test_frontend_trade_list_shows_recent_of_total():
    from tests._appsrc import dashboard_part
    js = dashboard_part("34-radar-market.js")
    assert "筆／共" in js


def test_frontend_coverage_text_renders(tmp_path):
    """用 node 實際執行前端的 b7Cov／b7Rec：「處理 10/10，有效 7，缺資料 2，失敗 1」、引擎沒回報的分類顯示「—」。"""
    import json
    import shutil
    import subprocess
    from tests._appsrc import dashboard_part
    node = shutil.which("node")
    if not node:
        pytest.skip("沒有 node，無法執行前端片段")
    js = dashboard_part("34-radar-market.js")
    seg = js[js.index("const B7OC="):js.index("function b7Draw(){")]
    cases = [{"status": "done", "requested": 10, "processed": 10, "succeeded": 7, "insufficient": 2, "failed": 1, "skipped": 0},
             {"status": "done", "requested": 10, "processed": 10, "succeeded": 7, "insufficient": None, "failed": None,
              "skipped": None, "unclassified": 3}]
    prog = ("global.v5E=s=>String(s??'');global.b7Tpe=s=>'';\n" + seg.replace("\nconst ", "\nvar ").replace("const B7OC", "var B7OC", 1)
            + f"\nconsole.log(JSON.stringify([{json.dumps(cases)}.map(b7Cov), b7Rec(30,42), b7Rec(12,12)]));")
    f = tmp_path / "t.js"
    f.write_text(prog, encoding="utf-8")
    out = json.loads(subprocess.run([node, str(f)], capture_output=True, text=True, timeout=30, check=True).stdout)
    assert out[0] == ["處理 10/10，有效 7，缺資料 2，失敗 1", "處理 10/10，有效 7，缺資料 —，失敗 —，未分類 3"]
    assert out[1] == "最近 30 筆／共 42 筆" and out[2] == "共 12 筆"
