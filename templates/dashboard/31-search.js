// ★ 2026-11-11 P2-E B08（搜尋導覽）：全域搜尋除股票（代號/名稱）外，加「功能頁」分組——
//   輸入功能名（或別名）可直接跳頁；站主專屬頁依 is-owner 過濾（非站主不顯示，避免誤導）。
//   既有側欄入口保留可見；Ctrl+K 快捷鍵不變、不與瀏覽器衝突（preventDefault）。
const GS_PAGES=[
  ['overview','總覽',''],['signals','今日訊號','訊號 signal',1],['positions','持倉追蹤','部位 holdings',1],
  ['watchlist','自選股','觀察 watchlist'],['events','通知','與我相關 系統通知 市場公告 鈴鐺'],['marketoverview','市場總覽','大盤'],
  ['market','市場環境','regime'],['rank','排行榜','熱度 ranking'],['instrument','個股研究','個股'],
  ['compare','個股比較','並排 對照 同業'],['etf','ETF 專區','基金 高股息 債券 槓桿 主動式 0050'],['radar','基本面雷達','營收 財報'],['settings','個人設定','設定 配色 紅漲綠跌 深色 版型 偏好'],['calendar','財經日曆','行事曆'],['report','每日報告','盤前 盤後'],
  ['news','重大訊息公告','公告'],['freshness','資料更新狀態','新鮮度 資料'],['risk','風險管理','風控',1],
  ['perf','績效分析','績效 performance'],['history','交易歷史','歷史',1],['autopsy','停損解剖','停損',1],
  ['method','方法論與風險聲明','方法 聲明'],['guide','使用說明','新手 help'],['feedback','問題回報','回報 bug'],
  // 站主專屬（is-owner 才顯示）
  ['learning','策略學習','研究 shadow',1],['audit','資料稽核','稽核',1],['backtest','回測','backtest',1],
  ['health','系統檢查','健檢',1],['diag','系統診斷','診斷',1],['members','會員統計','會員',1],['fbadmin','回報管理','',1],
];
function gsPages(q){
  const isOwner=document.documentElement.classList.contains('is-owner'),lq=q.toLowerCase();
  return GS_PAGES.filter(p=>(!p[3]||isOwner)&&((p[1]+' '+(p[2]||'')).toLowerCase().includes(lq))).slice(0,5);
}
function gsGo(k){nvFindClose();try{go(k);}catch(e){}}
function gsSec(n){nvFindClose();try{moSec(n);}catch(e){}}
/* ★ 2026-12-02（使用者回報：搜尋「安泰銀」第一次報錯、第二次才找到）：
   原本請求失敗（第一次載入股票清單較慢、逾時）會靜默關掉下拉，看起來像壞掉。改為：
   顯示「搜尋中…」→ 失敗自動重試一次 → 仍失敗才用白話說明，並允許直接輸入代號按 Enter；
   以序號丟棄過期回應（打字快時不會被舊結果覆蓋）。比對改在後端做正規化（全形、臺／台、.TW、較長的全名）。 */
