/* ===== 2026-12-06 站主：權值股監控（個股對加權指數的貢獻點數）＋逐筆完整性驗證，全部官方資料 =====
   資料：/api/market/index-contrib（index_contrib.py；證交所 STOCK_DAY_ALL、MI_INDEX、TWT84U、TWT49U、TWT85U、上市公司基本資料，
   依證交所《發行量加權股價指數編製要點》判定成分股與基準價）。
   點數是依官方資料計算的估算值（證交所未公布逐檔貢獻），所以卡片一定同時顯示「個股加總 vs 官方指數漲跌點數」的對帳結果；
   對帳未通過時後端不給點數（null），這裡只顯示權重與漲跌幅，也不提供依點數排序的分頁。 */
var _ic={d:null,tab:'w',q:'',n:50,err:null,t:0,busy:0,again:0,retry:0,open:false,at:null};
/* 2026-12-06：極小的非零值四捨五入後是 0，改顯示「+<0.01」「−<0.01」，不再出現「−0.00」 */
const icS=(v,d=2)=>{if(v==null||v==='')return '—';const n=Number(v);if(!isFinite(n))return '—';const u=Math.pow(10,-d);if(n!==0&&Math.abs(n)<u/2)return (n>0?'+':'−')+'<'+u.toFixed(d);return (n>0?'+':n<0?'−':'')+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});};
const icN=v=>(v==null||v==='')?null:(isFinite(+v)?+v:null);
const icMD=s=>v4oE(s&&/^\d{4}-\d{2}-\d{2}$/.test(String(s))?String(s).slice(5).replace('-','/'):'—');
const icHM=t=>{const n=Number(t);if(!isFinite(n)||n<=0)return '—';const d=new Date(n*1000+8*3600e3).toISOString();return d.slice(5,10).replace('-','/')+' '+d.slice(11,16);};
const icPtsOk=d=>!!(d&&d.points_ok===true&&d.check&&(d.check.status==='pass'||d.check.status==='warn'));
async function icLoad(force){
  if(_ic.busy){if(force)_ic.again=1;return;}
  if(!force&&_ic.d&&Date.now()-_ic.t<270e3){return;}
  _ic.busy=1;
  const ac=window.AbortController?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),30e3):0;
  let changed=false;
  try{const r=await fetch('/api/market/index-contrib',{cache:'no-store',signal:ac?ac.signal:undefined});let j=null;try{j=await r.json();}catch(e){}
    if(j&&j.ok){changed=!_ic.d||_ic.d.computed_at!==j.computed_at||_ic.d.stale!==j.stale||_ic.d.date!==j.date||!!_ic.err;_ic.d=j;_ic.err=null;_ic.t=Date.now();_ic.retry=0;}
    else{_ic.err=(j&&j.error&&!_ic.d)?String(j.error):`暫時取不到（HTTP ${r.status}）`;_ic.computing=!!(j&&j.computing);changed=true;}}
  catch(e){_ic.err=e&&e.name==='AbortError'?'官方資料回應太慢':'暫時連不上伺服器';_ic.computing=false;changed=true;}
  finally{if(tm)clearTimeout(tm);_ic.busy=0;}
  if(!_ic.d&&_ic.err&&_ic.retry<12){_ic.retry++;setTimeout(()=>icLoad(true),10e3);}   /* 冷啟動時後端在背景計算，稍後自動重試 */
  if(changed){icDraw();try{v4oMovers();}catch(e){}}
  if(_ic.again){_ic.again=0;icLoad(true);}
}
const IC_TABS=[['w','權值前 30',0],['map','熱力圖',0],['up','拉抬最多',1],['dn','拖累最多',1],['sec','產業',0],['all','全部',0]];
function icTabsAvail(){const ok=icPtsOk(_ic.d);return IC_TABS.filter(t=>ok||!t[2]);}
function icTab(t,focus){
  if(!icTabsAvail().some(x=>x[0]===t))t='w';
  _ic.tab=t;_ic.n=50;
  document.querySelectorAll('#ic-tabs .tab').forEach(b=>{const on=b.dataset.t===t;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');b.tabIndex=on?0:-1;if(on&&focus)b.focus();});
  const q=document.getElementById('ic-q');if(q)q.hidden=t!=='all';
  icDrawList();
}
function icTabKey(e){
  const ts=icTabsAvail().map(x=>x[0]);let i=ts.indexOf(_ic.tab);
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){i=(i+(e.key==='ArrowRight'?1:-1)+ts.length)%ts.length;}
  else if(e.key==='Home')i=0;else if(e.key==='End')i=ts.length-1;else return;
  e.preventDefault();icTab(ts[i],true);
}
function icSearch(v){_ic.q=String(v||'').trim();_ic.n=50;icDrawList();}
function icMore(){_ic.n+=100;icDrawList();const b=document.querySelector('#ic-list .ic-more');if(b)b.focus();}
const icKey=(e,code)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();goToInstrument(code);}};
/* 同一畫面正負都有 → 以中線分左右；只有單一方向 → 用整條寬度，小數值也看得出差別 */
let _icMixed=true;
function icBar(p,w,show,cut){
  if(!show||p==null||!isFinite(p)||p===0)return '<span class="ic-bar" aria-hidden="true"></span>';
  const c=p>0?'var(--o-cu)':'var(--o-cd)',k=cut?' class="cut"':'';
  if(!_icMixed)return `<span class="ic-bar one${p<0?' neg':''}" aria-hidden="true"><i${k} style="width:${w};background-color:${c}"></i></span>`;
  return `<span class="ic-bar" aria-hidden="true"><span class="l">${p<0?`<i${k} style="width:${w};background-color:${c}"></i>`:''}</span><span>${p>0?`<i${k} style="width:${w};background-color:${c}"></i>`:''}</span></span>`;
}
const icMix=a=>{const v=a.map(icN).filter(x=>x!=null);_icMixed=v.some(x=>x>0)&&v.some(x=>x<0);};
/* 2026-12-06（版面驗證）：台積電一檔常比第二名大好幾倍，線性比例會讓其他列只剩細線。
   最大值超過第二名 2 倍時，比例尺改用第二名（×1.15），超過比例尺的條畫滿並加斜線表示「已截斷」，數字照實顯示 */
