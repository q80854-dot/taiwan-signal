/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-25 v2 資料抓取監控 40c：單一資料的細節抽屜（三面健康、公布時間軸、來源排名、耗時、校驗、抓取紀錄）與診斷包樣本。
function _crwPubChart(i){
  const S=(i.learn_samples||[]).filter(x=>Array.isArray(x)&&x.length===2),L=i.learned||{};
  const pm=i.publish&&/^\d\d:\d\d$/.test(i.publish)?Number(i.publish.slice(0,2))*60+Number(i.publish.slice(3)):null;
  if(!S.length)return `<p class="mut">還沒學到。官方每天第一次到齊時記一筆，滿 5 個交易日就能判斷程式設定的 ${escH(i.publish||'—')} 準不準。</p>`;
  const toM=s=>{const m=/^(\d\d):(\d\d)$/.exec(s||'');return m?Number(m[1])*60+Number(m[2]):null;};
  const xs=S.map(x=>Number(x[1])).concat(pm!=null?[pm]:[]);let lo=Math.min(...xs)-30,hi=Math.max(...xs)+30;
  lo=Math.floor(lo/30)*30;hi=Math.ceil(hi/30)*30;if(hi-lo<120){hi=lo+120;}
  const W=520,H=34+S.length*14,X0=8,X1=W-8,sx=m=>X0+(X1-X0)*(m-lo)/(hi-lo);
  let s=`<svg class="crw-chart" viewBox="0 0 ${W} ${H+22}" role="img" aria-label="${escH(i.name)}近 ${S.length} 個交易日的到齊時間"><title>到齊時間</title>`;
  const p10=toM(L.p10),p90=toM(L.p90),p50=toM(L.p50);
  if(p10!=null&&p90!=null)s+=`<rect class="crw-band" x="${sx(p10).toFixed(1)}" y="18" width="${Math.max(2,sx(p90)-sx(p10)).toFixed(1)}" height="${H-18}" rx="3"/>`;
  if(p50!=null)s+=`<line class="crw-med" x1="${sx(p50).toFixed(1)}" x2="${sx(p50).toFixed(1)}" y1="16" y2="${H}"/><text class="crw-lbl" x="${sx(p50).toFixed(1)}" y="12" text-anchor="middle">中位數 ${escH(L.p50)}</text>`;
  if(pm!=null)s+=`<line class="crw-cfg" x1="${sx(pm).toFixed(1)}" x2="${sx(pm).toFixed(1)}" y1="16" y2="${H}"/><text class="crw-lblw" x="${sx(pm).toFixed(1)}" y="${H+20}" text-anchor="middle">程式設定 ${escH(i.publish)}</text>`;
  const MS=i.learn_miss||{};
  S.forEach((x,k)=>{const y=26+k*14,ms=MS[x[0]];if(ms!=null)s+=`<line class="crw-gap" x1="${sx(Math.max(lo,Number(ms))).toFixed(1)}" x2="${sx(Number(x[1])).toFixed(1)}" y1="${y}" y2="${y}"/>`;s+=`<circle class="crw-pt" cx="${sx(Number(x[1])).toFixed(1)}" cy="${y}" r="3.5"><title>${escH(x[0])} ${_crwHM(x[1])}</title></circle>`;});
  s+=`<line class="crw-ax" x1="${X0}" x2="${X1}" y1="${H+4}" y2="${H+4}"/>`;
  for(let m=lo;m<=hi;m+=60)s+=`<text x="${sx(m).toFixed(1)}" y="${H+20}" text-anchor="middle">${_crwHM(m)}</text>`;
  s+='</svg>';
  return s+`<p class="mut">每個點是一個交易日第一次拿到應有日期的時間；灰帶是 P10～P90（${escH(L.p10||'—')}～${escH(L.p90||'—')}），共 ${S.length} 天。橫線左端是前一次試了還沒有的時間；沒有橫線的那天，第一次試就拿到，可能更早就有。</p>`
    +(L.suggest?`<p><b>提議：</b>${escH(L.suggest)}</p>`:'')
    +`<details><summary>看每天的時間</summary><table><tr><th>日期</th><th class="crw-r">前一次試還沒有</th><th class="crw-r">到齊</th></tr>${S.slice().reverse().map(x=>`<tr><td>${escH(x[0])}</td><td class="crw-r">${_crwHM(MS[x[0]])}</td><td class="crw-r">${_crwHM(x[1])}</td></tr>`).join('')}</table></details>`;}
