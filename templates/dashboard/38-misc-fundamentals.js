// 帳號選單
function acctToggle(e){
  if(e)e.stopPropagation();
  const m=document.getElementById('acct-menu'),on=!m.classList.contains('on');
  nvMenusOff();if(on)closeSide();   /* 兩個選單不同時開（互動觀察員 #6） */
  m.classList.toggle('on',on);document.getElementById('acct-btn').setAttribute('aria-expanded',on?'true':'false');
}
/* Esc 關閉帳號選單與到價提醒選單，焦點回到開啟它的按鈕（互動觀察員 #6） */
document.addEventListener('keydown',e=>{
  if(e.key!=='Escape')return;
  const a=document.getElementById('acct-menu'),n=document.getElementById('mnotif-menu');
  if(a&&a.classList.contains('on')){a.classList.remove('on');const b=document.getElementById('acct-btn');if(b){b.setAttribute('aria-expanded','false');b.focus();}}
  if(n&&n.classList.contains('on')){n.classList.remove('on');const b=document.getElementById('nv-bell');if(b){b.setAttribute('aria-expanded','false');b.focus();}}
});
function renderAcct(){
  const a=document.getElementById('acct');if(!a)return;
  const u=_me&&_me.user;
  if(!u){a.hidden=true;return;}
  a.hidden=false;
  const nm=String(u.name||u.email||'會員').trim();
  const it=(f,t,c)=>`<button role="menuitem" class="acct-i${c?' '+c:''}" onclick="document.getElementById('acct-menu').classList.remove('on');${f}">${t}</button>`;
  document.getElementById('acct-menu').innerHTML=
    `<div class="acct-h"><b>${esc2(nm)}</b><span>${esc2(u.email||'')}</span>${u.owner?'<em>站主</em>':''}</div>`
    +`<div class="nv-th" role="group" aria-label="外觀">${[['light','淺色'],['dark','深色'],['system','跟隨系統']].map(([k,n])=>`<button type="button" class="${themeMode()===k?'on':''}" aria-pressed="${themeMode()===k}" onclick="event.stopPropagation();applyThemeMode('${k}');try{uiRepaint();}catch(e){}renderAcct()">${n}</button>`).join('')}</div>`
    +it('fetchState()','重新整理資料')+(u.owner?it('forceScan()','立即掃描'):'')
    +it("go('settings')",'個人設定')+it("go('feedback')",'問題回報')+it('nvKeys()','快捷鍵','nv-kb')+it('logoutAll()','登出所有裝置')+it('memberBtn()','登出','danger');
}
/* 2026-10-28 v9：側欄搜尋鈕、收合、使用者列、資料狀態；個股研究最近查詢 */
function sb9Mobile(){return document.documentElement.classList.contains('force-mobile')||(!document.documentElement.classList.contains('force-desktop')&&window.matchMedia('(max-width:640px)').matches);}
function sb9User(){const u=_me&&_me.user;const nm=u?String(u.name||u.email||'會員').trim():'訪客';
  setEl('sb9-name',nm);setEl('sb9-plan',u?(u.owner?'站主':'會員'):(_me&&_me.login_enabled?'未登入':'本機模式'));
  setEl('sb9-me',(nm.charAt(0)||'訪').toUpperCase());}
function sb9Fresh(late,d){const it=(d&&d.items)||[],ok=it.filter(i=>i.status==='ok').length,unk=it.length-ok-late;   /* 12/17 稽核：側欄和總覽用同一個口徑——有「無資料」的項目時不寫「資料正常」 */
  const dt=document.getElementById('sb9-dot');if(dt)dt.classList.toggle('late',late>0||unk>0);setEl('sb9-fresh',late?late+' 項延遲':`資料 ${it.length} 項中 ${ok} 項已更新`);}   /* 12/21 E12：只代表各資料的日期到了，不代表來源連線健康（來源狀態見資料更新狀態頁）；舊寫法容易被讀成來源連線正常 */
function is9Remember(code){if(!code)return;let a=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');}catch(e){}
  a=[code].concat(a.filter(x=>x!==code)).slice(0,6);try{localStorage.setItem('is9-recent',JSON.stringify(a));}catch(e){}is9Hot();}
function is9Forget(code){if(!code)return;let a=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');}catch(e){}
  try{localStorage.setItem('is9-recent',JSON.stringify(a.filter(x=>x!==String(code).toUpperCase())));}catch(e){}is9Hot();}
function is9Hot(){const el=document.getElementById('is9-hot');if(!el)return;let a=[],r=[];try{a=JSON.parse(localStorage.getItem('is9-recent')||'[]');r=JSON.parse(localStorage.getItem('v5-recent')||'[]');}catch(e){}
  const nm=c=>((r.find(x=>x.c===c)||(_wl||[]).find(x=>x.code===c)||(window._signals||[]).find(x=>(x.code||String(x.ticker).split('.')[0])===c)||{}));
  el.classList.toggle('on',a.length>0);
  el.innerHTML='<span>最近查過</span>'+a.map(c=>{const x=nm(c),n=x.n||x.name;return `<button type="button" onclick="goToInstrument('${jsA(esc2(c))}')">${esc2(n||c)}${n?` <small>${esc2(c)}</small>`:''}</button>`;}).join('');}
document.addEventListener('DOMContentLoaded',()=>{try{is9Hot();sb9User();}catch(e){}});
/* ★ 2026-12-02 Codex 實作規劃 U1 [09]：可分享網址（/#頁面）、瀏覽器上一頁／下一頁、
   使用者從選單換頁後焦點移到頁標題、Esc 關閉側欄選單並把焦點還給開關按鈕。 */
const INST_CODE=/^[0-9]{4,6}[A-Za-z]?$/;
const instShown=()=>{const e=document.getElementById('inst-result');return (e&&e.dataset.code)||'';};
const instHashOf=c=>'#instrument'+(c?'/'+c:'');
/* 個股資料畫好後呼叫：剛從「#instrument」進來就取代那一格紀錄，直接在頁內改查別檔才新增一格 */
function instSetHash(code){
  const e=document.getElementById('inst-result');if(e)e.dataset.code=code||'';
  if(window._curPage!=='instrument'||!code)return;
  const h=instHashOf(code)+instTabH();if(location.hash===h)return;
  const c=location.hash.slice(1).split('/')[1];
  try{c&&c.toUpperCase()!==code?hsPush(h,'instrument'):hsRep(h,'instrument');}catch(x){}
}
/* 個股停在哪個分頁也寫進網址（#instrument/2330/chip），重新整理後回到同一頁；分享的連結不帶分頁 */
const INST_TABS=['ov','tech','chip','fin','news','co'];
const instTabH=()=>{const t=typeof _v5==='object'&&_v5.tab;return t&&t!=='ov'&&INST_TABS.includes(t)?'/'+t:'';};
/* 返回時回到離開前的位置（12/31）：每一格瀏覽紀錄有自己的編號，位置只留在這個分頁的記憶體。
   從選單進頁面仍從頂端開始；使用者自己動了就不再調整。 */
