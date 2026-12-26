// ★ 新增：2026-09-29——首頁定位說明只需要看過一次，記在 localStorage，不用
// 每次載入都佔畫面空間。
(function initPositioningNote(){
  let dismissed=null;
  try{dismissed=localStorage.getItem('dashPositioningNoteDismissed');}catch(e){}
  if(dismissed==='1'){const el=document.getElementById('positioning-note');if(el)el.style.display='none';}
})();

// Mobile sidebar drawer
function syncTabbar(id){
  document.querySelectorAll('#tabbar .tab').forEach(t=>t.classList.toggle('on',t.dataset.p===id));
}
function acctToggle(e){
  if(e)e.stopPropagation();
  const m=document.getElementById('acct-menu'),on=!m.classList.contains('on');
  if(on){const n=document.getElementById('mnotif-menu');if(n)n.classList.remove('on');}   /* 兩個選單不同時開（互動觀察員 #6） */
  m.classList.toggle('on',on);document.getElementById('acct-btn').setAttribute('aria-expanded',on?'true':'false');
}
/* Esc 關閉帳號選單與到價提醒選單，焦點回到開啟它的按鈕（互動觀察員 #6） */
document.addEventListener('keydown',e=>{
  if(e.key!=='Escape')return;
  const a=document.getElementById('acct-menu'),n=document.getElementById('mnotif-menu');
  if(a&&a.classList.contains('on')){a.classList.remove('on');const b=document.getElementById('acct-btn');if(b){b.setAttribute('aria-expanded','false');b.focus();}}
  if(n&&n.classList.contains('on')){n.classList.remove('on');const b=document.querySelector('#mnotif .bell');if(b)b.focus();}
});
document.addEventListener('click',e=>{
  const a=document.getElementById('acct');
  if(a&&!a.contains(e.target)){const m=document.getElementById('acct-menu');if(m)m.classList.remove('on');}
  const g=document.querySelector('.gs.m-open');
  if(g&&!g.contains(e.target)&&!e.target.closest('.srch-btn'))g.classList.remove('m-open');
});
function mSearch(){
  const g=document.querySelector('.gs');if(!g)return;
  const on=!g.classList.contains('m-open');g.classList.toggle('m-open',on);
  if(on){const i=document.getElementById('gs-in');if(i){i.placeholder='搜尋代號或名稱';setTimeout(()=>i.focus(),50);}}
}
function renderAcct(){
  const a=document.getElementById('acct');if(!a)return;
  const u=_me&&_me.user;
  if(!u){a.hidden=true;return;}
  a.hidden=false;
  const nm=String(u.name||u.email||'會員').trim();
  document.getElementById('acct-btn').textContent=(nm.charAt(0)||'我').toUpperCase();
  const it=(f,t,c)=>`<button role="menuitem" class="acct-i${c?' '+c:''}" onclick="document.getElementById('acct-menu').classList.remove('on');${f}">${t}</button>`;
  document.getElementById('acct-menu').innerHTML=
    `<div class="acct-h"><b>${esc2(nm)}</b><span>${esc2(u.email||'')}</span>${u.owner?'<em>站主</em>':''}</div>`
    +it('fetchState()','重新整理資料')+(u.owner?it('forceScan()','立即掃描'):'')
    +it("go('settings')",'個人設定')+it("go('feedback')",'問題回報')+it('logoutAll()','登出所有裝置')+it('memberBtn()','登出','danger');
}
/* 2026-10-28 v9：側欄搜尋鈕、收合、使用者列、資料狀態；個股研究最近查詢 */
function sb9Mobile(){return document.documentElement.classList.contains('force-mobile')||(!document.documentElement.classList.contains('force-desktop')&&window.matchMedia('(max-width:640px)').matches);}
function sb9Search(){if(sb9Mobile()){closeSide();mSearch();return;}const i=document.getElementById('gs-in');if(i){i.focus();i.select();}}
function sb9PinUI(){const b=document.querySelector('.sb9-brand .sb9-ic');if(!b)return;const pin=!document.documentElement.classList.contains('sb9-mini');b.setAttribute('aria-label',pin?'收合成圖示列':'固定展開選單');b.title=pin?'收合成圖示列':'固定展開選單';b.innerHTML=pin?'<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/><path d="M15 10l-2 2 2 2"/></svg>':'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4h6l-1 6 3 3H7l3-3z"/><path d="M12 13v7"/></svg>';}
function sb9Collapse(){if(sb9Mobile()){closeSide();return;}const mini=document.documentElement.classList.toggle('sb9-mini');try{localStorage.setItem('sb9-pin',mini?'':'1');}catch(e){}sb9PinUI();if(mini&&document.activeElement)document.activeElement.blur();}
// 桌機預設為圖示列（使用者要求）；按過「固定展開」才記住展開
/* 外行人首測 #27：沒自己選過時，寬度 ≥1280 預設展開（有文字標籤），較窄才只顯示圖示；按收合鈕後記住選擇 */try{const _v=localStorage.getItem('sb9-pin');if(!(_v==='1'||(_v===null&&window.innerWidth>=1280)))document.documentElement.classList.add('sb9-mini');}catch(e){document.documentElement.classList.add('sb9-mini');}
document.addEventListener('DOMContentLoaded',sb9PinUI);
function sb9Settings(e){const u=_me&&_me.user;if(u){if(e)e.stopPropagation();closeSide();acctToggle(e);return;}if(_me&&_me.login_enabled){loginConsent();return;}closeSide();go('settings');}   /* 2026-12-02：個人化調整集中到設定頁 */
function sb9User(){const u=_me&&_me.user;const nm=u?String(u.name||u.email||'會員').trim():'訪客';
  setEl('sb9-name',nm);setEl('sb9-plan',u?(u.owner?'站主':'會員'):(_me&&_me.login_enabled?'未登入':'本機模式'));
  setEl('sb9-me',(nm.charAt(0)||'訪').toUpperCase());}
function sb9Fresh(late,d){const it=(d&&d.items)||[],ok=it.filter(i=>i.status==='ok').length,unk=it.length-ok-late;   /* 12/17 稽核：側欄和總覽用同一個口徑——有「無資料」的項目時不寫「資料正常」 */
  const dt=document.getElementById('sb9-dot');if(dt)dt.classList.toggle('late',late>0||unk>0);setEl('sb9-fresh',late?late+' 項延遲':`資料 ${it.length} 項中 ${ok} 項已更新`);}   /* 12/21 E12：只代表各資料的日期到了，不代表來源連線健康（來源狀態見資料更新狀態頁）；舊寫法容易被讀成來源連線正常 */
function is9Remember(code){if(!code)return;let a=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');}catch(e){}
  a=[code].concat(a.filter(x=>x!==code)).slice(0,6);try{localStorage.setItem('is9-recent',JSON.stringify(a));}catch(e){}is9Hot();}
function is9Forget(code){if(!code)return;let a=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');}catch(e){}
  try{localStorage.setItem('is9-recent',JSON.stringify(a.filter(x=>x!==String(code).toUpperCase())));}catch(e){}is9Hot();}
function is9Hot(){const el=document.getElementById('is9-hot');if(!el)return;let a=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');}catch(e){}
  const nm=c=>{const s=(window._signals||[]).find(x=>(x.code||String(x.ticker).split('.')[0])===c);return s&&s.name?s.name:'';};
  el.classList.toggle('on',a.length>0);
  el.innerHTML='<span class="o-lbl">最近查詢</span>'+a.map(c=>`<button type="button" class="is9-chip" onclick="goToInstrument('${jsA(esc2(c))}')"><b>${esc2(c)}</b>${esc2(nm(c))}</button>`).join('');}
document.addEventListener('DOMContentLoaded',()=>{try{is9Hot();sb9User();}catch(e){}});
function _sideAria(open){
  ['hamburger'].forEach(i=>{const b=document.getElementById(i);if(b)b.setAttribute('aria-expanded',open?'true':'false');});
  const m=document.querySelector('#tabbar [data-p="more"]');if(m)m.setAttribute('aria-expanded',open?'true':'false');
}
function toggleSide(){
  const open=document.getElementById('side').classList.toggle('open');
  document.getElementById('side-backdrop').classList.toggle('open',open);
  _sideAria(open);
}
function closeSide(){
  document.getElementById('side').classList.remove('open');
  document.getElementById('side-backdrop').classList.remove('open');
  _sideAria(false);
}
/* ★ 2026-12-02 Codex 實作規劃 U1 [09]：可分享網址（/#頁面）、瀏覽器上一頁／下一頁、
   使用者從選單換頁後焦點移到頁標題、Esc 關閉側欄選單並把焦點還給開關按鈕。 */
