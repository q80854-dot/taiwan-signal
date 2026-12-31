"""存好的雷達條件 → 收盤後彙整（12/29）：與雷達頁同一套篩選、第一次只記名單、30 天內不重複、資料不齊不比較、每人各自獨立。"""
import json
import random

import pytest

import members
import my_events
import my_notify
import my_radar
import stock_universe
from state_store import store
from tests.test_my_notify_1228 import A1, add, at, person, rows, w, world  # noqa: F401
from tests.test_radar_saved_1227 import FILT, RADAR, _block, _run
from tests._appsrc import dashboard_part

PAGE = dashboard_part("34-radar-market.js")


def row(code, mk="TSE", **k):
    return {"code": code, "name": f"測試{code}", "sector": "甲", "mk": mk, "yoy": 5.0, "mom": 1.0, "cum_yoy": 5.0, "pe": 20.0, "pb": 2.0,
            "yield": 2.0, "yield_anomaly": False, "score": 50, "gm": 20.0, "om": 5.0, "eps": 1.0, "cap": 100.0, "m20": 0, "m60": 0, "h60": 0, "vr": 1.0, "fs": 0, "ts": 0, **k}


def test_python_and_page_pick_the_same_companies():
    rnd = random.Random(1229)
    pick = lambda *a: rnd.choice(a)
    R = []
    for i in range(300):
        y = pick(None, round(rnd.uniform(-2, 20), 2), 4, 15.5)
        r = row(f"T{i:03d}", pick("TSE", "OTC", None), sector=pick("甲", "乙", "丙", None), yoy=round(rnd.uniform(-50, 80), 1), mom=pick(None, 0, round(rnd.uniform(-30, 30), 1)),
                cum_yoy=pick(None, 10, round(rnd.uniform(-50, 60), 1)), pe=pick(None, 15, round(rnd.uniform(1, 60), 2)), pb=pick(None, round(rnd.uniform(.2, 9), 2)),
                gm=pick(None, round(rnd.uniform(-9, 70), 1)), om=pick(None, round(rnd.uniform(-20, 40), 1)), eps=pick(None, round(rnd.uniform(-5, 20), 2)), m20=pick(None, 0, 1), m60=pick(None, 0, 1), h60=pick(None, 0, 1), vr=pick(None, 0, round(rnd.uniform(.1, 6), 2)), fs=pick(None, 0, rnd.randint(-10, 10)), ts=pick(None, 0, rnd.randint(-10, 10)), cap=pick(None, round(rnd.uniform(5, 5000), 1)))
        r["yield"], r["yield_anomaly"] = y, y is not None and y > 15
        R.append(r)
    fs = [{"n": "x", "p": p} for p in my_radar.PRESETS]
    fs += [{"n": "x", "p": "all", k: v} for k, v in dict(y=10, c=0, e=15, r=.8, b=1.5, d=4, g=0, w=10, q=0, v=300, t=1, u=1, h=1, x=1.5, i=3, j=2).items()]
    fs += [{"n": "x", "p": "growth", "s": "乙", "m": "OTC", "e": 30}, {"n": "x", "p": "value", "d": 3, "g": 20, "s": "甲"}, {"n": "x", "p": "growth", "t": 1, "i": 1}, {"n": "x", "p": "all", "e": 0, "y": -10}]
    js = (FILT.split("const F7_P")[0] + _block(PAGE, "const F7_P=[", "/* UI5 第 3 輪") + _block(RADAR, "function f7Med(", "function f7When(") + _block(RADAR, "function f7Filt(", "const f7Tie=")
          + _block(RADAR, "const F7_SV=8;", "function f7SvDraw()") + f"_x7.f={json.dumps(R)};console.log(JSON.stringify({json.dumps(fs)}.map(x=>f7Filt(f7SvSt(x)).map(r=>r.code))))")
    got = _run(js)
    assert got == [[r["code"] for r in my_radar.matches(R, f)] for f in fs]
    assert sum(map(bool, got)) >= len(fs) - 1                     # 幾乎每組都真的有符合的公司，比對才有意義
    assert set(my_radar.NUMS) == set(members._RADAR_NUM)


