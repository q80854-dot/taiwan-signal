// ===== 12/28 自選股的表：和大盤比（樣式在 16e，class 用 wt-）=====
/* 大盤自己也是一列，照同一個排序插進表裡當分界。走勢粗線是個股、細線是加權指數，從同一天的 0% 起算，中間塗紅＝領先大盤、塗綠＝落後。
   近 60 日序列跟著原本那支清單請求一起要（series=1），換清單、加了股票、有新的收盤日才再要一次，不另外發請求。
   序列屬於個人清單：換帳號時跟清單一起清掉（clearPrivateState）。 */
/* 這一份序列是不是目前這張清單的 */
const wlSer=()=>_mw.ser&&_mw.ser.ok&&_mw.data&&_mw.serG===_mw.data.grp?_mw.ser:null;
function wlSerWant(){
  if(_mw.view!=='quote')return false;const t=Date.now()-(_mw.serAt||0),d=_mw.data;
  if(!_mw.serAt||_mw.serX||(_mw.grp&&_mw.serG!==_mw.grp))return true;
  if(!_mw.ser||!_mw.ser.ok)return t>50e3;                            /* 還在準備：下一輪更新再要 */
  const nd=((d||{}).items||[]).reduce((a,r)=>ovIso(r.quote_date)>a&&!r.live?ovIso(r.quote_date):a,'');
  return t>6e5&&nd>_mw.ser.date;}                                    /* 有比較新的收盤日，最多 10 分鐘要一次 */
function wlSerTake(j){if(j.series!==undefined){_mw.ser=j.series;_mw.serG=j.grp;_mw.serAt=Date.now();_mw.serX=false;}
  else if(_mw.serG===j.grp&&_mw.ser&&_mw.ser.ok&&(j.items||[]).some(r=>!(_mw.ser.items||{})[r.code]))_mw.serX=true;}
const wlPct=(a,i)=>{const n=a?a.length:0,x=n?v5Num(a[i]):null,y=n?v5Num(a[n-1]):null;return x&&y!=null?(y/x-1)*100:null;};
/* 走勢：個股對大盤。兩邊都有資料的日子才畫；第一個共同的日子當 0% */
function wlRel(cl,ix){
  const n=ix.length,P=[];for(let i=0;i<n;i++){const a=cl?v5Num(cl[i]):v5Num(ix[i]),b=v5Num(ix[i]);if(a&&b)P.push([i,a,b]);}
  if(P.length<2)return '';const a0=P[0][1],b0=P[0][2],Q=P.map(([i,a,b])=>[i*2,a/a0-1,b/b0-1]),al=Q.flatMap(q=>[q[1],q[2]]),hi=Math.max(...al),lo=Math.min(...al),rg=(hi-lo)||1,Y=v=>+(3+(hi-v)/rg*28).toFixed(1),W=(n-1)*2;
  let up='',dn='';if(cl)for(let i=1;i<Q.length;i++){const [x0,a,b]=Q[i-1],[x1,c,d]=Q[i],p=a-b,q=c-d;if(x1-x0>2)continue;   /* 中間有缺的日子：不連過去 */
    const quad=(X0,A,B,X1,C,D,s)=>{const t=`M${X0} ${Y(A)}L${X1} ${Y(C)}L${X1} ${Y(D)}L${X0} ${Y(B)}z`;if(s>0)up+=t;else dn+=t;};
    if(p*q<0){const r=p/(p-q),xm=+(x0+(x1-x0)*r).toFixed(1),m=a+(c-a)*r;quad(x0,a,b,xm,m,m,p);quad(xm,m,m,x1,c,d,q);}else if(p||q)quad(x0,a,b,x1,c,d,p||q);}
  const ln=k=>Q.map((q,i)=>(i&&q[0]-Q[i-1][0]<=2?'L':'M')+q[0]+' '+Y(q[k])).join(''),e=Q[Q.length-1];
  return `<svg class="wt-l${cl?'':' tx'}" viewBox="0 0 ${W} 34" preserveAspectRatio="none" aria-hidden="true">${cl?`<path class="u" d="${up}"/><path class="d" d="${dn}"/>`:''}<path class="b" d="${ln(2)}"/>${cl?`<path class="a" d="${ln(1)}"/>`:''}</svg><i class="wt-e" style="left:${(e[0]/W*100).toFixed(1)}%;top:${(Y(e[1])/34*100).toFixed(1)}%"></i>`;}
