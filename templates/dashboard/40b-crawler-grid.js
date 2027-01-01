/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-25 v2 資料抓取監控 40b：每份資料表格（含近 14 天格子）、跨來源對帳、來源主機、即時動態。
function _crwIssue(i){const h=(i.health||{}).st;return h==='warn'||h==='fail';}
function _crwPass(i){return _crwF==='all'||(_crwF==='issue'&&_crwIssue(i))||(_crwF==='check'&&(i.check_status==='fail'||i.check_status==='warn'))
  ||(_crwF==='single'&&!i.independent_backup)||(_crwF==='backup'&&i.using_backup)
  ||(_crwF==='member'&&_crwAudOn(i,'member'))||(_crwF==='owner'&&_crwAudOnly(i));}
// 12/26：誰看得到（訪客／會員／站主）。on=1 看得到、i=只看得到間接結果（例如掃描結果）、0 看不到
function _crwAudOn(i,who){const a=(i.audience||{})[who]||{};return a.on===1||a.on===true;}
function _crwAudOnly(i){const a=i.audience||{};return !_crwAudOn(i,'member')&&!_crwAudOn(i,'visitor');}
const _CRW_WHO={visitor:'訪客',member:'會員',owner:'站主'};
function _crwAud(i){const a=i.audience;if(!a)return '<span class="mut">未登記</span>';
  return '<div class="crw-aud">'+['visitor','member','owner'].map(w=>{const x=a[w]||{};const on=x.on===1||x.on===true?'1':x.on==='i'?'i':'0';
    const sym=on==='1'?'可見':on==='i'?'間接':'不可';
    return `<span data-on="${on}" title="${escH(_CRW_WHO[w]+'：'+(x.where||(on==='0'?'看不到':'')))}">${sym} ${_CRW_WHO[w]}</span>`;}).join('')+'</div>';}
function _crwCellTip(i,c,dd){
  if(dd.kind==='weekend'||dd.kind==='holiday')return `${dd.md}（${dd.wd}）休市`;
  if(!c||c.st==='none')return `${dd.md}（${dd.wd}）沒有紀錄`;
  const p=[`${dd.md}（${dd.wd}）${_CRW_ST[c.st]||c.st}`];
  if(c.first_ok!=null)p.push(`${_crwHM(c.first_ok)} 第一次拿到`+(c.late_min!=null&&i.cadence==='daily'?`（比設定 ${i.publish} ${c.late_min>0?'晚 '+c.late_min:'早 '+(-c.late_min)} 分鐘）`:''));
  if(c.src)p.push('來源 '+c.src+(c.backup?'（備援）':''));
  if(c.n)p.push(`抓 ${c.n} 次，成功 ${c.ok||0}、失敗 ${c.fail||0}`+(c.blocked?`（被擋 ${c.blocked}）`:''));
  if(c.ck)p.push('校驗 '+(_CRW_CK[c.ck]||c.ck));if(c.x)p.push('跨來源 '+(c.x==='pass'?'一致':'不一致'));
  return p.join('；');}
function _crwCells(i,days){const today=days.length-1;
  return '<div class="crw-days" role="img" aria-label="'+escH(i.name+'近 14 天：'+(i.history||[]).map((c,k)=>days[k]?(_crwCellTip(i,c,days[k])):'').join('。'))+'">'
    +(i.history||[]).map((c,k)=>{const dd=days[k]||{};const off=dd.kind==='weekend'||dd.kind==='holiday';
      return `<span class="crw-c" data-st="${off?'off':escH(c.st||'none')}" data-kind="${escH(dd.kind||'')}"${k===today?' data-today="1"':''} title="${escH(_crwCellTip(i,c,dd))}"></span>`;}).join('')+'</div>';}
