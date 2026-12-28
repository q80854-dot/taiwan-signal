"""2026-12-28：抓取監控的連線錯誤原文不再被內部細節攔截整句換掉。"""
import json

import protect
from crawler import monitor

RAW = "HTTPSConnectionPool(host='www.tpex.org.tw', port=443): Read timed out. (read timeout=15)"


def test_connection_error_keeps_host_and_reason(monkeypatch):
    monkeypatch.setattr(monitor, "_snapshot", lambda: {"items": [{"last": {"err": RAW, "ms": 15000}}], "n": None})
    assert protect._SENSITIVE.search(RAW)                       # 原文會被攔截
    out = monitor.snapshot()
    assert out["items"][0]["last"] == {"err": "www.tpex.org.tw Read timed out. (read timeout=15)", "ms": 15000}
    assert out["n"] is None and not protect._SENSITIVE.search(json.dumps(out))


def test_real_internal_details_are_still_masked():
    s = "connection to server at 10.0.0.1 failed: FATAL: password"
    assert monitor._readable(s) == s and protect._SENSITIVE.search(s)
