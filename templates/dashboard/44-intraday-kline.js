/*lazy:start mkt*/
/* ===== 2026-12-08 站主：加權指數「當日 K 線」看盤圖 =====
   「把加權指數的今日分時做成一個完整看盤的當日 K 線圖，套用相關指標以及即時成交量與相關資訊」；
   「盤中也試官方資料並搭配其他備援，可以即時切換」。
   資料：/api/intraday/kline（intraday_kline.py）。來源可切換：自動／證交所官方（每 5 秒指數＋委託成交統計）／鉅亨／Yahoo。
   每一份資料都標來源、日期、最新一根時間與是否即時；備援與官方或證交所盤中快照比對不一致時照實標出。
   沒有的資料一律顯示「—」，不補值、不畫假的連線（缺的分鐘在圖上就是空的）。
   指標（均線、布林、MACD、KD、RSI）在瀏覽器依目前週期的 K 棒計算；開盤後 K 棒不足時指標前段不畫。
   資訊欄：漲跌家數（盤中快照）、外資台指期淨部位（期交所，標資料日）、權值股貢獻點數（證交所官方日資料，標資料日）、
   今天的全站市場公告。 */
var _k8={src:'auto',tf:1,ind:'macd',ma:true,boll:false,d:null,err:null,t:0,busy:0,again:0,ov:null,ic:null,vw:null,tm:0,k:0};
try{const p=JSON.parse(localStorage.getItem('k8pref')||'{}');
  if(['auto','official','cnyes','yahoo'].includes(p.src))_k8.src=p.src;if([1,5,15].includes(p.tf))_k8.tf=p.tf;
  if(['macd','kd','rsi'].includes(p.ind))_k8.ind=p.ind;if(typeof p.ma==='boolean')_k8.ma=p.ma;if(typeof p.boll==='boolean')_k8.boll=p.boll;}catch(e){}
function k8Save(){try{localStorage.setItem('k8pref',JSON.stringify({src:_k8.src,tf:_k8.tf,ind:_k8.ind,ma:_k8.ma,boll:_k8.boll}));}catch(e){}}
const K8_SRC=[['auto','自動'],['official','證交所'],['cnyes','鉅亨'],['yahoo','Yahoo']];
const K8_NM={official:'證交所',cnyes:'鉅亨',yahoo:'Yahoo'};
const k8Num=v=>(v==null||v==='')?null:(isFinite(+v)?+v:null);
const k8M=t=>{const m=/^(\d{2}):(\d{2})$/.exec(String(t||''));if(!m)return null;const v=(+m[1])*60+(+m[2])-540;return v>=0&&v<=270?v:null;};
const k8Today=d=>!!(d&&d.date&&String(d.date).slice(0,10)===x7Today());   /* 12/08 審查 L4：不用伺服器當時算的 is_today */
const k8T=m=>{const a=540+m;return String(Math.floor(a/60)).padStart(2,'0')+':'+String(a%60).padStart(2,'0');};
async function k8Fetch(u){const ac=window.AbortController?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),30e3):0;
  try{const r=await fetch(u,{cache:'no-store',signal:ac?ac.signal:undefined});let j=null;try{j=await r.json();}catch(e){}
    if(!r.ok&&!(j&&j.error))return {ok:false,error:'HTTP '+r.status};return j||{ok:false,error:'回應格式不對'};}
  catch(e){return {ok:false,error:e&&e.name==='AbortError'?'伺服器回應太慢':'暫時連不上伺服器'};}
  finally{if(tm)clearTimeout(tm);}}
async function k8Load(force){
  if(_k8.busy){if(force)_k8.again=1;return;}
  if(!force&&_k8.d&&Date.now()-_k8.t<55e3)return;
  _k8.busy=1;const want=_k8.src;
  try{const j=await k8Fetch('/api/intraday/kline?source='+encodeURIComponent(want));
    if(!!(j&&j.restricted)){_k8.rs=j;_k8.d=null;_k8.err=null;_k8.t=Date.now();}   /* 12/22 OWNER-1222-MIS-OWNER-ONLY：K 線只給站主 */
    else if(want!==_k8.src){_k8.again=1;}
    else if(j&&j.ok){
      /* 第二輪審查 LOW-3：前一交易日比較這次沒拿到（別的請求正在抓或時限已到）時，同一天沿用上一份（那是已公布的官方日資料） */
      if(!j.compare&&_k8.d&&_k8.d.compare&&_k8.d.date===j.date)j.compare=_k8.d.compare;
      _k8.d=j;_k8.err=null;_k8.t=Date.now();
      /* 伺服器那邊別的請求正在抓這個來源（不排隊等它，先回上一份或「讀取中」）：6 秒後再讀一次 */
      const s0=(j.sources||{})[j.source];if(s0&&s0.busy&&!_k8.bt)_k8.bt=setTimeout(()=>{_k8.bt=0;k8Load(true);},6e3);}
    else{_k8.err=(j&&j.error)||'暫時無法讀取';}}
  finally{_k8.busy=0;}
  k8Paint();
  if(_k8.rs)return;
  if(_k8.again){_k8.again=0;k8Load(true);}
  /* 資訊欄（不擋 K 線）：漲跌家數 1 分鐘、權值股貢獻 5 分鐘（兩者都有自己的伺服器端快取） */
  Promise.all([x6Get('/api/intraday/overview',60e3),x6Get('/api/market/index-contrib',300e3)]).then(([ov,ic])=>{_k8.ov=ov;_k8.ic=ic;const el=document.getElementById('k8-info');if(el)el.innerHTML=k8Info();}).catch(()=>{});
}
function k8Set(k,v){_k8.hi=null;   /* 12/08 審查 L5：換週期／來源後舊的 K 棒索引指到別的時間，提示框先收起 */
  if(k==='src'){if(_k8.src===v)return;_k8.src=v;k8Save();k8Paint();k8Load(true);return;}
  _k8[k]=v;k8Save();k8Paint();}
