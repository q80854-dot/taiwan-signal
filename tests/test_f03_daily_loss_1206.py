"""F-03（12/05 稽核 P0，站主 2026-12-06 核准）：每日虧損熔斷的資料來源與日期歸屬。

規則（risk_manager.DAILY_LOSS_RULE）：
- 每天的虧損＝max(meta 每日虧損紀錄, signals 表自台北午夜起已結案虧損加總)；兩者都讀不到＝停發新訊號並通知站主一次。
- 某一天達上限 → 當天其餘掃描（含目標日為下一個交易日的晚間掃描）＋下一個交易日的盤前場次都擋；週末、休市日順延。
門檻數值不變（帳戶本金 × MAX_DAILY_RISK）。
"""
from datetime import datetime, timedelta

import pytest

import risk_manager as rm
from config import ACCOUNT_BALANCE_TWD, MAX_DAILY_RISK

CAP = ACCOUNT_BALANCE_TWD * MAX_DAILY_RISK
_HOLIDAYS = {"2026-12-25"}          # 測試用休市日（週五），驗證休市順延


def _cal(d):
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in _HOLIDAYS


@pytest.fixture(autouse=True)
def _fixed_calendar(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: _cal(d))
    monkeypatch.setattr(rm, "_daily_loss", {"date": "", "loss_twd": 0.0, "signal_count": 0}, raising=False)
    monkeypatch.setattr(rm, "_unavail_notice", {"day": None}, raising=False)
    yield


@pytest.fixture
def real_store(monkeypatch, tmp_path):
    import state_store as ss
    monkeypatch.setattr(ss, "DB_PATH", str(tmp_path / "f03.db"))
    st = ss.StateStore()
    monkeypatch.setattr(ss, "store", st)
    return st


def _tpe(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def _closed(st, sid, closed_tpe, pnl, status="closed"):
    """寫入一筆已結案訊號；closed_tpe 為台北時間字串，存成 UTC ISO（與 update_signal_result 相同格式）。"""
    utc = (_tpe(closed_tpe) - timedelta(hours=8)).strftime("%Y-%m-%dT%H:%M:%S.123456+00:00")
    with st._conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)").fetchall()]
        row = {k: None for k in cols}
        row.update(id=sid, ticker="2330.TW", code="2330", name="台積電", direction="buy", score=80,
                   current_price=100, entry_price=100, stop_loss=95, tp1=110, generated_at="2026-11-01T00:00:00+00:00",
                   status=status, result="sl" if pnl < 0 else "tp1", pnl_twd=pnl, closed_at=utc, raw_json="{}")
        keys = [k for k in row if k in cols]
        c.execute(f"INSERT INTO signals ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})", [row[k] for k in keys])


# ── 日期歸屬：目標交易日與檢查範圍 ──
@pytest.mark.parametrize("now,target,window", [
    ("2026-12-03 16:30", "2026-12-04", ["2026-12-03"]),                          # 週四晚間：目標週五，只看週四
    ("2026-12-03 23:59", "2026-12-04", ["2026-12-03"]),                          # 午夜前一分鐘
    ("2026-12-04 00:00", "2026-12-04", ["2026-12-03", "2026-12-04"]),            # 午夜後：週四的虧損仍算數
    ("2026-12-04 06:00", "2026-12-04", ["2026-12-03", "2026-12-04"]),            # 週五盤前
    ("2026-12-04 08:20", "2026-12-04", ["2026-12-03", "2026-12-04"]),
    ("2026-12-04 12:00", "2026-12-07", ["2026-12-04"]),                          # 中午起目標換成下一個交易日
    ("2026-12-05 10:00", "2026-12-07", ["2026-12-04", "2026-12-05"]),            # 週六
    ("2026-12-06 22:00", "2026-12-07", ["2026-12-04", "2026-12-05", "2026-12-06"]),   # 週日晚間
    ("2026-12-07 08:20", "2026-12-07", ["2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07"]),   # 週一盤前
    ("2026-12-07 16:30", "2026-12-08", ["2026-12-07"]),                          # 週一晚間：週五的熔斷結束
    ("2026-12-24 16:30", "2026-12-28", ["2026-12-24"]),                          # 休市日（12/25 週五）前一晚
    ("2026-12-25 10:00", "2026-12-28", ["2026-12-24", "2026-12-25"]),            # 休市日當天
    ("2026-12-28 06:00", "2026-12-28", ["2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"]),
])
def test_breaker_window_and_target(now, target, window):
    assert rm.risk_target_session(_tpe(now)) == target
    assert rm.breaker_window_days(_tpe(now)) == window


