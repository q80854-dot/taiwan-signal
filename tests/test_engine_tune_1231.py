"""抓取時間自動調整（2026-12-31，crawler/tune.py）：樣本不足不變、上下限、一次一項、變差退回、資料庫壞掉用固定值、
掃描資料不會較晚、次數不增加、重啟還原、只給站主。全部離線。"""
from datetime import date, datetime, timedelta

import pytest

import freshness
from crawler import effect, history, learn_store, planner, registry, speed, tune
from engine import client


class Store:
    def __init__(self):
        self.m, self.read, self.write = {}, True, True

    def read_meta(self, k):
        import copy
        if not self.read:
            return "error", None
        return ("ok", copy.deepcopy(self.m[k])) if k in self.m else ("missing", None)

    def get_meta(self, k, d=None):
        return self.m.get(k, d)

    def set_meta(self, k, v):
        import copy
        if self.write:
            self.m[k] = copy.deepcopy(v)
        return self.write


def tdays(start, n):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


DAYS = tdays("2027-03-01", 80)
ROWS, SPEED = {}, {}


@pytest.fixture
def env(monkeypatch):
    import state_store
    s = Store()
    monkeypatch.setattr(state_store, "store", s)
    monkeypatch.delenv("ENGINE_TUNE_OFF", raising=False)
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: False)
    ROWS.clear(); SPEED.clear()
    monkeypatch.setattr(learn_store, "daily", lambda learner, item=None, limit=1500: [dict(r) for r in ROWS.get(item, [])])
    monkeypatch.setattr(history, "daily", lambda item: {r["day"]: {"fail": r.get("fail", 0)} for r in ROWS.get(item, [])})
    monkeypatch.setattr(speed, "table", lambda: SPEED)
    tune.reset()
    yield s
    tune.reset()


def add(item, days, hit, miss=None, tries=0, fail=0):
    ROWS.setdefault(item, []).extend({"day": d, "hit": hit, "miss": miss, "tries": tries, "fail": fail} for d in days)


