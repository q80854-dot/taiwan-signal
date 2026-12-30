"""點數字看出處（12/29）：個股「行情與估值」每一格都帶資料日期與來源；沒有日期就照實說沒有，估算要寫明。"""
import json
import re
import subprocess

from tests._appsrc import dashboard_part


def test_sheet_lists_value_date_source_and_method():
    kit, src = dashboard_part("30a-kit.js"), dashboard_part("35l-stock-sections.js")
    fn = src[src.index("function stSrc("):src.index("/* 月營收：金額在走勢圖")]
    terms = kit[kit.index("const TS_TERMS="):]
    js = "const v5E=s=>String(s).replace(/</g,'&lt;');const tsSheet=(t,h)=>out.push([t,h]);const out=[];" + terms + fn + """
      const _v5={src:[['成交值<small>（估算）</small>','1 億',{d:'2026-12-24',s:'本站估算',h:'收盤價 × 張數'}],['本益比','20',()=>({t:'pe',d:null,s:'臺灣證券交易所'})]]};
      stSrc('0');stSrc('1');stSrc('9');console.log(JSON.stringify(out))"""
    a = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30).stdout)
    assert len(a) == 2 and a[0][0] == "成交值"
    assert "2026/12/24" in a[0][1] and "本站估算" in a[0][1] and "收盤價 × 張數" in a[0][1]
    assert "沒有標示日期" in a[1][1] and "計算方式" not in a[1][1] and "每股一年獲利" in a[1][1]


def test_every_tile_has_a_source():
    s = dashboard_part("35b-research-v5-data.js")
    tiles = s[s.index("_v5.stat=()=>stStatC({"):]
    tiles = tiles[:tiles.index("]]});")]
    for name in ("今天開／高／低", "參考價", "漲停／跌停", "成交值", "本益比", "股價淨值比", "殖利率", "_rgLab"):
        seg = tiles[tiles.index(name):]
        assert re.search(r"\bs:", seg[:900]), name
    assert " title=" not in dashboard_part("35l-stock-sections.js").split("function stStatC(")[1].split("\n")[0]