var _gsSeq=0;
async function _gsFetch(q){
  for(let t=0;t<2;t++){
    try{
      const ac=new AbortController(),tm=setTimeout(()=>ac.abort(),t?12000:8000);
      const r=await fetch('/api/screener?limit=8&spark=1&q='+encodeURIComponent(q),{signal:ac.signal});clearTimeout(tm);
      if(r.ok){const d=await r.json();if(!d.error)return d;}
    }catch(e){}
    if(!t)await new Promise(z=>setTimeout(z,700));
  }
  return null;
}
function gsQuery(){
  clearTimeout(_gsT);const q=(document.getElementById('gs-in').value||'').trim(),dd=document.getElementById('gs-dd');
  if(!q){++_gsSeq;_gsItems=[];_gsSel=-1;_gsState='';gsIdle(dd);return;}   /* 清空輸入也讓進行中的舊查詢失效 */
  const seq=++_gsSeq;_gsItems=[];_gsSel=-1;_gsState='';   // 新的輸入：清掉上一次的結果，避免 Enter 選到舊的股票
  _gsT=setTimeout(async()=>{
    const pages=gsPages(q),pgTop=!!pages.length&&pages[0][1].startsWith(q);   /* 打的就是功能名稱才排在股票前面 */
    const pageHtml=pages.length?'<div class="gs-grp">功能頁</div>'+pages.map((p,i)=>`<div class="gs-i gs-pg${i===0&&pgTop?' sel':''}" onmousedown="gsGo('${p[0]}')"><span class="n">${gsMark(p[1],q)}</span><em>前往</em></div>`).join(''):'';
    const slow=setTimeout(()=>{if(seq===_gsSeq){dd.innerHTML=pageHtml+'<div class="gs-empty" role="status">搜尋中…</div>';dd.classList.add('on');}},300);
    const d=await _gsFetch(q);clearTimeout(slow);
    if(seq!==_gsSeq)return;                                    // 已經有更新的輸入，丟棄這次結果
    const isCode=/^[0-9A-Za-z]{4,6}$/.test(q.replace(/[０-９]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248)));
    if(!d){
      _gsItems=[];_gsSel=-1;_gsState='err';
      dd.innerHTML=pageHtml+`<div class="gs-empty" role="alert">搜尋暫時沒有回應，請稍後再試${isCode?'；或直接按 Enter 開啟代號 '+esc2(q)+' 的個股頁':''}</div>`;
      dd.classList.add('on');return;
    }
    _gsItems=d.items||[];_gsSel=(pages.length||_gsItems.length||(d.sectors||[]).length)?0:-1;
    _gsState=_gsItems.length?'ok':(d.emerging&&d.emerging.length)?'emerging':'none';
    const top0=!pgTop?0:-1;
    const stockHtml=_gsItems.length?'<div class="gs-grp">股票</div>'+_gsItems.map((x,i)=>gsRow(x,q,i===top0,i===0?d.spark:null)).join('')
      :((d.emerging&&d.emerging.length)?`<div class="gs-empty">「${esc2(q)}」是<b>興櫃</b>股票：${d.emerging.map(x=>esc2(x.code+' '+x.name)).join('、')}。本站目前只分析上市、上櫃股票與 ETF，興櫃暫無資料。</div>`
        :(pages.length||(d.sectors||[]).length?'':`<div class="gs-empty">找不到「${esc2(q)}」。可以輸入代號（例：2849）或名稱的一部分（例：安泰）；若代號正確仍找不到，可能已下市或尚未掛牌。</div>`));
    const secHtml=(d.sectors||[]).length?`<div class="gs-grp">類股${d.sectors[0].date?`<small>${esc2(gsMd(d.sectors[0].date))} · ${esc2(d.sectors[0].scope||'上市')}</small>`:''}</div>`+d.sectors.slice(0,6).map(x=>`<div class="gs-i gs-sc" data-s="${esc2(x.name)}" onmousedown="gsSec(this.dataset.s)"><span class="n">${gsMark(x.label||x.name,q)}</span>${gsPct(x.pct)}</div>`).join(''):'';
    dd.innerHTML=pgTop?pageHtml+stockHtml+secHtml:stockHtml+secHtml+pageHtml;
    if(!dd.querySelector('.gs-i.sel')){const f=dd.querySelector('.gs-i');if(f)f.classList.add('sel');_gsSel=f?0:-1;}
    dd.classList.add('on');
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
    g=`<span class="gs-sp"><svg viewBox="0 0 300 56" preserveAspectRatio="none" aria-hidden="true"><path vector-effect="non-scaling-stroke" d="${p}"/></svg><small>${esc2(gsMd((sp.dates||[])[0]))} – ${esc2(gsMd((sp.dates||[])[n]))} 收盤${x.adjusted?'（還原）':''}${x.pct60!=null?`，近 60 日 ${gsPct(x.pct60)}`:''}</small></span>`;}
  return `<div class="gs-i gs-st${sel?' sel':''}" onmousedown="gsPick('${esc2(x.code)}')"><b>${gsMark(x.code,q)}</b><span class="n">${gsMark(x.name,q)}</span><span class="s">${esc2(x.sector||'')}</span><span class="p">${x.close!=null?v3Fmt(x.close,x.close>=1000?0:x.close>=100?1:2):''}</span>${gsPct(x.change_pct)}${old||src?`<span class="d">${old}${src}</span>`:''}${g}</div>`;
}
/* 12/27：還沒打字時列出最近查過與自選股，點一下或按 Enter 就開 */
function gsIdle(dd){let r=[];try{r=JSON.parse(localStorage.getItem('v5-recent')||'[]').map(x=>({code:x.c,name:x.n}));}catch(e){}
  const ok=x=>x&&/^[0-9A-Z]{4,7}$/.test(x.code||''),seen=new Set(),pick=(a,n)=>a.filter(x=>ok(x)&&!seen.has(x.code)&&seen.add(x.code)).slice(0,n),A=pick(r,5),B=pick(_wl||[],8);
  _gsItems=[...A,...B];_gsSel=_gsItems.length?0:-1;_gsState=_gsItems.length?'ok':'';if(!_gsItems.length){dd.innerHTML='<div class="gs-empty">輸入代號、名稱、類股或功能，例如 2330、電子、財經日曆</div>';dd.classList.remove('on');return;}
  const g=(t,L,k)=>L.length?`<div class="gs-grp">${t}</div>`+L.map((x,i)=>`<div class="gs-i${i+k===0?' sel':''}" onmousedown="gsPick('${jsA(x.code)}')"><b>${esc2(x.code)}</b><span class="n">${esc2(x.name||'')}</span></div>`).join(''):'';
  dd.innerHTML=g('最近查過',A,0)+g('自選股',B,A.length);dd.classList.add('on');}
