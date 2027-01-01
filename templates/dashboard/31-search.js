// ★ 2026-11-11 P2-E B08（搜尋導覽）：全域搜尋除股票（代號/名稱）外，加「功能頁」分組——
//   輸入功能名（或別名）可直接跳頁；站主專屬頁依 is-owner 過濾（非站主不顯示，避免誤導）。
//   既有側欄入口保留可見；Ctrl+K 快捷鍵不變、不與瀏覽器衝突（preventDefault）。
const GS_PAGES=[
  ['overview','總覽',''],['signals','今日訊號','訊號 signal',1],['positions','持倉追蹤','部位 holdings',1],
  ['watchlist','自選股','觀察 watchlist'],['events','通知','與我相關 系統通知 市場公告 鈴鐺'],['marketoverview','市場總覽','大盤'],
  ['market','市場環境','regime 總經 利率 殖利率 通膨 物價 CPI PCE 失業率 GDP 經濟成長率 匯率 景氣燈號 出口'],['rank','排行榜','熱度 ranking'],['instrument','個股研究','個股'],
  ['compare','個股比較','並排 對照 同業'],['etf','ETF 專區','基金 高股息 債券 槓桿 主動式 0050'],['radar','基本面雷達','營收 財報'],['settings','個人設定','設定 配色 紅漲綠跌 深色 版型 偏好'],['calendar','財經日曆','行事曆 總經 CPI 通膨 PCE 非農 就業 失業率 利率決議 央行 聯準會 Fed FOMC GDP 除權息 法說會 休市'],['report','每日報告','盤前 盤後'],
  ['news','公告與交易限制','重大訊息公告 處置 注意 變更交易 暫停交易 停資停券'],['freshness','資料更新狀態','新鮮度 資料'],['risk','風險管理','風控',1],
  ['perf','績效分析','績效 performance'],['history','交易歷史','歷史',1],['autopsy','停損分析','停損',1],
  ['method','方法論與風險聲明','方法 聲明'],['guide','使用說明','新手 help'],['feedback','問題回報','回報 bug'],
/*owner-only:start*/
  // 站主專屬（is-owner 才顯示）
  ['learning','策略學習','研究 shadow',1],['audit','資料稽核','稽核',1],['backtest','績效回測','backtest',1],
  ['health','系統檢查','健檢',1],['diag','系統診斷','診斷',1],['members','會員統計','會員',1],['fbadmin','回報管理','',1],
  ['trading','下單台','下單 交易 委託 券商 trading',1,'/trading'],
/*owner-only:end*/
];
function gsPages(q){
  const isOwner=document.documentElement.classList.contains('is-owner'),lq=q.toLowerCase();
  return GS_PAGES.filter(p=>(!p[3]||isOwner)&&((p[1]+' '+(p[2]||'')).toLowerCase().includes(lq))).slice(0,5);
}
/* 第 5 欄是獨立網址：直接開那一頁 */
function gsGo(k){nvFindClose();const u=(GS_PAGES.find(p=>p[0]===k)||[])[4];if(u){
/*owner-only:start*/
  if(u==='/trading'){deskOpen();return;}
/*owner-only:end*/
  location.href=u;return;}try{go(k);}catch(e){}}
function gsSec(n){nvFindClose();try{moSec(n);}catch(e){}}
/* ★ 2026-12-02（使用者回報：搜尋「安泰銀」第一次報錯、第二次才找到）：
   原本請求失敗（第一次載入股票清單較慢、逾時）會靜默關掉下拉，看起來像壞掉。改為：
   顯示「搜尋中…」→ 失敗自動重試一次 → 仍失敗才用白話說明，並允許直接輸入代號按 Enter；
   以序號丟棄過期回應（打字快時不會被舊結果覆蓋）。比對改在後端做正規化（全形、臺／台、.TW、較長的全名）。 */
