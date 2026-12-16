"""2026-12-03 使用者：「AI 財報用 Gemini 一旦出現問題，改用 Anthropic 的 Claude 的 API 去做串接」。
- Gemini 失敗 → 直接改用 Claude（排在 Groq 前面）。
- 後面還有 Claude 可接手時，Gemini 只試 2 次，不讓使用者乾等。
- Claude 呼叫：有逾時、輸出上限足夠；被截斷或拒答不當成完整報告。
- 使用者：「我每個月有 $100 以內的 API 呼叫額度」「11 月 30 號給我，12 月 11 號就過期…過期以後…不要通過，或改使用別的」
  → 只在額度期間內、估算花費未達上限時呼叫 Claude；期間外改用下一家或規則版。"""
import types
from datetime import timedelta

import anthropic
import pytest

import llm

KEYS = ("LLM_PROVIDER", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "ANTHROPIC_API_KEY")


@pytest.fixture()
def env(monkeypatch):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _resp(text="Claude 報告", stop="end_turn"):
    return types.SimpleNamespace(stop_reason=stop, model="claude-opus-5-5",
                                 content=[types.SimpleNamespace(type="text", text=text)],
                                 usage=types.SimpleNamespace(input_tokens=10, output_tokens=20))


class FakeClient:
    calls = []

    def __init__(self, **kw):
        FakeClient.init = kw

        class _M:
            def create(self_inner, **k):
                FakeClient.calls.append(k)
                return FakeClient.reply

        self.messages = _M()


@pytest.fixture()
def fake(monkeypatch):
    FakeClient.calls = []
    FakeClient.reply = _resp()
    FakeClient.usage = []
    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    monkeypatch.setattr(llm, "_record_usage", lambda *a, **k: FakeClient.usage.append(a))
    monkeypatch.setattr(llm, "anthropic_month_spend", lambda: 0.0)
    monkeypatch.setattr(llm, "_taipei_today", lambda: "2026-12-05")
    return FakeClient


def test_claude_is_first_fallback_after_gemini(env):
    env.setenv("GEMINI_API_KEY", "g")
    env.setenv("GROQ_API_KEY", "q")
    env.setenv("ANTHROPIC_API_KEY", "a")
    assert llm._candidates()[:2] == ["gemini", "anthropic"]
    seen = []
    env.setattr(llm, "_gemini", lambda *a: seen.append(("gemini", a[4])) or None)
    env.setattr(llm, "_anthropic", lambda *a: seen.append(("anthropic",)) or "Claude 報告")
    env.setattr(llm, "_groq", lambda *a: seen.append(("groq",)) or "groq 報告")
    assert llm.complete("s", "u") == "Claude 報告"
    assert seen == [("gemini", True), ("anthropic",)]       # Gemini 以快速模式交棒、Groq 沒被叫到


def test_without_claude_key_behaviour_unchanged(env):
    env.setenv("GEMINI_API_KEY", "g")
    seen = []
    env.setattr(llm, "_gemini", lambda *a: seen.append(a[4]) or "Gemini 報告")
    assert llm.complete("s", "u") == "Gemini 報告"
    assert seen == [False]                                  # 沒有備援時 Gemini 照舊試滿 3 次


def test_gemini_quick_mode_gives_up_after_two_tries(env):
    calls = []
    env.setattr(llm, "_gemini_once", lambda *a: calls.append(1) or (None, None, "timeout"))
    assert llm._gemini("s", "u", 100, 10, True) is None
    assert len(calls) == 2


def test_anthropic_call_settings(env, fake):
    env.setenv("ANTHROPIC_API_KEY", "a")
    assert llm._anthropic("sys", "user", 4000, 60) == "Claude 報告"
    k = fake.calls[0]
    assert k["model"] == "claude-opus-5-5" and k["max_tokens"] >= 16000
    assert k["output_config"] == {"effort": "medium"} and k["system"] == "sys"
    assert fake.init["timeout"] == 120.0 and fake.init["max_retries"] == 0   # 12/05 F-06：重試不記帳 → 關閉
    assert fake.usage and fake.usage[0][0] == "anthropic"


@pytest.mark.parametrize("stop", ["max_tokens", "refusal"])
def test_anthropic_incomplete_output_is_failure_but_billed(env, fake, stop):
    env.setenv("ANTHROPIC_API_KEY", "a")
    fake.reply = _resp("半篇", stop)
    assert llm._anthropic("s", "u", 4000, 60) is None
    assert len(fake.usage) == 1                              # 截斷／拒答也要記帳，額度才準


