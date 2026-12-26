/* ===== 2026-12-06 站主：權值股監控（個股對加權指數的貢獻點數）＋逐筆完整性驗證，全部官方資料 =====
   資料：/api/market/index-contrib（index_contrib.py；證交所 STOCK_DAY_ALL、MI_INDEX、TWT84U、TWT49U、TWT85U、上市公司基本資料，
   依證交所《發行量加權股價指數編製要點》判定成分股與基準價）。
   點數是依官方資料計算的估算值（證交所未公布逐檔貢獻），所以卡片一定同時顯示「個股加總 vs 官方指數漲跌點數」的對帳結果；
   對帳未通過時後端不給點數（null），這裡只顯示權重與漲跌幅，也不提供依點數排序的分頁。 */
var _ic={d:null,tab:'w',q:'',n:50,err:null,t:0,busy:0,again:0,retry:0,open:false,at:null};
/* 2026-12-06：極小的非零值四捨五入後是 0，改顯示「+<0.01」「−<0.01」，不再出現「−0.00」 */
const icS=(v,d=2)=>{if(v==null||v==='')return '—';const n=Number(v);if(!isFinite(n))return '—';const u=Math.pow(10,-d);if(n!==0&&Math.abs(n)<u/2)return (n>0?'+':'−')+'<'+u.toFixed(d);return (n>0?'+':n<0?'−':'')+Math.abs(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});};
const icN=v=>(v==null||v==='')?null:(isFinite(+v)?+v:null);
const icMD=s=>v4oE(s&&/^\d{4}-\d{2}-\d{2}$/.test(String(s))?String(s).slice(5).replace('-','/'):'—');
const icHM=t=>{const n=Number(t);if(!isFinite(n)||n<=0)return '—';const d=new Date(n*1000+8*3600e3).toISOString();return d.slice(5,10).replace('-','/')+' '+d.slice(11,16);};
const icPtsOk=d=>!!(d&&d.points_ok===true&&d.check&&(d.check.status==='pass'||d.check.status==='warn'));
async function icLoad(force){
  if(_ic.busy){if(force)_ic.again=1;return;}
  if(!force&&_ic.d&&Date.now()-_ic.t<270e3){return;}
  _ic.busy=1;
  const ac=window.AbortController?new AbortController():null,tm=ac?setTimeout(()=>ac.abort(),30e3):0;
  let changed=false;
  try{const r=await fetch('/api/market/index-contrib',{cache:'no-store',signal:ac?ac.signal:undefined});let j=null;try{j=await r.json();}catch(e){}
    if(j&&j.ok){changed=!_ic.d||_ic.d.computed_at!==j.computed_at||_ic.d.stale!==j.stale||_ic.d.date!==j.date||!!_ic.err;_ic.d=j;_ic.err=null;_ic.t=Date.now();_ic.retry=0;}
    else{_ic.err=(j&&j.error&&!_ic.d)?String(j.error):`暫時取不到（HTTP ${r.status}）`;_ic.computing=!!(j&&j.computing);changed=true;}}
  catch(e){_ic.err=e&&e.name==='AbortError'?'官方資料回應太慢':'暫時連不上伺服器';_ic.computing=false;changed=true;}
  finally{if(tm)clearTimeout(tm);_ic.busy=0;}
  if(!_ic.d&&_ic.err&&_ic.retry<12){_ic.retry++;setTimeout(()=>icLoad(true),10e3);}   /* 冷啟動時後端在背景計算，稍後自動重試 */
  if(changed)icDraw();
  if(_ic.again){_ic.again=0;icLoad(true);}
}
const IC_TABS=[['w','權值前 30',0],['up','拉抬最多',1],['dn','拖累最多',1],['sec','產業',0],['all','全部',0]];
function icTabsAvail(){const ok=icPtsOk(_ic.d);return IC_TABS.filter(t=>ok||!t[2]);}
function icTab(t,focus){
  if(!icTabsAvail().some(x=>x[0]===t))t='w';
  _ic.tab=t;_ic.n=50;
  document.querySelectorAll('#ic-tabs .tab').forEach(b=>{const on=b.dataset.t===t;b.classList.toggle('on',on);b.setAttribute('aria-selected',on?'true':'false');b.tabIndex=on?0:-1;if(on&&focus)b.focus();});
  const q=document.getElementById('ic-q');if(q)q.hidden=t!=='all';
  icDrawList();
}
function icTabKey(e){
  const ts=icTabsAvail().map(x=>x[0]);let i=ts.indexOf(_ic.tab);
  if(e.key==='ArrowRight'||e.key==='ArrowLeft'){i=(i+(e.key==='ArrowRight'?1:-1)+ts.length)%ts.length;}
  else if(e.key==='Home')i=0;else if(e.key==='End')i=ts.length-1;else return;
  e.preventDefault();icTab(ts[i],true);
}
function icSearch(v){_ic.q=String(v||'').trim();_ic.n=50;icDrawList();}
function icMore(){_ic.n+=100;icDrawList();const b=document.querySelector('#ic-list .ic-more');if(b)b.focus();}
const icKey=(e,code)=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();goToInstrument(code);}};
/* 同一畫面正負都有 → 以中線分左右；只有單一方向 → 用整條寬度，小數值也看得出差別 */
let _icMixed=true;
function icBar(p,w,show,cut){
  if(!show||p==null||!isFinite(p)||p===0)return '<span class="ic-bar" aria-hidden="true"></span>';
  const c=p>0?'var(--o-cu)':'var(--o-cd)',k=cut?' class="cut"':'';
  if(!_icMixed)return `<span class="ic-bar one${p<0?' neg':''}" aria-hidden="true"><i${k} style="width:${w};background-color:${c}"></i></span>`;
  return `<span class="ic-bar" aria-hidden="true"><span class="l">${p<0?`<i${k} style="width:${w};background-color:${c}"></i>`:''}</span><span>${p>0?`<i${k} style="width:${w};background-color:${c}"></i>`:''}</span></span>`;
}
const icMix=a=>{const v=a.map(icN).filter(x=>x!=null);_icMixed=v.some(x=>x>0)&&v.some(x=>x<0);};
/* 2026-12-06（版面驗證）：台積電一檔常比第二名大好幾倍，線性比例會讓其他列只剩細線。
   最大值超過第二名 2 倍時，比例尺改用第二名（×1.15），超過比例尺的條畫滿並加斜線表示「已截斷」，數字照實顯示 */