const INST_CODE=/^[0-9]{4,6}[A-Za-z]?$/;
const instShown=()=>{const e=document.getElementById('inst-result');return (e&&e.dataset.code)||'';};
const instHashOf=c=>'#instrument'+(c?'/'+c:'');
/* 個股資料畫好後呼叫：剛從「#instrument」進來就取代那一格紀錄，直接在頁內改查別檔才新增一格 */
function instSetHash(code){
  const e=document.getElementById('inst-result');if(e)e.dataset.code=code||'';
  if(window._curPage!=='instrument'||!code)return;
  const h=instHashOf(code);if(location.hash===h)return;
  try{history[location.hash.includes('/')?'pushState':'replaceState']({p:'instrument'},'',h);}catch(x){}
}
async function instShare(name,code){
  const url=location.origin+location.pathname+instHashOf(code);
  try{if(navigator.share&&matchMedia('(pointer:coarse)').matches){await navigator.share({title:name+' '+code,url});return;}}
  catch(e){if(e&&e.name==='AbortError')return;}
  try{await navigator.clipboard.writeText(url);toast('已複製連結');}catch(e){toast(url);}
}
(function(){
  const valid=id=>!!(id&&/^[a-z0-9]+$/.test(id)&&document.getElementById('page-'+id));
  const _go=go;let fromHist=false;
  window.go=function(id){
    const a=document.activeElement,byNav=!!(a&&a.closest&&a.closest('#side,#tabbar'));
    const r=_go.apply(this,arguments);
    try{
      if(valid(id)&&window._curPage===id){
        const h=id==='instrument'?instHashOf(instShown()):id==='compare'?cpHash():'#'+id;
        if(!fromHist&&location.hash!==h)history.pushState({p:id},'',h);
        if(byNav){const t=document.getElementById('page-title');if(t){t.setAttribute('tabindex','-1');t.focus({preventScroll:true});}}
      }
    }catch(e){}
    return r;
  };
  /* 12/26 UX-1：個股網址帶代號（#instrument/2330），重新整理、分享、上一頁都回到同一檔；代號格式不對就當成沒有代號 */
  const fromHash=()=>{const [id0,arg]=location.hash.slice(1).split('/'),id=id0||'overview';if(!valid(id))return;
    fromHist=true;try{
      if(id==='instrument'&&INST_CODE.test(arg||'')){if(arg.toUpperCase()!==instShown()||window._curPage!==id)goToInstrument(arg.toUpperCase());}
      else if(id==='compare'&&arg){cpSet(arg.split(','));if(window._curPage!==id)window.go(id);}
      else if(id!==window._curPage)window.go(id);
    }finally{fromHist=false;}};
  window.addEventListener('popstate',fromHash);
  document.addEventListener('DOMContentLoaded',()=>{if(location.hash.length>1)fromHash();});
  document.addEventListener('keydown',e=>{
    if(e.key!=='Escape')return;
    const sd=document.getElementById('side');
    if(sd&&sd.classList.contains('open')){closeSide();const h=document.getElementById('hamburger');if(h&&h.offsetParent)h.focus();}
  });
})();

// ★ 新增：2026-09-29——手動切換電腦版／手機版（使用者要求）。預設不強制套用
// 任何 class，維持原本「照實際螢幕寬度自動判斷」的行為；只有使用者真的按過
// 一次按鈕之後，才會固定成 force-mobile／force-desktop 並記在 localStorage
// （只存在使用者這台裝置的瀏覽器裡，不會送到後端、也不影響其他人），下次
// 開啟同一台裝置、同一個瀏覽器會記住上次選的版本。沒按過的話，改變瀏覽器
// 視窗寬度仍然會照原本的 @media 規則自動切換。
function effectiveViewMode(){
  const html=document.documentElement;
  if(html.classList.contains('force-mobile'))return 'mobile';
  if(html.classList.contains('force-desktop'))return 'desktop';
  return window.matchMedia('(max-width:640px)').matches?'mobile':'desktop';
}
function updateViewToggleBtn(){
  const btn=document.getElementById('view-toggle-btn');if(!btn)return;
  const m=effectiveViewMode();
  btn.textContent=m==='mobile'?'電腦版':'手機版';
  btn.title=m==='mobile'?'切換成電腦版顯示（可能需要橫向捲動）':'切換成手機版顯示';
}
function applyForcedMode(mode){
  const html=document.documentElement;
  html.classList.remove('force-mobile','force-desktop');html.removeAttribute('data-auto-mobile');
  if(mode)html.classList.add(mode==='mobile'?'force-mobile':'force-desktop');
  updateViewToggleBtn();
  try{
    if(mode)localStorage.setItem('dashViewMode',mode);
    else localStorage.removeItem('dashViewMode');
  }catch(e){/* 私密瀏覽模式等情況下 localStorage 可能不可用，不影響切換本身 */}
  try{if(window.__dev){window.__dev.manual=mode||'';}if(window.__devGeo)window.__devGeo();}catch(e){}   /* 2026-12-02：同步頁首的版面判斷 */
}
/* ★ 2026-12-02 裝置自動適應：顯示目前偵測結果（系統／瀏覽器只是推測，版面依實際可用空間決定） */
const DEV_ZH={os:{ios:'iPhone（iOS）',ipados:'iPad（iPadOS）',android:'Android',windows:'Windows',mac:'Mac',chromeos:'ChromeOS',linux:'Linux',other:'無法確認'},
  br:{safari:'Safari',chrome:'Chrome',edge:'Edge',firefox:'Firefox',samsung:'三星瀏覽器',other:'無法確認'},
  layout:{mobile:'手機版',tablet:'平板版（寬版＋觸控）',desktop:'電腦版'},display:{browser:'一般瀏覽器',app:'主畫面 App 模式',fullscreen:'全螢幕',['minimal-ui']:'精簡瀏覽器'}};
function devSafeArea(){
  try{const p=document.createElement('div');p.style.cssText='position:fixed;left:0;top:0;visibility:hidden;padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px)';
    document.body.appendChild(p);const c=getComputedStyle(p),v=[c.paddingTop,c.paddingRight,c.paddingBottom,c.paddingLeft].map(x=>Math.round(parseFloat(x)||0));p.remove();return v;}catch(e){return [0,0,0,0];}
}
function devInfoLines(){
  try{window.__devGeo&&window.__devGeo();}catch(e){}
  const d=window.__dev||{},sa=devSafeArea();
  return [['系統（推測）',DEV_ZH.os[d.os]||d.os||'—'],['瀏覽器（推測）',DEV_ZH.br[d.br]||d.br||'—'],
    ['目前版面',(DEV_ZH.layout[d.layout]||d.layout||'—')+(d.manual?'（手動指定）':'（自動）')],
    ['可用畫面',`${d.w||'—'} × ${d.h||'—'}（${d.land?'橫放':'直放'}）`],['像素密度',d.dpr?('×'+(+d.dpr).toFixed(2)):'—'],
    ['操作方式',d.coarse?'觸控為主':'滑鼠／觸控板為主'],['開啟方式',DEV_ZH.display[d.display]||d.display||'—'],
    ['螢幕安全區（上／右／下／左）',sa.join(' / ')+' px'],['佈景',document.documentElement.getAttribute('data-theme')==='dark'?'深色':'淺色']];
}
function devInfoRender(){const el=document.getElementById('dev-info');if(!el)return;el.innerHTML=devInfoLines().map(([k,v])=>`<div><span style="color:var(--t3)">${escH(k)}：</span><b>${escH(v)}</b></div>`).join('');}
function devInfoCopy(btn){const t=devInfoLines().map(([k,v])=>k+'：'+v).join('\n')+'\n'+navigator.userAgent;
  const ok=()=>{try{toast('已複製裝置資訊');}catch(e){}};
  try{navigator.clipboard.writeText(t).then(ok,()=>{prompt('請手動複製：',t);});}catch(e){try{prompt('請手動複製：',t);}catch(e2){}}}
function guideTab(k){
  document.querySelectorAll('#guide-tabs button').forEach(b=>b.classList.toggle('on',(b.getAttribute('onclick')||'').includes("'"+k+"'")));
  document.querySelectorAll('.guide-sec').forEach(s=>s.classList.toggle('on',s.id==='guide-'+k));
}
function _cv(n){return getComputedStyle(document.documentElement).getPropertyValue(n).trim()}
/* 2026-12-02 個人設定：目前漲跌配色（圖表用）。紅漲綠跌／綠漲紅跌／色弱友善由 html[data-mp] 決定，見 #ux-palette */
function _pal(){return {u:_cv('--chart-up')||'#e5484d',d:_cv('--chart-down')||'#18a957',um:_cv('--chart-up-mid')||'#f08b8e',dm:_cv('--chart-down-mid')||'#5fbf86'};}
// ★ 2026-11-11 P2-A B01：資訊密度切換——compact 只縮表格/列間距（主要閱讀文字維持 14px 下限），
//   偏好存本機 localStorage（try/catch，私密模式失敗也能用），不影響任何模型參數或會員資料。
function toggleDensity(){
  const on=document.documentElement.classList.toggle('density-compact');
  try{localStorage.setItem('dashDensity',on?'compact':'comfort');}catch(e){}
  const b=document.getElementById('density-btn');if(b)b.setAttribute('aria-pressed',String(on));
  try{toast(on?'已切換為緊湊密度（只縮間距，偏好存於本機）':'已切換為舒適密度');}catch(e){}
}
/* 2026-12-02（使用者：可調整的東西集中到設定頁）：主題三選一——淺色／深色／跟隨系統（裝置切換深淺色時自動跟著換） */
function themeMode(){try{const t=localStorage.getItem('dashTheme');if(t==='system'||t==='dark'||t==='light')return t;}catch(e){}return document.documentElement.getAttribute('data-theme')==='dark'?'dark':'light';}
function applyThemeMode(mode,fromServer){
  if(!['light','dark','system'].includes(mode))return;
  try{localStorage.setItem('dashTheme',mode);}catch(e){}
  const dark=mode==='system'?!!(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches):mode==='dark';
  if((document.documentElement.getAttribute('data-theme')==='dark')!==dark)_themeApply(dark?'dark':'light');
  if(!fromServer){try{MyPrefs.set({theme:mode});}catch(e){}}
}
try{matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{if(themeMode()==='system'){applyThemeMode('system',true);try{uiRepaint();}catch(e){}}});}catch(e){}
function toggleTheme(){
  const next=document.documentElement.getAttribute('data-theme')==='dark'?'light':'dark';
  try{localStorage.setItem('dashTheme',next);}catch(e){}
  try{MyPrefs.set({theme:next});}catch(e){}   // 主題偏好同步到帳號（登入時）
  _themeApply(next);
}
function _themeApply(next){
  const html=document.documentElement;
  html.setAttribute('data-theme',next);
  const m=document.querySelector('meta[name=theme-color]');if(m)m.content=next==='dark'?'#0b0b0d':'#f1f1ef';
  try{if(_eqChart){const d=_eqChart.data.datasets[0],sc=_eqChart.options.scales;d.borderColor=_cv('--ink');d.backgroundColor=_cv('--ink')+'12';sc.x.ticks.color=_cv('--t3');sc.y.ticks.color=_cv('--t3');sc.y.grid.color=_cv('--line');_eqChart.update();}}catch(e){}
}
/* ★ 2026-12-02 個人設定（使用者：「參考大型金融網站，讓大家自行調整，先從簡單的做」；Codex 建議第一批 8 項，
   docs/research/codex/codex_20261202_personalization_answer.md）。全部只改「畫面怎麼顯示」，
   不會影響任何訊號、評分、風控、推播或掃描結果。未登入存在這台瀏覽器；登入後主題、漲跌配色、自選股樣式／排序同步到帳號。 */
