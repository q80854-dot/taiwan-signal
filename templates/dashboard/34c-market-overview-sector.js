// ===== 12/27 市場總覽：指數小卡換主圖、段落導覽、類股三個分頁 =====
/* ---------- 指數小卡：點了換下方主圖 ----------
   只有拿得到走勢的才做成按鈕；拿不到的照實寫「走勢準備中／暫缺」，不做點了沒反應的按鈕。
   會員目前只有加權一種可看，所以小卡不是按鈕。 */
const M6_IX={sox:['indices','費城半導體'],sp500:['indices','S&P 500'],n225:['indices','日經 225'],usdtwd:['fx','美元／台幣',3],vix:['futures','美國 VIX']};
const m6IxSp=x=>((x&&x.spark)||[]).map(v5Num).filter(v=>v!=null);
function m6IxRow(w,k){const m=M6_IX[k];return m?((((w||{})[m[0]])||[]).find(x=>x&&x.key===k)||null):null;}
function m6Strip(rows,w){
  const ro=roOnly(w),live=k=>k==='TW'||(!ro&&m6IxSp(m6IxRow(w,k)).length>1);
  if(_x6.ix&&!live(_x6.ix))_x6.ix='';   /* 選中的指數這次沒有走勢：回到加權 */
  const now=_x6.ix||'TW';
  return `<section class="o-card o-c12 x6-ix${ro?' two':''}" id="mo-ix" aria-label="主要指數">${rows.map(r=>{const k=r[7],a=r.slice(0,7);
    if(ro||!live(k))return x6Mini(...a).replace('<i data-sp></i>',k==='TW'?'':k==='OTC'?'走勢準備中':'走勢暫缺');
    return `<button type="button" data-k="${k}" aria-pressed="${k===now}" onclick="m6Ix('${k}')">${x6MiniIn(...a).replace('<i data-sp></i>','')}</button>`;}).join('')}</section>`;}
