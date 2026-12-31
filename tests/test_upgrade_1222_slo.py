"""2026-12-22 站主核准（「全部授權按你的建議進行」）的三件事：

A. 實驗判定改用多重比較校正（決策項 9）：樣本外原始判定為 supported 者，須在同一 family 內 Holm 校正後
   仍拒絕 H0 才維持 supported；否則改判 not_significant_after_holm，原始判定保留在 oos.verdict_raw。
   不顯著的判定（insufficient、inconclusive…）不變。只影響研究報告，不影響正式訊號。
B. 服務水準目標（決策項 8）：維運中心新增「服務水準目標」卡，三個目標各自顯示目標、目前值、期間、樣本數、
   達成／未達成／資料不足；資料不足不可判為達成，讀不到顯示「—」與原因。
C. 沿用上一份資料（stale）的回應加 X-Data-Stale: 1 標頭，且不進回應快取。
"""
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

TPE = timezone(timedelta(hours=8))


# ═══════════════ A. Holm 校正參與判定 ═══════════════
def _canned(E, oos_by_id):
    """把 report() 會呼叫的三個 evaluate 換成固定結果（不讀資料庫、不跑拔靴）。"""
    def mk(reg, typ=None):
        def ev(exp_id, rows=None):
            e = next(x for x in reg if x["id"] == exp_id)
            meta = {k: v for k, v in e.items() if k != "keep"}
            o = dict(oos_by_id.get(exp_id) or {"verdict": "insufficient", "verdict_note": "樣本外資料不足"})
            out = {"ok": True, **meta, "exploratory": {"verdict": "exploratory_only"}, "oos": o}
            if typ:
                out["type"] = typ
            return out
        return ev
    return mk(E.REGISTRY), mk(E.BLOCKED_REGISTRY, "blocked_rule"), mk(E.ALT_EXIT_REGISTRY, "alt_exit")


def _daily(rep):
    """1/1 起正式判定改在固定時點；每天算的舊判定（含 Holm）移到 oos.daily_rule，這裡驗的是舊規則本身。"""
    out = {}
    for x in rep["experiments"]:
        d = (x.get("oos") or {}).get("daily_rule")
        if d:
            out[x["id"]] = {"id": x["id"], "holm_ref": d["holm_ref"], "oos": d}
    return out


def test_supported_needs_holm_rejection(monkeypatch):
    import experiments as E
    oos = {
        # 強：p≈1e-6，family m=10 第 1 名 α=0.005 → 拒絕，維持 supported
        "E02": {"verdict": "supported", "verdict_note": "原始通過", "diff_kept_minus_baseline": 0.5, "diff_ci95": [0.3, 0.7]},
        # 弱：原始 95% 區間下界 0.051 > 0.05（原規則通過），常態近似 p≈0.0085，第 2 名 α=0.05/9≈0.0056 → 不拒絕
        "E01": {"verdict": "supported", "verdict_note": "原始通過", "diff_kept_minus_baseline": 0.2,
                "diff_ci95": [0.051, 0.349]},
        "E09": {"verdict": "inconclusive", "verdict_note": "跨越", "diff_kept_minus_baseline": 0.01, "diff_ci95": [-0.2, 0.22]},
    }
    ev, evb, eva = _canned(E, oos)
    monkeypatch.setattr(E, "_load_rows", lambda: [])
    monkeypatch.setattr(E, "evaluate", ev)
    monkeypatch.setattr(E, "evaluate_blocked", evb)
    monkeypatch.setattr(E, "evaluate_alt_exit", eva)
    rep = E.report()
    by = _daily(rep)
    assert by["E02"]["holm_ref"]["reject"] is True
    assert by["E02"]["oos"]["verdict"] == "supported" and by["E02"]["oos"]["verdict_raw"] == "supported"
    # 原本通過、校正後不顯著 → 新判定；原始判定另存
    assert by["E01"]["holm_ref"]["reject"] is False
    assert by["E01"]["oos"]["verdict"] == "not_significant_after_holm"
    assert by["E01"]["oos"]["verdict_raw"] == "supported"
    assert "多重比較" in by["E01"]["oos"]["verdict_note"]
    assert by["E01"]["oos"]["verdict_raw_note"] == "原始通過"
    # 不顯著 → 仍不顯著，不變
    assert by["E09"]["oos"]["verdict"] == "inconclusive" and by["E09"]["oos"]["verdict_raw"] == "inconclusive"
    assert by["E03"]["oos"]["verdict"] == "insufficient"
    # 任何維持 supported 的實驗都必須 Holm 拒絕
    for x in by.values():
        if (x.get("oos") or {}).get("verdict") == "supported":
            assert x["holm_ref"]["reject"] is True
    # 規則寫在報告裡
    note = rep["holm_reference"]["note"]
    assert "not_significant_after_holm" in note and "verdict_raw" in note and "supported" in note
    assert rep["decision_rule"].get("not_significant_after_holm")


