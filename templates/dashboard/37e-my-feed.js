// ===== 2026-12-28 與我相關：通知頁、右上角通知、通知設定、手機通知 =====
/* 三個地方（通知頁、右上角、總覽的通知）都用 /api/my/feed 這一份，未讀數才會一致。帳號由伺服器看登入狀態決定，前端不傳帳號。
   換帳號、登出：clearPrivateState() 會呼叫 mfClear()；等待期間 _sessGen 變了，回來的結果直接丟掉。 */
var _mf=mfNew(),_mfT=null;
function mfNew(){return {d:null,err:'',at:0,sig:'',top:null,tab:'today',kind:'',by:'imp',more:false,open:{},busy:null,set:null,setErr:'',setMsg:'',push:null,pushMsg:'',here:null};}
const mfUser=()=>typeof _me!=='undefined'&&_me&&_me.login_enabled&&_me.user||null;
const mfOwn=()=>{const u=mfUser();return !!(u&&u.owner);};
/* 系統通知裡這三類就是自選股的消息，登入後已列在「與我相關」，不重複列、不重複算未讀 */
const evMine=e=>!!mfUser()&&/^(news|watch|revenue)$/.test(e&&e.kind||'');
const mfMd=v=>/^\d{4}-\d\d-\d\d/.test(v||'')?`${+v.slice(5,7)}/${+v.slice(8,10)}`:'';
const mfWk=v=>'日一二三四五六'[new Date(v.slice(0,10)+'T00:00:00Z').getUTCDay()];
const mfDays=(a,b)=>Math.round((Date.parse(b+'T00:00:00Z')-Date.parse(a+'T00:00:00Z'))/864e5);
/* 資料時間：只有日期就只寫日期；有時間的一律換成台北時間 */
function mfAt(v){v=String(v||'');if(v.length<=10)return mfMd(v);const t=Date.parse(/[Z+]|-\d\d:\d\d$/.test(v.slice(10))?v:v+'Z');if(!isFinite(t))return mfMd(v);const x=new Date(t+8*3600e3).toISOString();return `${mfMd(x)} ${x.slice(11,16)}`;}
async function mfApi(url,method,body){
  const g=_sessGen,o=method?{method,headers:TS_H,body:JSON.stringify(body||{})}:{cache:'no-store'};
  let r,j={};try{r=await fetch(url,o);j=await r.json();}catch(e){}
  if(g!==_sessGen)return null;   /* 等待期間換了人：結果作廢 */
  return r&&r.ok?j:{fail:(j&&j.error)||'連線失敗，請稍後再試'};
}
function mfClear(){
  if(_mfT){clearInterval(_mfT);_mfT=null;}_mf=mfNew();
  ['mf-root','mnotif-list','mnotif-ft','mf-set'].forEach(i=>setHtml(i,''));setEl('mnotif-who','');setEl('mnotif-cnt','0');
}

/* ---------- 讀取 ---------- */
function mfTake(d){
  _mf.d=d;_mf.err='';_mf.at=Date.now();
  const s=JSON.stringify([d.today,d.upcoming,d.read,d.missing,d.off,d.coverage,d.unread,d.date]);
  if(s!==_mf.sig){_mf.sig=s;mfPaint();}else{setEl('mf-asof',mfAt(d.as_of));mfSay();}
}
async function mfLoad(){
  if(!mfUser())return mfDraw();
  if(_mf.busy)return _mf.busy;
  const me=_mf,v=me.rv,p=(async()=>{const d=await mfApi('/api/my/feed?days=30');if(!d||me!==_mf||v!==me.rv)return;      /* 1/2：讀取期間標過已讀，這份是舊的，不蓋回去 */
    if(d.fail){me.err=d.fail;me.sig='';mfPaint();}else mfTake(d);})();
  me.busy=p;try{await p;}finally{me.busy=null;}
}
/* 每分鐘問一次有沒有新通知（很小的一份）；有變化、或隔了 10 分鐘，才重抓整份 */
async function mfPoll(){
  if(!mfUser())return;const me=_mf,n=await mfApi('/api/my/notifications?limit=1');if(!n||me!==_mf)return;
  if(!n.fail){const top=JSON.stringify([n.unread,((n.notes||[])[0]||{}).id||'']);
    if(top===me.top&&me.d&&!me.err&&Date.now()-me.at<6e5)return;me.top=top;}
  return mfLoad();
}
async function mfRead(ids){
  const me=_mf,n=me.rq=(me.rq||0)+1;me.rv=(me.rv||0)+1;me.rn=(me.rn||0)+1;
  const d=await mfApi('/api/my/feed/read','POST',ids?{ids}:{});me.rv++;me.rn--;if(!d||me!==_mf)return false;
  const many=me.many=!!(me.rn||me.many),fin=()=>{if(many&&!me.rn){me.many=false;me.busy=null;mfLoad();}};      /* 連續標好幾則：回應先後不一定，全部做完再重讀一次 */
  if(d.fail){toast(d.fail);fin();return false;}
  me.top=null;if(n===me.rq)mfTake(d);fin();
  return true;
}
function mfPaint(){
  const n=_mf.d?_mf.d.unread:0,c=document.getElementById('mnotif-cnt');
  if(c){c.textContent=n>99?'99+':String(n);c.hidden=!n;}
  updateEvBadge();if(document.getElementById('mnotif-menu')?.classList.contains('on'))MyNotif.draw();
  if(window._curPage==='events')mfDraw();
  try{v4oNotes();}catch(e){}
}