@pytest.mark.parametrize("spent", [89.6, None])
def test_anthropic_skipped_when_budget_reached_or_unknown(env, fake, spent):
    env.setenv("ANTHROPIC_API_KEY", "a")
    env.setattr(llm, "anthropic_month_spend", lambda: spent)
    assert llm._anthropic("s", "u", 4000, 60) is None
    assert fake.calls == []


def test_budget_env_override(env, fake):
    env.setenv("ANTHROPIC_API_KEY", "a")
    env.setenv("ANTHROPIC_MONTHLY_BUDGET_USD", "50")
    env.setattr(llm, "anthropic_month_spend", lambda: 49.8)
    assert llm._anthropic("s", "u", 4000, 60) is None and fake.calls == []


def test_month_spend_counts_only_credit_window_claude(env):
    from state_store import store
    meta = {"by_day": {"2026-12-01": {"anthropic": {"calls": 2, "in": 1_000_000, "out": 1_000_000},
                                      "gemini": {"calls": 9, "in": 9_000_000, "out": 9_000_000}},
                       "2026-11-29": {"anthropic": {"calls": 1, "in": 5_000_000, "out": 5_000_000}},
                       "2026-12-11": {"anthropic": {"calls": 1, "in": 5_000_000, "out": 5_000_000}}},
            "total": {}}
    env.setattr(store, "read_meta", lambda k: ("ok", meta) if k == "llm_usage" else ("missing", None))
    assert llm.anthropic_month_spend() == 24.0               # $4 + $20；不算期間外、不算 Gemini
    env.setattr(store, "read_meta", lambda k: ("error", None))
    assert llm.anthropic_month_spend() is None               # 12/05 F-06：讀取失敗＝無法確認，不當 0 元
    env.setattr(store, "read_meta", lambda k: ("missing", None))
    assert llm.anthropic_month_spend() == 0.0                # 真的還沒有紀錄＝0


@pytest.mark.parametrize("today,active", [("2026-11-29", False), ("2026-11-30", True),
                                          ("2026-12-10", True), ("2026-12-11", False), ("2027-01-05", False)])
def test_credit_window(env, today, active):
    env.setattr(llm, "_taipei_today", lambda: today)
    assert llm.anthropic_credit_active() is active


def test_after_expiry_claude_not_called_and_next_provider_used(env, fake):
    env.setenv("GEMINI_API_KEY", "g")
    env.setenv("ANTHROPIC_API_KEY", "a")
    env.setenv("GROQ_API_KEY", "q")
    env.setattr(llm, "_taipei_today", lambda: "2026-12-11")
    env.setattr(llm, "_gemini", lambda *a: None)
    env.setattr(llm, "_groq", lambda *a: "groq 報告")
    assert llm.complete("s", "u") == "groq 報告"
    assert fake.calls == []                                  # 到期後完全不打 Claude


def test_credit_window_env_override(env):
    env.setenv("ANTHROPIC_CREDIT_START", "2027-01-01")
    env.setenv("ANTHROPIC_CREDIT_EXPIRES", "2027-02-01")
    env.setattr(llm, "_taipei_today", lambda: "2027-01-15")
    assert llm.anthropic_credit_active() is True


# ───────── 盤前／盤後：AI 失敗先發規則版，20、40 分鐘後重試 AI ─────────
def test_report_rule_version_schedules_ai_retry(monkeypatch):
    import app as app_module
    import reports
    jobs = []
    monkeypatch.setattr(app_module.scheduler, "add_job", lambda fn, trig, **k: jobs.append((fn, k)))
    # 2026-12-16：排重試前會查推播期限；這裡的報告日期是固定的過去日期，視為仍在期限內
    monkeypatch.setattr(__import__("scheduled_jobs"), "_report_deadline_at", lambda k, d, now: now + timedelta(days=1))
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(reports, "build_report", lambda kind: {"date": "2026-12-04", "narrative_source": "rule"})
    monkeypatch.setattr(__import__("scheduled_jobs"), "_tw_market_closed_today", lambda now=None: False)  # 12/05：固定為交易日
    app_module.job_premarket_report()
    assert len(jobs) == 1 and jobs[0][1]["args"][:3] == ("premarket", "2026-12-04", 1)
    jobs.clear()
    monkeypatch.setattr(reports, "build_report", lambda kind: {"date": "2026-12-04", "narrative_source": "ai"})
    app_module.job_postmarket_report()
    assert jobs == []                                        # AI 成功就不重試


