/*lazy:start stk*/
/* 2026-12-27 個股比較：2～4 檔並排看走勢與數字。資料來自個股研究同一支 API，只在瀏覽器換算，不補值。 */
/*lazy:end*/
const CP_MAX=4,CP_CODE=/^[0-9][0-9A-Z]{3,6}$/,CP_COL=['var(--ink)','var(--kl-c1)','var(--amber)','var(--kl-c3)'],CP_DASH=['','7 4','2 4','10 3 2 3'];
/*lazy:start stk*/
const CP_RNG=[[1,'1 個月'],[3,'3 個月'],[6,'半年'],[12,'1 年'],[36,'3 年']];
/*lazy:end*/
var _cp={codes:null,rng:6,s:{},ix:null,hit:[],q:''};
function cpRead(){if(_cp.codes)return;let a=[];try{a=JSON.parse(localStorage.getItem('tsCompare')||'[]');}catch(e){}_cp.codes=cpClean(a);}
const cpClean=a=>[...new Set((Array.isArray(a)?a:[]).map(x=>String(x).toUpperCase()).filter(x=>CP_CODE.test(x)))].slice(0,CP_MAX);
const cpHash=()=>{cpRead();return '#compare'+(_cp.codes.length?'/'+_cp.codes.join(','):'');};
function cpSet(a){_cp.codes=cpClean(a);_cp.ix=null;try{localStorage.setItem('tsCompare',JSON.stringify(_cp.codes));}catch(e){}
  if(window._curPage==='compare'){try{hsRep(cpHash(),'compare');}catch(e){}if(typeof cpDraw==='function')cpDraw();}}
/*lazy:start stk*/
function cpAdd(c){cpRead();if(_cp.codes.includes(c)){toast('已經在比較清單裡');return;}if(_cp.codes.length>=CP_MAX){toast(`最多比較 ${CP_MAX} 檔，請先移除一檔`);return;}
  _cp.hit=[];_cp.q='';const i=document.getElementById('cp-in');if(i)i.value='';cpSet([..._cp.codes,c]);}
function cpDel(c){cpSet(_cp.codes.filter(x=>x!==c));}
function cpFrom(c){cpRead();if(!_cp.codes.includes(c))cpSet([c,..._cp.codes].slice(0,CP_MAX));go('compare');}
/* 讀一檔：後端回「背景讀取中」就再試，最多 3 次；換身分後才回來的結果丟掉 */
function cpLoad(c,force){const o=_cp.s[c];if(o&&!force&&(o.st==='load'||(o.st==='ok'&&Date.now()-o.t<3e5)))return;const s=_cp.s[c]={st:'load',d:null,t:0},g=_sessGen;
  (async()=>{let d=await rsJson('/api/instruments/'+c);for(let k=0;k<3&&d&&d.pending;k++){await new Promise(r=>setTimeout(r,4000));d=await rsJson('/api/instruments/'+c);}
    if(!d||d.error){s.st='err';s.m=d&&!d.pending&&!d.load_failed&&!d._srv?d.error:'';return;}s.d=d;const b=v5Bars('d',d);s.raw=b.raw;s.bars=b.map(x=>({d:x.d,c:x.c}));s.t=Date.now();s.st='ok';})()
  .catch(()=>{s.st='err';}).then(()=>{if(g===_sessGen&&_cp.s[c]===s&&window._curPage==='compare')cpBody();});}
/* 各檔都有收盤的日子，取所選區間；第一天當 0% */
function cpSeries(L,mon){const M=L.map(s=>new Map(s.bars.map(x=>[x.d,x.c]))),all=L[0].bars.map(x=>x.d).filter(d=>M.every(m=>m.has(d)));if(all.length<2)return null;
  const e=new Date(all[all.length-1]+'T00:00:00Z'),y=e.getUTCFullYear(),m=e.getUTCMonth()-mon,ld=new Date(Date.UTC(y,m+1,0)).getUTCDate(),from=new Date(Date.UTC(y,m,Math.min(e.getUTCDate(),ld))).toISOString().slice(0,10);
  const ds=all.filter(d=>d>=from);if(ds.length<2)return null;
  const skip=new Set(L.flatMap(s=>s.bars.map(x=>x.d)).filter(d=>d>=ds[0]&&d<=ds[ds.length-1])).size-ds.length;   /* 有的股票有、有的沒有收盤的日子 */
  return {ds,skip,from,short:all[0]>from,p:M.map(q=>{const a=q.get(ds[0]);return ds.map(d=>(q.get(d)/a-1)*100);})};}