@pytest.fixture
def rw(w):  # noqa: F811
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_radar_seen")
        c.execute("DELETE FROM member_prefs")
    st = {"rows": [row(f"T{i:03d}") for i in range(120)] + [row(f"U{i:03d}", "OTC") for i in range(120)], "extra": {}}
    w.setitem(my_radar.SOURCE, "rows", lambda: st["rows"] and {"rows": st["rows"], **st["extra"]})
    w.setattr(stock_universe, "build_full_universe", lambda: rows(x=0.0))
    st["w"] = w
    return st


def day(st, d):
    at(st["w"], 18, 56, day=d)
    today = f"2026-12-{d:02d}"
    st["w"].setattr(my_notify, "_close_rows", lambda t: {k: dict(v, date=today) for k, v in rows_by().items()})


def rows_by():
    out = {f"T{i:04d}": {"code": f"T{i:04d}", "market": "TSE" if i % 2 else "OTC", "close": 10.0, "change_pct": 0.0} for i in range(1200)}
    out["T005"] = {"code": "T005", "market": "TSE", "close": 88.5, "change_pct": 1.25}
    return out


def save(sub, *f):
    members.set_prefs(sub, {"radar": list(f)})


G = {"n": "成長", "p": "growth", "a": 1}


def grow(st, *codes):
    st["rows"] = [dict(r, yoy=30.0, cum_yoy=20.0) if r["code"] in codes else r for r in st["rows"]]


def test_first_run_only_records_then_only_new_ones(rw):
    (a, _), (b, _), (c, _) = person(), person(), person()
    save(a, G), save(b, {"n": "成長", "p": "growth"}), save(c, {**G, "n": "我的", "s": "乙"})
    grow(rw, "T001")
    day(rw, 28)
    assert my_notify.send_close() == 0 and members.notes_of(a) == []           # 第一次：只記名單
    grow(rw, "T005")
    day(rw, 29)
    assert my_notify.send_close() == 1 and my_notify.send_close() == 0
    n, = members.notes_of(a)
    assert n["title"] == "12/29 收盤後：1 檔新符合雷達條件"
    assert n["body"] == "測試T005（T005）收盤 88.50 元，新符合「成長」。"
    assert members.notes_of(b) == [] and members.notes_of(c) == []             # 沒開通知的、條件不同的人都沒有
    rw["rows"] = [dict(r, yoy=5.0) if r["code"] == "T005" else r for r in rw["rows"]]
    day(rw, 30)
    my_notify.send_close()
    grow(rw, "T005")
    day(rw, 31)
    assert my_notify.send_close() == 0 and len(members.notes_of(a)) == 1       # 掉出去又回來，30 天內不重複


def test_changing_conditions_starts_over_and_renaming_does_not(rw):
    a, _ = person()
    save(a, G)
    day(rw, 28)
    my_notify.send_close()
    save(a, {**G, "n": "改名", "k": "yoy", "o": 1})
    grow(rw, "T001")
    day(rw, 29)
    assert my_notify.send_close() == 1 and "「改名」" in members.notes_of(a)[0]["body"]
    save(a, {**G, "v": 50})
    day(rw, 30)
    assert my_notify.send_close() == 0
    with members._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM member_radar_seen WHERE sub=?", (a,)).fetchone()["n"] == 1      # 舊條件的紀錄一起清掉


@pytest.mark.parametrize("extra", [{"valuation_missing_fields": {"pe": ["TSE"]}}, {"valuation_stale_markets": ["上市"]}])
def test_missing_data_waits_then_says_so_and_keeps_the_record(rw, extra):
    a, _ = person()
    save(a, {**G, "e": 30}), add(a, A1)
    day(rw, 28)
    my_notify.send_close()
    grow(rw, "T001")
    rw["extra"] = extra
    day(rw, 29)
    rw["w"].setattr(my_notify, "_close_rows", lambda t: {**rows_by(), A1: {"code": A1, "market": "TSE", "close": 1100.0, "change_pct": 6.0}})
    assert my_notify.send_close() == 0
    assert my_notify.send_close(last=True) == 1
    n = members.notes_of(a)[0]
    assert "雷達條件「成長」今天資料不齊，沒有比較" in n["body"] and "T001" not in n["body"]
    rw["extra"] = {}
    day(rw, 30)
    assert my_notify.send_close() == 1 and "T001" in members.notes_of(a)[0]["body"]       # 補上之後照樣通知


