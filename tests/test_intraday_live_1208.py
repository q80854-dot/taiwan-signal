"""2026-12-08 站主「加權指數 · 今日分時要即時修正」：
- 每分鐘補一次 MIS 指數取點（job_index_tick），逢 5 分鐘整點由全市場快照記錄；
- index_intraday 另存今天最新一筆開盤／最高／最低／現價（last），分時卡在官方日線公布前顯示這組值；
- MIS 取不到時每分鐘取點不用日線值充數；
- 前端走勢圖橫軸依時間（09:00–13:30），開高低收依「今日日線 > 今日即時 > 最近日線（標非今日）」選用。"""
import json
import os
import re
import subprocess
import time
import uuid
from datetime import datetime

import pytest

import app as app_module
import members
import realtime
import scheduled_jobs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def _after_close_clock(monkeypatch):
    """時鐘固定在今天 14:00（收盤後）。_append_index_series 不收「成交時間晚於現在」的取點（2026-12-16），
    不固定的話，盤前或盤中跑測試時 09:05、13:30 等取點會被擋掉，結果跟著時鐘變。個別測試可再自行覆寫。"""
    _real = realtime.now_tpe()
    monkeypatch.setattr(realtime, "now_tpe", lambda: _real.replace(hour=14, minute=0, second=0, microsecond=0))


class _S:
    def __init__(self):
        self.meta = {}

    def get_meta(self, k, d=None):
        return self.meta.get(k, d)

    def set_meta(self, k, v):
        self.meta[k] = json.loads(json.dumps(v))

    def read_meta(self, k):
        return ("ok", self.meta[k]) if k in self.meta else ("missing", None)


def _today():
    return realtime.now_tpe().strftime("%Y-%m-%d")


def _ix(price, t, **kw):
    d = {"price": price, "prev_close": 27000.0, "open": 27050.0, "high": 27300.0, "low": 26950.0,
         "time": t, "date": _today()}
    d.update(kw)
    return d


def test_append_keeps_last_ohlc_and_orders_points():
    s = _S()
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27100.0, "09:05:00")}})
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27200.0, "09:07:00", high=27350.0)}})
    # 較早完成的取點（時間比最後一點早）要插在正確位置，不能排到最後；也不能讓 last 倒退
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27150.0, "09:06:00")}})
    # 同一分鐘以較新取點覆蓋
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27210.0, "09:07:30", high=27360.0)}})
    cur = s.meta["index_intraday"]
    assert [p[:2] for p in cur["series"]["TAIEX"]] == [["09:05", 27100.0], ["09:06", 27150.0], ["09:07", 27210.0]]
    # 同一分鐘較舊的回應後到：不可蓋掉較新的價，也不可改 last／昨收
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27190.0, "09:07:05", prev_close=26000.0)}})
    cur = s.meta["index_intraday"]
    assert cur["series"]["TAIEX"][-1] == ["09:07", 27210.0, "09:07:30"]
    assert cur["last"]["TAIEX"]["price"] == 27210.0 and cur["prev"]["TAIEX"] == 27000.0
    last = cur["last"]["TAIEX"]
    assert last["price"] == 27210.0 and last["high"] == 27360.0 and last["open"] == 27050.0
    assert last["low"] == 26950.0 and last["time"] == "09:07:30" and last["date"] == _today()


def test_append_skips_stale_fallback_and_other_days():
    s = _S()
    snap = {"indices": {
        "TAIEX": {"price": 27000.0, "prev_close": 26900.0, "high": None, "low": None, "time": None,
                  "date": None, "stale": True, "source": "official"},
        "OTC": dict(_ix(300.0, "10:00:00"), date="2026-01-02", prev_close=299.0),
    }}
    scheduled_jobs._append_index_series(s, snap)
    assert "index_intraday" not in s.meta          # 沒有今天的即時值：不寫、不造點
    snap2 = {"indices": {"TAIEX": dict(_ix(27000.0, "10:00:00"), stale=True)}}
    scheduled_jobs._append_index_series(s, snap2)
    assert "index_intraday" not in s.meta


def test_fetch_indices_no_fallback_when_mis_fails(monkeypatch):
    class R:
        status_code = 503

        def json(self):
            return {}

    class Sess:
        def get(self, *a, **k):
            return R()

    import data_fetcher
    called = []
    monkeypatch.setattr(realtime, "_get_session", lambda: Sess())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setattr(data_fetcher, "_fetch_twii", lambda: called.append("twii") or {"price": 1.0})
    monkeypatch.setattr(data_fetcher, "_fetch_tpex", lambda: called.append("tpex") or {"price": 1.0})
    assert realtime.fetch_indices(fallback=False) == {}
    assert called == []