const UiPrefs={
  DEF:{theme:'light',view:'auto',density:'comfort',mp:'tw',qflash:'on',wlView:'quote',wlSort:'code',wlDir:1},
  get(){const h=document.documentElement;let qf='on';try{qf=localStorage.getItem('dashQuoteFlash')==='off'?'off':'on';}catch(e){}
    let vm='auto';try{const v=localStorage.getItem('dashViewMode');if(v==='mobile'||v==='desktop')vm=v;}catch(e){}
    return {theme:themeMode(),view:vm,density:h.classList.contains('density-compact')?'compact':'comfort',
      mp:['tw','intl','acc'].includes(h.getAttribute('data-mp'))?h.getAttribute('data-mp'):'tw',qflash:qf,
      wlView:(typeof _mw!=='undefined'&&_mw.view)||'quote',wlSort:(typeof _mw!=='undefined'&&_mw.sort&&_mw.sort.k)||'code',wlDir:(typeof _mw!=='undefined'&&_mw.sort&&_mw.sort.d)||1};},
  setTheme(v){applyThemeMode(v);uiRepaint();},
  setView(v){applyForcedMode(v==='mobile'||v==='desktop'?v:null);},
  setDensity(v){const on=v==='compact';document.documentElement.classList.toggle('density-compact',on);
    try{localStorage.setItem('dashDensity',on?'compact':'comfort');}catch(e){}
    const b=document.getElementById('density-btn');if(b)b.setAttribute('aria-pressed',String(on));},
  setMp(v,fromServer){v=['tw','intl','acc'].includes(v)?v:'tw';document.documentElement.setAttribute('data-mp',v);
    try{localStorage.setItem('dashMarketPalette',v);}catch(e){}
    if(!fromServer){try{MyPrefs.set({marketPalette:v});}catch(e){}}
    uiRepaint();},
  setQflash(v){const off=v==='off';if(off)document.documentElement.setAttribute('data-qflash','off');else document.documentElement.removeAttribute('data-qflash');
    try{localStorage.setItem('dashQuoteFlash',off?'off':'on');}catch(e){}},
  setWlView(v){if(!['quote','trend','basic','chips'].includes(v)||typeof _mw==='undefined')return;_mw.view=v;_mw.data=null;mwSavePref();},
  setWlSort(k,d){if(typeof _mw==='undefined'||!['code','name','price','change_pct','volume_lots'].includes(k))return;_mw.sort={k:k,d:d===-1?-1:1};mwSavePref();},
  reset(){const D=UiPrefs.DEF;UiPrefs.setTheme(D.theme);UiPrefs.setView(D.view);UiPrefs.setDensity(D.density);UiPrefs.setMp(D.mp);
    UiPrefs.setQflash(D.qflash);UiPrefs.setWlView(D.wlView);UiPrefs.setWlSort(D.wlSort,D.wlDir);}
};
/* 換配色／主題後重畫：SVG 與 CSS 會自動跟色；用 JS 算好顏色的區塊（市場體質儀表等）重畫一次 */
function uiRepaint(){
  try{if(_state&&window._curPage&&window._curPage!=='settings')renderAll(_state);}catch(e){}
  try{if(window._curPage==='instrument'&&typeof v5Draw==='function')v5Draw();}catch(e){}
  try{if(window._curPage==='settings')stRender();}catch(e){}
}
function stRender(){
  const el=document.getElementById('st-root');if(!el)return;const P=UiPrefs.get(),login=!!(typeof _me!=='undefined'&&_me&&_me.user);
  const opt=(name,cur,items,fn)=>`<div class="st-opts" role="radiogroup" aria-label="${escA(name)}">${items.map(([v,l,sub])=>`<button type="button" class="st-opt${cur===v?' on':''}" role="radio" aria-checked="${cur===v}" onclick="${fn}('${v}');stRender()"><b>${escH(l)}</b>${sub?`<small>${escH(sub)}</small>`:''}</button>`).join('')}</div>`;
  const row=(t,d,ctl,scope)=>`<div class="st-row"><div class="st-l"><div class="st-t">${escH(t)}</div><div class="st-d">${escH(d)}</div><div class="st-sc">${escH(scope)}</div></div><div class="st-c">${ctl}</div></div>`;
  const sync=login?(MyPrefs.syncErr?'上次同步到帳號失敗，目前只存在這台瀏覽器':MyPrefs.loadErr?'帳號設定暫時讀不到，目前使用這台瀏覽器的設定':'已同步到你的帳號'):'存在這台瀏覽器（登入後可同步到帳號）',local='只存在這台裝置';
  const prev=`<div class="st-prev" aria-label="配色預覽"><div class="st-pn">配色範例，不是真實行情</div>
    <div class="st-pq"><span>範例股 A</span><b class="up">▲ +12.50（+1.15%）</b></div>
    <div class="st-pq"><span>範例股 B</span><b class="down">▼ −2.00（−0.95%）</b></div>
    <div class="st-pq"><span>範例股 C</span><b style="color:var(--t3)">— 0.00（0.00%）</b></div>
    <svg viewBox="0 0 120 64" class="st-k" role="img" aria-label="K 線與成交量預覽"><line x1="22" y1="6" x2="22" y2="40" style="stroke:var(--chart-up)"/><rect x="15" y="12" width="14" height="20" style="fill:var(--chart-up)"/>
      <line x1="52" y1="10" x2="52" y2="44" style="stroke:var(--chart-down)"/><rect x="45" y="18" width="14" height="20" style="fill:var(--chart-down)"/>
      <line x1="82" y1="4" x2="82" y2="34" style="stroke:var(--chart-up)"/><rect x="75" y="8" width="14" height="16" style="fill:var(--chart-up)"/>
      <rect x="15" y="50" width="14" height="12" style="fill:var(--chart-up);opacity:.6"/><rect x="45" y="54" width="14" height="8" style="fill:var(--chart-down);opacity:.6"/><rect x="75" y="46" width="14" height="16" style="fill:var(--chart-up);opacity:.6"/></svg>
    <div class="st-br" aria-label="漲跌家數預覽"><i style="flex:5;background:var(--chart-up)"></i><i style="flex:2;background:var(--s3)"></i><i style="flex:3;background:var(--chart-down)"></i></div>
    <div class="st-pl"><span class="up">上漲 512 家</span><span style="color:var(--t3)">平盤 198 家</span><span class="down">下跌 301 家</span></div></div>`;
  el.innerHTML=`<div class="st-wrap">
  <section class="st-card"><h3>行情與圖表</h3>
    ${row('漲跌配色','K 線、報價、漲跌家數、熱力圖、成交量柱一起換色。台股慣例是紅漲綠跌。',opt('漲跌配色',P.mp,[['tw','紅漲綠跌','台股慣例'],['intl','綠漲紅跌','海外慣例'],['acc','橘漲藍跌','色弱友善']],'UiPrefs.setMp'),sync)}
    ${prev}
    ${(()=>{const K=KlPrefs.get();return row('K 線均線',`個股 K 線要畫哪幾條均線（可複選，至少一條、最多 ${KL_MA_MAX} 條）。120／240 日約等於半年線、年線。其他週期（2～400）可在 K 線的「指標」選單裡設定。`,`<div class="st-opts" role="group" aria-label="K 線均線">${[...new Set([...KL_MA_ALL,...K.mas])].sort((a,b)=>a-b).map(n=>`<button type="button" class="st-opt${K.mas.includes(n)?' on':''}" aria-pressed="${K.mas.includes(n)}" onclick="stKlMa(${n})"><b>MA${n}</b></button>`).join('')}</div>`,sync)
      +row('K 線預設副圖',`打開個股時，K 線下方要顯示哪些指標（可複選，最多 ${KL_SUB_MAX_D} 個、手機只顯示前 ${KL_SUB_MAX} 個，依點選順序由上往下排）。看圖時也可以隨時新增、移除、上下移動，會記住。`,`<div class="st-opts" role="group" aria-label="K 線預設副圖">${KL_SUBS.map(([v,l])=>`<button type="button" class="st-opt${K.subs.includes(v)?' on':''}" aria-pressed="${K.subs.includes(v)}" onclick="stKlSub('${v}')"><b>${escH(l)}</b></button>`).join('')}</div>`,sync)
      +row('K 線預設疊圖','主圖上預設疊加哪些指標（可複選，也可以都不選）：均線、EMA、布林通道、SAR、一目均衡表、唐奇安、肯特納、包絡線、超級趨勢等。參數在 K 線的「指標」選單裡調整。',`<div class="st-opts" role="group" aria-label="K 線預設疊圖">${KL_OVS.map(([v,l])=>`<button type="button" class="st-opt${K.ovs.includes(v)?' on':''}" aria-pressed="${K.ovs.includes(v)}" onclick="stKlOv('${v}')"><b>${escH(l)}</b></button>`).join('')}</div>`,sync)
      +row('K 線價格座標','一般座標看價差；對數座標看漲跌比例，拉長到 3 年、5 年時比較不失真。',opt('K 線價格座標',K.log?'log':'lin',[['lin','一般'],['log','對數']],'stKlLog'),sync);})()}
    ${row('行情更新閃動','報價更新時，該格底色短暫閃一下。覺得干擾可以關掉（系統設定「減少動態效果」時本來就不會閃）。',opt('行情更新閃動',P.qflash,[['on','開啟'],['off','關閉']],'UiPrefs.setQflash'),local)}
  </section>
  <section class="st-card"><h3>外觀與版面</h3>
    ${row('主題','淺色、深色，或跟隨這台裝置的系統設定（手機、電腦切換深淺色時自動跟著換）。',opt('主題',P.theme,[['light','淺色'],['dark','深色'],['system','跟隨系統']],'UiPrefs.setTheme'),sync)}
    ${row('版型','自動會依螢幕大小、直放或橫放判斷；也可以固定成手機版或電腦版。',opt('版型',P.view,[['auto','自動','建議'],['mobile','手機版'],['desktop','電腦版']],'UiPrefs.setView'),local)}
    ${row('資訊密度','緊湊會縮小表格列距，一個畫面看到更多股票；字級不變。',opt('資訊密度',P.density,[['comfort','舒適'],['compact','緊湊']],'UiPrefs.setDensity'),local)}
  </section>
  <section class="st-card"><h3>自選股</h3>
    ${row('預設樣式','打開自選股時先顯示哪一種欄位組合。',opt('自選股預設樣式',P.wlView,[['quote','報價'],['basic','基本面'],['chips','籌碼']],'UiPrefs.setWlView'),sync)}
    ${row('預設排序','自選清單預設的排列方式。',`<div class="st-sort"><select aria-label="自選股排序欄位" onchange="UiPrefs.setWlSort(this.value,UiPrefs.get().wlDir);stRender()">${[['code','代號'],['name','名稱'],['price','成交價'],['change_pct','漲跌幅'],['volume_lots','成交量']].map(([v,l])=>`<option value="${v}"${P.wlSort===v?' selected':''}>${l}</option>`).join('')}</select>${opt('排序方向',String(P.wlDir),[['1','由小到大'],['-1','由大到小']],'stDir')}</div>`,sync)}
    ${login?row('事件提醒','交易日開盤前，自選股隔天要除權息、或這幾天有法說會時，在右上角鈴鐺放一則通知；每天最多一則，沒有事件就不通知。',opt('事件提醒',(MyPrefs._server||{}).events===false?'off':'on',[['on','開啟'],['off','關閉']],'stEvents'),sync):''}
  </section>
  ${(typeof _me!=='undefined'&&_me&&_me.login_enabled&&_me.user&&!_me.user.owner)?`<section class="st-card"><h3>刪除我的帳號</h3>
    <p class="st-note">永久刪除帳號，以及自選股、分組、到價提醒、個人設定、K 線畫線、圖表範本、個股筆記與持股成本、站內通知、問題回報、登入與同意紀錄，刪除後無法復原。詳見<a href="/privacy" target="_blank" rel="noopener">隱私說明</a>。</p>
    <div class="st-del"><input id="st-del-in" aria-label="輸入「刪除」兩個字確認" placeholder="輸入「刪除」兩個字確認" autocomplete="off"><button type="button" class="btn" onclick="stDelAcct()">永久刪除帳號</button></div>
    <p id="st-del-msg" class="st-note" role="status" aria-live="polite"></p></section>`:''}
  <div class="st-foot"><button type="button" class="btn" onclick="UiPrefs.reset();KlPrefs.set(Object.assign({},KlPrefs.DEF,{mas:KlPrefs.DEF.mas.slice(),vo:Object.assign({},KlPrefs.DEF.vo)}));stRender();try{toast('已恢復預設：紅漲綠跌、淺色、自動版型、舒適密度、行情閃動開啟、自選股報價／代號排序、K 線 MA5／20／60＋成交量')}catch(e){}">恢復全部預設</button>
    <span class="st-note">這些設定只改變你自己的畫面，不會影響任何訊號、評分、風控、推播或掃描結果。</span></div>
  </div>`;
}
/* 2026-12-03 全站檢視：本人可自行永久刪除帳號（後端同時刪掉所有個人資料表與問題回報）。確認在頁面上完成，不用瀏覽器對話框 */
async function stDelAcct(){const i=document.getElementById('st-del-in'),m=document.getElementById('st-del-msg');if(!i||!m)return;
  if(i.value.trim()!=='刪除'){m.textContent='請在框內輸入「刪除」兩個字，再按「永久刪除帳號」。';i.focus();return;}
  m.textContent='刪除中…';
  try{const r=await fetch('/api/my/account/delete',{method:'POST',headers:TS_H,body:JSON.stringify({confirm:'刪除'})});const j=await r.json().catch(()=>({}));
    if(!r.ok||!j.ok){m.textContent=(j&&j.error)||'刪除失敗，請稍後再試。';return;}
    try{clearPrivateState();}catch(e){}m.textContent='帳號與所有站內資料已刪除，即將回到首頁。';setTimeout(()=>{location.href='/';},1500);
  }catch(e){m.textContent='連線失敗，帳號尚未刪除，請稍後再試。';}}
