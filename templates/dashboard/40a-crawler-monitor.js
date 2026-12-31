/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-25 v2 資料抓取監控（站主，系統工具頁）：/api/admin/crawler。只顯示伺服器給的事實，缺的顯示「—」，不補值；文字一律 escH。
// 40a：共用小工具、讀取、總評、服務指標、需要你處理、學習與升級。40b：每份資料表格與 14 天格子、對帳、主機、即時動態。40c：細節抽屜與圖。
const _CRW_ST={ok:'正常',late:'晚到',stale:'只拿到舊日期',empty:'尚未公布',blocked:'被站方驗證擋下',bad:'內容不對',error:'連線失敗',
  invalid:'校驗不通過',fail:'失敗',warn:'需留意',none:'沒有紀錄',unknown:'未評估',abnormal:'日期異常'};
const _CRW_CK={pass:'通過',warn:'需留意',fail:'不通過',skip:'未評估'};
const _CRW_H={ok:'正常',warn:'需留意',fail:'異常',unknown:'未評估'};
const _CRW_HOST={ok:'正常',warn:'不穩',down:'中斷',limited:'額度已滿',unknown:'還沒連過'};
const _CRW_CAD={daily:'每日',intraday:'盤中',monthly:'每月',quarterly:'每季',weekly:'每週',yearly:'每年',event:'有事件時'};
const _CRW_LV={high:'優先處理',mid:'留意',low:'觀察中'};
const _CRW_INC={open:'處理中',ack:'已知道',resolved:'已恢復',covered:'其他來源已供應',waiting:'等官方公布'};
const _CRW_KIND={blocked:'被站方驗證擋下',bad:'內容格式不對',error:'連線失敗或逾時',empty:'試抓時還沒公布',stale:'只拿到舊日期',invalid:'校驗不通過'};
let _crwBusy=false,_crwLast=null,_crwF='all',_crwRetry=0,_crwTab='infl',_crwDrawerKey=null,_crwDrawerFrom=null;
function _crwTime(t,withDate){if(!t)return '—';const d=new Date(Number(t)*1000);if(isNaN(d))return '—';
  const o={timeZone:'Asia/Taipei',hour:'2-digit',minute:'2-digit',hour12:false};if(withDate!==false){o.month='2-digit';o.day='2-digit';}
  return d.toLocaleString('zh-TW',o);}
function _crwAgo(t){if(!t)return '';const s=Date.now()/1000-Number(t);if(!(s>=0))return '';
  return s<90?'剛剛':s<3600?Math.round(s/60)+' 分鐘前':s<86400?Math.round(s/3600)+' 小時前':Math.round(s/86400)+' 天前';}
function _crwSecs(s){if(s==null)return '—';s=Number(s);return s<90?Math.round(s)+' 秒':s<5400?Math.round(s/60)+' 分鐘':s<172800?Math.round(s/3600)+' 小時':Math.round(s/86400)+' 天';}
function _crwHM(m){if(m==null)return '—';m=Math.round(Number(m));return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');}
function _crwMs(ms){if(ms==null)return '—';ms=Number(ms);return ms<1000?Math.round(ms)+' 毫秒':(ms/1000).toFixed(ms<10000?1:0)+' 秒';}
function _crwN(v,d){if(v==null||v==='')return '—';const n=Number(v);return isFinite(n)?n.toLocaleString('zh-TW',{maximumFractionDigits:d==null?0:d}):'—';}
function _crwSt(st,label){const k=String(st||'unknown').replace(/[^a-z]/g,'');
  return `<span class="crw-st" data-st="${k}">${escH(label||_CRW_ST[k]||_CRW_CK[k]||'未評估')}</span>`;}
function _crwItem(k){return ((_crwLast||{}).items||[]).find(i=>i.key===k);}
async function _crwPost(path,body){
  const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(body)});
  let j={};try{j=await r.json();}catch(e){}
  if(!r.ok)throw new Error(j.error||(r.status===401||r.status===403?'沒有權限（請用站主帳號登入）':'沒有存成功'));return j;}