var _gsSeq=0;
async function _gsFetch(q){
  for(let t=0;t<2;t++){
    const ac=new AbortController(),tm=setTimeout(()=>ac.abort(),t?12000:8000);
    try{
      const r=await fetch('/api/screener?limit=8&spark=1&q='+encodeURIComponent(q),{signal:ac.signal});
      if(r.ok){const d=await r.json();if(!d.error)return d;}
    }catch(e){}finally{clearTimeout(tm);}      /* 1/2：內容讀完才算，標頭先到、內容卡住也會逾時 */
    if(!t)await new Promise(z=>setTimeout(z,700));
  }
  return null;
}
/* 看起來是股票代號（數字開頭、4～6 碼）才回傳整理過的代號；FOMC、CPI 這類英文字不是 */
const gsCode=q=>{const s=String(q||'').trim().replace(/[０-９]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248)).replace(/\.TWO?$/i,'').toUpperCase();return /^\d[0-9A-Z]{3,5}$/.test(s)?s:'';};
function gsQuery(){
  clearTimeout(_gsT);const q=(document.getElementById('gs-in').value||'').trim(),dd=document.getElementById('gs-dd');
  if(!q){++_gsSeq;_gsItems=[];_gsSel=-1;_gsState='';gsIdle(dd);return;}   /* 清空輸入也讓進行中的舊查詢失效 */
  const seq=++_gsSeq;_gsItems=[];_gsSel=-1;_gsState='';   // 新的輸入：清掉上一次的結果，避免 Enter 選到舊的股票
  dd.setAttribute('aria-busy','true');      /* 1/2：新結果回來前，舊的列變淡、不能點 */
  _gsT=setTimeout(async()=>{
    const pages=gsPages(q),pgTop=!!pages.length&&pages[0][1].startsWith(q);   /* 打的就是功能名稱才排在股票前面 */
    const pageHtml=pages.length?'<div class="gs-grp">功能頁</div>'+pages.map((p,i)=>`<div class="gs-i gs-pg${i===0&&pgTop?' sel':''}" onmousedown="gsGo('${p[0]}')"><span class="n">${gsMark(p[1],q)}</span><em>前往</em></div>`).join(''):'';
    const slow=setTimeout(()=>{if(seq===_gsSeq){dd.innerHTML=pageHtml+'<div class="gs-empty" role="status">搜尋中…</div>';dd.classList.add('on');gsAria();}},300);
    const d=await _gsFetch(q);clearTimeout(slow);
    if(seq!==_gsSeq)return;                                    // 已經有更新的輸入，丟棄這次結果
    const isCode=!!gsCode(q);
    if(!d){
      _gsItems=[];_gsSel=-1;_gsState='err';
      dd.innerHTML=pageHtml+`<div class="gs-empty" role="alert">搜尋暫時沒有回應，請稍後再試${isCode?'；或直接按 Enter 開啟代號 '+esc2(q)+' 的個股頁':''}</div>`;
      dd.classList.add('on');gsAria();return;
    }
    _gsItems=d.items||[];_gsSel=(pages.length||_gsItems.length||(d.sectors||[]).length)?0:-1;
    _gsState=_gsItems.length?'ok':(d.emerging&&d.emerging.length)?'emerging':'none';
    const top0=!pgTop?0:-1;
    const stockHtml=_gsItems.length?'<div class="gs-grp">股票</div>'+_gsItems.map((x,i)=>gsRow(x,q,i===top0,i===0?d.spark:null)).join('')
      :((d.emerging&&d.emerging.length)?`<div class="gs-empty">「${esc2(q)}」是<b>興櫃</b>股票：${d.emerging.map(x=>esc2(x.code+' '+x.name)).join('、')}。本站目前只分析上市、上櫃股票與 ETF，興櫃暫無資料。</div>`
        :(pages.length||(d.sectors||[]).length?'':`<div class="gs-empty">${isCode?`找不到代號「${esc2(q)}」；若代號正確，可能已下市或尚未掛牌。`:`找不到「${esc2(q)}」。可以輸入代號（例：2849）、名稱的一部分（例：安泰）或功能名稱（例：財經日曆）。`}</div>`));
    const secHtml=(d.sectors||[]).length?`<div class="gs-grp">類股${d.sectors[0].date?`<small>${esc2(gsMd(d.sectors[0].date))}　${esc2(d.sectors[0].scope||'上市')}${d.sectors[0].est?'　市值加權估算':''}</small>`:''}</div>`+d.sectors.slice(0,6).map(x=>`<div class="gs-i gs-sc" data-s="${esc2(x.name)}" onmousedown="gsSec(this.dataset.s)"><span class="n">${gsMark(x.label||x.name,q)}</span>${gsPct(x.pct)}</div>`).join(''):'';
    dd.innerHTML=pgTop?pageHtml+stockHtml+secHtml:stockHtml+secHtml+pageHtml;
    if(!dd.querySelector('.gs-i.sel')){const f=dd.querySelector('.gs-i');if(f)f.classList.add('sel');_gsSel=f?0:-1;}
    dd.classList.add('on');gsAria();
  },160);
}
const gsMd=d=>{const m=/^\d{4}-?(\d\d)-?(\d\d)/.exec(String(d||''));return m?+m[1]+'/'+ +m[2]:'';};
const gsPct=c=>`<em class="${c==null?'':c>0?'up':c<0?'down':''}">${c==null?'—':(c>0?'+':c<0?'−':'')+Math.abs(c).toFixed(2)+'%'}</em>`;
/* 把打的字標出來（先切再跳脫，不會把跳脫後的符號切斷） */
function gsMark(t,q){t=String(t||'');const i=q?t.toLowerCase().indexOf(q.toLowerCase()):-1;return i<0?esc2(t):esc2(t.slice(0,i))+'<mark>'+esc2(t.slice(i,i+q.length))+'</mark>'+esc2(t.slice(i+q.length));}
/* 第一檔放大；有收盤歷史時附近 60 日走勢，沒有就不畫 */
function gsRow(x,q,sel,sp){
  const src=x.live_source?`<small>${esc2(({cnyes:'鉅亨網',yahoo:'Yahoo',fugle:'富果'})[x.live_source]||'其他來源')} 備援價</small>`:'',old=x.quote_date&&x.quote_date!==new Date(Date.now()+8*3600e3).toISOString().slice(0,10)?`<small>${esc2(gsMd(x.quote_date))}</small>`:'';
  const c=(x.closes||[]).filter(v=>v!=null),big=!!sp&&c.length>20;
  let g='';if(big){const A=x.closes,n=A.length-1,hi=Math.max(...c),lo=Math.min(...c),r=hi-lo||1;let p='',u=0;A.forEach((v,i)=>{if(v==null){u=0;return;}p+=(u?'L':'M')+(i/n*300).toFixed(1)+' '+(3+(hi-v)/r*50).toFixed(1);u=1;});
    g=`<span class="gs-sp"><svg viewBox="0 0 300 56" preserveAspectRatio="none" aria-hidden="true"><path vector-effect="non-scaling-stroke" d="${p}"/></svg><small>${esc2(gsMd((sp.dates||[])[0]))} – ${esc2(gsMd((sp.dates||[])[n]))} 收盤${x.adjusted?'（還原）':''}${x.pct60!=null?`，期間 ${gsPct(x.pct60)}`:''}</small></span>`;}
  return `<div class="gs-i gs-st${sel?' sel':''}" onmousedown="gsPick('${jsA(x.code)}')"><b>${gsMark(x.code,q)}</b><span class="n">${gsMark(x.name,q)}</span><span class="s">${esc2(x.sector||'')}</span><span class="p">${x.close!=null?v3Fmt(x.close,x.close>=1000?0:x.close>=100?1:2):''}</span>${gsPct(x.change_pct)}${old||src?`<span class="d">${old}${src}</span>`:''}${g}</div>`;
}
/* 12/27：還沒打字時列出最近查過與自選股，點一下或按 Enter 就開 */
function gsIdle(dd){let r=[];try{r=JSON.parse(localStorage.getItem('v5-recent')||'[]').map(x=>({code:x.c,name:x.n}));}catch(e){}
  const ok=x=>x&&/^[0-9A-Z]{4,7}$/.test(x.code||''),seen=new Set(),pick=(a,n)=>a.filter(x=>ok(x)&&!seen.has(x.code)&&seen.add(x.code)).slice(0,n),A=pick(r,5),B=pick(_wl||[],8);
  _gsItems=[...A,...B];_gsSel=_gsItems.length?0:-1;_gsState=_gsItems.length?'ok':'';if(!_gsItems.length){dd.innerHTML='<div class="gs-empty">輸入代號、名稱、類股或功能，例如 2330、電子、財經日曆</div>';dd.classList.remove('on');gsAria();return;}
  const g=(t,L,k)=>L.length?`<div class="gs-grp">${t}</div>`+L.map((x,i)=>`<div class="gs-i${i+k===0?' sel':''}" onmousedown="gsPick('${jsA(x.code)}')"><b>${esc2(x.code)}</b><span class="n">${esc2(x.name||'')}</span></div>`).join(''):'';
  dd.innerHTML=g('最近查過',A,0)+g('自選股',B,A.length);dd.classList.add('on');gsAria();}
