/* ★ 2026-12-20 載入效能：全站 fetch 預設逾時。原本大多數 fetch 沒有逾時，外部來源卡住時畫面一直轉圈（本機實測單一請求 2 分鐘以上）。
   後端已改成最多等數秒、等不到回「已存的舊資料（標日期）」或 503＋load_pending；這裡再保底：/api 的 GET 沒有自帶 signal 時，
   20 秒（回測、學習、AI 報告、站主工具 120 秒）沒回應就中止，錯誤訊息是中文（各區塊既有的 catch 會顯示「讀取逾時，請稍後重試」，不顯示假值）。
   自帶 signal 的呼叫（例如 _x6GetOnce 的 15 秒）照原樣。 */
(function(){
  if(window.__tsFetchTO||typeof window.fetch!=='function'||typeof AbortController!=='function')return;
  window.__tsFetchTO=true;
  const _f=window.fetch.bind(window);
  const LONG=/^\/api\/(backtest|learning|admin|diagnostics|backfill|stock_report|report|explain|summary)/;   /* 回測、AI 產生報告等本來就可能較久 */
  /* 登入已過期而分頁一直開著：重查一次身分，確定登出就回到登入畫面。30 秒最多一次 */
  let m4=0;const me401=()=>{try{if(_me&&_me.user&&Date.now()-m4>3e4){m4=Date.now();loadMe(true).catch(()=>{});}}catch(e){}};
  window.fetch=function(input,init){
    try{
      const o=init||{};
      if(typeof input!=='string')return _f(input,init);              /* Request 物件（站內沒有用到）照原樣 */
      const path=input.replace(/^https?:\/\/[^/]+/,'');
      const method=String(o.method||'GET').toUpperCase();
      if(method!=='GET'||o.signal||!/^\/api\//.test(path))return _f(input,init);
      const ms=LONG.test(path)?120000:20000;
      /* 12/31 暫時性失敗自動再試一次：502／504（網站重啟的那幾秒）、伺服器說資料還在準備（503 附 Retry-After）、斷線。
         只有讀取（GET）會重試，寫入一律不重送；再失敗就照原本的錯誤處理。第二次帶 X-Auto-Retry，伺服器據此統計「重試後仍失敗」。 */
      const one=LONG.test(path)?1:0;                                   /* 回測、AI 報告等較重的不自動重送 */
      const go=n=>{
      const ac=new AbortController();
      const tm=setTimeout(()=>{try{ac.abort(new DOMException('讀取逾時（伺服器超過 '+(ms/1000)+' 秒沒有回應），請稍後重試','TimeoutError'));}catch(e){ac.abort();}},ms);
      const h=n?new Headers(o.headers||{}):null;if(h)h.set('X-Auto-Retry','1');
      const again=s=>new Promise(res=>setTimeout(res,s*1000)).then(()=>go(1));
      return _f(input,Object.assign({},o,{signal:ac.signal},h?{headers:h}:{})).then(r=>{
        /* 回應標頭已到：讀內文最多再給 10 秒，之後中止（讀完就清掉計時，不影響已完成的請求） */
        clearTimeout(tm);
        if(!n&&!one){const ra=+(r.headers&&r.headers.get('Retry-After'))||0;
          if(r.status===502||r.status===504)return again(3);
          if(r.status===503&&ra>0)return again(Math.min(ra,5));}
        const sv=r.status===200&&r.headers&&r.headers.get('X-Data-Saved');if(sv)svShow(sv);
        const pv=r.status===200&&r.headers&&r.headers.get('X-Page');if(pv)pgVer(pv);
        const t2=setTimeout(()=>{try{ac.abort(new DOMException('讀取逾時，請稍後重試','TimeoutError'));}catch(e){ac.abort();}},10000);
        const done=()=>clearTimeout(t2);
        if(r.status===401&&!/^\/api\/(admin|me)\b/.test(path))me401();
        ['json','text','blob','arrayBuffer'].forEach(k=>{const fn=r[k];if(typeof fn==='function')r[k]=function(){return fn.apply(r,arguments).catch(e=>{throw e instanceof SyntaxError?new SyntaxError('網站暫時沒有正常回應，請稍後再試'):e;}).finally(done);};});   /* 重啟中拿到的是網頁不是資料：不把程式錯誤原文秀出來 */
        return r;
      },e=>{clearTimeout(tm);
        if(!n&&!one&&!ac.signal.aborted&&navigator.onLine!==false&&!document.hidden)return again(2);
        throw e instanceof TypeError?new TypeError('連不上網站，請檢查網路後再試'):e;});
      };
      return go(0);
    }catch(e){return _f(input,init);}
  };
})();
/* 12/31 網站剛重啟、來源還沒回應時，伺服器先給上次存下的市場資料（last_good.py）：在頁面上方說清楚是什麼時候的，兩分鐘後自動收起 */
var _svT=0;
function svShow(t){const h=document.getElementById('content');if(!h)return;let e=document.getElementById('sv-note');
  if(!e){e=document.createElement('div');e.id='sv-note';e.className='sv-note';e.setAttribute('role','status');h.prepend(e);}
  e.innerHTML=`<span>來源還沒回應，部分資料是 <b>${String(t).slice(5).replace('-','/').replace(/[^0-9/: ]/g,'')}</b> 存下的，各項標示的資料日期不變。</span><button type="button" class="btn sm" onclick="location.reload()">重新載入</button>`;
  clearTimeout(_svT);_svT=setTimeout(()=>e.remove(),120000);}
/* 12/31 網站更新後，開著的舊分頁顯示一條提示；不自動重新載入，以免打斷正在看或正在輸入的內容。
   第一個字是身分（站主 o、其他人 m）：身分不同頁面本來就不同，不當成更新。換回原版時收起。 */
var _webV='',_webNo='';
function pgVer(v){let e=document.getElementById('pv-note');if(!_webV||_webV[0]!==v[0]){_webV=v;if(e)e.remove();return;}
  if(v===_webV||v===_webNo){if(e)e.remove();return;}
  const h=document.getElementById('content');if(!h||e)return;
  e=document.createElement('div');e.id='pv-note';e.className='sv-note';e.setAttribute('role','status');h.prepend(e);
  e.innerHTML='<span>網站已更新</span><button type="button" class="btn sm" onclick="location.reload()">重新載入</button><button type="button" class="btn sm" onclick="_webNo=\''+jsA(v)+'\';this.parentNode.remove()">稍後</button>';}
/* 12/28 載入速度：個股、市場、日曆的程式到第一次用到時才載入（assets.py 依 lazy 標記拆成獨立檔）。
   entry 列的是會從別頁直接呼叫的函式：還沒載入時先由同名的接頭等檔案到齊再執行。沒有拆檔時 LZ_SRC 是空的，照原本直接執行。 */
/*lazy:entry stk fetchInstrument stkList cpLoadPage cpFrom*/
/*lazy:entry mkt tlLoad nmLoad nfLoad r7Load k6Load m6Load e6Load f7Load b7Load etfLoad moSec moGo e6Tab m6Nav macOv*/
/*lazy:entry cal c7Load cxOv*/
/*lazy:entry lv lvPage lvSetup*/
const LZ_SRC={};
const _lz={};
function lzLoad(k){const u=LZ_SRC[k],o=_lz[k]||(_lz[k]={});if(!u||o.ok)return null;
  return o.p||(o.p=new Promise((res,rej)=>{const s=document.createElement('script');s.src=u;s.onload=()=>{o.ok=1;res();};
    s.onerror=()=>{s.remove();if(o.n){o.p=null;o.n=0;rej(new Error('lazy '+k));}else{o.n=1;setTimeout(()=>{o.p=null;lzLoad(k).then(res,rej);},1200);}};   /* 斷線先自動再試一次 */
    document.head.appendChild(s);}));}
function lzDo(k,fn){const p=lzLoad(k);if(!p)return fn();const pg=window._curPage;
  return p.then(fn,()=>{lzFail(pg);});}
function lzStub(k,n,a){if(n==='fetchInstrument')setHtml('inst-result','<div class="empty ld" role="status"><i class="spin"></i>查詢中…</div>');return lzDo(k,()=>{const f=window[n];if(/lzStub\(/.test(f)){lzFail(window._curPage);return;}return f.apply(window,a);});}
/* 載入失敗：在那一頁最上面說明，給重新載入的按鈕，不讓畫面一直停在讀取中 */
function lzFail(id){const g=document.getElementById('page-'+(id||'overview'));if(!g||g.querySelector('.lz-fail'))return;if(id==='instrument')setHtml('inst-result','');
  g.insertAdjacentHTML('afterbegin','<div class="x6-fail lz-fail" role="alert"><b>這一頁沒有載入完成</b><span>請確認網路連線後再試一次。</span><button type="button" class="btn" onclick="location.reload()">重新載入</button></div>');}
/* 盤中即時報價（48-live-quote.js）：有開放給這個人才載入；載不到就不顯示，不影響這一頁 */
function lvOn(){if(!(typeof _me!=='undefined'&&_me&&_me.live)){if((_lz.lv||{}).ok)lvPage();return;}const p=lzLoad('lv');if(p)p.then(()=>lvPage(),()=>{});else lvPage();}
/* 登入後閒下來時先把檔案抓進瀏覽器快取（不執行），之後點個股就不用等。省流量模式不抓 */
function lzWarm(){const c=navigator.connection||{},m=typeof _me!=='undefined'&&_me;if(!m||m.login_enabled&&!m.user||c.saveData||/2g/.test(c.effectiveType||''))return;
  const L=['stk','mkt','cal'].map(k=>_lz[k]&&_lz[k].ok?'':LZ_SRC[k]).filter(Boolean),nx=()=>{const u=L.shift();if(u&&!document.hidden)fetch(u,{priority:'low'}).then(r=>r.blob()).then(nx).catch(()=>{});};nx();}
/* 2026-12-03 資安稽核：行內 onclick 只放代號字元（防字串跳脫）；外部連結只接受 http/https */
const jsA=v=>String(v==null?'':v).replace(/[^0-9A-Za-z._\-]/g,'');
/* 按鈕事件裡放文字（例如股名）：做成字串常值再跳脫，外面不要再加引號 */
const jsT=v=>escH(JSON.stringify(String(v==null?'':v)));
const safeU=u=>/^https?:\/\//i.test(String(u||'').trim())?String(u).trim():'#';
let _state=null,_signals=[];
// 2026-10-08 安全性：safe() 會被插進 innerHTML，外部資料（公告標題、股名、來源說明）一律做 HTML 跳脫，避免 XSS
const escH=v=>String(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
const _unescH=v=>String(v).replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&amp;/g,'&');
const safe=(v,fb='—')=>(v===null||v===undefined||v===''||v!==v)?fb:(typeof v==='string'?escH(v):v);
const safeN=(v,d=2,fb='—')=>{const n=parseFloat(v);return isNaN(n)?fb:n.toFixed(d);};
// ★ 修正：2026-09-29——參考凱基證券官網大盤ticker的配色慣例重新核對：台股
// 慣例是「紅漲藍跌」，不是西方常見的「綠漲紅跌」。原本這裡沿用西方配色
// （漲用綠色、跌用紅色），對習慣台股報價的使用者來說反而是相反、容易誤判
// 漲跌方向。改用 --up（紅）/--down（藍）兩個語意變數，跟「系統狀態正常」
// 用的 --ok（綠，跟價格漲跌完全脫鉤）分開，避免同一個綠色在畫面上同時代表
// 「上漲」跟「系統正常」兩種不同意思。
const clr=(v)=>v>0?'var(--up)':v<0?'var(--down)':'var(--t3)';
const setEl=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=typeof v==='string'?_unescH(v):v;};
const setHtml=(id,v)=>{const e=document.getElementById(id);if(e)e.innerHTML=v;};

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
function iaNoteHTML(sm){if(typeof _me!=='undefined'&&_me&&_me.live)return `<div class="ia-note" style="font-size:12px;color:var(--t3);margin-bottom:8px;line-height:1.6">本站這裡的資料收盤後更新；盤中即時報價由你自己的富果帳戶提供 <button type="button" class="lnk" style="min-height:44px;padding:0 4px;border:0;background:none;color:inherit;text-decoration:underline;font:inherit;cursor:pointer" onclick="lvSetup()">設定</button></div>`;
  return `<div class="ia-note" style="font-size:${sm?11:12}px;color:var(--t3);margin-bottom:8px;line-height:1.6">盤中即時行情請至 <a href="${IA_MIS}" target="_blank" rel="noopener noreferrer" style="color:var(--acc)">證交所基本市況報導網站</a> 查看；本站顯示官方盤後資料，日期以標示為準。</div>`;}
/* ★ 2026-12-26 OWNER-1226-DATA-SCOPE：研究級來源（國際行情、VIX、分析師共識）只供站主研究；會員與訪客拿到的回應帶 research_only，
   畫面據此改顯示官方資料或這段說明，不顯示成「暫無」或缺值 */
function roOnly(j){return !!(j&&j.research_only===true);}
function roHas(mo,k){return !!(mo&&Array.isArray(mo.research_only)&&mo.research_only.indexOf(k)>=0);}
async function liveQuote(code){
  const box=document.getElementById('live-quote');if(!box){clearInterval(_lqTimer);return;}
  try{
    const r=await fetch('/api/quote/'+encodeURIComponent(code),{cache:'no-store'});const q=await r.json();
    if(code!==_lqCode||!box.isConnected)return;      /* ★ 2026-12-03：已改看別檔，舊報價不寫入 */
    if(iaRestricted(q)){box.innerHTML=iaNoteHTML();clearInterval(_lqTimer);return;}
    if(!q.ok){box.innerHTML=`<div style="font-size:12px;color:var(--warn);margin-bottom:8px">即時報價目前抓不到。下方價格是官方收盤後資料，不是即時價。</div>`;return;}
    const cp=q.change_pct;
    box.innerHTML=`<div style="font-size:13px;margin-bottom:8px;padding:8px 10px;border:1px solid var(--line);border-radius:6px"><b>${q.live?'盤中即時':'最新成交'}</b>　<span style="font-size:16px;font-weight:700">${safeN(q.price,2)}</span>　<span style="color:${clr(cp)}">${cp!==null&&cp!==undefined?(cp>0?'+':'')+cp+'%':''}</span>　<span style="color:var(--t3);font-size:11px">${safe(q.date)} ${safe(q.time)}｜來源：${safe(q.source)}${q.live?'｜盤中每 15 秒更新':''}</span></div>`;
  }catch(e){if(code===_lqCode)box.innerHTML='<div style="font-size:12px;color:var(--warn);margin-bottom:8px">即時報價載入失敗</div>';}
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
  if(mins<60)return mins+' 分鐘前';
  return (mins<2880?Math.floor(mins/60)+' 小時前':Math.floor(mins/1440)+' 天前');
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
  txt.textContent=(!open&&qd)?('行情 '+qd+' 收盤'):('資料 '+(toTaipeiStr(iso)||'—')+'（'+ageLabel(mins)+'）');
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
const PAGE_META={"etf":["市場","依類型、成交金額、規模找 ETF，附追蹤指數與近期除息"],"compare":["研究","2 到 4 檔股票並排，看同期漲跌、估值、營收與法人買賣"],"settings": ["我的", "調整畫面顯示方式與通知；只影響你自己的畫面與通知，不影響訊號"],"feedback":["說明","回報錯誤、資料問題或功能建議，處理進度會顯示在這裡"],"signals": ["交易", "每日盤後掃描產生的多空訊號，附進場、停損、停利與追高風險"], "positions": ["交易", "追蹤中的訊號部位：R 倍數、離停損距離、持有天數與移動停損建議"], "watchlist": ["我的", "你的自選股清單、報價、交易警示與到價提醒"], "events": ["我的", "和你的股票有關的重大訊息、處置、除權息、法說會、月營收與到價結果"], "marketoverview": ["市場", "大盤走勢、類股強弱、成交排行、法人與期權，都是官方盤後資料"], "rank": ["市場", "漲跌幅、成交金額、三大法人買賣超排行，也能自己設條件篩選"], "market": ["市場", "利率、通膨、匯率與台股現況，一頁看完"], "instrument": ["研究", "個股 K 線、技術指標、籌碼、基本面與同產業比較"], "report": ["研究", "每日盤後重點整理"], "news": ["研究", "重大訊息公告，以及處置、注意、變更交易、暫停交易與停資停券名單"], "freshness": ["說明", "每一項資料目前的日期、應有日期與來源"], "risk": ["交易", "持倉風險、產業集中度與總風險金額"], "autopsy": ["交易", "逐筆檢討停損出場的原因，找出可改善的條件"], "history": ["交易", "所有已發出訊號的完整紀錄與結果"], "perf": ["交易", "勝率、損益、最大回撤與資金曲線"], "radar": ["市場", "用月營收與估值找出基本面轉強的公司"], "calendar": ["市場", "總經數據、除權息、法說會、月營收與處置注意股，台北時間"], "guide": ["說明", ""], "method": ["說明", ""]};
const TITLES={settings:'個人設定',feedback:'問題回報',freshness:'資料更新狀態',radar:'基本面雷達',compare:'個股比較',etf:'ETF 專區',calendar:'財經日曆',positions:'持倉追蹤',autopsy:'停損分析',events:'通知',overview:'總覽',signals:'今日訊號',watchlist:'自選股',history:'交易歷史',perf:'績效分析',market:'市場環境',news:'公告與交易限制',instrument:'個股研究',marketoverview:'市場總覽',rank:'排行榜',method:'方法論與風險聲明',guide:'使用說明',risk:'風險管理',report:'每日報告'};
/*owner-only:start*/
Object.assign(PAGE_META,{"learning": ["站主工具", "策略參數學習與影子追蹤（站主）"],"audit": ["站主工具", "資料來源稽核與品質檢查（站主）"],"backtest": ["站主工具", "單檔、台灣 50 成分股與投資組合的歷史回測（站主）"],"health": ["站主工具", "系統健康狀態與設定（站主）"],"diag": ["站主工具", "系統診斷資訊（站主）"],"members": ["站主工具", "會員數、登入紀錄與帳號管理（站主）"],"fbadmin":["站主工具","會員回報的問題與處理狀態（站主）"]});
Object.assign(TITLES,{learning:'策略學習',audit:'資料稽核',backtest:'績效回測',health:'系統檢查',diag:'系統診斷',members:'會員統計',fbadmin:'回報管理'});
/*owner-only:end*/
/* 12/06 Codex 審查：新版報告頁的按鈕要重建「目前這一區」的場次（傳入 kind），並依回應告知成功或失敗 */
/* 12/20 UI 稽核：重建會呼叫 AI，連點會送出多個重建請求 → 產生中再按只提示 */
async function rpRebuild(kind){
  if(window._rpBusy){if(typeof toast==='function')toast('報告正在重新產生，請稍候');return;}
  window._rpBusy=1;try{await rpRebuild0(kind);}finally{window._rpBusy=0;}
}
async function rpRebuild0(kind){
  kind=kind==='premarket'?kind:'postmarket';if(typeof toast==='function')toast('重新產生中，請稍候');
  let ok=false,code='';
  try{const r=await fetch('/api/report/'+kind+'/rebuild',{method:'POST',headers:TS_H});ok=r.ok;if(!ok){try{code=((await r.json())||{}).code||'';}catch(e){}}}catch(e){}
  const kn=kind==='premarket'?'盤前':'盤後';
  if(typeof toast==='function')toast(ok?`${kn}報告已重新產生`:code==='report_save_failed'?`${kn}報告已產生但存檔失敗，畫面仍是舊版，請稍後再試`:`${kn}報告重新產生失敗，請稍後再試`);
  if(_x7.rk===kind){   /* 等待期間已切到另一場次就不覆蓋 */
    if(ok)_x7.rd=null;try{r7Load();}catch(e){}}   /* 重建產生的是今天的報告：回到最新一份 */
}
function esc2(x){return escH(x==null?'':x);}
/* 12/27 名稱最多兩行（完整名稱在 title 與個股頁）；代號另放一行、不截斷 */
const nm2=n=>`<b class="nm2" title="${escH(n==null?'':n)}">${escH(n==null||n===''?'—':n)}</b>`;
/* 12/27 位置圓點：0% 貼左緣、100% 貼右緣，不凸出軌道（位移量＝自己寬度的同一個百分比） */
const oDot=p=>{const x=Math.max(0,Math.min(100,+p)).toFixed(0);return `left:${x}%;margin-left:0;transform:translateX(-${x}%)`;};
var _gsT=null,_gsSel=-1,_gsItems=[],_gsState='';   /* _gsState：''查詢中／ok／none 找不到／emerging 興櫃／err 搜尋失敗 */
/* 2026-12-06 版面檢查：.x-sc 表格容器依實際剩餘捲動距離加 xl／xr，CSS 在還能捲的那一側淡出內容。
   捲動、視窗大小、內容重繪、頁面切換、展開收合都會重算；同一畫格只算一次。 */
/* 12/27 橫向捲動的分頁列、篩選列與表格外框也一起管（加 x-rs，不改原本版面）；選中的那一顆換了就捲到看得見，使用者自己捲開時不拉回來 */
const X9_ROW='#k6-rt,#m6-nav,#v5-tabs,#dg-nav,#f7-pr,#mkb,#mo-ix,.mw-tabs,.wlx-chips,.etf-f,.fi-chips,.v4i-tabs,.o-tabs,.o-mks,[style*="overflow-x:auto"]:not(.x-sc)';
function x9RowOn(e){const on=e.clientWidth&&e.querySelector(':scope>.on,:scope>[aria-pressed=true],:scope>[aria-selected=true]');if(!on)return null;
  const k=on.textContent.replace(/[\d,.]+/g,'');if(e._xo===k)return null;e._xo=k;const a=e.getBoundingClientRect(),b=on.getBoundingClientRect();
  return b.left<a.left+8||b.right>a.right-8?e.scrollLeft+b.left-a.left-(a.width-b.width)/2:null;}
function x9ScSync(){document.querySelectorAll(X9_ROW).forEach(e=>e.classList.add('x-rs'));
  const es=[...document.querySelectorAll('.x-sc,.x-rs')],st=es.map(e=>{const l=e.scrollLeft;let m=e.scrollWidth-e.clientWidth;if(m>1&&!/auto|scroll/.test(getComputedStyle(e).overflowX))m=0;return [m>1&&l>1,m>1&&l<m-1,m>1?x9RowOn(e):null];});   /* 先全部讀完再寫，避免讀寫交錯造成多次重排 */
  es.forEach((e,i)=>{e.classList.toggle('xl',st[i][0]);e.classList.toggle('xr',st[i][1]);if(st[i][2]!=null)e.scrollLeft=st[i][2];});}
var _x9ScQ=0;function x9ScQ(){if(_x9ScQ)return;_x9ScQ=requestAnimationFrame(()=>{_x9ScQ=0;x9ScSync();});}
function _x9ScOwn(m){if(m.type!=='attributes'||m.attributeName!=='class')return false;   /* 只略過 x9ScSync 自己加減 xl／xr 造成的變化；容器其他 class（例如展開 open）照樣重算 */
  const k=v=>String(v||'').split(/\s+/).filter(c=>c&&c!=='xl'&&c!=='xr'&&c!=='x-rs').sort().join(' ');return k(m.oldValue)===k(m.target.getAttribute('class'));}
try{document.addEventListener('scroll',e=>{const t=e.target;if(t&&t.classList&&(t.classList.contains('x-sc')||t.classList.contains('x-rs')))x9ScQ();},{capture:true,passive:true});
  window.addEventListener('resize',x9ScQ,{passive:true});document.addEventListener('toggle',x9ScQ,true);
  new MutationObserver(ms=>{for(const m of ms){if(_x9ScOwn(m))continue;x9ScQ();return;}}).observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeOldValue:true,attributeFilter:['class','style','hidden','open','data-theme']});}catch(e){}
/* 2026-12-28 圖表照實畫（站主）：K 棒收盤等於開盤時，用前一根收盤判斷漲跌，一價跌停才不會畫成紅的；其餘收盤高於開盤為漲。全站共用 */
function kUp(o,c,pc){return c>o||(c===o&&(pc==null||c>=pc));}
/* 走勢小圖共用：缺的那一格斷開，不當 0、不直接連過去；回傳 path。X、Y 由呼叫的地方給 */
function gapPath(a,X,Y){let d='',on=false;a.forEach((v,i)=>{if(v==null||!isFinite(v)){on=false;return;}d+=(d?' ':'')+(on?'L':'M')+X(i)+','+Y(v);on=true;});return d;}
/* 日 K 不滿一年（約 240 個交易日）就照實寫近幾日，不標 52 週 */
const wl52=s=>s.n52==null||s.n52>=240,wl52Lb=s=>wl52(s)?'52 週':`近 ${s.n52} 日`;
const numGap=a=>(a||[]).map(v=>v==null||v===''||!isFinite(+v)?null:+v);
