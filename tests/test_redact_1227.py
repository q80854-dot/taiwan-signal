"""12/27 文字遮蔽合一：錯誤告警、排程告警、日誌共用 redact.py，診斷資訊照樣保留。測試用的值都是假的。"""
import logging
import time

import pytest

import app as app_module
import redact
import scheduled_jobs
import telegram_bot

SAMPLES = {
    "param": ("GET /v4/data?token=FAKE-AAA-1&dataset=x", "FAKE-AAA-1"),
    "param2": ("https://h.example/p?dataset=x&api_key=FAKE-BBB-2", "FAKE-BBB-2"),
    "dsn": ("could not connect: host=db.example password=FAKE-CCC-3 user=u", "FAKE-CCC-3"),
    "url": ("postgres://user:FAKE-DDD-4@db.example:5432/x", "FAKE-DDD-4"),
    "url_nouser": ("redis://:FAKE-EEE-5@cache.example/0", "FAKE-EEE-5"),
    "bearer": ("header Authorization: Bearer FAKE.FFF_6-abcdef", "FAKE.FFF_6-abcdef"),
    "bot": ("https://api.telegram.org/bot123456789:FAKEaabbccddeeffgghhiijjkkllmmnnoo/x", "FAKEaabbccddeeffgghhiijjkkllmmnnoo"),
    "env": ("upstream said FAKE-ENV-VALUE-7 is invalid", "FAKE-ENV-VALUE-7"),
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("FAKE_SERVICE_KEY", "FAKE-ENV-VALUE-7")


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_rules(name):
    raw, secret = SAMPLES[name]
    out = redact.text(raw)
    assert secret not in out and "***" in out


def test_other_text_is_unchanged():
    for s in ("證交所 2330 第 3 頁讀取失敗（HTTP 503）", "ValueError: could not convert string to float: '--'",
              "https://www.example.com/a?date=20261227&type=ALL", "08:20 定案完成，共 12 檔", ""):
        assert redact.text(s) == s
    assert redact.text(None) == "" and "db.example" in redact.text(SAMPLES["url"][0])


def test_longer_env_value_is_fully_hidden(monkeypatch):
    monkeypatch.setenv("FAKE_A_TOKEN", "abcdefgh")
    monkeypatch.setenv("FAKE_B_TOKEN", "abcdefgh-tail")
    assert "tail" not in redact.text("x abcdefgh-tail y")


@pytest.fixture()
def sent(monkeypatch):
    out = {"tg": [], "mail": [], "web": []}
    from state_store import store
    monkeypatch.setattr(telegram_bot, "_load_subscribers", lambda: {"admin": ["1"]})
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "1")
    monkeypatch.setattr(telegram_bot, "send_message", lambda c, t, **k: out["tg"].append(t) or False)
    monkeypatch.setattr(telegram_bot, "_email_alert", lambda s, b, **k: out["mail"].append(b) or True)
    monkeypatch.setattr(store, "add_event", lambda k, t, b, *a, **kw: out["web"].append(b) or True)
    monkeypatch.setattr(store, "claim_notice", lambda *a, **k: True)
    return out


def _clean(out, secrets):
    texts = out["tg"] + out["mail"] + out["web"]
    assert texts and all(s not in t for s in secrets for t in texts)
    return texts


def test_send_alert_channels(sent):
    assert telegram_bot.send_alert("\n".join(r for r, _ in SAMPLES.values()), "error")
    assert sent["tg"] and sent["mail"] and sent["web"]
    _clean(sent, [s for _, s in SAMPLES.values()])


def test_job_failure_alert(sent):
    scheduled_jobs._job_failed("測試工作", RuntimeError(SAMPLES["param"][0]))
    assert any("測試工作" in t and "RuntimeError" in t for t in _clean(sent, ["FAKE-AAA-1"]))


def test_job_error_listener(sent):
    class Ev:
        job_id, exception = "t1", RuntimeError("x" * 190 + SAMPLES["env"][1])      # 金鑰剛好落在截斷處
    scheduled_jobs._on_job_error(Ev)
    assert all("FAKE-ENV" not in t for t in _clean(sent, ["FAKE-ENV-VALUE-7"]))


def test_bounded_owner_alert(sent, monkeypatch):
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "")
    scheduled_jobs._alert_owner_bounded("k-1227", SAMPLES["url"][0], "error")
    _clean(sent, ["FAKE-DDD-4"])


def test_log_filter_uses_same_rules():
    f = app_module._RedactFilter()
    for raw, secret in SAMPLES.values():
        rec = logging.LogRecord("x", 20, __file__, 1, "前綴 %s", (raw,), None)
        assert f.filter(rec) and secret not in rec.getMessage() and "前綴" in rec.getMessage()
    rec = logging.LogRecord("x", 20, __file__, 1, "共 %d 檔", (12,), None)
    assert f.filter(rec) and rec.args == (12,) and rec.getMessage() == "共 12 檔"


def test_log_filter_is_cheap():
    t = time.perf_counter()
    for _ in range(2000):
        redact.text("證交所 2330 讀取完成，用時 0.31 秒，共 1024 筆")
    assert (time.perf_counter() - t) / 2000 < 0.001
