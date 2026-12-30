// ===== 2026-10-28 v5：個股研究依 Design 定稿（Research.dc.html／MResearch.dc.html）重做 =====
// 資料：/api/instruments/<code>（行情、日線、技術指標、法人、融資券、同業、公司資料）＋ /api/finmind/stock/<code>（財報、現金流、資產負債、股利、借券、當沖、外資持股、新聞）。
// 設計稿裡沒有資料來源的卡已改用其他真實資料替換或移除（2026-10-28），不放示意數字。
var _v5={d:null,fm:null,tab:'ov',per:'d',ov:'ma',sub:'macd',ix:null,cflow:'foreign'};
const v5E=v=>escH(v==null?'':String(v));
/* 2026-12-06：缺值統一判斷——null／undefined／''／空白字串／NaN／Infinity／布林一律是「沒有資料」（回傳 null），
   不再用 +x（會把 null、'' 變成 0，缺值被畫成 0） */
/* 只接受有限數字，或完整的十進位數字字串（不收陣列、物件、空白、'NaN'、'1,000' 這類會被 Number() 轉成假數字的值；Codex 第 5 輪） */
const v5Num=v=>{if(typeof v==='number')return isFinite(v)?v:null;if(typeof v!=='string')return null;const t=v.trim();if(!/^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(t))return null;const n=Number(t);return Number.isFinite(n)?n:null;};
/* 季末日期（YYYY-MM-DD）是否為連續季度：近四季合計前先確認中間沒有缺季 */
const v5QCont=ds=>{const m=ds.map(d=>{const k=v5QEnd(d);return k?(+k.slice(0,4))*12+(+k.slice(5,7)):null;});return m.every(v=>v!=null)&&m.every((v,i)=>!i||v-m[i-1]===3);};
/* 上一季的季末年月（YYYY-MM）：季增、ROE 變化一律用季別鍵找上一季，不拿相鄰資料列（中間缺季時會錯接） */
const v5PrevQ=d=>{const x=/^(\d{4})-(\d{2})/.exec(String(d||''));if(!x)return null;let n=(+x[1])*12+(+x[2])-1-3;return `${Math.floor(n/12)}-${String(n%12+1).padStart(2,'0')}`;};
const v5Qk=d=>String(d||'').slice(0,7);
/* 期別中間有缺就補一格空的（不把前後兩期排在一起）。step：1＝月、3＝季；key 讀期別、mk 做出空的那一格；最多補 24 格 */
function v5Gap(a,step,key,mk){const o=[],n=x=>{const m=/^(\d{4})-(\d{2})/.exec(String(key(x)||''));return m?m[1]*12+(+m[2])-1:null;};let p=null;
  (a||[]).forEach(x=>{const c=n(x);if(p!=null&&c!=null)for(let k=p+step,g=0;k<c&&g<24;k+=step,g++)o.push(mk(`${Math.floor(k/12)}-${String(k%12+1).padStart(2,'0')}`));o.push(x);if(c!=null)p=c;});return o;}
/* 近四季合計：從資料裡最新一季起，用季別鍵往回找連續四季；任一季不存在或該科目缺值就回傳 null（顯示「—」），不把缺值當 0 */
/* 季末日期只收 03-31／06-30／09-30／12-31（不是季末的列不採用）；同一季有兩列且數值不同 → 無法判定，該季視為缺值（Codex 第 5 輪） */
const v5QEnd=d=>{const m=/^(\d{4})-(03-31|06-30|09-30|12-31)(?:$|[T ])/.exec(String(d||'').trim());return m?m[1]+'-'+m[2].slice(0,2):null;};
const v5T4=(qs,f)=>{const by={},bad={};(qs||[]).forEach(x=>{const k=x?v5QEnd(x.date):null;if(!k)return;const v=v5Num(f(x));
    if(k in by&&by[k]!==v)bad[k]=1;else by[k]=v;});const ks=Object.keys(by).sort();if(!ks.length)return null;
  let k=ks[ks.length-1],s=0;for(let j=0;j<4;j++){const v=bad[k]?null:by[k];if(v==null)return null;s+=v;k=v5PrevQ(k);}return s;};
/* 自由現金流統一算法＝營業現金流 − |資本支出|（現金流量卡與財報體檢共用）；任一缺就 null。後端已用累計相減算好單季的就直接用（累計資本支出往下修的季度，前端自己取絕對值會算錯） */
const v5Fcf=x=>{const f=v5Num((x||{}).fcf);if(f!=null)return f;const o=v5Num((x||{}).ocf),c=v5Num((x||{}).capex);return o!=null&&c!=null?o-Math.abs(c):null;};
const v5F=(v,dg=2)=>{let n=v5Num(v);if(n==null)return '—';if(Number(Math.abs(n).toFixed(dg))===0)n=0;return n.toLocaleString('en-US',{minimumFractionDigits:dg,maximumFractionDigits:dg});};   /* 四捨五入成 0 不顯示 -0 */
const v5Pct=(a,b)=>{const x=v5Num(a),y=v5Num(b);return x==null||y==null||y===0?null:x/y*100;};   /* 缺值不當 0 算比例 */
/* 2026-12-03 隱私：一般會員的資金曲線是以 100 起算的指數、沒有新台幣損益 → 改顯示累計報酬% */
const v5EqRet=o=>{const e=((o&&o.equity_curve)||[]).map(x=>x&&typeof x==='object'?x.balance:x).filter(v=>typeof v==='number'&&v>0);return e.length>1?(e[e.length-1]/e[0]-1)*100:null;};
/* 2026-12-03：類股資料來源。上市、上櫃同一交易日同一行情階段 → 用合併的類股表；不同 → 改用單一市場自己的類股表
   （優先上市），並回傳標示文字，畫面註明「僅上市／僅上櫃」與日期，不跨日混算、也不整片空白。 */
