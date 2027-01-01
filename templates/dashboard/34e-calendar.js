/*lazy:start cal*/
// ===== 2026-12-28 財經日曆（重做）：只讀 /api/calendar/feed、/api/calendar/history；樣式在 15m，class 用 cx- =====
/* 版面：一句話重點 → 控制列 → 七天日期列（每格一條 0–24 時刻度）或月曆 → 選到那天的時間線；桌機右側「自選與通知」。
   「現在」用伺服器時間推算，不看裝置時鐘。沒有值就寫「—」或「尚未公布」，沒有市場預估來源所以不列預估。 */
const CX_CTY={TW:'台灣',US:'美國',EU:'歐元區',JP:'日本',CN:'中國',GB:'英國'};
const CX_CAT={macro:'總體經濟',cb:'央行',ex:'除權息',conf:'法說會',agm:'股東會',rev:'月營收期限',report:'財報期限',disp:'處置',ipo:'上市櫃掛牌',cap:'減資換發',fut:'期權結算',index:'指數調整',hol:'休市'};
const CX_GRP=new Set(['ex','conf','agm','ipo','cap','disp']),CX_V=[['week','週'],['month','月'],['list','清單']],CX_K=[['all','全部'],['hi','重要'],['mine','自選與通知']];
const CX_LIST=14;
var _cx={D:{},M:null,v:'week',sel:null,k:'all',c:[],t:[],o:null,g:{},n:CX_LIST,h:{},q:0,err:null,busy:0,w:false};
try{const s=JSON.parse(localStorage.getItem('cxV')||'{}')||{},ok=(a,m)=>Array.isArray(a)?a.filter(x=>Object.prototype.hasOwnProperty.call(m,x)):[];
  if(CX_V.some(x=>x[0]===s.v))_cx.v=s.v;if(CX_K.some(x=>x[0]===s.k))_cx.k=s.k;_cx.w=s.w===true;_cx.c=ok(s.c,CX_CTY);_cx.t=ok(s.t,CX_CAT);}catch(e){}
function cxSave(){try{localStorage.setItem('cxV',JSON.stringify({v:_cx.v,w:_cx.w,k:_cx.k,c:_cx.c,t:_cx.t}));}catch(e){}}

// ---------- 時間 ----------
const cxMs=()=>_cx.M?_cx.M.t0+(performance.now()-_cx.M.p0):Date.now()+8*3600e3;   /* 台北時間當成 UTC 毫秒來算 */
const cxIso=()=>new Date(cxMs()).toISOString(),cxToday=()=>cxIso().slice(0,10),cxHm=()=>cxIso().slice(11,16);
const cxMd=d=>`${+d.slice(5,7)}/${+d.slice(8,10)}`,cxDn=(a,b)=>Math.round((Date.parse(b+'T00:00:00Z')-Date.parse(a+'T00:00:00Z'))/864e5);
const cxMon=d=>x7Add(d,-((new Date(d+'T00:00:00Z').getUTCDay()+6)%7));
const cxRel=(d,t)=>{const n=cxDn(t,d);return n===0?'今天':n===1?'明天':n===2?'後天':n===-1?'昨天':n>0?`${n} 天後`:`${-n} 天前`;};
const cxDay=(d,t)=>{const n=cxDn(t,d);return n>=0&&n<2?cxRel(d,t):cxMon(d)===cxMon(t)?'週'+x7Wk(d):`${cxMd(d)}（${x7Wk(d)}）`;};
const cxAt=s=>{const m=String(s||'').match(/^\d{4}-(\d\d)-(\d\d)T(\d\d:\d\d)/);return m?`${+m[1]}/${+m[2]} ${m[3]}`:'';};
/* 時刻過了沒：跟後端同一條規則，兩次更新之間也不會把過去的寫成「尚未公布」 */
const cxPast=e=>{const t=cxToday();return e.date!==t?e.date<t:!!e.time&&e.time<=cxHm()&&!(e.detail||{}).after_meeting;};
const cxSt=e=>e.status==='scheduled'&&['macro','cb'].includes(e.cat)&&cxPast(e)?'awaiting':e.status;

// ---------- 取資料 ----------
/* q：這次請求是第幾個送出的。慢回來的舊請求不可以蓋掉後送出的新資料 */
function cxPut(d,q=++_cxN){const at=Date.now(),m=String(d.now||'').match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)/),W=d.window||{};
  const t0=m?Date.parse(m[1]+'Z'):at+8*3600e3,nw=x=>!_cx.D[x]||_cx.D[x].q<=q;if(!_cx.M||_cx.M.q<=q)_cx.M={q,today:d.today,t0,p0:performance.now(),at,mine:d.mine_next||[],noMine:!!d.mine_unavailable,src:d.sources||[],lo:W.from||d.from,hi:W.to||d.to};
  for(let x=d.from;x<=d.to;x=x7Add(x,1))if(nw(x))_cx.D[x]={at,t0,q,ev:[]};
  (d.events||[]).forEach(e=>{if(_cx.D[e.date]&&_cx.D[e.date].q===q)_cx.D[e.date].ev.push(e);});
  const k=Object.keys(_cx.D);if(k.length>150){const c=_cx.sel||d.today;k.sort((a,b)=>Math.abs(cxDn(c,b))-Math.abs(cxDn(c,a))).slice(0,k.length-150).forEach(x=>delete _cx.D[x]);}}
function cxSpan(){const t=cxToday(),s=_cx.sel||t;
  if(_cx.v==='month'){const a=cxMon(s.slice(0,8)+'01');return [a,x7Add(a,41)];}
  if(_cx.v==='list')return [s,x7Add(s,_cx.n-1)];
  const a=cxMon(s);return [a,x7Add(a,6)];}
