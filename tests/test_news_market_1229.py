"""12/29 全市場公告清單：日期、分類、搜尋、逐頁不漏不重、內文另取、會員可看、只讀資料庫。資料虛構。"""
from datetime import datetime, timedelta

import pytest

import app as appmod
import material_news as mn


@pytest.fixture
def feed(monkeypatch):
    mn.ensure_table()
    from state_store import store
    with store._conn() as c:
        c.execute("DELETE FROM material_news")
    d = lambda n: (datetime.now(mn._TPE) - timedelta(days=n)).strftime("%Y-%m-%d")
    row = lambda i, day, t, s, code="9901", nm="測試股A", mk="上市", det="說明": {
        "code": code, "name": nm, "market": mk, "date": d(day), "time": t, "subject": s, "clause": "", "fact_date": d(day), "detail": det,
        **dict(zip(("category", "level"), mn.classify(s)))}
    rows = [row(i, 0, "17:30:00", f"公告董事會決議第{i}號股利") for i in range(60)]                 # 同一秒 60 則：逐頁最容易漏的情況
    rows += [row(0, 1, "", "公告本公司現金增資 50%_折價", "9911", "測試櫃A", "上櫃", "長" * 3000), row(0, 6, "09:00:00", "公告本公司遭檢調搜索"),
             row(0, 7, "09:00:00", "公告更名"), row(0, 40, "09:00:00", "公告董事長異動")]
    mn.archive(rows)
    monkeypatch.setattr(mn, "_get", lambda *a, **k: pytest.fail("清單不該向外抓"))
    yield rows
    with store._conn() as c:
        c.execute("DELETE FROM material_news")


def test_pages_cover_everything_once_in_order(feed):
    got, cur, first = [], "", None
    for _ in range(5):
        r = mn.listing(7, cur=cur)
        first = first or r
        got += r["items"]
        cur = r["next"]
        if not cur:
            break
    assert len(got) == 62 == len({x["uid"] for x in got}) and first["total"] == 62       # 近 7 天含今天：第 7 天前那則不算
    assert [(x["date"], x["time"]) for x in got] == sorted(((x["date"], x["time"]) for x in got), reverse=True)
    assert dict(first["counts"]) == {"司法／調查": 1, "營運／資產": 1, "股利／股東會": 60} and "counts" not in mn.listing(7, cur=first["next"])
    assert all("detail" not in x for x in got)


def test_filters_and_search_treat_symbols_as_text(feed):
    n = lambda **k: [x["subject"] for x in mn.listing(**{"days": 90, **k})["items"]]
    assert n(cat="司法／調查") == ["公告本公司遭檢調搜索"] and n(q="9911") == n(q="測試櫃") == n(q="50%_") == ["公告本公司現金增資 50%_折價"]
    assert n(q="50%X") == [] and n(q="%") == ["公告本公司現金增資 50%_折價"] and n(q="' OR 1=1 --") == []
    assert mn.listing(days=9999)["days"] == 7 and len(mn.listing(7, cat="沒有這類")["items"]) == 50
    assert len(mn.listing(7, cur="亂填|x|y")["items"]) == 50                              # 游標格式不對就從頭


def test_detail_marks_text_cut_at_archive_limit(feed):
    it = {x["subject"]: x["uid"] for x in mn.listing(90, q="測試櫃")["items"]}
    a, b = mn.detail_of(it["公告本公司現金增資 50%_折價"]), mn.detail_of(mn.listing(90, q="檢調")["items"][0]["uid"])
    assert a["cut"] is True and b["cut"] is False and b["detail"] == "說明"
    assert mn.detail_of("x' OR '1'='1") is None and mn.detail_of("0" * 24) is None


def test_routes_and_failure_message(feed, monkeypatch):
    cl = appmod.app.test_client()
    j = cl.get("/api/news/market?days=1").get_json()
    assert j["total"] == 60 and j["next"] and "since" in j and "ok" in j
    assert cl.get("/api/news/detail?id=" + j["items"][0]["uid"]).get_json()["detail"] == "說明"
    assert cl.get("/api/news/detail?id=nope").status_code == 404
    import protect
    assert {"/api/news/market", "/api/news/detail"} <= protect.MEMBER_GET_RULES
    monkeypatch.setattr(mn, "listing", lambda *a: (_ for _ in ()).throw(RuntimeError("host=db password=x")))
    r = cl.get("/api/news/market?days=30")
    assert r.status_code == 503 and "host" not in r.get_data(as_text=True)
