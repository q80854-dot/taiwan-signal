// ★ 新增：2026-09-29——使用者回報系統診斷頁「好幾個欄位顯示成[object Object]」。
// 根因：/api/diagnostics 有幾個欄位本身就是巢狀物件（例如 ohlcv_cache、
// macro_backfill、telegram subscribers 統計），前端原本直接把值塞進樣板字串
// `${v}`，JS 對一般物件做字串轉換預設就是 "[object Object]"（陣列則會印成
// 逗號分隔，不算太糟但也不好讀）。這裡依值的型別分開處理：物件攤平成多行
// 「鍵: 值」、陣列用逗號接起來、其餘（字串/布林/數字）照原樣顯示。
function diagValueHtml(v){
  if(v===null||v===undefined) return '—';
  if(Array.isArray(v)) return v.length?safe(v.join('、')):'（無）';
  if(typeof v==='object'){
    const entries=Object.entries(v);
    if(!entries.length) return '（無）';
    return `<div style="text-align:left">${entries.map(([kk,vv])=>
      `<div style="font-size:11px;color:var(--t3)">${safe(kk)}：${safe(Array.isArray(vv)?vv.join('、'):vv)}</div>`
    ).join('')}</div>`;
  }
  return safe(v);
}
/* 12/20 工程審查 D04：風控每日虧損兩個來源的狀態（只有站主的診斷端點有這個欄位） */
const _RK_ST={ok:['兩個來源都可讀','var(--ok)'],partial:['只有一個來源可讀（降級判斷）','var(--warn)'],unavailable:['兩個來源都讀不到：暫停新增訊號','var(--alert)'],calendar_uncertain:['交易日曆無法確認：暫停新增訊號','var(--alert)'],unknown:['讀不到','var(--t3)']};
function diagRiskHtml(r){if(!r)return '';const st=_RK_ST[r.state]||_RK_ST.unknown;
  const src=(r.sources||[]).map(x=>`<div style="font-size:11px;color:var(--t3)">${safe(x.name)}：${x.state==='ok'?'可讀':'讀不到'}${x.updated_at?'（'+safe(x.updated_at)+'）':''}</div>`).join('');
  const SZ={meta:'meta 紀錄',signals:'signals 表',both:'兩邊相同',memory:'本程序記憶體'};
  const days=Object.entries(r.by_day||{}).map(([d,v])=>`<div style="font-size:11px;color:var(--t3)">${safe(d)}：TWD ${Number(v).toLocaleString()}（採用 ${safe(SZ[(r.decision_source||{})[d]]||'—')}）</div>`).join('');
  return `<div class="kv"><span>風控每日虧損來源</span><span style="color:${st[1]}"><div style="text-align:left">${st[0]}${r.exceeded?'・已熔斷'+(r.blocking_day?'（'+safe(r.blocking_day)+'）':''):''}`
    +`<div style="font-size:11px;color:var(--t3)">檢查時間 ${safe(r.checked_at||'—')}（台北）；${safe(r.rule||'')}</div>${src}${days}</div></span></div>`;}
async function fetchDiag(){
  if(!await adGuard(fetchDiag))return;
  if(typeof fetchCrawler==='function')fetchCrawler();      // 12/26：後台登入通過後才讀抓取監控（登入後 adAfter 只重跑 fetchDiag）
  if(typeof fetchEngine==='function')fetchEngine();
  if(typeof fetchSecurity==='function')fetchSecurity();    // 12/26：資安風控面板（同樣在後台登入通過後才讀）
  try{
    const r0=await fetch('/api/diagnostics');if(r0.status===401){adLock('登入已逾時，請重新登入。');return;}
    const d=await r0.json();const rk=d.risk_daily_loss;delete d.risk_daily_loss;
    document.getElementById('diag-body').innerHTML=diagRiskHtml(rk)+Object.entries(d).map(([k,v])=>{
      const isPlain=(v===null||v===undefined||typeof v!=='object');
      const s=String(v);
      const color=isPlain&&s.includes('✅')?'var(--ok)':isPlain&&s.includes('❌')?'var(--alert)':'var(--t1)';
      return `<div class="kv"><span>${k}</span><span style="color:${color}">${diagValueHtml(v)}</span></div>`;
    }).join('');
  }catch(e){document.getElementById('diag-body').innerHTML='<div class="empty">診斷失敗</div>';}
}
// 站主系統工具：狀態readout＋一鍵維運動作
// 2026-12-04 站主維運中心第一階段：只讀，資料來自 /api/admin/ops（不打外部來源）
const _OPS_ST={ok:'正常',warn:'注意',fail:'異常',part:'部分接上',na:'尚未接上',unk:'讀不到'};
// 資料年齡＝伺服器給的 age_s＋這頁收到後經過的時間（不看使用者電腦時鐘，避免時鐘不準把舊資料算成「0 秒前」）
let _opsBusy=false,_opsAgain=false,_opsAt=null,_opsStale='',_opsTick=null,_opsFailed=false,_opsRetry=0;
const _OPS_OLD_SEC=300;
function _opsAgeText(){
  const sum=document.getElementById('ops-sum'),grid=document.getElementById('ops-grid');if(!sum||!_opsAt)return;
  const sec=Math.max(0,Math.round(_opsAt.age+(performance.now()-_opsAt.recv)/1000));
  const age=sec<60?`${sec} 秒前`:`${Math.floor(sec/60)} 分鐘前`;
  const old=sec>=_OPS_OLD_SEC&&!_opsStale&&!_opsFailed;
  if(grid)grid.classList.toggle('ops-old',_opsFailed||!!_opsStale||sec>=_OPS_OLD_SEC);
  sum.dataset.age=`資料時間 ${_opsAt.at}（${age}${old?'，請按重新整理':''}）`;
  sum.textContent=(_opsStale?_opsStale+'　':'')+sum.dataset.age+'　'+(sum.dataset.counts||'');
}
const _opsFoldUser={};
document.addEventListener('click',e=>{const h=e.target.closest('#ops-grid .ops-card h4');if(!h||!window.matchMedia('(max-width:640px)').matches)return;
  const c=h.parentElement,f=c.dataset.fold!=='1';c.dataset.fold=f?'1':'0';_opsFoldUser[c.dataset.t||'']=f;});
