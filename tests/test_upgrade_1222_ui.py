"""2026-12-22 站主核准：版面密度（決策項 12）＋策略學習頁統計卡＋顯示上一批新增的研究欄位（前端）。

1. 版面密度：16a 全站質感層加「矮螢幕桌機側欄」media query（1366×768 原本 15 項只看得到 9 項）；
   總覽「今日狀態」卡縮間距、資料狀態沒有延遲項時收成一行（內容與文字不刪）。
2. 策略學習頁統計卡：桌機 4 欄、平板／手機 2 欄；數字千分位；缺值顯示「—」不是 0；卡片下加「不可直接相加」說明；
   推播平台接受率卡文字邏輯不變。
3. 研究欄位：實驗 score75、holm_ref（ci_adj／reject）、holm_reference.note、verdict_raw 與 verdict 不同時標「原判定」；
   模型 log_loss、PR-AUC 與基準並列、champion_target；影子收集紀錄 rej_seen_by_reason 原因分布（舊列 null →「未記錄」）。
   欄位不存在時不顯示該列或顯示「—」，不補 0。
前端函式用 node 的 vm 直接執行分段檔（不經 dashboard.html 產物）。版面高度用瀏覽器實測，不在這裡量。
"""
import json
import re
import shutil
import subprocess

import pytest

from tests._appsrc import dashboard_part

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="需要 node 執行前端程式")

_HARNESS = r"""
const vm=require('vm');
const SRC=%SRC%;
const OWNER=%OWNER%;
const els={};
const mk=id=>({id,innerHTML:'',textContent:'',style:{},hidden:false,dataset:{},
  classList:{toggle(){},add(){},remove(){},contains(){return false;}},addEventListener(){}});
const ctx={console,Math,JSON,Date,Number,String,Array,Object,isFinite,Promise,Intl,setImmediate,
  window:{_curPage:'learning',addEventListener(){}},
  document:{getElementById:id=>els[id]||(els[id]=mk(id)),querySelector:()=>null,querySelectorAll:()=>[],addEventListener(){},
    documentElement:{classList:{contains:c=>c==='is-owner'?OWNER:false}}},
  setTimeout:()=>0,setInterval:()=>0,clearTimeout:()=>{},fetch:()=>new Promise(()=>{}),
  setHtml:(id,h)=>{ctx.document.getElementById(id).innerHTML=h;},setEl:(id,t)=>{ctx.document.getElementById(id).textContent=t;},
  esc2:s=>String(s==null?'':s),escH:s=>String(s==null?'':s),safe:s=>String(s==null?'':s),
  toTaipeiHM:()=>'08:21',go(){}};
vm.createContext(ctx);
vm.runInContext(%PRE%,ctx);
vm.runInContext(SRC,ctx);
const run=s=>vm.runInContext(s,ctx);
const tick=async(n=4)=>{for(let i=0;i<n;i++)await new Promise(r=>setImmediate(r));};
const H=id=>els[id]?els[id].innerHTML:'';
(async()=>{const out={};
%BODY%
process.stdout.write('\n'+JSON.stringify(out));})().catch(e=>{console.error(e&&e.stack||e);process.exit(1);});
"""


# 42 段用到其他分段定義的小工具（30-core 的 _state、34 的 x7Today、41 的 v4oE 等），這裡給最小替身
_PRE_42 = ("let _state=null;const x7Today=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,10);"
           "const v4oE=v=>String(v==null?'':v);const v3Fmt=(v,d)=>v==null?'—':Number(v).toFixed(d||0);")


def _run(part: str, body: str, owner: bool = True):
    src = dashboard_part(part)
    pre = _PRE_42 if part.startswith("42-") else ""
    code = (_HARNESS.replace("%SRC%", json.dumps(src)).replace("%PRE%", json.dumps(pre))
            .replace("%OWNER%", "true" if owner else "false").replace("%BODY%", body))
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout.strip().splitlines()[-1])


def _strip(h: str) -> str:
    return re.sub(r"<[^>]+>", "", h)


