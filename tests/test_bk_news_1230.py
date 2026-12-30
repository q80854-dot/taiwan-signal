"""重大訊息：上櫃備援、空清單當成沒讀到、自選股公告含上櫃（2026-12-30）。全部離線。"""
from datetime import datetime, timedelta, timezone

import pytest

import backup_sources as bs
import fundamentals as fu
import material_news as mn
from state_store import store
from tests.test_kline_drawings_1226 import H, two  # noqa: F401  兩個登入會員

NOW = datetime.now(timezone(timedelta(hours=8)))
ROC = lambda d, s="": f"{d.year - 1911}{s}{d.month:02d}{s}{d.day:02d}"
HEAD = "出表日期,發言日期,發言時間,公司代號,公司名稱,主旨 ,符合條款,事實發生日,說明\n"


def _csv(code="9901", day=None, t="101500", subject="公告董事會決議", head=HEAD):
    day = day or ROC(NOW)
    return (head + f'"{day}","{day}","{t}","{code}","測試","{subject}","x","{day}","說明"\n').encode("utf-8-sig")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    bs._reset_for_tests()
    mn.ensure_table()
    old = store.get_meta("material_news_last_poll")
    with store._conn() as c:
        c.execute("DELETE FROM material_news WHERE code LIKE '99%'")
    monkeypatch.setattr(mn, "_note", lambda *a, **k: None)
    yield
    bs._reset_for_tests()
    store.set_meta("material_news_last_poll", old)
    with store._conn() as c:
        c.execute("DELETE FROM material_news WHERE code LIKE '99%'")


def _net(monkeypatch, files, asked=None):
    def read(url, total):
        (asked if asked is not None else []).append(url)
        v = files.get(url, ValueError("HTTP 500"))
        if isinstance(v, Exception):
            raise v
        return v
    monkeypatch.setattr(bs, "_read", read)


@pytest.mark.parametrize("mk,url", [("上市", bs.MOPS_NEWS), ("上櫃", bs.MOPS_NEWS_OTC)])
@pytest.mark.parametrize("main", [([], False), ([], True)])
def test_feed_uses_backup_when_main_fails_or_is_empty(monkeypatch, mk, url, main):
    monkeypatch.setattr(mn, "_fetch_official", lambda m: main)
    _net(monkeypatch, {url: _csv()})
    rows, ok = mn.fetch_feed(mk)
    assert ok and [(x["code"], x["market"], x["date"], x["time"], x["subject"]) for x in rows] == [
        ("9901", mk, NOW.strftime("%Y-%m-%d"), "10:15:00", "公告董事會決議")]


@pytest.mark.parametrize("mk", ["上市", "上櫃"])
def test_empty_list_without_backup_is_not_read(monkeypatch, mk):
    """官方回空清單、備援也沒有：不能說成「今天沒有公告」。"""
    monkeypatch.setattr(mn, "_fetch_official", lambda m: ([], True))
    _net(monkeypatch, {})
    assert mn.fetch_feed(mk) == ([], False)


def test_normal_feed_never_asks_backup(monkeypatch):
    asked = []
    _net(monkeypatch, {}, asked)
    monkeypatch.setattr(mn, "_fetch_official", lambda m: ([{"code": "9901"}], True))
    assert mn.fetch_feed("上櫃")[1] and mn.fetch_feed("上市")[1] and not asked


def test_csv_header_spaces_slash_dates_and_bad_header(monkeypatch):
    raw = bs.news_rows(_csv(day=ROC(NOW, "/"), t="9:05:00"))
    x = mn.parse_row(raw[0], "上櫃")
    assert (x["date"], x["time"]) == (NOW.strftime("%Y-%m-%d"), "09:05:00")
    assert mn._roc_date("115/1/2") == "2026-01-02" and mn._roc_date("1150102") == "2026-01-02"
    assert mn._roc_date("115/13/40") is None and mn._roc_date("a/b/c") is None
    with pytest.raises(ValueError, match="標題"):
        bs.news_rows(_csv(head=HEAD.replace("主旨 ", "標題")))


def test_refused_host_is_not_asked_again_for_other_files(monkeypatch):
    asked = []
    _net(monkeypatch, {bs.MOPS_NEWS: bs.Refused("HTTP 403"), bs.MOPS_NEWS_OTC: _csv()}, asked)
    assert bs.listed_news() is None and bs.otc_news() is None
    assert asked == [bs.MOPS_NEWS]                       # 同一台主機拒絕後，另一個檔案也不問


