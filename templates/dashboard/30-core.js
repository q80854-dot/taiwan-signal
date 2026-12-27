/* ★ 2026-12-20 載入效能：全站 fetch 預設逾時。原本大多數 fetch 沒有逾時，外部來源卡住時畫面一直轉圈（本機實測單一請求 2 分鐘以上）。
   後端已改成最多等數秒、等不到回「已存的舊資料（標日期）」或 503＋load_pending；這裡再保底：/api 的 GET 沒有自帶 signal 時，
   20 秒（回測、學習、AI 報告、站主工具 120 秒）沒回應就中止，錯誤訊息是中文（各區塊既有的 catch 會顯示「讀取逾時，請稍後重試」，不顯示假值）。
   自帶 signal 的呼叫（例如 _x6GetOnce 的 15 秒）照原樣。 */
(function(){
  if(window.__tsFetchTO||typeof window.fetch!=='function'||typeof AbortController!=='function')return;
  window.__tsFetchTO=true;
  const _f=window.fetch.bind(window);
  const LONG=/^\/api\/(backtest|learning|admin|diagnostics|backfill|stock_report|report|explain|summary)/;   /* 回測、AI 產生報告等本來就可能較久 */
  window.fetch=function(input,init){
    try{
      const o=init||{};
      if(typeof input!=='string')return _f(input,init);              /* Request 物件（站內沒有用到）照原樣 */
      const path=input.replace(/^https?:\/\/[^/]+/,'');
      const method=String(o.method||'GET').toUpperCase();
      if(method!=='GET'||o.signal||!/^\/api\//.test(path))return _f(input,init);
      const ms=LONG.test(path)?120000:20000;
      const ac=new AbortController();
      const tm=setTimeout(()=>{try{ac.abort(new DOMException('讀取逾時（伺服器超過 '+(ms/1000)+' 秒沒有回應），請稍後重試','TimeoutError'));}catch(e){ac.abort();}},ms);
      return _f(input,Object.assign({},o,{signal:ac.signal})).then(r=>{
        /* 回應標頭已到：讀內文最多再給 10 秒，之後中止（讀完就清掉計時，不影響已完成的請求） */
        clearTimeout(tm);
        const t2=setTimeout(()=>{try{ac.abort(new DOMException('讀取逾時，請稍後重試','TimeoutError'));}catch(e){ac.abort();}},10000);
        const done=()=>clearTimeout(t2);
        ['json','text','blob','arrayBuffer'].forEach(k=>{const fn=r[k];if(typeof fn==='function')r[k]=function(){return fn.apply(r,arguments).finally(done);};});
        return r;
      },e=>{clearTimeout(tm);throw e;});
    }catch(e){return _f(input,init);}
  };
})();
/* 2026-12-03 資安稽核：行內 onclick 只放代號字元（防字串跳脫）；外部連結只接受 http/https */
const jsA=v=>String(v==null?'':v).replace(/[^0-9A-Za-z._\-]/g,'');
const safeU=u=>/^https?:\/\//i.test(String(u||'').trim())?String(u).trim():'#';
let _state=null,_signals=[],_eqChart=null;
// 2026-10-08 安全性：safe() 會被插進 innerHTML，外部資料（公告標題、股名、來源說明）一律做 HTML 跳脫，避免 XSS
const escH=v=>String(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
const _unescH=v=>String(v).replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&amp;/g,'&');
const safe=(v,fb='—')=>(v===null||v===undefined||v===''||v!==v)?fb:(typeof v==='string'?escH(v):v);
const safeN=(v,d=2,fb='—')=>{const n=parseFloat(v);return isNaN(n)?fb:n.toFixed(d);};
const chgStr=(c,u='%')=>{const n=parseFloat(c);if(isNaN(n))return '—';return(n>=0?'+':'')+n.toFixed(2)+u;};
// ★ 修正：2026-09-29——參考凱基證券官網大盤ticker的配色慣例重新核對：台股
// 慣例是「紅漲藍跌」，不是西方常見的「綠漲紅跌」。原本這裡沿用西方配色
// （漲用綠色、跌用紅色），對習慣台股報價的使用者來說反而是相反、容易誤判
// 漲跌方向。改用 --up（紅）/--down（藍）兩個語意變數，跟「系統狀態正常」
// 用的 --ok（綠，跟價格漲跌完全脫鉤）分開，避免同一個綠色在畫面上同時代表
// 「上漲」跟「系統正常」兩種不同意思。
const clr=(v)=>v>0?'var(--up)':v<0?'var(--down)':'var(--t3)';
const setEl=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=typeof v==='string'?_unescH(v):v;};
const setHtml=(id,v)=>{const e=document.getElementById(id);if(e)e.innerHTML=v;};
const setColor=(id,c)=>{const e=document.getElementById(id);if(e)e.style.color=c;};

