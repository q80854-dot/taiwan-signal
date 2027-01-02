/*lazy:start stk*/
/* 2026-12-27 個股研究：重做的卡片（法人堆疊、營收、獲利拆解、估值位置、重點整理、事件與公告、期間報酬、同業比較）。只改呈現，評分與檢查規則仍在 35b。 */
const RS_IN=[['foreign','外資','var(--acc)'],['trust','投信','var(--amber)'],['dealer','自營','var(--kl-c5)']];
/* 法人買賣超：最近 n 個交易日。交易日曆上有、卻沒有資料的日子留空，不補 0 */
function rsFlowDays(IV,n){const D=IV.days,by=new Map(D.map(x=>[String(x.date).slice(0,10),x])),td=(_v5.d||{}).trading_days,ks=[...by.keys()];if(!ks.length)return [];
  const last=ks[ks.length-1],a=Array.isArray(td)?td.filter(x=>x>=ks[0]&&x<=last):[];
  return [...new Set([...ks,...a])].sort().slice(-n).map(d=>by.get(d)||{date:d,miss:1});}
/* 收盤價，和技術線圖同一份日線；是否還原依後端 adjusted 標示 */
const rsPxN=()=>(((_v5.d||{}).ohlcv||{}).adjusted===false?'未還原':'還原')+'收盤價';
function rsClose(){const o=(_v5.d||{}).ohlcv||{},m=new Map();(o.dates||[]).forEach((x,i)=>{const c=v5Num((o.closes||[])[i]);if(c!=null&&c>0)m.set(String(x).slice(0,10),c);});return m;}
/* 一句話：連幾天買賣；合計張數只在明細剛好是這幾個連續交易日時才寫。只有一天就看和前一個交易日是否反向（中間缺日就不比） */
function rsFlowSay(IV){const D=IV.days,z=D[D.length-1],y=D[D.length-2];
  const one=([k,n])=>{const s=(IV.streak||{})[k]||0,v=v5Num(z[k]),u=y?v5Num(y[k]):null;if(v==null)return `${n} —`;if(v===0)return `${n} 該日持平`;
    if(Math.abs(s)>1){const a=D.slice(-Math.abs(s)).map(x=>v5Num(x[k])),t=IV.cont(Math.abs(s))&&a.every(x=>x!=null)?a.reduce((p,x)=>p+x,0):null;return `${n} <b class="${v5C(s)}">連 ${Math.abs(s)} ${s>0?'買':'賣'}</b>${t==null?'':`（${v5S(t)} 張）`}`;}
    return `${n} <b class="${v5C(v)}">${u!=null&&u!==0&&(u>0)!==(v>0)&&IV.cont(2)?(v>0?'賣轉買':'買轉賣'):v>0?'買超':'賣超'}</b>（${v5S(v)} 張）`;};
  const t=v5Num((IV.sum20||{}).total);return RS_IN.slice(0,2).map(one).join('　')+(t==null?'':`　近 20 日三大法人合計 <b class="${v5C(t)}">${v5S(t)}</b> 張`);}
function rsFlowChart(D,off,h){const S=RS_IN.filter(x=>!off[x[0]]),C=rsClose(),px=D.map(x=>C.get(x.date)??null),hasP=px.filter(v=>v!=null).length>1,L=D[D.length-1];
  return rmStack({n:D.length,xl:i=>v5Md(D[i].date),bars:S.map(([k,,c])=>({v:D.map(x=>v5Num(x[k])),c})),
    rd:i=>{const x=D[i];return `<b>${v5Md(x.date)}</b>`+(x.miss?'<span>這天沒有法人資料</span>':S.map(([k,n,c])=>`<span class="rm-k">${rmDot(c)}${n} <b class="${v5C(x[k])}">${v5S(x[k])}</b></span>`).join(''))+(hasP?`<span>收盤 <b>${v5F(px[i])}</b></span>`:'');},
    aria:`近 ${D.length} 個交易日三大法人買賣超（張）${hasP?'與收盤價':''}，最新 ${v5Md(L.date)}`},h,hasP?{h:56,lines:[{v:px,c:'var(--ink)'}]}:null);}
/* 兩張法人卡共用：資料日期、這檔落後市場最新日、沿用前次 */
function rsFlowMt(IV){const m=String(((_v5.d||{}).inst||{}).latest_market_date||'').slice(0,10),ch=(_v5.fm||{}).chips||{};
  return `單位：張　資料到 ${v5Md(IV.latest)}${m>IV.latest?`（落後，市場已到 ${v5Md(m)}）`:''}${ch.stale&&(ch.days||[]).length?'　部分沿用前次取得的資料'+v5Stale(ch).replace('　沿用前次取得',''):''}`;}
const rsSet=(k,v)=>{_v5[k]=v;v5Draw();};
/* 重畫前記住鍵盤焦點、小圖選到的那一期與展開的明細，畫完放回去（背景資料回來也會重畫）。
   卡片用標題認、展開區用文字（去掉數字）認、按鈕用事件內容認；換分頁或換股票就不沿用。AI 整理那塊是同一個節點搬回來，只補焦點 */
function rsUiKeep(el,key){const same=el._ui===key;el._ui=key;if(!same)return ()=>{};
  const box=x=>x.closest('.o-card')||el,nm=c=>{const h=c!==el&&c.querySelector('h2');return h?h.firstChild.textContent:'';},find=n=>n?[...el.querySelectorAll('.o-card')].find(c=>nm(c)===n):el;
  const dk=d=>nm(box(d))+'|'+(d.dataset.k||(d.querySelector('summary')||{textContent:''}).textContent.replace(/\d+/g,''));
  const sg=x=>x.id||x.getAttribute('onclick')||x.getAttribute('href')||(x.tagName==='SUMMARY'?dk(x.parentElement):x.tagName+'.'+x.getAttribute('class')),like=(c,g)=>[...c.querySelectorAll('button,a,summary,select,input,[tabindex]')].filter(x=>sg(x)===g);
  const op=new Map([...el.querySelectorAll('details')].map(d=>[dk(d),d.open])),a=document.activeElement,f=a&&a!==el&&el.contains(a)?{n:nm(box(a)),g:sg(a)}:null;
  if(f){f.i=like(box(a),f.g).indexOf(a);const h=a.closest('.rm');if(h&&h._i!=null)f.b=h._o.n-1-h._i;}
  return ()=>{el.querySelectorAll('details').forEach(d=>{const o=op.get(dk(d));if(o!=null&&d.open!==o)d.open=o;});if(!f)return;
    let e=a;if(!a.isConnected){const c=find(f.n),L=c?like(c,f.g):[];e=L[f.i]||L[0];}
    if(e&&e!==document.activeElement)e.focus({preventScroll:true});
    const h=e&&f.b!=null&&e.closest('.rm');if(h&&h._o)rmPick(h,h._o.n-1-f.b);};}
