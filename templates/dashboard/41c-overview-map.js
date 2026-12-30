// ===== 12/30 總覽的類股圖與法人表（資料由 41b 讀，一律是盤後官方數字；沒有的寫「—」，不補值） =====
/* ── 類股圖：每一塊是一個類股，裡面每一格是一檔股票。面積＝成交金額，顏色＝漲跌幅（7 階）。
      畫不下的股票併成「其他 N 檔」、畫不下的類股併成「其他 N 類」，總面積不變。點類股名稱看右邊明細，點股票進個股頁 ── */
const HM_G=2,hmF=v=>v.toFixed(1);
var _hm={sel:'',sort:'pct',dir:-1,all:false};
const hmMap=(it,x,y,w,h)=>{const S=it.reduce((a,b)=>a+b.m,0),A=it.map(i=>({...i,a:i.m/S*w*h})),out=[];let r=A.slice();
  while(r.length){const s=Math.min(w,h);let row=[],sum=0,best=1e9;
    while(r.length){const t=[...row,r[0]],q=sum+r[0].a,W=Math.max(...t.map(i=>Math.max(s*s*i.a/(q*q),q*q/(s*s*i.a))));if(row.length&&W>best)break;row=t;sum=q;best=W;r.shift();}
    const d=sum/s;let p=0;row.forEach(i=>{const l=i.a/d;out.push(w>=h?{...i,x,y:y+p,w:d,h:l}:{...i,x:x+p,y,w:l,h:d});p+=l;});if(w>=h){x+=d;w-=d;}else{y+=d;h-=d;}}
  return out;};
/* 由多到少試：前 k 類單獨畫、其餘併成一塊，每一塊都放得下名稱與漲跌幅才用；都不行就挑「最小那塊最大」的切法 */
const hmFit=(sx,W,H)=>{let best=null,bs=-1;const mw=W<700?74:92,mh=W<700?48:52;
  for(let k=sx.length;k>0;k--){const r=sx.slice(k),it=r.length?[...sx.slice(0,k),{n:`其他 ${r.length} 類`,m:r.reduce((a,b)=>a+b.m,0),r}]:sx;
    for(const o of [hmMap(it,0,0,W,H),hmSplit(it,W,H)]){if(!o)continue;if(k>2&&o.every(t=>t.w-HM_G>=mw&&t.h-HM_G>=mh))return o;
      const f=(a,b)=>Math.min(...o.map(t=>Math.min((t.w-HM_G)/a,(t.h-HM_G)/b,1))),q=f(44.5,44.5)*10+f(mw,mh);if(q>bs){bs=q;best=o;}}}
  return best;};
/* 前兩大類放在左邊（窄螢幕在上面）的切法：成交集中在一兩類時，其他類比較不會被擠成細條 */
const hmSplit=(it,W,H)=>{if(it.length<4)return null;const S=it.reduce((a,b)=>a+b.m,0),s=(it[0].m+it[1].m)/S,k=it[0].m/(it[0].m+it[1].m);if(s<.3||s>.8)return null;
  if(W<700){const h=s*H;return [{...it[0],x:0,y:0,w:W*k,h},{...it[1],x:W*k,y:0,w:W*(1-k),h},...hmMap(it.slice(2),0,h,W,H-h)];}
  const w=s*W;return [{...it[0],x:0,y:0,w,h:H*k},{...it[1],x:0,y:H*k,w,h:H*(1-k)},...hmMap(it.slice(2),w,0,W-w,H)];};
const hmLv=p=>p==null?'x':p>=3?'u3':p>=1.5?'u2':p>=.5?'u1':p>-.5?'f':p>-1.5?'d1':p>-3?'d2':'d3';
/* 類股裡放得下幾檔就放幾檔；每一格至少 40×26，其餘併成「其他 N 檔」 */
const hmIn=(t,w,h)=>{const L=(t.top||[]).filter(s=>v5Num(s[3])>0);if(!L.length)return [];const n=v5Num(t.cnt);
  for(let k=L.length;k>0;k--){const a=L.slice(0,k).map(s=>({c:s[0],n:s[1],p:v5Num(s[2]),m:s[3]})),rest=t.m-a.reduce((x,b)=>x+b.m,0),q=n!=null?Math.max(0,n-k):L.length-k;
    const it=rest>t.m*.002&&q>0?[...a,{r:1,n:`其他 ${q} 檔`,m:rest}]:a,o=hmMap(it,0,0,w,h);if(o.every(c=>c.w-HM_G>=40&&c.h-HM_G>=26))return o;}
  return [];};
