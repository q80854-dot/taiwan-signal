"""站主可調設定、站內公告、開放自動交易前的驗收與會員新設定（12/31）。"""
import os
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import control_room as cr  # noqa: E402
import members  # noqa: E402
import release_origin as ro  # noqa: E402
import site_settings as ss  # noqa: E402
import usage_watch  # noqa: E402
from tests._appsrc import dashboard_part  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class Mem:
    def __init__(self):
        self.d, self.down = {}, False

    def read_meta(self, k):
        if self.down:
            return "error", None
        return ("ok", self.d[k]) if k in self.d else ("missing", None)

    def set_meta(self, k, v):
        self.d[k] = v


@pytest.fixture
def mem(monkeypatch):
    m = Mem()
    monkeypatch.setattr(ss, "_store", lambda: m)
    ss._mem.update(at=0.0, v=None)
    yield m
    ss._mem.update(at=0.0, v=None)


def test_only_listed_values_are_accepted(mem):
    assert ss.get("cap") == 30
    ss.put("cap", 40)
    assert ss.get("cap") == 40 and mem.d[ss.KEY]["set"] == {"cap": 40}
    for k, v in (("cap", 41), ("cap", True), ("cap", "40"), ("cap", None), ("nope", 1), ("owner_days", 30), ("member_days", 365)):
        with pytest.raises(ValueError):
            ss.put(k, v)
    ss.put("cap", 30)                                  # 改回預設就不留紀錄
    assert mem.d[ss.KEY]["set"] == {}


def test_failed_write_is_an_error_and_keeps_the_old_value(mem, monkeypatch):
    ss.put("cap", 40)
    monkeypatch.setattr(mem, "set_meta", lambda k, v: False)
    with pytest.raises(RuntimeError):
        ss.put("cap", 20)
    assert ss.get("cap") == 40


def test_warn_cannot_exceed_limit(mem):
    with pytest.raises(ValueError):
        ss.put("limit_codes", 300)
    ss.put("warn_codes", 200)
    ss.put("limit_codes", 300)
    with pytest.raises(ValueError):
        ss.put("warn_codes", 400)
    assert (usage_watch.warn_codes(), usage_watch.limit_codes()) == (200, 300)


def test_bad_stored_values_fall_back(mem):
    mem.d[ss.KEY] = {"set": {"cap": 99999, "owner_days": "x", "member_days": 7}, "notices": ["bad", {"id": 1}]}
    assert (ss.get("cap"), ss.get("owner_days"), ss.get("member_days"), ss.notices()) == (30, 7, 7, [])


def test_db_down_keeps_last_value_and_refuses_to_save(mem):
    ss.put("cap", 20)
    mem.down = True
    ss._mem["at"] = 0.0
    assert ss.get("cap") == 20
    before = dict(mem.d)
    with pytest.raises(RuntimeError):
        ss.put("cap", 50)
    assert mem.d == before


def test_login_days_only_get_shorter(mem):
    assert (members.session_ttl(False), members.session_ttl(True)) == (members.SESSION_TTL, members.OWNER_SESSION_TTL)
    ss.put("member_days", 1)
    ss.put("owner_days", 1)
    assert members.session_ttl(False) == members.session_ttl(True) == 86400


def test_notice_life_cycle(mem):
    v = ss.post_notice("維護通知", "週六 10:00 起\n約 5 分鐘", 1)
    n = v["notices"][0]
    assert n["on"] and ss.notices()[0]["t"] == "維護通知"
    assert ss.notices(time.time() + 2 * 86400) == []    # 到期自動不顯示
    for a in (("", "x", 1), ("x", "", 1), ("x" * 41, "x", 1), ("x", "x", 2), ("x", "x" * 401, 1)):
        with pytest.raises(ValueError):
            ss.post_notice(*a)
    ss.post_notice("二", "x", 3)
    ss.post_notice("三", "x", 3)
    with pytest.raises(ValueError):
        ss.post_notice("四", "x", 3)
    ss.end_notice(n["id"])
    assert [x["t"] for x in ss.notices()] == ["三", "二"]
    with pytest.raises(ValueError):
        ss.end_notice(n["id"])