/* ---------- 通知頁 ---------- */
const mfAll=()=>_mf.d?[..._mf.d.today,..._mf.d.upcoming,..._mf.d.read]:[];
const mfFind=id=>mfAll().find(x=>x.id===id);
const mfWho=x=>x.name||x.code||(x.kind==='macro'?'總體經濟':'你的股票');
function mfTab(k){_mf.tab=k;_mf.kind='';_mf.more=false;mfDraw();}
function mfKind(v){_mf.kind=v;_mf.more=false;mfDraw();}
function mfBy(v){_mf.by=v;mfDraw();}
function mfMore(){_mf.more=true;mfDraw();}
function mfLines(id){_mf.open[id]=!_mf.open[id];mfDraw();}
function mfOpen(id){const x=mfFind(id);if(!x)return;if(x.unread)mfRead([id]);mfGo(x);}
function mfGo(x){if(!x.code)return;goToInstrument(x.code);if(/^(ov|tech|chip|fin|co)$/.test(x.tab||''))lzDo('stk',()=>{try{v5Set('tab',x.tab);}catch(e){}});}
function mfPage(tab){nvMenusOff();if(tab)_mf.tab=tab;go('events');}
function mfToSet(){nvMenusOff();go('settings');const e=document.getElementById('mf-set');if(e)e.scrollIntoView({block:'start'});}
function mfWhen(x,today){
  if(x.end&&x.end!==x.date)return [`${mfMd(x.date)}～${mfMd(x.end)}`,x.date<=today&&today<=x.end?(x.end===today?'今天最後一天':`還有 ${mfDays(today,x.end)} 天`):x.date>today?`${mfDays(today,x.date)} 天後`:''];
  const n=mfDays(today,x.date);
  return n===0?['今天',x.time||'']:[`${mfMd(x.date)}（${mfWk(x.date)}）`,n===1?'明天'+(x.time?' '+x.time:''):n>1?`${n} 天後`:x.time||''];
}
/* 類別和內容講同一件事（除權息／除息、法說會／法說會）時只寫內容 */
const mfKn=x=>x.kind==='ex'&&/^除/.test(x.title)||x.kind_name.includes(x.title)||x.title.includes(x.kind_name)||/彙整$/.test(x.kind_name)&&x.title.includes(x.kind_name.slice(0,-2))?'':x.kind_name;
function mfRow(x){
  const w=mfWhen(x,_mf.d.date),L=x.lines||[],op=!!_mf.open[x.id],url=/^https:\/\//.test(x.url||'')?x.url:'',id=jsA(x.id);
  const src=[x.source,x.as_of?(x.stale?`沿用 ${mfAt(x.as_of)} 的資料`:`資料時間 ${mfAt(x.as_of)}`):''].filter(Boolean);
  const who=x.code?`<button type="button" class="mf-n" data-f="n${id}" onclick="mfOpen('${id}')"><b>${tsE(mfWho(x))}</b><i>${tsE(x.code)}${x.held?`，持有 ${_fmtN(x.held)} 股`:''}</i></button>`:`<div class="mf-n"><b>${tsE(mfWho(x))}</b></div>`;
  const act=(L.length?`<button type="button" data-f="l${id}" aria-expanded="${op}" onclick="mfLines('${id}')">${op?'收起':`看 ${L.length} 檔`}</button>`:'')
    +(url?`<a href="${v5E(safeU(url))}" target="_blank" rel="noopener noreferrer">原文</a>`:'')
    +(x.read?'':`<button type="button" data-f="r${id}" onclick="mfRead(['${id}'])" aria-label="把這一則標為已讀">標為已讀</button>`);
  return `<li class="mf-r${x.unread?' new':''}${x.importance>=3?' hi':''}"><div class="mf-w">${x.unread?'<span class="nv-sr">未讀，</span>':''}<b>${tsE(w[0])}</b>${w[1]?`<i>${tsE(w[1])}</i>`:''}</div>${who}
    <div class="mf-t">${mfKn(x)?`<em>${tsE(mfKn(x))}</em>`:''}<b>${tsE(x.title)}</b>${x.detail&&!(L.length&&op)?`<p>${tsE(x.detail)}</p>`:''}${L.length&&op?mfLn(L):''}${src.length?`<small>${src.map(v=>`<span>${tsE(v)}</span>`).join('')}</small>`:''}</div><div class="mf-a">${act}</div></li>`;
}
const mfLn=L=>`<table class="mf-ln"><thead><tr><th scope="col">股票</th><th scope="col">收盤（元）</th><th scope="col">漲跌（%）</th></tr></thead><tbody>${L.map(l=>`<tr><td><button type="button" onclick="goToInstrument('${jsA(l.code)}')">${tsE(l.name||l.code)} <i>${tsE(l.code)}</i></button>${l.text?`<p>${tsE(l.text)}</p>`:''}</td><td>${l.close!=null?_fmtN(l.close,2):'—'}</td><td class="${tsUd(l.pct)}">${l.pct!=null?v5S(l.pct,2):'—'}</td></tr>`).join('')}</tbody></table>`;
const mfUl=a=>`<ul class="mf-l">${a.map(mfRow).join('')}</ul>`;
function mfSec(k,L){
  if(k==='upcoming'&&_mf.by==='date'){const o=L.slice().sort((a,b)=>a.date<b.date?-1:a.date>b.date?1:b.importance-a.importance);return mfUl(o);}
  if(k==='read'){const c=_mf.more?999:20;return mfUl(L.slice(0,c))+(L.length>c?`<button type="button" class="mf-more" data-f="more" onclick="mfMore()">再看 ${L.length-c} 則</button>`:'');}
  return [['要留意',x=>x.importance>=3],['一般',x=>x.importance===2],['其他',x=>x.importance<2]].map(([t,f])=>[t,L.filter(f)]).filter(x=>x[1].length).map(([t,a])=>`<h3 class="mf-g">${t}<i>${a.length}</i></h3>${mfUl(a)}`).join('');
}
/* 頁首那一句：今天幾件、最近的下一件。有無法讀取的就不說「沒有事」 */
function mfSay(){
  const d=_mf.d;if(!mfUser()||!d)return pgSay('events','');
  const T=d.today||[],c=T.filter(x=>x.importance>=3).length,n=d.next,gap=(d.missing||[]).some(x=>x.state==='missing');
  if(!(d.coverage||{}).stocks)return pgSay('events','加入自選股後，這裡會列出和你的股票有關的事件。');
  pgSay('events',(T.length?`目前有 <b>${T.length}</b> 件和你的股票有關${c?`，其中 <b>${c}</b> 件要留意`:''}。`:gap?'今天沒有查到和你的股票有關的事件，但有部分資料本次無法讀取。':'今天沒有和你的股票有關的事件。')
    +(n?`最近的下一件是 ${mfMd(n.date)}（${mfWk(n.date)}）${n.code?tsE(mfWho(n)):''}${tsE(n.title)}。`:''));
}
function mfDraw(){
  const el=document.getElementById('mf-root'),ev=document.getElementById('ev9');if(!el||!ev)return;
  const u=mfUser(),own=mfOwn();
  if(!u){pgSay('events',_me&&_me.login_enabled?'':'訊號、結算、公告與系統狀態的紀錄。');el.innerHTML='';el.hidden=true;ev.hidden=!!(_me&&_me.login_enabled);return;}
  el.hidden=false;const d=_mf.d,a=document.activeElement,keep=a&&el.contains(a)?a.dataset.f:'',mk=evUnreadMkt(evLastSeen()),sys=_mf.tab==='mkt';
  ev.hidden=!(sys&&own);
  const c=d&&d.coverage||{},who=`<p class="mf-who"><b>${tsE(d?d.account.name:u.name||'會員')}</b>${d?`<span>${tsE(d.account.email_masked)}</span>`:''}${d&&c.stocks?`<span>依你的 ${[[c.watch,'檔自選股'],[c.holdings,'檔持股'],[c.alerts,'個到價提醒']].filter(x=>x[0]).map(x=>x[0]+' '+x[1]).join('、')}整理</span><span>更新 <i id="mf-asof">${tsE(mfAt(d.as_of))}</i></span>`:''}</p>`;
  const nT=d?d.today.filter(x=>x.unread).length:0,nU=d?d.upcoming.filter(x=>x.unread).length:0;
  const tabs=`<div class="mf-tabs" role="group" aria-label="通知分類">${[['today','今天',nT],['upcoming','未來',nU],['read','已讀',0],['mkt',own?'系統紀錄':'市場公告',mk]].map(([k,t,n])=>`<button type="button" class="${_mf.tab===k?'on':''}" data-f="t${k}" aria-pressed="${_mf.tab===k}" onclick="mfTab('${k}')">${t}${n?`<i>${n}<span class="nv-sr"> 則未讀</span></i>`:''}</button>`).join('')}</div>`;
  let body='',tool='';
  if(sys)body=own?'':mfMkt();
  else if(!d)body=_mf.err?`<p class="mf-0">${tsE(_mf.err)}。<button type="button" onclick="mfLoad()">重新讀取</button></p>`:'<div class="skel-wrap" aria-busy="true"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';
  else if(!c.stocks)body='<p class="mf-0">加入後會列出那幾檔的重大訊息、處置與注意、除權息、法說會、股東會與月營收。在個股頁填了持有股數，也會標出你持有的股數。<button type="button" onclick="go(\'watchlist\')">加入自選股</button></p>';
  else{
    const A=d[_mf.tab]||[],K={};A.forEach(x=>{K[x.kind]=x.kind_name;});if(_mf.kind&&!K[_mf.kind])_mf.kind='';
    const L=_mf.kind?A.filter(x=>x.kind===_mf.kind):A,ks=Object.keys(K),gap=(d.missing||[]).some(x=>x.state==='missing');
    tool=(ks.length>1?`<select data-f="kind" aria-label="只看哪一類" onchange="mfKind(this.value)"><option value="">全部類別</option>${ks.map(k=>`<option value="${jsA(k)}"${k===_mf.kind?' selected':''}>${tsE(K[k])}</option>`).join('')}</select>`:'')
      +(_mf.tab==='upcoming'&&A.length>1?`<select data-f="by" aria-label="排列方式" onchange="mfBy(this.value)"><option value="imp"${_mf.by==='imp'?' selected':''}>依重要性</option><option value="date"${_mf.by==='date'?' selected':''}>依日期</option></select>`:'');
    body=(_mf.err?`<p class="mf-0">${tsE(_mf.err)}，下面是 ${tsE(mfAt(d.as_of))} 讀到的內容。<button type="button" onclick="mfLoad()">重新讀取</button></p>`:'')
      +(L.length?mfSec(_mf.tab,L):`<p class="mf-0">${({today:gap?'今天沒有查到相關事件。有部分資料無法讀取，見下方說明。':'今天沒有相關事件。',upcoming:gap?`${d.days} 天內沒有查到已公告的日期。有部分資料無法讀取，見下方說明。`:`${d.days} 天內沒有已公告的日期。`,read:'還沒有已讀的通知。'})[_mf.tab]}</p>`)+mfNote(d);
  }
  const all=sys?mk:d&&(d.unread||d.today.some(x=>!x.read));
  el.innerHTML=`<div class="mf-hd">${who}<div class="mf-ha">${sys&&own?'':`<button type="button" class="btn sm" data-f="all" onclick="mfReadAll()"${all?'':' disabled'}>全部標為已讀</button>`}<button type="button" class="btn sm" data-f="set" onclick="mfToSet()">通知設定</button></div></div><div class="mf-bar">${tabs}<div class="mf-tl">${tool}</div></div>${body}`;
  if(keep){const b=[...el.querySelectorAll('[data-f]')].find(x=>x.dataset.f===keep);if(b)b.focus({preventScroll:true});}
  mfSay();
}
function mfNote(d){
  const M=d.missing||[],g=(s,t)=>{const a=M.filter(x=>x.state===s).map(x=>tsE(x.note||x.name));return a.length?`<p><b>${t}</b>${a.join('；')}。</p>`:'';};
  const h=g('missing','本次無法讀取：')+g('stale','沿用較早的資料：')+((d.off||[]).length?`<p><b>你關閉的類別：</b>${d.off.map(tsE).join('、')}。</p>`:'');
  return h?`<div class="mf-ft">${h}</div>`:'';
}
/* 會員看的市場公告：大盤與全球市場的重大波動 */
function mfMkt(){
  const seen=evLastSeen(),L=_events.filter(e=>!evIsSys(e)&&!evMine(e));
  if(!_eventsOk)return '<p class="mf-0">市場公告暫時無法讀取，稍後會自動重試。</p>';
  return L.length?`<ul class="mf-l mk">${L.map(e=>`<li class="mf-r${e.ts>seen?' new':''}"><div class="mf-w"><b>${tsE(mfAt(e.ts))}</b></div><div class="mf-t"><b>${tsE(String(e.title||'').replace(/^[^\w\u4e00-\u9fff（「]+/,''))}</b>${e.body?`<p>${tsE(e.body)}</p>`:''}</div></li>`).join('')}</ul>`:'<p class="mf-0">目前沒有市場公告。</p>';
}
function mfReadAll(){if(_mf.tab==='mkt'){markEventsRead();mfDraw();}else mfRead();}