function _crwClear(){_crwLast=null;if(typeof dgTodo==='function')dgTodo('crw',0);try{_crwDrawerClose();}catch(e){}
  ['crw-slo','crw-inc','crw-prop','crw-cross','crw-hosts','crw-p-infl','crw-p-ev','crw-p-diag','crw-body','crw-lic-other','crw-tune','crw-tune-n','crw-clean','crw-clean-n','crw-rev','crw-rev-n','mi-out','eng-body','eng-n'].forEach(id=>{const e=document.getElementById(id);if(e)e.innerHTML='';});
  const v=document.getElementById('crw-verdict');if(v)v.innerHTML='';}
async function fetchCrawler(manual){
  const v=document.getElementById('crw-verdict');if(!v||_crwBusy)return;_crwBusy=true;
  if(manual){_crwRetry=0;v.setAttribute('aria-busy','true');}
  try{
    const r=await fetch('/api/admin/crawler',{cache:'no-store'});
    if(r.status===401){_crwClear();if(typeof adLock==='function'){adLock('登入已逾時，請重新登入。');}
      v.innerHTML='<p class="crw-load">後台登入已逾時，請重新輸入後台密碼。</p>';return;}
    if(r.status===403){_crwClear();v.innerHTML='<p class="crw-load">只有站主帳號看得到這一區（請用站主帳號登入）。</p>';return;}
    const d=await r.json().catch(()=>({}));
    if(r.status===503&&(d.code==='load_pending'||d.pending)&&_crwRetry<3){_crwRetry++;
      v.innerHTML='<p class="crw-load">監控資料整理中，10 秒後自動再讀一次…</p>';setTimeout(()=>fetchCrawler(false),10000);return;}
    if(!r.ok||d.error){v.innerHTML=`<p class="crw-load">${escH(d.error||'監控資料暫時無法讀取')}，請稍後按「重新整理」。${_crwLast?'下方是 '+escH(_crwTime(_crwLast.at))+' 的舊資料。':''}</p>`;if(typeof dgTodo==='function')dgTodo('crw',null);return;}
    _crwRetry=0;_crwLast=d;_crwRenderAll();
  }catch(e){v.innerHTML='<p class="crw-load">監控資料暫時無法讀取（網路或伺服器忙），請稍後按「重新整理」。</p>';if(typeof dgTodo==='function')dgTodo('crw',null);}
  finally{_crwBusy=false;v.removeAttribute('aria-busy');}
}
function _crwRenderAll(){const d=_crwLast;if(!d)return;
  const at=document.getElementById('crw-at');
  if(at)at.textContent='更新於 '+_crwTime(d.at)+(d.stale?'（沿用 '+_crwTime(d.fetched_at)+' 的資料）':'')+'，系統 '+_crwTime(d.boot_at)+' 啟動';
  _crwVerdict(d);_crwSlo(d);_crwIncidents(d);_crwProposals(d);_crwTable(d);if(typeof _crwLicOther==='function')_crwLicOther(d);if(typeof _crwQuality==='function')_crwQuality(d);if(typeof _crwSpeed==='function')_crwSpeed(d);if(typeof _crwTune==='function'){_crwTune(d.tune);_crwClean(d.clean);_crwReview(d.review);}_crwCross(d);_crwHosts(d);_crwLive(d);
  const m=document.getElementById('crw-mode');if(m)m.textContent=d.mode||'';
  if(typeof dgBadge==='function'){const op=(d.incidents||[]).filter(x=>x.state==='open').length,pr=((d.proposals||{}).open||[]).length;
    dgBadge('crw',op+pr,(d.incidents||[]).some(x=>x.state==='open'&&x.level==='high')?'alert':'warn');}
  if(typeof dgFoldInit==='function')dgFoldInit();
  if(typeof dgTodo==='function')dgTodo('crw',(d.incidents||[]).filter(x=>!x.hidden&&x.state==='open').map(x=>({lv:x.level==='high'?'fail':'warn',b:x.item_name,t:`${x.source_name}，${_CRW_KIND[x.kind]||x.kind}，累計 ${x.count} 次${x.advice?'。下一步：'+x.advice:''}`,go:'#crw-inc'}))
    .concat(((d.proposals||{}).open||[]).length?[{lv:'info',b:`系統提了 ${d.proposals.open.length} 項改善`,t:'按「同意」只是記下決定，不會自己改程式。',go:'#crw-prop'}]:[]));
  if(_crwDrawerKey)_crwDrawerFill(_crwDrawerKey);}

