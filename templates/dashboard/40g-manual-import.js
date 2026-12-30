/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-27 手動匯入官方檔案 40g（站主決定 A5）：選檔 → 伺服器檢查並列出差異 → 站主確認才寫入。只給站主。
let _miBuf=null;
const _miN=v=>v==null?'—':Number(v).toLocaleString();
function _miSay(h){const e=document.getElementById('mi-out');if(e)e.innerHTML=h;}
async function _miSend(q){const r=await fetch('/api/admin/manual_import'+q,{method:'POST',headers:{'Content-Type':'application/octet-stream','X-TS':'1'},body:_miBuf});
  let j={};try{j=await r.json();}catch(e){}
  if(!r.ok)throw new Error(j.error||(r.status===401||r.status===403?'請先登入後台再試一次':'沒有完成，請再試一次'));return j;}
async function miPick(inp){const f=inp.files&&inp.files[0];inp.value='';if(!f)return;
  if(f.size>4*1024*1024){_miBuf=null;_miSay('<p class="mi-bad">檔案超過 4 MB。證交所的分類請選「全部（不含權證、牛熊證、可展延牛熊證）」。</p>');return;}
  _miSay('<p class="crw-none">檢查檔案中…</p>');
  try{const g=_sessGen;_miBuf=await f.arrayBuffer();const j=await _miSend('');if(g===_sessGen)_miView(j);}
  catch(e){_miBuf=null;_miSay(`<p class="mi-bad">${escH(e.message||'檔案讀不出來')}</p>`);}}
function _miView(j){const day=escH(j.date);
  const rows=(j.sample||[]).map(s=>`<tr><th scope="row">${escH((s.code?s.code+' ':'')+(s.name||''))}</th><td>${_miN(s.old)}</td><td>${_miN(s.new)}</td></tr>`).join('');
  _miSay(`<div class="mi-card"><p class="mi-ttl"><b>${escH(j.kind_zh)}</b><span>${day}</span></p>`
    +`<p>檔案有 ${_miN(j.rows)} ${j.kind==='inst'?'檔股票':'類法人'}。${j.todo?`和目前資料比，會補上 <b>${_miN(j.added)}</b>、更正 <b>${_miN(j.changed)}</b>。`:'內容和目前的資料完全相同，不用匯入。'}</p>`
    +(rows&&j.todo?`<div class="mi-tw"><table><caption>${j.kind==='inst'?'差異最大項目幾檔（三大法人合計，張）':'未平倉淨額，'+escH(j.unit)}</caption><thead><tr><th scope="col"></th><th scope="col">目前</th><th scope="col">檔案</th></tr></thead><tbody>${rows}</tbody></table></div>`:'')
    +(j.todo?`<div class="mi-act"><button type="button" class="btn mi-go" onclick="miApply('${jsA(j.sha)}',this)">確認匯入 ${day}</button><button type="button" class="btn" onclick="miCancel()">取消</button></div>`:'')+'</div>');}
function miCancel(){_miBuf=null;_miSay('');}
async function miApply(sha,b){if(!_miBuf||b.disabled)return;b.disabled=true;b.textContent='匯入中…';
  try{const j=await _miSend('?sha='+encodeURIComponent(sha));_miBuf=null;_miSay(`<p class="mi-ok">已匯入 ${escH(j.date)} ${escH(j.kind_zh)}：補上 ${_miN(j.added)}、更正 ${_miN(j.changed)}。${j.note?escH(j.note)+'。':''}</p>`);}
  catch(e){b.disabled=false;b.textContent='再試一次';toast(String(e.message||'沒有匯入'));}}
/*owner-only:end*/
