// ═══ 2026-10-08 會員（Google 登入）與每人自己的自選股（三竹式報價表） ═══
var _me={login_enabled:false,user:null},_meLoaded=false;
/* 外行人首測 #29：未登入時不打會員專用 API（原本一進首頁就約 13 個 401 塞滿主控台）。
   判斷與登入牆相同（login_enabled 且沒有 user；查不到身分 _err 時照常送出）。已登入過的會員（本機無 tsOut 標記且有 tsIdent）
   不等身分確認、照原本速度送出；首次造訪或上次是未登入，先等 /api/me（多個請求共用同一個）再決定。 */
(function(){
  const F=window.fetch.bind(window),OPEN=/^\/(api\/me$|api\/public\/|auth\/|healthz|health$)/;
  const out=()=>_me&&_me.login_enabled&&!_me.user&&!_me._err;
  const r401=()=>new Response('{"error":"請先使用 Google 登入","login_required":true}',{status:401,headers:{'Content-Type':'application/json'}});
  const hint=()=>{try{return localStorage.getItem('tsOut')==='1'||!localStorage.getItem('tsIdent');}catch(e){return false;}};
  window.fetch=function(u,o){
    try{
      const url=new URL(typeof u==='string'?u:((u&&u.url)||String(u)),location.href);
      if(url.origin===location.origin&&url.pathname.startsWith('/api/')&&!OPEN.test(url.pathname)){
        if(_meLoaded){if(out())return Promise.resolve(r401());}
        else if(hint())return loadMe().then(()=>out()?r401():F(u,o),()=>F(u,o));
      }
    }catch(e){}
    return F(u,o);
  };
})();
/* 2026-12-03 自選股隱私：登出或同一瀏覽器換了帳號時，清掉上一位的自選股、公告與通知（畫面與記憶體），
   並讓上一個身分尚未回來的請求作廢（_sessGen 不同就不寫回畫面）。 */
var _sessGen=0,_meKey=null;
function _idHash(t){let h=5381;for(let i=0;i<t.length;i++)h=((h<<5)+h+t.charCodeAt(i))|0;return 'i'+(h>>>0).toString(36);}
/* 其他分頁登入、登出或換帳號時（localStorage 的 tsIdent 改變），這個分頁即使在背景也立刻清空並重新載入 */
addEventListener('storage',e=>{if(e.key==='tsIdent'&&_meKey!==null&&e.newValue&&e.newValue!==_meKey){clearPrivateState();location.reload();}});
/* 從瀏覽器往返快取（上一頁／下一頁）回來時：舊畫面可能屬於上一位，先清空再整頁重新載入（不等身分確認） */
addEventListener('pageshow',e=>{if(e.persisted&&_meKey!==null){clearPrivateState();location.reload();}});
function clearPrivateState(){
  _sessGen++;try{_rsC.clear();}catch(e){}try{mfClear();}catch(e){}
  ['localStorage','sessionStorage'].forEach(n=>{try{window[n].removeItem('ts_lv');}catch(e){}});try{document.dispatchEvent(new Event('ts-out'));}catch(e){}   /* 盤中報價的金鑰只存在這台裝置，登出就刪 */
  try{_mw.data=null;_mw.ser=null;_mw.serG=null;_mw.serAt=0;}catch(e){}try{_cp.s={};_cp.hit=[];_insNav=null;setHtml('gs-dd','');document.getElementById('gs-dd').classList.remove('on');}catch(e){}try{if(typeof v5DrClear==='function')v5DrClear();if(typeof _lay!=='undefined')_lay={st:'',items:[],rev:0,local:false,msg:'',busy:false};}catch(e){}
  try{clearTimeout(MyPrefs._t);MyPrefs._ok=false;MyPrefs._server=null;MyPrefs._dirty=null;if(typeof f7SvDraw==='function')f7SvDraw();}catch(e){}
  try{recClear();}catch(e){}
  try{nvFindClose();closeSide();nvMenusOff();['mnotif-cnt','bell-cnt'].forEach(i=>setEl(i,'0'));nvBell();}catch(e){}
  try{ovdHeat();}catch(e){}   /* 類股格裡的自選股 */
  try{mkbDraw(null);}catch(e){}   /* 市場列：站主才有的指數不留給下一個登入的人 */
  _wl=[];setEl('wl-count-badge',0);
  try{clearInterval(_wlx.t);Object.assign(_wlx,{row:null,news:null,newsAt:0,code:null});}catch(e){}
  try{_events=[];updateEvBadge();}catch(e){}try{_newsW=null;_newsF='';}catch(e){}
  try{_v4o.wl=null;_v4o.wlFull=null;_v4o.wlSt=null;_v4o.loaded=false;}catch(e){}try{_x6.k6=null;_x7.c=null;_pgSay={};pgSayDraw(window._curPage);}catch(e){}
  ['events-body','ev9-body','news-watch','wlx-p-news','wlx-p-sig','wlx-swn','watchlist-container','v4o-wl','v4o-nt','v4o-sum','mnotif-list','acct-menu','my-alerts-card','fb-mine'].forEach(id=>{const e=document.getElementById(id);if(e)e.innerHTML='';});
}
const TS_H={'X-TS':'1','Content-Type':'application/json'};
/* 12/27：伺服器暫時不能確認身分（資料庫不通等）≠ 登出。這一頁確認過的身分記在 _meOk，查不到時沿用它的外觀與畫面，
   背景重試；權限一律由伺服器判斷（無法讀取身分時 API 全部回 503），畫面沿用不會多給任何資料。真的換了人才清畫面。 */
