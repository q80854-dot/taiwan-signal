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
        _seg("34c-market-overview-sector.js"), "const W=%s,SS=%s,HH=%s;" % (world, json.dumps(_SEC), json.dumps(_HEAT)),
        "const ROWS=[['加權指數','TW',35662.48,.14,'M0,0',2,'12/24 收盤','TW'],['櫃買指數','TW',277.4,.8,'',2,'12/24 收盤','OTC'],"
        "...(roOnly(W)?[]:[['費城半導體','US',9120.4,1.2,'M0,0',2,'12/23 · 延遲','sox'],['S&P 500','US',7012.3,.4,'',2,'12/23 · 延遲','sp500']])];",
        "console.log(JSON.stringify((()=>{%s})()));" % body])
    return _node(js)


# ── 指數小卡（P1-4） ──
def test_index_tiles_are_buttons_only_when_a_chart_exists():
    h = _run("return m6Strip(ROWS,W);")
    assert re.findall(r'<button type="button" data-k="(\w+)" aria-pressed="(\w+)"', h) == [("TW", "true"), ("sox", "false")]
    assert "走勢準備中" in h and "走勢暫缺" in h                       # 櫃買、這次沒有走勢的指數：不做成按鈕


def test_member_sees_two_plain_tiles_and_no_foreign_index():
    h = _run("_x6.ix='sox';return m6Strip(ROWS,W)+m6XCard(W);", member=True)
    assert "<button" not in h and h.count("x6-v") == 2 and "費城" not in h and 'id="m6-xcard" hidden' in h


def test_selected_index_survives_redraw_and_falls_back_when_missing():
    h = _run("_x6.ix='sox';return [m6Strip(ROWS,W),m6XCard(W)];")
    assert 'data-k="sox" aria-pressed="true"' in h[0] and 'data-k="TW" aria-pressed="false"' in h[0]
    assert "近一個月，延遲" in h[1] and "資料日 12/23" in h[1] and "期間鈕" not in h[1]
    b = _run("_x6.ix='sp500';const s=m6Strip(ROWS,W);return [s,_x6.ix,m6XCard(W)];")
    assert b[1] == "" and 'data-k="TW" aria-pressed="true"' in b[0] and "hidden" in b[2]
    m6 = _seg("34-radar-market.js")
    tick = m6[m6.index("function m6IntraTick("):m6.index("function m6Draw(){")]
    assert "getElementById('m6-intra')" in tick and "_x6.ix" not in tick   # 盤中 15 秒只重畫分時那一塊，不動選中的指數


# ── 導覽、收合（P1-7） ──
def test_nav_targets_exist_and_world_is_owner_only():
    body = _seg("20-body.html")
    nav = body[body.index('id="m6-nav"'):body.index("</nav>", body.index('id="m6-nav"'))]
    ids = re.findall(r'data-to="([\w-]+)"', nav)
    src = _seg("34-radar-market.js") + _seg("34c-market-overview-sector.js")
    assert ids == ["mo-ix", "mo-sector", "mo-rank", "mo-inst", "mo-tx", "mo-world"]
    for i in ids:
        assert f'id="{i}"' in src, i
    assert re.search(r'class="own-only" data-to="mo-world"', nav)
    assert "requestAnimationFrame" not in _seg("34c-market-overview-sector.js")


def test_mobile_folds_details_desktop_shows_all():
    assert _run("return m6More('tx','明細','<p>x</p>');") == "<p>x</p>"
    h = _run("return [m6More('tx','明細','<p>x</p>'),(_x6.more.tx=true,m6More('tx','明細','<p>x</p>')),m6More('w','明細','')];", mobile=True)
    assert "<details" in h[0] and " open" not in h[0] and " open" in h[1] and h[2] == ""
    css = _seg("15j-style-market-overview.html")
    assert "#m6-kcard.k8-slim :is(" in css and "k8-src" not in css[css.index("#m6-kcard.k8-slim"):css.index("{display:none}", css.index("#m6-kcard.k8-slim"))]   # 收合時資料日期與來源仍看得到


# ── 類股（P1-5） ──
def test_sector_map_area_equals_known_share_and_lists_unknown():
    h = _run("return m6SecMap({sectors:SS,heat:HH,vu:3},SS.slice(),360);", mobile=True)
    cells = re.findall(r'data-s="([^"]+)"[^>]*width:([\d.]+)%;height:([\d.]+)%', h)
    area = {s: float(w) * float(t) / 100 for s, w, t in cells}
    assert abs(sum(area.values()) - 100) < 0.05 and abs(area["半導體業"] - 60) < 0.05 and "其他" not in area
    assert "成交量未知：1 類" in h and "3 檔成交量未知" in h and "漲 2% 以上" in h and "height:420px" in h
    assert "平均漲跌 無資料" in h and "undefined" not in h and "NaN" not in h      # 沒有漲跌幅的類股不寫成 0


def test_sector_info_two_taps_to_a_stock_and_backup_label():
    h = _run("_x6.secSel='半導體業';return m6SecInfo({sectors:SS,heat:HH});")
    assert "goToInstrument('9001')" in h and "goToInstrument('9002')" in h and "鉅亨網 備援" in h and "看這一類的全部股票" in h
    n = _run("_x6.secSel='玻璃陶瓷';return m6SecInfo({sectors:SS,heat:HH});")
    assert "不列領漲、領跌" in n and "goToInstrument" not in n


def test_sector_strength_starts_with_index_and_skips_missing():
    h = _run("_x6.twB={v:.14,t:'12/24 收盤'};return m6SecBars({sectors:SS,heat:HH},SS.slice());")
    names = re.findall(r"<span>([^<]+)</span>", h)
    assert names[0] == "加權指數" and names[1:] == ["半導體", "其他", "航運"] and "12/24 收盤" in h
    assert "1 類沒有漲跌幅資料" in h


def test_overview_sector_row_keeps_chinese_name():
    """類股名稱是中文，不能走只留英數的 jsA()；改放 data-s，點了用 dataset 取回。"""
    assert 'data-s="${v5E(t.k)}" onclick="moSec(this.dataset.s)"' in _seg("41b-overview-daily.js") and "moSec('${jsA(" not in _seg("41b-overview-daily.js")
    assert "data-s=\"${v5E(key)}\"" in _seg("41a-overview-top.js")
