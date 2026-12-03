"""2026-12-03 使用者：「AI 財報用 Gemini 一旦出現問題，改用 Anthropic 的 Claude 的 API 去做串接」。
- Gemini 失敗 → 直接改用 Claude（排在 Groq 前面）。
- 後面還有 Claude 可接手時，Gemini 只試 2 次，不讓使用者乾等。
- Claude 呼叫：有逾時、輸出上限足夠；被截斷或拒答不當成完整報告。
- 使用者：「我每個月有 $100 以內的 API 呼叫額度」→ 本月估算花費到上限就不呼叫 Claude。"""
import types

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
    assert fake.init["timeout"] == 120.0 and fake.init["max_retries"] == 2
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


def test_month_spend_counts_only_this_month_claude(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from state_store import store
    now = datetime.now(timezone.utc) + timedelta(hours=8)
    this = now.strftime("%Y-%m") + "-01"
    last = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m-%d")
    meta = {"by_day": {this: {"anthropic": {"calls": 2, "in": 1_000_000, "out": 1_000_000},
                              "gemini": {"calls": 9, "in": 9_000_000, "out": 9_000_000}},
                       last: {"anthropic": {"calls": 1, "in": 5_000_000, "out": 5_000_000}}}}
    monkeypatch.setattr(store, "get_meta", lambda k: meta if k == "llm_usage" else None)
    assert llm.anthropic_month_spend() == 24.0               # $4 + $20，不算上月、不算 Gemini
    monkeypatch.setattr(store, "get_meta", lambda k: (_ for _ in ()).throw(RuntimeError("db down")))
    assert llm.anthropic_month_spend() is None