// ★ 修正：2026-09-19——舊版把後端傳來的 UTC ISO 時間字串直接切片印出（例如
// last_scan_time.slice(11,16)+' UTC'），跟畫面右上角即時跳動的台北時間時鐘
// 顯示在同一頁，兩者時區不同、又沒有標示清楚，非常容易讓人誤讀「現在幾點」
// 或誤以為資料比實際更舊/更新。這裡統一用這兩個 helper 把任何 ISO 時間字串
// 轉成台北時間文字，以及算出「距離現在幾分鐘/幾小時」，全站時間顯示只走這裡。
function taipeiParts(iso){
  const d=new Date(iso);
  if(isNaN(d.getTime()))return null;
  // Intl.DateTimeFormat 用 formatToParts 逐欄位取值，避免依賴 toLocaleString
  // 組出來的完整字串格式（不同瀏覽器/locale 標點符號、AM/PM 位置不保證一致，
  // 直接切字串容易切錯）。
  const fmt=new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
  const parts={};
  fmt.formatToParts(d).forEach(p=>{parts[p.type]=p.value;});
  return parts;
}
// ★ 新增：2026-09-29——回傳「現在台北時間」的西元日期字串（YYYY-MM-DD），
// 用來跟後端回傳的 quote_trading_date 比對，判斷使用者現在看到的成交量／
// 價格資料是不是「今天」收盤後的資料，還是 TWSE/TPEX 官方尚未更新、其實
// 是前幾個交易日的舊資料（這是正常現象，不代表張數算錯）。
let _lqTimer=null;
function _mktOpenNow(){
  try{const p=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Taipei',weekday:'short',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date());
  const g=t=>p.find(x=>x.type===t).value;const m=(+g('hour'))*60+(+g('minute'));
  return !['Sat','Sun'].includes(g('weekday'))&&m>=540&&m<=815;}catch(e){return false;}
}
/* ★ 2026-12-22 OWNER-1222-MIS-OWNER-ONLY：取得證交所授權前，盤中即時資料只給站主；會員與訪客看到這段說明與官方連結 */
const IA_MIS='https://mis.twse.com.tw/stock/index.jsp';
function iaRestricted(j){return !!(j&&j.restricted);}
function iaNoteHTML(sm){return `<div class="ia-note" style="font-size:${sm?11:12}px;color:var(--t3);margin-bottom:8px;line-height:1.6">盤中即時行情目前僅站主可見，請至 <a href="${IA_MIS}" target="_blank" rel="noopener noreferrer">證交所基本市況報導</a> 查看；本站顯示官方盤後資料，日期以標示為準。</div>`;}
/* ★ 2026-12-26 OWNER-1226-DATA-SCOPE：研究級來源（國際行情、VIX、分析師共識）只供站主研究；會員與訪客拿到的回應帶 research_only，
   畫面據此改顯示官方資料或這段說明，不顯示成「暫無」或缺值 */