# ───────────────────────── 1. 版面密度 ─────────────────────────
def _media_block(css: str, head: str) -> str:
    i = css.index(head)
    j = css.index("{", i)
    depth, k = 0, j
    while True:
        if css[k] == "{":
            depth += 1
        elif css[k] == "}":
            depth -= 1
            if depth == 0:
                return css[j:k + 1]
        k += 1


def test_polish_layer_has_short_desktop_sidebar_media_query():
    css = dashboard_part("16a-style-polish.html")
    assert css.rstrip().endswith("</style>") and dashboard_part("16g-style-owner.html").rstrip().endswith("</head>")   # 12/28：後面多了外框、總覽、個股頁、市場各頁、其餘頁面、站主頁六段
    head = "@media (min-width:1025px) and (max-height:820px) and (pointer:fine)"
    assert head in css                                     # 只在桌機寬度、滑鼠操作、矮視窗時生效（觸控 44px 規則不受影響）
    blk = _media_block(css, head)
    assert re.search(r"\.side \.nav\{height:32px!important", blk)          # 可點區域 32px（不低於 32）
    for m in re.finditer(r"\.nav\{height:(\d+)px", blk):
        assert int(m.group(1)) >= 32
    assert ".side .nav-g{" in blk and ".side .side-scroll{" in blk          # 分組標題、捲動區留白
    # 字級不縮：這段不設任何 font-size（選單 14px、分組標題 11px 沿用全站階梯）
    assert "font-size" not in blk and "font:" not in blk
    assert "min-height" not in css                         # 既有規則：美編層不可設 min-height


def test_attention_card_padding_tightened_in_polish_layer():
    css = dashboard_part("16a-style-polish.html")
    assert "#v4o-attn-card>.o-ch{padding-top:12px}" in css
    assert "#v4o-attn-card>.o-cb{padding-top:8px;padding-bottom:14px}" in css
    # 左右內距維持全站卡片一致（--card-px），不在這裡改
    blk = css[css.index("#v4o-attn-card>.o-ch"):css.index("#v4o-attn-card>.o-cb") + 80]
    assert "padding-left" not in blk and "padding:" not in blk


_ATTN_BODY = r"""
const items=n=>Array.from({length:n},(_,i)=>({name:'項目'+i,status:'ok'}));
const today=run('x7Today()');
const set=(op,fr,tf)=>{ctx.window._v4oOpen=op;
  ctx.window._v4oUnread=0;run('_frLast='+JSON.stringify(fr));ctx.window._v4oTF=tf;ctx.window._v4oScanT='08:20';
  run('v4oAttn()');return H('v4o-attn');};
out.ok=set([], {items:items(14),now:'2026-12-22 14:30:05'}, {state:'done',sent:2,date:today});
out.late=set([], {items:[...items(12),{name:'外資買賣超',status:'late'},{name:'融資',status:'late'}],now:'2026-12-22 14:30:05'}, {state:'done',sent:0,date:today});
out.need=set([{name:'台積電',cushion_pct:2.1},{name:'聯發科',stop_suggest:1,stop_suggest_why:'保護獲利'}], {items:items(3),now:'2026-12-22 14:30:05'}, {state:'pending',date:today});
out.loading=set(undefined,null,null);
"""


@needs_node
def test_attention_card_data_status_collapses_to_one_line_when_nothing_late():
    out = _run("42-today-history.js", _ATTN_BODY, owner=True)
    h = out["ok"]
    t = _strip(h)
    # 內容與文字意義都在：未定案／定案狀態、待辦、資料狀態
    for w in ("今日正式訊號已定案：2 檔", "查看訊號", "你的待辦", "目前沒有需要處理的事", "資料可信狀態",
              "14/14 項資料已是最新", "最後掃描 08:20", "檢查時間 12-22 14:30"):
        assert w in t, (w, t)
    # 沒有延遲項：最新筆數與最後掃描、檢查時間在同一行（同一個 flex 列）
    line = re.search(r'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:0 8px">(.*?)</div>', h, re.S)
    assert line and "已是最新" in line.group(1) and "最後掃描" in line.group(1) and "檢查時間" in line.group(1), h
    assert "尚未更新" not in t
    # 列距縮小、列間不再加分隔線（只改間距）
    assert "padding:2px 0;border:0" in h
    assert 'class="btn sm"' in h


