"""2026-12-20 工程審查 D03（後半）：freshness.now_tpe() 原本回「台北牆上時間、tzinfo 卻標 UTC」。

改成正確標籤（tzinfo＝UTC+8、牆上時間數值不變）之前，先把每個呼叫端目前的關鍵輸出釘住：
  - freshness：expected_date／status()["now"]／overdue() 的 late_min（以 now.tzinfo 組公布時間，標籤一致即可）
  - scanner.TWScanEngine.target_session()（Champion，只確認數值不變）
  - app._next_scan_info()（回傳字串寫死 +08:00）、app._latest_final_public()（只取 .hour 與 strftime）
  - routes/research.py 個股頁 trading_days（now_tpe().replace(hour=0…) 再逐日 strftime）
這些在修改前後都必須相同（PIN 區）。

新行為（修前會失敗，NEW 區）：
  - utcoffset()＝+8 小時、isoformat 結尾 +08:00；
  - 與真正 aware 的 UTC 時間比較／相減時差 0（修前差 8 小時）；
  - .timestamp() 等於現在的 epoch（修前多 8 小時）；
  - risk_manager.risk_target_session(freshness.now_tpe()) 與 scanner.target_session() 一致
    （風控會把 aware 時間 astimezone 成台北；修前會再加 8 小時，台北 04:00～11:59 會跳到下一個交易日）。
全部離線：時鐘、日曆、資料庫都用替身。"""
from datetime import datetime, timedelta, timezone

import pytest

import freshness

TPE = timezone(timedelta(hours=8))
UTC = timezone.utc


def _freeze(monkeypatch, instant: datetime):
    """把 freshness 模組裡的 datetime.now() 固定在 instant（aware）。其他類別方法照舊。"""
    assert instant.tzinfo is not None

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return instant.astimezone(TPE).replace(tzinfo=None)
            return instant.astimezone(tz)

    monkeypatch.setattr(freshness, "datetime", _Frozen)


def _weekday_only(monkeypatch):
    # 交易日＝週一～週五（測試不讀官方休市表）
    monkeypatch.setattr(freshness, "is_trading_day", lambda d, holiday=None: d.weekday() < 5)


def _tpe(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TPE)


# ───────────────────────── PIN：修改前後都要相同 ─────────────────────────

