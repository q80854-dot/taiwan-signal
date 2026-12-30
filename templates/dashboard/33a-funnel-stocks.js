/*owner-only:start*/
// 2026-12-26 漏斗逐檔（站主唯讀）：每一關刷掉哪些股票、一檔股票最近停在哪一關。
// 訊號頁會定時重畫；這一塊用同一個節點掛回去，輸入到一半的代號與查詢結果不會被洗掉。
var _s8Why=null;
function s8WhyMount(){
  const at=document.getElementById('s8-why-at');if(!at)return;
  if(!_s8Why){
    _s8Why=document.createElement('div');_s8Why.id='s8-why';
    _s8Why.innerHTML='<form onsubmit="s8WhyGo(event)"><label for="s8-why-in">查一檔停在哪一關</label><input id="s8-why-in" inputmode="text" autocomplete="off" maxlength="7" placeholder="股票代號"><button class="btn sm" type="submit">查詢</button></form>'
      +'<div id="s8-why-out" role="status"></div><details id="s8-why-run" ontoggle="if(this.open)s8WhyRun()"><summary>候選股票明細</summary><div id="s8-why-list"></div></details>';
  }
  const f=_s8Why._f;at.replaceWith(_s8Why);
  if(f){const i=_s8Why.querySelector('input');i.focus({preventScroll:true});try{i.setSelectionRange(f[0],f[1]);}catch(e){}}
  const d=_s8Why.querySelector('#s8-why-run');if(d.open&&_s8Why._rid!==window._s8FRid)s8WhyRun();
}
/* 重畫前先記住游標（s8Draw 會整塊換掉） */
document.addEventListener('selectionchange',()=>{if(!_s8Why||!_s8Why.isConnected)return;const i=_s8Why.querySelector('input');_s8Why._f=document.activeElement===i?[i.selectionStart,i.selectionEnd]:null;});
async function _s8WhyGet(q){
  try{const r=await fetch('/api/admin/scan_funnel/stocks?'+q,{cache:'no-store'});const j=await r.json().catch(()=>null);
    if(!r.ok)return {err:(j&&j.error)||'讀取失敗（HTTP '+r.status+'）'};return {j};}
  catch(e){return {err:'連線失敗，請稍後再試'};}
}
const _s8Sc=(a,b)=>a==null?'':b==null||b===a?`分數 ${v5F(a,0)}`:`分數 ${v5F(a,0)} 調整後 ${v5F(b,0)}`;
async function s8WhyGo(ev){
  ev.preventDefault();const code=_s8Why.querySelector('input').value.trim().toUpperCase(),o=_s8Why.querySelector('#s8-why-out');
  if(!/^\d{4,6}[A-Z]?$/.test(code)){o.innerHTML='<p>請輸入 4 到 6 碼的股票代號，例如 2330。</p>';return;}
  const n=_s8Why._n=(_s8Why._n||0)+1;o.innerHTML='<p>查詢中…</p>';
  const x=await _s8WhyGet('code='+encodeURIComponent(code));if(n!==_s8Why._n)return;
  if(x.err){o.innerHTML=`<p>${v5E(x.err)}</p>`;return;}
  const j=x.j,rows=j.rows||[];
  o.innerHTML=!j.days?'<p>還沒有掃描紀錄。</p>':rows.length?`<p><b>${v5E(j.name||'')} ${v5E(j.code)}</b>，近 ${v5F(j.days,0)} 個資料日有 ${v5F(new Set(rows.map(r=>r.date)).size,0)} 天的紀錄。沒列出的日子，是停在日線初判，或被規則擋下但沒有抽樣記錄到。</p><ul>`
    +rows.map(r=>`<li><b>${v5E(r.stage)}</b>　${v5E(String(r.date).slice(5).replace('-','/'))} ${v5E(r.slot)}${r.side?'　'+v5E(r.side)+'方':''}　${_s8Sc(r.raw,r.final)}<small>${v5E(r.note)}</small></li>`).join('')+'</ul>'
    :`<p><b>${v5E(j.code)}</b> 近 ${v5F(j.days,0)} 個資料日（${v5E(j.since)} 起）都沒有逐檔紀錄。可能是停在日線初判、被規則擋下但沒有抽樣到、日 K 不是最新，或代號不在股票清單；這幾種情況系統只記檔數。</p>`;
}
async function s8WhyRun(){
  const o=_s8Why.querySelector('#s8-why-list'),rid=window._s8FRid;_s8Why._rid=rid;
  if(!rid){o.innerHTML='<p>這次掃描沒有批次代號，無法逐檔對應。</p>';return;}
  o.innerHTML='<p>讀取中…</p>';const x=await _s8WhyGet('run_id='+encodeURIComponent(rid));if(rid!==_s8Why._rid)return;
  if(x.err){_s8Why._rid=undefined;o.innerHTML=`<p>${v5E(x.err)}</p>`;return;}
  const g=x.j.groups||[];
  o.innerHTML=g.length?g.map(k=>`<details><summary>${v5E(k.label)}：${v5F(k.rows.length,0)} 檔</summary><p>${v5E(k.note)}</p><ul>${k.rows.map(r=>`<li><b>${v5E(r.name||'')} ${v5E(r.code)}</b>　${v5E(r.side)}方　${_s8Sc(r.raw,r.final)}</li>`).join('')}</ul></details>`).join(''):'<p>這批沒有候選。</p>';
}
/*owner-only:end*/
