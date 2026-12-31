"""2026-12-31 效能優化：釘住「少做的重複工作」與「輸出不變」。

1. JSON 輸出先直接編碼，遇到 NaN／numpy 才走整份清理；兩條路輸出相同。
2. 會員版過濾結果依「內容雜湊」記住：同一份內容只過濾一次；內容不同、換日、看的人是站主都不會拿錯。
3. 內部細節掃描：掃過沒問題的內容才記，有問題的每次都攔。
4. 通知、自選股公告：拿自選股代號只查一次，不再連帶多查公告。
5. 日曆來源的下次抓取時刻：休市表整段只讀一次，結果與逐日判斷相同。
6. 基本面雷達：同一份名單只編碼一次。
"""
import json
import math
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

import app as A
import members
import protect
import state_store
from state_store import store

UA = {"User-Agent": "Mozilla/5.0"}


@pytest.fixture()
def member(monkeypatch):
    """登入中的一般會員（不是站主），自選股兩檔。"""
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(members, "login_wall_off", lambda: False)
    members.ensure_tables()
    sub = "perf1231"
    members.upsert_member(sub, "perf1231@example.test", "測試")
    with store._conn() as c:
        c.execute("DELETE FROM member_watch WHERE sub=?", (sub,))
        for code in ("2330", "6488"):
            c.execute("INSERT INTO member_watch (sub, grp, code, name, market, added_at) VALUES (?,?,?,?,?,?)",
                      (sub, "自選股", code, "測試" + code, "TSE", "2026-12-31"))
    members.invalidate_member(sub)
    cl = A.app.test_client()
    cl.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600, "g": members._gen(members.get_member(sub))}))
    yield cl
    members.invalidate_member(sub)


@pytest.fixture()
def sqls(monkeypatch):
    got, real = [], state_store._CursorShim.execute

    def ex(self, sql, params=()):
        got.append(" ".join(sql.split()))
        return real(self, sql, params)
    monkeypatch.setattr(state_store._CursorShim, "execute", ex)
    return got


# ── 1. JSON 輸出 ──
@pytest.mark.parametrize("obj", [
    {"b": 1, "a": [1.5, None, True, "中文"], "t": (1, 2)},
    {"x": float("nan"), "y": [float("inf"), -float("inf"), 0.1]},
    {"i": np.int64(3), "f": np.float32(1.5), "n": np.float64("nan"), "a": np.array([1.0, np.nan]), "b": np.bool_(True)},
    {"d": datetime(2026, 12, 31, tzinfo=timezone.utc), "v": np.float64(0.1)},
])
def test_json_output_same_as_full_clean(obj):
    old = super(A._SafeJSONProvider, A.app.json).dumps(A._json_clean(obj))
    new = A.app.json.dumps(obj)
    assert new == old
    assert "NaN" not in new and "Infinity" not in new


def test_json_clean_only_when_needed(monkeypatch):
    n = []
    real = A._json_clean
    monkeypatch.setattr(A, "_json_clean", lambda o: n.append(1) or real(o))
    A.app.json.dumps({"rows": [{"v": 1.25}] * 50})
    assert not n
    assert json.loads(A.app.json.dumps({"v": math.nan})) == {"v": None}
    assert n


def test_says_failed_matches_parsing():
    mk = lambda b, t="application/json": A.app.response_class(b, mimetype=t)
    assert A._says_failed(mk('{"ok":false}')) and A._says_failed(mk('{"a":1,"ok": false}'))
    for b in ('{"ok":true}', '{"a":{"ok":false}}', '[{"ok":false}]', '{"a":1}', '"ok"', '{"ok":0}'):
        assert not A._says_failed(mk(b)), b
    assert not A._says_failed(mk('{"ok":false}', "text/plain"))


# ── 2. 會員版過濾 ──
def _scrub(path, body):
    with A.app.test_request_context(path):
        r = A.app.response_class(body, mimetype="application/json")
        members.scrub_private(r)
        return r.status_code, r.get_data(as_text=True)


BODY = {"active_signals": [{"code": "2330", "entry_price": 1}], "win_rate": {"win_rate": 50, "equity_curve": []}, "system_name": "測試",
        "account_balance": 500000, "scan_audit": {"run_id": "r1"}}


def test_member_scrub_runs_once_per_content(monkeypatch):
    n = []
    real = members._planb_member_view
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    monkeypatch.setattr(members, "_planb_member_view", lambda o: n.append(1) or real(o))
    protect.clear_cache()
    a = _scrub("/api/state", json.dumps(BODY))
    first = len(n)
    assert first and _scrub("/api/state", json.dumps(BODY)) == a and len(n) == first      # 同一份內容：直接用上次的結果
    j = json.loads(a[1])
    assert j["active_signals"] == [] and not {"win_rate", "account_balance", "scan_audit"} & set(j) and j["system_name"] == "測試"
    b = json.loads(_scrub("/api/state", json.dumps({**BODY, "system_name": "另一份"}))[1])
    assert b["system_name"] == "另一份" and len(n) > first                                 # 內容不同就重算
    # 同一份內容走別的路徑（過濾規則不同）不共用結果
    assert "win_rate" in json.loads(_scrub("/api/screener", json.dumps(BODY))[1])


def test_owner_never_gets_the_member_copy(monkeypatch):
    protect.clear_cache()
    who = {"o": False}
    monkeypatch.setattr(members, "viewer_is_owner", lambda: who["o"])
    raw = json.dumps(BODY)
    assert "account_balance" not in _scrub("/api/state", raw)[1]
    who["o"] = True
    assert _scrub("/api/state", raw)[1] == raw
    who["o"] = False
    assert "account_balance" not in _scrub("/api/state", raw)[1]


