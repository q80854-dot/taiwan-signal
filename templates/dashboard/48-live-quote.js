/*lazy:start lv*/
// ===== 2026-12-30 盤中即時報價：用自己的富果行情帳戶，瀏覽器直接連到富果 =====
/* 金鑰只存在這台裝置、只送給富果；行情不經過本站伺服器，本站也不記錄。開放對象由 live_quote.py 決定（_me.live 是連線網址，空的就是不能用）。
   價格一律用 closePrice（最後成交價）：文件寫明 lastPrice／change 含試撮，不可當成交。漲跌自己用「最後成交價 − 參考價」算。
   畫面只畫收到的數字：沒有成交的那一分鐘就沒有點，不補值。 */
const LV_IX=[['IX0001','加權指數'],['IX0043','櫃買指數']],LV_ST='ts_lv';
const _lv={ws:null,st:'off',k:null,cap:5,subs:{},wait:null,want:[],bad:{},q:{},b:{},at:0,tries:0,tm:0,dt:0,hid:0,msg:'',kind:'line',hov:null,test:null};
const lvN=v=>v==null||v===''||!isFinite(Number(v))?null:Number(v),lvF=(v,d)=>v==null?'—':v.toLocaleString('en-US',{minimumFractionDigits:d==null?2:d,maximumFractionDigits:d==null?2:d});
const _lvDf=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Taipei',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
const lvTp=ms=>_lvDf.format(new Date(ms)),lvMin=ms=>{const s=lvTp(ms);return +s.slice(11,13)*60+ +s.slice(14,16);},lvHm=m=>`${String(Math.floor(m/60)).padStart(2,'0')}:${String(m%60).padStart(2,'0')}`;
const lvIsIx=c=>/^IX/.test(c);

/* ── 金鑰：綁這個登入帳號，換人登入就刪掉 ── */
const lvBx=()=>['sessionStorage','localStorage'].map(n=>{try{return window[n];}catch(e){return null;}}).filter(Boolean);   /* 瀏覽器禁止儲存時照樣能用，只是不記住 */
function lvLoad(){const me=((_me||{}).user||{}).email||'';for(const s of lvBx()){try{const o=JSON.parse(s.getItem(LV_ST)||'null');if(!o)continue;
  if(o.u!==me||!o.k){s.removeItem(LV_ST);continue;}_lv.k=o.k;_lv.cap=[5,300,2000].includes(o.cap)?o.cap:5;_lv.keep=s!==lvBx()[0];return true;}catch(e){}}_lv.k=null;return false;}
function lvSave(k,cap,keep){lvErase();const o=JSON.stringify({u:((_me||{}).user||{}).email||'',k,cap});try{(keep?window.localStorage:window.sessionStorage).setItem(LV_ST,o);}catch(e){}_lv.k=k;_lv.cap=cap;_lv.keep=keep;}
function lvErase(){lvBx().forEach(s=>{try{s.removeItem(LV_ST);}catch(e){}});_lv.k=null;}

/* ── 連線 ── */
function lvState(st,msg){_lv.st=st;_lv.msg=msg||'';lvDirty();}
function lvClose(){clearTimeout(_lv.tm);_lv.tm=0;const w=_lv.ws;_lv.ws=null;_lv.subs={};_lv.wait=null;if(w){w.onopen=w.onmessage=w.onclose=w.onerror=null;try{w.close();}catch(e){}}}
function lvStop(){lvClose();_lv.q={};_lv.b={};_lv.bad={};_lv.want=[];_lv.tries=0;lvState('off');}
function lvRetry(msg,sec){lvClose();const s=sec||Math.min(30,Math.pow(2,_lv.tries))*(0.75+Math.random()*0.5);_lv.tries++;   /* 1、2、4…最多 30 秒，前後錯開 25%，斷線時不會同時擠回去 */
  lvState(sec?'busy':'retry',msg||'連線中斷，自動重新連線中');_lv.tm=setTimeout(lvOpen,s*1000);}
