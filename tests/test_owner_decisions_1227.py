"""2026-12-27 站主決定（第十六批）：B1 缺兩項不給總分、B3 到價通知不寫現價、B5 會員報告只留台股官方數字、
B6 全球波動只通知站主、B7 會員端改講市場風險、C2 移除研究抓取程式、C3 站主登入 7 天、D1 盤前彙整、D2 付費頻道、D5 掃描候選清理。"""
import json
import os
import re
import subprocess
import time
from datetime import datetime

import pytest

import members
import market_alerts as ma
import reports
import scheduled_jobs as sj
import telegram_bot as tb
from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ───────── B1 ─────────
def _score(tech, inst, fund):
    """用 node 跑真正的 v5Score（輸入換成假資料）。"""
    src = dashboard_part("35b-research-v5-data")
    fn = src[src.index("function v5Score(){"):src.index("/* 2026-12-24 P0-2")]
    js = f"""const _v5={{d:{{indicator_reading:{{items:{json.dumps(tech)}}},fundamental_profile:{json.dumps({'score': fund})}}}}};
    const v5Inst=()=>({json.dumps(inst)});{fn}
    console.log(JSON.stringify(v5Score()));"""
    return json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)


NO_INST = {"sum20L": {}, "sum5": {}, "streak": {}}
INST = {"sum20L": {"total": 100}, "sum5": {"total": 10}, "streak": {"trust": 3, "foreign": 3}}
UP = [{"tone": "up"}] * 9 + [{"tone": "down"}]


def test_b1_two_missing_gives_no_total():
    r = _score(UP, NO_INST, None)
    assert r["tech"] == 90 and r["tot"] is None and r["lab"] == "資料不足"


def test_b1_one_missing_keeps_old_formula():
    r = _score(UP, NO_INST, 50)
    assert r["tot"] == round((90 * .4 + 50 * .3) / .7)
    r = _score(UP, INST, 50)
    assert r["tot"] == round(90 * .4 + r["chip"] * .3 + 50 * .3)


# ───────── B5 ─────────
def _rep():
    it = lambda label, value, raw, src, chg=None: {"label": label, "value": value, "chg": f"{chg:+.2f}%" if chg is not None else "",
                                                   "raw": raw, "raw_chg": chg, "source": src}
    return {"kind": "postmarket", "date": "2026-12-25", "narrative": "【國際股市】標普 500 上漲，WTI 71", "narrative_source": "ai",
            "model": "gemini", "missing": ["布蘭特原油"], "tw_trading_day": True, "tw_data_date": "2026-12-25",
            "facts": {"kind": "postmarket", "tw_data_date": "2026-12-25", "news": [], "news_source_ok": True, "sections": [
                {"id": "us", "title": "美股四大指數", "items": [it("標普 500", "5,800", 5800, "yfinance", 1.9)]},
                {"id": "commodities", "title": "原油與商品", "items": [it("WTI 原油", "71 美元", 71, "yfinance", 2.0)]},
                {"id": "rates_fx", "title": "利率與匯率", "items": [it("VIX 波動率", "30", 30, "yfinance", 5.0)]},
                {"id": "taiwan", "title": "台股盤後", "items": [
                    it("加權指數", "28,000.00", 28000, "twse", 0.8), it("櫃買指數", "260.00", 260, "yfinance", 0.3),
                    it("外資買賣超", "+120 億", 120, "twse_bfi82u"), it("市場情緒分數", "65（偏多）", 65, "derived"),
                    it("上漲／下跌家數", "600 / 300", None, "snapshot")]}]}}


def test_b5_member_report_has_no_foreign_market_or_research_source():
    rep = _rep()
    before = json.dumps(rep, ensure_ascii=False)
    m = reports.member_view(rep)
    txt = json.dumps(m, ensure_ascii=False)
    for bad in ("標普", "WTI", "VIX", "yfinance", "Yahoo", "美股", "國際", "gemini", "櫃買指數\", \"value", "600 / 300"):
        assert bad not in txt, bad
    assert m["narrative_source"] == "rule" and m["model"] is None and m["missing"] == ["櫃買指數"]
    assert "加權指數 28,000.00（+0.80%）" in m["narrative"] and "外資買超 120 億" in m["narrative"]
    assert [s["id"] for s in m["facts"]["sections"]] == ["taiwan"]
    assert json.dumps(rep, ensure_ascii=False) == before                 # 存檔不動


