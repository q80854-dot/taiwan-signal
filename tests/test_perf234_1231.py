"""12/31 站主：效能、穩定度、準確度排查。讀不到就說讀不到；沒有用到的東西不抓、不送。"""
import json
import shutil
import subprocess
import time

import pytest

import app as app_module
from state_store import store


@pytest.fixture
def cl(monkeypatch):
    app_module.app.config["TESTING"] = True
    app_module._RESP_CACHE.clear()
    app_module._POS_CACHE.update(at=0.0, data=None)
    yield app_module.app.test_client()
    app_module._RESP_CACHE.clear()
    app_module._POS_CACHE.update(at=0.0, data=None)


class _Down:
    def __enter__(self):
        raise RuntimeError("db down")

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize("path", ["/api/signals", "/api/autopsy", "/api/summary/today", "/api/events", "/api/explain/signal?code=2330"])
def test_unreadable_is_not_empty_and_not_cached(cl, monkeypatch, path):
    ok = store._conn
    monkeypatch.setattr(store, "_conn", lambda *a, **k: _Down())
    r = cl.get(path)
    j = r.get_json()
    assert r.status_code == 503 and j["code"] == "db_unavailable" and r.headers["Retry-After"]
    assert not {"signals", "cases", "events"} & set(j) and "db down" not in r.get_data(as_text=True)
    monkeypatch.setattr(store, "_conn", ok)
    assert cl.get(path).status_code == 200            # 恢復後第一次就正常，不沿用失敗結果


def test_store_defaults_unchanged_for_scan_and_risk(monkeypatch):
    monkeypatch.setattr(store, "_conn", lambda *a, **k: _Down())
    assert store.get_recent_signals() == [] and store.get_events() == []
    for f in (store.get_recent_signals, store.get_events):
        with pytest.raises(RuntimeError):
            f(strict=True)


def _row(i, result):
    return {"id": i, "ticker": f"{i}.TW", "code": str(i), "name": "測試股", "direction": "buy", "generated_at": "2026-12-01T00:20:00+00:00",
            "entry_price": 100.0, "stop_loss": 95.0, "result": result, "status": "active" if result == "pending" else "closed",
            "pnl_pct": 3.0, "pnl_twd": 1200, "suggested_shares": 1000, "risk_twd": 5000, "risk_pct": 1.0}


def test_closed_rows_do_not_fetch_bars(monkeypatch):
    asked = []
    monkeypatch.setattr(app_module, "_bars_since", lambda t, g: (asked.append(t), ({}, []))[1])
    monkeypatch.setattr(store, "get_open_signals", lambda limit=200, strict=False: [_row(1101, "pending")])
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=20, days_back=30, strict=False: [_row(2000 + i, "tp1") for i in range(40)])
    d = app_module._positions_payload()
    assert asked == ["1101.TW"] and len(d["open"]) == 1 and len(d["closed"]) == 30
    c = d["closed"][0]
    assert (c["pnl_twd"], c["entry"], c["stop"], c["result"], c["shares"], c["risk_twd"]) == (1200, 100.0, 95.0, "tp1", 1000, 5000)
    assert "last" not in c and "price_unavailable" not in c        # 沒抓就不說「抓不到」


def test_payloads_drop_unused_fields(cl, monkeypatch):
    perf = {"win_rate": 50.0, "closed": 2, "equity_curve_basis": "all", "recent_trades": [{"code": "2330", "raw_json": "{}", "pnl_twd": 1}]}
    monkeypatch.setattr(app_module, "_perf_summary_cached", lambda *a, **k: perf)
    w = cl.get("/api/state").get_json()["win_rate"]
    assert w["win_rate"] == 50.0 and "recent_trades" not in w and perf["recent_trades"]      # 共用的那一份不能被改到
    monkeypatch.setattr(store, "get_performance_summary", lambda *a, **k: json.loads(json.dumps(perf)))
    assert cl.get("/api/performance").get_json()["recent_trades"] == [{"code": "2330", "pnl_twd": 1}]
    monkeypatch.setattr(store, "get_recent_signals", lambda limit=20, days_back=30, strict=False: [dict(_row(1, "tp1"), raw_json="{}")])
    s = cl.get("/api/signals").get_json()["signals"][0]
    assert "raw_json" not in s and s["code"] == "1"


def test_radar_does_not_wait_full_time_again(cl, monkeypatch):
    import req_budget as rb
    seen = []

    def run(key, fn, budget, join_budget=None):
        seen.append(budget)
        raise rb.Pending(key, budget)
    monkeypatch.setattr(rb, "run", run)
    monkeypatch.setattr(rb, "_SLOW", {})
    monkeypatch.setitem(app_module._RADAR_CACHE, "all", (time.time() - 600, {"rows": [{"code": "2330"}]}, None, None))
    assert cl.get("/api/fundamentals_radar?kind=all").get_json()["stale"] is True
    rb._SLOW["radar:src"] = time.monotonic()
    j = cl.get("/api/fundamentals_radar?kind=all").get_json()
    assert j["stale"] is True and j["stale_fetched_at"] and seen == [app_module._RADAR_WAIT, rb.HAVE_S]
    app_module._RADAR_CACHE.pop("all")
    assert cl.get("/api/fundamentals_radar?kind=all").status_code == 503 and seen[-1] == app_module._RADAR_WAIT   # 手上沒有就照舊等滿


def test_skeleton_animation_stops():
    from tests._appsrc import dashboard_part
    s = dashboard_part("16a-style-polish.html")
    assert "animation:ts-skel" in s and "ts-skel 1.6s ease-in-out infinite" not in s


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
def test_shared_positions_read_never_hides_a_failure():
    """總覽與選單徽章共用一次讀取：第一次成功、第二次伺服器回 503 時要顯示讀取失敗，不沿用舊檔數假裝成功。"""
    from tests._appsrc import dashboard_part
    m, t = dashboard_part("34-radar-market.js"), dashboard_part("42-today-history.js")
    get = m[m.index("async function x6Get("):m.index("/*lazy:start mkt*/", m.index("async function _x6GetOnce("))]
    v4 = t[t.index("async function v4oPositions("):t.index("// 通知：會員站內通知")]
    js = "var _x6={c:{},t:{}};" + get + """
      const els={'v4o-pos':{},'v4o-pos-mt':{}};let sent=0,down=false;const window={};
      const document={getElementById:i=>els[i],documentElement:{classList:{contains:()=>true}}};const v4oAttn=()=>{};
      const fetch=async()=>{sent++;return down?{ok:false,status:503}:{ok:true,json:async()=>({open:[]})};};
      """ + v4 + """
      (async()=>{await Promise.all([v4oPositions(),x6Get('/api/positions',20e3)]);const a=[sent,els['v4o-pos'].innerHTML.includes('目前沒有持倉')];
        down=true;_x6.t['/api/positions']=0;await v4oPositions();
        console.log(JSON.stringify([...a,els['v4o-pos'].innerHTML.includes('載入失敗'),window._v4oOpen]));})();"""
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout) == [1, True, True, "err"], out.stderr[-400:]
