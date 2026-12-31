/*lazy:start mkt*/
/* 2026-12-29 公告頁「全市場公告」：本站每天存下的上市、上櫃重大訊息（/api/news/market）。
   依日期、分類、公司搜尋；一次載入 50 則；點一則才去拿官方原文（/api/news/detail）。 */
var _nm={days:7,cat:'',q:'',L:null,C:[],n:null,nx:null,at:null,ok:{},since:null,err:false,run:0,more:false,open:{},txt:{}};
const NM_D=[[1,'今天'],[7,'近 7 天'],[30,'近 30 天'],[90,'近 90 天']];
const nmUrl=c=>'/api/news/market?days='+_nm.days+(_nm.cat?'&cat='+encodeURIComponent(_nm.cat):'')+(_nm.q?'&q='+encodeURIComponent(_nm.q):'')+(c?'&cur='+encodeURIComponent(c):'');
function nmLoad(force){
  if(!force&&_nm.L&&Date.now()-_nm.t<12e4){nmDraw();return;}
  const id=++_nm.run,g=_sessGen;_nm.err=false;_nm.more=false;_nm.L=null;nmDraw();
  rsJson(nmUrl('')).then(d=>{if(!d||!Array.isArray(d.items))throw 0;if(id!==_nm.run||g!==_sessGen)return;Object.assign(_nm,{L:d.items,C:d.counts||[],n:d.total,nx:d.next,at:d.at,ok:d.ok||{},since:d.since,t:Date.now(),open:{}});nmDraw();})
    .catch(()=>{if(id===_nm.run&&g===_sessGen){_nm.err=true;nmDraw();}});}
function nmMore(){if(!_nm.nx||_nm.more)return;const id=_nm.run,g=_sessGen;_nm.more=true;_nm.moreErr=false;nmDraw();
  rsJson(nmUrl(_nm.nx)).then(d=>{if(!d||!Array.isArray(d.items))throw 0;if(id!==_nm.run||g!==_sessGen)return;const h=new Set(_nm.L.map(x=>x.uid));_nm.L=_nm.L.concat(d.items.filter(x=>!h.has(x.uid)));_nm.nx=d.next;})
    .catch(()=>{_nm.moreErr=true;}).then(()=>{if(id===_nm.run&&g===_sessGen){_nm.more=false;nmDraw();}});}
function nmSet(k,v){if(_nm[k]===v)return;_nm[k]=v;if(k!=='cat')_nm.cat='';nmLoad(1);}
function nmFind(e){e.preventDefault();nmSet('q',document.getElementById('nm-q').value.trim().slice(0,30));}
/* 內文只抓一次；無法讀取就寫明，可以再點一次重試 */
function nmOpen(u){const T=_nm.txt;_nm.open[u]=!_nm.open[u];if(_nm.open[u]&&(!T[u]||T[u]==='x')){T[u]='…';const g=_sessGen;rsJson('/api/news/detail?id='+u).then(d=>{T[u]=d&&'detail' in d?d:'x';}).catch(()=>{T[u]='x';}).then(()=>{if(g===_sessGen)nmDraw(u);});}nmDraw(u);}
function nmBody(u){const d=_nm.txt[u];if(d==='…')return '<p class="mut">讀取中…</p>';if(!d||d==='x')return '<p class="mut">內文本次未取得，收合後再點一次重試。</p>';
  return `${d.fact_date?`<p class="mut">事實發生日 ${v5E(d.fact_date.replace(/-/g,'/'))}</p>`:''}<p class="tx">${v5E(d.detail||'官方這則公告沒有附說明。')}</p>${d.cut?'<p class="mut">內文較長，這裡只留前 3,000 字，全文請看公開資訊觀測站。</p>':''}`;}
function nmRow(r){const o=!!_nm.open[r.uid],id='nm-'+r.uid;
  return `<div class="nm-r${o?' on':''}"><button type="button" class="nw-it" id="b${id}" aria-expanded="${o}" aria-controls="${id}" onclick="nmOpen('${jsA(r.uid)}')"><b>${v5E(r.name||'')} <small>${v5E(r.code)}</small></b><em>${r.level==='high'?'<i>高風險</i>':r.level==='medium'?'<i class="m">留意</i>':''}${v5E(r.subject)}</em><time>${v5E(newsHm(r.time))}</time></button><div class="nm-d" id="${id}"${o?'':' hidden'}>${o?`<p class="mut">${v5E(r.category)}，${v5E(r.market)}公司　<button type="button" class="rs-lk" onclick="goToInstrument('${jsA(r.code)}')">看 ${v5E(r.name||r.code)}</button></p>`+nmBody(r.uid):''}</div></div>`;}
