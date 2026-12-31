/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
/* ── 資安面板的「登入救援檢查」與「系統升級紀錄」（站主專用） ── */
const _CTL_ST={ok:['on','已備妥'],todo:['off','要處理'],off:['on','不受影響'],unk:['unverified','無法確認']};
const _CTL_UP={ok:['on','檢查通過'],bad:['off','有項目沒過'],none:['unverified','沒有紀錄']};
const _CTL_SRC={ok:['on','來源正確'],fail:['off','來源有問題'],unk:['unverified','來源無法確認']};
const _ctlTag=(M,k)=>{const x=M[k]||M.unk||M.none;return `<span class="sec-st" data-s="${x[0]}">${x[1]}</span>`;};
function ctlRender(c){
  try{setReady(c&&c.ready);}catch(e){}
  const ex=document.getElementById('sec-ex'),up=document.getElementById('sec-up');if(!ex||!up)return;
  if(!c){ex.innerHTML=up.innerHTML='<p class="sec-none">無法讀取。</p>';return;}
  ex.innerHTML='<table><thead><tr><th>狀況與做法</th><th>狀態</th></tr></thead><tbody>'
    +c.exits.map(x=>`<tr><td>${escH(x.name)}<small>${escH(x.how)}</small>${x.note?`<small>${escH(x.note)}</small>`:''}</td><td>${_ctlTag(_CTL_ST,x.s)}</td></tr>`).join('')+'</tbody></table>';
  const u=c.up||{},L=u.list||[];
  up.innerHTML=!u.ok?'<p class="sec-none">無法讀取。</p>':!L.length?'<p class="sec-none">還沒有升級紀錄。</p>'
    :'<table><thead><tr><th>版本</th><th>升級後檢查</th></tr></thead><tbody>'+L.map(x=>`<tr><td>${escH(_secT(x.at))}　${escH(x.ver.slice(0,7))}${x.now?'（目前）':''}`
      +(x.cfg?`<small>${x.cfg==='same'?'策略設定和上一版相同':'策略設定和上一版不同'}</small>`:'')+(x.bad.length?`<small>沒通過：${escH(x.bad.join('、'))}</small>`:'')
      +(x.src.d&&x.src.s!=='ok'?`<small>${escH(x.src.d)}</small>`:'')+`</td><td>${_ctlTag(_CTL_UP,x.state)}${x.src.s?'<br>'+_ctlTag(_CTL_SRC,x.src.s):''}</td></tr>`).join('')+'</tbody></table>'
      +(u.back?`<p class="sec-help">需要退回時，到 Render 的 Deploys 對 ${escH(u.back)} 按 Rollback。</p>`:'');}
/*owner-only:end*/
