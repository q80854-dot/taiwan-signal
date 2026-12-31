/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-31 站主驗收表：13 項標準與目前實際數字，資料來自 /api/admin/acceptance。沒量過或讀不到照實寫，不當成達成。
const _ACC_ST={met:['on','達成'],missed:['off','未達成'],short:['unverified','紀錄不足'],none:['unverified','還沒量過'],unk:['unverified','無法讀取']};
async function accLoad(){
  const el=document.getElementById('acc-box');if(!el)return;let d=null;
  try{const r=await fetch('/api/admin/acceptance',{cache:'no-store'});if(r.ok)d=await r.json();}catch(e){}
  if(!d||!d.rows){el.innerHTML='<p class="rs-no">驗收表暫時無法讀取，請稍後按「重新整理」。</p>';return;}
  const miss=d.rows.filter(x=>x.status==='missed').length;
  el.innerHTML=`<p class="acc-sum"><b>${d.n} 項中 ${d.met} 項達成</b>${miss?`，${miss} 項未達成`:''}　<span>${escH(d.at)}</span></p>
    <div class="acc-wrap"><table class="acc-t"><thead><tr><th>項目與標準</th><th>目前</th><th>結果</th></tr></thead><tbody>${d.rows.map(x=>{const s=_ACC_ST[x.status]||_ACC_ST.unk;
      return `<tr><td><b>${escH(x.name)}</b><small>${escH(x.target)}</small></td><td>${escH(x.value)}${x.period&&x.period!=='—'?`<small>${escH(x.period)}</small>`:''}<small>${escH(x.how)}</small></td><td><span class="sec-st" data-s="${s[0]}">${s[1]}</span></td></tr>`;}).join('')}</tbody></table></div>`;
}
/*owner-only:end*/
