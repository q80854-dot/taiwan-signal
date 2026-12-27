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
  _sessGen++;
  try{_mw.data=null;}catch(e){}try{_cp.s={};_cp.hit=[];_insNav=null;setHtml('gs-dd','');document.getElementById('gs-dd').classList.remove('on');}catch(e){}try{v5DrClear();_lay={st:'',items:[],rev:0,local:false,msg:'',busy:false};}catch(e){}
  try{clearTimeout(MyPrefs._t);MyPrefs._ok=false;MyPrefs._server=null;MyPrefs._dirty=null;f7SvDraw();}catch(e){}
  try{recClear();}catch(e){}
  try{mkbDraw(null);}catch(e){}   /* 市場列：站主才有的指數不留給下一個登入的人 */
  _wl=[];setEl('wl-count-badge',0);
  try{clearInterval(_wlx.t);Object.assign(_wlx,{row:null,news:null,newsAt:0,code:null});}catch(e){}
  try{_events=[];updateEvBadge();}catch(e){}
  try{_v4o.wl=null;_v4o.wlFull=null;_v4o.wlSt=null;_v4o.loaded=false;}catch(e){}try{_x9.wl=null;}catch(e){}try{_x6.k6=null;_x7.c=null;}catch(e){}
  ['events-body','ev9-body','news-watch','wlx-p-news','wlx-p-sig','wlx-swn','watchlist-container','v4o-wl','v4o-nt','v4o-sum','wl9-cards'].forEach(id=>{const e=document.getElementById(id);if(e)e.innerHTML='';});
}
const TS_H={'X-TS':'1','Content-Type':'application/json'};
/* 12/27：伺服器暫時不能確認身分（資料庫不通等）≠ 登出。這一頁確認過的身分記在 _meOk，查不到時沿用它的外觀與畫面，
   背景重試；權限一律由伺服器判斷（讀不到身分時 API 全部回 503），畫面沿用不會多給任何資料。真的換了人才清畫面。 */
