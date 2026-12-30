/*lazy:start stk*/
/* 2026-12-28 個股頁「走勢」：價格、事件、成交量、外資、投信、融資、月營收、每股盈餘共用同一條日期軸，一條讀取線同時讀所有列。
   資料 /api/timeline/<代號>（官方盤後；會員是未還原價），一檔只讀一次；站主的補充資料或剛重啟還沒載入的期別，等 /api/finmind/stock 回來後再讀一次。
   只畫有的資料：缺的日子線斷開、讀值「—」，整列沒有就在那一列寫原因，不補值、不猜。
   DOM 只建一次（_v5.tl.el），換分頁、補資料重畫時整塊搬回來；監聽器跟著這塊元素，換股票就一起回收。 */
const ST_R=[['1 日','d1'],['5 日','d5'],['1 月','m1'],['3 月','m3'],['半年','m6'],['今年','ytd'],['1 年','y1']];
const ST_G={v:['成交量','張'],f:['外資','張'],t:['投信','張'],m:['融資餘額','張'],r:['月營收',''],q:['每股盈餘',''],e:['事件','']};
const stF=v=>v.toFixed(1);
/* 價格：千元以上整數不帶小數；百元以上剛好到角就給 1 位，其餘給 2 位（ETF 百元以上一檔是 0.05 元，不能進位成 1 位） */
const stP=v=>{if(v==null)return '—';const t=Math.round(v*100);return v5F(v,v>=1000&&t%100===0?0:v>=100&&t%10===0&&!_v5IsFund()?1:2);};
const stDt=(d,y)=>{const m=/^(\d{4})-(\d{2})-(\d{2})/.exec(d||'');return m?`${y?m[1]+'/':''}${+m[2]}/${+m[3]}`:'—';};
const stWd=d=>'日一二三四五六'[new Date(d+'T00:00:00Z').getUTCDay()];
/* 文字寬度估算（12px）：中文 12、數字與符號約 7 */
const stTw=s=>[...String(s)].reduce((a,c)=>a+(c.charCodeAt(0)>255?12:7),0);
const stSum=a=>a.reduce((p,x)=>p+x,0);

const stGet=async code=>{let d=null,st=0;try{const r=await fetch('/api/timeline/'+encodeURIComponent(code),{cache:'no-store'});st=r.status;d=await r.json();}catch(e){}return {d,st};};
let _stPre=null;function stPre(code){_stPre=rsHave('/api/timeline/'+code)?null:{c:code,p:stGet(code)};}
async function stLoad(code,n=0){
  const T=_v5.tl;if(!T||T.code!==code)return;
  const u='/api/timeline/'+code,pre=_stPre;_stPre=null;let d=n||T.again?null:rsHave(u),st=d?200:0;
  if(!d&&pre&&pre.c===code&&!n&&!T.again){({d,st}=await pre.p);if(st!==200||!d||(d.close||[]).filter(v=>v!=null).length<2)d=null,st=0;}      /* 先抓的那份還不完整（第一次查的股票）就照原本再抓一次 */
  if(!st)({d,st}=await stGet(code));
  if(_v5.tl!==T)return;                                   /* 已換別檔，晚到的不採用 */
  if(st===503&&d&&d.code==='load_pending'&&n<3){T.tm=setTimeout(()=>{if(_v5.tl===T)stLoad(code,n+1);},4000);return;}
  if(st===200&&d&&d.ok&&Array.isArray(d.dates)&&d.dates.length>1){if(!d.stale&&!d.owner_pending&&!(d.partial||[]).length)rsKeep(u,d);T.d=stPrep(d);T.st='ok';}
  else if(!T.d)T.st='err';
  T.w=0;stMount();stFill();
}
/* 換股票時呼叫；補充資料回來後（again）只在後端說還沒齊時再讀一次 */
function stStart(code){const o=_v5.tl;if(o){clearTimeout(o.tm);if(o.ro)o.ro.disconnect();}_v5.tl={code,d:null,st:'load',w:0,at:null,again:0};stLoad(code);}
function stAgain(code){const T=_v5.tl;if(!T||T.code!==code||T.again||!T.d||!(T.d.owner_pending||(T.d.partial||[]).length))return;T.again=1;stLoad(code);}