def test_fetch_indices_includes_open(monkeypatch):
    row = {"z": "27100.5", "y": "27000", "o": "27050.25", "h": "27300", "l": "26950", "t": "09:30:00",
           "d": realtime.now_tpe().strftime("%Y%m%d"), "c": "t00", "n": "發行量加權股價指數", "ex": "tse"}

    class R:
        status_code = 200

        def json(self):
            return {"msgArray": [row]}

    class Sess:
        def get(self, *a, **k):
            return R()

    monkeypatch.setattr(realtime, "_get_session", lambda: Sess())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    out = realtime.fetch_indices(fallback=False)
    q = realtime.parse_mis_row(row)
    assert q and out["TAIEX"]["open"] == q["open"] and out["TAIEX"]["high"] == q["high"]


def _at(monkeypatch, hh, mm):
    t = realtime.TZ.localize(datetime(2026, 12, 8, hh, mm)) if hasattr(realtime.TZ, "localize") \
        else datetime(2026, 12, 8, hh, mm, tzinfo=realtime.TZ)
    monkeypatch.setattr(realtime, "now_tpe", lambda: t)
    return t


def test_index_tick_skips_snapshot_minutes_and_closed_market(monkeypatch):
    import data_fetcher
    calls = []
    monkeypatch.setattr(realtime, "fetch_indices", lambda fallback=True, deadline=None: calls.append(fallback) or {})
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: True)
    _at(monkeypatch, 10, 5)
    scheduled_jobs.job_index_tick()
    assert calls == [False]                    # 5 分鐘整點也取（快照可能跨分鐘或整輪失敗）；只要 MIS 即時值
    _at(monkeypatch, 10, 6)
    scheduled_jobs.job_index_tick()
    assert calls == [False, False]
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: False)
    _at(monkeypatch, 13, 41)
    scheduled_jobs.job_index_tick()
    assert calls == [False, False]
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: True)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "holiday"})
    _at(monkeypatch, 10, 7)
    scheduled_jobs.job_index_tick()
    assert calls == [False, False]


def test_index_tick_writes_series(monkeypatch):
    import data_fetcher
    from state_store import store
    s = _S()
    monkeypatch.setattr(store, "get_meta", s.get_meta)
    monkeypatch.setattr(store, "set_meta", s.set_meta)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "open"})
    monkeypatch.setattr(realtime, "market_open", lambda dt=None: True)
    _at(monkeypatch, 10, 6)
    monkeypatch.setattr(realtime, "fetch_indices", lambda fallback=True, deadline=None: {"TAIEX": dict(_ix(27100.0, "10:06:00"), date="2026-12-08")})
    scheduled_jobs.job_index_tick()
    cur = s.meta["index_intraday"]
    assert cur["date"] == "2026-12-08" and cur["series"]["TAIEX"] == [["10:06", 27100.0, "10:06:00"]]
    assert cur["last"]["TAIEX"]["open"] == 27050.0


def test_index_tick_registered_every_30s_in_session():
    from tests._appsrc import app_source
    src = app_source()
    line = [ln for ln in src.splitlines() if 'id="index_tick"' in ln]
    assert len(line) == 1
    # 2026-12-16 站主核准：每 30 秒（:07、:37），避開 :00 到價檢查／5 分鐘快照與 :15、:45 熱報價同時啟動
    assert 'hour="9-13", minute="*", second="7,37", day_of_week="mon-fri"' in line[0] and "max_instances=1" in line[0]
    assert "coalesce=True" in line[0] and "misfire_grace_time=15" in line[0]
    for ln in src.splitlines():                  # 其他盤中 MIS 工作不在 :07／:37 啟動
        if "add_job(job_" in ln and 'id="index_tick"' not in ln:
            assert 'second="7' not in ln and ',37"' not in ln


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    c = app_module.app.test_client()
    sub = "u-" + uuid.uuid4().hex[:8]
    members.upsert_member(sub, "someone@example.com", "u")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
    return c


def test_series_endpoint_returns_last(cl, monkeypatch):
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)   # 12/22 OWNER-1222-MIS-OWNER-ONLY：盤中資料只給站主
    from state_store import store
    cur = {"date": _today(), "series": {"TAIEX": [["09:05", 27100.0]]}, "prev": {"TAIEX": 27000.0},
           "last": {"TAIEX": _ix(27100.0, "09:05:00")}}
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", cur))
    j = cl.get("/api/intraday/series").get_json()
    assert j["last"]["TAIEX"]["open"] == 27050.0 and "market_open" in j
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", dict(cur, date="2026-01-02")))
    j = cl.get("/api/intraday/series?symbol=TAIEX").get_json()   # 換網址避開回應快取
    assert j["last"] == {} and j["series"] == {}       # 舊日資料不當今天


# ── 前端：用 node 實際執行 m6IntraBody，確認開高低收的來源選擇與時間軸 ──
def _js_fn():
    with open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8") as f:
        s = f.read()
    a = s.index("function m6IntraBody(){")
    b = s.index("function m6IntraTick(){")
    return s[a:b]


