// 2026-12-26 資安風控面板（站主，系統工具頁）：/api/admin/security（讀）與 /api/admin/security/act（處置）。
// 只顯示伺服器給的數字與狀態，缺的顯示「—」；文字一律 escH。處置按鈕兩段式確認（5 秒內再按一次才送出）。
let _secLast=null,_secBusy=false,_secRetry=0;
const _SEC_ST={on:'已啟用',off:'未啟用',unverified:'站內無法確認'};
function _secT(t){if(!t)return '—';const d=new Date(Number(t)*1000);if(isNaN(d))return '—';
  return d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});}
function _secClear(){_secLast=null;['sec-tiles','sec-acts','sec-ctl','sec-log','sec-msg'].forEach(id=>{const e=document.getElementById(id);if(e)e.innerHTML='';});
  const v=document.getElementById('sec-verdict');if(v){v.removeAttribute('data-lv');v.innerHTML='';}}
async function fetchSecurity(manual){
  const v=document.getElementById('sec-verdict');if(!v||_secBusy)return;_secBusy=true;if(manual)_secRetry=0;
  try{
    const r=await fetch('/api/admin/security',{cache:'no-store'});
    if(r.status===401){_secClear();if(typeof adLock==='function')adLock('登入已逾時，請重新登入。');
      v.innerHTML='<p class="sec-load">後台登入已逾時，請重新輸入後台密碼。</p>';return;}
    if(r.status===403){_secClear();v.innerHTML='<p class="sec-load">只有站主帳號看得到這一區。</p>';return;}
    const d=await r.json().catch(()=>({}));
    if(r.status===503&&(d.code==='load_pending'||d.pending)&&_secRetry<3){_secRetry++;
      v.innerHTML='<p class="sec-load">資料整理中，10 秒後自動再讀一次…</p>';setTimeout(()=>fetchSecurity(false),10000);return;}
    if(!r.ok){v.innerHTML='<p class="sec-load">'+escH(d.error||'暫時讀不到')+'</p>';return;}
    _secRetry=0;_secLast=d;_secRender(d);
  }catch(e){v.innerHTML='<p class="sec-load">暫時讀不到（網路或伺服器忙），稍後按「重新整理」。</p>';}
  finally{_secBusy=false;}}