const cxClamp=(a,b)=>{const M=_cx.M;if(M&&M.lo){if(a<M.lo)a=M.lo;if(b>M.hi)b=M.hi;}return [a,b];};
const cxGap=(a,b,old)=>{let lo=null,hi=null;for(let x=a;x<=b;x=x7Add(x,1)){const r=_cx.D[x];if(!r||r.at<old){lo=lo||x;hi=x;}}return lo?[lo,hi]:null;};
/* 看得到的這幾天裡最舊的一次取得：別的月份剛更新，不代表這幾天也是新的 */
const cxOld=()=>{const [a,b]=cxClamp(...cxSpan());let m=null;for(let x=a;x<=b;x=x7Add(x,1)){const r=_cx.D[x];if(r&&(!m||r.at<m.at))m=r;}return m||_cx.M;};
var _cxN=0;const _cxP={};   /* 同一段日期同時只送一次（總覽和日曆頁共用） */
const cxFetch=(lo,hi)=>_cxP[lo+hi]||(_cxP[lo+hi]=_cxFetch(lo,hi).finally(()=>{delete _cxP[lo+hi];}));
async function _cxFetch(lo,hi){const q=++_cxN,r=await fetch(`/api/calendar/feed?from=${lo}&to=${hi}`,{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);const d=await r.json();if(!Array.isArray(d.events))throw new Error('格式');cxPut(d,q);}
/* force：0 只補沒有的與超過 5 分鐘的、1 這個範圍全部重抓 */
async function cxGet(force){const [a,b]=cxClamp(...cxSpan()),wk=cxMon(cxToday());
  /* 第一次連下一週一起拿：重點那一句與「自選與通知」不必再多一個請求 */
  const need=cxGap(a,b,Date.now()+(force?1:-300e3));if(!need)return cxDraw();
  let [lo,hi]=need;if(!_cx.M&&_cx.v==='week'&&lo===wk)hi=x7Add(lo,13);if(_cx.M&&!_cx.D[wk]&&lo>wk&&cxDn(wk,hi)<69)lo=wk;
  const q=++_cx.q;_cx.busy=1;clearTimeout(_cx.rt);cxDraw();
  try{await cxFetch(lo,hi);if(q!==_cx.q)return;_cx.err=null;_cx.fail=0;
    /* 第一次先用裝置日期挑天；拿到伺服器時間後不同就改過來（裝置時鐘不準、剛跨日） */
    if(_cx.au){const s=cxFirst(),k=_cx.au===_cx.sel&&s!==_cx.sel;_cx.au=null;if(k){_cx.sel=s;_cx.busy=0;return cxGet(0);}}
    /* 篩成「自選與通知」卻沒有自選股：另外確認清單是不是空的，才不會把「沒加股票」寫成「沒有事件」 */
    if(!_cx.M.mine.length&&_cx.wl==null&&!_cx.M.noMine)k6Watch().then(w=>{_cx.wl=(w||[]).length;cxDraw();}).catch(()=>{});
  }catch(e){if(q!==_cx.q)return;_cx.err=1;_cx.fail=(_cx.fail||0)+1;if(_cx.fail<5)_cx.rt=setTimeout(()=>{if(window._curPage==='calendar')cxGet(1);},[4e3,15e3,60e3,180e3][_cx.fail-1]);}
  _cx.busy=0;cxDraw();}
function c7Load(){if(!_cx.on){_cx.on=1;cxBind();setInterval(cxTick,30e3);}
  if(!_cx.sel){_cx.sel=cxFirst();if(!_cx.M)_cx.au=_cx.sel;}cxGet(_cx.M&&Date.now()-_cx.M.at>60e3?1:0);}
/* 週末先看下一週：這一週的事已經過完 */
const cxFirst=()=>{const t=cxToday(),w=(new Date(t+'T00:00:00Z').getUTCDay()+6)%7;return w>=5&&_cx.v!=='list'?x7Add(t,7-w):t;};
function cxTick(){if(window._curPage!=='calendar'||document.hidden||!_cx.M)return;const age=Date.now()-cxOld().at,t=cxToday(),
    wait=((_cx.D[t]||{}).ev||[]).some(e=>cxSt(e)==='awaiting');
  if(!_cx.busy&&(age>300e3||wait&&age>60e3))cxGet(1);else cxDraw();}

// ---------- 篩選 ----------
const cxHit=e=>(_cx.k==='mine'?e.mine:_cx.k==='hi'?e.imp===3||e.cat==='hol'&&e.country==='TW'||e.mine&&e.imp>1:true)&&(!_cx.c.length||_cx.c.includes(e.country))&&(!_cx.t.length||_cx.t.includes(e.cat));
const cxEv=d=>((_cx.D[d]||{}).ev||[]).filter(cxHit),cxOn=()=>_cx.k!=='all'||_cx.c.length||_cx.t.length;
function cxCond(){const have=(k,m)=>{const s=new Set(_cx[k==='country'?'c':'t']);Object.values(_cx.D).forEach(r=>r.ev.forEach(e=>s.add(e[k])));return Object.keys(m).filter(x=>s.has(x));};
  const ch=(k,a,m)=>`<div class="ts-chips" role="group">${a.map(x=>`<button type="button" data-cxk="${k}" data-cxv="${x}" aria-pressed="${_cx[k].includes(x)}" class="${_cx[k].includes(x)?'on':''}" onclick="cxCondSet(this)">${m[x]}</button>`).join('')}</div>`;
  tsSheet('條件',`<p>不選就是全部。</p><h3>國家</h3>${ch('c',have('country',CX_CTY),CX_CTY)}<h3>類別</h3>${ch('t',have('cat',CX_CAT),CX_CAT)}`,{ok:['看結果','tsSheetClose()'],alt:['清除條件','cxClear();tsSheetClose()']});}
function cxCondSet(b){const k=b.dataset.cxk,v=b.dataset.cxv,a=_cx[k],i=a.indexOf(v);if(i<0)a.push(v);else a.splice(i,1);b.classList.toggle('on',i<0);b.setAttribute('aria-pressed',String(i<0));cxSave();cxDraw();}
function cxClear(){_cx.k='all';_cx.c=[];_cx.t=[];cxSave();cxDraw();}

// ---------- 數值 ----------
const cxNum=(v,e)=>{const n=v5Num(v);return n==null?'—':(n<0?'−':'')+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:e.digits||0,maximumFractionDigits:e.digits||0});};
const cxU=e=>e.unit==='%'?'%':e.unit?' '+v5E(e.unit):'';
const cxVal=(v,e,lo)=>v==null?'—':(lo!=null?cxNum(lo,Object.assign({},e,{digits:2}))+'–'+cxNum(v,Object.assign({},e,{digits:2})):cxNum(v,e))+cxU(e);
const cxBase=e=>e.prev_revised!=null?e.prev_revised:e.prev;
const cxPl=(v,e)=>Number(v).toLocaleString('en-US',{maximumFractionDigits:e.digits||0,useGrouping:false});
const cxDiff=e=>{const b=cxBase(e);if(cxSt(e)!=='released'||e.actual==null||b==null)return '—';const k=10**(e.digits||0),x=Math.round((cxPl(e.actual,e)-cxPl(b,e))*k)/k;   /* 用畫面上那兩個數字相減，才不會「2.6 → 2.5 持平」 */return x===0?'持平':(x>0?'高 ':'低 ')+cxNum(Math.abs(x),e);};
const cxIsNum=e=>(e.cat==='macro'||e.cat==='cb')&&!((e.detail||{}).no_value&&e.prev==null&&e.actual==null);
function cxAct(e){const s=cxSt(e),D=e.detail||{};if(s==='released'&&e.actual!=null)return [cxVal(e.actual,e,D.low),'k'];
  if(D.no_value)return ['不列數值','n'];return s==='awaiting'?['等待數字','w']:s==='released'?['—','n']:['尚未公布','n'];}
function cxFact(e){const D=e.detail||{},n=v=>{const x=v5Num(v);return x==null?null:String(+x.toFixed(4));},a=[];
  if(e.cat==='ex'){if(n(D.cash)!=null)a.push(D.kind==='pay'?`每股發放 ${n(D.cash)} 元`:`現金 ${n(D.cash)} 元`);if(n(D.stock)!=null)a.push(`股票 ${n(D.stock)} 元`);if(D.yield_pct!=null)a.push(`殖利率 ${cxNum(D.yield_pct,{digits:2})}%`);if(n(D.sub)!=null&&D.sub>0)a.push(`現金增資每千股可認購 ${cxNum(D.sub*1000,{digits:2})} 股`+(n(D.sub_px)!=null?`，認購價 ${Number(D.sub_px).toLocaleString('en-US',{maximumFractionDigits:2})} 元`:''));if(!a.length)a.push(D.type==='權'?'預告表未列條件':'金額尚未公告');}
  else if(e.cat==='conf')a.push(D.online?'線上':D.place||'地點未填');
  else if(e.cat==='agm')a.push([D.topic,D.place].filter(Boolean).join('　')||'地點未填');
  else if(e.cat==='ipo')a.push(n(D.price)!=null?`承銷價 ${n(D.price)} 元`:D.note||'承銷價尚未公告');
  else if(e.cat==='rev')a.push(D.total?`已公布 ${cxNum(D.done,{})}／${cxNum(D.total,{})} 家`:'上市、上櫃公司');
  else if(e.cat==='disp')a.push(D.from&&D.to?`${cxMd(D.from)}–${cxMd(D.to)}`:'');
  else if(e.cat==='fut')a.push(D.product||'');else if(e.cat==='index')a.push(D.index_name||'');else if(e.cat==='report')a.push(D.who||'');
  else if(D.no_value)a.push(D.no_value);else if(e.cat==='hol'&&D.kind==='closed')a.push(e.country==='TW'?(D.settle?'不交易，但照常辦理交割':'不交易，也不交割'):'');
  return a.filter(Boolean).join('　');}
const cxTm=e=>e.time||(/後公布|收盤後/.test(e.tz_note||'')?'收盤後':(e.detail||{}).date_note||e.cat==='conf'?'時間未定':'全天');
const cxFull=e=>(['macro','cb'].includes(e.cat)&&!/^(聯準會|台灣|歐洲|日本|英國)/.test(e.title)?(CX_CTY[e.country]||'')+' ':'')+e.title;