function lvOpen(){
  lvClose();if(!_lv.k||!(_me||{}).live||document.hidden)return;
  if(!_lv.want.length&&!_lv.test)return;
  lvState(_lv.tries?'retry':'wait',_lv.tries?'重新連線中':'連線中');
  let w;try{w=new WebSocket(_me.live);}catch(e){return lvRetry();}
  _lv.ws=w;_lv.at=Date.now();
  w.onopen=()=>w.send(JSON.stringify({event:'auth',data:{apikey:_lv.k}}));
  w.onmessage=e=>{if(_lv.ws!==w)return;_lv.at=Date.now();let m;try{m=JSON.parse(e.data);}catch(x){return;}lvMsg(m);};
  w.onclose=e=>{if(_lv.ws!==w)return;if(_lv.st==='bad'||_lv.st==='busy'){lvClose();return;}if(e.code===1013)return lvBusy();lvRetry();};
}
function lvBusy(){lvRetry('這把金鑰正在別的裝置或分頁使用，一分鐘後再試',60);if(_lv.test)lvTested('這把金鑰正在別的裝置或分頁使用');}
function lvSend(o){try{_lv.ws.send(JSON.stringify(o));}catch(e){}}
/* 一次只送一筆訂閱或取消，等富果回覆再送下一筆：回錯誤時才知道是哪一筆，也不會在取消前就超過方案上限 */
function lvPump(){
  if(_lv.st!=='on'||_lv.wait||!_lv.ws)return;
  const off=Object.keys(_lv.subs).find(k=>!_lv.want.includes(k));
  if(off){_lv.wait={k:off,off:1,t:Date.now()};return lvSend({event:'unsubscribe',data:{id:_lv.subs[off]}});}
  const on=_lv.want.find(k=>!_lv.subs[k]&&!_lv.bad[k]);
  if(on&&Object.keys(_lv.subs).length<_lv.cap){const [channel,symbol]=on.split('|');_lv.wait={k:on,t:Date.now()};lvSend({event:'subscribe',data:{channel,symbol}});}
}
function lvMsg(m){
  const d=m.data||{};
  if(m.event==='authenticated'){_lv.tries=0;_lv.bad={};lvState('on');if(_lv.test)lvTested('');return lvPump();}
  if(m.event==='subscribed'){(Array.isArray(d)?d:[d]).forEach(x=>{if(x&&x.id)_lv.subs[x.channel+'|'+x.symbol]=x.id;});if(_lv.wait&&_lv.subs[_lv.wait.k])_lv.wait=null;return lvPump();}
  if(m.event==='unsubscribed'){(Array.isArray(d)?d:[d]).forEach(x=>{for(const k in _lv.subs)if(_lv.subs[k]===(x||{}).id)delete _lv.subs[k];});if(_lv.wait&&_lv.wait.off&&!_lv.subs[_lv.wait.k])_lv.wait=null;return lvPump();}
  if(m.event==='error'){
    const c=m.code,t=String(d.message||'');
    if(c===1004)return _lv.test?lvTested('富果認證逾時，請再試一次'):lvRetry();
    if(c===1000){_lv.st='bad';lvClose();lvState('bad','富果沒有接受這把金鑰，請到設定重新輸入');if(_lv.test)lvTested('富果沒有接受這把金鑰，請確認有沒有複製完整');return;}
    if(/connections/i.test(t))return lvBusy();
    const w=_lv.wait;_lv.wait=null;
    if(w&&w.off){if(!/not found/i.test(t))return lvRetry();delete _lv.subs[w.k];}   /* 沒取消成功就不知道富果那邊還剩幾筆，重新連線最乾淨 */
    else if(w)_lv.bad[w.k]=c===1001?'超過你的富果方案可以同時看的檔數':'富果沒有提供這一檔';
    lvDirty();return lvPump();}
  if(m.event!=='snapshot'&&m.event!=='data')return;
  if(m.channel==='aggregates')lvAgg(d);else if(m.channel==='candles')lvBar(d,m.event==='snapshot');
}