/* 12/26：維運中心一組「標題：數值」。原本整張卡共用一個兩欄格線，一個長標題就把所有數值擠成一個字一行。
   改成一列一組：數值用「｜」分成 3 段以上（服務水準目標：狀態｜目前｜期間｜樣本）、標題與數值都長、或數值是一整段話時，
   數值換到標題下方、靠左、一段一行；其餘左右並排。 */
function _opsFact(f){
  const k=String((f&&f[0])??''),v=String((f&&f[1])??''),segs=v.split('｜');
  if(!(segs.length>=3||(k.length>=16&&v.length>=14)||v.length>=60))return `<div class="ops-kv"><dt>${escH(k)}</dt><dd>${escH(v)}</dd></div>`;
  const body=segs.length>=3?`<b class="ops-seg0">${escH(segs[0])}</b>`+segs.slice(1).map(x=>`<span class="ops-seg">${escH(x)}</span>`).join(''):escH(v);
  return `<div class="ops-kv long"><dt>${escH(k)}</dt><dd>${body}</dd></div>`;
}
async function fetchOps(){
  const sum=document.getElementById('ops-sum'),grid=document.getElementById('ops-grid');if(!sum||!grid)return;
  if(_opsBusy){_opsAgain=true;return;}   // 上一次還沒回來：等它回來後再補一次（不並行送出）
  _opsBusy=true;
  try{
    const r=await fetch('/api/admin/ops',{cache:'no-store'});
    if(r.status===401||r.status===403){sum.textContent='登入已逾時，請重新登入。';grid.innerHTML='';_opsAt=null;return;}
    if(!r.ok)throw new Error('http '+r.status);
    const d=await r.json(),c=d.counts||{};
    _opsAt={age:Number(d.age_s)||0,recv:performance.now(),at:String(d.at||'').slice(11)||'—'};
    _opsFailed=false;
    if(d.stale&&_opsRetry<3){_opsRetry++;_opsStale='（新的結果還在計算，先顯示上一份；10 秒後自動再試）';setTimeout(()=>{if(document.getElementById('ops-grid'))fetchOps();},10000);}
    else if(d.stale){_opsStale='（新的結果一直沒算完，下方是上一份；請稍後按重新整理）';}
    else{_opsRetry=0;_opsStale='';}
    sum.dataset.counts=`正常 ${c.ok||0}、注意 ${c.warn||0}、異常 ${c.fail||0}、部分接上 ${c.part||0}、尚未接上 ${c.na||0}`+(c.unk?`、讀不到 ${c.unk}`:'');
    grid.innerHTML=(d.cards||[]).map(k=>{
      const st=String(k.state||'unk').replace(/[^a-z]/g,'');
      const facts=(k.facts||[]).map(_opsFact).join('');
      const fold=(k.title in _opsFoldUser)?_opsFoldUser[k.title]:!(st==='warn'||st==='fail');   // 手機：有事的攤開，其餘只留標題與狀態
      return `<section class="ops-card" data-st="${st}" data-fold="${fold?1:0}" data-t="${escH(k.title||'')}"><h4><span>${escH(k.title||'')}</span><span class="ops-st" data-st="${st}">${_OPS_ST[st]||'讀不到'}</span></h4>`
        +`<div class="ops-scope">${escH(k.scope||'')}</div><dl>${facts}</dl>`
        +(k.note?`<div class="ops-note">${escH(k.note)}</div>`:'')+`</section>`;
    }).join('')+c16OpsCard();
    _opsAgeText();
    if(!_opsTick)_opsTick=setInterval(()=>{if(!document.getElementById('ops-sum')){clearInterval(_opsTick);_opsTick=null;return;}_opsAgeText();},15000);
  }catch(e){
    if(grid.children.length&&_opsAt){_opsFailed=true;_opsStale='重新整理失敗，下方是舊資料：';_opsAgeText();}
    else sum.textContent='維運中心暫時讀不到，稍後再試。';
  }
  finally{_opsBusy=false;if(_opsAgain){_opsAgain=false;fetchOps();}}
}
async function fetchAdminTools(){
  const el=document.getElementById('tools-status');if(!el)return;
  try{
    const r=await fetch('/api/admin/tools',{cache:'no-store'});
    if(r.status===401){el.textContent='登入已逾時，請重新登入。';return;}
    const d=await r.json();
    const m=d.market||{},jobs=(d.jobs||[]).slice().sort((a,b)=>String(a.next||'').localeCompare(String(b.next||''))).slice(0,6);
    el.innerHTML=
      `市場狀態：<b>${escH(m.session_zh||'—')}</b>　｜　記憶體：<b>${d.memory_mb!=null?d.memory_mb+' MB':'—'}</b>　｜　記憶體快取：<b>${d.cache_entries!=null?d.cache_entries+' 筆':'—'}</b><br>`
      +`最後掃描：<b>${d.last_scan?escH(toTaipeiStr(d.last_scan)||d.last_scan):'尚無'}</b>${d.scanning?'　<span style="color:var(--warn)">（掃描進行中）</span>':''}<br>`
      +`接下來的排程：${jobs.length?jobs.map(j=>`${escH(j.id)}＠${escH(j.next||'—')}`).join('、'):'—'}`
      +_memDetail(d);
  }catch(e){el.textContent='狀態載入失敗，稍後再試。';}
}
// 12/09 記憶體明細（改善規劃第 0 步）：占容器上限比例、開機後最高、增加較多的工作／請求、前幾大快取
function _memDetail(d){
  const m=d.memory||{};if(m.rss_mb==null)return '';
  const pct=m.pct!=null?`，占上限 ${m.limit_mb} MB 的 ${m.pct}%`:'（讀不到容器上限）';
  const rec=(d.memory_recent||[]).slice(0,5).map(r=>`${escH(r.at)} ${r.kind==='job'?'排程':'請求'} ${escH(r.name)} +${r.delta_mb} MB`).join('<br>')||'目前沒有單次增加 20 MB 以上的紀錄';
  const cs=(d.memory_caches||[]).slice(0,6).map(c=>`${escH(c.name)}：${c.n} 筆，約 ${c.mb} MB${c.estimated?'（推估）':''}`).join('<br>')||'—';
  return `<details style="margin-top:6px"><summary>記憶體明細：目前 ${m.rss_mb} MB${pct}；開機後最高 ${m.peak_mb!=null?m.peak_mb+' MB（'+escH(m.peak_at||'')+'）':'—'}</summary>`
    +`<div style="margin-top:4px"><b>單次增加較多</b>（多個工作同時跑時會互相疊加，僅供追查）<br>${rec}</div>`
    +`<div style="margin-top:4px"><b>較大的記憶體快取</b><br>${cs}</div></details>`;
}
async function adminTool(action,btn){
  if(btn){btn.disabled=true;var _t=btn.textContent;btn.textContent='執行中…';}
  try{
    const r=await fetch('/api/admin/tools',{method:'POST',headers:TS_H,body:JSON.stringify({action})});
    const j=await r.json().catch(()=>({}));
    if(!r.ok){toast(j.error||'執行失敗');}
    else{toast(j.msg||(j.ok?'完成':'已略過'));fetchAdminTools();}
  }catch(e){toast('執行失敗，請稍後再試');}
  finally{if(btn){btn.disabled=false;btn.textContent=_t;}}
}
// Phase 1 維運：備份還原驗證 / 測試健檢告警
async function opsBackupVerify(btn){
  const el=document.getElementById('ops-out');if(btn){btn.disabled=true;var _t=btn.textContent;btn.textContent='驗證中…';}
  try{
    const r=await fetch('/api/admin/backup/verify',{method:'POST',cache:'no-store',headers:TS_H});
    if(r.status===401){if(el)el.textContent='登入已逾時，請重新登入。';return;}
    const d=await r.json();
    fetchOps();
    if(d.recorded===false)toast('這次驗證結果沒有存進資料庫，維運中心看不到這次結果');
    if(!d.ok){if(el)el.innerHTML='<span style="color:var(--down)">備份還原驗證失敗：'+escH(d.error||'')+'</span>';return;}
    const ok=d.match;
    if(el)el.innerHTML='<b>備份還原驗證</b>：'+(ok?'<span style="color:var(--up)">✓ 可還原、筆數一致</span>':'<span style="color:var(--down)">筆數不一致，請檢查</span>')
      +`　資料庫 ${d.rows_db} 筆／CSV ${d.rows_csv} 筆／還原 ${d.rows_restored} 筆・${d.columns} 欄・${(d.size_bytes/1024).toFixed(0)} KB`;
  }catch(e){if(el)el.textContent='備份還原驗證失敗，請稍後再試。';}
  finally{if(btn){btn.disabled=false;btn.textContent=_t;}}
}
async function loadNotifyPrefs(){
  try{
    const r=await fetch('/api/admin/notify_prefs',{cache:'no-store'});
    if(!r.ok)return;const d=await r.json();
    const g=document.getElementById('np-grade'),dr=document.getElementById('np-dir'),wl=document.getElementById('np-wl');
    if(g)g.value=d.min_grade||'C';if(dr)dr.value=d.direction||'all';if(wl)wl.checked=!!d.watchlist_only;
  }catch(e){}
}
async function saveNotifyPrefs(btn){
  const g=document.getElementById('np-grade'),dr=document.getElementById('np-dir'),wl=document.getElementById('np-wl'),msg=document.getElementById('np-msg');
  if(btn){btn.disabled=true;var _t=btn.textContent;btn.textContent='儲存中…';}
  try{
    const r=await fetch('/api/admin/notify_prefs',{method:'POST',headers:TS_H,body:JSON.stringify({min_grade:g.value,direction:dr.value,watchlist_only:wl.checked})});
    const d=await r.json().catch(()=>({}));
    if(msg)msg.textContent=r.ok&&d.ok?'✓ 已儲存':('儲存失敗：'+esc2(d.error||''));
    if(msg)msg.style.color=r.ok&&d.ok?'var(--up)':'var(--down)';
  }catch(e){if(msg){msg.textContent='儲存失敗，請稍後再試';msg.style.color='var(--down)';}}
  finally{if(btn){btn.disabled=false;btn.textContent=_t;}}
}
async function opsHealthWatch(btn){
  const el=document.getElementById('ops-out');if(btn){btn.disabled=true;var _t=btn.textContent;btn.textContent='健檢中…';}
  try{
    const r=await fetch('/api/admin/health_watch',{method:'POST',cache:'no-store',headers:{'X-TS':'1'}});
    if(r.status===401){if(el)el.textContent='登入已逾時，請重新登入。';return;}
    if(r.status===405||r.status===409){if(el)el.textContent='頁面已更新，請重新整理後再試。';return;}
    const d=await r.json().catch(()=>null);
    if(!r.ok||!d||d.ran!==true||!d.result||!d.result.verdict){if(el)el.textContent='健檢沒有執行完成：'+((d&&d.error)||(d&&d.ran?'檢查過程出錯，詳見伺服器紀錄':'伺服器沒有正常回應'))+'。';return;}
    const res=d.result;
    const v=res.verdict||'—',c={ok:'var(--up)',warn:'var(--warn)',fail:'var(--down)'}[v]||'var(--t2)';
    if(el)el.innerHTML='<b>健檢告警</b>：結果 <span style="color:'+c+'">'+escH(v)+'</span>　異常項 '+(res.fails!=null?res.fails:'—')
      +(res.alerted?'　<span style="color:var(--down)">已發出 Telegram 告警</span>':'　未達告警條件（正常或節流中）')
      +'<div class="mut" style="font-size:11px;margin-top:4px">平時每交易日 09:17／13:17／17:17 自動健檢，異常才通知。</div>';
  }catch(e){if(el)el.textContent='健檢執行失敗，請稍後再試。';}
  finally{if(btn){btn.disabled=false;btn.textContent=_t;}}
}
// ★ 新增：2026-09-29——重大訊息公告（真實 TWSE OpenAPI 資料，見 fundamentals.py
// fetch_material_news_risk_map()）。後端有 6 小時記憶體快取，前端不需要跟
// fetchState() 一樣每 30 秒重抓，改成頁面載入時抓一次＋每 10 分鐘刷新一次即可。
let _materialNews=[],_materialNewsOk=null;
async function fetchMaterialNews(){
  try{
    const d=await(await fetch('/api/material_news',{cache:'no-store'})).json();
    if(d.error)throw new Error(d.error);
    _materialNews=d.items||[];_materialNewsOk=d.ok;
    setEl('news-count-badge',_materialNews.length);
    renderMaterialNewsPreview();
    if(document.getElementById('page-news').classList.contains('on'))renderMaterialNewsPage();
  }catch(e){
    setEl('news-count-badge','—');if(!_materialNews.length)_materialNewsOk=false;
    if(document.getElementById('page-news').classList.contains('on'))renderMaterialNewsPage();
    const el=document.getElementById('news-preview');
    if(el)el.innerHTML='<div class="empty">重大訊息公告載入失敗</div>';
  }
}
function renderMaterialNewsPreview(){
  const el=document.getElementById('news-preview');if(!el)return;
  if(!_materialNews.length){
    el.innerHTML=`<div class="empty"><div class="empty-label">重大訊息</div>${_materialNewsOk===false?'資料源本次抓取失敗（非「已確認無異常」）':'目前無命中風險關鍵字的公告'}</div>`;return;
  }
  el.innerHTML=_materialNews.slice(0,5).map(n=>`
    <div style="padding:13px 20px;border-bottom:1px solid var(--line);display:flex;gap:14px;align-items:flex-start">
      <span style="font-size:10px;color:var(--t3);white-space:nowrap;padding-top:2px">${safe(n.date)}</span>
      <div style="min-width:0"><span style="font-weight:800;color:var(--t1);font-size:12px">${safe(n.name)}${n.code?'（'+safe(n.code)+'）':''}</span>
        <div style="font-size:11.5px;color:var(--t2);margin-top:2px">${safe(n.subject)}</div></div>
    </div>`).join('');
}
/* 官方日期是民國格式（1151224 或 115/12/24）→ 12/24；認不得就照原文 */
const newsMd=d=>{const m=String(d||'').match(/^(?:\d{3,4})[\/-]?(\d{2})[\/-]?(\d{2})$/);return m?m[1]+'/'+m[2]:String(d||'—');};
/* 公告清單：依日期分組（日期在左欄），每則一列。兩份來源的日期格式不同（民國 1151224、西元 2026-12-24），先轉成同一種 */
const newsIso=d=>{const s=String(d||''),m=s.match(/^(1\d{2})[\/-]?(\d{2})[\/-]?(\d{2})$/);return m?`${+m[1]+1911}-${m[2]}-${m[3]}`:ovIso(s);};
const newsHm=t=>{const m=String(t||'').match(/^(\d{1,2}):?(\d{2})(?::?\d{2})?$/);return m?m[1].padStart(2,'0')+':'+m[2]:'';};
function newsRows(L){
  const G=[],by={};L.forEach(n=>{const d=newsIso(n.date)||'';if(!by[d])G.push(by[d]={d,a:[]});by[d].a.push(n);});
  G.sort((a,b)=>a.d<b.d?1:-1);
  return G.map(g=>`<section class="rs-day"><h2>${g.d?`${+g.d.slice(5,7)}/${+g.d.slice(8)}<small>週${x7Wk(g.d)}</small>`:'—'}</h2><div>${g.a.map(n=>`<button type="button" class="nw-it" onclick="goToInstrument('${jsA(escH(n.code||''))}')"><b>${escH(n.name||'')} <small>${escH(n.code||'')}</small></b><em>${n.negative?'<i>留意</i>':''}${escH(n.subject||'')}</em><time>${escH(newsHm(n.time))}</time></button>`).join('')}</div></section>`).join('');
}
var _newsW=null;   /* 自選股公告（/api/news/watch）：null＝還沒讀到 */
function renderMaterialNewsPage(){
  const box=document.getElementById('news-list'),wb=document.getElementById('news-watch');if(!box||!wb)return;
  const W=_newsW,codes=new Set([...(getWatchlist()||[]).map(w=>String(w.code||w.ticker||'').split('.')[0]),...((W&&W.codes)||[])]),k=n=>n.code+'|'+newsIso(n.date)+'|'+n.subject,hit=_materialNews.filter(n=>codes.has(String(n.code))),hk=new Set(hit.map(k)),
    seen=new Set(),mine=[...((W&&W.news)||[]).map(n=>hk.has(k(n))?{...n,negative:true}:n),...hit.map(n=>({...n,negative:true}))].filter(n=>!seen.has(k(n))&&seen.add(k(n))),f=window._newsF||(mine.length?'mine':'all');
  setHtml('news-filter',[['mine','我的自選',W||hit.length?mine.length:''],['all','全市場風險公告',_materialNewsOk==null?'':_materialNews.length]].map(([x,l,c])=>`<button type="button" class="tab${f===x?' on':''}" aria-pressed="${f===x}" onclick="_newsF='${x}';renderMaterialNewsPage()">${l} ${c}</button>`).join(''));
  wb.hidden=f!=='mine';box.hidden=f==='mine';
  wb.innerHTML=mine.length?(W&&W.err?'<div class="x6-fail" role="status"><b>自選股公告這次沒有讀到</b><span>下面只有帶風險用語的公告，可能不完整。</span><button type="button" class="btn sm" onclick="fetchNewsWatch()">重新讀取</button></div>':'')+newsRows(mine):!W?'<div class="empty">載入中…</div>':W.err?failBox('自選股公告暫時讀不到','連線或伺服器這次沒有回應。','fetchNewsWatch()'):!codes.size?v5Empty('還沒有自選股','加入自選股後，這裡會列出它們的最新公告。'):W.source_ok===false?failBox('公告來源暫時讀不到',`無法確認追蹤的 ${codes.size} 檔今天有沒有新公告，恢復後會自動更新。`,'fetchNewsWatch()'):v5Empty('目前沒有新公告',`追蹤的 ${codes.size} 檔都沒有新公告。`);
  box.innerHTML=_materialNews.length?newsRows(_materialNews):_materialNewsOk===false?failBox('重大訊息暫時讀不到','來源這次沒有回應，不代表沒有公告。','fetchMaterialNews()'):_materialNewsOk===true?v5Empty('目前沒有風險公告','近期的上市公司重大訊息都沒有出現列管的風險用語。'):'<div class="empty">載入中…</div>';
  const ds=[...mine,..._materialNews].map(n=>newsIso(n.date)).filter(Boolean).sort(),d=ds[ds.length-1];
  pgSay('news',d?`最新公告 ${ovWd(d)}${[W&&!W.err?`你的自選股 <b>${mine.length}</b> 則`:'',_materialNewsOk==null?'':`全市場帶風險用語的 <b>${_materialNews.length}</b> 則`].filter(Boolean).map((x,i)=>(i?'，':'：')+x).join('')}。`:'');
  setEl('news-source-note','「留意」是標題出現風險用語的公告，例如下市、重大虧損、起訴。全市場風險公告只涵蓋上市公司（證交所公開資料）；自選股另含上櫃公司（櫃買中心）。每 10 到 15 分鐘更新。'+(_materialNewsOk===false?'本次抓取失敗，以下可能不是最新。':''));
}

