/*lazy:start mkt*/
/* 2026-12-28 公告頁「交易限制」：處置、注意、變更交易、暫停交易、停資停券（/api/market/trade-limits，官方名單）。
   起訖日畫在同一條日期軸上；哪個市場的名單本次未取得就寫出來，不把無法讀取當成沒有。 */
var _tl={d:null,t:0,k:'disposal',own:false,err:false,run:false};
const TL_NO={disposal:'處置：交易所認定交易異常，拉長撮合間隔，並要求先收足款券。',attention:'注意：達到交易所公布的注意標準，只是提醒，交易方式不變。',halt:'暫停交易：目前不能買賣。',altered:'變更交易：買賣前要先收足款券，部分股票改為每隔一段時間才撮合一次。',margin_stop:'停資停券：這段期間不能新增融資買進或融券賣出，多半是除權息或股東會前的例行作業。'};
function tlLoad(force){
  if(_tl.run)return;if(!force&&_tl.d&&Date.now()-_tl.t<12e4){tlDraw();return;}
  const g=_sessGen;_tl.run=true;_tl.err=false;tlDraw();
  rsJson('/api/market/trade-limits').then(d=>{if(g===_sessGen&&d&&Array.isArray(d.groups)){_tl.d=d;_tl.t=Date.now();}else _tl.err=true;}).catch(()=>{_tl.err=true;}).then(()=>{_tl.run=false;if(g===_sessGen)tlDraw();});}
function tlSet(k,v){_tl[k]=v;tlDraw();}
const tlN=s=>Date.parse(s.slice(0,10)+'T00:00:00Z')/864e5,tlMd=s=>s?+s.slice(5,7)+'/'+ +s.slice(8,10):'';
/* 日期軸：頭尾就是這一類裡最早的起日與最晚的迄日（含當天） */
function tlAxis(L,today){const D=L.filter(r=>r.from&&r.to);if(!D.length)return null;
  const a=Math.min(...D.map(r=>tlN(r.from)),tlN(today)),b=Math.max(...D.map(r=>tlN(r.to)),tlN(today))+1,n=b-a,x=v=>(v-a)/n*100;
  return {t:x(tlN(today)+.5),bar:r=>r.from&&r.to?[x(tlN(r.from)),x(tlN(r.to)+1)]:null,lo:new Date(a*864e5).toISOString().slice(0,10),hi:new Date((b-1)*864e5).toISOString().slice(0,10)};}
function tlRow(r,k,A,own){
  const b=A&&A.bar(r),nt=[r.measures,r.every?`約每 ${r.every} 分鐘撮合一次`:'',r.managed?'管理股票':''].filter(Boolean),
    dt=r.from&&r.to?`${tlMd(r.from)}～${tlMd(r.to)}`:r.from?`${tlMd(r.from)} 起`:r.date?`${tlMd(r.date)} 公布`:r.to?`到 ${tlMd(r.to)}`:r.period||'';
  return `<li class="tl-r${b?' ax':''}"><button type="button" class="tl-n" onclick="goToInstrument('${jsA(r.code)}')"><b>${v5E(r.name||r.code)}</b><small>${r.name?v5E(r.code)+' ':''}${r.market==='OTC'?'上櫃':'上市'}${own?'，自選':''}</small></button>
    <div class="tl-w"><p>${v5E(r.reason||(k==='halt'?r.to?'':'官方沒有寫恢復日':k==='altered'?r.every?'':'買賣前先收足款券':'官方名單沒有寫原因'))}${nt.length?`${r.reason?'，':''}<b>${v5E(nt.join('，'))}</b>`:''}</p>${r.detail?`<details><summary>官方公告全文</summary><p>${v5E(String(r.detail).replace(/\s*\* ?/g,'\n').trim())}</p></details>`:''}</div>
    ${b?`<div class="tl-x" aria-hidden="true"><i class="t" style="left:${A.t.toFixed(2)}%"></i><i class="b${r.next?' nx':''}" style="left:${b[0].toFixed(2)}%;width:${(b[1]-b[0]).toFixed(2)}%"></i></div>`:''}<span class="tl-d">${v5E(dt)}${r.next?'<small>還沒開始</small>':''}</span></li>`;}