function roOnly(j){return !!(j&&j.research_only===true);}
function roHas(mo,k){return !!(mo&&Array.isArray(mo.research_only)&&mo.research_only.indexOf(k)>=0);}
function roNoteHTML(what,sm){return `<div class="ro-note" style="font-size:${sm?11:12}px;color:var(--t3);line-height:1.6">${what||'這項資料'}的來源條款不開放對外提供，目前只供站主研究使用。</div>`;}
async function liveQuote(code){
  const box=document.getElementById('live-quote');if(!box){clearInterval(_lqTimer);return;}
  try{
    const r=await fetch('/api/quote/'+encodeURIComponent(code),{cache:'no-store'});const q=await r.json();
    if(code!==_lqCode||!box.isConnected)return;      /* ★ 2026-12-03：已改看別檔，舊報價不寫入 */
    if(iaRestricted(q)){box.innerHTML=iaNoteHTML();clearInterval(_lqTimer);return;}
    if(!q.ok){box.innerHTML=`<div style="font-size:12px;color:var(--warn);margin-bottom:8px">⚠ 即時報價目前抓不到。下方價格是官方收盤後資料，不是即時價。</div>`;return;}
    const cp=q.change_pct;
    box.innerHTML=`<div style="font-size:13px;margin-bottom:8px;padding:8px 10px;border:1px solid var(--line);border-radius:6px">📡 <b>${q.live?'盤中即時':'最新成交'}</b>　<span style="font-size:16px;font-weight:700">${safeN(q.price,2)}</span>　<span style="color:${clr(cp)}">${cp!==null&&cp!==undefined?(cp>0?'+':'')+cp+'%':''}</span>　<span style="color:var(--t3);font-size:11px">${safe(q.date)} ${safe(q.time)}｜來源：${safe(q.source)}${q.live?'｜盤中每 15 秒更新':''}</span></div>`;
  }catch(e){if(code===_lqCode)box.innerHTML='<div style="font-size:12px;color:var(--warn);margin-bottom:8px">⚠ 即時報價載入失敗</div>';}
}
let _lqCode=null;
function startLiveQuote(code){
  clearInterval(_lqTimer);_lqCode=code;liveQuote(code);
  _lqTimer=setInterval(()=>{if(!document.getElementById('live-quote')){clearInterval(_lqTimer);return;}if(!document.hidden&&_mktOpenNow())liveQuote(code);},15000);
}
function todayISO(){
  const fmt=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit'});
  return fmt.format(new Date()); // en-CA locale 固定輸出 YYYY-MM-DD
}
function toTaipeiStr(iso){
  if(!iso)return null;
  try{
    const p=taipeiParts(iso);
    if(!p)return null;
    const hh=p.hour==='24'?'00':p.hour;
    return `${p.month}/${p.day} ${hh}:${p.minute}`;
  }catch(e){return null;}
}
function toTaipeiHM(iso){
  if(!iso)return null;
  try{
    const p=taipeiParts(iso);
    if(!p)return null;
    const hh=p.hour==='24'?'00':p.hour;
    return `${hh}:${p.minute}`;
  }catch(e){return null;}
}
function ageMinutes(iso){
  if(!iso)return null;
  const d=new Date(iso);
  if(isNaN(d.getTime()))return null;
  return Math.max(0,Math.round((Date.now()-d.getTime())/60000));
}
function ageLabel(mins){
  if(mins===null||mins===undefined)return '—';
  if(mins<1)return '剛剛';
  if(mins<60)return mins+'分鐘前';
  return Math.floor(mins/60)+'小時前';
}
// 全站資料新鮮度徽章：綠(<=6分鐘，對齊後端 market_overview 5分鐘快取)／
// 黃(<=20分鐘，可能是盤後或快取延遲)／紅(更久，或完全沒抓到資料，提醒使用者
// 現在看到的數字可能不是最新的，而不是讓使用者誤以為系統一直都是即時的)。
/* 2026-12-03（資管稽核 P0）：fetched_at 是系統最後一次向來源確認的時間，不是行情時間。收盤後／盤前改先標
   「行情 {資料日} 收盤」，再附系統確認時間，避免把前一段時間的收盤數字看成剛剛的即時行情。 */
function updateFreshBadge(iso,st){
  const dot=document.getElementById('fresh-dot'),txt=document.getElementById('fresh-text');
  if(!dot||!txt)return;
  const mins=ageMinutes(iso);
  if(mins===null){dot.className='fresh-dot';txt.textContent='資料時間未知';return;}
  dot.className='fresh-dot '+(mins<=6?'ok':mins<=20?'warn':'stale');
  const open=!!(st&&(st.market_session||{}).is_open),tw=((((st||{}).market_overview||{}).index||{}).twii)||{};
  const qd=tw.date&&tw.price!=null?String(tw.date).slice(5,10).replace('-','/'):'';
  const hm=(toTaipeiStr(iso)||'—').replace(/^\d{1,2}\/\d{1,2}\s*/,'');
  txt.textContent=(!open&&qd)?('行情 '+qd+' 收盤（'+hm+' 已確認）'):('資料 '+(toTaipeiStr(iso)||'—')+'（'+ageLabel(mins)+'）');
}

// Clock
function updateClock(){
  const tw=new Date(new Date().toLocaleString('en-US',{timeZone:'Asia/Taipei'}));
  document.getElementById('tw-time').textContent=tw.toLocaleTimeString('zh-TW',{hour12:false})+' 台北';
  try{const mp=document.getElementById('mkt-pill'),h=tw.getHours()*60+tw.getMinutes(),wd=tw.getDay();
    // 國定假日／週末休市以伺服器（含官方假日清單）為準，純前端時間判斷不知道連假，會把假日誤顯示為「盤中」
    const closed=window._mktClosed===true;
    const open=!closed&&wd>=1&&wd<=5&&h>=540&&h<=810,pre=!closed&&wd>=1&&wd<=5&&h>=510&&h<540;
    mp.className='mkt-pill'+(open?' open':'');
    document.getElementById('mkt-txt').textContent=closed?'休市':(open?'台股盤中':(pre?'即將開盤':(wd>=1&&wd<=5&&h>810?'已收盤':'休市')));}catch(e){}
}
setInterval(updateClock,1000);updateClock();
// 向伺服器取得權威的交易時段（含國定假日），供上方時鐘藥丸判斷是否休市
// 2026-12-06：公開 API 共用請求。同一網址同時只發一筆，完成後 ttl 毫秒內直接沿用同一份回應；失敗不沿用。
//   未登入首頁原本 pulse、summary 各送兩次（時鐘列與登入牆、背後的訊號頁各自發）。回應物件是共用的，呼叫端不可改動它。
const _pubReq={};
function pubJSON(url,ttl){
  const c=_pubReq[url];
  if(c&&(c.pending||Date.now()-c.t<(ttl||0)))return c.p;
  const e={pending:true,t:0};
  e.p=fetch(url,{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error('HTTP '+r.status);return r.json();})
    .then(j=>{e.pending=false;e.t=Date.now();return j;},err=>{if(_pubReq[url]===e)delete _pubReq[url];throw err;});
  _pubReq[url]=e;return e.p;
}
function refreshMktStatus(){
  pubJSON('/api/public/pulse',5000).then(j=>{
    window._mktClosed=(j&&(j.session==='holiday'||j.session==='weekend'))||false;
    updateClock();
  }).catch(()=>{});
}
refreshMktStatus();setInterval(()=>{if(!document.hidden&&!document.getElementById('login-wall'))refreshMktStatus();},60000);   // 登入牆蓋住時鐘列時不輪詢

