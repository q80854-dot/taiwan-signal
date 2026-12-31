// ===== 12/28 新外框的行為：導覽標示、「更多」面板、搜尋視窗、快捷鍵、頂列捲動狀態（版面在 17，樣式在 16b）=====
/* 新增頁面：登記到 NV_GRP（同組切換列）或 NV_MAIN（掛在哪個主選單項），並在 17 的「更多」面板放入口；站主專用頁的入口要加 own-only */
/* 主選單只有六項，其餘頁面掛在所屬的那一項底下；同一組的頁面在內容上方有一列可以直接切換 */
const NV_MAIN={compare:'instrument',market:'marketoverview',rank:'marketoverview',etf:'marketoverview',radar:'marketoverview'};
const NV_GRP=[['marketoverview','market','rank','etf','radar'],['instrument','compare'],['signals','positions','risk','history','perf','autopsy'],['report','news'],['learning','audit','backtest','health','diag','fbadmin','members']];
function syncTabbar(id){
  const mark=(e,v)=>{e.classList.toggle('on',v);if(v)e.setAttribute('aria-current','page');else e.removeAttribute('aria-current');};
  const main=NV_MAIN[id]||id;
  ['.nv-m','#tabbar'].forEach(q=>{const L=[...document.querySelectorAll(q+' [data-p]')],hit=L.find(e=>e.dataset.p===main);L.forEach(e=>mark(e,hit?e===hit:e.dataset.p==='more'));});
  document.querySelectorAll('#side [data-go]').forEach(e=>mark(e,e.dataset.go===id));
  const s=document.getElementById('nv-sub');if(!s)return;
  const g=NV_GRP.find(x=>x.includes(id));s.hidden=!g;
  s.innerHTML=g?g.map(x=>`<a href="#${x}" data-go="${x}"${x===id?' class="on" aria-current="page"':''}>${TITLES[x]||x}</a>`).join('')
/*owner-only:start*/
  +(g[0]==='signals'?'<a href="/trading" onclick="deskOpen(event)">下單台</a>':'')
/*owner-only:end*/
  :'';
  const on=s.querySelector('.on');if(on)s.scrollLeft=Math.max(0,on.offsetLeft-s.clientWidth/2+on.offsetWidth/2);
}
document.addEventListener('click',e=>{
  const g=e.target.closest&&e.target.closest('[data-go]');if(!g)return;
  if(g.tagName==='A'&&(e.ctrlKey||e.metaKey||e.shiftKey||e.button))return;   /* 連結可以另開分頁 */
  e.preventDefault();nvMenusOff();g.focus({preventScroll:true});go(g.dataset.go);
});

/* ── 更多：桌機從頂列往下展開，手機是底部列上方的整頁面板 ── */
function _sideAria(open){
  document.querySelectorAll('[data-p="more"]').forEach(b=>b.setAttribute('aria-expanded',open?'true':'false'));
  const s=document.getElementById('side'),c=document.getElementById('content');if(s)s.setAttribute('aria-hidden',open?'false':'true');if(c)c.inert=!!open;
}
function toggleSide(){
  const s=document.getElementById('side'),open=!s.classList.contains('open');if(!open)return closeSide(true);
  nvMenusOff();s.classList.add('open');document.getElementById('side-backdrop').classList.add('open');_sideAria(true);nvTop();
  s.scrollTop=0;const f=[...s.querySelectorAll('[data-go]')].find(e=>e.offsetParent);if(f)f.focus({preventScroll:true});
}
function closeSide(focus){
  const s=document.getElementById('side');if(!s||!s.classList.contains('open'))return;
  s.classList.remove('open');document.getElementById('side-backdrop').classList.remove('open');_sideAria(false);nvTop();
  if(focus===true){const b=[...document.querySelectorAll('[data-p="more"]')].find(x=>x.offsetParent);if(b)b.focus({preventScroll:true});}
}
function nvMenusOff(){document.querySelectorAll('.acct-menu.on').forEach(m=>{m.classList.remove('on');const b=m.parentNode.querySelector('[aria-expanded]');if(b)b.setAttribute('aria-expanded','false');});}