def test_holm_does_not_upgrade_or_touch_exploratory(monkeypatch):
    """校正只會把 supported 降級，不會把任何判定升級；探索期判定不動。"""
    import experiments as E
    oos = {"E01": {"verdict": "not_supported", "verdict_note": "x", "diff_kept_minus_baseline": -0.5, "diff_ci95": [-0.7, -0.3]},
           "E02": {"verdict": "tail_dependent", "verdict_note": "y", "diff_kept_minus_baseline": 0.6, "diff_ci95": [0.4, 0.8]}}
    ev, evb, eva = _canned(E, oos)
    monkeypatch.setattr(E, "_load_rows", lambda: [])
    monkeypatch.setattr(E, "evaluate", ev)
    monkeypatch.setattr(E, "evaluate_blocked", evb)
    monkeypatch.setattr(E, "evaluate_alt_exit", eva)
    rep = E.report()
    by = _daily(rep)
    assert by["E01"]["oos"]["verdict"] == "not_supported" and by["E01"]["oos"]["verdict_raw"] == "not_supported"
    assert by["E02"]["oos"]["verdict"] == "tail_dependent"
    assert all(x["exploratory"]["verdict"] == "exploratory_only" for x in rep["experiments"] if x["exploratory"])


# ═══════════════ B. 服務水準目標 ═══════════════
def _trading(d):
    return d.weekday() < 5


def _weekdays_back(end, n):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def test_slo_final_met_missed_and_insufficient():
    import ops_center as oc
    now = datetime(2026, 12, 22, 10, 0, tzinfo=TPE)          # 週二 10:00，今天 08:58 已過 → 今天計入
    days = _weekdays_back(now.date(), 40)
    ok_rows = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days}

    def hist(rows, first):
        return lambda since, until: {"rows": rows, "first_date": first}

    r = oc.slo_final(now, history_fn=hist(ok_rows, days[-1].isoformat()), trading_fn=_trading)
    assert r["status"] == "met" and r["value"] == 100.0 and r["n"] == 30
    assert r["period"].startswith(days[29].isoformat()) and days[0].isoformat() in r["period"]

    # 一天沒完成（無紀錄）→ 29/30 < 99% → 未達成
    bad = dict(ok_rows)
    bad.pop(days[3].isoformat())
    r = oc.slo_final(now, history_fn=hist(bad, days[-1].isoformat()), trading_fn=_trading)
    assert r["status"] == "missed" and r["value"] == 96.6      # 29/30＝96.67%，顯示無條件捨去（12/24 第一批）

    # 定案晚於 08:58（開盤前沒好）不算成功
    late = dict(ok_rows)
    late[days[5].isoformat()] = {"result": "ok", "first_ok_at": f"{days[5].isoformat()}T09:10:00+08:00"}
    assert oc.slo_final(now, history_fn=hist(late, days[-1].isoformat()), trading_fn=_trading)["status"] == "missed"

    # 紀錄 10 個交易日前才開始、全部成功 → 資料不足，不可判為達成
    r = oc.slo_final(now, history_fn=hist(ok_rows, days[9].isoformat()), trading_fn=_trading)
    assert r["status"] == "insufficient" and r["n"] == 10 and r["value"] == 100.0 and r["reason"]

    # 樣本不足但已有失敗：30 日內不可能達到 99% → 未達成
    few = {k: v for k, v in ok_rows.items() if k != days[2].isoformat()}
    assert oc.slo_final(now, history_fn=hist(few, days[9].isoformat()), trading_fn=_trading)["status"] == "missed"

    # 讀不到 → unavailable，值為 None
    def boom(since, until):
        raise RuntimeError("db down")
    r = oc.slo_final(now, history_fn=boom, trading_fn=_trading)
    assert r["status"] == "unavailable" and r["value"] is None and r["value_text"] == "—" and r["reason"]