function wlInst(a){const V=(a||[]).map(v5Num),mx=Math.max(0,...V.filter(v=>v!=null).map(Math.abs));if(!mx)return '';let u='',d='';
  V.forEach((v,j)=>{if(!v)return;const h=(Math.abs(v)/mx*11).toFixed(2),p=`M${j*4} 13h3v${v>0?'-':''}${h}h-3z`;v>0?u+=p:d+=p;});
  return `<svg class="wt-in" width="80" height="26" aria-hidden="true"><path class="u" d="${u}"/><path class="d" d="${d}"/></svg>`;}
const MW_BELL='<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="13" r="7"/><path d="M12 10v3l2 2"/><path d="M5 4 3 6"/><path d="m19 4 2 2"/></svg>';
/* 表頭那條日期軸；指到走勢的哪一天，「至今」那一欄就改從那天起算（滑鼠） */
function wlAt(e){const S=wlSer(),t=document.querySelector('.wt-t');if(!S||!t)return;const n=S.taiex.length;let i=0;
  if(e){const c=e.target.closest&&e.target.closest('td.tr');if(!c||e.pointerType==='touch')return;const r=c.querySelector('.wt-tr').getBoundingClientRect();i=Math.max(0,Math.min(n-2,Math.round((e.clientX-r.left)/r.width*(n-1))));}
  if(i===(_mw.at60||0))return;_mw.at60=i;t.classList.toggle('rd',!!i);t.style.setProperty('--x',(i/(n-1)*100).toFixed(2)+'%');
  const d=t.querySelector('.wt-dt');if(d){d.textContent=ovWd(S.dates[i]);d.style.left=Math.max(14,Math.min(86,i/(n-1)*100))+'%';}
  const h=t.querySelector('#wt-h60');if(h)h.textContent=ovSd(S.dates[i])+' 至今';
  t.querySelectorAll('td.sn[data-c] b').forEach(b=>{const c=b.parentNode.dataset.c,v=wlPct(c==='IX'?S.taiex:((S.items||{})[c]||{}).closes,i);b.textContent=v==null?'—':v5SP(v,2);b.className=v5C(v)||'';});}
