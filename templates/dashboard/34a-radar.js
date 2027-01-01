/*lazy:start mkt*/
// ===== 2026-12-20 基本面雷達改版（續）：名單欄位與排序、自訂條件、成長×估值地圖（canvas）、個股摘要各區塊 =====
/* 介面狀態另放 _f7（_x7 已有月曆、回測等其他頁面的欄位，避免撞名）。lim＝名單目前顯示幾檔；sk／sd＝排序欄與方向（-1 高到低）；
   q／sec／mk／c＝搜尋、產業、市場、自訂數值條件；map＝地圖展開；sheet＝手機／平板底部摘要是否開著 */
const F7_PAGE=50;
const f7Pg=()=>window.innerWidth<=640?25:window.innerWidth<1100?30:F7_PAGE;   /* 手機一次 25 檔、平板 30 檔（版面計算量與捲動長度都減半），桌機 50 檔 */
/* 數字格式：與 v5F 相同結果（千分位、固定小數、四捨五入成 0 不顯示 -0），但重用格式器（名單每格都要格式化，v5F 每次新建較慢） */
const _f7NF={};
function f7F(v,dg){const n=v5Num(v);if(n==null)return '—';const f=_f7NF[dg]||(_f7NF[dg]=new Intl.NumberFormat('en-US',{minimumFractionDigits:dg,maximumFractionDigits:dg}));const t=f.format(n);return /^-0(\.0+)?$/.test(t)?t.slice(1):t;}
var _f7={lim:0,sk:'yoy',sd:-1,q:'',sec:'',mk:'',c:{},map:null,sheet:false,cols:null,L:[],pts:[]};
const f7Mob=()=>!!(window.matchMedia&&window.matchMedia('(max-width: 1099px)').matches);
const f7Pc=v=>`<span class="${v5C(v)}">${x6Pct(v)}</span>`;
const f7P1=v=>`<span class="${v5C(v)}">${v==null||!isFinite(v)?'—':(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(1)+'%'}</span>`;   /* 名單用小數 1 位（摘要面板 2 位） */
const f7Skel=()=>'<div class="skel-wrap rd-skel"><i class="skel"></i><i class="skel s2"></i></div>';
function f7Med(a){a=a.filter(v=>v!=null&&isFinite(v)).sort((x,y)=>x-y);const n=a.length;if(!n)return null;return n%2?a[(n-1)/2]:(a[n/2-1]+a[n/2])/2;}
/* 同業基準：雷達名單內同產業的中位數（本益比、淨值比只算正值；殖利率排除 >15% 待核對值；有效資料未滿 5 檔不算，顯示「—」）。
   名單換新一份才重算（依陣列本身判斷） */
function f7Stats(){const A=_x7.f||[];if(_f7.stA===A&&_f7.st)return _f7.st;
  const mk=()=>({n:0,pe:[],pb:[],yld:[],yoy:[]}),push=(o,r)=>{o.n++;if(r.pe>0)o.pe.push(r.pe);if(r.pb>0)o.pb.push(r.pb);if(r.yield!=null&&!r.yield_anomaly)o.yld.push(r.yield);if(r.yoy!=null)o.yoy.push(r.yoy);};
  const g={},all=mk();A.forEach(r=>{push(all,r);if(r.sector)push(g[r.sector]=g[r.sector]||mk(),r);});
  const red=o=>{const x={n:o.n};['pe','pb','yld','yoy'].forEach(k=>{x[k+'N']=o[k].length;x[k]=o[k].length>=5?f7Med(o[k]):null;});return x;};
  const by={};for(const k in g)by[k]=red(g[k]);_f7.st={by,all:red(all)};_f7.stA=A;return _f7.st;}
const f7Rel=r=>{const s=r.sector&&f7Stats().by[r.sector];return r.pe>0&&s&&s.pe>0?r.pe/s.pe:null;};
function f7RelTxt(r){const v=f7Rel(r);if(v==null)return '—';const s=f7Stats().by[r.sector];return `<span class="${v<1?'rd-lo':''}" title="產業中位 ${v5F(s.pe,1)} 倍（${s.peN} 檔）">${v.toFixed(2)}×</span>`;}
function f7YldTxt(r){return r.yield==null?'—':r.yield_anomaly?`<span class="o-tag warn" title="殖利率 >15%，多為除權息基準/面額/拆分/幣別/單位等資料問題，待核對；不列為高殖利率">${v5FP(r.yield,1)} 待核對</span>`:v5Yld(r.yield);}
/* 名單欄位：[鍵, 標題, 排序取值, 顯示, 預設排序方向（1 低到高）, 說明] */
const F7_COLS=[
  ['rev','月營收（億）',r=>r.revenue_yi,r=>f7F(r.revenue_yi,1),-1,'最新一期單月營收，單位億元'],
  ['yoy','單月年增',r=>r.yoy,r=>f7P1(r.yoy),-1,'與去年同月相比'],
  ['mom','月增',r=>r.mom,r=>f7P1(r.mom),-1,'與上個月相比'],
  ['cum','累計年增',r=>r.cum_yoy,r=>f7P1(r.cum_yoy),-1,'今年 1 月累計到當月，與去年同期相比'],
  ['pe','本益比',r=>r.pe>0?r.pe:null,r=>r.pe>0?f7F(r.pe,1):'—',1,'證交所／櫃買中心每日公布；虧損或未公布顯示「—」'],
  ['per','本益比 / 產業',r=>f7Rel(r),r=>f7RelTxt(r),1,'本檔本益比 ÷ 同產業中位數；低於 1 表示低於同業中位數'],
  ['pb','淨值比',r=>r.pb,r=>r.pb?f7F(r.pb,2):'—',1,'股價淨值比'],
  ['yld','殖利率',r=>r.yield==null||r.yield_anomaly?null:r.yield,r=>f7YldTxt(r),-1,'現金殖利率；超過 15% 標待核對、不參與排序'],
  ['gm','毛利率',r=>r.gm,r=>f7FP(r.gm),-1,'今年累計，毛利 ÷ 營收'],
  ['om','營業利益率',r=>r.om,r=>f7FP(r.om),-1,'今年累計，營業利益 ÷ 營收'],
  ['eps','累計 EPS',r=>r.eps,r=>`<span class="${r.eps<0?'down':''}">${f7F(r.eps,2)}</span>`,-1,'今年累計每股盈餘，單位元'],
  ['cap','市值（億）',r=>r.cap,r=>f7F(r.cap,r.cap>=100?0:1),-1,'收盤價 × 已發行普通股數，單位億元'],
  ['m20','20 日線',r=>r.m20,r=>r.m20==null?'—':r.m20?'站上':'未站上',-1,'收盤價是否高於 20 日均線；期間內有除權息等價格調整的不判斷'],
  ['m60','60 日線',r=>r.m60,r=>r.m60==null?'—':r.m60?'站上':'未站上',-1,'收盤價是否高於 60 日均線；期間內有除權息等價格調整的不判斷'],
  ['h60','60 日新高',r=>r.h60,r=>r.h60==null?'—':r.h60?'是':'否',-1,'收盤價高於前 60 個交易日的最高收盤價'],
  ['vr','量比',r=>r.vr,r=>r.vr==null?'—':f7F(r.vr,2),-1,'當日成交量 ÷ 前 20 個交易日平均'],
  ['fs','外資連買賣',r=>r.fs,r=>f7Stk(r.fs),-1,'外資連續買超或賣超的交易日數，最多數到 10 天'],
  ['ts','投信連買賣',r=>r.ts,r=>f7Stk(r.ts),-1,'投信連續買超或賣超的交易日數，最多數到 10 天'],
  ['score','分數',r=>r.score,r=>r.score==null?'—':`<span class="rd-sc"><span class="rd-scb"><i style="width:${Math.max(0,Math.min(100,r.score))}%"></i></span><b>${r.score}</b></span>`,-1,'營收成長＋估值綜合分（0–100），只是排序參考']];
const f7FP=v=>v==null?'—':f7F(v,1)+'%';
const f7Stk=v=>v==null?'—':!v?'0 天':`<span class="${v>0?'up':'down'}">${v>0?'買':'賣'} ${Math.abs(v)}${Math.abs(v)>=10?' 天以上':' 天'}</span>`;
const F7_TC=['m20','m60','h60','vr','fs','ts'];   /* 1/1 技術與籌碼：官方收盤後資料 */
const F7_OFF=['mom','pb','gm','eps',...F7_TC];   /* 預設不顯示的欄位（可從「欄位」打開）；名單在桌機一屏放得下、不用左右捲 */
/* 手機每檔只放兩行：名稱與分數、單月年增與本益比與殖利率；其餘點開看摘要，或自己從「欄位」打開 */
const F7_OFF_M=['rev','mom','cum','per','pb','gm','om','eps','cap',...F7_TC];
/* 整欄都沒有值就不列（例如各產業有效資料都不到 5 檔，算不出「本益比 / 產業」） */
const f7Has=k=>k==='per'?(_x7.f||[]).some(r=>f7Rel(r)!=null):!['gm','om','eps','cap',...F7_TC].includes(k)||(_x7.f||[]).some(r=>r[k]!=null);
/* 名單整理時間：有時區就換成台北時間，只留 月/日 時:分 */
function f7When(s){s=String(s||'');const d=/(Z|[+-]\d\d:?\d\d)$/.test(s)&&s.includes(':')?new Date(s):null,t=d&&!isNaN(d)?new Date(+d+288e5).toISOString():s,m=/^\d{4}-(\d\d)-(\d\d)(?:[T ](\d\d:\d\d))?/.exec(t);return m?`${m[1]}/${m[2]}${m[3]?' '+m[3]:''}`:s;}
function f7Cols(){if(!_f7.cols){let v=null;try{v=JSON.parse(localStorage.getItem('f7Cols')||'null');}catch(e){}_f7.cols=Array.isArray(v)?v.filter(k=>F7_COLS.some(c=>c[0]===k)):F7_COLS.map(c=>c[0]).filter(k=>!(sb9Mobile()?F7_OFF_M:F7_OFF).includes(k));}
  return F7_COLS.filter(c=>(_f7.cols.includes(c[0])||sb9Mobile()&&c[0]===_f7.sk||!sb9Mobile()&&(_f7.c||{})[c[0]]!=null)&&f7Has(c[0]));}
