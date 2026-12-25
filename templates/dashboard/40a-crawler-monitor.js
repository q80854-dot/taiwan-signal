// 2026-12-25 資料抓取監控（站主，系統工具頁）：/api/admin/crawler。只顯示伺服器給的事實，缺的顯示「—」。
const _CRW_ST={ok:'正常',late:'落後',unknown:'未知',abnormal:'日期異常',stale:'只拿到舊日期',empty:'尚未公布',blocked:'被站方驗證擋下',bad:'內容不對',error:'失敗'};
const _CRW_HOST={ok:'正常',warn:'留意',down:'中斷',limited:'額度已滿',unknown:'未知'};
const _CRW_CAD={daily:'每日',intraday:'盤中',monthly:'每月',quarterly:'每季',weekly:'每週',yearly:'每年',event:'事件'};
let _crwBusy=false,_crwOpen=new Set(),_crwLast=null;
function _crwTime(t){if(!t)return '—';const d=new Date(Number(t)*1000);if(isNaN(d))return '—';
  return d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});}
function _crwSt(st,label){const k=String(st||'unknown').replace(/[^a-z]/g,'');return `<span class="crw-st" data-st="${k}">${escH(label||_CRW_ST[k]||'未知')}</span>`;}
function _crwRow(i){
  const last=i.last||{},lrn=i.learned||{},rk=i.ranking||{};
  const st=i.status||(last.status==='ok'?'ok':last.status)||'unknown';
  const tags=[];
  if(i.using_backup)tags.push('<span class="crw-tag" data-k="backup">用備援中</span>');
  if(!i.independent_backup)tags.push('<span class="crw-tag" data-k="single">單一來源</span>');
  else tags.push('<span class="crw-tag">有獨立備援</span>');
  const learnTxt=lrn.days?`${escH(lrn.p10)}～${escH(lrn.p90)}<small>中位 ${escH(lrn.p50)}，近 ${lrn.days} 個交易日</small>`:`—<small>${i.publish?'程式設定 '+escH(i.publish):'不適用'}</small>`;
  const sug=[rk.suggest,lrn.suggest].filter(Boolean);
  return `<tr class="crw-row" tabindex="0" data-k="${escH(i.key)}" aria-expanded="${_crwOpen.has(i.key)}">`
    +`<td><b>${escH(i.name)}</b><small>${escH(_CRW_CAD[i.cadence]||i.cadence||'')}${sug.length?'・有建議':''}</small></td>`
    +`<td>${escH(i.date||'—')}<small>應有 ${escH(i.expected||'—')}</small></td>`
    +`<td>${_crwSt(st,i.status_zh)}</td>`
    +`<td>${last.source?escH(last.source):'—'}<small>${last.status?escH(_CRW_ST[last.status]||last.status)+'・'+_crwTime(last.at):'本次開機後還沒有紀錄'}</small></td>`
    +`<td>${tags.join(' ')}</td><td>${learnTxt}</td></tr>`
    +(_crwOpen.has(i.key)?_crwMore(i,sug):'');
}
function _crwMore(i,sug){
  const src=(i.sources||[]).map((s,n)=>`${n===0?'主來源':'備援 '+n}：${escH(s.name)}${s.tier==='third'?'（第三方）':''}`
    +(s.host_state?`　連線${escH(_CRW_HOST[s.host_state]||s.host_state)}${s.host_rate!=null?'・成功率 '+escH(s.host_rate)+'%':''}`:'')
    +(s.note?`<br><span class="mut">　${escH(s.note)}</span>`:'')).join('<br>');
  const rows=((i.ranking||{}).rows||[]).filter(r=>r.stats).map(r=>`${escH(r.name)} ${escH(r.stats.score)} 分（成功 ${Math.round(r.stats.success*100)}%、新鮮 ${Math.round(r.stats.fresh*100)}%、${r.stats.n} 次）`);
  const cand=(i.candidates||[]).map(c=>'・'+escH(c)).join('<br>');
  return `<tr class="crw-more"><td colspan="6">${src||'—'}`
    +(rows.length?`<br><b>來源成績</b>：${rows.join('；')}`:'')
    +(sug.length?`<br><b>建議（待站主核准，不自動套用）</b>：${sug.map(escH).join('；')}`:'')
    +(cand?`<br><b>可接上的合法第二來源（已查證、尚未接上）</b><br>${cand}`:'')
    +(i.last&&i.last.err?`<br><b>最近錯誤</b>：${escH(i.last.err)}`:'')
    +`<br><b>都抓不到時</b>：${escH(i.on_fail||'—')}</td></tr>`;
}
function _crwRender(){const tb=document.querySelector('#crw-tbl tbody');if(tb&&_crwLast)tb.innerHTML=(_crwLast.items||[]).map(_crwRow).join('');}
function _crwList(el,arr,fn,empty){if(!el)return;el.innerHTML=arr&&arr.length?arr.map(fn).join(''):`<li class="mut">${empty}</li>`;}
async function fetchCrawler(){
  const kpi=document.getElementById('crw-kpi'),tb=document.querySelector('#crw-tbl tbody');if(!kpi||!tb||_crwBusy)return;
  _crwBusy=true;
  try{
    const r=await fetch('/api/admin/crawler',{cache:'no-store'});
    if(r.status===401||r.status===403){kpi.textContent='登入已逾時，請重新登入。';return;}
    if(r.status===503){const j=await r.json().catch(()=>({}));if(j.pending){kpi.textContent='資料整理中，10 秒後自動再試…';setTimeout(()=>{_crwBusy=false;fetchCrawler();},10000);return;}}
    if(!r.ok)throw new Error('http '+r.status);
    const d=await r.json(),s=d.summary||{};
    const k=(v,l,hot)=>`<div class="crw-k" data-hot="${hot&&v>0?1:0}"><b>${v==null?'—':escH(v)}</b><span>${l}</span></div>`;
    kpi.innerHTML=k(s.items,'監控項目')+k(s.late,'落後',1)+k(s.using_backup,'用備援中',1)+k(s.single_source,'單一來源',1)
      +k(s.inflight,'處理中')+k(s.suggestions,'待核准建議',1)+k(s.failures,'失敗紀錄（類）',1)+k(s.memory_kb!=null?s.memory_kb+' KB':null,'紀錄占用記憶體');
    _crwLast=d;_crwRender();
    _crwList(document.getElementById('crw-infl'),d.inflight,x=>`<li>${escH(x.item)}／${escH(x.source)}<span class="mut">　已 ${escH(x.secs)} 秒</span></li>`,'目前沒有進行中的抓取');
    _crwList(document.getElementById('crw-ev'),d.events,x=>`<li><time>${_crwTime(x.at)}</time>${escH(x.text)}</li>`,'本次開機後還沒有變化');
    _crwList(document.getElementById('crw-diag'),d.diagnoses,x=>`<li><time>${_crwTime(x.at)}</time>${escH(x.item)}／${escH(x.source)}：${escH(_CRW_ST[x.kind]||x.kind)}${x.code?'（HTTP '+escH(x.code)+'）':''}<br><span class="mut">${escH(x.detail||'')}</span></li>`,'沒有失敗樣本');
    const LV={high:'優先處理',mid:'留意',low:'觀察中'};
    _crwList(document.getElementById('crw-imp'),d.improvements,x=>`<li data-lv="${escH(x.level)}"><span class="crw-lv">${LV[x.level]||''}</span>`
      +`<b>${escH(x.item_name)}／${escH(x.source_name)}：${escH(_CRW_ST[x.kind]||x.kind)}</b>`
      +`<br><span class="mut">近 14 天有 ${escH(x.days)} 天發生、累計 ${escH(x.count)} 次，最近 ${_crwTime(x.last)}${x.err?'：'+escH(x.err):''}</span>`
      +`<br>下一步：${escH(x.advice)}</li>`,'近 3 天沒有失敗紀錄');
    const tw=(d.blocks||{}).taifex_web||{};
    document.getElementById('crw-mode').textContent=(d.mode||'')+(tw.blocked?`。期交所網站 CSV 被 Cloudflare 驗證擋下，${_crwTime(tw.retry_at)} 後再試；期間改用 OpenAPI／FinMind（不繞過驗證）。`:'')+(d.stale?'（顯示上一份結果）':'');
  }catch(e){kpi.textContent='抓取監控暫時讀不到，稍後再試。';}
  finally{_crwBusy=false;}
}
document.addEventListener('click',e=>{const tr=e.target.closest&&e.target.closest('#crw-tbl tr.crw-row');if(!tr)return;
  const k=tr.dataset.k;_crwOpen.has(k)?_crwOpen.delete(k):_crwOpen.add(k);_crwRender();
  const again=document.querySelector(`#crw-tbl tr.crw-row[data-k="${CSS.escape(k)}"]`);if(again)again.focus();});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;const tr=e.target.closest&&e.target.closest('#crw-tbl tr.crw-row');if(!tr)return;e.preventDefault();tr.click();});