@pytest.mark.parametrize("utc_s, wall", [
    ("2026-12-18 03:59:30", "2026-12-18 11:59:30"),      # 週五中午前
    ("2026-12-18 04:00:00", "2026-12-18 12:00:00"),      # 週五中午
    ("2026-12-18 15:59:00", "2026-12-18 23:59:00"),      # 週五深夜（UTC 同一天）
    ("2026-12-18 16:01:00", "2026-12-19 00:01:00"),      # 跨台北午夜（UTC 仍是 12/18）
    ("2026-12-31 16:30:00", "2027-01-01 00:30:00"),      # 跨年
])
def test_pin_wall_clock_fields(monkeypatch, utc_s, wall):
    _freeze(monkeypatch, datetime.strptime(utc_s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC))
    n = freshness.now_tpe()
    assert n.strftime("%Y-%m-%d %H:%M:%S") == wall
    assert n.date().isoformat() == wall[:10]
    assert (n.hour, n.minute) == (int(wall[11:13]), int(wall[14:16]))
    assert n.replace(tzinfo=None) == datetime.strptime(wall, "%Y-%m-%d %H:%M:%S")
    # 研究頁 trading_days 的寫法：台北當天 00:00 再往回逐日
    t0 = n.replace(hour=0, minute=0, second=0, microsecond=0)
    assert t0.strftime("%Y-%m-%d") == wall[:10]
    assert (t0 - timedelta(days=1)).strftime("%Y-%m-%d") == (datetime.strptime(wall[:10], "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")


@pytest.mark.parametrize("utc_s, hm, exp", [
    ("2026-12-18 09:59", "18:00", "2026-12-17"),   # 台北週五 17:59 → 上市日行情還沒公布，應有＝週四
    ("2026-12-18 10:00", "18:00", "2026-12-18"),   # 台北週五 18:00 → 今天
    ("2026-12-18 16:01", "18:00", "2026-12-18"),   # 台北週六 00:01 → 週五
    ("2026-12-20 23:00", "18:00", "2026-12-18"),   # 台北週一 07:00 → 上週五
])
def test_pin_expected_date_default_now(monkeypatch, utc_s, hm, exp):
    _freeze(monkeypatch, datetime.strptime(utc_s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC))
    assert freshness.expected_date(hm, holiday=lambda d: False) == exp


def test_pin_status_now_string(monkeypatch):
    _freeze(monkeypatch, datetime(2026, 12, 18, 3, 59, tzinfo=UTC))          # 台北 11:59
    st = freshness.status(dates={}, holiday=lambda d: False)
    assert st["now"] == "2026-12-18 11:59"
    assert st["calendar"] == "ok"
    exp = {i["key"]: i["expected"] for i in st["items"]}
    assert exp["intraday"] == "2026-12-18" and exp["tse_quote"] == "2026-12-17"


def test_pin_overdue_default_now(monkeypatch):
    _freeze(monkeypatch, datetime(2026, 12, 4, 15, 5, tzinfo=UTC))           # 台北 12/04 23:05
    items = [{"key": "margin", "name": "融資餘額", "source": "證交所", "publish": "21:30",
              "date": "2026-12-03", "expected": "2026-12-04", "status": "late"}]
    od = freshness.overdue(items=items)
    assert len(od) == 1 and od[0]["late_min"] == 95


@pytest.mark.parametrize("utc_s, exp", [
    ("2026-12-18 03:59", "2026-12-18"),     # 台北週五 11:59 → 今天
    ("2026-12-18 04:00", "2026-12-21"),     # 台北週五 12:00 → 下週一
    ("2026-12-18 16:01", "2026-12-21"),     # 台北週六 00:01 → 下週一
    ("2026-12-20 22:00", "2026-12-21"),     # 台北週一 06:00 → 今天
])
def test_pin_scanner_target_session(monkeypatch, utc_s, exp):
    from scanner import TWScanEngine
    _freeze(monkeypatch, datetime.strptime(utc_s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC))
    _weekday_only(monkeypatch)
    assert TWScanEngine.target_session() == exp


@pytest.mark.parametrize("utc_s, slot, at", [
    ("2026-12-18 03:59", "1630", "2026-12-18T16:30:00+08:00"),   # 台北週五 11:59
    ("2026-12-18 14:00", "0600", "2026-12-21T06:00:00+08:00"),   # 台北週五 22:00 整：同一刻不算（要 > now）→ 下週一
    ("2026-12-18 14:01", "0600", "2026-12-21T06:00:00+08:00"),   # 台北週五 22:01 → 下週一 06:00
    ("2026-12-19 16:01", "0600", "2026-12-21T06:00:00+08:00"),   # 台北週日 00:01
])
def test_pin_next_scan_info(monkeypatch, utc_s, slot, at):
    import app as A
    _freeze(monkeypatch, datetime.strptime(utc_s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC))
    _weekday_only(monkeypatch)
    got = A._next_scan_info()
    assert got["slot"] == slot and got["at"] == at


def test_pin_latest_final_public(monkeypatch):
    import app as A
    from state_store import store
    _weekday_only(monkeypatch)
    store.set_meta("consensus_done:2026-12-17", {"at": "a", "mode": "final", "sent": ["2330.TW"], "summary": {}})
    store.set_meta("consensus_done:2026-12-18", {"at": "b", "mode": "fallback_0600", "sent": [], "summary": {}})
    _freeze(monkeypatch, datetime(2026, 12, 17, 23, 0, tzinfo=UTC))           # 台北 12/18 07:00：今天未到 08:20
    assert A._latest_final_public()["session"] == "2026-12-17"
    _freeze(monkeypatch, datetime(2026, 12, 18, 1, 0, tzinfo=UTC))            # 台北 12/18 09:00
    f = A._latest_final_public()
    assert f["session"] == "2026-12-18" and f["mode"] == "fallback" and f["sent"] == 0


# ───────────────────────── NEW：修正後的正確標籤（修前失敗） ─────────────────────────

def test_new_label_is_utc_plus_8(monkeypatch):
    _freeze(monkeypatch, datetime(2026, 12, 18, 3, 59, 30, tzinfo=UTC))
    n = freshness.now_tpe()
    assert n.utcoffset() == timedelta(hours=8)
    assert n.isoformat() == "2026-12-18T11:59:30+08:00"


def test_new_same_instant_as_real_utc(monkeypatch):
    inst = datetime(2026, 12, 18, 3, 59, 30, tzinfo=UTC)
    _freeze(monkeypatch, inst)
    n = freshness.now_tpe()
    assert n == inst                                   # 同一瞬間（修前差 8 小時）
    assert (n - inst).total_seconds() == 0
    assert n.timestamp() == inst.timestamp()


def test_new_real_clock_timestamp_matches_epoch():
    import time
    assert abs(freshness.now_tpe().timestamp() - time.time()) < 5


@pytest.mark.parametrize("utc_s", ["2026-12-17 20:00", "2026-12-18 01:30", "2026-12-18 03:59",
                                   "2026-12-18 08:30", "2026-12-18 14:00", "2026-12-19 16:01"])
def test_new_risk_target_session_accepts_now_tpe(monkeypatch, utc_s):
    """風控 _tpe_naive 對 aware 時間會 astimezone(台北)。把 freshness.now_tpe() 傳進去時，
    修前（標 UTC）會再加 8 小時，與掃描器的目標交易日不一致；修後一致。"""
    import risk_manager as rm
    from scanner import TWScanEngine
    _freeze(monkeypatch, datetime.strptime(utc_s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC))
    _weekday_only(monkeypatch)
    monkeypatch.setattr(rm, "_strict_holiday", lambda d: False)
    n = freshness.now_tpe()
    assert rm.risk_target_session(n) == TWScanEngine.target_session(n) == TWScanEngine.target_session()