var _meOk=null;
function meBack(first){   /* 恢復後自動回來：這一頁從沒確認過身分（內容都沒載到）→ 重新載入一次；否則只補讀目前畫面 */
  if(first){let t=0;try{t=+sessionStorage.getItem('tsMeBack')||0;}catch(e){}
    if(Date.now()-t>60e3){try{sessionStorage.setItem('tsMeBack',String(Date.now()));}catch(e){}setTimeout(()=>location.reload(),Math.random()*2000);}
    return;}
  [()=>fetchState(),()=>loadEvents(),()=>{if(window._curPage==='watchlist')renderMyWatch();},()=>{if(window._curPage==='overview'){ovdLoad(1);v4oWatch();}}].forEach(f=>{try{f();}catch(e){}});
}
/* 身分查詢共用同一個進行中的請求：直接開 /#watchlist 時頁面比身分先畫，各處各自 loadMe() 會重複打 /api/me。 */
var _meInflight=null;
function loadMe(force){
  if(_meLoaded&&!force)return Promise.resolve(_me);
  if(!force&&_meInflight)return _meInflight;
  const p=_loadMeImpl(force).finally(()=>{if(_meInflight===p)_meInflight=null;});
  if(!force)_meInflight=p;
  return p;
}
async function _loadMeImpl(force){
  /* 只接受成功且格式正確的身分回應；429／500 或解析失敗一律當「查不到身分」，不寫入 tsIdent、不當成換人 */
  /* 暫時失敗（429／500／斷線）先在原地重試一次；仍失敗就顯示「重新確認中」並在背景退避重試，
     不把已登入的會員丟回登入頁（互動觀察員 #4）。登入牆只在伺服器明確回覆「未登入」時才出現。 */
  let j=null;
  for(let a=0;a<2&&!j;a++){if(a)await new Promise(r=>setTimeout(r,900));
    try{const r=await fetch('/api/me',{cache:'no-store'});if(!r.ok)throw 0;const x=await r.json();
      if(!x||typeof x!=='object'||typeof x.login_enabled!=='boolean')throw 0;j=x;}catch(e){}}
  const wasErr=!!_me._err,first=!_meOk;
  _me=j||Object.assign({login_enabled:true,user:null},_meOk,{_err:true});   // 查不到身分：沿用這一頁確認過的；從沒確認過就當一般會員
  if(j)_meOk=j;
  meRetryUI(!!_me._err);
  _meLoaded=true;
  /* 身分鍵含登入模式：單人模式↔登入模式、登出、換帳號都算改變。改變時先清畫面，再整頁重新載入——
     所有記憶體狀態、畫面與上一個身分尚未回來的請求一併作廢，不靠逐一清理（避免漏網）。 */
  if(!_me._err){const k=_idHash(JSON.stringify([!!_me.login_enabled,_me.user||null]));
    try{const pk=localStorage.getItem('tsIdent');if(pk!==k){if(pk)['v5-recent','is9-recent','tsCompare','ts_lv'].forEach(x=>localStorage.removeItem(x));localStorage.setItem('tsIdent',k);}}catch(e){}   /* 確認登出或換了人：查過的股票、比較清單不留給下一位（暫時查不到身分時不清）；同時通知同一瀏覽器的其他分頁 */
    try{if(_me.login_enabled&&!_me.user)localStorage.setItem('tsOut','1');else localStorage.removeItem('tsOut');}catch(e){}   /* 首測 #29：下次載入時先等身分再決定要不要打會員 API */
    if(_meKey!==null&&k!==_meKey){clearPrivateState();_meKey=k;location.reload();return _me;}_meKey=k;
    if(wasErr&&_me.user)meBack(first);}
  const b=document.getElementById('login-btn');
  /* 2026-12-04 設計觀察員 #1／#28：平板寬度按鈕只有 96px，名字被從中間切掉（「試用會」）；名字放獨立 span，平板只留「登出」 */
  if(b){b.hidden=!_me.login_enabled||!!_me.user;b.textContent=_me.user?'登出':_me._err?'確認登入中':'Google 登入';
    if(_me.user){const nm=document.createElement('span');nm.className='lb-nm';nm.textContent='　'+String(_me.user.name||'').slice(0,8);b.appendChild(nm);}}
  loginWall();applyRoleUI();renderAcct();try{sb9User();if(_me._err&&!_me.user)setEl('sb9-plan','確認登入中');}catch(e){}
  try{MyNotif.start();}catch(e){}   // 與我相關、鈴鐺（37e）
  try{termsNews();}catch(e){}try{ntDraw();idleStart();}catch(e){}
  const q=new URLSearchParams(location.search).get('login');
  if(q){history.replaceState(null,'',location.pathname+location.hash);
    toast(({ok:'登入成功',failed:'登入失敗，請再試一次',busy:'嘗試次數過多，請稍後再試',crowd:'現在登入的人太多，請過一分鐘再試',retry:'登入沒有完成：網站暫時無法保存同意與登入紀錄，請稍後再登入一次',full:'會員名額已滿，目前不開放新帳號',banned:'這個帳號已停用。有疑問請寄信到 taiwansignalonrender@gmail.com',frozen:'這個帳號已凍結，暫時不能登入，請依安全通知信的說明處理',consent:'登入前請先確認並勾選同意服務條款與隱私說明',code_expired:'已超過 5 分鐘，請重新登入',code_setup:'登入設定還沒完成，請稍後再試'})[q]||'尚未啟用會員登入');
    if(q==='consent'&&_me.login_enabled&&!_me.user){try{loginConsent();}catch(e){}}}   /* 12/26：直接開登入網址或條款改版後的舊連結會被送回這裡 */
  return _me;
}
var _meRetry={t:null,n:0};   // var：loadMe 可能在本行執行前就被呼叫（避免 TDZ）
function meRetryUI(err){
  let b=document.getElementById('me-retry');
  if(!err){_meRetry.n=0;clearTimeout(_meRetry.t);_meRetry.t=null;if(b)b.remove();return;}
  if(!b){b=document.createElement('div');b.id='me-retry';b.setAttribute('role','status');
    b.style.cssText='position:fixed;left:50%;top:calc(env(safe-area-inset-top,0px) + 10px);transform:translateX(-50%);z-index:10050;max-width:calc(100vw - 24px);padding:8px 14px;border-radius:10px;background:var(--ink,#1f2937);color:var(--bg,#fff);font:500 13px/18px var(--sans,system-ui);box-shadow:0 4px 16px rgba(0,0,0,.18);display:flex;gap:10px;align-items:center';
    b.innerHTML='<span>連線不穩，正在重新確認登入狀態，恢復後會自動更新…</span><button type="button" style="all:unset;cursor:pointer;flex:none;text-decoration:underline;padding:4px 2px">立即重試</button>';
    b.querySelector('button').onclick=()=>{clearTimeout(_meRetry.t);_meRetry.t=null;loadMe(true);};
    document.body.appendChild(b);}
  clearTimeout(_meRetry.t);const d=Math.min(30000,3000*Math.pow(2,_meRetry.n++));
  _meRetry.t=setTimeout(()=>{_meRetry.t=null;loadMe(true);},d);
}
function loginWall(){
  /* ★ 2026-12-02 未登入首頁重做（使用者：「很像 AI 隨便做的，品質太差，人家看第一眼就不想登入；要做到像大型金融機構、甚至超越」）。
     設計：一份「盤前研究簡報」——首屏直接交付最近一次掃描的真實篩選數字（本站獨有的內容），
     深藍＋紙白的研究報告語彙、Noto Serif TC 標題＋Noto Sans TC 內文＋IBM Plex Sans 數字。
     依據：docs/research/codex/codex_20261202_landing_answer.md（改版規格）、codex_20261202_landing_review_answer.md（截圖審查第 2 輪）。
     數字只用真實資料：/api/public/pulse（加權）、/api/public/summary（同一批掃描的漏斗、加權日 K、風控設定、下一次排程）；不公開個股、不放績效。
     登入只有 Google 一種（/auth/google）；12/26 起按登入會先跳出同意視窗（37a-login-consent.js），勾選後才前往 Google。 */
  if(_me._err)return;   /* 查不到身分 ≠ 未登入：登入牆維持原狀（不新增也不移除），交給 meRetryUI 重試 */
  let w=document.getElementById('login-wall');
  const need=_me.login_enabled&&!_me.user;
  const meta=document.querySelector('meta[name=theme-color]');
  if(!need){
    if(w){w.remove();try{document.querySelectorAll('body > [data-lw-inert]').forEach(c=>{c.inert=false;c.removeAttribute('data-lw-inert');});}catch(e){}
      try{if(meta&&meta.dataset.lwPrev!=null){meta.content=meta.dataset.lwPrev;delete meta.dataset.lwPrev;}}catch(e){}}
    return;}
  if(w)return;
  w=document.createElement('div');w.id='login-wall';
  w.setAttribute('role','document');w.setAttribute('aria-label','台股波段：盤前研究');
  w.style.cssText='position:fixed;inset:0;z-index:9999;overflow-y:auto';
  // 登入 CTA 防重送：滑鼠與鍵盤共用同一個「前往中」狀態；返回（bfcache）或導轉失敗時復原
  window.lwGo=window.lwGo||function(b,ev){
    if(ev&&(ev.metaKey||ev.ctrlKey||ev.shiftKey||ev.button===1))return true;      // 保留新分頁等原生行為
    if(window._lwPending)return false;
    if(!window._lwAgreed){loginConsent(()=>window.lwGo(b,null));return false;}   /* 12/26：先確認隱私與 cookie 的使用方式，勾選同意後才往下走 */
    window._lwPending=true;
    try{
      document.querySelectorAll('#login-wall .lw-btn,#login-wall .lw-lk').forEach(x=>{x.classList.add('busy');x.setAttribute('aria-disabled','true');});
      const st=document.getElementById('lp-status');if(st)st.textContent='正在前往 Google 登入…';
      if(b&&b.querySelector&&b.querySelector('.lp-gt')){const t=b.querySelector('.lp-gt');b.dataset.txt=t.textContent;t.textContent='前往 Google 登入…';}
    }catch(e){}
    setTimeout(()=>{window._lwPending=false;try{document.querySelectorAll('#login-wall .busy').forEach(x=>{x.classList.remove('busy');x.removeAttribute('aria-disabled');});
      document.querySelectorAll('#login-wall [data-txt]').forEach(b=>{const t=b.querySelector('.lp-gt');if(t)t.textContent=b.dataset.txt;delete b.dataset.txt;});}catch(e){}},15000);   // 導轉沒成功時 15 秒後可再按
    location.href=loginUrl();
    return false;
  };
  if(!window._lwPageshow){window._lwPageshow=1;
    window.addEventListener('pageshow',e=>{if(!e.persisted)return;window._lwPending=false;const lw=document.getElementById('login-wall');if(!lw)return;
      lw.querySelectorAll('.lw-btn,.lw-lk').forEach(x=>{x.classList.remove('busy');x.removeAttribute('aria-disabled');});
      lw.querySelectorAll('[data-txt]').forEach(b=>{const t=b.querySelector('.lp-gt');if(t)t.textContent=b.dataset.txt;delete b.dataset.txt;});
      const st=document.getElementById('lp-status');if(st)st.textContent='';});}
  const G=`<svg class="lp-g" width="18" height="18" viewBox="0 0 18 18" aria-hidden="true" focusable="false"><path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"/><path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z"/><path fill="#FBBC05" d="M3.97 10.72A5.4 5.4 0 0 1 3.68 9c0-.6.1-1.18.29-1.72V4.95H.96A9 9 0 0 0 0 9c0 1.45.35 2.83.96 4.05l3.01-2.33z"/><path fill="#EA4335" d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.58A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"/></svg>`;
  const gBtn=(cls)=>`<a class="lp-gbtn lw-btn ${cls||''}" href="/auth/google" onclick="return lwGo(this,event)">${G}<span class="lp-gt">使用 Google 帳號登入</span></a>`;
  const LD='<span class="ld">載入中…</span>';
  const LP_IMG_V='1228a';   /* 換圖時一起改，圖檔是長期快取 */
  const LP_YR=[-3.72,-.04,3.27,6.64,10.02,13.41,16.77,20.13,23.49,26.87,30.27,33.68,37.04,40.43,43.77,47.14,50.45,53.76,57.1,60.45,63.74,67.07,70.38,73.72,76.96,80.25,83.55];   /* 2000～2026 每年第一個交易日在山脊圖上的水平位置（%） */
  const stage=(k,name,desc)=>`<li class="lp-fn-row" data-k="${k}"><div class="lp-fn-l"><b>${name}</b><span>${desc}</span></div><div class="lp-fn-bar" aria-hidden="true"><i></i></div><div class="lp-fn-n num" id="lp-fn-${k}">${LD}</div></li>`;
  w.innerHTML=`<style>
  #login-wall{--paper:#f6f7f8;--surface:#fff;--ink:#0e1214;--muted:#4b565d;--faint:#5c676e;--line:#d9dee1;--line2:#e8ebed;
    --brand:#0e1214;--brand-2:#000;--brand-soft:#eef1f3;--focus:#0b6fb8;--gold:#f4ce5a;--gold-ink:#855f0c;
    --dt:#f4f6f7;--dm:#aeb8be;--dl:rgba(255,255,255,.15);
    --up:#c8261c;--down:#0b7a4b;
    --sans:"Geist","Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;--num:"Geist","IBM Plex Sans","Noto Sans TC",system-ui,sans-serif;
    background:var(--surface);color:var(--ink);font:400 16px/1.7 var(--sans);-webkit-font-smoothing:antialiased;color-scheme:light}
  #login-wall *{box-sizing:border-box}
  #login-wall .num{font-family:var(--num);font-variant-numeric:tabular-nums lining-nums}
  #login-wall a{color:inherit}
  #login-wall :focus-visible{outline:2px solid var(--focus);outline-offset:3px;border-radius:2px}
  #login-wall :is(.lp-top,.lp-hero,.lp-dark,.lp-end,.lp-foot,.lp-cal) :focus-visible{outline-color:#fff}
  #login-wall [tabindex="-1"]:focus,#login-wall [tabindex="-1"]:focus-visible{outline:none!important}
  #login-wall .lp-wrap{max-width:1280px;margin:0 auto;padding-inline:40px}
  #login-wall .ld{color:var(--faint);font:400 14px/1.4 var(--sans)}
  #login-wall .sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  #login-wall .lp-skip{position:absolute;left:16px;top:-60px;z-index:4;background:#fff;color:#0e1214;padding:10px 16px;border-radius:4px;font:600 15px/1 var(--sans);text-decoration:none}
  #login-wall .lp-skip:focus{top:12px}
  #login-wall section[id],#login-wall div[id]{scroll-margin-top:84px}
  #login-wall section[id]{scroll-margin-top:60px}
  #login-wall .up{color:var(--up)}#login-wall .down{color:var(--down)}#login-wall .flat{color:var(--muted)}
  #login-wall h2.lp-h2{font:600 40px/1.25 var(--sans);letter-spacing:-.01em;margin:0;text-wrap:balance}
  #login-wall h3{font:600 17px/1.5 var(--sans);margin:0}
  #login-wall .lp-sub{font:400 17px/1.75 var(--sans);color:var(--muted);margin:14px 0 0;max-width:36em}
  #login-wall .lp-sec{padding-block:104px}
  #login-wall .lp-dark{background:#000;color:var(--dt)}
  #login-wall .lp-dark :is(.lp-sub,.ld){color:var(--dm)}
  #login-wall .lp-soft{background:var(--paper)}
  /* 標誌的「」角框：全頁唯一的外框語言，只框住最重要的東西 */
  #login-wall .lp-q{position:relative;padding:20px 0 0}
  /* 頁首 */
  #login-wall .lp-top{position:sticky;top:0;z-index:3;height:calc(64px + env(safe-area-inset-top,0px));margin-bottom:calc(-64px - env(safe-area-inset-top,0px));padding-top:env(safe-area-inset-top,0px);color:var(--dt);background:rgba(2,5,7,.86);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px)}
  #login-wall .lp-top-in{height:64px;display:flex;align-items:center;gap:32px}
  #login-wall .lp-brand{display:flex;align-items:center;gap:11px;text-decoration:none;white-space:nowrap;margin-right:auto}
  #login-wall .lp-brand b{font:600 18px/1 var(--sans);letter-spacing:.03em}
  #login-wall .lp-brand .ts-mark{width:26px;height:26px}#login-wall .ts-mark .q{stroke:#f4f8f9}#login-wall .ts-mark .w{stroke:var(--gold)}
  #login-wall .lp-nav{display:flex;gap:28px}
  #login-wall .lp-nav a{font:400 14px/1 var(--sans);color:#ccd3d7;text-decoration:none;padding:12px 0;white-space:nowrap}
  #login-wall .lp-nav a:hover{color:#fff}
  #login-wall .lp-top .lp-in{display:inline-flex;align-items:center;font:500 14px/1 var(--sans);color:#fff;text-decoration:none;padding:0 16px;border:1px solid rgba(255,255,255,.38);border-radius:4px;white-space:nowrap;min-height:38px;transition:background-color .16s,color .16s}
  #login-wall .lp-top .lp-in:hover{background:#fff;color:#0e1214}
  /* 首屏：山＝加權指數。圖與標註共用同一組座標，視窗怎麼變都對得準 */
  #login-wall .lp-hero{position:relative;height:100vh;height:100svh;min-height:660px;max-height:1200px;background:#000;color:var(--dt);overflow:hidden;container-type:size}
  #login-wall .lp-in0{position:absolute;inset:0}
  #login-wall :is(.lp-in0,.lp-hc){--W:max(100cqw,160cqh);--X:min(calc(50cqw - var(--W)/2),calc(100cqw - 196px - var(--W)*.8675));--Y:calc(50cqh - var(--W)*.3125 + min(0px,50cqh - 146px - var(--W)*.205))}
  #login-wall .lp-mt{position:absolute;left:var(--X);top:var(--Y);width:var(--W);aspect-ratio:8/5}
  #login-wall .lp-mt img{display:block;width:100%;height:100%;opacity:0}
  #login-wall .lp-mt.on img{opacity:1}
  #login-wall .lp-in0::after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(90deg,rgba(0,0,0,.62) 0,rgba(0,0,0,.5) 26%,rgba(0,0,0,0) 54%),linear-gradient(0deg,#000 9%,rgba(0,0,0,0) 30%)}
  #login-wall .lp-mt::before{content:"";position:absolute;inset:0 -1px 0 auto;width:9%;z-index:1;background:linear-gradient(270deg,#000 0,rgba(0,0,0,0))}
  #login-wall .lp-mk{position:absolute;z-index:1;width:0;height:0;opacity:0}
  #login-wall .lp-mk::before{content:"";position:absolute;left:0;top:9px;width:1px;height:var(--dy);background:linear-gradient(rgba(255,255,255,.6),rgba(255,255,255,.15))}
  #login-wall .lp-mk p{position:absolute;left:10px;top:calc(var(--dy) - 30px);margin:0;white-space:nowrap;font:400 12px/1.5 var(--num);color:var(--dm)}
  #login-wall .lp-mk b{display:block;font:500 15px/1.4 var(--num);color:#fff}
  #login-wall .lp-mk.k1 p{left:auto;right:10px;text-align:right}
  #login-wall .lp-hc .lp-now{position:absolute;z-index:1;left:calc(var(--X) + var(--W)*.8675 + 20px);top:calc(var(--Y) + var(--W)*.2596 - 10px);white-space:nowrap;font:400 13px/1.5 var(--num);color:var(--dm)}
  #login-wall .lp-now .lp-ix-px{font:600 28px/1.2 var(--num);letter-spacing:-.02em;color:#fff}
  #login-wall .lp-now .lp-ix-ch{font:500 14px/1.6 var(--num)}
  #login-wall .lp-now :is(.ld,.flat){color:var(--dm)}
  #login-wall .lp-now{--up:#ff7d73;--down:#43c78c}
  #login-wall .lp-yr{position:absolute;z-index:1;left:var(--X);width:var(--W);bottom:96px;height:30px}
  #login-wall .lp-yr i{position:absolute;top:0;width:1px;height:5px;background:rgba(255,255,255,.3)}
  #login-wall .lp-yr i.b{height:9px;background:rgba(255,255,255,.65)}
  #login-wall .lp-yr span{position:absolute;top:14px;left:0;transform:translateX(-50%);font:400 12px/1 var(--num);color:#9fabb2;font-style:normal}
  #login-wall .lp-hc>*{position:relative;z-index:2}
  #login-wall .lp-hc{padding-top:clamp(100px,16cqh,190px)}
  #login-wall h1{font:500 76px/1.2 var(--sans);letter-spacing:-.005em;margin:0 0 0 -3px;color:#fff}
  #login-wall h1 s{text-decoration:none;margin-right:-.45em}
  #login-wall .lp-lede{font:400 19px/1.75 var(--sans);color:#cfd6da;margin:20px 0 0;max-width:27em;text-wrap:pretty}
  #login-wall .lp-cta{display:flex;align-items:center;gap:12px 28px;flex-wrap:wrap;margin-top:30px}
  #login-wall .lp-gbtn{display:inline-flex;align-items:center;justify-content:center;gap:11px;min-height:52px;padding:0 26px 0 22px;background:#fff;color:#0e1214;border-radius:4px;text-decoration:none;font:600 16px/1 var(--sans);transition:background-color .16s,transform .16s}
  #login-wall .lp-gbtn:hover{background:var(--gold)}
  #login-wall .lp-gbtn:active{transform:translateY(1px)}
  #login-wall .busy{opacity:.72;cursor:progress}
  #login-wall .lp-tl{font:500 16px/1.4 var(--sans);color:#fff;text-decoration:none;padding:10px 0;border-bottom:1px solid rgba(255,255,255,.4)}
  #login-wall .lp-tl:hover{border-bottom-color:#fff}
  #login-wall .lp-more{margin:32px 0 0}#login-wall .lp-more .lp-tl{color:var(--ink);border-bottom-color:var(--ink)}
  #login-wall .lp-note{margin:18px 0 0;font:400 13px/1.7 var(--sans);color:#c6cfd3;max-width:33em;text-wrap:balance;text-shadow:0 0 6px rgba(0,0,0,.75)}
  #login-wall .lp-note a{text-underline-offset:3px;color:#dfe5e8}
  #login-wall .lp-hb{position:absolute;z-index:2;left:0;right:0;bottom:22px;font:400 12px/1.65 var(--sans);color:#98a4ab}
  #login-wall .lp-hb .lp-wrap{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:40px;align-items:end}
  #login-wall .lp-hb p{margin:0}
  #login-wall .lp-safe{color:#c3ccd1}
  #login-wall .lp-safe b{font-weight:600;color:#fff;margin-right:8px}
  @media (prefers-reduced-motion:no-preference){
    #login-wall .lp-mt img{transition:opacity .5s ease-out}
    #login-wall .lp-mt::after{content:"";position:absolute;inset:-1px 0 -1px -14%;background:linear-gradient(90deg,rgba(0,0,0,0),#000 14%);transform:translateX(0);pointer-events:none}   /* 載入一次：年份由左往右走到今天 */
    #login-wall .lp-mt.on::after{transform:translateX(116%);transition:transform 1.7s cubic-bezier(.3,.1,.2,1)}
    #login-wall .lp-mk{transition:opacity .4s ease-out}
  }
  #login-wall .lp-mt.on~.lp-mk{opacity:1}
  #login-wall .lp-mt.on~.lp-mk.k1{transition-delay:.55s}#login-wall .lp-mt.on~.lp-mk.k2{transition-delay:.95s}#login-wall .lp-mt.on~.lp-mk.k3{transition-delay:1.2s}
  /* 分界線：用加權指數近期收盤畫出來，不是裝飾曲線 */
  #login-wall .lp-edge{position:relative;height:190px;background:#000;margin-bottom:-1px}
  #login-wall .lp-edge svg{position:absolute;inset:0;width:100%;height:100%;display:block}
  #login-wall .lp-ax{display:flex;justify-content:space-between;gap:12px;padding-top:14px;font:400 13px/1.5 var(--num);color:var(--faint)}
  /* 圖表 */
  #login-wall .lp-see-g{display:grid;grid-template-columns:minmax(0,1fr) 270px;gap:0 36px;margin-top:44px}
  #login-wall .lp-see-hd{grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px;margin-bottom:16px}
  #login-wall .lp-see-hd b{font:600 18px/1.4 var(--sans)}#login-wall .lp-see-hd small{margin-right:auto;font:400 14px/1.6 var(--sans);color:var(--faint)}
  #login-wall .lp-see-t{display:inline-flex;gap:20px}
  #login-wall .lp-see-t button,#login-wall .lp-ud button{min-height:36px;padding:0;border:0;background:none;font:400 14px/1 var(--sans);color:var(--faint);cursor:pointer;display:inline-flex;align-items:center;gap:8px}
  #login-wall .lp-see-t button::before{content:"";width:16px;height:2px;background:var(--line)}
  #login-wall .lp-see-t button[aria-pressed=true]{color:var(--ink)}
  #login-wall .lp-see-t button[data-ma="5"][aria-pressed=true]::before{background:#b7820e}
  #login-wall .lp-see-t button[data-ma="20"][aria-pressed=true]::before{background:#1c6fa8}
  #login-wall #lp-see-c{min-height:400px;cursor:crosshair;touch-action:pan-y;-webkit-user-select:none;user-select:none}
  #login-wall #lp-see-c svg{display:block}
  #login-wall #lp-see-c text{font:400 13px var(--num);fill:var(--faint);font-variant-numeric:tabular-nums}
  #login-wall #lp-see-c .lp-see-x text{fill:#fff;font-weight:500}
  #login-wall .lp-see-s{border-left:1px solid var(--line);padding-left:28px}
  #login-wall .lp-see-dt{font-weight:500;font-size:18px;margin-bottom:8px}
  #login-wall .lp-see-s dl{margin:0}
  #login-wall .lp-see-s dl div{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-bottom:1px solid var(--line2);font-size:15px;line-height:1.5}
  #login-wall .lp-see-s dt{color:var(--faint);font-family:var(--sans)}
  #login-wall .lp-see-s dd{margin:0;font-weight:500}
  #login-wall .lp-see-s p{margin:14px 0 0;font-size:14px;line-height:1.8;color:var(--muted)}
  #login-wall .lp-see-m{display:flex;justify-content:space-between}#login-wall .lp-see-m b{font-weight:500;color:var(--ink)}
  #login-wall #lp-see-r{min-height:300px}
  #login-wall .lp-see-e{margin:0;padding:150px 16px 0;text-align:center;color:var(--faint);font-size:15px}
  #login-wall .lp-see-f{grid-column:1/-1;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px 24px;margin-top:14px;font:400 14px/1.6 var(--sans);color:var(--faint)}
  #login-wall .lp-ud [role=radiogroup]{display:inline-flex;gap:20px}
  #login-wall .lp-ud button[aria-checked=true]{color:var(--ink);box-shadow:inset 0 -2px 0 var(--ink)}
  #login-wall[data-ud=intl]{--up:#0b7a4b;--down:#c8261c}
  #login-wall[data-ud=acc]{--up:#b45309;--down:#1d4ed8}
  /* 登入後可用：一列一組，左邊是問題、右邊是答案 */
  #login-wall .lp-s0{padding-top:0}
  #login-wall .lp-tb{width:100%;border-collapse:collapse;margin:40px 0 0}
  #login-wall .lp-tb :is(th,td){padding:15px 24px 15px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:baseline;font:400 16px/1.6 var(--sans);color:var(--muted)}
  #login-wall .lp-tb thead th{padding-block:0 10px;border-bottom:1px solid var(--ink);font-size:14px;color:var(--faint)}
  #login-wall .lp-tb tbody th{width:24%;font-weight:600;font-size:18px;color:var(--ink)}
  #login-wall .lp-tb :is(th,td):last-child{width:27%;padding-right:0;color:var(--ink)}
  #login-wall .lp-tb thead th:last-child{color:var(--faint)}
  #login-wall .lp-run{margin:28px 0 0;max-width:46em;font:400 16px/1.8 var(--sans);color:var(--muted)}
  #login-wall .lp-two{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,8fr);gap:24px 48px;align-items:start}
  #login-wall .lp-two+.lp-two{margin-top:88px}
  #login-wall .lp-tl5{list-style:none;margin:64px 0 0;padding:0;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));border-top:1px solid rgba(255,255,255,.34)}
  #login-wall .lp-tl5 li{position:relative;padding:26px 24px 0 0}
  #login-wall .lp-tl5 li::before{content:"";position:absolute;left:0;top:-1px;width:1px;height:12px;background:#fff}
  #login-wall .lp-tl5 li.key::before{width:3px;height:22px;background:var(--gold)}
  #login-wall .lp-tl5 time{display:block;font:500 34px/1.1 var(--num);letter-spacing:-.02em;font-variant-numeric:tabular-nums}
  #login-wall .lp-tl5 li.key time{color:var(--gold)}
  #login-wall .lp-tl5 h3{margin-top:12px;font-size:16px}
  #login-wall .lp-tl5 p{margin:6px 0 0;font:400 14px/1.75 var(--sans);color:var(--dm)}
  #login-wall .lp-kick{margin:34px 0 0;font:400 14px/1.8 var(--sans);color:var(--dm);max-width:60em}
  #login-wall .lp-brief{margin-top:84px}
  #login-wall .lp-bar{display:flex;justify-content:space-between;gap:8px 24px;flex-wrap:wrap;font:400 14px/1.6 var(--sans);color:var(--dm)}
  #login-wall .lp-bar b{font-weight:500;color:var(--gold)}
  #login-wall .lp-brief-hd{display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:14px 32px;margin:14px 0 26px}
  #login-wall .lp-brief-hd h2{font:600 28px/1.35 var(--sans);margin:0}
  #login-wall .lp-brief-hd p{margin:6px 0 0;font:400 14px/1.5 var(--sans);color:var(--dm)}
  #login-wall .lp-batch{display:inline-block;margin-left:12px;font:500 15px/1.4 var(--sans);color:var(--dm)}
  #login-wall .lp-batch.final{color:var(--gold)}
  #login-wall .lp-brief-sig{font:400 14px/1.3 var(--sans);color:var(--dm);text-align:right}
  #login-wall .lp-brief-sig b{font:600 28px/1 var(--num);color:#fff;margin:0 6px}
  #login-wall .lp-brief-sig small{display:block;margin-top:8px;font:400 13px/1.4 var(--sans)}
  #login-wall .lp-brief-sig small:empty{display:none}
  #login-wall .lp-dq{margin:0 0 18px;font:400 14px/1.6 var(--sans);color:var(--dm)}
  #login-wall .lp-dq[hidden]{display:none}
  #login-wall .lp-fn-cap{display:flex;justify-content:space-between;gap:12px;margin:0 0 6px;font:400 13px/1.5 var(--sans);color:var(--dm)}
  #login-wall .lp-fn{list-style:none;margin:0;padding:0;border-top:1px solid var(--dl)}
  #login-wall .lp-fn-row{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,6fr) 92px;gap:24px;align-items:center;padding:15px 0;border-bottom:1px solid var(--dl)}
  #login-wall .lp-fn-l b{display:block;font:500 16px/1.4 var(--sans)}
  #login-wall .lp-fn-l span{display:block;font:400 13px/1.5 var(--sans);color:var(--dm)}
  #login-wall .lp-fn-bar{height:3px;background:rgba(255,255,255,.12);overflow:hidden}
  #login-wall .lp-fn-bar i{display:block;height:100%;width:0;background:#b9cbd4;transform-origin:left center}
  #login-wall .lp-fn-row[data-k=sent] .lp-fn-bar i{background:var(--gold)}
  @media (prefers-reduced-motion:no-preference){#login-wall .lp-fn-bar i{transform:scaleX(0);transition:transform .7s cubic-bezier(.2,.8,.2,1)}
    #login-wall .lp-fn.go .lp-fn-bar i{transform:scaleX(1)}}
  #login-wall .lp-fn-n{text-align:right;font-size:24px;font-weight:500;line-height:1;white-space:nowrap}
  #login-wall .lp-fn-n.txt{font:500 14px/1.3 var(--sans);color:var(--dm)}
  #login-wall .lp-fn-note{margin:20px 0 0;font:400 14px/1.75 var(--sans);color:#cfd6da;max-width:62em}
  /* 8 項檢查 */
  #login-wall .lp-chk{margin:0;padding:0;list-style:none}
  #login-wall .lp-chk li{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,5fr);gap:4px 24px;padding:14px 0;border-bottom:1px solid var(--line)}
  #login-wall .lp-chk li:first-child{padding-top:6px}
  #login-wall .lp-chk b{font:600 17px/1.6 var(--sans)}
  #login-wall .lp-chk span{font:400 15px/1.75 var(--sans);color:var(--muted)}
  #login-wall .lp-chk-b{display:none;width:100%;min-height:44px;margin-top:16px;border:1px solid var(--ink);border-radius:4px;background:none;color:var(--ink);font:500 15px/1 var(--sans);cursor:pointer}
  /* 風控規格＋試算器 */
  #login-wall .lp-rk{display:grid;grid-template-columns:minmax(0,6fr) minmax(0,6fr);gap:64px;align-items:start;margin-top:48px}
  #login-wall .lp-spec{width:100%;border-collapse:collapse;border-top:1px solid var(--ink)}
  #login-wall .lp-spec th,#login-wall .lp-spec td{padding:18px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
  #login-wall .lp-spec th{font:600 16px/1.6 var(--sans);width:36%;padding-right:20px}
  #login-wall .lp-spec td{font:400 14px/1.75 var(--sans);color:var(--muted)}
  #login-wall .lp-spec td .v{display:block;font:500 28px/1.15 var(--num);letter-spacing:-.02em;color:var(--ink);margin-bottom:6px;font-variant-numeric:tabular-nums}
  #login-wall .lp-cal{container-type:inline-size;background:#0b1013;color:#fff;padding:36px 36px 32px}
  #login-wall .lp-cal h3{font:600 22px/1.4 var(--sans);color:#fff}
  #login-wall .lp-cal>p{margin:6px 0 18px;font:400 14px/1.7 var(--sans);color:var(--dm)}
  #login-wall .lp-cal label{display:grid;grid-template-columns:minmax(0,1fr) 160px;align-items:center;gap:12px;padding:6px 0;border-top:1px solid var(--dl);font:400 15px/1.4 var(--sans);color:#dfe5e8}
  #login-wall .lp-cal input{width:100%;min-height:46px;border:0;border-bottom:1px solid rgba(255,255,255,.4);background:transparent;color:#fff;border-radius:0;padding:0 2px;font:500 20px/1 var(--num);font-variant-numeric:tabular-nums;text-align:right}
  #login-wall .lp-cal input:focus-visible{outline:none;border-bottom:2px solid var(--gold)}
  #login-wall .lp-cal-out{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0 20px;margin-top:20px}
  #login-wall .lp-cal-out div{border-top:1px solid var(--dl);padding:12px 0 14px}
  #login-wall .lp-cal-out span{display:block;font:400 13px/1.5 var(--sans);color:var(--dm)}
  #login-wall .lp-cal-out b{display:block;margin-top:4px;font:500 22px/1.2 var(--num);font-variant-numeric:tabular-nums;color:#fff}
  #login-wall .lp-cal-out #lp-c-fit{color:var(--gold)}
  #login-wall .lp-cal-out small{display:block;margin-top:4px;font:400 13px/1.5 var(--sans);color:var(--dm)}
  #login-wall .lp-cal-out small:empty{display:none}
  #login-wall .lp-cal-out2{margin-top:0}
  #login-wall .lp-cal>p.lp-cal-warn{margin:12px 0;padding:0;color:#ffdf8f;font:500 14px/1.7 var(--sans)}
  #login-wall .lp-cal-warn[hidden]{display:none}
  #login-wall .lp-cal>p.lp-cal-err{margin:0;font:500 13px/1.5 var(--sans);color:#ffc98a;text-align:right}
  #login-wall .lp-cal-err:empty{display:none}
  #login-wall .lp-cal>p.lp-cal-note{margin:14px 0 0;font:400 13px/1.7 var(--sans);color:var(--dm)}
  @container (max-width:470px){
    #login-wall .lp-cal-out,#login-wall .lp-cal-out2{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-cal-out div{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:baseline;column-gap:12px}
    #login-wall .lp-cal-out b{margin-top:0;text-align:right;white-space:nowrap}
    #login-wall .lp-cal-out small{grid-column:1/-1}
  }
  /* 資料、帳號、常見問題 */
  #login-wall :is(.lp-trust,.lp-no,.lp-risk){margin:0;padding:0;list-style:none}
  #login-wall :is(.lp-trust>div,.lp-no li,.lp-risk>div){display:grid;grid-template-columns:minmax(0,3fr) minmax(0,5fr);gap:4px 24px;padding:14px 0;border-bottom:1px solid var(--line)}
  #login-wall :is(.lp-trust>div,.lp-no li,.lp-risk>div):first-child{padding-top:6px}
  #login-wall :is(.lp-trust dt,.lp-no b,.lp-risk h3){font:600 17px/1.6 var(--sans);margin:0}
  #login-wall :is(.lp-trust dd,.lp-no span,.lp-risk p){font:400 15px/1.8 var(--sans);color:var(--muted);margin:0}
  #login-wall .lp-trust-more{margin:18px 0 0;font:400 15px/1.7 var(--sans);color:var(--muted)}
  #login-wall .lp-trust-more a{text-underline-offset:4px}
  #login-wall .lp-faq details{border-bottom:1px solid var(--line)}
  #login-wall .lp-faq summary{cursor:pointer;list-style:none;padding:20px 40px 20px 0;font:500 18px/1.5 var(--sans);position:relative;min-height:44px}
  #login-wall .lp-faq summary::-webkit-details-marker{display:none}
  #login-wall .lp-faq summary::before,#login-wall .lp-faq summary::after{content:"";position:absolute;right:4px;top:33px;width:14px;height:1.5px;background:var(--ink);transition:transform .2s}
  #login-wall .lp-faq summary::after{transform:rotate(90deg)}
  #login-wall .lp-faq details[open] summary::after{transform:rotate(0)}
  #login-wall .lp-faq p{margin:0 0 22px;font:400 16px/1.8 var(--sans);color:var(--muted);max-width:46em}
  #login-wall .lp-mail{text-underline-offset:3px;word-break:break-all;user-select:all}
  /* 結尾 */
  #login-wall .lp-end{background:#000;color:var(--dt);padding-block:110px 120px}
  #login-wall .lp-end h2{font:500 56px/1.25 var(--sans);letter-spacing:-.005em;margin:0;text-wrap:balance}
  #login-wall .lp-end .lp-sub{color:#cfd6da}
  #login-wall .lp-end .lp-gbtn{margin-top:34px}
  #login-wall .lp-foot{background:#000;color:#98a4ab;padding-block:36px calc(44px + env(safe-area-inset-bottom,0px));font:400 13px/1.85 var(--sans)}
  #login-wall .lp-foot .lp-wrap{border-top:0}
  #login-wall .lp-foot nav{display:flex;flex-wrap:wrap;gap:8px 26px;margin:0 0 18px;padding-top:26px;border-top:1px solid var(--dl)}
  #login-wall .lp-foot nav a{color:#ccd3d7;text-decoration:none}#login-wall .lp-foot nav a:hover{text-decoration:underline;text-underline-offset:4px}
  #login-wall .lp-foot p{margin:0 0 6px;max-width:66em}
  #login-wall .lp-foot b{color:#dfe5e8;font-weight:600}
  #login-wall .lp-priv{margin:0 0 20px;border-block:1px solid var(--dl)}
  #login-wall .lp-priv summary{cursor:pointer;padding:12px 0;font:500 14px/1.4 var(--sans);color:#dfe5e8;min-height:44px;display:flex;align-items:center}
  #login-wall .lp-priv dl{margin:0;padding:0 0 14px}
  #login-wall .lp-priv dl div{padding:10px 0;border-top:1px solid var(--dl)}
  #login-wall .lp-priv dt{font-weight:600;color:#dfe5e8}
  #login-wall .lp-priv dd{margin:0;max-width:60em}
  @media (max-width:1100px){
    #login-wall .lp-mk.k1{display:none}
    #login-wall h1{font-size:64px}
    #login-wall .lp-two{grid-template-columns:minmax(0,1fr);gap:20px}#login-wall .lp-two+.lp-two{margin-top:64px}
    #login-wall .lp-rk{grid-template-columns:minmax(0,1fr);gap:48px}
    #login-wall .lp-see-g{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-see-s{border-left:0;padding:16px 0 0}
    #login-wall #lp-see-r{min-height:0}
    #login-wall .lp-see-s dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:32px}
    #login-wall .lp-see-s dl div:last-child{grid-column:1/-1}
  }
  @media (max-width:900px){
    #login-wall .lp-nav{display:none}
    #login-wall .lp-tl5 li{padding-right:14px}#login-wall .lp-tl5 time{font-size:28px}#login-wall .lp-tl5 p{font-size:13px}
  }
  /* 直式畫面（手機、平板直拿）換一張近看的山 */
  @media (max-aspect-ratio:1/1){
    #login-wall .lp-hero{min-height:780px}
    #login-wall .lp-hero .lp-tl{display:none}
    #login-wall :is(.lp-in0,.lp-hc){--W:max(100cqw,46.2087cqh);--X:calc(50cqw - var(--W)/2);--Y:max(calc(50cqh - var(--W)*1.08205),calc(452px - var(--W)*1.045))}
    #login-wall .lp-mt{aspect-ratio:1170/2532}
    #login-wall .lp-in0::after{background:linear-gradient(0deg,#000 12%,rgba(0,0,0,0) 34%)}
    #login-wall .lp-mk,#login-wall .lp-yr{display:none}
    #login-wall .lp-hc .lp-now{position:relative;left:auto;top:auto;margin-top:26px}   /* 直式：排在說明文字下面，任何高度都不會重疊 */
    #login-wall .lp-hc{padding-top:clamp(92px,13cqh,170px)}
    #login-wall .lp-hb .lp-wrap{grid-template-columns:minmax(0,1fr);gap:10px}
  }
  @media (max-width:767px){
    #login-wall .lp-hero{min-height:700px}
    #login-wall .lp-wrap{padding-inline:20px}
    #login-wall .lp-top-in{gap:12px}
    #login-wall h1{font-size:44px;line-height:1.24}
    #login-wall .lp-lede{font-size:16px;line-height:1.7;margin-top:14px}
    #login-wall .lp-cta{margin-top:22px}
    #login-wall .lp-note{margin-top:12px;font-size:12px}
    #login-wall .lp-hb{bottom:16px;font-size:11px}
    #login-wall .lp-sec{padding-block:64px}
    #login-wall h2.lp-h2{font-size:28px}
    #login-wall .lp-sub{font-size:16px}
    #login-wall .lp-edge{height:110px}
    #login-wall .lp-q{padding:12px 0 0}
    #login-wall .lp-see-g{margin-top:28px}#login-wall .lp-see-hd b{width:100%}
    #login-wall #lp-see-c{min-height:260px}#login-wall .lp-see-e{padding-top:100px}
    #login-wall .lp-tl5{grid-template-columns:minmax(0,1fr);border-top:0;border-left:1px solid rgba(255,255,255,.34);margin-top:44px}
    #login-wall .lp-tl5 li{padding:0 0 30px 26px}
    #login-wall .lp-tl5 li:last-child{padding-bottom:0}
    #login-wall .lp-tl5 li::before{left:-1px;top:14px;width:14px;height:1px}
    #login-wall .lp-tl5 li.key::before{width:20px;height:3px}
    #login-wall .lp-s0{padding-top:0}
    #login-wall .lp-tb{margin-top:24px}#login-wall .lp-tb thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
    #login-wall .lp-tb tr{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 16px;padding:13px 0;border-bottom:1px solid var(--line)}
    #login-wall .lp-tb tbody :is(th,td){display:block;width:auto;padding:0;border:0;font-size:15px}#login-wall .lp-tb tbody th{font-size:17px}
    #login-wall .lp-tb tbody td:last-child{grid-area:1/2;width:auto;white-space:nowrap;text-align:right;font-size:14px;line-height:27px}#login-wall .lp-tb tbody td:nth-child(2){grid-column:1/-1}
    #login-wall .lp-run{font-size:15px}
    #login-wall .lp-brief{margin-top:48px}
    #login-wall .lp-brief-hd h2{font-size:22px}#login-wall .lp-batch{display:block;margin:4px 0 0}
    #login-wall .lp-brief-sig{text-align:left}#login-wall .lp-brief-sig b{margin-left:0;font-size:24px}
    #login-wall .lp-brief-sig #lp-sig-k{display:block;margin-bottom:6px}
    #login-wall .lp-fn-cap{flex-direction:column;gap:0}
    #login-wall .lp-fn-row{grid-template-columns:minmax(0,1fr) auto;gap:8px 14px}
    #login-wall .lp-fn-bar{grid-column:1/-1;grid-row:2}
    #login-wall .lp-fn-n{font-size:20px}
    #login-wall .lp-chk li,#login-wall :is(.lp-trust>div,.lp-no li,.lp-risk>div){grid-template-columns:minmax(0,1fr);gap:2px;padding:12px 0}
    #login-wall .lp-chk b{font-size:16px}
    #login-wall .lp-chk:not(.open) span{display:none}#login-wall .lp-chk-b{display:block}
    #login-wall .lp-rk{margin-top:28px;gap:36px}
    #login-wall .lp-spec th{width:38%;font-size:15px}
    #login-wall .lp-cal{margin-inline:-20px;padding:28px 20px}
    #login-wall .lp-cal label{grid-template-columns:minmax(0,1fr) 136px}
    #login-wall .lp-faq summary{font-size:16px}#login-wall .lp-faq summary::before,#login-wall .lp-faq summary::after{top:31px}
    #login-wall .lp-end{padding-block:72px 76px}#login-wall .lp-end h2{font-size:36px}
    #login-wall .lp-end .lp-gbtn{width:100%}
  }
  @media (max-width:400px){#login-wall h1{font-size:40px}#login-wall .lp-hero .lp-gbtn{flex:1 0 100%}}
  @media (max-height:820px) and (min-aspect-ratio:1/1){#login-wall .lp-hero .lp-note{max-width:27em}#login-wall h1{font-size:64px}#login-wall .lp-lede{font-size:17px;margin-top:14px}#login-wall .lp-cta{margin-top:22px}}
  /* 橫放手機：高度不夠，標註收起來只留最新收盤 */
  @media (max-height:640px) and (min-aspect-ratio:1/1){#login-wall .lp-hero .lp-note{max-width:26em;color:#dbe2e5}#login-wall .lp-mk{display:none}#login-wall .lp-hc{padding-top:88px}#login-wall .lp-hc{padding-top:84px}#login-wall h1{font-size:40px}#login-wall .lp-lede{font-size:16px;margin-top:10px}#login-wall .lp-cta{margin-top:16px}#login-wall .lp-in0::after{background:linear-gradient(90deg,rgba(0,0,0,.82) 0,rgba(0,0,0,.72) 45%,rgba(0,0,0,0) 68%),linear-gradient(0deg,#000 9%,rgba(0,0,0,0) 30%)}}
  /* 觸控裝置：可點目標至少 44px */
  @media (pointer:coarse){
    #login-wall .lp-brand,#login-wall .lp-skip,#login-wall .lp-tl,#login-wall .lp-nav a,#login-wall .lp-foot nav a{display:inline-flex;align-items:center;justify-content:center;min-height:44px;min-width:44px}
    #login-wall .lp-top .lp-in{min-height:44px}
    #login-wall .lp-tl{padding-block:0}
    #login-wall .lp-ud button,#login-wall .lp-see-t button{min-height:44px}
    #login-wall .lp-foot nav{gap:0 24px}
  }
  </style>
  <a class="lp-skip" href="#lp-main">跳到主要內容</a>
  <header class="lp-top"><div class="lp-wrap lp-top-in">
    <a class="lp-brand" href="#lp-main"><i class="ts-mark" aria-hidden="true"><svg viewBox="6 6 52 52"><path class="q" d="M9 28V9H22M55 36V55H42" stroke-width="6"/><path class="w" d="M6 52.5H9C38.12 52.5 25.88 11.5 55 11.5H58" stroke-width="11"/></svg></i><b>台股波段</b></a>
    <nav class="lp-nav" aria-label="頁內導覽"><a href="#lp-see">大盤走勢</a><a href="#lp-feat">個股資料</a><a href="#lp-method">研究流程</a><a href="#lp-rspec">風控規格</a><a href="#lp-faq">常見問題</a></nav>
    <a class="lp-in lw-lk" href="/auth/google" onclick="return lwGo(this,event)">Google 登入</a>
  </div></header>
  <main id="lp-main" tabindex="-1">
    <section class="lp-hero" aria-labelledby="lp-h1"><div class="lp-in0">
      <div class="lp-mt" id="lp-mt"><picture>
        <source media="(max-aspect-ratio:1/1)" type="image/avif" srcset="/hero/ridge-m.avif?v=${LP_IMG_V}"><source media="(max-aspect-ratio:1/1)" type="image/webp" srcset="/hero/ridge-m.webp?v=${LP_IMG_V}">
        <source type="image/avif" srcset="/hero/ridge-d.avif?v=${LP_IMG_V}">
        <img src="/hero/ridge-d.webp?v=${LP_IMG_V}" width="2880" height="1800" decoding="async" fetchpriority="high" alt="用加權指數 1999 年到 2026 年 12 月 24 日每日收盤畫成的一片山脊，最前緣為每日收盤，越往後為越長天期的平均"></picture></div>
      <div class="lp-mk k1" style="left:calc(var(--X) + var(--W)*.2646);top:calc(var(--Y) + var(--W)*.5174);--dy:38px"><p><b>4,089.93</b>2008/11/20 收盤</p></div>
      <div class="lp-mk k2" style="left:calc(var(--X) + var(--W)*.6438);top:calc(var(--Y) + var(--W)*.4366);--dy:88px"><p><b>8,681.34</b>2020/3/19 收盤</p></div>
      <div class="lp-mk k3" style="left:calc(var(--X) + var(--W)*.8105);top:calc(var(--Y) + var(--W)*.3497);--dy:132px"><p><b>17,391.76</b>2025/4/9 收盤</p></div>
      <div class="lp-yr" aria-hidden="true">${LP_YR.map((x,i)=>`<i${i%5?'':' class="b"'} style="left:${x}%">${i%5?'':`<span>${2000+i}</span>`}</i>`).join('')}</div>
    </div>
    <div class="lp-wrap lp-hc">
      <h1 id="lp-h1">台股波段研究<s>，</s><br>數據標明出處。</h1>
      <p class="lp-lede">整合個股走勢、三大法人、月營收與重大訊息。資料取自證交所與櫃買中心，逐項標示日期；尚未公布的欄位留空。</p>
      <div class="lp-cta">${gBtn('')}<a class="lp-tl" href="#lp-see">查看大盤走勢</a></div>
      <p class="lp-note">免費使用，只用 Google 帳號登入，本站不保存你的密碼。登入前會先請你確認<a href="/terms">服務條款</a>與<a href="/privacy">隱私說明</a>（含 cookie 的使用）。</p>
      <div class="lp-now"><span id="lp-ix-k">加權指數</span><div class="lp-ix-px num" id="lp-ix-px">${LD}</div><div class="lp-ix-ch num" id="lp-ix-ch"></div></div>
    </div>
    <div class="lp-hb"><div class="lp-wrap">
      <p>背景圖為加權指數 1999 年到 2026/12/24 的走勢：最前緣為每日收盤，越往後為越長天期的平均。</p>
      <p class="lp-safe" role="note"><b>防詐提醒</b>本站只用 Google 登入，不會用電話、簡訊、LINE 或電子郵件索取密碼、驗證碼或券商帳號，也不會邀請加入群組或要求匯款。有疑慮請撥 165 查證。</p>
    </div></div></section>

    <div class="lp-edge" id="lp-ix-svg" aria-hidden="true"></div>
    <section class="lp-sec" style="padding-top:0" id="lp-see" tabindex="-1" aria-labelledby="lp-h-see"><div class="lp-wrap">
      <div class="lp-ax" id="lp-ix-ax"></div>
      <h2 class="lp-h2" id="lp-h-see" style="margin-top:72px">大盤走勢</h2>
      <div class="lp-see-g">
        <div class="lp-see-hd"><b>加權指數日 K</b><small>點選 K 棒查看當日價格</small><span class="lp-see-t" role="group" aria-label="均線"><button type="button" data-ma="5" aria-pressed="true">5 日均線</button><button type="button" data-ma="20" aria-pressed="true">20 日均線</button></span></div>
        <div class="lp-q"><div id="lp-see-c" tabindex="0" role="group" aria-label="加權指數日 K 圖，可用左右方向鍵逐日查看"><p class="lp-see-e">${LD}</p></div></div>
        <div class="lp-see-s"><div id="lp-see-r" aria-live="polite"></div></div>
        <div class="lp-see-f"><span id="lp-see-d"></span><span class="lp-ud"><span role="radiogroup" aria-label="漲跌配色"><button type="button" role="radio" aria-checked="true" data-ud="tw">紅漲綠跌</button><button type="button" role="radio" aria-checked="false" data-ud="intl">綠漲紅跌</button><button type="button" role="radio" aria-checked="false" data-ud="acc">橘漲藍跌</button></span></span></div>
      </div>
    </div></section>

    <section class="lp-sec lp-s0" id="lp-feat" tabindex="-1" aria-labelledby="lp-h-feat"><div class="lp-wrap">
      <h2 class="lp-h2" id="lp-h-feat">個股資料項目<br>與更新時間</h2>
      <table class="lp-tb"><thead><tr><th scope="col">資料</th><th scope="col">內容</th><th scope="col">更新</th></tr></thead><tbody>
        <tr><th scope="row">K 線與成交量</th><td>日、週、月、季線；可自訂技術指標，並保存畫線</td><td>交易日收盤後</td></tr>
        <tr><th scope="row">三大法人</th><td>外資、投信、自營商每天買賣超，並提供多日累計</td><td>交易日傍晚</td></tr>
        <tr><th scope="row">融資融券</th><td>餘額與每天增減</td><td>交易日晚上</td></tr>
        <tr><th scope="row">大戶持股</th><td>集保公布的持股分級，每週變化</td><td>每週一次</td></tr>
        <tr><th scope="row">月營收</th><td>單月、累計與年增率</td><td>次月 10 日前</td></tr>
        <tr><th scope="row">財報</th><td>每月營收、逐季毛利率、營業利益率與每股盈餘</td><td>季後 45 天內</td></tr>
        <tr><th scope="row">除權息與法說會</th><td>自選股的事件於前一個交易日提醒</td><td>公司公告後</td></tr>
        <tr><th scope="row">重大訊息</th><td>公司發布的公告</td><td>公告當天</td></tr>
      </tbody></table>
      <p class="lp-run">另提供市場總覽、排行榜、ETF 與財經日曆。自選股在各裝置間同步，僅本人可見；到達設定價位時由站內通知。</p>
    </div></section>

    <section class="lp-sec lp-dark" id="lp-method" tabindex="-1" aria-labelledby="lp-h-method"><div class="lp-wrap">
      <h2 class="lp-h2" id="lp-h-method">每個交易日五次掃描</h2>
      <ol class="lp-tl5">
        <li><time datetime="16:30">16:30</time><h3>盤後初篩</h3><p>收盤資料到齊後，以同一套規則掃描。</p></li>
        <li><time datetime="18:30">18:30</time><h3>晚間複核</h3><p>納入三大法人資料。</p></li>
        <li><time datetime="22:00">22:00</time><h3>夜間複核</h3><p>納入融資融券資料，列出觀察名單。</p></li>
        <li><time datetime="06:00">06:00</time><h3>清晨複核</h3><p>再次核對資料與候選名單。</p></li>
        <li class="key"><time datetime="08:20">08:20</time><h3>開盤前定案</h3><p>排除處置股與暫停交易，檢查風險上限後定案。</p></li>
      </ol>
      <p class="lp-kick">例行定案時間：每個交易日 08:20（台北時間）。18:30、22:00、06:00 的複核不提前發出正式訊號；08:20 未完成時，08:55 會依已存的候選資料嘗試備援定案。盤中不臨時追加。正式訊號、持倉與績效限站主查看。</p>
      <div class="lp-brief" id="lp-brief" tabindex="-1" role="region" aria-labelledby="lp-brief-h">
        <div class="lp-bar"><b id="lp-next">下一次掃描：載入中…</b><span>每批掃描完成後更新</span></div>
        <div class="lp-brief-hd"><div><h2 id="lp-brief-h"><span id="lp-brief-t">最近一次掃描</span><span class="lp-batch" id="lp-batch" hidden></span></h2><p id="lp-scan-date">${LD}</p></div><div class="lp-brief-sig"><span id="lp-sig-k">正式訊號</span><b class="num" id="lp-sig-n">—</b><span id="lp-sig-u">檔</span><small id="lp-sig-st"></small></div></div>
        <p class="lp-dq num" id="lp-dq" hidden></p>
        <p class="lp-fn-cap"><span>篩選階段</span><span>檔數；長條以納入掃描的檔數為 100%</span></p>
        <ol class="lp-fn" id="lp-fn">
          ${stage('universe','納入掃描','流動性達門檻的上市櫃股票')}
          ${stage('examined','日線資料齊備','有最新交易日的日線')}
          ${stage('passed','通過日線預篩','進入技術、籌碼、基本面完整分析')}
          ${stage('found','初步候選','通過篩選條件，尚未排名')}
          ${stage('sent','正式訊號','再通過單筆與整體風險上限')}
        </ol>
        <p class="lp-fn-note" id="lp-fn-note">${LD}</p>
      </div>
    </div></section>

    <section class="lp-sec" id="lp-checks" tabindex="-1" aria-labelledby="lp-h-checks"><div class="lp-wrap lp-two">
      <div><h2 class="lp-h2" id="lp-h-checks">盤前定案的 8 項檢查</h2>
      <p class="lp-more"><a class="lp-tl" href="#lp-brief" id="lp-mini">查看掃描摘要</a></p></div>
      <div><ul class="lp-chk" id="lp-chk">
        <li><b>流動性門檻</b><span>成交量過低、價格易受少數交易影響的股票不納入掃描。</span></li>
        <li><b>最新日線</b><span>最後一筆日 K 須為最新交易日，過期或未收盤者略過。</span></li>
        <li><b>多週期技術面</b><span>日線與週線的趨勢、均線排列、動能綜合判斷。</span></li>
        <li><b>三大法人與融資融券</b><span>外資、投信、自營商買賣超，加上融資融券增減。</span></li>
        <li><b>月營收與財報</b><span>營收年增、獲利品質與營業利益率趨勢列入評分；部分基本面條件不符時直接排除，缺資料的項目不計分並標示。</span></li>
        <li><b>重大訊息與除權息</b><span>符合風險關鍵字者扣分；即將除權息的股票不發新訊號。</span></li>
        <li><b>多場次一致性</b><span>比對前一晚至清晨各場次結果，不以單一場次為準。</span></li>
        <li><b>風險上限</b><span>單筆與整體的停損風險皆在上限內，才計算股數並發出訊號。</span></li>
      </ul>
      <button type="button" class="lp-chk-b" id="lp-chk-b" aria-expanded="false" aria-controls="lp-chk">查看各項檢查方式</button></div>
    </div></section>

    <section class="lp-sec lp-s0" id="lp-rspec" tabindex="-1" aria-labelledby="lp-h-rspec"><div class="lp-wrap">
      <h2 class="lp-h2" id="lp-h-rspec">風險控管規則</h2>
      <p class="lp-sub">表上的數字直接讀系統目前的設定，試算器用同一套公式。</p>
      <div class="lp-rk">
        <table class="lp-spec" aria-label="風控規格"><tbody id="lp-spec">
          <tr><th scope="row">單筆風險預算</th><td><span class="v num" id="lp-sp-pt">—</span>每一筆訊號以帳戶資金的這個比例作為估算停損風險，股數由停損距離回推；跳空或滑價時實際虧損可能較大。</td></tr>
          <tr><th scope="row">發訊前未平倉風險上限</th><td><span class="v num" id="lp-sp-dn">—</span>既有未平倉部位與本次新增訊號的估算停損風險合計，超過時縮減股數或不發訊號。</td></tr>
          <tr><th scope="row">組合風險警示門檻</th><td><span class="v num" id="lp-sp-cap">—</span>假設各部位都在設定的停損價出場時，估算風險合計達到這個比例，會在組合風險面板提示；發訊時以上一列的上限為準。</td></tr>
          <tr><th scope="row">同時持有檔數</th><td><span class="v num" id="lp-sp-mp">—</span>分散風險，避免資金集中於少數股票。</td></tr>
          <tr><th scope="row">除權息前不發新訊號</th><td><span class="v num" id="lp-sp-ex">—</span>今天起往後這幾個交易日內除權息的股票，不發新的訊號。</td></tr>
        </tbody></table>
        <form class="lp-cal" id="lp-cal" aria-labelledby="lp-cal-h" onsubmit="return false">
          <h3 id="lp-cal-h">部位試算器</h3>
          <p>依輸入條件估算風險部位：以目前的單筆風險預算與停損距離試算股數。僅為公式示範，不是交易建議。</p>
          <label>帳戶資金（元）<input id="lp-c-cap" class="num" inputmode="numeric" value="200000" aria-describedby="lp-c-err lp-c-note"></label>
          <label>進場價（元）<input id="lp-c-in" class="num" inputmode="decimal" value="100" aria-describedby="lp-c-err"></label>
          <label>停損價（元）<input id="lp-c-sl" class="num" inputmode="decimal" value="95" aria-describedby="lp-c-err"></label>
          <p class="lp-cal-err" id="lp-c-err" role="alert"></p>
          <div class="lp-cal-out" aria-live="polite">
            <div><span>單筆風險預算</span><b id="lp-c-bud">—</b></div>
            <div><span>每股風險</span><b id="lp-c-ps">—</b></div>
            <div><span>可參考股數（取兩者較小）</span><b id="lp-c-fit">—</b><small>風險股數與現金上限，取較小的一個</small></div>
          </div>
          <div class="lp-cal-out lp-cal-out2" id="lp-cal-out2" aria-live="polite">
            <div><span>依停損距離試算股數</span><b id="lp-c-sh">—</b><small id="lp-c-lots"></small></div>
            <div><span>名目金額（試算股數 × 進場價）</span><b id="lp-c-nv">—</b><small id="lp-c-x"></small></div>
            <div><span>未計費用的現金上限</span><b id="lp-c-cash">—</b><small>帳戶資金 ÷ 進場價，無條件捨去</small></div>
          </div>
          <p class="lp-cal-warn" id="lp-c-warn" role="status" hidden></p>
          <p class="lp-cal-note" id="lp-c-note">試算股數＝單筆風險預算 ÷（進場價 − 停損價），無條件捨去；台股以「股」計，1 張＝1,000 股。它只按風險預算估算，未檢查資金是否足以買入，所以上方的「可參考股數」再與現金上限取較小的一個。現金上限與名目金額都未含手續費、交易稅與滑價，也不是券商實際允許的股數；實際虧損可能超過試算。</p>
        </form>
      </div>
    </div></section>

    <section class="lp-sec" id="lp-trust" tabindex="-1" aria-labelledby="lp-h-trust"><div class="lp-wrap">
      <div class="lp-two"><h2 class="lp-h2" id="lp-h-trust">帳號、隱私與 cookie</h2>
      <div><dl class="lp-trust">
        <div><dt>只用 Google 登入</dt><dd>沒有另外的帳號密碼，也沒有其他登入方式。本站只取得 Google 提供的帳號識別碼、名稱與電子郵件，不會取得或保存你的 Google 密碼。</dd></div>
        <div><dt>cookie 只有三種</dt><dd>登入用（30 天，登出即刪除）、裝置代號（約 13 個月，用於偵測帳號遭冒用）、登入過程的暫時 cookie。沒有廣告或追蹤用的 cookie。</dd></div>
        <div><dt>自選股僅本人可見</dt><dd>每個人的自選股彼此不可見，站主在管理頁面也看不到你加了哪些股票。本站不出售個人資料，也不提供給廣告業者。</dd></div>
        <div><dt>內容不提供 AI 訓練</dt><dd>本站內容不得用於訓練 AI 模型，也不得轉載或轉售；已表明身分的 AI 爬蟲由伺服器拒絕存取。登入後可在「設定」頁自行刪除帳號與站內資料。</dd></div>
      </dl>
      <p class="lp-trust-more">按下登入會再請你確認一次，勾選同意才會前往 Google。完整內容看<a href="/privacy">隱私說明</a>與<a href="/terms">服務條款</a>。</p></div></div>

      <div class="lp-two"><h2 class="lp-h2" id="lp-risk" tabindex="-1">資料與風險</h2>
      <div class="lp-risk">
        <div><h3>資料來源</h3><p>價量、三大法人與融資融券取自臺灣證券交易所、證券櫃檯買賣中心的公開資料；財報與營收以公開資訊為主，缺漏時以官方資料補上並標示來源。查不到的欄位留空，不估算。</p></div>
        <div><h3>投資風險</h3><p>本站提供台股研究資訊與規則篩選結果，僅供研究參考，不構成個人化投資建議或買賣指示，也不代客操作。證券投資可能損失本金，請依自身財務狀況獨立判斷。</p></div>
      </div></div>
      <div class="lp-two"><h2 class="lp-h2">我們不做的事</h2>
      <ul class="lp-no" aria-label="我們不做的事">
        <li><b>不代客操作</b><span>不經手你的資金或帳戶，所有交易決策與下單由你自行負責。</span></li>
        <li><b>不保證獲利</b><span>研究與規則篩選都可能出錯，任何訊號都可能虧損。</span></li>
        <li><b>不推薦個股</b><span>不經營私訊群組，不推銷付費「飆股」，也不收取個股推薦費。</span></li>
        <li><b>缺漏資料留空</b><span>資料缺漏不估算、不以其他數字替代；查無資料時如實標示。</span></li>
      </ul></div>
      <div class="lp-two"><h2 class="lp-h2" id="lp-h-faq">常見問題</h2>
      <div class="lp-faq" id="lp-faq" tabindex="-1">
        <details><summary>需要付費嗎？誰可以使用？</summary><p>免費，不收取任何費用，用 Google 帳號登入。本站是私人研究用途，會員最多 30 位，額滿就不再開放新帳號。</p></details>
          <details><summary>正式訊號如何產生？</summary><p>16:30、18:30、22:00、06:00 四場預覽掃描產生候選；08:20 定案掃描綜合多場結果，發訊前再檢查風險上限並算出股數（未完成時 08:55 嘗試備援定案）。沒有符合條件的股票，當天就沒有訊號。正式訊號目前只供站主查看。</p></details>
          <details><summary>資料來源與更新時間</summary><p>以臺灣證券交易所、證券櫃檯買賣中心的公開資料為主，收盤資料於當天更新，三大法人與融資融券依官方公布時間更新。每個數字旁都標示資料日期。</p></details>
          <details><summary>未登入可使用哪些內容？</summary><p>可以看最近一次掃描前三關剩幾檔、大盤走勢、研究流程與風控規格。個股研究、自選股與到價提醒需要登入；初步候選與正式訊號的檔數不公開。本頁的試算器只示範公式。</p></details>
          <details><summary>帳號資料如何處理？</summary><p>只用 Google 驗證身分，本站不保存你的密碼；登入前會先請你確認隱私說明與 cookie 的使用。重點整理在上面的<a href="#lp-trust">帳號、隱私與 cookie</a>，完整內容請看<a href="/privacy">隱私說明</a>。</p></details>
      </div></div>
    </div></section>

    <section class="lp-end" aria-labelledby="lp-h-end"><div class="lp-wrap">
      <h2 id="lp-h-end">登入後查看<br>完整研究內容</h2>
      ${gBtn('')}<p class="lp-note">登入前會先請你確認<a href="/terms">服務條款</a>與<a href="/privacy">隱私說明</a>，勾選同意才會前往 Google。</p>
    </div></section>
  </main>
  <footer class="lp-foot"><div class="lp-wrap">
    <nav aria-label="頁尾連結"><a href="#lp-brief">掃描摘要</a><a href="#lp-see">大盤走勢</a><a href="#lp-method">研究流程</a><a href="#lp-checks">8 項檢查</a><a href="#lp-rspec">風控規格</a><a href="#lp-faq">常見問題</a><a href="#lp-risk">資料來源與投資風險</a><a href="/privacy">隱私說明</a><a href="/terms">服務條款</a></nav>
    <details class="lp-priv" id="lp-privacy" tabindex="-1"><summary>個資告知摘要</summary>
      <dl>
        <div><dt>蒐集的資料</dt><dd>使用 Google 登入時，Google 提供的帳號識別碼、名稱與電子郵件；以及你在站內建立的自選股、到價提醒與個人設定。本站不會取得或保存你的 Google 密碼。</dd></div>
        <div><dt>使用目的</dt><dd>辨識會員身分，並提供自選股、到價提醒與個人設定跨裝置同步等功能。</dd></div>
        <div><dt>未登入時</dt><dd>瀏覽公開首頁不需要提供任何個人資料；主題等畫面偏好只存在你的瀏覽器。</dd></div>
        <div><dt>查詢與刪除</dt><dd>可寄信到 <a class="lp-mail" href="mailto:taiwansignalonrender@gmail.com">taiwansignalonrender@gmail.com</a>（不需登入），或登入後在「問題回報」頁提出查詢或更正的請求；登入後也可在「設定」頁自行刪除帳號與所有站內資料。完整內容見<a href="/privacy">隱私說明</a>。</dd></div>
      </dl>
    </details>
    <p><b>台股波段</b>　台股盤前波段研究。資料來源：臺灣證券交易所、證券櫃檯買賣中心等公開資訊。</p>
    <p>登入會前往 Google 驗證身分；本站只用來辨識會員帳號，不會取得或保存你的 Google 密碼。</p>
    <p>聯絡站方：<a class="lp-mail" href="mailto:taiwansignalonrender@gmail.com">taiwansignalonrender@gmail.com</a>（不需登入）；會員也可在登入後的「問題回報」頁提出。</p>
    <p>本站內容僅供研究參考，不構成投資建議；投資有風險，請自行判斷並承擔交易結果。</p>
  </div></footer>
  <div class="sr-only" role="status" aria-live="polite" id="lp-status"></div>`;
  document.body.appendChild(w);
  try{[...document.body.children].forEach(c=>{if(c!==w&&c.tagName!=='SCRIPT'&&!c.inert){c.inert=true;c.setAttribute('data-lw-inert','1');}});}catch(e){}   /* 背後的儀表板不可被 Tab 或讀屏器讀到 */
  try{if(meta&&meta.dataset.lwPrev==null){meta.dataset.lwPrev=meta.content;meta.content='#000000';}}catch(e){}   /* 公開首頁首屏是黑底：瀏覽器外框同步 */
  try{const mt=w.querySelector('#lp-mt'),im=mt.querySelector('img'),ok=()=>mt.classList.add('on');if(im.complete&&im.naturalWidth)ok();else{im.addEventListener('load',ok);im.addEventListener('error',()=>{im.style.display='none';});}}catch(e){}   /* 圖載入後才播一次；載不到就只留文字 */
  try{w.querySelector('#lp-main').focus({preventScroll:true});}catch(e){}
  // 頁內錨點：在覆蓋層內捲動並把焦點移到目標（減少動態效果時不做平滑捲動）
  const _rm=()=>{try{return matchMedia('(prefers-reduced-motion: reduce)').matches;}catch(e){return false;}};
  w.querySelectorAll('a[href^="#lp-"]').forEach(a=>a.addEventListener('click',ev=>{const t=w.querySelector(a.getAttribute('href'));if(!t)return;ev.preventDefault();
    const hd=(w.querySelector('.lp-top')||{}).offsetHeight||68;
    const top=t.getBoundingClientRect().top-w.getBoundingClientRect().top+w.scrollTop-hd-12;w.scrollTo({top:Math.max(0,top),behavior:_rm()?'auto':'smooth'});
    try{if(t.tagName==='DETAILS')t.open=true;t.focus({preventScroll:true});}catch(e){}}));
  const $=id=>w.querySelector('#'+id),fmt=(v,d=2)=>v==null||!isFinite(v)?'—':Number(v).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
  const setT=(id,t)=>{const e=$(id);if(e)e.textContent=t;};
  const num=v=>typeof v==='number'&&isFinite(v)?v:null;
  const isoD=d=>{const m=String(d||'').slice(0,10);return /^\d{4}-\d{2}-\d{2}$/.test(m)?m:null;};   // 只接受完整日期，避免把不明字串插進頁面
  const md=d=>{const m=isoD(d);return m?`${+m.slice(5,7)}/${+m.slice(8,10)}`:'';};
  // 加權指數：日線收盤與公開快照取日期較新的一份，兩者同日時以快照（盤後即收盤）為準
  let _ixDate='',_ixOff=false;
  const ixShow=(px,chg,pct,date,label,official)=>{
    const d=isoD(date);if(px==null||!d||d<_ixDate||(d===_ixDate&&_ixOff&&!official))return;   // 同一天已有官方收盤時，快照不覆蓋
    _ixDate=d;_ixOff=!!official;
    setT('lp-ix-px',fmt(px));
    const ch=$('lp-ix-ch');
    if(ch){if(chg!=null&&isFinite(chg)){const c=chg>0?'up':chg<0?'down':'flat';ch.className='lp-ix-ch num '+c;
      ch.textContent=`${chg>0?'▲':chg<0?'▼':''} ${fmt(Math.abs(chg))}${pct!=null&&isFinite(pct)?`（${pct>0?'+':pct<0?'−':''}${fmt(Math.abs(pct))}%）`:''}`;}else ch.textContent='';}
    setT('lp-ix-k',`加權指數　${md(d)} ${label}`);
  };
  const pPulse=pubJSON('/api/public/pulse',10000).then(d=>{
    if(!d||!d.ok||d.name!=='TAIEX'||num(d.price)==null)return;
    const off=d.price_type==='official_close',tm=(!off&&/^\d{2}:\d{2}/.test(String(d.as_of||'')))?String(d.as_of).slice(0,5):'';
    ixShow(d.price,num(d.chg),num(d.pct),d.date,off?'收盤':`最近可用快照${tm?' '+tm:''}`,off);
  }).catch(()=>{});
  const seeDraw=lpChart(w);
  const renderSum=s=>{
    try{seeDraw(s);}catch(e){}
    // 加權近期走勢（收盤價折線，標起訖日）
    const k=(s.index||[]).filter(x=>x&&num(x.c)!=null&&isoD(x.d)).slice(-30);
    if(k.length>=5){const W=320,H=60,cs=k.map(x=>x.c),lo=Math.min(...cs),hi=Math.max(...cs),rg=(hi-lo)||1,
        X=i=>(i*(W/(k.length-1))).toFixed(1),Y=v=>(4+(H-8)*(1-(v-lo)/rg)).toFixed(1);
      const ln=k.map((x,i)=>(i?'L':'M')+X(i)+','+Y(x.c)).join(' ');
      // 首屏與白色內容的分界線，就是這段收盤走勢；結尾再用同一條線切回黑底
      const cut=(el,fill,c)=>{if(el)el.innerHTML=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><path d="${ln} L${W},${H} L0,${H} Z" fill="${fill}"/><path d="${ln}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;};
      cut($('lp-ix-svg'),'#fff','#f4ce5a');
      const ax=$('lp-ix-ax');if(ax)ax.innerHTML=`<span>${md(k[0].d)}</span><span>上面這條線是加權指數近 ${k.length} 個交易日的收盤，最高 ${fmt(hi)}，最低 ${fmt(lo)}</span><span>${md(k[k.length-1].d)}</span>`;
      const l=k[k.length-1],p=k[k.length-2];ixShow(l.c,p?l.c-p.c:null,p?(l.c/p.c-1)*100:null,l.d,'收盤',true);   // 證交所官方日線收盤
    }
    // 掃描漏斗：同一批掃描的五個階段；0 就是 0，缺值留「—」。盤後初篩與複核不發正式訊號（08:20 才定案），不把 0 說成「正式訊號 0 檔」
    const sc=s.scan||{},keys=['universe','examined','passed','found','sent'];
    const head=['universe','examined','passed'].every(x=>num(sc[x])!=null)&&sc.universe>0;
    const bk=sc.batch&&typeof sc.batch==='object'?sc.batch:null,finSlot=!!(bk&&bk.final);
    // 最近一次盤前定案（含 08:55 備援；後端只給場次日、方式、檔數）
    const fl=s.final&&typeof s.final==='object'&&isoD(s.final.session)?s.final:null,flN=fl?num(fl.sent):null;
    // 08:20 這批的綜合定案要後端確認（final_confirmed）：true＝完成；'fallback'＝沒完成、改由 08:55 備援（檔數必須取自同日的備援摘要，
    // 取不到就當作未確認，不拿這批的 sent 充數）；false＝尚未完成；null＝狀態未確認；舊資料沒有此欄位視為已完成
    const fc=sc.final_confirmed,scDay=String(sc.date||'').slice(0,10);
    // 同日備援以掃描日期比對（不受漏斗是否沿用舊資料影響）：08:20 這批沒完成、當天已有備援定案的檔數
    const fbKnown=finSlot&&fc!==true&&!!(fl&&flN!=null&&fl.mode==='fallback'&&fl.session===scDay);
    const finPend=finSlot&&!fbKnown&&(fc===false||fc===null||fc==='fallback'),fin=finSlot&&!finPend;
    const pre=!!(bk&&!bk.final&&!bk.inferred);   // pre＝明確的預覽場次
    const scStale=!!s._scanStale;                // 掃描這次讀取失敗、沿用上次取得的漏斗
    const bkLbl=bk&&bk.name?(finPend?`${bk.name.replace('盤前定案','08:20 掃描')}（${fc===false?'定案尚未完成':fc==='fallback'?'未完成定案；備援結果暫時無法讀取':'定案狀態未確認'}）`
      :bk.name+(bk.inferred?'（推定）':'')):'定案狀態未確認的掃描';   // 頁首、說明共用同一個場次標籤
    // 12/26 S19：公開摘要依權限不給檔數時，狀態仍要分清楚：未定案／尚未完成／無法讀取／備援定案／已定案
    const hid=Array.isArray(sc.withheld)&&sc.withheld.includes('sent')&&num(sc.sent)==null;
    const hidSt=!finSlot?(pre?'未定案':'未確認'):fc===false?'尚未完成':fc===null?'無法讀取':fc==='fallback'?'備援定案':'已定案';
    const fnSess=fin&&/^\d{4}-\d{2}-\d{2}/.test(String(sc.date||''))?String(sc.date).slice(0,10):null;    // 漏斗這批若是定案，它的場次日
    const flStale=!!s._finalStale,flErr=!!s._finalErr;   // 定案摘要這次讀取失敗：沿用上次取得的／完全沒有可沿用的
    // 定案結果比漏斗那批新（同日 08:55 備援＝08:20 綜合定案未完成）就以它為準。這次讀取失敗而沿用上一次確認的結果時，
    // 判斷照舊（不倒退成漏斗數字），但所有文字都標「上一次讀到」，不替本次下結論
    const flNew=!!(fl&&flN!=null&&(!fnSess||fl.session>fnSess||(fl.session===fnSess&&fl.mode==='fallback')));
    const sameDayFb=!!(flNew&&fnSess&&fl.session===fnSess);   // 漏斗這批是 08:20 掃描，但它的綜合定案沒有完成
    const fnLbl=(flNew||scStale)&&fnSess?(sameDayFb?`${md(fnSess)} 08:20 掃描`:`${md(fnSess)} 盤前定案`):'本次盤前定案';   // 沿用的舊漏斗不稱「本次」
    const flTxt=flNew?`${flStale?'上次取得的':'最近一次'}盤前定案（${md(fl.session)}${fl.mode==='fallback'?'，08:55 備援定案':''}）：正式訊號 ${fmt(flN,0)} 檔`+(flStale?'（定案摘要暫時無法讀取，這是上次取得的結果）。':'。'):(flErr?'最近一次盤前定案的摘要暫時無法讀取。':'');
    // 每次重畫先清回初始狀態（避免新舊批次混在一起）
    const bb=$('lp-batch'),fsn=$('lp-fn-sent'),sr=w.querySelector('.lp-fn-row[data-k="sent"] .lp-fn-l span'),mini=$('lp-mini');
    if(bb){bb.hidden=true;bb.textContent='';bb.classList.remove('final');}
    if(fsn)fsn.classList.remove('txt');{const fd0=$('lp-fn-found');if(fd0)fd0.classList.remove('txt');}
    if(sr)sr.textContent='再通過單筆與整體風險上限';
    keys.forEach(x=>{setT('lp-fn-'+x,'—');const bar=w.querySelector(`.lp-fn-row[data-k="${x}"] .lp-fn-bar i`);if(bar)bar.style.width='0%';});
    setT('lp-sig-k','正式訊號');setT('lp-sig-n','—');setT('lp-sig-u','檔');setT('lp-sig-st','');
    if(mini)mini.textContent='查看掃描摘要';
    // ★ 2026-12-20 外部審查 U02：主標題先給資料交易日；首屏一行實際取得的日線數；數字無法讀取時直接在數字旁標「本批數量尚未確認」
    const fdE=w.querySelector('.lp-fn-row[data-k="found"] .lp-fn-l span'),dq=$('lp-dq');
    if(fdE)fdE.textContent='通過篩選條件，尚未排名';
    setT('lp-brief-t',head&&isoD(sc.data_date)?`資料交易日 ${md(sc.data_date)} 的掃描`:'最近一次掃描');
    if(dq){const ok=head&&num(sc.examined)!=null;dq.hidden=!ok;
      dq.textContent=ok?`最近一批掃描${isoD(sc.data_date)?`（資料交易日 ${md(sc.data_date)}）`:''}：已取得日線 ${fmt(sc.examined,0)}/${fmt(sc.universe,0)} 檔`+(scStale?'（上次取得）':''):'';}
    if(head){
      const dm=String(sc.date||'').match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}:\d{2})/);
      setT('lp-scan-date',(dm?`完成 ${dm[1]}/${+dm[2]}/${+dm[3]} ${dm[4]}（台北時間）`:'完成時間未提供')+(bk&&bk.inferred?'；場次依完成時間判斷':''));
      if(bb&&bk&&bk.name){bb.textContent=hid?bk.name+(bk.inferred?'（推定）':''):sameDayFb?'08:20 掃描（未完成定案）':bkLbl;bb.hidden=false;bb.classList.toggle('final',fin&&!sameDayFb);}
      keys.forEach(x=>{let v=num(sc[x]);if(x==='sent'&&!fin)v=null;
        setT('lp-fn-'+x,v==null?'—':fmt(v,0));
        const bar=w.querySelector(`.lp-fn-row[data-k="${x}"] .lp-fn-bar i`);if(bar)bar.style.width=v==null?'0%':Math.min(100,v/sc.universe*100).toFixed(1)+'%';});
      if(fdE&&num(sc.found)==null)fdE.textContent='本批數量尚未確認';
      if(fin&&num(sc.sent)==null&&sr)sr.textContent='本批數量尚未確認';
      if(!fin){if(sr)sr.textContent='本批數量尚未確認；正式訊號以盤前定案結果為準';if(fsn)fsn.classList.add('txt');
        setT('lp-fn-sent',pre?'未定案':finPend&&fc===false?'尚未完成':finPend&&fc==='fallback'?'未完成':'未確認');}
      const sent=num(sc.sent),found=num(sc.found);
      setT('lp-sig-k',fin?'正式訊號':'本批初步候選');setT('lp-sig-n',(fin?sent:found)==null?'—':fmt(fin?sent:found,0));
      setT('lp-sig-st',fin?'':(pre?'正式訊號待盤前定案':finPend&&fc===false?'綜合定案尚未完成':finPend&&fc==='fallback'?'備援定案結果暫時無法讀取':'定案狀態未確認'));
      if(hid){                                     // 12/26 S19：依權限不公開，不說成「無法讀取」或「未確認」
        if(fdE)fdE.textContent='檔數限站主查看';if(sr)sr.textContent='檔數限站主查看';if(fsn)fsn.classList.add('txt');
        setT('lp-fn-found','不公開');setT('lp-fn-sent','不公開');const fdn=$('lp-fn-found');if(fdn)fdn.classList.add('txt');
        setT('lp-sig-k','定案狀態');setT('lp-sig-n',hidSt);setT('lp-sig-u','');setT('lp-sig-st',pre?'08:20 盤前定案後更新':'');}
      if(sameDayFb){if(sr)sr.textContent='這一批的綜合定案沒有完成';if(fsn)fsn.classList.add('txt');setT('lp-fn-sent','未完成');
        const _b=w.querySelector('.lp-fn-row[data-k="sent"] .lp-fn-bar i');if(_b)_b.style.width='0%';}   // 不把這批的 0 說成正式定案結果
      if(fin&&flNew){setT('lp-sig-n',fmt(flN,0));setT('lp-sig-st',`${md(fl.session)} ${fl.mode==='fallback'?'08:55 備援定案':'盤前定案'}`+(flStale?'（上次取得）':''));}   // 頁首以較新的定案為準
      if(!hid){const sn=$('lp-sig-n'),ss=$('lp-sig-st');if(sn&&ss&&sn.textContent==='—')ss.textContent='本批數量尚未確認'+(ss.textContent?'；'+ss.textContent:'');}
      setT('lp-fn-note',hid?`這是${bk&&bk.name?bk.name:'定案狀態未確認的掃描'}（${hidSt}）。初步候選與正式訊號的檔數限站主查看，這裡不公開。`:found==null||(fin&&sent==null)?'本批初步候選及正式訊號數暫未確認，先不顯示，避免和另一批掃描混用。'+flTxt
        :!fin?`這是${bkLbl}：初步候選 ${fmt(found,0)} 檔（尚未排名與檢查風險上限）。正式訊號在盤前定案時，綜合多場掃描產生。`+flTxt
        :(sameDayFb?(flStale?`依上次取得的定案摘要，${md(fnSess)} 08:20 掃描的綜合定案沒有完成、當時改以 08:55 備援定案。`
                             :`${md(fnSess)} 08:20 掃描的綜合定案沒有完成，正式訊號以 08:55 備援定案為準。`)
        :sent>0?`${fnLbl}有 ${fmt(sent,0)} 檔通過全部條件，成為正式訊號；個股、價位與部位試算請登入後查看。`
        :found>0?`${fnLbl}有 ${fmt(found,0)} 檔初步候選，最後沒有成為正式訊號。`
        :`${fnLbl}無符合全部條件的正式訊號。`)+flTxt);
      if(mini){
        if(flNew)mini.innerHTML=`<span class="lp-mini-x">${flStale?'上次取得的':'最近一次'}盤前定案（${md(fl.session)}${fl.mode==='fallback'?'，備援':''}）：正式訊號 <b>${fmt(flN,0)}</b> 檔，</span>查看掃描摘要`;
        else if(fin&&sent!=null)mini.innerHTML=`<span class="lp-mini-x">${scStale&&fnSess?`上次取得的盤前定案（${md(fnSess)}）`:'最近一次盤前定案'}：正式訊號 <b>${fmt(sent,0)}</b> 檔，</span>查看掃描摘要`;
        else if(!fin&&found!=null)mini.innerHTML=`<span class="lp-mini-x">${scStale?'上次取得的掃描':'最近一次掃描'}（${bkLbl}）：初步候選 <b>${fmt(found,0)}</b> 檔，</span>查看掃描摘要`;}
    }else if(num(sc.universe)===0){
      setT('lp-scan-date','本批掃描池為 0 檔');
      setT('lp-fn-note','這一批的掃描池為 0 檔（當天資料不足），沒有進行篩選。'+flTxt);
    }else{
      const none=!!sc.none;
      setT('lp-scan-date',none?'尚無掃描紀錄':'掃描摘要暫時無法讀取');
      setT('lp-fn-note',(none?'第一次掃描完成後，這裡會顯示每個階段的檔數。':'掃描摘要暫時無法讀取，稍後會自動再試。')+flTxt);
    }
    // 漏斗長條：資料到了才依序展開（只播一次；減少動態時直接顯示）
    try{const fnl=$('lp-fn');if(fnl)setTimeout(()=>fnl.classList.add('go'),30);}catch(e){}
    // 風控規格：直接讀系統目前的設定
    const rs=s.risk||{},pct=v=>num(v)==null?'—':fmt(v,1).replace(/\.0$/,'')+'%';
    setT('lp-sp-pt',pct(rs.per_trade_pct));setT('lp-sp-dn',pct(rs.daily_new_pct));setT('lp-sp-cap',pct(rs.portfolio_hard_cap_pct));
    setT('lp-sp-mp',num(rs.max_positions)==null?'—':fmt(rs.max_positions,0)+' 檔');
    setT('lp-sp-ex',num(rs.exdiv_block_days)==null?'—':fmt(rs.exdiv_block_days,0)+' 個交易日');
    calcPct=num(rs.per_trade_pct);calc();
    // 下一次掃描倒數（後端依交易日曆計算）
    {const t=s.next_scan&&s.next_scan.at?Date.parse(s.next_scan.at):NaN;nextAt=isFinite(t)?t:null;}nextName=(s.next_scan||{}).name||'';tick();
  };
  let _lastLoad=0,_good=null,_goodFinal=null,_inflight=null;
  const loadSum=()=>{
    if(!w.isConnected)return Promise.resolve();
    if(_inflight)return _inflight;                 // 同時間只有一筆，避免較晚到的舊回應蓋掉新資料
    _lastLoad=Date.now();
    _inflight=pubJSON('/api/public/summary',10000)
      .then(s=>{
        if(!w.isConnected)return;                  // 頁面已移除：不再更新、也不再排下一次
        if(!s||typeof s!=='object')throw new Error('bad');
        s=Object.assign({},s);                     // 回應與其他區塊共用：只改自己的淺拷貝
        // 後端單一區塊讀取失敗（HTTP 200）：已有畫面時沿用上次取得的該區塊，並在卡片上標示
        let stale=false;
        if(s.final&&s.final.error){s.final=_goodFinal;s._finalStale=_goodFinal!=null;s._finalErr=_goodFinal==null;}   // 定案摘要讀取失敗≠沒有定案：沿用上一次並標示
        else _goodFinal=s.final==null?null:s.final;                                   // 成功讀到（含 null＝確實沒有）就以這次為準
        if(_good){
          if(s.scan&&s.scan.error&&_good.scan&&!_good.scan.error&&!_good.scan.none){s.scan=_good.scan;stale=true;s._scanStale=true;}                      // 掃描區塊只管掃描，不動定案
          if(!s.risk||!Object.keys(s.risk).length)s.risk=_good.risk;
          if((!Array.isArray(s.index)||!s.index.length)&&_good.index){s.index=_good.index;s.index_stale=true;}   // 沿用上一份就標示
        }
        renderSum(s);_good=s;w.dataset.rv=String((+w.dataset.rv||0)+1);
        if(stale){const d=$('lp-scan-date');if(d)d.textContent+='（最新摘要暫時無法讀取，這是上次取得的結果）';}
      })
      .catch(()=>{if(!w.isConnected)return;
        if(_good){   // 整筆更新失敗：用上一份重畫，但所有文字改標「上一次讀到」（不稱本次／最近一次）
          const sOk=!!(_good.scan&&!_good.scan.error&&!_good.scan.none);
          // 上一份是「尚無紀錄」時不能沿用（之後可能已掃描過）：改成「無法讀取掃描摘要」
          const g=Object.assign({},_good,{scan:sOk?_good.scan:{error:true},_scanStale:sOk,_finalStale:_good.final!=null,_finalErr:false,index_stale:true});
          renderSum(g);const d=$('lp-scan-date');
          if(d&&sOk)d.textContent+='（最新摘要暫時無法讀取，這是上次取得的結果）';
          w.dataset.rv=String((+w.dataset.rv||0)+1);return;}
        setT('lp-scan-date','掃描摘要暫時無法讀取');setT('lp-fn-note','最近一次掃描的資料暫時無法讀取，稍後會自動再試。');seeDraw(null);})
      .finally(()=>{_inflight=null;});
    return _inflight;
  };
  const pSum=loadSum();
  // 部位試算器：股數＝單筆風險預算 ÷（進場價 − 停損價），無條件捨去；只在預算比例讀到後計算
  let calcPct=null;
  function calc(){
    // 格式：純數字，或標準千分位（1,234,567）；最多兩位小數。空白、錯置的逗號都不接受
    const raw=id=>{const e=$(id);return e?String(e.value).trim():'';};
    const fmtOk=x=>/^(\d+|\d{1,3}(,\d{3})+)(\.\d{1,2})?$/.test(x);
    const cents=x=>{const [i,f='']=x.replace(/,/g,'').split('.');return BigInt(i)*100n+BigInt((f+'00').slice(0,2));};   // 字串直接換算成「分」，不經浮點
    const sCap=raw('lp-c-cap'),sIn=raw('lp-c-in'),sSl=raw('lp-c-sl');
    const CAP_MAX=100000000000000n,PX_MAX=10000000n;   // 資金上限 1 兆元、價格上限 10 萬元（以分計）
    const capC=fmtOk(sCap)?cents(sCap):null,inC=fmtOk(sIn)?cents(sIn):null,slC=fmtOk(sSl)?cents(sSl):null;
    const err=capC==null?'帳戶資金格式不正確（例如 200000 或 200,000，最多兩位小數）':capC<=0n?'請輸入大於 0 的帳戶資金':capC>CAP_MAX?'帳戶資金上限為 1 兆元'
      :inC==null||slC==null?'價格格式不正確（最多兩位小數）':inC<=0n||slC<=0n?'請輸入大於 0 的進場價與停損價':inC>PX_MAX||slC>PX_MAX?'價格上限為 100,000 元'
      :slC>=inC?'停損價需低於進場價':'';
    setT('lp-c-err',err);
    const capOk=capC!=null&&capC>0n&&capC<=CAP_MAX,pxOk=!err;
    // 預算（分）＝資金（分）× 比例；比例換成百萬分之一的整數（2% → 20000），BigInt 向下整除，全程不經浮點
    const bp=calcPct!=null&&isFinite(calcPct)&&calcPct>0?BigInt(Math.round(calcPct*10000)):null;
    const budC=capOk&&bp!=null?capC*bp/1000000n:null;
    const psC=pxOk?inC-slC:null;
    const yuan=(c,dp)=>fmt(Number(c)/100,dp);
    setT('lp-c-bud',budC!=null?yuan(budC,budC%100n===0n?0:2)+' 元':'—');
    setT('lp-c-ps',psC!=null?yuan(psC,2)+' 元':'—');
    const shN=budC!=null&&psC!=null?budC/psC:null;   // 整數一次向下整除；上限內結果 < 2^53
    setT('lp-c-sh',shN!=null?fmt(Number(shN),0)+' 股':'—');
    // ★ 2026-12-20 外部審查 U01：風險公式保留，旁邊並列名目金額（約為資金幾倍）與未計費用的現金上限；
    //   風險股數超過現金上限時明顯提醒。現金上限不是「可成交股數」（未含費用、券商額度）。無效輸入一律「—」。
    const lots=n=>{const L=n/1000n,r=n%1000n;return n<1000n?'不足 1 張（零股）':`${fmt(Number(L),0)} 張`+(r?`又 ${fmt(Number(r),0)} 股`:'');};
    setT('lp-c-lots',shN!=null?lots(shN):'');
    const nvC=shN!=null?shN*inC:null,cashN=capOk&&pxOk?capC/inC:null;
    const mult=nvC!=null&&capOk?Number(nvC)/Number(capC):null;
    const multT=mult==null?'':mult<0.1?'不到輸入資金的 0.1 倍':`約為輸入資金 ${mult<10?fmt(mult,1):fmt(mult,0)} 倍`;
    setT('lp-c-nv',nvC!=null?yuan(nvC,nvC%100n===0n?0:2)+' 元':'—');
    setT('lp-c-x',multT);
    setT('lp-c-cash',cashN!=null?fmt(Number(cashN),0)+' 股':'—');
    setT('lp-c-fit',shN!=null&&cashN!=null?fmt(Number(shN<cashN?shN:cashN),0)+' 股':'—');   // 12/26 S15：主數字先給買得起的股數，公式不變
    const wn=$('lp-c-warn');
    if(wn){const over=shN!=null&&cashN!=null&&shN>cashN;wn.hidden=!over;
      wn.textContent=over?`注意：依風險預算算出的 ${fmt(Number(shN),0)} 股，超過未計費用的現金上限 ${fmt(Number(cashN),0)} 股；名目金額${multT}。停損距離很窄時股數會放大，資金不足以買進這麼多股。`:'';}
  }
  ['lp-c-cap','lp-c-in','lp-c-sl'].forEach(id=>{const e=$(id);if(e)e.addEventListener('input',calc);});
  // 手機：8 項檢查先列名稱，要看說明再展開
  {const b=$('lp-chk-b'),l=$('lp-chk');if(b&&l)b.addEventListener('click',()=>{const o=l.classList.toggle('open');b.setAttribute('aria-expanded',String(o));b.textContent=o?'收起說明':'查看各項檢查方式';});}
  // 漲跌配色即時切換（只影響這一頁的預覽；登入後在「個人設定」可保存）
  w.querySelectorAll('.lp-ud button').forEach(b=>b.addEventListener('click',()=>{
    w.setAttribute('data-ud',b.dataset.ud);w.querySelectorAll('.lp-ud button').forEach(x=>x.setAttribute('aria-checked',String(x===b)));}));
  // 下一次掃描倒數：每秒更新文字（不是動畫）；頁面移除後自動停止
  let nextAt=null,nextName='';
  const pad=n=>String(n).padStart(2,'0');
  function tick(){
    const el=$('lp-next');if(!el)return;
    if(!nextAt){el.textContent='下一次掃描：依交易日排程';return;}
    const d=Math.max(0,Math.floor((nextAt-Date.now())/1000)),t=new Date(nextAt+8*3600e3);
    const when=`${t.getUTCMonth()+1}/${t.getUTCDate()} ${pad(t.getUTCHours())}:${pad(t.getUTCMinutes())}`;
    if(d<=0){el.textContent='已到排程時間，等待掃描結果';return;}
    // 2026-12-06：原本「｜23:00:14」看起來像時刻；改寫成「（23 小時 0 分後）」
    const left=d>=86400?`${Math.floor(d/86400)} 天 ${Math.floor(d%86400/3600)} 小時後`:d>=3600?`${Math.floor(d/3600)} 小時 ${Math.floor(d%3600/60)} 分後`:d>=60?`${Math.floor(d/60)} 分鐘後`:'不到 1 分鐘';
    el.textContent=`下次排程 ${when} ${nextName}（${left}）`;
  }
  // 唯一的更新調度：排程時間已到→每分鐘重新取得一次；平常→每 5 分鐘一次（都重畫整張掃描卡）
  const _due=()=>{const g=Date.now()-_lastLoad;return nextAt&&Date.now()>=nextAt?g>60000:g>300000;};
  const _tk=setInterval(()=>{if(!w.isConnected){clearInterval(_tk);return;}tick();if(!document.hidden&&_due())loadSum();},1000);   /* SRE #10：背景分頁不輪詢 */
  // 兩支 API 都結束後，仍在「載入中」的欄位改成「未取得」（不以 0 或估計值代替）
  const lwFin=()=>w.querySelectorAll('.ld').forEach(e=>{if(e.textContent==='載入中…')e.textContent='未取得';});
  Promise.allSettled([pPulse,pSum]).then(lwFin);
}
/*owner-only:start*/
const FAIL_ZH={no_consent:'沒有同意條款',bad_id_token:'Google 回傳的身分無效',frozen:'帳號已凍結',disabled:'帳號已停用',full:'會員名額已滿',sign_failed:'登入憑證沒有產生',record_failed:'登入紀錄沒有寫入，未放行',code_stale:'動態密碼已過期'};
async function loadMembersPage(){
  // 12/24：後台第二層密碼（ADMIN_AUTH_REQUIRED=1）開啟後 /api/admin/* 要先登入後台；原本 401 也顯示「需要站主身分登入」，
  // 站主會誤以為自己沒被認成站主。改成先走後台登入檢查（未登入就跳密碼視窗，登入後自動重新載入），並分開顯示 401／403／其他錯誤。
  const kpi=document.getElementById('mem-kpi');
  if(!(await adGuard(loadMembersPage)))return;
  let d,r;
  try{r=await fetch('/api/admin/members',{cache:'no-store'});}
  catch(e){kpi.innerHTML='<div class="empty">會員統計暫時無法讀取（網路連線失敗）。'+reBtn+'</div>';return;}
  if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}
  if(r.status===403){kpi.innerHTML='<div class="empty">這個 Google 帳號不是站主帳號（請確認 Render 的 OWNER_EMAILS）</div>';return;}
  try{if(!r.ok)throw 0;d=await r.json();}
  catch(e){kpi.innerHTML='<div class="empty">會員統計暫時無法讀取（伺服器錯誤 '+r.status+'）。'+reBtn+'</div>';return;}
  const k=(v,l,w)=>`<div class="mem-k${w?' warn':''}"><b>${v}</b><span>${l}</span></div>`;
  document.getElementById('mem-kpi').innerHTML=k(d.new_7d,'近 7 天新增')+k(d.new_30d,'近 30 天新增')+k(d.active_today,'今日登入人數')+k(d.active_7d,'7 天內活躍')+k(d.active_30d,'30 天內活躍');
  {const st=(d.members||[]).filter(m=>m.disabled||m.suspended).length;pgSay('members',hdK('',[['會員',d.total,'','人'],['今日新增',d.new_today,'','人'],['近 24 小時登入失敗',d.fails_24h||0,'','次'],st&&['停權中',st,'','人']]));
    setEl('mem-ev-n',`${(d.events||[]).length} 筆，失敗 ${(d.events||[]).filter(e=>!e.ok).length} 筆`);setEl('mem-fail-n','近 60 天共 '+(d.fail_reasons||[]).reduce((a,x)=>a+x.n,0)+' 次');}
  memLive(d.live_mode);
  // 登入次數（堆疊）＋新增會員（折線）近 60 天
  const S=d.series,mx=Math.max(1,...S.map(x=>x.ok+x.fail)),nmx=Math.max(1,...S.map(x=>x.new||0)),W=Math.max(280,Math.min(720,document.getElementById('mem-chart').clientWidth||720)),H=140,bw=W/S.length;
  const nl=S.map((x,i)=>`${i?'L':'M'}${(i*bw+bw/2).toFixed(1)} ${(H-(x.new||0)/nmx*H).toFixed(1)}`).join(' ');
  document.getElementById('mem-chart').innerHTML=`<svg viewBox="0 0 ${W} ${H+22}" width="100%" role="img" aria-label="近60天登入與新增">${S.map((x,i)=>{const h=x.ok/mx*H,f=x.fail/mx*H;return `<rect x="${(i*bw+1).toFixed(1)}" y="${(H-h).toFixed(1)}" width="${(bw-2).toFixed(1)}" height="${h.toFixed(1)}" fill="var(--navy)" opacity=".85"><title>${x.d}：成功 ${x.ok}、失敗 ${x.fail}、新增 ${x.new||0}</title></rect>`+(f?`<rect x="${(i*bw+1).toFixed(1)}" y="${(H-h-f).toFixed(1)}" width="${(bw-2).toFixed(1)}" height="${f.toFixed(1)}" fill="var(--up)"/>`:'');}).join('')}<path d="${nl}" fill="none" stroke="var(--accent)" stroke-width="1.8"/><text x="0" y="${H+16}" font-size="11" fill="var(--t3)">${S[0].d}</text><text x="${W}" y="${H+16}" font-size="11" fill="var(--t3)" text-anchor="end">${S[S.length-1].d}</text></svg><div class="mut">深色＝成功登入、紅色＝失敗（最高一天 ${mx} 次）；<span style="color:var(--accent)">藍線＝當日新增會員</span>（最高 ${nmx} 人）。</div>`;
  // 熱門自選股
  /* 2026-12-03 自選股隱私：不列出各股被多少會員加入（人數少時等於揭露個別會員的自選股） */
  // 登入時段分佈（24 格柱狀）
  const Hh=d.login_hours||[],hmx=Math.max(1,...Hh);
  document.getElementById('mem-hours').innerHTML=`<div class="mem-hours">${Hh.map((n,h)=>`<div class="mh-col" title="${h}:00　${n} 次"><div class="mh-bar" style="height:${(n/hmx*100).toFixed(0)}%"></div><span>${h%6===0?h:''}</span></div>`).join('')}</div><div class="mut">顯示近 60 天各時段（台北 0–23 時）成功登入次數，看會員大多什麼時候上線。</div>`;
  // 登入失敗原因
  const FR=d.fail_reasons||[];
  document.getElementById('mem-fails').innerHTML=FR.length?FR.map(x=>`<div class="kv"><span title="${escA(x.reason)}">${esc2(FAIL_ZH[x.reason]||(/^state_/.test(x.reason)?'登入途中中斷或連結過期':/^code_/.test(x.reason)?'動態密碼沒有通過':/^token_http/.test(x.reason)?'Google 沒有回覆登入結果':x.reason))}</span><span style="color:var(--alert);font-weight:600">${x.n}</span></div>`).join(''):'<div class="empty" style="padding:10px">近 60 天沒有登入失敗</div>';
  // 裝置分佈（2026-12-03 自選股隱私：不列自選股人數／檔數／分組統計，會員少時可由前後差異推回個人清單）
  const dv=d.devices||{mobile:0,desktop:0},dt=dv.mobile+dv.desktop||1;
  document.getElementById('mem-usage').innerHTML=`<div class="kv"><span>登入裝置（近 60 天）</span><span>手機 ${dv.mobile}（${Math.round(dv.mobile/dt*100)}%），桌機 ${dv.desktop}（${Math.round(dv.desktop/dt*100)}%）</span></div>`;
  const mStatus=m=>m.disabled?'<span class="pill warn">已停權</span>':m.suspended?`<span class="pill warn">暫停至 ${esc2(m.suspended_until||'')}</span>`:'正常';
  const mActs=m=>{if(m.owner)return '';const blocked=m.disabled||m.suspended;
    return `<div class="mem-acts">`
      +`<button class="btn" data-s="${escA(m.sub)}" data-d="${blocked?0:1}" onclick="memberToggle(this)">${blocked?'恢復':'永久停權'}</button>`
      +(blocked?'':`<button class="btn" onclick="memberSuspend('${jsA(escA(m.sub))}')">暫停</button>`)
      +`<button class="btn" onclick="memberLogout('${jsA(escA(m.sub))}')">強制登出</button>`
      +`<button class="btn danger" data-s="${escA(m.sub)}" data-l="${escA(m.name||m.email||m.sub)}" onclick="memberDelete(this.dataset.s,this.dataset.l)">刪除</button>`
      +`</div>`;};
  if(d.seats)setEl('mem-seat-n',`已用 ${d.seats.used} 個名額，上限 ${d.seats.cap} 個`);
  document.getElementById('mem-table').innerHTML=`<table class="tbl mem-tbl"><thead><tr><th>會員</th><th>加入日</th><th>最後登入</th><th class="r">登入次數</th><th>狀態</th><th>管控</th></tr></thead><tbody>${d.members.map(m=>`<tr><td>${esc2(m.name||'—')}${m.owner?' <span class="pill">站主</span>':''}<small class="mem-em">${esc2(m.email).replace('@','<wbr>@')}</small></td><td class="nw">${esc2(m.created)}</td><td class="nw">${esc2(m.last_login)}</td><td class="num r">${m.logins}</td><td>${mStatus(m)}</td><td>${mActs(m)}</td></tr>`).join('')||'<tr><td colspan="6" class="mut" style="padding:14px">尚無會員</td></tr>'}</tbody></table>`;
  document.getElementById('mem-events').innerHTML=`<table class="tbl mem-tbl"><thead><tr><th>時間</th><th>結果</th><th>Email</th><th>原因</th><th>來源（雜湊）</th><th>瀏覽器</th></tr></thead><tbody>${d.events.map(e=>`<tr><td>${esc2(toTaipeiStr(e.at)||'—')}</td><td>${e.ok?'成功':'<span class="pill warn">失敗</span>'}</td><td>${esc2(e.email||'—')}</td><td>${esc2(e.reason)}</td><td>${esc2(e.ip)}</td><td>${esc2(e.ua)}</td></tr>`).join('')||'<tr><td colspan="6" class="mut" style="padding:14px">近 30 天沒有登入紀錄</td></tr>'}</tbody></table>`;
  owT('mem-table','mem-events');
}
function memLive(m){const e=document.getElementById('mem-live');if(!e||!m)return;
  e.innerHTML=[['off','關閉'],['owner','只有站主'],['all','站主與會員']].map(x=>`<button type="button" class="st-opt${m===x[0]?' on':''}" role="radio" aria-checked="${m===x[0]}" onclick="memLiveSet('${x[0]}')">${x[1]}</button>`).join('');}