function gsPick(code){nvFindClose();goToInstrument(code);}
function gsKey(e){
  const dd=document.getElementById('gs-dd'),rows=dd.querySelectorAll('.gs-i');
  if(e.key==='Escape'){if(!e.isComposing){e.preventDefault();nvFindClose();}return;}   /* 搜尋欄的 Esc 預設只清字，要按兩次才關 */
  if(_gsEnterFallback(e))return;
  if(e.key==='Enter'&&_gsState===''){e.preventDefault();return;}   /* 新查詢結果還沒回來：畫面上是上一次的列，不開（Codex 最終審查） */
  if(!rows.length)return;
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();_gsSel=(_gsSel+(e.key==='ArrowDown'?1:-1)+rows.length)%rows.length;rows.forEach((r,i)=>r.classList.toggle('sel',i===_gsSel));try{rows[_gsSel].scrollIntoView({block:'nearest'});}catch(_){}}
  else if(e.key==='Enter'){e.preventDefault();   /* 2026-12-02（第三方審查）：Enter 開「目前反白的那一列」——功能頁或股票都算，與畫面一致 */
    const r=rows[Math.max(_gsSel,0)];if(r)r.dispatchEvent(new MouseEvent('mousedown',{bubbles:true}));}
}
function _gsEnterFallback(e){
  /* 下拉還沒出來（或搜尋失敗）時按 Enter：輸入是代號就直接開個股頁，不讓使用者卡住 */
  if(e.key!=='Enter')return false;
  const q=(e.target.value||'').trim().replace(/[０-９]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248)).replace(/\.TWO?$/i,'');
  if(_gsItems.length||!/^[0-9A-Za-z]{4,6}$/.test(q))return false;
  /* 已確認找不到或是興櫃：不再開一個空白的個股頁（第三方審查發現），只提示；搜尋失敗或結果還沒回來時才直接開 */
  if(_gsState==='none'||_gsState==='emerging'){e.preventDefault();try{toast(_gsState==='emerging'?'這是興櫃股票，本站目前沒有資料':'查無這個代號，可能已下市或輸入錯誤');}catch(x){}return true;}
  e.preventDefault();gsPick(q.toUpperCase());return true;
}
var _rk={tab:'gain',mk:'TSE',data:null,inst:null,loading:false,at:0};
async function fetchRank(){
  /* SWE #10：超過 60 秒就重抓（原本整個分頁只抓一次，09:05 開的頁面整天停在 09:05） */
  if(_rk.data&&Date.now()-_rk.at<60e3){rkRender();return;}
  if(_rk.loading)return;_rk.loading=true;
  try{
    const d=await (await fetch('/api/market/rankings')).json();if(d.error)throw new Error(d.error);
    _rk.data=d;_rk.at=Date.now();
    const _unk=d.phases&&d.phases.TSE==='unknown'&&d.phases.OTC==='unknown';
    const dateTxt=d.date?('資料日期 '+d.date+(d.phase==='intraday'?' 盤中':d.phase==='close'?' 收盤':'')):(d.dates_mismatch?(_unk?'行情暫時分不出盤中或收盤（'+x6RkLbl(d,'ALL')+'），產業熱度暫不合併計算':'上市與上櫃行情時間不同（'+x6RkLbl(d,'ALL')+'），產業熱度暫不合併計算'+(x6Sec(d).only?'；下方改列'+x6Sec(d).lbl:'')):'');
    const _xk=x6Sec(d),h=_xk.heat,mx=Math.max(3,...h.map(x=>Math.abs(x.avg)).filter(v=>isFinite(v)));
    // ★ 2026-11-11 P2-E B07（熱圖）：加圖例（色深＝|平均漲跌幅|、上限標註，可核對）＋缺值獨立樣式
    //   （平均漲跌幅缺或家數為 0 的產業以中性灰呈現、不以 0% 冒充）＋表格替代（下方排行榜仍提供）。
    const legend=`<div class="rk-legend" aria-hidden="true">色深＝當日平均漲跌幅絕對值（滿格 ±${mx.toFixed(1)}%）：<span class="rk-lg up"></span>漲　<span class="rk-lg down"></span>跌　<span class="rk-lg na"></span>無資料／家數 0</div>`;
    document.getElementById('rk-note').innerHTML=esc2(dateTxt)+'　漲跌幅排行僅列成交量 500 張以上、非 ETF 的個股；產業熱度為該產業內所有個股的平均漲跌幅，色塊越深代表漲跌越大。需要逐檔明細改看下方排行榜（表格替代）。'+legend;
    document.getElementById('rk-heat').innerHTML=h.map(x=>{
      const miss=(x.avg==null||!isFinite(x.avg)||((x.up||0)+(x.down||0))===0);
      if(miss)return `<div class="hx hx-na"><div class="hx-n">${esc2(x.sector)}</div><div class="hx-v" style="color:var(--t3)">未取得</div><div class="hx-s">無有效漲跌資料（家數 0 或缺值）</div></div>`;
      const a=Math.min(1,Math.abs(x.avg)/mx),up=x.avg>=0,bg=`color-mix(in srgb,var(${up?'--chart-up':'--chart-down'}) ${Math.round((.06+a*.5)*100)}%,transparent)`,col=up?'var(--up)':'var(--down)';
      return `<div class="hx" style="background:${bg}"><div class="hx-n">${esc2(x.sector)}</div><div class="hx-v" style="color:${col}">${x.avg>0?'+':''}${x.avg.toFixed(2)}%</div>${x.leader&&!(x.leader.chg>0)?`<div class="hx-l" style="cursor:default">量大股無上漲</div>`:x.leader?`<div class="hx-l" onclick="goToInstrument('${jsA(esc2(x.leader.code))}')">領漲 ${esc2(x.leader.name)} <b style="color:${x.leader.chg>0?'var(--up)':x.leader.chg<0?'var(--down)':'var(--t3)'}">${x.leader.chg>0?'+':''}${x.leader.chg.toFixed(1)}%</b></div>`:''}<div class="hx-s">上漲 ${x.up}／下跌 ${x.down}　成交占比 ${x.share==null?'—':x.share+'%'}</div></div>`}).join('')||'<div class="empty">沒有資料</div>';
    rkRender();
  }catch(e){document.getElementById('rk-heat').innerHTML='<div class="empty">載入失敗：'+esc2(_uMsg(e))+'</div>';}
  finally{_rk.loading=false;}
}
function rkTab(t){_rk.tab=t;document.querySelectorAll('#rk-tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t===t));
  const inst=['fbuy','fsell','tbuy'].includes(t);if(inst)_rk.mk='TSE';
  document.getElementById('rk-mk').style.display=inst?'none':'';rkRender();}
function rkMk(m){_rk.mk=m;document.querySelectorAll('#rk-mk button').forEach(b=>b.classList.toggle('on',b.dataset.m===m));rkRender();}
async function rkRender(){
  const el=document.getElementById('rk-table'),t=_rk.tab,inst=['fbuy','fsell','tbuy'].includes(t);
  const pc=v=>v==null?'<span style="color:var(--t3)">—</span>':`<span style="color:${v>0?'var(--up)':v<0?'var(--down)':'var(--t3)'}">${v>0?'+':''}${v.toFixed(2)}%</span>`;
  const nm=r=>`<a class="rk-a" onclick="goToInstrument('${jsA(esc2(r.code))}')"><b>${esc2(r.code)}</b> ${esc2(r.name)}</a>`;
  const num=v=>v==null?'—':Number(v).toLocaleString();
  const net=v=>`<span style="color:${v>0?'var(--up)':v<0?'var(--down)':'var(--t3)'}">${v>0?'+':''}${num(v)}</span>`;
  if(inst){
    if(!_rk.inst){el.innerHTML='<div class="empty ld"><i class="spin"></i>載入三大法人資料…<small>首次載入需向證交所取得資料，約 5–20 秒。</small></div>';
      try{const d=await (await fetch('/api/market/inst-rank')).json();if(d.error)throw new Error(d.error);_rk.inst=d;}catch(e){el.innerHTML='<div class="empty">載入失敗：'+esc2(_uMsg(e))+'</div>';return;}}
    if(_rk.tab!==t)return;
    const d=_rk.inst,L=t==='fbuy'?d.foreign_buy:t==='fsell'?d.foreign_sell:d.trust_buy;
    if(!L||!L.length){el.innerHTML='<div class="empty">目前沒有三大法人資料（證交所通常在收盤後約 16:00–17:00 公布）</div>';return;}
    el.innerHTML=`<div class="rk-note">資料日期 ${esc2(String(d.date||'—').replace(/^(\d{4})(\d{2})(\d{2})$/,'$1-$2-$3'))}，僅含上市個股，單位：張。${esc2(irPxNote(d))}</div><table class="tbl"><thead><tr><th>#</th><th>股票</th><th>產業</th><th>成交價</th><th>漲跌幅</th><th>外資</th><th>投信</th><th>三大法人</th></tr></thead><tbody>${L.map((r,i)=>`<tr><td>${i+1}</td><td>${nm(r)}</td><td>${esc2(r.sector)}</td><td>${num(r.close)}</td><td>${pc(r.change_pct)}</td><td>${net(r.foreign)}</td><td>${net(r.trust)}</td><td>${net(r.total)}</td></tr>`).join('')}</tbody></table>`;
    return;
  }
  const d=_rk.data;if(!d){return;}
  const L=((d.markets||{})[_rk.mk]||{})[t]||[];
  el.innerHTML=L.length?`<table class="tbl"><thead><tr><th>#</th><th>股票</th><th>產業</th><th>成交價</th><th>漲跌幅</th><th>成交量（張）</th><th>成交金額（億）</th></tr></thead><tbody>${L.map((r,i)=>`<tr><td>${i+1}</td><td>${nm(r)}</td><td>${esc2(r.sector)}</td><td>${num(r.close)}</td><td>${pc(r.change_pct)}</td><td>${num(r.volume_lots)}</td><td>${r.value_yi}</td></tr>`).join('')}</tbody></table>`:'<div class="empty">沒有資料</div>';
}
// 2026-12-04 財經觀察員 #13：法人排行的成交價／漲跌幅取自最新行情，日期與 T86 法人資料不同時另外標示
function irPxNote(d){const a=String((d&&d.date)||'').replace(/\D/g,''),b=String((d&&d.px_date)||'').replace(/\D/g,'');
  return a&&b&&a!==b?` · 成交價與漲跌幅為 ${b.slice(4,6)}/${b.slice(6,8)} 行情`:'';}
async function instQuick(){
  if(window._noQuick){window._noQuick=false;return;}
  const el=document.getElementById('inst-result');if(!el||!el.querySelector('.empty'))return;
  const chip=(c,n)=>`<a class="bt-chip" onclick="goToInstrument('${jsA(esc2(c))}')">${esc2(c)} ${esc2(n)}</a>`;
  const g=(t,arr)=>arr.length?`<div class="iq-g"><div class="iq-t">${t}</div><div class="bt-chips" style="margin:0">${arr.join('')}</div></div>`:'';
  const sig=(_signals||[]).map(x=>chip(x.code||String(x.ticker).split('.')[0],x.name||''));
  let pos=[];try{if(!document.documentElement.classList.contains('is-owner'))throw 0;const d=await (await fetch('/api/positions')).json();pos=(d.open||[]).map(x=>chip(x.code,x.name||''));}catch(e){}
  const pop=[['2330','台積電'],['2317','鴻海'],['2454','聯發科'],['2881','富邦金']].map(x=>chip(x[0],x[1]));
  if(!el.querySelector('.empty'))return;
  el.innerHTML='<div class="empty" style="padding:28px 0 18px;text-align:left">輸入股票代號，或從下方快速選擇</div>'+g('今日訊號',sig)+g('持倉中',pos)+g('常用',pop);
}
/* 2026-12-06 隱私方案 B（站主核准）：今日訊號、持倉、風險管理（持倉風險）、交易歷史（逐筆）、停損解剖只給站主；會員只看績效彙總 */
const _OWN_PAGES=['learning','health','audit','diag','backtest','members','fbadmin','signals','positions','risk','history','autopsy'];
window._ownerOnly=_OWN_PAGES;   // 角色確認前一律視為一般會員
function go(id){
  if(id==='feedback'&&window._curPage&&window._curPage!=='feedback')window._fbFrom=window._curPage;
  if((window._ownerOnly||[]).includes(id)){if(typeof toast==='function')toast('此頁僅限站主使用');return;}
  try{if(id!==window._curPage&&window.v5FitRelease)window.v5FitRelease();}catch(e){}   /* 離開個股研究頁：釋放文字防遮擋的監看（重新進入時 v5Render 會再掛上） */
  nvFindClose();
  try{document.getElementById('content').scrollTop=0;}catch(e){}try{document.body.scrollTop=0;document.documentElement.scrollTop=0;window.scrollTo(0,0);}catch(e){}
  {const P=['learning','health','audit','diag'],prev=window._curPage;
   if(typeof adAuthed!=='undefined'&&adAuthed&&(!P.includes(id)||(id==='learning'&&prev!=='learning')))adLogoutQuiet();
   window._curPage=id;
   if(!P.includes(id)){const g=document.getElementById('ad-gate');if(g)g.style.display='none';}}
  document.querySelectorAll('.page').forEach(p=>p.classList.remove('on'));
  const pg=document.getElementById('page-'+id);if(pg)pg.classList.add('on');
  /* 首測 #26：手機頂列寬度有限，七個字的標題會被截成「方法論與風險…」；窄螢幕改用短標題 */
  document.getElementById('page-title').textContent=(window.innerWidth<=640&&({method:'方法論與風險'})[id])||TITLES[id]||id;
  {const m=PAGE_META[id],h=document.getElementById('phd');if(h){h.hidden=!m||id==='instrument'||id==='calendar';   /* 個股頁、財經日曆自己有標題，頁首說明省下來 */
   if(m){setEl('phd-crumb',m[0]);setEl('phd-t',TITLES[id]||id);setEl('phd-d',m[1]);setHtml('phd-r',`<span class="phd-ts" title="這是你打開這一頁的時間；各項資料的實際日期見各卡片標示">開啟於 ${new Date(Date.now()+8*3600e3).toISOString().slice(11,16)}（台北）</span>`);pgSayDraw(id);}}}
  if(id==='history'&&_state)renderHistory(_state);
  if(id==='perf'&&_state)renderPerf(_state.win_rate||{});
  if(id==='news'){renderMaterialNewsPage();fetchNewsWatch();}
  if(id==='watchlist'){renderWatchlistPage();try{recWatch();}catch(e){}try{wlnLoad();}catch(e){console.error(e);}try{wlxFeedTab(_wlx.tab||'news');}catch(e){}}
  if(id==='instrument')instQuick();
  if(id==='settings'){try{stRender();}catch(e){console.error(e);}}
  if(id==='rank'){try{k6Load();}catch(e){console.error(e);}}   /* 12/28：舊版榜單區塊早已隱藏，不再多抓一份 */
  if(id==='marketoverview'){try{m6Load();icLoad();}catch(e){console.error(e);}}
  if(id==='market'){try{e6Load();}catch(e){console.error(e);}}
  if(id==='signals'){renderSignals();try{s8Load();}catch(e){console.error(e);}}
  /* 12/20 雷達改版：舊版榜單區塊早已隱藏（15a），不再每次進頁就多抓一份 kind=growth（冷啟動時會和 kind=all 搶同一把鎖） */
  if(id==='radar'){try{f7Load();}catch(e){console.error(e);}}
  if(id==='backtest'){try{b7Load();}catch(e){console.error(e);}}
  if(id==='report'){try{r7Load();}catch(e){console.error(e);}}
  if(id==='etf'){try{etfLoad();}catch(e){console.error(e);}}
  if(id==='compare'){try{cpLoadPage();}catch(e){console.error(e);}}
  if(id==='calendar'){try{c7Load();}catch(e){console.error(e);}}
  if(id==='audit')fetchAudit();
  if(id==='health'){fetchHealth();loadJobs();loadDeliveries();}
  if(id==='learning')fetchLearning();
  if(id==='positions'){fetchPositions();try{h8Load();}catch(e){console.error(e);}}
  if(id==='risk')fetchRisk();
  if(id==='risk')try{rk9Load();}catch(e){console.error(e);}
  if(id==='perf')try{p9Load();}catch(e){console.error(e);}
  if(id==='history')try{hi9Draw();}catch(e){console.error(e);}
  if(id==='autopsy')try{au9Load();}catch(e){console.error(e);}
  if(id==='events')try{mfDraw();mfLoad();ev9Load();}catch(e){console.error(e);}
  if(id==='report')rpTab(window._rpKind||'postmarket');
  if(id==='autopsy')fetchAutopsy();
  if(id==='events')fetchEvents();
  if(id==='diag'){fetchOps();fetchDiag();fetchAdminTools();loadNotifyPrefs();}
  if(id==='freshness')pollFreshness(true);
  if(id==='feedback')fbLoadMine();
  if(id==='fbadmin')fbLoadAdmin();
  if(id==='members')loadMembersPage();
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
  window._noQuick=true;
  go('instrument');
  const input=document.getElementById('inst-ticker');
  if(input)input.value=ticker.split('.')[0];
  fetchInstrument();
}

// ★ 修正：2026-09-29——fundamentals.py 的月營收 period 欄位直接照 TWSE OpenAPI
// 原始「資料年月」回傳，格式是民國年YYYMM（例如"11508"＝民國115年8月），不轉換
// 直接印出來使用者看不懂。這裡只在前端顯示時轉成西元 YYYY-MM，不動後端資料。
// Codex #285 第 3 輪：個股研究資料同一網址並行時只送一次（不做快取，只合併同時發出的請求）
const _rsInflight={};
function rsJson(u){const p=_rsInflight[u]||(_rsInflight[u]=(()=>{const ac=new AbortController(),tm=setTimeout(()=>ac.abort(new DOMException('讀取逾時，請稍後重試','TimeoutError')),30000);   // 2026-12-20：後端研究端點已改成最多等約 8 秒（逾時回 pending），前端 30 秒保底即可（原本 125 秒）
    return fetch(u,{cache:'no-store',signal:ac.signal}).then(r=>r.json().then(j=>{if(r.status>=500&&j&&typeof j==='object'&&!Array.isArray(j))j._srv=1;return j;})).finally(()=>{clearTimeout(tm);delete _rsInflight[u];});})());
  return p.then(j=>typeof structuredClone==='function'?structuredClone(j):JSON.parse(JSON.stringify(j)));}   // 每個呼叫端各拿一份，彼此修改不互相影響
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