function gsPick(code){nvFindClose();goToInstrument(code);}
/* 1/2：讓螢幕報讀軟體知道有幾筆結果、目前選到哪一筆 */
function gsAria(){
  const dd=document.getElementById('gs-dd'),i=document.getElementById('gs-in'),R=[...dd.querySelectorAll('.gs-i')];
  dd.removeAttribute('aria-busy');
  if(R.length){dd.setAttribute('role','listbox');dd.setAttribute('aria-label','搜尋結果');}else{dd.removeAttribute('role');dd.removeAttribute('aria-label');}
  let on='';R.forEach((r,n)=>{const s=r.classList.contains('sel');r.id='gs-o'+n;r.setAttribute('role','option');r.setAttribute('aria-selected',String(s));if(s)on=r.id;});
  i.setAttribute('aria-expanded',String(R.length>0&&dd.classList.contains('on')));on?i.setAttribute('aria-activedescendant',on):i.removeAttribute('aria-activedescendant');
}
function gsKey(e){
  if(e.isComposing||e.keyCode===229)return;      /* 注音、拼音選字時的 Enter 是確認文字，不是送出 */
  const dd=document.getElementById('gs-dd'),rows=dd.querySelectorAll('.gs-i');
  if(e.key==='Escape'){e.preventDefault();nvFindClose();return;}   /* 搜尋欄的 Esc 預設只清字，要按兩次才關 */
  if(_gsEnterFallback(e))return;
  if(dd.getAttribute('aria-busy')){if(e.key==='ArrowDown'||e.key==='ArrowUp'||e.key==='Enter')e.preventDefault();return;}      /* 畫面上還是上一次的列：方向鍵與 Enter 都先不動作 */
  if(e.key==='Enter'&&_gsState===''){e.preventDefault();return;}   /* 新查詢結果還沒回來：畫面上是上一次的列，不開（Codex 最終審查） */
  if(!rows.length)return;
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();_gsSel=(_gsSel+(e.key==='ArrowDown'?1:-1)+rows.length)%rows.length;rows.forEach((r,i)=>r.classList.toggle('sel',i===_gsSel));gsAria();try{rows[_gsSel].scrollIntoView({block:'nearest'});}catch(_){}}
  else if(e.key==='Enter'){e.preventDefault();   /* 2026-12-02（第三方審查）：Enter 開「目前反白的那一列」——功能頁或股票都算，與畫面一致 */
    const r=rows[Math.max(_gsSel,0)];if(r)r.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));}
}
function _gsEnterFallback(e){
  /* 下拉還沒出來（或搜尋失敗）時按 Enter：輸入是代號就直接開個股頁，不讓使用者卡住 */
  if(e.key!=='Enter')return false;
  const q=gsCode(e.target.value);if(_gsItems.length||!q)return false;
  /* 已確認找不到或是興櫃：不再開一個空白的個股頁（第三方審查發現），只提示；搜尋失敗或結果還沒回來時才直接開 */
  if(_gsState==='none'||_gsState==='emerging'){e.preventDefault();try{toast(_gsState==='emerging'?'這是興櫃股票，本站目前沒有資料':'查無這個代號，可能已下市或輸入錯誤');}catch(x){}return true;}
  e.preventDefault();gsPick(q);return true;
}
// 2026-12-04 財經觀察員 #13：法人排行的成交價／漲跌幅取自最新行情，日期與 T86 法人資料不同時另外標示
function irPxNote(d){const a=String((d&&d.date)||'').replace(/\D/g,''),b=String((d&&d.px_date)||'').replace(/\D/g,'');
  return a&&b&&a!==b?`　成交價與漲跌幅為 ${b.slice(4,6)}/${b.slice(6,8)} 行情`:'';}
