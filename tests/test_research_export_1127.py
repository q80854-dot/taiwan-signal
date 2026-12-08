"""週報 2026-11-27 P2-5：唯讀研究匯出——未授權拒絕、CSV 公式注入防護、日期範圍、checksum 可重現、
無敏感資訊標頭。使用測試 fixture（ZZ 前綴、2031 年日期），不碰正式資料。"""
import csv, hashlib, io, time, uuid
import pytest
import members
import shadow
import app as app_module
from tests.test_shadow_lineage import _row, _clear

TK = ("ZZX1.TW", "ZZX2.TW", "ZZX3.TW")


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setattr(shadow, "_add_sector_rel", lambda rows: None)
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    _clear(*TK)
    r1 = _row(TK[0], day="2031-02-01"); r1["name"] = "=HYPERLINK(\"http://x\")"
    shadow._insert([r1, _row(TK[1], day="2031-02-05"), _row(TK[2], day="2031-03-01")])
    yield app_module.app.test_client()
    _clear(*TK)


def _login(c, email):
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, email, "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


URL = "/api/admin/shadow/export.csv"


def test_unauthorized_rejected(cl):
    assert cl.get(URL).status_code in (401, 403)
    _login(cl, "nobody@example.com")
    assert cl.get(URL).status_code == 403


def test_csv_safe_unit():
    assert shadow._csv_safe("=1+1") == "'=1+1"
    assert shadow._csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert shadow._csv_safe("+cmd") == "'+cmd" and shadow._csv_safe("-x") == "'-x"
    assert shadow._csv_safe("-1.25") == "-1.25" and shadow._csv_safe(-1.25) == -1.25
    assert shadow._csv_safe("台積電") == "台積電" and shadow._csv_safe(None) is None


def test_date_range_injection_and_checksum(cl):
    _login(cl, "owner-default@example.test")
    r = cl.get(URL + "?from=2031-02-01&to=2031-02-28")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    rows = list(csv.DictReader(io.StringIO(body.lstrip("﻿"))))
    mine = [x for x in rows if x["ticker"] in TK]
    assert sorted(x["ticker"] for x in mine) == [TK[0], TK[1]]           # 03-01 被範圍排除
    assert all("2031-02-01" <= x["bar_date"] <= "2031-02-28" for x in rows)
    assert next(x for x in mine if x["ticker"] == TK[0])["name"].startswith("'=")
    h = r.headers
    assert h["X-Checksum-SHA256"] == hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert h["X-Schema-Version"] == shadow.EXPORT_SCHEMA_VERSION and int(h["X-Rows"]) == len(rows)
    assert h["X-Date-Range"] == "2031-02-01..2031-02-28" and h["Cache-Control"] == "no-store"
    r2 = cl.get(URL + "?from=2031-02-01&to=2031-02-28")                  # 相同資料快照 → 相同 checksum
    assert r2.headers["X-Checksum-SHA256"] == h["X-Checksum-SHA256"]
    joined = " ".join(f"{k}:{v}" for k, v in h.items()).lower()
    assert "secret" not in joined and "token" not in joined and "@" not in joined


@pytest.mark.parametrize("qs", ["?from=2031/02/01", "?to=20310201", "?from=2031-03-01&to=2031-02-01", "?from=1%27%20OR%201=1"])
def test_bad_dates_rejected(cl, qs):
    _login(cl, "owner-default@example.test")
    assert cl.get(URL + qs).status_code == 400


@pytest.mark.parametrize("qs", ["?from=２０３１-０２-０１", "?to=2031-13-45", "?from=2031-02-30"])
def test_non_ascii_or_impossible_dates_rejected(cl, qs):
    _login(cl, "owner-default@example.test")
    assert cl.get(URL + qs).status_code == 400
