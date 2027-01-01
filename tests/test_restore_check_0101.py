"""還原核對工具：少了東西要說有問題；還原點之後的正常寫入只提醒；不印連線字串與內容。"""
import copy
import importlib.util
import os
import pathlib

import pytest

P = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "restore_check.py"
spec = importlib.util.spec_from_file_location("restore_check", P)
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)

BASE = {"tables": {"a": {"mb": 1, "rows": 10, "hash": "5"}, "big": {"mb": 900, "rows": 99, "hash": None}}, "invalid": 0,
        "parts": {"columns": ["a: id bigint"], "indexes": ["a: CREATE INDEX x"], "constraints": [], "triggers": ["a: CREATE TRIGGER t O"]}}


def both(change):
    live, back = copy.deepcopy(BASE), copy.deepcopy(BASE)
    change(live, back)
    return rc.compare(live, back)


def test_same():
    r = both(lambda a, b: None)
    assert r["bad"] == r["look"] == [] and r["tables"] == 2
    assert r["same"] == 1 and r["counted"] == ["big"]          # 太大只比筆數的，不算內容相同


@pytest.mark.parametrize("change,word", [
    (lambda a, b: b["tables"].pop("a"), "沒有資料表 a"), (lambda a, b: b["tables"]["a"].update(rows=0, hash="0"), "還原是空的"),
    (lambda a, b: b["parts"]["triggers"].clear(), "觸發器"), (lambda a, b: b["parts"]["indexes"].clear(), "索引"),
    (lambda a, b: b["parts"]["columns"].clear(), "欄位"), (lambda a, b: b.update(invalid=1), "失效的索引")])
def test_missing_things_are_a_problem(change, word):
    r = both(change)
    assert len(r["bad"]) == 1 and word in r["bad"][0]


@pytest.mark.parametrize("change,word", [
    (lambda a, b: a["tables"]["a"].update(rows=12, hash="9"), "正式 12 筆"), (lambda a, b: a["tables"]["a"].update(hash="9"), "內容有更新"),
    (lambda a, b: b["tables"]["a"].update(rows=11, hash="9"), "比正式 10 筆多"), (lambda a, b: a["tables"].pop("a"), "正式沒有資料表 a")])
def test_writes_after_the_restore_point_only_need_a_look(change, word):
    r = both(change)
    assert r["bad"] == [] and len(r["look"]) == 1 and word in r["look"][0]


def test_refuses_the_same_database_and_hides_the_address(monkeypatch, capsys):
    monkeypatch.setenv("LIVE_DATABASE_URL", "postgresql://u:secret@h/x")
    monkeypatch.setenv("RESTORED_DATABASE_URL", "postgresql://u:secret@h/x")
    assert rc.main([]) == 2
    monkeypatch.setenv("RESTORED_DATABASE_URL", "postgresql://u:secret@h2/x")
    monkeypatch.setattr(rc, "snapshot", lambda *a: (_ for _ in ()).throw(RuntimeError("secret@h2")))
    assert rc.main([]) == 2 and "secret" not in capsys.readouterr().out


@pytest.mark.skipif(not os.environ.get("PGOP_URL"), reason="需要本機暫時 Postgres")
def test_against_a_real_database(monkeypatch, capsys):
    import psycopg2
    url = os.environ["PGOP_URL"]
    con = psycopg2.connect(url)
    con.autocommit = True
    cur = con.cursor()
    try:
        for d in ("rc_live", "rc_back"):
            cur.execute(f"DROP DATABASE IF EXISTS {d}")
        cur.execute("CREATE DATABASE rc_live")
        live = url.replace("/postgres?", "/rc_live?")
        c = psycopg2.connect(live)
        c.cursor().execute("CREATE TABLE t (id int primary key, x text); CREATE INDEX t_x ON t (x); INSERT INTO t SELECT g, 'v' || g FROM generate_series(1, 500) g; CREATE TABLE \"有空 格\" (a int)")
        c.commit()
        c.close()
        cur.execute("CREATE DATABASE rc_back TEMPLATE rc_live")
        back = url.replace("/postgres?", "/rc_back?")
        monkeypatch.setenv("LIVE_DATABASE_URL", live)
        monkeypatch.setenv("RESTORED_DATABASE_URL", back)
        assert rc.main([]) == 0 and "2 張完全相同" in capsys.readouterr().out
        c = psycopg2.connect(back)
        c.cursor().execute("DROP INDEX t_x; UPDATE t SET x='z' WHERE id=3")
        c.commit()
        c.close()
        assert rc.main([]) == 1
        o = capsys.readouterr().out
        assert "少了索引" in o and "內容有更新" in o and "v3" not in o
    finally:
        for d in ("rc_live", "rc_back"):
            cur.execute(f"DROP DATABASE IF EXISTS {d}")
        con.close()
