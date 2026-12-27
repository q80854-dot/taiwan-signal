// ===== 12/27 總覽最上面：一句話、自選摘要、三格（漲跌／外資／成交）、誰在帶盤；加權 K 線模式 =====
const ovIso=d=>{const s=String(d||'');return /^\d{8}/.test(s)?s.slice(0,4)+'-'+s.slice(4,6)+'-'+s.slice(6,8):/^\d{4}-\d{2}-\d{2}/.test(s)?s.slice(0,10):'';};
const ovMd=d=>{const s=ovIso(d);return s?s.slice(5,7)+'/'+s.slice(8,10):'';};
const ovBrd=o=>!!o&&o.covered>0&&((o.advancers||0)+(o.decliners||0)+(o.unchanged||0))>0;   /* 沒有任何一檔算得出漲跌＝沒資料，不寫成 0 漲 0 跌 */

/* 市場脈動：12/27 由四大塊縮成三格。四個來源各自到、各自畫，一個慢的不擋住其他格（12/26 S15）；重新整理時等齊了才換，避免閃回「載入中」。
   較早一輪晚到的結果（序號對不上）不蓋掉較新的畫面 */
let _v9pSeq=0;
var _v9p={r:[null,null,null,null],pend:new Set([0,1,2,3])};
async function v9Pulse(){
  const el=document.getElementById('v9p-b');if(!el)return;
  const my=++_v9pSeq,first=!el.querySelector('.v9p-grid'),R=[null,null,null,null],pend=new Set([0,1,2,3]);
  const draw=()=>{if(my!==_v9pSeq||!el.isConnected)return;_v9p={r:R,pend};v9PulseDraw(el,R,pend);v4oSum();};
  await Promise.all([['/api/market',60e3],['/api/market/breadth',120e3],['/api/market/turnover',600e3],['/api/market/inst-flow',600e3]]
    .map(([u,t],i)=>x6Get(u,t).catch(()=>null).then(v=>{R[i]=v;pend.delete(i);if(first&&pend.size)draw();})));
  draw();
}
function ovForeign(mk){const f=(mk&&mk.foreign)||{},a=v5Num((f.amounts||{}).foreign)??v5Num(f.net_buy_twd);return a==null?null:{v:a/1e8,d:ovIso(f.date)};}
function ovTurn(to){const D=((to&&to.days)||[]),l=D[D.length-1],v=l?v5Num(l.value):null;if(v==null)return null;
  const p=D.slice(-6,-1),a=p.length===5&&p.every(x=>x&&v5Num(x.value)!=null)?p.reduce((s,x)=>s+v5Num(x.value),0)/5:null;   /* 前 5 日要 5 天都有值才算平均 */
  return {v:v/1e8,a:a?a/1e8:null,r:a?(v/a-1)*100:null,d:ovIso(l.d)};}
