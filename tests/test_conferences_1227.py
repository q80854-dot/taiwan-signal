"""法說會行事曆（12/27）：日期只取公告內文寫明的，對不上格式就不猜；更正／取消不默默蓋掉。"""
from datetime import datetime, timedelta

import pytest

import material_news as mn

DOC = ("1.召開法人說明會之日期：{d}\n2.召開法人說明會之時間：14 時 30 分\n"
       "3.召開法人說明會之地點：線上\n4.法人說明會擇要訊息：營運概況")


@pytest.mark.parametrize("d,want", [
    ("116/01/15", ("2027-01-15", None)), ("116/1/5", ("2027-01-05", None)),
    ("116/01/13~116/01/15", ("2027-01-13", "2027-01-15")), ("116/01/13 至 116/01/14", ("2027-01-13", "2027-01-14"))])
def test_reads_only_the_stated_date(d, want):
    r = mn.parse_conference(DOC.format(d=d), "2026-12-25")
    assert (r["date"], r["end"], r["time"]) == (*want, "14:30")


@pytest.mark.parametrize("d", ["116/13/01", "116/02/30", "另行公告", "116/01/15 或 116/01/20", "119/01/15", "110/01/15", "116/01/20~116/01/10", ""])
def test_never_guesses(d):
    assert mn.parse_conference(DOC.format(d=d), "2026-12-25") is None


def test_time_zero_means_not_filled():
    t = DOC.format(d="116/01/15").replace("14 時 30 分", "0 時 0 分")
    assert mn.parse_conference(t, "2026-12-25")["time"] == ""
    assert mn.parse_conference("公司受邀參加法說會", "2026-12-25") is None


def _row(code, ann, tm, subject, d=None):
    return {"code": code, "name": "測試" + code, "market": "TWSE", "date": ann, "time": tm, "subject": subject, "clause": "第12款",
            "fact_date": None, "detail": DOC.format(d=d) if d else "說明", "category": "財報／營收", "level": "low"}


def test_list_keeps_corrections_visible(monkeypatch):
    now = datetime.now(mn._TPE)
    ann = [(now - timedelta(days=n)).strftime("%Y-%m-%d") for n in range(4)]
    m = now + timedelta(days=20)
    roc = lambda x: f"{x.year - 1911}/{x.month:02d}/{x.day:02d}"
    mn.archive([_row("7701", ann[3], "10:00:00", "受邀參加法人說明會", roc(m)),
                _row("7701", ann[1], "10:00:00", "更正法人說明會日期", roc(m + timedelta(days=1))),
                _row("7702", ann[2], "10:00:00", "召開法人說明會", roc(m)), _row("7702", ann[2], "11:00:00", "召開法人說明會（英文版）", roc(m)),
                _row("7703", ann[2], "09:00:00", "取消法人說明會", roc(m)), _row("7704", ann[2], "09:00:00", "召開法說會，日期另行公告")])
    d = mn.conferences()
    got = {(x["code"], x["changed"]) for x in d["items"] if x["code"].startswith("770")}
    assert got == {("7701", True), ("7701", False), ("7702", False)} and len([x for x in d["items"] if x["code"] == "7702"]) == 1
    assert {x["code"] for x in d["unparsed"]} >= {"7703", "7704"} and all("detail" not in x for x in d["items"])


def test_cache_shares_result_and_does_not_keep_failures(monkeypatch):
    mn._conf_memo.clear()
    n = []
    monkeypatch.setattr(mn, "conferences", lambda: n.append(1) or {"items": []})
    assert mn.conferences_cached() is mn.conferences_cached() and len(n) == 1
    mn._conf_memo.clear()
    monkeypatch.setattr(mn, "conferences", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        mn.conferences_cached()
    assert not mn._conf_memo
