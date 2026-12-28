// ===== 12/28 總覽盤後資料：/api/market/daily 一次拿完指數、成交、漲跌家數、類股、法人、外資期貨（舊版後端沒有這支時改用原本幾支組出同樣的內容）=====
/* 規則：沒有的數字寫「—」或整格不畫，不補值；每一塊各自標自己的資料日；上市、上櫃分開列，不合計。 */
var _ovd={on:false,d:null,at:0,p:null,st:'load',err:'',n:0,t:0};
const ovWd=d=>{const s=ovIso(d);return s?`${+s.slice(5,7)}/${+s.slice(8,10)}（${'日一二三四五六'[new Date(s+'T00:00:00Z').getUTCDay()]}）`:'';};
const ovSd=d=>{const s=ovIso(d);return s?`${+s.slice(5,7)}/${+s.slice(8,10)}`:'';};
function ovdLoad(force){
  if(_ovd.p)return _ovd.p;
  if(!force&&_ovd.d&&!_ovd.d.partial.length&&Date.now()-_ovd.at<60e3){ovdDraw();return Promise.resolve();}
  return _ovd.p=_ovdGet().catch(e=>{console.error(e);}).finally(()=>{_ovd.p=null;});
}
async function _ovdGet(){
  let r=null,j=null;const own=document.documentElement.classList.contains('is-owner'),g=typeof _sessGen==='number'?_sessGen:0;
  try{r=await fetch('/api/market/daily',{cache:'no-store'});j=await r.json();}catch(e){}
  if(g!==(typeof _sessGen==='number'?_sessGen:0))return;
  if(r&&[403,404,405].includes(r.status)&&!(j&&j.code==='load_pending')){await ovdOld();return;}
  _ovd.on=true;
  if(r&&r.ok&&j&&j.ok!==false){
    const o=_ovd.d&&_ovd.own===own?_ovd.d:null,miss=Array.isArray(j.partial)?j.partial:[];
    miss.forEach(k=>{if(!j[k]&&o&&o[k])j[k]=o[k];});   /* 這次讀失敗的那一塊沿用剛才成功的（日期照它自己的） */
    j.partial=miss;_ovd.d=j;_ovd.own=own;_ovd.at=Date.now();_ovd.st=j.stale?'stale':'ok';_ovd.err='';
  }else{_ovd.st=j&&j.code==='load_pending'?'pending':'err';_ovd.err=j&&j.error&&!/^HTTP/.test(j.error)?String(j.error):r?'':'連線失敗';}
  ovdHist();ovdDraw();
  const more=_ovd.st==='pending'||_ovd.st==='ok'&&_ovd.d.partial.length;
  if(!more)_ovd.n=0;
  else if(!_ovd.t&&_ovd.n<10){_ovd.n++;_ovd.t=setTimeout(()=>{_ovd.t=0;if((window._curPage||'overview')==='overview'&&!document.hidden)ovdLoad(1);},8e3);}
}
/* 走勢圖用的日線：這支只有收盤（light），按「K 線」或開個股頁才抓完整開高低收；已經有同一天的完整日線就不換 */
function ovdHist(){
  const ix=_ovd.d&&_ovd.d.index,H=_v3Hist&&Array.isArray(_v3Hist.series)&&_v3Hist.series.length?_v3Hist:null;
  if(!ix||!(ix.dates||[]).length){if(!H)_v3Hist=_ovd.st==='err'?{ok:false,series:[],error:_ovd.err||'伺服器暫時沒有回應'}:{ok:false,pending:true,series:[],error:'收盤資料讀取中'};return;}
  const S=ix.dates.map((d,i)=>({d,c:v5Num(ix.closes[i])})).filter(p=>p.c!=null),last=S.length?S[S.length-1].d:'';
  if(!S.length||H&&!H.light&&H.series[H.series.length-1].d>=last)return;
  _v3Hist={ok:true,light:true,stale:!!_ovd.d.stale,fetched_at:_ovd.d.fetched_at,source:ix.source||'臺灣證券交易所',series:S,missing_months:ix.missing_months||[]};_v3HistT=Date.now();
  if(_v3Md==='k')v3LoadHist().then(()=>{v3DrawChart();v4oIndex();});
}
/* 舊版後端：用既有端點組出同樣形狀。各自到、各自畫；類股漲跌是成分股平均、面積用成交比重，畫面會照實寫 */
async function ovdOld(){
  _ovd.on=false;_ovd.old=1;const d=_ovd.d||(_ovd.d={old:1,partial:['index','turnover','breadth','sectors','inst','tx']});d.partial=['index','turnover','breadth','sectors','inst','tx'];
  const ok=k=>{d.partial=d.partial.filter(x=>x!==k);_ovd.at=Date.now();_ovd.st='ok';ovdDraw();},J=(u,t)=>x6Get(u,t).catch(()=>null);
  await Promise.all([
    v3LoadHist().then(()=>ok('index')),
    J('/api/market/turnover',600e3).then(x=>{const L=((x&&x.days)||[]).map(p=>({d:p.d||p.date,v:v5Num(p.value)!=null?v5Num(p.value)/1e8:v5Num(p.value_yi)})),l=L[L.length-1],P=L.slice(-21,-1),a=P.length===20&&P.every(p=>p.v!=null)?P.reduce((s,p)=>s+p.v,0)/20:null;
      d.turnover=l&&l.v!=null?{date:l.d,value:l.v,avg20:a,vs20_pct:a?(l.v/a-1)*100:null}:null;ok('turnover');}),
    J('/api/market/breadth',120e3).then(x=>{const f=o=>ovBrd(o)?{date:o.quote_date,up:o.advancers,down:o.decliners,flat:o.unchanged,limit_up:o.limit_up,limit_down:o.limit_down}:null;d.breadth=x?{tse:f(x.tse),otc:f(x.otc)}:null;ok('breadth');}),
    J('/api/market/rankings',120e3).then(x=>{const T=x&&((x.sectors_by_market||{}).TSE),H=T&&T.heat&&T.heat.length?T.heat:(x&&x.heat)||[];
      d.sectors=H.length?{date:T&&T.date||x.date,scope:T&&T.heat&&T.heat.length?'上市':'上市＋上櫃',pct_basis:'avg',items:H.map(h=>({name:h.sector,label:String(h.sector).replace(/(工業|業)$/,''),pct:v5Num(h.avg),amt:null,share:v5Num(h.share)??v5Num(h.weight),n:h.n,closes:null,pct60:null})).sort((a,b)=>(b.share||0)-(a.share||0))}:null;ok('sectors');}),
    J('/api/market/inst-flow',600e3).then(x=>{const L=((x&&x.days)||[]).slice(0,20).reverse(),fa=x&&x.foreign_amount;
      const one=k=>{const v=L.map(p=>v5Num(p[k])),n=v.length-1;let s=0;if(n>=0&&v[n]){const g=Math.sign(v[n]);for(let i=n;i>=0&&v[i]&&Math.sign(v[i])===g;i--)s+=g;}
        const dt=n>=0?ovIso(L[n].date):'',am=k==='foreign'&&fa&&ovIso(fa.date)===dt?v5Num(fa.net_buy_twd):null;return {lots:v,streak:s,last:{date:dt,lots:n>=0?v[n]:null,amt:am==null?null:am/1e8}};};
      d.inst=L.length?{source:[x.source,fa&&fa.source].filter(Boolean).join('、'),dates:L.map(p=>ovIso(p.date)),foreign:one('foreign'),trust:one('trust'),dealer:one('dealer')}:null;ok('inst');}),
    J('/api/taifex',600e3).then(x=>{const f=x&&(x.items||{})['外資及陸資'],v=f?v5Num(f.equiv_net_oi)??v5Num(f.tx_net_oi):null;
      d.tx=v==null?null:{date:ovIso(x.date),last:v,change:null,foreign:[],dates:[],unit:v5Num(f.equiv_net_oi)!=null?'口（大台等效）':'口'};ok('tx');})]);
}
function ovdDraw(){
  const d=_ovd.d;
  if(d){   /* 一句話（給螢幕閱讀器）讀同一份資料 */
    const T=d.turnover,B=d.breadth||{},F=(d.inst||{}).foreign,b=o=>o?{covered:(o.up||0)+(o.down||0)+(o.flat||0),advancers:o.up,decliners:o.down,unchanged:o.flat,quote_date:o.date}:null;
    _v9p.r=[F&&F.last&&F.last.amt!=null?{foreign:{date:F.last.date,amounts:{foreign:F.last.amt*1e8}}}:null,{tse:b(B.tse),otc:b(B.otc)},T?{days:[{d:T.date,value:T.value*1e8}]}:null,null];}
  _v9p.pend=new Set(_ovd.st==='load'||_ovd.st==='pending'?[0]:[]);
  [v3DrawChart,v4oIndex,ovdDay,ovdHeat,ovdFlow,ovdSrc,v4oSum].forEach(f=>{try{f();}catch(e){console.error(e);}});
}
/* 還沒到／讀不到時的說法：讀取中、稍後再試、未取得，三種分開 */
function ovdNo(k,n){
  const w=_ovd.st==='load'||_ovd.st==='pending'||(_ovd.old&&_ovd.d&&_ovd.d.partial.includes(k)),re=_ovd.d&&_ovd.d.partial.includes(k)&&!_ovd.old;
  return `<p class="ovk-no" role="status">${n}${w?'讀取中':re&&_ovd.n<10?'這次沒讀到，稍後自動再讀':'未取得'}${_ovd.st==='err'&&!re?` <button type="button" onclick="ovdLoad(1)">再試一次</button>`:''}</p>`;
}
/* 指數數字下面：成交與 20 日均比、上市與上櫃的漲跌家數（各自的日期） */
function ovdDay(){
  const el=document.getElementById('ovk-day');if(!el)return;const d=_ovd.d||{},t=d.turnover,B=d.breadth||{},x=(_v4o.ixv||{}).d||(t&&t.date)||'';
  const tx=t&&v5Num(t.value)!=null?`<p class="ovk-tx">${ovIso(t.date)!==ovIso(x)?ovWd(t.date):''}上市成交 <b>${v5F(t.value,0)}</b> 億${v5Num(t.vs20_pct)!=null?`，比 20 日均${t.vs20_pct<0?'少':'多'} <b>${v5FP(Math.abs(t.vs20_pct),0)}</b>`:''}</p>`:ovdNo('turnover','成交金額');
  const one=(n,o)=>{const s=o?(o.up||0)+(o.flat||0)+(o.down||0):0;if(!s)return '';const w=v=>((v||0)/s*100).toFixed(1)+'%';
    return `<div class="ovk-b"><span class="l">${n}${o.date&&ovIso(o.date)!==ovIso(x)?`<small>${ovSd(o.date)}</small>`:''}</span><span class="up"><b>${v5F(o.up,0)}</b> 漲</span><span><b>${v5F(o.flat,0)}</b> 平</span><span class="down"><b>${v5F(o.down,0)}</b> 跌</span><span class="r">漲停 ${v5F(o.limit_up,0)}　跌停 ${v5F(o.limit_down,0)}</span><i class="bar" aria-hidden="true"><i style="width:${w(o.up)}"></i><i></i><i style="width:${w(o.down)}"></i></i></div>`;};
  const h=one('上市',B.tse)+one('上櫃',B.otc);
  el.innerHTML=tx+(h?`<div class="ovk-bs" role="group" aria-label="漲跌家數，股票，不含 ETF">${h}</div>`:ovdNo('breadth','漲跌家數'));
}