/* ── 收到的資料：整理、擋掉過期的、標出對不上的 ── */
function lvAgg(d){
  const c=d.symbol;if(!c||!_lv.want.some(k=>k.split('|')[1]===c))return;
  const o=_lv.q[c],t=lvN(d.lastUpdated);
  if(o&&(d.date&&o.date&&d.date<o.date||d.date===o.date&&t!=null&&o.up!=null&&t<o.up))return;   /* 先送後到的舊資料不蓋掉新的 */
  const r=o&&(!d.date||d.date===o.date)?Object.assign({},o.raw,d):d,ix=lvIsIx(c),px=v=>{v=lvN(v);return v>0?v:null;};
  const p=px(r.closePrice),ref=px(r.referencePrice)||(ix?px(r.previousClose):null),T=r.total||{},side=a=>(Array.isArray(a)?a:[]).slice(0,5).map(x=>({p:lvN(x.price),v:lvN(x.size)}));
  const ms=ix?lvN(r.lastUpdated):lvN(r.closeTime)||lvN((r.lastTrade||{}).time);
  const q={raw:r,c,n:r.name||'',date:r.date||'',up:lvN(r.lastUpdated),p,ref,chg:p!=null&&ref!=null?p-ref:null,o:px(r.openPrice),h:px(r.highPrice),l:px(r.lowPrice),av:px(r.avgPrice),vol:lvN(T.tradeVolume),bids:side(r.bids),asks:side(r.asks),ms:ms?ms/1000:null};
  q.pct=q.chg!=null?q.chg/ref*100:null;q.w=lvCheck(q,ix);_lv.q[c]=q;if(_lv.b[c]&&q.date&&_lv.b[c].date<q.date)delete _lv.b[c];lvDirty();   /* 換日：昨天的走勢不和今天的價格放在一起 */
}
function lvCheck(q,ix){const w=[];
  if(q.p!=null&&(q.h!=null&&q.p>q.h+1e-9||q.l!=null&&q.p<q.l-1e-9))w.push('成交價超出今天的最高最低價');
  if(!ix&&q.pct!=null&&Math.abs(q.pct)>10.5)w.push('與參考價相差超過 10%，可能是沒有漲跌幅限制的股票，請與交易所核對');
  if(q.ms&&q.ms>Date.now()+90000)w.push('成交時間比這台裝置的時間晚，請檢查裝置時鐘');
  return w;}
function lvBar(d,snap){
  const c=d.symbol;if(!c||!_lv.want.includes('candles|'+c))return;
  const one=x=>{const ms=Date.parse(x.date),v=lvN(x.close);return isFinite(ms)&&v>0?{ms,m:lvMin(ms),o:lvN(x.open),h:lvN(x.high),l:lvN(x.low),c:v,v:lvN(x.volume)}:null;};
  if(snap&&Array.isArray(d.data)){const L=d.data.map(one).filter(Boolean).sort((a,b)=>a.ms-b.ms),y=L.length?lvTp(L[L.length-1].ms).slice(0,10):d.date||'';const N=L.filter(x=>lvTp(x.ms).slice(0,10)===y),O=_lv.b[c],td=(_lv.q[c]||{}).date;if(O&&y<O.date||td&&y<td)return;
    if(O&&O.date===y)O.L.forEach(x=>{const i=N.findIndex(z=>z.ms===x.ms);if(i<0)N.push(x);else if((x.v||0)>(N[i].v||0))N[i]=x;});   /* 已經收到的較新分鐘不被整份快照蓋掉 */
    _lv.b[c]={date:y,L:N.sort((a,b)=>a.ms-b.ms)};return lvDirty();}
  const x=one(d);if(!x)return;const y=lvTp(x.ms).slice(0,10);let B=_lv.b[c];
  if(!B||y>B.date)B=_lv.b[c]={date:y,L:[]};if(y<B.date)return;
  const i=B.L.findIndex(z=>z.ms>=x.ms);if(i<0)B.L.push(x);else if(B.L[i].ms===x.ms)B.L[i]=x;else B.L.splice(i,0,x);lvDirty();
}

