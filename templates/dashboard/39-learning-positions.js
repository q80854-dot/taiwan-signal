// ── 勝率模型實驗室（Phase 2，2026-11-04）：訓練/評估、多模型競賽、版本排行、決策解釋 ──
function lmFmt(v,u){return v===null||v===undefined?'—':v+(u||'');}
/* ★ 2026-12-22 研究欄位顯示（上一批後端新增的欄位）：缺值或欄位不存在一律「—」或不顯示該列，不補 0、不補假值 */
function lmN(v){return v===null||v===undefined||v===''||!isFinite(+v)?'—':(+v).toLocaleString('zh-TW');}
function lmCI(a){return Array.isArray(a)&&a.length===2&&a[0]!=null&&a[1]!=null?'['+a[0]+', '+a[1]+']':'—';}
/* PR-AUC 只有和基準（驗證段正例比例＝隨機猜的水準）比較才有意義，所以一定並列基準 */
function lmPR(o){return 'PR-AUC '+lmFmt(o&&o.pr_auc)+'（基準 '+lmFmt(o&&o.pr_auc_base_rate)+'）';}
function lmProbRow(o,pre){
  if(!o||!['log_loss','pr_auc','pr_auc_base_rate','base_pr_auc'].some(k=>k in o))return '';   /* 舊後端沒有這些欄位：整列不顯示 */
  return '<div>'+(pre||'')+'Log loss '+lmFmt(o.log_loss)+'・'+lmPR(o)+('base_pr_auc' in o?'・規則分數 PR-AUC '+lmFmt(o.base_pr_auc):'')+'</div>';
}
async function lmCall(url,post){
  const el=document.getElementById('lm-out');if(el)el.innerHTML='<div class="empty">計算中…</div>';
  try{
    const r=await fetch(url,{method:post?'POST':'GET',cache:'no-store',headers:{'X-TS':'1'}});
    if(r.status===401){adAuthed=false;adGate('login','登入已逾時，請重新登入。');return null;}
    if(r.status===405)throw new Error('頁面已更新，請重新整理後再試');
    const d=await r.json().catch(()=>null);
    if(!d)throw new Error('伺服器沒有正常回應（'+r.status+'），請稍後再試');
    if(d.error||!r.ok)throw new Error(d.error||'伺服器沒有正常回應（'+r.status+'），請稍後再試');
    return d;
  }catch(e){if(el)el.innerHTML='<div class="empty">失敗：'+esc2(e.message)+'</div>';return null;}
}
async function lmTrain(){
  const d=await lmCall('/api/learning/train',1);if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok){el.innerHTML='<div class="empty">資料不足（'+lmFmt(d.n)+' 筆，需 '+lmFmt(d.min_samples)+' 筆）</div>';return;}
  el.innerHTML='<div>樣本 '+d.n+'（評估 '+lmFmt(d.n_eval)+'）・基準勝率 '+lmFmt(d.win_base_rate,'%')+'</div>'
    +'<div>模型 AUC <b>'+lmFmt(d.model_auc)+'</b>／規則基準 '+lmFmt(d.baseline_auc_rule_score)+'（提升 '+lmFmt(d.auc_lift)+'）・Brier '+lmFmt(d.brier)+'</div>'
    +(d.auc_pairing?'<div style="color:var(--t3)">提升只在模型與規則都有值的樣本上算：配對 '+lmFmt(d.auc_pairing.n_paired)+' 筆（規則缺值 '+(d.auc_pairing.rule_missing_rate==null?'—':Math.round(d.auc_pairing.rule_missing_rate*1000)/10+'%')+'、勝 '+lmFmt(d.auc_pairing.paired_pos)+'／負 '+lmFmt(d.auc_pairing.paired_neg)+'）；只有單一類別時顯示「—」</div>':'')
    +lmProbRow(d)
    +(lmProbRow(d)?'<div style="color:var(--t3)">Log loss 越低越好；PR-AUC 高於基準才代表比隨機猜好。兩者只供參考，不進採用閘門。</div>':'')
    +lmChampTarget(d.champion_target)
    +'<div style="color:var(--t3);margin-top:4px">評估方式：'+(d.eval_method==='dated_purged_walkforward'?'日期感知 purged walk-forward（按決策日切分＋標籤成熟 purge，主口徑，2026-11-12 切換）':'時間序列 walk-forward（按筆數；dated 口徑不可用時的誠實退回）')+'</div>'
    +(d.legacy_count_based?'<div style="color:var(--t3)">舊按筆數口徑對照：AUC '+lmFmt(d.legacy_count_based.model_auc)+'・Brier '+lmFmt(d.legacy_count_based.brier)+'（審查 M01 指出的洩漏口徑，僅供對照）</div>':'')
    +(d.dated_note&&d.eval_method!=='dated_purged_walkforward'?'<div style="color:var(--t3)">'+safe(d.dated_note)+'</div>':'')
    +(d.persist_skipped?'<div style="color:var(--t3)">'+safe(d.persist_skipped)+'</div>':d.persisted===false?'<div style="color:var(--t3)">模型沒有寫入（寫入失敗，詳見伺服器紀錄）</div>':'')
    +'<div style="margin-top:6px">重要特徵：'+(d.top_features||[]).slice(0,8).map(f=>safe(f.feature)+'('+f.weight+')').join('、')+'</div>';
}
/* champion_target：同一套評估協定、換成正式出場（Champion 分批淨 R）標籤的對照；樣本不足照實寫 */
function lmChampTarget(c){
  if(!c)return '';
  const h='<div style="margin-top:6px"><b>Champion 目標對照</b>（正式出場規則的標籤，只評估、不落地）：';
  if(!c.ok)return h+(c.reason==='error'?'計算失敗，詳見伺服器紀錄':'資料不足（'+lmN(c.n)+' 筆'+(c.min_samples!=null?'，需 '+lmN(c.min_samples)+' 筆':'')+'）')+'</div>';
  return h+'樣本 '+lmN(c.n)+'（評估 '+lmN(c.n_eval)+'）・基準勝率 '+lmFmt(c.win_base_rate,'%')+'・模型 AUC '+lmFmt(c.model_auc)+'／規則基準 '+lmFmt(c.baseline_auc_rule_score)+'・Brier '+lmFmt(c.brier)+'</div>'
    +lmProbRow(c,'Champion 目標：');
}
/* ★ 2026-12-22 預登錄實驗報告（/api/learning/experiments）：樣本外判定、Holm 校正、分數 ≥ 75 子群 */
const LM_VERDICT={supported:['支持','var(--c-ok,var(--ok))'],not_supported:['不支持','var(--t2)'],inconclusive:['尚無法判定','var(--t2)'],
  insufficient:['樣本不足','var(--t3)'],exploratory_only:['探索期','var(--t3)'],fragile:['不穩健（二維拔靴不成立）','var(--c-warn,var(--warn))'],
  tail_dependent:['靠少數極端值','var(--c-warn,var(--warn))'],not_significant_after_holm:['Holm 校正後不顯著','var(--c-warn,var(--warn))']};