function hmItems(){const S=_ovd.d&&_ovd.d.sectors;return ((S&&S.items)||[]).map(x=>({...x,n:x.label||x.name,k:x.name,cnt:x.n,m:v5Num(x.amt)??v5Num(x.share),p:v5Num(x.pct)})).filter(x=>x.m>0).sort((a,b)=>b.m-a.m);}
function ovdHeat(){
  const el=document.getElementById('ovk-hm'),mt=document.getElementById('ovk-hm-mt'),sd=document.getElementById('ovk-hs');if(!el||!el.clientWidth)return;
  const S=_ovd.d&&_ovd.d.sectors,it=hmItems(),no=!it.length;el.classList.toggle('none',no);
  if(no){el.innerHTML=ovdNo('sectors','類股資料');if(mt)mt.textContent='';if(sd)sd.innerHTML='';return;}
  const yi=it.every(x=>v5Num(x.amt)!=null),u=v=>yi?`成交 ${v5F(v,0)} 億`:`成交占 ${v5FP(v,1)}`,W=el.clientWidth+HM_G,H=el.clientHeight+HM_G;
  const tap=W<700||document.documentElement.classList.contains('touch-ui'),mine=new Set((_v4o.wlAll||[]).map(String)),T=hmFit(it,W,H);
  const ba={official_index:'類股漲跌是證交所類股指數',cap_weighted:'類股漲跌以官方收盤、市值加權估算',avg:'類股漲跌是成分股平均'}[S.pct_basis]||(it.every(x=>x.p==null)?'類股漲跌尚未取得':'');let my=0;
  const box=(t,g)=>`left:${hmF(t.x)}px;top:${hmF(t.y)}px;width:${hmF(t.w-g)}px;height:${hmF(t.h-g)}px`;
  el.innerHTML=T.map(t=>{const w=t.w-HM_G,h=t.h-HM_G,st=box(t,HM_G),lb=`${v5E(t.n)} ${v5SP(t.p,2)}，${u(t.m)}`;
    if(t.r)return `<button type="button" class="g o r" style="${st}" onclick="hmPick('')" title="${v5E(t.r.map(x=>x.n).join('、'))}"><b>${t.n}</b><i>${u(t.m)}</i></button>`;
    const C=w>=96&&h>=84?hmIn(t,w+HM_G,h-22+HM_G):[],on=_hm.sel===t.k?' on':'';
    if(!C.length)return `<button type="button" class="g o ${hmLv(t.p)}${on}" style="${st}" data-s="${v5E(t.k)}" onclick="hmPick(this.dataset.s)" title="${lb}"><b>${v5E(t.n)}</b><i>${v5SP(t.p,2)}</i></button>`;
    const cells=C.map(c=>{const cw=c.w-HM_G,ch=c.h-HM_G,cs=box({...c,y:c.y+22},HM_G);
      if(c.r)return `<span class="c r" style="${cs}" title="${c.n}，成交 ${v5F(c.m,1)} 億">${cw>58?`<span>${c.n}</span>`:''}</span>`;
      const f=tmFit(c.n,v5SP(c.p,2),cw,ch),me=mine.has(String(c.c));if(me)my++;
      const a=`class="c ${hmLv(c.p)}${me?' me':''}" style="${cs};--f:${f.f}px"`,ti=`title="${v5E(c.n)} ${v5E(c.c)}　${v5SP(c.p,2)}　成交 ${v5F(c.m,1)} 億"`;
      return tap?`<span ${a}><span>${f.h}</span></span>`:`<button type="button" tabindex="-1" ${a} ${ti} onclick="goToInstrument('${jsA(c.c)}')"><span>${f.h}</span></button>`;}).join('');
    const hd=`<b>${v5E(t.n)}</b><i class="${v5C(t.p)}">${v5SP(t.p,2)}</i>`;
    return tap?`<button type="button" class="g${on}" style="${st}" data-s="${v5E(t.k)}" onclick="hmPick(this.dataset.s)" aria-label="${lb}"><span class="h">${hd}</span>${cells}</button>`
      :`<div class="g${on}" style="${st}"><button type="button" class="h" data-s="${v5E(t.k)}" onclick="hmPick(this.dataset.s)" title="${lb}">${hd}</button>${cells}</div>`;}).join('');
  if(mt)mt.textContent=`${ovWd(S.date)}${S.scope||'上市'}。面積是${yi?'成交金額':'成交比重'}，顏色是漲跌幅${ba?'；'+ba:''}${my?'；左上角金色角標為自選股':''}`;
  hmSide(it,yi);
}
/* 點類股：右邊（手機在下面）換成這一類的明細；再點一次或按「全部類股」回到排名 */
function hmPick(n){
  const a=document.activeElement,inMap=a&&a.closest&&a.closest('#ovk-hm');_hm.sel=n&&_hm.sel!==n?n:'';ovdHeat();
  const q=s=>[...document.querySelectorAll('#ovk-hm [data-s]')].find(e=>e.dataset.s===s),f=inMap&&n?q(n):document.querySelector(_hm.sel?'#ovk-hs .bk':'#ovk-hs th button');if(f)f.focus({preventScroll:true});
  const s=document.getElementById('ovk-hs');if(_hm.sel&&s&&s.scrollIntoView&&s.getBoundingClientRect().top>window.innerHeight-160)s.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});
}
function hmSort(k){if(_hm.sort===k)_hm.dir=-_hm.dir;else{_hm.sort=k;_hm.dir=-1;}const it=hmItems();hmSide(it,it.every(x=>v5Num(x.amt)!=null));const b=document.querySelector(`#ovk-hs th button[data-k="${k}"]`);if(b)b.focus({preventScroll:true});}
function hmSide(it,yi){
  const el=document.getElementById('ovk-hs');if(!el)return;const S=_ovd.d.sectors,t=_hm.sel&&it.find(x=>x.k===_hm.sel);
  if(!t){
    const V=x=>_hm.sort==='pct'?x.p:_hm.sort==='m'?x.m:v5Num(x.pct60),L=it.slice().sort((a,b)=>{const p=V(a),q=V(b);return p==null?1:q==null?-1:(p-q)*_hm.dir;});
    const mob=document.documentElement.dataset.layout==='mobile',cut=mob&&!_hm.all&&L.length>10,h60=it.some(x=>v5Num(x.pct60)!=null);
    const th=(k,n)=>`<th aria-sort="${_hm.sort===k?(_hm.dir<0?'descending':'ascending'):'none'}"><button type="button" data-k="${k}" onclick="hmSort('${k}')">${n}</button></th>`;
    const row=x=>`<tr><td><button type="button" data-s="${v5E(x.k)}" onclick="hmPick(this.dataset.s)">${v5E(x.n)}</button></td><td class="${v5C(x.p)}">${v5SP(x.p,2)}</td><td>${yi?v5F(x.m,0):v5FP(x.m,1)}</td>${h60?`<td class="${v5C(x.pct60)}">${v5SP(x.pct60,1)}</td>`:''}</tr>`;
    el.innerHTML=`<div class="sc" tabindex="-1"><table><thead><tr><th>類股</th>${th('pct','漲跌')}${th('m',yi?'成交（億）':'成交比重')}${h60?th('p60','近 60 日'):''}</tr></thead><tbody>${(cut?L.slice(0,8):L).map(row).join('')}</tbody></table></div>${cut?`<button type="button" class="mo" onclick="_hm.all=true;ovdHeat()">全部 ${L.length} 類</button>`:''}`;
    return;}
  const c=(t.closes||[]).map(v5Num),cv=c.filter(v=>v!=null),ds=S.dates||[];let sv='';
  if(cv.length>20&&ds.length===c.length){const mx=Math.max(...cv),mn=Math.min(...cv),y=v=>4+(mx-v)/((mx-mn)||1)*72;let p='',on=0;c.forEach((v,i)=>{if(v==null)return;p+=(on?'L':'M')+hmF(i/(c.length-1)*300)+' '+hmF(y(v));on=1;});
    const f=c.findIndex(v=>v!=null);sv=`<div class="ln"><svg viewBox="0 0 300 80" preserveAspectRatio="none" role="img" aria-label="${v5E(t.n)}類股指數，最高 ${v5F(mx,2)}，最低 ${v5F(mn,2)}"><path d="${p}"/></svg><span class="hi">${v5F(mx,2)}</span><span class="lo">${v5F(mn,2)}</span></div><p class="ax"><span>${ovSd(ds[f])}</span><span>類股指數收盤</span><span>${ovSd(ds[ds.length-1])}</span></p>`;}
  const flat=v5Num(t.flat),nb=flat==null?0:t.cnt-t.up-t.down-flat,tp=(t.top||[]).slice(0,8);
  el.innerHTML=`<button type="button" class="bk" onclick="hmPick('')">全部類股</button><h3>${v5E(t.n)}<b class="${v5C(t.p)}">${v5SP(t.p,2)}</b></h3>
    <dl><div><dt>${yi?'成交':'成交比重'}</dt><dd>${yi?v5F(t.m,0)+' 億':v5FP(t.m,1)}</dd></div>${flat!=null?`<div><dt>漲／平／跌</dt><dd>${t.up}／${flat}／${t.down}${nb>0?`<small>另 ${nb} 檔無漲跌幅</small>`:''}</dd></div>`:''}<div><dt>近 60 日</dt><dd class="${v5C(t.pct60)}">${v5SP(t.pct60,2)}</dd></div></dl>${sv}
    ${tp.length?`<table><thead><tr><th>成交最多</th><th>漲跌</th><th>成交（億）</th></tr></thead><tbody>${tp.map(s=>`<tr><td><button type="button" onclick="goToInstrument('${jsA(s[0])}')">${v5E(s[1])}<small>${v5E(s[0])}</small></button></td><td class="${v5C(s[2])}">${v5SP(s[2],2)}</td><td>${v5F(s[3],1)}</td></tr>`).join('')}</tbody></table>`:''}
    <button type="button" class="mo" data-s="${v5E(t.k)}" onclick="moSec(this.dataset.s)">看${v5E(t.n)}完整資料</button>`;
}

