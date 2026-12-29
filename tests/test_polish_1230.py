"""12/30 清晨批次：錯誤原因用中文、還沒有資料的頁面不擺空區塊、短頁面不露出頁首黑底。"""
import os
import re

import pytest

import source_health
from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _html(name):
    with open(os.path.join(ROOT, "templates", "dashboard", name), encoding="utf-8") as f:
        return f.read()


@pytest.mark.parametrize("raw,want", [
    ("Failed to perform, curl: (6) Could not resolve host: query2.finance.yahoo.com. See https://curl.se", "網域解析失敗"),
    ("Failed to perform, curl: (28) Operation timed out after 10001 milliseconds", "連線逾時"),
    ("NameResolutionError: Failed to resolve 'example.invalid'", "網域解析失敗"),
])
def test_curl_errors_have_a_plain_reason(raw, want):
    assert source_health.brief_error(raw) == want


def test_owner_gets_reason_and_raw(monkeypatch):
    import app
    raw = "Failed to perform, curl: (6) Could not resolve host: x.invalid"
    monkeypatch.setattr(source_health, "snapshot", lambda *a, **k: {"sources": [
        {"host": "x.invalid", "name": "測試來源", "state": "down", "last_err": raw}, {"host": "y.invalid", "name": "正常來源", "state": "ok", "last_err": None}], "counts": {}})
    monkeypatch.setattr(app, "_viewer_is_owner", lambda *a, **k: True)
    with app.app.test_request_context("/api/source_health"):
        d = app.api_source_health().get_json()
    assert d["sources"][0]["last_err_brief"] == "網域解析失敗" and d["sources"][0]["last_err"] == raw
    assert "last_err_brief" not in d["sources"][1]
    monkeypatch.setattr(app, "_viewer_is_owner", lambda *a, **k: False)
    with app.app.test_request_context("/api/source_health"):
        m = app.api_source_health().get_json()
    assert m["sources"][0]["last_err"] == "網域解析失敗" and "last_err_brief" not in m["sources"][0]


def test_pages_without_data_have_no_empty_blocks():
    s = dashboard_part("33-signals-holdings.js")
    assert "el.innerHTML=all.length?bar+ks+tb:tb;" in s
    assert "pgSay('history',all.length?" in s and "尚無交易紀錄。'" not in s      # 同一句話不講兩次
    r = dashboard_part("34-radar-market.js")
    assert "(ok?distC+dirC+senC+tC:'')" in r
    assert "last_err_brief||r.last_err" in dashboard_part("42-today-history.js")


def test_short_page_covers_the_header_stage():
    """#content 上方黑底固定 480px；頁面最矮高度加上頁首（至少 64px）要蓋得住。"""
    css = _html("16i-style-stage.html")
    stage = int(re.search(r"no-repeat local 0 0/100% (\d+)px", css).group(1))
    low = int(re.search(r"#content>\.page\.on:not\(#_\)\{min-height:(\d+)px\}", css).group(1))
    assert low + 64 >= stage


def test_day_summary_has_no_dash_joiner():
    with open(os.path.join(ROOT, "explain.py"), encoding="utf-8") as f:
        assert " — " not in re.search(r'"posture":.*?\),', f.read(), re.S).group(0)
