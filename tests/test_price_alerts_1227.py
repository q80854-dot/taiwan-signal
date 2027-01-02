"""2026-12-27 到價提醒最即時化：提醒清單、每輪檢查、當日高低補判斷、收盤補查、延遲彙總、隱私。
全部用假報價與假時鐘，從排程入口（job_hot_quotes 用的 hot_refresh＋check_member_alerts）往下跑，不連外。"""
import datetime as dt
import json
import logging
import time as real_time
import types

import pytest

import members
import price_alerts as pa
import realtime as rt

DAY = "2026-12-28"


class World:
    """假市場：px 是現在的行情；MIS、鉅亨各自可以關掉。"""

    def __init__(self):
        self.t = 0.0
        self.q = {}
        self.mis = self.cn = True
        self.calls = []

    def at(self, hms, day=DAY):
        h, m, s = (int(x) for x in hms.split(":"))
        self.t = rt.TZ.localize(dt.datetime.fromisoformat(day).replace(hour=h, minute=m, second=s)).timestamp()

    def put(self, code, price, high=None, low=None, vol=100, t=None, day=None, **kw):
        now = dt.datetime.fromtimestamp(self.t, rt.TZ)
        self.q[code] = {"code": code, "price": price, "open": 98.0, "high": high or max(price, 98.0), "low": low or min(price, 98.0),
                        "prev_close": 98.0, "prev_raw": 98.0, "volume_lots": vol, "time": t or now.strftime("%H:%M:%S"),
                        "date": day or now.strftime("%Y-%m-%d"), "limit_up": 107.5, "limit_down": 88.2, "market": "TSE", **kw}

    def fetch(self, src, codes):
        self.calls.append((src, sorted(codes)))
        return {c: dict(self.q[c]) for c in codes if c in self.q}


@pytest.fixture
def w(monkeypatch):
    x = World()
    x.at("10:00:00")
    shim = types.ModuleType("time")
    shim.__dict__.update({k: v for k, v in vars(real_time).items() if not k.startswith("__")})
    shim.time, shim.sleep = (lambda: x.t), (lambda s: None)
    monkeypatch.setattr(rt, "time", shim)
    monkeypatch.setattr(rt, "now_tpe", lambda: dt.datetime.fromtimestamp(x.t, rt.TZ))
    monkeypatch.setattr(rt, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(rt, "_mis_paused", lambda: not x.mis)
    monkeypatch.setattr(rt, "fetch_mis", lambda pairs, **k: x.fetch("mis", [c for c, _m in pairs]) if x.mis else {})
    import cnyes_quotes
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: x.cn)
    monkeypatch.setattr(cnyes_quotes, "fetch", lambda want, *a, **k: x.fetch("cnyes", list(want)))
    monkeypatch.setattr(rt, "_off_cache", {"day": DAY, "map": {str(c): 98.0 for c in range(1000, 9999)}, "at": 0})
    monkeypatch.setattr(rt, "_exdiv_today", {"day": DAY, "codes": set(), "at": 0.0})
    monkeypatch.setattr(rt, "_cn_fut", None)
    pool = dict(rt._hot_pool)
    rt._hot_pool.update(pairs=[], at=None, day=None)
    for d in (rt._hot_rows, rt._hot_brows, rt._hot_arows, rt._hot_bset):
        d.clear()
    monkeypatch.setitem(rt._bk_health["cnyes"], "demoted_until", 0.0)
    pa.reset()
    members.ensure_tables()
    with members._store()._conn() as c:
        for tb in ("member_alerts", "member_notes", "alert_latency"):
            c.execute(f"DELETE FROM {tb}")
    yield x
    rt._hot_pool.update(pool)
    for d in (rt._hot_rows, rt._hot_brows, rt._hot_arows):
        d.clear()
    pa.reset()
    with members._store()._conn() as c:
        c.execute("DELETE FROM member_alerts")


def tick(w, hms=None):
    """排程的一輪：抓熱報價 → 提醒清單 → 檢查。回這一輪發出的則數。"""
    if hms:
        w.at(hms)
    sent = []
    rt.hot_refresh([], pa.choose, lambda: sent.append(members.check_member_alerts(network=False)))
    return sum(sent)


def note(sub="u1"):
    n = members.notes_of(sub)[0]
    return n["title"], n["body"]


def test_alert_code_outside_public_list_is_checked_every_round(w):
    """冷門股：不在公開清單，也每 30 秒看一次，不等 5 分鐘快照。"""
    members.set_alert("u1", "9001", "冷門", "TSE", 100, None)
    w.put("9001", 98.5)
    assert tick(w, "10:00:15") == 0
    w.at("10:00:40"); w.put("9001", 100.0)
    assert tick(w, "10:00:45") == 1
    title, body = note()
    assert title == "冷門（9001）已觸及你設的價位" and "你設的上漲提醒價 100 元" in body and "10:00:40" in body
    assert tick(w, "10:01:15") == 0                      # 同方向一天一次


