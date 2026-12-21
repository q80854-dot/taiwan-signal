"""12/21 升級清單：LLM 備援鏈（正式環境 12/21 Groq 每次 404 model_not_found）。"""
import llm


class _Resp:
    def __init__(self, code, js=None, text=""):
        self.status_code, self._js, self.text = code, js, text

    def json(self):
        return self._js


def test_groq_default_model_not_retired(monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    # Groq 2026-08-16 下架 llama-3.3-70b-versatile；預設不可再是它
    assert llm._model("groq") != "llama-3.3-70b-versatile"
    assert llm._model("groq") == "openai/gpt-oss-120b"


def test_groq_reasoning_model_gets_effort_and_headroom(monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "dummy")
    sent = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return _Resp(200, {"choices": [{"finish_reason": "stop", "message": {"content": "報告內容"}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 2}})
    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(llm, "_record_usage", lambda *a, **k: None)
    assert llm._groq("s", "u", 4000, 30) == "報告內容"
    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens"] >= 8000


def test_groq_env_override_non_reasoning_model_keeps_plain_body(monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "some-plain-model")
    monkeypatch.setenv("GROQ_API_KEY", "dummy")
    sent = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return _Resp(404, text='{"error":{"code":"model_not_found"}}')
    import requests
    monkeypatch.setattr(requests, "post", fake_post)
    assert llm._groq("s", "u", 4000, 30) is None
    assert "reasoning_effort" not in sent and sent["max_tokens"] == 4000 and sent["model"] == "some-plain-model"