function _secRender(d){
  const at=document.getElementById('sec-at');if(at)at.textContent='更新於 '+_secT(d.at)+(d.stale?'（沿用 '+_secT(d.fetched_at)+' 的資料）':'');
  const v=document.getElementById('sec-verdict'),is=d.issues||[];
  v.setAttribute('data-lv',d.level||'ok');
  v.innerHTML='<i class="sec-mark" aria-hidden="true"></i><strong>'
    +(d.level==='alert'?'有緊急狀況，請先處理':d.level==='warn'?`有 ${is.length} 項要留意`:'目前沒有異常，必要控制都已啟用')+'</strong>'
    +(is.length?'<ul>'+is.map(x=>`<li>${x.lv==='alert'?'【緊急】':''}${escH(x.text)}</li>`).join('')+'</ul>':'');
  const a=d.admin||{},g=d.guard||{},lim=g.limits||{};
  const tile=(lab,val,sub,lv)=>`<div class="sec-tile"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const mf=d.member_fail_24h;
  document.getElementById('sec-tiles').innerHTML=
    tile('後台密碼輸錯',a.enabled?escH(String(a.recent??'—'))+' 次':'—',a.enabled?`近 ${escH(String(a.window_min||15))} 分鐘；鎖定中的來源 ${escH(String(a.locked||0))} 個`+(a.global_locked?'；全域鎖定中':''):'後台第二層密碼沒有開啟',a.global_locked?'alert':a.locked?'warn':'')
    +tile('會員登入失敗',mf==null?'—':escH(String(mf))+' 次',mf==null?'登入紀錄讀不到':`近 24 小時（${escH(String(d.member_fail_warn||20))} 次以上要留意）`,mf!=null&&mf>=(d.member_fail_warn||20)?'warn':'')
    +tile('封鎖中的來源',escH(String(g.banned_now??'—'))+' 個',`5 分鐘內被拒超過 ${escH(String(lim.ban_denies||'—'))} 次就封鎖 ${escH(String(Math.round((lim.ban_secs||0)/60)))} 分鐘`,g.banned_now?'warn':'')
    +tile('被限流',escH(String(g.limited??'—'))+' 次',`系統這次啟動後；每 IP 每分鐘 ${escH(String(lim.rate||'—'))} 次、重查詢 ${escH(String(lim.heavy||'—'))} 次`,'');
  const st=lim.strict,sn=(g.strict||{}),nm=(g.normal||{});
  document.getElementById('sec-acts').innerHTML=
    `<div class="sec-act"><b>嚴格防護</b><p>被大量掃描或攻擊時開啟：每 IP 每分鐘 ${escH(String(nm.rate))} → ${escH(String(sn.rate))} 次、重查詢 ${escH(String(nm.heavy))} → ${escH(String(sn.heavy))} 次、被拒 ${escH(String(sn.ban_denies))} 次就封鎖 ${escH(String(Math.round((sn.ban_secs||0)/60)))} 分鐘。到時間自動恢復；一般使用者正常瀏覽不受影響。</p>`
      +`<div class="sec-ctl"><span class="sec-state" data-on="${st?1:0}">${st?'開啟中，到 '+escH(_secT(g.strict_until)):'目前一般防護'}</span>`
      +(st?'<button type="button" class="sec-btn" data-sec="strict_off">關閉</button>'
          :'<select id="sec-hours" aria-label="嚴格防護開啟幾小時">'+[1,3,6,12,24].map(h=>`<option value="${h}"${h===3?' selected':''}>${h} 小時</option>`).join('')+'</select><button type="button" class="sec-btn" data-sec="strict_on" data-danger="1">開啟</button>')
      +'</div></div>'
    +`<div class="sec-act"><b>解除所有暫時封鎖</b><p>自己或合作夥伴被誤擋時用。目前封鎖中 ${escH(String(g.banned_now||0))} 個來源。</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="clear_bans"${g.banned_now?'':' disabled'}>解除</button></div></div>`
    +`<div class="sec-act"><b>解除後台密碼鎖定</b><p>你在別台裝置輸錯被鎖時用；解除後失敗次數重新計算，上限不變。${a.locked||a.global_locked?'':'目前沒有鎖定。'}</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="clear_admin_locks"${a.locked||a.global_locked?'':' disabled'}>解除</button></div></div>`
    +`<div class="sec-act"><b>登出所有後台登入</b><p>懷疑後台登入外洩、換裝置或遺失手機時用。包含這個瀏覽器，之後要重新輸入後台密碼。</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="revoke_admin" data-danger="1">全部登出</button></div></div>`;
  const C=d.controls||[];
  document.getElementById('sec-ctl').innerHTML=C.length?'<table><thead><tr><th>項目</th><th>狀態</th></tr></thead><tbody>'
    +C.map(c=>`<tr><td>${escH(c.name)}${c.status!=='on'&&c.how?'<small>'+escH(c.how)+'</small>':''}</td><td><span class="sec-st" data-s="${escH(c.status)}">${escH(_SEC_ST[c.status]||'—')}</span></td></tr>`).join('')
    +'</tbody></table>':'<p class="sec-none">—</p>';
  const L=d.log||[];
  document.getElementById('sec-log').innerHTML=L.length?L.map(x=>`<li><time>${escH(_secT(x.at))}</time><span><b>${escH(x.name||x.action||'')}</b>：${escH(x.note||'')}${x.ok===false?'（沒有完成）':''}</span></li>`).join('')
    :'<li class="sec-none">還沒有處置紀錄。</li>';}
const _secArm={};
async function _secDo(btn){const act=btn.dataset.sec,msg=document.getElementById('sec-msg');
  if(!_secArm[act]){Object.keys(_secArm).forEach(k=>{clearTimeout(_secArm[k].t);if(_secArm[k].b){_secArm[k].b.removeAttribute('data-armed');_secArm[k].b.textContent=_secArm[k].lab;}delete _secArm[k];});
    _secArm[act]={b:btn,lab:btn.textContent,t:setTimeout(()=>{btn.removeAttribute('data-armed');btn.textContent=_secArm[act]?_secArm[act].lab:btn.textContent;delete _secArm[act];},5000)};
    btn.setAttribute('data-armed','1');btn.textContent='再按一次確認';if(msg){msg.removeAttribute('data-k');msg.textContent='5 秒內再按一次才會執行。';}return;}
  clearTimeout(_secArm[act].t);delete _secArm[act];btn.disabled=true;btn.removeAttribute('data-armed');btn.textContent='處理中…';
  const body={action:act};if(act==='strict_on'){const s=document.getElementById('sec-hours');body.hours=Number(s?s.value:3);}
  try{const r=await fetch('/api/admin/security/act',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(body)});
    let j={};try{j=await r.json();}catch(e){}
    if(r.status===401){_secClear();if(typeof adLock==='function')adLock(act==='revoke_admin'?'已登出所有後台登入，請重新輸入後台密碼。':'登入已逾時，請重新登入。');return;}
    if(!r.ok){if(msg){msg.setAttribute('data-k','err');msg.textContent=j.error||j.msg||(r.status===403?'沒有權限':'處置沒有完成');}}
    else{if(msg){msg.removeAttribute('data-k');msg.textContent=j.msg||'已完成';}
      if(act==='revoke_admin'){_secClear();if(typeof adLock==='function')adLock('已登出所有後台登入，請重新輸入後台密碼。');return;}}
  }catch(e){if(msg){msg.setAttribute('data-k','err');msg.textContent='連線不穩，處置可能沒有送出；請重新整理確認。';}}
  _secBusy=false;fetchSecurity(true);}
document.addEventListener('click',e=>{const b=e.target.closest('#sec-panel [data-sec]');if(b&&!b.disabled)_secDo(b);});
