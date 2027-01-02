/* ===== 2026-12-27 我的紀錄：每檔股票的筆記，與選填的股數、平均成本（/api/my/records，只存取自己的）。
   未實現損益＝（現價−平均成本）×股數，不含手續費、交易稅、股利；現價標資料日期，沒有現價就不算、也不計入合計。
   無法讀取既有紀錄時不開放編輯，避免用空白蓋掉。 */
var _rec={st:'',m:{},q:{},qf:false,w:{},wf:false},_recDel=new Set();
function recLoad(force){
  if(!(_me&&_me.user))return Promise.resolve(false);
  if(_rec.p)return _rec.p;
  if(_rec.st==='ok'&&!force)return Promise.resolve(true);
  const g=_sessGen;
  const p=fetch('/api/my/records',{cache:'no-store'}).then(async r=>{if(!r.ok)throw 0;const j=await r.json();if(g!==_sessGen)return false;
    _rec.m={};(j.items||[]).forEach(x=>{_rec.m[x.code]=x;});_rec.q=j.quotes||{};_rec.qf=!!j.quotes_failed;_rec.w=j.since||{};_rec.wf=!!j.since_failed;_rec.st='ok';return true;})
    .catch(()=>{if(g===_sessGen&&_rec.st!=='ok')_rec.st='err';return false;}).then(v=>{if(_rec.p===p)_rec.p=null;return v;});
  _rec.p=p;return p;
}
const recHid=()=>document.documentElement.getAttribute('data-amt')==='hide',recM=s=>recHid()?'＊＊＊':s;   /* 個人設定「持股金額」遮住時，只換掉金額與股數 */
function recPL(r,px){   /* 沒有現價或成本就回 null，不當成 0 */
  if(!r||!r.q||!r.p||typeof px!=='number'||!(px>0))return null;
  return {mv:px*r.q,pl:(px-r.p)*r.q,pc:(px/r.p-1)*100};
}
function recSum(rows){   /* 合計只算有現價的；回報幾檔沒算進去、最舊的報價日期 */
  let mv=0,cost=0,n=0,miss=0;const ds=new Set();
  rows.forEach(({r,q})=>{const x=recPL(r,q&&q.price);if(!x){miss++;return;}n++;mv+=x.mv;cost+=r.p*r.q;if(q.quote_date)ds.add(q.quote_date);});
  return {n,miss,mv,pl:n?mv-cost:null,pc:cost>0?(mv/cost-1)*100:null,ds:[...ds].sort()};
}
const recMd=s=>String(s||'').slice(5,10).replace('-','/');
const recAmt=v=>v==null?'—':(v>0?'+':v<0?'−':'')+v3Fmt(Math.abs(v),0);
const recPc=v=>v==null?'':'（'+(v>0?'+':v<0?'−':'')+v3Fmt(Math.abs(v),2)+'%）';

/* 關注理由：寫的那天收盤 → 最新收盤（官方收盤，未還原）。沒有就說沒有，不當成 0 */
function recWhy(c,i){
  const w=((_rec.m[c]||{}).why||[])[i],n=(_rec.w[c]||[])[i];if(!w)return '';
  const a=w.px==null?'當時沒有取得收盤價':`當時收盤 ${v3Fmt(w.px)}（${escH(recMd(w.pd))}）`;
  if(w.px==null)return a;
  if(!n)return a+(_rec.wf?'，之後的收盤暫時無法讀取':'，還沒有新的收盤可以比');
  return a+`，${escH(recMd(n.d))} 收盤 ${v3Fmt(n.px)}，`+(n.pct==null?'期間內有除權息、調整或缺日，不算漲跌幅':`<b class="${v3Cls(n.pct)}">${recPc(n.pct).slice(1,-1)}</b>`);
}
const recYmd=(d,y)=>d.slice(0,4)===y?recMd(d):d.slice(0,10).replace(/-/g,'/');

