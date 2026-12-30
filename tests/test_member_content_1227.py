"""12/27：會員自己寫的內容原樣存取、筆數上限、會員管理動作留紀錄、後台鎖定紀錄不被蓋掉、條款版本。"""
import hashlib
import re
from pathlib import Path

import pytest

import admin_auth
import drawings
import members
import records
from test_members import H, cl, login                      # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
TXT = {"t": "txt", "p": [["2026-12-01", 100.0]], "c": 1, "w": 2}


@pytest.fixture(autouse=True)
def _no_limits():
    import protect
    for d in (protect._rate, protect._heavy_rate, protect._denies, protect._banned):
        d.clear()


@pytest.mark.parametrize("note", ["9/3 broker API timed out，改用電話下單；停損 95", "password 記在保險箱", "Error: 我買太早了", "host=2330 目標"])
def test_own_text_is_returned_as_written(cl, note):
    login(cl)
    r = cl.put("/api/my/records", json={"code": "2330", "rev": 0, "note": note}, headers=H)
    assert r.get_json()["item"]["note"] == note
    assert cl.get("/api/my/records").get_json()["items"][0]["note"] == note
    r = cl.put("/api/my/drawings", json={"code": "2330", "rev": 0, "items": [dict(TXT, x=note[:80])]}, headers=H)
    assert r.status_code == 200
    assert cl.get("/api/my/drawings?code=2330").get_json()["items"][0]["x"] == note[:80]


def test_conflict_keeps_the_other_copy_as_written(cl):
    login(cl)
    cl.put("/api/my/records", json={"code": "2330", "rev": 0, "note": "API timed out"}, headers=H)
    r = cl.put("/api/my/records", json={"code": "2330", "rev": 0, "note": "b"}, headers=H)
    assert r.status_code == 409 and r.get_json()["item"]["note"] == "API timed out"


def test_scrub_still_covers_everything_else(cl):
    import protect
    from app import app
    for path, code, own in (("/api/my/records", 200, True), ("/api/my/records", 503, False),
                            ("/api/my/records", 400, False), ("/api/my/watchlist", 200, False), ("/api/admin/feedback", 200, False)):
        with app.test_request_context(path):
            assert protect.own_content(app.response_class(status=code)) is own


def test_limits_count_refilled_and_blank_rows(cl, monkeypatch):
    login(cl)
    monkeypatch.setattr(drawings, "MAX_CODES", 2)
    monkeypatch.setattr(drawings, "MAX_ROWS", 4)
    monkeypatch.setattr(records, "MAX_CODES", 2)
    monkeypatch.setattr(records, "MAX_ROWS", 4)
    one = [dict(TXT, x="a")]

    def put(code, rev, items):
        return cl.put("/api/my/drawings", json={"code": code, "rev": rev, "items": items}, headers=H).status_code
    assert [put(f"900{i}", 0, []) for i in range(5)] == [200] * 4 + [400]          # 空白列也有總數上限
    assert [put(f"900{i}", 1, one) for i in range(3)] == [200, 200, 400]           # 清空後再畫，一樣算進上限
    assert put("9000", 2, one * 2) == 200                                          # 已經有內容的，照常可以改
    assert put("9001", 2, []) == 200 and put("9002", 1, one) == 200                # 清掉一檔就能再畫一檔
    assert cl.put("/api/my/layouts", json={"rev": 0, "items": []}, headers=H).status_code == 200   # 範本不算在內

    def rec(code, rev, **k):
        return cl.put("/api/my/records", json=dict(k, code=code, rev=rev), headers=H).status_code
    assert [rec(f"900{i}", 0) for i in range(5)] == [200] * 4 + [400]
    assert [rec(f"900{i}", 1, note="a") for i in range(3)] == [200, 200, 400]


