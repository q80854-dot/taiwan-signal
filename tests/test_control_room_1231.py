"""12/31 管控中心：站主每一種被鎖的情況都有出口、升級後自我檢查留紀錄、升級後全自動先停。"""
import time

import pytest

import control_room as cr
import security_selftest as st
from state_store import store


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for p in (cr.VER, "deploy_seen:"):
        for k in store.list_meta_prefix(p)[1]:
            store.delete_meta(k)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    yield
    for p in (cr.VER, "deploy_seen:"):
        for k in store.list_meta_prefix(p)[1]:
            store.delete_meta(k)


def _seen(ver, at):
    store.set_meta("deploy_seen:" + ver, {"at": at})


def _res(*bad):
    return {"at": time.time(), "items": [{"name": n, "s": "fail"} for n in bad] + [{"name": "標頭", "s": "ok"}]}


def test_history_and_rollback_target(monkeypatch):
    now = time.time()
    _seen("a" * 12, now - 900), _seen("c" * 12, now - 600), _seen("b" * 12, now - 60)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    cr.record(_res())
    monkeypatch.setenv("RENDER_GIT_COMMIT", "c" * 40)
    cr.record(_res("登入 cookie"))
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    u = cr.upgrades()
    assert [x["ver"][0] for x in u["list"]] == ["b", "c", "a"] and u["list"][0]["now"] and u["list"][0]["state"] == "none"
    assert u["list"][1]["state"] == "bad" and u["list"][1]["bad"] == ["登入 cookie"]
    assert u["back"] == "a" * 7, "沒通過檢查的那一版不建議退回"
    assert u["list"][1]["cfg"] == "same"


def test_auto_order_stops_after_upgrade_or_failed_check(monkeypatch):
    assert "升級" in cr.release_block("a" * 12)
    assert cr.release_block("b" * 12) == ""
    cr.record(_res("站主帳號保護"))
    assert "站主帳號保護" in cr.release_block("b" * 12) and cr.release_block(check=True)
    cr.record(_res())
    assert cr.release_block("b" * 12) == "" and store.get_meta(cr.VER + "b" * 12)["ever"] == ["站主帳號保護"]
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert "無法讀取" in cr.release_block("b" * 12), "讀不到就不送單"
    monkeypatch.delenv("RENDER_GIT_COMMIT")
    assert cr.release_block("") == ""


def test_keys_warn_before_owner_is_stuck(monkeypatch):
    monkeypatch.setattr(cr, "_binds", lambda: [{"app": "登入與重大操作", "left": 10, "readable": False}])
    assert cr.keys()[0] == "fail" and {x["name"]: x["s"] for x in cr.exits()}["加密金鑰被刪或換掉"] == "todo"
    monkeypatch.setattr(cr, "_binds", lambda: [{"app": "登入與重大操作", "left": 2, "readable": True}])
    assert cr.keys()[0] == "warn" and cr.exits()[0]["s"] == "todo"
    monkeypatch.setattr(cr, "_binds", lambda: [{"app": "登入與重大操作", "left": 10, "readable": True}])
    assert cr.keys()[0] == "ok" and cr.exits()[0]["s"] == "ok"
    monkeypatch.setattr(cr, "_binds", lambda: 1 / 0)
    assert cr.exits()[0]["s"] == "unk", "讀不到不能說已備妥"


def test_selftest_records_this_version():
    r = st.run("boot")
    assert any(i["k"] == "keys" for i in r["items"])
    v = store.get_meta(cr.VER + "b" * 12)
    assert v["n"] == len(r["items"]) and v["cfg"] == "f233cd85a876"


def test_view_has_no_secret(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "pw-should-not-appear-123")
    monkeypatch.setenv("STEPUP_SECRET_KEY", "k" * 40)
    t = repr(cr.view())
    assert "pw-should-not" not in t and "kkkk" not in t