function v9PulseDraw(el,[mk,br,to,inf],pend){
  const cell=(to2,n,d,big,cls,mid,sub,aria)=>`<button type="button" class="v9p-c" onclick="moGo('${to2}')" aria-label="${v5E(n+(d?' '+d:'')+'，'+aria+'。到市場總覽看細節')}"><span class="v9p-l">${n}${d?`<small>${v5E(d)}</small>`:''}</span><b class="${cls}">${big}</b>${mid}<span class="v9p-s">${sub}</span></button>`;
  const LD=(id,n)=>cell(id,n,'','…','','<i class="v9p-x"></i>','載入中…','載入中');
  const NA=(id,n)=>cell(id,n,'','—','','<i class="v9p-x"></i>','暫時讀不到','資料暫時讀不到');
  /* 漲跌：上市、上櫃都有、而且同一天才合計；否則只算上市並寫明 */
  let c1;if(pend.has(1))c1=LD('mo-brd','漲跌');else{
    const tw=!!ovBrd(br&&br.tse),ot=!!ovBrd(br&&br.otc),both=!!br&&br.advancers!=null&&!br.dates_mismatch&&tw&&ot,o=both?br:tw?br.tse:null,t=o?(o.advancers||0)+(o.unchanged||0)+(o.decliners||0):0;
    c1=!t?NA('mo-brd','漲跌'):cell('mo-brd',both?'漲跌':'漲跌（上市）',ovMd(both?br.date:o.quote_date),v5FP(o.advancers/t*100,0)+'<em>上漲</em>','',
      `<span class="o-bar" aria-hidden="true"><i style="flex:${o.advancers};background:var(--o-cu)"></i><i style="flex:${o.unchanged||0};background:var(--s3)"></i><i style="flex:${o.decliners};background:var(--o-cd)"></i></span>`,
      `<span class="up">漲 ${v5F(o.advancers,0)}</span> <span class="down">跌 ${v5F(o.decliners,0)}</span><span class="v9p-w">平 ${v5F(o.unchanged,0)} · 漲停 ${v5F(o.limit_up,0)}／跌停 ${v5F(o.limit_down,0)} · ${both?'上市＋上櫃':'只算上市'}</span>`,
      `上漲 ${o.advancers} 檔、下跌 ${o.decliners} 檔，${both?'上市加上櫃':'只算上市'}`);}
  /* 外資：金額是最新一日（億元）；小柱是近 5 日買賣超（張），兩個單位分開標 */
  const f=ovForeign(mk),I=((inf&&inf.days)||[]).slice(0,5),D=I.map(x=>v5Num(x.foreign)).reverse(),nD=D.filter(v=>v!=null).length,iD=I[0]?ovIso(I[0].date):'',mx=Math.max(1,...D.map(v=>Math.abs(v||0)));
  const bars=D.length>1?`<span class="v9p-bars" aria-hidden="true">${D.map(v=>`<i class="${v==null?'':v>=0?'p':'n'}" style="--h:${v==null?0:Math.max(6,Math.abs(v)/mx*100).toFixed(0)}%"></i>`).join('')}</span>`:'<i class="v9p-x"></i>';
  const c2=pend.has(0)?LD('mo-inst','外資'):!f?NA('mo-inst','外資'):cell('mo-inst','外資',ovMd(f.d),v5S(f.v,0)+'<em>億</em>',v5C(f.v),bars,pend.has(3)?'近 5 日載入中…':D.length>1?`近 ${D.length} 日張數${nD<D.length?`，缺 ${D.length-nD} 日`:''}${iD&&f.d&&iD!==f.d?`，到 ${ovMd(iD)}`:''}<span class="v9p-w">金額為上市外資及陸資</span>`:'近 5 日暫缺',`${f.v>=0?'買超':'賣超'} ${v5F(Math.abs(f.v),0)} 億元`);
  const t=ovTurn(to);
  const c3=pend.has(2)?LD('mo-brd','成交'):!t?NA('mo-brd','成交'):cell('mo-brd','成交',ovMd(t.d),v5F(t.v,0)+'<em>億</em>','',
    t.a?`<span class="v9p-t" aria-hidden="true"><i style="width:${Math.min(100,t.v/Math.max(t.v,t.a)*100).toFixed(0)}%"></i><u style="left:${Math.min(100,t.a/Math.max(t.v,t.a)*100).toFixed(0)}%"></u></span>`:'<i class="v9p-x"></i>',
    t.r==null?'5 日均資料不足':`比 5 日均 ${v5SP(t.r,0)}<span class="v9p-w">5 日均 ${v5F(t.a,0)} 億 · 上市</span>`,`上市 ${v5F(t.v,0)} 億元`+(t.r==null?'':`，比前 5 日平均${t.r>=0?'多':'少'} ${v5FP(Math.abs(t.r),0)}`));
  el.innerHTML=`<div class="v9p-grid">${c1}${c2}${c3}</div>`;
  const mt=document.getElementById('v9p-mt');if(mt&&!pend.has(0))mt.textContent=x6SrcNote(mk);
}
/* 2026-12-04 財經觀察員 #16：來源照實寫——官方抓不到改用 FinMind 轉載時標出來（12/27：總覽不再放情緒分數，VIX 說明隨之移除） */
function x6SrcNote(mk){const fm=mk&&mk.foreign&&mk.foreign.source==='finmind';
  return '資料來源：證交所、櫃買中心'+(fm?'（三大法人金額本次經 FinMind 轉載官方數字）':'')+'。外資與成交只含上市；每格標註資料日期';}