/* ── 依目前頁面決定看什麼 ── */
function lvPage(){
  if(!(_me||{}).live){if(_lv.st!=='off')lvStop();return;}
  if(!_lv.k)lvLoad();const pg=window._curPage;let W=[];
  if(pg==='instrument'&&document.getElementById('lv-stk')){const c=document.getElementById('lv-stk').dataset.c;if(c)W=['aggregates|'+c,'candles|'+c];}
  else if(pg==='watchlist')W=[...new Set((_wl||[]).map(x=>x.code||String(x.ticker||'').split('.')[0]).filter(Boolean))].slice(0,Math.min(_lv.cap,60)).map(c=>'aggregates|'+c);
  else if(pg==='overview'||pg==='marketoverview')W=['aggregates|','candles|'].flatMap(p=>LV_IX.map(x=>p+x[0]));
  const s=W.map(k=>k.split('|')[1]);_lv.want=W;_lv.bad={};
  for(const c in _lv.q)if(!s.includes(c))delete _lv.q[c];for(const c in _lv.b)if(!s.includes(c))delete _lv.b[c];
  if(!W.length&&!_lv.test){if(_lv.st!=='off'&&_lv.st!=='bad'){lvClose();_lv.st='off';}return;}   /* 沒有要看的就放掉連線，讓別的裝置可以用 */
  if(_lv.k&&W.length&&!_lv.ws&&!_lv.tm&&_lv.st!=='bad')lvOpen();else lvPump();
  lvDraw();
}
function lvVis(){clearTimeout(_lv.hid);
  if(document.hidden)_lv.hid=setTimeout(()=>{if(document.hidden&&_lv.ws){lvClose();lvState('wait','連線中');}},20000);   /* 離開畫面 20 秒就放掉連線，免費方案同時只能有一條 */
  else if(!_lv.ws&&_lv.k&&_lv.st!=='bad'){_lv.tries=0;lvOpen();}}
document.addEventListener('visibilitychange',lvVis);
window.addEventListener('storage',e=>{if(e.key!==LV_ST&&e.key!==null||!_lv.k||!_lv.keep)return;   /* 別的分頁刪掉或換了金鑰，這一頁跟著 */
  if(!lvLoad())lvStop();else{lvClose();_lv.tries=0;_lv.st='off';}lvPage();});
document.addEventListener('ts-out',()=>{lvErase();lvStop();});
window.addEventListener('online',()=>{if(_lv.k&&_lv.st==='retry'){_lv.tries=0;lvOpen();}});
setInterval(()=>{if(_lv.ws&&Date.now()-_lv.at>(_lv.st==='on'?70000:15000))lvRetry();else if(_lv.wait&&Date.now()-_lv.wait.t>10000)lvRetry();},5000);   /* 等不到回覆就重新連線，不在同一條線上重送，免得晚到的回覆算到別檔。富果每 30 秒報一次平安，70 秒都沒有訊息就當成斷了 */
setInterval(()=>{if(_lv.ws&&!document.hidden)Promise.resolve(loadMe(true)).then(lvPage,()=>{});},300000);   /* 站主關掉之後，開著的分頁最慢 5 分鐘停止 */

/* ── 畫面 ── */
function lvDirty(){if(_lv.dt)return;_lv.dt=setTimeout(()=>{_lv.dt=0;lvDraw();},400);}
function lvBox(id,par,before,cls){let e=document.getElementById(id);if(e)return e;const p=document.querySelector(par);if(!p)return null;e=document.createElement('section');e.id=id;e.className='lv'+(cls||'');e.setAttribute('aria-label','盤中即時報價');p.insertBefore(e,before?p.querySelector(before):p.firstChild);return e;}
const lvSg=v=>v>0?'up':v<0?'down':'',lvCh=q=>q.chg==null?'—':`${q.chg>0?'+':q.chg<0?'−':''}${lvF(Math.abs(q.chg))}（${q.pct>0?'+':q.pct<0?'−':''}${lvF(Math.abs(q.pct))}%）`;
function lvWhen(q){if(!q||!q.ms)return '';const s=lvTp(q.ms),d=s.slice(0,10);return (d===lvTp(Date.now()).slice(0,10)?'':d.slice(5).replace('-','/')+' ')+s.slice(11);}
function lvHead(t,extra){const on=_lv.st==='on',m=on?'連線正常':_lv.msg||'連線中';
  return `<header class="lv-h"><h2>${t}</h2><span class="lv-st ${_lv.st}" role="status">${escH(m)}</span>${extra||''}<button type="button" class="lv-b" onclick="lvSetup()">設定</button></header>`;}
