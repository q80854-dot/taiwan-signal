// ===== 2026-10-28 v7：基本面雷達／績效回測／每日報告／財經日曆依 Design 定稿（Fundamentals／Backtest／Report／Calendar.dc.html，手機 MFund／MBacktest／MReport） =====
var _x7={fp:'all',sel:null,fm:{},bt:null,btT:'all',rk:'postmarket',rd:null,cw:null,cv:'week',cf:'all'};
// 2026-12-02：日期缺值或格式不對時回空字串（原本顯示「週undefined」）
const x7Wk=d=>{const n=new Date(String(d||'').slice(0,10)+'T00:00:00Z').getUTCDay();return isNaN(n)?'':'日一二三四五六'[n];};
const x7Today=()=>new Date(Date.now()+8*3600e3).toISOString().slice(0,10);
const x7Add=(d,n)=>new Date(new Date(d+'T00:00:00Z').getTime()+n*864e5).toISOString().slice(0,10);

// ---------- 基本面雷達 ----------
const F7_P=[['all','全部','依綜合分數排序',r=>true,['綜合分數排序']],
  ['growth','高成長','月營收與累計雙位數成長',r=>r.yoy>=20&&(r.cum_yoy==null||r.cum_yoy>=10),['單月營收年增 ≥ 20%','累計年增 ≥ 10%']],
  ['accel','加速成長','單月成長高於累計',r=>r.yoy>=15&&r.cum_yoy!=null&&r.yoy-r.cum_yoy>=8&&(r.mom==null||r.mom>0),['單月年增 ≥ 15%','單月比累計多 8 個百分點','月增 > 0']],
  ['yield','高殖利率','殖利率 ≥ 4%、營收成長',r=>(r.yield||0)>=4&&!r.yield_anomaly&&r.yoy>0,['殖利率 ≥ 4%（排除 >15% 待核對異常值）','營收年增 > 0']],
  ['value','低估值','本益比 ≤ 15、營收成長',r=>r.pe>0&&r.pe<=15&&r.yoy>0,['本益比 ≤ 15','營收年增 > 0']],
  ['garp','PE低於營收年增','機械篩選：本益比 ÷ 單月營收年增 < 1（非合理價判斷）',r=>r.pe>0&&r.yoy>0&&r.pe/r.yoy<1,['本益比 ÷ 單月營收年增 < 1','用單月營收年增（非 EPS 成長），易受低基期／一次性營收影響；為篩選公式、非合理價或推薦標籤']]];
/* UI5 第 3 輪：自營商明細缺的股票是否落在目前的產業／自選股篩選範圍內（不在範圍內就照一般「沒有符合」說明） */
function x6DealerGapInView(kd){const m=(kd&&kd.dealer_missing_codes)||{};if(!_x6.ksec&&!_x6.kmine)return Object.keys(m).length>0||!!(kd&&kd.dealer_missing);
  const wl=(_x6.k6&&_x6.k6.wl)||[];return Object.entries(m).some(([c,s])=>(!_x6.ksec||s===_x6.ksec)&&(!_x6.kmine||wl.includes(String(c).toUpperCase())));}
const F7_VAL=new Set(['yield','value','garp']);   /* 12/06 UI5：這三種條件要用估值資料；估值讀不到時檔數顯示「—」、不顯示 0 */
const F7_NEED={yield:['yield_pct'],value:['pe'],garp:['pe']};   /* UI5 第 4 輪：各條件實際要用的估值欄位，逐欄位、逐市場判斷缺漏 */
function f7Miss(k){if(!F7_VAL.has(k))return[];const mf=_x7.fvf;if(!mf)return _x7.fvm?((_x7.fvmk||[]).length?_x7.fvmk:['TSE','OTC']):[];   /* 舊版回應沒有逐欄位資訊：沿用整體缺漏旗標 */
  const s=new Set();(F7_NEED[k]||[]).forEach(f=>(mf[f]||[]).forEach(m=>s.add(m)));return[...s];}
const f7NA=(k,A)=>(_x7.fErr&&!(A||[]).length)||f7Miss(k).length>0;
const f7MkName=m=>m==='TSE'?'上市':'上櫃';
function f7MissTxt(k){const m=f7Miss(k);if(!m.length)return'';return'（'+(m.length===1?f7MkName(m[0])+'估值暫時讀不到，名單只含'+(m[0]==='TSE'?'上櫃':'上市')+'公司':'估值暫時讀不到')+'）';}
function f7StaleTxt(k){const ms=f7Miss(k);const m=(_x7.fvs||[]).filter(x=>!ms.includes(x));   /* 已標成讀不到的市場不再說沿用（UI5 複審 LOW-4） */return m.length?'（'+m.map(f7MkName).join('、')+'估值這次沒更新，沿用較早的資料）':'';}
/* 2026-12-20 基本面雷達改版：名單可排序／選欄位／搜尋與自訂條件、地圖改 canvas（原本 1,150 個 SVG 圓點）、
   個股摘要面板加營收與獲利趨勢、估值區間與同業比較、六面向逐項明細；手機與平板的摘要改成底部面板（點選才載入個股財報） */
async function f7Load(rt){
  const j=await x6Get('/api/fundamentals_radar?kind=all',600e3);
  /* 12/20 載入效能：後端最多等 8 秒，重啟後第一次還在背景抓月營收與估值時回 503（讀取中）。還沒有任何名單時維持骨架、
     每 5 秒自動再試（最多 12 次，約 1 分鐘），不先顯示「讀取失敗」；離開雷達頁就停 */
  rt=rt|0;if(!j&&!(_x7.f||[]).length&&rt<12){if(window._curPage==='radar'){const sk=document.querySelector('#f7-body .skel-wrap');if(sk&&!document.getElementById('f7-wait'))sk.insertAdjacentHTML('afterend','<p id="f7-wait" class="o-lbl" role="status" style="margin-top:12px">正在讀取全市場月營收與估值（重新啟動後第一次較久），稍候自動顯示…</p>');setTimeout(()=>{if(window._curPage==='radar')f7Load(rt+1);},5000);}return;}if(j&&(j.stale||j.valuation_missing||(j.valuation_stale_markets||[]).length))_x6.t['/api/fundamentals_radar?kind=all']=0;   /* 估值缺漏的結果不在瀏覽器留 10 分鐘，下次切回就重抓 */_x7.f=(j&&j.rows)||[];_x7.fc=(j&&j.count)||null;_x7.fvd=(j&&j.valuation_dates)||null;_x7.fvm=!!(j&&j.valuation_missing);_x7.fvmk=(j&&j.valuation_missing_markets)||[];_x7.fvf=(j&&j.valuation_missing_fields)||null;_x7.fvs=(j&&j.valuation_stale_markets)||[];_x7.fErr=!j||!!j.error;
  _x7.fga=(j&&j.generated_at)||null;
  if(!_x7.sel&&_x7.f.length)_x7.sel=_x7.f[0].code;
  if(f7SvMem()&&MyPrefs._loaded&&!MyPrefs._ok)MyPrefs.load();
  f7Draw();if(!f7Mob())f7Pick(_x7.sel,true);
}
function f7Set(k){_x7.fp=k;_f7.lim=f7Pg();const L=f7Sort(f7Filt());if(L.length&&!L.some(r=>r.code===_x7.sel))_x7.sel=L[0].code;f7Draw();if(!f7Mob())f7Pick(_x7.sel,true);}
/* 點選股票：桌機只換選取標示並載入右側摘要（不重畫整頁）；手機／平板開底部面板，面板關著不抓個股財報 */
async function f7Pick(code,quiet){
  if(!code)return;_x7.sel=code;
  if(!quiet){f7MarkSel();if(f7Mob())f7Sheet(true);}
  if(f7Mob()&&!_f7.sheet)return;
  f7Side();
  if(!_x7.fm[code]){let d;try{d=await rsJson('/api/finmind/stock/'+encodeURIComponent(code));}catch(e){d={_err:true};}_x7.fm[code]=d&&typeof d==='object'?d:{_err:true};}
  if(_x7.sel===code)f7Side();
}
// 2026-12-04 財經觀察員 #18：每月 1～10 日各公司公布進度不同，月營收期別取多數，並註明有幾家仍是前一期
function f7Period(A){const c={};(A||[]).forEach(r=>{if(r&&r.period)c[r.period]=(c[r.period]||0)+1;});const ks=Object.keys(c).sort((a,b)=>c[b]-c[a]);
  if(!ks.length)return '—';const o=(A||[]).length-c[ks[0]];return v5E(fmtMinguoYM(ks[0]))+(o>0?`（另 ${o} 檔為其他月份）`:'');}
/* 12/06 UI5：估值（本益比／殖利率／淨值比）資料日——證交所、櫃買中心各自標；來源沒附日期顯示「—」 */
function f7ValD(v){if(!v)return '資料日 —';const f=d=>d?x6Md(d):'—';return v.TSE&&v.TSE===v.OTC?`${f(v.TSE)}（證交所、櫃買中心）`:`上市 ${f(v.TSE)}・上櫃 ${f(v.OTC)}`;}
/* 目前條件列：預設條件＋自訂條件（可單獨移除）＋符合檔數；估值缺漏／沿用舊值照實標出 */
function f7Rules(A,L,P){const ru=document.getElementById('f7-rules');if(!ru)return;
  const cu=f7Custom().map(c=>`<button type="button" class="f7-rule rd-chip" data-act="unf" data-f="${c[0]}" aria-label="移除條件：${v5E(c[1])}">${v5E(c[1])}<i aria-hidden="true">✕</i></button>`).join('');
  ru.innerHTML=`<span class="rd-cl">目前條件</span>${P[4].map(r=>`<span class="f7-rule">${r}</span>`).join('')}${cu}<span class="rd-cnt" role="status">符合 ${f7NA(_x7.fp,A)?'—':L.length} 檔${f7MissTxt(_x7.fp)}${f7StaleTxt(_x7.fp)}</span>`;}
function f7Draw(){
  const pr=document.getElementById('f7-pr'),ru=document.getElementById('f7-rules'),el=document.getElementById('f7-body');if(!el)return;
  const A=_x7.f||[],P=F7_P.find(p=>p[0]===_x7.fp)||F7_P[0],L=f7Sort(f7Filt());_f7.L=L;
  pr.innerHTML=F7_P.map(p=>`<button type="button" class="${p[0]===_x7.fp?'on':''}" aria-pressed="${p[0]===_x7.fp}" onclick="f7Set('${p[0]}')"><b>${p[1]}</b><small>${p[2]}</small><span class="n">${f7NA(p[0],A)?'—':A.filter(p[3]).length} 檔</span></button>`).join('');
  f7Head(A);f7Tools(A);f7Rules(A,L,P);f7SvDraw();
  if(!el.querySelector('.rd-grid')){
    el.innerHTML=`<div id="f7-fail"></div><div class="rd-grid"><div class="rd-main"><section class="o-card rd-mapc" id="f7-mapc"></section><section class="o-card rd-listc" id="f7-listc"></section></div><aside class="o-card rd-side" id="f7-side" aria-label="個股基本面摘要"></aside></div><div class="rd-foot" id="f7-foot"></div><div class="rd-scrim" id="f7-scrim" onclick="f7Sheet(false)"></div>`;
    f7Wire(el);
  }
  document.getElementById('f7-fail').innerHTML=x6FailNote([['月營收與估值','/api/fundamentals_radar?kind=all']]);
  f7MapCard(A);f7List(L,A);
  document.getElementById('f7-foot').innerHTML=`<div><b>資料日期</b>月營收 ${f7Period(A)} · 本益比／殖利率／淨值比 ${f7ValD(_x7.fvd)}${_x7.fga?` · 名單整理於 ${v5E(String(_x7.fga).slice(5).replace('-','/'))}（台北）`:''}${_x7.fc&&_x7.fc>A.length?' · 資料只取前 '+A.length+' 檔，可能不完整':''}</div>
    <div><b>名單範圍</b>名單不含金融保險股與單月營收未滿 1 億的公司；去年同月營收未滿 0.8 億或年增逾 300% 多為一次性認列，也不列入。</div>
    <div><b>來源</b>月營收：證交所、櫃買中心 OpenAPI（公開資訊觀測站補位）；本益比／殖利率／淨值比：證交所、櫃買中心每日公布值；個股財報、近一年估值區間與 13 個月營收：FinMind（彙整公開資訊觀測站與證交所）。抓不到的欄位一律顯示「—」，不補值。</div>`;
  f7Side();
}
function f7Side(){
  const box=document.getElementById('f7-side');if(!box)return;
  const r=(_x7.f||[]).find(x=>x.code===_x7.sel);if(!r){box.innerHTML=`<div class="o-cb">${v5Empty('請選擇股票','點名單或地圖上的公司，這裡會顯示營收趨勢、獲利、估值區間與同業比較。')}</div>`;return;}
  const fm=_x7.fm[r.code],C=fm&&fm.indicators?v5Checks(fm,v5IsFin(fm,null,r.sector)):null;
  let radar=fm?'':f7Skel(),vNote='100 − 本益比近一年百分位',axes='';
  const lv=k=>{const a=(C&&C.M[k])||[];return a.length?a[a.length-1]:{};};
  if(C){const gs=C.G.map(g=>{const k=g[1].filter(c=>c.ok!=null);return k.length?Math.round(k.filter(c=>c.ok).length/k.length*100):null;}),roa=lv('roa').value,pp=(fm.valuation&&fm.valuation.per)||{};
    vNote=pp.pctile!=null?'100 − 本益比近一年百分位':'本益比門檻分（≤15 倍 80 分、其餘 40 分；沒有本益比顯示「—」、不計入；沒有近一年百分位）';
    const dims=[['獲利',gs[0]],['成長',gs[1]],['安全',gs[2]],['效率',roa!=null?Math.max(0,Math.min(100,Math.round(roa/(C.fin?0.3:4)*100))):null],['現金流',gs[3]],['估值',pp.pctile!=null?100-pp.pctile:(r.pe>0&&r.pe<=15?80:r.pe>0?40:null)]];
    const pt=(i,rr)=>{const a=-Math.PI/2+i*2*Math.PI/6;return [120+rr*Math.cos(a),110+rr*Math.sin(a)];},poly=f=>dims.map((_,i)=>pt(i,f(i)).map(v=>v.toFixed(1)).join(',')).join(' ');
    /* 2026-12-06：缺資料的面向不畫成 0、也不閉合面積（與研究頁財務體質雷達同一口徑）；有缺面向時不給綜合分 */const _na=i=>C.fin&&(i===2||i===4)&&dims[i][1]==null,_dk=dims.filter(x=>x[1]!=null),miss=dims.filter((x,i)=>x[1]==null&&!_na(i)).length,_pi=dims.map((_,i)=>i).filter(i=>!_na(i)),tot=_dk.length&&!miss?Math.round(_dk.reduce((a,x)=>a+x[1],0)/_dk.length):null;
    radar=`<div class="rd-hex"><svg viewBox="-36 0 312 230" role="img" aria-label="六面向基本面雷達圖：${dims.map((x,i)=>x[0]+' '+(x[1]==null?(_na(i)?'不適用':'沒有資料'):x[1])).join('、')}">${[.25,.5,.75,1].map(s=>`<polygon points="${poly(()=>82*s)}" fill="none" stroke="var(--line2)"/>`).join('')}${miss?'':`<polygon points="${_pi.map(i=>pt(i,82*dims[i][1]/100).map(v=>v.toFixed(1)).join(',')).join(' ')}" fill="var(--acc)" fill-opacity=".16" stroke="var(--acc)" stroke-width="2"/>`}${dims.map((x,i)=>{if(x[1]==null)return '';const [cx,cy]=pt(i,82*x[1]/100);return `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="3" style="fill:var(--acc)"/>`;}).join('')}${dims.map((x,i)=>{const c=Math.cos(-Math.PI/2+i*2*Math.PI/6),an=c>.2?'start':c<-.2?'end':'middle',[px,py]=pt(i,an==='middle'?(i===0?96:100):90);return `<text x="${px.toFixed(1)}" y="${(py+4).toFixed(1)}" text-anchor="${an}" style="font:500 11px var(--sans);fill:var(--t2)">${x[0]} ${x[1]==null?(_na(i)?'不適用':'—'):x[1]}</text>`;}).join('')}</svg>
      <div class="rd-hexk"><span class="rd-tot"><small>綜合</small><b>${tot==null?'—':tot}</b></span><span>${miss?`${miss} 個面向沒有資料，資料不齊時不計綜合分、不畫面積`:'六面向平均（0–100）'}${C.fin?'。金融業：安全、現金流不適用，不列入':''}<br><small>財報 ${v5E(C.period||'—')}</small></span></div></div>`;
    axes=f7Axes(C,dims,roa,pp,r,_na);}
  else if(fm&&fm._err)radar=`<div class="rd-err">${v5Empty('個股財報暫時讀不到','這不代表數值為 0；可稍後再試。')}<button type="button" class="rd-btn" data-act="retry">重新載入</button></div>`;
  else if(fm)radar=v5Empty('財報指標不足','FinMind 沒有這檔的完整季報指標。');
  const inc=(fm&&fm.income&&fm.income.latest)||{},bal=(fm&&fm.balance&&(fm.balance.latest||(fm.balance.quarters||[]).slice(-1)[0]))||{},vd=_x7.fvd&&r.mk?_x7.fvd[r.mk]:null;
  box.innerHTML=`<div class="o-ch rd-sh"><div class="rd-shn"><h2 tabindex="-1" id="f7-sname">${v5E(r.name)} <span class="o-mono">${v5E(r.code)}</span></h2><span class="o-mt">${v5E(r.sector||'產業 —')}${r.mk?' · '+f7MkName(r.mk):''}${r.has_signal?' <span class="o-tag solid-up own-only">近 7 天有訊號</span>':''}</span></div><div class="rd-sha"><button type="button" class="o-lk rd-lk" onclick="goToInstrument('${jsA(r.code)}')">個股研究 →</button><button type="button" class="rd-x" data-act="close" aria-label="關閉摘要">✕</button></div></div>
    <div class="o-cb rd-sb">
    <div class="rd-kp">${f7Kp('月營收',r.revenue_yi!=null?v5F(r.revenue_yi,1)+' 億':'—',r.period?v5E(fmtMinguoYM(r.period)):'期別 —')}${f7Kp('單月年增',`<span class="${v5C(r.yoy)}">${x6Pct(r.yoy)}</span>`,'與去年同月比')}${f7Kp('累計年增',`<span class="${v5C(r.cum_yoy)}">${x6Pct(r.cum_yoy)}</span>`,'今年以來')}${f7Kp('月增',`<span class="${v5C(r.mom)}">${x6Pct(r.mom)}</span>`,'與上月比')}</div>
    ${f7Peer(r,vd)}
    <h3 class="rd-h3">六面向體質</h3>${radar}${axes}
    ${f7RevTrend(fm)}${f7QTrend(fm,C)}${f7ValRange(fm,r)}
    <h3 class="rd-h3">其他重點</h3><div class="o-inset rd-stats"><div class="o-stat">ROE（季）<b>${lv('roe').value!=null?v5FP(lv('roe').value,2):'—'}</b></div><div class="o-stat">毛利率<b>${C&&C.fin?'不適用':inc.gm!=null?v5FP(inc.gm,1):'—'}</b></div><div class="o-stat">負債比<b>${bal.debt_ratio!=null?v5FP(bal.debt_ratio,1):'—'}${C&&C.fin&&bal.debt_ratio!=null?'<small>金融業天生偏高</small>':''}</b></div><div class="o-stat">營收年增<b class="${C&&C.fin?'':v5C(r.yoy)}">${C&&C.fin&&r.yoy!=null?x6Pct(r.yoy)+'<small>金融業參考用</small>':x6Pct(r.yoy)}</b></div><div class="o-stat">本益比<b>${r.pe>0?v5F(r.pe,1)+' 倍':'—'}</b></div><div class="o-stat">殖利率<b>${r.yield!=null?(r.yield_anomaly?`<span style="color:var(--warn)" title="殖利率 >15%，多為資料問題，待核對">${v5Yld(r.yield)} ⚠</span>`:v5Yld(r.yield)):'—'}</b></div></div>
    <p class="o-lbl rd-method">獲利／成長／安全／現金流＝財報 12 項體檢各面向通過比例；效率以 ROA 換算；估值＝${v5E(vNote)}；「—」＝不適用或沒有資料，不計入綜合${C&&C.fin?'。金融保險業：毛利、負債比、現金流與營收年增不適用（營收含投資損益）':''}。點各面向可看逐項數字與門檻。</p></div>`;
}

// ---------- 績效回測（站主） ----------
async function b7Load(){
  const [cfg,full,port]=await Promise.all([x6Get('/api/backtest/config',600e3),x6Get('/api/backtest/full/result',20e3),x6Get('/api/backtest/portfolio/result',20e3)]);
  _x7.cfg=cfg||{};_x7.full=full||{};_x7.port=port||{};
  if(!_x7.bt){let t='2330';try{t=localStorage.getItem('b7-ticker')||t;}catch(e){}b7Run(t,true);}
  b7Draw();
}
/* 12/20 審查 U03：進度與錯誤寫進固定的狀態區 #b7-live（20-body.html，role=status），螢幕閱讀器會讀出；
   狀態區不在 b7-body 裡，重繪卡片時不會被換掉（換掉的 live 區塊讀不出來） */
function b7Say(m){const e=document.getElementById('b7-live');if(!e)return;e.textContent='';setTimeout(()=>{e.textContent=m;},60);}
async function b7Run(t,quiet){
  if(_x7.btLoading){if(!quiet)b7Say('上一檔回測還在執行，完成後再試。');return;}   /* U03：執行中再按（連點、Enter、快捷代號）不重複發工作 */
  t=String(t||(document.getElementById('b7-t')||{}).value||'').trim();if(!t){if(!quiet)b7Say('請先輸入股票代號。');return;}
  try{localStorage.setItem('b7-ticker',t);}catch(e){}
  _x7.btT=t;_x7.btIn=t;_x7.btLoading=true;if(!quiet){b7Draw();b7Say(`正在回測 ${t}，首次需要下載日線，約數秒到數十秒。`);}
  try{_x7.bt=await(await fetch('/api/backtest/'+encodeURIComponent(t),{cache:'no-store'})).json();}catch(e){_x7.bt={error:'回測失敗，請稍後再試'};}
  _x7.btLoading=false;b7Draw();
  if(!quiet){const d=_x7.bt||{};b7Say(d.error?`無法回測 ${t}：${d.error}`:d.n_trades!=null?`${t} 回測完成：${d.n_trades} 筆交易，總報酬 ${v5SP(d.return_pct,2)}。`:`${t} 回測沒有結果。`);}
}
/* 啟動全市場／組合回測：同一時間只送一個啟動請求（連點不重送）；完成或失敗時讀出一次 */
function b7Watch(k,u,nm){const fk='_p'+k;if(_x7[fk])return;_x7[fk]=1;   /* 12/20 UI 稽核：每按一次就多開一條輪詢 → 同時只留一條 */
  const poll=async()=>{let next=false;try{_x7[k]=await x6Get(u,0);b7Draw();const st=((_x7[k]||{}).progress||{}).status;if(st==='running'&&window._curPage==='backtest'){setTimeout(poll,5000);next=true;}else if(st==='done'||st==='error')b7Say(st==='done'?`${nm}已完成，結果已更新。`:`${nm}失敗，請看卡片上的原因。`);}finally{if(!next)_x7[fk]=0;}};setTimeout(poll,2000);}
async function b7Start(k,path,nm,msg){const sk='_s'+k;if(_x7[sk])return;
  if(((_x7[k]||{}).progress||{}).status==='running'){toast(`${nm}已在執行中（同一時間只跑一份）`);b7Watch(k,`/api/backtest/${k==='full'?'full':'portfolio'}/result`,nm);return;}   /* 按鈕改 aria-disabled（保留焦點），執行中按下不再送啟動請求 */
  _x7[sk]=1;b7Draw();
  try{const r=await(await fetch(path,{method:'POST',headers:{'X-TS':'1'}})).json();toast(r.status==='already_running'?`${nm}已在執行中（同一時間只跑一份）`:r.status==='started'?msg:(r.error||'啟動失敗'));}catch(e){toast('啟動失敗');}
  finally{_x7[sk]=0;b7Draw();}
  b7Watch(k,`/api/backtest/${k==='full'?'full':'portfolio'}/result`,nm);
}
function b7Full(){return b7Start('full','/api/backtest/full/run?universe=tw50','全市場回測','已開始 TW50 回測，完成後自動更新');}
function b7Portfolio(){return b7Start('port','/api/backtest/portfolio/run?universe=tw50','組合級回測','已開始組合級回測（共享帳戶），完成後自動更新');}
const b7Tpe=s=>{if(!s)return '';const t=new Date(s).getTime();return isNaN(t)?'':new Date(t+8*3600e3).toISOString().slice(0,16).replace('T',' ');};   /* NEW-09：完成時間改顯示台北時間 */
/* 12/06 UI5：TW50 排行與組合級回測——無法定義的指標（undefined_metrics）與沒有勝負筆數的勝率顯示「—」，不顯示 0 */
/* 舊版存檔沒有 undefined_metrics：沒有交易或數值恰為 0 的夏普、沒有交易的回撤，視為無法定義 */
const b7Ud=r=>{const u=new Set((r&&Array.isArray(r.undefined_metrics))?r.undefined_metrics:[]);if(!r)return u;if(!Array.isArray(r.undefined_metrics)&&r.sharpe===0)u.add('sharpe');if(!r.n_trades){u.add('sharpe');u.add('max_drawdown');}return u;};   /* 沒有交易：夏普、回撤都無從判讀 */
/* 舊版 TW50 存檔的排行沒有勝負筆數，但 details 逐檔有：補回後即可分辨真的 0% 與無法定義（UI5 審查第 2 輪 12/06） */
const b7Lb=fr=>{const L=(fr&&fr.leaderboard)||[],dm={};((fr&&fr.details)||[]).forEach(x=>{if(x&&x.ticker!=null)dm[x.ticker]=x;});return L.map(r=>{const x=dm[r.ticker];return (r.n_wins==null&&r.n_losses==null&&x&&(x.n_wins!=null||x.n_losses!=null))?Object.assign({},r,{n_wins:x.n_wins,n_losses:x.n_losses}):r;});};
const b7Wr=r=>{if(!r)return '—';if(r.n_wins!=null||r.n_losses!=null)return ((r.n_wins||0)+(r.n_losses||0))?v5FP(r.win_rate,1):'—';return (r.n_trades&&r.win_rate>0)?v5FP(r.win_rate,1):'—';};   /* 舊存檔沒有勝負筆數：勝率 0 可能是沒有已定勝負的交易，不顯示成 0.0%（UI5 審查 12/06） */
/* ★ 2026-12-06 F-09②：績效口徑說明（年化方式、無風險利率值與來源、無法計算的原因），文字來自後端 metrics_basis */
function b7Basis(b){if(!b)return '口徑：此筆結果為舊版計算（年化依 K 棒數、夏普值以 5% 無風險利率計），重新執行回測即改用新口徑。';
  const rs=b.undefined_reasons||{},why=[...new Set(Object.values(rs))];
  const per=b.period_start&&b.period_end?`樣本期間 ${b.period_start}～${b.period_end}（${b.trading_days??'—'} 個交易日）。`:'';
  return `口徑：${per}年化報酬與夏普值依實際日期跨度換算（年數＝日曆天數÷365.25）；${b.risk_free_note||''}。`+(why.length?`無法計算的指標顯示「—」：${why.join('；')}。`:'');}
/* 12/20 外部審查 B01／B02／B05／B06：背景回測的終態、固定分母的覆蓋統計、上次成功與報表標頭 */
const B7OC={ok:'完成',ok_no_trades:'完成（沒有交易）',partial:'部分完成',insufficient_data:'資料不足',failed:'執行失敗'};
const B7IS={insufficient:'缺資料',failed:'失敗',skipped:'略過',unclassified:'未分類',no_signal:'無成交'};
const b7N=v=>v==null?'—':v5E(String(v));
/* 「處理 10/10，有效 7，缺資料 2，失敗 1」：分母是請求檔數，完成時不縮小；回測引擎沒回報的分類顯示「—」 */
function b7Cov(p){if(!p||p.status==='never_run')return '';const h=`處理 ${b7N(p.processed??p.done)}/${b7N(p.requested??p.total)}`;
  if(p.status==='running')return h;const s=[h,`有效 ${b7N(p.succeeded)}`,`缺資料 ${b7N(p.insufficient)}`,`失敗 ${b7N(p.failed)}`];
  if(p.skipped)s.push(`略過 ${b7N(p.skipped)}`);if(p.unclassified)s.push(`未分類 ${b7N(p.unclassified)}`);return s.join('，');}
