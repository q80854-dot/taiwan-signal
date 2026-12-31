/* 2026-12-31 站內公告（站主張貼，登入的會員看得到）與閒置自動登出（個人設定，只管這台裝置） */
const ntSeen=()=>{try{return (localStorage.getItem('tsNt')||'').split(',');}catch(e){return [];}};
function ntDraw(){
  const L=(_me.user&&_me.notices)||[],seen=ntSeen(),bar=document.getElementById('nt-bar'),all=document.getElementById('nt-all');if(!bar||!all)return;
  const one=x=>`<h2>${escH(x.t)}</h2><p>${escH(x.b)}</p><time>${escH(recMd(x.at))}</time>`,n=L.find(x=>!seen.includes(x.id));
  bar.hidden=!n;bar.innerHTML=n?`<div>${one(n)}</div><button type="button" class="btn" onclick="ntOk('${jsA(n.id)}')">知道了</button>`:'';
  all.hidden=!L.length;all.innerHTML=L.length?`<section class="nt-l"><h1>站內公告</h1>${L.map(x=>`<article>${one(x)}</article>`).join('')}</section>`:'';
}
function ntOk(id){const keep=((_me&&_me.notices)||[]).map(x=>x.id);try{localStorage.setItem('tsNt',[...new Set([...ntSeen(),id])].filter(x=>keep.includes(x)).join(','));}catch(e){}ntDraw();}
/* 閒置登出：最後一次操作時間存在這台裝置，同一個瀏覽器的分頁共用；自動更新資料不算操作 */
var _idle={t:0,on:false,busy:false};
function idleMin(){try{const v=+localStorage.getItem('tsIdle');return [15,60,480].includes(v)?v:0;}catch(e){return 0;}}
function idleHit(force){const n=Date.now();if(force!==true&&(n-_idle.t<10000||idleLeft()<=0))return;_idle.t=n;try{idleMin()?localStorage.setItem('tsIdleAt',String(n)):localStorage.removeItem('tsIdleAt');}catch(e){}}
function idleLeft(){const m=idleMin();if(!m)return Infinity;let at=0;try{at=+localStorage.getItem('tsIdleAt')||0;}catch(e){}return at?at+m*60000-Date.now():m*60000;}
async function idleCheck(){
  if(!(_me&&_me.user)||_idle.busy||idleLeft()>0)return;_idle.busy=true;
  const m=await outPost('/auth/logout');clearPrivateState();
  if(m){_idle.busy=false;return;}                    /* 沒登出成功：畫面先清掉，半分鐘後再試 */
  try{localStorage.removeItem('tsIdleAt');}catch(e){}location.reload();
}
function idleStart(){
  if(!_me.user){if(!_me._err)try{localStorage.removeItem('tsIdleAt');}catch(e){}return;}
  if(!_idle.on){_idle.on=true;['pointerdown','keydown','wheel','touchmove'].forEach(k=>document.addEventListener(k,idleHit,{passive:true,capture:true}));
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)idleCheck();});setInterval(idleCheck,30000);}
  let at='';try{at=localStorage.getItem('tsIdleAt');}catch(e){}
  if(!at)idleHit(true);else idleCheck();
}
