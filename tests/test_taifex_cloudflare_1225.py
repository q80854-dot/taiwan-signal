"""12/25 期交所網站改用 Cloudflare 驗證擋自動程式（站主截圖；Render 日誌 12/25 15:50 起 futures_web HTTP 403）。
不繞過驗證：認出驗證頁就冷卻、改走 OpenAPI／FinMind，不每輪重打、不往前一天再打。"""
import pytest

import taifex as T


class _R:
    def __init__(self, status=200, headers=None, content=b""):
        self.status_code = status
        self.headers = headers or {}
        self.content = content


CHALLENGE = _R(403, {"cf-mitigated": "challenge", "Content-Type": "text/html"},
               b"<!DOCTYPE html><html><head><title>Just a moment...</title>")


@pytest.fixture(autouse=True)
def _reset_block():
    T._web_block.update({"until": 0.0, "since": None, "n": 0, "loaded": True})
    yield
    T._web_block.update({"until": 0.0, "since": None, "n": 0, "loaded": True})


def test_web_block_survives_restart_1226(monkeypatch):
    """12/26 健檢：冷卻寫進 meta，重啟後讀回；過期或超過一次冷卻長度的紀錄不採用。"""
    import time as _t
    saved = {}
    class _S:
        def get_meta(self, k, d=None):
            return saved.get(k, d)
        def read_meta(self, k):
            return ("ok", saved[k]) if k in saved else ("missing", None)
        def set_meta(self, k, v):
            saved[k] = v
    import state_store
    monkeypatch.setattr(state_store, "store", _S())
    T._web_block.update(until=_t.time() + 600, since=_t.time(), n=2)
    T.block_cooldown._save(T._web_block, T._WEB_BLOCK_META)
    T._web_block.update({"until": 0.0, "since": None, "n": 0, "loaded": False})     # 模擬重啟
    T._web_block_load()
    assert T._web_block["until"] > _t.time() and T._web_block["n"] == 2
    old = _t.time() - 5                          # 12/27：剛過期的可以立刻再試，但記得擋過幾次，再被擋要接著加長
    saved[T._WEB_BLOCK_META] = {"until": old, "since": old - 1800, "n": 1}
    T._web_block.update({"until": 0.0, "since": None, "n": 0, "loaded": False})
    T._web_block_load()
    assert T._web_block["until"] <= _t.time() and T._web_block["n"] == 1
    for bad in (_t.time() - T.block_cooldown.FORGET - 5, _t.time() + T.block_cooldown.MAX + 3600):
        saved[T._WEB_BLOCK_META] = {"until": bad, "since": None, "n": 1}
        T._web_block.update({"until": 0.0, "since": None, "n": 0, "loaded": False})
        T._web_block_load()
        assert T._web_block["until"] == 0.0


def test_is_challenge_detects_cloudflare_page():
    assert T._is_challenge(CHALLENGE)
    assert T._is_challenge(_R(403, {}, b"<html>Just a moment...</html>"))
    assert not T._is_challenge(_R(403, {}, b"Forbidden"))
    assert not T._is_challenge(_R(200, {"cf-mitigated": "challenge"}, b"x"))


def test_web_challenge_sets_cooldown_and_skips_next_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: calls.append(1) or CHALLENGE)
    with pytest.raises(T.Blocked):
        T.fetch_futures_web()
    assert T._web_block["until"] > 0 and T._web_block["since"]
    with pytest.raises(T.Blocked, match="冷卻中"):
        T.fetch_futures_web()
    assert len(calls) == 1, "冷卻期間不再打期交所網站"


def test_fetch_taifex_blocked_web_does_not_retry_previous_day(monkeypatch):
    posts = []
    monkeypatch.setattr(T, "_get", lambda path, tries=3: [])
    monkeypatch.setattr(T, "_need_newer", lambda d, now=None: True)
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: posts.append(1) or CHALLENGE)
    out = T.fetch_taifex()
    assert len(posts) == 1, "被驗證擋下就停，不往前一天再打"
    assert any("安全驗證" in e for e in out["errors"])
    assert not (out.get("futures") or {}).get("items"), "沒資料就是沒資料，不補值"


def test_openapi_challenge_is_reported_not_retried(monkeypatch):
    n = []
    monkeypatch.setattr(T.requests, "get", lambda *a, **k: n.append(1) or CHALLENGE)
    monkeypatch.setattr(T.time, "sleep", lambda s: None)
    with pytest.raises(T.Blocked):
        T._get("/PutCallRatio")
    assert len(n) == 1