let _btTicker=null;
async function runBacktest(){
  const raw=document.getElementById('bt-ticker').value.trim();
  if(!raw){toast('請輸入股票代號');return;}
  const ticker=encodeURIComponent(raw.replace(/[０-９]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248)));   /* 不自己補 .TW：伺服器會判斷上市／上櫃（SWE #8） */
  _btTicker=ticker;
  document.getElementById('bt-result').innerHTML='<div class="empty">回測中（約10秒）…</div>';
  try{
    const d=await(await fetch('/api/backtest/'+ticker)).json();
    if(d.error){document.getElementById('bt-result').innerHTML=`<div class="empty">${esc2(d.error)}</div>`;return;}
    const bd=d.by_direction||{};
    const dirRow=(label,s)=>s&&s.n_trades?`<div class="kv"><span>${label}（${s.n_trades} 筆）</span><span>勝率 ${s.win_rate}%　損益 ${(s.total_pnl_twd||0).toLocaleString()} TWD</span></div>`:'';
    const trades=(d.trades||[]);
    const tradesRows=trades.length?trades.map(t=>`
      <tr><td><span class="tag ${t.direction==='buy'?'green':'red'}">${t.direction==='buy'?'多':'空'}</span></td>
        <td>${safeN(t.entry,2)}</td><td>${safeN(t.close,2)}</td>
        <td>${t.result==='tp1'?'<span class="tag green">目標 1</span>':t.result==='tp2'?'<span class="tag green">目標 2</span>':t.result==='sl'?'<span class="tag red">SL</span>':`<span class="tag blue">${safe(t.result)}</span>`}</td>
        <td>${safe(t.shares)}</td><td>${safe(t.hold_days,'—')}</td>
        <td style="color:${clr(t.pnl_twd)}">${(t.pnl_twd||0)>=0?'+':''}${(t.pnl_twd||0).toLocaleString()}</td></tr>`).join('')
      :'<tr><td colspan="7" style="text-align:center;padding:20px;color:var(--t3)">尚無交易記錄</td></tr>';
    document.getElementById('bt-result').innerHTML=`
      <div class="sec-label" style="margin-top:0"><div class="bar"></div><div class="tx">${ticker} 回測結果</div></div>
      <div class="hero-row" style="grid-template-columns:repeat(4,1fr)">
          <div class="kpi" style="border-left:none"><div class="kpi-label">總交易</div><div class="kpi-val">${d.n_trades}</div></div>
          <div class="kpi"><div class="kpi-label">勝率</div><div class="kpi-val">${d.win_rate}%</div><div class="kpi-sub">${d.n_wins}勝/${d.n_losses}負</div></div>
          <div class="kpi"><div class="kpi-label">總損益</div><div class="kpi-val" style="color:${d.total_pnl_twd>=0?'var(--up)':'var(--down)'}">${(d.total_pnl_twd||0).toLocaleString()}</div><div class="kpi-sub">TWD</div></div>
          <div class="kpi"><div class="kpi-label">報酬率</div><div class="kpi-val" style="color:${d.return_pct>=0?'var(--up)':'var(--down)'}">${d.return_pct}%</div></div>
          <div class="kpi" style="border-left:none"><div class="kpi-label">年化報酬</div><div class="kpi-val">${(d.undefined_metrics||[]).includes('annual_return')?'—':safe(d.annual_return,'—')+'%'}</div></div>
          <div class="kpi"><div class="kpi-label">夏普值</div><div class="kpi-val">${(d.undefined_metrics||[]).includes('sharpe')?'—':safe(d.sharpe,'—')}<span style="font-size:11px;color:var(--t3);margin-left:4px">${safe(d.grade,'')}</span></div></div>
          <div class="kpi"><div class="kpi-label">最大回撤</div><div class="kpi-val">${d.max_drawdown}%<span style="font-size:11px;color:var(--t3);margin-left:4px">${safe(d.dd_grade,'')}</span></div></div>
          <div class="kpi"><div class="kpi-label">Calmar</div><div class="kpi-val">${(d.undefined_metrics||[]).includes('calmar')?'—':safe(d.calmar,'—')}</div></div>
      </div>
      <div class="grid2" style="margin-top:2px">
        <div class="panel"><div class="panel-head"><div class="bar"></div><span class="panel-title">分方向表現</span></div>
          <div class="panel-body">${dirRow('做多',bd.buy)||'<div class="kv"><span>做多</span><span style="color:var(--t3)">無交易</span></div>'}${dirRow('做空',bd.sell)||'<div class="kv"><span>做空</span><span style="color:var(--t3)">無交易</span></div>'}
            <div class="kv"><span>平均持有</span><span>${d.avg_hold_days} 天</span></div>
            <div class="kv"><span>最大連續虧損</span><span>${safe(d.max_consec_loss,'—')} 筆</span></div>
          </div>
        </div>
        <div class="panel"><div class="panel-head"><div class="bar"></div><span class="panel-title">樣本外測試（Walk-Forward）</span></div>
          <div class="panel-body" id="wf-body">
            <button class="btn" onclick="runWalkForward()">執行樣本外測試</button>
            <div style="font-size:10.5px;color:var(--t3);margin-top:8px">用「訓練期找參數、測試期驗證」的方式重跑，避免用同一段資料既調參又評分（look-ahead 偏誤）。</div>
          </div>
        </div>
      </div>
      <div class="note-box" style="margin-top:2px">此回測已計入台股手續費、交易稅與部位規模；<b>但目前不含大盤基準比較、不追蹤每筆進出場日期</b>（下面交易明細只有進出場價與結果，沒有日期），這兩項是既有規劃書提到、但這個系統目前還沒做的部分。歷史回測不代表未來績效。<br>${esc2(typeof b7Basis==='function'?b7Basis(d.metrics_basis):'')}</div>
      <div class="sec-label"><div class="bar"></div><div class="tx">交易明細（最近 ${trades.length} 筆）</div></div>
      <div class="panel card"><div style="overflow-x:auto"><table class="tbl">
        <thead><tr><th>方向</th><th>進場價</th><th>出場價</th><th>結果</th><th>股數</th><th>持有天數</th><th>損益(TWD)</th></tr></thead>
        <tbody>${tradesRows}</tbody>
      </table></div></div>`;
  }catch(e){document.getElementById('bt-result').innerHTML=`<div class="empty">${esc2(e.message)}</div>`;}
}
async function runWalkForward(){
  if(!_btTicker)return;
  const el=document.getElementById('wf-body');if(!el)return;
  el.innerHTML='<div class="empty">樣本外測試中…</div>';
  try{
    const d=await(await fetch('/api/backtest/'+_btTicker+'/walkforward')).json();
    if(d.error){el.innerHTML=`<div class="empty">${esc2(d.error)}</div>`;return;}
    // 2026-12-24 第一批：勝率只算已成交平倉的交易（期末估值不進分母）；沒有已平倉交易顯示「—」。舊結果沒有新欄位時照舊顯示。
    const pct=v=>(v===null||v===undefined||!isFinite(v))?'—':`${v}%`;
    const isNew=!!d.wf_metrics_version;
    const windows=(d.window_results||[]).map(w=>{
      const nc=(w.n_closed!=null)?w.n_closed:w.n_trades;
      const wr=isNew?pct(w.closed_win_rate):pct(w.win_rate);
      const val=(w.n_valued>0)?`（另 ${w.n_valued} 筆期末估值）`:'';
      return `<div class="kv"><span>第 ${w.window} 期（訓練後測試）</span><span>已平倉 ${nc} 筆${val}　勝率 ${wr}　${(w.total_pnl||0)>=0?'+':''}${(w.total_pnl||0).toLocaleString()} TWD</span></div>`;}).join('');
    const nClosed=(d.n_filled_trades!=null)?d.n_filled_trades:d.total_trades;
    el.innerHTML=isNew?`
      <div class="kv"><span>整體樣本外勝率</span><span>${pct(d.net_win_rate)}（已平倉 ${nClosed} 筆${d.n_terminal_valued?`，另 ${d.n_terminal_valued} 筆期末估值不計`:''}）</span></div>
      <div class="kv"><span>活躍窗通過率</span><span>${pct(d.active_window_pass_rate)}（${d.n_active_windows||0}／${d.n_windows} 期有已平倉交易，其中勝率 ≥50% 的比例）</span></div>
      ${windows}
      <div style="font-size:10.5px;color:var(--t3);margin-top:8px">訓練期 ${d.train_bars} 根K棒、測試期 ${d.test_bars} 根K棒，逐期往前滾動。勝率＝扣費後淨損益為正的已平倉交易占比。舊指標「穩定度」${pct(d.stability)}（全部視窗為分母、含期末估值）。</div>`:`
      <div class="kv"><span>整體樣本外勝率</span><span>${pct(d.overall_win_rate)}（${d.total_trades} 筆）</span></div>
      <div class="kv"><span>穩定度</span><span>${pct(d.stability)}（${d.n_windows} 期中勝率 ≥50% 的比例）</span></div>
      ${windows}
      <div style="font-size:10.5px;color:var(--t3);margin-top:8px">訓練期 ${d.train_bars} 根K棒、測試期 ${d.test_bars} 根K棒，逐期往前滾動。舊版結果：勝率含期末估值。</div>`;
  }catch(e){el.innerHTML=`<div class="empty">${esc2(e.message)}</div>`;}
}