/* 期間最大跌幅：從期間內的高點到之後低點，最深的一次 */
const cpDd=p=>{let h=-Infinity,m=0;p.forEach(v=>{const x=1+v/100;h=Math.max(h,x);m=Math.min(m,x/h-1);});return m*100;};
/* 財報：最新一季的今年累計與季末數字；月營收金額（千元）取表上最新一個月 */
function cpFin(d){const Q=(((d.fin_series||{}).quarters)||{}).quarters||[],R=[...Q].reverse();return {i:R.find(q=>(q.cum||{}).eps!=null||q.gm_ytd!=null||q.om_ytd!=null)||{},b:R.find(q=>q.debt!=null||q.bvps!=null)||{},t:((d.fin_series||{}).quarters||{}).eps_ttm||null};}
const cpPd=p=>p?p.slice(0,4)+' '+p.slice(4):'';
function cpRev(d){const m=((((d.fin_series||{}).revenue_table)||{}).months||[]).filter(x=>x.revenue!=null).at(-1);return m||null;}
const cpCap=d=>{const n=v5Num((d.board_holding||{}).issued),c=v5Num((d.info||{}).close);return n>0&&c>0?n*c:null;};
/* 近 5 日合計用後端算好的（中間缺一個交易日就不給），不在這裡自己加 */
function cpInst(d,k){return v5Num(((d.inst||{}).sum5||{})[k]);}
const cpNm=c=>{const s=_cp.s[c],i=((s||{}).d||{}).info||{};return i.name||((_wl||[]).find(x=>x.code===c)||{}).name||'';};
function cpLoadPage(){cpRead();cpDraw();}
function cpDraw(){const el=document.getElementById('cp');if(!el)return;_cp.codes.forEach(c=>cpLoad(c));
  el.className='v4o';el.innerHTML=`<section class="cp-top"><div class="cp-add"><label for="cp-in">加入股票</label><input id="cp-in" type="search" autocomplete="off" placeholder="輸入代號或名稱" value="${v5E(_cp.q)}" oninput="cpQ(this.value)" onkeydown="if(event.key==='Enter'&&!event.isComposing&&_cp.hit[0])cpAdd(_cp.hit[0].code)"></div>
    <div id="cp-chips"></div><div id="cp-hit" class="cp-hit" aria-live="polite"></div></section><div id="cp-body"></div>`;cpBody();}
let _cpT;function cpQ(q){_cp.q=q=q.trim();clearTimeout(_cpT);if(!q){_cp.hit=[];cpHit();return;}
  _cpT=setTimeout(async()=>{const d=await _gsFetch(q);if(q!==_cp.q)return;_cp.hit=((d&&d.items)||[]).filter(x=>CP_CODE.test(x.code||'')).slice(0,6);cpHit(d?(_cp.hit.length?'':'找不到符合的股票'):'搜尋暫時沒有回應，請再試一次');},250);}