function nmDraw(foc){
  const el=document.getElementById('news-mkt');if(!el||el.hidden)return;const a=document.activeElement,k=a&&el.contains(a)?a.id:'',typed=document.getElementById('nm-q'),q=k==='nm-q'&&typed?typed.value:_nm.q;
  const G=[],by={};(_nm.L||[]).forEach(r=>{if(!by[r.date])G.push(by[r.date]={d:r.date,a:[]});by[r.date].a.push(r);});
  const bad=Object.entries(_nm.ok).filter(x=>!x[1]).map(x=>x[0]),from=x7Add(x7Today(),1-_nm.days),part=_nm.since&&_nm.since>from;
  el.innerHTML=`<div class="nm-f"><form onsubmit="nmFind(event)" role="search"><label for="nm-q">公司或主旨</label><input id="nm-q" type="search" maxlength="30" autocomplete="off" value="${v5E(q)}" placeholder="代號、名稱或主旨關鍵字"><button type="submit" class="btn">搜尋</button></form>
    <div class="o-tabs" role="group" aria-label="日期範圍">${NM_D.map(([v,l])=>`<button type="button" id="nm-d${v}" class="tab${_nm.days===v?' on':''}" aria-pressed="${_nm.days===v}" onclick="nmSet('days',${v})">${l}</button>`).join('')}</div>
    ${_nm.C.length?`<div class="nm-c" role="group" aria-label="分類">${[['',_nm.n],..._nm.C].map(([c,n],i)=>`<button type="button" id="nm-c${i}" aria-pressed="${_nm.cat===c}" onclick="nmSet('cat','${jsA(c)}')">${c?v5E(c):'全部'} <b>${v5F(n,0)}</b></button>`).join('')}</div>`:''}</div>
    ${_nm.err?failBox('公告暫時無法讀取','連線或伺服器這次沒有回應，不代表沒有公告。','nmLoad(1)'):!_nm.L?'<div class="empty">載入中…</div>':!_nm.L.length?v5Empty('沒有符合的公告',_nm.q?`${NM_D.find(x=>x[0]===_nm.days)[1]}沒有和「${v5E(_nm.q)}」有關的公告，可以放寬日期再找。`:'這段期間沒有存到公告。')
      :G.map(g=>`<section class="rs-day"><h2>${+g.d.slice(5,7)}/${+g.d.slice(8)}<small>週${x7Wk(g.d)}</small></h2><div>${g.a.map(nmRow).join('')}</div></section>`).join('')+(_nm.nx?`<p class="nm-m"><button type="button" class="btn" id="nm-more" onclick="nmMore()"${_nm.more?' disabled':''}>${_nm.more?'讀取中…':'再看 50 則'}</button>${_nm.moreErr?'<span role="status">本次未取得，請再按一次。</span>':''}</p>`:'')}
    <p class="rs-no">來源：證交所與櫃買中心公開的重大訊息，本站每天存檔${_nm.since?`，從 ${v5E(_nm.since.replace(/-/g,'/'))} 開始`:''}。分類與「高風險」「留意」由本站依主旨關鍵字判斷，內容以官方原文為準。${part?'<b>所選範圍早於存檔起日，前段沒有資料。</b>':''}${bad.length?`<b>${v5E(bad.join('、'))}公司的公告最近一次沒有抓到，可能不是最新。</b>`:''}</p>`;
  const f=foc?document.getElementById('bnm-'+foc):k?document.getElementById(k):null;if(f){f.focus({preventScroll:true});if(k==='nm-q'&&f.setSelectionRange)f.setSelectionRange(f.value.length,f.value.length);}
  if(_nm.L&&_nm.L.length)pgSay('news',hdK(`最新公告 ${ovWd(_nm.L[0].date)}`,[[NM_D.find(x=>x[0]===_nm.days)[1],v5F(_nm.n,0),'','則'],_nm.q&&['關鍵字',v5E(_nm.q)]]));
}
/*lazy:end*/