// Render
function renderAll(d){
  renderIndex(d.market_overview?.index||{});renderKPIs(d);
  renderMast(d);try{renderV3Overview(d);}catch(e){console.warn(e)}renderLatestSignals(d.active_signals||[]);renderSignals();renderMarketSummary(d.market_overview||{});
  renderSidebar(d);document.getElementById('version').textContent='v'+(d.version||'1.0.0');
  updateFreshBadge(d.market_overview?.fetched_at,d);
  try{mkbDraw(d);}catch(e){console.warn(e)}
  const sh=(d.scan_history||[])[0];if(sh)setEl('scan-dur-side','上次掃描 '+(sh.scan_date||'')+'　耗時 '+(sh.duration_min!=null?Number(sh.duration_min).toFixed(1)+' 分':'—'));
}

// ★ 修正：2026-09-26（稽核發現）——原本這裡用同一個「是不是 fugle 或
// twse_official」的條件套用在全部 7 個指標上，判斷是否顯示「備援來源」。
// 但 VIX/DXY/S&P500/黃金/比特幣本來就只可能來自國際資料源（yfinance/
// coingecko），從來沒有機會、也不應該去用 fugle/twse_official，結果這幾個
// 指標無論抓取正常與否都被永久標成「備援來源」，等於這個警示標籤對這 5 個
// 指標完全沒有鑑別度、只會誤導使用者以為它們一直在用降級來源。改成每個
// 指標各自定義「正常（非備援）來源」清單，只有真的落到清單以外的來源
// （例如 twii 從 fugle/twse_official 降到 yfinance_*，或 tpex 從
// tpex_official_cffi 降到 yfinance_^TWOII_approx）才標「備援來源」。
const IDX_PRIMARY_SOURCES={
  twii:['fugle','twse_official'],
  tpex:['tpex_official_cffi','tpex_openapi'],
  vix:['yfinance'],
  sp500:['yfinance'],
  dxy:['yfinance'],
  gold:['yfinance_GC=F'],
  btc:['coingecko','yfinance'],
};
function renderIndex(idx){
  [['twii','twii-val','twii-chg'],['tpex','tpex-val','tpex-chg'],['vix','vix-val','vix-chg'],['sp500','sp500-val','sp500-chg'],['dxy','dxy-val','dxy-chg'],['gold','gold-val','gold-chg'],['btc','btc-val','btc-chg']].forEach(([key,valId,chgId])=>{
    const d=idx[key]||{};const p=d.price;
    setEl(valId,p?parseFloat(p).toLocaleString('zh-TW',{maximumFractionDigits:2}):'—');
    if(chgId){const el=document.getElementById(chgId);if(el&&!p){el.textContent='—';el.style.color='var(--t3)';}else if(el&&d.chg!==undefined&&d.chg!==null){el.textContent=chgStr(d.chg);el.style.color=clr(d.chg);}else if(el){el.textContent='—';el.style.color='var(--t3)';}}
    // ★ 新增：2026-09-19——每個指數實際上有多個資料來源（富果/TWSE官方/yfinance
    // 各期間 fallback，見 data_fetcher.py），來源字串本身早就存在後端回傳的
    // json裡（d.source），但前端從來沒有顯示過，使用者完全看不出眼前這個數字
    // 是主要來源正常抓到、還是已經 fallback 到備援來源、甚至是抓取失敗的預設值
    // （source==="error"）。這裡在數值下方補一行小字標示，抓取失敗時額外標紅。
    const chipEl=document.getElementById(valId)?.closest('.ticker-item');
    if(chipEl){
      let srcEl=chipEl.querySelector('.idx-src');
      const isErr=d.source==='error'||!p;
      const primaries=IDX_PRIMARY_SOURCES[key]||[];
      if(isErr||( d.source && !primaries.includes(d.source))){
        if(!srcEl){srcEl=document.createElement('div');srcEl.className='idx-src';chipEl.appendChild(srcEl);}
        srcEl.className='idx-src'+(isErr?' err':'');
        srcEl.textContent=isErr?'來源異常':'備援來源';
      }else if(srcEl){srcEl.remove();}
    }
  });
  // 外資資料抓不到時不再顯示「買超0億」（看起來像真的是 0）
  const fnRaw=_state?.market_overview?.foreign?.net_buy_twd;const fnOk=typeof fnRaw==='number'&&isFinite(fnRaw);const fn=fnOk?fnRaw:0;
  setEl('foreign-val',fnOk?(fn>=0?'買超':'賣超')+Math.abs(fn/1e8).toFixed(fn!==0&&Math.abs(fn)<1e9?1:0)+'億':'—');
  setColor('foreign-val',!fnOk?'var(--t3)':fn>=0?'var(--up)':'var(--down)');
  const fd=String(_state?.market_overview?.foreign?.date||'');
  setEl('foreign-date',fd.length===8?fd.slice(4,6)+'/'+fd.slice(6)+' 外資及陸資':'資料日期未知');
}

