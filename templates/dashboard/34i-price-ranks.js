/*lazy:start mkt*/
/* 2026-12-28 排行榜的多日漲跌、創 60 日新高新低、量比，以及市場總覽「市場廣度」。
   數字由排程用官方每日收盤算好（price_ranks.py），這裡只讀；缺哪天就寫缺哪天，不用較少天數代替。 */
const K6_PR={g5:'r5_up',g20:'r20_up',g60:'r60_up',l5:'r5_dn',l20:'r20_dn',l60:'r60_dn',hi:'hi',lo:'lo',vr:'vr'};
const K6_PRS=[['gain','單日'],['g5','5 日'],['g20','20 日'],['g60','60 日']];
const k6pTabs=tp=>tp==='gain'||tp==='loss'?K6_PRS.map(([k,n])=>[tp==='loss'?(k==='gain'?'loss':'l'+k.slice(1)):k,n]):tp==='hi'?[['hi','創 60 日新高'],['lo','創 60 日新低']]:null;
const k6pU=()=>`/api/market/price-ranks?kind=${K6_PR[_x6.k]}&market=${_x6.kmk}&sector=${encodeURIComponent(_x6.ksec)}`;
/* 換榜、換市場或類股才重抓；抓的期間顯示讀取中，不把別的條件的名單留在畫面上 */
function k6pNeed(){const u=k6pU(),s=_x6.k6;if(s.pU===u)return;s.pU=u;s.pr=null;s.pL=true;
  x6Get(u,120e3).then(d=>{if(!_x6.k6||_x6.k6.pU!==u)return;_x6.k6.pr=d;_x6.k6.pL=false;if(K6_PR[_x6.k])k6Draw();});}
function k6pRetry(){if(_x6.k6)_x6.k6.pU=null;k6Draw();}
const k6pMk=m=>m==='OTC'?'上櫃':'上市';
/* 哪個市場的官方收盤還不夠長 */
function k6pShort(d){return Object.entries((d||{}).markets||{}).filter(([,x])=>x.have<x.need);}
function k6pSrc(){const d=(_x6.k6||{}).pr;if(!d)return '';const k=_x6.k,sh=k6pShort(d),n=d.days;
  const how=k[0]==='g'||k[0]==='l'&&k!=='lo'?`當天收盤和 ${n} 個交易日前的收盤比`:k==='vr'?`當天成交量除以前 ${n} 個交易日平均成交量`:`當天收盤${k==='hi'?'高':'低'}於前 ${n} 個交易日的每一個收盤，依超過的幅度排序`;
  return `${x6Md(d.date)||'日期未知'}收盤 · ${how} · 排除 ETF 與成交量未滿 ${d.min_lots} 張`
    +(d.adjusted?` · 期間內有除權息或減資的 ${d.adjusted} 檔價格不能直接比，不列入`:'')
    +(sh.length&&(d.items||[]).length?` · ${sh.map(([m,x])=>`${k6pMk(m)}連續的官方收盤只有 ${x.have} 天，還沒列入`).join('、')}`:'')
    +(d.dates_mismatch?' · 兩個市場的資料日不同，只排較新的那一個':'')+` · 來源：證交所${Object.keys(d.markets||{}).includes('OTC')?'、櫃買中心':''}每日收盤`;}
function k6pEmpty(){const s=_x6.k6,d=s.pr;if(s.pL)return '<div class="o-lbl" style="padding:20px 0" role="status">讀取中…</div>';
  if(!d)return failBox('排行資料讀取失敗','這不代表沒有符合條件的股票。','k6pRetry()');
  const sh=k6pShort(d),all=Object.keys(d.markets||{}).length;
  if(sh.length&&sh.length===all)return v5Empty('官方收盤還不夠長',`這個榜要連續 ${sh[0][1].need} 個交易日的官方收盤。目前${sh.map(([m,x])=>`${k6pMk(m)}有 ${x.have} 天`).join('、')}，湊滿後自動出現。`);
  return v5Empty('沒有符合條件的股票','調整市場、類股或只看自選試試。');}

/* ───── 市場總覽：市場廣度 ───── */
function m6Brd(){const el=document.getElementById('m6-brd'),u='/api/market/breadth-trend';if(!el)return;
  const put=d=>{const e=document.getElementById('m6-brd');if(!e)return;const h=m6BrdHtml(d);e.innerHTML=h;e.hidden=!h;if(h)rmMount(e,1);};
  if(_x6.c[u])put(_x6.c[u]);          /* 重畫時先用手上這一份，畫面不跳動 */
  x6Get(u,600e3).then(d=>{if(d&&d!==el._d){el._d=d;put(d);}});}
function m6BrdHtml(d){const R=((d||{}).series||[]),L=R[R.length-1],pc=(a,n)=>a==null||!n?null:a/n*100,A=R.map(r=>pc(r.above20,r.n20)),B=R.map(r=>pc(r.above60,r.n60)),n=a=>a.filter(v=>v!=null).length;
  if(!L||n(A)<5)return '';
  const H=n(R.map(r=>r.high60))>=5,P=[{h:170,cap:'收盤在均線上方的比例（%）',lines:[{v:A,c:'var(--acc)'},...(n(B)>=5?[{v:B,c:'var(--ink)'}]:[])]}];
  if(H)P.push({h:120,cap:'創 60 日新高（向上）與新低（向下）的家數',zero:true,stack:true,bars:[{v:R.map(r=>r.high60),c:'var(--chart-up)'},{v:R.map(r=>r.low60==null?null:-r.low60),c:'var(--chart-down)'}],fy:v=>v5F(Math.abs(v),0)});
  const q=(a,t)=>a==null?'—':`${v5F(a,0)} 家／${v5F(t,0)} 家`;
  const rd=i=>{const r=R[i];return `<b>${v5E(ovWd(r.d))}</b><span><i class="bk" style="background:var(--acc)"></i>20 日均線上方 <b>${v5FP(A[i],1)}</b> <small>${q(r.above20,r.n20)}</small></span>${n(B)>=5?`<span><i class="bk" style="background:var(--ink)"></i>60 日均線上方 <b>${v5FP(B[i],1)}</b> <small>${q(r.above60,r.n60)}</small></span>`:''}${H?`<span>新高 <b class="up">${r.high60??'—'}</b> 家</span><span>新低 <b class="down">${r.low60??'—'}</b> 家</span>`:''}`;};
  const gap=R.filter(r=>r.n20==null&&r.n60==null&&r.nhl==null).length,nt=['只算上市個股，不含 ETF。均線期間內有除權息或減資的股票不列入，所以每天的分母不同。'];
  if(n(B)<5||!H)nt.push(`60 日均線與新高新低要連續 61 個交易日的官方收盤，目前有 ${v5F(d.run,0)} 天。`);
  if(gap)nt.push(`其中 ${gap} 個交易日沒有官方收盤存檔，圖上留空。`);
  return v5Card('o-c12','市場廣度',`${v5E(x6Md(R[0].d))} 至 ${v5E(x6Md(L.d))}，${R.length} 個交易日。證交所每日收盤`,
    rmSlot({cls:'m6-fl',n:R.length,xl:i=>x6Md(R[i].d),rd,aria:'均線上方比例與創新高新低家數走勢',P})+nt.map(x=>`<div class="o-lbl">${x}</div>`).join(''));}
/*lazy:end*/