/* ---------- 總覽的通知：同一份資料，只列未讀 ---------- */
function mfOv(el,mt){
  const d=_mf.d,card=document.getElementById('v4o-nt-card'),mk=evUnreadMkt(evLastSeen()),L=d?[...d.today,...d.upcoming].filter(x=>x.unread):[],n=(d?d.unread:0)+mk;
  window._v4oUnread=n;try{v4oAttn();}catch(e){}
  if(card)card.hidden=!n&&!(_mf.err&&!d);if(mt)mt.textContent=d?`${n} 則未讀`:'—';
  el.innerHTML=!d&&_mf.err?`<p class="mf-0">${tsE(_mf.err)}，稍後會自動重試。</p>`:mfMini(L.slice(0,4))+(mk?`<button type="button" class="mf-m" onclick="mfPage('mkt')"><b>市場公告</b><span>${mk} 則未讀</span></button>`:'');
}
const mfMini=L=>L.map(x=>{const w=mfWhen(x,_mf.d.date);return `<button type="button" class="mf-m${x.unread?' new':''}" onclick="MyNotif.click('${jsA(x.id)}')"><b>${x.unread?'<span class="nv-sr">未讀，</span>':''}${tsE(mfWho(x))}</b><small>${tsE(w[0])}</small><span>${mfKn(x)?tsE(mfKn(x))+'：':''}${tsE(x.title)}</span></button>`;}).join('');