/* 週期合併：1 分 K → 5／15 分 K（以 09:00 起算的整段；13:30 收盤那一根自成一段）。量有任何一分鐘缺就整段「—」 */
function k8Agg(B,tf){const out=[];let cur=null;
  for(const b of (B||[])){const m=k8M(b[0]),o=k8Num(b[1]),h=k8Num(b[2]),l=k8Num(b[3]),c=k8Num(b[4]);if(m==null||o==null||h==null||l==null||c==null)continue;
    const s=Math.floor(m/tf)*tf,v=k8Num(b[5]),q=k8Num(b[6]);
    if(!cur||cur.s!==s){cur={s,t:k8T(s),o,h,l,c,v,q,m};out.push(cur);}
    else{cur.h=Math.max(cur.h,h);cur.l=Math.min(cur.l,l);cur.c=c;cur.m=m;cur.v=(cur.v==null||v==null)?null:cur.v+v;cur.q=(cur.q==null||q==null)?null:cur.q+q;}}
  return out;}
function k8Sma(a,n){return a.map((_,i)=>{if(i<n-1)return null;let s=0;for(let j=i-n+1;j<=i;j++)s+=a[j];return s/n;});}
function k8Ema(a,n){const k=2/(n+1);let e=null;return a.map((v,i)=>{e=e==null?v:e+k*(v-e);return i<n-1?null:e;});}
function k8Boll(a,n=20,w=2){const m=k8Sma(a,n);return a.map((_,i)=>{if(m[i]==null)return null;let s=0;for(let j=i-n+1;j<=i;j++)s+=(a[j]-m[i])**2;const sd=Math.sqrt(s/n);return [m[i]+w*sd,m[i],m[i]-w*sd];});}
function k8Macd(a){const e1=k8Ema(a,12),e2=k8Ema(a,26),dif=a.map((_,i)=>e1[i]!=null&&e2[i]!=null?e1[i]-e2[i]:null);
  const st=dif.findIndex(v=>v!=null),dea=st<0?dif.map(()=>null):dif.map(()=>null);
  if(st>=0){const k=2/10;let e=null;for(let i=st;i<dif.length;i++){e=e==null?dif[i]:e+k*(dif[i]-e);dea[i]=i-st>=8?e:null;}}
  return a.map((_,i)=>({dif:dif[i],dea:dea[i],osc:dif[i]!=null&&dea[i]!=null?dif[i]-dea[i]:null}));}
function k8Kd(B,n=9){let K=50,D=50;return B.map((b,i)=>{if(i<n-1)return null;let hh=-Infinity,ll=Infinity;for(let j=i-n+1;j<=i;j++){hh=Math.max(hh,B[j].h);ll=Math.min(ll,B[j].l);}
  const rsv=hh>ll?(b.c-ll)/(hh-ll)*100:50;K=K*2/3+rsv/3;D=D*2/3+K/3;return {k:K,d:D};});}
function k8Rsi(a,n){let up=0,dn=0;return a.map((v,i)=>{if(!i)return null;const d=v-a[i-1];
  if(i<=n){up+=Math.max(d,0);dn+=Math.max(-d,0);if(i<n)return null;up/=n;dn/=n;}else{up=(up*(n-1)+Math.max(d,0))/n;dn=(dn*(n-1)+Math.max(-d,0))/n;}
  return up+dn>0?up/(up+dn)*100:50;});}