/* 選單裡用方向鍵移動：上下走同一欄，左右換欄；Home、End 到頭尾 */
document.addEventListener('keydown',e=>{
  const s=document.getElementById('side'),a=document.activeElement;if(!s||!s.classList.contains('open')||!a||!a.classList.contains('nv-i')||e.ctrlKey||e.metaKey||e.altKey)return;
  const C=[...s.querySelectorAll('.nvs-g>section')].map(g=>[...g.querySelectorAll('.nv-i')].filter(x=>x.offsetParent)).filter(g=>g.length),c=C.findIndex(g=>g.includes(a)),r=C[c]?C[c].indexOf(a):-1;if(c<0)return;
  const A=C.flat(),i=A.indexOf(a),t={ArrowDown:A[i+1],ArrowUp:A[i-1],ArrowRight:C[c+1]&&C[c+1][Math.min(r,C[c+1].length-1)],ArrowLeft:C[c-1]&&C[c-1][Math.min(r,C[c-1].length-1)],Home:A[0],End:A[A.length-1]};
  if(!(e.key in t))return;e.preventDefault();if(t[e.key])t[e.key].focus();
});

/* ── 搜尋視窗 ── */
function nvFind(){
  if(document.getElementById('login-wall'))return;
  const d=document.getElementById('nvq'),i=document.getElementById('gs-in');if(!d||!i)return;
  closeSide();nvMenusOff();if(!d.open)d.showModal();i.focus();i.select();gsQuery();
}
function nvFindClose(){const d=document.getElementById('nvq');if(d&&d.open)d.close();}
document.addEventListener('DOMContentLoaded',()=>{const d=document.getElementById('nvq');if(!d)return;
  d.addEventListener('click',e=>{if(e.target===d)nvFindClose();});
  d.addEventListener('close',()=>{const i=document.getElementById('gs-in');clearTimeout(_gsT);if(i)i.value='';_gsSeq++;_gsItems=[];_gsSel=-1;setHtml('gs-dd','');});});