/* ── 類股熱力圖：面積＝成交金額，顏色＝漲跌幅 7 階。前兩大類固定在左側（窄螢幕在上方），其餘依面積排；
      放不下名稱和漲跌幅的由小到大併成「其他 N 類」 ── */
const HM_G=3,hmF=v=>v.toFixed(1);
const hmMap=(it,x,y,w,h)=>{const S=it.reduce((a,b)=>a+b.m,0),A=it.map(i=>({...i,a:i.m/S*w*h})),out=[];let r=A.slice();
  while(r.length){const s=Math.min(w,h);let row=[],sum=0,best=1e9;
    while(r.length){const t=[...row,r[0]],q=sum+r[0].a,W=Math.max(...t.map(i=>Math.max(s*s*i.a/(q*q),q*q/(s*s*i.a))));if(row.length&&W>best)break;row=t;sum=q;best=W;r.shift();}
    const d=sum/s;let p=0;row.forEach(i=>{const l=i.a/d;out.push(w>=h?{...i,x,y:y+p,w:d,h:l}:{...i,x:x+p,y,w:l,h:d});p+=l;});if(w>=h){x+=d;w-=d;}else{y+=d;h-=d;}}
  return out;};
const hmCut=(it,W,H)=>{if(it.length<4)return hmMap(it,0,0,W,H);const S=it.reduce((a,b)=>a+b.m,0),s=(it[0].m+it[1].m)/S,k=it[0].m/(it[0].m+it[1].m);if(s<.3||s>.8)return hmMap(it,0,0,W,H);
  if(W<700){const h=s*H;return [{...it[0],x:0,y:0,w:W*k,h},{...it[1],x:W*k,y:0,w:W*(1-k),h},...hmMap(it.slice(2),0,h,W,H-h)];}
  const w=s*W;return [{...it[0],x:0,y:0,w,h:H*k},{...it[1],x:0,y:H*k,w,h:H*(1-k)},...hmMap(it.slice(2),w,0,W-w,H)];};
