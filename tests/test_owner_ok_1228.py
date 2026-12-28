"""OWNER-1228-OK：站主 12/28 同意的項目（第 8、9、15、16 項，引擎決定 4、5）。到價提醒的測試在 test_member_alerts.py。"""
import csv
import io
from datetime import datetime, timedelta

import pytest

import app
import calendar_store as cs
import members
import protect
import realtime
import records
import scheduled_jobs as sj
from tests.test_kline_drawings_1226 import two  # noqa: F401


@pytest.fixture(autouse=True)
def _clean():
    protect.clear_cache()
    yield
    protect.clear_cache()




def test_calendar_owner_only_items():
    ev = [{"id": f"{k}:2026-12-29"} for k in ("boj_rate", "cn_lpr", "ecb_rate", "tw_cpi")]
    assert [e["id"].split(":")[0] for e in cs._visible(ev, False)] == ["ecb_rate", "tw_cpi"]
    assert cs._visible(ev, True) == ev
    keys = lambda owner: {s["key"] for s in cs.source_status(owner)}
    assert not keys(False) & {"cb_boj", "cb_lpr"} and {"cb_boj", "cb_lpr"} <= keys(True)
    assert cs.history("boj_rate") == {} and cs.history("cn_lpr") == {}
    import calendar_macro as cm
    ids = {e["id"].split(":")[0] for e in cm.ev_cb("2026-01-01", "2027-12-31")}
    assert set(cs._OWNER_EV) <= ids                     # id 開頭改名時這裡會失敗，不會默默放給會員


def test_performance_is_owner_only():
    assert "/api/performance" not in protect.MEMBER_GET_RULES
    import assets
    page = assets.strip_owner_only(open(assets.SRC, encoding="utf-8").read())
    assert 'id="page-perf"' not in page and "function p9Draw" not in page
    assert "const X9_CARD" in page and "var _x9=" in page          # 會員頁其他地方要用的不可一起拿掉


def _snap(hm, cov):
    t = realtime.now_tpe().replace(hour=int(hm[:2]), minute=int(hm[3:]), second=0, microsecond=0)
    return {"at": t.timestamp(), "coverage": cov, "n_ok": 1}


class _Meta:
    def __init__(self, old):
        self.old = old

    def get_meta(self, k, d=None):
        return self.old


def test_auction_round_keeps_the_last_full_snapshot(monkeypatch):
    base = realtime.now_tpe().replace(second=0, microsecond=0)
    at = lambda hm: monkeypatch.setattr(realtime, "now_tpe", lambda: base.replace(hour=int(hm[:2]), minute=int(hm[3:])))
    at("13:26")
    assert sj._auction_keeps_old(_Meta(_snap("13:20", 0.95)), _snap("13:26", 0.02)) is True
    assert realtime.snap_max_age() == 960
    assert sj._auction_keeps_old(_Meta(_snap("13:20", 0.95)), _snap("13:26", 0.6)) is False       # 這一輪夠用：照存最新的
    assert sj._auction_keeps_old(_Meta(_snap("13:20", 0.2)), _snap("13:26", 0.02)) is False       # 前一輪本來就不完整
    assert sj._auction_keeps_old(_Meta(_snap("12:40", 0.95)), _snap("13:26", 0.02)) is False      # 太舊
    old = _snap("13:20", 0.95)
    old["at"] -= 86400
    assert sj._auction_keeps_old(_Meta(old), _snap("13:26", 0.02)) is False                       # 昨天的
    at("11:00")
    assert sj._auction_keeps_old(_Meta(_snap("10:55", 0.95)), _snap("11:00", 0.02)) is False      # 盤中照舊存最新一輪
    assert realtime.snap_max_age() == 600


def test_export_has_only_own_input(two):
    (a, ca), (b, _) = two
    with members._store()._conn() as c:
        for t in ("member_watch", "member_alerts", "member_records"):
            c.execute(f"DELETE FROM {t} WHERE sub IN (?, ?)", (a, b))
        for s, code in ((a, "9901"), (b, "9902")):
            c.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?, '我的', ?, '測試股', 'TSE', '2026-12-28T01:00:00')", (s, code))
            records.save(c, s, code, 0, records.clean({"note": "=1+1\n第二行", "q": 1000, "p": 12.5}), "2026-12-28")
    members.set_alert(a, "9901", "測試股", "TSE", "20", None)
    with members._store()._conn() as c:
        text = records.to_csv(records.export_rows(c, a))
    assert text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text[1:])))
    assert tuple(rows[0]) == records.EXPORT_COLS and {r[2] for r in rows[1:]} == {"9901"}      # 只有自己的
    assert [r[0] for r in rows[1:]] == ["自選股", "持股與筆記", "到價提醒"]
    assert rows[2][3:7] == ["測試股", "1000", "12.5", "'=1+1\n第二行"] and rows[3][7] == "20.0"
    r = ca.get(f"/api/my/export?sub={b}")               # 網址帶別人的帳號也沒用
    assert r.status_code == 200 and r.get_data(as_text=True) == text and "no-store" in r.headers["Cache-Control"]
    assert app.app.test_client().get("/api/my/export").status_code == 401