/* 一句話：只把拿到的數字排在一起，不寫原因、不寫預測。日期和加權指數不同的項目各自標日期；上市、上櫃分開寫，不合計。 */
function v4oSumParts(){
  const [mk,br,to]=_v9p.r,X=_v4o.ixv||{},P=[];
  if(v5Num(X.px)!=null)P.push([X.live?'live':X.d,`加權 <b>${v5F(X.px)}</b>${v5Num(X.ch)!=null?` <span class="${v5C(X.ch)}">${v3Arr(X.ch)}${v5FP(Math.abs(X.ch),2)}</span>`:''}`]);
  [['上市','tse'],['上櫃','otc']].forEach(([n,k])=>{const o=br&&br[k];if(ovBrd(o))P.push([ovIso(o.quote_date),`${n} <span class="up">${v5F(o.advancers,0)} 漲</span> <span class="down">${v5F(o.decliners,0)} 跌</span>`]);});
  const f=ovForeign(mk),t=ovTurn(to);
  if(f)P.push([f.d,`外資<span class="${v5C(f.v)}">${f.v>=0?'買超':'賣超'} ${v5F(Math.abs(f.v),0)} 億</span>`]);
  if(t)P.push([t.d,`上市成交 ${v5F(t.v,0)} 億`]);
  return P;
}
function v4oSum(){
  const el=document.getElementById('v4o-sum');if(!el)return;
  const own=document.documentElement.classList.contains('is-owner'),open=_mktOpenNow()&&window._mktClosed!==true,P=v4oSumParts(),X=_v4o.ixv||{};
  const base=(P.find(p=>p[0]&&p[0]!=='live')||[])[0]||'',live=P.length&&P[0][0]==='live',td=x7Today();
  let h;
  if(!P.length)h=`<p>${_v9p.pend.size?'收盤資料讀取中':'收盤資料暫時讀不到，稍後會自動再讀'}</p>`;
  else{const lead=live?`盤中 ${v5E(X.at||'')}`:base?ovMd(base)+' 收盤':'最近收盤',ref=live?td:base;
    h=`<p><strong>${lead}</strong>${P.map(([d,x])=>`<span>${x}${d&&d!=='live'&&d!==ref?` <small>${ovMd(d)}</small>`:''}</span>`).join('')}${!own&&open&&base&&base<td?'<span>今天的資料收盤後更新</span>':''}</p>${!own&&open?iaNoteHTML(1):''}`;}
  el.innerHTML=h+v4oSumWl();
}
function v4oSumWl(){
  const st=_v4o.wlSt,L=_v4o.wlFull||[];
  const row=(tx,act)=>`<button type="button" class="ov-wl" onclick="${act}">${tx}<i aria-hidden="true">›</i></button>`;
  if(st==='login')return row('登入後看你的自選股','memberBtn()');
  if(st==='err')return row('自選股暫時讀不到，點這裡再試一次','v4oWatch()');
  if(st!=='ok')return '<div class="ov-wl mut">自選股讀取中</div>';
  if(!L.length)return row('還沒有自選股，加入自選股',"go('watchlist')");
  /* 只算同一個資料日、有漲跌的檔數；盤中蓋上去的報價不混進來（用原本的收盤資料） */
  const V=L.map(s=>({n:s.name||s.code,c:v5Num(s.lq_base?s.lq_base.change_pct:s.change_pct),d:ovIso(s.quote_date)})),ok=V.filter(v=>v.c!=null),cnt={};
  ok.forEach(v=>{cnt[v.d]=(cnt[v.d]||0)+1;});const D=Object.keys(cnt).sort((a,b)=>cnt[b]-cnt[a]||(a<b?1:-1))[0]||'',S=ok.filter(v=>v.d===D);
  if(!S.length)return row(`自選 ${L.length} 檔，漲跌資料暫缺`,"go('watchlist')");
  const u=S.filter(v=>v.c>0).length,dn=S.filter(v=>v.c<0).length,fl=S.length-u-dn,rest=L.length-S.length,top=S.reduce((a,b)=>Math.abs(b.c)>Math.abs(a.c)?b:a);
  const base=((_v4o.ixv||{}).d)||'';
  return row(`<span>自選 ${L.length} 檔${D&&D!==base?` <small>${ovMd(D)}</small>`:''}：<span class="up">${u} 漲</span> <span class="down">${dn} 跌</span>${fl?` ${fl} 平`:''}${rest?`，${rest} 檔沒有當日漲跌`:''}</span><span>變動最大 ${v5E(top.n)} <span class="${v5C(top.c)}">${v5SP(top.c,2)}</span></span>`,"go('watchlist')");
}

/* 今天誰在帶盤：權值股貢獻點數，拉抬、拖累各 3 檔。對帳沒過就不顯示點數（同完整版規則） */
/* 12/27 沒資料的那一塊縮成一行並寫原因，另一塊多列幾筆補上；兩塊都沒有時整張卡變成一列，不留空洞（不可寫成 0） */
const _mv={ic:'',sec:''};
function mvNil(k,el,msg){const was=_mv[k];_mv[k]=msg||'';el.classList.toggle('ov-nil',!!msg);if(msg)el.innerHTML=`<div class="o-lbl">${msg}</div>`;
  const c=document.getElementById('v4o-mv-card');if(c)c.classList.toggle('ov-slim',!!(_mv.ic&&_mv.sec));
  if(!!was!==!!msg)setTimeout(()=>{if(k==='ic'){if(_mv.a)v4oSectors(..._mv.a);}else if(_ic.d)v4oMovers();},0);}
