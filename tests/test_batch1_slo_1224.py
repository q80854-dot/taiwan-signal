"""2026-12-24 第一批（站主「Start batch 1」，依《量化策略驗收規格與開發路線圖》02 節 P0 重現案例）：

1. 推播接受率：判定用原始計數 100×接受 ≥ 98×分母，不先捨入。48／49 未達、49／50 達、50／51 達。
2. 首頁 API：任一支樣本足夠且超標＝未達；六支各滿 20 次且都不超標才可判達成。
3. 定案準時：精確到秒，08:57:59 準時、08:58:00 不準時；舊紀錄（沒有首次成功時間）另列「準時未知」，
   現行口徑照算成功，但只要視窗內還有這種日子就不可判「達成」。
4. 定案起算日：取定案自己最早的紀錄日，不取整張 job_runs 表（別的排程較早的列不會讓定案多算未成功日）。
只改維運中心的判定與顯示，不碰策略、選股、風控。
"""
from datetime import date, datetime, timedelta, timezone

import pytest

TPE = timezone(timedelta(hours=8))


def _weekdays_back(end: date, n: int):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def _trading(dt):
    return dt.weekday() < 5


# ───────────── 1. 推播：整數比較 ─────────────
@pytest.mark.parametrize("acc,den,want", [(48, 49, "missed"), (49, 50, "met"), (50, 51, "met"),
                                          (97, 99, "missed"), (98, 100, "met"), (29, 30, "missed")])
def test_push_boundary_uses_raw_counts(monkeypatch, acc, den, want):
    import delivery
    import ops_center as oc
    rounded = round(acc / den * 100, 1)
    monkeypatch.setattr(delivery, "ledger_summary",
                        lambda **k: {"accepted": acc, "denominator": den, "accept_rate": rounded, "pending": 0})
    r = oc.slo_push(datetime(2026, 12, 24, 10, 0, tzinfo=TPE))
    if den < oc.SLO_PUSH_MIN_N:
        assert r["status"] == "insufficient"
        return
    assert r["status"] == want, (acc, den, r)
    assert r["value"] <= acc / den * 100                 # 顯示值不高於實際
    if want == "missed":
        assert r["value"] < oc.SLO_PUSH_TARGET_PCT       # 不會出現「98.0%」卻未達成


def test_ratio_helpers():
    import ops_center as oc
    assert not oc._ratio_meets(48, 49, 98.0) and oc._ratio_meets(49, 50, 98.0) and oc._ratio_meets(50, 51, 98.0)
    assert oc._ratio_meets(30, 30, 99.0) and not oc._ratio_meets(29, 30, 99.0)
    assert not oc._ratio_meets(0, 0, 98.0)
    assert oc._pct_floor(48, 49) == 97.9 and oc._pct_floor(29, 30) == 96.6 and oc._pct_floor(1, 1) == 100.0
    assert oc._pct_floor(1, 0) is None


# ───────────── 2. 首頁 API：六支都要夠樣本 ─────────────
def _perf(routes):
    return {"since": "2026-12-24 14:30:00", "routes": routes}


def test_home_api_one_route_is_not_enough():
    import ops_center as oc
    r = oc.slo_home_api(_perf({"/api/state": {"n": 100, "p95_ms": 1200}}))
    assert r["status"] == "insufficient" and r["routes_judged"] == 1 and len(r["routes_short"]) == 5


def test_home_api_all_six_ok_is_met_and_any_over_is_missed():
    import ops_center as oc
    six = {k: {"n": 20, "p95_ms": 900} for k in oc.HOME_API_ROUTES}
    assert oc.slo_home_api(_perf(six))["status"] == "met"
    five = dict(six)
    five.pop("/api/taifex")
    assert oc.slo_home_api(_perf(five))["status"] == "insufficient"
    # 只有一支夠樣本但它超標 → 直接未達成（不必等其他支）
    r = oc.slo_home_api(_perf({"/api/market": {"n": 25, "p95_ms": 3500}}))
    assert r["status"] == "missed" and r["value"] == 3500 and "/api/market" in r["value_text"]
    # 夠樣本的都沒超標，樣本不夠的那支 p95 很高 → 不判未達成（樣本太少的 p95 不可靠），也不判達成
    r = oc.slo_home_api(_perf(dict(five, **{"/api/taifex": {"n": 3, "p95_ms": 9000}})))
    assert r["status"] == "insufficient"