// ---------- 頁首：這週重要的公布與自選股事件（一件一欄，點了跳到那天） ----------
function cxSay(){const t=cxToday(),wd=(new Date(t+'T00:00:00Z').getUTCDay()+6)%7,mon=x7Add(cxMon(t),wd>=5?7:0),a=wd>=5?mon:t,b=x7Add(mon,6),w=wd>=5?'下週':'這週';
  let E=[];for(let d=a;d<=b;d=x7Add(d,1)){if(!_cx.D[d])return '';E.push(..._cx.D[d].ev);}
  const up=E.filter(e=>!cxPast(e)),seen=new Set(),pk=(f,n)=>{const o=[];for(const e of up.filter(f)){const k=e.date+e.time+e.country;if(seen.has(k))continue;seen.add(k);o.push([e,up.filter(x=>f(x)&&x.date+x.time+x.country===k).length]);if(o.length>=n)break;}return o;};
  const hol=up.find(e=>e.cat==='hol'&&e.country==='TW'&&(e.detail||{}).kind==='closed');
  let A=pk(e=>e.imp===3&&e.cat!=='hol',hol?1:2);if(!A.length)A=pk(e=>e.imp===2&&['macro','cb','fut','index','rev'].includes(e.cat),1);
  if(hol)A.push([hol,1]);A.sort((x,y)=>(x[0].date+(x[0].time||'99')).localeCompare(y[0].date+(y[0].time||'99')));
  const lk=(e,k,s,n)=>`<a class="hk" href="#calendar" data-cx="go" data-d="${e.date}" data-id="${v5E(e.id)}"${n>1?' data-n="1"':''}><i>${k}${cxDay(e.date,t)}${e.time?' '+e.time:''} </i><b>${s}</b></a>`,nt=s=>`<span class="cx-n">${s}</span>`;
  const m=up.filter(e=>e.mine),one=([e,n])=>lk(e,'',`${v5E(cxFull(e).replace(/（.*?）$/,x=>e.cat==='hol'?x:''))}${n>1?` 等 ${n} 項`:''}`,n);
  /* 來源還沒取得過（剛上線、清單空的）：不可以說成「沒有事件」 */
  const mi=c=>(_cx.M.src||[]).some(s=>s.status==='missing'&&(s.cats||[]).some(x=>c.includes(x)));
  const mc=(_cx.M.src||[]).filter(s=>s.key!=='est'&&s.status!=='not_configured'&&(s.cats||[]).includes('macro')),mm=mi(['macro'])&&(!A.length||mc.filter(s=>s.status==='missing').length*2>=mc.length);
  const s1=`<span class="hk-d">${w}重要公布</span>`+(A.length?A.map(one).join(''):mm?'':nt(`${w}沒有重要的公布`))+(mm?nt('經濟數據的公布日程還沒有取得齊全，取得後自動補上'):'');
  return s1+(_cx.M.noMine?nt('自選股本次無法讀取'):m.length?lk(m[0],`自選股 ${m.length} 件，最近 `,v5E(m[0].title)):_cx.wl===0?nt('還沒有加自選股，因此沒有標出相關事件'):mi(['ex','conf','agm'])?nt('自選股的除權息、法說會名單還沒取得齊全'):nt(`自選股${w}沒有排定的事件`));}

// ---------- 日期列與月曆 ----------
/* 一天的刻度：0–24 時一條線，同一時刻只畫最重要的一根 */
function cxRule(ev,d){const T={};ev.forEach(e=>{if(e.time&&(e.cat==='macro'||e.cat==='cb'||e.mine||e.imp>1)){const p=T[e.time]=T[e.time]||[0,0];p[0]=Math.max(p[0],e.imp||1);p[1]=p[1]||e.mine;}});
  const x=h=>((+h.slice(0,2)+h.slice(3)/60)/24*100).toFixed(1),al=ev.some(e=>!e.time&&(e.imp>1||e.mine));
  return `<span class="cx-ru${al?' al':''}" aria-hidden="true">${Object.entries(T).map(([h,p])=>`<i class="i${p[0]}${p[1]?' me':''}" style="left:${x(h)}%"></i>`).join('')}${d===cxToday()?`<u style="left:${x(cxHm())}%"></u>`:''}</span>`;}
function cxTop(ev,n){const seen=new Set(),o=[];
  [...ev].sort((a,b)=>(b.mine?4:b.cat==='hol'?3.5:b.imp)-(a.mine?4:a.cat==='hol'?3.5:a.imp)).forEach(e=>{const k=(e.time||e.id)+e.country+(e.time&&!e.code?'':e.id);if(o.length<n&&!seen.has(k)&&(e.mine||e.imp>1||e.cat==='hol')){seen.add(k);o.push([e,e.time&&!e.code?ev.filter(x=>x.time===e.time&&x.country===e.country&&!x.code).length:1]);}});
  if(!o.length&&ev.length)o.push([ev[0],1]);   /* 只有一般事件的日子也列出第一件，不留一個光禿禿的「1 件」 */
  return o.sort((a,b)=>(a[0].time||'99').localeCompare(b[0].time||'99'));}
const cxTops=(ev,n)=>cxTop(ev,n).map(([e,k])=>`<span class="cx-tp">${e.time?`<small>${e.time}</small>`:''}${e.mine?'<i class="cx-me"></i>':''}${v5E(e.cat==='hol'?e.title.replace(/（.*/,''):cxFull(e))}${k>1?` 等 ${k} 項`:''}</span>`).join('');
function cxCell(d,big,out,ov){const ev=ov?((_cx.D[d]||{}).ev||[]):cxEv(d),t=cxToday(),n=ev.length,hol=((_cx.D[d]||{}).ev||[]).some(e=>e.cat==='hol'&&e.country==='TW'&&(e.detail||{}).kind==='closed'),has=!!_cx.D[d],hi=ev.filter(e=>e.imp===3).length,me=ev.filter(e=>e.mine).length,m=stM();
  return `<button type="button" class="cx-c${!ov&&d===_cx.sel?' on':''}${d===t?' now':''}${d<t?' past':''}${out?' out':''}" ${ov?`onclick="cxOpen('${d}')"`:`data-cx="day" data-d="${d}" aria-pressed="${d===_cx.sel}"`} aria-label="${cxMd(d)} 週${x7Wk(d)}${d===t?' 今天':''}${hol?' 台股休市':''}，${has?`${n} 件${hi?`，重要 ${hi} 件`:''}${me?`，你的自選股 ${me} 件`:''}`:'還沒載入'}">
    <span class="cx-dt">${big?`<small>${d===t?'今天':'週'+x7Wk(d)}</small>`:''}<b>${+d.slice(8)}</b>${me?'<i class="cx-me"></i>':''}${hol?'<em>休市</em>':''}</span>${has?cxRule(ev,d):'<span class="cx-ru"></span>'}${m?'':`<span class="cx-tps">${cxTops(ev,big?2:1)}</span>`}<span class="cx-n">${has&&n?n+(m?'':' 件'):''}</span></button>`;}
/* 整週：七天的事一次列完。寬螢幕排成七欄，點一件就在下面打開；窄螢幕改成一天接一天（cxMain） */
const cxWide=()=>!stM()&&window.innerWidth>1100;
function cxWkCol(d){const r=_cx.D[d],ev=cxEv(d),t=cxToday(),hol=((r||{}).ev||[]).some(e=>e.cat==='hol'&&e.country==='TW'&&(e.detail||{}).kind==='closed'),P=cxParts(ev);let lt='',put=d!==t;
  const it=e=>{const tm=cxTm(e),w=[e.stale?'沿用':'',(e.detail||{}).date_note?'日期未定案':'',e.check&&e.check.state==='differs'?'兩個來源不同':''].filter(Boolean).join('、'),same=e.time&&e.time===lt,A=cxIsNum(e)&&cxSt(e)==='released'&&e.actual!=null?cxAct(e)[0]:'';lt=e.time;
    return `<li class="i${+e.imp||1}${e.mine?' me':''}${cxPast(e)?' past':''}"><button type="button" data-cx="go" data-d="${d}" data-id="${v5E(e.id)}" aria-label="${v5E(`${cxMd(d)} ${tm}，${e.mine?'你的自選股：':''}${cxFull(e)}${A?'，實際 '+A:''}${w?'，'+w:''}`)}">${same?'':`<small>${v5E(tm)}</small>`}<b>${e.mine?'<i class="cx-me"></i>':''}${v5E(cxFull(e))}</b>${A?`<em>實際 ${A}</em>`:''}${w?`<em class="cx-old">${w}</em>`:''}</button></li>`;},
    now=`<li class="cx-wn" aria-hidden="true">${cxHm()}</li>`;
  let L=P.top.map(it).join('');P.tm.forEach(e=>{if(!put&&!cxPast(e)&&e.time>cxHm()){L+=now;put=true;lt='';}L+=it(e);});if(!put)L+=now;lt='';
  L+=P.end.map(it).join('')+Object.keys(CX_CAT).filter(k=>P.G[k]).map(k=>`<li class="i1 gp"><button type="button" data-cx="wg" data-d="${d}" data-k="${k}" aria-label="${cxMd(d)} ${cxGrpNm(k,P.G[k])}，看名單"><b>${cxGrpNm(k,P.G[k])}</b></button></li>`).join('');
  return `<section class="cx-wc${d===t?' now':''}${d===_cx.sel?' on':''}"><button type="button" class="cx-wd" data-cx="day" data-d="${d}" aria-pressed="${d===_cx.sel}" aria-label="${cxMd(d)} 週${x7Wk(d)}${d===t?' 今天':''}${hol?' 台股休市':''}，${r?ev.length+' 件':'還沒載入'}"><small>${d===t?'今天':'週'+x7Wk(d)}</small><b>${+d.slice(8)}</b>${hol?'<em>休市</em>':''}</button>${!r?'<div class="cx-sk"><i class="skel"></i><i class="skel"></i></div>':ev.length?`<ol>${L}</ol>`:`<p>${cxOn()&&r.ev.length?'沒有符合篩選的':cxMiss()?'名單未取得齊全':'沒有排定的事'}</p>`}</section>`;}
