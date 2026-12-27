"""K 線操作（12/27）：以游標為準縮放、右側留白、圖例控制台、副圖就地換、隱藏狀態存檔。
位置換算用 Node 跑前端原始碼；實際操作另在本機瀏覽器截圖確認。"""
from tests._appsrc import dashboard_part
from tests.test_kline_indicators_1224 import PREFS, _between, _node, needs_node

D35E = dashboard_part("35e-kline-compare.js")
CHART = dashboard_part("35a-research-v5-chart.js")
VIEW = dashboard_part("35f-kline-view.js")
POS = "var _v5={};const klP=()=>[9,26,52,26];" + _between(D35E, "function v5Mg(n){", "/* ── 疊加比較")


@needs_node
def test_zoom_keeps_the_bar_under_the_cursor():
    out = _node(POS + """const T=1200,R=[];for(const f of [.1,.37,.5,.9])for(const n1 of [20,45,130,400]){const n=66,z=300,A=T-n-z+f*(n+v5Mg(n)),z1=v5ZAt(n1,A,f,T),A1=T-n1-z1+f*(n1+v5Mg(n1));R.push(Math.abs(A-A1));}
      process.stdout.write(JSON.stringify(Math.max(...R)));""")
    assert out <= 0.5 + 1e-9                                             # 最多差半根（一格是整數）


@needs_node
def test_blank_on_the_right_has_limits():
    lo, hi, d, ichi, hid = _node(POS + """const n=66,T=1200,a=v5ZCl(n,-1e9,T),b=v5ZCl(n,1e9,T),d=v5Mg(n);_v5={ovs:['ichi']};const i=v5Mg(n);_v5.vo={x:{ichi:1}};
      process.stdout.write(JSON.stringify([a,b,d,i,v5Mg(n)]));""")
    assert lo == 4 - 35 and hi == 1200 - 66                              # 往右最多半個畫面空白；往左到最舊一根
    assert d == 4 and ichi == 26 and hid == 4                            # 一目的先行帶要 26 格；隱藏後恢復


@needs_node
def test_hidden_lines_are_saved_and_pass_server_check():
    s = _node(PREFS + """const o=KlPrefs.voParse('');o.x={ma60:1,'boll.2':1};const t=KlPrefs.voStr(o);process.stdout.write(JSON.stringify([t,KlPrefs.voParse(t).x,KlPrefs.voParse('xma60').x]));""")
    assert s[1] == {"ma60": 1, "boll.2": 1} and s[2] == {"ma60": 1}
    assert set(s[0]) <= set("0123456789abcdefghijklmnopqrstuvwxyz,|+.")  # 伺服器只收這些字元


def test_blank_area_never_invents_dates():
    xat = _between(CHART, "function v5XAt(", "function v5XHide(")
    assert "bl?'hidden':'visible'" in xat                                # 空白處不顯示日期


def test_legend_and_pane_titles_are_buttons():
    assert 'class="kl-lg${off_' in CHART and "klLgMenu(this)" in CHART and "klSubMenu(this,${j})" in CHART
    m = _between(VIEW, "function klMenu(", "/* 隱藏＝")
    for k in ("'role','menu'", "ArrowDown", "Escape", "v5E(t)"):
        assert k in m, k


def test_replay_title_uses_replay_day_only():
    assert "inf=_v5.rp?{name:inf0.name,code:inf0.code,quote_date:_ra.d,close:_ra.c" in CHART   # 回放時標題不露出之後的價格


def test_points_cannot_be_placed_in_the_blank_area():
    draw = dashboard_part("35d-kline-draw.js")
    assert "bl:Math.floor(x/w)>=R.N" in draw and draw.count("noBl();return;") == 2             # 按下與放開都擋


@needs_node
def test_removed_lines_drop_their_hidden_mark():
    fn = _between(dashboard_part("35-research-v5.js"), "function v5VoFix(", "function v5KlSave(")
    assert _node(fn + "process.stdout.write(JSON.stringify(v5VoFix({ma20:1,ma30:1,boll:1,ichi:1},[5,30],['ma','boll'])));") == {"ma30": 1, "boll": 1}