const cpBtn=x=>`<button type="button" class="cp-b" onclick="cpAdd('${jsA(x.code)}')">${v5E(x.name||'')} <span>${v5E(x.code)}</span></button>`;
function cpHit(msg){const e=document.getElementById('cp-hit');if(e)e.innerHTML=_cp.hit.length?_cp.hit.map(cpBtn).join(''):msg?`<p>${msg}</p>`:'';}
/* 12/28 還沒選股票時（個股查詢、個股比較）：自選股與成交金額最大的股票，附走勢與價格，點一列就開或加入 */
const _sq={t:0,wl:null};
async function stkList(id,fn,skip){
  const el=document.getElementById(id);if(!el)return;
  if(!_sq.wl)el.innerHTML='<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';
  if(!_sq.wl||Date.now()-_sq.t>60e3){try{let r=await fetch('/api/my/watchlist?view=cards',{cache:'no-store'});if(r.status===503&&!(window._me&&_me.user))r=await fetch('/api/watchlist/cards',{cache:'no-store'});
    _sq.wl=r.ok?((await r.json()).items||[]):[];_sq.t=Date.now();}catch(e){_sq.wl=_sq.wl||[];}}
  const rk=await x6Get('/api/market/rankings'),M=(rk&&rk.markets)||{},mis=!!(rk&&rk.dates_mismatch),out=new Set(skip||[]),e=document.getElementById(id);if(!e)return;
  const W=_sq.wl.filter(x=>x.code&&!out.has(x.code)).slice(0,10),T=[...((M.TSE||{}).value||[]),...(mis?[]:(M.OTC||{}).value||[])].filter(x=>x.code&&!out.has(x.code)).sort((a,b)=>(b.value_yi||0)-(a.value_yi||0)).slice(0,10);
  if(!W.length&&!T.length){e.innerHTML=rk?'<p class="cp-none">輸入代號或名稱就能開始。</p>':`<p class="cp-none" role="status">自選股與成交排行暫時無法讀取，可以直接輸入代號或名稱。${reBtn}</p>`;return;}
  const row=(c,n,mid,p,g)=>`<li><button type="button" onclick="${fn}('${jsA(v5E(c))}')"><span class="n">${v5E(n||c)}<small>${v5E(c)}</small></span>${mid}<b>${p==null?'—':v5F(p)}</b><i class="${v5C(g)}">${x6Pct(g)}</i></button></li>`;
  const sp=x=>{const d=v4oLine(x.spark,88,28,3);return `<span class="g">${d?`<svg viewBox="0 0 88 28" aria-hidden="true"><path d="${d}"/></svg>`:''}</span>`;},qd=[...new Set(W.map(x=>x.quote_date).filter(Boolean))].sort(),d1=qd.length?x6Md(qd[qd.length-1]):'';
  e.innerHTML=(W.length?`<section><h2>自選股<small>${d1?v5E(d1)+'，':''}線是近 20 日</small></h2><ul>${W.map(x=>row(x.code,x.name,sp(x),x.price,x.change_pct)).join('')}</ul></section>`:'')
    +(T.length?`<section><h2>成交金額最大<small>${v5E(x6RkLbl(rk,mis?'TSE':'ALL'))}，上市${mis?'':'＋上櫃'}，億元</small></h2><ul>${T.map(x=>row(x.code,x.name,`<span class="v">${v5F(x.value_yi,1)}</span>`,x.close,x.change_pct)).join('')}</ul></section>`:'');
}
function cpBody(){const b=document.getElementById('cp-body'),ch=document.getElementById('cp-chips');if(!b||!ch)return;cpHit();const C=_cp.codes;
  ch.innerHTML=C.length?`<div class="cp-chips">${C.map((c,i)=>`<span class="cp-chip">${cpKey(i)}<button type="button" class="cp-go" onclick="goToInstrument('${jsA(c)}')">${v5E(cpNm(c)||c)} <small>${c}</small></button><button type="button" class="cp-x" onclick="cpDel('${jsA(c)}')" aria-label="移除 ${v5E(cpNm(c))} ${c}">×</button></span>`).join('')}</div>`:'';
  if(C.length<2){b.innerHTML=(C.length?'<p class="cp-none">再加入一檔就能開始比較。</p>':'')+'<div class="sq" id="sq-c"></div>'+(C.length?mcHtml(C):'');stkList('sq-c','cpAdd',C);if(C.length)mcDraw(C);return;}
  const st=C.map(c=>_cp.s[c]||{st:'load'}),bad=C.filter((c,i)=>st[i].st==='err'),ok=C.filter((c,i)=>st[i].st==='ok');
  b.innerHTML=(bad.length?`<div class="cp-err" role="status">${bad.map(c=>`${c} ${v5E(_cp.s[c].m||'暫時無法讀取')}`).join('；')} <button type="button" class="btn sm" onclick="_cp.codes.forEach(c=>{if((_cp.s[c]||{}).st==='err')cpLoad(c,1)});cpBody()">重新讀取</button></div>`:'')
    +`<section class="o-card"><div class="o-ch"><div><h2>同期漲跌</h2><span class="o-mt" id="cp-mt"></span></div><div class="o-tabs" role="group" aria-label="比較區間">${CP_RNG.map(([k,n])=>`<button type="button" class="tab${k===_cp.rng?' on':''}" aria-pressed="${k===_cp.rng}" onclick="_cp.rng=${k};_cp.ix=null;cpBody()">${n}</button>`).join('')}</div></div><div class="o-cb"><div id="cp-leg" class="cp-leg"></div><div id="cp-ch"></div></div></section>
    ${mcHtml(C)}
    <section class="o-card"><div class="o-ch"><div><h2>數據比較</h2><span class="o-mt">沒有資料的欄位顯示「—」</span></div></div><div class="o-cb"><div class="cp-sc" tabindex="0" role="region" aria-label="個股數字比較表，可左右捲動">${cpTable(C,st)}</div></div></section>`;
  cpChart(C,st,ok);mcDraw(C);}