@needs_node
def test_attention_card_late_items_still_listed_line_by_line():
    out = _run("42-today-history.js", _ATTN_BODY, owner=True)
    h, t = out["late"], _strip(out["late"])
    assert "12/14 項資料已是最新" in t and "尚未更新：外資買賣超、融資" in t and "最後掃描 08:20" in t
    line = re.search(r'<div style="display:flex;align-items:center;flex-wrap:wrap;gap:0 8px">(.*?)</div>', h, re.S)
    assert line and "最後掃描" not in line.group(1)        # 有延遲項時時間另起一行，延遲說明不被擠掉
    n = _strip(out["need"])
    assert "台積電 距停損僅 2.1%" in n and "聯發科 可上移停損（保護獲利）" in n
    assert "今天 08:20 定案正式訊號（尚未到時間）" in n
    assert "載入中…" in _strip(out["loading"]) and "資料狀態載入中…" in _strip(out["loading"])


@needs_node
def test_attention_card_member_view_hides_owner_rows():
    out = _run("42-today-history.js", _ATTN_BODY, owner=False)
    t = _strip(out["ok"])
    assert "今日正式訊號" not in t and "查看訊號" not in t          # 方案 B：定案檔數只給站主（不變）
    assert "14/14 項資料已是最新" in t and "資料狀態" in t
    assert "需要處理" not in t                                      # 12/27：會員沒有待辦時只留一行資料狀態，不放空話


# ───────────────────────── 2. 策略學習頁統計卡 ─────────────────────────
def test_learning_kpi_grid_4_cols_desktop_2_cols_narrow_and_note():
    html = dashboard_part("17a-body-pages-tools.html")
    i = html.index('id="lr-progress"')
    tag = html[html.rfind("<div", 0, i):html.index(">", i) + 1]
    assert "grid-template-columns:repeat(4,minmax(0,1fr))" in tag, tag
    assert "auto-fit" not in tag
    nxt = html[html.index(">", i) + 1:html.index(">", i) + 400]
    assert 'id="lr-progress-note"' in nxt and "各數字計數範圍不同（候選、被擋下、對照、追蹤中），不可直接相加" in nxt
    css = dashboard_part("16a-style-polish.html")
    assert re.search(r"@media\(max-width:1024px\)\{html\[data-theme\]:not\(\.force-desktop\) body #lr-progress\.lr-kpg"
                     r"\{grid-template-columns:repeat\(2,minmax\(0,1fr\)\)!important\}\}", css)
    assert "html.force-mobile[data-theme] body #lr-progress.lr-kpg{grid-template-columns:repeat(2,minmax(0,1fr))!important}" in css


_KPI_BODY = r"""
const cards=()=>{const h=H('lr-progress');return [...h.matchAll(/<div class="kpi-label">(.*?)<\/div><div class="kpi-val">(.*?)<\/div><div class="kpi-sub">([\s\S]*?)<\/div><\/div>/g)].map(m=>[m[1],m[2],m[3]]);};
const p={days:42,first:'2026-11-01',candidates:12345,closed_candidates:9876,rejected:1234567,closed_rejected:12000,
  controls:5432,closed_controls:5000,pending:321,unresolved:12,unresolved_breakdown:{nodata:12}};
ctx.adRenderProgress({progress:p},{delivery:{ledger:{accepted:1000,denominator:1200,unknown:100,rejected:100,pending:0,accept_rate:83.3}},
  meta:{total:2345678,feat_bytes:20480000}});
out.full=cards();
ctx.adRenderProgress({progress:{days:3,first:null,candidates:0,closed_candidates:0,rejected:null,closed_rejected:undefined,controls:5,closed_controls:0}},{});
out.missing=cards();
ctx.adRenderProgress({progress:{days:1,candidates:1,closed_candidates:0,rejected:0,closed_rejected:0,controls:0,closed_controls:0,pending:0,unresolved:0}},{meta:{total:0}});
out.zero=cards();
"""