# ───────────── 3. 定案：秒級截止、準時未知 ─────────────
def _final(now, rows, first):
    import ops_center as oc
    return oc.slo_final(now, history_fn=lambda s, u: {"rows": rows, "first_date": first}, trading_fn=_trading)


def test_final_deadline_is_to_the_second():
    import ops_center as oc
    assert oc._on_time("2026-12-23T08:57:59+08:00", "2026-12-23", "08:58")
    assert not oc._on_time("2026-12-23T08:58:00+08:00", "2026-12-23", "08:58")
    assert not oc._on_time("2026-12-23T08:58:59+08:00", "2026-12-23", "08:58")       # 12/22 版判為準時
    assert oc._on_time("2026-12-23T00:57:59+00:00", "2026-12-23", "08:58")            # UTC 換算成台北
    assert not oc._on_time("2026-12-22T08:20:00+08:00", "2026-12-23", "08:58")       # 不在當天
    assert not oc._on_time("壞資料", "2026-12-23", "08:58")

    now = datetime(2026, 12, 24, 10, 0, tzinfo=TPE)
    days = _weekdays_back(now.date(), 40)
    rows = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days}
    rows[days[4].isoformat()] = {"result": "ok", "first_ok_at": f"{days[4].isoformat()}T08:58:30+08:00"}
    r = _final(now, rows, days[-1].isoformat())
    assert r["status"] == "missed" and days[4].isoformat() in r["value_text"]


def test_final_unknown_time_cannot_be_met():
    now = datetime(2026, 12, 24, 10, 0, tzinfo=TPE)
    days = _weekdays_back(now.date(), 40)
    rows = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days}
    for d in days[25:]:                                   # 視窗最舊的 5 天是舊紀錄
        rows[d.isoformat()] = {"result": "ok", "first_ok_at": None}
    r = _final(now, rows, days[-1].isoformat())
    assert r["value"] == 100.0 and r["strict_value"] == 83.3 and r["unknown_time_days"] == 5
    assert r["status"] == "insufficient" and "準時未知" in r["reason"]
    assert "嚴格口徑" in r["value_text"]

    # 30 天全部有時間且準時 → 達成，沒有嚴格口徑附註
    rows2 = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days}
    r = _final(now, rows2, days[-1].isoformat())
    assert r["status"] == "met" and r["unknown_time_days"] == 0 and "嚴格口徑" not in r["value_text"]

    # 現行口徑本身就未達 → 未達成（不因準時未知而變成「資料不足」）
    rows[days[1].isoformat()] = {"result": "failed"}
    assert _final(now, rows, days[-1].isoformat())["status"] == "missed"


# ───────────── 4. 起算日：只看定案自己的紀錄 ─────────────
def test_history_first_date_is_per_job():
    import jobrun
    from state_store import store
    jobrun.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM job_runs WHERE occ_date LIKE '2098-%'")
        conn.execute("INSERT INTO job_runs (occ_date, job, result, attempts) VALUES (?,?,?,?)",
                     ("2098-01-02", "close_scan", "ok", 1))
        conn.execute("INSERT INTO job_runs (occ_date, job, result, first_ok_at, attempts) VALUES (?,?,?,?,?)",
                     ("2098-01-06", "final", "ok", "2098-01-06T08:21:00+08:00", 1))
    try:
        h = jobrun.history("final", "2098-01-01", "2098-01-31", ensure=False)
        # 表裡更早的列（2098-01-02 的 close_scan 或其他測試留下的）不影響定案的起算日
        with store._conn() as conn:
            want = dict(conn.execute("SELECT MIN(occ_date) AS d FROM job_runs WHERE job='final'").fetchone())["d"]
        assert h["first_date"] == want
        with store._conn() as conn:
            others = dict(conn.execute("SELECT MIN(occ_date) AS d FROM job_runs WHERE job='close_scan'").fetchone())["d"]
        assert others <= "2098-01-02"
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM job_runs WHERE occ_date LIKE '2098-%'")


