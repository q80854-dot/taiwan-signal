"""12/30 官方更正對到哪些已產生的決策：同一檔、回看期內、看到更正之前。"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from engine import catalog, impact, store as es
from state_store import store

TPE = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 30, 7, 27, tzinfo=TPE)
CODE = "9981"


def wd(d):
    return d.weekday() < 5


def test_signal_time_to_bar_day():
    f = lambda *a: impact.bar_day(datetime(*a, tzinfo=TPE), wd)  # noqa: E731
    assert f(2026, 12, 29, 16, 30) == "2026-12-29"
    assert f(2026, 12, 29, 8, 20) == "2026-12-28"                       # 盤前定案看的是前一個交易日
    assert f(2026, 12, 28, 6, 0) == "2026-12-25" and f(2026, 12, 27, 18, 0) == "2026-12-25"
    assert impact.bar_day(datetime(2026, 12, 28, 22, 0, tzinfo=timezone.utc), wd) == "2026-12-28"   # UTC 22:00＝台北隔天 06:00


def _gap(a, b):
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def test_affected_rules():
    made = datetime(2026, 12, 24, 16, 30, tzinfo=TPE)
    ch = {"dataset": "inst_tse", "data_date": "2026-12-24", "item": CODE, "seen_at": "2026-12-25T07:20:00+08:00"}
    x = {"id": "1", "code": CODE, "bar": "2026-12-24", "made": made, "kind": "signal"}
    assert impact.affected(ch, [x], _gap) == [x]
    assert impact.affected(ch, [{**x, "code": "9982"}], _gap) == []
    assert impact.affected(ch, [{**x, "bar": "2026-12-23"}], _gap) == []                       # 決策在資料日之前
    assert impact.affected(ch, [{**x, "made": made + timedelta(days=1)}], _gap) == []           # 已經看到更正後的數字
    late = {**ch, "seen_at": "2027-02-01T07:20:00+08:00"}
    assert impact.affected(late, [{**x, "bar": "2027-01-12"}], _gap) and not impact.affected(late, [{**x, "bar": "2027-01-13"}], _gap)
    assert impact.affected({**ch, "dataset": "revenue_tse", "data_date": "2026-11"}, [{**x, "bar": "2026-11-30"}], _gap) == []
    assert impact.affected({**ch, "dataset": "revenue_tse", "data_date": "2026-11"}, [{**x, "bar": "2026-12-24"}], _gap)
    assert impact._data_day({"data_date": "2026-12"}) == "2027-01-01"
    assert impact.affected({**ch, "dataset": "news_tse"}, [x], _gap) == []


def test_lookback_keys_exist_in_catalog():
    assert all(catalog.get(k) for k in impact.LOOKBACK)


@pytest.fixture
def db(monkeypatch):
    import shadow
    from engine import observe
    monkeypatch.setattr(observe, "is_trading", wd)
    es.ensure()
    shadow.ensure_table()

    def wipe():
        with store._conn() as c:
            c.execute("DELETE FROM engine_change")
            c.execute("DELETE FROM signals WHERE code=?", (CODE,))
            c.execute("DELETE FROM shadow_signals WHERE code=?", (CODE,))
        store.set_meta(impact.KEY, None)
    wipe()
    yield
    wipe()


def _change(kind="changed", item=CODE, day="2026-12-24", seen="2026-12-25T07:20:00+08:00"):
    with store._conn() as c:
        c.execute("INSERT INTO engine_change(dataset,data_date,item,kind,fields,from_hash,to_hash,seen_at) VALUES(?,?,?,?,?,?,?,?)",
                  ("inst_tse", day, item, kind, "{}", "a", "b", seen))


def test_bad_date_does_not_block_the_queue(db):
    _change(day="unknown")
    r = impact.run(NOW)
    assert r["hits"] == [] and r["last_id"] > 0


def test_run_lists_each_change_once_and_keeps_history_untouched(db):
    with store._conn() as c:
        c.execute("INSERT INTO signals (id,ticker,code,generated_at) VALUES (?,?,?,?)", (uuid.uuid4().hex, CODE + ".TW", CODE, "2026-12-24T14:00:00+00:00"))
        c.execute("INSERT INTO shadow_signals (bar_date,ticker,code,kind,created_at) VALUES (?,?,?,?,?)", ("2026-12-24", CODE + ".TW", CODE, "candidate", "2026-12-24T14:00:00+00:00"))
        before = [dict(r) for r in c.execute("SELECT * FROM signals WHERE code=?", (CODE,)).fetchall()]
    _change()
    _change("added")                                                   # 晚到的新增不算更正
    _change(item="9982")
    r = impact.run(NOW)
    assert [(h["code"], h["signals"], h["shadow"], h["bars"]) for h in r["hits"]] == [(CODE, 1, 1, ["2026-12-24"])] and r["looked"] == 2
    r = impact.run(NOW)
    assert len(r["hits"]) == 1 and r["looked"] == 2                    # 看過的不重複列
    with store._conn() as c:
        assert [dict(x) for x in c.execute("SELECT * FROM signals WHERE code=?", (CODE,)).fetchall()] == before
    from engine import report
    s = report.summary()["impact"]
    assert s["hits"][0]["name"] == "三大法人買賣超（上市）" and s["looked"] == 2