def test_b5_member_report_does_not_judge_without_data():
    rep = _rep()
    rep["facts"]["sections"][-1]["items"] = []
    m = reports.member_view(rep)
    assert "不判斷整體基調" in m["narrative"] and "美股" not in m["narrative"]
    rep["facts"]["tw_closed"] = True
    assert "國際市場" not in reports.member_view(rep)["narrative"]


def test_b5_route_strips_only_for_non_owner(monkeypatch):
    import app as A
    import research_access
    monkeypatch.setattr(members, "enabled", lambda: True)
    monkeypatch.setattr(members, "current_member", lambda: {"sub": "g-b5", "email": "mem@x.tw"})
    monkeypatch.setattr(reports, "get_report", lambda kind, date=None, store=None: _rep())
    c = A.app.test_client()
    monkeypatch.setattr(research_access, "allowed", lambda: False)
    j = c.get("/api/report/postmarket").get_json()
    assert j["report"]["member_view"] is True and "標普" not in json.dumps(j, ensure_ascii=False)
    monkeypatch.setattr(research_access, "allowed", lambda: True)
    assert "標普" in json.dumps(c.get("/api/report/postmarket").get_json(), ensure_ascii=False)


# ───────── B6 ─────────
def _s(prev, last, day="2026-12-28"):
    return [("2026-12-25", 0, 0, 0, prev), (day, 0, 0, 0, last)]


def test_b6_member_twii_notice_uses_official_close():
    a = ma.member_twii_notice(_s(28000, 27000), today="2026-12-28")
    assert "收盤下跌 3.6%" in a["title"] and "證交所官方日線" in a["body"] and "Yahoo" not in a["body"] and a["level"] == 1
    assert ma.member_twii_notice(_s(28000, 26500), today="2026-12-28")["level"] == 2
    assert ma.member_twii_notice(_s(28000, 27500), today="2026-12-28") is None        # 不到 3%
    assert ma.member_twii_notice(_s(28000, 27000), today="2026-12-29") is None        # 不是今天的資料
    assert ma.member_twii_notice(_s(28000, 14000), today="2026-12-28") is None        # 超出漲跌幅上限＝資料有問題
    assert ma.member_twii_notice([], today="2026-12-28") is None


def test_b6_run_member_twii_once_per_day(monkeypatch):
    import data_fetcher
    from state_store import store

    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 28, 14, 0, tzinfo=tz)
    monkeypatch.setattr(ma, "datetime", _D)
    meta, ev = {}, []
    monkeypatch.setattr(store, "read_meta", lambda k: ("ok", meta[k]) if k in meta else ("missing", None))
    monkeypatch.setattr(store, "set_meta", lambda k, v: meta.__setitem__(k, v) or True)
    monkeypatch.setattr(store, "add_event", lambda kind, t, b="", tk="": ev.append(kind) or True)
    claims = set()
    monkeypatch.setattr(store, "claim_notice", lambda k, ttl=0: not (k in claims or claims.add(k)))
    monkeypatch.setattr(data_fetcher, "twse_index_history", lambda months=12: _s(28000, 27000))
    assert ma.run_member_twii() == 1 and ma.run_member_twii() == 0 and ev == ["market"]
    monkeypatch.setattr(store, "read_meta", lambda k: ("missing", None))
    assert ma.run_member_twii() == 0                                                  # 新舊實例重疊：另一個已登記就不發
    claims.clear()
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert ma.run_member_twii() == 0                                                  # 去重紀錄讀不到：不發


def test_b6_old_yahoo_notices_hidden_from_members():
    from state_store import store
    tag = str(time.time())
    store.add_event("market", "舊公告" + tag, "資料日期 2026-12-20（Yahoo Finance）。")
    store.add_event("market", "新公告" + tag, "證交所官方日線")
    store.add_event(ma.OWNER_KIND, "站主" + tag, "x")
    pub = [e["title"] for e in store.get_events(60, public_only=True)]
    assert "新公告" + tag in pub and "舊公告" + tag not in pub and "站主" + tag not in pub
    assert {"舊公告" + tag, "站主" + tag} <= {e["title"] for e in store.get_events(60)}