/* 個股頁：有紀錄才出現的一張卡 */
function recBox(){
  const el=document.getElementById('rec-box');if(!el)return;
  const c=el.dataset.code,r=_rec.m[c];
  if(_rec.st==='err'){el.innerHTML='<p class="o-lbl">我的紀錄暫時無法讀取，已存的內容不受影響。<button type="button" class="tx-b" onclick="recLoad(true).then(recBox)">重新讀取</button></p>';return;}
  if(_rec.st!=='ok'||!r||!(r.note||r.q||(r.why||[]).length)){el.innerHTML='';return;}
  const px=el.dataset.px===''?null:+el.dataset.px,x=recPL(r,px),d=recMd(el.dataset.d);
  el.innerHTML=`<section class="rec-c" aria-label="我的紀錄（只有你登入後看得到）"><h2>我的紀錄</h2>
    ${r.q?`<span>${recM(v3Fmt(r.q,0))} 股　均價 ${recM(v3Fmt(r.p))}</span><span class="rec-w">市值${d?`（${escH(d)}）`:''} <b>${x?recM(v3Fmt(x.mv,0)):'—'}</b></span><span title="未含手續費、交易稅與股利">損益 <b class="${x?v3Cls(x.pl):''}">${x?recM(recAmt(x.pl))+recPc(x.pc):'—'}</b></span>`:''}
    ${(r.why||[]).length?`<p class="rec-y"><span>${escH(recYmd(r.why[0].d,x7Today().slice(0,4)))} 寫下：${escH(r.why[0].t)}</span><small>${recWhy(c,0)}${r.why.length>1?`　另有 ${r.why.length-1} 則較早的理由`:''}</small></p>`:''}
    ${r.note?`<p class="rec-n" title="${escA(r.note)}">${escH(r.note)}</p>`:''}<button type="button" class="tx-b" onclick="recOpen('${jsA(c)}')">${r.note?'查看／編輯':'編輯'}</button></section>`;
}
function recMount(info){
  const el=document.getElementById('rec-box');if(!el)return;
  el.dataset.code=info.code;el.dataset.px=info.close>0?info.close:'';el.dataset.d=info.quote_date||'';el.dataset.n=info.name||'';
  recBox();loadMe().then(()=>recLoad()).then(recBox);
}

/* 編輯視窗 */
async function recOpen(code){
  if(!(_me&&_me.user)){toast('請先用 Google 登入，才能寫筆記');return;}
  const g=_sessGen;
  if(!await recLoad(_rec.st!=='ok')&&_rec.st!=='ok'){if(g===_sessGen)toast('暫時無法讀取你原本的紀錄，為了不蓋掉它，請稍後再試');return;}
  if(g!==_sessGen)return;
  const m=document.getElementById('rec-modal'),r=_rec.m[code]||{},b=document.getElementById('rec-box'),n=(b&&b.dataset.code===code&&b.dataset.n)||(_rec.q[code]||{}).name||'';
  m.dataset.code=code;m.dataset.rev=r.rev||0;
  setEl('rec-t',`我的紀錄：${n?n+'（'+code+'）':code}`);
  _recDel.clear();document.getElementById('rec-why').value='';recWhys();document.getElementById('rec-note').value=r.note||'';document.getElementById('rec-q').value=r.q||'';document.getElementById('rec-p').value=r.p||'';
  recMsg('');recCnt();amShow(m);document.getElementById('rec-why').focus();
}
function recWhys(){
  const c=document.getElementById('rec-modal').dataset.code,L=((_rec.m[c]||{}).why)||[];
  document.getElementById('rec-whys').innerHTML=L.map((w,i)=>`<li${_recDel.has(i)?' class="off"':''}><div><time>${escH(w.d.replace(/-/g,'/'))}</time><p>${escH(w.t)}</p><small>${recWhy(c,i)}</small></div><button type="button" class="tx-b" onclick="recWhyDel(${i})">${_recDel.has(i)?'復原':'刪除'}</button></li>`).join('');
}
function recWhyDel(i){_recDel.has(i)?_recDel.delete(i):_recDel.add(i);recMsg('');recWhys();}
function recMsg(t,arm){const e=document.getElementById('rec-msg');e.textContent=t;e.hidden=!t;e.dataset.arm=arm||'';}      /* arm：等使用者再按一次確認的動作，改了任何內容就取消 */
const recArm=()=>document.getElementById('rec-msg').dataset.arm;
function recDirty(){const r=_rec.m[document.getElementById('rec-modal').dataset.code]||{},V=i=>document.getElementById(i).value.trim();
  return !!(V('rec-why')||_recDel.size||V('rec-note')!==String(r.note||'').trim()||V('rec-q')!==String(r.q||'')||V('rec-p')!==String(r.p||''));}
