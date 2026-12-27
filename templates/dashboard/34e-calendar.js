// ===== 2026-12-27 財經日曆：篩選、列表列、事件詳細面板（事件清單與版面組合在 34-radar-market.js 的 c7Events／c7Draw） =====
/* 類別；第三項判斷事件屬於哪一類 */
const C7_CAT=[['all','全部',()=>true],['mc','總經央行',e=>e.cat==='macro'||e.cat==='cb'],['ex','除權息',e=>e.cat==='ex'],['conf','法說會',e=>e.cat==='conf'],['fh','結算休市',e=>e.cat==='fut'||e.cat==='hol'],['rev','營收',e=>e.cat==='rev']];
/* 篩選狀態記在瀏覽器：cf 類別、hi 只看重要、mine 只看自選、rg 地區（''、TW、US）。讀不到或內容不對就用預設 */
function c7Flt(){if(_x7.flt)return _x7.flt;let o={};try{o=JSON.parse(localStorage.getItem('c7Flt')||'{}')||{};}catch(e){}
  return (_x7.flt={cf:C7_CAT.some(c=>c[0]===o.cf)?o.cf:'all',hi:o.hi===true,mine:o.mine===true,rg:['TW','US'].includes(o.rg)?o.rg:''});}
function c7FltSet(k,v){c7Flt()[k]=v;try{localStorage.setItem('c7Flt',JSON.stringify(_x7.flt));}catch(e){}c7Draw();const b=document.querySelector(`#c7-chips [data-f="${k}${k==='cf'||k==='rg'&&v?':'+v:''}"]`);if(b)b.focus({preventScroll:true});}
function c7FltClear(){_x7.flt={cf:'all',hi:false,mine:false,rg:''};try{localStorage.removeItem('c7Flt');}catch(e){}c7Draw();}
const c7FltOn=()=>{const f=c7Flt();return f.cf!=='all'||f.hi||f.mine||!!f.rg;};
/* 切換條件（類別以外）：重要＝事件本身 3 格；地區看事件屬於哪一國 */
const c7Tog=e=>{const f=c7Flt();return (!f.hi||e.imp===3)&&(!f.mine||!!e.mine)&&(!f.rg||(e.cc==='US'?'US':'TW')===f.rg);};
const c7Hit=e=>c7Tog(e)&&(C7_CAT.find(c=>c[0]===c7Flt().cf)||C7_CAT[0])[2](e);
function c7Chips(inWk,ecBad){const f=c7Flt(),w=inWk.filter(c7Tog),n=c=>c[0]==='mc'&&ecBad&&!w.some(e=>e.cat==='macro')?'—':w.filter(c[2]).length,t=(k,v,on,l)=>`<button type="button" class="c7-tg${on?' on':''}" data-f="${k}${k==='rg'?':'+v:''}" aria-pressed="${on}" onclick="c7FltSet('${k}',${k==='rg'?(on?"''":`'${v}'`):!on})">${l}</button>`;
  return `<div class="c7-cl" role="group" aria-label="事件類別">${C7_CAT.map(c=>`<button type="button" class="${c[0]===f.cf?'on':''}" data-f="cf:${c[0]}" aria-pressed="${c[0]===f.cf}" onclick="c7FltSet('cf','${c[0]}')">${c[1]} <b>${n(c)}</b></button>`).join('')}</div>
    <div class="c7-cl c7-tgs" role="group" aria-label="篩選條件">${t('hi',1,f.hi,'只看重要')}${t('mine',1,f.mine,'只看'+c7My())}${t('rg','TW',f.rg==='TW','台灣')}${t('rg','US',f.rg==='US','美國')}</div>`;}