_STUBS = r"""
const v5Num=v=>{if(v==null||v==='')return null;const n=Number(v);return isFinite(n)?n:null;};
const v5F=(v,dg=2)=>{const n=v5Num(v);return n==null?'—':n.toFixed(dg);};
const v5S=(v,dg=0)=>{const n=v5Num(v);return n==null?'—':(n>0?'+':n<0?'−':'')+Math.abs(n).toFixed(dg);};
const v5FP=(v,dg=2)=>{const t=v5F(v,dg);return t==='—'?t:t+'%';};
const v5C=v=>v>0?'up':v<0?'down':'';
const v5E=s=>String(s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const x6Md=d=>{const m=/\d{4}-(\d{2})-(\d{2})/.exec(String(d));return m?(+m[1])+'/'+(+m[2]):'';};
const x7Today=()=>TODAY;const _mktOpenNow=()=>OPEN;
"""


def _run(today, hist, ser, open_=True):
    code = (f"const TODAY={json.dumps(today)},OPEN={json.dumps(open_)};" + _STUBS + "const _x6={m:" +
            json.dumps({"hist": hist, "ser": ser}) + "};" + _js_fn() + "process.stdout.write(m6IntraBody());")
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout


HIST = {"series": [{"d": "2026-12-04", "o": 1, "h": 2, "l": 1, "c": 26800.0},
                   {"d": "2026-12-07", "o": 26900.0, "h": 27100.0, "l": 26850.0, "c": 27000.0}]}


def _stats(html):
    return re.findall(r'<div class="o-stat">([^<]+)<b[^>]*>([^<]*)</b>', html)


def test_frontend_uses_today_live_ohlc_before_official_daily():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27060.0], ["10:30", 27200.0], ["11:00", 27250.0]]},
           "prev": {"TAIEX": 27000.0},
           "last": {"TAIEX": {"price": 27250.0, "open": 27050.0, "high": 27300.0, "low": 26950.0,
                              "prev_close": 27000.0, "time": "11:00:12", "date": "2026-12-08"}}}
    out = _run("2026-12-08", HIST, ser)
    st = dict(_stats(out))
    assert st["開盤"] == "27050.00" and st["最高"] == "27300.00" and st["最低"] == "26950.00"
    assert st["現價"] == "27250.00" and st["漲跌點"] == "+250.00" and st["振幅"] == "1.30%"
    assert "今日證交所盤中快照（11:00 取點，盤中約每分鐘更新）" in out and "12/7 證交所日線" not in out
    # 橫軸依時間：09:01 在最左附近，11:00 在 120/270 處（不是拉滿整張圖）
    d = re.search(r'<path d="(M[^"]+)" fill="none"', out).group(1)
    xs = [float(m) for m in re.findall(r"[ML]([\d.]+),", d)]
    assert xs[0] == pytest.approx(1 * 760 / 270, abs=0.1) and xs[-1] == pytest.approx(120 * 760 / 270, abs=0.1)


def test_frontend_after_close_labels_close_and_prefers_official_daily():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27060.0], ["13:30", 27280.0]]},
           "prev": {"TAIEX": 27000.0},
           "last": {"TAIEX": {"price": 27280.0, "open": 27050.0, "high": 27300.0, "low": 26950.0,
                              "prev_close": 27000.0, "time": "13:30:00", "date": "2026-12-08"}}}
    out = _run("2026-12-08", HIST, ser, open_=False)
    st = dict(_stats(out))
    assert st["收盤"] == "27280.00" and "官方日線公布後改以日線為準" in out
    hist2 = {"series": HIST["series"] + [{"d": "2026-12-08", "o": 27050.0, "h": 27310.0, "l": 26950.0, "c": 27285.0}]}
    out2 = _run("2026-12-08", hist2, ser, open_=False)
    st2 = dict(_stats(out2))
    assert st2["收盤"] == "27285.00" and st2["最高"] == "27310.00" and "12/8 證交所日線" in out2 and "非今日" not in out2


def test_frontend_without_live_shows_old_daily_marked_not_today():
    ser = {"date": "2026-12-08", "series": {}, "prev": {}, "last": {}}
    out = _run("2026-12-08", HIST, ser)
    st = dict(_stats(out))
    assert st["收盤"] == "27000.00" and "12/7 證交所日線（非今日）" in out and "今日分時尚未累積" in out
    # last 不是今天的：不能當今天
    ser2 = dict(ser, last={"TAIEX": {"price": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "time": "11:00:00", "date": "2026-12-07"}})
    out2 = _run("2026-12-08", HIST, ser2)
    assert "今日證交所盤中快照" not in out2
    # 缺值顯示「—」，不補
    ser3 = dict(ser, last={"TAIEX": {"price": 27100.0, "open": None, "high": None, "low": None, "time": "09:00:05", "date": "2026-12-08"}},
                prev={"TAIEX": 27000.0})
    st3 = dict(_stats(_run("2026-12-08", HIST, ser3)))
    assert st3["開盤"] == "—" and st3["最高"] == "—" and st3["振幅"] == "—" and st3["現價"] == "27100.00"


