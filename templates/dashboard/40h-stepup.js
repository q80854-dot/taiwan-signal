/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-27 重大操作兩步驟驗證 40h（站主決定 C1）：伺服器回「需要驗證」時跳出視窗，通過後自動把原本的操作做完。只有站主會遇到。
let _suP=null,_suAct='',_suEnr=false,_suSt=null;
async function _suPost(path,body){const r=await fetch('/api/admin/stepup/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(body)});
  let j={};try{j=await r.json();}catch(e){}
  if(r.status===401)throw new Error('後台登入已逾時，請重新登入後台再試一次');
  if(!r.ok)throw new Error(j.error||'沒有完成，請稍後再試');return j;}
/* 任何 /api 回 403＋stepup_required：請站主驗證，通過後用同樣的內容重送一次；取消就照原樣回 403（各畫面自己顯示訊息） */
(function(){const F=window.fetch.bind(window);
  /* 站主做寫入操作時附上時區與螢幕大小：之後要查「是不是本人」時可以比對。會員不送 */
  const env=()=>{try{return `tz=${Intl.DateTimeFormat().resolvedOptions().timeZone};scr=${screen.width}x${screen.height}x${window.devicePixelRatio||1};touch=${navigator.maxTouchPoints||0}`;}catch(e){return '';}};
  window.fetch=function(u,o){const g=_sessGen;
    if(o&&o.method&&o.method!=='GET'&&typeof u==='string'&&u.startsWith('/api/')&&document.documentElement.classList.contains('is-owner')&&!(o.headers instanceof Headers))o=Object.assign({},o,{headers:Object.assign({},o.headers,{'X-TS-Env':env()})});
    return F(u,o).then(async r=>{
    if(r.status!==403||typeof u!=='string'||!u.startsWith('/api/')||u.startsWith('/api/admin/stepup/'))return r;
    const t=await r.text();let j=null;try{j=JSON.parse(t);}catch(e){}
    const back=x=>new Response(x,{status:403,headers:{'Content-Type':r.headers.get('Content-Type')||'application/json'}});
    if(!j||j.code!=='stepup_required')return back(t);
    const a=await suAsk(j.action);
    if(a===true&&g===_sessGen)return F(u,o);          /* 等待期間登出或換人：不重送 */
    return back(JSON.stringify({error:a==='busy'?'另一個操作正在等你驗證，這一個沒有執行；請完成後再按一次':'已取消，操作沒有執行',code:'stepup_cancel'}));});};
})();
/* 匯出是一般連結（瀏覽器直接下載），先確認這次登入通過了沒；按中鍵或 Ctrl 開新分頁也一樣先確認 */
async function _suExport(e){const a=e.target.closest('a[href^="/api/admin/"][href*="export.csv"]');if(!a||e.button>1)return;
  e.preventDefault();const g=_sessGen;let s=null;try{const r=await fetch('/api/admin/stepup/status');s=r.ok?await r.json():null;}catch(x){}
  if(s&&s.on){if(!s.enrolled){toast('兩步驟驗證還沒設定完成，請到「系統工具」的資安區塊設定');return;}
    if(s.pass_left<20&&await suAsk('匯出原始資料')!==true)return;}
  if(g===_sessGen)location.assign(a.getAttribute('href'));}
document.addEventListener('click',_suExport);document.addEventListener('auxclick',_suExport);
/* 回傳 true＝通過、false＝取消、'busy'＝視窗正在確認另一個操作（不會順便放行沒顯示在畫面上的操作） */
function suAsk(action){if(_suP)return action===_suAct?_suP:Promise.resolve('busy');_suAct=action;
  _suP=new Promise(done=>{const last=document.activeElement,m=document.createElement('div');m.id='su-mask';
    m.innerHTML=`<div id="su" role="dialog" aria-modal="true" aria-labelledby="su-h"><header><h3 id="su-h">再確認一次是你本人</h3>`
      +`<div class="su-act"><span>你要執行</span><b>${escH(action||'重大操作')}</b></div></header>`
      +`<form novalidate><label><span>後台密碼</span><input id="su-pw" type="password" autocomplete="current-password" required></label>`
      +`<label id="su-l1"><span>驗證器上的 6 位數</span><input id="su-code" class="su-otp" inputmode="numeric" autocomplete="one-time-code" maxlength="12" aria-describedby="su-t">`
      +`<span class="su-tick" id="su-t"><span class="su-bar"><i></i></span><span id="su-sec"></span></span></label>`
      +`<label id="su-l2" hidden><span>備援碼</span><input id="su-rec" autocomplete="off" autocapitalize="characters" maxlength="40"><small>綁定時抄下的 10 組之一，每組只能用一次。</small></label>`
      +`<p class="su-err" id="su-err" role="alert"></p>`
      +`<div class="su-btns"><button type="button" id="su-no">取消</button><button type="submit" class="go">驗證並執行</button></div></form>`
      +`<footer><span>驗證後 10 分鐘內不用再輸入，時間到自動失效。</span><button type="button" id="su-alt">手機不在身邊？改用備援碼</button></footer></div>`;
    document.body.appendChild(m);const $=i=>m.querySelector('#'+i),pw=$('su-pw'),code=$('su-code'),rec=$('su-rec'),err=$('su-err'),go=m.querySelector('.go');let useRec=false,busy=false,over=false,tm=0;
    const g=_sessGen,tick=()=>{if(g!==_sessGen){end(false);return;}const s=30-Math.floor(Date.now()/1000)%30;$('su-sec').textContent=`這一組還有 ${s} 秒`;m.querySelector('.su-bar i').style.width=(s/30*100)+'%';};
    const end=ok=>{if(over)return;over=true;clearInterval(tm);m.remove();_suP=null;try{last&&last.focus&&last.focus();}catch(e){}done(ok);if(ok)suPanel(true);};
    tm=setInterval(tick,1000);tick();setTimeout(()=>pw.focus(),30);
    code.addEventListener('input',()=>{code.value=code.value.replace(/\D/g,'').slice(0,6);err.textContent='';});
    $('su-no').onclick=()=>{if(!busy)end(false);};
    $('su-alt').onclick=()=>{useRec=!useRec;$('su-l1').hidden=useRec;$('su-l2').hidden=!useRec;$('su-alt').textContent=useRec?'改用手機驗證器':'手機不在身邊？改用備援碼';err.textContent='';(useRec?rec:code).focus();};
    m.addEventListener('keydown',e=>{if(e.key==='Escape'&&!busy){e.stopPropagation();end(false);}
      if(e.key==='Tab'){const f=[...m.querySelectorAll('input,button')].filter(x=>!x.disabled&&x.offsetParent),a=f[0],z=f[f.length-1];
        if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}});
    m.querySelector('form').addEventListener('submit',async e=>{e.preventDefault();if(busy)return;err.textContent='';
      if(!pw.value){err.textContent='請輸入後台密碼';pw.focus();return;}
      if(!useRec&&code.value.length!==6){err.textContent='請輸入手機上的 6 位數';code.focus();return;}
      if(useRec&&!rec.value.trim()){err.textContent='請輸入一組備援碼';rec.focus();return;}
      busy=true;go.disabled=true;go.textContent='驗證中…';
      try{await _suPost('verify',useRec?{password:pw.value,recovery:rec.value}:{password:pw.value,code:code.value});end(g===_sessGen);}
      catch(x){if(over)return;busy=false;go.disabled=false;go.textContent='驗證並執行';err.textContent=x.message==='Failed to fetch'?'連線不穩，請再試一次':x.message;code.value='';(useRec?rec:code).focus();}});
  });return _suP;}

/* ── 資安面板的「兩步驟驗證」：設定狀態、綁定、換手機 ── */
async function suPanel(force){const box=document.getElementById('sec-su');if(!box||_suEnr&&!force)return;
  try{const g=_sessGen,r=await fetch('/api/admin/stepup/status');if(!r.ok)throw 0;const s=await r.json();if(g!==_sessGen||_suEnr)return;_suSt=s;box.innerHTML=_suView(s);
    if(s.on&&!s.enrolled&&typeof dgOpen==='function')dgOpen(box.closest('.sec-box'));}
  catch(e){if(!_suEnr)box.innerHTML='<p class="sec-none">狀態無法讀取，請按上方「重新整理」。</p>';}}
const _suLi=(ok,t)=>`<li data-ok="${ok?1:0}">${t}</li>`;
function _suView(s){
  if(!s.on)return `<p class="su-now">目前沒有開啟，重大操作只要後台密碼。</p><p>要開啟，請到 Render 的 Environment 新增三項，存檔後約 2 分鐘生效：</p>`
    +`<ul class="su-env"><li><code>STEPUP_ENABLED</code><span>填 1</span></li><li><code>STEPUP_SECRET_KEY</code><span>32 個字以上的隨機字串 <button type="button" class="sec-btn" onclick="suKey(this)">幫我產生一組</button></span></li><li><code>STEPUP_ENROLL</code><span>填 1（綁好手機後刪掉）</span></li></ul><div id="su-key"></div>`;
  if((s.problems||[]).length)return `<p class="su-now" data-lv="warn">開關已開，但設定還不全，重大操作暫停：</p><ul class="su-list">${s.problems.map(x=>_suLi(false,escH(x))).join('')}</ul>`;
  if(s.hard_locked)return '<p class="su-now" data-lv="warn">24 小時內輸錯 20 次，6 位數已完全鎖住。</p><p>你本人用一組備援碼完成任何一項重大操作的驗證，就會一起解鎖。備援碼也沒有了，才到 Render 設定 <code>STEPUP_RESET</code>（填任意新的字）與 <code>STEPUP_ENROLL</code>（填 1），重新啟動後回到這裡重新綁定。</p>';
  if(!s.enrolled)return s.enroll_open?`<p class="su-now" data-lv="warn">還沒綁定手機，重大操作暫停。</p><p>先在手機裝好 Google Authenticator（或 Microsoft Authenticator、1Password），再輸入後台密碼開始綁定。</p>`
      +`<form class="su-f" onsubmit="suStart(this);return false"><label>後台密碼<input type="password" name="pw" autocomplete="current-password" required></label><button class="sec-btn">開始綁定</button></form><p class="su-err" role="alert"></p>`
    :'<p class="su-now" data-lv="warn">還沒綁定手機，重大操作暫停。</p><p>請到 Render 的 Environment 新增 <code>STEPUP_ENROLL</code>（填 1），存檔後約 2 分鐘回到這裡開始綁定。</p>';
  return `<p class="su-now" data-lv="ok">已綁定手機。放寬防護、動到會員、匯出資料前，會請你輸入後台密碼與 6 位數。</p><ul class="su-list">`
    +_suLi(!s.locked,s.locked?`輸錯太多次，暫時鎖定，約 ${Math.max(1,Math.ceil(s.wait/60))} 分鐘後可再試`:s.pass_left>0?`這次登入已通過，還有約 ${Math.max(1,Math.round(s.pass_left/60))} 分鐘不用再輸入`:'下一次重大操作會請你驗證')
    +_suLi(s.recovery_left>2,`備援碼還剩 ${s.recovery_left} 組${s.recovery_left>2?'':'，建議用一組重設後重新綁定，拿新的 10 組'}`)
    +(s.enroll_open?_suLi(false,'Render 的 <code>STEPUP_ENROLL</code> 還開著，請刪掉'):'')+'</ul>'
    +`<details class="su-re"><summary>換手機或重新綁定</summary><p>用一組備援碼作廢舊手機。完成後重大操作會暫停，直到在 Render 開 <code>STEPUP_ENROLL</code> 並重新綁定。</p>`
    +`<form class="su-f" onsubmit="suReset(this);return false"><label>後台密碼<input type="password" name="pw" autocomplete="current-password" required></label><label>備援碼<input name="rec" autocomplete="off" autocapitalize="characters" maxlength="40" required></label><button class="sec-btn" data-danger="1">作廢舊手機</button></form><p class="su-err" role="alert"></p></details>`;}
const _suCopy=(t,b)=>{const o=b.textContent;Promise.resolve().then(()=>navigator.clipboard.writeText(t)).then(()=>{b.textContent='已複製';},()=>{b.textContent='請長按文字複製';}).finally(()=>setTimeout(()=>{b.textContent=o;},2500));};
function suKey(b){const a=new Uint8Array(30);crypto.getRandomValues(a);const k=btoa(String.fromCharCode(...a)).replace(/\+/g,'x').replace(/\//g,'y');
  const e=document.getElementById('su-key');e.innerHTML=`<p class="su-code">${escH(k)}</p><button type="button" class="sec-btn">複製</button><p>這組字只在你這台裝置上產生，網站不會儲存。請貼到 Render，不要傳給任何人（包括 AI）。</p>`;
  e.querySelector('button').onclick=ev=>_suCopy(k,ev.currentTarget);b.textContent='換一組';}
const _suBox=()=>document.getElementById('sec-su');
async function _suTry(f,go,run){const e=f.parentNode.querySelector('.su-err'),bs=[...f.querySelectorAll('button')],b=bs[0];if(b.disabled)return;e.textContent='';bs.forEach(x=>{x.disabled=true;});const o=b.textContent;b.textContent=go;
  try{await run();}catch(x){e.textContent=x.message==='Failed to fetch'?'連線不穩，請再試一次':x.message;}bs.forEach(x=>{x.disabled=false;});b.textContent=o;}
function suStart(f){return _suTry(f,'產生中…',async()=>{const g=_sessGen,j=await _suPost('enroll/start',{password:f.pw.value});if(g!==_sessGen)return;_suEnr=true;
  _suBox().innerHTML=`<p class="su-now">用驗證器掃描，或在這支手機直接加入；10 分鐘內輸入 6 位數完成綁定。</p><div class="su-bind"><div class="su-qr">${suQr(j.uri)}</div><div>`
    +`<p><a class="sec-btn" id="su-app">在這支手機直接加入驗證器</a></p><p>不能掃也不能直接開啟時，在驗證器選「輸入設定金鑰」，類型選「依時間」：</p><p class="su-code">${escH(j.secret)}</p><button type="button" class="sec-btn" id="su-cp">複製金鑰</button></div></div>`
    +`<form class="su-f" onsubmit="suConfirm(this,'${jsA(j.eid)}');return false"><label>驗證器上的 6 位數<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" required></label><button class="sec-btn">完成綁定</button><button type="button" class="sec-btn" onclick="_suEnr=false;suPanel()">先不要</button></form><p class="su-err" role="alert"></p>`;
  if(String(j.uri).startsWith('otpauth://totp/'))document.getElementById('su-app').href=j.uri;
  document.getElementById('su-cp').onclick=e=>_suCopy(j.secret.replace(/ /g,''),e.currentTarget);});}
function suConfirm(f,eid){return _suTry(f,'確認中…',async()=>{const g=_sessGen,j=await _suPost('enroll/confirm',{code:f.code.value,eid});if(g!==_sessGen)return;const c=j.recovery_codes||[];
  _suBox().innerHTML=`<p class="su-now" data-lv="ok">綁定完成。請抄下這 10 組備援碼，只會顯示這一次。</p><ol class="su-recs">${c.map(x=>`<li>${escH(x)}</li>`).join('')}</ol>`
    +`<p>手機不見時，用其中一組代替 6 位數。抄在紙上或存進密碼管理器，不要拍照上傳雲端、不要傳給任何人。</p><div class="su-f"><button type="button" class="sec-btn" id="su-cp">複製全部</button><button type="button" class="sec-btn" onclick="_suEnr=false;suPanel()">我已經收好了</button></div><p>最後一步：到 Render 刪掉 <code>STEPUP_ENROLL</code>。</p>`;
  document.getElementById('su-cp').onclick=e=>_suCopy(c.join('\n'),e.currentTarget);});}
function suReset(f){return _suTry(f,'處理中…',async()=>{await _suPost('reset',{password:f.pw.value,recovery:f.rec.value});toast('舊手機已作廢');await suPanel(true);});}

/* QR 碼在瀏覽器裡畫，設定金鑰不經過任何外部服務。只做這個用途需要的一種：第 6 版、容錯 M、位元組模式（最多 106 字元）。
   規格 ISO/IEC 18004；輸出和 Python qrcode 套件逐格相同（tests/test_stepup_front_1227.py 固定雜湊）。 */
function suQrMatrix(text){const D=new TextEncoder().encode(text),N=41;if(D.length>106)return null;
  const E=new Array(255),L=new Array(256);let x=1;for(let i=0;i<255;i++){E[i]=x;L[x]=i;x<<=1;if(x&256)x^=285;}
  const mul=(a,b)=>a&&b?E[(L[a]+L[b])%255]:0;
  let bits='0100'+D.length.toString(2).padStart(8,'0')+[...D].map(b=>b.toString(2).padStart(8,'0')).join('')+'0000';
  bits=bits.slice(0,864);bits+='0'.repeat((8-bits.length%8)%8);
  const cw=[];for(let i=0;i<bits.length;i+=8)cw.push(parseInt(bits.slice(i,i+8),2));for(let p=236;cw.length<108;p^=236^17)cw.push(p);
  let gen=[1];for(let i=0;i<16;i++){const n=new Array(gen.length+1).fill(0);gen.forEach((c,k)=>{n[k]^=c;n[k+1]^=mul(c,E[i]);});gen=n;}
  const bl=[0,1,2,3].map(i=>cw.slice(i*27,i*27+27)),ec=bl.map(b=>{const r=b.concat(new Array(16).fill(0));for(let i=0;i<27;i++){const f=r[i];if(f)gen.forEach((c,k)=>{r[i+k]^=mul(c,f);});}return r.slice(27);});
  const all=[];for(let i=0;i<27;i++)bl.forEach(b=>all.push(b[i]));for(let i=0;i<16;i++)ec.forEach(b=>all.push(b[i]));
  const M=Array.from({length:N},()=>new Array(N).fill(null)),put=(r,c,v)=>{if(r>=0&&c>=0&&r<N&&c<N)M[r][c]=v?1:0;};
  [[0,0],[0,N-7],[N-7,0]].forEach(([r,c])=>{for(let i=-1;i<8;i++)for(let j=-1;j<8;j++){const d=Math.max(Math.abs(i-3),Math.abs(j-3));put(r+i,c+j,d<2||d===3);}});
  for(let i=-2;i<3;i++)for(let j=-2;j<3;j++)put(34+i,34+j,Math.max(Math.abs(i),Math.abs(j))!==1);
  for(let i=8;i<N-8;i++){M[6][i]=M[i][6]=1-i%2;}
  const F=0b101010000010010;   /* 容錯 M＋遮罩 0 的格式資訊 */
  for(let i=0;i<15;i++){const v=F>>i&1;
    if(i<6)put(i,8,v);else if(i<8)put(i+1,8,v);else put(N-15+i,8,v);
    if(i<8)put(8,N-1-i,v);else if(i<9)put(8,7,v);else put(8,14-i,v);}
  put(N-8,8,1);
  let k=0;for(let c=N-1,up=true;c>0;c-=2,up=!up){if(c===6)c--;for(let n=0;n<N;n++){const r=up?N-1-n:n;for(const q of [c,c-1])if(M[r][q]===null){const b=k<1376?all[k>>3]>>(7-(k&7))&1:0;k++;M[r][q]=b^((r+q)%2===0?1:0);}}}
  return M;}
function suQr(text){const M=suQrMatrix(text);if(!M)return '';let d='';M.forEach((r,y)=>r.forEach((v,x)=>{if(v)d+=`M${x+4} ${y+4}h1v1h-1z`;}));
  return `<svg viewBox="0 0 49 49" role="img" aria-label="驗證器設定用的 QR 碼" shape-rendering="crispEdges"><rect width="49" height="49" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;}
/*owner-only:end*/