/* ---------- 右上角通知 ---------- */
const MyNotif={
  draw(){const d=_mf.d,u=mfUser();if(!u)return;
    const L=d?[...d.today,...d.upcoming]:[],S=[...L.filter(x=>x.unread),...L.filter(x=>!x.unread)].slice(0,5);
    setEl('mnotif-who',d?`${d.account.name}（${d.account.email_masked}）`:'');
    setHtml('mnotif-list',!d?`<p class="mf-0">${_mf.err?tsE(_mf.err)+'，稍後會自動重試。':'讀取中…'}</p>`:(_mf.err?`<p class="mf-0">${tsE(_mf.err)}，這是 ${tsE(mfAt(d.as_of))} 讀到的內容。</p>`:'')+(S.length?mfMini(S):`<p class="mf-0">${(d.coverage||{}).stocks?'目前沒有和你的股票有關的事件。':'加入自選股後，這裡會列出相關事件。'}</p>`));
    setHtml('mnotif-ft',`<button type="button" onclick="mfPage('today')">全部通知</button><button type="button" onclick="MyNotif.manage()">到價提醒${d?` ${+(d.coverage||{}).alerts||0} 個`:''}</button><button type="button" onclick="mfToSet()">設定</button>`);},
  manage(){nvMenusOff();go('watchlist');setTimeout(()=>{try{wlxFeedTab('alert');wlxTab('feed');}catch(e){}},300);},   /* 手機預設顯示「清單」，要一併切到「動態」才看得到提醒 */
  toggle(e){if(e)e.stopPropagation();const m=document.getElementById('mnotif-menu');if(!m)return;const open=!m.classList.contains('on');nvMenusOff();if(!open)return;
    closeSide();m.classList.add('on');const b=document.getElementById('nv-bell');if(b)b.setAttribute('aria-expanded','true');if(mfUser()){this.draw();mfLoad();}},
  /* 打開面板不會自動全部已讀；點到股票那一則才算，彙整要自己按「標為已讀」（不然展開看到一半就換到別的分頁） */
  click(id){const x=mfFind(id);nvMenusOff();if(x&&x.code)return mfOpen(id);if(x&&x.lines)_mf.open[id]=true;mfPage(x&&x.date>_mf.d.date?'upcoming':x&&x.read?'read':'today');},
  start(){if(_mfT){clearInterval(_mfT);_mfT=null;}const u=!!mfUser(),h=document.getElementById('mnotif-h');if(h)h.hidden=!u;
    setEl('mnotif-mk',u&&!mfOwn()?'市場公告':'系統與市場通知');if(window._curPage==='events')mfDraw();if(!u)return;
    mfPoll();mfPushSync();_mfT=setInterval(()=>{if(!document.hidden)mfPoll();},60000);}};