const hmSize=t=>{const w=t.w-HM_G,h=t.h-HM_G,a=w*h,L=t.n.length;return w>420&&h>150?'w':a>60000&&h>150?'xl':a>24000&&w>130&&h>110?'l':a>9000&&w>Math.max(L*15,72)+24&&h>70?'m':w>Math.max(L*13,44)+18&&h>46?'s':'no';};
/* 由多到少試：前 k 類單獨畫、其餘併成一格；每格都放得下字才用。都放不下（各類比重太接近、畫面太窄）就挑「最小那格最大」的切法，不會退回一堆點不到的小格 */
const hmFit=(sx,W,H)=>{let best=null,bs=-1;for(const lay of [hmCut,(i,w,h)=>hmMap(i,0,0,w,h)])for(let k=sx.length;k>0;k--){const r=sx.slice(k),it=r.length?[...sx.slice(0,k),{n:`其他 ${r.length} 類`,m:r.reduce((a,b)=>a+b.m,0),r}]:sx;
  const o=lay(it,W,H);if(k>2&&o.every(t=>(t.z=hmSize(t))!=='no'))return o;const f=(a,b)=>Math.min(...o.map(t=>Math.min((t.w-HM_G)/a,(t.h-HM_G)/b,1))),q=f(44.5,44.5)*10+f(62,46);if(q>bs){bs=q;best=o;}}
  return best.map(t=>({...t,z:hmSize(t)==='no'?'s':hmSize(t)}));};