/* ── 三大法人：一張表，金額（億元）與張數可以切換，同一張表裡不混單位。
      當日、近 5 日、近 20 日都是官方每日數字直接相加，缺一天就寫「—」 ── */
var _fl={u:''};
const flSum=(V,n)=>{const e=V.length-1-[...V].reverse().findIndex(v=>v!=null),s=V.slice(e-n+1,e+1);return e<n-1||e>=V.length||s.some(v=>v==null)?null:s.reduce((a,b)=>a+b,0);};
/* 連續天數：從最新一天往回數同方向；碰到缺資料或到了最早一天就寫「以上」 */
const flRun=(V,st)=>{const L=V.map(v5Num);let i=L.length-1;while(i>=0&&L[i]==null)i--;if(i<0||!L[i])return '—';const g=Math.sign(L[i]);let n=0;while(i>=0&&L[i]!=null&&Math.sign(L[i])===g){n++;i--;}
  const w=g>0?'買超':'賣超',more=i<0||L[i]==null;if(more&&st&&Math.sign(st)===g&&Math.abs(st)>=n)return `連 ${Math.abs(st)} 天${w}`;return more&&n>1?`連 ${n} 天以上${w}`:n>1?`連 ${n} 天${w}`:`${w} 1 天`;};
function flBars(V){const nv=V.filter(q=>q!=null);if(nv.length<2)return '';const p1=Math.max(0,...nv),p0=Math.min(0,...nv),q=34/((p1-p0)||1),z=p1*q+1,b=240/V.length;let U='',E='';
  V.forEach((w,i)=>{if(!w)return;const h=(Math.abs(w)*q).toFixed(2),X=hmF(i*b+1);if(w>0)U+=`M${X} ${hmF(z)}h${hmF(b-3)}v-${h}h-${hmF(b-3)}z`;else E+=`M${X} ${hmF(z)}h${hmF(b-3)}v${h}h-${hmF(b-3)}z`;});
  return `<svg viewBox="0 0 240 36" preserveAspectRatio="none" aria-hidden="true"><path class="z" d="M0 ${hmF(z)}H240"/><path class="u" d="${U}"/><path class="d" d="${E}"/></svg>`;}