def test_append_rejects_bad_time():
    s = _S()
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27100.0, "09:6")}})
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27100.0, "09:60:00")}})
    assert "index_intraday" not in s.meta


def test_index_failures_count_toward_breaker(monkeypatch):
    class R:
        status_code = 429

        def json(self):
            raise ValueError("not json")

    class Sess:
        def get(self, *a, **k):
            return R()

    monkeypatch.setattr(realtime, "_get_session", lambda: Sess())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setitem(realtime._stats, "mis_trips", 0)
    monkeypatch.setitem(realtime._stats, "idx_consec_fail", 0)
    realtime.fetch_indices(fallback=False)
    assert realtime._stats["idx_consec_fail"] == 1 and realtime._stats["mis_consec_fail"] == 0   # 零星一輪不計入共用斷路
    for _ in range(5):
        realtime.fetch_indices(fallback=False)
    assert realtime._mis_breaker_open()               # 連續失敗跳斷路
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)


def test_index_no_trade_yet_is_not_a_failure(monkeypatch):
    class R:
        status_code = 200

        def json(self):
            return {"msgArray": []}

    class Sess:
        def get(self, *a, **k):
            return R()

    monkeypatch.setattr(realtime, "_get_session", lambda: Sess())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    realtime.fetch_indices(fallback=False)
    assert realtime._stats["mis_consec_fail"] == 0


def test_frontend_breaks_line_on_gaps_and_drops_bad_times():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27060.0], ["09:02", 27070.0], ["09:30", 27100.0],
                                                     ["09:31", 27110.0], ["09:75", 1.0], ["14:10", 27120.0]]},
           "prev": {"TAIEX": 27000.0}, "last": {}}
    out = _run("2026-12-08", HIST, ser)
    d = re.search(r'<path d="(M[^"]+)" fill="none"', out).group(1)
    assert d.count("M") == 2                           # 09:02→09:30 相隔 28 分鐘：斷開成兩段
    assert "1.00" not in out and "沒有取得資料" in out  # 09:75、14:10 不畫
    # 取樣高／取樣低標實際取點（12/21 E03 改名，全天正式高低以官方日線為準）（昨收 27000 不算進最低；2026-12-08 Codex 第 2 輪）
    assert "取樣高 27110.00" in out and "取樣低 27060.00" in out and "昨收 27000.00" in out


def test_frontend_prev_close_must_be_previous_weekday():
    ser = {"date": "2026-12-08", "series": {}, "prev": {},
           "last": {"TAIEX": {"price": 27250.0, "open": 27050.0, "high": 27300.0, "low": 26950.0,
                              "time": "11:00:12", "date": "2026-12-08"}}}
    old = {"series": [{"d": "2026-12-02", "o": 1, "h": 2, "l": 1, "c": 26800.0},
                      {"d": "2026-12-03", "o": 26900.0, "h": 27100.0, "l": 26850.0, "c": 27000.0}]}
    st = dict(_stats(_run("2026-12-08", old, ser)))
    assert st["漲跌點"] == "—" and st["振幅"] == "—"    # 最近日線不是前一個平日：不拿來算
    st2 = dict(_stats(_run("2026-12-08", HIST, ser)))
    assert st2["漲跌點"] == "+250.00"                  # 12/07 是前一個平日：可用


# ── 收盤後官方回補（站主 12/08：「沒抓到的部分補齊」）──
def _mi5():
    with open(os.path.join(ROOT, "tests", "data", "mi5_index_20261207.json"), encoding="utf-8") as f:
        return json.load(f)


def test_backfill_parse_real_official_response():
    import index_backfill
    pts = index_backfill.parse(_mi5(), "20261207")
    # 09:00:00 那一筆（40963.46）是開盤前的昨收，不能當 09:00 的點（12/21 外部審查 E03）；改用 09:00:05
    assert len(pts) == 271 and pts[0] == ("09:00", 40456.67) and pts[-1] == ("13:30", 38886.28)
    assert all(t.endswith(tuple("0123456789")) and len(t) == 5 for t, _ in pts)
    assert index_backfill.parse({"stat": "很抱歉，沒有符合條件的資料!"}, "20261208") == []      # 還沒公布
    assert index_backfill.parse({"stat": "OK", "title": "115年12月08日 每5秒指數統計", "fields": ["x"], "data": []}, "20261208") is None


