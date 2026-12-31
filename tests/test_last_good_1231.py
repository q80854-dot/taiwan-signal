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


def test_index_close_survives_restart_with_its_own_date(monkeypatch):
    """重啟後官方檔還沒抓到：會員首頁用存下的官方收盤，日期照實、標 stale；太舊或沒有就不顯示。"""
    import data_fetcher
    import req_budget
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=8)))
    d = [(now - timedelta(days=n)).strftime("%Y-%m-%d") for n in (2, 1)]
    good = [(d[0], 1, 1, 1, 29800.0), (d[1], 1, 1, 1, 29900.0)]
    monkeypatch.setattr(A.intraday_access, "allowed", lambda: False)
    c, n_ = A.app.test_client(), iter(range(9))

    def pulse():                                               # 這個端點有 5 秒共用快取：每次換一個參數
        return c.get(f"/api/public/pulse?t={next(n_)}").get_json()

    def pending(*a, **k):
        raise req_budget.Pending("index", 4)
    L._ix.clear()
    monkeypatch.setattr(data_fetcher, "twse_index_history_web", pending)
    assert pulse()["price"] is None
    monkeypatch.setattr(data_fetcher, "twse_index_history_web", lambda n: (good, None))
    j = pulse()
    assert j["price"] == 29900.0 and j["stale"] is False
    L._ix.clear()                                             # 重啟
    monkeypatch.setattr(data_fetcher, "twse_index_history_web", pending)
    j = pulse()
    assert (j["ok"], j["price"], j["prev"], j["date"], j["price_type"], j["stale"]) == (True, 29900.0, 29800.0, d[1], "official_close", True)
    monkeypatch.setattr(data_fetcher, "twse_index_history_web", lambda n: 1 / 0)
    assert pulse()["price"] == 29900.0                         # 抓取直接失敗也一樣
    from state_store import store
    store.set_meta(L.INDEX_KEY, {"pts": [["2026-01-02", 1, 1, 1, 5.0]]})
    assert pulse()["price"] is None


def test_index_close_never_goes_backwards():
    from state_store import store
    L._ix.clear()
    L.index_close([["2026-12-29", 1, 1, 1, 1.0], ["2026-12-30", 1, 1, 1, 2.0]])
    L.index_close([["2026-12-28", 1, 1, 1, 0.5], ["2026-12-29", 1, 1, 1, 1.0]])
    L.index_close([["2026-12-31", 1, 1, 1, 9.0]], old=True)
    assert store.get_meta(L.INDEX_KEY)["pts"][-1][0] == "2026-12-30"


@pytest.mark.parametrize("body,bad", [
    (b'{"a":1,"partial":["turnover"]}', True), (b'{"partial": true}', True), (b'{"stale": true}', True), (b'{"pending":true}', True),
    (b'{"load_failed":"x"}', True), (b'{"partial":[]}', False), (b'{"partial": false, "stale":false}', False), (b'{"stale": null}', False)])
def test_only_complete_answers_are_kept(body, bad):
    assert bool(L.INCOMPLETE.search(body)) is bad


@pytest.mark.parametrize("path,ep", [("/api/index/history", "api_index_history"), ("/api/market/turnover", "api_market_turnover")])
def test_pending_answers_sent_as_200_are_replaced_too(monkeypatch, path, ep):
    from flask import jsonify
    now = {"v": {"ok": True, "series": [{"d": "2026-12-30", "c": 100.0}]}}
    monkeypatch.setitem(A.app.view_functions, ep, lambda: jsonify(now["v"]))
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    get = lambda: (protect.clear_cache(), A.app.test_client().get(path))[1]
    good = get().get_json()
    now["v"] = {"ok": False, "load_failed": True, "pending": True, "series": []}
    r = get()
    assert r.get_json() == good and r.headers["X-Data-Stale"] == "1" and r.headers["X-Data-Saved"]
    now["v"] = {"ok": False, "error": "x", "series": []}
    assert get().get_json()["ok"] is False, "不是「還在讀」的回應不頂替"


def test_visitors_do_not_all_wait_when_a_saved_copy_exists(monkeypatch):
    """來源沒有回應：第一個人等滿；之後手上有存下的就先給，沒有存下的照舊等。"""
    import threading
    import req_budget as R
    monkeypatch.setattr(R, "SCALE", 1.0)
    gate = threading.Event()

    def ask(path, key):
        with A.app.test_request_context(path):
            t = time.perf_counter()
            with pytest.raises(R.Pending):
                R.run(key, lambda: gate.wait(20), 1.2)
            R._INFLIGHT.clear()                # 背景那一輪結束、又重新開始抓
            return time.perf_counter() - t
    try:
        _as(monkeypatch, GOOD)
        assert ask(P, "t:a") > 1.1, "第一次照舊等滿"
        assert ask(P, "t:a") < 0.8, "剛確認過沒有回應、手上有存下的 → 先給"
        assert ask("/api/market/breadth", "t:a") > 1.1, "沒有存下的照舊等滿"
        with A.app.test_request_context(P):
            with pytest.raises(R.Pending):
                R.run("t:b", lambda: gate.wait(20), 0.0)
        assert "t:b" not in R._SLOW, "只排背景不等的不算來源沒有回應"
        R._SLOW["t:a"] -= R.SLOW_S + 1
        assert ask(P, "t:a") > 1.1, "過一分鐘再給來源一次完整的機會"
    finally:
        gate.set()