function recCnt(){setEl('rec-cnt',document.getElementById('rec-note').value.length+'／1000');}
/* 有還沒存的內容時，第一次只提醒，再一次才關 */
function recClose(force){const m=document.getElementById('rec-modal');if(!force&&!m.hidden&&recArm()!=='close'&&recDirty()){recMsg('內容還沒儲存。再按一次就不儲存、直接關閉。','close');return;}recMsg('');amHide(m);m.dataset.code='';_recDel.clear();document.getElementById('rec-whys').innerHTML='';['rec-why','rec-note','rec-q','rec-p'].forEach(i=>{document.getElementById(i).value='';});}
async function recSave(clear){
  const m=document.getElementById('rec-modal'),b=document.getElementById('rec-ok'),code=m.dataset.code;if(!code||b.disabled)return;
  if(clear&&recArm()!=='clear'){recMsg('會刪掉這一檔的筆記、關注理由、股數與成本，刪掉後無法復原。確定的話再按一次「清除」。','clear');return;}
  const V=i=>document.getElementById(i).value.trim(),q=clear?'':V('rec-q'),p=clear?'':V('rec-p');
  if(q&&!/^\d+$/.test(q)){recMsg('股數要是整數（1 張是 1000 股）');return;}
  if(!q!==!p){recMsg('股數和平均成本要一起填');return;}
  const g=_sessGen;b.disabled=true;recMsg('');
  try{
    const r=await fetch('/api/my/records',{method:'PUT',headers:TS_H,body:JSON.stringify({code,rev:+m.dataset.rev,note:clear?'':V('rec-note'),q:q?+q:null,p:p?+p:null,...(clear?{clear:true}:{why_add:V('rec-why')||null,why_del:[..._recDel]})})});
    const j=await r.json().catch(()=>({}));if(g!==_sessGen)return;
    if(r.status===409&&j.item){m.dataset.rev=j.item.rev;_rec.m[code]=j.item;_recDel.clear();recWhys();recBox();recMsg('另一台裝置剛改過這檔。再按一次會用這裡的內容取代；按「取消」就保留另一台的。');return;}
    if(!r.ok){recMsg(j.error||'沒有存成功，請稍後再試');return;}
    _rec.m[code]=j.item;if(m.dataset.code===code)recClose(1);recBox();toast(clear?'已清除這檔的紀錄':'已儲存');   // 存的比較慢才回來、而這時已開了另一檔：不要關掉正在編輯的視窗
    if((j.item.q||j.item.why)&&!_rec.q[code]||j.item.why||window._curPage==='watchlist')recLoad(true).then(()=>{recBox();recList();});
  }catch(e){if(g===_sessGen)recMsg('連不上伺服器，沒有存成功，請再試一次');}
  finally{b.disabled=false;}
}