def test_backfill_replaces_series_and_fills_gaps():
    import index_backfill, threading
    s = _S()
    today = _today()
    s.set_meta("index_intraday", {"date": today, "series": {"TAIEX": [["09:01", 40900.0, "09:01:10"], ["11:00", 39500.0, "11:00:20"]]},
                                  "prev": {"TAIEX": 41000.0}, "last": {"TAIEX": {"price": 38890.0, "time": "13:30:00", "date": today}}})
    pts = index_backfill.parse(_mi5(), "20261207")
    assert index_backfill.apply(s, today, pts, threading.Lock())
    cur = s.meta["index_intraday"]
    assert len(cur["series"]["TAIEX"]) == 271 and cur["series"]["TAIEX"][-1] == ["13:30", 38886.28, "13:30:00"]
    assert cur["official"]["TAIEX"]["n"] == 271
    assert cur["prev"]["TAIEX"] == 41000.0 and cur["last"]["TAIEX"]["price"] == 38890.0   # 其他欄位不動
    # 不完整（缺尾盤）不替換
    s2 = _S()
    assert not index_backfill.apply(s2, today, pts[:-30], threading.Lock()) and "index_intraday" not in s2.meta


def test_backfill_job_waits_for_close_and_stops_when_done(monkeypatch):
    import data_fetcher, index_backfill
    from state_store import store
    s = _S()
    monkeypatch.setattr(store, "get_meta", s.get_meta)
    monkeypatch.setattr(store, "set_meta", s.set_meta)
    monkeypatch.setattr(store, "read_meta", s.read_meta)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "closed"})
    calls = []
    monkeypatch.setattr(index_backfill, "fetch", lambda ymd: calls.append(ymd) or index_backfill.parse(_mi5(), "20261207"))
    _at(monkeypatch, 13, 30)
    scheduled_jobs.job_index_backfill()
    assert calls == []                                  # 13:40 前不抓
    _at(monkeypatch, 13, 40)
    scheduled_jobs.job_index_backfill()
    assert calls == ["20261208"] and s.meta["index_intraday"]["official"]["TAIEX"]
    _at(monkeypatch, 13, 50)
    scheduled_jobs.job_index_backfill()
    assert calls == ["20261208"]                        # 已換成官方就不再抓
    monkeypatch.setattr(index_backfill, "fetch", lambda ymd: [])
    s.meta.clear()
    scheduled_jobs.job_index_backfill()
    assert "index_intraday" not in s.meta               # 官方還沒公布：不動


def test_frontend_labels_official_series():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:00", 40963.46], ["09:01", 40900.0], ["13:30", 38886.28]]},
           "prev": {"TAIEX": 41000.0}, "last": {}, "official": {"TAIEX": {"n": 271}}}
    out = _run("2026-12-08", HIST, ser, open_=False)
    assert "線圖已換成證交所官方每 5 秒指數統計" in out
    ser.pop("official")
    out2 = _run("2026-12-08", HIST, ser)
    assert "收盤後會用證交所官方每 5 秒指數補齊" in out2


# ── 2026-12-08 Codex 第 2 輪 ──
def test_round2_single_point_is_drawn_and_labels_do_not_overlap():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27060.0]]}, "prev": {"TAIEX": 27000.0}, "last": {}}
    out = _run("2026-12-08", HIST, ser)
    assert "今日分時尚未累積" not in out and 'stroke-linecap="round"' in out     # 唯一一點畫成小點
    assert "取點 27060.00" in out and "取樣高" not in out.split("<div class=\"o-inset")[0]
    # 昨收與最低點幾乎同高：昨收標籤改放左邊
    ser2 = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27001.0], ["09:02", 27300.0]]},
            "prev": {"TAIEX": 27000.0}, "last": {}}
    out2 = _run("2026-12-08", HIST, ser2)
    assert re.search(r'left:4px;top:[^"]*">昨收 27000.00', out2) and re.search(r'right:4px;top:[^"]*">取樣低 27001.00', out2)


def test_round2_today_daily_does_not_use_stale_prev_close():
    hist = {"series": [{"d": "2026-12-03", "o": 26900.0, "h": 27100.0, "l": 26850.0, "c": 27000.0},
                       {"d": "2026-12-08", "o": 27050.0, "h": 27310.0, "l": 26950.0, "c": 27200.0}]}
    ser = {"date": "2026-12-08", "series": {}, "prev": {}, "last": {}}
    st = dict(_stats(_run("2026-12-08", hist, ser, open_=False)))
    assert st["收盤"] == "27200.00" and st["漲跌點"] == "—" and st["振幅"] == "—"
    # MIS 有今天的昨收：今日日線的漲跌用它
    st2 = dict(_stats(_run("2026-12-08", hist, dict(ser, prev={"TAIEX": 27100.0}), open_=False)))
    assert st2["漲跌點"] == "+100.00"
    # 非今日日線：前一根與最新一根之間有官方缺月就不算
    hist3 = {"missing_months": ["2026-11"], "series": [{"d": "2026-10-30", "o": 1, "h": 2, "l": 1, "c": 26000.0},
                                                       {"d": "2026-12-01", "o": 1, "h": 2, "l": 1, "c": 27000.0}]}
    st3 = dict(_stats(_run("2026-12-08", hist3, ser)))
    assert st3["漲跌點"] == "—"