/* 昨收：與分時卡同一套（m6IntraBody 算好、檢查過的 pv）；這裡沒有就不畫昨收線 */
function k8Html(pv){
  const d=_k8.d,tf=_k8.tf;
  const bar=`<div class="k8-bar"><div class="k8-seg" role="group" aria-label="資料來源">${K8_SRC.map(([k,n])=>{const s=d&&d.sources&&d.sources[k],dot=k==='auto'?'':s?(s.check&&s.check.status==='fail'?'bad':s.fresh?'ok':s.n?'old':'na'):'';return `<button type="button" class="${_k8.src===k?'on':''}" onclick="k8Set('src','${k}')" aria-pressed="${_k8.src===k}">${dot?`<i class="k8-dot ${dot}" aria-hidden="true"></i>`:''}${n}</button>`;}).join('')}</div>
    <div class="k8-seg" role="group" aria-label="K 棒週期">${[1,5,15].map(n=>`<button type="button" class="${tf===n?'on':''}" onclick="k8Set('tf',${n})" aria-pressed="${tf===n}">${n} 分</button>`).join('')}</div>
    <div class="k8-seg" role="group" aria-label="主圖疊加">${[['ma','均線'],['boll','布林']].map(([k,n])=>`<button type="button" class="${_k8[k]?'on':''}" onclick="k8Set('${k}',${!_k8[k]})" aria-pressed="${!!_k8[k]}">${n}</button>`).join('')}</div>
    <div class="k8-seg" role="group" aria-label="副圖指標">${[['macd','MACD'],['kd','KD'],['rsi','RSI']].map(([k,n])=>`<button type="button" class="${_k8.ind===k?'on':''}" onclick="k8Set('ind','${k}')" aria-pressed="${_k8.ind===k}">${n}</button>`).join('')}</div></div>`;
  if(_k8.rs){const N=_k8.rs.notices||[];
    return iaNoteHTML()+`<div class="k8-info"><div><h4>市場公告</h4>${N.length?`<ul class="k8-nt">${N.map(n=>`<li><time>${v5E(n.time)}</time><span title="${v5E(n.body||'')}">${v5E(n.title)}</span></li>`).join('')}</ul>`:`<div class="k8-iv" style="font-size:13px;font-weight:400;color:var(--t2)">${_k8.rs.date?v5E(x6Md(_k8.rs.date))+' ':''}沒有重大市場公告</div>`}</div></div>`;}
  if(!d){return bar+(_k8.err?`<div class="o-empty" style="min-height:220px"><b>當日 K 線暫時無法讀取</b><p>${v5E(_k8.err)}；稍後會自動再試。</p></div>`:'<div class="o-empty" style="min-height:220px"><b>當日 K 線載入中…</b></div>');}
  const B=k8Agg(d.bars,tf);
  const S=d.sources||{},cs=S[d.source]||{},chk=d.check||{},today=k8Today(d);
  /* 12/08 審查 M4：最新一次讀取失敗、或盤中超過 3 分鐘未取得新資料，就不再標「即時」，並寫出這份資料是幾點載入的 */
  const age=Date.now()-_k8.t,late=today&&_mktOpenNow()&&age>180e3,hmL=_k8.t?new Date(_k8.t+8*3600e3).toISOString().slice(11,16):'';
  const switching=!!(d.requested&&d.requested!==_k8.src);   /* L7：切換來源、新資料還沒回來 */
  const src=`${v5E(d.label||'')} · ${v5E(x6Md(d.date))}${today?'':'（最近一個交易日，非今日）'}${cs.last?' · 最新一根 '+v5E(cs.last):''} · ${d.fresh&&!_k8.err&&!late?(today&&_mktOpenNow()?'即時':'完整'):'<span style="color:var(--warn)">非即時</span>'}${chk.status==='fail'?' · <span style="color:var(--warn)">與'+(chk.against==='official'?'證交所官方':'證交所盤中快照')+'比對不一致</span>':chk.status==='pass'&&chk.against!=='self'?' · 已與'+(chk.against==='official'?'證交所官方 K 棒':'證交所盤中快照')+'比對':''}`;
  const stl=switching&&!_k8.err?`<div class="o-lbl">正在讀取${v5E(K8_NM[_k8.src]||'自動選擇')}的資料…（下方暫時仍是${v5E(K8_NM[d.source]||'')}）</div>`
    :_k8.err||late?`<div class="o-lbl" style="color:var(--warn)">${_k8.err?'最新一次讀取失敗（'+v5E(_k8.err)+'）':'已超過 3 分鐘未取得新資料'}，以下是 ${v5E(hmL)} 載入的資料；稍後會自動再試。</div>`:'';
  const why=!switching&&_k8.src==='auto'&&d.source!=='official'?`<div class="o-lbl" style="color:var(--warn)">證交所官方${S.official&&S.official.pending?'盤中尚未提供今天的資料':S.official&&S.official.error?'暫時無法讀取':'資料不夠新'}，自動改用${v5E(K8_NM[d.source]||'')}；可切換來源比較。</div>`:'';
  if(!switching&&_k8.src!=='auto'&&_k8.src!=='official'&&cs.error&&!B.length)return bar+`<div class="o-lbl k8-src">${src}</div>${stl}<div class="o-empty" style="min-height:220px"><b>${v5E(K8_NM[_k8.src]||'')} 本次無法讀取</b><p>${v5E(cs.error)}；可改用其他來源。</p></div>`;
  if(!B.length){const pend=d.source==='official'&&S.official&&S.official.pending;
    return bar+`<div class="o-lbl k8-src">${src}</div>${stl}${why}<div class="o-empty" style="min-height:220px"><b>${pend?'證交所尚未公布這天的分鐘資料':'這個來源目前沒有 K 棒'}</b><p>${pend?'可切換到鉅亨或 Yahoo 看盤中 K 線；官方資料公布後會自動換回。':'可切換其他來源，或稍後再看。'}${today?'下方先顯示證交所盤中快照每分鐘取點的走勢線。':''}</p></div>`;}
  const C=B.map(b=>b.c),N=Math.floor(270/tf)+1,W=760,slot=W/N,xc=s=>((Math.floor(s/tf)+.5)*slot),cw=Math.max(1,slot*.62);
  const ma=_k8.ma?[[5,'var(--mk)'],[10,'var(--acc)'],[20,'color-mix(in srgb,#9b59b6 78%,var(--ink))']].map(([n,col])=>({n,col,v:k8Sma(C,n)})):[];
  const bo=_k8.boll?k8Boll(C):null;
  let lo=Math.min(...B.map(b=>b.l)),hi=Math.max(...B.map(b=>b.h));
  ma.forEach(m=>m.v.forEach(v=>{if(v!=null){lo=Math.min(lo,v);hi=Math.max(hi,v);}}));
  if(bo)bo.forEach(x=>{if(x){lo=Math.min(lo,x[2]);hi=Math.max(hi,x[0]);}});
  const pvn=today&&_k8.pvD===d.date?k8Num(pv):null;if(pvn&&Math.abs(pvn/C[C.length-1]-1)<0.11){lo=Math.min(lo,pvn);hi=Math.max(hi,pvn);}
  const pad=(hi-lo)*0.06||hi*0.001,y0=lo-pad,y1=hi+pad,MH=230,y=v=>(6+(1-(v-y0)/(y1-y0))*(MH-12)).toFixed(1);
  const pvC=new Map(B.map((b,i)=>[b,i?B[i-1].c:pvn])),up=b=>kUp(b.o,b.c,pvC.get(b)),col=b=>up(b)?'var(--o-cu)':'var(--o-cd)';
  const cand=B.map(b=>{const x=xc(b.s),yo=+y(b.o),yc=+y(b.c),top=Math.min(yo,yc),h=Math.max(1,Math.abs(yo-yc));
    return `<path d="M${x.toFixed(1)} ${y(b.h)}V${y(b.l)}" stroke="${col(b)}" vector-effect="non-scaling-stroke"/><rect x="${(x-cw/2).toFixed(1)}" y="${top.toFixed(1)}" width="${cw.toFixed(1)}" height="${h.toFixed(1)}" fill="${col(b)}"/>`;}).join('');
  const line=(vals,stroke,dash)=>{let p='',pen=false;vals.forEach((v,i)=>{if(v==null){pen=false;return;}p+=(pen?'L':'M')+xc(B[i].s).toFixed(1)+' '+y(v)+' ';pen=true;});return p?`<path d="${p}" fill="none" stroke="${stroke}" stroke-width="1.3"${dash?' stroke-dasharray="4 3"':''} vector-effect="non-scaling-stroke"/>`:'';};
  const ov=ma.map(m=>line(m.v,m.col)).join('')+(bo?line(bo.map(x=>x&&x[0]),'var(--t3)',1)+line(bo.map(x=>x&&x[1]),'var(--t2)')+line(bo.map(x=>x&&x[2]),'var(--t3)',1):'');
  const gridH=hh=>`<path d="${[60,120,180,240].map(m=>'M'+xc(m).toFixed(1)+' 0V'+hh).join(' ')}" stroke="var(--line)" vector-effect="non-scaling-stroke"/>`,grid=gridH(MH);
  const pvL=pvn&&pvn>=y0&&pvn<=y1?`<path d="M0 ${y(pvn)}H${W}" stroke="var(--t3)" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>`:'';
  const last=B[B.length-1],hiB=B.reduce((a,b)=>b.h>a.h?b:a),loB=B.reduce((a,b)=>b.l<a.l?b:a);
  const lab=(v,t,cls,side)=>`<span class="k8-yl ${cls||''}" style="${side||'right'}:2px;top:${(+y(v)/MH*100).toFixed(2)}%">${t}</span>`;
  const near=(a,b)=>Math.abs(+y(a)-(+y(b)))<14,pvSide=!pvL?null:!near(pvn,last.c)?'left':!(near(pvn,hiB.h)||near(pvn,loB.l))?'right':null;   /* 12/08 審查 L6 */
  const yls=[lab(hiB.h,'高 '+v5F(hiB.h)+' '+hiB.t),lab(loB.l,'低 '+v5F(loB.l)+' '+loB.t)].concat(pvSide?[lab(pvn,'昨收 '+v5F(pvn),'',pvSide)]:[]).concat([lab(last.c,v5F(last.c),'k8-now '+(pvn?v5C(last.c-pvn):''),'left')]);
  const legend=(_k8.ma?ma.map(m=>{const v=m.v[m.v.length-1];return `<span style="color:${m.col}">MA${m.n} ${v==null?'—':v5F(v)}</span>`;}).join(''):'')+(bo?(()=>{const x=bo[bo.length-1];return `<span>布林(20,2) ${x?v5F(x[0])+'／'+v5F(x[1])+'／'+v5F(x[2]):'—'}</span>`;})():'');
  /* 量：成交金額（億元）。這個來源沒有量就整塊說明，不畫 0 */
  const hasV=B.some(b=>b.v!=null),VH=70,vmax=Math.max(...B.map(b=>b.v||0))||1;
  const vol=hasV?`<svg class="k8-svg" viewBox="0 0 ${W} ${VH}" preserveAspectRatio="none" style="height:${VH}px" aria-hidden="true">${gridH(VH)}${B.map(b=>b.v==null?'':`<rect x="${(xc(b.s)-cw/2).toFixed(1)}" y="${(VH-b.v/vmax*(VH-4)).toFixed(1)}" width="${cw.toFixed(1)}" height="${(b.v/vmax*(VH-4)).toFixed(1)}" fill="${col(b)}" opacity=".75"/>`).join('')}</svg>`:'<div class="o-lbl k8-nov">此來源不提供指數成交量（顯示「—」，不是零）</div>';
  /* 副圖指標 */
  const IH=90,ind=_k8.ind;let isvg='',ileg='';
  if(B.length){
    if(ind==='macd'){const M=k8Macd(C),vals=M.flatMap(x=>[x.dif,x.dea,x.osc]).filter(v=>v!=null),am=Math.max(...vals.map(Math.abs),1e-9),iy=v=>(IH/2-v/am*(IH/2-4)).toFixed(1);
      isvg=`<path d="M0 ${IH/2}H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/>`+M.map((x,i)=>x.osc==null?'':`<rect x="${(xc(B[i].s)-cw/2).toFixed(1)}" y="${Math.min(+iy(x.osc),IH/2).toFixed(1)}" width="${cw.toFixed(1)}" height="${Math.abs(+iy(x.osc)-IH/2).toFixed(1)}" fill="${x.osc>=0?'var(--o-cu)':'var(--o-cd)'}" opacity=".55"/>`).join('');
      const ln=(k,c)=>{let p='',pen=false;M.forEach((x,i)=>{if(x[k]==null){pen=false;return;}p+=(pen?'L':'M')+xc(B[i].s).toFixed(1)+' '+iy(x[k])+' ';pen=true;});return p?`<path d="${p}" fill="none" stroke="${c}" stroke-width="1.3" vector-effect="non-scaling-stroke"/>`:'';};
      isvg+=ln('dif','var(--acc)')+ln('dea','var(--mk)');const z=M[M.length-1]||{};ileg=`<span>MACD(12,26,9)</span><span style="color:var(--acc)">DIF ${z.dif==null?'—':v5F(z.dif)}</span><span style="color:var(--mk)">MACD ${z.dea==null?'—':v5F(z.dea)}</span><span>OSC ${z.osc==null?'—':v5S(z.osc,2)}</span>`;}
    else{const ser=ind==='kd'?(()=>{const K=k8Kd(B);return [[K.map(x=>x&&x.k),'var(--acc)','K'],[K.map(x=>x&&x.d),'var(--mk)','D']];})():[[k8Rsi(C,6),'var(--acc)','RSI6'],[k8Rsi(C,12),'var(--mk)','RSI12']];
      const iy=v=>(4+(1-v/100)*(IH-8)).toFixed(1);
      isvg=`<path d="M0 ${iy(80)}H${W} M0 ${iy(20)}H${W}" stroke="var(--line)" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`+ser.map(([a,c])=>{let p='',pen=false;a.forEach((v,i)=>{if(v==null){pen=false;return;}p+=(pen?'L':'M')+xc(B[i].s).toFixed(1)+' '+iy(v)+' ';pen=true;});return p?`<path d="${p}" fill="none" stroke="${c}" stroke-width="1.3" vector-effect="non-scaling-stroke"/>`:'';}).join('');
      ileg=`<span>${ind==='kd'?'KD(9,3,3)':'RSI'}</span>`+ser.map(([a,c,n])=>`<span style="color:${c}">${n} ${a[a.length-1]==null?'—':v5F(a[a.length-1],1)}</span>`).join('')+'<span style="color:var(--t3)">虛線 80／20</span>';}}
  const need={macd:34,kd:9,rsi:13}[ind],few=B.length<need?`<span style="color:var(--t3)">K 棒 ${B.length} 根，未滿 ${need} 根的前段不計算</span>`:'';
  _k8.vw={B,tf,slot,W,pvn,ma,bo};
  const tk=[0,60,120,180,240,270].map(m=>`<span class="${m===240?'k8-t13':''}" style="left:${(xc(m)/W*100).toFixed(2)}%;transform:translateX(${m===0?'-10%':m===270?'-90%':'-50%'})">${k8T(m)}</span>`).join('');
  return bar+`<div class="o-lbl k8-src">${src}</div>${stl}${why}
    <div class="k8-leg">${legend}</div>
    <div class="k8-chart" id="k8-chart" tabindex="0" aria-label="加權指數 ${v5E(x6Md(d.date))} ${tf} 分 K 線圖，共 ${B.length} 根；可用左右鍵逐根查看">
      <div style="position:relative"><svg class="k8-svg" viewBox="0 0 ${W} ${MH}" preserveAspectRatio="none" style="height:${MH}px" role="img" aria-label="${v5E(d.label||'')} ${tf} 分 K">${grid}${pvL}${ov}${cand}</svg>${yls.join('')}</div>
      <div class="k8-sub"><span>成交金額（億元）</span></div>${vol}
      <div class="k8-sub">${ileg}${few}</div><svg class="k8-svg" viewBox="0 0 ${W} ${IH}" preserveAspectRatio="none" style="height:${IH}px" aria-hidden="true">${gridH(IH)}${isvg}</svg>
      <div class="k8-x" aria-hidden="true">${tk}</div>
      <div class="k8-cross" id="k8-cross" hidden></div><div class="k8-tip" id="k8-tip" hidden></div>
    </div>
    <div class="o-lbl" style="margin-top:6px">${v5E(d.note||'')}${B.length&&(B[B.length-1].s-B[0].s)/tf+1>B.length?'；圖上空白處是該時段這個來源沒有資料（不補值）':''}</div>
    ${k8Flow(B)}<div id="k8-info">${k8Info()}</div>`;
}
/* 量能比較＋委買委賣比（委託統計只有證交所官方提供） */
/* 委買／委賣比走勢的刻度：上緣、下緣與 1，位置用和折線同一條換算（36 − 比例 × 32，滿高 40） */
function k8Tk(lo,hi,one){const y=v=>36-(v-lo)/(hi-lo)*32,o=one?+one:null,r=[[hi,y(hi)],[lo,y(lo)]].filter(([,p])=>o==null||Math.abs(p-o)>8);if(o!=null)r.push([1,o]);
  return `<span class="k8-tk" aria-hidden="true">${r.map(([v,p])=>`<i style="top:${(p/40*100).toFixed(1)}%">${v5F(v,2)}</i>`).join('')}</span>`;}