const lvSrc='<p class="lv-src">資料來自富果行情，由你的帳戶直接連到這台裝置，不經過本站</p>';
function lvPut(e,h){if(e&&e._h!==h){e._h=h;e.innerHTML=h;}}
function lvDraw(){
  const pg=window._curPage,live=!!(_me||{}).live;
  if(pg==='instrument'){const e=document.getElementById('lv-stk');if(!e)return;e.className=live?'lv':'';if(!live)return lvPut(e,'');
    if(!_lv.k)return lvPut(e,'<div class="lv-no"><span>盤中即時報價：用你自己的富果行情帳戶連線</span><button type="button" class="lv-b" onclick="lvSetup()">連接帳戶</button></div>');
    return lvPut(e,lvStk(e.dataset.c,e.clientWidth));}
  const wl=pg==='watchlist',ix=pg==='overview'||pg==='marketoverview';if(!wl&&!ix)return;
  const e=wl?lvBox('lv-wl','#page-watchlist .pad','.wlx'):pg==='overview'?lvBox('lv-ov','#v4o','#v4o-tr-card~*',' sg'):lvBox('lv-mo','#m6','',' sg');if(!e)return;
  const show=live&&_lv.k&&_lv.want.length;e.hidden=!show;if(!show)return lvPut(e,'');
  lvPut(e,wl?lvWl():lvIxs(e.clientWidth));
}
function lvErr(k){return _lv.bad[k]?`<p class="lv-w">${escH(_lv.bad[k])}</p>`:'';}
function lvStk(c,w){
  const q=_lv.q[c]||{},wide=w>=760,cw=wide?w-268:w,now=lvMin(Date.now()),day=!q.date||q.date===lvTp(Date.now()).slice(0,10),sim=day&&(now>=510&&now<540||now>=805&&now<810);
  const seg=`<span class="lv-seg" role="group" aria-label="圖的種類">${[['line','分時'],['k','1 分 K']].map(x=>`<button type="button" aria-pressed="${_lv.kind===x[0]}" onclick="lvKind('${x[0]}')">${x[1]}</button>`).join('')}</span>`;
  const mx=Math.max(0,...(q.bids||[]).concat(q.asks||[]).map(x=>x.v||0)),lv=(L,n,cl)=>[0,1,2,3,4].map(i=>{const x=L[i]||{};
    return `<tr><th scope="row">${n}${i+1}</th><td class="${x.p>0&&q.ref?lvSg(x.p-q.ref):''}">${x.p===0?'市價':lvF(lvN(x.p))}</td><td class="lv-v"><i class="${cl}" style="width:${mx&&x.v?(x.v/mx*100).toFixed(1):0}%"></i><span>${x.v==null?'—':lvF(x.v,0)}</span></td></tr>`;});
  const book=`<table class="lv-bk"><caption>五檔委買委賣${sim?'（試撮中，尚未成交）':''}</caption><tbody>${lv(q.asks||[],'賣','a').reverse().join('')}${lv(q.bids||[],'買','b').join('')}</tbody></table>`;
  const kv=[['開盤',lvF(q.o)],['最高',lvF(q.h)],['最低',lvF(q.l)],['參考價',lvF(q.ref)],['均價',lvF(q.av)],['總量',q.vol==null?'—':lvF(q.vol,0)+' 張']];
  return lvHead('盤中即時',seg)+`<div class="lv-px"><b class="${lvSg(q.chg)}">${lvF(q.p==null?null:q.p)}</b><span class="${lvSg(q.chg)}">${q.p==null?'尚無成交':lvCh(q)}</span><time>${lvWhen(q)?'最後成交 '+lvWhen(q):''}</time></div>`
    +lvErr('aggregates|'+c)+(q.w||[]).map(x=>`<p class="lv-w">${escH(x)}</p>`).join('')
    +`<div class="lv-g${wide?' w2':''}"><div>${lvErr('candles|'+c)||lvChart(c,cw,wide?250:200,1)}<dl class="lv-kv">${kv.map(x=>`<div><dt>${x[0]}</dt><dd>${x[1]}</dd></div>`).join('')}</dl></div>${book}</div>`+lvSrc;}