def _rows(monkeypatch, must="ok", advise="todo"):
    m = {"ok": True, "todo": False, "unk": None}
    monkeypatch.setattr(cr, "_account", lambda: [("登入", "甲", cr.MUST, True, ""), ("下單", "乙", cr.MUST, m[must], "先做乙")])
    monkeypatch.setattr(cr, "_system", lambda: [("系統", "丙", cr.ADVISE, m[advise], "")])


@pytest.mark.parametrize("s", ["todo", "unk"])
def test_go_live_needs_every_must_item(monkeypatch, s):
    _rows(monkeypatch, s)
    assert cr.readiness()["left"] == ["乙"] and "乙" in cr.go_live_block()


def test_go_live_open_when_only_advice_is_left(monkeypatch):
    _rows(monkeypatch)
    assert cr.go_live_block() == ""


def test_go_live_closed_when_check_breaks(monkeypatch):
    def boom():
        raise RuntimeError
    monkeypatch.setattr(cr, "readiness", boom)
    assert cr.go_live_block()


def test_real_table_is_not_all_green_by_default():
    r = cr.readiness()
    assert r["must"] == 10 and "登入網站要手機 6 位數" in r["left"]
    assert all(x["s"] in ("ok", "todo", "unk") and x["how"] for x in r["rows"])


def test_broker_secret_on_site_fails_the_check(monkeypatch):
    def state():
        return next(x["s"] for x in cr.readiness()["rows"] if x["name"] == "網站裡沒有券商帳密")
    for k in cr.BROKER_ENV:
        monkeypatch.delenv(k, raising=False)
    assert state() == "ok"
    monkeypatch.setenv("FUBON_PASSWORD", "x")
    assert state() == "todo"


def test_auto_gate_only_applies_to_real_account():
    s = (ROOT / "order_desk.py").read_text(encoding="utf-8")
    i = s.index("control_room.go_live_block()")
    assert '_env() == "prod"' in s[i - 80:i]


def test_repo_guard(monkeypatch):
    d = {"o/r": {"private": False}, "o/r/branches/main": {"protected": True}}
    assert ro.guard("o/r", d.__getitem__) == {"private": False, "main": True}
    assert ro.guard("o/r", {}.__getitem__) == {"private": None, "main": None}


def test_member_prefs_round_trip():
    f = members._sanitize_prefs
    assert f({"ovh": ["cal", "inst", "x", 3]})["ovh"] == ["inst", "cal"] and f({"ovh": []})["ovh"] == []
    assert f({"amt": "hide"})["amt"] == "hide" and "amt" not in f({"amt": "zz"})
    js = dashboard_part("38-misc-fundamentals.js")
    front = re.findall(r"\['(\w+)','", js.split("const OV_PARTS=[", 1)[1].split("];", 1)[0])
    assert tuple(front) == members._PREF_OVH
    css = dashboard_part("15r-style-personal.html")
    assert all(f"data-ovh~={k}]" in css for k in front)


def test_notices_only_reach_signed_in_people():
    s = (ROOT / "members.py").read_text(encoding="utf-8")
    assert '"notices": site_settings.notices() if u else []' in s


def test_owner_panel_code_is_owner_only():
    js = dashboard_part("40m-site-settings.js")
    assert js.startswith("/*owner-only:start") and js.rstrip().endswith("/*owner-only:end*/")


def test_method_page_keeps_exact_thresholds_for_the_owner():
    import assets
    from tests._appsrc import dashboard_part
    s = dashboard_part("20-")
    member = assets.strip_owner_only(s)
    for w in ("75 分", "65～74", "3 倍 ATR", "本金約 2%", "本金 6%", "最多 5 檔"):
        assert w in s and w not in member, w
    assert "都達到門檻，才成為正式訊號" in member
