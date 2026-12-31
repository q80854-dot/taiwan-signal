/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-26 資安風控面板（站主，系統工具頁）：/api/admin/security（讀）與 /api/admin/security/act（處置）。
// 只顯示伺服器給的數字與狀態，缺的顯示「—」；文字一律 escH。處置按鈕兩段式確認（5 秒內再按一次才送出）。
let _secLast=null,_secBusy=false,_secRetry=0;
const _SEC_ST={on:'已啟用',off:'未啟用',unverified:'站內無法確認'};
function _secT(t){if(!t)return '—';const d=new Date(Number(t)*1000);if(isNaN(d))return '—';
  return d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});}
function _secClear(){_secLast=null;if(typeof dgTodo==='function')dgTodo('sec',0);['sec-tiles','sec-lw','sec-pr','sec-acts','sec-ctl','sec-log','sec-opsv','sec-ops','sec-msg','sec-su','sec-cf','sec-lr','sec-sv'].forEach(id=>{const e=document.getElementById(id);if(e)e.innerHTML='';});_suEnr=false;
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
    if(!r.ok){v.innerHTML='<p class="sec-load">'+escH(d.error||'暫時無法讀取')+'</p>';if(typeof dgTodo==='function')dgTodo('sec',null);return;}
    _secRetry=0;_secLast=d;_secRender(d);
  }catch(e){v.innerHTML='<p class="sec-load">暫時無法讀取（網路或伺服器忙），稍後按「重新整理」。</p>';if(typeof dgTodo==='function')dgTodo('sec',null);}
  finally{_secBusy=false;}}