def test_final_days_before_first_record_are_not_failures():
    now = datetime(2026, 12, 24, 10, 0, tzinfo=TPE)
    days = _weekdays_back(now.date(), 40)
    rows = {d.isoformat(): {"result": "ok", "first_ok_at": f"{d.isoformat()}T08:25:00+08:00"} for d in days[:16]}
    # 定案自己第一筆是 days[15]：之前的日子不算未成功 → 16 天全成功、資料不足（不是未達成）
    r = _final(now, rows, days[15].isoformat())
    assert r["n"] == 16 and r["status"] == "insufficient" and r["value"] == 100.0
    # 若起算日被別的排程提早兩天，就會多兩個「未成功」→ 這正是 12/24 修正要避免的情況
    r = _final(now, rows, days[17].isoformat())
    assert r["n"] == 18 and r["status"] == "missed"


# ───────────── 5. 首頁 API 延遲跨部署累計 ─────────────
class _FakeStore:
    def __init__(self):
        self.meta = {}

    def set_meta(self, k, v):
        import json
        self.meta[k] = json.loads(json.dumps(v))
        return True

    def list_meta_prefix(self, p):
        return ("ok", {k: v for k, v in self.meta.items() if k.startswith(p)})

    def prune_meta_prefix(self, p, d):
        return 0


@pytest.fixture
def mw(monkeypatch):
    import mem_watch
    monkeypatch.setattr(mem_watch, "_daily", {})
    monkeypatch.setattr(mem_watch, "_perf", {})
    monkeypatch.setattr(mem_watch, "_http", {})          # 12/31：每日請求數也會一起存，別的測試留下的要清掉
    return mem_watch


def test_perf_history_merges_processes_and_days(mw, monkeypatch):
    st = _FakeStore()
    t0 = datetime(2026, 12, 23, 10, 0, tzinfo=TPE).timestamp()
    for _ in range(30):
        mw._perf_add("/api/state", 400, "2xx", now=t0)
    mw._perf_add("/api/instrument/<code>", 9000, "2xx", now=t0)          # 非首頁 API 不存
    assert mw.flush_daily(st) == 1
    # 模擬重新部署：換一個程序，記憶體歸零，再累積 30 次較慢的請求
    monkeypatch.setattr(mw, "_PROC_ID", "new-proc")
    monkeypatch.setattr(mw, "_daily", {})
    t1 = datetime(2026, 12, 24, 10, 0, tzinfo=TPE).timestamp()
    for _ in range(30):
        mw._perf_add("/api/state", 2500, "2xx", now=t1)
    h = mw.perf_history(30, now=datetime(2026, 12, 24, 12, 0, tzinfo=TPE), store=st)
    s = h["routes"]["/api/state"]
    assert s["n"] == 60 and s["p50_ms"] == 500 and s["p95_ms"] == 2500      # 兩個程序相加；bucket 上界
    assert "/api/instrument/<code>" not in h["routes"] and h["n_days"] == 2 and h["since"] == "2026-12-23"
    # 自己這個程序的資料只算一次（寫進 meta 之後再讀也不重複）
    mw.flush_daily(st)
    assert mw.perf_history(30, now=datetime(2026, 12, 24, 12, 0, tzinfo=TPE), store=st)["routes"]["/api/state"]["n"] == 60
    # 超過 30 天的紀錄不算
    h = mw.perf_history(1, now=datetime(2026, 12, 24, 12, 0, tzinfo=TPE), store=st)
    assert h["routes"]["/api/state"]["n"] == 30