async function instQuick(){
  if(window._noQuick){window._noQuick=false;return;}
  const el=document.getElementById('inst-result');if(!el||!el.querySelector('.empty,.sq')||instShown())return;
  const ln=(t,L)=>L.length?`<p class="sq-l"><span>${t}</span>${L.map(x=>`<button type="button" onclick="goToInstrument('${jsA(esc2(x[0]))}')">${esc2(x[1]||x[0])} <small>${esc2(x[0])}</small></button>`).join('')}</p>`:'';
  const own=document.documentElement.classList.contains('is-owner'),sig=own?(_signals||[]).map(x=>[x.code||String(x.ticker).split('.')[0],x.name||'']):[];
  let pos=[];if(own)try{const d=await (await fetch('/api/positions')).json();pos=(d.open||[]).map(x=>[x.code,x.name||'']);}catch(e){}
  if(!el.querySelector('.empty,.sq'))return;
  el.innerHTML=`<div class="sq-h">${ln('今日訊號',sig)+ln('持倉中',pos)}</div><div class="sq" id="sq-i"></div>`;stkList('sq-i','goToInstrument');
}
/* 2026-12-06 隱私方案 B（站主核准）：今日訊號、持倉、風險管理（持倉風險）、交易歷史（逐筆）、停損分析只給站主；2026-12-28（OWNER-1228-OK 第 16 項）績效分析也先只給站主 */
const _OWN_PAGES=['learning','health','audit','diag','backtest','members','fbadmin','signals','positions','risk','history','autopsy','perf'];
window._ownerOnly=_OWN_PAGES;   // 角色確認前一律視為一般會員
/* 各頁每天被打開幾次（12/29 站主核准）：只送頁名和次數，離開或切到背景時一次送出；不送股票代號，伺服器也不存帳號 */
const _pv={n:0,p:{}};
function pvHit(id){const a=k=>{_pv.p[k]=Math.min(50,(_pv.p[k]||0)+1);};if(!_pv.n++&&id!=='overview'&&performance.now()>4000)a('overview');a(id);}   /* 剛開網站停在總覽，不會經過 go() */
function pvSend(){if(!_me.user)return;if(!_pv.n)pvHit('overview');const p=_pv.p;if(!Object.keys(p).length)return;_pv.p={};
  fetch('/api/my/page_use',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify({p})}).catch(()=>{});}