function _crwRow(i,days){const h=i.health||{},last=i.last||{},lok=i.last_ok||{};
  const tags=[];if(i.using_backup)tags.push('<span class="crw-tag" data-k="backup">最近由備援取得</span>');
  if((i.member_c||{}).state==='primary')tags.push('<span class="crw-tag" data-k="lic" title="'+escH(i.member_c.why||'')+'">會員看得到研究級來源</span>');
  tags.push(i.independent_backup?'<span class="crw-tag">有獨立備援</span>':(i.sources||[]).length>1?'<span class="crw-tag" data-k="single">只有同機構備援</span>':'<span class="crw-tag" data-k="single">單一來源</span>');
  const cur=i.using_backup?last.source:(lok.source||((i.sources||[])[0]||{}).name||'—');
  const late=i.status==='late'&&i.date&&i.expected?'落後':'';
  return `<tr class="crw-row" tabindex="0" data-k="${escH(i.key)}" data-h="${escH(h.st||'unknown')}" aria-label="${escH(i.name)}：${escH(_CRW_H[h.st]||'未評估')}，按 Enter 看細節">`
    +`<td data-l="狀態">${_crwSt(h.st==='fail'?'fail':h.st==='warn'?'warn':h.st==='ok'?'ok':'unknown',_CRW_H[h.st]||'未評估')}<small>${escH(h.why||'')}</small></td>`
    +`<td class="crw-nm" data-l="資料"><b>${escH(i.name)}</b>${i.importance==='critical'?'<span class="crw-crit">關鍵</span>':''}<small>${escH(i.use||'')}</small></td>`
    +`<td class="crw-audc" data-l="誰看得到">${_crwAud(i)}</td>`
    +`<td class="crw-nw" data-l="資料日期">${escH(i.date||'—')}<small>${i.expected?(late?'應有 '+escH(i.expected):'應有日期 '+escH(i.expected)):escH(_CRW_CAD[i.cadence]||'不定期')+(i.publish?'，約 '+escH(i.publish)+' 公布':'')}</small></td>`
    +`<td data-l="來源">${escH(cur||'—')}<small>${tags.join('')}</small></td>`
    +`<td data-l="近 14 天">${_crwCells(i,days)}</td>`
    +`<td class="crw-nw" data-l="準時">${i.ok_rate14==null?'<span class="mut">—</span>':'<span class="crw-pct">'+escH(String(i.ok_rate14))+'%</span>'}<small>交易日正常</small></td>`
    +`<td data-l="最後成功">${lok.at?escH(_crwAgo(lok.at)):'—'}<small>${lok.at?escH(_crwTime(lok.at))+(lok.as_of?'，資料 '+escH(lok.as_of):''):(h.parts&&h.parts.fetch&&h.parts.fetch.st==='unknown'?'系統這次啟動後還沒抓過':'')}</small></td></tr>`;}
function _crwTable(d){const body=document.getElementById('crw-body'),head=document.getElementById('crw-thead');if(!body)return;
  const days=d.days||[],items=d.items||[];
  head.innerHTML='<tr><th>狀態</th><th>資料與用途</th><th title="可見：看得到這份資料；間接：只看得到用它算出的結果；不可：看不到">誰看得到</th><th>資料日期</th><th>目前來源</th><th class="crw-dh"><div class="crw-days-h">'
    +days.map((dd,k)=>`<span data-k="${k===days.length-1?'today':(dd.kind!=='trade'?'off':'')}" title="${escH(dd.d)}">${escH(dd.wd)}<br>${escH(String(dd.md).split('/')[1])}</span>`).join('')
    +'</div></th><th>14 天準時</th><th>最後成功</th></tr>';
  const cnt={all:items.length,issue:items.filter(_crwIssue).length,check:items.filter(i=>i.check_status==='fail'||i.check_status==='warn').length,
    single:items.filter(i=>!i.independent_backup).length,backup:items.filter(i=>i.using_backup).length,
    member:items.filter(i=>_crwAudOn(i,'member')).length,owner:items.filter(_crwAudOnly).length};
  document.querySelectorAll('#crw-panel .crw-chip[data-f]').forEach(b=>{const f=b.dataset.f;b.setAttribute('aria-pressed',String(f===_crwF));
    const lab={all:'全部',issue:'有問題',check:'校驗要看',single:'單一來源',backup:'最近由備援',member:'會員看得到',owner:'只有站主'}[f];b.innerHTML=escH(lab)+'<b>'+(cnt[f]||0)+'</b>';});
  const show=items.filter(_crwPass);
  if(!show.length){body.innerHTML='<tr><td class="crw-empty" colspan="8">這個篩選目前沒有資料。</td></tr>';return;}
  const rank=i=>({fail:0,warn:1,unknown:2,ok:3}[(i.health||{}).st]??2);
  body.innerHTML=(d.groups||[]).map(g=>{const rows=show.filter(i=>i.category===g).sort((a,b)=>rank(a)-rank(b));
    return rows.length?`<tr class="crw-grp"><th colspan="8" scope="colgroup">${escH(g)}（${rows.length}）</th></tr>`+rows.map(i=>_crwRow(i,days)).join(''):'';}).join('');}