/* 整理成畫圖用的欄位；事件遇到非交易日，畫在下一個交易日（文字仍寫原本日期） */
function stPrep(d){const D=d.dates,n=D.length,no=()=>Array(n).fill(null),A=k=>Array.isArray(d[k])&&d[k].length===n?d[k].map(v5Num):no();
  const x=Object.assign({},d,{n,T:n-1,o:A('open'),h:A('high'),l:A('low'),c:A('close'),v:A('volume'),f:A('foreign'),t:A('trust'),m:A('margin'),cp:A('change_pct'),ix:A('taiex')});
  const ma=k=>x.c.map((_,i)=>{if(i<k-1)return null;let s=0;for(let j=i-k+1;j<=i;j++){if(x.c[j]==null)return null;s+=x.c[j];}return s/k;});
  x.m20=ma(20);x.m60=ma(60);x.ev={};const br=new Set(d.breaks||[]);
  const put=(dt,e)=>{const i=D.findIndex(z=>z>=dt);if(i<0||dt<D[0])return;(x.ev[i]=x.ev[i]||[]).push(e);};
  (d.events||[]).forEach(e=>{if(e&&e.date){put(e.date,e);if(e.kind==='ex')br.delete(e.date);}});
  br.forEach(b=>put(b,{date:b,kind:'adj',text:'參考價調整',cash:null}));
  x.brk=new Set((d.breaks||[]).concat((d.events||[]).filter(e=>e.kind==='ex').map(e=>e.date)));
  x.RV=(d.revenue||[]).map(r=>({k:r.period,s:r.period+'-01',e:r.period+'-31',v:v5Num(r.value),y:v5Num(r.yoy),pub:r.pub||null,pk:r.pub_kind,st:r.status,lab:`${+r.period.slice(5)} 月`}));
  x.EP=(d.eps||[]).map(r=>({k:r.period,s:r.start,e:r.end,v:v5Num(r.value),y:v5Num(r.ytd),pub:r.pub||null,pk:r.pub_kind,st:r.status,lab:`第 ${String(r.period).slice(-1)} 季`}));
  return x;}
/* 這一期在 i 那天是否已公布：1 已公布、0 未公布、-1 不確定（公布日不明） */
function stPub(p,i,x){const day=x.dates[i];if(p.st==='unpublished'||p.e>day&&p.s>day)return 0;if(p.pub)return p.pub<=day?(p.st==='unknown'?-1:1):0;return i===x.T?(p.st==='published'?1:-1):p.e>=day?0:-1;}
const stLast=(L,i,x)=>{let z=null;L.forEach(p=>{if(stPub(p,i,x)===1)z=p;});return z;};
/* 起點（含基準日）與預設期間：官方日線還很少時，預設挑得到內容的最長期間，不讓整張圖空著 */
function stOff(x,k){const f=((x.returns||{})[k]||{}).from,i=f?x.dates.indexOf(f):-1,w={d1:2,d5:6,m1:21,m3:62,m6:124,ytd:x.n,y1:x.n}[k];return i>=0?i:Math.max(0,x.n-w);}
function stDef(x,m){const ks=m?['m6','m3','m1']:['y1','m6','m3','m1'],ok=k=>{const o=stOff(x,k),a=x.c.slice(o);return a.filter(v=>v!=null).length>=a.length*.5;};
  return (_v5.tlk&&_v5.tlk[m?1:0])||ks.find(ok)||(x.c.some(v=>v!=null)?'m1':'m3');}

/* 上方各期間漲跌：點了切換圖的期間。跨過除權息的未還原報酬要標明 */
function stRet(x,k,m){const R=x.returns||{};return ST_R.slice(m?2:0).map(([n,q])=>{const r=R[q]||{},p=v5Num(r.pct),t=v5Num(r.taiex),z=q!=='d1'&&q!=='d5',nx=p!=null&&r.ex!==false&&q!=='d1';
  return `<button type="button" ${z?`data-k="${q}" aria-pressed="${q===k}"`:'disabled'}><span>${n}${nx?'<u>未還原</u>':''}</span><b class="${v5C(p)}">${v5SP(p,2)}</b>${m?'':`<small>大盤 ${v5SP(t,2)}</small>`}</button>`;}).join('');}

/* 把這塊放進目前的分頁；寬度或資料變了才重畫 */
function stMount(){const T=_v5.tl,h=document.getElementById('st-tl');if(!T||!h)return;
  if(!T.el){T.el=document.createElement('div');T.el.className='st-in';if(window.ResizeObserver){T.ro=new ResizeObserver(()=>{if(T.st==='ok')stMount();});T.ro.observe(T.el);}}   /* 寬度變了、或從別頁回來時補畫 */
  if(T.el.parentNode!==h)h.replaceChildren(T.el);
  if(T.st==='load'){T.el.innerHTML='<div class="st-wait" role="status"><i class="skel"></i><i class="skel s2"></i><i class="skel"></i><span class="nv-sr">走勢讀取中</span></div>';return;}
  if(T.st==='err'){T.el.innerHTML=failBox('走勢暫時無法讀取','官方盤後資料這次沒有回應，不代表沒有資料。K 線、籌碼與財報仍可照常看。','stRetry()');return;}
  const w=T.el.clientWidth;if(!w||w===T.w)return;T.w=w;stDraw(T,w);}
function stRetry(){if(_v5.d)stStart(_v5.d.code);stMount();}