def test_perf_history_skips_foreign_bounds_and_db_error(mw):
    st = _FakeStore()
    st.meta["perf_day:2026-12-24:x"] = {"date": "2026-12-24", "proc": "x", "bounds_ms": [1, 2],
                                        "routes": {"/api/state": {"n": 5, "b": [5, 0, 0], "max": 1, "sum": 5}}}
    assert mw.perf_history(30, now=datetime(2026, 12, 24, 12, 0, tzinfo=TPE), store=st)["routes"] == {}

    class Bad(_FakeStore):
        def list_meta_prefix(self, p):
            return ("error", {})
    with pytest.raises(RuntimeError):
        mw.perf_history(30, store=Bad())


def test_persist_routes_match_home_api_routes():
    import mem_watch
    import ops_center as oc
    assert tuple(mem_watch.PERSIST_ROUTES) == tuple(oc.HOME_API_ROUTES)


def test_slo_home_api_falls_back_when_history_unreadable(monkeypatch):
    import mem_watch
    import ops_center as oc

    def boom(*a, **k):
        raise RuntimeError("db")
    monkeypatch.setattr(mem_watch, "perf_history", boom)
    monkeypatch.setattr(mem_watch, "perf_snapshot", lambda: {"since": "2026-12-24 14:30:00", "routes": {}})
    r = oc.slo_home_api()
    assert r["status"] == "insufficient" and "只有本次啟動後" in r["period"]
    monkeypatch.setattr(mem_watch, "perf_history",
                        lambda d: {"since": "2026-12-01", "n_days": 20,
                                   "routes": {k: {"n": 25, "p95_ms": 800} for k in oc.HOME_API_ROUTES}})
    r = oc.slo_home_api()
    assert r["status"] == "met" and "跨部署" in r["period"] and "2026-12-01" in r["period"]


# ───────────── 6. 資安卡：近期異常與必要控制分開 ─────────────
def _sec(monkeypatch, enabled, fails):
    import admin_auth
    import members
    import ops_center as oc
    monkeypatch.setattr(admin_auth, "fail_summary", lambda: {"enabled": enabled, "recent": 0, "locked": 0,
                                                              "global_locked": False, "window_min": 15})
    monkeypatch.setattr(members, "login_fail_count", lambda h=24: fails)
    c = oc._card("security", "資安中心", "")
    oc.card_security(c, {})
    return c


def test_security_no_anomaly_but_control_off_is_not_ok(monkeypatch):
    c = _sec(monkeypatch, enabled=False, fails=0)
    assert c["anomaly"] == "none" and c["controls_ok"] is False
    assert c["state"] == "warn" and "ADMIN_AUTH_REQUIRED 設成 1" in c["note"]
    assert ["近期異常", "近期沒有異常"] in c["facts"]
    assert ["後台第二層密碼（ADMIN_AUTH_REQUIRED）", "未啟用"] in c["facts"]


def test_security_unverifiable_controls_show_part_not_ok(monkeypatch):
    c = _sec(monkeypatch, enabled=True, fails=0)
    assert c["state"] == "part" and c["controls_ok"] is False      # 兩步驟驗證與 CI 結果站內無法確認
    assert "站內無法確認" in c["note"] and ["必要控制", "1／4 項已確認啟用"] in c["facts"]


def test_security_anomaly_still_warns_and_unreadable_is_unk(monkeypatch):
    import ops_center as oc
    c = _sec(monkeypatch, enabled=True, fails=oc.LOGIN_FAIL_WARN_24H)
    assert c["state"] == "warn" and c["anomaly"] == "warn"
    c = _sec(monkeypatch, enabled=True, fails=None)
    assert c["state"] == "unk" and c["anomaly"] == "unk"


def test_security_all_controls_on_is_ok(monkeypatch):
    import ops_center as oc
    monkeypatch.setattr(oc, "security_controls", lambda: [{"key": "a", "name": "A", "status": "on", "how": ""}])
    c = _sec(monkeypatch, enabled=True, fails=0)
    assert c["state"] == "ok" and c["controls_ok"] is True