/* 持股分布：各產業（證交所、櫃買中心的產業別）與最大一檔占市值幾 %。沒有價格的不算進去，並說明有幾檔；兩檔以上有價格才顯示 */
function recMix(rows){
  const g={},xs=[];let mv=0;
  rows.forEach(({r,q})=>{const x=recPL(r,q&&q.price);if(!x)return;mv+=x.mv;xs.push([r.code,(q&&q.name)||r.code,x.mv]);
    const k=/^00/.test(r.code)?'ETF':(q&&q.sector)||'沒有分類',e=g[k]=g[k]||[k,0,0];e[1]+=x.mv;e[2]++;});
  if(xs.length<2||!(mv>0))return null;
  const top=xs.sort((a,b)=>b[2]-a[2])[0];
  return {n:xs.length,rows:Object.values(g).sort((a,b)=>b[1]-a[1]).map(([k,v,n])=>({k,n,pc:v/mv*100})),top:{code:top[0],name:top[1],pc:top[2]/mv*100}};
}
function recMixHtml(rows){
  const m=recMix(rows);if(!m)return '';
  return `<div class="rec-mx"><h3>分布</h3><p>最大一檔是 ${escH(m.top.name)}，占 ${v3Fmt(m.top.pc,1)}%。</p><dl>${m.rows.map(x=>`<div><dt>${escH(x.k)}<small>${x.n} 檔</small></dt><dd><i style="width:${x.pc.toFixed(2)}%"></i></dd><dd class="r">${v3Fmt(x.pc,1)}%</dd></div>`).join('')}</dl><p class="rec-f">以市值計算，只算有價格的 ${m.n} 檔。產業別依證交所、櫃買中心分類。</p></div>`;
}
/* 自選股頁：我的持股（收合的一行摘要，點開看每一檔） */
function recList(){
  const el=document.getElementById('rec-list');if(!el)return;
  const L=_rec.st==='ok'?Object.values(_rec.m).filter(r=>r.q).map(r=>({r,q:_rec.q[r.code]||{}})):[];
  const wy=recReasons(el);
  if(_rec.st==='err'){el.innerHTML='<p class="o-lbl" style="padding:8px 0">我的持股與關注理由暫時無法讀取，已存的內容不受影響。<button type="button" class="tx-b" onclick="recWatch()">重新讀取</button></p>';return;}
  if(!L.length){el.innerHTML=wy;return;}
  const s=recSum(L),was=el.querySelector('.rec-h'),open=!!(was&&was.open),d1=s.ds[s.ds.length-1]||'',old=s.ds.length>1;
  L.sort((a,b)=>((recPL(b.r,b.q.price)||{mv:-1}).mv)-((recPL(a.r,a.q.price)||{mv:-1}).mv));
  el.innerHTML=`<details class="rec-l rec-h"${open?' open':''}><summary><span>我的持股 ${L.length} 檔</span><b class="${v3Cls(s.pl)}">${s.pl==null?'—':recM(recAmt(s.pl))+' 元'+recPc(s.pc)}</b><small>${d1?escH(recMd(d1))+' 價格':''}</small></summary>
    <div class="rec-s"><table class="tbl"><thead><tr><th>股票</th><th class="r">現價</th><th class="r rec-w">股數</th><th class="r rec-w">平均成本</th><th class="r rec-w">市值</th><th class="r">未實現損益</th></tr></thead><tbody>${L.map(({r,q})=>{const x=recPL(r,q.price);
      return `<tr><td><button type="button" class="rec-a" onclick="goToInstrument('${jsA(r.code)}')"><b>${escH(q.name||r.code)}</b><small>${escH(r.code)}</small><small class="rec-s2">${recM(v3Fmt(r.q,0))} 股，成本 ${recM(v3Fmt(r.p))}</small></button></td><td class="r">${v3Fmt(q.price)}${q.price&&(q.quote_date!==d1)?`<small>${escH(recMd(q.quote_date)||'日期不明')}</small>`:''}</td><td class="r rec-w">${recM(v3Fmt(r.q,0))}</td><td class="r rec-w">${recM(v3Fmt(r.p))}</td><td class="r rec-w">${x?recM(v3Fmt(x.mv,0)):'—'}</td><td class="r rec-pl ${x?v3Cls(x.pl):''}">${x?recM(recAmt(x.pl))+`<small>${recPc(x.pc).slice(1,-1)}</small>`:'—'}</td></tr>`;}).join('')}</tbody></table></div>${recMixHtml(L)}
    <p class="rec-f"><button type="button" class="tx-b" onclick="UiPrefs.setAmt(recHid()?'show':'hide')">${recHid()?'顯示金額':'遮住金額'}</button></p>
    <p class="rec-f">未含手續費、交易稅與股利。${s.miss?`有 ${s.miss} 檔${_rec.qf?'暫時無法讀取價格':'沒有價格'}，未計入合計。`:''}${old?'部分股票的價格日期較舊，已標在價格下方。':''}要修改請點進個股頁。只有你登入後看得到。</p></details>`+wy;
}
/* 自選股頁：我的關注理由（收合，新的在前） */
function recReasons(el){
  const L=_rec.st==='ok'?Object.values(_rec.m).flatMap(r=>(r.why||[]).map((w,i)=>({c:r.code,w,i}))).sort((a,b)=>a.w.d<b.w.d?1:a.w.d>b.w.d?-1:0):[];
  if(!L.length)return '';
  const o=el.querySelector('.rec-v'),y=x7Today().slice(0,4),n=new Set(L.map(x=>x.c)).size;
  return `<details class="rec-l rec-v"${o&&o.open?' open':''}><summary><span>我的關注理由 ${L.length} 則</span><small>${n} 檔</small></summary><ul class="rec-wl">${L.map(({c,w,i})=>`<li><div><time>${escH(recYmd(w.d,y))}</time><button type="button" class="rec-a" onclick="goToInstrument('${jsA(c)}')"><b>${escH((_rec.q[c]||{}).name||c)}</b> <small>${escH(c)}</small></button><p>${escH(w.t)}</p><small>${recWhy(c,i)}</small></div></li>`).join('')}</ul>
    <p class="rec-f">價格是交易所公布的收盤，沒有扣除股利。只有你登入後看得到。</p></details>`;
}
function recWatch(){loadMe().then(()=>{recList();return recLoad(true);}).then(recList);}      /* 重新整理時身分比畫面晚到，等它回來再讀 */
function recClear(){_rec={st:'',m:{},q:{},qf:false,w:{},wf:false};['rec-box','rec-list'].forEach(i=>{const e=document.getElementById(i);if(e)e.innerHTML='';});recClose(1);}
