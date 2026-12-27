"""2026-12-04 Codex 審查後的週六前修正：/api/taifex 原始錯誤只給站主。"""
import app as app_module


def _fake_summary(store, **k):
    return {"date": "2026-12-04", "items": {"x": 1}, "errors": ["futures_web: 非 JSON 回應（text/html，開頭：'<html>…'）"], "stale": []}


def test_taifex_errors_hidden_from_members(monkeypatch):
    import taifex
    monkeypatch.setattr(taifex, "summary", _fake_summary)
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: False)
    c = app_module.app.test_client()
    monkeypatch.setattr(app_module, "_member_gate_ok", lambda *a, **k: True, raising=False)
    r = c.get("/api/taifex")
    if r.status_code == 401:          # 會員閘門擋下時直接呼叫檢視函式
        with app_module.app.test_request_context("/api/taifex"):
            body = app_module.api_taifex().get_json()
    else:
        body = r.get_json()
    assert body["errors"] == [] and body.get("partial") is True
    assert "text/html" not in str(body)


def test_taifex_errors_kept_for_owner(monkeypatch):
    import taifex
    monkeypatch.setattr(taifex, "summary", _fake_summary)
    monkeypatch.setattr(app_module, "_viewer_is_owner", lambda: True)
    with app_module.app.test_request_context("/api/taifex"):
        body = app_module.api_taifex().get_json()
    assert body["errors"] and "partial" not in body


def test_taifex_500_is_generic(monkeypatch):
    import taifex

    def boom(store, **k):
        raise RuntimeError("secret upstream detail")
    monkeypatch.setattr(taifex, "summary", boom)
    with app_module.app.test_request_context("/api/taifex"):
        resp, code = app_module.api_taifex()
    assert code == 500 and "secret" not in resp.get_data(as_text=True)