function v4oMovers(){
  const el=document.getElementById('v4o-ic'),mt=document.getElementById('v4o-ic-mt');if(!el)return;const d=_ic.d;
  if(!d){if(_ic.err)mvNil('ic',el,v5E(_ic.err)+(_ic.retry&&_ic.retry<12?'；稍後自動重試':''));else el.innerHTML='<div class="o-lbl">載入中…</div>';return;}
  if(mt)mt.textContent=`${icMD(d.date)} 收盤 · 對加權指數的貢獻點數`;
  if(!icPtsOk(d)){mvNil('ic',el,'個股加總與官方指數漲跌對帳未通過，這次不顯示點數');return;}
  const k=_mv.sec?6:3,ok=L=>(L||[]).filter(r=>icN(r.points)!=null).slice(0,k),g=ok(d.gainers),l=ok(d.losers),mx=Math.max(1e-9,...[...g,...l].map(r=>Math.abs(icN(r.points)||0)));
  if(!(g.length+l.length)){mvNil('ic',el,'這個交易日沒有可列的個股');return;}
  mvNil('ic',el,'');
  el.innerHTML=[...g,...l].map(r=>ovRow(r.name,icN(r.points),mx,icS(r.points,1)+' 點',`goToInstrument('${jsA(v5E(r.code))}')`,`${r.name} 貢獻 ${icS(r.points,1)} 點`)).join('');
}
/* 分向條一列：左跌右漲，整列可按 */
function ovRow(n,v,mx,tx,act,aria,key){const w=(Math.abs(v||0)/mx*100).toFixed(0)+'%';
  return `<button type="button" class="ov-r"${key?` data-s="${v5E(key)}"`:''} onclick="${act}" aria-label="${v5E(aria)}"><span>${v5E(n)}</span><span class="l"><i style="width:${v<0?w:0};background:var(--o-cd)"></i></span><span><i style="width:${v>0?w:0};background:var(--o-cu)"></i></span><b class="${v5C(v)}">${v5E(tx)}</b></button>`;}

/* ---------- 加權指數：K 線模式 ----------
   只開放 1 月、3 月（更長在手機每根不到 2px）。缺月留一段灰底，不把前後兩根接在一起。成交金額只有近兩個月，所以只在 1 月畫量。 */
var _v3Md='line';
function v3Seg(){document.querySelectorAll('#v3-rng button').forEach(b=>b.setAttribute('aria-pressed',+b.dataset.m===_v3Rng));document.querySelectorAll('#v3-md button').forEach(b=>b.setAttribute('aria-pressed',b.dataset.k===_v3Md));}
function v3SetMode(k){_v3Md=k==='k'?'k':'line';if(_v3Md==='k'&&_v3Rng>3)_v3Rng=3;v3Seg();v3DrawChart();}
/* 讀值列：滑動、點圖或按左右鍵時顯示那一天的開高低收與漲跌；沒在看時給提示 */
function v3Read(p,prev){const el=document.getElementById('v3c-rd');if(!el)return;
  if(!p){el.textContent='在圖上滑動，看每一天的數字';return;}
  const dg=window.innerWidth<640?0:2,c=prev&&prev.c?(p.c/prev.c-1)*100:null,q=(n,v)=>v==null?'':`<span>${n} ${v3Fmt(v,dg)}</span>`;
  el.innerHTML=`<b>${v5E(String(p.d).slice(2).replace(/-/g,'/'))}</b>${q('開',p.o)}${q('高',p.h)}${q('低',p.l)}${q('收',p.c)}${c==null?'':`<span class="${v5C(c)}">${v5SP(c,2)}</span>`}`;}