function _crwCross(d){const el=document.getElementById('crw-cross');if(!el)return;const cx=d.cross||{};const ks=Object.keys(cx);
  if(!ks.length){el.innerHTML='<p class="crw-none">還沒有可以對帳的資料。目前只有期貨三大法人有第二來源（FinMind），每天官方到齊後自動比對一次；其他項目接上合法的第二來源後會加進來。</p>';return;}
  el.innerHTML=ks.map(k=>{const r=cx[k],it=_crwItem(k)||{};const f=r.fields||[];
    return `<div class="crw-xhead">${_crwSt(r.status,{pass:'一致',fail:'不一致',warn:'比對不完整',skip:'無法比對'}[r.status]||'—')}<b>${escH(it.name||k)}</b><span class="mut">${escH(r.date||'—')}，${escH(r.a_name||'')} 對 ${escH(r.b_name||'')}，比對 ${escH(String(r.keys||0))} 欄，${escH(_crwTime(r.at))}</span></div>`
      +(f.length?`<div class="crw-mini-wrap"><table class="crw-mini"><thead><tr><th>欄位</th><th class="crw-r">${escH(r.a_name||'A')}</th><th class="crw-r">${escH(r.b_name||'B')}</th><th class="crw-r">差距</th><th>結果</th></tr></thead><tbody>`
        +f.map(x=>`<tr><td>${escH(x.k)}</td><td class="crw-r">${_crwN(x.a)}</td><td class="crw-r">${_crwN(x.b)}</td><td class="crw-r">${_crwN(x.diff)}${x.pct!=null?'<small>'+escH(String(x.pct))+'%</small>':''}</td><td>${_crwSt(x.ok?'pass':'fail',x.ok?'一致':'超出容許')}</td></tr>`).join('')
        +'</tbody></table></div>':`<p class="crw-none">${escH((r.diffs||[]).join('；')||'—')}</p>`)
      +((r.only_a||[]).length||(r.only_b||[]).length?`<p class="crw-help">只有一邊有的欄位：${escH([...(r.only_a||[]).map(x=>x+'（只有 '+r.a_name+'）'),...(r.only_b||[]).map(x=>x+'（只有 '+r.b_name+'）')].join('、'))}</p>`:'')
      +`<p class="crw-help">${escH(r.tolerance||'')}</p>`;}).join('');}

function _crwHosts(d){const el=document.getElementById('crw-hosts');if(!el)return;const hs=d.hosts||[];
  if(!hs.length){el.innerHTML='<p class="crw-none">—</p>';return;}
  const bl=d.blocks||{},tw=h=>({'www.taifex.com.tw':bl.taifex_web,'openapi.taifex.com.tw':bl.taifex_openapi})[h]||{};
  el.innerHTML='<div class="crw-mini-wrap"><table class="crw-mini"><thead><tr><th>網站</th><th>狀態</th><th class="crw-r">成功率</th><th class="crw-r">最近回應</th><th>最後成功</th></tr></thead><tbody>'
    +hs.map(h=>{const st=h.state==='ok'?'ok':h.state==='unknown'?'unknown':h.state==='warn'?'warn':'fail';
      return `<tr><td><b>${escH(h.name||h.host)}</b><small>${h.name&&h.name!==h.host?escH(h.host)+'，':''}用在 ${escH((h.items||[]).slice(0,3).join('、'))}${(h.items||[]).length>3?' 等 '+h.items.length+' 項':''}</small></td>`
        +`<td>${_crwSt(st,_CRW_HOST[h.state]||'未知')}${h.err?'<small>'+escH(h.err)+'</small>':''}${tw(h.host).blocked?'<small>對方拒絕連線，停問到 '+escH(_crwTime(tw(h.host).retry_at))+' 再試（不繞過）</small>':''}</td>`
        +`<td class="crw-r">${h.rate==null?'—':escH(String(h.rate))+'%'}<small>${h.attempts?escH(String(h.attempts))+' 次':''}</small></td>`
        +`<td class="crw-r">${h.last_code==null?'—':escH(String(h.last_code))}<small>${h.last_ms!=null?escH(_crwMs(h.last_ms)):''}</small></td>`
        +`<td>${h.last_ok_ago==null?'—':escH(_crwSecs(h.last_ok_ago))+'前'}</td></tr>`;}).join('')+'</tbody></table></div>';}

