/*lazy:start mkt*/
// ===== 12/27 市場總覽、排行榜的新區塊（主程式在 34-radar-market.js） =====
/* 期交所資料的來源狀態（從已移除的隱藏區塊搬來）：沿用前次、當日還沒公布、改用 FinMind，都寫在日期旁 */
function m6TxNote(tx){if(!tx||!tx.date)return '';const m=m6TpeMin(),late=m!=null&&m>=900&&String(tx.date).slice(0,10)<x7Today();
  return ((tx.stale||[]).length?'（期交所這次沒回資料，沿用上一次取得的數字）':late?'（今日資料尚未公布）':'')+(tx.source==='finmind'?' · 期交所尚未更新，改用 FinMind':'');}

/* 期交所資料只進不退（從已移除的隱藏區塊搬來，規則不變）：
   - 日期晚於今天的不採用；比畫面上已顯示的舊、或這次沒有期貨資料，就沿用已顯示的那份。
   - 選擇權、P/C 比（連同它的 5 日變化）、大額交易人各自比日期：這次較舊或沒帶到，那一項沿用已顯示的；日期不明的選擇權不顯示。
   同一個網址的讀取由 x6Get 合併成一次，所以同一天不會有兩個回應互相蓋。 */
var _m6Tx=null;
function m6TxKeep(tx){
  const td=x7Today(),day=x=>{const s=String(x||'').slice(0,10);return s&&s<=td?s:'';},P=_m6Tx;
  const d=tx&&!tx.error&&tx.items?day(tx.date):'';
  if(!d)return P||(tx&&tx.items?null:tx);
  if(P&&d<day(P.date))return P;
  const n={...tx},leg=(o,at)=>o?day(at):'';
  const take=(now,old,use,drop)=>{if(old&&(!now||now<old))use();else if(!now)drop();};
  const pd=P||{};
  take(leg(n.options,n.options_date),leg(pd.options,pd.options_date),()=>{n.options=pd.options;n.options_date=pd.options_date;},()=>{n.options=null;n.options_date=null;});
  take(leg(n.pcr,(n.pcr||{}).date),leg(pd.pcr,(pd.pcr||{}).date),()=>{n.pcr=pd.pcr;if(pd.pcr_chg_5d!==undefined)n.pcr_chg_5d=pd.pcr_chg_5d;else delete n.pcr_chg_5d;},()=>{n.pcr=null;delete n.pcr_chg_5d;});
  take(leg(n.large,(n.large||{}).date),leg(pd.large,(pd.large||{}).date),()=>{n.large=pd.large;},()=>{n.large=null;});
  return (_m6Tx=n);
}

/* ---------- 排行榜：條件篩選 ----------
   全市場（上市＋上櫃）照條件找，不受「榜上前 20 名」限制。排序由後端做，所以列出的就是符合條件裡排最前面的 100 檔。
   只用官方行情既有欄位；技術指標不在這裡算。 */
var _k6f={q:'',sec:'',size:'',lo:'',hi:'',vol:'',sort:'chg_desc',d:null,err:null,busy:0,seq:0};
const K6F_SORT=[['chg_desc','漲幅大到小'],['chg_asc','跌幅大到小'],['val_desc','成交值大到小'],['vol_desc','成交量大到小']];
const K6F_BK={cnyes:'鉅亨',yahoo:'Yahoo',fugle:'富果'};
function k6fHtml(secs){const f=_k6f,opt=(L,v)=>L.map(([k,n])=>`<option value="${v5E(k)}"${k===v?' selected':''}>${v5E(n)}</option>`).join('');
  return `<form class="k6-ff" onsubmit="event.preventDefault();k6fRun()">
    <label>代號或名稱<input id="k6f-q" type="search" autocomplete="off" value="${v5E(f.q)}" placeholder="不限"></label>
    <label>類股<select id="k6f-sec">${opt([['','全部'],...secs.map(s=>[s,secS(s)])],f.sec)}</select></label>
    <label>規模<select id="k6f-size">${opt([['','全部'],['大型股','大型股'],['中型股','中型股'],['小型股','小型股'],['ETF','ETF']],f.size)}</select></label>
    <label>漲跌幅至少（%）<input id="k6f-lo" type="number" inputmode="decimal" step="0.1" value="${v5E(f.lo)}" placeholder="例 3"></label>
    <label>漲跌幅最多（%）<input id="k6f-hi" type="number" inputmode="decimal" step="0.1" value="${v5E(f.hi)}" placeholder="不限"></label>
    <label>成交量至少（張）<input id="k6f-vol" type="number" inputmode="numeric" min="0" step="1" value="${v5E(f.vol)}" placeholder="不限"></label>
    <label>排序<select id="k6f-sort">${opt(K6F_SORT,f.sort)}</select></label>
    <div class="k6-fb"><button type="submit" class="btn primary">篩選</button><button type="button" class="btn" onclick="k6fReset()">清除條件</button></div></form>`;}