@pytest.mark.parametrize("body", [{"rev": 0, "items": [{"t": {"a": 1}}]}, {"rev": 0, "items": [{"t": ["tl"], "p": []}]}, {"rev": 2 ** 70, "items": []}])
def test_bad_shapes_are_400_not_500(cl, body):
    login(cl)
    assert cl.put("/api/my/drawings", json=dict(body, code="2317"), headers=H).status_code == 400


def test_member_admin_actions_are_kept(cl, monkeypatch):
    import owner_audit
    seen = []
    monkeypatch.setattr(owner_audit, "write", lambda a, route="", result="ok": seen.append((a, result)) or True)
    members.upsert_member("aud-1", "aud-1@example.com", "x")
    p = "/api/admin/members/"
    login(cl)                                                     # 一般會員：擋下，也不留紀錄（不能拿來灌紀錄）
    assert cl.post(p + "status", json={"sub": "aud-1", "disabled": True}, headers=H).status_code in (401, 403)
    assert seen == []
    monkeypatch.setattr(members, "is_owner", lambda m: bool(m) and m.get("sub") != "aud-1")
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    monkeypatch.setattr(admin_auth, "REQUIRED", False)
    for path, b in (("status", {"disabled": True}), ("status", {"disabled": False}), ("suspend", {"days": 3}), ("logout", {}), ("delete", {}), ("delete", {})):
        cl.post(p + path, json=dict(b, sub="aud-1"), headers=H)
    assert seen == [("member_disable", "ok"), ("member_enable", "ok"), ("member_suspend", "ok"), ("member_logout", "ok"),
                    ("member_delete", "ok"), ("member_delete", "http 404")]
    assert all(a in owner_audit.NAMES for a, _ in seen + [("feedback_status", ""), ("webhook_set", "")])
    assert "aud-1" not in repr(seen)


def test_lock_record_not_overwritten_before_loaded(monkeypatch):
    from state_store import store
    wrote = []
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: wrote.append(v) or True)
    monkeypatch.setattr(admin_auth, "_fail_load", {"ok": False, "try": 0.0})
    monkeypatch.setattr(admin_auth, "_fails", {"1.2.3.4": [admin_auth.time.time()]})
    admin_auth._save_fails()
    assert wrote == []
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", {}))
    admin_auth._fail_load["try"] = 0.0
    admin_auth._save_fails()
    assert len(wrote) == 1 and len(wrote[0]["ip"]) == 1


# 條款或隱私說明的文字有改，就要換 members.TERMS_VERSION（會員下次登入重新確認、已登入的會員看到一次提示），再更新這裡。
LEGAL = ("2026-12-29", "a294499e5d15b0c3")


def test_legal_text_and_version_move_together():
    h = hashlib.sha256((ROOT / "templates/legal.html").read_bytes()).hexdigest()[:16]
    assert (members.TERMS_VERSION, h) == LEGAL


def test_privacy_matches_what_we_store(cl):
    p = cl.get("/privacy").get_data(as_text=True)
    assert "登入後也會存到你的帳號" in p and "不會傳到伺服器）。</p>" not in p
    d = ROOT / "templates/dashboard"
    st = (d / "38-misc-fundamentals.js").read_text(encoding="utf-8")
    assert "圖表範本、個股筆記與持股成本、站內通知" in st
    ms = (d / "37-members-watchlist.js").read_text(encoding="utf-8")
    assert re.search(r"if\(pk\)\['v5-recent','is9-recent','tsCompare','ts_lv'\]", ms)
    assert "tsCompare" not in ms.split("function clearPrivateState")[1].split("\n}")[0]      # 暫時查不到身分時不清


def test_huge_numbers_are_rejected_not_500():
    import drawings
    import records
    for v in (10 ** 400, float("inf"), float("nan")):
        with pytest.raises(drawings.Bad):
            drawings.clean([{"t": "h", "p": [["2026-12-24", v]]}])
        with pytest.raises(records.Bad):
            records.clean({"q": 1000, "p": v})
