/*lazy:start mkt*/
// ===== 12/28 市場六頁共用：頁首的當天重點、類股強弱圖、成交金額圖、排行前幾名的柱狀圖（樣式在 16e）=====
/* 規則：頁首先給一句當天重點與資料日期，接著圖，最後表。沒有的數字寫「—」或整段不寫，不補值。
   這一段的函式只讀各頁已經抓好的資料，不另外發請求。 */
/*lazy:end*/
var _pgSay={};
/* 12/30 頁首數據列：at 資料日期（純文字），L 每一格 [名稱, 數值 HTML, 漲跌 class, 補充 HTML]；沒有數值的格子不畫 */
const hdK=(at,L)=>(at?`<span class="hk-d">${at}</span>`:'')+L.filter(x=>x&&x[1]!=null&&x[1]!=='').map(x=>`<span class="hk"><i>${x[0]} </i><b${x[2]?` class="${x[2]}"`:''}>${x[1]}</b>${x[3]?`<em> ${x[3]}</em>`:''}</span>`).join('');
/* 頁首那一句：h 是組好的 HTML（外部文字要先過 v5E）；空字串＝回到原本的頁面說明 */
function pgSay(id,h){if(h)_pgSay[id]=h;else delete _pgSay[id];if(window._curPage===id)pgSayDraw(id);}
function pgSayDraw(id){const p=document.getElementById('phd'),m=PAGE_META[id];if(!p||!m)return;const h=_pgSay[id];p.classList.toggle('say',!!h);if(h)setHtml('phd-d',h);else setEl('phd-d',m[1]);}

/*lazy:start mkt*/
/* ---------- 類股強弱：每一類畫一條「跌最多的那檔 — 漲最多的那檔」，圓點是這一類的漲跌 ----------
   漲跌與成交金額用證交所類股指數、上市成交（和總覽同一份）；家數與領漲領跌用排行榜資料，兩份同一天才合在一起。
   官方類股指數還沒有時，改用成分股平均，並在副標寫明。 */
