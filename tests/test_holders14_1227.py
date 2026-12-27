"""2026-12-27：集保大戶持股每週變化——由研究快照留存的原始檔整理，不內插、不重算。"""
import base64
import gzip
import json
import subprocess

import pytest

import company_info as C
from tests._appsrc import dashboard_part


def _csv(day, big, holders):
    rows = ["資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%"]
    pct = {15: big, 14: 1.0, 13: 1.0, 12: 1.0, 1: 5.0, 2: 5.0, 3: 5.0}
    for lv in range(1, 18):
        rows.append(f"{day},2330  ,{lv},{holders if lv == 17 else 10},1000,{pct.get(lv, 0)}")
    return "\n".join(rows).encode("utf-8-sig")


@pytest.fixture()
def snaps():
    import research_archive
    from state_store import store
    research_archive.ensure_table()

    def add(body, status="ok"):
        with store._conn() as c:
            c.execute("INSERT INTO research_snapshots (snap_date, source, url, fetched_at, status, sha256, n_rows, bytes, content_gz_b64, error) "
                      "VALUES ('2026-12-01','tdcc_holding_dist','u','t',?,?,17,1,?,NULL)",
                      (status, str(len(body)), base64.b64encode(gzip.compress(body)).decode()))

    def clean():
        with store._conn() as c:
            c.execute("DELETE FROM research_snapshots WHERE source='tdcc_holding_dist'")
            c.execute("DELETE FROM meta WHERE key='tdcc_hist'")
        C._HIST["v"] = None
    clean()
    yield add, store
    clean()


def test_history_built_from_archived_files(snaps):
    add, store = snaps
    add(_csv("20261204", 60.0, 100))
    add(_csv("20261211", 61.5, 90))
    add(b"<html>blocked</html>")
    assert C.refresh_dispersion_history() == 2
    assert C.refresh_dispersion_history() == 0                       # 已處理過的不重做
    add(_csv("20261225", 59.0, 120))                                 # 12/18 那週缺：照實缺
    assert C.refresh_dispersion_history() == 1
    w = C.dispersion_weeks("2330")
    assert [(x["date"], x["big"], x["k1000"], x["holders"]) for x in w] == [
        ("20261204", 63.0, 60.0, 100), ("20261211", 64.5, 61.5, 90), ("20261225", 62.0, 59.0, 120)]
    assert C.dispersion_weeks("9999") == []


def test_unreadable_db_does_not_wipe_history(snaps, monkeypatch):
    add, store = snaps
    add(_csv("20261204", 60.0, 100))
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(store, "set_meta", lambda *a, **k: pytest.fail("不可覆寫"))
    assert C.refresh_dispersion_history() == 0


def test_latest_week_is_merged(monkeypatch):
    monkeypatch.setattr(C, "_dispersion_history", lambda: {"2330": "20261218:63,60,15,100"})
    w = C.dispersion_weeks("2330", {"date": "20261225", "big_pct": 64, "k1000_pct": 61, "small_pct": 14, "holders": 99})
    assert [x["date"] for x in w] == ["20261218", "20261225"] and w[-1]["big"] == 64


def test_frontend_names_the_date_it_compares_with():
    js = dashboard_part("35h-research-holders.js")
    pre = "const v5C=v=>'',v5S=v=>v==null?'—':(v>0?'+':'')+v,v5F=v=>v==null?'—':String(v),v5FP=v=>v==null?'—':v+'%',v5Num=v=>v==null?null:v,rmLine=()=>'';"
    w = [{"date": "20261211", "big": 64.5, "k1000": 61.5, "small": 15, "holders": 90},
         {"date": "20261225", "big": 62.0, "k1000": None, "small": 15, "holders": 120}]
    out = subprocess.run(["node", "-e", pre + js + f";console.log(v5Weeks({json.dumps(w)}));console.log('|'+v5Weeks([])+v5Weeks(undefined))"],
                         capture_output=True, text=True, timeout=20)
    assert "較 12/11" in out.stdout and "−2.50" in out.stdout and "+30" in out.stdout and out.stdout.rstrip().endswith("|")


def test_failures_are_visible_and_cache_recovers(snaps, monkeypatch):
    add, store = snaps
    add(_csv("20261204", 60.0, 100))
    with monkeypatch.context() as m:
        m.setattr(store, "set_meta", lambda *a, **k: False)
        with pytest.raises(RuntimeError):
            C.refresh_dispersion_history()                           # 寫不進去不能當成功
    assert C.refresh_dispersion_history() == 1
    assert C.dispersion_weeks("2330")
    C._HIST["at"] = 0
    with monkeypatch.context() as m:
        m.setattr(store, "read_meta", lambda k: ("error", None))
        assert C.dispersion_weeks("2330")                            # 讀不到時沿用手上的
        assert C._HIST["at"] < C.time.time() - 5 * 3600              # 而且很快會再試


def test_missing_value_never_overwrites_a_known_one(monkeypatch):
    assert C._coalesce([None, 2, None, 5], [1, 1, None, 4]) == [1, 2, None, 5]
    monkeypatch.setattr(C, "_dispersion_history", lambda: {"2330": "20261225:63,60,15,100"})
    assert C.dispersion_weeks("2330", {"date": "20261225", "big_pct": None, "holders": 99})[0]["big"] == 63