def test_round2_out_of_session_seconds_dropped_and_prev_checked_on_kept_points():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 27060.0, "09:01:00"], ["13:30", 35000.0, "13:30:59"]]},
           "prev": {"TAIEX": 27000.0}, "last": {}}
    out = _run("2026-12-08", HIST, ser)
    assert "35000.00" not in out and "昨收 27000.00" in out


def test_round2_one_request_per_round_and_partial_ok_resets_breaker(monkeypatch):
    """站主選每 20 秒：加權＋櫃買合併成 1 個 MIS 請求；只回加權（櫃買沒成交或缺列）時，加權照記、不算失敗。"""
    calls = []

    class OK:
        status_code = 200

        def json(self):
            return {"msgArray": [{"c": "t00", "z": "27100", "y": "27000", "o": "27050", "h": "27200", "l": "27000",
                                  "t": "10:00:00", "d": realtime.now_tpe().strftime("%Y%m%d"), "n": "x"}]}

    class Sess:
        def get(self, url, params=None, **k):
            calls.append(params["ex_ch"])
            return OK()

    monkeypatch.setattr(realtime, "_get_session", lambda: Sess())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    out = realtime.fetch_indices(fallback=False)
    assert calls == ["tse_t00.tw|otc_o00.tw"]          # 一輪只打 1 次
    assert out["TAIEX"]["price"] == 27100.0 and "OTC" not in out
    assert realtime._stats["mis_consec_fail"] == 0 and not realtime._mis_breaker_open()


def test_round2_same_second_and_bad_seconds():
    s = _S()
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27100.0, "09:05:10")}})
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27999.0, "09:05:10", prev_close=None)}})
    cur = s.meta["index_intraday"]
    assert cur["series"]["TAIEX"] == [["09:05", 27100.0, "09:05:10"]]
    assert cur["last"]["TAIEX"]["price"] == 27100.0 and cur["prev"]["TAIEX"] == 27000.0
    s2 = _S()
    scheduled_jobs._append_index_series(s2, {"indices": {"TAIEX": _ix(27100.0, "09:01:99")}})
    assert "index_intraday" not in s2.meta


def test_round2_index_history_cache_shortens_after_close(monkeypatch):
    import data_fetcher
    from datetime import timezone as _tz

    class FakeDT(datetime):
        T = None

        @classmethod
        def now(cls, tz=None):
            return cls.T

    def at(y, mo, d, h, mi):
        FakeDT.T = datetime(y, mo, d, h, mi, tzinfo=_tz.utc) - data_fetcher.timedelta(hours=8)

    monkeypatch.setattr(data_fetcher, "datetime", FakeDT)
    at(2026, 12, 8, 14, 0)
    assert data_fetcher._index_hist_ttl([("2026-12-07", 1, 1, 1, 1)]) == 300
    assert data_fetcher._index_hist_ttl([("2026-12-08", 1, 1, 1, 1)]) == 1800
    at(2026, 12, 8, 10, 0)
    assert data_fetcher._index_hist_ttl([("2026-12-07", 1, 1, 1, 1)]) == 1800
    at(2026, 12, 12, 14, 0)                            # 週六
    assert data_fetcher._index_hist_ttl([("2026-12-11", 1, 1, 1, 1)]) == 1800


def test_round2_after_close_tick_refreshes_series_until_official():
    with open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8") as f:
        s = f.read()
    fn = s[s.index("function m6IntraTick(){"):s.index("function m6Draw(){")]
    assert "needSer=!(sr.date===td&&(sr.official||{}).TAIEX)" in fn and "m<810" in fn and "(m<=825?k%4:k%20)" in fn and "},15e3);}" in fn


# ── 2026-12-08 Codex 第 3 輪 ──
def test_round3_backfill_rejects_other_day_report(monkeypatch):
    import index_backfill, twse_http

    class R:
        status_code = 200

        def json(self):
            return _mi5()

    monkeypatch.setattr(twse_http, "get", lambda *a, **k: R())
    assert index_backfill.fetch("20261208") is None          # 12/07 的報表不能當 12/08
    assert len(index_backfill.fetch("20261207")) == 271
    assert index_backfill.parse(dict(_mi5(), date="20261207", title=""), "20261207")
    assert index_backfill.parse(dict(_mi5(), date="20261206"), "20261207") is None   # date 欄優先
    assert index_backfill.parse(dict(_mi5(), title=""), "20261207") is None          # 無法確認日期


def test_round3_backfill_requires_every_minute_and_checks_write():
    import index_backfill, threading
    pts = index_backfill.parse(_mi5(), "20261207")
    gap = pts[:100] + pts[121:]                                 # 首尾都在、中間缺 21 分鐘（250 筆）
    s = _S()
    assert not index_backfill.apply(s, _today(), gap, threading.Lock()) and "index_intraday" not in s.meta
    assert not index_backfill.apply(s, _today(), pts[:50] + pts[49:], threading.Lock())      # 重複分鐘

    class Fail(_S):
        def set_meta(self, k, v):
            return False

    assert not index_backfill.apply(Fail(), _today(), pts, threading.Lock())