const cxWkBtn=()=>_cx.v==='week'?`<button type="button" class="cx-wx" data-cx="wk" aria-expanded="${_cx.w}">${_cx.w?'收合整週':'展開整週'}</button>`:'';
function cxPick(){if(_cx.v==='list')return '';const [a,b]=cxSpan(),mo=_cx.v==='month',ds=cxDays(a,b);
  if(_cx.v==='week'&&_cx.w&&cxWide())return `<div class="cx-wk" role="group" aria-label="這一週的全部事件">${ds.map(cxWkCol).join('')}</div><p class="cx-lg">左側的線越粗越重要；點一件事，在下面看內容<span class="cx-lm"><i class="cx-me"></i>你的自選股</span>${cxWkBtn()}</p>`;
  if(mo&&ds[35].slice(0,7)!==_cx.sel.slice(0,7))ds.length=35;
  return `<div class="cx-g${mo?' mo':''}" role="group" aria-label="${mo?'選一天看細節':'這一週，選一天看細節'}">${mo?'一二三四五六日'.split('').map(x=>`<span class="cx-w" aria-hidden="true">${x}</span>`).join(''):''}${ds.map(d=>cxCell(d,!mo,mo&&d.slice(0,7)!==_cx.sel.slice(0,7))).join('')}</div>
    <p class="cx-lg"><span class="cx-ru"><i class="i1" style="left:15%"></i><i class="i2" style="left:45%"></i><i class="i3" style="left:75%"></i></span>${stM()?'一格 0–24 時，線越高越重要；粗底線是全天':'一格是 0 到 24 時，直線是公布時刻，越高越重要；粗底線是全天的事'}<span class="cx-lm"><i class="cx-me"></i>你的自選股</span>${cxWkBtn()}</p>`;}

// ---------- 時間線 ----------
function cxRow(e,same){const D=e.detail||{},op=_cx.o===e.id,past=cxPast(e),m=stM(),num=cxIsNum(e),ct=CX_CTY[e.country]||e.country,t=v5E(cxTm(e)),id=v5E(e.id);
  const old=e.stale?`<em class="cx-old">沿用${e.source&&e.source.as_of?' '+cxMd(e.source.as_of.slice(0,10)):'上次'}</em>`:'',tag=(D.date_note?'<em class="cx-old">日期未定案</em>':'')+(e.check&&e.check.state==='differs'?'<em class="cx-old">兩個來源不同</em>':'');
  const sub=[m&&!e.code?ct:'',m&&e.code?e.code:'',e.period?e.period+(D.stage?'（'+D.stage+'）':''):'',m&&!num?cxFact(e):'',!num||m||!D.what?'':D.what].filter(Boolean).map(v5E).join('　');
  const A=num?cxAct(e):null,rv=e.prev_revised!=null&&e.prev!=null&&e.prev_revised!==e.prev,pv=cxVal(cxBase(e),e,D.prev_low);
  const vs=!num?`<span class="cx-f">${v5E(m?'':cxFact(e))}</span>`:m?`<span class="cx-v"><b class="${A[1]}"><span class="nv-sr">實際 </span>${A[0]}</b><small>前次 ${pv}</small></span>`:
    `<span class="cx-v"><b class="p"><span class="nv-sr">前次 </span>${pv}</b>${rv?`<small>修正前 ${cxVal(e.prev,e)}</small>`:''}</span><span class="cx-v"><b class="${A[1]}"><span class="nv-sr">實際 </span>${A[0]}</b></span><span class="cx-v"><b class="p"><span class="nv-sr">比前次 </span>${cxDiff(e)}</b></span>`;
  return `<li class="cx-e i${+e.imp||1}${e.mine?' me':''}${past?' past':''}${op?' op':''}"><button type="button" class="cx-b" data-cx="ev" data-id="${id}" aria-expanded="${op}"><span class="cx-t">${same.t?`<span class="nv-sr">${t}</span>`:t}</span><span class="cx-y">${same.c||e.code?`<span class="nv-sr">${ct}</span>`:ct}</span><i class="cx-d" aria-hidden="true"></i><span class="cx-m"><b>${e.mine?'<span class="nv-sr">你的自選股：</span>':''}${v5E(e.title)}${e.code&&!m?` <i>${v5E(e.code)}</i>`:''}</b>${sub||tag||m&&old?`<small>${sub}${tag}${m?old:''}</small>`:''}</span>${vs}<span class="cx-s">${v5E((e.source||{}).name||'—')}${old}</span></button>${op?`<div class="cx-x" id="cx-x">${cxMore(e)}</div>`:''}</li>`;}
function cxGrpRow(k,a,d){const id=d+k,op=!!_cx.g[id],f=a.slice(0,3).map(e=>e.name||e.title);
  return `<li class="cx-e i1 gp${op?' op':''}"><button type="button" class="cx-b" data-cx="grp" data-id="${v5E(id)}" aria-expanded="${op}"><span class="cx-t">${k==='conf'?'各場次':'全天'}</span><span class="cx-y"></span><i class="cx-d" aria-hidden="true"></i><span class="cx-m"><b>${cxGrpNm(k,a)}</b><small>${v5E(f.join('、'))}${a.length>3?' 等':''}</small></span><span class="cx-f"></span><span class="cx-s"></span></button>
    ${op?`<ul class="cx-gl">${a.map(e=>`<li><button type="button" data-stk="${v5E(e.code)}"><b>${v5E(k==='ex'||k==='disp'?e.title:e.name||e.title)}</b><small>${v5E([e.code,e.time,cxFact(e)].filter(Boolean).join('　'))}</small></button>${cxCan(e)?`<button type="button" class="cx-gi" data-cx="ics" data-id="${v5E(e.id)}" aria-label="把 ${v5E(e.name||e.title)} 加入行事曆">加入行事曆</button>`:''}</li>`).join('')}</ul>`:''}</li>`;}
const CX_TH='<div class="cx-e cx-th" aria-hidden="true"><div class="cx-b"><span class="cx-t">時間</span><span class="cx-y">國家</span><i></i><span class="cx-m">事件</span><span class="cx-v">前次</span><span class="cx-v">實際</span><span class="cx-v">比前次</span><span class="cx-s">來源</span></div></div>';
/* 有時刻的依時間排；公司事件同一天太多就收成一列，自己的自選股一定單獨列出 */
function cxParts(ev){const G={},one=[];ev.forEach(e=>{if(CX_GRP.has(e.cat)&&!e.mine)(G[e.cat]=G[e.cat]||[]).push(e);else one.push(e);});
  Object.keys(G).forEach(k=>{if(G[k].length<3){one.push(...G[k]);delete G[k];}});
  const top=one.filter(e=>!e.time&&(e.cat==='hol'||e.mine)),tm=one.filter(e=>e.time).sort((a,b)=>a.time.localeCompare(b.time)||(a.country>b.country?1:a.country<b.country?-1:0)||(b.imp-a.imp)),end=one.filter(e=>!e.time&&!top.includes(e));
  return {G,top,tm,end};}
const cxGrpNm=(k,a)=>`${k==='disp'?'處置起訖':CX_CAT[k]} ${a.length} ${k==='ex'||k==='disp'?'檔':'家'}`;
function cxDayH(d,o){const t=cxToday(),r=_cx.D[d],ev=cxEv(d),h=((r||{}).ev||[]).find(e=>e.cat==='hol'&&e.country==='TW'&&(e.detail||{}).kind==='closed'),wk=[0,6].includes(new Date(d+'T00:00:00Z').getUTCDay());
  const hd=`<header class="cx-h" data-day="${d}"><h2 tabindex="-1">${cxMd(d)}<span>週${x7Wk(d)}</span></h2><p>${[cxRel(d,t),h?h.title:wk?'週末不交易':'',r?`${ev.length} 件`:''].filter(Boolean).map(v5E).join('　')}</p></header>`;
  if(!r)return `<section class="cx-day">${hd}<div class="cx-sk"><i class="skel"></i><i class="skel"></i><i class="skel"></i></div></section>`;
  if(!ev.length)return o&&o.skip?'':`<section class="cx-day">${hd}<p class="cx-0">${cxOn()&&r.ev.length?`這天有 ${r.ev.length} 件，都不符合目前的篩選。<button type="button" data-cx="clear">看全部</button>`:cxMiss()?'還有名單沒取得，目前沒有找到這天的事件。':'這天沒有排定的事件。'}</p></section>`;
  const {G,top,tm,end}=cxParts(ev);
  let L=top.map(e=>cxRow(e,{})).join(''),lt='',lc='',put=d!==t;const now=`<li class="cx-now" aria-label="現在 ${cxHm()}"><span>${cxHm()}</span></li>`;
  tm.forEach(e=>{if(!put&&!cxPast(e)&&e.time>cxHm()){L+=now;put=true;lt='';}L+=cxRow(e,{t:e.time===lt,c:e.time===lt&&e.country===lc});lt=e.time;lc=e.country;});
  if(!put)L+=now;
  L+=end.map(e=>cxRow(e,{})).join('')+Object.keys(CX_CAT).filter(k=>G[k]).map(k=>cxGrpRow(k,G[k],d)).join('');
  return `<section class="cx-day">${hd}${o&&o.th===0?'':CX_TH}<ol class="cx-l">${L}</ol></section>`;}