const rmDot=c=>`<i style="background:${c}"></i>`;
function rsFlowTog(k){const o=Object.assign({},_v5.cfOff);o[k]=!o[k];if(RS_IN.every(x=>o[x[0]]))return;_v5.cfOff=o;v5Draw();}
function rsHold(fm){const d=_v5.d||{},fh=(fm&&fm.foreign_hold)||{},x=d.foreign_holding||{};   /* 外資持股：逐日資料優先，沒有才用官方最新一期 */
  if(fh.latest&&v5Num(fh.latest.ratio)!=null)return {r:fh.latest.ratio,d:String(fh.date||'').slice(5).replace('-','/'),c:v5Num(fh.chg5)};
  if(v5Num(x.ratio)!=null&&x.source!=='finmind')return {r:x.ratio,d:v5Wd(x.date),c:null};return {r:null,d:'',c:null};}
function rsFlowC(){const fm=_v5.fm,IV=v5Inst(),n=_v5.cfN===60?60:20,D=rsFlowDays(IV,n),off=_v5.cfOff||{},z=IV.days[IV.days.length-1],s20=IV.sum20||{},H=rsHold(fm);
  const hold=`<div class="o-stat">外資持股${H.d?`（${H.d}）`:''}<b>${v5FP(H.r,2)}${H.c!=null?` <small class="${v5C(H.c)}" title="近 5 日變化（百分點）">${v5S(H.c,2)}</small>`:''}</b></div>`;
  if(!z)return v5Card('o-c12','三大法人買賣超','',v5Empty('沒有法人資料','目前沒有這檔的三大法人買賣超資料（部分上櫃股票不在來源內，或今日尚未公布）。')+(H.r!=null?`<div class="o-inset rs-g4">${hold}</div>`:''));
  const mt=rsFlowMt(IV);
  if(D.length<2)return v5Card('o-c12','三大法人買賣超',mt,`<div class="rs-col"><div class="o-inset rs-g4">${RS_IN.map(([k,nm])=>`<div class="o-stat">${nm}<b class="${v5C(z[k])}">${v5S(z[k])}</b></div>`).join('')}${hold}</div><div class="o-lbl">${(_v5.d.ticker||'').includes('.TWO')&&fm&&fm.public_only?'櫃買中心每次只公布最新一日，本站逐日存下來，存滿兩日就會畫圖。':'目前只有一個交易日的資料，兩日以上才畫圖。'}</div></div>`);
  const miss=v=>`<b style="font-size:12px;font-weight:400;color:var(--t3)">${v}</b>`,why=IV.days.length<20?`只有 ${IV.days.length} 日資料`:'資料不連續';
  const row=x=>`<tr><td class="o-mono">${v5Md(x.date)}</td>${['foreign','trust','dealer','total'].map(k=>`<td class="${v5C(x[k])}">${v5S(x[k])}</td>`).join('')}</tr>`;
  return v5Card('o-c12','三大法人買賣超',mt,`<div class="rs-col"><p class="rs-say">${rsFlowSay(IV)}</p>
    <div class="rm-lg" role="group" aria-label="顯示哪些法人">${RS_IN.map(([k,nm,c])=>`<button type="button" aria-pressed="${!off[k]}" onclick="rsFlowTog('${k}')"><span class="rm-k">${rmDot(c)}${nm}</span></button>`).join('')}</div>
    ${rsFlowChart(D,off,170)}
    <div class="o-lbl">柱在零線上是買超、線下是賣超；上方細線是${rsPxN()}。${D.some(x=>x.miss)?`其中 ${D.filter(x=>x.miss).length} 個交易日沒有法人資料，留空。`:''}${D.length<n?`目前只有 ${D.length} 個交易日。`:''}</div>
    <div class="o-inset rs-g4">${RS_IN.map(([k,nm])=>`<div class="o-stat">${nm} 20 日合計${s20.n&&s20[k]!=null?`<b class="${v5C(s20[k])}">${v5S(s20[k])}</b>`:miss(why)}</div>`).join('')}${hold}</div>
    <details class="r-more"><summary>看每日明細（${D.filter(x=>!x.miss).length} 日）</summary><div class="x-sc"><table class="r-t"><thead><tr><th>日期</th><th>外資</th><th>投信</th><th>自營</th><th>合計</th></tr></thead><tbody>${D.filter(x=>!x.miss).reverse().map(row).join('')}</tbody></table></div></details></div>`,
    `<div class="o-tabs" role="group" aria-label="期間">${[20,60].map(k=>`<button type="button" class="tab${k===n?' on':''}" aria-pressed="${k===n}" onclick="rsSet('cfN',${k})">${k} 日</button>`).join('')}</div>`);}
/* 基期是零或負數：官方照樣給百分比，但正負號會誤導（去年負、今年正也寫增加兩百多％），改成不計並寫明原因 */
function rsRevPct(m){const z=v=>v5Num(v)!=null&&v5Num(v)<=0,a=z(m.revenue_ly),b=z(m.revenue_pm),c=z(m.cum_revenue_ly);
  return {yoy:a?null:v5Num(m.yoy_pct),mom:b?null:v5Num(m.mom_pct),cyoy:c?null:v5Num(m.cum_yoy_pct),neg:[a?`去年同月營收 ${v5Yi(v5Num(m.revenue_ly)*1e3)}`:'',b?`上月營收 ${v5Yi(v5Num(m.revenue_pm)*1e3)}`:'',c?`去年同期累計 ${v5Yi(v5Num(m.cum_revenue_ly)*1e3)}`:''].filter(Boolean).join('、')+(a||b||c?'，基期不是正數，不計算增減率。':'')};}
/* ── 營收 ── 金額單位：官方月營收是千元，這裡一律換成元 */
function rsRev(){const d=_v5.d||{},m=d.monthly_revenue||{},rv=((_v5.fm||{}).revenue)||{},x=(rv.months||[]).slice(-1)[0]||{},p=/^(\d{2,3})(\d{2})$/.exec(String(m.period||'')),ym=p?`${+p[1]+1911}-${p[2]}`:null,k=v=>{const n=v5Num(v);return n==null?null:n*1e3;};
  if(ym&&(v5Num(m.revenue)!=null||v5Num(m.yoy_pct)!=null))return {ym,rev:k(m.revenue)??(x.ym===ym?v5Num(x.revenue):null),ly:k(m.revenue_ly),cum:k(m.cum_revenue),...rsRevPct(m)};
  return x.ym?{ym:x.ym,rev:v5Num(x.revenue),ly:null,cum:null,yoy:v5Num(x.yoy),mom:v5Num(x.mom),cyoy:v5Num(rv.ytd_yoy)}:null;}