def test_round3_official_series_not_rewritten_and_off_session_ignored():
    import index_backfill, threading
    s = _S()
    today = _today()
    assert index_backfill.apply(s, today, index_backfill.parse(_mi5(), "20261207"), threading.Lock())
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(38900.0, "13:30:00")}})
    cur = s.meta["index_intraday"]
    assert cur["series"]["TAIEX"][-1] == ["13:30", 38886.28, "13:30:00"]       # 官方尾點不被 MIS 改寫
    assert cur["last"]["TAIEX"]["price"] == 38900.0                           # 今日收盤值仍可更新
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(39999.0, "13:30:05")}})
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(39998.0, "08:59:59")}})
    cur = s.meta["index_intraday"]
    assert cur["last"]["TAIEX"]["price"] == 38900.0                           # 盤外時間不記


def test_round3_index_success_does_not_reset_shared_failures(monkeypatch):
    class OK:
        status_code = 200

        def json(self):
            return {"msgArray": [{"c": "t00", "z": "27100", "y": "27000", "o": "27050", "h": "27200", "l": "27000",
                                  "t": "10:00:00", "d": realtime.now_tpe().strftime("%Y%m%d"), "n": "x"}]}

    monkeypatch.setattr(realtime, "_get_session", lambda: type("S", (), {"get": lambda self, *a, **k: OK()})())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 1)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    realtime.fetch_indices(fallback=False)
    assert realtime._stats["mis_consec_fail"] == 1             # 個股批次的失敗不被指數成功蓋掉


def test_round3_frontend_prev_and_last_checks():
    hist = {"series": [{"d": "2026-12-04", "o": 1, "h": 2, "l": 1, "c": 26800.0},
                       {"d": "2026-12-08", "o": 27050.0, "h": 27310.0, "l": 26950.0, "c": 27200.0}]}
    # 今日日線有了、沒有分時點：MIS 昨收 310.92 與今日收盤差太多 → 不用
    st = dict(_stats(_run("2026-12-08", hist, {"date": "2026-12-08", "series": {}, "prev": {"TAIEX": 310.92}, "last": {}}, open_=False)))
    assert st["漲跌點"] == "—"
    # 連假：前一交易日由後端給（12/04 週五，12/07 週一休市）→ 12/04 收盤可當昨收
    ser = {"date": "2026-12-08", "series": {}, "prev": {}, "prev_td": "2026-12-04",
           "last": {"TAIEX": {"price": 27250.0, "open": 27050.0, "high": 27300.0, "low": 26950.0, "time": "11:00:12", "date": "2026-12-08"}}}
    old = {"series": [{"d": "2026-12-03", "o": 1, "h": 2, "l": 1, "c": 26700.0}, {"d": "2026-12-04", "o": 1, "h": 2, "l": 1, "c": 27000.0}]}
    assert dict(_stats(_run("2026-12-08", old, ser)))["漲跌點"] == "+250.00"
    # 盤外成交時間的 MIS 最新值不當今日收盤
    ser2 = dict(ser, last={"TAIEX": dict(ser["last"]["TAIEX"], time="13:30:59")})
    out = _run("2026-12-08", old, ser2, open_=False)
    assert "今日證交所盤中快照" not in out


def test_round3_close_hi_lo_merge_and_official_aria():
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["09:01", 28000.0], ["09:02", 28001.0]]},
           "prev": {"TAIEX": 27000.0}, "last": {}, "official": {"TAIEX": {"n": 271}}}
    out = _run("2026-12-08", HIST, ser, open_=False)
    assert "取樣高 28001.00／取樣低 28000.00" in out and "證交所官方每 5 秒指數統計，每分鐘一點" in out


# ── 2026-12-08 Claude 子代理審查 ──
def test_db_read_error_does_not_wipe_series():
    import index_backfill, threading
    s = _S()
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27100.0, "09:05:00")}})
    before = json.dumps(s.meta)
    s.read_meta = lambda k: ("error", None)
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(27200.0, "09:06:00")}})
    assert not index_backfill.apply(s, _today(), index_backfill.parse(_mi5(), "20261207"), threading.Lock())
    assert json.dumps(s.meta) == before


def test_frontend_poll_cache_and_gap_threshold():
    with open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8") as f:
        s = f.read()
    fn = s[s.index("function m6IntraTick(){"):s.index("function m6Draw(){")]
    assert "series?symbol=TAIEX',50e3" not in fn and fn.count("series?symbol=TAIEX',15e3") == 2
    ser = {"date": "2026-12-08", "series": {"TAIEX": [["10:00", 27060.0], ["10:01", 27070.0], ["10:04", 27100.0], ["10:05", 27110.0]]},
           "prev": {"TAIEX": 27000.0}, "last": {}}
    d = re.search(r'<path d="(M[^"]+)" fill="none"', _run("2026-12-08", HIST, ser)).group(1)
    assert d.count("M") == 2                           # 10:01→10:04 缺 2 分鐘：斷開