const cpKey=i=>`<svg class="cp-key" width="22" height="8" aria-hidden="true"><line x1="1" x2="21" y1="4" y2="4" stroke="${CP_COL[i]}" stroke-width="2.5" stroke-dasharray="${CP_DASH[i]}"/></svg>`;
function cpNow(C,st){const ix=C.map((c,i)=>i).filter(i=>st[i].st==='ok'&&st[i].bars.length>1);return ix.length<2?null:{ix,r:cpSeries(ix.map(i=>st[i]),_cp.rng)};}
function cpChart(C,st){const el=document.getElementById('cp-ch'),mt=document.getElementById('cp-mt'),q=cpNow(C,st);if(!el)return;
  if(!q||!q.r){el.innerHTML=`<p class="cp-none">${st.some(s=>s.st==='load')?'讀取走勢中…':'這段期間沒有足夠的共同交易日，請換一個區間。'}</p>`;return;}
  const {ds,p}=q.r,W=Math.max(300,el.clientWidth||600),H=W<520?240:320,T=10,B=24,R=52,fl=p.flat();let lo=Math.min(0,...fl),hi=Math.max(0,...fl);const pad=(hi-lo||2)*.06;lo-=pad;hi+=pad;
  const X=i=>4+i/(ds.length-1)*(W-R-8),Y=v=>T+(hi-v)/(hi-lo)*(H-T-B),tk=v5Ticks(lo,hi,5).filter(v=>v>lo&&v<hi),dg=tk.every(Number.isInteger)?0:1;
  const n=W<520?3:5,xt=[...new Set(Array.from({length:n},(_,k)=>Math.round(k*(ds.length-1)/(n-1))))],fd=d=>_cp.rng>6?d.slice(0,7).replace('-','/'):d.slice(5).replace('-','/');
  mt.textContent=`${ds[0].replace(/-/g,'/')} 為 0%，到 ${ds[ds.length-1].replace(/-/g,'/')}，${q.r.skip?`只畫每一檔都有收盤的日子（略過 ${q.r.skip} 天），`:''}${q.ix.some(i=>st[i].raw)?`${q.ix.filter(i=>st[i].raw).map(i=>cpNm(C[i])||C[i]).join('、')} 只有未還原股價，跨過除權息或分割時漲跌會失真`:'還原價'}${q.r.short?'。其中有股票的資料較短，從共同的第一天算起':''}`;
  el.innerHTML=`<svg id="cp-svg" viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="${v5E(q.ix.map((i,k)=>`${cpNm(C[i])} ${v5SP(p[k][ds.length-1],1)}`).join('，'))}" style="touch-action:pan-y">
    ${tk.map(v=>`<line x1="4" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)" stroke-width="1"/><text x="${W-R+6}" y="${Y(v)+4}" class="cp-ax">${v>0?'+':''}${v.toFixed(dg)}%</text>`).join('')}
    <line x1="4" x2="${W-R}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--t3)" stroke-width="1"/>
    ${xt.map((i,k)=>`<text x="${X(i)}" y="${H-6}" class="cp-ax" text-anchor="${k===0?'start':k===xt.length-1?'end':'middle'}">${fd(ds[i])}</text>`).join('')}
    ${q.ix.map((i,k)=>`<path d="${p[k].map((v,j)=>(j?'L':'M')+X(j).toFixed(1)+' '+Y(v).toFixed(1)).join('')}" fill="none" stroke="${CP_COL[i]}" stroke-width="2" stroke-linejoin="round" stroke-dasharray="${CP_DASH[i]}"/>`).join('')}<g id="cp-x"></g></svg>`;
  const sv=document.getElementById('cp-svg'),leg=()=>{const j=_cp.ix==null?ds.length-1:_cp.ix;document.getElementById('cp-leg').innerHTML=`<b>${ds[j].replace(/-/g,'/')}</b>`+q.ix.map((i,k)=>`<span>${cpKey(i)}${v5E(cpNm(C[i])||C[i])} <b class="${v5C(p[k][j])}">${v5SP(p[k][j],1)}</b></span>`).join('');
    document.getElementById('cp-x').innerHTML=_cp.ix==null?'':`<line x1="${X(j)}" x2="${X(j)}" y1="${T}" y2="${H-B}" stroke="var(--t3)" stroke-dasharray="3 3"/>`+q.ix.map((i,k)=>`<circle cx="${X(j)}" cy="${Y(p[k][j])}" r="4" fill="${CP_COL[i]}" stroke="var(--s1)" stroke-width="2"/>`).join('');};
  const mv=e=>{const r=sv.getBoundingClientRect(),x=(e.clientX-r.left)/r.width*W;_cp.ix=Math.max(0,Math.min(ds.length-1,Math.round((x-4)/(W-R-8)*(ds.length-1))));leg();};
  sv.onpointermove=mv;sv.onpointerdown=mv;sv.onpointerleave=e=>{if(e.pointerType==='mouse'){_cp.ix=null;leg();}};if(_cp.ix!=null&&_cp.ix>=ds.length)_cp.ix=null;leg();}
function cpTable(C,st){const q=cpNow(C,st),pos=i=>q&&q.r?q.ix.indexOf(i):-1,md=d=>d?(String(d).slice(0,4)===String(new Date().getFullYear())?String(d).slice(5,10):String(d).slice(2,10)).replace(/-/g,'/'):'',lot=v=>v==null?'—':`<span class="${v5C(v)}">${v5S(v)}</span>`,pc=(v,dg)=>`<span class="${v5C(v)}">${v5SP(v,dg)}</span>`,sm=t=>t?`<small>${v5E(t)}</small>`:'';
  const G=[['股價',[['股價',d=>v5F((d.info||{}).close)+((d.info||{}).price_is_ref?sm('參考價'):'')+sm(md((d.info||{}).quote_date))],['當日漲跌',d=>pc((d.info||{}).change_pct,2)],['同期漲跌',(d,i)=>pos(i)<0?'—':pc(q.r.p[pos(i)].at(-1),1)+sm(md(q.r.ds[0])+' 起')],['同期最大跌幅',(d,i)=>pos(i)<0?'—':v5SP(cpDd(q.r.p[pos(i)]),1)+sm(st[i].raw?'未還原除權息':'')]]],
    ['估值',[['本益比',d=>v5F((d.valuation||{}).pe,1)+sm(md((d.valuation||{}).date))],['股價淨值比',d=>v5F((d.valuation||{}).pb,2)],['殖利率',d=>v5Yld((d.valuation||{}).yield_pct)],['市值',d=>v5Yi(cpCap(d))]]],
    ['月營收',[['單月營收',d=>{const m=cpRev(d);return m?v5Yi(m.revenue*1e3)+sm(m.period):'—';}],['單月年增',d=>pc((d.monthly_revenue||{}).yoy_pct,1)+sm((d.monthly_revenue||{}).period?fmtMinguoYM(d.monthly_revenue.period):'')],['單月月增',d=>pc((d.monthly_revenue||{}).mom_pct,1)],['今年累計年增',d=>pc((d.monthly_revenue||{}).cum_yoy_pct,1)]]],
    ['財報',[['每股盈餘（累計）',d=>{const f=cpFin(d).i,e=(f.cum||{}).eps;return e==null?'—':`<span class="${e<0?'down':''}">${v5F(e,2)}</span>`+sm(cpPd(f.period)+' 累計');}],['近四季每股盈餘',d=>{const t=cpFin(d).t;return t?v5F(t.value,2)+sm('到 '+cpPd(t.to)):'—';}],['毛利率（累計）',d=>v5FP(cpFin(d).i.gm_ytd,1)],['營業利益率（累計）',d=>v5FP(cpFin(d).i.om_ytd,1)],['負債比率',d=>{const b=cpFin(d).b;return v5FP(b.debt,1)+(b.debt==null?'':sm(cpPd(b.period)+' 季末'));}],['每股淨值',d=>v5F(cpFin(d).b.bvps,2)]]],
    ['法人近 5 日（張）',[['外資',d=>lot(cpInst(d,'foreign'))+sm(cpInst(d,'foreign')==null?'':'到 '+md(d.inst.days.map(x=>x.date).sort().at(-1)))],['投信',d=>lot(cpInst(d,'trust'))]]],
    ['基本資料',[['產業',d=>v5E((d.info||{}).sector||'—')],['列管狀態',d=>{const f=(d.info||{}).is_disposal_or_attention;return f==null?'—':f?'<span class="warn">處置或注意股</span>':'無';}]]]];
  return `<table class="cp-t"><thead><tr><th scope="col">項目</th>${C.map((c,i)=>`<th scope="col">${cpKey(i)}<b>${v5E(cpNm(c)||c)}</b><small>${c}</small></th>`).join('')}</tr></thead>${G.map(([g,R])=>`<tbody><tr class="cp-g"><th colspan="${C.length+1}" scope="colgroup"><span>${g}</span></th></tr>${R.map(([n,f])=>`<tr><th scope="row">${n}</th>${C.map((c,i)=>`<td>${st[i].st==='ok'?f(st[i].d,i):st[i].st==='load'?'…':'—'}</td>`).join('')}</tr>`).join('')}</tbody>`).join('')}</table>`;}
window.addEventListener('resize',()=>{clearTimeout(_cp.rt);_cp.rt=setTimeout(()=>{if(window._curPage==='compare'&&_cp.codes&&_cp.codes.length>1)cpChart(_cp.codes,_cp.codes.map(c=>_cp.s[c]||{st:'load'}));},200);});
/*lazy:end*/