const rsYm=s=>String(s||'').replace('-','/');
const rsPm=v=>`var(--chart-${v<0?'down':v>0?'up':'muted'})`;   /* 紅綠只用在增減 */
/* 月營收年增率（官方逐期累積）。中間缺月補空格，不把前後兩個月接在一起 */
function rsYoySeries(n){const F=(((_v5.d||{}).fin_series||{}).revenue||[]).filter(x=>/^\d{4}-\d{2}$/.test(String(x.period))),by=new Map(F.map(x=>[x.period,x])),ks=[...by.keys()].sort();if(!ks.length)return [];
  const N=k=>(+k.slice(0,4))*12+(+k.slice(5))-1,a=N(ks[0]),b=N(ks[ks.length-1]),out=[];for(let i=Math.max(a,b-n+1);i<=b;i++){const k=`${Math.floor(i/12)}-${String(i%12+1).padStart(2,'0')}`;out.push(by.get(k)||{period:k,yoy_pct:null,mom_pct:null});}
  /* 最新一期和卡片上方用同一份官方月營收（公司事後更正時，歷史表可能還是舊值） */
  const R=rsRev();return R?out.map(x=>x.period===R.ym?{period:x.period,yoy_pct:R.yoy??x.yoy_pct,mom_pct:R.mom??x.mom_pct}:x):out;}
function rsYoyChart(S,h){return rmBars({n:S.length,xl:i=>S[i].period.slice(2).replace('-','/'),bars:[{v:S.map(x=>v5Num(x.yoy_pct)),c:rsPm}],fy:v=>v5F(v,0).replace('-','−')+'%',
  rd:i=>`<b>${rsYm(S[i].period)}</b><span>年增 <b class="${v5C(S[i].yoy_pct)}">${v5SP(S[i].yoy_pct,1)}</b></span><span>月增 <b class="${v5C(S[i].mom_pct)}">${v5SP(S[i].mom_pct,1)}</b></span>`,
  aria:`近 ${S.length} 個月營收年增率，最新 ${rsYm(S[S.length-1].period)} ${v5SP(S[S.length-1].yoy_pct,1)}`},h);}
const rsFin=()=>!!((_v5.d||{}).fundamental_profile||{}).financial||['bd','fh','basi','ins'].includes(((_v5.d||{}).profitability_quality||{}).industry_type);
function rsRevC(mini){const R=rsRev(),S=rsYoySeries(mini?12:24),has=S.filter(x=>v5Num(x.yoy_pct)!=null).length>1,lk=mini?`<span class="o-lk" onclick="v5Set('tab','fin')">財報</span>`:'';
  if(!R)return mini?v5Card('o-c6','月營收','',`<div class="o-lbl">沒有月營收資料</div>`,lk):'';
  const y=+R.ym.slice(0,4),mo=+R.ym.slice(5),st=(n,v,c)=>`<div class="o-stat">${n}<b class="${c||''}">${v}</b></div>`,mx=Math.max(R.rev||0,R.ly||0),row=(l,v,c)=>`<div class="rs-hb"><span>${l}</span><div><i style="width:${(v/mx*100).toFixed(1)}%;background:${c}"></i></div><b>${v5Yi(v)}</b></div>`;
  const top=`<div class="o-inset rs-g4">${st(`${mo} 月營收`,R.rev==null?'—':v5Yi(R.rev))}${st('單月年增',v5Yp(R.yoy,1),v5C(R.yoy))}${st('單月月增',v5Yp(R.mom,1),v5C(R.mom))}${st(`${mo===1?'1 月':'1～'+mo+' 月'}累計年增`,v5Yp(R.cyoy,1),v5C(R.cyoy))}</div>${R.neg?`<div class="o-lbl">${R.neg}</div>`:''}`;
  const pair=!mini&&R.rev>0&&R.ly>0?`<div><div class="o-lbl" style="margin-bottom:8px">和去年同月比</div>${row(rsYm(`${y-1}-${R.ym.slice(5)}`),R.ly,'var(--chart-muted)')}${row(rsYm(R.ym),R.rev,'var(--acc)')}${R.cum!=null?`<div class="o-lbl" style="margin-top:10px">${y} 年累計 ${v5Yi(R.cum)}${R.cyoy==null?'':`，年增 ${v5SP(R.cyoy,1)}`}</div>`:''}</div>`:'';
  const v=S.map(x=>[v5Num(x.yoy_pct),x.period]).filter(x=>x[0]!=null),hi=v.length&&v.reduce((a,x)=>x[0]>a[0]?x:a),lo=v.length&&v.reduce((a,x)=>x[0]<a[0]?x:a);
  const ch=has?`<div><div class="o-lbl" style="margin-bottom:6px">月營收年增率，近 ${S.length} 個月</div>${rsYoyChart(S,140)}${mini?'':`<div class="o-lbl" style="margin-top:6px">最高 ${v5SP(hi[0],1)}（${rsYm(hi[1])}）　最低 ${v5SP(lo[0],1)}（${rsYm(lo[1])}）</div>`}</div>`:`<div class="o-lbl">年增率歷史從本站開始累積，目前只有 ${v.length} 個月，兩個月以上才畫圖。</div>`;
  const full=mini?'':rfRevTable(),tb=!mini&&!full&&has?`<details class="r-more"><summary>看每月明細（${v.length} 個月）</summary><div class="x-sc"><table class="r-t"><thead><tr><th>月份</th><th>單月年增</th><th>單月月增</th></tr></thead><tbody>${S.slice().reverse().filter(x=>v5Num(x.yoy_pct)!=null).map(x=>`<tr><td class="o-mono">${rsYm(x.period)}</td><td class="${v5C(x.yoy_pct)}">${v5SP(x.yoy_pct,1)}</td><td class="${v5C(x.mom_pct)}">${v5SP(x.mom_pct,1)}</td></tr>`).join('')}</tbody></table></div></details>`:'';
  const fm=_v5.fm||{},rv=fm.revenue||{},nt=!mini&&rv.fallback==='official'&&!fm.public_only?'<div class="o-lbl">每月營收金額的歷史這次取不到，先顯示官方最新一個月；重新整理會重新載入。</div>':'';
  return v5Card(mini?'o-c6':'o-c12','月營收',`${rsYm(R.ym)}　官方每月公布`,`<div class="rs-col">${top}${pair&&has?`<div class="rs-2">${pair}${ch}</div>`:pair+ch}${rsFin()?'<div class="o-lbl">金融業的營收含投資損益，波動大，評分不採計。</div>':''}${nt}${full?`<div class="rf-2">${full}${rfYearTable()}</div>`:tb}</div>`,lk);}