@needs_node
def test_learning_kpi_thousands_separator_and_missing_is_dash_not_zero():
    out = _run("39-learning-positions.js", _KPI_BODY)
    full = {a: (b, c) for a, b, c in out["full"]}
    assert len(out["full"]) == 8
    assert full["候選"] == ("12,345", "已結算 9,876")
    assert full["被擋下"][0] == "1,234,567" and full["被擋下"][1].startswith("已結算 12,000")
    assert full["對照組"] == ("5,432", "已結算 5,000")
    assert full["資料量"] == ("2,345,678", "20,000 KB 特徵")
    assert full["推播平台接受率"][0] == "83.3%"                       # 推播卡文字邏輯不變（不加千分位、不改口徑）
    assert "帳本：接受 1000／1200" in full["推播平台接受率"][1]
    miss = {a: (b, c) for a, b, c in out["missing"]}
    assert miss["資料量"][0] == "—"                                  # o.meta.total 缺 → 「—」，原本顯示 0
    assert miss["被擋下"][0] == "—" and miss["被擋下"][1].startswith("已結算 —")
    assert miss["追蹤中"][0] == "—" and miss["無法結算"][0] == "—"
    assert miss["推播平台接受率"][:2] == ("—", "對帳中")
    assert miss["候選"][0] == "0"                                     # 真的是 0 就照實顯示 0
    zero = {a: (b, c) for a, b, c in out["zero"]}
    assert zero["資料量"][0] == "0" and zero["無法結算"][0] == "0"


# ───────────────────────── 3. 研究欄位 ─────────────────────────
_EXP = {
    "ok": True, "oos_start": "2026-11-13", "note": "純影子評估：不改正式訊號。",
    "holm_reference": {"alpha": 0.05, "method": "Holm 逐步校正", "note": "2026-12-22 起 supported 須通過 Holm 校正"},
    "experiments": [
        {"ok": True, "id": "E01", "name": "弱勢市場不做多",
         "oos": {"verdict": "not_significant_after_holm", "verdict_raw": "supported", "verdict_note": "未通過多重比較校正",
                 "n_kept": 1234, "n_days_baseline": 41, "diff_kept_minus_baseline": 0.12, "diff_ci95": [0.03, 0.21]},
         "holm_ref": {"ci_adj": [-0.01, 0.25], "reject": False, "p_approx": 0.03}},
        {"ok": True, "id": "E03", "type": "blocked_rule", "name": "開放大盤重挫日放空",
         "oos": {"verdict": "insufficient", "verdict_raw": "insufficient", "n_final": 12, "n_days": 3, "avg_r": 0.4,
                 "avg_r_ci95": [None, None],
                 "score75": {"min_score": 75, "n": 4, "n_days": 2, "avg_r": 0.9, "avg_r_ci95": [None, None],
                             "note": "參考欄位：不參與 verdict；叢集 < 5 日時不估。"}},
         "holm_ref": {"ci_adj": [None, None], "reject": False, "p_approx": None}},
        {"ok": True, "id": "E05", "type": "blocked_rule", "name": "恢復週線不偏多的做多",
         "oos": {"verdict": "supported", "n_final": 2400, "n_days": 45, "avg_r": 0.2, "avg_r_ci95": [0.1, 0.3],
                 "score75": {"n": 300, "n_days": 30, "avg_r": 0.25, "avg_r_ci95": [0.05, 0.4]}},
         "holm_ref": {"ci_adj": [0.05, 0.35], "reject": True, "p_approx": 0.001}},
        {"ok": True, "id": "E07", "type": "alt_exit", "name": "出場改為 3 ATR",
         "oos": {"verdict": "brand_new_verdict", "n_pairs": 300, "n_days": 45, "diff": 0.2, "diff_ci95": [0.1, 0.3]}},
    ]}