function renderKPIs(d){
  const sys=d.system_status||{};const wr=d.win_rate||{};
  // 大盤資料異常時後端回 env_score=null：顯示「—」，不再拿情緒分數或 50 頂替
  const envNA0=('env_score' in sys)&&sys.env_score==null;const env=envNA0?null:(sys.env_score??d.sentiment_score??null);const envNA=envNA0||env==null;
  setEl('env-score',envNA?'—':safeN(env,0));setEl('env-status',safe(sys.env_status||'—'));
  setColor('env-score',envNA?'var(--t3)':env>=70?'var(--up)':env>=40?'var(--warn)':'var(--alert)');
  {const eb=document.getElementById('env-bar');if(eb){eb.style.width=envNA?'0%':Math.max(0,Math.min(100,Number(env)||0))+'%';eb.style.background=envNA?'var(--t3)':env>=70?'var(--up)':env>=40?'var(--warn)':'var(--alert)';}}
  setEl('sentiment-score',safeN(d.sentiment_score,0));setEl('sentiment-zh',safe(d.sentiment_zh));
  setEl('signal-count',safe(d.signal_count,0));setEl('sig-count-badge',safe(d.signal_count,0));
  // ★ 修正：2026-09-29——使用者回報「已經0勝4負，勝率卻顯示—%」。根因：
  // `wrPct?...: '—%'` 用真假值判斷要不要顯示百分比，但 JS 裡 0 是 falsy，
  // 0.0% 的合法勝率（真的有已平倉交易、只是全輸）跟「根本還沒有任何已平倉
  // 交易、算不出勝率」这兩種情況被這個判斷式混為一談，全部顯示「—%」。
  // 改成看 wr.closed（已平倉筆數）有沒有資料來決定，不是看勝率數值本身
  // 是不是 0。
  const wrPct=v5Num(wr.win_rate); const hasClosedTrades=(wr.closed||0)>0&&wrPct!=null;   /* 2026-12-06：有結案但勝率缺值時顯示「—」，不當 0% */
  setEl('win-rate',hasClosedTrades?safeN(wrPct,1)+'%':'—');
  setColor('win-rate',hasClosedTrades?clr(wrPct-50):'var(--t1)');
  setEl('wr-sub',wr.wins!==undefined?`${wr.wins}勝/${wr.losses}負`:'尚無記錄');
  setEl('scan-count',safe(d.scan_count,0));
  const scanHM=toTaipeiHM(d.last_scan_time);
  setEl('last-scan-top',scanHM?'最後：'+scanHM+'（'+ageLabel(ageMinutes(d.last_scan_time))+'）':'尚未掃描');
}