function stDraw(T,W){
  const x=T.d,M=W<680,k=stDef(x,M),off=stOff(x,k),n=x.n-off,own=x.adj!=='none',fund=_v5IsFund(),nm=(((_v5.d||{}).info)||{}).name||x.name||'';
  const GL=M?0:W<900?160:164,GR=M?50:70,PW=W-GL-GR,wide=n>200?5:n>100?4:n>40?2:1,step=PW/(n+(M?1:wide)),X=i=>GL+step*(i-off+.5),mx=i=>GL+step*(i-off);
  const bw=Math.max(M?1.2:1.5,Math.min(9,Math.round(step*.64*2)/2)),idx=Array.from({length:n},(_,j)=>off+j),hasP=idx.some(i=>x.c[i]!=null);
  /* 列：[代號, 高] */
  const L=(M?[['o',W<330?72:50],['p',hasP?184:72],['x',24],['e',46],['v',48],['f',52],['t',50],['m',44],['r',68],['q',66]]:[['p',hasP?Math.round(Math.max(216,Math.min(300,innerHeight-690))):96],['e',34],['v',46],['f',50],['t',46],['m',38],['r',58],['q',58]]).filter(a=>!(fund&&a[0]==='q')&&(hasP||a[0]!=='o'));   /* 沒有價格就不列開高低收 */
  const Y={};let H=0;L.forEach(([a,h])=>{Y[a]=[H,h];H+=h;});
  const XY=M?Y.x[0]:H,P0=Y.p[0],PH=Y.p[1],RE=Y.r[0],TP=M?23:7,ax=GL+PW+(M?6:10);
  const S=[],txt=(px,py,s,c='',a='')=>`<text x="${stF(px)}" y="${stF(py)}"${c?` class="${c}"`:''}${a}>${s}</text>`;
  const ln=(v,fy)=>{let p='',u=0;idx.forEach(i=>{if(v[i]==null){u=0;return;}p+=(u?'L':'M')+stF(X(i))+' '+stF(fy(v[i]));u=1;});return p;};
  /* 月份與日期刻度 */
  const ms=idx.filter(i=>i>off&&x.dates[i].slice(0,7)!==x.dates[i-1].slice(0,7));
  /* ── 價格 ── */
  const hv=idx.map(i=>x.h[i]??x.c[i]).filter(v=>v!=null),lv=idx.map(i=>x.l[i]??x.c[i]).filter(v=>v!=null);
  let hi=hasP?Math.max(...hv):1,lo=hasP?Math.min(...lv):0;const hi0=hi,lo0=lo;if(hi-lo<hi*.01){const g=hi*.01;hi+=g;lo-=g;}
  const PY=v=>P0+26+(hi-v)/(hi-lo)*(PH-46),tk=hasP?v5Ticks(lo,hi,M?4:6):[],tkf=hasP&&tk.length?v5TkF(tk):String;
  S.push(`<path class="st-gd" d="${tk.map(t=>`M${GL} ${stF(PY(t))}H${stF(GL+PW)}`).join('')}${ms.map(i=>`M${stF(mx(i))} ${P0}V${H}`).join('')}"/><path class="st-ld" d="${L.filter(([a])=>!/[opx]/.test(a)).map(([a])=>`M0 ${Y[a][0]+.5}H${M?W:stF(GL+PW)}`).join('')}${M?'':`M0 ${H+.5}H${stF(GL+PW)}`}"/>`);
  const f0=idx.find(i=>x.c[i]!=null);
  if(hasP){
    const base=P0+PH;let seg=[],ar='';idx.concat(-1).forEach(i=>{if(i>=0&&x.c[i]!=null){seg.push(i);return;}if(seg.length>1)ar+=`M${stF(X(seg[0]))} ${base}`+seg.map(j=>`L${stF(X(j))} ${stF(PY(x.c[j]))}`).join('')+`V${base}z`;seg=[];});
    S.push(`<path class="st-ar" d="${ar}"/><path class="st-m60" d="${ln(x.m60,PY)}"/><path class="st-m20" d="${ln(x.m20,PY)}"/>`);
    let u='',d='',z='';idx.forEach(i=>{const c=x.c[i],o=x.o[i],h=x.h[i],l=x.l[i];if(c==null)return;const px=X(i);
      if(o==null||h==null||l==null){z+=`M${stF(px-bw/2)} ${stF(PY(c)-.5)}h${bw}v1h-${bw}z`;return;}
      const q=`M${stF(px-.4)} ${stF(PY(h))}h.8V${stF(PY(l))}h-.8zM${stF(px-bw/2)} ${stF(PY(Math.max(o,c)))}h${bw}v${stF(Math.max(1,Math.abs(PY(o)-PY(c))))}h-${bw}z`;let j=i-1;while(j>=0&&x.c[j]==null)j--;if(kUp(o,c,j<0?null:x.c[j]))u+=q;else d+=q;});
    S.push(`<path class="st-up" d="${u}"/><path class="st-dn" d="${d}"/>${z?`<path class="st-nt" d="${z}"/>`:''}`);
    S.push(tk.map(t=>txt(ax,PY(t)+4,tkf(t),'',` data-t="${stF(PY(t))}"`)).join(''));
    const ih=idx.find(i=>(x.h[i]??x.c[i])===hi0),il=idx.find(i=>(x.l[i]??x.c[i])===lo0),an=i=>(i-off)<n*.1?'start':(x.T-i)<n*.1?'end':'middle';
    [[ih,`最高 ${stP(hi0)}`,PY(hi0)-8],[il,`最低 ${stP(lo0)}`,PY(lo0)+17]].forEach(([i,s,y])=>S.push(txt(X(i),y,s,'k st-hx',` data-x="${stF(X(i))}" text-anchor="${an(i)}"`)));
    if(f0>off&&X(f0)-GL>132)S.push(txt((GL+X(f0))/2,P0+PH/2,`官方收盤價自 ${stDt(x.dates[f0],1)} 起`,'st-no',' text-anchor="middle"'));
  }else S.push(txt(GL+(M?0:4),P0+PH/2+4,'這段期間沒有官方收盤價可畫','st-no'));
  /* ── 事件 ── 標籤放得下才寫，放不下的滑到或按到才在左邊（手機在列名旁）顯示 */
  {const ey=Y.e[0]+(M?33:18),I=Object.keys(x.ev).map(Number).filter(i=>i>=off).sort((a,b)=>a-b);let end=GL-4;
    S.push(`<path class="st-ld" d="M${GL} ${ey+.5}H${stF(GL+PW)}"/>`);
    I.forEach((i,j)=>{const E=x.ev[i],ex=E.find(e=>e.kind==='ex'),aj=E.find(e=>e.kind==='adj'),px=X(i),lab=stEvN(ex||aj||E[0]),w=stTw(lab),nx=Math.min(j+1<I.length?X(I[j+1])-8:1e9,X(x.T)-5),r=px+10+w<=nx,l=!r&&px-10-w>=end+4;
      S.push(`<g class="st-ev"><title>${v5E(E.map(e=>`${stDt(e.date,1)} ${e.kind==='announce'?e.text:stEvN(e)}`).join('\n'))}</title>`+(ex||aj?`<path class="${ex?'st-ex':'st-aj'}" d="M${stF(px)} ${ey-5}l5 5l-5 5l-5-5z"/>`:`<circle class="st-an" cx="${stF(px)}" cy="${ey}" r="3.5"/>`)+(r||l?txt(r?px+10:px-10,ey+4,v5E(lab),'k st-ha',r?'':' text-anchor="end"'):'')+'</g>');end=r?px+10+w:px+6;});
    if(!I.length)S.push(txt(GL+4,ey+4,'站內沒有這段期間的除權息或股利公告紀錄','st-no st-ha'));}
  /* ── 量與法人 ── */
  const cm=v=>{const a=Math.abs(v);return M&&a>=1e5?v5F(a/1e4,a>=1e6?0:1)+' 萬':v5F(a,0);};
  const why=a=>{const otc=x.market==='OTC';if(a==='v')return '這段期間沒有官方成交量';if(a==='m'){const z=x.margin_last;return z&&v5Num(z.value)!=null?`只有最新一期 ${v5F(z.value,0)} 張（${z.date?stDt(z.date):'官方沒有附日期'}）`:'目前沒有官方融資資料';}return otc?'上櫃股目前只有最新一日的官方資料':'目前沒有官方逐日資料';};
  const bar=(a,v,vol)=>{const [y,h]=Y[a],V=idx.map(i=>v[i]),K=V.filter(q=>q!=null);if(!K.length){S.push(txt(GL+(M?0:4),y+(M?38:h/2+4),why(a),'st-no'));return;}
    const p1=Math.max(0,...K),p0=Math.min(0,...K),g=(h-TP-7)/((p1-p0)||1),z=y+TP+p1*g;let U='',E='';V.forEach((w,j)=>{if(!w)return;const r=`M${stF(X(off+j)-bw/2)} ${stF(z)}h${bw}v${stF(-(w>0?1:-1)*Math.abs(w)*g)}h-${bw}z`;w>0?U+=r:E+=r;});
    S.push(vol?`<path class="st-vo" d="${U}"/>`:`<path class="st-ld" d="M${GL} ${stF(z)}H${stF(GL+PW)}"/><path class="st-up" d="${U}"/><path class="st-dn" d="${E}"/>`);
    if(vol)S.push(txt(ax,y+(M?30:17),cm(p1)));else{if(p1)S.push(txt(ax,y+(M?26:16),'+'+cm(p1)));if(p0)S.push(txt(ax,y+h-6,'−'+cm(p0)));}
    const s0=idx.find(i=>v[i]!=null),t=K.length===1?why(a):`${stDt(x.dates[s0])} 起有資料`,wd=X(s0)-GL-8;if(s0>off&&stTw(t)<wd)S.push(txt(GL+(M?0:4),y+(M?h-10:h/2+4),t,'st-no'));};
  bar('v',x.v,1);bar('f',x.f);bar('t',x.t);
  {const [y,h]=Y.m,K=idx.filter(i=>x.m[i]!=null),V=K.map(i=>x.m[i]);
    if(K.length>1){const a=Math.min(...V),b=Math.max(...V),t=M?24:9,fy=v=>y+t+(b===a?.5:(b-v)/(b-a))*(h-t-9);S.push(`<path class="st-li" d="${ln(x.m,fy)}"/>`);if(b>a)S.push(txt(ax,y+t+(M?-1:4),cm(b)),txt(ax,y+h-5,cm(a)));if(K[0]>off&&X(K[0])-GL>90)S.push(txt(GL+(M?0:4),y+(M?h-8:h/2+4),`${stDt(x.dates[K[0]])} 起有資料`,'st-no'));}
    else{if(K.length)S.push(`<circle class="st-pt1" cx="${stF(X(K[0]))}" cy="${y+h/2+(M?8:0)}" r="3"/>`);S.push(txt(GL+(M?0:4),y+(M?h-8:h/2+4),K.length&&!x.margin_last?`只有 ${stDt(x.dates[K[0]])} 一天的官方資料`:why('m'),'st-no'));}}
  /* ── 月營收、每股盈餘 ── 畫在所屬的月份與季度；讀到還沒公布的日子就換成虛線框，不露數字 */
  const PQ=[],seg=(a,P,val,hv)=>{const [y,h]=Y[a],V=P.map(hv).filter(v=>v!=null),mxv=Math.max(0,...V),mnv=Math.min(0,...V),bt=y+h-6,tp=y+(M?TP+5:6)+13,sc=(bt-tp)/((mxv-mnv)||1),fz=bt+mnv*sc;   /* 柱長和數字成正比、從 0 起算，虧損往下畫；沒有數字就不畫柱 */
      if(mnv<0)S.push(`<path class="gr" d="M${GL} ${stF(fz)}h${stF(PW)}"/>`);P.forEach(p=>{let i0=idx.find(i=>x.dates[i]>=p.s),i1=-1;if(i0==null||x.dates[i0].slice(0,10)>p.e)return;for(let i=x.T;i>=i0;i--)if(x.dates[i]<=p.e){i1=i;break;}if(i1<0)return;
      const x0=mx(i0)+1,w=mx(i1+1)-mx(i0)-2;if(w<4)return;const v=hv(p),bh=Math.abs(v||0)*sc,by=v<0?fz:fz-bh,ls=val(p),lab=ls.find(s=>stTw(s)+6<=w)||'',tip=`${p.lab}${a==='r'?'營收':''}：${p.pub?(p.pk==='announced'?'公布日 ':'法定公布期限 ')+stDt(p.pub,1)+(p.pk==='announced'?'':'，公司可能提早公布'):'公布日期不確定'}`;
      PQ.push(p);S.push(`<g class="st-pq" data-q="${PQ.length-1}"><title>${v5E(tip)}</title><rect class="un no" x="${stF(x0+.5)}" y="${bt-18.5}" width="${stF(w-1)}" height="18" rx="2"/>${w>42?txt(x0+w/2,bt-5,'未公布','no',' text-anchor="middle"'):''}${v==null?'':`<rect class="bk" x="${stF(x0)}" y="${stF(by)}" width="${stF(w)}" height="${stF(bh)}"/>`}${lab?txt(x0+w/2,(v==null?bt:Math.min(by,fz))-4,lab,'bt',' text-anchor="middle"'):''}</g>`);});};
  if(fund)S.push(txt(GL+(M?0:4),Y.r[0]+(M?40:Y.r[1]/2+4),'ETF、ETN 沒有月營收與每股盈餘','st-no'));
  else{const none=(a,s)=>S.push(txt(GL+(M?0:4),Y[a][0]+(M?40:Y[a][1]/2+4),s,'st-no')),wt=q=>(x.partial||[]).includes(q)?'官方資料讀取中，稍後會自動補上':'目前沒有官方資料';
    x.RV.length?seg('r',x.RV,p=>p.v!=null?[v5Yi(p.v*1e8),v5F(p.v,p.v>=100?0:p.v>=1?1:2)]:p.y!=null?['年增 '+v5SP(p.y,1),v5SP(p.y,1),v5SP(p.y,0)]:['—'],p=>p.v):none('r',wt('revenue'));
    x.EP.length?seg('q',x.EP,p=>p.v!=null?[`${p.lab}　${v5F(p.v)} 元`,v5F(p.v)+' 元',v5F(p.v)]:p.y!=null?[`${stYtd(p)} ${v5F(p.y)} 元`,`累計 ${v5F(p.y)}`]:['—'],p=>p.v):none('q',wt('eps'));}
  /* 日期刻度 */
  {const ly=XY+(M?16:20),C=ms.length>1?ms.map(i=>[mx(i)+4,+x.dates[i].slice(5,7)===1?x.dates[i].slice(0,4):`${+x.dates[i].slice(5,7)} 月`,+x.dates[i].slice(5,7)===1]):Array.from({length:4},(_,j)=>{const i=off+Math.round((j+.3)*n/4.2);return [X(Math.min(i,x.T))-12,stDt(x.dates[Math.min(i,x.T)])];});let e=-99;
    C.forEach(([a,t,b])=>{if(a<e||a+stTw(t)>GL+PW+6)return;e=a+stTw(t)+10;S.push(txt(a,ly,t,b?'st-mt k':'st-mt',` data-x="${stF(a+stTw(t)/2)}"`));});}
  const row=(a)=>`<div class="st-ln st-l-${a}" style="top:${Y[a][0]+(M?4:0)}px;${M?'':`height:${Y[a][1]}px;width:${GL-18}px`}"><span>${ST_G[a][0]}${ST_G[a][1]?`<u>${ST_G[a][1]}</u>`:''}${/[rq]/.test(a)?`<u data-u="${a}"></u>`:''}</span><b data-k="${a}"></b></div>`;
  const oh=[['開','o'],['高','h'],['低','l'],['收','c'],['20 日線','m20'],['60 日線','m60'],['比大盤','rs']].map(a=>`<div class="${a[1]}"><dt>${a[0]}</dt><dd data-k="${a[1]}"></dd></div>`).join('');
  const src=x.market==='OTC'?'證券櫃檯買賣中心':'臺灣證券交易所';
  T.el.innerHTML=`${W<1180?`<div class="st-rr" role="group" aria-label="各期間漲跌，點選切換圖的期間">${stRet(x,k,M)}</div>`:''}<p class="st-say" id="st-say"></p>
    <div class="st-ch${M?' m':''}" id="st-ch" tabindex="0" role="slider" aria-label="${v5E(nm)}走勢，左右鍵逐日讀" aria-valuemin="0" aria-valuemax="${n-1}" style="height:${M?H:H+30}px"><svg width="${W}" height="${M?H:H+30}" aria-hidden="true">${S.join('')}</svg>
    <i class="st-fog" style="top:${P0}px;height:${RE-P0}px;right:${GR}px"></i>${hasP?`<i class="st-hl" style="left:${GL}px;width:${stF(PW)}px"></i>`:''}<div class="st-rd" style="top:${P0}px;height:${RE-P0}px"><i></i><i></i></div>${hasP?`<b class="st-pt" style="left:${stF(GL+PW+1)}px"></b>`:''}<b class="st-dt" style="top:${XY+(M?1:6)}px"></b>
    ${hasP?`<dl class="st-oh"${M?'':` style="width:${GL-18}px;top:${P0+8}px"`}>${oh}</dl>`:''}${L.filter(([a])=>ST_G[a]&&!(fund&&a==='r')).map(([a])=>row(a)).join('')}${fund?`<div class="st-ln" style="top:${Y.r[0]+(M?4:0)}px;${M?'':`height:${Y.r[1]}px`}"><span>營收、獲利</span></div>`:''}</div>
    <div class="st-ft"><p>${src}、公開資訊觀測站，資料到 ${stDt(x.dates[x.T],1)}。${own?'價格為還原價（含除權息調整）。':'價格為官方原始價，未還原除權息；期間漲跌跨過除權息的標「未還原」。'}<span><i class="st-k ex"></i>除權息日</span><span><i class="st-k an"></i>股利公告</span>${Object.values(x.ev).some(E=>E.some(e=>e.kind==='adj'))?'<span><i class="st-k aj"></i>參考價調整</span>':''}</p>
      <p>${fund?'':'月營收與每股盈餘畫在所屬的月份與季度。「未公布」依法定公布期限判斷，公司可能提早公布。'}供研究參考，不是投資建議。</p></div>`;
  /* ── 讀取線 ── */
  const el=T.el,ch=el.querySelector('#st-ch'),q=s=>ch.querySelector(s),qa=s=>[...ch.querySelectorAll(s)],K={};qa('[data-k]').forEach(e=>K[e.dataset.k]=e);
  const say=el.querySelector('#st-say'),TT=qa('text[data-t]').map(t=>[t,+t.dataset.t]),MT=qa('.st-mt').map(t=>[t,+t.dataset.x]),HX=qa('.st-hx').map(t=>[t,+t.dataset.x]),GQ=qa('.st-pq'),rd=q('.st-rd'),fog=q('.st-fog'),hl=q('.st-hl'),pt=q('.st-pt'),dt=q('.st-dt'),ur=q('[data-u=r]'),uq=q('[data-u=q]');
  const see=(L,f)=>L.forEach(([t,a])=>{const v=f(a)?0:1;if(t._v!==v)t.style.opacity=t._v=v;}),sg=v=>v==null?'—':`<span class="${v5C(v)}">${v5S(v,0)}</span>`;
  const go=i=>{i=Math.max(off,Math.min(x.T,i));T.at=i===x.T?null:x.dates[i];T.i=i;const px=X(i),c=x.c[i],R=stRead(x,i);
    rd.style.transform=`translateX(${stF(px)}px)`;fog.hidden=i===x.T;fog.style.width=stF(Math.max(0,GL+PW-px-step/2-1))+'px';
    if(pt){const on=c!=null;pt.hidden=hl.hidden=!on;if(on){const py=PY(c);hl.style.transform=`translateY(${stF(py)}px)`;pt.style.transform=`translateY(${stF(py-11)}px)`;pt.textContent=stP(c);}see(TT,a=>on&&Math.abs(a-PY(c))<18);}
    see(HX,a=>i<x.T&&Math.abs(a-px)<52);dt.textContent=R.day;const hw=(stTw(R.day)+22)/2,dx=Math.min(GL+PW+(M?GR:10)-hw,Math.max(hw,px));dt.style.transform=`translateX(${stF(dx)}px) translateX(-50%)`;see(MT,a=>Math.abs(a-dx)<hw+22);
    if(K.o){['o','h','l','c','m20','m60'].forEach(a=>K[a].textContent=a[0]==='m'?stP(x[a][i]==null?null:+x[a][i].toFixed(x[a][i]>=1000?0:2)):stP(x[a][i]));K.rs.innerHTML=R.rs==null?'—':`<span class="${v5C(R.rs)}">${v5S(R.rs,2)}</span>`;}
    K.e.textContent=R.ev||'—';K.v.textContent=v5F(x.v[i],0);K.f.innerHTML=sg(x.f[i]);K.t.innerHTML=sg(x.t[i]);K.m.textContent=v5F(x.m[i],0);
    if(K.r){const r=R.r;K.r.innerHTML=!r?'—':(r.v!=null?v5Yi(r.v*1e8):'')+(r.y!=null?`<small>年增 ${v5SP(r.y,1)}</small>`:'')||'—';ur.textContent=r?r.lab:'';}
    if(K.q){const e=R.q;K.q.textContent=!e?'—':e.v!=null?v5F(e.v)+' 元':e.y!=null?v5F(e.y)+' 元':'—';uq.textContent=e?(e.v!=null?e.lab:stYtd(e)):'';}
    GQ.forEach(g=>{const p=PQ[+g.dataset.q],s=stPub(p,i,x),on=p===R.r||p===R.q;g.classList.toggle('nv',s===0);g.classList.toggle('on',on);});
    say.innerHTML=R.say;ch.setAttribute('aria-valuenow',i-off);ch.setAttribute('aria-valuetext',say.textContent);};
  T.go=go;const keep=T.at?x.dates.indexOf(T.at):-1;go(keep>=off?keep:x.T);
  /* 滑鼠：移到哪讀到哪。手指：按住約 0.1 秒或左右滑才開始讀，上下滑照常捲頁（touch-action: pan-y），放開回到最新一天 */
  let on=0,tm=0,sx=0;const at=e=>off+Math.floor((e.clientX-ch.getBoundingClientRect().left-GL)/step),mv=e=>{const i=Math.max(off,Math.min(x.T,at(e)));if(i!==T.i)go(i);},end=()=>{clearTimeout(tm);on=0;if(T.i!==x.T)go(x.T);};
  ch.addEventListener('pointerdown',e=>{if(e.pointerType==='mouse')return;sx=e.clientX;clearTimeout(tm);tm=setTimeout(()=>{on=1;mv(e);},110);});
  ch.addEventListener('pointermove',e=>{if(e.pointerType==='mouse'){if(e.clientX-ch.getBoundingClientRect().left>=GL)mv(e);return;}if(!on&&Math.abs(e.clientX-sx)>6){clearTimeout(tm);on=1;}if(on)mv(e);});
  ch.addEventListener('pointerup',e=>{if(e.pointerType!=='mouse')end();});['pointercancel','pointerleave'].forEach(k=>ch.addEventListener(k,end));
  ch.addEventListener('contextmenu',e=>{if(on)e.preventDefault();});
  ch.addEventListener('keydown',e=>{const s={ArrowLeft:-1,ArrowRight:1,PageUp:-20,PageDown:20}[e.key],i=s?T.i+s:e.key==='Home'?off:e.key==='End'||e.key==='Escape'?x.T:null;if(i==null)return;e.preventDefault();e.stopPropagation();go(i);});
  const hr=document.getElementById('st-rr');if(hr){hr.hidden=W<1180;hr.innerHTML=W<1180?'':stRet(x,k,0);}
}
const stYtd=e=>{const q=String(e.k).slice(-1);return q==='1'?'第 1 季':q==='4'?'全年累計':`前 ${q} 季累計`;};
const stEvN=e=>e.kind==='announce'?'股利公告':e.kind==='adj'?'參考價調整':`${e.text||'除權息'}${v5Num(e.cash)!=null?` ${v5F(e.cash,2).replace(/\.?0+$/,'')} 元`:''}`;
document.addEventListener('click',e=>{const b=e.target&&e.target.closest?e.target.closest('.st-rr [data-k]'):null,T=_v5.tl;if(!b||!T||!T.d)return;const m=T.w<680;_v5.tlk=_v5.tlk||[];_v5.tlk[m?1:0]=b.dataset.k;T.at=null;if(_v5.tab!=='ov')v5Set('tab','ov');T.w=0;stMount();
  const r=document.querySelector(`.st-rr [data-k="${b.dataset.k}"]`);if(r)r.focus({preventScroll:true});});