def test_risk_target_session_matches_scanner():
    """風控的目標交易日必須與掃描器 target_session 完全一致（逐小時比對三週，含週末與休市日）。"""
    from scanner import TWScanEngine
    t = _tpe("2026-12-14 00:00")
    while t < _tpe("2027-01-04 00:00"):
        assert rm.risk_target_session(t) == TWScanEngine.target_session(t), t
        t += timedelta(minutes=30)


def test_aware_now_converted_to_taipei():
    import pytz
    utc = pytz.utc.localize(datetime(2026, 12, 3, 16, 30))          # = 台北 12/04 00:30
    assert rm.breaker_window_days(utc) == ["2026-12-03", "2026-12-04"]


# ── 熔斷延續：晚間掃描與下一個交易日盤前場次都被同一熔斷擋住 ──
def test_weekday_evening_loss_blocks_next_morning(real_store):
    _closed(real_store, "a", "2026-12-03 16:35", -(CAP + 1))
    for t in ("2026-12-03 16:40", "2026-12-03 18:30", "2026-12-03 22:00"):
        out = rm.check_daily_loss_limit(_tpe(t))
        assert out["exceeded"] is True and out["blocking_day"] == "2026-12-03", t
    for t in ("2026-12-04 06:00", "2026-12-04 08:20", "2026-12-04 08:55"):   # 舊版這裡已換日、不再擋
        out = rm.check_daily_loss_limit(_tpe(t))
        assert out["exceeded"] is True and out["blocking_day"] == "2026-12-03", t
        assert out["today_loss"] == 0 and "延續" in out["message"]
    assert rm.check_daily_loss_limit(_tpe("2026-12-04 16:30"))["exceeded"] is False   # 目標換成下一個交易日


def test_late_resolution_blocks_more_than_one_scan(real_store):
    """稽核情境：虧損在 22:00 才結算，舊版只擋 22:00 這一次掃描；新版延續到隔天 08:20。"""
    _closed(real_store, "b", "2026-12-03 22:05", -(CAP + 1))
    assert rm.check_daily_loss_limit(_tpe("2026-12-03 22:10"))["exceeded"] is True
    assert rm.check_daily_loss_limit(_tpe("2026-12-04 06:00"))["exceeded"] is True
    assert rm.check_daily_loss_limit(_tpe("2026-12-04 08:20"))["exceeded"] is True


def test_friday_loss_carries_over_weekend(real_store):
    _closed(real_store, "c", "2026-12-04 16:31", -(CAP + 1))
    for t in ("2026-12-04 22:00", "2026-12-05 22:00", "2026-12-06 22:00", "2026-12-07 06:00", "2026-12-07 08:20"):
        assert rm.check_daily_loss_limit(_tpe(t))["exceeded"] is True, t
    assert rm.check_daily_loss_limit(_tpe("2026-12-07 16:30"))["exceeded"] is False


def test_loss_before_holiday_carries_to_first_trading_day(real_store):
    _closed(real_store, "d", "2026-12-24 18:30", -(CAP + 1))
    for t in ("2026-12-25 10:00", "2026-12-27 22:00", "2026-12-28 08:20"):
        assert rm.check_daily_loss_limit(_tpe(t))["exceeded"] is True, t
    assert rm.check_daily_loss_limit(_tpe("2026-12-28 16:30"))["exceeded"] is False