// Nav
/* 2026-12-04 設計觀察員 #30：麵包屑分組與左側選單一致（報告、市場、站主工具） */
const PAGE_META={"etf":["市場","依類型、成交金額、規模找 ETF，附追蹤指數與近期除息"],"compare":["市場","2 到 4 檔股票並排，看同期漲跌、估值、營收與法人買賣"],"settings":["關於","調整畫面顯示方式：配色、版型、密度、自選股預設；只影響你的畫面，不影響訊號與推播"],"feedback":["關於","回報錯誤、資料問題或功能建議，處理進度會顯示在這裡"],"fbadmin":["站主工具","會員回報的問題與處理狀態（站主）"],"signals": ["交易", "每日盤後掃描產生的多空訊號，附進場、停損、停利與追高風險"], "positions": ["交易", "追蹤中的訊號部位：R 倍數、離停損距離、持有天數與移動停損建議"], "watchlist": ["交易", "你的自選股清單、報價、交易警示與到價提醒"], "events": ["交易", "訊號、風險事件與系統通知"], "marketoverview": ["市場", "大盤指數、市場廣度、期交所籌碼、漲跌家數與產業排行"], "rank": ["市場", "漲跌幅、成交金額、三大法人買賣超排行與產業熱度"], "market": ["市場", "大盤環境評分、各類股建議與掃描股票池概況"], "instrument": ["市場", "個股 K 線、技術指標、籌碼、基本面與同產業比較"], "report": ["報告", "每日盤後重點整理"], "news": ["報告", "上市公司重大訊息公告，命中風險關鍵字者特別標示"], "freshness": ["報告", "每一項資料目前的日期、應有日期與來源"], "risk": ["風控與績效", "持倉風險、產業集中度與總風險金額"], "autopsy": ["風控與績效", "逐筆檢討停損出場的原因，找出可改善的條件"], "history": ["風控與績效", "所有已發出訊號的完整紀錄與結果"], "perf": ["風控與績效", "勝率、損益、最大回撤與資金曲線"], "radar": ["市場", "用月營收與估值找出基本面轉強的公司"], "calendar": ["市場", "總經數據、除權息、法說會、月營收與處置注意股，台北時間"], "learning": ["站主工具", "策略參數學習與影子追蹤（站主）"], "audit": ["站主工具", "資料來源稽核與品質檢查（站主）"], "backtest": ["站主工具", "單檔與全市場歷史回測（站主）"], "health": ["站主工具", "系統健康狀態與設定（站主）"], "diag": ["站主工具", "系統診斷資訊（站主）"], "members": ["站主工具", "會員數、登入紀錄與帳號管理（站主）"], "guide": ["關於", "系統功能與操作說明"], "method": ["關於", "訊號方法論、資料來源與風險聲明"]};
const TITLES={settings:'個人設定',feedback:'問題回報',fbadmin:'回報管理',freshness:'資料更新狀態',learning:'策略學習',health:'系統檢查與設定',audit:'資料稽核',radar:'基本面雷達',compare:'個股比較',etf:'ETF 專區',calendar:'財經日曆',positions:'持倉追蹤',autopsy:'停損解剖',events:'通知中心',overview:'總覽',signals:'今日訊號',watchlist:'自選股',history:'交易歷史',perf:'績效分析',market:'市場環境',news:'重大訊息公告',instrument:'個股研究',marketoverview:'市場總覽',rank:'排行榜',method:'方法論與風險聲明',guide:'使用說明',risk:'風險管理',report:'每日報告',backtest:'績效回測',diag:'系統診斷',members:'會員統計'};
let _marketOverviewLoaded=false;
async function fetchCalendar(){
  const esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  try{
    const d=await (await fetch('/api/calendar')).json();
    const ex=(d.ex&&d.ex.items)||[],mineTag=m=>m?' <span style="color:var(--alert);font-weight:700">持倉</span>':'';
    document.getElementById('cal-ex').innerHTML=ex.length?ex.slice(0,80).map(x=>`<tr><td>${esc(x.date.slice(5))}</td><td>${esc(x.code)} ${esc(x.name)}${mineTag(x.mine)}</td><td>${esc(x.type)||'—'}</td><td>${esc(x.cash)||'—'}</td></tr>`).join(''):`<tr><td colspan="4" style="text-align:center;padding:16px;color:var(--t3)">${(d.ex&&d.ex.error)?'資料源本次抓取失敗':'未來 3 週無除權息'}</td></tr>`;
    document.getElementById('cal-ex-note').textContent=((d.ex&&d.ex.source)||'')+((d.ex&&d.ex.errors&&d.ex.errors.length)?'　⚠ 部分資料源暫時抓取失敗，稍後會自動重試':'');
    const w=d.watch||{},rows=[...(w.disposal||[]).map(x=>['處置',x]),...(w.attention||[]).map(x=>['注意',x])];
    document.getElementById('cal-watch').innerHTML=rows.length?rows.slice(0,120).map(([k,x])=>`<tr><td>${k}</td><td>${esc(x.code)} ${esc(x.name)}${mineTag(x.mine)}</td><td style="font-size:11px">${esc(x.period)} ${esc(x.reason)}${x.stale_as_of?` <span style="color:var(--t3)">（沿用 ${esc(String(x.stale_as_of).slice(5).replace('-','/'))} 名單）</span>`:''}</td></tr>`).join(''):'<tr><td colspan="3" style="text-align:center;padding:16px;color:var(--t3)">目前無資料</td></tr>';
    document.getElementById('cal-watch-note').textContent=w.source||'';
  }catch(e){document.getElementById('cal-ex').innerHTML='<tr><td colspan="4" style="text-align:center;padding:16px;color:var(--t3)">載入失敗</td></tr>';}
}
async function fetchRisk(){
  const esc=x=>escH(x==null?'':x),f0=n=>Math.round(n||0).toLocaleString();  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  try{
    const r=await fetch('/api/positions');if(!r.ok)throw new Error(r.status);   /* 12/05：讀不到不可顯示成 0 檔 */
    const d=await r.json(),ps=d.open||[];
    const tot=ps.reduce((a,p)=>a+(+p.risk_twd||0),0),by={};
    ps.forEach(p=>{const k=p.sector||'未分類';(by[k]=by[k]||{n:0,r:0});by[k].n++;by[k].r+=(+p.risk_twd||0);});
    const rows=Object.entries(by).sort((a,b)=>b[1].r-a[1].r),top=rows[0];
    const rn=ps.map(p=>p.r_now).filter(x=>x!=null),avgR=rn.length?rn.reduce((a,b)=>a+b,0)/rn.length:null;
    document.getElementById('risk-kpi').innerHTML=[
      ['持倉檔數',ps.length,'最多 5 檔'],['總風險金額','TWD '+f0(tot),'若全數從進場價觸及停損的估計損失（未含費用/跳空）'],
      ['最大產業占比',top&&tot?Math.round(top[1].r/tot*100)+'%':'—',top?esc(top[0]):''],['平均 R',avgR==null?'—':(avgR>=0?'+':'')+avgR.toFixed(2),'目前未實現']
    ].map(k=>`<div class="kpi"><div class="kpi-label">${k[0]}</div><div class="kpi-val">${k[1]}</div><div class="kpi-sub">${k[2]}</div></div>`).join('');
    document.getElementById('risk-sec').innerHTML=rows.length?rows.map(([k,v])=>{const pc=tot?v.r/tot*100:0;return `<tr><td>${esc(k)}</td><td>${v.n}</td><td>${f0(v.r)}</td><td>${pc.toFixed(0)}%</td><td><div style="height:8px;background:var(--s3);border-radius:4px"><div style="height:100%;width:${pc}%;background:${pc>50?'var(--alert)':'var(--accent)'};border-radius:4px"></div></div></td></tr>`}).join(''):'<tr><td colspan="5" style="text-align:center;padding:20px;color:var(--t3)">目前沒有持倉</td></tr>';
    document.getElementById('risk-pos').innerHTML=ps.length?ps.map(p=>{const r=p.r_now;return `<tr><td>${esc(p.code)} ${esc(p.name)}</td><td>${esc(p.sector)||'—'}</td><td>${p.last!=null?(+p.last).toFixed(2):'—'}</td><td>${p.stop!=null?(+p.stop).toFixed(2):'—'}</td><td>${p.cushion_pct!=null?p.cushion_pct.toFixed(1)+'%':'—'}</td><td style="color:${r>=0?'var(--up)':'var(--down)'};font-weight:700">${r==null?'—':(r>=0?'+':'')+r.toFixed(2)+'R'}</td><td>${f0(p.risk_twd)}</td></tr>`}).join(''):'<tr><td colspan="7" style="text-align:center;padding:20px;color:var(--t3)">目前沒有持倉</td></tr>';
  }catch(e){document.getElementById('risk-kpi').innerHTML='<div class="empty">載入失敗</div>';   /* 12/05：不留上次的表格 */
    const fl=n=>`<tr><td colspan="${n}" style="text-align:center;padding:20px;color:var(--t3)">持倉資料暫時讀不到</td></tr>`;
    document.getElementById('risk-sec').innerHTML=fl(5);document.getElementById('risk-pos').innerHTML=fl(7);}
}
// ★ 2026-10-16：每日詳細市場報告（盤前／盤後，含美股／原油／匯率／利率＋AI 分析）
window._rpKind=window._rpKind||'postmarket';
function rpTab(kind){
  window._rpKind=kind;
  document.getElementById('rp-tab-premarket').classList.toggle('on',kind==='premarket');
  document.getElementById('rp-tab-postmarket').classList.toggle('on',kind==='postmarket');
  const lg=document.getElementById('rp-legacy'); if(lg)lg.hidden=(kind!=='postmarket');
  fetchDailyReport(kind);
  if(kind==='postmarket')fetchReport();
}
/* 12/06 Codex 審查：新版報告頁的按鈕要重建「目前這一區」的場次（傳入 kind），並依回應告知成功或失敗 */
/* 12/20 UI 稽核：重建會呼叫 AI，連點會送出多個重建請求 → 產生中再按只提示 */
async function rpRebuild(kind){
  if(window._rpBusy){if(typeof toast==='function')toast('報告正在重新產生，請稍候');return;}
  window._rpBusy=1;try{await rpRebuild0(kind);}finally{window._rpBusy=0;}
}
async function rpRebuild0(kind){
  kind=kind||window._rpKind;
  const d=document.getElementById('rp-detail');if(d)d.innerHTML='<div class="empty">重新產生中，請稍候…</div>';
  let ok=false,code='';
  try{const r=await fetch('/api/report/'+kind+'/rebuild',{method:'POST',headers:TS_H});ok=r.ok;if(!ok){try{code=((await r.json())||{}).code||'';}catch(e){}}}catch(e){}
  const kn=kind==='premarket'?'盤前':'盤後';
  if(typeof toast==='function')toast(ok?`${kn}報告已重新產生`:code==='report_save_failed'?`${kn}報告已產生但存檔失敗，畫面仍是舊版，請稍後再試`:`${kn}報告重新產生失敗，請稍後再試`);
  if((window._rpKind||'postmarket')===kind){fetchDailyReport(kind);if(kind==='postmarket')fetchReport();}   /* 等待期間已切到另一場次就不覆蓋 */
  if(typeof r7Load==='function'&&typeof _x7!=='undefined'&&_x7.rk===kind){if(ok)_x7.rd=null;try{r7Load();}catch(e){}}   /* 重建產生的是今天的報告：回到最新一份 */
}
async function fetchDailyReport(kind){
  const esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  const box=document.getElementById('rp-detail');if(!box)return;
  const seq=window._rpSeq=(window._rpSeq||0)+1;   /* 快速切換盤前／盤後時，只採用最後一次請求的結果 */
  let d;try{d=await fetch('/api/report/'+kind,{cache:'no-store'}).then(r=>r.json().catch(()=>null).then(j=>(j&&typeof j==='object')?((!r.ok&&!j.error)?Object.assign({},j,{error:'http_'+r.status}):j):{error:'bad_response_'+r.status}));}catch(e){if(seq===window._rpSeq)box.innerHTML='<div class="empty">報告載入失敗</div>';return;}
  if(seq!==window._rpSeq)return;
  if(!d||!d.ok||!d.report){box.innerHTML='<div class="empty">'+esc((d&&d.msg)||(d&&d.error?'報告讀取失敗，請稍後再試':'報告尚未產生'))+'</div>';return;}   /* UI5 審查 12/06：503 不說成「尚未產生」 */
  const r=d.report,f=r.facts||{},kindZh=kind==='premarket'?'盤前':'盤後';
  // 數據卡：每個 section 一塊，紅漲綠跌（台股慣例）
  const col=c=>c==null?'var(--t3)':(c>=0?'var(--up)':'var(--down)');
  const card=(sec)=>`<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><div class="bar"></div><span class="panel-title">${esc(sec.title)}</span></div>
    <div class="panel-body"><div class="rp-grid">${(sec.items||[]).map(it=>`<div class="rp-stat"><div class="rp-k">${esc(it.label)}</div><div class="rp-v${it.value==='暫無'?' rp-na':''}">${esc(it.value)}</div>${it.chg?`<div class="rp-c" style="color:${col(it.raw_chg)}">${esc(it.chg)}</div>`:'<div class="rp-c"></div>'}</div>`).join('')}</div></div></div>`;
  const cards=(f.sections||[]).map(card).join('');
  // 分析敘述：把【標題】轉成小標、導言強調，其餘為段落（_rpNarrHtml 全程 escape，避免注入）
  const narr=_rpNarrHtml(r.narrative);
  const srcBadge=r.narrative_source==='ai'
    ?`<span class="rp-badge rp-ai">AI 分析${r.model?'（'+esc(r.model)+'）':''}</span>`
    :`<span class="rp-badge rp-rule">規則式摘要</span>`;
  const miss=(r.missing&&r.missing.length)?`<div class="note-box" style="margin:10px 0">本次無法取得（已標暫無、未以舊值充數）：${r.missing.map(esc).join('、')}</div>`:'';
  box.innerHTML=`<div class="mast" style="grid-template-columns:1fr"><div class="say"><b>${esc(r.date)} ${kindZh}市場報告</b>
      <small>產生時間 ${esc(r.generated_at)}（台北）　${srcBadge}</small></div></div>
    <div class="rp-narr">${narr||'<p class="empty">暫無分析內容</p>'}</div>
    ${miss}
    <div class="sec-label"><div class="bar"></div><div class="tx">市場數據（來源：${r.member_view?'證交所、櫃買中心':'官方／yfinance'}，延遲資料）</div></div>
    ${cards}`;
}
async function fetchReport(){
  const esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  try{
    const [st,br,sc,ps]=await Promise.all([fetch('/api/state').then(r=>r.json()),fetch('/api/market/breadth').then(r=>r.json()).catch(()=>({})),fetch('/api/market/sectors').then(r=>r.json()).catch(()=>({})),(document.documentElement.classList.contains('is-owner')?fetch('/api/positions').then(r=>r.json()).catch(()=>({})):Promise.resolve({}))]);
    const mo=st.market_overview||{},fn=(mo.foreign&&typeof mo.foreign.net_buy_twd==='number'&&isFinite(mo.foreign.net_buy_twd))?mo.foreign.net_buy_twd:null,sigs=st.active_signals||[],open=ps.open||[];
    const adv=br.advancers,dec=br.decliners;
    const kpi=document.getElementById('rp-kpi');if(kpi)kpi.innerHTML=[
      ['市場情緒',esc(st.sentiment_score),esc(st.sentiment_zh)+((mo.sentiment_missing||[]).length?'（缺 '+esc(mo.sentiment_missing.join('、'))+'，分數不計算）':'')],['外資買賣超',fn==null?'—':(fn>=0?'+':'−')+Math.abs(fn/1e8).toFixed(0)+' 億','外資及陸資（不含自營）'],
      ['上漲／下跌家數',adv!=null?adv+' / '+dec:'—',br.date?('官方 '+esc(br.date)):''],['漲停／跌停',br.limit_up!=null?br.limit_up+' / '+br.limit_down:'—','']
    ].map(k=>`<div class="kpi"><div class="kpi-label">${k[0]}</div><div class="kpi-val">${k[1]}</div><div class="kpi-sub">${k[2]}</div></div>`).join('');
    const secs=(sc.sectors||[]).filter(x=>x.n>=8&&x.sector!=='其他'),row=x=>`<div class="kv"><span>${esc(x.sector)}（${x.n}）</span><span style="color:${x.avg_change_pct>=0?'var(--up)':'var(--down)'}">${x.avg_change_pct>=0?'+':''}${x.avg_change_pct}%</span></div>`;
    const rt=document.getElementById('rp-top');if(rt)rt.innerHTML=secs.slice(0,5).map(row).join('')||'<div class="empty">無資料</div>';
    const rb=document.getElementById('rp-bot');if(rb)rb.innerHTML=secs.slice(-5).reverse().map(row).join('')||'<div class="empty">無資料</div>';
    const rsig=document.getElementById('rp-sig');if(rsig&&!document.documentElement.classList.contains('is-owner'))rsig.innerHTML='';   /* 方案 B：今日訊號與持倉只給站主 */
    if(rsig&&document.documentElement.classList.contains('is-owner'))rsig.innerHTML=(sigs.length?'<div style="margin-bottom:10px"><b>今日訊號</b></div>'+sigs.map(s=>`<div class="kv"><span>${esc(s.code||'')} ${esc(s.name||'')}　${s.direction==='sell'?'做空':'做多'}</span><span>評分 ${esc(s.score)}　進場 ${esc(s.entry_price||s.entry||'')}</span></div>`).join(''):'<div style="color:var(--t3)">今日沒有新訊號</div>')+
      (open.length?'<div style="margin:16px 0 10px"><b>持倉</b></div>'+open.map(p=>`<div class="kv"><span>${esc(p.code)} ${esc(p.name)}</span><span style="color:${(p.r_now||0)>=0?'var(--up)':'var(--down)'}">${p.r_now==null?'—':(p.r_now>=0?'+':'')+p.r_now.toFixed(2)+'R'}</span></div>`).join(''):'');
    const note=document.getElementById('rp-note');if(note)note.textContent='本報告由系統根據公開資料自動彙整，僅供研究參考，不構成投資建議。官方統計常晚一天公布，日期以卡片標示為準。';
  }catch(e){}
}
async function addInstEvents(code){
  try{
    const c=String(code||'').split('.')[0];if(!c)return;
    const d=await (await fetch('/api/calendar')).json(),ev=[];
    (d.ex&&d.ex.items||[]).filter(x=>x.code===c).forEach(x=>ev.push(`除${esc2(x.type)||'權息'}日 ${x.date}${x.cash&&x.cash!=='0'?'（現金股利 '+esc2(x.cash)+'）':''}`));
    ['disposal','attention'].forEach(k=>(d.watch&&d.watch[k]||[]).filter(x=>x.code===c).forEach(x=>ev.push((k==='disposal'?'處置股：':'注意股：')+esc2(x.period)+' '+esc2(x.reason)+(x.stale_as_of?'（沿用 '+esc2(String(x.stale_as_of).slice(5).replace('-','/'))+' 名單）':''))));
    if(!ev.length)return;
    const el=document.getElementById('inst-result');if(!el)return;
    const b=document.createElement('div');b.className='note-box';b.style.cssText='margin-bottom:12px;border-left-color:var(--warn)';
    b.innerHTML='<b>近期事件</b>　'+ev.join('；');el.insertBefore(b,el.firstChild);
  }catch(e){}
}
function esc2(x){return escH(x==null?'':x);}
/* 2026-12-04 審查：會員頁的載入錯誤只顯示中文訊息；瀏覽器自己丟的英文錯誤（Failed to fetch、Unexpected token…）改固定中文 */
function _uMsg(e){const m=String((e&&e.message)||'');return /[\u4e00-\u9fff]/.test(m)?m:'連線不穩，稍後會自動重試';}  /* 2026-11-28 資安稽核：由剝除 <>& 改為完整 HTML 實體轉義（含引號），文字情境視覺不變、屬性情境防引號跳脫 */
var _gsT=null,_gsSel=-1,_gsItems=[],_gsState='';   /* _gsState：''查詢中／ok／none 找不到／emerging 興櫃／err 搜尋失敗 */
/* 2026-12-06 版面檢查：.x-sc 表格容器依實際剩餘捲動距離加 xl／xr，CSS 在還能捲的那一側淡出內容。
   捲動、視窗大小、內容重繪、頁面切換、展開收合都會重算；同一畫格只算一次。 */