function mpSecs(){
  const {rk,dy}=_x6.m||{},S=dy&&dy.sectors&&(dy.sectors.items||[]).length?dy.sectors:null,xs=x6Sec(rk),bm=((rk||{}).sectors_by_market||{}).TSE,T=bm&&(bm.sectors||[]).length?bm:null;
  const newer=T&&S&&ovIso(T.date)>ovIso(S.date),off=S&&S.pct_basis&&!newer,src=T||(xs.sectors.length?xs:null),td=T?ovIso(T.date):src&&rk?ovIso(rk.date||(rk.dates||{})[xs.only]):'';
  const live=T?T.phase==='intraday':!!(rk&&rk.phase==='intraday');
  if(!off&&!src)return {items:[],date:S?ovIso(S.date):'',none:!!S};
  const same=src&&(!off||td===ovIso(S.date)&&!live),by={},ht={};if(same){src.sectors.forEach(s=>{by[s.sector]=s;});(src.heat||[]).forEach(h=>{ht[h.sector]=h;});}
  const L=off?S.items.map(x=>({k:x.name,lb:x.label||'',p:v5Num(x.pct),amt:v5Num(x.amt),miss:+x.amt_miss||0})):src.sectors.map(s=>({k:s.sector,p:v5Num(s.avg_change_pct),amt:!newer&&S&&td===ovIso(S.date)?v5Num((S.items.find(x=>x.name===s.sector)||{}).amt):null}));
  const items=L.filter(x=>x.k&&x.k!=='其他').map(x=>{const s=by[x.k]||{},h=ht[x.k]||{},g=o=>o&&o.code&&v5Num(o.chg)!=null?o:null;return {...x,n:/^觀光/.test(x.k)?'觀光餐旅':/^電腦及/.test(x.k)?'電腦週邊':x.lb||secS(x.k),s,h:ht[x.k]||null,up:g(h.leader),dn:g(h.laggard)};}),tot=items.reduce((a,x)=>a+(x.amt||0),0);
  items.forEach(x=>{x.sh=x.amt!=null&&tot?x.amt/tot*100:v5Num(x.s.share);});
  return {items,off,live,date:off?ovIso(S.date):td,scope:off||T?'上市':xs.only?(xs.only==='TSE'?'上市':'上櫃'):'上市＋上櫃',basis:off?({official_index:'漲跌是證交所類股指數',cap_weighted:'漲跌以官方收盤、市值加權估算',avg:'漲跌是成分股平均'}[S.pct_basis]||''):'漲跌是成分股平均',time:live&&T?String(T.live_time||((rk.markets||{}).TSE||{}).live_time||'').slice(0,5):''};
}
const mpDay=(d,live,t)=>`${ovWd(d)}${live?`盤中${t?' '+v5E(t):''}`:'收盤'}`;
/* 頁首的一句話：漲跌類數、最強、成交集中在哪 */
function mpSecSay(X){
  const P=X.items.filter(x=>x.p!=null);if(!P.length||!X.date)return '';const u=P.filter(x=>x.p>.004).length,d=P.filter(x=>x.p<-.004).length,top=P.slice().sort((a,b)=>b.p-a.p),A=X.items.filter(x=>x.sh!=null).sort((a,b)=>b.sh-a.sh)[0],a=u>=d?top[0]:top[top.length-1];
  return hdK(mpDay(X.date,X.live,X.time),[[X.scope+'上漲類股',u,'up','/ '+P.length],['下跌類股',d,'down','/ '+P.length],[u>=d?'漲幅最大':'跌幅最大',v5E(a.n),'',`<b class="${v5C(a.p)}">${v5SP(a.p,2)}</b>`],A&&['成交比重最高',v5E(A.n),'',v5FP(A.sh,0)]]);
}
const MP_SN=6;   /* 一欄時先列最強與最弱各幾類 */
function mpSecHtml(X,mode){
  const P=X.items.filter(x=>mode==='amt'?x.sh!=null||x.amt!=null:x.p!=null).sort((a,b)=>mode==='amt'?(b.amt??b.sh)-(a.amt??a.sh):b.p-a.p),no=X.items.length-P.length;
  if(!P.length)return v5Empty(mode==='amt'?'類股成交金額尚未取得':'類股漲跌尚未取得',X.date?v5E(ovWd(X.date))+'的資料還沒有公布。':'稍後重新整理會再讀一次。');
  const two=innerWidth>1100&&!sb9Mobile(),all=two||_x6.secAll||P.length<=MP_SN*2,mxA=Math.max(...P.map(x=>x.amt??x.sh??0)),b=v5Num((_x6.twB||{}).v);
  const M=Math.max(5,...P.flatMap(x=>[x.p,x.up&&x.up.chg,x.dn&&x.dn.chg]).filter(v=>v!=null).map(Math.abs)),R=M>5?10:5,at=v=>(50+Math.max(-R,Math.min(R,v))/R*50).toFixed(2)+'%';
  const row=x=>{const lo=Math.min(x.p??0,x.dn?+x.dn.chg:x.p??0),hi=Math.max(x.p??0,x.up?+x.up.chg:x.p??0),s=x.s,q=(s.up||0)+(s.down||0),on=_x6.secSel===x.k,am=x.amt!=null?v5F(x.amt,x.amt<10?1:0)+' 億':v5FP(x.sh,1);
    const pic=mode==='amt'?`<span class="mp-p a"><i style="width:${((x.amt??x.sh)/(mxA||1)*100).toFixed(1)}%"></i></span>`:`<span class="mp-p">${b!=null?`<i class="w" style="left:${at(b)}"></i>`:''}<i class="r" style="left:${at(lo)};right:calc(100% - ${at(hi)})"></i><i class="d ${v5C(x.p)}" style="left:${at(x.p)}"></i>${Math.abs(x.p)>R||hi>R||lo<-R?`<em class="ov${Math.max(hi,x.p)>R?'':' l'}" title="超過圖的範圍 ${R}%">${Math.max(hi,x.p)>R?'›':'‹'}</em>`:''}</span>`;
    return `<button type="button" class="mp-r" data-s="${v5E(x.k)}" aria-pressed="${on}" onclick="m6SecPick(this.dataset.s)" aria-label="${v5E(x.n)}，漲跌 ${v5SP(x.p,2)}，成交 ${am}${q?`，漲 ${s.up} 檔、跌 ${s.down} 檔`:''}"><span class="n">${v5E(x.n)}</span>${pic}<b class="${v5C(x.p)}">${v5SP(x.p,2)}</b><span class="m">${am}</span><span class="h">${q?`<i class="up">${s.up}</i><i class="down">${s.down}</i>`:'—'}</span></button>${on?mpSecOpen(X,x):''}`;};
  const hd=`<div class="mp-r hd" aria-hidden="true"><span class="n">類股</span>${mode==='amt'?'<span class="mp-p a">成交金額</span>':`<span class="mp-p"><u>−${R}%</u><u>0</u><u>+${R}%</u></span>`}<span>漲跌</span><span class="m">${P[0].amt!=null?'成交':'成交占比'}</span><span class="h">漲跌家數</span></div>`;
  const col=(L,h)=>`<div>${h?`<p class="mp-cl">${h}</p>`:''}${hd}${L.map(row).join('')}</div>`,h2=Math.ceil(P.length/2);
  return `<div class="mp-sec${mode==='amt'?' amt':''}">${two?col(P.slice(0,h2))+col(P.slice(h2)):all?col(P):mode==='amt'?col(P.slice(0,MP_SN*2)):col(P.slice(0,MP_SN),'最強')+col(P.slice(-MP_SN),'最弱')}</div>
    ${all?'':`<button type="button" class="mp-all" onclick="_x6.secAll=true;m6SecPaint()">全部 ${P.length} 類</button>`}
    <p class="mp-no">${mode==='amt'?'':`橫線兩端是這一類漲最多與跌最多的股票，圓點是這一類的漲跌${b!=null?`，直虛線是加權指數 ${v5SP(b,2)}`:''}。`}點一類看領漲、領跌的股票。${no?`${no} 類沒有${mode==='amt'?'成交':'漲跌'}資料，未列入。`:''}${P.some(x=>x.miss&&x.amt!=null)?`${v5E(P.filter(x=>x.miss&&x.amt!=null).map(x=>`${x.n}缺 ${x.miss} 檔`).join('、'))}的成交金額，合計只含有資料的。`:''}</p>`;
}
/* 多日強弱（12/28）：官方類股指數和 N 個交易日前比；線段從加權指數拉到這一類，長度就是差多少 */
function mpSpan(el,mt,t){
  const o=((_x6.m||{}).rk||{}).official_index,s=((o||{}).spans||{})[t],L=s?(o.items||[]).map(x=>({n:/^觀光/.test(x.label)?'觀光餐旅':/^電腦及/.test(x.label)?'電腦週邊':secS(x.label||x.name),p:v5Num(s.items[x.name]),d:v5Num(x.change_pct)})).filter(x=>x.p!=null).sort((a,b)=>b.p-a.p):[];
  if(!L.length){if(mt)mt.textContent='';el.innerHTML=v5Empty(`還算不出 ${t} 日漲跌`,`要有第 ${t} 個交易日前的官方類股指數。每天晚上會自動往前補抓，存到那一天就會出現。`);return;}
  const b=v5Num(s.taiex),w=L.filter(x=>x.p>b).length,mx=Math.max(Math.abs(b),...L.map(x=>Math.abs(x.p))),R=[5,10,15,20,30,40,50,75,100].find(v=>v>=mx)||Math.ceil(mx/50)*50,at=v=>(50+v/R*50).toFixed(2)+'%';
  if(mt)mt.textContent=`${ovSd(s.from)} 至 ${ovWd(o.date)}收盤，證交所類股指數（不含股息）`;
  const row=x=>`<div class="mp-r sp" role="listitem"><span class="n">${v5E(x.n)}</span><span class="mp-p" aria-hidden="true"><i class="w" style="left:${at(b)}"></i><i class="r" style="left:${at(Math.min(b,x.p))};right:calc(100% - ${at(Math.max(b,x.p))})"></i><i class="d ${v5C(x.p)}" style="left:${at(x.p)}"></i></span><b class="${v5C(x.p)}">${v5SP(x.p,2)}</b><span class="m ${v5C(x.p-b)}">${v5S(x.p-b,2)}</span><span class="h ${v5C(x.d)}">${v5SP(x.d,2)}</span></div>`;
  const hd=`<div class="mp-r hd sp" aria-hidden="true"><span class="n">類股</span><span class="mp-p"><u>−${R}%</u><u>0</u><u>+${R}%</u></span><span>${t} 日漲跌</span><span class="m">比加權</span><span class="h">當天</span></div>`;
  const two=innerWidth>1100&&!sb9Mobile(),h2=Math.ceil(L.length/2),col=A=>`<div role="list">${hd}${A.map(row).join('')}</div>`;
  el.innerHTML=`<p class="mp-sp">加權指數 ${t} 個交易日 <b class="${v5C(b)}">${v5SP(b,2)}</b>，${L.length} 類裡有 <b>${w}</b> 類比加權強。</p><div class="mp-sec">${two?col(L.slice(0,h2))+col(L.slice(h2)):col(L)}</div><p class="mp-no">直虛線是加權指數，圓點是這一類，中間的線就是差距。「比加權」的單位是百分點。</p>`;
}
const mpSecOpen=(X,x)=>m6SecInfo({sectors:[{...x.s,sector:x.k,n:x.s.n??null,avg_change_pct:x.p,share:x.sh}],heat:x.h?[x.h]:[]});