# ───────── B7 ─────────
def test_b7_member_status_hides_owner_loss_breaker_and_db_trouble():
    base = {"env_score": 100, "env_status": "正常", "can_trade": False, "stop_buy": False}
    for private in ("🔴 單日虧損熔斷中，暫停新訊號", "🔴 風控狀態讀取失敗，暫停判斷"):
        out = members._member_system_status(dict(base, category_advice={"半導體業": private}))
        assert out["can_trade"] is True and out["category_advice"] == {"半導體業": "✅ 適合交易"}
    out = members._member_system_status(dict(base, env_score=80, stop_buy=True, category_advice={"半導體業": "🔴 暫停多單（大盤/外資熔斷中，僅供研究參考）"}))
    assert out["can_trade"] is False
    assert members._member_system_status(dict(base, env_score=None))["can_trade"] is False


def test_b7_member_wording_and_missing_data():
    src = dashboard_part("34-radar-market")
    line = next(x for x in src.splitlines() if "_risk=String(mo.market_status" in x)
    def risk(sys_, mo):
        js = f"const sys={json.dumps(sys_)},mo={json.dumps(mo)};{line}console.log(_risk)"
        return subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout.strip()
    assert risk({"env_score": 100}, {"market_status": "normal"}) == "沒有明顯升高"
    assert risk({"env_score": 75}, {"market_status": "caution"}) == "略高"
    assert risk({"env_score": 80, "stop_buy": True}, {"market_status": "normal"}) == "偏高"
    assert risk({"env_score": 80, "stop_buy": True}, {"market_status": "data_error"}).startswith("資料暫缺")
    assert risk({}, {}).startswith("資料暫缺")
    i = src.index("訊號閘門（決定是否允許產生新訊號）")
    assert "_own?" in src[src.rindex("${kp}", 0, i):i]                       # 這句只給站主


# ───────── C2 ─────────
def test_c2_research_fetchers_not_in_public_repo():
    assert not os.path.exists(os.path.join(ROOT, "research", "pipeline"))
    assert not [f for f in os.listdir(os.path.join(ROOT, "research")) if f.endswith(".ps1")]


# ───────── C3 ─────────
@pytest.mark.parametrize("email,age_days,ok", [("own@x.tw", 6, True), ("own@x.tw", 8, False), ("mem@x.tw", 8, True), ("mem@x.tw", 29, True)])
def test_c3_owner_session_seven_days(monkeypatch, email, age_days, ok):
    import app as A
    monkeypatch.setenv("OWNER_EMAILS", "own@x.tw")
    monkeypatch.delenv("OWNER_SUBS", raising=False)
    m = {"sub": "s1", "email": email, "created_at": "2026-01-01", "gen": "g"}
    monkeypatch.setattr(members, "_member_cached", lambda sub: (m, {"sess_ver": 0}))
    monkeypatch.setattr(members, "owner_emails", lambda: {"own@x.tw"})
    iat = int(time.time()) - age_days * 86400
    tok = members.sign({"sub": "s1", "exp": iat + members.SESSION_TTL, "iat": iat, "v": 0, "g": members._gen(m)})
    with A.app.test_request_context("/", headers={"Cookie": f"{members.COOKIE}={tok}"}):
        assert bool(members.current_member()) is ok


# ───────── D1 ─────────
class _Mem:
    def __init__(self): self.box = {}
    def read_meta(self, k): return ("ok", self.box[k]) if k in self.box else ("missing", None)
    def get_meta(self, k, d=None): return self.box.get(k, d)
    def set_meta(self, k, v): self.box[k] = v; return True
    def get_pending_signals(self): return []


def _at(monkeypatch, hh, mm, day=28):
    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return tz.localize(datetime(2026, 12, day, hh, mm)) if hasattr(tz, "localize") else datetime(2026, 12, day, hh, mm, tzinfo=tz)
    monkeypatch.setattr(sj, "datetime", _D)


def _setup(monkeypatch, session="pre"):
    import data_fetcher
    import state_store
    mem, sent, own = _Mem(), [], []
    monkeypatch.setattr(state_store, "store", mem)
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda *a, **k: {"session": session})
    monkeypatch.setattr(data_fetcher, "fetch_market_overview", lambda *a, **k: {"index": {}, "foreign": {}, "market_status": "normal"})
    monkeypatch.setattr(tb, "_load_subscribers", lambda *a, **k: {"admin": ["1"]})
    monkeypatch.setattr(tb, "send_message", lambda cid, m, **k: sent.append(m) or True)
    monkeypatch.setattr(sj, "_notify_owner", lambda m, l="info", private=False: own.append((l, m)) or True)
    monkeypatch.setattr(sj, "_check_holiday_calendar", lambda: None)
    return mem, sent, own