@needs_node
def test_experiments_render_holm_score75_and_raw_verdict():
    body = "out.h=ctx.lmExpTable(" + json.dumps(_EXP, ensure_ascii=False) + ");"
    h = _run("39-learning-positions.js", body)["h"]
    rows = h.split("<tr>")[2:]
    e01, e03, e05, e07 = (_strip(r) for r in rows)
    # E01：verdict 改判（Holm 後不顯著），旁邊小字標原判定
    assert "Holm 校正後不顯著" in e01 and "原判定：支持" in e01
    assert "1,234（41 日）" in e01 and "[0.03, 0.21]" in e01 and "[-0.01, 0.25]" in e01 and "未通過" in e01
    # E03：原判定與判定相同 → 不標；Holm 無估計值不補區間；score75 n 很小照實顯示、區間「—」、不判定
    assert "樣本不足" in e03 and "原判定" not in e03
    assert "未檢定（無估計值）" in e03
    assert "n 4（2 日）・平均 R 0.9・95% —" in e03
    for bad in ("支持", "不支持", "通過"):
        assert bad not in e03.replace("未通過", "").replace("未檢定", "")
    # E05：Holm 通過、score75 有區間
    assert "支持" in e05 and "原判定" not in e05 and "通過" in e05 and "[0.05, 0.35]" in e05
    assert "n 300（30 日）・平均 R 0.25・95% [0.05, 0.4]" in e05
    # E07：不認得的判定照字面顯示（不上色）；沒有 holm_ref → 「—」；非被擋下型沒有 score75 → 「—」
    assert "brand_new_verdict" in e07
    assert re.search(r"<b>brand_new_verdict</b>", rows[3])
    assert "300（45 日）" in e07
    # 頂層 holm_reference.note 與 score75 說明
    t = _strip(h)
    assert "Holm 校正：2026-12-22 起 supported 須通過 Holm 校正" in t
    assert "分數 ≥ 75 子群：參考欄位：不參與 verdict" in t


@needs_node
def test_experiments_missing_fields_show_dash_not_zero():
    exp = {"ok": True, "experiments": [{"ok": True, "id": "E02", "name": "避免追高", "oos": {}},
                                       {"ok": False, "id": "E99", "reason": "unknown_experiment"}]}
    body = "out.h=ctx.lmExpTable(" + json.dumps(exp, ensure_ascii=False) + ");"
    h = _run("39-learning-positions.js", body)["h"]
    row = _strip(h.split("<tr>")[2])
    assert set(row.replace("E02避免追高", "")) <= set("—（） 日"), row   # 每一格都是「—」
    assert "0" not in row.replace("E02", "")                 # 缺值不補 0
    assert "無法評估（unknown_experiment）" in _strip(h)
    assert "Holm 校正：" not in _strip(h)                    # 沒有 holm_reference 就不顯示該列


_TRAIN = {"ok": True, "n": 1500, "n_eval": 900, "win_base_rate": 33.3, "model_auc": 0.61, "baseline_auc_rule_score": 0.55,
          "auc_lift": 0.06, "brier": 0.21, "eval_method": "dated_purged_walkforward", "top_features": [],
          "log_loss": 0.6312, "pr_auc": 0.4123, "base_pr_auc": 0.3811, "pr_auc_base_rate": 0.3331,
          "champion_target": {"ok": True, "n": 800, "n_eval": 500, "win_base_rate": 40.1, "model_auc": 0.58,
                              "baseline_auc_rule_score": 0.52, "brier": 0.23, "log_loss": 0.66, "pr_auc": 0.45,
                              "pr_auc_base_rate": 0.401}}


def _train_body(payload):
    return ("ctx.lmCall=async()=>(" + json.dumps(payload, ensure_ascii=False) + ");"
            "await ctx.lmTrain();out.h=H('lm-out');")


