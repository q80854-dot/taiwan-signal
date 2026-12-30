"""12/27 市場總覽改版：指數小卡換主圖、段落導覽、手機收合、類股三個分頁。"""
import json
import re

from tests.test_overview_ui_1227 import _node, _seg, _v5_helpers

_SEC = [{"sector": "半導體業", "n": 58, "n_change": 58, "avg_change_pct": 0.89, "up": 35, "down": 21, "share": 60.0},
        {"sector": "航運業", "n": 20, "n_change": 20, "avg_change_pct": -1.2, "up": 5, "down": 14, "share": 30.0},
        {"sector": "玻璃陶瓷", "n": 6, "n_change": 0, "avg_change_pct": None, "up": 0, "down": 0, "share": 10.0},
        {"sector": "其他", "n": 3, "n_change": 3, "avg_change_pct": 0.5, "up": 2, "down": 1, "share": None}]
_HEAT = [{"sector": "半導體業", "n": 58, "avg": 0.89, "up": 35, "down": 21, "share": 60.0,
          "leader": {"code": "9001", "name": "甲", "chg": 4.7, "src": "鉅亨網"}, "laggard": {"code": "9002", "name": "乙", "chg": -1.6, "src": None}}]
_W = {"indices": [{"key": "sox", "name": "費城半導體", "price": 9120.4, "chg": 1.2, "asof": "2026-12-23", "spark": [9000, 9050, 9120.4]},
                  {"key": "sp500", "name": "S&P 500", "price": 7012.3, "chg": 0.4, "asof": "2026-12-23", "spark": []}]}


_MP = "\n".join(["const ovWd=d=>{const t=new Date(d+'T00:00:00Z');return d.slice(5).replace('-','/')+'（'+'日一二三四五六'[t.getUTCDay()]+'）';},ovSd=d=>d.slice(5).replace('-','/');",
                 "var innerWidth=1440,PAGE_META={},addEventListener=()=>{};if(typeof ovIso==='undefined')var ovIso=v=>{const t=String(v||'').replace(/-/g,'');return t?t.slice(0,4)+'-'+t.slice(4,6)+'-'+t.slice(6,8):'';};",
                 _seg("34f-market-pages.js")])


def _run(body, *, mobile=False, member=False):
    v5 = _seg("35-research-v5.js")
    m6 = _seg("34-radar-market.js")
    line = lambda s, h: next(x for x in s.split("\n") if x.startswith(h))
    ic = _seg("43-index-contrib.js")
    i = ic.index("function icTree(")
    world = "{research_only:true}" if member else json.dumps(_W)
    js = "\n".join([
        "const tmFit=(n,v)=>({f:12,cls:'',h:`<b>${n}</b><small>${v}</small>`});",   # 量字寬的取捨規則由 test_index_heatmap_1227 驗證
        "var window={},_x6={mk:'TSE',t:{}};const escH=String,jsA=String,roOnly=j=>!!(j&&j.research_only===true),sb9Mobile=()=>%s;" % json.dumps(mobile),
        _v5_helpers(), line(v5, "function secS("), v5[v5.index("function x6Sec(rk){"):v5.index("\n}\n", v5.index("function x6Sec(rk){")) + 3],
        line(v5, "function v5Card("), line(v5, "const v5Empty=") if "\nconst v5Empty=" in v5 else line(v5, "function v5Empty("),
        line(m6, "const x6Pct="), line(m6, "const x6Md="), line(m6, "function x6MiniIn("), line(m6, "function x6Mini("),
        ic[i:ic.index("return out;}", ic.index("if(w>=h){x+=t", i)) + len("return out;}")],
        _seg("34c-market-overview-sector.js"), _MP, "const W=%s,SS=%s,HH=%s;" % (world, json.dumps(_SEC), json.dumps(_HEAT)),
        "const ROWS=[['加權指數','TW',35662.48,.14,'M0,0',2,'12/24 收盤','TW'],['櫃買指數','TW',277.4,.8,'',2,'12/24 收盤','OTC'],"
        "...(roOnly(W)?[]:[['費城半導體','US',9120.4,1.2,'M0,0',2,'12/23 · 延遲','sox'],['S&P 500','US',7012.3,.4,'',2,'12/23 · 延遲','sp500']])];",
        "console.log(JSON.stringify((()=>{%s})()));" % body])
    return _node(js)


