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
    assert "/api/finmind/market'" not in js
    # 大盤環境評分只剩「市場環境」頁（34d）在用；總覽與市場總覽不再抓
    assert [n for n in sorted(os.listdir(DASH)) if n.endswith(".js") and "/api/regime" in _seg(n)] == ["34d-macro.js"]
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


# ── 總覽第一屏：一句話 ──
def _sum(r, ixv, *, owner=False, is_open=False, wl="ok", items=None, today="2026-12-28"):
    js = _seg("41a-overview-top.js")
    pre = ("var window={_mktClosed:false},E={innerHTML:''};var document={documentElement:{classList:{contains:()=>%s}},getElementById:()=>E};"
           "const x7Today=()=>%s,_mktOpenNow=()=>%s,iaNoteHTML=()=>'[盤中說明]',v3Arr=x=>x>0?'▲ ':x<0?'▼ ':'';"
           "const _v4o={ixv:%s,wlSt:%s,wlFull:%s};" % (
               json.dumps(owner), json.dumps(today), json.dumps(is_open), json.dumps(ixv), json.dumps(wl), json.dumps(items or [])))
    i, j = js.index("const ovIso="), js.index("function v4oMovers(")
    out = _node(pre + _v5_helpers().replace("escH", "String") + "\n" + js[i:j]
                + "\n_v9p.r=%s;_v9p.pend=new Set();v4oSum();console.log(JSON.stringify(E.innerHTML));" % json.dumps(r))
    assert not re.search(r"undefined|NaN|null", out), out
    return re.sub(r"<[^>]+>", " ", out)


_MK = {"foreign": {"date": "20261224", "amounts": {"foreign": 1.23e10}}}
_BR = {"advancers": 9, "date": "2026-12-24", "tse": {"covered": 1032, "advancers": 612, "decliners": 330, "unchanged": 90, "quote_date": "2026-12-24"},
       "otc": {"covered": 706, "advancers": 400, "decliners": 256, "unchanged": 50, "quote_date": "2026-12-23"}, "dates_mismatch": True}
_IX = {"px": 35662.48, "ch": 0.14, "d": "2026-12-24", "live": False}


def test_overview_sentence_keeps_markets_apart_and_dates_each_part():
    t = _sum([_MK, _BR, None, None], _IX)
    assert "12/24 收盤" in t and "35,662.48" in t and "0.14%" in t
    assert re.search(r"上市\s+612 漲\s+330 跌", t) and re.search(r"上櫃\s+400 漲\s+256 跌\s+12/23", t)
    assert "1,012" not in t                                           # 兩邊不同天，不合計


def test_overview_sentence_survives_any_missing_source():
    for k in range(3):
        r = [_MK, _BR, None, None]
        r[k] = None
        _sum(r, _IX)
    assert "35,662.48" not in _sum([_MK, _BR, None, None], {})
    assert "暫時讀不到" in _sum([None] * 4, {})


def test_overview_sentence_member_open_hours_note_once_and_owner_none():
    t = _sum([_MK, _BR, None, None], _IX, is_open=True)
    assert t.count("[盤中說明]") == 1 and "今天的資料收盤後更新" in t
    o = _sum([_MK, _BR, None, None], _IX, is_open=True, owner=True)
    assert "[盤中說明]" not in o


def test_overview_sentence_watchlist_states():
    a = ([_MK, _BR, None, None], _IX)
    assert "登入後看你的自選股" in _sum(*a, wl="login")
    assert "加入自選股" in _sum(*a, items=[])
    w = _sum(*a, items=[{"code": "9001", "name": "甲", "change_pct": 1.2}, {"code": "9002", "name": "乙", "change_pct": -6.21}])
    assert "自選 2 檔" in w and "乙" in w and "6.21%" in w


def test_overview_page_has_one_chart_and_no_score():
    body = _seg("17-body-pages.html")
    v = body[body.index('id="v4o"'):body.index('id="v4o-legacy"')]
    v = re.sub(r"<!--.*?-->", "", v, flags=re.S)
    assert v.count('id="v3-area"') == 1 and "全球市場" not in v and "情緒" not in v
    for m in (1, 3, 6, 12):
        assert re.search(r'data-m="%d" aria-pressed="(true|false)"' % m, v), m


# ── 漲跌家數、成交、法人：缺資料時不冒充完整（12/28 改讀 /api/market/daily，畫面在 41b） ──
def _daily(d, fn="ovdDay", ixd="2026-12-24", st="ok"):
    s = _seg("41a-overview-top.js")
    ln = [x for x in s.split("\n") if x.startswith(("const ovBrd=", "const ovIso=", "const ovMd="))]
    pre = ("var window={innerWidth:1280,addEventListener(){}},E={innerHTML:'',textContent:'',classList:{toggle(){}}};"
           "var document={hidden:false,documentElement:{classList:{contains:()=>false}},getElementById:()=>E};"
           "const _v4o={ixv:{d:%s}},jsA=x=>x;var _v3Hist=null,_v3Md='line',_v9p={};" % json.dumps(ixd))
    d = {"partial": [], **d}
    return _node(pre + _v5_helpers().replace("escH", "String") + "\n" + "\n".join(ln) + "\n" + _seg("41b-overview-daily.js")
                 + f"\n_ovd.on=true;_ovd.st={json.dumps(st)};_ovd.d={json.dumps(d)};{fn}();console.log(JSON.stringify(E.innerHTML));")


