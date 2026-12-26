"""2026-12-10：每小時健檢同步回報站主的 TARC 控制台（只送結論與異常項目名稱；沒設定就不送；失敗不影響健檢）。"""
import json

import pytest

import app
import health
import scheduled_jobs
import state_store
import tarc_report
from test_monitoring_1201 import _Mem, _h

TOKEN = "t" * 40


class _Resp:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False


@pytest.fixture
def sent(monkeypatch):
    box = []
    def fake_urlopen(req, timeout):
        box.append({"url": req.full_url, "auth": req.get_header("Authorization"), "timeout": timeout,
                    "body": json.loads(req.data.decode("utf-8"))})
        return _Resp()
    monkeypatch.setattr(tarc_report.urllib.request, "urlopen", fake_urlopen)
    return box


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("TARC_URL", "https://tarc.example.invalid/")
    monkeypatch.setenv("TARC_INGEST_TOKEN", TOKEN)


def test_build_event_cases():
    e = tarc_report.build_event("fail", True, False, ["資料庫", "對外資料來源連線"])
    assert e["category"] == "fin_data" and e["severity"] == "P1" and e["fingerprint"] == "health-fail"
    assert "資料庫" in e["title"] and "對外資料來源連線" in e["title"]
    assert tarc_report.build_event("ok", False, True, []) == {"category": "fin_data", "fingerprint": "health-fail",
                                                              "resolved": True}
    # 12/26 S17：持續異常時每小時照送同一個指紋（原本只送心跳，第一則遺失 TARC 就一直以為正常）
    assert tarc_report.build_event("fail", False, False, ["x"])["fingerprint"] == "health-fail"
    assert tarc_report.build_event("warn", False, False, []) == {"heartbeat": True}


def test_not_configured_sends_nothing(monkeypatch, sent):
    monkeypatch.delenv("TARC_URL", raising=False)
    monkeypatch.delenv("TARC_INGEST_TOKEN", raising=False)
    assert tarc_report.report_health("fail", True, False, ["x"]) == {"sent": False, "reason": "未設定"}
    monkeypatch.setenv("TARC_URL", "http://tarc.example.invalid")  # 非 https 不送
    monkeypatch.setenv("TARC_INGEST_TOKEN", TOKEN)
    assert tarc_report.report_health("fail", True, False, ["x"])["sent"] is False
    assert sent == []


def test_sends_one_request_with_bearer(configured, sent):
    r = tarc_report.report_health("ok", False, False, [])
    assert r == {"sent": True, "status": 200}
    assert len(sent) == 1 and sent[0]["url"] == "https://tarc.example.invalid/api/ingest/taiwan-signal"
    assert sent[0]["auth"] == "Bearer " + TOKEN and sent[0]["timeout"] == 5
    assert sent[0]["body"] == {"heartbeat": True}


def test_network_error_never_raises(configured, monkeypatch):
    def boom(req, timeout):
        raise TimeoutError("slow")
    monkeypatch.setattr(tarc_report.urllib.request, "urlopen", boom)
    assert tarc_report.report_health("fail", True, False, ["x"]) == {"sent": False, "reason": "TimeoutError"}


def test_health_watch_reports_fail_then_recovery(monkeypatch, configured, sent):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    alerts = []
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": alerts.append((l, m)))
    items = [{"name": "資料庫", "status": "fail", "detail": "內部明細不送出"}]
    monkeypatch.setattr(health, "run_health", lambda: _h(items, "fail"))
    r = app.job_health_watch()
    assert r["ok"] and r["alerted"] and len(alerts) == 1      # 站主 Telegram 照舊
    body = sent[-1]["body"]
    assert body["fingerprint"] == "health-fail" and "資料庫" in body["title"]
    assert "內部明細不送出" not in json.dumps(body, ensure_ascii=False)  # 只送名稱、不送明細
    app.job_health_watch()
    assert sent[-1]["body"]["fingerprint"] == "health-fail" and len(alerts) == 1   # 12/26 S17：持續異常照送現況；Telegram 不重複
    monkeypatch.setattr(health, "run_health", lambda: _h([], "ok"))
    app.job_health_watch()
    assert sent[-1]["body"].get("resolved") is True
    assert len(sent) == 3


def test_health_watch_survives_tarc_failure(monkeypatch, configured):
    mem = _Mem()
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(scheduled_jobs, "_notify_owner", lambda m, l="info": None)
    monkeypatch.setattr(health, "run_health", lambda: _h([], "ok"))
    monkeypatch.setattr(tarc_report, "report_health", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    r = app.job_health_watch()
    assert r["ok"] and r["verdict"] == "ok"
