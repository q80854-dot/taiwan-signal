/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-28 數字核對 40j：官方數字彼此對不上的清單；站主可以放行目前這個值。
async function caLoad(){const el=document.getElementById('ca-out'),n=document.getElementById('ca-n');if(!el)return;const g=_sessGen;
  if(!el.innerHTML)el.innerHTML='<p class="crw-none">核對中…</p>';
  let j=null;try{const r=await fetch('/api/admin/content-audit',{cache:'no-store'});j=await r.json();if(!r.ok)throw 0;}catch(e){if(g===_sessGen)el.innerHTML='<p class="mi-bad">核對結果暫時無法讀取，請再試一次。</p>';return;}
  if(g!==_sessGen)return;
  const K={revenue:'月營收',income:'損益表',balance:'資產負債表',valuation:'估值',inst:'上櫃法人'},c=j.checked||{},no=Object.keys(K).filter(k=>!c[k]);
  if(n)n.textContent=j.mode==='off'?'目前關閉':`先不顯示 ${j.n_hold} 項${j.mode==='record'?'（目前只記錄，不影響會員）':''}`;
  const row=x=>`<li><b>${escH(x.code)}　${escH(x.label)}</b>${x.action!=='hold'?'<span class="dq s-wait">照常顯示</span>':`<button type="button" class="btn" onclick="caSet('${jsA(x.code)}','${jsA(x.field)}','${jsA(x.id)}',${!x.released},this)">${x.released?'收回放行':'放行'}</button>`}<p>${escH(x.rule_zh)}</p><small>${escH(x.why)}${x.period?`，${escH(x.period)}`:''}</small></li>`;
  const H=j.rows.filter(x=>x.action==='hold'),N=j.rows.filter(x=>x.action!=='hold'),tb=a=>`<ul class="ds-l ca">${a.map(row).join('')}</ul>`;
  el.innerHTML=`<p class="ca-sum">已核對：${Object.keys(K).filter(k=>c[k]).map(k=>`${K[k]} ${Number(c[k]).toLocaleString()} 檔`).join('、')||'還沒有資料'}。${no.length?`還沒載入、未核對：${no.map(k=>K[k]).join('、')}。`:''}</p>`
    +(j.guard.length?`<p class="mi-bad">這些規則一次命中太多檔，可能是官方改了格式，先不擋：${j.guard.map(k=>escH((j.counts[k]||{}).name||k)).join('、')}。</p>`:'')
    +(H.length?tb(H):'<p class="crw-none">目前沒有需要先隱藏的數字。</p>')
    +(N.length?`<details class="r-more"><summary>只提醒、照常顯示（${j.total>j.rows.length?'前 '+N.length:N.length} 項）</summary>${tb(N)}</details>`:'')+caCross(j.cross);}
// 2026-12-30：同一個數字存在兩個地方，每天早上 07:27 對一次。
function caCross(c){if(!c)return '<p class="ca-sum">兩處數字比對：還沒有紀錄，每天 07:27 比對一次。</p>';
  return `<p class="ca-sum">兩處數字比對（${_crwTime(c.at)}）</p><ul class="ds-l ca">${c.rows.map(r=>`<li><b>${escH(r.name)}</b><span class="dq ${r.n_bad?'s-fail':r.skip||!r.checked?'s-wait':'s-ok'}">${r.n_bad?`${r.n_bad} 檔不一致`:r.skip?(r.checked?'沒有比完整':'不能比'):r.checked?'一致':'不能比'}</span><p>${r.basis?`${escH(r.basis)}，`:''}比了 ${Number(r.checked).toLocaleString()} 檔${r.skip?`；${escH(r.skip)}`:''}</p>${r.bad.length?`<small>${r.bad.map(b=>`${escH(b.code)}：${escH(b.why)}`).join('<br>')}${r.n_bad>r.bad.length?`<br>另有 ${r.n_bad-r.bad.length} 檔`:''}</small>`:''}</li>`).join('')}</ul>`;}
async function caSet(code,field,id,on,b){if(b.disabled)return;b.disabled=true;
  try{const r=await fetch('/api/admin/content-audit/release',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify({code,field,id,on})}),j=await r.json();if(!r.ok)throw new Error(j.error||'沒有存成功');toast(on?'已放行，會員端會顯示這個數字':'已收回');caLoad();}
  catch(e){b.disabled=false;toast(String(e.message||'沒有存成功'));}}
/*owner-only:end*/