def _health(monkeypatch, verdict):
    import health
    monkeypatch.setattr(health, "run_health", lambda: {"verdict": verdict, "counts": {}, "sections": [], "generated_at": "2026-12-28 08:40"})


def test_d1_normal_checks_become_one_message(monkeypatch):
    mem, sent, own = _setup(monkeypatch)
    _at(monkeypatch, 8, 1)
    assert sj._brief_hold("cache", "K 線快取 2000/2000 檔更新")
    _at(monkeypatch, 8, 40); _health(monkeypatch, "ok")
    assert sj.job_daily_health_report()["held"] is True
    assert own == [] and sent == []
    _at(monkeypatch, 8, 45)
    sj.job_morning_brief()
    assert len(sent) == 1 and own == []
    assert "K 線快取 2000/2000" in sent[0] and "每日系統健檢" in sent[0] and len(sent[0]) < 4096


def test_d1_failure_is_sent_immediately_and_brief_says_missing(monkeypatch):
    mem, sent, own = _setup(monkeypatch)
    _at(monkeypatch, 8, 40); _health(monkeypatch, "fail")
    sj.job_daily_health_report()
    assert [l for l, _ in own] == ["error"]
    _at(monkeypatch, 8, 45)
    sj.job_morning_brief()
    assert "已另外通知" in sent[0] and "沒有收到正常的結果" in sent[0]


def test_d1_brief_not_delivered_falls_back_to_normal_notice(monkeypatch):
    mem, sent, own = _setup(monkeypatch)
    _at(monkeypatch, 8, 45)
    mem.box[sj._BRIEF_KEY] = {"date": "2026-12-28", "health": "健檢結果", "cache": "快取結果"}
    monkeypatch.setattr(tb, "send_message", lambda cid, m, **k: False)
    sj.job_morning_brief()
    assert sorted(m for _, m in own) == ["健檢結果", "快取結果"]


@pytest.mark.parametrize("day,session,hh,mm", [(27, "weekend", 8, 40), (28, "holiday", 8, 40), (28, "pre", 8, 50)])
def test_d1_no_brief_today_sends_health_alone(monkeypatch, day, session, hh, mm):
    mem, sent, own = _setup(monkeypatch, session)
    _at(monkeypatch, hh, mm, day); _health(monkeypatch, "ok")
    sj.job_daily_health_report()
    assert len(own) == 1 and "每日系統健檢" in own[0][1]


def test_d1_closure_found_after_hold_still_reports_health(monkeypatch):
    mem, sent, own = _setup(monkeypatch, "holiday")
    _at(monkeypatch, 8, 45)
    mem.box[sj._BRIEF_KEY] = {"date": "2026-12-28", "health": "📋 每日系統健檢"}
    sj.job_morning_brief()
    assert sent == [] and own == [("info", "📋 每日系統健檢")]


def test_d1_yesterdays_result_is_never_reused(monkeypatch):
    mem, sent, own = _setup(monkeypatch)
    mem.box[sj._BRIEF_KEY] = {"date": "2026-12-25", "health": "舊的", "cache": "舊的"}
    _at(monkeypatch, 8, 45)
    sj.job_morning_brief()
    assert "舊的" not in sent[0] and "沒有收到 08:40 的結果" in sent[0]


def test_d1_long_health_text_fits_one_message(monkeypatch):
    mem, sent, own = _setup(monkeypatch)
    tb.send_morning_brief({"index": {}, "foreign": {}}, "x", "健" * 6000)
    assert len(sent[0]) < 4096 and "其餘見網頁" in sent[0]


# ───────── D2／D5 ─────────
def test_d2_no_paid_channel_code_left():
    import config
    import state_store
    assert not hasattr(config, "TELEGRAM_PAID_CHANNEL") and not hasattr(tb, "is_paid_subscriber")
    assert not hasattr(state_store.StateStore, "is_paid_subscriber")
    src = open(os.path.join(ROOT, "telegram_bot.py"), encoding="utf-8").read()
    assert not re.search(r'tier="paid"|PAID_CHANNEL', src)


def test_d5_old_scan_candidates_pruned(monkeypatch):
    import state_store
    got = []

    class _S:
        def prune_meta_prefix(self, p, d): got.append((p, d)); return 3
        def prune_notice_log(self, d): return 0
    monkeypatch.setattr(state_store, "store", _S())
    sj.job_prune_finmind_persist()
    assert ("session_cands:", 40) in got
