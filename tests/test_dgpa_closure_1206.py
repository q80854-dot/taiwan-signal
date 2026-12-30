"""2026-12-06 #3（站主核准「通通去處理」）：盤前依人事行政總處停班公告判定臨時休市，11:00 起以官方行情核對。"""
from datetime import datetime, timedelta, timezone

import pytest

import data_fetcher as df

TZ = timezone(timedelta(hours=8))


def _page(ymd, rows):
    y, m, d = ymd
    body = "".join(f"<TR><TD headers='city_Name'><FONT>{c}</FONT></TD><TD><FONT color=#FF0000>{t}</FONT></TD></TR>" for c, t in rows)
    return (f'<div class="Header_YMD">\n  {y}年\n  {m}月\n  {d}日 天然災害停止上班及上課情形\n</div>'
            f'<TABLE id="Table"><TBODY class="Table_Body">{body}<TR><TD colspan=3><p>1.備註</p></TD></TR></TBODY></TABLE>')


NOW = datetime(2026, 9, 1, 6, 0, tzinfo=TZ)        # 週二 06:00
TODAY = (115, 9, 1)
YEST = (115, 8, 31)


@pytest.mark.parametrize("html,closed,half", [
    (_page(TODAY, [("臺北市", "今天停止上班、停止上課。")]), True, False),
    (_page(TODAY, [("新北市", "今天停止上班、停止上課。"), ("臺北市", "今天停止上班、停止上課。")]), True, False),
    (_page(TODAY, [("臺北市", "今天照常上班、照常上課。")]), False, False),
    (_page(TODAY, [("臺北市", "今天上午停止上班、停止上課。")]), True, True),       # 12/30 站主核准：上午停班＝全日休市（證交所規定）
    (_page(TODAY, [("臺北市", "今天上午停止上班、下午照常上班。")]), True, True),
    (_page(TODAY, [("臺北市", "今天下午停止上班、停止上課。")]), False, True),
    (_page(TODAY, [("臺北市", "今天上午照常上班、下午停止上班。")]), None, True),
    (_page(TODAY, [("臺北市", "今天上午文山區停止上班。")]), None, True),
    (_page(TODAY, [("臺北市", "今天下午停止上班、停止上課。")]), False, True),
    (_page(TODAY, [("花蓮縣", "今天停止上班、停止上課。")]), False, False),
    (_page(TODAY, [("無停班停課訊息。", "")]), False, False),
    (_page(TODAY, [("臺北市", "明天停止上班、停止上課。")]), False, False),     # 今天的頁面寫明天：不是今天
    (_page(YEST, [("臺北市", "明天停止上班、停止上課。")]), True, False),      # 頁面還停在昨天
    (_page(YEST, [("臺北市", "今天停止上班、停止上課。")]), False, False),     # 昨天的「今天」不是今天
    (_page((115, 8, 20), [("臺北市", "今天停止上班、停止上課。")]), None, False),   # 頁面太舊
    ("<html>維護中</html>", None, False),
    # 2026-12-06 Codex 審查：局部行政區、全日字樣、晚上
    (_page(TODAY, [("臺北市", "文山區今天停止上班、停止上課，其餘行政區照常上班、照常上課。")]), None, False),
    (_page(TODAY, [("臺北市", "今天全日停止上班、停止上課。")]), True, False),
    (_page(TODAY, [("臺北市", "今天晚上停止上班、停止上課。")]), False, True),
    (_page(TODAY, [("臺北市", "今天上午照常上班，下午停止上班、停止上課。")]), None, True),
])
def test_parse(html, closed, half):
    r = df._dgpa_parse_taipei(html, NOW)
    assert r["closed"] is closed and r["half"] is half


def test_real_page_shape_no_message():
    html = ('<div class="Header_YMD">\n\n\n            115年\n            9月\n            1日 天然災害停止上班及上課情形\n        </div>'
            '<TABLE id="Table" rules="ALL"><TR class="Table_Head"><TH>縣市名稱</TH><TH>是否停止上班上課情形</TH></TR>'
            "<TBODY class=\"Table_Body\"><TR><TD headers='city_Name' colspan='2'><FONT color=#000000 ><h2>無停班停課訊息。</h2><br></FONT></TD></TR>"
            '<TR style="x"><TD colspan=3><p>1.若欲進入本總處網站首頁版面</p></TD></TR></TBODY></TABLE>')
    assert df._dgpa_parse_taipei(html, NOW)["closed"] is False


class _Store:
    def __init__(self):
        self.meta = {}

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.meta[k] = v
        return True


@pytest.fixture
def env(monkeypatch):
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    df._reset_typhoon_state()
    df._typhoon_past.pop("removed", None)      # 「確認有成交」的日子換日不清（12/06 fetch5），測試之間要另外清
    df._dgpa_state.update({"last": 0.0, "date": None, "half_noted": None})
    monkeypatch.setattr(df, "_is_national_holiday", lambda now: False)
    monkeypatch.setattr(df, "_remember_typhoon_closure", lambda d: None)
    sent = []
    monkeypatch.setattr(df, "_closure_notify", lambda t: sent.append(t))
    yield st, sent
    df._reset_typhoon_state()
    df._typhoon_past.pop("removed", None)


def test_morning_dgpa_marks_closed_then_mis_overrides(env, monkeypatch):
    st, sent = env
    monkeypatch.setattr(df, "_dgpa_check", lambda now: True)
    assert df.refresh_typhoon_state(NOW) == "typhoon"
    assert st.meta["typhoon_closure"]["source"] == "dgpa" and len(sent) == 1
    assert df._closure_reason(NOW) == "typhoon"
    monkeypatch.setattr(df, "_market_probe_today", lambda now: True)
    later = NOW.replace(hour=11, minute=5)
    assert df.refresh_typhoon_state(later) is None
    assert st.meta["typhoon_closure"]["reason"] is None and len(sent) == 2


