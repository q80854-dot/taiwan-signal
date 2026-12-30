"""12/31 站主要求（穩定度優先）：重啟後來源慢，先用上次存下的市場資料，並照實說明是什麼時候的。"""
import json
import time

import pytest

import app as A
import last_good as L
import members
import protect

P = "/api/market/sectors"


@pytest.fixture(autouse=True)
def _clean():
    L.clear()
    protect.clear_cache()
    yield
    L.clear()
    from state_store import store
    store.delete_meta(L.META)


def _as(monkeypatch, out, status=200, owner=True):
    """把端點換成固定回應，其他（過濾、快取、標頭）都走真的流程。"""
    from flask import jsonify
    monkeypatch.setitem(A.app.view_functions, "api_market_sectors", lambda: (jsonify(out), status))
    monkeypatch.setattr(members, "viewer_is_owner", lambda: owner)
    protect.clear_cache()
    return A.app.test_client().get(P)


PEND = {"error": "x", "load_failed": True, "pending": True, "code": "load_pending"}
GOOD = {"ok": True, "date": "2026-12-30", "rows": [{"n": "測試類股", "v": 1.23}]}


def _restart():
    m = L._st["served"]
    L.clear()
    return m


def test_saved_copy_survives_restart_and_is_labelled(monkeypatch):
    assert _as(monkeypatch, GOOD).get_json() == GOOD
    assert L.flush() is True and L.flush() is False, "內容沒變不重寫"
    _restart()
    r = _as(monkeypatch, PEND, 503)
    assert r.status_code == 200 and r.get_json() == GOOD, "內容一字不改，資料日期照原樣"
    assert r.headers["X-Data-Stale"] == "1" and r.headers["X-Data-Saved"][:4] == time.strftime("%Y", time.gmtime(time.time() + 28800))
    assert "Retry-After" not in r.headers
    assert _as(monkeypatch, dict(GOOD, date="2026-12-31")).get_json()["date"] == "2026-12-31", "來源恢復馬上用新的（頂替的沒進快取）"


def test_no_copy_or_too_old_still_says_unavailable(monkeypatch):
    assert _as(monkeypatch, PEND, 503).status_code == 503
    _as(monkeypatch, GOOD)
    for v in L._mem.values():
        v[0] -= L.MAX_AGE + 1
    assert _as(monkeypatch, PEND, 503).status_code == 503


def test_owner_copy_never_goes_to_members(monkeypatch):
    _as(monkeypatch, GOOD, owner=True)
    assert _as(monkeypatch, PEND, 503, owner=False).status_code == 503


def test_member_copy_is_filtered_again(monkeypatch):
    """存下之後才新增的過濾規則，也要套用在存下的內容上。"""
    monkeypatch.setattr(members, "enabled", lambda: False)
    _as(monkeypatch, dict(GOOD), owner=False)
    for v in L._mem.values():
        v[1] = json.dumps(dict(GOOD, account_balance=999))
    seen = []
    real = members.scrub_private
    monkeypatch.setitem(A.app.after_request_funcs, None,
                        [(lambda r: (seen.append(r.get_data()), real(r))[1]) if f is real else f for f in A.app.after_request_funcs[None]])
    _as(monkeypatch, PEND, 503, owner=False)
    assert seen and b"999" in seen[-1], "頂替的內容要在會員過濾之前放進回應"


@pytest.mark.parametrize("out", [dict(GOOD, stale=True), dict(GOOD, load_failed=True), dict(GOOD, pending=True)])
def test_incomplete_answers_are_not_saved(monkeypatch, out):
    _as(monkeypatch, out)
    assert not L._mem


def test_other_errors_are_not_hidden(monkeypatch):
    _as(monkeypatch, GOOD)
    assert _as(monkeypatch, {"error": "boom"}, 500).status_code == 500
    assert _as(monkeypatch, {"error": "db", "code": "db_unavailable"}, 503).status_code == 503


def test_keep_list_has_nothing_personal_or_intraday():
    rules = {r.rule for r in A.app.url_map.iter_rules()}
    assert L.KEEP <= rules
    for p in L.KEEP:
        assert not p.startswith(("/api/my", "/api/me", "/api/signals", "/api/positions", "/api/admin", "/api/quote", "/api/intraday", "/api/state"))
        assert protect._CACHE_TTL.get(p, 1) is not None, "明確標記不得快取的端點不可存"


def test_db_error_does_not_break_the_answer(monkeypatch):
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert _as(monkeypatch, PEND, 503).status_code == 503 and L._st["loaded"] is False


def test_unchanged_content_still_refreshes_its_time(monkeypatch):
    """內容 18 小時沒變時，存下的時間也要跟著更新，重啟後才不會被當成過期。"""
    _as(monkeypatch, GOOD)
    assert L.flush() is True and L.flush() is False
    L._st["wrote"] -= 7 * 3600
    assert L.flush() is True


def test_restore_runs_once_when_called_together(monkeypatch):
    import threading
    from state_store import store
    _as(monkeypatch, GOOD); L.flush(); _restart()
    n, real = [], store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: (n.append(k) if k == L.META else None, time.sleep(0.05), real(k))[2])
    ts = [threading.Thread(target=L.restore) for _ in range(5)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert len(n) == 1 and len(L._mem) == 1
