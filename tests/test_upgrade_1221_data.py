"""12/21 外部審查（商業機構級升級清單）資料正確性：E04 VIX 盤中、E07 國際行情 NaN、E08 公告分類、E03 分時昨收。"""
import json
import math
import os
from datetime import datetime, timezone

import pandas as pd
import pytest

import data_fetcher as d
import material_news as mn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _utc(s):
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _hist(rows, col="Close"):
    idx = pd.DatetimeIndex([pd.Timestamp(x) for x, _ in rows])
    return pd.DataFrame({col: [v for _, v in rows]}, index=idx)


# ── E04：台北 12/21 23:39＝美東 12/21 10:39 盤中，應有收盤日是 12/18（週五）──
_NOW_E04 = _utc("2026-12-21T15:39:00")


def test_vix_intraday_bar_not_taken_as_close(monkeypatch):
    assert d.expected_us_close_date(_NOW_E04).isoformat() == "2026-12-18"
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: _hist(
        [("2026-12-17", 16.5), ("2026-12-18", 17.0), ("2026-12-21", 19.9)]))     # 12/21 那根是盤中
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: pytest.fail("Yahoo 有 12/18 收盤值時不應打 CBOE"))
    v = d._fetch_vix(_NOW_E04)
    assert v["asof"] == "2026-12-18" and v["price"] == 17.0 and v["prev"] == 16.5


def test_vix_trailing_nan_is_skipped(monkeypatch):
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: _hist(
        [("2026-12-17", 16.5), ("2026-12-18", 17.0), ("2026-12-21", float("nan"))]))
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: pytest.fail("不應打 CBOE"))
    v = d._fetch_vix(_NOW_E04)
    assert v["asof"] == "2026-12-18" and v["price"] == 17.0


class _Resp:
    def __init__(self, code, text):
        self.status_code, self.text = code, text


def test_vix_cboe_newer_row_not_used(monkeypatch):
    monkeypatch.setattr(d, "_yf_history", lambda *a, **k: None)
    csv = "DATE,OPEN,HIGH,LOW,CLOSE\n12/17/2026,1,1,1,16.50\n12/18/2026,1,1,1,17.00\n12/21/2026,1,1,1,19.90\n"
    monkeypatch.setattr(d.requests, "get", lambda *a, **k: _Resp(200, csv))
    v = d._fetch_vix(_NOW_E04)
    assert v["source"] == "cboe" and v["asof"] == "2026-12-18" and v["price"] == 17.0


# ── E07：最後一根 Close 是 NaN 時取前一根有值的，asof 照實 ──
class _Tk:
    def __init__(self, h):
        self._h = h

    def history(self, **k):
        return self._h


def test_world_board_trailing_nan_uses_last_valid_bar(monkeypatch):
    idx = pd.DatetimeIndex([pd.Timestamp(x) for x in ("2026-12-17", "2026-12-18", "2026-12-21")])
    h = pd.DataFrame({"Close": [2500.0, 2510.0, float("nan")], "High": [1, 2, 3], "Low": [1, 2, 3]}, index=idx)
    monkeypatch.setattr(d, "YFINANCE_OK", True)
    monkeypatch.setattr(d.yf, "Ticker", lambda sym: _Tk(h))
    v = d._fetch_yf_board("^KS11", (1000, 10000))
    assert v is not None and v["price"] == 2510.0 and v["asof"] == "2026-12-18"
    assert not any(isinstance(x, float) and math.isnan(x) for x in v["spark"])
    v2 = d._fetch_yf_single("^KS11", (1000, 10000))
    assert v2 is not None and v2["price"] == 2510.0 and v2["asof"] == "2026-12-18"


# ── E08：「處分」兩種意思 ──
@pytest.mark.parametrize("subj,cat", [
    ("代子公司公告處分有價證券", "營運／資產"),
    ("本公司代子公司處分○○公司股票", "營運／資產"),
    ("公告本公司取得或處分資產", "營運／資產"),
    ("董事會決議處分機器設備", "營運／資產"),
    ("本公司遭金管會處分", "訴訟／裁罰"),
    ("公告本公司受主管機關處分罰鍰", "訴訟／裁罰"),
    ("遭證交所處分停止股票交易", "訴訟／裁罰"),
    ("公告本公司接獲證期局裁罰", "訴訟／裁罰"),
])
def test_dispose_assets_not_classified_as_penalty(subj, cat):
    assert mn.classify(subj)[0] == cat


# ── E03：09:00:00 那一筆是昨收，不能成為分時第一點／最低點 ──
def test_backfill_does_not_include_preopen_prev_close():
    import index_backfill
    with open(os.path.join(ROOT, "tests", "data", "mi5_index_20261207.json"), encoding="utf-8") as f:
        j = json.load(f)
    pts = index_backfill.parse(j, "20261207")
    vals = [v for _, v in pts]
    assert 40963.46 not in vals                       # 12/04 收盤（＝12/07 的昨收）
    assert pts[0] == ("09:00", 40456.67)               # 09:00:05 第一筆成交後指數
    assert len(pts) == 271


def test_backfill_synthetic_prev_close_is_not_min():
    import index_backfill
    rows = [["09:00:00", "100.00"], ["09:00:05", "101.00"]] + \
        [[f"{h:02d}:{m:02d}:00", "102.00"] for h in range(9, 14) for m in range(60) if (h, m) <= (13, 30) and (h, m) != (9, 0)]
    j = {"stat": "OK", "date": "20261221", "fields": ["時間", "發行量加權股價指數"], "data": rows}
    pts = index_backfill.parse(j, "20261221")
    assert min(v for _, v in pts) == 101.0 and len(pts) == 271