function _crwLive(d){
  const inf=document.getElementById('crw-p-infl'),ev=document.getElementById('crw-p-ev'),dg=document.getElementById('crw-p-diag');if(!inf)return;
  const I=d.inflight||[];
  inf.innerHTML=I.length?'<ul class="crw-log">'+I.map(x=>`<li><time>已 ${escH(_crwSecs(x.secs))}</time><span><b>${escH(x.item)}</b>，${escH(x.source)}<div class="crw-bar"><i style="width:${Math.min(100,Math.round(Number(x.secs)/30*100))}%"></i></div></span></li>`).join('')+'</ul>'
    :'<p class="crw-none">現在沒有正在抓的資料。排程時段（06:00、08:20、16:30、18:30、22:00 掃描、盤後每 10 分鐘補抓）會出現在這裡，超過 30 秒就是偏慢。</p>';
  const E=d.events||[];
  ev.innerHTML=E.length?'<ul class="crw-log">'+E.map(x=>`<li><time>${escH(_crwTime(x.at))}</time><span>${escH(x.text||'')}</span></li>`).join('')+'</ul>'
    :'<p class="crw-none">系統這次啟動後還沒有紀錄（換來源、學到公布時間、跨來源比對、你的回饋都會記在這裡）。</p>';
  const G=d.diagnoses||[];
  dg.innerHTML=G.length?'<ul class="crw-log">'+G.map(x=>`<li><time>${escH(_crwTime(x.at))}</time><span><b>${escH(x.item||'')}</b>，${escH(x.source||'')}：${escH(_CRW_KIND[x.kind]||x.kind||'')}`
      +`${x.code?'（HTTP '+escH(String(x.code))+'）':''}${x.detail?'<br><span class="mut">'+escH(x.detail)+'</span>':''}`
      +(x.has_sample?`<br><button type="button" class="crw-chip" data-diag="${escH(String(x.id))}">看失敗樣本</button>`:'')+'</span></li>').join('')+'</ul>'
    :'<p class="crw-none">沒有診斷包。抓到驗證頁、格式對不上時，系統會存下去敏後的前 2 KB 樣本，方便修程式。</p>';
  _crwTabSet(_crwTab);}
function _crwTabSet(t){_crwTab=t;['infl','ev','diag'].forEach(k=>{const b=document.getElementById('crw-t-'+k),p=document.getElementById('crw-p-'+k);if(!b||!p)return;
  const on=k===t;b.setAttribute('aria-selected',String(on));b.tabIndex=on?0:-1;p.hidden=!on;});}

document.addEventListener('click',e=>{
  const c=e.target.closest('#crw-panel .crw-chip[data-f]');if(c){_crwF=c.dataset.f;if(_crwLast)_crwTable(_crwLast);return;}
  const t=e.target.closest('#crw-panel [role="tab"]');if(t){_crwTabSet(t.id.replace('crw-t-',''));return;}
  const o=e.target.closest('#crw-panel [data-open]');if(o){_crwDrawerOpen(o.dataset.open,o);return;}
  const g=e.target.closest('#crw-panel [data-diag]');if(g){_crwDiag(g.dataset.diag,g);return;}
  const r=e.target.closest('#crw-panel tr.crw-row');if(r){_crwDrawerOpen(r.dataset.k,r);}
});
document.addEventListener('keydown',e=>{
  const r=e.target.closest&&e.target.closest('#crw-panel tr.crw-row');
  if(r&&(e.key==='Enter'||e.key===' ')){e.preventDefault();_crwDrawerOpen(r.dataset.k,r);return;}
  const t=e.target.closest&&e.target.closest('#crw-panel [role="tab"]');
  if(t&&(e.key==='ArrowRight'||e.key==='ArrowLeft')){const ks=['infl','ev','diag'];let i=ks.indexOf(t.id.replace('crw-t-',''));
    i=(i+(e.key==='ArrowRight'?1:2))%3;_crwTabSet(ks[i]);document.getElementById('crw-t-'+ks[i]).focus();}
});
/*owner-only:end*/
