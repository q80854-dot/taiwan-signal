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
/* 還沒到／無法讀取時的說法：讀取中、稍後再試、未取得，三種分開 */
function ovdNo(k,n){
  const w=_ovd.st==='load'||_ovd.st==='pending'||(_ovd.old&&_ovd.d&&_ovd.d.partial.includes(k)),re=_ovd.d&&_ovd.d.partial.includes(k)&&!_ovd.old;
  return `<p class="ovk-no" role="status">${n}${w?'讀取中':re&&_ovd.n<10?'本次未取得，稍後自動再讀':'未取得'}${_ovd.st==='err'&&!re?` <button type="button" onclick="ovdLoad(1)">再試一次</button>`:''}</p>`;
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

function ovdSrc(){
  const el=document.getElementById('v9p-mt');if(!el)return;const d=_ovd.d;
  const fm=/finmind/i.test(String(((d&&d.inst)||{}).source||''));   /* 官方抓不到改用轉載時照實寫 */
  el.textContent='資料：臺灣證券交易所、證券櫃檯買賣中心、臺灣期貨交易所盤後公布'+(fm?'，三大法人這次經 FinMind 轉載官方數字':'')+'。'+(d&&d.date?`加權指數到 ${ovWd(d.date)}；日期不同的項目另外標示。`:'')+(d&&/大台等效/.test((d.tx||{}).unit||'')?'期貨口數把小型、微型折合成大台。':'')+(d&&d.sectors?'類股圖不含證交所歸在「其他」的公司。':'')+(d&&d.stale?'來源回應較慢，目前是先前取得的資料。':'')+(d&&d.limits_note?d.limits_note:'');
}
{let t=0,w=window.innerWidth;window.addEventListener('resize',()=>{if(window.innerWidth===w)return;w=window.innerWidth;clearTimeout(t);t=setTimeout(()=>{if(window._curPage==='overview'||!window._curPage)ovdHeat();},120);});}
/* 開頁就讀盤後資料，不等 /api/state（它慢或失敗時大盤照樣看得到）；沒登入時不抓 */
function ovStart(){
  if(_ovd.go||typeof _me!=='undefined'&&_me&&_me.login_enabled&&!_me.user)return;_ovd.go=1;setTimeout(lzWarm,6000);
  /* 上方內容畫好、頁面撐開之後才開始看下方卡片有沒有捲到；太早看會全部算在畫面內，首頁白載檔案。最多等 4 秒 */
  if((window._curPage||'overview')==='overview')Promise.race([Promise.resolve(ovdLoad()).catch(()=>{}),new Promise(r=>setTimeout(r,4000))]).then(ovLazy);else ovLazy();
  setInterval(()=>{if((window._curPage||'overview')==='overview'&&!document.hidden)ovdLoad(1);},120e3);
}
/* 捲到附近才載入：指數貢獻、總經數字、財經日曆 */
function ovLazy(){   /* 由 ovStart 呼叫一次 */
  const L=[['v4o-mv-card',()=>{v4oMovers();icLoad();if(!_v4o.icT)_v4o.icT=setInterval(()=>{if(['overview','marketoverview'].includes(window._curPage)&&!document.hidden)icLoad();},300e3);}],['v4o-mac-card',()=>macOv()],['v4o-cal-card',()=>cxOv()]];
  if(!('IntersectionObserver' in window)){L.forEach(x=>x[1]());return;}
  const o=new IntersectionObserver(E=>E.forEach(e=>{if(!e.isIntersecting)return;o.unobserve(e.target);const x=L.find(q=>q[0]===e.target.id);try{x[1]();}catch(z){console.error(z);}}),{root:document.getElementById('content'),rootMargin:'300px'});
  L.forEach(x=>{const e=document.getElementById(x[0]);if(e)o.observe(e);});
}
