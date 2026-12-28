"""12/27 回測資料快照編號：同資料同編號、資料變了指得出哪幾檔；計算結果不變。"""
import json
import os
import shutil
import subprocess

import pytest

import app as A
import backtester as B

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _d(last=10.0, n=3):
    c = [10.0] * (n - 1) + [last]
    return {"dates": [f"2026-12-{22 + i}" for i in range(n)], "opens": c, "highs": c, "lows": c, "closes": c, "volumes": [1000] * n}


def test_digest_is_stable_and_sensitive():
    assert B._ohlcv_digest(_d(), _d()) == B._ohlcv_digest(_d(), _d())
    assert B._ohlcv_digest(_d()) != B._ohlcv_digest(_d(10.01))
    assert B._ohlcv_digest(_d(), None) != B._ohlcv_digest(_d(), _d())        # 週線有沒有也算


def test_snapshot_id_ignores_order_and_skips_missing():
    a = B._snapshot_fields({"2330.TW": "x", "2317.TW": "y", "9999.TW": None})
    assert a == B._snapshot_fields({"2317.TW": "y", "2330.TW": "x"}) and len(a["data_snapshot_id"]) == 16
    assert B._snapshot_fields({"9999.TW": None}) == {}                        # 沒有資料就不給編號


def _res(items, cut="2026-12-24", sha="c1"):
    return dict(B._snapshot_fields(items), run_id="r", report_header={"code_sha": sha, "config_hash": "h", "cut_off": cut})


def test_diff_names_changed_tickers():
    p, r = _res({"A": "1", "B": "2"}), _res({"A": "1", "B": "3", "C": "4"}, sha="c2")
    d = A._bt_snapshot_diff(p, r)
    assert d["changed"] == ["B"] and d["n_added"] == 1 and d["n_removed"] == 0
    assert d["same_data"] is False and d["same_code"] is False and d["same_config"] is True
    assert A._bt_snapshot_diff(p, p)["same_data"] is True
    assert A._bt_snapshot_diff({"run_id": "old"}, r) is None                   # 舊報告沒有編號就不比


@pytest.fixture
def store(monkeypatch):
    m = {}
    from state_store import store as st
    monkeypatch.setattr(st, "get_meta", lambda k, d=None: m.get(k, d))
    monkeypatch.setattr(st, "set_meta", lambda k, v: m.__setitem__(k, v) or True)
    monkeypatch.setattr(st, "set_meta_many", lambda x: m.update(x) or True)
    return m


def test_finish_records_diff_and_header(monkeypatch, store):
    seq = iter([{"A": "1"}, {"A": "2"}])
    monkeypatch.setattr(B, "portfolio_backtest_tw", lambda **k: dict(B._snapshot_fields(next(seq)), n_tickers=1, n_trades=1, dates=["2026-12-24"]))
    A._run_portfolio_backtest_bg(65.0)
    A._run_portfolio_backtest_bg(65.0)
    r = store[A._BT_KINDS["portfolio"][2]]
    assert r["report_header"]["data_snapshot_id"] == r["data_snapshot_id"]
    assert r["snapshot_diff"]["changed"] == ["A"] and r["snapshot_diff"]["cut_off"] == "2026-12-24"


def test_ui_tells_new_day_from_revised_prices():
    if not shutil.which("node"):
        pytest.skip("no node")
    s = open(os.path.join(ROOT, "templates/dashboard/34-radar-market.js"), encoding="utf-8").read()
    i = s.index("function b7Diff(")
    fn = s[i:s.index("</div>`;}", i) + 9]
    base = {"same_data": False, "same_code": True, "same_config": True, "n_changed": 2, "changed": ["A", "B"], "n_added": 0, "n_removed": 0}
    js = ("const v5E=String,v5F=(v)=>String(v);" + fn + "console.log(JSON.stringify([" + ",".join(
        f"b7Diff({json.dumps(dict(base, **x))})" for x in (
            {"prev_cut_off": "2026-12-23", "cut_off": "2026-12-24"}, {"prev_cut_off": "2026-12-24", "cut_off": "2026-12-24"}, {"same_data": True})) + "]))")
    a, b, c = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20, check=True).stdout)
    assert "資料截止日不同" in a and "被改過（2 檔不同" in b and "完全相同" in c