let _icCut=0;
const icMax=a=>{const v=a.map(icN).filter(x=>x!=null).map(Math.abs).sort((x,y)=>y-x);_icCut=0;if(!v.length)return 1e-9;if(v.length>1&&v[1]>0&&v[0]>2*v[1]){_icCut=v[1]*1.15;return _icCut;}return Math.max(1e-9,v[0]);};
const icCutNote=()=>_icCut?'；條長以本頁第二大的值為比例，特別長的以斜線標示截斷，點數照實顯示':'';
function icRow(r,mx,showPts){
  const p=showPts?icN(r.points):null,w=mx>0&&p!=null?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%',cut=p!=null&&Math.abs(p)>mx;
  return `<div class="ic-r" role="button" tabindex="0" onclick="goToInstrument('${jsA(v4oE(r.code))}')" onkeydown="icKey(event,'${jsA(v4oE(r.code))}')" aria-label="${v4oE(r.name)} ${v4oE(r.code)}，權重 ${v3Fmt(r.weight,2)}%，漲跌 ${icS(r.pct)}%${showPts?'，貢獻 '+icS(p)+' 點':''}${r.check==='warn'?'，有注意事項':''}">
    <span class="ic-rk"${r.rank!=null?` title="權重排名第 ${v4oE(r.rank)}"`:''}>${r.rank!=null?v4oE(r.rank):''}</span>
    <span class="ic-nm"><b>${v4oE(r.name)} <em>${v4oE(r.code)}</em>${r.check==='warn'?'<i class="ic-wn" title="'+v4oE((r.notes||[]).join('；'))+'">注意</i>':''}</b><small>權重 ${v3Fmt(r.weight,2)}% · <span class="${v3Cls(r.pct)}">${icS(r.pct)}%</span>${r.sector?' · '+v4oE(r.sector):''}</small></span>
    ${icBar(p,w,showPts,cut)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
function icSecRow(x,mx,showPts){
  const p=showPts?icN(x.points):null,w=mx>0&&p!=null?Math.min(100,Math.abs(p)/mx*100).toFixed(1)+'%':'0%',cut=p!=null&&Math.abs(p)>mx;
  return `<div class="ic-r ic-sec"><span class="ic-rk"></span><span class="ic-nm"><b>${v4oE(x.sector)}</b><small>${v4oE(x.n)} 檔 · 合計權重 ${v3Fmt(x.weight,2)}%</small></span>
    ${icBar(p,w,showPts,cut)}
    <span class="ic-pt ${showPts?v3Cls(p):''}">${showPts?icS(p):'—'}<small>點</small></span></div>`;
}
function icDrawList(){
  const el=document.getElementById('ic-list');const d=_ic.d;if(!el||!d)return;
  const ok=icPtsOk(d);
  let rows=[],note='';
  if(_ic.tab==='w'){rows=d.top_weight||[];note=`依前一日市值權重排序的前 ${rows.length} 檔，合計權重 ${v3Fmt((d.summary||{}).top_weight_sum,2)}%、合計貢獻 ${ok?icS((d.summary||{}).top_points_sum)+' 點':'—'}。`;}
  else if(_ic.tab==='up'){rows=d.gainers||[];note='本交易日把指數往上拉最多的個股（貢獻點數由大到小；左側數字是權重排名）';}
  else if(_ic.tab==='dn'){rows=d.losers||[];note='本交易日把指數往下拉最多的個股（貢獻點數由大到小；左側數字是權重排名）';}
  else if(_ic.tab==='sec'){
    const s=(d.sectors||[]).slice().sort((a,b)=>ok?(icN(a.points)??0)-(icN(b.points)??0):(b.weight-a.weight));
    icMix(ok?s.map(x=>x.points):[]);const mx=icMax(ok?s.map(x=>x.points):[]);
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">各產業所有成分股的貢獻點數加總（產業依證交所公司基本資料的產業別）${ok?'':'；這次對帳未通過，依合計權重排序、不顯示點數'}${icCutNote()}。</div>`+
      s.map(x=>icSecRow(x,mx,ok)).join('');
    return;}
  else{
    const q=_ic.q.toLowerCase();
    const all=(d.all||[]).map((a,i)=>({code:a[0],name:a[1],weight:a[2],pct:a[3],points:a[4],check:a[5]?'warn':'ok',rank:i+1}))
      .filter(r=>!q||String(r.code).includes(q)||String(r.name).toLowerCase().includes(q));
    const vis=all.slice(0,_ic.n);icMix(ok?vis.map(r=>r.points):[]);const mx=icMax(ok?vis.map(r=>r.points):[]);
    el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px" aria-live="polite">全部 ${v4oE((d.all||[]).length)} 檔成分股，依權重排序${q?`；符合「${v4oE(_ic.q)}」${all.length} 檔`:''}${icCutNote()}。</div>`+
      (all.length?vis.map(r=>icRow(r,mx,ok)).join(''):'<div class="o-lbl" style="padding:12px 6px">找不到符合的個股</div>')+
      (all.length>_ic.n?`<button type="button" class="ic-more" onclick="icMore()">再顯示 ${Math.min(100,all.length-_ic.n)} 檔（還有 ${all.length-_ic.n} 檔）</button>`:'');
    return;}
  /* 各頁以本頁數值定比例（大跌日拉抬頁若與拖累頁共用比例，條會全部只剩細線） */
  const cut=!_ic.full&&rows.length>5&&matchMedia('(max-width:640px)').matches;   /* 12/26 UX-3：手機先看前 5 檔 */
  icMix(ok?rows.map(r=>r.points):[]);const mx=icMax(ok?rows.map(r=>r.points):[]);
  if(_ic.tab!=='w')note=note.replace(/）$/,'');
  el.innerHTML=`<div class="o-lbl" style="margin-bottom:6px">${_ic.tab==='w'?note.replace(/。$/,''):note}${icCutNote()}${_ic.tab==='w'?'。':'）。'}</div>`+(rows.length?(cut?rows.slice(0,5):rows).map(r=>icRow(r,mx,ok)).join('')+(cut?`<button type="button" class="ic-more" onclick="_ic.full=true;icDrawList()">顯示全部 ${rows.length} 檔</button>`:''):'<div class="o-lbl" style="padding:12px 6px">本交易日沒有這類個股</div>');
}
function icLi(list,fn){return (list||[]).map(x=>`<li>${fn(x)}</li>`).join('');}
function icDraw(){
  const el=document.getElementById('ic-b'),mt=document.getElementById('ic-mt');if(!el)return;
  const d=_ic.d;
  if(!d){el.innerHTML=_ic.err?`<div class="o-lbl" style="padding:8px 0">${v4oE(_ic.err)}${_ic.retry&&_ic.retry<12?(_ic.computing?'；伺服器正在向證交所取資料計算，稍後自動重試':'；稍後自動重試'):''}</div>`:'<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';return;}
  const ae=document.activeElement,qFocus=ae&&ae.id==='ic-q',qPos=qFocus?ae.selectionStart:null;
  const inEl=ae&&el.contains(ae),fTab=inEl&&ae.closest('#ic-tabs')?ae.dataset.t:null,fSum=inEl&&ae.tagName==='SUMMARY';
  const ck=el.querySelector('details.ic-ck');if(ck)_ic.open=ck.open;
  const c=d.check||{},ix=d.index||{},sm=d.summary||{},ok=icPtsOk(d);
  if(!icTabsAvail().some(t=>t[0]===_ic.tab))_ic.tab='w';
  if(mt)mt.textContent=`${d.date&&/^\d{4}-\d{2}-\d{2}$/.test(d.date)?d.date.slice(5).replace('-','/'):'—'} 收盤 · 依證交所官方資料計算`;
  /* 2026-12-24 P0-5：缺漏資料但加總仍與官方一致時，用中性的溯源說明（缺幾項、展開看是哪些），不寫成像故障的「資料來源不全」 */
  const _gn=(c.gaps||[]).length;
  const st={pass:['ok','✓','對帳通過'],warn:d.warn_reason==='gaps'?['wn','ⓘ',`對帳一致 · 缺 ${_gn||'部分'}${_gn?' 項':''}資料（展開看明細）`]:['wn','!','差距偏大'],fail:['bad','✕','對帳未通過']}[c.status]||['wn','!','未對帳'];
  const nz=v=>v==null?'—':v4oE(v);
  const src=icLi(d.sources,s=>`${v4oE(s.name)}${s.missing?'（這次取不到）':s.date?'（資料日 '+v4oE(s.date)+'）':s.fetched_at?'（取得於 '+v4oE(icHM(s.fetched_at))+'）':s.note?'：'+v4oE(s.note):''}`);
  const exl=icLi(d.excluded_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE(x.reason)}`);
  const nml=icLi(d.nonmember_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE(x.reason)}`);
  const wnl=icLi(d.warn_list,x=>`<b>${v4oE(x.code)} ${v4oE(x.name)}</b>：${v4oE((x.notes||[]).join('；'))}`);
  const lf=d.latest_failed;
  el.innerHTML=`
    ${d.stale?`<div class="ic-note" role="status">${lf?`${icMD(lf.date)} 的計算對帳未通過（${v4oE(((lf.check||{}).problems||[]).join('；')||'個股加總與官方差距過大或資料缺漏過多')}），暫不公布；`:`最新一次計算沒有完成（${v4oE(d.stale_reason||'官方資料暫時取不到')}）；`}以下是上一次通過對帳的結果（${icMD(d.date)}）。</div>`:''}
    ${_ic.err?`<div class="ic-note" role="status">剛才重新整理失敗（${v4oE(_ic.err)}），以下仍是 ${v4oE(icHM(d.computed_at))} 計算的資料。</div>`:''}
    ${d.behind?`<div class="ic-note">證交所還沒公布最新交易日的收盤資料（或今天休市），以下是 ${icMD(d.date)} 的結果；官方公布後會自動更新。</div>`:''}
    <div class="ic-sum o-inset">
      <div class="o-stat">加權指數（官方）<b>${v3Fmt(ix.close,2)}</b><span class="${v3Cls(ix.change)}">${icS(ix.change)} 點（${icS(ix.change_pct)}%）</span></div>
      <div class="o-stat">上漲股合計貢獻<b class="${ok?'up':''}">${ok?icS(sm.up_points):'—'} 點</b><span>${nz(sm.up_n)} 檔</span></div>
      <div class="o-stat">下跌股合計貢獻<b class="${ok?'down':''}">${ok?icS(sm.down_points):'—'} 點</b><span>${nz(sm.down_n)} 檔</span></div>
      <div class="o-stat">前 ${v4oE((d.top_weight||[]).length)} 大權值股<b class="${ok?v3Cls(sm.top_points_sum):''}">${ok?icS(sm.top_points_sum):'—'} 點</b><span>合計權重 ${v3Fmt(sm.top_weight_sum,2)}%</span></div>
    </div>
    <details class="ic-ck ${st[0]}"${_ic.open?' open':''}>
      <summary><span class="ic-bd">${st[1]} ${st[2]}</span><span class="ic-ckt">${ok&&c.sum_points!=null&&c.resid!=null?`個股貢獻加總 <b>${icS(c.sum_points)}</b> 點，證交所公布 <b>${icS(c.official_points)}</b> 點，差 ${v3Fmt(Math.abs(c.resid),2)} 點${c.resid_pct!=null?'（'+v3Fmt(c.resid_pct,2)+'%）':''}`:`證交所公布 <b>${icS(c.official_points)}</b> 點；本站個股加總未通過檢核，不公布`}；成分股 ${v4oE(c.included)} 檔${c.excluded?'、資料缺漏排除 '+v4oE(c.excluded)+' 檔':''}、注意 ${v4oE(c.warned)} 檔</span><span class="ic-more-lk">檢核明細</span></summary>
      <div class="ic-ckb">
        ${!ok?'<p><b>這次對帳未通過或資料缺漏過多，點數可能不準，所以不顯示貢獻點數</b>（權重是本站依官方股價與股數估算；漲跌幅依官方收盤與基準價計算）。</p>':''}
        ${(c.problems||[]).length?`<ul>${icLi(c.problems,v4oE)}</ul>`:''}
        ${(c.gaps||[]).length?`<p class="o-lbl">這次缺少的資料</p><ul>${icLi(c.gaps,v4oE)}</ul>`:''}
        <p>${v4oE(d.method||'')}</p>
        <p class="o-lbl">檢核規則</p><ul>${icLi(c.rules,v4oE)}<li>這次的容許差距：通過 ±${v3Fmt(c.tolerance,2)} 點、偏大 ±${v3Fmt(c.tolerance_warn,2)} 點</li></ul>
        <p class="o-lbl">計算時間</p><p>${v4oE(icHM(d.computed_at))}${d.refreshing?'（背景更新中）':''}；無成交以開盤競價基準計 ${v4oE(c.notrade??'—')} 檔、除權息 ${v4oE(c.events??'—')} 檔</p>
        <p class="o-lbl">資料來源（臺灣證券交易所）</p><ul>${src}</ul>
        ${exl?`<p class="o-lbl">資料缺漏而排除的成分股（${v4oE(c.excluded)} 檔）</p><ul>${exl}</ul>`:''}
        ${nml?`<p class="o-lbl">不屬於加權指數成分股（${v4oE(c.nonmember)} 檔）</p><ul>${nml}</ul>`:''}
        ${wnl?`<p class="o-lbl">標示注意或特別處理的個股</p><ul>${wnl}</ul>`:''}
      </div>
    </details>
    <div class="ic-tabs-row"><div class="o-tabs" id="ic-tabs" role="tablist" aria-label="檢視方式" onkeydown="icTabKey(event)">${icTabsAvail().map(([k,t])=>`<button type="button" class="tab${_ic.tab===k?' on':''}" data-t="${k}" role="tab" aria-controls="ic-list" aria-selected="${_ic.tab===k}" tabindex="${_ic.tab===k?0:-1}" onclick="icTab('${k}')">${t}</button>`).join('')}</div>
      <input class="ic-q" id="ic-q" type="search" placeholder="搜尋代號或名稱" aria-label="搜尋代號或名稱" value="${v4oE(_ic.q)}" oninput="icSearch(this.value)"${_ic.tab==='all'?'':' hidden'}></div>
    <div id="ic-list" role="tabpanel" aria-label="權值股清單"></div>`;
  const dt=el.querySelector('details.ic-ck');if(dt)dt.addEventListener('toggle',()=>{_ic.open=dt.open;});
  icDrawList();
  if(qFocus){const q=document.getElementById('ic-q');if(q){q.focus();try{q.setSelectionRange(qPos,qPos);}catch(e){}}}
  else if(fTab){const b=el.querySelector(`#ic-tabs .tab[data-t="${fTab}"]`)||el.querySelector('#ic-tabs .tab.on');if(b)b.focus();}
  else if(fSum){const sm2=el.querySelector('details.ic-ck>summary');if(sm2)sm2.focus();}
}