def test_midnight_boundary_attribution(real_store):
    """23:59 結案算前一天；00:00 之後結案算新的一天。兩筆各自未達上限、分屬兩天，不合併。"""
    _closed(real_store, "e1", "2026-12-03 23:59", -(CAP * 0.6))
    _closed(real_store, "e2", "2026-12-04 00:01", -(CAP * 0.6))
    out = rm.check_daily_loss_limit(_tpe("2026-12-04 06:00"))
    assert out["exceeded"] is False
    assert out["by_day"] == {"2026-12-03": round(CAP * 0.6), "2026-12-04": round(CAP * 0.6)}
    assert out["today_loss"] == round(CAP * 0.6)


def test_older_day_outside_window_does_not_block(real_store):
    _closed(real_store, "f", "2026-12-02 17:00", -(CAP + 1))      # 週三的虧損
    assert rm.check_daily_loss_limit(_tpe("2026-12-03 06:00"))["exceeded"] is True    # 週四盤前仍擋
    assert rm.check_daily_loss_limit(_tpe("2026-12-03 16:30"))["exceeded"] is False   # 週四晚間（目標週五）不擋


# ── 來源：meta 與 signals 表取大者；讀取失敗的處理 ──
def test_signals_table_counts_when_meta_lower(real_store):
    real_store.set_meta("risk_daily_loss", {"date": "2026-12-03", "loss_twd": 1000.0, "signal_count": 1})
    _closed(real_store, "g1", "2026-12-03 16:35", -(CAP * 0.7))
    _closed(real_store, "g2", "2026-12-03 16:36", -(CAP * 0.4))
    _closed(real_store, "g3", "2026-12-03 16:37", 50000)                    # 獲利不計
    _closed(real_store, "g4", "2026-12-03 16:38", -(CAP * 5), status="unresolved")   # 未成交不計
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out["exceeded"] is True and out["today_loss"] == round(CAP * 1.1)
    assert out["sources"] == {"meta": "ok", "signals": "ok"}


def test_meta_counts_when_signals_lower(real_store):
    real_store.set_meta("risk_daily_loss", {"date": "2026-12-03", "loss_twd": CAP + 5, "signal_count": 1})
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out["exceeded"] is True and out["today_loss"] == round(CAP + 5)


def test_meta_history_keeps_previous_day_for_carry_over(real_store, monkeypatch):
    """換日時前一天的累計移進 history，隔天盤前仍看得到（signals 表沒有資料時也一樣）。"""
    class _Now:
        v = datetime(2026, 12, 3, 16, 35)

    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return tz.localize(_Now.v) if tz is not None else _Now.v
    monkeypatch.setattr(rm, "datetime", _DT)
    rm.record_signal_loss(-(CAP + 1))
    _Now.v = datetime(2026, 12, 4, 6, 0)
    rm.record_signal_loss(-10)                                   # 新的一天第一筆：前一天移入 history
    meta = real_store.get_meta("risk_daily_loss")
    assert meta["date"] == "2026-12-04" and abs(meta["history"]["2026-12-03"] - (CAP + 1)) < 1e-6
    rm._daily_loss.update({"date": "", "loss_twd": 0.0, "signal_count": 0, "history": {}})   # 模擬重啟
    out = rm.check_daily_loss_limit(datetime(2026, 12, 4, 6, 5))
    assert out["exceeded"] is True and out["blocking_day"] == "2026-12-03"


def test_meta_read_failure_no_longer_loses_loss(real_store, monkeypatch):
    """F-03 ①：meta 讀不到時 record_signal_loss 略過，但 signals 表已有結案虧損 → 熔斷照樣觸發（不再遺失）。"""
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    rm.record_signal_loss(-(CAP + 1))                         # meta 無法累加
    _closed(real_store, "h", "2026-12-03 16:35", -(CAP + 1))   # 但結案已寫進 signals 表
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out.get("unavailable") is not True
    assert out["exceeded"] is True and out["partial"] is True
    assert out["sources"] == {"meta": "error", "signals": "ok"}


