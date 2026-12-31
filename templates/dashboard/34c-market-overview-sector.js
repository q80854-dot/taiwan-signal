/*lazy:start mkt*/
// ===== 12/27 市場總覽：指數小卡換主圖、段落導覽、類股三個分頁 =====
/* ---------- 指數小卡：點了換下方主圖 ----------
   只有拿得到走勢的才做成按鈕；拿不到的照實寫「走勢準備中／暫缺」，不做點了沒反應的按鈕。
   會員目前只有加權一種可看，所以小卡不是按鈕。 */
const M6_IX={sox:['indices','費城半導體'],sp500:['indices','S&P 500'],n225:['indices','日經 225'],usdtwd:['fx','美元／台幣',3],vix:['futures','美國 VIX']};
const m6IxSp=x=>((x&&x.spark)||[]).map(v5Num).filter(v=>v!=null);
function m6IxRow(w,k){const m=M6_IX[k];return m?((((w||{})[m[0]])||[]).find(x=>x&&x.key===k)||null):null;}
/* 12/28：加權、櫃買在總覽與頂列行情就有，這裡只留站主的國際指數，放在「國際」那一段；點一下在下方看近一個月走勢 */
function m6Strip(rows,w){
  const ro=roOnly(w),live=k=>k==='TW'||(!ro&&m6IxSp(m6IxRow(w,k)).length>1);
  if(_x6.ix&&!live(_x6.ix))_x6.ix='';   /* 選中的指數這次沒有走勢：收起來 */
  return `<div class="x6-ix${ro?' two':' wx'}" id="m6-ixs" role="group" aria-label="主要指數">${rows.map(r=>{const k=r[7],a=r.slice(0,7);
    if(ro||!live(k))return x6Mini(...a).replace('<i data-sp></i>',k==='TW'?'':k==='OTC'?'走勢準備中':'走勢暫缺');
    return `<button type="button" data-k="${k}" aria-pressed="${k===_x6.ix}" onclick="m6Ix('${k}')">${x6MiniIn(...a).replace('<i data-sp></i>','')}</button>`;}).join('')}</div>`;}