def test_touched_between_samples_and_back(w):
    members.set_alert("u1", "9001", "甲", "TSE", 100, 95)
    w.at("10:00:31"); w.put("9001", 98.0, high=98.5)
    assert tick(w, "10:00:45") == 0
    w.at("10:01:05"); w.put("9001", 99.0, high=101.0, vol=150)
    assert tick(w, "10:01:15") == 1
    title, body = note()
    assert title == "甲（9001）盤中曾觸及你設的價位" and "10:00:31 到 10:01:05 之間" in body and "不是目前的價位" in body
    assert "99" not in body and "101" not in body       # 不寫現價、不寫最高價
    w.at("10:01:40"); w.put("9001", 96.0, high=101.0, low=94.5, vol=200)
    assert tick(w, "10:01:45") == 1                      # 另一個方向各自判斷
    assert "盤中曾觸及" in note()[0] and "下跌提醒價" in note()[1] and "曾跌到" in note()[1]


def test_high_reached_before_setting_does_not_count(w):
    w.put("9001", 98.0, high=103.0)
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    for hms, v in (("10:00:45", 120), ("10:01:15", 140), ("10:01:45", 160)):
        w.at(hms); w.put("9001", 98.2, high=103.0, vol=v)
        assert tick(w) == 0
    assert pa.status()["unsure"] == 0
    w.at("10:02:15"); w.put("9001", 98.2, high=103.5, vol=170)      # 設定之後又創新高：這次才算
    assert tick(w) == 1


def test_delayed_backup_baseline_must_be_after_setting(w):
    """鉅亨可能落後幾分鐘：設定後 30 秒看到的，可能還是設定之前的行情，不能拿來當基準。"""
    w.mis = False
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.put("9001", 98.0, high=98.5, t="09:58:00"); assert tick(w, "10:00:45") == 0
    w.put("9001", 98.0, high=101.0, vol=130, t="09:59:30"); assert tick(w, "10:01:15") == 0      # 其實是設定前碰到的
    w.put("9001", 98.0, high=101.0, vol=140, t="10:01:00"); assert tick(w, "10:01:45") == 0
    w.put("9001", 98.0, high=101.5, vol=150, t="10:02:00"); assert tick(w, "10:02:15") == 1


def test_high_without_new_volume_is_not_trusted(w):
    """高低變動但沒有新成交（例如高價欄帶到試撮）：不發、記一件。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.put("9001", 98.0); w.at("10:00:45"); w.put("9001", 98.0); assert tick(w) == 0
    w.at("10:01:15"); w.put("9001", 98.0, high=101.0); assert tick(w) == 0
    w.at("10:01:45"); w.put("9001", 98.0, high=101.0, vol=200); assert tick(w) == 0      # 之後有量也不能回頭認定
    assert pa.status()["unsure"] == 1 and "沒發 1 件" in pa.status_text()


def test_sources_are_never_mixed(w):
    """MIS 看到的高點 98.5、鉅亨的高點 101：換來源只重建基準，不當成創新高。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.at("10:00:45"); w.put("9001", 98.0, high=98.5); assert tick(w) == 0
    w.mis = False
    w.at("10:01:15"); w.put("9001", 98.0, high=101.0, vol=150); assert tick(w) == 0
    w.at("10:01:45"); w.put("9001", 98.0, high=101.0, vol=160); assert tick(w) == 0
    w.mis = True                                          # MIS 回來，和它自己上次看到的比：補判斷中間曾到
    w.at("10:02:15"); w.put("9001", 98.0, high=101.0, vol=170); assert tick(w) == 1


def test_new_day_starts_a_new_baseline(w):
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.at("10:00:45"); w.put("9001", 98.0, high=98.5); assert tick(w) == 0
    rt._off_cache["day"] = "2026-12-29"
    w.at("09:00:15", "2026-12-29"); w.put("9001", 98.0, high=101.0, vol=300)
    assert tick(w) == 0 and pa.status()["unsure"] == 1    # 今天第一次看到就到過、又退回：無法確認，只記件數
    w.at("09:00:45", "2026-12-29"); w.put("9001", 98.0, high=102.0, vol=320)
    assert tick(w) == 1