function stKl(k,v){const p=KlPrefs.get();p[k]=v;KlPrefs.set(p);stRender();}
function stKlOv(v){const p=KlPrefs.get(),i=p.ovs.indexOf(v);if(i>=0)p.ovs.splice(i,1);else p.ovs.push(v);p.ovs=klOvSort(p.ovs);KlPrefs.set(p);stRender();}
function stKlSub(v){const p=KlPrefs.get(),i=p.subs.indexOf(v);if(i>=0)p.subs.splice(i,1);else{if(p.subs.length>=KL_SUB_MAX_D){try{toast(`副圖最多 ${KL_SUB_MAX_D} 個，請先取消一個`)}catch(e){}return;}p.subs.push(v);}KlPrefs.set(p);stRender();}
function stKlLog(v){stKl('log',v==='log');}
function stKlMa(n){const p=KlPrefs.get(),i=p.mas.indexOf(n);if(i>=0){if(p.mas.length<=1){try{toast('至少保留一條均線')}catch(e){}return;}p.mas.splice(i,1);}else{if(p.mas.length>=KL_MA_MAX){try{toast(`均線最多 ${KL_MA_MAX} 條，請先取消一條`)}catch(e){}return;}p.mas.push(n);}p.mas.sort((a,b)=>a-b);KlPrefs.set(p);stRender();}
function stEvents(v){MyPrefs.set({events:v==='on'});}
function stDir(v){UiPrefs.setWlSort(UiPrefs.get().wlSort,+v===-1?-1:1);}
// ── 無障礙：所有只有 onclick 的 div／span 補上按鈕角色與鍵盤操作（Enter／空白鍵）──
function rowKey(e){if(e.target===e.currentTarget&&(e.key==='Enter'||e.key===' ')){e.preventDefault();e.currentTarget.click();}}   /* 可點的表格列：Enter／空白鍵等同點擊 */
(function a11yClickables(){
  const SEL='[onclick]:not(button):not(a):not(input):not(select):not(textarea):not(summary):not(tr):not(td):not([role])';
  function fix(root){
    try{root.querySelectorAll(SEL).forEach(e=>{e.setAttribute('role','button');if(!e.hasAttribute('tabindex'))e.tabIndex=0;});}catch(x){}
  }
  document.addEventListener('keydown',ev=>{
    if(ev.key!=='Enter'&&ev.key!==' ')return;
    const t=ev.target;
    if(t&&t.getAttribute&&t.getAttribute('role')==='button'&&t.hasAttribute('onclick')){ev.preventDefault();t.click();}
  });
  let pend=false;
  function sched(){if(pend)return;pend=true;requestAnimationFrame(()=>{pend=false;fix(document);});}
  fix(document);
  new MutationObserver(sched).observe(document.body,{childList:true,subtree:true});
})();
function toggleViewMode(){
  applyForcedMode(effectiveViewMode()==='mobile'?'desktop':'mobile');
}
// 「回到自動版型」浮動鈕：只在強制套用版型時出現（CSS 控制），一鍵清除強制、恢復照螢幕自動判斷。
function resetViewMode(){applyForcedMode(null);}
(function mountAutoBtn(){
  try{
    if(document.getElementById('view-auto-btn'))return;
    const b=document.createElement('button');
    b.id='view-auto-btn';b.type='button';b.textContent='↩ 回到自動版型';
    b.title='清除手動的手機版／電腦版設定，恢復照螢幕寬度自動判斷';
    b.setAttribute('aria-label','回到自動版型');
    b.addEventListener('click',resetViewMode);
    (document.body||document.documentElement).appendChild(b);
  }catch(e){}
})();
(function initViewMode(){
  let saved=null;
  try{saved=localStorage.getItem('dashViewMode');}catch(e){}
  if(saved==='mobile'||saved==='desktop')applyForcedMode(saved);
  else updateViewToggleBtn();
})();
window.addEventListener('resize',()=>{
  const html=document.documentElement;
  if(!html.classList.contains('force-mobile')&&!html.classList.contains('force-desktop'))updateViewToggleBtn();
});

// Fetch