function b7Job(x){const p=(x&&x.progress)||{},st=p.status;if(!st||st==='never_run')return '';
  const oc=p.outcome?(B7OC[p.outcome]||p.outcome):(st==='running'?'執行中':st==='done'?'完成':st==='error'?'執行失敗':st);
  const it=Array.isArray(p.items)?p.items:[],n=p.items_total??it.length;
  const items=it.length?`<details style="margin-top:4px"><summary style="cursor:pointer">未成功的代號與原因（${b7N(n)} 檔${n>it.length?`，列出前 ${it.length} 檔`:''}）</summary><div style="max-height:180px;overflow:auto;margin-top:4px">${it.map(i=>`<div><span class="o-mono">${v5E(i.ticker||'—')}</span>　${v5E(B7IS[i.status]||i.status||'—')}　${v5E(i.reason||'—')}</div>`).join('')}</div></details>`:'';
  const ls=x&&!x.result&&x.last_success?`<div>下方顯示的是上次成功的結果（${v5E(b7Tpe(x.last_success.completed_at)||'時間不明')} 完成，台北）${x.state==='unverified'?'；這份存檔沒有可對應的執行編號，無法確認屬於哪一輪':''}。</div>`:'';
  const cv=b7Cov(p);
  return `<div style="font-size:12px;line-height:1.6;color:var(--t2);margin-bottom:10px" role="status" aria-live="polite">本次狀態：<b>${v5E(oc)}</b>${cv?'・'+cv:''}${p.run_id?`<span class="o-mono" style="color:var(--t3)">（${v5E(p.run_id)}）</span>`:''}${p.error?`<div style="color:var(--warn)">${v5E(p.error)}</div>`:''}${ls}${items}</div>`;}
/* B06：報表標頭；unknown＝這份報告沒有記錄（舊報告不以現在的設定回填） */
function b7Hdr(r){const h=r&&r.report_header;if(!h)return '';const f=(k,n)=>`${n} ${v5E(String(h[k]??'unknown'))}`;
  return `<div style="font-size:11px;line-height:1.6;color:var(--t3);margin-top:6px;word-break:break-all">報表標頭：${[f('run_id','執行編號'),f('code_sha','程式版本'),f('config_hash','策略設定'),f('data_snapshot_id','資料快照'),f('universe_asof','股票池時點'),f('cost_version','成本模型'),f('execution_version','成交模型'),f('cut_off','資料截止'),f('result_schema','結果格式')].join(' · ')}（unknown＝這份報告沒有記錄）</div>`;}
/* U03：逐筆交易只保留最近幾筆時標示「最近 N 筆／共 M 筆」 */
const b7Rec=(n,m)=>(m!=null&&m>n)?`最近 ${n} 筆／共 ${m} 筆`:`共 ${n} 筆`;
function b7Draw(){
  const el=document.getElementById('b7-body');if(!el)return;
  const c=_x7.cfg||{},d=_x7.bt||{},ok=d&&!d.error&&d.n_trades!=null,tr=(d.trades||[]),wins=tr.filter(x=>x.pnl_pct>0),loss=tr.filter(x=>x.pnl_pct<0);
  const avg=a=>a.length?a.reduce((s,x)=>s+x.pnl_pct,0)/a.length:null,aw=avg(wins),al=avg(loss);
  const fld=(k,v)=>`<div class="b7-fld"><span>${k}</span><b>${v}</b></div>`;
  const fx=_x7.full||{},fp=fx.progress||{},fr=fx.result||fx.last_success||null,frOld=!fx.result&&!!fx.last_success;   /* B01：只有本輪完成才是 result，否則標「上次成功」 */
  const px=_x7.port||{},pp=px.progress||{},pr=px.result||px.last_success||null,prOld=!px.result&&!!px.last_success;
  const set=`<section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>回測設定</h2><span class="o-mt">回測使用的參數（與正式選股有差異，見下方）</span></div></div><div class="o-cb" style="display:flex;flex-direction:column;gap:6px">
    <div class="o-lbl">單檔回測</div><form class="b7-fld" onsubmit="event.preventDefault();b7Run()"><label for="b7-t">股票代號</label><input id="b7-t" value="${v5E(_x7.btIn??_x7.btT??'')}" oninput="_x7.btIn=this.value" inputmode="text" autocomplete="off" autocapitalize="characters" autocorrect="off" spellcheck="false" enterkeyhint="go" maxlength="12"></form>
    <div class="b7-qk" role="group" aria-label="快速選擇股票代號">${[['2330','台積電'],['2317','鴻海'],['2454','聯發科'],['2881','富邦金']].map(([t,n])=>`<button type="button" class="b7-q" id="b7-q-${t}" onclick="b7Run('${t}')">${t} ${n}</button>`).join('')}</div>
    ${fld('資料期間','日線近 1 年')}${fld('最低訊號分數',v5F(d.min_score_used??c.default_min_score,0))}
    <div class="o-lbl" style="margin-top:10px">資金與風控</div>${fld('初始資金',v5F(d.initial_balance??c.initial_balance,0))}${fld('單筆風險',v5FP(c.risk_per_trade_pct,1))}${fld('未平倉風險上限（組合級回測）',c.open_risk_cap_pct!=null?v5FP(c.open_risk_cap_pct,1):'—')}${fld('出場規則（單檔）','停損 · 目標 1／2（一次全出）· 到期或資料結束時出場')}
    <div style="font-size:11px;line-height:1.6;color:#a1a1a8;margin-top:4px">單檔回測一次只持有一筆，不套用組合上限。組合級回測與正式發訊相同，以「未平倉風險上限」控管。</div>
    <div class="o-lbl" style="margin-top:10px">交易成本</div>${fld('手續費',v5F(c.commission_rate_pct,4)+'%（最低 '+v5F(c.min_commission,0)+' 元）')}${fld('證交稅（賣出）',v5FP(c.tax_sell_pct,1))}${fld('滑價（每邊）',v5FP(c.slippage_pct,2))}
    <div style="font-size:11px;line-height:1.6;color:#a1a1a8;margin-top:10px"><b style="color:#fff">與正式選股的差異</b>：回測未納入大盤空頭時暫停做多、法人籌碼加減分與小時線共振；單檔回測觸及目標時一次全部出場（組合級回測才採分批出場）；資料抓不到的股票不計入。回測結果僅供參考，不等於正式訊號的實際績效。</div>
    <button type="button" id="b7-run" class="btn lg" style="margin-top:10px;background:#fff;color:#111113;border-color:#fff" onclick="b7Run()"${_x7.btLoading?' aria-disabled="true"':''}>${_x7.btLoading?'回測中…':'執行單檔回測'}</button>
    <button type="button" id="b7-full" class="btn" style="background:transparent;color:#fff;border-color:#2a2a2e" onclick="b7Full()"${fp.status==='running'||_x7._sfull?' aria-disabled="true"':''}>${fp.status==='running'?`TW50 回測中 ${fp.done||0}/${fp.total||'—'}`:'執行 TW50 全市場回測'}</button>
    <button type="button" id="b7-port" class="btn" style="background:transparent;color:#fff;border-color:#2a2a2e" onclick="b7Portfolio()"${pp.status==='running'||_x7._sport?' aria-disabled="true"':''}>${pp.status==='running'?`組合回測中 ${pp.done||0}/${pp.total||'—'}`:'執行組合級回測（共享帳戶）'}</button></div></section>`;
  // 結果
  let res;
  if(_x7.btLoading&&!ok)res=v5Empty('回測中…','首次回測需要下載日線，約數秒到數十秒。');
  else if(!ok)res=v5Empty(d.error?'無法回測':'尚未執行',v5E(d.error||'輸入股票代號後執行。'));
  else{const eq=(d.equity_curve||[]).map(Number).filter(isFinite),W=760;let pk=-Infinity;const dd=eq.map(v=>{pk=Math.max(pk,v);return pk>0?(v-pk)/pk*100:0;}),ddm=Math.min(-0.01,...dd);
    const lo=Math.min(...eq),hi=Math.max(...eq),rg=(hi-lo)||1,y=v=>(10+(1-(v-lo)/rg)*200).toFixed(1),x=i=>(i*W/Math.max(1,eq.length-1)).toFixed(1),ln=eq.map((v,i)=>(i?'L':'M')+x(i)+','+y(v)).join(' ');
    const ddp='M0 236 '+dd.map((v,i)=>'L'+x(i)+','+(236+v/ddm*44).toFixed(1)).join(' ')+` L${W} 236 Z`;
    const k=(n,v,cl)=>`<div class="o-inset"><div class="o-stat">${n}<b class="${cl||''}" style="font-size:18px;line-height:22px">${v}</b></div></div>`;
    const ud=new Set(d.undefined_metrics||[]),na=m=>ud.has(m);   /* F-09①：無法定義的指標顯示「—」，不顯示 0 */
    res=`<div style="display:flex;flex-direction:column;gap:14px"><div class="b7-ks">${k('總報酬',v5SP(d.return_pct,2),v5C(d.return_pct))}${k('年化報酬',na('annual_return')?'—':v5SP(d.annual_return,2),na('annual_return')?'':v5C(d.annual_return))}${k('最大回撤',na('max_drawdown')?'—':'−'+v5FP(Math.abs(d.max_drawdown),1),na('max_drawdown')?'':'down')}${k('夏普值',na('sharpe')?'—':v5F(d.sharpe,2))}${k('勝率',((d.n_wins||0)+(d.n_losses||0))?v5FP(d.win_rate,1):'—')}${k('盈虧比',aw!=null&&al?v5F(Math.abs(aw/al),2):'—')}${k('平均持有',v5F(d.avg_hold_days,1)+' 天')}${k('每筆期望值（近 30 筆）',avg(tr)!=null?v5SP(avg(tr),2):'—',v5C(avg(tr)))}</div>
      <div class="b7-ch"><svg viewBox="0 0 ${W} 290" preserveAspectRatio="none" style="display:block;width:100%;height:290px" role="img" aria-label="${eq.length>1?'權益曲線與回撤':'權益曲線（資料不足）'}"><defs><linearGradient id="b7g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#7b5cf0" stop-opacity=".22"/><stop offset="1" stop-color="#7b5cf0" stop-opacity="0"/></linearGradient></defs><path d="M0 10H${W} M0 110H${W} M0 210H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/>${eq.length>1?`<path d="${ln} L${W},210 L0,210 Z" fill="url(#b7g)"/><path d="${ln}" fill="none" stroke="var(--acc)" stroke-width="2.2" vector-effect="non-scaling-stroke"/>`:''}<path d="M0 236H${W}" stroke="var(--line2)" vector-effect="non-scaling-stroke"/>${eq.length>1?`<path d="${ddp}" fill="rgba(24,169,87,.18)" stroke="var(--chart-down)" vector-effect="non-scaling-stroke"/>`:''}</svg>${eq.length>1?(hi>lo?`<span class="b7-l" style="top:4px;right:4px">${v5F(hi,0)}</span>`:'')+`<span class="b7-l" style="top:204px;right:4px">${v5F(lo,0)}</span><span class="b7-l dd" style="top:218px;left:4px">回撤</span>`:''}</div>
      <div class="o-lbl">夏普評等 ${na('sharpe')?'—':v5E(d.grade)}・回撤評等 ${na('max_drawdown')?'—':v5E(d.dd_grade)}・最長連虧 ${v5E(d.max_consec_loss)} 筆・${v5E(b7Tpe(d.completed_at))} 完成（台北）</div>
      <div style="font-size:11px;line-height:1.6;color:var(--t3)">${d.metrics_valid===false?'權益曾歸零或資料不足，比率類指標無法計算，以「—」表示。':''}${v5E(b7Basis(d.metrics_basis))}「盈虧比」與「每筆期望值」以最近最多 30 筆交易計算，交易報酬是占帳戶資金的比例，不是個股漲跌幅。</div></div>`;}
  const resC=v5Card('o-c8','回測結果',ok?`${v5E(d.ticker)} · 近 ${v5E(d.n_bars)} 根日線 · ${d.n_trades} 筆交易 · 含交易成本`:'',res,'<span class="o-leg"><i style="background:var(--acc)"></i>策略權益</span>');
  // 全市場（TW50）
  const lb=b7Lb(fr);
  const fullC=v5Card('o-c8','TW50 全市場回測',fr?`${frOld?'上次成功 · ':''}${fr.total} 檔 · 總交易 ${fr.n_trades_total} 筆 · ${v5E(x8Date(fr.completed_at))}`:(fp.status==='running'?`執行中 ${fp.done||0}/${fp.total||'—'}（${v5E(fp.ticker||'')}）`:(fp.status==='error'?'上次執行失敗':'尚未執行')),b7Job(fx)+(fr?`<div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px"><div class="o-stat">整體勝率<b>${(fr.n_decided_total!=null?fr.n_decided_total:lb.length&&lb.every(x=>x.n_wins!=null)?lb.reduce((a,x)=>a+(x.n_wins||0)+(x.n_losses||0),0):(fr.overall_win_rate>0?fr.n_trades_total:0))?v5FP(fr.overall_win_rate,1):'—'}</b></div><div class="o-stat">平均報酬<b class="${v5C(fr.avg_return_pct)}">${v5SP(fr.avg_return_pct,2)}</b></div><div class="o-stat">平均夏普<b title="${fr.avg_sharpe_basis==='defined_only'?'只平均夏普值可定義的股票':'舊版結果：夏普值無法計算的股票以 0 計入平均'}">${v5F(fr.avg_sharpe,2)}</b></div><div class="o-stat">多／空勝率<b>${b7Wr((fr.by_direction_aggregate||{}).buy)} / ${b7Wr((fr.by_direction_aggregate||{}).sell)}</b></div></div>
    <div style="overflow-x:auto"><table class="r-t"><thead><tr><th>股票</th><th>交易</th><th>勝率</th><th>報酬</th><th>夏普值</th><th>最大回撤</th><th>評等</th></tr></thead><tbody>${lb.slice(0,10).map(r=>{const u=b7Ud(r);return `<tr style="cursor:pointer" onclick="b7Run('${jsA(String(r.ticker).split('.')[0])}')"><td><button type="button" class="b7-tk" id="b7-lb-${v5E(String(r.ticker).split('.')[0])}" aria-label="${v5E('回測 '+r.ticker)}">${v5E(r.ticker)}</button></td><td>${r.n_trades}</td><td>${b7Wr(r)}</td><td class="${v5C(r.return_pct)}">${v5SP(r.return_pct,2)}</td><td>${u.has('sharpe')?`<span title="${v5E(r.sharpe_undefined_reason||'夏普值無法定義')}">—</span>`:v5F(r.sharpe,2)}</td><td class="${u.has('max_drawdown')?'':'down'}">${u.has('max_drawdown')?'—':'−'+v5FP(Math.abs(r.max_drawdown),1)}</td><td>${u.has('sharpe')?'—':v5E(r.grade)}</td></tr>`;}).join('')}</tbody></table></div>${(()=>{const rs=[...new Set(lb.slice(0,10).filter(r=>b7Ud(r).has('sharpe')).map(r=>r.sharpe_undefined_reason||'夏普值無法定義'))];return rs.length?`<div style="font-size:12px;margin-top:6px;color:var(--t3)">夏普值「—」：${rs.map(v5E).join('；')}</div>`:''})()}<div style="font-size:11px;line-height:1.6;color:var(--t3);margin-top:6px">${fr.metrics_basis?v5E(`口徑：各股年化報酬與夏普值依實際日期跨度換算；${fr.metrics_basis.risk_free_note||''}；平均夏普只計夏普值可定義的股票。`):'口徑：此筆結果為舊版計算（年化依 K 棒數、夏普值以 5% 無風險利率計，夏普值無法計算的股票以 0 計入平均），重新執行回測即改用新口徑。'}</div>${b7Hdr(fr)}`:v5Empty('還沒有全市場回測結果','按左側「執行 TW50 全市場回測」，約需數分鐘，完成後在這裡顯示各成分股的勝率與報酬排行（實際檔數以完成結果為準，抓不到資料的股票不計入）。')));
  // 單筆報酬分布
  const bins=[-8,-6,-4,-2,0,2,4,6,8,12,16],hb=bins.map((b,i)=>tr.filter(t=>i===0?t.pnl_pct<-6:i===bins.length-1?t.pnl_pct>=12:t.pnl_pct>=bins[i-1]&&t.pnl_pct<b).length),hm=Math.max(1,...hb);
  const distC=v5Card('o-c4','單筆報酬分布',b7Rec(tr.length,d.n_trades),tr.length?`<div style="display:flex;flex-direction:column;gap:10px"><div style="display:flex;gap:4px;height:160px;align-items:flex-end">${hb.map((n,i)=>`<div style="flex:1;display:flex;flex-direction:column;align-items:center;gap:4px"><span class="o-mono" style="font-size:9px;color:var(--t3)">${n||''}</span><i style="display:block;width:100%;height:${(n/hm*130).toFixed(0)}px;border-radius:3px 3px 1px 1px;background:${bins[i]<=0?'var(--chart-down)':'var(--chart-up)'}"></i></div>`).join('')}</div><div style="display:flex;justify-content:space-between;font:400 10px/12px var(--mono);color:var(--t3)"><span>&lt; −6%</span><span>0</span><span>≥ +12%</span></div>
    <div class="o-inset" style="display:grid;grid-template-columns:1fr 1fr;gap:10px"><div class="o-stat">平均獲利<b class="up">${aw!=null?v5SP(aw,2):'—'}</b></div><div class="o-stat">平均虧損<b class="down">${al!=null?v5SP(al,2):'—'}</b></div></div></div>`:v5Empty('沒有交易',''));
  const bd=d.by_direction||{},dr=(n,x)=>`<div class="b7-rg"><span>${n}</span><span>${x.n_trades??'—'}</span><span><span style="display:inline-flex;align-items:center;gap:8px"><span class="o-bar" style="width:70px;height:6px;background:var(--s3)"><i style="flex:${x.win_rate||0};background:var(--ink)"></i><i style="flex:${100-(x.win_rate||0)}"></i></span><b style="font-weight:500">${b7Wr(x)}</b></span></span><span class="${v5C(x.total_pnl_twd)}" style="font-weight:500">${v5S(x.total_pnl_twd)}</span></div>`;
  const dirC=v5Card('o-c6','依方向分組','做多與做空分開統計',ok?`<div class="b7-rg" style="padding-top:0;font-size:11px;color:var(--t3)"><span>方向</span><span>筆數</span><span>勝率</span><span>總損益（元）</span></div>${dr('做多',bd.buy||{})}${dr('做空',bd.sell||{})}`:'<div class="o-lbl">—</div>');
  const res2={tp1:'達目標 1',tp2:'達目標 2',sl:'觸及停損',expired:'持有到期',timeout:'持有到期',forced_close:'期末強制平倉'};
  // 2026-10-28：參數敏感度需要多組回測，改為依出場結果分類（筆數、平均報酬、總損益）
  const grp={};tr.forEach(t=>{const k=t.result||'other';(grp[k]=grp[k]||[]).push(t);});
  const senC=v5Card('o-c6','依出場結果分類',b7Rec(tr.length,d.n_trades),ok&&tr.length?`<div class="b7-rg" style="padding-top:0;font-size:11px;color:var(--t3)"><span>結果</span><span>筆數</span><span>平均報酬</span><span>總損益（元）</span></div>${Object.entries(grp).sort((a,b)=>b[1].length-a[1].length).map(([k,a])=>{const av=a.reduce((x,t)=>x+t.pnl_pct,0)/a.length,sm=a.reduce((x,t)=>x+t.pnl_twd,0);return `<div class="b7-rg"><span>${v5E(res2[k]||k)}</span><span>${a.length}</span><span class="${v5C(av)}" style="font-weight:500">${v5SP(av,2)}</span><span class="${v5C(sm)}" style="font-weight:500">${v5S(sm)}</span></div>`;}).join('')}`:'<div class="o-lbl">—</div>');
  const ft=_x7.btF||'all',tl=tr.filter(t=>ft==='win'?t.pnl_pct>0:ft==='loss'?t.pnl_pct<0:true).slice().reverse();
  const tC=v5Card('o-c12','交易明細',b7Rec(tr.length,d.n_trades),tl.length?`<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>進場（第幾根）</th><th>方向</th><th>股數</th><th>進場</th><th>出場</th><th>停損</th><th>損益（含成本）</th><th>報酬</th><th>天數</th><th>出場原因</th><th>評分</th></tr></thead><tbody>${tl.map(t=>`<tr><td class="o-mono">${t.bar_in}→${t.bar_out}</td><td><span class="o-tag solid-${t.direction==='buy'?'up':'dn'}">${t.direction==='buy'?'多':'空'}</span></td><td>${v5F(t.shares,0)}</td><td>${x9Px(t.entry)}</td><td>${v5F(t.close)}</td><td>${v5F(t.sl)}</td><td class="${v5C(t.pnl_twd)}" style="font-weight:500">${v5S(t.pnl_twd)}</td><td><span class="o-tag ${v5C(t.pnl_pct)}">${v5SP(t.pnl_pct,2)}</span></td><td>${v5E(t.hold_days)}</td><td>${v5E(res2[t.result]||t.result)}</td><td>${v5E(t.score)}</td></tr>`).join('')}</tbody></table></div>`:'<div class="o-lbl">—</div>',`<div class="o-tabs">${[['all','全部'],['win','獲利'],['loss','虧損']].map(([k,n])=>`<button type="button" id="b7-f-${k}" class="tab${k===ft?' on':''}" aria-pressed="${k===ft}" onclick="_x7.btF='${k}';b7Draw()">${n}</button>`).join('')}</div>`);
  const pbd=(pr&&pr.by_direction)||{};
  const portC=v5Card('o-c8','組合級回測（單一共享帳戶）',
    pr?`${prOld?'上次成功 · ':''}${pr.n_tickers} 檔 · ${pr.n_days} 交易日 · ${pr.n_trades} 筆 · 同時持倉上限 ${pr.max_positions} · ${v5E(x8Date(pr.completed_at))}`
      :(pp.status==='running'?`執行中 ${pp.done||0}/${pp.total||'—'}（${v5E(pp.ticker||'')}）`:(pp.status==='error'?'上次執行失敗':'尚未執行')),
    b7Job(px)+(pr?`<div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px">
        <div class="o-stat">總報酬<b class="${v5C(pr.return_pct)}">${v5SP(pr.return_pct,2)}</b></div>
        <div class="o-stat">最大回撤<b class="${b7Ud(pr).has('max_drawdown')?'':'down'}">${b7Ud(pr).has('max_drawdown')?'—':'−'+v5FP(Math.abs(pr.max_drawdown),1)}</b></div>
        <div class="o-stat">夏普值<b>${b7Ud(pr).has('sharpe')?'—':v5F(pr.sharpe,2)}</b></div>
        <div class="o-stat">勝率<b>${b7Wr(pr)}</b></div>
        <div class="o-stat">最大同時持倉<b>${pr.max_concurrent}/${pr.max_positions}</b></div>
        <div class="o-stat">平均同時持倉<b>${v5F(pr.avg_concurrent,2)}</b></div>
        <div class="o-stat">多／空勝率<b>${b7Wr(pbd.buy)} / ${b7Wr(pbd.sell)}</b></div>
        <div class="o-stat">未平倉風險上限<b>${v5FP(pr.max_portfolio_risk_pct,1)}</b></div></div>
      <div class="o-lbl">${pr.metrics_valid===false?'權益曾歸零或資料不足，比率類指標無法計算，以「—」表示。':''}${v5E(pr.note||'')}</div><div style="font-size:11px;line-height:1.6;color:var(--t3);margin-top:6px">${v5E(b7Basis(pr.metrics_basis))}${Array.isArray(pr.trades)&&pr.n_trades>pr.trades.length?`逐筆交易只保存${v5E(b7Rec(pr.trades.length,pr.n_trades))}，上方統計以全部交易計算。`:''}</div>${b7Hdr(pr)}`
      :v5Empty('還沒有組合級回測結果','按左側「執行組合級回測」：模擬單一共享帳戶，在同時持倉上限、買力、未平倉風險上限（與正式發訊相同）下跨檔逐日交易，產出一條真實的帳戶權益曲線（有別於各檔獨立回測的加總）。')));
  /* U03：重繪整張卡片時保住焦點與游標（輪詢每 5 秒重繪；原本會把鍵盤焦點丟回頁首、打到一半的代號被覆蓋） */
  const ae=document.activeElement,fid=ae&&el.contains(ae)&&ae.id,sel=fid==='b7-t'?[ae.selectionStart,ae.selectionEnd]:null;
  el.innerHTML=set+resC+fullC+portC+distC+dirC+senC+tC;
  if(fid){const n=document.getElementById(fid);if(n){try{n.focus({preventScroll:true});if(sel)n.setSelectionRange(sel[0],sel[1]);}catch(e){}}}
}

// ---------- 每日報告 ----------
async function r7Load(){
  const seq=_x7.r7seq=(_x7.r7seq||0)+1;   // 快速切換盤前／盤後時，只採用最後一次請求的結果
  const q=`/api/report/${_x7.rk}?with_dates=1${_x7.rd?'&date='+_x7.rd:''}`;
  let rep=null,st=0;try{const r=await fetch(q,{cache:'no-store'});st=r.status;rep=await r.json();}catch(e){rep=null;}
  if(seq!==_x7.r7seq)return;
  _x7.rep={st,rep};
  const [s,inf,rk,tx,ec,hist,pos,cal,brd,to]=await Promise.all([x6Get('/api/state',30e3),x6Get('/api/market/inst-flow'),x6Get('/api/market/rankings'),x6Get('/api/taifex'),x6Get('/api/econ-calendar',600e3),x6Get('/api/index/history?months=14',600e3),(document.documentElement.classList.contains('is-owner')?x6Get('/api/positions',60e3):Promise.resolve(null)),x6Get('/api/calendar',600e3),x6Get('/api/market/breadth',120e3),x6Get('/api/market/turnover',600e3)]);
  if(seq!==_x7.r7seq)return;
  if(!_x7.c)_x7.c={ec,cal,s,wl:new Set()};
  _x7.rl={s,inf,rk,tx,ec,hist,pos,cal,brd,to};r7Draw();
}
function r7Kind(k){_x7.rk=k;_x7.rd=null;r7Load();}
function r7Date(d){_x7.rd=d;r7Load();}
function r7Narr(t){
  const lines=String(t||'').split('\n').map(x=>x.trim()).filter(Boolean);let h='';
  lines.forEach(l=>{const m=l.match(/^【(.+?)】(.*)$/);if(m){h+=`<h4>${v5E(m[1])}</h4>`;if(m[2].trim())h+=`<p>${v5E(m[2].trim())}</p>`;}else h+=`<p>${v5E(l)}</p>`;});
  return h;
}

