"""2026-12-28 開盤誤判：同一秒多筆成交不可當成「鉅亨報錯價」；MIS 列偏舊時改用較新的鉅亨。資料取自當天正式環境日誌。"""
import time
from datetime import datetime

import pytest
import pytz

import cnyes_quotes
import realtime

TODAY = "2026-12-28"
TZ = pytz.timezone("Asia/Taipei")

# 代號, MIS (價, 張, 原始 z, trade 張數), 鉅亨 (價, 張), 成交時間
OPEN = [("2484", (48.15, 21, "-", 20), (48.05, 21), "09:00:00"), ("4178", (16.6, 26, "-", 24), (16.2, 26), "09:00:00"),
        ("4526", (32.55, 86, "-", 37), (32.55, 37), "09:00:01"), ("6538", (160.0, 12, "-", 9), (158.5, 12), "09:00:00"),
        ("6763", (38.1, 163, "-", 150), (38.5, 163), "09:00:02"), ("7714", (242.0, 34, "242.0000", 34), (244.0, 56), "09:00:02")]


def _q(price, vol, t, **kw):
    return {"price": price, "volume_lots": vol, "time": t, "date": TODAY, **kw}


def _open_case(n_same=29):
    a, b, raw = {}, {}, {}
    for c, m, k, t in OPEN:
        a[c], b[c] = _q(m[0], m[1], t), _q(k[0], k[1], t)
        raw[c] = {"z": m[2], "v": str(m[1]), "tr": {"v": m[3], "t": t}}
    for i in range(n_same):
        c = f"3{i:03d}"
        a[c], b[c], raw[c] = _q(50.0, 100, "09:00:03"), _q(50.0, 100, "09:00:03"), {"z": "50.0000", "v": "100"}
    return a, b, raw


def test_open_burst_does_not_demote_backup():
    a, b, raw = _open_case()
    chk = realtime._same_time_check(a, b, TODAY, raw)
    assert (chk["n"], chk["bad"], chk["soft"], chk["conf"]) == (29, 0, 6, [])
    assert not realtime._too_many_bad(chk)
    old = realtime._same_time_check(a, b, TODAY)                       # 沒有原始欄位可判斷：照原規則計不符
    assert old["bad"] == 4 and realtime._too_many_bad(old)


def test_wrong_source_is_still_caught_when_mis_prices_come_from_trade():
    a, b, raw = {}, {}, {}
    for i in range(20):
        c = f"3{i:03d}"
        a[c], b[c], raw[c] = _q(50.0, 100, "10:00:03"), _q(51.0, 100, "10:00:03"), {"z": "-", "v": "100"}
    chk = realtime._same_time_check(a, b, TODAY, raw)
    assert chk["bad"] == 0 and chk["soft"] == 20 and realtime._too_many_bad(chk)


@pytest.mark.parametrize("t,z,va,vb,bad,soft", [
    ("10:00:03", "50.0", 1000, 1600, 1, 0),      # 盤中、價格是這一盤成交：維持 1.5 倍判定
    ("10:00:03", "50.0", 100, 160, 0, 1),        # 累計不到 500 張：一筆就能差五成，不當成確定不符
    ("10:00:03", "50.0", 100, 1000, 1, 0),       # 但差 10 倍照樣是單位錯誤
    ("09:00:59", "50.0", 100, 160, 0, 1),        # 開盤第一分鐘：同秒多筆
    ("09:00:59", "50.0", 100, 1000, 1, 0),       # 差 10 倍仍是單位錯誤
    ("10:00:03", "-", 160, 100, 0, 1),           # MIS 張數算到較晚的揭示時間
    ("10:00:03", "-", 1000, 1600, 1, 0),         # 反過來就不合理
])
def test_volume_rules(t, z, va, vb, bad, soft):
    chk = realtime._same_time_check({"1101": _q(50.0, va, t)}, {"1101": _q(50.0, vb, t)}, TODAY, {"1101": {"z": z}})
    assert (chk["bad"], chk["soft"]) == (bad, soft)


def _row(price, t, vol, src):
    return {"code": "2330", "market": "TSE", "price": price, "prev_close": 99.0, "prev_raw": 99.0, "open": 100.0, "high": 101.0,
            "low": 98.0, "volume_lots": vol, "limit_up": 108.9, "limit_down": 89.1, "time": t, "date": TODAY, "source": src}


@pytest.mark.parametrize("mis_t,cn_t,cn_vol,want,asked", [
    ("09:40:50", "09:42:55", 1300, "cnyes", True),      # MIS 落後兩分鐘、鉅亨較新 → 換
    ("09:42:30", "09:42:55", 1300, "mis", False),       # MIS 落後 30 秒：不多問
    ("09:40:50", "09:40:20", 1300, "mis", True),        # 鉅亨更舊：不換
    ("09:40:50", "09:42:55", 900, "mis", True),         # 較新卻張數較少：不可信，不換
])
def test_hot_part_prefers_newer_tick_only_when_mis_is_old(monkeypatch, mis_t, cn_t, cn_vol, want, asked):
    now = TZ.localize(datetime(2026, 12, 28, 9, 43, 0))
    calls = []
    monkeypatch.setattr(realtime, "now_tpe", lambda: now)
    monkeypatch.setattr(realtime, "_trading_day_open", lambda n=None: True)
    monkeypatch.setattr(realtime, "_mis_paused", lambda: False)
    monkeypatch.setattr(realtime, "_cn_fut", None)
    monkeypatch.setattr(realtime, "_bk_health", {k: {"demoted_until": 0.0, "why": None, "at": None} for k in ("cnyes", "yahoo", "fugle")})
    monkeypatch.setattr(realtime, "_off_cache", {"day": TODAY, "map": {"2330": 99.0}, "at": time.time()})
    monkeypatch.setattr(realtime, "fetch_mis", lambda pairs, **k: {"2330": _row(100.0, mis_t, 1200, "mis")})
    monkeypatch.setattr(cnyes_quotes, "enabled", lambda: True)
    monkeypatch.setattr(realtime, "_cn_hot", lambda miss, today, dl: calls.append(sorted(miss)) or {"2330": _row(100.5, cn_t, cn_vol, "cnyes")})
    got, info = realtime._hot_part([("2330", "TSE")], now, time.time(), TODAY, time.time() + 5)
    assert got["2330"][1] == want and bool(calls) is asked
    assert info.get("newer", 0) == (1 if want == "cnyes" else 0)