def test_signals_failure_falls_back_to_meta(real_store, monkeypatch):
    real_store.set_meta("risk_daily_loss", {"date": "2026-12-03", "loss_twd": 2000.0, "signal_count": 1})
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out.get("unavailable") is not True and out["exceeded"] is False and out["today_loss"] == 2000
    assert out["sources"]["signals"] == "error"


def test_both_sources_unreadable_fail_closed_and_notify_once(real_store, monkeypatch):
    sent = []
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: sent.append((msg, level)) or True)
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    for _ in range(3):
        out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
        assert out["unavailable"] is True and out["today_loss"] is None and out["exceeded"] is False
    assert len(sent) == 1 and sent[0][1] == "error" and "暫停新增訊號" in sent[0][0]
    # 新的台北日期仍讀不到：再通知一次
    rm.check_daily_loss_limit(_tpe("2026-12-04 06:00"))
    assert len(sent) == 2


def test_unavailable_blocks_scan_risk_gate(real_store, monkeypatch):
    """掃描前閘門（scanner._risk_gate）在兩個來源都讀不到時停發新訊號。"""
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: True)
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    from scanner import TWScanEngine
    gate = TWScanEngine()._risk_gate(real_store)
    assert gate["skip"] is True and gate["risk_unknown"] is True


def test_carry_over_blocks_scan_risk_gate(real_store, monkeypatch):
    """前一個交易日晚間的大虧，隔天盤前的掃描閘門仍停發新訊號（非讀取失敗，hc 例外不開）。"""
    _closed(real_store, "k", "2026-12-03 16:35", -(CAP + 1))
    real_now = rm._tpe_naive
    monkeypatch.setattr(rm, "_tpe_naive", lambda now=None: real_now(now) if now is not None else _tpe("2026-12-04 06:00"))
    from scanner import TWScanEngine
    gate = TWScanEngine()._risk_gate(real_store)
    assert gate["skip"] is True and gate["risk_unknown"] is False and gate["hc_mode"] is False
    assert any("延續" in m for m in gate["msgs"])


def test_threshold_value_unchanged():
    """熔斷門檻仍是帳戶本金 × MAX_DAILY_RISK（數值不變）。"""
    assert rm.check_daily_loss_limit.__module__ == "risk_manager"
    import strategy_version as sv
    assert sv.config_hash()[:12] == "f233cd85a876"


# ── state_store.closed_losses_by_tpe_day ──
def test_closed_losses_by_tpe_day_store(real_store):
    _closed(real_store, "s1", "2026-12-02 23:59", -100)         # since 之前（台北 12/02）不計
    _closed(real_store, "s2", "2026-12-03 00:00", -200)
    _closed(real_store, "s3", "2026-12-03 13:00", -300)
    _closed(real_store, "s4", "2026-12-04 07:59", -400)
    _closed(real_store, "s5", "2026-12-04 09:00", 999)          # 獲利
    with real_store._conn() as c:                                # 舊格式：Z 結尾
        c.execute("UPDATE signals SET closed_at=? WHERE id='s4'", ("2026-12-03T23:59:00Z",))
    st, by = real_store.closed_losses_by_tpe_day("2026-12-03")
    assert st == "ok" and by == {"2026-12-03": 500.0, "2026-12-04": 400.0}


def test_closed_losses_by_tpe_day_error(real_store, monkeypatch):
    def _boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(real_store, "_conn", _boom)
    assert real_store.closed_losses_by_tpe_day("2026-12-03") == ("error", {})