_TSE = {"date": "2026-12-24", "up": 6, "down": 3, "flat": 1, "limit_up": 0, "limit_down": 0, "scope": "上市"}


def test_pulse_does_not_call_listed_only_numbers_both_markets():
    """漲跌家數上市、上櫃分開列；只有上市時不冒充兩市場，不同日的那一邊標自己的日期。成交金額寫明是上市。"""
    h = _daily({"breadth": {"tse": _TSE, "otc": None}, "turnover": {"date": "2026-12-24", "value": 5883, "vs20_pct": -25.2}})
    assert ">上市</span>" in h and "上櫃" not in h and "全市場" not in h and "兩市場" not in h
    assert "上市成交 <b>5,883</b> 億" in h and "比 20 日均少" in h
    h = _daily({"breadth": {"tse": _TSE, "otc": {**_TSE, "scope": "上櫃", "date": "2026-12-23"}}})
    assert ">上市</span>" in h and "上櫃<small>12/23</small>" in h and "成交金額未取得" in h
    assert "漲跌家數讀取中" in _daily({}, st="load")


def test_pulse_foreign_bars_say_unit_gap_and_date():
    """法人：大字和小圖各寫單位與天數；缺日寫缺幾日，資料日和指數不同就標日期；沒有金額時寫張、不拿張數當億。"""
    one = lambda lots, amt, streak, date="2026-12-24": {"lots": lots, "amt": [], "streak": streak, "last": {"date": date, "lots": lots[-1], "amt": amt}}
    inst = lambda f: {"inst": {"dates": [], "foreign": f, "trust": None, "dealer": None}}
    h = _daily(inst(one([100, 200, 300, 400, 500], 253.04, 5)), "ovdFlow")
    assert "+253.0<small>億</small>" in h and "連 5 天買超" in h and "近 5 日買賣超（張）" in h and "近 20 日" not in h.split("近 5 日")[0]
    assert "近 5 日買賣超（張），缺 1 日" in _daily(inst(one([100, None, 300, 400, 500], None, 1)), "ovdFlow")
    h = _daily(inst(one([-100, 500], None, 1, "2026-12-23")), "ovdFlow")
    assert "<small>12/23</small>" in h and "+500<small>張</small>" in h and "前一天賣超 100 張" in h
    tx = {"tx": {"dates": [], "foreign": [None] * 57 + [-1, -2, -3], "date": "2026-12-24", "last": -99484, "change": None}}
    h = _daily(tx, "ovdFlow")
    assert "−99,484<small>口</small>" in h and "滿 5 天開始畫線" in h and "比前一日" not in h     # 沒有前一日就不寫，不補 0


def test_heatmap_sector_click_keeps_chinese_and_says_basis():
    items = [{"name": "半導體業", "label": "半導體", "pct": 2.17, "amt": 1512, "n": 90, "closes": None, "pct60": None},
             {"name": "航運業", "label": "航運", "pct": None, "amt": 800, "n": 20, "closes": None, "pct60": None}]
    body = {"sectors": {"date": "2026-12-24", "scope": "上市", "pct_basis": "official_index", "items": items}}
    h = _daily(body, "E.clientWidth=1300;E.clientHeight=404;ovdHeat")
    assert 'data-s="半導體業"' in h and "moSec(this.dataset.s)" in h and "+2.17%" in h and "成交 1,512 億" in h
    assert "近 60 日" not in h and "<svg" not in h                       # 沒有歷史就不畫線、不寫報酬
    assert re.search(r'class="t x [^"]*"[^>]*data-s="航運業"', h) and ">—</em>" in h      # 缺漲跌：中性底色、寫「—」


def test_calendar_watch_list_not_loaded_is_not_zero():
    s = dashboard_part("34-radar-market.js")
    assert "wNo=!(_x7.c.cal||{}).watch" in s and "wEk=k=>wNo||" in s


def test_heatmap_tiles_are_always_big_enough_to_tap():
    """12/28：比重很接近、畫面很窄時也不可切出點不到的小格；放不下的併進「其他 N 類」，總成交比重不變。"""
    names = ["數位雲端", "電子通路", "資訊服務", "航運", "玻璃陶瓷", "油電燃氣", "電子零組件", "通信網路", "電腦週邊", "生技醫療", "半導體", "其他電子"]
    for w, h in ((280, 320), (335, 320), (350, 320), (772, 404), (1360, 404)):
        for n in (1, 2, 3, 5, 12, 28):
            for q in (1.0, .97, .8, .5):
                it = [{"name": f"{names[i % 12]}業", "label": names[i % 12], "pct": 1.0, "amt": 1000 * q ** i} for i in range(n)]
                h_ = _daily({"sectors": {"date": "2026-12-24", "items": it}}, f"E.clientWidth={w};E.clientHeight={h};ovdHeat")
                box = [tuple(map(float, b)) for b in re.findall(r"width:([\d.]+)px;height:([\d.]+)px\"", h_)]
                assert box and min(b[1] for b in box) >= 44 and min(b[0] for b in box) >= 44, (w, n, q, sorted(box)[:3])