function lvIxs(w){const n=w>=620?2:1,cw=(w-(n-1)*32)/n;
  return lvHead('盤中即時指數')+`<div class="lv-ix${n>1?' w2':''}">${LV_IX.map(([c,n])=>{const q=_lv.q[c]||{};return `<div><h3>${n}</h3><div class="lv-px"><b class="${lvSg(q.chg)}">${lvF(q.p==null?null:q.p)}</b><span class="${lvSg(q.chg)}">${q.p==null?'尚無資料':lvCh(q)}</span><time>${lvWhen(q)}</time></div>${lvErr('aggregates|'+c)}${_lv.bad['candles|'+c]?'':lvChart(c,cw,130,0)}</div>`;}).join('')}</div>`+lvSrc;}
function lvWl(){const C=_lv.want.map(k=>k.split('|')[1]),all=(_wl||[]).length;
  return lvHead('自選股盤中即時')+`<table class="lv-t"><thead><tr><th scope="col">股票</th><th scope="col">成交價</th><th scope="col">漲跌</th><th scope="col">總量</th><th scope="col">成交時間</th></tr></thead><tbody>${C.map(c=>{const q=_lv.q[c]||{},x=(_wl||[]).find(z=>(z.code||String(z.ticker||'').split('.')[0])===c)||{},er=_lv.bad['aggregates|'+c];
    return `<tr><th scope="row"><button type="button" onclick="goToInstrument('${jsA(c)}')"><b>${escH(x.name||q.n||c)}</b><small>${escH(c)}</small></button></th>${er?`<td colspan="4" class="lv-w">${escH(er)}</td>`:`<td class="${lvSg(q.chg)}">${lvF(q.p==null?null:q.p)}</td><td class="${lvSg(q.chg)}">${lvCh(q)}</td><td>${q.vol==null?'—':lvF(q.vol,0)}</td><td>${lvWhen(q)||'—'}</td>`}</tr>`;}).join('')}</tbody></table>`
    +(all>C.length?`<p class="lv-src">你的富果方案同時可以看 ${_lv.cap} 檔，這裡列清單前 ${C.length} 檔，其餘看下方的收盤資料</p>`:'')+lvSrc;}