const hmLv=p=>p==null?'x':p>=3?'u3':p>=1.5?'u2':p>=.5?'u1':p>-.5?'f':p>-1.5?'d1':p>-3?'d2':'d3';
const hmLn=(c,mx,mn,a,b)=>{let p='',u=0;c.forEach((v,i)=>{if(v==null){u=0;return;}p+=(u?'L':'M')+hmF(i/(c.length-1)*100)+' '+hmF(a+(mx-v)/((mx-mn)||1)*b);u=1;});return p;};
/* 自選股放進所屬類股：只放和熱力圖同一個資料日、有漲跌的 */
function hmMine(date){const M={};(_v4o.wlFull||[]).forEach(s=>{const b=s.lq_base||s,c=v5Num(b.change_pct),dt=ovIso(b.quote_date||s.quote_date);if(!s.sector||c==null||!dt||dt!==ovIso(date))return;(M[s.sector]=M[s.sector]||[]).push([s.name||s.code,c]);});
  Object.values(M).forEach(L=>L.sort((a,b)=>Math.abs(b[1])-Math.abs(a[1])));return M;}
function ovdHeat(){
  const el=document.getElementById('ovk-hm'),mt=document.getElementById('ovk-hm-mt');if(!el||!el.clientWidth)return;
  const S=_ovd.d&&_ovd.d.sectors,it0=((S&&S.items)||[]).map(x=>({...x,n:x.label||x.name,k:x.name,m:v5Num(x.amt)??v5Num(x.share),p:v5Num(x.pct)})).filter(x=>x.m>0);
  el.classList.toggle('none',!it0.length);
  if(!it0.length){el.innerHTML=ovdNo('sectors','類股資料');if(mt)mt.textContent='';return;}
  it0.sort((a,b)=>b.m-a.m);const yi=it0.every(x=>v5Num(x.amt)!=null),u=v=>yi?`成交 ${v5F(v,0)} 億`:`成交占 ${v5FP(v,1)}`,my=hmMine(S.date),W=el.clientWidth+HM_G,H=el.clientHeight+HM_G;
  const ba={official_index:'漲跌是證交所類股指數',cap_weighted:'漲跌以官方收盤、市值加權估算',avg:'漲跌是成分股平均'}[S.pct_basis]||(it0.every(x=>x.p==null)?'漲跌尚未取得':'');
  if(mt)mt.textContent=`${ovWd(S.date)}${S.scope||'上市'}。面積是${yi?'成交金額':'成交比重'}${ba?'，'+ba:''}${Object.keys(my).length?'；格內小字是你的自選股':''}`;
  const li=L=>`<span class="ul">${L.map(m=>`<span><span>${v5E(m[0])}</span><i>${v5SP(m[1],2)}</i></span>`).join('')}</span>`;
  el.innerHTML=hmFit(it0,W,H).map(t=>{const w=t.w-HM_G,h=t.h-HM_G,z=t.z,box=`left:${hmF(t.x)}px;top:${hmF(t.y)}px;width:${hmF(w)}px;height:${hmF(h)}px`;
    if(t.r){const up=t.r.filter(x=>x.p>.004).length,dn=t.r.filter(x=>x.p!=null&&x.p<-.004).length,na=t.r.filter(x=>x.p==null).length;
      return `<button type="button" class="t f ot ${z}" style="${box}" onclick="moGo('mo-sector')" title="${v5E(t.r.map(x=>x.n).join('、'))}"><b>${t.n}</b><small>${u(t.m)}</small>${h>84?`<small>${[[up,'漲'],[t.r.length-up-dn-na,'平'],[dn,'跌'],[na,'缺']].filter(x=>x[0]).map(x=>x[0]+' '+x[1]).join('　')}</small>`:''}${h>140?li(t.r.slice(0,Math.min(3,Math.floor((h-88)/20))).map(x=>[x.n,x.p])):''}</button>`;}
    const M=(my[t.k]||[]).slice(0,z==='w'?Math.max(0,Math.floor((h-136)/22)):z==='xl'?3:z==='l'&&h>140?1:z==='m'&&h>104?1:0),c=(t.closes||[]).map(v5Num),cv=c.filter(v=>v!=null);let sv='';
    if(cv.length>20){const mx=Math.max(...cv),mn=Math.min(...cv);
      sv=z==='w'?`<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path vector-effect="non-scaling-stroke" d="${hmLn(c,mx,mn,24,56)}"/></svg>${v5Num(t.pct60)!=null?`<span class="r6">近 60 日 <b>${v5SP(t.pct60,2)}</b></span>`:''}`
        :z==='l'||z==='xl'?`<svg style="height:${hmF(Math.max(28,h-(z==='xl'?126+M.length*22:M.length?132:106)))}px" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><path vector-effect="non-scaling-stroke" d="${hmLn(c,mx,mn,4,32)}"/></svg>`:'';}
    return `<button type="button" class="t ${hmLv(t.p)} ${z}${z==='s'&&h>64?' hi':''}" style="${box}" data-s="${v5E(t.k)}" onclick="moSec(this.dataset.s)" title="${v5E(t.n)} ${v5SP(t.p,2)}，${u(t.m)}">${sv}<b>${v5E(t.n)}</b><em>${v5SP(t.p,2)}</em>${/w|l/.test(z)?`<small>${u(t.m)}</small>`:''}${M.length?li(M):''}</button>`;}).join('');
}

