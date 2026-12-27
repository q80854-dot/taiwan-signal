// ===== 12/27 市場總覽：指數小卡換主圖、段落導覽、手機收合 =====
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
function m6After(){const kc=document.getElementById('m6-kcard');if(kc)kc.classList.toggle('k8-slim',!_x6.kfull&&!!kc.querySelector('.m6-kf'));m6IcSeat();m6Spy();moToRun();}