def test_slo_final_excludes_today_before_deadline():
    import ops_center as oc
    now = datetime(2026, 12, 22, 8, 30, tzinfo=TPE)          # 08:58 前：今天還不算
    days = _weekdays_back(now.date(), 40)
    rows = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days[1:]}
    r = oc.slo_final(now, history_fn=lambda s, u: {"rows": rows, "first_date": days[-1].isoformat()}, trading_fn=_trading)
    assert r["status"] == "met" and days[0].isoformat() not in r["period"]


def test_slo_final_reads_job_runs_without_ddl(monkeypatch):
    import jobrun
    import ops_center as oc
    jobrun.ensure_table()
    from state_store import store
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs WHERE occ_date LIKE '2099-%'")
        conn.execute("INSERT INTO job_runs (occ_date, job, result, first_ok_at, attempts) VALUES (?,?,?,?,?)",
                     ("2099-01-05", "final", "ok", "2099-01-05T08:21:00+08:00", 1))
    try:
        monkeypatch.setattr(jobrun, "ensure_table", lambda *a, **k: pytest.fail("維運中心不該建表"))
        h = jobrun.history("final", "2099-01-01", "2099-01-31", ensure=False)
        assert h["rows"]["2099-01-05"]["result"] == "ok" and h["first_date"] <= "2099-01-05"
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM job_runs WHERE occ_date LIKE '2099-%'")


def _perf(routes):
    return {"since": "2026-12-22 14:30:00", "routes": routes}


def test_slo_home_api():
    import ops_center as oc
    assert "/api/state" in oc.HOME_API_ROUTES and "/api/market" in oc.HOME_API_ROUTES
    r = oc.slo_home_api(_perf({}))
    assert r["status"] == "insufficient" and r["value"] is None and "部署後累積中" in r["value_text"]
    six = {k: {"n": 20, "p95_ms": 1000} for k in oc.HOME_API_ROUTES}
    six.update({"/api/state": {"n": 300, "p95_ms": 1500}, "/api/market": {"n": 80, "p95_ms": 3000},
                "/api/instrument/<code>": {"n": 999, "p95_ms": 20000}})                      # 非首頁 API 不計
    r = oc.slo_home_api(_perf(six))
    assert r["status"] == "met" and r["value"] == 3000 and r["n"] == 300 + 80 + 20 * 4
    # 12/24 第一批：只有兩支夠樣本、其餘四支沒有 → 不可判達成
    r = oc.slo_home_api(_perf({"/api/state": {"n": 300, "p95_ms": 1500}, "/api/market": {"n": 80, "p95_ms": 3000}}))
    assert r["status"] == "insufficient" and r["routes_judged"] == 2 and "/api/taifex" in r["reason"]
    r = oc.slo_home_api(_perf({"/api/state": {"n": 300, "p95_ms": 1500}, "/api/taifex": {"n": 40, "p95_ms": 4000}}))
    assert r["status"] == "missed" and r["value"] == 4000 and "/api/taifex" in r["value_text"]
    r = oc.slo_home_api(_perf({"/api/state": {"n": 30, "p95_ms": 500}}))                     # 樣本太少
    assert r["status"] == "insufficient" and r["value"] == 500


def test_slo_push(monkeypatch):
    import delivery
    import ops_center as oc
    now = datetime(2026, 12, 22, 10, 0, tzinfo=TPE)
    seen = {}

    def fake(category="signal", since=None, until=None, ensure=True):
        seen.update(category=category, since=since, until=until, ensure=ensure)
        return {"accepted": 99, "unknown": 1, "rejected": 0, "pending": 2, "denominator": 100, "accept_rate": 99.0}
    monkeypatch.setattr(delivery, "ledger_summary", fake)
    r = oc.slo_push(now)
    assert seen == {"category": "signal", "since": "2026-11-23", "until": "2026-12-22", "ensure": False}
    assert r["status"] == "met" and r["value"] == 99.0 and r["n"] == 100
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: {"denominator": 100, "accept_rate": 97.0, "accepted": 97})
    assert oc.slo_push(now)["status"] == "missed"
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: {"denominator": 5, "accept_rate": 100.0, "accepted": 5})
    assert oc.slo_push(now)["status"] == "insufficient"
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: {"denominator": 0, "accept_rate": None, "accepted": 0})
    r = oc.slo_push(now)
    assert r["status"] == "insufficient" and r["value"] is None and r["value_text"] == "—"

    def boom(**k):
        raise RuntimeError("no table")
    monkeypatch.setattr(delivery, "ledger_summary", boom)
    r = oc.slo_push(now)
    assert r["status"] == "unavailable" and r["value"] is None and r["reason"]