async function memLiveSet(mode){
  const r=await fetch('/api/admin/live_quote',{method:'POST',headers:TS_H,body:JSON.stringify({mode})});
  const x=await r.json().catch(()=>({}));if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){toast(x.error||'操作失敗');return;}
  memLive(x.mode);toast('已更新，重新整理網頁後生效');
}
async function memberToggle(b){
  const dis=b.dataset.d==='1';
  if(dis&&!confirm('停權後這位會員無法登入，現有登入也會立刻失效。確定嗎？'))return;
  const r=await fetch('/api/admin/members/status',{method:'POST',headers:TS_H,body:JSON.stringify({sub:b.dataset.s,disabled:dis})});
  const x=await r.json().catch(()=>({}));if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){toast(x.error||'操作失敗');return;}
  toast(dis?'已停權':'已恢復');loadMembersPage();
}
async function memberSuspend(sub){
  const v=prompt('暫時停權幾天？到期會自動恢復（1～365）：','7');
  if(v==null)return;
  const days=parseInt(v,10);
  if(!(days>=1&&days<=365)){toast('請輸入 1～365 的天數');return;}
  const r=await fetch('/api/admin/members/suspend',{method:'POST',headers:TS_H,body:JSON.stringify({sub,days})});
  const x=await r.json().catch(()=>({}));if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){toast(x.error||'操作失敗');return;}
  toast('已暫時停權 '+days+' 天');loadMembersPage();
}
async function memberLogout(sub){
  if(!confirm('強制登出這位會員所有裝置？帳號仍可用，他需要重新登入。'))return;
  const r=await fetch('/api/admin/members/logout',{method:'POST',headers:TS_H,body:JSON.stringify({sub})});
  const x=await r.json().catch(()=>({}));if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){toast(x.error||'操作失敗');return;}
  toast('已強制登出');loadMembersPage();
}
async function memberDelete(sub,label){
  if(!confirm('永久刪除會員「'+label+'」？\n將一併刪除其自選股、分組與登入紀錄，不可復原。'))return;
  if(!confirm('再次確認：這個動作無法復原，確定要刪除嗎？'))return;
  const r=await fetch('/api/admin/members/delete',{method:'POST',headers:TS_H,body:JSON.stringify({sub})});
  const x=await r.json().catch(()=>({}));if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){toast(x.error||'操作失敗');return;}
  toast('已永久刪除');loadMembersPage();
}
/*owner-only:end*/
/* 12/27：登出沒有確定完成時要講明，不可當成功。回 null＝完成；否則回伺服器說明 */
async function outPost(u){
  try{const r=await fetch(u,{method:'POST',headers:TS_H});if(r.ok)return null;
    const j=await r.json().catch(()=>({}));return {code:j.code||'',error:j.error||'登出沒有完成，請稍後再試一次。'};
  }catch(e){return {code:'',error:'連不上網站，登出沒有完成，請稍後再試一次。'};}
}
async function logoutAll(){
  if(!confirm('要登出所有裝置嗎？包含這台，之後都需要重新登入。'))return;
  const m=await outPost('/auth/logout_all');
  if(m&&m.code!=='logout_incomplete'){alert(m.error);return;}   /* 一台都沒登出：留在原畫面，可以再按一次 */
  if(m){clearPrivateState();alert(m.error);}clearPrivateState();location.reload();
}
/* 2026-10-08：站主專用的頁面與按鈕（含需密碼的後台）預設隱藏，確認是站主後才顯示；一般會員完全看不到 */
/* 身分確認後才判斷是否站主（直接開連結進頁面時，身分可能尚未載入） */
async function _ownerNow(){if(!_meLoaded){try{await loadMe();}catch(e){}}return document.documentElement.classList.contains('is-owner');}
function applyRoleUI(){
  const owner=!_me.login_enabled||!!(_me.user&&_me.user.owner);
  document.documentElement.classList.toggle('is-owner',owner);
  window._ownerOnly=owner?[]:_OWN_PAGES;
  if(!owner&&_OWN_PAGES.includes(window._curPage))go('overview');
  ownShell(owner);
  if(window._ownWait&&!_me._err&&(!owner||document.getElementById('page-diag'))){const f=window._ownWait;window._ownWait=null;setTimeout(f,0);}   /* 直接開或重新整理站主頁：身分確認後才開（查不到身分時繼續等） */
/*owner-only:start*/
  if(owner&&_me.login_enabled)fetch('/api/admin/feedback?status=open',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(d&&d.counts)setEl('fb-open-badge',d.counts.open?String(d.counts.open):'');}).catch(()=>{});