function k8Flow(B){const d=_k8.d||{},O=d.orders||[],o=O[O.length-1],cmp=d.compare;
  let cum=null,at=null;const R=d.bars||[],vN=R.filter(b=>k8Num(b[5])!=null).length;
  /* 12/08 審查 L3：缺整根 K 棒時加總會偏低 → 要從 09:00 起分鐘連續、每分鐘都有金額才加總 */
  const cont=R.length>0&&R.every((b,i)=>k8M(b[0])===i&&k8Num(b[5])!=null);
  if(o){cum=k8Num(o[7]);at=o[0];}else if(cont){cum=R.reduce((a,b)=>a+k8Num(b[5]),0);at=R[R.length-1][0];}
  const pr=cmp&&at?(cmp.cum_value||[]).find(r=>r[0]===at):null,pc=pr?k8Num(pr[1]):null,full=cmp&&cmp.cum_value&&cmp.cum_value.length?k8Num(cmp.cum_value[cmp.cum_value.length-1][1]):null;
  const vc=`<div class="o-stat">累積成交金額${at?`<small>${v5E(at)}</small>`:''}<b>${cum==null?'—':v5F(cum,1)+' 億'}</b></div><div class="o-stat">前一交易日同時間${cmp?`<small>${v5E(x6Md(cmp.date))}</small>`:''}<b>${pc==null?'—':v5F(pc,1)+' 億'}</b></div><div class="o-stat">量能比<b class="${cum!=null&&pc?v5C(cum-pc):''}">${cum!=null&&pc?v5SP((cum/pc-1)*100,1):'—'}</b></div><div class="o-stat">前一交易日全日<b>${full==null?'—':v5F(full,1)+' 億'}</b></div>`;
  let od;
  if(o){const bn=k8Num(o[1]),bq=k8Num(o[2]),sn=k8Num(o[3]),sq=k8Num(o[4]),dn=k8Num(o[5]),dq=k8Num(o[6]),r=bq&&sq?bq/sq:null,sh=bq!=null&&sq!=null&&bq+sq>0?bq/(bq+sq)*100:null;
    const rs=O.map(x=>{const a=k8Num(x[2]),b=k8Num(x[4]);return a&&b?a/b:null;}),rv=rs.filter(v=>v!=null),rmx=Math.max(...rv,1.0001),rmn=Math.min(...rv,0.9999);
    let sp='';if(rv.length>1){let pen=false;O.forEach((x,i)=>{const m=k8M(x[0]),v=rs[i];if(m==null||v==null){pen=false;return;}sp+=(pen?'L':'M')+(m/270*300).toFixed(1)+' '+(36-(v-rmn)/(rmx-rmn)*32).toFixed(1)+' ';pen=true;});}
    const one=(rmx>1&&rmn<1)?(36-(1-rmn)/(rmx-rmn)*32).toFixed(1):null;
    od=`<div class="k8-ord"><div><div style="display:flex;justify-content:space-between;font-size:12px;color:var(--t3);margin-bottom:6px"><span>累積委買 ${v5F(bq,0)} 張</span><span>累積委賣 ${v5F(sq,0)} 張</span></div>
      ${sh==null?'<div class="o-lbl">委買／委賣張數比例 —</div>':`<div class="o-bar" style="height:10px"><i style="flex:${sh.toFixed(1)};background:var(--o-cu)"></i><i style="flex:${(100-sh).toFixed(1)};background:var(--o-cd)"></i></div>`}
      <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:10px"><div class="o-stat">委買／委賣張數比<b class="${r?v5C(r-1):''}">${r==null?'—':v5F(r,2)}</b></div><div class="o-stat">每筆委買<b>${bn&&bq!=null?v5F(bq/bn,2)+' 張':'—'}</b></div><div class="o-stat">每筆委賣<b>${sn&&sq!=null?v5F(sq/sn,2)+' 張':'—'}</b></div><div class="o-stat">委買筆數<b>${v5F(bn,0)}</b></div><div class="o-stat">委賣筆數<b>${v5F(sn,0)}</b></div><div class="o-stat">每筆成交<b>${dn&&dq!=null?v5F(dq/dn,2)+' 張':'—'}</b></div></div></div>
      <div><div style="font-size:12px;color:var(--t3);margin-bottom:4px">委買／委賣張數比走勢（${v5E(at||'')} 止）</div>${sp?`<div class="k8-sp"><svg viewBox="0 0 300 40" preserveAspectRatio="none" role="img" aria-label="委買委賣張數比從 ${v5F(rv[0],2)} 到 ${v5F(rv[rv.length-1],2)}，最高 ${v5F(Math.max(...rv),2)}、最低 ${v5F(Math.min(...rv),2)}">${one?`<path d="M0 ${one}H300" stroke="var(--t3)" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`:''}<path d="${sp}" fill="none" stroke="var(--ink)" stroke-width="1.4" vector-effect="non-scaling-stroke"/></svg>${k8Tk(rmn,rmx,one)}</div><div style="display:flex;justify-content:space-between;padding-right:40px;font:400 11px var(--mono);color:var(--t3)"><span>09:00</span><span>${one?'虛線＝1（買賣相當）':''}</span><span>13:30</span></div>`:'<div class="o-lbl">—</div>'}</div></div>
      <div class="o-lbl">證交所「每 5 秒委託成交統計」整體市場累積值（股票、ETF、權證等合計，不含零股、鉅額、盤後定價）；委託張數撤單、改量後會減少。比值大於 1 表示掛買的張數多於掛賣，不代表一定上漲。</div>`;}
  else od=`<div class="o-lbl">委買委賣比只有證交所官方「每 5 秒委託成交統計」提供；${(_k8.d||{}).source==='official'?'這天的委託統計暫時無法讀取（—）':'目前顯示的來源沒有這項資料'}。${(_k8.d||{}).source!=='official'?`<button type="button" class="k8-lnk" onclick="k8Set('src','official')">改看證交所官方</button>`:''}</div>`;
  return `<div class="k8-blk"><h3>量能</h3><div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px">${vc}</div><div class="o-lbl" style="margin-top:6px">前一交易日為證交所官方每 5 秒統計；${o?'今日為證交所官方':'今日為目前來源的逐分鐘成交金額加總'}${!o&&cum==null?(vN?'（這個來源有部分分鐘缺 K 棒或成交金額，加總會偏低，所以不加總，顯示「—」）':'（這個來源沒有成交金額，顯示「—」）'):''}。</div></div>
    <div class="k8-blk"><h3>委買委賣比</h3>${od}</div>`;}
