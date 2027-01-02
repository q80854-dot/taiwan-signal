"""1/4 開盤日預演找到的問題（2027-01-01）：上櫃法人沒有排程會存、整天沒存不會通知、拿前一晚的舊檔誤報、排程被跳過沒有人知道。"""
from datetime import datetime, timedelta, timezone

import pytest

import accuracy_fix as af
import market_history as mh
import my_notify
import scheduled_jobs as sj
from engine import accuracy, observe, store as es
from state_store import store
from tests.test_accuracy_fix_0101 import CODES, DAY, NOW, _off, _run, _stored, clean  # noqa: F401

TPE = timezone(timedelta(hours=8))


def test_close_notice_waits_only_for_the_market_the_member_holds(monkeypatch):
    days = [f"2026-12-{d:02d}" for d in range(30, 19, -1)]
    monkeypatch.setattr(mh, "prev_days", lambda d, n: days[1:n + 1])
    mh.ensure_tables()
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily"), c.execute("DELETE FROM inst_daily_otc")
    assert my_notify._inst_streaks({"2330"}, days[0]) is None                    # 兩個市場都還沒有：不下結論
    with store._conn() as c:
        for d in days[:5]:
            c.execute("INSERT INTO inst_daily (trade_date,code,name,foreign_net,trust_net,total_net) VALUES (?,?,'測試股',100,0,100)", (d, "1101"))
    try:
        assert my_notify._inst_late(days[0]) == {"OTC"}
        assert my_notify._inst_streaks({"1101", "6488"}, days[0]) == {"1101": ["外資連續 5 個交易日買超，合計 500 張"]}
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM inst_daily")


# ── 正確率：整天沒存要補並通知，舊檔不拿來比 ──
def test_whole_day_missing_is_filled_from_official_and_said(monkeypatch, clean):  # noqa: F811
    off = {**_off(), "00679B": (5, 0, 0, 5)}
    t = _run(monkeypatch, off, lambda d: dict(off))
    assert _stored() == off                                      # ETF 也補，不只普通股
    assert f"已自動補上官方數字 {len(off)} 檔" in t and "目標 100%" not in t
    it = {x["key"]: x for x in accuracy.view()["items"]}["inst_otc"]
    assert (it["pct"], it["miss"], it["skip"]) == (100.0, 0, "")


def test_whole_day_missing_that_cannot_be_filled_is_reported_once(monkeypatch, clean):  # noqa: F811
    def down(d):
        raise RuntimeError("HTTP 503")
    t = _run(monkeypatch, _off(), down)
    assert "官方有 400 檔，網站只存了 0 檔" in t and "沒有補上的原因" in t and _stored() == {}
    assert accuracy.run(NOW, fix=af.apply) is None
    assert {x["key"]: x for x in accuracy.view()["items"]}["inst_otc"]["pct"] is None        # 沒有比成，不算通過


def test_small_official_file_is_not_treated_as_our_gap(monkeypatch, clean):  # noqa: F811
    few = dict(list(_off().items())[:50])
    assert _run(monkeypatch, few, lambda d: pytest.fail("不該重抓")) is None and _stored() == {}


@pytest.mark.parametrize("at, err, want", [
    ("2031-03-06T07:20:00+08:00", None, ""),
    ("2031-03-05T22:57:00+08:00", None, "隔天清晨的官方檔還沒抓到"),            # 07:20 那輪整輪跳過
    ("2031-03-06T07:20:00+08:00", "HTTP 503", "隔天清晨的官方檔還沒抓到"),      # 07:20 有去抓但失敗，手上還是前一晚的
])
def test_only_the_next_morning_copy_counts(at, err, want):
    es.ensure()
    with store._conn() as c:
        c.execute("DELETE FROM engine_day")
    try:
        assert accuracy._raw_gap("inst_tse", DAY) == "還沒有官方原始檔"
        es.set_day("inst_tse", DAY, status="complete", content_hash="x", checked_at=at, last_error=err)
        assert accuracy._raw_gap("inst_tse", DAY) == want
    finally:
        with store._conn() as c:
            c.execute("DELETE FROM engine_day")


# ── 排程被跳過：稍後再試，一直不行就說 ──
class _Scan:
    last_skip_reason = None

    def __init__(self, on):
        self.is_scanning = on