function _crwRing(score,verdict){
  const R=34,C=2*Math.PI*R,f=score==null?0:Math.max(0,Math.min(100,score))/100;
  const col=verdict==='ok'?'var(--ok)':verdict==='fail'?'var(--alert)':verdict==='warn'?'var(--warn)':'var(--t3)';
  return `<svg class="crw-ring" viewBox="0 0 84 84" role="img" aria-label="健康分數 ${score==null?'未評估':score+' 分（滿分 100）'}">`
    +`<title>健康分數 ${score==null?'未評估':score}</title><circle class="crw-trk" cx="42" cy="42" r="${R}" stroke-width="8"/>`
    +(score==null?'':`<circle class="crw-val" cx="42" cy="42" r="${R}" stroke-width="8" stroke="${col}" stroke-dasharray="${(C*f).toFixed(1)} ${C.toFixed(1)}"/>`)
    +`<text class="crw-num" x="42" y="46" text-anchor="middle">${score==null?'—':score}</text><text class="crw-cap" x="42" y="60" text-anchor="middle">健康分數</text></svg>`;}
function _crwVerdict(d){const el=document.getElementById('crw-verdict');const h=d.health||{};const c=h.counts||{};
  el.dataset.v=h.verdict||'unknown';
  const drv=(h.drivers||[]).map(x=>`<li>${_crwSt(x.st==='fail'?'fail':'warn',_CRW_H[x.st]||'')} <button type="button" data-open="${escH(x.key)}">${escH(x.name)}</button>：${escH(x.reason||'')}</li>`).join('');
  el.innerHTML=_crwRing(h.score,h.verdict)
    +`<div class="crw-v-main"><strong>${escH(h.text||'—')}</strong>${drv?'<ul aria-label="主要原因">'+drv+'</ul>':''}</div>`
    +`<div class="crw-counts" aria-label="各狀態份數">`
    +[['ok','正常'],['warn','需留意'],['fail','異常'],['none','未評估']].map(([k,l])=>`<span><i class="crw-dot" data-st="${k==='warn'?'late':k}"></i> <b>${c[k==='none'?'unknown':k]||0}</b>${l}</span>`).join('')+'</div>';}

function _crwSpark(series,target){if(!series)return '';const n=series.length,W=140,H=30,bw=W/n;
  let s=`<svg class="crw-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">`;
  const ty=H-2-(H-4)*(target/100);s+=`<line class="crw-tg" x1="0" x2="${W}" y1="${ty.toFixed(1)}" y2="${ty.toFixed(1)}"/>`;
  series.forEach((v,i)=>{const x=i*bw+1,w=Math.max(2,bw-2);
    if(v==null){s+=`<rect class="crw-nil" x="${x.toFixed(1)}" y="${H-4}" width="${w.toFixed(1)}" height="3"/>`;return;}
    const h=Math.max(2,(H-4)*v/100);s+=`<rect class="crw-b${v<target?' crw-lo':''}" x="${x.toFixed(1)}" y="${(H-2-h).toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="1"/>`;});
  return s+'</svg>';}
function _crwSlo(d){const el=document.getElementById('crw-slo');if(!el)return;
  el.innerHTML=(d.slo||[]).map(k=>{const v=k.value,hot=v==null?'':v>=k.target?'':(v>=k.target-5?'warn':'fail');
    const days=(k.series||[]).filter(x=>x!=null).length;
    const sub=k.series?(days?`近 14 天中 ${days} 個交易日有紀錄`:'每日紀錄從今天開始累積，滿 1 個交易日後顯示'):(k.frac?k.frac+' 項':'');
    const tbl=k.series?`<details class="crw-more"><summary>看每日數字</summary><table class="crw-mini"><tr><th>日期</th><th class="crw-r">數值</th></tr>${(d.days||[]).map((dd,i)=>`<tr><td>${escH(dd.md)}（${escH(dd.wd)}）${dd.kind!=='trade'?'休市':''}</td><td class="crw-r">${k.series[i]==null?'—':escH(String(k.series[i]))+'%'}</td></tr>`).join('')}</table></details>`:'';
    return `<div class="crw-kpi" data-hot="${hot}"><div class="crw-lab">${escH(k.label)}<span>目標 ${escH(String(k.target))}%</span></div>`
      +`<div class="crw-big">${v==null?'—':escH(String(v))}<small>${v==null?'':'%'}</small></div>${k.series?_crwSpark(k.series,k.target):(v==null?'':`<div class="crw-prog" role="img" aria-label="${escH(String(v))}%"><i style="width:${Math.max(0,Math.min(100,v))}%"></i></div>`)}`
      +`<div class="crw-kh">${escH(k.help||'')}${sub?'；'+escH(sub):''}</div>${tbl}</div>`;}).join('');}

