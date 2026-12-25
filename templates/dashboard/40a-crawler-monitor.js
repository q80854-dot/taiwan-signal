// 2026-12-25 資料抓取監控（站主，系統工具頁）：/api/admin/crawler。只顯示伺服器給的事實，缺的顯示「—」；文字一律 escH。
const _CRW_ST={ok:'正常',late:'落後',unknown:'未知',abnormal:'日期異常',stale:'只拿到舊日期',empty:'尚未公布',blocked:'被站方驗證擋下',bad:'內容不對',error:'失敗',invalid:'校驗不通過'};
const _CRW_CK={pass:'通過',warn:'需留意',fail:'不通過',skip:'未檢查'};
const _CRW_HOST={ok:'正常',warn:'留意',down:'中斷',limited:'額度已滿',unknown:'未知'};
const _CRW_CAD={daily:'每日',intraday:'盤中',monthly:'每月',quarterly:'每季',weekly:'每週',yearly:'每年',event:'有事件時'};
const _CRW_LV={high:'優先處理',mid:'留意',low:'觀察中'};
let _crwBusy=false,_crwOpen=new Set(),_crwLast=null,_crwF='all',_crwRetry=0;
function _crwTime(t){if(!t)return '—';const d=new Date(Number(t)*1000);if(isNaN(d))return '—';
  return d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}
function _crwAgo(t){if(!t)return '';const s=Date.now()/1000-Number(t);if(!(s>=0))return '';
  return s<90?'剛剛':s<3600?Math.round(s/60)+' 分鐘前':s<86400?Math.round(s/3600)+' 小時前':Math.round(s/86400)+' 天前';}
function _crwSt(st,label){const k=String(st||'unknown').replace(/[^a-z]/g,'');return `<span class="crw-st" data-st="${k}">${escH(label||_CRW_ST[k]||_CRW_CK[k]||'未知')}</span>`;}
function _crwState(i){const last=i.last||{};return i.status||(last.status?(last.status==='ok'?'ok':last.status):'unknown');}
function _crwIssue(i){const st=_crwState(i);return ['late','abnormal','blocked','bad','error','invalid','stale'].includes(st)||i.check_status==='fail'||i.check_status==='warn';}
function _crwRank(i){const st=_crwState(i);
  if(i.check_status==='fail'||['abnormal','blocked','bad','error','invalid'].includes(st))return 0;
  if(_crwIssue(i))return 1;if(!i.independent_backup)return 2;return 3;}
function _crwPass(i){return _crwF==='all'||(_crwF==='issue'&&_crwIssue(i))||(_crwF==='check'&&(i.check_status==='fail'||i.check_status==='warn'))
  ||(_crwF==='single'&&!i.independent_backup)||(_crwF==='backup'&&i.using_backup);}