# ── 2026-12-08 Codex 第 4 輪 ──
def test_round4_sporadic_index_failures_do_not_trip_shared_breaker(monkeypatch):
    state = {"ok": False}

    class OK:
        status_code = 200

        def json(self):
            return {"msgArray": [{"c": "t00", "z": "27100", "y": "27000", "o": "27050", "h": "27200", "l": "27000",
                                  "t": "10:00:00", "d": realtime.now_tpe().strftime("%Y%m%d"), "n": "x"}]}

    class Bad:
        status_code = 429

        def json(self):
            raise ValueError

    monkeypatch.setattr(realtime, "_get_session", lambda: type("S", (), {"get": lambda self, *a, **k: OK() if state["ok"] else Bad()})())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "idx_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setitem(realtime._stats, "mis_trips", 0)
    for i in range(6):                                   # 失敗、成功交替：不累積到共用斷路
        state["ok"] = bool(i % 2)
        realtime.fetch_indices(fallback=False)
    assert realtime._stats["mis_consec_fail"] == 0 and not realtime._mis_breaker_open()
    state["ok"] = False
    for _ in range(3):                                   # 連續失敗：第 2 輪起計入，第 3 輪跳斷路
        realtime.fetch_indices(fallback=False)
    assert realtime._mis_breaker_open()
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)


def test_round4_prev_trading_day_skips_typhoon(monkeypatch):
    import data_fetcher
    from datetime import datetime as _dt
    monkeypatch.setattr(data_fetcher, "_closure_reason", lambda d: "typhoon" if d.strftime("%Y-%m-%d") == "2026-12-07" else None)
    assert data_fetcher.prev_trading_day(_dt(2026, 12, 8, 10, 0)) == "2026-12-04"


def test_round4_tick_holiday_check_only_for_today():
    with open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8") as f:
        s = f.read()
    fn = s[s.index("function m6IntraTick(){"):s.index("function m6Draw(){")]
    assert "s0.date===x7Today()&&s0.trading_day===false&&k%20" in fn
    assert fn.index("s0.trading_day===false") < fn.index("if(_mktOpenNow())")
    # 第 5 輪：盤後區段也認「今天休市」，不補讀
    assert fn.index("sr.date===td&&sr.trading_day===false") > fn.index("m<810||m>960")


def test_round4_no_rewrite_when_official_and_nothing_new():
    import index_backfill, threading
    s = _S()
    today = _today()
    assert index_backfill.apply(s, today, index_backfill.parse(_mi5(), "20261207"), threading.Lock())
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(38900.0, "13:30:00")}})
    writes = []
    s.set_meta = lambda k, v: writes.append(k)
    scheduled_jobs._append_index_series(s, {"indices": {"TAIEX": _ix(38900.0, "13:30:00")}})   # 同一筆再來一次
    assert writes == []


# ── 2026-12-08 Codex 第 5 輪 ──
def test_round5_empty_200_breaks_index_failure_streak(monkeypatch):
    state = {"ok": False}

    class Empty:
        status_code = 200

        def json(self):
            return {"msgArray": []}                      # 有回應但尚無成交

    class Bad:
        status_code = 429

        def json(self):
            raise ValueError

    monkeypatch.setattr(realtime, "_get_session", lambda: type("S", (), {"get": lambda self, *a, **k: Empty() if state["ok"] else Bad()})())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime.time, "sleep", lambda s: None)
    monkeypatch.setitem(realtime._stats, "mis_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "idx_consec_fail", 0)
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)
    monkeypatch.setitem(realtime._stats, "mis_trips", 0)
    for i in range(8):                                   # 失敗輪、空回應輪交替：不累積
        state["ok"] = bool(i % 2)
        assert realtime.fetch_indices(fallback=False) == {}
    assert realtime._stats["idx_consec_fail"] == 0
    assert realtime._stats["mis_consec_fail"] == 0 and not realtime._mis_breaker_open()
    monkeypatch.setitem(realtime._stats, "mis_breaker_until", None)


def test_index_30s_frontend_polls_and_overview_cache():
    """2026-12-16 站主核准指數每 30 秒取點：市場總覽盤中每 15 秒讀（12/27 舊的隱藏行情列已移除）、/api/intraday/overview 共用快取 10 秒（只讀 DB，不打 MIS）。"""
    import protect
    with open(os.path.join(ROOT, "templates", "dashboard", "34-radar-market.js"), encoding="utf-8") as f:
        s = f.read()
    tick = s[s.index("function m6IntraTick(){"):s.index("function m6Draw(){")]
    assert "x6Get('/api/intraday/series?symbol=TAIEX',15e3)" in tick and "},15e3);}" in tick
    assert protect._ttl("/api/intraday/overview") == 10
    assert protect._ttl("/api/intraday/series") == 10