function flUnit(u){_fl.u=u;ovdFlow();const b=document.querySelector(`#v9p-b .ov-seg [data-u="${u}"]`);if(b)b.focus({preventScroll:true});}
function ovdFlow(){
  const el=document.getElementById('v9p-b');if(!el)return;const d=_ovd.d||{},I=d.inst,x=ovIso((_v4o.ixv||{}).d||d.date||'');
  if(!I&&!d.tx){el.innerHTML=ovdNo('inst','三大法人買賣超');return;}
  const W=[['外資','foreign'],['投信','trust'],['自營商','dealer'],['合計','total']],ld=_ovd.st==='load'||_ovd.st==='pending';let tb='';
  if(I){
    const has=['foreign','trust','dealer'].every(k=>flSum(((I[k]||{}).amt||[]).map(v5Num),5)!=null),any=W.some(([,k])=>v5Num(((I[k]||{}).last||{}).amt)!=null),u=_fl.u||(has?'amt':'lots'),dg=u==='amt'?1:0,ds=(I.dates||[]).slice(-20);
    const rows=W.filter(([,k])=>I[k]).map(([n,k])=>{const o=I[k],V=(o[u]||[]).slice(-20).map(v5Num),l=o.last||{},v=v5Num(l[u]),dt=ovIso(l.date),s5=flSum(V,5),s20=flSum(V,20),c=z=>`<td class="${v5C(z)}">${v5S(z,dg)}</td>`;
      return `<tr${k==='total'?' class="tt"':''}><th scope="row">${n}${dt&&dt!==x?`<small>${ovSd(dt)}</small>`:''}</th><td class="n ${v5C(v)}">${v5S(v,dg)}</td>${c(s5)}${c(s20)}<td class="rn">${V.some(q=>q!=null)?flRun(V,u==='lots'?v5Num(o.streak):0):'—'}</td><td class="br">${flBars(V)}</td></tr>`;}).join('');
    const seg=any?`<div class="ov-seg" role="group" aria-label="單位"><button type="button" data-u="amt" aria-pressed="${u==='amt'}" onclick="flUnit('amt')">金額</button><button type="button" data-u="lots" aria-pressed="${u==='lots'}" onclick="flUnit('lots')">張數</button></div>`:'';
    const miss=ds.length&&W.slice(0,3).some(([,k])=>I[k]&&(I[k][u]||[]).slice(-20).some(q=>v5Num(q)==null));
    tb=`<div class="fl-h"><h2>三大法人</h2><span>${ds.length?ovWd(ds[ds.length-1]):''}上市買賣超，單位${u==='amt'?'億元':'張'}</span>${seg}</div>
      <div class="fl-w"><table class="fl-t"><thead><tr><th></th><th>當日</th><th>近 5 日</th><th>近 20 日</th><th class="rn">連續</th><th class="br">${ds.length>1?`<span>${ovSd(ds[0])}</span><span>每日</span><span>${ovSd(ds[ds.length-1])}</span>`:''}</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${miss?`<p class="fl-n">${u==='amt'?'金額':'張數'}有幾天還沒取得，那幾天的長條留空；加總遇到缺日就不計算。</p>`:''}`;
  }else tb=`<div class="fl-h"><h2>三大法人</h2></div>${ovdNo('inst','三大法人買賣超')}`;
  /* 期貨：單位是口，和上面的表分開 */
  const t=d.tx,tv=t?v5Num(t.last):null;let fx='';
  if(tv==null)fx=`<div class="fl-x"><b>外資臺指期淨未平倉</b><span>${ld||d.partial&&d.partial.includes('tx')?'讀取中':'未取得'}</span></div>`;
  else{const V=(t.foreign||[]).map(v5Num),f=V.findIndex(q=>q!=null),A=f<0?[]:V.slice(f),nv=A.filter(q=>q!=null),dt=ovIso(t.date);let sv='';
    if(nv.length>4){const hi=Math.max(...nv),lo=Math.min(...nv),Y=q=>3+(hi-q)/((hi-lo)||1)*30,n=A.length-1;let p='',on=0;A.forEach((q,i)=>{if(q==null){on=0;return;}p+=(on?'L':'M')+hmF(i/n*240)+' '+hmF(Y(q));on=1;});
      sv=`<span class="ln"><svg viewBox="0 0 240 36" preserveAspectRatio="none" aria-hidden="true"><path d="${p}"/></svg><small>近 ${A.length} 日 ${v5S(lo,0)}～${v5S(hi,0)}${nv.length<A.length?`，缺 ${A.length-nv.length} 日`:''}</small></span>`;}
    else if(!d.old)sv='<span class="ln"><small>歷史每天累積一筆，滿 5 天開始畫線</small></span>';
    fx=`<div class="fl-x"><b>外資臺指期淨未平倉${dt&&dt!==x?`<small>${ovSd(dt)}</small>`:''}</b><span><em class="${v5C(tv)}">${v5S(tv,0)}</em> 口${v5Num(t.change)!=null?`<small>比前一日 ${v5S(t.change,0)}</small>`:''}</span>${sv}</div>`;}
  el.innerHTML=tb+fx+`<button type="button" class="ov-lk fl-m" onclick="moGo('mo-inst')">法人與期貨細項</button>`;
}