# ── 指數小卡（P1-4） ──
def test_index_tiles_are_buttons_only_when_a_chart_exists():
    h = _run("return m6Strip(ROWS,W);")
    assert re.findall(r'<button type="button" data-k="(\w+)" aria-pressed="(\w+)"', h) == [("TW", "false"), ("sox", "false")]   # 12/28：沒有預選的指數，點了才在下方看走勢
    assert "走勢準備中" in h and "走勢暫缺" in h                       # 櫃買、這次沒有走勢的指數：不做成按鈕


def test_member_sees_two_plain_tiles_and_no_foreign_index():
    h = _run("_x6.ix='sox';return m6Strip(ROWS,W)+m6XCard(W);", member=True)
    assert "<button" not in h and h.count("x6-v") == 2 and "費城" not in h and 'id="m6-xcard" hidden' in h


def test_selected_index_survives_redraw_and_clears_when_missing():
    h = _run("_x6.ix='sox';return [m6Strip(ROWS,W),m6XCard(W)];")
    assert 'data-k="sox" aria-pressed="true"' in h[0] and 'data-k="TW" aria-pressed="false"' in h[0]
    assert "近一個月，延遲" in h[1] and "資料日 12/23" in h[1] and "期間鈕" not in h[1]
    b = _run("_x6.ix='sp500';const s=m6Strip(ROWS,W);return [s,_x6.ix,m6XCard(W)];")
    assert b[1] == "" and 'aria-pressed="true"' not in b[0] and "hidden" in b[2]
    m6 = _seg("34-radar-market.js")
    tick = m6[m6.index("function m6IntraTick("):m6.index("function m6Draw(){")]
    assert "getElementById('m6-intra')" in tick and "_x6.ix" not in tick   # 盤中 15 秒只重畫分時那一塊，不動選中的指數


# ── 導覽、收合（P1-7） ──
def test_nav_targets_exist_and_world_is_owner_only():
    body = _seg("20-body.html")
    nav = body[body.index('id="m6-nav"'):body.index("</nav>", body.index('id="m6-nav"'))]
    ids = re.findall(r'data-to="([\w-]+)"', nav)
    src = _seg("34-radar-market.js") + _seg("34c-market-overview-sector.js")
    assert ids == ["mo-sector", "m6-kcard", "mo-ix", "mo-rank", "mo-inst", "mo-tx", "mo-world"]
    for i in ids:
        assert f'id="{i}"' in src, i
    for i in ("m6-kcard", "mo-world"):                              # 盤中與國際只有站主看得到
        assert re.search(r'class="own-only" data-to="%s"' % i, nav)
    assert body[body.index('id="page-marketoverview"'):body.index('id="m6-body"')].count("<nav") == 1   # 這一頁只有一排段落分頁
    assert "requestAnimationFrame" not in _seg("34c-market-overview-sector.js")


def test_mobile_folds_details_desktop_shows_all():
    card = '<section class="o-card o-c6" id="mo-tx"><h2>期貨</h2><p>x</p></section>'
    assert _run(f"return m6Fold('tx','外資 1 口',{card!r});") == card
    h = _run(f"return [m6Fold('tx','外資 1 口',{card!r}),(_x6.more.tx=true,m6Fold('tx','',{card!r}))];", mobile=True)
    assert h[0].startswith('<details class="o-card o-c12 m6-fold" id="mo-tx" ontoggle') and "<h2>期貨</h2><span>外資 1 口</span></summary>" in h[0]
    assert h[0].count("<h2>") == 1 and h[0].count('id="mo-tx"') == 1 and h[1].startswith('<details class="o-card o-c12 m6-fold" id="mo-tx" open')
    css = _seg("15j-style-market-overview.html")
    assert "#m6-kcard.k8-slim :is(" in css and "k8-src" not in css[css.index("#m6-kcard.k8-slim"):css.index("{display:none}", css.index("#m6-kcard.k8-slim"))]   # 收合時資料日期與來源仍看得到


