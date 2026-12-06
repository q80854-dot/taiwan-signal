"""2026-12-06 站主／會員隱私分層審查（站主要求：站主能看到的資訊不能洩露給會員）。
- 滑價統計（用站主實際成交價算的）只給站主。
- 公告巡檢狀態讀取失敗時，不把例外原文回給會員。
- 帳號刪除後再註冊，刪除前的舊登入 cookie 不能復活。"""
import json
import time
import uuid

import members
import app as app_module


def test_slippage_stats_is_private_for_members():
    perf = {"win_rate": 50.0, "slippage_stats": {"count": 2, "avg_slippage_pct": 0.4,
                                                 "max_slippage_pct": 0.7, "min_slippage_pct": 0.1}}
    out = members._strip(json.loads(json.dumps(perf)))
    assert "slippage_stats" not in out and out["win_rate"] == 50.0
    assert "slippage_stats" in members._PRIVATE_KEYS


def test_material_news_status_hides_exception_text(monkeypatch):
    import material_news
    from state_store import store

    def boom(*a, **k):
        raise RuntimeError("could not connect to server db-internal-host.example:5432")
    monkeypatch.setattr(material_news, "ensure_table", boom)
    out = material_news.status()
    assert "db-internal-host" not in json.dumps(out, ensure_ascii=False)
    assert out.get("error") == "公告巡檢狀態暫時無法讀取"


def _cookie_member(cookie):
    with app_module.app.test_request_context("/", headers={"Cookie": f"{members.COOKIE}={cookie}"}):
        return members.current_member()


def test_old_cookie_does_not_survive_delete_and_reregister(monkeypatch):
    sub = "re-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, sub + "@example.com", "甲")
    old = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()), "v": 0})
    assert _cookie_member(old) is not None                      # 刪除前有效
    members.delete_member_data(sub)
    members.invalidate_member(sub)
    assert _cookie_member(old) is None                          # 刪除後無效
    from datetime import datetime, timedelta, timezone
    later = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    monkeypatch.setattr(members, "_now", lambda: later)         # 十分鐘後重新註冊
    members.upsert_member(sub, sub + "@example.com", "甲")      # 同一個 Google 帳號重新註冊
    members.invalidate_member(sub)
    assert _cookie_member(old) is None                          # 舊 cookie 不能復活
    new = members.sign({"sub": sub, "exp": int(time.time()) + 3600, "iat": int(time.time()) + 600, "v": 0})
    m = _cookie_member(new)
    assert m is not None and m["sub"] == sub and "created_at" not in m   # 新登入正常，且不外露內部欄位
