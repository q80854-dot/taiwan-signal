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
  const el=document.getElementById('inst-result');el.dataset.code='';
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
  /* 12/21 外部審查 E13：整區只有一行「查詢中」→ 加上代號價格列、K 線、分頁三段骨架，讓使用者知道版面會長怎樣 */
  el.innerHTML='<div class="empty ld" role="status"><i class="spin"></i>查詢中…<small id="ld-hint"></small></div><div class="skel-wrap inst-skel" aria-hidden="true"><i class="skel"></i><i class="skel s2"></i></div><div class="skel-wrap inst-skel" aria-hidden="true" style="min-height:220px"><i class="skel"></i><i class="skel s2"></i><i class="skel"></i></div><div class="skel-wrap inst-skel" aria-hidden="true"><i class="skel s2"></i></div>';
  setTimeout(()=>{const h=document.getElementById('ld-hint');if(h)h.textContent='首次查詢這檔股票需要下載歷史 K 線，約 10–30 秒，之後會很快。';},5000);
  try{
    let d=await rsJson('/api/instruments/'+encodeURIComponent(ticker));
    /* ★ 2026-12-20 載入效能：後端最多等約 8 秒，外部來源慢時回 pending（背景繼續組裝）；自動再查最多 3 次（間隔 4 秒），
       仍讀不到才顯示可重試的訊息（不顯示空白或假值） */
    for(let k=0;k<3&&d&&d.pending&&my===_instSeq;k++){
      const h=document.getElementById('ld-hint');if(h)h.textContent='外部資料來源回應較慢，背景繼續讀取中，稍後自動再試（第 '+(k+1)+' 次）…';
      await new Promise(r=>setTimeout(r,4000));
      if(my!==_instSeq)return;
      d=await rsJson('/api/instruments/'+encodeURIComponent(ticker));
    }
    if(my!==_instSeq)return;            /* 使用者已改查別檔 */
    if(d.error){el.innerHTML=d.pending||d.load_failed||d._srv?failBox('這檔股票暫時讀不到',esc2(d.error),'fetchInstrument()'):`<div class="empty">${esc2(d.error)}</div>`;return;}
    renderInstrument(d);
    instSetHash(d.code);
    mountStockAIReport(d.code);
  }catch(e){console.error(e);if(my===_instSeq)el.innerHTML=failBox('這檔股票暫時讀不到','連線或伺服器這次沒有回應，不代表沒有這檔資料。','fetchInstrument()');}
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
    <button class="btn" id="inst-ai-btn" style="margin-left:auto" onclick="loadStockReport('${jsA(code)}',true)">產生 AI 財報整理</button></div>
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
    ${r.narrative_source==='ai'?'':`<div style="margin-top:8px"><button class="btn" onclick="loadStockReport('${jsA(code)}',true)">重新產生</button></div>`}`;   /* 12/17：AI 版當天快取，不顯示無作用的重新產生 */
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