document.addEventListener('visibilitychange',()=>{if(document.hidden)pvSend();});
function go(id){
  if(id==='feedback'&&window._curPage!=='feedback')window._fbFrom=window._curPage||(location.hash.length>1?'':'overview');   /* 剛開網站停在總覽時 _curPage 還沒有值 */
  if((window._ownerOnly||[]).includes(id)){if(typeof toast==='function')toast('此頁僅限站主使用');return;}
  if(!document.getElementById('page-'+id))id='overview';   /* 沒有這一頁（舊連結、打錯）：回總覽，不留整頁空白 */
  if(id!==window._curPage||id==='instrument')pvHit(id);
  try{if(id!==window._curPage&&window.v5FitRelease)window.v5FitRelease();}catch(e){}   /* 離開個股研究頁：釋放文字防遮擋的監看（重新進入時 v5Render 會再掛上） */
  nvFindClose();
  try{document.getElementById('content').scrollTop=0;}catch(e){}try{document.body.scrollTop=0;document.documentElement.scrollTop=0;window.scrollTo(0,0);}catch(e){}
/*owner-only:start*/
  {const P=['learning','health','audit','diag'],prev=window._curPage;
   if(typeof adAuthed!=='undefined'&&adAuthed&&(!P.includes(id)||(id==='learning'&&prev!=='learning')))adLogoutQuiet();
   window._curPage=id;
   if(!P.includes(id)){const g=document.getElementById('ad-gate');if(g)g.style.display='none';}}
/*owner-only:end*/
  window._curPage=id;
  document.querySelectorAll('.page').forEach(p=>p.classList.remove('on'));
  const pg=document.getElementById('page-'+id);if(pg)pg.classList.add('on');
  /* 首測 #26：手機頂列寬度有限，七個字的標題會被截成「方法論與風險…」；窄螢幕改用短標題 */
  document.getElementById('page-title').textContent=(window.innerWidth<=640&&({method:'方法論與風險'})[id])||TITLES[id]||id;
  {const m=PAGE_META[id],h=document.getElementById('phd');if(h){h.hidden=!m||id==='instrument'||id==='calendar';   /* 個股頁、財經日曆自己有標題，頁首說明省下來 */
   if(m){setEl('phd-crumb',m[0]);setEl('phd-t',TITLES[id]||id);setEl('phd-d',m[1]);pgSayDraw(id);}}}
  if(id==='news'){renderMaterialNewsPage();fetchNewsWatch();}
  if(id==='watchlist'){renderWatchlistPage();try{recWatch();}catch(e){}try{wlnLoad();}catch(e){console.error(e);}try{wlxFeedTab(_wlx.tab||'news');}catch(e){}}
  if(id==='instrument')instQuick();
  lvOn();
  if(id==='settings'){try{stRender();}catch(e){console.error(e);}}
  if(id==='rank'){try{k6Load();}catch(e){console.error(e);}}   /* 12/28：舊版榜單區塊早已隱藏，不再多抓一份 */
  if(id==='marketoverview'){try{m6Load();icLoad();}catch(e){console.error(e);}}
  if(id==='market'){try{e6Load();}catch(e){console.error(e);}}
  if(id==='signals'){try{s8Load();}catch(e){console.error(e);}}
  /* 12/20 雷達改版：舊版榜單區塊早已隱藏（15a），不再每次進頁就多抓一份 kind=growth（冷啟動時會和 kind=all 搶同一把鎖） */
  if(id==='radar'){try{f7Load();}catch(e){console.error(e);}}
  if(id==='backtest'){try{b7Load();}catch(e){console.error(e);}}
  if(id==='report'){try{r7Load();}catch(e){console.error(e);}}
  if(id==='etf'){try{etfLoad();}catch(e){console.error(e);}}
  if(id==='compare'){try{cpLoadPage();}catch(e){console.error(e);}}
  if(id==='calendar'){try{c7Load();}catch(e){console.error(e);}}
/*owner-only:start*/
  if(id==='audit')fetchAudit();
  if(id==='health'){fetchHealth();loadJobs();loadDeliveries();}
  if(id==='learning')fetchLearning();
/*owner-only:end*/
  if(id==='positions')try{h8Load();}catch(e){console.error(e);}
  if(id==='risk')try{rk9Load();renderPortfolioRisk();}catch(e){console.error(e);}
  if(id==='perf')try{p9Load();}catch(e){console.error(e);}
  if(id==='history')try{hi9Draw();}catch(e){console.error(e);}
  if(id==='autopsy')try{au9Load();}catch(e){console.error(e);}
  if(id==='events')try{mfDraw();mfLoad();ev9Load();}catch(e){console.error(e);}
/*owner-only:start*/
  if(id==='diag'){fetchOps();fetchDiag();fetchAdminTools();loadNotifyPrefs();}
/*owner-only:end*/
  if(id==='freshness')pollFreshness(true);
  if(id==='feedback')fbLoadMine();
/*owner-only:start*/
  if(id==='fbadmin')fbLoadAdmin();
  if(id==='members')loadMembersPage();
/*owner-only:end*/
  syncTabbar(id);
  closeSide();
}
/* 12/27 上一檔／下一檔：從哪張清單點進來就照那張清單的順序走；直接搜尋的，如果在自選股裡就照自選股 */
var _insNav=null;
function insNavFrom(code){const e=window.event,t=e&&e.target&&e.target.closest?e.target:null;if(t&&t.closest('#ins-nav'))return;const b=t&&t.closest('#content table,#content .o-card,#content .wl9,#content .page');let a=[];
  if(b&&!t.closest('#page-instrument')){b.querySelectorAll('[onclick*="goToInstrument("]').forEach(x=>{const m=/goToInstrument\('([0-9A-Z]{4,7})(?:\.TWO?)?'\)/.exec(x.getAttribute('onclick')||'');if(m&&!a.includes(m[1]))a.push(m[1]);});}
  const pg=window._curPage;_insNav=a.length>1&&a.includes(code)?{a,n:pg==='watchlist'?'自選股':(TITLES[pg]||'清單')}:null;}