function _crwRow(i){
  const last=i.last||{},lok=i.last_ok||{},st=_crwState(i),open=_crwOpen.has(i.key);
  const ck=(i.checks||[]).filter(c=>c.status!=='skip'),nck=ck.length,npass=ck.filter(c=>c.status==='pass').length;
  const tags=[];
  if(i.using_backup)tags.push('<span class="crw-tag" data-k="backup">用備援中</span>');
  tags.push(i.independent_backup?'<span class="crw-tag">有獨立備援</span>':'<span class="crw-tag" data-k="single">單一來源</span>');
  if((i.candidates||[]).length&&!i.independent_backup)tags.push('<span class="crw-tag">有候選來源</span>');
  return `<tr class="crw-row" tabindex="0" data-k="${escH(i.key)}" aria-expanded="${open}">`
    +`<td data-l="資料"><b>${escH(i.name)}</b><small>${escH(i.use||'')}${i.use?'・':''}${escH(_CRW_CAD[i.cadence]||'')}</small></td>`
    +`<td data-l="資料日期">${escH(i.date||'—')}<small>應有 ${escH(i.expected||'—')}${i.publish?'・約 '+escH(i.publish)+' 公布':''}</small></td>`
    +`<td data-l="新鮮度">${i.status?_crwSt(i.status,i.status_zh):_crwSt('skip','不適用')}${i.status?'':'<small>沒有每日應有日期</small>'}</td>`
    +`<td data-l="校驗">${i.check_status?_crwSt(i.check_status,_CRW_CK[i.check_status]):_crwSt('skip','未檢查')}<small>${nck?npass+'／'+nck+' 項通過':'這項還沒有校驗規則'}</small></td>`
    +`<td data-l="最近一次">${last.source?escH(last.source):'—'}<small>${last.status?escH(_CRW_ST[last.status]||last.status)+'・'+_crwAgo(last.at):'本次開機後還沒抓過'}</small></td>`
    +`<td data-l="最後成功">${lok.at?_crwTime(lok.at):'—'}<small>${lok.source?escH(lok.source)+(lok.as_of?'・資料 '+escH(lok.as_of):''):'本次開機後還沒成功過'}</small></td>`
    +`<td data-l="備援"><span>${tags.join('')}</span></td></tr>`+(open?_crwMore(i):'');
}
function _crwMore(i){
  const w=window.matchMedia('(max-width:640px)').matches?0:((document.querySelector('.crw-tbl-wrap')||{}).clientWidth||0);
  const src=(i.sources||[]).map((s,n)=>`<li><b>${n===0?'主來源':'備援 '+n}</b>　${escH(s.name)}${s.tier==='third'?'（第三方）':'（官方）'}`
    +`<span class="mut">${s.host_state?'連線'+escH(_CRW_HOST[s.host_state]||s.host_state)+(s.host_rate!=null?'・近期成功率 '+escH(s.host_rate)+'%':''):'本次開機後還沒連過'}`
    +(s.host_err?'・'+escH(s.host_err):'')+(s.note?'　'+escH(s.note):'')+'</span></li>').join('');
  const ck=(i.checks||[]).map(c=>`<li>${_crwSt(c.status,_CRW_CK[c.status])}　${escH(c.check)}<span class="mut">${escH(c.detail||'')}</span></li>`).join('');
  const rk=((i.ranking||{}).rows||[]).filter(r=>r.stats).map(r=>`<li>${escH(r.name)}　<b>${escH(r.stats.score)}</b> 分<span class="mut">近 ${r.stats.n} 次：成功 ${Math.round(r.stats.success*100)}%、拿到應有日期 ${Math.round(r.stats.fresh*100)}%${r.stats.p50_ms!=null?'、中位耗時 '+(r.stats.p50_ms/1000).toFixed(1)+' 秒':''}</span></li>`).join('');
  const lrn=i.learned||{},sug=[(i.ranking||{}).suggest,lrn.suggest].filter(Boolean);
  const learn=lrn.days?`<li>通常 ${escH(lrn.p10)}～${escH(lrn.p90)} 到齊，中位 ${escH(lrn.p50)}<span class="mut">近 ${lrn.days} 個交易日實測${i.publish?'；程式設定 '+escH(i.publish):''}</span></li>`
    :`<li class="mut">${i.publish?'還在累積（每天到齊時記一次，滿 5 天才提出建議）；程式設定 '+escH(i.publish):'這項沒有固定公布時間'}</li>`;
  const cand=(i.candidates||[]).map(c=>`<li>${escH(c)}</li>`).join('');
  return `<tr class="crw-more"><td colspan="7"><div class="crw-det" style="${w?'position:sticky;left:12px;max-width:'+(w-26)+'px':''}">`
    +`<section><h5>來源（依抓取順序）</h5><ul>${src||'<li class="mut">—</li>'}</ul></section>`
    +`<section><h5>校驗明細</h5><ul>${ck||'<li class="mut">這項目前沒有校驗規則，或記憶體內還沒有資料</li>'}</ul></section>`
    +`<section><h5>學習</h5><ul>${learn}${rk}${sug.map(x=>`<li><b>建議</b>　${escH(x)}<span class="mut">待站主核准，不會自動套用</span></li>`).join('')}</ul></section>`
    +`<section class="crw-wide"><h5>抓不到時</h5><ul><li>${escH(i.on_fail||'—')}${i.last&&i.last.err?`<span class="mut">最近錯誤：${escH(i.last.err)}</span>`:''}</li>`
    +(cand?`</ul><h5 style="margin-top:8px">已查證、可接上的合法第二來源（尚未接上）</h5><ul>${cand}`:'')+`</ul></section></div></td></tr>`;
}
function _crwRender(){
  const tb=document.querySelector('#crw-tbl tbody');if(!tb||!_crwLast)return;
  const all=(_crwLast.items||[]).slice().sort((a,b)=>_crwRank(a)-_crwRank(b));
  const rows=all.filter(_crwPass);
  tb.innerHTML=rows.length?rows.map(_crwRow).join(''):'<tr class="crw-empty"><td colspan="7">這個篩選條件下沒有資料項目</td></tr>';
  const cnt={all:all.length,issue:all.filter(_crwIssue).length,check:all.filter(i=>i.check_status==='fail'||i.check_status==='warn').length,
    single:all.filter(i=>!i.independent_backup).length,backup:all.filter(i=>i.using_backup).length};
  document.querySelectorAll('#crw-panel .crw-chip').forEach(b=>{const f=b.dataset.f;b.setAttribute('aria-pressed',String(f===_crwF));
    b.innerHTML=escH(b.textContent.replace(/\s*\d+$/,''))+`<b>${cnt[f]}</b>`;});
}
function _crwList(el,arr,fn,empty){if(!el)return;el.innerHTML=arr&&arr.length?arr.map(fn).join(''):`<li class="mut">${empty}</li>`;}
async function fetchCrawler(manual){
  const kpi=document.getElementById('crw-kpi');if(!kpi||_crwBusy)return;
  _crwBusy=true;if(manual)_crwRetry=0;
  try{
    const r=await fetch('/api/admin/crawler',{cache:'no-store'});
    if(r.status===401||r.status===403){kpi.textContent='登入已逾時或沒有站主權限，請重新登入。';return;}
    if(r.status===503){const j=await r.json().catch(()=>({}));
      if(j.pending&&_crwRetry<3){_crwRetry++;kpi.textContent='資料整理中，10 秒後自動再試…';setTimeout(()=>{if(document.getElementById('crw-kpi'))fetchCrawler();},10000);return;}}
    if(!r.ok)throw new Error('http '+r.status);
    const d=await r.json(),s=d.summary||{};_crwRetry=0;
    const k=(v,l,hot,unit)=>`<div class="crw-k" data-hot="${hot||''}"><b>${v==null?'—':escH(v)}${unit?'<small>'+unit+'</small>':''}</b><span>${l}</span></div>`;
    const issues=(d.items||[]).filter(_crwIssue).length;
    kpi.innerHTML=k(s.items,'監控項目','',' 項')
      +k(issues,'有問題',issues?'warn':'ok',' 項')
      +k(s.checked?`${s.checked-(s.check_fail||0)-(s.check_warn||0)}/${s.checked}`:null,'校驗通過',s.check_fail?'fail':s.check_warn?'warn':s.checked?'ok':'')
      +k(s.using_backup,'用備援中',s.using_backup?'warn':'',' 項')
      +k(s.single_source,'單一來源',s.single_source?'warn':'',' 項')
      +k((d.improvements||[]).length,'改善建議',(d.improvements||[]).some(x=>x.level==='high')?'fail':(d.improvements||[]).length?'warn':'',' 則')
      +k(s.inflight,'處理中','',' 個')
      +k(s.memory_kb,'紀錄占用記憶體','',' KB');
    _crwLast=d;_crwRender();
    document.getElementById('crw-at').textContent='更新於 '+_crwTime(d.at)+(d.stale?'（新結果還在整理，先顯示上一份）':'');
    _crwList(document.getElementById('crw-imp'),d.improvements,x=>`<li data-lv="${escH(x.level)}"><span class="crw-lv">${_CRW_LV[x.level]||''}</span>`
      +`<b>${escH(x.item_name)}／${escH(x.source_name)}：${escH(_CRW_ST[x.kind]||x.kind)}</b>`
      +`<br><span class="mut">近 14 天有 ${escH(x.days)} 天發生、累計 ${escH(x.count)} 次；最近 ${_crwTime(x.last)}${x.err?'：'+escH(x.err):''}</span>`
      +`<span class="crw-next">下一步：${escH(x.advice)}</span></li>`,'近 3 天沒有失敗紀錄，沒有需要改善的地方');
    const cr=Object.entries(d.cross||{});
    _crwList(document.getElementById('crw-cross'),cr,([key,x])=>{const it=(d.items||[]).find(i=>i.key===key)||{};
      return `<li data-lv="${escH(x.status)}"><span class="crw-lv">${escH(_CRW_CK[x.status]||'')}</span><b>${escH(it.name||key)}　${escH(x.date)}</b>`
      +`<br><span class="mut">${escH(x.a_name)} 對 ${escH(x.b_name)}，比對 ${escH(x.keys)} 個數字</span>`
      +`<span class="crw-next">${x.diffs&&x.diffs.length?'不一致：'+x.diffs.map(escH).join('；')+'。正式資料以官方為準，請人工核對':'全部一致'}</span></li>`;},
      '目前還沒有同一天兩個來源都抓到的資料。期貨三大法人每天官方到齊後會用 FinMind 自動對帳一次');
    _crwList(document.getElementById('crw-infl'),d.inflight,x=>`<li>${escH(x.item)}／${escH(x.source)}<span class="mut">　已 ${escH(x.secs)} 秒</span></li>`,'目前沒有進行中的抓取');
    _crwList(document.getElementById('crw-ev'),d.events,x=>`<li><time>${_crwTime(x.at)}</time>${escH(x.text)}</li>`,'本次開機後還沒有狀態變化');
    _crwList(document.getElementById('crw-diag'),d.diagnoses,x=>`<li><time>${_crwTime(x.at)}</time>${escH(x.item)}／${escH(x.source)}：${escH(_CRW_ST[x.kind]||x.kind)}${x.code?'（HTTP '+escH(x.code)+'）':''}<br><span class="mut">${escH(x.detail||'')}</span></li>`,'沒有失敗樣本');
    const tw=(d.blocks||{}).taifex_web||{};
    document.getElementById('crw-mode').textContent=(d.mode||'')+(tw.blocked?`。期交所網站 CSV 被 Cloudflare 驗證擋下，${_crwTime(tw.retry_at)} 後再試；期間改用 OpenAPI／FinMind（不繞過驗證）。`:'');
  }catch(e){kpi.textContent='抓取監控暫時讀不到，稍後按「重新整理」再試。';}
  finally{_crwBusy=false;}
}
document.addEventListener('click',e=>{
  const chip=e.target.closest&&e.target.closest('#crw-panel .crw-chip');
  if(chip){_crwF=chip.dataset.f||'all';_crwRender();return;}
  const tr=e.target.closest&&e.target.closest('#crw-tbl tr.crw-row');if(!tr)return;
  const k=tr.dataset.k;_crwOpen.has(k)?_crwOpen.delete(k):_crwOpen.add(k);_crwRender();
  const again=document.querySelector(`#crw-tbl tr.crw-row[data-k="${CSS.escape(k)}"]`);if(again)again.focus();});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;const tr=e.target.closest&&e.target.closest('#crw-tbl tr.crw-row');if(!tr)return;e.preventDefault();tr.click();});