@pytest.fixture
def jobs(monkeypatch):
    import scanner
    out = {"jobs": [], "told": [], "scan": _Scan(True)}
    monkeypatch.setattr(scanner, "scanner", out["scan"])
    monkeypatch.setattr(sj, "_mem_hold", lambda *_a: False)
    monkeypatch.setattr(sj.scheduler, "add_job", lambda f, *a, **k: out["jobs"].append((f.__name__, k["args"], k["id"])))
    monkeypatch.setattr(sj, "_alert_once", lambda k, *a, **kw: out["told"].append(k))
    return out


def test_engine_round_skipped_by_a_scan_is_retried_then_reported(monkeypatch, jobs):
    ran = []
    monkeypatch.setattr(observe, "run_slot", lambda slot: ran.append(slot) or {"results": []})
    monkeypatch.setattr(sj, "_check_accuracy", lambda: ran.append("核對"))
    monkeypatch.setattr(es, "raw_usage_mb", lambda: 1.0)
    for n in range(4):
        sj.job_data_engine("0720", n)
    assert [x[1] for x in jobs["jobs"]] == [["0720", 1], ["0720", 2], ["0720", 3]] and jobs["told"] == ["engine_skip_0720"] and ran == []
    jobs["scan"].is_scanning = False
    sj.job_data_engine("0720", 1)
    assert ran == ["0720", "核對"]                                # 晚到的清晨檔：抓到後再核對一次
    sj.job_data_engine("2250", 1), sj.job_data_engine("0720")
    assert ran == ["0720", "核對", "2250", "0720"]


def test_addon_watchdog_looks_again_while_scanning(monkeypatch, jobs):
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": "post"})
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: d)
    sj.job_addon_watchdog("2200")
    sj.job_addon_watchdog("2200", attempt=6)
    assert jobs["jobs"] == [("job_addon_watchdog", ["2200", 1], "addon_watchdog_recheck_2200")]


def test_accuracy_check_is_made_up_after_a_restart(monkeypatch, jobs):
    import data_fetcher
    ran = []
    monkeypatch.setattr(observe, "enabled", lambda: True)
    monkeypatch.setattr(data_fetcher, "prev_trading_day", lambda n: DAY)
    monkeypatch.setattr(sj, "_check_accuracy", lambda: ran.append(1))
    monkeypatch.setattr(sj, "_job_failed", lambda *a: pytest.fail(str(a)))
    old = store.get_meta(accuracy.KEY)
    at = lambda h, m=0, d=6: datetime(2031, 3, d, h, m, tzinfo=TPE)
    try:
        store.set_meta(accuracy.KEY, None)
        sj.accuracy_boot_catchup(at(8))
        assert ran == []                                         # 掃描中
        jobs["scan"].is_scanning = False
        for t in (at(7, 30), at(10), at(8, 0, 9)):                # 還沒到、盤中、週日
            sj.accuracy_boot_catchup(t)
        assert ran == []
        sj.accuracy_boot_catchup(at(8))
        assert ran == [1]
        store.set_meta(accuracy.KEY, {"days": [{"day": DAY, "n": 1, "bad": 0}]})
        sj.accuracy_boot_catchup(at(8))
        assert ran == [1]                                        # 今天核對過了
    finally:
        store.set_meta(accuracy.KEY, old)


def test_restart_just_after_the_morning_check_waits_then_checks(monkeypatch, jobs):
    """07:27 那次剛好被重啟錯過：等到 07:40 再核對，不是整天都不核對。"""
    import data_fetcher
    ran, slept = [], []

    class Clock(datetime):
        t = datetime(2031, 3, 6, 7, 30, tzinfo=TPE)

        @classmethod
        def now(cls, tz=None):
            return cls.t
    monkeypatch.setattr(sj, "datetime", Clock)
    monkeypatch.setattr(sj._time, "sleep", lambda s: (slept.append(s), setattr(Clock, "t", Clock.t + timedelta(seconds=s))))
    monkeypatch.setattr(observe, "enabled", lambda: True)
    monkeypatch.setattr(data_fetcher, "prev_trading_day", lambda n: DAY)
    monkeypatch.setattr(accuracy, "done", lambda d: False)
    monkeypatch.setattr(sj, "_check_accuracy", lambda: ran.append(1))
    jobs["scan"].is_scanning = False
    sj.accuracy_boot_catchup()
    assert slept == [600] and ran == [1]