function _crwLine(series){if(!series||series.length<2)return '';const W=200,H=34,mx=Math.max(...series),mn=Math.min(...series),r=Math.max(1,mx-mn);
  const pts=series.map((v,k)=>`${(4+(W-8)*k/(series.length-1)).toFixed(1)},${(H-4-(H-8)*(v-mn)/r).toFixed(1)}`).join(' ');
  return `<svg class="crw-chart" viewBox="0 0 ${W} ${H}" style="max-width:220px" aria-hidden="true"><polyline class="crw-ln" points="${pts}"/></svg>`;}
function _crwDrawerFill(k){const i=_crwItem(k),body=document.getElementById('crw-d-body'),title=document.getElementById('crw-d-title');if(!body)return;
  if(!i){body.innerHTML='<p class="mut">找不到這份資料。</p>';return;}
  const h=i.health||{},P=h.parts||{},last=i.last||{},lok=i.last_ok||{},rk=i.ranking||{},days=(_crwLast||{}).days||[];
  title.textContent=i.name;
  const part=(lab,p)=>`<div><small>${lab}</small>${_crwSt(p&&p.st==='fail'?'fail':p&&p.st==='warn'?'warn':p&&p.st==='ok'?'ok':'unknown',_CRW_H[(p||{}).st]||'未評估')}<p>${escH((p||{}).why||'—')}</p></div>`;
  const rows=(rk.rows||[]).map((r,n)=>{const s=r.stats||{},src=(i.sources||[]).find(x=>x.id===r.id)||{};
    return `<tr><td>${n+1}</td><td>${escH(r.name)}<br><span class="mut">${r.tier==='official'?'官方':r.tier==='third'?'第三方':escH(r.tier)}${src.note?'，'+escH(src.note):''}</span></td>`
      +`<td class="crw-r">${s.n==null?'—':escH(String(s.n))}</td><td class="crw-r">${s.success==null?'—':Math.round(s.success*100)+'%'}</td>`
      +`<td class="crw-r">${s.fresh==null?'—':Math.round(s.fresh*100)+'%'}</td><td class="crw-r">${escH(_crwMs(s.p50_ms))}</td><td class="crw-r">${s.score==null?'—':escH(String(s.score))}</td>`
      +`<td>${_crwSt(src.host_state==='ok'?'ok':src.host_state==='warn'?'warn':src.host_state&&src.host_state!=='unknown'?'fail':'unknown',_CRW_HOST[src.host_state]||'還沒連過')}${src.host_rate!=null?'<br><span class="mut">'+escH(String(src.host_rate))+'%</span>':''}</td></tr>`;}).join('');
  const ck=(i.checks||[]).map(c=>`<tr><td>${escH(c.check)}</td><td>${_crwSt(c.status,_CRW_CK[c.status])}</td><td>${escH(c.detail||'')}</td></tr>`).join('');
  const at=(i.attempts||[]).map(a=>`<tr><td>${escH(_crwTime(a.at))}</td><td>${escH(a.source||'')}</td><td>${_crwSt(a.st)}</td><td class="crw-r">${escH(_crwMs(a.ms))}</td><td>${escH(a.as_of||'—')}</td><td>${escH(a.err||'')}</td></tr>`).join('');
  const lat=(i.latency||[]).map(l=>`<tr><td>${escH(l.name)}</td><td class="crw-r">${escH(String(l.n))}</td><td class="crw-r">${escH(_crwMs(l.p50))}</td><td class="crw-r">${escH(_crwMs(l.p90))}</td><td>${_crwLine(l.series)}</td></tr>`).join('');
  const hist=(i.history||[]).map((c,n)=>({c,d:days[n]||{}})).reverse().map(({c,d})=>`<li>${escH(_crwCellTip(i,c,d))}</li>`).join('');
  body.innerHTML=
    `<section><p>${escH(i.use||'')}</p><dl class="crw-kv"><dt>更新頻率</dt><dd>${escH(_CRW_CAD[i.cadence]||'—')}${i.publish?'，程式設定約 '+escH(i.publish)+' 公布':''}</dd>`
      +`<dt>資料日期</dt><dd>${escH(i.date||'—')}${i.expected?'（應有 '+escH(i.expected)+'）':''}</dd>`
      +`<dt>最後成功</dt><dd>${lok.at?escH(_crwTime(lok.at))+'，'+escH(lok.source||'')+(lok.as_of?'，資料 '+escH(lok.as_of):''):'—'}</dd>`
      +`<dt>最近一次</dt><dd>${last.at?escH(_crwTime(last.at))+'，'+escH(last.source||'')+'，'+escH(_CRW_ST[last.status]||last.status||'')+(last.err?'：'+escH(last.err):''):'—'}</dd>`
      +`<dt>備援</dt><dd>${i.independent_backup?'有不同主機或不同公司的備援':(i.sources||[]).length>1?'有 '+i.sources.length+' 個來源，但都屬於同一個機構（主機壞掉時會一起受影響）':'只有一個來源'}${i.using_backup?'；最近一次成功的抓取來自備援（正式頁面採用哪一份，以資料日期較新的為準）':''}</dd>`
      +`<dt>抓不到時</dt><dd>${escH(i.on_fail||'—')}</dd><dt>重要性</dt><dd>${i.importance==='critical'?'關鍵（健康分數權重 3 倍）':'一般'}</dd></dl></section>`
    +`<section><h4>誰看得到</h4>${typeof _crwAudDetail==='function'?_crwAudDetail(i):''}</section>`
    +`<section><h4>使用範圍（依各來源的條款）</h4>${typeof _crwLicDetail==='function'?_crwLicDetail(i):''}</section>`
    +`<section><h4>品質與效率（近 14 天）</h4>${typeof _crwQDetail==='function'?_crwQDetail(i):''}</section>`
    +`<section><h4>健康（三面取最差）</h4><div class="crw-parts">${part('新鮮度',P.fresh)}${part('最近抓取',P.fetch)}${part('校驗',P.check)}</div></section>`
    +`<section><h4>公布時間（學到的）</h4>${_crwPubChart(i)}</section>`
    +`<section><h4>來源排名（本次啟動後的紀錄）</h4><div class="crw-tw"><table><thead><tr><th>順位</th><th>來源</th><th class="crw-r">次數</th><th class="crw-r">成功</th><th class="crw-r">拿到新日期</th><th class="crw-r">耗時中位數</th><th class="crw-r">分數</th><th>主機</th></tr></thead><tbody>${rows||'<tr><td colspan="8" class="mut">—</td></tr>'}</tbody></table></div>`
      +`<p class="mut">分數＝0.5×成功率＋0.35×拿到應有日期的比例＋0.15×速度；同為官方或同為第三方、各有 5 次以上、差距超過 0.2 才提議換順序。</p>${rk.suggest?'<p><b>提議：</b>'+escH(rk.suggest)+'</p>':''}</section>`
    +`<section><h4>抓取速度（每個請求）</h4>${(i.speed||[]).length?`<ul class="crw-spd">${i.speed.map(r=>_crwSpeedRow(null,r)).join('')}</ul>`:'<p class="mut">只用本機資料，沒有對外抓取。</p>'}</section>`
    +`<section><h4>耗時</h4>${lat?`<div class="crw-tw"><table><thead><tr><th>來源</th><th class="crw-r">成功次數</th><th class="crw-r">中位數</th><th class="crw-r">P90</th><th>最近走勢</th></tr></thead><tbody>${lat}</tbody></table></div>`:'<p class="mut">還沒有成功的抓取可以算耗時。</p>'}</section>`
    +`<section><h4>校驗</h4>${ck?`<div class="crw-tw"><table><thead><tr><th>項目</th><th>結果</th><th>實測與依據</th></tr></thead><tbody>${ck}</tbody></table></div>`:'<p class="mut">這份資料還沒有校驗規則，或記憶體裡還沒有資料可以驗。</p>'}</section>`
    +`<section><h4>近 14 天每日結果</h4><ul class="crw-dlist">${hist||'<li class="mut">—</li>'}</ul></section>`
    +`<section><h4>最近抓取紀錄（新的在上）</h4>${at?`<div class="crw-tw"><table><thead><tr><th>時間</th><th>來源</th><th>結果</th><th class="crw-r">耗時</th><th>資料日期</th><th>錯誤</th></tr></thead><tbody>${at}</tbody></table></div>`:'<p class="mut">還沒有紀錄。</p>'}</section>`
    +`<section><h4>候選的第二來源</h4>${(i.candidates||[]).length?'<ul class="crw-dlist">'+i.candidates.map(c=>'<li>'+escH(c)+'</li>').join('')+'</ul><p class="mut">都是已查證可合法取得的來源，還沒接上；接上要開 PR、站主同意。</p>':'<p class="mut">'+(i.independent_backup?'已有獨立備援。':'目前沒有已查證的第二來源。')+'</p>'}</section>`;}