/* 不認得的判定值照字面顯示、不上色（不猜意義） */
function lmVText(v){return v==null||v===''?'—':LM_VERDICT[v]?LM_VERDICT[v][0]:safe(v);}
function lmVerdict(o){
  const v=o&&o.verdict;if(v==null||v==='')return '—';
  const x=LM_VERDICT[v];let h=x?`<b style="color:${x[1]}">${x[0]}</b>`:`<b>${safe(v)}</b>`;
  if(o.verdict_raw!=null&&o.verdict_raw!==''&&o.verdict_raw!==v)h+=`<div style="font-size:12px;color:var(--t3)">原判定：${lmVText(o.verdict_raw)}</div>`;
  return h;
}
function lmExpPrimary(ev,o){   /* 各類實驗樣本外的主要終點（與後端 _primary_oos 同一組數字） */
  if(ev.type==='blocked_rule')return {est:o.avg_r,ci:o.avg_r_ci95,n:o.n_final,days:o.n_days};
  if(ev.type==='alt_exit')return {est:o.diff,ci:o.diff_ci95,n:o.n_pairs,days:o.n_days};
  return {est:o.diff_kept_minus_baseline,ci:o.diff_ci95,n:o.n_kept,days:o.n_days_baseline};
}
function lmHolm(h){
  if(!h)return ['—','—'];
  const pass=h.p_approx==null?'未檢定（無估計值）':h.reject===true?'<b style="color:var(--c-ok,var(--ok))">通過</b>':h.reject===false?'未通過':'—';
  return [lmCI(h.ci_adj),pass];
}
function lmS75(s){   /* n 很小時照實顯示、不判定；區間後端不估（叢集 < 5 日）時顯示「—」 */
  if(!s)return '—';
  return 'n '+lmN(s.n)+'（'+lmN(s.n_days)+' 日）・平均 R '+lmFmt(s.avg_r)+'・95% '+lmCI(s.avg_r_ci95);
}
function lmExpTable(d){
  const ex=d.experiments||[];
  if(!ex.length)return '<div class="empty">尚無登錄的實驗</div>';
  const rows=ex.map(ev=>{
    if(!ev.ok)return '<tr><td>'+safe(ev.id||'—')+'</td><td colspan="8" style="color:var(--t3)">無法評估（'+safe(ev.reason||'原因不明')+'）</td></tr>';
    const o=ev.oos||{},pr=lmExpPrimary(ev,o),hm=lmHolm(ev.holm_ref);
    return '<tr><td>'+safe(ev.id)+'</td><td style="white-space:normal;min-width:180px">'+safe(ev.name||'')
      +(o.verdict_note?'<div style="font-size:12px;color:var(--t3)">'+safe(o.verdict_note)+'</div>':'')+'</td>'
      +'<td style="white-space:normal;min-width:120px">'+lmVerdict(o)+'</td><td>'+lmN(pr.n)+'（'+lmN(pr.days)+' 日）</td>'
      +'<td>'+lmFmt(pr.est)+'</td><td>'+lmCI(pr.ci)+'</td><td>'+hm[0]+'</td><td>'+hm[1]+'</td>'
      +'<td style="white-space:normal;min-width:150px">'+(ev.type==='blocked_rule'?lmS75(o.score75):'—')+'</td></tr>';
  }).join('');
  const hr=d.holm_reference||{};
  const s75=(ex.find(e=>e.oos&&e.oos.score75&&e.oos.score75.note)||{}).oos;
  return '<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>編號</th><th>實驗</th><th>樣本外判定</th><th>樣本（日數）</th><th>估計值</th><th>95% 區間</th><th>Holm 校正後區間</th><th>Holm</th><th>分數 ≥ 75 子群</th></tr></thead><tbody>'+rows+'</tbody></table></div>'
    +(hr.note?'<div style="color:var(--t3);margin-top:6px">Holm 校正：'+safe(hr.note)+(hr.method?'（'+safe(hr.method)+'）':'')+'</div>':'')
    +(s75?'<div style="color:var(--t3);margin-top:4px">分數 ≥ 75 子群：'+safe(s75.score75.note)+'</div>':'')
    +(d.note?'<div style="color:var(--t3);margin-top:4px">'+safe(d.note)+'</div>':'');
}
async function lmExperiments(){
  const d=await lmCall('/api/learning/experiments');if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok){el.innerHTML='<div class="empty">實驗報告暫時無法產生</div>';return;}
  el.innerHTML='<div style="margin-bottom:6px">預登錄實驗（樣本外起點 '+safe(d.oos_start||'—')+'；只評估、不改正式訊號、不自動採用）</div>'+lmExpTable(d);
}
async function lmCompete(){
  const d=await lmCall('/api/learning/compete',1);if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok){el.innerHTML='<div class="empty">資料不足</div>';return;}
  el.innerHTML='<div style="margin-bottom:6px">多模型競賽（樣本 '+d.n+'、評估 '+lmFmt(d.n_eval)+'、規則基準 AUC '+lmFmt(d.baseline_auc_rule_score)+'）</div>'
    +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>#</th><th>模型</th><th>AUC</th><th>vs 基準</th><th>Brier</th><th>特徵數</th></tr></thead><tbody>'
    +d.entries.map(e=>'<tr><td>'+e.rank+'</td><td>'+safe(e.label)+'</td><td><b>'+lmFmt(e.model_auc)+'</b></td><td>'+lmFmt(e.auc_lift)+'</td><td>'+lmFmt(e.brier)+'</td><td>'+lmFmt(e.n_features)+'</td></tr>').join('')
    +'</tbody></table></div><div style="color:var(--t3);margin-top:6px">只比較、不自動晉升；是否採用由你決定。</div>';
}
async function lmModels(){
  const d=await lmCall('/api/learning/models');if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok||!d.count){el.innerHTML='<div class="empty">尚無已訓練版本（先按「訓練＋評估」）</div>';return;}
  el.innerHTML='<div style="margin-bottom:6px">模型版本排行（依 AUC，共 '+d.count+' 版）</div>'
    +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>版本</th><th>時間</th><th>樣本</th><th>AUC</th><th>vs 基準</th><th>Brier</th></tr></thead><tbody>'
    +d.leaderboard.map(v=>'<tr><td>v'+lmFmt(v.version)+'</td><td>'+adAgo(v.trained_at)+'</td><td>'+lmFmt(v.n)+'</td><td><b>'+lmFmt(v.model_auc)+'</b></td><td>'+lmFmt(v.auc_lift)+'</td><td>'+lmFmt(v.brier)+'</td></tr>').join('')
    +'</tbody></table></div>';
}
async function lmChallengers(){
  const d=await lmCall('/api/learning/challengers');if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok){el.innerHTML='<div class="empty">資料不足（'+lmFmt(d.n)+' 筆，需 '+lmFmt(d.min_samples)+' 筆）</div>';return;}
  const m=d.m03||{};
  const champ=d.champion?('現任 champion：'+safe(d.champion.label||'')+'（封存段 AUC '+lmFmt(d.champion.holdout_auc)+'）'):'目前尚無 champion';
  let html='';
  if(d.protocol_default==='m03_inner_dev_sealed_once'&&m.ok){
    // ★ 2026-11-12 M03 協定切換（使用者核准）：內層 dev 折選模、封存段只評一次
    const sl=m.sealed_once||{};
    const srow=(nm,s)=>s?('<tr><td>'+nm+'</td><td><b>'+lmFmt(s.auc)+'</b></td><td>'+lmFmt(s.brier)+'</td><td>'+lmFmt(s.sel_net_r)+'（n='+lmFmt(s.sel_n)+'）</td><td>'+lmFmt(s.n_train)+'</td></tr>')
      :('<tr><td>'+nm+'</td><td colspan="4" style="color:var(--t3)">無（誠實缺值，不以舊期間數字冒充）</td></tr>');
    html='<div style="margin-bottom:6px">挑戰者評估——M03 協定（內層 dev 折選模；樣本 '+d.n+'，dev '+lmFmt(d.dev_n)+' 筆／封存 '+lmFmt(d.n_holdout)+' 筆・'+lmFmt(d.holdout_days)+' 交易日）</div>'
      +'<div style="color:var(--t3);margin-bottom:6px">'+champ+'</div>'
      +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>#</th><th>模型（dev 段選模）</th><th>dev AUC</th><th>dev Brier</th><th>評估數</th></tr></thead><tbody>'
      +d.entries.map(e=>'<tr><td>'+e.rank+'</td><td>'+safe(e.label||'')+(e.id===m.selected_id?' <b>（選中）</b>':'')+'</td><td><b>'+lmFmt(e.dev_auc)+'</b></td><td>'+lmFmt(e.dev_brier)+'</td><td>'+lmFmt(e.dev_n_eval)+'</td></tr>').join('')
      +'</tbody></table></div>'
      +'<div style="margin:8px 0 4px">封存段比較：本輪只比較入選者與對照（規則基準、現任同批重評），這段資料過去已查看，不是從未看過的資料</div>'
      +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th></th><th>AUC</th><th>Brier</th><th>選中淨R</th><th>訓練數</th></tr></thead><tbody>'
      +srow('選中者',sl.selected)+srow('規則基準',sl.baseline_rule)+srow('現任 champion（同批）',sl.champion_same_batch)
      +'</tbody></table></div>'
      +'<div style="color:var(--t3);margin-top:6px">'+safe(m.holdout_note||'')+'（累計查看 '+lmFmt(m.attempts)+' 次'+(m.disclosure&&m.disclosure.recorded?'、涵蓋 '+lmFmt(m.disclosure.n_versions)+' 個資料版本、本版本第 '+lmFmt(m.disclosure.this_version_views)+' 次':'；本次查看紀錄未寫入'+(m.disclosure&&m.disclosure.reason?'：'+safe(m.disclosure.reason):''))+'）</div>'
      +(d.legacy_holdout_ranked&&d.legacy_holdout_ranked.entries&&d.legacy_holdout_ranked.entries.length?'<div style="color:var(--t3);margin-top:4px">舊口徑對照（holdout 排名＝選模與評估同批，審查 M03 指出的缺陷）：第一名 '+safe((d.legacy_holdout_ranked.entries[0]||{}).label||'')+'・holdout AUC '+lmFmt((d.legacy_holdout_ranked.entries[0]||{}).holdout_auc)+'</div>':'');
  }else{
    html='<div style="margin-bottom:6px">半自動挑戰者（M03 協定不可用'+(m.reason||m.error?('：'+safe(m.reason||m.error)):'')+'，誠實退回舊 holdout 排名口徑；樣本 '+d.n+'，holdout '+lmFmt(d.n_holdout)+' 筆／'+lmFmt(d.holdout_days)+' 交易日，規則基準 holdout AUC '+lmFmt(d.baseline_holdout_auc)+'）</div>'
      +'<div style="color:var(--t3);margin-bottom:6px">'+champ+'</div>'
      +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>#</th><th>模型</th><th>holdout AUC</th><th>dev AUC</th><th>Brier</th><th>特徵</th></tr></thead><tbody>'
      +d.entries.map(e=>'<tr><td>'+e.rank+'</td><td>'+safe(e.label||'')+'</td><td><b>'+lmFmt(e.holdout_auc)+'</b></td><td>'+lmFmt(e.dev_auc)+'</td><td>'+lmFmt(e.holdout_brier)+'</td><td>'+lmFmt(e.n_features)+'</td></tr>').join('')
      +'</tbody></table></div>';
  }
  const rec=d.recommendation||{};
  /* 12/20 審查 M01/M04/M05：只有主要協定成功、後端明說可採用、且帶評估編號時才給採用鍵；其他情況只顯示診斷與原因 */
  const canPromote=d.protocol_default==='m03_inner_dev_sealed_once'&&m.ok&&d.promotable===true&&!!rec.promote&&!!d.evaluation_id;
  const blocks=(d.block_reasons||[]).length?'<div style="margin-top:4px;color:var(--t3)">不可採用的原因：'+(d.block_reasons||[]).map(x=>safe(x)).join('；')+'</div>':'';
  if(!d.gates_ok){html+='<div class="empty" style="margin-top:8px">⚠️ '+safe(rec.reason||'資料不足')+'</div>';}
  else if(canPromote){const e=d.entries.find(x=>x.id===rec.promote)||{};html+='<div style="margin-top:8px">建議：'+safe(rec.reason||'')+'</div><button class="btn" style="margin-top:6px" onclick="lmPromote(\''+safe(rec.promote)+'\',\''+safe(d.evaluation_id)+'\')">採用「'+safe(e.label||'')+'」為 champion</button>';}
  else{html+='<div style="margin-top:8px;color:var(--t3)">'+safe(rec.reason||'')+'</div>'+blocks;}
  html+='<div style="color:var(--t3);margin-top:6px">champion 僅供 shadow 平行記錄（model_prob）與解釋，不影響即時訊號；採用與否由你決定。</div>';
  el.innerHTML=html;
}
async function lmPromote(cid,evid){
  /* 12/20 UI 稽核：一鍵生效、可連點 → 加忙碌鎖 */
  if(window._lmBusy)return;window._lmBusy=1;try{await lmPromote0(cid,evid);}finally{window._lmBusy=0;}
}
async function lmPromote0(cid,evid){
  const el=document.getElementById('lm-out');
  try{
    /* 12/20 審查 M05：帶上看過的那份評估編號；後端重算不一致回 409，要求重新評估、不靜默套用新樣本 */
    const r=await fetch('/api/learning/promote',{method:'POST',headers:{'X-TS':'1','Content-Type':'application/json'},body:JSON.stringify({config_id:cid,evaluation_id:evid})});
    if(r.status===401){adAuthed=false;adGate('login','登入已逾時，請重新登入。');return;}
    const d=await r.json();
    if(r.status===409){el.innerHTML='<div class="empty">'+(d.code==='busy'?'另一個採用動作正在進行，請稍候再按「挑戰者評估」看結果。':'評估之後資料或現任模型已變動，這份評估已過期；請重新按「挑戰者評估」再決定。')+'</div>';return;}
    if(!d.ok){el.innerHTML='<div class="empty">採用未成功：'+esc2(d.reason||d.error||'')+'</div>';return;}
    el.innerHTML='<div style="color:var(--up)">✅ 已採用：'+safe(d.champion.label||'')+'（封存段 AUC '+lmFmt(d.champion.holdout_auc)+(d.champion.metric_note?'・'+safe(d.champion.metric_note):'')+'）。此模型僅供 shadow 平行記錄與解釋，不影響即時訊號。</div>';
  }catch(e){el.innerHTML='<div class="empty">採用失敗：'+esc2(e.message)+'</div>';}
}
async function lmExplain(){
  const d=await lmCall('/api/learning/explain');if(!d)return;const el=document.getElementById('lm-out');
  if(!d.ok){el.innerHTML='<div class="empty">'+(d.reason==='no_model'?'尚無模型，請先訓練':d.reason==='no_signal'?'尚無 shadow 訊號':'無法解釋')+'</div>';return;}
  el.innerHTML='<div>最新訊號：'+safe(d.code)+' '+safe(d.name||'')+'（'+safe(d.direction)+'，'+safe(d.bar_date)+'）規則分數 '+lmFmt(d.rule_score)+'</div>'
    +'<div>模型預測勝率 <b>'+Math.round((d.prob||0)*100)+'%</b></div>'
    +'<div style="margin-top:6px">各特徵貢獻（正＝推升勝率、負＝拉低）：</div>'
    +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>特徵</th><th>數值</th><th>貢獻</th></tr></thead><tbody>'
    +(d.contributions||[]).slice(0,10).map(c=>'<tr><td>'+safe(c.feature)+'</td><td>'+lmFmt(c.value)+'</td><td style="color:'+((c.contribution||0)>=0?'var(--up)':'var(--down)')+'">'+lmFmt(c.contribution)+'</td></tr>').join('')
    +'</tbody></table></div>';
}
function adAgo(iso){if(!iso)return '—';const d=new Date(iso);return isNaN(d)?'—':d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});}
// ★ 2026-11-11 P1-D：策略學習分組導覽與長表精簡——純版面切換；分組/展開狀態存在 DOM class，
//   自動刷新只重寫各 id 內容、不會重置（鐵律 4）。長表預設夾 340px 可捲動（完整資訊仍可達），
//   超出時出現「展開全部」鈕。
function lrnNav(g,btn){
  document.querySelectorAll('#ad-main .lrn-g').forEach(e=>e.classList.toggle('lrn-hide',g!=='all'&&e.dataset.g!==g));
  document.querySelectorAll('#lrn-nav .tab').forEach(b=>b.classList.toggle('on',b===btn));
  window._lrnG=g;
  try{lrnClampSync();}catch(e){}   // 隱藏時量不到高度——切換顯示後重算展開鈕
}
function lrnMore(b){
  const c=b.previousElementSibling;if(!c||!c.classList.contains('lrn-clamp'))return;
  const open=c.classList.toggle('open');
  b.textContent=open?'收合':(b.dataset.txt||'展開全部');
}
function lrnClampSync(){
  document.querySelectorAll('#ad-main .lrn-clamp').forEach(c=>{
    const b=c.nextElementSibling;if(!b||!b.classList.contains('lrn-more'))return;
    if(!b.dataset.txt)b.dataset.txt=b.textContent;
    b.hidden=!c.classList.contains('open')&&c.scrollHeight<=c.clientHeight+4;
  });
}
/* 12/21 E13：策略學習頁原本用 Promise.all 等 /api/learning（完整重算約 40 秒）與 /api/admin/shadow 都回來才顯示 #ad-main，
   首次只看到標題。改成：立刻顯示、各區先放「讀取中」，兩支 API 各自回來各自渲染；任一失敗只有該區顯示錯誤與重試鍵。
   /api/learning 背景重算中（503 load_pending）每 5 秒自動再試，最多 12 次，只在目前仍是策略學習頁時（同 fetchHealth）。
   進度 KPI 同時用到兩支的資料，兩支都到了才畫（不拿 0 或空值頂替）。 */
