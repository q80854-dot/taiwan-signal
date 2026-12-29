/*lazy:start mkt*/
/* ===== 2026-12-27 ETF 專區：官方行情＋證交所基金基本資料（/api/etf）。上櫃沒有官方彙總表，指數與規模顯示「—」。 */
var _etf={st:'',d:null,cat:'all',q:'',k:'value',dir:-1,n:40,rp:20};
/* [鍵, 欄名, 需要官方淨值費用配息那一份] */
const ETF_BASE=[['value','成交金額'],['price','價格'],['change_pct','漲跌幅'],['size','規模估算'],['nav','淨值',1],['fee_12m_pct','費用率',1],['div_sum','配息',1]];
/* 費用率：官方每月只給當月一份，連續存滿 12 個月以前顯示單月（不乘 12）；有任何一檔滿 12 個月才整欄換成 12 個月合計，兩種不混在同一欄 */
var ETF_COL=ETF_BASE;
const etfFee=L=>L.some(r=>r.fee_12m_pct!=null)?'fee_12m_pct':'fee_pct';
/* 每檔資料日不同：欄名寫最多檔的那一期，不同的寫在自己那一列 */
const etfMode=(L,g)=>{const c={};L.forEach(r=>{const v=g(r);if(v)c[v]=(c[v]||0)+1;});return Object.keys(c).sort((a,b)=>c[b]-c[a]||(a<b?1:-1))[0]||'';};
/*lazy:end*/
const etfMon=m=>m?`${m.slice(0,4)}/${+m.slice(5,7)}`:'';
/*lazy:start mkt*/
async function etfLoad(force){
  if(_etf.st==='load'||(!force&&_etf.st==='ok'&&Date.now()-_etf.t<12e4)){etfDraw();return;}
  const g=_sessGen;_etf.st='load';etfDraw();
  const d=await rsJson('/api/etf').catch(()=>null);if(g!==_sessGen)return;
  if(d&&Array.isArray(d.items)){_etf.d=d;_etf.st='ok';_etf.t=Date.now();if(d.info_pending&&!_etf.again){_etf.again=1;setTimeout(()=>{if(window._curPage==='etf')etfLoad(1);},8000);}}
  else _etf.st='err';
  etfDraw();
}
/* 含息報酬：有值的期間才給選；選到的期間放進 r.tr，沒有可用配息金額的是 null（tw 記原因） */
const ETF_RP=[5,20,60],etfRps=L=>ETF_RP.filter(n=>L.some(r=>typeof r['tr'+n]==='number'));
function etfTr(L){const P=etfRps(L);if(!P.length)return 0;if(!P.includes(_etf.rp))_etf.rp=P.includes(20)?20:P[P.length-1];
  L.forEach(r=>{const v=r['tr'+_etf.rp];r.tr=typeof v==='number'?v:null;r.tw=v==='div';});return _etf.rp;}