/* 有來源從來沒抓到過（剛上線）：空的不代表沒有事件 */
function cxMiss(){return ((_cx.M||{}).src||[]).some(s=>s.status==='missing');}
/* 手機的日期列放不下名稱：同一週其他天重要的，在當天下面列出 */
function cxRows(ds,f,ov){let lw='';const R=[];
  ds.forEach(d=>cxTop(f(d),2).forEach(([e,k])=>{const w=d===lw?'':d===cxToday()?'今天':'週'+x7Wk(d);lw=d;R.push(`<li${w?'':' class="nt"'}><button type="button" ${ov?`onclick="cxOpen('${d}',this.dataset.id,this.dataset.n)"`:`data-cx="go" data-d="${d}"`} data-id="${v5E(e.id)}"${k>1?' data-n="1"':''}><span>${w}</span><span>${e.time||'全天'}</span><b>${e.mine?'<i class="cx-me"></i>':''}${v5E(cxFull(e))}${k>1?` 等 ${k} 項`:''}</b></button></li>`);}));
  return R.length?`<ul class="cx-rs">${R.join('')}</ul>`:'';}
const cxDays=(a,b)=>{const o=[];for(let d=a;d<=b;d=x7Add(d,1))o.push(d);return o;};
function cxRest(){if(!stM()||_cx.v!=='week'||_cx.w||_cx.k==='mine')return '';const t=cxToday(),h=cxRows(cxDays(...cxSpan()).filter(d=>d!==_cx.sel&&d>=t),d=>cxEv(d).filter(e=>!e.mine));
  return h?`<section class="cx-day"><header class="cx-h"><h2>${cxMon(_cx.sel)===cxMon(t)?'這週':'同一週'}其他天</h2><p>重要的</p></header>${h}</section>`:'';}
function cxMain(){if(!_cx.M)return _cx.err?`<p class="cx-0">財經日曆本次無法讀取，稍後會自動再試。<button type="button" data-cx="retry">現在重試</button></p>`:'<div class="cx-sk"><i class="skel"></i><i class="skel"></i><i class="skel"></i><i class="skel"></i></div>';
  if(_cx.v==='week'&&_cx.w&&!cxWide())return `<div class="cx-ls">${cxDays(...cxSpan()).map((d,i)=>cxDayH(d,{th:i?0:1})).join('')}</div>`;
  if(_cx.v!=='list')return cxDayH(_cx.sel)+cxRest();
  const [a,b]=cxClamp(...cxSpan());let H='',n=0;for(let d=a;d<=b;d=x7Add(d,1)){const h=cxDayH(d,{skip:1,th:n?0:1});if(h){H+=h;n++;}}
  return `<div class="cx-ls">${H}</div>`+(H?'':`<p class="cx-0">${cxMd(a)} 到 ${cxMd(b)} 沒有符合的事件。${cxOn()?'<button type="button" data-cx="clear">看全部</button>':''}</p>`)+(b<_cx.M.hi&&_cx.n<56?`<button type="button" class="btn cx-mo" data-cx="more">再看 14 天</button>`:'');}