function _secRender(d){
  const at=document.getElementById('sec-at');if(at)at.textContent='更新於 '+_secT(d.at)+(d.stale?'（沿用 '+_secT(d.fetched_at)+' 的資料）':'');
  const v=document.getElementById('sec-verdict'),is=d.issues||[];
  v.setAttribute('data-lv',d.level||'ok');
  v.innerHTML='<i class="sec-mark" aria-hidden="true"></i><strong>'
    +(d.level==='alert'?'有緊急狀況，請先處理':d.level==='warn'?`有 ${is.length} 項要處理`:'今天防護正常')+'</strong>'
    +(is.length?'<ul>'+is.map(x=>`<li>${x.lv==='alert'?'【緊急】':''}${escH(x.text)}</li>`).join('')+'</ul>':'');
  const a=d.admin||{},g=d.guard||{},lim=g.limits||{};
  const tile=(lab,val,sub,lv)=>`<div class="sec-tile"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const mf=d.member_fail_24h;
  document.getElementById('sec-tiles').innerHTML=
    tile('後台密碼輸錯',a.enabled?escH(String(a.recent??'—'))+' 次':'—',a.enabled?`近 ${escH(String(a.window_min||15))} 分鐘；鎖定中的來源 ${escH(String(a.locked||0))} 個`+(a.global_locked?'；全域鎖定中':''):'後台第二層密碼沒有開啟',a.global_locked?'alert':a.locked?'warn':'')
    +tile('會員登入失敗',mf==null?'—':escH(String(mf))+' 次',mf==null?'登入紀錄無法讀取':`近 24 小時（${escH(String(d.member_fail_warn||20))} 次以上要留意）`,mf!=null&&mf>=(d.member_fail_warn||20)?'warn':'')
    +tile('封鎖中的來源',escH(String(g.banned_now??'—'))+' 個',`5 分鐘內被拒超過 ${escH(String(lim.ban_denies||'—'))} 次就封鎖 ${escH(String(Math.round((lim.ban_secs||0)/60)))} 分鐘`,g.banned_now?'warn':'')
    +tile('被限流',escH(String(g.limited??'—'))+' 次',`系統這次啟動後；每 IP 每分鐘 ${escH(String(lim.rate||'—'))} 次、重查詢 ${escH(String(lim.heavy||'—'))} 次`,'')
    +_secLwTile(d.logins,tile);
  document.getElementById('sec-lw').innerHTML=_secLw(d.logins);
  {const pr=document.getElementById('sec-pr');if(pr)pr.innerHTML=_secPr(d);}
  if(typeof dgBadge==='function')dgBadge('sec',d.level==='alert'||d.level==='warn'?is.length:0,d.level==='alert'?'alert':'warn');
  if(typeof dgTodo==='function')dgTodo('sec',is.map(x=>({lv:x.lv==='alert'?'alert':'warn',b:x.text,go:'#sec-verdict'})));
  if(typeof ctlRender==='function')ctlRender(d.control);
  if(typeof slRender==='function')slRender(d.learn);
  if(typeof svRender==='function')svRender(d.shield);
  suPanel();
  if(typeof dgFoldInit==='function'){dgFoldInit();if((d.logins||{}).pending_trust&&typeof dgOpen==='function')dgOpen(document.querySelector('#sec-panel .sec-lw'));}   // 有待確認的可疑登入：手機上直接攤開
  const st=lim.strict,sn=(g.strict||{}),nm=(g.normal||{});
  document.getElementById('sec-acts').innerHTML=
    `<div class="sec-act"><b>嚴格防護</b><p>被大量掃描或攻擊時開啟：每 IP 每分鐘 由 ${escH(String(nm.rate))} 次改為 ${escH(String(sn.rate))} 次、重查詢 由 ${escH(String(nm.heavy))} 次改為 ${escH(String(sn.heavy))} 次、被拒 ${escH(String(sn.ban_denies))} 次就封鎖 ${escH(String(Math.round((sn.ban_secs||0)/60)))} 分鐘。到時間自動恢復；一般使用者正常瀏覽不受影響。</p>`
      +`<div class="sec-ctl"><span class="sec-state" data-on="${st?1:0}">${st?'開啟中，到 '+escH(_secT(g.strict_until)):'目前一般防護'}</span>`
      +(st?'<button type="button" class="sec-btn" data-sec="strict_off">關閉</button>'
          :'<select id="sec-hours" aria-label="嚴格防護開啟幾小時">'+[1,3,6,12,24].map(h=>`<option value="${h}"${h===3?' selected':''}>${h} 小時</option>`).join('')+'</select><button type="button" class="sec-btn" data-sec="strict_on" data-danger="1">開啟</button>')
      +'</div></div>'
    +`<div class="sec-act"><b>解除所有暫時封鎖</b><p>自己或合作夥伴被誤擋時用。目前封鎖中 ${escH(String(g.banned_now||0))} 個來源。</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="clear_bans"${g.banned_now?'':' disabled'}>解除</button></div></div>`
    +`<div class="sec-act"><b>解除後台密碼鎖定</b><p>你在別台裝置輸錯被鎖時用；解除後失敗次數重新計算，上限不變。${a.locked||a.global_locked?'':'目前沒有鎖定。'}</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="clear_admin_locks"${a.locked||a.global_locked?'':' disabled'}>解除</button></div></div>`
    +`<div class="sec-act"><b>登出所有後台登入</b><p>懷疑後台登入外洩、換裝置或遺失手機時用。包含這個瀏覽器，之後要重新輸入後台密碼。</p><div class="sec-ctl"><button type="button" class="sec-btn" data-sec="revoke_admin" data-danger="1">全部登出</button></div></div>`;
  const C=d.controls||[];
  document.getElementById('sec-ctl').innerHTML=C.length?'<table><thead><tr><th>項目</th><th>狀態</th></tr></thead><tbody>'
    +C.map(c=>`<tr><td>${escH(c.name)}${c.status!=='on'&&c.how?'<small>'+escH(c.how)+'</small>':''}${c.href==='/trading'?'<small><a href="/trading" onclick="deskOpen(event)">打開下單台</a></small>':''}</td><td><span class="sec-st" data-s="${escH(c.status)}">${escH(c.zh||_SEC_ST[c.status]||'—')}</span></td></tr>`).join('')
    +'</tbody></table>':'<p class="sec-none">—</p>';
  const L=d.log||[];
  document.getElementById('sec-log').innerHTML=L.length?L.map(x=>`<li><time>${escH(_secT(x.at))}</time><span><b>${escH(x.name||x.action||'')}</b>：${escH(x.note||'')}${x.ok===false?'（沒有完成）':''}</span></li>`).join('')
    :'<li class="sec-none">還沒有處置紀錄。</li>';
  _secOps(d.ops);_secCf(d.confirm);}
// 12/27 重大操作本人確認（op_confirm.panel）：最近通知過的操作與你的回覆
const _SEC_CF={open:'notice',mine:'normal',notmine:'suspicious'};
function _secCf(c){const u=document.getElementById('sec-cf');if(!u)return;
  if(!c){u.innerHTML='<p class="sec-none">確認紀錄暫時無法讀取。</p>';return;}
  const R=c.rows||[];
  u.innerHTML=(c.mail_ready?'':'<p class="sec-none">還沒設定寄件信箱（Render 的 BACKUP_SMTP_USER／BACKUP_SMTP_PASS），目前只會送 Telegram。</p>')
    +'<div class="sec-ctl"><button type="button" class="sec-btn" data-sec="confirm_test">寄一封測試確認信</button></div>'
    +(R.length?'<ul class="sec-llog">'+R.map(x=>`<li><time>${escH(_secT(x.at))}</time><span class="sec-lchip" data-lv="${_SEC_CF[x.state]||'notice'}">${escH(x.state_name||'—')}</span>`
      +`<span>${escH(x.label||'—')}，${escH(x.dev_kind||'—')}</span><span class="sec-lsub">信：${escH(x.mail)}，Telegram：${x.tg?'已送出':'沒有送出'}</span></li>`).join('')+'</ul>'
      :'<p class="sec-none">還沒有重大操作。</p>');}
// 12/27 站主操作紀錄（owner_audit）：每一筆都簽章串接，改動或刪除都驗得出來
function _secOps(o){
  const v=document.getElementById('sec-opsv'),u=document.getElementById('sec-ops');if(!v||!u)return;
  if(!o){v.textContent='操作紀錄暫時無法讀取。';u.innerHTML='';return;}
  const a=o.audit||{},R=o.recent||[];
  v.textContent=(a.ok===true?`完整：${a.rows} 筆都沒有被改動或刪除`:a.ok===false?`驗證不通過：第 ${a.broken_at??'—'} 筆起對不上`:'這次無法確認完整性，稍後再看')
    +(a.old_key?`（其中 ${a.old_key} 筆是更換登入金鑰以前的，只能驗證順序）`:'')+'。登入、掃描、補發、處置都會記，不能修改或刪除。';
  const pt=document.getElementById('sec-pts');if(pt)pt.innerHTML=(o.points||[]).map(p=>`<li><time>${escH(p.day.slice(5).replace('-','/'))}</time><span>第 ${escH(String(p.n))} 筆</span><code>${escH(p.code)}</code></li>`).join('')||'<li>最近 14 天沒有操作。</li>';
  u.innerHTML=R.length?R.map(x=>`<li><time>${escH(String(x.at||'—').slice(5,16))}</time><span><b>${escH(x.name||x.action||'')}</b>${x.result&&x.result!=='ok'?'：沒有成功':''}</span></li>`).join('')
    :'<li class="sec-none">還沒有操作紀錄。</li>';}
// 12/26 登入偵測與分析（login_watch.summary）：缺的一律「—」，不補 0
const _SEC_MAIL={queued:'已寄通知信',skip_mode:'依設定不寄',skip_gap:'剛寄過，間隔內不重寄',skip_cap:'今天寄信已達上限',
  no_mail:'沒有寄件設定',no_addr:'沒有信箱',baseline_skip:'建立基準，不寄'};
const _SEC_LV={normal:'常用',notice:'新環境',suspicious:'可疑',baseline:'建立基準'};
function _secN(v){return v==null?'—':escH(String(v));}
function _secLwTile(L,tile){if(!L)return tile('可疑登入','—','登入偵測資料無法讀取','');
  const o=(L.today||{}).owner||{},m=(L.today||{}).member||{};const os=L.owner_susp_24h||0;
  return tile('可疑登入',`${_secN(os)}／${_secN(m.suspicious)}`,'站主近 24 小時（未確認）／會員今天',os?'alert':(m.suspicious||0)>=3?'warn':'');}
function _secLw(L){
  if(!L)return '<p class="sec-none">登入偵測資料無法讀取。</p>';
  const T=L.today||{},Wk=L.week||{},to=T.owner||{},tm=T.member||{},wo=Wk.owner||{},wm=Wk.member||{};
  const k=(lab,val,sub,lv)=>`<div class="sec-lk"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const pct=v=>v==null?'—':escH(String(v))+'%';
  let h='<div class="sec-lks">'
    +k('站主今天登入',_secN(to.total)+' 次',`新環境 ${_secN(to.notice)}，可疑 ${_secN(to.suspicious)}`,(to.suspicious||0)?'alert':(to.notice||0)?'warn':'')
    +k('會員今天登入',_secN(tm.total)+' 次',`新環境 ${_secN(tm.notice)}，可疑 ${_secN(tm.suspicious)}`,(tm.suspicious||0)>=3?'warn':'')
    +k('近 7 天非常用比例',pct(wm.risky_pct)+'／'+pct(wo.risky_pct),'會員／站主（新環境＋可疑 ÷ 已判定）','')
    +k('近 7 天通知信',_secN(((wo.mail_sent||0)+(wm.mail_sent||0)))+' 封',`失敗 ${_secN((wo.mail_fail||0)+(wm.mail_fail||0))}，`+(L.mail_ready?'寄件已設定':'<em>尚未設定寄件</em>'),L.mail_ready?((wo.mail_fail||0)+(wm.mail_fail||0)?'warn':''):'warn')
    +k('站主常用環境',L.known?_secN(L.known.devices)+' 台':'—',L.known?`網段 ${_secN(L.known.nets)} 個，累積 ${_secN(L.known.logins)} 次登入`:'無法讀取','')
    +'</div>';
  const D=L.days||[];
  if(D.length){const mx=Math.max(1,...D.map(x=>(x.owner||0)+(x.member||0)));
    h+='<figure class="sec-lbar" aria-label="近 14 天每日登入次數"><figcaption>近 14 天每日登入（深色＝新環境或可疑）</figcaption><div class="sec-lbars">'
      +D.map(x=>{const t=(x.owner||0)+(x.member||0),r=Math.min(t,x.risky||0);
        return `<div class="sec-lb" title="${escH(x.d)}：${t} 次，非常用 ${r} 次"><i style="height:${Math.round(t/mx*100)}%"><u style="height:${t?Math.round(r/t*100):0}%"></u></i><small>${escH(x.d.slice(8))}</small></div>`;}).join('')
      +'</div></figure>';}
  const S=wo.signals||{},SM=wm.signals||{},WT=L.weights||{};
  h+='<div class="sec-tw"><table class="sec-lsig"><thead><tr><th>訊號（近 7 天）</th><th>權重</th><th>站主</th><th>會員</th></tr></thead><tbody>'
    +Object.keys(WT).map(n=>`<tr><td>${escH(n)}</td><td>${escH(String(WT[n]))}</td><td>${_secN(S[n])}</td><td>${_secN(SM[n])}</td></tr>`).join('')
    +'</tbody></table></div>';
  const R=L.recent||[];
  h+='<h4>站主帳號最近的登入</h4>'+(R.length?'<ul class="sec-llog">'+R.map(r=>`<li data-lv="${escH(r.level||'')}"><time>${escH(_secT(r.at))}</time>`
      +`<span class="sec-lchip" data-lv="${escH(r.level||'')}">${escH(r.level_name||_SEC_LV[r.level]||'—')}${r.trusted?'（已確認是你）':''}</span>`
      +`<span>${escH(r.via==='admin'?'後台密碼':'Google')}，${escH(r.kind||'—')}</span>`
      +`<span class="sec-lsub">${r.signals&&r.signals.length?escH(r.signals.join('、')):'沒有異常訊號'}，裝置代號 ${escH(r.dev_code||'—')}，網段代號 ${escH(r.net_code||'—')}，${escH(_SEC_MAIL[r.mail]||'—')}</span></li>`).join('')+'</ul>'
    :'<p class="sec-none">還沒有站主登入紀錄（這個功能上線後的登入才會記錄）。</p>');
  const mm=L.mail_mode||{},MM=L.mail_modes||{};
  const sel=(who)=>`<select id="sec-mm-${who}" aria-label="${who==='owner'?'站主':'會員'}登入通知寄信時機">`+Object.keys(MM).map(x=>`<option value="${escH(x)}"${mm[who]===x?' selected':''}>${escH(MM[x])}</option>`).join('')+'</select>';
  h+='<div class="sec-lctl">'
    +`<div class="sec-ctl"><span>站主登入通知</span>${sel('owner')}<button type="button" class="sec-btn" data-sec="mail_mode" data-who="owner">儲存</button></div>`
    +`<div class="sec-ctl"><span>會員登入通知</span>${sel('member')}<button type="button" class="sec-btn" data-sec="mail_mode" data-who="member">儲存</button></div>`
    +`<div class="sec-ctl"><button type="button" class="sec-btn" data-sec="trust_login"${L.pending_trust?'':' disabled'}>是本人操作</button>`
    +'<button type="button" class="sec-btn" data-sec="forget_devices" data-danger="1">重設常用裝置</button></div></div>';
  return h;}
