"""2026-11-30 自選股重大訊息公告：上市＋上櫃官方來源、存檔、分類、只列自選股；
並修正證交所欄位「主旨 」（尾端空格）造成公告全部讀不到的 bug。"""
import time

import pytest

import app as app_module
import material_news as mn
import members
from state_store import store

TWSE_ROW = {"出表日期": "1151130", "發言日期": "1151129", "發言時間": "114702", "公司代號": "9991",
            "公司名稱": "測甲", "主旨 ": "公告本公司財務長異動", "符合條款": "第6款", "事實發生日": "1151128",
            "說明": "1.人員別：財務長\r\n2.舊任者：甲\r\n3.新任者：乙"}
TPEX_ROW = {"Date": "1151129", "發言日期": "1151128", "發言時間": "70003", "SecuritiesCompanyCode": "9992",
            "CompanyName": "測乙", "主旨": "本公司股票自115年12月1日起列為全額交割股", "符合條款": "第11款",
            "事實發生日": "1151127", "說明": "說明"}


class _R:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code

    def json(self):
        return self._d


@pytest.fixture()
def clean():
    mn.ensure_table()
    with store._conn() as conn:
        conn.execute("DELETE FROM material_news WHERE code LIKE '999%'")
    old = store.get_meta("material_news_seeded")
    yield
    with store._conn() as conn:
        conn.execute("DELETE FROM material_news WHERE code LIKE '999%'")
    store.set_meta("material_news_seeded", old)


def test_parse_twse_trailing_space_key_and_tpex_keys():
    a = mn.parse_row(TWSE_ROW, "上市")
    assert a["subject"] == "公告本公司財務長異動" and a["date"] == "2026-11-29" and a["time"] == "11:47:02"
    assert a["code"] == "9991" and a["category"] == "經營層異動" and a["level"] == "medium" and "新任者" in a["detail"]
    b = mn.parse_row(TPEX_ROW, "上櫃")
    assert b["code"] == "9992" and b["name"] == "測乙" and b["time"] == "07:00:03" and b["fact_date"] == "2026-11-27"
    assert (b["category"], b["level"]) == ("下市／停止買賣", "high")


@pytest.mark.parametrize("subject,cat,level", [
    ("公告本公司總經理辭任", "經營層異動", "medium"),
    ("公告本公司更換簽證會計師", "經營層異動", "medium"),
    ("本公司股票將於115年12月終止上市", "下市／停止買賣", "high"),
    ("公告本公司發生存款不足退票", "財務危機", "high"),
    ("公告本公司收到法院起訴書", "司法／調查", "high"),
    ("公告本公司與A公司仲裁案之後續進展", "訴訟／裁罰", "medium"),
    ("公告本公司董事長致詞", "其他", "low"),                         # 有職稱但不是異動
    ("公告本公司名稱由「甲」更名為「乙」", "公司資料變更", "low"),
    ("公告本公司115年第3季合併財務報告", "財報／營收", "low"),        # 「合併財務報告」不是併購
])
def test_classify(subject, cat, level):
    assert mn.classify(subject) == (cat, level)


def test_unparseable_feed_is_failure_not_empty(monkeypatch):
    monkeypatch.setattr(mn.requests, "get", lambda *a, **k: _R([{"欄位改名": "x"}]))
    assert mn.fetch_feed("上市") == ([], False)
    monkeypatch.setattr(mn.requests, "get", lambda *a, **k: _R([], 503))
    assert mn.fetch_feed("上櫃") == ([], False)


def test_archive_dedupes_and_query_filters(clean):
    a, b = mn.parse_row(TWSE_ROW, "上市"), mn.parse_row(TPEX_ROW, "上櫃")
    assert len(mn.archive([a, b])) == 2 and mn.archive([a, b]) == []          # 第二次不重複
    # 查詢時以今天為基準：把日期改成今天才會落在「近 N 天」
    today = mn.datetime.now(mn._TPE).strftime("%Y-%m-%d")
    with store._conn() as conn:
        conn.execute("UPDATE material_news SET date=? WHERE code LIKE '999%'", (today,))
    assert {r["code"] for r in mn.query(["9991", "9992"], 7)} == {"9991", "9992"}
    assert [r["code"] for r in mn.query(["9991", "9992"], 7, level="high")] == ["9992"]
    assert mn.query(["9991"], 7)[0]["category"] == "經營層異動"
    assert mn.query([], 7) == [] and mn.query(["0000"], 7) == []


def test_fundamentals_negative_map_reads_trailing_space_key(monkeypatch):
    """回歸：原本用「主旨」讀不到證交所「主旨 」，負面公告扣分靜默失效。"""
    import fundamentals as f
    row = dict(TWSE_ROW, **{"主旨 ": "公告本公司發生存款不足退票"})
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([row]))
    res, ok = f._fetch_material_news_map()
    assert ok and "9991" in res
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([{"公司代號": "9991", "標題": "x"}]))
    assert f._fetch_material_news_map() == ({}, False)                        # 讀不到主旨＝失敗，不是「沒有負面」