// ---------- 點開的內容 ----------
function cxMore(e){const D=e.detail||{},num=e.cat==='macro'||e.cat==='cb',S=e.source||{},ck=e.check||{},t=cxToday(),R=[],ad=(k,v)=>{if(v!=null&&v!=='')R.push([k,v]);};
  ad('時間',`${cxMd(e.date)}（${x7Wk(e.date)}）${e.time?' '+e.time+' 台北時間':''}${e.tz_note?`，${v5E(/ET$/.test(e.tz_note)?'當地 '+e.tz_note.replace(' ET','')+' 美東時間':e.tz_note)}`:''}`);
  if(num&&!D.no_value||e.prev!=null){const A=cxAct(e);ad('資料期',v5E(e.period||''));ad('實際',A[0]+(D.light?`（${v5E(D.light)}）`:''));ad('前次',cxVal(cxBase(e),e,D.prev_low)+(e.prev_revised!=null&&e.prev!=null&&e.prev_revised!==e.prev?`，修正前 ${cxVal(e.prev,e)}`:'')+(D.prev_note?`（${v5E(D.prev_note)}）`:''));
    if(D.latest)ad('最新一期',`${v5E(D.latest.period||'')} ${cxVal(D.latest.value,e)}，前一期還沒公布`);const x=cxDiff(e);if(x!=='—')ad('比前次',x+(x==='持平'?'':e.unit==='%'?' 個百分點':cxU(e)));}
  else ad('內容',v5E(cxFact(e)));
  if(D.sched)ad('日期依據',v5E(D.sched));if(D.no_value)ad('數值',v5E(D.no_value));if(D.prev_close!=null)ad('除息前收盤',`${cxNum(D.prev_close,{digits:2})} 元${D.prev_close_date?`（${cxMd(D.prev_close_date)}）`:''}`);if(D.pay_date&&D.kind!=='pay')ad('發放日',cxMd(D.pay_date));if(D.ex_date)ad('除息日',cxMd(D.ex_date));
  if(e.cat==='conf'&&D.place&&D.online)ad('地點',v5E(D.place));if(D.changed)ad('異動','日期或時間改過，以最新公告為準');if(e.cat==='disp'&&D.reason)ad('原因',v5E(D.reason));if(D.moved_from)ad('原訂',`${cxMd(D.moved_from)}，遇休市順延`);
  if(D.next&&D.next.date)ad('下次',`${cxMd(D.next.date)}（${x7Wk(D.next.date)}）${D.next.time?' '+D.next.time:''}`);
  ad('核對',v5E([ck.label,ck.note].filter(Boolean).join('：')));if(D.note&&D.note!==ck.note&&e.cat!=='ipo')ad('備註',v5E(D.note));
  const u=/^https:\/\//.test(S.url||'')?S.url:'',mu=/^https:\/\//.test(D.url||'')?D.url:'';ad('來源',`${u?`<a href="${v5E(safeU(u))}" target="_blank" rel="noopener noreferrer">${v5E(S.name)}</a>`:v5E(S.name||'—')}${S.as_of?`，${cxAt(S.as_of)} 取得`:''}`);
  return `${e.hist_key?`<div class="cx-hi" data-h="${v5E(e.hist_key)}">${cxHist(e.hist_key)}</div>`:''}<div class="cx-i">${D.what?`<p>${v5E(D.what)}</p>`:''}<dl>${R.map(([k,v])=>`<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>${e.code||mu||cxCan(e)?`<p class="cx-go">${cxCan(e)?`<button type="button" class="btn" data-cx="ics" data-id="${v5E(e.id)}" aria-haspopup="dialog">加入行事曆</button>`:''}${e.code?`<button type="button" class="btn" data-stk="${v5E(e.code)}">看${v5E(e.name||e.code)}</button>`:''}${mu?`<a class="btn" href="${v5E(safeU(mu))}" target="_blank" rel="noopener noreferrer">公告原文</a>`:''}</p>`:''}</div>`;}
// ---------- 加入手機行事曆：名稱、時間由後端決定，畫面先給人看過再加 ----------
const cxEnd=e=>{const D=e.detail||{},to=e.cat==='disp'||D.kind==='halt'?D.to:D.end;return to&&to>e.date?to:e.date;};
const cxCan=e=>{const z=cxEnd(e);return z>e.date?z>=cxToday():!cxPast(e);};
var _cxI={q:0,d:null,al:null,w:'apple'};
async function cxIcs(id){const q=++_cxI.q,w='<p role="status">讀取中…</p>';_cxI.d=null;_cxI.al=null;_cxI.w=cxCalDef();tsSheet('加入行事曆',w,{onclose:()=>{_cxI.q++;setTimeout(()=>{if(document.activeElement===document.body){const b=[...document.querySelectorAll('[data-cx="ics"]')].find(x=>x.dataset.id===id);if(b)b.focus({preventScroll:true});}},0);}});
  let d=null,m='這次無法取得事件內容，請稍後再試。';try{const r=await fetch('/api/calendar/event.ics?info=1&id='+encodeURIComponent(id),{cache:'no-store'}),j=await r.json().catch(()=>null);
    if(r.ok&&j&&j.title)d=j;else if(r.status===404)m='找不到這個事件，日期可能已經更改。請重新整理財經日曆。';else if(r.status===410)m='這個事件已經過了。';}catch(e){}
  if(q!==_cxI.q)return;const b=document.querySelector('#ts-dlg .ts-db');if(!b)return;_cxI.d=d;b.innerHTML=d?cxIcsH():`<p role="status">${m}</p>`;}
/* 各家行事曆的加入方式不同。依裝置先選一個，之後記住這台裝置上次選的。
   Google 的新增頁不能帶提醒，所以走 Google 的都要請人在儲存前自己設；要帶提醒只有檔案做得到 */
const CX_CAL=[['apple','Apple'],['google','Google'],['samsung','三星'],['android','其他 Android 手機'],['file','Outlook 或其他']];
function cxCalDef(){let k='';try{k=localStorage.getItem('cxCal');}catch(e){}if(CX_CAL.some(x=>x[0]===k))return k;const u=navigator.userAgent||'';return /iPhone|iPad|iPod|Macintosh/.test(u)?'apple':/SamsungBrowser|; SM-/.test(u)?'samsung':'google';}
/* 網站放在 iPhone 主畫面、或用 Safari 以外的瀏覽器開，行事曆檔可能只會下載 */
const cxNoSaf=()=>{const u=navigator.userAgent||'';return /iPhone|iPad|iPod/.test(u)&&(/CriOS|FxiOS|EdgiOS|GSA\/|Line\/|FBAN|FBAV|Instagram/.test(u)||navigator.standalone===true||!/Safari/.test(u));};
/* 提醒真正會響的時刻：有時刻的是台北時間；全天的事，行事曆都從裝置所在地的 0 時起算 */
const cxRing=t=>{const [y,m,d,h,n]=t.match(/\d+/g).map(Number);return _cxI.d.day?new Date(y,m-1,d,h,n).getTime():Date.UTC(y,m-1,d,h-8,n);};
/* 這個行事曆能用、而且還沒過的提醒。選的那個不能用時先用第一個，但不改掉原本的選擇（切回來要還在） */
const cxAls=()=>_cxI.d.alarms.filter(a=>(!a[3]||_cxI.w==='apple')&&(!a[2]||cxRing(a[2])>Date.now()));
/* 面板開著放久了，事件或選的提醒可能已經過了：按下去之前再看一次，過了就留在面板說明 */
const cxLate=()=>{const r=document.getElementById('cx-ring');if(r)r.textContent='剛才選的提醒時間已經過了，已換成：'+r.textContent;};
function cxIcsGo(g){if(_cxI.d.till<=Date.now()){const b=document.querySelector('#ts-dlg .ts-db');if(b)b.innerHTML='<p role="status">這個事件已經過了。</p>';return false;}
  if(g||cxAls().some(a=>a[0]===_cxI.on))return true;cxIcsR(1);cxLate();return false;}
function cxIcsH(){const d=_cxI.d,w=_cxI.w,dt=x=>`${+x.slice(0,4)}/${cxMd(x)}（${x7Wk(x)}）`,A=cxAls(),on=A.find(a=>a[0]===_cxI.al)||A[0];_cxI.on=on[0];
  const u='/api/calendar/event.ics?id='+encodeURIComponent(d.id)+(on[0]==='none'?'':'&al='+on[0]),nt=x=>`<p class="cx-nt">${x}</p>`,
    chips=(t,L,k0,fn)=>`<h3>${t}</h3><div class="ts-chips" role="group" aria-label="${t}">${L.map(([k,n])=>`<button type="button" aria-pressed="${k===k0}" class="${k===k0?'on':''}" onclick="${fn}('${k}')">${v5E(n)}</button>`).join('')}</div>`,
    btn=(t,c,h,x)=>`<div class="cx-ib"><a class="btn${c}" href="${v5E(h)}"${x||''}>${t}</a></div>`,
    rem=()=>chips('提醒',A,on[0],'cxIcsAl')+`<p class="cx-nt" id="cx-ring" role="status">${on[2]?`會在 ${dt(on[2].slice(0,10))} ${on[2].slice(11)} 提醒（${d.day?'手機所在地的時間':'台北時間'}）`:A.length>1?'不會提醒':'可選的提醒時間都已經過了'}</p>`,
    G=()=>btn(w==='google'?'加入 Google 日曆':'經由 Google 帳號加入',' primary',safeU(d.google),' target="_blank" rel="noopener noreferrer" onclick="return cxIcsGo(1)"')+nt('會打開 Google 日曆並填好名稱與時間。要提醒的話，<b>儲存前在「新增通知」選好時間</b>，再按「儲存」。'),
    go=' onclick="return cxIcsGo()"',F=(t,c)=>rem()+btn(t,c,u+'&dl=1',go);
  const B=w==='apple'?rem()+btn('加入 Apple 行事曆',' primary',u,go)+nt(cxNoSaf()?'這個開啟方式可能只會下載檔案。請改用 Safari 開本站再按一次，就會出現加入畫面。':'iPhone、iPad 會出現加入畫面，按「加入」就完成；Mac 會用「行事曆」打開。')
    :w==='google'?G()
    :w==='file'?F('下載行事曆檔',' primary')+nt('打開下載的檔案就能加入。手機版打不開時，改在電腦上的同一個帳號加入，會同步到手機。')
    :G()+nt(w==='samsung'?'同步後會出現在三星行事曆。沒看到時，到三星行事曆的「管理行事曆」打開 Google。':'手機內建的行事曆登入同一個 Google 帳號並開啟同步，就會一起顯示。')+`<div class="cx-or"><p>不用 Google 帳號</p>${F('下載行事曆檔','')}${nt('下載後打開檔案，選手機的行事曆。部分機型不支援直接匯入，打不開就改用上面的方式。')}</div>`;
  return `<dl class="cx-ic"><dt>事件</dt><dd><b>${v5E(d.title)}</b></dd><dt>時間</dt><dd>${dt(d.date)}${d.to!==d.date?` 到 ${dt(d.to)}`:''}${d.time?` ${v5E(d.time)} 台北時間`:'　全天'}</dd>${d.place?`<dt>地點</dt><dd>${v5E(d.place)}</dd>`:''}</dl>${(d.hint||[]).map(x=>nt(v5E(x))).join('')}
    ${chips('你用的行事曆',CX_CAL,w,'cxIcsW')}${B}${nt('加入後打開行事曆看一次時間與提醒對不對。之後日期改了不會自動跟著改，以官方公告為準。')}`;}
function cxIcsR(i){const b=document.querySelector('#ts-dlg .ts-db');if(!b||!_cxI.d)return;b.innerHTML=cxIcsH();const o=b.querySelectorAll('.ts-chips .on')[i];if(o)o.focus({preventScroll:true});}
function cxIcsAl(k){const ok=cxAls().some(a=>a[0]===k);_cxI.al=k;cxIcsR(1);if(!ok)cxLate();}
function cxIcsW(k){_cxI.w=k;try{localStorage.setItem('cxCal',k);}catch(e){}cxIcsR(0);}
const cxPer=p=>{const s=String(p||'');return /^\d{4}Q\d$/.test(s)?`${s.slice(2,4)}Q${s[5]}`:/^\d{4}-\d\d$/.test(s)?`${s.slice(2,4)}/${+s.slice(5)}`:/^\d{4}-\d\d-\d\d$/.test(s)?cxMd(s):s;};
function cxHist(k){const h=_cx.h[k];if(!h)return '<h3>歷史走勢</h3><div class="cx-sk"><i class="skel"></i></div>';if(h.err)return `<h3>歷史走勢</h3><p class="cx-0">${h.err===404?'還沒有存到歷史數值。':'歷史數值本次無法讀取。<button type="button" data-cx="hist" data-k="'+v5E(k)+'">重試</button>'}</p>`;
  const P=h.points,n=P.length,E={digits:h.digits,unit:h.unit};
  return `<h3>近 ${n} 期${h.stale?`<em class="cx-old">沿用 ${cxAt(h.as_of)}</em>`:''}</h3>${n>1?rmLine({n,xl:i=>cxPer(P[i].period),rd:i=>`<b>${cxVal(P[i].value,E)}</b><small>${cxPer(P[i].period)}${P[i].light?' '+v5E(P[i].light):''}</small>`,aria:`${h.title||''} 近 ${n} 期`,lines:[{v:P.map(p=>p.value),c:'var(--chart-line)'}],fy:v=>cxNum(v,E)},132):`<p class="cx-0">目前只有 ${n} 期，還畫不出走勢。</p>`}`;}
async function cxHGet(k){if(_cx.h[k]&&!_cx.h[k].err)return;delete _cx.h[k];const ks=Object.keys(_cx.h);if(ks.length>12)delete _cx.h[ks[0]];
  try{const r=await fetch('/api/calendar/history?key='+encodeURIComponent(k),{cache:'no-store'});if(!r.ok)throw r.status;const d=await r.json();if(!Array.isArray(d.points))throw 0;_cx.h[k]=d;}catch(e){_cx.h[k]={err:e===404?404:1};}
  const q=_rmQ.length;document.querySelectorAll('#c7 .cx-hi').forEach(b=>{if(b.dataset.h===k){b.innerHTML=cxHist(k);cxRm(b);}});_rmQ.length=q;
  const m=document.getElementById('cx-main');if(m){m._k=cxKey(cxMain());_rmQ.length=q;}}
/* 小圖沿用個股頁的 rm：第二個參數不中斷其他頁面還掛著的尺寸監看 */
const cxRm=b=>{if(b.querySelector('.rm'))rmMount(b,1);};

// ---------- 自選與通知 ----------
function cxMine(){const M=_cx.M;if(!M)return '';const t=cxToday(),u=typeof _me!=='undefined'&&_me&&_me.user,who=u&&u.name?`${String(u.name).slice(0,12)} 的自選股`:'你的自選股',hd=`<header class="cx-h"><h2>自選與通知</h2><p>${v5E(who)}，未來 45 天</p></header>`;
  if(M.noMine)return hd+'<p class="cx-0">自選股本次無法讀取，稍後會自動再試。</p>';
  const a=M.mine.filter(e=>e.date>=t);if(!a.length)return hd+`<p class="cx-0">${_cx.wl===0?'還沒有加自選股。加了之後，除權息、法說會、股東會、處置和掛牌會列在這裡。<button type="button" onclick="go(\'watchlist\')">去加自選股</button>':M.src.some(s=>s.status==='missing'&&(s.cats||[]).some(x=>['ex','conf','agm','disp'].includes(x)))?'除權息、法說會等名單還沒取得齊全，目前沒有找到自選股的事件。':'自選股在這段期間沒有排定的事件。'}</p>`;
  const nr=Object.values(_cx.D).flatMap(r=>r.ev).filter(e=>e.cat==='rev'&&e.date>=t).sort((x,y)=>x.date.localeCompare(y.date))[0];
  return hd+`<ul class="cx-ml">${a.map(e=>`<li><button type="button" data-cx="go" data-d="${e.date}" data-id="${v5E(e.id)}"><span>${cxMd(e.date)}<small>${cxRel(e.date,t)}</small></span><b>${v5E(e.title)}<small>${v5E([e.time,cxFact(e)].filter(Boolean).join('　'))}</small></b></button></li>`).join('')}</ul>${M.mine.length>=8?'<p class="cx-nt">先列最近 8 件，其他的把篩選切到「自選與通知」看。</p>':''}${nr?`<p class="cx-nt">${v5E(nr.period||'')}營收最晚 ${cxMd(nr.date)} 公布，每家公司的日子不同。</p>`:''}`;}

// ---------- 來源 ----------
function cxSrc(){const M=_cx.M;if(!M)return '';const S=M.src.filter(s=>s.key!=='est'),N=S.filter(s=>s.status!=='not_configured').length,mi=S.filter(s=>s.status==='missing'),many=mi.length>3,bad=S.filter(s=>s.status==='stale'||s.status==='missing'&&!many),ok=S.filter(s=>s.status==='ok').length,fr=S.some(s=>s.key==='us_fred'&&(s.status==='ok'||s.status==='stale'));
  const ST={ok:'正常',stale:'沿用上次',missing:'還沒取得',not_configured:'未啟用'};
  return `${bad.length||many?`<p class="cx-bad">${many?`有 ${mi.length} 個來源還沒有取得資料，取得後自動補上，名稱列在下面的「資料來源」裡${bad.length?'；':''}`:''}${bad.map(s=>`${v5E(s.name)}：${v5E(s.note||ST[s.status])}`).join('；')}。</p>`:''}<p>時間都是台北時間。沒有授權清楚的市場預估來源，所以不列預估，只和前次比。</p>${fr&&typeof _FRED_NOTE!=='undefined'?`<p>${_FRED_NOTE}</p>`:''}
    <details${_cx.so?' open':''}><summary>資料來源 ${ok}／${N} 個正常，${cxAt(new Date(M.t0).toISOString())} 更新</summary><ul>${S.map(s=>`<li><span>${v5E(s.name)}</span><span>${ST[s.status]||''}</span><span>${s.as_of?cxAt(s.as_of)+' 取得':s.status==='ok'?'官網日程，登錄在程式裡':'—'}${s.next_at?`，下次 ${cxAt(s.next_at)}`:''}${s.status==='ok'&&s.note?`，${v5E(s.note)}`:''}</span></li>`).join('')}</ul></details>`;}

// ---------- 控制列與畫面 ----------
function cxBar(){const [a,b]=cxSpan(),M=_cx.M||{},t=cxToday(),mo=_cx.v==='month',lb=mo?(stM()?`${_cx.sel.slice(0,4)}/${+_cx.sel.slice(5,7)}`:`${+_cx.sel.slice(0,4)} 年 ${+_cx.sel.slice(5,7)} 月`):`${cxMd(a)} – ${cxMd(b)}`,u=mo?'月':_cx.v==='list'?'兩週':'週',nc=_cx.c.length+_cx.t.length;
  const sg=(A,k,c,l)=>`<div class="cx-sg" role="group" aria-label="${l}">${A.map(([v,n])=>`<button type="button" data-cx="${k}" data-v="${v}" aria-pressed="${v===c}">${n}</button>`).join('')}</div>`;
  return `<div class="cx-b1">${sg(CX_V,'view',_cx.v,'看法')}<div class="cx-nv"><button type="button" data-cx="nav" data-v="-1" aria-label="上一${u}"${M.lo&&(mo?_cx.sel.slice(0,7)<=M.lo.slice(0,7):a<=M.lo)?' disabled':''}>‹</button><b aria-live="polite">${lb}</b><button type="button" data-cx="nav" data-v="1" aria-label="下一${u}"${M.hi&&b>=M.hi?' disabled':''}>›</button>${_cx.sel!==t?'<button type="button" class="cx-td" data-cx="today" aria-label="回今天">'+(stM()?'今天':'回今天')+'</button>':''}</div></div>
    <div class="cx-b2">${sg(CX_K,'kind',_cx.k,'篩選')}<button type="button" class="cx-cd" data-cx="cond" aria-haspopup="dialog">條件${nc?` <b>${nc}</b>`:''}</button></div>`;}
/* 內容沒變就不重畫：捲動位置、打開的項目、正在讀的圖都留著 */
function cxSet(id,h){const e=document.getElementById(id);if(!e||e._h===h)return false;e._h=h;e.innerHTML=h;return true;}
const cxKey=h=>h.replace(/<li class="cx-now".*?<\/li>/,'~');   /* 「現在」那條線的時間不算內容 */
function cxDraw(){if(window._curPage!=='calendar')return;const el=document.getElementById('c7');if(!el)return;if(!_cx.sel)_cx.sel=cxFirst();
  if(!document.getElementById('cx-main'))el.innerHTML='<h1 id="cx-say"><span class="nv-sr">財經日曆</span></h1><div id="cx-bar"></div><div id="cx-pick"></div><p id="cx-er" role="status"></p><div class="cx-w2"><div id="cx-main"></div><aside id="cx-my" aria-label="自選與通知"></aside></div><footer id="cx-src"></footer>';
  const f=document.activeElement,fk=f&&el.contains(f)&&f.dataset.cx?[f.dataset.cx,f.dataset.d,f.dataset.id,f.dataset.v,f.dataset.k,(f.closest('#cx-say,#cx-bar,#cx-pick,#cx-main,#cx-my')||{}).id]:null;
  cxSet('cx-say','<span class="nv-sr">財經日曆：</span>'+(_cx.M?cxSay():''));cxSet('cx-bar',cxBar());cxSet('cx-pick',cxPick());
  cxSet('cx-er',_cx.err&&_cx.M?`這次沒有更新成功，畫面是 ${new Date(cxOld().t0).toISOString().slice(11,16)} 取得的內容。<button type="button" data-cx="retry">重試</button>`:'');
  const q=_rmQ.length,h=cxMain(),m=document.getElementById('cx-main'),k=cxKey(h);
  if(m._k===k){const n=m.querySelector('.cx-now');if(n){n.setAttribute('aria-label','現在 '+cxHm());n.firstChild.textContent=cxHm();}}   /* 只有時間往前走：改數字就好 */
  else{m._k=k;m.innerHTML=h;m.querySelectorAll('.cx-hi').forEach(cxRm);}
  _rmQ.length=q;
  cxSet('cx-my',cxMine());cxSet('cx-src',cxSrc());el.classList.toggle('busy',!!_cx.busy);
  if(fk&&!el.contains(document.activeElement)){const g=[...(document.getElementById(fk[5])||el).querySelectorAll(`[data-cx="${fk[0]}"]`)].find(x=>x.dataset.d===fk[1]&&x.dataset.id===fk[2]&&x.dataset.v===fk[3]&&x.dataset.k===fk[4]);if(g)g.focus({preventScroll:true});}}
/* 寫「等 N 項」的（many）：不展開第一項，停在那個時刻，同一時刻的全部名稱都列得出來；被篩掉的也放回來 */
function cxGo(d,id,many){const E=((_cx.D[d]||{}).ev)||[],x=E.find(e=>e.id===id),L=many&&x?E.filter(e=>e.time===x.time&&e.country===x.country&&!e.code):[];
  _cx.sel=d;_cx.o=many?null:id;if(!cxAny(d,id)||L.some(e=>!cxHit(e))){_cx.k='all';_cx.c=[];_cx.t=[];}
  cxGet(0).then(()=>{const b=id&&[...document.querySelectorAll('#cx-main [data-cx="ev"]')].find(x=>x.dataset.id===id);if(!b)return;if(!many)cxHOpen(id);cxSee(b);});}
function cxSee(x,at){if(!x)return;if(x.tagName==='BUTTON'||x.hasAttribute('tabindex'))x.focus({preventScroll:true});x.scrollIntoView({block:at||'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'});}
const cxAny=(d,id)=>{const r=_cx.D[d];return !r||r.ev.some(e=>e.id===id&&cxHit(e));};
const cxHOpen=id=>{const e=Object.values(_cx.D).flatMap(r=>r.ev).find(x=>x.id===id);if(e&&e.hist_key)cxHGet(e.hist_key);};
function cxNav(n){const M=_cx.M||{};let s=_cx.sel;if(_cx.v==='month'){const y=+s.slice(0,4),m=+s.slice(5,7)-1+n;s=new Date(Date.UTC(y,m,1)).toISOString().slice(0,10);if(s.slice(0,7)===cxToday().slice(0,7))s=cxToday();}
  else if(_cx.v==='list')s=x7Add(s,n*CX_LIST);else{s=x7Add(cxMon(s),n*7);if(cxMon(cxToday())===s)s=cxToday();}
  if(M.lo&&s<M.lo)s=M.lo;if(M.hi&&s>M.hi)s=M.hi;_cx.sel=s;_cx.o=null;cxGet(0);}
function cxBind(){const el=document.getElementById('c7');if(!el)return;
  el.addEventListener('click',ev=>{const b=ev.target.closest('[data-cx]');if(!b)return;const a=b.dataset.cx,v=b.dataset.v,id=b.dataset.id;if(b.tagName==='A')ev.preventDefault();
    if(a==='day'){_cx.sel=b.dataset.d;_cx.o=null;cxGet(0);if(_cx.v==='week'&&_cx.w&&!cxWide())cxSee(document.querySelector(`#cx-main .cx-h[data-day="${b.dataset.d}"] h2`),'start');}
    else if(a==='ev'){_cx.o=_cx.o===id?null:id;cxDraw();if(_cx.o)cxHOpen(id);}
    else if(a==='wk'){_cx.w=!_cx.w;cxSave();cxDraw();}
    else if(a==='ics')cxIcs(id);
    else if(a==='wg'){const d=b.dataset.d,k=b.dataset.k;_cx.sel=d;_cx.o=null;_cx.g[d+k]=true;cxDraw();cxSee(document.querySelector(`#cx-main [data-cx="grp"][data-id="${d+k}"]`));}
    else if(a==='grp'){_cx.g[id]=!_cx.g[id];cxDraw();}
    else if(a==='go')cxGo(b.dataset.d,id,b.dataset.n);
    else if(a==='view'){if(_cx.v!==v){_cx.v=v;_cx.o=null;_cx.n=CX_LIST;if(v==='list'&&_cx.sel<cxToday())_cx.sel=cxToday();cxSave();cxGet(0);}}
    else if(a==='kind'){_cx.k=v;cxSave();cxDraw();}
    else if(a==='nav')cxNav(+v);else if(a==='today'){_cx.sel=cxToday();_cx.o=null;cxGet(0);}
    else if(a==='more'){_cx.n+=14;cxGet(0);}else if(a==='cond')cxCond();else if(a==='clear')cxClear();else if(a==='retry'){_cx.fail=0;cxGet(1);}else if(a==='hist')cxHGet(b.dataset.k);});
  el.addEventListener('toggle',e=>{if(e.target.closest('#cx-src')){_cx.so=e.target.open;const s=document.getElementById('cx-src');s._h=cxSrc();}},true);
  /* 日期列與月曆：方向鍵換天，跨週跨月會跟著翻頁 */
  el.addEventListener('keydown',e=>{const b=e.target.closest('[data-cx="day"]'),k={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7}[e.key];if(!b||!k||_cx.v!=='month'&&Math.abs(k)>1)return;e.preventDefault();const M=_cx.M||{},d=x7Add(b.dataset.d,k);if(M.lo&&(d<M.lo||d>M.hi))return;
    _cx.sel=d;_cx.o=null;cxGet(0);const g=el.querySelector(`[data-cx="day"][data-d="${d}"]`);if(g)g.focus({preventScroll:true});});
  let w=window.innerWidth,t=0;window.addEventListener('resize',()=>{if(window.innerWidth===w)return;w=window.innerWidth;clearTimeout(t);t=setTimeout(()=>{if(window._curPage==='calendar'){cxDraw();}},150);});
  document.addEventListener('visibilitychange',cxTick);}