# ── Codex 12/06 第 1 輪審查後補強 ──
def test_calendar_failure_fails_closed_and_notifies(real_store, monkeypatch):
    """#1：休市判斷讀取失敗時不可當成開市而縮短延續範圍；改為暫停新增訊號並通知站主。"""
    import freshness, data_fetcher, telegram_bot
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5 and not (holiday or (lambda x: False))(d))

    def _boom(d):
        raise RuntimeError("holiday table broken")
    monkeypatch.setattr(data_fetcher, "_is_tw_market_holiday", _boom)
    sent = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: sent.append((msg, level, k)) or True)
    _closed(real_store, "c1", "2026-12-04 16:35", -(CAP + 1))           # 週五大虧
    out = rm.check_daily_loss_limit(_tpe("2026-12-07 06:00"))           # 週一盤前，日曆壞掉
    assert out["unavailable"] is True and out["sources"] == {"calendar": "error"}
    assert len(sent) == 1
    from scanner import TWScanEngine
    gate = TWScanEngine()._risk_gate(real_store)
    assert gate["skip"] is True and gate["risk_unknown"] is True


def test_unavailable_alert_owner_only_no_web_event(real_store, monkeypatch):
    """#2：兩來源都讀不到的告警只送站主本人、不寫網頁系統通知（會員看不到）。"""
    import telegram_bot
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: calls.append(k) or True)
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert calls == [{"web_event": False, "private": True}]


def test_unavailable_alert_retries_after_send_failure(real_store, monkeypatch):
    """#6：所有管道都送不出去時，下一次檢查會再試（不會因為已標記而永遠不通知）。"""
    import telegram_bot
    results = [False, True]
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: calls.append(1) or results[len(calls) - 1])
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    monkeypatch.setattr(real_store, "claim_notice", lambda key, ttl: True)
    for _ in range(3):
        rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert len(calls) == 2


@pytest.mark.parametrize("bad", [
    {"date": "2026-12-03", "loss_twd": "bad"},
    {"loss_twd": 1.0},
    {"date": "2026-12-03", "loss_twd": 1.0, "history": {"2026-12-02": "x"}},
    ["not", "a", "dict"],
])
def test_malformed_meta_does_not_disable_signals_source(real_store, bad):
    """#4：meta 內容格式異常只讓 meta 這個來源失效，signals 表仍獨立判斷（不因例外中斷）。"""
    real_store.set_meta("risk_daily_loss", bad)
    _closed(real_store, "m1", "2026-12-03 16:35", -(CAP + 1))
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out.get("unavailable") is not True
    assert out["sources"] == {"meta": "error", "signals": "ok"}
    assert out["exceeded"] is True


def test_record_loss_uses_closed_at_day_across_midnight(real_store, monkeypatch):
    """#5：結案時間 23:59:59、記錄在 00:00 之後執行 → meta 與 signals 表都歸在結案當天，不會一筆記成兩天。"""
    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            v = datetime(2026, 12, 5, 0, 0, 1)                         # 已經是週六
            return tz.localize(v) if tz is not None else v
    monkeypatch.setattr(rm, "datetime", _DT)
    closed_at = "2026-12-04T15:59:59.000000+00:00"                     # 台北 12/04 23:59:59
    rm.record_signal_loss(-(CAP + 1), closed_at=closed_at)
    meta = real_store.get_meta("risk_daily_loss")
    assert meta["date"] == "2026-12-04"
    # 之後 meta 已換到更晚的日期時，較早結案的虧損記進該日歷史、不加到當日累計
    real_store.set_meta("risk_daily_loss", {"date": "2026-12-05", "loss_twd": 0.0, "signal_count": 0, "history": {}})
    rm._daily_loss.update({"date": "", "loss_twd": 0.0, "signal_count": 0, "history": {}})
    rm.record_signal_loss(-500, closed_at=closed_at)
    meta = real_store.get_meta("risk_daily_loss")
    assert meta["date"] == "2026-12-05" and meta["loss_twd"] == 0.0 and meta["history"]["2026-12-04"] == 500.0


