/* ===== 2026-12-27 我的紀錄：每檔股票的筆記，與選填的股數、平均成本（/api/my/records，只存取自己的）。
   未實現損益＝（現價−平均成本）×股數，不含手續費、交易稅、股利；現價標資料日期，沒有現價就不算、也不計入合計。
   讀不到既有紀錄時不開放編輯，避免用空白蓋掉。 */
var _rec={st:'',m:{},q:{},qf:false};
function recLoad(force){
  if(!(_me&&_me.user))return Promise.resolve(false);
  if(_rec.p)return _rec.p;
  if(_rec.st==='ok'&&!force)return Promise.resolve(true);
  const g=_sessGen;
  const p=fetch('/api/my/records',{cache:'no-store'}).then(async r=>{if(!r.ok)throw 0;const j=await r.json();if(g!==_sessGen)return false;
    _rec.m={};(j.items||[]).forEach(x=>{_rec.m[x.code]=x;});_rec.q=j.quotes||{};_rec.qf=!!j.quotes_failed;_rec.st='ok';return true;})
    .catch(()=>{if(g===_sessGen&&_rec.st!=='ok')_rec.st='err';return false;}).then(v=>{if(_rec.p===p)_rec.p=null;return v;});
  _rec.p=p;return p;
}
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

/* 個股頁：有紀錄才出現的一張卡 */
function recBox(){
  const el=document.getElementById('rec-box');if(!el)return;
  const c=el.dataset.code,r=_rec.m[c];
  if(_rec.st!=='ok'||!r||!(r.note||r.q)){el.innerHTML='';return;}
  const px=el.dataset.px===''?null:+el.dataset.px,x=recPL(r,px),d=recMd(el.dataset.d);
  el.innerHTML=`<section class="o-card rec-c" aria-label="我的紀錄"><div class="o-ch"><h2>我的紀錄</h2><button type="button" class="btn sm" onclick="recOpen('${jsA(c)}')">編輯</button></div><div class="o-cb">
    ${r.q?`<div class="rec-k"><div class="o-stat">股數<b>${v3Fmt(r.q,0)}</b></div><div class="o-stat">平均成本<b>${v3Fmt(r.p)}</b></div><div class="o-stat">市值${d?`<small>（${escH(d)}）</small>`:''}<b>${x?v3Fmt(x.mv,0):'—'}</b></div><div class="o-stat">未實現損益<b class="${x?v3Cls(x.pl):''}">${x?recAmt(x.pl)+recPc(x.pc):'—'}</b></div></div>`:''}
    ${r.note?`<p class="rec-n">${escH(r.note)}</p>`:''}
    <small class="rec-f">${r.q?'損益未含手續費、交易稅與股利。':''}只有你登入後看得到。</small></div></section>`;
}
function recMount(info){
  const el=document.getElementById('rec-box');if(!el)return;
  el.dataset.code=info.code;el.dataset.px=info.close>0?info.close:'';el.dataset.d=info.quote_date||'';el.dataset.n=info.name||'';
  recBox();recLoad().then(ok=>{if(ok)recBox();});
}