function insNavHtml(code){const w=(_wl||[]).map(x=>x.code),v=_insNav&&_insNav.a.includes(code)?_insNav:w.length>1&&w.includes(code)?{a:w,n:'自選股'}:null;if(!v)return '';
  const i=v.a.indexOf(code),nm=c=>((_wl||[]).find(x=>x.code===c)||{}).name||'',bt=(c,t,d)=>c?`<button type="button" class="btn" onclick="goToInstrument('${jsA(c)}')" aria-label="${t} ${esc2(nm(c))} ${esc2(c)}">${d<0?'‹ ':''}<span>${esc2(nm(c)||c)}</span>${d>0?' ›':''}</button>`:`<span></span>`;
  return `<nav id="ins-nav" aria-label="切換股票">${bt(v.a[i-1],'上一檔',-1)}<small>${esc2(v.n)} <b>${i+1}／${v.a.length}</b></small>${bt(v.a[i+1],'下一檔',1)}</nav>`;}
function goToInstrument(ticker){
  if(!ticker)return;
  try{insNavFrom(String(ticker).split('.')[0].toUpperCase());}catch(e){}
  window._noQuick=true;window._instNext=String(ticker).split('.')[0].toUpperCase();      /* 網址直接換成這一檔，返回時才會回到原本的清單 */
  try{go('instrument');}finally{window._instNext='';}
  const input=document.getElementById('inst-ticker');
  if(input)input.value=ticker.split('.')[0];
  fetchInstrument();
}