/* 某一天的讀值與白話一句：只把當天的數字組成句子，不預測、不建議 */
function stRead(x,i){const D=x.dates[i],c=x.c[i],p=i?x.c[i-1]:null,E=x.ev[i]||[],own=x.adj!=='none',cut=!own&&x.brk.has(D),q=x.quote||{},ti=i&&x.ix[i]!=null&&x.ix[i-1]?(x.ix[i]/x.ix[i-1]-1)*100:null;
  const g=x.cp[i]!=null?x.cp[i]:q.date===D&&v5Num(q.change_pct)!=null?v5Num(q.change_pct):c==null||!p||cut?null:(c/p-1)*100,rs=g==null||ti==null?null:Math.round((g-ti)*100)/100;
  const B=v=>`<b>${v}</b>`,out=[];E.forEach(e=>out.push(e.kind==='announce'?`${e.date===D?'':stDt(e.date)+' '}公告股利`:v5E(stEvN(e)).replace(/ ([\d.,]+) 元/,' <b>$1</b> 元')));
  if(c==null)out.push('這天沒有官方收盤價');
  else{out.push(`收 ${B(stP(c))}`);const a=g==null?null:Math.round(g*100)/100;if(a!=null)out.push(a?`${a>0?'漲':'跌'} <b class="${v5C(a)}">${v5FP(Math.abs(a))}</b>`:'平盤');else if(cut)out.push('參考價當天調整，不比漲跌');
    if(rs!=null)out.push(rs?`比大盤${rs>0?'多':'少'} ${B(v5F(Math.abs(rs)))} 個百分點`:'和大盤一樣');}
  const o2=[],w=i>=19?x.v.slice(i-19,i+1):[],av=w.length&&w.every(v=>v!=null)?stSum(w)/20:null;
  if(av)o2.push(`成交量是 20 日均量的 ${B(v5FP(x.v[i]/av*100,0))}`);
  const who=(a,n)=>{const v=x[a][i];if(v==null)return;let k=0,j=i;while(j>=0&&x[a][j]!=null&&Math.sign(x[a][j])===Math.sign(v)){k++;j--;}const more=j<0||x[a][j]==null;
    o2.push(v?`${n}${v>0?'買超':'賣超'} ${B(v5F(Math.abs(v),0))} 張${k>1?`，${more?'至少':''}連 ${B(k)} 天`:''}`:`${n}買賣超為 0`);};who('f','外資');who('t','投信');
  const day=`${D.slice(0,4)!==x.dates[x.T].slice(0,4)?D.slice(0,4)+'/':''}${stDt(D)}（${stWd(D)}）`;
  return {day,rs,ev:E.map(stEvN).filter((s,j,a)=>a.indexOf(s)===j).join('、'),r:stLast(x.RV,i,x),q:stLast(x.EP,i,x),say:`<b>${day}</b>${out.join('，')}。${o2.length?o2.join('，')+'。':''}`};}