function k6fRead(){[['q','q'],['sec','sec'],['size','size'],['lo','lo'],['hi','hi'],['vol','vol'],['sort','sort']].forEach(([k,id])=>{const e=document.getElementById('k6f-'+id);if(e)_k6f[k]=String(e.value||'').trim();});}
function k6fReset(){Object.assign(_k6f,{q:'',sec:'',size:'',lo:'',hi:'',vol:'',sort:'chg_desc',d:null,err:null});_k6f.seq++;_k6f.busy=0;setHtml('k6-fl','');k6Draw();}
async function k6fRun(){k6fRead();const f=_k6f,p=new URLSearchParams(),my=++f.seq;
  [['q','q'],['sector','sec'],['size_cat','size'],['min_chg_pct','lo'],['max_chg_pct','hi'],['min_volume_lots','vol'],['sort','sort']].forEach(([k,v])=>{if(f[v]!=='')p.set(k,f[v]);});
  p.set('limit','100');f.busy=1;f.err=null;k6fPaint();
  try{const r=await fetch('/api/screener?'+p.toString(),{cache:'no-store'});let j=null;try{j=await r.json();}catch(e){}
    if(my!==f.seq)return;if(!r.ok||!j||j.error)throw new Error((j&&r.status===400&&j.error)||'');f.d=j;}
  catch(e){if(my!==f.seq)return;f.d=null;f.err=(e&&e.name==='Error'&&e.message)||'資料暫時無法讀取';}
  f.busy=0;k6fPaint();}
/* 只重畫結果，不動表單：正在輸入的欄位不會失焦 */
function k6fPaint(){const el=document.getElementById('k6f-out');if(el)el.innerHTML=k6fOut();}
function k6fDate(m){m=m||{};const own=document.documentElement.classList.contains('is-owner');
  if(own&&m.intraday&&m.intraday.active)return m.intraday.final?'今日收盤快照':'盤中快照';
  if(m.dates_mismatch)return `上市 ${x6Md(m.tse_quote_date)||'—'}、上櫃 ${x6Md(m.otc_quote_date)||'—'} 收盤`;
  return m.quote_trading_date?x6Md(m.quote_trading_date)+' 收盤':'資料日期 —';}
function k6fOut(){const f=_k6f;
  if(f.busy)return '<div class="skel-wrap" role="status" aria-label="篩選中"><i class="skel"></i><i class="skel s2"></i><i class="skel s3"></i></div>';
  if(f.err)return failBox('篩選失敗',v5E(f.err)+'。這不代表沒有符合條件的股票。','k6fRun()');
  if(!f.d)return v5Empty('設定條件後按「篩選」','例：類股選半導體、漲跌幅至少 3%。範圍是全部上市與上櫃股票。');
  const L=f.d.items||[],n=v5Num(f.d.total_matched)??L.length,ds=k6fDate(f.d.data_sources);
  if(!L.length)return f.d.empty_reason==='no_universe_data'||f.d.empty_reason==='sector_data_unavailable'?failBox('資料暫時不齊',(f.d.empty_reason==='sector_data_unavailable'?'類股分類':'行情')+'資料這次沒有取到，不代表沒有符合條件的股票。','k6fRun()'):v5Empty('沒有符合條件的股票',v5E(ds)+'。可以放寬條件再試。');
  return `<div class="o-lbl" role="status" style="margin-bottom:8px">共 ${v5F(n,0)} 檔符合${n>L.length?`，列出排序最前面的 ${L.length} 檔`:''} · ${v5E(ds)}</div><div class="x-sc"><table class="r-t k6-t k6-f"><thead><tr><th style="width:40px">#</th><th>股票</th><th>價格</th><th class="k">漲跌幅</th><th class="c">成交量（張）</th><th></th></tr></thead><tbody>${L.map((r,i)=>{const c=jsA(v5E(r.code));
    return `<tr><td><span class="k6-rn">${i+1}</span></td><td><span role="link" tabindex="0" style="display:block;cursor:pointer" onclick="goToInstrument('${jsA(v5E(r.code))}')" onkeydown="rowKey(event)"><b style="font-weight:500;color:var(--ink)">${v5E(r.name)}</b><small style="display:block;font:400 11px var(--mono);color:var(--t3)">${v5E(r.code)} · ${v5E(secS(r.sector||''))}${r.market==='OTC'?' · 櫃':''}${K6F_BK[r.live_source]?' · '+K6F_BK[r.live_source]+' 備援價':''}${r.is_disposal_or_attention?' · <span style="color:var(--alert)">處置／注意</span>':''}</small></span></td><td>${v5F(r.close)}</td><td class="k ${v5C(r.change_pct)}">${x6Pct(v5Num(r.change_pct))}</td><td class="c">${r.volume_lots!=null?v5F(r.volume_lots,0):'—'}</td><td>${wlStar(r.ticker||(r.code||'')+(r.market==='OTC'?'.TWO':'.TW'))}</td></tr>`;}).join('')}</tbody></table></div>`;}
function k6fCard(){return `<section class="o-card o-c12"><div class="o-cb" style="padding-top:18px" id="k6f-out">${k6fOut()}</div></section>`;}

/* ---------- 從別頁直接到市場總覽的某一段 ----------
   內容是抓完才畫的：先記住要去哪，畫出來就捲過去；短時間內版面還會長高，跟著補捲，使用者一動就停。
   其他頁只呼叫 go('marketoverview') 也可以先設 window._moTo='mo-sector'。 */
window._moTo=null;let _moToT=0;
function moGo(id){window._moTo=id;_moToT=0;if(window._curPage!=='marketoverview')go('marketoverview');moToRun();}
function moToRun(){const id=window._moTo;if(!id)return;if(window._curPage!=='marketoverview'){window._moTo=null;return;}
  const e=document.getElementById(id);if(!e)return;if(e.tagName==='DETAILS')e.open=true;if(!_moToT)_moToT=Date.now();if(Date.now()-_moToT>2500){window._moTo=null;return;}
  e.scrollIntoView({block:'start'});}
['wheel','touchmove','keydown'].forEach(k=>window.addEventListener(k,()=>{window._moTo=null;},{passive:true}));
/* 總覽點類股：到類股段落並展開那一類 */
function moSec(n){_x6.secSel=n;if(_x6.sect==='inst')_x6.sect='pct';moGo('mo-sector');}
/*lazy:end*/
