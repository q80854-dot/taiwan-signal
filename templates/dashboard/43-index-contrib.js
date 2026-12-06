/* ===== 2026-12-06 站主：權值股監控（個股對加權指數的貢獻點數）＋逐筆完整性驗證，全部官方資料 =====
   資料：/api/market/index-contrib（index_contrib.py；證交所 STOCK_DAY_ALL、MI_INDEX、上市公司基本資料）。
   點數是依官方資料計算的估算值（證交所未公布逐檔貢獻），所以卡片一定同時顯示「個股加總 vs 官方指數漲跌點數」的對帳結果；
   對帳失敗時不顯示點數，只顯示權重與漲跌幅。 */
var _ic={d:null,tab:'w',q:'',n:50,err:null,t:0,busy:0};
const icS=(v,d=2)=>{if(v==null||v==='')return '—';const n=Number(v);if(!isFinite(n))return '—';return (n>0?'+':n<0?'−':'')+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});};
const icMD=s=>s?String(s).slice(5).replace('-','/'):'—';
async function icLoad(force){
  if(_ic.busy)return;
  if(!force&&_ic.d&&Date.now()-_ic.t<5*60e3){icDraw();return;}
  _ic.busy=1;
  const ac=window.AbortController?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),25e3):0;
  try{const r=await fetch('/api/market/index-contrib',{cache:'no-store',signal:ac?ac.signal:undefined});let j=null;try{j=await r.json();}catch(e){}
    if(j&&j.ok){_ic.d=j;_ic.err=null;_ic.t=Date.now();}else _ic.err=(j&&j.error)||`暫時取不到（HTTP ${r.status}）`;}
  catch(e){_ic.err=e&&e.name==='AbortError'?'官方資料回應太慢，稍後會自動重試':'暫時連不上伺服器，稍後會自動重試';}
  finally{if(tm)clearTimeout(tm);_ic.busy=0;}
  icDraw();
}
function icTab(t){_ic.tab=t;_ic.n=50;document.querySelectorAll('#ic-tabs .tab').forEach(b=>{const on=b.dataset.t===t;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');});icDraw();}
function icSearch(v){_ic.q=String(v||'').trim();_ic.n=50;icDrawList();}
function icMore(){_ic.n+=100;icDrawList();}
/* 同一畫面正負都有 → 以中線分左右；只有單一方向 → 用整條寬度，小數值也看得出差別 */
let _icMixed=true;
function icBar(p,w,show){
  if(!show||!isFinite(p)||p===0)return '<span class="ic-bar" aria-hidden="true"></span>';
  const c=p>0?'var(--o-cu)':'var(--o-cd)';
  if(!_icMixed)return `<span class="ic-bar one" aria-hidden="true"><i style="width:${w};background:${c}"></i></span>`;
  return `<span class="ic-bar" aria-hidden="true"><span class="l">${p<0?`<i style="width:${w};background:${c}"></i>`:''}</span><span>${p>0?`<i style="width:${w};background:${c}"></i>`:''}</span></span>`;
}
const icMix=a=>{const v=a.map(Number).filter(isFinite);_icMixed=v.some(x=>x>0)&&v.some(x=>x<0);};
function icRow(r,mx,showPts){
  const p=+r.points,w=mx>0&&isFinite(p)?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%';
  const code=jsA(r.code);
  return `<div class="ic-r" role="button" tabindex="0" onclick="goToInstrument('${code}')" onkeydown="if(event.key==='Enter')goToInstrument('${code}')" aria-label="${v4oE(r.name)} ${v4oE(r.code)}，權重 ${v3Fmt(r.weight,2)}%，漲跌 ${icS(r.pct)}%${showPts?'，貢獻 '+icS(r.points)+' 點':''}">
    <span class="ic-rk">${r.rank!=null?v4oE(r.rank):''}</span>
    <span class="ic-nm"><b>${v4oE(r.name)} <em>${v4oE(r.code)}</em>${r.check==='warn'?'<i class="ic-wn" title="'+v4oE((r.notes||[]).join('；'))+'">注意</i>':''}</b><small>權重 ${v3Fmt(r.weight,2)}% · <span class="${v3Cls(r.pct)}">${icS(r.pct)}%</span>${r.sector?' · '+v4oE(r.sector):''}</small></span>
    ${icBar(p,w,showPts)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
function icSecRow(x,mx,showPts){
  const p=+x.points,w=mx>0&&isFinite(p)?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%';
  return `<div class="ic-r ic-sec"><span class="ic-rk"></span><span class="ic-nm"><b>${v4oE(x.sector)}</b><small>${v4oE(x.n)} 檔 · 合計權重 ${v3Fmt(x.weight,2)}%</small></span>
    ${icBar(p,w,showPts)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
function icDrawList(){
  const el=document.getElementById('ic-list');const d=_ic.d;if(!el||!d)return;
  const ok=d.check&&d.check.status!=='fail';
  let rows=[],note='';
  if(_ic.tab==='w'){rows=d.top_weight||[];note=`依前一日市值權重排序的前 ${rows.length} 檔，合計權重 ${v3Fmt((d.summary||{}).top_weight_sum,2)}%、合計貢獻 ${ok?icS((d.summary||{}).top_points_sum)+' 點':'—'}。`;}
  else if(_ic.tab==='up'){rows=d.gainers||[];note='今天把指數往上拉最多的個股（貢獻點數由大到小）。';}
  else if(_ic.tab==='dn'){rows=d.losers||[];note='今天把指數往下拉最多的個股（貢獻點數由大到小）。';}
  else if(_ic.tab==='sec'){
    const s=(d.sectors||[]).slice().sort((a,b)=>a.points-b.points);icMix(s.map(x=>x.points));const mx=Math.max(1e-9,...s.map(x=>Math.abs(x.points)));
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">各產業所有上市普通股的貢獻點數加總（產業依證交所公司基本資料的產業別）。</div>`+
      s.map(x=>icSecRow(x,mx,ok)).join('');
    return;}
  else{
    const q=_ic.q.toLowerCase();
    const all=(d.all||[]).map((a,i)=>({code:a[0],name:a[1],weight:a[2],pct:a[3],points:a[4],check:a[5]?'warn':'ok',rank:i+1}))
      .filter(r=>!q||String(r.code).includes(q)||String(r.name).toLowerCase().includes(q));
    icMix(all.slice(0,_ic.n).map(r=>r.points));const mx=Math.max(1e-9,...all.slice(0,_ic.n).map(r=>Math.abs(r.points)));
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">全部 ${v4oE((d.all||[]).length)} 檔上市普通股，依權重排序${q?`；符合「${v4oE(_ic.q)}」${all.length} 檔`:''}。</div>`+
      (all.length?all.slice(0,_ic.n).map(r=>icRow(r,mx,ok)).join(''):'<div class="o-lbl" style="padding:12px 6px">找不到符合的個股</div>')+
      (all.length>_ic.n?`<button class="ic-more" onclick="icMore()">再顯示 ${Math.min(100,all.length-_ic.n)} 檔（還有 ${all.length-_ic.n} 檔）</button>`:'');
    return;}
  icMix(rows.map(r=>r.points));const mx=Math.max(1e-9,...rows.map(r=>Math.abs(r.points)));
  el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">${note}</div>`+(rows.length?rows.map(r=>icRow(r,mx,ok)).join(''):'<div class="o-lbl" style="padding:12px 6px">今天沒有這類個股</div>');
}
function icDraw(){
  const el=document.getElementById('ic-b'),mt=document.getElementById('ic-mt');if(!el)return;
  const d=_ic.d;
  if(!d){el.innerHTML=_ic.err?`<div class="o-lbl" style="padding:8px 0">${v4oE(_ic.err)}</div>`:'<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';return;}
  const c=d.check||{},ix=d.index||{},sm=d.summary||{},ok=c.status!=='fail';
  if(mt)mt.textContent=`${icMD(d.date)} 收盤 · 依證交所官方資料計算`;
  const st={pass:['ok','✓','對帳通過'],warn:['wn','!','差距偏大'],fail:['bad','✕','對帳失敗']}[c.status]||['wn','!','未對帳'];
  const src=(d.sources||[]).map(s=>`<li>${v4oE(s.name)}${s.date?'（資料日 '+v4oE(s.date)+'）':s.fetched_at?'（取得於 '+v4oE(new Date(s.fetched_at*1000+8*3600e3).toISOString().slice(0,16).replace('T',' '))+'）':''}</li>`).join('');
  const exl=(d.excluded_list||[]).map(x=>`<li><b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE(x.reason)}</li>`).join('');
  const wnl=(d.warn_list||[]).map(x=>`<li><b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE((x.notes||[]).join('；'))}</li>`).join('');
  el.innerHTML=`
    ${d.stale?`<div class="ic-note">最新一次計算失敗（${v4oE(d.stale_reason||'官方資料暫時取不到')}），以下是上一次成功的結果（${icMD(d.date)}）。</div>`:''}
    ${d.behind?`<div class="ic-note">證交所尚未公布最新交易日的收盤資料，以下是 ${icMD(d.date)} 的結果；官方公布後會自動更新。</div>`:''}
    <div class="ic-sum o-inset">
      <div class="o-stat">加權指數（官方）<b>${v3Fmt(ix.close,2)}</b><span class="${v3Cls(ix.change)}">${icS(ix.change)} 點（${icS(ix.change_pct)}%）</span></div>
      <div class="o-stat">上漲股合計貢獻<b class="up">${ok?icS(sm.up_points):'—'} 點</b><span>${v4oE(sm.up_n)} 檔</span></div>
      <div class="o-stat">下跌股合計貢獻<b class="down">${ok?icS(sm.down_points):'—'} 點</b><span>${v4oE(sm.down_n)} 檔</span></div>
      <div class="o-stat">前 ${v4oE((d.top_weight||[]).length)} 大權值股<b class="${ok?v3Cls(sm.top_points_sum):''}">${ok?icS(sm.top_points_sum):'—'} 點</b><span>合計權重 ${v3Fmt(sm.top_weight_sum,2)}%</span></div>
    </div>
    <details class="ic-ck ${st[0]}">
      <summary><span class="ic-bd">${st[1]} ${st[2]}</span><span class="ic-ckt">個股貢獻加總 <b>${icS(c.sum_points)}</b> 點，證交所公布 <b>${icS(c.official_points)}</b> 點，差 ${v3Fmt(Math.abs(c.resid),2)} 點${c.resid_pct!=null?'（'+v3Fmt(c.resid_pct,2)+'%）':''}；納入 ${v4oE(c.included)} 檔、排除 ${v4oE(c.excluded)} 檔、注意 ${v4oE(c.warned)} 檔；權重合計 ${v3Fmt(c.weight_sum,2)}%</span><span class="ic-more-lk">檢核明細</span></summary>
      <div class="ic-ckb">
        ${c.status==='fail'?'<p><b>對帳差距超過容許範圍，點數可能不準，所以這次不顯示貢獻點數</b>（權重與漲跌幅仍是官方資料）。</p>':''}
        <p>${v4oE(d.method||'')}</p>
        <p class="o-lbl">檢核規則</p><ul>${(c.rules||[]).map(x=>`<li>${v4oE(x)}</li>`).join('')}<li>容許差距：±${v3Fmt(c.tolerance,2)} 點</li></ul>
        <p class="o-lbl">資料來源（臺灣證券交易所）</p><ul>${src}</ul>
        ${exl?`<p class="o-lbl">排除的個股（${v4oE(c.excluded)} 檔）</p><ul>${exl}</ul>`:''}
        ${wnl?`<p class="o-lbl">標示注意的個股</p><ul>${wnl}</ul>`:''}
      </div>
    </details>
    <div class="ic-tabs-row"><div class="o-tabs" id="ic-tabs" role="tablist" aria-label="檢視方式">${[['w','權值前 30'],['up','拉抬最多'],['dn','拖累最多'],['sec','產業'],['all','全部']].map(([k,t])=>`<button class="tab${_ic.tab===k?' on':''}" data-t="${k}" role="tab" aria-selected="${_ic.tab===k}" onclick="icTab('${k}')">${t}</button>`).join('')}</div>
      ${_ic.tab==='all'?`<input class="ic-q" type="search" placeholder="搜尋代號或名稱" aria-label="搜尋代號或名稱" value="${v4oE(_ic.q)}" oninput="icSearch(this.value)">`:''}</div>
    <div id="ic-list"></div>`;
  icDrawList();
}
