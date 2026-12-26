"""12/26：會員回應不夾帶例外原文；排程自己吞掉的失敗要通知站主，高頻工作累計幾次才通知。"""
import ast
import json
import os

import pytest

import members
import scheduled_jobs as sj

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.parametrize("raw", [
    "HTTPSConnectionPool(host='openapi.twse.com.tw', port=443): Read timed out.",
    "KeyError: 'sector'", "'sector'", "list index out of range", "'NoneType' object is not iterable",
    "法人資料：TypeError: unsupported operand type(s)"])
def test_raw_exception_in_error_field_is_replaced(raw):
    out, hit = members._strip_raw_errors({"rows": [{"x": 1, "error": raw}], "errors": [raw], "inst_error": raw})
    assert hit and raw not in json.dumps(out, ensure_ascii=False)
    assert out["rows"][0] == {"x": 1, "error": members._GENERIC_ERR} and out["errors"] == [members._GENERIC_ERR]


def test_user_messages_codes_and_data_are_kept():
    d = {"error": "成交統計向證交所讀取中，請稍後重試", "code": "load_pending", "load_error": False,
         "items": [{"title": "Apple reports record quarter", "error": None}], "errors": [], "n": 0, "a": {"error": "login_required"}}
    assert members._strip_raw_errors(d) == (d, False)


def test_member_response_is_scrubbed_and_owner_is_not(monkeypatch):
    from flask import Flask, jsonify
    app = Flask(__name__)
    raw = "HTTPSConnectionPool(host='x', port=443): Max retries exceeded"
    app.add_url_rule("/api/some/thing", view_func=lambda: jsonify({"ok": False, "rows": [1], "error": raw}), endpoint="t")
    app.after_request(members.scrub_private)
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    j = app.test_client().get("/api/some/thing").get_json()
    assert j == {"ok": False, "rows": [1], "error": members._GENERIC_ERR}
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    assert app.test_client().get("/api/some/thing").get_json()["error"] == raw


def test_every_job_that_swallows_errors_reports_them():
    """最外層 try 只寫日誌、不通知的排程工作不得再出現。"""
    src = open(os.path.join(ROOT, "scheduled_jobs.py"), encoding="utf-8").read()
    bad = []
    for f in ast.parse(src).body:
        if not (isinstance(f, ast.FunctionDef) and f.name.startswith("job_")):
            continue
        for h in (h for s in f.body if isinstance(s, ast.Try) for h in s.handlers):
            seg = ast.get_source_segment(src, h)
            if "logger." in seg and not any(k in seg for k in ("_job_failed", "_notify_owner", "_alert_once")):
                bad.append(f"{f.name}:{h.lineno}")
    assert not [b for b in bad if not b.startswith("job_daily_health_report")], bad


def test_high_frequency_failures_alert_only_when_repeated(monkeypatch):
    sent = []
    monkeypatch.setattr(sj, "_alert_once", lambda k, m, lv="error", ttl_sec=0, **kw: sent.append((k, m, ttl_sec)))
    clock = [1000.0]
    monkeypatch.setattr(sj._time, "monotonic", lambda: clock[0])
    sj._JOB_FAIL_AT.clear()
    sj._job_failed_repeat("job_x", ValueError("a"), within=600)
    clock[0] += 700
    sj._job_failed_repeat("job_x", ValueError("a"), within=600)
    clock[0] += 60
    sj._job_failed_repeat("job_x", ValueError("a"), within=600)
    assert not sent                                          # 中間隔太久的那次不算
    clock[0] += 60
    sj._job_failed_repeat("job_x", ValueError("a"), within=600)
    assert len(sent) == 1 and sent[0][2] == 21600 and "10 分鐘內失敗 3 次" in sent[0][1]


def test_member_watchlist_jobs_do_not_include_error_detail(monkeypatch):
    sent = []
    monkeypatch.setattr(sj, "_alert_once", lambda k, m, lv="error", ttl_sec=0, **kw: sent.append(m))
    sj._job_failed("member_price_alerts", ValueError("2330 到價"))
    sj._job_failed("job_watch_ohlcv_warm_offhours", ValueError("2330"))
    assert len(sent) == 2 and not any("2330" in m for m in sent)