def test_already_beyond_when_set_is_said_plainly(w):
    w.at("09:50:00"); w.put("9001", 101.0)
    w.at("10:00:00"); members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    assert tick(w, "10:00:15") == 1
    title, body = note()
    assert title == "甲（9001）設定時已觸及你設的價位" and "設定提醒之前" in body and "09:50:00" in body and "101" not in body
    assert pa.latency(members._store(), DAY)["n"] == 0    # 不列入延遲統計


def test_saving_same_price_again_does_not_notify_twice(w):
    members.set_alert("u1", "9001", "甲", "TSE", 100, 95)
    w.at("10:00:45"); w.put("9001", 100.5); assert tick(w) == 1
    w.at("10:01:00"); members.set_alert("u1", "9001", "甲", "TSE", 100, 95)
    w.at("10:01:15"); w.put("9001", 100.6, vol=130); assert tick(w) == 0
    w.at("10:01:20"); members.set_alert("u1", "9001", "甲", "TSE", 100.5, 95)      # 只改目標價：重新判斷
    w.at("10:01:45"); w.put("9001", 100.6, vol=140); assert tick(w) == 1
    assert "_set" not in json.dumps(members.alerts_of("u1"))


def test_edit_during_check_never_uses_old_threshold(w, monkeypatch):
    """檢查讀完設定、還沒寫通知時會員改了價：舊門檻不可以發。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    real = members._alert_prices

    def prices(*a, **k):
        w.at("10:00:50")
        members.set_alert("u1", "9001", "甲", "TSE", 105, None)
        monkeypatch.setattr(members, "_alert_prices", real)
        return {"9001": (101.0, "mis", "10:00:45", 0)}
    monkeypatch.setattr(members, "_alert_prices", prices)
    assert members.check_member_alerts(network=False) == 0 and members.unread_count("u1") == 0


@pytest.mark.parametrize("hms,t,day", [("10:00:15", "08:59:50", DAY), ("10:00:15", "13:26:00", DAY), ("10:00:15", "10:00:10", "2026-12-24"),
                                       ("10:00:15", "10:05:00", DAY)])
def test_trial_old_or_future_prices_never_fire(w, hms, t, day):
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.put("9001", 101.0, t=t, day=day)
    assert tick(w, hms) == 0


def test_before_open_and_closing_auction_do_nothing(w):
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    members.check_member_alerts(network=False)
    for hms in ("08:59:45", "13:24:45", "13:27:15", "13:30:15", "13:36:15"):
        w.at(hms); w.put("9001", 101.0, t="13:26:00")
        assert tick(w) == 0
    assert w.calls == []


def test_closing_price_is_checked_within_a_minute_then_stops(w):
    """收盤撮合才到價：13:30:45 那一輪就抓提醒清單；取到收盤成交後不再問。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    members.check_member_alerts(network=False)
    rt._hot_pool.update(pairs=[("2330", "TSE")], at=w.t, day=DAY)
    w.at("13:30:45"); w.put("9001", 100.0, t="13:30:00")
    assert tick(w) == 1 and w.calls == [("mis", ["9001"])]           # 只問提醒清單，不問公開清單
    assert "已觸及你設的價位" in note()[0] and "13:30:00" in note()[1]
    members.set_alert("u1", "9002", "乙", "TSE", 100, None)
    w.at("13:31:15"); w.put("9002", 99.0, t="13:30:00"); tick(w)
    n = len(w.calls)
    assert tick(w, "13:31:45") == 0 and len(w.calls) == n


def test_locked_limit_price_still_fires(w):
    """鎖漲停後很久沒有新成交：最後一筆就是現在的價，照樣判斷；沒有鎖住的活躍股停在舊時間則不收。"""
    members.set_alert("u1", "9001", "甲", "TSE", 105, None)
    members.set_alert("u1", "9002", "乙", "TSE", 105, None)
    w.at("11:00:15")
    w.put("9001", 107.5, vol=5000, t="10:20:00"); w.put("9002", 106.0, vol=5000, t="10:20:00")
    assert tick(w) == 1 and "9001" in note()[0]


def test_cold_stock_old_trade_is_dated(w):
    w.at("09:30:00"); members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.put("9001", 100.0, vol=3, t="09:41:07")
    assert tick(w, "10:15:15") == 1 and "成交在 09:41:07" in note()[1]


def test_ex_dividend_day_stop_note_says_so(w):
    rt._exdiv_today["codes"] = {"9001"}
    members.set_alert("u1", "9001", "甲", "TSE", None, 95)
    w.put("9001", 94.0)
    assert tick(w, "10:00:15") == 1 and "除權息日，參考價已調低" in note()[1]