/* 重要性 1～3 格，只看事件本身；除權息、法說會、休市不標 */
const c7Imp=e=>['macro','cb','fut','rev'].includes(e.cat)&&e.imp?`<span class="c7-im" role="img" aria-label="重要性 ${e.imp}，最高 3"><i class="on"></i><i class="${e.imp>1?'on':''}"></i><i class="${e.imp>2?'on':''}"></i></span>`:'';
/* 站主的「相關」還包含持倉與訊號，會員只有自選股 */
const c7My=()=>document.documentElement.classList.contains('is-owner')?'相關':'自選';
const c7Mine=e=>e.mine?`<span class="c7-my">${c7My()}</span>`:'';
const c7Unit=e=>{const m=/^(.*?)（(.+)）$/.exec(e.u||'');return m?[m[1],m[2]]:[e.u||'',''];};
/* 較前值：只和前值相減，不評好壞。百分比的差寫成百分點 */
function c7Diff(e,full){if(!e.nums||e.a==null||e.p==null)return '';const d=Number((e.a-e.p).toFixed(6)),u=c7Unit(e)[0],m=d>0?'▲':d<0?'▼':'';if(!d)return full?'和前值相同':'持平';return `${m} ${u.startsWith('%')?v5F(Math.abs(d),2)+(full?' 個百分點':''):c10N(Math.abs(d),u)}`;}
const c7When=e=>`${c16Md(e.date)}（${x7Wk(e.date)}）${e.tl||e.time||(e.cat==='conf'?'時間未填':'全日')}`;
const c7Days=(e,t)=>{const n=Math.round((Date.parse(e.date+'T00:00:00Z')-Date.parse(t+'T00:00:00Z'))/864e5);return n<=0?'今天':n===1?'明天':`還有 ${n} 天`;};
/* 列表一列一事件：左時間、中名稱、右「前值｜實際」。gone＝已過公布時刻 */
function c7Row(e,gone){const u=c7Unit(e),num=e.nums&&(e.p!=null||e.a!=null),na=gone(e)?'尚未取得':'待公布',df=c7Diff(e);
  return `<button type="button" class="c7-r${e.mine?' mine':''}${gone(e)?' past':''}" data-c="${e.cat}" data-i="${e._i}" onclick="c7Open(${e._i})" aria-haspopup="dialog"><span class="c7-rt">${v5E(e.tl||e.time||'全日')}</span>
    <span class="c7-rn"><b>${v5E(e.t)}</b><small>${['ex','conf'].includes(e.cat)?`${v5E(e.cc)}${e.cat==='ex'&&e.note?' · '+v5E(e.note):''}`:e.cc==='US'?'美國':'台灣'}${u[1]?' · '+v5E(u[1]):''}${c7Imp(e)}${c7Mine(e)}</small></span>
    ${num?`<span class="c7-rv"><small>前值</small><b>${e.p==null?'—':v5E(c10N(e.p,u[0]))}</b></span><span class="c7-rv"><small>實際</small><b class="${e.a==null?'na':''}">${e.a==null?na:v5E(c10N(e.a,u[0]))}</b>${df?`<em>${v5E(df)}</em>`:''}</span>`:''}</button>`;}
/* 同一天的除權息／法說會合成一列，點開看全部 */
function c7GrpRow(g,past){const cf=g.items[0].cat==='conf',n=g.items.length,my=g.items.filter(x=>x.mine).length,nm=g.items.slice().sort((a,b)=>(b.mine?1:0)-(a.mine?1:0)).slice(0,3).map(x=>c7Nm(x)).join('、');
  return `<button type="button" class="c7-r${my?' mine':''}${past?' past':''}" data-c="${cf?'conf':'ex'}" data-i="${g.items[0]._i}" onclick="c7Grp('${cf?'conf':'ex'}','${v5E(g.date)}')" aria-haspopup="dialog"><span class="c7-rt">${cf?'當天':'全日'}</span><span class="c7-rn"><b>${cf?'法說會':'除權息'} ${n} ${cf?'家':'檔'}</b><small>${v5E(nm)}${n>3?' 等':''}${my?`<span class="c7-my">${c7My()} ${my}</span>`:''}</small></span></button>`;}
const c7Nm=x=>String(x.t).replace(/ (除權息|除息|除權|權息|法說會)$/,'');