/* ── 快捷鍵：打字中、有視窗開著、還沒登入時都不動作 ── */
const NV_KEYS=[['搜尋','/'],['這張表','?'],['切換頁面','1 – 5'],['全部頁面','6'],['下一列、上一列股票','J','K'],['開啟選到的股票','Enter'],['清單換排序欄','O'],['日、週、月 K（個股）','D','W','M']];
function nvKeys(){
  let d=document.getElementById('nvk');
  if(!d){d=document.createElement('dialog');d.id='nvk';d.className='nvk';d.setAttribute('aria-labelledby','nvk-h');
    d.innerHTML=`<h2 id="nvk-h">快捷鍵</h2><dl>${NV_KEYS.map(([n,...k])=>`<div><dt>${n}</dt><dd>${k.map(x=>`<kbd>${x}</kbd>`).join('')}</dd></div>`).join('')}</dl><button type="button" class="btn" onclick="this.closest('dialog').close()">關閉</button>`;
    d.addEventListener('click',e=>{if(e.target===d)d.close();});document.body.appendChild(d);}
  closeSide();nvMenusOff();if(!d.open)d.showModal();
}
/* 這一頁的股票列：焦點已經在某張清單裡就走那張，否則走最長的那張 */
function nvRows(){
  const pg=document.querySelector('.page.on'),Q='tr[data-c],tr[onclick],[onclick*="goToInstrument("]';if(!pg)return [];
  const M=new Map();[...pg.querySelectorAll(Q)].filter(e=>e.offsetParent&&!e.parentElement.closest(Q)).forEach(e=>{const g=e.closest('table,.o-card,.panel')||pg;M.set(g,[...(M.get(g)||[]),e]);});
  const L=[...M.values()],a=document.activeElement;return L.find(x=>x.some(e=>e===a||e.contains(a)))||L.sort((x,y)=>y.length-x.length)[0]||[];
}
function nvRowGo(d){
  const L=nvRows();if(!L.length)return;const a=document.activeElement;let i=L.findIndex(e=>e===a||e.contains(a));i=i<0?(d>0?0:L.length-1):Math.max(0,Math.min(L.length-1,i+d));
  const e=L[i];if(!e.hasAttribute('tabindex')&&!/^(A|BUTTON)$/.test(e.tagName))e.tabIndex=-1;e.focus({preventScroll:true});e.scrollIntoView({block:'nearest'});
}
function nvSortNext(){
  const pg=document.querySelector('.page.on'),h=pg&&[...pg.querySelectorAll('th[aria-sort]')].find(e=>e.offsetParent);if(!h)return;
  const L=[...h.closest('tr').querySelectorAll('th[aria-sort]')],n=L[(L.findIndex(x=>x.getAttribute('aria-sort')!=='none')+1)%L.length];(n.querySelector('button')||n).click();
}
function nvPeriod(k){
  const pg=document.getElementById('page-instrument');if(!pg||!pg.offsetParent)return;
  const n={d:'日',w:'週',m:'月'}[k],b=[...pg.querySelectorAll('button')].find(x=>x.offsetParent&&x.textContent.trim()===n&&x.closest('[role=group],[role=tablist],.r-tl,.kl-ctl'));if(b)b.click();
}
document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&!e.altKey&&e.key.toLowerCase()==='k'){e.preventDefault();nvFind();return;}
  const t=e.target;if(e.defaultPrevented||e.isComposing||e.ctrlKey||e.metaKey||e.altKey||(t&&(/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName||'')||t.isContentEditable)))return;
  if(document.getElementById('login-wall')||[...document.querySelectorAll('dialog[open],[aria-modal=true]')].some(x=>x.getClientRects().length))return;
  const k=e.key;
  if(k==='/'){e.preventDefault();nvFind();}
  else if(k==='?')nvKeys();
  else if(/^[1-5]$/.test(k)){const a=document.querySelectorAll('.nv-m [data-go]')[+k-1];if(a)go(a.dataset.go);}
  else if(k==='6')toggleSide();
  else if(k==='j'||k==='k')nvRowGo(k==='j'?1:-1);
  else if(k==='Enter'&&t&&t.tabIndex===-1&&nvRows().includes(t))t.click();
  else if(k==='o')nvSortNext();
  else if(k==='d'||k==='w'||k==='m')nvPeriod(k);
});

/* ── 頂列：在最上面時沒有底，內容捲到下面才加玻璃與一條底線 ── */
function nvTop(){
  const h=document.getElementById('nvt'),c=document.getElementById('content'),s=document.getElementById('side');if(!h||!c)return;
  h.classList.toggle('scr',c.scrollTop>8&&!s.classList.contains('open'));
}
document.addEventListener('DOMContentLoaded',()=>{
  const c=document.getElementById('content');let r=0;if(!c)return;
  c.addEventListener('scroll',()=>{if(!r)r=requestAnimationFrame(()=>{r=0;nvTop();});},{passive:true});
  /* 玻璃在低階機、省流量時改實色（系統設定減少透明度由 CSS 處理） */
  try{const n=navigator;if((n.deviceMemory&&n.deviceMemory<=4&&n.hardwareConcurrency<=4)||(n.connection&&n.connection.saveData))document.documentElement.classList.add('nv-solid');}catch(e){}
  syncTabbar(window._curPage||'overview');
});
/* 鈴鐺上的點：到價、自選股提醒或系統通知有任何未讀就亮；數字在選單裡分開列 */
function nvBell(){
  const n=id=>{const e=document.getElementById(id);return e&&!e.hidden?parseInt(e.textContent,10)||0:0;},a=n('mnotif-cnt'),b=n('bell-cnt'),d=document.getElementById('nv-dot'),k=document.getElementById('nv-bell');
  if(d)d.hidden=!(a+b);if(k)k.setAttribute('aria-label',a+b?`通知，${a+b} 則未讀`:'通知');
}