// ★ 2026-12-03（財經觀察員 A19）：類股短名。原本只去掉結尾「業」，會把「塑膠工業」變成「塑膠工」；
// 「觀光事業」官方類股名稱已改為「觀光餐旅」（證交所 MI_INDEX 類股指數名稱）。只影響顯示。
function secS(v){const t=String(v==null?'':v);if(t==='觀光事業'||t==='觀光餐旅業')return '觀光餐旅';return t.replace(/工業$/,'').replace(/事業$/,'').replace(/業$/,'');}
function x6Sec(rk){
  const E={heat:[],sectors:[],lbl:'',only:null,vu:null};if(!rk||rk.error)return E;
  if((rk.heat||[]).length||(rk.sectors||[]).length)return {heat:rk.heat||[],sectors:rk.sectors||[],lbl:'',only:null,vu:rk.share_vol_unknown};
  const bm=rk.sectors_by_market||{},mk=((bm.TSE||{}).sectors||[]).length?'TSE':((bm.OTC||{}).sectors||[]).length?'OTC':null;
  if(!mk)return E;const b=bm[mk];
  return {heat:b.heat||[],sectors:b.sectors||[],only:mk,vu:b.share_vol_unknown,
    lbl:`僅${mk==='TSE'?'上市':'上櫃'} ${x6Md(b.date)}${b.phase==='intraday'?' 盤中':''}（上市、上櫃行情日期不同，不合併）`};
}
const v5S=(v,dg=0)=>{const n=v5Num(v);if(n==null)return '—';const r=Number(Math.abs(n).toFixed(dg));return (r===0?'':n>0?'+':'−')+v5F(Math.abs(n),dg);};
/* 2026-12-02 第三方複測：空值顯示「—」而不是「—%」 */
/* 數值＋單位：缺值只顯示「—」，不顯示「— 倍」 */
const v5U=(v,dg,u)=>{const t=v5F(v,dg);return t==='—'?t:t+' '+u;};
const v5SP=(v,dg=0)=>{const t=v5S(v,dg);return t==='—'?t:t+'%';},v5FP=(v,dg=2)=>{const t=v5F(v,dg);return t==='—'?t:t+'%';};
/* 2026-12-06（站主 12/04 同意）：殖利率 0＝官方值為 0（近一年未配息），顯示「0%（未配息）」；缺值（抓不到）才是「—」 */
const V5_YCAP=15;   /* 與後端 config.YIELD_ANOMALY_PCT 相同 */
const v5Yld=(v,dg=2)=>{const n=v5Num(v);if(n==null)return '—';return n===0?'0%（未配息）':v5FP(n,dg)+(n>V5_YCAP?' <small class="o-tag warn" title="官方數字，但高得不尋常，多為股價或股利基準不一致；核對前不列入排名">待核對</small>':'');};
const v5C=v=>{const n=v5Num(v);return n==null||n===0?'':(n>0?'up':'down');};
/* 金額（元）→ 兆／億。10 億以上取整數；不到 10 億取 1 位、不到 1 億取 2 位小數、不到 1,000 萬改用萬元（小型股不再全部顯示成「0 億」）；負號一律「−」 */
const v5Yi=v=>{const n=v5Num(v);if(n==null)return '—';const a=Math.abs(n);return a>=1e12?v5S(n/1e12,2).replace('+','')+' 兆':a>0&&a<1e7?v5F(n/1e4,0).replace('-','−')+' 萬':v5S(n/1e8,a>=1e9?0:a>=1e8?1:2).replace('+','')+' 億';};
/* 億元數值（不加單位）：|值| < 10 億取 1 位小數，其餘取整數；負號「−」、正數不加「+」、缺值「—」 */
const v5Yv=v=>{const n=v5Num(v);if(n==null)return '—';const y=n/1e8,a=Math.abs(y);if(a>0&&a<0.005)return (y<0?'>−':'<')+'0.01';return v5S(y,a>0&&a<0.1?2:a<10?1:0).replace('+','');};   /* 極小非零值不顯示成 0.0（Codex 第 7 輪 #9） */
/* 2026-12-06 站主：圖表要看得出數值。Y 軸整齊刻度（1／2／2.5／5 × 10 的次方），只回傳 [lo,hi] 內的刻度；
   v5YAx／v5YGr 產生左側刻度文字與格線（HTML 疊層，不放進 [data-fit] 欄位裡，避免被當成柱子）。px 由各圖自己的比例尺換算，和柱高同一套 */
const v5Ticks=(lo,hi,n=3)=>{lo=v5Num(lo);hi=v5Num(hi);if(lo==null||hi==null||!(hi>lo))return [];const raw=(hi-lo)/n,p=Math.pow(10,Math.floor(Math.log10(raw))),f=raw/p,st=(f<=1?1:f<=2?2:f<=2.5?2.5:f<=5?5:10)*p,out=[];
  for(let i=Math.ceil(lo/st-1e-9);i*st<=hi+st*1e-9&&out.length<12;i++)out.push(Number((i*st).toPrecision(12)));return out;};