def test_web_recovers_after_cooldown(monkeypatch):
    T._web_block.update({"until": 1.0, "since": 1.0, "n": 3})       # 冷卻已過
    csv = ("日期,商品名稱,身份別,多方未平倉口數,空方未平倉口數,多空未平倉口數淨額\n"
           "2026/12/24,臺股期貨,外資及陸資,100,300,-200\n").encode("utf-8")
    monkeypatch.setattr(T.requests, "post", lambda *a, **k: _R(200, {}, csv))
    got = T.fetch_futures_web()
    assert isinstance(got, dict) and "items" in got, "冷卻過後照常打網站、照常解析"
    assert T._web_block["since"] is None, "網站恢復正常回應就清掉被擋紀錄"


def test_no_bypass_tooling_in_taifex():
    import pathlib
    src = pathlib.Path(T.__file__).read_text(encoding="utf-8").lower()
    for bad in ("cloudscraper", "undetected", "playwright", "selenium", "cf_clearance", "curl_cffi"):
        assert bad not in src, f"不繞過期交所的驗證：{bad}"


# ── 健檢：主來源 OpenAPI 正常時，備援網站被擋不發紅色異常（站主 12/25 17:17 收到 fail 1） ──
def _rows(web_state, api_state, web_inc=3):
    rows = [{"host": "www.taifex.com.tw", "name": "期交所 TAIFEX", "state": web_state, "fail_incidents": web_inc,
             "last_err": "對方回應錯誤（HTTP 403）", "last_ok_ago": 66000},
            {"host": "www.twse.com.tw", "name": "證交所 TWSE", "state": "ok", "fail_incidents": 0}]
    if api_state:
        rows.append({"host": "openapi.taifex.com.tw", "name": "期交所 OpenAPI", "state": api_state, "fail_incidents": 0})
    return rows


def _snap(rows):
    return {"at": 0, "sources": rows,
            "counts": {k: sum(1 for r in rows if r["state"] == k) for k in ("ok", "warn", "down", "limited", "unknown")}}


def test_health_ok_when_taifex_web_blocked_but_openapi_ok(monkeypatch):
    import source_health as sh
    monkeypatch.setattr(sh, "snapshot", lambda: _snap(_rows("down", "ok")))
    lvl, msg = sh.summary()
    assert lvl == "ok", msg
    assert "主來源正常" in msg and "期交所 TAIFEX" in msg, "照實寫出備援連不上"


def test_health_still_fails_when_openapi_also_down(monkeypatch):
    import source_health as sh
    rows = _rows("down", "down")
    rows[-1]["fail_incidents"] = 3
    monkeypatch.setattr(sh, "snapshot", lambda: _snap(rows))
    lvl, msg = sh.summary()
    assert lvl == "fail" and "期交所" in msg


def test_health_fails_when_openapi_never_seen(monkeypatch):
    import source_health as sh
    monkeypatch.setattr(sh, "snapshot", lambda: _snap(_rows("down", None)))
    lvl, _ = sh.summary()
    assert lvl == "fail", "主來源沒有紀錄時不能假設它正常"


def test_health_warn_rate_not_raised_for_covered_backup(monkeypatch):
    import source_health as sh
    monkeypatch.setattr(sh, "snapshot", lambda: _snap(_rows("warn", "ok")))
    lvl, msg = sh.summary()
    assert lvl == "ok" and "成功率偏低" not in msg


def test_ops_center_lists_covered_backup_as_minor():
    import source_health as sh
    k = sh.classify_down(_snap(_rows("down", "ok")))
    assert not k["crit"] and [r["host"] for r in k["sec"]] == ["www.taifex.com.tw"]


def test_source_watch_counts_finmind_fill_as_ok(monkeypatch):
    import source_watch
    got = []
    monkeypatch.setattr(source_watch, "outcome", lambda k, ok, msg="": got.append((k, ok)))
    T._watch_outcome({"futures": {}}, {"futures": {"source": "finmind", "items": {"a": 1}}})
    T._watch_outcome({"futures": {}}, {"futures": {}})
    T._watch_outcome({"futures": {"items": {"a": 1}}}, {"futures": {"items": {"a": 1}}})
    assert got == [("taifex", True), ("taifex", False), ("taifex", True)]