def test_backup_row_does_not_duplicate_archived_news():
    a = mn.parse_row({"公司代號": "9901", "主旨": "公告 董事會", "發言日期": ROC(NOW), "發言時間": "101500"}, "上櫃")
    assert len(mn.archive([a])) == 1
    assert mn.archive([dict(a, subject="公告董事會", backup=True)]) == []           # 排版不同的同一則
    assert len(mn.archive([dict(a, time="10:16:00", backup=True)])) == 1
    assert len(mn.archive([dict(a, subject="公告更換會計師", backup=True)])) == 1        # 同一秒、不同主旨是兩則，都要存
    b = dict(a, code="9902", subject="公告 停工")
    assert len(mn.archive([dict(b, subject="公告停工", backup=True)])) == 1 and mn.archive([b]) == []      # 備援先存、主來源後到


def test_watch_window_is_seven_days_including_today():
    _put("9902", "上櫃", "第七天", 6); _put("9902", "上櫃", "第八天", 7)
    assert [r["subject"] for r in mn.watch_rows({"9902"})[0]] == ["第七天"]


def test_poll_keeps_last_read_time_per_market(monkeypatch):
    store.set_meta("material_news_last_poll", {"at": "2026-12-30T01:00:00+00:00", "ok": {"上市": True, "上櫃": True}})
    monkeypatch.setattr(mn, "fetch_feed", lambda m: ([], m == "上市"))
    mn.poll()
    p = store.get_meta("material_news_last_poll")
    assert p["ok_at"]["上櫃"] == "2026-12-30T01:00:00+00:00" and p["ok_at"]["上市"] == p["at"]


def _polled(**ago):
    n = datetime.now(timezone.utc)
    store.set_meta("material_news_last_poll", {"at": n.isoformat(), "ok": {}, "ok_at": {
        k: (n - timedelta(minutes=v)).isoformat() for k, v in ago.items()}})


def _put(code, market, subject, back=0):
    d = NOW - timedelta(days=back)
    mn.archive([mn.parse_row({"公司代號": code, "公司名稱": "測試", "主旨": subject, "發言日期": ROC(d), "發言時間": "101500"}, market)])


def test_watch_news_includes_otc_and_tells_unread_market(two, monkeypatch):  # noqa: F811
    import app as A
    a = two[0][1]
    _put("9902", "上櫃", "公告停工"); _put("9903", "上市", "公告股利"); _put("9904", "上櫃", "別人的公告"); _put("9902", "上櫃", "舊公告", 9)
    monkeypatch.setattr(A, "_member_own_codes", lambda: {"9902", "9903"})
    monkeypatch.setattr(fu, "fetch_all_news_rows_with_status", lambda: (_ for _ in ()).throw(AssertionError("不該向外抓")))
    _polled(上市=5, 上櫃=5)
    j = a.get("/api/news/watch").get_json()
    assert {(n["code"], n["market"], n["negative"]) for n in j["news"]} == {("9902", "上櫃", True), ("9903", "上市", False)}
    assert j["source_ok"] is True and j["down"] == [] and j["days"] == 7
    ev = [e for e in a.get("/api/events").get_json()["events"] if e.get("ticker") == "9902"]
    assert len(ev) == 1 and ev[0]["ts"] == datetime(NOW.year, NOW.month, NOW.day, 2, 15, tzinfo=timezone.utc).isoformat()
    _polled(上市=5, 上櫃=90)
    j = a.get("/api/news/watch").get_json()
    assert j["source_ok"] is False and j["down"] == ["上櫃"] and len(j["news"]) == 2
    assert a.get("/api/events?t=2").get_json().get("watch_news_unread") is True


def test_report_feed_empty_list_uses_backup_or_reports_failure(monkeypatch):
    class R:
        status_code = 200
        json = staticmethod(lambda: [])
    monkeypatch.setattr(fu.source_client, "get", lambda *a, **k: R())
    monkeypatch.setattr(fu, "_cache", {})
    _net(monkeypatch, {})
    assert fu.fetch_all_news_rows_with_status() == ([], False)
    bs._reset_for_tests()
    monkeypatch.setattr(fu, "_cache", {})
    _net(monkeypatch, {bs.MOPS_NEWS: _csv(subject="公告停工")})
    rows, ok = fu.fetch_all_news_rows_with_status()
    assert ok and rows == [{"code": "9901", "name": "測試", "subject": "公告停工", "time": "101500", "date": ROC(NOW), "negative": True}]