def test_update_signal_result_accepts_shared_closed_at(real_store):
    """#5：update_signal_result 可帶入呼叫端產生的結案時間（與 record_signal_loss 共用）。"""
    _closed(real_store, "u1", "2026-12-03 10:00", -1, status="active")
    ts = "2026-12-04T15:59:59.000000+00:00"
    assert real_store.update_signal_result("u1", "sl", 95, -500, -1.0, closed_at=ts) is True
    st, by = real_store.closed_losses_by_tpe_day("2026-12-04")
    assert st == "ok" and by == {"2026-12-04": 500.0}


# ── Codex 12/06 第 2 輪審查後補強 ──
def _real_freshness(monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "is_trading_day",
                        lambda d, holiday=None: d.weekday() < 5 and not (holiday or (lambda x: False))(d))


def test_typhoon_history_read_failure_fails_closed(real_store, monkeypatch):
    """#1：颱風休市歷史讀不到（重啟後首次讀取失敗）時，熔斷範圍無法確定 → 停發，而不是把休市日當開市縮短範圍。"""
    import data_fetcher, telegram_bot
    _real_freshness(monkeypatch)
    monkeypatch.setattr(data_fetcher, "_typhoon_past", {"loaded": False, "dates": set()})
    orig = real_store.read_meta
    monkeypatch.setattr(real_store, "read_meta",
                        lambda k: ("error", None) if k.startswith("typhoon_closure") else orig(k))
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: True)
    _closed(real_store, "t1", "2026-12-04 16:35", -(CAP + 1))
    out = rm.check_daily_loss_limit(_tpe("2026-12-08 06:00"))
    assert out["unavailable"] is True and out["sources"] == {"calendar": "error"}
    # 讀取恢復後（60 秒重試間隔過後）照常計算
    monkeypatch.setattr(real_store, "read_meta", orig)
    data_fetcher._typhoon_past.pop("retry", None)
    out = rm.check_daily_loss_limit(_tpe("2026-12-08 06:00"))
    assert out.get("unavailable") is not True


def test_typhoon_history_loaded_marks_closure(real_store, monkeypatch):
    """#1：颱風休市歷史讀得到時，週一休市 → 週二盤前仍看得到週五的虧損。"""
    import data_fetcher
    _real_freshness(monkeypatch)
    monkeypatch.setattr(data_fetcher, "_typhoon_past", {"loaded": False, "dates": set()})
    real_store.set_meta("typhoon_closure_dates", ["2026-12-07"])
    _closed(real_store, "t2", "2026-12-04 16:35", -(CAP + 1))
    out = rm.check_daily_loss_limit(_tpe("2026-12-08 06:00"))
    assert out["exceeded"] is True and out["blocking_day"] == "2026-12-04"


def test_missing_holiday_list_year_fails_closed(real_store, monkeypatch):
    """#1：官方休市表查不到且沒有該年度靜態清單 → 無法確定 → 停發。"""
    import data_fetcher, telegram_bot
    _real_freshness(monkeypatch)
    monkeypatch.setattr(data_fetcher, "_fetch_official_holiday_set", lambda: None)
    monkeypatch.setattr(data_fetcher, "TW_MARKET_HOLIDAYS", {})
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: True)
    out = rm.check_daily_loss_limit(_tpe("2026-12-08 06:00"))
    assert out["unavailable"] is True


@pytest.mark.parametrize("bad", [{"date": "2026-12-03"}, {"date": "2026-12-03", "loss_twd": 1.0, "history": [1]},
                                 {"date": "2026-12-03", "loss_twd": None}])
def test_corrupt_meta_is_not_zero_loss(real_store, monkeypatch, bad):
    """#2：已存在但損壞的紀錄（null、缺金額、history 型別錯）不可當成零虧損；signals 也讀不到時停發。"""
    import telegram_bot
    monkeypatch.setattr(telegram_bot, "send_alert", lambda *a, **k: True)
    real_store.set_meta("risk_daily_loss", bad)
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    out = rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert out["unavailable"] is True and out["today_loss"] is None


