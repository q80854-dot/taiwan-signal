"""2026-12-04：持倉卡與狀態標籤的實際渲染（Codex 網站出場線 r2：前端應以渲染輸出覆蓋，不只檢查原始碼字串）。

從 dashboard.html 抽出 posCard、exitNm、h8Draw 內的 stt 與相依小函式，用 node 執行並比對輸出。
本機沒有 node 時略過（CI 有 node）。
"""
import json
import os
import re
import shutil
import subprocess

import pytest

SRC = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard.html"),
           encoding="utf-8").read().replace("\r\n", "\n")


def _line(prefix):
    m = re.search(r"^" + re.escape(prefix) + r".*$", SRC, re.M)
    assert m, prefix
    return m.group(0).strip()


def snippet():
    pc = re.search(r"^function posCard\(p,closed\)\{.*?^\}", SRC, re.S | re.M)
    assert pc
    return "\n".join([_line("const jsA="), _line("const exitNm="), _line("const brkNm="), _line("const escH="), _line("const safe="),
                      _line("const safeN="), _line("const rr=(v,d=2)=>"), _line("  const stt=p=>"), pc.group(0)])


CASES = r"""
const txt=h=>h.replace(/<[^>]+>/g,'');const R=[];const ok=(c,n)=>R.push([!!c,n]);
const base={direction:'buy',code:'0001',name:'測試',entry:100,stop:95,result:'pending',shares:3000};
let h=posCard({...base,exited:true,exit_note:'依日線規則已出場：停損（成交 95）；待盤後結算寫回'},false),t=txt(h);
ok(!/離.{0,4}線/.test(t)&&t.includes('待盤後結算寫回'),'exited card hides line');
t=txt(posCard({...base,exit_line:106,exit_kind:'出場線',cushion_pct:2},false));
ok(t.includes('離出場線')&&!t.includes('出場線線'),'kind 出場線 no double');
t=txt(posCard({...base,exit_line:106,exit_kind:null,cushion_pct:2},false));
ok(t.includes('離出場線')&&!t.includes('離停損線'),'missing kind');
t=txt(posCard({...base,cushion_pct:5},false));
ok(t.includes('離停損線'),'fallback stop');
t=txt(posCard({...base,result:'tp2',exit_line:106,exit_kind:'移動停利',cushion_pct:2,stop_suggest:106,stop_suggest_label:'啟動移動停利',stop_suggest_why:'x'},true));
ok(!/離.{0,6}線/.test(t)&&!t.includes('啟動移動停利'),'closed card');
ok(!posCard({...base,name:'A&B',exit_line:100,exit_kind:'保本',cushion_pct:1},false).includes('&amp;amp;'),'escape once');
ok(txt(posCard({...base,exit_line:100,exit_kind:'保本',cushion_pct:-0.5,breached:false,line_next_day:true},false)).includes('自下一個交易日起適用'),'next day card');
ok(txt(posCard({...base,exit_line:100,exit_kind:'保本',cushion_pct:-5.5,breached:true,locked:true,breach_pct:5.5},false)).includes('一價鎖死'),'locked card');
ok(stt({exit_line:100,exit_kind:'保本',cushion_pct:-0.5,line_next_day:true,breached:false})[0]==='出場線次日起移至保本','next day status');
ok(stt({exit_line:100,exit_kind:'保本',breached:true,locked:true})[0].includes('一價鎖死'),'locked status');
ok(stt({exited:true})[0].includes('已出場待結算'),'exited status');
ok(stt({exit_line:106,exit_kind:'出場線',breached:true})[0]==='⚠ 已觸及出場線待確認','breached 出場線');
// r3：當棒才上移的線次日生效；穿越的是開盤時生效的保本線 → 標籤用 breach_kind，不用新線種類
ok(stt({exit_line:106,exit_kind:'移動停利',breached:true,breach_kind:'保本',breach_line:100})[0]==='⚠ 已觸及保本線待確認','breach kind used');
ok(brkNm({exit_line:106,exit_kind:'移動停利'})==='移動停利'&&brkNm({})==='停損'&&brkNm(null)==='停損','brkNm fallback');
// 獨立終審 B2：結案卡結果標籤中性，不叫停利一
t=txt(posCard({...base,result:'tp1'},true));ok(t.includes('達目標 1')&&!t.includes('停利一'),'closed tp1 neutral');
// 第二次獨立覆核 #2：sl 但整筆費後淨獲利 → 不只寫「停損出場」；虧損的 sl 照舊
t=txt(posCard({...base,result:'sl',pnl_pct:3.6},true));ok(t.includes('停損觸發出場（費後淨獲利）'),'closed sl net profit');
t=txt(posCard({...base,result:'sl',pnl_pct:-5.2},true));ok(t.includes('停損出場')&&!t.includes('淨獲利'),'closed sl loss');
console.log(JSON.stringify(R));
"""


def test_position_card_and_status_render():
    if not shutil.which("node"):
        pytest.skip("本機沒有 node")
    out = subprocess.run(["node", "-e", snippet() + CASES], capture_output=True, text=True, timeout=60, encoding="utf-8")
    res = json.loads(out.stdout)
    bad = [n for okk, n in res if not okk]
    assert len(res) == 17 and not bad, bad