def test_scrub_memo_changes_with_the_day(monkeypatch):
    """權益曲線只畫到昨天：換日後同一份內容要重算。"""
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    protect.clear_cache()
    n = []
    real = members._strip
    monkeypatch.setattr(members, "_strip", lambda o: n.append(1) or real(o))
    raw, t = json.dumps({"a": 1}), time.time()
    _scrub("/api/state", raw)
    k = len(n)
    _scrub("/api/state", raw)
    assert len(n) == k
    monkeypatch.setattr(members.time, "time", lambda: t + 86400)
    _scrub("/api/state", raw)
    assert len(n) > k


def test_personal_endpoints_not_memoized(monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    protect.clear_cache()
    for p in ("/api/events", "/api/calendar/feed"):
        _scrub(p, json.dumps({"mine": ["2330"]}))
    assert not protect.scrub_memo._d


def test_memo_is_bounded():
    m = protect.Memo(3, 100)
    for i in range(10):
        m.put(i, b"x" * 30)
    assert len(m._d) == 3 and m.bytes == 90 and m.get(9) and m.get(0) is None
    m.put(9, b"y" * 95)
    assert m.bytes <= 100 and m.get(9) == b"y" * 95
    m.put("big", b"z" * 500)                       # 單筆超過上限：不留
    assert m.bytes == 0 and not m._d


# ── 3. 內部細節掃描 ──
def test_sensitive_scan_remembers_only_clean_bodies(monkeypatch):
    protect.clear_cache()
    n = []
    real = protect.has_sensitive
    monkeypatch.setattr(protect, "has_sensitive", lambda t: n.append(1) or real(t))

    def run(body):
        with A.app.test_request_context("/api/market/rankings"):
            r = A.app.response_class(body, mimetype="application/json")
            protect._scrub_internal(r)
            return r.get_data(as_text=True)
    ok = json.dumps({"rows": ["正常資料"] * 2000})
    assert run(ok) == ok and run(ok) == ok and len(n) == 1
    bad = json.dumps({"rows": ["正常資料"] * 2000, "e": "psycopg2.OperationalError"})
    for _ in range(3):
        assert "psycopg2" not in run(bad)
    assert len(n) == 4                              # 有問題的內容每次都重新檢查、每次都攔


# ── 4. 查詢次數 ──
def test_events_and_watch_news_read_announcements_once(member, sqls):
    for path in ("/api/events", "/api/news/watch"):
        assert member.get(path, headers=UA).status_code == 200      # 暖身：建表、身分快取
        sqls.clear()
        r = member.get(path, headers=UA)
        assert r.status_code == 200
        assert len([s for s in sqls if "FROM material_news" in s]) == 1, (path, sqls)
        assert len([s for s in sqls if "FROM member_watch" in s]) == 1, (path, sqls)
        assert len(sqls) <= 4, (path, sqls)
    assert member.get("/api/news/watch", headers=UA).get_json()["codes"] == ["2330", "6488"]


def test_own_codes_empty_when_not_logged_in(monkeypatch):
    monkeypatch.setattr(members, "enabled", lambda: True)
    with A.app.test_request_context("/api/events"):
        assert A._member_own_codes() == set()
    monkeypatch.setattr(members, "enabled", lambda: False)     # 單人模式：沒有會員，不拿站內清單頂替
    with A.app.test_request_context("/api/events"):
        assert A._member_own_codes() == set()


# ── 5. 日曆來源時刻 ──
def test_slots_same_result_with_one_holiday_read(monkeypatch):
    import calendar_rules as cr
    import calendar_sources as cs
    n = []
    hol = {"dates": ["2026-12-25", "2027-01-01"]}
    monkeypatch.setattr(cr, "holidays", lambda: n.append(1) or hol)
    now = datetime(2026, 12, 31, 9, 30, tzinfo=timezone(timedelta(hours=8)))

    def old(key):
        m, out = cs.SOURCES[key], []
        for k in range(-14, 15):
            d = now + timedelta(days=k)
            if m.get("trading") and (d.weekday() > 4 or d.date().isoformat() in hol["dates"]) or m.get("weekday") and d.weekday() > 4:
                continue
            out += [d.replace(hour=int(h[:2]), minute=int(h[3:]), second=0, microsecond=0) for h in m.get("at") or ()]
        return out
    seen = 0
    for key, m in cs.SOURCES.items():
        n.clear()
        assert cs._slots(key, now) == old(key), key
        assert len(n) == (1 if m.get("trading") and m.get("at") else 0), key
        assert cs.last_slot(key, now) == max((x for x in old(key) if x <= now), default=None), key
        seen += bool(m.get("trading") and m.get("at"))
    assert seen


# ── 6. 雷達 ──
def test_radar_list_encoded_once(monkeypatch):
    A._RADAR_BODY.clear()
    out, n, real = {"rows": [{"code": "2330", "name": "台積電"}]}, [], json.dumps
    monkeypatch.setattr(json, "dumps", lambda *a, **k: n.append(1) or real(*a, **k))
    a, b = A._radar_resp(out, kind="all").get_data(), A._radar_resp(out, kind="all").get_data()
    assert a == b and len(n) == 1
    assert A._radar_resp(dict(out, rows=[]), kind="all").get_json() == {"rows": []}      # 換一份名單就重編