function _crwIncCard(x){const done=x.state!=='open';const fb=x.feedback;
  const facts=[`${x.days} 天、累計 ${x.count} 次`,`第一次 ${_crwTime(x.opened_at)}`,`最近 ${_crwTime(x.last_at)}（${_crwAgo(x.last_at)}）`];
  if(x.covered_by)facts.push(`目前由 ${x.covered_by} 供應，資料是最新的`);
  if(x.resolved_at)facts.push(`${_crwTime(x.resolved_at)} 恢復`);
  return `<li class="crw-card" data-lv="${done?'done':escH(x.level)}">`
    +`<div class="crw-ct"><b>${escH(x.item_name)}</b><span class="mut">${escH(x.source_name)}，${escH(_CRW_KIND[x.kind]||x.kind)}</span>`
    +`<span class="crw-lvl">${done?_crwSt(x.state==='ack'?'ack':'resolved',_CRW_INC[x.state]||x.state):escH(_CRW_LV[x.level]||'')}</span></div>`
    +`<div class="crw-facts">${facts.map(f=>'<span>'+escH(f)+'</span>').join('')}</div>`
    +(x.err?`<div class="crw-err">最近錯誤：${escH(x.err)}</div>`:'')
    +(x.advice?`<div class="crw-nx">下一步：${escH(x.advice)}</div>`:'')
    +(x.impact?`<div class="crw-im">抓不到時會員看到：${escH(x.impact)}</div>`:'')
    +`<div class="crw-acts" data-inc="${escH(x.id)}">`
    +(done?'':`<button type="button" class="crw-pri" data-fb="ack">已知道</button><button type="button" data-fb="expected">預期內</button><button type="button" data-fb="false">誤報</button><button type="button" data-fb="real">真問題</button>`)
    +`<button type="button" data-open="${escH(x.item)}">看細節</button>`
    +(fb?`<span class="crw-fb">你在 ${escH(_crwTime(fb.at))} 標「${escH(fb.label_zh||'')}」${fb.note?'：'+escH(fb.note):''}</span>`:'')
    +`</div></li>`;}
function _crwIncidents(d){const el=document.getElementById('crw-inc');if(!el)return;const all=d.incidents||[];
  const open=all.filter(x=>!x.hidden),rest=all.filter(x=>x.hidden);
  document.getElementById('crw-inc-n').textContent=open.length?`${open.length} 件待處理`:'';
  let h=open.length?'<ul class="crw-cards">'+open.map(_crwIncCard).join('')+'</ul>'
    :'<p class="crw-none">目前沒有待處理事項。'+(rest.length?'最近的異常都已恢復、已有其他來源供應，或你已確認過，在下方可以看到。':'近 3 天沒有失敗紀錄。')+'</p>';
  if(rest.length)h+=`<details class="crw-more"><summary>已恢復、其他來源已供應或已確認的（${rest.length}）</summary><ul class="crw-cards">${rest.map(_crwIncCard).join('')}</ul></details>`;
  el.innerHTML=h;}

// 12/28 學習結果：一種學習一列。比什麼、累積到哪、目前誰贏；樣本不夠就寫還在累積，不先下結論
function _crwLearn(cs){if(!(cs||[]).length)return '';
  return '<ul class="crw-lc" aria-label="學習結果">'+cs.map(c=>{const pc=c.have==null?null:Math.min(100,c.have/c.need*100);
    return `<li data-s="${escH(c.state)}"><div class="crw-lh"><b>${escH(c.name)}</b><span class="crw-ls">${escH(c.state_zh)}</span></div>`
      +`<p>${escH(c.learns)}</p>`
      +`<div class="crw-lp"><i aria-hidden="true"><i style="width:${pc==null?0:pc.toFixed(1)}%"></i></i><span>${c.have==null?'—':escH(String(c.have))}／${escH(String(c.need))} ${escH(c.unit)}</span></div>`
      +(c.lines||[]).map(x=>`<p class="crw-ln2">${escH(x)}</p>`).join('')
      +`<details class="crw-more"><summary>怎麼比</summary><dl><dt>對照的固定做法</dt><dd>${escH(c.fixed)}</dd><dt>比什麼</dt><dd>${escH(c.metric)}</dd><dt>怎樣才算贏</dt><dd>${escH(c.win)}</dd></dl>`
      +((c.more||[]).length?`<ul>${c.more.map(x=>`<li>${escH(x)}</li>`).join('')}</ul>`:'')+`</details></li>`;}).join('')+'</ul>';}
