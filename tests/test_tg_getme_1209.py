"""2026-12-09 站主收到「Telegram getMe 失敗：Token 可能失效」告警，但告警本身照常送達。
同時段 MIS、櫃買也連線中斷，研判是對外網路短暫不穩。getMe 改為重試，並分開「Token 失效」與「暫時連不上」。"""
import requests

import health
import telegram_bot as tb


class _R:
    def __init__(self, code, body=None):
        self.status_code, self._b = code, body or {}

    def json(self):
        return self._b


def _seq(monkeypatch, items):
    it = iter(items)
    calls = []

    def get(url, timeout=None):
        calls.append(url)
        x = next(it)
        if isinstance(x, Exception):
            raise x
        return x
    monkeypatch.setattr(tb.requests, "get", get)
    monkeypatch.setattr(tb.time, "sleep", lambda s: None)
    return calls


def test_transient_error_then_ok(monkeypatch):
    calls = _seq(monkeypatch, [requests.ConnectionError("x"), _R(200, {"result": {"username": "ts_bot"}})])
    r = tb.check_bot()
    assert r["kind"] == "ok" and r["info"]["username"] == "ts_bot" and len(calls) == 2


def test_unreachable_after_retries(monkeypatch):
    _seq(monkeypatch, [requests.Timeout("t"), _R(502)])
    r = tb.check_bot()
    assert r["kind"] == "unreachable" and "502" in r["why"]


def test_401_is_invalid_without_retry(monkeypatch):
    calls = _seq(monkeypatch, [_R(401)])
    r = tb.check_bot()
    assert r["kind"] == "invalid" and len(calls) == 1
    _seq(monkeypatch, [_R(401)])
    assert tb.get_bot_info() == {}                       # 舊介面照舊：失敗回空 dict


def test_health_unreachable_is_unknown_not_fail(monkeypatch):
    monkeypatch.setattr(health, "_BOT_INFO", {"t": 0.0, "v": {}})
    monkeypatch.setattr(tb, "check_bot", lambda: {"kind": "unreachable", "info": {}, "why": "ReadTimeout"})
    import config
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "1:abc")
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "1")
    items = {i["name"]: i for i in health.check_engine()}
    t = items["Telegram 推播"]
    assert t["status"] == "unknown" and "ReadTimeout" in t["detail"] and "未確認失效" in t["detail"]
    monkeypatch.setattr(health, "_BOT_INFO", {"t": 0.0, "v": {}})
    monkeypatch.setattr(tb, "check_bot", lambda: {"kind": "invalid", "info": {}, "why": "Telegram 回 HTTP 401"})
    t = {i["name"]: i for i in health.check_engine()}["Telegram 推播"]
    assert t["status"] == "fail" and "401" in t["detail"]


def test_failure_cached_only_60s(monkeypatch):
    import time
    n = {"c": 0}

    def cb():
        n["c"] += 1
        return {"kind": "unreachable", "info": {}, "why": "x"}
    monkeypatch.setattr(tb, "check_bot", cb)
    monkeypatch.setattr(health, "_BOT_INFO", {"t": time.time() - 90, "v": {"_kind": "unreachable"}})
    health._bot_info_cached()
    assert n["c"] == 1                                   # 失敗結果 90 秒前：已過 60 秒，重新檢查
    monkeypatch.setattr(health, "_BOT_INFO", {"t": time.time() - 90, "v": {"username": "ts_bot"}})
    assert health._bot_info_cached()["username"] == "ts_bot" and n["c"] == 1   # 成功結果 5 分鐘內沿用


def test_concurrent_expiry_calls_getme_once(monkeypatch):
    import threading
    import time
    n = []
    gate = threading.Event()

    def cb():
        n.append(1)
        gate.wait(1)
        return {"kind": "ok", "info": {"username": "ts_bot"}, "why": ""}
    monkeypatch.setattr(tb, "check_bot", cb)
    monkeypatch.setattr(health, "_BOT_INFO", {"t": 0.0, "v": {}})
    th = [threading.Thread(target=health._bot_info_cached) for _ in range(3)]
    for t in th:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in th:
        t.join()
    assert len(n) == 1 and health._BOT_INFO["v"]["username"] == "ts_bot"