document.addEventListener('click',e=>{if(!e.target.closest('#mnotif,#acct'))nvMenusOff();});

/* ---------- 通知設定（個人設定頁） ---------- */
async function mfSetLoad(){
  const me=_mf,s=await mfApi('/api/my/notify');if(!s||me!==_mf)return;me.setErr=s.fail||'';me.set=s.fail?null:s;mfSetDraw();
  const p=await mfApi('/api/my/push');if(!p||me!==_mf)return;me.push=p.fail?null:p;
  if(p.enabled){me.here=await mfPushHere();mfSetDraw();}
}
async function mfSave(patch,back){
  const me=_mf,r=await mfApi('/api/my/notify','PUT',patch);if(!r||me!==_mf)return;
  if(r.fail){me.setMsg='';toast(r.fail);}else{Object.assign(me.set,{prefs:r.prefs,kinds:r.kinds});me.setMsg='已儲存 '+new Date(Date.now()+8*3600e3).toISOString().slice(11,16);me.top=null;}
  if(r.fail||back)mfSetDraw();else setEl('mf-sm',me.setMsg);
}
const mfSw=(name,on,act)=>`<label class="mf-sw"><input type="checkbox" role="switch" aria-label="${tsE(name)}"${on?' checked':''} onchange="${act}"><i aria-hidden="true"></i></label>`;
function mfSetDraw(){
  const el=document.getElementById('mf-set');if(!el)return;if(!mfUser()){el.innerHTML='';return;}const s=_mf.set;
  if(!s){el.innerHTML=(_mf.setErr?`<p class="mf-0">${tsE(_mf.setErr)}。<button type="button" onclick="mfSetLoad()">重新讀取</button></p>`:'<div class="skel-wrap" aria-busy="true"><i class="skel"></i><i class="skel s2"></i></div>');if(!_mf.setErr)mfSetLoad();return;}
  const p=s.prefs,row=(t,w,ctl)=>`<li><div><b>${tsE(t)}</b><p>${w}</p></div>${ctl}</li>`,sec=(t,h)=>`<h4>${t}</h4><ul class="mf-pt">${h}</ul>`;
  const kr=k=>row(k.name,tsE(k.when)+'。'+(k.ready===false?'官方日線還沒累積滿一年，滿一年後才會開始通知。':'')+(k.key==='move'?`<label class="mf-in">幅度<select aria-label="收盤漲跌幅門檻" onchange="mfSave({move_pct:+this.value})">${s.move_choices.map(v=>`<option value="${v}"${v===p.move_pct?' selected':''}>${v}%</option>`).join('')}</select></label>`:''),mfSw(k.name,k.on,`mfSave({on:{${jsA(k.key)}:this.checked}})`));
  const tm=(k,l)=>`<input type="time" aria-label="${l}" value="${tsE(p[k])}"${p.quiet?'':' disabled'} onchange="this.value&&mfSave({${k}:this.value})">`,g=f=>s.kinds.filter(f).map(kr).join('');
  el.innerHTML=`<div class="mf-sh"><p>依你的自選股、有填股數的持股與到價提醒整理，只跟著這個帳號，別人看不到。關閉某一類後，通知頁也不再列出。</p><span id="mf-sm" role="status" aria-live="polite">${tsE(_mf.setMsg)}</span></div>
  ${sec('每日彙整',row('開盤前','交易日 7:43，把今天與下一個交易日的事件合成一則。沒有事件就不發。',mfSw('開盤前彙整',p.am,'mfSave({am:this.checked})'))+row('收盤後','交易日 18:56 起，官方收盤資料齊全後，把當天新的公告與達到條件的股票合成一則。都沒有就不發。',mfSw('收盤後彙整',p.pm,'mfSave({pm:this.checked})')))}
  ${sec('公司與交易所公告',g(k=>!k.close&&k.key!=='price'&&k.key!=='macro'))}${sec('價格與籌碼',g(k=>k.close||k.key==='price'))}${sec('總體經濟',g(k=>k.key==='macro'))}
  <p class="st-note">單獨發的通知一天最多 ${+s.day_cap} 則，其餘合成一則。資料無法讀取時不會發，也不會寫成「沒有事件」。</p>${mfPushHtml()}`;
}