/*owner-only:end*/
}
/* 站主頁由伺服器決定要不要送。開頁當下無法讀取身分時會拿到會員版：確認是站主後重新載入一次；5 分鐘內不重複，避免一直重載 */
function ownShell(owner){
  if(!owner||document.getElementById('page-diag'))return;
  window._ownerOnly=_OWN_PAGES;
  try{const t=+sessionStorage.getItem('ownShell')||0;if(Date.now()-t<3e5)return;sessionStorage.setItem('ownShell',String(Date.now()));}catch(e){return;}
  location.reload();
}
async function memberBtn(){
  if(!_me.user&&_me._err){loadMe(true);return;}
  if(!_me.user){loginConsent();return;}
  const m=await outPost('/auth/logout');
  if(m){clearPrivateState();alert(m.error);}clearPrivateState();location.reload();   /* 整頁重新載入：上一位的資料與進行中的請求全部作廢 */
}
async function loadMyStarList(){
  if(!_me.user){_wl=[];setEl('wl-count-badge',0);return;}
  const seq=(_mw.starSeq=(_mw.starSeq||0)+1);                 // 多個重讀同時進行時，只採用最新一次的結果，較慢回來的舊回應不覆蓋
  try{
    const r=await fetch('/api/my/watchlist',{cache:'no-store'});
    if(r.ok&&seq===_mw.starSeq){const d=await r.json();if(seq!==_mw.starSeq)return;_mw.star=d.grp;_mw.mine=d.mine||null;_mw.starOk=true;
      _wl=(d.items||[]).map(i=>({ticker:i.code+(i.market==='OTC'?'.TWO':'.TW'),code:i.code,name:i.name}));
      setEl('wl-count-badge',_wl.length);starPaint();}
  }catch(e){}
}
/* seen＝按下時畫面上是不是已加入。清單還沒讀到、或和畫面不同時，先更新星號並說明，不會把「加入」變成「移除」 */
async function toggleMyStar(ticker,seen){
  if(!_me.user){toast('請先用 Google 登入，才能使用自選股');return;}
  const code=String(ticker).split('.')[0];
  if(!_mw.starOk){await loadMyStarList();if(!_mw.starOk){toast('自選股暫時無法讀取，請稍後再試');return;}}
  const on=isInWatchlist(ticker),gs=(_mw.mine||{})[code]||[],grp=on&&gs.length===1?gs[0]:_mw.star||'自選股';
  if(seen!==undefined&&seen!==on){starPaint();toast(on?`這檔已經在自選股${gs.length?`「${gs.join('」「')}」`:''}`:'這檔目前不在自選股');return;}
  if(on&&gs.length>1){toast(`這檔在 ${gs.length} 個清單裡，請到自選股頁選要從哪一個移除`,{t:'去自選股',fn:()=>go('watchlist')});return;}
  _mw.starB=_mw.starB instanceof Set?_mw.starB:new Set();     // 每檔各一把鎖：同一顆連點只送一次，連點不同股票都要能送出
  if(_mw.starB.has(code))return;_mw.starB.add(code);
  try{
    const r=await fetch('/api/my/watchlist',{method:on?'DELETE':'POST',headers:TS_H,body:JSON.stringify({code,grp})});
    if(!r.ok){const d=await r.json().catch(()=>({}));toast(d.error||'操作失敗');return;}
    toast(on?`已從「${grp}」移除`:`已加入「${grp}」`,on?{t:'復原',fn:()=>mwUndo(code,code,grp)}:null);
  }catch(e){toast('操作失敗');return;}finally{_mw.starB.delete(code);}
  try{_v4o.wlDirty=true;}catch(e){}
  await loadMyStarList();
  if(document.getElementById('page-watchlist').classList.contains('on'))renderMyWatch();
}
const escA=x=>String(x==null?'':x).replace(/[<>&"']/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c]));
var _mw={grp:null,star:null,data:null,sort:{k:'change_pct',d:-1},view:'quote',t:null,edit:false,newg:false,delArm:false,q:'',res:null,open:false};
// 記住使用者的看盤樣式與排序偏好（存在瀏覽器，下次進來維持一樣）
(function mwLoadPref(){try{
  const p=JSON.parse(localStorage.getItem('mwPref')||'{}');
  if(p&&typeof p==='object'){
    if(['quote','trend','basic','chips'].includes(p.view))_mw.view=p.view;
    if(p.sort&&p.sort.k)_mw.sort={k:String(p.sort.k),d:p.sort.d===-1?-1:1};
  }
}catch(e){}})();
function mwSavePref(){try{localStorage.setItem('mwPref',JSON.stringify({view:_mw.view,sort:_mw.sort}));}catch(e){}
  try{MyPrefs.set({view:_mw.view,sort:_mw.sort});}catch(e){}}
// 會員個人偏好雲端化：登入後把看盤樣式／排序／主題存進帳號，換手機/電腦都一致（未登入仍只用瀏覽器）。
const MyPrefs={_ok:false,_server:null,_loaded:false,_t:null,
  async load(){try{const r=await fetch('/api/my/prefs',{cache:'no-store'});
    if(r.status===401){this._server=null;this._loaded=true;return;}            // 未登入：維持 localStorage
    if(r.ok){this._server=(await r.json()).prefs||{};this._loaded=true;this._ok=true;this.loadErr=false;this.apply();try{if(typeof f7SvDraw==='function')f7SvDraw();}catch(e){}}
    else{this._loaded=true;this.loadErr=true;try{if(window._curPage==='settings')stRender();}catch(e){}}   /* 12/05 會員審查：讀取失敗不能在設定頁顯示「已同步」 */
  }catch(e){this._loaded=true;this.loadErr=true;try{if(window._curPage==='settings')stRender();}catch(e2){}}},
  apply(){const p=this._server||{};
    if(['dark','light','system'].includes(p.theme)){try{applyThemeMode(p.theme,true);}catch(e){}}
    if(Array.isArray(p.ovh)){try{UiPrefs.setOvh(p.ovh,true);}catch(e){}}
    if(p.amt==='hide'||p.amt==='show'){try{UiPrefs.setAmt(p.amt,true);}catch(e){}}
    if(typeof p.home==='string'){try{homePut(p.home);}catch(e){}}
    if(['quote','trend','basic','chips'].includes(p.view))_mw.view=p.view;
    if(p.sort&&p.sort.k)_mw.sort={k:String(p.sort.k),d:p.sort.d===-1?-1:1};
    try{localStorage.setItem('mwPref',JSON.stringify({view:_mw.view,sort:_mw.sort}));}catch(e){}
    /* 2026-12-02 個人設定：漲跌配色跟帳號同步（帳號有值才套用，沒有就沿用本機） */
    if(['tw','intl','acc'].includes(p.marketPalette)&&document.documentElement.getAttribute('data-mp')!==p.marketPalette){try{UiPrefs.setMp(p.marketPalette,true);}catch(e){}}
    /* 2026-12-03：K 線設定（均線週期、預設疊圖／副圖、對數座標）跟帳號同步 */
    if(typeof p.kline==='string'&&p.kline){try{KlPrefs.set(KlPrefs.parse(p.kline),true);}catch(e){}}},
  set(patch){this._server=Object.assign({},this._server||{},patch);this._dirty=Object.assign(this._dirty||{},patch);               // 合併＋防抖寫回
    if(this._t)clearTimeout(this._t);this._t=setTimeout(()=>this._flush(),600);},
  /* Codex #285 第 2 輪：寫回帳號失敗不再無聲——提示「已先存在這台瀏覽器」，設定頁也標示未同步（未登入 401 不提示） */
  /* 12/27：只送這台改過的項目（伺服器會合併），不然舊分頁換個主題會把別台剛存的條件蓋掉；失敗的留著下次一起送 */
  async _flush(){let ok=false,quiet=false;const send=this._dirty||{};this._dirty=null;const seq=(this._seq=(this._seq||0)+1);   // 只讓最新送出的請求決定同步狀態
    try{const r=await fetch('/api/my/prefs',{method:'PUT',headers:TS_H,body:JSON.stringify({prefs:send})});ok=r.ok;quiet=r.status===401;}catch(e){}
    if(!ok&&!quiet)this._dirty=Object.assign({},send,this._dirty||{});
    if(seq!==this._seq)return;
    this.syncErr=!ok&&!quiet;if(ok)this.loadErr=false;
    if(this.syncErr){try{toast('設定沒能同步到帳號，已先存在這台瀏覽器；稍後再調整一次即可重新同步');}catch(e){}}
    try{if(window._curPage==='settings')stRender();}catch(e){}}};
try{MyPrefs.load();}catch(e){}

// 到價提醒設定視窗（從自選股每列／個股頁的 🔔 開啟；只有被明確呼叫時才會打開）
/* 升降單位：股票六級距；00／02 開頭的 ETF、ETN 未滿 50 元 0.01、以上 0.05。上漲往上取、下跌往下取，換算後一定在目前股價的外側 */
function pxTick(v,code,up){const t=/^0[02]/.test(code)?(v<50?.01:.05):v<10?.01:v<50?.05:v<100?.1:v<500?.5:v<1000?1:5,n=v/t;return +((up?Math.ceil(n-1e-6):Math.floor(n+1e-6))*t).toFixed(2);}
let _amBack=null,_amN=0;
function amShow(el){_amBack=document.activeElement;el.hidden=false;}
function amHide(el){if(el.hidden)return;el.hidden=true;const b=_amBack;_amBack=null;if(b&&b.isConnected)b.focus({preventScroll:true});}
document.addEventListener('keydown',e=>{const m=e.key==='Tab'&&document.querySelector('.amodal:not([hidden])');if(!m)return;
  const L=[...m.querySelectorAll('button,input,textarea')].filter(x=>!x.disabled&&x.offsetParent),a=L[0],z=L[L.length-1],c=document.activeElement;
  if(!m.contains(c)||c===(e.shiftKey?a:z)){e.preventDefault();(e.shiftKey?z:a).focus();}});
/* 12/29 每個方向最多 3 個價位：第一個是原本的欄位，其餘用 amAdd 加列 */
function amMore(k){return [...document.querySelectorAll(`#am-m${k} input`)];}
function amAdd(k,v){
  const n=amMore(k).length;if(n>=2)return;
  const up=k==='t',d=document.createElement('div');d.className='am-m';
  d.innerHTML=`<input type="number" inputmode="decimal" step="any" min="0" aria-label="${up?'上漲':'下跌'}提醒價，另一個價位"><button type="button" onclick="amDrop(this,'${k}')">移除</button>`;
  document.getElementById('am-m'+k).appendChild(d);
  const i=d.querySelector('input');if(v!=null)i.value=v;else i.focus();
  document.getElementById('am-a'+k).hidden=n+1>=2;
}
function amDrop(b,k){b.parentNode.remove();const a=document.getElementById('am-a'+k);a.hidden=false;a.focus();}
async function mwAlertOpen(code,name,price,day){      /* day：價格的日期；盤中即時價傳 'live' */
  if(!(_me&&_me.user)){toast('請先用 Google 登入，才能設定到價提醒');return;}
  const el=document.getElementById('alert-modal');
  setEl('am-title',`到價提醒：${name?name+"（"+code+"）":code}`);
  setEl('am-cur',price!=null&&price!==''?`${(el.dataset.pl=day==='live'?'盤中價':day?ovSd(day)+' 收盤':'最近價格')} ${_fmtN(price,2)}`:'');
  const tI=document.getElementById('am-target'),sI=document.getElementById('am-stop');
  const _p=(price!=null&&price!==''&&+price>0)?+price:null,_r=v=>v>=100?Math.round(v):Math.round(v*10)/10;
  tI.placeholder=_p?`例如 ${_r(_p*1.05)}`:'';sI.placeholder=_p?`例如 ${_r(_p*0.95)}`:'';   // 依最近價格 ±5% 示範，沒有股價就不放範例
  tI.value='';sI.value='';['t','s'].forEach(k=>{setHtml('am-m'+k,'');document.getElementById('am-a'+k).hidden=true;});el._was=null;el._ok='';el._cur=null;el.dataset.code=code;el.dataset.price=_p||'';amShow(el);
  /* 12/27 快捷：依最近價格換算，取到升降單位 */
  [['am-qt','am-target',[3,5,10]],['am-qs','am-stop',[-3,-5,-10]]].forEach(([q,i,L])=>setHtml(q,_p?L.map(k=>{const v=pxTick(_p*(1+k/100),code,k>0);return `<button type="button" onclick="document.getElementById('${i}').value='${v}'">${k>0?'+':'−'}${Math.abs(k)}%<small>${Number(v).toLocaleString('en-US',{maximumFractionDigits:2,minimumFractionDigits:(String(v).split('.')[1]||'').length})}</small></button>`;}).join(''):''));
  document.getElementById('am-del').style.display='none';
  /* 1/1：原本的設定讀到之前不能填也不能存，否則會把沒看到的另一個方向清掉，或填到一半被舊值蓋掉 */
  {const b=document.getElementById('am-save');if(b)b.textContent='儲存';}
  const rd=(++_amN),fr=x=>[...el.querySelectorAll('.fld input,.fld button')].forEach(i=>{i.disabled=x;}),sb=document.getElementById('am-save'),cu=document.getElementById('am-cur').textContent;
  fr(true);sb.disabled=true;setEl('am-cur','讀取原本的設定中');
  try{const r=await fetch('/api/my/alerts',{cache:'no-store'});   // 帶出已設定過的值（如果有）
    if(rd!==_amN||el.dataset.code!==code)return;
    if(!r.ok)throw 0;
    {const cur=((await r.json()).alerts||[]).find(a=>a.code===code);if(rd!==_amN||el.dataset.code!==code)return;fr(false);sb.disabled=false;setEl('am-cur',cu);
      ['t','s'].forEach(k=>{document.getElementById('am-a'+k).hidden=false;});
      el._was=[cur&&cur.target,cur&&cur.stop,...((cur&&cur.more)||[]).map(x=>x.price)].filter(x=>x!=null);   // 讀到了才送出其他價位；未取得就不動它們
      ((cur&&cur.more)||[]).forEach(x=>amAdd(x.side==='target'?'t':'s',x.price));
      el._cur=cur||null;if(cur){tI.value=cur.target!=null?cur.target:'';sI.value=cur.stop!=null?cur.stop:'';document.getElementById('am-del').style.display='';}}
  }catch(e){if(rd===_amN)setHtml('am-cur',`原本的提醒暫時無法讀取，先不能修改。<button type="button" class="tx-b" onclick="mwAlertOpen('${jsA(code)}',${jsT(name||'')},${_p||'null'},'${jsA(day||'')}')">重新讀取</button>`);return;}
  setTimeout(()=>{try{tI.focus();}catch(e){}},50);
}
function mwAlertClose(){_amN++;const el=document.getElementById('alert-modal');if(el)amHide(el);}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){const el=document.getElementById('alert-modal');if(el&&!el.hidden)mwAlertClose();}});
async function mwAlertSave(){
  const el=document.getElementById('alert-modal'),code=el.dataset.code,sb=document.getElementById('am-save');if(sb.disabled)return;
  const t=document.getElementById('am-target').value.trim(),near=el.dataset.pl||'最近價格',s=document.getElementById('am-stop').value.trim();
  const num=k=>amMore(k).map(x=>x.value.trim()).filter(Boolean).map(Number),mt=num('t'),ms=num('s'),was=el._was||[];
  const T=[...(t?[+t]:[]),...mt],D=[...(s?[+s]:[]),...ms],px=+el.dataset.price||null;
  if(!T.length&&!D.length){toast('請至少填一個提醒價');return;}
  if([...T,...D].some(v=>!(v>0))){toast('提醒價要大於 0');return;}
  if(T.length&&D.length&&Math.min(...T)<=Math.max(...D)){toast('上漲提醒價要高於下跌提醒價');return;}
  /* 盤中的價格可能已經離最近收盤有一段距離：新填的價位在另一側時先說明，再按一次才存；沒有改的價位不提 */
  {const u=T.find(v=>px&&v<=px&&!was.includes(v)),d=D.find(v=>px&&v>=px&&!was.includes(v)),k=[u,d].join();
    if((u!=null||d!=null)&&el._ok!==k){el._ok=k;toast(`${u!=null?`上漲提醒價 ${_fmtN(u,2)} 沒有高於`:`下跌提醒價 ${_fmtN(d,2)} 沒有低於`}${near} ${_fmtN(px,2)}，存下後可能馬上就通知。確定的話再按一次「儲存」`);return;}}
  if(px&&(T.some(v=>v>px*3)||D.some(v=>v<px/3))){toast(`提醒價離${near} ${_fmtN(px,2)} 太遠，請確認是否輸入錯誤`);return;}
  const me=_amN,say=m=>toast(me===_amN?m:`${code}：${m}`);      /* 1/2：等待時關掉、改開另一檔，遲到的回應不動新的視窗 */
  sb.disabled=true;sb.textContent='儲存中';      /* 等伺服器回應，連按不會送兩次 */
  try{const r=await fetch('/api/my/alerts',{method:'PUT',headers:TS_H,body:JSON.stringify({code,target:t||null,stop:s||null,...(el._was?{more:{target:mt,stop:ms}}:{})})});
    const j=await r.json().catch(()=>({}));if(!r.ok){say(j.error||'設定失敗');return;}
    if(j.notify===false)toast('已存下，但你關閉了到價提醒的通知，到價時不會收到',{t:'去設定',fn:()=>mfToSet()});else say('已設定到價提醒');if(me===_amN)mwAlertClose();try{renderMyAlerts();}catch(e){}}catch(e){say('設定失敗，請稍後再試');}
  finally{if(me===_amN||el.hidden){sb.disabled=false;sb.textContent='儲存';}}
}
async function mwAlertDelete(){
  const el=document.getElementById('alert-modal'),code=el.dataset.code,me=_amN,say=m=>toast(me===_amN?m:`${code}：${m}`);
  /* 12/05 會員審查：伺服器沒刪成功就不說已移除 */
  try{const r=await fetch('/api/my/alerts',{method:'DELETE',headers:TS_H,body:JSON.stringify({code})});r.ok?maUndo('已移除提醒',el._cur):say('移除失敗，請稍後再試');}catch(e){say('移除失敗，請檢查網路後再試');}
  if(me===_amN)mwAlertClose();try{renderMyAlerts();}catch(e){}
}
// 我的到價提醒管理清單（顯示在自選股頁最上方；一眼看到所有提醒＋今日是否觸發，可編輯/刪除）
/* 1/2：連續刪改時，先送出、較晚回來的舊結果不可蓋掉新的 */
let _maSeq=0,_maL=[];
/* 刪除後可以復原：把原本的價位原樣存回去 */
function maUndo(msg,a){toast(msg,a?{t:'復原',fn:async()=>{const p=k=>(a.more||[]).filter(x=>x.side===k).map(x=>x.price);let ok=false;
  try{ok=(await fetch('/api/my/alerts',{method:'PUT',headers:TS_H,body:JSON.stringify({code:a.code,target:a.target,stop:a.stop,more:{target:p('target'),stop:p('stop')}})})).ok;}catch(e){}
  toast(ok?'已放回提醒':'復原失敗，請重新設定');renderMyAlerts();}}:null);}