def test_report_ai_retry_stops_at_plan_end_and_skips_ai_version(monkeypatch):
    import app as app_module
    import reports
    jobs, built = [], []
    monkeypatch.setattr(app_module.scheduler, "add_job", lambda fn, trig, **k: jobs.append(k["args"][:3]))
    monkeypatch.setattr(__import__("scheduled_jobs"), "_report_deadline_at", lambda k, d, now: now + timedelta(days=1))
    monkeypatch.setattr(llm, "available", lambda: True)
    today = app_module.datetime.now(app_module.TZ_TAIPEI).strftime("%Y-%m-%d")
    cur = {"date": today, "narrative_source": "rule"}
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None: cur)
    monkeypatch.setattr(reports, "build_report", lambda kind: built.append(kind) or dict(cur))
    app_module._report_ai_retry("postmarket", today, 1)
    assert built == ["postmarket"] and jobs == [("postmarket", today, 2)]
    jobs.clear()
    app_module._report_ai_retry("postmarket", today, 5)
    assert jobs == []                                        # 2026-12-16：盤後改為最多重試 5 次，第 5 次後不再排
    app_module._report_ai_retry("premarket", today, 2)
    assert jobs == []                                        # 盤前仍是 2 次
    cur["narrative_source"] = "ai"; built.clear()
    app_module._report_ai_retry("postmarket", today, 1)
    assert built == []                                       # 已是 AI 版就不重做


# ───────── 盤前／盤後推播站主 Telegram ─────────
def _tg(monkeypatch):
    import telegram_bot
    from state_store import store
    sent = []
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "owner-chat")
    monkeypatch.setattr(telegram_bot, "TELEGRAM_BOT_TOKEN", "tok")
    monkeypatch.setattr(telegram_bot, "send_message", lambda chat, text, *a, **k: sent.append((chat, text)) or True)
    claimed = set()
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=600: (k not in claimed) and not claimed.add(k))
    # 12/06 W10b 二審 #1：推播入口自己也查推播期限；這裡的報告日期是固定的過去日期，視為仍在期限內
    import scheduled_jobs
    monkeypatch.setattr(scheduled_jobs, "_past_deadline", lambda kind, d=None: False)
    monkeypatch.setattr(scheduled_jobs, "_report_seconds_left", lambda kind, d=None: 3600.0)
    return sent


def test_report_pushed_to_owner_once_per_version(monkeypatch):
    import app as app_module
    sent = _tg(monkeypatch)
    rep = {"date": "2026-12-04", "narrative_source": "rule", "narrative": "【今日重點摘要】美股 <走高>"}
    assert app_module._push_report_tg("premarket", rep)
    assert not app_module._push_report_tg("premarket", rep)          # 同版本不重推
    assert all(c == "owner-chat" for c, _ in sent)
    txt = "".join(t for _, t in sent)
    assert "盤前市場報告 2026-12-04" in txt and "規則版" in txt and "&lt;走高&gt;" in txt
    sent.clear()
    assert app_module._push_report_tg("premarket", dict(rep, narrative_source="ai"))   # AI 版補上再推一次
    assert "AI 整理" in sent[0][1]


def test_long_report_split_under_telegram_limit(monkeypatch):
    import app as app_module
    sent = _tg(monkeypatch)
    long = "\n".join(["段落" * 900] * 6)
    assert app_module._push_report_tg("postmarket", {"date": "d", "narrative_source": "ai", "narrative": long})
    assert len(sent) > 1 and all(len(t) <= 4096 for _, t in sent)


def test_no_push_without_owner_chat(monkeypatch):
    import app as app_module
    import telegram_bot
    sent = _tg(monkeypatch)
    monkeypatch.setattr(telegram_bot, "TELEGRAM_CHAT_ID", "")
    assert not app_module._push_report_tg("premarket", {"date": "d", "narrative_source": "ai", "narrative": "x"})
    assert sent == []


def test_job_pushes_report(monkeypatch):
    import app as app_module
    import reports
    sent = _tg(monkeypatch)
    monkeypatch.setattr(llm, "available", lambda: False)
    monkeypatch.setattr(reports, "build_report", lambda kind: {"date": "2026-12-04", "narrative_source": "ai", "narrative": "內容"})
    monkeypatch.setattr(__import__("scheduled_jobs"), "_tw_market_closed_today", lambda now=None: False)  # 12/05：固定為交易日
    app_module.job_postmarket_report()
    assert len(sent) == 1 and "盤後市場報告" in sent[0][1]