// ===== 基本面 =====
const FG_CLS={強:'s',中:'m',弱:'w',差:'x'};
function fundChip(s){
  if(s.fund_grade===undefined&&s.fund_score===undefined)return '';
  if(s.fund_score===null||s.fund_score===undefined)return `<div class="fchip"><span class="k">基本面</span><span class="t" style="color:var(--t3)">資料不足，未納入評分</span></div>`;
  return `<div class="fchip"><span class="k">基本面</span><span class="g ${FG_CLS[s.fund_grade]||'w'}">${s.fund_grade}</span><b>${s.fund_score}</b><span class="t">${(s.fund_tags||[]).slice(0,3).join('　')}</span></div>`;
}
function fundBlock(f){
  if(!f||f.error)return '';
  if(f.score===null||f.score===undefined)return `<div class="sec-label" style="margin-top:0"><div class="bar"></div><div class="tx">基本面體檢</div></div><div class="fund"><div class="empty" style="padding:20px">這檔的基本面資料涵蓋不足（${f.coverage}%），不評分。缺：${(f.missing||[]).join('、')||'—'}。</div></div>`;
  const P=f.parts||{};
  // 每個面向「這在看什麼」的白話說明，讓新手一眼懂（不是看數字，而是知道意義）
  const DMEAN={成長:'生意有沒有越做越大',獲利:'本業賺錢能力強不強',估值:'現在股價貴不貴'};
  const lvWord=s=>s>=70?['強','var(--up)']:s>=50?['普通','var(--warn)']:['偏弱','var(--down)'];
  const parts=['成長','獲利','估值'].filter(k=>P[k]).map(k=>{const v=P[k],w=lvWord(v.score);
    return `<div class="fbar"><span title="${DMEAN[k]}">${k}</span><div class="t"><i style="width:${v.score}%"></i></div><b style="color:${w[1]}">${v.score}<small style="font-weight:500"> ${w[0]}</small></b></div>`;}).join('')
    +`<div style="font-size:10.5px;color:var(--t3);line-height:1.6;margin-top:4px">成長＝生意有沒有越做越大　獲利＝賺錢能力強不強　估值＝現在股價貴不貴</div>`;
  // 一句話白話總評：挑每個面向的強弱講成人話，再加總體結論
  const ph=(name,s)=>{if(s==null)return null;const st=s>=70,wk=s<50;
    return name==='成長'?(st?'成長很快':wk?'成長偏慢':'成長穩定')
      :name==='獲利'?(st?'很會賺錢':wk?'獲利偏弱':'獲利中等')
      :(st?'股價便宜':wk?'股價偏貴':'股價合理');};
  const phrases=['成長','獲利','估值'].map(k=>P[k]?ph(k,P[k].score):null).filter(Boolean);
  const concl=f.score>=70?'整體基本面偏強':f.score>=50?'整體基本面中等':'整體基本面偏弱';
  const sayC=f.score>=70?'var(--up)':f.score>=50?'var(--warn)':'var(--down)';
  const say=`<div class="fund-say"><b>一句話：</b>這家公司${phrases.join('、')||'資料有限'}，<b style="color:${sayC}">${concl}</b>（${f.score} 分，滿分 100）。`
    +`<small>分數越高代表基本面越好；下面每一項都附白話解釋。</small></div>`;
  // 新手解讀：把關鍵數字翻成人話（只用實際有的數值，不編造）
  const g=P['成長'],pr=P['獲利'],va=P['估值'],tips=[];
  if(g&&g.yoy!=null)tips.push(['月營收年增 '+_sg(g.yoy,0)+'%','這個月賣的錢比「去年同一個月」'+(g.yoy>=0?'多':'少')+' '+Math.abs(Math.round(g.yoy))+'%'+(g.yoy>=20?'，成長很快':g.yoy<0?'，要留意是不是衰退':'')]);
  if(g&&g.cum_yoy!=null)tips.push(['累計營收年增 '+_sg(g.cum_yoy,0)+'%','今年到目前為止，總營收比去年同期'+(g.cum_yoy>=0?'多':'少')+' '+Math.abs(Math.round(g.cum_yoy))+'%（看整年趨勢、比單月穩）']);
  if(pr&&pr.op_margin!=null)tips.push(['營業利益率 '+_fmtN(pr.op_margin,1)+'%','每做 100 元生意、本業實際賺 '+Math.round(pr.op_margin)+' 元，數字越高越會賺']);
  if(va&&va.pe!=null)tips.push(['本益比 '+_fmtN(va.pe,1),'現在股價約等於這家公司「'+_fmtN(va.pe,1)+' 年的獲利」，數字越小代表越便宜（市場上 15 倍上下算普通）']);
  if(va&&va.yield!=null)tips.push(['殖利率 '+_fmtN(va.yield,1)+'%','若用現價買進並領股息，一年大約可領回 '+_fmtN(va.yield,1)+'%，越高越好（4% 以上算不錯）']);
  const tipsHtml=tips.length?`<div class="fund-tips">${tips.map(t=>`<div class="ft"><b>${t[0]}</b><span>${t[1]}</span></div>`).join('')}</div>`:'';
  const hist=(f.history||[]).filter(h=>h.yoy_pct!==null&&h.yoy_pct!==undefined);
  const mx=Math.max(10,...hist.map(h=>Math.abs(h.yoy_pct)));
  const spark=hist.length>=2?`<div style="font-size:11px;color:var(--t3);margin-top:12px">近 ${hist.length} 期月營收年增率（長條越高＝成長越多，往下＝衰退）</div><div class="spark">${hist.map(h=>`<i class="${h.yoy_pct<0?'n':''}" style="height:${Math.max(4,Math.abs(h.yoy_pct)/mx*100)}%"><b>${h.yoy_pct>0?'+':''}${Math.round(h.yoy_pct)}</b></i>`).join('')}</div>`:'<div style="font-size:11px;color:var(--t3);margin-top:12px">歷史月營收尚在累積（每月公告後自動存檔），之後這裡會出現趨勢圖。</div>';
  const r=f.revenue||{};
  return `<div class="sec-label" style="margin-top:0"><div class="bar"></div><div class="tx">基本面體檢</div></div><div class="fund"><div class="fund-top">
    <div class="fund-big" style="color:${f.score>=70?'var(--up)':f.score>=50?'var(--warn)':'var(--t3)'}">${f.score}<small>基本面${f.grade}　涵蓋 ${f.coverage}%</small></div>
    <div>${parts}</div></div>
    ${say}
    ${tipsHtml}
    <div class="tg">${(f.tags||[]).map(t=>`<span>${t}</span>`).join('')}</div>
    ${r.revenue?`<div style="font-size:11px;color:var(--t3);margin-top:10px">${fmtMinguoYM(r.period)} 營收 ${(r.revenue/100000).toFixed(1)} 億（去年同月 ${r.revenue_ly?(r.revenue_ly/100000).toFixed(1):'—'} 億）　累計 ${r.cum_revenue?(r.cum_revenue/100000).toFixed(1):'—'} 億</div>`:''}
    ${spark}
    <div style="font-size:10.5px;color:var(--t3);margin-top:10px">「涵蓋 ${f.coverage}%」＝這次有多少比例的基本面資料抓得到；越高越完整。本區只客觀說明數字，僅供研究參考，不構成投資建議。</div></div>`;
}
let _radarLoaded=false;
const RADAR_DESC={growth:'單月年增 ≥ 20%，且累計年增 ≥ 10%：營收不是只有這個月好看。',accel:'單月年增 ≥ 15%，且比累計年增高 8 個百分點以上、月增為正：成長正在加速。',value:'營收年增為正、本益比 15 倍以下、殖利率 4% 以上：便宜又還在成長。'};
let _radarSeq=0;   /* UI5 第 3 輪：快速切換頁籤時只讓最新一次請求更新說明與表格 */
async function fetchRadar(kind,btn){
  _radarLoaded=true;const seq=++_radarSeq;
  if(btn){document.querySelectorAll('#radar-tabs button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');}
  setEl('radar-desc',RADAR_DESC[kind]||'');
  const tb=document.getElementById('radar-tbody');tb.innerHTML='<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--t3)">載入中…</td></tr>';
  try{
    const d=await(await fetch('/api/fundamentals_radar?kind='+kind,{cache:'no-store'})).json();
    if(seq!==_radarSeq)return;
    if(d.error)throw new Error(d.error);
    if(kind==='value'&&d.valuation_missing&&d.rows.length){const m=d.valuation_missing_markets||[];setEl('radar-desc',(RADAR_DESC[kind]||'')+(m.length===1?`（${m[0]==='TSE'?'上市':'上櫃'}估值暫時讀不到，名單只含${m[0]==='TSE'?'上櫃':'上市'}公司）`:''));}
    {const _ms=(kind==='value'&&d.valuation_missing)?(d.valuation_missing_markets||[]):[];   /* 空榜時也排除（p2sec Codex R1 LOW） */const st=(d.valuation_stale_markets||[]).filter(m=>!_ms.includes(m));if(st.length)setEl('radar-desc',((document.getElementById('radar-desc')||{}).textContent||'')+'（'+st.map(m=>m==='TSE'?'上市':'上櫃').join('、')+'估值這次沒更新，沿用較早的資料）');}   /* UI5 第 5 輪：舊版雷達也標出沿用舊值 */
    const pc=v=>v===null||v===undefined?'—':`<span style="color:${clr(v)}">${v>0?'+':''}${Number(v).toFixed(1)}%</span>`;
    tb.innerHTML=d.rows.length?d.rows.map(r=>`<tr style="cursor:pointer" onclick="goToInstrument('${jsA(r.code)}')"><td>${r.code}${r.has_signal?'<i class="dot-sig" title="近 7 天也有技術訊號"></i>':''}</td><td><b style="color:var(--t1)">${safe(r.name)}</b></td><td>${safe(r.sector)}</td><td>${r.revenue_yi}</td><td>${pc(r.yoy)}</td><td>${pc(r.mom)}</td><td>${pc(r.cum_yoy)}</td><td>${safe(r.pe)}</td><td>${r.yield===null||r.yield===undefined?'—':r.yield_anomaly?`<span style="color:var(--warn)" title="殖利率 >15%，多為資料問題，待核對；不列為高殖利率">${r.yield}% ⚠`:(+r.yield===0?'0%（未配息）':r.yield+'%')}</td><td>${r.score!==null?`<b>${r.score}</b>`:'—'}</td></tr>`).join(''):`<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--t3)">${d.empty_reason==='no_valuation_data'?'估值資料（本益比、殖利率）暫時讀不到，稍後重新整理再試；這不代表沒有符合條件的公司。':'目前沒有符合條件的公司'}</td></tr>`;
  }catch(e){if(seq!==_radarSeq)return;tb.innerHTML='<tr><td colspan="10" style="text-align:center;padding:30px;color:var(--t3)">載入失敗：'+esc2(_uMsg(e))+'</td></tr>';}
}
let _auditTimer=null;
async function fetchAudit(refresh){
  clearTimeout(_auditTimer);
  if(!await adGuard(()=>fetchAudit(refresh)))return;
  const tb=document.getElementById('audit-tbody');
  try{
    const [d,st]=await Promise.all([fetch('/api/audit'+(refresh?'?refresh=1':''),{cache:'no-store'}).then(r=>r.json()),fetch('/api/state',{cache:'no-store'}).then(r=>r.json()).catch(()=>({}))]);
    if(d.auth===false){adLock('登入已逾時，請重新登入。');return;}
    if(d.error)throw new Error(d.error);
    const a=st.scan_audit;
    setHtml('audit-scan',a?`<div class="kv"><span>掃描日期</span><span>${safe(a.date)}　耗時 ${a.duration_sec}s</span></div>
      <div class="kv"><span>掃描池／實際檢查</span><span>${a.universe} / ${a.examined} 檔</span></div>
      <div class="kv"><span>日線預篩 跳過／進入完整分析</span><span>${a.skipped} / ${a.passed}（跳過率 ${Number(a.skip_rate).toFixed(1)}%）</span></div>
      <div class="kv"><span>隨機 5% 抽查（跳過者改走完整流程）</span><span>${a.audited} 檔　<b style="color:${a.mismatch?'var(--alert)':'var(--t1)'}">${a.mismatch?'發現 '+a.mismatch+' 檔不一致':'0 檔不一致'}</b></span></div>
      <div class="kv"><span>官方末棒校正</span><span>檢查 ${a.recon_checked} 檔，修正 ${a.recon_fixed} 檔</span></div>`:'<div class="empty">尚未有掃描稽核紀錄（下一次盤後掃描完成後出現）。</div>');
    const L={match:['完全吻合','var(--t1)'],adjusted:['還原價（形狀一致）','var(--t2)'],mismatch:['不符','var(--alert)'],nodata:['無資料','var(--t3)'],error:['取得失敗','var(--alert)']};
    const sm=d.summary||{};
    setHtml('audit-sum',d.items&&d.items.length?`已稽核 ${d.items.length} 檔：吻合 ${sm.match||0}、還原價 ${sm.adjusted||0}、不符 ${sm.mismatch||0}、無資料／失敗 ${(sm.nodata||0)+(sm.error||0)}　<span style="color:var(--t3)">${d.generated_at||''}</span>`:'');
    if(d.running&&!d.items.length)tb.innerHTML='<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--t3)">正在向證交所／櫃買逐檔取得官方資料（約 30 秒）…</td></tr>';
    else tb.innerHTML=d.items.map(i=>{const l=L[i.status]||[i.status,''];
      return `<tr style="cursor:pointer" onclick="goToInstrument('${jsA(i.code||'')}')"><td><b style="color:var(--t1)">${safe(i.ticker)}</b></td><td>${safe(i.market||'')}</td><td>${i.compared??'—'}</td><td>${i.exact??'—'}</td><td style="color:${l[1]}"><b>${l[0]}</b></td><td>${i.vol_ratio_avg??'—'}</td><td style="white-space:normal;min-width:180px">${safe(i.note||'逐日開高低收皆與官方一致')}</td></tr>`}).join('');
    setHtml('audit-src',(d.sources||[]).map(x=>`<tr><td><b style="color:var(--t1)">${safe(x.name)}</b></td><td style="white-space:normal;min-width:120px">${safe(x.source)}</td><td style="white-space:normal;min-width:100px">${safe(x.update)}</td><td>${safe(x.coverage)}</td><td style="white-space:normal;min-width:160px">${safe(x.limits)}</td></tr>`).join(''));
    if(d.running)_auditTimer=setTimeout(()=>{if(document.getElementById('page-audit').classList.contains('on'))fetchAudit();},6000);
  }catch(e){tb.innerHTML='<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--t3)">載入失敗：'+esc2(e.message)+'</td></tr>';}
}

