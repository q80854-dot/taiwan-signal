"""當時看得到什麼（站主唯讀）：給時刻就回那時的官方版本；沒紀錄、還沒取得、原始檔沒保存都照實說。"""
import random
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from engine import asof, catalog, observe
from tests.test_engine_s2_1226 import DS, D, NEXT, NIGHT, clean, resp, store, t86  # noqa: F401

DAY = "2026-12-24"
FIVE = NIGHT.replace(hour=17)


def _seed(n=8):
    codes = [str(1101 + i) for i in range(n)]
    a = [(c, "測試股", "1000", "0", str(1000 + i)) for i, c in enumerate(codes)]
    b = [(c, "測試股", "1000", "0", str(2000 + i)) for i, c in enumerate(codes)]
    observe.capture(DS, D, "1750", FIVE, resp(t86(a)))
    observe.capture(DS, D, "2250", NIGHT, resp(t86(b)))
    observe.capture(DS, D, "0720", NEXT, resp(t86(b)))
    return codes


def test_twenty_samples_return_the_version_of_that_moment():
    codes, R = _seed(), random.Random(1)
    for _ in range(20):
        i, late = R.randrange(len(codes)), R.random() < .5
        t = (NIGHT if late else FIVE) + timedelta(minutes=R.randrange(0, 300 if late else 299))
        d = asof.look("inst_tse", DAY, t.strftime("%Y-%m-%d %H:%M"), codes[i])
        assert d["state"] == "ok" and d["same"] is late
        assert str((2000 if late else 1000) + i) in d["then"]["row"].values() and str(2000 + i) in d["now"]["row"].values()
        assert [(x["then"], x["now"]) for x in d["changed"]] == ([] if late else [(str(1000 + i), str(2000 + i))])
        assert d["then"]["since"] == ("2026-12-24 22:50" if late else "2026-12-24 17:50"), "這個版本第一次取得的時間"


def test_says_so_when_there_is_nothing():
    assert asof.look("inst_tse", DAY, "2026-12-24 20:00")["state"] == "none"
    codes = _seed()
    d = asof.look("inst_tse", DAY, "2026-12-24 10:00", codes[0])
    assert d["state"] == "not_yet" and d["then"] is None and d["first"] == "2026-12-24 17:50"
    assert asof.look("inst_tse", DAY, "2026-12-24 20:00", "9999")["then"]["row"] is None
    with store._conn() as c:
        c.execute("DELETE FROM engine_raw")
    d = asof.look("inst_tse", DAY, "2026-12-24 20:00", codes[0])
    assert d["state"] == "ok" and d["then"]["kept"] is False and d["then"]["row"] is None, "原始檔不在就說不在，不拿別版代替"


@pytest.mark.parametrize("a", [("nope", DAY, "2026-12-24 20:00"), ("inst_tse", "x", "2026-12-24 20:00"), ("inst_tse", DAY, "")])
def test_bad_input(a):
    with pytest.raises(ValueError):
        asof.look(*a)


def test_month_dataset_and_every_dataset_is_reachable():
    for k, ds in catalog.DATASETS.items():
        assert asof.look(k, "2026-11" if ds.period == "month" else DAY, datetime.now().strftime("%Y-%m-%d %H:%M"))["state"] == "none"


def test_only_the_owner_page_may_read_it():
    root = Path(__file__).resolve().parents[1]
    bad = [str(p.relative_to(root)) for p in root.rglob("*.py") if "tests" not in p.parts and p.name != "asof.py" and p != root / "routes" / "admin.py"
           and "asof" in p.read_text(encoding="utf-8") and "engine" in p.read_text(encoding="utf-8") and "import asof" in p.read_text(encoding="utf-8")]
    assert not bad, bad


def test_endpoint_is_owner_only_and_checks_input(monkeypatch):
    import app
    from tests.test_page_use_1229 import _as
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "y")
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")
    monkeypatch.setattr(observe, "enabled", lambda: True)
    codes = _seed()
    c, u = app.app.test_client(), f"/api/admin/engine/asof?ds=inst_tse&day={DAY}&at=2026-12-24T20:00&code={codes[1]}"
    assert c.get(u).status_code in (401, 403)
    _as(c)
    assert c.get(u).status_code in (401, 403)
    _as(c, True)
    r = c.get(u)
    assert r.status_code == 200 and r.get_json()["changed"][0]["now"] == "2001"
    assert c.get("/api/admin/engine/asof?ds=x").status_code == 400
