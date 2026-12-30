/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-27 每週學習摘要與提案卡（站主，/api/learning/weekly）。按鈕只記下決定，不會改任何策略設定。
var _wkLast=null;
const _wkR=v=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(3)+' R';
const _WK_ST={approved:'同意研究',rejected:'不採用',pending:'待決定'};
async function loadWeekly(){
  const el=document.getElementById('ad-weekly');if(!el)return;
  const x=await lrnGet('/api/learning/weekly');
  if(x.r&&x.r.status===401)return;   /* 登入逾時由學習頁主要請求處理 */
  const e=lrnErrOf(x);
  if(e){el.innerHTML=`<div class="empty">每週學習摘要載入失敗：${esc2(e)} <button class="btn sm" type="button" onclick="loadWeekly()">重試</button></div>`;return;}
  _wkLast=x.j;_wkDraw();}
function _wkCard(c){
  const st=c.status&&c.status!=='pending'?c.status:'',id=escH(jsA(c.id));
  return `<li class="wk-c"${st?` data-st="${st}"`:''}><small>${escH(c.kind)}</small><b>${escH(c.title)}</b><p>${escH(c.evidence)}</p><p class="wk-ask">${escH(c.ask)}</p><div class="wk-act">`
    +(st?`<span>${_WK_ST[st]}　${escH(String(c.decided_at||'').slice(5).replace('-','/'))}</span><button class="btn sm" type="button" onclick="wkDecide('${id}','pending',this)">改回待決定</button>`
        :`<button class="btn sm" type="button" onclick="wkDecide('${id}','approved',this)">同意研究</button><button class="btn sm" type="button" onclick="wkDecide('${id}','rejected',this)">不採用</button>`)
    +'</div></li>';}
function _wkDraw(){
  const el=document.getElementById('ad-weekly'),j=_wkLast;if(!el||!j)return;
  const d=j.latest;
  if(!d){el.innerHTML='<p class="wk-t">第一份摘要會在週六上午 10:18 產生。</p>';return;}
  const p=d.performance,s=d.score,E=d.experiments,C=d.cards||[],wait=C.filter(c=>!c.status||c.status==='pending').length;
  const cmp=!p||p.recent_avg_r==null?'還沒有足夠的已結算樣本。'
    :`最近 ${escH(p.recent_from.slice(5).replace('-','/'))}～${escH(p.recent_to.slice(5).replace('-','/'))} 已結算完整的訊號日，做多平均 <b>${_wkR(p.recent_avg_r)}</b>（${p.recent_n} 筆）`
      +(p.older_avg_r==null?'，更早的還不夠比較。':`；更早平均 ${_wkR(p.older_avg_r)}（${p.older_n} 筆）。`
        +(p.p==null?'天數還不夠判定差異。':p.p<0.05?`差 ${_wkR(p.diff)}，差異明顯。`:'差異在正常波動範圍內。'))
      +(p.waiting_days?`另有 ${p.waiting_days} 個訊號日還沒結算完，沒有算進來。`:'');
  const row=e=>`<tr><th scope="row">${escH(e.id)} ${escH(e.name)}</th><td>${escH(e.verdict_zh)}</td><td class="r">${e.n??'—'}／${e.need_n}</td><td class="r">${e.days??'—'}／${e.need_days}</td></tr>`;
  el.innerHTML=`<p class="wk-t">${escH(d.week)}，${escH(d.at.slice(5).replace('-','/'))} 產生。${C.length?(wait?`<b>${wait} 張提案等你決定。</b>`:'提案都決定了。'):'<b>這週沒有需要你決定的提案。</b>'}</p>`
    +(C.length?`<ul class="wk-l">${C.map(_wkCard).join('')}</ul><p class="wk-n">按鈕只記下決定，不會改門檻、評分或風控。</p>`:'')
    +`<h4>近期表現</h4><p>${cmp}</p>`
    +`<h4>評分有效性</h4><p>${s&&s.spearman!=null?`做多 ${s.n} 筆：${escH(s.verdict||'')}`:s?escH(s.note||'樣本還不夠判定'):'本週未完成計算。'}</p>`
    +(d.prev_week?`<h4>和 ${escH(d.prev_week)} 不同的地方</h4>`+((d.changes||[]).length?`<ul class="wk-ch">${d.changes.map(x=>`<li>${escH(x)}</li>`).join('')}</ul>`:'<p>沒有變化。</p>'):'')
    +(E&&E.length?`<details><summary>${E.length} 個實驗的進度</summary><div class="wk-sc"><table class="wk-tb"><thead><tr><th>實驗</th><th>判定</th><th class="r">樣本</th><th class="r">訊號日</th></tr></thead><tbody>${E.map(row).join('')}</tbody></table></div></details>`:'')
    +(d.factors&&d.factors.length?`<details><summary>${d.factors.length} 個穩定的因子</summary><p>${d.factors.map(f=>`${escH(f.factor)}（ICIR ${f.icir==null?'—':Number(f.icir).toFixed(2)}，${f.days} 天）`).join('、')}</p></details>`:'')
    +((d.failed||[]).length?`<p class="wk-n">本週未完成計算：${d.failed.map(escH).join('、')}。週日會再算一次。</p>`:'')
    +((j.history||[]).length?`<details><summary>前 ${j.history.length} 週</summary><ul class="wk-ch">${j.history.map(h=>`<li>${escH(h.week)}：提案 ${h.cards} 張，變化 ${(h.changes||[]).length} 項</li>`).join('')}</ul></details>`:'');}
async function wkDecide(id,st,btn){
  const c=((_wkLast&&_wkLast.latest||{}).cards||[]).find(x=>x.id===id);if(!c)return;
  btn.disabled=true;
  try{
    const r=await fetch('/api/learning/weekly/decide',{method:'POST',headers:Object.assign({'Content-Type':'application/json'},TS_H),body:JSON.stringify({id,status:st})});
    const j=await r.json().catch(()=>({}));
    if(!r.ok){toast(j.error||'決定沒有存成功，請再按一次');return;}
    c.status=j.status;c.decided_at=j.decided_at;_wkDraw();
  }catch(e){toast('沒有連上伺服器，請再按一次');}
  finally{btn.disabled=false;}}
/*owner-only:end*/
