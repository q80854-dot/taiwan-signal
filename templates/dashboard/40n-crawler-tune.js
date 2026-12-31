/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-31 抓取監控 40n：自動調整（目前值、進度、最近調整、還原）與資料乾淨度總表。內容由 /api/admin/crawler 的 tune、clean 提供。
const _CRW_TS={collecting:'累積中',steady:'不用調',watching:'觀察中',kept:'已採用',off:'暫停調整',unknown:'無法讀取'};
const _CRW_TR={watching:'觀察中',kept:'保留',rolled:'已退回',reset:'已還原'};
function _crwTune(t){const el=document.getElementById('crw-tune'),n=document.getElementById('crw-tune-n');if(!el)return;
  document.querySelectorAll('#crw-tune-m [data-m]').forEach(b=>b.setAttribute('aria-pressed',String(!!t&&t.mode===b.dataset.m)));
  if(!t||t.error){if(n)n.textContent='';el.innerHTML='<p class="crw-none">狀態暫時無法讀取，抓取使用固定值。</p>';return;}
  const on=t.items.filter(i=>i.tuned).length;
  if(n)n.textContent=t.forced_off?'已由環境設定強制關閉':t.mode!=='auto'?'全部使用固定值':on?`${on} 項已調整`:'目前全部是固定值';
  const sub=i=>[i.now===i.fixed?`固定值 ${i.fixed}`:`目前 ${i.now}，固定值 ${i.fixed}`,`最多調到 ${i.limit}`,
    i.state==='off'?`再 ${i.off_left} 個交易日後才會再調`:i.state==='collecting'||i.state==='watching'?`${i.have}／${i.need} 天紀錄`:''].filter(Boolean).join('，');
  const row=i=>`<li><b>${escH(i.name)}</b>${i.tuned?`<button class="btn" type="button" data-reset="${escH(i.param)}">還原固定值</button>`:`<span class="dq">${escH(_CRW_TS[i.state]||'')}</span>`}
    <p>${i.tuned?escH(_CRW_TS[i.state]||'')+'，':''}${escH(sub(i))}</p></li>`;
  const log=r=>`<li><time>${escH(_crwTime(r.at))}</time><span><b>${escH(r.name)}</b> ${escH(r.from)} → ${escH(r.to)}，${escH(_CRW_TR[r.result]||'')}。${escH(r.why)}${r.effect?'。'+escH(r.effect):''}</span></li>`;
  el.innerHTML=(t.bad?'<p class="mi-bad">最近一次計算出錯，先使用固定值。</p>':'')
    +`<ul class="ds-l ca">${t.items.map(row).join('')}</ul>`
    +(t.todo.length?`<p class="crw-none">建議：${t.todo.map(x=>`${escH(x.name)} ${escH(x.from)} → ${escH(x.to)}（${escH(x.why)}）`).join('；')}</p>`:'')
    +(t.log.length?`<details class="crw-more"><summary>最近的調整（${t.total}）</summary><ul class="crw-log">${t.log.map(log).join('')}</ul></details>`:'<p class="crw-none">還沒有調整過。</p>');}
const _CRW_CS={clean:'ok',doubt:'warn',partial:'none',missing:'late'},_CRW_CC={pass:'通過',warn:'有疑問',skip:'未核對',none:'未取得'};
function _crwClean(c){const el=document.getElementById('crw-clean'),n=document.getElementById('crw-clean-n');if(!el)return;
  if(!c||c.error){if(n)n.textContent='';el.innerHTML='<p class="crw-none">核對結果暫時無法讀取，不代表沒有問題。</p>';return;}
  if(n)n.textContent=Object.keys(c.names).map(k=>`${c.names[k]} ${c.counts[k]||0}`).join('，');
  const row=r=>{const k=r.checks.filter(x=>x.st==='warn'||x.st==='none');
    return `<li><b>${escH(r.name)}</b><span class="crw-st" data-st="${_CRW_CS[r.state]}">${escH(c.names[r.state])}</span>
      <p>${escH(k.length?k.map(x=>`${x.name}：${x.why}`).join('；'):`${r.n_pass} 項通過，${6-r.n_pass} 項未核對`)}</p>
      <details class="crw-more"><summary>六項檢查</summary><dl class="crw-cl">${r.checks.map(x=>`<dt>${escH(x.name)}</dt><dd>${escH(_CRW_CC[x.st]||'')}，${escH(x.why)}</dd>`).join('')}</dl></details></li>`;};
  const bad=c.rows.filter(r=>r.state==='doubt'),rest=c.rows.filter(r=>r.state!=='doubt');
  el.innerHTML=(bad.length?`<ul class="ds-l ca">${bad.map(row).join('')}</ul>`:'<p class="crw-none">目前沒有資料被標為有疑問。</p>')
    +(rest.length?`<details class="crw-more"><summary>其他 ${rest.length} 份</summary><ul class="ds-l ca">${rest.map(row).join('')}</ul></details>`:'');}
const _CRW_RS={ok:'ok',watch:'warn',bad:'late',few:'none'};
function _crwReview(r){const el=document.getElementById('crw-rev'),n=document.getElementById('crw-rev-n');if(!el)return;
  if(!r||r.error){if(n)n.textContent='';el.innerHTML='<p class="crw-none">審查紀錄暫時無法讀取，不代表合格。</p>';return;}
  if(n)n.textContent=r.at?`${_crwTime(r.at)} 更新`:'還沒有第一次結果';
  const row=x=>`<li><b>${escH(x.name)}，${escH(x.use)}</b><span class="crw-st" data-st="${_CRW_RS[x.state]}">${escH(x.state_zh)}</span>
    <p>${x.n?`${x.days} 天共比 ${x.n.toLocaleString()} 筆，${x.bad?`${x.bad.toLocaleString()} 筆不同（${x.rate}%），最近 ${escH(x.off_days.map(t=>t.slice(5).replace('-','/')).join('、'))}`:'全部相同'}`:'近 60 天沒有用到，或還沒有官方檔可以對'}${x.n&&x.state==='few'?`；滿 ${r.need} 天才下結論`:''}</p>
    <p>對照：${escH(x.basis)}</p></li>`;
  el.innerHTML=`<ul class="ds-l ca">${r.rows.map(row).join('')}</ul><details class="crw-more"><summary>沒有官方數字可以對的 ${r.unchecked.length} 項</summary><ul class="ds-l ca">${
    r.unchecked.map(x=>`<li><b>${escH(x.name)}，${escH(x.use)}</b><p>${escH(x.why)}</p></li>`).join('')}</ul></details>`;}
document.addEventListener('click',async e=>{
  const b=e.target.closest('#crw-tune-m [data-m],#crw-tune [data-reset]');if(!b)return;
  const m=b.dataset.m;if(m&&b.getAttribute('aria-pressed')==='true')return;b.disabled=true;
  try{await _crwPost('/api/admin/crawler/tune',m?{mode:m}:{reset:b.dataset.reset});toast(m?'已切換':'已還原成固定值');fetchCrawler(true);}
  catch(err){toast(String(err.message||'沒有存成功'));}
  b.disabled=false;
});
/*owner-only:end*/