function v3DrawK(box,pts,miss,src){
  const S=[];let pm='';
  pts.forEach(p=>{const m=p.d.slice(0,7);if(m!==pm)miss.filter(x=>x<m&&(!pm||x>pm)).forEach(x=>S.push({g:x}));pm=m;S.push({p});});
  const GW=6,B=S.filter(s=>s.p&&s.p.o!=null&&s.p.h!=null&&s.p.l!=null);if(B.length<2)return false;
  const W=1000,H=300,P=12,U=S.reduce((a,s)=>a+(s.g?GW:1),0),st=W/U,vol=_v3Rng===1&&S.some(s=>s.p&&s.p.v),PH=vol?212:H-2*P;
  const lo=Math.min(...B.map(s=>s.p.l)),hi=Math.max(...B.map(s=>s.p.h)),rg=(hi-lo)||1,y=v=>P+PH*(1-(v-lo)/rg),vm=Math.max(1,...S.map(s=>(s.p&&s.p.v)||0));
  let u=0,g='',gl='';const X=[];
  S.forEach(s=>{if(s.g){g+=`<rect x="${(u*st).toFixed(1)}" y="0" width="${(GW*st).toFixed(1)}" height="${H}" fill="var(--grid-line)" opacity=".35"/>`;gl+=`<span style="left:${((u+GW/2)/U*100).toFixed(2)}%;top:6px;bottom:auto">${+s.g.slice(5,7)}月缺資料</span>`;u+=GW;return;}
    const p=s.p,cx=(u+.5)*st;X.push([cx/W,p]);u++;if(p.o==null||p.h==null||p.l==null)return;
    const c=p.c>=p.o?'u':'d',t=y(Math.max(p.o,p.c)),b=y(Math.min(p.o,p.c)),bw=st*.64;
    g+=`<path class="${c}" d="M${cx.toFixed(1)} ${y(p.h).toFixed(1)}V${y(p.l).toFixed(1)}"/><rect class="${c}" x="${(cx-bw/2).toFixed(1)}" y="${t.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.5,b-t).toFixed(1)}"/>`;
    if(vol&&p.v)g+=`<rect class="${c}" opacity=".35" x="${(cx-bw/2).toFixed(1)}" y="${(H-p.v/vm*56).toFixed(1)}" width="${bw.toFixed(1)}" height="${(p.v/vm*56).toFixed(1)}"/>`;});
  const n=box.clientWidth<520?4:7,ax=[];for(let k=0;k<n;k++){const i=Math.round((k+.5)*X.length/n);const q=X[Math.min(X.length-1,i)];if(q&&q[0]>.03&&q[0]<.97)ax.push(`<span style="left:${(q[0]*100).toFixed(2)}%">${+q[1].d.slice(5,7)}/${+q[1].d.slice(8,10)}</span>`);}
  const L=X[X.length-1][1],tk=[0,1,2,3].map(k=>[P+PH*k/3,hi-rg*k/3]),ly=y(L.c)/H*100;
  box.innerHTML=`<div class="v3-plot v3-k" tabindex="0" role="img" aria-label="加權指數日 K 線，${v5E(pts[0].d)} 到 ${v5E(L.d)}，最後收盤 ${v3Fmt(L.c)}。按左右鍵逐日看"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${tk.map(t=>`<path class="gl" d="M0 ${t[0].toFixed(1)}H${W}"/>`).join('')}${g}<path class="last" d="M0 ${y(L.c).toFixed(1)}H${W}"/></svg><div class="v3-cross"></div><div class="v3-axis">${ax.join('')}</div>${gl?`<div class="v3-axis" style="top:0;bottom:auto">${gl}</div>`:''}</div>
    <div class="v3-yax">${tk.filter(t=>Math.abs(t[0]/H*100-ly)>7).map(t=>`<span style="top:${(t[0]/H*100).toFixed(2)}%">${v3Fmt(t[1],0)}</span>`).join('')}<span class="v3-lp" style="top:${ly.toFixed(2)}%">${v3Fmt(L.c,0)}</span></div>`;
  if(src)src.textContent+=vol?(S.some(s=>s.p&&!s.p.v)?'；下方淡色柱是成交金額（部分日期沒有）':'；下方淡色柱是成交金額'):'；成交金額只有近兩個月，切到 1 月才畫';
  const plot=box.querySelector('.v3-plot'),cr=plot.querySelector('.v3-cross'),all=(_v3Hist&&_v3Hist.series)||pts;let cur=null;
  const at=i=>{cur=Math.max(0,Math.min(X.length-1,i));cr.style.display='block';cr.style.left=(X[cur][0]*100).toFixed(2)+'%';const p=X[cur][1],j=all.indexOf(p);v3Read(p,j>0?all[j-1]:null);};
  const mv=e=>{const r=plot.getBoundingClientRect(),f=((e.touches?e.touches[0].clientX:e.clientX)-r.left)/r.width;let b=0;X.forEach((q,i)=>{if(Math.abs(q[0]-f)<Math.abs(X[b][0]-f))b=i;});at(b);};
  const off=()=>{cur=null;cr.style.display='none';v3Read(null);};
  plot.onmousemove=mv;plot.ontouchstart=mv;plot.ontouchmove=mv;plot.onmouseleave=off;plot.onblur=off;
  plot.onkeydown=e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();at((cur==null?X.length:cur)+(e.key==='ArrowLeft'?-1:1));}else if(e.key==='Escape')off();};
  return true;
}