/* 盤中快照的品質說明（12/27 從已移除的隱藏區塊搬到看得到的漲跌家數下方）：報價涵蓋不到 9 成標「部分資料」、
   備援補了幾檔、快照不是今天、昨收核對結果。沒抓到任何股票時只留說明，不顯示 0／0 */
function k8Cov(ov){if(!ov)return '';const b=ov.breadth||{},n=(b.up||0)+(b.down||0)+(b.flat||0),cv=ov.coverage,w=[],i=[];
  if(cv!=null&&cv<0.9)w.push(ov.n_stock_req!=null?`部分資料：股票只取得 ${v5F(ov.n_stock_today,0)}／${v5F(ov.n_stock_req,0)} 檔的當日報價${n?'，上面的漲跌家數只算這些':''}`:`部分資料：這一輪只取得約 ${Math.floor(cv*100)}% 的報價${n?'，上面的漲跌家數只算這些':''}`);
  if(_bkAny(ov))i.push(`${_bkList(ov)}備援補${_bkBr(ov)?`（漲跌家數含其中 ${_bkBr(ov)} 檔股票）`:''}。備援每檔的昨收都和官方核對；成交價只有抽樣的部分和證交所 MIS 核對`);
  const q=ov.quality;if(q&&q.mismatch_rate!=null)i.push(`資料核對：昨收與官方吻合 ${((1-q.mismatch_rate)*100).toFixed(1)}%（${v5F(q.checked,0)} 檔）`);
  return (w.length?`<div class="o-lbl" style="color:var(--warn)">${w.join('；')}</div>`:'')+(i.length?`<div class="o-lbl">${i.join('；')}</div>`:'');}