/* ── 法人三格＋外資期貨：大字是最新一天（有金額寫億，只有張數就寫張），小圖另外標單位與天數 ── */
function ovdFlow(){
  const el=document.getElementById('v9p-b');if(!el)return;const d=_ovd.d||{},I=d.inst,x=ovIso((_v4o.ixv||{}).d||d.date||'');
  const card=(n,dt,big,u,c,sub,svg,lb,to)=>`<button type="button" class="ovk-f" onclick="moGo('${to}')"><span class="h">${n}${dt&&dt!==x?`<small>${ovSd(dt)}</small>`:''}</span><span class="v ${c}">${big}<small>${u}</small></span><span class="s">${sub||'&nbsp;'}</span>${svg}<span class="s g">${lb}</span></button>`;
  if(!I&&!d.tx){el.innerHTML=ovdNo('inst','三大法人買賣超');return;}
  const inst=[['外資','foreign'],['投信','trust'],['自營商','dealer']].map(([n,k])=>{const o=I&&I[k],l=o&&o.last;if(!l||v5Num(l.lots)==null&&v5Num(l.amt)==null)return card(n,'','—','','',_ovd.st==='load'||_ovd.st==='pending'?'讀取中':'未取得','','','mo-inst');
    const yi=v5Num(l.amt)!=null,v=yi?v5Num(l.amt):v5Num(l.lots),V=(o.lots||[]).slice(-20).map(v5Num),nv=V.filter(q=>q!=null),st=v5Num(o.streak)||0,pv=V.length>1?V[V.length-2]:null;
    const sub=Math.abs(st)>1?`連 ${Math.abs(st)} 天${st>0?'買超':'賣超'}`:pv!=null&&st?`前一天${pv>0?'買超':pv<0?'賣超':'持平'}${pv?` ${v5F(Math.abs(pv),0)} 張`:''}`:'';
    let sv='';if(nv.length>1){const p1=Math.max(0,...nv),p0=Math.min(0,...nv),q=62/((p1-p0)||1),z=p1*q+1;let U='',E='';V.forEach((w,i)=>{if(w==null)return;const h=(Math.abs(w)*q).toFixed(2),X=hmF(i*306/V.length);if(w>=0)U+=`M${X} ${hmF(z)}h11v-${h}h-11z`;else E+=`M${X} ${hmF(z)}h11v${h}h-11z`;});
      sv=`<svg viewBox="0 0 306 66" aria-hidden="true"><path class="u" d="${U}"/><path class="d" d="${E}"/></svg>`;}
    return card(n,ovIso(l.date),v5S(v,yi?1:0),yi?'億':'張',v5C(v),sub,sv,sv?`近 ${V.length} 日買賣超（張）${nv.length<V.length?`，缺 ${V.length-nv.length} 日`:''}`:'','mo-inst');});
  const t=d.tx,tv=t?v5Num(t.last):null;let fx;
  if(tv==null)fx=card('外資臺指期淨未平倉','','—','','',_ovd.st==='load'||_ovd.st==='pending'||d.partial&&d.partial.includes('tx')?'讀取中':'未取得','','','mo-inst');
  else{const V=(t.foreign||[]).map(v5Num),f=V.findIndex(q=>q!=null),A=f<0?[]:V.slice(f),nv=A.filter(q=>q!=null);let sv='',lb='';
    if(nv.length>4){const hi=Math.max(...nv),lo=Math.min(...nv),Y=q=>6+(hi-q)/((hi-lo)||1)*52,n=A.length-1;let p='',u=0;A.forEach((q,i)=>{if(q==null){u=0;return;}p+=(u?'L':'M')+hmF(i/n*300)+' '+hmF(Y(q));u=1;});
      const e=A.length-1-[...A].reverse().findIndex(q=>q!=null);sv=`<svg class="ln ${tv<0?'d':'u'}" viewBox="0 0 306 66" aria-hidden="true"><path d="${p}"/><circle cx="${hmF(e/n*300)}" cy="${hmF(Y(A[e]))}" r="3.5"/></svg>`;lb=`近 ${A.length} 日，${v5S(lo,0)}～${v5S(hi,0)} 口${nv.length<A.length?`，缺 ${A.length-nv.length} 日`:''}`;}
    else if(!d.old)lb='歷史每天累積一筆，滿 5 天開始畫線';
    fx=card('外資臺指期淨未平倉',ovIso(t.date),v5S(tv,0),'口',v5C(tv),v5Num(t.change)!=null?`比前一日 ${v5S(t.change,0)} 口`:'',sv,lb,'mo-inst');}
  el.innerHTML=inst.join('')+fx;
}
function ovdSrc(){
  const el=document.getElementById('v9p-mt');if(!el)return;const d=_ovd.d;
  const fm=/finmind/i.test(String(((d&&d.inst)||{}).source||''));   /* 官方抓不到改用轉載時照實寫 */
  el.textContent='資料：臺灣證券交易所、證券櫃檯買賣中心、臺灣期貨交易所盤後公布'+(fm?'，三大法人這次經 FinMind 轉載官方數字':'')+'。'+(d&&d.date?`加權指數到 ${ovWd(d.date)}；日期不同的項目另外標示。`:'')+(d&&/大台等效/.test((d.tx||{}).unit||'')?'期貨口數把小型、微型折合成大台。':'')+(d&&d.stale?'來源回應較慢，目前是先前取得的資料。':'')+(d&&d.limits_note?d.limits_note:'');
}
{let t=0,w=window.innerWidth;window.addEventListener('resize',()=>{if(window.innerWidth===w)return;w=window.innerWidth;clearTimeout(t);t=setTimeout(()=>{if(window._curPage==='overview'||!window._curPage)ovdHeat();},120);});}
/* 開頁就讀盤後資料，不等 /api/state（它慢或失敗時大盤照樣看得到）；沒登入時不抓 */
function ovStart(){
  if(_ovd.go||typeof _me!=='undefined'&&_me&&_me.login_enabled&&!_me.user)return;_ovd.go=1;ovLazy();setTimeout(lzWarm,6000);
  if((window._curPage||'overview')==='overview')ovdLoad();
  setInterval(()=>{if((window._curPage||'overview')==='overview'&&!document.hidden)ovdLoad(1);},120e3);
}
/* 捲到附近才載入：誰在帶盤、財經日曆 */
function ovLazy(){   /* 由 ovStart 呼叫一次 */
  const L=[['v4o-mv-card',()=>{v4oMovers();icLoad();if(!_v4o.icT)_v4o.icT=setInterval(()=>{if(['overview','marketoverview'].includes(window._curPage)&&!document.hidden)icLoad();},300e3);}],['v4o-cal-card',()=>cxOv()]];
  if(!('IntersectionObserver' in window)){L.forEach(x=>x[1]());return;}
  const o=new IntersectionObserver(E=>E.forEach(e=>{if(!e.isIntersecting)return;o.unobserve(e.target);const x=L.find(q=>q[0]===e.target.id);try{x[1]();}catch(z){console.error(z);}}),{root:document.getElementById('content'),rootMargin:'300px'});
  L.forEach(x=>{const e=document.getElementById(x[0]);if(e)o.observe(e);});
}