/* 單季毛利率與營業利益率（官方逐期累積） */
function rsMarC(cls){const pre=['fh','basi'].includes(((_v5.d||{}).profitability_quality||{}).industry_type),om=pre?'稅前淨利率':'營業利益率';
  const Q=(((_v5.d||{}).fin_series||{}).margin||[]).map(x=>{const m=/^(\d{2,3})Q([1-4])$/.exec(String(x.period));return m?{k:(+m[1]+1911)*4+(+m[2])-1,g:rsFin()?null:v5Num(x.gross_margin_pct),o:v5Num(x.operating_margin_pct)}:null;}).filter(x=>x&&(x.g!=null||x.o!=null)).sort((a,b)=>a.k-b.k);
  if(!Q.length)return '';const by=new Map(Q.map(x=>[x.k,x])),S=[];for(let k=Q[0].k;k<=Q[Q.length-1].k;k++)S.push(by.get(k)||{k,g:null,o:null});
  const nm=x=>`${Math.floor(x.k/4)}Q${x.k%4+1}`,L=S[S.length-1],hg=Q.some(x=>x.g!=null),c=['var(--acc)','var(--kl-c5)'];
  const tb=`<table class="r-t"><thead><tr><th>季度</th>${hg?'<th>毛利率</th>':''}<th>${om}</th></tr></thead><tbody>${Q.slice().reverse().map(x=>`<tr><td class="o-mono">${nm(x)}</td>${hg?`<td>${v5FP(x.g,1)}</td>`:''}<td>${v5FP(x.o,1)}</td></tr>`).join('')}</tbody></table>`;
  /* 只有兩三季時畫線看不出走勢，直接列數字 */
  const ch=S.length>1&&S.length<4?tb:S.length>1?rmLine({n:S.length,xl:i=>nm(S[i]).slice(2),lines:[...(hg?[{v:S.map(x=>x.g),c:c[0]}]:[]),{v:S.map(x=>x.o),c:c[1],dash:hg?'5 4':''}],fy:v=>v+'%',
    rd:i=>`<b>${nm(S[i])}</b>${hg?rmKey(c[0],`毛利率 <b>${v5FP(S[i].g,1)}</b>`,1):''}${rmKey(c[1],`${om} <b>${v5FP(S[i].o,1)}</b>`,1)}`,aria:`近 ${S.length} 季${hg?'毛利率與':''}${om}，最新 ${nm(L)}`},130)+'<div class="o-lbl" style="margin-top:6px">依區間高低縮放，不是從 0 起算。</div>'
    :`<div class="o-inset rs-g4">${hg?`<div class="o-stat">毛利率<b>${v5FP(L.g,1)}</b></div>`:''}<div class="o-stat">${om}<b>${v5FP(L.o,1)}</b></div></div><div class="o-lbl">目前只累積 1 季，兩季以上才畫圖。</div>`;
  return v5Card(cls||'o-c6','單季獲利率',`單季　${nm(L)}　官方季報逐期累積`,`<div class="rs-col">${ch}${S.length>3?`<details class="r-more"><summary>看每季明細（${Q.length} 季）</summary>${tb}</details>`:''}</div>`);}
/* ── 獲利拆解 ── 營收一路扣到淨利；扣項＝相鄰兩個官方數字相減 */
function rsFallRows(Y){const R=v5Num(Y.revenue),G=v5Num(Y.gross),O=v5Num(Y.op),N=v5Num(Y.net);if(!(R>0)||G==null||O==null||N==null)return null;
  const T=v=>v5Yv(v),p=v=>v5FP(v/R*100,1).replace('-','−'),cut=(n,a,b)=>({n,a,b,t:(b-a>0?'+':'')+T(b-a),p:p(b-a),k:b-a>0?'add':'cut'}),sum=(n,v)=>({n,a:0,b:v,t:T(v),p:p(v),k:'sum'});
  return [sum('營收',R),cut('營業成本',R,G),sum('毛利',G),cut('營業費用及其他',G,O),sum('營業利益',O),cut('業外損益與所得稅',O,N),sum('淨利',N)];}
function rsFallC(mini){const fm=_v5.fm,inc=(fm&&fm.income)||{},lk=mini?`<span class="o-lk" onclick="v5Set('tab','fin')">財報</span>`:'';
  if(!fm)return v5Card('o-c6','獲利拆解','',`<div class="o-lbl">${_v5.fmE?'財報暫時無法讀取。<button type="button" class="btn sm re-b" onclick="v5FmRe()">重新讀取</button>':'財報載入中…'}</div>`,lk);
  const off=inc.fallback==='official'&&inc.ytd,qs=(inc.quarters||[]).filter(x=>v5QEnd(x.date)).slice(-4),qi=Math.min(qs.length-1,Math.max(0,_v5.fq??qs.length-1)),Y=off?inc.ytd:qs[qi];
  if(!Y)return v5Card('o-c6','獲利拆解','',`<div class="o-lbl">${(inc.none&&v5E(inc.none))||'財報暫時無法讀取。'+reBtn}</div>`,lk);
  const qn=x=>`${String(x.date).slice(0,4)} 第 ${Math.ceil(+String(x.date).slice(5,7)/3)} 季`,nq=inc.quarters_in_ytd,per=off?`${String(Y.date).slice(0,4)} 年${nq===4?'全年':nq===1?'第 1 季':nq?`前 ${nq} 季累計`:'今年累計'}`:qn(Y),fr=off?ivFallRows(Y):null,rows=fr||rsFallRows(Y),R=v5Num(Y.revenue),N=v5Num(Y.net),h=R>0&&N!=null?N/R*100:null;
  const pn=v5Num(Y.net_parent),pl=off&&pn!=null&&N!=null&&Math.abs(pn-N)>Math.max(1e6,Math.abs(N)*.005)?`<div class="o-lbl">淨利是合併數字，含子公司其他股東的部分；其中屬於母公司 <b>${v5Yi(pn)}</b>，每股盈餘只用這一筆計算。</div>`:'';
  const say=`<p class="rs-say">EPS <b>${v5Num(Y.eps)==null?'—':v5F(Y.eps,2).replace('-','−')+' 元'}</b>${h==null?'':`　每 100 元${v5E(inc.revenue_label||'營收')}，最後${h<0?'虧損':'留下'} <b class="${h<0?'down':''}">${v5F(Math.abs(h),1)} 元</b>`}</p>`;
  const fp=(_v5.d||{}).fundamental_profile||{},gr=(fp.parts||{})['成長']||{},ny=fp.financial?`<div class="rs-ft"><span>累計淨利年增${gr.period?`（${v5E(gr.period)}，官方季報）`:'（官方季報）'} <b class="${v5C(gr.net_income_yoy)}">${v5SP(gr.net_income_yoy,1)}</b></span></div>${gr.net_income_yoy==null&&fp.growth_note?`<div class="o-lbl">${v5E(fp.growth_note)}</div>`:''}`:'';
  const why=rsFin()?'金融保險業沒有毛利與營業利益，不拆解。':inc.kind==='mim'?'這類公司的官方報表沒有列毛利或營業利益，不拆解。':'官方這一期缺少拆解需要的數字，不畫圖。';
  const body=rows?rmFall(rows)+(mini?'':`<div class="o-lbl">右邊是金額（億元）與占${v5E(inc.revenue_label||'營收')}的比例。${fr?'呆帳提存、保險負債準備、營業費用是官方列出的科目；所得稅由稅前淨利減淨利得出。':'成本、費用、業外與稅由官方數字相減得出。'}${!off?'':fm.public_only?'官方只公布今年累計，沒有單季。':'逐季資料這次取不到，先顯示官方的今年累計；重新整理會重新載入；暫時無法取得歷史時，仍顯示官方資料。'}</div>`)
    :`<div class="o-inset rs-g4">${[[inc.revenue_label||'營業收入',Y.revenue],['營業毛利',Y.gross],['營業利益',Y.op],['稅後淨利',Y.net]].filter(x=>v5Num(x[1])!=null).map(([n,v])=>`<div class="o-stat">${v5E(n)}<b>${v5Yi(v)}</b></div>`).join('')}</div><div class="o-lbl">${why}</div>`;
  return v5Card('o-c6','獲利拆解',`${per}　億元${v5Stale(inc)}`,`<div class="rs-col">${say}${body}${pl}${ny}</div>`,mini?lk:!off&&qs.length>1?`<div class="o-tabs" role="group" aria-label="季別">${qs.map((x,i)=>`<button type="button" class="tab${i===qi?' on':''}" aria-pressed="${i===qi}" onclick="rsSet('fq',${i})">${v5E(v5QEnd(x.date).slice(2,4)+'Q'+Math.ceil(+x.date.slice(5,7)/3))}</button>`).join('')}</div>`:'');}
