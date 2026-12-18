// ★ 新增：2026-09-29——個股研究頁。整合 /api/instruments/<ticker>，把已經存在、
// 但分散在各模組的資料（行情、技術指標、基本面、重大訊息、目前訊號、歷史訊號）
// 集中顯示在一頁。技術指標直接沿用 indicators.py 的 calc_all_indicators()，
// 跟 scanner.py 產生即時訊號用的是同一套計算，避免這裡跟訊號卡數字對不上。
let _instSeq=0;   /* ★ 2026-12-03（程式審查 P0）：查 A 後又查 B，A 較晚回來時不可覆蓋 B 的頁面 */
async function fetchInstrument(){
  const my=++_instSeq;
  /* ★ 2026-12-03（程式審查 P0）：全形數字（中文輸入法全形模式）先轉半形，判斷與送出都用轉好的值 */
  const raw=(document.getElementById('inst-ticker').value||'').trim().replace(/[０-９Ａ-Ｚａ-ｚ．]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248));
  if(!raw){toast('請輸入股票代號或名稱');return;}
  try{if(/^\d{4,6}[A-Z]?$/i.test(raw.split('.')[0]))is9Remember(raw.split('.')[0].toUpperCase());}catch(e){}
  // ★ 修正：2026-09-29——使用者回報「個股研究的資料有錯誤」，這裡找到另一個
  // 獨立的根因：前端原本不管使用者有沒有輸入後綴，只要沒帶「.」就一律自己補
  // 上「.TW」（假設是上市），但後端 /api/instruments/<ticker> 的
  // had_suffix（判斷「使用者是否自己指定後綴」）就是看網址裡有沒有「.」——
  // 前端補了「.TW」之後，後端看到的永遠是「使用者自己指定了 .TW」，導致
  // 後端原本專門為了處理「使用者只打代號、其實是上櫃股票」設計的.TW猜錯
  // 自動改猜.TWO 備援邏輯（見 app.py api_instrument() 說明）永遠不會被觸發
  // ——單純輸入代號查一檔上櫃股票（例如 6488 環球晶），會被誤判成「查無
  // 資料」，即使該股票的資料其實存在、也正確。修正：前端不再自己猜後綴，
  // 原始輸入（只 trim 不加「.TW」）直接交給後端做完整的上市/上櫃自動判斷。
  let ticker=raw;
  const el=document.getElementById('inst-result');
  /* ★ 2026-12-02：輸入的是名稱（例：安泰銀、台積電）而不是代號時，先用搜尋換成代號，不再直接拿名稱去查而「查無資料」 */
  const _codeLike=/^[0-9A-Za-z]{4,6}(\.TWO?)?$/i.test(raw);
  if(!_codeLike){
    el.innerHTML='<div class="empty ld"><i class="spin"></i>正在找「'+esc2(raw)+'」…</div>';
    const d=await _gsFetch(raw);const it=(d&&d.items)||[];
    if(my!==_instSeq)return;
    if(!d){el.innerHTML='<div class="empty">搜尋暫時沒有回應，請稍後再試，或直接輸入股票代號（例：2849）</div>';return;}
    if(!it.length){el.innerHTML='<div class="empty">找不到「'+esc2(raw)+'」。請輸入代號（例：2849）或名稱的一部分（例：安泰）</div>';return;}
    ticker=it[0].code;const inp=document.getElementById('inst-ticker');if(inp)inp.value=ticker;
    try{is9Remember(String(ticker).toUpperCase());}catch(e){}
  }
  el.innerHTML='<div class="empty ld"><i class="spin"></i>查詢中…<small id="ld-hint"></small></div>';
  setTimeout(()=>{const h=document.getElementById('ld-hint');if(h)h.textContent='首次查詢這檔股票需要下載歷史 K 線，約 10–30 秒，之後會很快。';},5000);
  try{
    const d=await rsJson('/api/instruments/'+encodeURIComponent(ticker));
    if(my!==_instSeq)return;            /* 使用者已改查別檔 */
    if(d.error){el.innerHTML=`<div class="empty">${esc2(d.error)}</div>`;return;}
    renderInstrument(d);
    mountStockAIReport(d.code);
  }catch(e){if(my===_instSeq)el.innerHTML='<div class="empty">查詢失敗，請稍後再試</div>';}
}
// ★ 2026-10-16：個股 AI 財報／基本面整理
function _rpNarrHtml(text){
  const esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  // 把【小標】轉成區段標題、其餘為段落；開頭在第一個小標之前的段落當「導言」強調顯示。
  let ledeDone=false,seenH=false;
  const para=t=>{const c=(!seenH&&!ledeDone)?' class="rp-lead"':'';if(!seenH&&!ledeDone)ledeDone=true;return `<p${c}>${esc(t)}</p>`;};
  return (text||'').split('\n').filter(x=>x.trim()).map(line=>{
    const m=line.match(/^【(.+?)】(.*)$/);
    if(m){seenH=true;ledeDone=true;return `<div class="rp-h">${esc(m[1])}</div>`+(m[2].trim()?`<p>${esc(m[2].trim())}</p>`:'');}
    return para(line);
  }).join('');
}
function mountStockAIReport(code){
  const el=document.getElementById('inst-result');if(!el||!code)return;
  const wrap=document.createElement('div');wrap.className='panel card';wrap.style.marginTop='14px';
  wrap.innerHTML=`<div class="panel-head"><div class="bar" style="background:#4d9eff"></div><span class="panel-title">AI 財報整理（基本面深度解讀）</span>
    <button class="btn" id="inst-ai-btn" style="margin-left:auto" onclick="loadStockReport('${code}',true)">產生 AI 財報整理</button></div>
    <div class="panel-body" id="inst-ai-body" data-code="${v5E(String(code))}"><div class="empty">尚未產生。點右上『產生 AI 財報整理』，由 AI 根據本頁的月營收、獲利、估值與公告做整合分析。</div></div>`;
  (document.getElementById('v5-ai')||el).appendChild(wrap);
  loadStockReport(code,false);
}
async function loadStockReport(code,build){
  const body=document.getElementById('inst-ai-body'),btn=document.getElementById('inst-ai-btn');
  if(!body)return;
  if(build){body.innerHTML='<div class="empty ld"><i class="spin"></i>AI 整理中，通常 30 秒到 2 分鐘…</div>';if(btn)btn.disabled=true;}
  let d;try{d=await fetch('/api/stock_report/'+encodeURIComponent(code)+(build?'?build=1':''),{cache:'no-store',headers:build?{'X-TS':'1'}:{}}).then(r=>r.json());}
  catch(e){if(build&&body.isConnected&&body.dataset.code===String(code))body.innerHTML='<div class="empty">產生失敗，請稍後再試</div>';if(btn)btn.disabled=false;return;}
  if(!body.isConnected||body.dataset.code!==String(code))return;   /* ★ 2026-12-03：已改看別檔，不把 A 的報告寫進 B 的頁面 */
  if(btn)btn.disabled=false;
  /* ★ 2026-12-03：後端上限／忙碌訊息在 error 欄位（原本只讀 msg，使用者只看到「產生失敗」） */
  if(!d||!d.ok||!d.report){if(build)body.innerHTML='<div class="empty">'+esc2((d&&(d.error||d.msg))||'產生失敗')+'</div>';return;}
  const r=d.report,esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  const badge=r.narrative_source==='ai'?`<span class="rp-badge rp-ai">AI 分析${r.model?'（'+esc(r.model)+'）':''}</span>`:'<span class="rp-badge rp-rule">規則式摘要（AI 這次沒有產生，可按「重新產生」再試）</span>';
  const miss=(r.missing&&r.missing.length)?`<div class="note-box" style="margin:8px 0">本次無法取得（已標示、未編造）：${r.missing.map(esc).join('、')}</div>`:'';
  body.innerHTML=`<div style="font-size:11.5px;color:var(--t3);margin-bottom:8px">產生時間 ${esc(r.generated_at)}（台北）　${badge}</div>
    <div class="rp-narr">${_rpNarrHtml(r.narrative)}</div>${miss}
    ${r.narrative_source==='ai'?'':`<div style="margin-top:8px"><button class="btn" onclick="loadStockReport('${code}',true)">重新產生</button></div>`}`;   /* 12/17：AI 版當天快取，不顯示無作用的重新產生 */
  if(btn){btn.textContent=r.narrative_source==='ai'?'今日已產生':'重新產生';btn.disabled=r.narrative_source==='ai';}
}