// ★ 修正：2026-09-29——fundamentals.py 的月營收 period 欄位直接照 TWSE OpenAPI
// 原始「資料年月」回傳，格式是民國年YYYMM（例如"11508"＝民國115年8月），不轉換
// 直接印出來使用者看不懂。這裡只在前端顯示時轉成西元 YYYY-MM，不動後端資料。
// Codex #285 第 3 輪：個股研究資料同一網址並行時只送一次（不做快取，只合併同時發出的請求）
const _rsInflight={};
/* 後端回「讀取中」（人多或外部來源慢，背景照抓）時自動再查：間隔逐次拉長、最多 6 次（約 40 秒），
   同時比較 4 檔也不會碰到每分鐘次數上限 */
const RS_GAP=[3,4,5,7,9,12];
async function rsWait(u,on){let d=await rsJson(u);for(let k=0;k<RS_GAP.length&&d&&d.pending;k++){if(on&&on(k+1)===false)break;await new Promise(r=>setTimeout(r,RS_GAP[k]*1000));if(on&&on(0)===false)break;d=await rsJson(u);}return d;}
function rsJson(u){const p=_rsInflight[u]||(_rsInflight[u]=(()=>{const ac=new AbortController(),tm=setTimeout(()=>ac.abort(new DOMException('讀取逾時，請稍後重試','TimeoutError')),30000);   // 2026-12-20：後端研究端點已改成最多等約 8 秒（逾時回 pending），前端 30 秒保底即可（原本 125 秒）
    return fetch(u,{cache:'no-store',signal:ac.signal}).then(r=>r.json().then(j=>{if(r.status>=500&&j&&typeof j==='object'&&!Array.isArray(j))j._srv=1;return j;})).finally(()=>{clearTimeout(tm);delete _rsInflight[u];});})());
  return p.then(j=>typeof structuredClone==='function'?structuredClone(j):JSON.parse(JSON.stringify(j)));}   // 每個呼叫端各拿一份，彼此修改不互相影響