/* 編輯視窗 */
async function recOpen(code){
  if(!(_me&&_me.user)){toast('請先用 Google 登入，才能寫筆記');return;}
  const g=_sessGen;
  if(!await recLoad(_rec.st!=='ok')&&_rec.st!=='ok'){if(g===_sessGen)toast('暫時讀不到你原本的紀錄，為了不蓋掉它，請稍後再試');return;}
  if(g!==_sessGen)return;
  const m=document.getElementById('rec-modal'),r=_rec.m[code]||{},b=document.getElementById('rec-box'),n=(b&&b.dataset.code===code&&b.dataset.n)||(_rec.q[code]||{}).name||'';
  m.dataset.code=code;m.dataset.rev=r.rev||0;
  setEl('rec-t',`我的紀錄：${n?n+'（'+code+'）':code}`);
  document.getElementById('rec-note').value=r.note||'';document.getElementById('rec-q').value=r.q||'';document.getElementById('rec-p').value=r.p||'';
  recMsg('');recCnt();m.hidden=false;document.getElementById('rec-note').focus();
}
function recMsg(t){const e=document.getElementById('rec-msg');e.textContent=t;e.hidden=!t;}
function recCnt(){setEl('rec-cnt',document.getElementById('rec-note').value.length+'／1000');}
function recClose(){const m=document.getElementById('rec-modal');m.hidden=true;m.dataset.code='';['rec-note','rec-q','rec-p'].forEach(i=>{document.getElementById(i).value='';});}
async function recSave(clear){
  const m=document.getElementById('rec-modal'),b=document.getElementById('rec-ok'),code=m.dataset.code;if(!code||b.disabled)return;
  const V=i=>document.getElementById(i).value.trim(),q=clear?'':V('rec-q'),p=clear?'':V('rec-p');
  if(q&&!/^\d+$/.test(q)){recMsg('股數要是整數（1 張是 1000 股）');return;}
  if(!q!==!p){recMsg('股數和平均成本要一起填');return;}
  const g=_sessGen;b.disabled=true;recMsg('');
  try{
    const r=await fetch('/api/my/records',{method:'PUT',headers:TS_H,body:JSON.stringify({code,rev:+m.dataset.rev,note:clear?'':V('rec-note'),q:q?+q:null,p:p?+p:null})});
    const j=await r.json().catch(()=>({}));if(g!==_sessGen)return;
    if(r.status===409&&j.item){m.dataset.rev=j.item.rev;_rec.m[code]=j.item;recBox();recMsg('另一台裝置剛改過這檔。再按一次會用這裡的內容取代；按「取消」就保留另一台的。');return;}
    if(!r.ok){recMsg(j.error||'沒有存成功，請稍後再試');return;}
    _rec.m[code]=j.item;recClose();recBox();toast(clear?'已清除這檔的紀錄':'已儲存');
    if(j.item.q&&!_rec.q[code]||window._curPage==='watchlist')recLoad(true).then(recList);
  }catch(e){if(g===_sessGen)recMsg('連不上伺服器，沒有存成功，請再試一次');}
  finally{b.disabled=false;}
}

/* 自選股頁：我的持股（收合的一行摘要，點開看每一檔） */
function recList(){
  const el=document.getElementById('rec-list');if(!el)return;
  const L=_rec.st==='ok'?Object.values(_rec.m).filter(r=>r.q).map(r=>({r,q:_rec.q[r.code]||{}})):[];
  if(!L.length){el.innerHTML='';return;}
  const s=recSum(L),was=el.querySelector('details'),open=!!(was&&was.open),d1=s.ds[s.ds.length-1]||'',old=s.ds.length>1;
  L.sort((a,b)=>((recPL(b.r,b.q.price)||{mv:-1}).mv)-((recPL(a.r,a.q.price)||{mv:-1}).mv));
  el.innerHTML=`<details class="o-card rec-l"${open?' open':''}><summary><span>我的持股 ${L.length} 檔</span><b class="${v3Cls(s.pl)}">${s.pl==null?'—':recAmt(s.pl)+' 元'+recPc(s.pc)}</b><small>${d1?escH(recMd(d1))+' 價格':''}</small></summary>
    <div class="rec-s"><table class="tbl"><thead><tr><th>股票</th><th class="r">現價</th><th class="r rec-w">股數</th><th class="r rec-w">平均成本</th><th class="r rec-w">市值</th><th class="r">未實現損益</th></tr></thead><tbody>${L.map(({r,q})=>{const x=recPL(r,q.price);
      return `<tr><td><button type="button" class="rec-a" onclick="goToInstrument('${jsA(r.code)}')"><b>${escH(q.name||r.code)}</b><small>${escH(r.code)}</small><small class="rec-s2">${v3Fmt(r.q,0)} 股・成本 ${v3Fmt(r.p)}</small></button></td><td class="r">${v3Fmt(q.price)}${q.price&&(q.quote_date!==d1)?`<small>${escH(recMd(q.quote_date)||'日期不明')}</small>`:''}</td><td class="r rec-w">${v3Fmt(r.q,0)}</td><td class="r rec-w">${v3Fmt(r.p)}</td><td class="r rec-w">${x?v3Fmt(x.mv,0):'—'}</td><td class="r rec-pl ${x?v3Cls(x.pl):''}">${x?recAmt(x.pl)+`<small>${recPc(x.pc).slice(1,-1)}</small>`:'—'}</td></tr>`;}).join('')}</tbody></table></div>
    <p class="rec-f">未含手續費、交易稅與股利。${s.miss?`有 ${s.miss} 檔${_rec.qf?'暫時讀不到價格':'沒有價格'}，未計入合計。`:''}${old?'部分股票的價格日期較舊，已標在價格下方。':''}要修改請點進個股頁。只有你登入後看得到。</p></details>`;
}
function recWatch(){recList();recLoad(true).then(ok=>{if(ok)recList();});}
function recClear(){_rec={st:'',m:{},q:{},qf:false};['rec-box','rec-list'].forEach(i=>{const e=document.getElementById(i);if(e)e.innerHTML='';});recClose();}