def run(i, hm="00:20"):
    tune._ran["day"] = None
    return tune.daily(datetime.strptime(f"{DAYS[i]} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=freshness.TZ_TPE))


def v(p):
    tune._mem["at"] = 0.0
    return tune.value(p, tune.PARAMS[p]["fixed"])


# ── 核准範圍 ──
def test_limits_are_frozen():
    assert tune.limits_hash() == tune.EXPECTED_HASH, "調整範圍有變動：要站主核准，並一起更新 EXPECTED_HASH"


def test_params_match_program_constants_and_directions():
    for k, p in tune.PARAMS.items():
        kind, x = k.split(":")
        if kind == "start":
            assert planner._to_min(freshness.fixed_try(x)) == p["fixed"]
            assert registry.get(p["item"])["freshness"] == x
            pub = {a: d for a, _b, _c, d in freshness.DATASETS}[x]
            assert max(p["fixed"], p["to"]) <= planner._to_min(pub)              # 不會晚於表列公布時間
            assert not p["scan"] or p["to"] < p["fixed"]                          # 掃描用的只准提早
        else:
            assert client.HOST_READ[x] == p["fixed"] and p["fixed"] < p["to"] <= 1.5 * p["fixed"] < client.TOTAL
        assert (p["to"] - p["fixed"]) % p["step"] == 0
    assert not any(w in k for k in tune.PARAMS for w in ("mis", "intraday", "order"))
    assert tune.RULES["need"] >= 10 and tune.RULES["judge"] >= 5 and tune.RULES["off"] == 20
    assert not tune.PARAMS["start:foreign_holding"]["scan"]
    for f in ("scanner.py", "signal_engine.py", "risk_manager.py"):              # 延後的那一項，掃描、評分、風控都不用
        s = open(f, encoding="utf-8").read()
        assert "get_foreign_holding" not in s and "crawler" not in s


# ── 樣本不足：和現在完全一樣 ──
def test_nothing_changes_before_enough_samples(env):
    add("margin", DAYS[:9], 1290)
    assert run(9)
    assert env.m[tune.META]["cur"] == {} and v("start:margin") == 1290
    for k in ("margin", "taifex", "foreign_holding", "inst", "foreign", "otc_quote", "tse_quote"):
        assert freshness.first_try(k) == freshness.fixed_try(k)
    now = datetime(2027, 3, 15, 21, 25, tzinfo=freshness.TZ_TPE)
    assert not freshness.early_due({"key": "margin", "status": "ok", "date": "2027-03-12"}, now, lambda d: False)
    assert not any(freshness._paid_back(k, now.replace(hour=23, minute=59)) for k in ("margin", "taifex", "inst", "tse_quote"))


def test_unclear_records_do_not_move(env):
    add("margin", DAYS[:12], 1310, miss=1305)                                     # 試過還沒有：提早沒有用
    run(12)
    assert env.m[tune.META]["cur"] == {} and env.m[tune.META]["todo"] == []


# ── 調整、保留、下一格 ──
def test_moves_one_step_then_keeps_and_continues(env):
    add("margin", DAYS[:10], 1290)
    assert run(10) and v("start:margin") == 1280 and freshness.first_try("margin") == "21:20"
    assert freshness.fixed_try("margin") == "21:30" and "21:30" in effect.setting("window", "margin")      # 不會被當成 PR 部署
    now = datetime(2027, 3, 15, 21, 20, tzinfo=freshness.TZ_TPE)
    it = {"key": "margin", "status": "ok", "date": "2027-03-12"}
    assert freshness.early_due(it, now, lambda d: False) and not freshness.early_due(it, now.replace(minute=15), lambda d: False)
    add("margin", DAYS[10:14], 1280)
    run(14)
    assert not env.m[tune.META]["cur"]["start:margin"]["ok"]                      # 4 天不夠
    add("margin", DAYS[14:15], 1280)
    run(15)
    st = env.m[tune.META]
    assert st["cur"]["start:margin"]["ok"] and st["log"][-1]["result"] == "kept" and "21:20" in st["log"][-1]["effect"]
    add("margin", DAYS[15:20], 1280)
    run(20)
    assert v("start:margin") == 1270 and env.m[tune.META]["cur"]["start:margin"]["back"] == 1280
    add("margin", DAYS[20:25], 1270)
    run(25)
    add("margin", DAYS[25:30], 1270)
    run(30)
    assert v("start:margin") == 1260
    add("margin", DAYS[30:35], 1260)
    run(35)
    add("margin", DAYS[35:60], 1260)
    run(60)
    assert v("start:margin") == 1260                                              # 到上限就停


def test_worse_rolls_back_to_last_good_value_and_pauses(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    add("margin", DAYS[10:20], 1280)
    run(15); run(20)
    assert v("start:margin") == 1270
    add("margin", DAYS[20:25], 1300)                                              # 比較晚才拿到
    run(25)
    st = env.m[tune.META]
    assert v("start:margin") == 1280 and st["log"][-1]["result"] == "rolled" and st["log"][0]["result"] == "kept"
    add("margin", DAYS[25:44], 1280)
    run(44)
    assert v("start:margin") == 1280                                              # 停 20 個交易日
    add("margin", DAYS[44:46], 1280)
    run(46)
    assert v("start:margin") == 1270


def test_more_failures_or_no_gain_also_rolls_back(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    add("margin", DAYS[10:15], 1280, fail=3)
    run(15)
    assert v("start:margin") == 1290 and env.m[tune.META]["off"] == {"start:margin": DAYS[15]}
    ROWS.clear(); env.m.clear()
    add("margin", DAYS[:10], 1290)
    run(10)
    add("margin", DAYS[10:15], 1290, miss=1285)
    run(15)
    assert v("start:margin") == 1290 and "沒有比較好" in env.m[tune.META]["log"][-1]["effect"]


def test_kept_value_is_still_watched(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    add("margin", DAYS[10:15], 1280)
    run(15)
    add("margin", DAYS[15:20], 1310, miss=1305)
    run(20)
    assert v("start:margin") == 1290 and env.m[tune.META]["log"][-1]["result"] == "rolled"


def test_gives_up_when_records_stop(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    run(25)
    assert v("start:margin") == 1280
    run(26)
    assert v("start:margin") == 1290 and "紀錄不足" in env.m[tune.META]["log"][-1]["effect"]


def test_one_at_a_time_and_five_days_apart(env):
    add("margin", DAYS[:10], 1290)
    add("taifex_futures", DAYS[:10], 885)
    run(10)
    assert list(env.m[tune.META]["cur"]) == ["start:margin"]
    add("margin", DAYS[10:15], 1290, miss=1285)
    add("taifex_futures", DAYS[10:20], 885)
    run(15)                                                                       # 今天剛退回一項：不馬上動下一項
    assert env.m[tune.META]["cur"] == {} and [x["param"] for x in env.m[tune.META]["todo"]] == ["start:taifex"]
    run(19)
    assert env.m[tune.META]["cur"] == {}
    run(20)
    assert list(env.m[tune.META]["cur"]) == ["start:taifex"] and v("start:taifex") == 880


def test_delay_only_for_the_item_scans_never_use(env):
    add("foreign_holding", DAYS[:10], 1275, miss=1270, tries=39)
    run(10)
    assert v("start:foreign_holding") == 1140 and freshness.first_try("foreign_holding") == "19:00"
    add("foreign_holding", DAYS[10:15], 1275, miss=1270, tries=27)
    run(15)
    assert env.m[tune.META]["cur"]["start:foreign_holding"]["ok"]
    add("foreign_holding", DAYS[15:20], 1140)                                     # 一開始試就有：可能更早就公布了
    run(20)
    assert v("start:foreign_holding") == 1080


def test_wait_seconds_only_grow_and_only_for_background(env, monkeypatch):
    key = "otc_quote|tpex_openapi"
    for i, d in enumerate(DAYS[:10]):
        SPEED[d] = {key: {"n": 20, "ok": 19, "bad": int(i < 4), "to": int(i < 4), "max": 26000 if i < 3 else 4000}}
    run(10)
    assert v("wait:www.tpex.org.tw") == 35
    k = {"timeout": (5, 10)}
    assert client._patient("www.tpex.org.tw", k, 80)["timeout"] == (5, 35.0)
    assert client._patient("www.tpex.org.tw", k, 20)["timeout"] == (5, 20)       # 總時間上限不變
    assert client._patient("www.twse.com.tw", k, 80)["timeout"] == (5, 10)
    import req_budget
    monkeypatch.setattr(req_budget, "in_request", lambda: True)
    assert client._patient("www.tpex.org.tw", k, 80)["timeout"] == (5, 10)
    monkeypatch.setattr(req_budget, "in_request", lambda: False)
    for d in DAYS[11:16]:
        SPEED[d] = {key: {"n": 20, "ok": 18, "bad": 2, "to": 2, "max": 30000}}
    run(16)
    assert v("wait:www.tpex.org.tw") == 30 and client._patient("www.tpex.org.tw", k, 80)["timeout"] == (5, 30.0)


# ── 出錯一律用固定值 ──
def test_database_trouble_means_fixed_values(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    assert v("start:margin") == 1280
    env.read = False
    assert v("start:margin") == 1290 and tune._mem["v"] is None and not run(11) and tune.view() == {"error": True}
    env.read = True
    assert v("start:margin") == 1280


def test_write_failure_is_not_applied(env):
    add("margin", DAYS[:10], 1290)
    env.write = False
    assert not run(10) and v("start:margin") == 1290
    env.write = True
    assert run(10) and v("start:margin") == 1280


def test_calculation_error_falls_back_until_next_success(env, monkeypatch):
    add("margin", DAYS[:10], 1290)
    run(10)
    with monkeypatch.context() as m:
        m.setattr(learn_store, "daily", lambda *a, **k: 1 / 0)
        assert not run(11) and v("start:margin") == 1290 and tune.view()["bad"]
    assert run(12) and v("start:margin") == 1280


@pytest.mark.parametrize("bad", [1250, 1300, 1285, "1280", None, True, 1280.0])
def test_stored_value_outside_limits_is_ignored(env, bad):
    env.m[tune.META] = {"mode": "auto", "cur": {"start:margin": {"v": bad, "day": DAYS[0], "ok": True, "base": {}}}}
    assert v("start:margin") == 1290


def test_mismatched_constant_means_fixed(env):
    env.m[tune.META] = {"mode": "auto", "cur": {"start:margin": {"v": 1280}}}
    assert tune.value("start:margin", 1290) == 1280 and tune.value("start:margin", 1270) == 1270 and tune.value("start:none", 5) == 5


def test_unknown_calendar_waits(env, monkeypatch):
    add("margin", DAYS[:10], 1290)
    run(10)

    def boom(d):
        raise RuntimeError("calendar")
    monkeypatch.setattr(freshness, "_holiday_strict", boom)
    assert tune._tdays(DAYS[0], DAYS[9]) == 0
    run(40)
    assert v("start:margin") == 1280 and not env.m[tune.META]["cur"]["start:margin"]["ok"]


# ── 開關與還原 ──
def test_modes_env_switch_and_single_reset(env, monkeypatch):
    add("margin", DAYS[:10], 1290)
    tune.set_mode("suggest", DAYS[9])
    run(10)
    assert env.m[tune.META]["cur"] == {} and env.m[tune.META]["todo"][0]["to"] == 1280 and v("start:margin") == 1290
    tune.set_mode("auto", DAYS[10])
    tune._ran["day"] = None
    env.m[tune.META]["ran"] = None
    run(11)
    assert v("start:margin") == 1280
    monkeypatch.setenv("ENGINE_TUNE_OFF", "1")
    assert v("start:margin") == 1290 and not run(12)
    monkeypatch.delenv("ENGINE_TUNE_OFF")
    assert tune.reset_param("start:margin", DAYS[12]) and v("start:margin") == 1290
    assert env.m[tune.META]["log"][-1]["result"] == "reset" and env.m[tune.META]["off"]["start:margin"] == DAYS[12]
    for bad in ("start:margin", "start:none"):
        with pytest.raises(ValueError):
            tune.reset_param(bad)
    env.m[tune.META].update(cur={"start:margin": {"v": 1280, "day": DAYS[0], "ok": True, "base": {}}}, off={})
    assert tune.set_mode("off", DAYS[13]) and env.m[tune.META]["cur"] == {} and v("start:margin") == 1290
    assert not run(14)
    with pytest.raises(ValueError):
        tune.set_mode("max")


def test_restart_restores_state_and_runs_once_a_day(env):
    add("margin", DAYS[:10], 1290)
    run(10)
    tune.reset()                                                                  # 重新啟動：記憶體清空
    assert tune.value("start:margin", 1290) == 1280
    add("margin", DAYS[10:15], 1300)
    now = datetime.strptime(f"{DAYS[10]} 05:00", "%Y-%m-%d %H:%M").replace(tzinfo=freshness.TZ_TPE)
    assert not tune.daily(now)                                                    # 今天已經做過
    assert not run(15, "14:05")                                                   # 開始試抓後當天不改
    assert run(15, "13:40")


def test_log_is_capped_and_view_is_json(env):
    import json
    add("margin", DAYS[:10], 1290)
    run(10)
    st = env.m[tune.META]
    st["log"] = [dict(st["log"][0], result="rolled") for _ in range(250)]
    env.m[tune.META] = st
    run(11)
    assert len(env.m[tune.META]["log"]) == tune.KEEP
    w = tune.view()
    json.dumps(w, ensure_ascii=False)
    m = next(i for i in w["items"] if i["param"] == "start:margin")
    assert (m["fixed"], m["now"], m["limit"], m["state"], m["tuned"]) == ("21:30", "21:20", "21:00", "watching", True) and len(w["log"]) == 12


# ── 請求次數與掃描 ──
def _tries(monkeypatch, key, hit):
    """用真的 job_poll 跑一整天，回傳試抓的時間（分鐘）。hit＝幾點公布，None＝當天都沒公布。"""
    import data_fetcher as df
    import stock_universe as su
    import taifex
    from crawler import ledger, proposals, validate
    sec, got = {"m": 0}, []
    pub = planner._to_min({a: d for a, _b, _c, d in freshness.DATASETS}[key])

    def status(*a, **k):
        have = hit is not None and any(x >= hit for x in got)
        return {"items": [{"key": key, "date": "2027-03-15" if have else "2027-03-12", "expected": "2027-03-15",
                           "status": "late" if sec["m"] >= pub and not have else "ok"}]}
    none = lambda *a, **k: None                                                   # noqa: E731
    hits = lambda *a, **k: got.append(sec["m"]) or {}                             # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(freshness, "now_tpe", lambda: datetime(2027, 3, 15, tzinfo=freshness.TZ_TPE) + timedelta(minutes=sec["m"]))
        m.setattr(freshness, "is_trading_day", lambda *a, **k: True)
        m.setattr(freshness, "status", status)
        m.setattr(freshness.time, "time", lambda: 1e9 + sec["m"] * 60.0)
        for mod, names in ((freshness, ("log_summary", "overdue")), (validate, ("daily_cross", "record")), (ledger, ("flush",)),
                           (planner, ("learn_from_freshness",)), (proposals, ("track_effect",)), (tune, ("daily",)), (df, ("_cache_clear",)),
                           (su, ("early_refresh", "refresh_if_date_stale")), (taifex, ("update_hist",))):
            for n in names:
                m.setattr(mod, n, none)
        m.setattr(df, "fetch_margin_change", hits)
        m.setattr(taifex, "get_taifex", hits)
        freshness._last_try.clear()
        tune._mem["at"] = 0.0
        for t in range(1440):
            if t % (5 if t >= 840 else 20) == 0:
                sec["m"] = t
                freshness.job_poll()
    freshness._last_try.clear()
    tune._mem["at"] = 0.0
    return got


@pytest.mark.parametrize("param", ["start:margin", "start:taifex"])
def test_daily_request_ceiling_and_scan_deadlines(env, monkeypatch, param):
    key, p = param.split(":")[1], tune.PARAMS[param]
    base = {h: _tries(monkeypatch, key, h) for h in (None, p["to"] - 5, p["fixed"], p["fixed"] + 25)}
    env.m[tune.META] = {"mode": "auto", "cur": {param: {"v": p["to"]}}}
    new = {h: _tries(monkeypatch, key, h) for h in base}
    assert base[None][0] == p["fixed"] and new[None][0] == p["to"]
    assert len(new[None]) <= len(base[None])                                      # 最壞情況（整天沒公布）不比現在多
    for h in base:
        if h is not None:
            assert new[h][-1] <= base[h][-1]                                      # 拿到的時間只會早或一樣
        for scan in (360, 500, 990, 1110, 1320):                                  # 06:00 08:20 16:30 18:30 22:00
            got = lambda ts: h is not None and any(h <= t < scan for t in ts)     # noqa: E731
            assert got(new[h]) or not got(base[h])


def test_quick_miss_counts_but_not_as_wasted_try(env, monkeypatch):
    monkeypatch.setattr(planner, "_attempt_failed", lambda *a: False)
    planner.reset()
    now = datetime(2027, 3, 15, 14, 40, tzinfo=freshness.TZ_TPE)
    st = {"items": [{"key": "taifex", "date": "2027-03-12"}]}
    planner.learn_from_freshness(st, now, tried={"taifex"})
    o = planner._learn_mem["open"]["taifex_futures"]["2027-03-15"]
    assert o.get("miss") is None and o["tries"] == 0
    planner.learn_from_freshness(st, now, tried={"taifex"}, quick=True)
    o = planner._learn_mem["open"]["taifex_futures"]["2027-03-15"]
    assert o["miss"] == 880 and o["tries"] == 0
    planner.reset()


# ── 只給站主 ──
def test_endpoint_is_owner_only_and_validates(monkeypatch, env):
    import app as A
    import members
    import owner_audit
    import protect
    for k, val in (("GOOGLE_CLIENT_ID", "x"), ("GOOGLE_CLIENT_SECRET", "y"), ("REQUIRE_LOGIN", "1"), ("OWNER_EMAILS", "boss@example.com")):
        monkeypatch.setenv(k, val)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    protect.clear_cache()
    url, h = "/api/admin/crawler/tune", {"X-TS": "1"}
    assert A.app.test_client().post(url, json={"mode": "off"}, headers=h).status_code in (401, 403)
    assert tune.META not in env.m
    monkeypatch.delenv("REQUIRE_LOGIN")
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET")
    c = A.app.test_client()
    assert c.post(url, json={"mode": "off"}).status_code == 403                  # 少了自訂標頭
    r = c.post(url, json={"mode": "off"}, headers=h)
    assert r.status_code == 200 and env.m[tune.META]["mode"] == "off", r.get_data(as_text=True)
    for bad in ({"mode": "max"}, {}, {"reset": "start:margin"}, {"reset": ["x"]}):
        assert c.post(url, json=bad, headers=h).status_code == 400, bad
    env.write = False
    assert c.post(url, json={"mode": "suggest"}, headers=h).status_code == 503
    assert "engine_tune" in owner_audit.NAMES