var _lrn={d:null,o:null,dErr:'',oErr:'',gen:0};
const LRN_D_IDS=[['lr-edge',0],['lr-groups',13],['lr-mc',0],['lr-monthly',5],['lr-rules',6],['lr-find',0],['lr-dims',0]];
const LRN_O_IDS=[['ad-runs',8],['ad-days',4],['ad-cov',0],['ad-recent',8]];
const LRN_RETRY_MAX=12,LRN_RETRY_MS=5000;
function lrnFill(ids,first,rest){
  ids.forEach(([id,n],i)=>{const e=document.getElementById(id);if(!e)return;const m=i?(rest==null?first:rest):first;
    e.innerHTML=n?`<tr><td colspan="${n}" style="text-align:center;padding:16px;color:var(--t3);white-space:normal">${m}</td></tr>`:`<div class="empty" role="status">${m}</div>`;});
}
const lrnOnPage=()=>!window._curPage||window._curPage==='learning';
function lrn401(){adAuthed=false;adAfter=fetchLearning;adGate('login','登入已逾時，請重新登入。');}
function lrnBtn(w){return `<button class="btn sm" type="button" onclick="lrnRetry('${w}')">重試</button>`;}
function lrnProgress(){
  if(_lrn.d&&_lrn.o){try{adRenderProgress(_lrn.d,_lrn.o);}catch(e){setHtml('lr-progress','<div class="empty" style="grid-column:1/-1">進度統計顯示失敗：'+esc2(e.message)+'</div>');}return;}
  const why=(!_lrn.d&&_lrn.dErr)?'策略學習統計':(!_lrn.o&&_lrn.oErr)?'收集紀錄':'';
  setHtml('lr-progress',`<div class="empty" role="status" style="grid-column:1/-1">${why?`進度統計要等${why}讀到才能顯示（該區讀取失敗，見下方）`:'進度統計讀取中…'}</div>`);
}
async function lrnGet(url){   /* 回 {r,j} 或 {err}；401 由呼叫端處理 */
  try{const r=await fetch(url,{cache:'no-store'});let j=null;try{j=await r.json();}catch(e){}return {r,j};}
  catch(e){return {r:null,j:null,err:'連線失敗：'+((e&&e.message)||'網路錯誤')};}
}
function lrnErrOf(x){
  if(x.err)return x.err;
  const r=x.r,j=x.j;
  if(!j)return `HTTP ${r?r.status:'?'}（回應不是 JSON）`;
  if(j.code==='load_pending')return '背景仍在讀取，請稍後按重試';
  if(j.error)return String(j.error);
  return r&&!r.ok?'HTTP '+r.status:'';
}
async function lrnLoadLearning(rt,g){
  rt=rt|0;if(g==null)g=_lrn.gen;
  const x=await lrnGet('/api/learning');
  if(g!==_lrn.gen)return;   // 期間又重新進入本頁：交給新的那一輪
  if(x.r&&x.r.status===401){lrn401();return;}
  if(x.j&&x.j.code==='load_pending'&&rt<LRN_RETRY_MAX){
    const m=`策略學習統計背景計算中（完整重算約 40 秒），每 ${LRN_RETRY_MS/1000} 秒自動再試（第 ${rt+1}/${LRN_RETRY_MAX} 次）…`;
    if(_lrn.d)setEl('ad-stamp','資料更新 '+_lrn.d.generated_at+'（台北）・'+m);
    else{lrnFill(LRN_D_IDS,m,'讀取中…');setEl('ad-stamp','策略學習統計讀取中…');}
    setTimeout(()=>{if(g===_lrn.gen&&lrnOnPage())lrnLoadLearning(rt+1,g);},LRN_RETRY_MS);
    return;
  }
  let e=lrnErrOf(x);
  if(x.j&&x.j.code==='load_pending')e=`背景計算超過 ${LRN_RETRY_MAX*LRN_RETRY_MS/1000} 秒仍未完成，請稍後按重試`;
  if(e){
    _lrn.dErr=e;
    if(_lrn.d)setHtml('ad-stamp',esc2('資料更新 '+_lrn.d.generated_at+'（台北）・本次更新失敗：'+e+'（以下為先前載入的結果）')+' '+lrnBtn('d'));
    else{lrnFill(LRN_D_IDS,'策略學習統計載入失敗：'+esc2(e)+' '+lrnBtn('d'),'未取得（見上方錯誤）');setEl('ad-stamp','策略學習統計載入失敗');}
    lrnProgress();return;
  }
  _lrn.d=x.j;_lrn.dErr='';adAuthed=true;
  try{_rcDraw();}catch(e3){}
  try{adRenderLearning(x.j);}catch(ex){setHtml('lr-find','<div class="empty">顯示失敗：'+esc2(ex.message)+'</div>');}
  lrnProgress();
  try{lrnClampSync();}catch(e2){}
}
async function lrnLoadShadow(g){
  if(g==null)g=_lrn.gen;
  const x=await lrnGet('/api/admin/shadow');
  if(g!==_lrn.gen)return;
  if(x.r&&x.r.status===401){lrn401();return;}
  const e=lrnErrOf(x);
  if(e){
    _lrn.oErr=e;
    if(_lrn.o)setHtml('ad-alerts',`<div class="note-box" style="margin-bottom:8px">收集紀錄本次更新失敗：${esc2(e)}（以下為先前載入的結果） ${lrnBtn('o')}</div>`);
    else lrnFill(LRN_O_IDS,'收集紀錄載入失敗：'+esc2(e)+' '+lrnBtn('o'),'未取得（見上方錯誤）');
    lrnProgress();return;
  }
  _lrn.o=x.j;_lrn.oErr='';adAuthed=true;
  try{adRenderShadow(x.j);}catch(ex){setHtml('ad-runs','<tr><td colspan="8">顯示失敗：'+esc2(ex.message)+'</td></tr>');}
  lrnProgress();
  try{lrnClampSync();}catch(e2){}
}
function lrnRetry(w){
  if(w==='d'){if(!_lrn.d)lrnFill(LRN_D_IDS,'策略學習統計讀取中…','讀取中…');lrnLoadLearning(0,_lrn.gen);}
  else{if(!_lrn.o)lrnFill(LRN_O_IDS,'收集紀錄讀取中…','讀取中…');lrnLoadShadow(_lrn.gen);}
}
async function fetchLearning(){
  try{if(!await adGuard(fetchLearning))return;}catch(e){}
  const g=++_lrn.gen;
  document.getElementById('ad-gate').style.display='none';
  document.getElementById('ad-main').style.display='block';
  if(!_lrn.d){lrnFill(LRN_D_IDS,'策略學習統計讀取中…（完整重算約需 40 秒，其他區塊先顯示）','讀取中…');setEl('ad-stamp','策略學習統計讀取中…');}
  if(!_lrn.o)lrnFill(LRN_O_IDS,'收集紀錄讀取中…','讀取中…');
  lrnProgress();
  lrnLoadLearning(0,g);
  lrnLoadShadow(g);
  try{loadWeekly();}catch(e2){}
  try{loadRecon();}catch(e2){}
  try{loadScoreCalib();}catch(e2){}
  try{loadFactorIC();}catch(e2){}
  // P2-C B04：研究脈絡（策略版本/凍結日一致；run_id 列缺口；各區塊評估口徑見其標示）
  try{tsCtx().then(()=>{const e=document.getElementById('lrn-ctx');if(e)e.textContent=tsCtxLine();});}catch(e2){}
  // P2-E §8.5：影子策略並排展示
  try{loadShadowStrategies();}catch(e2){}
}
// ★ 2026-11-11 P2-E §8.5：影子策略並排展示（站主唯讀 /api/strategy/shadow）。
//   正式 Champion 與影子策略並排、口徑不同明說不可比較；每個假設附編號/預訂指標/驗收/證據/結論狀態；
//   樣本不足與失敗保留、不藏；缺口（回撤/換手/風險事件）明列；不授權切換正式策略。
async function loadShadowStrategies(){
  const el=document.getElementById('lrn-shadow');if(!el)return;
  let d;try{const r=await fetch('/api/strategy/shadow',{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);d=await r.json();}
  catch(e){el.innerHTML='<div class="empty">影子策略資料載入失敗：'+esc2(e.message)+'</div>';return;}
  if(!d||!d.ok){el.innerHTML='<div class="empty">影子策略資料未取得</div>';return;}
  const S=(d.shadow&&d.shadow.strategies)||[],ch=d.champion||{};
  const ST={insufficient:['資料不足','var(--t3)'],tentative_pos:['暫定：淨 R 為正','var(--ok,#1c7a5e)'],tentative_neg:['未達標','var(--warn,#8a6100)']};
  const rowR=v=>v==null?'<span class="mut">未取得</span>':`<span class="${v>0?'up':v<0?'down':''}">${v>0?'+':''}${esc2(v)}</span>`;
  // 正式 Champion 參照列（不可與影子直接比較——另註）
  const champHtml=`<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><span>正式 Champion（線上運行中）</span></div>
    <div class="panel-body" style="font-size:13px;line-height:1.7">
      <div class="kv"><span>策略版本</span><span>${esc2(ch.strategy_version||'未取得')}</span></div>
      <div class="kv"><span>參數凍結日</span><span>${esc2(ch.config_frozen_at||'未取得')}</span></div>
      <div class="kv"><span>風控上限生效日</span><span>${esc2(ch.risk_limits_effective_at||ch.effective_at||'未取得')}</span></div>
      <div class="kv"><span>線上績效</span><span>見「績效」頁（口徑與下方影子不同，不可直接比較）</span></div>
    </div></div>`;
  // 影子策略表
  const tbl=S.length?`<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><span>影子策略（離線記錄假想單、未接線上）· as_of ${esc2((d.as_of||'').slice(0,16))}</span></div>
    <div class="x-sc"><table class="tbl"><thead><tr><th>策略</th><th>方向</th><th>開始追蹤</th><th class="r">總筆數</th><th class="r">未結</th><th class="r">已結算</th><th class="r">勝/負</th><th class="r">平均淨R（共同量尺）</th><th class="r" title="持有窗內最不利／最有利價格偏移（有號、R 計、以首根開盤為基準）——價格路徑極值、不含費稅，與費後淨R口徑不同，不可相加比較。2026-11-12 起逐筆記錄，舊結算列無紀錄不回填">平均MAE／MFE（R，價格路徑）</th><th>結論狀態</th></tr></thead><tbody>${S.map(s=>{const st=ST[(s.status||{}).state]||['—','var(--t3)'];const mm=s.mae_mfe_n?`${esc2(s.avg_mae_r)}／${esc2(s.avg_mfe_r)}<small style="color:var(--t3)"> n=${s.mae_mfe_n}</small>`:'<span style="color:var(--t3)">無紀錄</span>';return `<tr><td><b>${esc2(s.label||s.strategy_name)}</b><small style="display:block;color:var(--t3)">${esc2(s.strategy_name)}</small></td><td>${s.direction==='long'?'做多':s.direction==='short'?'做空':esc2(s.direction)}</td><td class="num">${esc2(s.first_date||'—')}</td><td class="num r">${s.total}</td><td class="num r">${s.open}</td><td class="num r">${s.closed}</td><td class="num r">${s.wins}/${s.losses}</td><td class="num r">${rowR(s.avg_champion_r)}</td><td class="num r">${mm}</td><td><span style="color:${st[1]}">${esc2((s.status||{}).label||st[0])}</span></td></tr>`;}).join('')}</tbody></table></div></div>`
    :'<div class="empty">尚無任何影子策略樣本（策略已登錄、等待掃描累積）</div>';
  // 研究假設（編號/指標/驗收/證據/結論）
  const hyp=S.filter(s=>s.hypothesis).map(s=>{const h=s.hypothesis,st=ST[(s.status||{}).state]||['—','var(--t3)'];
    return `<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><span>${esc2(h.id)} · ${esc2(s.label||s.strategy_name)}</span><span style="margin-left:auto;color:${st[1]};font-weight:600">${esc2((s.status||{}).label||st[0])}</span></div>
    <div class="panel-body" style="font-size:13px;line-height:1.7">
      <div><b>立論</b>：${esc2(h.rationale||'—')}</div>
      <div><b>預訂指標</b>：${esc2(h.metric||'—')}</div>
      <div><b>驗收條件</b>：${esc2(h.acceptance||'—')}</div>
      <div><b>目前證據</b>：已結算 ${s.closed} 筆（勝 ${s.wins} / 負 ${s.losses}）、平均淨 R ${s.avg_champion_r==null?'未取得':esc2(s.avg_champion_r)}</div>
    </div></div>`;}).join('');
  const gaps=(d.shadow&&d.shadow.gaps)||[];
  el.innerHTML=`<div class="note-box" style="margin-bottom:12px"><b>不可直接比較</b>：${esc2(d.compare_caveat||'')}</div>`
    +champHtml+tbl+(hyp?`<div class="sec-label"><div class="bar"></div><div class="tx">研究假設與結論狀態</div></div>${hyp}`:'')
    +(gaps.length?`<div class="note-box" style="border-left-color:var(--warn,#8a6100)"><b>資料缺口</b>：${gaps.map(esc2).join('；')}。</div>`:'')
    +`<div class="note-box">本區為研究展示與驗證紀錄，不代表已稽核統計正確性，也<b>不授權切換正式策略</b>；樣本不足、未改善與失敗一律保留，不依單一高勝率推薦。</div>`;
}
async function loadRegime(){
  const el=document.getElementById('regime-panel');if(!el)return;
  try{
    const r=await fetch('/api/regime',{cache:'no-store'});
    if(!r.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    const d=await r.json();
    if(!d.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    const c=d.components||{};
    const cell=(title,comp,extra)=>`<div class="o-inset" style="padding:10px"><div class="o-lbl">${title}</div><div style="font:700 16px/22px var(--sans)">${esc2((comp&&comp.label)||'暫無')}</div>${extra?`<div style="font-size:11px;color:var(--t3)">${extra}</div>`:''}</div>`;
    const v=c.volatility||{},l=c.liquidity||{},t=c.trend||{};
    el.innerHTML=`<div style="font:700 16px/24px var(--sans);margin-bottom:10px">綜合：${esc2(d.composite||'暫無')}</div>`+
      `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px">`+
      cell('趨勢',t,t.ma20!=null&&t.ma60!=null?`MA20 ${v5F?v5F(t.ma20,0):t.ma20}／MA60 ${v5F?v5F(t.ma60,0):t.ma60}`:'')+
      cell('波動',v,v.annualized_pct!=null?`年化 ${v.annualized_pct}%`:'')+
      cell('流動性',l,l.recent_vs_prior!=null?`近5日/前20日 ${l.recent_vs_prior}x`:'')+
      cell('廣度',c.breadth,'尚未建置')+
      `</div><div style="font-size:11px;color:var(--t3);margin-top:8px">${esc2(d.note||'')}</div>`;
  }catch(e){el.innerHTML='<div class="empty">載入失敗</div>';}
}
async function loadFactorIC(){
  // ★ 2026-11-11 SH09：主表改每日橫斷面 ICIR（穩定度）；合併樣本 IC 降為參考（收進 details）；
  // 識別／決策衍生欄（絕對價位・部位・成本，derived=true）與技術/基本面因子分表，非 alpha 證據。
  const el=document.getElementById('factor-ic');if(!el)return;
  try{
    const r=await fetch('/api/learning/factor_ic',{cache:'no-store'});
    if(!r.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    const d=await r.json();
    if(!d.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    // 把一個 side 的 factors 依 alpha / 衍生欄分成兩表（同一組表頭）
    const splitTables=(factors,mkRow,headCols)=>{
      const alpha=(factors||[]).filter(f=>!f.derived), der=(factors||[]).filter(f=>f.derived);
      const tbl=list=>`<div style="overflow-x:auto"><table class="tbl"><thead><tr>${headCols}</tr></thead><tbody>${list.map(mkRow).join('')}</tbody></table></div>`;
      return (alpha.length?tbl(alpha):'<div class="empty">無技術/基本面因子達門檻</div>')+
        (der.length?`<div style="font-size:11px;color:var(--t3);margin:8px 0 2px">識別／決策衍生欄（絕對價位・部位股數・成本，參考；由決策本身決定、非 alpha 預測因子，其相關多為機械關聯）</div>${tbl(der)}`:'');
    };
    // ── 主表：每日橫斷面 ICIR ──
    const dRow=f=>`<tr><td>${esc2(f.factor)}</td><td style="color:${(f.icir||0)>=0?'var(--up)':'var(--down)'}">${f.icir==null?'—':f.icir}</td><td>${f.mean_ic==null?'—':f.mean_ic}</td><td>${f.n_days}</td><td>${f.pct_pos_days==null?'—':f.pct_pos_days+'%'}</td><td>${f.t_stat==null?'—':f.t_stat}</td><td>${f.significant?'✓':''}</td></tr>`;
    const dHead=`<th>因子</th><th>ICIR</th><th>平均日IC</th><th>有效天數</th><th>正IC天數</th><th>t</th><th>FDR</th>`;
    const dSide=(s,track)=>(!s||!(s.factors&&s.factors.length))?'':`<div style="margin-bottom:12px"><div style="font-weight:700;margin-bottom:4px">${esc2(track)}·${esc2(s.side)}（最多 ${s.n_days_max} 交易日）</div>${splitTables(s.factors,dRow,dHead)}</div>`;
    const daily=d.daily||{}, span=daily.span||{};
    const spanTxt=span.first_day?`樣本期間 ${esc2(span.first_day)} ~ ${esc2(span.last_day)}，共 ${span.n_days} 個交易日`:'';
    let html=`<div style="font-weight:700;margin-bottom:4px">每日橫斷面 ICIR（主要指標）</div>`+
      `<div style="font-size:12px;color:var(--t3);margin-bottom:8px">${esc2(daily.metric||'')}${spanTxt?'　'+spanTxt:''}</div>`;
    const res=daily.research||{};
    const rBlocks=[dSide(res.buy,'Research'),dSide(res.sell,'Research')].join('');
    html+= rBlocks || `<div class="empty">每日 ICIR 樣本不足（需序列≥${(daily.params&&daily.params.min_days)||5} 個交易日、單日≥${(daily.params&&daily.params.min_breadth)||4} 檔，累積中）</div>`;
    if(daily.champion){
      html+=`<div style="font-size:12px;color:var(--t2);margin:6px 0 4px">Champion（分批出場 champion_r）</div>`+
        [dSide(daily.champion.buy,'Champion'),dSide(daily.champion.sell,'Champion')].join('');
    }
    html+=`<div style="font-size:11px;color:var(--t3);margin:2px 0 14px">${esc2(daily.disclaimer||'')}</div>`;
    // ── 參考：合併樣本 Rank IC（收進 details）──
    const pRow=f=>{const q=(f.quantiles&&f.quantiles.length)?f.quantiles.map(x=>x.avg_net_r==null?'—':x.avg_net_r).join(' → '):'—';
      return `<tr><td>${esc2(f.factor)}</td><td style="color:${f.ic>=0?'var(--up)':'var(--down)'}">${f.ic}</td><td>${f.n}</td><td>${f.significant?'✓':''}</td><td style="font:400 11px/16px var(--mono);white-space:nowrap">${q}</td><td>${esc2(f.q_monotonic||'—')}</td></tr>`;};
    const pHead=`<th>因子</th><th>Rank IC</th><th>n</th><th>FDR</th><th>分位淨R（低→高）</th><th>單調</th>`;
    const pHtml=[d.buy,d.sell,d.overall].filter(Boolean).map(s=>{
      if(s.insufficient)return `<div style="margin-bottom:8px"><b>${esc2(s.side)}</b>：${esc2(s.note||'樣本不足')}（n=${s.n}）</div>`;
      return `<div style="margin-bottom:12px"><div style="font-weight:700;margin-bottom:4px">${esc2(s.side)}（n=${s.n}）</div>${(s.factors&&s.factors.length)?splitTables(s.factors,pRow,pHead):'<div class="empty">樣本不足以評估</div>'}</div>`;
    }).join('');
    html+=`<details style="margin-top:4px"><summary style="cursor:pointer;color:var(--t2);font-size:13px">合併樣本 Rank IC（參考，受同日/同股群聚污染，不等於每日穩定度）</summary><div style="margin-top:8px"><div style="font-size:12px;color:var(--t3);margin-bottom:8px">${esc2(d.metric||'')}</div>${pHtml}<div style="font-size:11px;color:var(--t3)">${esc2(d.disclaimer||'')}</div></div></details>`;
    el.innerHTML=html;
  }catch(e){el.innerHTML='<div class="empty">載入失敗</div>';}
}
async function loadScoreCalib(){
  const el=document.getElementById('sc-calib');if(!el)return;
  try{
    const r=await fetch('/api/learning/score_calibration',{cache:'no-store'});
    if(!r.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    const d=await r.json();
    if(!d.ok){el.innerHTML='<div class="empty">暫無資料</div>';return;}
    const sides=[d.overall,d.buy,d.sell].filter(Boolean);
    el.innerHTML=sides.map(s=>{
      if(s.insufficient)return `<div style="margin-bottom:10px"><b>${esc2(s.side)}</b>：${esc2(s.note||'樣本不足')}（n=${s.n}）</div>`;
      const rows=(s.buckets||[]).map(b=>b.n?`<tr><td>${esc2(b.bucket)}</td><td>${b.n}</td><td>${b.avg_net_r}</td><td>${b.ci_lo==null?'—':b.ci_lo+' ~ '+b.ci_hi}</td><td>${b.win_rate}%</td></tr>`:`<tr><td>${esc2(b.bucket)}</td><td>0</td><td>—</td><td>—</td><td>—</td></tr>`).join('');
      return `<div style="margin-bottom:14px"><div style="font-weight:700;margin-bottom:4px">${esc2(s.side)}（n=${s.n}）</div>`+
        `<div style="font-size:13px;color:var(--t2);margin-bottom:6px">${esc2(s.verdict||'')}</div>`+
        `<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>分數桶</th><th>n</th><th>平均淨R</th><th>95% CI</th><th>勝率</th></tr></thead><tbody>${rows}</tbody></table></div></div>`;
    }).join('')+`<div style="font-size:11px;color:var(--t3)">${esc2(d.disclaimer||'')}</div>`;
  }catch(e){el.innerHTML='<div class="empty">載入失敗</div>';}
}
function renderMonteCarlo(d){
  const f=(v,u='')=>v===null||v===undefined?'—':v+u;
  const mc=d.montecarlo||{},mcEl=document.getElementById('lr-mc');
  if(mcEl){
    if(!mc.ready){mcEl.innerHTML=`<div class="empty">已結算樣本 ${mc.n||0} 筆，需至少 ${mc.need||30} 筆才能跑蒙地卡羅模擬（系統每天累積中）</div>`;}
    else{
      const card=(lab,val,sub,col)=>`<div class="kpi" style="border:1px solid var(--line);border-radius:8px;padding:12px 14px"><div class="kpi-label">${lab}</div><div class="kpi-val" style="font-size:22px;color:${col||'var(--t1)'}">${val}</div><div class="kpi-sub">${sub||''}</div></div>`;
      mcEl.innerHTML=`<div style="font-size:12px;color:var(--t2);margin-bottom:10px">以 ${mc.n} 筆已結算的淨 R 為母體、IID 逐筆重抽 ${mc.n_sims} 次（固定種子、可重現）。<b>本期經驗分布重抽樣</b>：未含交易日區塊/行情分層/重疊持倉/資金約束，僅作運氣區間敏感度參考、<b>非未來真實機率</b>；R 累積非可成交帳戶權益。</div>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px">
        ${card('每筆期望值',f(mc.per_trade_r)+' R','單筆平均淨 R')}
        ${card('本次模擬正值比例',mc.prob_profit+'%',(mc.prob_profit===0?`本次 ${mc.n_sims} 條模擬無正值（非未來機率=0）`:`${mc.sims_positive!=null?mc.sims_positive:'—'}/${mc.n_sims} 條為正 · 非未來真實機率`),mc.prob_profit>=50?'var(--up)':'var(--down)')}
        ${card('總報酬（中位）',f(mc.total_r_med)+' R',`5~95%：${f(mc.total_r_lo)} ~ ${f(mc.total_r_hi)} R`)}
        ${card('最大回撤（中位）',f(mc.maxdd_med)+' R',`最壞 5%：${f(mc.maxdd_worst5)} R`,'var(--down)')}
        ${card('最長連敗（中位）',mc.streak_med+' 筆',`最壞 5%：${mc.streak_worst5} 筆`)}
      </div>`;
    }
  }
  drawEquity(d.equity_curve||[]);
  const mo=d.monthly||[];
  setHtml('lr-monthly',mo.length?mo.map(m=>`<tr><td>${safe(m.month)}</td><td>${m.n}</td><td>${f(m.win_rate,'%')}</td><td>${f(m.avg_r)}</td><td style="color:${(m.total_r||0)>=0?'var(--up)':'var(--down)'}">${f(m.total_r)}</td></tr>`).join(''):'<tr><td colspan="5" style="text-align:center;color:var(--t3);padding:16px">尚無已結算資料</td></tr>');
}
function drawEquity(pts){
  const c=document.getElementById('lr-equity');if(!c)return;
  const dpr=Math.min(devicePixelRatio||1,2),W=c.clientWidth||600,H=150;
  c.width=W*dpr;c.height=H*dpr;const g=c.getContext('2d');g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,W,H);
  if(!pts||pts.length<2){g.fillStyle=_cv('--t3');g.font='12px sans-serif';g.fillText('尚無足夠已結算資料',10,24);return;}
  const ys=pts.map(p=>p.cum_r);let mn=Math.min(0,...ys),mx=Math.max(0,...ys);if(mx===mn)mx=mn+1;
  const X=i=>i/(pts.length-1)*(W-8)+4,Y=v=>H-10-(v-mn)/(mx-mn)*(H-20);
  g.strokeStyle=_cv('--line2');g.lineWidth=1;g.beginPath();g.moveTo(4,Y(0));g.lineTo(W-4,Y(0));g.stroke();
  const col=ys[ys.length-1]>=0?_cv('--up'):_cv('--down');
  g.beginPath();g.moveTo(X(0),Y(ys[0]));for(let i=1;i<pts.length;i++)g.lineTo(X(i),Y(ys[i]));
  g.strokeStyle=col;g.lineWidth=2;g.lineJoin='round';g.stroke();
  g.lineTo(X(pts.length-1),Y(0));g.lineTo(X(0),Y(0));g.closePath();g.globalAlpha=.12;g.fillStyle=col;g.fill();g.globalAlpha=1;
}
function adRender(d,o){adRenderLearning(d);adRenderShadow(o);adRenderProgress(d,o);}
/* 12/21 E13：拆成三段各自渲染——adRenderLearning（/api/learning）、adRenderShadow（/api/admin/shadow）、
   adRenderProgress（進度 KPI，兩支都要；fetchLearning 兩支都到了才呼叫）。各段內容與原本相同。 */
function adRenderProgress(d,o){
  const p=d.progress;
  // ★ 2026-11-11 SH04：無法結算的原因誠實拆分，不再一律寫「退市/停牌」（離線無法區分）。
  const _ub=p.unresolved_breakdown||{};
  const _ubDesc=(function(){const parts=[];if(_ub.nodata)parts.push(`無K棒 ${_ub.nodata}`);if(_ub.no_new_bars)parts.push(`訊號日後無新K棒 ${_ub.no_new_bars}`);if(_ub.no_fresh_price)parts.push(`到期前資料停更 ${_ub.no_fresh_price}`);if(_ub.unfilled_limit)parts.push(`漲跌停鎖死未成交 ${_ub.unfilled_limit}`);if(_ub.bad_risk)parts.push(`風險退化 ${_ub.bad_risk}`);const other=(p.unresolved||0)-(_ub.nodata||0)-(_ub.no_new_bars||0)-(_ub.no_fresh_price||0)-(_ub.unfilled_limit||0)-(_ub.bad_risk||0);if(other>0)parts.push(`其他 ${other}`);return parts.length?parts.join('／')+'（已排除）':'已排除';})();
  // ★ 2026-12-21 外部審查 E11／R01：推播 KPI 改用投遞帳本口徑（逐收件人的 Telegram 結果，分母＝接受＋結果不明＋被拒收）；
  // 影子表旗標（舊口徑）的數字與分類收在「舊口徑」說明裡。沒有分母顯示「—」，不把未知當成功或失敗。
  const _dlvKpi=(function(){const dv=o.delivery,lg=dv&&dv.ledger,fb=dv&&dv.flag_breakdown,n=v=>v===null||v===undefined?'—':v;
    if(!dv)return ['推播平台接受率','—','對帳中'];
    const head=lg?`帳本：接受 ${n(lg.accepted)}／${n(lg.denominator)}（結果不明 ${n(lg.unknown)}、被拒收 ${n(lg.rejected)}）· 待送 ${n(lg.pending)}`:safe(dv.ledger_note||'投遞帳本暫時讀不到');
    const np=fb?` · 未排入推播 ${n(fb.not_planned)}（偏好過濾／只送站主略過）`:'';
    const lb=dv.flag_class_labels||{};
    const old=`影子表旗標（舊口徑）：已標送達 ${n(dv.delivered)}／${n(dv.reconcilable!=null?dv.reconcilable:dv.sent)}${dv.confirmed_rate!=null?`（${dv.confirmed_rate}%）`:''}，未標 ${n(dv.unconfirmed)}`+(fb?(Object.keys(lb).some(k=>fb[k])?'：'+Object.keys(lb).filter(k=>fb[k]).map(k=>`${safe(lb[k])} ${fb[k]}`).join('、'):''):'（對照帳本暫時讀不到）')+(dv.no_field?`；舊紀錄無對帳欄位 ${dv.no_field} 筆不納入`:'');
    return ['推播平台接受率',lg&&lg.accept_rate!=null?lg.accept_rate+'%':'—',`${head}${np} · 平台接受不等於已讀<details style="margin-top:2px"><summary style="cursor:pointer">舊口徑</summary>${old}</details>`];})();
  /* 12/22 決策項：數字加千分位；缺值（undefined／null）顯示「—」，不顯示成 0（資料量 o.meta.total 缺時原本顯示 0）。
     推播平台接受率（_dlvKpi）的文字邏輯不動，只跟著排版。 */
  const N=lmN,mt=o.meta||{};
  const kp=[['累積資料日',N(p.days),p.first?`${p.first} 起`:'尚未開始'],['候選',N(p.candidates),`已結算 ${N(p.closed_candidates)}`],['被擋下',N(p.rejected),`已結算 ${N(p.closed_rejected)}${p.rejected_is_sampled?'・抽樣保存（非全數）':''}`],['對照組',N(p.controls),`已結算 ${N(p.closed_controls)}`],['追蹤中',N(p.pending),'尚未到價'],['無法結算',N(p.unresolved),_ubDesc],_dlvKpi,['資料量',N(mt.total),mt.feat_bytes!=null&&isFinite(+mt.feat_bytes)?N(Math.round(mt.feat_bytes/1024))+' KB 特徵':'']];
  setHtml('lr-progress',kp.map(([a,b,c])=>`<div class="kpi" style="border-left:none"><div class="kpi-label">${a}</div><div class="kpi-val">${b}</div><div class="kpi-sub">${c}</div></div>`).join(''));
}
/* ★ 2026-12-22 收集紀錄「被擋下」欄：候選前引擎關卡逐原因計數（shadow_runs.rej_seen_by_reason，JSON 字串或物件）。
   欄位不存在（舊後端）→ 不顯示；舊列為 null（12/21 之前沒記錄）→「未記錄」；原因名稱照後端原文顯示。 */
function adRejBy(r){
  if(!r||!('rej_seen_by_reason' in r))return '';
  let v=r.rej_seen_by_reason;
  if(v==null||v==='')return '<div style="font-size:12px;color:var(--t3)">原因分布：未記錄</div>';
  if(typeof v==='string'){try{v=JSON.parse(v);}catch(e){return '<div style="font-size:12px;color:var(--t3)">原因分布：無法解析</div>';}}
  if(!v||typeof v!=='object'||Array.isArray(v))return '<div style="font-size:12px;color:var(--t3)">原因分布：無法解析</div>';
  const ent=Object.entries(v).sort((a,b)=>(+b[1]||0)-(+a[1]||0));
  if(!ent.length)return '<div style="font-size:12px;color:var(--t3)">原因分布：無</div>';
  return `<details style="font-size:12px;white-space:normal"><summary style="cursor:pointer;color:var(--t2)">原因分布（${ent.length} 類）</summary>`
    +ent.map(([k,n])=>`<div style="display:flex;justify-content:space-between;gap:8px"><span style="font-family:var(--mono,monospace)">${safe(k)}</span><b>${lmN(n)}</b></div>`).join('')+'</details>';
}
function adRenderShadow(o){
  const f=(v,u='')=>v===null||v===undefined?'—':v+u;
  setHtml('ad-alerts',(o.alerts||[]).map(a=>`<div class="note-box" style="margin-bottom:8px;border-left-color:var(--alert)">⚠ ${safe(a)}</div>`).join(''));
  setHtml('ad-runs',(o.runs||[]).length?o.runs.map(r=>{let er='';try{er=r.errors?JSON.parse(r.errors).join('；'):'';}catch(e){er=r.errors||'';}
    return `<tr><td>${adAgo(r.run_at)}</td><td>${safe(r.bar_date||'—')}</td><td>${r.cand_saved}/${r.cand_found}</td><td>${r.rej_saved}／遇到 ${r.rej_seen}${adRejBy(r)}</td><td>${r.ctrl_saved}</td><td>${r.res_closed}（更新 ${r.res_updated}）</td><td>${f(r.secs_total,'s')}</td><td style="white-space:normal;min-width:120px;color:${er?'var(--alert)':'var(--t3)'}">${er?safe(er):'無'}</td></tr>`;}).join(''):'<tr><td colspan="8" style="text-align:left;white-space:normal;padding:24px;color:var(--t3)">尚無收集紀錄（本次部署後的第一次掃描完成才會出現）</td></tr>');
  const days={};(o.per_day||[]).forEach(x=>{(days[x.bar_date]=days[x.bar_date]||{})[x.kind]=x.n;});
  const dk=Object.keys(days).sort().reverse().slice(0,14);
  setHtml('ad-days',dk.length?dk.map(k=>`<tr><td>${k}</td><td>${days[k].candidate||0}</td><td>${days[k].rejected||0}</td><td>${days[k].control||0}</td></tr>`).join(''):'<tr><td colspan="4" style="text-align:center;padding:24px;color:var(--t3)">尚無資料</td></tr>');
  const cn=o.coverage_n||{};
  setHtml('ad-cov',(o.coverage||[]).length?`<div style="font-size:11px;color:var(--t3);margin-bottom:8px">樣本數：${Object.entries(cn).map(([k,v])=>(AD_KIND[k]||k)+' '+v).join('、')}。百分比＝該欄位有值的比例，偏低代表那個來源常缺資料。</div>`+o.coverage.map(c=>`<div class="kv"><span style="font-family:monospace;font-size:12px">${safe(c.key)}</span><span>${Object.entries(c.pct).map(([k,v])=>`${AD_KIND[k]||k} <b style="color:${v<60?'var(--warn)':'var(--t1)'}">${v}%</b>`).join('　')}</span></div>`).join(''):'<div class="empty">尚無資料</div>');
  setHtml('ad-recent',(o.recent||[]).length?o.recent.map(x=>`<tr><td>${x.bar_date}</td><td><b style="color:var(--t1)">${safe(x.name||'')}</b> ${safe(x.ticker)}</td><td>${AD_KIND[x.kind]||x.kind}${x.reject?`<br><small style="color:var(--t3)">${safe(x.reject)}</small>`:''}</td><td>${x.direction==='buy'?'多':'空'}</td><td>${f(x.score)}</td><td>${f(x.entry)}</td><td>${f(x.stop)}</td><td>${x.status==='closed'?`${({sl:'停損',tp1:'停利1',tp2:'停利2',tp3:'停利3',expired:'逾期'})[x.result]||x.result} ${f(x.r_multiple)}R`:'追蹤中'}</td></tr>`).join(''):'<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--t3)">尚無資料</td></tr>');

}
function adRenderLearning(d){
  const p=d.progress,f=(v,u='')=>v===null||v===undefined?'—':v+u;
  /* 12/21 E13：後端沿用上一份結果（背景重算中）時照實標出那一份的計算時間 */
  setEl('ad-stamp','資料更新 '+d.generated_at+'（台北）'+(d.stale?'・沿用 '+String(d.computed_at||d.generated_at||'').slice(5,16)+' 計算的結果，背景重算中':''));
  setHtml('lr-note',d.note?`<div class="note-box" style="margin-bottom:10px">${escH(d.note)}</div>`:'');
  setHtml('lr-edge',`<div style="font-size:13.5px;line-height:1.8">${escH(d.edge.text||'')}</div>`);
  setHtml('lr-groups',Object.entries(d.groups).map(([k,g])=>g.n?`<tr><td><b style="color:var(--t1)">${k}</b></td><td>${g.n}${g.n_invalid?`<small style="color:var(--t3)">（其中 ${g.n_invalid} 筆無有效 R，不計入）</small>`:''}</td><td>${f(g.win_rate,'%')}</td><td>${f(g.net_positive_rate,'%')}</td><td>${f(g.avg_r)}${g.t_vs0!==null&&g.t_vs0!==undefined?`<small style="color:var(--t3)"> (t=${g.t_vs0})</small>`:''}</td><td>${f(g.profit_factor)}</td><td>${f(g.payoff)}</td><td>${f(g.sharpe)}</td><td>${g.max_consec_loss!=null?g.max_consec_loss:'—'}</td><td>${f(g.mfe)}</td><td>${f(g.mae)}</td><td>${f(g.avg_bars_held)}</td><td style="color:${(g.total_r||0)>=0?'var(--up)':'var(--down)'}">${f(g.total_r)}</td></tr>`:`<tr><td><b style="color:var(--t1)">${k}</b></td><td colspan="12" style="color:var(--t3)">尚無已結算樣本</td></tr>`).join(''));
  renderMonteCarlo(d);
  (function(){const EX={sl:'停損',tp1:'停利一',tp2:'停利二',tp3:'停利三',expired:'逾期平倉'};
    const g=(d.groups||{})['候選（全部，含沒發出的）']; const ex=g&&g.exits;
    if(ex&&Object.keys(ex).length){const tot=Object.values(ex).reduce((a,b)=>a+b,0)||1;
      const parts=Object.keys(EX).filter(k=>ex[k]).map(k=>`${EX[k]} ${ex[k]}（${Math.round(ex[k]/tot*100)}%）`);
      setHtml('lr-exits','候選出場原因分布：'+parts.join('、')+'。停利多半只到「停利一」代表後段目標偏遠、可檢討；停損占比過高則代表進場或停損設定需調整。（這裡的「停損」指觸及停損價的出場事件，不論費後盈虧；是否賺錢看平均 R 與淨 R 為正比例。）');
    }else setHtml('lr-exits','');})();
  const TN={loose:'var(--warn)',good:'var(--t1)',wait:'var(--t3)'};
  setHtml('lr-rules',(d.rules||[]).length?d.rules.map(r=>`<tr><td><b style="color:var(--t1)">${safe(r.label)}</b></td><td>${r.direction==='buy'?'多':'空'}</td><td>${r.n}</td><td>${f(r.win_rate,'%')}</td><td>${f(r.avg_r)}</td><td style="white-space:normal;min-width:220px;color:${TN[r.tone]||'var(--t3)'}">${safe(r.verdict)}</td></tr>`).join(''):'<tr><td colspan="6" style="text-align:center;padding:24px;color:var(--t3)">被擋下的假想單還沒有結算結果（通常需要數個交易日）</td></tr>');
  setHtml('lr-find',d.findings.length?d.findings.map(x=>`<div class="chk"><span class="chk-i" style="color:${x.z>0?'var(--up)':'var(--down)'};border-color:currentColor">${x.z>0?'↑':'↓'}</span><div class="chk-b"><b>${escH(x.dim||'')}：${escH(x.label||'')}　<small style="font-weight:400;color:${x.level==='strong'?'var(--t1)':'var(--warn)'}">${x.level==='strong'?'較可靠（前後兩段時間一致）':'初步，需新樣本再驗證'}${x.consistent===false?'・前後兩段不一致':''}</small></b><span>觸及停利率 ${x.win_rate}%　平均 R ${x.avg_r}${x.avg_r_lo!=null?`（95% CI ${x.avg_r_lo}~${x.avg_r_hi}）`:''}　n=${x.n}${x.p!=null?`　p=${x.p}`:''}</span></div></div>`).join('')+'<div style="font-size:11px;color:var(--t3);margin-top:8px">統計顯著不代表因果。已用交易日叢集拔靴＋Benjamini-Hochberg 控制偽發現率，但「初步」的發現仍只是線索，要等後續新樣本再次驗證才可調整策略。</div>':`<div class="empty">${d.reliable?`還沒有任何分組達到「樣本 ≥ ${p.min_n} 且統計顯著」的標準`:`累積的交易日還不到 ${p.min_days} 天，不列結論`}——這是正常的，系統每天都在累積。請勿在此之前憑少數幾筆結果調整策略。</div>`);
  setHtml('lr-dims',d.dimensions.length?d.dimensions.map(dm=>`<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><span>${dm.name}</span></div><div style="overflow-x:auto"><table class="tbl"><thead><tr><th>分組</th><th>n</th><th>觸及停利率</th><th>停損率</th><th>平均 R</th><th></th></tr></thead><tbody>${dm.items.map(i=>`<tr style="${i.enough?'':'opacity:.55'}"><td><b style="color:var(--t1)">${escH(i.label||'')}</b></td><td>${i.n}</td><td><div style="display:flex;align-items:center;gap:6px;min-width:90px"><div style="flex:1;height:6px;background:var(--line2)"><i style="display:block;height:100%;width:${Math.min(100,i.win_rate)}%;background:var(--t1)"></i></div>${i.win_rate}%</div></td><td>${i.stop_rate}%</td><td>${f(i.avg_r)}</td><td style="white-space:nowrap;font-size:11px;color:var(--t3)">${i.enough?(i.level?((i.z>0?'顯著較佳':'顯著較差')+(i.level==='tent'?'（初步）':'')):''):'樣本不足'}</td></tr>`).join('')}</tbody></table></div></div>`).join(''):'<div class="panel card"><div class="panel-body"><div class="empty">已結算樣本還不夠分組。第一批候選要等到停損或停利觸及後才會出現，通常需要數個交易日。</div></div></div>');
}
async function fetchNewsWatch(){
  const el=document.getElementById('news-watch');if(!el)return;
  try{
    const g=_sessGen,r=await fetch('/api/news/watch',{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);const d=await r.json();
    if(g!==_sessGen)return;
    if(!d.codes||!d.codes.length){el.innerHTML='<div class="empty">還沒有自選股。加入自選股後，這裡會顯示它們的最新公告。</div>';return;}
    const _nd=n=>{const a=String(n.date||''),t=String(n.time||'');   /* 官方原始格式 1151202／142320 → 115/12/02 14:23 */
      const dd=rocP(a),tt=/^\d{6}$/.test(t)?`${t.slice(0,2)}:${t.slice(2,4)}`:t;return (dd+' '+tt).trim();};
    el.innerHTML=d.news.length?d.news.map(n=>`<button type="button" class="nw-it" onclick="goToInstrument('${jsA(escH(n.code||''))}')"><time title="${escH(_nd(n))}">${escH(newsMd(n.date))}</time><span><b>${escH(n.name||'')} <small>${escH(n.code||'')}</small>${n.negative?' <i class="o-tag alert">留意</i>':''}</b><em>${escH(n.subject||'')}</em></span></button>`).join(''):(d.source_ok===false?`<div class="empty">⚠️ 證交所重大訊息來源暫時無法讀取，無法確認追蹤的 ${d.codes.length} 檔今天是否有新公告；恢復後會自動更新。</div>`:`<div class="empty">追蹤的 ${d.codes.length} 檔標的今天都沒有新公告。</div>`);
  }catch(e){el.innerHTML=failBox('自選股公告暫時讀不到','連線或伺服器這次沒有回應。','fetchNewsWatch()');}
}
// ===== 今日戰報 =====
function renderMast(d){
  const el=document.getElementById('mast');if(!el)return;
  const now=new Date(new Date().toLocaleString('en-US',{timeZone:'Asia/Taipei'}));
  const wk='日一二三四五六'[now.getDay()];
  const roc=now.getFullYear()-1911;
  const sc=d.sentiment_score, sigs=(d.active_signals||[]);
  const buys=sigs.filter(s=>s.direction==='buy').length;
  const tone=sc==null?'資料不全':sc<40?'偏弱':sc<60?'中性':'偏強';
  const hot=sigs.filter(s=>s.chase_level==='high').length;
  let line=`大盤情緒 <em>${sc==null?'—':sc}</em>（${tone}）。`;
  // ② 2026-10-11 資訊量加強：一句話同時帶出「環境分＋可否操作」與「外資現貨買賣超」，
  // 皆取自 /api/state 既有欄位，不額外抓資料。
  const sys=d.system_status||{};
  if(sys.env_score!=null){
    const canTxt=sys.can_trade===false?'環境保守、暫緩進場':(sys.env_status||'可操作');
    line+=`環境分 <em>${safeN(sys.env_score,0)}</em>（${safe(canTxt)}）。`;
  }
  const fn=((d.market_overview||{}).foreign||{}).net_buy_twd;
  if(typeof fn==='number'&&isFinite(fn)){
    const yi=Math.abs(fn/1e8);
    line+=`外資現貨${fn>=0?'買超':'賣超'} <em>${yi>=1?yi.toFixed(0):yi.toFixed(1)}</em> 億。`;
  }
  if(document.documentElement.classList.contains('is-owner'))line+=sigs.length?`最新一批有 <em>${sigs.length}</em> 檔訊號${buys?`，其中 ${buys} 檔做多`:''}${hot?`，<em>${hot}</em> 檔屬追高位置`:''}。`:'目前沒有新訊號。';
  const sub=sc<40&&sigs.length?'大盤偏弱時系統會自動限縮訊號數量，寧可少做。':'訊號每個交易日 08:20 開盤前定案；此處綜合大盤情緒、環境分與外資籌碼。';
  const cls=sc<40?'sell':'';
  el.innerHTML=`<div class="dt"><b>${now.getMonth()+1}月${now.getDate()}日</b><span>民國${roc}年 週${wk}</span></div>
    <div class="say">${line}<small>${sub}</small></div>`;
}

// ===== 持倉追蹤 =====
const rr=(v,d=2)=>v===null||v===undefined?'—':(v>=0?'+':'')+Number(v).toFixed(d);
function posCard(p,closed){
  const buy=p.direction==='buy',c=buy?'var(--up)':'var(--down)';
  const rn=p.r_now,rc=rn>0?'var(--up)':rn<0?'var(--down)':'var(--t1)';
  const res={sl:'停損出場',tp1:'停利一',tp2:'停利二',tp3:'停利三',expired:'逾期平倉'}[p.result];
  let ruler='';
  if(p.progress!==undefined&&p.progress!==null){
    ruler=`<div class="ruler" style="--sc:${c}"><div class="trk"></div><div class="fill" style="width:${p.progress*100}%"></div>
      <div class="ent" style="left:${(p.entry_mark||0)*100}%"></div>
      <div class="pin start" style="left:0">停損 ${safeN(p.stop,2)}</div>
      <div class="pin lo" style="left:${(p.entry_mark||0)*100}%">進場 ${safeN(p.entry,2)}</div>
      <div class="pin end" style="left:100%">目標 1 ${safeN(p.tp1,2)}</div>
      <div class="now" style="left:${p.progress*100}%"></div></div>`;
  }
  const big=closed?`<div class="pos-r" style="color:${(p.pnl_pct||0)>=0?'var(--up)':'var(--down)'}">${rr(p.pnl_pct,1)}%</div>`:`<div class="pos-r" style="color:${rc}">${rr(rn,2)}<span style="font-size:15px">R</span></div>`;
  return `<div class="pos"><div class="pos-h"><div><span class="sig-name" style="cursor:pointer" onclick="goToInstrument('${jsA(p.ticker)}')">${escH(p.name||'')}${p.code?'（'+escH(p.code)+'）':''}</span><span class="sig-badge ${p.direction}" style="margin-left:9px;color:#fff;background:${c}">${buy?'做多':'做空'}</span>${closed&&res?`<span class="chip ${p.result==='sl'?'':'fine'}" style="margin-left:9px;margin-bottom:0">${res}</span>`:''}</div>${big}</div>
    ${closed?'':ruler}
    <div class="pos-stats"><div>持有<b>${safe(p.days_held,0)} 個交易日</b></div><div>現價<b>${safeN(p.last,2)}</b></div>
      <div>離停損<b>${p.cushion_pct!==undefined&&p.cushion_pct!==null?safeN(p.cushion_pct,1)+'%':'—'}</b></div>
      <div>最大浮盈${p.mfe_r!=null?`<b style="color:var(--up)">${rr(p.mfe_r)}R</b>`:'<b class="na">—</b>'}</div>
      <div>最大浮虧${p.mae_r!=null?`<b style="color:var(--down)">${rr(p.mae_r)}R</b>`:'<b class="na">—</b>'}</div></div>
    ${p.stop_suggest?`<div class="sugg"><b>停損建議上移至 ${safeN(p.stop_suggest,2)}</b>　${escH(p.stop_suggest_why)}</div>`:''}</div>`;
}
async function fetchPositions(){
  try{
    const r=await fetch('/api/positions',{cache:'no-store'});if(!r.ok)throw new Error(r.status);   /* 12/05：讀不到不可顯示成 0 檔 */
    const d=await r.json();
    setEl('pos-count-badge',(d.open||[]).length);
    document.getElementById('pos-open').innerHTML=(d.open||[]).length?d.open.map(p=>posCard(p,false)).join(''):'<div class="empty"><div class="empty-label">持倉</div>目前沒有進行中的訊號</div>';
    document.getElementById('pos-closed').innerHTML=(d.closed||[]).length?d.closed.map(p=>posCard(p,true)).join(''):'<div class="empty">還沒有結案的訊號</div>';
  }catch(e){document.getElementById('pos-open').innerHTML='<div class="empty">載入失敗，請稍後重新整理</div>';
    document.getElementById('pos-closed').innerHTML='';setEl('pos-count-badge','—');}   /* 12/05：不留舊數字或 0 */
  renderPortfolioRisk();
}
// 組合風險儀表板（站主；第三方 brief §4#3）：最壞同時停損、曝險、集中度、方向、情境壓力測試
async function renderPortfolioRisk(){
  const lab=document.getElementById('pos-risk-label'),box=document.getElementById('pos-risk');
  if(!lab||!box)return;
  const hide=()=>{lab.style.display='none';box.style.display='none';};
  if(!(await _ownerNow())){hide();return;}   // 一般會員不發站主專用請求（避免 403）
  try{
    const r=await fetch('/api/risk/portfolio',{cache:'no-store'});
    let _e=null;if(r.status===503){try{_e=await r.clone().json();}catch(_){}}
    if(_e&&_e.code==='positions_unreadable'){   // 讀不到持倉：照實說，不顯示成「沒有開倉」（登入牆等其他 503 照舊隱藏）
      box.innerHTML='<div class="panel card"><div class="panel-body"><div class="empty" style="margin:0">持倉資料暫時讀不到，稍後重新整理再看。</div></div></div>';
      lab.style.display='';box.style.display='';return;
    }
    if(!r.ok){hide();return;}                 // 非機主(403)/未登入(401)→ 不顯示
    const d=await r.json();
    if(!d||!d.ok){hide();return;}              // 非機主/計算失敗→ 不顯示
    if(!d.n&&((d.unpriced||[]).length||(d.qty_unresolved||[]).length)){   // 有開倉但缺股數／進場價或股數單位不明：不可說成沒有開倉（12/08 #233 審查 MEDIUM-1）
      box.innerHTML='<div class="panel card"><div class="panel-body"><div class="empty" style="margin:0">'+safe(d.message||'有開倉部位缺資料，無法計算組合風險')+'</div></div></div>';
      lab.style.display='';box.style.display='';return;
    }
    if(!d.n){                                   // 無開倉部位→ 仍顯示面板與空狀態說明（讓站主知道此功能存在）
      box.innerHTML='<div class="panel card"><div class="panel-body"><div class="empty" style="margin:0">目前無開倉部位，暫無組合風險可計算。有進行中訊號時，這裡會顯示最壞同時停損、曝險、產業集中度與大盤 −3/−5/−10% 壓力測試。</div></div></div>';
      lab.style.display='';box.style.display='';return;
    }
    const f=(v,u)=>v===null||v===undefined?'—':v+(u||'');
    const col=v=>(v||0)>=0?'var(--up)':'var(--down)';
    const kpi=(lab,val,sub,c)=>`<div class="kpi" style="border:1px solid var(--line);border-radius:8px;padding:10px 12px"><div class="kpi-label">${lab}</div><div class="kpi-val" style="font-size:20px;color:${c||'var(--t1)'}">${val}</div><div class="kpi-sub">${sub||''}</div></div>`;
    let html='<div class="panel card"><div class="panel-body">'
      +'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px">'
      +kpi('最壞同時停損', (d.worst_case_incomplete&&!d.worst_case_loss)?'未知':f(d.worst_case_loss_pct,'%')+(d.worst_case_incomplete?'＋未知':''), d.worst_case_incomplete?('未含 '+[(d.stop_missing||[]).length?(d.stop_missing.length+' 檔缺停損價（'+safe(d.stop_missing.join('、'))+'）'):'',(d.unpriced||[]).length?(d.unpriced.length+' 筆缺股數或進場價（'+safe(d.unpriced.join('、'))+'）'):'',(d.qty_unresolved||[]).length?(d.qty_unresolved.length+' 筆股數單位不明（'+safe(d.qty_unresolved.map(u=>u.code||'').join('、'))+'）'):''].filter(Boolean).join('、')):'TWD '+f(d.worst_case_loss)+'（進場→停損×股數，未含費用/跳空）', col(-1))
      +kpi('總曝險', f(d.gross_pct,'%'), f(d.n)+' 檔・多 '+f(d.long_pct,'%')+'／空 '+f(d.short_pct,'%'))
      +kpi('淨方向曝險', f(d.net_pct,'%'), '多−空', col(d.net_pct))
      +kpi('最大單一部位', f(d.largest&&d.largest.pct,'%'), (d.largest?safe(d.largest.code||''):'—'))
      +'</div>';
    if(d.loss_basis)html+='<div style="font-size:11px;color:var(--t3);margin-top:8px">'+safe(d.loss_basis)+'</div>';
    // 情境壓力測試
    html+='<div style="font-size:12px;color:var(--t2);margin:12px 0 6px">大盤下跌情境（beta=1 簡化，部位隨大盤等比變動）</div>'
      +'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>情境</th><th>組合損益</th><th>佔本金</th></tr></thead><tbody>'
      +(d.scenarios||[]).map(s=>`<tr><td>大盤 −${s.drop_pct}%</td><td style="color:${col(s.pnl_twd)}">TWD ${f(s.pnl_twd)}</td><td style="color:${col(s.pnl_pct)}">${f(s.pnl_pct,'%')}</td></tr>`).join('')
      +'</tbody></table></div>';
    // 產業集中度
    if((d.sectors||[]).length){
      html+='<div style="font-size:12px;color:var(--t2);margin:12px 0 6px">產業集中度</div>'
        +'<div class="bars">'+d.sectors.map(s=>`<div class="r"><span>${safe(s.sector||'其他')}</span><div class="t"><i style="width:${Math.min(100,s.pct)}%"></i></div><b>${f(s.pct,'%')}</b></div>`).join('')+'</div>';
    }
    if((d.flags||[]).length){
      html+='<div style="margin-top:10px">'+d.flags.map(x=>`<div style="color:var(--down);font-size:13px">${safe(x)}</div>`).join('')+'</div>';
    }
    html+=`<div style="font-size:11px;color:var(--t3);margin-top:8px">${safe(d.note||'')}</div></div></div>`;
    box.innerHTML=html; lab.style.display=''; box.style.display='';
  }catch(e){hide();}
}
// ===== 停損解剖 =====
async function fetchAutopsy(){
  const el=document.getElementById('autopsy-body');
  try{
    const d=await(await fetch('/api/autopsy',{cache:'no-store'})).json();
    const tc=Object.entries(d.tag_counts||{}).sort((a,b)=>b[1]-a[1]);
    const mx=Math.max(1,...tc.map(x=>x[1]));
    let h=`<div class="hero-row" style="grid-template-columns:1fr 1fr 1fr;margin-bottom:18px">
      <div class="kpi" style="border-left:none"><div class="kpi-label">停損筆數</div><div class="kpi-val">${d.stop_count}</div></div>
      <div class="kpi"><div class="kpi-label">已結案</div><div class="kpi-val">${d.closed_count}</div></div>
      <div class="kpi"><div class="kpi-label">近 60 天訊號</div><div class="kpi-val">${d.total_signals}</div></div></div>
      <div class="note-box" style="margin-bottom:16px">${escH(d.note)}</div>`;
    if(!d.cases.length){el.innerHTML=h+'<div class="empty"><div class="empty-label">停損解剖</div>近期沒有停損紀錄</div>';return;}
    h+=`<div class="sec-label" style="margin-top:0"><div class="bar"></div><div class="tx">被洗出去的原因</div></div><div class="panel card"><div class="panel-body bars">${tc.map(([k,v])=>`<div class="r"><span>${k}</span><div class="t"><i style="width:${v/mx*100}%"></i></div><b>${v}</b></div>`).join('')}</div></div>
      <div class="sec-label"><div class="bar"></div><div class="tx">逐筆解剖</div></div>`;
    h+=d.cases.map(c=>`<div class="autop"><div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap"><span class="sig-name">${escH(c.name||'')}${c.code?'（'+escH(c.code)+'）':''}</span><b style="color:var(--down);font-family:var(--serif);font-size:18px">${rr(c.pnl_pct,1)}%</b></div>
      <div style="font-size:11px;color:var(--t3);margin:3px 0 8px">${toTaipeiStr(c.generated_at)||''}　進場 ${safeN(c.entry,2)}　停損 ${safeN(c.stop,2)}　出場 ${safeN(c.close_price,2)}　評分 ${safe(c.score)}</div>
      ${c.tags.map(t=>`<span class="chip ${t.tag==='正常停損'?'fine':''}">${t.tag}</span>`).join('')}
      <ul>${c.tags.map(t=>`<li>${escH(t.why)}</li>`).join('')}</ul></div>`).join('');
    el.innerHTML=h;
  }catch(e){el.innerHTML='<div class="empty">載入失敗，請稍後重新整理</div>';}
}
// ===== 通知中心 =====
let _events=[];
function evLastSeen(){try{return localStorage.getItem('dashEvSeen')||'';}catch(e){return '';}}
/* 2026-12-24 P0-4：鈴鐺、首頁的未讀數只算市場與自選股等通知；系統類（只有站主收得到）另計，不灌高首頁數字。
   只排除明確標為 system 的；沒有分類的照舊算進去（寧可多算，不漏掉會員的通知）。 */
function evIsSys(e){return !!e&&e.kind==='system';}
function evUnreadMkt(seen){return _events.filter(e=>e.ts>seen&&!evIsSys(e)).length;}
function updateEvBadge(){
  const seen=evLastSeen();const n=evUnreadMkt(seen);
  const c=document.getElementById('bell-cnt');if(c){c.textContent=n>99?'99+':n;c.classList.toggle('on',n>0);}
  const b=document.getElementById('ev-count-badge');if(b){b.textContent=n||'';b.classList.toggle('hot',n>0);}
}
var _eventsOk=false;
function evDedupe(a){const k=new Set();return a.filter(e=>{const x=(e.kind||'')+'|'+(e.title||'')+'|'+(e.body||'')+'|'+(e.ticker||'');if(k.has(x))return false;k.add(x);return true;});}
async function loadEvents(){try{const g=_sessGen,r=await fetch('/api/events',{cache:'no-store'});if(!r.ok)return;const d=await r.json();if(g!==_sessGen)return;_events=evDedupe(d.events||[]);_eventsOk=true;updateEvBadge();}catch(e){}}
async function fetchEvents(){
  const g=_sessGen;await loadEvents();if(g!==_sessGen)return;
  const seen=evLastSeen();
  const el=document.getElementById('events-body');
  el.innerHTML=_events.length?_events.map(e=>`<div class="ev ${e.ts>seen?'new':''}"><div class="tt">${escH(e.title||'')}</div>${e.body?`<div class="bd">${escH(e.body).replace(/追高風險 (low|mid|high)/g,(m,k)=>'追高風險 '+({low:'低',mid:'中',high:'高'})[k])}</div>`:''}<div class="tm">${toTaipeiStr(e.ts)||''}${e.ticker?`　<a href="#" onclick="goToInstrument('${jsA(e.ticker)}');return false" style="color:var(--accent)">看個股</a>`:''}</div></div>`).join(''):'<div class="empty"><div class="empty-label">通知</div>還沒有通知，下次掃描出訊號後會出現在這裡</div>';
}
function markEventsRead(){
  const t=_events.length?_events[0].ts:new Date().toISOString();
  try{localStorage.setItem('dashEvSeen',t);}catch(e){}
  updateEvBadge();fetchEvents();
}
loadEvents();setInterval(()=>{if(!document.hidden)loadEvents();},60000);
/* 2026-12-07 隱私方案 B：持倉只給站主——等角色確認是站主才請求，會員不打必然 403 的請求（最多等 10 秒） */
(function x9PosBadge(n){if(document.documentElement.classList.contains('is-owner')){fetch('/api/positions').then(r=>{if(!r.ok)throw new Error(r.status);return r.json();}).then(d=>setEl('pos-count-badge',(d.open||[]).length)).catch(()=>setEl('pos-count-badge','—'));return;}if(n<40)setTimeout(()=>x9PosBadge(n+1),250);})(0);
/* ★ 2026-12-02 符合人性的操作（Codex 規劃 B1／B3）：
   ① 背景每 30 秒更新時，使用者正在打字、選取文字、剛捲動（2.5 秒內）或開著選單時，不重畫畫面（重畫會讓位置跳走、輸入被打斷），
      等使用者停下來再套用最新資料；最多延後 60 秒。② 重畫前後保留捲動位置。
   ③ 連線失敗不再每 30 秒跳一次英文錯誤（例如「HTTP 503」），改為一條固定的白話提示，附上畫面資料的時間，恢復後自動消失。 */
const _ui={scrollAt:0,pend:null,pendSince:0,okAt:0,shownAt:0,fails:0,seq:0};
document.addEventListener('scroll',()=>{_ui.scrollAt=Date.now();},{capture:true,passive:true});
document.addEventListener('touchmove',()=>{_ui.scrollAt=Date.now();},{capture:true,passive:true});
function userBusy(){
  try{
    const a=document.activeElement;
    if(a&&((/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)||a.isContentEditable)&&(a.id!=='gs-in'||a.value)))return 'typing';
    const sel=window.getSelection&&window.getSelection();if(sel&&!sel.isCollapsed&&String(sel).trim())return 'selecting';
    if(Date.now()-_ui.scrollAt<2500)return 'scrolling';
    if(document.querySelector('.side.open,.acct-menu.on,.amodal:not([hidden])'))return 'menu';
  }catch(e){}
  return '';
}
function _applyState(d){
  const c=document.getElementById('content'),y=c?c.scrollTop:0,wy=window.scrollY;
  _state=d;_signals=d.active_signals||[];   // 畫面使用的狀態在這裡一次提交（延後重畫時不會各區先後不一）
  renderAll(d);_ui.shownAt=Date.now();   // 畫面實際套用資料的時間（網路提示顯示這個，不是最後收到回應的時間）
  try{if(c&&c.scrollTop!==y)c.scrollTop=y;if(window.scrollY!==wy)window.scrollTo(0,wy);}catch(e){}
}
function _flushPending(){
  if(!_ui.pend)return;
  if(userBusy()&&Date.now()-_ui.pendSince<60000){setTimeout(_flushPending,1500);return;}
  const d=_ui.pend;_ui.pend=null;_applyState(d);
}
function netWarn(on){
  let b=document.getElementById('net-warn');
  if(!on){if(b)b.hidden=true;return;}
  if(!b){b=document.createElement('div');b.id='net-warn';b.setAttribute('role','status');
    b.style.cssText='position:sticky;top:env(safe-area-inset-top,0px);z-index:61;padding:8px 14px;font-size:13px;line-height:1.5;background:var(--s2);color:var(--t1);border-bottom:1px solid var(--line)';
    const c=document.getElementById('content')||document.body;c.prepend(b);}
  const t=_ui.shownAt?new Date(_ui.shownAt+8*3600e3).toISOString().slice(11,16):'';
  b.innerHTML=(navigator.onLine===false?'📶 目前沒有網路連線。':'⏳ 暫時連不上伺服器，正在自動重試。')+(t?` 畫面最後更新於台北 ${t}。`:'')+' <button type="button" class="btn" style="margin-left:6px" onclick="fetchState()">立即重試</button>';
  b.hidden=false;
}
window.addEventListener('online',()=>{try{fetchState();}catch(e){}});
async function fetchState(){
  const my=++_ui.seq;   // 只採用最新一次請求的結果，較慢回來的舊請求不覆蓋新畫面
  try{
    const ac=new AbortController(),tm=setTimeout(()=>ac.abort(),25000);
    const r=await fetch('/api/state',{cache:'no-store',signal:ac.signal});clearTimeout(tm);
    if(!r.ok)throw new Error('HTTP '+r.status);
    const d=await r.json();if(d.error)throw new Error(d.error);
    if(my!==_ui.seq)return;
    _ui.okAt=Date.now();_ui.fails=0;netWarn(false);
    if(_ui.rendered&&userBusy()){const first=!_ui.pend;_ui.pend=d;if(first){_ui.pendSince=Date.now();setTimeout(_flushPending,1500);}}
    else{_ui.pend=null;_ui.pendSince=0;_applyState(d);_ui.rendered=true;}
    dbWarn(d.db_ok===false);
  }catch(e){
    if(my!==_ui.seq)return;
    _ui.fails++;
    if(e&&/401/.test(String(e.message)))return;          // 未登入由登入牆處理
    netWarn(true);
  }
}
/* 2026-11-29 資料源備援總檢查 A7：資料庫讀取失敗時，勝率／訊號清單可能是「讀不到」而顯示成 0 或空白，用固定橫幅提醒（不用 toast，避免每 30 秒洗版） */
function dbWarn(on){
  let b=document.getElementById('db-warn');
  if(!on){if(b)b.hidden=true;return;}
  if(!b){b=document.createElement('div');b.id='db-warn';b.setAttribute('role','alert');
    b.style.cssText='position:sticky;top:env(safe-area-inset-top,0px);z-index:60;padding:8px 14px;font-size:13px;line-height:1.5;background:var(--s2);color:var(--warn);border-bottom:1px solid var(--line)';
    const c=document.getElementById('content')||document.body;c.prepend(b);}
  // 12/16 系統審查：「資料庫無法讀取」屬維運資訊，只給站主；會員只說明數字可能不完整（不是 0）
  b.textContent=document.documentElement.classList.contains('is-owner')
    ?'⚠️ 資料庫暫時無法讀取：勝率、訊號清單等數字可能不完整，並不是真的為 0 或沒有訊號。系統恢復後會自動更新。'
    :'部分統計暫時無法更新，畫面上的數字可能不完整（不是真的為 0），稍後會自動恢復。';
  b.hidden=false;
}
let _forceScanBusy=false;
async function forceScan(){
  /* 2026-12-02（Codex B4）：防連點；依伺服器回應判斷成功與否，不再一律當成功 */
  if(_forceScanBusy)return;_forceScanBusy=true;
  toast('正在送出掃描要求…');
  try{const r=await fetch('/api/scan/force',{method:'POST',headers:{'X-TS':'1'}});const j=await r.json().catch(()=>({}));
    if(!r.ok){toast(r.status===403||r.status===401?'只有站主可以啟動掃描':'掃描沒有啟動，請稍後再試');return;}
    toast(j.status==='already_scanning'?'已經有掃描正在進行，完成後會自動更新':'已開始掃描，約 20 分鐘完成，期間可以照常使用');setTimeout(fetchState,3000);}
  catch(e){toast('連不上伺服器，掃描沒有啟動');}
  finally{setTimeout(()=>{_forceScanBusy=false;},3000);}
}