/* ── 估值在同業的位置 ── 只說位置，不說便宜或貴 */
function rsValC(cls,mini){const d=_v5.d||{},fm=_v5.fm,pz=d.peers||{},val=d.valuation||{},fv=(fm&&fm.valuation)||{},pv=fv.per||{},{pe,yl,pb,date}=rsVal();
  const rk=(a,t)=>Array.isArray(a)&&v5Num(a[0])!=null&&v5Num(a[1])!=null?`第 ${a[0]}／${a[1]} 名（${t}）`:'',blk=(n,v,r,s)=>`<div><div class="rs-vh"><span>${n} <b>${v}</b></span><small>${r}</small></div>${s}</div>`;
  /* 近一年位置：區間、百分位、定位點、日期都用同一份歷史資料；官方這一期沒有本益比（虧損）就不畫 */
  const x=v=>v5F(v,1),p=v=>v5FP(v,1),yr=v5Num(pv.min)!=null&&pv.max>pv.min&&v5Num(pv.cur)!=null&&pe!=null?blk('近一年本益比','',(v5Num(pv.pctile)!=null?`第 ${v5F(pv.pctile,0)} 百分位（${v5E(fv.n_days||'—')} 日）`:'')+(fv.date?`${v5Num(pv.pctile)!=null?'　':''}資料到 ${v5Md(fv.date)}`:''),mini?`<div class="o-lbl">區間 ${x(pv.min)}～${x(pv.max)} 倍</div>`:rmStrip([pv.min,null,pv.median,null,pv.max,pv.max],pv.cur,x)):'';
  const A=blk('本益比',pe==null?'—':x(pe)+' 倍',rk(pz.rank_by_pe,'由低到高'),rmStrip(pz.pe_q,pe,x)+(pe==null?'<div class="o-lbl">官方未提供本益比（通常是近四季虧損）。</div>':'')),
    B=blk('殖利率',v5Yld(yl),rk(pz.rank_by_yield,'由高到低'),rmStrip(pz.yield_q,yl,p));
  const no=!pz.pe_q&&!pz.yield_q?`<div class="o-lbl">${pz.sector?`同業有資料的不到 5 檔，不畫位置圖。${rsPmed()!=null?`同業本益比中位 ${x(rsPmed())} 倍。`:''}`:'這檔沒有可比較的同業分類。'}</div>`:'';
  return v5Card(cls||'o-c6','估值在同業的位置',`${pz.sector?v5E(pz.sector)+' '+v5E(pz.n||'—')+' 檔　':''}官方最新一期${date?' '+v5Md(date):''}`,`<div class="rs-col" style="gap:20px">${A}${B}${yr}${mini?'':rfValHist(!!yr)}${no}<div class="o-lbl">股價淨值比 ${v5U(pb,2,'倍')}。${pz.pe_q||pz.yield_q?'色塊是同業中間一半的範圍。':''}</div></div>`,`<span class="o-lk" onclick="v5Set('tab','co')">同業</span>`);}