/* 資訊欄：每項都標來源與資料時間 */
function k8Info(){const d=_k8.d||{},ov=_k8.ov,ic=_k8.ic,tx=(_x6.m||{}).tx;
  const b=ov&&ov.breadth,bt=b&&(b.up||0)+(b.down||0)+(b.flat||0),lm=b&&(b.limit_known==null?b.limit_up!=null:b.limit_known*10>=bt*9);   /* 漲跌停價缺太多時家數未知，顯示「—」 */
  const tm=ov&&ov.snap_time?'報價取樣 '+v5E(ov.snap_time)+(ov.snap_today===false?'（非今日）':''):'';
  const br=bt?`<div class="k8-iv"><b class="up">上漲 ${v5F(b.up,0)}</b><b class="down">下跌 ${v5F(b.down,0)}</b><b>平盤 ${v5F(b.flat,0)}</b><small>漲停 ${lm?v5F(b.limit_up,0):'—'}／跌停 ${lm?v5F(b.limit_down,0):'—'}</small></div><div class="o-lbl">${v5E(b.scope||'')}${tm?' · '+tm:''}${ov.breadth_fresh?'':' · 非即時'}</div>${k8Cov(ov)}`:'<div class="k8-iv">—</div><div class="o-lbl">'+(_bkAny(ov)?'這一輪能判定漲跌的股票不足':'盤中快照暫無漲跌家數')+(tm?' · '+tm:'')+'</div>'+k8Cov(ov);
  const F=tx&&tx.items&&tx.items['外資及陸資'];
  const fx=F&&F.tx_net_oi!=null?`<div class="k8-iv"><b class="${v5C(F.tx_net_oi)}">${v5S(F.tx_net_oi)} 口</b>${F.equiv_net_oi!=null?`<small>等效大台 ${v5S(F.equiv_net_oi)} 口</small>`:''}</div><div class="o-lbl">期交所三大法人 · ${v5E(x6Md(tx.date))}${tx.date&&String(tx.date).slice(0,10)!==x7Today()?'（非今日；期交所盤後公布）':''}</div>`:'<div class="k8-iv">—</div><div class="o-lbl">期交所資料暫時無法讀取</div>';
  let ct;if(ic&&ic.ok){const ok=icPtsOk(ic),g=(ic.gainers||[]).slice(0,3),l=(ic.losers||[]).slice(0,3);
    ct=ok?`<div class="k8-ct">${g.map(r=>`<span onclick="goToInstrument('${jsA(v5E(r.code))}')"><i title="${v5E(r.name)}">${v5E(r.name)}</i><b class="up">${v5S(r.points,2)}</b></span>`).join('')}${l.map(r=>`<span onclick="goToInstrument('${jsA(v5E(r.code))}')"><i title="${v5E(r.name)}">${v5E(r.name)}</i><b class="down">${v5S(r.points,2)}</b></span>`).join('')}</div><div class="o-lbl">點數 · 證交所官方日資料 ${v5E(x6Md(ic.date))}${ic.date&&String(ic.date).slice(0,10)!==x7Today()?'（非今日，收盤後更新）':''} · 估算值，已與官方漲跌點數對帳</div>`
      :`<div class="k8-iv">—</div><div class="o-lbl">${v5E(x6Md(ic.date))} 個股加總與官方指數漲跌對帳未通過，不顯示點數</div>`;}
  else ct=`<div class="k8-iv">—</div><div class="o-lbl">${ic&&ic.computing?'計算中':'暫時無法讀取'}</div>`;
  const N=d.notices||[];
  const nt=N.length?`<ul class="k8-nt">${N.map(n=>`<li><time>${v5E(n.time)}</time><span title="${v5E(n.body||'')}">${v5E(n.title)}</span></li>`).join('')}</ul>`:`<div class="k8-iv" style="font-size:13px;font-weight:400;color:var(--t2)">${d.date?v5E(x6Md(d.date))+' ':''}沒有重大市場公告</div><div class="o-lbl">大盤或國際市場急漲急跌時，系統會在這裡與通知中心發布</div>`;
  return `<div class="k8-info"><div><h4>漲跌家數</h4>${br}</div><div><h4>外資台指期淨部位</h4>${fx}</div><div><h4>權值股貢獻點數</h4>${ct}</div><div><h4>市場公告</h4>${nt}</div></div>`;}
