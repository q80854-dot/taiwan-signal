/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-31 資安風控「防護版本」（站主）：資料在 /api/admin/security 的 shield；開關與回上一版走 /api/admin/security/act（40e 的兩段式按鈕）。
// 狀態由伺服器判斷，缺的一律「—」；無法讀取與正常分開寫。
const _SV_ST={ok:'on',note:'off',unk:'unverified',todo:'off'};
function svRender(s){
  const box=document.getElementById('sec-sv');if(!box)return;
  if(!s){box.innerHTML='<p class="sec-none">防護版本暫時無法讀取。</p>';return;}
  const chip=(lv,t)=>`<span class="sec-st" data-s="${_SV_ST[lv]||'unverified'}">${escH(t)}</span>`;
  const d=s.defs,b=s.block,g=d&&d.got;
  let h=`<p class="sec-sv-h">${chip(s.lv,'整體：'+s.lv_name)}<span>定義版本 ${escH(d?d.ver:'—')}</span></p>`
    +'<div class="sec-tw"><table><thead><tr><th>項目</th><th>狀態</th></tr></thead><tbody>'
    +s.rows.map(r=>`<tr><td>${escH(r.name)}${r.val?'：'+escH(r.val):''}<small>${escH(r.sub)}${r.at?`（${escH(_secT(r.at))}）`:''}</small></td><td>${chip(r.lv,r.lv_name)}</td></tr>`).join('')
    +`<tr><td colspan="2">最近學到<small>${!d?'無法讀取':g?`${escH(_secT(g.at))} 新增 ${escH(String(g.n))} 條：${g.some.map(escH).join('、')}${g.n>g.some.length?' 等':''}`
      :'還沒有學到新的。至少 3 個不同網路、跨 2 天以上都出現過才會學'}</small></td></tr></tbody></table></div><div class="sec-acts">`;
  if(b){const p=b.preview||{},on=b.mode==='block';
    h+=`<div class="sec-act"><b>自動阻擋</b><p>開啟後，沒登入又達到「高」的來源暫時擋 15 分鐘。有登入的人、你近 30 天登入用過的網路、登入流程、首頁和健康檢查都不會擋。`
      +`過去 ${escH(String(p.days))} 天${on?'達到「高」的有':'如果開著，最多會擋'} ${_secN(p.src)} 個來源；`
      +(p.req==null?'請求次數與之後有沒有登入，要等這一版上線後才開始記錄，現在還算不出來。'
        :`從 ${escH(p.since.slice(5).replace('-','/'))} 點開始記錄，${on?'擋下（含開啟前試算）':'會擋下'} ${_secN(p.req)} 次請求，之後在 15 分鐘內成功登入的有 ${_secN(p.login)} 次。`)
      +`</p><div class="sec-ctl"><span class="sec-state" data-on="${on?1:0}">${b.on===false?'觀察已關閉':escH(b.name)}</span>`
      +`<button type="button" class="sec-btn" data-sec="${on?'auto_block_off':'auto_block_on'}"${on||b.on===false?'':' data-danger="1"'}${b.on===false&&!on?' disabled':''}>${on?'改回只觀察':'開啟'}</button></div></div>`;}
  else h+='<p class="sec-none">阻擋設定暫時無法讀取。</p>';
  if(d)h+=`<div class="sec-act"><b>防護定義回到上一版</b><p>最近學到的定義造成誤判時用。被拿掉的定義不會再自動學回來；內建定義不受影響。${d.vers>1?'':'目前沒有更早的版本。'}</p>`
    +`<div class="sec-ctl"><button type="button" class="sec-btn" data-sec="defs_back"${d.vers>1?'':' disabled'}>回到上一版</button></div></div>`;
  box.innerHTML=h+'</div>';}
/*owner-only:end*/