const WL_IX={change_pct:['領先大盤','落後大盤'],pct60:['領先大盤','落後大盤'],vol_x:['量比大盤熱','量比低於大盤'],inst3:['法人買超','法人賣超']};
function mwDraw(keep){
  const el=document.getElementById('watchlist-container');if(!el||!_mw.data)return;
  const d=_mw.data,old=document.getElementById('mw-in'),had=old&&document.activeElement===old,typed=old?old.value:_mw.q||'',S0=wlSer(),S=_mw.view==='quote'?S0:null,V=_mw.view;
  if(!d.items.length)_mw.add=true;
  const k=_mw.sort.k,dir=_mw.sort.d,X=(S||{}).items||{},own=document.documentElement.classList.contains('is-owner');
  const rows=d.items.map(r=>{const x=X[r.code]||{};return {...r,nx_d:(r.next_event||{}).days??null,pct60:v5Num(x.pct60),vol_x:v5Num(x.vol_x),inst3:v5Num(x.inst_last),x};}).sort((a,b)=>{
    const x=a[k],y=b[k];
    if(x==null&&y==null)return 0;if(x==null)return 1;if(y==null)return -1;
    return (typeof x==='string'?x.localeCompare(y):x-y)*dir;});
  // P2-A B02：可排序欄帶 aria-sort 與 scope，輔助技術可讀目前排序方向
  const th=(c,l,cls,id)=>`<th scope="col" class="${cls||''}${k===c?' k':''}" aria-sort="${_mw.sort.k===c?(dir>0?'ascending':'descending'):'none'}"><button type="button" class="k6-h" onclick="mwSort('${c}')"><span${id?` id="${id}"`:''}>${l}</span>${k===c?`<i aria-hidden="true">${dir>0?'▲':'▼'}</i>`:''}</button></th>`;
  // ★ 2026-11-30：有官方明細時顯示具體類別＋期間（滑過看原因），沒有明細才退回舊的籠統標籤
  const tags=r=>`${r.signal?`<span class="sig-badge ${esc2(r.signal.direction)}">${r.signal.direction==='buy'?'做多':'做空'} ${esc2(r.signal.score)}</span>`:''}${wlxFlagTags(r)||(r.flags||[]).map(f=>`<span class="pill warn">${esc2(f)}</span>`).join('')}${wlxBadge(r.code)}`;
  const big=(v,cls,sm)=>`<b class="${cls||''}">${v}</b>${sm?`<small>${sm}</small>`:''}`,sg=(v,n)=>v==null?'—':v5S(v,n);
  /* 12/29 籌碼：連續買賣天數；某一檔的資料日和多數不同時，才在數字下標日期 */
  const stk=n=>n==null||Math.abs(n)<2?'':`連${n>0?'買':'賣'} ${Math.abs(n)} 日`,mode=f=>{const c={};d.items.forEach(r=>{const x=r[f];if(x)c[x]=(c[x]||0)+1;});return Object.keys(c).sort((a,b)=>c[b]-c[a]||(a<b?1:-1))[0]||'';},iD=mode('inst_date'),mD=mode('mg_date'),odd=(x,m)=>x&&x!==m?x6Md(x):'';
  const COLS={
    trend:[['spark','近 20 日',r=>wlxSpark(r),'sp'],['ma20_gap','距 20 日線',r=>big(v5SP(r.ma20_gap,1),v5C(r.ma20_gap),wlMaD(r))],
           ['pos52','52 週位置',r=>r.pos52!=null?`<span class="wlx-pos" title="${wl52Lb(r)}（${r.spark_adj===false?'未還原':'還原'}價）${_fmtN(r.lo52,2)}～${_fmtN(r.hi52,2)}"><i style="left:${Math.max(0,Math.min(100,r.pos52))}%"></i></span> ${_fmtN(r.pos52,0)}%${wl52(r)?'':`<small>${wl52Lb(r)}</small>`}`:'—'],
           ['vol_ratio','量比 5 日',r=>r.vol_ratio!=null?_fmtN(r.vol_ratio,1)+' 倍'+(r.vol_prev?'<small>前一日</small>':''):'—'],['rsi14','RSI',r=>r.rsi14!=null?_fmtN(r.rsi14,1):'—']],
    basic:[['rev_yoy','營收年增',r=>big(v5SP(r.rev_yoy,1),v5C(r.rev_yoy),r.rev_period?+r.rev_period.slice(5)+' 月':'')],['eps_ytd','每股盈餘',r=>big(v5F(r.eps_ytd,2).replace('-','−'),r.eps_ytd<0?'down':'',r.eps_period?wlQ(r.eps_period):'')],['pe','本益比',r=>big(r.pe!=null?_fmtN(r.pe,2):'—')],['yield_pct','殖利率',r=>big(v5FP(r.yield_pct,2),'',r.yield_pct===0?'未配息':r.yield_pct>V5_YCAP?'<span title="官方數字，但高得不尋常，核對前不列入排名">待核對</span>':'')],['pb','淨值比',r=>big(r.pb!=null?_fmtN(r.pb,2):'—')],['nx_d','下一件事',r=>wlNext(r),'nx']],
    chips:[['inst_foreign','外資（張）',r=>big(sg(r.inst_foreign),v5C(r.inst_foreign),stk(r.f_streak))],['inst_trust','投信（張）',r=>big(sg(r.inst_trust),v5C(r.inst_trust),stk(r.t_streak))],['inst_total','合計（張）',r=>big(sg(r.inst_total),v5C(r.inst_total),odd(r.inst_date,iD))],['mg_chg','融資增減（張）',r=>big(sg(r.mg_chg),v5C(r.mg_chg),r.mg_bal==null?'':(odd(r.mg_date,mD)+' 餘額 '+_fmtN(r.mg_bal)).trim())]]};
  // ★ 2026-11-11 P3-B 行情更新底色提示（§4）：僅當報價「確有新值」才 flash；reduce-motion 時 keyframes 被全域關閉開關停用。
  const _pp=window._mwPrevPx||{},fl=r=>{const p=_pp[r.code];return (p!=null&&r.price!=null&&r.price!==p)?(r.price>p?' ts-flash-up':' ts-flash-down'):'';};
  const live=d.items.some(r=>r.live),day=rows.reduce((a,r)=>ovIso(r.quote_date)>a?ovIso(r.quote_date):a,''),same=!!(S0&&!live&&v5Num(S0.taiex_pct)!=null&&ovIso(S0.date)===day);
  /* 手機列的次要資訊，依樣式變動 */
  const cardSub=r=>V==='basic'?k==='eps_ytd'&&r.eps_period?`每股盈餘，${wlQ(r.eps_period)}累計`:`${k==='rev_yoy'&&r.rev_period?+r.rev_period.slice(5)+' 月營收年增':'營收年增 '+v5SP(r.rev_yoy,1)}　${r.next_event?wlNext(r).replace(/<[^>]+>/g,' ').replace(/ +/g,' ').replace(/公布 最晚 (\S+)/,' $1 前').trim():'本益比 '+(r.pe!=null?_fmtN(r.pe,2):'—')}`
      :V==='chips'?`${!r.inst_date?'外資':r.inst_date===x7Today()?'外資今日':'外資 '+x6Md(r.inst_date)} ${r.inst_foreign!=null?_sg(r.inst_foreign)+' 張':'—'}${stk(r.f_streak)?'，'+stk(r.f_streak):''}`   /* 稽核 B3：當天 T86 未公布時是前一交易日，不可標今日 */
      :V==='trend'?`${wlMaD(r)}距 20 日線 ${r.ma20_gap!=null?_sg(r.ma20_gap,1)+'%':'—'}　${r.vol_prev?'前一日量比 5 日':'量比 5 日'} ${r.vol_ratio!=null?_fmtN(r.vol_ratio,1)+' 倍':'—'}`:'';
  const AL={rev_yoy:r=>[v5SP(r.rev_yoy,1),v5C(r.rev_yoy)],eps_ytd:r=>[r.eps_ytd==null?'—':v5F(r.eps_ytd,2).replace('-','−')+' 元',r.eps_ytd<0?'down':''],pe:r=>[r.pe==null?'—':_fmtN(r.pe,2)+' 倍',''],pb:r=>[r.pb==null?'—':_fmtN(r.pb,2)+' 倍',''],yield_pct:r=>[v5FP(r.yield_pct,2),''],nx_d:r=>{const e=r.next_event;return [!e?'—':e.end&&(e.kind==='disposal'||e.kind==='margin_stop'&&e.days===0)?'到 '+x6Md(e.end):e.kind==='disposal'?'進行中':x6Md(e.date)||'—',''];},
    ma20_gap:r=>[v5SP(r.ma20_gap,1),v5C(r.ma20_gap)],pos52:r=>[v5FP(r.pos52,0),''],vol_ratio:r=>[r.vol_ratio==null?'—':_fmtN(r.vol_ratio,1)+' 倍',''],rsi14:r=>[r.rsi14==null?'—':_fmtN(r.rsi14,1),''],inst_foreign:r=>[sg(r.inst_foreign),v5C(r.inst_foreign)],inst_trust:r=>[sg(r.inst_trust),v5C(r.inst_trust)],inst_total:r=>[sg(r.inst_total),v5C(r.inst_total)],mg_chg:r=>[sg(r.mg_chg)+(r.mg_chg!=null?' 張':''),v5C(r.mg_chg)]};
  const alt=r=>V!=='quote'&&AL[k]?AL[k](r):k==='pct60'?[v5SP(r.pct60,2),v5C(r.pct60)]:k==='vol_x'?[r.vol_x!=null?v5F(r.vol_x,2)+' 倍':'—','']:k==='inst3'?[r.ix?sg(r.inst3,1)+' 億':sg(r.inst3,0)+' 張',v5C(r.inst3)]:[v5SP(r.change_pct,2),v5C(r.change_pct)];   /* 手機第二行：跟著排序欄 */
  const ncol=V==='quote'?(S?8:5):4+COLS[V].length;
  /* 編輯中：移到或加到其他清單（只有一個清單時沒有可選的） */
  const og=d.groups.filter(g=>g.name!==d.grp),mvo=og.length?[['m','移到'],['a','加到']].map(([p,l])=>`<optgroup label="${l}">${og.map(g=>`<option value="${p}:${escA(g.name)}">${l}「${esc2(g.name)}」</option>`).join('')}</optgroup>`).join(''):'';
  const act=r=>`<td class="ac"><span class="mw-bell" role="button" tabindex="0" title="到價提醒" aria-label="到價提醒" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click();}" onclick="event.stopPropagation();mwAlertOpen('${jsA(r.code)}',${jsT(r.name||'')},${r.price!=null?r.price:"''"},'${r.live?'live':jsA(r.quote_date||'')}')">${MW_BELL}</span>${_mw.edit&&mvo?`<select class="wt-mv" aria-label="把 ${escA(r.name||r.code)} 移到或加到其他清單" onclick="event.stopPropagation()" onkeydown="event.stopPropagation()" onchange="mwMove(this.value,'${jsA(r.code)}');this.value=''"><option value="" hidden>移動</option>${mvo}</select>`:''}${_mw.edit?`<button type="button" class="wt-rm" onclick="event.stopPropagation();mwRemove('${jsA(r.code)}')">移除</button>`:''}</td>`;
  const q=r=>{const x=r.x,c=x.closes||[],n=(S||{}).taiex?S.taiex.length:0,part=x.have!=null&&x.have<n;
    return !S?`<td class="vo">${big(r.volume_lots!=null?_fmtN(r.volume_lots)+' 張':'—')}</td>`:`<td class="tr"><span class="wt-tr">${wlRel(c,S.taiex)||'<small>走勢資料累積中</small>'}</span></td>
      <td class="sn" data-c="${esc2(r.code)}">${big(v5SP(r.pct60,2),v5C(r.pct60),part&&x.since?`${ovSd(x.since)} 起才有資料`:r.pct60!=null&&x.pct60_ex!==false?'未還原除權息':'')}</td>
      <td class="vo"><span>${big(r.vol_x!=null?v5F(r.vol_x,2)+' 倍':'—','',r.volume_lots!=null?_fmtN(r.volume_lots)+' 張':'')}</span></td>
      <td class="iv">${wlInst(x.inst)}<span>${big(sg(r.inst3,0)+(r.inst3!=null?' 張':''),v5C(r.inst3),x.inst_date&&ovIso(x.inst_date)!==ovIso(S.date)?ovSd(x.inst_date):'')}</span></td>`;};
  const line=r=>{const a=alt(r),o=_wlx.row===r.code;return `<tr class="${o?'wlx-open':''}" onclick="wlxRow('${jsA(esc2(r.code))}')" tabindex="0" onkeydown="rowKey(event)" aria-expanded="${o}"><td class="nm"><div class="wt-n"><span class="t"><b>${esc2(r.name||r.code)}</b><span class="tg"><small>${esc2(r.code)}${r.market==='OTC'?' 上櫃':''}</small>${tags(r)}</span><small class="su">${cardSub(r)}</small></span></div></td>
      <td class="px${fl(r)}">${big(r.price!=null?_fmtN(r.price,2):'—','',day&&r.quote_date&&ovIso(r.quote_date)!==day?ovSd(r.quote_date):'')}<b class="mv ${a[1]}">${a[0]}</b></td>
      <td class="ch">${big(v5SP(r.change_pct,2),v5C(r.change_pct),r.change!=null?mwArrow(r.change)+' '+_fmtN(Math.abs(r.change),2):'')}</td>
      ${V==='quote'?q(r):COLS[V].map(c=>`<td class="x ${c[3]||''}">${c[2](r)}</td>`).join('')}${act(r)}</tr>${o?`<tr class="wlx-det"><td colspan="${ncol}">${wlxDetail(r)}</td></tr>`:''}`;};
  let body=rows.map(line);
  if(S&&rows.length>1){const T=S.taiex||[],mi=S.market_inst||{},ix={ix:1,change_pct:v5Num(S.taiex_pct),pct60:wlPct(T,0),vol_x:v5Num(S.taiex_turnover_x),inst3:v5Num(mi.last_amt)};
    const z=k==='inst3'?0:ix[k],L=WL_IX[k],use=L&&z!=null&&(k!=='change_pct'||same),n=use?rows.filter(r=>r[k]!=null&&(dir<0?r[k]>z:r[k]<z)).length:0,a=alt(ix);
    body.splice(use?n:0,0,`<tr class="ix"><td class="nm"><div class="wt-n"><span class="t"><b>加權指數</b><small>${use?(n?`以上 ${n} 檔${L[dir<0?0:1]}`:`沒有${L[dir<0?0:1]}的股票`):'對照'}</small></span></div></td><td class="px">${big(v5F(T[T.length-1],2),'',ovIso(S.date)!==day?ovSd(S.date):'')}<b class="mv ${a[1]}">${a[0]}</b></td><td class="ch">${big(v5SP(ix.change_pct,2),v5C(ix.change_pct))}</td>
      <td class="tr"><span class="wt-tr">${wlRel(null,T)}</span></td><td class="sn" data-c="IX">${big(v5SP(ix.pct60,2),v5C(ix.pct60))}</td><td class="vo"><span>${big(ix.vol_x!=null?v5F(ix.vol_x,2)+' 倍':'—','','成交金額')}</span></td><td class="iv">${wlInst(mi.lots)}<span>${big(sg(ix.inst3,1)+(ix.inst3!=null?' 億':''),v5C(ix.inst3),mi.last_date&&ovIso(mi.last_date)!==ovIso(S.date)?ovSd(mi.last_date):'')}</span></td><td class="ac"></td></tr>`);}
  const D60=(S||{}).dates||[],ax=D60.map((x,i)=>i&&String(x).slice(5,7)!==String(D60[i-1]).slice(5,7)&&i>5&&i<D60.length-3?`<span style="left:${(i/(D60.length-1)*100).toFixed(1)}%">${+String(x).slice(5,7)} 月</span>`:'').join('');
  const head=th('name','股票','nm')+th('price',live?'成交價':'收盤','px')+th('change_pct','漲跌幅','ch')+(V==='quote'?S?`<th scope="col" class="tr"><div class="wt-ax"><span class="wt-dt"></span>${ax}</div></th>`+th('pct60',D60.length?ovSd(D60[0])+' 至今':'60 日','sn','wt-h60')+th('vol_x','成交量比平常','vo')+th('inst3','三大法人','iv'):th('volume_lots','成交量','vo'):COLS[V].map(c=>th(c[0],c[1],'x '+(c[3]||''))).join(''))+'<th class="ac"></th>';
  const tabs=d.groups.map(g=>`<button class="mw-tab${g.name===d.grp?' on':''}" aria-pressed="${g.name===d.grp}" data-g="${escA(g.name)}" onclick="mwGroup(this.dataset.g)">${esc2(g.name)}<small>${g.count}</small></button>`).join('');
  const ng=_mw.newg?`<div class="wl-ng"><input id="mw-gn" maxlength="12" placeholder="新清單名稱（最多 12 字）" onkeydown="if(event.key==='Enter')mwNewGroup(true);else if(event.key==='Escape'){_mw.newg=false;mwDraw();}"><button class="btn primary" onclick="mwNewGroup(true)">建立</button><button class="btn" onclick="_mw.newg=false;mwDraw()">取消</button></div>`:'';
  const sorts=[['code','代號'],['name','名稱'],['price','價格'],['change_pct','漲跌幅'],['volume_lots','成交量（張）']].concat(V==='quote'?S?[['pct60',((S.dates||[])[0]?ovSd(S.dates[0])+' 至今':'60 日')+'漲跌'],['vol_x','成交量比平常'],['inst3','三大法人']]:[]:COLS[V].filter(c=>c[0]!=='spark').map(c=>[c[0],c[1]]))
      .map(o=>`<option value="${o[0]}"${k===o[0]?' selected':''}>${o[1]}</option>`).join('');
  const bar=d.items.length?`<div class="mw-toolbar"><div class="mw-segs" role="group" aria-label="欄位">${Object.entries(MW_VIEWS).map(([v,l])=>`<button class="mw-seg${V===v?' on':''}" aria-pressed="${V===v}" onclick="mwView('${v}')">${l}</button>`).join('')}</div>
      <label class="mw-sortsel"><select aria-label="排序欄位" onchange="mwSortSel(this.value)">${sorts}</select><button type="button" class="mw-dir" aria-label="現在${dir>0?'由低到高':'由高到低'}，按一下反過來" onclick="mwSortDir()">${dir>0?'↑':'↓'}</button></label>${wlxSummary(d.items)}<button type="button" class="wl-edit" aria-pressed="${!!_mw.edit}" onclick="mwEdit()">${_mw.edit?'完成':'編輯'}</button></div>`:'';
  /* 估值的資料日：上市、上櫃分開抓，可能不同天 */
  const wlVd=L=>{const m={};L.forEach(r=>{const x=ovIso(r.val_date);if(x){const k=r.market==='OTC'?'上櫃':'上市';if(!m[k]||x>m[k])m[k]=x;}});const v=Object.values(m);return !v.length?'':v.every(x=>x===v[0])?`（${x6Md(v[0])}）`:`（${Object.entries(m).map(([k,x])=>k+' '+x6Md(x)).join('、')}）`;};
  const ed=(_mw.data.items||[]).find(r=>r.inst_date),nt=[];
  if(V==='quote'&&S)nt.push(`走勢為近 ${D60.length-1} 個交易日漲跌幅：粗線個股、細線加權指數，紅色區段領先大盤、綠色區段落後，各列刻度獨立。${html9Mouse()?'指到走勢的哪一天，就改從那天起算。':''}`,'成交量比平常：和前 20 個交易日平均比；加權指數用上市成交金額。<span class="wt-ni">三大法人的小柱是近 20 個交易日，上櫃目前只有最新一天。</span><span class="wt-nx">三大法人是最新一個交易日的買賣超合計。</span>');
  else if(rows.length&&V==='quote'&&_mw.ser&&_mw.ser.ok===false)nt.push('近 60 日走勢與法人資料準備中，稍後自動補上。');
  if(V==='chips'){nt.push(iD?`法人是 ${x6Md(iD)}${iD===x7Today()?'（今日）':''} 三大法人買賣超（上市證交所、上櫃櫃買中心；當天公布前顯示前一個交易日）。連續天數從那一天往前數，中間缺資料就停。`:'法人資料暫時無法讀取，不是 0。');if(mD)nt.push(`融資是 ${x6Md(mD)} 餘額與較前一交易日的增減。`);}
  if(V==='basic')nt.push('營收年增是最新一個月和去年同月比；每股盈餘是當年到那一季的累計，不是單季。過了公布期限還沒有新一期資料的留空。',`本益比、殖利率、淨值比是官方每日收盤後的估值${wlVd(rows)}。`+'下一件事包含除權息、處置期間、停資停券（上市）與月營收公布期限。');
  if(S&&S.limits_note)nt.push(esc2(S.limits_note));
  nt.push(`${rows.length?`共 ${rows.length} 檔。${live?'價格為證交所官方即時快照（約 5 分鐘更新）':'價格為最近一個交易日收盤'}，每 60 秒自動更新${_mw.at?'，最後成功更新 '+_mw.at.toLocaleTimeString('zh-TW',{hour12:false,timeZone:'Asia/Taipei'}):''}。`:''}每個清單上限 100 檔，各裝置同步。${d.groups.length>1?`<a href="#" class="wt-del" onclick="mwDelGroup();return false">${_mw.delArm?'再按一次確定刪除「'+esc2(d.grp)+'」':'刪除此清單'}</a>`:''}`);
  el.innerHTML=`<div class="wl-bar"><div class="mw-tabs" role="group" aria-label="清單">${tabs}<button class="mw-tab add" onclick="mwNewGroup()">＋ 新清單</button></div><div class="wt-acts">${d.items.length?`<button type="button" class="wt-add" aria-label="加入股票" aria-expanded="${!!_mw.add}" aria-controls="wt-find" onclick="mwAddOpen()">＋ 加入<span>股票</span></button>`:''}</div></div>${ng}
    <div id="wt-find"${_mw.add?'':' hidden'}><div class="wl-search${typed?' has':''}"><svg width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="7" cy="7" r="5"/><path d="M11 11l4 4"/></svg><input id="mw-in" aria-label="搜尋代號或名稱，加入自選股" type="search" inputmode="search" enterkeyhint="search" placeholder="代號或名稱，加入「${escA(d.grp)}」" autocomplete="off" autocapitalize="off" spellcheck="false" oninput="mwSearch()" onpaste="mwPaste(event)" onfocus="mwOpen(true)" onkeydown="if(event.isComposing||event.keyCode===229)return;if(event.key==='Enter')mwEnter();else if(event.key==='Escape')mwAddOpen()" value="${escA(typed)}"><button class="wl-clr" aria-label="清除" onclick="mwClear()">×</button></div>
    <div id="mw-res" onmousedown="event.preventDefault()"></div></div>
    ${d.items.length?mwNote(d):''}${bar}
    ${rows.length?`<table class="mp-t wt-t v-${V}${S?' sr':''}${_mw.edit?' ed':''}" onpointermove="wlAt(event)" onpointerleave="wlAt(null)"><thead><tr>${head}</tr></thead><tbody>${body.join('')}</tbody></table>`
      :'<div class="empty"><div class="empty-label">這個清單還是空的</div>在上面搜尋代號或名稱，點「加入」就會出現在這裡。</div>'}
    <div class="wl-foot">${nt.map(x=>`<p>${x}</p>`).join('')}</div>`;   /* #24：「登出所有裝置」只放在帳號選單 */
  _mw.at60=0;
  const u=rows.filter(r=>r.change_pct>0).length,n=rows.filter(r=>r.change_pct<0).length,win=same?rows.filter(r=>r.change_pct!=null&&ovIso(r.quote_date)===day&&r.change_pct>v5Num(S0.taiex_pct)).length:null;
  pgSay('watchlist',rows.length&&day?hdK(`${ovWd(day)}${live?'盤中':'收盤'}`,[['上漲',u,'up','/ '+rows.length+' 檔'],['下跌',n,'down','/ '+rows.length+' 檔'],win!=null&&['領先大盤',win,'','/ '+rows.length+' 檔']]):'');
  const ni=document.getElementById('mw-in');
  if(ni&&had){ni.focus();try{ni.setSelectionRange(ni.value.length,ni.value.length);}catch(e){}}
  if(_mw.newg){const g=document.getElementById('mw-gn');if(g&&!keep)g.focus();}
  // P3-B：更新報價快照供下次重繪比較（只存真實 price，null 不覆蓋以免下次誤判為變動）
  {const m={};rows.forEach(r=>{if(r.price!=null)m[r.code]=r.price;});window._mwPrevPx=m;}
  mwRenderRes();
  try{wlxSigDraw();}catch(e){}
  try{if(_wlx.news)wlxNewsDraw();}catch(e){}
}
const wlQ=p=>{const q={1:'第 1 季',2:'上半年',3:'前 3 季',4:'全年'}[p.slice(-1)];return q?(p.slice(0,4)===x7Today().slice(0,4)?'':p.slice(0,4)+' ')+q:p;};   /* 季報是當年累計；不是今年的要寫年度 */
function wlNext(r){const e=r.next_event,N={exdiv:'除權息',disposal:'處置',attention:'注意',revenue_due:'營收公布',margin_stop:'停資停券'},on=e&&e.end&&(e.kind==='disposal'||e.kind==='margin_stop'&&e.days===0);
  if(!e){const u=(r.event_unavailable||[]).filter(x=>x!=='重大訊息');return u.length?`<span title="${escA(u.join('、'))} 本次無法讀取">無法讀取</span>`:'—';}
  const nm=e.kind==='exdiv'?String(e.text||'').split('，')[0]||N.exdiv:N[e.kind]||'事件';
  return `<b>${esc2(nm)}</b><small title="${escA(e.text||'')}">${on?'到 '+x6Md(e.end):e.kind==='disposal'?'進行中':(e.kind==='revenue_due'?'最晚 ':'')+x6Md(e.date)}</small>`;}
const html9Mouse=()=>!!(window.matchMedia&&matchMedia('(hover:hover)').matches);
/* 「加入股票」：平常收起，按了才出現搜尋框 */
function mwAddOpen(){_mw.add=!_mw.add;if(!_mw.add)_mw.open=false;const f=document.getElementById('wt-find'),b=document.querySelector('.wt-add');if(f)f.hidden=!_mw.add;if(b)b.setAttribute('aria-expanded',String(_mw.add));
  if(_mw.add){const i=document.getElementById('mw-in');if(i)i.focus();}else{mwRenderRes();if(b)b.focus();}}