# ───────────── 第二批：推播通道健康（參考）、資料品質小樣本與可否使用 ─────────────
def test_channel_health_is_separate_and_does_not_change_card_state(monkeypatch):
    import delivery
    import ops_center as oc
    seen = {}

    def fake(category="signal", since=None, until=None, ensure=True):
        seen["category"] = category
        return {"accepted": 40, "denominator": 44, "accept_rate": 90.9}
    monkeypatch.setattr(delivery, "ledger_summary", fake)
    r = oc.slo_channel(datetime(2026, 12, 24, 10, 0, tzinfo=TPE))
    assert seen["category"] == "report" and r["status"] == "missed" and r["value"] == 90.9
    met = {"key": "a", "name": "A", "target_text": "t", "value": 1, "value_text": "1", "period": "p", "n": 1,
           "n_text": "1", "status": "met", "reason": None}
    monkeypatch.setattr(oc, "slo_items", lambda ctx: [met, met, met])
    c = oc._card("slo", "服務水準目標", "x")
    oc.card_slo(c, {})
    assert c["state"] == "ok" and c["channel"]["status"] == "missed"     # 參考指標未達不影響三項目標的燈號
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: {"accepted": 0, "denominator": 0})
    r = oc.slo_channel()
    assert r["status"] == "insufficient" and "REPORT_DELIVERY_LEDGER" in r["reason"] and r["value"] is None
    monkeypatch.setattr(delivery, "ledger_summary", lambda **k: {"accepted": 10, "denominator": 10})
    assert oc.slo_channel()["status"] == "insufficient"                   # 少於 20 則不判定


def _data_card(monkeypatch, packs, missing, items=None, down=False):
    import official_pack
    import source_health
    import ops_center as oc
    monkeypatch.setattr(oc, "_freshness_status", lambda ctx: {"items": items or [{"name": "上市日行情", "status": "ok"}]})
    srcs = [{"name": "證交所", "status": "ok"}]
    monkeypatch.setattr(source_health, "snapshot", lambda: {"sources": srcs, "counts": {"ok": 1}})
    monkeypatch.setattr(source_health, "classify_down",
                        lambda sh: {"crit": [{"name": "證交所"}] if down else [], "off": [], "opt": [], "bak": []})
    rate = round(missing / packs * 100, 1) if packs else None
    monkeypatch.setattr(official_pack, "stats", lambda w: {"packs": packs, "packs_with_missing": missing,
                                                           "missing_rate": rate})
    c = oc._card("data", "資料品質", "")
    oc.card_data(c, {})
    return c, dict(c["facts"])


def test_data_gap_small_sample_is_not_a_percentage(monkeypatch):
    c, f = _data_card(monkeypatch, packs=1, missing=0)
    assert f["個股研究資料缺漏"].startswith("0／1 次") and "%" not in f["個股研究資料缺漏"]
    assert c["state"] == "ok"
    c, f = _data_card(monkeypatch, packs=3, missing=2)              # 66% 但樣本太少 → 不亮黃燈
    assert c["state"] == "ok" and "不判斷" in f["個股研究資料缺漏"]
    c, f = _data_card(monkeypatch, packs=40, missing=20)            # 樣本夠、50% → 注意
    assert c["state"] == "warn" and f["個股研究資料缺漏"].startswith("50.0%")


def test_data_usable_summary(monkeypatch):
    c, f = _data_card(monkeypatch, packs=0, missing=0)
    assert f["可否使用"].startswith("可以使用")
    late = [{"name": "上市日行情", "status": "late", "date": "2026-12-22", "expected": "2026-12-23"}]
    c, f = _data_card(monkeypatch, packs=0, missing=0, items=late)
    assert f["可否使用"] == "部分受影響：上市日行情落後"
    c, f = _data_card(monkeypatch, packs=0, missing=0, down=True)
    assert "證交所 中斷" in f["可否使用"] and c["state"] == "fail"