/* 自訂條件（疊在預設條件上）：搜尋、產業、市場、F7_C 的數值條件；沒資料的公司不算符合數值條件 */
function f7Filt(o){o=o||{fp:_x7.fp,q:_f7.q,sec:_f7.sec,mk:_f7.mk,c:_f7.c};const P=F7_P.find(p=>p[0]===o.fp)||F7_P[0],q=String(o.q||'').trim().toLowerCase(),sec=o.sec,mk=o.mk,c=o.c||{},N=F7_C.filter(x=>c[x[0]]!=null).map(x=>[F7_COLS.find(k=>k[0]===x[0])[2],x[2],c[x[0]]]);
  return (_x7.f||[]).filter(r=>P[3](r)&&(!sec||r.sector===sec)&&(!mk||r.mk===mk)&&(!q||String(r.code).toLowerCase().includes(q)||String(r.name||'').toLowerCase().includes(q))
    &&N.every(([g,up,x])=>{const v=g(r);return v!=null&&isFinite(v)&&(up?v>=x:v>0&&v<=x);}));}
function f7Custom(){const o=[],c=_f7.c||{};if(_f7.q)o.push(['q','搜尋：'+_f7.q]);if(_f7.sec)o.push(['sec','產業：'+_f7.sec]);if(_f7.mk)o.push(['mk',f7MkName(_f7.mk)]);
  F7_C.forEach(x=>{if(c[x[0]]!=null)o.push([x[0],f7Yes(x)?x[1]:`${x[1]} ${x[2]?'≥':'≤'} ${c[x[0]]}${x[3]==='%'?'':' '}${x[3]}`]);});return o;}
/* 有設的條件，要看的市場整欄沒有資料：不能當成「沒有公司符合」。回傳 [條件名稱, 缺的市場, 是不是全缺] */
function f7NoD(o){o=o||{c:_f7.c,mk:_f7.mk};const A=_x7.f||[],c=o.c||{},H=o.mk&&A.length?[o.mk]:['TSE','OTC'].filter(m=>A.some(r=>r.mk===m));
  return F7_C.filter(x=>c[x[0]]!=null).map(x=>{const g=F7_COLS.find(k=>k[0]===x[0])[2],M=H.filter(m=>!A.some(r=>r.mk===m&&g(r)!=null));return[x[1],M,M.length===H.length];}).filter(x=>x[1].length);}
const f7NaNow=A=>f7NA(_x7.fp,A)||f7NoD().some(x=>x[2]);
const f7NoTxt=()=>f7NoD().map(x=>`（${x[2]?'':x[1].map(f7MkName).join('、')}${x[0]}資料暫時無法讀取）`).join('');
const f7Tie=(a,b)=>(b.score||0)-(a.score||0)||(b.yoy||0)-(a.yoy||0);
/* 排序：沒有資料的永遠排最後（不當成 0）；同值再依綜合分數、年增 */
function f7Sort(L){const k=_f7.sk||'score',d=_f7.sd||-1,col=F7_COLS.find(c=>c[0]===k),g=k==='code'?(r=>String(r.code)):col?col[2]:(r=>r.score);
  return L.map(r=>[g(r),r]).sort((a,b)=>{const x=a[0],y=b[0],xn=x==null||(typeof x==='number'&&!isFinite(x)),yn=y==null||(typeof y==='number'&&!isFinite(y));
    if(xn||yn)return xn&&yn?f7Tie(a[1],b[1]):xn?1:-1;const c=typeof x==='string'?x.localeCompare(y,'zh-Hant'):x-y;return c?c*d:f7Tie(a[1],b[1]);}).map(p=>p[1]);}
/* 條件寫進網址（12/31）：重新整理、分享都回到同一組條件；不認得的內容一律忽略 */
function f7Hash(){const o=f7SvNow('');delete o.n;if(o.p==='all')delete o.p;if(o.k==='score'&&o.o===-1){delete o.k;delete o.o;}const s=new URLSearchParams(o).toString();return '#radar'+(s?'/'+s:'');}
function f7FromHash(){const h=window._f7Hash;if(h==null)return;window._f7Hash=null;const u=new URLSearchParams(h),x={p:F7_P.some(p=>p[0]===u.get('p'))?u.get('p'):'all'};
  if((_x7.f||[]).some(r=>r.sector===u.get('s')))x.s=u.get('s');if(['TSE','OTC'].includes(u.get('m')))x.m=u.get('m');
  F7_C.forEach(k=>{const v=u.get(k[5]);if(v&&isFinite(+v))x[k[5]]=f7Cap(k[0],+v);});const s=f7SvSt(x),k=u.get('k');
  _x7.fp=x.p;Object.assign(_f7,{sec:s.sec,mk:s.mk,c:s.c,sk:k==='code'||F7_COLS.some(c=>c[0]===k)?k:'score',sd:u.get('o')==='1'?1:-1,toolsA:null});}
function f7Refresh(){if(window._curPage==='radar'&&location.hash!==f7Hash())try{hsRep(f7Hash(),'radar');}catch(e){}f7AdvN();const A=_x7.f||[],P=F7_P.find(p=>p[0]===_x7.fp)||F7_P[0],L=f7Sort(f7Filt());_f7.L=L;f7Rules(A,L,P);f7SvDraw();f7List(L,A);f7MapDraw();const g=document.querySelector('#f7-tools .rd-go');if(g)g.textContent=f7GoT();}
function f7GoT(){const A=_x7.f||[];return !A.length||f7NaNow(A)?'看結果':`看 ${f7Filt().length} 檔`;}      /* 條件面板會蓋住名單標題，檔數寫在按鈕上 */
// ---------- 我存的條件（12/27）：預設條件＋產業＋市場＋數值條件＋排序存成一組，最多 8 組；會員跟帳號同步，沒登入會員存在這台瀏覽器 ----------
const F7_SV=8;
/* 數值條件：[欄位鍵（同 F7_COLS）, 名稱, 1＝下限 0＝上限, 單位, 分組, 儲存代號（members._RADAR_NUM 白名單）, 命名用短稱] */
const F7_C=[['yoy','單月年增',1,'%','營收','y','年增'],['cum','累計年增',1,'%','營收','c','累計'],
  ['pe','本益比',0,'倍','估值','e','本益比'],['per','本益比 / 產業',0,'倍','估值','r','比同業'],['pb','淨值比',0,'倍','估值','b','淨值比'],['yld','殖利率',1,'%','估值','d','殖利率'],
  ['gm','毛利率',1,'%','獲利與規模','g','毛利'],['om','營業利益率',1,'%','獲利與規模','w','營益'],['eps','累計 EPS',1,'元','獲利與規模','q','EPS'],['cap','市值',1,'億','獲利與規模','v','市值'],
  ['m20','站上 20 日線',1,'','技術','t','20日線'],['m60','站上 60 日線',1,'','技術','u','60日線'],['h60','創 60 日新高',1,'','技術','h','60日高'],['vr','量比',1,'倍','技術','x','量比'],
  ['fs','外資連買',1,'天','籌碼','i','外資買'],['ts','投信連買',1,'天','籌碼','j','投信買']];
const F7_MX={fs:10,ts:10},f7Cap=(k,v)=>v!=null&&F7_MX[k]?Math.min(v,F7_MX[k]):v;   /* 連買天數最多數到 10 天：填更大的數字一律當成 10 */
const f7Yes=x=>!x[3];   /* 沒有單位的是「有／沒有」條件，用勾選 */
const f7CN=c=>F7_C.filter(x=>(c||{})[x[0]]!=null).length;
const f7SvMem=()=>!!(_me&&_me.user);
function f7SvGet(){let a=null;if(f7SvMem())a=(MyPrefs._server||{}).radar;else try{a=JSON.parse(localStorage.getItem('tsRadar')||'[]');}catch(e){}return Array.isArray(a)?a.filter(x=>x&&x.n&&F7_P.some(p=>p[0]===x.p)):[];}
function f7SvPut(a){if(f7SvMem()){if(!MyPrefs._ok){MyPrefs.load();toast('帳號裡存的條件還未取得，請過幾秒再按一次');return false;}MyPrefs.set({radar:a});}
  else try{localStorage.setItem('tsRadar',JSON.stringify(a));}catch(e){toast('這台瀏覽器不能儲存');return false;}return true;}