/* ── 重點整理 ── 把系統評分、規則整理出的理由、風險檢查合成一張。正面、留意各最多 3 句，其餘收在展開裡 */
function rsKeyC(o){const {sc,bull,risk,rk,sess,sr,act,plan,more}=o,g=v5Num;
  const say=x=>x[2]+(x[3]?`：${x[3]}`:''),bad=rk.filter(x=>x[1]==='alert').concat(rk.filter(x=>x[1]==='warn')).map(say),good=rk.filter(x=>x[1]==='up').map(say),
    ok=rk.filter(x=>x[1]===''&&x[0]!=='—').map(say),unk=rk.filter(x=>x[0]==='—').map(x=>x[2]+'：'+(x[3]||'暫時無法讀取'));
  const U=good.concat(bull.map(v5E)),D=bad.concat(risk.map(v5E)),li=(a,ic,c)=>a.map(t=>`<li><i style="color:${c}" aria-hidden="true">${ic}</i><span>${t}</span></li>`).join('');
  const bar=(n,v)=>`<div><span>${n} <b>${v??'—'}</b></span><i><u style="width:${v==null?0:Math.max(0,Math.min(100,v))}%"></u></i></div>`;
  const rest=li(U.slice(3),TS_IC.up,'var(--o-up)')+li(D.slice(3),TS_IC.wn,'var(--warn)')+li(ok,'','var(--t3)'),nx=Math.max(0,U.length-3)+Math.max(0,D.length-3);
  const R=g(sr.nearest_resistance),S=g(sr.nearest_support);
  const pt=[['技術',sc.tech],['籌碼',sc.chip],['基本面',sc.fund]],hv=pt.filter(x=>x[1]!=null),no=pt.filter(x=>x[1]==null).map(x=>x[0]);
  const top=sc.tot==null?`<p class="rs-say">資料不足，不給總分。${hv.map(x=>`${x[0]} <b>${x[1]}</b>`).join('、')}${hv.length?'；':''}${no.join('、')}沒有足夠資料。</p>`
    :`<div class="rs-sc"><p><b>${sc.tot}</b><span>${v5E(sc.lab)}</span></p>${hv.map(x=>bar(x[0],x[1])).join('')}${no.length?`<small>${no.join('、')}沒有足夠資料</small>`:''}</div>`;
  const one=sc.tot==null&&!U.length&&!D.length;
  return stFold(v5Card('o-c12 rs-key'+(one?' one':''),'重點整理',`依技術、籌碼、財報規則自動整理　${sess}`,`<div class="rs-kg"><div>${top}</div><div>
    ${U.length?`<ul class="rs-ul" aria-label="正面">${li(U.slice(0,3),TS_IC.up,'var(--o-up)')}</ul>`:''}
    ${D.length?`<ul class="rs-ul" aria-label="留意">${li(D.slice(0,3),TS_IC.wn,'var(--warn)')}</ul>`:''}
    ${unk.length?`<div class="o-lbl">${unk.join('；')}</div>`:''}
    <p class="rs-say">${R!=null||S!=null?`最近壓力 <b>${v5F(R)}</b>　支撐 <b>${v5F(S)}</b>`:'支撐與壓力資料不足'}${act?`。${act}`:''}</p>
    <div class="rs-dt">${rest?`<details class="r-more" data-k="rest"><summary>${nx?`還有 ${nx} 項重點`:''}${nx&&ok.length?'、':''}${ok.length?`其他檢查正常（${ok.length} 項）`:''}</summary><ul class="rs-ul">${rest}</ul></details>`:''}
      <details class="r-more"><summary>全部關鍵價位</summary>${o.live?'<div class="o-lbl">含今日暫定K棒，未收盤</div>':''}${v5Lv()}<div class="o-lbl" style="margin-top:8px">${plan}</div></details>
      <details class="r-more"><summary>評分計算方式</summary><div class="o-lbl">技術 40%　籌碼 30%　基本面 30%，本頁規則計算，不是掃描訊號的分數。${no.length?(sc.tot==null?'缺兩項以上，不給總分。':'缺資料的項目不計入，其餘依比例加權。'):''}${sc.chip==null?'籌碼面需要本頁連續 20 個交易日的三大法人明細，目前明細不足 20 日或中間有缺。':''}</div>${more||''}</details></div></div></div>`),
    sc.tot==null?'資料不足，不給總分':`${sc.tot} 分，${v5E(sc.lab)}`,'key');}