/* 走勢無法讀取時，退回用 K 線算的期間報酬；讀得到就不重複列 */
const stRetOld=()=>(_v5.tl||{}).st==='err'?rsRetC():'';
/* 公告分頁：重大訊息與接下來的日期（35j）＋近一年的股利公告與除權息 */
function stEvC(){const T=_v5.tl||{},x=T.d,E=x?(x.events||[]).slice().sort((a,b)=>a.date<b.date?1:-1):[],n=(x&&x.partial||[]).includes('events');
  const b=T.st==='load'?'<div class="o-lbl">讀取中…</div>':!x||n?'<div class="o-lbl">本次無法讀取，不代表沒有公告。'+reBtn+'</div>':E.length?`<ul class="rs-nw st-evl">${E.map(e=>`<li><time datetime="${v5E(e.date)}">${stDt(e.date,1)}</time><span class="o-tag">${e.kind==='ex'?v5E(e.text||'除權息'):'股利公告'}</span><div>${e.kind==='ex'?(v5Num(e.cash)!=null?`現金 ${v5F(e.cash,2)} 元`:v5Num(e.stock)!=null?`股票股利 ${v5F(e.stock,2)} 元`:'')||'官方資料沒有附金額':v5E(e.text)}${e.status==='upcoming'?'<small>預告</small>':''}</div></li>`).join('')}</ul>`:'<div class="o-lbl">站內保存的期間沒有股利公告或除權息紀錄。</div>';
  return v5Card('o-c12','股利公告與除權息','近一年　官方公告',b,'',' data-stc="ev"');}
