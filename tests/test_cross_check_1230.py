"""12/30 同一個數字在兩個地方是否一致：放錯的要抓得到、進位差不能誤報、日期不同不算通過。"""
import pytest

import cross_check as cc
import market_history as mh
import official_bars as ob
import stock_universe as su
from state_store import store

DAY = "2026-12-29"


@pytest.fixture
def db(monkeypatch):
    mh.ensure_tables()
    ob._ensure()

    def wipe():
        with store._conn() as c:
            for t in ("revenue_monthly", "monthly_revenue_history", "inst_daily", "official_daily_bars"):
                c.execute(f"DELETE FROM {t}")
        store.set_meta(cc.META, None)
    wipe()
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    yield
    wipe()


def _rev(code, rev, ly, yoy, period="2026-11", own=1):
    with store._conn() as c:
        c.execute("INSERT INTO revenue_monthly (code,period,revenue,revenue_ly,own) VALUES (?,?,?,?,?)", (code, period, rev, ly, own))
        if yoy is not None:
            c.execute("INSERT INTO monthly_revenue_history (ticker,period,yoy_pct) VALUES (?,?,?)", (code, period, yoy))


def test_revenue_flags_stale_rate_but_not_rounding(db):
    _rev("9001", 1_200_000, 1_000_000, 20.0)
    _rev("9002", 1_239_999, 1_000_000, 23.99)          # 官方捨去到兩位
    _rev("9003", 3, 2, 60.0)                           # 金額太小，千元進位就會差這麼多
    _rev("9004", 1_500_000, 1_000_000, 20.0)           # 公司更正金額，存檔的年增率沒跟上
    _rev("9005", 1_500_000, 0, 5.0)                    # 去年同月是 0，不能算
    r = cc.revenue()
    assert (r["basis"], r["checked"], r["n_bad"], r["skip"]) == ("2026-11", 4, 1, "這一期多數公司還沒公告") and r["bad"][0]["code"] == "9004"
    assert "20.00%" in r["bad"][0]["why"] and "50.00%" in r["bad"][0]["why"]


def test_inst_sum_allows_lot_rounding_only(db):
    with store._conn() as c:
        for i in range(300):
            c.execute("INSERT INTO inst_daily (trade_date,code,foreign_net,trust_net,total_net,dealer_net) VALUES (?,?,?,?,?,?)", (DAY, str(1000 + i), 10, 5, 17, 1))
        c.execute("UPDATE inst_daily SET total_net=170 WHERE code='1007'")
        c.execute("UPDATE inst_daily SET total_net=NULL WHERE code='1008'")
    r = cc.inst()
    assert (r["checked"], r["n_bad"], r["skip"]) == (299, 1, "資料還沒收齊") and r["bad"][0]["code"] == "1007"


def _universe(monkeypatch, day=DAY, **edit):
    xs = [{"code": str(1000 + i), "market": "TSE", "quote_date": day, "close": 50.0, "volume_lots": 1000.0} for i in range(400)]
    for x in xs:
        x.update(edit.get("c" + x["code"], {}))
    monkeypatch.setattr(su, "_raw_mem_cache", {"stocks": xs})
    monkeypatch.setattr(su, "_is_final_row", lambda s: True)
    monkeypatch.setattr(su, "quote_phase", lambda s: "close")


def _official(monkeypatch, day=DAY):
    monkeypatch.setattr(ob, "day_rows", lambda m, d: {str(1000 + i): ob.Bar(50.0, 50.0, 50.0, 50.0, 1_000_400, None) for i in range(400)} if (m, d) == ("TSE", day) else {})


def test_close_and_volume_against_official_archive(db, monkeypatch):
    _universe(monkeypatch, c1001={"close": 50.5}, c1002={"volume_lots": 800.0}, c1003={"volume_lots": 0, "volume_unknown": True}, c1004={"close": None})
    _official(monkeypatch)
    r = cc.close()
    assert (r["checked"], [b["code"] for b in r["bad"]], r["skip"]) == (399, ["1001", "1002"], "")


def test_different_day_is_not_a_pass(db, monkeypatch):
    _universe(monkeypatch)
    _official(monkeypatch, "2026-12-26")
    r = cc.close()
    assert r["checked"] == 0 and r["n_bad"] == 0 and DAY in r["skip"]
    monkeypatch.setattr(su, "_raw_mem_cache", None)
    assert cc.close()["skip"] == "行情清單還沒載入"


def test_daily_tells_owner_once_and_one_failure_does_not_hide_others(db, monkeypatch):
    _rev("9004", 1_500_000, 1_000_000, 20.0)

    def close():
        raise RuntimeError("x")
    monkeypatch.setattr(cc, "CHECKS", (cc.revenue, cc.inst, close))
    t = cc.daily()
    assert "9004" in t and "2026-11" in t and "沒有自動改寫" in t
    assert cc.daily() is None                          # 同一件事不重複通知
    v = {r["key"]: r for r in cc.view()["rows"]}
    assert v["revenue"]["n_bad"] == 1 and v["inst"]["skip"] == "還沒有法人資料" and v["close"]["skip"] == "這一項沒有跑完" and v["close"]["checked"] == 0


def test_overlap_too_small_and_ids_follow_the_day(db, monkeypatch):
    _universe(monkeypatch, c1001={"close": 50.5})
    monkeypatch.setattr(ob, "day_rows", lambda m, d: {str(1390 + i): ob.Bar(50.0, 50.0, 50.0, 50.0, 1_000_000, None) for i in range(400)})
    r = cc.close()
    assert r["checked"] == 10 and "只對到 10 檔" in r["skip"]
    _official(monkeypatch)
    assert cc.close()["ids"] == [f"close|{DAY}|1001"]
    assert cc._res("inst", DAY, 900, [(str(i), "") for i in range(500)])["ids"] == [f"inst|{DAY}|整批"]


def test_a_failed_run_does_not_cause_a_second_notice(db, monkeypatch):
    bad = cc._res("close", DAY, 400, [("1001", "x")])
    for r, told in ((bad, True), (cc._res("close", "", 0, [], "行情清單還沒載入"), False), (bad, False), (cc._res("close", DAY, 400, []), False), (bad, True)):
        monkeypatch.setattr(cc, "CHECKS", (lambda r=r: r,))
        assert bool(cc.daily()) is told


def test_strategy_code_never_reads_it():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    users = {p.relative_to(root).as_posix() for d in (root, root / "routes", root / "engine", root / "crawler") for p in d.glob("*.py")
             if p.name == "cross_check.py" or "import cross_check" in p.read_text(encoding="utf-8")}
    assert users == {"cross_check.py", "scheduled_jobs.py", "routes/admin.py", "crawler/clean.py"}      # clean：只給站主看的資料乾淨度