const v5TkF=t=>{const st=t.length>1?Math.abs(t[1]-t[0]):1,e=Math.floor(Math.log10(st)+1e-9),m=Number((st/Math.pow(10,e)).toPrecision(6)),dg=Math.min(10,Math.max(0,-e+(Number.isInteger(m)?0:1)));return v=>v===0?'0':v5S(v,dg).replace('+','')||'0';};   /* 小數位依實際刻度間距決定，不同刻度不會印成同一個數字（Codex 第 7 輪 #9） */
const v5YAx=(t,yPx,f)=>{const L=t.map(f);return t.map((v,i)=>`<span class="v5-yt" style="top:${yPx(v).toFixed(1)}px">${L[i]}</span>`).join('')+`<span class="v5-ysz">${L.reduce((a,x)=>x.length>a.length?x:a,'')}</span>`;};   /* 隱形量尺：軸欄寬度跟著最長刻度，長的負數刻度不會凸出（Codex 第 7 輪 #11） */
const v5YGr=(t,yPx)=>t.map(v=>`<span class="v5-yg${v===0?' z':''}" style="top:${yPx(v).toFixed(1)}px"></span>`).join('');
const v5Empty=(t,m)=>`<div class="o-empty" style="min-height:120px"><b>${t}</b><p>${m}</p></div>`;
/* 12/26 UX-12：讀取失敗一律給「重新讀取」按鈕，act 是固定的函式呼叫字串，不放外部資料 */
const staleAt=t=>{const n=Number(t);return isFinite(n)&&n>1e9?new Date((n+8*3600)*1000).toISOString().slice(5,16).replace('-','/').replace('T',' '):String(t||'');};
const failBox=(t,m,act)=>`<div class="o-empty fail-box" role="alert"><b>${t}</b><p>${m}</p><button type="button" class="btn" onclick="${act}">重新讀取</button></div>`;
/* 官方補位這次重抓失敗、沿用前次資料時的標示（含原本取得時間，台北時間；Codex 第 7 輪 #5） */
const v5Stale=o=>{if(!o||!o.stale)return '';const t=v5Num(o.fetched_at);let w='';if(t!=null&&t>0){try{w=new Date(t*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}catch(e){w='';}}return '　沿用前次取得'+(w?'（'+v5E(w)+'）':'');};
/* 走勢線（依區間高低點縮放）：缺值斷開不畫、不當 0；全部相同時畫在中線；前後都缺的單點畫成一個點。
   回傳折線、面積路徑（viewBox 寬 W、上緣 t、下緣 b）與高低值；沒有任何有效值回傳 null */
function v5Spark(vals,W,t,b){const ok=vals.map(v5Num),f=ok.filter(v=>v!=null);if(!f.length)return null;const lo=Math.min(...f),hi=Math.max(...f),n=vals.length;
  const X=i=>(n>1?i*W/(n-1):W/2),Y=v=>hi===lo?(t+b)/2:t+(1-(v-lo)/(hi-lo))*(b-t),P=p=>p[0].toFixed(1)+','+p[1].toFixed(1);
  const segs=[];let cur=null;ok.forEach((v,i)=>{if(v==null){cur=null;return;}if(!cur)segs.push(cur=[]);cur.push([X(i),Y(v)]);});
  const line=segs.map(sg=>sg.map((p,j)=>(j?'L':'M')+P(p)).join(' ')+(sg.length===1?' l0.01,0':'')).join(' ');
  const area=segs.filter(sg=>sg.length>1).map(sg=>sg.map((p,j)=>(j?'L':'M')+P(p)).join(' ')+` L${sg[sg.length-1][0].toFixed(1)},${b} L${sg[0][0].toFixed(1)},${b} Z`).join(' ');
  return {line,area,lo,hi,n:f.length,flat:hi===lo};}
const v5PxN=raw=>raw?'未還原價':'還原價';
const v5Md=s=>v5E(String(s||'').slice(5,10).replace('-','/'));   /* 日期 → MM/DD（已跳脫） */
function v5Card(cls,title,mt,body,right,extra){return `<section class="o-card ${cls}"${extra||''}><div class="o-ch"><div><h2>${title}</h2>${mt?`<span class="o-mt">${mt}</span>`:''}</div>${right||''}</div><div class="o-cb">${body}</div></section>`;}
/* 2026-12-06 站主回報圖表數字看不清。兩個工具，都只作用在個股研究頁（v5-body）裡有標記的元素：
   ① svg[data-fixtext]：preserveAspectRatio="none" 的圖表被拉寬時，依實際縮放比例對 <text> 反向縮放（字形維持原尺寸）。
      只處理明確標記的 SVG（opt-in）；K 線圖畫布寬度＝容器實際寬度（1:1），十字線標籤是動態的，不經過這裡。
   ② [data-fit]：同一張圖裡的 HTML 數值／日期標籤（.v5-fl，data-fg 分組），依實際寬度防重疊、防出界：
      先縮字（從模板原本字級起、最小 8.5px）；首尾標籤凸出圖框就平移回框內；仍重疊就由最新一筆往回「隔筆顯示」，
      同一張圖的數值組與日期組用同一個間隔（數值上方一定有對應日期）；最後仍壓到別欄柱子的數值標籤單獨隱藏。
      被隱藏的數值在下方明細表都查得到。
   監看範圍只限研究頁容器；已處理且尺寸沒變的不重做；卡片寬度改變（轉向、縮放）時由 ResizeObserver 重算；
   字型（display=swap）換字後全部重算。 */
(function(){
  /* 標籤字級寫在注入的樣式（不寫 inline）：全站有「inline 9～11px 一律放大成 12.5px !important」的可讀性規則，
     inline 字級會被放大到超出圖框；放在 class 裡才是確定的起始字級，縮字時再由 fitRow 改 inline */
  try{if(!document.getElementById('v5-fit-css')){const st=document.createElement('style');st.id='v5-fit-css';st.textContent='.v5-fl{font-size:11px;line-height:14px}';(document.head||document.documentElement).appendChild(st);}}catch(e){}
  const SEL='svg[data-fixtext],[data-fit]',live=new Set();
  let mo=null,mroot=null,pend=0;
  const isSvg=t=>!!t.tagName&&t.tagName.toLowerCase()==='svg';
  /* [data-fit] 只看寬度（縮字會改變高度，不可因此再觸發自己）；SVG 寬高都看 */
  const szKey=(t,w,h)=>Math.round(w)+(isSvg(t)?'x'+Math.round(h):'');
  const run=t=>{try{if(isSvg(t))fix(t);else fitRow(t);}catch(e){}};
  const ro=window.ResizeObserver?new ResizeObserver(es=>{if(mroot&&!mroot.isConnected){release();return;}es.forEach(e=>{const t=e.target,cr=t.getBoundingClientRect(),k=szKey(t,cr.width,cr.height);
    if(t._v5sz===k)return;t._v5sz=k;run(t);});}):null;
  function fix(svg){const vb=svg.viewBox&&svg.viewBox.baseVal;if(!vb||!vb.width||!vb.height)return;const r=svg.getBoundingClientRect(),w=r.width,h=r.height;if(!w||!h)return;
    const kx=vb.width/w,ky=vb.height/h;svg.querySelectorAll('text').forEach(t=>{const x=parseFloat(t.getAttribute('x'))||0,y=parseFloat(t.getAttribute('y'))||0;
      t.setAttribute('transform',`translate(${x} ${y}) scale(${kx.toFixed(4)} ${ky.toFixed(4)}) translate(${-x} ${-y})`);});}
  function fitRow(box){
    const B=box.getBoundingClientRect();if(!B.width)return;
    const cols=[...box.children],g={};
    box.querySelectorAll('.v5-fl').forEach(l=>{if(l.dataset.fs0==null)l.dataset.fs0=l.style.fontSize||'';   // 第一次記住模板的原字級
      l.style.fontSize=l.dataset.fs0;l.style.visibility='';l.style.translate='';(g[l.dataset.fg||'_']=g[l.dataset.fg||'_']||[]).push(l);});
    const G=Object.values(g);if(!G.length)return;
    const colOf=l=>cols.findIndex(c=>c===l||c.contains(l));
    const slot=cols.map(c=>{const r=c.getBoundingClientRect();return r;});
    const bars=cols.map(c=>[...c.querySelectorAll('i')].map(b=>b.getBoundingClientRect()).filter(r=>r.width>0&&r.height>0));
    const ov=(a,b)=>a.left<b.right-.5&&b.left<a.right-.5&&a.top<b.bottom-.5&&b.top<a.bottom-.5;
    const on=l=>l.style.visibility!=='hidden'&&!!l.textContent.trim();
    /* 首尾標籤凸出圖框：用 CSS translate 平移回框內（不動 transform，保留標籤原本的置中方式） */
    const clamp=ls=>ls.forEach(l=>{l.style.translate='';if(!on(l))return;const r=l.getBoundingClientRect();if(!r.width)return;
      const dx=r.width>B.width?0:r.left<B.left?B.left-r.left:r.right>B.right?B.right-r.right:0;if(Math.abs(dx)>.3)l.style.translate=dx.toFixed(1)+'px 0';});
    /* 衝突＝與前一個顯示中的標籤距離不到 3px，或超出圖框左右邊界 */
    const clash=ls=>{clamp(ls);let prev=null;for(const l of ls){if(!on(l))continue;const r=l.getBoundingClientRect();if(!r.width)continue;
      if(r.left<B.left-.5||r.right>B.right+.5)return true;if(prev&&r.left<prev.right+3)return true;prev=r;}return false;};
    /* 縮字的條件再加一項：標籤比自己那一欄（含欄距）寬 */
    const gap=cols.length>1?Math.max(0,slot[1].left-slot[0].right):0;
    const wide=ls=>ls.some(l=>{if(!on(l))return false;const c=colOf(l);if(c<0||slot.length<2)return false;return l.getBoundingClientRect().width>slot[c].width+gap+.5;});
    G.forEach(ls=>{let fs=parseFloat(getComputedStyle(ls[0]).fontSize)||10;while((clash(ls)||wide(ls))&&fs>8.5){fs=Math.max(8.5,fs-.5);ls.forEach(l=>{l.style.fontSize=fs+'px';});}});
    /* 共同間隔：任一組仍衝突就整張圖一起加大間隔 */
    const n=Math.max(...G.map(ls=>ls.length));
    for(let st=2;st<=n&&G.some(clash);st++)G.forEach(ls=>ls.forEach((l,i)=>{l.style.visibility=((ls.length-1-i)%st===0)?'':'hidden';}));
    G.forEach(clamp);
    /* 最後檢查：顯示中的標籤若壓到別一欄的柱子（例如相鄰較高的柱），只隱藏那一個 */
    G.forEach(ls=>ls.forEach(l=>{if(!on(l))return;const c=colOf(l),r=l.getBoundingClientRect();if(!r.width||c<0)return;
      for(let j=Math.max(0,c-3);j<=Math.min(cols.length-1,c+3);j++){if((j!==c||l.classList.contains('v5-nl'))&&bars[j].some(b=>ov(r,b))){l.style.visibility='hidden';return;}}}));   /* 框線數字（.v5-nl）連同欄的柱也要避開 */
    /* 跨組最終檢查（Codex 第 5 輪）：所有顯示中的標籤依組別先後排優先序，壓到已顯示的標籤、或縮到最小仍比圖框寬，就隱藏 */
    const shown=[];G.forEach(ls=>ls.forEach(l=>{if(!on(l))return;const r=l.getBoundingClientRect();if(!r.width)return;
      if(r.width>B.width+.5||shown.some(q=>ov(r,q))){l.style.visibility='hidden';return;}shown.push(r);}));
  }
  /* 研究頁容器被移出畫面時（換頁），斷開監看、取消排定的掃描、清空集合，不保留舊節點（Codex 第 5 輪） */
  function release(){if(mo){mo.disconnect();mo=null;}if(pend){cancelAnimationFrame(pend);pend=0;}live.forEach(x=>{if(ro)ro.unobserve(x);x._v5obs=0;x._v5sz=null;});live.clear();mroot=null;}
  function prune(){live.forEach(x=>{if(!x.isConnected){if(ro)ro.unobserve(x);live.delete(x);x._v5obs=0;}});}
  function scan(root,force){root=root&&root.querySelectorAll?root:(mroot||document);prune();
    root.querySelectorAll(SEL).forEach(el=>{const r=el.getBoundingClientRect(),k=szKey(el,r.width,r.height);
      if(!force&&el._v5obs&&el._v5sz===k)return;el._v5sz=k;run(el);
      if(!el._v5obs&&ro){el._v5obs=1;live.add(el);ro.observe(el);}});}
  /* 只監看研究頁容器；只有新增了需要處理的元素才排一次掃描（K 線十字線、時鐘等更新不觸發） */
  function watch(root){if(!root||!window.MutationObserver)return;if(mroot===root&&mo)return;if(mo)mo.disconnect();mroot=root;
    mo=new MutationObserver(ms=>{let add=false,rem=false;for(const m of ms){if(m.removedNodes.length)rem=true;
        if(!add)for(const nd of m.addedNodes){if(nd.nodeType===1&&(nd.matches(SEL)||nd.querySelector(SEL))){add=true;break;}}}
      if(rem)prune();if(add&&!pend)pend=requestAnimationFrame(()=>{pend=0;scan(mroot);});});
    mo.observe(root,{childList:true,subtree:true});}
  try{if(document.fonts){const re=()=>{if(mroot&&mroot.isConnected)scan(mroot,true);};document.fonts.ready.then(re);document.fonts.addEventListener&&document.fonts.addEventListener('loadingdone',re);}}catch(e){}
  window.v5FixSvgText=(root)=>scan(root,true);window.v5FitWatch=watch;window.v5FitRelease=release;
})();
function v5Tl(group,opts,cur){return `<div class="r-tl">${opts.map(([k,n])=>`<button class="${k===cur?'on':''}" onclick="v5Set('${group}','${k}')">${n}</button>`).join('')}</div>`;}
/* 12/26 UX-5：分頁列固定在頂端；捲過報價後多一行名稱與價格，換分頁時回到該分頁開頭 */
let _v5Io=null;
function v5Stick(){if(_v5Io)_v5Io.disconnect();const t=document.getElementById('v5-stk0'),b=document.querySelector('.r-stick');if(!t||!b||!window.IntersectionObserver)return;
  _v5Io=new IntersectionObserver(es=>{const e=es[es.length-1],r=e.rootBounds;b.classList.toggle('stuck',!e.isIntersecting&&!!r&&e.boundingClientRect.top<=r.top);},{root:document.getElementById('content')});_v5Io.observe(t);}
function v5Set(g,k){_v5[g]=k;if(g==='per'){_v5.ys=null;v5Keep();}if(g==='ov'||g==='sub')v5KlSave();if(g==='tab'){v5Draw();try{instSetHash((_v5.d||{}).code);}catch(e){}try{if(document.querySelector('.r-stick.stuck'))document.getElementById('v5-stk0').scrollIntoView({block:'start'});}catch(e){}}else if(g==='cflow')v5Draw();else v5Chart();}
// 日線 → 週／月 K
function v5Bars(per,dd){
  /* 2026-12-03：日 K 也改用較長的那份（5 年還原日線，約 1,200 根），才能拉長區間、算 120／240 日均線；沒有長資料就用 1 年 */
  const d=dd||_v5.d||{},_nL=(d.ohlcv_long&&d.ohlcv_long.closes&&d.ohlcv_long.closes.length)||0,_nS=(d.ohlcv&&d.ohlcv.closes&&d.ohlcv.closes.length)||0;
  const src=per==='d'?(_nL>=_nS&&_nL?d.ohlcv_long:d.ohlcv):(_nL?d.ohlcv_long:d.ohlcv);
  if(!src||!src.closes)return [];
  /* 2026-12-06：開高低收任一缺值（或 ≤ 0）的 K 棒不畫（原本缺值變 0，影線拉到 0、整張圖比例壞掉）；缺量保留為 null（不當 0 進入量均線／OBV） */
  const _toB=s=>s.closes.map((c,i)=>({d:String((s.dates||[])[i]||''),o:v5Num((s.opens||[])[i]),h:v5Num((s.highs||[])[i]),l:v5Num((s.lows||[])[i]),c:v5Num(c),v:v5Num((s.volumes||[])[i])})).filter(x=>/^\d{4}-\d{2}-\d{2}$/.test(x.d)&&x.c>0&&x.o>0&&x.h>0&&x.l>0);
  const b=_toB(src);b.raw=src.adjusted===false;   /* raw＝整串或其中一段不是還原價 */
  /* 長資料的最後幾天可能比 1 年那份舊（1 年那份會補當日定案 K 棒）：把較新的日期接在後面，不遺失最新一根 */
  if(src!==d.ohlcv&&_nS&&b.length){const last=b[b.length-1].d;_toB(d.ohlcv).forEach(x=>{if(x.d>last){b.push(x);if(d.ohlcv.adjusted===false)b.raw=true;}});}
  if(!dd&&_v5.rp){let n=b.length;while(n&&b[n-1].d>_v5.rp.d)n--;b.length=n;}   /* 回放：之後的日子先拿掉再合成週、月、季 */
  if(per==='d')return b;
  const key=x=>{if(per==='m')return x.d.slice(0,7);if(per==='q')return x.d.slice(0,5)+String(Math.floor((+x.d.slice(5,7)-1)/3)*3+1).padStart(2,'0');const t=new Date(x.d+'T00:00:00Z'),wd=(t.getUTCDay()+6)%7;return new Date(t.getTime()-wd*864e5).toISOString().slice(0,10);};
  const out=[];b.forEach(x=>{const k=key(x),p=out[out.length-1];if(p&&p.k===k){p.h=Math.max(p.h,x.h);p.l=Math.min(p.l,x.l);p.c=x.c;p.v=p.v==null||x.v==null?null:p.v+x.v;p.d=x.d;}else out.push({k,d:x.d,o:x.o,h:x.h,l:x.l,c:x.c,v:x.v});});
  /* 2026-12-03（獨立審查）：資料起點多半落在週／月中間，第一根只有部分天數、開盤價也不是當週／月的開盤，直接不畫 */
  if(out.length>1)out.shift();
  out.raw=b.raw;return out;
}
const v5Sma=(a,n)=>a.map((_,i)=>{if(i<n-1)return null;let s=0;for(let j=i-n+1;j<=i;j++){if(a[j]==null)return null;s+=a[j];}return s/n;});   /* 視窗內有缺值（例如缺量）就不算，不當 0 */
const v5Ema=(a,n)=>{const k=2/(n+1);let e=a[0];return a.map(v=>(e=v*k+e*(1-k)));};
function v5Calc(b){
  const c=b.map(x=>x.c),H=b.map(x=>x.h),L=b.map(x=>x.l),V=b.map(x=>x.v);
  const m5=v5Sma(c,5),m20=v5Sma(c,20),m60=v5Sma(c,60),e12=v5Ema(c,12),e26=v5Ema(c,26);
  const sd=c.map((_,i)=>{if(i<19)return null;const w=c.slice(i-19,i+1),m=m20[i];return Math.sqrt(w.reduce((a,x)=>a+(x-m)*(x-m),0)/20);});
  const dif=c.map((_,i)=>e12[i]-e26[i]),dea=v5Ema(dif,9),osc=dif.map((v,i)=>v-dea[i]);
  /* KD：9 日最高＝最低（分母 0）時 RSV 無定義 → 該根 K、D 顯示「—」，不拿 0 硬算；遞推沿用前一根的值繼續 */
  let k=50,dd=50;const K=[],D=[];c.forEach((x,i)=>{const h9=Math.max(...H.slice(Math.max(0,i-8),i+1)),l9=Math.min(...L.slice(Math.max(0,i-8),i+1));if(!(h9>l9)){K.push(null);D.push(null);return;}const rsv=(x-l9)/(h9-l9)*100;k=k*2/3+rsv/3;dd=dd*2/3+k/3;K.push(k);D.push(dd);});
  const rsi=n=>{let ag=0,al=0;return c.map((x,i)=>{if(!i)return null;const ch=x-c[i-1],g=Math.max(ch,0),l=Math.max(-ch,0);if(i<=n){ag+=g/n;al+=l/n;return i<n?null:(al?100-100/(1+ag/al):ag?100:null);}ag=(ag*(n-1)+g)/n;al=(al*(n-1)+l)/n;return al?100-100/(1+ag/al):ag?100:null;});};   /* 全平盤（漲跌都 0）RSI 無定義 → 「—」 */
  /* 2026-12-03 K 線補強：均線 5/10/20/60/120/240 全部先算好（顯示哪幾條由個人設定決定），
     另加 DMI/ADX(14)、威廉 %R(14)、OBV、ATR(14)、CCI(14)、心理線 PSY(12)；全部用同一份 K 棒在瀏覽器計算，不增加伺服器請求 */
  const ma={};KL_MA_ALL.forEach(n=>{ma[n]=n===5?m5:n===20?m20:n===60?m60:v5Sma(c,n);});
  const wild=(a,n)=>{const o=new Array(a.length).fill(null);let s=0,cnt=0,prev=null;for(let i=0;i<a.length;i++){const v=a[i];if(v==null)continue;if(prev==null){s+=v;cnt++;if(cnt===n){prev=s/n;o[i]=prev;}}else{prev=(prev*(n-1)+v)/n;o[i]=prev;}}return o;};
  const tr=c.map((x,i)=>i?Math.max(H[i]-L[i],Math.abs(H[i]-c[i-1]),Math.abs(L[i]-c[i-1])):null);
  const pdm=c.map((_,i)=>{if(!i)return null;const u=H[i]-H[i-1],d=L[i-1]-L[i];return u>d&&u>0?u:0;}),ndm=c.map((_,i)=>{if(!i)return null;const u=H[i]-H[i-1],d=L[i-1]-L[i];return d>u&&d>0?d:0;});
  const atr=wild(tr,14),sp=wild(pdm,14),sn=wild(ndm,14);
  const pdi=atr.map((a,i)=>a&&sp[i]!=null?sp[i]/a*100:null),ndi=atr.map((a,i)=>a&&sn[i]!=null?sn[i]/a*100:null);
  const dx=pdi.map((p,i)=>p==null||ndi[i]==null||(p+ndi[i])===0?null:Math.abs(p-ndi[i])/(p+ndi[i])*100),adx=wild(dx,14);
  const wr=c.map((x,i)=>{if(i<13)return null;const h=Math.max(...H.slice(i-13,i+1)),l=Math.min(...L.slice(i-13,i+1));return h>l?(h-x)/(h-l)*-100:null;});
  /* OBV：遇到缺量的那一根起無法累計（不把缺量當 0），之後顯示「—」 */
  let ob=0,obBad=false;const obv=c.map((x,i)=>{if(V[i]==null)obBad=true;if(obBad)return null;if(i){if(x>c[i-1])ob+=V[i];else if(x<c[i-1])ob-=V[i];}return ob;});
  const tp=c.map((x,i)=>(H[i]+L[i]+x)/3),tpm=v5Sma(tp,14);
  const cci=tp.map((x,i)=>{if(tpm[i]==null)return null;let md=0;for(let j=i-13;j<=i;j++)md+=Math.abs(tp[j]-tpm[i]);md/=14;return md?(x-tpm[i])/(0.015*md):null;});
  const psy=c.map((x,i)=>{if(i<12)return null;let u=0;for(let j=i-11;j<=i;j++)if(c[j]>c[j-1])u++;return u/12*100;});
  /* 拋物線 SAR（0.02 起、每創新高／低加 0.02、上限 0.2；Wilder 原始定義） */
  const sar=new Array(c.length).fill(null);if(c.length>2){let up=c[1]>=c[0],af=.02,ep=up?H[0]:L[0],s=up?L[0]:H[0];
    for(let i=1;i<c.length;i++){s=s+af*(ep-s);if(up){s=Math.min(s,L[i-1],i>1?L[i-2]:L[i-1]);if(L[i]<s){up=false;s=Math.max(ep,H[i],H[i-1]);ep=L[i];af=.02;}else if(H[i]>ep){ep=H[i];af=Math.min(.2,af+.02);}}
      else{s=Math.max(s,H[i-1],i>1?H[i-2]:H[i-1]);if(H[i]>s){up=true;s=Math.min(ep,L[i],L[i-1]);ep=H[i];af=.02;}else if(L[i]<ep){ep=L[i];af=Math.min(.2,af+.02);}}sar[i]=s;}}
  return {c,H,L,V,m5,m20,m60,ma,e12,e26,bu:m20.map((m,i)=>m==null?null:m+2*sd[i]),bd:m20.map((m,i)=>m==null?null:m-2*sd[i]),dif,dea,osc,K,D,r6:rsi(6),r14:rsi(14),bias:c.map((x,i)=>m20[i]?(x-m20[i])/m20[i]*100:null),mv5:v5Sma(V,5),
    pdi,ndi,adx,wr,obv,atr,cci,psy,sar};
}
/* 2026-12-03 K 線個人設定：均線週期、預設疊圖／副圖、對數座標；存在這台瀏覽器，登入後同步到帳號（一段短字串） */
const KL_MA_ALL=[5,10,20,60,120,240],KL_MA_COL={5:'var(--acc)',10:'#3d8fd1',20:'var(--amber)',60:'var(--t3)',120:'#2f8f83',240:'#b5651d'};
const KL_SUBS=[['macd','MACD'],['kd','KD'],['rsi','RSI'],['dmi','DMI'],['wr','威廉'],['bias','乖離'],['cci','CCI'],['psy','PSY'],['atr','ATR'],['obv','OBV'],['vol','成交量'],['srsi','StochRSI'],['mfi','MFI'],['roc','ROC'],['trix','TRIX'],['aroon','Aroon'],['pb','布林%B'],['bbw','布林帶寬'],['inst','三大法人'],['hv','波動率'],['cmf','CMF'],['vr','VR'],['rev','月營收年增']];
/* 2026-12-03 使用者：「TradingView 一次可以套用 2 個以上…例如成交量加 MACD、布林通道搭配 MACD」
   → 主圖疊圖可複選（均線／EMA／布林／SAR），副圖最多 3 個、可新增／移除／上下移動（操作參考 TradingView 的 pane buttons，外觀自己的）。
   設定字串：均線|副圖(+分隔)|疊圖(+分隔)|對數；舊格式（單一副圖、單一疊圖、none）照樣讀得懂
   2026-12-24 K1（站主：「像 TradingView 一樣可以選擇很多技術分析」）：
  　疊圖加一目均衡表、唐奇安、肯特納、包絡線；副圖加 StochRSI、MFI、ROC、TRIX、Aroon、布林 %B、布林帶寬。
  　副圖上限：手機 3 個（KL_SUB_MAX）、桌機 4 個（KL_SUB_MAX_D）；設定最多存 4 個，手機只畫前 3 個。
  　均線週期改成任意 2～400（最多 6 條）；每個指標的參數可調，存在第 5 段「參數」（只存跟預設不同的）：
     均線|副圖|疊圖|對數|參數，參數＝「代號＋數值（逗號分隔）」以 + 串接，例如 5,20,60|vol+macd|ma|0|boll20,2.5+kd9,3,3。
     沒改參數就沒有第 5 段，字串和舊格式一模一樣；舊版程式讀到第 5 段會略過（只拆前 4 段），互相相容。
   2026-12-26 K 線第 1 階段：同一個指標可放最多 3 組，第 2、3 組的代號是 rsi.2、rsi.3（和第 1 組一樣寫在副圖／疊圖段）；
     第 6 段＝第 2、3 組的參數「rsi.2,5,10」、第 7 段＝線的顏色與粗細「代號,第幾條線,顏色 0～8,粗細 0～3」（0＝預設；均線用 ma20 當代號）。沒用到就不寫。 */
const KL_SUB_MAX=3,KL_SUB_MAX_D=4,KL_MA_MAX=6,KL_STR_MAX=1900,KL_OVS=[['ma','均線'],['ema','EMA'],['boll','布林'],['sar','SAR'],['ichi','一目'],['dc','唐奇安'],['kc','肯特納'],['env','包絡線'],['st','超級趨勢'],['piv','樞紐點']];
const KlPrefs={
  DEF:{mas:[5,20,60],ovs:['ma'],subs:['vol'],log:false,prm:{},sty:{},vo:{t:'k',hl:1,vp:0,pa:0,gp:0,pc:0,m:0,s:0}},
  parse(s){const D=KlPrefs.DEF;try{if(!s)throw 0;const [m,sub,ov,lg,pr,xp,st,vw]=String(s).split('|');const mas=(m||'').split(',').map(Number).filter(n=>Number.isInteger(n)&&n>=2&&n<=400);
    const um=[...new Set(mas)].sort((a,b)=>a-b).slice(0,KL_MA_MAX);
    const list=(v,ok,dflt)=>{if(v==null||v==='')return dflt.slice();if(v==='none')return [];const a=[...new Set(String(v).split('+').filter(x=>ok.includes(x)||(klIdOk(x)&&ok.includes(klB(x)))))];return a.length?a:dflt.slice();};
    return {mas:um.length?um:D.mas.slice(),subs:list(sub,KL_SUBS.map(x=>x[0]),D.subs).slice(0,KL_SUB_MAX_D),ovs:list(ov,KL_OVS.map(x=>x[0]),D.ovs),log:lg==='1',prm:Object.assign(KlPrefs.prmParse(pr),KlPrefs.xParse(xp)),sty:KlPrefs.styParse(st),vo:KlPrefs.voParse(vw)};}
    catch(e){return {mas:D.mas.slice(),subs:D.subs.slice(),ovs:D.ovs.slice(),log:false,prm:{},sty:{},vo:KlPrefs.voParse('')};}},
  /* 第 8 段（12/27）：顯示設定，只存和預設不同的，例如 tha+vp+m420；不認得的丟掉 */
  voParse(s){const o=Object.assign({},KlPrefs.DEF.vo);String(s||'').split('+').forEach(t=>{let m;if(m=/^t(k|hk|ha|bar|line|area|base)$/.exec(t))o.t=m[1];else if(['vp','pa','gp','pc'].includes(t))o[t]=1;else if(t==='nohl')o.hl=0;
    else if(m=/^x([a-z]+\d{0,3}(?:\.[23])?)$/.exec(t))(o.x=o.x||{})[m[1]]=1;
    else if((m=/^([ms])(\d{2,3})$/.exec(t))&&(m[1]==='m'?+m[2]>=160&&+m[2]<=900:+m[2]>=60&&+m[2]<=240))o[m[1]]=+m[2];});return o;},
  voStr(o){if(!o)return '';return [o.t&&o.t!=='k'?'t'+o.t:'',o.hl?'':'nohl',...['vp','pa','gp','pc'].map(k=>o[k]?k:''),...['m','s'].map(k=>o[k]?k+o[k]:''),...Object.keys(o.x||{}).filter(k=>o.x[k]).sort().map(k=>'x'+k)].filter(Boolean).join('+');},
  /* 第 5 段：每一項「代號＋數值」，不認得的代號、數量不對、超出範圍的整項丟掉（用預設），不猜 */
  prmParse(s){const o={};String(s||'').split('+').forEach(t=>{const m=/^([a-z]+)([0-9.,]+)$/.exec(t);if(!m||!KL_PRM[m[1]]||o[m[1]])return;
    const v=m[2].split(',').map(x=>/^\d+(\.\d+)?$/.test(x)?Number(x):NaN);if(!KlPrefs.chk(m[1],v)&&!KlPrefs.isDef(m[1],v))o[m[1]]=v;});return o;},
  /* 第 6 段：第 2、3 組的參數，規則同上 */
  xParse(s){const o={};String(s||'').split('+').forEach(t=>{const a=t.split(','),id=a.shift();if(!klIdOk(id)||o[id])return;
    const v=a.map(x=>/^\d+(\.\d+)?$/.test(x)?Number(x):NaN);if(!KlPrefs.chk(id,v)&&!KlPrefs.isDef(id,v))o[id]=v;});return o;},
  /* 第 7 段：線的樣式，不認得的整項丟掉 */
  styParse(s){const o={};String(s||'').split('+').forEach(t=>{const m=/^(ma\d{1,3}|[a-z]+(?:\.[23])?),([0-4]),([0-8]),([0-3])$/.exec(t);if(!m)return;
    const b=/^ma\d/.test(m[1])?'ma':klB(m[1]);if(!KL_LN[b]||+m[2]>=KL_LN[b].length||(m[3]==='0'&&m[4]==='0'))return;o[m[1]+'/'+m[2]]=[+m[3],+m[4]];});return o;},
  /* 只存目前還在用的組別（移除一組，它的參數和樣式跟著清掉） */
  xStr(p){const on=[...p.subs,...p.ovs];return Object.keys(p.prm||{}).filter(k=>klIdOk(k)&&on.includes(k)&&!KlPrefs.chk(k,p.prm[k])&&!KlPrefs.isDef(k,p.prm[k])).sort().map(k=>k+','+p.prm[k].map(x=>String(Number(x.toFixed(4)))).join(',')).join('+');},
  styStr(p){const on=[...p.subs,...p.ovs];return Object.keys(p.sty||{}).filter(k=>{const id=k.split('/')[0],v=p.sty[k];return v&&(v[0]||v[1])&&(/^ma\d/.test(id)?p.mas.includes(+id.slice(2)):!klIdOk(id)||on.includes(id));}).sort().map(k=>k.replace('/',',')+','+p.sty[k].join(',')).join('+');},
  /* 參數驗證：回傳錯誤說明（空字串＝合法）。整數欄位不收小數；有級距的欄位要剛好落在級距上 */
  chk(k,v){const S=KL_PRM[klB(k)];if(!S)return '沒有這個指標';if(!Array.isArray(v)||v.length!==S.p.length)return '參數數量不對';
    for(let i=0;i<S.p.length;i++){const [lab,lo,hi,st]=S.p[i],x=v[i];
      if(typeof x!=='number'||!isFinite(x)||x<lo||x>hi||Math.abs(x/st-Math.round(x/st))>1e-6)return `${lab}要在 ${lo}～${hi} 之間${st>=1?'的整數':`（每格 ${st}）`}`;}
    return S.x?S.x(v):'';},
  isDef(k,v){const d=KL_PRM[klB(k)].d;return v.length===d.length&&v.every((x,i)=>Math.abs(x-d[i])<1e-9);},
  prmStr(prm){return Object.keys(KL_PRM).filter(k=>prm&&prm[k]&&!KlPrefs.chk(k,prm[k])&&!KlPrefs.isDef(k,prm[k])).map(k=>k+prm[k].map(x=>String(Number(x.toFixed(4)))).join(',')).join('+');},
  str(p){const base=`${p.mas.join(',')}|${p.subs.join('+')||'none'}|${p.ovs.join('+')||'none'}|${p.log?1:0}`,seg=[KlPrefs.prmStr(p.prm),KlPrefs.xStr(p),KlPrefs.styStr(p),KlPrefs.voStr(p.vo)];
    /* 超過後端上限（不會發生，保險）就從最後一段開始不存，其他設定照存 */
    for(;;){while(seg.length&&!seg[seg.length-1])seg.pop();const s=[base,...seg].join('|');if(s.length<=KL_STR_MAX||!seg.length)return s;seg.pop();}},
  get(){let s=null;try{s=localStorage.getItem('dashKline');}catch(e){}return KlPrefs.parse(s);},
  set(p,fromServer){const s=KlPrefs.str(p);try{localStorage.setItem('dashKline',s);}catch(e){}
    if(!fromServer){try{if(MyPrefs._server&&MyPrefs._server.kline!==s)MyPrefs.set({kline:s});}catch(e){}}}
};
/* 各指標可調參數：d＝預設、p＝[名稱, 最小, 最大, 級距]（級距 1＝整數）、x＝跨欄位檢查。均線週期在第 1 段，不在這裡 */
const KL_PRM={
  ema:{d:[12,26],p:[['短週期',2,400,1],['長週期',2,400,1]]},
  boll:{d:[20,2],p:[['週期',2,400,1],['倍數',0.5,5,0.1]]},
  sar:{d:[0.02,0.2],p:[['加速因子',0.01,0.1,0.01],['上限',0.1,0.5,0.01]],x:v=>v[1]>=v[0]?'':'上限不可小於加速因子'},
  ichi:{d:[9,26,52,26],p:[['轉換線',2,100,1],['基準線',2,200,1],['先行帶 B',2,400,1],['位移',1,100,1]]},
  dc:{d:[20],p:[['週期',2,400,1]]},
  kc:{d:[20,10,2],p:[['EMA 週期',2,400,1],['ATR 週期',2,100,1],['倍數',0.5,5,0.1]]},
  env:{d:[20,5],p:[['均線週期',2,400,1],['幅度 %',0.1,50,0.1]]},
  macd:{d:[12,26,9],p:[['快線',2,100,1],['慢線',3,200,1],['訊號',2,100,1]],x:v=>v[1]>v[0]?'':'慢線週期要大於快線'},
  kd:{d:[9,3,3],p:[['週期',2,100,1],['K 平滑',1,20,1],['D 平滑',1,20,1]]},
  rsi:{d:[6,14],p:[['短週期',2,100,1],['長週期',2,100,1]]},
  dmi:{d:[14],p:[['週期',2,100,1]]},
  wr:{d:[14],p:[['週期',2,100,1]]},
  bias:{d:[20],p:[['均線週期',2,400,1]]},
  cci:{d:[14],p:[['週期',2,100,1]]},
  psy:{d:[12],p:[['週期',2,100,1]]},
  atr:{d:[14],p:[['週期',2,100,1]]},
  srsi:{d:[14,14,3,3],p:[['RSI 週期',2,100,1],['隨機週期',2,100,1],['K 平滑',1,20,1],['D 平滑',1,20,1]]},
  mfi:{d:[14],p:[['週期',2,100,1]]},
  roc:{d:[12],p:[['週期',1,400,1]]},
  trix:{d:[15,9],p:[['週期',2,100,1],['訊號',2,50,1]]},
  aroon:{d:[25],p:[['週期',2,200,1]]},
  pb:{d:[20,2],p:[['週期',2,400,1],['倍數',0.5,5,0.1]]},
  bbw:{d:[20,2],p:[['週期',2,400,1],['倍數',0.5,5,0.1]]},
  st:{d:[10,3],p:[['ATR 週期',2,100,1],['倍數',0.5,10,0.1]]},
  hv:{d:[20],p:[['週期',5,400,1]]},
  cmf:{d:[20],p:[['週期',2,100,1]]},
  vr:{d:[26],p:[['週期',2,200,1]]}
};
/* 同一指標多組：代號＝基本代號（第 1 組）或「基本代號.2／.3」；有可調參數、且不是一目（雲帶疊在一起看不清楚）的才能加組 */
function klB(id){return String(id).split('.')[0];}
function klN(id){return +String(id).split('.')[1]||1;}
function klMulti(b){return !!KL_PRM[b]&&b!=='ichi';}
function klIdOk(id){return /^[a-z]+\.[23]$/.test(id)&&klMulti(klB(id));}
function klOvSort(a){const o=KL_OVS.map(x=>x[0]);return [...new Set(a)].filter(x=>o.includes(klB(x))).sort((x,y)=>o.indexOf(klB(x))-o.indexOf(klB(y))||klN(x)-klN(y));}
/* 可以改顏色、粗細的線（順序＝畫線順序）；成交量只有均量線、乖離是柱狀沒有線 */
const KL_LN={ma:['均線'],ema:['短週期','長週期'],boll:['上下緣','中線'],sar:['點'],ichi:['轉換線','基準線','先行帶 A','先行帶 B','遲行線'],dc:['上下緣','中線'],kc:['上下緣','中線'],env:['上下緣','中線'],
  macd:['DIF','DEA'],kd:['K','D'],rsi:['短週期','長週期'],dmi:['+DI','−DI','ADX'],wr:['%R'],cci:['CCI'],psy:['PSY'],atr:['ATR'],obv:['OBV'],vol:['均量'],srsi:['K','D'],mfi:['MFI'],roc:['ROC'],trix:['TRIX','訊號'],aroon:['上','下'],pb:['%B'],bbw:['BBW'],
  st:['多方','空方'],inst:['外資','投信'],hv:['波動率'],cmf:['CMF'],vr:['VR']};
const KL_PAL=[['','預設'],['var(--kl-c1)','藍'],['var(--kl-c2)','棕'],['var(--kl-c3)','紫'],['var(--kl-c4)','綠'],['var(--kl-c5)','灰'],['var(--kl-c6)','橄欖'],['var(--amber)','琥珀'],['var(--ink)','黑白']];
function v5KlInit(){const p=KlPrefs.get();_v5.ovs=p.ovs;_v5.subs=p.subs;_v5.log=p.log;_v5.mas=p.mas;_v5.prm=Object.assign({},p.prm);_v5.sty=Object.assign({},p.sty);_v5.vo=p.vo;_v5.ys=null;_v5._calc=null;if(typeof v5Keep==='function'){klvRpStop();_v5.rp=null;v5Keep();}}
/* 已經移除的線不留隱藏記號，不然之後加回來會看不到 */
function v5VoFix(x,mas,ovs){if(x)Object.keys(x).forEach(k=>{const n=+(/^ma(\d+)$/.exec(k)||[])[1];if(n?!(ovs.includes('ma')&&mas.includes(n)):!ovs.includes(k))delete x[k];});return x;}
function v5KlSave(){const p=KlPrefs.get();p.subs=(_v5.subs||[]).slice();p.ovs=(_v5.ovs||[]).slice();p.log=!!_v5.log;if(_v5.prm)p.prm=Object.assign({},_v5.prm);if(_v5.sty)p.sty=Object.assign({},_v5.sty);if(_v5.vo){v5VoFix(_v5.vo.x,p.mas,p.ovs);p.vo=Object.assign({},_v5.vo);}KlPrefs.set(p);}   /* 均線週期由選單另外寫入（v5KliMa），這裡保留設定頁改過的值 */
/* 疊圖切換（可複選）；副圖新增／移除／上下移動 */
function v5OvToggle(k){const a=(_v5.ovs||[]).slice(),i=a.indexOf(k);if(i>=0)a.splice(i,1);else a.push(k);_v5.ovs=klOvSort(a);v5KlSave();v5Chart();}
/* 副圖上限依目前畫面：手機（K 線寬度 < 600）3 個、桌機 4 個（_v5._subMax 由 v5Chart 依實際寬度設定） */
function v5SubAdd(k){const a=(_v5.subs||[]).slice(),mx=_v5._subMax||KL_SUB_MAX;if(!k||a.includes(k))return;if(a.length>=mx){try{toast(`副圖最多 ${mx} 個${mx<KL_SUB_MAX_D?'（手機）':''}，請先移除一個`)}catch(e){}return;}a.push(k);_v5.subs=a;v5KlSave();v5Chart();}
function v5SubDel(j){const a=(_v5.subs||[]).slice();a.splice(j,1);_v5.subs=a;v5KlSave();v5Chart();}
function v5SubMove(j,d){const a=(_v5.subs||[]).slice(),t=j+d;if(t<0||t>=a.length)return;[a[j],a[t]]=[a[t],a[j]];_v5.subs=a;v5KlSave();v5Chart();}