function x9ScSync(){const es=[...document.querySelectorAll('.x-sc')],st=es.map(e=>{const m=e.scrollWidth-e.clientWidth,l=e.scrollLeft;return [m>1&&l>1,m>1&&l<m-1];});   /* 先全部讀完再寫，避免讀寫交錯造成多次重排 */
  es.forEach((e,i)=>{e.classList.toggle('xl',st[i][0]);e.classList.toggle('xr',st[i][1]);});}
var _x9ScQ=0;function x9ScQ(){if(_x9ScQ)return;_x9ScQ=requestAnimationFrame(()=>{_x9ScQ=0;x9ScSync();});}
function _x9ScOwn(m){if(m.type!=='attributes'||m.attributeName!=='class')return false;   /* 只略過 x9ScSync 自己加減 xl／xr 造成的變化；容器其他 class（例如展開 open）照樣重算 */
  const k=v=>String(v||'').split(/\s+/).filter(c=>c&&c!=='xl'&&c!=='xr').sort().join(' ');return k(m.oldValue)===k(m.target.getAttribute('class'));}
try{document.addEventListener('scroll',e=>{const t=e.target;if(t&&t.classList&&t.classList.contains('x-sc'))x9ScQ();},{capture:true,passive:true});
  window.addEventListener('resize',x9ScQ,{passive:true});document.addEventListener('toggle',x9ScQ,true);
  new MutationObserver(ms=>{for(const m of ms){if(_x9ScOwn(m))continue;x9ScQ();return;}}).observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeOldValue:true,attributeFilter:['class','style','hidden','open','data-theme']});}catch(e){}
