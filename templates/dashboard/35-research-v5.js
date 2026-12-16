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
/* 近四季合計：從資料裡最新一季起，用季別鍵往回找連續四季；任一季不存在或該科目缺值就回傳 null（顯示「—」），不把缺值當 0 */
/* 季末日期只收 03-31／06-30／09-30／12-31（不是季末的列不採用）；同一季有兩列且數值不同 → 無法判定，該季視為缺值（Codex 第 5 輪） */
const v5QEnd=d=>{const m=/^(\d{4})-(03-31|06-30|09-30|12-31)(?:$|[T ])/.exec(String(d||'').trim());return m?m[1]+'-'+m[2].slice(0,2):null;};
const v5T4=(qs,f)=>{const by={},bad={};(qs||[]).forEach(x=>{const k=x?v5QEnd(x.date):null;if(!k)return;const v=v5Num(f(x));
    if(k in by&&by[k]!==v)bad[k]=1;else by[k]=v;});const ks=Object.keys(by).sort();if(!ks.length)return null;
  let k=ks[ks.length-1],s=0;for(let j=0;j<4;j++){const v=bad[k]?null:by[k];if(v==null)return null;s+=v;k=v5PrevQ(k);}return s;};
/* 自由現金流統一算法＝營業現金流 − |資本支出|（現金流量卡與財報體檢共用）；任一缺就 null */
const v5Fcf=x=>{const o=v5Num((x||{}).ocf),c=v5Num((x||{}).capex);return o!=null&&c!=null?o-Math.abs(c):null;};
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
const v5Yld=(v,dg=2)=>{const n=v5Num(v);if(n==null)return '—';return n===0?'0%（未配息）':v5FP(n,dg);};
const v5C=v=>{const n=v5Num(v);return n==null||n===0?'':(n>0?'up':'down');};
/* 金額（元）→ 兆／億。10 億以上取整數；不到 10 億取 1 位、不到 1 億取 2 位小數（小型股不再全部顯示成「0 億」）；負號一律「−」 */
const v5Yi=v=>{const n=v5Num(v);if(n==null)return '—';const a=Math.abs(n);return a>=1e12?v5S(n/1e12,2).replace('+','')+' 兆':v5S(n/1e8,a>=1e9?0:a>=1e8?1:2).replace('+','')+' 億';};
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
const v5NA=m=>v5Empty('資料尚未接上',m);
/* 官方補位這次重抓失敗、沿用前次資料時的標示（含原本取得時間，台北時間；Codex 第 7 輪 #5） */
const v5Stale=o=>{if(!o||!o.stale)return '';const t=v5Num(o.fetched_at);let w='';if(t!=null&&t>0){try{w=new Date(t*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}catch(e){w='';}}return ' · 沿用前次取得'+(w?'（'+v5E(w)+'）':'');};
/* 走勢線（依區間高低點縮放）：缺值斷開不畫、不當 0；全部相同時畫在中線；前後都缺的單點畫成一個點。
   回傳折線、面積路徑（viewBox 寬 W、上緣 t、下緣 b）與高低值；沒有任何有效值回傳 null */
function v5Spark(vals,W,t,b){const ok=vals.map(v5Num),f=ok.filter(v=>v!=null);if(!f.length)return null;const lo=Math.min(...f),hi=Math.max(...f),n=vals.length;
  const X=i=>(n>1?i*W/(n-1):W/2),Y=v=>hi===lo?(t+b)/2:t+(1-(v-lo)/(hi-lo))*(b-t),P=p=>p[0].toFixed(1)+','+p[1].toFixed(1);
  const segs=[];let cur=null;ok.forEach((v,i)=>{if(v==null){cur=null;return;}if(!cur)segs.push(cur=[]);cur.push([X(i),Y(v)]);});
  const line=segs.map(sg=>sg.map((p,j)=>(j?'L':'M')+P(p)).join(' ')+(sg.length===1?' l0.01,0':'')).join(' ');
  const area=segs.filter(sg=>sg.length>1).map(sg=>sg.map((p,j)=>(j?'L':'M')+P(p)).join(' ')+` L${sg[sg.length-1][0].toFixed(1)},${b} L${sg[0][0].toFixed(1)},${b} Z`).join(' ');
  return {line,area,lo,hi,n:f.length,flat:hi===lo};}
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
function v5Set(g,k){_v5[g]=k;if(g==='per'){_v5.zn=null;_v5.zend=0;}if(g==='ov'||g==='sub')v5KlSave();if(g==='tab'){v5Draw();try{window.scrollTo({top:Math.max(0,(document.getElementById('v5-tabs')||{}).offsetTop-70||0),behavior:'smooth'});}catch(e){}}else if(g==='cflow')v5Draw();else v5Chart();}
// 日線 → 週／月 K
function v5Bars(per){
  /* 2026-12-03：日 K 也改用較長的那份（5 年還原日線，約 1,200 根），才能拉長區間、算 120／240 日均線；沒有長資料就用 1 年 */
  const d=_v5.d||{},_nL=(d.ohlcv_long&&d.ohlcv_long.closes&&d.ohlcv_long.closes.length)||0,_nS=(d.ohlcv&&d.ohlcv.closes&&d.ohlcv.closes.length)||0;
  const src=per==='d'?(_nL>=_nS&&_nL?d.ohlcv_long:d.ohlcv):(_nL?d.ohlcv_long:d.ohlcv);
  if(!src||!src.closes)return [];
  /* 2026-12-06：開高低收任一缺值（或 ≤ 0）的 K 棒不畫（原本缺值變 0，影線拉到 0、整張圖比例壞掉）；缺量保留為 null（不當 0 進入量均線／OBV） */
  const _toB=s=>s.closes.map((c,i)=>({d:String((s.dates||[])[i]||''),o:v5Num((s.opens||[])[i]),h:v5Num((s.highs||[])[i]),l:v5Num((s.lows||[])[i]),c:v5Num(c),v:v5Num((s.volumes||[])[i])})).filter(x=>/^\d{4}-\d{2}-\d{2}/.test(x.d)&&x.c>0&&x.o>0&&x.h>0&&x.l>0);
  const b=_toB(src);
  /* 長資料的最後幾天可能比 1 年那份舊（1 年那份會補當日定案 K 棒）：把較新的日期接在後面，不遺失最新一根 */
  if(src!==d.ohlcv&&_nS&&b.length){const last=b[b.length-1].d;_toB(d.ohlcv).forEach(x=>{if(x.d>last)b.push(x);});}
  if(per==='d')return b;
  const key=x=>{if(per==='m')return x.d.slice(0,7);const t=new Date(x.d+'T00:00:00Z'),wd=(t.getUTCDay()+6)%7;return new Date(t.getTime()-wd*864e5).toISOString().slice(0,10);};
  const out=[];b.forEach(x=>{const k=key(x),p=out[out.length-1];if(p&&p.k===k){p.h=Math.max(p.h,x.h);p.l=Math.min(p.l,x.l);p.c=x.c;p.v=p.v==null||x.v==null?null:p.v+x.v;p.d=x.d;}else out.push({k,d:x.d,o:x.o,h:x.h,l:x.l,c:x.c,v:x.v});});
  /* 2026-12-03（獨立審查）：資料起點多半落在週／月中間，第一根只有部分天數、開盤價也不是當週／月的開盤，直接不畫 */
  if(out.length>1)out.shift();
  return out;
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
const KL_SUBS=[['macd','MACD'],['kd','KD'],['rsi','RSI'],['dmi','DMI'],['wr','威廉'],['bias','乖離'],['cci','CCI'],['psy','PSY'],['atr','ATR'],['obv','OBV'],['vol','成交量']];
/* 2026-12-03 使用者：「TradingView 一次可以套用 2 個以上…例如成交量加 MACD、布林通道搭配 MACD」
   → 主圖疊圖可複選（均線／EMA／布林／SAR），副圖最多 3 個、可新增／移除／上下移動（操作參考 TradingView 的 pane buttons，外觀自己的）。
   設定字串：均線|副圖(+分隔)|疊圖(+分隔)|對數；舊格式（單一副圖、單一疊圖、none）照樣讀得懂 */
const KL_SUB_MAX=3,KL_OVS=[['ma','均線'],['ema','EMA'],['boll','布林'],['sar','SAR']];
const KlPrefs={
  DEF:{mas:[5,20,60],ovs:['ma'],subs:['vol','macd'],log:false},
  parse(s){const D=KlPrefs.DEF;try{if(!s)throw 0;const [m,sub,ov,lg]=String(s).split('|');const mas=(m||'').split(',').map(Number).filter(n=>KL_MA_ALL.includes(n));
    const um=[...new Set(mas)].sort((a,b)=>a-b);
    const list=(v,ok,dflt)=>{if(v==null||v==='')return dflt.slice();if(v==='none')return [];const a=[...new Set(String(v).split('+').filter(x=>ok.includes(x)))];return a.length?a:dflt.slice();};
    return {mas:um.length?um:D.mas.slice(),subs:list(sub,KL_SUBS.map(x=>x[0]),D.subs).slice(0,KL_SUB_MAX),ovs:list(ov,KL_OVS.map(x=>x[0]),D.ovs),log:lg==='1'};}
    catch(e){return {mas:D.mas.slice(),subs:D.subs.slice(),ovs:D.ovs.slice(),log:false};}},
  str(p){return `${p.mas.join(',')}|${p.subs.join('+')||'none'}|${p.ovs.join('+')||'none'}|${p.log?1:0}`;},
  get(){let s=null;try{s=localStorage.getItem('dashKline');}catch(e){}return KlPrefs.parse(s);},
  set(p,fromServer){const s=KlPrefs.str(p);try{localStorage.setItem('dashKline',s);}catch(e){}
    if(!fromServer){try{if(MyPrefs._server&&MyPrefs._server.kline!==s)MyPrefs.set({kline:s});}catch(e){}}}
};
function v5KlInit(){const p=KlPrefs.get();_v5.ovs=p.ovs;_v5.subs=p.subs;_v5.log=p.log;_v5.mas=p.mas;_v5.zn=null;_v5.zend=0;_v5._calc=null;}
function v5KlSave(){const p=KlPrefs.get();p.subs=(_v5.subs||[]).slice();p.ovs=(_v5.ovs||[]).slice();p.log=!!_v5.log;KlPrefs.set(p);}
/* 疊圖切換（可複選）；副圖新增／移除／上下移動 */
function v5OvToggle(k){const a=(_v5.ovs||[]).slice(),i=a.indexOf(k);if(i>=0)a.splice(i,1);else a.push(k);_v5.ovs=KL_OVS.map(x=>x[0]).filter(x=>a.includes(x));v5KlSave();v5Chart();}
function v5SubAdd(k){const a=(_v5.subs||[]).slice();if(!k||a.includes(k))return;if(a.length>=KL_SUB_MAX){try{toast(`副圖最多 ${KL_SUB_MAX} 個，請先移除一個`)}catch(e){}return;}a.push(k);_v5.subs=a;v5KlSave();v5Chart();}
function v5SubDel(j){const a=(_v5.subs||[]).slice();a.splice(j,1);_v5.subs=a;v5KlSave();v5Chart();}
function v5SubMove(j,d){const a=(_v5.subs||[]).slice(),t=j+d;if(t<0||t>=a.length)return;[a[j],a[t]]=[a[t],a[j]];_v5.subs=a;v5KlSave();v5Chart();}
function v5Chart(){
  const box=document.getElementById('v5-chart');if(!box)return;
  const per=_v5.per,ovs=_v5.ovs||[],subs=(_v5.subs||[]).slice(0,KL_SUB_MAX),all=v5Bars(per);
  if(all.length<10){box.innerHTML=v5Empty('K 線資料不足','這檔股票的歷史日線不足，無法繪製。');return;}
  /* 2026-12-02（第三方審查：手機上 K 線座標文字縮到約 5px、右側「壓」標籤被切）：窄螢幕改用實際寬度當畫布寬度（1:1，不再縮小），
     K 棒改 40 根、右側標籤區 58px；電腦 66 根、右側 100px。
     2026-12-03：畫布寬度一律＝容器實際內寬（扣內距），高度固定 450，縮放比例 1:1，文字不再被拉寬或壓扁；手機不再硬塞進 320 高 */
  const _bs=getComputedStyle(box),_cw=(box.clientWidth-(parseFloat(_bs.paddingLeft)||0)-(parseFloat(_bs.paddingRight)||0))||800,_nar=_cw<600;
  /* 2026-12-03：可縮放／拖曳／選區間。_v5.zn＝畫面上幾根（null＝預設 60，窄螢幕 40），_v5.zend＝從最新往回捲了幾根。
     指標用全部 K 棒算一次後快取（同一檔、同一週期不重算），拖曳時只重畫看得到的部分 */
  const _lb=all.length?all[all.length-1]:{};
  const ck=((_v5.d||{}).code||'')+':'+per+':'+all.length+':'+[_lb.d,_lb.o,_lb.h,_lb.l,_lb.c,_lb.v].join(',');
  if(!_v5._calc||_v5._calc.k!==ck)_v5._calc={k:ck,I:v5Calc(all)};
  const I=_v5._calc.I,defN=_nar?40:66;
  const N=Math.max(Math.min(10,all.length),Math.min(_v5.zn||defN,all.length));
  _v5.zend=Math.max(0,Math.min(all.length-N,_v5.zend||0));
  const off=all.length-N-_v5.zend,bars=all.slice(off,off+N),sl=a=>a.slice(off,off+N);
  const W=Math.max(300,Math.round(_cw)),PX=_nar?W-58:W-100,cx=i=>i*PX/N+PX/N/2,bw=Math.max(N>300?0.8:2,PX/N*0.6);
  const _mas=(_v5.mas&&_v5.mas.length?_v5.mas:KlPrefs.DEF.mas).slice().sort((a,b)=>a-b);
  const ovSets={sar:[['SAR',sl(I.sar),'var(--t2)']],ma:_mas.map(n=>['MA'+n,sl(I.ma[n]),KL_MA_COL[n]]),ema:[['EMA12',sl(I.e12),'#7a4fa0'],['EMA26',sl(I.e26),'#2f8f83']],boll:[['BB上',sl(I.bu),'var(--kl-bb)'],['BB中',sl(I.m20),'var(--kl-bb)',1],['BB下',sl(I.bd),'var(--kl-bb)']]};
  /* 多個疊圖同時畫：線型（均線、EMA、布林）與點狀（SAR）分開；圖例依序列出全部 */
  const ovl=ovs.filter(k=>k!=='sar').flatMap(k=>ovSets[k]||[]),sarL=ovs.includes('sar')?ovSets.sar:[],legL=ovl.concat(sarL);
  const volMain=!subs.includes('vol');   /* 下方已有成交量窗格時，主圖底部不再重複畫淡色量柱 */
  const sr=((_v5.d||{}).indicators||{}).support_resistance||{},sg=(_v5.d||{}).active_signal;
  const lv=per==='d'?[[sr.nearest_resistance,'壓','var(--chart-up)'],[sr.nearest_support,'撐','var(--ok)'],[sg&&sg.stop_loss,'損','var(--chart-down)']].filter(x=>x[0]!=null&&isFinite(x[0])):[];
  const vals=[...bars.map(x=>x.h),...bars.map(x=>x.l),...legL.flatMap(o=>o[1].filter(v=>v!=null))];
  const lo0=Math.min(...vals),hi0=Math.max(...vals),pad=(hi0-lo0)*.04||1,lo=Math.max(lo0-pad,lo0>0?lo0*0.5:lo0-pad),hi=hi0+pad;
  /* 對數座標：長區間（例如 5 年）漲幅大時，用比例看比較不失真；價格須為正 */
  const _lg=!!_v5.log&&lo>0,LL=_lg?Math.log(lo):0,LH=_lg?Math.log(hi):0;
  const y=_lg?(v=>12+(1-(Math.log(Math.max(v,lo))-LL)/(LH-LL))*240):(v=>12+(1-(v-lo)/(hi-lo))*240);
  const yinv=yy=>{const f=1-(yy-12)/240;return _lg?Math.exp(LL+f*(LH-LL)):lo+f*(hi-lo);};
  const pd=(a,f)=>{let s='',pen=false;a.forEach((v,i)=>{if(v==null||!isFinite(v)){pen=false;return;}s+=(pen?'L':'M')+cx(i).toFixed(1)+','+f(v).toFixed(1);pen=true;});return s;};
  const vmax=Math.max(...bars.map(x=>x.v))||1;
  let svg=`<path d="M0 12H${PX} M0 92H${PX} M0 172H${PX} M0 252H${PX}" class="gl"/>`;
  if(ovs.includes('boll')){const u=sl(I.bu),dn=sl(I.bd),ix=u.map((v,i)=>v!=null&&dn[i]!=null?i:-1).filter(i=>i>=0);if(ix.length>1)svg+=`<path d="${ix.map((i,j)=>(j?'L':'M')+cx(i).toFixed(1)+','+y(u[i]).toFixed(1)).join(' ')} ${ix.slice().reverse().map(i=>'L'+cx(i).toFixed(1)+','+y(dn[i]).toFixed(1)).join(' ')} Z" style="fill:var(--kl-bb);opacity:.08"/>`;}
  /* 最新價橫線：價格軸上標出最新收盤（顏色依與前一根比漲跌，TradingView 式）；和壓力／支撐／停損一起排，不互相重疊 */
  const _lc=all[all.length-1].c,_pc=all.length>1?all[all.length-2].c:null;
  const lv2=[...lv.map(([v,t,c])=>[v,t,c,v5F(v,v>=100?0:1),'5 4']),[_lc,'',_pc==null||_lc===_pc?'var(--t2)':_lc>_pc?'var(--chart-up)':'var(--chart-down)',v5F(_lc,_lc>=1000?0:_lc>=100?1:2),'2 3']];
  {const tg=lv2.filter(([v])=>v>=lo&&v<=hi).map(([v,t,c,tx,da])=>({v,t,c,tx,da,yy:y(v),ty:y(v)})).sort((a,b)=>a.yy-b.yy);
   for(let i=1;i<tg.length;i++)if(tg[i].ty-tg[i-1].ty<18)tg[i].ty=tg[i-1].ty+18;   // 兩個價位太近就往下錯開
   for(let i=tg.length-1,mx=256;i>=0;i--){if(tg[i].ty>mx)tg[i].ty=mx;mx=tg[i].ty-18;}   // 錯開後超出圖底就整串往上推，不被裁切（第三方 M5）
   /* 標籤字寬用實際字元估（中文約 9.5px、數字逗號約 5.7px）；超過框寬 52px 才壓縮，字不會跑出底色框 */
   const tw=t=>[...t].reduce((a,ch)=>a+(/[\u3000-\u9fff\uff00-\uffef]/.test(ch)?10.5:6.3),0);   // 等寬字型 10.5px：中文一格 10.5、其他 6.3
   tg.forEach(g=>{const lab=(g.t?g.t+' ':'')+g.tx;svg+=`<path d="M0 ${g.yy.toFixed(1)}H${PX}" style="stroke:${g.c};stroke-dasharray:${g.da}" class="nv"/><g data-ky="${g.ty.toFixed(1)}"><rect x="${W-58}" y="${(g.ty-8).toFixed(1)}" width="56" height="16" rx="4" style="fill:${g.c}"/><text x="${W-30}" y="${(g.ty+3.5).toFixed(1)}" text-anchor="middle"${tw(lab)>52?' textLength="52" lengthAdjust="spacingAndGlyphs"':''} class="kt" style="fill:#fff">${lab}</text></g>`;});
   svg+=[12,92,172,252].filter(v=>!tg.some(g=>Math.abs(g.ty-v)<14)).map(v=>`<text data-ky="${v}" x="${PX+6}" y="${v+4}" text-anchor="start">${v5F(yinv(v),hi>1000?0:hi>100?1:2)}</text>`).join('');}
  if(N>300){const P={u:['','',''],d:['','','']};bars.forEach((x,i)=>{const k=x.c>=x.o?'u':'d',X=cx(i),t=y(Math.max(x.o,x.c)),hb=Math.max(1,y(Math.min(x.o,x.c))-t),vh=x.v/vmax*44,L=(X-bw/2).toFixed(1),B=bw.toFixed(1);
      P[k][0]+=`M${X.toFixed(1)} ${y(x.h).toFixed(1)}V${y(x.l).toFixed(1)}`;P[k][1]+=`M${L} ${t.toFixed(1)}h${B}v${hb.toFixed(1)}h-${B}Z`;if(volMain)P[k][2]+=`M${L} ${(314-vh).toFixed(1)}h${B}v${vh.toFixed(1)}h-${B}Z`;});
    [['u','var(--chart-up)'],['d','var(--chart-down)']].forEach(([k,col])=>{svg+=`<path d="${P[k][2]}" style="fill:${col};opacity:.28"/><path d="${P[k][0]}" style="stroke:${col}" class="nv"/><path d="${P[k][1]}" style="fill:${col}"/>`;});}
  else svg+=bars.map((x,i)=>{const col=x.c>=x.o?'var(--chart-up)':'var(--chart-down)',t=y(Math.max(x.o,x.c)),b=y(Math.min(x.o,x.c)),vh=x.v/vmax*44;
    return `<path d="M${cx(i).toFixed(1)} ${y(x.h).toFixed(1)}V${y(x.l).toFixed(1)}" style="stroke:${col}" class="nv"/><rect x="${(cx(i)-bw/2).toFixed(1)}" y="${t.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1,b-t).toFixed(1)}" style="fill:${col}"/>${volMain?`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${(314-vh).toFixed(1)}" width="${bw.toFixed(1)}" height="${vh.toFixed(1)}" style="fill:${col};opacity:.28"/>`:''}`;}).join('');
  svg+=ovl.map(([n,a,c,dash])=>`<path d="${pd(a,y)}" style="fill:none;stroke:${c};stroke-width:1.5${dash?';stroke-dasharray:4 3':''}" class="nv"/>`).join('')
    +sarL.map(([n,a,c])=>`<path d="${a.map((v,i)=>v==null?'':`M${(cx(i)-1.6).toFixed(1)} ${y(v).toFixed(1)}a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0`).join('')}" style="fill:${c}"/>`).join('');
  // ★ 2026-11-11 P2-D B06（事件定位）：日 K 標本檔訊號事件（全為真實紀錄，無資料即不畫）。
  //   ▲/▼＝訊號日（多/空；價格＝訊號日收盤，來源：系統訊號紀錄）；◆＝結案日（依結算規則）。
  //   放在 hit 層之上才能 hover 出 <title> 定義；只佔小點、不擋十字線操作。
  let evSvg='',evn=0;
  try{if(per==='d'){
    const hist=(_v5.d&&_v5.d.signal_history)||[];
    const di={};bars.forEach((x,i)=>{di[x.d]=i;});
    /* 12/06 前端檢查：訊號根據的收盤日（盤前訊號＝前一日）若是週末或假日，取該日以前最後一根日 K（例如週一盤前訊號→上週五），
       原本直接找日曆前一天（週日）找不到 K 棒，週一的訊號就不畫 */
    const x8RefBar=s=>{const d=x8RefDate(s);if(!d)return null;if(di[d]!=null)return di[d];let k=null;for(let i=0;i<bars.length&&bars[i].d<=d;i++)k=i;return k;};
    const RES={tp1:'達目標 1',tp2:'達目標 2',tp3:'達目標 3',sl:'停損',expired:'到期出場',unfilled:'未成交'};
    const evs=[];
    hist.forEach(h=>{
      const i0=x8RefBar(h.generated_at);
      if(i0!=null)evs.push({i:i0,kind:'sig',h});
      const d1=String(h.exit_date||'').slice(0,10);
      if(di[d1]!=null&&h.result&&h.result!=='pending')evs.push({i:di[d1],kind:'exit',h});
    });
    evn=evs.length;
    evSvg=evs.map(e=>{
      const b=bars[e.i],x=cx(e.i),buy=e.h.direction==='buy';
      if(e.kind==='sig'){
        const yy=buy?Math.min(306,y(b.l)+10):Math.max(18,y(b.h)-10);
        const tip=v5E(`${buy?'做多':'做空'}訊號 ${b.d} · 評分 ${e.h.score??'—'} · 價格 ${v5F(e.h.current_price)}＝訊號日收盤（來源：系統訊號紀錄）`);
        return `<path d="M${(x-4.5).toFixed(1)} ${(buy?yy+7:yy-7).toFixed(1)}H${(x+4.5).toFixed(1)}L${x.toFixed(1)} ${yy.toFixed(1)}Z" style="fill:${buy?'var(--chart-up)':'var(--chart-down)'}"><title>${tip}</title></path>`;
      }
      const yy=Math.max(18,y(b.h)-10);
      const tip=v5E(`${e.h.exit_estimated?(e.h.exit_estimated==='locked'?`估算取價日 ${String(e.h.exit_date||'').slice(0,10)}（一價鎖死無法成交，寬限期滿後以這天收盤價估算結算，不是實際出清日）`:`最後可得價格日 ${String(e.h.exit_date||'').slice(0,10)}（資料停更：以這天收盤價估算結算，不是實際出清日）`):`最後出場日 ${String(e.h.exit_date||'').slice(0,10)}（部位在這天全部出清）`} · 整筆結果：${e.h.result==='sl'&&+e.h.pnl_pct>0?'停損觸發出場（費後淨獲利）':(RES[e.h.result]||e.h.result)}；分批出場可能跨日，損益為整筆費後合計（來源：訊號結算紀錄）`);
      return `<rect x="${(x-3.5).toFixed(1)}" y="${(yy-3.5).toFixed(1)}" width="7" height="7" transform="rotate(45 ${x.toFixed(1)} ${yy.toFixed(1)})" style="fill:var(--t2)"><title>${tip}</title></rect>`;
    }).join('');
  }}catch(e){evSvg='';evn=0;}   // 事件層失敗絕不影響主圖
  // 除權息日（日 K）：來源為 FinMind 股利紀錄的除息／除權交易日；K 線若為還原價，除權息當天不會出現缺口，標記讓使用者知道這天有發生
  let dvSvg='',dvN=0;
  try{if(per==='d'){
    const di={};bars.forEach((x,i)=>{di[x.d]=i;});
    const recs=(((_v5.fm||{}).dividend||{}).records)||[];dvN=recs.length;
    const ev={};   // 日期 → 該日的除息／除權說明（同一天兩者都有就合併成一個「權息」標記，不疊在一起）
    recs.forEach(r=>{[[r.ex_cash,'息',`除息 · 現金股利 ${v5U(r.cash,2,'元')}`],[r.ex_stock,'權',`除權 · 股票股利 ${v5U(r.stock,2,'元')}`]].forEach(([dt,t,tip])=>{
      if(!dt)return;const k=String(dt).slice(0,10);(ev[k]=ev[k]||{t:new Set(),tip:[]}).t.add(t);ev[k].tip.push(`${tip}（${r.period||''}）`);});});
    const pts=Object.keys(ev).sort().map(k=>{const i=di[k];return i==null?null:{x:cx(i),t:new Set(ev[k].t),tip:ev[k].tip.map(z=>`${k} ${z}`)};}).filter(Boolean),cl=[];
    const wOf=c=>c.t.size>1?24:14;
    pts.forEach(q=>{const c=cl[cl.length-1];if(c&&q.x-c.x<(wOf(c)+wOf(q))/2+3){q.t.forEach(z=>c.t.add(z));c.tip.push(...q.tip);c.n++;}else cl.push(Object.assign(q,{n:1}));});   // 間距不夠就併成一個，提示列出全部日期
    cl.forEach(c=>{const t=c.t.size>1?'權息':[...c.t][0],w=wOf(c);
      dvSvg+=`<g><rect x="${(c.x-w/2).toFixed(1)}" y="255" width="${w}" height="13" rx="3" style="fill:var(--s2);stroke:var(--line2)"/><text x="${c.x.toFixed(1)}" y="264.5" text-anchor="middle" class="kd" style="fill:var(--t2)">${t}</text><title>${v5E(`除權息交易日${c.n>1?`（${c.n} 筆，畫面太擠合併顯示）`:''}：${c.tip.join('；')}（來源：FinMind 股利資料）`)}</title></g>`;});
  }}catch(e){dvSvg='';}
  // 副圖（最多 3 個，由上往下堆疊；全部用畫面上那一段的 K 棒；刻度依可見範圍自動調整）。圖例 sleg＝[名稱, 逐根數值, 顏色, 格式]：十字線移到哪一根就顯示那一根的值
  const barsAt=(a,f,mid)=>a.map((v,i)=>v==null?'':`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${Math.min(f(v),mid).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(.5,Math.abs(f(v)-mid)).toFixed(1)}" style="fill:${v>=0?'var(--chart-up)':'var(--chart-down)'};opacity:.75"/>`).join('');
  const guide=(v,t)=>`<path d="M0 ${v.toFixed(1)}H${PX}" class="gd"/><text x="${PX+6}" y="${(v+3).toFixed(1)}" text-anchor="start">${t}</text>`;
  const last=a=>{for(let i=a.length-1;i>=0;i--)if(a[i]!=null)return a[i];return null;};
  const ln=(a,f,c)=>`<path d="${pd(a,f)}" style="fill:none;stroke:${c};stroke-width:1.3" class="nv"/>`;
  const nn=a=>a.filter(v=>v!=null&&isFinite(v));
  const F2=v=>v5F(v),F1=v=>v5F(v,1),F0=v=>v5F(v,0);
  const pane=(sub,s0,s1)=>{const sh=s1-s0,mid=(s0+s1)/2;let sb='',sname='',sleg=[];
    if(sub==='macd'){const a=sl(I.dif),b=sl(I.dea),o=sl(I.osc),mm=Math.max(...nn(a).map(Math.abs),...nn(o).map(Math.abs))||1,f=v=>mid-v/mm*(sh/2-4);sb=guide(mid,'0')+barsAt(o,f,mid)+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname='MACD (12,26,9)';sleg=[['DIF',a,'var(--ink)',F2],['DEA',b,'var(--amber)',F2],['OSC',o,'var(--chart-up)',F2]];}
    else if(sub==='kd'){const a=sl(I.K),b=sl(I.D),f=v=>s1-v/100*sh;sb=guide(f(80),'80')+guide(f(20),'20')+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname='KD (9,3,3)';sleg=[['K',a,'var(--ink)',F1],['D',b,'var(--amber)',F1]];}
    else if(sub==='rsi'){const a=sl(I.r6),b=sl(I.r14),f=v=>s1-v/100*sh;sb=guide(f(70),'70')+guide(f(30),'30')+ln(a,f,'var(--ink)')+ln(b,f,'var(--acc)');sname='RSI';sleg=[['RSI6',a,'var(--ink)',F1],['RSI14',b,'var(--acc)',F1]];}
    else if(sub==='dmi'){const p=sl(I.pdi),n=sl(I.ndi),a=sl(I.adx),mm=Math.max(40,...nn(p),...nn(n),...nn(a)),f=v=>s1-2-v/mm*(sh-6);sb=guide(f(20),'20')+guide(f(40),'40')+ln(p,f,'var(--chart-up)')+ln(n,f,'var(--chart-down)')+ln(a,f,'var(--ink)');sname='DMI (14)';sleg=[['+DI',p,'var(--chart-up)',F1],['−DI',n,'var(--chart-down)',F1],['ADX',a,'var(--ink)',F1]];}
    else if(sub==='wr'){const a=sl(I.wr),f=v=>s0+2+(-v)/100*(sh-4);sb=guide(f(-20),'−20')+guide(f(-80),'−80')+ln(a,f,'var(--ink)');sname='威廉指標 %R (14)';sleg=[['%R',a,'var(--ink)',F1]];}
    else if(sub==='bias'){const a=sl(I.bias),mm=Math.max(...nn(a).map(Math.abs))||1,f=v=>mid-v/mm*(sh/2-4);sb=guide(mid,'0%')+barsAt(a,f,mid);sname='乖離率 (20)';sleg=[['BIAS20',a,'var(--chart-up)',v=>v5FP(v)]];}
    else if(sub==='cci'){const a=sl(I.cci),mm=Math.max(150,...nn(a).map(Math.abs)),f=v=>mid-v/mm*(sh/2-4);sb=guide(f(100),'100')+guide(mid,'0')+guide(f(-100),'−100')+ln(a,f,'var(--ink)');sname='CCI (14)';sleg=[['CCI',a,'var(--ink)',F1]];}
    else if(sub==='psy'){const a=sl(I.psy),f=v=>s1-2-v/100*(sh-4);sb=guide(f(75),'75')+guide(f(25),'25')+ln(a,f,'var(--ink)');sname='心理線 PSY (12)';sleg=[['PSY',a,'var(--ink)',F1]];}
    else if(sub==='atr'){const a=sl(I.atr),v=nn(a),lo1=Math.min(...v),hi1=Math.max(...v),rg=(hi1-lo1)||1,f=x=>s1-4-(x-lo1)/rg*(sh-8);sb=v.length?ln(a,f,'var(--ink)'):'';sname='真實波幅 ATR (14)';sleg=[['ATR',a,'var(--ink)',F2],['佔收盤',a.map((x,i)=>x!=null&&bars[i].c?x/bars[i].c*100:null),'var(--t3)',x=>v5FP(x,2)]];}
    else if(sub==='obv'){const a=sl(I.obv),v=nn(a),lo1=Math.min(...v),hi1=Math.max(...v),rg=(hi1-lo1)||1,f=x=>s1-4-(x-lo1)/rg*(sh-8);sb=v.length?ln(a,f,'var(--ink)'):'';sname='能量潮 OBV（張，從 K 線資料第一天起累計）';sleg=[['OBV',a,'var(--ink)',F0]];}
    else{const vv=bars.map(x=>x.v),mv=sl(I.mv5),f=v=>s1-v/vmax*(sh-4);sb=bars.map((x,i)=>`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${f(x.v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(s1-f(x.v)).toFixed(1)}" style="fill:${x.c>=x.o?'var(--chart-up)':'var(--chart-down)'};opacity:.75"/>`).join('')+ln(mv,f,'var(--acc)');sname='成交量（張）';sleg=[['量',vv,'var(--chart-up)',F0],['MV5',mv,'var(--acc)',F0]];}
    return {sb,sname,sleg};};
  /* 版面：主圖價格 12–252；主圖量柱 270–314（副圖有成交量時不畫，副圖往上提）；每個副圖＝標題列 20＋圖 92＋間隔 6 */
  const D0=volMain?318:276,PH=92,ST=PH+26,panes=subs.map((k,j)=>{const yd=D0+j*ST,s0=yd+20,s1=s0+PH;return Object.assign({k,yd,s0,s1},pane(k,s0,s1));});
  const yB=panes.length?panes[panes.length-1].s1:D0-6,yDate=yB+16,Ht=yB+20;
  const paneLegAt=(P,i)=>`<tspan style="fill:var(--ink);font-weight:500">${v5E(P.sname)}</tspan>`+P.sleg.map(([n,a,c,fm])=>`<tspan dx="10" style="fill:var(--t3)">${v5E(n)} </tspan><tspan style="fill:${c};font-weight:500">${a[i]==null?'—':v5E(fm(a[i]))}</tspan>`).join('');
  panes.forEach((P,j)=>{svg+=`<path d="M0 ${P.yd}H${PX}" style="stroke:var(--line2)" class="nv"/><text id="v5-sl${j}" x="4" y="${P.yd+14}">${paneLegAt(P,N-1)}</text>`+P.sb;});
  const _yr=bars.length&&bars[0].d.slice(0,4)!==bars[bars.length-1].d.slice(0,4);   // 跨年就帶年份，避免 01/05 分不出是哪一年
  /* 2026-12-06：時間軸標籤數依畫布寬度決定（最多 6 個），月 K／長區間「2024/03」較寬時手機上不再互相重疊 */
  const _dlw=((per==='m'||(_yr&&N>130))?7:5)*6.3+12,_dn=Math.max(2,Math.min(6,Math.floor(PX/(_dlw+8))+1));
  const dts=[...new Set(Array.from({length:_dn},(_,k)=>Math.round(k/(_dn-1)*(N-1))))];
  svg+=dts.map((j,k)=>{const dd=bars[j].d;return `<text data-kx="${k?cx(j).toFixed(1):'14'}" x="${k?cx(j).toFixed(1):'2'}" y="446" text-anchor="${k?'middle':'start'}">${v5E(per==='m'||(_yr&&N>130)?dd.slice(0,7).replace('-','/'):dd.slice(5,10).replace('-','/'))}</text>`;}).join('').replace(/ y="446"/g,` y="${yDate}"`);
  // 圖例：預設顯示畫面最右一根；十字線移動時改顯示游標那一根（開高低收、漲跌、各指標同一天）
  const dlab=d=>per==='m'?d.slice(0,7).replace('-','/'):(N>130||_yr?d.replace(/-/g,'/'):d.slice(5).replace('-','/'));
  const legAt=i=>legL.map(([n,a,c])=>`<span><i style="background:${c}"></i>${n} <b>${v5F(a[i])}</b></span>`).join('');
  const slegAt=i=>{panes.forEach((P,j)=>{const el=document.getElementById('v5-sl'+j);if(el)el.innerHTML=paneLegAt(P,i);});return '';};
  const ib=i=>{const x=bars[i],pv=off+i>0?all[off+i-1].c:null,ch=pv!=null?x.c-pv:null,cc=ch==null||ch===0?'':ch>0?'up':'down';
    return `<span>${v5E(dlab(x.d))}</span><span>開 <b>${v5F(x.o)}</b></span><span>高 <b class="up">${v5F(x.h)}</b></span><span>低 <b class="down">${v5F(x.l)}</b></span><span>收 <b>${v5F(x.c)}</b></span>${ch==null?'':`<span>漲跌 <b class="${cc}">${v5S(ch,2)}（${v5SP(ch/pv*100,2)}）</b></span>`}<span>量 <b>${v5F(x.v,0)}</b> 張</span>`;};
  const unit={d:'個交易日',w:'週',m:'個月'}[per],pn={d:'日 K',w:'週 K',m:'月 K'}[per];
  const plab=`${pn} · ${_v5.zend?`${bars[0].d.replace(/-/g,'/')}–${bars[N-1].d.replace(/-/g,'/')}（${N} ${unit}）`:`近 ${N} ${unit}`} · 還原價${_lg?' · 對數座標':''}`;
  const mt=document.getElementById('v5-chart-mt');if(mt)mt.textContent=plab;
  _v5._N=N;_v5._tot=all.length;
  const RG={d:[[22,'1月'],[66,'3月'],[130,'半年'],[250,'1年'],[750,'3年'],[0,'全部']],w:[[26,'半年'],[52,'1年'],[156,'3年'],[0,'全部']],m:[[24,'2年'],[60,'5年'],[0,'全部']]}[per].filter(([n])=>!n||n<all.length);
  const rgCur=_v5.zn==null?defN:_v5.zn>=all.length?0:_v5.zn;
  const btn=(on,lab,fn,ti,dis)=>`<button type="button" class="${on?'on':''}" onclick="${fn}"${ti?` title="${ti}" aria-label="${ti}"`:''}${dis?' disabled':''}>${lab}</button>`;
  const sel=(lab,aria,fn,items,cur)=>`<label class="r-sel"><span>${lab}</span><select onchange="${fn}" aria-label="${aria}">${items.map(([k,n])=>`<option value="${k}"${String(k)===String(cur)?' selected':''}>${n}</option>`).join('')}</select></label>`;
  const zoom=`<div class="r-tl">${btn(0,'－','v5Zoom(1.5)','拉遠（多看幾根）',N>=all.length)}${btn(0,'＋','v5Zoom(1/1.5)','拉近（少看幾根）',N<=10)}${btn(0,'‹','v5Pan(1)','往前（較舊）',off<=0)}${btn(0,'›','v5Pan(-1)','往後（較新）',!_v5.zend)}${btn(0,'»','v5Latest()','回到最新一根',!_v5.zend)}${btn(_lg,'對數','v5Log()','對數座標：用漲跌比例看長期走勢')}</div>`;
  /* 疊圖：可複選的切換鈕；副圖：每個副圖一個標籤（上移／下移／移除），再加一個「＋ 副圖」選單（最多 3 個） */
  const SUBN=Object.fromEntries(KL_SUBS);
  const ovTg=`<div class="r-tl" role="group" aria-label="主圖疊加指標（可複選）">${KL_OVS.map(([k,n])=>`<button type="button" class="${ovs.includes(k)?'on':''}" aria-pressed="${ovs.includes(k)}" onclick="v5OvToggle('${k}')">${n}</button>`).join('')}</div>`;
  const subChips=`<div class="r-tl kl-subs" role="group" aria-label="副圖（最多 ${KL_SUB_MAX} 個）">${subs.map((k,j)=>`<span class="kl-chip"><b>${SUBN[k]||k}</b>${btn(0,'↑',`v5SubMove(${j},-1)`,`${SUBN[k]} 副圖往上移`,j===0)}${btn(0,'↓',`v5SubMove(${j},1)`,`${SUBN[k]} 副圖往下移`,j===subs.length-1)}${btn(0,'×',`v5SubDel(${j})`,`移除 ${SUBN[k]} 副圖`)}</span>`).join('')}`
    +(subs.length<KL_SUB_MAX?`<label class="r-sel"><span>＋副圖</span><select onchange="v5SubAdd(this.value)" aria-label="新增副圖指標"><option value="">選擇指標</option>${KL_SUBS.filter(([k])=>!subs.includes(k)).map(([k,n])=>`<option value="${k}">${n}</option>`).join('')}</select></label>`:`<span class="kl-note">副圖最多 ${KL_SUB_MAX} 個</span>`)+`</div>`;
  const subSel=subChips;
  /* 窄螢幕：區間、疊圖改下拉選單，控制列從 5 行壓到 3 行，不把 K 線推出第一個畫面 */
  const _rgItems=RG.some(([n])=>n===rgCur)?RG:[[rgCur,`${N} 根`],...RG];
  const ctl=_nar
    ?v5Tl('per',[['d','日'],['w','週'],['m','月']],per)+sel('區間','顯示區間','v5Rng(+this.value)',_rgItems,rgCur)
      +zoom+ovTg+subSel
    :v5Tl('per',[['d','日'],['w','週'],['m','月']],per)
      +`<div class="r-tl">${RG.map(([n,t])=>btn(rgCur===n,t,`v5Rng(${n})`)).join('')}</div>`
      +zoom+ovTg+subSel;
  document.querySelectorAll('.v5-ctl').forEach(c=>c.innerHTML=ctl);
  const more=N<all.length,hint=more?(_nar?'左右滑動平移・兩指縮放・點一下看數值':'拖曳平移・雙擊回預設・Ctrl／⌘＋滾輪縮放・方向鍵也可以'):'';
  const top=`<span id="v5-ibx" style="display:contents">${ib(N-1)}</span><span style="flex:1"></span>${evn?'<span style="color:var(--t3)">▲▼ 訊號日 · ◆ 結案日（滑過看定義）</span>':''}${dvSvg?`<span style="color:var(--t3)">息／權＝除息／除權日（近 ${dvN} 次股利紀錄）</span>`:''}<span id="v5-ovl" style="display:contents">${legAt(N-1)}</span>`;
  const bot=hint?`<span style="flex:1"></span><span style="color:var(--t3)">${hint}</span>`:'';
  const pf=v=>v5F(v,hi>1000?0:hi>100?1:2);
  _v5._r={N,W,PX,cx,ib,legAt,slegAt,dlab,bars,yinv,pf,more,tot:all.length,Ht,panes:panes.map(P=>[P.s0,P.s1])};
  /* 2026-12-03（參考 TradingView 的操作）：圖已存在且寬度沒變時，只換圖形內容；操作層（滑鼠／觸控／鍵盤）保留，
     拖曳與兩指縮放途中不會因為重畫而中斷，也不必每次重掛監聽 */
  let sv=box.querySelector('svg.r-kx');
  if(sv&&+sv.dataset.w===W&&+sv.dataset.h===Ht){
    document.getElementById('v5-g').innerHTML=svg;document.getElementById('v5-ov').innerHTML=evSvg+dvSvg;
    document.getElementById('v5-top').innerHTML=top;document.getElementById('v5-bot').innerHTML=bot;
    sv.setAttribute('aria-label',`${(_v5.d.info||{}).name||''} K 線圖`);
  }else{
    box.innerHTML=`<div class="r-ib" id="v5-top">${top}</div>
    <svg class="r-kx" data-w="${W}" data-h="${Ht}" viewBox="0 0 ${W} ${Ht}" style="height:${Ht}px" preserveAspectRatio="none" role="img" tabindex="0" aria-label="${v5E((_v5.d.info||{}).name)} K 線圖" aria-describedby="v5-bot"><g id="v5-g">${svg}</g><rect x="0" y="0" width="${PX}" height="${Ht-10}" fill="transparent" id="v5-hit"/><g id="v5-ov">${evSvg}${dvSvg}</g>
      <g id="v5-xh" style="pointer-events:none"><path id="v5-cross" d="" style="stroke:var(--t3);stroke-dasharray:3 3" class="nv"/><path id="v5-crossh" d="" style="stroke:var(--t3);stroke-dasharray:3 3" class="nv"/>
      <g id="v5-xp" visibility="hidden"><rect x="${W-58}" y="0" width="56" height="16" rx="3" style="fill:var(--ink)"/><text x="${W-30}" y="11.5" text-anchor="middle" class="kt" style="fill:var(--s1)"></text></g>
      <g id="v5-xd" visibility="hidden"><rect x="0" y="${Ht-14}" width="70" height="14" rx="3" style="fill:var(--ink)"/><text x="0" y="${Ht-3.5}" text-anchor="middle" class="kd" style="fill:var(--s1)"></text></g></g></svg>
    <div class="r-ib" id="v5-bot">${bot}</div>`;
    sv=box.querySelector('svg.r-kx');v5KlBind(sv,box);
  }
  sv.querySelector('#v5-hit').style.cursor=more?'grab':'crosshair';
  v5XHide();
}
/* 十字線：直線＋橫線，價格軸浮出價格、時間軸浮出日期，圖例同步顯示那一根（TradingView 式）；只改幾個屬性，不重畫整張圖 */
function v5XAt(sv,cxp,cyp){const R=_v5._r;if(!R)return;const r=sv.getBoundingClientRect();if(!r.width)return;
  const px=(cxp-r.left)/r.width*R.W,py=(cyp-r.top)/r.height*R.Ht,i=Math.max(0,Math.min(R.N-1,Math.floor(px/(R.PX/R.N)))),x=R.cx(i);
  const g=id=>document.getElementById(id);g('v5-cross').setAttribute('d',`M${x.toFixed(1)} 12V${R.Ht-20}`);
  const inP=py>=12&&py<=252,inS=R.panes.some(([a,b])=>py>=a&&py<=b);g('v5-crossh').setAttribute('d',inP||inS?`M0 ${py.toFixed(1)}H${R.PX}`:'');
  const xp=g('v5-xp');if(inP){xp.setAttribute('visibility','visible');xp.firstChild.setAttribute('y',(py-8).toFixed(1));const t=xp.lastChild;t.setAttribute('y',(py+3.5).toFixed(1));t.textContent=R.pf(R.yinv(py));if(t.textContent.length*6.3>52)t.setAttribute('textLength','52');else t.removeAttribute('textLength');}else xp.setAttribute('visibility','hidden');
  /* 十字線的價格、日期標籤出現時，附近的最新價／壓力／支撐標籤和刻度先藏起來，絕不兩個價格疊在一起 */
  sv.querySelectorAll('#v5-g [data-ky]').forEach(el=>{el.style.visibility=inP&&Math.abs(+el.dataset.ky-py)<17?'hidden':'';});
  const dx0=Math.max(35,Math.min(R.PX-35,x));sv.querySelectorAll('#v5-g [data-kx]').forEach(el=>{el.style.visibility=Math.abs(+el.dataset.kx-dx0)<68?'hidden':'';});
  const xd=g('v5-xd'),dx=dx0;xd.setAttribute('visibility','visible');xd.firstChild.setAttribute('x',(dx-35).toFixed(1));const dt=xd.lastChild;dt.setAttribute('x',dx.toFixed(1));dt.textContent=R.dlab(R.bars[i].d);
  if(R._hi!==i){R._hi=i;g('v5-ibx').innerHTML=R.ib(i);g('v5-ovl').innerHTML=R.legAt(i);R.slegAt(i);}}
function v5XHide(){const R=_v5._r,g=id=>document.getElementById(id);if(!g('v5-cross'))return;
  document.querySelectorAll('#v5-g [data-ky],#v5-g [data-kx]').forEach(el=>{el.style.visibility='';});g('v5-cross').setAttribute('d','');g('v5-crossh').setAttribute('d','');
  g('v5-xp').setAttribute('visibility','hidden');g('v5-xd').setAttribute('visibility','hidden');
  if(R&&R._hi!=null&&R._hi!==R.N-1){g('v5-ibx').innerHTML=R.ib(R.N-1);g('v5-ovl').innerHTML=R.legAt(R.N-1);R.slegAt(R.N-1);}if(R)R._hi=null;}
/* 操作層只在建立圖表時掛一次；每次都從 _v5._r 讀目前畫面的根數與座標，不會用到舊的值 */
function v5KlBind(sv,box){
  const hit=sv.querySelector('#v5-hit');let raf=0;const redraw=()=>{if(!raf)raf=requestAnimationFrame(()=>{raf=0;v5Chart();});};
  const setZ=nz=>{const R=_v5._r;nz=Math.max(0,Math.min(R.tot-R.N,nz));if(nz!==(_v5.zend||0)){_v5.zend=nz;redraw();}};
  /* 手機點一下後，瀏覽器會補送模擬的滑鼠事件；觸控後 800ms 內的滑鼠事件一律略過，免得十字線剛出現就被當成拖曳收掉 */
  const fromTouch=()=>Date.now()-(_v5._lt||0)<800;
  hit.addEventListener('mousemove',e=>{if(!_v5._drag&&!fromTouch())v5XAt(sv,e.clientX,e.clientY);});
  hit.addEventListener('mouseleave',()=>{if(!_v5._drag&&!fromTouch())v5XHide();});
  hit.addEventListener('dblclick',()=>{if(fromTouch())return;_v5.zn=null;_v5.zend=0;v5Chart();});
  /* 滑鼠拖曳平移：只在按住時於 document 上監聽，放開即移除；下一幀合併重畫一次 */
  hit.addEventListener('mousedown',e=>{const R=_v5._r;if(e.button!==0||!R.more||fromTouch())return;e.preventDefault();v5XHide();
    const r=sv.getBoundingClientRect(),ppb=r.width*(R.PX/R.W)/R.N,st={x:e.clientX,z:_v5.zend||0};_v5._drag=true;hit.style.cursor='grabbing';
    const onMv=ev=>setZ(st.z+Math.round((ev.clientX-st.x)/ppb));
    const onUp=()=>{_v5._drag=false;hit.style.cursor=_v5._r.more?'grab':'crosshair';document.removeEventListener('mousemove',onMv);document.removeEventListener('mouseup',onUp);};
    document.addEventListener('mousemove',onMv);document.addEventListener('mouseup',onUp);});
  /* 觸控：左右滑＝平移、兩指＝縮放、點一下＝十字線；上下滑交給瀏覽器捲動頁面（CSS touch-action:pan-y） */
  let T=null;const dist=t=>Math.hypot(t[0].clientX-t[1].clientX,t[0].clientY-t[1].clientY);
  hit.addEventListener('touchstart',e=>{const R=_v5._r;_v5._lt=Date.now();if(e.touches.length===2){T={m:'pinch',d0:dist(e.touches)||1,n0:R.N};}
    else if(e.touches.length===1){const t=e.touches[0];T={m:null,x0:t.clientX,y0:t.clientY,z0:_v5.zend||0,ppb:sv.getBoundingClientRect().width*(R.PX/R.W)/R.N};}},{passive:true});
  hit.addEventListener('touchmove',e=>{if(!T)return;const R=_v5._r;
    if(T.m==='pinch'&&e.touches.length===2){e.preventDefault();const n=Math.max(10,Math.min(R.tot,Math.round(T.n0*T.d0/(dist(e.touches)||1))));if(n!==R.N){_v5.zn=n;_v5.zend=Math.max(0,Math.min(R.tot-n,_v5.zend||0));redraw();}return;}
    if(e.touches.length!==1)return;const t=e.touches[0],dx=t.clientX-T.x0,dy=t.clientY-T.y0;
    if(!T.m){if(Math.abs(dx)>8&&Math.abs(dx)>Math.abs(dy))T.m=R.more?'pan':'x';else if(Math.abs(dy)>8)T.m='scroll';}
    if(T.m==='pan'){e.preventDefault();v5XHide();setZ(T.z0+Math.round(dx/T.ppb));}else if(T.m==='x'){e.preventDefault();v5XAt(sv,t.clientX,t.clientY);}},{passive:false});
  hit.addEventListener('touchend',e=>{_v5._lt=Date.now();if(T&&!T.m&&e.changedTouches.length){const t=e.changedTouches[0];v5XAt(sv,t.clientX,t.clientY);}if(!e.touches.length)T=null;},{passive:true});
  /* 鍵盤（圖表取得焦點時）：← → 移一根、＋／－ 縮放、End 回最新、Esc 收起十字線 */
  sv.addEventListener('keydown',e=>{const k=e.key;
    if(k==='ArrowLeft'){setZ((_v5.zend||0)+1);}else if(k==='ArrowRight'){setZ((_v5.zend||0)-1);}
    else if(k==='+'||k==='='){v5Zoom(1/1.25);}else if(k==='-'||k==='_'){v5Zoom(1.25);}
    else if(k==='End'){v5Latest();}else if(k==='Escape'){v5XHide();}else return;e.preventDefault();});
  /* Ctrl／⌘＋滾輪（含觸控板捏合）縮放；一般滾輪照常捲動頁面，不攔截 */
  if(!box._klw){box._klw=1;let acc=1,wr=0;box.addEventListener('wheel',e=>{if(!e.ctrlKey&&!e.metaKey)return;e.preventDefault();
    acc*=Math.exp(Math.max(-60,Math.min(60,e.deltaY*(e.deltaMode?33:1)))*0.004);
    if(!wr)wr=requestAnimationFrame(()=>{wr=0;const R=_v5._r;if(R&&Math.round(R.N*acc)!==R.N){v5Zoom(acc);acc=1;}});},{passive:false});}
}
function v5Latest(){if(!_v5.zend)return;_v5.zend=0;v5Chart();}
function v5Rng(n){_v5.zn=n||1e9;_v5.zend=0;v5Chart();}
function v5Zoom(f){const tot=_v5._tot||0,cur=_v5._N||60;if(!tot)return;const n=Math.max(10,Math.min(tot,Math.round(cur*f)));if(n===cur)return;
  /* 以畫面右緣為錨點縮放：拉遠時若已到最舊，自動往新的方向補 */
  _v5.zn=n;_v5.zend=Math.max(0,Math.min(tot-n,_v5.zend||0));v5Chart();}
function v5Pan(dir){const tot=_v5._tot||0,n=_v5._N||60,step=Math.max(1,Math.round(n/3));_v5.zend=Math.max(0,Math.min(tot-n,(_v5.zend||0)+dir*step));v5Chart();}
function v5Log(){_v5.log=!_v5.log;v5KlSave();v5Chart();}
// 三大法人逐日買賣超：證交所 T86（僅上市，歷史常有缺日）與 FinMind（上市櫃、連續）依日期合併，同日以 T86 為準；單位皆為張
function v5StfTag(){const st=v5Inst().streak||{},t=(k,n)=>{const f=st[k];return f&&Math.abs(f)>=3?`<span class="o-tag">${n}連${f>0?'買':'賣'} ${Math.abs(f)} 日</span>`:'';};return t('foreign','外資')+t('trust','投信');}   // 外資、投信共用合併明細
function v5Inst(){
  const d=_v5.d||{},fm=_v5.fm||{},by={};
  /* 同一天：逐欄合併——T86 有效值優先，T86 缺的欄位用 FinMind 同日有效值補（不讓 T86 的缺值蓋掉 FinMind；Codex #295 第 12 輪）。
     日期不是 YYYY-MM-DD 的列不採用 */
  const _okD=x=>{if(!x)return false;const raw=String(x.date??'').trim();   // 先驗證原始字串：只接受 YYYY-MM-DD（可帶時間），不截斷後才驗
    if(!/^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$/.test(raw))return false;const s=raw.slice(0,10);
    if(raw.length>10){const m=/^.{10}[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|([+-])(\d{2}):?(\d{2}))?$/.exec(raw);
      if(!m||+m[1]>23||+m[2]>59||(m[3]!=null&&+m[3]>59)||(m[6]!=null&&(+m[6]>23||+m[7]>59)))return false;}   // 時間與時區偏移的值域與後端相同（24:00、99:99、+24:00 不收）
    const t=new Date(s+'T00:00:00Z');return !isNaN(t)&&t.toISOString().slice(0,10)===s;};   // 2026-11-31 這類不存在的日期會被 JS 改成 12/01，須轉回比對
  const _dk=x=>String(x.date).trim().slice(0,10);   // 與 _okD 相同：先去首尾空白再取日期
  ((fm.chips&&fm.chips.days)||[]).forEach(x=>{if(_okD(x))by[_dk(x)]=Object.assign({},x,{date:_dk(x)});});
  (((d.inst||{}).days)||[]).forEach(x=>{if(!_okD(x))return;const k=_dk(x),o=Object.assign({},by[k]||{});
    Object.keys(x).forEach(f=>{if(f==='date')return;if(['foreign','trust','dealer','total'].includes(f)?v5Num(x[f])!=null:x[f]!=null)o[f]=x[f];});o.date=k;by[k]=o;});   // 數值欄位只有 T86 是有效數字才覆蓋（空字串不蓋掉 FinMind）
  /* 2026-12-02（Codex 最終審查）：天數不足 n 日就不算「近 n 日合計」（例如官方補位只有 1 日），評分也因此留空，不拿 1 天冒充 5／20 日 */
  /* 第 2 輪：須滿 n 筆、且這 n 筆落在合理日曆範圍內（存檔中斷造成的跳日不算連續），任一日缺值該欄合計就留空，不把缺值當 0 */
  const days=Object.keys(by).sort().map(k=>by[k]),_span=(a,b)=>(Date.parse(b+'T00:00:00Z')-Date.parse(a+'T00:00:00Z'))/864e5,
    _td=Array.isArray(d.trading_days)&&d.trading_days.length?d.trading_days:null,
    /* 有交易日曆時：這 n 筆必須正好是日曆上連續的 n 個交易日（Codex #285 第 3 輪）；沒有日曆才退回日曆天近似 */
    _cont=a=>{if(!_td)return _span(a[0].date,a[a.length-1].date)<=(a.length<=5?13:40);const i=_td.indexOf(String(a[a.length-1].date).slice(0,10));
      return i>=a.length-1&&a.every((x,k)=>String(x.date).slice(0,10)===_td[i-(a.length-1)+k]);},
    sum=n=>{const a=days.slice(-n);if(a.length<n||!_cont(a))return null;
      const s=k=>a.every(x=>v5Num(x[k])!=null)?a.reduce((t,x)=>t+v5Num(x[k]),0):null;
      return {foreign:s('foreign'),trust:s('trust'),dealer:s('dealer'),total:s('total'),n:a.length};};
  /* Codex #295：連買／連賣天數從「同一份合併後的明細」計算（與合計、明細表一致），缺值、0、方向改變或交易日不連續即停 */
  const _prevTd=dt=>{if(_td){const i=_td.indexOf(String(dt).slice(0,10));return i>0?_td[i-1]:null;}return null;},
    /* 沒有交易日曆時只接受「前一個平日」（遇到假日寧可少算，不跨過缺漏的交易日；Codex #295 第 4 輪） */
    _prevWd=dt=>{const t=new Date(String(dt).slice(0,10)+'T00:00:00Z');if(isNaN(t))return null;do{t.setUTCDate(t.getUTCDate()-1);}while(t.getUTCDay()===0||t.getUTCDay()===6);return t.toISOString().slice(0,10);},
    _lastD=a=>{const ds=(a||[]).filter(_okD).map(_dk).sort();return ds.length?ds[ds.length-1]:null;},   // 與明細同一套日期驗證
    stk=k=>{let n=0,sg=0,valStop=false;const walked=[];for(let i=days.length-1;i>=0;i--){const x=days[i],v=v5Num(x[k]);
      /* 先看日期是否相鄰（缺日之後的舊資料不算數），再看數值是否中斷（Codex #295 第 6 輪） */
      if(i<days.length-1){const nx=days[i+1].date;if((_td?_prevTd(nx):_prevWd(nx))!==String(x.date).slice(0,10))break;}
      if(v==null||!isFinite(+v)||+v===0||(sg&&(+v>0)!==(sg>0))){valStop=v!=null&&isFinite(+v);break;}
      sg=sg||(+v>0?1:-1);n++;walked.push(String(x.date).slice(0,10));}
      /* 合併明細因「用完」或「缺日」而停（不是遇到反向／0）：各來源後端用完整資料、檢查交易日算出的天數，
         只要該來源最新日＝合併明細最新日、方向相同且更長，就採用（FinMind 明細只回最近 10 筆；Codex #295 第 4、5 輪） */
      /* 沒有交易日曆時無法核對延伸區間（平日休市會錯位），不採用後端天數，只用合併明細（寧可少算；Codex #295 第 8 輪） */
      if(n&&!valStop&&_td){const last=days.length?String(days[days.length-1].date).slice(0,10):null;
        const byD={};days.forEach(x=>{byD[String(x.date).slice(0,10)]=x;});
        /* 延伸區間內若有已知的反向或 0（合併明細優先），只能算到那天之前（Codex #295 第 7 輪） */
        const capped=c=>{let m=0,dt=last;for(let j=0;j<c;j++){if(!dt){m+=c-j;break;}   /* 超出日曆範圍：沒有已知衝突，照後端天數 */
          const x=byD[dt],v=x?v5Num(x[k]):null;   // 此時一定有交易日曆
          if(x&&v!=null&&isFinite(+v)&&(+v===0||Math.sign(+v)!==sg))break;m++;dt=_prevTd(dt);}return m;};
        /* 只採用有檢查交易日連續的來源：FinMind（sec_chips）與 T86（_inst_streak）；官方補位的天數沒有檢查交易日，不採用（Codex #295 第 11 輪） */
        const _fc=(fm.chips&&fm.chips.fallback!=='official')?fm.chips:{};
        [[(_fc.streak||{})[k],_lastD(_fc.days)],[(((d.inst||{}).streak)||{})[k],_lastD((d.inst||{}).days)]].forEach(([c,ld])=>{
          /* 來源末日可以早於合併末日，只要那天在已走過（同方向、交易日連續）的明細裡就能接上：總天數＝之後的天數＋來源天數（Codex #295 第 10 輪） */
          const at=ld?walked.indexOf(ld):-1;
          if(c!=null&&isFinite(+c)&&at>=0&&Math.sign(+c)===sg&&at+Math.abs(+c)>n)n=Math.max(n,capped(at+Math.abs(+c)));});}
      return n*sg;},
    st=days.length?{foreign:stk('foreign'),trust:stk('trust'),dealer:stk('dealer')}:{};   // 連續天數不需滿 5 筆（5 筆門檻只用於 5 日合計）
  /* 2026-12-06（驗算）：明細只帶最近 10 天時，前端湊不滿 20 天；改用後端已檢查「20 個連續交易日」的合計（同一個最新日期、四欄都有值才採用）。
     官方補位（fallback='official'）的合計沒有檢查交易日連續，不採用（Codex＋Claude 審查 12/06） */
  const _lt=days.length?days[days.length-1].date:null,_fc=fm.chips||{},_b20=_fc.sum20,
    _bk=_fc.fallback!=='official'&&_b20&&typeof _b20==='object'&&_lt&&String(_fc.date||'').slice(0,10)===String(_lt).slice(0,10)&&['foreign','trust','dealer','total'].every(k=>v5Num(_b20[k])!=null)?{foreign:v5Num(_b20.foreign),trust:v5Num(_b20.trust),dealer:v5Num(_b20.dealer),total:v5Num(_b20.total),n:20}:null;
  const _s20=sum(20);
  /* sum20L＝只用本頁明細算的舊口徑，給「系統評分」用（評分方法需站主核准才能改，這裡不動）；sum20 給卡片顯示 */
  const _full=o=>!!o&&['foreign','trust','dealer','total'].every(k=>o[k]!=null);   /* 卡片：四欄完整且有交易日曆核對的本地合計 → 已驗證的後端合計 → 本地合計（沒有日曆時本地只是日曆天近似，排在後端之後；Codex 12/06） */
  return {days,sum5:sum(5)||{},sum20:(_td&&_full(_s20))?_s20:(_bk||_s20||{}),sum20L:_s20||{},streak:st,latest:_lt};
}
// 系統評分（本頁規則計算，非訊號掃描分數）：技術 40% · 籌碼 30% · 基本面 30%
function v5Score(){
  const d=_v5.d||{},it=((d.indicator_reading||{}).items||[]);
  const tech=it.length?Math.round(it.reduce((a,x)=>a+(x.tone==='up'?1:x.tone==='neutral'?.5:0),0)/it.length*100):null;
  const IV=v5Inst(),s20=IV.sum20L,s5=IV.sum5,st=IV.streak;
  let chip=null;if(s20.total!=null&&s5.total!=null){chip=50+(s20.total>0?15:s20.total<0?-15:0)+(s5.total>0?10:s5.total<0?-10:0)+((st.trust||0)>=3?10:(st.trust||0)<=-3?-10:0)+((st.foreign||0)>=3?15:(st.foreign||0)<=-3?-15:0);chip=Math.max(0,Math.min(100,chip));}
  const fund=(d.fundamental_profile||{}).score??null;
  const parts=[[tech,.4],[chip,.3],[fund,.3]].filter(x=>x[0]!=null),w=parts.reduce((a,x)=>a+x[1],0);
  const tot=w?Math.round(parts.reduce((a,x)=>a+x[0]*x[1],0)/w):null;
  const lab=tot==null?'資料不足':tot>=70?'偏多':tot>=55?'中性偏多':tot>=45?'中性':tot>=30?'中性偏空':'偏空';
  return {tech,chip,fund,tot,lab};
}
function v5Levels(){
  const d=_v5.d||{},sr=((d.indicators||{}).support_resistance)||{},px=(d.info||{}).close,sg=d.active_signal,ema=(d.indicators||{}).ema||{};
  const uq=a=>a.filter((v,i)=>!i||Math.abs(v-a[i-1])/a[i-1]>0.002);   // 來源偶有重複或幾乎相同的價位，合併
  const R=uq((sr.all_resistances||[]).filter(v=>v>px).sort((a,b)=>a-b)),S=uq((sr.all_supports||[]).filter(v=>v<px).sort((a,b)=>b-a));
  const rows=[];
  if(R[1]!=null)rows.push(['壓力 2','次一壓力',R[1],'up']);
  if(R[0]!=null)rows.push(['壓力 1','最近壓力',R[0],'up']);
  rows.push(['現價',((d.info||{}).quote_date||'').slice(5).replace('-','/')+' 收盤',px,'']);
  if(S[0]!=null)rows.push(['支撐 1','最近支撐',S[0],'down']);
  if(sg&&sg.stop_loss)rows.push(['停損建議','訊號停損',sg.stop_loss,'down']);else if(S[1]!=null)rows.push(['支撐 2','次一支撐',S[1],'down']);
  /* 2026-12-06（驗算）：後端 e50 欄位實際是 config.py ema_slow＝60 日 EMA（欄位名沿用舊稱），標籤照實際週期 */if(ema.e50)rows.push(['60 日 EMA','中期均線',ema.e50,ema.e50>px?'up':'down']);
  return rows;
}
function v5Lv(){return v5Levels().map(([k,m,v,c])=>`<div class="r-lv"><span>${k}</span><span class="m">${m}</span><b class="${c==='up'?'u':c==='down'?'d':''}">${v5F(v)}</b></div>`).join('');}
// 財報體質 12 項（FinMind 財報指標，最新一季）
/* 2026-12-03 STRAT-1203-FINGROWTH 顯示：金融保險業判斷（FinMind 產業別；研究頁另可用官方季報分類） */
/* 外行人首測 #28 合併：另可傳產業名稱（雷達頁只有 sector），銀行／證券／金控一併判斷 */
function v5IsFin(fm,pq,sector){return /金融|銀行|保險|證券|金控/.test(String(((fm||{}).indicators||{}).industry||sector||''))||['bd','fh','basi','ins'].includes((pq||{}).industry_type);}
/* 小基期防呆：基期 ≤ 0 不算百分比（轉盈／續虧）；漲幅超過 +400% 照實顯示數值，旁邊加小字「基期低」提醒（2026-12-06 Codex D） */
const v5LowB='<small style="font-weight:400;color:var(--t3);margin-left:3px" title="年增率超過 400%：百分比很大時參考性較低，請對照實際金額（不代表基期一定偏低）">增幅逾 400%</small>';
function v5Chg(cur,base,dg){cur=v5Num(cur);base=v5Num(base);if(cur==null||base==null)return {t:'—',v:null};
  if(base<=0)return {t:base<0&&cur>0?'轉盈':base<0&&cur<0?'續虧':'—',v:null};const r=(cur/base-1)*100;return {t:v5SP(r,dg==null?1:dg)+(r>400?v5LowB:''),v:r};}
const v5Yp=(v,dg)=>v5Num(v)==null?'—':v5SP(v,dg==null?1:dg)+(+v>400?v5LowB:'');   /* 年增率 > +400%：照實顯示數值，另加小字「基期低」 */
function v5Checks(fmIn,finIn){
  const fm=fmIn||_v5.fm;if(!fm||!fm.indicators||!fm.indicators.ok)return null;
  const fin=finIn!=null?!!finIn:v5IsFin(fm,fmIn?null:((_v5.d||{}).profitability_quality),fmIn?null:(((_v5.d||{}).info||{}).sector));
  const M={};(fm.indicators.metrics||[]).forEach(m=>{M[m.key]=m.rows||[];});
  const L=k=>{const r=M[k]||[];return r.length?r[r.length-1]:null;},v=k=>(L(k)||{}).value,yo=k=>(L(k)||{}).yoy;
  const ttm=k=>{const r=(M[k]||[]).slice(-4);return r.length===4&&r.every(x=>v5Num(x.value)!=null)&&v5QCont(r.map(x=>x.date))?r.reduce((a,x)=>a+v5Num(x.value),0):null;};   /* 四季任一缺或不連續就不加總 */
  const rv=(fm.revenue||{});
  /* 現金流近四季：有現金流量表逐季資料時，與現金流量卡用同一份資料、同一算法（FCF＝營業現金流 − |資本支出|，連續四季、全齊）；沒有才用財報指標 */
  const _cfq=((fm.cashflow||{}).quarters)||[],cfT=k=>{if(!_cfq.length)return ttm(k);const v=v5T4(_cfq,k==='fcf'?v5Fcf:(x=>x[k]));return v==null?null:v/1e8;};
  const ck=(ok,n,rule,val)=>({ok:ok==null?null:!!ok,n,rule,val});
  /* 2026-12-06（Codex H）：每一項標示自己的資料期別（各科目最新一季不一定相同） */
  const pr=k=>(L(k)||{}).period||'',_cfL=_cfq.map(x=>v5Qk(x.date)).filter(k=>/^\d{4}-\d{2}$/.test(k)).sort().pop(),
    _rvL=((rv.months||[]).slice(-1)[0]||{}).ym,
    PER={'毛利率':pr('gross'),'營業利益率':pr('op'),'單季 ROE':pr('roe'),'季營收年增':pr('revenue'),'EPS 年增':pr('eps'),'近 3 月營收年增率平均':_rvL?'至 '+String(_rvL).replace('-','/'):'',
      '負債比率':pr('debt_ratio'),'流動比率':pr('current_ratio'),'股東權益比率':pr('equity_ratio'),'營業現金流（近四季）':_cfq.length?(_cfL?'至 '+_cfL.slice(0,4)+'Q'+Math.ceil(+_cfL.slice(5)/3):''):pr('ocf'),
      '自由現金流（近四季）':_cfq.length?(_cfL?'至 '+_cfL.slice(0,4)+'Q'+Math.ceil(+_cfL.slice(5)/3):''):pr('fcf'),'營業現金流／淨利':pr('ocf_ni')},
    tagP=G=>G.forEach(g=>g[1].forEach(c=>{if(!c.na&&PER[c.n])c.per=PER[c.n];}));
  const na=(n,why)=>({ok:null,na:true,n,rule:why,val:'不適用'});
  if(fin){   /* 金融保險業：毛利、營益率、負債／流動／權益比率、現金流、營收年增不適用（財報結構不同、營收含投資損益） */
    const G=[
      ['獲利能力',[na('毛利率','金融業無毛利'),na('營業利益率','金融業無營業利益'),ck(v('roe')!=null?v('roe')>=2.5:null,'單季 ROE','≥ 2.5%（年化約 10%）',v5FP(v('roe'),2))]],
      ['成長動能',[na('季營收年增','營收含投資損益'),ck(yo('eps')!=null?yo('eps')>0:null,'EPS 年增','> 0',v5SP(yo('eps'),1)),na('近 3 月營收年增率平均','營收含投資損益')]],
      ['財務安全',[na('負債比率','以存款、保單負債營運'),na('流動比率','金融業不分流動'),na('股東權益比率','金融業槓桿結構不同')]],
      ['現金流',[na('營業現金流（近四季）','存放款進出不代表本業'),na('自由現金流（近四季）','金融業不適用'),na('營業現金流／淨利','金融業不適用')]]
    ];
    tagP(G);const all=G.flatMap(g=>g[1]),pass=all.filter(c=>c.ok===true).length,n=all.filter(c=>c.ok!=null).length;
    return {G,pass,n,period:(L('eps')||{}).period,M,ttm,v,fin:true,na:all.filter(c=>c.na).length};
  }
  const G=[
    ['獲利能力',[ck(v('gross')!=null?v('gross')>=30:null,'毛利率','≥ 30%',v5FP(v('gross'),1)),ck(v('op')!=null?v('op')>=10:null,'營業利益率','≥ 10%',v5FP(v('op'),1)),ck(v('roe')!=null?v('roe')>=3:null,'單季 ROE','≥ 3%（年化約 12%）',v5FP(v('roe'),2))]],
    ['成長動能',[ck(yo('revenue')!=null?yo('revenue')>0:null,'季營收年增','> 0',v5SP(yo('revenue'),1)),ck(yo('eps')!=null?yo('eps')>0:null,'EPS 年增','> 0',v5SP(yo('eps'),1)),ck(rv.yoy_3m_avg!=null?rv.yoy_3m_avg>0:null,'近 3 月營收年增率平均','> 0',v5SP(rv.yoy_3m_avg,1))]],
    ['財務安全',[ck(v('debt_ratio')!=null?v('debt_ratio')<=50:null,'負債比率','≤ 50%',v5FP(v('debt_ratio'),1)),ck(v('current_ratio')!=null?v('current_ratio')>=150:null,'流動比率','≥ 150%',v5FP(v('current_ratio'),0)),ck(v('equity_ratio')!=null?v('equity_ratio')>=50:null,'股東權益比率','≥ 50%',v5FP(v('equity_ratio'),1))]],
    ['現金流',[ck(cfT('ocf')!=null?cfT('ocf')>0:null,'營業現金流（近四季）','> 0',cfT('ocf')==null?'—':v5Yi(cfT('ocf')*1e8)),ck(cfT('fcf')!=null?cfT('fcf')>0:null,'自由現金流（近四季）','> 0',cfT('fcf')==null?'—':v5Yi(cfT('fcf')*1e8)),ck(v('ocf_ni')!=null?v('ocf_ni')>=80:null,'營業現金流／淨利','≥ 80%',v5FP(v('ocf_ni'),0))]]
  ];
  tagP(G);const all=G.flatMap(g=>g[1]),pass=all.filter(c=>c.ok===true).length,n=all.filter(c=>c.ok!=null).length;
  return {G,pass,n,fin,na:all.filter(c=>c.na).length,period:(L('eps')||{}).period,M,ttm,v};
}
/* 2026-12-06：/api/instruments 有區塊讀取失敗時列出是哪幾塊（站主滑過可看原因；會員只看中性說明），缺的欄位顯示「—」不是 0 */
function v5ErrNote(){const E=(((_v5.d||{}).failed_blocks)||[]).filter(e=>e&&e.label);if(!E.length)return '';
  return `<div class="o-lbl" role="status" style="margin:0 0 10px;color:var(--warn)">部分資料暫時讀取失敗：${E.map(e=>e.detail?`<span title="${v5E(e.detail)}">${v5E(e.label)}</span>`:v5E(e.label)).join('、')}（相關欄位顯示「—」，不代表數值為 0）</div>`;}
function v5Draw(){
  const el=document.getElementById('v5-body');if(!el)return;
  const t=_v5.tab;
  document.querySelectorAll('#v5-tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t===t));
  const chart=`<section class="o-card o-c8"><div class="o-ch" style="align-items:flex-start"><div><h2>技術線圖</h2><span class="o-mt" id="v5-chart-mt"></span></div><div class="v5-ctl r-ctl"></div></div><div class="o-cb" id="v5-chart"></div></section>`;
  const html={ov:v5TabOv,tech:v5TabTech,chip:v5TabChip,fin:v5TabFin,co:v5TabCo}[t]();
  /* 2026-12-02（第三方審查／Codex 根因 7）：FinMind 資料晚到會改變評分；頁首與評分卡用同一次計算，避免 36 vs 53 */
  try{const hs=document.getElementById('v5-hd-score'),sc2=v5Score();if(hs){const ok=!!(sc2&&sc2.tot!=null);hs.hidden=!ok;hs.textContent=ok?'系統評分 '+sc2.tot:'';}}catch(e){}
  el.innerHTML=`${v5ErrNote()}<div class="r-g">${t==='ov'||t==='tech'?chart:''}${html}</div>`;
  if(t==='ov'||t==='tech')v5Chart();
  const ai=document.getElementById('v5-ai-host');if(ai&&_v5.aiNode)ai.appendChild(_v5.aiNode);
  /* 標籤防重疊：畫完立即依實際寬度排一次（不等下一幀，避免先閃一下重疊）；之後的寬度變化由 ResizeObserver 處理 */
  try{v5FitWatch(el);v5FixSvgText(el);}catch(e){}
}
function v5TabOv(){
  const d=_v5.d,fm=_v5.fm,sc=v5Score(),sg=d.active_signal,info=d.info||{};
  const bar=(n,v)=>`<div class="r-sc"><span>${n}</span><div class="o-bar" style="background:#2a2a2e"><i style="flex:${v??0};background:#fff"></i><i style="flex:${100-(v??0)}"></i></div><span class="o-mono" style="text-align:right">${v??'—'}</span></div>`;
  const plan=sg?`以訊號停損 <b style="color:#fff">${v5F(sg.stop_loss)}</b> 計算，${sg.suggested_shares!=null?`建議 <b style="color:#fff">${(+sg.suggested_shares).toLocaleString()} 股</b>（風險 ${v5FP(sg.risk_pct,2)}）`:`單筆風險 ${v5FP(sg.risk_pct,2)}（股數依你的資金試算，見訊號頁部位計算）`}。`:!document.documentElement.classList.contains('is-owner')?'本站訊號紀錄不對會員公開；價位僅供觀察，不構成建議。':`目前無有效訊號；價位僅供觀察，不產生部位建議。`;
  const score=`<section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>系統評分</h2><span class="o-mt">技術 40% · 籌碼 30% · 基本面 30%${[sc.tech,sc.chip,sc.fund].some(v=>v==null)?'（缺資料的項目不計入，其餘依比例加權）':''}</span></div></div><div class="o-cb" style="display:flex;flex-direction:column;gap:16px">
    <div style="display:flex;align-items:flex-end;gap:14px"><span style="font:500 64px/60px var(--sans);letter-spacing:-.04em">${sc.tot??'—'}</span><span style="padding-bottom:6px"><span style="display:block;font:600 15px/20px var(--sans)">${sc.lab}</span><span style="display:block;font-size:12px;color:#a1a1a8">本頁規則計算 · 非掃描訊號分數</span></span></div>
    <div style="display:flex;flex-direction:column;gap:10px">${bar('技術面',sc.tech)}${bar('籌碼面',sc.chip)}${bar('基本面',sc.fund)}</div>${sc.chip==null?'<div style="font-size:12px;color:#a1a1a8">籌碼面需要本頁連續 20 個交易日的三大法人明細，目前明細不足 20 日或中間有缺，總分只用技術面與基本面計算。</div>':''}
    <div><div class="o-lbl" style="margin-bottom:2px">關鍵價位${info.live?'（含今日暫定K棒，未收盤）':''}</div>${v5Lv()}</div>
    <div class="o-inset" style="font-size:12px;line-height:18px;color:#a1a1a8">${plan}</div></div></section>`;
  // 研究摘要
  const it=((d.indicator_reading||{}).items||[]),ins=(fm&&fm.insights)||[];
  /* 2026-12-02（第三方審查）：基本面標籤有好有壞，原本一律放進「多方理由」（例如把「月營收年減 −35%」當多方）。先分好壞。
     另外「三大法人買賣超 0 張」這類零值提醒不列為留意事項。 */
  const _ft=(d.fundamental_profile||{}).tags||[],_neg=t=>/年減|減速|虧損|季減|偏高|異常|無（/.test(t),_pos=t=>!_neg(t)&&/年增|加速|連續|季增|殖利率|營業利益率/.test(t);
  const _zero=t=>/賣超 0 張|買超 0 張|合計[買賣]超 0 張/.test(String(t||''));
  const bull=[...it.filter(x=>x.tone==='up').map(x=>x.reading),...ins.filter(x=>x.level==='good'&&!_zero(x.text)).map(x=>x.text),..._ft.filter(_pos).slice(0,2)].slice(0,4);
  const risk=[...it.filter(x=>x.tone==='down').map(x=>x.reading),...ins.filter(x=>(x.level==='warn'||x.level==='bad')&&!_zero(x.text)).map(x=>x.text),..._ft.filter(_neg).slice(0,2)].slice(0,4);
  const sr=(d.indicators||{}).support_resistance||{};
  const act=sg?`已有${sg.direction==='buy'?'多':'空'}方訊號（評分 ${v5E(sg.score)}）：進場 ${v5F(sg.entry_zone_low)}–${v5F(sg.entry_zone_high)}、停損 ${v5F(sg.stop_loss)}、目標 ${v5F(sg.tp1)}。`:!document.documentElement.classList.contains('is-owner')?`${sr.nearest_resistance?`最近壓力 <b>${v5F(sr.nearest_resistance)}</b>、支撐 <b>${v5F(sr.nearest_support)}</b>。`:''}本站訊號紀錄不對會員公開。`:`尚未觸發訊號。${sr.nearest_resistance?`最近壓力 <b>${v5F(sr.nearest_resistance)}</b>、支撐 <b>${v5F(sr.nearest_support)}</b>，`:''}收盤後掃描符合條件時會產生訊號。`;
  const ul=(a,ic,c)=>a.length?a.map(s=>`<div style="display:flex;gap:8px;font-size:13px;line-height:20px"><span style="flex:none;color:${c}">${ic}</span><span>${v5E(s)}</span></div>`).join(''):'<div class="o-lbl">—</div>';
  // ★ 2026-11-12 逐棒資料契約階段 2（LIVE10 缺口補齊）：「盤中（暫定）／收盤」優先吃後端逐棒
  // is_final 真實欄位（末棒日期與報價日同日才可比）；舊棒無紀錄（NULL）或日期不同才退回原本
  // 以報價狀態（info.live）的推斷——備援，不假裝有逐棒紀錄。
  const _ohl=d.ohlcv||{},_lbD=((_ohl.dates||[]).slice(-1)[0]||'').slice(0,10);
  const _lbSame=_lbD&&_lbD===(info.quote_date||'');
  const _prov='盤中（暫定，未收盤——今日K棒未完成，收盤後數字可能不同）';
  const sessTxt=(_lbSame&&_ohl.last_bar_final===1)?'收盤（K棒已定案）':(_lbSame&&_ohl.last_bar_final===0)?_prov:(info.live?_prov:'收盤');
  const summ=`<section class="o-card o-c12"><div class="o-ch"><div><h2>研究摘要</h2><span class="o-mt">依技術、籌碼、財報規則自動整理 · ${v5E((info.quote_date||'').slice(5).replace('-','/'))} ${sessTxt}</span></div><span class="o-tag r-dk">結論：${sc.lab}</span></div>
    <div class="o-cb r-3"><div style="display:flex;flex-direction:column;gap:8px"><div class="o-lbl">多方理由</div>${ul(bull,'▲','var(--o-up)')}</div><div style="display:flex;flex-direction:column;gap:8px"><div class="o-lbl">留意事項</div>${ul(risk,'◆','var(--warn)')}</div>
    <div class="o-inset" style="display:flex;flex-direction:column;gap:10px;background:var(--acc-soft)"><div class="o-lbl" style="color:var(--acc)">規則摘要</div><div style="font:500 14px/22px var(--sans)">${act}</div><div class="o-row" style="gap:8px;flex-wrap:wrap">${_me&&_me.user?`<button class="btn primary sm" data-code="${v5E(info.code)}" data-name="${v5E(info.name||'')}" data-close="${v5Num(info.close)??''}" onclick="mwAlertOpen(this.dataset.code,this.dataset.name,this.dataset.close===''?'':+this.dataset.close)">到價提醒</button>`:''}<span>${wlStar(d.ticker)}</span></div></div></div></section>`;
  // 基本面體檢
  const fp=d.fundamental_profile||{},rev=d.monthly_revenue||{},pq=d.profitability_quality||{},C=v5Checks();
  const ring=(n,t)=>{const r=32,c=2*Math.PI*r,miss=v5Num(n)==null,p=miss?0:Math.max(0,Math.min(1,n/t));return `<svg viewBox="0 0 80 80" style="width:80px;height:80px;flex:none" aria-hidden="true"><circle cx="40" cy="40" r="${r}" style="fill:none;stroke:var(--s3);stroke-width:8"/><circle cx="40" cy="40" r="${r}" style="fill:none;stroke:var(--ink);stroke-width:8;stroke-linecap:round;stroke-dasharray:${(c*p).toFixed(1)} ${c.toFixed(1)};transform:rotate(-90deg);transform-origin:40px 40px"/><text x="40" y="45" text-anchor="middle" style="font:600 ${t===100?20:18}px var(--sans);fill:var(--ink)">${miss?'—':t===100?v5F(n,0):n+'/'+t}</text></svg>`;};
  const failed=C?C.G.flatMap(g=>g[1]).filter(c=>c.ok===false).map(c=>c.n):[];
  const fund=v5Card('o-c4','基本面體檢',C?`FinMind 財報 ${C.n} 項檢核`:'營收・獲利・估值',`<div style="display:flex;flex-direction:column;gap:14px"><div style="display:flex;align-items:center;gap:16px">${C?ring(C.pass,C.n):ring(fp.score,100)}<div><div style="font:600 15px/20px var(--sans)">${C?(C.pass>=C.n-1?'財務體質優良':C.pass>=C.n*.7?'財務體質尚可':'財務體質偏弱'):'基本面 '+v5E(fp.grade||'—')}</div><div style="font-size:12px;line-height:18px;color:var(--t3)">${C?(failed.length?`未通過 ${failed.length} 項：`+v5E(failed.slice(0,4).join('、'))+(failed.length>4?' 等':''):'全部通過')+(C.na?`；金融業不適用 ${C.na} 項`:''):(fm?'目前沒有足夠的財報資料可做體檢':'財報資料載入中…')}</div></div></div>
    ${fp.financial?(()=>{const g=(fp.parts||{})['成長']||{};return `<div class="r-kv"><span>累計淨利年增${g.period?`（${v5E(g.period)}，官方季報）`:'（官方季報）'}</span><b class="${v5C(g.net_income_yoy)}">${g.net_income_yoy!=null?v5SP(g.net_income_yoy,1):'—'}</b></div>${g.net_income_yoy==null&&fp.growth_note?`<div class="o-lbl">${v5E(fp.growth_note)}</div>`:''}`;})():''}
    <div class="r-kv"><span>月營收年增（${v5E(fmtMinguoYM(rev.period))}）${fp.financial?'<small style="color:var(--t3)">金融業不列入評分</small>':''}</span><b class="${fp.financial?'':v5C(rev.yoy_pct)}">${v5SP(rev.yoy_pct,1)}</b></div><div class="r-kv"><span>累計營收年增${(()=>{const p=fmtMinguoYM(rev.period),m=/^(\d{4})-(\d{2})$/.exec(p);return m?`（${m[1]} 年 ${+m[2]===1?'1 月':'1～'+(+m[2])+' 月'}）`:'';})()}</span><b class="${v5C(rev.cum_yoy_pct)}">${v5SP(rev.cum_yoy_pct,1)}</b></div>
    ${(()=>{/* 第三方 H1：總覽與財務分頁口徑一致——優先用「單季」（財務分頁也是單季）；反推不出時才用年初累計，並寫明 */
      const sq=pq.gross_margin_pct_single_q!=null||pq.operating_margin_pct_single_q!=null,
            gm=sq?pq.gross_margin_pct_single_q:pq.gross_margin_pct,om=sq?pq.operating_margin_pct_single_q:pq.operating_margin_pct??pq.operating_margin_pct_cum,
            q1=/Q1$/.test(String(pq.period||'')),   /* 第一季的年初累計就是單季 */
            lb=pq.period?`${v5E(rocP(pq.period))} ${sq||q1?'單季':'年初累計'}`:(sq?'單季':'');
      /* 第三方 M3：金融業財報模板不同——證券（bd）、金控（fh）、銀行（basi）沒有毛利；金控與銀行的「營益率」欄位其實是稅前淨利率 */
      const it=pq.industry_type,noGm=['bd','fh','basi','ins'].includes(it),pre=['fh','basi'].includes(it);
      return `<div class="r-kv"><span>毛利率${noGm||!lb?'':`（${lb}）`}</span><b>${noGm?'<span style="color:var(--t3);font-weight:400">不適用（金融業無毛利）</span>':v5FP(gm,1)}</b></div><div class="r-kv"><span>${pre?'稅前淨利率':'營業利益率'}${lb?`（${lb}）`:''}</span><b>${v5FP(om,1)}</b></div>`;})()}</div>`,`<span class="o-lk" onclick="v5Set('tab','fin')">詳細 →</span>`);
  // 估值位置
  const pv=(fm&&fm.valuation&&fm.valuation.per)||null,val=d.valuation||{},peers=d.peers||{};
  const fvo=fm&&fm.valuation&&fm.valuation.ok&&fm.valuation.fallback==='official'?fm.valuation:null;   // #67 官方補位：只有最新一期
  let valB;
  if(fvo){valB=`<div class="r-kv"><span>本益比</span><b>${v5U((fvo.per||{}).cur,1,'倍')}</b></div><div class="r-kv"><span>股價淨值比</span><b>${v5U((fvo.pbr||{}).cur,2,'倍')}</b></div><div class="r-kv"><span>殖利率</span><b>${v5Yld(fvo.yield)}</b></div><div class="r-kv"><span>同業本益比中位數</span><b>${v5U(peers.median_pe,1,'倍')}</b></div>
      <div class="o-lbl" style="margin-top:8px">FinMind 暫時取不到近一年本益比，這裡是官方最新一期（${v5E(fvo.source||'')}，資料日 ${v5E(fvo.date||'—')}），沒有近一年位置。</div>`;}
  else if(pv&&pv.min!=null&&pv.max>pv.min){/* 2026-12-03 外行人首測 #16：頁首與本卡同一個本益比／淨值比（官方值優先；沒有才用近一年序列的最新值） */
    const peNow=val.pe!=null?val.pe:pv.cur,pos=Math.max(0,Math.min(100,(peNow-pv.min)/(pv.max-pv.min)*100)),tag=pv.pctile>=80?['偏高','alert']:pv.pctile>=60?['略高於中位','warn']:pv.pctile<=20?['偏低','up']:['合理區間',''];
    valB=`<div style="display:flex;align-items:baseline;gap:8px"><span class="o-big">${v5F(peNow,1)}<span style="font-size:14px;color:var(--t3)"> 倍</span></span><span class="o-tag ${tag[1]}">${tag[0]}</span></div>
      <div><div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:3px;height:10px"><i style="border-radius:3px;background:#e6f4ec"></i><i style="border-radius:3px;background:var(--s3)"></i><i style="border-radius:3px;background:#fdf3e6"></i><i style="border-radius:3px;background:#fdecea"></i></div><div style="position:relative;height:0"><i style="position:absolute;left:${pos.toFixed(0)}%;top:-14px;width:3px;height:18px;margin-left:-1.5px;border-radius:2px;background:var(--ink)"></i></div>
      <div style="display:flex;justify-content:space-between;font:400 11px/14px var(--mono);color:var(--t3);margin-top:8px"><span>${v5F(pv.min,1)}x</span><span>中位 ${v5F(pv.median,1)}x</span><span>${v5F(pv.max,1)}x</span></div></div>
      <div><div class="r-kv"><span>本益比百分位（近 ${v5E((fm.valuation||{}).n_days)} 日）</span><b>${v5E(pv.pctile)}%</b></div><div class="r-kv"><span>股價淨值比</span><b>${v5U(val.pb??(fm.valuation.pbr||{}).cur,2,'倍')}</b></div><div class="r-kv"><span>殖利率</span><b>${v5Yld(val.yield_pct??fm.valuation.yield)}</b></div><div class="r-kv"><span>同業本益比中位數</span><b>${v5U(peers.median_pe,1,'倍')}</b></div></div>`;}
  else valB=`<div class="r-kv"><span>本益比</span><b>${v5U(val.pe,1,'倍')}</b></div><div class="r-kv"><span>股價淨值比</span><b>${v5U(val.pb,2,'倍')}</b></div><div class="r-kv"><span>殖利率</span><b>${v5Yld(val.yield_pct)}</b></div><div class="r-kv"><span>同業本益比中位數</span><b>${v5U(peers.median_pe,1,'倍')}</b></div>${fm?'':'<div class="o-lbl" style="margin-top:8px">本益比區間載入中…</div>'}`;
  const valC=v5Card('o-c4','估值位置',fvo?'官方最新一期':pv&&pv.min!=null?'本益比近一年區間':'官方估值',`<div style="display:flex;flex-direction:column;gap:16px">${valB}</div>`,`<span class="o-lk" onclick="v5Set('tab','fin')">河流圖 →</span>`);
  // 風險警示
  const fl=d.flags||{},sh=fl.short||{},mg=(fm&&fm.margin)||{},rk=[];
  rk.push(info.is_disposal_or_attention?['◆ 注意','alert','注意股／處置股','目前列入 TWSE 處置或注意名單']:['未列入','','注意股／處置股','目前未列入']);
  (fl.flags||[]).forEach(f=>rk.push([f.level==='fail'?'✕ 警示':'◆ 留意',f.level==='fail'?'alert':'warn',v5E(f.text),'']));
  if(pv&&v5Num(pv.pctile)!=null)rk.push(v5Num(pv.pctile)>=80?['◆ 留意','warn','估值偏高',`本益比位於近一年 ${v5F(pv.pctile,0)} 百分位`]:['一般區間','','估值位置',`本益比位於近一年 ${v5F(pv.pctile,0)} 百分位`]);
  if(C){const oc=C.v('ocf_ni');if(oc!=null)rk.push(oc>=80?['良好','up','盈餘品質',`營業現金流／淨利 ${v5FP(oc,0)}`]:['◆ 留意','warn','盈餘品質',`營業現金流／淨利 ${v5FP(oc,0)}`]);}
  if(mg.margin_use_pct!=null){const mgs=mg.fallback==='official'?`（官方最新一期${mg.date?'，'+v5E(mg.date):'，官方未附日期'}）`:(mg.date?`（${v5E(mg.date)}）`:'');
    rk.push(mg.margin_use_pct>=30?['◆ 留意','warn','融資使用率偏高',v5FP(mg.margin_use_pct,1)+mgs]:['一般區間','','融資使用率',v5FP(mg.margin_use_pct,1)+mgs]);}
  const stf=(v5Inst().streak||{}).foreign;if(stf!=null&&Math.abs(stf)>=5)rk.push(stf<0?['◆ 留意','warn','外資連續賣超',`${Math.abs(stf)} 日`]:['良好','up','外資連續買超',`${stf} 日`]);
  if(sh.sbl_short_chg_lots!=null&&sh.sbl_short_chg_lots>0&&sh.sbl_short_lots)rk.push(['◆ 留意','warn','借券賣出增加',`${v5E(sh.chg_days)} 日 +${v5U(sh.sbl_short_chg_lots,0,'張')}，餘額 ${v5U(sh.sbl_short_lots,0,'張')}`]);
  const riskC=v5Card('o-c4','風險警示','交易與財報異常檢查',rk.slice(0,7).map(([s,c,n,m])=>`<div class="o-row2" style="padding:9px 0;align-items:center"><span class="o-tag ${c}" style="min-width:52px;justify-content:center">${s}</span><span style="flex:1;font-size:13px">${n}${m?`<span style="display:block;font-size:11px;color:var(--t3)">${m}</span>`:''}</span></div>`).join(''));
  // 事件時間軸：過去 30 天與未來 60 天
  const today=todayISO(),addD=(s,n)=>new Date(new Date(s+'T00:00:00Z').getTime()+n*864e5).toISOString().slice(0,10);
  const ev=[];
  ((fm&&fm.dividend&&fm.dividend.records)||[]).forEach(r=>{if(r.ex_cash)ev.push([r.ex_cash,'除息',`${v5E(r.period||'')} 現金 ${v5U(r.cash,2,'元')}`]);if(r.pay)ev.push([r.pay,'股利發放',`${v5U(r.cash,2,'元')}`]);});
  (d.signal_history||[]).forEach(h=>{const g=x8Date(h.generated_at);if(g)ev.push([g,(h.direction==='buy'?'多':'空')+'方訊號',`評分 ${v5E(h.score)}`]);});
  (d.material_news||[]).forEach(n=>{const g=String(n.date||'').replace(/\//g,'-').slice(0,10);if(/^\d{4}-\d\d-\d\d$/.test(g))ev.push([g,'重大訊息',v5E(String(n.subject||'').slice(0,18))]);});
  /* 2026-12-03 法說會／股東會：取自重大訊息存檔（上市＋上櫃）。日期是「公告日」，會議日期請看公告內文 */
  (((d.announcements||{}).items)||[]).forEach(n=>{const g=String(n.date||'').replace(/\//g,'-').slice(0,10),sj=String(n.subject||'');if(!/^\d{4}-\d\d-\d\d$/.test(g))return;
    const k=/法說會|法人說明會/.test(sj)?'法說會公告':/股東(常|臨時)?會/.test(sj)?'股東會公告':null;if(k)ev.push([g,k,v5E(sj.slice(0,18))]);});
  const ny=new Date(today+'T00:00:00Z');for(let k=0;k<3;k++){const m=new Date(Date.UTC(ny.getUTCFullYear(),ny.getUTCMonth()+k,10)).toISOString().slice(0,10);if(m>=today&&!_v5IsFund())ev.push([m,'月營收公布','法定期限（每月 10 日前）']);}
  const ew=ev.filter(e=>e[0]>=addD(today,-30)&&e[0]<=addD(today,60)).sort((a,b)=>a[0]<b[0]?-1:1).filter((e,i,a)=>!i||e[0]+e[1]!==a[i-1][0]+a[i-1][1]).slice(-8);
  const tl=v5Card('o-c12','事件時間軸','過去 30 天與未來 60 天',ew.length?`<div class="r-tlx" style="grid-template-columns:repeat(${Math.max(ew.length,4)},minmax(0,1fr))">${ew.map(e=>`<div class="r-tev ${e[0]<today?'past':e[0]===today?'now':'fut'}"><i></i><span class="o-mono" style="font-size:11px;color:var(--t3)">${e[0].slice(5).replace('-','/')}</span><b>${e[1]}</b><span style="color:var(--t3)">${e[2]}</span></div>`).join('')}</div>`:'<div class="o-lbl">此期間沒有事件</div>',`<span class="o-lk" onclick="go('calendar')">財經日曆 →</span>`);
  // 歷史訊號
  const hist=d.signal_history||[];
  /* 2026-12-07 隱私方案 B（Claude 審查 M3）：會員拿不到訊號紀錄，不能說成「0 筆、未觸發」 */
  const hC=!document.documentElement.classList.contains('is-owner')?v5Card('o-c7','本檔歷史訊號','','<div class="o-lbl" style="line-height:1.7">本站的訊號紀錄不對會員公開；會員可在「績效分析」查看已結案交易的彙總。</div>'):v5Card('o-c7','本檔歷史訊號',`近 180 天 ${hist.length} 筆`,hist.length?`<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>訊號日</th><th>方向</th><th>評分</th><th>當時價格</th><th>結果</th></tr></thead><tbody>${hist.map(h=>`<tr><td class="o-mono">${v5E(x8Date(h.generated_at))}</td><td><span class="o-tag solid-${h.direction==='buy'?'up':'dn'}">${h.direction==='buy'?'多':'空'}</span></td><td>${v5E(h.score)}</td><td>${v5F(h.current_price)}</td><td style="color:var(--t3)">${v5E(h.result==='pending'?'追蹤中':x8ResL(h.result,h.pnl_pct))}</td></tr>`).join('')}</tbody></table></div>`:v5Empty('近 180 天沒有訊號','這檔股票近期未觸發系統的波段訊號。'),`<span class="o-lk own-only" onclick="go('backtest')">回測細節 →</span>`);
  // 新聞與公告
  const _an=d.announcements||null,nk=_v5.news||'all',ann=(_an?_an.items:(d.material_news||[])).map(n=>({k:n.category||'公告',kc:(!_an||n.level==='high')?'warn':'',t:n.subject,s:(n.date||'')+(n.time?' '+String(n.time).slice(0,5):'')})),nw=((fm&&fm.news&&fm.news.items)||[]).map(n=>({k:'新聞',kc:'',t:n.title,s:(n.date||'')+' · '+(n.source||''),u:n.link}));
  const nl=(nk==='ann'?ann:nk==='news'?nw:[...ann,...nw]).slice(0,6);
  const nC=v5Card('o-c5','新聞與公告',`重大訊息（${_an&&_an.market?v5E(_an.market)+'・':''}近 ${_an&&_an.days?_an.days:30} 天）與近期新聞`,nl.length?nl.map(n=>`<div class="o-row2"><span class="o-tag ${n.kc}" style="flex:none">${n.k}</span><span style="flex:1;min-width:0;font:500 13px/19px var(--sans)">${n.u?`<a href="${v5E(safeU(n.u))}" target="_blank" rel="noopener noreferrer" style="color:inherit;text-decoration:none">${v5E(n.t)}</a>`:v5E(n.t)}<span style="display:block;font:400 12px/16px var(--sans);color:var(--t3);margin-top:2px">${v5E(n.s)}</span></span></div>`).join(''):`<div class="o-lbl" style="padding:12px 0">${(()=>{const fn=fm&&fm.news;const newsSure=!!(fn&&fn.ok&&fn.complete);const annSure=!!(_an&&_an.ok&&_an.days>0);
      /* 2026-12-02（Codex 第 2 輪）：只有「確實查完且為空」才說沒有；新聞查詢失敗／部分日期查不到／還在載入時照實說 */
      if(nk==='ann')return annSure?`近 ${_an.days} 天沒有重大訊息公告（公告存檔涵蓋的期間）`:'重大訊息公告暫時查不到，稍後重新整理會再試';
      if(nk==='news')return !fm?'新聞載入中…':newsSure?'近 7 天沒有這檔的相關新聞':'新聞有部分日期暫時查不到，稍後重新整理會再試';
      return (annSure&&newsSure)?'近期沒有公告或新聞':!fm?'新聞載入中…':'目前查到的範圍內沒有公告或新聞，但有部分資料暫時查不到，稍後重新整理會再試';})()}</div>`,`<div class="o-tabs">${[['all','全部'],['ann','公告'],['news','新聞']].map(([k,n])=>`<button class="tab${k===nk?' on':''}" onclick="_v5.news='${k}';v5Draw()">${n}</button>`).join('')}</div>`);
  /* 2026-12-02（第三方審查）：ETF／ETN 沒有營收、獲利、本益比——基本面體檢與估值卡不顯示（原本一排「—」與「財報資料載入中」） */
  if(_v5IsFund())return score+summ+v5Card('o-c4','基金類商品','ETF／ETN',`<div class="o-lbl" style="line-height:1.7">ETF、ETN 不適用營收、獲利、本益比等公司基本面檢核。請看技術面、籌碼面與「財務」分頁的配息紀錄。</div>`)+riskC+tl+hC+nC;
  return score+summ+fund+valC+riskC+tl+hC+nC;
}
function v5TabTech(){
  const d=_v5.d,ind=d.indicators||{},b=v5Bars('d'),I=b.length>30?v5Calc(b):null,lastv=a=>a?a[a.length-1]:null;
  const sig=(c,t)=>`<span class="r-sig ${c}">${t}</span>`;
  const rows=[];
  if(ind.ema&&ind.ema.valid)rows.push(['均線排列',v5E(ind.ema.alignment),ind.ema.bias&&ind.ema.bias.includes('bull')?sig('b','多'):ind.ema.bias&&ind.ema.bias.includes('bear')?sig('s','空'):sig('n','中性')]);
  if(I){const c=lastv(I.c),m20=lastv(I.m20),m60=lastv(I.m60);rows.push(['MA20 / MA60',`${v5F(m20)} / ${v5F(m60)}`,c>m20&&m20>m60?sig('b','多'):c<m20&&m20<m60?sig('s','空'):sig('n','中性')]);}
  if(ind.rsi&&ind.rsi.valid)rows.push(['RSI (14)',v5F(ind.rsi.value,1),ind.rsi.value>=70?sig('s','過熱'):ind.rsi.value>=50?sig('b','多'):ind.rsi.value<=30?sig('b','超賣'):sig('s','空')]);
  if(ind.macd&&ind.macd.valid)rows.push(['MACD 柱狀',v5F(ind.macd.histogram,2),ind.macd.histogram>0?sig('b','多'):sig('s','空')]);
  if(I){const k=lastv(I.K),dd=lastv(I.D);rows.push(['KD (9)',`${v5F(k,1)} / ${v5F(dd,1)}`,k==null||dd==null?sig('n','—'):k>dd?sig('b','多'):k<dd?sig('s','空'):sig('n','中性')]);}
  /* 2026-12-06（驗算）：ADX 只量趨勢強度、不分方向；方向看 +DI／−DI，不能一律算成多方 */
  if(ind.adx&&ind.adx.valid){const _p=v5Num(ind.adx.pdi),_n=v5Num(ind.adx.ndi),_tr=ind.adx.value>=25;rows.push(['ADX（+DI / −DI）',v5F(ind.adx.value,1)+(_p!=null&&_n!=null?`<small style="display:block;color:var(--t3)">${v5F(_p,1)} / ${v5F(_n,1)}</small>`:''),!_tr?sig('n','盤整'):_p!=null&&_n!=null&&_p>_n?sig('b','多方趨勢'):_p!=null&&_n!=null&&_n>_p?sig('s','空方趨勢'):sig('n','趨勢')]);}
  if(ind.bb&&ind.bb.valid)rows.push(['布林位置',v5E(ind.bb.position),ind.bb.bias&&ind.bb.bias.includes('bull')?sig('b','多'):ind.bb.bias&&ind.bb.bias.includes('bear')?sig('s','空'):sig('n','中性')]);
  /* 放量本身不分多空，不計入多方 */if(ind.volume&&ind.volume.valid)rows.push(['量比',v5F(ind.volume.ratio,2)+'x',ind.volume.ratio>=1.2?sig('n','放量'):ind.volume.ratio<=0.8?sig('n','量縮'):sig('n','持平')]);
  if(I){const bi=lastv(I.bias);rows.push(['乖離率 (20)',v5SP(bi,2),bi>8?sig('s','過熱'):bi<-8?sig('b','超跌'):sig('n','中性')]);}
  const nb=rows.filter(r=>r[2].includes(' b')).length,ns=rows.filter(r=>r[2].includes(' s')).length;
  const techC=v5Card('o-c4','技術指標總覽',`日線 · 多 ${nb} 空 ${ns} 中性 ${rows.length-nb-ns}`,`<div class="r-tw x-sc"><table class="r-t"><thead><tr><th>指標</th><th>數值</th><th>訊號</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${r[0]}</td><td>${r[1]}</td><td>${r[2]}</td></tr>`).join('')}</tbody></table></div>`);
  // 報酬表現：與加權指數比較
  const ix=(_v3Hist&&_v3Hist.series)||[],ret=(arr,dates,days)=>{if(!arr.length)return null;const last=arr[arr.length-1],ld=dates[dates.length-1],from=(days&&typeof days==='object')?v3MonthsBack(ld,days.m):new Date(new Date(ld+'T00:00:00Z').getTime()-days*864e5).toISOString().slice(0,10);   /* 月份區間與總覽走勢圖同一算法（第三方複測 M9） *//* 2026-12-02（第三方審查／Codex 根因 5）：基準日取「該日或之前最近一個交易日」；資料起點晚於基準日（資料不夠長）就留空，不拿第一筆冒充 */let i=-1;for(let k=dates.length-1;k>=0;k--){if(dates[k]<=from){i=k;break;}}if(i<0)return null;ret.d=dates[i];return (last/arr[i]-1)*100;};
  const ytd=(arr,dates)=>{if(!arr||!dates||!dates.length||!arr.length)return null;const y=String(dates[dates.length-1]).slice(0,4);const i=dates.findIndex(x=>x.slice(0,4)===y);if(i<1)return null;ret.d=dates[i-1];return (arr[arr.length-1]/arr[i-1]-1)*100;};   /* 基準＝去年最後一個交易日收盤；沒有就留空 */
  const sc=b.map(x=>x.c),sd=b.map(x=>x.d),ic=ix.map(x=>x.c),idt=ix.map(x=>x.d);
  const P=[['1 週',7],['1 個月',{m:1}],['3 個月',{m:3}],['6 個月',{m:6}],['今年以來',-1],['1 年',{m:12}]],_sameEnd=!!(sd.length&&idt.length&&sd[sd.length-1]===idt[idt.length-1]);   /* 超額報酬只在兩邊同一個終點日時才算 */
  /* 2026-12-06（Codex）：超額報酬要兩邊「起點日」也相同才算（個股停牌或指數缺資料時起點會不同，不能相減） */
  let _nStart=0;
  const perf=P.map(([n,dd])=>{ret.d=null;const a=dd<0?ytd(sc,sd):ret(sc,sd,dd),sa=ret.d;ret.d=null;const bb=ic.length?(dd<0?ytd(ic,idt):ret(ic,idt,dd)):null,sb=ret.d,ok=a!=null&&bb!=null&&_sameEnd&&sa!=null&&sa===sb;if(a!=null&&bb!=null&&_sameEnd&&!ok)_nStart++;return `<tr><td>${n}</td><td class="${v5C(a)}" style="font-weight:500">${a==null?'—':v5SP(a,1)}</td><td class="${v5C(bb)}">${bb==null?'—':v5SP(bb,1)}</td><td class="${v5C(ok?a-bb:null)}">${ok?v5S(a-bb,1)+' pt':'—'}</td></tr>`;}).join('');
  if(!ic.length)v3LoadHist().then(()=>{if(_v5.tab==='tech')v5Draw();});
  /* 2026-12-06 規格 TECH-04：兩邊報酬口徑不同要講清楚（本檔還原價含除權息、加權為價格指數不含息），並標出終點日 */
  const perfC=v5Card('o-c4','報酬表現',`與加權指數比較${_sameEnd?' · 截至 '+v5Md(sd[sd.length-1]):''}`,`<table class="r-t"><thead><tr><th>期間</th><th>${v5E((d.info||{}).name||'本檔')}</th><th>加權</th><th>超額</th></tr></thead><tbody>${perf}</tbody></table><div class="o-lbl" style="margin-top:8px">本檔用還原價（含除權息），加權為價格指數（不含息），超額報酬會因股息而偏高，僅供參考；兩邊的起點與最後一個交易日都相同才計算超額，起點取各區間起日當天或之前最近的交易日。${_sameEnd?'':'目前兩邊資料的最後交易日不同，超額暫不計算。'}${_nStart?`有 ${_nStart} 個期間兩邊起點日不同（停牌或資料缺漏），超額顯示「—」。`:''}</div>`);
  // 量價分布：近 60 日依收盤價分 10 個區間累計成交量
  let vpB='<div class="o-lbl">資料不足</div>';
  /* Codex 第 7 輪 #10：缺量與真零分開——全部缺量不畫、總量為 0 時占比「—」且不標最大量區、部分缺量寫出納入天數；所有價格相同時只列一個價位 */
  if(b.length>=20){const w=b.slice(-60),wv=w.filter(x=>v5Num(x.v)!=null),lo=Math.min(...w.map(x=>x.l)),hi=Math.max(...w.map(x=>x.h)),n=hi>lo?10:1,st=hi>lo?(hi-lo)/n:0,bins=Array(n).fill(0);
    if(!wv.length)vpB=`<div class="o-lbl">近 ${w.length} 日都沒有成交量資料，無法估算</div>`;
    else{wv.forEach(x=>{const k=st?Math.min(n-1,Math.max(0,Math.floor(((x.h+x.l+x.c)/3-lo)/st))):0;bins[k]+=v5Num(x.v);});   /* 缺量的那天不計入（不當 0 也不估） */
    const vsum=bins.reduce((a,v)=>a+v,0),mx=Math.max(...bins),px=b[b.length-1].c,vdg=px>=1000?0:px>=100?1:2,cur=st?Math.min(n-1,Math.max(0,Math.floor((px-lo)/st))):0,top=vsum>0?bins.indexOf(mx):-1,
      mid=i=>st?lo+st*(i+.5):lo;
    vpB=bins.map((v,i)=>({i,v})).reverse().map(({i,v})=>`<div class="r-vp"${i===cur?' style="color:var(--ink)"':''}><span>${v5F(mid(i),vdg)}</span><i style="width:${(mx>0?v/mx*100:0).toFixed(0)}%;background:${i===cur?'var(--ink)':i===top?'var(--acc)':'var(--chart-muted)'}"></i><em>${v5F(v,0)} 張 · ${vsum>0?v5FP(v/vsum*100,1):'—'}</em></div>`).join('')
      +`<div style="font-size:11px;color:var(--t3);margin-top:6px">深色為現價所在區間${top>=0&&n>1?(top===cur?'，現價區間也是最大量區':`，紫色為最大量區 ${v5F(lo+st*top,vdg)}–${v5F(lo+st*(top+1),vdg)}`):''}（價位為區間中點；還原價）${vsum>0?'':'；區間內成交量皆為 0'}${wv.length<w.length?`；${w.length} 日中 ${w.length-wv.length} 日缺成交量，未計入`:''}。</div>`;}}
  const vpC=v5Card('o-c4','日 K 估算量價分布',`近 ${Math.min(60,b.length)} 日 · 每日成交量整筆歸入當日典型價（高＋低＋收）÷3 所在區間 · 估算、非逐筆成交`,`<div style="display:flex;flex-direction:column;gap:4px">${vpB}</div>`);
  const lvC=`<section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>關鍵價位</h2><span class="o-mt">依支撐壓力與均線${(_v5.d&&_v5.d.info&&_v5.d.info.live)?'（含今日暫定K棒，未收盤）':''}</span></div></div><div class="o-cb">${v5Lv()}</div></section>`;
  return techC+perfC+vpC+lvC;
}
function v5TabChip(){
  const asc=a=>(a||[]).slice().sort((x,y)=>x.date<y.date?-1:x.date>y.date?1:0);   // 來源有的新到舊，統一舊到新
  const d=_v5.d,fm=_v5.fm,IV=v5Inst(),allD=IV.days,days=allD.slice(-20),k=_v5.cflow;
  const val=x=>k==='total'?x.total:x[k];
  const mx=Math.max(1,...days.map(x=>{const v=val(x);return v==null||!isFinite(+v)?0:Math.abs(+v);}));
  /* 2026-12-06 Codex 設計審查：補張數刻度與零軸（與柱高同一比例尺：零軸在 85px，最大值 80px），並標出最新一天的數字 */
  const fT=mx>0?v5Ticks(-mx,mx,4).filter(Number.isInteger):[],fPx=v=>85-v/mx*80,_fl=days[days.length-1],_flv=_fl?v5Num(val(_fl)):null,_fN={foreign:'外資',trust:'投信',dealer:'自營',total:'三大法人合計'}[k]||'';
  const flows=days.length?`<div style="display:flex;justify-content:flex-end;font-size:12px;color:var(--t3);margin-bottom:6px">最新 ${v5Md(_fl.date)} ${_fN}：<b class="o-mono ${v5C(_flv)}" style="margin-left:4px">${_flv==null?'—':v5S(_flv)+' 張'}</b></div><div class="v5-pw"><div class="v5-ga" aria-hidden="true">${v5YAx(fT,fPx,v5TkF(fT))}</div><div class="v5-pl"><div class="v5-gl" style="height:170px" aria-hidden="true">${v5YGr(fT.filter(v=>v!==0),fPx)}</div><div style="position:relative;display:flex;gap:5px;height:170px">${days.map(x=>{const v0=v5Num(val(x)),miss=v0==null,v=miss?0:v0,h=Math.abs(v)/mx*80;   /* 缺值不畫成 0：留空並標「無資料」 */return `<div style="flex:1;display:flex;flex-direction:column${miss?';opacity:.35;background:repeating-linear-gradient(45deg,transparent 0 4px,var(--s3) 4px 5px)':''}" title="${v5E(x.date)} ${miss?'無資料':v5S(v)+' 張'}"><div style="flex:1;display:flex;align-items:flex-end"><i style="display:block;width:100%;height:${v>0?h:0}px;border-radius:3px 3px 1px 1px;background:var(--chart-up)"></i></div><div style="height:1px;background:var(--line2)"></div><div style="flex:1;display:flex;align-items:flex-start"><i style="display:block;width:100%;height:${v<0?h:0}px;border-radius:1px 1px 3px 3px;background:var(--chart-down)"></i></div></div>`;}).join('')}</div>
    <div data-fit style="display:flex;gap:5px;margin-top:4px" aria-hidden="true">${days.map(x=>`<div style="flex:1;min-width:0;display:flex;justify-content:center"><span class="v5-fl o-mono" data-fg="d" style="color:var(--t3);white-space:nowrap">${v5Md(x.date)}</span></div>`).join('')}</div></div></div>`:'';   /* 2026-12-02（第三方審查）：補日期軸 */
  const s20=IV.sum20,fh=(fm&&fm.foreign_hold)||{};
  const _fc0=(fm&&fm.chips)||{},_chS=_fc0.stale&&(_fc0.days||[]).length,flowC=v5Card('o-c8','三大法人買賣超',`近 ${days.length} 個交易日 · 張${IV.latest?' · '+v5Md(IV.latest):''}${_chS?' · 部分沿用前次取得的資料'+(v5Num(_fc0.fetched_at)?'（'+v5E(new Date(_fc0.fetched_at*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}))+' 取得）':''):''}`,days.length?`<div style="display:flex;flex-direction:column;gap:14px">${flows}
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">外資 ${s20.n?s20.n+' 日':'近 20 日'}<b class="${v5C(s20.foreign)}">${s20.n?v5S(s20.foreign):'<span style="font-size:12px;font-weight:400;color:var(--t3)">'+(days.length<20?'只有 '+days.length+' 日資料':'資料不連續')+'</span>'}</b></div><div class="o-stat">投信 ${s20.n?s20.n+' 日':'近 20 日'}<b class="${v5C(s20.trust)}">${s20.n?v5S(s20.trust):'<span style="font-size:12px;font-weight:400;color:var(--t3)">'+(days.length<20?'只有 '+days.length+' 日資料':'資料不連續')+'</span>'}</b></div><div class="o-stat">外資持股${fh.fallback==='official'?`<span style="font-size:10px;color:var(--t3)">（官方 ${v5E(String(fh.date||'').slice(5).replace('-','/'))}）</span>`:''}<b>${fh.latest?v5FP(fh.latest.ratio,2):'—'}${v5Num(fh.chg5)!=null?` <span class="${v5C(fh.chg5)}" style="font-size:11px" title="近 5 日變化（百分點）">${v5S(fh.chg5,2)} pt</span>`:''}</b></div><div class="o-stat">自營 ${s20.n?s20.n+' 日':'近 20 日'}<b class="${v5C(s20.dealer)}">${s20.n?v5S(s20.dealer):'<span style="font-size:12px;font-weight:400;color:var(--t3)">'+(days.length<20?'只有 '+days.length+' 日資料':'資料不連續')+'</span>'}</b></div></div></div>`:v5Empty('沒有法人資料','目前沒有這檔的三大法人買賣超資料（部分上櫃股票不在來源內，或今日尚未公布）。')+(fh.latest?`<div class="o-inset" style="margin-top:12px"><div class="o-stat">外資持股（${v5E(fh.fallback==='official'?'官方 '+(fh.date||''):(fh.date||''))}）<b>${v5FP(fh.latest.ratio,2)}</b></div></div>`:''),
    `<div class="o-tabs">${[['foreign','外資'],['trust','投信'],['dealer','自營'],['total','合計']].map(([kk,n])=>`<button class="tab${kk===k?' on':''}" onclick="v5Set('cflow','${kk}')">${n}</button>`).join('')}</div>`);
  /* 明細與上方長條圖同一段日期：先列最近 5 日，其餘收在「顯示全部」裡（長條圖上的每一天都查得到數字） */
  const dAll=days.slice().reverse(),d5=dAll.slice(0,5),iRow=x=>`<tr><td class="o-mono">${v5Md(x.date)}</td><td class="${v5C(x.foreign)}">${v5S(x.foreign)}</td><td class="${v5C(x.trust)}">${v5S(x.trust)}</td><td class="${v5C(x.dealer)}">${v5S(x.dealer)}</td><td class="${v5C(x.total)}" style="font-weight:500">${v5S(x.total)}</td></tr>`,iHead='<thead><tr><th>日期</th><th>外資</th><th>投信</th><th>自營</th><th>合計</th></tr></thead>';
  const detC=v5Card('o-c4','三大法人明細',`近 ${d5.length} 個交易日 · 張`,d5.length?`<div style="overflow-x:auto"><table class="r-t">${iHead}<tbody>${d5.map(iRow).join('')}</tbody></table></div>${dAll.length>5?`<details class="r-more"><summary>顯示其餘 ${dAll.length-5} 日（與長條圖同一段）</summary><div style="overflow-x:auto"><table class="r-t">${iHead}<tbody>${dAll.slice(5).map(iRow).join('')}</tbody></table></div></details>`:''}`:'<div class="o-lbl">—</div>');
  // 2026-10-28：主力分點沒有免費來源，改用外資持股比率近 20 日（FinMind TaiwanStockShareholding）
  const fhd=asc(fm&&fm.foreign_hold&&fm.foreign_hold.days),fhl=(fm&&fm.foreign_hold)||{};
  /* 缺值（null／''）不當 0、不畫點：線在缺的那天斷開；全部相同時畫在中線 */
  const fsp=fhd.filter(x=>v5Num(x.ratio)!=null).length>1?v5Spark(fhd.map(x=>x.ratio),560,10,130):null;
  const brkC=fsp?(()=>{const W=560,lo=fsp.lo,hi=fsp.hi,lastR=v5Num(fhd[fhd.length-1].ratio),_fv=fhd.map(x=>v5Num(x.ratio)).filter(v=>v!=null),chA=_fv.length>1?Math.round((_fv[_fv.length-1]-_fv[0])*100)/100:null,pt=v=>v5Num(v)==null?'—':v5S(v,2)+' pt';
    return v5Card('o-c6','外資持股比率',`近 ${fhd.length} 個交易日 · ${v5Md(fhl.date||fhd[fhd.length-1].date)}`,`<div style="display:flex;flex-direction:column;gap:14px"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:-6px"><span class="o-lbl">依區間高低點縮放，不是從 0 起算${fsp.n<fhd.length?`（${fhd.length-fsp.n} 日缺值，線條斷開）`:''}</span><span class="o-mono" style="font-size:11px;color:var(--t2)">高 ${v5FP(hi,2)} · 低 ${v5FP(lo,2)}</span></div><svg viewBox="0 0 ${W} 140" preserveAspectRatio="none" style="display:block;width:100%;height:140px" role="img" aria-label="外資持股比率走勢，最高 ${v5FP(hi,2)}、最低 ${v5FP(lo,2)}"><path d="M0 10H${W} M0 70H${W} M0 130H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${fsp.area}" fill="var(--acc-soft)"/><path d="${fsp.line}" fill="none" stroke="var(--acc)" stroke-width="2" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg><div style="display:flex;justify-content:space-between;font:400 10px var(--mono);color:var(--t3);margin-top:-8px"><span>${v5Md(fhd[0].date)}</span><span>${v5Md(fhd[fhd.length-1].date)}</span></div>
      <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px"><div class="o-stat">最新持股<b>${v5FP(lastR,2)}</b></div><div class="o-stat">近 5 日變化<b class="${v5C(fhl.chg5)}">${pt(fhl.chg5)}</b></div><div class="o-stat">區間變化<small style="display:block;font-weight:400;font-size:10px;color:var(--t3)">與圖同一段，首末有值日相減</small><b class="${v5C(chA)}">${pt(chA)}</b></div></div></div>`);})():'';
  const bh=d.board_holding;
  const mgd=asc(fm&&fm.margin&&fm.margin.days);
  const brdC=(bh&&(bh.ratio!=null||bh.shares!=null))?v5Card('o-c6','董監持股與質押',`每月申報${bh.period?' · '+v5E(bh.period.replace('-','/')):''}`,`<div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px"><div class="o-stat">董監持股比率<b>${bh.ratio!=null?v5FP(bh.ratio,2):'—'}</b></div><div class="o-stat">董監持股（張）<b>${bh.shares!=null?v5F(bh.shares/1000,0):'—'}</b></div><div class="o-stat">持股設質比率<b>${bh.pledge_pct!=null?v5FP(bh.pledge_pct,1):'—'}</b></div></div><div class="o-lbl" style="margin-top:8px">${v5Num(bh.directors)?v5F(bh.directors,0)+' 位董事／監察人本人持股加總 ÷ 已發行股數；':''}來源：證交所／櫃買中心內部人持股申報。設質比率高代表董監把股票拿去借錢的比例高，股價大跌時可能被迫賣出。</div>`):'';
  /* 2026-12-06 站主回報「圖表都一樣、看不到數量」：原本融資、融券長條都從 0 起算，8 天內餘額只變動幾個百分比，
     每根柱子看起來一樣高，數字又只在滑鼠停留時才出現（手機看不到）。改為：最新餘額與增減直接列出、
     融資走勢線依區間高低點縮放並標出高低值、逐日明細表列出每天的融資／融券餘額與增減。 */
  const mrgC=mgd.length>1?(()=>{
    const mv=mgd.filter(x=>v5Num(x.margin)!=null),L=mgd[mgd.length-1]||{},F=mv[0]||{},LM=mv[mv.length-1]||{};
    const W=560,sp=mv.length>1?v5Spark(mgd.map(x=>x.margin),W,12,108):null,lo=sp?sp.lo:null,hi=sp?sp.hi:null;
    /* 區間增減：表格每一天都有「增減」時＝逐日增減加總（與下方表格一致，含第一天當日的增減）；
       有缺值時改用「最後一天餘額 − 第一天餘額」，並寫明是哪兩天之間 */
    /* 逐日加總前先核對鏈結：前一列餘額＋本列增減＝本列餘額（中間漏掉交易日就對不上，改用餘額差；Codex 第 5 輪） */
    /* 還要核對日期相鄰：漏掉的那天若增減剛好是 0，餘額鏈仍對得上，所以逐日相鄰另外檢查（有交易日曆用日曆，沒有就只接受前一個平日；Codex 第 7 輪 #6） */
    const _mtd=Array.isArray((_v5.d||{}).trading_days)&&_v5.d.trading_days.length?_v5.d.trading_days:null,
      _mprev=dt=>{dt=String(dt||'').slice(0,10);if(_mtd){const i=_mtd.indexOf(dt);return i>0?_mtd[i-1]:null;}const t=new Date(dt+'T00:00:00Z');if(isNaN(t))return null;do{t.setUTCDate(t.getUTCDate()-1);}while(t.getUTCDay()%6===0);return t.toISOString().slice(0,10);};
    const chgAll=mgd.every((x,i)=>{const c=v5Num(x.margin_chg);if(c==null)return false;if(!i)return true;const p=v5Num(mgd[i-1].margin),m=v5Num(x.margin);return p!=null&&m!=null&&p+c===m&&String(mgd[i-1].date).slice(0,10)===_mprev(x.date);});
    const dPer=chgAll?mgd.reduce((a,x)=>a+v5Num(x.margin_chg),0):(mv.length>1&&F.date!==LM.date)?v5Num(LM.margin)-v5Num(F.margin):null;
    const dLab=chgAll?`${mgd.length} 日融資增減合計<small style="display:block;font-weight:400;color:var(--t3)">${v5Md(mgd[0].date)}～${v5Md(L.date)}，含首日當日增減</small>`:`區間增減<small style="display:block;font-weight:400;color:var(--t3)">${mv.length>1?`${v5Md(F.date)}～${v5Md(LM.date)} 餘額差`:'資料不足'}</small>`;
    const svg=sp?`<svg viewBox="0 0 ${W} 120" preserveAspectRatio="none" style="display:block;width:100%;height:120px" role="img" aria-label="融資餘額走勢，最高 ${v5U(hi,0,'張')}、最低 ${v5U(lo,0,'張')}"><path d="M0 12H${W} M0 60H${W} M0 108H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${sp.area}" fill="var(--acc-soft)"/><path d="${sp.line}" fill="none" stroke="var(--acc)" stroke-width="2" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg><div style="display:flex;justify-content:space-between;font:400 10px var(--mono);color:var(--t3);margin-top:4px"><span>${v5Md(mgd[0].date)}</span><span>${v5Md(L.date)}</span></div>`:'';
    const rows=mgd.slice().reverse().map(x=>`<tr><td class="o-mono">${v5Md(x.date)}</td><td>${v5F(x.margin,0)}</td><td class="${v5C(x.margin_chg)}">${v5S(x.margin_chg)}</td><td>${v5F(x.short,0)}</td><td class="${v5C(x.short_chg)}">${v5S(x.short_chg)}</td></tr>`).join('');
    return v5Card('o-c6','融資融券餘額',`近 ${mgd.length} 個交易日 · 張 · ${v5Md(L.date)}`,`<div style="display:flex;flex-direction:column;gap:14px">
      <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px"><div class="o-stat">融資餘額<b>${v5F(L.margin,0)}</b></div><div class="o-stat">當日增減<b class="${v5C(L.margin_chg)}">${v5S(L.margin_chg)}</b></div><div class="o-stat">${dLab}<b class="${v5C(dPer)}">${v5S(dPer)}</b></div><div class="o-stat">融券餘額<b>${v5F(L.short,0)}</b></div><div class="o-stat">當日增減<b class="${v5C(L.short_chg)}">${v5S(L.short_chg)}</b></div><div class="o-stat">券資比<b>${v5FP(L.ratio,2)}</b></div></div>
      ${svg?`<div><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px"><span class="o-lbl">融資餘額走勢（依區間高低點縮放，不是從 0 起算${sp.flat?'；區間內餘額都相同':''}${sp.n<mgd.length?`；${mgd.length-sp.n} 日缺值，線條斷開`:''}）</span><span class="o-mono" style="font-size:11px;color:var(--t2)">高 ${v5F(hi,0)} · 低 ${v5F(lo,0)}</span></div>${svg}</div>`:''}
      <div style="overflow-x:auto"><table class="r-t"><thead><tr><th>日期</th><th>融資</th><th>增減</th><th>融券</th><th>增減</th></tr></thead><tbody>${rows}</tbody></table></div></div>`);})():'';
  const mg=(fm&&fm.margin&&fm.margin.latest)||{},m0=d.margin||{},dp=d.dispersion||{};
  const mgOff=fm&&fm.margin&&fm.margin.fallback==='official';
  const mgC=v5Card('o-c4','信用交易與股權分散',`${mgOff?(mg.date?'融資券 官方 '+v5E(mg.date.slice(5).replace('-','/')):'融資券 官方最新一期（未附日期）'):v5E((mg.date||'').slice(5).replace('-','/'))}${dp.date?' · 集保 '+v5E(String(dp.date).slice(4,6)+'/'+String(dp.date).slice(6,8))+(dp.stale?'（沿用前次）':''):''}`,`<div style="display:flex;flex-direction:column;gap:14px"><div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px">
    <div class="o-stat">融資餘額<b>${v5F(mg.margin??m0.margin_balance,0)}</b></div><div class="o-stat">融資增減<b class="${v5C(mg.margin_chg)}">${v5S(mg.margin_chg)}</b></div><div class="o-stat">使用率<b>${v5FP(fm&&fm.margin?fm.margin.margin_use_pct:null,1)}</b></div>
    <div class="o-stat">融券餘額<b>${v5F(mg.short??m0.short_balance,0)}</b></div><div class="o-stat">券資比<b>${v5Num(mg.short)!=null&&v5Num(mg.margin)>0?v5FP(mg.short/mg.margin*100,2):'—'}</b></div><div class="o-stat">股東人數<b>${dp.holders?v5F(dp.holders/1e4,1)+' 萬':'—'}</b></div></div>
    ${dp.big_pct!=null&&dp.small_pct!=null?`<div><div style="display:flex;justify-content:space-between;font-size:12px;color:var(--t3);margin-bottom:8px"><span>持股分級</span><span>400 張以上 ${v5FP(dp.big_pct,1)}${dp.k1000_pct!=null?'（其中千張以上 '+v5FP(dp.k1000_pct,1)+'）':''}</span></div><div class="o-bar" style="height:12px"><i style="flex:${dp.big_pct};background:var(--ink)"></i><i style="flex:${Math.max(0,100-dp.big_pct-dp.small_pct)};background:var(--t3)"></i><i style="flex:${dp.small_pct};background:var(--s3)"></i></div><div style="display:flex;justify-content:space-between;margin-top:8px;font-size:11px;color:var(--t3)"><span>≥400 張</span><span>10–400 張</span><span>散戶 ${v5FP(dp.small_pct,1)}</span></div></div>`:''}</div>`);
  const ld=asc(fm&&fm.lending&&fm.lending.days),dt=asc(fm&&fm.daytrade&&fm.daytrade.days),sh=(d.flags||{}).short||{};
  const lmx=Math.max(1,...ld.map(x=>v5Num(x.lots)||0));
  /* 借券成交逐日明細（來源 FinMind 借券成交：當日成交張數與筆數；手機上柱上數字被隱藏時也查得到） */
  const lRow=x=>`<tr><td class="o-mono">${v5Md(x.date)}</td><td>${v5F(x.lots,0)}</td><td>${v5F(x.n,0)}</td></tr>`,lHead='<thead><tr><th>日期</th><th>借券成交（張）</th><th>成交筆數</th></tr></thead>',lRev=ld.slice().reverse();
  const lTbl=ld.length?`<div style="overflow-x:auto"><table class="r-t">${lHead}<tbody>${lRev.slice(0,5).map(lRow).join('')}</tbody></table></div>${lRev.length>5?`<details class="r-more"><summary>顯示其餘 ${lRev.length-5} 日</summary><div style="overflow-x:auto"><table class="r-t">${lHead}<tbody>${lRev.slice(5).map(lRow).join('')}</tbody></table></div></details>`:''}`:'';
  const sblC=v5Card('o-c4','借券與當沖',[ld.length?`借券近 ${ld.length} 個交易日`:'',dt.length?`當沖近 ${dt.length} 個交易日`:''].filter(Boolean).join(' · ')||'沒有資料',`<div style="display:flex;flex-direction:column;gap:14px">${ld.length?`<div data-fit style="display:flex;gap:6px;align-items:flex-end">${ld.map(x=>{const lv=v5Num(x.lots),hp=lv==null||lv<=0?0:Math.max(2,lv/lmx*100);   /* 缺值：柱高 0、標「—」，不畫假柱 */
      return `<div style="flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;gap:3px" title="${v5E(x.date)} ${lv==null?'無資料':v5F(lv,0)+' 張'}"><span class="o-mono v5-fl" data-fg="v" style="white-space:nowrap;color:var(--t2)">${v5F(lv,0)}</span><div style="height:56px;width:100%;display:flex;align-items:flex-end"><i style="display:block;width:100%;height:${hp.toFixed(1)}%;border-radius:2px;background:var(--acc)"></i></div><span class="o-mono v5-fl" data-fg="d" style="color:var(--t3);white-space:nowrap">${v5Md(x.date)}</span></div>`;}).join('')}</div><div style="font-size:11px;color:var(--t3);margin-top:-6px">借券成交量（張，依區間最大值縮放）</div>${lTbl}`:''}
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px"><div class="o-stat">借券賣出餘額<b>${v5F(sh.sbl_short_lots,0)}</b></div><div class="o-stat">${v5E(sh.chg_days||5)} 日變化<b class="${v5C(-(sh.sbl_short_chg_lots||0))}">${v5S(sh.sbl_short_chg_lots)}</b></div><div class="o-stat">當沖比例<b>${dt.length?v5FP(dt[dt.length-1].ratio,1):'—'}</b></div></div>
    ${dt.length>1?`<div style="display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--t2)"><span style="color:var(--t3)">當沖比例逐日</span>${dt.slice(-5).map(x=>`<span class="o-mono">${v5Md(x.date)} ${v5FP(x.ratio,1)}</span>`).join('')}</div>`:''}
    <div style="font-size:12px;line-height:18px;color:var(--t2)">${(d.flags||{}).daytrade_ok===true?'可現股當沖':(d.flags||{}).daytrade_ok===false?'不可現股當沖':'現股當沖資格：—（未取得）'}${(d.flags||{}).daytrade_ok!=null&&d.flags.daytrade_date?`（${v5E(String(d.flags.daytrade_date).slice(5).replace('-','/'))} 資料）`:''}${(d.flags||{}).sbl_avail_lots!=null?`；可借券賣出 ${v5U(d.flags.sbl_avail_lots,0,'張')}${d.flags.sbl_date?`（${v5E(String(d.flags.sbl_date).slice(5).replace('-','/'))} 資料）`:''}`:''}。</div></div>`);
  // 法人目標價與評等：/api/instruments 的 analyst_consensus（#83，Yahoo 分析師共識）；沒有覆蓋時標示無資料
  const A=d.analyst_consensus;let tgtB;
  if(A&&A.target_mean!=null){const cur=A.current??(d.info||{}).close,up=cur?(A.target_mean-cur)/cur*100:null,lo=A.target_low,hi=A.target_high,rg=(hi!=null&&lo!=null&&hi>lo)?hi-lo:null,P=v=>rg?Math.max(0,Math.min(100,(v-lo)/rg*100)).toFixed(1)+'%':'50%';
    tgtB=`<div style="display:flex;flex-direction:column;gap:16px"><div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap"><span class="o-big">${v5F(A.target_mean,1)}</span>${up!=null?`<span class="o-tag ${v5C(up)}">潛在 ${v5SP(up,1)}</span>`:''}</div>
      ${rg?`<div><div style="position:relative;height:8px;border-radius:8px;background:linear-gradient(90deg,var(--s3),var(--acc-soft) 40%,var(--acc))">${cur!=null?`<i style="position:absolute;left:${P(cur)};top:-5px;width:3px;height:18px;margin-left:-1.5px;border-radius:2px;background:var(--ink)"></i>`:''}<i style="position:absolute;left:${P(A.target_mean)};top:-4px;width:16px;height:16px;margin-left:-8px;border-radius:50%;background:var(--s1);box-shadow:0 0 0 2px var(--acc)"></i></div>
      <div style="display:flex;justify-content:space-between;font:400 11px/14px var(--mono);color:var(--t3);margin-top:10px"><span>最低 ${v5F(lo,1)}</span><span>現價 ${v5F(cur,1)} ┃ 平均 ${v5F(A.target_mean,1)}</span><span>最高 ${v5F(hi,1)}</span></div></div>`:''}
      <div class="o-inset" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px"><div class="o-stat">綜合評等<b>${v5E(A.rating_zh||'—')}</b></div><div class="o-stat">評等均值<b>${A.rating_mean!=null?v5F(A.rating_mean,2)+'（1 買–5 賣）':'—'}</b></div></div>
      <div class="o-lbl">來源：${v5E(A.source||'分析師共識')}（台股僅部分個股有覆蓋）。僅供研究參考。</div></div>`;}
  else tgtB=null;
  const tgtC=tgtB?v5Card('o-c4','法人目標價與評等',A&&A.n_analysts?`${A.n_analysts} 位分析師`:'分析師共識',tgtB):'';
  const row3=tgtC?mgC+sblC+tgtC:(mgC+sblC).replace(/o-card o-c4/g,'o-card o-c6');
  const hv=[brkC,brdC,mrgC].filter(Boolean);   /* 半寬卡片兩兩一排；落單的那張改整列寬，不留空格 */
  if(hv.length%2)hv[hv.length-1]=hv[hv.length-1].replace('o-card o-c6','o-card o-c12');
  const row2=hv.join('');
  return flowC+detC+row2+row3;
}
function _v5IsFund(){const c=String(((_v5.d||{}).info||{}).code||'');return c.startsWith('00')||(c.length===6&&c.startsWith('02'));}
function v5TabFin(){
  const fm=_v5.fm;
  if(!fm)return `<section class="o-card o-c12"><div class="o-cb">${v5Empty('財報資料載入中…','正在向 FinMind 取得財報、現金流、資產負債與股利資料。')}</div></section>`;
  if(fm.is_fund){   /* 2026-12-02（第三方審查）：ETF／ETN 不套一般公司財報模板（原本整頁「沒有季報資料」「EPS 資料不足」） */
    const dvK=r=>(r.ex_cash||r.ex_stock||'')||String((parseInt(r.period)||0)+1911);
    const dr=[...((fm.dividend||{}).records||[])].sort((a,b)=>dvK(b).localeCompare(dvK(a))).slice(0,12);
    return v5Card('o-c12','基金類商品的財務資訊','ETF／ETN',`<div class="o-lbl" style="line-height:1.7">ETF、ETN 不是一般公司，沒有月營收、季報、EPS、本益比與資產負債表，這些項目不適用，所以不顯示。了解這檔商品，可以看下方的配息紀錄，以及發行機構公開說明書裡的追蹤指數、成分股與管理費。</div>`)
      +v5Card('o-c12','配息紀錄',dr.length?`近 ${dr.length} 次 · 元${v5Stale(fm.dividend)}`:'',dr.length?`<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>期別</th><th>現金</th><th>股票</th><th>除權息日</th></tr></thead><tbody>${dr.map(r=>`<tr><td>${v5E(rocP(r.period))}</td><td>${v5F(r.cash,2)}</td><td>${v5F(r.stock,2)}</td><td class="o-mono">${v5E(((+r.cash>0?r.ex_cash:r.ex_stock)||r.ex_cash||r.ex_stock||'—').replace(/-/g,'/'))}</td></tr>`).join('')}</tbody></table></div>`:v5Empty((fm.dividend&&fm.dividend.ok)?'這檔目前沒有配息紀錄':'配息資料暫時查不到',(fm.dividend&&fm.dividend.ok)?'部分 ETF（例如槓桿、反向、債券累積型）本來就不配息。':'稍後重新整理會再試。'));
  }
  const C=v5Checks(),inc=fm.income||{},bal=fm.balance||{},cf=fm.cashflow||{},rv=fm.revenue||{},q=(inc.quarters||[]).slice(-8),L=inc.latest||{},B=bal.latest||(bal.quarters||[]).slice(-1)[0]||{};
  const M=C?C.M:{},lv=k=>{const r=M[k]||[];return r.length?r[r.length-1]:{};};
  const _finNoGm=['bd','fh','basi','ins'].includes(((_v5.d||{}).profitability_quality||{}).industry_type);   // 第三方 M3：證券／金控／銀行沒有毛利與營業利益
  const _OY=(inc.fallback==='official'&&inc.ytd)?inc.ytd:null,_OL=_OY||L,
  /* 2026-12-06（Codex H）：各指標標示自己的期別，不拿 EPS 的日期當全部的共同期間 */
  qP=d=>{const x=/^(\d{4})-(\d{2})/.exec(String(d||''));return x?`${x[1]}Q${Math.ceil(+x[2]/3)}`:'';},
  _vl=fm.valuation||{},
  kp=[_OY?['EPS（今年累計，官方）',_OY.eps!=null?v5F(_OY.eps,2)+' 元':'—',null,_OY.date?`${String(_OY.date).slice(0,4)} 年前 ${inc.quarters_in_ytd||'?'} 季`:'']:['EPS（近四季相加）',v5Num(inc.eps_ttm)!=null?v5F(inc.eps_ttm,2)+' 元':'—',null,qP(L.date||inc.date)?'至 '+qP(L.date||inc.date):''],
    ['毛利率',_OL.gm==null?(_finNoGm?'不適用':'—'):v5FP(_OL.gm,1),_OY?null:lv('gross').yoy_pp,_OY?'今年累計':qP(_OL.date)],['營業利益率',_OL.om==null?(_finNoGm?'不適用':'—'):v5FP(_OL.om,1),_OY?null:lv('op').yoy_pp,_OY?'今年累計':qP(_OL.date)],['淨利率',_OL.nm==null?'—':v5FP(_OL.nm,1),_OY?null:lv('net').yoy_pp,_OY?'今年累計':qP(_OL.date)],
    ['單季 ROE',lv('roe').value==null?'—':v5FP(lv('roe').value,2),lv('roe').yoy_pp,lv('roe').period||qP(lv('roe').date)],['負債比',v5FP(B.debt_ratio,1),null,qP(B.date)],['流動比',v5FP(B.current_ratio,0),null,qP(B.date)],
    [`殖利率${_vl.fallback==='official'?'（官方）':''}`,v5Yld(_vl.yield),null,_vl.date?String(_vl.date).slice(0,10):'']];
  const kpiC=v5Card('o-c12','財務指標',`${_OY?'今年累計（官方最新財報）'+v5Stale(inc):'各項標示自己的期別'}${bal.stale?' · 資產負債表'+v5Stale(bal).replace(' · ',''):''}`,`<div class="r-8">${kp.map(([n,v,c,per])=>`<div class="o-inset"><div class="o-stat">${n}${per?`<small style="display:block;font:400 10.5px/14px var(--mono);color:var(--t3)">${v5E(per)}</small>`:''}<b>${v}</b>${v5Num(c)!=null?`<span class="${v5C(c)}" style="font-size:11px">年增 ${v5S(c,1)} pt</span>`:''}</div></div>`).join('')}</div>`,`<span class="o-tag">${(fm.filled_official||[]).length?'資料來源：官方（證交所／櫃買）＋FinMind':'資料來源 FinMind'}</span>`);
  const ms=(rv.months||[]).slice(-12),rmx=Math.max(1,...ms.map(m=>v5Num(m.revenue)||0)),last=ms[ms.length-1]||{};
  const mLab=m=>{const k=+String(m.ym||'').slice(5,7);return k>=1&&k<=12?k+'月':'—';};
  const rY=rmx/1e8,rK=130/rY,rT=v5Ticks(0,rY,3),rF=v5TkF(rT),rPx=v=>148-v*rK;   /* 柱高與刻度同一比例尺：每億 rK px，繪圖區上方留 18px 給柱頂數值 */
  const mLabY=(m,i)=>{const s=String(m.ym||''),k=+s.slice(5,7);return k>=1&&k<=12?((i===0||k===1)?s.slice(2,4)+'/':'')+k+'月':'—';};   /* 第一根與 1 月加年份，跨年看得出來 */
  const revC=v5Card('o-c6','月營收','億元 · 柱上為營收、月份下為年增率',ms.length?`<div style="display:flex;flex-direction:column;gap:16px"><div class="v5-pw"><div class="v5-ga" aria-hidden="true">${v5YAx(rT,rPx,rF)}</div><div class="v5-pl"><div class="v5-gl" style="height:148px" aria-hidden="true">${v5YGr(rT,rPx)}</div><div data-fit style="position:relative;display:flex;gap:6px;height:182px">${ms.map((m,i)=>{const rv0=v5Num(m.revenue),yy=v5Num(m.yoy),h=rv0==null||rv0<=0?0:Math.max(1,rv0/rmx*130);   /* 缺值：柱高 0、標「—」，不畫成 0 */
      return `<div style="flex:1;position:relative;min-width:0" title="${v5E(m.ym)} ${rv0==null?'無資料':v5Yv(rv0)+' 億'}${yy==null?'':' · 年增 '+v5SP(yy,1)}"><i style="position:absolute;left:0;right:0;bottom:34px;height:${h.toFixed(1)}px;border-radius:4px 4px 2px 2px;background:${m===last?'var(--acc)':'var(--chart-muted)'}"></i><span class="o-mono v5-fl v5-ab" data-fg="v" style="bottom:${(34+h+2).toFixed(1)}px;${rv0==null?'color:var(--t3)':m===last?'color:var(--ink);font-weight:600':'color:var(--t2)'}">${v5Yv(rv0)}</span><span class="v5-fl v5-ab" data-fg="m" style="bottom:16px;color:var(--t3)">${mLabY(m,i)}</span><span class="o-mono v5-fl v5-ab ${v5C(yy)}" data-fg="y" style="bottom:0${yy==null?';color:var(--t3)':''}">${yy==null?'—':v5SP(yy,0)}</span></div>`;}).join('')}</div></div></div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">${v5E(mLab(last).replace('—',''))} 營收<b>${v5Num(last.revenue)==null?'—':v5Yv(last.revenue)+' 億'}</b></div><div class="o-stat">月增<b class="${v5C(last.mom)}">${v5SP(last.mom,1)}</b></div><div class="o-stat">年增<b class="${v5C(last.yoy)}">${v5SP(last.yoy,1)}</b></div><div class="o-stat">累計年增<b class="${v5C(rv.ytd_yoy)}">${v5SP(rv.ytd_yoy,1)}</b></div></div>
    <div style="overflow-x:auto"><table class="r-t"><thead><tr><th>月份</th><th>營收（億）</th><th>月增</th><th>年增</th></tr></thead><tbody>${ms.slice().reverse().map(m=>`<tr><td class="o-mono">${v5E(String(m.ym||'').replace('-','/'))}</td><td>${(r=>r==null?'—':v5F(r/1e8,Math.abs(r)<1e8?2:1))(v5Num(m.revenue))}</td><td class="${v5C(m.mom)}">${v5SP(m.mom,1)}</td><td class="${v5C(m.yoy)}">${v5SP(m.yoy,1)}</td></tr>`).join('')}</tbody></table></div></div>`:v5Empty('沒有月營收資料',''));
  /* Codex #285 第 2 輪：虧損不再畫成 0 高度——以零軸分上下，正值在上、負值在下（比例相同） */
  const _qv=q.flatMap(x=>[x.gross,x.op,x.net]).map(v5Num).filter(v=>v!=null),
    pPos=Math.max(0,..._qv),pNeg=Math.max(0,..._qv.map(v=>-v)),pmx=Math.max(1,pPos+pNeg),
    /* 上下兩區（零軸 1px 另計）至少 6px；柱高用兩區都放得下的同一比例尺，不截平（Codex #297 第 2 輪） */
    hNegIn=pNeg>0?(pPos>0?Math.min(143,Math.max(6,Math.round(149*pNeg/pmx))):149):0,hPos=pPos>0?(pNeg>0?149-hNegIn:150):0,hNeg=pNeg>0?hNegIn+1:0,
    pk=Math.min(pPos>0?hPos/pPos:Infinity,pNeg>0?hNegIn/pNeg:Infinity),
    ql=x=>{const m=/^(\d{4})-(\d{2})/.exec(String((x||{}).date||''));return m?v5E(m[1].slice(2)+'Q'+Math.ceil(+m[2]/3)):'—';};   /* 季別標籤一律跳脫 */
  const lq=q[q.length-1]||{},pq=(inc.quarters||[]).find(x=>v5Qk(x.date)===v5PrevQ(lq.date))||{},yUnit=v=>v5Num(v)==null?'—':v5Yv(v)+' 億',QN={gross:'毛利',op:'營業利益',net:'稅後淨利'};
  /* 柱上淨利：|值| < 10 億取 1 位小數（小型股不再顯示成 0、1、−1），負號「−」，缺值「—」 */
  /* 2026-12-06 Codex 設計審查：淨利數字原本懸在整組上方，容易對到最高的毛利柱 → 改成貼在淨利柱頂的高度、外框用淨利色；左側加億元刻度（與柱高同一比例尺） */
  const pT=isFinite(pk)?v5Ticks(-pNeg/1e8,pPos/1e8,4):[],pF=v5TkF(pT),pPx=v=>18+hPos-v*1e8*pk+(v<0?1:0);   /* 負值區在 1px 零軸線下方開始，刻度跟柱底對齊 */
  const profC=v5Card('o-c6','每季獲利',`億元 · 近 ${q.length} 季 · 框內數字為稅後淨利`,q.length?`<div style="display:flex;flex-direction:column;gap:16px"><div class="v5-pw"><div class="v5-ga" aria-hidden="true">${v5YAx(pT,pPx,pF)}</div><div class="v5-pl"><div class="v5-gl" style="height:168px" aria-hidden="true">${v5YGr(pT,pPx)}</div><div data-fit style="position:relative;display:flex;gap:10px;height:186px">${q.map(x=>{const nv=v5Num(x.net),nh=nv==null||nv===0||!isFinite(pk)?0:Math.min(nv>0?hPos:hNegIn,Math.max(2,Math.abs(nv)*pk)),hp=v=>{v=v5Num(v);return v==null||v<=0||!isFinite(pk)?0:Math.min(hPos,Math.max(2,v*pk));},nb=18+(hNeg?hNeg:0)+Math.max(hp(x.gross),hp(x.op),hp(x.net))+2;   /* 淨利數字放在該季最高的正值柱上方，不壓到同季毛利／營業利益柱（Codex 第 7 輪 #11）；外框用淨利色辨識 */
      return `<div style="flex:1;position:relative;min-width:0"><span class="o-mono v5-fl v5-ab v5-nl ${nv!=null&&nv<0?'down':''}" data-fg="n" style="bottom:${nb.toFixed(1)}px;${nv!=null&&nv<0?'':nv==null?'color:var(--t3)':'color:var(--ink)'}">${v5Yv(nv)}</span><div style="position:absolute;left:0;right:0;top:18px;display:flex;gap:2px;height:150px">${[['gross','var(--chart-muted)'],['op','#9a86ec'],['net','var(--acc)']].map(([kk,c])=>{const v=v5Num(x[kk]),h=v==null||v===0||!isFinite(pk)?0:Math.min(v>0?hPos:hNegIn,Math.max(2,Math.abs(v)*pk))/* 非零值至少 2px，小額虧損不會消失 */,t=`${QN[kk]} ${yUnit(v)}`;
      return `<div style="flex:1;display:flex;flex-direction:column" title="${t}"><div style="height:${hPos}px;display:flex;align-items:flex-end"><i style="display:block;width:100%;height:${v>0?h.toFixed(1):0}px;border-radius:3px 3px 1px 1px;background:${c}"></i></div><div style="height:${hNeg}px;box-sizing:border-box;display:flex;align-items:flex-start;${hNeg?'border-top:1px solid var(--line2)':''}"><i style="display:block;width:100%;height:${v<0?h.toFixed(1):0}px;border-radius:1px 1px 3px 3px;background:${c};opacity:.75"></i></div></div>`;}).join('')}</div><span class="v5-fl v5-ab" data-fg="q" style="bottom:0;color:var(--t3)">${ql(x)}</span></div>`;}).join('')}</div></div></div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px"><div class="o-stat">${ql(lq)} 稅後淨利<b class="${v5Num(lq.net)!=null&&v5Num(lq.net)<0?'down':''}">${yUnit(lq.net)}</b></div><div class="o-stat">季增<b class="${v5C(v5Chg(lq.net,pq.net).v)}">${v5Chg(lq.net,pq.net).t}</b></div><div class="o-stat">EPS 年增<b class="${v5C(lq.eps_yoy)}">${v5Yp(lq.eps_yoy,1)}</b></div><div class="o-stat">${ql(lq)} EPS<b>${v5Num(lq.eps)==null?'—':v5F(lq.eps,2)+' 元'}</b></div></div></div>`:v5Empty('沒有季報資料',''),
    '<span style="display:flex;gap:12px"><span class="o-leg"><i style="height:8px;width:8px;background:var(--chart-muted)"></i>毛利</span><span class="o-leg"><i style="height:8px;width:8px;background:#9a86ec"></i>營業利益</span><span class="o-leg"><i style="height:8px;width:8px;background:var(--acc)"></i>稅後淨利</span></span>');
  /* 2026-12-02：缺值不可顯示成 0（null/1e8 在 JS 會變 0，銀行股的「毛利」原本顯示 0 億）；銀行業營收列標「淨收益」。
     2026-12-06：明細表顯示全部季數（與上方長條圖相同，最多 8 季）；億元欄位 |值| < 10 億取 1 位小數、負號「−」；營收名稱跳脫 */
  const pc=(v,dg)=>v5Num(v)==null?'—':v5FP(v,dg),rl=v5E(inc.revenue_label||'營業收入');
  const rowsF=[[rl+'（億）',x=>v5Yv(x.revenue)],['毛利（億）',x=>v5Yv(x.gross)],['營業利益（億）',x=>v5Yv(x.op)],['稅後淨利（億）',x=>v5Yv(x.net)],['EPS（元）',x=>v5F(x.eps,2).replace(/^-/,'−')],['毛利率',x=>pc(x.gm,1)],['營業利益率',x=>pc(x.om,1)],['淨利率',x=>pc(x.nm,1)],[v5E(inc.revenue_label||'營收')+'年增'+(C&&C.fin?'（金融業參考用）':''),x=>v5Yp(x.rev_yoy,1)],['EPS 年增',x=>v5Yp(x.eps_yoy,1)]];
  /* 2026-12-06 Codex 設計審查：手機首屏要看得到最新季 → 欄位由新到舊、項目欄固定不隨橫捲移動；金額／EPS／利潤率／成長率分組加分隔線 */
  const qR=q.slice().reverse(),gBrk={4:1,5:1,8:1};
  const tblC=v5Card('o-c8','季度財務明細',`近 ${q.length} 季 · 由新到舊${q.length>3?' · 可左右滑動':''}`,`<div style="overflow-x:auto"><table class="r-t r-tst"><thead><tr><th>項目</th>${qR.map((x,i)=>`<th${i?'':' class="r-new"'}>${ql(x)}</th>`).join('')}</tr></thead><tbody>${rowsF.map(([n,f],ri)=>`<tr${gBrk[ri]?' class="r-grp"':''}><td>${n}</td>${qR.map((x,i)=>`<td${i?'':' class="r-new"'}>${f(x)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
  /* 2026-12-02 官方自動補位：FinMind 季報抓不到時，改顯示證交所／櫃買官方綜合損益表（今年累計，官方只給最新一期，不冒充單季走勢） */
  let profC2=profC,tblC2=tblC,revC2=revC;
  if(inc.fallback==='official'&&inc.ytd){const Y=inc.ytd,nq=inc.quarters_in_ytd,lab=inc.revenue_label||'營業收入',d8=v=>v==null?'—':v5F(v/1e8,1)+' 億',pc=v=>v==null?'—':v5FP(v,1);
    profC2=v5Card('o-c12','最新財報（官方）',`${v5E(String(Y.date).slice(0,4))} 年前 ${nq||'?'} 季累計 · ${v5E(inc.source||'')}${v5Stale(inc)}`,`<div class="o-inset" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px">
      <div class="o-stat">${v5E(lab)}<b>${d8(Y.revenue)}</b></div><div class="o-stat">營業毛利<b>${d8(Y.gross)}</b></div><div class="o-stat">營業利益<b>${d8(Y.op)}</b></div><div class="o-stat">稅後淨利<b class="${v5C(Y.net)}">${d8(Y.net)}</b></div>
      <div class="o-stat">EPS（累計）<b>${Y.eps==null?'—':v5F(Y.eps,2)+' 元'}</b></div><div class="o-stat">毛利率<b>${pc(Y.gm)}</b></div><div class="o-stat">營業利益率<b>${pc(Y.om)}</b></div><div class="o-stat">淨利率<b>${pc(Y.nm)}</b></div></div>
      <div class="o-lbl" style="margin-top:10px">逐季走勢的資料來源（FinMind）暫時取不到，這裡先顯示官方財報的「今年累計」數字；重新整理會重新載入；暫時無法取得歷史時，仍顯示官方資料。${Y.gross==null&&Y.op==null?'金融業沒有毛利、營業利益，以「—」表示。':''}</div>`);
    tblC2='';}
  if(rv.fallback==='official')revC2=revC.replace('</section>',`<div class="o-lbl" style="padding:0 20px 16px">月營收歷史（FinMind）暫時取不到，這裡先顯示官方最新一個月（${v5E(rv.source||'')}）；重新整理會重新載入，暫時無法取得歷史時仍顯示官方資料。</div></section>`);
  // 財務體質雷達：五面向分數 = 該面向檢核通過比例；效率用 ROA
  let radC;
  if(C){const gs=C.G.map(g=>{const k=g[1].filter(c=>c.ok!=null);return k.length?Math.round(k.filter(c=>c.ok).length/k.length*100):null;});const roa=v5Num(lv('roa').value);const eff=roa!=null?Math.max(0,Math.min(100,Math.round(roa/(C.fin?0.3:4)*100))):null;
    const dims=[['獲利',gs[0]],['成長',gs[1]],['安全',gs[2]],['效率',eff],['現金流',gs[3]]],pt=(i,r)=>{const a=-Math.PI/2+i*2*Math.PI/5;return [110+r*Math.cos(a),100+r*Math.sin(a)];},poly=f=>dims.map((_,i)=>pt(i,f(i)).map(v=>v.toFixed(1)).join(',')).join(' ');
    /* 2026-12-06 規格 FIN-11：缺資料的面向不畫 0、也不畫成閉合面積（只畫各點）；適用面向有任何一項缺資料就不給綜合分（顯示完整度）。
       金融保險業的安全、現金流屬「不適用」，不算缺資料 */
    const _na=i=>!!C.fin&&(i===2||i===4),_dk=dims.filter(x=>x[1]!=null),_app=dims.filter((x,i)=>!_na(i)),_miss=_app.filter(x=>x[1]==null).length,
      tot=!_miss&&_dk.length?Math.round(_dk.reduce((a,x)=>a+x[1],0)/_dk.length):null,miss=dims.length-_dk.length,_full=_dk.length===dims.length;
    radC=v5Card('o-c4','財務體質','五大面向 · 滿分 100',`<div style="display:flex;flex-direction:column;align-items:center;gap:10px"><svg viewBox="-34 0 288 200" style="width:288px;max-width:100%;height:auto;aspect-ratio:288/200;overflow:visible" role="img" aria-label="財務體質雷達圖">${[.25,.5,.75,1].map(s=>`<polygon points="${poly(()=>72*s)}" style="fill:none;stroke:var(--line2)"/>`).join('')}${_full?`<polygon points="${dims.map((x,i)=>x[1]==null?null:pt(i,72*x[1]/100).map(v=>v.toFixed(1)).join(',')).filter(Boolean).join(' ')}" style="fill:rgba(111,85,224,.16);stroke:var(--acc);stroke-width:2"/>`:''}${dims.map((x,i)=>{if(x[1]==null)return '';const [cx,cy]=pt(i,72*x[1]/100);return `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3" style="fill:var(--acc)"/>`;}).join('')}${dims.map((x,i)=>{/* 2026-12-06：左右兩側標籤改靠外對齊（start／end），不再以中心壓在頂點與邊線上 */const c=Math.cos(-Math.PI/2+i*2*Math.PI/5),an=c>.2?'start':c<-.2?'end':'middle',[px,py]=pt(i,an==='middle'?90:82);return `<text x="${px.toFixed(1)}" y="${(py+4).toFixed(1)}" text-anchor="${an}" style="font:500 11px var(--sans);fill:var(--t2)">${x[0]} ${x[1]==null?'—':x[1]}</text>`;}).join('')}</svg><div style="font:600 15px/20px var(--sans)">${tot==null?`綜合 —<small style="display:block;font:400 11px var(--sans);color:var(--t3);text-align:center">資料完整度 ${_app.length-_miss}／${_app.length} 個適用面向，缺資料時不計綜合分</small>`:`綜合 ${tot} 分 · ${tot>=80?'優良':tot>=60?'尚可':'偏弱'}`}${miss&&tot!=null?`<small style="display:block;font:400 11px var(--sans);color:var(--t3);text-align:center">${miss} 個面向不適用（金融保險業），未計入綜合分</small>`:''}</div><div class="o-lbl" style="text-align:center">各面向＝下方體檢通過比例；效率以 ROA 換算（單季 ${C.fin?'0.3':'4'}% 為滿分）；「—」＝不適用或沒有資料，不計入綜合分，有面向是「—」時只畫各點、不畫面積（不當成 0 分）。分數是本站規則的體檢結果，不代表獲利機率${C.fin?'。金融保險業的安全、現金流項目不適用':''}</div></div>`);}
  else radC=v5Card('o-c4','財務體質','五大面向',v5Empty('財報指標不足',''));
  /* 2026-12-06 現金流量：缺值不畫柱（不當 0 高度）；近四季合計須四季都有值且季度連續，否則顯示「—」；
     零軸依正負最大值配置，繪圖區（SVG）與季別標籤列（HTML）分開，負值柱不會壓到日期；卡片季數＝實際有資料的季數；下方逐季明細 */
  const cq=(cf.quarters||[]).filter(x=>['ocf','icf','fcf','capex','fin'].some(k=>v5Num(x[k])!=null)).slice(-8);
  const t4=k=>v5T4(cf.quarters,k==='fcf'?v5Fcf:k==='capex'?(x=>{const c=v5Num(x.capex);return c==null?null:Math.abs(c);}):(x=>x[k]));
  const cfv=cq.flatMap(x=>[x.ocf,x.icf,v5Fcf(x)]).map(v5Num).filter(v=>v!=null),cPos=Math.max(0,...cfv),cNeg=Math.max(0,...cfv.map(v=>-v)),cTot=(cPos+cNeg)||1;
  const cfW=560,cT=8,cB=172,cz=cT+(cB-cT)*(cPos+cNeg?cPos/cTot:0.5),cy=v=>cz-v/cTot*(cB-cT),cSl=cfW/Math.max(1,cq.length),cxm=i=>(i+.5)*cSl,cbw=Math.min(24,cSl*0.36);
  const cfT=v5Ticks(-cNeg/1e8,cPos/1e8,4),_cfL=cq.length?v5Fcf(cq[cq.length-1]):null,_cfQ=(cf.quarters||[]).slice(-1)[0];
  const cRect=(v,x0,col)=>{const n=v5Num(v);if(n==null)return '';const y0=cy(n),h=Math.abs(y0-cz);return `<rect x="${x0.toFixed(1)}" y="${Math.min(y0,cz).toFixed(1)}" width="${cbw.toFixed(1)}" height="${Math.max(n===0?0:1,h).toFixed(1)}" style="fill:${col}"/>`;};
  const cfPath=(()=>{let pen=false;return cq.map((x,i)=>{const n=v5Fcf(x);if(n==null){pen=false;return '';}const s2=(pen?'L':'M')+cxm(i).toFixed(1)+','+cy(n).toFixed(1);pen=true;return s2;}).join(' ');})();
  const cfRow=(n,f)=>`<tr><td>${n}</td>${cq.map(x=>{const v=f(x);return `<td class="${v5C(v)}">${v5Yv(v)}</td>`;}).join('')}</tr>`;
  const cfC=v5Card('o-c6','現金流量',`億元 · 近 ${cq.length} 季`,cq.length?`<div style="display:flex;flex-direction:column;gap:14px">${cfv.length?`<div class="v5-pw"><div class="v5-ga" aria-hidden="true">${v5YAx(cfT,v=>cy(v*1e8),v5TkF(cfT))}</div><div class="v5-pl"><div class="v5-gl" style="height:180px" aria-hidden="true">${v5YGr(cfT.filter(v=>v!==0),v=>cy(v*1e8))}</div>${_cfL!=null?`<span class="o-mono v5-nl" style="position:absolute;white-space:nowrap;top:${Math.max(0,cy(_cfL)-24).toFixed(1)}px;${cq.length>1?'right:0':'left:50%;transform:translateX(-50%)'};font-size:11px;line-height:14px">FCF ${v5Yv(_cfL)}</span>`:''}<svg viewBox="0 0 ${cfW} 180" preserveAspectRatio="none" style="display:block;width:100%;height:180px" role="img" aria-label="近 ${cq.length} 季營業、投資與自由現金流"><path d="M0 ${cz.toFixed(1)}H${cfW}" style="stroke:var(--line2)" class="nv"/>${cq.map((x,i)=>cRect(x.ocf,cxm(i)-cbw-1,'var(--acc)')+cRect(x.icf,cxm(i)+1,'var(--chart-muted)')).join('')}<path d="${cfPath}" style="fill:none;stroke:var(--ink);stroke-width:2" class="nv"/>${cq.map((x,i)=>{const n=v5Fcf(x);return n==null?'':`<path d="M${cxm(i).toFixed(1)} ${cy(n).toFixed(1)}l0.01 0" style="fill:none;stroke:var(--ink);stroke-width:6;stroke-linecap:round" class="nv"/>`;}).join('')}</svg>
    <div data-fit style="position:relative;height:16px;margin-top:4px" aria-hidden="true">${cq.map((x,i)=>`<span class="v5-fl o-mono" data-fg="q" style="position:absolute;top:0;left:${(cxm(i)/cfW*100).toFixed(2)}%;transform:translateX(-50%);color:var(--t3);white-space:nowrap">${ql(x)}</span>`).join('')}</div></div></div>`:'<div class="o-lbl">營業、投資與自由現金流都沒有資料，只列下方逐季明細</div>'}
    <div class="o-inset" style="display:flex;flex-direction:column;gap:10px"><div class="o-lbl">近四季合計${_cfQ?`（截至 ${ql(_cfQ)}，四季連續才加總）`:''}</div><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:10px"><div class="o-stat">營業現金流<b>${v5Yi(t4('ocf'))}</b></div><div class="o-stat">資本支出<b>${v5Yi(t4('capex')!=null?-t4('capex'):null)}</b></div><div class="o-stat">自由現金流<b class="${v5C(t4('fcf'))}">${v5Yi(t4('fcf'))}</b></div><div class="o-stat">投資現金流<b>${v5Yi(t4('icf'))}</b></div><div class="o-stat">籌資現金流<b>${v5Yi(t4('fin'))}</b></div><div class="o-stat">營業 CF／淨利<small style="display:block;font-weight:400;font-size:10px;color:var(--t3)">${lv('ocf_ni').value!=null&&lv('ocf_ni').date?'單季 '+v5E(ql({date:lv('ocf_ni').date})):'單季'}</small><b>${lv('ocf_ni').value!=null?v5F(lv('ocf_ni').value/100,2)+' 倍':'—'}</b></div></div></div>
    <div style="overflow-x:auto"><table class="r-t"><thead><tr><th>億元</th>${cq.map(x=>`<th>${ql(x)}</th>`).join('')}</tr></thead><tbody>${cfRow('營業',x=>x.ocf)}${cfRow('投資',x=>x.icf)}${cfRow('資本支出',x=>{const c=v5Num(x.capex);return c==null?null:-Math.abs(c);})}${cfRow('自由現金流',v5Fcf)}${cfRow('籌資',x=>x.fin)}</tbody></table></div></div>`:v5Empty('沒有現金流資料',''),
    '<span style="display:flex;gap:12px"><span class="o-leg"><i style="height:8px;width:8px;background:var(--acc)"></i>營業</span><span class="o-leg"><i style="height:8px;width:8px;background:var(--chart-muted)"></i>投資</span><span class="o-leg"><i style="background:var(--ink)"></i>自由現金流</span></span>');
  // 杜邦：ROE = 淨利率 × 資產週轉 × 權益乘數（單季）。2026-12-06 Codex：改用後端同一合併口徑（合併淨利、營收、期末總資產、期末權益總額）
  // 算出的 roe_cons／asset_turn／em，三項相乘必等於 ROE；不再用「母公司 ROE ÷ 合併 ROA」反推權益乘數。後端還沒有這些欄位時顯示「—」。
  const _dupOk=['roe_cons','asset_turn','em'].some(k=>(M[k]||[]).some(x=>v5Num(x.value)!=null)),roeAll=_dupOk?(M.roe_cons||[]):(M.roe||[]),nmR=M.net||[],
    _by=(k,p)=>{const r=(M[k]||[]).find(x=>x.period===p);return r?v5Num(r.value):null;},
    /* 表格季度＝ROE、資產週轉、權益乘數三個序列的聯集（某季缺 ROE 不會讓整季消失；各欄獨立顯示「—」；Codex 第 5 輪） */
    _uni=_dupOk?(()=>{const m={};['roe_cons','asset_turn','em'].forEach(k=>(M[k]||[]).forEach(x=>{const q=v5QEnd(x.date);if(q&&x.period)m[q]={period:x.period,date:x.date};}));
      return Object.keys(m).sort().map(q=>({period:m[q].period,date:m[q].date,value:_by('roe_cons',m[q].period)}));})():roeAll,roeR=_uni.slice(-4),
    at=p=>_dupOk?_by('asset_turn',p):null,em=p=>_dupOk?_by('em',p):null,nmP=p=>(nmR.find(x=>x.period===p)||{}).value;
  const lr=roeR[roeR.length-1]||{},pr=roeAll.find(x=>v5Qk(x.date)===v5PrevQ(lr.date))||{};   /* 上一季用季別鍵找，缺就「—」 */
  const dupC=v5Card('o-c6','杜邦分析',_dupOk?'ROE 拆解 · 單季 · 合併淨利÷權益總額':'ROE 拆解 · 單季',lr.period?`<div style="display:flex;flex-direction:column;gap:16px"><div class="r-dup"><div class="d k"><small>ROE</small><b>${v5FP(lr.value,2)}</b><small>${v5Num(pr.value)!=null&&v5Num(lr.value)!=null?'較上季 '+v5S(lr.value-pr.value,2)+' pt':'較上季 —'}</small></div><span>=</span><div class="d"><small>淨利率</small><b>${v5FP(nmP(lr.period),1)}</b></div><span>×</span><div class="d"><small>資產週轉</small><b>${v5F(at(lr.period),3)}</b></div><span>×</span><div class="d"><small>權益乘數</small><b>${v5F(em(lr.period),2)}</b></div></div>${[lr.value,nmP(lr.period),at(lr.period),em(lr.period)].some(v=>v5Num(v)==null)?`<div class="o-lbl">${v5E(lr.period)} 有項目缺值（「—」），這一季的拆解不完整，等式不成立。</div>`:''}
    <table class="r-t"><thead><tr><th>季度</th><th>ROE</th><th>淨利率</th><th>資產週轉</th><th>權益乘數</th></tr></thead><tbody>${roeR.slice().reverse().map(r=>`<tr><td class="o-mono">${v5E(r.period)}</td><td style="font-weight:500">${v5FP(r.value,2)}</td><td>${v5FP(nmP(r.period),1)}</td><td>${v5F(at(r.period),3)}</td><td>${v5F(em(r.period),2)}</td></tr>`).join('')}</tbody></table></div>`:v5Empty('ROE 資料不足',''));
  const assets=B.assets,eq=B.equity,li=B.liabilities;
  const debtC=v5Card('o-c6','償債與資本結構',v5E(B.date||'')+v5Stale(bal),B.assets?`<div style="display:flex;flex-direction:column;gap:16px"><div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">負債比<b>${v5FP(B.debt_ratio,1)}</b></div><div class="o-stat">流動比<b>${v5FP(B.current_ratio,0)}</b></div><div class="o-stat">速動比<b>${v5FP(B.quick_ratio,0)}</b></div><div class="o-stat">現金占資產<b>${v5FP(v5Pct(B.cash,assets),1)}</b></div></div>
    <div><div class="o-lbl" style="margin-bottom:8px">負債與權益</div><div class="o-bar" style="height:14px">${v5Num(li)!=null&&v5Num(eq)!=null&&li>=0&&eq>=0?`<i style="flex:${li};background:var(--chart-down)"></i><i style="flex:${eq};background:var(--ink)"></i>`:'<i style="flex:1;background:var(--s2)" title="缺負債或權益資料，無法畫出比例"></i>'}</div><div style="display:flex;gap:14px;margin-top:8px;font-size:11px;color:var(--t3)"><span>負債 ${v5FP(v5Pct(li,assets),0)} · ${v5Yi(li)}</span><span>股東權益 ${v5FP(v5Pct(eq,assets),0)} · ${v5Yi(eq)}</span></div></div>
    <div><div class="o-lbl" style="margin-bottom:8px">資產組成</div><div class="o-bar" style="height:14px">${v5Pct(B.cash,assets)==null?'<i style="flex:1;background:var(--s2)" title="缺現金資料，無法畫出組成"></i>':`<i style="flex:${B.cash};background:var(--acc)"></i><i style="flex:${assets-B.cash};background:var(--s3)"></i>`}</div><div style="display:flex;gap:14px;margin-top:8px;font-size:11px;color:var(--t3)"><span>現金 ${v5FP(v5Pct(B.cash,assets),0)}</span><span>其他資產 ${v5FP(v5Pct(B.cash,assets)==null?null:100-v5Pct(B.cash,assets),0)}</span><span>總資產 ${v5Yi(assets)}</span></div></div></div>`:v5Empty('沒有資產負債資料',''));
  // 經營效率天數：/api/instruments 的 efficiency_days（#83，FinMind 官方財報，近四季）；科目不齊時標示無資料
  const E=(_v5.d||{}).efficiency_days;
  const effC=!(E&&E.ccc!=null)?'':v5Card('o-c6','經營效率',E&&E.ccc!=null?`天數 · ${v5E(E.period||'近四季')}`:'存貨、應收、現金轉換天數',E&&E.ccc!=null?`<div style="display:flex;flex-direction:column;gap:14px">
    <div style="display:flex;flex-direction:column;gap:10px">${[['存貨週轉',E.dio,'var(--acc)'],['應收週轉',E.dso,'var(--amber)'],['應付週轉',E.dpo,'var(--t3)']].map(([n,v,c])=>{const mx=Math.max(1,...[E.dio,E.dso,E.dpo].map(x=>v5Num(x)).filter(x=>x!=null&&x>0)),vv=v5Num(v);return `<div class="r-sc" style="grid-template-columns:72px 1fr 64px"><span style="color:var(--t2)">${n}</span><div class="o-bar" style="height:8px;background:var(--s3)">${vv!=null&&vv>=0?`<i style="flex:${vv};background:${c}"></i><i style="flex:${Math.max(0,mx-vv)}"></i>`:'<i style="flex:1" title="缺資料，不畫長條"></i>'}</div><span class="o-mono" style="text-align:right">${vv==null?'—':v5F(vv,1)+' 天'}</span></div>`;}).join('')}</div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">存貨週轉<b>${v5Num(E.dio)==null?'—':v5F(E.dio,1)+' 天'}</b></div><div class="o-stat">應收週轉<b>${v5Num(E.dso)==null?'—':v5F(E.dso,1)+' 天'}</b></div><div class="o-stat">應付週轉<b>${v5Num(E.dpo)==null?'—':v5F(E.dpo,1)+' 天'}</b></div><div class="o-stat">現金轉換週期<b>${v5Num(E.ccc)==null?'—':v5F(E.ccc,1)+' 天'}</b></div></div>
    <div class="o-lbl">${v5E(E.source||'FinMind 財報')}${E.as_of?'；資料截至 '+v5E(E.as_of):''}。現金轉換週期＝存貨＋應收－應付，越短周轉越快。</div></div>`:v5Empty('暫無周轉天數','財報缺少存貨、應收或應付科目，或資料暫時取不到。'));
  const ckC=C?v5Card('o-c12','財報體質體檢',`FinMind 財報資料 · 通過 ${C.pass} / ${C.n} 項`,`<div class="r-4">${C.G.map(([n,items])=>`<div style="display:flex;flex-direction:column;gap:8px"><div style="display:flex;justify-content:space-between;align-items:center"><span style="font:600 13px/18px var(--sans)">${n}</span><span class="o-mono" style="font-size:11px;color:var(--t3)">${items.filter(c=>c.ok).length}/${items.filter(c=>c.ok!=null).length}</span></div>${items.map(c=>`<div class="r-ck"><span class="m ${c.ok===true?'ok':c.ok===false?'no':''}">${c.ok===true?'✓':c.ok===false?'✕':'—'}</span><span><b>${c.n}</b><span style="color:var(--t3)">${c.rule}${c.per?` · ${v5E(c.per)}`:''}</span></span><em>${c.val}</em></div>`).join('')}</div>`).join('')}</div>`,`<span class="o-tag">資料來源 FinMind · 各項標示期別</span>`):'';
  // 本益比河流圖：近四季 EPS × 倍數（近一年本益比最低到最高分 5 條）
  /* 2026-12-06 本益比河流圖重做：
     ・輸入驗證：月收盤缺值／非正數不畫（價格線斷開）；近四季 EPS ≤ 0 或缺值的月份不沿用舊 EPS，倍數帶在那一段斷開；
       EPS 超過 6 個月沒有更新（中間缺季）也斷開。月份依日曆連續排列，缺月不壓縮時間軸。
     ・倍數：近一年本益比最低～最高分 4 等分，間距小於 1 倍時取 1 位小數，四捨五入後去重複；最低＝最高時只畫一條。
     ・版面：線圖（SVG，無文字）、右側倍數標籤欄（固定 46px 寬、1:1 不縮放）、下方年份列（HTML）分開，任何寬度、轉向都不會
       切字或侵入繪圖區；倍數標籤彼此間隔 12px，被推離自己的線超過 6px 時畫引線。 */
  let rivC='',rivNo='';
  const etAll=(Array.isArray(M.eps_ttm)?M.eps_ttm:[]).filter(r=>r&&typeof r==='object'&&/^\d{4}-\d{2}/.test(String(r.date||''))).slice().sort((a,b)=>a.date<b.date?-1:a.date>b.date?1:0);
  const etPos=etAll.filter(r=>(v5Num(r.value)||0)>0);
  /* 公告日前視防護（Codex A）：月底 t 只用「t 之前已過法定公告期限」的近四季 EPS——
     Q1 5/15、Q2 8/14、Q3 11/14、Q4（年報）次年 3/31，期限當天以後的月底才採用；期限前沿用上一季可得的 TTM。
     該季的 TTM 不存在、≤ 0 或缺值 → 那個月倍數帶斷開（不沿用舊的正 EPS） */
  const qAvail=k=>{const x=/^(\d{4})-(\d{2})$/.exec(k);if(!x)return null;const y=+x[1],m=+x[2];return m===3?`${y}-05-15`:m===6?`${y}-08-14`:m===9?`${y}-11-14`:m===12?`${y+1}-03-31`:null;};
  const etBy={};etAll.forEach(r=>{etBy[v5Qk(r.date)]=r;});
  const firstK=etPos.map(r=>v5Qk(r.date)).find(k=>qAvail(k)),from=firstK?qAvail(firstK).slice(0,7):'9999-99';
  const ymN=ym=>(+ym.slice(0,4))*12+(+ym.slice(5,7))-1,ymS=n=>`${Math.floor(n/12)}-${String(n%12+1).padStart(2,'0')}`;
  /* 一份日線算出實際要畫的月份點：每月「最後一個交易日」的收盤（那天缺值就留空，不拿月內較早的價格代替；Codex 第 5 輪），
     與該月底可用的近四季 EPS。長期日線與一年日線都用這同一個函式算，再挑能畫的那份（Codex 第 9～13 輪） */
  const _rv=x=>{if(!(x&&Array.isArray(x.dates)&&Array.isArray(x.closes)))return null;
    const ld={},mo={};let lastYm=null,firstYm=null;
    x.dates.forEach((dd,i)=>{const ds=String(dd||'').slice(0,10),ym=ds.slice(0,7);if(!/^\d{4}-\d{2}-\d{2}$/.test(ds)||ym<from)return;if(!lastYm||ym>lastYm)lastYm=ym;if(!firstYm||ym<firstYm)firstYm=ym;
      if(!ld[ym]||ds>ld[ym]){ld[ym]=ds;const c=v5Num(x.closes[i]);mo[ym]=c!=null&&c>0?c:null;}});
    const usableQ=ym=>{if(!ld[ym])return null;const me=ld[ym];   /* 整個月沒有日線：無法確定基準日，該月倍數帶留空；以該月實際最後交易日判斷，公告期限當天不採用（可能盤後才公告） */
      let n=ymN(ym);n-=n%3===2?0:(n%3+1);   // 不晚於本月的最近季末月
      for(let j=0;j<6;j++,n-=3){const k=ymS(n),a=qAvail(k);if(a&&a<me)return k;}return null;};
    const epsAt=ym=>{const k=usableQ(ym),r=k?etBy[k]:null,v=r?v5Num(r.value):null;return v!=null&&v>0?v:null;};
    const ks=[];if(lastYm)for(let n=ymN(firstYm);n<=ymN(lastYm);n++)ks.push(ymS(n));   // 從「第一筆正 EPS 的公告月份」與「這份日線第一個有資料的月份」兩者較晚的那個月起（更早沒有 EPS 可畫，也不在左側留整段空白）；中間缺月仍保留位置
    const pts=ks.map(k2=>({k:k2,p:mo[k2]==null?null:mo[k2],e:epsAt(k2)}));
    return {ld,pts,nE:pts.filter(q=>q.e!=null).length,nP:pts.filter(q=>q.p!=null).length};};
  const _ok=r=>!!r&&r.pts.length>3&&r.nE>3&&r.nP>1;   // 能畫的條件：EPS 月份至少 4 個、收盤月份至少 2 個
  const rL=etPos.length>=4?_rv(_v5.d.ohlcv_long):null,rS=etPos.length>=4?_rv(_v5.d.ohlcv):null;
  /* 兩份都能畫：取收盤月份較多的（同數取長期日線）；只有一份能畫就用那份；都不能畫時用 EPS 月份較多的那份來說明原因 */
  const R=_ok(rL)&&_ok(rS)?(rS.nP>rL.nP?rS:rL):_ok(rL)?rL:_ok(rS)?rS:([rL,rS].filter(r=>r&&r.pts.length).sort((a,b)=>b.nE-a.nE||b.nP-a.nP)[0]||null);
  /* 2026-12-06 Codex 設計審查：空態要講清楚是哪一個條件不足（歷史 TTM EPS、日線、本益比區間、可畫的月份），不統稱「EPS 資料不足」 */
  if(etPos.length<4)rivNo='eps:'+etPos.length+':'+etAll.length;
  else if(!R)rivNo='price';
  if(etPos.length>=4&&R){   /* 與上方 'price' 判斷同一個條件，不被後面的分支改寫原因（Codex 第 7 輪 #13） */
    const pv=(fm.valuation||{}).per||{},pMin=v5Num(pv.min),pMax=v5Num(pv.max),hasPv=pMin!=null&&pMax!=null&&pMin>0&&pMax>=pMin;
    let mults,mDg=0;
    if(hasPv){if(pMax-pMin<1e-9){mDg=pMin<10?(pMin<1?2:1):0;mults=[+pMin.toFixed(mDg)];}
      else{const st=(pMax-pMin)/4;mDg=st<1||pMin<1?1:0;const f=10**mDg;let lo=Math.floor(pMin*f)/f;if(lo<=0)lo=Math.max(1/f,+pMin.toFixed(mDg)||1/f);   // 最低倍數不取整成 0x
        const hi=Math.ceil(pMax*f)/f;mults=[...new Set([0,1,2,3,4].map(i=>+(lo+(hi-lo)*i/4).toFixed(mDg)))];}
      mults=mults.filter(m=>Number.isFinite(m)&&m>0);}   // 每個倍數都須為有限正數（0 倍線不畫）
    else mults=null;   /* 近一年本益比區間缺值：不畫倍數帶（不用預設 10～30 倍代替；Codex 第 5 輪） */
    const {ld,pts,nE,nP}=R;
    if(!mults||!mults.length)rivNo='pe';
    else if(!_ok(R))rivNo='pts:'+pts.length+':'+nE+':'+nP;
    if(mults&&mults.length&&_ok(R)){
      const mLo=mults[0],mHi=mults[mults.length-1],vv=[];pts.forEach(x=>{if(x.p!=null)vv.push(x.p);if(x.e!=null)vv.push(x.e*mLo,x.e*mHi);});
      const ymax=Math.max(...vv)*1.04,ymin=Math.max(0,Math.min(...vv)*0.94),VW=1000,PH=260,ry=v=>8+(1-(v-ymin)/((ymax-ymin)||1))*(PH-16),rx=i=>pts.length>1?i*VW/(pts.length-1):VW/2;
      const runs=[];let cur=null;pts.forEach((x,i)=>{if(x.e==null){cur=null;return;}if(!cur)runs.push(cur=[]);cur.push(i);});   // EPS 有效的連續區段
      const P=(i,v)=>rx(i).toFixed(1)+','+ry(v).toFixed(1);
      const ln=m=>runs.map(r=>r.map((i,j)=>(j?'L':'M')+P(i,pts[i].e*m)).join(' ')+(r.length===1?' l0.01,0':'')).join(' ');
      const band=(a,b2)=>runs.filter(r=>r.length>1).map(r=>r.map((i,j)=>(j?'L':'M')+P(i,pts[i].e*b2)).join(' ')+' '+r.slice().reverse().map(i=>'L'+P(i,pts[i].e*a)).join(' ')+' Z').join(' ');
      const pPath=pts.map((x,i)=>{if(x.p==null)return '';const pv2=i>0&&pts[i-1].p!=null,nx=i<pts.length-1&&pts[i+1].p!=null;return (pv2?'L':'M')+P(i,x.p)+(!pv2&&!nx?' l0.01,0':'');}).join(' ');   // 前後月都沒有收盤的單獨一點畫成圓點（線帽為圓），不會整個看不到（Codex 第 14 輪）
      const rc=['var(--rv1)','var(--rv2)','var(--rv3)','var(--rv4)'];   /* 2026-12-02（第三方審查）：深色模式下淺色帶＋白線看不見 → 改主題 token */
      const L=pts[pts.length-1],mFmt=m=>v5F(m,mDg)+'x';
      /* 倍數標籤：放在右側標籤欄，位置＝最新一個月該倍數價位；彼此至少 12px，出界就整串推回；離開自己的線超過 6px 畫引線 */
      let labs='';
      if(L.e!=null){const tg=mults.map(m=>({m,y0:ry(L.e*m)})).sort((a,b)=>a.y0-b.y0);tg.forEach(t=>{t.y=t.y0;});
        for(let k=1;k<tg.length;k++)if(tg[k].y<tg[k-1].y+12)tg[k].y=tg[k-1].y+12;
        for(let k=tg.length-1,mx=PH-5;k>=0;k--){if(tg[k].y>mx)tg[k].y=mx;mx=tg[k].y-12;}
        for(let k=0,mn=7;k<tg.length;k++){if(tg[k].y<mn)tg[k].y=mn;mn=tg[k].y+12;}
        labs=tg.map(t=>{const far=Math.abs(t.y-t.y0)>6;return (far?`<path d="M0 ${t.y0.toFixed(1)}L6 ${t.y.toFixed(1)}" style="stroke:var(--t3);fill:none"/>`:'')+`<text x="${far?8:4}" y="${(t.y+3.5).toFixed(1)}" style="font:500 10px var(--mono);fill:var(--t2)">${v5E(mFmt(t.m))}</text>`;}).join('');}
      const yrs=pts.map((x,i)=>({i,y:x.k.slice(0,4)})).filter((x,i,a)=>!i||x.y!==a[i-1].y);
      const yRow=`<div data-fit style="position:relative;height:16px;margin-top:4px" aria-hidden="true">${yrs.map((x,j)=>`<span class="v5-fl o-mono" data-fg="y" style="position:absolute;top:0;left:${(rx(x.i)/VW*100).toFixed(2)}%;${j?'transform:translateX(-50%);':''}color:var(--t3);white-space:nowrap">${v5E(x.y)}</span>`).join('')}</div>`;
      const lastP=[...pts].reverse().find(x=>x.p!=null),peNow=L.e!=null&&L.p!=null?L.p/L.e:null;
      const info=`<div style="display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;line-height:18px;color:var(--t2)"><span>${v5E((ld[L.k]||L.k).replace(/-/g,'/'))} 收盤（${/* 2026-12-06：當月還沒結束時只是目前最新一個交易日 */typeof x7Today==='function'&&String(L.k).slice(0,7)===x7Today().slice(0,7)?'本月至今最新交易日':'該月最後一筆交易日'}）<b class="o-mono">${L.p==null?'—':v5F(L.p,L.p>=1000?0:2)}</b></span><span>近四季 EPS <b class="o-mono">${L.e==null?'—':v5F(L.e,2)+' 元'}</b></span><span>以此換算本益比 <b class="o-mono">${peNow==null?'—':v5F(peNow,1)+' 倍'}</b></span>${L.e!=null?`<span style="flex-basis:100%;color:var(--t3)">各倍數對應價位：${mults.slice().reverse().map(m=>`${v5E(mFmt(m))} ${v5F(L.e*m,L.e*m>=1000?0:1)}`).join('、')}</span>`:'<span style="flex-basis:100%;color:var(--t3)">最新近四季 EPS ≤ 0 或缺值，沒有對應的倍數價位。</span>'}</div>`;
      const note=`<div class="o-lbl">每月的近四季 EPS 只採用當月底前已過法定公告期限的財報（Q1 5/15、Q2 8/14、Q3 11/14、年報次年 3/31），EPS ≤ 0 或缺季的月份倍數帶斷開。倍數區間以近一年本益比為準回畫歷史，屬參考。月收盤取每月最後一個交易日的還原價（含除權息調整，較早月份會略低於當時實際股價）${!lastP||lastP!==L?'；最新月份沒有收盤價':''}。</div>`;
      rivC=v5Card('o-c8','本益比河流圖',`近 ${pts.length} 個月 · 近四季 EPS × 倍數`,`<div style="display:flex;flex-direction:column;gap:10px"><div style="display:flex;align-items:flex-start"><div style="flex:1;min-width:0"><svg viewBox="0 0 ${VW} ${PH}" preserveAspectRatio="none" style="display:block;width:100%;height:${PH}px" role="img" aria-label="本益比河流圖：近四季 EPS 乘以 ${v5E(mults.join('、'))} 倍與月收盤">${mults.length>1?mults.slice(0,-1).map((m,i)=>`<path d="${band(m,mults[i+1])}" style="fill:${rc[Math.min(3,Math.round(i*3/Math.max(1,mults.length-2)))]}"/>`).join(''):''}${mults.map(m=>`<path d="${ln(m)}" style="fill:none;stroke:var(--line2)" class="nv"/>`).join('')}<path d="${pPath}" style="fill:none;stroke:var(--ink);stroke-width:2;stroke-linecap:round" class="nv"/></svg>${yRow}</div><svg width="46" height="${PH}" viewBox="0 0 46 ${PH}" style="flex:none;display:block;overflow:visible" aria-hidden="true">${labs}</svg></div>${info}${note}</div>`,`<span style="display:flex;gap:12px;flex-wrap:wrap"><span class="o-leg"><i style="background:var(--ink)"></i>月收盤</span><span class="o-leg">帶狀 ${v5E(mults.map(mFmt).join(' / '))}${hasPv?'（依近一年本益比區間）':'（沒有近一年本益比區間，改用固定倍數作參考，與個股歷史分布無關）'}</span></span>`);}}
  if(!rivC){const rn=String(rivNo).split(':');rivC=v5Card('o-c8','本益比河流圖','近四季 EPS × 倍數',rn[0]==='pe'?v5Empty('本益比區間資料不足','缺近一年本益比的高低點，無法決定倍數帶；不以預設倍數代替。')
    :rn[0]==='price'?v5Empty('日線資料不足','從第一筆可用 EPS 的公告月份起，長期日線與一年日線都沒有交易日資料，無法畫出倍數帶。')
    :rn[0]==='pts'?v5Empty('可畫的月份不足',`可用 ${v5E(rn[1])} 個月，其中有已公告近四季 EPS 的月份 ${v5E(rn[2])} 個、有月底收盤的月份 ${v5E(rn[3])} 個（需 EPS 月份至少 4 個、收盤月份至少 2 個；已比較長期日線與一年日線，取較完整的一份）。EPS 只採用當月底前已過法定公告期限的財報。`)
    :v5Empty('歷史近四季 EPS 不足',`歷史「近四季合計 EPS」共 ${v5E(rn[2]||0)} 筆、其中為正的 ${v5E(rn[1]||0)} 筆；需至少 4 筆為正才能畫（這是逐季滾動的歷史值，和指標卡上最新一期的近四季 EPS 不同）。`));}
  // 由近到遠：依除息／除權日（沒有日期時依期別民國年）排序後取最近 8 次
  const dvK=r=>(r.ex_cash||r.ex_stock||'')||String((parseInt(r.period)||0)+1911);
  const dr=[...((fm.dividend||{}).records||[])].sort((a,b)=>dvK(b).localeCompare(dvK(a))||((parseInt(b.period)||0)-(parseInt(a.period)||0))).slice(0,8);
  const divC=v5Card('o-c4','股利政策',`近 ${dr.length} 次 · 元${v5Stale(fm.dividend)}`,dr.length?`<table class="r-t"><thead><tr><th>期別</th><th>現金</th><th>股票</th><th>除權息日</th></tr></thead><tbody>${dr.map(r=>`<tr><td>${v5E(rocP(r.period))}</td><td>${v5F(r.cash,2)}</td><td>${v5F(r.stock,2)}</td><td class="o-mono">${v5E(((+r.cash>0?r.ex_cash:r.ex_stock)||r.ex_cash||r.ex_stock||'—').replace(/-/g,'/'))}</td></tr>`).join('')}</tbody></table>`:v5Empty('沒有股利紀錄',''));
  return kpiC+revC2+profC2+tblC2+radC+cfC+dupC+(effC?debtC:debtC.replace('o-card o-c6','o-card o-c12'))+effC+ckC+rivC+divC+`<div class="o-c12" id="v5-ai-host"></div>`;
}
function v5TabCo(){
  const d=_v5.d,cp=d.company_profile||{},info=d.info||{},fp=d.fundamental_profile||{};
  const dt=s=>s&&/^\d{8}$/.test(String(s))?`${String(s).slice(0,4)}/${String(s).slice(4,6)}/${String(s).slice(6)}`:v5E(s||'—');
  const tags=[info.sector,info.size_cat,(d.ticker||'').includes('.TWO')?'上櫃':'上市',...(fp.tags||[])].filter(Boolean);
  const bh=d.board_holding||{},mcap=(bh.issued>0&&info.close>0)?bh.issued*info.close:null;   /* 2026-12-03 市值＝已發行普通股數（公司基本資料）× 頁首股價 */
  const coC=v5Card('o-c8','公司概況',v5E(cp.name||info.name||''),`<div class="r-co"><div style="display:flex;flex-direction:column;gap:12px">${cp.business?`<p style="margin:0;font:400 14px/24px var(--sans);color:var(--t2)">${v5E(typeof cp.business==='string'?cp.business:'')}</p>`:''}<div style="display:flex;flex-wrap:wrap;gap:6px">${tags.map(t=>`<span class="o-tag">${v5E(t)}</span>`).join('')}</div></div>
    <div><div class="r-kv"><span>董事長</span><b>${v5E(cp.chairman||'—')}</b></div><div class="r-kv"><span>${/^總裁\s*[:：]/.test(String(cp.ceo||''))?'總裁':'總經理'}</span><b>${v5E(String(cp.ceo||'—').replace(/^(總裁|總經理)\s*[:：]\s*/,''))}</b></div><div class="r-kv"><span>發言人</span><b>${v5E(cp.spokesman||'—')}</b></div><div class="r-kv"><span>成立日期</span><b>${dt(cp.established)}</b></div><div class="r-kv"><span>上市櫃日期</span><b>${dt(cp.listed)}</b></div><div class="r-kv"><span>實收資本額</span><b>${v5Yi(cp.capital)}</b></div><div class="r-kv"><span>市值（估算）</span><b title="已發行普通股數 × 目前股價">${mcap!=null?v5Yi(mcap):'—'}</b></div></div></div>`,cp.website?`<a class="o-lk" href="${v5E(safeU(cp.website))}" target="_blank" rel="noopener noreferrer">公司官網 →</a>`:'');
  // 2026-10-28：營收結構、產業鏈、競爭者沒有結構化來源，改用同業定位（同產業本益比、殖利率排名與中位數）
  const pz=d.peers||{},rkTxt=a=>Array.isArray(a)&&a.length===2&&v5Num(a[0])!=null&&v5Num(a[1])!=null?`第 ${v5F(a[0],0)} / ${v5F(a[1],0)} 名`:'—';
  const posC=v5Card('o-c4','同業定位',`台股${v5E(pz.sector||'')} · ${v5E(pz.n||'—')} 檔`,`<div style="display:flex;flex-direction:column;gap:2px"><div class="r-kv"><span>本益比</span><b>${v5U(pz.self_pe,1,'倍')} <span style="color:var(--t3);font-weight:400">／中位 ${v5F(pz.median_pe,1)}</span></b></div><div class="r-kv"><span>本益比排名（低→高）</span><b>${rkTxt(pz.rank_by_pe)}</b></div><div class="r-kv"><span>殖利率</span><b>${v5Yld(pz.self_yield)} <span style="color:var(--t3);font-weight:400">／中位 ${v5FP(pz.median_yield,2)}</span></b></div><div class="r-kv"><span>殖利率排名（高→低）</span><b>${rkTxt(pz.rank_by_yield)}</b></div><div class="r-kv"><span>產業今日平均漲跌</span><b class="${v5C(pz.avg_change_pct)}">${v5SP(pz.avg_change_pct,2)}</b></div></div>`);
  const pr=(d.peers||{}).rows||[];
  const peC=v5Card('o-c12','同業比較',`台股${v5E((d.peers||{}).sector||'')} · ${pz.n_ranked?'成交值前 '+v5E(pz.n_ranked)+' 檔':'同業 '+pr.length+' 檔（成交量未知，無法依成交值排序）'}${pz.quote_date?' · '+v5E(x6Md(pz.quote_date))+(pz.phase==='intraday'?' 盤中':''):''}${pz.excluded?` · ${v5E(pz.excluded)} 檔行情時間不同、未列入排序與平均`:''}`,pr.length?`<div class="x-sc"><table class="r-t"><thead><tr><th>股票</th><th>${pz.phase==='intraday'?'現價':pz.phase==='close'?'收盤':'價格'}</th><th>漲跌幅</th><th>本益比</th><th>淨值比</th><th>殖利率</th><th>成交值</th></tr></thead><tbody>${pr.map((p,i)=>`<tr onclick="goToInstrument('${jsA(v5E(p.code))}')" style="cursor:pointer${p.self?';background:var(--acc-soft)':''}"><td><span style="display:inline-flex;align-items:center;gap:8px">${v4oAv(p.name,i)}<span style="font-weight:500">${v5E(p.name)}<small style="display:block;font:400 11px var(--mono);color:var(--t3)">${v5E(p.code)}${p.other_time?' · 行情時間不同':''}${p.backup?' · '+v5E(p.backup_src||'Yahoo')+' 備援價':''}</small></span></span></td><td>${v5F(p.close)}</td><td class="${v5C(p.change_pct)}">${v5SP(p.change_pct,2)}</td><td>${v5F(p.pe,1)}</td><td>${v5F(p.pb,2)}</td><td>${v5Yld(p.yield_pct)}</td><td>${v5U(p.value_yi,1,'億')}</td></tr>`).join('')}</tbody></table></div>`:v5Empty('沒有同業資料',''));
  /* 2026-12-03 董監事與經理人名單：證交所／櫃買中心內部人持股申報（每月），依持股多到少；兼任多職合併成一列 */
  const pp=Array.isArray(bh.people)?bh.people:[];
  const ppRow=x=>`<tr><td>${v5E(x.name)}</td><td style="color:var(--t2)">${v5E(x.title)}</td><td class="o-mono">${x.shares!=null?v5F(x.shares/1000,0):'—'}</td><td class="o-mono">${x.pct!=null?(x.pct<0.01&&x.pct>0?'&lt;0.01%':v5FP(x.pct,2)):'—'}</td><td class="o-mono${x.pledge_pct>0?' warn':''}">${x.pledge_pct!=null?v5FP(x.pledge_pct,1):'—'}</td></tr>`;
  const ppHead='<thead><tr><th>姓名</th><th>職稱</th><th>持股（張）</th><th>占已發行</th><th>設質比率</th></tr></thead>';
  const insC=pp.length?v5Card('o-c12','董監事與經理人持股',`內部人申報${bh.period?' · '+v5E(bh.period.replace('-','/')):''} · ${pp.length} 位`,`<div class="x-sc"><table class="r-t r-ins">${ppHead}<tbody>${pp.slice(0,12).map(ppRow).join('')}</tbody></table></div>${pp.length>12?`<details class="r-more"><summary>顯示其餘 ${pp.length-12} 位</summary><div class="x-sc"><table class="r-t r-ins">${ppHead}<tbody>${pp.slice(12).map(ppRow).join('')}</tbody></table></div></details>`:''}<div class="o-lbl" style="margin-top:8px">來源：證交所／櫃買中心內部人持股異動申報（目前持股、設質股數）。法人董事列的是法人本身持股；占已發行＝持股 ÷ 已發行普通股數。只列本人持股，不含配偶、未成年子女與利用他人名義持有。</div>`):'';
  return coC+posC+insC+peC;
}
function v5Recent(code,name){
  let r=[];try{r=JSON.parse(localStorage.getItem('v5-recent')||'[]');}catch(e){}
  r=[{c:code,n:name},...r.filter(x=>x.c!==code)].slice(0,5);
  try{localStorage.setItem('v5-recent',JSON.stringify(r));}catch(e){}
  return r;
}
function v5Render(el,d){
  if(!d.info)throw new Error('no info');
  _v5.d=d;_v5.fm=null;_v5.tab=_v5.tab||'ov';_v5.aiNode=null;v5KlInit();   /* 換股票：K 線縮放歸位、疊圖／副圖用個人設定 */
  const info=d.info,q=d.quote||{},o=d.ohlcv||{},n=(o.closes||[]).length;
  /* 2026-12-02（第三方審查：2891 昨收顯示成現價／Codex 根因 4）：昨收必須和頁首報價是「同一天」的基準。
     ① 單檔報價與頁首同日 → 用它的昨收；② 官方有「漲跌」→ 收盤 − 漲跌；③ K 線裡找到頁首那一天 → 用前一根；
     都對不上就留空（不拿日期不明的 K 線倒數第二根硬湊，K 線也可能是除權息還原價）。 */
  /* 第 2 輪：頁首若已由官方日行情整組接手（header_official），昨收與開高低都用官方那一組，不混用同日 MIS；
     也不再退到 K 線（可能是除權息還原價），對不上就留空 */
  // 第 8 輪：只有頁首確實採用了這份單檔報價（quote_applied），或報價同日且確有成交時，才用它的昨收與開高低；
  // 頁首若是官方整日資料，同日 MIS 的「未成交快照」不可混進來
  const _sq=!!info.quote_applied||(q.date&&q.date===info.quote_date&&!info.header_official&&info.quote_applied!==false&&q.price!=null&&!info.from_master);
  const prev=(_sq&&q.prev_close!=null)?q.prev_close:(info.close!=null&&info.change!=null)?+(info.close-info.change).toFixed(4):null;
  /* 2026-12-06（Codex E）：區間高低取 K 線最近 250 根（缺值不算）；不足 250 根就標「自 YYYY/MM/DD 起」而不是「52 週」。
     K 線是還原價，位置要用同一份 K 線的最新收盤計算（不拿頁首未還原的價格比），並標示「還原價」 */
  const _w0=Math.max(0,n-250),_hs=(o.highs||[]).slice(_w0).map(v5Num).filter(v=>v!=null&&v>0),_ls=(o.lows||[]).slice(_w0).map(v5Num).filter(v=>v!=null&&v>0),
    hi52=_hs.length?Math.max(..._hs):null,lo52=_ls.length?Math.min(..._ls):null,_kc=n?v5Num(o.closes[n-1]):null,
    _rgLab=n>=250?'52 週區間（還原價）':(n&&o.dates&&o.dates[_w0]?`自 ${v5E(String(o.dates[_w0]).slice(0,10).replace(/-/g,'/'))} 起區間（還原價）`:'區間');
  // 價格已用 MIS 最新成交覆蓋時，開高低也要取同一份報價（官方日行情可能還停在前一天）
  const sameQ=_sq,_nt=!!(info.no_trade_today||info.no_trade_date),OP=_nt?null:sameQ?q.open:info.open,HI=_nt?null:sameQ?q.high:info.high,LO=_nt?null:sameQ?q.low:info.low;   // 今天尚無成交：沒有開高低
  const ch=info.no_trade_today||info.no_trade_date||info.close==null?null:(info.change??(prev!=null?info.close-prev:null)),amp=prev>0&&HI!=null&&LO!=null?(HI-LO)/prev*100:null;
  const sg=d.active_signal,fl=(d.flags||{}).flags||[],sc=v5Score(),rec=v5Recent(info.code,info.name);
  const tags=[`<span class="o-tag">${(d.ticker||'').includes('.TWO')?'上櫃':'上市'} · ${v5E((_v5IsFund()&&(!info.sector||info.sector==='其他'))?'ETF／ETN':(info.sector||'未分類'))}</span>`];   /* 首測 #28：0050 原顯示「其他」 */
  if(sg)tags.push(`<span class="o-tag solid-${sg.direction==='buy'?'up':'dn'}">${sg.direction==='buy'?'多':'空'}方訊號 · ${v5E(sg.score)}</span>`);
  if(info.is_disposal_or_attention)tags.push('<span class="o-tag alert">處置／注意股</span>');
  /* 2026-12-06：不再截斷到 16 字（會把停資停券的結束日與原因切掉）；過長才截並以 title 顯示全文 */fl.slice(0,2).forEach(f=>{const t=String(f.text||'');tags.push(`<span class="o-tag o-tag-wrap ${f.level==='fail'?'alert':'warn'}" title="${v5E(t)}">${v5E(t.length>34?t.slice(0,33)+'…':t)}</span>`);});
  /* Codex #295：頁首的外資連買／連賣與總覽、合計用同一份合併明細（v5Inst）；FinMind 載入後由 v5StfTag 更新 */
  tags.push(`<span id="v5-stf">${v5StfTag()}</span>`);
  tags.push(`<span class="o-tag r-dk" id="v5-hd-score"${sc.tot!=null?'':' hidden'}>系統評分 ${sc.tot!=null?sc.tot:''}</span>`);   /* 節點固定保留，晚到的資料可更新／清除 */
  const val=d.valuation||{},pos=(hi52!=null&&lo52!=null&&hi52>lo52&&_kc!=null)?Math.max(0,Math.min(100,(_kc-lo52)/(hi52-lo52)*100)):null,dg=info.close>=1000?0:2;
  el.innerHTML=`<div class="r-wrap">
    <header class="r-ph"><div><div class="r-eb">個股研究 · ${v5E((info.quote_date||'').slice(5).replace('-','/'))} ${info.from_master?'官方日行情':info.no_trade_today?'尚無成交':info.no_trade_date?'無成交':info.live?'盤中':'收盤'}${info.quote_source?' · '+v5E(info.quote_source):''}</div>${info.from_master?`<div class="o-lbl" style="margin-top:4px">${info.traded_on_quote_date?`這檔今天不在本站即時清單（冷門標的常見），價格是官方 ${v5E(info.quote_date||'')} 日行情的收盤價。`:(info.quote_date?`官方 ${v5E(info.quote_date)} 日行情顯示這檔當日沒有成交，所以沒有當日收盤價；K 線為過去有成交的日子。`:'目前取不到這檔的行情（只有公司基本資料），價格留空。')}</div>`:''}<h1>${v5E(info.name)} <span>${v5E(info.code)}</span></h1></div>
      <span style="flex:1"></span>
      ${_me&&_me.user?`<button class="btn" onclick="mwAlertOpen('${v5E(info.code)}','${escA(info.name||'')}',${info.close??"''"})">到價提醒</button>`:''}<span class="r-star">${wlStar(d.ticker)}</span></header>
    <section class="o-card r-hd"><div class="r-hd1">
      <div style="display:flex;align-items:center;gap:14px;min-width:0">${v4oAv(info.name,0).replace('o-av','o-av r-av56')}<div style="min-width:0"><div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap"><span class="o-big" style="font-size:36px;line-height:42px">${v5F(info.close)}</span>${info.no_trade_today||info.no_trade_date||info.close==null?`<span class="o-tag" style="height:26px;font-size:13px">${info.no_trade_today?(info.close!=null?'今日尚無成交 · 參考價（昨收）':'今日尚無成交'):info.no_trade_date?`${v5E(String(info.no_trade_date).slice(5).replace('-','/'))} 無成交${info.close!=null?' · 參考價':''}`:info.from_master&&!info.traded_on_quote_date&&info.quote_date?'當日無成交':'行情暫缺'}</span>`:`<span class="o-tag ${v5C(info.change_pct)}" style="height:26px;font-size:13px">${v3Arr(info.change_pct)}${v5F(ch==null?null:Math.abs(ch),2)} · ${v5FP(info.change_pct==null?null:Math.abs(info.change_pct),2)}</span>`}</div><div style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap">${tags.join('')}</div></div></div>
      <div class="r-ohlc"><div class="o-stat">開盤<b class="${prev>0&&OP!=null?v5C(OP-prev):''}">${v5F(OP)}</b></div><div class="o-stat">最高<b class="${prev>0&&HI!=null?v5C(HI-prev):''}">${v5F(HI)}</b></div><div class="o-stat">最低<b class="${prev>0&&LO!=null?v5C(LO-prev):''}">${v5F(LO)}</b></div><div class="o-stat" title="漲跌的計算基準：前一交易日收盤；除權息日為交易所公告的除權息參考價">參考價<b>${v5F(prev)}</b></div><div class="o-stat">成交量<b>${v5U(info.volume_lots,0,'張')}</b></div>${(()=>{/* 2026-12-06（Codex F）：有官方成交金額（且頁首價量沒被即時快照或另一組日行情換掉）才標「成交值」；
      否則以 收盤 × 張數 × 1000 估算並標「成交值（估算）」 */
      const tv=v5Num(info.trade_value),offi=tv!=null&&tv>0&&!info.quote_applied&&!info.header_official&&!info.live,
        est=(v5Num(info.volume_lots)>0&&v5Num(info.close)>0)?info.close*info.volume_lots*1000:null,v=offi?tv:est,
        f=x=>x>=1e7?v5F(x/1e8,x>=1e9?1:2)+' 億':v5F(x/1e4,0)+' 萬';
      return `<div class="o-stat">${offi?'成交值':'成交值<small style="font-weight:400;color:var(--t3)">（估算）</small>'}<b${offi?'':' title="收盤價 × 成交張數 × 1000 估算，非官方成交金額"'}>${v==null?'—':f(v)}</b></div>`;})()}</div></div>
      <div class="r-qd"><div class="o-stat">漲停／跌停${q.date&&info.quote_date&&q.date!==info.quote_date&&(q.limit_up!=null||q.limit_down!=null)?`<small style="color:var(--t3);font-weight:400">（${v5E(String(q.date).slice(5).replace('-','/'))} 盤）</small>`:''}<b>${q.no_price_limit?'<span style="color:var(--t3)">無漲跌幅限制</span>':q.limit_up==null&&q.limit_down==null?'<span style="color:var(--t3)" title="交易所即時報價沒有提供漲跌停價">—</span>':`<span class="up">${v5F(q.limit_up,dg)}</span> / <span class="down">${v5F(q.limit_down,dg)}</span>`}</b></div><div class="o-stat">振幅<b>${amp!=null?v5FP(amp,2):'—'}</b></div><div class="o-stat">本益比<b>${v5F(val.pe,1)}</b></div><div class="o-stat">股價淨值比<b>${v5F(val.pb,2)}</b></div><div class="o-stat">殖利率<b>${v5Yld(val.yield_pct)}</b></div><div class="o-stat">規模<b>${v5E(info.size_cat||'—')}</b></div><div class="o-stat">掃描池<b>${info.in_scan_universe?'在內':'未達門檻'}</b></div>
        <div class="o-stat" title="K 線為還原價（含除權息調整）；位置以同一份 K 線最新收盤計算">${_rgLab}<b>${v5F(lo52,dg)} – ${v5F(hi52,dg)}</b>${pos!=null?`<div class="o-pos" style="margin-top:7px;height:4px"><i style="left:${pos.toFixed(0)}%;width:10px;height:10px;margin-left:-5px;top:-3px"></i></div>`:''}</div></div>${info.live?`<div style="font-size:11px;color:var(--t3);padding:0 2px 6px">⏱ 價格為盤中即時；本益比／淨值比／殖利率為官方收盤後估值（非盤中同一時點），成交量為暫定值、收盤後以官方日線為準。</div>`:''}</section>
    <nav class="r-tabs" id="v5-tabs" aria-label="個股研究分頁">${[['ov','總覽'],['tech','技術'],['chip','籌碼'],['fin','財務'],['co','公司']].map(([k,n2])=>`<button data-t="${k}" onclick="v5Set('tab','${k}')">${n2}</button>`).join('')}</nav>
    <div id="v5-body"></div>
    <div class="o-foot"><b>i</b><span>評分與研究摘要為本頁依技術、籌碼、財報規則計算，不構成投資建議。資料來源：證交所、櫃買中心、FinMind；財報為最新公告季度。</span></div>
    <div id="v5-ai" hidden></div></div>`;
  v5Draw();
  /* 2026-12-02 自動偵測缺漏：有區塊暫時抓不到（後端回 retry_after）→ 1 分鐘後自動重抓，最多 3 次；補到就更新畫面 */
  const _fmLoad=(n)=>fetch('/api/finmind/stock/'+encodeURIComponent(d.code)+(n?'?r='+n+'_'+Date.now():''),{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('HTTP '+r.status);return r.json();}).then(fm=>{
    if(_v5.d!==d)return;
    if(!fm||typeof fm!=='object'||!Array.isArray(fm.failed))throw new Error('bad payload');   /* 結構不對不採用，不蓋掉上一份有效結果 */
    const old=_v5.fm;
    if(!old){_v5.fm=fm;}
    else{   // 逐區塊合併：新回應成功就用新的；新回應失敗時只保留上一次「FinMind」取得的資料，官方單期補位已被後端撤回就不保留
      const m=Object.assign({},fm);
      Object.keys(old).forEach(k=>{const o=old[k],nw=fm[k];
        if(o&&typeof o==='object'&&o.ok&&o.fallback!=='official'&&nw&&typeof nw==='object'&&!nw.ok&&!nw.na)m[k]=o;});
      m.failed=(fm.failed||[]).filter(k=>!(m[k]&&m[k].ok));_v5.fm=m;}
    v5Draw();
    {const t=document.getElementById('v5-stf');if(t)t.innerHTML=v5StfTag();}   // 合併明細更新後，頁首連買天數跟著更新
    if(fm.retry_after&&n<3)setTimeout(()=>{if(_v5.d===d)_fmLoad(n+1);},Math.max(30,+fm.retry_after||60)*1000);
  }).catch(()=>{if(n<3)setTimeout(()=>{if(_v5.d===d)_fmLoad(n+1);},60000);});
  _fmLoad(0);
  // AI 財報整理掛到財務分頁底部
  setTimeout(()=>{const a=document.getElementById('v5-ai');if(a&&a.firstChild){_v5.aiNode=a.firstChild;v5Draw();}},0);
}
(function(){let w0=window.innerWidth,t=0;window.addEventListener('resize',()=>{if(window.innerWidth===w0)return;w0=window.innerWidth;clearTimeout(t);t=setTimeout(()=>{if(_v5.d&&window._curPage==='instrument'&&(_v5.tab==='ov'||_v5.tab==='tech'))v5Chart();},120);});})();   // 只在寬度改變時、停手 120ms 後重畫一次（手機網址列伸縮不重畫）

// ===== 2026-10-28 v4：個股研究五個分頁 =====
// 不改各區塊的渲染與資料來源；依區塊標題（.sec-label .tx）把既有區塊分到「總覽／技術／籌碼／財務／公司」。
// FinMind 深度分析、財報體質體檢是之後才非同步寫入的，用 MutationObserver 偵測到就再分一次。
// K 線圖同時屬於總覽與技術，放在共用區（只在這兩個分頁顯示）。
const V4_TABS=[['ov','總覽'],['tech','技術'],['chip','籌碼'],['fin','財務'],['co','公司']];
const V4_TAB_RULES=[
  ['head',/^基本資料與行情/],
  ['kl',/^K 線圖/],
  ['tech',/^(技術指標|區間績效)/],
  ['chip',/^(籌碼結構|三大法人|融資融券|賣空數據)/],
  ['fin',/^(基本面|財報體質|財務指標|估值位置|月營收|每季獲利|財務體質|股利政策|近期除權息|深度分析|AI 財報)/],
  ['co',/^(公司概況|同產業比較|相關新聞|近期新聞|重大訊息公告|FinMind)/],
  ['ov',/^(目前有效訊號|近期歷史訊號)/]];
function v4TabOf(t){t=(t||'').trim();for(const [k,re] of V4_TAB_RULES)if(re.test(t))return k;return 'ov';}
function v4InstInit(el,d){
  if(!window._v4Tab)window._v4Tab='ov';
  el.classList.add('v4i');el.dataset.tab=window._v4Tab;
  const nav=document.createElement('nav');nav.className='v4i-tabs';nav.setAttribute('aria-label','個股研究分頁');
  nav.innerHTML=V4_TABS.map(([k,n])=>`<button type="button" data-t="${k}" class="${k===window._v4Tab?'on':''}" onclick="v4InstTab('${k}')">${n}</button>`).join('');
  const panes=document.createElement('div');panes.className='v4i-panes';
  panes.innerHTML=`<div class="v4i-pane" data-pane="kl"></div>`+V4_TABS.map(([k])=>`<div class="v4i-pane" data-pane="${k}"></div>`).join('');
  const head=document.createElement('div');head.className='v4i-head';
  // 原本的頂端兩個節點（資料日期說明、即時報價）一律放在共用頁首
  [...el.children].slice(0,2).forEach(n=>head.appendChild(n));
  el.prepend(head);head.after(nav);nav.after(panes);
  panes.querySelector('[data-pane="ov"]').innerHTML=v4InstSummary(d);
  v4InstSort(el);
  if(el._v4obs)el._v4obs.disconnect();
  let t=null;el._v4obs=new MutationObserver(()=>{clearTimeout(t);t=setTimeout(()=>v4InstSort(el),60);});
  el._v4obs.observe(el,{childList:true,subtree:true});
}
function v4InstSort(el){
  const panes=el.querySelector('.v4i-panes'),head=el.querySelector('.v4i-head'),nav=el.querySelector('.v4i-tabs');if(!panes)return;
  if(el._v4obs)el._v4obs.disconnect();
  // 非同步容器（深度分析、財報體檢）寫入後，把裡面的區塊攤平到外層再分配；容器本身留著給之後的寫入
  ['fm-stock','fund-quality'].forEach(id=>{const c=document.getElementById(id);if(c&&c.children.length&&!c.querySelector('.ld')){const frag=document.createDocumentFragment();[...c.children].forEach(n=>frag.appendChild(n));el.appendChild(frag);}});
  let cur='ov';
  [...el.children].filter(n=>n!==panes&&n!==head&&n!==nav).forEach(n=>{
    const lab=n.classList&&n.classList.contains('sec-label')?n.querySelector('.tx'):null;
    if(lab)cur=v4TabOf(lab.textContent);
    if(n.id==='fm-stock'||n.id==='fund-quality'){panes.querySelector('[data-pane="fin"]').appendChild(n);return;}
    (cur==='head'?head:panes.querySelector(`[data-pane="${cur}"]`)).appendChild(n);
  });
  if(el._v4obs)el._v4obs.observe(el,{childList:true,subtree:true});
}
function v4InstTab(k){
  window._v4Tab=k;const el=document.getElementById('inst-result');if(!el)return;
  el.dataset.tab=k;el.querySelectorAll('.v4i-tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t===k));
  // 原本隱藏著的圖表（K 線、財務指標）切出來時重新依寬度繪製
  setTimeout(()=>{window.dispatchEvent(new Event('resize'));try{if(typeof finChartDraw==='function'&&_finD)finChartDraw(_finMetric);}catch(e){}},30);
}
// 研究摘要：只用本頁已有的數字（技術判斷、估值、營收、訊號、風險旗標），沒有的就不寫
function v4InstSummary(d){
  const ind=d.indicators||{},val=d.valuation||{},rev=d.monthly_revenue||{},sig=d.active_signal,fl=(d.flags&&d.flags.flags)||[],fp=d.fundamental_profile||{};
  const good=[],warn=[];
  const BIAS={strong_bullish:'強烈偏多',bullish:'偏多',neutral:'中性',bearish:'偏空',strong_bearish:'強烈偏空'};
  if(ind.valid){const b=BIAS[ind.overall_bias]||'—';(/多/.test(b)?good:/空/.test(b)?warn:good).push(`技術面${b}（綜合分數 ${ind.total_score}，${ind.valid_count} 項指標）`);
    if(ind.ema&&ind.ema.valid)(/多頭/.test(ind.ema.alignment)?good:warn).push(`均線${ind.ema.alignment}`);
    if(ind.rsi&&ind.rsi.valid&&(ind.rsi.value>=70||ind.rsi.value<=30))warn.push(`RSI ${safeN(ind.rsi.value,1)}（${ind.rsi.status}）`);
    if(ind.volume&&ind.volume.valid)(ind.volume.ratio>=1.5?good:ind.volume.ratio<0.8?warn:good).push(`成交量${ind.volume.status}（${ind.volume.ratio}x）`);}
  if(rev.yoy_pct!=null)(rev.yoy_pct>=10?good:rev.yoy_pct<0?warn:good).push(`月營收年增 ${safeN(rev.yoy_pct,1)}%${rev.cum_yoy_pct!=null?`、累計年增 ${safeN(rev.cum_yoy_pct,1)}%`:''}`);
  if(val.pe!=null)(val.pe>30?warn:good).push(`本益比 ${safeN(val.pe,1)} 倍${val.yield_pct!=null?`、殖利率 ${safeN(val.yield_pct,2)}%`:''}`);
  if(fp.score!=null)(fp.score>=70?good:fp.score<50?warn:good).push(`基本面體檢 ${fp.score} 分（${safe(fp.grade)}）`);
  fl.filter(f=>f.level==='fail'||f.level==='warn').forEach(f=>warn.push(safe(f.text)));
  if(d.info&&d.info.is_disposal_or_attention)warn.push('目前列為處置或注意股票');
  const li=(arr,ic,c)=>arr.length?arr.map(t=>`<li><span style="color:${c}">${ic}</span>${t}</li>`).join(''):'<li class="mut">目前沒有</li>';
  const act=sig?`今日有<b>${sig.direction==='buy'?'多方':'空方'}訊號</b>（評分 ${safe(sig.score,0)}）：停損 ${safeN(sig.stop_loss,2)}、目標 1 ${safeN(sig.tp1,2)}、建議 ${safe(sig.suggested_lots,'—')} 張。`
    :!document.documentElement.classList.contains('is-owner')?`${ind.support_resistance&&ind.support_resistance.valid&&ind.support_resistance.nearest_resistance?`最近壓力 ${safe(ind.support_resistance.nearest_resistance)}、支撐 ${safe(ind.support_resistance.nearest_support,'—')}。`:''}本站訊號紀錄不對會員公開。`
    :`目前沒有有效訊號。${ind.support_resistance&&ind.support_resistance.valid&&ind.support_resistance.nearest_resistance?`最近壓力 ${safe(ind.support_resistance.nearest_resistance)}、支撐 ${safe(ind.support_resistance.nearest_support,'—')}。`:''}`;
  return `<section class="panel v4i-sum" aria-label="研究摘要"><div class="panel-head"><span class="panel-title">研究摘要</span><span class="mut">依本頁技術、估值、營收與風險資料整理</span></div>
    <div class="panel-body"><div class="v4i-sum-g"><div><div class="v4i-lbl">值得注意的優勢</div><ul>${li(good,'▲','var(--up)')}</ul></div>
    <div><div class="v4i-lbl">需要留意</div><ul>${li(warn,'◆','var(--warn)')}</ul></div>
    <div class="v4i-act"><div class="v4i-lbl">目前狀態</div><p>${act}</p></div></div></div></section>`;
}

