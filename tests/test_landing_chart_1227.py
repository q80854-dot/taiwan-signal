"""12/27 未登入頁改版：可操作的加權 K 線只用官方日線；功能清單不誇大、不提績效。"""
import json
import pathlib
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

ROOT = pathlib.Path(__file__).resolve().parent.parent
JS = ROOT / "templates/dashboard/37b-landing-chart.js"

_RUN = r"""
const fs=require('fs');const core=fs.readFileSync(process.argv[1].replace('37b-landing-chart','30-core'),'utf8').match(/function kUp\(.*\n/)[0];eval(core+fs.readFileSync(process.argv[1],'utf8')+';globalThis.lpChart=lpChart');
global.window={addEventListener(){},removeEventListener(){}};
const mk=()=>({innerHTML:'',textContent:'',clientWidth:700,ev:{},addEventListener(k,f){this.ev[k]=f;},querySelector(){return mk.g;},querySelectorAll(){return [];}});
mk.g={innerHTML:''};
const el={'#lp-see-c':mk(),'#lp-see-r':mk(),'#lp-see-d':mk()};
const w={isConnected:true,querySelector:q=>el[q]||null,querySelectorAll:()=>[]};
const f=lpChart(w),bars=n=>Array.from({length:n},(_,i)=>({d:new Date(Date.UTC(2026,10,1+i)).toISOString().slice(0,10),o:100+i,h:103+i,l:99+i,c:102+i}));
const out={};
f(null);out.none=el['#lp-see-c'].innerHTML;
f({index:bars(4)});out.few=el['#lp-see-c'].innerHTML;
f({index:[...bars(24),{d:'2026-12-01',o:1,h:null,l:1,c:1},{d:'x"><img>',o:1,h:1,l:1,c:1}]});
out.svg=el['#lp-see-c'].innerHTML;out.read=el['#lp-see-r'].innerHTML;out.src=el['#lp-see-d'].textContent;
const key=k=>el['#lp-see-c'].ev.keydown({key:k,preventDefault(){}});
key('Home');out.first=el['#lp-see-r'].innerHTML;key('ArrowLeft');out.still=el['#lp-see-r'].innerHTML===out.first;
f({index:bars(24),index_stale:true});out.kept=el['#lp-see-r'].innerHTML===out.first;out.stale=el['#lp-see-d'].textContent;
f(null);out.keepOnFail=el['#lp-see-c'].innerHTML.includes('<svg');
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
def test_chart_only_draws_real_bars():
    r = subprocess.run(["node", "-e", _RUN, str(JS)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-1500:]
    o = json.loads(r.stdout)
    assert "暫時無法讀取" in o["none"] and "<svg" not in o["none"]            # 沒資料不畫示意圖
    assert "暫時無法讀取" in o["few"]
    assert o["svg"].count("<rect") == 24 and "<img" not in o["svg"]         # 缺值、日期不合格的不畫
    assert "125.00" in o["read"] and "2026/11/24" in o["read"] and "▲ 1.00（+0.81%）" in o["read"]
    assert "資料到 2026/11/24" in o["src"] and "臺灣證券交易所" in o["src"]
    assert "均線 <b>—</b>" in o["first"] and "<dd class=\"\">—</dd>" in o["first"]   # 第一根沒有前收與均線
    assert o["still"] and o["kept"]                                        # 到底不再往前；重新整理後停在同一天
    assert "上一次取得" in o["stale"] and o["keepOnFail"]


def test_landing_sections_wired():
    w = dashboard_part("37-members-watchlist.js")
    assert 'id="lp-see"' in w and "seeDraw(s)" in w and "seeDraw(null)" in w
    assert 'aria-controls="lp-chk"' in w
    for t in ("ETF 與財經日曆", "自選股的事件於前一個交易日提醒", "僅本人可見", "正式訊號、持倉與績效限站主查看"):   # 12/28：功能清單改成「資料、內容、更新時間」對照表
        assert t in w
    assert "勝率" not in w[w.index("function loginWall"):w.index("async function loadMembersPage")]


def test_public_index_gives_two_months():
    s = (ROOT / "routes/public.py").read_text(encoding="utf-8")
    assert "in _pts][-40:]" in s