def test_all_sources_down_then_recover(w):
    """全部來源中斷：不發。恢復後用同一來源的當日高低補判斷中斷期間曾到。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.at("10:00:45"); w.put("9001", 98.0); assert tick(w) == 0
    w.mis = w.cn = False
    for hms in ("10:01:15", "10:10:15", "10:20:15"):
        assert tick(w, hms) == 0
    s = pa.status()
    assert s["behind_max"] == 1170 and s["over120"] == 1 and s["last_check"] == 0
    w.mis = True
    w.at("10:20:45"); w.put("9001", 98.0, high=100.5, vol=400)
    assert tick(w) == 1 and "10:00:45 到 10:20:45 之間" in note()[1]


def test_alert_round_continues_with_backup_while_snapshot_uses_mis(w, monkeypatch):
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    rt._hot_pool.update(pairs=[("2330", "TSE")], at=w.t, day=DAY)
    monkeypatch.setattr(rt, "_snap_mis_busy", lambda: True)
    w.at("10:00:15"); w.put("9001", 100.0)
    assert tick(w) == 1 and w.calls == [("cnyes", ["9001"])]


def test_list_is_capped_near_first_with_rotation(w):
    rows = [(str(2000 + i), "TSE", "up", 100.0) for i in range(120)]
    pa.publish(rows + rows)                                # 兩位會員設同一檔：只問一次
    for i in range(120):
        pa.observe(str(2000 + i), "mis", {"price": 99.9 - i * 0.1, "time": "10:00:00"}, 36000.0, DAY)
    seen, first = set(), None
    for _ in range(9):
        got = [c for c, _m in pa.choose()]
        assert len(got) == len(set(got)) == rt.HOT_ALERT_MAX
        assert {str(2000 + i) for i in range(40)} <= set(got)          # 八成固定給最近的
        seen |= set(got)
        w.t += 30
    assert len(seen) == 120                                 # 兩成輪流：9 輪內每一檔都看過
    assert not set(c for c, _m in pa.choose({"2000"})) & {"2000"}


def test_codes_are_not_visible_anywhere(w, caplog):
    """提醒代號不出現在任何給畫面的函式、站主狀態、日誌；公開清單與它的發布不受提醒清單影響。"""
    rt._hot_pool.update(pairs=[("2330", "TSE")], at=w.t, day=DAY)
    members.set_alert("u1", "9001", "秘密股", "TSE", 100, None)
    w.at("10:00:15"); w.put("9001", 99.0); w.put("2330", 99.0)
    with caplog.at_level(logging.DEBUG):
        r = {}
        rt_r = rt.hot_refresh([], pa.choose, lambda: members.check_member_alerts(network=False))
        r.update(rt_r)
    assert r["alert"] == r["alert_ok"] == 1 and "lag50" in r
    assert rt.hot_get() .keys() == {"2330"}
    assert rt.hot_request(["9001"]) == {} and rt.hot_request(["9001"], owner=True) == {}
    out = json.dumps([r, rt.hot_status(), pa.status(), pa.status_text()], ensure_ascii=False) + caplog.text
    assert "9001" not in out and "秘密股" not in out and "u1" not in out
    assert w.calls[0] == ("mis", ["2330"])                  # 公開清單先抓，而且沒有混進提醒代號


def test_requests_per_round_are_bounded(w):
    """每輪最多多 1 個請求；公開清單已抓到的提醒代號不重問。"""
    rt._hot_pool.update(pairs=[("2330", "TSE")], at=w.t, day=DAY)
    w.at("10:00:15"); w.put("2330", 99.0)
    pa.publish([("2330", "TSE", "up", 100.0)])
    rt.hot_refresh([], pa.choose, None)
    assert w.calls == [("mis", ["2330"])]
    w.calls.clear()
    for i in range(120):
        w.put(str(3000 + i), 99.0)
    pa.publish([(str(3000 + i), "TSE", "up", 100.0) for i in range(120)])
    rt.hot_refresh([], pa.choose, None)
    assert [(s, len(c)) for s, c in w.calls] == [("mis", 1), ("mis", 50)]
    w.calls.clear(); w.mis = False
    rt.hot_refresh([], pa.choose, None)
    assert [(s, len(c)) for s, c in w.calls] == [("cnyes", 1), ("cnyes", 50)]


def test_latency_is_stored_as_totals_only(w):
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    members.set_alert("u2", "9001", "甲", "TSE", 100, None)
    w.at("10:00:20"); w.put("9001", 100.0); assert tick(w, "10:00:45") == 2
    with members._store()._conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM alert_latency").fetchall()]
    assert set(rows[0]) == {"day", "how", "seg", "sec", "n"} and {r["n"] for r in rows} == {2}
    assert {r["seg"]: r["sec"] for r in rows} == {"recv": 25, "judge": 0, "write": 0, "total": 25}
    assert pa.latency(members._store(), DAY) == {"n": 2, "p50": 25, "p95": 25, "max": 25}
    assert pa.latency(members._store(), "2026-01-01")["p50"] is None


def test_hooks_for_push(w, monkeypatch):
    log = []
    monkeypatch.setitem(pa.HOOKS, "want", lambda sub: sub != "off")
    monkeypatch.setitem(pa.HOOKS, "in_tx", lambda conn, sub, nid, day: log.append((sub, day, len(nid))))
    monkeypatch.setitem(pa.HOOKS, "after", lambda subs: log.append(subs) or 1 / 0)
    for s in ("u1", "off"):
        members.set_alert(s, "9001", "甲", "TSE", 100, None)
    w.put("9001", 100.0)
    assert tick(w, "10:00:15") == 1                         # after 失敗不影響站內通知
    assert log == [("u1", DAY, 16), ["u1"]] and members.unread_count("off") == 0


def test_owner_sees_behind_seconds(w):
    import ops_center
    assert pa.status_text().startswith("目前沒有待檢查的提醒")
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.at("10:00:15"); w.put("9001", 99.0); tick(w)
    w.at("10:00:40")
    c = ops_center._card("data", "x", "y")
    ops_center.card_data(c, {})
    txt = dict(c["facts"])["到價檢查"]
    assert "落後中位數 25 秒" in txt and "25 秒前檢查" in txt
    w.at("15:00:00")
    assert pa.status_text().startswith("非交易時段")


def test_job_checks_every_round_and_after_close(w, monkeypatch):
    import scheduled_jobs as sj
    seen = []
    monkeypatch.setattr(sj, "_hot_holiday", lambda: False)
    monkeypatch.setattr(sj, "_hot_seed_pool", lambda: None)
    monkeypatch.setattr(sj, "_hot_base_pairs", lambda: [])
    monkeypatch.setattr(sj, "_hot_alerts_kick", lambda: seen.append(rt.now_tpe().strftime("%H:%M:%S")))
    for hms in ("10:00:15", "10:00:45", "10:01:15", "13:27:15", "13:30:45", "13:36:15"):
        w.at(hms); sj.job_hot_quotes()
    assert seen == ["10:00:15", "10:00:45", "10:01:15", "13:30:45"]


def test_newer_snapshot_price_wins_over_older_hot_quote(w):
    """熱報價還沒到價、快照的成交比較新而且已到價：以新的為準；反過來，舊的快照不可蓋掉新的熱報價。"""
    def snap(price, t):
        return {"at": w.t, "started_at": w.t, "quotes_cnyes": {"9001": [price, 0, 200, t, DAY]}}
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    w.at("10:00:45"); w.put("9001", 98.0); assert tick(w) == 0
    assert members.check_member_alerts(snap=snap(101.0, "09:59:00"), network=False) == 0
    w.at("10:00:55")
    assert members.check_member_alerts(snap=snap(101.0, "10:00:50"), network=False) == 1


def test_yesterday_high_never_fires_before_todays_first_quote(w):
    """昨天碰到門檻但通知寫入失敗：今天還沒有任何報價時，不可拿昨天的高低補發。"""
    members.set_alert("u1", "9001", "甲", "TSE", 100, None)
    pa.publish([("9001", "TSE", "up", 100.0)])
    for hms, h, v in (("10:00:45", 98.5, 100), ("10:01:15", 101.0, 150)):
        w.at(hms); w.put("9001", 98.0, high=h, vol=v)
        pa.observe("9001", "mis", w.q["9001"], pa.now_sec(), DAY)
    assert pa.touched("9001", "up", 100.0, None)            # 昨天確實有這筆紀錄
    w.q.clear(); w.at("09:00:15", "2026-12-29")
    assert tick(w) == 0


def test_snapshot_refill_is_capped_and_skips_already_notified(w):
    """快照缺價時的補抓：每輪最多 50 檔，今天已通知的不再問。"""
    for i in range(70):
        members.set_alert(f"u{i}", str(4000 + i), "乙", "TSE", 100, None)
    w.at("10:05:00"); w.put("4000", 101.0)
    members.check_member_alerts(snap={}, network=True)
    assert [len(c) for _s, c in w.calls] == [rt.HOT_ALERT_MAX]
    w.at("10:05:05")
    while not members.notes_of("u0"):
        members.check_member_alerts(snap={}, network=True); w.t += 30
    w.calls.clear()
    members.check_member_alerts(snap={}, network=True)
    assert "4000" not in w.calls[0][1]