// 12/26 內容保護：AI 爬蟲擋下次數、每個帳號的用量偵測（usage_watch.summary）、站主帳號綁定。缺的一律「—」
function _secPr(d){
  const u=d.usage,ab=d.ai_bots,ob=d.owner_bind,F=(u&&u.flagged)||[],nl=F.filter(x=>x.limited).length;
  const k=(lab,val,sub,lv)=>`<div class="sec-lk"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  let h='<div class="sec-lks sec-lks3">'
    +k('擋下的 AI 爬蟲',ab?_secN(ab.blocked)+' 次':'—',ab?`系統這次啟動後；名單 ${_secN(ab.names)} 個`:'無法讀取','')
    +k('今天用量偏高的帳號',u?_secN(F.length)+' 個':'—',u?`提醒 ${_secN(u.warn)} 檔，`+(u.limit?`上限 ${_secN(u.limit)} 檔`:'不自動限制')+(nl?`，已限制 ${_secN(nl)} 個`:''):'用量偵測無法讀取',F.length?'warn':'')
    +k('站主帳號綁定',!ob?'—':ob.bound?(ob.valid?'已綁定':'格式錯誤'):'只比對信箱',
       !ob?'無法讀取':ob.bound?(ob.valid?'信箱與 Google 帳號編號都要符合':'OWNER_SUBS 要填純數字的帳號編號'):'可在 Render 設 OWNER_SUBS，再綁定 Google 帳號編號',ob&&ob.bound&&!ob.valid?'alert':'')
    +'</div>';
  return h+(F.length?'<ul class="sec-ulog">'+F.map(x=>`<li><span><b>${escH(x.name||'（沒有名稱）')}</b><small>${escH(x.email||'—')}</small></span>`
      +`<span class="sec-un">${_secN(x.codes)} 檔，${_secN(x.req)} 次請求</span>`
      +`<span class="sec-lchip" data-lv="${x.limited?'suspicious':x.released?'normal':'notice'}">${x.limited?'已達上限':x.released?'已解除':'超過提醒門檻'}</span>`
      +(x.limited?`<button type="button" class="sec-btn" data-sec="usage_release" data-target="${escH(x.id)}">解除今日上限</button>`:'')+'</li>').join('')+'</ul>'
    :'<p class="sec-none">'+(u?'今天沒有帳號超過提醒門檻。':'—')+'</p>');}
const _secArm={};
async function _secDo(btn){const act=btn.dataset.sec,ak=act+(btn.dataset.who||'')+(btn.dataset.target||''),msg=document.getElementById('sec-msg');
  if(!_secArm[ak]){Object.keys(_secArm).forEach(k=>{clearTimeout(_secArm[k].t);if(_secArm[k].b){_secArm[k].b.removeAttribute('data-armed');_secArm[k].b.textContent=_secArm[k].lab;}delete _secArm[k];});
    _secArm[ak]={b:btn,lab:btn.textContent,t:setTimeout(()=>{btn.removeAttribute('data-armed');btn.textContent=_secArm[ak]?_secArm[ak].lab:btn.textContent;delete _secArm[ak];},5000)};
    btn.setAttribute('data-armed','1');btn.textContent='再按一次確認';if(msg){msg.removeAttribute('data-k');msg.textContent='5 秒內再按一次才會執行。';}return;}
  clearTimeout(_secArm[ak].t);delete _secArm[ak];btn.disabled=true;btn.removeAttribute('data-armed');btn.textContent='處理中…';
  const body={action:act};if(act==='strict_on'){const s=document.getElementById('sec-hours');body.hours=Number(s?s.value:3);}
  if(act==='usage_release')body.target=btn.dataset.target||'';
  if(act==='mail_mode'){body.who=btn.dataset.who;const s=document.getElementById('sec-mm-'+body.who);body.mode=s?s.value:'';}
  try{const r=await fetch('/api/admin/security/act',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(body)});
    let j={};try{j=await r.json();}catch(e){}
    if(r.status===401){_secClear();if(typeof adLock==='function')adLock(act==='revoke_admin'?'已登出所有後台登入，請重新輸入後台密碼。':'登入已逾時，請重新登入。');return;}
    if(!r.ok){if(msg){msg.setAttribute('data-k','err');msg.textContent=j.error||j.msg||(r.status===403?'沒有權限':'處置沒有完成');}}
    else{if(msg){msg.removeAttribute('data-k');msg.textContent=j.msg||'已完成';}
      if(act==='revoke_admin'){_secClear();if(typeof adLock==='function')adLock('已登出所有後台登入，請重新輸入後台密碼。');return;}}
  }catch(e){if(msg){msg.setAttribute('data-k','err');msg.textContent='連線不穩，處置可能沒有送出；請重新整理確認。';}}
  _secBusy=false;fetchSecurity(true);}
document.addEventListener('click',e=>{const b=e.target.closest('#sec-panel [data-sec]');if(b&&!b.disabled)_secDo(b);});
/*owner-only:end*/