// ---------- 詳細面板：外殼、鍵盤、關閉都沿用總經面板（macShell／macClose） ----------
function c7Dlg(sel,title,body){const g=macShell(sel);g.innerHTML=`<div class="kli-hd"><h3 id="mac-h">${title}</h3><button type="button" class="kli-x" onclick="macClose()" aria-label="關閉">×</button></div><div class="mac-bd">${body}</div>`;g.querySelector('.kli-x').focus();}
function c7Open(i){const e=(_x7.all||[])[i];if(!e)return;const u=c7Unit(e),t=x7Today(),hm=new Date(Date.now()+8*3600e3).toISOString().slice(11,16),past=e.date<t||(e.date===t&&!!e.time&&(e.until||e.time)<=hm),why=c11Why(e.t),v=x=>x==null?'—':v5E(c10N(x,u[0]));
  const row=(n,x,s)=>`<div><dt>${n}</dt><dd><b>${x}</b>${s?`<small>${s}</small>`:''}</dd></div>`;
  c7Dlg(`#c7-body [data-i="${i}"]`,v5E(e.t),`<p class="mac-say">${v5E(c7When(e))}${e.et?`　<small>${v5E(e.et)}</small>`:''}${e.date>=t&&!past?' · '+c7Days(e,t):''}</p>
    ${c7Imp(e)||e.mine?`<p class="c7-dg">${c7Imp(e)?`重要性 ${c7Imp(e)}`:''}${c7Mine(e)}</p>`:''}
    ${e.nums?`<dl class="mac-dl">${row('前值',v(e.p))}${e.f!=null?row('市場預測',v(e.f)):''}${row('實際',e.a==null?(past?'尚未取得':'待公布'):v(e.a),e.a!=null&&c7Diff(e,1)?'較前值 '+v5E(c7Diff(e,1)):'')}</dl>`:''}
    ${e.nums&&u[1]?`<p class="mac-note">單位：${v5E(u[1])}</p>`:''}${e.stale?`<p class="mac-note">部分數值沿用 ${v5E(new Date(e.stale*1e3+8*3600e3).toISOString().slice(5,16).replace('T',' ').replace('-','/'))} 的資料</p>`:''}
    ${why?`<p class="mac-what">${v5E(why)}</p>`:''}${e.note?`<p class="mac-what">${v5E(e.note)}</p>`:''}
    ${['ex','conf'].includes(e.cat)?`<button type="button" class="mac-more" onclick="macClose();goToInstrument('${jsA(e.cc)}')">看 ${v5E(c7Nm(e))} 個股頁</button>`:''}`);}
function c7Grp(k,d){const a=(_x7.all||[]).filter(e=>e.cat===k&&e.date===d&&c7Tog(e)).sort((x,y)=>(y.mine?1:0)-(x.mine?1:0)||(x.time||'99').localeCompare(y.time||'99'));if(!a.length)return;
  c7Dlg(`#c7-body [data-c="${k}"][data-i="${a.reduce((m,e)=>Math.min(m,e._i),1e9)}"]`,`${c16Md(d)}（${x7Wk(d)}）${k==='conf'?'法說會':'除權息'} ${a.length} ${k==='conf'?'家':'檔'}`,`<div class="c7-gl">${a.map(e=>`<button type="button" onclick="macClose();goToInstrument('${jsA(e.cc)}')"><b>${v5E(k==='conf'?c7Nm(e):e.t)} <span class="o-mono">${v5E(e.cc)}</span>${c7Mine(e)}</b><small>${k==='conf'?v5E(e.time||'時間未填')+' · ':''}${v5E(e.note||'')}</small></button>`).join('')}</div>`);}
/* 手機：次要卡片收成一行標題，點開才看內容 */
function c7Fold(h,cls){const i=h.indexOf('<div class="o-ch">'),j=h.indexOf('<div class="o-cb">');return `<details class="o-card c7-fold${cls?' '+cls:''}"><summary>${h.slice(i,j)}</summary>${h.slice(j).replace(/<\/section>$/,'</details>')}`;}
/* 下一個重要事件：手機一行（在篩選上方），桌機在側欄 */
const c7NextLine=(nx,t)=>nx?`<button type="button" class="c7-nx" onclick="c7Open(${nx._i})" aria-haspopup="dialog"><span>下一個重要事件</span><b>${v5E(c7When(nx))} ${v5E(nx.t)}</b><em>${c7Days(nx,t)}</em></button>`:'';