let _icCut=0;
const icMax=a=>{const v=a.map(icN).filter(x=>x!=null).map(Math.abs).sort((x,y)=>y-x);_icCut=0;if(!v.length)return 1e-9;if(v.length>1&&v[1]>0&&v[0]>2*v[1]){_icCut=v[1]*1.15;return _icCut;}return Math.max(1e-9,v[0]);};
const icCutNote=()=>_icCut?'；條長以本頁第二大的值為比例，特別長的以斜線標示截斷，點數照實顯示':'';
function icRow(r,mx,showPts){
  const p=showPts?icN(r.points):null,w=mx>0&&p!=null?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%',cut=p!=null&&Math.abs(p)>mx;
  return `<div class="ic-r" role="button" tabindex="0" onclick="goToInstrument('${jsA(v4oE(r.code))}')" onkeydown="icKey(event,'${jsA(v4oE(r.code))}')" aria-label="${v4oE(r.name)} ${v4oE(r.code)}，權重 ${v3Fmt(r.weight,2)}%，漲跌 ${r.pct==null?'無資料':icS(r.pct)+'%'}${showPts?'，貢獻 '+icS(p)+' 點':''}${r.check==='warn'?'，有注意事項':''}">
    <span class="ic-rk"${r.rank!=null?` title="權重排名第 ${v4oE(r.rank)}"`:''}>${r.rank!=null?v4oE(r.rank):''}</span>
    <span class="ic-nm"><b>${v4oE(r.name)} <em>${v4oE(r.code)}</em>${r.check==='warn'?'<i class="ic-wn" title="'+v4oE((r.notes||[]).join('；'))+'">注意</i>':''}</b><small>權重 ${v3Fmt(r.weight,2)}%　<span class="${v3Cls(r.pct)}">${icS(r.pct)}${r.pct==null?'':'%'}</span>${r.sector?`<i class="idt">　</i><span class="ind">${v4oE(r.sector)}</span>`:''}</small></span>
    ${icBar(p,w,showPts,cut)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
function icSecRow(x,mx,showPts){
  const p=showPts?icN(x.points):null,w=mx>0&&p!=null?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%',cut=p!=null&&Math.abs(p)>mx;
  return `<div class="ic-r ic-sec"><span class="ic-rk"></span><span class="ic-nm"><b>${v4oE(x.sector)}</b><small>${v4oE(x.n)} 檔　合計權重 ${v3Fmt(x.weight,2)}%</small></span>
    ${icBar(p,w,showPts,cut)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
/* 12/27 權值股熱力圖：面積＝權重、顏色＝漲跌幅。版面用 squarified treemap（盡量接近正方形），座標以百分比輸出，改變寬度不用重算 */
function icTree(vals,W,H){
  const out=[],sum=vals.reduce((a,b)=>a+b,0);if(!(sum>0)||!(W>0)||!(H>0))return out;
  const A=vals.map(v=>v/sum*W*H);let x=0,y=0,w=W,h=H,i=0;
  const worst=(row,s,side)=>Math.max(...row.map(a=>Math.max(side*side*a/(s*s),s*s/(side*side*a))));
  while(i<A.length){
    const side=Math.min(w,h);let row=[A[i]],s=A[i];
    while(i+row.length<A.length){const n=A[i+row.length];if(worst([...row,n],s+n,side)>worst(row,s,side))break;row.push(n);s+=n;}
    const t=s/side;let p=0;
    row.forEach(a=>{const L=a/t;out.push(w>=h?{x,y:y+p,w:t,h:L}:{x:x+p,y,w:L,h:t});p+=L;});
    if(w>=h){x+=t;w-=t;}else{y+=t;h-=t;}
    i+=row.length;}
  return out;}
/* 12/27 熱力圖格子的字：實際量文字寬度決定放什麼（個股、類股兩張圖共用）。
   依序試：名稱＋漲跌幅（字級由大到小，再試名稱折兩行）→ 只放名稱 → 只留顏色。完整名稱與數值一律在 title、aria-label 與點開後的內容 */
const TM_FS=[20,18,16,14,13,12];let _tmCx=null,_tmFt=0;
function tmW(t,fs,wt){if(!_tmCx){_tmCx=document.createElement('canvas').getContext('2d');}_tmCx.font=`${wt} ${fs}px ${getComputedStyle(document.body).fontFamily}`;return _tmCx.measureText(t).width*1.03+1;}   /* 多留 3%：網頁字型晚到時寬度會差一點 */
function tmLn(t,fs,w){let n=1,x=0;for(const k of String(t).match(/[A-Za-z0-9.&'\-]+\s*|[^A-Za-z0-9]/g)||[]){const kw=tmW(k.trimEnd()||k,fs,600);if(kw>w)return 99;if(x+kw>w){n++;x=0;}x+=tmW(k,fs,600)-1;}return n;}
function tmFit(n,v,W,H){
  const tg=W<72||H<48,w=W-4-(tg?8:14),h=H-4-(tg?2:12),mx=Math.max(12,Math.min(20,Math.sqrt(W*H)/9)),F=TM_FS.filter(f=>f<=mx+.5),sm=f=>Math.max(12,Math.round(f*.72)),L=n.length?1:0;
  const ok=(f,ln,val)=>ln*f*1.25+(val?sm(f)*1.3:0)<=h&&(!val||tmW(v,sm(f),500)<=w);
  if(L)for(const val of [1,0])for(const ml of [1,2])for(const f of F){if(ml===2&&f>14)continue;const ln=ml===1?(tmW(n,f,600)<=w?1:99):tmLn(n,f,w);if(ln<=ml&&ok(f,ln,val))return {f,cls:(tg?' tg':'')+(ln>1?' w2':''),h:`<b>${v4oE(n)}</b>${val?`<small style="--sf:${sm(f)}px">${v4oE(v)}</small>`:''}`};}
  return {f:12,cls:' tg',h:''};}
/* 容器扣掉左右內距後的寬度（clientWidth 含內距，直接用會把格子估得太寬） */
const tmBox=el=>{if(!el.clientWidth)return 0;const s=getComputedStyle(el);return el.clientWidth-(parseFloat(s.paddingLeft)||0)-(parseFloat(s.paddingRight)||0);};
/* 寬度變了（轉向、收合側欄、改視窗）就重畫：格子的長寬比與放得下的字都會不同 */
function tmWatch(el,fn){el._tmF=fn;if(el._tmO||!window.ResizeObserver)return;let w=el.clientWidth,t=0;
  if(!_tmFt&&document.fonts){_tmFt=1;document.fonts.addEventListener('loadingdone',()=>document.querySelectorAll('.ic-tm').forEach(m=>{const p=m.parentElement;if(p&&p._tmF&&p.clientWidth)p._tmF();}));}   /* 網頁字型比畫面晚到時，用新字型重量一次 */
  el._tmO=new ResizeObserver(()=>{const x=el.clientWidth;if(!x||Math.abs(x-w)<2)return;w=x;clearTimeout(t);t=setTimeout(()=>{if(el.isConnected&&el.querySelector('.ic-tm'))el._tmF();},120);});el._tmO.observe(el);}
const IC_HOT=4;   /* 漲跌幅到 ±4% 顏色就到最深（漲跌停 10%，但權值股多半在 4% 內，用 10% 會整片看不出差別） */
function icMap(el,d){
  const mob=matchMedia('(max-width:640px)').matches,N=mob?18:40,W=tmBox(el)||340,H=mob?420:460;
  const all=(d.all||[]).filter(a=>icN(a[2])>0),top=all.slice(0,N),tw=top.reduce((s,a)=>s+a[2],0);
  if(!top.length){el.innerHTML='<div class="o-lbl" style="padding:12px 6px">這次沒有權重資料</div>';return;}
  const cells=top.map(a=>({c:a[0],n:a[1],w:a[2],p:icN(a[3])})).sort((a,b)=>b.w-a.w);
  const T=icTree(cells.map(c=>c.w),W,H),q=v=>v.toFixed(3)+'%';
  el.innerHTML=`<div class="o-lbl" style="margin-bottom:8px">面積是占加權指數的權重，顏色是當日漲跌幅；點一下看個股。圖上是權重前 ${top.length} 檔，合計占指數 ${v3Fmt(tw,1)}%。</div>
    <div class="ic-tm" style="height:${H}px">${T.map((t,i)=>{const c=cells[i],k=c.p==null||c.p===0?0:Math.round(12+38*Math.min(1,Math.abs(c.p)/IC_HOT)),ft=tmFit(c.n||'',icS(c.p)+(c.p==null?'':'%'),t.w,t.h);
      const st=`left:${q(t.x/W*100)};top:${q(t.y/H*100)};width:${q(t.w/W*100)};height:${q(t.h/H*100)};--f:${ft.f}px${k?`;background:color-mix(in srgb,var(${c.p>0?'--o-cu':'--o-cd'}) ${k}%,var(--s2))`:''}`;
      return `<button type="button" class="ic-tc${ft.cls}" style="${st}" onclick="goToInstrument('${jsA(v4oE(c.c))}')" title="${v4oE(c.n)} ${v4oE(c.c)}　權重 ${v3Fmt(c.w,2)}%　漲跌 ${icS(c.p)}${c.p==null?'':'%'}" aria-label="${v4oE(c.n)} ${v4oE(c.c)}，權重 ${v3Fmt(c.w,2)}%，漲跌 ${c.p==null?'無資料':icS(c.p)+'%'}"><span>${ft.h}</span></button>`;}).join('')}</div>
    <div class="ic-lg" aria-hidden="true"><span>跌 ${IC_HOT}% 以上</span><i style="background:linear-gradient(90deg,color-mix(in srgb,var(--o-cd) 50%,var(--s2)),color-mix(in srgb,var(--o-cd) 12%,var(--s2)) 49%,var(--s2) 49% 51%,color-mix(in srgb,var(--o-cu) 12%,var(--s2)) 51%,color-mix(in srgb,var(--o-cu) 50%,var(--s2)))"></i><span>漲 ${IC_HOT}% 以上</span></div>`;tmWatch(el,()=>{if(_ic.tab==='map'&&_ic.d)icMap(el,_ic.d);});}
function icDrawList(){
  const el=document.getElementById('ic-list');const d=_ic.d;if(!el||!d)return;
  const ok=icPtsOk(d);
  if(_ic.tab==='map'){icMap(el,d);return;}
  let rows=[],note='';
  if(_ic.tab==='w'){rows=d.top_weight||[];const s=d.summary||{},a=[icN(s.top_weight_sum)!=null&&`合計權重 ${v3Fmt(s.top_weight_sum,2)}%`,ok&&icN(s.top_points_sum)!=null&&`合計貢獻 ${icS(s.top_points_sum)} 點`].filter(Boolean).join('、');note=`依前一日市值權重排序的前 ${rows.length} 檔${a?'，'+a:''}。`;}   /* 沒有的數字整句不寫 */
  else if(_ic.tab==='up'){rows=d.gainers||[];note='本交易日把指數往上拉最多的個股（貢獻點數由大到小；左側數字是權重排名）';}
  else if(_ic.tab==='dn'){rows=d.losers||[];note='本交易日把指數往下拉最多的個股（貢獻點數由大到小；左側數字是權重排名）';}
  else if(_ic.tab==='sec'){
    const s=(d.sectors||[]).slice().sort((a,b)=>ok?(icN(a.points)??0)-(icN(b.points)??0):(b.weight-a.weight));
    icMix(ok?s.map(x=>x.points):[]);const mx=icMax(ok?s.map(x=>x.points):[]);
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">各產業所有成分股的貢獻點數加總（產業依證交所公司基本資料的產業別）${ok?'':'；這次對帳未通過，依合計權重排序、不顯示點數'}${icCutNote()}。</div>`+
      s.map(x=>icSecRow(x,mx,ok)).join('');
    return;}
  else{
    const q=_ic.q.toLowerCase();
    const all=(d.all||[]).map((a,i)=>({code:a[0],name:a[1],weight:a[2],pct:a[3],points:a[4],check:a[5]?'warn':'ok',rank:i+1}))
      .filter(r=>!q||String(r.code).includes(q)||String(r.name).toLowerCase().includes(q));
    const vis=all.slice(0,_ic.n);icMix(ok?vis.map(r=>r.points):[]);const mx=icMax(ok?vis.map(r=>r.points):[]);
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px" aria-live="polite">全部 ${v4oE((d.all||[]).length)} 檔成分股，依權重排序${q?`；符合「${v4oE(_ic.q)}」${all.length} 檔`:''}${icCutNote()}。</div>`+
      (all.length?vis.map(r=>icRow(r,mx,ok)).join(''):'<div class="o-lbl" style="padding:12px 6px">找不到符合的個股</div>')+
      (all.length>_ic.n?`<button type="button" class="ic-more" onclick="icMore()">再顯示 ${Math.min(100,all.length-_ic.n)} 檔（還有 ${all.length-_ic.n} 檔）</button>`:'');
    return;}
  /* 各頁以本頁數值定比例（大跌日拉抬頁若與拖累頁共用比例，條會全部只剩細線） */
  const cut=!_ic.full&&rows.length>5;   /* 12/26 UX-3：先看前 5 檔（12/27 起桌機也是：卡片改放市場總覽，和成交值排行並排） */
  icMix(ok?rows.map(r=>r.points):[]);const mx=icMax(ok?rows.map(r=>r.points):[]);
  if(_ic.tab!=='w')note=note.replace(/）$/,'');
  el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">${_ic.tab==='w'?note.replace(/。$/,''):note}${icCutNote()}${_ic.tab==='w'?'。':'）。'}</div>`+(rows.length?(cut?rows.slice(0,5):rows).map(r=>icRow(r,mx,ok)).join('')+(cut?`<button type="button" class="ic-more" onclick="_ic.full=true;icDrawList()">顯示全部 ${rows.length} 檔</button>`:''):'<div class="o-lbl" style="padding:12px 6px">本交易日沒有這類個股</div>');
}
function icLi(list,fn){return (list||[]).map(x=>`<li>${fn(x)}</li>`).join('');}
function icDraw(){
  const el=document.getElementById('ic-b'),mt=document.getElementById('ic-mt');if(!el)return;
  const d=_ic.d;
  if(!d){el.innerHTML=_ic.err?`<div class="o-lbl" style="padding:8px 0">${v4oE(_ic.err)}${_ic.retry&&_ic.retry<12?(_ic.computing?'；伺服器正在向證交所取資料計算，稍後自動重試':'；稍後自動重試'):''}</div>`:'<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';return;}
  const ae=document.activeElement,qFocus=ae&&ae.id==='ic-q',qPos=qFocus?ae.selectionStart:null;
  const inEl=ae&&el.contains(ae),fTab=inEl&&ae.closest('#ic-tabs')?ae.dataset.t:null,fSum=inEl&&ae.tagName==='SUMMARY';
  const ck=el.querySelector('details.ic-ck');if(ck)_ic.open=ck.open;
  const c=d.check||{},ix=d.index||{},sm=d.summary||{},ok=icPtsOk(d);
  if(!icTabsAvail().some(t=>t[0]===_ic.tab))_ic.tab='w';
  if(mt)mt.textContent=`${d.date&&/^\d{4}-\d{2}-\d{2}$/.test(d.date)?d.date.slice(5).replace('-','/'):'—'} 收盤　依證交所官方資料計算`;
  /* 2026-12-24 P0-5：缺漏資料但加總仍與官方一致時，用中性的溯源說明（缺幾項、展開看是哪些），不寫成像故障的「資料來源不全」 */
  const _gn=(c.gaps||[]).length;
  const st={pass:['ok','','對帳通過'],warn:d.warn_reason==='gaps'?['wn','',`對帳一致　缺 ${_gn||'部分'}${_gn?' 項':''}資料（展開看明細）`]:['wn','','差距偏大'],fail:['bad','','對帳未通過']}[c.status]||['wn','','未對帳'];
  const nz=v=>v==null?'—':v4oE(v),pt=v=>ok&&icN(v)!=null?icS(v)+' 點':'';
  const ckt=[ok&&c.sum_points!=null&&c.resid!=null?`個股貢獻加總 <b>${icS(c.sum_points)}</b> 點，證交所公布 <b>${icS(c.official_points)}</b> 點，差 ${v3Fmt(Math.abs(c.resid),2)} 點${c.resid_pct!=null?'（'+v3Fmt(c.resid_pct,2)+'%）':''}`:[icN(c.official_points)!=null&&`證交所公布 <b>${icS(c.official_points)}</b> 點`,!ok&&'本站個股加總未通過檢核，不公布'].filter(Boolean).join('；'),
    [icN(c.included)!=null&&`成分股 ${v4oE(c.included)} 檔`,c.excluded&&`資料缺漏排除 ${v4oE(c.excluded)} 檔`,icN(c.warned)!=null&&`注意 ${v4oE(c.warned)} 檔`].filter(Boolean).join('、')].filter(Boolean).join('；');
  const src=icLi(d.sources,s=>`${v4oE(s.name)}${s.missing?'（這次取不到）':s.date?'（資料日 '+v4oE(s.date)+'）':s.fetched_at?'（取得於 '+v4oE(icHM(s.fetched_at))+'）':s.note?'：'+v4oE(s.note):''}`);
  const exl=icLi(d.excluded_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE(x.reason)}`);
  const nml=icLi(d.nonmember_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE(x.reason)}`);
  const wnl=icLi(d.warn_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE((x.notes||[]).join('；'))}`);
  const lf=d.latest_failed;
  el.innerHTML=`
    ${d.stale?`<div class="ic-note" role="status">${lf?`${icMD(lf.date)} 的計算對帳未通過（${v4oE(((lf.check||{}).problems||[]).join('；')||'個股加總與官方差距過大或資料缺漏過多')}），暫不公布；`:`最新一次計算沒有完成（${v4oE(d.stale_reason||'官方資料暫時取不到')}）；`}以下是上一次通過對帳的結果（${icMD(d.date)}）。</div>`:''}
    ${_ic.err?`<div class="ic-note" role="status">剛才重新整理失敗（${v4oE(_ic.err)}），以下仍是 ${v4oE(icHM(d.computed_at))} 計算的資料。</div>`:''}
    ${d.behind?`<div class="ic-note">證交所還沒公布最新交易日的收盤資料（或今天休市），以下是 ${icMD(d.date)} 的結果；官方公布後會自動更新。</div>`:''}
    <div class="ic-sum o-inset">
      <div class="o-stat">加權指數（官方）<b>${v3Fmt(ix.close,2)}</b>${icN(ix.change)==null?'':`<span class="${v3Cls(ix.change)}">${icS(ix.change)} 點${icN(ix.change_pct)==null?'':`（${icS(ix.change_pct)}%）`}</span>`}</div>
      <div class="o-stat">上漲股合計貢獻<b class="${pt(sm.up_points)?'up':''}">${pt(sm.up_points)||'—'}</b>${icN(sm.up_n)==null?'':`<span>${nz(sm.up_n)} 檔</span>`}</div>
      <div class="o-stat">下跌股合計貢獻<b class="${pt(sm.down_points)?'down':''}">${pt(sm.down_points)||'—'}</b>${icN(sm.down_n)==null?'':`<span>${nz(sm.down_n)} 檔</span>`}</div>
      <div class="o-stat">前 ${v4oE((d.top_weight||[]).length)} 大權值股<b class="${pt(sm.top_points_sum)?v3Cls(sm.top_points_sum):''}">${pt(sm.top_points_sum)||'—'}</b>${icN(sm.top_weight_sum)==null?'':`<span>合計權重 ${v3Fmt(sm.top_weight_sum,2)}%</span>`}</div>
    </div>
    <details class="ic-ck ${st[0]}"${_ic.open?' open':''}>
      <summary><span class="ic-bd">${st[1]} ${st[2]}</span><span class="ic-ckt">${ckt}</span><span class="ic-more-lk">檢核明細</span></summary>
      <div class="ic-ckb">
        ${!ok?'<p><b>這次對帳未通過或資料缺漏過多，點數可能不準，所以不顯示貢獻點數</b>（權重是本站依官方股價與股數估算；漲跌幅依官方收盤與基準價計算）。</p>':''}
        ${(c.problems||[]).length?`<ul>${icLi(c.problems,v4oE)}</ul>`:''}
        ${(c.gaps||[]).length?`<p class="o-lbl">這次缺少的資料</p><ul>${icLi(c.gaps,v4oE)}</ul>`:''}
        <p>${v4oE(d.method||'')}</p>
        <p class="o-lbl">檢核規則</p><ul>${icLi(c.rules,v4oE)}<li>這次的容許差距：通過 ±${v3Fmt(c.tolerance,2)} 點、偏大 ±${v3Fmt(c.tolerance_warn,2)} 點</li></ul>
        <p class="o-lbl">計算時間</p><p>${v4oE(icHM(d.computed_at))}${d.refreshing?'（背景更新中）':''}；無成交以開盤競價基準計 ${v4oE(c.notrade??'—')} 檔、除權息 ${v4oE(c.events??'—')} 檔</p>
        <p class="o-lbl">資料來源（臺灣證券交易所）</p><ul>${src}</ul>
        ${exl?`<p class="o-lbl">資料缺漏而排除的成分股（${v4oE(c.excluded)} 檔）</p><ul>${exl}</ul>`:''}
        ${nml?`<p class="o-lbl">不屬於加權指數成分股（${v4oE(c.nonmember)} 檔）</p><ul>${nml}</ul>`:''}
        ${wnl?`<p class="o-lbl">標示注意或特別處理的個股</p><ul>${wnl}</ul>`:''}
      </div>
    </details>
    <div class="ic-tabs-row"><div class="o-tabs" id="ic-tabs" role="tablist" aria-label="檢視方式" onkeydown="icTabKey(event)">${icTabsAvail().map(([k,t])=>`<button type="button" class="tab${_ic.tab===k?' on':''}" data-t="${k}" role="tab" aria-controls="ic-list" aria-selected="${_ic.tab===k}" tabindex="${_ic.tab===k?0:-1}" onclick="icTab('${k}')">${t}</button>`).join('')}</div>
      <input class="ic-q" id="ic-q" type="search" placeholder="搜尋代號或名稱" aria-label="搜尋代號或名稱" value="${v4oE(_ic.q)}" oninput="icSearch(this.value)"${_ic.tab==='all'?'':' hidden'}></div>
    <div id="ic-list" role="tabpanel" aria-label="權值股清單"></div>`;
  const dt=el.querySelector('details.ic-ck');if(dt)dt.addEventListener('toggle',()=>{_ic.open=dt.open;});
  icDrawList();
  if(qFocus){const q=document.getElementById('ic-q');if(q){q.focus();try{q.setSelectionRange(qPos,qPos);}catch(e){}}}
  else if(fTab){const b=el.querySelector(`#ic-tabs .tab[data-t="${fTab}"]`)||el.querySelector('#ic-tabs .tab.on');if(b)b.focus();}
  else if(fSum){const sm2=el.querySelector('details.ic-ck>summary');if(sm2)sm2.focus();}
}