/* 12/31：看過的個股 5 分鐘內再看不用重等（最多 24 份）。只收完整的內容；平日 08:30–14:40 不留，免得把盤中的報價當成現在的；換帳號、登出就清掉 */
const _rsC=new Map();
const rsHot=()=>{try{const p=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Taipei',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date()),g=t=>p.find(x=>x.type===t).value,m=g('hour')*60+ +g('minute');return !['Sat','Sun'].includes(g('weekday'))&&m>=510&&m<=880;}catch(e){return true;}};
function rsKeep(u,j){if(!j||rsHot())return;_rsC.delete(u);_rsC.set(u,{t:Date.now(),s:JSON.stringify(j)});if(_rsC.size>24)_rsC.delete(_rsC.keys().next().value);}
function rsHave(u){const x=_rsC.get(u);if(!x||rsHot())return null;if(Date.now()-x.t>3e5){_rsC.delete(u);return null;}return JSON.parse(x.s);}
/* 讀取失敗時的「重新讀取」：個股頁只重讀這一檔，其他頁重新載入（網址記得頁面與條件） */
function reNow(){if(window._curPage==='instrument'&&instShown())fetchInstrument();else location.reload();}
const reBtn='<button type="button" class="btn sm re-b" onclick="reNow()">重新讀取</button>';
/* 2026-12-03 外行人首測 #19：全站一律用西元年。官方／FinMind 的民國年期別（115Q3、115年第2季、115年、1151202、115/12/02）在顯示時換成西元 */
function rocP(v){
  if(v===undefined||v===null)return v;let s=String(v).trim(),m;
  if((m=s.match(/^(\d{3})Q([1-4])$/)))return `${+m[1]+1911} Q${m[2]}`;
  if((m=s.match(/^(\d{3})\s*年\s*第\s*([1-4])\s*季$/)))return `${+m[1]+1911} Q${m[2]}`;
  if((m=s.match(/^(\d{3})\s*年(度)?$/)))return `${+m[1]+1911} 年`;
  if((m=s.match(/^(\d{3})\s*年\s*(上|下)半年$/)))return `${+m[1]+1911} ${m[2]}半年`;
  if((m=s.match(/^(\d{3})(\d{2})(\d{2})$/)))return `${+m[1]+1911}/${m[2]}/${m[3]}`;
  if((m=s.match(/^(\d{3})\/(\d{2})\/(\d{2})(.*)$/)))return `${+m[1]+1911}/${m[2]}/${m[3]}${m[4]}`;
  return s;}
function fmtMinguoYM(v){
  if(v===undefined||v===null||v==='')return '—';
  const s=String(v);
  if(!/^\d{5,6}$/.test(s))return s;
  const mm=s.slice(-2), yy=parseInt(s.slice(0,-2),10);
  if(isNaN(yy))return s;
  return (yy>=1911?yy:yy+1911)+'-'+mm;   // 6 位數可能已是西元（202609），不可再加 1911
}