/* ★ LIVE14：unknown＝檢查無法完成（灰「?」，非綠勾、非異常）；na＝不適用（灰「—」）。 */
const STI={ok:['✓','var(--t1)'],warn:['!','var(--warn)'],fail:['✕','var(--alert)'],info:['i','var(--t3)'],unknown:['?','var(--t3)'],na:['—','var(--t3)']};
function chkRow(i){const m=STI[i.status]||STI.info;return `<div class="chk"><span class="chk-i" style="color:${m[1]};border-color:${m[1]}">${m[0]}</span><div class="chk-b"><b>${escH(i.name||'')}</b><span>${escH(i.detail||'')}</span></div></div>`;}
/* ★ 2026-12-02 Codex 實作規劃 D2：推播投遞紀錄。「結果不確定」不會自動重送，站主確認後才補發。 */
const DL_ZH={accepted:'已送達 Telegram',rejected:'被拒收',retryable:'待重試',unknown:'結果不確定',sending:'傳送中',pending:'待送'};
const JOB_ZH={done:'✅ 已完成',zero:'✅ 已完成（零筆）',running:'⏳ 執行中',pending:'… 尚未到時間',late:'🚨 逾時未完成',missing:'🚨 沒有開始',not_applicable:'— 休市不適用',failed:'🚨 失敗',blocked:'⚠️ 被擋下'};
async function loadJobs(){
  const el=document.getElementById('jobs-panel');if(!el)return;
  let d;try{const r=await fetch('/api/admin/jobs',{cache:'no-store'});if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){el.innerHTML='<div class="empty">'+(r.status===403?'僅站主可查看':'暫時讀不到排程紀錄')+'</div>';return;}d=await r.json();}catch(e){el.innerHTML='<div class="empty">暫時讀不到排程紀錄</div>';return;}
  const tk=d.scheduler_tick_min_ago;
  const head='<div class="note-box" style="margin-bottom:8px">'+escH(d.date||'')+(d.trading_day===false?'（休市）':'')+'・排程器心跳：'+(tk==null?'尚無紀錄':(tk>5?'🚨 '+escH(tk)+' 分鐘前（排程器可能停了）':escH(tk)+' 分鐘前'))+'</div>';
  const tr=(d.jobs||[]).map(j=>'<tr><td>'+escH(j.label)+'</td><td>'+escH(j.start)+'～'+escH(j.due)+'</td><td>'+escH(JOB_ZH[j.state]||j.state)+(j.reason?'<br><span style="color:var(--t3);font-size:11px">'+escH(j.reason)+'</span>':'')+'</td><td>'+escH(j.attempts==null?'—':j.attempts)+'</td></tr>').join('');
  el.innerHTML=head+'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">排程</th><th scope="col">應完成時段</th><th scope="col">狀態</th><th scope="col">嘗試次數</th></tr></thead><tbody>'+tr+'</tbody></table></div>';
}
async function loadDeliveries(){
  const el=document.getElementById('dl-panel');if(!el)return;
  let d;try{const r=await fetch('/api/admin/deliveries?limit=60',{cache:'no-store'});if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){el.innerHTML='<div class="empty">'+(r.status===403?'僅站主可查看':'暫時讀不到投遞紀錄')+'</div>';return;}d=await r.json();}catch(e){el.innerHTML='<div class="empty">暫時讀不到投遞紀錄</div>';return;}
  const c=d.counts||{},rows=d.rows||[];
  const sum=Object.keys(DL_ZH).filter(k=>c[k]).map(k=>escH(DL_ZH[k])+' '+c[k]).join('・')||'尚無紀錄';
  const warn=(c.unknown||0)+(c.rejected||0);
  const head='<div class="note-box" style="margin-bottom:8px">'+(warn?'⚠️ 有 '+warn+' 筆需要你確認（結果不確定或被拒收）。確定對方沒收到再按「補發」；系統不會自動重送，避免重複推播。<br>':'')+'統計：'+sum+'</div>';
  const tr=rows.map(r=>{const bad=r.status==='unknown'||r.status==='rejected'||r.status==='retryable';
    return '<tr><td>'+escH(r.occurrence_key||'')+'</td><td>'+escH(r.subject_key||'')+'</td><td>'+escH(r.recipient_key||'')+'<br><span style="color:var(--t3);font-size:11px">'+escH(r.roles||'')+'</span></td><td>'+escH(DL_ZH[r.status]||r.status)+(r.error?'<br><span style="color:var(--t3);font-size:11px">'+escH(r.error)+'</span>':'')+'</td><td>'+escH(String(r.updated_at||'').replace('T',' ').slice(0,16))+'</td><td>'+(bad?'<button type="button" class="btn" onclick="resendDelivery('+Number(r.id)+',this)">補發</button>':'')+'</td></tr>';}).join('');
  el.innerHTML=head+(rows.length?'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">場次</th><th scope="col">訊號</th><th scope="col">收件人</th><th scope="col">結果</th><th scope="col">時間（UTC）</th><th scope="col">操作</th></tr></thead><tbody>'+tr+'</tbody></table></div>':'')+dlReportIncomplete(d.report_incomplete||[],(d.reports||{}).counts||{},d);
}
function dlReportIncomplete(inc,rc,d){
  // W10b：盤前／盤後報告尚未送達的段落。確定沒收到再按「補送」；補送與自動重試共用同一段的發送權，不會重複送出
  // 12/06 三審 #4：後端報告區塊降級時（reports.error／report_incomplete_unavailable）明確顯示讀取失敗，不顯示成空白
  const dd=d||{},er=[];
  if((dd.reports||{}).error)er.push('報告投遞紀錄讀取失敗：'+escH(dd.reports.error));
  if(dd.report_incomplete_unavailable)er.push('報告未完成段落讀取失敗：'+escH(dd.report_incomplete_unavailable));
  const eb=er.length?'<div class="note-box" role="alert" style="margin:12px 0 8px;color:var(--alert)">⚠️ '+er.join('<br>⚠️ ')+'（這不代表沒有未完成的段落，請稍後重新整理）</div>':'';
  const rs=Object.keys(DL_ZH).filter(k=>rc&&rc[k]).map(k=>escH(DL_ZH[k])+' '+rc[k]).join('・');
  if(!inc.length)return eb+(rs?'<div class="note-box" style="margin:12px 0 8px">📰 站主報告投遞統計：'+rs+'</div>':'');
  const tr=inc.map(r=>'<tr><td>'+escH(r.occurrence_key||'')+'</td><td>'+escH(r.subject_key||'')+'</td><td>'+escH(DL_ZH[r.status]||r.status)+(r.error?'<br><span style="color:var(--t3);font-size:11px">'+escH(r.error)+'</span>':'')+(r.resend_status?'<br><span style="color:var(--t3);font-size:11px">補送：'+escH(DL_ZH[r.resend_status]||r.resend_status)+'</span>':'')+'</td><td>'+escH(String(r.updated_at||'').replace('T',' ').slice(0,16))+'</td><td>'+(r.status==='sending'?'':'<button type="button" class="btn" onclick="resendDelivery('+Number(r.id)+',this)">補送</button>')+'</td></tr>').join('');
  return eb+'<div class="note-box" style="margin:12px 0 8px">📰 站主報告未完成段落 '+inc.length+' 段'+(rs?'・統計：'+rs:'')+'（啟用投遞帳本時，待送、待重試的段落由排程每 10 分鐘自動補送；結果不確定或被拒收的不會自動重送；確定沒收到再按「補送」）</div><div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">場次</th><th scope="col">段落</th><th scope="col">結果</th><th scope="col">時間（UTC）</th><th scope="col">操作</th></tr></thead><tbody>'+tr+'</tbody></table></div>';
}
async function resendDelivery(id,btn){
  if(btn){btn.disabled=true;btn.textContent='補發中…';}
  try{const r=await fetch('/api/admin/deliveries/'+Number(id)+'/resend',{method:'POST',headers:{'X-TS':'1'}});const j=await r.json();toast(j.ok?('已補發：'+(DL_ZH[j.status]||j.status)):'補發未執行（'+(j.error||'失敗')+'）');}catch(e){toast('補發失敗');}
  loadDeliveries();
}
async function fetchHealth(manual,rt){
  if(!await adGuard(()=>fetchHealth(manual,rt)))return;
  rt=rt|0;
  const b=document.getElementById('hl-btn');if(manual&&b){b.disabled=true;b.textContent='檢查中…';}
  if(!rt)setHtml('hl-sum','<div class="empty">正在逐項檢查資料來源、排程、推播與策略狀態…</div>');
  try{
    const [h,st]=await Promise.all([fetch('/api/health',{cache:'no-store'}).then(r=>{if(r.status===401)throw new Error('401');return r.json();}),fetch('/api/settings',{cache:'no-store'}).then(r=>r.json())]);
    /* ★ 2026-12-20：健檢項目多、外部來源慢時後端最多等 8 秒就回 503 load_pending（背景繼續檢查）。
       原本直接顯示「健檢失敗」（正式環境 12/20 19:26 發生），改成顯示「背景仍在檢查」並每 5 秒自動再試，最多 12 次。 */
    if(h&&h.code==='load_pending'&&rt<12){
      setHtml('hl-sum','<div class="empty" role="status">健檢項目較多、外部來源回應較慢，背景仍在檢查，稍候自動顯示…</div>');
      if(b){b.disabled=false;b.textContent='立即健檢';}
      setTimeout(()=>{if(!window._curPage||window._curPage==='health')fetchHealth(false,rt+1);},5000);
      return;
    }
    if(h.error)throw new Error(h.error);
    const V={ok:['全部正常','var(--t1)'],warn:['有需要留意的項目','var(--warn)'],fail:['有項目異常','var(--alert)']}[h.verdict];
    setHtml('hl-sum',`<div style="font-family:var(--serif,'Noto Serif TC',serif);font-size:20px;font-weight:700;color:${V[1]}">${V[0]}</div><div style="font-size:12px;color:var(--t3);margin-top:4px">正常 ${h.counts.ok}　留意 ${h.counts.warn}　異常 ${h.counts.fail}${h.counts.unknown?`　未知 ${h.counts.unknown}`:''}${h.counts.na?`　不適用 ${h.counts.na}`:''}　參考 ${h.counts.info}　・　${h.generated_at}（台北）</div>${h.counts.unknown?`<div style="font-size:11px;color:var(--t3);margin-top:4px">「未知」＝該項檢查無法完成或取不到資料，不計入正常也不算異常；請以各項明細為準。</div>`:''}`);
    setHtml('hl-body',h.sections.map(sec=>`<div class="sec-label"><div class="bar"></div><div class="tx">${escH(sec.title||'')}</div></div><div class="panel card"><div class="panel-body" style="padding:6px 14px">${sec.items.map(chkRow).join('')}</div></div>`).join(''));
    setHtml('st-body',st.groups.map(g=>`<div class="panel card" style="margin-bottom:10px"><div class="panel-head"><span>${g.title}</span></div><div class="panel-body" style="padding:4px 14px">${g.items.map(x=>`<div class="kv" style="align-items:flex-start;gap:10px"><span style="flex:none;max-width:48%">${x.key}</span><span style="text-align:right;white-space:normal"><b>${x.value}</b>${x.note?`<br><small style="color:var(--t3);font-weight:400">${escH(x.note)}</small>`:''}</span></div>`).join('')}</div></div>`).join('')+`<div class="note-box">${escH(st.note)}</div>`);
  }catch(e){if(e.message==='401'){adLock('登入已逾時，請重新登入。');}else setHtml('hl-sum','<div class="empty">健檢失敗：'+esc2(e.message)+'</div>');}
  if(b){b.disabled=false;b.textContent='立即健檢';}
  loadUsagePanel();
}
async function loadUsagePanel(){
  const el=document.getElementById('usage-panel');if(!el)return;
  let d;try{d=await(await fetch('/api/usage',{cache:'no-store'})).json();}catch(e){el.innerHTML='<div class="empty">用量載入失敗</div>';return;}
  const nf=n=>n==null?'0':Number(n).toLocaleString('zh-TW');
  const L=d.llm||{},tot=L.total||{},tod=L.today||{};
  const provs=[...new Set([...Object.keys(tot),...Object.keys(tod)])];
  const pvName={gemini:'Gemini（免費）',groq:'Groq（免費）',anthropic:'Claude（付費）'};
  const nd=n=>n==null?'—':Number(n).toLocaleString('zh-TW');
  const qt=(L.quality||{}).total||{};
  const qNote=p=>{const q=qt[p]||{};const a=[];if(q.tokens_unknown)a.push(nf(q.tokens_unknown)+' 筆 token 未知');if(q.unconfirmed)a.push(nf(q.unconfirmed)+' 筆為估算待補');return a.length?`<div><small style="color:var(--t3)">${a.join('、')}（token 只計已知部分）</small></div>`:'';};
  let ai='';
  if(L.usage_unknown){
    ai=`<div class="empty" style="padding:12px">AI 用量紀錄暫時讀不到（資料庫）${L.pending_unwritten?'，有'+(L.pending_count!=null?' '+nf(L.pending_count)+' 筆':'')+'尚未寫入的用量，恢復後會自動補記':''}。額度無法確認期間不呼叫付費的 Claude。</div>`;
  }else if(provs.length){
    ai=`<div style="overflow-x:auto"><table class="tbl"><thead><tr><th>AI 供應商</th><th class="r">今日呼叫</th><th class="r">今日 token（進/出）</th><th class="r">累計呼叫</th><th class="r">累計 token（進/出）</th></tr></thead><tbody>`
      +provs.map(p=>{const t=tot[p]||{},y=tod[p]||{};return `<tr><td><b>${esc2(pvName[p]||p)}</b>${L.provider===p?' <span class="pill">使用中</span>':''}</td>`
        +`<td class="num r">${nf(y.calls)}</td><td class="num r">${nf(y.in)} / ${nf(y.out)}</td>`
        +`<td class="num r">${nf(t.calls)}</td><td class="num r">${nf(t.in)} / ${nf(t.out)}　<small style="color:var(--t3)">共 ${nf((t.in||0)+(t.out||0))}</small>${qNote(p)}</td></tr>`;}).join('')
      +`</tbody></table></div>`;
  }else{
    ai=`<div class="empty" style="padding:12px">目前沒有 AI token 用量紀錄${L.available?'（已設定供應商，產生報告後開始累積）':'（未設定任何 AI 金鑰，報告走規則式，不耗 token）'}。</div>`;
  }
  const fm=d.finmind||{};
  const fmHtml=`<div class="kv"><span>FinMind 財報額度</span><span>${fm.has_token?'已設 token（'+(fm.hourly_limit_source==='official'?'官方回報上限 ':fm.hourly_limit_source==='official_expired'?'沿用上次官方上限 ':'預設上限 ')+nf(fm.hourly_limit)+' 次/時'+(fm.official_usage&&fm.official_usage.count!=null?'，官方已用 '+nf(fm.official_usage.count)+(fm.official_usage.age_sec!=null?'（'+Math.round(fm.official_usage.age_sec/60)+' 分鐘前查詢）':''):'')+'）':'未設 token（免費上限 '+nf(fm.hourly_limit||300)+' 次/時）'}　剩餘約 <b>${nf(fm.budget_left)}</b> 次</span></div>`
    +(d.memory_rss_mb!=null?`<div class="kv"><span>本進程記憶體 RSS</span><span>${d.memory_rss_mb} MB</span></div>`:'')
    +(L.claude_budget_usd!=null?`<div class="kv"><span>Claude 額度期間花費（估算）</span><span>${L.claude_month_usd==null?'—':'約 US$'+Number(L.claude_month_usd).toFixed(2)}／上限 US$${Number(L.claude_budget_usd).toFixed(0)}　<small style="color:var(--t3)">到上限就不再呼叫 Claude，報告改用規則版摘要</small></span></div>`:'')
    +(L.last?`<div class="kv"><span>最近一次 AI 產生</span><span>${esc2((pvName[L.last.provider]||L.last.provider))}　${esc2(L.last.model||'')}　進 ${nd(L.last.in)}／出 ${nd(L.last.out)} token${L.last.usage_source==='estimate'?'（估算）':''}</span></div>`:'');
  el.innerHTML=`<div class="panel card"><div class="panel-body">${ai}</div></div>`
    +`<div class="panel card" style="margin-top:10px"><div class="panel-body">${fmHtml}</div></div>`
    +`<div class="mut" style="margin-top:6px">AI token 用量自 2026-10-20 起累積（存於資料庫、不隨部署清空；2026-12-20 起每次呼叫記一筆，部署時新舊實例同時記帳也不會互相覆蓋），只記 token 數與呼叫次數、不存內容。免費供應商（Gemini／Groq）token 不計費，此處供你掌握用量；FinMind 額度每小時自動回補。</div>`;
}
function qcClose(){document.getElementById('qc-modal').classList.remove('on');}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){const m=document.getElementById('qc-modal');if(m&&m.classList.contains('on'))qcClose();}});
async function qcRun(key){
  const m=document.getElementById('qc-modal'),bx=document.getElementById('qc-box');m.classList.add('on');
  bx.innerHTML='<div class="empty" style="padding:30px">正在用即時資料重新驗證這筆訊號…</div>';
  try{
    const d=await(await fetch('/api/signal_check/'+encodeURIComponent(key),{cache:'no-store'})).json();
    if(d.error){bx.innerHTML=`<div class="empty" style="padding:30px">${esc2(d.error)}</div><div style="text-align:center;padding-bottom:16px"><button class="btn" onclick="qcClose()">關閉</button></div>`;return;}
    const V={pass:['可執行','var(--t1)','所有關鍵項目通過'],caution:['謹慎','var(--warn)','有多項需要留意，建議縮小部位或等待'],reject:['不建議','var(--alert)','有關鍵項目未通過，不建議依此下單']}[d.verdict];
    bx.innerHTML=`<div class="qc-h"><div><div style="font-size:11px;color:var(--t3)">下單前質檢</div><div style="font-weight:700;font-size:16px">${escH(d.name||'')} ${escH(d.ticker||'')} <span class="sig-badge ${d.direction}">${d.direction==='buy'?'做多':'做空'}</span></div></div><button class="btn" onclick="qcClose()">✕</button></div>
      <div class="qc-v" style="border-color:${V[1]};color:${V[1]}"><b>${V[0]}</b><span>${V[2]}（異常 ${d.fail}、留意 ${d.warn}）</span></div>
      <div style="padding:2px 14px">${d.checks.map(chkRow).join('')}</div>
      <div style="font-size:10.5px;color:var(--t3);padding:8px 14px 14px">${escH(d.note)}　${d.generated_at}</div>`;
  }catch(e){bx.innerHTML='<div class="empty" style="padding:30px">質檢失敗：'+esc2(_uMsg(e))+'</div>';}
}