def test_slo_card_never_green_on_insufficient(monkeypatch):
    import ops_center as oc
    assert "slo" in [k for k, *_ in oc.CARDS]
    met = {"key": "a", "name": "A", "target_text": "t", "value": 1, "value_text": "1", "period": "p", "n": 1,
           "n_text": "1", "status": "met", "reason": None}
    ins = dict(met, key="b", status="insufficient", reason="資料不足")
    mis = dict(met, key="c", status="missed")
    for items, want in (([met, met, met], "ok"), ([met, ins, met], "unk"), ([met, ins, mis], "warn")):
        monkeypatch.setattr(oc, "slo_items", lambda ctx, _i=items: list(_i))
        c = oc._card("slo", "服務水準目標", "x")
        oc.card_slo(c, {})
        assert c["state"] == want, (items, c)
        # 12/24 第二批：第 4 列是參考用的推播通道健康（不影響卡片燈號）
        assert len(c["facts"]) == 4 and all(isinstance(f[1], str) for f in c["facts"])
        assert "參考" in c["facts"][3][0]
        assert c["slo"] == items


def test_slo_card_only_for_owner(monkeypatch):
    import app as A
    import members
    import ops_center
    ops_center.clear_cache()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    c = A.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "member-" + uuid.uuid4().hex[:6] + "@example.com", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    r = c.get("/api/admin/ops")
    assert r.status_code in (401, 403) and b"slo" not in r.data
    ops_center.clear_cache()


# ═══════════════ C. stale 回應標頭 ═══════════════
@pytest.fixture()
def cl(monkeypatch):
    import app as A
    import members
    import req_budget
    monkeypatch.setattr(req_budget, "SCALE", 1.0)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    A.app.config["TESTING"] = True
    A._RESP_CACHE.clear()
    A._VIEW_LAST.pop("regime", None)
    c = A.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "owner-default@example.test", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    yield c
    A._RESP_CACHE.clear()
    A._VIEW_LAST.pop("regime", None)


def _resp_cache_keys_for(A, qualname):
    return [k for k in A._RESP_CACHE if isinstance(k, tuple) and k and k[0][1] == qualname]


def test_stale_response_has_header_and_is_not_cached(cl, monkeypatch):
    import app as A
    import mem_watch
    import regime
    import req_budget
    ev = threading.Event()
    monkeypatch.setattr(regime, "regime_snapshot", lambda *a, **k: (ev.wait(20), {"ok": True, "v": "new"})[1])
    monkeypatch.setattr(A, "_REGIME_WAIT", 0.3)
    at = time.time() - 600                                 # 超過 fresh_ttl（60 秒）、在 stale_max 內
    A._VIEW_LAST["regime"] = (at, {"ok": True, "v": "old"})
    try:
        r = cl.get("/api/regime", headers={"X-TS": "1"})
        assert r.status_code == 200
        j = r.get_json()
        assert j["v"] == "old" and j["stale"] is True
        assert r.headers.get("X-Data-Stale") == "1"
        assert mem_watch._classify(r) == "2xx_stale"
        assert not _resp_cache_keys_for(A, "api_regime"), "沿用舊資料的回應不可進回應快取"
    finally:
        ev.set()
        for _ in range(100):
            if not req_budget.running("regime"):
                break
            time.sleep(0.02)
    # 背景抓好之後：新資料、沒有標頭、可以快取
    r = cl.get("/api/regime", headers={"X-TS": "1"})
    assert r.status_code == 200 and r.get_json()["v"] == "new"
    assert "X-Data-Stale" not in r.headers
    assert _resp_cache_keys_for(A, "api_regime")
    r2 = cl.get("/api/regime", headers={"X-TS": "1"})           # 快取命中也不帶標頭
    assert "X-Data-Stale" not in r2.headers


def test_shared_cache_never_stores_stale_header():
    """縱深防禦：即使某個端點自己設了 X-Data-Stale 卻忘了 _no_resp_cache，共用快取也不把標頭存起來重播。"""
    import app as A
    src = open(A.__file__, encoding="utf-8").read()
    i = src.index("hdr = [(k, v) for k, v in rv.headers.items()")
    assert "x-data-stale" in src[i:i + 300].lower()