// 每日報告頁首：基調＋關鍵數字（只用報告存檔的數字；休市日標註數據日期）
function r9Hero(R,tw,ix,closed,dd){
  const m=String(R.narrative||'').match(/基調偏向「([^」]+)」/),tone=m?m[1]:'';
  const tc=/偏多/.test(tone)?'up':/偏空/.test(tone)?'down':'';
  const it=k=>(tw.items||[]).find(i=>k.test(i.label))||{};
  const fg=it(/外資/),se=it(/情緒/),lu=it(/漲停/),otc=it(/櫃買/);
  const lag=dd&&dd!==R.date&&!closed&&R.kind==='postmarket';
  const k=(l,v,s2,c)=>`<div><span>${l}</span><b class="${c||''}">${v||'—'}</b><small>${s2||''}</small></div>`;
  return `<div class="r9-hero"><div class="r9-tone ${tc}"><span>今日基調</span><b>${v5E(tone||'—')}</b><small>${R.narrative_source==='ai'?'AI 綜合研判':'規則研判'}</small></div><div class="r9-ks">${k('加權指數'+((closed||lag)&&dd?' · '+dd.slice(5).replace('-','/')+' 收盤':''),v5E(ix.value),v5E(ix.chg||''),v5C(ix.raw_chg))}${k('櫃買指數',v5E(otc.value),v5E(otc.chg||''),v5C(otc.raw_chg))}${k('外資買賣超',v5E(fg.value),'',v5C(fg.raw))}${k('市場情緒',v5E(se.value),'')}${lu.value?k('漲停／跌停',v5E(lu.value),''):''}</div></div>`;
}
const R7_SRC=[['訊號與市場資料','/api/state'],['三大法人','/api/market/inst-flow'],['類股排行','/api/market/rankings'],['期貨籌碼','/api/taifex'],['加權指數日線','/api/index/history?months=14'],['持倉','/api/positions'],['漲跌家數','/api/market/breadth'],['成交統計','/api/market/turnover']];
function r7Draw(){
  const bar=document.getElementById('r7-bar'),el=document.getElementById('r7-body');if(!el)return;
  const {st,rep}=_x7.rep||{},R=rep&&rep.report,dates=(rep&&rep.dates)||[],L=_x7.rl||{},today=x7Today();
  const cur=R?R.date:(_x7.rd||today);
  bar.innerHTML=`<div class="o-tabs">${[['premarket','盤前報告'],['postmarket','盤後報告']].map(([k,n])=>`<button class="tab${k===_x7.rk?' on':''}" onclick="r7Kind('${k}')">${n}</button>`).join('')}</div>
    <div class="r7-dts">${dates.slice(0,6).reverse().map(d=>`<button class="r7-dt${d.date===cur?' on':''}" onclick="r7Date('${d.date}')">${+d.date.slice(8)}<small>週${x7Wk(d.date)}</small></button>`).join('')}</div><span style="flex:1"></span>${R?`<span class="o-mt">${v5E((R.generated_at||'').slice(11,16))} 產出 · ${R.narrative_source==='ai'?'AI 撰寫':'規則產生'}</span>`:''}<button class="btn own-only" onclick="rpRebuild('${_x7.rk==='premarket'?'premarket':'postmarket'}')">立即重新產生</button>`;
  /* 12/06 UI-11：報告 API 讀取失敗（連線中斷、逾時、伺服器錯誤）不再說成「還沒有產生／沒有報告」 */
  if(!R&&((rep&&(rep.load_failed||rep.code==='report_unreadable'))||(st!==503&&(st===0||st>=500||!rep)))){
    el.innerHTML=`<section class="o-card o-c12"><div class="o-cb">${v5Empty('報告讀取失敗','這次沒有讀到報告（連線或伺服器暫時有問題），不代表報告沒有產生。')}<div style="text-align:center;margin-top:10px"><button class="btn" onclick="r7Load()">重新讀取</button></div></div></section>`;return;}
  if(!R){   // 外行人首測 #30：標題講清楚是哪一天哪一份，內文說何時產生，並給「看最近一份」的出路
    const kn=_x7.rk==='premarket'?'盤前':'盤後',lt=dates.find(d=>d.date!==cur);
    const ttl=st===503?'每日報告暫時無法開啟':`${String(cur).slice(5).replace('-','/')} ${cur<today?'沒有'+kn+'報告':'的'+kn+'報告還沒有產生'}`;
    const body=st===503?'可能需要登入會員，或服務暫時忙碌；請確認登入狀態後稍後再試。':(kn==='盤前'?'盤前報告約在每日 08:35 自動產生。':'盤後報告約在每日 21:35 自動產生。')+(lt?(rep&&rep.dates_load_failed?'其他日期的報告有幾天這次讀不到，稍後再試。':''):(rep&&rep.dates_load_failed?'其他日期的清單這次讀不到，稍後再試。':'目前還沒有其他日期的報告。'));
    el.innerHTML=`<section class="o-card o-c12"><div class="o-cb">${v5Empty(ttl,body)}${st!==503&&lt?`<div style="text-align:center;margin-top:10px"><button class="btn" onclick="r7Date('${jsA(v5E(lt.date))}')">看最近一份（${v5E(lt.date.slice(5).replace('-','/'))}）</button></div>`:''}</div></section>`;return;}
  const F=R.facts||{},sec=id=>(F.sections||[]).find(s=>s.id===id)||{items:[]},isToday=R.date===today,post=R.kind==='postmarket';
  // 台股休市日：新報告帶 tw_trading_day；舊報告用官方加權日 K 的交易日判斷（盤後報告日期不在交易日內且早於最新交易日＝休市）
  const HD=((L.hist||{}).series||[]).map(p=>p.d),hLast=HD[HD.length-1]||'';
  const twClosed=post&&(R.tw_trading_day===false||(R.tw_trading_day==null&&HD.length&&!HD.includes(R.date)&&R.date<=hLast)||(R.tw_trading_day==null&&HD.length&&R.date>hLast&&R.date<today));
  const twDD=R.tw_data_date||(twClosed?HD.filter(d=>d<R.date).pop():'')||'';
  const kf=items=>`<div class="r7-kf">${items.map(it=>`<div class="o-stat">${v5E(it.label)}<b>${v5E(it.value)}</b>${it.chg?`<span class="${v5C(it.raw_chg)}" style="font-size:12px">${v5E(it.chg)}</span>`:''}</div>`).join('')}</div>`;
  const tw=sec('taiwan'),ix=(tw.items||[]).find(i=>/加權/.test(i.label))||{};
  // 導言取第一個段落（規則式報告第一段是「今日重點摘要」）；開頭的「（本段為…）」說明改放頁尾
  const narr0=String(R.narrative||'').split('\n').map(x=>x.trim()).filter(Boolean),note=narr0.filter(l=>l.startsWith('（')),narr=narr0.filter(l=>!l.startsWith('（'));
  const ledeL=narr[0]||'',lede=ledeL.replace(/^【[^】]*】/,'');
  const S=[];let n=0;const add=(t,h,body)=>{n++;S.push({id:'r7s'+n,no:String(n).padStart(2,'0'),t,h,body});};
  // 當日報告：頁首已有關鍵數字，這段改放盤面廣度與量能（資料日期須與報告日相同才顯示）
  const bOk=o=>o&&o.covered>0&&((o.advancers||0)+(o.decliners||0))>0&&o.quote_date===R.date,BR=L.brd||{},TV=((L.to||{}).days||[]),tvl=TV.find(x=>x.d===R.date),tvi=TV.indexOf(tvl),t5=tvi>0?TV.slice(Math.max(0,tvi-5),tvi):[],a5=t5.length?t5.reduce((a,x)=>a+(x.value||0),0)/t5.length:null;
  const bb=(n,o)=>{const t=(o.advancers||0)+(o.unchanged||0)+(o.decliners||0)||1;return `<div class="r9-br"><div><b>${n}</b><span><span class="up">漲 ${o.advancers}</span> · 平 ${o.unchanged||0} · <span class="down">跌 ${o.decliners}</span></span><span>漲停 ${o.limit_up??0}／跌停 ${o.limit_down??0}</span></div><div class="o-bar" style="height:10px"><i style="flex:${o.advancers};background:var(--o-cu,var(--up))"></i><i style="flex:${o.unchanged||0};background:var(--s3)"></i><i style="flex:${o.decliners};background:var(--o-cd,var(--down))"></i></div><small>上漲比例 ${v5FP(o.advancers/t*100,0)}</small></div>`;};
  const brH=[bOk(BR.tse)?bb('上市',BR.tse):'',bOk(BR.otc)?bb('上櫃',BR.otc):''].join('');
  if(isToday&&post&&(brH||tvl))add('盤面廣度與量能','漲跌家數與成交金額',`${brH}${brH?'<div class="o-lbl">漲跌家數不含 ETF、注意股與處置股，與證交所／櫃買公布的家數會有差距。</div>':''}${tvl?`<div class="r9-tv"><div><span>上市成交金額</span><b>${v5F(tvl.value/1e8,0)} 億</b></div>${a5?`<div><span>前 5 日均</span><b>${v5F(a5/1e8,0)} 億</b></div><div><span>量能</span><b class="${v5C(tvl.value-a5)}">${tvl.value>=a5?'放量':'量縮'} ${v5SP((tvl.value/a5-1)*100,1)}</b></div>`:''}<div><span>成交筆數</span><b>${tvl.trades?v5F(tvl.trades/1e4,1)+' 萬':'—'}</b></div></div>`:''}`);
  else add('市場摘要',post?'台股盤後':'台股前一交易日',kf(tw.items||[]));
  add('系統解讀',R.narrative_source==='ai'?'AI 依當日已驗證數字撰寫':'依規則整理',`<div class="r7-narr">${r7Narr(narr.filter(l=>l!==ledeL).join('\n'))||'<p>—</p>'}</div>`);
  if(!R.member_view)add('國際盤勢','美股、商品、利率與匯率',['us','commodities','rates_fx'].map(id=>{const s=sec(id);return s.items&&s.items.length?`<div class="o-lbl">${v5E(s.title)}</div>${kf(s.items)}`:'';}).join(''));
  if(isToday){
    const H=((L.hist||{}).series||[]).slice(-60),c=H.map(p=>p.c);
    if(c.length>20){const ma=c.map((_,i)=>i<19?null:c.slice(i-19,i+1).reduce((a,b)=>a+b,0)/20),vals=[...c,...ma.filter(v=>v!=null)],lo=Math.min(...vals),hi=Math.max(...vals),rg=(hi-lo)||1,W=680,y=v=>(10+(1-(v-lo)/rg)*140).toFixed(1),x=i=>(i*W/(c.length-1)).toFixed(1),ln=c.map((v,i)=>(i?'L':'M')+x(i)+','+y(v)).join(' '),ml=ma.map((v,i)=>v==null?'':(ma[i-1]==null?'M':'L')+x(i)+','+y(v)).join('');
      const last=c[c.length-1],m20=ma[ma.length-1],above=c.slice(-10).filter((v,i)=>v>ma[ma.length-10+i]).length;
      add('大盤技術面',`收盤${last>m20?'站上':'跌破'} 20 日均線${H.length?' · '+v5E(x6Md(H[H.length-1].d))+' 收盤':''}`,`<svg viewBox="0 0 ${W} 160" preserveAspectRatio="none" style="display:block;width:100%;height:160px" role="img" aria-label="加權指數近 60 日走勢"><path d="M0 10H${W} M0 80H${W} M0 150H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${ln} L${W},150 L0,150 Z" fill="var(--acc-soft)"/><path d="${ln}" fill="none" stroke="var(--acc)" stroke-width="2" vector-effect="non-scaling-stroke"/><path d="${ml}" fill="none" stroke="var(--amber)" stroke-width="1.5" stroke-dasharray="4 3" vector-effect="non-scaling-stroke"/></svg><div style="display:flex;gap:14px"><span class="o-leg"><i style="background:var(--acc)"></i>加權指數 ${v5F(last)}</span><span class="o-leg"><i style="background:var(--amber)"></i>20 日均線 ${v5F(m20,0)}</span></div><p>收盤距 20 日均線 ${v5SP((last/m20-1)*100,2)}，近 10 個交易日有 ${above} 天收在 20 日均線之上。</p>`);}
    const am=((L.inf||{}).foreign_amount||{}).amounts||{},T=(L.tx||{}).items||{};
    add('資金與籌碼',`三大法人${(L.inf||{}).foreign_amount&&L.inf.foreign_amount.date?' '+v5E(x6Md(L.inf.foreign_amount.date)):''} · 期貨${(L.tx||{}).date?' '+v5E(x6Md(L.tx.date)):''}`,`<div class="r7-kf"><div class="o-stat">外資及陸資<b class="${v5C(am.foreign)}">${am.foreign!=null?v5S(am.foreign/1e8,1)+' 億':'—'}</b></div><div class="o-stat">投信<b class="${v5C(am.trust)}">${am.trust!=null?v5S(am.trust/1e8,1)+' 億':'—'}</b></div><div class="o-stat">自營商<b class="${v5C(am.dealer)}">${am.dealer!=null?v5S(am.dealer/1e8,1)+' 億':'—'}</b></div><div class="o-stat">外資大台淨部位<b class="${v5C((T['外資及陸資']||{}).tx_net_oi)}">${v5S((T['外資及陸資']||{}).tx_net_oi)} 口</b></div>${(()=>{const mg=(((L.s||{}).market_overview)||{}).margin||{},b=Number(mg.balance);return mg.balance!=null&&isFinite(b)&&b>0?`<div class="o-stat">上市融資餘額${mg.date?' '+v5E(x6Md(mg.date)):''}<b>${v5F(b/1e5,1)} 億 <span class="${v5C(mg.chg_pct)}" style="font-size:12px">${mg.chg_pct==null?'':v5SP(mg.chg_pct,2)}</span></b></div>`:'';})()}</div>${(L.tx||{}).foreign_note?`<p>${v5E(L.tx.foreign_note)}</p>`:''}`);
    const _xr=x6Sec(L.rk),heat=_xr.heat.slice().sort((a,b)=>b.avg-a.avg),hs=[...heat.slice(0,3),...heat.slice(-3)],hmx=Math.max(1,...hs.map(h=>Math.abs(h.avg)));
    if(hs.length)add('類股輪動',`${v5E((heat[0]||{}).sector||'')}領漲；${v5E((heat[heat.length-1]||{}).sector||'')}最弱${_xr.only?'（'+v5E(_xr.lbl)+'）':''}${x6RkLbl(L.rk,'ALL')?' · '+v5E(x6RkLbl(L.rk,'ALL')):''}`,`<div style="display:flex;flex-direction:column;gap:4px;max-width:680px">${hs.map(h=>{const w=(Math.abs(h.avg)/hmx*100).toFixed(0)+'%';return `<div class="r7-sb"><span>${v5E(secS(h.sector))}</span><span class="l"><i style="width:${h.avg<0?w:'0%'};background:var(--chart-down)"></i></span><span><i style="width:${h.avg>0?w:'0%'};background:var(--chart-up)"></i></span><span class="o-mono ${v5C(h.avg)}" style="text-align:right">${x6Pct(h.avg)}</span></div>`;}).join('')}</div>`);
    const _own=document.documentElement.classList.contains('is-owner');   // 方案 B：今日訊號、持倉只給站主
    const sg=((L.s||{}).active_signals)||[];
    if(_own)add('今日訊號',sg.length?`${sg.length} 檔有效訊號`:'今日沒有新訊號',sg.length?sg.slice(0,3).map(x=>`<div class="o-inset r7-sig"><div class="o-stat">${v5E(x.name)} ${v5E(x.code||x.ticker)}<b>${x.direction==='buy'?'多方':'空方'} · 評分 ${v5E(x.score)}</b></div><div class="o-stat">收盤<b>${v5F(x.current_price)} <span class="${v5C(x.change_pct)}" style="font-size:12px">${x6Pct(x.change_pct)}</span></b></div><div class="o-stat">進場區間<b>${v5F(x.entry_zone_low)}–${v5F(x.entry_zone_high)}</b></div><div class="o-stat">停損<b class="down">${v5F(x.stop_loss)}</b></div><div class="o-stat">目標 1／2<b class="up">${v5F(x.tp1)} / ${v5F(x.tp2)}</b></div><div class="o-stat">規則試算股數<b>${x.suggested_shares>0?Number(x.suggested_shares).toLocaleString()+' 股':'—'}</b></div></div>`).join(''):'<p>收盤後掃描沒有符合條件的股票。</p>');
    const op=((L.pos||{}).open)||[];
    if(_own)add('持倉追蹤',op.length?`追蹤中 ${op.length} 檔`:(L.pos?'目前沒有追蹤中的部位':'持倉資料暫時讀不到'),op.length?`<div>${op.slice(0,6).map(p=>`<div class="o-row2" style="align-items:center"><span style="flex:1;font:500 14px/20px var(--sans)">${v5E(p.name)} <span class="o-mono" style="color:var(--t3)">${v5E(p.code)}</span></span><span style="font-size:13px;color:var(--t3)">${p.direction==='buy'?'多':'空'} · 持有 ${p.days_held??'—'} 日 · 停損 ${x9Px(p.stop)}</span></div>`).join('')}</div>`:'<p>訊號成立後會自動追蹤停損與目標。</p>');
    let evs=[];try{evs=c7Events();}catch(e){}
    const end=x7Add(today,10),up=evs.filter(e=>e.date>today&&e.date<=end&&(e.imp>=2||e.cat==='ex'));
    const exDays={};up.filter(e=>e.cat==='ex').forEach(e=>{(exDays[e.date]=exDays[e.date]||[]).push(e);});
    const rows=[...up.filter(e=>e.cat!=='ex'),...Object.entries(exDays).map(([d,a])=>({date:d,time:'',cat:'ex',cc:'TW',imp:a.some(x=>x.mine)?3:1,t:`除權息 ${a.length} 檔`,note:a.slice(0,4).map(x=>String(x.t).replace(/ (除權息|除息|除權)$/,'')).join('、')+(a.length>4?' 等':'')}))].sort((a,b)=>(a.date+(a.time||''))<(b.date+(b.time||''))?-1:1).slice(0,8);
    const CL={cb:'央行',fut:'期權',ex:'除權息',rev:'營收',macro:'總經',hol:'休市'};
    add('近期關注','未來 10 天的重要日程（台北時間）',rows.length?`<div class="r9-up">${rows.map(e=>`<div class="r9-ur" data-c="${e.cat}"><span class="r9-ud"><b>${+e.date.slice(5,7)}/${+e.date.slice(8)}</b><small>週${x7Wk(e.date)}${e.time?' '+v5E(e.time):''}</small></span><span class="r9-ut"><b>${v5E(e.t)}</b>${e.note?`<small>${v5E(e.note)}</small>`:''}</span><span class="o-tag">${CL[e.cat]||'事件'}</span></div>`).join('')}</div><div class="o-lbl" style="margin-top:8px"><a class="o-lk" onclick="go('calendar')">完整財經日曆 →</a></div>`:'<p>未來 10 天沒有重要日程。</p>');
  }
  const news=(F.news||[]).slice(0,8);
  if(news.length)add('重大訊息','上市櫃公司公告',`<div>${news.map(x=>`<div class="o-row2" style="align-items:flex-start"><span class="o-tag ${x.negative?'alert':''}" style="flex:none">${v5E(x.code)}</span><span style="flex:1;min-width:0;font:500 13px/19px var(--sans)">${v5E(x.name)}：${v5E(x.subject)}<span style="display:block;font:400 12px/16px var(--sans);color:var(--t3)">${v5E(x.date)} ${v5E(x.time||'')}</span></span></div>`).join('')}</div>`);
  const dd=new Date(R.date+'T00:00:00Z');
  const doc=`<article class="o-card o-c8 r7-doc"><div class="r7-hd"><div class="o-row" style="gap:8px;flex-wrap:wrap"><span class="o-tag">${post?'盤後報告':'盤前報告'}</span><span class="o-tag">${R.narrative_source==='ai'?'AI 撰寫':'規則產生'}</span><span class="o-tag ${(R.missing||[]).length?'warn':''}"${(R.missing||[]).length?'':' style="background:#e9f5f0;color:#1c7a5e"'}>${(R.missing||[]).length?'缺 '+R.missing.length+' 項資料':'資料完整'}</span></div>
    <h2>${dd.getUTCFullYear()} 年 ${dd.getUTCMonth()+1} 月 ${dd.getUTCDate()} 日（${x7Wk(R.date)}）${post?'盤後':'盤前'}報告</h2>${lede?`<p>${v5E(lede)}</p>`:''}
    ${twClosed?`<div class="r9-closed"><b>台股休市</b><span>今天台股沒有交易，報告中的台股數字為最近交易日${twDD?' '+v5E(twDD.slice(5).replace('-','/'))+'（'+x7Wk(twDD)+'）':''}收盤${R.member_view?'':'；國際市場為最新行情'}。</span></div>`:''}
    ${r9Hero(R,tw,ix,twClosed,twDD)}</div>
    ${S.map(s=>`<section id="${s.id}"><span class="r7-no">${s.no} · ${s.t}</span><h3>${s.h}</h3>${s.body}</section>`).join('')}
    ${isToday?'':'<div class="o-lbl">歷史報告只顯示當日存檔的內容（市場摘要、系統解讀、'+(R.member_view?'':'國際盤勢、')+'重大訊息）。</div>'}
    <div class="o-foot" style="background:var(--s2);margin-top:0"><b>i</b><span>${note.length?v5E(note.join(' '))+' ':''}本報告由系統依產生當時可取得的資料自動產生（下方資金、類股、技術面區塊為開啟頁面時的最新資料）${(R.missing||[]).length?'；暫缺：'+v5E(R.missing.join('、')):''}${(F.sections||[]).some(s=>(s.items||[]).some(it=>it.source==='coingecko'))?'；加密貨幣報價 Powered by <a href="https://www.coingecko.com/" target="_blank" rel="noopener noreferrer">CoinGecko</a>':''}，不構成投資建議。</span></div></article>`;
  const sg=((L.s||{}).active_signals)||[],am=((L.inf||{}).foreign_amount||{}).amounts||{};
  const hl=`<section class="o-card o-dark"><div class="o-ch"><div><h2>重點</h2><span class="o-mt">${v5E(R.date.slice(5).replace('-','/'))} ${post?'收盤':'盤前'}</span></div></div><div class="o-cb">
    <div class="o-row2" style="align-items:center"><span style="flex:1;color:#a1a1a8;font-size:13px">加權指數</span><b style="font-weight:500" class="${v5C(ix.raw_chg)}">${v5E(ix.value||'—')} ${v5E(ix.chg||'')}</b></div>
    ${(tw.items||[]).filter(i=>/外資|情緒|上漲/.test(i.label)).map(i=>`<div class="o-row2" style="align-items:center"><span style="flex:1;color:#a1a1a8;font-size:13px">${v5E(i.label)}</span><b style="font-weight:500">${v5E(i.value)}</b></div>`).join('')}
    ${isToday&&document.documentElement.classList.contains('is-owner')?`<div class="o-row2" style="align-items:center"><span style="flex:1;color:#a1a1a8;font-size:13px">新訊號</span><b style="font-weight:500">${sg.length} 檔${sg[0]?' · '+v5E(sg[0].name):''}</b></div>`:''}</div></section>`;
  const toc=`<section class="o-card"><div class="o-ch"><h2>目錄</h2></div><nav class="o-cb r7-toc" aria-label="報告目錄">${S.map(s=>`<a onclick="document.getElementById('${s.id}').scrollIntoView({behavior:'smooth',block:'start'})"><span>${s.no}</span>${s.t}</a>`).join('')}</nav></section>`;
  const past=`<section class="o-card"><div class="o-ch"><div><h2>歷史報告</h2><span class="o-mt">${rep&&rep.dates_load_failed?(dates.length?`近 ${dates.length} 份（部分日期這次讀不到）`:'日期清單這次讀不到'):`近 ${dates.length} 份`}</span></div></div><div class="o-cb" style="padding-top:6px">${dates.length?dates.slice(0,8).map(d=>`<div class="o-row2" style="align-items:center;cursor:pointer" onclick="r7Date('${d.date}')"><span class="o-mono" style="width:44px;font-size:12px;color:var(--t3)">${d.date.slice(5).replace('-','/')}</span><span style="flex:1;min-width:0;font:500 13px/18px var(--sans);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${v5E(d.headline||'—')}</span>${d.twii_chg!=null?`<span class="o-tag ${v5C(d.twii_chg)}">${x6Pct(d.twii_chg)}</span>`:''}</div>`).join(''):'<div class="o-lbl">—</div>'}</div></section>`;
  el.innerHTML=(isToday?x6FailNote(document.documentElement.classList.contains('is-owner')?R7_SRC:R7_SRC.filter(x=>x[1]!=='/api/positions')):'')+doc+`<aside class="o-c4 r7-aside">${hl+toc+past}</aside>`;
}

// ---------- 財經日曆 ----------
async function c7Load(){
  const [ec,cal,s,wl]=await Promise.all([x6Get('/api/econ-calendar',600e3),x6Get('/api/calendar',600e3),x6Get('/api/state',30e3),k6Watch()]);
  _x7.c={ec,cal,s,wl:new Set(wl||[])};if(window.innerWidth<640)_x7.cv='list';c7Draw();
  // 伺服器剛啟動時總經日曆尚未預熱（回 no_source／空清單）：每 60 秒強制重抓，最多 10 次，拿到就重畫
  if(!((ec&&ec.events)||[]).length&&!_x7.ecRetry){let k=0;_x7.ecRetry=setInterval(async()=>{k++;const e2=await x6Get('/api/econ-calendar',0);if(((e2&&e2.events)||[]).length){_x7.c.ec=e2;if(window._curPage==='calendar')c7Draw();}if(((e2&&e2.events)||[]).length||k>=10){clearInterval(_x7.ecRetry);_x7.ecRetry=null;}},60e3);}
  if(!_x7.cdT)_x7.cdT=setInterval(()=>{if(window._curPage==='calendar')c7Cd();},1000);
}
// 聯準會官網 FOMC 行事曆（2026-12-16 查證，頁面 2026-11-18 更新）：會議第二天（美東）＝公布決議日。2027 年沒有 12 月會議。
const C9_FOMC=['2026-01-28','2026-03-18','2026-04-29','2026-06-17','2026-07-29','2026-09-16','2026-10-28','2026-12-09','2027-01-27','2027-03-17','2027-04-28','2027-06-09','2027-07-28','2027-09-15','2027-10-27','2027-11-17'];
const C16_SEP=new Set(['2026-03-18','2026-06-17','2026-09-16','2026-12-09','2027-03-17','2027-06-09','2027-09-15','2027-11-17']);   // 同時公布經濟預測摘要（點陣圖）
// FOMC 會議紀要：官網列出的公布日（美東 14:00）。尚未公告的場次不推算、不列。
const C16_MIN=['2026-02-18','2026-04-08','2026-05-20','2026-07-08','2026-08-19','2026-10-07','2026-11-18'];
// 美國調查類數據（不在 FRED 發布排程內）：只列發布機構官網寫明的「下一次」日期（2026-12-17 查證），之後的日期官網公布後再加，不推算。
const C16_USX=[['2026-12-18','密西根大學消費者信心（12 月終值）','密西根大學 Surveys of Consumers 官網：12/18 美東 10:00 公布 12 月終值'],
  ['2026-12-22','美國消費者信心指數（世界大型企業研究會）','The Conference Board 官網：12/22 美東 10:00 公布']];
// 台灣央行理監事聯席會議。2026 年：央行 2025/12/18 新聞稿（下午 2 時開會，會後發布決議並舉行記者會）。
// 2027 年：央行 2026/12/17（115）新聞發布第 203 號，只寫日期與「會後舉行記者會」，沒寫開會時刻，所以不沿用 14:00。
// https://www.cbc.gov.tw/tw/cp-302-197354-6795d-1.html
const C16_CBC=['2026-03-19','2026-06-18','2026-09-17','2026-12-17','2027-03-18','2027-06-17','2027-09-23','2027-12-16'];
/* 手動維護的日期清單：最後一筆也過了，就提醒站主去官網補（會員頁不出現這則提醒） */
function c16Exp(t){const mi=C16_USX.filter(x=>/密西根/.test(x[1])).map(x=>x[0]),cb=C16_USX.filter(x=>!/密西根/.test(x[1])).map(x=>x[0]);
  return [['FOMC 會議日程',C9_FOMC,'聯準會官網會議日程'],['FOMC 會議紀要公布日',C16_MIN,'聯準會官網會議日程'],['密西根大學消費者信心',mi,'密西根大學 Surveys of Consumers 官網'],['世界大型企業研究會消費者信心',cb,'The Conference Board 官網'],['台灣央行理監事會',C16_CBC,'中央銀行官網新聞稿']].map(([n,a,u])=>({n,u,last:a.slice().sort().pop()||''})).filter(x=>x.last<t);}
function c16OpsCard(){const a=c16Exp(x7Today());if(!a.length)return '';
  return `<section class="ops-card" data-st="warn" data-fold="0" data-t="財經日曆的手動日期"><h4><span>財經日曆的手動日期</span><span class="ops-st" data-st="warn">注意</span></h4><div class="ops-scope">這些日期沒有可自動讀取的官方清單，要到官網查到後補進程式</div><dl>${a.map(x=>`<div class="ops-kv"><dt>${v5E(x.n)}</dt><dd>最後一筆 ${v5E(x.last||'—')} 已過；到 ${v5E(x.u)} 查下一次</dd></div>`).join('')}</dl><div class="ops-note">官網還沒公布就先不補，不推算。</div></section>`;}
