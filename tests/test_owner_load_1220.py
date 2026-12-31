"""2026-12-20 晚間：部署後正式環境 log 找到的三件事（站主系統工具頁、財經日曆）。

1. 健檢「管理後台密碼」說明含環境變數英文名（password 字樣），protect 外洩攔截把整句換成「系統暫時無法取得資料」，
   站主看起來像讀不到（正式環境 19:30 log：內部細節外洩攔截 GET /api/health (200)）。
2. 日曆處置／注意名單的錯誤原因直接放原始例外（HTTPSConnectionPool(host=…)），被攔截成通用訊息，看不出是哪個來源、為何失敗
   （正式環境 17:37 log：內部細節外洩攔截 GET /api/calendar (200)）。
3. 健檢頁遇到後端 503 load_pending（外部來源慢，背景仍在檢查）直接顯示「健檢失敗」，沒有自動再試（正式環境 19:26）。
"""
import re

import requests

import calendar_events as ce
import health
import protect
from tests._appsrc import dashboard_part


def _all_text(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from _all_text(v)
    elif isinstance(o, list):
        for v in o:
            yield from _all_text(v)
    elif isinstance(o, str):
        yield o


def test_health_admin_password_item_is_not_redacted(monkeypatch):
    import admin_auth
    for configured in (True, False):
        monkeypatch.setattr(admin_auth, "configured", lambda c=configured: c)
        items = health.check_security()
        it = [x for x in items if x.get("name") == "管理後台密碼"]
        assert it, "健檢要有「管理後台密碼」這一項"
        assert not protect._SENSITIVE.search(it[0]["detail"]), it[0]["detail"]
        assert protect._redact(it[0]) == it[0]
    src = open(health.__file__, encoding="utf-8").read()
    # 輸出給站主看的字串（引號內）不可再出現會被攔截的英文環境變數名
    assert not re.search(r'"[^"\n]*ADMIN_PASSWORD[^"\n]*"', src)


def test_calendar_watch_errors_are_short_and_survive_the_leak_guard(monkeypatch):
    raw = "HTTPSConnectionPool(host='www.twse.com.tw', port=443): Read timed out. (read timeout=15)"

    def boom(*a, **k):
        raise requests.exceptions.ReadTimeout(raw)
    monkeypatch.setattr(ce.requests, "get", boom)
    monkeypatch.setattr(ce, "_watch_fallback", lambda res, key: None)
    import market_extras
    monkeypatch.setattr(market_extras, "get_flags", lambda: {
        "errors": ["上櫃處置注意: HTTPSConnectionPool(host='www.tpex.org.tw', port=443): Read timed out. (read timeout=20)"]})
    ce._cache.pop("watch", None)
    try:
        res = ce.get_listed_watch()
    finally:
        ce._cache.pop("watch", None)
    errs = res["errors"]
    assert "disposal: 讀取逾時" in errs and "attention: 讀取逾時" in errs
    assert "上櫃處置注意: 讀取逾時" in errs
    for t in _all_text(res):
        assert not protect._SENSITIVE.search(t), t


def test_short_err_keeps_plain_reasons():
    assert ce._short_err("來源格式不符") == "來源格式不符"
    assert ce._short_err(requests.exceptions.ConnectionError("Max retries exceeded with url")) == "連線失敗"
    assert ce._short_err("could not connect to server: /var/run/x") in ("連線失敗", "來源讀取失敗")
    assert not protect._SENSITIVE.search(ce._short_err("psycopg2.OperationalError FATAL: x"))


def test_health_page_retries_load_pending_instead_of_failing():
    js = dashboard_part("38-misc-fundamentals.js")
    body = js[js.index("async function fetchHealth"):js.index("async function loadUsagePanel")]
    i_pending = body.index("load_pending")
    i_error = body.index("if(h.error)throw")
    assert i_pending < i_error, "要先處理 load_pending，再把其他錯誤當失敗"
    assert re.search(r"setTimeout\(\(\)=>\{[^}]*fetchHealth\(false,rt\+1\)", body)
    assert "rt<(wt===503?12:2)" in body                       # 有上限，不會無限重試
    assert "背景仍在檢查" in body