function f7SvNow(n){const c=_f7.c||{},o={n,p:_x7.fp||'all'};if(_f7.sec)o.s=_f7.sec;if(_f7.mk)o.m=_f7.mk;F7_C.forEach(k=>{if(c[k[0]]!=null)o[k[5]]=c[k[0]];});o.k=_f7.sk||'score';o.o=_f7.sd===1?1:-1;return o;}
const f7SvSt=x=>({fp:x.p,sec:x.s||'',mk:x.m||'',c:Object.fromEntries(F7_C.filter(k=>x[k[5]]!=null).map(k=>[k[0],x[k[5]]]))});
const f7SvKey=x=>JSON.stringify(['p','s','m',...F7_C.map(c=>c[5])].map(k=>x[k]??null));
function f7SvName(){const c=_f7.c||{},P=F7_P.find(p=>p[0]===_x7.fp);return ([_f7.sec?secS(_f7.sec):'',_x7.fp!=='all'&&P?P[1]:'',...F7_C.map(k=>c[k[0]]!=null?k[6]+(f7Yes(k)?'':c[k[0]]):''),_f7.mk?f7MkName(_f7.mk):''].filter(Boolean).join(' ')||'我的條件').slice(0,12).trim();}
function f7SvDraw(){const el=document.getElementById('f7-sv');if(!el)return;const A=_x7.f||[];if(!A.length){el.innerHTML='';return;}
  const L=f7SvGet(),cur=f7SvKey(f7SvNow('')),on=L.findIndex(x=>f7SvKey(x)===cur),can=on<0&&cur!==f7SvKey({p:'all'});
  const n=x=>f7NA(x.p,A)||F7_C.some(k=>x[k[5]]!=null&&(k[4]==='估值'&&_x7.fvm||!f7Has(k[0])))||f7NoD(f7SvSt(x)).some(k=>k[2])?'—':f7Filt(f7SvSt(x)).length;
  const old=document.getElementById('f7-svn');if(_f7.svo&&old&&can&&document.activeElement===old)return;if(!can)_f7.svo=false;
  el.innerHTML=(L.length?'<span class="rd-cl">我存的條件</span>':f7SvMem()&&MyPrefs._loaded&&!MyPrefs._ok?'<span class="rd-cl">存在帳號裡的條件本次無法讀取</span>':'')+L.map((x,i)=>`<span class="rd-svc${i===on?' on':''}"><button type="button" onclick="f7SvUse(${i})" aria-pressed="${i===on}">${v5E(x.n)}<small>${n(x)} 檔</small></button>${f7SvMem()?`<button type="button" class="nt" onclick="f7SvBell(${i})" aria-pressed="${x.a===1}" aria-label="「${v5E(x.n)}」有新公司符合時通知">通知${x.a===1?'已開':''}</button>`:''}<button type="button" class="x" onclick="f7SvDel(${i})" aria-label="刪除「${v5E(x.n)}」">${TS_IC.xs}</button></span>`).join('')
    +(can?_f7.svo?`<form class="rd-svf" onsubmit="event.preventDefault();f7SvAdd()"><input id="f7-svn" maxlength="12" value="${v5E(f7SvName())}" aria-label="條件名稱"><button type="submit" class="rd-btn">儲存</button><button type="button" class="rd-btn" onclick="_f7.svo=false;f7SvDraw()">取消</button></form>`:`<button type="button" class="rd-btn" onclick="_f7.svo=true;f7SvDraw();const i=document.getElementById('f7-svn');i.focus();i.select()">儲存目前條件</button>`:'');}