/* 圖：橫軸是 09:00～13:30 的時間，縱軸由當天最低到最高（含參考價）；量柱從 0 開始等比例 */
function lvChart(c,w,h,vol){
  const B=_lv.b[c],q=_lv.q[c]||{},L=(B||{}).L||[];w=Math.max(240,Math.floor(w));if(!L.length)return `<div class="lv-nc" style="height:${h}px">${_lv.st==='on'?'還沒有收到分時資料':''}</div>`;
  const k=_lv.kind==='k'&&!lvIsIx(c),P=L.map(x=>({m:x.m,c:x.c})),R=56,vh=vol?44:0,ph=h-vh-20,m0=540,m1=Math.max(810,L[L.length-1].m);
  if(!k&&q.p!=null&&q.ms&&lvTp(q.ms).slice(0,10)===B.date){const m=lvMin(q.ms)+(q.ms/1000%60)/60;if(m>P[P.length-1].m&&m<=m1)P.push({m,c:q.p});}
  const vs=(k?L.flatMap(x=>[x.h,x.l,x.o,x.c]):P.map(x=>x.c)).concat(q.ref&&q.date===B.date?[q.ref]:[]).filter(v=>v>0),hi=Math.max(...vs),lo=Math.min(...vs),sp=hi-lo||hi*0.01,X=m=>(m-m0)/(m1-m0)*(w-R),Y=v=>8+(hi===lo?.5:(hi-v)/sp)*(ph-16),n=v=>v.toFixed(1);
  const ref=q.ref&&q.date===B.date?q.ref:null,up=ref?P[P.length-1].c-ref:0,col=up>0?'var(--chart-up)':up<0?'var(--chart-down)':'var(--t2)';let g='';
  [540,600,660,720,780].forEach(m=>{g+=`<path d="M${n(X(m))} 0V${h-18}" class="lv-gl"/><text x="${n(X(m)+(m===540?0:3))}" y="${h-4}">${lvHm(m)}</text>`;});
  if(ref)g+=`<path d="M0 ${n(Y(ref))}H${w-R}" class="lv-rf"/>`;
  if(k)L.forEach(x=>{const cl=x.c>x.o?'var(--chart-up)':x.c<x.o?'var(--chart-down)':'var(--t2)',a=X(x.m),bw=Math.max(1,(w-R)/(m1-m0)*.7);if(!(x.o>0&&x.h>0&&x.l>0))return;
    g+=`<path d="M${n(a)} ${n(Y(x.h))}V${n(Y(x.l))}" stroke="${cl}"/>`+(x.o===x.c?`<path d="M${n(a-bw/2)} ${n(Y(x.c))}h${n(bw)}" stroke="${cl}"/>`:`<rect x="${n(a-bw/2)}" y="${n(Y(Math.max(x.o,x.c)))}" width="${n(bw)}" height="${(Math.abs(Y(x.o)-Y(x.c))).toFixed(2)}" fill="${cl}"/>`);});
  else g+=`<path d="${P.map((x,i)=>(i?'L':'M')+n(X(x.m))+' '+n(Y(x.c))).join('')}" fill="none" stroke="${col}" stroke-width="1.6"/>`;
  if(vol){const mv=Math.max(...L.map(x=>x.v||0));if(mv)g+=L.map(x=>x.v?`<path d="M${n(X(x.m))} ${h-18}V${(h-18-x.v/mv*(vh-6)).toFixed(2)}" stroke="var(--t3)" stroke-width="${n(Math.max(1,(w-R)/(m1-m0)*.7))}"/>`:'').join('');}
  let ly=-99;[...new Set([hi,ref,lo].filter(v=>v!=null))].sort((a,b)=>b-a).forEach(v=>{const y=Y(v);if(y-ly<13)return;ly=y;g+=`<text x="${w-R+6}" y="${n(y+4)}">${lvF(v)}</text>`;});
  const lb=L[L.length-1],day=B.date===lvTp(Date.now()).slice(0,10)?'':B.date.slice(5).replace('-','/')+' ';
  return `<div class="lv-ch" data-c="${escH(c)}" data-w="${w-R}" data-a="${m0}" data-z="${m1}" onpointermove="lvHov(event)" onpointerdown="lvHov(event)"><p class="lv-rd">${lvRd(c,lb,day)}</p><svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${escH(day)}盤中走勢，${lvHm(L[0].m)} 到 ${lvHm(lb.m)}">${g}</svg></div>`;}
function lvRd(c,x,day){return `${day||''}${lvHm(x.m)}　${_lv.kind==='k'&&!lvIsIx(c)?`開 ${lvF(x.o)}　高 ${lvF(x.h)}　低 ${lvF(x.l)}　收 `:''}${lvF(x.c)}${lvIsIx(c)||x.v==null?'':`　量 ${lvF(x.v,0)} 張`}`;}
function lvHov(e){const b=e.currentTarget,L=(_lv.b[b.dataset.c]||{}).L||[];if(!L.length)return;const m=+b.dataset.a+(e.clientX-b.getBoundingClientRect().left)/+b.dataset.w*(b.dataset.z-b.dataset.a);
  const x=L.reduce((a,y)=>Math.abs(y.m-m)<Math.abs(a.m-m)?y:a);b.querySelector('.lv-rd').textContent=lvRd(b.dataset.c,x,'');}
