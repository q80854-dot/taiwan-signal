"""12/27 總覽、市場總覽、排行榜改版：自選股挑變動最大的、隱藏舊區塊移除、條件篩選。"""
import json
import os
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASH = os.path.join(ROOT, "templates", "dashboard")


def _seg(name):
    with open(os.path.join(DASH, name), encoding="utf-8") as f:
        return f.read()


def _all():
    return "".join(_seg(n) for n in sorted(os.listdir(DASH)))


def _node(js):
    if not shutil.which("node"):
        pytest.skip("no node")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _v5_helpers():
    return "\n".join(x for x in _seg("35-research-v5.js").split("\n")
                     if x.startswith(("const v5E=", "const v5Num=", "const v5F=", "const v5S=", "const v5C=", "const v5SP=", "const v5FP=")))


# ── 自選股：變動最大的在前 ──
def _pick(width, items):
    s = dashboard_part("41-overview.js")
    i = s.index("const v4oWlAbs=")
    fn = s[i:s.index("_v4o.wlN=v4oWlN();}", i) + len("_v4o.wlN=v4oWlN();}")]
    return _node(f"var window={{innerWidth:{width}}};const dropped=[];function lqDrop(a){{dropped.push(...a.map(x=>x.code));}}"
                 + _v5_helpers().replace("escH", "String") + "\nconst _v4o={wlFull:" + json.dumps(items) + "};\n" + fn
                 + "\nv4oWlPick();console.log(JSON.stringify(_v4o.wl.map(x=>x.code)));")


def test_watch_card_shows_biggest_movers_even_if_added_last():
    items = [{"code": f"90{i:02d}", "change_pct": 0.1 * i} for i in range(1, 12)] + [{"code": "9012", "change_pct": -9.0}]
    m, d = _pick(390, items), _pick(1360, items)
    assert m[0] == "9012" and len(m) == 5
    assert d[0] == "9012" and len(d) == 8


def test_watch_card_missing_change_goes_last_not_zero():
    items = [{"code": "A", "change_pct": None}, {"code": "B", "change_pct": 0}, {"code": "C", "change_pct": -0.5}]
    assert _pick(390, items) == ["C", "B", "A"]


# ── 看不到的舊區塊與舊請求已移除 ──
def test_hidden_legacy_blocks_and_calls_removed():
    s = _all()
    for x in ('id="regime-panel"', 'id="live-strip"', 'id="taifex-strip"', 'id="sector-perf-tbody"', 'id="screener-tbody"', 'id="ov-live"',
              "function fetchLiveStrip(", "function fetchTaifexStrip(", "function fetchSectorPerf(", "function loadRegime("):
        assert x not in s, x
    js = "".join(_seg(n) for n in sorted(os.listdir(DASH)) if n.endswith(".js"))
    for u in ("/api/finmind/market'", "/api/regime"):
        assert u not in js, u
    assert "/api/market/sectors" not in dashboard_part("34-radar-market.js")      # 市場總覽與排行榜不再抓（每日報告頁仍在用）


def test_source_note_visible_at_page_foot_and_live_status_owner_only():
    b = _seg("20-body.html")
    assert b.index('id="m6-body"') < b.index('id="mo-source-note"')
    f = _seg("36-market-overview.js")
    assert "const lv=document.documentElement.classList.contains('is-owner')?" in f
    assert "renderMoSourceNote((rk&&rk.data_sources)||(brd&&brd.data_sources))" in _seg("34-radar-market.js")


# ── 條件篩選 ──
def test_screener_sort_is_applied_before_limit(monkeypatch):
    import app as A
    import protect
    import stock_universe as su
    rows = [{"code": f"9{i:03d}", "ticker": f"9{i:03d}.TW", "name": f"測試{i}", "sector": "半導體業", "size_cat": "中型股", "market": "TSE",
             "close": 10.0, "change_pct": (i % 50) / 10, "volume_lots": 100 + i, "is_etf": False, "quote_date": "2026-12-24"} for i in range(300)]
    rows.append(dict(rows[0], code="8888", ticker="8888.TW", change_pct=9.9))
    rows.append(dict(rows[0], code="7777", ticker="7777.TW", change_pct=None, volume_lots=None))
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: [dict(r) for r in rows])
    A.app.config["TESTING"] = True
    c = A.app.test_client()
    protect.clear_cache()
    j = c.get("/api/screener?sort=chg_desc&limit=5").get_json()
    assert j["items"][0]["code"] == "8888" and j["total_matched"] == 302 and len(j["items"]) == 5
    j = c.get("/api/screener?sort=chg_asc&limit=500").get_json()
    assert j["items"][-1]["code"] == "7777"          # 缺漲跌幅排最後，不當 0
    j = c.get("/api/screener?sort=vol_desc&limit=1").get_json()
    assert j["items"][0]["code"] == "9299"
    assert c.get("/api/screener?sort=score").status_code == 400
    protect.clear_cache()


def test_screener_tab_states():
    s = dashboard_part("34-radar-market.js")
    assert "['scr','條件篩選']" in s
    for x in ("k6f.busy", "failBox('篩選失敗'", "'沒有符合條件的股票'", "這不代表沒有符合條件的股票"):
        assert x in s, x
    form = s[s.index("function k6fHtml("):s.index("function k6fRead(")]
    ids = re.findall(r'id="(k6f-[a-z]+)"', form)
    assert ids == ["k6f-q", "k6f-sec", "k6f-size", "k6f-lo", "k6f-hi", "k6f-vol", "k6f-sort"]
    assert form.count("<label>") == len(ids)          # 每個欄位都有名稱