// 月營收申報期限經金管會公告延長者（期限月份 → [截止日, 說明]）
const C16_REVX={'2027-02':['2027-02-15','金管會 2026/12/03 公告：116 年 1 月營收申報期限延長至 2/15（保險業及有保險子公司者至 2/19）']};
// 美東夏令時間（3 月第二個週日～11 月第一個週日）
const c16Dst=d=>{const y=+d.slice(0,4),a=new Date(Date.UTC(y,2,1)),b=new Date(Date.UTC(y,10,1)),s1=1+((7-a.getUTCDay())%7)+7,e1=1+((7-b.getUTCDay())%7);return d>=`${y}-03-${String(s1).padStart(2,'0')}`&&d<`${y}-11-${String(e1).padStart(2,'0')}`;};
const c16Md=d=>`${+d.slice(5,7)}/${+d.slice(8)}`;
// ISO 週次（週一為一週開始、含 1/4 的那週為第 1 週）
function c16Wk(d){const x=new Date(d+'T00:00:00Z'),w=(x.getUTCDay()+6)%7;x.setUTCDate(x.getUTCDate()-w+3);const y=x.getUTCFullYear(),f=new Date(Date.UTC(y,0,4));return 1+Math.round(((x-f)/864e5-3+((f.getUTCDay()+6)%7))/7);}
// 處置／注意期間格式統一成 MM/DD–MM/DD（來源有「115/10/28~115/11/03」「1151029~1151106」「115.10.28」等）
function c9Per(p){const m=String(p||'').match(/\d{3}[\/.]?\d{2}[\/.]?\d{2}/g);if(!m)return v5E(p||'');const f=x=>{const d=x.replace(/\D/g,'');return d.slice(3,5)+'/'+d.slice(5,7);};return m.map(f).join(' – ');}
function c7Events(){
  const {ec,cal,s,wl}=_x7.c||{},out=[],sig=new Set((((s||{}).active_signals)||[]).map(x=>String(x.code||String(x.ticker||'').split('.')[0])));
  (((ec||{}).events)||[]).forEach(e=>out.push({date:e.date,time:e.time||'',et:e.time_et||'',cc:'US',imp:e.importance==='高'?3:e.importance==='中'?2:1,t:e.zh,cat:/利率決議|FOMC|央行|理監事|ECB|日銀/.test(e.zh||'')?'cb':'macro',p:e.prev,f:e.estimate,a:e.actual,u:e.unit||'',src:e.source||'',stale:e.stale_from?e.stale_from.at:null,nums:true}));
  ((((cal||{}).ex)||{}).items||[]).forEach(x=>{const mine=x.mine||sig.has(String(x.code))||wl.has(String(x.code).toUpperCase());out.push({date:x.date,time:'',cc:x.code,imp:mine?3:1,t:`${x.name||''} ${x.type?(String(x.type).length===1?'除'+x.type:x.type):'除權息'}`,note:(+x.cash>0?`現金 ${v5F(x.cash,2)} 元`:'股票股利')+(x.market==='OTC'?' · 上櫃':''),cat:'ex',mine});});
  /* 2026-12-27 法說會：公告內文寫明日期的才列；同公司之後另有更正／取消公告的加註，不自行判斷作廢 */
  ((((cal||{}).conferences)||{}).items||[]).forEach(x=>{const mine=wl.has(String(x.code).toUpperCase());out.push({date:x.date,time:x.time||'',cc:x.code,imp:mine?2:1,t:`${x.name||''} 法說會`,note:`${x.changed?'公司之後另有更正或取消公告，請以最新公告為準 · ':''}${x.end?'至 '+c16Md(x.end)+' · ':''}${c16Md(x.announced)} 公告`,cat:'conf',mine});});
  // 2026-12-16：休市日（證交所休市表＋靜態清單，後端 /api/calendar 提供）。讀不到時不順延，但在說明裡講清楚。
  const hol=(cal||{}).holidays||{},H=new Set(hol.dates||[]),hOk=H.size>0,HN=hol.names||{};
  const biz=d=>{const w=new Date(d+'T00:00:00Z').getUTCDay();return w>0&&w<6&&!H.has(d);};
  const nb=d=>{let x=d,i=0;while(!biz(x)&&i++<20)x=x7Add(x,1);return x;};
  const sh=(o,d)=>(o!==d?`；原訂 ${c16Md(o)} 休市，順延至 ${c16Md(d)}`:'')+(hOk?'':'（休市表暫時讀不到，未檢查是否順延）');
  const t=x7Today(),y0=+t.slice(0,4),m0=+t.slice(5,7)-1,lo=x7Add(t,-63),hi=x7Add(t,120);
  // 月營收：證交法第 36 條每月 10 日前公告申報上月營收；期限末日遇假日依行政程序法第 48 條順延；金管會公告延長者依公告
  for(let k=-1;k<3;k++){const o=new Date(Date.UTC(y0,m0+k,10)).toISOString().slice(0,10),ym=o.slice(0,7),pm=+new Date(Date.UTC(y0,m0+k-1,1)).toISOString().slice(5,7),x=C16_REVX[ym];
    let d=o,i=0;if(x)d=x[0];else while(([0,6].includes(new Date(d+'T00:00:00Z').getUTCDay())||H.has(d))&&i++<20)d=x7Add(d,1);
    out.push({date:d,time:'',cc:'TW',imp:2,t:`${pm} 月營收公布截止`,note:x?x[1]:'證券交易法第 36 條：每月 10 日前公告申報上月營收；期限末日遇假日順延'+(d!==o?`（原訂 ${c16Md(o)}，順延至 ${c16Md(d)}）`:''),cat:'rev'});}
  // 期交所規則（2026-12-16 查證商品規格）：月契約最後交易日＝交割月份第三個週三；週三、週五到期的週選擇權；
  // 最後交易日遇休市順延至次一營業日；到期契約最後交易日 13:30 收盤
  const third=new Set();
  for(let k=-3;k<6;k++){const f=new Date(Date.UTC(y0,m0+k,1)),o=new Date(Date.UTC(f.getUTCFullYear(),f.getUTCMonth(),1+((3-f.getUTCDay()+7)%7)+14)).toISOString().slice(0,10),d=nb(o);third.add(o);
    out.push({date:d,time:'13:30',cc:'TX',imp:2,t:'台指期／台指選月結算',note:'期交所規則：交割月份第三個週三為最後交易日，到期契約 13:30 收盤'+sh(o,d),cat:'fut'});}
  const wk={};   // 同一天順延撞在一起的週契約合併成一筆（例如春節後第一個交易日），並註明以期交所公告為準
  for(let d0=lo;d0<=hi;d0=x7Add(d0,1)){const w=new Date(d0+'T00:00:00Z').getUTCDay();if(!(w===3||w===5)||third.has(d0))continue;(wk[nb(d0)]=wk[nb(d0)]||[]).push([d0,w]);}
  Object.entries(wk).forEach(([d,a])=>{if(a.length===1){const [d0,w]=a[0];out.push({date:d,time:'13:30',cc:'TXO',imp:1,t:`台指選擇權週${w===3?'三':'五'}契約結算`,note:`期交所週${w===3?'三':'五'}到期週選擇權最後交易日，13:30 收盤`+sh(d0,d),cat:'fut'});return;}
    out.push({date:d,time:'13:30',cc:'TXO',imp:1,t:`台指選擇權週契約結算（${a.length} 個）`,note:`原訂 ${a.map(([d0])=>c16Md(d0)).join('、')} 到期的週契約遇休市，依規則順延至 ${c16Md(d)}；實際掛牌與到期以期交所公告為準`,cat:'fut'});});
  (hol.dates||[]).forEach(d=>{if(d<lo||d>hi)return;out.push({date:d,time:'',cc:'TW',imp:2,t:'台股休市'+(HN[d]?`（${HN[d]}）`:''),note:'證交所開休市日期',cat:'hol'});});
  (hol.us_dates||[]).forEach(d=>{if(d<lo||d>hi)return;out.push({date:d,time:'',cc:'US',imp:1,t:'美股休市',note:'紐約證交所例行休市（依交易所規則推算）',cat:'hol'});});
  // FOMC：美東 14:00 公布＝台北隔天 02:00（夏令）或 03:00（冬令）
  C9_FOMC.forEach(d=>{const ann=x7Add(d,1);if(out.some(e=>e.cat==='cb'&&e.date===ann&&/FOMC/.test(e.t||'')&&!/紀要/.test(e.t||'')))return;out.push({date:ann,time:c16Dst(d)?'02:00':'03:00',et:'14:00 ET',cc:'US',imp:3,t:'美國 FOMC 利率決議',note:`聯準會 ${c16Md(d)}（美東）會議結束後公布${C16_SEP.has(d)?'，同時公布經濟預測摘要（點陣圖）':''}；來源：聯準會官網會議日程`,cat:'cb'});});
  C16_MIN.forEach(d=>{const ann=x7Add(d,1);if(out.some(e=>e.date===ann&&/紀要/.test(e.t||'')))return;out.push({date:ann,time:c16Dst(d)?'02:00':'03:00',et:'14:00 ET',cc:'US',imp:2,t:'FOMC 會議紀要',note:'聯準會官網公布的會議紀要發布日',cat:'cb'});});
  C16_USX.forEach(([d,t,n])=>{if(out.some(e=>e.cc==='US'&&e.date===d&&(/密西根/.test(t)?/密西根/:/消費者信心/).test(e.t||'')))return;const dst=c16Dst(d);out.push({date:d,time:dst?'22:00':'23:00',et:'10:00 ET',cc:'US',imp:2,t,note:n,cat:'macro'});});
  C16_CBC.forEach(d=>out.push(d<'2027'?{date:d,time:'14:00',tl:'14:00 開會',until:'23:59',cc:'TW',imp:3,t:'台灣央行理監事會（利率決議）',note:'下午 2 時開會，會後發布決議新聞稿並舉行記者會（央行未公布確切時刻）；日程來源：央行新聞稿',cat:'cb'}
    :{date:d,time:'',tl:'會後公布',until:'23:59',cc:'TW',imp:3,t:'台灣央行理監事會（利率決議）',note:'當天開會，會後公布決議並舉行記者會（央行新聞稿沒有寫開會時刻）；日程來源：央行 2026/12/17 新聞稿',cat:'cb'}));
  return out.sort((a,b)=>(a.date+a.time)<(b.date+b.time)?-1:1);
}
// 美國重要指標一句話說明（固定知識，非數據）
const C11_WHY=[[/會議紀要/,'揭露上次會議委員對利率路徑的討論，常牽動降息預期'],[/理監事/,'決定台灣政策利率與信用管制，影響新台幣匯率與金融、營建股'],[/FOMC|利率決議/,'決定聯邦基金利率，牽動美元、美債殖利率與全球資金流向'],[/PCE/,'聯準會最重視的通膨指標，偏高會降低降息機率'],[/CPI|消費者物價/,'美國通膨主要指標，高於前值通常壓抑降息預期、對成長股不利'],[/PPI|生產者物價/,'企業端通膨，常領先 CPI'],[/非農|NFP/,'美國就業最重要數據，強於預期利率易走高'],[/初領|失業救濟/,'每週公布的勞動市場即時溫度計，增加代表就業轉弱'],[/失業率/,'就業市場強弱，影響聯準會政策方向'],[/GDP/,'美國經濟成長速度'],[/零售銷售/,'美國消費動能，占經濟約七成'],[/ISM|PMI/,'製造／服務業景氣，50 以上為擴張'],[/台指期.*結算/,'結算日前後權值股易有大單進出，波動放大'],[/週.契約結算/,'週選擇權到期，盤中可能有短線波動'],[/JOLTS|職位空缺/,'勞動需求指標，職缺減少代表就業市場降溫']];
const c11Why=t=>{const m=C11_WHY.find(([r])=>r.test(t||''));return m?m[1]:'';};
// 總經數字格式：「人」超過萬改用萬人、% 兩位小數、整數不帶 .00
function c10N(v,u){const n=Number(v);if(v==null||!isFinite(n))return '—';u=u||'';
  if(u==='人'&&Math.abs(n)>=1e4)return v5F(n/1e4,1)+' 萬人';
  if(u.startsWith('%'))return v5FP(n,2);
  return (Number.isInteger(n)?v5F(n,0):v5F(n,2))+(u?' '+u:'');}
// 12/26 FRED API 使用條款要求：顯眼處放這句指定聲明、附條款連結（服務條款頁另載明使用者受其拘束）。ADP 數列依其標籤標示出處
const _FRED_NOTE='<span lang="en">This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.</span> <a href="https://fred.stlouisfed.org/docs/api/terms_of_use.html" target="_blank" rel="noopener noreferrer">FRED® API 使用條款</a>；ADP 民間就業：Source: Automatic Data Processing, Inc. via FRED®';
function c11Src(){const ec=(_x7.c||{}).ec||{},src=ec.sources||{};
  return `美國總經數據：${src.fmp?'FMP 財經日曆（含市場預測值）':src.fred?'FRED 聯準會經濟資料庫（提供前值與公布值，不含市場預測值）':ec.status==='fetch_failed'?'資料來源這次抓不到，稍後自動重試':'暫不提供'}${ec.stale&&ec.at?` · 來源這次抓不到，沿用 ${v5E(new Date(ec.at*1e3+8*3600e3).toISOString().slice(5,16).replace('T',' ').replace('-','/'))} 的資料`:''}${Object.entries(ec.stale_sources||{}).map(([k,t])=>` · ${k==='fmp'?'FMP':'FRED'} 本次未取得，沿用 ${v5E(new Date(t*1e3+8*3600e3).toISOString().slice(5,16).replace('T',' ').replace('-','/'))} 的資料`).join('')} · 期權結算依期交所規則推算（遇休市順延） · FOMC 依聯準會公布日程 · 台灣央行依央行新聞稿${c16Exp(x7Today()).some(x=>/密西根/.test(x.n))?' · 密西根大學消費者信心下次公布日期尚未更新':''} · 休市：證交所開休市日期（美股依交易所規則推算） · 除權息、營收：證交所／櫃買中心${src.fred?' · '+_FRED_NOTE:''}`;}
// 這一週超出美國總經資料的時間窗時明講（不是沒有數據公布）
function c16Out(mon,sun){const w=(((_x7.c||{}).ec)||{}).window;if(!w||!w.from||!w.to||(mon>=w.from&&sun<=w.to))return '';return `<b>美國總經數據目前只提供 ${c16Md(w.from)} – ${c16Md(w.to)}，這週${mon>w.to||sun<w.from?'不在':'部分不在'}範圍內。</b> `;}
function c7Set(k,v){_x7[k]=v;c7Draw();}
function c7Cd(){
  const box=document.getElementById('c7-cd');if(!box||!_x7.cdE)return;
  const e=_x7.cdE,tgt=new Date(`${e.date}T${(e.time&&/^\d\d:\d\d/.test(e.time)?e.time.slice(0,5):'00:00')}:00+08:00`).getTime(),ms=Math.max(0,tgt-Date.now());
  const v=[Math.floor(ms/864e5),Math.floor(ms/36e5)%24,Math.floor(ms/6e4)%60,Math.floor(ms/1e3)%60];
  box.innerHTML=[['天',v[0]],['時',v[1]],['分',v[2]],['秒',v[3]]].map(([u,n])=>`<div><b>${String(n).padStart(2,'0')}</b><small>${u}</small></div>`).join('');
}
function c7Draw(){
  const bar=document.getElementById('c7-bar'),ch=document.getElementById('c7-chips'),el=document.getElementById('c7-body');if(!el||!_x7.c)return;
  const all=c7Events(),t=x7Today(),wd=(new Date(t+'T00:00:00Z').getUTCDay()+6)%7;if(_x7.cw==null)_x7.cw=wd>=5?1:0;   /* 週六、週日先看下一週：本週已經過完 */
  const wkL=_x7.cw===0?'本週':_x7.cw===1?'下週':'這週',mon=x7Add(t,-wd+_x7.cw*7),sun=x7Add(mon,6);
  const C=[['all','全部',e=>true],['mine','與我相關',e=>e.mine],['macro','總經數據',e=>e.cat==='macro'],['cb','央行',e=>e.cat==='cb'],['ex','除權息',e=>e.cat==='ex'],['conf','法說會',e=>e.cat==='conf'],['rev','營收',e=>e.cat==='rev'],['fut','期權結算',e=>e.cat==='fut'],['hol','休市',e=>e.cat==='hol']];
  const hm=new Date(Date.now()+8*3600e3).toISOString().slice(11,16),gone=e=>e.date<t||(e.date===t&&!!e.time&&(e.until||e.time)<=hm);   // 央行決議在會後才公布：當天結束前不算已過   // 已過公布／發生時刻
  const f=C.find(c=>c[0]===_x7.cf)[2],inWk=all.filter(e=>e.date>=mon&&e.date<=sun);
  const wkN=c16Wk(mon);
  /* 12/17 站主：初領失業金沒列出，畫面只有頁尾一行小字。來源讀不到時在週曆上方明講，總經篩選數字改「—」 */
  const ec0=(_x7.c||{}).ec,ecBad=!ec0||!!(ec0.status&&ec0.status!=='ok'),exD=(((_x7.c||{}).cal||{}).ex)||{},cal0=(_x7.c||{}).cal,exMiss=exD.unavailable_markets||[],exOld=exD.stale_markets||[];
  const warn=[ecBad?(!ec0?'財經日曆的美國總經數據這次沒有載入，稍後自動重試；初領失業金、CPI、非農等沒有列出，不代表沒有公布。':ec0.status==='fetch_failed'?'美國總經數據來源這次抓不到，稍後自動重試；初領失業金、CPI、非農等沒有列出，不代表沒有公布。':'美國總經數據目前沒有可用的資料來源，初領失業金、CPI、非農等不會列出。'):'',
    exMiss.length?`除權息：${v5E(exMiss.join('、'))}名單這次讀不到，下面只列${exMiss.includes('上市')?'上櫃':'上市'}。`:'',exOld.length?`除權息：${v5E(exOld.join('、'))}的名單（這次抓取失敗）。`:'',cal0&&!cal0.conferences?'法說會：公告存檔這次讀不到，沒有列出不代表沒有舉行。':''].filter(Boolean);
  const c16Warn=warn.length?`<div class="x6-fail c16-warn" role="status"><b>部分資料沒有載入</b><span>${warn.join(' ')}</span></div>`:'';   // ISO 週次（原本從 1/1 起算，12/14 那週會顯示成第 50 週）
  bar.innerHTML=`<div class="c11-hd"><b>${+mon.slice(0,4)} 年 ${+mon.slice(5,7)}${mon.slice(5,7)!==sun.slice(5,7)?"–"+(+sun.slice(5,7)):""} 月</b><span>第 ${wkN} 週 · ${mon.slice(5).replace('-','/')} – ${sun.slice(5).replace('-','/')} · 台北時間${_x7.cw===0?' · 本週':_x7.cw===1?' · 下週':_x7.cw<0?' · '+(-_x7.cw)+' 週前':' · '+_x7.cw+' 週後'}</span></div><span style="flex:1"></span>
    <div class="c7-nav"><button onclick="c7Set('cw',${_x7.cw-1})" aria-label="上一週">‹</button><span>${mon.slice(5).replace('-','/')} – ${sun.slice(5).replace('-','/')}</span><button onclick="c7Set('cw',${_x7.cw+1})" aria-label="下一週">›</button></div>
    <button class="btn" onclick="c7Set('cw',0)">本週</button><div class="o-tabs">${[['week','週'],['list','列表']].map(([k,n])=>`<button class="tab${_x7.cv===k?' on':''}" onclick="c7Set('cv','${k}')">${n}</button>`).join('')}</div>`;
  ch.innerHTML=`<div class="c7-cl">${C.map(c=>`<button class="${c[0]===_x7.cf?'on':''}" onclick="c7Set('cf','${c[0]}')">${c[1]} <b>${c[0]==='macro'&&ecBad&&!inWk.some(c[2])?'—':inWk.filter(c[2]).length}</b></button>`).join('')}</div>`;
  // 2026-10-29 v10：事件卡重做——不用菱形，重要事件標「重要」；數字改上下列排、大數字縮寫、空值不顯示
  const evH=e=>{const um=/^(.*?)（(.+)）$/.exec(e.u||''),ub=um?um[1]:(e.u||''),ut=um?um[2]:'';
    const nums=e.nums&&[e.p,e.f,e.a].some(v=>v!=null)?[['前值',e.p],['預測',e.f],['實際',e.a]].filter((r,i)=>r[1]!=null||i===2):[];
    const dv=e.nums&&e.a!=null&&e.p!=null?e.a-e.p:null,na=gone(e)?'尚未取得':'待公布';   // 2026-12-16：已過公布時刻仍沒有公佈值，不再顯示「待公布」
    const tm=e.tl||e.time||'全日';
    return `<article data-c="${e.cat}" class="c7-ev c10-ev${e.mine?' mine':''}${gone(e)||e.date<t?' past':''}"><div class="c10-et"><span class="c10-tm"><b>${v5E(tm)}</b>${e.et?`<small>${v5E(e.et)}</small>`:''}</span><span class="o-cc">${v5E(e.cc)}</span>${e.imp===3?'<span class="c10-hi">重要</span>':''}</div><div class="c10-tt">${v5E(e.t)}${ut?` <small>${v5E(ut)}</small>`:''}</div>${nums.length?`<div class="c10-nm">${nums.map(([l,v])=>`<div><span>${l}</span><b class="${l==='實際'&&v==null?'c10-na':''}"${l==='實際'&&v==null&&gone(e)?' title="已過公布時刻，FRED 尚未納入本期數據；取得後自動更新"':''}>${v==null?na:c10N(v,ub)}</b>${l==='實際'&&dv!=null?`<i>${dv>0?'▲':dv<0?'▼':''} ${c10N(Math.abs(dv),ub)}</i>`:''}</div>`).join('')}</div>`:''}${e.stale?`<div class="c16-st">部分數值沿用 ${v5E(new Date(e.stale*1e3+8*3600e3).toISOString().slice(5,16).replace('T',' ').replace('-','/'))} 的資料</div>`:''}${(e.cat==='macro'||(e.cat==='cb'&&e.nums))&&c11Why(e.t)?`<div class="c11-why">${v5E(c11Why(e.t))}</div>`:e.note?`<div class="c7-note">${v5E(e.note)}</div>`:''}</article>`;};
  const exH=g=>{const cf=g.items[0].cat==='conf',it=g.items.slice().sort((a,b)=>(b.mine?1:0)-(a.mine?1:0)),N=_x7.cv==='list'?8:4;return `<article data-c="${cf?'conf':'ex'}" class="c7-ev c9-exg${it.some(x=>x.mine)?' mine':''}${g.date<t?' past':''}"><div class="c10-et"><span class="c10-tm">${cf?'當天':'全日'}</span><span class="o-cc">TW</span>${it.some(x=>x.mine)?`<span class="c10-hi">${cf?'含自選股':'持股相關'}</span>`:''}</div><div class="c10-tt">${cf?'法說會':'除權息'} ${it.length} ${cf?'家':'檔'}</div><div class="c9-exl">${it.slice(0,N).map(x=>`<span class="${x.mine?'mn':''}" title="${v5E(x.t)} · ${v5E(x.note||'')}" onclick="event.stopPropagation();goToInstrument('${jsA(x.cc)}')"><b>${v5E(x.cc)}</b><em>${v5E(String(x.t).replace(/ (除權息|除息|除權|法說會)$/,''))}</em><i>${v5E(cf?(x.time||'時間未填'):(x.note||'').replace(/^現金 /,'').replace(/ · 上櫃$/,''))}</i></span>`).join('')}${it.length>N?`<span class="c9-more">另 ${it.length-N} 檔，切到「列表」或「${cf?'法說會':'除權息'}」查看全部</span>`:''}</div></article>`;};
  const c9G=evs=>['ex','conf'].reduce((a,k)=>{const g=a.filter(e=>e.cat===k);return g.length<2||_x7.cf===k&&_x7.cv==='list'?a:[{cat:'exg',date:g[0].date,time:'',items:g},...a.filter(e=>e.cat!==k)];},evs);
  const anyH=e=>e.cat==='exg'?exH(e):evH(e);
  const dayCol=evs=>{const g=c9G(evs),ad=g.filter(e=>!e.time),tm=g.filter(e=>e.time);return {ad,tm};};
  let main;
  if(_x7.cv==='week'){const days=[0,1,2,3,4].map(i=>x7Add(mon,i));
    main=`<section class="c7-week o-card c7-board" aria-label="${wkL}行事曆"><div class="c7-grid">${days.map(d=>{const ev=inWk.filter(e=>e.date===d&&f(e)),{ad,tm}=dayCol(ev);let nowDone=d!==t;const ho=all.some(e=>e.date===d&&e.cat==='hol'&&e.cc==='TW');return `<div class="c7-col${d===t?' today':''}${ho?' hol':''}"><div class="c7-h${d===t?' today':''}"><span>週${x7Wk(d)}${d===t?' · 今天':''}${ho?' · 休市':''}${ev.length?`<em class="c11-n">${ev.length}</em>`:''}</span><b>${+d.slice(8)}</b></div>${ad.map(anyH).join('')}${tm.map(e=>{let pre='';if(!nowDone&&e.time>hm){nowDone=true;pre=`<div class="c7-now"><span>現在 ${hm}</span><i></i></div>`;}return pre+anyH(e);}).join('')}${!nowDone?`<div class="c7-now"><span>現在 ${hm}</span><i></i></div>`:''}${ev.length?'':'<div class="c7-none">無事件</div>'}</div>`;}).join('')}
      <div class="c7-col"><div class="c7-h wk"><span>週末</span><b style="font-size:15px">${+x7Add(mon,5).slice(8)}–${+sun.slice(8)}</b></div>${c9G(inWk.filter(e=>e.date>=x7Add(mon,5)&&f(e))).map(anyH).join('')||'<div class="c7-none">休市</div>'}</div></div><div class="c11-src">${c16Out(mon,sun)}${c11Src()}</div></section>`;}
  else{const ev=inWk.filter(f),ds=[...new Set(ev.map(e=>e.date))];main=`<section class="c7-week">${c16Out(mon,sun)?`<div class="c11-src c16-out">${c16Out(mon,sun)}</div>`:''}<div class="c7-list">${ds.length?ds.map(d=>{const g=c9G(ev.filter(e=>e.date===d));return `<div class="c9-day"><div class="c9-dh${d===t?' today':''}"><b>${+d.slice(5,7)}/${+d.slice(8)}</b><span>週${x7Wk(d)}${d===t?' · 今天':''}</span><em>${ev.filter(e=>e.date===d).length} 項</em></div><div class="c9-de">${g.map(anyH).join('')}</div></div>`;}).join(''):`<div class="o-card"><div class="o-cb">${v5Empty('這週沒有符合條件的事件','')}</div></div>`}</div></section>`;}
  // 本週焦點
  const _mineN=document.documentElement.classList.contains('is-owner')?'持倉／自選':'自選股';
  const nxSet=all.find(e=>e.cat==='fut'&&e.cc==='TX'&&!gone(e)),nxCb=all.find(e=>e.cat==='cb'&&!/紀要/.test(e.t||'')&&!gone(e));
  const fk=(l,v,s2)=>`<div><span class="o-lbl">${l}</span><b>${v}</b><small>${s2||''}</small></div>`;
  const focus=`<section class="o-card c9-focus" aria-label="${wkL}焦點">${fk(wkL+'事件',inWk.length+' 項',`${mon.slice(5).replace('-','/')} – ${sun.slice(5).replace('-','/')}`)}${fk('除權息',inWk.filter(e=>e.cat==='ex').length+' 檔',inWk.some(e=>e.cat==='ex'&&e.mine)?wkL+'含你的'+_mineN:wkL+'沒有你的'+_mineN)}${fk('下次台指期結算',nxSet?`${+nxSet.date.slice(5,7)}/${+nxSet.date.slice(8)}（${x7Wk(nxSet.date)}）`:'—',nxSet?(()=>{const n=Math.round((new Date(nxSet.date+'T00:00:00Z')-new Date(t+'T00:00:00Z'))/864e5);return (n===0?'今天':`${n} 天後`)+' 13:30 收盤';})():'')}${(()=>{const cbOn=nxCb&&nxCb.date===t&&nxCb.time&&nxCb.time<=hm;return fk(cbOn?'央行決議':'下次央行決議',nxCb?`${cbOn?'今天 ':`${+nxCb.date.slice(5,7)}/${+nxCb.date.slice(8)}（${x7Wk(nxCb.date)}）`}${v5E(nxCb.tl||nxCb.time||'')}`:'—',nxCb?v5E(nxCb.t)+(cbOn?' · 已開會，結果以官方新聞稿為準':''):'');})()}</section>`;
  main=c16Warn+focus+main;
  // 側欄
  const nx=all.find(e=>e.imp===3&&e.cat!=='ex'&&e.cat!=='hol'&&(e.date>t||(e.date===t&&(e.until||e.time||'')>hm)));_x7.cdE=nx;
  const cd=`<section class="o-card c10-cd"><div class="o-cb">${nx?`<div class="c10-cdh"><span>下一個重要事件</span><span class="o-cc">${v5E(nx.cc)}</span></div><div class="c10-cdt">${v5E(nx.t)}</div>${c11Why(nx.t)?`<div class="c11-why">${v5E(c11Why(nx.t))}</div>`:''}<div class="c7-cd" id="c7-cd"></div><div class="c10-cdf"><span>${v5E(nx.date.slice(5).replace('-','/'))}（${x7Wk(nx.date)}）${v5E(nx.tl||nx.time||'全日')}</span>${nx.p!=null?`<span>前值 ${c10N(nx.p,(/^(.*?)（/.exec(nx.u||'')||[0,nx.u||''])[1])}</span>`:''}</div>`:`<div class="c10-cdh"><span>下一個重要事件</span></div><div class="c10-cdt">近期沒有重要事件</div>`}</div></section>`;
  const mine=all.filter(e=>e.mine&&e.date>=t).slice(0,5);
  const mC=v5Card('','與我相關',`今天起 · 自選 ${_x7.c.wl.size} 檔${document.documentElement.classList.contains('is-owner')?` · 訊號 ${(((_x7.c.s||{}).active_signals)||[]).length} 檔`:''}`,mine.length?mine.map(e=>`<div class="c7-rel"><span class="c7-db">${+e.date.slice(8)}<small>週${x7Wk(e.date)}</small></span><span style="min-width:0"><span style="display:block;font:500 13px/18px var(--sans)">${v5E(e.t)}</span><span style="display:block;font-size:12px;color:var(--t3)">${v5E(e.note||'')}</span></span><span class="o-tag">${e.cat==='ex'?'除權息':'事件'}</span></div>`).join(''):'<div class="o-lbl" style="padding:8px 0">近期沒有與自選股或訊號相關的事件</div>');
  // ★ 2026-11-11 LIVE12：分子＝已公布本期家數(received_for_period/n_expected)、分母＝全市場總數(universe_total/n_total)。
  // 原本寫成 n_total/n_expected 顛倒，會顯示「1988/1849 已公布」這種 >100% 的錯誤。
  // 2026-12-02：rv 原本未定義（ReferenceError，日曆頁在此中斷、右側欄後面的卡片都不顯示）；資料在 /api/calendar 的 revenue
  const rv=((_x7.c||{}).cal||{}).revenue||{};
  const _rcv=rv.received_for_period!=null?rv.received_for_period:rv.n_expected,_uni=rv.universe_total!=null?rv.universe_total:rv.n_total;
  const pct=_uni?Math.min(100,_rcv/_uni*100):0;
  const rC=v5Card('',`${v5E(fmtMinguoYM(rv.expected_period||rv.have_period))} 營收公布進度`,(()=>{const ep=String(rv.expected_period||''),ym=/^\d{5}$/.test(ep)?[+ep.slice(0,3)+1911,+ep.slice(3,5)]:/^\d{4}-\d{2}/.test(ep)?[+ep.slice(0,4),+ep.slice(5,7)]:null;   /* 期別是民國格式 11511 */if(ym){const nm=new Date(Date.UTC(ym[0],ym[1],1)).toISOString().slice(0,7),dl=all.find(e=>e.cat==='rev'&&e.date.slice(0,7)===nm);if(dl)return `截止 ${c16Md(dl.date)}（${x7Wk(dl.date)}）`;}return rv.deadline?`截止 ${v5E(String(rv.deadline).slice(5,10).replace('-','/'))}`:'每月 10 日前';})(),_uni?`<div style="display:flex;align-items:baseline;gap:8px"><span class="o-big" style="font-size:26px">${v5F(_rcv,0)}</span><span style="font-size:13px;color:var(--t3)">/ ${v5F(_uni,0)} 家已公布</span></div><div class="o-bar" style="height:8px;margin-top:12px;background:var(--s3)"><i style="flex:${pct};background:var(--ink)"></i><i style="flex:${100-pct}"></i></div><div style="font-size:12px;color:var(--t3);margin-top:10px">${rv.in_window?'公布期間內，系統每 10 分鐘補抓一次。':rv.is_latest?'本期已全數到齊。':'下一期將於月初開始公布。'}</div>`:'<div class="o-lbl">營收狀態暫無資料</div>');
  const cfD=(_x7.c.cal||{}).conferences,cfU=((cfD||{}).unparsed||[]).filter(x=>x.announced>=x7Add(t,-30)),cfN=all.filter(e=>e.cat==='conf'&&e.date>=t);
  const cfC=v5Card('','近期法說會',!cfD?'公告存檔暫時讀不到':`今天起已公告 ${cfN.length} 場`,(cfN.sort((a,b)=>(b.mine?1:0)-(a.mine?1:0)||(a.date+a.time<b.date+b.time?-1:1)).slice(0,6).map(e=>`<div class="c7-rel"><span class="c7-db">${+e.date.slice(8)}<small>${+e.date.slice(5,7)} 月</small></span><span style="min-width:0"><button type="button" class="c27-a" onclick="goToInstrument('${jsA(e.cc)}')">${v5E(e.t.replace(/ 法說會$/,''))} <span class="o-mono">${v5E(e.cc)}</span></button><span style="display:block;font-size:12px;color:var(--t3)">${v5E(e.time||'時間未填')} · ${v5E(e.note)}</span></span></div>`).join('')||`<div class="o-lbl" style="padding:8px 0">${cfD?'目前沒有已公告、還沒舉行的法說會。':'請稍後重新整理頁面。'}</div>`)+(cfU.length?`<div class="o-lbl" style="padding-top:8px">另有 ${cfU.length} 則公告的日期寫法無法自動讀取，請看公告內文：${cfU.slice(0,5).map(x=>v5E(x.name||x.code)).join('、')}${cfU.length>5?' 等':''}</div>`:'')+'<div class="o-lbl" style="padding-top:8px">來源：證交所、櫃買中心重大訊息，只含本站收到公告的公司。</div>');
  const w=(_x7.c.cal||{}).watch||{},wn=(w.disposal||[]).length,an=(w.attention||[]).length;
  /* 12/05：處置、注意各自判斷——上市名單讀不到又沒有前次名單時，那一項顯示 —（不顯示成 0）；沿用前次名單要標日期 */
  const wSk=k=>((w.stale||[]).map(String).find(x=>x.startsWith(k+':'))||'').split(':')[1]||'',wEk=k=>!wSk(k)&&(w.errors||[]).some(e=>String(e).startsWith(k+':'));
  const wSt=[...new Set(['disposal','attention'].map(wSk).filter(Boolean))].map(x=>x.slice(5).replace('-','/')).join('、'),wErr=wEk('disposal')&&wEk('attention')&&!wn&&!an;
  const wOtc=(w.errors||[]).some(e=>String(e).startsWith('上櫃'));   /* 上櫃名單讀不到：件數只含上市，要講清楚 */
  const wC=v5Card('','處置與注意股',wErr?'名單暫時讀不到':`處置 ${wEk('disposal')?'—':wn} · 注意 ${wEk('attention')?'—':an}`+(wSt?`（上市沿用 ${v5E(wSt)} 名單）`:'')+(wOtc?'（上櫃暫時讀不到）':''),((w.disposal||[]).slice(0,5).map(x=>`<div class="o-row2" style="align-items:center"><span style="flex:1;font-size:13px">${v5E(x.name)} <span class="o-mono" style="color:var(--t3)">${v5E(x.code)}</span><span style="display:block;font-size:11px;color:var(--t3)">處置 ${c9Per(x.period)}</span></span>${x.mine?'<span class="o-tag warn">持倉</span>':''}</div>`).join('')||(wEk('disposal')?'<div class="o-lbl">處置名單暫時讀不到</div>':'<div class="o-lbl">目前沒有處置股</div>'))+(an?`<div class="o-lbl" style="margin-top:8px">注意股 ${an} 檔：${(w.attention||[]).slice(0,12).map(x=>v5E(x.name||x.code)+' '+v5E(x.code)).join('、')}${an>12?' 等':''}</div>`:''));
  // 本月月曆：有事件的日子以分類色點標示，點日期跳到該週
  const _mref=(t>=mon&&t<=sun)?t:x7Add(mon,3),mf=new Date(Date.UTC(+_mref.slice(0,4),+_mref.slice(5,7)-1,1)),my=mf.getUTCFullYear(),mm=mf.getUTCMonth(),nd=new Date(Date.UTC(my,mm+1,0)).getUTCDate(),lead=(mf.getUTCDay()+6)%7;
  const tMon=x7Add(t,-((new Date(t+'T00:00:00Z').getUTCDay()+6)%7));
  const cells=[];for(let i=0;i<lead;i++)cells.push('<span></span>');
  for(let dd=1;dd<=nd;dd++){const ds=`${my}-${String(mm+1).padStart(2,'0')}-${String(dd).padStart(2,'0')}`,ev=all.filter(e=>e.date===ds),cats=[...new Set(ev.filter(e=>e.cat!=='hol').map(e=>e.cat))].slice(0,3),inW=ds>=mon&&ds<=sun,wk=Math.round((new Date(x7Add(ds,-((new Date(ds+'T00:00:00Z').getUTCDay()+6)%7))+'T00:00:00Z')-new Date(tMon+'T00:00:00Z'))/6048e5);
    const ho=ev.some(e=>e.cat==='hol'&&e.cc==='TW');cells.push(`<button type="button" class="${ds===t?'td ':''}${inW?'wk ':''}${[0,6].includes(new Date(ds+'T00:00:00Z').getUTCDay())||ho?'we ':''}${ho?'ho':''}" onclick="c7Set('cw',${wk})" title="${ev.map(e=>v5E(e.t)).join('、')}" aria-label="${mm+1} 月 ${dd} 日${ho?'，台股休市':''}${ev.length?`，${ev.length} 項事件`:''}">${dd}<i>${cats.map(c=>`<em data-c="${c}"></em>`).join('')}</i></button>`);}
  const moC=v5Card('c9-mo',`${my} 年 ${mm+1} 月`,'點日期跳到該週',`<div class="c9-mg">${['一','二','三','四','五','六','日'].map(w=>`<b>${w}</b>`).join('')}${cells.join('')}</div><div class="c9-lg"><span><em data-c="macro"></em>總經</span><span><em data-c="cb"></em>央行</span><span><em data-c="fut"></em>期權結算</span><span><em data-c="ex"></em>除權息</span><span><em data-c="rev"></em>營收</span><span><s>25</s>台股休市</span></div>`);
  el.innerHTML=main+`<aside class="c7-aside">${cd+moC+mC+cfC+rC+wC}</aside>`;c7Cd();
}