# ── 類股（P1-5） ──
_DY = {"sectors": {"date": "2026-12-24", "pct_basis": "official_index", "items": [
    {"name": "半導體業", "label": "半導體", "pct": 0.89, "amt": 1500.0}, {"name": "航運業", "label": "航運", "pct": -1.2, "amt": 5.5},
    {"name": "玻璃陶瓷", "label": "玻璃陶瓷", "pct": None, "amt": 40.0}]}}
_RK = {"date": "2026-12-24", "phase": "close", "markets": {}, "sectors_by_market": {"TSE": {"date": "2026-12-24", "phase": "close", "sectors": _SEC, "heat": _HEAT}}}


def _sec(body, dy=_DY, rk=_RK, **k):
    return _run("_x6.m={dy:%s,rk:%s};_x6.twB={v:.14};const X=mpSecs();%s" % (json.dumps(dy), json.dumps(rk), body), **k)


def test_sector_chart_joins_official_change_with_same_day_leaders():
    h = _sec("return [mpSecHtml(X,'pct'),mpSecSay(X),X];")
    assert re.findall(r'class="mp-r" data-s="([^"]+)"', h[0]) == ["半導體業", "航運業"]            # 依漲跌排序；沒有漲跌的不畫
    assert "1 類沒有漲跌" in h[0] and "undefined" not in h[0] and "NaN" not in h[0]
    assert "12/24（四）收盤" in h[1] and "上市上漲類股" in h[1] and "/ 2<" in h[1] and "半導體" in h[1] and "+0.89%" in h[1]
    assert h[2]["off"] and h[2]["items"][0]["up"]["code"] == "9001"


def test_sector_chart_never_mixes_two_days():
    rk = json.loads(json.dumps(_RK))
    rk["sectors_by_market"]["TSE"]["date"] = "2026-12-23"
    x = _sec("return X;", rk=rk)
    assert x["date"] == "2026-12-24" and all(i["up"] is None and not i["s"] for i in x["items"])


def test_sector_amount_view_and_missing_change():
    h = _sec("return mpSecHtml(X,'amt');")
    assert re.findall(r'class="mp-r" data-s="([^"]+)"', h) == ["半導體業", "玻璃陶瓷", "航運業"] and "1,500 億" in h and "5.5 億" in h
    dy = json.loads(json.dumps(_DY))
    dy["sectors"]["pct_basis"] = None
    for i in dy["sectors"]["items"]:
        i["pct"] = None
    x = _sec("return [X.items.length,mpSecSay(X)];", dy=dy, rk={})
    assert x == [0, ""]                                            # 漲跌還沒公布：不畫、頁首也不寫那一句


def test_sector_info_two_taps_to_a_stock_and_backup_label():
    h = _run("_x6.secSel='半導體業';return m6SecInfo({sectors:SS,heat:HH});")
    assert "goToInstrument('9001')" in h and "goToInstrument('9002')" in h and "鉅亨網 備援" in h and "看這一類的全部股票" in h
    n = _run("_x6.secSel='玻璃陶瓷';return m6SecInfo({sectors:SS,heat:HH});")
    assert "不列領漲、領跌" in n and "goToInstrument" not in n


def test_overview_sector_row_keeps_chinese_name():
    """類股名稱是中文，不能走只留英數的 jsA()；改放 data-s，點了用 dataset 取回。"""
    m = _seg("41c-overview-map.js")
    assert 'data-s="${v5E(t.k)}" onclick="moSec(this.dataset.s)"' in m
    assert not any("jsA(" in x for f in ("41a-overview-top.js", "41b-overview-daily.js", "41c-overview-map.js") for x in re.findall(r"(?:moSec|hmPick)\([^)]*\)", _seg(f)))