function m6Ix(k){_x6.ix=k==='TW'?'':k;const kc=document.getElementById('m6-kcard'),x=document.getElementById('m6-xcard');
  if(kc)kc.hidden=!!_x6.ix;if(x)x.outerHTML=m6XCard((_x6.m||{}).w);
  document.querySelectorAll('#mo-ix button[data-k]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.k===(_x6.ix||'TW'))));}
/* 國際指數主圖：來源只給最近約 22 個收盤值、沒有逐日日期，所以不給期間鈕、也不標日期軸 */
function m6XCard(w){const k=_x6.ix,m=M6_IX[k],x=m&&!roOnly(w)?m6IxRow(w,k):null,S=m6IxSp(x);
  if(!x||S.length<2)return '<section id="m6-xcard" hidden></section>';
  const dg=m[2]||2,hi=Math.max(...S),lo=Math.min(...S),rg=hi-lo||1,y=v=>(8+(1-(v-lo)/rg)*224).toFixed(1),X=i=>(i*760/(S.length-1)).toFixed(1),chg=S[0]?(S[S.length-1]/S[0]-1)*100:null,col=`var(--o-${chg>=0?'cu':'cd'})`;
  const p=S.map((v,i)=>(i?'L':'M')+X(i)+','+y(v)).join(' ');
  return v5Card('o-c8',m[1],`近一個月，延遲${x.asof?' · 資料日 '+v5E(x6Md(x.asof)):''}`,`<div class="ov-px"><b>${v5F(x.price,dg)}</b><span class="${v5C(x.chg)}">${x.chg>0?'▲ ':x.chg<0?'▼ ':''}${x.chg==null?'—':v5FP(Math.abs(x.chg),2)}</span></div>
    <div class="m6-xp"><svg viewBox="0 0 760 240" preserveAspectRatio="none" role="img" aria-label="${v5E(m[1])}近一個月走勢，最高 ${v5F(hi,dg)}，最低 ${v5F(lo,dg)}"><path d="M0 8H760M0 120H760M0 232H760" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${p}V240H0Z" fill="${col}" opacity=".08"/><path d="${p}" fill="none" stroke="${col}" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg><span style="top:8px">${v5F(hi,dg)}</span><span style="bottom:8px">${v5F(lo,dg)}</span></div>
    <div class="o-inset m6-x3"><div class="o-stat">近一個月<b class="${v5C(chg)}">${chg==null?'—':v5SP(chg,2)}</b></div><div class="o-stat">期間最高<b>${v5F(hi,dg)}</b></div><div class="o-stat">期間最低<b>${v5F(lo,dg)}</b></div></div>
    <div class="o-lbl" style="margin-top:8px">圖上是最近 ${S.length} 個交易日的收盤值；來源沒有附每一天的日期，所以不提供期間切換與逐日讀值。</div>`,'',' id="m6-xcard"');}

/* ---------- 手機收合 ---------- */
/* 桌機直接攤開；手機先收起來，開過的記住（盤中重畫不會自己關上） */
function m6More(k,label,html){if(!html)return '';if(!sb9Mobile())return html;const o=(_x6.more=_x6.more||{});
  return `<details class="m6-more"${o[k]?' open':''} ontoggle="_x6.more['${k}']=this.open"><summary>${label}</summary>${html}</details>`;}
/* 站主當日 K 線卡：手機先只留圖和一排數字 */
function m6KFull(){_x6.kfull=!_x6.kfull;const c=document.getElementById('m6-kcard');if(c){c.classList.toggle('k8-slim',!_x6.kfull);const b=c.querySelector('.m6-kf');if(b){b.setAttribute('aria-expanded',String(!!_x6.kfull));b.textContent=_x6.kfull?'收合':'展開完整看盤';}
  if(!_x6.kfull)c.scrollIntoView({block:'start'});}}
const m6KBtn=()=>`<button type="button" class="btn m6-kf" aria-expanded="${!!_x6.kfull}" onclick="m6KFull()">${_x6.kfull?'收合':'展開完整看盤'}</button>`;

/* ---------- 段落導覽 ---------- */
const M6_SPY=[['mo-ix','mo-ix'],['m6-kcard','mo-ix'],['m6-xcard','mo-ix'],['mo-brd','mo-ix'],['mo-sector','mo-sector'],['mo-rank','mo-rank'],['ic-card','mo-rank'],['mo-inst','mo-inst'],['mo-tx','mo-tx'],['mo-world','mo-world']];
let _m6Io=null,_m6Pick='';
function m6NavOn(id){const nav=document.getElementById('m6-nav');if(!nav)return;nav.querySelectorAll('button').forEach(b=>{const on=b.dataset.to===id;b.classList.toggle('on',on);if(on){b.setAttribute('aria-current','true');
  const l=b.offsetLeft-16,r=b.offsetLeft+b.offsetWidth+16;if(l<nav.scrollLeft)nav.scrollLeft=l;else if(r>nav.scrollLeft+nav.clientWidth)nav.scrollLeft=r-nav.clientWidth;}else b.removeAttribute('aria-current');});}
function m6Nav(id){const e=document.getElementById(id);if(!e)return;window._moTo=null;_m6Pick=id;m6NavOn(id);e.scrollIntoView({block:'start'});}
/* 目前段落：看導覽列下方這一帶是哪一段；同一列有兩張卡時，剛點過的那張優先 */
function m6Spy(){if(_m6Io){_m6Io.disconnect();_m6Io=null;}if(!window.IntersectionObserver)return;const seen={};
  _m6Io=new IntersectionObserver(es=>{es.forEach(e=>{seen[e.target.id]=e.isIntersecting;});
    if(_m6Pick&&seen[_m6Pick])return m6NavOn(_m6Pick);const c=M6_SPY.find(x=>seen[x[0]]);if(c){_m6Pick='';m6NavOn(c[1]);}},{root:document.getElementById('content'),rootMargin:'-72px 0px -55% 0px'});
  M6_SPY.forEach(([id])=>{const e=document.getElementById(id);if(e)_m6Io.observe(e);});}
/* 權值股貢獻的卡片自己會更新，重畫整頁時整張搬過來，不重建 */
function m6IcPark(){const c=document.getElementById('ic-card'),h=document.getElementById('m6-ic-home');if(c&&h&&c.parentNode!==h){c.classList.replace('o-c6','o-c12');h.appendChild(c);}}
function m6IcSeat(){const c=document.getElementById('ic-card'),s=document.getElementById('m6-ic-seat');if(c&&s){c.classList.replace('o-c12','o-c6');s.replaceWith(c);}}
function m6After(){const kc=document.getElementById('m6-kcard');if(kc)kc.classList.toggle('k8-slim',!_x6.kfull&&!!kc.querySelector('.m6-kf'));m6IcSeat();m6SecPaint();m6Spy();moToRun();}

/* ---------- 類股：熱力圖、強弱、法人流向 ---------- */
const M6_HOT=2;   /* 類股平均漲跌多半在 ±2% 內，到 ±2% 顏色就到最深 */
const M6_STAB=[['map','熱力圖'],['bar','強弱'],['inst','法人流向']],M6_IFS='/api/market/inst-flow-sectors?days=5';
function m6SecCard(){return `<section class="o-card o-c12" id="mo-sector" aria-label="類股"><div class="o-ch"><div><h2>類股</h2><span class="o-mt" id="m6-sec-mt"></span></div><div class="ov-seg" id="m6-sec-tab" role="group" aria-label="類股看法">${M6_STAB.map(([k,n])=>`<button type="button" data-k="${k}" aria-pressed="${k===(_x6.sect||'map')}" onclick="m6SecTab('${k}')">${n}</button>`).join('')}</div></div><div class="o-cb" id="m6-sec-b"></div></section>`;}
function m6SecTab(k){_x6.sect=k;document.querySelectorAll('#m6-sec-tab button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.k===k)));m6SecPaint();}
function m6SecPick(n){_x6.secSel=_x6.secSel===n?'':n;m6SecPaint();const e=document.getElementById('m6-secd');if(e&&_x6.secSel)e.scrollIntoView({block:'nearest'});
  const b=[...document.querySelectorAll('#m6-sec-b [data-s]')].find(x=>x.dataset.s===n);if(b)b.focus({preventScroll:true});}
function m6SecPaint(){const el=document.getElementById('m6-sec-b'),mt=document.getElementById('m6-sec-mt');if(!el||!_x6.m)return;
  const {rk,hist}=_x6.m,mk=_x6.mk,t=_x6.sect||'map';
  if(t==='inst'){const f=_x6.ifs;if(f===undefined){m6IfsLoad();if(mt)mt.textContent='';el.innerHTML='<div class="skel-wrap" role="status" aria-label="讀取中"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';return;}
    if(mt)mt.innerHTML=e6IfsMeta(f,hist);el.innerHTML=`<div class="m6-ifs">${e6IfsHtml(f)}</div>${f&&(f.dates||[]).length?'':'<button type="button" class="btn" style="margin-top:10px;min-height:44px" onclick="_x6.ifs=undefined;m6SecPaint()">重新讀取</button>'}`;return;}
  /* 類股漲跌與成交比重用排行榜同一份對齊資料（同源、同日同階段；Codex #285 第 3 輪）；兩市場日期不同時只列有資料的那個市場 */
  const _xs=x6Sec(rk),ss=_xs.sectors.slice().sort((a,b)=>(b.share??-1)-(a.share??-1));
  if(mt)mt.innerHTML=`${_xs.only?v5E(_xs.lbl):'上市＋上櫃合計'}${mk!=='ALL'?'（不隨上方市場切換）':''}${!_xs.only&&rk&&rk.date?' · '+v5E(x6RkLbl(rk,'ALL')):''}`;
  if(!ss.length){el.innerHTML=rk&&rk.dates_mismatch?v5Empty('上市與上櫃行情時間不同，暫不合併計算',v5E(x6RkLbl(rk,'ALL'))):v5Empty('暫無資料','');return;}
  el.innerHTML=t==='bar'?m6SecBars(_xs,ss):m6SecMap(_xs,ss,el.clientWidth||340);}
async function m6IfsLoad(){const f=await x6Get(M6_IFS,600e3);if(!f||!(f.dates||[]).length)_x6.t[M6_IFS]=0;_x6.ifs=f||null;if((_x6.sect||'map')==='inst')m6SecPaint();}
/* 熱力圖：面積＝成交比重（只畫已知的，加總就是已知比重的 100%），顏色＝成分股等權平均漲跌幅 */
function m6SecMap(xs,ss,W){
  const mob=sb9Mobile(),H=mob?420:460,L=ss.filter(s=>s.share>0),un=ss.filter(s=>s.share==null).length,sm=ss.filter(s=>s.share===0).length,T=icTree(L.map(s=>s.share),W,H),q=v=>v.toFixed(3)+'%';
  if(!L.length)return v5Empty('成交比重暫時算不出來','可改看「強弱」。');
  const cell=(t,s)=>{const c=v5Num(s.avg_change_pct),k=!c?0:Math.round(12+38*Math.min(1,Math.abs(c)/M6_HOT)),nm=secS(s.sector),fit=(t.w-16)/Math.max(1,nm.length),big=t.w>=52&&t.h>=38&&(fit>=12||t.w>=72),two=t.h>=46&&t.w>=62,fs=Math.max(12,Math.min(22,Math.sqrt(t.w*t.h)/9,fit)),n=v5E(nm);
    return `<button type="button" class="ic-tc" data-s="${v5E(s.sector)}" aria-pressed="${_x6.secSel===s.sector}" onclick="m6SecPick(this.dataset.s)" style="left:${q(t.x/W*100)};top:${q(t.y/H*100)};width:${q(t.w/W*100)};height:${q(t.h/H*100)};font-size:${fs.toFixed(0)}px${k?`;background:color-mix(in srgb,var(${c>0?'--o-cu':'--o-cd'}) ${k}%,var(--s2))`:''}" title="${n}　平均漲跌 ${x6Pct(c)}　成交比重 ${v5FP(s.share,1)}" aria-label="${n}，平均漲跌 ${c==null?'無資料':x6Pct(c)}，成交比重 ${v5FP(s.share,1)}"><span>${big?`<b>${n}</b>${two?`<small>${x6Pct(c)}</small>`:''}`:''}</span></button>`;};
  const nt=[un?`成交量未知：${un} 類，不畫`:'',sm?`成交比重不到 0.05%：${sm} 類，不畫`:'',xs.vu?`比重不含 ${xs.vu} 檔成交量未知的股票`:''].filter(Boolean);
  return `<div class="o-lbl" style="margin-bottom:8px">面積是成交金額占比，顏色是成分股等權平均漲跌幅；點一下看這一類。</div><div class="ic-tm" style="height:${H}px">${T.map((t,i)=>cell(t,L[i])).join('')}</div>
    <div class="ic-lg" aria-hidden="true"><span>跌 ${M6_HOT}% 以上</span><i style="background:linear-gradient(90deg,color-mix(in srgb,var(--o-cd) 50%,var(--s2)),color-mix(in srgb,var(--o-cd) 12%,var(--s2)) 49%,var(--s2) 49% 51%,color-mix(in srgb,var(--o-cu) 12%,var(--s2)) 51%,color-mix(in srgb,var(--o-cu) 50%,var(--s2)))"></i><span>漲 ${M6_HOT}% 以上</span></div>${nt.length?`<div class="o-lbl" style="margin-top:6px">${nt.join('；')}。</div>`:''}${m6SecInfo(xs)}`;}
/* 強弱：由強到弱，加權指數放第一列當基準；手機先各列幾類，可展開全部 */
function m6SecBars(xs,ss){
  const R=ss.filter(s=>v5Num(s.avg_change_pct)!=null).sort((a,b)=>b.avg_change_pct-a.avg_change_pct),no=ss.length-R.length,N=_x6.secAll?ss.length:(sb9Mobile()?5:10),cut=R.length>N*2,b=_x6.twB||{},bv=v5Num(b.v);
  const mx=Math.max(.01,...R.map(s=>Math.abs(s.avg_change_pct)),Math.abs(bv||0)),bar=v=>{const w=v==null?'0%':(Math.abs(v)/mx*100).toFixed(0)+'%';return `<span class="l"><i style="width:${v<0?w:'0%'};background:var(--o-cd)"></i></span><span><i style="width:${v>0?w:'0%'};background:var(--o-cu)"></i></span><b class="${v5C(v)}">${x6Pct(v)}</b>`;};
  const row=s=>`<button type="button" class="ov-r" data-s="${v5E(s.sector)}" aria-pressed="${_x6.secSel===s.sector}" onclick="m6SecPick(this.dataset.s)" aria-label="${v5E(secS(s.sector))}，平均漲跌 ${x6Pct(s.avg_change_pct)}"><span>${v5E(secS(s.sector))}</span>${bar(v5Num(s.avg_change_pct))}</button>${_x6.secSel===s.sector?m6SecInfo(xs):''}`;
  return `<div class="o-lbl" style="margin-bottom:6px">成分股等權平均漲跌幅，由強到弱；第一列是加權指數${b.t?'（'+v5E(b.t)+'）':''}，拿來比較。</div><div class="ov-r base"><span>加權指數</span>${bar(bv)}</div>
    ${cut?`<div class="m6-s2"><div>${R.slice(0,N).map(row).join('')}</div><div>${R.slice(-N).map(row).join('')}</div></div>`:`<div class="m6-s2">${sb9Mobile()?`<div>${R.map(row).join('')}</div>`:`<div>${R.slice(0,Math.ceil(R.length/2)).map(row).join('')}</div><div>${R.slice(Math.ceil(R.length/2)).map(row).join('')}</div>`}</div>`}
    ${cut?`<button type="button" class="btn" style="margin-top:10px;min-height:44px;width:100%" onclick="_x6.secAll=true;m6SecPaint()">顯示全部 ${ss.length} 個類股（目前是最強與最弱各 ${N} 類）</button>`:''}${no?`<div class="o-lbl" style="margin-top:6px">${no} 類沒有漲跌幅資料，未列入。</div>`:''}`;}
/* 點開的那一類：家數、領漲、領跌、看全部股票 */
function m6SecInfo(xs){const n=_x6.secSel;if(!n)return '';const s=xs.sectors.find(x=>x.sector===n),h=xs.heat.find(x=>x.sector===n);if(!s)return '';
  const st=(l,o)=>o&&o.code?`<button type="button" class="m6-ld" onclick="goToInstrument('${jsA(v5E(o.code))}')"><small>${l}</small><span>${v5E(o.name)} <em>${v5E(o.code)}</em></span><b class="${v5C(o.chg)}">${x6Pct(o.chg)}</b>${o.src?`<small>${v5E(o.src)} 備援</small>`:''}</button>`:'';
  const fl=Math.max(0,(s.n_change??s.n)-s.up-s.down);
  return `<div class="m6-secd" id="m6-secd" role="region" aria-label="${v5E(secS(n))}"><div class="m6-sdh"><b>${v5E(secS(n))}</b><span class="${v5C(s.avg_change_pct)}">${x6Pct(s.avg_change_pct)}</span><small>${v5F(s.n,0)} 檔 · 成交比重 ${v5FP(s.share,1)}</small></div>
    <div><div class="m6-ud"><span class="up">漲 ${v5F(s.up,0)}</span><span class="down">跌 ${v5F(s.down,0)}</span></div><span class="o-bar" aria-hidden="true"><i style="flex:${s.up};background:var(--o-cu)"></i><i style="flex:${fl};background:var(--s3)"></i><i style="flex:${s.down};background:var(--o-cd)"></i></span></div>
    ${h?`<div class="m6-lds">${st('領漲',h.leader)}${st('領跌',h.laggard)}</div>`:'<div class="o-lbl">這一類有漲跌幅的股票不到 5 檔（或屬於「其他」），不列領漲、領跌。</div>'}
    ${n==='其他'?'':`<button type="button" class="btn m6-sall" data-s="${v5E(n)}" onclick="m6SecRank(this.dataset.s)">看這一類的全部股票</button>`}</div>`;}
/* 到排行榜的「條件篩選」：排行榜的類股選單只在前 20 名裡找，會漏掉，所以改用全市場篩選 */
function m6SecRank(n){const f=document.querySelector('#k6-fl .k6-ff');if(f)f.remove();Object.assign(_k6f,{q:'',sec:n,size:'',lo:'',hi:'',vol:'',sort:'chg_desc',d:null,err:null});_x6.k='scr';go('rank');k6fRun();}