function _crwDrawerShow(from){const dr=document.getElementById('crw-drawer');if(!dr)return;_crwDrawerFrom=from||document.activeElement;dr.hidden=false;
  document.body.style.overflow='hidden';setTimeout(()=>{const t=document.getElementById('crw-d-title');if(t)t.focus();},0);}
function _crwDrawerOpen(k,from){_crwDrawerKey=k;_crwDrawerFill(k);_crwDrawerShow(from);}
function _crwDrawerClose(){const dr=document.getElementById('crw-drawer');if(!dr||dr.hidden)return;dr.hidden=true;_crwDrawerKey=null;document.body.style.overflow='';
  if(_crwDrawerFrom&&document.contains(_crwDrawerFrom))_crwDrawerFrom.focus();_crwDrawerFrom=null;}
async function _crwDiag(id,from){const body=document.getElementById('crw-d-body'),title=document.getElementById('crw-d-title');if(!body)return;
  _crwDrawerKey=null;title.textContent='診斷包';body.innerHTML='<p class="mut">讀取中…</p>';_crwDrawerShow(from);
  try{const r=await fetch('/api/admin/crawler/diag/'+encodeURIComponent(id),{cache:'no-store'});const j=await r.json().catch(()=>({}));
    if(!r.ok){body.innerHTML='<p class="mut">'+escH(j.error||'無法讀取')+'</p>';return;}
    title.textContent='診斷包：'+(j.item||'');
    body.innerHTML=`<dl class="crw-kv"><dt>時間</dt><dd>${escH(_crwTime(j.at))}</dd><dt>來源</dt><dd>${escH(j.source||'—')}</dd><dt>原因</dt><dd>${escH(_CRW_KIND[j.kind]||j.kind||'—')}</dd>`
      +`<dt>HTTP</dt><dd>${escH(j.code==null?'—':String(j.code))}</dd><dt>內容類型</dt><dd>${escH(j.ctype||'—')}</dd><dt>說明</dt><dd>${escH(j.detail||'—')}</dd></dl>`
      +`<section><h4>失敗樣本（已去除金鑰、信箱、權杖等字樣，最多 2 KB）</h4><pre>${escH(j.sample||'（沒有樣本）')}</pre></section>`;
  }catch(e){body.innerHTML='<p class="mut">無法讀取（網路或伺服器忙）。</p>';}}
document.addEventListener('click',e=>{if(e.target.closest('#crw-drawer [data-close]'))_crwDrawerClose();});
document.addEventListener('keydown',e=>{const dr=document.getElementById('crw-drawer');if(!dr||dr.hidden)return;
  if(e.key==='Escape'){e.preventDefault();_crwDrawerClose();return;}
  if(e.key==='Tab'){const f=[...dr.querySelectorAll('button,[href],input,summary,[tabindex]:not([tabindex="-1"])')].filter(x=>!x.disabled&&x.offsetParent!==null);
    if(!f.length)return;const a=f[0],z=f[f.length-1];
    if(e.shiftKey&&(document.activeElement===a||document.activeElement.id==='crw-d-title')){e.preventDefault();z.focus();}
    else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}});
/*owner-only:end*/
