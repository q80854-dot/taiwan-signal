"""更新紀錄（12/29）：較早的移到點開才讀；只給站主。"""
import os

from tests.test_kline_drawings_1226 import two  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_older_log_is_loaded_on_demand_and_not_in_the_page():
    page = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    old = open(os.path.join(ROOT, "templates", "site_log_archive.html"), encoding="utf-8").read()
    assert "更正：11-04「組合硬上限擋新單」的說明" in old and "更正：11-04「組合硬上限擋新單」的說明" not in page
    assert 'ontoggle="siteLogOlder(this)"' in page and "<script" not in old and "owner-only" not in old


def test_members_get_neither_the_log_nor_the_archive(two):
    import app as A
    import assets
    page = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "guide-log" in page and 'id="guide-log"' not in assets.strip_owner_only(page)
    for c in (two[0][1], A.app.test_client()):                 # 一般會員、沒有登入
        r = c.get("/api/admin/site-log")
        assert r.status_code in (401, 403) and b"2026-" not in r.data


def test_log_stays_short():
    """12/31 站主：更新紀錄只寫大概。每天一段、每則一行，不寫檔名、設定名稱與內部做法。"""
    import re
    from tests._appsrc import dashboard_part
    log = "".join(dashboard_part(p) for p in ("20b-guide-log-1220-1206.html", "20c-guide-log-1205-1203.html", "20d-guide-log-1202-older.html"))
    days = re.findall(r"<p><b>(20\d\d-\d\d-\d\d)</b></p>\s*<p>(.*?)</p>", log, re.S)
    assert days and [d for d, _ in days] == sorted({d for d, _ in days}, reverse=True)      # 一天只有一段，新的在上面
    from datetime import datetime, timedelta, timezone
    assert days[0][0] <= datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d"), "更新紀錄不可以先寫未來的日期：改寫成實際上線那一天"
    for d, body in days:
        items = body.split("<br>")
        assert len(items) <= 10 and all(len(x) <= 60 for x in items), d
        assert not re.search(r"[A-Z]{3,}_[A-Z_]+|/api/|\.py\b|Render|Telegram|config|密碼|金鑰|cookie|下單", body), d
    assert len(log.encode()) < 20_000