const AD_KIND={candidate:'候選',rejected:'被擋下',control:'對照',matched:'配對對照'};
function adGate(state,msg){
  document.getElementById('ad-main').style.display='none';
  document.getElementById('ad-gate').style.display='block';
  setEl('ad-gate-title',({learning:'策略學習',health:'系統檢查與設定',audit:'資料稽核',diag:'系統診斷'}[window._curPage]||'管理後台')+'・需要登入');
  const el=document.getElementById('ad-gate-body');
  if(state==='unconfigured'){
    el.innerHTML='<div style="font-size:13px;line-height:1.8">後台目前是<b>鎖定</b>狀態：尚未設定管理密碼。<br>請到 Render → taiwan-signal → Environment 新增環境變數 <b>ADMIN_PASSWORD</b>（至少 8 碼，建議 12 碼以上），儲存後服務會重新啟動，再回到這裡登入。<br><span style="color:var(--t3);font-size:11px">密碼只存在 Render，不會出現在程式碼或 GitHub。</span></div>';
    return;
  }
  el.innerHTML=`<div style="font-size:12px;color:var(--t3);margin-bottom:10px">${msg||'這裡包含策略的學習資料與後台資訊，僅限管理者查看。每次進入都需要輸入密碼，離開此頁會自動登出。'}</div>
    <form onsubmit="adLogin(event)" style="display:flex;gap:8px;flex-wrap:wrap">
      <input id="ad-pw" type="password" autocomplete="current-password" placeholder="管理密碼" style="flex:1;min-width:160px;padding:8px 10px;border:1px solid var(--line2);background:var(--paper,#fff);color:var(--t1);font-size:14px">
      <button class="btn primary" type="submit" id="ad-btn">登入</button></form>
    <div id="ad-err" style="color:var(--alert);font-size:12px;margin-top:8px;min-height:16px"></div>`;
}
async function adLogin(ev){
  ev.preventDefault();
  const pw=document.getElementById('ad-pw').value,btn=document.getElementById('ad-btn'),er=document.getElementById('ad-err');
  if(!pw)return;btn.disabled=true;btn.textContent='驗證中…';er.textContent='';
  try{
    const r=await fetch('/api/admin/login',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify({password:pw})});
    const d=await r.json();
    if(r.ok){document.getElementById('ad-pw').value='';adLogoutP=null;adLogoutBad=false;adAuthed=true;adLast=Date.now();document.getElementById('ad-gate').style.display='none';const f=adAfter||fetchLearning;adAfter=null;f();return;}
    er.textContent=d.error||'登入失敗';
  }catch(e){er.textContent='連線失敗：'+e.message;}
  btn.disabled=false;btn.textContent='登入';
}
var adAuthed=false,adAfter=null,adLast=Date.now(),adPing=0,AD_IDLE=5*60*1000;
function adGateCancel(){adAfter=null;document.getElementById('ad-gate').style.display='none';go('overview');}
// 後台頁面共用的登入檢查：未登入就跳出密碼視窗，登入成功後再執行 cb
async function adGuard(cb){
  try{
    // 12/06：上次登出沒完成（伺服器寫不進資料庫）→ 再試一次；仍失敗就要求重新輸入密碼，不沿用舊登入（並行呼叫共用同一次結果）
    if(!(await adSettleLogout())){adAfter=cb;adGate('login','上次登出未完成（伺服器暫時無法寫入），請重新輸入密碼。');return false;}
    const st=await(await fetch('/api/admin/status',{cache:'no-store'})).json();
    if(st.required===false){adAuthed=false;return true;}
    if(!st.configured){adAfter=null;adGate('unconfigured');return false;}
    if(!st.authed){adAfter=cb;adGate('login');return false;}
    adAuthed=true;return true;
  }catch(e){return true;}
}
function adLock(msg){
  if(!adAuthed&&document.getElementById('ad-gate').style.display==='block')return;
  adAuthed=false;adLogoutP=adDoLogout(true);
  const pg=window._curPage;
  adAfter=pg==='health'?()=>fetchHealth():pg==='audit'?()=>fetchAudit():pg==='diag'?()=>fetchDiag():pg==='members'?()=>loadMembersPage():pg==='fbadmin'?()=>fbLoadAdmin():()=>fetchLearning();
  ['ad-main'].forEach(i=>{const e=document.getElementById(i);if(e)e.style.display='none';});
  ['hl-sum','diag-body'].forEach(i=>{const e=document.getElementById(i);if(e)e.innerHTML='';});
  if(typeof _crwClear==='function')_crwClear();           // 12/26：鎖定時一併清掉抓取監控（含失敗樣本抽屜）
  if(typeof _secClear==='function')_secClear();           // 12/26：鎖定時一併清掉資安風控面板
  adGate('login',msg||'已鎖定，請重新輸入密碼。');
}
['mousemove','keydown','touchstart','click','scroll','wheel'].forEach(ev=>addEventListener(ev,()=>{adLast=Date.now();},{passive:true,capture:true}));
setInterval(async()=>{
  if(!adAuthed)return;
  const now=Date.now();
  if(now-adLast>AD_IDLE){adLock('超過 5 分鐘沒有動作，已自動鎖定。');return;}
  if(now-adPing>60000&&now-adLast<60000){
    adPing=now;
    try{const r=await fetch('/api/admin/ping',{method:'POST',cache:'no-store',headers:{'X-TS':'1'}});if(r.status===401)adLock('登入已逾時，請重新登入。');}catch(e){}
  }
},5000);
var adLogoutP=null;
// 12/06 OD-1205-08：登出改成伺服器端撤銷；伺服器回非 2xx（例如資料庫寫不進去）就當作「沒登出」，不假裝成功
async function adDoLogout(keep){try{const r=await fetch('/api/admin/logout',{method:'POST',keepalive:!!keep,cache:'no-store',headers:{'X-TS':'1'}});return r.ok;}catch(e){return false;}}
function adLogoutQuiet(){adAuthed=false;adLogoutP=adDoLogout(true);}
// 登出失敗的狀態保留到「重試成功」或「重新輸入密碼登入」為止；所有 adGuard 共用同一個登出／重試 Promise
var adLogoutBad=false,adRetryP=null;
async function adSettleLogout(){
  if(adLogoutP){const p=adLogoutP,ok=await p;if(adLogoutP===p)adLogoutP=null;if(!ok)adLogoutBad=true;}
  if(!adLogoutBad)return true;
  if(!adRetryP)adRetryP=adDoLogout(false).finally(()=>{adRetryP=null;});
  const ok=await adRetryP;if(ok)adLogoutBad=false;return ok;
}
addEventListener('pagehide',()=>{if(adAuthed){try{fetch('/api/admin/logout',{method:'POST',keepalive:true,cache:'no-store',headers:{'X-TS':'1'}}).catch(()=>{});}catch(e){}}});
async function adLogout(){adAuthed=false;if(!(await adDoLogout(false))){adAuthed=true;alert('鎖定後台未完成（伺服器暫時無法寫入），後台目前仍是登入狀態，請稍後再按一次「鎖定後台」。');return;}fetchLearning();}