function _crwPropCard(p,done){
  return `<li class="crw-card" data-lv="${done?'done':'mid'}"><div class="crw-ct"><span class="crw-badge">${escH(p.type_zh||'提議')}</span><b>${escH(p.item_name||'—')}</b>`
    +(done?`<span class="crw-lvl">${escH(p.status_zh||'')}</span>`:'')+`</div>`
    +`<div class="crw-nx">${escH(p.text||'')}</div>`
    +(p.evidence?`<div class="crw-err">依據：${escH(p.evidence)}</div>`:'')
    +(p.effect?`<div class="crw-im">預期效果：${escH(p.effect)}</div>`:'')
    +(done?`<div class="crw-im">${escH(_crwTime(p.decided_at))} 決定${p.note?'：'+escH(p.note):''}${p.pr?'，PR #'+escH(String(p.pr)):''}${p.gone?'（目前條件已消失）':''}</div>`
      +(p.after?`<div class="crw-af" data-s="${escH(p.after.state)}">${escH(p.after.text)}</div>`:'')
      +(p.gone?'':`<div class="crw-acts" data-prop="${escH(p.id)}"><button type="button" data-dec="pending">改回待決定</button></div>`)
    :`<div class="crw-acts" data-prop="${escH(p.id)}"><input type="text" maxlength="200" placeholder="備註（選填）" aria-label="備註"><button type="button" class="crw-pri" data-dec="approved">同意，開 PR</button><button type="button" data-dec="rejected">不採用</button></div>`)
    +`</li>`;}
function _crwProposals(d){const el=document.getElementById('crw-prop');if(!el)return;const P=d.proposals||{},o=P.open||[],dn=P.decided||[];
  document.getElementById('crw-prop-n').textContent=o.length?`${o.length} 則待決定`:'';
  const learnt=(d.items||[]).filter(i=>(i.learned||{}).days).map(i=>`${i.name} ${i.learned.days} 天（中位數 ${i.learned.p50}）`);
  let h=_crwLearn(d.cards)+'<h4 class="crw-h4">提議</h4>'+(o.length?'<ul class="crw-cards">'+o.map(p=>_crwPropCard(p,false)).join('')+'</ul>'
    :'<p class="crw-none">目前沒有提議。來源排名要每個來源各有 5 次以上紀錄、公布時間要累積 5 個交易日，才會提出。</p>');
  h+=`<p class="crw-help" style="margin-top:10px">已經學到的公布時間：${learnt.length?escH(learnt.join('；')):'還沒有（每天官方到齊時記一次）'}</p>`;
  if(dn.length)h+=`<details class="crw-more"><summary>已決定的提議（${dn.length}）</summary><ul class="crw-cards">${dn.map(p=>_crwPropCard(p,true)).join('')}</ul></details>`;
  el.innerHTML=h;}

document.addEventListener('click',async e=>{
  const b=e.target.closest('#crw-panel [data-fb],#crw-panel [data-dec]');if(!b)return;
  const box=b.closest('.crw-acts');if(!box)return;b.disabled=true;
  try{
    if(b.dataset.fb){const j=await _crwPost('/api/admin/crawler/feedback',{id:box.dataset.inc,label:b.dataset.fb});toast('已記下：'+(j.label_zh||''));}
    else{const inp=box.querySelector('input');const j=await _crwPost('/api/admin/crawler/decide',{id:box.dataset.prop,status:b.dataset.dec,note:inp?inp.value:''});
      toast('已記下：'+(j.status_zh||''));}
    fetchCrawler(true);
  }catch(err){toast(String(err.message||'沒有存成功'));b.disabled=false;}
});
/*owner-only:end*/
