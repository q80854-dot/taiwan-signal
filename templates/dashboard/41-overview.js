// ===== v3 總覽頁（2026-10-23）：加權指數走勢圖（TWSE 官方每日收盤）＋焦點卡＋自選股＋快速前往＋最新訊號卡 =====
let _v3Hist=null,_v3HistT=0,_v3Rng=12,_v3Brd=null,_v3BrdT=0,_v3State=null;
/* 12/06 前端檢查：null／空字串原本經 Number() 變成 0，缺資料會顯示成「0.00」「持平」；一律顯示「—」 */
const v3Fmt=(v,d=2)=>{if(v==null||v==='')return '—';const n=Number(v);return isFinite(n)?n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';};
const v3Sgn=(v,d=2)=>{if(v==null||v==='')return '—';const n=Number(v);if(!isFinite(n))return '—';return (n>0?'+':n<0?'−':'')+v3Fmt(Math.abs(n),d);};
const v3Cls=v=>{if(v==null||v==='')return '';const n=Number(v);return !isFinite(n)||n===0?'':(n>0?'up':'down');};
const v3Arr=v=>{if(v==null||v==='')return '';const n=Number(v);return !isFinite(n)||n===0?'':(n>0?'▲ ':'▼ ');};
async function v3LoadHist(){
  if(_v3Hist&&Date.now()-_v3HistT<(_v3Hist.stale?60e3:((_v3Hist.missing_months||[]).length)?120e3:10*60e3))return _v3Hist;   /* 有缺月時 2 分鐘後再問一次；12/20：後端沿用舊日線（stale，來源慢）時 1 分鐘後再問 */
  /* 12/21 E02：沒有日線時記下「為什麼沒有」（背景讀取中 pending／失敗原因），總覽指數卡據此說明，不再只剩一排「—」。
     已有日線時照舊保留舊的（不被一次失敗蓋掉）。 */
  const _noSer=()=>!(_v3Hist&&Array.isArray(_v3Hist.series)&&_v3Hist.series.length);
  try{const r=await fetch('/api/index/history?months=14',{cache:'no-store'});let j=null;try{j=await r.json();}catch(e2){}
    if(j&&Array.isArray(j.series)&&j.series.length){_v3Hist=j;_v3HistT=Date.now();}
    else if(_noSer())_v3Hist=(j&&typeof j==='object')?(r.ok||j.error||j.pending?j:Object.assign({},j,{ok:false,error:'HTTP '+r.status})):{ok:false,series:[],error:'HTTP '+r.status+'（回應不是 JSON）'};}
  catch(e){if(_noSer())_v3Hist={ok:false,series:[],error:'連線失敗：'+((e&&e.message)||'網路錯誤')};}
  return _v3Hist;
}
async function v3LoadBreadth(){
  if(_v3Brd&&Date.now()-_v3BrdT<5*60e3)return _v3Brd;
  try{const j=await(await fetch('/api/market/breadth',{cache:'no-store'})).json();if(j&&!j.error){_v3Brd=j;_v3BrdT=Date.now();}}catch(e){}
  return _v3Brd;
}
/* 往前推 N 個月的日期（UTC、夾到該月最後一天）：避免台灣時區偏一天，也避免 3/31 減一個月溢成 3/3（Codex 第 2 輪） */
function v3MonthsBack(iso,months){
  const d=new Date(String(iso).slice(0,10)+'T00:00:00Z');if(isNaN(d))return '';
  const tm=d.getUTCMonth()-months,y=d.getUTCFullYear()+Math.floor(tm/12),m=((tm%12)+12)%12,dim=new Date(Date.UTC(y,m+1,0)).getUTCDate();
  return new Date(Date.UTC(y,m,Math.min(d.getUTCDate(),dim))).toISOString().slice(0,10);
}
function v3Slice(series,months){
  if(!series||!series.length)return [];
  const iso=v3MonthsBack(series[series.length-1].d,months);return series.filter(p=>p.d>iso);
}
function v3Path(vals,w,h,pad){
  const lo=Math.min(...vals),hi=Math.max(...vals),rg=(hi-lo)||1;
  return vals.map((v,i)=>[i*(w/(vals.length-1||1)),pad+(h-2*pad)*(1-(v-lo)/rg)]);
}
function v3DrawChart(){
  const box=document.getElementById('v3-area');if(!box)return;
  const src=document.getElementById('v3c-src');
  const all=(_v3Hist&&_v3Hist.series)||[];
  const pts=v3Slice(all,_v3Rng);
  if(pts.length<2){
    /* 有資料但所選區間不到 2 筆：照實說明，不顯示「載入中」；報酬欄清掉上一個區間的值，來源說明照列缺月（Codex 第 9 輪） */
    const _has=!!(_v3Hist&&_v3Hist.ok!==false&&all.length),_mA=((_v3Hist&&_v3Hist.missing_months)||[]).slice().sort();
    box.innerHTML=`<div class="empty"><div class="empty-label">加權指數走勢</div>${_v3Hist&&_v3Hist.ok===false?'官方指數歷史暫時抓不到（TWSE），稍後自動重試':_has?`所選區間只有 ${pts.length} 個交易日的資料，無法畫出走勢`:'載入中…'}</div>`;
    const _rc=document.getElementById('v3c-range-chg');if(_rc)_rc.textContent=_has?'區間資料不足，無法計算報酬':'';
    if(src)src.textContent=_has?`資料：${_v3Hist.source||'TWSE'}${pts.length?`，${pts[0].d} 共 1 個交易日`:''}${_mA.length?`；${_mA.join('、')} 官方資料暫時查不到`:''}`:'';
    return;}
  const W=1000,H=300,P=14,vals=pts.map(p=>p.c);
  /* 2026-12-03（Codex #285 第 3 輪）：橫軸依「日期」配置（不是依資料筆數），缺月在圖上留白並標示；
     區間起點有缺口時也留白，報酬基準落在缺口時改標實際起算日 */
  const _all=(_v3Hist&&_v3Hist.series)||pts,_iso=v3MonthsBack(pts[pts.length-1].d,_v3Rng),_T=d=>Date.parse(String(d).slice(0,10)+'T00:00:00Z');
  let _bi=-1;for(let k=_all.length-1;k>=0;k--){if(_all[k].d<=_iso){_bi=k;break;}}
  const _lm=pts[pts.length-1].d.slice(0,7),_missAll=((_v3Hist&&_v3Hist.missing_months)||[]).slice().sort(),_miss=_missAll.filter(m=>m>=_iso.slice(0,7)&&m<=_lm);   /* 圖上只畫所選區間內、到最後一筆為止的缺月；來源說明列出 API 回報的全部缺月（Codex 第 7、8 輪） */
  const _T0=(_bi>=0||_miss.some(m=>m<=pts[0].d.slice(0,7)))?Math.min(_T(_iso),_T(pts[0].d)):_T(pts[0].d),_T1=_T(pts[pts.length-1].d),_span=Math.max(1,_T1-_T0);
  const _fx=d=>Math.max(0,Math.min(1,(_T(d)-_T0)/_span));
  const _lo0=Math.min(...vals),_rg0=(Math.max(...vals)-_lo0)||1;
  const xy=pts.map(p=>[_fx(p.d)*W,P+(H-2*P)*(1-(p.c-_lo0)/_rg0)]);
  /* 第三方複測：官方資料缺整個月時（例：缺 4 月），不再把前後兩點連成一道假的垂直跳升 → 相隔超過 20 天就斷線 */
  const _segs=[[0]];for(let i=1;i<pts.length;i++){const gap=(_T(pts[i].d)-_T(pts[i-1].d))/864e5;if(gap>20)_segs.push([i]);else _segs[_segs.length-1].push(i);}
  const _pt=i=>xy[i][0].toFixed(1)+','+xy[i][1].toFixed(1);
  const line=_segs.map(sg=>'M'+sg.map(_pt).join(' L')).join(' ');
  const _fill=_segs.filter(sg=>sg.length>1).map(sg=>`M${_pt(sg[0])} L${sg.map(_pt).join(' L')} L${xy[sg[sg.length-1]][0].toFixed(1)},${H} L${xy[sg[0]][0].toFixed(1)},${H} Z`).join(' ');
  /* 缺月區塊：依日期畫淡色底並標「缺資料」 */
  const _gapB=_miss.map(m=>{const y=+m.slice(0,4),mo=+m.slice(5,7),a=Math.max(_T0,Date.UTC(y,mo-1,1)),b=Math.min(_T1,Date.UTC(y,mo,1));return b>a?[(a-_T0)/_span,(b-_T0)/_span,m]:null;}).filter(Boolean);
  const _gapSvg=_gapB.map(([a,b])=>`<rect x="${(a*W).toFixed(1)}" y="0" width="${Math.max(1,(b-a)*W).toFixed(1)}" height="${H}" fill="var(--grid-line)" opacity=".35"/>`).join('');
  const _gapLab=_gapB.map(([a,b,m])=>`<span style="left:${(((a+b)/2)*100).toFixed(2)}%;top:6px;bottom:auto;color:var(--t3)">${+m.slice(5,7)}月缺資料</span>`).join('');
  const lo=Math.min(...vals),hi=Math.max(...vals);
  const grid=[0,1,2,3].map(k=>`<path class="gl" d="M0 ${(P+(H-2*P)*k/3).toFixed(1)}H${W}"/>`).join('');
  const yax=[0,1,2,3].map(k=>`<span style="top:${((P+(H-2*P)*k/3)/H*100).toFixed(2)}%">${v3Fmt(hi-(hi-lo)*k/3,0)}</span>`).join('');
  /* 2026-12-02（第三方審查：一年走勢 X 軸缺 1 月、3 月）：改成「規律間隔」——月份多、畫面窄時固定每隔 1 或 2 個月標一次，不再因距離判斷而不規則漏掉 */
  const seen={};const ax=[];const _ms=[];pts.forEach((p,i)=>{const m=p.d.slice(0,7);if(!seen[m]){seen[m]=1;_ms.push([i,p.d]);}});
  const _cap=box.clientWidth<520?6:12,_st=Math.max(1,Math.ceil(_ms.length/_cap));
  if(_ms.length<3&&pts.length>2){   /* 第三方（低）：1 個月區間只會跨 1～2 個月，月份標籤只剩一個甚至沒有——改成約每週一個「月/日」 */
    const _sw=Math.max(1,Math.ceil(pts.length/(box.clientWidth<520?4:6)));
    for(let i=pts.length-1;i>=0;i-=_sw){const fx=_fx(pts[i].d);if(fx>0.04&&fx<0.96)ax.push(`<span style="left:${(fx*100).toFixed(2)}%">${+pts[i].d.slice(5,7)}/${+pts[i].d.slice(8,10)}</span>`);}
  }else
  _ms.forEach(([i,d],k)=>{const fx=_fx(d);if(fx>0.02&&fx<0.98&&(_ms.length-1-k)%_st===0)ax.push(`<span style="left:${(fx*100).toFixed(2)}%">${+d.slice(5,7)===1?d.slice(2,4)+'/1月':(+d.slice(5,7))+'月'}</span>`);});
  box.innerHTML=`<div class="v3-plot"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${_gapSvg}${grid}<path class="fill" d="${_fill}"/><path class="ln" d="${line}"/></svg><div class="v3-band"></div><div class="v3-cross"></div><div class="v3-dot"></div><div class="v3-tip"></div><div class="v3-axis">${ax.join('')}</div>${_gapLab?`<div class="v3-axis" style="top:0;bottom:auto;font-size:10px">${_gapLab}</div>`:''}</div><div class="v3-yax">${yax}</div>`;
  const plot=box.querySelector('.v3-plot');
  /* 2026-12-02（第三方審查／Codex 根因 5）：區間報酬的基準＝區間起點「當日或之前」最近一個交易日收盤；資料不夠長就照實標「資料起點」 */
  /* 基準＝區間起點當日或之前最近一個交易日；它若落在缺口裡（距起點超過 7 天），改從區間內第一筆起算並標實際起算日 */
  /* 也用官方缺月清單判斷：基準日與區間起點之間隔著已知缺月，就算只差幾天也視為落在缺口（Codex 第 2 輪） */
  const _bGap=_bi>=0&&((_T(_iso)-_T(_all[_bi].d))/864e5>15||((_v3Hist&&_v3Hist.missing_months)||[]).some(m=>m>_all[_bi].d.slice(0,7)&&m<=_iso.slice(0,7))),_bp=(_bi>=0&&!_bGap)?_all[_bi]:pts[0];
  const lastp=pts[pts.length-1].c,first=_bp.c,rc=(lastp-first)/first*100;
  /* 區間起點之前沒有資料、但起點到第一筆之間有官方回報的缺月：是缺資料，不是歷史長度不足（Codex 第 9 輪） */
  const _sGap=_bi<0&&_missAll.some(m=>m>=_iso.slice(0,7)&&m<=pts[0].d.slice(0,7));
  const _lab=(_bi>=0&&!_bGap)?({1:'近 1 個月',3:'近 3 個月',6:'近 6 個月',12:'近 12 個月'})[_v3Rng]:`${String(_bp.d).slice(0,10).replace(/-/g,'/')} 起（${(_bGap||_sGap)?'區間起點缺資料':'資料不足 '+_v3Rng+' 個月'}）`;
  const rcEl=document.getElementById('v3c-range-chg');if(rcEl)rcEl.innerHTML=`${_lab} <span class="${v3Cls(rc)}">${v3Sgn(rc)}%</span> · 收盤 ${v3Fmt(lastp)}`;
  if(src)src.textContent=`資料：${_v3Hist.source||'TWSE'}，${pts[0].d} ～ ${pts[pts.length-1].d} 共 ${pts.length} 個交易日${_missAll.length?`；${_missAll.join('、')} 官方資料暫時查不到${_miss.length?'，區間內缺月圖上斷開不補值':''}`:(_segs.length>1?'；圖上斷開處為缺資料期間，不補值':'')}`;
  const band=plot.querySelector('.v3-band'),cross=plot.querySelector('.v3-cross'),dot=plot.querySelector('.v3-dot'),tip=plot.querySelector('.v3-tip');
  const show=e=>{const r=plot.getBoundingClientRect();const cx=(e.touches?e.touches[0].clientX:e.clientX)-r.left;
    const fr=cx/r.width;let i=0,bd=9;for(let k=0;k<pts.length;k++){const dd=Math.abs(xy[k][0]/W-fr);if(dd<bd){bd=dd;i=k;}}const x=xy[i][0]/W*r.width,y=xy[i][1]/H*r.height;
    [band,cross].forEach(el=>{el.style.display='block';el.style.left=x+'px';});dot.style.display='block';dot.style.left=x+'px';dot.style.top=y+'px';
    tip.style.display='block';tip.style.left=Math.max(50,Math.min(r.width-50,x))+'px';tip.style.top=y+'px';tip.innerHTML=`<small>${pts[i].d.replace(/-/g,'/')}</small>${v3Fmt(pts[i].c)}`;};
  const hide=()=>[band,cross,dot,tip].forEach(el=>el.style.display='none');
  plot.onmousemove=show;plot.ontouchstart=show;plot.ontouchmove=show;plot.onmouseleave=hide;plot.ontouchend=hide;
}
function v3SetRange(m){_v3Rng=m;document.querySelectorAll('#v3-rng .tab').forEach(b=>b.classList.toggle('on',+b.dataset.m===m));v3DrawChart();}
function v3Spark(vals){
  if(!vals||vals.length<2)return '';
  const W=300,H=56,xy=v3Path(vals,W,H,3);
  return `<svg class="v3h-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><path class="b" d="M0 ${H/2}H${W}"/><path d="M${xy.map(([x,y])=>x.toFixed(1)+','+y.toFixed(1)).join(' L')}"/></svg>`;
}
// 2026-10-28 v4：加權指數卡改畫近 20 日日 K（TWSE MI_5MINS_HIST 開高低收）＋ MA5／MA10；舊資料沒有開高低時退回走勢線。
function v4Candles(ser){
  const k=(ser||[]).filter(p=>p.o!=null&&p.h!=null&&p.l!=null).slice(-20);
  if(k.length<5)return '';
  const all=(ser||[]).map(p=>p.c),off=all.length-k.length;
  const ma=n=>k.map((_,i)=>{const j=off+i,w=all.slice(Math.max(0,j-n+1),j+1);return w.reduce((a,b)=>a+b,0)/w.length;});
  const m5=ma(5),m10=ma(10);
  const lo=Math.min(...k.map(p=>p.l),...m10),hi=Math.max(...k.map(p=>p.h),...m10),rg=(hi-lo)||1;
  const W=300,H=130,st=W/k.length,y=v=>(4+(H-8)*(1-(v-lo)/rg)).toFixed(1),cx=i=>(i*st+st/2).toFixed(1);
  const bars=k.map((p,i)=>{const up=p.c>=p.o,t=y(Math.max(p.o,p.c)),b=y(Math.min(p.o,p.c)),cls=up?'u':'d';
    return `<path class="${cls}" d="M${cx(i)} ${y(p.h)}V${y(p.l)}"/><rect class="${cls}" x="${(i*st+st*0.22).toFixed(1)}" y="${t}" width="${(st*0.56).toFixed(1)}" height="${Math.max(1,b-t).toFixed(1)}" rx="1"/>`;}).join('');
  const ln=m=>'M'+m.map((v,i)=>cx(i)+','+y(v)).join(' L');
  const last=k[k.length-1];
  return `<div class="v4k-head"><span>日 K · 近 ${k.length} 日</span><span><i class="ma5"></i>MA5 ${v3Fmt(m5[m5.length-1])}　<i class="ma10"></i>MA10 ${v3Fmt(m10[m10.length-1])}</span></div>
    <svg class="v4k" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-label="加權指數近 ${k.length} 日 K 線" role="img">${bars}<path class="ma5" d="${ln(m5)}"/><path class="ma10" d="${ln(m10)}"/></svg>
    <div class="v4k-ohlc"><div>開盤<b>${v3Fmt(last.o)}</b></div><div>最高<b class="up">${v3Fmt(last.h)}</b></div><div>最低<b class="down">${v3Fmt(last.l)}</b></div><div class="mut">${last.d.slice(5).replace('-','/')} 官方日線</div></div>`;
}
function v3RenderHero(d){
  const el=document.getElementById('v3-hero');if(!el)return;
  const mo=(d&&d.market_overview)||{},ix=(mo.index||{}).twii||{},fg=mo.foreign||{};
  const px=ix.price,ch=ix.chg,cp=ix.chg_pt;
  const srcZh={fugle:'富果即時',twse_official:'證交所',twse:'證交所'}[ix.source]||(ix.source?'備援來源':'');
  const ser=(_v3Hist&&_v3Hist.series)||[];const sp=ser.slice(-40).map(p=>p.c);const kHtml=v4Candles(ser);
  const b=_v3Brd||{};const useT=b.dates_mismatch&&b.tse;const adv=useT?b.tse.advancers:b.advancers,dec=useT?b.tse.decliners:b.decliners;
  const fn=fg.net_buy_twd;const fy=(typeof fn==='number'&&isFinite(fn))?v3Sgn(fn/1e8,1)+' 億':'—';
  el.innerHTML=`<div class="v3h-top"><span>加權指數 · TAIEX</span><span>${safe(srcZh,'')}${mo.fetched_at?' · '+toTaipeiHM(mo.fetched_at):''}</span></div>
    <div class="v3h-px">${v3Fmt(px)}</div>
    <div class="v3h-row"><span class="v3h-chg ${v3Cls(ch)}">${v3Arr(ch)}${cp==null?'—':v3Fmt(Math.abs(cp))} · ${ch==null?'—':v3Fmt(Math.abs(ch))+'%'}</span><span>${safe(mo.sentiment_zh,'')}${mo.sentiment_score!=null?' · 情緒 '+mo.sentiment_score:''}</span></div>
    ${kHtml||v3Spark(sp)}
    <div class="v3h-split"><div>${useT?'上市上漲':'上漲家數'}<b>${adv??'—'}</b></div><div>${useT?'上市下跌':'下跌家數'}<b>${dec??'—'}</b></div><div>外資現貨${fg.date?'（'+String(fg.date).slice(4,6)+'/'+String(fg.date).slice(6,8)+'）':''}<b>${fy}</b></div></div>`;
  const pe=document.getElementById('v3c-px'),ce=document.getElementById('v3c-chg');
  if(pe)pe.textContent=v3Fmt(px);
  if(ce){ce.className='v3-tag '+v3Cls(ch);ce.textContent=ch==null?'—':`${v3Arr(ch)}${v3Fmt(Math.abs(ch))}%`;   /* ★ 2026-12-03：null 不再經 Math.abs 變成 0.00 */}
}
async function v3RenderWatch(){
  const el=document.getElementById('v3-wl');if(!el)return;
  try{
    const r=await fetch('/api/my/watchlist',{cache:'no-store'});
    if(r.status===401||r.status===403){el.innerHTML=`<div class="empty"><div class="empty-label">自選股</div>登入後即可建立自己的自選股清單<div style="margin-top:10px"><button class="btn sm" onclick="memberBtn()">Google 登入</button></div></div>`;return;}
    const j=await r.json();const it=(j.items||[]).slice(0,5);
    if(!it.length){el.innerHTML=`<div class="empty"><div class="empty-label">自選股</div>還沒有自選股，到個股頁按 ☆ 加入</div>`;return;}
    el.innerHTML=it.map(s=>`<div class="v3-wrow" onclick="go('watchlist')"><span class="v3-av">${safe((s.name||'').slice(0,1),'?')}</span><span class="nm">${safe(s.name)}<small>${safe(s.code)}${s.quote_date?' · '+safe(String(s.quote_date).slice(5).replace('-','/')):''}</small></span><span class="px">${v3Fmt(s.price)}<small class="${v3Cls(s.change_pct)}">${s.change_pct==null||s.change_pct===''?'—':`${v3Arr(s.change_pct)}${v3Fmt(Math.abs(s.change_pct))}%`}</small></span></div>`).join('');
  }catch(e){el.innerHTML='<div class="empty">自選股載入失敗</div>';}
}
function v3RenderChips(d){
  const el=document.getElementById('v3-chips');if(!el)return;
  const I={bolt:'<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',bag:'<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5h6v2"/>',bars:'<path d="M4 20V10M10 20V4M16 20v-7"/>',flow:'<path d="M4 17l5-5 4 3 7-8"/>',news:'<path d="M3 10v4h4l6 4V6L7 10z"/>',radar:'<circle cx="12" cy="12" r="8"/><path d="M12 12l5-5"/>',fresh:'<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>',star:'<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.5 2.9 1-6.1L3.2 9.5l6.1-.9z"/>'};
  const c=(id,ic,tx,n,on)=>`<button class="v3-chip${on?' on':''}" onclick="go('${id}')"><span class="ci"><svg viewBox="0 0 24 24">${I[ic]}</svg></span>${tx}${n!=null?' <b>'+n+'</b>':''}</button>`;
  const sc=d.signal_count??(d.active_signals||[]).length;
  const own=document.documentElement.classList.contains('is-owner');   /* 2026-12-06 隱私方案 B：今日訊號、持倉只給站主 */
  el.innerHTML=[own&&c('signals','bolt','今日訊號',sc,sc>0),own&&c('positions','bag','持倉追蹤'),c('watchlist','star','自選股'),c('rank','bars','漲跌排行'),c('marketoverview','flow','法人籌碼'),c('news','news','重大訊息',d.material_news_count),c('radar','radar','基本面雷達'),c('freshness','fresh','資料更新狀態')].filter(Boolean).join('');
}
async function renderV3Overview(d){
  _v3State=d;v3RenderHero(d);v3RenderChips(d);
  try{v4oIndex();v4oSignal(d);v4oWorld();}catch(e){}
  if(_v4o.loaded&&(_v4o.wlDirty||_v4o.wlErr))v4oWatch();   /* 12/05：清單變動或上次失敗 → 回總覽重抓 */
  if(!_v4o.loaded){_v4o.loaded=1;v4oWatch();v4oPositions();v4oNotes();try{v9Pulse();setInterval(()=>{if(window._curPage==='overview'&&!document.hidden)v9Pulse();},120e3);}catch(e){}
    try{icLoad();setInterval(()=>{if(window._curPage==='overview'&&!document.hidden)icLoad();},300e3);}catch(e){}}
  await Promise.all([v3LoadHist(),v3LoadBreadth()]);
  v3RenderHero(_v3State);v3DrawChart();
  try{v4oIndex();v4oWorld();}catch(e){}
}
window.addEventListener('resize',()=>{if(_v3Hist)v3DrawChart();});

/* ===== 2026-10-28 v4 總覽（Design 定稿 Overview.dc.html）：各卡渲染。資料沿用既有 API，抓不到的欄位顯示「—」，不估算。 ===== */
var _v4o={loaded:0,wtab:'all',wl:null,wlView:'card'};
const v4oE=v=>escH(v==null?'':String(v));
function v4oLine(vals,W,H,pad,lo,hi){
  const a=(vals||[]).map(Number).filter(isFinite);if(a.length<2)return '';
  const mn=lo??Math.min(...a),mx=hi??Math.max(...a),rg=(mx-mn)||1;
  return a.map((v,i)=>(i?'L':'M')+(i*W/(a.length-1)).toFixed(1)+','+(pad+(H-2*pad)*(1-(v-mn)/rg)).toFixed(1)).join(' ');
}
function v4oAv(name,i){/* 顏色依名稱固定（同一檔在各列表同色），不依列序輪替 */let h=0;for(const ch of String(name||'?'))h=(h*31+ch.codePointAt(0))>>>0;return `<span class="o-av ${'pbcag'[h%5]}">${v4oE((name||'?').slice(0,1))}</span>`;}
function v4oPct(v){if(v==null||v==='')return '—';const n=Number(v);return isFinite(n)?`${v3Arr(n)}${v3Fmt(Math.abs(n))}%`:'—';}
function v4oTag(v){return `<span class="o-tag ${v3Cls(v)}">${v4oPct(v)}</span>`;}

/* 12/21 E02：日線還沒到時開／高／低／量比原本一排「—」且沒說明。分狀態：讀取中／向證交所讀取中（約 8 秒自動再讀，最多 10 次，
   只在總覽頁）／讀取失敗（附原因）／沿用舊日線（標取得時間）。有日線時數字與原本完全相同。 */
var _v4oIx={n:0,t:0};
const V4O_IX_MAX=10,V4O_IX_MS=8000;
function v4oIxState(){
  const h=_v3Hist;
  if(h&&Array.isArray(h.series)&&h.series.length)return h.stale?'stale':'ok';
  if(!h)return 'loading';
  if(h.pending||h.code==='load_pending')return 'pending';
  return 'error';
}
function v4oIxRetry(){
  if(_v4oIx.t||_v4oIx.n>=V4O_IX_MAX)return;
  _v4oIx.n++;_v4oIx.t=1;
  setTimeout(()=>{_v4oIx.t=0;
    if(window._curPage&&window._curPage!=='overview')return;   /* 已離開總覽：不再讀（回總覽時 renderV3Overview 會重新讀） */
    v3LoadHist().then(()=>{try{v3RenderHero(_v3State);v3DrawChart();}catch(e){}try{v4oIndex();}catch(e){}});},V4O_IX_MS);
}
const v4oIxHM=t=>{if(t==null||t==='')return '';const n=Number(t);return toTaipeiHM(isFinite(n)?(n<1e12?n*1e3:n):t)||'';};   /* 後端給 epoch 秒 */
function v4oIndex(){
  const box=document.getElementById('v4o-ix');if(!box)return;
  const _hSt=v4oIxState(),_wait=_hSt==='loading'||_hSt==='pending';
  if(_hSt==='pending')v4oIxRetry();else if(_hSt==='ok'||_hSt==='stale')_v4oIx.n=0;
  const _sv=t=>_wait?'<span style="color:var(--t3);font-weight:400">讀取中</span>':t;
  const _hErr=String((_v3Hist&&(_v3Hist.error||_v3Hist.message))||'證交所暫時沒有回傳日線');
  const _hNote=_hSt==='loading'?'開高低、成交、量比：官方日線讀取中…'
    :_hSt==='pending'?('加權指數日線向證交所讀取中，'+(_v4oIx.n<V4O_IX_MAX||_v4oIx.t?`約 ${V4O_IX_MS/1000} 秒後自動再讀（第 ${_v4oIx.n}/${V4O_IX_MAX} 次）`:`已自動再讀 ${V4O_IX_MAX} 次仍未取得，稍後重新整理再試`))
    :_hSt==='error'?'開高低、成交、量比讀取失敗：'+_hErr:'';
  const _hStale=_hSt==='stale'?(v4oIxHM(_v3Hist.fetched_at)?`沿用 ${v4oIxHM(_v3Hist.fetched_at)} 取得的日線（證交所回應慢，背景更新中）`:'沿用先前取得的日線（證交所回應慢，背景更新中）'):'';
  const d=_v3State||{},mo=d.market_overview||{},ix=(mo.index||{}).twii||{},fg=mo.foreign||{};
  const ser=(_v3Hist&&_v3Hist.series)||[],k=ser.filter(p=>p.o!=null&&p.h!=null&&p.l!=null).slice(-20);
  const last=k[k.length-1]||{},prevBar=ser.length>1?ser[ser.length-2]:null;
  /* 2026-12-02（第三方審查／Codex 根因 1）：即時／備援報價與官方日線可能差一天。官方日線較新、或報價其實就是前一天收盤
     （價位等於日線前一根）→ 改用官方日線最後兩根；否則用報價本身的昨收。主數字、漲跌、昨收一律同一天。 */
  const _bLast=ser.length?ser[ser.length-1]:null;
  const _ixStale=!!(_bLast&&prevBar&&ix.price!=null&&((ix.date&&_bLast.d>ix.date)||(!ix.date&&Math.abs(ix.price-prevBar.c)<0.005&&Math.abs(ix.price-_bLast.c)>0.005)));
  const _useBar=!!(_bLast&&prevBar&&(ix.price==null||_ixStale));
  const px=_useBar?_bLast.c:ix.price,cp=_useBar?+(_bLast.c-prevBar.c).toFixed(2):ix.chg_pt,ch=_useBar?+((_bLast.c/prevBar.c-1)*100).toFixed(2):ix.chg;
  const _prevShow=_useBar?prevBar.c:((ix.prev_known!==false&&ix.prev)?ix.prev:(ix.date&&_bLast&&ix.date===_bLast.d&&prevBar?prevBar.c:null));
  const dt=last.d?last.d.slice(5).replace('-','/'):'';
  const vals=ser.slice(-6).map(p=>p.v).filter(v=>v!=null);
  const tv=last.v,vr=vals.length>=6?tv/(vals.slice(0,5).reduce((a,b)=>a+b,0)/5):null;
  const fn=fg.net_buy_twd,fy=(typeof fn==='number'&&isFinite(fn))?v3Sgn(fn/1e8,0)+' 億':'—';
  let kSvg='';
  if(k.length>=5){
    const all=ser.map(p=>p.c),off=all.length-k.length;
    const ma=n=>k.map((_,i)=>{const j=off+i,w=all.slice(Math.max(0,j-n+1),j+1);return w.reduce((a,b)=>a+b,0)/w.length;});
    const m5=ma(5),m10=ma(10);
    const lo=Math.min(...k.map(p=>p.l),...m10),hi=Math.max(...k.map(p=>p.h),...m10),rg=(hi-lo)||1;
    const W=300,H=150,PH=108,st=W/k.length,y=v=>(8+PH*(1-(v-lo)/rg)).toFixed(1),cx=i=>(i*st+st/2).toFixed(1);
    const vmax=Math.max(...k.map(p=>p.v||0));
    const bars=k.map((p,i)=>{const c=p.c>=p.o?'u':'d',t=y(Math.max(p.o,p.c)),b=y(Math.min(p.o,p.c)),bx=(i*st+st*.22).toFixed(1),bw=(st*.56).toFixed(1);
      const vh=vmax&&p.v?(p.v/vmax*22):0;
      return `<path class="${c}" d="M${cx(i)} ${y(p.h)}V${y(p.l)}"/><rect class="${c}" x="${bx}" y="${t}" width="${bw}" height="${Math.max(1,b-t).toFixed(1)}" rx="1"/>${vh?`<rect class="${c}" x="${bx}" y="${(H-vh).toFixed(1)}" width="${bw}" height="${vh.toFixed(1)}" rx="1" opacity=".3"/>`:''}`;}).join('');
    const ln=m=>'M'+m.map((v,i)=>cx(i)+','+y(v)).join(' L');
    kSvg=`<div><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><span class="o-lbl">日 K · 近 ${k.length} 日</span><span style="display:flex;gap:10px"><span class="o-leg"><i style="background:var(--acc)"></i>MA5 ${v3Fmt(m5[m5.length-1])}</span><span class="o-leg"><i style="background:var(--amber)"></i>MA10 ${v3Fmt(m10[m10.length-1])}</span></span></div>
      <svg class="o-k" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="加權指數近 ${k.length} 日 K 線"><path class="gl" d="M0 8H${W} M0 58H${W} M0 108H${W}"/>${bars}<path class="ln" style="stroke:var(--acc)" d="${ln(m5)}"/><path class="ln" style="stroke:var(--amber)" d="${ln(m10)}"/><path class="last" d="M0 ${y(last.c)}H${W}"/></svg></div>`;
  }
  const b=_v3Brd||{},useT=b.dates_mismatch&&b.tse,adv=useT?b.tse.advancers:b.advancers,dec=useT?b.tse.decliners:b.decliners,unc=useT?b.tse.unchanged:b.unchanged;
  const brd=(adv!=null&&dec!=null&&(adv+dec+(unc||0))>0)?`<div><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px"><span class="up">▲ ${useT?'上市':''}上漲 ${adv}</span><span style="color:var(--t3)">平 ${unc??'—'}</span><span class="down">▼ ${useT?'上市':''}下跌 ${dec}</span></div><div class="o-bar" aria-hidden="true"><i style="flex:${adv};background:var(--o-cu)"></i><i style="flex:${unc||0};background:var(--s3)"></i><i style="flex:${dec};background:var(--o-cd)"></i></div></div>`:'';
  const src={fugle:'富果即時',twse_official:'證交所',twse:'證交所'}[ix.source]||(String(ix.source||'').startsWith('yfinance')?'Yahoo 備援':'');
  // ★ 2026-11-11 P1-C（LIVE08 同口徑）：主數值可能是即時報價（ix.price）或日線收盤（last.c），
  //   兩者 session 不同——副標各帶自身時間，不以「{日期} 收盤」標即時值；開高低昨收為日線，另行標註。
  const ixLive=ix.price!=null&&!_useBar;
  /* 2026-12-03（資管稽核 P0）：收盤後／盤前不再以「報價 {快取更新時間}」標示，改標「{資料日} 收盤」；盤中才標報價時間 */
  const _open=!!((d.market_session||{}).is_open),_ixd=ix.date?String(ix.date).slice(5,10).replace('-','/'):dt;
  const asof=ixLive?(_open?('報價 '+(toTaipeiHM(mo.fetched_at)||'最新')):(_ixd?_ixd+' 收盤':'收盤')):(dt?dt+' 收盤':'');
  box.innerHTML=`<div class="o-ch"><div><h2>加權指數</h2><span class="o-mt">TAIEX${asof?' · '+asof:''}${src?' · '+src:''}</span></div>${ch!=null?v4oTag(ch):''}</div>
    <div class="o-cb" style="display:flex;flex-direction:column;gap:16px">
      <div><div class="o-big" style="font-size:36px;line-height:42px">${v3Fmt(px)}</div><div class="${v3Cls(ch)}" style="margin-top:4px;font:500 13px/18px var(--sans);font-variant-numeric:tabular-nums">${cp!=null?v3Arr(cp)+v3Fmt(Math.abs(cp)):'—'}${tv?' · '+(ixLive&&ix.date!==last.d&&dt?dt+' ':'')+'成交 '+v3Fmt(tv/1e8,0)+' 億':''}</div></div>
      ${kSvg}
      <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px">
        <div class="o-stat">開盤<b>${_sv(v3Fmt(last.o))}</b></div><div class="o-stat">最高<b class="${(prevBar&&last.h!=null)?v5C(last.h-prevBar.c):''}">${_sv(v3Fmt(last.h))}</b></div><div class="o-stat">最低<b class="${(prevBar&&last.l!=null)?v5C(last.l-prevBar.c):''}">${_sv(v3Fmt(last.l))}</b></div>
        <div class="o-stat">昨收<b>${_prevShow!=null?v3Fmt(_prevShow):_sv('—')}</b></div><div class="o-stat">量比 5 日<b>${_sv(vr?vr.toFixed(2)+'x':'—')}</b></div><div class="o-stat">外資<b class="${v3Cls(fn)}">${fy}</b></div>
      </div>${dt?`<div class="o-lbl">開高低、成交、量比為 ${dt} 官方日線${ixLive&&ix.date!==(_bLast&&_bLast.d)?'；上方主數值是較新的即時報價':''}${_hStale?'；'+escH(_hStale):''}</div>`:''}${_hNote?`<div class="o-lbl" role="status"${_hSt==='error'?' style="color:var(--warn,#d97706)"':''}>${escH(_hNote)}</div>`:''}${brd}
    </div>`;
}

// 全球市場：交易時段（台北時間；歐美依夏令時間自動調整）＋行情卡（走勢小圖、日內區間）
function v4oSessions(){
  const now=new Date(),tw=new Date(now.getTime()+8*3600e3),h=tw.getUTCHours()+tw.getUTCMinutes()/60,wd=tw.getUTCDay();
  const usDst=(()=>{const y=now.getUTCFullYear(),m=new Date(Date.UTC(y,2,1)),n=new Date(Date.UTC(y,10,1));const s=new Date(Date.UTC(y,2,8+(7-m.getUTCDay())%7,7)),e=new Date(Date.UTC(y,10,1+(7-n.getUTCDay())%7,6));return now>=s&&now<e;})();
  const euDst=(()=>{const y=now.getUTCFullYear(),ls=d=>{const x=new Date(Date.UTC(y,d,31,1));x.setUTCDate(31-x.getUTCDay());return x;};return now>=ls(2)&&now<ls(9);})();
  const S=[['台股',[[9,13.5]],[1,2,3,4,5]],['日股',[[8,10.5],[11.5,14.5]],[1,2,3,4,5]],['歐股',[[euDst?15:16,euDst?23.5:24.5]],[1,2,3,4,5]],['美股',[[usDst?21.5:22.5,usDst?28:29]],[1,2,3,4,5]]];
  const fmtM=m=>m>=60?Math.floor(m/60)+' 小時 '+Math.round(m%60)+' 分':Math.round(m)+' 分';
  const rows=S.map(([n,segs,days])=>{
    /* 12/06：台股國定假日、颱風假（_mktClosed）不顯示「交易中」／「後開盤」 */
    const twOff=n==='台股'&&window._mktClosed===true;
    const open=!twOff&&segs.some(([a,b])=>{if(h>=a&&h<b&&days.includes(wd))return true;const h2=h+24,wd2=(wd+6)%7;return h2>=a&&h2<b&&days.includes(wd2);});
    let st='已收盤',sc='#a1a1a8';
    if(open){st='● 交易中';sc='#4ee08a';}
    else{const nx=segs.map(([a])=>a%24).map(a=>((a-h+24)%24)*60).filter(m=>m>0);const m=Math.min(...nx);if(!twOff&&m<=180&&days.includes(segs[0][0]>=24?(wd+6)%7:wd)){st=fmtM(m)+'後開盤';sc='#fff';}}
    const bars=segs.flatMap(([a,b])=>b<=24?[[a,b]]:[[a,24],[0,b-24]]).map(([a,b])=>`<b class="${open?'live':''}" style="left:${(a/24*100).toFixed(2)}%;width:${((b-a)/24*100).toFixed(2)}%"></b>`).join('');
    return `<span class="nm"><span>${n}</span><span style="color:${sc}">${st}</span></span><div class="tr">${bars}<i class="now" style="left:${(h/24*100).toFixed(2)}%"></i></div>`;
  }).join('');
  return `<span></span><div class="ax"><span>00</span><span>04</span><span>08</span><span>12</span><span>16</span><span>20</span><span>24</span></div>${rows}`;
}
function v4oWTab(t){_v4o.wtab=t;document.querySelectorAll('#v4o-wtabs .tab').forEach(b=>b.classList.toggle('on',b.dataset.t===t));v4oWorld();}
function v4oMk(o){
  const ok=o.price!=null&&isFinite(o.price),c=o.chg,cls=v3Cls(c);
  const sp=v4oLine(o.spark,90,34,3);
  const rp=(o.lo!=null&&o.hi!=null&&o.hi>o.lo&&ok)?Math.max(0,Math.min(100,(o.price-o.lo)/(o.hi-o.lo)*100)):null;
  const dg=o.dg??2;
  return `<div class="o-mk"><div class="hd"><span>${v4oE(o.n)}</span><span class="o-cc">${v4oE(o.tag)}</span></div>
    <div class="o-mkv"><div class="vl">${o.vtxt||(ok?v3Fmt(o.price,dg):'暫無')}</div><div class="c2 ${o.ccls||cls}">${o.ctxt||(c!=null?(c>0?'+':c<0?'−':'')+Math.abs(c).toFixed(2)+'%':'—')}</div></div>
    ${sp?`<svg viewBox="0 0 90 34" preserveAspectRatio="none" class="o-mksp" aria-hidden="true"><path class="${o.ccls||cls||'up'}" d="${sp}"/></svg>`:'<div class="o-mksp"></div>'}
    ${rp!=null?`<div class="o-rng"><i style="left:${rp.toFixed(0)}%"></i></div><div class="ft"><span>${v3Fmt(o.lo,dg)}</span><span>${v4oE(o.note||'日內')}</span><span>${v3Fmt(o.hi,dg)}</span></div>`:`<div class="ft"><span>${v4oE(o.note||'')}</span></div>`}</div>`;
}
function v4oWorld(){
  const sEl=document.getElementById('v4o-sess');if(sEl)sEl.innerHTML=v4oSessions();
  const el=document.getElementById('v4o-mk');if(!el)return;
  const W=_world.data||{},mo=(_v3State||{}).market_overview||{},I=mo.index||{};
  const find=(g,k)=>((W[g]||[]).find(x=>x.key===k))||{};
  // LIVE08：逐項 note 帶來源資料日（該標的最後一根日線的交易日）；後端沒給就不標、不冒充
  const _wN=(x,base)=>{const d=x&&x.asof?_wAd(x.asof):'';return d?(d+(base?' '+base:'')):(base||undefined);};
  const wv=(g,k,n,tag,dg)=>{const x=find(g,k);return {n:n||x.name,tag,price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,dg,note:_wN(x,'日線')};};
  const ser=(_v3Hist&&_v3Hist.series)||[],lb=ser[ser.length-1]||{};
  // 12/16 系統審查：主數值是盤中即時價、區間卻是前一日日線高低時，不畫區間（原本標「日內」，主數值還可能落在區間外）
  const _twP=(I.twii||{}).price,_twSame=_twP==null||((I.twii||{}).date&&(I.twii||{}).date===lb.d);
  const tw={n:'加權指數',tag:'TW',price:_twP??lb.c,chg:(I.twii||{}).chg,spark:ser.slice(-22).map(p=>p.c),lo:_twSame?lb.l:null,hi:_twSame?lb.h:null,note:_twSame&&lb.d?lb.d.slice(5).replace('-','/')+' 日線':undefined};
  const tp={n:'上櫃指數',tag:'TW',price:(I.tpex||{}).price,chg:(I.tpex||{}).chg};
  const fg=mo.foreign||{},fn=fg.net_buy_twd,fd=fg.date?String(fg.date).slice(4,6)+'/'+String(fg.date).slice(6,8):'';
  const fo={n:'外資動向',tag:fd||'TW',vtxt:(typeof fn==='number')?(fn>=0?'買超 ':'賣超 ')+v3Fmt(Math.abs(fn)/1e8,0)+' 億':'暫無',ctxt:'外資及陸資現貨',ccls:v3Cls(fn),note:'上市'};
  const _ro=roOnly(W);   /* 12/26 OWNER-1226-DATA-SCOPE：國際行情只供站主研究；會員與訪客這張卡只留台股官方資料 */
  const _sec=el.closest('section'),_h2=_sec&&_sec.querySelector('h2'),_tabs=document.getElementById('v4o-wtabs');
  if(_h2)_h2.textContent=_ro?'市場概況':'全球市場';
  if(_sec)_sec.setAttribute('aria-label',_ro?'市場概況':'全球市場');
  if(_tabs)_tabs.hidden=_ro;
  const sets=_ro?{all:[tw,tp,fo]}:{
    all:[tw,tp,wv('indices','sp500','S&P 500','US'),wv('futures','vix','VIX','US'),wv('fx','dxy','美元指數','DXY'),wv('commodities','gold','黃金','XAU',1),wv('crypto','btc','比特幣','BTC',0),fo],
    idx:[tw,tp,...(W.indices||[]).map(x=>({n:x.name,tag:'',price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,note:_wN(x,'日線')})),...(W.futures||[]).map(x=>({n:x.name,tag:'期',price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,note:_wN(x,'日線')}))],
    fx:[...(W.fx||[]).map(x=>({n:x.name,tag:'FX',price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,dg:x.key==='dxy'?2:3,note:_wN(x,'日線')})),...(W.commodities||[]).map(x=>({n:x.name,tag:'商品',price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,note:_wN(x,'日線')})),...(W.bonds||[]).map(x=>({n:x.name,tag:'%',price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,dg:3,note:_wN(x,'日線')}))],
    crypto:(W.crypto||[]).map(x=>({n:x.name,tag:x.key.toUpperCase(),price:x.price,chg:x.chg,spark:x.spark,lo:x.lo,hi:x.hi,dg:0,note:_wN(x,'24h')}))
  };
  const list=sets[_v4o.wtab]||sets.all;
  el.innerHTML=list.length?list.map(v4oMk).join(''):'<div class="o-lbl" style="padding:12px 0">暫無資料</div>';
  /* 說明放在格線外面：手機版這排是橫向捲動，放進去會變成一格很窄很高的欄 */
  let _rn=document.getElementById('v4o-ro');if(_ro&&!_rn){_rn=document.createElement('div');_rn.id='v4o-ro';el.after(_rn);}
  if(_rn){_rn.hidden=!_ro;_rn.innerHTML=_ro?roNoteHTML('國際行情（美股、匯率、商品、加密貨幣）',1):'';}
  const at=document.getElementById('v4o-wat');
  if(at){const tw2=new Date(Date.now()+8*3600e3),p=n=>String(n).padStart(2,'0');at.textContent=`台北 ${p(tw2.getUTCHours())}:${p(tw2.getUTCMinutes())}`+(W.at?` · 國際行情 ${toTaipeiHM(new Date(W.at*1000).toISOString())||''} 更新（延遲）`:'');}
}
setInterval(()=>{if(window._curPage==='overview'){const s=document.getElementById('v4o-sess');if(s)s.innerHTML=v4oSessions();}},60e3);

// 自選股卡：近 20 日走勢＋20MA、52 週位置、量比、外資、RSI（/api/my/watchlist?view=cards；登入功能關閉時讀 /api/watchlist/cards）
async function v4oWatch(){
  const el=document.getElementById('v4o-wl'),mt=document.getElementById('v4o-wl-mt');if(!el)return;
  _v4o.wlDirty=false;_v4o.wlAllAt=Date.now();
  try{
    let r=await fetch('/api/my/watchlist?view=cards',{cache:'no-store'});
    if(r.status===503&&!(window._me&&_me.user))r=await fetch('/api/watchlist/cards',{cache:'no-store'});
    if(r.status===401||r.status===403){el.innerHTML=`<div class="o-empty"><b>登入後建立自己的自選股</b><p>自選股卡會顯示近 20 日走勢、52 週位置與量比。</p><button class="btn sm" onclick="memberBtn()">Google 登入</button></div>`;return;}
    if(!r.ok)throw new Error('http '+r.status);
    const j=await r.json();_v4o.wlAll=(j.items||[]).map(x=>x.code).filter(Boolean);_v4o.wlAllAt=Date.now();_v4o.wl=(j.items||[]).slice(0,8);_v4o.wlErr=false;
  }catch(e){el.innerHTML='<div class="o-lbl">自選股載入失敗，稍後自動重試</div>';_v4o.wlErr=true;
    if(!_v4o.wlRt)_v4o.wlRt=setTimeout(()=>{_v4o.wlRt=null;if(window._curPage==='overview')v4oWatch();},60e3);return;}
  v4oWlDraw();lqTick(true);
}
function v4oWlView(v){_v4o.wlView=v;document.querySelectorAll('#v4o-wlv .tab').forEach(b=>b.classList.toggle('on',b.dataset.v===v));v4oWlDraw();}
function v4oWlTag(s){
  if(s.signal)return [`${s.signal.direction==='buy'?'多':'空'}方訊號 · ${s.signal.score??''}`,'o-tag solid-'+(s.signal.direction==='buy'?'up':'dn')];
  const fl=(s.flags||[]).map(f=>typeof f==='string'?f:(f.label||f.name||'')).filter(Boolean);
  if(fl.length)return [fl[0],'o-tag alert'];
  if(s.pos52!=null&&s.pos52>=90)return ['◆ 近 52 週高','o-tag warn'];
  if(s.ma20_gap!=null&&s.ma20_gap<0&&s.change_pct<0)return ['跌破 20MA','o-tag down'];
  if(s.vol_ratio!=null&&s.vol_ratio<0.8&&s.change_pct<0)return ['量縮走弱','o-tag alert'];
  return ['觀察','o-tag'];
}
function v4oWlDraw(elId,mtId,items,view){
  const el=document.getElementById(elId||'v4o-wl'),mt=document.getElementById(mtId||'v4o-wl-mt');if(!el)return;
  const it=[...(items||_v4o.wl||[])];view=view||_v4o.wlView;
  if(!it.length){el.innerHTML=`<div class="o-empty"><b>還沒有自選股</b><p>到個股研究頁按 ☆ 加入，這裡會顯示走勢與指標。</p><button class="btn sm" onclick="go('instrument')">前往個股研究</button></div>`;if(mt)mt.textContent='';return;}
  it.sort((a,b)=>Math.abs(b.change_pct||0)-Math.abs(a.change_pct||0));
  const moved=it.filter(s=>s.signal||(s.flags||[]).length||Math.abs(s.change_pct||0)>=2).length;
  if(mt)mt.textContent=`${it.length} 檔${moved?' · '+moved+' 檔有異動':''} · 依今日變動排序`;
  const mobile=window.innerWidth<640;
  const fi=v=>v==null?'—':(v>0?'+':v<0?'−':'')+Math.abs(Math.round(v)).toLocaleString();
  if(view==='list'||mobile){
    el.innerHTML=it.map((s,i)=>{const up=(s.change_pct||0)>=0,sp=v4oLine(s.spark,64,28,2);return `<div class="o-wlr" onclick="goToInstrument('${jsA(v4oE(s.code))}')">${v4oAv(s.name,i)}
      <span class="o-nm">${v4oE(s.name)}<small>${v4oE(s.code)} · ${v4oE(v4oWlTag(s)[0])}</small></span>
      <svg viewBox="0 0 64 28" preserveAspectRatio="none" style="width:100%;height:28px" aria-hidden="true">${sp?`<path d="${sp}" fill="none" stroke="var(--o-${up?'cu':'cd'})" stroke-width="1.6" vector-effect="non-scaling-stroke"/>`:''}</svg>
      <span class="mx o-stat" style="text-align:right">RSI ${s.rsi14??'—'} · 量比 ${s.vol_ratio!=null?s.vol_ratio.toFixed(1)+'x':'—'}</span>
      <span style="text-align:right"><span style="display:block;font:500 15px/19px var(--sans);font-variant-numeric:tabular-nums">${v3Fmt(s.price)}</span>${v4oTag(s.change_pct)}${lqLbl(s)}</span></div>`;}).join('');
    return;
  }
  el.innerHTML=`<div class="o-wls">${it.map((s,i)=>{
    const up=(s.change_pct||0)>=0,[tg,tc]=v4oWlTag(s),sp=(s.spark||[]).map(Number),ma=(s.spark_ma20||[]).map(v=>v==null?null:Number(v));
    const vals=[...sp,...ma.filter(v=>v!=null)],lo=vals.length?Math.min(...vals):0,hi=vals.length?Math.max(...vals):1;
    const line=v4oLine(sp,240,60,4,lo,hi),mal=ma.every(v=>v!=null)?v4oLine(ma,240,60,4,lo,hi):'';
    return `<article class="o-wc" onclick="goToInstrument('${jsA(v4oE(s.code))}')">
      <div style="display:flex;align-items:center;gap:10px">${v4oAv(s.name,i)}<span class="o-nm">${v4oE(s.name)}<small>${v4oE(s.code)} · ${v4oE(s.sector||'—')}</small></span><span class="${tc}">${v4oE(tg)}</span></div>
      <div style="display:flex;align-items:baseline;gap:8px"><span class="o-big" style="font-size:24px;line-height:28px">${v3Fmt(s.price)}</span>${v4oTag(s.change_pct)}${lqLbl(s)}</div>
      ${line?`<svg viewBox="0 0 240 60" preserveAspectRatio="none" style="display:block;width:100%;height:60px" aria-hidden="true"><path d="${line} L240,60 L0,60 Z" fill="${up?'rgba(229,72,77,.08)':'rgba(24,169,87,.08)'}"/>${mal?`<path d="${mal}" fill="none" stroke="var(--t3)" stroke-width="1.4" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`:''}<path d="${line}" fill="none" stroke="var(--o-${up?'cu':'cd'})" stroke-width="1.8" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>
      <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--t3);margin-top:-6px"><span>近 20 日</span><span>距 20MA ${s.ma20_gap!=null?(s.ma20_gap>0?'+':'')+s.ma20_gap.toFixed(1)+'%':'—'}</span></div>`:'<div class="o-lbl">日線資料暫缺</div>'}
      ${s.pos52!=null?`<div><div style="display:flex;justify-content:space-between;font-size:11px;color:var(--t3);margin-bottom:7px"><span>52 週 ${v3Fmt(s.lo52)}</span><span>${v3Fmt(s.hi52)}</span></div><div class="o-pos"><i style="left:${s.pos52}%"></i></div></div>`:''}
      <div class="o-wm"><div>量比<b>${s.vol_ratio!=null?s.vol_ratio.toFixed(1)+'x':'—'}</b></div><div>外資<b class="${v3Cls(s.inst_foreign)}">${fi(s.inst_foreign)}</b></div><div>RSI<b>${s.rsi14??'—'}</b></div></div>
    </article>`;}).join('')}</div>`;
}
window.addEventListener('resize',()=>{if(_v4o.wl)v4oWlDraw();if(_x9.wl&&window._curPage==='watchlist')wl9Draw();});
// 自選股頁：全部自選股的走勢卡（與總覽同一支 API，不截前 8 檔）
async function wl9Load(){
  const el=document.getElementById('wl9-cards');if(!el)return;
  try{let r=await fetch('/api/my/watchlist?view=cards',{cache:'no-store'});if(r.status===503&&!(window._me&&_me.user))r=await fetch('/api/watchlist/cards',{cache:'no-store'});
    if(r.status===401||r.status===403){el.innerHTML=`<div class="o-empty"><b>登入後建立自己的自選股</b><p>自選股卡會顯示近 20 日走勢、52 週位置與量比。</p><button class="btn sm" onclick="memberBtn()">Google 登入</button></div>`;return;}
    if(!r.ok)throw new Error('http '+r.status);   // 12/16：伺服器錯誤不可當成「還沒有自選股」
    const j=await r.json();_x9.wl=j.items||[];}catch(e){if(_x9.wl&&_x9.wl.length){wl9Draw();el.insertAdjacentHTML('afterbegin','<div class="o-lbl">更新失敗，顯示上一次載入的自選股</div>');}else el.innerHTML='<div class="o-lbl">自選股載入失敗，稍後再試</div>';return;}
  wl9Draw();
}
function wl9Draw(){v4oWlDraw('wl9-cards','wl9-mt',_x9.wl||[],_x9.wv||'cards');}
// ★ 2026-12-09 站主核准「盤中即時報價 30 秒內」：盤中每 15 秒向 /api/quotes/live 要自選股的即時報價（只讀），
// 蓋上價格與漲跌並標報價時間；MIS 暫停時改用鉅亨備援，標「鉅亨備援」。後端只回「公開清單」（今日成交值前 100 檔）
// 與站主基本清單的代號，其他代號不回，卡片維持 5 分鐘快照（要求的代號不登記、不影響後端抓什麼）。
// 代號放在請求標頭，不放網址（網址可能進平台的請求日誌）。
// 某檔蓋過的報價 40 秒沒再收到（離開公開清單、來源被判定不可靠、報價過期或請求失敗）就逐檔換回原本的卡片資料，不留舊即時價。
// 13:30 起先把蓋過的報價逐檔換回原本的卡片資料，再重讀自選股卡；13:36、13:42 收盤快照存好後各再讀一次。報價日期不是今天時標日期。
const _lq={t:null,busy:false,mv:0,mx:0,rl:0,used:'',pc:{}};
function lqToday(){try{return new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'});}catch(e){return '';}}
function lqClock(){   // 台北時間：是否平日、當天第幾分鐘
  try{const p=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Taipei',weekday:'short',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date());
  const g=t=>p.find(x=>x.type===t).value;return {wd:!['Sat','Sun'].includes(g('weekday')),m:(+g('hour'))*60+(+g('minute'))};}catch(e){return {wd:false,m:-1};}}
function lqOpen(c){c=c||lqClock();return c.wd&&c.m>=540&&c.m<810;}   // 連續交易＋收盤集合競價（09:00～13:30）
function lqLbl(s){if(!s.lq_time)return '';const d=s.lq_date&&s.lq_date!==lqToday()?String(s.lq_date).slice(5).replace('-','/')+' ':'';
  return `<small style="display:block;font-size:11px;color:var(--t3);font-variant-numeric:tabular-nums">報價 ${v4oE(d+String(s.lq_time).slice(0,8))}${s.lq_src==='cnyes'?' · 鉅亨備援':''}</small>`;}
function lqMerge(items,q){let n=0;(items||[]).forEach(s=>{const h=q[s.code];if(!h||h.price==null)return;
  if(!s.lq_base)s.lq_base={price:s.price,change:s.change,change_pct:s.change_pct};   // 記下原本的卡片資料，撤回時換回
  s.price=h.price;s.change=h.change;s.change_pct=h.change_pct;s.lq_time=h.time;s.lq_date=h.date;s.lq_src=h.src;s.lq_at=Date.now();n++;});
  if(n)_lq.used=lqToday();return n;}
function lqDrop(items,q,all){const t=Date.now();let n=0;(items||[]).forEach(s=>{if(!s.lq_at||(!all&&(q[s.code]||t-s.lq_at<=40000)))return;
  const b=s.lq_base||{};s.price=b.price;s.change=b.change;s.change_pct=b.change_pct;
  delete s.lq_base;delete s.lq_at;delete s.lq_time;delete s.lq_date;delete s.lq_src;n++;});return n;}
function lqReload(pg,force){if(!force&&Date.now()-_lq.rl<60000)return;_lq.rl=Date.now();   // 重讀卡片最多每分鐘一次
  if(pg==='overview'){_lq.mv=0;v4oWatch();}else if(typeof wl9Load==='function'){_lq.mx=0;wl9Load();}}
function lqRedraw(){if(window._curPage==='overview')v4oWlDraw();else if(typeof _x9!=='undefined'&&document.getElementById('wl9-cards'))wl9Draw();}
async function lqTick(now){
  if(document.hidden)return;
  const pg=window._curPage;if(pg!=='overview'&&pg!=='watchlist')return;
  const ck=lqClock();
  if(!lqOpen(ck)){   // 收盤後：畫面上若還有盤中蓋上去的報價，重讀一次自選股卡（換回收盤資料，不讓競價前的價格留在畫面上）
    const td=lqToday(),x9w=typeof _x9!=='undefined'?_x9.wl:null;
    if(lqDrop(_v4o.wl,{},1)+lqDrop(x9w,{},1))lqRedraw();   // 先逐檔換回原本的卡片資料（重讀失敗也不留盤中價）
    const due=ck.wd&&_lq.used===td?[822,816].find(m0=>ck.m>=m0&&ck.m<m0+30):0;   // 13:36、13:42 收盤快照存好後各再讀一次
    if(due&&!_lq.pc[pg+td+due]){[816,822].forEach(m0=>{if(m0<=due)_lq.pc[pg+td+m0]=1;});lqReload(pg,true);}   // 每頁各自記；晚到只補最新一次（也取代一般重讀）
    else if((pg==='overview'&&_lq.mv)||(pg==='watchlist'&&_lq.mx))lqReload(pg);
    return;}
  if(_lq.busy)return;   // 盤中請求還沒回來：這一輪不再送（收盤換回與補讀在上面，不被卡住）
  if(!_v4o.wlAllAt||Date.now()-_v4o.wlAllAt>300000){if(!now&&!_v4o.wlLoading){_v4o.wlLoading=1;try{await v4oWatch();}finally{_v4o.wlLoading=0;}}return;}   // 清單每 5 分鐘重讀一次（失敗、未登入也是 5 分鐘後才再試）
  // 只要求畫面上看得到的：總覽頁是 8 張卡，自選股頁是整份清單（最多 60 檔）
  const wlp=pg==='watchlist'&&typeof _x9!=='undefined'&&(_x9.wl||[]).length,items=wlp?_x9.wl:(_v4o.wl||[]);
  const cs=items.map(s=>s.code).filter(Boolean).slice(0,60);
  if(!cs.length)return;
  _lq.busy=true;
  try{let q={},open=true;
    const ac=new AbortController(),tm=setTimeout(()=>ac.abort(),12000);   // 12 秒沒回就放棄這一輪
    try{const r=await fetch('/api/quotes/live',{cache:'no-store',headers:{'X-LQ-Codes':cs.join(',')},signal:ac.signal});
      if(r.ok){const j=await r.json();
        if(!!(j&&j.restricted)){clearInterval(_lq.t);_lq.t=null;return;}   // 12/22 OWNER-1222-MIS-OWNER-ONLY：會員不輪詢盤中報價
        open=!!(j&&j.market_open);q=(open&&j.quotes)||{};}}catch(e){}finally{clearTimeout(tm);}
    if(!open||!lqOpen(lqClock()))return;   // 收盤集合競價：保留競價前最後一筆（已標報價時間），13:30 起換回收盤資料；13:30 前送出、之後才回來的回應不套用
    const x9w=typeof _x9!=='undefined'?_x9.wl:null;
    const nd=lqDrop(_v4o.wl,q)+lqDrop(x9w,q);
    let nm=0;if(lqMerge(_v4o.wl,q)){_lq.mv=1;nm++;}if(x9w&&lqMerge(x9w,q)){_lq.mx=1;nm++;}
    if(nd||nm)lqRedraw();
  }finally{_lq.busy=false;}
}
if(!_lq.t)_lq.t=setInterval(()=>lqTick(false),15000);   // 每 15 秒問一次（後端每 30 秒更新一輪；問得比更新勤，畫面最多晚約 15 秒，請求只讀記憶體）
// ★ 2026-11-30 自選股頁 v5：右側「自選股動態」（官方重大訊息／訊號／到價提醒）、每列公告標記、點列展開詳情
const _wlx={row:null,news:null,newsAt:0,lv:'all',days:30,code:null,tab:'news',t:null};
const WLX_LV={high:['高風險','high'],medium:['留意','medium'],low:['一般','low']};
function wlxTab(t){const w=document.getElementById('wlx');if(w)w.dataset.tab=t;
  document.querySelectorAll('#wlx-sw button').forEach(b=>{const on=b.dataset.t===t;b.classList.toggle('on',on);b.setAttribute('aria-selected',on);});}
function wlxFeedTab(t){_wlx.tab=t;document.querySelectorAll('#wlx-ft .tab').forEach(b=>b.classList.toggle('on',b.dataset.f===t));
  ['news','sig','alert'].forEach(k=>{const el=document.getElementById('wlx-p-'+k);if(el)el.hidden=k!==t;});
  if(t==='alert'){try{renderMyAlerts().then(()=>{const c=document.getElementById('my-alerts-card'),h=document.getElementById('wlx-alert-hint');if(h)h.hidden=!!(c&&c.innerHTML.trim());});}catch(e){}}}
function wlxRow(code){_wlx.row=_wlx.row===code?null:code;try{mwDraw(true);}catch(e){}}
// 公告資料：一次抓 90 天，畫面依天數／等級篩選；每 5 分鐘更新（後端每 15 分鐘巡檢官方來源）
async function wlnLoad(force){
  const now=Date.now();if(!force&&_wlx.news&&now-_wlx.newsAt<300000){wlxNewsDraw();return;}
  const g=_sessGen;
  try{let r=await fetch('/api/my/watchlist/news?days=90',{cache:'no-store'});if(r.status===503&&!(window._me&&_me.user))r=await fetch('/api/watchlist/news?days=90',{cache:'no-store'});
    if(g!==_sessGen)return;
    if(r.status===401||r.status===403){_wlx.news={codes:[],news:[],_auth:true};}
    else{if(!r.ok)throw new Error(r.status);const j=await r.json();if(g!==_sessGen)return;_wlx.news=j;}
    _wlx.newsAt=now;}catch(e){if(g!==_sessGen)return;_wlx.news={codes:[],news:[],_err:true};}
  wlxNewsDraw();try{mwDraw(true);}catch(e){}
  clearInterval(_wlx.t);_wlx.t=setInterval(()=>{if(!document.hidden&&window._curPage==='watchlist')wlnLoad(true);},300000);
}
function _wlxDaysAgo(d){return Math.round((Date.parse(new Date(Date.now()+8*3600e3).toISOString().slice(0,10))-Date.parse(d))/864e5);}
function _wlxRecent(code,days){return ((_wlx.news||{}).news||[]).filter(x=>x.code===code&&_wlxDaysAgo(x.date)<=days);}
function wlxBadge(code){
  const it=_wlxRecent(code,7);if(!it.length)return '';
  const lv=it.some(x=>x.level==='high')?'high':it.some(x=>x.level==='medium')?'medium':'low';
  return `<span class="wlx-nb ${lv}" title="近 7 天 ${it.length} 則重大訊息" onclick="event.stopPropagation();wlxShowCode('${escA(code)}')">公告 ${it.length}</span>`;}
function wlxShowCode(code){_wlx.code=code;_wlx.days=Math.max(_wlx.days,30);wlxFeedTab('news');wlxTab('feed');wlxNewsDraw();
  const s=document.querySelector('.wlx-side');if(s&&window.innerWidth>1100)s.scrollIntoView({block:'nearest',behavior:'smooth'});}
function wlxSpark(r){const sp=(r.spark||[]).map(Number).filter(v=>!isNaN(v));if(sp.length<2)return '—';
  const lo=Math.min(...sp),hi=Math.max(...sp),w=96,h=26,pad=2,k=(h-2*pad)/((hi-lo)||1);
  const pts=sp.map((v,i)=>`${(i/(sp.length-1)*w).toFixed(1)},${(h-pad-(v-lo)*k).toFixed(1)}`).join(' ');
  const up=sp[sp.length-1]>=sp[0];
  return `<svg class="wlx-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="近 20 日收盤${up?'上漲':'下跌'}"><polyline points="${pts}" fill="none" stroke="${up?'var(--up)':'var(--down)'}" stroke-width="1.6" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>`;}
function wlxSummary(items){
  const up=items.filter(r=>(r.change_pct||0)>0).length,dn=items.filter(r=>(r.change_pct||0)<0).length,na=items.filter(r=>r.change_pct==null).length;
  const sig=items.filter(r=>r.signal).length,fl=items.filter(r=>(r.flags||[]).length).length;
  const nw=((_wlx.news||{}).news||[]).filter(x=>_wlxDaysAgo(x.date)<=7&&items.some(r=>r.code===x.code));
  const hi=nw.filter(x=>x.level==='high').length;
  return `<div class="wlx-sum" aria-label="清單摘要"><span>共 <b>${items.length}</b> 檔</span><span>上漲 <b class="up">${up}</b></span><span>下跌 <b class="dn">${dn}</b></span>${na?`<span>無報價 <b>${na}</b></span>`:''}<span>有效訊號 <b>${sig}</b></span>${fl?`<span>交易警示 <b style="color:var(--alert)">${fl}</b></span>`:''}<span>近 7 天公告 <b>${nw.length}</b>${hi?`（高風險 <b style="color:var(--alert)">${hi}</b>）`:''}</span></div>`;}
function wlxDetail(r){
  const nw=_wlxRecent(r.code,30).slice(0,3);
  const nl=nw.length?nw.map(x=>`<div class="nw"><span class="dt">${escH(x.date.slice(5))}</span><span class="wlx-nb ${WLX_LV[x.level]?WLX_LV[x.level][1]:'low'}" style="margin:0">${escH(x.category)}</span><span>${escH(x.subject)}</span></div>`).join('')
    +(_wlxRecent(r.code,90).length>nw.length?`<a href="#" onclick="event.stopPropagation();wlxShowCode('${escA(r.code)}');return false">看全部公告 →</a>`:'')
    :`<div class="mut">近 30 天沒有重大訊息公告${(_wlx.news||{})._err?'（公告來源暫時讀不到，不代表沒有）':''}</div>`;
  const spark=(r.spark||[]).length>1?`<div style="display:flex;align-items:center;gap:10px"><span class="mut">近 20 日</span>${wlxSpark(r)}${r.ma20_gap!=null?`<span class="mut">距 20MA ${_sg(r.ma20_gap,1)}%</span>`:''}</div>`:'';
  const fd=(r.flag_details||[]);
  const fl=fd.length?`<div class="wlx-warn"><b>⚠️ 交易警示</b>${fd.map(f=>`<div class="wf ${f.level==='fail'?'fail':'warn'}"><div><span class="wlx-ft ${f.level==='fail'?'fail':'warn'}">${escH(f.label)}</span>${f.period?` <span class="mut">${escH(f.period)}</span>`:''}</div>${f.reason?`<div>原因：${escH(f.reason)}</div>`:''}${f.measures?`<div>措施：${escH(f.measures)}</div>`:''}${f.detail?`<details><summary>官方公告全文</summary><pre>${escH(f.detail)}</pre></details>`:''}</div>`).join('')}</div>`:'';
  return `<div class="wlx-d" onclick="event.stopPropagation()">${fl}${spark}<div><b style="font-size:13px">重大訊息</b>${nl}</div>
    <div class="acts"><button class="btn sm" onclick="goToInstrument('${jsA(esc2(r.code))}')">個股研究 →</button><button class="btn sm" onclick="mwAlertOpen('${esc2(r.code)}','${escA(r.name||'')}',${r.price!=null?r.price:"''"})">到價提醒</button><button class="btn sm" onclick="mwRemove('${jsA(esc2(r.code))}')">從清單移除</button></div></div>`;}
function wlxFlagTags(r){const fd=r.flag_details||[];if(!fd.length)return '';
  return fd.map(f=>`<span class="wlx-ft ${f.level==='fail'?'fail':'warn'}" title="${escA((f.period?f.period+'　':'')+(f.reason||''))}">${escH(f.label)}</span>`).join('');}
function wlxWarnBlock(){
  const it=((_mw.data||{}).items||[]).filter(r=>(r.flag_details||[]).length);if(!it.length)return '';
  return `<div class="wlx-warnbox" role="alert"><b>⚠︎ 警示中（${it.length} 檔）</b>${it.map(r=>(r.flag_details||[]).map(f=>`<div class="wf" style="cursor:pointer" onclick="wlxTab('list');wlxRowOpen('${escA(r.code)}')"><div><span class="wlx-ft ${f.level==='fail'?'fail':'warn'}">${escH(f.label)}</span> <b>${escH(r.name||r.code)}</b> <span class="mut">${escH(r.code)}${f.period?' · '+escH(f.period):''}</span></div>${f.reason?`<div class="mut" style="overflow-wrap:anywhere">原因：${escH(f.reason)}</div>`:''}</div>`).join('')).join('')}</div>`;}
function wlxRowOpen(code){_wlx.row=code;try{mwDraw(true);}catch(e){}}
function wlxSetLv(v){_wlx.lv=v;wlxNewsDraw();}
function wlxSetDays(v){_wlx.days=v;wlxNewsDraw();}
function wlxClearCode(){_wlx.code=null;wlxNewsDraw();}
function wlxToggleDetail(i){_wlx['o'+i]=!_wlx['o'+i];wlxNewsDraw();}
function wlxNewsDraw(){
  const el=document.getElementById('wlx-p-news'),mt=document.getElementById('wlx-fmt'),j=_wlx.news;if(!el)return;
  if(!j){el.innerHTML='<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i></div>';return;}
  if(j._auth){el.innerHTML='<div class="o-lbl" style="padding:8px 0">登入並建立自選股後，這裡會列出自選股的重大訊息公告</div>';return;}
  if(j._err){el.innerHTML='<div class="o-lbl" style="padding:8px 0">重大訊息暫時讀不到，稍後再試（不代表沒有公告）</div>';return;}
  let rows=(j.news||[]).filter(x=>_wlxDaysAgo(x.date)<=_wlx.days);
  if(_wlx.lv==='need')rows=rows.filter(x=>x.level!=='low');else if(_wlx.lv==='high')rows=rows.filter(x=>x.level==='high');
  if(_wlx.code)rows=rows.filter(x=>x.code===_wlx.code);
  const recentN=(j.news||[]).filter(x=>_wlxDaysAgo(x.date)<=7&&x.level!=='low').length,swn=document.getElementById('wlx-swn');if(swn)swn.textContent=recentN?String(recentN):'';
  const ok=((j.last_poll||{}).ok)||{},bad=Object.keys(ok).filter(k=>!ok[k]);
  if(mt)mt.textContent=(j.archive_since?`公告存檔自 ${j.archive_since} 起`:'公告存檔剛開始累積')+(bad.length?` · ⚠️ ${bad.join('、')}來源上次讀取失敗`:'');
  const chip=(v,l,on,fn)=>`<button class="wlx-chip${on?' on':''}" onclick="${fn}(${typeof v==='string'?`'${v}'`:v})">${l}</button>`;
  const head=`<div class="wlx-chips">${chip('all','全部',_wlx.lv==='all','wlxSetLv')}${chip('need','需留意',_wlx.lv==='need','wlxSetLv')}${chip('high','高風險',_wlx.lv==='high','wlxSetLv')}<span style="flex:1"></span>${[7,30,90].map(d=>chip(d,d+' 天',_wlx.days===d,'wlxSetDays')).join('')}</div>`
    +(_wlx.code?`<div class="wlx-chips"><button class="wlx-chip on" onclick="wlxClearCode()">只看 ${escH(_wlx.code)} ✕</button></div>`:'');
  if(!(j.codes||[]).length){el.innerHTML=wlxWarnBlock()+head+'<div class="o-lbl" style="padding:8px 0">還沒有自選股，加入後這裡會列出它們的重大訊息</div>';return;}
  if(!rows.length){el.innerHTML=wlxWarnBlock()+head+`<div class="o-lbl" style="padding:8px 0">近 ${_wlx.days} 天沒有${_wlx.lv==='all'?'':'符合篩選的'}重大訊息公告</div>`;return;}
  el.innerHTML=wlxWarnBlock()+head+rows.slice(0,120).map((x,i)=>{const L=WLX_LV[x.level]||WLX_LV.low,op=_wlx['o'+i];
    return `<div class="wlx-it"><div class="when">${escH(x.date.slice(5))}<br>${escH((x.time||'').slice(0,5))}</div><div class="wlx-ib">
      <div class="hd"><b style="font-size:13px;cursor:pointer" onclick="goToInstrument('${jsA(escA(x.code))}')">${escH(x.name)}</b><span class="mut" style="font-size:12px">${escH(x.code)}·${escH(x.market)}</span><span class="wlx-nb ${L[1]}" style="margin:0">${L[0]}</span><span class="o-tag">${escH(x.category)}</span></div>
      <div class="sj">${escH(x.subject)}</div>
      ${x.detail?`<button class="btn sm" style="margin-top:6px" onclick="wlxToggleDetail(${i})">${op?'收合說明':'看說明'}</button>`:''}
      ${op&&x.detail?`<pre style="white-space:pre-wrap;overflow-wrap:anywhere;font:12px/19px var(--sans);color:var(--t2);background:var(--s2);border-radius:10px;padding:10px;margin:6px 0 0">${escH(x.detail)}</pre>`:''}
    </div></div>`;}).join('')+'<div class="o-lbl" style="margin-top:8px">來源：證交所（上市）、櫃買中心（上櫃）官方每日重大訊息。分類依公告主旨的關鍵字自動判斷，僅供參考；詳細內容以公開資訊觀測站為準。</div>';}
function wlxSigDraw(){
  const el=document.getElementById('wlx-p-sig');if(!el)return;
  const it=document.documentElement.classList.contains('is-owner')?((_mw.data||{}).items||[]).filter(r=>r.signal):[];   /* 2026-12-07 隱私方案 B：訊號只給站主 */
  el.innerHTML=it.length?it.map(r=>`<div class="wlx-it" style="cursor:pointer" onclick="goToInstrument('${jsA(esc2(r.code))}')"><div class="wlx-ib"><div class="hd"><b style="font-size:13px">${esc2(r.name||r.code)}</b><span class="mut" style="font-size:12px">${esc2(r.code)}</span><span class="sig-badge ${esc2(r.signal.direction)}">${r.signal.direction==='buy'?'做多':'做空'} ${esc2(r.signal.score)}</span></div><div class="sj mut">目前有效訊號，點開看進場、停損與停利</div></div></div>`).join('')+`<a href="#" onclick="go('signals');return false" style="font-size:13px">今日訊號 →</a>`
    :'<div class="o-lbl" style="padding:8px 0">這個清單目前沒有有效訊號</div>';}
function wl9View(v){_x9.wv=v;document.querySelectorAll('#wl9-v .tab').forEach(b=>b.classList.toggle('on',b.dataset.v===v));wl9Draw();}


// ===== 2026-10-28 v9：總覽「市場脈動」=====
// 只用站內已抓的免費官方資料；每個數字都附日期，日期不同就分開標示，不混算。
/* 12/26 S15：五個來源各自到、各自畫，一個慢的不再擋住整塊；重新整理時等齊了才換，避免閃回「載入中」。
   較早一輪晚到的結果（序號對不上）不蓋掉較新的畫面 */
let _v9pSeq=0;
async function v9Pulse(){
  const el=document.getElementById('v9p-b');if(!el)return;
  const my=++_v9pSeq,first=!el.querySelector('.v9p-grid'),R=[null,null,null,null,null],pend=new Set([0,1,2,3,4]);
  const draw=()=>{if(my===_v9pSeq&&el.isConnected)v9PulseDraw(el,R,pend);};
  await Promise.all([['/api/market',60e3],['/api/market/breadth',120e3],['/api/taifex',600e3],['/api/market/turnover',600e3],['/api/index/history?months=1',600e3]]
    .map(([u,t],i)=>x6Get(u,t).catch(()=>null).then(v=>{R[i]=v;pend.delete(i);if(first&&pend.size)draw();})));
  draw();
}
function v9PulseDraw(el,[mk,br,tf,to,ih],pend){
  const LD='<div class="v9p-sub">載入中…</div>',nov=i=>pend.has(i)?'…':'—';
  const md=d=>d?String(d).replace(/^(\d{4})-?(\d{2})-?(\d{2}).*/,'$2/$3'):'';
  const I=(mk&&mk.index)||{},tw=I.twii||{},tp=I.tpex||{},fg=(mk&&mk.foreign)||{},am=fg.amounts||{},mg=(mk&&mk.margin)||{},rg=(mk&&mk.regime)||{};
  const H=((ih&&ih.series)||[]),hl=H[H.length-1]||{},hp=H[H.length-2]||{};
  const ixC=hl.c!=null?hl.c:tw.price,ixP=hl.c!=null?hp.c:tw.prev,ixCh=ixC!=null&&ixP?(ixC-ixP)/ixP*100:tw.chg,ixD=hl.d||'';
  const sc=mk&&mk.sentiment_score!=null?+mk.sentiment_score:null,sz=(mk&&mk.sentiment_zh)||'';
  const yi=v=>v==null?null:v/1e8,bOk=o=>!!o&&o.covered>0&&((o.advancers||0)+(o.decliners||0)+(o.unchanged||0))>0,tse=bOk(br&&br.tse)?br.tse:{},otc=bOk(br&&br.otc)?br.otc:{};
  // 一句話重點（只拼接實際數字）
  const bits=[];
  if(ixC!=null)bits.push(`加權${ixD?' '+md(ixD):''}收 <b>${v5F(ixC,2)}</b>（<span class="${v5C(ixCh)}">${v5SP(ixCh,2)}</span>）`);
  if(am.foreign!=null)bits.push(`外資${+am.foreign>=0?'買超':'賣超'} <b>${v5F(Math.abs(yi(am.foreign)),1)} 億</b>`);
  if(otc.advancers!=null)bits.push(`上櫃漲 ${otc.advancers}／跌 ${otc.decliners}`);
  if(sc!=null)bits.push(`市場情緒 <b>${sc}</b>（${v5E(sz)}）`);
  // 1. 情緒儀表
  const ang=sc==null?null:Math.PI*(1-Math.max(0,Math.min(100,sc))/100),R=62,cx=80,cy=76;
  const arc=(a0,a1)=>`M${(cx+R*Math.cos(a0)).toFixed(1)},${(cy-R*Math.sin(a0)).toFixed(1)} A${R},${R} 0 0 1 ${(cx+R*Math.cos(a1)).toFixed(1)},${(cy-R*Math.sin(a1)).toFixed(1)}`;
  const _P3=_pal(),gz=[[Math.PI,Math.PI*.8,_P3.d],[Math.PI*.8,Math.PI*.6,_P3.dm],[Math.PI*.6,Math.PI*.4,'#c9c9c4'],[Math.PI*.4,Math.PI*.2,_P3.um],[Math.PI*.2,0,_P3.u]];
  const gauge=`<svg viewBox="0 0 160 92" class="v9p-g" role="img" aria-label="市場情緒 ${sc??'—'}">${gz.map(([a,b,c])=>`<path d="${arc(a,b)}" stroke="${c}"/>`).join('')}${ang!=null?`<line x1="${cx}" y1="${cy}" x2="${(cx+(R-14)*Math.cos(ang)).toFixed(1)}" y2="${(cy-(R-14)*Math.sin(ang)).toFixed(1)}" class="nd"/><circle cx="${cx}" cy="${cy}" r="4.5" class="nd"/>`:''}</svg>`;
  const c1=pend.has(0)?`<div class="v9p-c"><div class="o-lbl">市場情緒（0 恐慌～100 樂觀）</div>${LD}</div>`:`<div class="v9p-c"><div class="o-lbl">市場情緒（0 恐慌～100 樂觀）</div>${gauge}<div class="v9p-gv"><b>${sc??'—'}</b><span>${v5E(sz)||'—'}</span></div><div class="v9p-sub">${rg.available?`${rg.trend==='bullish'?'多頭':'空頭'}排列 · 20MA ${v5F(rg.ma20,0)} / 60MA ${v5F(rg.ma60,0)}`:'均線資料暫缺'}</div></div>`;
  // 2. 漲跌家數（上市、上櫃各自標日期）
  const bd=(n,o)=>{if(o.advancers==null)return `<div class="v9p-br"><div class="v9p-bh"><span>${n}</span><span>資料更新中</span></div><div class="o-bar" style="height:10px;background:var(--s2)"></div></div>`;const t=(o.advancers||0)+(o.unchanged||0)+(o.decliners||0)||1;
    return `<div class="v9p-br"><div class="v9p-bh"><span>${n} <small>${md(o.quote_date)}</small></span><span><span class="up">漲停 ${o.limit_up??0}</span> · <span class="down">跌停 ${o.limit_down??0}</span></span></div><div class="o-bar" style="height:10px"><i style="flex:${o.advancers};background:var(--o-cu)"></i><i style="flex:${o.unchanged||0};background:var(--s3)"></i><i style="flex:${o.decliners};background:var(--o-cd)"></i></div><div class="v9p-bn"><span class="up">漲 ${o.advancers}</span><span>平 ${o.unchanged||0}</span><span class="down">跌 ${o.decliners}</span><span>${v5FP(o.advancers/t*100,0)} 上漲</span></div></div>`;};
  const c2=`<div class="v9p-c"><div class="o-lbl">漲跌家數</div>${pend.has(1)?LD:bd('上市',tse)+bd('上櫃',otc)}</div>`;
  // 3. 三大法人（金額，億元）
  const rows=[['外資',am.foreign],['投信',am.trust],['自營商',am.dealer]].map(([n,v])=>[n,yi(v)]),mx=Math.max(1,...rows.map(r=>Math.abs(r[1]||0)));
  const c3=`<div class="v9p-c"><div class="o-lbl">三大法人買賣超 <small>${md(fg.date)} · 億元</small></div>${pend.has(0)?LD:am.foreign==null?'<div class="v9p-sub">資料暫缺</div>':rows.map(([n,v])=>`<div class="v9p-fl"><span>${n}</span><div class="v9p-dv"><i class="${v>=0?'p':'n'}" style="width:${(Math.abs(v||0)/mx*50).toFixed(1)}%"></i></div><b class="${v5C(v)}">${v5S(v,1)}</b></div>`).join('')+`<div class="v9p-tot"><span>合計</span><b class="${v5C(yi(am.total))}">${v5S(yi(am.total),1)} 億</b></div>`}</div>`;
  // 4. 期貨與資金
  const it=(tf&&tf.items)||{},ft=it['外資及陸資']||{},tr=it['投信']||{},pcr=(tf&&tf.pcr)||{};
  /* 2026-12-06（Codex）：前 5 日均要 5 天都有值才算；缺值不當 0、天數不足顯示「—」 */const tv=((to&&to.days)||[]),tl=tv[tv.length-1],t5=tv.slice(-6,-1),avg5=t5.length===5&&t5.every(x=>x&&v5Num(x.value)!=null)?t5.reduce((a,x)=>a+v5Num(x.value),0)/5:null;
  const kv=(l,v,s2,c)=>`<div class="v9p-kv"><span>${l}</span><b class="${c||''}">${v}</b><small>${s2||''}</small></div>`;
  const c4=`<div class="v9p-c"><div class="o-lbl">期貨與資金</div><div class="v9p-kvs">${kv('外資台指淨未平倉',tf&&tf.foreign_equiv_net_oi!=null?v5S(tf.foreign_equiv_net_oi,0)+' 口':nov(2),md(tf&&tf.date),v5C(tf&&tf.foreign_equiv_net_oi))}${kv('投信台指淨未平倉',tr.equiv_net_oi!=null?v5S(tr.equiv_net_oi,0)+' 口':nov(2),md(tf&&tf.date),v5C(tr.equiv_net_oi))}${kv('選擇權 P/C（未平倉）',pcr.oi_ratio!=null?v5FP(pcr.oi_ratio,1):nov(2),md(pcr.date))}${kv('融資餘額（上市）',mg.balance?v5F(mg.balance/1e5,0)+' 億':nov(0),mg.chg_pct!=null&&mg.balance?'日 '+v5SP(mg.chg_pct,2):'',v5C(mg.chg_pct))}${kv('成交金額（上市）',tl&&v5Num(tl.value)!=null?v5F(v5Num(tl.value)/1e8,0)+' 億':nov(3),(tl&&v5Num(tl.value)!=null?md(tl.d)+' · ':'')+'5 日均 '+(avg5!=null?v5F(avg5/1e8,0)+' 億':'—'))}</div></div>`;
  const mt=document.getElementById('v9p-mt');if(mt&&!pend.has(0))mt.textContent=x6SrcNote(mk);
  el.innerHTML=(bits.length?`<div class="v9p-sum"><span class="o-tag solid-${(ixCh||0)>=0?'up':'dn'}">今日重點</span><p>${bits.join('，')}。</p></div>`:'')+`<div class="v9p-grid">${c1}${c2}${c3}${c4}</div>`;
}
/* 2026-12-04 設計觀察員 #25：左側選單捲動提示（只在確實有被遮住的項目時加淡出） */
(function(){const f=()=>{const el=document.querySelector('.side-scroll');if(!el)return;el.classList.toggle('more-below',el.scrollHeight-el.clientHeight-el.scrollTop>4);};
  const bind=()=>{const el=document.querySelector('.side-scroll');if(!el)return;el.addEventListener('scroll',f,{passive:true});window.addEventListener('resize',f,{passive:true});f();setTimeout(f,1500);};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',bind);else bind();})();
/* 2026-12-04 財經觀察員 #16：來源照實寫——官方抓不到改用 FinMind 轉載時標出是哪幾項；情緒分數含 Yahoo 美國 VIX（非官方延遲報價） */
function x6SrcNote(mk){const fm=[];if(mk&&mk.foreign&&mk.foreign.source==='finmind')fm.push('三大法人金額');if(mk&&mk.margin&&mk.margin.source==='finmind')fm.push('融資');
  return '資料來源：證交所、櫃買中心、期交所'+(fm.length?'（'+fm.join('、')+'本次經 FinMind 轉載官方數字）':'')+'；情緒分數含美國 VIX（Yahoo Finance 延遲報價，非官方）。每格標註資料日期';}