async function renderMyAlerts(){
  const el=document.getElementById('my-alerts-card');if(!el)return;const q=++_maSeq;
  if(!(_me&&_me.user)){el.innerHTML='';return;}
  try{
    const r=await fetch('/api/my/alerts?px=1',{cache:'no-store'});if(!r.ok)throw 0;const a=(await r.json()).alerts||[];if(q!==_maSeq)return;_maL=a;
    if(!a.length){el.innerHTML='';return;}                       // 沒設定就不佔版面
    const today=new Date(Date.now()+8*3600e3).toISOString().slice(0,10);
    const row=x=>{const f=x.fired||{};
      return `<div class="ma-row">
        <button type="button" class="ma-nm" onclick="goToInstrument('${jsA(escA(x.code))}')">${escH(x.name||x.code)}<small>${escH(x.code)}</small></button>
        <div class="ma-px">${[['target',x.target,f.target],...(x.more||[]).map(m=>[m.side,m.price,m.fired]),['stop',x.stop,f.stop]].filter(m=>m[1]!=null).sort((a,b)=>b[1]-a[1]).map(([k,v,d])=>`<span style="white-space:nowrap">${k==='target'?'漲':'跌'}到 ${_fmtN(v,2)}${d===today?` <span style="color:var(--${k==='target'?'up':'down'})">（今日已${k==='target'?'到':'破'}）</span>`:''}</span>`).join('　')}</div>
        <div class="ma-act"><button type="button" class="tx-b" onclick="mwAlertOpen('${jsA(x.code)}',${jsT(x.name||'')},${x.price>0?+x.price:'null'},'${x.live?'live':jsA(x.quote_date||'')}')">編輯</button><button type="button" class="tx-b" onclick="myAlertDel('${jsA(escA(x.code))}')">刪除</button></div>
      </div>`;};
    el.innerHTML=a.map(row).join('');
  }catch(e){if(q!==_maSeq)return;el.innerHTML='<div class="o-lbl" style="padding:12px 0">到價提醒暫時無法讀取，已設定的提醒不受影響。<button type="button" class="tx-b" onclick="renderMyAlerts()">重新讀取</button></div>';}
}
async function myAlertDel(code){
  try{const r=await fetch('/api/my/alerts',{method:'DELETE',headers:TS_H,body:JSON.stringify({code})});r.ok?maUndo('已刪除提醒',_maL.find(x=>x.code===code)):toast('刪除失敗，請稍後再試');}catch(e){toast('刪除失敗，請檢查網路後再試');}
  renderMyAlerts();
}
const MW_VIEWS={quote:'報價',trend:'走勢',basic:'基本',chips:'籌碼'};
async function mwFetch(){
  const p=new URLSearchParams();if(_mw.grp)p.set('grp',_mw.grp);if(_mw.view!=='quote')p.set('view',_mw.view==='trend'?'cards':_mw.view);if(wlSerWant())p.set('series','1');   /* 近 60 日序列跟著同一支請求 */
  /* ★ 2026-12-03（程式審查 P0）：網路錯誤／JSON 解析失敗原本直接拋出 → 骨架畫面永遠轉圈；
     切換分組時較舊的回應晚到會把分組改回去 → 只採用最新一次請求，較舊的回 null（呼叫端略過即可） */
  const g=_sessGen,my=(_mw.seq=(_mw.seq||0)+1);
  try{
    const r=await fetch('/api/my/watchlist'+(p.toString()?'?'+p:''),{cache:'no-store'});
    if(g!==_sessGen)return false;
    if(my!==_mw.seq)return null;
    if(r.status===401){_mw.data=null;return false;}
    if(!r.ok)return false;
    const j=await r.json();if(g!==_sessGen)return false;
    if(my!==_mw.seq)return null;
    _mw.data=j;_mw.grp=_mw.data.grp;wlSerTake(j);
  }catch(e){return false;}
  _mw.at=new Date();   // P2-B B09：最後成功更新時間（顯示於頁尾）
  return true;
}
async function renderMyWatch(){
  const el=document.getElementById('watchlist-container');if(!el)return;
  if(!_me.user&&_me._err){el.innerHTML=failBox('正在重新確認登入狀態','網站暫時連不上，清單還在；恢復後會自動顯示。','loadMe(true)');return;}
  if(!_me.user){
    el.innerHTML='<div class="empty"><div class="empty-label">自選股</div>用 Google 登入後，就能建立自己的自選股清單（多組分類、即時報價、訊號與處置注意提示）。<div style="margin-top:14px"><button class="btn primary" onclick="loginConsent()">Google 登入</button></div></div>';
    return;
  }
  if(!_mw.data)el.innerHTML='<div class="skel-wrap" role="status" aria-label="載入中"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';
  const _ok=await mwFetch();
  if(_ok===null)return;                 /* 有更新的請求在路上，由它負責畫面 */
  if(!_ok&&!_mw.data){el.innerHTML=failBox('自選股暫時無法讀取','清單還在，只是本次未取得。','renderMyWatch()');return;}   /* 有上一份就照舊畫（頁尾標更新時間），一分鐘後自動再讀 */
  if(!_mw.data.items.length)_mw.open=true;
  mwDraw();
  clearInterval(_mw.t);
  _mw.t=setInterval(async()=>{
    if(document.hidden||!document.getElementById('page-watchlist').classList.contains('on')){return;}
    // ★ 2026-11-11 P2-B B09（更新不打擾）：使用者正聚焦清單內的排序選單/按鈕/輸入（搜尋框除外，
    //   其焦點與游標會還原），或正在清單內選取文字（閱讀/複製）時，跳過本輪重畫、下一輪再更新。
    try{
      const host=document.getElementById('watchlist-container'),ae=document.activeElement;
      if(host&&ae&&ae.id!=='mw-in'&&host.contains(ae)&&/^(SELECT|BUTTON|INPUT)$/.test(ae.tagName))return;
      const sel=window.getSelection();
      if(host&&sel&&!sel.isCollapsed&&sel.anchorNode&&host.contains(sel.anchorNode))return;
    }catch(e){}
    if(await mwFetch())mwDraw(true);
  },60000);
}
const mwCol=n=>n==null?'var(--t3)':n>0?'var(--up)':n<0?'var(--down)':'var(--t2)';
const mwArrow=n=>n==null?'':n>0?'▲':n<0?'▼':'';
/* 12/27：交易限制名單（暫停交易、變更交易、處置、注意）還未取得時要講明，不可讓沒有標示看起來像沒有限制 */
function mwNote(d){
  const s=d.flags_status||{},p=d.pending||[],t=[];
  if(s.state==='pending'||s.state==='unavailable')t.push('交易限制名單讀取中：暫停交易、變更交易、處置與注意的標示還沒有取得，沒有標示不代表沒有限制。');
  else if(s.state==='stale')t.push(`交易限制名單暫時更新不到，目前是 ${esc2(s.date||'—')} 的名單。`);
  else if(s.state==='partial')t.push('部分交易限制名單暫時無法讀取，標示可能不完整。');
  if(p.length)t.push(`${esc2(p.join('、'))}讀取中，先顯示「—」或上一份，稍後自動更新。`);
  return t.length?`<div class="mut" role="status" id="mw-note" style="font-size:13px;line-height:20px;margin:10px 0">${t.join('<br>')}</div>`:'';}