def test_news_job_seeds_then_pushes_only_watched(clean, monkeypatch):
    sent, events = [], []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, *a, **k: sent.append(msg) if "重大訊息" in msg else None)   # 只數公告推播：前面測試留下的背景工作可能同時發別種告警
    monkeypatch.setattr(store, "add_event", lambda *a, **k: events.append(a))
    monkeypatch.setattr(app_module, "_watched_codes", lambda: {"9992"})
    feeds = {"上市": [mn.parse_row(TWSE_ROW, "上市")], "上櫃": []}
    monkeypatch.setattr(mn, "fetch_feed", lambda mk: (list(feeds[mk]), True))
    store.set_meta("material_news_seeded", None)
    app_module.job_news_watch()                                                # 首次：只建檔
    assert sent == [] and store.get_meta("material_news_seeded")
    feeds["上櫃"] = [mn.parse_row(TPEX_ROW, "上櫃")]
    feeds["上市"].append(mn.parse_row(dict(TWSE_ROW, **{"公司代號": "9993", "發言時間": "120000"}), "上市"))
    app_module.job_news_watch()
    assert len(sent) == 1 and "9992" in sent[0] and "下市／停止買賣" in sent[0] and "高風險" in sent[0]
    app_module.job_news_watch()                                                # 同一則不重推
    telegram_bot.send_alert("🛑 股票母體無法取得")                               # 模擬別的背景工作在這時發告警
    assert len(sent) == 1


def test_news_job_alerts_when_feed_down(clean, monkeypatch):
    # 2026-12-01 起：同一來源連續 2 次失敗才通知（單次逾時常見、下一輪即恢復，不會漏公告）；恢復時通知一次
    alerts, infos = [], []
    monkeypatch.setattr(app_module, "_alert_once", lambda key, msg, *a, **k: alerts.append((key, msg)))
    monkeypatch.setattr(app_module, "_notify_owner", lambda msg, *a, **k: infos.append(msg))
    up = {"上櫃": False}
    monkeypatch.setattr(mn, "fetch_feed", lambda mk: ([], mk != "上櫃" or up["上櫃"]))
    store.set_meta("material_news_seeded", {"at": "x"})
    store.set_meta("news_feed_fail_streak", None)
    store.set_meta("news_feed_alerted", False)
    app_module.job_news_watch()
    assert alerts == []                                                       # 第 1 次失敗：不通知
    app_module.job_news_watch()
    assert len(alerts) == 1 and alerts[0][0] == "news_feed_down" and "上櫃" in alerts[0][1] and "上市" not in alerts[0][1]
    up["上櫃"] = True
    app_module.job_news_watch()
    assert len(infos) == 1 and "已恢復" in infos[0]
    app_module.job_news_watch()
    assert len(infos) == 1


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    return app_module.app.test_client()


def test_member_news_endpoint_only_own_codes(cl, clean):
    a, b = mn.parse_row(TWSE_ROW, "上市"), mn.parse_row(TPEX_ROW, "上櫃")
    mn.archive([a, b])
    today = mn.datetime.now(mn._TPE).strftime("%Y-%m-%d")
    with store._conn() as conn:
        conn.execute("UPDATE material_news SET date=? WHERE code LIKE '999%'", (today,))
    assert cl.get("/api/my/watchlist/news").status_code in (401, 403)         # 未登入
    members.upsert_member("newsA", "a@example.com", "A")
    members.ensure_tables()
    with store._conn() as conn:
        conn.execute("DELETE FROM member_watch WHERE sub='newsA'")
        conn.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?,?,?,?,?,?)",
                     ("newsA", "自選股", "9991", "測甲", "上市", "2026-11-30"))
    try:
        cl.set_cookie(members.COOKIE, members.sign({"sub": "newsA", "exp": int(time.time()) + 3600}))
        j = cl.get("/api/my/watchlist/news?days=7").get_json()
        assert j["codes"] == ["9991"] and [r["code"] for r in j["news"]] == ["9991"]   # 看不到別檔
        assert "last_poll" in j
        assert cl.get("/api/watchlist/news").status_code == 403                 # 站內清單端點只限站主
    finally:
        with store._conn() as conn:
            conn.execute("DELETE FROM member_watch WHERE sub='newsA'")


def test_schedule_covers_all_day():
    import inspect
    src = inspect.getsource(app_module.setup_scheduler)
    assert 'CronTrigger(minute="8,23,38,53", timezone=TZ_TAIPEI), id="news_watch"' in src