def test_alert_retry_releases_db_claim(real_store, monkeypatch):
    """#3：第一次所有管道都送不出去時，資料庫的去重預約也要釋放，同一天下次檢查可以再送。"""
    import telegram_bot
    results = [False, True]
    calls = []
    monkeypatch.setattr(telegram_bot, "send_alert", lambda msg, level="info", **k: calls.append(1) or results[len(calls) - 1])
    monkeypatch.setattr(real_store, "read_meta", lambda k: ("error", None))
    monkeypatch.setattr(real_store, "closed_losses_by_tpe_day", lambda since: ("error", {}))
    for _ in range(3):
        rm.check_daily_loss_limit(_tpe("2026-12-03 18:30"))
    assert len(calls) == 2                       # 用真實 claim_notice：失敗後釋放，第二次送出，之後去重


# ── Codex 12/06 第 3 輪審查後補強 ──
def test_strict_calendar_requires_year_coverage(monkeypatch):
    """#1：官方休市表回的是別的年度、靜態清單也沒有該年度 → 嚴格模式回報無法確定（不當成開市）。"""
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "_fetch_official_holiday_set", lambda: {"2027-01-01", "2027-02-08"})
    monkeypatch.setattr(data_fetcher, "TW_MARKET_HOLIDAYS", {2027: ["2027-01-01"]})
    monkeypatch.setattr(data_fetcher, "_typhoon_past", {"loaded": True, "ok": True, "dates": set()})
    with pytest.raises(RuntimeError):
        data_fetcher.market_closed_strict(datetime(2028, 1, 3))
    assert data_fetcher.market_closed_strict(datetime(2027, 1, 4)) is False       # 有涵蓋的年度照常判斷
    assert data_fetcher._is_tw_market_holiday(datetime(2028, 1, 3)) is False      # 既有呼叫端行為不變


@pytest.mark.parametrize("bad", ["2026-12-04", ["2026-12-04", 5], ["12/04/2026"], {"d": 1}])
def test_malformed_typhoon_history_not_loaded(real_store, monkeypatch, bad):
    """#2：颱風休市歷史格式異常＝讀取失敗（不標記已載入），嚴格模式回報無法確定。"""
    import data_fetcher
    monkeypatch.setattr(data_fetcher, "_typhoon_past", {"loaded": False, "dates": set()})
    real_store.set_meta("typhoon_closure_dates", bad)
    data_fetcher._load_typhoon_past()
    assert data_fetcher._typhoon_past["loaded"] is False and data_fetcher._typhoon_past["dates"] == set()
    with pytest.raises(RuntimeError):
        data_fetcher.market_closed_strict(datetime(2026, 12, 7))


def test_concurrent_notify_does_not_swallow_retry(real_store, monkeypatch):
    """#3：A 發送中（之後失敗）時 B 進來只會略過，不會寫回「已通知」；A 失敗釋放後下一次檢查會重送。"""
    import threading, telegram_bot
    gate, entered = threading.Event(), threading.Event()
    calls = []

    def _send(msg, level="info", **k):
        calls.append(1)
        if len(calls) == 1:
            entered.set(); gate.wait(5)
            return False
        return True
    monkeypatch.setattr(telegram_bot, "send_alert", _send)
    a = threading.Thread(target=rm._notify_unavailable_once, args=("2026-12-03", "x"))
    a.start(); entered.wait(5)
    assert rm._notify_unavailable_once("2026-12-03", "x") is False         # B：A 發送中，略過
    gate.set(); a.join(5)
    assert rm._unavail_notice["day"] is None                              # A 失敗：本機未記錄
    assert rm._notify_unavailable_once("2026-12-03", "x") is True         # 下一次重送成功
    assert rm._notify_unavailable_once("2026-12-03", "x") is False        # 之後去重
    assert len(calls) == 2