// ===== 2026-10-28 v6：市場總覽／市場環境／排行榜依 Design 定稿（Markets／Market／Rank.dc.html，手機 MMarkets／MMarket／MRank） =====
// 只用既有 API 的真實資料；設計稿中沒有資料來源的欄位（類股指數點數與 5／20 日、台指期價差、權值股貢獻點數、52 週新高新低、量比／週轉率排行等）不放示意數字。
var _x6={c:{},t:{},mk:'TSE',etab:'all',k:'gain',kmk:'ALL',ksec:'',kval:0,kmine:false,kper:1};
async function x6Get(u,ttl=120e3){const n=Date.now();if(_x6.c[u]&&n-_x6.t[u]<ttl)return _x6.c[u];_x6.p=_x6.p||{};if(_x6.p[u])return _x6.p[u];   /* Codex #285 第 3 輪：同鍵請求合併，並行時只送一次 */
  return (_x6.p[u]=_x6GetOnce(u,n).finally(()=>{delete _x6.p[u];}));}
async function _x6GetOnce(u,n){const ac=new AbortController();const tm=setTimeout(()=>ac.abort(),15000);/* 2026-11-28 資安稽核：加逾時，後端慢或無回應時不讓畫面永遠卡在骨架；逾時走既有 catch 回傳快取或 null */try{const r=await fetch(u,{cache:'no-store',signal:ac.signal});if(!r.ok)throw new Error('HTTP '+r.status);/* 2026-12-03 稽核：錯誤回應不寫進快取，改用上一份成功資料 */const j=await r.json();_x6.fl=_x6.fl||{};if(j&&(j.restricted||j.research_only===true)){delete _x6.fl[u];return j;}   /* 12/22 OWNER-1222-MIS-OWNER-ONLY、12/26 OWNER-1226-DATA-SCOPE：僅站主可見不是讀取失敗 */if(j&&(j.load_failed||j.ok===false))_x6.fl[u]={at:Date.now(),cachedAt:null};else delete _x6.fl[u];   /* HTTP 200 但 ok:false（來源沒資料）也標出來 */if(j&&j.ok===false&&!j.load_failed){if(_x6.c[u])_x6.fl[u].cachedAt=_x6.t[u];return _x6.c[u]||j;}   /* 不寫進快取、不蓋掉上一份成功資料 */if(!(j&&(j.load_failed||j.equity_curve_basis==='unavailable'))){_x6.c[u]=j;_x6.t[u]=n;}return j;}   /* 12/09：資金曲線讀不到的績效回應也不快取，下次重抓 */   /* 後端標示讀取失敗（load_failed）的回應也不寫進共用快取，任何頁面下次讀取都重抓 */catch(e){_x6.fl=_x6.fl||{};_x6.fl[u]={at:Date.now(),cachedAt:_x6.c[u]?_x6.t[u]:null};return _x6.c[u]||null;}finally{clearTimeout(tm);}}
/* 12/06 UI-11：讀取失敗不再靜默沿用舊資料——頁面上方列出哪幾項這次讀不到，沿用的標出「幾點載入的資料」，沒有可沿用的標「讀取失敗」 */
function x6FailNote(list){const F=_x6.fl||{},a=(list||[]).filter(x=>x&&F[x[1]]);if(!a.length)return '';
  const hm=t=>new Date(t+8*3600e3).toISOString().slice(11,16);
  return `<div class="o-c12 x6-fail" role="status"><b>部分資料這次讀取失敗</b><span>${(()=>{const old=a.filter(x=>F[x[1]].cachedAt),no=a.filter(x=>!F[x[1]].cachedAt);return [no.length?no.map(x=>v5E(x[0])).join('、')+'：讀取失敗，以「—」表示':'',...old.map(([l,u])=>`${v5E(l)}：沿用 ${hm(F[u].cachedAt)} 載入的資料`)].filter(Boolean).join('；');})()}。</span><button type="button" class="btn sm" onclick="go(window._curPage)">重新讀取</button></div>`;}