function lvKind(k){_lv.kind=k;lvDraw();}
window.addEventListener('resize',lvDirty,{passive:true});

/* ── 設定 ── */
function lvSetup(){
  const has=!!_lv.k||lvLoad();
  tsSheet('盤中即時報價',`<div class="lv-set"><p>用你自己的富果行情帳戶看盤中報價。報價從富果直接傳到這台裝置，本站的伺服器收不到，也不會記錄你的金鑰。富果會知道你的網路位址和你看了哪幾檔。</p>
    <ol><li>到 <a href="https://developer.fugle.tw/" target="_blank" rel="noopener noreferrer">富果行情 API</a> 註冊並建立一把行情金鑰，免費方案就可以用。</li><li>把金鑰貼到下面，按「測試並連接」。</li></ol>
    ${has?`<p class="lv-ok">這台裝置已經連接${_lv.keep?'':'，關閉瀏覽器分頁後會清除'}。</p>`:''}
    <label>富果行情金鑰<input type="password" id="lv-k" autocomplete="off" spellcheck="false" autocapitalize="off" placeholder="${has?'要更換才需要輸入':'貼上金鑰'}"></label>
    <label>你的富果方案<select id="lv-cap">${[[5,'基本用戶，同時 5 個訂閱'],[300,'開發者，同時 300 個訂閱'],[2000,'進階用戶，同時 2,000 個訂閱']].map(x=>`<option value="${x[0]}"${_lv.cap===x[0]?' selected':''}>${x[1]}</option>`).join('')}</select></label>
    <label class="lv-ck"><input type="checkbox" id="lv-keep"${_lv.keep?' checked':''}>記在這台裝置（登出本站時會刪除；共用的電腦請不要勾）</label>
    <p id="lv-m" role="status"></p>${has?'<button type="button" class="lv-b" onclick="lvOff()">中斷連接並刪除這台裝置上的金鑰</button>':''}</div>`,
    {ok:['測試並連接','lvTry()'],onclose:()=>{if(_lv.test){_lv.test=null;lvClose();lvLoad();lvState('off');lvPage();}}});
}
function lvSay(t){const e=document.getElementById('lv-m');if(e)e.textContent=t;}
function lvTry(){const i=document.getElementById('lv-k');if(!i)return;const k=i.value.trim()||(_lv.test?'':_lv.k)||'';if(!k){lvSay('請先貼上金鑰');i.focus();return;}
  if(!(_me||{}).live){lvSay('目前沒有開放');return;}
  _lv.test={cap:+document.getElementById('lv-cap').value,keep:document.getElementById('lv-keep').checked};_lv.k=k;_lv.tries=0;_lv.st='wait';lvSay('連線測試中');lvOpen();
  clearTimeout(_lv.tt);_lv.tt=setTimeout(()=>{if(_lv.test)lvTested('連不上富果，請稍後再試');},12000);}
function lvTested(err){const t=_lv.test;if(!t)return;clearTimeout(_lv.tt);
  if(err){_lv.test=null;lvClose();lvLoad();lvState('off');lvPage();lvSay(err);return;}   /* 原本有能用的金鑰就接回去 */
  _lv.test=null;lvSave(_lv.k,t.cap,t.keep);lvPage();tsSheetClose();try{toast('已連接，盤中報價會直接顯示');}catch(e){}if(window._curPage==='settings')stRender();}
function lvOff(){lvErase();lvStop();lvPage();tsSheetClose();try{toast('已刪除這台裝置上的金鑰');}catch(e){}if(window._curPage==='settings')stRender();}
/*lazy:end*/