/* ── 事件與公告 ── 左：接下來的日期；右：已經發生的 */
const rsExN=x=>{const t=String(x.type||'');return /權/.test(t)&&/息/.test(t)?'除權息':/權/.test(t)?'除權':/息/.test(t)?'除息':'除權息';};
function rsExList(){const t=todayISO();return ((_v5.d||{}).ex_dividend||[]).filter(x=>/^\d{4}-\d\d-\d\d$/.test(String(x.date))&&x.date>=t).sort((a,b)=>a.date<b.date?-1:1);}
const rsExFail=()=>((_v5.d||{}).failed_blocks||[]).some(x=>x&&x.block==='ex_dividend');
function rsExTag(){const t=todayISO(),x=rsExList()[0];return x&&(Date.parse(x.date)-Date.parse(t))/864e5<=14?`<span class="o-tag">${v5Md(x.date)} ${rsExN(x)}</span>`:'';}
function rsEventC(){const d=_v5.d||{},fm=_v5.fm,today=todayISO(),fut=[],seen=new Set(),pub=!!(fm&&fm.public_only);
  rsExList().forEach(x=>{const c=v5Num(x.cash);seen.add(x.date);fut.push([x.date,rsExN(x),c>0?`現金 ${v5F(c,2)} 元`:'']);});
  const past=[],d30=new Date(Date.parse(today)-30*864e5).toISOString().slice(0,10);
  ((fm&&fm.dividend&&fm.dividend.records)||[]).forEach(r=>{[[r.ex_cash,'除息'],[r.pay,'股利發放']].forEach(([dt,n])=>{if(!dt||(n==='除息'&&seen.has(dt)))return;const e=[dt,n,`現金 ${v5U(r.cash,2,'元')}`];if(dt>=today)fut.push(e);else if(dt>=d30)past.push({t:`${n}，現金 ${v5U(r.cash,2,'元')}`,k:n,s:dt,at:dt});});});
  const nr=d.revenue_next;if(nr&&!_v5IsFund()&&nr.date>=today)fut.push([nr.date,`${+nr.period.slice(5)} 月營收法定期限`,'公司可能提早公布']);
  const ms=(d.flags||{}).margin_stop_next;if(ms&&ms.from>=today)fut.push([ms.from,'停資停券',`到 ${v5Md(ms.to)}${ms.reason?`，${v5E(ms.reason)}`:''}`]);
  (d.conferences||[]).forEach(c=>{const x=[c.date,'法說會',`${c.time?c.time:'時間未載明'}${c.end?`，到 ${v5Md(c.end)}`:''}${c.changed?'；之後有更正公告，請看原文':''}`];if((c.end||c.date)>=today)fut.push(x);});
  fut.sort((a,b)=>a[0]<b[0]?-1:1);
  const an=d.announcements||null,nk=pub?'all':_v5.news||'all',kd=(n,sj)=>/法說會|法人說明會/.test(sj)?'法說會':/股東(常|臨時)?會/.test(sj)?'股東會':n.category||'公告';
  const ann=(an?an.items||[]:(d.material_news||[])).map(n=>({k:kd(n,String(n.subject||'')),w:!an||n.level==='high',t:n.subject,s:String(n.date||'').replace(/-/g,'/')+(n.time?' '+String(n.time).slice(0,5):''),at:String(n.date||'').replace(/\//g,'-'),x:n.detail,cut:n.cut})),
    nw=((fm&&fm.news&&fm.news.items)||[]).map(n=>({k:'新聞',t:n.title,s:(n.date||'')+'　'+(n.source||''),u:n.link,at:n.date||''}));
  const L=nk==='ann'?ann:nk==='news'?nw:[...ann,...past,...nw].map((x,i)=>[x,i]).sort((a,b)=>a[0].at===b[0].at?a[1]-b[1]:a[0].at<b[0].at?1:-1).map(x=>x[0]);
  const row=n=>`<li><span class="o-tag ${n.w?'warn':''}">${v5E(n.k)}</span><div>${n.u?`<a href="${escH(safeU(n.u))}" target="_blank" rel="noopener noreferrer">${v5E(n.t)}</a>`:v5E(n.t)}<small>${v5E(n.s)}</small>${n.x?`<details class="r-more rs-tx" data-k="${v5E('an-'+n.s)}"><summary>看公告全文</summary><p>${v5E(n.x)}</p>${n.cut?'<div class="o-lbl">內容較長，後面請到公開資訊觀測站看。</div>':''}</details>`:''}</div></li>`;
  const none=()=>{const f=fm&&fm.news,ns=!!(f&&f.ok&&f.complete),as=!!(an&&an.ok&&an.days>0),aT=as?`近 ${an.days} 天沒有重大訊息公告（公告存檔涵蓋的期間）`:'重大訊息公告暫時查不到。'+reBtn,nT=!fm?(_v5.fmE?'新聞暫時無法讀取':'新聞載入中…'):ns?'近 7 天沒有這檔的相關新聞':'新聞有部分日期暫時查不到。'+reBtn;
    if(nk==='ann'||pub)return aT;if(nk==='news')return nT;return as&&ns?'近期沒有公告或新聞':!fm?(_v5.fmE?'新聞暫時無法讀取':'新聞載入中…'):'目前查到的範圍內沒有公告或新聞，但有部分資料暫時查不到。'+reBtn;};
  const ex=rsExFail()?'除權息預告暫時無法讀取。'+reBtn:rsExList().length?'':'目前的除權息預告表裡沒有這檔。';
  return v5Card('o-c12','事件與公告',`${an&&an.market?v5E(an.market)+'　':''}重大訊息近 ${an&&an.days?an.days:30} 天${pub||!fm?'':'與近期新聞'}`,`<div class="rs-ev"><div><h3>接下來</h3><ul class="rs-fu">${fut.slice(0,6).map(e=>`<li><time datetime="${v5E(e[0])}">${v5Md(e[0])}</time><b>${e[1]}</b><span>${e[2]}</span></li>`).join('')}</ul>${ex?`<div class="o-lbl">${ex}</div>`:''}</div>
    <div><h3>最近公告</h3>${L.length?`<ul class="rs-nw">${L.slice(0,5).map(row).join('')}</ul>${L.length>5?`<details class="r-more"><summary>看其餘 ${L.length-5} 則</summary><ul class="rs-nw">${L.slice(5).map(row).join('')}</ul></details>`:''}`:`<div class="o-lbl">${none()}</div>`}</div></div>`,
    `<span class="rs-hr">${pub||!fm?'':`<span class="o-tabs">${[['all','全部'],['ann','公告'],['news','新聞']].map(([k,n])=>`<button type="button" class="tab${k===nk?' on':''}" onclick="rsSet('news','${k}')">${n}</button>`).join('')}</span>`}<span class="o-lk" onclick="go('calendar')">財經日曆</span></span>`);}
/* 估值全頁同一組：官方收盤估值有這檔就整組用它（本益比空白＝近四季虧損，不拿別的日期補）；整份沒有才用備援那一組與它的日期 */
function rsVal(){const v=(_v5.d||{}).valuation,f=(_v5.fm||{}).valuation||{};return v?{pe:v5Num(v.pe),yl:v5Num(v.yield_pct),pb:v5Num(v.pb),date:v.date}:{pe:v5Num((f.per||{}).cur),yl:v5Num(f.yield),pb:v5Num((f.pbr||{}).cur),date:f.date};}
const rsPe=()=>rsVal().pe;
/* 同業本益比中位：全頁同一個數字，位置圖有就用位置圖那一組 */
const rsPmed=()=>{const p=(_v5.d||{}).peers||{};return v5Num((p.pe_q||[])[2])??v5Num(p.median_pe);};
function rsHeadPe(){document.querySelectorAll('.v5-hpe').forEach(e=>e.textContent=v5F(rsPe(),1));}
/* 手機的「⋯」：收筆記、比較、分享；桌機照常攤開。按 Esc 或點外面收起 */
function rsMnu(b,on){const a=b.closest('.r-act'),o=on??!a.classList.contains('open');a.classList.toggle('open',o);a.querySelector('.r-mb').setAttribute('aria-expanded',o);}
document.addEventListener('pointerdown',e=>{const a=document.querySelector('.r-act.open');if(a&&!a.contains(e.target))rsMnu(a.firstElementChild,false);});
document.addEventListener('keydown',e=>{const a=e.key==='Escape'&&document.querySelector('.r-act.open');if(a){rsMnu(a.firstElementChild,false);a.querySelector('.r-mb').focus();}});
/* 名稱放 data-n 讀取，不拼進事件字串（單引號、中文都照原樣） */
function rsActs(info){const c=jsA(info.code),m=_me&&_me.user,nm="this.closest('.r-act').dataset.n";
  return `<div class="r-act" data-n="${v5E(info.name||'')}">${m?`<button class="btn r-al" aria-label="到價提醒" onclick="mwAlertOpen('${c}',${nm},${v5Num(info.close)??"''"},'${jsA(info.quote_date||'')}')"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9a6 6 0 0 1 12 0c0 5 2 6 2 7H4c0-1 2-2 2-7M10 20h4"/></svg><span>到價提醒</span></button>`:''}<button class="btn r-mb" aria-label="更多" aria-expanded="false" onclick="rsMnu(this)"><svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>
    <div class="r-mn" role="group" onclick="rsMnu(this,false)">${m?`<button class="btn" onclick="recOpen('${c}')">筆記</button>`:''}<button class="btn r-cmp" onclick="cpFrom('${c}')">比較</button><button class="btn r-share" onclick="instShare(${nm},'${c}')">分享</button></div></div>`;}
/* ── 期間報酬 ── 和技術分頁「報酬表現」同一份計算；資料不夠長的期間留「—」 */
function rsRetC(){const b=klvFull('d');if(b.length<2)return '';const r=rsRet(b);if(r.rows.every(x=>x.a==null))return stNil('期間報酬','只有未還原股價，不計算報酬。');
  return `<section class="o-card o-c12 rs-rt" aria-label="期間報酬"><h2>期間報酬<small>${r.raw?'只有未還原股價，不計算報酬':'還原價'}　截至 ${v5Md(r.end)}</small></h2>${r.rows.map(x=>`<div>${x.n}<b class="${x.a==null?'':v5C(+x.a.toFixed(1))}">${v5SP(x.a,1)}</b></div>`).join('')}</section>`;}
/* ── 同業比較 ── 桌機可點欄位排序；手機改兩行式，不必左右滑 */
const RS_PC=[['close','價格',p=>v5F(p.close)],['change_pct','漲跌幅',p=>v5SP(p.change_pct,2)],['pe','本益比',p=>v5F(p.pe,1)],['pb','淨值比',p=>v5F(p.pb,2)],['yield_pct','殖利率',p=>v5Yld(p.yield_pct).replace('（未配息）','<span class="rs-dk">（未配息）</span>')],['value_yi','成交值',p=>v5U(p.value_yi,1,'億')]];
/* 12/28 第二組欄位：營收與獲利。只比同一個月、同一季，期別不同或沒有資料的留「—」；金融業不看營收和毛利率 */
const RS_PF=()=>[RS_PC[0],RS_PC[1],...(rsFin()?[]:[['rev_yoy','營收年增',p=>v5SP(p.rev_yoy,1)]]),['eps_ytd','累計每股盈餘',p=>v5F(p.eps_ytd,2)],...(rsFin()?[]:[['gm_ytd','毛利率',p=>v5FP(p.gm_ytd,1)]]),RS_PC[2]];
function rsPeerSort(rows,o){if(!o||!o.k)return rows;return rows.map((x,i)=>[x,i]).sort(([a,i],[b,j])=>{const x=v5Num(a[o.k]),y=v5Num(b[o.k]);if(x==null||y==null)return x==null&&y==null?i-j:x==null?1:-1;return (x-y)*o.d||i-j;}).map(x=>x[0]);}   /* 沒資料的一律排最後 */
function rsPs(k){const o=_v5.ps;rsSet('ps',o&&o.k===k?{k,d:-o.d}:{k,d:-1});}
function rsCmp(c){cpRead();const n=_cp.codes.length;cpAdd(c);if(_cp.codes.length>n){toast(`已加入比較（${_cp.codes.length}／${CP_MAX} 檔）`);v5Draw();}}
function rsPeerC(){const pz=(_v5.d||{}).peers||{},hasF=(pz.rows||[]).some(p=>v5Num(p.eps_ytd)!=null||v5Num(p.rev_yoy)!=null),fv=hasF&&_v5.pv==='f',PC=fv?RS_PF():RS_PC,pr=rsPeerSort(pz.rows||[],_v5.ps),o=_v5.ps||{},live=pz.phase==='intraday';cpRead();
  const sub=`台股${v5E(pz.sector||'')}　${pz.n_ranked?'成交值前 '+v5E(pz.n_ranked)+' 檔':'同業 '+pr.length+' 檔（成交量未知，無法依成交值排序）'}${pz.quote_date?'　'+v5E(x6Md(pz.quote_date))+(live?' 盤中':''):''}${pz.excluded?`　${v5E(pz.excluded)} 檔行情時間不同、未列入排序與平均`:''}`;
  if(!pr.length&&_v5IsFund())return '';
  if(!pr.length)return v5Card('o-c12','同業比較',pz.sector?sub:'',v5Empty('沒有同業資料',''));
  const rk=pz.rank_by_yoy,say=fv?[!rsFin()&&Array.isArray(rk)?`${v5E(String(pz.rev_period||'').replace('-','/'))} 營收年增第 <b>${v5E(rk[0])}</b>／${v5E(rk[1])} 名`:'',!rsFin()&&pz.median_yoy!=null?`同業中位 <b class="${v5C(pz.median_yoy)}">${v5SP(pz.median_yoy,1)}</b>`:'',pz.ytd_period?`每股盈餘${rsFin()?'':'、毛利率'}是 ${ivPer(pz.ytd_period)}${/Q1$|Q4$/.test(pz.ytd_period)?'':'累計'}`:''].filter(Boolean).join('　'):[pz.rank_by_change!=null&&pz.n_change?`${live?'盤中':v5Md(pz.quote_date)+' '}漲跌第 <b>${v5E(pz.rank_by_change)}</b>／${v5E(pz.n_change)} 名`:'',pz.avg_change_pct!=null?`同業平均 <b class="${v5C(pz.avg_change_pct)}">${v5SP(pz.avg_change_pct,2)}</b>`:'',pz.median_pe!=null?`本益比中位 <b>${v5F(pz.median_pe,1)}</b>`:''].filter(Boolean).join('　');
  const nm=k=>k==='close'?(pz.phase==='intraday'?'現價':pz.phase==='close'?'收盤':'價格'):PC.find(x=>x[0]===k)[1];
  const row=p=>{const c=jsA(v5E(p.code)),nt=[p.other_time?'行情時間不同':'',p.backup?v5E(p.backup_src||'Yahoo')+' 備援價':''].filter(Boolean).join('　'),inn=_cp.codes.includes(String(p.code));
    return `<tr${p.self?' class="me"':''}><td class="n"><button type="button" onclick="goToInstrument('${jsA(v5E(p.code))}')">${v5E(p.name)}<small>${v5E(p.code)}${p.self?'　本檔':''}${nt?'　'+nt:''}</small></button></td>${PC.map(([k,,f])=>`<td class="${k}" data-l="${nm(k)}">${k==='change_pct'||k==='rev_yoy'?`<span class="${v5C(p[k])}">${f(p)}</span>`:f(p)}</td>`).join('')}<td class="a"><button type="button" class="btn sm" aria-label="${inn?'已在比較清單':'加入比較'}：${v5E(p.name)}" onclick="rsCmp('${c}')">${inn?'已加入':'＋比較'}</button></td></tr>`;};
  return v5Card('o-c12','同業比較',sub,`<div class="rs-col">${hasF?`<div class="r-tl rs-pv" role="group" aria-label="欄位">${[['v','行情與估值'],['f','營收與獲利']].map(([k,n])=>`<button type="button" class="${(fv?'f':'v')===k?'on':''}" aria-pressed="${(fv?'f':'v')===k}" onclick="rsSet('pv','${k}')">${n}</button>`).join('')}</div>`:''}${say?`<p class="rs-say">${say}</p>`:''}<table class="r-t rs-pe${fv?' f':''}"><thead><tr><th scope="col">股票</th>${PC.map(([k])=>`<th scope="col" aria-sort="${o.k===k?(o.d>0?'ascending':'descending'):'none'}"><button type="button" onclick="rsPs('${k}')">${nm(k)}<i aria-hidden="true">${o.k===k?(o.d>0?'↑':'↓'):''}</i></button></th>`).join('')}<th scope="col"><span class="rs-vis">比較</span></th></tr></thead><tbody>${pr.map(row).join('')}</tbody></table></div>`,`<span class="o-lk" onclick="go('compare')">看比較</span>`);}
/*lazy:end*/