// ★ 新增：2026-09-29——scanner.py 早就有幫每筆訊號標「獲利品質(quality_check)」
// 跟「重大訊息(news_check)」三態（checked/not_covered/unavailable，見
// scanner.py 加減分邏輯段落的說明），但前端從未渲染出來，使用者只能靠加減分
// 有沒有動猜，看不出這檔到底「查過確認乾淨」還是「本來就沒查」。這裡統一用
// 一個 helper 把三態轉成清楚的中文徽章。
function qnBadge(v,label){
  const map={checked:['已查·正常','var(--ok)'],not_covered:['未涵蓋','var(--t3)'],not_applicable:['不適用','var(--t3)'],unavailable:['資料異常','var(--warn)']};
  const [tx,c]=map[v]||['—','var(--t3)'];
  return `<span style="color:${c}">${label} ${tx}</span>`;
}

const GRADE_ZH={A:'甲',B:'乙',C:'丙'};
function sealHtml(s){const g=s.grade||'C';return `<div class="seal ${s.direction==='buy'?'':'sell'} g${g}" title="評分 ${s.score||0}"><b>${s.score||0}</b><i>${GRADE_ZH[g]||g}</i></div>`;}
function chaseHtml(s){
  if(!s.chase_level)return '';
  const lv=s.chase_level,zh={low:'低',mid:'中',high:'高'}[lv];
  const bits=[];
  if(s.ext_atr!==undefined&&s.ext_atr!==null)bits.push('離20日線 '+safeN(s.ext_atr,1)+' ATR');
  if(s.sl_atr!==undefined&&s.sl_atr!==null)bits.push('停損 '+safeN(s.sl_atr,1)+' ATR');
  return `<div class="chase ${lv}"><span class="k">追高風險</span><span class="m"><u></u><u></u><u></u></span><span class="tx ${lv}">${zh}</span><span style="color:var(--t3)">${bits.join('　')}</span></div>`;
}