/* ---------- 手機與瀏覽器通知：站主沒有設定金鑰時 enabled=false，整塊不出現 ---------- */
const mfKey=()=>{const u=mfUser();return u?_idHash('push|'+(u.email||u.name||'')):'';};
const mfIos=()=>/iPhone|iPad|iPod/.test(navigator.userAgent)||(navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
const mfAlone=()=>navigator.standalone===true||matchMedia('(display-mode: standalone)').matches;
const mfCan=()=>'serviceWorker' in navigator&&'PushManager' in window&&'Notification' in window;
async function mfPushHere(){try{const r=mfCan()&&await navigator.serviceWorker.getRegistration('/');return r?await r.pushManager.getSubscription():null;}catch(e){return null;}}
async function mfPushDrop(){try{localStorage.removeItem('tsPush');}catch(e){}const s=await mfPushHere();if(s)try{await s.unsubscribe();}catch(e){}_mf.here=null;}
const mfPushSend=s=>{const j=s.toJSON();return mfApi('/api/my/push','POST',{endpoint:j.endpoint,keys:j.keys});};
/* 登入後核對這台裝置：訂閱屬於別的帳號就解除；屬於自己、只是登入過期後重新登入的，補登記一次。沒開過的裝置完全不發請求 */
async function mfPushSync(){
  if('serviceWorker' in navigator&&mfUser())navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(()=>{});   /* 連不上網站時的說明頁；不儲存行情或個人資料 */
  let k='';try{k=localStorage.getItem('tsPush')||'';}catch(e){}if(!k)return;
  if(k!==mfKey())return mfPushDrop();
  const p=await mfApi('/api/my/push');if(!p||p.fail||!p.enabled||p.devices.some(x=>x.current))return;
  const s=await mfPushHere();if(s)await mfPushSend(s);
}
function mfPushHtml(){
  const p=_mf.push;if(!p||!p.enabled)return '';
  const q=_mf.set.prefs,on=!!_mf.here&&p.devices.some(x=>x.current),full=p.devices.length>=p.max&&!on,row=(t,w,ctl)=>`<li><div><b>${t}</b><p>${w}</p></div>${ctl}</li>`;
  const tm=(k,l)=>`<input type="time" aria-label="${l}" value="${tsE(q[k])}"${q.quiet?'':' disabled'} onchange="this.value&&mfSave({${k}:this.value})">`;
  const step=mfIos()&&!mfAlone()?`<p>iPhone 與 iPad 要先把本站加入主畫面，才能收通知（iOS 16.4 以上）：</p><ol><li>用 Safari 開啟本站，按「分享」。</li><li>選「加入主畫面」，再按「加入」。</li><li>從主畫面開啟本站，登入後回到這裡開啟通知。</li></ol>`
    :!mfCan()?'<p>這個瀏覽器不支援網頁通知。可以改用 Chrome、Edge、Firefox 或 Safari 的新版本；站內通知不受影響。</p>'
    :Notification.permission==='denied'?'<p>這個瀏覽器已封鎖本站的通知。請到瀏覽器的網站設定，把本站的「通知」改成允許，再重新整理。</p>'
    :on?`<p>這台裝置已開啟通知。</p><div class="mf-pb"><button type="button" class="btn" onclick="mfPushTest(this)">送一則測試通知</button><button type="button" class="btn" onclick="mfPushOff(this)">關閉這台裝置的通知</button></div>`
    :`<p>有新通知時，這台裝置會跳出提示，不用開著網站。登出或換帳號後就不會再收到。${full?`已達 ${+p.max} 台上限，開啟後會移除最久沒有使用的那一台。`:''}</p><div class="mf-pb"><button type="button" class="btn primary" onclick="mfPushOn(this)">開啟這台裝置的通知</button></div>`;
  return `<h4>手機與瀏覽器通知</h4><div class="mf-pu">${step}${_mf.pushMsg?`<p role="status">${tsE(_mf.pushMsg)}</p>`:''}</div>
  <ul class="mf-pt">${row('安靜時段',`這段時間不跳出提示，結束後合成一則送出。<span class="mf-in">${tm('quiet_from','安靜時段開始')}到${tm('quiet_to','安靜時段結束')}</span>`,mfSw('安靜時段',q.quiet,'mfSave({quiet:this.checked},1)'))}${row('顯示通知內容','關閉時鎖定畫面只寫「你有 2 則新通知」；開啟後會寫出股票與內容，旁人看得到。',mfSw('顯示通知內容',q.push_detail,'mfSave({push_detail:this.checked})'))}
  ${p.devices.map(x=>row(tsE(x.label)+(x.current?'（這台）':''),`${tsE(mfAt(x.created_at))} 開啟，${x.last_ok?`最近送達 ${tsE(mfAt(x.last_ok))}`:'還沒有送過'}`,`<button type="button" class="btn sm" onclick="mfPushDel('${jsA(x.id)}',${!!x.current})">移除</button>`)).join('')}</ul>`;
}
const mfB64=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')+'='.repeat((4-s.length%4)%4)),c=>c.charCodeAt(0));
async function mfPushOn(b){
  b.disabled=true;_mf.pushMsg='';const g=_sessGen;
  try{
    if(await Notification.requestPermission()!=='granted')throw {name:'NotAllowedError'};
    await navigator.serviceWorker.register('/sw.js',{scope:'/'});const r=await navigator.serviceWorker.ready;
    const o=await r.pushManager.getSubscription();if(o)await o.unsubscribe();   /* 一律用新的網址，不接續上一個人的 */
    const s=await r.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:mfB64(_mf.push.public_key)});
    if(g!==_sessGen)return s.unsubscribe();
    const j=await mfPushSend(s);if(!j)return s.unsubscribe();
    if(j.fail){await s.unsubscribe();_mf.pushMsg=j.fail;}
    else{_mf.here=s;_mf.push.devices=j.devices;try{localStorage.setItem('tsPush',mfKey());}catch(e){}}
  }catch(e){if(g===_sessGen)_mf.pushMsg=({NotAllowedError:'沒有允許通知，所以沒有開啟',AbortError:'瀏覽器的推播服務沒有回應，請稍後再試'})[e&&e.name]||'沒有開啟成功，請稍後再試';}
  if(g===_sessGen)mfSetDraw();
}
async function mfPushOff(b){b.disabled=true;const x=(_mf.push.devices||[]).find(v=>v.current);await mfPushDel(x?x.id:'',true);}
async function mfPushDel(id,cur){const j=await mfApi('/api/my/push','DELETE',{id});if(!j)return;if(j.fail)return toast(j.fail);if(cur)await mfPushDrop();_mf.push.devices=j.devices;_mf.pushMsg=cur?'已關閉這台裝置的通知':'已移除';mfSetDraw();}
async function mfPushTest(b){b.disabled=true;const j=await mfApi('/api/my/push/test','POST',{});if(!j)return;_mf.pushMsg=j.fail||'已送出，幾秒內會出現在這台裝置';mfSetDraw();}
if('serviceWorker' in navigator&&navigator.serviceWorker.addEventListener)navigator.serviceWorker.addEventListener('message',e=>{if(e.data&&e.data.t==='open-events')go('events');});