function tlDraw(){
  const el=document.getElementById('news-limit');if(!el||el.hidden)return;const d=_tl.d;
  if(!d){el.innerHTML=_tl.err?failBox('交易限制名單暫時無法讀取','來源這次沒有回應，不代表沒有股票被限制。','tlLoad(1)'):'<div class="empty">載入中…</div>';return;}
  const G=d.groups,g=G.find(x=>x.key===_tl.k)||G[0],W=new Set((getWatchlist()||[]).map(w=>String(w.code||w.ticker||'').split('.')[0])),L=g.items.filter(r=>!_tl.own||W.has(r.code)),A=tlAxis(L,d.date),nx=g.items.filter(r=>r.next).length;
  const op=new Set([...el.querySelectorAll('details[open]')].map(x=>x.closest('li').querySelector('.tl-n small').textContent));
  el.innerHTML=`<div class="tl-k" role="group" aria-label="限制類型">${G.map(x=>`<button type="button" aria-pressed="${x===g}" onclick="tlSet('k','${x.key}')"><b>${x.fail.length&&!x.items.length?'—':x.items.length}</b><span>${v5E(x.label)}</span></button>`).join('')}</div>
    <div class="tl-h"><p>${v5E(TL_NO[g.key]||'')}</p><label class="tl-o"><input type="checkbox"${_tl.own?' checked':''} onchange="tlSet('own',this.checked)"> 只看自選</label></div>
    ${g.fail.length?`<div class="x6-fail" role="status"><b>${v5E(g.fail.join('、'))}名單本次未取得</b><span>${g.items.length?`下面沿用${g.as_of?` ${v5E(tlMd(g.as_of))} 的`:'上一份'}內容，可能不是最新。`:'不代表沒有。'}</span><button type="button" class="btn sm" onclick="tlLoad(1)">重新讀取</button></div>`:''}
    ${L.length?`${A?`<div class="tl-r ax hd" aria-hidden="true"><span></span><span></span><div class="tl-x"><u>${tlMd(A.lo)}</u><u class="n" style="left:${A.t.toFixed(2)}%">今天</u><u>${tlMd(A.hi)}</u></div><span></span></div>`:''}<ul class="tl-l">${L.map(r=>tlRow(r,g.key,A,W.has(r.code))).join('')}</ul>`:g.fail.length?'':_tl.own?v5Empty('自選股都不在這份名單裡',`這一類目前有 ${g.items.length} 檔。`):v5Empty(`目前沒有${v5E(g.label)}的股票`,`${v5E(ovWd(d.date))}的官方名單是空的。`)}
    <p class="rs-no">名單日期 ${v5E(ovWd(d.date))}${d.stale?'，本次無法讀取新的，沿用這一份':''}。${g.others?`另有 ${g.others} 檔權證或可轉債，沒有列出。`:''}${g.key==='margin_stop'?`只有上市股票：證交所公布預告表，上櫃沒有對應的公開資料。${nx?`其中 ${nx} 檔還沒開始。`:''}`:''}來源：證交所${g.key==='margin_stop'?'':'、櫃買中心'}公開資料。</p>`;
  el.querySelectorAll('li').forEach(li=>{const x=li.querySelector('details');if(x&&op.has(li.querySelector('.tl-n small').textContent))x.open=true;});
  const n=k=>{const x=G.find(y=>y.key===k);return x&&!(x.fail.length&&!x.items.length)?x.items.filter(r=>!r.next).length:null;},P=[['disposal','處置'],['altered','變更交易'],['halt','暫停交易'],['margin_stop','停資停券']].map(([k,l])=>n(k)==null?'':`${l} <b>${n(k)}</b> 檔`).filter(Boolean);
  pgSay('news',P.length?`${ovWd(d.date)}的名單：${P.join('、')}。`:'');
}
/*lazy:end*/