function m6Ix(k){_x6.ix=_x6.ix===k?'':k;const x=document.getElementById('m6-xcard');
  if(x)x.outerHTML=m6XCard((_x6.m||{}).w);
  document.querySelectorAll('#m6-ixs button[data-k]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.k===_x6.ix)));}
/* 國際指數主圖：來源只給最近約 22 個收盤值、沒有逐日日期，所以不給期間鈕、也不標日期軸 */
function m6XCard(w){const k=_x6.ix,m=M6_IX[k],x=m&&!roOnly(w)?m6IxRow(w,k):null,S=m6IxSp(x);
  if(!x||S.length<2)return '<section id="m6-xcard" hidden></section>';
  const dg=m[2]||2,hi=Math.max(...S),lo=Math.min(...S),rg=hi-lo||1,y=v=>(8+(1-(v-lo)/rg)*224).toFixed(1),X=i=>(i*760/(S.length-1)).toFixed(1),chg=S[0]?(S[S.length-1]/S[0]-1)*100:null,col=`var(--o-${chg>=0?'cu':'cd'})`;
  const p=S.map((v,i)=>(i?'L':'M')+X(i)+','+y(v)).join(' ');
  return v5Card('o-c12',m[1],`近一個月，延遲${x.asof?'　資料日 '+v5E(x6Md(x.asof)):''}`,`<div class="ov-px"><b>${v5F(x.price,dg)}</b><span class="${v5C(x.chg)}">${x.chg>0?'▲ ':x.chg<0?'▼ ':''}${x.chg==null?'—':v5FP(Math.abs(x.chg),2)}</span></div>
    <div class="m6-xp"><svg viewBox="0 0 760 240" preserveAspectRatio="none" role="img" aria-label="${v5E(m[1])}近一個月走勢，最高 ${v5F(hi,dg)}，最低 ${v5F(lo,dg)}"><path d="M0 8H760M0 120H760M0 232H760" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${p}V240H0Z" fill="${col}" opacity=".08"/><path d="${p}" fill="none" stroke="${col}" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg><span style="top:8px">${v5F(hi,dg)}</span><span style="bottom:8px">${v5F(lo,dg)}</span></div>
    <div class="o-inset m6-x3"><div class="o-stat">近一個月<b class="${v5C(chg)}">${chg==null?'—':v5SP(chg,2)}</b></div><div class="o-stat">期間最高<b>${v5F(hi,dg)}</b></div><div class="o-stat">期間最低<b>${v5F(lo,dg)}</b></div></div>
    <div class="o-lbl" style="margin-top:8px">圖上是最近 ${S.length} 個交易日的收盤值；來源沒有附每一天的日期，所以不提供期間切換與逐日讀值。</div>`,'',' id="m6-xcard"');}

/* ---------- 手機收合 ---------- */
/* 手機與 iPad：整段先收成一行「標題＋重點」，點開才看內容；開過的記住 */
const m6Nar=()=>sb9Mobile()||(typeof document!=='undefined'&&((document.documentElement||{}).dataset||{}).layout||'desktop')!=='desktop';
function m6Fold(k,line,card){if(!m6Nar())return card;const o=(_x6.more=_x6.more||{}),h=/<h2>([\s\S]*?)<\/h2>/.exec(card),id=/ id="([\w-]+)"/.exec(card);
  return `<details class="o-card o-c12 m6-fold"${id?id[0]:''}${o[k]?' open':''} ontoggle="_x6.more['${k}']=this.open"><summary><h2>${h?h[1]:''}</h2><span>${line||''}</span></summary>${card.replace(h?h[0]:'','').replace(id?id[0]:'','')}</details>`;}
/* 站主當日 K 線卡：手機先只留圖和一排數字 */
function m6KFull(){_x6.kfull=!_x6.kfull;const c=document.getElementById('m6-kcard');if(c){c.classList.toggle('k8-slim',!_x6.kfull);const b=c.querySelector('.m6-kf');if(b){b.setAttribute('aria-expanded',String(!!_x6.kfull));b.textContent=_x6.kfull?'收合':'展開完整看盤';}
  if(!_x6.kfull)c.scrollIntoView({block:'start'});}}
const m6KBtn=()=>`<button type="button" class="btn m6-kf" aria-expanded="${!!_x6.kfull}" onclick="m6KFull()">${_x6.kfull?'收合':'展開完整看盤'}</button>`;

/* ---------- 段落導覽 ---------- */
const M6_SPY=[['mo-sector','mo-sector'],['m6-kcard','m6-kcard'],['mo-ix','mo-ix'],['mo-rank','mo-rank'],['ic-card','mo-rank'],['mo-inst','mo-inst'],['mo-tx','mo-tx'],['mo-world','mo-world']];
let _m6Io=null,_m6Pick='';
function m6NavOn(id){const nav=document.getElementById('m6-nav');if(!nav)return;nav.querySelectorAll('button').forEach(b=>{const on=b.dataset.to===id;b.classList.toggle('on',on);if(on){b.setAttribute('aria-current','true');
  const l=b.offsetLeft-16,r=b.offsetLeft+b.offsetWidth+16;if(l<nav.scrollLeft)nav.scrollLeft=l;else if(r>nav.scrollLeft+nav.clientWidth)nav.scrollLeft=r-nav.clientWidth;}else b.removeAttribute('aria-current');});}
function m6Nav(id){const e=document.getElementById(id);if(!e)return;if(e.tagName==='DETAILS')e.open=true;window._moTo=null;_m6Pick=id;m6NavOn(id);e.scrollIntoView({block:'start'});}
/* 目前段落：看導覽列下方這一帶是哪一段；同一列有兩張卡時，剛點過的那張優先 */
function m6Spy(){if(_m6Io){_m6Io.disconnect();_m6Io=null;}if(!window.IntersectionObserver)return;const seen={};
  _m6Io=new IntersectionObserver(es=>{es.forEach(e=>{seen[e.target.id]=e.isIntersecting;});
    if(_m6Pick&&seen[_m6Pick])return m6NavOn(_m6Pick);const c=M6_SPY.find(x=>seen[x[0]]);if(c){_m6Pick='';m6NavOn(c[1]);}},{root:document.getElementById('content'),rootMargin:'-72px 0px -55% 0px'});
  M6_SPY.forEach(([id])=>{const e=document.getElementById(id);if(e)_m6Io.observe(e);});}
/* 權值股貢獻的卡片自己會更新，重畫整頁時整張搬過來，不重建 */
function m6IcPark(){const c=document.getElementById('ic-card'),h=document.getElementById('m6-ic-home');if(c&&h&&c.parentNode!==h){c.classList.replace('o-c6','o-c12');h.appendChild(c);}}
function m6IcSeat(){const c=document.getElementById('ic-card'),s=document.getElementById('m6-ic-seat');if(c&&s){c.classList.replace('o-c12','o-c6');s.replaceWith(c);}}
function m6After(){const kc=document.getElementById('m6-kcard');if(kc)kc.classList.toggle('k8-slim',!_x6.kfull&&!!kc.querySelector('.m6-kf'));m6IcSeat();m6SecPaint();const f=document.getElementById('mo-flow');if(f)rmMount(f,1);m6Brd();m6Spy();moToRun();}

/* ---------- 類股：當天漲跌、多日漲跌、成交、法人四種看法（圖在 34f；熱力圖在總覽，這裡不重複） ---------- */
/* 12/29 三大法人：上市（證交所）與上櫃（櫃買中心）各自列，不相加 */
function m6InstP(){const inf=_x6.inf||{},o=_x6.iMk==='OTC',D=(o?inf.otc:inf)||{},dd=x6Asc(D.days).slice(-5).reverse(),hd=D.headline||{},fa=inf.foreign_amount||{},am=fa.amounts||{},s=(n,v,t)=>`<div class="o-stat">${n}<b class="${v5C(v)}">${t||v5S(v)}</b></div>`,td=v=>`<td class="${v5C(v)}">${v5S(v)}</td>`;
  const T=`<div><table class="r-t mp-t sm"><thead><tr><th>日期</th><th>外資及陸資</th><th>投信</th><th>自營商</th><th>合計</th></tr></thead><tbody>${dd.map(r=>`<tr><td class="o-mono">${v5E(x6Md(r.date))}${r.partial||r.relay?` <span style="font-size:11px;color:var(--t3)">${r.partial?'未齊':r.total==null?'待官方':'FinMind'}</span>`:''}</td>${td(r.foreign)}${td(r.trust)}${td(r.dealer)}<td class="${v5C(r.total)}" style="font-weight:500">${v5S(r.total)}</td></tr>`).join('')}</tbody></table></div>`,
    S=`<div class="o-inset" style="display:grid;grid-template-columns:repeat(${o?2:3},minmax(0,1fr));gap:10px;margin-top:14px">${s('外資 5 日',(hd.foreign||{}).sum5)}${s('投信 5 日',(hd.trust||{}).sum5)}${o?'':s(`外資${fa.date?' '+v5E(x6Md(fa.date)):''} 金額`,am.foreign,am.foreign!=null?v5S(am.foreign/1e8,1)+' 億':'—')}</div>`;   /* 手機與 iPad 整段先收成一行（m6Fold）；桌機全部攤開 */
  return {mt:`${o?'上櫃':'上市'}　近 ${dd.length} 個交易日　張（全部證券加總，含 ETF）`,b:dd.length?(m6Nar()?S+T:T+S):v5Empty(o&&D.failed?'上櫃法人資料暫時無法讀取':'暫無法人資料','')};}
function m6InstC(inf){_x6.inf=inf;const p=m6InstP(),k=_x6.iMk==='OTC'?'OTC':'TSE';return v5Card('o-c6','三大法人買賣超',`<span id="mo-inst-mt">${p.mt}</span>`,`<div id="mo-inst-b">${p.b}</div>`,`<div class="ov-seg" id="mo-inst-tab" role="group" aria-label="市場">${[['TSE','上市'],['OTC','上櫃']].map(([v,n])=>`<button type="button" data-k="${v}" aria-pressed="${v===k}" onclick="m6InstMk('${v}')">${n}</button>`).join('')}</div>`,' id="mo-inst"');}
function m6InstMk(k){_x6.iMk=k;const p=m6InstP();setEl('mo-inst-mt',p.mt);const b=document.getElementById('mo-inst-b');if(b)b.innerHTML=p.b;document.querySelectorAll('#mo-inst-tab button').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.k===k)));}
const M6_STAB=[['pct','當天'],['5','5 日'],['20','20 日'],['60','60 日'],['amt','成交'],['inst','法人']],m6IfsUrl=()=>{const q=_x6.iq;return `/api/market/inst-flow-sectors?days=${q.d}${q.mk==='OTC'?'&market=OTC':''}`;};
/* 類股法人：市場、天數、法人別。換市場或天數才重新讀取，換法人別只重畫 */
const M6_IFT=[['w',[['foreign','外資'],['trust','投信'],['dealer','自營商'],['total','合計']],'法人別'],['mk',[['TSE','上市'],['OTC','上櫃']],'市場'],['d',[[1,'1 日'],[5,'5 日'],[20,'20 日']],'期間']];
const m6IfsBar=()=>`<div class="ifs-b">${M6_IFT.map(([k,o,n])=>`<div class="ov-seg" role="group" aria-label="${n}">${o.map(([v,t])=>`<button type="button" data-k="${k}|${v}" aria-pressed="${_x6.iq[k]===v}" onclick="m6IfsSet('${k}','${v}')">${t}</button>`).join('')}</div>`).join('')}</div>`;
function m6IfsSet(k,v){const q=_x6.iq||(_x6.iq={mk:'TSE',d:5,w:'foreign'});v=k==='d'?+v:v;if(q[k]===v)return;q[k]=v;if(k!=='w')_x6.ifs=undefined;m6SecPaint();const b=document.querySelector(`#m6-sec-b [data-k="${k}|${v}"]`);if(b)b.focus({preventScroll:true});}
function m6SecCard(){return `<section class="o-card o-c12" id="mo-sector" aria-label="類股強弱"><div class="o-ch"><div><h2>類股強弱</h2><span class="o-mt" id="m6-sec-mt"></span></div><div class="ov-seg" id="m6-sec-tab" role="group" aria-label="類股看法">${M6_STAB.map(([k,n])=>`<button type="button" data-k="${k}" aria-pressed="${k===(_x6.sect||'pct')}" onclick="m6SecTab('${k}')">${n}</button>`).join('')}</div></div><div class="o-cb" id="m6-sec-b"></div></section>`;}
function m6SecTab(k){_x6.sect=k;document.querySelectorAll('#m6-sec-tab button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.k===k)));m6SecPaint();}
function m6SecPick(n){_x6.secSel=_x6.secSel===n?'':n;m6SecPaint();const e=document.getElementById('m6-secd');if(e&&_x6.secSel)e.scrollIntoView({block:'nearest'});
  const b=[...document.querySelectorAll('#m6-sec-b [data-s]')].find(x=>x.dataset.s===n);if(b)b.focus({preventScroll:true});}
function m6SecPaint(){const el=document.getElementById('m6-sec-b'),mt=document.getElementById('m6-sec-mt');if(!el||!_x6.m)return;
  const {hist}=_x6.m,t=_x6.sect||'pct';
  if(t==='inst'){_x6.iq=_x6.iq||{mk:'TSE',d:5,w:'foreign'};const f=_x6.ifs,wait=f===undefined;if(wait)m6IfsLoad();if(mt)mt.innerHTML=wait?'':e6IfsMeta(f||{market:_x6.iq.mk},hist);
    el.innerHTML=m6IfsBar()+(wait?'<div class="skel-wrap" role="status" aria-label="讀取中"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>':`<div class="m6-ifs">${e6IfsHtml(f,_x6.iq.w,8)}</div>${f&&(f.dates||[]).length?'':'<button type="button" class="btn" style="margin-top:10px;min-height:44px" onclick="_x6.ifs=undefined;m6SecPaint()">重新讀取</button>'}`);return;}
  if(+t){mpSpan(el,mt,t);return;}
  const X=mpSecs();
  if(mt)mt.textContent=X.date?`${mpDay(X.date,X.live,X.time)}，${X.scope}。${X.items.length?X.basis:'漲跌尚未取得'}`:'';
  const rd=(_x6.m.rk||{}).dates_mismatch&&!X.items.length;
  el.innerHTML=rd?v5Empty('上市與上櫃行情時間不同，暫不合併計算',v5E(x6RkLbl(_x6.m.rk,'ALL'))):mpSecHtml(X,t);}
async function m6IfsLoad(){const u=m6IfsUrl(),f=await x6Get(u,600e3);if(!f||!(f.dates||[]).length)_x6.t[u]=0;if(u!==m6IfsUrl())return;_x6.ifs=f||null;if(_x6.sect==='inst')m6SecPaint();}   /* 等待期間換了市場或天數：這份作廢 */
/* 點開的那一類：家數、領漲、領跌、看全部股票 */
function m6SecInfo(xs){const n=_x6.secSel;if(!n)return '';const s=xs.sectors.find(x=>x.sector===n),h=xs.heat.find(x=>x.sector===n);if(!s)return '';
  const st=(l,o)=>o&&o.code?`<button type="button" class="m6-ld" onclick="goToInstrument('${jsA(v5E(o.code))}')"><small>${l}</small><span>${v5E(o.name)} <em>${v5E(o.code)}</em></span><b class="${v5C(o.chg)}">${x6Pct(o.chg)}</b>${o.src?`<small>${v5E(o.src)} 備援</small>`:''}</button>`:'';
  const fl=Math.max(0,(s.n_change??s.n??0)-(s.up||0)-(s.down||0));
  return `<div class="m6-secd" id="m6-secd" role="region" aria-label="${v5E(secS(n))}"><div class="m6-sdh"><b>${v5E(secS(n))}</b><span class="${v5C(s.avg_change_pct)}">${x6Pct(s.avg_change_pct)}</span><small>${s.n!=null?v5F(s.n,0)+' 檔　':''}成交比重 ${v5FP(s.share,1)}</small></div>
    ${s.up==null?'':`<div><div class="m6-ud"><span class="up">漲 ${v5F(s.up,0)}</span><span class="down">跌 ${v5F(s.down,0)}</span></div><span class="o-bar" aria-hidden="true"><i style="flex:${s.up};background:var(--o-cu)"></i><i style="flex:${fl};background:var(--s3)"></i><i style="flex:${s.down};background:var(--o-cd)"></i></span></div>`}
    ${h?`<div class="m6-lds">${st('領漲',h.leader)}${st('領跌',h.laggard)}</div>`:'<div class="o-lbl">這一類有漲跌幅的股票不到 5 檔（或屬於「其他」），不列領漲、領跌。</div>'}
    ${n==='其他'?'':`<button type="button" class="btn m6-sall" data-s="${v5E(n)}" onclick="m6SecRank(this.dataset.s)">看這一類的全部股票</button>`}</div>`;}
/* 到排行榜的「條件篩選」：排行榜的類股選單只在前 20 名裡找，會漏掉，所以改用全市場篩選 */
function m6SecRank(n){const f=document.querySelector('#k6-fl .k6-ff');if(f)f.remove();Object.assign(_k6f,{q:'',sec:n,size:'',lo:'',hi:'',vol:'',sort:'chg_desc',d:null,err:null});_x6.k='scr';go('rank');k6fRun();}
/*lazy:end*/