// 2026-12-26 手機版：系統工具頁原本六大塊直排，手機上約 40 個畫面長。改成「分區切換」（一次只看一區）、
// 區塊可收合（先看結論與要處理的事，其餘點開再看）、長說明收到「說明」按鈕裡。桌機版面不變。
const _DG_MQ=window.matchMedia('(max-width:760px)');
const _DG_KEY='ts_dg_view';
function dgNavInit(){const nav=document.getElementById('dg-nav'),pg=document.getElementById('page-diag');if(!nav||!pg||nav.dataset.ready)return;
  const secs=[];pg.querySelectorAll('[data-dg]').forEach(e=>{if(!secs.some(x=>x.k===e.dataset.dg))secs.push({k:e.dataset.dg,n:e.dataset.dgn||e.dataset.dg});});
  if(secs.length<2)return;
  nav.innerHTML=secs.map(x=>`<button type="button" data-dgv="${escH(x.k)}" aria-pressed="false">${escH(x.n)}<i class="dg-badge" data-for="${escH(x.k)}" hidden></i></button>`).join('');
  nav.dataset.ready='1';
  let v='';try{v=localStorage.getItem(_DG_KEY)||'';}catch(e){}
  dgView(secs.some(x=>x.k===v)?v:secs[0].k,true);}