/* 表格本體 mwDraw 在 37d */
function mwSort(c){_mw.sort=_mw.sort.k===c?{k:c,d:-_mw.sort.d}:{k:c,d:(c==='code'||c==='name')?1:-1};mwSavePref();mwDraw(true);}
function mwSortSel(c){_mw.sort={k:c,d:(c==='code'||c==='name')?1:-1};mwSavePref();mwDraw(true);}
function mwSortDir(){_mw.sort={k:_mw.sort.k,d:-_mw.sort.d};mwSavePref();mwDraw(true);}
/* 12/31：按下去馬上換選中的按鈕，表格先變淡等新欄位；沒拿到就回到原本的檢視並說明 */
function mwViewOn(v,busy){const c=document.getElementById('watchlist-container');if(!c)return;c.classList.toggle('mw-wait',!!busy);
  c.querySelectorAll('.mw-segs .mw-seg').forEach(b=>{const on=(b.getAttribute('onclick')||'')===`mwView('${v}')`;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on));});}
async function mwView(v){
  if(_mw.view===v)return;
  const was=_mw.data?(_mw.was={v:_mw.view,d:_mw.data,g:_mw.grp}):_mw.was;      /* 連按時記住最後一份有畫出來的 */
  _mw.view=v;_mw.data=null;mwViewOn(v,true);
  const ok=await mwFetch();if(ok===null)return;                                  /* 有更新的請求在路上，由它收尾 */
  if(ok){mwSavePref();mwViewOn(v,false);mwDraw();return;}
  if(was&&!_mw.data&&_mw.grp===was.g&&_me&&_me.user){_mw.view=was.v;_mw.data=was.d;mwViewOn(was.v,false);mwDraw();toast('這個檢視暫時無法讀取，先保留原本的內容');}
  else{mwViewOn(v,false);renderMyWatch();}
}
function mwEdit(){_mw.edit=!_mw.edit;mwDraw(true);}
function mwOpen(v){_mw.open=v;mwRenderRes();}
function mwClear(){const i=document.getElementById('mw-in');if(i){i.value='';i.focus();}_mw.q='';_mw.res=null;_mw.resQ=null;_mw.bk=null;document.querySelector('.wl-search')?.classList.remove('has');mwRenderRes();}
async function mwEnter(){
  const q=(document.getElementById('mw-in').value||'').trim(),g0=_mw.grp;
  if(!q)return;
  if(mwCodes(q).length>1){_mw.bk&&_mw.bk.items&&_mw.bk.q===q?mwBkAdd():mwBkCheck(q);return;}
  /* 12/05 會員審查：打字後馬上按 Enter 時，_mw.res 可能還是上一個關鍵字的結果（150ms 防抖＋請求中），會加錯股票。
     結果不屬於目前關鍵字就先當場查一次，查完輸入框已改就不動作。 */
  if(_mw.resQ!==q||!_mw.res){
    clearTimeout(_mwT);
    let d=null;try{const rr=await fetch('/api/screener?limit=12&q='+encodeURIComponent(q));if(rr.ok)d=await rr.json();}catch(e){}
    if(((document.getElementById('mw-in')||{}).value||'').trim()!==q||_mw.grp!==g0)return;
    if(!d||!Array.isArray(d.items)){_mw.res=null;_mw.resQ=null;_mw.resErr=true;mwRenderRes();toast('搜尋失敗，請稍後再試');return;}
    _mw.res=d.items;_mw.resQ=q;_mw.resErr=false;mwRenderRes();
  }
  const r=(_mw.res||[]);const ex=r.find(x=>x.code===q.toUpperCase())||(r.length===1?r[0]:null);
  if(ex)mwAdd(ex.code,ex.name);else toast(r.length?'請從下方清單點選要加入的股票':'查無符合的股票，請確認代號或名稱');
}
async function mwGroup(n){_mw.grp=n;_mw.data=null;_mw.edit=false;_mw.delArm=false;await renderMyWatch();}
async function mwNewGroup(go){
  if(!go){_mw.newg=true;mwDraw();return;}
  const n=((document.getElementById('mw-gn')||{}).value||'').trim();if(!n){toast('請輸入清單名稱');return;}
  if(_mw.ngB)return;_mw.ngB=true;      /* 送出中：連按不會建兩次 */
  try{
  const r=await fetch('/api/my/groups',{method:'POST',headers:TS_H,body:JSON.stringify({name:n})});
  const d=await r.json().catch(()=>({}));if(!r.ok){toast(d.error||'新增失敗');return;}
  _mw.newg=false;_mw.grp=n.slice(0,12);_mw.data=null;renderMyWatch();
  }catch(e){toast('新增失敗，請稍後再試');}finally{_mw.ngB=false;}
}
async function mwDelGroup(){
  const n=_mw.grp;if(!n)return;
  if(!_mw.delArm){_mw.delArm=true;mwDraw(true);setTimeout(()=>{if(_mw.delArm){_mw.delArm=false;if(document.getElementById('mw-in'))mwDraw(true);}},5000);return;}
  _mw.delArm=false;
  const r=await fetch('/api/my/groups',{method:'DELETE',headers:TS_H,body:JSON.stringify({name:n})});
  const d=await r.json().catch(()=>({}));if(!r.ok){toast(d.error||'刪除失敗');return;}
  _mw.grp=null;_mw.data=null;try{_v4o.wlDirty=true;}catch(e){}await loadMyStarList();renderMyWatch();
}
async function mwRemove(code){
  const grp=_mw.grp,it=((_mw.data||{}).items||[]).find(x=>x.code===code);let ok=false;
  if(it){_mw.data.items=_mw.data.items.filter(x=>x!==it);mwDraw(true);}      /* 先從畫面拿掉；沒刪成功時下面重讀會放回來 */
  try{const r=await fetch('/api/my/watchlist',{method:'DELETE',headers:TS_H,body:JSON.stringify({code,grp})});ok=r.ok;if(!ok)toast('移除失敗，請稍後再試');}catch(e){toast('移除失敗，請檢查網路後再試');}
  if(ok)toast(`已移除 ${(it&&it.name)||code}`,{t:'復原',fn:()=>mwUndo(code,(it&&it.name)||code,grp)});
  try{_v4o.wlDirty=true;}catch(e){}
  await mwFetch();mwDraw(true);loadMyStarList();
}
/* 移到或加到另一個清單：先加入目的清單，確認成功才從原清單移除；任何一步失敗，股票至少還在其中一個清單。v＝「m:清單」移到、「a:清單」加到 */
let _mwMv=false;
async function mwMove(v,code){
  const mv=String(v||'')[0]==='m',to=String(v||'').slice(2),grp=_mw.grp,g=_sessGen,it=((_mw.data||{}).items||[]).find(x=>x.code===code),nm=(it&&it.name)||code;
  if(!to||to===grp||_mwMv)return;_mwMv=true;
  const req=async(method,w)=>{try{const r=await fetch('/api/my/watchlist',{method,headers:TS_H,body:JSON.stringify({code,grp:w})}),j=await r.json().catch(()=>({}));return r.ok&&j.ok?'':j.error||'請稍後再試';}catch(e){return '請檢查網路後再試';}};
  try{
    const e1=await req('POST',to);if(g!==_sessGen)return;
    if(e1)toast(`沒有加入「${to}」：${e1}。${nm} 仍在「${grp}」`);
    else if(!mv)toast(`${nm} 已加到「${to}」`);
    else{const e2=await req('DELETE',grp);if(g!==_sessGen)return;toast(e2?`${nm} 已加到「${to}」，但沒有從「${grp}」移除，兩個清單都有`:`${nm} 已移到「${to}」`);}
    try{_v4o.wlDirty=true;}catch(e){}
  }finally{_mwMv=false;}
  await mwFetch();mwDraw(true);loadMyStarList();
}
async function mwUndo(code,name,grp){
  let ok=false;try{ok=(await fetch('/api/my/watchlist',{method:'POST',headers:TS_H,body:JSON.stringify({code,grp})})).ok;}catch(e){}
  toast(ok?`已放回 ${name}`:'復原失敗，請重新加入');if(!ok)return;_mw.serX=true;try{_v4o.wlDirty=true;}catch(e){}
  if(await mwFetch())mwDraw(true);loadMyStarList();
}
var _mwT=null;
function mwSearch(){
  clearTimeout(_mwT);const i=document.getElementById('mw-in');const q=(i.value||'').trim();_mw.q=q;_mw.open=true;_mw.resErr=false;
  i.parentElement.classList.toggle('has',!!q);
  if(!q){_mw.res=null;_mw.resQ=null;_mw.bk=null;mwRenderRes();return;}
  if(_mw.bk&&_mw.bk.q!==q){_mw.bk=null;mwRenderRes();}   /* 改了內容，上一批核對結果就作廢 */
  if(mwCodes(q).length>1){_mwT=setTimeout(()=>mwBkCheck(q),400);return;}
  _mw.bk=null;
  _mwT=setTimeout(async()=>{
    try{
      const rr=await fetch('/api/screener?limit=12&q='+encodeURIComponent(q));
      const d=rr.ok?await rr.json():null;
      if(((document.getElementById('mw-in')||{}).value||'').trim()!==q)return;
      if(!d||!Array.isArray(d.items))throw new Error('search');
      _mw.res=d.items;_mw.resQ=q;
    }catch(e){if(((document.getElementById('mw-in')||{}).value||'').trim()!==q)return;_mw.res=null;_mw.resQ=null;_mw.resErr=true;toast('搜尋失敗，請稍後再試');}
    mwRenderRes();
  },150);
}
/* 2026-12-03 修正：WL_HOT 從未定義 → 新會員自選股頁 JS 錯誤、加入建議不顯示。固定常見標的（代號／名稱皆為公開資訊） */
const WL_HOT=[['2330','台積電'],['2317','鴻海'],['2454','聯發科'],['2308','台達電'],['2881','富邦金'],['2882','國泰金'],['2412','中華電'],['0050','元大台灣50'],['0056','元大高股息'],['00878','國泰永續高股息']];
function mwRenderRes(){
  const box=document.getElementById('mw-res');if(!box)return;
  if(!_mw.open){box.innerHTML='';return;}
  if(_mw.bk){mwBkDraw(box);return;}
  const have=new Set((_mw.data?_mw.data.items:[]).map(i=>i.code));
  if(!_mw.q){
    const seen=new Set(),sug=[];
    (_signals||[]).slice(0,8).forEach(x=>{const c=x.code||String(x.ticker||'').split('.')[0];if(c&&!seen.has(c)){seen.add(c);sug.push([c,x.name||c,true]);}});
    WL_HOT.forEach(([c,n])=>{if(!seen.has(c)){seen.add(c);sug.push([c,n,false]);}});
    const chip=s=>`<button class="wl-chip${have.has(s[0])?' on':''}" ${have.has(s[0])?'disabled':`onclick="mwAdd('${jsA(s[0])}',${jsT(s[1])})"`}><i>${have.has(s[0])?TS_IC.ck:TS_IC.pl}</i>${esc2(s[1])}<span class="mut"> ${esc2(s[0])}</span></button>`;
    const a=sug.filter(s=>s[2]),b=sug.filter(s=>!s[2]);
    box.innerHTML=`<div class="wl-res"><div class="wl-res-h"><span>點一下即可加入；也可以一次貼上多個代號</span><button onclick="mwOpen(false)">收起</button></div>
      ${a.length?`<div class="wl-sec">今日訊號</div><div class="wl-sug">${a.map(chip).join('')}</div>`:''}
      <div class="wl-sec">常看標的</div><div class="wl-sug">${b.map(chip).join('')}</div></div>`;
    return;
  }
  if(_mw.res===null){box.innerHTML=`<div class="wl-res"><div class="wl-res-h"><span>${_mw.resErr?'搜尋失敗，請稍後再試':'搜尋中…'}</span></div></div>`;return;}
  const rows=_mw.res.map(x=>{
    const on=have.has(x.code),cp=x.change_pct,pr=x.close!=null?x.close:x.price;
    return `<div class="wl-r"><div class="nm"><b>${esc2(x.name)}</b><span>${esc2(x.code)}${x.sector?'　'+esc2(x.sector):''}</span></div>
      <div class="qt">${pr!=null?`<b style="color:${mwCol(cp)}">${_fmtN(pr,2)}</b><span style="color:${mwCol(cp)}">${cp!=null?_sg(cp,2)+'%':''}</span>`:''}</div>
      <button class="wl-add${on?' on':''}" ${on?'disabled':`onclick="mwAdd('${jsA(x.code)}',${jsT(x.name)})"`}>${on?'已加入':'＋ 加入'}</button></div>`;}).join('');
  box.innerHTML=`<div class="wl-res"><div class="wl-res-h"><span>${_mw.res.length?'找到 '+_mw.res.length+' 檔':'沒有符合的股票'}</span><button onclick="mwOpen(false)">收起</button></div>${rows||'<div class="gs-empty">找不到符合的股票，請確認代號或名稱</div>'}</div>`;
}
async function mwAdd(code,name){
  const A=_mw.adding=_mw.adding||new Set(),k=_mw.grp+'|'+code;if(A.has(k))return;A.add(k);      /* 1/2：連按只送一次 */
  let r=null,d={};
  try{r=await fetch('/api/my/watchlist',{method:'POST',headers:TS_H,body:JSON.stringify({code,grp:_mw.grp})});d=await r.json().catch(()=>({}));}catch(e){}
  A.delete(k);
  if(!r){toast('連線中斷，不確定有沒有加入，正在重新讀取清單');try{await mwFetch();mwDraw(true);loadMyStarList();}catch(e){}return;}
  if(!r.ok){toast(d.error||'加入失敗');return;}
  toast('已加入 '+(name||code));_wlx.newsAt=0;wlnLoad();_mw.serX=true;try{_v4o.wlDirty=true;}catch(e){}
  await mwFetch();mwDraw(true);loadMyStarList();
}
document.addEventListener('click',e=>{if(_mw.open&&!e.target.closest('.wl-search')&&!e.target.closest('#mw-res')&&_mw.data&&_mw.data.items.length){_mw.open=false;mwRenderRes();}});
loadWatchlist();