let _hsK=(history.state&&history.state.k)||0,_hsN=Date.now();const _hsY={};
try{history.scrollRestoration='manual';}catch(e){}
const hsNow=()=>{const c=document.getElementById('content');return [c?c.scrollTop:0,window.scrollY||0];};
function hsPush(h,p){_hsK=++_hsN;history.pushState({p,k:_hsK},'',h);}
function hsRep(h,p){history.replaceState({p,k:_hsK},'',h);}
function hsBack(y){
  if(!y||!(y[0]>0||y[1]>0))return;const k=_hsK,c=document.getElementById('content'),t0=Date.now();let stop=false,ok=0;
  const ev=['wheel','touchstart','pointerdown','keydown'],off=()=>{stop=true;ev.forEach(n=>removeEventListener(n,off,true));};ev.forEach(n=>addEventListener(n,off,{capture:true,passive:true}));
  (function step(){
    if(stop||k!==_hsK)return off();
    const d=document.scrollingElement||document.documentElement,a=!c||c.scrollHeight-c.clientHeight>=y[0]-2,b=d.scrollHeight-innerHeight>=y[1]-2;
    if(a&&b){if(c&&Math.abs(c.scrollTop-y[0])>2)c.scrollTop=y[0];if(Math.abs(window.scrollY-y[1])>2)window.scrollTo(0,y[1]);ok=ok||Date.now();}
    if((ok&&Date.now()-ok>700)||Date.now()-t0>6000)return off();setTimeout(step,60);
  })();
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
    const a=document.activeElement,byNav=!!(a&&a.closest&&a.closest('#nvt,#side,#tabbar,#nv-sub'));
    if(!fromHist)_hsY[_hsK]=hsNow();      /* 換頁會捲到頂端，先記下離開的位置 */
    const r=_go.apply(this,arguments);
    try{
      if(valid(id)&&window._curPage===id){
        const nx=window._instNext,h=id==='instrument'?instHashOf(INST_CODE.test(nx||'')?nx:instShown())+instTabH():id==='compare'?cpHash():id==='radar'&&typeof f7Hash==='function'?f7Hash():'#'+id;
        if(!fromHist&&location.hash!==h)hsPush(h,id);
        if(byNav){const t=document.getElementById('page-title');if(t){t.setAttribute('tabindex','-1');t.focus({preventScroll:true});}}
      }
    }catch(e){}
    return r;
  };
  /* 12/26 UX-1：個股網址帶代號（#instrument/2330），重新整理、分享、上一頁都回到同一檔；代號格式不對就當成沒有代號 */
  const fromHash=()=>{const [id0,arg,sub]=location.hash.slice(1).split('/'),id=id0||'overview';if(!valid(id))return;
    if(!_meLoaded&&_OWN_PAGES.includes(id)){window._ownWait=()=>{if(location.hash.slice(1)===id0){fromHash();if(window._curPage!==id)hsRep('#overview','overview');}};return;}   /* 身分還沒查到：先不判斷，applyRoleUI 確認後再開 */
    fromHist=true;try{
      if(id==='instrument'&&INST_CODE.test(arg||'')){if(arg.toUpperCase()!==instShown()||window._curPage!==id){window._instTab=INST_TABS.includes(sub)?sub:'ov';goToInstrument(arg.toUpperCase());}}
      else if(id==='radar'){window._f7Hash=arg||'';if(window._curPage!==id)window.go(id);else f7Load();}
      else if(id==='compare'&&arg){cpSet(arg.split(','));if(window._curPage!==id)window.go(id);}
      else if(id!==window._curPage)window.go(id);
    }finally{fromHist=false;}};
  /* 有視窗開著時按上一頁：只關視窗，留在原頁（再回到剛才那一格紀錄） */
  let skip=false;if(!history.state)hsRep(location.href,'');
  const dlgShut=()=>{const m=document.querySelector('.amodal:not([hidden])'),k=document.getElementById('kli-dlg'),d=[...document.querySelectorAll('dialog[open]')].filter(x=>x.close);
    if(m)m.id==='rec-modal'?recClose():mwAlertClose();if(k){const b=document.getElementById('kli-back');if(b)b.click();}d.forEach(x=>x.close());
    const sd=document.getElementById('side'),mo=!!(sd&&sd.classList.contains('open')),mu=!!document.querySelector('.acct-menu.on');   /* 「更多」面板、通知與帳號選單也一樣 */
    if(mo)closeSide(true);if(mu)nvMenusOff();return !!(m||k||d.length||mo||mu);};
  window.addEventListener('popstate',e=>{
    if(skip){skip=false;return;}
    if(dlgShut()&&e.state&&(e.state.k||0)<_hsK){skip=true;history.forward();return;}
    _hsY[_hsK]=hsNow();_hsK=(e.state&&e.state.k)||0;const y=_hsY[_hsK];fromHash();hsBack(y);});
  /* 按重新整理後停在原本的分頁（公告、市場環境、每日報告、排行、類股）；只在同一個分頁的重新整理時還原，重新登入或另開都從預設開始 */
  const TBS={mk:0,etab:0,k:0,kmk:0,kper:1,sect:0},okT=v=>typeof v==='number'||/^[a-zA-Z0-9_]{1,14}$/.test(v||'');
  window.addEventListener('pagehide',()=>{try{const t={rk:_x7.rk,nf:window._newsF};Object.keys(TBS).forEach(k=>t[k]=_x6[k]);sessionStorage.setItem('tsTabs',JSON.stringify(t));}catch(e){}});
  try{const nv=performance.getEntriesByType('navigation')[0],t=nv&&nv.type==='reload'&&JSON.parse(sessionStorage.getItem('tsTabs')||'null');
    if(t){Object.keys(TBS).forEach(k=>{if(okT(t[k]))_x6[k]=TBS[k]?+t[k]||1:t[k];});if(okT(t.rk))_x7.rk=t.rk;if(okT(t.nf))window._newsF=t.nf;document.querySelectorAll('#e6-tabs .tab').forEach(b=>b.classList.toggle('on',b.dataset.t===_x6.etab));}}catch(e){}
  document.addEventListener('DOMContentLoaded',()=>{if(location.hash.length>1){fromHash();return;}
    const h=homeGet();if(h!=='overview'&&valid(h)){hsRep('#'+h,h);fromHash();}});      /* 沒有指定頁面時才照設定；取代目前這一格紀錄，按上一頁不會卡住 */
  document.addEventListener('keydown',e=>{
    if(e.key!=='Escape')return;
    const sd=document.getElementById('side');
    if(sd&&sd.classList.contains('open'))closeSide(true);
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
/* 2026-12-02（使用者：可調整的東西集中到設定頁）：主題三選一——淺色／深色／跟隨系統（裝置切換深淺色時自動跟著換） */
function themeMode(){try{const t=localStorage.getItem('dashTheme');if(t==='system'||t==='dark'||t==='light')return t;}catch(e){}return document.documentElement.getAttribute('data-theme')==='dark'?'dark':'light';}
function applyThemeMode(mode,fromServer){
  if(!['light','dark','system'].includes(mode))return;
  try{localStorage.setItem('dashTheme',mode);}catch(e){}
  const dark=mode==='system'?!!(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches):mode==='dark';
  if((document.documentElement.getAttribute('data-theme')==='dark')!==dark){_themeApply(dark?'dark':'light');setTimeout(uiRepaint,0);}   /* 2027-01-01 換主題一定重畫：帳號設定晚到時，圖上的字會留著舊顏色（黑底黑字） */
  if(!fromServer){try{MyPrefs.set({theme:mode});}catch(e){}}
}
try{matchMedia('(prefers-color-scheme: dark)').addEventListener('change',()=>{if(themeMode()==='system'){applyThemeMode('system',true);try{uiRepaint();}catch(e){}}});}catch(e){}
function _themeApply(next){
  const html=document.documentElement;
  html.setAttribute('data-theme',next);
  const m=document.querySelector('meta[name=theme-color]');if(m)m.content=next==='dark'?'#15181c':'#ffffff';
}
/* ★ 2026-12-02 個人設定（使用者：「參考大型金融網站，讓大家自行調整，先從簡單的做」；Codex 建議第一批 8 項，
   docs/research/codex/codex_20261202_personalization_answer.md）。全部只改「畫面怎麼顯示」，
   不會影響任何訊號、評分、風控、推播或掃描結果。未登入存在這台瀏覽器；登入後主題、漲跌配色、自選股樣式／排序同步到帳號。 */
/* 12/31 打開網站先看哪一頁：只收會員看得到的頁；存在這台瀏覽器，登入後同步到帳號 */
const HOME_PG=[['overview','總覽'],['watchlist','自選股'],['marketoverview','市場總覽'],['rank','排行榜'],['etf','ETF'],['radar','基本面雷達'],['calendar','財經日曆'],['news','公告與交易限制'],['market','市場環境']];
/* 12/31 總覽可以收起來的區塊；樣式在 15r，用 html[data-ovh] 控制 */
const OV_PARTS=[['sec','類股'],['inst','三大法人'],['mac','利率、物價與景氣'],['wl','自選股'],['ic','指數貢獻'],['cal','本週財經日曆']];
function homeGet(){let v='';try{v=localStorage.getItem('dashHome')||'';}catch(e){}return HOME_PG.some(x=>x[0]===v)?v:'overview';}
function homePut(v){try{HOME_PG.some(x=>x[0]===v)&&v!=='overview'?localStorage.setItem('dashHome',v):localStorage.removeItem('dashHome');}catch(e){}}
const UiPrefs={
  DEF:{theme:'light',view:'auto',density:'comfort',mp:'tw',qflash:'on',wlView:'quote',wlSort:'change_pct',wlDir:-1,home:'overview',ovh:[],amt:'show',fs:'m',idle:0},
  get(){const h=document.documentElement;let qf='on';try{qf=localStorage.getItem('dashQuoteFlash')==='off'?'off':'on';}catch(e){}
    let vm='auto';try{const v=localStorage.getItem('dashViewMode');if(v==='mobile'||v==='desktop')vm=v;}catch(e){}
    let fs='m',idle=0;try{const f=localStorage.getItem('tsFs');if(f==='l'||f==='xl')fs=f;idle=idleMin();}catch(e){}
    return {ovh:(h.getAttribute('data-ovh')||'').split(' ').filter(Boolean),amt:h.getAttribute('data-amt')==='hide'?'hide':'show',fs,idle,home:homeGet(),theme:themeMode(),view:vm,density:h.classList.contains('density-compact')?'compact':'comfort',
      mp:['tw','intl','acc'].includes(h.getAttribute('data-mp'))?h.getAttribute('data-mp'):'tw',qflash:qf,
      wlView:(typeof _mw!=='undefined'&&_mw.view)||'quote',wlSort:(typeof _mw!=='undefined'&&_mw.sort&&_mw.sort.k)||'code',wlDir:(typeof _mw!=='undefined'&&_mw.sort&&_mw.sort.d)||1};},
  setHome(v){homePut(v);try{MyPrefs.set({home:homeGet()});}catch(e){}},
  /* 12/31：總覽區塊、金額遮住跟著帳號；字的大小、閒置登出只存在這台裝置 */
  setOvh(a,fromServer){const s=OV_PARTS.map(x=>x[0]).filter(k=>a.includes(k)),h=document.documentElement;s.length?h.setAttribute('data-ovh',s.join(' ')):h.removeAttribute('data-ovh');
    try{s.length?localStorage.setItem('tsOvh',s.join(' ')):localStorage.removeItem('tsOvh');}catch(e){}if(!fromServer)try{MyPrefs.set({ovh:s});}catch(e){}},
  setAmt(v,fromServer){const on=v==='hide',h=document.documentElement;on?h.setAttribute('data-amt','hide'):h.removeAttribute('data-amt');
    try{on?localStorage.setItem('tsAmt','hide'):localStorage.removeItem('tsAmt');}catch(e){}if(!fromServer)try{MyPrefs.set({amt:on?'hide':'show'});}catch(e){}try{recBox();recList();}catch(e){}},
  setFs(v){const h=document.documentElement;v==='l'||v==='xl'?h.setAttribute('data-fs',v):h.removeAttribute('data-fs');try{v==='l'||v==='xl'?localStorage.setItem('tsFs',v):localStorage.removeItem('tsFs');}catch(e){}window.dispatchEvent(new Event('resize'));},
  setIdle(v){try{+v?localStorage.setItem('tsIdle',String(+v)):localStorage.removeItem('tsIdle');}catch(e){}idleHit(true);},
  setTheme(v){applyThemeMode(v);uiRepaint();},
  setView(v){applyForcedMode(v==='mobile'||v==='desktop'?v:null);},
  setDensity(v){const on=v==='compact';document.documentElement.classList.toggle('density-compact',on);
    try{localStorage.setItem('dashDensity',on?'compact':'comfort');}catch(e){}
  },   /* 只縮表格與列間距，字級不變；存在這台裝置 */
  setMp(v,fromServer){v=['tw','intl','acc'].includes(v)?v:'tw';document.documentElement.setAttribute('data-mp',v);
    try{localStorage.setItem('dashMarketPalette',v);}catch(e){}
    if(!fromServer){try{MyPrefs.set({marketPalette:v});}catch(e){}}
    uiRepaint();},
  setQflash(v){const off=v==='off';if(off)document.documentElement.setAttribute('data-qflash','off');else document.documentElement.removeAttribute('data-qflash');
    try{localStorage.setItem('dashQuoteFlash',off?'off':'on');}catch(e){}},
  setWlView(v){if(!['quote','trend','basic','chips'].includes(v)||typeof _mw==='undefined')return;_mw.view=v;_mw.data=null;mwSavePref();},
  setWlSort(k,d){if(typeof _mw==='undefined'||!['code','name','price','change_pct','volume_lots'].includes(k))return;_mw.sort={k:k,d:d===-1?-1:1};mwSavePref();},
  reset(){const D=UiPrefs.DEF;UiPrefs.setHome(D.home);UiPrefs.setTheme(D.theme);UiPrefs.setView(D.view);UiPrefs.setDensity(D.density);UiPrefs.setMp(D.mp);
    UiPrefs.setQflash(D.qflash);UiPrefs.setWlView(D.wlView);UiPrefs.setWlSort(D.wlSort,D.wlDir);UiPrefs.setOvh([]);UiPrefs.setAmt(D.amt);UiPrefs.setFs(D.fs);UiPrefs.setIdle(D.idle);}
};
/* 換配色／主題後重畫：SVG 與 CSS 會自動跟色；用 JS 算好顏色的區塊（市場結構儀表等）重畫一次 */
function uiRepaint(){
  try{if(_state&&window._curPage&&window._curPage!=='settings')renderAll(_state);}catch(e){}
  try{if(window._curPage==='instrument'&&typeof v5Draw==='function')v5Draw();}catch(e){}
  try{if(window._curPage==='settings')stRender();}catch(e){}
  try{if(window._curPage==='radar'&&typeof f7MapDraw==='function')f7MapDraw();}catch(e){}                       /* 畫布的顏色是畫下去就固定的，不會跟著樣式換 */
/*owner-only:start*/
  try{if(window._curPage==='learning'&&typeof lrnRepaint==='function')lrnRepaint();}catch(e){}
/*owner-only:end*/
}
var _stOpen={};
function stRender(){
  const el=document.getElementById('st-root');if(!el)return;const B=()=>[...el.querySelectorAll('.st-opt')],fi=B().indexOf(document.activeElement);
  if(!_meLoaded)loadMe().then(()=>{if(window._curPage==='settings')stRender();});      /* 身分晚到：登入後才有的區塊要補上 */
  setPgDraw(el);if(fi>=0&&B()[fi])B()[fi].focus({preventScroll:true});   /* 重畫後焦點留在原來的選項，鍵盤可以接著按 */
}
function setPgDraw(el){
  const P=UiPrefs.get(),login=!!(typeof _me!=='undefined'&&_me&&_me.user);
  const local={};
  /* 選項是一排文字，選到的用角框；可複選的長清單收在「選擇」裡，外面只寫目前選了什麼 */
  const btn=(on,v,l,sub,act,role)=>`<button type="button" class="st-opt${on?' on':''}" ${role?`role="radio" aria-checked="${on}"`:`aria-pressed="${on}"`} onclick="${act}">${escH(l)}${sub?`<small>${escH(sub)}</small>`:''}</button>`;
  const opt=(name,cur,items,fn)=>`<div class="st-opts" role="radiogroup" aria-label="${escA(name)}">${items.map(([v,l,sub])=>btn(cur===v,v,l,sub,`${fn}('${v}');stRender()`,1)).join('')}</div>`;
  const multi=(name,has,items,fn)=>{const o=_stOpen[name];return `<details class="st-mu"${o?' open':''} ontoggle="_stOpen['${name}']=this.open"><summary><b>${items.filter(x=>has.includes(x[0])).map(x=>escH(x[1])).join('、')||'都不選'}</b><span>選擇</span></summary><div class="st-opts" role="group" aria-label="${escA(name)}">${items.map(([v,l])=>btn(has.includes(v),v,l,'',`${fn}('${v}')`)).join('')}</div></details>`;};
  const row=(t,d,ctl,scope)=>`<div class="st-row"><div class="st-l"><h3 class="st-t">${escH(t)}</h3><p class="st-d">${escH(d)}${scope===local?'只存在這台裝置。':''}</p></div><div class="st-c">${ctl}</div></div>`;
  const sec=(t,h)=>`<section class="st-sec"><h2>${t}</h2><div>${h}</div></section>`;
  const sync=login?(MyPrefs.syncErr?'上次同步到帳號失敗，目前只存在這台瀏覽器':MyPrefs.loadErr?'帳號設定暫時無法讀取，目前使用這台瀏覽器的設定':'已同步到你的帳號'):'存在這台瀏覽器（登入後可同步到帳號）';
  /* 預覽圖：固定的示意形狀（收盤相對位置），不是行情；漲跌色跟著設定走 */
  const pvC=[62,70,66,78,90,84,98,110,102,94,104,118,112,126,138,130,144,156],pvK=pvC.map((c,i)=>{const o=i?pvC[i-1]:54,up=c>=o,k=`var(--chart-${up?'up':'down'})`,x=16+i*26,y=v=>172-v,t=Math.max(o,c),b=Math.min(o,c),v=12+(i*7)%5*5+(up?4:0);return `<path d="M${x} ${y(t+7)}V${y(b-7)}" stroke="${k}" stroke-width="1.5"/><rect x="${x-8}" y="${y(t)}" width="16" height="${t-b}" fill="${k}"/><rect x="${x-8}" y="${216-v}" width="16" height="${v}" fill="${k}" opacity=".4"/>`;}).join('');
  const prev=`<figure class="st-prev" aria-label="配色預覽，不是真實行情"><svg viewBox="0 0 474 218" aria-hidden="true"><path d="M0 217.5H474" stroke="var(--line)"/>${pvK}</svg><figcaption><b class="up">+12.50（+1.15%）</b><b class="down">−2.00（−0.95%）</b><span>配色預覽，不是真實行情</span></figcaption></figure>`;
  const K=KlPrefs.get(),mas=[...new Set([...KL_MA_ALL,...K.mas])].sort((a,b)=>a-b);
  pgSay('settings',`${escH(sync)}。只改變你自己的畫面與通知，不影響任何訊號、評分、風控或掃描結果。`);
  el.innerHTML=sec('一般',row('打開網站先看哪一頁','直接打開網址時先顯示的頁面。從連結或書籤進來，照連結指定的頁面。',opt('打開網站先看哪一頁',P.home,HOME_PG,'UiPrefs.setHome'),sync)
    +row('總覽要顯示哪些區塊','關掉的區塊不會出現在總覽，其他頁面照樣看得到。',`<div class="st-opts" role="group" aria-label="總覽要顯示哪些區塊">${OV_PARTS.map(([k,l])=>btn(!P.ovh.includes(k),k,l,'',`stOvh('${k}')`)).join('')}</div>`,sync))
  +sec('外觀',row('主題','淺色、深色，或跟著這台裝置的系統設定自動切換。',opt('主題',P.theme,[['light','淺色'],['dark','深色'],['system','跟隨系統']],'UiPrefs.setTheme'),sync)
    +row('漲跌配色','K 線、報價、漲跌家數、熱力圖、成交量一起換色。',opt('漲跌配色',P.mp,[['tw','紅漲綠跌','台股慣例'],['intl','綠漲紅跌','海外慣例'],['acc','橘漲藍跌','色弱友善']],'UiPrefs.setMp')+prev,sync)
    +row('資訊密度','緊湊會縮小表格列距，一個畫面看到更多股票；字級不變。',opt('資訊密度',P.density,[['comfort','舒適'],['compact','緊湊']],'UiPrefs.setDensity'),local)
    +row('文字大小','放大內容區的文字與圖表。選單和上方行情列不變。',opt('文字大小',P.fs,[['m','標準'],['l','大'],['xl','特大']],'UiPrefs.setFs'),local)
    +row('版型','自動會依螢幕大小、直放或橫放判斷；也可以固定成一種。',opt('版型',P.view,[['auto','自動'],['mobile','手機版'],['desktop','電腦版']],'UiPrefs.setView'),local)
    +row('行情更新閃動','報價更新時，那一格的底色短暫閃一下。系統開了「減少動態效果」時本來就不會閃。',opt('行情更新閃動',P.qflash,[['on','開啟'],['off','關閉']],'UiPrefs.setQflash'),local))
  +sec('K 線',row('均線',`可複選，至少一條、最多 ${KL_MA_MAX} 條。120、240 日約等於半年線、年線；其他週期（2～400）在 K 線的「指標」選單裡設定。`,`<div class="st-opts" role="group" aria-label="K 線均線">${mas.map(n=>btn(K.mas.includes(n),n,n+' 日','',`stKlMa(${n})`)).join('')}</div>`,sync)
    +row('預設副圖',`打開個股時，K 線下方要顯示哪些指標。最多 ${KL_SUB_MAX_D} 個、手機只顯示前 ${KL_SUB_MAX} 個，依點選順序由上往下排。`,multi('K 線預設副圖',K.subs,KL_SUBS,'stKlSub'),sync)
    +row('預設疊圖','主圖上預設疊加哪些指標，也可以都不選。參數在 K 線的「指標」選單裡調整。',multi('K 線預設疊圖',K.ovs,KL_OVS,'stKlOv'),sync)
    +row('價格座標','一般座標看價差；對數座標看漲跌比例，拉長到 3 年、5 年時比較不失真。',opt('K 線價格座標',K.log?'log':'lin',[['lin','一般'],['log','對數']],'stKlLog'),sync))
  +sec('自選股',row('預設樣式','打開自選股時先顯示哪一種欄位。',opt('自選股預設樣式',P.wlView,[['quote','報價'],['basic','基本面'],['chips','籌碼']],'UiPrefs.setWlView'),sync)
    +row('預設排序','自選清單預設的排列方式。',`<div class="st-sort"><select aria-label="自選股排序欄位" onchange="UiPrefs.setWlSort(this.value,UiPrefs.get().wlDir);stRender()">${[['code','代號'],['name','名稱'],['price','成交價'],['change_pct','漲跌幅'],['volume_lots','成交量']].map(([v,l])=>`<option value="${v}"${P.wlSort===v?' selected':''}>${l}</option>`).join('')}</select>${opt('排序方向',String(P.wlDir),[['1','由小到大'],['-1','由大到小']],'stDir')}</div>`,sync))
  +(login?sec('隱私與登入',row('持股金額','遮住後，股數、成本、市值和損益金額顯示成 ＊＊＊，漲跌百分比照常。在外面看盤時用。',opt('持股金額',P.amt,[['show','顯示'],['hide','遮住']],'UiPrefs.setAmt'),sync)
    +row('閒置自動登出','這台裝置超過這段時間沒有操作，就自動登出。共用的電腦建議開啟。',opt('閒置自動登出',String(P.idle),[['0','不自動登出'],['15','15 分鐘'],['60','1 小時'],['480','8 小時']],'UiPrefs.setIdle'),local)):'')
  +(_me.live?sec('盤中即時報價',row('富果行情帳戶','用你自己的帳戶看盤中報價，金鑰只存在這台裝置。','<button type="button" class="btn" onclick="lvSetup()">設定</button>')):'')
  +(login?`<section class="st-sec" aria-label="通知"><h2>通知</h2><div class="mf" id="mf-set"></div></section>`:'')
  +(login?sec('登入中的裝置','<div id="st-dev"><p class="st-d">讀取中</p></div>'):'')
  +sec('重設與帳號',`<div class="st-row"><div class="st-l"><h3 class="st-t">恢復全部預設</h3><p class="st-d">先看總覽、紅漲綠跌、淺色、自動版型、舒適密度、報價樣式、漲跌幅由大到小、均線 5／20／60 日加成交量、總覽全部顯示、文字標準、金額顯示、不自動登出。</p></div><div class="st-c"><button type="button" class="btn" onclick="UiPrefs.reset();KlPrefs.set(Object.assign({},KlPrefs.DEF,{mas:KlPrefs.DEF.mas.slice(),vo:Object.assign({},KlPrefs.DEF.vo)}));stRender();try{toast('已恢復預設')}catch(e){}">恢復預設</button></div></div>`
    +(login?`<div class="st-row"><div class="st-l"><h3 class="st-t">下載我的資料</h3><p class="st-d">自選股、持股與成本、個股筆記、到價提醒，一份 CSV，Excel 或手機試算表都能開。只有你自己填的內容，不含行情。</p></div><div class="st-c"><button type="button" class="btn" onclick="stExport()">下載 CSV</button><p id="st-ex-msg" class="rs-no" role="status" aria-live="polite"></p></div></div>`:'')
    +((typeof _me!=='undefined'&&_me&&_me.login_enabled&&_me.user&&!_me.user.owner)?`<div class="st-row"><div class="st-l"><h3 class="st-t">刪除我的帳號</h3><p class="st-d">永久刪除帳號，以及自選股、分組、到價提醒、個人設定、K 線畫線、圖表範本、個股筆記與持股成本、站內通知、通知設定與已讀紀錄、問題回報、登入與同意紀錄，刪除後無法復原。詳見<a href="/privacy" target="_blank" rel="noopener">隱私說明</a>。</p></div>
      <div class="st-c"><div class="st-del"><input id="st-del-in" aria-label="輸入「刪除」兩個字確認" placeholder="輸入「刪除」兩個字確認" autocomplete="off"><button type="button" class="btn" onclick="stDelAcct()">永久刪除帳號</button></div><p id="st-del-msg" class="rs-no" role="status" aria-live="polite"></p></div></div>`:''));
  if(login)try{mfSetDraw();}catch(e){}
  if(login)stDevs();
}
/* 2026-12-31：登入中的裝置，只有本人看得到；不認得的那台可以直接登出 */
var _stDev=null;
async function stDevs(force){
  const g=_sessGen;
  if(force||!_stDev||_stDev.g!==g||Date.now()-_stDev.t>30000){
    let d=null,e='';
    try{const r=await fetch('/api/my/devices',{cache:'no-store'});const j=await r.json().catch(()=>({}));if(r.ok)d=j.items||[];else e=j.error||'裝置清單暫時無法讀取';}catch(x){e='連線失敗，裝置清單暫時無法讀取';}
    if(g!==_sessGen)return;
    _stDev={g,t:d?Date.now():0,d,e};
  }
  const el=document.getElementById('st-dev');if(!el)return;
  const w=s=>new Date(s*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  el.innerHTML=(_stDev.d?_stDev.d.map(x=>`<div class="st-row"><div class="st-l"><h3 class="st-t">${escH(x.kind)}${x.me?'（你現在用的）':''}</h3><p class="st-d">${w(x.made)} 登入，最近一次打開 ${w(x.seen)}</p></div><div class="st-c">${x.me?'':`<button type="button" class="btn" onclick="stDevOut('${jsA(x.id)}',this)">登出</button>`}</div></div>`).join(''):`<p class="st-d">${escH(_stDev.e)}</p>`)
    +'<p class="st-d" id="st-dev-msg" role="status" aria-live="polite">'+(_stDev.d&&_stDev.d.length>1?'有不認得的裝置，按「登出」；全部都不放心，用帳號選單的「登出所有裝置」。':'')+'</p>';
}
async function stDevOut(id,b){
  const g=_sessGen;b.disabled=true;let t='已登出那台裝置。';
  try{const r=await fetch('/api/my/devices/logout',{method:'POST',headers:TS_H,body:JSON.stringify({id})});if(!r.ok)t=((await r.json().catch(()=>({}))).error)||'登出沒有完成，請稍後再按一次。';}catch(e){t='連線失敗，沒有登出，請稍後再按一次。';}
  if(g!==_sessGen)return;await stDevs(true);const m=document.getElementById('st-dev-msg');if(m)m.textContent=t;
}
/* 2026-12-28：下載自己輸入的資料（伺服器只回這個帳號的） */
async function stExport(){const m=document.getElementById('st-ex-msg');if(!m)return;m.textContent='整理中…';
  try{const g=_sessGen,r=await fetch('/api/my/export',{cache:'no-store'});if(!r.ok){m.textContent=((await r.json().catch(()=>({}))).error)||'下載失敗，請稍後再試。';return;}
    const b=await r.blob();if(g!==_sessGen)return;
    const a=document.createElement('a'),u=URL.createObjectURL(b);a.href=u;a.download=(/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition')||'')||[])[1]||'taiwan-signal-my-data.csv';
    document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),60000);m.textContent='已下載。';}catch(e){m.textContent='下載失敗，請檢查網路後再試。';}}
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
function stOvh(k){const a=UiPrefs.get().ovh,i=a.indexOf(k);i>=0?a.splice(i,1):a.push(k);UiPrefs.setOvh(a);stRender();}
function stDir(v){UiPrefs.setWlSort(UiPrefs.get().wlSort,+v===-1?-1:1);}
// ── 無障礙：所有只有 onclick 的 div／span 補上按鈕角色與鍵盤操作（Enter／空白鍵）──
function rowKey(e){if(e.target===e.currentTarget&&(e.key==='Enter'||e.key===' ')){e.preventDefault();e.currentTarget.click();}}   /* 可點的表格列：Enter／空白鍵等同點擊 */
(function a11yClickables(){
  const SEL='[onclick]:not(button):not(a):not(input):not(select):not(textarea):not(summary):not(tr):not(td):not([role])';
  function fix(root){
    try{root.querySelectorAll(SEL).forEach(e=>{if(e.tagName==='ARTICLE'&&e.querySelector('button'))return;   /* 卡片裡已有同樣作用的按鈕，不再包一層 */
      e.setAttribute('role','button');if(!e.hasAttribute('tabindex'))e.tabIndex=0;});}catch(x){}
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
// 「回到自動版型」浮動鈕：只在強制套用版型時出現（CSS 控制），一鍵清除強制、恢復照螢幕自動判斷。
function resetViewMode(){applyForcedMode(null);}
(function mountAutoBtn(){
  try{
    if(document.getElementById('view-auto-btn'))return;
    const b=document.createElement('button');
    b.id='view-auto-btn';b.type='button';b.textContent='回到自動版型';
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


/*owner-only:start*/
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
    const nN=(d.items||[]).length,nB=(sm.nodata||0)+(sm.error||0);
    pgSay('audit',nN?nB===nN?`本次 ${nN} 檔皆無可比對資料，無法判斷。`:hdK('',[['已與官方價格比對',nN-nB,'','檔'],['不符',`<span${sm.mismatch?' style="color:var(--alert)"':''}>${sm.mismatch||0}</span>`,'','檔'],nB&&['無可比對資料',nB,'','檔']]):'');
    setHtml('audit-sum',nN?`<p class="rs-no">吻合 ${sm.match||0} 檔、還原價 ${sm.adjusted||0} 檔、不符 ${sm.mismatch||0} 檔、無資料或取得失敗 ${nB} 檔。稽核時間 ${escH(d.generated_at||'—')}</p>`:'');
    const aO={mismatch:0,error:1,nodata:2,adjusted:3,match:4};(d.items||[]).sort((a,b)=>(aO[a.status]??9)-(aO[b.status]??9));
    if(d.running&&!d.items.length)tb.innerHTML='<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--t3)">正在向證交所／櫃買逐檔取得官方資料（約 30 秒）…</td></tr>';
    else tb.innerHTML=d.items.map(i=>{const l=L[i.status]||[i.status,''];
      return `<tr style="cursor:pointer" onclick="goToInstrument('${jsA(i.code||'')}')" tabindex="0" onkeydown="rowKey(event)"><td><b style="color:var(--t1)">${safe(i.ticker)}</b></td><td>${safe(i.market||'')}</td><td>${i.compared??'—'}</td><td>${i.exact??'—'}</td><td style="color:${l[1]}"><b>${l[0]}</b></td><td>${i.vol_ratio_avg??'—'}</td><td style="white-space:normal;min-width:180px">${safe(i.note||'逐日開高低收皆與官方一致')}</td></tr>`}).join('');
    setHtml('audit-src',(d.sources||[]).map(x=>`<tr><td><b style="color:var(--t1)">${safe(x.name)}</b></td><td style="white-space:normal;min-width:120px">${safe(x.source)}</td><td style="white-space:normal;min-width:100px">${safe(x.update)}</td><td>${safe(x.coverage)}</td><td style="white-space:normal;min-width:160px">${safe(x.limits)}</td></tr>`).join(''));
    owT('audit-t','audit-st');
    if(d.running)_auditTimer=setTimeout(()=>{if(document.getElementById('page-audit').classList.contains('on'))fetchAudit();},6000);
  }catch(e){tb.innerHTML='<tr><td colspan="7" style="text-align:center;padding:30px;color:var(--t3)">稽核資料無法讀取：'+esc2(e.message)+' '+reBtn+'</td></tr>';setHtml('audit-scan','<div class="empty">這次沒有讀到。</div>');}
}

/* 站主頁的表格：手機上每一列改成一塊，欄名寫在值旁邊（欄名取自表頭） */
function owT(...ids){ids.forEach(id=>{const e=document.getElementById(id);if(!e)return;(e.tagName==='TABLE'?[e]:[...e.querySelectorAll('table')]).forEach(t=>{const H=[...t.querySelectorAll('thead th')].map(x=>x.textContent.trim());t.classList.add('ow-t');
  t.querySelectorAll('tbody tr').forEach(r=>[...r.children].forEach((c,i)=>{if(!c.hasAttribute('colspan'))c.dataset.l=H[i]||'';}));});});}
/* ★ LIVE14：unknown＝檢查無法完成（灰「?」，非綠勾、非異常）；na＝不適用（灰「—」）。 */
const STI={ok:[TS_IC.ck,'var(--t1)'],warn:['!','var(--warn)'],fail:[TS_IC.xs,'var(--alert)'],info:['i','var(--t3)'],unknown:['?','var(--t3)'],na:['—','var(--t3)']};
function chkRow(i){const m=STI[i.status]||STI.info;return `<div class="chk"><span class="chk-i" style="color:${m[1]};border-color:${m[1]}">${m[0]}</span><div class="chk-b"><b>${escH(i.name||'')}</b><span>${escH(i.detail||'')}</span></div></div>`;}
/* ★ 2026-12-02 Codex 實作規劃 D2：推播投遞紀錄。「結果不確定」不會自動重送，站主確認後才補發。 */
const DL_ZH={accepted:'已送達 Telegram',rejected:'被拒收',retryable:'待重試',unknown:'結果不確定',sending:'傳送中',pending:'待送'};
const JOB_ZH={done:'已完成',zero:'已完成（零筆）',running:'執行中',pending:'尚未到時間',late:'逾時未完成',missing:'沒有開始',not_applicable:'休市不適用',failed:'失敗',blocked:'被擋下'};
async function loadJobs(){
  const el=document.getElementById('jobs-panel');if(!el)return;
  let d;try{const r=await fetch('/api/admin/jobs',{cache:'no-store'});if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){el.innerHTML='<div class="empty">'+(r.status===403?'僅站主可查看':'暫時無法讀取排程紀錄')+'</div>';return;}d=await r.json();}catch(e){el.innerHTML='<div class="empty">暫時無法讀取排程紀錄</div>';return;}
  const tk=d.scheduler_tick_min_ago;
  const jb=(d.jobs||[]).filter(j=>/^(late|missing|failed|blocked)$/.test(j.state));
  const head=(jb.length?'<p class="ow-hot">'+jb.length+' 個排程沒有照時間完成：'+jb.map(j=>escH(j.label)).join('、')+'</p>':'')+'<p class="rs-no">'+escH(d.date||'')+(d.trading_day===false?'（休市）':'')+'，排程器心跳：'+(tk==null?'尚無紀錄':(tk>5?''+'<b>'+escH(tk)+' 分鐘前（排程器可能停了）</b>':escH(tk)+' 分鐘前'))+'</p>';
  const tr=(d.jobs||[]).map(j=>'<tr'+(jb.includes(j)?' class="hot"':'')+'><td>'+escH(j.label)+'</td><td>'+escH(j.start)+'～'+escH(j.due)+'</td><td>'+escH(JOB_ZH[j.state]||j.state)+(j.reason?'<br><span style="color:var(--t3);font-size:11px">'+escH(j.reason)+'</span>':'')+'</td><td>'+escH(j.attempts==null?'—':j.attempts)+'</td></tr>').join('');
  el.innerHTML=head+'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">排程</th><th scope="col">應完成時段</th><th scope="col">狀態</th><th scope="col">嘗試次數</th></tr></thead><tbody>'+tr+'</tbody></table></div>';
  owT('jobs-panel');
}
async function loadDeliveries(){
  const el=document.getElementById('dl-panel');if(!el)return;
  let d;try{const r=await fetch('/api/admin/deliveries?limit=60',{cache:'no-store'});if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}if(!r.ok){el.innerHTML='<div class="empty">'+(r.status===403?'僅站主可查看':'暫時無法讀取投遞紀錄')+'</div>';return;}d=await r.json();}catch(e){el.innerHTML='<div class="empty">暫時無法讀取投遞紀錄</div>';return;}
  const c=d.counts||{},rows=d.rows||[];
  const sum=Object.keys(DL_ZH).filter(k=>c[k]).map(k=>escH(DL_ZH[k])+' '+c[k]).join('，')||'尚無紀錄';
  const warn=(c.unknown||0)+(c.rejected||0);
  const head=(warn?'<p class="ow-hot">有 '+warn+' 筆需要你確認（結果不確定或被拒收）。確定對方沒收到再按「補發」；系統不會自動重送，避免重複推播。</p>':'')+'<p class="rs-no">統計：'+sum+'</p>';
  const tr=rows.map(r=>{const bad=r.status==='unknown'||r.status==='rejected'||r.status==='retryable';
    return '<tr><td>'+escH(r.occurrence_key||'')+'</td><td>'+escH(r.subject_key||'')+'</td><td>'+escH(r.recipient_key||'')+'<br><span style="color:var(--t3);font-size:11px">'+escH(r.roles||'')+'</span></td><td>'+escH(DL_ZH[r.status]||r.status)+(r.error?'<br><span style="color:var(--t3);font-size:11px">'+escH(r.error)+'</span>':'')+'</td><td>'+escH(toTaipeiStr(r.updated_at)||'—')+'</td><td>'+(bad?'<button type="button" class="btn" onclick="resendDelivery('+Number(r.id)+',this)">補發</button>':'')+'</td></tr>';}).join('');
  el.innerHTML=head+(rows.length?'<div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">場次</th><th scope="col">訊號</th><th scope="col">收件人</th><th scope="col">結果</th><th scope="col">時間</th><th scope="col">操作</th></tr></thead><tbody>'+tr+'</tbody></table></div>':'')+dlReportIncomplete(d.report_incomplete||[],(d.reports||{}).counts||{},d);
  owT('dl-panel');
}
function dlReportIncomplete(inc,rc,d){
  // W10b：盤前／盤後報告尚未送達的段落。確定沒收到再按「補送」；補送與自動重試共用同一段的發送權，不會重複送出
  // 12/06 三審 #4：後端報告區塊降級時（reports.error／report_incomplete_unavailable）明確顯示讀取失敗，不顯示成空白
  const dd=d||{},er=[];
  if((dd.reports||{}).error)er.push('報告投遞紀錄讀取失敗：'+escH(dd.reports.error));
  if(dd.report_incomplete_unavailable)er.push('報告未完成段落讀取失敗：'+escH(dd.report_incomplete_unavailable));
  const eb=er.length?'<div class="note-box" role="alert" style="margin:12px 0 8px;color:var(--alert)">'+er.join('<br>')+'（這不代表沒有未完成的段落）'+reBtn+'</div>':'';
  const rs=Object.keys(DL_ZH).filter(k=>rc&&rc[k]).map(k=>escH(DL_ZH[k])+' '+rc[k]).join('，');
  if(!inc.length)return eb+(rs?'<div class="note-box" style="margin:12px 0 8px">站主報告投遞統計：'+rs+'</div>':'');
  const tr=inc.map(r=>'<tr><td>'+escH(r.occurrence_key||'')+'</td><td>'+escH(r.subject_key||'')+'</td><td>'+escH(DL_ZH[r.status]||r.status)+(r.error?'<br><span style="color:var(--t3);font-size:11px">'+escH(r.error)+'</span>':'')+(r.resend_status?'<br><span style="color:var(--t3);font-size:11px">補送：'+escH(DL_ZH[r.resend_status]||r.resend_status)+'</span>':'')+'</td><td>'+escH(toTaipeiStr(r.updated_at)||'—')+'</td><td>'+(r.status==='sending'?'':'<button type="button" class="btn" onclick="resendDelivery('+Number(r.id)+',this)">補送</button>')+'</td></tr>').join('');
  return eb+'<div class="note-box" style="margin:12px 0 8px">站主報告未完成段落 '+inc.length+' 段'+(rs?'，統計：'+rs:'')+'（啟用投遞帳本時，待送、待重試的段落由排程每 10 分鐘自動補送；結果不確定或被拒收的不會自動重送；確定沒收到再按「補送」）</div><div style="overflow-x:auto"><table class="tbl"><thead><tr><th scope="col">場次</th><th scope="col">段落</th><th scope="col">結果</th><th scope="col">時間</th><th scope="col">操作</th></tr></thead><tbody>'+tr+'</tbody></table></div>';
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
    const C=h.counts||{},all=(h.sections||[]).flatMap(x=>(x.items||[]).map(i=>({...i,s:x.title}))),hot=['fail','warn','unknown'].flatMap(k=>all.filter(i=>i.status===k));
    pgSay('health',hdK('',[['異常',`<span${C.fail?' style="color:var(--alert)"':''}>${C.fail||0}</span>`,'','項'],['留意',C.warn||0,'','項'],['正常',C.ok||0,'','項'],C.unknown&&['無法檢查',C.unknown,'','項']]));
    setHtml('hl-sum',(hot.length?'':'<p class="ow-ok">目前沒有。</p>')+`<p class="rs-no">健檢時間 ${escH(h.generated_at||'—')}（台北）${C.unknown?'。「無法檢查」是這次沒有完成檢查，不算正常也不算異常':''}</p>`);
    setHtml('hl-hot',hot.length?`<ul class="ow-td">${hot.map(i=>`<li data-lv="${i.status==='unknown'?'info':i.status}"><b>${{fail:'異常',warn:'留意',unknown:'無法檢查'}[i.status]}</b><div><strong>${escH(i.name||'')}</strong><p>${escH(i.detail||'')}</p></div></li>`).join('')}</ul>`:'');
    setEl('hl-n',`${all.length} 項：正常 ${C.ok||0}、留意 ${C.warn||0}、異常 ${C.fail||0}${C.unknown?`、無法檢查 ${C.unknown}`:''}${C.na?`、不適用 ${C.na}`:''}、參考 ${C.info||0}`);
    setHtml('hl-body',(h.sections||[]).map(sec=>`<h3>${escH(sec.title||'')}</h3>${sec.items.map(chkRow).join('')}`).join(''));
    setHtml('st-body',(st.groups||[]).map(g=>`<h3>${escH(g.title||'')}</h3>${g.items.map(x=>`<div class="kv"><span>${escH(x.key||'')}</span><span><b>${escH(x.value==null?'—':String(x.value))}</b>${x.note?`<small>${escH(x.note)}</small>`:''}</span></div>`).join('')}`).join('')+(st.note?`<p class="rs-no">${escH(st.note)}</p>`:''));
  }catch(e){if(e.message==='401'){adLock('登入已逾時，請重新登入。');}else setHtml('hl-sum','<div class="empty">健檢沒有完成：'+esc2(e.message)+' '+reBtn+'</div>');}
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
    ai=`<div class="empty" style="padding:12px">AI 用量紀錄暫時無法讀取（資料庫）${L.pending_unwritten?'，有'+(L.pending_count!=null?' '+nf(L.pending_count)+' 筆':'')+'尚未寫入的用量，恢復後會自動補記':''}。額度無法確認期間不呼叫付費的 Claude。</div>`;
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
/*owner-only:end*/
function qcClose(){document.getElementById('qc-modal').classList.remove('on');}
document.addEventListener('keydown',e=>{if(e.key==='Escape'){const m=document.getElementById('qc-modal');if(m&&m.classList.contains('on'))qcClose();}});

/*owner-only:start*/
const AD_KIND={candidate:'候選',rejected:'被擋下',control:'對照',matched:'配對對照'};
function adGate(state,msg){
  document.getElementById('ad-main').style.display='none';
  document.getElementById('ad-gate').style.display='block';
  setEl('ad-gate-title',({learning:'策略學習',health:'系統檢查',audit:'資料稽核',diag:'系統診斷'}[window._curPage]||'管理後台')+'，需要登入');
  const el=document.getElementById('ad-gate-body');
  if(state==='unconfigured'){
    el.innerHTML='<div style="font-size:13px;line-height:1.8">後台目前是<b>鎖定</b>狀態：尚未設定管理密碼。<br>請到 Render 的 taiwan-signal 服務，在 Environment 新增環境變數 <b>ADMIN_PASSWORD</b>（至少 8 碼，建議 12 碼以上），儲存後服務會重新啟動，再回到這裡登入。<br><span style="color:var(--t3);font-size:11px">密碼只存在 Render，不會出現在程式碼或 GitHub。</span></div>';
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
    const sr=await fetch('/api/admin/status',{cache:'no-store'});if(!sr.ok)throw 0;const st=await sr.json();      /* 伺服器出錯不等於沒設定密碼 */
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
/*owner-only:end*/