def test_daily_conditions_only_compare_with_todays_data(rw):
    a, _ = person()
    save(a, {"n": "均線", "p": "all", "t": 1, "a": 1})
    td = lambda d: {"tech_dates": {"TSE": d, "OTC": d}}
    rw["extra"] = td("2026-12-28")
    day(rw, 28)
    my_notify.send_close()
    rw["rows"] = [dict(r, m20=1) if r["code"] == "T001" else r for r in rw["rows"]]
    day(rw, 29)
    assert my_notify.send_close() == 0                                         # 均線還是前一天的：先不比較
    rw["extra"] = td("2026-12-29")
    assert my_notify.send_close() == 1 and "T001" in members.notes_of(a)[0]["body"]


def test_each_market_waits_only_for_its_own_data(rw):
    """只看上市的條件不等上櫃；整欄沒有值的市場當成還沒有資料，不會先記一份空名單、之後把舊的當新的通知。"""
    (a, _), (b, _) = person(), person()
    save(a, {"n": "上市", "p": "all", "m": "TSE", "t": 1, "a": 1}), save(b, {"n": "全部", "p": "all", "t": 1, "a": 1})
    rw["extra"] = {"tech_dates": {"TSE": "2026-12-28", "OTC": "2026-12-28"}}
    rw["rows"] = [dict(r, m20=None) if r["mk"] == "OTC" else r for r in rw["rows"]]
    day(rw, 28)
    my_notify.send_close()
    with store._conn() as c:
        assert [r["sub"] for r in c.execute("SELECT sub FROM member_radar_seen").fetchall()] == [a]
    rw["extra"] = {"tech_dates": {"TSE": "2026-12-29", "OTC": "2026-12-28"}}
    rw["rows"] = [dict(r, m20=1) if r["code"] == "T001" else r for r in rw["rows"]]
    day(rw, 29)
    assert my_notify.send_close() == 1 and "T001" in members.notes_of(a)[0]["body"] and members.notes_of(b) == []


def test_streak_days_are_capped_at_what_is_counted():
    assert members._sanitize_prefs({"radar": [{"n": "x", "p": "all", "i": 15, "j": 3, "y": 15}]})["radar"][0] == {"n": "x", "p": "all", "i": 10, "j": 3, "y": 15}


def test_old_saved_conditions_keep_their_record():
    """加了新條件之後，舊條件的紀錄鍵不變（不會重新開始記）。"""
    assert my_radar.key({"n": "x", "p": "growth", "y": 10}) == "70c312e26a86230a"
    assert my_radar.key({"p": "growth", "y": 10, "t": 1}) != my_radar.key({"p": "growth", "y": 10})


def test_unrelated_conditions_do_not_wait_for_valuation(rw):
    rw["extra"] = {"valuation_missing_fields": {"pe": ["TSE"], "pb": ["TSE"], "yield_pct": ["TSE"]}}
    assert my_radar.load()["gaps"] == {"e", "r", "b", "d"}
    rw["rows"] = [r for r in rw["rows"] if r["mk"] == "TSE"]
    assert my_radar.load() is None                                             # 少一個市場不算完整名單


def test_long_lists_are_cut_and_the_total_is_written(rw):
    a, _ = person()
    save(a, G)
    day(rw, 28)
    my_notify.send_close()
    grow(rw, *[f"T{i:03d}" for i in range(25)])
    day(rw, 29)
    my_notify.send_close()
    n = members.notes_of(a)[0]
    assert "新符合「成長」的共 25 檔，這裡列 10 檔" in n["body"]


def test_evening_digest_off_means_nothing_and_no_fetch(rw):
    import my_feed
    a, _ = person()
    save(a, G)
    my_feed.save_prefs(a, {"pm": False})
    rw["w"].setitem(my_radar.SOURCE, "rows", lambda: pytest.fail("不該抓名單"))
    day(rw, 28)
    assert my_notify.send_close() == 0


def test_record_is_personal_data_and_deleted_with_the_account(rw):
    a, _ = person()
    save(a, G)
    day(rw, 28)
    my_notify.send_close()
    assert "member_radar_seen" in members.MEMBER_TABLES
    members.delete_member_data(a)
    with members._store()._conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM member_radar_seen WHERE sub=?", (a,)).fetchone()["n"] == 0


def test_only_the_member_digest_uses_it():
    import pathlib
    root = pathlib.Path(my_radar.__file__).parent
    used = {p.name for p in root.glob("*.py") if "my_radar" in p.read_text(encoding="utf-8")}
    assert used == {"my_radar.py", "my_notify.py", "app.py", "members.py"}
