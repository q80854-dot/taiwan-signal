"""12/29 自選股「籌碼」：上櫃法人、連續買賣天數、融資增減。只讀存檔；日期對不上就留空。資料虛構。"""
import pytest

import app as A
import chip_ranks
import members as M
import ui_data

D = ["2026-12-28", "2026-12-24", "2026-12-23", "2026-12-22"]          # 12/25 休市
v = lambda f, t: {"foreign": f, "trust": t, "total": f + t, "dealer": 0}


@pytest.fixture
def src(monkeypatch):
    chip_ranks._reset_for_test()
    monkeypatch.setattr(ui_data, "_inst_codes", lambda codes, since: {
        "9901": {D[0]: v(5, -1), D[1]: v(7, -2), D[2]: v(9, 3), D[3]: v(-1, 3)},
        "9902": {D[1]: v(5, 5), D[2]: v(5, 5)},                                   # 存檔比畫面上的買賣超舊一天
        "9911": {D[0]: v(-4, 0), D[1]: v(-4, 1)}})
    monkeypatch.setattr(chip_ranks, "_margin", lambda: {"TSE": (D[0], {"9901": [120, 100], "9902": [50, None]}), "OTC": (D[1], {"9911": [7, 9]})})
    yield monkeypatch
    chip_ranks._reset_for_test()


def rows():
    b = lambda c, mk, f: {"code": c, "market": mk, "inst_foreign": f, "inst_trust": f, "inst_total": f, "inst_date": D[0] if f else None}
    return [b("9901", "TSE", 5), b("9902", "TSE", 8), b("9911", "OTC", None), b("9903", "TSE", None)]


def test_streaks_otc_and_margin(src):
    r = rows()
    M._attach_chips(r, A._inst_streak)
    a, b, o, n = r
    assert (a["f_streak"], a["t_streak"], a["mg_bal"], a["mg_chg"], a["mg_date"]) == (3, -2, 120, 20, D[0])
    assert b["f_streak"] is None and b["inst_foreign"] == 8 and b["mg_bal"] == 50 and b["mg_chg"] is None        # 日期不同天：天數留空，不影響原本的數字
    assert (o["inst_foreign"], o["inst_total"], o["inst_date"], o["f_streak"], o["t_streak"], o["mg_chg"], o["mg_date"]) == (-4, -4, D[0], -2, 0, -2, D[1])
    assert n["f_streak"] is None and n["mg_bal"] is None and n["inst_foreign"] is None                            # 沒有資料就是空，不寫 0


def test_failures_leave_blanks(src):
    boom = lambda *a: (_ for _ in ()).throw(RuntimeError("host=db"))
    src.setattr(ui_data, "_inst_codes", boom)
    src.setattr(chip_ranks, "_margin", boom)
    r = rows()
    M._attach_chips(r, A._inst_streak)
    assert r[0]["inst_foreign"] == 5 and r[0]["f_streak"] is None and r[0]["mg_chg"] is None and r[2]["inst_foreign"] is None