function etfRp(n){_etf.rp=n;if(matchMedia('(max-width:760px)').matches&&_etf.k!=='tr'){_etf.k='tr';_etf.dir=-1;}etfList();}   /* 手機平常沒有這一欄：選了期間就照它排，才看得到 */
/* 篩選與排序：缺值一律排最後，不當成 0 */
function etfPick(L,o){
  const q=o.q.trim().toUpperCase().replace(/台/g,'臺'),nq=s=>String(s||'').toUpperCase().replace(/台/g,'臺');
  return L.filter(r=>(o.cat==='all'||r.cat===o.cat)&&(!q||nq(r.code).startsWith(q)||nq(r.name).includes(q)||nq(r.index).includes(q)))
    .sort((a,b)=>{const x=a[o.k],y=b[o.k];if(x==null||y==null)return x==null&&y==null?(a.code<b.code?-1:1):x==null?1:-1;return (x-y)*o.dir||(a.code<b.code?-1:1);});
}
const etfAmt=v=>v==null?'—':v>=1e12?v3Fmt(v/1e12,2)+' 兆':v>=1e8?v3Fmt(v/1e8,v>=1e10?0:1)+' 億':v3Fmt(v/1e4,0)+' 萬';
function etfSet(k,v){_etf[k]=v;_etf.n=40;if(k==='cat')etfSwarm();etfList();}
function etfSort(k){if(_etf.k===k)_etf.dir*=-1;else{_etf.k=k;_etf.dir=-1;}_etf.n=40;etfList();}
/* 價格最新的那一天；有些 ETF 沒成交，日期較舊，會在自己那一列標出來，也不算進當天的漲跌家數 */
const etfDay=L=>L.reduce((m,r)=>r.quote_date&&r.quote_date>m?r.quote_date:m,'');
const etfMed=a=>{const s=a.filter(v=>v!=null).sort((x,y)=>x-y),n=s.length;return n?(s[(n-1)>>1]+s[n>>1])/2:null;};
function etfDraw(){
  const el=document.getElementById('etf');if(!el)return;
  if(!_etf.d){el.innerHTML=_etf.st==='err'?failBox('ETF 資料暫時無法讀取','伺服器這次沒有回應，不代表沒有資料。','etfLoad(1)'):'<p class="etf-no">讀取中…</p>';return;}
  if(!document.getElementById('etf-q'))el.innerHTML=`<section><div class="mp-hd"><h2>各類型的漲跌</h2><p id="etf-sm"></p></div><div id="etf-sw" role="group" aria-label="ETF 類型，選一類只看那一類"></div></section>
    <section><div class="mp-hd etf-h"><div><h2 id="etf-tt"></h2><p id="etf-m"></p></div><label class="etf-s"><span class="sr">排序</span><select id="etf-k" onchange="etfSort2(this.value)"></select></label><div id="etf-p" class="etf-p" role="group" aria-label="含息報酬的期間" hidden></div><input id="etf-q" type="search" autocomplete="off" aria-label="搜尋 ETF" placeholder="代號、名稱、指數" oninput="etfSet('q',this.value)"></div><div id="etf-b"></div></section>`;
  document.getElementById('etf-q').value=_etf.q;etfSay();etfSwarm();etfList();
}
function etfSay(){
  const L=_etf.d.items,day=etfDay(L),T=L.filter(r=>r.quote_date===day&&r.change_pct!=null),up=T.filter(r=>r.change_pct>0).length,dn=T.filter(r=>r.change_pct<0).length,V=L.filter(r=>r.quote_date===day&&r.value!=null),sum=V.reduce((a,r)=>a+r.value,0),top=V.reduce((m,r)=>!m||r.value>m.value?r:m,null);
  pgSay('etf',day&&T.length?`${ovWd(day)}收盤，${T.length} 檔 ETF 裡 <b class="up">${up}</b> 檔漲、<b class="down">${dn}</b> 檔跌${top?`；合計成交 <b>${etfAmt(sum)}</b>，最多的是<b>${v5E(top.name||top.code)}</b> ${etfAmt(top.value)}`:''}。`:'');
}
/* 每一類一列：一個圓點是一檔 ETF，左右是漲跌幅、大小是成交金額；彼此錯開，不疊在一起。整列就是類型選單 */
function etfSwarm(){
  const el=document.getElementById('etf-sw'),d=_etf.d;if(!el||!d)return;
  const day=etfDay(d.items),A=d.items.filter(r=>r.quote_date===day&&r.change_pct!=null),ab=A.map(r=>Math.abs(r.change_pct)).sort((a,b)=>a-b);
  const R=Math.max(2,Math.ceil(ab[Math.floor((ab.length-1)*.98)]||0)),mx=Math.max(1,...A.map(r=>r.value||0)),mob=el.clientWidth<700,H=mob?44:48;
  const cats=[['all','全部'],...Object.entries(d.cats||{})].map(([k,n])=>({k,n,L:d.items.filter(r=>k==='all'||r.cat===k)})).filter(c=>c.L.length).sort((a,b)=>a.k==='all'?-1:b.k==='all'?1:b.L.length-a.L.length);
  if(!el.firstChild)el.innerHTML=`<div class="etf-ax" aria-hidden="true"><span>類型</span><span class="x"><i>−${R}%</i><i>0</i><i>+${R}%</i></span><span>中位數</span><span>成交金額</span></div>`+cats.map(c=>`<button type="button" class="etf-r" data-c="${v5E(c.k)}" onclick="etfSet('cat',this.dataset.c)"></button>`).join('')+'<div class="etf-tip" id="etf-tip" hidden></div>';
  const w0=mob?el.clientWidth:Math.max(200,el.clientWidth-(el.clientWidth<900?340:420)),X=p=>w0/2+Math.max(-R,Math.min(R,p))/R*(w0/2-16);_etf.pt={};
  cats.forEach(c=>{const b=el.querySelector(`[data-c="${c.k}"]`);if(!b)return;const T=c.L.filter(r=>r.quote_date===day&&r.change_pct!=null).sort((a,z)=>(z.value||0)-(a.value||0)),P=[],on=_etf.cat===c.k,all=c.k==='all';
    let sv='';if(!all){T.forEach(r=>{const q=Math.max(1.8,Math.sqrt((r.value||0)/mx)*(mob?11:14)),x=X(r.change_pct),lim=H/2-q-1;let y=0,ok=false;
        for(let s=0;s<=lim&&!ok;s+=2)for(const v of s?[-s,s]:[0]){if(!P.some(o=>Math.hypot(o.x-x,o.y-v)<o.q+q+.6)){y=v;ok=true;break;}}
        P.push({x,y,q,r});});
      const dd=f=>P.filter(o=>f(o.r.change_pct)).map(o=>`M${(o.x-o.q).toFixed(1)} ${(H/2+o.y).toFixed(1)}a${o.q.toFixed(1)} ${o.q.toFixed(1)} 0 1 0 ${(2*o.q).toFixed(1)} 0a${o.q.toFixed(1)} ${o.q.toFixed(1)} 0 1 0 ${(-2*o.q).toFixed(1)} 0`).join('');
      sv=`<svg width="${w0}" height="${H}" aria-hidden="true"><path class="z" d="M${w0/2} 0V${H}"/><path class="u" d="${dd(v=>v>0)}"/><path class="d" d="${dd(v=>v<0)}"/><path class="f" d="${dd(v=>v===0)}"/></svg>`;_etf.pt[c.k]=P;}
    else{const u=T.filter(r=>r.change_pct>0).length,n=T.filter(r=>r.change_pct<0).length,z=T.length-u-n;sv=`<span class="bar"><i class="u" style="flex:${u}"></i><i class="f" style="flex:${z}"></i><i class="d" style="flex:${n}"></i></span>`;}
    const m=etfMed(T.map(r=>r.change_pct)),v=c.L.some(r=>r.quote_date===day&&r.value!=null)?c.L.reduce((a,r)=>a+(r.quote_date===day?r.value||0:0),0):null;
    b.classList.toggle('on',on);b.classList.toggle('all',all);b.setAttribute('aria-pressed',on);
    b.innerHTML=`<span class="n"><b>${v5E(c.n)}</b><small>${c.L.length} 檔</small></span><span class="g">${sv}</span><span class="m ${v5C(m)}"><i class="lb">中位數 </i>${m==null?'—':v5SP(m,2)}</span><span class="v"><i class="lb">成交 </i>${etfAmt(v)}</span>`;});
  el.classList.toggle('pick',_etf.cat!=='all');
  setEl('etf-sm',day?`${ovWd(day)}收盤。一個圓點是一檔 ETF，左右是漲跌幅，越大成交越多${ab[ab.length-1]>R?`；超過 ±${R}% 的畫在邊上`:''}。點一類只看那一類。`:'');
  if(!el._w){el._w=1;const near=e=>{const b=e.target.closest('.etf-r'),g=b&&b.querySelector('svg'),P=b&&_etf.pt[b.dataset.c];if(!g||!P)return null;const q=g.getBoundingClientRect(),x=e.clientX-q.left,y=e.clientY-q.top-H/2;let m=null,md=7;P.forEach(o=>{const k=Math.hypot(o.x-x,o.y-y)-o.q;if(k<md){md=k;m=o;}});return m&&{o:m,q};};
    el.addEventListener('pointermove',e=>{if(e.pointerType!=='mouse')return;const t=document.getElementById('etf-tip'),n=near(e);if(!t)return;t.hidden=!n;if(!n)return;const r=n.o.r,B=el.getBoundingClientRect();t.innerHTML=`<b>${v5E(r.name||r.code)}</b> ${v5E(r.code)}<br><span class="${v5C(r.change_pct)}">${v5SP(r.change_pct,2)}</span>　成交 ${etfAmt(r.value)}`;t.style.left=Math.max(0,Math.min(B.width-t.offsetWidth,n.q.left-B.left+n.o.x-t.offsetWidth/2))+'px';t.style.top=(n.q.top-B.top+H/2+n.o.y-n.o.q-t.offsetHeight-6)+'px';});
    el.addEventListener('pointerleave',()=>{const t=document.getElementById('etf-tip');if(t)t.hidden=true;});
    if(window.ResizeObserver){let w=el.clientWidth;new ResizeObserver(()=>{if(el.clientWidth&&el.clientWidth!==w){w=el.clientWidth;etfSwarm();}}).observe(el);}}
}
function etfList(){
  const b=document.getElementById('etf-b'),d=_etf.d;if(!b||!d)return;const of=d.official||null,lb=(of||{}).labels||{};
  /* 官方淨值、費用率、配息：整欄都沒有值就不列，有任何一檔有值才出現 */
  const FK=etfFee(d.items),ST=(of||{}).status||{},DV=ST.div||{},nd=etfMode(d.items,r=>r.nav!=null&&r.nav_date),fm=etfMode(d.items,r=>r[FK]!=null&&r.fee_month),why=r=>v5E(((of||{}).why||{})[r]||'還沒有取得這項資料');
  ETF_COL=ETF_BASE.map(c=>c[0]==='fee_12m_pct'?[FK,c[1],1]:c);
  const has={nav:r=>r.nav!=null,fee_12m_pct:r=>r.fee_12m_pct!=null,fee_pct:r=>r.fee_pct!=null,div_sum:r=>r.div_sum!=null},C0=ETF_COL.filter(c=>!c[2]||d.items.some(has[c[0]])),RP=etfTr(d.items),C=RP?C0.flatMap(c=>c[0]==='change_pct'?[c,['tr',`近 ${RP} 日含息報酬`]]:[c]):C0,no=ETF_COL.filter(c=>!C.includes(c)).map(c=>c[0]==='nav'?'淨值與折溢價':c[1]);
  if(!C.some(c=>c[0]===_etf.k)){_etf.k='value';_etf.dir=-1;}
  const pb=document.getElementById('etf-p');if(pb){pb.hidden=!RP;pb.innerHTML=RP?'<span>含息報酬</span>'+etfRps(d.items).map(n=>`<button type="button" aria-pressed="${n===RP}" onclick="etfRp(${n})">${n} 日</button>`).join(''):'';}
  const L=etfPick(d.items,_etf),day=etfDay(d.items),md=x=>x?x.slice(5,10).replace('-','/'):'日期不明',cn=_etf.cat==='all'?'全部 ETF':(d.cats||{})[_etf.cat]||'';
  setEl('etf-tt',cn);setEl('etf-m',`${L.length} 檔，依${(C.find(c=>c[0]===_etf.k)||[0,''])[1]}由${_etf.dir<0?'大到小':'小到大'}${day?`；成交金額、價格、漲跌幅是 ${md(day)} 收盤`:''}`);
  const kx=document.getElementById('etf-k');if(kx)kx.innerHTML=C.map(([k,n])=>`<option value="${k}"${_etf.k===k?' selected':''}>依${n}</option>`).join('');
  const th=([k,n,o])=>{const s=_etf.k===k,lk={nav:'nav',fee_12m_pct:'fee_12m',fee_pct:'fee',div_sum:'div'}[k],t=o?`${n}<small>${k==='nav'?`折溢價 ${nd?md(nd):''}`:k==='fee_pct'?`${etfMon(fm)} 單月`:k==='fee_12m_pct'?`<u>12 個月</u> <u>到 ${etfMon(fm)}</u>`:DV.from?DV.to!==DV.from?`<u>${etfMon(DV.from)}</u> <u>～${etfMon(DV.to)}</u>`:`${etfMon(DV.from)} 當月`:'累計'}</small>`:k==='tr'?`近 ${RP} 日${s?`<i>${_etf.dir<0?'↓':'↑'}</i>`:''}<small>含息報酬</small>`:n;return `<th scope="col" class="etf-${k==='fee_pct'?'fee_12m_pct':k}${s?' k':''}" aria-sort="${s?(_etf.dir<0?'descending':'ascending'):'none'}"${o&&lb[lk]?` title="${v5E(lb[lk])}"`:''}><button type="button" onclick="etfSort('${k}')">${t}${s&&k!=='tr'?`<i>${_etf.dir<0?'↓':'↑'}</i>`:''}</button></th>`;};
  const pc=(v,n)=>v==null?'—':v5SP(v,n),old=r=>r.quote_date&&r.quote_date!==day?`<small>${v5E(md(r.quote_date))}</small>`:'';
  const cell={value:r=>etfAmt(r.value),price:r=>(r.price==null?'—':v3Fmt(r.price))+(r.price==null?'':old(r)),change_pct:r=>pc(r.change_pct,2),tr:r=>r.tr==null&&r.tw?'<span title="期間有除息或分割，還沒有可用的官方金額">—</span>':pc(r.tr,2),size:r=>etfAmt(r.size),
    /* 折溢價用中性色和文字：紅綠只留給漲跌 */
    nav:r=>r.nav==null?`<span title="${why(r.premium_why)}">—</span>`:`${v5F(r.nav,2)}${r.nav_ccy&&r.nav_ccy!=='TWD'?` <i>${v5E(r.nav_ccy)}</i>`:''}<small>${r.premium_pct==null?`<span title="${why(r.premium_why)}">折溢價 —</span>`:r.premium_pct===0?'平價':`${r.premium_pct>0?'溢價':'折價'} ${v5FP(Math.abs(r.premium_pct),2)}`}</small>${r.nav_date&&r.nav_date!==nd?`<small>${v5E(md(r.nav_date))}</small>`:''}`,
    [FK]:r=>r[FK]==null?'—':`${v5FP(r[FK],FK==='fee_pct'?3:2)}${r.fee_month&&r.fee_month!==fm?`<small>${v5E(etfMon(r.fee_month))}</small>`:''}`,
    div_sum:r=>r.div_sum==null?`<span title="${why(r.div_why)}">—</span>`:r.div_n===0?'<small>沒有配息</small>':`${v3Fmt(r.div_sum)} 元${r.div_n?`<small>${r.div_n} 次</small>`:''}`};
  /* 官方檔案沒收錄的，照市場寫清楚各缺幾檔 */
  const gap=(n,g)=>{const c=['TSE','OTC'].map(m=>d.items.filter(r=>r.market===m&&!g(r)).length),a=[c[0]?`上市 ${c[0]} 檔`:'',c[1]?`上櫃 ${c[1]} 檔`:''].filter(Boolean);return a.length?`${n}缺${a.join('、')}`:'';},
    on=k=>C.some(c=>c[0]===k),gaps=[on('nav')&&gap('淨值',r=>r.nav!=null),on(FK)&&gap('費用率',r=>r[FK]!=null),on('div_sum')&&gap('配息',r=>r.div_sum!=null)].filter(Boolean),
    old2=[['nav','淨值',md(nd)],['fee','費用率',etfMon(fm)],['div','配息',etfMon(DV.to)]].filter(x=>(ST[x[0]]||{}).stale&&on({nav:'nav',fee:FK,div:'div_sum'}[x[0]])).map(x=>`${x[1]}這次沒有更新，沿用 ${x[2]} 的資料`),
    ofT=no.length===3&&!of?'官方淨值、折溢價、費用率與配息本次無法讀取，稍後會自動再試。':(no.length?`${v5E(no.join('、'))}的官方資料還沒有取得，取得後才列出。`:'')+(old2.length?`${v5E(old2.join('；'))}。`:'')+(gaps.length?`官方檔案沒有收錄或不能計算的顯示「—」：${v5E(gaps.join('；'))}。`:'')+(on('div_sum')?'配息是上面那段期間的合計，和收盤價不是同一個時間，所以不換算殖利率。':'');
  b.innerHTML=(L.length?`<table class="mp-t etf-t${RP?' has-tr':''} by-${_etf.k}"><thead><tr><th scope="col">ETF</th>${C.map(th).join('')}<th scope="col" class="etf-ex">近期除息</th></tr></thead><tbody>${L.slice(0,_etf.n).map(r=>`<tr>
    <td><button type="button" class="rec-a" onclick="goToInstrument('${jsA(r.code)}')"><b>${v5E(r.name||r.code)}</b><small>${v5E(r.code)}${_etf.cat==='all'?`<i class="etf-c">${v5E((d.cats||{})[r.cat]||'')}</i>`:''}${r.fx?'<i>外幣計價</i>':''}${r.index?`<i class="etf-i">${v5E(r.index)}</i>`:''}</small>${r.ex_date?`<small class="etf-x">${v5E(md(r.ex_date))} 除息${r.ex_cash!=null?` ${v3Fmt(r.ex_cash)} 元`:''}</small>`:''}</button></td>
    ${C.map(([k])=>`<td class="etf-${k==='fee_pct'?'fee_12m_pct':k}${_etf.k===k?' k':''}${k==='change_pct'||k==='tr'?' '+v5C(r[k]):''}">${cell[k](r)}</td>`).join('')}<td class="etf-ex">${r.ex_date?`${v5E(md(r.ex_date))}${r.ex_cash!=null?`<small>${v3Fmt(r.ex_cash)} 元</small>`:''}`:'—'}</td></tr>`).join('')}</tbody></table>${L.length>_etf.n?`<button type="button" class="mp-all" onclick="_etf.n+=40;etfList()">再顯示 ${Math.min(40,L.length-_etf.n)} 檔，還有 ${L.length-_etf.n} 檔</button>`:''}`:`<p class="etf-no">${d.items.length?'沒有符合的 ETF，換個關鍵字或類型試試。':'ETF 行情本次未取得，請過幾分鐘再開這一頁。'}</p>`)
    +`<p class="mp-no">${d.info_pending?'基本資料還在讀取，分類與規模稍後補上。':d.info_date?`基本資料：證交所 ${v5E(d.info_date.replace(/-/g,'/'))} 出表${d.info_stale?'（本次無法讀取新的，沿用這一份）':''}，只有上市 ETF；上櫃 ETF 的追蹤指數與規模沒有官方彙總表。`:'基本資料本次無法讀取，追蹤指數與規模顯示「—」。'}規模估算＝發行單位數 × 市價，不是官方淨資產。${(d.ex_missing||[]).length?`除息：${v5E(d.ex_missing.join('、'))}名單本次無法讀取。`:'近期除息是公告中的未來三週。'}${RP?etfTrNo(d,L,RP):''}${ofT}</p>`+(of&&no.length<3?`<p class="mp-no">${[['nav','premium','折溢價：'],[FK,'fee','費用率：'],['div_sum','div','配息：']].filter(x=>on(x[0])&&(of.notes||{})[x[1]]).map(x=>x[2]+(x[0]==='fee_12m_pct'?'這欄是連續 12 個月的合計。':'')+v5E(of.notes[x[1]])).join('<br>')}</p>${(Array.isArray(of.attribution)?of.attribution:[]).map(a=>`<p class="mp-no">${v5E(a.t)}${a.u?`<a href="${v5E(safeU(a.u))}" target="_blank" rel="noopener noreferrer">${v5E(a.l||'授權條款')}</a>`:''}</p>`).join('')}`:'');
}
/* 含息報酬怎麼算、缺的原因 */
function etfTrNo(d,L,n){const w=L.filter(r=>r.tr==null&&r.tw).length,m=L.filter(r=>r.tr==null&&!r.tw).length;
  return `含息報酬＝近 ${n} 個交易日的官方收盤，除息日把配息加回去算，沒有扣稅與手續費${w||m?`；顯示「—」的${[w?`有 ${w} 檔期間內有除息或分割、還沒有可用的官方金額`:'',m?`${w?'':'有 '}${m} 檔的官方收盤還沒存滿 ${n} 天，或資料日和收盤價不同天`:''].filter(Boolean).join('，')}`:''}。`;}
function etfSort2(k){_etf.k=k;_etf.dir=-1;_etf.n=40;etfList();}
/*lazy:end*/