// ===== K線圖（純 canvas，無外部相依）=====
// 2026-10-05 升級：日／週／月K、長歷史（約5年）、MACD／RSI／KD 副圖、成交量均線、區間與52週高低、
// 漲跌（元）與振幅、資料完整性檢查。指標公式與 indicators.py 一致（RSI 為 Wilder 平滑）。
let _kl=null;
const KL_MA={D:[5,20,60],W:[5,13,26],M:[3,6,12]};
const KL_RANGES={D:[['1個月',22],['3個月',60],['6個月',120],['1年',245],['全部',99999]],W:[['6個月',26],['1年',52],['3年',156],['全部',99999]],M:[['1年',12],['3年',36],['全部',99999]]};
const KL_TFN={D:'日',W:'週',M:'月'};
function klAgg(o,tf){
  if(tf==='D')return o;
  const key=d=>{if(tf==='M')return d.slice(0,7);const t=new Date(d+'T00:00:00Z'),w=(t.getUTCDay()+6)%7;t.setUTCDate(t.getUTCDate()-w);return t.toISOString().slice(0,10);};
  const r={dates:[],opens:[],highs:[],lows:[],closes:[],volumes:[]};let cur=null;
  for(let i=0;i<o.dates.length;i++){
    const k=key(o.dates[i]);
    if(!cur||cur.k!==k){cur={k};r.dates.push(o.dates[i]);r.opens.push(o.opens[i]);r.highs.push(o.highs[i]);r.lows.push(o.lows[i]);r.closes.push(o.closes[i]);r.volumes.push(o.volumes[i]==null?null:o.volumes[i]);}
    else{const j=r.dates.length-1;r.dates[j]=o.dates[i];r.highs[j]=Math.max(r.highs[j],o.highs[i]);r.lows[j]=Math.min(r.lows[j],o.lows[i]);r.closes[j]=o.closes[i];r.volumes[j]=r.volumes[j]==null||o.volumes[i]==null?null:r.volumes[j]+o.volumes[i];}   /* 期間內任一天缺量，該期量留空（不當 0 加總；Codex 第 9 輪） */
  }
  return r;
}
function klSma(a,k){const out=[];let s=0,bad=0;const ok=v=>v!=null&&isFinite(v);for(let i=0;i<a.length;i++){if(ok(a[i]))s+=+a[i];else bad++;if(i>=k){if(ok(a[i-k]))s-=+a[i-k];else bad--;}out.push(i<k-1||bad?null:s/k);}return out;}   /* 與原本相同的滑動加總順序；視窗內有缺值就留空（Codex 第 9、10 輪） */
function klEma(a,k){const out=[],m=2/(k+1);let e=null;for(let i=0;i<a.length;i++){e=e==null?a[i]:(a[i]-e)*m+e;out.push(e);}return out;}
function klRsi(c,p=14){
  const out=c.map(()=>null);if(c.length<p+2)return out;
  let ag=0,al=0;for(let i=1;i<=p;i++){const d=c[i]-c[i-1];ag+=Math.max(d,0);al+=Math.max(-d,0);}
  ag/=p;al/=p;out[p]=al===0?100:100-100/(1+ag/al);
  for(let i=p+1;i<c.length;i++){const d=c[i]-c[i-1];ag=(ag*(p-1)+Math.max(d,0))/p;al=(al*(p-1)+Math.max(-d,0))/p;out[i]=al===0?100:100-100/(1+ag/al);}
  return out;
}
function klKd(o,n=9){
  const K=[],D=[];let k=50,d=50;
  for(let i=0;i<o.closes.length;i++){
    if(i<n-1){K.push(null);D.push(null);continue;}
    let hh=-1e9,ll=1e9;for(let j=i-n+1;j<=i;j++){hh=Math.max(hh,o.highs[j]);ll=Math.min(ll,o.lows[j]);}
    const rsv=hh===ll?50:(o.closes[i]-ll)/(hh-ll)*100;k=k*2/3+rsv/3;d=d*2/3+k/3;K.push(k);D.push(d);
  }
  return {K,D};
}
// 2026-10-11 新增技術指標：布林通道、乖離率、威廉指標、DMI/ADX
function klBB(c,p=20,mult=2){
  const mid=klSma(c,p),up=c.map(()=>null),lo=c.map(()=>null);
  for(let i=p-1;i<c.length;i++){let s=0;for(let j=i-p+1;j<=i;j++)s+=(c[j]-mid[i])**2;const sd=Math.sqrt(s/p);up[i]=mid[i]+mult*sd;lo[i]=mid[i]-mult*sd;}
  return {mid,up,lo};
}
function klBias(c,p=20){const ma=klSma(c,p);return c.map((v,i)=>ma[i]==null?null:(v-ma[i])/ma[i]*100);}
function klWr(o,p=14){
  const out=o.closes.map(()=>null);
  for(let i=p-1;i<o.closes.length;i++){let hh=-1e9,ll=1e9;for(let j=i-p+1;j<=i;j++){hh=Math.max(hh,o.highs[j]);ll=Math.min(ll,o.lows[j]);}out[i]=hh===ll?-50:(hh-o.closes[i])/(hh-ll)*-100;}
  return out;
}
function klAdx(o,p=14){
  const n=o.closes.length,pdi=Array(n).fill(null),ndi=Array(n).fill(null),adx=Array(n).fill(null);
  if(n<p*2)return {pdi,ndi,adx};
  let tr14=0,pdm14=0,ndm14=0;const dx=[];
  for(let i=1;i<n;i++){
    const up=o.highs[i]-o.highs[i-1],dn=o.lows[i-1]-o.lows[i];
    const pdm=(up>dn&&up>0)?up:0,ndm=(dn>up&&dn>0)?dn:0;
    const tr=Math.max(o.highs[i]-o.lows[i],Math.abs(o.highs[i]-o.closes[i-1]),Math.abs(o.lows[i]-o.closes[i-1]));
    if(i<=p){tr14+=tr;pdm14+=pdm;ndm14+=ndm;if(i===p){const pd=tr14?100*pdm14/tr14:0,nd=tr14?100*ndm14/tr14:0;pdi[i]=pd;ndi[i]=nd;dx.push(pd+nd?100*Math.abs(pd-nd)/(pd+nd):0);}continue;}
    tr14=tr14-tr14/p+tr;pdm14=pdm14-pdm14/p+pdm;ndm14=ndm14-ndm14/p+ndm;
    const pd=tr14?100*pdm14/tr14:0,nd=tr14?100*ndm14/tr14:0;pdi[i]=pd;ndi[i]=nd;
    const d=pd+nd?100*Math.abs(pd-nd)/(pd+nd):0;dx.push(d);
    if(dx.length===p){adx[i]=dx.slice(-p).reduce((a,b)=>a+b,0)/p;}
    else if(dx.length>p){adx[i]=(adx[i-1]*(p-1)+d)/p;}
  }
  return {pdi,ndi,adx};
}
function klBuild(tf){
  const K=_kl,o=klAgg(K.src,tf),c=o.closes;
  const e12=klEma(c,12),e26=klEma(c,26),dif=c.map((_,i)=>e12[i]-e26[i]),dea=klEma(dif,9);
  K.tf=tf;K.o=o;K.n=c.length;
  K.ma=KL_MA[tf].map(k=>klSma(c,k));K.vma=[klSma(o.volumes,5),klSma(o.volumes,20)];
  K.macd={dif,dea,hist:dif.map((v,i)=>(v-dea[i])*2)};K.rsi=klRsi(c);K.kd=klKd(o);
  K.bb=klBB(c,20,2);K.bias=klBias(c,20);K.wr=klWr(o,14);K.adx=klAdx(o,14);
}
function klineHtml(d){
  const _n=o=>(o&&o.closes&&o.closes.length)||0;
  const src=(_n(d.ohlcv_long)>=_n(d.ohlcv))?d.ohlcv_long:d.ohlcv;
  if(!src||!src.closes||src.closes.length<20)return `<div class="sec-label"><div class="bar"></div><div class="tx">K 線圖</div></div><div class="panel card"><div class="panel-body"><div class="empty">日 K 資料暫時抓不到（資料源忙碌或剛重啟）<br><button class="btn" style="margin-top:10px" onclick="goToInstrument('${jsA(String(d.code||'').replace(/[^0-9A-Za-z]/g,''))}')">重新載入</button></div></div></div>`;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">K 線圖（還原價）</div></div>
  <div class="panel card kl"><div class="kl-title" style="padding:10px 12px 0;font-size:17px;font-weight:700">${escH(d.code||'')} <span style="margin-left:6px">${escH((d.info&&d.info.name)||'')}</span><span style="font-size:12px;font-weight:400;color:var(--muted,#888);margin-left:8px">${escH((d.info&&d.info.market)||'')}</span></div><div class="kl-bar"><div class="tabs" id="kl-tf"><button onclick="klTf('D',this)" class="on">日K</button><button onclick="klTf('W',this)">週K</button><button onclick="klTf('M',this)">月K</button></div><div class="tabs" id="kl-range"></div>
  <div class="tabs" id="kl-ov"><button onclick="klBBtoggle(this)">布林通道</button></div>
  <div class="tabs" id="kl-ind"><button onclick="klInd('macd',this)" class="on">MACD</button><button onclick="klInd('rsi',this)">RSI</button><button onclick="klInd('kd',this)">KD</button><button onclick="klInd('wr',this)">威廉</button><button onclick="klInd('dmi',this)">DMI</button><button onclick="klInd('bias',this)">乖離</button><button onclick="klInd('none',this)">隱藏</button></div></div>
  <div class="kl-leg" style="padding:6px 12px 0" id="kl-leg"></div>
  <div class="kl-info" id="kl-info">移動游標或手指查看每日開高低收</div>
  <div class="kl-wrap"><canvas id="kl-cv"></canvas></div>
  <div class="kl-stat" id="kl-stat"></div>
  <div class="kl-foot" id="kl-foot"></div></div>`;
}
function klRangeBtns(){
  const K=_kl,el=document.getElementById('kl-range');if(!el)return;
  el.innerHTML=KL_RANGES[K.tf].filter(r=>r[1]===99999||r[1]<=K.n+5).map(r=>`<button onclick="klSet(${r[1]},this)" class="${r[1]===K.range?'on':''}">${r[0]}</button>`).join('');
}
function klInit(d){
  const src=(d.ohlcv_long&&d.ohlcv_long.closes&&d.ohlcv&&d.ohlcv_long.closes.length>=d.ohlcv.closes.length)?d.ohlcv_long:d.ohlcv;
  if(!src||!src.closes||src.closes.length<20){_kl=null;return;}
  const sig=d.active_signal;
  _kl={src,d,range:60,hover:-1,ind:'macd',tf:'D',
    lv:sig?[['進場',sig.entry_price,'#555'],['停損',sig.stop_loss,'#2f6fb5'],['目標 1',sig.tp1,'#c23b22'],['目標 2',sig.tp2,'#c23b22']].filter(x=>x[1]):[]};
  klBuild('D');klRangeBtns();klLegend();klStats();
  const cv=document.getElementById('kl-cv');if(!cv)return;
  const mv=e=>{const r=cv.getBoundingClientRect();const x=(e.touches?e.touches[0].clientX:e.clientX)-r.left;klHover(x/r.width);};
  cv.addEventListener('mousemove',mv);cv.addEventListener('touchmove',e=>{mv(e);},{passive:true});cv.addEventListener('touchstart',mv,{passive:true});
  cv.addEventListener('mouseleave',()=>{_kl.hover=-1;klDraw();});
  klDraw();
}
function klLegend(){
  const K=_kl,cols=['#d9822b','#2f6fb5','#7a4fa0'];
  setHtml('kl-leg',KL_MA[K.tf].map((k,i)=>`<i style="background:${cols[i]}"></i>MA${k}`).join('')+'<em>虛線＝本系統進場／停損／目標（僅日K）</em>');
}
function klTf(tf,btn){
  if(!_kl)return;document.querySelectorAll('#kl-tf button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');
  klBuild(tf);_kl.range=tf==='D'?60:tf==='W'?52:36;_kl.hover=-1;klRangeBtns();klLegend();klStats();klDraw();
}
function klInd(m,btn){if(!_kl)return;_kl.ind=m;document.querySelectorAll('#kl-ind button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');klDraw();}
function klBBtoggle(btn){if(!_kl)return;_kl.bbOn=!_kl.bbOn;btn.classList.toggle('on',_kl.bbOn);klDraw();}
function klSet(r,btn){if(!_kl)return;_kl.range=r;_kl.hover=-1;document.querySelectorAll('#kl-range button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');klStats();klDraw();}
function klHover(fx){if(!_kl)return;const cnt=Math.min(_kl.range,_kl.n);const i=Math.max(0,Math.min(cnt-1,Math.floor(fx*cnt)));_kl.hover=_kl.n-cnt+i;klDraw();}
function klStats(){
  const K=_kl,d=K.d,s=K.src,n=s.closes.length,cnt=Math.min(K.range,K.n),o=K.o,st=K.n-cnt;
  let hi=-1e9,lo=1e9,hiD='',loD='';for(let i=st;i<K.n;i++){if(o.highs[i]>hi){hi=o.highs[i];hiD=o.dates[i];}if(o.lows[i]<lo){lo=o.lows[i];loD=o.dates[i];}}
  const y=s.dates.length-1;let h52=-1e9,l52=1e9;for(let i=Math.max(0,y-244);i<=y;i++){h52=Math.max(h52,s.highs[i]);l52=Math.min(l52,s.lows[i]);}
  const last=s.closes[y],pos=h52>l52?((last-l52)/(h52-l52)*100):0;
  setHtml('kl-stat',`<span>區間最高 <b>${hi.toFixed(2)}</b>（${hiD.slice(5)}）</span><span>區間最低 <b>${lo.toFixed(2)}</b>（${loD.slice(5)}）</span><span>52週高 <b>${h52.toFixed(2)}</b></span><span>52週低 <b>${l52.toFixed(2)}</b></span><span>目前在 52 週區間的 <b>${pos.toFixed(0)}%</b> 位置</span><span>距52週高 <b style="color:var(--down)">${((last/h52-1)*100).toFixed(1)}%</b></span>`);
  const info=d.info||{},q=(d.data_sources||{}).quote_and_sector||{},lastD=s.dates[y],ql=(d.ohlcv_long&&d.ohlcv_long.quality)||{};
  const warns=[];
  if(info.quote_date&&lastD<info.quote_date)warns.push(`⚠ K 線最後一根是 ${lastD}，比官方行情日 ${info.quote_date} 舊，Yahoo 尚未更新`);
  if(info.quote_date&&lastD===info.quote_date&&info.close&&Math.abs(last/info.close-1)>0.005)warns.push(`官方收盤 ${info.close}、K 線還原收盤 ${last.toFixed(2)}：差異來自除權息還原，屬正常`);
  if(info._kline_newer)warns.push(`K 線已有 ${lastD} 收盤（Yahoo 還原價），上方官方行情仍停在 ${info.quote_date}，官方更新後會自動顯示`);
  if(ql.bad_ohlc)warns.push(`⚠ 有 ${ql.bad_ohlc} 根 K 棒開高低收不合邏輯`);
  setHtml('kl-foot',`資料：${ql.source||'Yahoo 還原價'}；共 ${n} 根日K（${s.dates[0]} ～ ${lastD}），成交量單位為張；${(()=>{const f=s.vol_official||[];const k=f.reduce((a,b)=>a+b,0);return k?`其中 ${k} 日為證交所/櫃買官方成交量（逐日累積中），其餘為 Yahoo 估計值（約為官方的 85～104%）`:'目前為 Yahoo 估計值（約為官方的 85～104%，官方逐日量累積中）';})()}。指標由系統依同一公式計算<span class="own-only">；抽樣與官方逐日對照見「資料稽核」</span>。${warns.length?'<div style="margin-top:4px;color:var(--warn)">'+warns.join('<br>')+'</div>':''}`);
}
function klDraw(){
  const K=_kl,cv=document.getElementById('kl-cv');if(!K||!cv)return;
  const W=cv.parentElement.clientWidth,hasInd=K.ind!=='none',H=(W<520?340:430)+(hasInd?90:0),dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;cv.style.width=W+'px';cv.style.height=H+'px';
  const c=cv.getContext('2d');c.setTransform(dpr,0,0,dpr,0,0);
  const cs=getComputedStyle(document.documentElement);
  const UP=cs.getPropertyValue('--up').trim()||'#c23b22',DN=cs.getPropertyValue('--down').trim()||'#2f6fb5',GR='rgba(120,110,90,.18)',TX=cs.getPropertyValue('--t3').trim()||'#888';
  const cnt=Math.min(K.range,K.n),st=K.n-cnt,o=K.o,cols=['#d9822b','#2f6fb5','#7a4fa0'];
  const padL=4,padR=52,top=8,volH=Math.round(H*(hasInd?.13:.2)),indH=hasInd?72:0,gap=10,axis=16;
  const ph=H-top-volH-gap-axis-(hasInd?indH+gap:0);
  let hi=-1e9,lo=1e9,vmax=0;
  for(let i=st;i<K.n;i++){hi=Math.max(hi,o.highs[i]);lo=Math.min(lo,o.lows[i]);vmax=Math.max(vmax,o.volumes[i]||0);
    for(const m of K.ma){if(m[i]!=null){hi=Math.max(hi,m[i]);lo=Math.min(lo,m[i]);}}}
  if(K.bbOn&&K.bb)for(let i=st;i<K.n;i++){if(K.bb.up[i]!=null){hi=Math.max(hi,K.bb.up[i]);lo=Math.min(lo,K.bb.lo[i]);}}
  const lvOn=K.tf==='D'&&cnt<=130;
  if(lvOn)for(const l of K.lv){hi=Math.max(hi,l[1]);lo=Math.min(lo,l[1]);}
  const hi0=hi,lo0=lo;const pad=(hi-lo)*.06||1;hi+=pad;lo-=pad;
  const cw=(W-padL-padR)/cnt,X=i=>padL+(i-st+.5)*cw,Y=v=>top+(hi-v)/(hi-lo)*ph;
  c.clearRect(0,0,W,H);c.font='10px sans-serif';c.textBaseline='middle';
  c.strokeStyle=GR;c.fillStyle=TX;c.lineWidth=1;
  for(let g=0;g<=4;g++){const v=lo+(hi-lo)*g/4,y=Y(v);c.beginPath();c.moveTo(padL,y);c.lineTo(W-padR,y);c.stroke();c.textAlign='left';c.fillText(v>=100?v.toFixed(0):v.toFixed(2),W-padR+4,y);}
  const bw=Math.max(1,Math.min(14,cw*.7)),vTop=top+ph+gap,vBase=vTop+volH;
  for(let i=st;i<K.n;i++){
    const up=o.closes[i]>=o.opens[i],col=up?UP:DN,x=X(i);
    c.strokeStyle=col;c.fillStyle=col;c.lineWidth=1;
    c.beginPath();c.moveTo(x,Y(o.highs[i]));c.lineTo(x,Y(o.lows[i]));c.stroke();
    const y1=Y(Math.max(o.opens[i],o.closes[i])),y2=Y(Math.min(o.opens[i],o.closes[i]));
    c.fillRect(x-bw/2,y1,bw,Math.max(1,y2-y1));
    const vh=(o.volumes[i]||0)/(vmax||1)*volH;c.globalAlpha=.55;c.fillRect(x-bw/2,vBase-vh,bw,vh);c.globalAlpha=1;
  }
  const line=(arr,col,fy,w)=>{c.strokeStyle=col;c.lineWidth=w||1.3;c.beginPath();let on=false;for(let i=st;i<K.n;i++){if(arr[i]==null){on=false;continue;}const x=X(i),y=fy(arr[i]);on?c.lineTo(x,y):c.moveTo(x,y);on=true;}c.stroke();};
  K.ma.forEach((m,i)=>line(m,cols[i],Y));
  if(K.bbOn&&K.bb){line(K.bb.up,'rgba(130,130,180,.95)',Y,1);line(K.bb.mid,'rgba(150,150,150,.7)',Y,1);line(K.bb.lo,'rgba(130,130,180,.95)',Y,1);c.fillStyle=TX;c.textAlign='left';c.fillText('BB(20,2)',padL+2,top+8);}
  line(K.vma[1],'#2f6fb5',v=>vBase-v/(vmax||1)*volH,1);
  c.fillStyle=TX;c.textAlign='left';c.fillText('量(張) 高 '+Math.round(vmax).toLocaleString(),padL+2,vTop+4);
  // 區間最高／最低標註
  {let hiI=st,loI=st;for(let i=st;i<K.n;i++){if(o.highs[i]>o.highs[hiI])hiI=i;if(o.lows[i]<o.lows[loI])loI=i;}
   c.fillStyle=TX;const lab=(i,v,above)=>{const x=X(i),right=x>W/2;c.textAlign=right?'right':'left';c.fillText(v.toFixed(2),x+(right?-4:4),Y(v)+(above?-8:8));};
   lab(hiI,o.highs[hiI],true);lab(loI,o.lows[loI],false);}
  if(lvOn)for(const l of K.lv){const y=Y(l[1]);c.strokeStyle=l[2];c.fillStyle=l[2];c.setLineDash([5,4]);c.lineWidth=1;c.beginPath();c.moveTo(padL,y);c.lineTo(W-padR,y);c.stroke();c.setLineDash([]);c.textAlign='right';c.fillText(l[0]+' '+l[1],W-padR-4,y-7);}
  // 副圖
  const iTop=vBase+gap;
  if(hasInd){
    c.strokeStyle=GR;c.strokeRect(padL,iTop,W-padL-padR,indH);c.fillStyle=TX;c.textAlign='left';
    let a,b;
    if(K.ind==='macd'){a=1e9;b=-1e9;for(let i=st;i<K.n;i++)for(const v of [K.macd.dif[i],K.macd.dea[i],K.macd.hist[i]]){if(v==null)continue;a=Math.min(a,v);b=Math.max(b,v);}}
    else if(K.ind==='wr'){a=-100;b=0;}
    else if(K.ind==='bias'){a=1e9;b=-1e9;for(let i=st;i<K.n;i++){const v=K.bias[i];if(v==null)continue;a=Math.min(a,v);b=Math.max(b,v);}a=Math.min(a,0);b=Math.max(b,0);}
    else if(K.ind==='dmi'){a=0;b=-1e9;for(let i=st;i<K.n;i++)for(const v of [K.adx.pdi[i],K.adx.ndi[i],K.adx.adx[i]]){if(v==null)continue;b=Math.max(b,v);}if(b<=0)b=50;}
    else{a=0;b=100;}
    if(a===b){a-=1;b+=1;}
    const YI=v=>iTop+(b-v)/(b-a)*indH;
    const gl=vals=>{for(const lv of vals){const y=YI(lv);c.strokeStyle='rgba(120,110,90,.3)';c.setLineDash([3,3]);c.beginPath();c.moveTo(padL,y);c.lineTo(W-padR,y);c.stroke();c.setLineDash([]);c.fillStyle=TX;c.textAlign='left';c.fillText(lv,W-padR+4,y);}};
    if(K.ind==='macd'){
      const z=YI(0);c.strokeStyle='rgba(120,110,90,.35)';c.beginPath();c.moveTo(padL,z);c.lineTo(W-padR,z);c.stroke();
      for(let i=st;i<K.n;i++){const v=K.macd.hist[i];c.fillStyle=v>=0?UP:DN;c.globalAlpha=.6;const y=YI(v);c.fillRect(X(i)-bw/2,Math.min(y,z),bw,Math.abs(y-z)||1);c.globalAlpha=1;}
      line(K.macd.dif,'#d9822b',YI,1.2);line(K.macd.dea,'#2f6fb5',YI,1.2);
      c.fillStyle=TX;c.textAlign='left';c.fillText('MACD(12,26,9)　橘＝DIF　藍＝DEA　柱＝OSC',padL+4,iTop+8);
    }else if(K.ind==='rsi'){
      gl([30,50,70]);line(K.rsi,'#7a4fa0',YI,1.3);c.fillStyle=TX;c.textAlign='left';c.fillText('RSI(14)　70 超買／30 超賣',padL+4,iTop+8);
    }else if(K.ind==='kd'){
      gl([20,50,80]);line(K.kd.K,'#d9822b',YI,1.2);line(K.kd.D,'#2f6fb5',YI,1.2);c.fillStyle=TX;c.textAlign='left';c.fillText('KD(9,3,3)　橘＝K　藍＝D',padL+4,iTop+8);
    }else if(K.ind==='wr'){
      gl([-20,-50,-80]);line(K.wr,'#7a4fa0',YI,1.3);c.fillStyle=TX;c.textAlign='left';c.fillText('威廉 %R(14)　-20 超買／-80 超賣',padL+4,iTop+8);
    }else if(K.ind==='bias'){
      const z=YI(0);c.strokeStyle='rgba(120,110,90,.35)';c.beginPath();c.moveTo(padL,z);c.lineTo(W-padR,z);c.stroke();
      line(K.bias,'#d9822b',YI,1.3);c.fillStyle=TX;c.textAlign='left';c.fillText('乖離率 BIAS(20)　偏離 20 日均線 %',padL+4,iTop+8);
    }else if(K.ind==='dmi'){
      gl([20,40]);line(K.adx.pdi,'#c23b22',YI,1.2);line(K.adx.ndi,'#2f6fb5',YI,1.2);line(K.adx.adx,'#d9822b',YI,1.5);c.fillStyle=TX;c.textAlign='left';c.fillText('DMI(14)　紅＝+DI　藍＝−DI　橘＝ADX',padL+4,iTop+8);
    }
  }
  c.fillStyle=TX;c.textAlign='left';
  const ay=H-axis/2+2;
  [0,.25,.5,.75,1].forEach(f=>{const i=Math.min(K.n-1,st+Math.round((cnt-1)*f));c.textAlign=f===0?'left':f===1?'right':'center';const dd=o.dates[i]||'';c.fillText(K.tf==='D'&&cnt<=130?dd.slice(5,10):dd.slice(2,7),X(i)+(f===0?-cw/2:f===1?cw/2:0),ay);});
  const h=K.hover>=0?K.hover:K.n-1,pc=h>0?o.closes[h-1]:o.opens[h],chv=o.closes[h]-pc,ch=pc?(chv/pc)*100:0;
  if(K.hover>=0){const x=X(h);c.strokeStyle='rgba(60,50,30,.45)';c.setLineDash([3,3]);c.beginPath();c.moveTo(x,top);c.lineTo(x,H-axis);c.stroke();c.setLineDash([]);}
  const f=v=>v==null?'—':(v>=100?v.toFixed(1):v.toFixed(2)),sg=chv>=0?'+':'';
  const amp=pc?((o.highs[h]-o.lows[h])/pc*100).toFixed(2):'—',vv=o.volumes[h]==null?null:+o.volumes[h],vm=K.vma[1][h-1]||K.vma[1][h];
  let indTxt='';
  if(K.ind==='macd')indTxt=`　DIF ${f(K.macd.dif[h])}　DEA ${f(K.macd.dea[h])}　OSC ${f(K.macd.hist[h])}`;
  else if(K.ind==='rsi')indTxt=`　RSI ${f(K.rsi[h])}`;
  else if(K.ind==='kd')indTxt=`　K ${f(K.kd.K[h])}　D ${f(K.kd.D[h])}`;
  else if(K.ind==='wr')indTxt=`　%R ${f(K.wr[h])}`;
  else if(K.ind==='bias')indTxt=`　BIAS ${f(K.bias[h])}%`;
  else if(K.ind==='dmi')indTxt=`　+DI ${f(K.adx.pdi[h])}　−DI ${f(K.adx.ndi[h])}　ADX ${f(K.adx.adx[h])}`;
  if(K.bbOn&&K.bb)indTxt+=`　BB上 ${f(K.bb.up[h])}　中 ${f(K.bb.mid[h])}　下 ${f(K.bb.lo[h])}`;
  document.getElementById('kl-info').innerHTML=`<b>${(o.dates[h]||'').slice(0,10)}</b>（${KL_TFN[K.tf]}K）　開 ${f(o.opens[h])}　高 ${f(o.highs[h])}　低 ${f(o.lows[h])}　收 <b>${f(o.closes[h])}</b>　<span style="color:${chv>=0?UP:DN}">${sg}${chv.toFixed(2)}（${sg}${ch.toFixed(2)}%）</span>　振幅 ${amp}%　量 ${vv==null?'—':Math.round(vv).toLocaleString()+'張'}${vv!=null&&vm?`（均量20 的 ${(vv/vm).toFixed(2)} 倍）`:''}<br>${K.ma.map((m,i)=>`<span style="color:${cols[i]}">MA${KL_MA[K.tf][i]} ${f(m[h])}</span>`).join('　')}${indTxt}`;
}
window.addEventListener('resize',()=>{if(document.getElementById('kl-cv'))klDraw();});

function revStatusHtml(st){
  if(!st||st.error)return '';
  const e=fmtMinguoYM(st.expected_period),t=st.fetched_at?toTaipeiStr(new Date(st.fetched_at*1000).toISOString()):'—';
  const prog=st.n_total?`（全市場 ${st.n_expected}／${st.n_total} 檔已有 ${e}）`:'';
  const msg=st.is_latest?`<span style="color:var(--up)">✓ 已是最新一期（${e}）</span>`:`<span style="color:var(--warn)">尚未取得 ${e} 營收</span>${st.in_window?`：公司須於 ${st.deadline} 公布，系統公告期內每 10 分鐘自動更新${prog}`:''}`;
  return `<div class="kv"><span>營收新鮮度</span><span>${msg}　<button class="btn own-only" style="padding:2px 8px;font-size:11px" onclick="revRefresh(this)">立即更新營收</button></span></div><div style="font-size:10.5px;color:var(--t3)">來源：證交所／櫃買 OpenAPI，尚未更新時以公開資訊觀測站補上；資料取得時間 ${t}</div>`;
}
async function revRefresh(btn){
  btn.disabled=true;btn.textContent='更新中…';
  try{const r=await fetch('/api/revenue/refresh',{method:'POST',headers:{'X-TS':'1'}});const j=await r.json();toast(j.ok?`已更新，${j.changed} 檔有新一期營收`:(j.error||'更新失敗'));if(j.ok)fetchInstrument();}catch(e){toast('更新失敗');}
  btn.disabled=false;btn.textContent='立即更新營收';
}
/* 2026-10-08 個股研究補強：區間績效、三大法人近 20 日、融資融券 */
// 2026-10-11：個股研究延伸區塊——公司概況、技術指標解讀、籌碼結構（外資持股／集保大戶）、
// 賣空分析。全部優雅降級：對應資料缺就整塊不顯示（抓不到就不放空區塊）。
function _ciToneC(t){return t==='up'?'var(--up)':t==='down'?'var(--down)':t==='warn'?'var(--warn,#e0a63c)':'var(--t2)';}
function _companyProfileHtml(d){
  const CP=d.company_profile;if(!CP)return '';
  const cap=CP.capital?(CP.capital>=1e8?(CP.capital/1e8).toFixed(1)+' 億元':_fmtN(CP.capital,0)+' 元'):'';
  const kv=(l,v)=>v?`<div class="kv"><span>${l}</span><span>${safe(v)}</span></div>`:'';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">公司概況</div></div>
  <div class="panel card"><div class="panel-body">
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:0 26px">
      ${kv('董事長',CP.chairman)}${kv('總經理',CP.ceo)}${kv('發言人',CP.spokesman)}
      ${kv('成立日期',CP.established)}${kv('上市／上櫃日',CP.listed)}${kv('實收資本額',cap)}
    </div>
    ${CP.business?`<div style="font-size:12px;color:var(--t2);margin-top:8px;line-height:1.6"><b style="color:var(--t3)">主要業務</b>　${safe(CP.business)}</div>`:''}
    ${CP.website?`<div style="font-size:11px;margin-top:6px"><a class="lnk" href="${escH(safeU(CP.website))}" target="_blank" rel="noopener">公司官網 →</a></div>`:''}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所／櫃買中心 上市櫃公司基本資料（每日更新）</div>
  </div></div>`;
}
function _indicatorReadingHtml(d){
  const IR=d.indicator_reading;if(!IR||!IR.items||!IR.items.length)return '';
  const dot=t=>`<span style="color:${_ciToneC(t)}">${t==='up'?'▲':t==='down'?'▼':t==='warn'?'⚠':'•'}</span>`;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">技術指標解讀</div></div>
  <div class="panel card"><div class="panel-body">
    <div class="note-box" style="border-left-color:${_ciToneC(IR.overall.tone)};margin-bottom:10px"><b style="color:${_ciToneC(IR.overall.tone)}">總評</b>　${safe(IR.overall.text)}</div>
    ${IR.items.map(it=>`<div class="kv" style="align-items:flex-start"><span style="flex:0 0 108px">${dot(it.tone)} ${safe(it.label)}</span><span style="color:var(--t2);font-weight:400;text-align:left;flex:1;margin-left:12px">${safe(it.reading)}</span></div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">解讀由系統依本頁技術指標（與掃描同一套 indicators.py）自動生成，僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
function _ownershipHtml(d){
  // 只顯示「真的有資料」的項目；完全沒有就整塊不顯示（不留空白「—」卡片）。
  const FH=d.foreign_holding,DP=d.dispersion,BD=d.board_holding;
  const cards=[];
  if(FH&&FH.ratio!=null)cards.push(['外資及陸資持股比率',FH.ratio+'%',(FH.date?String(FH.date).replace(/^(\d{4})(\d{2})(\d{2})$/,'$2/$3')+' ':'')+(FH.ceiling!=null?'投資上限 '+FH.ceiling+'%':'')+(FH.stale?'（沿用前次資料）':'')]);
  if(BD&&BD.ratio!=null)cards.push(['董監事持股比率',BD.ratio+'%',BD.pledge_pct!=null?'設質 '+BD.pledge_pct+'%':'內部人']);
  if(DP&&DP.big_pct!=null)cards.push(['集保大戶持股（≥400 張）',DP.big_pct+'%',(DP.date?DP.date+' 集保':'')+(DP.stale?'（沿用前次資料）':'')]);
  if(DP&&DP.small_pct!=null)cards.push(['散戶持股（≤10 張）',DP.small_pct+'%',DP.holders?_fmtN(DP.holders,0)+' 股東人數':'']);
  if(!cards.length)return '';
  const cols=cards.length;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">籌碼結構</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">
    ${cards.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">外資持股：${FH&&FH.market==='OTC'?'櫃買中心外資及陸資持股統計':FH&&FH.source==='finmind'?'證交所外資持股統計（經 FinMind 取得）':'證交所外資持股統計'}。董監持股：證交所／櫃買中心內部人持股申報，董事＋獨立董事＋監察人本人持股加總 ÷ 已發行股數（每月）。大戶／散戶：集保股權分散表（每週；大戶＝≥400 張級距合計）。僅供研究參考，不構成投資建議。</div>`;
}
function _analystHtml(d){
  // 法人目標價與評等（Yahoo 分析師共識）。無覆蓋就整塊不顯示（不留空殼、不編造）。
  const A=d.analyst_consensus;if(!A||A.target_mean==null)return '';
  const cur=A.current,up=(cur&&A.target_mean)?((A.target_mean-cur)/cur*100):null;
  const kpis=[['目標均價',_fmtN(A.target_mean,1),(A.n_analysts?A.n_analysts+' 位分析師':'')]];
  if(A.target_high!=null&&A.target_low!=null)kpis.push(['目標區間',_fmtN(A.target_low,1)+'–'+_fmtN(A.target_high,1),'']);
  if(A.rating_zh||A.rating_mean!=null)kpis.push(['綜合評等',safe(A.rating_zh||'—'),A.rating_mean!=null?'均值 '+A.rating_mean+'（1買–5賣）':'']);
  if(up!=null)kpis.push(['距現價',_sg(+up.toFixed(1))+'%',cur!=null?'現價 '+_fmtN(cur,1):'']);
  const cols=kpis.length;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">法人目標價與評等</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">
    ${kpis.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：${safe(A.source)}（彙整分析師估計；台股僅部分個股有覆蓋，無覆蓋即不顯示）。僅供研究參考，不構成投資建議。</div>`;
}
function _efficiencyHtml(d){
  // 經營效率天數（FinMind 官方財報，TTM）。必要科目不齊就整塊不顯示。
  const E=d.efficiency_days;if(!E||E.ccc==null)return '';
  const kpis=[['存貨週轉天數',_fmtN(E.dio,1)+' 天',''],['應收週轉天數',_fmtN(E.dso,1)+' 天',''],
              ['應付週轉天數',_fmtN(E.dpo,1)+' 天',''],['現金轉換循環',_fmtN(E.ccc,1)+' 天',E.period||'']];
  return `<div class="sec-label"><div class="bar"></div><div class="tx">經營效率天數</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr))">
    ${kpis.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(E.source)}；資料截至 ${safe(E.as_of||'')}。現金轉換循環＝存貨＋應收−應付，天數越短周轉越快。僅供研究參考。</div>`;
}
function _shortAnalysisHtml(d){
  const M=d.margin,SH=(d.flags||{}).short;if(!M&&!SH)return '';
  const parts=[];
  if(M&&M.short_balance!=null)parts.push(`融券餘額 ${_fmtN(M.short_balance,0)} 張`+(M.short_balance_chg!=null?`（較前日 ${_sg(M.short_balance_chg)}）`:''));
  if(SH&&SH.sbl_short_lots!=null)parts.push(`借券賣出 ${_fmtN(SH.sbl_short_lots,0)} 張`+(SH.sbl_short_chg_lots!=null?`（${SH.chg_days} 日 ${_sg(SH.sbl_short_chg_lots)}）`:''));
  const ratio=(M&&M.margin_balance>0&&M.short_balance!=null)?(M.short_balance/M.margin_balance*100):null;
  const sVd=SH&&SH.short_vs_volume_days;
  let read,tone;
  if(sVd!=null&&sVd>=3){read=`空單餘額約為當日成交量的 ${sVd} 倍，水位偏高：看空力道強，但一旦回補／軋空可能快速助漲，雙面刃。`;tone='warn';}
  else if(ratio!=null&&ratio>30){read=`券資比偏高（${ratio.toFixed(1)}%），籌碼面對多方較不利，留意融券回補與軋空風險。`;tone='warn';}
  else if(!parts.length){read='暫無融券／借券資料（部分個股或上櫃股未涵蓋）。';tone='neutral';}
  else{read='融券與借券水位不高，空方壓力有限。';tone='neutral';}
  return `<div class="sec-label"><div class="bar"></div><div class="tx">賣空數據分析（融券＋借券）</div></div>
  <div class="panel card"><div class="panel-body">
    <div style="font-size:12.5px;color:var(--t2);line-height:1.7">${parts.join('；')||'—'}${ratio!=null?`；券資比 ${ratio.toFixed(1)}%`:''}。</div>
    <div class="note-box" style="margin-top:8px;border-left-color:${_ciToneC(tone)}">${read}</div>
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所融資融券餘額（MI_MARGN）、借券賣出餘額（TWT93U）、當日沖銷交易（TWTB4U）。空單「倍數」＝空單餘額 ÷ 當日成交量。</div>
  </div></div>`;
}
function instExtraHtml(d){
  let h='';h+=_companyProfileHtml(d);const L=d.ohlcv_long&&d.ohlcv_long.closes&&d.ohlcv_long.closes.length?d.ohlcv_long:d.ohlcv;
  const fmtPct=v=>v==null||!isFinite(v)?'—':`<span style="color:${clr(v)}">${v>0?'+':''}${v.toFixed(2)}%</span>`;
  const lots=v=>v==null?'—':`<span style="color:${_col(v)}">${_sg(v)}</span>`;
  if(L&&L.closes&&L.closes.length>5){
    // 只用同一條 K 線序列（還原價）計算，避免把未還原的即時價跟還原歷史混算；長歷史少了今天那根時，用一年日線補上同一根
    const c=L.closes.slice(),dts=(L.dates||[]).slice(),o1=d.ohlcv;
    if(o1&&o1.dates&&o1.dates.length&&dts.length&&o1.dates[o1.dates.length-1]>dts[dts.length-1]){c.push(o1.closes[o1.closes.length-1]);dts.push(o1.dates[o1.dates.length-1]);}
    const last=c[c.length-1];
    const n=c.length,ret=k=>n>k?(last/c[n-1-k]-1)*100:null;
    const y=String((d.info&&d.info.quote_date)||dts[dts.length-1]||'').slice(0,4);let ytd=null;
    for(let i=0;i<dts.length;i++){if(String(dts[i]).slice(0,4)===y){ytd=i>0?(last/c[i-1]-1)*100:null;break;}}
    const w=c.slice(-240),hi=Math.max(...w),lo=Math.min(...w);
    const v=(L.volumes||[]).slice(-20),av=v.length===20&&v.every(x=>x!=null&&isFinite(x)&&x>=0)?v.reduce((a,b)=>a+(+b),0)/20:null;   /* 20 日都有量才算（真零量計入、缺量就留空；Codex 第 9 輪） */
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">區間績效與價格位置</div></div>
    <div class="hero-row inst-perf" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="kpi" style="border-left:none"><div class="kpi-label">近 1 週／1 月</div><div class="kpi-val" style="font-size:17px">${fmtPct(ret(5))}　${fmtPct(ret(20))}</div></div>
      <div class="kpi"><div class="kpi-label">近 3 月／今年以來</div><div class="kpi-val" style="font-size:17px">${fmtPct(ret(60))}　${fmtPct(ytd)}</div></div>
      <div class="kpi"><div class="kpi-label">52 週高／低</div><div class="kpi-val" style="font-size:17px">${_fmtN(hi,2)}／${_fmtN(lo,2)}</div><div class="kpi-sub">距高點 ${fmtPct((last/hi-1)*100)}</div></div>
      <div class="kpi"><div class="kpi-label">20 日均量</div><div class="kpi-val" style="font-size:17px">${av==null?'—':_fmtN(av,0)}</div><div class="kpi-sub">張</div></div>
    </div>`;
  }
  const I=d.inst;
  if(I&&I.days&&I.days.length){
    const st=k=>{const v=I.streak[k]||0;return v?`<span style="color:${_col(v)}">連${v>0?'買':'賣'} ${Math.abs(v)} 日</span>`:'—';};
    const late=I.days[0].date<I.latest_market_date?`<div style="font-size:11px;color:var(--warn);margin-top:6px">⚠ ${safe(I.latest_market_date)} 這天沒有這檔的資料</div>`:'';
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">三大法人買賣超（近 ${I.days.length} 日）</div></div>
    <div class="panel card"><div class="panel-body">
      <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:10px">
        <div class="kpi" style="border-left:none"><div class="kpi-label">外資 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.foreign)}／${lots(I.sum20.foreign)}</div><div class="kpi-sub">${st('foreign')}</div></div>
        <div class="kpi"><div class="kpi-label">投信 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.trust)}／${lots(I.sum20.trust)}</div><div class="kpi-sub">${st('trust')}</div></div>
        <div class="kpi"><div class="kpi-label">自營商 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.dealer)}／${lots(I.sum20.dealer)}</div></div>
        <div class="kpi"><div class="kpi-label">合計 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.total)}／${lots(I.sum20.total)}</div></div>
      </div>
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>日期</th><th style="text-align:right">外資</th><th style="text-align:right">投信</th><th style="text-align:right">自營商</th><th style="text-align:right">合計</th></tr></thead><tbody>
      ${I.days.slice(0,10).map(x=>`<tr><td>${safe(x.date)}</td><td style="text-align:right">${lots(x.foreign)}</td><td style="text-align:right">${lots(x.trust)}</td><td style="text-align:right">${lots(x.dealer)}</td><td style="text-align:right">${lots(x.total)}</td></tr>`).join('')}
      </tbody></table></div>${late}
      <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(I.source)}</div>
    </div></div>`;
  }else if((d.ticker||'').includes('.TWO')){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">三大法人買賣超</div></div><div class="panel card"><div class="panel-body"><div class="empty">暫時取不到這檔的三大法人逐日資料（上市來源為證交所 T86；上櫃與備援來源為 FinMind，需啟用且該檔有資料時才顯示）</div></div></div>`;
  }
  // 2026-10-16：全體法人資金流向改只放在「總覽」頁，個股研究頁不再重複顯示（使用者要求）。
  const P=d.peers;
  if(P&&P.rows&&P.rows.length>1){
    const n2=v=>v==null?'—':_fmtN(v,2);
    // 同業定位：本檔在整個產業中的相對排名（本益比越前面＝越便宜、殖利率越前面＝越高），母體 n 標清楚
    const posChip=(label,self,unit,rk,med,hint)=>{
      if(self==null||!rk)return '';
      const pct=Math.round(rk[0]/rk[1]*100);
      return `<div class="peer-pos"><div class="pp-k">${label}</div><div class="pp-v">${n2(self)}${unit}</div>`
        +`<div class="pp-r">同業第 <b>${rk[0]}</b>/${rk[1]}（前 ${pct}%，${hint}）</div>`
        +`<div class="pp-m">中位數 ${med==null?'—':n2(med)+unit}</div></div>`;
    };
    const posHtml=[posChip('本益比',P.self_pe,'',P.rank_by_pe,P.median_pe,'越前面越便宜'),
                   posChip('殖利率',P.self_yield,'%',P.rank_by_yield,P.median_yield,'越前面越高')].filter(Boolean).join('');
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">同產業比較（${safe(P.sector)}，共 ${P.n} 檔）</div></div>
    <div class="panel card"><div class="panel-body">
      <div style="font-size:12.5px;color:var(--t2);margin-bottom:8px">產業平均漲跌 ${P.avg_change_pct==null?'—':fmtPct(P.avg_change_pct)}${P.rank_by_change?`；本檔今日漲跌排第 <b>${P.rank_by_change}</b> / ${P.n_change||P.n}`:''}</div>
      ${posHtml?`<div class="peer-posrow">${posHtml}</div>`:''}
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>股票</th><th style="text-align:right">股價</th><th style="text-align:right">漲跌</th><th style="text-align:right">成交金額(億)</th><th style="text-align:right">本益比</th><th style="text-align:right">殖利率</th><th style="text-align:right">淨值比</th></tr></thead><tbody>
      ${P.rows.map(x=>`<tr style="${x.self?'background:var(--accent-soft,rgba(37,99,235,.08));font-weight:600':''}"><td><a href="#" onclick="document.getElementById('inst-ticker').value='${escH(x.code)}';fetchInstrument();return false" style="color:inherit">${safe(x.name)} <span style="color:var(--t3)">${safe(x.code)}</span></a></td><td style="text-align:right">${n2(x.close)}</td><td style="text-align:right">${x.change_pct==null?'—':fmtPct(x.change_pct)}</td><td style="text-align:right">${n2(x.value_yi)}</td><td style="text-align:right">${x.pe?n2(x.pe):'—'}</td><td style="text-align:right">${x.yield_pct==null?'—':+x.yield_pct===0?'0%（未配息）':n2(x.yield_pct)+'%'}</td><td style="text-align:right">${n2(x.pb)}</td></tr>`).join('')}
      </tbody></table></div>
      <div style="font-size:11px;color:var(--t3);margin-top:6px">同產業依成交金額取前 8 名；本益比／殖利率／淨值比來源：證交所個股本益比、殖利率及股價淨值比（BWIBBU_ALL）、櫃買中心本益比分析（每日收盤後更新，虧損公司本益比顯示「—」）</div>
    </div></div>`;
  }
  const X=d.ex_dividend||[];
  if(X.length){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">近期除權息（未來 60 天）</div></div>
    <div class="panel card"><div class="panel-body">${X.map(x=>`<div class="kv"><span>${safe(x.date)}</span><span>${safe(x.type||'除權息')}${x.cash?`　現金股利 ${safe(x.cash)}`:''}</span></div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所 TWT48U／櫃買中心除權息預告</div></div></div>`;
  }
  const M=d.margin;
  if(M){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">融資融券</div></div>
    <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="kpi" style="border-left:none"><div class="kpi-label">融資餘額</div><div class="kpi-val" style="font-size:17px">${M.margin_balance==null?'—':_fmtN(M.margin_balance,0)}</div><div class="kpi-sub">張${M.margin_quota?`，使用率 ${(M.margin_balance/M.margin_quota*100).toFixed(1)}%`:''}</div></div>
      <div class="kpi"><div class="kpi-label">融券餘額</div><div class="kpi-val" style="font-size:17px">${M.short_balance==null?'—':_fmtN(M.short_balance,0)}</div><div class="kpi-sub">較前日 ${M.short_balance_chg==null?'—':_sg(M.short_balance_chg)} 張</div></div>
      <div class="kpi"><div class="kpi-label">券資比</div><div class="kpi-val" style="font-size:17px">${(M.margin_balance>0&&M.short_balance!=null)?(M.short_balance/M.margin_balance*100).toFixed(1)+'%':'—'}</div></div>
      <div class="kpi"><div class="kpi-label">資券互抵</div><div class="kpi-val" style="font-size:17px">${M.offsetting==null?'—':_fmtN(M.offsetting,0)}</div><div class="kpi-sub">張</div></div>
    </div><div style="font-size:11px;color:var(--t3);margin-top:6px">來源：${M.source==='tpex_openapi'?'櫃買中心 OpenAPI':'證交所融資融券餘額（MI_MARGN）'}（每日收盤後更新）</div>`;
  }
  h+=_analystHtml(d);
  h+=_shortAnalysisHtml(d);
  h+=_ownershipHtml(d);
  h+=_efficiencyHtml(d);
  h+=_finChartHtml(d);
  h+=_indicatorReadingHtml(d);
  h+=_newsHtml(d);
  return h;
}
// 全體法人資金流向（上市整體）——非個股，載入後填入指定容器（預設 #mkt-inst-flow）。
async function loadMarketInstFlow(targetId){
  const el=document.getElementById(targetId||'mkt-inst-flow');if(!el)return;
  try{
    const d=await(await fetch('/api/market/inst-flow',{cache:'no-store'})).json();
    if(d.error||!d.days||!d.days.length){el.innerHTML='<div class="empty">尚未累積足夠的全市場三大法人資料（系統每日收盤後累積，約需 1 個交易日起）</div>';return;}
    const H=d.headline||{},lots=v=>v==null?'—':`<span style="color:${_col(v)}">${_sg(v)}</span>`;
    const AMT=(d.foreign_amount&&d.foreign_amount.amounts)||{},amtDate=d.foreign_amount&&d.foreign_amount.date;
    // 每個法人：張數（今日＋5/20日累計）與官方金額（億）並列，一眼看懂規模
    const yiLine=v=>v==null?'<div class="kpi-sub" style="margin-top:3px;color:var(--t3)">金額 —</div>':`<div class="kpi-sub" style="margin-top:3px">金額 <b style="color:${_col(v)}">${_sg(v/1e8,1)} 億</b></div>`;
    const leg=(lab,o,amtV,first)=>`<div class="kpi"${first?' style="border-left:none"':''}><div class="kpi-label">${lab}</div><div class="kpi-val" style="font-size:15px">${lots((o||{}).d1)} <small style="font-size:11px;color:var(--t3)">張</small></div><div class="kpi-sub">5日 ${lots((o||{}).sum5)}／20日 ${lots((o||{}).sum20)} 張</div>${yiLine(amtV)}</div>`;
    // 趨勢條：近 20 個交易日「三大法人合計」淨買賣超（張）。紅買超、綠賣超。
    const recent=d.days.slice(0,20).reverse();
    const mx=Math.max(1,...recent.map(x=>Math.abs(x.total)));
    const bars=recent.map(x=>{if(x.total==null)return `<div class="mif-col" title="${safe(x.date)}｜當日資料未齊，不計"><div class="mif-bar" style="height:3px;background:var(--line)"></div></div>`;
      const hpx=Math.max(3,Math.round(Math.abs(x.total)/mx*62));const up=x.total>=0;
      return `<div class="mif-col" title="${x.date}｜合計 ${_sg(x.total)} 張"><div class="mif-bar" style="height:${hpx}px;background:${up?'var(--up)':'var(--down)'}"></div></div>`;}).join('');
    // 金額說明：張數＝全市場 T86 加總（逐日累計）；金額＝官方 BFI82U 最新一日買賣差額（同為官方、非估算）
    const amtNote=amtDate?`；上方「金額」為官方 BFI82U（${safe(amtDate)}）最新一日三大法人買賣差額（同為官方、非估算；張數為 T86 全市場加總、可逐日累計，金額目前僅提供官方最新一日）`:'';
    el.innerHTML=`
      <div style="font-size:12px;color:var(--t2);margin-bottom:8px">全市場（上市）三大法人逐日淨買賣超加總，最新 ${safe(d.latest_date)}，單位：張（買超為正）。此為「整體市場」資金流向，非本檔個股。</div>
      <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:10px">
        ${leg('外資',H.foreign,AMT.foreign,true)}${leg('投信',H.trust,AMT.trust)}${leg('自營商',H.dealer,AMT.dealer)}${leg('三大法人合計',H.total,AMT.total)}
      </div>
      <div class="mif-chart" style="display:flex;align-items:flex-end;gap:3px;height:72px;padding:4px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line);margin-bottom:8px">${bars}</div>
      <div style="font-size:11px;color:var(--t3);margin-bottom:8px">近 ${recent.length} 個交易日「三大法人合計」淨買賣超（張）；<span style="color:var(--up)">買超</span>為正、<span style="color:var(--down)">賣超</span>為負（顏色同全站漲跌色）。</div>
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>日期</th><th style="text-align:right">外資</th><th style="text-align:right">投信</th><th style="text-align:right">自營商</th><th style="text-align:right">合計</th></tr></thead><tbody>
      ${d.days.slice(0,10).map(x=>`<tr><td>${safe(x.date)}${x.partial?' <span style="font-size:11px;color:var(--t3)">資料未齊</span>':''}</td><td style="text-align:right">${lots(x.foreign)}</td><td style="text-align:right">${lots(x.trust)}</td><td style="text-align:right">${lots(x.dealer)}</td><td style="text-align:right">${lots(x.total)}</td></tr>`).join('')}
      </tbody></table></div>
      <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(d.source)}${amtNote}</div>
      <div id="${(targetId||'mkt-inst-flow')}-sec"></div>`;
    try{ await loadInstFlowSectors((targetId||'mkt-inst-flow')+'-sec'); }catch(e){}
  }catch(e){el.innerHTML='<div class="empty">載入失敗，稍後重試</div>';}
}
// 法人資金流向板塊圖：三大法人（以外資為主力）近數日淨買賣超，依產業板塊加總，
// 一張圖看錢流進／流出哪些板塊。紅＝買超（流入）、綠＝賣超（流出）。
async function loadInstFlowSectors(targetId){
  const el=document.getElementById(targetId);if(!el)return;
  try{
    const d=await(await fetch('/api/market/inst-flow-sectors?days=5',{cache:'no-store'})).json();
    const S=(d&&d.sectors)||[];
    if(d.error||!S.length){el.innerHTML='';return;}
    const mx=Math.max(1,...S.map(x=>Math.abs(x.foreign)));
    const rows=S.map(x=>{
      const w=Math.round(Math.abs(x.foreign)/mx*50),up=x.foreign>=0;
      const bar=`<span style="position:absolute;top:3px;bottom:3px;${up?`left:50%;width:${w}%`:`right:50%;width:${w}%`};background:${up?'var(--up)':'var(--down)'};border-radius:2px"></span>`;
      return `<div style="display:flex;align-items:center;gap:8px;margin:3px 0">
        <div style="flex:0 0 clamp(88px,28vw,120px);font-size:12px;line-height:1.25;text-align:right;overflow-wrap:anywhere" title="${safe(x.sector)}（${x.n} 檔）">${safe(x.sector)}</div>
        <div style="flex:1;position:relative;height:18px;background:rgba(127,127,127,.08);border-radius:2px"><span style="position:absolute;left:50%;top:0;bottom:0;border-left:1px dashed var(--line)"></span>${bar}</div>
        <div style="flex:0 0 72px;text-align:right;font-size:12px;font-variant-numeric:tabular-nums;color:${_col(x.foreign)}">${_sg(x.foreign)}</div>
      </div>`;}).join('');
    el.innerHTML=`<div class="sec-label" style="margin-top:14px"><div class="bar"></div><div class="tx">三大法人資金流向板塊（近 ${d.days} 日）</div></div>
      <div class="panel card"><div class="panel-body">
      <div style="font-size:12px;color:var(--t2);margin-bottom:8px">外資近 ${d.days} 個交易日對各產業板塊的淨買賣超（張），由大到小排序；<span style="color:var(--up)">紅＝買超（資金流入）</span>、<span style="color:var(--down)">綠＝賣超（流出）</span>。中線為零。</div>
      ${rows}
      <div style="overflow-x:auto;margin-top:10px"><table class="tbl"><thead><tr><th>板塊</th><th style="text-align:right">外資</th><th style="text-align:right">投信</th><th style="text-align:right">自營商</th><th style="text-align:right">合計</th><th style="text-align:right">檔數</th></tr></thead><tbody>
      ${S.map(x=>`<tr><td>${safe(x.sector)}</td><td style="text-align:right;color:${_col(x.foreign)}">${_sg(x.foreign)}</td><td style="text-align:right;color:${_col(x.trust)}">${_sg(x.trust)}</td><td style="text-align:right;color:${_col(x.dealer)}">${_sg(x.dealer)}</td><td style="text-align:right;color:${_col(x.total)}">${_sg(x.total)}</td><td style="text-align:right;color:var(--t3)">${x.n}</td></tr>`).join('')}
      </tbody></table></div>
      <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(d.source)}</div>
      </div></div>`;
  }catch(e){el.innerHTML='';}
}
function _newsHtml(d){
  const N=d.news_items;if(!N||!N.length)return '';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">相關新聞</div></div>
  <div class="panel card"><div class="panel-body">
    ${N.map(x=>`<div class="kv" style="align-items:flex-start;gap:12px">
      <span style="flex:0 0 82px;color:var(--t3);font-variant-numeric:tabular-nums">${safe(x.date)}</span>
      <span style="flex:1;text-align:left;font-weight:400">${x.link?`<a class="lnk" href="${escH(safeU(x.link))}" target="_blank" rel="noopener">${safe(x.title)}</a>`:safe(x.title)}${x.source?` <small style="color:var(--t3)">${safe(x.source)}</small>`:''}</span>
    </div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：FinMind 新聞彙整（需啟用 FinMind）；僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
// 2026-10-11 財務指標圖：月營收年增率（近 24 月）＋季毛利率／營業利益率（近 12 季），資料取自 DB 已累積歷史。
// 財務指標頁籤定義（有資料才顯示）。FinMind（選用）補齊 EPS／ROE／ROA／淨利率等完整季度歷史。
// 只保留本系統自官方 TWSE 資料驗證過的指標（月營收年增率＝MOPS 官方年增；毛利率／營益率＝自綜合損益表推算）。
// FinMind 衍生比率在欄位確認無誤前不顯示，避免錯誤數字。
const _FIN_TABS=[
  {key:'revyoy',label:'月營收年增率',kind:'bar',unit:'%'},
  {key:'gross',label:'毛利率',kind:'line',unit:'%'},
  {key:'op',label:'營業利益率',kind:'line',unit:'%'},
];
function _finRows(d,key){
  const F=(d&&d.fin_series)||{};
  if(key==='revyoy')return (F.revenue||[]).map(x=>({period:x.period,value:x.yoy_pct})).filter(x=>x.value!=null);
  if(key==='gross')return (F.margin||[]).map(x=>({period:x.period,value:x.gross_margin_pct})).filter(x=>x.value!=null);
  if(key==='op')return (F.margin||[]).map(x=>({period:x.period,value:x.operating_margin_pct})).filter(x=>x.value!=null);
  return [];
}
function _finAvail(d){return _FIN_TABS.filter(t=>(_finRows(d,t.key)||[]).some(r=>r.value!=null));}
function _finChartHtml(d){
  const tabs=_finAvail(d);if(!tabs.length)return '';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">財務指標</div></div>
  <div class="panel card"><div class="panel-body">
    <div class="tabs" id="fin-tabs">
      ${tabs.map((t,i)=>`<button class="${i===0?'on':''}" onclick="finTab('${t.key}',this)">${t.label}</button>`).join('')}
    </div>
    <div class="kl-info" id="fin-info" style="padding:2px 2px 6px">移動游標查看每期數值</div>
    <div style="height:240px;margin-top:4px"><canvas id="fin-cv"></canvas></div>
    <div style="font-size:11px;color:var(--t3);margin-top:8px">月營收年增率：公開資訊觀測站月營收「去年同月增減%」（紅＝正、綠＝負）。毛利率／營業利益率：自官方綜合損益表（季報）推算單季、系統逐期累積。僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
// 以原生 canvas 繪製（與 K 線同手法，不依賴外部 CDN，離線也能顯示）。
let _finD=null,_finMetric='revyoy',_finHover=-1;
function _finSeries(m){
  const meta=_FIN_TABS.find(t=>t.key===m)||{kind:'line',unit:'%',label:m};
  const rows=_finRows(_finD,m)||[];
  return {labels:rows.map(x=>x.period),data:rows.map(x=>x.value),kind:meta.kind,name:meta.label,unit:meta.unit};
}
function finChartInit(d){
  _finD=d;const av=_finAvail(d);_finMetric=av.length?av[0].key:'revyoy';_finHover=-1;
  const cv=document.getElementById('fin-cv');
  if(cv){const mv=e=>{const r=cv.getBoundingClientRect();finHover(((e.touches?e.touches[0].clientX:e.clientX)-r.left)/r.width);};
    cv.addEventListener('mousemove',mv);cv.addEventListener('touchmove',mv,{passive:true});cv.addEventListener('touchstart',mv,{passive:true});
    cv.addEventListener('mouseleave',()=>{_finHover=-1;finChartDraw(_finMetric);});}
  finChartDraw(_finMetric);
}
function finTab(m,btn){if(!_finD)return;_finMetric=m;_finHover=-1;document.querySelectorAll('#fin-tabs button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');finChartDraw(m);}
function finHover(fx){const s=_finSeries(_finMetric);if(!s.data.length)return;_finHover=Math.max(0,Math.min(s.data.length-1,Math.floor(fx*s.data.length)));finChartDraw(_finMetric);}
function finChartDraw(m){
  const cv=document.getElementById('fin-cv');if(!cv||!_finD)return;
  const s=_finSeries(m),n=s.data.length;
  const cs=getComputedStyle(document.documentElement);
  const UP=cs.getPropertyValue('--up').trim()||'#e5484d',DN=cs.getPropertyValue('--down').trim()||'#16a34a',AC=cs.getPropertyValue('--accent').trim()||'#e0a63c',TX=cs.getPropertyValue('--t3').trim()||'#888',GR='rgba(120,110,90,.18)';
  const wrap=cv.parentElement,W=wrap.clientWidth,H=wrap.clientHeight||240,dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;cv.style.width=W+'px';cv.style.height=H+'px';
  const c=cv.getContext('2d');c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,W,H);c.font='10px sans-serif';c.textBaseline='middle';
  const info=document.getElementById('fin-info');
  if(!n){if(info)info.textContent='（尚無足夠歷史資料，系統逐期累積中）';return;}
  const padL=42,padR=8,padT=12,padB=26,plotW=W-padL-padR,plotH=H-padT-padB;
  const vals=s.data.filter(v=>v!=null&&isFinite(v));
  let mn=Math.min(...vals,0),mx=Math.max(...vals,0);if(mn===mx){mn-=1;mx+=1;}const padv=(mx-mn)*.08;mn-=padv;mx+=padv;
  const X=i=>padL+(i+.5)*plotW/n,Y=v=>padT+(mx-v)/(mx-mn)*plotH;
  c.strokeStyle=GR;c.fillStyle=TX;c.lineWidth=1;
  const U=s.unit||'%',dec=U==='元'?1:0;
  for(let g=0;g<=4;g++){const v=mn+(mx-mn)*g/4,y=Y(v);c.beginPath();c.moveTo(padL,y);c.lineTo(W-padR,y);c.stroke();c.textAlign='right';c.fillText(v.toFixed(dec)+(U==='%'?'%':''),padL-4,y);}
  const zy=Y(0);if(mn<0&&mx>0){c.strokeStyle='rgba(120,110,90,.45)';c.beginPath();c.moveTo(padL,zy);c.lineTo(W-padR,zy);c.stroke();}
  if(s.kind==='bar'){
    const bw=Math.max(2,Math.min(22,plotW/n*.64));
    for(let i=0;i<n;i++){const v=s.data[i];if(v==null)continue;const x=X(i),y=Y(v);c.fillStyle=v>=0?UP:DN;c.globalAlpha=(_finHover<0||_finHover===i)?.9:.5;c.fillRect(x-bw/2,Math.min(y,zy),bw,Math.abs(y-zy)||1);c.globalAlpha=1;}
  }else{
    c.strokeStyle=AC;c.lineWidth=2;c.beginPath();let on=false;for(let i=0;i<n;i++){const v=s.data[i];if(v==null){on=false;continue;}const x=X(i),y=Y(v);on?c.lineTo(x,y):c.moveTo(x,y);on=true;}c.stroke();
    c.fillStyle=AC;for(let i=0;i<n;i++){const v=s.data[i];if(v==null)continue;c.beginPath();c.arc(X(i),Y(v),(_finHover===i?3.5:2),0,7);c.fill();}
  }
  c.fillStyle=TX;c.textAlign='center';
  const step=Math.max(1,Math.ceil(n/7));
  for(let i=0;i<n;i++){if(i%step!==0&&i!==n-1)continue;const lab=String(s.labels[i]||'');c.fillText(lab.length>7?lab.slice(2):lab,X(i),H-padB/2+2);}
  if(_finHover>=0){const x=X(_finHover);c.strokeStyle='rgba(120,110,90,.5)';c.setLineDash([3,3]);c.beginPath();c.moveTo(x,padT);c.lineTo(x,H-padB);c.stroke();c.setLineDash([]);}
  const hi=_finHover>=0?_finHover:n-1,hv=s.data[hi];
  if(info)info.innerHTML=`<b>${safe(s.labels[hi]||'')}</b>　${safe(s.name)} <b style="color:${s.kind==='bar'?(hv>=0?UP:DN):AC}">${hv==null?'—':(hv>=0&&s.kind==='bar'?'+':'')+hv.toFixed(2)+(U==='%'?'%':' '+U)}</b>`;
}
// ★ 新增：2026-10-12——FinMind 補充資料（個股深度分析、大盤法人、台指期）。後端 finmind_data.py 自己做額度保護與快取，
// 取不到時沿用前次資料並標記 stale；這裡把「資料日期」「沿用前次」都明確顯示，不假裝是最新。
const fmE=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmN=(v,d=0)=>(v===null||v===undefined||v!==v)?'—':Number(v).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const fmS=(v,d=0)=>(v===null||v===undefined||v!==v)?'—':`<span style="color:${clr(v)}">${v>0?'+':''}${fmN(v,d)}</span>`;
const fmSP=(v,d=0)=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmS(n,d)+'%':'—';};
/* 比率（%）：只接受有限數字，其他一律「—」 */
const fmPct1=v=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmE(String(n))+'%':'—';};
const fmYi=v=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmN(n/1e8,1):'—';};   /* 空字串、非數字不會變成 0（Codex 第 7 輪 #16） */
const fmSec=t=>`<div class="sec-label"><div class="bar"></div><div class="tx">${t}</div></div>`;
const fmMiss=t=>`<div class="panel card"><div class="panel-body"><div class="empty">${t}：這項資料暫時取不到，稍後重新整理會再試</div></div></div>`;
function fmTbl(head,rows){return `<div class="panel card"><div style="overflow-x:auto"><table class="tbl"><thead><tr>${head.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>`;}
function fmKv(rows){return `<div class="panel card"><div class="panel-body">${rows.filter(Boolean).map(r=>`<div class="kv"><span>${r[0]}</span><span>${r[1]}</span></div>`).join('')}</div></div>`;}
function fmPos(x,label){if(!x)return null;
  if(x.pctile==null||x.min==null||x.max==null)return [label,`<span class="num">${fmN(x.cur,2)}</span>　<small style="color:var(--t3)">官方最新一期（沒有近一年區間）</small>`];   // #67 官方補位只有當期值
  const w=Math.max(2,Math.min(98,x.pctile));
  return [label,`<span class="num">${fmN(x.cur,2)}</span>　<small style="color:var(--t3)">近一年 ${fmN(x.min,1)}～${fmN(x.max,1)}，位置 ${x.pctile}%</small><div style="height:4px;background:var(--line2);border-radius:2px;margin-top:5px;position:relative"><i style="position:absolute;left:${w}%;top:-3px;width:3px;height:10px;background:var(--t1);border-radius:1px"></i></div>`];}
/* ───── 財務指標（單季）：手機優先版 ───── */
const _FI_G=[['profit','獲利能力',['eps','eps_ttm','gross','op','net','opex_ratio','roe','roa']],
  ['scale','成長與規模',['revenue','net_income','op_income']],
  ['cash','現金流',['ocf','fcf','ocf_ni']],
  ['bs','財務結構',['current_ratio','equity_ratio','debt_ratio']]];
const _FI_FLOW={eps:1,revenue:1,net_income:1,op_income:1,ocf:1,fcf:1};
const _FI_SUM_PCT={roe:1,roa:1};
const _FI_AVG={gross:1,op:1,net:1,opex_ratio:1,ocf_ni:1};
let _fmI={m:null,key:'eps',g:'profit'};
const _fmDefs={eps:'損益表單季每股盈餘（EPS）。',eps_ttm:'近四季單季 EPS 加總（需連續四季）。',revenue:'損益表單季營業收入。',net_income:'損益表單季稅後淨利（含非控制權益）。',op_income:'損益表單季營業利益。',
  gross:'毛利 ÷ 營業收入。',op:'營業利益 ÷ 營業收入。',net:'稅後淨利 ÷ 營業收入。',opex_ratio:'（毛利 − 營業利益）÷ 營業收入，即營業費用率。',
  roe:'單季歸屬母公司淨利 ÷ 期末歸屬母公司權益（單季數，未年化；近四季相加約等於年度 ROE）。',roa:'單季稅後淨利 ÷ 期末資產總額（單季數，未年化）。',
  ocf:'營業活動現金流；現金流量表為年度累計，已相減還原為單季。',fcf:'營業活動現金流 − 購置不動產廠房及設備；現金流量表為年度累計，已相減還原為單季。',ocf_ni:'單季營業現金流 ÷ 稅後淨利；僅在淨利為正時計算。',
  current_ratio:'流動資產 ÷ 流動負債。',equity_ratio:'權益總額 ÷ 資產總額。',debt_ratio:'負債總額 ÷ 資產總額（金融業天生偏高）。'};
function fiN(v,d){return Number(v).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d})}
function fiS(v,d){return (v>0?'+':'')+fiN(v,d)}
function fiFmt(v,unit){if(v===null||v===undefined)return '—';if(unit==='%')return fiN(v,2)+'%';if(unit==='億')return Math.abs(v)>=10000?fiN(v/10000,2)+' 兆':fiN(v,1)+' 億';return fiN(v,2)}
function fiShort(v,unit){if(v===null||v===undefined)return '';if(unit==='%')return fiN(v,1)+'%';if(unit==='億')return Math.abs(v)>=10000?fiN(v/10000,2)+'兆':fiN(Math.abs(v)>=1000?Math.round(v):v,Math.abs(v)>=1000?0:1);return fiN(v,2)}
function fiQi(d){return parseInt(d.slice(0,4),10)*4+Math.floor((parseInt(d.slice(5,7),10)-1)/3)}
function fiSeg(rows,i,n){if(i-n+1<0)return false;for(let j=i-n+2;j<=i;j++){if(fiQi(rows[j].date)-fiQi(rows[j-1].date)!==1)return false}return true}
function fiQoq(cur,rows,i){if(i<1||!fiSeg(rows,i,2))return null;const p=rows[i-1].value,c=rows[i].value;if(cur.unit==='%')return {v:c-p,t:'pp'};if(p>0)return {v:(c/p-1)*100,t:'%'};return null}
function fiCls(v){return v>0?'var(--up)':v<0?'var(--down)':'var(--t3)'}
function fiMetric(k){return (_fmI.m||[]).find(x=>x.key===k)}
function fiGroupOf(k){const g=_FI_G.find(x=>x[2].includes(k));return g?g[0]:'profit'}
function fiCss(){return `<style>
.fi{min-width:0;overflow-x:hidden}
.fi button{font:inherit;cursor:pointer}
.fi-meta{font-size:11.5px;color:var(--t3);margin-bottom:10px;line-height:1.6}
.fi-seg{display:grid;grid-template-columns:repeat(4,1fr);border:1px solid var(--line2);border-radius:6px;overflow:hidden}
.fi-seg button{padding:9px 2px;font-size:12.5px;background:var(--s1);color:var(--t2);border:0;border-right:1px solid var(--line2)}
.fi-seg button:last-child{border-right:0}
.fi-seg button[aria-pressed=true]{background:var(--t1);color:var(--s1);font-weight:600}
.fi-chips{display:flex;gap:8px;overflow-x:auto;padding:10px 1px 6px;scrollbar-width:none;-webkit-overflow-scrolling:touch;scroll-snap-type:x proximity}
.fi-chips::-webkit-scrollbar{display:none}
.fi-chips button{flex:0 0 auto;scroll-snap-align:start;padding:6px 13px;border:1px solid var(--line2);border-radius:16px;background:var(--s1);color:var(--t1);font-size:12.5px;white-space:nowrap}
.fi-chips button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.fi-top{display:flex;justify-content:space-between;align-items:flex-end;gap:10px 16px;flex-wrap:wrap;margin-top:12px}
.fi-name{font-size:12.5px;color:var(--t3)}
.fi-big{font-size:30px;line-height:1.15;font-weight:700;color:var(--t1);letter-spacing:-.5px}
.fi-big small{font-size:13px;font-weight:400;color:var(--t3);margin-left:4px;letter-spacing:0}
.fi-sub{font-size:12px;color:var(--t2);margin-top:2px}
.fi-chg{display:flex;gap:14px}
.fi-chg div{text-align:right}
.fi-chg b{display:block;font-size:15px}
.fi-chg span{font-size:11px;color:var(--t3)}
.fi-chart{margin-top:10px;width:100%}
.fi-chart svg{display:block;width:100%;height:auto}
.fi-leg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:11px;color:var(--t3);margin-top:4px}
.fi-leg i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.fi-stats{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin-top:12px}.fi-stats div:last-child:nth-child(odd){grid-column:1/-1}
.fi-stats div{background:var(--s2);border-radius:6px;padding:8px 10px}
.fi-stats span{display:block;font-size:11px;color:var(--t3)}
.fi-stats b{font-size:13.5px;color:var(--t1)}
.fi-tbl{width:100%;max-width:820px;border-collapse:collapse;margin-top:14px;font-size:12.5px}
.fi-tbl th{font-size:11px;font-weight:400;color:var(--t3);text-align:right;padding:6px 4px;border-bottom:1px solid var(--line2)}
.fi-tbl th:first-child,.fi-tbl td:first-child{text-align:left}
.fi-tbl td{text-align:right;padding:7px 4px;border-bottom:1px solid var(--line);color:var(--t1)}
.fi-tbl tr:first-child td{font-weight:600}
.fi-note{margin-top:10px;font-size:11.5px;color:var(--t3);line-height:1.65}
.fi-note summary{cursor:pointer;color:var(--t2)}
.fi-gt{font-size:12.5px;color:var(--t1);font-weight:600;margin:20px 0 8px}
.fi-gh{font-size:11.5px;color:var(--t3);margin:12px 0 6px}
.fi-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px}
.fi-card{display:block;text-align:left;padding:9px 10px 7px;border:1px solid var(--line2);border-radius:8px;background:var(--s1);color:var(--t1);min-width:0}
.fi-card[aria-pressed=true]{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent) inset}
.fi-card .l{font-size:11.5px;color:var(--t3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fi-card .v{font-size:16px;font-weight:700;margin-top:1px}
.fi-card .y{font-size:11px}
.fi-card svg{display:block;width:100%;height:20px;margin-top:3px}
@media(min-width:760px){.fi-stats{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}.fi-stats div:last-child:nth-child(odd){grid-column:auto}.fi-big{font-size:36px}.fi-grid{grid-template-columns:repeat(auto-fill,minmax(170px,1fr))}}
</style>`}
function fmIndHtml(ind){
  if(!ind||!ind.ok||!(ind.metrics||[]).length)return fmSec('財務指標（單季）')+fmMiss('財務指標');
  _fmI.m=ind.metrics;_fmI.date=ind.date;_fmI.stale=ind.stale;_fmI.industry=ind.industry;
  if(!fiMetric(_fmI.key))_fmI.key=ind.metrics[0].key;
  _fmI.g=fiGroupOf(_fmI.key);
  setTimeout(fiDraw,30);setTimeout(fiDraw,400);
  return fmSec('財務指標（單季）')+`<div class="panel card"><div class="panel-body" id="fm-ind">${fmIndInner()}</div></div>`;
}
function fmIndInner(){
  const ms=_fmI.m,cur=fiMetric(_fmI.key)||ms[0];
  const have=new Set(ms.map(x=>x.key));
  const gs=_FI_G.filter(g=>g[2].some(k=>have.has(k)));
  const g0=gs.find(g=>g[0]===_fmI.g)||gs[0];
  const seg=`<div class="fi-seg" role="group" aria-label="指標類別">${gs.map(g=>`<button type="button" aria-pressed="${g[0]===g0[0]}" onclick="fmIndGrp('${g[0]}')">${g[1]}</button>`).join('')}</div>`;
  const chips=`<div class="fi-chips" id="fi-chips">${g0[2].filter(k=>have.has(k)).map(k=>`<button type="button" aria-pressed="${k===cur.key}" onclick="fmIndSel('${k}')">${fmE(fiMetric(k).label)}</button>`).join('')}</div>`;
  const rows=cur.rows,n=rows.length,last=rows[n-1],qoq=fiQoq(cur,rows,n-1);
  const yTxt=cur.unit==='%'?(last.yoy_pp==null?null:{v:last.yoy_pp,t:'pp'}):(last.yoy==null?null:{v:last.yoy,t:'%'});
  const chg=`<div class="fi-chg">${yTxt?`<div><b style="color:${fiCls(yTxt.v)}">${fiS(yTxt.v,2)}${yTxt.t==='pp'?' pp':'%'}</b><span>同比（去年同季）</span></div>`:''}${qoq?`<div><b style="color:${fiCls(qoq.v)}">${fiS(qoq.v,2)}${qoq.t==='pp'?' pp':'%'}</b><span>較上一季</span></div>`:''}</div>`;
  const vs=rows.map(r=>r.value);const mx=Math.max(...vs),mn=Math.min(...vs);
  const stats=[];
  if(n>=4&&fiSeg(rows,n-1,4)){const l4=rows.slice(-4).map(r=>r.value);const s=l4.reduce((a,b)=>a+b,0);
    if(_FI_FLOW[cur.key]&&cur.key!=='eps_ttm')stats.push(['近四季合計',fiFmt(s,cur.unit)]);
    else if(_FI_SUM_PCT[cur.key])stats.push(['近四季合計（約年度值）',fiFmt(s,cur.unit)]);
    else if(_FI_AVG[cur.key])stats.push(['近四季平均',fiFmt(s/4,cur.unit)]);}
  stats.push(['近 '+n+' 季最高',fiFmt(mx,cur.unit)+'（'+fmE(rows[vs.indexOf(mx)].period)+'）']);
  stats.push(['近 '+n+' 季最低',fiFmt(mn,cur.unit)+'（'+fmE(rows[vs.indexOf(mn)].period)+'）']);
  const top=`<div class="fi-top" id="fi-detail"><div><div class="fi-name">${fmE(cur.label)}　${fmE(last.period)}</div><div class="fi-big num">${fiFmt(last.value,cur.unit).replace(/ (億|兆)$/,'<small>$1</small>')}${cur.unit==='元'?'<small>元</small>':''}</div></div>${chg}</div>`;
  const tbl=`<table class="fi-tbl"><thead><tr><th>季度</th><th>${fmE(cur.label)}</th><th>同比</th><th>${cur.unit==='%'?'同比(pp)':'較上季'}</th></tr></thead><tbody>${rows.slice().reverse().map((r,ri)=>{const i=n-1-ri;const q=fiQoq(cur,rows,i);
    const yy=r.yoy==null?'—':`<span style="color:${fiCls(r.yoy)}">${fiS(r.yoy,2)}%</span>`;
    const c4=cur.unit==='%'?(r.yoy_pp==null?'—':`<span style="color:${fiCls(r.yoy_pp)}">${fiS(r.yoy_pp,2)}</span>`):(q?`<span style="color:${fiCls(q.v)}">${fiS(q.v,2)}%</span>`:'—');
    return `<tr><td>${fmE(r.period)}</td><td class="num">${fiFmt(r.value,cur.unit)}</td><td class="num">${yy}</td><td class="num">${c4}</td></tr>`}).join('')}</tbody></table>`;
  const note=`<details class="fi-note"><summary>算法與資料來源</summary><div style="margin-top:6px">${fmE(_fmDefs[cur.key]||'')}　全部數字由 FinMind 財報原始科目計算（損益表為單季、資產負債表為期末、現金流量表由年度累計還原），缺科目的季度留空、不推估。同比＝與去年同季相比；去年同期為 0 或負值時，同比不計算。紅＝上升、綠／藍＝下降，是台股漲跌慣例，不代表好壞。</div></details>`;
  const grid=_FI_G.map(g=>{const ks=g[2].filter(k=>have.has(k));if(!ks.length)return '';
    return `<div class="fi-gh">${g[1]}</div><div class="fi-grid">${ks.map(k=>{const m=fiMetric(k),rr=m.rows,l=rr[rr.length-1];
      const y=m.unit==='%'?(l.yoy_pp==null?null:{v:l.yoy_pp,t:' pp'}):(l.yoy==null?null:{v:l.yoy,t:'%'});
      const sp=rr.slice(-8).map(r=>r.value),a=Math.min(...sp),b=Math.max(...sp),sd=(b-a)||1;
      const pts=sp.map((v,i)=>`${(i/(Math.max(1,sp.length-1))*80).toFixed(1)},${(20-(v-a)/sd*18).toFixed(1)}`).join(' ');
      return `<button type="button" class="fi-card" aria-pressed="${k===cur.key}" onclick="fmIndSel('${k}',true)"><div class="l">${fmE(m.label)}</div><div class="v num">${fiFmt(l.value,m.unit)}</div><div class="y num" style="color:${y?fiCls(y.v):'var(--t3)'}">${y?fiS(y.v,1)+y.t:'—'}</div><svg viewBox="0 0 80 22" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="var(--accent)" stroke-width="1.6" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg></button>`}).join('')}</div>`}).join('');
  const meta=`<div class="fi-meta">最新財報：${fmE(_fmI.date||last.date||'')}${_fmI.industry?'　產業：'+fmE(_fmI.industry):''}${_fmI.stale?'　<span style="color:var(--warn)">（沿用前次資料，可能非最新）</span>':''}</div>`;
  return fiCss()+`<div class="fi">${meta}${seg}${chips}${top}<div class="fi-chart" id="fi-chart"></div><div class="fi-leg"><span><i style="background:var(--accent)"></i>${fmE(cur.label)}${cur.unit==='億'?'（億元；≥1 萬億以兆表示）':cur.unit==='元'?'（元）':'（%）'}</span><span><i style="background:var(--warn);border-radius:50%"></i>同比增長率（與去年同季相比）</span></div><div class="fi-stats">${stats.map(s=>`<div><span>${s[0]}</span><b class="num">${s[1]}</b></div>`).join('')}</div>${tbl}${note}<div class="fi-gt">全部指標一覽（點選查看）</div>${grid}</div>`;
}
function fiDraw(){
  const box=document.getElementById('fi-chart');if(!box||!_fmI.m)return;
  const cur=fiMetric(_fmI.key);if(!cur)return;
  const W=Math.max(260,Math.floor(box.clientWidth||320));
  const N=W<520?8:12,rows=cur.rows.slice(-N),k=rows.length;
  const padL=4,padR=4,yTop=8,yH=50,gap=14,bTop=yTop+yH+gap+16,bBot=bTop+(W<520?120:150),H=bBot+26;
  const sw=(W-padL-padR)/k,bw=Math.max(9,Math.min(36,sw*0.5)),cx=i=>padL+sw*(i+.5);
  const vals=rows.map(r=>r.value),vmax=Math.max(0,...vals),vmin=Math.min(0,...vals),span=(vmax-vmin)||1;
  const y=v=>bTop+(vmax-v)/span*(bBot-bTop);
  const yo=rows.map(r=>r.yoy),yv=yo.filter(v=>v!=null);
  let lmax=yv.length?Math.max(0,...yv):1,lmin=yv.length?Math.min(0,...yv):-1;if(lmax===lmin){lmax+=1;lmin-=1}
  const yy=v=>yTop+8+(lmax-v)/(lmax-lmin)*(yH-16);
  let s=`<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${fmE(cur.label)}近 ${k} 季走勢">`;
  s+=`<line x1="${padL}" x2="${W-padR}" y1="${yy(0).toFixed(1)}" y2="${yy(0).toFixed(1)}" stroke="var(--line2)" stroke-dasharray="3 3"/>`;
  let path='',prev=false;
  rows.forEach((r,i)=>{if(r.yoy==null){prev=false;return}path+=(prev?'L':'M')+cx(i).toFixed(1)+' '+yy(r.yoy).toFixed(1)+' ';prev=true});
  if(path)s+=`<path d="${path}" fill="none" stroke="var(--warn)" stroke-width="1.8" stroke-linejoin="round"/>`;
  rows.forEach((r,i)=>{if(r.yoy==null)return;const px=cx(i),py=yy(r.yoy);
    s+=`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3" fill="var(--warn)"/>`;
    if(sw<44&&((k-1-i)%2))return;
    const t=(r.yoy>0?'+':'')+(Math.abs(r.yoy)>=100?r.yoy.toFixed(0):r.yoy.toFixed(1))+'%';
    s+=`<text x="${px.toFixed(1)}" y="${(py+(r.yoy>=0?-7:15)).toFixed(1)}" font-size="${W<520?9.5:11}" text-anchor="middle" fill="${r.yoy>0?'var(--up)':'var(--down)'}">${t}</text>`});
  s+=`<line x1="${padL}" x2="${W-padR}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" stroke="var(--line2)"/>`;
  rows.forEach((r,i)=>{const v=r.value,y0=y(0),yv2=y(v),h=Math.max(1,Math.abs(yv2-y0)),top=v>=0?yv2:y0;
    s+=`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${v<0?'var(--down)':'var(--accent)'}" opacity="${i===k-1?1:.55}"/>`;
    s+=`<text x="${cx(i).toFixed(1)}" y="${(v>=0?top-5:top+h+11).toFixed(1)}" font-size="${W<520?9.5:11}" text-anchor="middle" fill="var(--t1)">${fiShort(v,cur.unit)}</text>`;
    s+=`<text x="${cx(i).toFixed(1)}" y="${H-8}" font-size="${W<520?10:11.5}" text-anchor="middle" fill="var(--t2)">${fmE(r.period.slice(2,4)+'Q'+r.period.slice(-1))}</text>`});
  s+='</svg>';
  box.innerHTML=s;
  if(!window._fiRs){window._fiRs=1;let w0=window.innerWidth;window.addEventListener('resize',()=>{if(window.innerWidth!==w0){w0=window.innerWidth;clearTimeout(window._fiT);window._fiT=setTimeout(fiDraw,120)}})}
}
function fmIndSel(k,scroll){_fmI.key=k;_fmI.g=fiGroupOf(k);const el=document.getElementById('fm-ind');if(!el)return;el.innerHTML=fmIndInner();fiDraw();
  const a=el.querySelector('.fi-chips [aria-pressed=true]');if(a&&a.scrollIntoView)a.scrollIntoView({inline:'center',block:'nearest'});
  if(scroll){const d=document.getElementById('fi-detail');if(d&&d.scrollIntoView)d.scrollIntoView({block:'start',behavior:'smooth'})}}
function fmIndGrp(g){const gr=_FI_G.find(x=>x[0]===g);if(!gr)return;const k=gr[2].find(x=>fiMetric(x));if(k)fmIndSel(k)}
function fmStockHtml(p){
  if(!p||p.error)return fmSec('FinMind 深度分析')+`<div class="panel card"><div class="panel-body"><div class="empty">${fmE((p&&p.error)||'資料暫時無法取得')}</div></div></div>`;
  let h=fmSec('深度分析（FinMind）');
  const warn=[];
  if(p.any_stale)warn.push('部分資料是沿用前次成功取得的版本');
  if((p.failed||[]).length)warn.push(p.failed.length+' 項暫時取不到');
  h+=`<div style="font-size:10.5px;color:var(--t3);margin-bottom:10px">來源：FinMind 開放資料。籌碼最新資料日 <b style="color:var(--t1)">${fmE(p.latest_date||'—')}</b>${warn.length?'　<span style="color:var(--warn)">⚠ '+warn.join('；')+'</span>':''}。以下只描述數字，僅供研究參考，不構成投資建議。</div>`;
  const ins=p.insights||[];
  if(ins.length)h+=`<div class="panel card"><div class="panel-body">${ins.map(x=>`<div style="padding:7px 0 7px 10px;border-left:3px solid ${x.level==='good'?'var(--up)':x.level==='warn'?'var(--warn,#c80)':'var(--line2)'};margin:4px 0;font-size:13px;line-height:1.6">${fmE(x.text)}</div>`).join('')}</div></div>`;
  const _na=k=>!!(p[k]&&p[k].na);
  if(!_na('indicators'))h+=fmIndHtml(p.indicators);
  const c=p.chips;
  h+=fmSec('三大法人買賣超（張）');
  h+=(c&&c.ok)?fmKv([c.sum5?['近 5 日合計',`外資 ${fmS(c.sum5.foreign)}　投信 ${fmS(c.sum5.trust)}　自營 ${fmS(c.sum5.dealer)}`]:((c.days||[]).length>=5&&!c.fallback?['近 5 日合計','最近 5 筆不是連續的 5 個交易日（或無法確認交易日曆），不計算合計']:['資料天數',`只取得近 ${c.n_days||(c.days||[]).length} 日，不足以計算 5 日合計`]),c.sum20?['近 20 日合計',`外資 ${fmS(c.sum20.foreign)}　投信 ${fmS(c.sum20.trust)}　自營 ${fmS(c.sum20.dealer)}`]:null].filter(Boolean))+fmTbl(['日期','外資','投信','自營商','合計'],c.days.slice().reverse().map(x=>[fmE(x.date),fmS(x.foreign),fmS(x.trust),fmS(x.dealer),fmS(x.total)])):fmMiss('法人買賣超');
  const m=p.margin,fh=p.foreign_hold,lend=p.lending,dt=p.daytrade;
  const fmOff=x=>x&&x.fallback==='official'?`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">FinMind 暫時取不到，改用官方資料（${fmE(x.source||'')}）；只有最新一期${x.date?'，資料日 '+fmE(x.date):'，官方未附日期'}。重新整理會重新載入；暫時無法取得歷史時，仍顯示官方資料。</div>`:'';
  h+=fmSec('融資融券・借券・外資持股・當沖');
  if(m&&m.ok){const l=m.latest;
    h+=fmKv([['融資餘額（張）',`${fmN(l.margin)}　${fmS(l.margin_chg)}`],['融券餘額（張）',`${fmN(l.short)}　${fmS(l.short_chg)}`],['券資比',l.ratio==null?'—':l.ratio+'%'],m.margin_use_pct!=null?['融資使用率',m.margin_use_pct+'%']:null,['資料日期',fmE(m.date)]]);
    if(m.fallback!=='official')h+=fmTbl(['日期','融資餘額','增減','融券餘額','增減'],m.days.slice().reverse().map(x=>[fmE(x.date),fmN(x.margin),fmS(x.margin_chg),fmN(x.short),fmS(x.short_chg)]));
    h+=fmOff(m);
  }else h+=fmMiss('融資融券');
  const rows2=[];
  if(fh&&fh.ok)rows2.push(['外資持股比率',`${fh.latest.ratio}%${fh.chg5!=null?`　近 5 日 ${fmS(fh.chg5,2)} 個百分點`:''}`]);
  if(lend&&lend.ok)rows2.push(['借券成交（張）',lend.days.map(x=>`${fmE(x.date.slice(5))} ${fmN(x.lots)}`).join('　')]);
  if(dt&&dt.ok)rows2.push(['當沖比率',dt.days.map(x=>`${fmE(x.date.slice(5))} ${x.ratio==null?'—':x.ratio+'%'}`).join('　')]);
  if(rows2.length)h+=fmKv(rows2)+fmOff(fh&&fh.ok?fh:null);
  const v=p.valuation;
  if(!_na('valuation')){h+=fmSec('估值位置');
  h+=(v&&v.ok&&(v.per||v.pbr))?fmKv([fmPos(v.per,'本益比 PER'),fmPos(v.pbr,'股價淨值比 PBR'),v.yield!=null?['殖利率',v.yield+'%']:null,['資料日期',fmE(v.date)]])+fmOff(v):fmMiss('估值');}
  const r=p.revenue;
  if(!_na('revenue')){h+=fmSec('月營收（億元）');
  h+=(r&&r.ok)?fmTbl(['月份','營收','年增','月增'],r.months.slice().reverse().map(x=>[fmE(x.ym),fmYi(x.revenue),fmSP(x.yoy,1),fmSP(x.mom,1)]))+`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">今年累計年增 ${fmSP(r.ytd_yoy,1)}　近 3 個月平均年增 ${fmSP(r.yoy_3m_avg,1)}</div>`:fmMiss('月營收');}
  const q=p.income;
  if(!_na('income')){h+=fmSec('每季獲利（億元）');
  h+=(q&&q.ok)?fmTbl(['季末',fmE(q.revenue_label||'營收'),'毛利率','營益率','淨利率','EPS',fmE(q.revenue_label||'營收')+'年增','EPS 年增'],q.quarters.slice().reverse().map(x=>[fmE(x.date.slice(0,7)),fmYi(x.revenue),fmPct1(x.gm),fmPct1(x.om),fmPct1(x.nm),x.eps==null?'—':fmN(x.eps,2),fmSP(x.rev_yoy,1),fmSP(x.eps_yoy,1)]))+(q.eps_ttm!=null?`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">近四季 EPS 合計 ${fmN(q.eps_ttm,2)}（四個單季直接相加；期間若有增資或配股，會與官方用全年加權股數算的累計 EPS 有些微差異）</div>`:'')+(q.revenue_label?`<div style="font-size:11px;color:var(--t3);margin:4px 0 0">銀行業沒有一般「營收」，這裡用淨收益（利息淨收益＋利息以外淨收益）；毛利率、營益率不適用銀行業，以「—」表示。</div>`:''):fmMiss('財報');}
  const b=p.balance,cf=p.cashflow,fr=[];
  if(b&&b.ok){const l=b.latest;fr.push(['資產負債表日期',fmE(b.date)],['負債比',fmPct1(l.debt_ratio)],['流動比',fmPct1(l.current_ratio)],['速動比',fmPct1(l.quick_ratio)],['現金及約當現金（億）',fmYi(l.cash)],['股東權益（億）',fmYi(l.equity)]);}
  if(cf&&cf.ok){const l=cf.latest;fr.push(['營業現金流（億，單季）',l.ocf==null?'—':fmS(l.ocf/1e8,1)],['投資現金流（億）',l.icf==null?'—':fmS(l.icf/1e8,1)],['籌資現金流（億）',l.fin==null?'—':fmS(l.fin/1e8,1)]);}
  if(!(_na('balance')&&_na('cashflow'))){h+=fmSec('財務體質');
  h+=fr.length?fmKv(fr):fmMiss('資產負債與現金流');}
  if(p.is_fund)h+=`<div style="font-size:11px;color:var(--t3);margin:8px 0 0">ETF／ETN 沒有月營收、財報與本益比，這些區塊不適用、已省略。</div>`;
  const dv=p.dividend;
  h+=fmSec('股利政策（配息）');
  if(dv&&dv.ok){
    const s=dv.summary||{},sm=[];
    if(s.consecutive_cash)sm.push(['連續配息年數',`<b style="color:var(--up)">${s.consecutive_cash}</b> 年`]);
    if(s.latest_year)sm.push(['最近配發年度',`${fmE(s.latest_year)}　現金 ${fmN(s.latest_cash,2)} 元${s.latest_stock?`　股票 ${fmN(s.latest_stock,2)} 元`:''}`]);
    if(s.avg_cash_recent!=null)sm.push([`近 ${s.avg_years} 年平均現金股利`,`${fmN(s.avg_cash_recent,2)} 元`]);
    if(sm.length)h+=fmKv(sm);
    h+=fmTbl(['所屬期間','現金股利','股票股利','除息日','除權日'],dv.records.slice().reverse().map(x=>[fmE(rocP(x.period)),fmN(x.cash,2),fmN(x.stock,2),fmE(x.ex_cash||'—'),fmE(x.ex_stock||'—')]));
  }else h+=fmMiss('股利');
  const nw=p.news;
  h+=fmSec('近期新聞');
  h+=(nw&&nw.ok&&nw.items.length)?`<div class="panel card"><div class="panel-body">${nw.items.map(x=>`<div style="padding:7px 0;border-bottom:1px solid var(--line);font-size:13px;line-height:1.55">${x.link?`<a href="${fmE(safeU(x.link))}" target="_blank" rel="noopener noreferrer nofollow" style="color:var(--t1)">${fmE(x.title)}</a>`:fmE(x.title)}<div style="font-size:10.5px;color:var(--t3)">${fmE(x.date)}　${fmE(x.source)}</div></div>`).join('')}</div></div>`:(nw&&nw.ok&&nw.complete)?`<div class="panel card"><div class="panel-body"><div class="empty">近 ${nw.days_checked||7} 天沒有這檔的相關新聞（已逐日查過，不是取不到）</div></div></div>`:(nw&&nw.ok)?`<div class="panel card"><div class="panel-body"><div class="empty">目前查到的日期裡沒有這檔的新聞，但有部分日期暫時查不到，稍後重新整理會再試</div></div></div>`:fmMiss('新聞');
  return h;
}
function fundQualityHtml(q){
  if(!q)return '';
  if(!q.ok)return fmSec('財報體質體檢（FinMind）')+fmMiss('財報體質體檢');
  const grp={};(q.items||[]).forEach(i=>{(grp[i.group]=grp[i.group]||[]).push(i)});
  const ST={good:['優','#4cc38a'],warn:['普通','#e5a23c'],bad:['偏弱','#e5645a'],unknown:['資料不足','var(--t3)'],na:['不適用','var(--t3)']};
  const rows=Object.keys(grp).map(g=>`<div style="margin-top:12px"><div style="font-size:11.5px;color:var(--t3);margin-bottom:4px">${fmE(g)}</div>`+grp[g].map(i=>{const s=ST[i.status]||ST.warn;return `<div style="display:flex;gap:10px;align-items:baseline;padding:6px 0;border-top:1px solid rgba(128,128,128,.18)"><span style="flex:0 0 58px;font-size:11px;color:${s[1]};font-weight:600">● ${s[0]}</span><span style="flex:1;min-width:0"><b style="font-size:12.5px;color:var(--t1)">${fmE(i.label)}</b>　<span style="font-size:12.5px">${fmE(i.value)}</span><div style="font-size:10.5px;color:var(--t3)">${fmE(i.note)}</div></span></div>`}).join('')+'</div>').join('');
  // ★ 2026-11-11 LIVE11：顯示有效分母與覆蓋信心；資料不足(unknown)/不適用(na) 另列、不計分、不算未通過。
  const cov=q.coverage||{},confTx={high:'高',medium:'中',low:'低',none:'無'}[cov.confidence]||'—';
  const covLine=`有效評分 ${q.n} 項`+(cov.unknown?`・資料不足 ${cov.unknown} 項`:'')+(cov.not_applicable?`・不適用 ${cov.not_applicable} 項`:'')+`（覆蓋信心：${confTx}）`;
  const lowWarn=q.low_coverage?`<div style="font-size:11px;color:var(--warn);margin-top:8px">ⓘ 有效評分項偏少，體質結論為暫定；缺資料項不計分、也不代表「未通過」。</div>`:'';
  return fmSec('財報體質體檢（FinMind）')+`<div class="panel card"><div class="panel-body"><div style="display:flex;gap:14px;align-items:baseline;flex-wrap:wrap"><span style="font-size:28px;font-weight:700">${q.score==null?'—':q.score}</span><span style="font-size:12px;color:var(--t3)">財報體質：${fmE(q.grade||'資料不足')}${q.industry?'　產業：'+fmE(q.industry):''}　${covLine}${q.stale?'　（沿用前次資料，可能非最新）':''}</span></div>${lowWarn}${(q.notes||[]).map(n=>`<div style="font-size:11px;color:var(--warn);margin-top:8px">ⓘ ${fmE(n)}</div>`).join('')}${rows}<div style="font-size:10.5px;color:var(--t3);margin-top:10px">分數＝（優×1＋普通×0.5）÷ 有效評分項數；資料不足(unknown)與不適用(na)的項目不計分、不推估、不算未通過。門檻為一般參考值，金融、營建等產業的負債結構不同，請另行判讀。僅供研究，不構成投資建議。</div></div></div>`;
}
async function loadFundQuality(code){
  const el=document.getElementById('fund-quality');if(!el)return;
  el.dataset.code=code;
  try{
    const p=await(await fetch('/api/fundamentals/'+encodeURIComponent(code)+'?deep=1',{cache:'no-store'})).json();
    const e2=document.getElementById('fund-quality');
    if(e2&&e2.dataset.code===code)e2.innerHTML=fundQualityHtml(p&&p.quality);
  }catch(e){}
}
async function loadFmStock(code){
  loadFundQuality(code);
  const el=document.getElementById('fm-stock');if(!el)return;
  el.dataset.code=code;
  try{
    const p=await rsJson('/api/finmind/stock/'+encodeURIComponent(code));
    const e2=document.getElementById('fm-stock');
    if(e2&&e2.dataset.code===code)e2.innerHTML=fmStockHtml(p);
  }catch(e){const e2=document.getElementById('fm-stock');if(e2)e2.innerHTML=fmSec('深度分析（FinMind）')+'<div class="panel card"><div class="panel-body"><div class="empty">暫時無法載入，請稍後再試</div></div></div>';}
}
async function fmMarketAppend(el,hasTaifex){
  try{
    const m=await(await fetch('/api/finmind/market')).json();
    if(!m||m.error)return;
    const f=m.futures,fi=m.inst,mg=m.margin;let h='';
    if(f&&f.ok&&f.latest){const l=f.latest,n=f.night;
      h+=`<div><dt>台指期近月・日盤</dt><dd class="num" style="color:${_col(l.chg)}">${_fmtN(l.close)} <small>${l.chg==null?'—':(l.chg>0?'▲':l.chg<0?'▼':'')+_fmtN(Math.abs(l.chg))}</small></dd><em>${fmE(l.date)}　量 ${_fmtN(l.volume)}　未平倉 ${_fmtN(l.oi)}</em></div>`;
      if(n)h+=`<div><dt>台指期夜盤</dt><dd class="num" style="color:${_col(n.chg)}">${_fmtN(n.close)}</dd><em>${fmE(n.date)}　量 ${_fmtN(n.volume)}</em></div>`;}
    if(fi&&fi.ok&&fi.days&&fi.days.length){const l=fi.days[fi.days.length-1];
      h+=`<div><dt>大盤三大法人（億元）</dt><dd class="num">外資 <span style="color:${_col(l.foreign)}">${_sg(l.foreign,1)}</span></dd><em>投信 ${_sg(l.trust,1)}　自營 ${_sg(l.dealer,1)}　${fmE(l.date)}</em></div>`;}
    if(mg&&mg.ok&&mg.days&&mg.days.length){const l=mg.days[mg.days.length-1];
      h+=`<div><dt>大盤融資餘額（張）</dt><dd class="num">${_fmtN(l.margin_lots)}</dd><em>${_sg(l.margin_chg)}　融券 ${_fmtN(l.short_lots)}　${fmE(l.date)}</em></div>`;}
    if(!h)return;
    el.hidden=false;
    const box=document.createElement('dl');box.innerHTML=h;
    el.querySelectorAll('.fm-mkt').forEach(x=>x.remove());
    box.className='fm-mkt';
    el.appendChild(box);
    if(!hasTaifex)el.insertAdjacentHTML('afterbegin','<header><h3>期貨與大盤籌碼</h3><span class="mut">FinMind</span></header>');
    el.insertAdjacentHTML('beforeend','<p class="mut fm-mkt">台指期、大盤法人與融資餘額來源：FinMind 開放資料；期交所開放資料落後時，期貨籌碼也改採 FinMind。</p>');
  }catch(e){}
}

function renderInstrument(d){
  const el=document.getElementById('inst-result');if(!el)return;
  // 2026-10-28：改用 Design 定稿（Research.dc.html）版面；舊版渲染保留在下方，v5Render 失敗時退回。
  try{v5Render(el,d);return;}catch(e){console.error('v5 research',e);}
  const info=d.info, ind=d.indicators, sig=d.active_signal, hist=d.signal_history||[],
        news=d.material_news||[], pq=d.profitability_quality||{}, val=d.valuation||{}, rev=d.monthly_revenue||{},
        ds=d.data_sources||{};
  let html='';
  // 官方行情（證交所 OpenAPI）常常晚一天才更新，但 K 線（Yahoo）已有最新收盤：
  // 以較新的那一根為準顯示價格／漲跌／成交量，並在卡片上註明來源與官方日期。
  if(info&&d.ohlcv&&d.ohlcv.closes&&d.ohlcv.closes.length>1){
    const o=d.ohlcv,n=o.closes.length,ld=o.dates[n-1];
    // 2026-12-06：K 線是還原價，除權息日的漲跌與官方公告不同，不再拿來改寫官方行情；只提示官方尚未更新。
    if(info.quote_date&&ld>info.quote_date)info._kline_newer=ld;
  }

  // ★ 新增：2026-09-29——使用者要求查詢範圍要涵蓋全部上市櫃股票（不能只限
  // 200張成交量門檻以上的掃描池候選），且要能清楚看到資料來源／更新時間／
  // 產業分類資料是否正常抓到。這裡統一顯示在基本資料區塊最上方。
  const qs=ds.quote_and_sector||{};
  const fetchedTxt=qs.fetched_at?toTaipeiStr(new Date(qs.fetched_at*1000).toISOString()):null;
  // ★ 新增：2026-09-29——使用者回報「成交量的張數全部都有問題」，實測驗證
  // 換算公式本身沒錯，真正落差是 TWSE/TPEX 官方 API 只在收盤後才更新，查詢
  // 當下如果還沒收盤，看到的會是上一個交易日的資料。這裡把「這份成交量／
  // 價格資料實際上是哪一個交易日」明顯標示出來（跟「我們何時抓取」分開顯示），
  // 讓使用者自己判斷看到的數字是不是「今天」的，不要再誤以為是算錯了。
  const tdate=qs.quote_trading_date;
  html+=`<div style="font-size:10.5px;color:var(--t3);margin-bottom:10px">
    ${tdate?`<div style="font-size:12px;color:var(--t1);font-weight:600;margin-bottom:4px">📅 以下成交量／價格為 <span style="color:var(--down)">${tdate}</span> 收盤後資料${tdate!==todayISO()?'（非今日，TWSE/TPEX 官方尚未公布更新的收盤資料，屬正常現象，不是張數算錯）':'（今日收盤後最新資料）'}</div>`:'<div style="color:var(--warn)">⚠ 無法判斷這份資料實際交易日期，請自行核對是否為最新收盤資料</div>'}
    行情／產業分類來源：${safe(qs.quote_source)}；${safe(qs.sector_source)}${fetchedTxt?'　清單更新時間：'+fetchedTxt+'（每日收盤後刷新一次，非即時盤中）':''}
    ${qs.sector_data_ok===false?'　<span style="color:var(--warn)">⚠ 本次產業分類資料抓取失敗，下方「產業」欄位暫時一律顯示「其他」，非真實分類</span>':''}
  </div>`;

  html+='<div id="live-quote"></div>';
  html+=klineHtml(d);
  html+=fundBlock(d.fundamental_profile)+'<div id="fund-quality"></div>';
  html+=`<div class="sec-label"><div class="bar"></div><div class="tx">基本資料與行情</div></div>`;
  if(!info){
    try{is9Forget(String(d.code||'').toUpperCase());}catch(e){}   /* 查無或興櫃：不留在「最近查詢」（第三方審查） */
    html+=(d.emerging&&d.emerging.length)?`<div class="panel card"><div class="panel-body"><div class="empty">${safe(d.code)} ${safe(d.emerging[0].name)} 是興櫃股票（尚未上市櫃）。本站目前只分析上市、上櫃股票與 ETF，興櫃暫無行情與分析資料。</div></div></div>`
      :`<div class="panel card"><div class="panel-body"><div class="empty">查無 ${safe(d.code)}——上市、上櫃與 ETF 清單中都沒有這個代號（可能是代號輸入錯誤，或該股票已下市）</div></div></div>`;
  }else{
    html+=`<div class="hero-row" style="grid-template-columns:repeat(5,1fr)">
      <div class="kpi" style="border-left:none"><div class="kpi-label">${safe(info.name)}${info.code?'（'+safe(info.code)+'）':''}</div><div class="kpi-val">${safeN(info.close,2)}</div><div class="kpi-sub" style="color:${clr(info.change_pct)}">${info.change_pct!==undefined&&info.change_pct!==null?(info.change_pct>0?'+':'')+info.change_pct+'%':'—'}</div></div>
      <div class="kpi"><div class="kpi-label">產業</div><div class="kpi-val" style="font-size:14px">${safe(info.sector)}</div></div>
      <div class="kpi"><div class="kpi-label">規模</div><div class="kpi-val" style="font-size:14px">${safe(info.size_cat)}</div></div>
      <div class="kpi"><div class="kpi-label">市場</div><div class="kpi-val" style="font-size:14px">${(d.ticker||'').includes('.TWO')?'上櫃':'上市'}</div></div>
      <div class="kpi"><div class="kpi-label">成交量</div><div class="kpi-val">${safe(info.volume_lots)}</div><div class="kpi-sub">張</div></div>
    </div>`;
    if(_me&&_me.user){   // 登入會員：直接在個股頁設到價提醒（不必先加進自選股）
      html+=`<div style="margin-top:10px"><button class="btn" onclick="mwAlertOpen('${safe(info.code)}','${escA(info.name||'')}',${info.close!=null?info.close:"''"})">設定到價提醒</button></div>`;
    }
    if(info.official&&info.quote_source){
      html+=`<div style="font-size:11px;color:var(--t3);margin-top:6px">價格、漲跌與成交量為 <b>${safe(info.quote_date)} ${safe(info.quote_time||'')}</b>（${safe(info.quote_source)}${info.live?'，盤中即時':'，當日收盤定案'}）。官方日行情目前停在 ${safe(info.official.quote_date)}，官方更新後自動改用官方數字。</div>`;
    }
    else if(info._kline_newer){
      html+=`<div style="font-size:11px;color:var(--t3);margin-top:6px">價格、漲跌與成交量為官方 <b>${safe(info.quote_date)}</b> 收盤；K 線已有 ${safe(info._kline_newer)} 的資料，官方行情更新後會自動顯示最新數字。</div>`;
    }
    if(info.is_disposal_or_attention){
      html+=`<div style="font-size:11px;color:var(--alert);margin-top:6px">⚠ 這檔目前被 TWSE 列為處置或注意股票，波動可能極端，請留意</div>`;
    }
    const fl=d.flags||{};
    (fl.flags||[]).forEach(f=>{html+=`<div style="font-size:11px;color:${f.level==='fail'?'var(--alert)':f.level==='warn'?'var(--warn,#c80)':'var(--t3)'};margin-top:6px">${f.level==='fail'?'⛔':f.level==='warn'?'⚠':'ℹ'} ${safe(f.text)}</div>`});
    if(fl.short){const sh=fl.short;
      html+=`<div style="font-size:11px;color:var(--t3);margin-top:6px">融券 ${safeN(sh.margin_short_lots,0)} 張、借券賣出 ${safeN(sh.sbl_short_lots,0)} 張（${safe(sh.date)}）${sh.sbl_short_chg_lots!==undefined?`；${sh.chg_days} 日變化 融券 ${sh.margin_short_chg_lots>0?'+':''}${safeN(sh.margin_short_chg_lots,0)}／借券 ${sh.sbl_short_chg_lots>0?'+':''}${safeN(sh.sbl_short_chg_lots,0)} 張`:''}${sh.short_vs_volume_days!==undefined?`；空單餘額約為當日成交量的 ${sh.short_vs_volume_days} 倍`:''}${fl.sbl_avail_lots!==undefined?`；可借券賣出 ${safeN(fl.sbl_avail_lots,0)} 張`:''}${fl.daytrade_ok?'；可當沖':''}。來源：證交所 TWT93U／TWT96U／TWTB4U</div>`;}
    if(info.in_scan_universe===false){
      const th=qs.scan_universe_threshold||{};
      html+=`<div style="font-size:10.5px;color:var(--t3);margin-top:6px">此股票收盤價或成交量未達每日訊號掃描門檻（收盤價>${safe(th.min_close,'5')}元 且 成交量>=${safe(th.min_volume_lots,'200')}張），不在每日自動掃描候選池內，僅供本頁查詢研究，不影響下方技術指標／基本面資料的正確性</div>`;
    }
  }

  html+=instExtraHtml(d);
  /* 2026-12-07 隱私方案 B（Claude 審查 M3）：會員拿不到訊號欄位，不顯示這一段，以免誤述「無訊號」 */
  if(document.documentElement.classList.contains('is-owner'))html+=`<div class="sec-label"><div class="bar"></div><div class="tx">今日新訊號</div></div>`;
  if(!document.documentElement.classList.contains('is-owner')){}
  else if(sig){
    html+=`<div class="sig-card ${sig.direction==='buy'?'':'sell'}">
      <div class="sig-head">
        <div><span class="sig-name">${safe(sig.name)}</span><span class="sig-badge ${sig.direction}">${sig.direction==='buy'?'做多':'做空'}</span>${wlStar(sig.ticker)}</div>
        <div class="sig-score" style="color:${sig.score>=85?'var(--up)':sig.score>=75?'var(--warn)':'var(--t3)'}">${sig.score||0}</div>
      </div>
      <div class="sig-grid">
        <div class="sig-item"><label>現價</label><span>${safeN(sig.current_price,2)}</span></div>
        <div class="sig-item"><label>停損</label><span style="color:var(--down)">${safeN(sig.stop_loss,2)}</span></div>
        <div class="sig-item"><label>目標 1</label><span style="color:var(--up)">${safeN(sig.tp1,2)}</span></div>
        <div class="sig-item"><label>張數</label><span>${safe(sig.suggested_lots,1)}</span></div>
      </div>
      <div class="sig-footer" style="margin-top:6px">${qnBadge(sig.quality_check,'獲利品質')}${qnBadge(sig.news_check,'重大訊息')}<button class="btn qc-btn" onclick="qcRun('${jsA(sig.code||sig.ticker)}')">下單前質檢</button></div>
    </div>`;
  }else{
    // ★ 2026-11-11 LIVE09：active（今日新訊號）為空時，若此股仍有未結案的既有訊號在追蹤，明確標示，
    // 不再一律顯示「無有效訊號」（與事件/持倉頁對同一股的追蹤狀態矛盾）。
    const tr=d.tracked_signal;
    if(tr){
      html+=`<div class="panel card"><div class="panel-body"><div class="kv"><span>今日無新訊號</span><span style="color:var(--t3)">但此股仍有追蹤中訊號</span></div>`+
        `<div class="kv"><span>追蹤中（${tr.direction==='buy'?'做多':'做空'}）</span><span>${toTaipeiStr(tr.generated_at)||safe(tr.generated_at)} 發出 · 評分 ${safe(tr.score)} · 未結案</span></div>`+
        `<div style="font-size:11px;color:var(--t3);margin-top:6px">「今日新訊號」只含本日盤後掃描新發出的訊號；既有訊號的追蹤狀態見「通知中心／持倉追蹤／下方歷史訊號」。</div></div></div>`;
    }else{
      html+=`<div class="panel card"><div class="panel-body"><div class="empty">今日無新訊號（此股亦無追蹤中的既有訊號）</div></div></div>`;
    }
  }

  html+=`<div class="sec-label"><div class="bar"></div><div class="tx">技術指標</div></div>`;
  if(!ind||!ind.valid){
    html+=`<div class="panel card"><div class="panel-body"><div class="empty">${ind&&ind.reason?ind.reason:'技術指標資料不足或載入失敗'}</div></div></div>`;
  }else{
    const biasMap={strong_bullish:['強烈偏多','var(--up)'],bullish:['偏多','var(--up)'],neutral:['中性','var(--t3)'],bearish:['偏空','var(--down)'],strong_bearish:['強烈偏空','var(--down)']};
    const [biasTx,biasC]=biasMap[ind.overall_bias]||['—','var(--t3)'];
    html+=`<div class="panel card"><div class="panel-body">
      <div class="kv"><span>綜合判斷</span><span style="color:${biasC}">${biasTx}（分數 ${ind.total_score}，共 ${ind.valid_count} 項有效指標）</span></div>
      <div class="kv"><span>EMA排列</span><span>${ind.ema&&ind.ema.valid?ind.ema.alignment+'　'+ind.ema.cross:'—'}</span></div>
      <div class="kv"><span>RSI</span><span>${ind.rsi&&ind.rsi.valid?safeN(ind.rsi.value,1)+'（'+ind.rsi.status+'）':'—'}</span></div>
      <div class="kv"><span>MACD</span><span>${ind.macd&&ind.macd.valid?'柱狀圖 '+safeN(ind.macd.histogram,4):'—'}</span></div>
      <div class="kv"><span>ADX</span><span>${ind.adx&&ind.adx.valid?safeN(ind.adx.value,1)+'　'+ind.adx.trend+(ind.adx.strong?'（強）':''):'—'}</span></div>
      <div class="kv"><span>布林通道</span><span>${ind.bb&&ind.bb.valid?ind.bb.position+(ind.bb.squeeze?'　（擠壓中）':''):'—'}</span></div>
      <div class="kv"><span>成交量</span><span>${ind.volume&&ind.volume.valid?ind.volume.status+'（'+ind.volume.ratio+'x）':'—'}</span></div>
      <div class="kv"><span>壓力／支撐</span><span>${ind.support_resistance&&ind.support_resistance.valid?'壓力 '+safe(ind.support_resistance.nearest_resistance,'—')+'　支撐 '+safe(ind.support_resistance.nearest_support,'—'):'—'}</span></div>
    </div></div>`;
  }

  html+=`<div class="sec-label"><div class="bar"></div><div class="tx">基本面</div></div>`;
  html+=`<div class="panel card"><div class="panel-body">
    <div class="kv"><span>本益比 PE</span><span>${safeN(val.pe,1,'—')}</span></div>
    <div class="kv"><span>殖利率</span><span>${val.yield_pct!==undefined&&val.yield_pct!==null?(+val.yield_pct===0?'0%（未配息）':safeN(val.yield_pct,2)+'%'):'—'}</span></div>
    <div class="kv"><span>股價淨值比 PB</span><span>${safeN(val.pb,2,'—')}</span></div>
    <div class="kv"><span>月營收年增率</span><span style="color:${clr(rev.yoy_pct)}">${rev.yoy_pct!==undefined&&rev.yoy_pct!==null?safeN(rev.yoy_pct,2)+'%':'—'}</span></div>
    <div class="kv"><span>月營收月增率</span><span style="color:${clr(rev.mom_pct)}">${rev.mom_pct!==undefined&&rev.mom_pct!==null?safeN(rev.mom_pct,2)+'%':'—'}</span></div>
    <div class="kv"><span>營收資料期間</span><span>${fmtMinguoYM(rev.period)}${rev.source&&String(rev.source).startsWith('mops')?'　<small style="color:var(--t3)">（公開資訊觀測站）</small>':''}</span></div>
    ${rev.revenue?`<div class="kv"><span>當月營收</span><span>${(rev.revenue/100000).toFixed(2)} 億${rev.revenue_ly?`（去年同月 ${(rev.revenue_ly/100000).toFixed(2)} 億）`:''}</span></div>`:''}
    ${rev.cum_revenue?`<div class="kv"><span>累計營收</span><span>${(rev.cum_revenue/100000).toFixed(1)} 億${rev.cum_yoy_pct!=null?`　累計年增 <span style="color:${clr(rev.cum_yoy_pct)}">${safeN(rev.cum_yoy_pct,2)}%</span>`:''}</span></div>`:''}
    ${revStatusHtml(d.revenue_status)}
    <div class="kv"><span>毛利率變化</span><span style="color:${clr(pq.gross_margin_chg)}">${pq.gross_margin_chg!==undefined&&pq.gross_margin_chg!==null?safeN(pq.gross_margin_chg,2):'—'}</span></div>
    <div class="kv"><span>營益率變化</span><span style="color:${clr(pq.operating_margin_chg)}">${pq.operating_margin_chg!==undefined&&pq.operating_margin_chg!==null?safeN(pq.operating_margin_chg,2):'—'}</span></div>
    <div style="font-size:10.5px;color:var(--t3);margin-top:8px">基本面資料可能有落後（估值／營收非即時），實際期間以「營收資料期間」欄位為準</div>
  </div></div>`;

  html+='<div id="fm-stock"><div class="empty ld"><i class="spin"></i>載入深度分析（法人、融資券、營收、財報、股利）…</div></div>';
  html+=`<div class="sec-label"><div class="bar"></div><div class="tx">重大訊息公告</div></div>`;
  // ★ 2026-11-11 LIVE19：重大訊息來源僅涵蓋上市；上櫃未涵蓋，空清單是「未查核(unknown)」而非「無風險」。
  const _nc=d.material_news_coverage||{};
  if(_nc.covered===false){
    html+=`<div class="panel card"><div class="panel-body"><div class="note-box" style="border-left-color:var(--warn);margin:0"><b>未涵蓋（${fmE(_nc.market||'—')}）</b>：${fmE(_nc.note||'重大訊息公告來源僅涵蓋上市，本檔未查核。')}此處無公告代表「未查核」，不代表「無重大訊息／無風險」。</div></div></div>`;
  }else if(!news.length){
    html+=`<div class="panel card"><div class="panel-body"><div class="empty">已查核上市重大訊息：目前無命中風險關鍵字的公告</div></div></div>`;
  }else{
    html+=`<div class="panel card"><div style="overflow-x:auto"><table class="tbl">
      <thead><tr><th>發言日期</th><th>公告主旨</th></tr></thead>
      <tbody>${news.map(n=>`<tr><td>${safe(n.date)}</td><td style="white-space:normal;color:var(--alert)">${safe(n.subject)}</td></tr>`).join('')}</tbody>
    </table></div></div>`;
  }

  html+=`<div class="sec-label"><div class="bar"></div><div class="tx">近期歷史訊號（近180天）</div></div>`;
  if(!hist.length){
    html+=`<div class="panel card" style="margin-bottom:20px"><div class="panel-body"><div class="empty">近180天無歷史訊號記錄</div></div></div>`;
  }else{
    html+=`<div class="panel card" style="margin-bottom:20px"><div style="overflow-x:auto"><table class="tbl">
      <thead><tr><th>日期</th><th>方向</th><th>分數</th><th>現價</th></tr></thead>
      <tbody>${hist.map(h=>`<tr><td>${toTaipeiStr(h.generated_at)||safe(h.generated_at)}</td><td><span class="tag ${h.direction==='buy'?'green':'red'}">${h.direction==='buy'?'多':'空'}</span></td><td>${safe(h.score)}</td><td>${safeN(h.current_price,2)}</td></tr>`).join('')}</tbody>
    </table></div></div>`;
  }

  el.innerHTML=html;
  try{v4InstInit(el,d);}catch(e){console.error('v4 tabs',e);}
  try{if(info&&info.code)startLiveQuote(info.code);}catch(e){}
  try{loadFmStock(d.code);}catch(e){}
  try{klInit(d);}catch(e){console.error('kline',e);}
  try{finChartInit(d);}catch(e){console.error('fin',e);}
  try{addInstEvents(d.code||(d.info&&d.info.code));}catch(e){}
}