@needs_node
def test_model_lab_shows_log_loss_and_pr_auc_against_baseline():
    h = _strip(_run("39-learning-positions.js", _train_body(_TRAIN))["h"])
    assert "Log loss 0.6312・PR-AUC 0.4123（基準 0.3331）・規則分數 PR-AUC 0.3811" in h
    assert "PR-AUC 高於基準才代表比隨機猜好" in h
    assert "Champion 目標對照" in h and "樣本 800（評估 500）" in h
    assert "Champion 目標：Log loss 0.66・PR-AUC 0.45（基準 0.401）" in h
    # 缺值 → 「—」；champion_target 資料不足照實寫
    p = dict(_TRAIN, pr_auc=None, champion_target={"ok": False, "reason": "insufficient", "n": 12, "min_samples": 150})
    h = _strip(_run("39-learning-positions.js", _train_body(p))["h"])
    assert "PR-AUC —（基準 0.3331）" in h
    assert "資料不足（12 筆，需 150 筆）" in h


@needs_node
def test_model_lab_old_backend_without_new_fields_shows_nothing_extra():
    p = {k: v for k, v in _TRAIN.items() if k not in ("log_loss", "pr_auc", "base_pr_auc", "pr_auc_base_rate", "champion_target")}
    h = _strip(_run("39-learning-positions.js", _train_body(p))["h"])
    assert "PR-AUC" not in h and "Log loss" not in h and "Champion 目標" not in h
    assert "模型 AUC 0.61" in h


@needs_node
def test_shadow_runs_reject_reason_breakdown():
    runs = [
        {"run_at": "2026-12-22T00:20:00Z", "bar_date": "2026-12-19", "cand_saved": 3, "cand_found": 5, "rej_saved": 9,
         "rej_seen": 1234, "ctrl_saved": 4, "res_closed": 1, "res_updated": 2, "secs_total": 3.2, "errors": None,
         "rej_seen_by_reason": json.dumps({"adx_low": 34, "gate_bearish_long": 1200})},
        {"run_at": "2026-12-20T00:20:00Z", "bar_date": "2026-12-18", "cand_saved": 1, "cand_found": 1, "rej_saved": 0,
         "rej_seen": 5, "ctrl_saved": 0, "res_closed": 0, "res_updated": 0, "secs_total": 1, "errors": None,
         "rej_seen_by_reason": None},
        {"run_at": "2026-12-19T00:20:00Z", "bar_date": "2026-12-17", "cand_saved": 1, "cand_found": 1, "rej_saved": 0,
         "rej_seen": 0, "ctrl_saved": 0, "res_closed": 0, "res_updated": 0, "secs_total": 1, "errors": None},
        {"run_at": "2026-12-21T00:20:00Z", "bar_date": "2026-12-19", "cand_saved": 1, "cand_found": 1, "rej_saved": 0,
         "rej_seen": 0, "ctrl_saved": 0, "res_closed": 0, "res_updated": 0, "secs_total": 1, "errors": None,
         "rej_seen_by_reason": {"market_stop": 2}},
    ]
    body = ("ctx.AD_KIND={};ctx.adRenderShadow(" + json.dumps({"runs": runs}, ensure_ascii=False) + ");"
            "out.h=H('ad-runs');")
    h = _run("39-learning-positions.js", body)["h"]
    r1, r2, r3, r4 = h.split("<tr>")[1:]
    assert "<details" in r1 and "原因分布（2 類）" in r1
    assert r1.index("gate_bearish_long") < r1.index("adx_low")         # 依筆數由多到少
    assert "<b>1,200</b>" in r1 and "<b>34</b>" in r1
    assert "原因分布：未記錄" in _strip(r2)                              # 舊列 null
    assert "原因分布" not in r3                                          # 欄位不存在（舊後端）：不顯示
    assert "market_stop" in r4 and "<b>2</b>" in r4                     # 物件也接受


def test_learning_part_has_no_error_suffix_string():
    # tests/test_lm_audit_1220_ui.py 的規定：39 檔不可出現 _error 字串
    assert "_error" not in dashboard_part("39-learning-positions.js")


def test_experiments_button_in_model_lab():
    html = dashboard_part("17a-body-pages-tools.html")
    i = html.index('data-g="model"')
    assert 'onclick="lmExperiments()"' in html[i:html.index('id="lm-out"', i)]