const x6Failed=u=>!!((_x6.fl||{})[u]);
const x6Sp=(vals,W=120,H=30,pad=2)=>{const a=(vals||[]).map(Number).filter(isFinite);if(a.length<2)return '';const mn=Math.min(...a),mx=Math.max(...a),rg=(mx-mn)||1;return a.map((v,i)=>(i?'L':'M')+(i*W/(a.length-1)).toFixed(1)+','+(pad+(H-2*pad)*(1-(v-mn)/rg)).toFixed(1)).join(' ');};
const x6Pct=v=>v==null||!isFinite(v)?'—':(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(2)+'%';
const x6Md=d=>d?String(d).replace(/^(\d{4})(\d\d)(\d\d)$/,'$1-$2-$3').slice(5).replace('-','/'):'';
/* 排行榜資料的日期＋行情階段（盤中快照與收盤行情分開標示；Codex #285 第 3 輪） */
/* 因日期或行情階段不同、未列入排行的檔數 */
const x6RkEx=(rk,m)=>{const M=(rk&&rk.markets)||{},n=(m==='ALL'||!m?['TSE','OTC']:[m]).reduce((a,x)=>a+((M[x]||{}).excluded||0),0);return n?` · 另 ${n} 檔行情時間不同未列入`:'';};
function x6RkLbl(rk,m){const M=(rk&&rk.markets)||{},one=x=>{const o=M[x]||{};return o.date?x6Md(o.date)+(o.phase==='intraday'?' 盤中'+(o.live_time?' '+String(o.live_time).slice(0,5):''):''):'';};
  if(m&&m!=='ALL')return one(m);
  if(rk&&!rk.dates_mismatch&&rk.date){const a=(M.TSE||{}).live_time,b=(M.OTC||{}).live_time;   /* 兩市場都盤中且時間不同：各列時間 */
    return rk.phase==='intraday'&&a&&b&&String(a).slice(0,5)!==String(b).slice(0,5)?`${x6Md(rk.date)} 盤中（上市 ${String(a).slice(0,5)}・上櫃 ${String(b).slice(0,5)}）`:one('TSE');}const two=x=>{const o=M[x]||{};return o.date?one(x)+(o.phase==='close'?' 收盤':''):'—';};return rk?`上市 ${two('TSE')}・上櫃 ${two('OTC')}`:'';}
/* 排行表價格欄名：依實際行情階段（單一市場讀該市場；全市場兩邊階段不同時用中性的「價格」；Codex 第 10 輪） */
function x6PxHd(rk,mk){const M=(rk&&rk.markets)||{},lb=p=>p==='intraday'?'現價':p==='close'?'收盤':'價格';
  if(mk&&mk!=='ALL')return lb((M[mk]||{}).phase);const a=(M.TSE||{}).phase,b=(M.OTC||{}).phase;
  return lb(rk&&!rk.dates_mismatch&&rk.phase?rk.phase:(a&&a===b?a:null));}
const x6Asc=a=>(a||[]).slice().sort((x,y)=>x.date<y.date?-1:x.date>y.date?1:0);
/* 2026-12-04 財經觀察員 A5：同一張卡各區塊資料日不同時，在該數字旁註明日期（不掛在別人的日期底下） */
const x6OtherDay=(d,ref)=>d&&ref&&d!==ref?`<small style="font-size:11px;color:var(--t3);margin-left:4px">${v5E(x6Md(d))}</small>`:'';
const x6BrLbl=o=>o?x6Md(o.quote_date)+(o.phase==='intraday'?' 盤中':''):'';   /* 漲跌家數的日期＋行情階段 */
function x6Breadth(b,mk){if(!b)return null;if(mk==='TSE')return b.tse?{...b.tse,date:b.tse.quote_date}:null;if(mk==='OTC')return b.otc?{...b.otc,date:b.otc.quote_date}:null;return {advancers:b.advancers,decliners:b.decliners,unchanged:b.unchanged,limit_up:b.limit_up,limit_down:b.limit_down,total:b.total,date:b.dates_mismatch?'上市 '+x6BrLbl(b.tse)+'／上櫃 '+x6BrLbl(b.otc):''};}
function x6BarHtml(br){if(br&&br.advancers==null&&br.dates_mismatch&&!br.date)br={...br,date:'上市 '+x6BrLbl(br.tse)+'／上櫃 '+x6BrLbl(br.otc)};   /* 12/17：市場環境卡直接傳 API 原始物件（沒有 date），原本落到「暫無資料」 */if(br&&br.advancers==null&&/上市.*上櫃/.test(String(br.date||'')))return `<div class="o-lbl">上市、上櫃的最新資料不是同一個交易日或行情階段（${v5E(br.date)}），不合計；請切換「上市」或「上櫃」查看。</div>`;if(!br||br.advancers==null)return '<div class="o-lbl">漲跌家數暫無資料</div>';return `<div><div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:6px"><span class="up">▲ ${br.advancers}</span><span style="color:var(--t3)">平 ${br.unchanged??'—'}</span><span class="down">▼ ${br.decliners}</span></div><div class="o-bar" style="height:10px"><i style="flex:${br.advancers};background:var(--o-cu)"></i><i style="flex:${br.unchanged||0};background:var(--s3)"></i><i style="flex:${br.decliners};background:var(--o-cd)"></i></div></div>`;}
/* ★ 2026-11-11 LIVE08：tile 可帶各自 as_of（第 7 參數），即時報價與日線收盤分開標示，
   不以全頁更新時間代替各欄位實際時間。 */
function x6Mini(n,tag,v,ch,sp,dg=2,asof){const c=v5C(ch);return `<div><span class="o-lbl">${n}${tag?` <span class="o-cc" style="background:var(--s2);color:var(--t3)">${tag}</span>`:''}</span><span class="x6-v">${v==null?'—':v5F(v,dg)}</span><span class="${c}" style="font:500 12px/16px var(--mono)">${ch==null?'—':(ch>0?'▲ ':ch<0?'▼ ':'')+Math.abs(ch).toFixed(2)+'%'}</span>${sp?`<svg viewBox="0 0 120 30" preserveAspectRatio="none" style="width:100%;height:30px" aria-hidden="true"><path d="${sp}" fill="none" stroke="var(--o-${ch>=0?'cu':'cd'})" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`:'<div style="height:30px"></div>'}${asof?`<span style="display:block;font:400 11px/14px var(--mono);color:var(--t3)">${asof}</span>`:''}</div>`;}

// ---------- 市場總覽 ----------
function m6Mk(m){_x6.mk=m;document.querySelectorAll('#m6-mk .tab').forEach(b=>b.classList.toggle('on',b.dataset.m===m));m6Draw();}
async function m6Load(){
  const [st,hist,brd,rk,sec,inf,tx,w,to,ser]=await Promise.all([x6Get('/api/state',30e3),x6Get('/api/index/history?months=14',600e3),x6Get('/api/market/breadth'),x6Get('/api/market/rankings'),x6Get('/api/market/sectors'),x6Get('/api/market/inst-flow'),x6Get('/api/taifex'),x6Get('/api/world',300e3),x6Get('/api/market/turnover',600e3),x6Get('/api/intraday/series?symbol=TAIEX',60e3)]);
  _x6.m={st,hist,brd,rk,sec,inf,tx,w,to,ser};m6Draw();m6IntraTick();
}
const M6_SRC=[['市場資料','/api/state'],['加權指數日線','/api/index/history?months=14'],['漲跌家數','/api/market/breadth'],['成交值與類股','/api/market/rankings'],['三大法人','/api/market/inst-flow'],['期貨籌碼','/api/taifex'],['國際行情','/api/world'],['成交統計','/api/market/turnover'],['今日分時','/api/intraday/series?symbol=TAIEX']];
/* 12/06 UI5：加權指數近 52 週最高／最低（證交所官方日線的盤中高低點）；歷史不滿 52 週或區間內有官方查不到的月份 →「—」 */
function m6Wk52(hist,last){const H=((hist||{}).series||[]).slice().sort((a,b)=>a.d<b.d?-1:1);if(!H.length||!last||!last.d)return '';
  const cut=x7Add(String(last.d).slice(0,10),-364),W=H.filter(p=>p.d>=cut&&p.d<=last.d),mm=((hist||{}).missing_months||[]).filter(m=>m>=cut.slice(0,7)&&m<=String(last.d).slice(0,7));
  const ok=W.length&&H[0].d<=x7Add(cut,7)&&!mm.length,hiP=ok?W.reduce((a,p)=>(p.h??p.c)>(a.h??a.c)?p:a):null,loP=ok?W.reduce((a,p)=>(p.l??p.c)<(a.l??a.c)?p:a):null;
  /* UI5 審查 12/06：高低點不在最新資料那一年時，日期帶年份（避免 12/16 看起來像未來的日子） */
  const yd=d=>String(d).slice(0,4)===String(last.d).slice(0,4)?x6Md(d):String(d).slice(0,10).replace(/-/g,'/');
  const hi=hiP?(hiP.h??hiP.c):null,lo=loP?(loP.l??loP.c):null,dh=hi&&last.c?(last.c/hi-1)*100:null,dl=lo&&last.c?(last.c/lo-1)*100:null;
  return `<div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:10px"><div class="o-stat">52 週最高${hiP?`<small style="font-size:11px;color:var(--t3);margin-left:4px">${v5E(yd(hiP.d))}</small>`:''}<b class="up">${v5F(hi)}</b></div><div class="o-stat">52 週最低${loP?`<small style="font-size:11px;color:var(--t3);margin-left:4px">${v5E(yd(loP.d))}</small>`:''}<b class="down">${v5F(lo)}</b></div><div class="o-stat">距 52 週高<b class="${v5C(dh)}">${dh==null?'—':v5SP(dh,2)}</b></div><div class="o-stat">距 52 週低<b class="${v5C(dl)}">${dl==null?'—':v5SP(dl,2)}</b></div></div>${ok?'':`<div class="o-lbl" style="margin-top:6px">${mm.length?'近 52 週內 '+v5E(mm.join('、'))+' 官方資料暫缺，52 週高低不計算':'日線歷史不滿 52 週，52 週高低不計算'}</div>`}`;}
/* 上市融資餘額與日增減（證交所 MI_MARGN；FinMind 備援時註明） */
function m6Margin(m){m=m||{};const b=Number(m.balance),ok=m.balance!=null&&isFinite(b)&&b>0;
  return `<div class="o-stat">上市融資餘額${m.date?`<small style="font-size:11px;color:var(--t3);margin-left:4px">${v5E(x6Md(m.date))}</small>`:''}<b>${ok?v5F(b/1e5,1)+' 億':'—'}</b></div><div class="o-stat">融資日增減${m.source==='finmind'?'<small style="font-size:11px;color:var(--t3);margin-left:4px">FinMind 轉載</small>':''}<b class="${v5C(m.chg_pct)}">${m.chg_pct==null?'—':v5SP(m.chg_pct,2)}</b></div>`;}
/* 2026-12-08 站主「今日分時要即時修正」：
   - 開高低收：今天的官方日線還沒出來前，改用今日證交所 MIS 即時值（/api/intraday/series 的 last，盤中每分鐘取點），
     標出取點時間；官方日線有今天那根後改用日線；兩者都沒有今天的，才顯示最近一根日線並標日期（非今日）。
   - 走勢圖橫軸依時間（09:00–13:30），不再把點數平均拉滿整張圖。
   - 停在總覽頁、盤中、頁面可見時，每 20 秒只重新讀分時並重畫這一塊。 */
function m6IntraBody(){
  const {hist,ser}=_x6.m||{},H=(hist&&hist.series)||[],last=H[H.length-1]||{},prev=H[H.length-2]||{},td=x7Today(),sk2='TAIEX';
  const serOld=!!(ser&&ser.date&&ser.date!==td),S=(ser&&!serOld&&ser.series)||{};   /* 12/06 UI5：沿用的舊分時（日期不是今天）不畫成今日分時；★ 12/03 只用加權指數 */
  const dToday=String(last.d||'').slice(0,10)===td;
  const pts=(S[sk2]||[]).map(p=>Array.isArray(p)?{t:p[0],v:p[1],ft:p[2]}:p).filter(p=>p&&p.v!=null);
  /* 昨收：先用 MIS 當日昨收；沒有（或與現價差 >11% 視為錯置，#18）才用官方日線，且那根日線必須是「前一個平日或更晚」，
     查不到前一交易日就顯示「—」，不拿更早的收盤算漲跌（2026-12-08 Codex） */
  /* 前一交易日：後端依官方休市表算（prev_td，連假後也對）；讀不到才退回「前一個平日」 */
  const _pwd=(ser&&!serOld&&/^\d{4}-\d{2}-\d{2}$/.test(ser.prev_td||''))?ser.prev_td:(()=>{const d=new Date(td+'T00:00:00Z');do{d.setUTCDate(d.getUTCDate()-1);}while([0,6].includes(d.getUTCDay()));return d.toISOString().slice(0,10);})();
  const _dPrev=dToday?prev:last,_dPrevOk=_dPrev&&_dPrev.c!=null&&String(_dPrev.d||'').slice(0,10)>=_pwd&&String(_dPrev.d||'').slice(0,10)<td;
  /* 真實呈現（站主 12/08「線圖要按照真實情況呈現」）：只畫證交所 MIS 實際取到的點，依取點時間放在 09:00–13:30 的位置；
     時間格式不對或在盤外的點不畫（不壓到兩端；13:30 之後帶秒數的成交也算盤外）；相鄰兩點相隔超過 2 分鐘（每分鐘取點，連缺 2 分鐘以上）代表中間沒取到資料，線斷開、不畫假的連線。 */
  const tm=(t,ft)=>{const m=/^(\d{2}):(\d{2})$/.exec(String(t||'')),f=/^(\d{2}):(\d{2}):(\d{2})$/.exec(String(ft||''));if(!m||+m[1]>23||+m[2]>59)return null;
    const v=(+m[1])*60+(+m[2])-540;if(v<0||v>270)return null;if(v===270&&f&&+f[3]>0)return null;return v;};
  const P=pts.map(p=>({m:tm(p.t,p.ft),v:+p.v})).filter(p=>p.m!=null&&isFinite(p.v)&&p.v>0);
  /* 今日 MIS 最新一筆：成交時間要在 09:00:00–13:30:00 之間才用（盤外的不當今日收盤；2026-12-08 Codex 第 3 輪） */
  const L0=((ser&&!serOld&&ser.last)||{})[sk2],_lt=String((L0||{}).time||''),L=(!dToday&&L0&&L0.date===td&&L0.price!=null&&/^\d{2}:\d{2}:\d{2}$/.test(_lt)&&_lt>='09:00:00'&&_lt<='13:30:00')?L0:null;
  /* 昨收的合理性檢查：用今天任何一個真實價格（分時最後一點、MIS 現價、今日官方收盤）比對，差超過 11% 視為錯置 */
  const pv0=((ser&&!serOld&&ser.prev)||{})[sk2],pv1=(pv0&&typeof pv0==='object'?(pv0.c??pv0.price):pv0),_pl=P.length?P[P.length-1].v:(L?+L.price:(dToday&&last.c!=null?+last.c:null)),pv=(pv1!=null&&+pv1>0&&(_pl==null||Math.abs(_pl/pv1-1)<=0.11))?pv1:(_dPrevOk?_dPrev.c:null);
  let intra,gaps=0;
  if(P.length>=1){const vs=P.map(p=>p.v),pmx=Math.max(...vs),pmn=Math.min(...vs),lo=Math.min(pmn,+pv||Infinity),hi=Math.max(pmx,+pv||-Infinity),rg=(hi-lo)||1,Wd=760,y=v=>(10+(1-(v-lo)/rg)*210).toFixed(1),x=m=>(m*Wd/270).toFixed(1);
    const segs=[];P.forEach((p,i)=>{if(!i||p.m-P[i-1].m>2){segs.push([p]);if(i)gaps++;}else segs[segs.length-1].push(p);});
    const sl=g=>g.map((p,i)=>(i?'L':'M')+x(p.m)+','+y(p.v)).join(' ');
    const ln=segs.map(sl).join(' '),py=pv?y(+pv):null,up=vs[vs.length-1]>=(+pv||vs[0]);
    const area=py?segs.filter(g=>g.length>1).map(g=>`${sl(g)} L${x(g[g.length-1].m)},${py} L${x(g[0].m)},${py} Z`).join(' '):'';
    const dots=segs.filter(g=>g.length===1).map(g=>`M${x(g[0].m)},${y(g[0].v)} h0.01`).join(' ');   /* 前後都沒資料的單獨一點：畫成小點，不連線 */
    const tk=[[0,'09:00'],[60,'10:00'],[120,'11:00'],[180,'12:00'],[270,'13:30']];
    /* 最高／最低標實際取點的最高最低（不是含昨收的繪圖範圍）；只有一點時只標一次；昨收和其他標籤太近時改放左邊，不互相蓋住（2026-12-08 Codex） */
    const _lb=(pmx===pmn?[[pmx,'取點']]:Math.abs(+y(pmx)-(+y(pmn)))<16?[[pmx,'取樣高 '+v5F(pmx)+'／取樣低',pmn]]:[[pmx,'取樣高'],[pmn,'取樣低']]),_pvL=pv&&_lb.some(([v])=>Math.abs(+y(v)-(+y(+pv)))<16);
    const yl=_lb.map(a=>[a[0],a[1],'right',a[2]]).concat(pv?[[+pv,'昨收',_pvL?'left':'right']]:[]).map(([v,n,sd,v2])=>`<span style="position:absolute;${sd}:4px;top:${((+y(v))*260/240).toFixed(0)}px;transform:translateY(-50%);font:400 11px/14px var(--mono);color:var(--t3);background:var(--s1,var(--bg));padding:0 3px;border-radius:3px">${n} ${v5F(v2??v)}</span>`);
    intra=`<div style="position:relative"><svg viewBox="0 0 ${Wd} 240" preserveAspectRatio="none" style="display:block;width:100%;height:260px" role="img" aria-label="加權指數今日分時走勢（${((ser&&!serOld&&ser.official)||{})[sk2]?'證交所官方每 5 秒指數統計，每分鐘一點':'證交所盤中快照實際取點'}）"><path d="M0 10H${Wd} M0 80H${Wd} M0 150H${Wd} M0 220H${Wd} ${[60,120,180,240].map(m=>'M'+x(m)+' 10V220').join(' ')}" stroke="var(--line)" vector-effect="non-scaling-stroke"/>${py?`<path d="M0 ${py}H${Wd}" stroke="var(--t3)" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>${area?`<path d="${area}" fill="${up?'rgba(229,72,77,.08)':'rgba(24,169,87,.08)'}"/>`:''}`:''}<path d="${ln}" fill="none" stroke="var(--o-${up?'cu':'cd'})" stroke-width="1.8" vector-effect="non-scaling-stroke"/>${dots?`<path d="${dots}" stroke="var(--o-${up?'cu':'cd'})" stroke-width="4" stroke-linecap="round" vector-effect="non-scaling-stroke"/>`:''}</svg>${yl.join('')}</div>`
      +`<div style="position:relative;height:16px;font:400 11px/16px var(--mono);color:var(--t3)" aria-hidden="true">${tk.map(([m,t])=>`<span style="position:absolute;left:${(m/270*100).toFixed(2)}%;transform:translateX(${m===0?'0':m===270?'-100%':'-50%'})">${t}</span>`).join('')}</div>`;}
  else if(!ser||serOld)intra=`<div class="o-empty" style="min-height:240px"><b>今日分時暫時讀不到</b><p>分時資料讀取失敗（不是沒有成交），稍後重新整理會再試一次。</p></div>`;   /* 12/06：讀取失敗不說成「尚未累積」 */
  else if(ser.date===x7Today()&&ser.trading_day===false)intra=`<div class="o-empty" style="min-height:240px"><b>今日休市</b><p>今天不是交易日，沒有盤中分時；開盤日會畫出當日走勢。</p></div>`;   /* 合併審查 12/08：休市日不說「尚未累積」 */
  else intra=`<div class="o-empty" style="min-height:240px"><b>今日分時尚未累積</b><p>盤中每分鐘取一次加權指數，開盤後這裡會畫出當日走勢；收盤後保留當日資料。</p></div>`;
  let o,h,l,c,pc,cl='收盤',lbl;
  if(L){const hm=String(L.time||'').slice(0,5),done=hm>='13:30';o=L.open;h=L.high;l=L.low;c=L.price;pc=pv!=null&&+pv>0?+pv:null;cl=done?'收盤':'現價';
    lbl=`開高低${done?'收':'與現價'}為今日證交所盤中快照${hm?'（'+v5E(hm)+' 取點'+(!done&&_mktOpenNow()?'，盤中約每分鐘更新':'')+'）':''}${done?'；官方日線公布後改以日線為準':''}`;}
  else{o=last.o;h=last.h;l=last.l;c=last.c;
    const _mmS=(hist&&hist.missing_months)||[],_pd=String(prev.d||'').slice(0,7),_ld=String(last.d||'').slice(0,7);
    pc=dToday?(pv!=null&&+pv>0?+pv:null):(prev.c!=null&&!_mmS.some(m=>m>_pd&&m<=_ld)?prev.c:null);   /* 2026-12-08 Codex：昨收要是前一交易日，查不到就「—」 */lbl=last.d?`開高低收為 ${v5E(x6Md(last.d))} 證交所日線${dToday?'':'（非今日）'}`:'開高低收暫無資料';}
  const chg=c!=null&&pc?c-pc:null,amp=pc&&h!=null&&l!=null?((h-l)/pc*100):null;
  /* 2026-12-08 當日 K 線（44-intraday-kline.js）：K 線有資料時這條走勢線藏起來（.k8-on），K 線來源都讀不到時才顯示它當備援；
     昨收交給 K 線畫昨收線 */
  if(typeof _k8!=='undefined'){_k8.pv=pv;_k8.pvD=td;}
  intra=`<div class="m6-line">${intra}</div>`;
  return `${!!(ser&&ser.restricted)?v4Candles(((_x6.m.hist||{}).series||[]).slice().sort((a,b)=>a.d<b.d?-1:1)):intra}<div class="o-inset x6-6" style="display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin-top:12px"><div class="o-stat">開盤<b>${v5F(o)}</b></div><div class="o-stat">最高<b class="up">${v5F(h)}</b></div><div class="o-stat">最低<b class="down">${v5F(l)}</b></div><div class="o-stat">${cl}<b class="${v5C(chg)}">${v5F(c)}</b></div><div class="o-stat">振幅<b>${amp!=null?v5FP(amp,2):'—'}</b></div><div class="o-stat">漲跌點<b class="${v5C(chg)}">${chg!=null?v5S(chg,2):'—'}</b></div></div><div class="o-lbl" style="margin-top:8px">${lbl}${P.length?(((ser&&!serOld&&ser.official)||{})[sk2]?' · 線圖已換成證交所官方每 5 秒指數統計（收盤後公布，每分鐘取整分那一筆）；線上的高低是取樣值，全天正式高低以上方官方日線為準':' · 線圖為證交所盤中快照實際取點（每分鐘一點）；沒取到的時段收盤後會用證交所官方每 5 秒指數補齊'):''}${gaps?'；線條斷開處是該時段沒有取得資料':''}</div>`;
}
/* 停在總覽頁、頁面可見時：盤中每 20 秒重讀分時、只重畫這一塊；收盤後到 16:00 每 5 分鐘查一次官方日線，
   今天那根出來就整頁改用日線（2026-12-08 Codex：不能一直停在即時值）。 */
function m6TpeMin(){try{const p=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Taipei',weekday:'short',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date());
  const g=t=>p.find(x=>x.type===t).value;return ['Sat','Sun'].includes(g('weekday'))?null:(+g('hour'))*60+(+g('minute'));}catch(e){return null;}}
function m6IntraTick(){if(_x6.itT)return;let k=0;
  /* 2026-12-08：後端每分鐘取點（MIS 限流後由每 20 秒改回）；2026-12-16 站主核准後端改每 30 秒取點、頁面改每 15 秒重讀一次（伺服器端共用快取，不打 MIS）。
     盤中（含 13:35 前的收盤時段，_mktOpenNow）每 15 秒；之後與休市的讀取間隔維持原本的 1 分鐘／5 分鐘（每 4 次／20 次計時） */
  _x6.itT=setInterval(async()=>{if(window._curPage!=='marketoverview'||document.hidden||!_x6.m)return;k++;
    /* 休市日（後端回今天 trading_day=false）不讀；只認「今天」的休市狀態，前一天留下的不算（2026-12-08 Codex 第 4 輪）。
       休市時盤中時段每 20 次計時（5 分鐘）仍讀一次，讓日期換過、狀態更新後能恢復 */
    {const s0=_x6.m.ser||{};if(!!(s0&&s0.restricted))return;   /* 12/22 OWNER-1222-MIS-OWNER-ONLY：會員不輪詢盤中分時 */
     if(s0.date===x7Today()&&s0.trading_day===false&&k%20)return;}
    if(_mktOpenNow()){const s=await x6Get('/api/intraday/series?symbol=TAIEX',15e3);if(!s||!_x6.m)return;_x6.m.ser=s;const b=document.getElementById('m6-intra');if(b)b.innerHTML=m6IntraBody();return;}
    /* 收盤後：直到線圖換成證交所官方每 5 秒資料、日線出現今天那根（2026-12-08 Codex：不能停在收盤前讀到的舊分時）。
       _mktOpenNow 結束（13:35 後）到 13:45 每分鐘讀分時、之後每 5 分鐘；日線一律每 5 分鐘（每次計時 15 秒）；到 16:00 為止（後端官方回補最晚 15:50）；
       休市日（後端回 trading_day=false）不讀（2026-12-08 Codex 第 3 輪） */
    const m=m6TpeMin(),td=x7Today(),H=((_x6.m.hist||{}).series)||[],ld=String((H[H.length-1]||{}).d||'').slice(0,10),sr=_x6.m.ser||{};
    if(m==null||m<810||m>960)return;
    if(sr.date===td&&sr.trading_day===false)return;   /* 已知今天休市：盤後不補讀（Codex 第 5 輪） */
    const needSer=!(sr.date===td&&(sr.official||{}).TAIEX)&&!(m<=825?k%4:k%20),needHist=ld!==td&&m>=815&&!(k%20);if(!needSer&&!needHist)return;
    let redraw=false;
    if(needSer){const s=await x6Get('/api/intraday/series?symbol=TAIEX',15e3);if(s&&_x6.m){_x6.m.ser=s;redraw=true;}}
    if(needHist){const h=await x6Get('/api/index/history?months=14',240e3),H2=((h||{}).series)||[];
      if(String((H2[H2.length-1]||{}).d||'').slice(0,10)===td&&_x6.m){_x6.m.hist=h;m6Draw();return;}}
    if(redraw){const b=document.getElementById('m6-intra');if(b)b.innerHTML=m6IntraBody();}},15e3);}
function m6Draw(){
  const el=document.getElementById('m6-body');if(!el||!_x6.m)return;
  const {st,hist,brd,rk,sec,inf,tx,w,to,ser}=_x6.m,mk=_x6.mk,mo=(st&&st.market_overview)||{},I=mo.index||{},H=(hist&&hist.series)||[],W=w||{};
  const wf=(g,k)=>((W[g]||[]).find(x=>x.key===k))||{};
  const last=H[H.length-1]||{},prev=H[H.length-2]||{};
  // 主要指數列
  // ★ 2026-11-11 LIVE08：加權主數值可能是即時報價、也可能 fallback 到日線收盤——兩者 session 不同，
  // 不得混標。各 tile 標各自 as_of：即時→「報價 HH:MM」；fallback→「{日期} 收盤」。走勢小圖為近 24 個
  // 日線收盤（非分時）。分時卡的開高低收已另標「{日期} 證交所日線」，不得與即時主數值互相驗證價位關係。
  /* 2026-12-04：與總覽頁同規則——收盤後／盤前標「{資料日} 收盤」，盤中才標報價時間；
     即時報價的日期若比官方日線舊（例如快取還停在前一交易日），改用較新的官方日線收盤與漲跌。 */
  const _ixD=x=>x&&x.date?String(x.date).slice(0,10):null,_twD=_ixD(I.twii),_open=!!((st&&st.market_session)||{}).is_open;
  const twiiLive=(I.twii||{}).price!=null&&!(last.d&&_twD&&_twD<last.d);
  const twiiV=twiiLive?I.twii.price:last.c,twiiChg=twiiLive?(I.twii||{}).chg:(last.c!=null&&prev.c?(last.c/prev.c-1)*100:null);
  const _moHM=mo.fetched_at?toTaipeiHM(mo.fetched_at):null;
  const twiiAsof=twiiLive?(_open?('報價 '+(_moHM||'最新')):(_twD?x6Md(_twD)+' 收盤':'收盤')):(last.d?x6Md(last.d)+' 收盤':null);
  const tpexAsof=((I.tpex||{}).price!=null)?(_open?('報價 '+(_moHM||'最新')):(_ixD(I.tpex)?x6Md(_ixD(I.tpex))+' 收盤':'收盤')):null;
  const strip=[['加權指數','TW',twiiV,twiiChg,x6Sp(H.slice(-24).map(p=>p.c)),2,twiiAsof],['櫃買指數','TW',(I.tpex||{}).price,(I.tpex||{}).chg,'',2,tpexAsof],
    /* 2026-12-04 財經觀察員 #8：國際行情每格標資料日期（Yahoo 延遲報價，美股盤中時為當日盤中值） */
    /* 12/26 OWNER-1226-DATA-SCOPE：國際行情只供站主研究；會員與訪客這一列只有官方的加權、櫃買 */
    ...(roOnly(W)?[]:[['費城半導體','US','indices','sox'],['S&P 500','US','indices','sp500'],['日經 225','JP','indices','n225'],['美元／台幣','FX','fx','usdtwd',3],['美國 VIX','US','futures','vix']])
      .map(([n,t,g,k,dg])=>{const x=wf(g,k);return [n,t,x.price,x.chg,x6Sp(x.spark),dg||2,x.asof?x6Md(x.asof)+' · 延遲':null];})];
  const stripC=`<section class="o-card o-c12 x6-ix" aria-label="主要指數">${strip.map(x=>x6Mini(...x)).join('')}</section>`;
  // 今日分時（2026-12-08 即時化：內容由 m6IntraBody 產生，盤中每 20 秒只重畫這一塊）
  /* 2026-12-08 站主：今日分時改成完整看盤的當日 K 線（官方＋備援可切換、指標、量能、委買委賣、資訊欄；44-intraday-kline.js） */
  const _m6ib=m6IntraBody(),_rs=!!(_x6.m.ser&&_x6.m.ser.restricted);   /* 會員：日 K 放前面，盤中說明與公告放後面 */
  const intraC=v5Card('o-c8',_rs?'加權指數 · 日 K 線':'加權指數 · 當日 K 線',`${mk==='OTC'?'上市大盤（不隨上方市場切換） · ':''}${_rs?'官方盤後資料':'09:00 – 13:30'}`,`${_rs?'':k8Mount()}<div id="m6-intra">${_m6ib}</div>${m6Wk52(hist,last)}${_rs?k8Mount():''}`,'',' id="m6-kcard"');
  // 成交統計
  const tdays=(to&&to.days)||[],tl=tdays[tdays.length-1]||{},t5=tdays.slice(-6,-1),avg5=t5.length?t5.reduce((a,x)=>a+x.value,0)/t5.length:null;
  const br=x6Breadth(brd,mk);
  const M=(rk&&rk.markets)||{},tseVal=((M.TSE||{}).value||[]).slice(0,10).reduce((a,r)=>a+(r.value_yi||0),0),_tseSame=!!(tl.d&&(M.TSE||{}).date===tl.d&&(M.TSE||{}).phase==='close'),top10=tl.value&&_tseSame&&tseVal>0?tseVal*1e8/tl.value*100:null;   /* 只有確認為收盤階段才和官方成交額比；空榜留空 */
  const volC=v5Card('o-c4','成交統計',`成交金額為上市 · ${v5E(x6Md(tl.d))}`,`<div style="display:flex;flex-direction:column;gap:14px"><div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap"><span class="o-big">${tl.value?v5F(tl.value/1e8,0)+' 億':'—'}</span>${avg5?`<span class="o-tag ${v5C(tl.value-avg5)}">${tl.value>=avg5?'▲':'▼'} ${Math.abs((tl.value/avg5-1)*100).toFixed(1)}% vs 5 日均</span>`:''}</div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px"><div class="o-stat">成交量（上市，含 ETF、權證）<b>${tl.shares?v5F(tl.shares/1e8,1)+' 億股':'—'}</b></div><div class="o-stat">成交筆數（上市）<b>${tl.trades?v5F(tl.trades/1e4,1)+' 萬':'—'}</b></div><div class="o-stat">漲停／跌停（${mk==='TSE'?'上市':mk==='OTC'?'上櫃':'上市＋上櫃'}）<b><span class="up">${br?br.limit_up??'—':'—'}</span> / <span class="down">${br?br.limit_down??'—':'—'}</span></b></div><div class="o-stat">家數（${mk==='TSE'?'上市':mk==='OTC'?'上櫃':'上市＋上櫃'}）<b>${br?br.total??'—':'—'}</b></div>${m6Margin(mo.margin)}</div>
    ${x6BarHtml(br)}${br&&br.date?`<div class="o-lbl">漲跌家數：${v5E(mk==='ALL'?br.date:x6Md(br.date))}（${mk==='TSE'?'上市':mk==='OTC'?'上櫃':'上市＋上櫃'}，不含 ETF、注意股與處置股；與證交所／櫃買公布的家數會有差距）</div>`:''}
    ${top10!=null&&top10<=100?`<div><div style="display:flex;justify-content:space-between;font-size:12px;color:var(--t3);margin-bottom:6px"><span>前 10 大成交占比（上市）</span><b style="color:var(--ink);font-weight:500">${top10.toFixed(1)}%</b></div><div class="o-bar" style="height:10px"><i style="flex:${top10};background:var(--ink)"></i><i style="flex:${100-top10};background:var(--s3)"></i></div></div>`:''}
    <div class="r-kv"><span>櫃買指數</span><b class="${v5C((I.tpex||{}).chg)}">${v5F((I.tpex||{}).price)} · ${x6Pct((I.tpex||{}).chg)}</b></div></div>`);
  // 成交值排行
  /* 2026-12-02 Codex：上市、上櫃日期不同時不跨日排序，各取前 5 名分列 */
  const vals=mk==='ALL'?((rk&&rk.dates_mismatch)?[...((M.TSE||{}).value||[]).slice(0,5),...((M.OTC||{}).value||[]).slice(0,5)]:[...((M.TSE||{}).value||[]),...((M.OTC||{}).value||[])].sort((a,b)=>b.value_yi-a.value_yi).slice(0,10)):((M[mk]||{}).value||[]).slice(0,10);
  const _rkd=x6RkLbl(rk,mk);
  const topC=v5Card('o-c6','成交值排行',`${mk==='ALL'&&rk&&rk.dates_mismatch?'上市、上櫃各前 5 名':'前 10 名'} · 億元 · ${v5E(_rkd)}${v5E(x6RkEx(rk,mk))}${vals.some(r=>r.value_est)?' · ≈ 為盤中估算（成交價×成交量），收盤後改用官方成交金額':''}`,vals.length?`<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>股票</th><th>${x6PxHd(rk,mk)}</th><th>漲跌幅</th><th>成交值</th>${mk==='TSE'&&tl.value&&_tseSame?'<th>占比</th>':'<th>市場</th>'}</tr></thead><tbody>${vals.map(r=>`<tr onclick="goToInstrument('${jsA(v5E(r.code))}')" tabindex="0" onkeydown="rowKey(event)" style="cursor:pointer"><td><span class="o-mono" style="color:var(--t3);margin-right:8px">${v5E(r.code)}</span><span style="color:var(--ink)">${v5E(r.name)}</span>${r.backup?`<small style="color:var(--t3)" title="證交所 MIS 報價不足時由 ${v5E(r.backup_src||'Yahoo')} 備援補">　${v5E(r.backup_src||'Yahoo')} 備援</small>`:''}</td><td>${v5F(r.close)}</td><td class="${v5C(r.change_pct)}">${x6Pct(r.change_pct)}</td><td>${r.value_est?'≈':''}${v5F(r.value_yi,1)}</td>${mk==='TSE'&&tl.value&&_tseSame?`<td style="color:var(--t3)">${(r.value_yi*1e8/tl.value*100).toFixed(1)}%</td>`:`<td style="color:var(--t3)">${r.market==='OTC'?'上櫃':'上市'}</td>`}</tr>`).join('')}</tbody></table></div>`:v5Empty('暫無資料',''),`<span class="o-lk" onclick="go('rank')">排行榜 →</span>`);
  // 類股（產業）
  /* 類股表現改用排行榜同一份對齊資料（漲跌與成交比重同源、同日同階段；Codex #285 第 3 輪） */
  const _xs=x6Sec(rk),shareOf={};_xs.sectors.forEach(h=>shareOf[h.sector]=h.share);
  const ss=_xs.sectors.slice().sort((a,b)=>(b.share??-1)-(a.share??-1)),smx=Math.max(1,...ss.map(s=>s.share||0));   /* 保留完整清單，渲染時才截（Codex 第 2 輪） */
  /* 2026-12-02（第三方審查：手機上類股表現每列拆成多行，整頁長到約 5000px）：手機先顯示前 10 個類股，可展開全部 */
  const _secN=_x6.secAll?ss.length:(sb9Mobile()?5:10),ssv=ss.slice(0,_secN);
  const secC=v5Card('o-c6','類股表現',`${_xs.only?v5E(_xs.lbl):'上市＋上櫃合計'}${mk!=='ALL'?'（不隨上方市場切換）':''} · 依成交比重排序 · 成分股等權平均漲跌幅${!_xs.only&&rk&&rk.date?' · '+v5E(x6RkLbl(rk,'ALL')):''}${_xs.vu?` · 成交比重不含 ${_xs.vu} 檔成交量未知`:''}`,ss.length?`<div style="overflow-x:auto"><table class="r-t m6-sec"><thead><tr><th>類股</th><th>檔數</th><th>漲跌幅</th><th>上漲／下跌</th><th>成交比重</th></tr></thead><tbody>${ssv.map(s=>{const sh=shareOf[s.sector];return `<tr><td>${v5E(secS(s.sector))}</td><td>${s.n}</td><td class="${v5C(s.avg_change_pct)}">${x6Pct(s.avg_change_pct)}</td><td><span class="up">${s.up}</span> / <span class="down">${s.down}</span></td><td><span style="display:inline-flex;align-items:center;gap:8px"><span class="o-bar" style="width:64px;height:5px;background:var(--s3)"><i style="flex:${sh||0};background:var(--ink)"></i><i style="flex:${smx-(sh||0)}"></i></span>${sh!=null?v5FP(sh,1):'—'}</span></td></tr>`;}).join('')}</tbody></table></div>${ss.length>_secN?`<button type="button" class="btn" style="margin-top:10px;min-height:44px;width:100%" onclick="_x6.secAll=true;m6Draw()">顯示全部 ${ss.length} 個類股</button>`:''}`:(rk&&rk.dates_mismatch?v5Empty('上市與上櫃行情時間不同，暫不合併計算',v5E(x6RkLbl(rk,'ALL'))):v5Empty('暫無資料','')),`<span class="o-lk" onclick="go('market')">類股熱力圖 →</span>`);
  // 三大法人（上市，張）
  const dd=x6Asc(inf&&inf.days).slice(-5).reverse(),hd=(inf&&inf.headline)||{},am=((inf&&inf.foreign_amount)||{}).amounts||{};
  const instC=v5Card('o-c6','三大法人買賣超',`上市 · 近 ${dd.length||0} 個交易日 · 張（全部證券加總，含 ETF）`,dd.length?`<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>日期</th><th>外資及陸資</th><th>投信</th><th>自營商</th><th>合計</th></tr></thead><tbody>${dd.map(r=>`<tr><td class="o-mono">${v5E(x6Md(r.date))}${r.partial?' <span style="font-size:11px;color:var(--t3)">未齊</span>':''}</td><td class="${v5C(r.foreign)}">${v5S(r.foreign)}</td><td class="${v5C(r.trust)}">${v5S(r.trust)}</td><td class="${v5C(r.dealer)}">${v5S(r.dealer)}</td><td class="${v5C(r.total)}" style="font-weight:500">${v5S(r.total)}</td></tr>`).join('')}</tbody></table></div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:14px"><div class="o-stat">外資 5 日<b class="${v5C((hd.foreign||{}).sum5)}">${v5S((hd.foreign||{}).sum5)}</b></div><div class="o-stat">投信 5 日<b class="${v5C((hd.trust||{}).sum5)}">${v5S((hd.trust||{}).sum5)}</b></div><div class="o-stat">外資${(inf&&inf.foreign_amount&&inf.foreign_amount.date)?' '+v5E(x6Md(inf.foreign_amount.date)):''} 金額<b class="${v5C(am.foreign)}">${am.foreign!=null?v5S(am.foreign/1e8,1)+' 億':'—'}</b></div></div>`:v5Empty('暫無法人資料',''));
  // 期貨與選擇權
  const T=(tx&&tx.items)||{},O=(tx&&tx.options)||{},row=(n,k)=>{const x=T[k]||{};return `<tr><td>${n}</td><td>${v5F(x.tx_long,0)}</td><td>${v5F(x.tx_short,0)}</td><td class="${v5C(x.tx_net_oi)}" style="font-weight:500">${v5S(x.tx_net_oi)}</td><td class="${v5C(x.equiv_net_oi)}">${v5S(x.equiv_net_oi)}</td></tr>`;};
  const txC=v5Card('o-c6','期貨與選擇權',`臺股期貨 · ${v5E(x6Md(tx&&tx.date))}`,tx&&tx.items?`<div style="display:flex;flex-direction:column;gap:14px"><div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">外資等效大台淨部位（口）<b class="${v5C(tx.foreign_equiv_net_oi)}">${v5S(tx.foreign_equiv_net_oi)}</b></div><div class="o-stat">P/C 未平倉比${x6OtherDay(tx.pcr&&tx.pcr.date,tx.date)}<b>${tx.pcr?v5FP(tx.pcr.oi_ratio,1):'—'}</b></div><div class="o-stat">前十大交易人淨部位（口）${x6OtherDay((tx.large||{}).date,tx.date)}<b class="${v5C((tx.large||{}).top10_net)}">${v5S((tx.large||{}).top10_net)}</b></div><div class="o-stat">全市場未平倉（口）<b>${v5F((tx.large||{}).market_oi,0)}</b></div></div>
    <table class="r-t"><thead><tr><th>身份</th><th>大台多單</th><th>大台空單</th><th>大台淨部位</th><th>等效大台</th></tr></thead><tbody>${row('外資','外資及陸資')}${row('投信','投信')}${row('自營商','自營商')}</tbody></table>
    <div class="r-kv"><span>外資臺指選擇權淨未平倉（口）${x6OtherDay(tx.options_date,tx.date)}</span><b>買權 ${v5S((O['外資及陸資']||{}).call_net_oi)} ／ 賣權 ${v5S((O['外資及陸資']||{}).put_net_oi)}</b></div>${tx.foreign_note?`<div class="o-lbl">${v5E(tx.foreign_note)}</div>`:''}<div class="o-lbl">單位皆為口。等效大台＝大台＋小台÷4＋微台÷20；前十大交易人為期交所公布之臺股期貨（大台＋小台÷4）所有月份合計。</div></div>`:v5Empty('暫無期貨資料',''));
  // 國際市場
  const wMode=(()=>{const c={};['indices','fx','commodities'].forEach(g=>(W[g]||[]).forEach(x=>{if(x&&x.asof)c[x.asof]=(c[x.asof]||0)+1;}));return Object.keys(c).sort((a,b)=>c[b]-c[a])[0]||null;})();
  const wr=(g,k,n,dg=2)=>{const x=wf(g,k);return `<tr><td>${n}${x.asof&&x.asof!==wMode?` <small style="color:var(--t3);font-size:11px">${v5E(x6Md(x.asof))}</small>`:''}</td><td>${v5F(x.price,dg)}</td><td class="${v5C(x.chg)}">${x6Pct(x.chg)}</td></tr>`;};
  const grp=[['美洲',[['indices','dow','道瓊工業'],['indices','sp500','S&P 500'],['indices','nasdaq','那斯達克綜合'],['indices','sox','費城半導體']]],['亞洲',[['indices','n225','日經 225'],['indices','kospi','韓國 KOSPI'],['indices','hsi','香港恆生'],['indices','sse','上證綜合']]],['歐洲',[['indices','dax','德國 DAX'],['indices','ftse','英國 FTSE'],['indices','cac','法國 CAC'],['indices','sti','新加坡 STI']]],['匯率與商品',[['fx','usdtwd','美元／台幣',3],['fx','dxy','美元指數'],['commodities','gold','黃金'],['commodities','wti','WTI 原油']]]];
  const wC=roOnly(W)?v5Card('o-c12','國際市場','',roNoteHTML('國際行情（美股、亞股、歐股、匯率、商品）')):v5Card('o-c12','國際市場',W.at?`更新 ${v5E(toTaipeiHM(new Date(W.at*1000).toISOString())||'')} · 延遲報價${wMode?' · 資料日 '+v5E(x6Md(wMode))+'（另標日期者為該市場最近交易日）':''}`:'',`<div class="x6-4">${grp.map(([n,rows])=>`<div><div class="o-lbl" style="margin-bottom:4px">${n}</div><table class="r-t"><tbody>${rows.map(r=>wr(...r)).join('')}</tbody></table></div>`).join('')}</div>`,`<span class="o-lk" onclick="go('overview')">交易時段 →</span>`);
  el.innerHTML=x6FailNote(M6_SRC)+stripC+intraC+volC+topC+secC+instC+txC+wC;
  setEl('m6-at',`${x6Md(last.d)} 收盤 · ${mk==='TSE'?'上市':mk==='OTC'?'上櫃':'上市＋上櫃'}`);
}

// ---------- 市場環境 ----------
function e6Tab(t){_x6.etab=t;document.querySelectorAll('#e6-tabs .tab').forEach(b=>b.classList.toggle('on',b.dataset.t===t));e6Draw();}
async function e6Load(){
  const [st,hist,brd,rk,inf,tx,w,to,ifs,mc,ec]=await Promise.all([x6Get('/api/state',30e3),x6Get('/api/index/history?months=14',600e3),x6Get('/api/market/breadth'),x6Get('/api/market/rankings'),x6Get('/api/market/inst-flow'),x6Get('/api/taifex'),x6Get('/api/world',300e3),x6Get('/api/market/turnover',600e3),x6Get('/api/market/inst-flow-sectors?days=5',600e3),x6Get('/api/macro',600e3),x6Get('/api/econ-calendar',600e3)]);
  if(ifs&&!(ifs.dates||[]).length)_x6.t['/api/market/inst-flow-sectors?days=5']=0;   /* 空板塊（可能是讀取失敗）不在瀏覽器留 10 分鐘 */
  _mac.d=mc;_mac.ec=ec;_x6.e={st,hist,brd,rk,inf,tx,w,to,ifs};e6Draw();
}
// 五項因子（本頁規則，0–100）：趨勢＝指數相對 20／60 日均線與 60 日線斜率；廣度＝上漲家數占比；動能＝20 日報酬；資金＝外資與三大法人 5 日方向；波動＝VIX
function e6Factors(){
  const {st,hist,brd,inf,w}=_x6.e,H=(hist&&hist.series)||[],c=H.map(p=>p.c),n=c.length,mo=(st&&st.market_overview)||{},rg=mo.regime||{};
  const sma=(k,i=n-1)=>i+1>=k?c.slice(i-k+1,i+1).reduce((a,b)=>a+b,0)/k:null;
  const cl=v=>Math.max(0,Math.min(100,Math.round(v)));
  const out=[];
  if(n>=65){const m20=sma(20),m60=sma(60),m60p=sma(60,n-6),px=c[n-1];let v=50+(px>m20?15:-15)+(px>m60?15:-15)+(m60>m60p?10:-10)+(m20>m60?10:-10);out.push(['趨勢',cl(v),`收盤 ${v5F(px,0)} ${px>m20?'站上':'跌破'} 20 日線 ${v5F(m20,0)}，${px>m60?'站上':'跌破'} 60 日線 ${v5F(m60,0)}`]);}
  const b=brd||{};if(b.advancers!=null&&((b.advancers||0)+(b.decliners||0))>0){const r=b.advancers/((b.advancers+b.decliners)||1)*100;out.push(['廣度',cl(r),`上漲 ${b.advancers}、下跌 ${b.decliners}（上市＋上櫃，不含 ETF）`]);}
  if(n>=21){const r=(c[n-1]/c[n-21]-1)*100;out.push(['動能',cl(50+r*5),`加權指數近 20 日 ${x6Pct(r)}`]);}
  const hd=(inf&&inf.headline)||{},f5=(hd.foreign||{}).sum5,t5=(hd.total||{}).sum5;if(f5!=null){out.push(['資金',cl(50+(f5>0?20:-20)+(t5==null?0:t5>0?15:-15)),`外資 5 日 ${v5S(f5)} 張、三大法人合計 ${t5==null?'不足 5 個交易日、不計':v5S(t5)+' 張'}（上市）`]);}
  /* 12/26 OWNER-1226-DATA-SCOPE：VIX 只供站主研究；會員與訪客沒有這一項（下方另有說明），不是資料缺漏 */
  const vix=((mo.index||{}).vix||{}).price;if(vix!=null)out.push(['波動',cl((35-vix)/25*100),`VIX ${v5F(vix,1)}${((mo.index||{}).vix||{}).asof?'（美股 '+v5E(String(mo.index.vix.asof).slice(5).replace('-','/'))+' 收盤）':''}，${vix<20?'低於 20，波動平穩':vix<30?'20–30，波動偏高':'高於 30，恐慌'}`]);
  return out;
}
const E6_SRC=[['市場資料','/api/state'],['加權指數日線','/api/index/history?months=14'],['漲跌家數','/api/market/breadth'],['類股與權值股','/api/market/rankings'],['三大法人','/api/market/inst-flow'],['期貨籌碼','/api/taifex'],['國際行情','/api/world'],['成交統計','/api/market/turnover'],['法人板塊','/api/market/inst-flow-sectors?days=5'],['總經資料','/api/macro']];
/* 上市融資餘額（證交所 MI_MARGN 信用交易統計「融資金額」，單位仟元 → 億元）；沒有資料就不顯示這列 */
function x6MarginRow(m){m=m||{};const b=Number(m.balance);if(m.balance==null||!isFinite(b)||b<=0)return '';
  return `<div class="o-row2" style="padding:9px 0;align-items:center"><span style="flex:1;color:var(--t2);font-size:13px">上市融資餘額${m.date?'（'+v5E(x6Md(m.date))+'）':''}</span><b style="font-weight:500;font-variant-numeric:tabular-nums">${v5F(b/1e5,1)} 億</b></div>`;}
/* 均線：近 k 個交易日收盤平均；序列不足或區間內有官方查不到的月份 → 「—」 */
function e6Ma(hist,k){const H=((hist||{}).series||[]).slice().sort((a,b)=>a.d<b.d?-1:1),n=H.length;if(n<k)return null;
  const st=H[n-k].d.slice(0,7),en=H[n-1].d.slice(0,7);if(((hist||{}).missing_months||[]).some(m=>m>=st&&m<=en))return null;
  return H.slice(n-k).reduce((a,p)=>a+p.c,0)/k;}
function e6MaHtml(hist){const H=((hist||{}).series||[]).slice().sort((a,b)=>a.d<b.d?-1:1),px=(H[H.length-1]||{}).c;
  if(px==null)return v5Empty('日線資料暫時讀不到','');
  const rows=[[5,'週線'],[10,'雙週線'],[20,'月線'],[60,'季線'],[120,'半年線'],[240,'年線']].map(([k,n])=>{const m=e6Ma(hist,k),d=m?(px/m-1)*100:null;
    return `<tr><td>${k} 日<small style="color:var(--t3);margin-left:6px">${n}</small></td><td>${m==null?'—':v5F(m,0)}</td><td class="${v5C(d)}">${d==null?'—':v5SP(d,2)}</td><td>${m==null?'—':px>=m?'<span class="o-tag up">站上</span>':'<span class="o-tag down">跌破</span>'}</td></tr>`;}).join('');
  const nUp=[5,10,20,60,120,240].filter(k=>{const m=e6Ma(hist,k);return m!=null&&px>=m;}).length,nOk=[5,10,20,60,120,240].filter(k=>e6Ma(hist,k)!=null).length;
  return `<div style="overflow-x:auto"><table class="r-t"><thead><tr><th>均線</th><th>點位</th><th>收盤距離</th><th>位置</th></tr></thead><tbody>${rows}</tbody></table></div><div class="o-lbl" style="margin-top:8px">收盤 ${v5F(px)}，站上 ${nUp}／${nOk} 條均線${nOk<6?'（日線不足或區間內缺官方資料的均線以「—」表示）':''}</div>`;}
/* 法人板塊的日期是資料庫有入庫的日期；和加權指數官方交易日比對，中間缺日就照實寫「有資料的 N 天、缺 M 天」 */
function e6IfsGap(f,hist){const d=((f||{}).dates||[]).slice().sort(),H=((hist||{}).series||[]).map(p=>p.d);if(!d.length||!H.length)return {g:0,late:[]};
  return {g:H.filter(x=>x>d[0]&&x<d[d.length-1]&&!d.includes(x)).length,late:H.filter(x=>x>d[d.length-1])};}   /* late：官方日線已有、法人資料還沒入庫的最新交易日 */
function e6IfsMeta(f,hist){if(!f||!(f.dates||[]).length)return '上市 · 三大法人買賣超依產業加總';const d=f.dates,G=e6IfsGap(f,hist),g=G.g,
    fm=d.filter(x=>((f.sources||{})[x])==='finmind').sort();
  return `上市 · ${g?`有資料的 ${d.length} 個交易日（中間缺 ${g} 天）`:`近 ${d.length} 個交易日`}（${v5E(x6Md(d[d.length-1]))}–${v5E(x6Md(d[0]))}）${G.late.length?` · ${v5E(G.late.map(x6Md).join('、'))} 法人資料尚未入庫`:''} · 張 · 證交所三大法人買賣超（每日入庫${fm.length?`；其中 ${v5E(fm.map(x6Md).join('、'))} 為 FinMind 轉載備援`:''}）`;}
function e6IfsHtml(f){const S=((f||{}).sectors||[]).filter(x=>x&&x.foreign!=null);if(!S.length)return v5Empty(f?'法人板塊資料暫無':'法人板塊資料暫時讀不到',f?'尚未累積，或資料暫時讀不到。':'');
  const top=S.slice().sort((a,b)=>b.foreign-a.foreign),inn=top.filter(x=>x.foreign>0).slice(0,5),out=top.filter(x=>x.foreign<0).reverse().slice(0,5),mx=Math.max(1,...S.map(x=>Math.abs(x.foreign)));   /* 淨買只列正值、淨賣只列負值 */
  const r=x=>{const w=(Math.abs(x.foreign)/mx*100).toFixed(0)+'%';return `<div class="x6-ctb" style="grid-template-columns:minmax(0,96px) 1fr 1fr 78px"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${v5E(x.sector)}（${x.n} 檔）· 投信 ${v5S(x.trust)} 張">${v5E(secS(x.sector))}</span><span class="l"><i style="width:${x.foreign<0?w:'0%'};background:var(--o-cd)"></i></span><span><i style="width:${x.foreign>0?w:'0%'};background:var(--o-cu)"></i></span><span class="o-mono ${v5C(x.foreign)}" style="text-align:right">${v5S(x.foreign)}</span></div>`;};
  return `<div class="o-lbl" style="margin-bottom:6px">外資淨買最多</div>${inn.map(r).join('')||'<div class="o-lbl">沒有外資淨買的產業</div>'}<div class="o-lbl" style="margin:10px 0 6px">外資淨賣最多</div>${out.map(r).join('')||'<div class="o-lbl">沒有外資淨賣的產業</div>'}<div class="o-lbl" style="margin-top:8px">外資及陸資買賣超合計（張），依產業加總；分類不明或少於 3 檔的產業不列入。</div>`;}
function e6Draw(){
  const el=document.getElementById('e6-body');if(!el||!_x6.e)return;
  const {st,hist,brd,rk,inf,tx,w,to}=_x6.e,sys=(st&&st.system_status)||{},mo=(st&&st.market_overview)||{},H=(hist&&hist.series)||[],t=_x6.etab;
  const fac=e6Factors(),score=fac.length?Math.round(fac.reduce((a,x)=>a+x[1],0)/fac.length):null;
  const lab=score==null?'資料不足':score>=70?'多頭':score>=55?'偏多':score>=45?'盤整':score>=30?'偏空':'空頭';
  // 儀表
  const P=(deg,r)=>{const a=Math.PI*(1-deg/100);return [120+r*Math.cos(a),120-r*Math.sin(a)];};
  const arc=(a0,a1,col)=>{const p=P(a0+1,96),q=P(a1-1,96);return `<path d="M${p[0].toFixed(1)} ${p[1].toFixed(1)} A96 96 0 0 1 ${q[0].toFixed(1)} ${q[1].toFixed(1)}" fill="none" stroke="${col}" stroke-width="18"/>`;};
  const nd=P(score??50,74);
  // 近 30 日型態：收盤與 20／60 日均線
  const c=H.map(p=>p.c),sma=(k,i)=>i+1>=k?c.slice(i-k+1,i+1).reduce((a,b)=>a+b,0)/k:null;
  const reg=[];for(let i=Math.max(60,c.length-30);i<c.length;i++){const m20=sma(20,i),m60=sma(60,i),x=c[i];reg.push(x>m20&&m20>m60?'#ffffff':x>m60?'#8a8a92':x<m60&&m20<m60?'#2a2a2e':'#4a4a52');}
  /* 12/21 外部審查 E05：風控閘門放行不代表會有訊號——大盤中期空頭時做多正式訊號暫停、放空停發（策略規則）；站主看完整原因，會員看中性說明 */
  const _own=document.documentElement.classList.contains('is-owner'),_bear=(mo.regime||{}).trend==='bearish';
  /* 2026-12-27 站主決定 B7：會員端不講「訊號閘門／暫停新訊號」，改說市場風險高不高；資料缺漏造成的暫停不可說成風險高 */
  const _es=sys.env_score,_risk=String(mo.market_status||'').startsWith('data')||_es==null?'資料暫缺，無法判斷':sys.stop_buy||mo.market_status==='stop'||_es<50?'偏高':mo.market_status==='caution'||_es<90?'略高':'沒有明顯升高';
  const _riskHi=_risk==='偏高'||_risk==='略高';
  const advice=!_own?(_riskHi?`市場風險${_risk}：大盤走勢、波動或外資動向有一項以上轉弱`:_risk==='沒有明顯升高'?'市場風險沒有明顯升高；這是看大盤當下的狀態，不預測明天':'大盤資料暫缺，暫時無法判斷市場風險'):sys.stop_buy?'系統目前暫停新多單（大盤風控觸發）':sys.can_trade===false?'系統目前不建議新進場':_own&&_bear?'風控閘門放行，但大盤中期空頭：做多正式訊號暫停（只記假想單追蹤）、放空正式訊號停發中，今日不會有新的正式訊號':'風控閘門放行；是否出現正式訊號仍取決於策略條件，不代表今日一定有訊號';
  // 2026-10-28 v9：市場體質卡重做——台股配色（紅多綠空）的儀表、彩色因子列、近 30 日收盤線＋型態色帶
  const _P=_pal(),E9=v=>v==null?'#6b6c74':v>=80?_P.u:v>=60?_P.um:v>=40?'#8a8a92':v>=20?_P.dm:_P.d;const E9t=v=>v==null?'var(--t2)':v>=60?'var(--up)':v>=40?'var(--t2)':'var(--down)';   /* 文字用深色（設計觀察員 #4：淺色字在淺底對比不到 3:1）；淺色只用在色條 */   /* 2026-12-02：跟隨個人設定的漲跌配色 */
  const segs=[[0,20,_P.d],[20,40,_P.dm],[40,60,'#c9c9c4'],[60,80,_P.um],[80,100,_P.u]];
  const gauge=`<svg viewBox="0 0 240 132" class="e9-g" role="img" aria-label="市場體質 ${score??'—'} 分，${lab}">${segs.map(([x0,x1,cc])=>{const p=P(x0+1.2,96),q=P(x1-1.2,96);return `<path d="M${p[0].toFixed(1)} ${p[1].toFixed(1)} A96 96 0 0 1 ${q[0].toFixed(1)} ${q[1].toFixed(1)}" fill="none" stroke="${cc}" stroke-width="14" stroke-linecap="round" opacity="${score!=null&&score>=x0&&score<x1+(x1===100?1:0)?1:.35}"/>`;}).join('')}<path d="M120 120 L${nd[0].toFixed(1)} ${nd[1].toFixed(1)}" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="120" cy="120" r="6.5" fill="#fff"/><text x="22" y="131" style="font:400 10px var(--sans);fill:var(--t3)">空頭</text><text x="218" y="131" text-anchor="end" style="font:400 10px var(--sans);fill:var(--t3)">多頭</text></svg>`;
  const _P2=_pal(),RC={bull:[_P2.u,'多頭排列'],up:[_P2.um,'站上季線'],flat:['#c9c9c4','盤整'],bear:[_P2.d,'空頭排列']};
  const reg2=[];for(let i=Math.max(60,c.length-30);i<c.length;i++){const m20=sma(20,i),m60=sma(60,i),x=c[i];reg2.push({d:H[i].d,c:x,k:x>m20&&m20>m60?'bull':x>m60?'up':x<m60&&m20<m60?'bear':'flat'});}
  let ribbon='';if(reg2.length>1){const W=300,lo=Math.min(...reg2.map(r=>r.c)),hi=Math.max(...reg2.map(r=>r.c)),rg=(hi-lo)||1,xw=W/reg2.length,ln=reg2.map((r,i)=>(i?'L':'M')+((i+.5)*xw).toFixed(1)+','+(6+(1-(r.c-lo)/rg)*70).toFixed(1)).join(' ');
    ribbon=`<svg viewBox="0 0 ${W} 104" preserveAspectRatio="none" class="e9-rb" role="img" aria-label="近 ${reg2.length} 個交易日收盤與型態"><path d="M0 6H${W} M0 41H${W} M0 76H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/><path d="${ln}" fill="none" stroke="var(--ink)" stroke-width="1.8" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>${reg2.map((r,i)=>`<rect x="${(i*xw+.6).toFixed(1)}" y="86" width="${(xw-1.2).toFixed(1)}" height="18" rx="2" fill="${RC[r.k][0]}"><title>${r.d} 收 ${v5F(r.c,0)} · ${RC[r.k][1]}</title></rect>`).join('')}</svg><div class="e9-rbx"><span>${v5E(reg2[0].d.slice(5).replace('-','/'))}</span><span>收盤 ${v5F(reg2[reg2.length-1].c,0)}</span><span>${v5E(reg2[reg2.length-1].d.slice(5).replace('-','/'))}</span></div>`;}
  const cnt=k=>reg2.filter(r=>r.k===k).length;
  const nC=c.length,pxL=c[nC-1],m20L=sma(20,nC-1),m60L=sma(60,nC-1),c20=c.slice(-20),hi20=c20.length?Math.max(...c20):null,lo20=c20.length?Math.min(...c20):null;
  const d20=m20L?(pxL/m20L-1)*100:null,d60=m60L?(pxL/m60L-1)*100:null,p20=hi20!=null&&hi20>lo20?(pxL-lo20)/(hi20-lo20)*100:null;
  const kp=`<div class="e9-kp"><div><span>距 20 日線</span><b class="${v5C(d20)}">${d20==null?'—':v5SP(d20,2)}</b></div><div><span>距 60 日線</span><b class="${v5C(d60)}">${d60==null?'—':v5SP(d60,2)}</b></div><div><span>20 日區間位置</span><b>${p20==null?'—':v5FP(p20,0)}</b></div></div>`;
  const bodyC=`<section class="o-card o-dark o-c12 e9" data-e="mood"><div class="o-ch"><div><h2>市場體質</h2><span class="o-mt">${(()=>{const ro=roHas(mo,'vix'),all=ro?['趨勢','廣度','動能','資金']:['趨勢','廣度','動能','資金','波動'],miss=all.filter(k=>!fac.some(f=>f[0]===k));   /* 12/26 OWNER-1226-DATA-SCOPE：波動一項用 VIX，只供站主研究 */
      return (miss.length?fac.length+'/'+all.length+' 項綜合（缺：'+v5E(miss.join('、'))+'，只用取得的項目平均）':all.join('、')+' '+all.length+' 項綜合')+(ro?'（波動一項的資料僅供站主研究，不計入）':'');})()} · 0–100，越高越健康 · 看當下，不是 30 日型態</span></div><span class="e9-pill" style="--c:${E9t(score)}">${lab}</span></div><div class="o-cb e9-b">
    <div class="e9-l">${gauge}<div class="e9-sc"><b>${score??'—'}</b><span style="color:${E9t(score)}">${lab}</span></div>${kp}${_own?`<div class="e9-sys"><i style="background:${sys.stop_buy||sys.can_trade===false?'#d29a14':'#1c7a5e'}"></i>訊號閘門（決定是否允許產生新訊號）：${sys.stop_buy||sys.can_trade===false?'暫停新訊號':sys.can_trade===true||sys.stop_buy===false?'允許新訊號':'—'}${sys.env_score!=null?' · 進場風控檢核 '+sys.env_score+'/100':''}${sys.env_status?`（風控判讀「${v5E(sys.env_status)}」，與上方體質分數的計算方式不同；不是投資建議）`:''}</div>`:`<div class="e9-sys"><i style="background:${_riskHi?'#d29a14':_risk==='沒有明顯升高'?'#1c7a5e':'#8a8a92'}"></i>市場風險：${_risk}（依大盤走勢、波動與外資動向判斷，和上方體質分數的算法不同；不是投資建議）</div>`}</div>
    <div class="e9-fx">${fac.map(([n,v,m])=>`<div class="e9-f"><span class="e9-fn">${n}</span><div class="e9-fb"><div class="e9-tr"><i style="width:${v}%;background:${E9(v)}"></i><em style="left:50%"></em></div><small>${v5E(m)}</small></div><b style="color:${E9t(v)}">${v}</b></div>`).join('')||'<div class="o-lbl">資料不足</div>'}</div>
    <div class="e9-r"><div class="e9-rh"><span>近 ${reg2.length} 個交易日</span><span>多頭 ${cnt('bull')} · 站上季線 ${cnt('up')} · 盤整 ${cnt('flat')} · 空頭 ${cnt('bear')}</span></div>${ribbon||'<div class="o-lbl">日 K 資料不足</div>'}
      <div class="e9-lg">${Object.values(RC).map(([cc,n])=>`<span><i style="background:${cc}"></i>${n}</span>`).join('')}</div>
      <div class="e9-adv"><i style="background:${(_own?sys.stop_buy||sys.can_trade===false:_riskHi)?'#d29a14':_own||_risk==='沒有明顯升高'?'#1c7a5e':'#8a8a92'}"></i><span>${advice}。${(()=>{const f=String(sys.foreign_signal||'').replace(/^[\u2705\u274c\u26a0\ufe0f\s]+/u,'').trim();return f?'外資動向（單一因子，不代表系統建議）：'+v5E(f):'';})()}</span></div></div></div></section>`;
  // 廣度
  const b=brd||{},tot=(b.advancers||0)+(b.decliners||0)+(b.unchanged||0);
  const brC=v5Card('o-c4','市場廣度',b.dates_mismatch?'上市、上櫃日期不同，不合計':`上市＋上櫃 ${tot||'—'} 檔`,`<div style="display:flex;flex-direction:column;gap:16px">${x6BarHtml(b)}<div class="o-inset" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px"><div class="o-stat">漲停<b class="up">${b.limit_up??'—'}</b></div><div class="o-stat">跌停<b class="down">${b.limit_down??'—'}</b></div><div class="o-stat">上市 漲／跌<b><span class="up">${(b.tse||{}).advancers??'—'}</span> / <span class="down">${(b.tse||{}).decliners??'—'}</span></b></div><div class="o-stat">上櫃 漲／跌<b><span class="up">${(b.otc||{}).advancers??'—'}</span> / <span class="down">${(b.otc||{}).decliners??'—'}</span></b></div></div>
    ${tot?`<div><div style="display:flex;justify-content:space-between;font-size:12px;color:var(--t3);margin-bottom:6px"><span>上漲家數比例</span><b style="color:var(--ink);font-weight:500">${Math.round(b.advancers/tot*100)}%</b></div><div class="o-pos"><i style="left:${(b.advancers/tot*100).toFixed(0)}%"></i></div><div style="display:flex;justify-content:space-between;font:400 11px/14px var(--mono);color:var(--t3);margin-top:6px"><span>0 弱</span><span>50</span><span>強 100</span></div></div>`:''}${b.dates_mismatch?`<div class="o-lbl">上市 ${v5E(x6BrLbl(b.tse))}、上櫃 ${v5E(x6BrLbl(b.otc))}（${(b.tse||{}).quote_date&&(b.tse||{}).quote_date===(b.otc||{}).quote_date?'同一天但一邊盤中、一邊收盤':'官方日行情日期不同'}）</div>`:''}</div>`,'',' data-e="mood"');
  // 情緒指標（位置依各自常見區間標示）
  const vix=((mo.index||{}).vix||{}).price,pcr=tx&&tx.pcr?tx.pcr.oi_ratio:null,mg=(mo.margin||{}).chg_pct,ss=mo.sentiment_score,fe=tx?tx.foreign_equiv_net_oi:null;
  const pos=(v,a,z)=>v==null?null:Math.max(0,Math.min(100,(v-a)/(z-a)*100));
  const sent=[...(roHas(mo,'vix')?[]:[[((mo.index||{}).vix||{}).asof?`VIX 波動率（美股 ${v5E(String(mo.index.vix.asof).slice(5).replace('-','/'))} 收盤）`:'美國 VIX 波動率',vix!=null?v5F(vix,1):'—',vix==null?['—','']:vix<20?['平穩','']:vix<30?['偏高','warn']:['恐慌','alert'],pos(vix,10,40),'10–40']]),
    ['P/C 未平倉比',pcr!=null?v5FP(pcr,1):'—',pcr==null?['—','']:pcr>=120?['偏多避險','warn']:pcr<=70?['偏空','warn']:['中性',''],pos(pcr,40,160),'40–160%'],
    [`上市融資金額日增減${(mo.margin||{}).date?'（'+v5E(x6Md(mo.margin.date))+'）':''}`,mg!=null?v5SP(mg,2):'—',mg==null?['—','']:mg>1?['擴張','warn']:mg<-1?['去槓桿','']:['持平',''],pos(mg,-3,3),'−3%–+3%'],
    ['外資期貨等效部位',fe!=null?v5S(fe):'—',fe==null?['—','']:fe<-30000?['偏空','warn']:fe>30000?['偏多','']:['中性',''],pos(fe,-120000,120000),'±12 萬口'],
    ['單日情緒分數',ss!=null?String(ss):'—',[v5E(mo.sentiment_zh||'—'),''],pos(ss,0,100),'組成：加權漲跌・美國 VIX・外資金額・融資增減 · 0–100'+((mo.sentiment_missing||[]).length?' · 缺 '+v5E(mo.sentiment_missing.join('、'))+'，分數不計算（資料不全）':'')]];
  const seC=v5Card('o-c4','情緒指標','標記位置為各指標常見區間；P/C ≥120% 標偏多避險、≤70% 標偏空；外資期貨 ±3 萬口內為中性',sent.map(([n,v,[st2,tc],p,rng])=>`<div class="x6-sent"><div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px"><span style="font:500 13px/18px var(--sans)">${n}</span><span><b style="font-weight:500;font-variant-numeric:tabular-nums">${v}</b> <span class="o-tag ${tc}" style="margin-left:6px">${st2}</span></span></div>${p!=null?`<div class="o-pos" style="height:4px"><i style="left:${p.toFixed(0)}%;width:10px;height:10px;margin-left:-5px;top:-3px"></i></div><div class="o-lbl" style="text-align:right">${rng}</div>`:''}</div>`).join(''),'',' data-e="mood"');
  // 資金與量能
  const td=((to&&to.days)||[]).slice(-10),tl=td[td.length-1]||{},avg5=td.slice(-6,-1).reduce((a,x)=>a+x.value,0)/Math.max(1,td.slice(-6,-1).length),tmx=Math.max(1,...td.map(x=>x.value)),am=((inf&&inf.foreign_amount)||{}).amounts||{};
  const fl=(n,v,u='億')=>`<div class="o-row2" style="padding:9px 0;align-items:center"><span style="flex:1;color:var(--t2);font-size:13px">${n}</span><b class="${v5C(v)}" style="font-weight:500;font-variant-numeric:tabular-nums">${v==null?'—':v5S(v,u==='億'?1:2)+' '+u}</b></div>`;
  const _fmS=[((inf&&inf.foreign_amount)||{}).source==='finmind'||(mo.foreign||{}).source==='finmind'?'法人金額':'',(mo.margin||{}).source==='finmind'?'融資':''].filter(Boolean);
  const flC=v5Card('o-c4','資金與量能',`上市 · ${v5E(x6Md(tl.d))} · 證交所${_fmS.length?'（'+_fmS.join('、')+'經 FinMind 轉載）':''}`,`<div style="display:flex;flex-direction:column;gap:14px"><div style="display:flex;align-items:baseline;gap:8px;flex-wrap:wrap"><span class="o-big">${tl.value?v5F(tl.value/1e8,0):'—'}</span><span style="font-size:12px;color:var(--t3)">億 成交金額${avg5?' · 5 日均 '+v5F(avg5/1e8,0):''}</span></div>
    <div style="display:flex;gap:6px;height:64px;align-items:flex-end">${td.map((x,i)=>`<i style="flex:1;display:block;height:${(x.value/tmx*100).toFixed(0)}%;border-radius:3px;background:${i===td.length-1?'var(--ink)':'var(--s3)'}" title="${v5E(x.d)} ${v5F(x.value/1e8,0)} 億"></i>`).join('')}</div>
    <div>${fl('外資及陸資',am.foreign!=null?am.foreign/1e8:null)}${fl('投信',am.trust!=null?am.trust/1e8:null)}${fl('自營商',am.dealer!=null?am.dealer/1e8:null)}${fl(`上市融資金額日增減${(mo.margin||{}).date?'（'+v5E(x6Md(mo.margin.date))+'）':''}`,mg,'%')}${x6MarginRow(mo.margin)}</div>${am.foreign!=null&&((inf||{}).foreign_amount||{}).date?`<div class="o-lbl">法人金額為 ${v5E(x6Md(inf.foreign_amount.date))} 證交所 BFI82U</div>`:''}</div>`,'',' data-e="flow"');
  // 類股熱力圖
  const _xe=x6Sec(rk),heat=_xe.heat.slice().sort((a,b)=>(b.share??-1)-(a.share??-1)),top=heat.slice(0,11),rest=heat.slice(11);
  /* 尾組「其他」：成交比重有一個未知就整組留空（不當 0%）；平均漲跌依檔數加權，不受未知比重影響（Codex 排行榜審查第 4 輪） */
  if(rest.length){const nn=rest.reduce((a,x)=>a+x.n,0),sh=rest.some(x=>x.share==null)?null:rest.reduce((a,x)=>a+x.share,0);top.push({sector:'其他',share:sh,avg:nn?rest.reduce((a,x)=>a+x.avg*x.n,0)/nn:null,n:nn});}
  const span=[[3,2],[2,2],[1,2],[2,1],[2,1],[2,1],[1,1],[1,1],[1,1],[1,1],[1,1],[1,1]];
  const tc=v=>v>=2?'u3':v>=0.5?'u2':v>0.05?'u1':v<=-2?'d3':v<=-0.5?'d2':v<-0.05?'d1':'f';
  const hmC=v5Card('o-c8','類股熱力圖',`面積依成交比重排序 · 顏色＝成分股等權平均漲跌幅${_xe.only?' · '+v5E(_xe.lbl):''}`,top.length?`<div class="x6-tm">${top.map((h,i)=>`<div class="x6-t ${tc(h.avg)}" style="grid-column:span ${span[i][0]};grid-row:span ${span[i][1]}" title="${v5E(h.sector)} ${x6Pct(h.avg)}"><span>${v5E(secS(h.sector))}</span><span><b>${x6Pct(h.avg)}</b><span style="display:block;font-size:11px;opacity:.8">成交 ${v5FP(h.share,1)}</span></span></div>`).join('')}</div>
    <div style="display:flex;align-items:center;gap:4px;margin-top:12px;font-size:11px;color:var(--t3)"><span>−2%</span>${['d3','d2','d1','f','u1','u2','u3'].map(k=>`<i class="x6-t ${k}" style="width:24px;height:8px;border-radius:2px;padding:0;min-height:0"></i>`).join('')}<span>+2%</span></div>`:v5Empty('暫無資料',''),'',' data-e="sec"');
  // 類股排行
  /* 類股排行的領漲／領跌：只取成交 ≥500 張的個股；該方向沒有任何一檔有動就直說，不顯示「領漲 0.00%」 */
  const x6Lead=(h,d)=>{const L=d==='up'?h.leader:(h.laggard||null);if(!L)return '';const ok=d==='up'?L.chg>0:L.chg<0;return ok?`領${d==='up'?'漲':'跌'} ${v5E(L.name)} ${x6Pct(L.chg)}${L.src?`（${v5E(L.src)} 備援價）`:''}`:`量大股${d==='up'?'無上漲':'無下跌'}`;};
  const dir=_x6.erk||'up',hs=_xe.heat.slice().sort((a,b)=>dir==='up'?b.avg-a.avg:a.avg-b.avg).slice(0,6);
  const rkC=v5Card('o-c4','類股排行',_xe.only?`等權平均漲跌幅 · ${v5E(_xe.lbl)}`:'今日等權平均漲跌幅',hs.map((h,i)=>`<div class="o-row2" style="align-items:center"><span class="o-mono" style="width:18px;font-size:12px;color:var(--t3)">${i+1}</span><span style="flex:1;min-width:0"><span style="display:block;font:500 13px/18px var(--sans)">${v5E(h.sector)}</span><span style="display:block;font-size:12px;color:var(--t3)">${x6Lead(h,dir)} · ${h.up} 漲 ${h.down} 跌</span></span><span class="o-tag ${v5C(h.avg)}" style="min-width:64px;justify-content:center">${x6Pct(h.avg)}</span></div>`).join(''),`<div class="o-tabs"><button class="tab${dir==='up'?' on':''}" onclick="_x6.erk='up';e6Draw()">強勢</button><button class="tab${dir==='dn'?' on':''}" onclick="_x6.erk='dn';e6Draw()">弱勢</button></div>`,' data-e="sec"');
  // 成交值前 10 大（上市）的今日漲跌；依成交值排序，不是指數權重或貢獻點數（12/21 外部審查 E06／I07 改名；貢獻點數見 /api/market/index-contrib）
  const tv=((((rk||{}).markets||{}).TSE||{}).value||[]).slice(0,10),tvm=Math.max(0.01,...tv.map(r=>Math.abs(r.change_pct||0)));
  const ctC=v5Card('o-c6','成交值前 10 大（上市）',`依成交值排序、非指數權重 · ${v5E(x6RkLbl(rk,'TSE'))}`,tv.length?tv.map(r=>{const w=(Math.abs(r.change_pct||0)/tvm*100).toFixed(0)+'%';return `<div class="x6-ctb" style="grid-template-columns:72px 1fr 1fr 64px;cursor:pointer" onclick="goToInstrument('${jsA(v5E(r.code))}')" title="成交值 ${v5F(r.value_yi,1)} 億"><span style="color:var(--t2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${v5E(r.name)}${r.backup?`<small style="color:var(--t3)" title="證交所 MIS 報價不足時由 ${v5E(r.backup_src||'Yahoo')} 備援補"> ${v5E(r.backup_src||'Yahoo')} 備援</small>`:''}</span><span class="l"><i style="width:${r.change_pct<0?w:'0%'};background:var(--o-cd)"></i></span><span><i style="width:${r.change_pct>0?w:'0%'};background:var(--o-cu)"></i></span><span class="o-mono ${v5C(r.change_pct)}" style="text-align:right">${x6Pct(r.change_pct)}</span></div>`;}).join('')+'<div class="o-lbl" style="margin-top:8px">成交值大的權值股對加權指數影響最大；這裡依成交值排序，不是各股對指數的實際貢獻點數。</div>':v5Empty('暫無資料',''),'',' data-e="flow"');
  const T=(tx&&tx.items)||{},fx=T['外資及陸資']||{};
  const txC=v5Card('o-c6','期貨與選擇權',`臺股期貨 · ${v5E(x6Md(tx&&tx.date))}`,tx&&tx.items?`<div style="display:flex;flex-direction:column;gap:16px"><div class="o-inset" style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px"><div class="o-stat">外資大台淨部位（口）<b class="${v5C(fx.tx_net_oi)}">${v5S(fx.tx_net_oi)}</b></div><div class="o-stat">外資等效大台（口）<b class="${v5C(fx.equiv_net_oi)}">${v5S(fx.equiv_net_oi)}</b></div><div class="o-stat">P/C 未平倉比${x6OtherDay(tx.pcr&&tx.pcr.date,tx.date)}<b>${tx.pcr?v5FP(tx.pcr.oi_ratio,1):'—'}</b></div><div class="o-stat">P/C 5 日變化<b class="${v5C(tx.pcr_chg_5d)}">${tx.pcr_chg_5d!=null?v5S(tx.pcr_chg_5d,2)+' pt':'—'}</b></div></div>
    <div><div class="o-lbl" style="margin-bottom:8px">三大法人大台淨部位（口）</div>${[['外資','外資及陸資'],['投信','投信'],['自營商','自營商']].map(([n,k])=>{const v=(T[k]||{}).tx_net_oi||0,mx=Math.max(1,...Object.values(T).map(x=>Math.abs(x.tx_net_oi||0))),w2=(Math.abs(v)/mx*100).toFixed(0)+'%';return `<div class="x6-ctb"><span>${n}</span><span class="l"><i style="width:${v<0?w2:'0%'};background:var(--o-cd)"></i></span><span><i style="width:${v>0?w2:'0%'};background:var(--o-cu)"></i></span><span class="o-mono ${v5C(v)}" style="text-align:right">${v5S(v)}</span></div>`;}).join('')}</div>
    ${tx.foreign_note?`<div style="font-size:12px;color:var(--t2)">${v5E(tx.foreign_note)}</div>`:''}<div class="o-lbl">等效大台＝大台＋小台÷4＋微台÷20。</div></div>`:v5Empty('暫無期貨資料',''),'',' data-e="flow"');
  // 12/06 UI5：加權指數均線位置（證交所官方日線收盤；區間內有官方查不到的月份就不算，顯示「—」）
  const maC=v5Card('o-c6','加權指數均線',`證交所日線收盤 · ${v5E(x6Md((H[H.length-1]||{}).d))}`,e6MaHtml(hist),'',' data-e="mood"');
  // 12/06 UI5：法人資金流向板塊（證交所 T86 逐股買賣超依產業加總，系統已累積的資料）
  const ifC=v5Card('o-c6','法人資金流向板塊',e6IfsMeta(_x6.e.ifs,hist),e6IfsHtml(_x6.e.ifs),'',' data-e="flow"');
  el.innerHTML=x6FailNote(E6_SRC)+bodyC+macCards()+macCurve()+brC+seC+flC+hmC+rkC+ctC+txC+maC+ifC;
  if(t!=='all')el.querySelectorAll('.o-card').forEach(c=>{if(c.dataset.e!==t)c.style.display='none';});
  macCurveDraw();
  setEl('e6-at',`${x6Md((H[H.length-1]||{}).d)} 收盤`);
}

// ---------- 排行榜 ----------
const K6_TABS=[['gain','漲幅'],['loss','跌幅'],['value','成交值'],['volume','成交量'],['fb','外資買超'],['fs','外資賣超'],['tb','投信買超'],['ts','投信賣超'],['db','自營商買超'],['ds','自營商賣超'],['ab','三大法人買超'],['as','三大法人賣超'],['fst','外資連買'],['tst','投信連買']];
/* 12/06 UI5：法人買賣超榜（證交所 T86，僅上市）——自營商、三大法人合計與外資、投信同一份資料 */
const K6_INST={fb:'foreign_buy',fs:'foreign_sell',tb:'trust_buy',ts:'trust_sell',db:'dealer_buy',ds:'dealer_sell',ab:'total_buy',as:'total_sell'};
const K6_SRC=[['漲跌與成交排行','/api/market/rankings'],['法人買賣超','/api/market/inst-rank'],['法人連買','/api/market/inst-streak']];
const K6_PER=[[1,'單日'],[3,'3 日'],[5,'5 日'],[10,'10 日'],[20,'20 日']];   /* 12/27：法人買賣超可看多日累計 */
const k6CumU=()=>'/api/market/inst-rank?days='+_x6.kper;
async function k6Per(n){_x6.kper=+n;_x6.kso=null;if(n>1&&_x6.k6){const u=k6CumU();_x6.k6.cu=null;_x6.k6.cuL=true;k6Draw();const d=await x6Get(u,60e3);if(k6CumU()!==u||!_x6.k6)return;_x6.k6.cu=d;_x6.k6.cuL=false;}k6Draw();}
function k6CumEmpty(){const c=_x6.k6.cu;if(_x6.k6.cuL)return '<div class="o-lbl" style="padding:20px 0" role="status">計算多日累計中…</div>';
  if(c&&c.insufficient)return v5Empty(`還算不出 ${_x6.kper} 日累計`,`完整的法人資料從最近一天往前只有連續 ${c.have} 個交易日，中間缺一天就不加總。`);
  return c?v5Empty('沒有符合條件的股票','調整篩選條件試試。'):failBox('多日累計讀取失敗','這不代表沒有符合條件的股票。','k6Per(_x6.kper)');}
async function k6Load(){
  const [rk,ir,is,wl]=await Promise.all([x6Get('/api/market/rankings'),x6Get('/api/market/inst-rank'),x6Get('/api/market/inst-streak'),k6Watch()]);
  _x6.k6={rk,ir,is,wl};if(_x6.kper>1)await k6Per(_x6.kper);else k6Draw();
}
async function k6Watch(){try{let r=await fetch('/api/my/watchlist',{cache:'no-store'});if(r.status===503&&document.documentElement.classList.contains('is-owner'))r=await fetch('/api/watchlist',{cache:'no-store'});if(!r.ok)return [];const j=await r.json();return (j.items||j.watchlist||[]).map(x=>String(x.code||String(x.ticker||'').split('.')[0]).toUpperCase());}catch(e){return [];}}
function k6Set(k,v){_x6[k]=v;if(k!=='kso')_x6.kso=null;k6Draw();}
/* 12/27 點表頭排序：只重排榜上這幾檔，名次欄維持原榜名次；再點一次反向，第三次回到原榜 */
const K6_VAL={close:r=>r.close,chg:r=>r.change_pct,val:r=>r.value_yi,vol:r=>r.volume_lots,fi:r=>r.foreign,ti:r=>r.trust,di:r=>r.dealer,ai:r=>r.total,st:r=>r.streak,cum:r=>r.cum};
function k6Sort(c){const s=_x6.kso;_x6.kso=!s||s.c!==c?{c,d:-1}:s.d<0?{c,d:1}:null;k6Draw();const b=document.getElementById('k6-h-'+c);if(b)b.focus();}
function k6Ord(L){const s=_x6.kso;if(!s||!K6_VAL[s.c])return L;const f=r=>v5Num(K6_VAL[s.c](r));return L.slice().sort((a,b)=>{const x=f(a),y=f(b);return x==null?(y==null?0:1):y==null?-1:(x-y)*s.d;});}
function k6Rows(){
  const {rk,ir,is}=_x6.k6||{},k=_x6.k,M=(rk&&rk.markets)||{},mk=_x6.kmk;
  const mkts=mk==='ALL'?['TSE','OTC']:[mk];
  let rows=[],key='',lab='',src='',split=false;
  if(['gain','loss','value','volume'].includes(k)){
    const f={gain:r=>-r.change_pct,loss:r=>r.change_pct,value:r=>-r.value_yi,volume:r=>-r.volume_lots}[k],_sp=mk==='ALL'&&!!(rk&&rk.dates_mismatch);split=_sp;
    /* 兩市場日期或行情階段不同時，各市場分開排序、不混排（Codex #285 第 3 輪） */
    rows=_sp?mkts.flatMap(m=>((M[m]||{})[k]||[]).map(r=>({...r,market:r.market||m})).sort((a,b)=>f(a)-f(b))):mkts.flatMap(m=>((M[m]||{})[k]||[]).map(r=>({...r,market:r.market||m}))).sort((a,b)=>f(a)-f(b));
    key={gain:'chg',loss:'chg',value:'val',volume:'vol'}[k];src=`${x6RkLbl(rk,mk)}${_sp?'（日期或行情階段不同，上市、上櫃分開排序）':''}${x6RkEx(rk,mk)}${(k==='gain'||k==='loss')?' · 排除 ETF 與成交量未滿 500 張':' · 含 ETF'}`;
  }else if(K6_INST[k]){
    const L=K6_INST[k],cu=(_x6.k6||{}).cu;
    if(_x6.kper>1){rows=mk==='OTC'?[]:((cu&&cu[L])||[]).map(r=>({...r,market:'TSE'}));key={f:'fi',t:'ti',d:'di',a:'ai'}[k[0]];src=cu&&cu.from?`${x6Md(cu.from)}～${x6Md(cu.date)} 共 ${cu.days} 個交易日累計（僅上市）· 張 · 漲跌幅為${cu.px_date?x6Md(cu.px_date):'最近一日'}單日；標「僅 N 日」的只有 N 天有法人進出紀錄`:`最近 ${_x6.kper} 個交易日累計（僅上市）`;}
    else{rows=mk==='OTC'?[]:((ir&&ir[L])||[]).map(r=>({...r,market:'TSE'}));
    key={f:'fi',t:'ti',d:'di',a:'ai'}[k[0]];src=`${x6Md(ir&&ir.date)||'—'}${ir&&ir.stale?'（來源暫時取不到，沿用已存的較早資料）':''} · ${ir&&ir.source_kind==='finmind'?'FinMind 轉載三大法人買賣超（證交所暫時取不到時的備援）':ir&&ir.source_kind==='twse_t86'?'證交所三大法人買賣超':ir&&ir.source_kind==='db'?'資料庫已存的三大法人日報（證交所與 FinMind 暫時都取不到時沿用）':'來源 —'}（僅上市）· 張${k[0]==='d'?' · 自營商＝三大法人合計−外資−投信（含外資自營商）':''}${irPxNote(ir)}`;}
  }else{
    const L={fst:'foreign_buy',tst:'trust_buy'}[k];rows=mk==='OTC'?[]:((is&&is[L])||[]).map(r=>({...r,market:'TSE',foreign:r.f_today,trust:r.t_today,streak:k==='fst'?r.f_streak:r.t_streak,unc:k==='fst'?r.f_unconfirmed:r.t_unconfirmed,cum:k==='fst'?r.f_cum:r.t_cum}));
    rows.sort((a,b)=>b.streak-a.streak||b.cum-a.cum);key='st';src=`${x6Md(is&&is.latest)} · 連續買超天數（僅上市）`;
  }
  if(_x6.ksec)rows=rows.filter(r=>r.sector===_x6.ksec);
  if(_x6.kval&&['gain','loss','value','volume'].includes(k))rows=rows.filter(r=>(r.value_yi||0)>=_x6.kval);
  if(_x6.kmine)rows=rows.filter(r=>(_x6.k6.wl||[]).includes(String(r.code).toUpperCase()));
  /* 名次：混排時是全體名次；兩市場分開時（split）是各市場內的名次 */
  const _n={};rows=rows.map(r=>{const g=split?r.market:'*';_n[g]=(_n[g]||0)+1;return {...r,_rk:_n[g]};});
  return {rows,key,src,split};
}
function k6Draw(){
  const rt=document.getElementById('k6-rt'),fl=document.getElementById('k6-fl'),el=document.getElementById('k6-body');if(!el||!_x6.k6)return;
  const k=_x6.k,lab=(K6_TABS.find(x=>x[0]===k)||[])[1];
  rt.innerHTML=K6_TABS.map(([id,n])=>`${id==='fb'?'<i class="k6-br" aria-hidden="true"></i>':''}<button class="${id===k?'on':''}" onclick="k6Set('k','${id}')">${n}</button>`).join('');   /* 12/06 UI5：行情榜與法人榜分兩列（手機為單列橫向捲動） */
  const {rk}=_x6.k6,secs=[...new Set(Object.values((rk&&rk.markets)||{}).flatMap(m=>Object.values(m).filter(Array.isArray).flat().map(r=>r.sector)).filter(Boolean))].sort();
  const instOnly=!['gain','loss','value','volume'].includes(k),cum=!!K6_INST[k]&&_x6.kper>1;
  fl.innerHTML=`<div class="o-tabs">${[['ALL','全部'],['TSE','上市'],['OTC','上櫃']].map(([m,n])=>`<button class="tab${_x6.kmk===m?' on':''}" onclick="k6Set('kmk','${m}')">${n}</button>`).join('')}</div>
    <label class="k6-sel">類股 <select onchange="k6Set('ksec',this.value)"><option value="">全部</option>${secs.map(s=>`<option${s===_x6.ksec?' selected':''}>${v5E(s)}</option>`).join('')}</select></label>
    ${instOnly?'':`<label class="k6-sel">成交值 <select onchange="k6Set('kval',+this.value)">${[[0,'不限'],[1,'> 1 億'],[5,'> 5 億'],[20,'> 20 億']].map(([v,n])=>`<option value="${v}"${_x6.kval===v?' selected':''}>${n}</option>`).join('')}</select></label>`}
    ${K6_INST[k]?`<label class="k6-sel">期間 <select onchange="k6Per(+this.value)">${K6_PER.map(([v,n])=>`<option value="${v}"${_x6.kper===v?' selected':''}>${n}</option>`).join('')}</select></label>`:''}
    <label class="k6-sel" style="cursor:pointer"><input type="checkbox" ${_x6.kmine?'checked':''} onchange="k6Set('kmine',this.checked)" style="accent-color:var(--ink);margin:0"> 只看自選</label><span style="flex:1"></span><span class="o-mt" id="k6-src"></span>`;
  const {rows,key,src,split}=k6Rows(),top=split?['TSE','OTC'].flatMap(m=>k6Ord(rows.filter(r=>r.market===m).slice(0,10))):k6Ord(rows.slice(0,20));
  setEl('k6-src',`依「${lab}」排序 · ${src}${(_x6.ksec||_x6.kval||_x6.kmine)?' · 篩選只在全市場前 20 名內進行':''}`);
  const C=[['close',instOnly?'收盤':x6PxHd(rk,_x6.kmk),r=>v5F(r.close),''],['chg','漲跌幅',r=>x6Pct(r.change_pct),r=>v5C(r.change_pct)],['val','成交值（億）',r=>r.value_yi!=null?(r.value_est?'<span title="盤中估算＝成交價×成交量；收盤後改用官方成交金額">≈'+v5F(r.value_yi,1)+'</span>':v5F(r.value_yi,1)):'—',''],['vol','成交量（張）',r=>r.volume_lots!=null?v5F(r.volume_lots,0):'—',''],['fi','外資（張）',r=>r.foreign!=null?v5S(r.foreign):'—',r=>v5C(r.foreign)],['ti','投信（張）',r=>r.trust!=null?v5S(r.trust):'—',r=>v5C(r.trust)],['di','自營商（張）',r=>r.dealer!=null?v5S(r.dealer):'—',r=>v5C(r.dealer)],['ai','三大法人（張）',r=>key!=='st'&&r.total!=null?v5S(r.total):'—',r=>v5C(r.total)]];
  if(key==='st')C.push(['st','連買天數',r=>r.streak!=null?r.streak+' 日'+(r.unc?'<small title="再往前一個交易日缺資料，實際天數可能更長">（未確認）</small>':''):'—',''],['cum','累計（張）',r=>v5S(r.cum),r=>v5C(r.cum)]);
  let cols=C.filter(c=>top.some(r=>c[2](r)!=='—')||c[0]===key);
  if(innerWidth<=640&&key!=='close'){const by=x=>cols.find(c=>c[0]===x);cols=[by('close'),by(key),key!=='chg'&&by('chg')].filter(Boolean).concat(cols.filter(c=>!['close',key,'chg'].includes(c[0])));}   /* 12/27 手機：排序欄緊接名稱，不用橫捲就看得到 */
  const tbl=top.length?`<div class="x-sc"><table class="r-t k6-t"><thead><tr><th style="width:40px">#</th><th>股票</th>${cols.map(c=>{const s=_x6.kso&&_x6.kso.c===c[0]?_x6.kso.d:0;return `<th class="${c[0]===key?'k':c[0]==='chg'?'c':''}" aria-sort="${s<0?'descending':s>0?'ascending':'none'}"><button type="button" class="k6-h" id="k6-h-${c[0]}" onclick="k6Sort('${c[0]}')">${c[1]}<i aria-hidden="true">${s<0?'▼':s>0?'▲':''}</i></button></th>`;}).join('')}<th></th></tr></thead><tbody>${top.map((r,i)=>`${split&&(i===0||top[i-1].market!==r.market)?`<tr><td colspan="${cols.length+3}" style="font-size:12px;color:var(--t2);background:var(--s2)">${r.market==='OTC'?'上櫃':'上市'} · ${v5E(x6RkLbl(_x6.k6.rk,r.market))} · 前 10 名</td></tr>`:''}<tr><td><span class="k6-rn${r._rk<=3?' t3':''}">${r._rk}</span></td><td><span style="display:inline-flex;align-items:center;gap:8px;cursor:pointer" onclick="goToInstrument('${jsA(v5E(r.code))}')">${v4oAv(r.name,i)}<span class="k6-nm" style="font-weight:500;color:var(--ink)">${v5E(r.name)}<small style="display:block;font:400 11px var(--mono);color:var(--t3)">${v5E(r.code)} · ${v5E(secS(r.sector||''))}${r.market==='OTC'?' · 櫃':''}${cum&&r.n_days<_x6.kper?` · 僅 ${r.n_days} 日`:''}${r.backup?' · '+v5E(r.backup_src||'Yahoo')+' 備援價':''}</small>${key==='close'?'':`<small class="k6-px">${C[0][1]} ${v5F(r.close)}</small>`}</span></span></td>${cols.map(c=>`<td class="${typeof c[3]==='function'?c[3](r):''}${c[0]===key?' k':c[0]==='chg'?' c':''}">${c[2](r)}</td>`).join('')}<td>${wlStar((r.code||'')+(r.market==='OTC'?'.TWO':'.TW'))}</td></tr>`).join('')}</tbody></table></div>`:(()=>{const fu=['gain','loss','value','volume'].includes(k)?'/api/market/rankings':K6_INST[k]?'/api/market/inst-rank':'/api/market/inst-streak',kd=_x6.k6[{'/api/market/rankings':'rk','/api/market/inst-rank':'ir','/api/market/inst-streak':'is'}[fu]];
    return instOnly&&_x6.kmk==='OTC'?v5Empty('沒有符合條件的股票','法人排行目前只有上市資料（證交所 T86）。'):cum?k6CumEmpty():x6Failed(fu)&&!kd?failBox('排行資料讀取失敗','這不代表沒有符合條件的股票。','k6Load()'):(k==='db'||k==='ds')&&kd&&kd.dealer_missing&&x6DealerGapInView(kd)?v5Empty('自營商排行暫時沒有資料','這次的法人資料有部分或全部股票沒有自營商明細；不代表沒有買賣超。'):v5Empty('沒有符合條件的股票','調整篩選條件試試。');})();
  const _ir=_x6.k6.ir,dGap=!cum&&top.length&&(k==='db'||k==='ds')&&_ir&&_ir.dealer_missing&&x6DealerGapInView(_ir)?'<div class="o-lbl" style="padding:8px 0 0">部分股票這次沒有自營商明細，沒有列入這個排行，名單可能不完整。</div>':'';   /* UI5 第 4 輪：部分缺漏但仍有名單時也要說 */
  const tC=`<section class="o-card o-c12"><div class="o-cb" style="padding-top:18px">${tbl}${dGap}</div></section>`;
  const cnt={};(split?[]:top.slice(0,15)).forEach(r=>{const s=r.sector||'未分類';cnt[s]=(cnt[s]||0)+1;});   /* 兩市場分開時不合併統計 */
  const dist=Object.entries(cnt).sort((a,b)=>b[1]-a[1]).slice(0,6),nn=Math.min(15,top.length);
  const dC=v5Card('o-c4','上榜類股分布',split?'上市、上櫃分開':`前 ${nn} 名`,split?'<div class="o-lbl" style="padding:12px 0">上市與上櫃行情時間不同，不合併統計；請切換「上市」或「上櫃」查看。</div>':dist.length?dist.map(([n,v])=>`<div class="k6-dist"><span>${v5E(secS(n))}</span><div class="o-bar" style="height:8px;background:var(--s3)"><i style="flex:${v};background:var(--acc)"></i><i style="flex:${nn-v}"></i></div><span class="o-mono" style="text-align:right">${v}</span></div>`).join('')+`<div style="font-size:12px;line-height:18px;color:var(--t2);margin-top:10px">前 ${nn} 名中「${v5E(dist[0][0])}」占 ${dist[0][1]} 檔${dist[0][1]>=5?'，資金集中度偏高。':'。'}</div>`:'<div class="o-lbl">—</div>');
  const is=_x6.k6.is||{},sl=(k==='tst'||k==='tb'?is.trust_buy:is.foreign_buy)||[],sk=k==='tst'||k==='tb'?'t_streak':'f_streak';
  const sC=v5Card('o-c4','連續買超',`${k==='tst'||k==='tb'?'投信':'外資'}連買天數最多 · 上市`,sl.slice().sort((a,b)=>b[sk]-a[sk]).slice(0,5).map(r=>`<div class="o-row2" style="align-items:center;cursor:pointer" onclick="goToInstrument('${jsA(v5E(r.code))}')"><span class="o-av g" style="width:32px;height:32px;font-size:12px">${v5E((r.name||'?').slice(0,1))}</span><span style="flex:1;font-size:13px">${v5E(r.name)} <span class="o-mono" style="color:var(--t3)">${v5E(r.code)}</span><span style="display:block;font-size:11px;color:var(--t3)">累計 ${v5S(k==='tst'||k==='tb'?r.t_cum:r.f_cum)} 張 · 今日 ${x6Pct(r.change_pct)}</span></span><span class="o-tag r-dk">${r[sk]!=null?r[sk]+' 日'+(r[sk.replace('streak','unconfirmed')]?'（未確認）':''):'—'}</span></div>`).join('')||'<div class="o-lbl">—</div>');
  const all=k6Rows().rows,wl=_x6.k6.wl||[];
  const mine=wl.map(c=>{const j=all.findIndex(r=>String(r.code).toUpperCase()===c),r=all[j];return {c,i:r?r._rk-1:-1,r,n:r?all.filter(x=>!split||x.market===r.market).length:all.length};});
  const mC=v5Card('o-c4','自選股排名',`在「${lab}」排行中的位置`,wl.length?mine.slice(0,6).map(m=>`<div class="o-row2" style="align-items:center"><span style="flex:1;font-size:13px">${m.r&&m.r.name&&m.r.name!==m.c?v5E(m.r.name)+' ':''}<span class="o-mono" style="color:var(--t3)">${v5E(m.c)}</span></span>${m.i>=0?`<span class="o-mono" style="font-size:12px;color:var(--t3);margin-right:8px">${split?(m.r.market==='OTC'?'上櫃':'上市')+' ':''}${(_x6.ksec||_x6.kval||_x6.kmine)?'篩選後':''}第 ${m.i+1} 名</span><div class="o-bar" style="width:70px;height:6px;background:var(--s3)"><i style="flex:${m.n-m.i};background:var(--ink)"></i><i style="flex:${m.i}"></i></div>`:'<span style="font-size:12px;color:var(--t3)">未上榜</span>'}</div>`).join('')+`<div class="o-lbl" style="margin-top:8px">${split?'上市、上櫃分開排名，各涵蓋前 20 名':`排行只涵蓋各榜前 ${all.length} 名`}</div>`:'<div class="o-lbl" style="padding:12px 0">還沒有自選股</div>',`<span class="o-lk" onclick="go('watchlist')">自選股 →</span>`);
  el.innerHTML=x6FailNote(K6_SRC)+(cum?x6FailNote([['法人多日累計',k6CumU()]]):'')+tC+dC+sC+mC;
}