// ---------- 總覽的「本週財經日曆」：同一份資料、同一種日期列；手機放不下名稱，改成一列一件 ----------
const cxOvW=()=>{const t=cxToday(),w=(new Date(t+'T00:00:00Z').getUTCDay()+6)%7;return x7Add(cxMon(t),w>=5?7:0);};
async function cxOv(){const a=cxOvW(),b=x7Add(a,6);_cx.oe=0;if(cxGap(a,b,Date.now()-300e3)){try{await cxFetch(a,x7Add(a,13));_cx.of=0;}catch(e){_cx.oe=1;_cx.of=(_cx.of||0)+1;if(_cx.of<4)setTimeout(()=>{if(window._curPage==='overview')cxOv();},[5e3,20e3,60e3][_cx.of-1]);}}v4oCal();}
function v4oCal(){const el=document.getElementById('v4o-cal'),mt=document.getElementById('v4o-cal-mt');if(!el)return;const a=cxOvW(),b=x7Add(a,6),ds=cxDays(a,b),ok=ds.every(d=>_cx.D[d]);
  if(!ok){el.innerHTML=_cx.oe?'<p class="cx-0">財經日曆本次無法讀取，稍後會自動再試。<button type="button" onclick="cxOv()">現在重試</button></p>':'';if(mt)mt.textContent='';return;}
  const E=ds.flatMap(d=>_cx.D[d].ev),hi=E.filter(e=>e.imp===3).length,me=E.filter(e=>e.mine).length,t=cxToday();
  if(mt)mt.textContent=`${a>t?'下週 ':''}${cxMd(a)} – ${cxMd(b)}，台北時間${hi?`，重要 ${hi} 件`:''}${me?`，你的自選股 ${me} 件`:''}${_cx.oe?`，沿用 ${new Date(ds.reduce((m,d)=>_cx.D[d].at<m.at?_cx.D[d]:m,_cx.D[a]).t0).toISOString().slice(11,16)} 取得的內容`:''}`;
  el.innerHTML=stM()?cxRows(ds.filter(d=>d>=t),d=>_cx.D[d].ev,1)||`<p class="cx-0">${cxMiss()?'還有名單沒取得，目前沒有找到這週重要的事件。':'這週沒有重要的事件。'}</p>`:`<div class="cx-g" role="group" aria-label="這一週，選一天到財經日曆看細節">${ds.map(d=>cxCell(d,1,0,1)).join('')}</div>`;}
function cxOpen(d,id,many){_cx.v='week';_cx.sel=d;_cx.o=null;go('calendar');if(id)cxGo(d,id,many);}
/*lazy:end*/
