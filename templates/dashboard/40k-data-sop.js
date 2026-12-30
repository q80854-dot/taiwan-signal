/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-28 資料作業流程 40k：每種資料到了沒、核對結果、下一步（流程全文在 docs/ops/DATA_SOP.md）。
async function dsLoad(){const el=document.getElementById('ds-out'),n=document.getElementById('ds-n');if(!el)return;const g=_sessGen;
  if(!el.innerHTML)el.innerHTML='<p class="crw-none">讀取中…</p>';
  let j=null;try{const r=await fetch('/api/admin/data-sop',{cache:'no-store'});j=await r.json();if(!r.ok)throw 0;}catch(e){if(g===_sessGen)el.innerHTML='<p class="mi-bad">狀態暫時無法讀取，請再試一次。</p>';return;}
  if(g!==_sessGen)return;
  if(n)n.textContent=j.n_late||j.n_fail?[j.n_late?`${j.n_late} 項還沒到`:'',j.n_fail?`${j.n_fail} 項沒通過核對`:''].filter(Boolean).join('、'):j.error.length?'':'目前沒有要處理的';
  const md=s=>s?String(s).slice(5).replace('-','/'):'—';
  const at=x=>x.arrived?`${md(x.date)} ${x.arrived} 上站`:x.date?`${md(x.date)} 的資料，沒有記到上站時間`:x.check_n?`已載入 ${Number(x.check_n).toLocaleString()} 檔`:'還沒有資料';
  const row=x=>`<li><b>${escH(x.name)}</b><span class="dq s-${escH(x.state)}">${escH(x.state_zh)}</span><span class="dq s-${escH(x.check)}">核對${x.check==='none'?'：還沒做':'：'+escH(x.check_zh)}</span>
    <small>${escH(at(x))}；表列 ${escH(x.plan)}${x.usual?`，平常 ${escH(x.usual)}（近 ${x.days} 天）`:''}</small>${x.check_note?`<small class="bad">${escH(x.check_note)}</small>`:''}${x.next?`<p>${escH(x.next)}</p>`:''}</li>`;
  el.innerHTML=(j.error.length?`<p class="mi-bad">這幾組無法讀取，不代表沒有問題：${j.error.map(escH).join('、')}。</p>`:'')+(j.rows.length?`<ul class="ds-l">${j.rows.map(row).join('')}</ul>`:'');}
/*owner-only:end*/