/* 十字線與逐根資訊（滑鼠、觸控、左右鍵） */
function k8Tip(i){const v=_k8.vw,cr=document.getElementById('k8-cross'),tp=document.getElementById('k8-tip'),ch=document.getElementById('k8-chart');if(!v||!cr||!tp||!ch)return;
  if(i==null||!v.B[i]){cr.hidden=true;tp.hidden=true;_k8.hi=null;return;}
  _k8.hi=i;const b=v.B[i],x=((Math.floor(b.s/v.tf)+.5)*v.slot)/v.W*100,pv=i?v.B[i-1].c:v.pvn;
  cr.hidden=false;cr.style.left=x+'%';
  const ma=v.ma.map(m=>m.v[i]==null?'':`<div><span>MA${m.n}</span><b>${v5F(m.v[i])}</b></div>`).join('');
  tp.innerHTML=`<div class="k8-tt">${v5E(b.t)}${v.tf>1?'–'+v5E(k8T(Math.min(270,b.s+v.tf-1))):''}</div><div><span>開</span><b>${v5F(b.o)}</b></div><div><span>高</span><b>${v5F(b.h)}</b></div><div><span>低</span><b>${v5F(b.l)}</b></div><div><span>收</span><b class="${pv?v5C(b.c-pv):''}">${v5F(b.c)}</b></div><div><span>${i?'較前一根':'較昨收'}</span><b class="${pv?v5C(b.c-pv):''}">${pv?v5S(b.c-pv,2):'—'}</b></div><div><span>金額</span><b>${b.v==null?'—':v5F(b.v,2)+' 億'}</b></div>${b.q!=null?`<div><span>張數</span><b>${v5F(b.q,0)}</b></div>`:''}${ma}`;
  tp.hidden=false;tp.style.left=(x>55?'auto':`calc(${x}% + 10px)`);tp.style.right=(x>55?`calc(${100-x}% + 10px)`:'auto');}