function f7SvAdd(){const e=document.getElementById('f7-svn'),n=((e||{}).value||'').replace(/[<>"'&\\]/g,'').trim().slice(0,12);if(!n){if(e)e.focus();return;}
  const a=f7SvGet(),i=a.findIndex(x=>x.n===n);if(i>=0)a[i]=Object.assign(f7SvNow(n),a[i].a===1?{a:1}:{});else{if(a.length>=F7_SV){toast(`最多存 ${F7_SV} 組，請先刪掉一組`);return;}a.push(f7SvNow(n));}
  if(f7SvPut(a)){_f7.svo=false;if(e)e.blur();toast(_f7.q?`已儲存「${n}」（搜尋文字不會一起存）`:`已儲存「${n}」`);f7SvDraw();}}
/* 新公司符合時列進收盤後彙整（後端 my_radar）；第一次比對只記名單不通知 */
function f7SvBell(i){const a=f7SvGet().map(x=>({...x})),x=a[i];if(!x)return;if(x.a===1)delete x.a;else x.a=1;
  if(f7SvPut(a)){toast(x.a===1?`「${x.n}」已開通知：交易日傍晚比對，第一次先記下目前的名單，之後有新公司符合就列進收盤後彙整`:`「${x.n}」已關閉通知`);f7SvDraw();const b=document.querySelectorAll('#f7-sv .nt')[i];if(b)b.focus();}}
function f7SvDel(i){const a=f7SvGet(),x=a[i];if(x&&f7SvPut(a.filter((_,j)=>j!==i))){toast(`已刪除「${x.n}」`);f7SvDraw();}}
function f7SvUse(i){const x=f7SvGet()[i];if(!x)return;const s=f7SvSt(x);if(s.sec&&!(_x7.f||[]).some(r=>r.sector===s.sec)){toast(`名單裡目前沒有「${s.sec}」的公司`);return;}Object.assign(_f7,{q:'',sec:s.sec,mk:s.mk,c:s.c,sk:F7_COLS.some(c=>c[0]===x.k)?x.k:'score',sd:x.o===1?1:-1,toolsA:null,svo:false});f7Set(x.p);}
// ---------- 頁首：一句當期重點＋資料日期 ----------
function f7Head(A){const el=document.getElementById('f7-head');if(!el)return;el.innerHTML='';
  const c={};A.forEach(r=>{if(r.period)c[r.period]=(c[r.period]||0)+1;});const pk=Object.keys(c).sort((a,b)=>c[b]-c[a])[0],v=_x7.fvd||{},vd=v.TSE&&v.TSE===v.OTC?x6Md(v.TSE):[v.TSE&&'上市 '+x6Md(v.TSE),v.OTC&&'上櫃 '+x6Md(v.OTC)].filter(Boolean).join('、')||'—';
  const Y=A.filter(r=>r.period===pk&&r.yoy!=null),up=Y.filter(r=>r.yoy>0).length,m=f7Med(Y.map(r=>r.yoy));
  pgSay('radar',pk&&Y.length?hdK(`${v5E(fmtMinguoYM(pk).replace('-',' 年 ').replace(/年 0?/,'年 '))} 月營收`,[['公司數',Y.length.toLocaleString('en-US')],['年增為正',up.toLocaleString('en-US'),'','/ '+Y.length.toLocaleString('en-US')],['年增率中位數',x6Pct(m),v5C(m)],['估值資料',v5E(vd),'',_x7.fvm?'部分缺漏':'收盤']]):'');}
// ---------- 自訂條件列 ----------
function f7Asof(g){const d=_f7.asof&&_f7.asof[g]||{},a=d.TSE,b=d.OTC;return !a&&!b?'資料日未取得':a===b?x6Md(a)+' 收盤後資料':[a&&'上市 '+x6Md(a),b&&'上櫃 '+x6Md(b)].filter(Boolean).join('、')+' 收盤後資料';}
function f7Tools(A){const el=document.getElementById('f7-tools');if(!el)return;if(_f7.toolsA===A&&el.firstChild)return;_f7.toolsA=A;
  const sc={};A.forEach(r=>{if(r.sector)sc[r.sector]=(sc[r.sector]||0)+1;});const secs=Object.keys(sc).sort((a,b)=>sc[b]-sc[a]||a.localeCompare(b,'zh-Hant'));
  if(_f7.sec&&!sc[_f7.sec])_f7.sec='';const c=_f7.c||{},n=f7CN(c);
  const num=([k,nm,up,u])=>{if(!u)return `<label class="rd-yes"><input type="checkbox" data-cf="${k}"${c[k]==null?'':' checked'}><span>${nm}</span></label>`;const lb=nm+(up?' ≥':' ≤');return `<label class="rd-num"><span>${lb}</span><input type="number" inputmode="decimal" step="any" data-cf="${k}" placeholder="不限" value="${c[k]==null?'':c[k]}" aria-label="${lb}（${u}）"><em>${u}</em></label>`;};
  const grp=[...new Set(F7_C.map(x=>x[4]))].map(g=>{const X=F7_C.filter(x=>x[4]===g&&f7Has(x[0]));return X.length?`<fieldset class="rd-ng"><legend>${g}</legend>${X.map(num).join('')}${g==='技術'||g==='籌碼'?`<small class="rd-nd">${f7Asof(g)}</small>`:''}</fieldset>`:'';}).join('');
  el.innerHTML=`<label class="rd-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg><input id="f7-q" type="search" placeholder="搜尋代號或名稱" aria-label="在名單中搜尋代號或名稱" autocomplete="off" spellcheck="false" value="${v5E(_f7.q)}"></label>
    <details class="rd-adv"><summary>條件${n+(_f7.sec?1:0)+(_f7.mk?1:0)?`<b>${n+(_f7.sec?1:0)+(_f7.mk?1:0)}</b>`:''}</summary><div class="rd-advb"><select id="f7-sec" class="rd-selx" aria-label="產業"><option value="">全部產業</option>${secs.map(s=>`<option value="${v5E(s)}"${s===_f7.sec?' selected':''}>${v5E(s)}（${sc[s]}）</option>`).join('')}</select>
    <div class="rd-seg" role="group" aria-label="市場">${[['','全部'],['TSE','上市'],['OTC','上櫃']].map(m=>`<button type="button" data-mk="${m[0]}" aria-pressed="${_f7.mk===m[0]}">${m[1]}</button>`).join('')}</div>
    ${grp}<div class="rd-af"><button type="button" class="rd-btn" data-act="clear">清除條件</button><button type="button" class="rd-btn rd-go" data-act="go">${f7GoT()}</button></div></div></details>`;}
// ---------- 名單 ----------
function f7List(L,A){const box=document.getElementById('f7-listc');if(!box)return;
  if(!_f7.lim)_f7.lim=f7Pg();const na=f7NaNow(A),n=Math.min(_f7.lim,L.length),cols=f7Cols(),sk=_f7.sk||'score',sd=_f7.sd||-1,cust=f7Custom().length;
  const lbl=sk==='code'?'代號':(F7_COLS.find(c=>c[0]===sk)||[0,'綜合分數'])[1],dir=sd<0?'高到低':'低到高';
  const so=[['score',-1,'綜合分數（高到低）'],['yoy',-1,'單月年增（高到低）'],['cum',-1,'累計年增（高到低）'],['mom',-1,'月增（高到低）'],['rev',-1,'月營收（大到小）'],['pe',1,'本益比（低到高）'],['per',1,'本益比 / 產業（低到高）'],['pb',1,'淨值比（低到高）'],['yld',-1,'殖利率（高到低）'],['gm',-1,'毛利率（高到低）'],['om',-1,'營業利益率（高到低）'],['eps',-1,'累計 EPS（高到低）'],['cap',-1,'市值（大到小）'],['vr',-1,'量比（高到低）'],['fs',-1,'外資連買天數（多到少）'],['ts',-1,'投信連買天數（多到少）'],['code',1,'代號']];
  const head=`<div class="o-ch"><div><h2>篩選結果</h2><span class="o-mt">${na?`依${lbl}排序　—`:`依${lbl}排序（${dir}），顯示 ${n} / ${L.length} 檔`}</span></div><div class="rd-lh">
    <select id="f7-sort" class="rd-selx rd-sortm" aria-label="排序方式">${so.filter(o=>f7Has(o[0])).map(o=>`<option value="${o[0]}:${o[1]}"${o[0]===sk&&o[1]===sd?' selected':''}>${o[2]}</option>`).join('')}${so.some(o=>o[0]===sk&&o[1]===sd)?'':`<option selected>${lbl}（${dir}）</option>`}</select>
    <details class="rd-colsel"><summary>欄位</summary><div class="rd-pop" role="group" aria-label="選擇名單顯示的欄位">${F7_COLS.filter(c=>f7Has(c[0])).map(c=>`<label><input type="checkbox" data-col="${c[0]}"${_f7.cols.includes(c[0])?' checked':''}>${c[1]}</label>`).join('')}</div></details></div></div>`;
  let body;
  if(L.length){const th=(k,t,tt)=>`<th scope="col" aria-sort="${k===sk?(sd<0?'descending':'ascending'):'none'}"><button type="button" class="rd-th" data-k="${k}"${tt?` title="${v5E(tt)}"`:''}>${t}<i aria-hidden="true">${k===sk?(sd<0?'↓':'↑'):''}</i></button></th>`;
    body=`<div class="rd-tw"><table class="rd-t"><caption class="sr">基本面篩選結果（點欄位標題可排序，點公司看右側摘要）</caption><thead><tr>${th('code','股票','依代號排序')}${cols.map(c=>th(c[0],c[1],c[5])).join('')}<th class="own-only" scope="col"><span class="sr">訊號</span></th></tr></thead><tbody>${L.slice(0,n).map(r=>{const me=r.code===_x7.sel;return `<tr class="${me?'sel':''}" data-c="${jsA(r.code)}" tabindex="0"${me?' aria-current="true"':''}><td class="rd-stk"><b>${v5E(r.name)}</b><small>${v5E(r.code)}　${v5E(secS(r.sector||'')||'產業 —')}${r.mk?'　'+f7MkName(r.mk):''}</small></td>${cols.map(c=>`<td data-l="${c[1]}"${c[0]==='score'?' class="rd-tsc"':''}>${c[3](r)}</td>`).join('')}<td class="own-only">${r.has_signal?'<span class="o-tag solid-up">訊號</span>':''}</td></tr>`;}).join('')}</tbody></table></div>${L.length>n?`<button type="button" class="rd-more" data-act="more">再顯示 ${Math.min(f7Pg(),L.length-n)} 檔（共 ${L.length} 檔）</button>`:''}`;}
  else body=_x7.fErr&&!A.length?v5Empty('基本面資料讀取失敗','這不代表沒有符合條件的股票。'+reBtn):na&&!f7NA(_x7.fp,A)?v5Empty('條件要用的資料暫時無法讀取',f7NoD().map(x=>x[0]).join('、')+'本次沒有資料，無法判斷；不代表沒有符合條件的股票。'):na?v5Empty('估值資料暫時無法讀取','本益比、殖利率本次無法讀取，這個條件無法判斷；不代表沒有符合條件的股票。'):v5Empty('沒有符合條件的股票',cust?'自訂條件可能太嚴，試著放寬或清除。':'');
  box.innerHTML=head+`<div class="o-cb">${body}</div>`;}
function f7MarkSel(){const c=jsA(_x7.sel);document.querySelectorAll('#f7-listc tr[data-c]').forEach(t=>{const on=t.dataset.c===c;t.classList.toggle('sel',on);if(on)t.setAttribute('aria-current','true');else t.removeAttribute('aria-current');});f7MapDraw();}
/* 手機／平板：摘要是底部面板（點公司才開、才載入個股財報；疊在側欄 z-index 300 之上）；桌機是右側固定欄 */
function f7Sheet(open){_f7.sheet=!!open;const s=document.getElementById('f7-side'),sc=document.getElementById('f7-scrim');if(!s)return;
  s.classList.toggle('open',_f7.sheet);if(sc)sc.classList.toggle('open',_f7.sheet);
  if(f7Mob()&&_f7.sheet){s.setAttribute('role','dialog');s.setAttribute('aria-modal','true');}else{s.removeAttribute('role');s.removeAttribute('aria-modal');}
  if(_f7.sheet){_f7.ret=document.activeElement;setTimeout(()=>{const h=document.getElementById('f7-sname');if(h&&_f7.sheet)try{h.focus({preventScroll:true});}catch(e){}},40);}
  else if(_f7.ret&&_f7.ret.isConnected){try{_f7.ret.focus({preventScroll:true});}catch(e){}_f7.ret=null;}}
let _f7T=0;
function f7Wire(el){if(el._f7w)return;el._f7w=1;
  el.addEventListener('click',e=>{const t=e.target;const k=t.closest('[data-k]');if(k){const key=k.dataset.k,col=F7_COLS.find(c=>c[0]===key);_f7.sd=key===_f7.sk?-_f7.sd:(key==='code'?1:col?col[4]:-1);_f7.sk=key;_f7.lim=f7Pg();f7Refresh();const b=document.querySelector(`#f7-listc [data-k="${key}"]`);if(b)b.focus();return;}
    const a=t.closest('[data-act]');if(a){const act=a.dataset.act;if(act==='more'){_f7.lim+=f7Pg();f7List(_f7.L,_x7.f||[]);}else if(act==='close')f7Sheet(false);else if(act==='retry'){delete _x7.fm[_x7.sel];f7Pick(_x7.sel,true);}else if(act==='maptg'){_f7.map=!_f7.map;f7MapCard(_x7.f||[]);}return;}
    if(t.closest('a,button,input,select,summary,label'))return;const tr=t.closest('tr[data-c]');if(tr)f7Pick(tr.dataset.c);});
  el.addEventListener('keydown',e=>{const tr=e.target.closest&&e.target.closest('tr[data-c]');if(tr&&e.target===tr&&(e.key==='Enter'||e.key===' ')){e.preventDefault();f7Pick(tr.dataset.c);}});
  el.addEventListener('change',e=>{const t=e.target;if(t.id==='f7-sort'){const [k,d]=String(t.value).split(':');if(!d)return;_f7.sk=k;_f7.sd=+d;_f7.lim=f7Pg();f7Refresh();}
    else if(t.dataset&&t.dataset.col){const s=new Set(_f7.cols);t.checked?s.add(t.dataset.col):s.delete(t.dataset.col);_f7.cols=F7_COLS.map(c=>c[0]).filter(k=>s.has(k));try{localStorage.setItem('f7Cols',JSON.stringify(_f7.cols));}catch(e){}const op=document.querySelector('#f7-listc .rd-colsel');f7List(_f7.L,_x7.f||[]);const np=document.querySelector('#f7-listc .rd-colsel');if(op&&op.open&&np){np.open=true;const cb=np.querySelector(`[data-col="${t.dataset.col}"]`);if(cb)cb.focus();}}});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&_f7.sheet)f7Sheet(false);});
  const tools=document.getElementById('f7-tools');if(tools){
    const later=fn=>{clearTimeout(_f7T);_f7T=setTimeout(fn,160);};
    tools.addEventListener('input',e=>{const t=e.target;if(t.id==='f7-q')later(()=>{_f7.q=t.value.trim();_f7.lim=f7Pg();f7Refresh();});
      else if(t.dataset.cf){const v=t.type==='checkbox'?(t.checked?'1':''):String(t.value).trim(),n=v===''?null:Number(v);_f7.c[t.dataset.cf]=n==null||!isFinite(n)?null:f7Cap(t.dataset.cf,n);if(F7_MX[t.dataset.cf]<n)t.value=F7_MX[t.dataset.cf];   /* 值馬上記，只有重畫延後：很快連改兩個條件時不會漏掉前一個 */
        later(()=>{_f7.q=(document.getElementById('f7-q')||{value:_f7.q||''}).value.trim();_f7.lim=f7Pg();f7Refresh();f7AdvN();});}});
    tools.addEventListener('change',e=>{if(e.target.id==='f7-sec'){_f7.sec=e.target.value;_f7.lim=f7Pg();f7Refresh();}});
    tools.addEventListener('click',e=>{const b=e.target.closest('[data-mk]');if(b){_f7.mk=b.dataset.mk;tools.querySelectorAll('[data-mk]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));_f7.lim=f7Pg();f7Refresh();return;}
      if(e.target.closest('[data-act="go"]')){const d=tools.querySelector('.rd-adv'),l=document.getElementById('f7-listc');if(d)d.open=false;if(l)l.scrollIntoView({block:'start'});return;}
      if(e.target.closest('[data-act="clear"]')){_f7.c={};_f7.sec=_f7.mk='';const s=document.getElementById('f7-sec');if(s)s.value='';tools.querySelectorAll('[data-mk]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.mk==='')));tools.querySelectorAll('[data-cf]').forEach(i=>{if(i.type==='checkbox')i.checked=false;else i.value='';});f7AdvN();f7Refresh();}});}
  const ru=document.getElementById('f7-rules');if(ru)ru.addEventListener('click',e=>{const b=e.target.closest('[data-act="unf"]');if(!b)return;const f=b.dataset.f,T=document.getElementById('f7-tools');
    if(f==='q'){_f7.q='';const i=document.getElementById('f7-q');if(i)i.value='';}else if(f==='sec'){_f7.sec='';const s=document.getElementById('f7-sec');if(s)s.value='';}
    else if(f==='mk'){_f7.mk='';if(T)T.querySelectorAll('[data-mk]').forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.mk==='')));}
    else{_f7.c[f]=null;const i=T&&T.querySelector(`[data-cf="${f}"]`);if(i){if(i.type==='checkbox')i.checked=false;else i.value='';}f7AdvN();}
    _f7.lim=f7Pg();f7Refresh();});
  /* 地圖：容器大小改變（旋轉、側欄收合、頁面從隱藏變顯示）就重畫；主題切換也重畫（顏色取自 CSS 變數） */
  let raf=0;const redraw=()=>{cancelAnimationFrame(raf);raf=requestAnimationFrame(()=>{f7MapDraw();if(!f7Mob()&&_f7.sheet)f7Sheet(false);if(!f7Mob()&&_x7.sel&&!_x7.fm[_x7.sel]&&document.getElementById('f7-side')&&document.getElementById('f7-side').offsetWidth)f7Pick(_x7.sel,true);});};
  if(window.ResizeObserver)new ResizeObserver(redraw).observe(document.getElementById('f7-mapc'));else window.addEventListener('resize',redraw);
  if(window.MutationObserver)new MutationObserver(redraw).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme','data-mp']});}
function f7AdvN(){const s=document.querySelector('#f7-tools .rd-adv summary');if(!s)return;const n=f7CN(_f7.c)+(_f7.sec?1:0)+(_f7.mk?1:0);s.innerHTML='條件'+(n?`<b>${n}</b>`:'');}
// ---------- 成長與估值分布（canvas：1,000 多個點不再各是一個 DOM 節點） ----------
function f7MapCard(A){const box=document.getElementById('f7-mapc');if(!box)return;if(_f7.map==null)_f7.map=true;
  box.hidden=!A.length;box.classList.toggle('rd-closed',!_f7.map);if(!A.length){box.innerHTML='';return;}
  const P=A.filter(r=>r.pe>0&&r.yoy!=null),nP=P.filter(r=>r.pe>45).length,nH=P.filter(r=>r.yoy>150).length,nL=P.filter(r=>r.yoy<-50).length,nNo=A.length-P.length,st=f7Stats().all;
  const edg=[nP?`本益比 >45 倍 ${nP} 檔畫在上緣`:'',nH?`年增 >150% ${nH} 檔畫在右緣`:'',nL?`年增 <−50% ${nL} 檔畫在左緣`:''].filter(Boolean).join('、');
  box.innerHTML=`<div class="o-ch"><div><h2>成長與估值分布</h2><span class="o-mt">一個圓點是一家公司：越右邊月營收成長越快，越下面本益比越低，圓點越大月營收越多（約 540 億以上畫一樣大）；深色是符合目前條件的。點一下看這家公司</span></div><button type="button" class="rd-tg" data-act="maptg" aria-expanded="${!!_f7.map}" aria-controls="f7-plot">${_f7.map?'收合地圖':'展開地圖'}</button></div>
    <div class="o-cb" id="f7-plot"${_f7.map?'':' hidden'}><div class="rd-plot"><canvas id="f7-cv" role="img" aria-label="營收成長與本益比散佈圖，共 ${P.length} 檔；鍵盤與報讀器請用下方名單"></canvas><div class="rd-tip" id="f7-tip" hidden></div></div>
    <p class="rd-note">${[st.yoy!=null&&st.pe!=null?`虛線＝名單中位數（年增 ${x6Pct(st.yoy)}、本益比 ${v5F(st.pe,1)} 倍）`:'',edg?'超出範圍：'+edg:'',nNo?`沒有本益比（虧損或未公布）的 ${nNo} 檔不在圖上`:''].filter(Boolean).join('。')}。</p></div>`;
  const cv=document.getElementById('f7-cv');
  cv.addEventListener('pointermove',e=>{if(e.pointerType!=='mouse')return;const p=f7Near(e,false),tip=document.getElementById('f7-tip');cv.style.cursor=p?'pointer':'default';if(!p){tip.hidden=true;return;}f7Tip(p);});
  cv.addEventListener('pointerleave',()=>{const t=document.getElementById('f7-tip');if(t)t.hidden=true;});
  cv.addEventListener('pointerdown',e=>{_f7.pt=e.pointerType;});
  cv.addEventListener('click',e=>{const p=f7Near(e,_f7.pt&&_f7.pt!=='mouse');if(p){if(_f7.pt!=='mouse')f7Tip(p);f7Pick(p.r.code);}});
  f7MapDraw();}
function f7Near(e,touch){const b=e.currentTarget.getBoundingClientRect(),x=e.clientX-b.left,y=e.clientY-b.top;let best=null,bd=1e9;
  for(let i=_f7.pts.length-1;i>=0;i--){const p=_f7.pts[i],d=Math.hypot(p.x-x,p.y-y)-p.rr;if(d<bd-.5){bd=d;best=p;}}return best&&bd<=(touch?16:4)?best:null;}
function f7Tip(p){const tip=document.getElementById('f7-tip'),pl=tip&&tip.parentElement;if(!tip)return;const r=p.r;
  tip.innerHTML=`<b>${v5E(r.name)}</b> <span>${v5E(r.code)}</span><br>單月年增 ${x6Pct(r.yoy)}　本益比 ${v5F(r.pe,1)} 倍<br>月營收 ${v5F(r.revenue_yi,1)} 億${p.cl?'<br><small>超出圖表範圍，畫在邊緣</small>':''}`;
  tip.hidden=false;const w=tip.offsetWidth,h=tip.offsetHeight,W=pl.clientWidth;tip.style.left=Math.max(4,Math.min(W-w-4,p.x-w/2))+'px';tip.style.top=(p.y-p.rr-h-8<4?p.y+p.rr+8:p.y-p.rr-h-8)+'px';}
function f7MapDraw(){const cv=document.getElementById('f7-cv');if(!cv||!_f7.map)return;const w=cv.parentElement.clientWidth;if(!w)return;
  const A=_x7.f||[],mob=w<560,h=mob?Math.round(Math.min(340,w*.92)):Math.round(Math.max(320,Math.min(420,w*.5))),dpr=Math.min(2,window.devicePixelRatio||1);
  if(cv.width!==Math.round(w*dpr)||cv.height!==Math.round(h*dpr)){cv.width=Math.round(w*dpr);cv.height=Math.round(h*dpr);}cv.style.height=h+'px';
  const g=cv.getContext('2d');if(!g)return;g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,w,h);
  const cs=getComputedStyle(cv),V=(n,d)=>(cs.getPropertyValue(n)||'').trim()||d,acc=V('--acc','#6f55e0'),ink=V('--ink','#111'),t3=V('--t3','#777'),line=V('--line','#e5e5e5'),bg=V('--s1','#fff'),sans=V('--sans','system-ui,sans-serif'),mono=V('--mono','ui-monospace,monospace');
  const L0=mob?38:50,R0=w-(mob?10:16),T0=16,B0=h-28,X=v=>L0+(Math.max(-50,Math.min(150,v))+50)/200*(R0-L0),Y=v=>B0-Math.max(0,Math.min(45,v))/45*(B0-T0);
  g.globalAlpha=.08;g.fillStyle=acc;g.fillRect(X(20),Y(15),R0-X(20),B0-Y(15));g.globalAlpha=1;
  g.lineWidth=1;g.strokeStyle=line;g.fillStyle=t3;g.font=`400 ${mob?10:11}px ${mono}`;g.textBaseline='middle';
  const xt=mob?[0,50,100,150]:[-40,0,40,80,120];xt.forEach(v=>{const x=Math.round(X(v))+.5;g.beginPath();g.moveTo(x,T0);g.lineTo(x,B0);g.stroke();g.textAlign=X(v)>=R0-1?'right':'center';g.fillText((v>0?'+':'')+v+'%',x,h-10);});
  g.textAlign='right';[0,10,20,30,40].forEach(v=>{const y=Math.round(Y(v))+.5;g.beginPath();g.moveTo(L0,y);g.lineTo(R0,y);g.stroke();g.fillText(v+' 倍',L0-6,y);});
  const st=f7Stats().all;g.setLineDash([4,4]);g.strokeStyle=t3;g.globalAlpha=.7;if(st.yoy!=null){const x=Math.round(X(st.yoy))+.5;g.beginPath();g.moveTo(x,T0);g.lineTo(x,B0);g.stroke();}if(st.pe!=null){const y=Math.round(Y(st.pe))+.5;g.beginPath();g.moveTo(L0,y);g.lineTo(R0,y);g.stroke();}g.setLineDash([]);g.globalAlpha=1;
  const hit=new Set((_f7.L||[]).map(r=>r.code)),pts=[];
  for(const r of A){if(!(r.pe>0)||r.yoy==null)continue;pts.push({r,x:X(r.yoy),y:Y(r.pe),rr:Math.min(mob?9:14,(mob?2.2:2.8)+Math.sqrt(Math.max(0,r.revenue_yi||0))*(mob?.3:.48)),h:hit.has(r.code),me:r.code===_x7.sel,cl:r.yoy>150||r.yoy<-50||r.pe>45});}
  pts.sort((a,b)=>(a.me-b.me)||(a.h-b.h));_f7.pts=pts;
  const dots=(f,fill,al,stroke)=>{g.beginPath();for(const p of pts)if(f(p)){g.moveTo(p.x+p.rr,p.y);g.arc(p.x,p.y,p.rr,0,6.2832);}g.globalAlpha=al;g.fillStyle=fill;g.fill();if(stroke){g.globalAlpha=.9;g.lineWidth=.75;g.strokeStyle=stroke;g.stroke();}g.globalAlpha=1;};
  dots(p=>!p.h&&!p.me,t3,.2);dots(p=>p.h&&!p.me,acc,.55,bg);
  const me=pts.find(p=>p.me);if(me){g.beginPath();g.arc(me.x,me.y,me.rr+5,0,6.2832);g.globalAlpha=.22;g.fillStyle=acc;g.fill();g.globalAlpha=1;g.beginPath();g.arc(me.x,me.y,me.rr,0,6.2832);g.fillStyle=acc;g.fill();g.lineWidth=2;g.strokeStyle=ink;g.stroke();}
  /* 象限說明與股票名稱：名稱只標目前排序前幾名＋選中的公司，互相重疊或壓到說明文字就不標 */
  const fs=mob?10:11,boxes=[],put=(t,x,y,al,col,wt)=>{g.font=`${wt} ${fs}px ${sans}`;const tw=g.measureText(t).width;const x0=al==='right'?x-tw:al==='center'?x-tw/2:x;boxes.push([x0-2,y-fs/2-2,tw+4,fs+4]);g.textAlign=al;g.lineWidth=3;g.strokeStyle=bg;g.strokeText(t,x,y);g.fillStyle=col;g.fillText(t,x,y);};
  put('高成長　低估值',R0-6,B0-10,'right',acc,600);put('低成長　高估值',L0+6,T0+10,'left',t3,500);
  const lab=new Set(_x7.sel?[_x7.sel]:[]);
  [...pts].reverse().filter(p=>lab.has(p.r.code)&&(p.h||p.me)).sort((a,b)=>b.me-a.me).forEach(p=>{const t=String(p.r.name||p.r.code);g.font=`${p.me?600:500} ${fs}px ${sans}`;const tw=g.measureText(t).width,x0=Math.max(L0,Math.min(R0-tw,p.x-tw/2)),y=p.y-p.rr-fs/2-4,bx=[x0-2,y-fs/2-2,tw+4,fs+4];
    if(!p.me&&(y<T0||boxes.some(b=>bx[0]<b[0]+b[2]&&bx[0]+bx[2]>b[0]&&bx[1]<b[1]+b[3]&&bx[1]+bx[3]>b[1])))return;put(t,x0,Math.max(T0,y),'left',ink,p.me?600:500);});}
// ---------- 個股摘要：各區塊 ----------
const f7Kp=(lb,v,sub)=>`<div class="rd-k"><span>${lb}</span><b>${v}</b><small>${sub}</small></div>`;
/* 與同業比較：本檔、同產業中位數、全名單中位數＋產業內排名（全部取自同一份雷達名單，日期與名單相同） */
function f7Peer(r,vd){const st=f7Stats(),s=r.sector?st.by[r.sector]:null,a=st.all,yv=r.yield==null||r.yield_anomaly?null:r.yield,peers=r.sector?(_x7.f||[]).filter(x=>x.sector===r.sector):[];
  const rel=(v,m,pp)=>{if(v==null||m==null)return '';if(pp){const d=v-m;return `<small class="rd-cmp">${Math.abs(d)<.05?'與同業相當':(d>0?'高於':'低於')+'同業 '+Math.abs(d).toFixed(1)+' 個百分點'}</small>`;}if(!(m>0))return '';const d=(v/m-1)*100;return `<small class="rd-cmp">${Math.abs(d)<1?'與同業相當':(d>0?'高於':'低於')+'同業 '+Math.abs(d).toFixed(0)+'%'}</small>`;};
  const row=(lb,v,k,fmt,pp)=>`<tr><th scope="row">${lb}</th><td><b>${v==null?'—':fmt(v)}</b>${s?rel(v,s[k],pp):''}</td><td>${s&&s[k]!=null?fmt(s[k]):`<span title="${s?'同產業有效資料 '+s[k+'N']+' 檔，未滿 5 檔不算':'沒有產業別'}">—</span>`}</td><td>${a[k]!=null?fmt(a[k]):'—'}</td></tr>`;
  const x1=v=>v5F(v,1)+' 倍',x2=v=>v5F(v,2)+' 倍',pc=v=>v5FP(v,2),sp=v=>x6Pct(v);
  const rk=(arr,v,asc)=>{if(v==null)return null;const vs=arr.filter(x=>x!=null);return vs.length>=2?{k:vs.filter(x=>asc?x<v:x>v).length+1,n:vs.length}:null;},ry=rk(peers.map(x=>x.yoy),r.yoy,false),rp=rk(peers.map(x=>x.pe>0?x.pe:null),r.pe>0?r.pe:null,true);
  return `<h3 class="rd-h3">與同業比較</h3><p class="rd-sub">${s?`同業＝雷達名單內「${v5E(r.sector)}」${s.n} 檔（不含金融股、月營收未滿 1 億）；有效資料未滿 5 檔不算中位數。`:'這檔沒有產業別資料，只能和全名單比較。'}估值 ${vd?x6Md(vd):'—'}、月營收 ${r.period?v5E(fmtMinguoYM(r.period)):'—'}。</p>
    <div class="rd-tw"><table class="rd-pt"><thead><tr><th scope="col">指標</th><th scope="col">本檔</th><th scope="col">產業中位</th><th scope="col">全名單中位</th></tr></thead><tbody>${row('本益比',r.pe>0?r.pe:null,'pe',x1)}${row('股價淨值比',r.pb||null,'pb',x2)}${row(`殖利率${r.yield_anomaly?'（官方數值待核對）':''}`,yv,'yld',pc,true)}${row('單月營收年增',r.yoy,'yoy',sp,true)}</tbody></table></div>
    ${ry||rp?`<p class="rd-rank">${ry?`單月營收年增：產業內第 <b>${ry.k}</b> / ${ry.n}`:''}${ry&&rp?'　':''}${rp?`本益比由低到高：第 <b>${rp.k}</b> / ${rp.n}`:''}</p>`:''}`;}
/* 六面向逐項：每個面向的分數從哪幾項體檢算出來、各項數值、門檻與資料期別 */
function f7Axes(C,dims,roa,pp,r,_na){const ck=c=>`<li class="${c.ok===true?'ok':c.ok===false?'no':'na'}"><i aria-hidden="true">${c.ok===true?TS_IC.ck:c.ok===false?TS_IC.xs:'—'}</i><span>${v5E(c.n)}<span class="sr">：${c.ok===true?'通過':c.ok===false?'未通過':'不計入'}</span>${c.per?`<small>${v5E(c.per)}</small>`:''}</span><b>${c.val==null?'—':c.val}</b><em>${v5E(c.rule||'')}</em></li>`;
  const grp=G=>{const k=G.filter(c=>c.ok!=null);return {li:G.map(ck).join(''),f:k.length?`通過 ${k.filter(c=>c.ok).length} / ${k.length} 項：${k.filter(c=>c.ok).length} ÷ ${k.length} × 100（不適用、沒資料的項目不計）`:'這個面向的項目都沒有資料或不適用，不給分'};};
  const inf=(n,val,rule,per)=>`<li class="na"><i aria-hidden="true">—</i><span>${v5E(n)}${per?`<small>${v5E(per)}</small>`:''}</span><b>${val}</b><em>${v5E(rule)}</em></li>`;
  const rl=(C.M.roa||[]).slice(-1)[0]||{},roaS=roa==null?'—':v5FP(roa,2);
  const body=[grp(C.G[0][1]),grp(C.G[1][1]),grp(C.G[2][1]),{li:inf('ROA（季）',roaS,`${C.fin?'0.3%':'4%'} 換算為 100 分，按比例計（上限 100）`,rl.period||''),f:roa==null?'沒有 ROA 資料，不給分':`${roaS} ÷ ${C.fin?'0.3%':'4%'} × 100 = ${dims[3][1]}`},grp(C.G[3][1]),
    {li:pp.pctile!=null?inf('本益比近一年百分位',String(pp.pctile),'越低＝目前倍數在自己過去一年的低檔',(pp.n||'—')+' 個交易日'):inf('本益比',r.pe>0?v5F(r.pe,1)+' 倍':'—','≤ 15 倍 80 分、其餘 40 分',''),f:pp.pctile!=null?`100 − ${pp.pctile} = ${100-pp.pctile}`:dims[5][1]==null?'沒有本益比，不給分':'沒有近一年百分位，改用門檻分'}];
  return `<div class="rd-axes">${dims.map((d,i)=>`<details class="rd-ax"><summary><span class="rd-axn">${d[0]}</span><span class="rd-axb" aria-hidden="true"><i style="width:${d[1]==null?0:d[1]}%"></i></span><b>${d[1]==null?(_na(i)?'不適用':'—'):d[1]}</b></summary><ul>${body[i].li}</ul><p class="rd-axf">${body[i].f}</p></details>`).join('')}</div>`;}
/* 小型折線（季資料）：缺值斷線、不補；最後一點加圓點 */
function f7Spark(vals,w,h){w=w||104;h=h||30;const v=vals.map(x=>x==null||!isFinite(x)?null:+x),ok=v.filter(x=>x!=null);if(ok.length<2)return `<svg class="rd-sp" viewBox="0 0 ${w} ${h}" aria-hidden="true"></svg>`;
  let mn=Math.min(...ok),mx=Math.max(...ok);if(mn===mx){mn-=1;mx+=1;}const X=i=>2+i*(w-4)/(v.length-1),Y=x=>h-3-(x-mn)/(mx-mn)*(h-6);let d='',pen=false;
  v.forEach((x,i)=>{if(x==null){pen=false;return;}d+=(pen?'L':'M')+X(i).toFixed(1)+' '+Y(x).toFixed(1);pen=true;});const li=v.length-1-[...v].reverse().findIndex(x=>x!=null);
  return `<svg class="rd-sp" viewBox="0 0 ${w} ${h}" aria-hidden="true">${mn<0&&mx>0?`<path d="M2 ${Y(0).toFixed(1)}H${w-2}" stroke="var(--line2)" stroke-dasharray="2 2"/>`:''}<path d="${d}" fill="none" stroke="var(--acc)" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${X(li).toFixed(1)}" cy="${Y(v[li]).toFixed(1)}" r="2.6" fill="var(--acc)"/></svg>`;}
function f7RevTrend(fm){const h3='<h3 class="rd-h3">月營收趨勢</h3>';if(!fm)return h3+f7Skel();
  const of=fm.official,rv=of?f7OfRev(of.revenue):fm.revenue||{},M=v5Gap((rv.months||[]).filter(m=>m&&m.revenue!=null&&/^\d{4}-\d{2}$/.test(m.ym||'')),1,m=>m.ym,ym=>({ym,revenue:null,yoy:null,mom:null}));   /* 中間缺月留空格 */
  if(!M.length)return h3+'<p class="rd-na">月營收歷史暫時無法讀取（顯示「—」，不代表沒有營收）。</p>';
  const W=320,H=128,pl=4,pr=38,top=18,bot=22,n=M.length,bw=(W-pl-pr)/n,mx=Math.max(...M.map(m=>m.revenue))||1,Y0=H-bot,ys=M.map(m=>m.yoy).filter(x=>x!=null);
  let ymn=Math.min(0,...ys),ymx=Math.max(0,...ys);if(ymn===ymx)ymx=ymn+1;const YY=v=>top+(ymx-v)/(ymx-ymn)*(Y0-top);
  const bars=M.map((m,i)=>{const bh=Math.max(0,(Y0-top)*m.revenue/mx),x=pl+i*bw+bw*.16,last=i===n-1;return `<rect x="${x.toFixed(1)}" y="${(Y0-bh).toFixed(1)}" width="${(bw*.68).toFixed(1)}" height="${bh.toFixed(1)}" rx="2" fill="${last?'var(--acc)':'var(--t3)'}" fill-opacity="${last?.9:.28}"><title>${m.ym.replace('-','/')} 營收 ${v5Yi(m.revenue)}，年增 ${m.yoy==null?'—':x6Pct(m.yoy)}，月增 ${m.mom==null?'—':x6Pct(m.mom)}</title></rect>`;}).join('');
  let d='',pen=false;M.forEach((m,i)=>{if(m.yoy==null){pen=false;return;}d+=(pen?'L':'M')+(pl+i*bw+bw/2).toFixed(1)+' '+YY(m.yoy).toFixed(1);pen=true;});
  /* 兩種單位各標各的刻度：柱子的最高值標在左上，年增率的上下限與 0 標在右邊 */
  const ax=(x,y,t,a)=>`<text x="${x}" y="${y.toFixed(1)}" text-anchor="${a||'start'}" style="font:400 11px var(--mono);fill:var(--t3)">${t}</text>`,pt=v=>(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(0)+'%',Rv=ys.length?[[ymx,YY(ymx)],[ymn,YY(ymn)],...(ymn<0&&ymx>0&&YY(0)-top>13&&Y0-YY(0)>13?[[0,YY(0)]]:[])]:[];
  const lm=M[n-1],lab=[0,Math.floor((n-1)/2),n-1].filter((x,i,a)=>a.indexOf(x)===i).map(i=>`<text x="${(pl+i*bw+bw/2).toFixed(1)}" y="${H-6}" text-anchor="${i===0?'start':i===n-1?'end':'middle'}" style="font:400 11px var(--mono);fill:var(--t3)">${M[i].ym.replace('-','/')}</text>`).join('');
  return h3+`<div class="rd-chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="近 ${n} 個月月營收柱狀圖與年增率折線，最新 ${lm.ym.replace('-','/')} 營收 ${v5Yi(lm.revenue)}、年增 ${lm.yoy==null?'—':x6Pct(lm.yoy)}">${bars}${ymn<0?`<path d="M${pl} ${YY(0).toFixed(1)}H${W-pr}" stroke="var(--t3)" stroke-opacity=".5" stroke-dasharray="3 3"/>`:''}${d?`<path d="${d}" fill="none" stroke="var(--ink)" stroke-width="1.5" stroke-linejoin="round"/>`:''}${ax(pl,10,'最高 '+v5Yi(mx))}${Rv.map(v=>ax(W-pr+5,v[1]+3.5,pt(v[0]))).join('')}${lab}</svg>
    <div class="rd-leg"><span><i class="b"></i>月營收</span><span><i class="l"></i>單月年增率</span></div></div>
    <div class="rd-kp rd-kp3">${f7Kp('最新月營收',v5Yi(lm.revenue),lm.ym.replace('-','/'))}${f7Kp('近 3 月均年增',f7Pc(rv.yoy_3m_avg),'3 個月都有才算')}${f7Kp('今年累計年增',f7Pc(rv.ytd_yoy),of?'官方累計金額相比':'各月都齊才算')}</div>
    <p class="rd-src">${of?'證交所、櫃買中心每月公布':'FinMind 月營收（彙整公開資訊觀測站）'}，近 ${n} 個月，至 ${lm.ym.replace('-','/')}${rv.stale?'；這次沒更新，沿用較早的資料':''}。${of?'':'名單上的月營收與年增取自證交所／櫃買中心，兩邊期別可能差一個月。'}</p>`;}
/* 會員的重點數據：官方最新一季（損益是今年累計、資產負債是季末），名單沒有的欄位顯示「—」 */
function f7OfKey(r,of){const Q=((of||{}).quarters||{}).quarters||[],B=[...Q].reverse().find(q=>q.debt!=null||q.current!=null||q.bvps!=null)||{},I=[...Q].reverse().find(q=>(q.cum||{}).eps!=null||q.roe_ytd!=null)||{},pn=q=>q?q.slice(0,4)+' '+q.slice(4):'',P=_x7.fin,cd=(_x7.capd||{})[r.mk],
    s=(n,v,m)=>`<div class="o-stat">${n}<b>${v}</b>${m?`<small>${v5E(m)}</small>`:''}</div>`,pc=v=>v==null?'—':v5FP(v,1),cm=P?pn(P)+' 累計':'',ne=B.equity!=null&&B.equity<=0;
  return `<h3 class="rd-h3">財報重點</h3><div class="o-inset rd-stats">${s('毛利率',pc(r.gm),r.gm==null?'':cm)}${s('營業利益率',pc(r.om),r.om==null?'':cm)}${s('每股盈餘',r.eps==null?'—':v5F(r.eps,2)+' 元',r.eps==null?'':cm)}${s('ROE',ne?'不適用':pc(I.roe_ytd),ne?'淨值為負':I.roe_ytd==null?'':pn(I.period)+' 累計')}${s('負債比率',pc(B.debt),B.debt==null?'':pn(B.period)+' 季末')}${s('流動比率',pc(B.current),B.current==null?'':pn(B.period)+' 季末')}${s('每股淨值',B.bvps==null?'—':v5F(B.bvps,2)+' 元',B.bvps==null?'':pn(B.period)+' 季末')}${s('市值',r.cap==null?'—':v5F(r.cap,r.cap>=100?0:1)+' 億',r.cap==null||!cd?'':x6Md(cd)+' 收盤')}</div>
    <p class="rd-src">證交所、櫃買中心與公開資訊觀測站的公開資料。累計＝今年 1 月到該季，還沒換算成一年。市值＝收盤價 × 已發行普通股數。</p>`;}
/* 站內存的官方月營收、逐季財報（12/28）換成同一種格式；沒有的月份、季度留空。金額原單位千元 */
function f7OfRev(t){const M=((t||{}).months||[]),l=M.slice(-3),y=l.map(m=>m.yoy);return {months:M.map(m=>({ym:m.period,revenue:m.revenue==null?null:m.revenue*1e3,yoy:m.yoy,mom:m.mom})),yoy_3m_avg:l.length===3&&y.every(v=>v!=null)?y.reduce((a,v)=>a+v,0)/3:null,ytd_yoy:M.length?M[M.length-1].cum_yoy:null};}
function f7OfInc(t){const Q=((t||{}).quarters||[]),by={};Q.forEach(q=>by[q.period]=q);const ly=q=>(by[(+q.period.slice(0,4)-1)+q.period.slice(4)]||{}).eps,e=(t||{}).eps_ttm;
  return {quarters:Q.map(q=>({date:q.period.slice(0,4)+'-'+{Q1:'03-31',Q2:'06-30',Q3:'09-30',Q4:'12-31'}[q.period.slice(4)],gm:q.gm,om:q.om,nm:q.nm,eps:q.eps,eps_yoy:q.eps!=null&&ly(q)>0?(q.eps/ly(q)-1)*100:null})),eps_ttm:e?e.value:null};}
function f7QTrend(fm,C){const of=fm&&fm.official,h3=`<h3 class="rd-h3">${of?'單季獲利':'近 8 季獲利'}</h3>`;if(!fm)return h3+f7Skel();
  const inc=of?f7OfInc(of.quarters):fm.income||{},Q=(inc.quarters||[]).filter(q=>q&&/^\d{4}-\d{2}-\d{2}$/.test(q.date||''));if(of&&Q.filter(q=>q.eps!=null||q.gm!=null||q.nm!=null).length<2)return '';if(!Q.length)return h3+'<p class="rd-na">季報資料暫時無法讀取（顯示「—」）。</p>';
  const fin=C?C.fin:false,ql=d=>d.slice(0,4)+'Q'+Math.ceil(+d.slice(5,7)/3),last=Q[Q.length-1],ly=Q.find(q=>q.date.slice(5)===last.date.slice(5)&&+q.date.slice(0,4)===+last.date.slice(0,4)-1);
  const pp=k=>last[k]!=null&&ly&&ly[k]!=null?last[k]-ly[k]:null,row=(lb,k,na,val,chg)=>`<tr><th scope="row">${lb}</th><td>${na?'':f7Spark(Q.map(q=>q[k]))}</td><td><b>${na?'不適用':val}</b><small>${na?'金融業財報結構不同':chg}</small></td></tr>`;
  const ppT=k=>{const d=pp(k);return d==null?'去年同季 —':`較去年同季 ${d>0?'+':d<0?'−':''}${Math.abs(d).toFixed(1)} 個百分點`;};
  return h3+`<div class="rd-tw"><table class="rd-qt"><caption class="sr">近 8 季獲利趨勢</caption><thead><tr><th scope="col">指標</th><th scope="col">${ql(Q[0].date)}–${ql(last.date)}</th><th scope="col">${ql(last.date)}</th></tr></thead><tbody>
    ${row('毛利率','gm',fin,v5FP(last.gm,1),ppT('gm'))}${row('營業利益率','om',fin,v5FP(last.om,1),ppT('om'))}${row('淨利率','nm',false,v5FP(last.nm,1),ppT('nm'))}
    ${row('EPS（元）','eps',false,v5F(last.eps,2),`年增 ${last.eps_yoy==null?'—':v5SP(last.eps_yoy,1)}，近四季 ${inc.eps_ttm==null?'—':v5F(inc.eps_ttm,2)+' 元'}`)}</tbody></table></div>
    <p class="rd-src">${of?'官方季報。單季＝相鄰兩季累計相減，還沒存到上一季就留空；':'FinMind 綜合損益表（彙整公開資訊觀測站），單季，'}至 ${ql(last.date)}${inc.stale?'；這次沒更新，沿用較早的資料':''}。比率只在營收為正時計算；缺季不補。</p>`;}
function f7ValRange(fm,r){const h3='<h3 class="rd-h3">估值在近一年的位置</h3>';if(!fm)return h3+f7Skel();const of=fm.official,ov=(of||{}).valuation;if(of&&!ov)return '';const v=of?{ok:1,per:ov.pe,pbr:ov.pb,date:ov.to}:fm.valuation||{};
  const one=(lb,o)=>{if(!o||o.cur==null||o.min==null||o.max==null)return `<div class="rd-vr"><div class="rd-vrh"><span>${lb}</span><b>—</b></div><p class="rd-na">${of?'官方沒有公布目前數值（虧損沒有本益比）':'近一年資料不足（少於 30 個交易日或虧損）'}，不畫區間。</p></div>`;
    const sp=(o.max-o.min)||1,pos=x=>Math.max(0,Math.min(100,(x-o.min)/sp*100)).toFixed(1);
    return `<div class="rd-vr"><div class="rd-vrh"><span>${lb}</span><b>${v5F(o.cur,2)} 倍</b><small>${o.pctile==null?`已累積 ${o.n} 天`:`第 ${o.pctile} 百分位${o.n?`，${o.n} 天`:''}`}</small></div><div class="rd-rng" role="img" aria-label="${lb}${of?'':'近一年 '}${o.min} 到 ${o.max} 倍、中位數 ${o.median} 倍，目前 ${o.cur} 倍${o.pctile==null?'':`，位於第 ${o.pctile} 百分位`}"><i class="rd-rngm" style="left:${pos(o.median)}%"></i><i class="rd-rngc" style="left:${pos(o.cur)}%"></i></div><div class="rd-rngl"><span>低 ${v5F(o.min,1)}</span><span>中位 ${v5F(o.median,1)}</span><span>高 ${v5F(o.max,1)}</span></div></div>`;};
  if(!v.ok&&!v.per&&!v.pbr)return h3+'<p class="rd-na">估值歷史暫時無法讀取（顯示「—」）。</p>';
  if(of)return `<h3 class="rd-h3">估值區間</h3><p class="rd-sub">證交所、櫃買中心每日公布值，本站從 ${x6Md(ov.from)} 開始累積，至 ${x6Md(ov.to)}。滿 120 天才算百分位。</p>${one('本益比',v.per)}${one('股價淨值比',v.pbr)}`;
  return h3+`<p class="rd-sub">百分位越低＝目前倍數在自己過去一年的低檔。FinMind 每日估值（彙整證交所），百分位只用有數字的天數，至 ${v.date?x6Md(v.date):'—'}${v.stale?'；這次沒更新，沿用較早的資料':''}。</p>${one('本益比',v.per)}${one('股價淨值比',v.pbr)}`;}
/*lazy:end*/