/* ---------- 上市成交金額：近 30 個交易日的柱子，顏色跟當天加權指數漲跌；中間缺整個月的指數就不算那天的漲跌 ---------- */
function mpTurn(days,hist,miss){
  const D=(days||[]).filter(x=>x&&x.d).slice(-30),V=D.map(x=>v5Num(x.value)),ok=V.filter(v=>v!=null);if(ok.length<2)return '';
  const H=(hist||[]),C={};H.forEach((p,i)=>{const q=H[i-1],a=q&&String(q.d).slice(0,7),b=String(p.d).slice(0,7);if(q&&p.c!=null&&q.c&&!(miss||[]).some(m=>m>a&&m<=b))C[String(p.d).slice(0,10)]=p.c-q.c;});
  const L=(days||[]).slice(-21,-1).map(x=>v5Num(x.value)),av=L.length===20&&L.every(v=>v!=null)?L.reduce((a,b)=>a+b,0)/20:null,mx=Math.max(...ok,av||0)*1.04,n=D.length;_x6.tnA=av;_x6.tnD=D.map((x,i)=>[x.d,V[i],C[String(x.d).slice(0,10)]]);
  const cols=D.map((x,i)=>{const c=C[String(x.d).slice(0,10)];return `<i class="${c>0?'u':c<0?'d':''}${i===n-1?' on':''}" style="height:${V[i]==null?0:(V[i]/mx*100).toFixed(1)}%"></i>`;}).join('');
  const tk=[];D.forEach((x,i)=>{const m=ovIso(x.d).slice(5,7);if(i&&m!==ovIso(D[i-1].d).slice(5,7)&&i>2&&i<n-4)tk.push([i,+m+' 月']);});
  return `<div class="mp-tn" role="img" aria-label="上市成交金額近 ${n} 個交易日，最新 ${v5F(V[n-1]==null?null:V[n-1]/1e8,0)} 億元${av?`，20 日平均 ${v5F(av/1e8,0)} 億元`:''}" onpointermove="mpTnAt(event)" onpointerdown="mpTnAt(event)" onpointerleave="mpTnAt()">${av?`<u style="bottom:${(av/mx*100).toFixed(1)}%"></u>`:''}<div class="c">${cols}</div></div>
    <div class="mp-ax" aria-hidden="true"><span style="left:0">${ovSd(D[0].d)}</span>${tk.map(([i,t])=>`<span style="left:${((i+.5)/n*100).toFixed(1)}%">${t}</span>`).join('')}<span style="right:0">${ovSd(D[n-1].d)}</span></div>`;
}
/* 指到哪一天，標題旁就換成那一天的數字；離開回到最新一天 */
function mpTnAt(e){
  const D=_x6.tnD||[],el=document.getElementById('mp-tv');if(!el||!D.length)return;let i=D.length-1;const bx=document.querySelector('.mp-tn .c');
  if(e&&bx){const r=bx.getBoundingClientRect();i=Math.max(0,Math.min(D.length-1,Math.floor((e.clientX-r.left)/r.width*D.length)));}
  if(bx)[...bx.children].forEach((c,j)=>c.classList.toggle('on',j===i));el.innerHTML=mpTnTx(D[i]);
}
const mpTnTx=x=>`${ovWd(x[0])}<b>${x[1]==null?'—':v5F(x[1]/1e8,0)+' 億'}</b>${x[2]==null?'':`加權 <b class="${v5C(x[2])}">${v5S(x[2],2)}</b> 點`}${_x6.tnA?`<span class="av">20 日均 ${v5F(_x6.tnA/1e8,0)} 億</span>`:''}`;

/* 換寬度時重畫會依寬度排版的圖 */
{let t=0,w=window.innerWidth;if(window.addEventListener)window.addEventListener('resize',()=>{if(window.innerWidth===w)return;w=window.innerWidth;clearTimeout(t);t=setTimeout(()=>{const p=window._curPage;if(p==='marketoverview')m6SecPaint();},140);});}
/*lazy:end*/