function k8Bind(){const ch=document.getElementById('k8-chart');if(!ch||ch._k8b)return;ch._k8b=1;
  const pick=e=>{const v=_k8.vw;if(!v||!v.B.length)return null;const r=ch.getBoundingClientRect(),f=(e.clientX-r.left)/r.width,s=Math.floor(f*v.W/v.slot)*v.tf;
    let best=null,bd=1e9;v.B.forEach((b,i)=>{const dd=Math.abs(b.s-s);if(dd<bd){bd=dd;best=i;}});return bd<=v.tf*2?best:null;};
  ch.addEventListener('pointermove',e=>k8Tip(pick(e)));ch.addEventListener('pointerdown',e=>k8Tip(pick(e)));
  ch.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')k8Tip(null);});
  ch.addEventListener('keydown',e=>{const v=_k8.vw;if(!v||!v.B.length)return;let i=_k8.hi==null?v.B.length-1:_k8.hi;
    if(e.key==='ArrowLeft')i=Math.max(0,i-1);else if(e.key==='ArrowRight')i=Math.min(v.B.length-1,i+1);else if(e.key==='Escape'){k8Tip(null);return;}else return;e.preventDefault();k8Tip(i);});
  ch.addEventListener('blur',()=>k8Tip(null));}
function k8Paint(){const el=document.getElementById('k8-box');if(!el)return;const hi=_k8.hi;_k8.vw=null;el.innerHTML=k8Html(_k8.pv);k8Bind();if(hi!=null&&_k8.vw&&_k8.vw.B[hi])k8Tip(hi);
  /* K 線有 K 棒：藏起舊的走勢線；K 線無法讀取：顯示走勢線當備援（證交所即時行情每分鐘取點） */
  const st=_k8.err||(k8Today(_k8.d)&&_mktOpenNow()&&Date.now()-_k8.t>180e3);   /* 12/08 審查 M4：K 線讀取失敗或過期時，走勢線也顯示 */
  const cd=document.getElementById('m6-kcard');if(cd)cd.classList.toggle('k8-on',!!(_k8.vw&&_k8.vw.B.length)&&!st);}
/* 分時卡呼叫：放一個容器，第一次進來才載入；之後由計時器更新 */
function k8Mount(){setTimeout(()=>{k8Paint();k8Load(false);k8Timer();},0);return `<div id="k8-box" class="k8">${k8Html(_k8.pv)}</div>`;}
/* 停在總覽頁、頁面可見時：盤中每 60 秒重讀；收盤後到 16:00 每 5 分鐘（等官方完整資料）；其他時間不讀 */
function k8Timer(){if(_k8.tm)return;_k8.tm=setInterval(()=>{if(_k8.rs||window._curPage!=='marketoverview'||document.hidden||!document.getElementById('k8-box'))return;_k8.k++;
  const m=m6TpeMin(),d=_k8.d;if(m==null)return;
  if(_mktOpenNow()){if(_k8.k%3===0)k8Load(true);return;}
  if(m>=810&&m<=960&&d&&k8Today(d)&&!(d.source==='official'&&d.fresh&&(d.sources.official||{}).last==='13:30')&&_k8.k%15===0)k8Load(true);},20e3);}
/*lazy:end*/