const v5TabNews=()=>rsEventC()+stEvC();
/* 每股盈餘：每一季一格；官方只有累計時照寫累計，不拆成單季；還沒公布的寫法定期限 */
function stEpsC(){const T=_v5.tl||{},x=T.d,E=(x&&x.EP||[]).slice(-5),yr=p=>`${String(p.k).slice(0,4)} ${p.lab}`;
  const cell=p=>{const n=+String(p.k).slice(-1),v=p.v!=null?p.v:p.y,u=p.v==null&&p.y!=null;return `<div class="o-stat">${yr(p)}<b class="${v!=null&&v<0?'down':''}">${v!=null?v5F(v,2).replace('-','−')+' 元':p.st==='unpublished'?'未公布':'—'}</b><small>${u?(n===1?'單季':n===4?'全年':`前 ${n} 季累計`):v!=null?'單季':p.st==='unpublished'&&p.pub?`法定期限 ${stDt(p.pub,1)}`:'沒有取得官方數字'}</small></div>`;};
  const b=T.st==='load'?'<div class="o-lbl">讀取中…</div>':!x?'<div class="o-lbl">本次無法讀取。'+reBtn+'</div>':(E.length?`<div class="o-inset rs-g4 st-ep">${E.map(cell).join('')}</div>`:'<div class="o-lbl">目前沒有這檔的官方每股盈餘。</div>')
    +(E.some(p=>p.v==null&&p.y!=null)?'<div class="o-lbl">官方開放資料是當年累計，不是單季。</div>':'');
  return v5Card('o-c12','每股盈餘','官方季報',`<div class="rs-col">${b}</div>`,'',' data-stc="ep"');}
/* 走勢資料晚到時，只換掉要用到它的那張卡，不重畫整頁 */
function stFill(){const F={ev:stEvC,ep:stEpsC};document.querySelectorAll('[data-stc]').forEach(e=>{const f=F[e.dataset.stc];if(f)e.outerHTML=f();});}
/*lazy:end*/