var _meOk=null;
function meBack(first){   /* 恢復後自動回來：這一頁從沒確認過身分（內容都沒載到）→ 重新載入一次；否則只補讀目前畫面 */
  if(first){let t=0;try{t=+sessionStorage.getItem('tsMeBack')||0;}catch(e){}
    if(Date.now()-t>60e3){try{sessionStorage.setItem('tsMeBack',String(Date.now()));}catch(e){}setTimeout(()=>location.reload(),Math.random()*2000);}
    return;}
  [()=>fetchState(),()=>loadEvents(),()=>{if(window._curPage==='watchlist')renderMyWatch();},()=>{if(window._curPage==='overview'){fetchOverviewDash();v4oWatch();}}].forEach(f=>{try{f();}catch(e){}});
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
    try{const pk=localStorage.getItem('tsIdent');if(pk!==k){if(pk)['v5-recent','is9-recent','tsCompare'].forEach(x=>localStorage.removeItem(x));localStorage.setItem('tsIdent',k);}}catch(e){}   /* 確認登出或換了人：查過的股票、比較清單不留給下一位（暫時查不到身分時不清）；同時通知同一瀏覽器的其他分頁 */
    try{if(_me.login_enabled&&!_me.user)localStorage.setItem('tsOut','1');else localStorage.removeItem('tsOut');}catch(e){}   /* 首測 #29：下次載入時先等身分再決定要不要打會員 API */
    if(_meKey!==null&&k!==_meKey){clearPrivateState();_meKey=k;location.reload();return _me;}_meKey=k;
    if(wasErr&&_me.user)meBack(first);}
  const b=document.getElementById('login-btn');
  /* 2026-12-04 設計觀察員 #1／#28：平板寬度按鈕只有 96px，名字被從中間切掉（「試用會」）；名字放獨立 span，平板只留「登出」 */
  if(b){b.hidden=!_me.login_enabled;b.textContent=_me.user?'登出':_me._err?'確認登入中':'Google 登入';
    if(_me.user){const nm=document.createElement('span');nm.className='lb-nm';nm.textContent='　'+String(_me.user.name||'').slice(0,8);b.appendChild(nm);}}
  loginWall();applyRoleUI();renderAcct();try{sb9User();if(_me._err&&!_me.user)setEl('sb9-plan','確認登入中');}catch(e){}
  try{MyNotif.start();}catch(e){}   // 會員站內到價通知輪詢
  try{termsNews();}catch(e){}
  const q=new URLSearchParams(location.search).get('login');
  if(q){history.replaceState(null,'',location.pathname+location.hash);
    toast(({ok:'登入成功',failed:'登入失敗，請再試一次',busy:'嘗試次數過多，請稍後再試',retry:'登入沒有完成：網站暫時無法保存同意與登入紀錄，請稍後再登入一次',banned:'此帳號已被停用，如有疑問請聯絡站主',frozen:'這個帳號已凍結。確認安全後，到 Render 設定 OWNER_UNFREEZE 再登入',consent:'登入前請先確認並勾選同意服務條款與隱私說明'})[q]||'尚未啟用會員登入');
    if(q==='consent'&&_me.login_enabled&&!_me.user){try{loginConsent();}catch(e){}}}   /* 12/26：直接開登入網址或條款改版後的舊連結會被送回這裡 */
  return _me;
}
var _meRetry={t:null,n:0};   // var：loadMe 可能在本行執行前就被呼叫（避免 TDZ）
function meRetryUI(err){
  let b=document.getElementById('me-retry');
  if(!err){_meRetry.n=0;clearTimeout(_meRetry.t);_meRetry.t=null;if(b)b.remove();return;}
  if(!b){b=document.createElement('div');b.id='me-retry';b.setAttribute('role','status');
    b.style.cssText='position:fixed;left:50%;top:calc(env(safe-area-inset-top,0px) + 10px);transform:translateX(-50%);z-index:10050;max-width:calc(100vw - 24px);padding:8px 14px;border-radius:10px;background:var(--ink,#1f2937);color:#fff;font:500 13px/18px var(--sans,system-ui);box-shadow:0 4px 16px rgba(0,0,0,.18);display:flex;gap:10px;align-items:center';
    b.innerHTML='<span>連線不穩，正在重新確認登入狀態，恢復後會自動更新…</span><button type="button" style="all:unset;cursor:pointer;text-decoration:underline;padding:4px 2px">立即重試</button>';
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
  const stage=(k,name,desc)=>`<li class="lp-fn-row" data-k="${k}"><div class="lp-fn-l"><b>${name}</b><span>${desc}</span></div><div class="lp-fn-bar" aria-hidden="true"><i></i></div><div class="lp-fn-n num" id="lp-fn-${k}">${LD}</div></li>`;
  w.innerHTML=`<style>
  #login-wall{--paper:#f4f6f9;--surface:#fff;--ink:#0d1f33;--muted:#45576a;--faint:#53667c;--line:#d8e0e9;--line2:#e7ecf2;
    --brand:#123b66;--brand-2:#0b2b4d;--brand-soft:#e8eef5;--focus:#1762b0;--rule:#a77d2f;
    --up:#b42318;--down:#17643f;--notice:#fff6e3;--notice-ink:#5f430c;
    --serif:"Noto Serif TC","Songti TC","PMingLiU",serif;--sans:"Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;
    --num:"IBM Plex Sans","Noto Sans TC","PingFang TC",system-ui,sans-serif;
    background:var(--paper);color:var(--ink);font:400 16px/1.65 var(--sans);-webkit-font-smoothing:antialiased;color-scheme:light}
  #login-wall *{box-sizing:border-box}
  #login-wall .num{font-family:var(--num);font-variant-numeric:tabular-nums lining-nums}
  #login-wall a{color:inherit}
  #login-wall :focus-visible{outline:2px solid var(--focus);outline-offset:3px;border-radius:4px}
  #login-wall .lp-end :focus-visible{outline-color:#fff}
  #login-wall [tabindex="-1"]:focus,#login-wall [tabindex="-1"]:focus-visible{outline:none}
  #login-wall .lp-wrap{max-width:1184px;margin:0 auto;padding-inline:32px}
  #login-wall .ld{color:var(--faint);font:400 14px/1.4 var(--sans)}
  #login-wall .nb{display:inline-block}
  #login-wall .sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  #login-wall .lp-skip{position:absolute;left:16px;top:-60px;z-index:3;background:var(--brand);color:#fff;padding:10px 16px;border-radius:6px;font:600 15px/1 var(--sans);text-decoration:none}
  #login-wall .lp-skip:focus{top:12px}
  #login-wall section[id],#login-wall aside[id]{scroll-margin-top:84px}
  /* 頁首 */
  #login-wall .lp-top{position:sticky;top:0;z-index:2;background:rgba(255,255,255,.95);backdrop-filter:saturate(1.4) blur(8px);-webkit-backdrop-filter:saturate(1.4) blur(8px);border-bottom:1px solid var(--line);padding-top:env(safe-area-inset-top,0px)}
  #login-wall .lp-top-in{height:68px;display:flex;align-items:center;gap:36px}
  #login-wall .lp-brand{display:flex;align-items:center;gap:10px;text-decoration:none;color:var(--ink);white-space:nowrap}
  #login-wall .lp-brand b{font:700 21px/1 var(--serif);letter-spacing:.04em}
  #login-wall .lp-brand span{font:500 13px/1 var(--sans);color:var(--faint);padding-left:10px;border-left:1px solid var(--line)}
  #login-wall .lp-nav{display:flex;gap:26px;margin-right:auto}
  #login-wall .lp-nav a{font:500 15px/1 var(--sans);color:var(--muted);text-decoration:none;padding:12px 0;border-bottom:2px solid transparent;white-space:nowrap}
  #login-wall .lp-nav a:hover{color:var(--ink);border-bottom-color:var(--line)}
  #login-wall .lp-top .lp-in{display:inline-flex;align-items:center;gap:8px;font:600 15px/1 var(--sans);color:var(--brand);text-decoration:none;padding:0 16px;border:1px solid var(--brand);border-radius:8px;white-space:nowrap;min-height:44px;margin-left:auto}
  #login-wall .lp-top .lp-in:hover{background:var(--brand-soft)}
  #login-wall .lp-top .lp-in .lp-g{width:16px;height:16px}
  /* 首屏 */
  #login-wall .lp-hero{padding-block:64px 56px;background:var(--surface);border-bottom:1px solid var(--line);overflow:hidden}   /* 主控台光暈不撐出橫向捲動 */
  #login-wall .lp-hero-g{display:grid;grid-template-columns:minmax(0,6fr) minmax(0,5fr);column-gap:56px;row-gap:40px;align-items:start}
  #login-wall .lp-hero-copy{padding-top:40px}
  #login-wall .lp-kick{font:600 15px/1.4 var(--sans);color:var(--brand);margin:0 0 18px;display:flex;align-items:center;gap:12px}
  #login-wall .lp-kick::before{content:"";width:28px;height:2px;background:var(--rule)}
  #login-wall h1{font:700 46px/1.2 var(--serif);letter-spacing:.01em;margin:0 0 22px;text-wrap:balance;color:var(--ink)}
  #login-wall .lp-lede{font:400 18px/1.75 var(--sans);color:var(--muted);margin:0 0 32px;max-width:32em}
  #login-wall .lp-lede-s{display:none}
  #login-wall .lp-cta{display:flex;align-items:center;gap:12px 24px;flex-wrap:wrap}
  #login-wall .lp-gbtn{display:inline-flex;align-items:center;gap:12px;min-height:52px;padding:0 24px 0 18px;background:var(--brand);color:#fff;border-radius:8px;text-decoration:none;font:600 16px/1 var(--sans)}
  #login-wall .lp-gbtn:hover{background:var(--brand-2)}
  #login-wall .lp-gbtn .lp-g{background:#fff;border-radius:4px;padding:3px;width:26px;height:26px;flex:none}
  #login-wall .busy{opacity:.72;cursor:progress}
  #login-wall .lp-tl{font:500 16px/1.4 var(--sans);color:var(--brand);text-decoration:underline;text-underline-offset:5px;text-decoration-thickness:1px;padding:10px 0}
  #login-wall .lp-tl:hover{text-decoration-thickness:2px}
  #login-wall .lp-tl b{font-family:var(--num);font-weight:600}
  #login-wall .lp-note{margin:16px 0 0;font:400 14px/1.6 var(--sans);color:var(--faint)}
  /* 2026-12-24 防詐提醒（富途做法）：登入頁第一屏常駐，用既有的提醒底色，不用紅色警告 */
  #login-wall .lp-safe{margin:14px 0 0;padding:10px 14px;border-left:3px solid var(--rule);background:var(--notice);color:var(--notice-ink);font:400 14px/1.6 var(--sans);max-width:62ch}
  #login-wall .lp-safe b{display:block;font-weight:600;margin-bottom:2px}
  /* 研究簡報（首屏右側，本頁唯一的重點視覺） */
  #login-wall .lp-brief-wrap{position:relative}
  #login-wall .lp-brief-wrap::before{content:"";position:absolute;inset:-40px -30px -30px;z-index:0;pointer-events:none;background:radial-gradient(60% 55% at 60% 20%,rgba(18,59,102,.13),transparent 70%)}
  #login-wall .lp-brief{position:relative;z-index:1;background:var(--surface);border:1px solid var(--line);border-radius:12px;overflow:hidden;
    box-shadow:0 1px 0 rgba(255,255,255,.6) inset,0 32px 64px -28px rgba(12,32,60,.32),0 12px 24px -14px rgba(12,32,60,.16)}
  #login-wall .lp-bar{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 20px;background:var(--brand-2);color:#dce6f1;font:500 13px/1.4 var(--sans)}
  #login-wall .lp-bar b{font:600 13px/1.4 var(--sans);color:#fff;letter-spacing:.02em}
  #login-wall .lp-pulse{display:inline-flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums}
  #login-wall .lp-pulse i{width:8px;height:8px;border-radius:50%;background:#e9c46a;box-shadow:0 0 0 0 rgba(233,196,106,.6)}
  @media (prefers-reduced-motion:no-preference){#login-wall .lp-pulse i{animation:lpPulse 2s ease-out infinite}}
  @keyframes lpPulse{0%{box-shadow:0 0 0 0 rgba(233,196,106,.55)}70%{box-shadow:0 0 0 8px rgba(233,196,106,0)}100%{box-shadow:0 0 0 0 rgba(233,196,106,0)}}
  #login-wall .lp-brief-hd{display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:6px 16px;padding:20px 24px 14px;border-bottom:1px solid var(--line2)}
  #login-wall .lp-brief-hd h2{font:700 19px/1.3 var(--serif);margin:0}
  #login-wall .lp-brief-hd p{margin:4px 0 0;font:400 14px/1.4 var(--sans);color:var(--faint)}
  #login-wall .lp-batch{display:inline-block;margin-left:10px;padding:3px 8px;border-radius:4px;background:var(--brand-soft);color:var(--brand);font:600 13px/1.2 var(--sans);vertical-align:3px}
  #login-wall .lp-batch.final{background:#f6edda;color:#6b4c12}
  #login-wall .lp-brief-sig{font:500 15px/1.2 var(--sans);color:var(--muted);white-space:nowrap}
  #login-wall .lp-brief-sig b{font:600 26px/1 var(--num);color:var(--ink);margin:0 4px}
  #login-wall .lp-brief-sig small{display:block;text-align:right;margin-top:6px;font:500 13px/1.3 var(--sans);color:var(--brand)}
  #login-wall .lp-brief-sig small:empty{display:none}
  #login-wall .lp-brief-sig small{white-space:normal;max-width:15em;margin-left:auto;text-wrap:balance}
  #login-wall .lp-dq{margin:-16px 0 28px;font:500 15px/1.6 var(--sans);color:var(--ink)}
  #login-wall .lp-dq[hidden]{display:none}
  #login-wall .lp-fn-cap{display:flex;justify-content:space-between;gap:12px;margin:0;padding:12px 24px 0;font:400 13px/1.4 var(--sans);color:var(--faint)}
  #login-wall .lp-fn{list-style:none;margin:0;padding:2px 24px 4px}
  #login-wall .lp-fn-row{display:grid;grid-template-columns:minmax(0,1fr) 88px 64px;gap:14px;align-items:center;padding:11px 0;border-bottom:1px solid var(--line2)}
  #login-wall .lp-fn-row:last-child{border-bottom:none}
  #login-wall .lp-fn-l b{display:block;font:600 15px/1.35 var(--sans)}
  #login-wall .lp-fn-l span{display:block;font:400 13px/1.45 var(--sans);color:var(--faint)}
  #login-wall .lp-fn-bar{height:6px;background:var(--line2);border-radius:3px;overflow:hidden}
  #login-wall .lp-fn-bar i{display:block;height:100%;width:0;background:var(--brand);border-radius:3px;transform-origin:left center}
  @media (prefers-reduced-motion:no-preference){#login-wall .lp-fn-bar i{transform:scaleX(0);transition:transform .7s cubic-bezier(.2,.8,.2,1)}
    #login-wall .lp-fn.go .lp-fn-bar i{transform:scaleX(1)}
    #login-wall .lp-fn.go li:nth-child(2) .lp-fn-bar i{transition-delay:.06s}#login-wall .lp-fn.go li:nth-child(3) .lp-fn-bar i{transition-delay:.12s}
    #login-wall .lp-fn.go li:nth-child(4) .lp-fn-bar i{transition-delay:.18s}#login-wall .lp-fn.go li:nth-child(5) .lp-fn-bar i{transition-delay:.24s}}
  #login-wall .lp-fn-row[data-k=sent] .lp-fn-bar i{background:var(--rule)}
  #login-wall .lp-fn-n{text-align:right;font-size:20px;font-weight:500;line-height:1;white-space:nowrap}
  #login-wall .lp-fn-n.txt{font:600 14px/1.2 var(--sans);color:var(--muted)}
  #login-wall .lp-fn-row[data-k=sent] .lp-fn-l b,#login-wall .lp-fn-row[data-k=sent] .lp-fn-n{font-weight:700}
  #login-wall .lp-fn-note{margin:0 24px 20px;padding:12px 16px;background:var(--brand-soft);border-radius:6px;font:400 14px/1.65 var(--sans);color:var(--ink)}
  #login-wall .lp-ix{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 20px;align-items:end;padding:16px 24px 18px;border-top:1px solid var(--line2);background:#fafbfd;border-radius:0 0 10px 10px}
  #login-wall .lp-ix-k{font:400 14px/1.4 var(--sans);color:var(--faint);grid-column:1/-1;display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap}
  #login-wall .lp-ix-px{font:500 30px/1.05 var(--num);font-variant-numeric:tabular-nums;letter-spacing:-.01em}
  #login-wall .lp-ix-ch{font:500 15px/1.4 var(--num);font-variant-numeric:tabular-nums;margin-top:6px}
  #login-wall .lp-ix svg{display:block;width:100%;height:60px}
  #login-wall .lp-ix-ax{display:flex;justify-content:space-between;gap:8px;font:400 13px/1.4 var(--num);color:var(--faint);margin-top:4px}
  #login-wall .up{color:var(--up)}#login-wall .down{color:var(--down)}#login-wall .flat{color:var(--muted)}
  /* 章節 */
  #login-wall .lp-sec{padding-block:64px}
  #login-wall .lp-sec+.lp-sec{border-top:1px solid var(--line)}
  #login-wall .lp-sec.lp-white{background:var(--surface)}
  #login-wall .lp-sh{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,7fr);gap:56px;align-items:start}
  #login-wall h2.lp-h2{font:700 30px/1.3 var(--serif);margin:0 0 14px;text-wrap:balance}
  #login-wall .lp-sub{font:400 16px/1.75 var(--sans);color:var(--muted);margin:0;max-width:30em}
  /* 研究流程（真的有先後順序：時間軸；圓點與連線用同一條軸線定位） */
  #login-wall .lp-tline{--rail:104px;list-style:none;margin:0;padding:0}
  #login-wall .lp-tline li{display:grid;grid-template-columns:calc(var(--rail) - 20px) minmax(0,1fr);gap:40px;padding:0 0 28px;position:relative}
  #login-wall .lp-tline li:last-child{padding-bottom:0}
  #login-wall .lp-tline li::before{content:"";position:absolute;left:var(--rail);top:14px;bottom:-14px;width:1px;background:var(--line);transform:translateX(-.5px)}
  #login-wall .lp-tline li:last-child::before{display:none}
  #login-wall .lp-tline li::after{content:"";position:absolute;left:var(--rail);top:9px;width:11px;height:11px;margin-left:-5.5px;border-radius:50%;background:var(--paper);border:2px solid var(--brand);box-sizing:border-box}
  #login-wall .lp-tline li.key::after{background:var(--rule);border-color:var(--rule)}
  #login-wall .lp-tline .lp-t{font:500 18px/1.4 var(--num);font-variant-numeric:tabular-nums;color:var(--brand);text-align:right}
  #login-wall .lp-tline .lp-t.sm{font:500 15px/1.6 var(--sans)}
  #login-wall .lp-tline h3{font:600 17px/1.45 var(--sans);margin:0 0 6px}
  #login-wall .lp-tline p{font:400 15px/1.7 var(--sans);color:var(--muted);margin:0;max-width:36em}
  /* 圖表試用（本頁唯一可操作的主視覺，資料是加權指數官方日線） */
  #login-wall .lp-see-g{display:grid;grid-template-columns:minmax(0,8fr) minmax(0,4fr);border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--surface)}
  #login-wall .lp-see-hd{grid-column:1/-1;display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;padding:12px 20px;border-bottom:1px solid var(--line2);background:#fafbfd}
  #login-wall .lp-see-hd b{font:600 17px/1.4 var(--sans);margin-right:auto}
  #login-wall .lp-see-t{display:inline-flex;gap:8px}
  #login-wall .lp-see-t button{min-height:40px;padding:0 12px;border:1px solid var(--line);border-radius:8px;background:var(--surface);font:500 14px/1 var(--sans);color:var(--faint);cursor:pointer;display:inline-flex;align-items:center;gap:8px}
  #login-wall .lp-see-t button::before{content:"";width:14px;height:3px;border-radius:2px;background:var(--line)}
  #login-wall .lp-see-t button[aria-pressed=true]{color:var(--ink);border-color:#9fb1c4}
  #login-wall .lp-see-t button[data-ma="5"][aria-pressed=true]::before{background:#a77d2f}
  #login-wall .lp-see-t button[data-ma="20"][aria-pressed=true]::before{background:#1762b0}
  #login-wall #lp-see-c{min-height:320px;margin:12px 0 12px 16px;cursor:crosshair;touch-action:pan-y;-webkit-user-select:none;user-select:none}
  #login-wall #lp-see-c svg{display:block}
  #login-wall #lp-see-c text{font:400 12.5px var(--num);fill:var(--faint);font-variant-numeric:tabular-nums}
  #login-wall #lp-see-c .lp-see-x text{fill:#fff;font-weight:500}
  #login-wall .lp-see-s{border-left:1px solid var(--line2);padding:18px 20px;display:flex;flex-direction:column;gap:16px}
  #login-wall .lp-see-dt{font-weight:600;font-size:16px;margin-bottom:6px}
  #login-wall .lp-see-s dl{margin:0}
  #login-wall .lp-see-s dl div{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid var(--line2);font-size:15px;line-height:1.5}
  #login-wall .lp-see-s dt{color:var(--faint);font-family:var(--sans)}
  #login-wall .lp-see-s dd{margin:0;font-weight:500}
  #login-wall .lp-see-s p{margin:10px 0 0;font-size:14px;line-height:1.7;color:var(--muted)}
  #login-wall .lp-see-m{display:block}#login-wall .lp-see-m b{font-weight:500;color:var(--ink)}
  #login-wall #lp-see-r{min-height:224px}
  #login-wall .lp-see-e{margin:0;padding:120px 16px 0;text-align:center;color:var(--faint);font-size:15px}
  #login-wall .lp-see-f{grid-column:1/-1;display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:10px 24px;padding:12px 20px;border-top:1px solid var(--line2);font:400 14px/1.6 var(--sans);color:var(--faint)}
  #login-wall .lp-see-f .lp-ud{margin:0}
  /* 登入後可用 */
  #login-wall .lp-feat{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:36px 48px}
  #login-wall .lp-feat h3{font:600 17px/1.45 var(--sans);margin:0;padding-bottom:10px;border-bottom:2px solid var(--ink)}
  #login-wall .lp-feat ul{list-style:none;margin:0;padding:0}
  #login-wall .lp-feat li{padding:10px 0;border-bottom:1px solid var(--line2);font:400 15px/1.6 var(--sans);color:var(--muted)}
  #login-wall .lp-feat li b{font-weight:600;color:var(--ink);margin-right:8px}
  /* 關卡矩陣 */
  #login-wall .lp-chk{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));border-top:1px solid var(--ink);margin:0;padding:0;list-style:none}
  #login-wall .lp-chk li{padding:20px 20px 22px 0;border-bottom:1px solid var(--line);display:flex;flex-direction:column;gap:6px}
  #login-wall .lp-chk li+li{padding-left:20px;border-left:1px solid var(--line2)}
  #login-wall .lp-chk li:nth-child(4n+1){padding-left:0;border-left:none}
  #login-wall .lp-chk .k{font:500 12px/1 var(--num);color:#8a6420;letter-spacing:.04em}
  #login-wall .lp-chk b{font:600 17px/1.4 var(--sans)}
  #login-wall .lp-chk span{font:400 14px/1.65 var(--sans);color:var(--muted)}
  #login-wall .lp-chk em{font:400 12.5px/1.5 var(--sans);font-style:normal;color:var(--faint);margin-top:auto;padding-top:6px}
  #login-wall .lp-chk-b{display:none;width:100%;min-height:44px;margin-top:12px;border:1px solid var(--line);border-radius:8px;background:var(--surface);color:var(--brand);font:500 15px/1 var(--sans);cursor:pointer}
  /* 風控規格＋試算器 */
  #login-wall .lp-rk{display:grid;grid-template-columns:minmax(0,6fr) minmax(0,5fr);gap:40px;align-items:start}
  #login-wall .lp-spec{width:100%;border-collapse:collapse;background:var(--surface);border:1px solid var(--line);border-radius:10px;overflow:hidden}
  #login-wall .lp-spec th,#login-wall .lp-spec td{padding:14px 18px;border-bottom:1px solid var(--line2);text-align:left;vertical-align:top}
  #login-wall .lp-spec tr:last-child th,#login-wall .lp-spec tr:last-child td{border-bottom:none}
  #login-wall .lp-spec th{font:600 15px/1.45 var(--sans);width:34%}
  #login-wall .lp-spec td{font:400 14px/1.65 var(--sans);color:var(--muted)}
  #login-wall .lp-spec td .v{display:block;font:600 22px/1.2 var(--num);color:var(--ink);margin-bottom:4px;font-variant-numeric:tabular-nums}
  #login-wall .lp-cal{background:var(--brand-2);color:#fff;border-radius:12px;padding:24px;box-shadow:0 24px 48px -28px rgba(11,43,77,.6)}
  #login-wall .lp-cal h3{font:700 19px/1.35 var(--serif);margin:0 0 4px;color:#fff}
  #login-wall .lp-cal>p{margin:0 0 18px;font:400 14px/1.6 var(--sans);color:#c9d6e4}
  #login-wall .lp-cal label{display:grid;grid-template-columns:minmax(0,1fr) 150px;align-items:center;gap:12px;padding:8px 0;border-top:1px solid rgba(255,255,255,.12);font:500 14px/1.4 var(--sans);color:#dfe8f2}
  #login-wall .lp-cal input{width:100%;min-height:44px;border:1px solid rgba(255,255,255,.25);background:rgba(255,255,255,.06);color:#fff;border-radius:6px;padding:0 12px;font:500 17px/1 var(--num);font-variant-numeric:tabular-nums;text-align:right}
  #login-wall .lp-cal input:focus-visible{outline:2px solid #fff;outline-offset:2px}
  #login-wall .lp-cal-out{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1px;margin-top:16px;background:rgba(255,255,255,.14);border-radius:8px;overflow:hidden}
  #login-wall .lp-cal-out div{background:var(--brand-2);padding:12px 12px 14px}
  #login-wall .lp-cal-out span{display:block;font:400 12.5px/1.4 var(--sans);color:#b9c8d8}
  #login-wall .lp-cal-out b{display:block;margin-top:4px;font:600 22px/1.15 var(--num);font-variant-numeric:tabular-nums;color:#fff}
  #login-wall .lp-cal-out small{display:block;margin-top:4px;font:400 12.5px/1.4 var(--sans);color:#b9c8d8}
  #login-wall .lp-cal-out small:empty{display:none}
  #login-wall .lp-cal-out2{grid-template-columns:repeat(3,minmax(0,1fr));margin-top:1px;border-radius:0 0 8px 8px}
  #login-wall .lp-cal-out:has(+.lp-cal-out2){border-radius:8px 8px 0 0}
  #login-wall .lp-cal>p.lp-cal-warn{margin:12px 0;padding:10px 12px;border-radius:6px;background:#fff6e3;color:#5f430c;font:500 13.5px/1.6 var(--sans);border-left:4px solid #d08a12}
  #login-wall .lp-cal-warn[hidden]{display:none}
  #login-wall .lp-cal-err{margin:0;min-height:0;font:500 13px/1.5 var(--sans);color:#ffd9a8;text-align:right}
  #login-wall .lp-cal-err:empty{display:none}
  #login-wall .lp-cal-note{margin:12px 0 0;font:400 12.5px/1.6 var(--sans);color:#b9c8d8}
  /* 漲跌配色即時切換 */
  #login-wall .lp-ud{display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px}
  #login-wall .lp-ud [role=radiogroup]{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--surface)}
  #login-wall .lp-ud button{min-height:40px;padding:0 14px;border:0;background:none;font:500 14px/1 var(--sans);color:var(--muted);cursor:pointer}
  #login-wall .lp-ud button+button{border-left:1px solid var(--line)}
  #login-wall .lp-ud button[aria-checked=true]{background:var(--brand);color:#fff}
  #login-wall[data-ud=intl]{--up:#17643f;--down:#b42318}
  #login-wall[data-ud=acc]{--up:#b45309;--down:#1d4ed8}
  /* 我們不做的事 */
  #login-wall .lp-no{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:0;margin:0;padding:0;list-style:none;border:1px solid var(--line);border-radius:10px;background:var(--surface);overflow:hidden}
  #login-wall .lp-no li{padding:18px 18px 20px;border-left:1px solid var(--line2)}
  #login-wall .lp-no li:first-child{border-left:none}
  #login-wall .lp-no b{display:block;font:600 16px/1.4 var(--sans);margin-bottom:6px}
  #login-wall .lp-no b::before{content:"";display:inline-block;width:10px;height:2px;background:var(--up);vertical-align:middle;margin-right:8px}
  #login-wall .lp-no span{font:400 14px/1.65 var(--sans);color:var(--muted)}
  /* 常見問題 */
  #login-wall .lp-faq details{border-top:1px solid var(--line)}
  #login-wall .lp-faq details:last-child{border-bottom:1px solid var(--line)}
  #login-wall .lp-faq summary{cursor:pointer;list-style:none;padding:16px 36px 16px 0;font:600 16px/1.5 var(--sans);position:relative;min-height:44px}
  #login-wall .lp-faq summary::-webkit-details-marker{display:none}
  #login-wall .lp-faq summary::after{content:"＋";position:absolute;right:4px;top:15px;color:var(--brand);font-weight:500}
  #login-wall .lp-faq details[open] summary::after{content:"－"}
  #login-wall .lp-faq p{margin:0 0 16px;font:400 15px/1.75 var(--sans);color:var(--muted);max-width:44em}
  /* 資料與風險 */
  #login-wall .lp-risk{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:48px;max-width:960px}
  #login-wall .lp-risk h3{font:600 17px/1.45 var(--sans);margin:0 0 10px;padding-top:16px;border-top:2px solid var(--ink)}
  #login-wall .lp-risk p{font:400 15px/1.75 var(--sans);color:var(--muted);margin:0}
  #login-wall .lp-risk p+p{margin-top:10px}
  #login-wall .lp-risk .num{color:var(--ink);font-weight:500}
  #login-wall .lp-trust-lede{font:400 16px/1.75 var(--sans);color:var(--muted);margin:0 0 28px;max-width:62ch}
  #login-wall .lp-trust{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:32px;margin:0}
  #login-wall .lp-trust dt{font:600 17px/1.45 var(--sans);margin:0 0 10px;padding-top:16px;border-top:2px solid var(--ink)}
  #login-wall .lp-trust dd{font:400 15px/1.75 var(--sans);color:var(--muted);margin:0}
  #login-wall .lp-trust-more{margin:28px 0 0;font:400 14px/1.6 var(--sans);color:var(--faint)}
  #login-wall .lp-trust-more a{color:var(--brand);text-underline-offset:3px}
  #login-wall .lp-calc{display:block;margin-top:10px;padding:10px 14px;background:var(--paper);border-radius:6px;font:500 15px/1.5 var(--num);color:var(--ink)}
  /* 結尾 */
  #login-wall .lp-end{background:var(--brand-2);color:#fff;padding-block:64px}
  #login-wall .lp-end-g{display:flex;justify-content:space-between;align-items:center;gap:32px 48px;flex-wrap:wrap}
  #login-wall .lp-end h2{font:700 28px/1.35 var(--serif);margin:0 0 10px;color:#fff}
  #login-wall .lp-end p{margin:0;color:#d3deea;font:400 16px/1.7 var(--sans);max-width:34em}
  #login-wall .lp-end .lp-gbtn{background:#fff;color:var(--brand-2)}
  #login-wall .lp-end .lp-gbtn:hover{background:#e9f0f7}
  #login-wall .lp-end .lp-gbtn .lp-g{padding:3px}
  #login-wall .lp-end .lp-note{color:#b9c8d8;margin-top:10px}
  #login-wall .lp-foot{padding-block:32px calc(40px + env(safe-area-inset-bottom,0px));font:400 14px/1.75 var(--sans);color:var(--faint);background:var(--paper)}
  #login-wall .lp-foot nav{display:flex;flex-wrap:wrap;gap:8px 24px;margin:0 0 14px}
  #login-wall .lp-foot nav a{color:var(--muted);text-underline-offset:4px}
  #login-wall .lp-foot p{margin:0 0 6px;max-width:64em}
  #login-wall .lp-note a{color:var(--brand);margin-left:8px;text-underline-offset:3px}
  #login-wall .lp-mail{color:var(--brand);text-underline-offset:3px;word-break:break-all;user-select:all}
  #login-wall .lp-end .lp-note a{color:#fff}
  #login-wall .lp-priv{margin:0 0 18px;border:1px solid var(--line);border-radius:8px;background:var(--surface)}
  #login-wall .lp-priv summary{cursor:pointer;padding:12px 16px;font:600 15px/1.4 var(--sans);color:var(--ink);min-height:44px;display:flex;align-items:center}
  #login-wall .lp-priv dl{margin:0;padding:0 16px 12px}
  #login-wall .lp-priv dl div{padding:10px 0;border-top:1px solid var(--line2)}
  #login-wall .lp-priv dt{font:600 14px/1.5 var(--sans);color:var(--ink);margin:0 0 2px}
  #login-wall .lp-priv dd{margin:0;font:400 14px/1.7 var(--sans);color:var(--muted);max-width:60em}
  #login-wall .lp-foot b{color:var(--muted);font-weight:600}
  @media (max-width:1023px){
    #login-wall .lp-hero-g,#login-wall .lp-sh{grid-template-columns:minmax(0,1fr);gap:32px}
    #login-wall .lp-hero-copy{padding-top:0}
    #login-wall .lp-risk{grid-template-columns:repeat(2,minmax(0,1fr));gap:28px 32px}
    #login-wall .lp-trust{grid-template-columns:repeat(2,minmax(0,1fr));gap:28px 32px}
    #login-wall .lp-chk,#login-wall .lp-no{grid-template-columns:repeat(2,minmax(0,1fr))}
    #login-wall .lp-chk li:nth-child(odd){padding-left:0;border-left:none}
    #login-wall .lp-chk li:nth-child(even){padding-left:20px;border-left:1px solid var(--line2)}
    #login-wall .lp-no li:nth-child(3){border-left:none}
    #login-wall .lp-no li:nth-child(n+3){border-top:1px solid var(--line2)}
    #login-wall .lp-rk,#login-wall .lp-see-g{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-see-s{border-left:0;border-top:1px solid var(--line2)}
    #login-wall #lp-see-r{min-height:0}
    #login-wall #lp-see-c{margin-inline:16px 0}
    #login-wall .lp-nav{gap:20px}
    #login-wall .lp-sec{padding-block:56px}
  }
  /* 2026-12-03 版面觀察員：768–900px 導覽列加登入鈕超出畫面（Google 登入被切掉）——收起副標、縮小間距 */
  @media (min-width:768px) and (max-width:900px){
    #login-wall .lp-brand span{display:none}
    #login-wall .lp-nav{gap:14px}
  }
  @media (max-width:767px){
    #login-wall .lp-wrap{padding-inline:16px}
    #login-wall .lp-top-in{height:60px;gap:12px}
    #login-wall .lp-brand span,#login-wall .lp-nav{display:none}
    #login-wall .lp-top .lp-in{padding:0 12px;font-size:14px}
    #login-wall .lp-hero{padding-block:24px 32px}
    #login-wall .lp-kick{margin-bottom:12px;font-size:14px}
    #login-wall h1{font-size:32px;line-height:1.2;margin-bottom:14px}
    #login-wall .lp-lede{font-size:16px;line-height:1.6;margin-bottom:20px}
    #login-wall .lp-lede-l{display:none}#login-wall .lp-lede-s{display:inline}
    #login-wall :is(#lp-rspec,#lp-checks,#lp-see) .lp-sh{gap:12px;margin-bottom:20px!important}#login-wall :is(#lp-rspec,#lp-checks,#lp-see) .lp-h2{margin-bottom:0}
    #login-wall .lp-cta{gap:4px 24px;flex-direction:row;align-items:center}
    #login-wall .lp-cta>.lp-gbtn{flex:1 0 100%}   /* 手機：登入鈕整行，兩個文字連結並排 */
    #login-wall .lp-gbtn{justify-content:center}
    #login-wall .lp-tl{text-align:left;padding:4px 0}
    #login-wall .lp-note{margin-top:16px}
    #login-wall .lp-brief-hd,#login-wall .lp-fn,#login-wall .lp-ix,#login-wall .lp-fn-cap{padding-inline:16px}
    #login-wall .lp-fn-note{margin-inline:16px}
    #login-wall .lp-fn-row{grid-template-columns:minmax(0,1fr) 52px 52px;gap:10px}
    #login-wall .lp-fn-n{font-size:18px}
    #login-wall .lp-sec{padding-block:44px}
    #login-wall h2.lp-h2{font-size:24px}
    #login-wall .lp-tline{--rail:76px}
    #login-wall .lp-tline li{gap:34px}
    #login-wall .lp-tline .lp-t.sm{font-size:13px}
    #login-wall .lp-tline .lp-t{font-size:15px}
    #login-wall .lp-tline .lp-t.sm{font-size:14px}
    #login-wall .lp-feat,#login-wall .lp-risk{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-trust{grid-template-columns:minmax(0,1fr);gap:20px}#login-wall .lp-trust dt{padding-top:12px;margin-bottom:6px}#login-wall .lp-trust-lede{margin-bottom:20px;font-size:15px}
    #login-wall .lp-chk,#login-wall .lp-no{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-chk li:nth-child(n){display:grid;grid-template-columns:28px minmax(0,1fr);gap:2px 8px;padding:13px 0;border-left:none}
    #login-wall .lp-chk .k{padding-top:6px}#login-wall .lp-chk li>span:not(.k){grid-column:2}#login-wall .lp-chk em{display:none}
    #login-wall .lp-chk:not(.open) li>span:not(.k){display:none}#login-wall .lp-chk-b{display:block}
    #login-wall #lp-see-c{min-height:250px;margin-inline:8px 0}
    #login-wall .lp-see-hd,#login-wall .lp-see-s,#login-wall .lp-see-f{padding-inline:16px}
    #login-wall .lp-see-hd b{width:100%}
    #login-wall .lp-see-s{padding-block:14px}
    #login-wall .lp-see-s dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:20px}
    #login-wall .lp-see-s dl div:last-child{grid-column:1/-1}
    #login-wall .lp-ud [role=radiogroup]{width:100%}#login-wall .lp-ud button{flex:1;padding:0 8px}
    #login-wall .lp-ud{width:100%}
    #login-wall .lp-no li{border-left:none;border-top:1px solid var(--line2)}
    #login-wall .lp-no li:first-child{border-top:none}
    #login-wall .lp-rk{grid-template-columns:minmax(0,1fr);gap:24px}
    #login-wall .lp-spec th{width:40%}
    #login-wall .lp-cal label{grid-template-columns:minmax(0,1fr) 128px}
    #login-wall .lp-cal-out b{font-size:19px}
    #login-wall .lp-end{padding-block:44px}
    #login-wall .lp-end h2{font-size:23px}
    #login-wall .lp-end .lp-gbtn{width:100%;justify-content:center}
  }
  @media (max-width:420px){
    #login-wall .lp-tl b,#login-wall .lp-tl .lp-mini-x{display:none}
    #login-wall .lp-ix-k{flex-direction:column;gap:2px}
  }
  @media (max-width:360px){
    #login-wall .lp-ix{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-fn-bar{display:none}
    #login-wall .lp-fn-row{grid-template-columns:minmax(0,1fr) 52px}
  }
  /* 2026-12-20 多裝置檢查：觸控裝置（手機、平板）可點目標至少 44px 高（Apple HIG／Material 建議）；桌機滑鼠不受影響 */
  @media (pointer:coarse){
    #login-wall .lp-brand,#login-wall .lp-skip,#login-wall .lp-tl,#login-wall .lp-nav a,#login-wall .lp-foot nav a{display:inline-flex;align-items:center;min-height:44px}
    #login-wall .lp-tl{padding-block:0}
    #login-wall .lp-ud button,#login-wall .lp-see-t button{min-height:44px}
    #login-wall .lp-foot nav{gap:0 24px}
  }
  /* 試算器本身變窄時（手機，或平板橫放時試算器只佔半個畫面）：結果改成一列一項，標籤在左、數字在右，
     避免「4,000,000 元」「40,000 股」斷成兩行。依試算器寬度判斷（container query），不只看螢幕寬度 */
  #login-wall .lp-cal{container-type:inline-size}
  @container (max-width:470px){
    #login-wall .lp-cal-out,#login-wall .lp-cal-out2{grid-template-columns:minmax(0,1fr)}
    #login-wall .lp-cal-out div{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:baseline;column-gap:12px}
    #login-wall .lp-cal-out b{margin-top:0;text-align:right;white-space:nowrap}
    #login-wall .lp-cal-out small{grid-column:1/-1}
  }
  @media (max-width:420px){
    #login-wall .lp-fn-cap{flex-direction:column;gap:2px}
  }
  </style>
  <a class="lp-skip" href="#lp-main">跳到主要內容</a>
  <header class="lp-top"><div class="lp-wrap lp-top-in">
    <a class="lp-brand" href="#lp-main"><i class="ts-mark" aria-hidden="true"><svg viewBox="6 6 52 52"><path class="q" d="M9 28V9H22M55 36V55H42" stroke-width="6"/><path class="w" d="M6 52.5H9C38.12 52.5 25.88 11.5 55 11.5H58" stroke-width="11"/></svg></i><b>台股波段</b><span>盤前研究</span></a>
    <nav class="lp-nav" aria-label="頁內導覽"><a href="#lp-brief">掃描摘要</a><a href="#lp-see">圖表試用</a><a href="#lp-method">研究流程</a><a href="#lp-rspec">風控規格</a><a href="#lp-faq">常見問題</a></nav>
    <a class="lp-in lw-lk" href="/auth/google" onclick="return lwGo(this,event)">${G}<span>Google 登入</span></a>
  </div></header>
  <main id="lp-main" tabindex="-1">
    <section class="lp-hero" aria-labelledby="lp-h1"><div class="lp-wrap lp-hero-g">
      <div class="lp-hero-copy">
        <p class="lp-kick">例行定案時間：每個交易日 08:20（台北時間）</p>
        <h1 id="lp-h1">台股盤前波段研究</h1>
        <p class="lp-lede"><span class="lp-lede-l">每個交易日盤前整理台股研究結果。會員可查看個股研究、管理自選股與到價提醒，並瀏覽已結案績效彙總。當日正式訊號與持倉限站主查看。</span><span class="lp-lede-s">每個交易日盤前整理台股研究結果。會員可看個股研究、自選股與到價提醒；當日正式訊號限站主查看。</span></p>
        <p class="lp-dq num" id="lp-dq" hidden></p>
        <div class="lp-cta">${gBtn('')}<a class="lp-tl" href="#lp-brief" id="lp-mini">查看掃描摘要</a><a class="lp-tl" href="#lp-see">先試用圖表</a></div>
        <p class="lp-note">免費使用，只用 Google 帳號登入，本站不保存你的密碼。按下登入後會先請你確認<a href="/terms">服務條款</a>與<a href="/privacy">隱私說明</a>（含 cookie 的使用），勾選同意才會前往 Google。</p>
        <p class="lp-safe" role="note"><b>防詐提醒</b>Taiwan Signal 只用 Google 登入，不會用電話、簡訊、LINE 或電子郵件向你索取密碼、驗證碼或券商帳號，也不會邀你加入投資群組或要求轉帳匯款。收到這類訊息請直接忽略，可撥 165 反詐騙專線查證。</p>
      </div>
      <div>
        <div class="lp-brief-wrap"><aside class="lp-brief" id="lp-brief" tabindex="-1" aria-labelledby="lp-brief-h">
          <div class="lp-bar"><span class="lp-pulse"><i aria-hidden="true"></i><b id="lp-next">下一次掃描：載入中…</b></span><span>盤前研究主控台</span></div>
          <div class="lp-brief-hd"><div><h2 id="lp-brief-h"><span id="lp-brief-t">最近一次掃描</span><span class="lp-batch" id="lp-batch" hidden></span></h2><p id="lp-scan-date">${LD}</p></div><div class="lp-brief-sig"><span id="lp-sig-k">正式訊號</span><b class="num" id="lp-sig-n">—</b><span id="lp-sig-u">檔</span><small id="lp-sig-st"></small></div></div>
          <p class="lp-fn-cap"><span>篩選階段</span><span>檔數；長條以納入掃描的檔數為 100%</span></p>
          <ol class="lp-fn" id="lp-fn">
            ${stage('universe','納入掃描','流動性達門檻的上市櫃股票')}
            ${stage('examined','日線資料齊備','有最新交易日的日線')}
            ${stage('passed','通過日線預篩','進入技術、籌碼、基本面完整分析')}
            ${stage('found','初步候選','通過篩選條件，尚未排名')}
            ${stage('sent','正式訊號','再通過單筆與整體風險上限')}
          </ol>
          <p class="lp-fn-note" id="lp-fn-note">${LD}</p>
          <div class="lp-ix">
            <div class="lp-ix-k"><span id="lp-ix-k">加權指數</span><span>行情來源：臺灣證券交易所</span></div>
            <div><div class="lp-ix-px num" id="lp-ix-px">${LD}</div><div class="lp-ix-ch num" id="lp-ix-ch"></div></div>
            <div><div id="lp-ix-svg"></div><div class="lp-ix-ax" id="lp-ix-ax"></div></div>
          </div>
        </aside></div>
      </div>
    </div></section>

    <section class="lp-sec" id="lp-see" tabindex="-1" aria-labelledby="lp-h-see"><div class="lp-wrap">
      <div class="lp-sh" style="margin-bottom:28px"><div><h2 class="lp-h2" id="lp-h-see">圖表先給你試</h2></div>
        <p class="lp-sub" style="align-self:end">滑過或點一下 K 棒看當天價格。會員頁的個股 K 線也是這樣：預設只有 K 棒和均線，其他指標需要時再加。</p></div>
      <div class="lp-see-g">
        <div class="lp-see-hd"><b>加權指數日 K</b><span class="lp-see-t" role="group" aria-label="均線"><button type="button" data-ma="5" aria-pressed="true">5 日均線</button><button type="button" data-ma="20" aria-pressed="true">20 日均線</button></span></div>
        <div id="lp-see-c" tabindex="0" role="group" aria-label="加權指數日 K 圖，可用左右方向鍵逐日查看"><p class="lp-see-e">${LD}</p></div>
        <div class="lp-see-s"><div id="lp-see-r" aria-live="polite"></div></div>
        <div class="lp-see-f"><span id="lp-see-d"></span><span class="lp-ud"><span role="radiogroup" aria-label="漲跌配色"><button type="button" role="radio" aria-checked="true" data-ud="tw">紅漲綠跌</button><button type="button" role="radio" aria-checked="false" data-ud="intl">綠漲紅跌</button><button type="button" role="radio" aria-checked="false" data-ud="acc">橘漲藍跌</button></span></span></div>
      </div>
    </div></section>

    <section class="lp-sec lp-white" id="lp-feat" aria-labelledby="lp-h-feat"><div class="lp-wrap lp-sh">
      <div><h2 class="lp-h2" id="lp-h-feat">登入後可查看的研究與工具</h2><p class="lp-sub">以 Google 帳號登入即可使用，不需另外註冊。欄位依官方來源的公布狀況而定。</p></div>
      <div class="lp-feat">
        <div><h3>個股研究</h3><ul>
          <li><b>K 線</b>日、週、月、季切換，技術指標自己加，可畫線並存成圖表範本</li>
          <li><b>籌碼</b>三大法人買賣超、融資融券增減</li>
          <li><b>財務</b>月營收、財報與基本面雷達</li>
          <li><b>比較</b>最多 4 檔放在一起看</li></ul></div>
        <div><h3>市場</h3><ul>
          <li><b>市場總覽</b>大盤、類股漲跌與資金流向</li>
          <li><b>排行榜</b>上市、上櫃分開看</li>
          <li><b>ETF 專區</b>依類別整理與篩選</li>
          <li><b>財經日曆</b>重要經濟數據、法說會與除權息</li></ul></div>
        <div><h3>自選股與提醒</h3><ul>
          <li><b>自選股</b>跨裝置同步，只有你自己看得到</li>
          <li><b>到價提醒</b>價位到了在站內通知</li>
          <li><b>事件提醒</b>自選股有法說會或除權息，前一個交易日先告訴你</li></ul></div>
        <div><h3>報告與紀錄</h3><ul>
          <li><b>盤前與盤後報告</b>大盤、資金與類股整理，各一份</li>
          <li><b>重大訊息</b>上市櫃公司公告</li>
          <li><b>已結案績效彙總</b>全部來自已結案的紀錄；當日正式訊號與持倉限站主查看</li></ul></div>
      </div>
    </div></section>

    <section class="lp-sec" id="lp-method" tabindex="-1" aria-labelledby="lp-h-method"><div class="lp-wrap lp-sh">
      <div><h2 class="lp-h2" id="lp-h-method">每個交易日的研究流程</h2><p class="lp-sub">收盤資料更新後開始篩選，晚間與清晨再確認，於次一交易日開盤前定案正式訊號；盤中不臨時追加。</p></div>
      <ol class="lp-tline">
        <li><time class="lp-t" datetime="16:30">16:30</time><div><h3>收盤資料更新後，第一次掃描</h3><p>彙整證交所、櫃買中心的價量、三大法人與融資融券，對每一檔套用相同的波段規則。</p></div></li>
        <li><time class="lp-t" datetime="18:30">18:30</time><div><h3>晚間至清晨複掃 3 次</h3><p>18:30、22:00、06:00 各掃描一次，納入晚間公布的資料；結果先列為觀察名單，不提前發出正式訊號。</p></div></li>
        <li class="key"><time class="lp-t" datetime="08:20">08:20</time><div><h3>開盤前定案</h3><p>綜合多場掃描結果，排除處置股與暫停交易標的，並檢查風險上限後，定案當天的正式訊號（限站主查看）。08:20 是例行定案時間；未完成時，08:55 會依已存的候選資料嘗試備援定案。</p></div></li>
        <li><span class="lp-t sm">交易時段</span><div><h3>追蹤每一筆訊號</h3><p>依訊號原本的停損與目標價追蹤到出場；會員可瀏覽已結案的績效彙總，持倉與逐筆紀錄限站主查看。</p></div></li>
      </ol>
    </div></section>

    <section class="lp-sec lp-white" id="lp-checks" tabindex="-1" aria-labelledby="lp-h-checks"><div class="lp-wrap">
      <div class="lp-sh" style="margin-bottom:28px"><div><h2 class="lp-h2" id="lp-h-checks">盤前定案的 8 項檢查</h2></div>
        <p class="lp-sub" style="align-self:end">系統先檢查日線是否為最新交易日與交易資格，再綜合技術、籌碼、基本面與多場次結果評估，發訊前另外檢查風險上限。</p></div>
      <ol class="lp-chk" id="lp-chk">
        <li><span class="k num">01</span><b>流動性門檻</b><span>成交量太小、容易被少數人影響價格的股票，不進入掃描池。</span><em>資料：證交所、櫃買中心日成交</em></li>
        <li><span class="k num">02</span><b>最新日線</b><span>最後一根日 K 必須是應有的最新交易日；資料過期或盤中未收盤，一律略過。</span><em>資料：官方日行情</em></li>
        <li><span class="k num">03</span><b>多週期技術面</b><span>日線與週線的趨勢、均線排列與動能一起確認，不只看單一指標。</span><em>資料：日 K、週 K</em></li>
        <li><span class="k num">04</span><b>三大法人與融資融券</b><span>外資、投信、自營商買賣超，以及融資融券增減，確認籌碼方向。</span><em>資料：證交所 T86、櫃買中心</em></li>
        <li><span class="k num">05</span><b>月營收與財報</b><span>營收年增、獲利品質與營益率趨勢列入評分；部分基本面條件不符時直接排除，資料缺漏時該項不計分並標示。上市與上櫃都涵蓋。</span><em>資料：公開資訊、官方 OpenAPI</em></li>
        <li><span class="k num">06</span><b>重大訊息與除權息</b><span>重大訊息命中風險關鍵字會扣分；臨近除權息日的股票不發新單。</span><em>資料：證交所、櫃買中心公告</em></li>
        <li><span class="k num">07</span><b>多場次一致性</b><span>綜合前一晚到清晨的多場掃描，依一致性規則篩選，降低一次性的雜訊。</span><em>16:30、18:30、22:00、06:00、08:20</em></li>
        <li><span class="k num">08</span><b>風險上限</b><span>單筆與整體的停損風險都在上限內，才依停損距離算出股數並發出。</span><em>規格見下方</em></li>
      </ol>
      <button type="button" class="lp-chk-b" id="lp-chk-b" aria-expanded="false" aria-controls="lp-chk">看每一項怎麼檢查</button>
    </div></section>

    <section class="lp-sec" id="lp-rspec" tabindex="-1" aria-labelledby="lp-h-rspec"><div class="lp-wrap">
      <div class="lp-sh" style="margin-bottom:28px"><div><h2 class="lp-h2" id="lp-h-rspec">風控寫在規則裡，不靠感覺</h2></div>
        <p class="lp-sub" style="align-self:end">下表數字直接讀取系統目前的設定。部位試算器用同一套公式，你可以自己輸入看看股數怎麼算。</p></div>
      <div class="lp-rk">
        <table class="lp-spec" aria-label="風控規格"><tbody id="lp-spec">
          <tr><th scope="row">單筆風險預算</th><td><span class="v num" id="lp-sp-pt">—</span>每一筆訊號以帳戶資金的這個比例作為估算停損風險，股數由停損距離回推；跳空或滑價時實際虧損可能較大。</td></tr>
          <tr><th scope="row">發訊前未平倉風險上限</th><td><span class="v num" id="lp-sp-dn">—</span>既有未平倉部位與本次新增訊號的估算停損風險合計，超過時縮減股數或不發訊號。</td></tr>
          <tr><th scope="row">組合風險警示門檻</th><td><span class="v num" id="lp-sp-cap">—</span>假設各部位都在設定的停損價出場時，估算風險合計達到這個比例，會在組合風險面板提示；發訊時以上一列的上限為準。</td></tr>
          <tr><th scope="row">同時持有檔數</th><td><span class="v num" id="lp-sp-mp">—</span>分散風險，不把資金集中在少數幾檔。</td></tr>
          <tr><th scope="row">除權息前不發新單</th><td><span class="v num" id="lp-sp-ex">—</span>今天起往後這幾個交易日內除權息的股票，不發新的訊號。</td></tr>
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

    <section class="lp-sec lp-white" id="lp-risk" tabindex="-1" aria-labelledby="lp-h-risk"><div class="lp-wrap">
      <h2 class="lp-h2" id="lp-h-risk" style="margin-bottom:28px">資料與風險</h2>
      <div class="lp-risk">
        <div><h3>資料來源</h3><p>價量、三大法人與融資融券取自臺灣證券交易所、證券櫃檯買賣中心的公開資料；財報與營收以公開資訊為主，缺漏時以官方資料補上並標示來源。查不到的欄位留空，不估算。</p></div>
        <div><h3>投資風險</h3><p>本站提供台股研究資訊與規則篩選結果，僅供研究參考，不構成個人化投資建議或買賣指示，也不代客操作。證券投資可能損失本金，請依自身財務狀況獨立判斷。</p></div>
      </div>
    </div></section>

    <section class="lp-sec" id="lp-trust" tabindex="-1" aria-labelledby="lp-h-trust"><div class="lp-wrap">
      <h2 class="lp-h2" id="lp-h-trust">帳號、隱私與 cookie</h2>
      <p class="lp-trust-lede">登入前先講清楚：本站拿什麼資料、放哪些 cookie、誰看得到。按下登入時會再請你確認一次，勾選同意才會前往 Google。</p>
      <dl class="lp-trust">
        <div><dt>只用 Google 登入</dt><dd>沒有另外的帳號密碼，也沒有其他登入方式。本站只取得 Google 提供的帳號識別碼、名稱與電子郵件，拿不到、也不保存你的 Google 密碼。</dd></div>
        <div><dt>cookie 只有三種</dt><dd>登入用（30 天，登出即刪除）、裝置代號（約 13 個月，用來發現有人冒用你的帳號）、登入過程的暫時 cookie。沒有廣告或追蹤用的 cookie。</dd></div>
        <div><dt>自選股只有你看得到</dt><dd>每個人的自選股彼此不可見，站主在管理頁面也看不到你加了哪些股票。本站不出售個人資料，也不提供給廣告業者。</dd></div>
        <div><dt>內容不提供 AI 訓練</dt><dd>本站內容不得用於訓練 AI 模型，也不得轉載或轉售；自己報上名字的 AI 爬蟲在伺服器端直接擋下。登入後可在「設定」頁自行刪除帳號與站內資料。</dd></div>
      </dl>
      <p class="lp-trust-more">完整內容：<a href="/privacy">隱私說明</a>　<a href="/terms">服務條款</a></p>
    </div></section>

    <section class="lp-sec" id="lp-faq" tabindex="-1" aria-labelledby="lp-h-faq"><div class="lp-wrap">
      <h2 class="lp-h2" style="margin-bottom:20px">我們不做的事</h2>
      <ul class="lp-no" aria-label="我們不做的事">
        <li><b>不代客操作</b><span>不經手你的資金或帳戶，所有交易由你自己決定、自己下單。</span></li>
        <li><b>不保證獲利</b><span>研究與規則篩選都可能出錯，任何訊號都可能虧損。</span></li>
        <li><b>不報明牌</b><span>不經營私訊群組，不推銷付費「飆股」，也不收取個股推薦費。</span></li>
        <li><b>缺資料就留空</b><span>資料缺漏不估算、不補假數字；查不到會照實寫查不到。</span></li>
      </ul>
      <div class="lp-sh" style="margin-top:56px">
        <div><h2 class="lp-h2" id="lp-h-faq">常見問題</h2></div>
        <div class="lp-faq">
          <details><summary>需要付費嗎？</summary><p>目前免費使用，只要用 Google 帳號登入。</p></details>
          <details><summary>正式訊號是怎麼產生的？</summary><p>16:30、18:30、22:00、06:00 四場預覽掃描產生候選；08:20 定案掃描綜合多場結果，發訊前再檢查風險上限並算出股數（未完成時 08:55 嘗試備援定案）。沒有符合條件的股票，當天就沒有訊號。正式訊號目前只供站主查看。</p></details>
          <details><summary>資料從哪裡來？多久更新？</summary><p>以臺灣證券交易所、證券櫃檯買賣中心的公開資料為主，收盤資料於當天更新，三大法人與融資融券依官方公布時間更新。每個數字旁都標示資料日期。</p></details>
          <details><summary>沒有登入可以看到什麼？</summary><p>可以看最近一次掃描前三關剩幾檔、加權指數、研究流程與風控規格。個股研究、自選股與到價提醒需要登入；初步候選與正式訊號的檔數不公開。本頁的試算器只示範公式。</p></details>
          <details><summary>我的帳號資料怎麼處理？</summary><p>只用 Google 驗證身分，本站不保存你的密碼；登入前會先請你確認隱私說明與 cookie 的使用。重點整理在上面的<a href="#lp-trust">帳號、隱私與 cookie</a>，完整內容請看<a href="/privacy">隱私說明</a>。</p></details>
        </div>
      </div>
    </div></section>

    <section class="lp-end" aria-labelledby="lp-h-end"><div class="lp-wrap lp-end-g">
      <div><h2 id="lp-h-end">登入查看盤前篩選與個股研究</h2><p>登入後可以看上市櫃個股研究、已結案績效彙總，以及你的自選股與到價提醒。</p></div>
      <div>${gBtn('')}<p class="lp-note">按下登入後會先請你確認<a href="/terms">服務條款</a>與<a href="/privacy">隱私說明</a>，勾選同意才會前往 Google。</p></div>
    </div></section>
  </main>
  <footer class="lp-foot"><div class="lp-wrap">
    <nav aria-label="頁尾連結"><a href="#lp-brief">掃描摘要</a><a href="#lp-see">圖表試用</a><a href="#lp-method">研究流程</a><a href="#lp-checks">8 項檢查</a><a href="#lp-rspec">風控規格</a><a href="#lp-faq">常見問題</a><a href="#lp-risk">資料來源與投資風險</a><a href="/privacy">隱私說明</a><a href="/terms">服務條款</a></nav>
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
  try{if(meta&&meta.dataset.lwPrev==null){meta.dataset.lwPrev=meta.content;meta.content='#ffffff';}}catch(e){}   /* 公開首頁固定淺色：瀏覽器外框同步淺色 */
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
      const e=$('lp-ix-svg');if(e)e.innerHTML=`<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="加權指數近 ${k.length} 個交易日收盤走勢，區間最高 ${fmt(hi)}，最低 ${fmt(lo)}"><path d="${ln} L${W},${H} L0,${H} Z" fill="rgba(18,59,102,.07)"/><path d="${ln}" fill="none" stroke="#123b66" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
      const ax=$('lp-ix-ax');if(ax)ax.innerHTML=`<span>${md(k[0].d)}</span><span>近 ${k.length} 個交易日收盤</span><span>${md(k[k.length-1].d)}</span>`;
      const l=k[k.length-1],p=k[k.length-2];ixShow(l.c,p?l.c-p.c:null,p?(l.c/p.c-1)*100:null,l.d,'收盤',true);   // 證交所官方日線收盤
    }
    // 掃描漏斗：同一批掃描的五個階段；0 就是 0，缺值留「—」。盤後初掃與複掃不發正式訊號（08:20 才定案），不把 0 說成「正式訊號 0 檔」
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
    const scStale=!!s._scanStale;                // 掃描這次讀取失敗、沿用上一次讀到的漏斗
    const bkLbl=bk&&bk.name?(finPend?`${bk.name.replace('盤前定案','08:20 掃描')}（${fc===false?'定案尚未完成':fc==='fallback'?'未完成定案；備援結果暫時讀不到':'定案狀態未確認'}）`
      :bk.name+(bk.inferred?'（推定）':'')):'定案狀態未確認的掃描';   // 頁首、說明共用同一個場次標籤
    // 12/26 S19：公開摘要依權限不給檔數時，狀態仍要分清楚：未定案／尚未完成／讀不到／備援定案／已定案
    const hid=Array.isArray(sc.withheld)&&sc.withheld.includes('sent')&&num(sc.sent)==null;
    const hidSt=!finSlot?(pre?'未定案':'未確認'):fc===false?'尚未完成':fc===null?'讀不到':fc==='fallback'?'備援定案':'已定案';
    const fnSess=fin&&/^\d{4}-\d{2}-\d{2}/.test(String(sc.date||''))?String(sc.date).slice(0,10):null;    // 漏斗這批若是定案，它的場次日
    const flStale=!!s._finalStale,flErr=!!s._finalErr;   // 定案摘要這次讀取失敗：沿用上一次讀到的／完全沒有可沿用的
    // 定案結果比漏斗那批新（同日 08:55 備援＝08:20 綜合定案未完成）就以它為準。這次讀取失敗而沿用上一次確認的結果時，
    // 判斷照舊（不倒退成漏斗數字），但所有文字都標「上一次讀到」，不替本次下結論
    const flNew=!!(fl&&flN!=null&&(!fnSess||fl.session>fnSess||(fl.session===fnSess&&fl.mode==='fallback')));
    const sameDayFb=!!(flNew&&fnSess&&fl.session===fnSess);   // 漏斗這批是 08:20 掃描，但它的綜合定案沒有完成
    const fnLbl=(flNew||scStale)&&fnSess?(sameDayFb?`${md(fnSess)} 08:20 掃描`:`${md(fnSess)} 盤前定案`):'本次盤前定案';   // 沿用的舊漏斗不稱「本次」
    const flTxt=flNew?`${flStale?'上一次讀到的':'最近一次'}盤前定案（${md(fl.session)}${fl.mode==='fallback'?'，08:55 備援定案':''}）：正式訊號 ${fmt(flN,0)} 檔`+(flStale?'（定案摘要暫時讀不到，這是上一次讀到的結果）。':'。'):(flErr?'最近一次盤前定案的摘要暫時讀不到。':'');
    // 每次重畫先清回初始狀態（避免新舊批次混在一起）
    const bb=$('lp-batch'),fsn=$('lp-fn-sent'),sr=w.querySelector('.lp-fn-row[data-k="sent"] .lp-fn-l span'),mini=$('lp-mini');
    if(bb){bb.hidden=true;bb.textContent='';bb.classList.remove('final');}
    if(fsn)fsn.classList.remove('txt');{const fd0=$('lp-fn-found');if(fd0)fd0.classList.remove('txt');}
    if(sr)sr.textContent='再通過單筆與整體風險上限';
    keys.forEach(x=>{setT('lp-fn-'+x,'—');const bar=w.querySelector(`.lp-fn-row[data-k="${x}"] .lp-fn-bar i`);if(bar)bar.style.width='0%';});
    setT('lp-sig-k','正式訊號');setT('lp-sig-n','—');setT('lp-sig-u','檔');setT('lp-sig-st','');
    if(mini)mini.textContent='查看掃描摘要';
    // ★ 2026-12-20 外部審查 U02：主標題先給資料交易日；首屏一行實際取得的日線數；數字讀不到時直接在數字旁標「本批數量尚未確認」
    const fdE=w.querySelector('.lp-fn-row[data-k="found"] .lp-fn-l span'),dq=$('lp-dq');
    if(fdE)fdE.textContent='通過篩選條件，尚未排名';
    setT('lp-brief-t',head&&isoD(sc.data_date)?`資料交易日 ${md(sc.data_date)} 的掃描`:'最近一次掃描');
    if(dq){const ok=head&&num(sc.examined)!=null;dq.hidden=!ok;
      dq.textContent=ok?`最近一批掃描${isoD(sc.data_date)?`（資料交易日 ${md(sc.data_date)}）`:''}：已取得日線 ${fmt(sc.examined,0)}/${fmt(sc.universe,0)} 檔`+(scStale?'（上一次讀到）':''):'';}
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
      setT('lp-sig-st',fin?'':(pre?'正式訊號待盤前定案':finPend&&fc===false?'綜合定案尚未完成':finPend&&fc==='fallback'?'備援定案結果暫時讀不到':'定案狀態未確認'));
      if(hid){                                     // 12/26 S19：依權限不公開，不說成「讀不到」或「未確認」
        if(fdE)fdE.textContent='檔數限站主查看';if(sr)sr.textContent='檔數限站主查看';if(fsn)fsn.classList.add('txt');
        setT('lp-fn-found','不公開');setT('lp-fn-sent','不公開');const fdn=$('lp-fn-found');if(fdn)fdn.classList.add('txt');
        setT('lp-sig-k','定案狀態');setT('lp-sig-n',hidSt);setT('lp-sig-u','');setT('lp-sig-st',pre?'08:20 盤前定案後更新':'');}
      if(sameDayFb){if(sr)sr.textContent='這一批的綜合定案沒有完成';if(fsn)fsn.classList.add('txt');setT('lp-fn-sent','未完成');
        const _b=w.querySelector('.lp-fn-row[data-k="sent"] .lp-fn-bar i');if(_b)_b.style.width='0%';}   // 不把這批的 0 說成正式定案結果
      if(fin&&flNew){setT('lp-sig-n',fmt(flN,0));setT('lp-sig-st',`${md(fl.session)} ${fl.mode==='fallback'?'08:55 備援定案':'盤前定案'}`+(flStale?'（上一次讀到）':''));}   // 頁首以較新的定案為準
      if(!hid){const sn=$('lp-sig-n'),ss=$('lp-sig-st');if(sn&&ss&&sn.textContent==='—')ss.textContent='本批數量尚未確認'+(ss.textContent?'；'+ss.textContent:'');}
      setT('lp-fn-note',hid?`這是${bk&&bk.name?bk.name:'定案狀態未確認的掃描'}（${hidSt}）。初步候選與正式訊號的檔數限站主查看，這裡不公開。`:found==null||(fin&&sent==null)?'本批初步候選及正式訊號數暫未確認，先不顯示，避免和另一批掃描混用。'+flTxt
        :!fin?`這是${bkLbl}：初步候選 ${fmt(found,0)} 檔（尚未排名與檢查風險上限）。正式訊號在盤前定案時，綜合多場掃描產生。`+flTxt
        :(sameDayFb?(flStale?`依上一次讀到的定案摘要，${md(fnSess)} 08:20 掃描的綜合定案沒有完成、當時改以 08:55 備援定案。`
                             :`${md(fnSess)} 08:20 掃描的綜合定案沒有完成，正式訊號以 08:55 備援定案為準。`)
        :sent>0?`${fnLbl}有 ${fmt(sent,0)} 檔通過全部條件，成為正式訊號；個股、價位與部位試算請登入後查看。`
        :found>0?`${fnLbl}有 ${fmt(found,0)} 檔初步候選，最後沒有成為正式訊號。`
        :`${fnLbl}無符合全部條件的正式訊號。`)+flTxt);
      if(mini){
        if(flNew)mini.innerHTML=`<span class="lp-mini-x">${flStale?'上一次讀到的':'最近一次'}盤前定案（${md(fl.session)}${fl.mode==='fallback'?'，備援':''}）：正式訊號 <b>${fmt(flN,0)}</b> 檔，</span>查看掃描摘要`;
        else if(fin&&sent!=null)mini.innerHTML=`<span class="lp-mini-x">${scStale&&fnSess?`上一次讀到的盤前定案（${md(fnSess)}）`:'最近一次盤前定案'}：正式訊號 <b>${fmt(sent,0)}</b> 檔，</span>查看掃描摘要`;
        else if(!fin&&found!=null)mini.innerHTML=`<span class="lp-mini-x">${scStale?'上一次讀到的掃描':'最近一次掃描'}（${bkLbl}）：初步候選 <b>${fmt(found,0)}</b> 檔，</span>查看掃描摘要`;}
    }else if(num(sc.universe)===0){
      setT('lp-scan-date','本批掃描池為 0 檔');
      setT('lp-fn-note','這一批的掃描池為 0 檔（當天資料不足），沒有進行篩選。'+flTxt);
    }else{
      const none=!!sc.none;
      setT('lp-scan-date',none?'尚無掃描紀錄':'掃描摘要暫時讀不到');
      setT('lp-fn-note',(none?'第一次掃描完成後，這裡會顯示每個階段的檔數。':'掃描摘要暫時讀不到，稍後會自動再試。')+flTxt);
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
        // 後端單一區塊讀取失敗（HTTP 200）：已有畫面時沿用上一次讀到的該區塊，並在卡片上標示
        let stale=false;
        if(s.final&&s.final.error){s.final=_goodFinal;s._finalStale=_goodFinal!=null;s._finalErr=_goodFinal==null;}   // 定案摘要讀取失敗≠沒有定案：沿用上一次並標示
        else _goodFinal=s.final==null?null:s.final;                                   // 成功讀到（含 null＝確實沒有）就以這次為準
        if(_good){
          if(s.scan&&s.scan.error&&_good.scan&&!_good.scan.error&&!_good.scan.none){s.scan=_good.scan;stale=true;s._scanStale=true;}                      // 掃描區塊只管掃描，不動定案
          if(!s.risk||!Object.keys(s.risk).length)s.risk=_good.risk;
          if((!Array.isArray(s.index)||!s.index.length)&&_good.index){s.index=_good.index;s.index_stale=true;}   // 沿用上一份就標示
        }
        renderSum(s);_good=s;w.dataset.rv=String((+w.dataset.rv||0)+1);
        if(stale){const d=$('lp-scan-date');if(d)d.textContent+='（最新摘要暫時讀不到，這是上一次讀到的結果）';}
      })
      .catch(()=>{if(!w.isConnected)return;
        if(_good){   // 整筆更新失敗：用上一份重畫，但所有文字改標「上一次讀到」（不稱本次／最近一次）
          const sOk=!!(_good.scan&&!_good.scan.error&&!_good.scan.none);
          // 上一份是「尚無紀錄」時不能沿用（之後可能已掃描過）：改成「讀不到掃描摘要」
          const g=Object.assign({},_good,{scan:sOk?_good.scan:{error:true},_scanStale:sOk,_finalStale:_good.final!=null,_finalErr:false,index_stale:true});
          renderSum(g);const d=$('lp-scan-date');
          if(d&&sOk)d.textContent+='（最新摘要暫時讀不到，這是上一次讀到的結果）';
          w.dataset.rv=String((+w.dataset.rv||0)+1);return;}
        setT('lp-scan-date','掃描摘要暫時讀不到');setT('lp-fn-note','最近一次掃描的資料暫時讀不到，稍後會自動再試。');seeDraw(null);})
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
  {const b=$('lp-chk-b'),l=$('lp-chk');if(b&&l)b.addEventListener('click',()=>{const o=l.classList.toggle('open');b.setAttribute('aria-expanded',String(o));b.textContent=o?'收起說明':'看每一項怎麼檢查';});}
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
async function loadMembersPage(){
  // 12/24：後台第二層密碼（ADMIN_AUTH_REQUIRED=1）開啟後 /api/admin/* 要先登入後台；原本 401 也顯示「需要站主身分登入」，
  // 站主會誤以為自己沒被認成站主。改成先走後台登入檢查（未登入就跳密碼視窗，登入後自動重新載入），並分開顯示 401／403／其他錯誤。
  const kpi=document.getElementById('mem-kpi');
  if(!(await adGuard(loadMembersPage)))return;
  let d,r;
  try{r=await fetch('/api/admin/members',{cache:'no-store'});}
  catch(e){kpi.innerHTML='<div class="empty">會員統計暫時讀不到（網路連線失敗），請稍後重新整理</div>';return;}
  if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}
  if(r.status===403){kpi.innerHTML='<div class="empty">這個 Google 帳號不是站主帳號（請確認 Render 的 OWNER_EMAILS）</div>';return;}
  try{if(!r.ok)throw 0;d=await r.json();}
  catch(e){kpi.innerHTML='<div class="empty">會員統計暫時讀不到（伺服器錯誤 '+r.status+'），請稍後重新整理</div>';return;}
  const k=(v,l,w)=>`<div class="mem-k${w?' warn':''}"><b>${v}</b><span>${l}</span></div>`;
  document.getElementById('mem-kpi').innerHTML=k(d.total,'會員總數')+k(d.new_today,'今日新增')+k(d.new_7d,'近 7 天新增')+k(d.new_30d,'近 30 天新增')+k(d.active_today,'今日登入人數')+k(d.active_7d,'7 天內活躍')+k(d.active_30d,'30 天內活躍')+k(d.fails_24h,'24 小時登入失敗',d.fails_24h>0)+k(d.disabled,'已停權');
  // 登入次數（堆疊）＋新增會員（折線）近 60 天
  const S=d.series,mx=Math.max(1,...S.map(x=>x.ok+x.fail)),nmx=Math.max(1,...S.map(x=>x.new||0)),W=720,H=140,bw=W/S.length;
  const nl=S.map((x,i)=>`${i?'L':'M'}${(i*bw+bw/2).toFixed(1)} ${(H-(x.new||0)/nmx*H).toFixed(1)}`).join(' ');
  document.getElementById('mem-chart').innerHTML=`<svg viewBox="0 0 ${W} ${H+22}" width="100%" role="img" aria-label="近60天登入與新增">${S.map((x,i)=>{const h=x.ok/mx*H,f=x.fail/mx*H;return `<rect x="${(i*bw+1).toFixed(1)}" y="${(H-h).toFixed(1)}" width="${(bw-2).toFixed(1)}" height="${h.toFixed(1)}" fill="var(--navy)" opacity=".85"><title>${x.d}：成功 ${x.ok}、失敗 ${x.fail}、新增 ${x.new||0}</title></rect>`+(f?`<rect x="${(i*bw+1).toFixed(1)}" y="${(H-h-f).toFixed(1)}" width="${(bw-2).toFixed(1)}" height="${f.toFixed(1)}" fill="var(--up)"/>`:'');}).join('')}<path d="${nl}" fill="none" stroke="var(--accent)" stroke-width="1.8"/><text x="0" y="${H+16}" font-size="11" fill="var(--t3)">${S[0].d}</text><text x="${W}" y="${H+16}" font-size="11" fill="var(--t3)" text-anchor="end">${S[S.length-1].d}</text></svg><div class="mut">深色＝成功登入、紅色＝失敗（最高一天 ${mx} 次）；<span style="color:var(--accent)">藍線＝當日新增會員</span>（最高 ${nmx} 人）。</div>`;
  // 熱門自選股
  /* 2026-12-03 自選股隱私：不列出各股被多少會員加入（人數少時等於揭露個別會員的自選股） */
  // 登入時段分佈（24 格柱狀）
  const Hh=d.login_hours||[],hmx=Math.max(1,...Hh);
  document.getElementById('mem-hours').innerHTML=`<div class="mem-hours">${Hh.map((n,h)=>`<div class="mh-col" title="${h}:00　${n} 次"><div class="mh-bar" style="height:${(n/hmx*100).toFixed(0)}%"></div><span>${h%6===0?h:''}</span></div>`).join('')}</div><div class="mut">顯示近 60 天各時段（台北 0–23 時）成功登入次數，看會員大多什麼時候上線。</div>`;
  // 登入失敗原因
  const FR=d.fail_reasons||[];
  document.getElementById('mem-fails').innerHTML=FR.length?FR.map(x=>`<div class="kv"><span>${esc2(x.reason)}</span><span style="color:var(--alert);font-weight:600">${x.n}</span></div>`).join(''):'<div class="empty" style="padding:10px">近 60 天沒有登入失敗</div>';
  // 裝置分佈（2026-12-03 自選股隱私：不列自選股人數／檔數／分組統計，會員少時可由前後差異推回個人清單）
  const dv=d.devices||{mobile:0,desktop:0},dt=dv.mobile+dv.desktop||1;
  document.getElementById('mem-usage').innerHTML=`<div class="kv"><span>登入裝置（近 60 天）</span><span>手機 ${dv.mobile}（${Math.round(dv.mobile/dt*100)}%）・桌機 ${dv.desktop}（${Math.round(dv.desktop/dt*100)}%）</span></div>`;
  const mStatus=m=>m.disabled?'<span class="pill warn">已停權</span>':m.suspended?`<span class="pill warn">暫停至 ${esc2(m.suspended_until||'')}</span>`:'正常';
  const mActs=m=>{if(m.owner)return '';const blocked=m.disabled||m.suspended;
    return `<div class="mem-acts">`
      +`<button class="btn" data-s="${escA(m.sub)}" data-d="${blocked?0:1}" onclick="memberToggle(this)">${blocked?'恢復':'永久停權'}</button>`
      +(blocked?'':`<button class="btn" onclick="memberSuspend('${jsA(escA(m.sub))}')">暫停</button>`)
      +`<button class="btn" onclick="memberLogout('${jsA(escA(m.sub))}')">強制登出</button>`
      +`<button class="btn danger" data-s="${escA(m.sub)}" data-l="${escA(m.name||m.email||m.sub)}" onclick="memberDelete(this.dataset.s,this.dataset.l)">刪除</button>`
      +`</div>`;};
  document.getElementById('mem-table').innerHTML=`<table class="tbl mem-tbl"><thead><tr><th>名稱</th><th>Email</th><th>加入日</th><th>最後登入</th><th class="r">登入次數</th><th>狀態</th><th>管控</th></tr></thead><tbody>${d.members.map(m=>`<tr><td>${esc2(m.name||'—')}${m.owner?' <span class="pill">站主</span>':''}</td><td>${esc2(m.email)}</td><td>${esc2(m.created)}</td><td>${esc2(m.last_login)}</td><td class="num r">${m.logins}</td><td>${mStatus(m)}</td><td>${mActs(m)}</td></tr>`).join('')||'<tr><td colspan="9" class="mut" style="padding:14px">尚無會員</td></tr>'}</tbody></table>`;
  document.getElementById('mem-events').innerHTML=`<table class="tbl mem-tbl"><thead><tr><th>時間</th><th>結果</th><th>Email</th><th>原因</th><th>來源（雜湊）</th><th>瀏覽器</th></tr></thead><tbody>${d.events.map(e=>`<tr><td>${esc2(new Date(e.at).toLocaleString('zh-TW',{hour12:false}))}</td><td>${e.ok?'成功':'<span class="pill warn">失敗</span>'}</td><td>${esc2(e.email||'—')}</td><td>${esc2(e.reason)}</td><td>${esc2(e.ip)}</td><td>${esc2(e.ua)}</td></tr>`).join('')||'<tr><td colspan="6" class="mut" style="padding:14px">近 30 天沒有登入紀錄</td></tr>'}</tbody></table>`;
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
  if(owner&&_me.login_enabled)fetch('/api/admin/feedback?status=open',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(d&&d.counts)setEl('fb-open-badge',d.counts.open?String(d.counts.open):'');}).catch(()=>{});
}
async function memberBtn(){
  if(!_me.user&&_me._err){loadMe(true);return;}
  if(!_me.user){loginConsent();return;}
  const m=await outPost('/auth/logout');
  if(m){clearPrivateState();alert(m.error);}clearPrivateState();location.reload();   /* 整頁重新載入：上一位的資料與進行中的請求全部作廢 */
}
async function loadMyStarList(){
  if(!_me.user){_wl=[];setEl('wl-count-badge',0);renderLatestSignals(_signals||[]);renderSignals();return;}
  try{
    const r=await fetch('/api/my/watchlist',{cache:'no-store'});
    if(r.ok){const d=await r.json();_mw.star=d.grp;
      _wl=(d.items||[]).map(i=>({ticker:i.code+(i.market==='OTC'?'.TWO':'.TW'),code:i.code,name:i.name}));
      setEl('wl-count-badge',_wl.length);}
  }catch(e){}
  renderLatestSignals(_signals||[]);renderSignals();
}
async function toggleMyStar(ticker){
  if(!_me.user){toast('請先用 Google 登入，才能使用自選股');return;}
  const code=String(ticker).split('.')[0],grp=_mw.star||'自選股';
  const on=isInWatchlist(ticker);
  try{
    const r=await fetch('/api/my/watchlist',{method:on?'DELETE':'POST',headers:TS_H,body:JSON.stringify({code,grp})});
    if(!r.ok){const d=await r.json().catch(()=>({}));toast(d.error||'操作失敗');return;}
  }catch(e){toast('操作失敗');return;}
  try{_v4o.wlDirty=true;}catch(e){}
  await loadMyStarList();
  if(document.getElementById('page-watchlist').classList.contains('on'))renderMyWatch();
}
const escA=x=>String(x==null?'':x).replace(/[<>&"']/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'}[c]));
var _mw={grp:null,star:null,data:null,sort:{k:'code',d:1},view:'quote',t:null,edit:false,newg:false,delArm:false,q:'',res:null,open:false};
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
    if(r.ok){this._server=(await r.json()).prefs||{};this._loaded=true;this._ok=true;this.loadErr=false;this.apply();try{f7SvDraw();}catch(e){}}
    else{this._loaded=true;this.loadErr=true;try{if(window._curPage==='settings')stRender();}catch(e){}}   /* 12/05 會員審查：讀取失敗不能在設定頁顯示「已同步」 */
  }catch(e){this._loaded=true;this.loadErr=true;try{if(window._curPage==='settings')stRender();}catch(e2){}}},
  apply(){const p=this._server||{};
    if(['dark','light','system'].includes(p.theme)){try{applyThemeMode(p.theme,true);}catch(e){}}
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

// 會員站內通知（到價、自選股除權息與法說會）：登入後每分鐘查一次未讀，🔔 下拉顯示；打開即標為已讀。
const MyNotif={_t:null,
  async refresh(withAlerts){if(!(_me&&_me.user))return;
    try{const r=await fetch('/api/my/notifications?limit=50',{cache:'no-store'});if(!r.ok)return;const d=await r.json();
      /* 2026-12-03 外行人首測 #8：選單原本只列「已觸發」的通知，剛設定的提醒看不到 → 打開選單時一併列出已設定的提醒 */
      if(withAlerts){try{const a=await fetch('/api/my/alerts',{cache:'no-store'});if(a.ok)this._alerts=(await a.json()).alerts||[];}catch(e){}}
      this._render(d);}catch(e){}},
  _render(d){const b=document.getElementById('mnotif');if(b)b.hidden=false;
    const n=d.unread||0,c=document.getElementById('mnotif-cnt');if(c){c.textContent=n>99?'99+':String(n);c.hidden=!n;}
    const m=document.getElementById('mnotif-menu');if(m)m.innerHTML=(d.notes&&d.notes.length)
      ?d.notes.map(x=>`<div class="mnotif-item${x.read?'':' unread'}" onclick="MyNotif.click('${escA(x.code||'')}','${x.kind==='events'?'calendar':''}')"><div style="font-weight:600;font-size:13px">${escH(x.title||'')}</div><div class="mut" style="font-size:12px">${escH(x.body||'')}</div><div class="mut" style="font-size:11px">${escH(_fbTime(x.at))}</div></div>`).join('')
      :'<div class="mnotif-empty">還沒有通知</div>';
    const al=this._alerts;if(m&&Array.isArray(al))m.innerHTML+=`<div class="mnotif-set"><div class="mnotif-sh">已設定的提醒（${al.length}）</div>${al.length?al.slice(0,6).map(x=>`<div class="mnotif-item" onclick="MyNotif.click('${escA(x.code||'')}')"><div style="font-size:13px"><b>${escH(x.name||x.code||'')}</b> <span class="mut">${escH(x.code||'')}</span></div><div class="mut" style="font-size:12px">${[x.target!=null?'漲到 '+_fmtN(x.target,2):'',x.stop!=null?'跌到 '+_fmtN(x.stop,2):''].filter(Boolean).join('　')||'—'}</div></div>`).join('')+(al.length>6?`<div class="mnotif-sh" style="text-align:right">還有 ${al.length-6} 個</div>`:''):'<div class="mnotif-empty" style="padding:12px 14px">在自選股任一檔按「到價提醒」設定提醒價</div>'}<button class="mnotif-mg" onclick="MyNotif.manage()">管理到價提醒</button></div>`;},
  manage(){const m=document.getElementById('mnotif-menu');if(m)m.classList.remove('on');go('watchlist');setTimeout(()=>{try{wlxFeedTab('alert');wlxTab('feed');}catch(e){}},300);},/* 12/05 會員審查：手機預設顯示「清單」，要一併切到「動態」才看得到提醒 */
  async toggle(e){if(e)e.stopPropagation();const m=document.getElementById('mnotif-menu');if(!m)return;
    const open=!m.classList.contains('on');document.querySelectorAll('.acct-menu.on').forEach(x=>x.classList.remove('on'));
    if(open){m.classList.add('on');await this.refresh(true);this.markRead();}},
  async markRead(){try{await fetch('/api/my/notifications/read',{method:'POST',headers:TS_H,body:'{}'});
    const c=document.getElementById('mnotif-cnt');if(c)c.hidden=true;setTimeout(()=>this.refresh(),500);}catch(e){}},
  click(code,pg){const m=document.getElementById('mnotif-menu');if(m)m.classList.remove('on');if(code)goToInstrument(code);else if(pg)go(pg);},
  start(){if(!(_me&&_me.user))return;this.refresh();if(this._t)clearInterval(this._t);
    this._t=setInterval(()=>{if(!document.hidden)this.refresh();},60000);}};
document.addEventListener('click',e=>{if(!e.target.closest('#mnotif')){const m=document.getElementById('mnotif-menu');if(m)m.classList.remove('on');}});

// 到價提醒設定視窗（從自選股每列／個股頁的 🔔 開啟；只有被明確呼叫時才會打開）
/* 升降單位：股票六級距；00／02 開頭的 ETF、ETN 未滿 50 元 0.01、以上 0.05。上漲往上取、下跌往下取，換算後一定在目前股價的外側 */
function pxTick(v,code,up){const t=/^0[02]/.test(code)?(v<50?.01:.05):v<10?.01:v<50?.05:v<100?.1:v<500?.5:v<1000?1:5,n=v/t;return +((up?Math.ceil(n-1e-6):Math.floor(n+1e-6))*t).toFixed(2);}
async function mwAlertOpen(code,name,price){
  if(!(_me&&_me.user)){toast('請先用 Google 登入，才能設定到價提醒');return;}
  const el=document.getElementById('alert-modal');
  setEl('am-title',`到價提醒：${name||code}（${code}）`);
  setEl('am-cur',price!=null&&price!==''?`目前股價 ${_fmtN(price,2)}`:'');
  const tI=document.getElementById('am-target'),sI=document.getElementById('am-stop');
  const _p=(price!=null&&price!==''&&+price>0)?+price:null,_r=v=>v>=100?Math.round(v):Math.round(v*10)/10;
  tI.placeholder=_p?`例如 ${_r(_p*1.05)}`:'';sI.placeholder=_p?`例如 ${_r(_p*0.95)}`:'';   // 依目前股價 ±5% 示範，沒有股價就不放範例
  tI.value='';sI.value='';el.dataset.code=code;el.dataset.price=_p||'';el.hidden=false;
  /* 12/27 快捷：依目前股價換算，取到升降單位 */
  [['am-qt','am-target',[3,5,10]],['am-qs','am-stop',[-3,-5,-10]]].forEach(([q,i,L])=>setHtml(q,_p?L.map(k=>{const v=pxTick(_p*(1+k/100),code,k>0);return `<button type="button" onclick="document.getElementById('${i}').value='${v}'">${k>0?'+':'−'}${Math.abs(k)}%<small>${v}</small></button>`;}).join(''):''));
  document.getElementById('am-del').style.display='none';
  try{const r=await fetch('/api/my/alerts',{cache:'no-store'});   // 帶出已設定過的值（如果有）
    if(r.ok){const cur=((await r.json()).alerts||[]).find(a=>a.code===code);
      if(cur){tI.value=cur.target!=null?cur.target:'';sI.value=cur.stop!=null?cur.stop:'';document.getElementById('am-del').style.display='';}}
  }catch(e){}
  setTimeout(()=>{try{tI.focus();}catch(e){}},50);
}
function mwAlertClose(){const el=document.getElementById('alert-modal');if(el)el.hidden=true;}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){const el=document.getElementById('alert-modal');if(el&&!el.hidden)mwAlertClose();}});
async function mwAlertSave(){
  const el=document.getElementById('alert-modal'),code=el.dataset.code;
  const t=document.getElementById('am-target').value.trim(),s=document.getElementById('am-stop').value.trim();
  if(!t&&!s){toast('請至少填一個提醒價');return;}
  const tn=t?+t:null,sn=s?+s:null,px=+el.dataset.price||null;
  if((tn!=null&&!(tn>0))||(sn!=null&&!(sn>0))){toast('提醒價要大於 0');return;}
  if(tn!=null&&sn!=null&&tn<=sn){toast('上漲提醒價要高於下跌提醒價');return;}
  if(px&&tn!=null&&tn<=px){toast(`上漲提醒價要高於目前股價（${_fmtN(px,2)}）`);return;}
  if(px&&sn!=null&&sn>=px){toast(`下跌提醒價要低於目前股價（${_fmtN(px,2)}）`);return;}
  if(px&&((tn!=null&&tn>px*3)||(sn!=null&&sn<px/3))){toast(`提醒價離目前股價（${_fmtN(px,2)}）太遠，請確認是否輸入錯誤`);return;}
  try{const r=await fetch('/api/my/alerts',{method:'PUT',headers:TS_H,body:JSON.stringify({code,target:t||null,stop:s||null})});
    const j=await r.json().catch(()=>({}));if(!r.ok){toast(j.error||'設定失敗');return;}
    toast('已設定到價提醒');mwAlertClose();try{renderMyAlerts();}catch(e){}}catch(e){toast('設定失敗，請稍後再試');}
}
async function mwAlertDelete(){
  const el=document.getElementById('alert-modal'),code=el.dataset.code;
  /* 12/05 會員審查：伺服器沒刪成功就不說已移除 */
  try{const r=await fetch('/api/my/alerts',{method:'DELETE',headers:TS_H,body:JSON.stringify({code})});toast(r.ok?'已移除提醒':'移除失敗，請稍後再試');}catch(e){toast('移除失敗，請檢查網路後再試');}
  mwAlertClose();try{renderMyAlerts();}catch(e){}
}
// 我的到價提醒管理清單（顯示在自選股頁最上方；一眼看到所有提醒＋今日是否觸發，可編輯/刪除）
async function renderMyAlerts(){
  const el=document.getElementById('my-alerts-card');if(!el)return;
  if(!(_me&&_me.user)){el.innerHTML='';return;}
  try{
    const a=((await(await fetch('/api/my/alerts',{cache:'no-store'})).json()).alerts)||[];
    if(!a.length){el.innerHTML='';return;}                       // 沒設定就不佔版面
    const today=new Date(Date.now()+8*3600e3).toISOString().slice(0,10);
    const row=x=>{const f=x.fired||{};
      return `<div class="ma-row">
        <div class="ma-nm" onclick="goToInstrument('${jsA(escA(x.code))}')"><b>${escH(x.name||x.code)}</b> <span class="mut">${escH(x.code)}</span></div>
        <div class="ma-px">${x.target!=null?`漲到 ${_fmtN(x.target,2)}${f.target===today?' <span style="color:var(--up)">（今日已到）</span>':''}`:''}${x.target!=null&&x.stop!=null?'　':''}${x.stop!=null?`跌到 ${_fmtN(x.stop,2)}${f.stop===today?' <span style="color:var(--down)">（今日已破）</span>':''}`:''}</div>
        <div class="ma-act"><button class="btn" onclick="mwAlertOpen('${escA(x.code)}','${escA(x.name||'')}')">編輯</button><button class="btn" onclick="myAlertDel('${jsA(escA(x.code))}')">刪除</button></div>
      </div>`;};
    el.innerHTML=`<div class="panel card"><div class="panel-head"><div class="bar"></div><span class="panel-title">到價提醒（${a.length}）</span></div><div class="panel-body" style="padding:4px 0">${a.map(row).join('')}</div></div>`;
  }catch(e){el.innerHTML='';}
}
async function myAlertDel(code){
  try{const r=await fetch('/api/my/alerts',{method:'DELETE',headers:TS_H,body:JSON.stringify({code})});toast(r.ok?'已刪除提醒':'刪除失敗，請稍後再試');}catch(e){toast('刪除失敗，請檢查網路後再試');}
  renderMyAlerts();
}
const MW_VIEWS={quote:'報價',trend:'走勢',basic:'基本',chips:'籌碼'};
async function mwFetch(){
  const p=new URLSearchParams();if(_mw.grp)p.set('grp',_mw.grp);if(_mw.view!=='quote')p.set('view',_mw.view==='trend'?'cards':_mw.view);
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
    _mw.data=j;_mw.grp=_mw.data.grp;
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
  if(!_ok&&!_mw.data){el.innerHTML=failBox('自選股暫時讀不到','清單還在，只是這次沒有讀到。','renderMyWatch()');return;}   /* 有上一份就照舊畫（頁尾標更新時間），一分鐘後自動再讀 */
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
const mwBg=n=>n==null?'var(--s3)':n>0?'var(--up-soft)':n<0?'var(--down-soft)':'var(--s3)';
const mwArrow=n=>n==null?'':n>0?'▲':n<0?'▼':'';
/* 12/27：交易限制名單（暫停交易、變更交易、處置、注意）還沒讀到時要講明，不可讓沒有標示看起來像沒有限制 */
function mwNote(d){
  const s=d.flags_status||{},p=d.pending||[],t=[];
  if(s.state==='pending'||s.state==='unavailable')t.push('交易限制名單讀取中：暫停交易、變更交易、處置與注意的標示還沒有取得，沒有標示不代表沒有限制。');
  else if(s.state==='stale')t.push(`交易限制名單暫時更新不到，目前是 ${esc2(s.date||'—')} 的名單。`);
  else if(s.state==='partial')t.push('部分交易限制名單暫時讀不到，標示可能不完整。');
  if(p.length)t.push(`${esc2(p.join('、'))}讀取中，先顯示「—」或上一份，稍後自動更新。`);
  return t.length?`<div class="mut" role="status" id="mw-note" style="font-size:13px;line-height:20px;margin:10px 0">${t.join('<br>')}</div>`:'';}
function mwDraw(keep){
  const el=document.getElementById('watchlist-container');if(!el||!_mw.data)return;
  const d=_mw.data,old=document.getElementById('mw-in'),had=old&&document.activeElement===old,typed=old?old.value:_mw.q||'';
  const k=_mw.sort.k,dir=_mw.sort.d;
  const rows=[...d.items].sort((a,b)=>{
    const x=a[k],y=b[k];
    if(x==null&&y==null)return 0;if(x==null)return 1;if(y==null)return -1;
    return (typeof x==='string'?x.localeCompare(y):x-y)*dir;});
  const arrow=c=>k===c?(dir>0?' ▲':' ▼'):'';
  // P2-A B02：可排序欄帶 aria-sort 與 scope，輔助技術可讀目前排序方向
  const th=(c,l,al)=>`<th scope="col" class="${al||''}" onclick="mwSort('${c}')" style="cursor:pointer" aria-sort="${_mw.sort.k===c?(_mw.sort.d>0?'ascending':'descending'):'none'}">${l}${arrow(c)}</th>`;
  const badge=r=>r.signal?`<span class="sig-badge ${esc2(r.signal.direction)}">${r.signal.direction==='buy'?'做多':'做空'} ${esc2(r.signal.score)}</span>`:'';
  // ★ 2026-11-30：有官方明細時顯示具體類別＋期間（滑過看原因），沒有明細才退回舊的籠統標籤
  const flags=r=>(r.flag_details||[]).length?(r.flag_details.map(f=>`<span class="pill warn" title="${escA(f.reason||'')}">${esc2(f.label)}${f.period?' '+esc2(f.period):''}</span>`).join('')):(r.flags||[]).map(f=>`<span class="pill warn">${esc2(f)}</span>`).join('');
  const instTd=v=>v==null?'—':`<span style="color:${_col(v)}">${_sg(v)}</span>`;
  // 各看盤樣式要顯示的「指標欄」（像三竹切換）：報價 / 基本 / 籌碼
  const COLS={
    quote:[['change','漲跌','r',r=>`<span style="color:${mwCol(r.change)}">${r.change!=null?mwArrow(r.change)+' '+_fmtN(Math.abs(r.change),2):'—'}</span>`],
           ['change_pct','漲跌幅','r',r=>`<span style="color:${mwCol(r.change_pct)}">${r.change_pct!=null?_sg(r.change_pct,2)+'%':'—'}</span>`],
           ['volume_lots','成交量（張）','r',r=>r.volume_lots!=null?_fmtN(r.volume_lots):'—']],
    basic:[['change_pct','漲跌幅','r',r=>`<span style="color:${mwCol(r.change_pct)}">${r.change_pct!=null?_sg(r.change_pct,2)+'%':'—'}</span>`],
           ['pe','本益比','r',r=>r.pe!=null?_fmtN(r.pe,2):'—'],
           ['yield_pct','殖利率','r',r=>r.yield_pct!=null?_fmtN(r.yield_pct,2)+'%':'—'],
           ['pb','淨值比','r',r=>r.pb!=null?_fmtN(r.pb,2):'—']],
    trend:[['change_pct','漲跌幅','r',r=>`<span style="color:${mwCol(r.change_pct)}">${r.change_pct!=null?_sg(r.change_pct,2)+'%':'—'}</span>`],
           ['spark','近 20 日','',r=>wlxSpark(r)],
           ['ma20_gap','距 20MA','r',r=>r.ma20_gap!=null?`<span style="color:${mwCol(r.ma20_gap)}">${_sg(r.ma20_gap,1)}%</span>`:'—'],
           ['pos52','52 週位置','r',r=>r.pos52!=null?`<span class="wlx-pos" title="52 週 ${_fmtN(r.lo52,2)}～${_fmtN(r.hi52,2)}"><i style="left:${Math.max(0,Math.min(100,r.pos52))}%"></i></span> ${_fmtN(r.pos52,0)}%`:'—'],
           ['vol_ratio','量比','r',r=>r.vol_ratio!=null?_fmtN(r.vol_ratio,1)+'x':'—'],
           ['rsi14','RSI','r',r=>r.rsi14!=null?_fmtN(r.rsi14,1):'—']],
    chips:[['change_pct','漲跌幅','r',r=>`<span style="color:${mwCol(r.change_pct)}">${r.change_pct!=null?_sg(r.change_pct,2)+'%':'—'}</span>`],
           ['inst_foreign','外資(張)','r',r=>instTd(r.inst_foreign)],
           ['inst_trust','投信(張)','r',r=>instTd(r.inst_trust)],
           ['inst_total','合計(張)','r',r=>instTd(r.inst_total)]],
  };
  const cols=COLS[_mw.view]||COLS.quote;
  const headCols=cols.map(c=>th(c[0],c[1],c[2])).join('');
  const bodyCols=r=>cols.map(c=>`<td class="num ${c[2]||''}">${c[3](r)}</td>`).join('');
  const _ow=document.documentElement.classList.contains('is-owner'),sTh=_ow?'<th>訊號</th>':'',tailTh=sTh+(_mw.view==='quote'?'<th>狀態</th>':'');
  const tailTd=r=>(_ow?`<td>${badge(r)||'<span class="mut">—</span>'}</td>`:'')+(_mw.view==='quote'?`<td>${flags(r)}</td>`:'');
  // ★ 2026-11-11 P3-B 行情更新底色提示（§4）：僅當報價「確有新值」才 flash（紅漲/綠跌，約 500ms），
  //   不輪播虛構值；比較前次快照、相等不閃；reduce-motion 時 keyframes 被全域關閉開關停用。
  const _pp=window._mwPrevPx||{};
  const pxFlash=r=>{const p=_pp[r.code];return (p!=null&&r.price!=null&&r.price!==p)?(r.price>p?' ts-flash-up':' ts-flash-down'):'';};
  const _ncol=3+cols.length+(_ow?1:0)+(_mw.view==='quote'?1:0)+1;
  const body=rows.map(r=>`<tr class="${_wlx.row===r.code?'wlx-open':''}" onclick="wlxRow('${jsA(esc2(r.code))}')" tabindex="0" onkeydown="rowKey(event)" style="cursor:pointer" aria-expanded="${_wlx.row===r.code}">
      <td class="num"><b>${esc2(r.code)}</b></td><td>${esc2(r.name||'—')}<span class="mut"> ${r.market==='OTC'?'櫃':'市'}</span>${wlxBadge(r.code)}${wlxFlagTags(r)}</td>
      <td class="num r${pxFlash(r)}" style="color:${mwCol(r.change_pct)};font-weight:600">${r.price!=null?_fmtN(r.price,2):'—'}</td>
      ${bodyCols(r)}${tailTd(r)}
      <td class="r" style="white-space:nowrap"><span class="mw-bell" role="button" tabindex="0" title="到價提醒" aria-label="到價提醒" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click();}" onclick="event.stopPropagation();mwAlertOpen('${esc2(r.code)}','${escA(r.name||'')}',${r.price!=null?r.price:"''"})"><svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="13" r="7"/><path d="M12 10v3l2 2"/><path d="M5 4 3 6"/><path d="m19 4 2 2"/></svg></span>　<span class="mw-x" title="從清單移除" onclick="event.stopPropagation();mwRemove('${esc2(r.code)}')">×</span></td></tr>${_wlx.row===r.code?`<tr class="wlx-det"><td colspan="${_ncol}">${wlxDetail(r)}</td></tr>`:''}`).join('');
  // 手機卡片右下角的次要資訊，依樣式變動
  const cardSub=r=>_mw.view==='basic'
      ?`本益比 ${r.pe!=null?_fmtN(r.pe,2):'—'}　殖利率 ${r.yield_pct!=null?_fmtN(r.yield_pct,2)+'%':'—'}`
      :_mw.view==='chips'
      ?`${!r.inst_date?'外資':r.inst_date===x7Today()?'外資今日':'外資 '+x6Md(r.inst_date)} ${r.inst_foreign!=null?_sg(r.inst_foreign)+' 張':'—'}`   /* 稽核 B3：當天 T86 未公布時是前一交易日，不可標今日 */
      :_mw.view==='trend'
      ?`距 20MA ${r.ma20_gap!=null?_sg(r.ma20_gap,1)+'%':'—'}　量比 ${r.vol_ratio!=null?_fmtN(r.vol_ratio,1)+'x':'—'}`
      :(r.volume_lots!=null?'量 '+_fmtN(r.volume_lots)+' 張':'');
  const cards=rows.map(r=>`<div class="wl-card" onclick="wlxRow('${jsA(esc2(r.code))}')" aria-expanded="${_wlx.row===r.code}">
      <div class="l"><div class="nm">${esc2(r.name||r.code)}${wlxBadge(r.code)}${wlxFlagTags(r)}</div><div class="cd">${esc2(r.code)}<i>${r.market==='OTC'?'櫃':'市'}</i><span class="vs">${cardSub(r)}</span></div>${(r.signal||((r.flags||[]).length&&!(r.flag_details||[]).length))?`<div class="tg">${badge(r)}${(r.flag_details||[]).length?'':flags(r)}</div>`:''}</div>
      <div class="r"><div class="px" style="color:${mwCol(r.change_pct)}">${r.price!=null?_fmtN(r.price,2):'—'}</div>
        <div class="ch" style="color:${mwCol(r.change_pct)};background:${mwBg(r.change_pct)}">${r.change_pct!=null?mwArrow(r.change_pct)+' '+_fmtN(Math.abs(r.change||0),2)+'（'+_sg(r.change_pct,2)+'%）':'—'}</div>
        <button class="wl-bell" onclick="event.stopPropagation();mwAlertOpen('${esc2(r.code)}','${escA(r.name||'')}',${r.price!=null?r.price:"''"})" title="到價提醒" aria-label="設定到價提醒">到價提醒</button></div>
      ${_mw.edit?`<button class="rm" onclick="event.stopPropagation();mwRemove('${esc2(r.code)}')">移除</button>`:''}${_wlx.row===r.code?wlxDetail(r):''}</div>`).join('');
  const live=d.items.some(r=>r.live);
  const tabs=d.groups.map(g=>`<button class="mw-tab${g.name===d.grp?' on':''}" data-g="${escA(g.name)}" onclick="mwGroup(this.dataset.g)">${esc2(g.name)}<small>${g.count}</small></button>`).join('');
  const ng=_mw.newg?`<div class="wl-ng"><input id="mw-gn" maxlength="12" placeholder="新清單名稱（最多 12 字）" onkeydown="if(event.key==='Enter')mwNewGroup(true);else if(event.key==='Escape'){_mw.newg=false;mwDraw();}"><button class="btn primary" onclick="mwNewGroup(true)">建立</button><button class="btn" onclick="_mw.newg=false;mwDraw()">取消</button></div>`:'';
  // 看盤樣式切換 + 排序選單（手機沒有表頭可點，用選單一樣能改排序）
  const viewSeg=Object.entries(MW_VIEWS).map(([v,l])=>`<button class="mw-seg${_mw.view===v?' on':''}" onclick="mwView('${v}')">${l}</button>`).join('');
  const sortOpts=[['code','代號'],['name','名稱'],['price','成交價'],['change_pct','漲跌幅'],['volume_lots','成交量']]
      .concat(_mw.view==='basic'?[['pe','本益比'],['yield_pct','殖利率'],['pb','淨值比']]:_mw.view==='chips'?[['inst_foreign','外資'],['inst_total','法人合計']]:_mw.view==='trend'?[['ma20_gap','距 20MA'],['pos52','52 週位置'],['vol_ratio','量比'],['rsi14','RSI']]:[['change','漲跌']])
      .map(o=>`<option value="${o[0]}"${k===o[0]?' selected':''}>${o[1]}</option>`).join('');
  const toolbar=d.items.length?`<div class="mw-toolbar"><div class="mw-segs">${viewSeg}</div>
      <span class="mut" style="font-size:12px">共 ${rows.length} 檔</span>
      <label class="mw-sortsel">排序 <select onchange="mwSortSel(this.value)">${sortOpts}</select>
      <button class="mw-dir" title="切換升冪/降冪" onclick="mwSortDir()">${dir>0?'▲ 升':'▼ 降'}</button></label></div>`:'';
  el.innerHTML=`<div class="wl-bar"><div class="mw-tabs">${tabs}<button class="mw-tab add" onclick="mwNewGroup()">＋ 新清單</button></div>${d.items.length?`<button class="wl-edit" onclick="mwEdit()">${_mw.edit?'完成':'編輯'}</button>`:''}</div>${ng}
    <div class="wl-search${typed?' has':''}"><svg width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="7" cy="7" r="5"/><path d="M11 11l4 4"/></svg><input id="mw-in" aria-label="搜尋代號或名稱，加入自選股" type="search" inputmode="search" enterkeyhint="search" placeholder="搜尋代號或名稱，加入「${escA(d.grp)}」" autocomplete="off" autocapitalize="off" spellcheck="false" oninput="mwSearch()" onpaste="mwPaste(event)" onfocus="mwOpen(true)" onkeydown="if(event.key==='Enter')mwEnter()" value="${escA(typed)}"><button class="wl-clr" aria-label="清除" onclick="mwClear()">×</button></div>
    <div id="mw-res" onmousedown="event.preventDefault()"></div>
    ${d.items.length?mwNote(d):''}
    ${d.items.length?wlxSummary(d.items):''}
    ${toolbar}
    ${rows.length?`<div class="wl-tblw panel card"><div style="overflow-x:auto"><table class="tbl mw-tbl"><thead><tr>${th('code','代號')}${th('name','名稱')}${th('price','成交價','r')}${headCols}${tailTh}<th></th></tr></thead><tbody>${body}</tbody></table></div></div><div class="wl-cards">${cards}</div>`
      :'<div class="empty" style="margin-top:14px"><div class="empty-label">這個清單還是空的</div>在上面搜尋代號或名稱，點「加入」就會出現在這裡。</div>'}
    <div class="wl-foot">${live?'報價為證交所官方即時快照（約 5 分鐘更新）':'報價為最近一個交易日收盤資料'}；每 60 秒自動更新${_mw.at?'，最後成功更新 '+_mw.at.toLocaleTimeString('zh-TW',{hour12:false,timeZone:'Asia/Taipei'}):''}。${_mw.view==='chips'?(()=>{const d=(rows.find(r=>r.inst_date)||{}).inst_date;return d?`「籌碼」欄為 ${x6Md(d)}${d===x7Today()?'（今日）':''} 三大法人買賣超（張，證交所 T86；當天官方公布前顯示前一個交易日）；`:'「籌碼」欄為三大法人買賣超（張，證交所 T86）；';})():_mw.view==='basic'?'「基本」欄本益比／殖利率／淨值比為官方每日收盤後估值；':''}每個清單上限 100 檔，存在伺服器，換手機也看得到。${_ow?'在訊號卡按 ☆ 也會加進來。':'在個股頁按 ☆ 也會加進來。'}${d.groups.length>1?`　<a href="#" onclick="mwDelGroup();return false" style="white-space:nowrap">${_mw.delArm?'再按一次確定刪除「'+esc2(d.grp)+'」':'刪除此清單'}</a>`:''}</div>`;   /* #24：「登出所有裝置」只放在帳號選單，不和「刪除此清單」擠在自選股頁尾 */
  const ni=document.getElementById('mw-in');
  if(ni&&had){ni.focus();try{ni.setSelectionRange(ni.value.length,ni.value.length);}catch(e){}}
  if(_mw.newg){const g=document.getElementById('mw-gn');if(g&&!keep)g.focus();}
  // P3-B：更新報價快照供下次重繪比較（只存真實 price，null 不覆蓋以免下次誤判為變動）
  {const m={};rows.forEach(r=>{if(r.price!=null)m[r.code]=r.price;});window._mwPrevPx=m;}
  mwRenderRes();
  try{wlxSigDraw();}catch(e){}
  try{if(_wlx.news)wlxNewsDraw();}catch(e){}
}
function mwSort(c){_mw.sort=_mw.sort.k===c?{k:c,d:-_mw.sort.d}:{k:c,d:(c==='code'||c==='name')?1:-1};mwSavePref();mwDraw(true);}
function mwSortSel(c){_mw.sort={k:c,d:(c==='code'||c==='name')?1:-1};mwSavePref();mwDraw(true);}
function mwSortDir(){_mw.sort={k:_mw.sort.k,d:-_mw.sort.d};mwSavePref();mwDraw(true);}
async function mwView(v){if(_mw.view===v)return;_mw.view=v;mwSavePref();_mw.data=null;if(await mwFetch())mwDraw();}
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
  const r=await fetch('/api/my/groups',{method:'POST',headers:TS_H,body:JSON.stringify({name:n})});
  const d=await r.json().catch(()=>({}));if(!r.ok){toast(d.error||'新增失敗');return;}
  _mw.newg=false;_mw.grp=n.slice(0,12);_mw.data=null;renderMyWatch();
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
  try{const r=await fetch('/api/my/watchlist',{method:'DELETE',headers:TS_H,body:JSON.stringify({code,grp:_mw.grp})});if(!r.ok)toast('移除失敗，請稍後再試');}catch(e){toast('移除失敗，請檢查網路後再試');}
  try{_v4o.wlDirty=true;}catch(e){}
  await mwFetch();mwDraw(true);loadMyStarList();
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
    const chip=s=>`<button class="wl-chip${have.has(s[0])?' on':''}" ${have.has(s[0])?'disabled':`onclick="mwAdd('${esc2(s[0])}','${esc2(s[1])}')"`}><i>${have.has(s[0])?'✓':'＋'}</i>${esc2(s[1])}<span class="mut"> ${esc2(s[0])}</span></button>`;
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
      <button class="wl-add${on?' on':''}" ${on?'disabled':`onclick="mwAdd('${esc2(x.code)}','${esc2(x.name)}')"`}>${on?'已加入':'＋ 加入'}</button></div>`;}).join('');
  box.innerHTML=`<div class="wl-res"><div class="wl-res-h"><span>${_mw.res.length?'找到 '+_mw.res.length+' 檔':'沒有符合的股票'}</span><button onclick="mwOpen(false)">收起</button></div>${rows||'<div class="gs-empty">找不到符合的股票，請確認代號或名稱</div>'}</div>`;
}
async function mwAdd(code,name){
  const r=await fetch('/api/my/watchlist',{method:'POST',headers:TS_H,body:JSON.stringify({code,grp:_mw.grp})});
  const d=await r.json().catch(()=>({}));if(!r.ok){toast(d.error||'加入失敗');return;}
  toast('已加入 '+(name||code));try{_v4o.wlDirty=true;}catch(e){}
  await mwFetch();mwDraw(true);loadMyStarList();
}
document.addEventListener('click',e=>{if(_mw.open&&!e.target.closest('.wl-search')&&!e.target.closest('#mw-res')&&_mw.data&&_mw.data.items.length){_mw.open=false;mwRenderRes();}});
function tickerHint(){const t=document.getElementById('idx-row');if(!t)return;t.classList.toggle('more',t.scrollWidth-t.clientWidth>4&&t.scrollLeft+t.clientWidth<t.scrollWidth-4);}
(function(){const t=document.getElementById('idx-row');if(t)t.addEventListener('scroll',tickerHint,{passive:true});window.addEventListener('resize',tickerHint);setInterval(tickerHint,1500);setTimeout(tickerHint,400);})();

loadWatchlist();