def test_morning_dgpa_then_mis_confirms(env, monkeypatch):
    st, sent = env
    monkeypatch.setattr(df, "_dgpa_check", lambda now: True)
    df.refresh_typhoon_state(NOW)
    monkeypatch.setattr(df, "_market_probe_today", lambda now: False)
    assert df.refresh_typhoon_state(NOW.replace(hour=11, minute=5)) == "typhoon"
    assert st.meta["typhoon_closure"].get("source") is None        # 行情確認後改為正式判定


def test_restart_keeps_dgpa_unresolved(env, monkeypatch):
    st, sent = env
    st.meta["typhoon_closure"] = {"date": "2026-09-01", "reason": "typhoon", "source": "dgpa"}
    monkeypatch.setattr(df, "_dgpa_check", lambda now: None)
    assert df.refresh_typhoon_state(NOW) == "typhoon"
    assert df._typhoon_state["resolved"] is False


def test_no_dgpa_no_change(env, monkeypatch):
    monkeypatch.setattr(df, "_dgpa_check", lambda now: False)
    assert df.refresh_typhoon_state(NOW) is None and df._closure_reason(NOW) is None


def test_dgpa_check_offline_mode(monkeypatch):
    df._dgpa_state.update({"last": 0.0, "date": None})
    called = []
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: called.append(1))
    with df.no_network():
        assert df._dgpa_check(NOW) is None
    assert called == []


def test_morning_jobs_refresh_before_session_check():
    import inspect
    import scheduled_jobs as sj
    for fn in (sj.job_premarket_scan, sj.job_addon_scan, sj.job_premarket_report):
        src = inspect.getsource(fn)
        assert "refresh_typhoon_state()" in src
        i = src.index("refresh_typhoon_state()")
        j = src.find("get_market_session()", i)
        k = src.find("_tw_market_closed_today()", i)
        assert max(j, k) > i


def test_dgpa_correction_revokes_provisional_closure(monkeypatch):
    """05:45 依公告暫定休市，06:00 前公告更正為臺北市沒有停班 → 撤銷暫定判定並寫回資料庫。"""
    import state_store
    st = _Store()
    monkeypatch.setattr(state_store, "store", st)
    monkeypatch.setattr(df, "_closure_notify", lambda t: None)
    monkeypatch.setattr(df, "_is_national_holiday", lambda now: False)
    df._typhoon_state.update({"date": None, "reason": None, "resolved": False, "last_probe": 0.0})
    seq = iter([True, False])
    monkeypatch.setattr(df, "_dgpa_check", lambda now: next(seq))
    t1 = datetime(2026, 9, 1, 5, 45, tzinfo=TZ)
    assert df.refresh_typhoon_state(t1) == "typhoon"
    assert st.meta["typhoon_closure"]["source"] == "dgpa"
    assert df.refresh_typhoon_state(t1 + timedelta(minutes=15)) is None
    assert st.meta["typhoon_closure"]["source"] == "dgpa_revoked" and st.meta["typhoon_closure"]["reason"] is None


def test_provisional_dgpa_not_loaded_into_past_dates(monkeypatch):
    import state_store
    st = _Store()
    st.meta["typhoon_closure"] = {"date": "2026-09-01", "reason": "typhoon", "source": "dgpa"}
    monkeypatch.setattr(state_store, "store", st)
    df._typhoon_past.pop("removed", None)
    df._typhoon_past.update({"loaded": False, "dates": set()})
    df._load_typhoon_past()
    assert "2026-09-01" not in df._typhoon_past["dates"]
    df._typhoon_past.update({"loaded": False, "dates": set()})
    st.meta["typhoon_closure"] = {"date": "2026-09-01", "reason": "typhoon"}       # MIS 確認過的休市
    df._load_typhoon_past()
    assert "2026-09-01" in df._typhoon_past["dates"]
    df._typhoon_past.update({"loaded": False, "dates": set()})


def test_throttled_check_returns_last_result(monkeypatch):
    class R:
        status_code = 200
        content = _page(TODAY, [("臺北市", "今天停止上班、停止上課。")]).encode()
    calls = []
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: calls.append(1) or R())
    monkeypatch.setattr(df, "_closure_notify", lambda t: None)
    df._dgpa_state.update({"last": 0.0, "date": None, "res": None})
    assert df._dgpa_check(NOW) is True
    assert df._dgpa_check(NOW) is True and len(calls) == 1       # 節流中回上次結果，不回 None
    df._dgpa_state.update({"last": 0.0, "date": None, "res": None})


def test_dgpa_check_sends_html_accept(monkeypatch):
    """2026-12-17：人事行政總處停班頁是 HTML；送 Accept: application/json 在正式環境回 406，停班判定失效。"""
    import data_fetcher as df
    seen = {}

    class R:
        status_code = 200
        content = "<html></html>".encode()

    def fake_get(url, headers=None, timeout=None):
        seen["h"] = headers
        return R()
    monkeypatch.setattr(df.requests, "get", fake_get)
    monkeypatch.setattr(df, "network_allowed", lambda: True)
    monkeypatch.setitem(df._dgpa_state, "date", None)
    from datetime import datetime
    df._dgpa_check(datetime(2026, 12, 17, 8, 30))
    assert "text/html" in seen["h"]["Accept"] and "application/json" not in seen["h"]["Accept"]