function dgView(k,quiet){const pg=document.getElementById('page-diag');if(!pg)return;pg.dataset.dgv=k;
  document.querySelectorAll('#dg-nav button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.dgv===k)));
  if(quiet)return;
  try{localStorage.setItem(_DG_KEY,k);}catch(e){}
  if(_DG_MQ.matches){const sc=pg.closest('.content');if(sc)sc.scrollTop=0;}}
// 分區按鈕上的小標記：n＝件數（0 或空＝不顯示），lv＝alert／warn
function dgBadge(k,n,lv){const b=document.querySelector(`#dg-nav .dg-badge[data-for="${k}"]`);if(!b)return;
  if(!n){b.hidden=true;b.textContent='';return;}b.hidden=false;b.textContent=String(n);b.dataset.lv=lv||'warn';}
function _dgFoldSet(box,fold){box.dataset.fold=fold?'1':'0';const h=box.querySelector(':scope>header h3,:scope>h3');if(h)h.setAttribute('aria-expanded',String(!fold));}
function dgFoldInit(){document.querySelectorAll('#page-diag .crw-box,#page-diag .sec-box').forEach(box=>{
    const h=box.querySelector(':scope>header h3,:scope>h3');if(!h)return;
    if(!_DG_MQ.matches){delete box.dataset.fold;h.removeAttribute('role');h.removeAttribute('tabindex');h.removeAttribute('aria-expanded');return;}
    if(box.dataset.fold==null){h.setAttribute('role','button');h.tabIndex=0;_dgFoldSet(box,box.hasAttribute('data-fold0'));}
    if(!box.querySelector(':scope .dg-hbtn')&&box.querySelector(':scope>.crw-help,:scope>.sec-help,:scope>.crw-key')){
      const b=document.createElement('button');b.type='button';b.className='dg-hbtn';b.textContent='說明';b.setAttribute('aria-expanded','false');
      (box.querySelector(':scope>header')||h).appendChild(b);}});
  const d=document.getElementById('crw-introd');if(d&&d.dataset.mq!==String(_DG_MQ.matches)){d.dataset.mq=String(_DG_MQ.matches);d.open=!_DG_MQ.matches;}}
function dgOpen(box){if(box&&box.dataset.fold==='1')_dgFoldSet(box,false);}
document.addEventListener('click',e=>{
  const nb=e.target.closest('#dg-nav button[data-dgv]');if(nb){dgView(nb.dataset.dgv);return;}
  const hb=e.target.closest('#page-diag .dg-hbtn');
  if(hb){const box=hb.closest('.crw-box,.sec-box');const on=box.dataset.help!=='1';box.dataset.help=on?'1':'0';hb.setAttribute('aria-expanded',String(on));if(on)dgOpen(box);e.stopPropagation();return;}
  const h=e.target.closest('#page-diag .crw-box>header h3,#page-diag .sec-box>h3');
  if(h&&_DG_MQ.matches&&h.getAttribute('role')==='button'){const box=h.closest('.crw-box,.sec-box');_dgFoldSet(box,box.dataset.fold!=='1');}
});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;
  const h=e.target.closest&&e.target.closest('#page-diag h3[role="button"]');
  if(h&&_DG_MQ.matches){e.preventDefault();const box=h.closest('.crw-box,.sec-box');_dgFoldSet(box,box.dataset.fold!=='1');}});
try{_DG_MQ.addEventListener('change',dgFoldInit);}catch(e){}
dgNavInit();dgFoldInit();

