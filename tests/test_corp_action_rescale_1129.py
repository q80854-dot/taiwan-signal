"""2026-11-29 F2（使用者核准）：除權息還原比例原本限制 ±40%，遇到分割／大額配股／減資（Yahoo 記為
Stock Splits，例：6669 緯穎 2026-09-02 ×2.98、6415 矽力 2022 ×4）時會靜默跳過還原，用錯的價格單位結算。

比例 s＝訊號日 K 棒現在的還原收盤 ÷ 當時記錄的收盤，正好等於這段期間的累積調整係數，
不論原因是配息、配股或分割；用 s 縮放在數學上永遠正確。只保留「明顯是垃圾資料」的防呆
（s 不在 0.1～10 之間：比 4:1 分割或減資九成還極端）。"""
import shadow
from test_bugfix_1114 import _run_resolve


def _raw():
    # 訊號日 10/01 收盤 100；之後未還原：10/02 低 96（未破停損 95）；10/07 衝到 135（三段停利都到）
    return [("2026-10-01", 100, 101, 99, 100), ("2026-10-02", 100, 101, 96, 98), ("2026-10-05", 97, 99, 95.5, 98),
            ("2026-10-06", 98, 110, 97, 108), ("2026-10-07", 108, 135, 107, 134)]


def _series(f):
    """整段乘 f：分割後 Yahoo 把分割前還原成新單位、分割後本來就是新單位 → 整段都是 f 倍。"""
    out = {"dates": [], "opens": [], "highs": [], "lows": [], "closes": []}
    for d, o, h, l, c in _raw():
        out["dates"].append(d); out["opens"].append(o * f); out["highs"].append(h * f)
        out["lows"].append(l * f); out["closes"].append(c * f)
    return out


def test_scanner_settlement_after_2_for_1_split_matches_reference(monkeypatch):
    ref = _run_resolve(monkeypatch, "6669.TW", _series(1.0))[0]       # 訊號當時單位、不需縮放
    split = _run_resolve(monkeypatch, "6669.TW", _series(0.5))[0]     # 2:1 分割（s=0.5，舊上限會略過）
    assert split[1] == ref[1], (split, ref)
    assert abs(split[3] - ref[3]) < 1e-6                              # 損益一致，不會冒出假停損


def test_scanner_settlement_after_4_for_1_split(monkeypatch):
    ref = _run_resolve(monkeypatch, "6415.TW", _series(1.0))[0]
    split = _run_resolve(monkeypatch, "6415.TW", _series(0.25))[0]
    assert split[1] == ref[1] and abs(split[3] - ref[3]) < 1e-6


def test_scanner_settlement_after_capital_reduction(monkeypatch):
    ref = _run_resolve(monkeypatch, "1234.TW", _series(1.0))[0]
    red = _run_resolve(monkeypatch, "1234.TW", _series(2.0))[0]       # 減資一半（s=2）
    assert red[1] == ref[1] and abs(red[3] - ref[3]) < 1e-6


def test_shadow_rescale_handles_split_and_rejects_garbage():
    bars = [{"bar_date": "2026-10-01", "close": 50.0}]
    row = {"bar_date": "2026-10-01", "entry": 100.0, "stop": 95.0, "tp1": 110.0, "tp2": 120.0, "tp3": 130.0}
    r2, s = shadow._rescale(row, bars)
    assert abs(s - 0.5) < 1e-9 and abs(r2["entry"] - 50) < 1e-9 and abs(r2["stop"] - 47.5) < 1e-9
    junk = [{"bar_date": "2026-10-01", "close": 3.0}]                # s=0.03：垃圾資料，不縮放
    r3, s3 = shadow._rescale(row, junk)
    assert s3 == 1.0 and r3["entry"] == 100.0
    small = [{"bar_date": "2026-10-01", "close": 99.9}]              # 0.1% 以內視為無調整
    assert shadow._rescale(row, small)[1] == 1.0
