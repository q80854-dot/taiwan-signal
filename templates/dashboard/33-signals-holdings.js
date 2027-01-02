// ===== 2026-10-28 v8：今日訊號／持倉追蹤依 Design 定稿（Signals／Holdings.dc.html，手機 MSignals／MHoldings） =====
// 持倉＝系統依訊號自動追蹤的部位（照訊號價位、建議張數計算），不是券商帳戶；「接近觸發」名單目前沒有資料來源。
var _x8={sd:null,si:0,inst:{},exp:{},sum:null};
const x8Date=s=>{if(!s)return '';const t=new Date(s).getTime();return isNaN(t)?'':new Date(t+8*3600e3).toISOString().slice(0,10);};   /* 壞時間戳不讓整頁出錯（SWE #21） */
// 訊號根據哪一天的收盤（臺北時間；09:00 前產生的盤前訊號＝前一日收盤），與後端結算的訊號日同規則
const x8RefDate=s=>{if(!s)return '';const t=new Date(new Date(s).getTime()+8*3600e3);if(isNaN(t))return String(s).slice(0,10);if(t.getUTCHours()<9)t.setUTCDate(t.getUTCDate()-1);return t.toISOString().slice(0,10);};
const x8Res={tp1:'達目標 1',tp2:'達目標 2',tp3:'達目標 3',sl:'停損',expired:'到期出場',pending:'持有中',unfilled:'未成交（不計績效）'};
/* 2026-12-02 使用者：「賺 1.2% 卻寫停損」——結果標籤不得與實際損益矛盾：停損結果但淨獲利時照實寫 */
const x8ResL=(r,pnl)=>r==='sl'&&pnl!=null&&+pnl>0?'停損觸發出場（費後淨獲利）':(x8Res[r]||r||'—');
// 部位股數：API 的 shares 為股數（DB 欄位 suggested_lots 實際存股數，舊版前端誤乘 1000）
function x8Sh(p){const v=p.shares!=null?p.shares:p.suggested_shares!=null?p.suggested_shares:null;return v==null?null:Math.max(0,+v||0);}/* 12/05 會員審查：會員看不到股數時回 null，金額顯示 —，不顯示 0 */
function x8Bal(list){const x=(list||[]).find(r=>r.risk_twd&&r.risk_pct);return x?x.risk_twd/(x.risk_pct/100):null;}

/*owner-only:start*/
// ---------- 今日訊號 ----------
async function s8Load(){
  const [st,sg,pf,sum]=await Promise.all([x6Get('/api/state',30e3),x6Get('/api/signals?limit=300',60e3),x6Get('/api/performance',120e3),x6Get('/api/summary/today',60e3)]);
  _x8.s={st,sg:(sg&&sg.signals)||[],pf,sgErr:!(sg&&sg.signals)};_x8.sum=sum;
  if(!_x8.sd){const act=(st&&st.active_signals)||[];_x8.sd=act.length?x8Date(act[0].generated_at):(_x8.s.sg[0]?x8Date(_x8.s.sg[0].generated_at):x7Today());}
  s8Draw();
}
function s8Pick(d,i){if(d)_x8.sd=d;_x8.si=i||0;s8Draw();}
async function s8Inst(code){
  if(_x8.inst[code])return;_x8.inst[code]='loading';
  try{_x8.inst[code]=await rsWait('/api/instruments/'+encodeURIComponent(code));}catch(e){_x8.inst[code]={};}
  s8Draw();
}
async function s8Explain(code,dir){
  const k=code+'|'+(dir||'');if(_x8.exp[k])return;_x8.exp[k]='loading';
  try{_x8.exp[k]=await(await fetch('/api/explain/signal?code='+encodeURIComponent(code)+'&direction='+encodeURIComponent(dir||''),{cache:'no-store'})).json();}catch(e){_x8.exp[k]={ok:false};}
  s8Draw();
}
function s8ExpBlock(s,code){
  const k=code+'|'+(s.direction||'');if(!_x8.exp[k])s8Explain(code,s.direction);
  const ex=_x8.exp[k];
  /* ★ 2026-12-03（第一眼觀察員）：這段是規則式說明（explain.py，非 AI 模型），標題改「訊號說明」；查不到就整塊不顯示 */
  if(!ex||ex==='loading')return `<div><div class="o-lbl" style="margin-bottom:8px">訊號說明</div><div class="o-lbl">說明載入中…</div></div>`;
  if(!ex.ok)return '';
  const why=(ex.why||[]).map(w=>`<div class="s8-cond"><span class="m">＋</span><span><b>${v5E(w)}</b></span></div>`).join('');
  const watch=(ex.watch||[]).map(w=>`<div class="s8-cond"><span class="m no">!</span><span><b>${v5E(w)}</b></span></div>`).join('');
  return `<div><div class="o-lbl" style="margin-bottom:8px">訊號說明${ex.headline?'　'+v5E(ex.headline):''}</div>
    <div class="s8-cg">${why}${watch}</div>
    ${ex.risk&&ex.risk!=='暫無'?`<div class="s8-note" style="background:var(--s2);color:var(--t2);margin-top:10px"><span>$</span><div>風險／報酬：${v5E(ex.risk)}</div></div>`:''}
    <div class="o-lbl" style="margin-top:8px;color:var(--t3)">${v5E(ex.disclaimer||'')}</div></div>`;
}
function s8SumCard(){
  const sm=_x8.sum;if(!sm||!sm.ok)return '';
  const pts=(sm.points||[]).map(p=>`<li>${v5E(p)}</li>`).join('');
  const cav=(sm.caveats||[]).map(c=>`<div class="s8-note" style="margin-top:6px"><div>${v5E(c)}</div></div>`).join('');
  const body=`<div style="display:flex;flex-direction:column;gap:12px">
    <div style="font:600 15px/22px var(--sans);color:var(--ink)">${v5E(sm.headline||'')}</div>
    <div style="font-size:13px;color:var(--t2)">市場環境：${v5E(sm.market||'暫無')}</div>
    ${pts?`<ul style="margin:0;padding-left:18px;font-size:13px;color:var(--t2);display:flex;flex-direction:column;gap:4px">${pts}</ul>`:''}
    <div class="s8-note" style="background:var(--s2);color:var(--t2)"><div>${v5E(sm.posture||'')}</div></div>
    ${cav}
    <div class="o-lbl" style="color:var(--t3)">${v5E(sm.disclaimer||'')}</div></div>`;
  return v5Card('o-c12','當日摘要',`${v5E(sm.date||'')} ${v5E(sm.time||'')}　系統規則整理`,body);
}
/* ★ 2026-12-08 篩選漏斗（站主）：資料品質與未入帳原因另走站主端點；/api/state 有不分身分的共用快取，不放這些 */
async function s8FunnelOps(){let j=null;try{j=await x6Get('/api/admin/scan_funnel',60e3);}catch(e){}
  const box=document.getElementById('s8-fops');if(!box)return;const f=j&&j.funnel,o=f&&f.ops;
  if(!o){box.innerHTML='<span>站主檢查：掃描品質資料暫時無法讀取</span>';return;}
  /* 審查 12/08：站主資料有 60 秒快取、失敗沿用舊值——和上方漏斗不是同一批就不顯示數字 */
  /* Codex 第 3 輪：兩邊都有批次代號且相同才顯示數字（稽核時間只到分鐘，不能用時間判斷同一批） */
  const cur=window._s8FDate,cr=window._s8FRid;if(!(cr&&o.run_id&&String(o.run_id)===String(cr))||(cur!==undefined&&String(f.date||'')!==String(cur||''))){box.innerHTML='<span>站主檢查：無法確認與上方漏斗是同一批（可能新掃描剛完成）'+reBtn+'</span>';return;}
  const n=v=>v==null?'—':v5F(v,0),dr=(f.drops||[]).find(d=>d.key==='db_unsaved');
  box.innerHTML=`<b>站主檢查</b><span>批次 ${v5E(o.run_id||'—')}（${v5E(o.slot||'—')}）</span><span>未取得最新日線 ${n(o.not_examined)} 檔（日 K 過期 ${n(o.stale_skipped)}、盤中未收盤 ${n(o.unfinal_skipped)}，其餘為查無股票資料、抓不到日線或逾時）</span><span>掃描錯誤 ${n(o.scan_failed)}</span><span>日線初判抽驗 ${n(o.audited)} 檔、不一致 ${n(o.mismatch)}</span>${dr?`<span>未入帳或未推 ${n(dr.n)} 檔</span>`:''}${f.breakdown_ok?'':`<span>明細未顯示：${v5E(f.breakdown_note||'—')}</span>`}`;}
function s8K(s,d){
  const o=d&&d.ohlcv;if(!o||!o.closes)return `<div class="o-empty" style="min-height:260px"><b>${d==='loading'||!d?'K 線載入中…':'K 線資料不足'}</b><p>首次查詢這檔需要下載日線，約數秒。</p></div>`;
  const n=o.closes.length,N=Math.min(60,n),off=n-N,b=o.closes.slice(off).map((c,i)=>({o:+o.opens[off+i],h:+o.highs[off+i],l:+o.lows[off+i],c:+c,v:+(o.volumes[off+i]||0)}));
  const all=o.closes.map(Number),m20=all.map((_,i)=>i<19?null:all.slice(i-19,i+1).reduce((a,x)=>a+x,0)/20).slice(off);
  const lv=[[s.tp2,'目標 2','var(--chart-up)'],[s.tp1,'目標 1','var(--chart-up)'],[s.stop_loss,'停損','var(--chart-down)']].filter(x=>x[0]);
  const vals=[...b.map(x=>x.h),...b.map(x=>x.l),...lv.map(x=>+x[0]),s.entry_zone_low,s.entry_zone_high,...m20].filter(v=>v!=null&&isFinite(v)),lo=Math.min(...vals),hi=Math.max(...vals),rg=(hi-lo)||1,pd=rg*.04;
  const W=760,PX=660,y=v=>(8+(1-(v-(lo-pd))/(rg+2*pd))*220).toFixed(1),cx=i=>i*PX/N+PX/N/2,bw=Math.max(2,PX/N*.6),vmax=Math.max(1,...b.map(x=>x.v));   // 右側 100px 留給價位標籤
  let svg='';
  if(s.entry_zone_low&&s.entry_zone_high){const a=+y(Math.max(s.entry_zone_low,s.entry_zone_high)),z=+y(Math.min(s.entry_zone_low,s.entry_zone_high));svg+=`<rect x="0" y="${a}" width="${PX}" height="${Math.max(2,z-a).toFixed(1)}" fill="var(--acc-soft)"/>`;}
  svg+=lv.map(([v,t,c])=>`<path d="M0 ${y(v)}H${PX}" stroke="${c}" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>`).join('');
  /* 2026-12-04 設計觀察員 #11：價位標籤改放 HTML 疊層（SVG 被橫向拉伸，手機上文字只剩約 9px 且變形），並依序錯開至少 16px 不重疊 */
  const tg=lv.map(([v,t,c])=>({v,t,c,yy:+y(v)})).sort((p,q)=>p.yy-q.yy);for(let i=1;i<tg.length;i++)if(tg[i].yy-tg[i-1].yy<16)tg[i].yy=tg[i-1].yy+16;
  const tags=tg.map(x=>`<span style="position:absolute;right:0;top:${(Math.min(270,Math.max(8,x.yy))-9).toFixed(1)}px;font:500 11px/18px var(--sans);font-variant-numeric:tabular-nums;color:${x.c.replace("chart-","")};background:var(--s1);padding:0 4px;border-radius:4px;white-space:nowrap">${x.t}　${v5F(x.v)}</span>`).join('');
  svg+=b.map((x,i)=>{const col=kUp(x.o,x.c,i?b[i-1].c:null)?'var(--chart-up)':'var(--chart-down)',t=+y(Math.max(x.o,x.c)),bt=+y(Math.min(x.o,x.c)),vh=x.v/vmax*36;return `<path d="M${cx(i).toFixed(1)} ${y(x.h)}V${y(x.l)}" stroke="${col}" vector-effect="non-scaling-stroke"/><rect x="${(cx(i)-bw/2).toFixed(1)}" y="${t}" width="${bw.toFixed(1)}" height="${Math.max(1,bt-t).toFixed(1)}" fill="${col}"/><rect x="${(cx(i)-bw/2).toFixed(1)}" y="${(278-vh).toFixed(1)}" width="${bw.toFixed(1)}" height="${vh.toFixed(1)}" fill="${col}" opacity=".28"/>`;}).join('');
  svg+=`<path d="${m20.map((v,i)=>v==null?'':(m20[i-1]==null?'M':'L')+cx(i).toFixed(1)+','+y(v)).join('')}" fill="none" stroke="var(--amber)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>`;
  return `<div style="position:relative"><svg viewBox="0 0 ${W} 280" preserveAspectRatio="none" style="display:block;width:100%;height:280px" role="img" aria-label="${v5E(s.name)} 近 ${N} 日 K 線與進出場價位">${svg}</svg>${tags}</div>
    <div style="display:flex;gap:14px;flex-wrap:wrap"><span class="o-leg"><i style="height:8px;width:14px;background:var(--acc-soft);box-shadow:inset 0 0 0 1px var(--acc)"></i>進場區間 ${v5F(s.entry_zone_low)}–${v5F(s.entry_zone_high)}</span><span class="o-leg"><i style="background:var(--amber)"></i>20 日均線</span></div>`;
}
/* ★ 2026-12-02 Codex 實作規劃 U2 [11]：訊號卡標明「怎麼發布的」——08:20 綜合定案／08:55 備援定案／盤後掃描，
   以及給哪一個交易日進場，避免把觀察名單、備援與正式訊號混讀。缺欄位（舊資料）就不顯示。 */
function s8Pub(s){
  const sl=String(s.scan_slot||'');let t='';
  if(sl==='0820')t='08:20 正式定案';else if(sl.startsWith('fallback'))t=document.documentElement.classList.contains('is-owner')?'08:55 備援定案':'盤前正式定案';else if(sl==='final')t='盤前正式定案';else if(sl==='1630')t='盤後正式訊號';else if(sl)t=sl+' 時段發出';
  const tg=s.target_session?`進場日 ${v5E(s.target_session)}`:'';
  const parts=[t&&('<b>'+v5E(t)+'</b>'),tg].filter(Boolean);
  return parts.length?parts.join('　')+'　':'';
}
/* 部位計算（會員自行輸入資金；只存在這台裝置，不送伺服器） */
function s8Cap(){try{const v=+(localStorage.getItem('s8Cap')||'');return v>0&&v<1e12?v:null;}catch(e){return null;}}
function s8CapSet(v){const n=+String(v||'').replace(/[,\s]/g,'');try{if(n>0&&n<1e12)localStorage.setItem('s8Cap',String(Math.round(n)));else localStorage.removeItem('s8Cap');}catch(e){}try{s8Draw();}catch(e){}}
var _s8Risk={pct:null,st:0};
function s8RiskPct(){
  if(_s8Risk.st===0){_s8Risk.st=1;fetch('/api/public/summary',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(j=>{const v=j&&j.risk?+j.risk.per_trade_pct:NaN;_s8Risk.pct=v>0?v:null;_s8Risk.st=2;if(_s8Risk.pct!=null){try{s8Draw();}catch(e){}}}).catch(()=>{_s8Risk.st=0;});}
  return _s8Risk.pct;
}
function s8Draw(){
  const bar=document.getElementById('s8-bar'),el=document.getElementById('s8-body');if(!el||!_x8.s)return;
  const {st,sg,pf}=_x8.s,act=(st&&st.active_signals)||[],t=x7Today();
  const byD={};sg.forEach(r=>{const d=x8Date(r.generated_at);(byD[d]=byD[d]||[]).push(r);});
  act.forEach(r=>{const d=x8Date(r.generated_at);byD[d]=byD[d]||[];if(!byD[d].some(x=>x.ticker===r.ticker))byD[d].push(r);});
  const _na0=_x8.s.sgErr&&!(st&&(!_x8.sd||_x8.sd===t||_x8.sd===x8Date((act[0]||{}).generated_at)));      /* 沒讀到那一天的紀錄：檔數是未知，不是 0 */
  const days=Object.keys(byD).filter(Boolean).sort().slice(-5);if(_x8.sd&&!days.includes(_x8.sd))days.push(_x8.sd);days.sort();
  const dayList=(_x8.sd===x8Date((act[0]||{}).generated_at)&&act.length?act:(byD[_x8.sd]||[])).slice().sort((a,b)=>(b.score||0)-(a.score||0));
  const a=(st&&st.scan_audit)||{},h=((st&&st.scan_history)||[])[0]||{};
  /* ★ 2026-12-02 外行人檢查：訊號頁頁首先給「今天正式訊號」的唯一結論（與總覽同一個來源 today_final），再列掃描細節 */
  /* 2026-12-08 Codex 第 4 輪：today_final 不是今天的（/api/state 讀取失敗沿用舊快取、跨日）就不用；只陳述發出結果 */
  const _tf0=(st&&st.today_final)||{},_tf=(_tf0.date&&_tf0.date!==x7Today())?{}:_tf0,_tfTxt=_tf.state==='done'?(_tf.sent==null||_tf.sent===''?'今日已定案（訊號檔數暫時無法讀取）':Number(_tf.sent)>0?`今日正式訊號 ${_tf.sent} 檔`:'今日已定案：沒有發出新訊號')
    :_tf.state==='closed'?'今天休市':_tf.state==='pending'?'今日 08:20 定案（尚未到時間）':_tf.state==='running'?'08:20 定案進行中':_tf.state==='missing'?'今日正式定案未完成':_tf.state==='none'?'今日沒有正式訊號':'';
  {const n=dayList.length,b=dayList.filter(x=>x.direction==='buy').length;pgSay('signals',_tfTxt||_x8.sd?hdK(_tfTxt?v5E(_tfTxt):ovWd(_x8.sd),_x8.sd&&!_na0?[[`${ovWd(_x8.sd)}訊號`,n,'','檔'],n&&['做多',b,'','檔'],n&&['做空',n-b,'','檔']]:[]):'');}
  bar.innerHTML=`<span class="o-mt">${st&&st.last_scan_time?'最近掃描 '+v5E(toTaipeiStr(st.last_scan_time)||''):st?'尚未掃描':'掃描時間 —'}${a.duration_sec>=60?'　耗時 '+v5F(a.duration_sec/60,1)+' 分':''}</span>
    ${days.length<2?'':`<div class="r7-dts">${days.map(d=>`<button class="r7-dt${d===_x8.sd?' on':''}" onclick="s8Pick('${d}',0)" style="position:relative">${+d.slice(8)}<small>週${x7Wk(d)}</small>${(byD[d]||[]).length?`<span class="s8-c">${(byD[d]||[]).length}</span>`:''}</button>`).join('')}</div>`}`;
  // 篩選漏斗
  // ★ 2026-11-11 LIVE07：批次綁定誠實化——漏斗前三階段來自 scan_audit(a)、後兩階段來自
  // scan_history 最新一筆(h)、訊號卡來自選定批次(_x8.sd)，三者可能不同批。
  // ★ 2026-11-12 scan_run_id 完整版（缺口補齊）：三源都有 run_id 時按 run_id 確定性綁定；
  // 任一缺（舊資料）才退回日期啟發式。訊號卡 run_id 取自本批訊號的 scan_run_id（新掃描起記錄）。
  const aRid=a.run_id||null,hRid=h.run_id||null;
  const sigRid=(dayList.find(x=>x.scan_run_id)||{}).scan_run_id||null;
  const hMatch=(aRid&&hRid)?aRid===hRid:((!a.date||!h.scan_date)||String(h.scan_date)===String(a.date));
  const cardMatch=(aRid&&sigRid)?aRid===sigRid:null;   // null＝無法確定（任一側無 run_id）
  /* ★ 2026-12-08 篩選漏斗完善：後端 scan_funnel 以同一 run_id 對帳後才給各階段與各關卡淘汰數；
     對不上的格子是 null（顯示「—」），不拿別批湊。沒有 scan_funnel（舊後端）才退回舊欄位。 */
  const F=(st&&st.scan_funnel&&Array.isArray(st.scan_funnel.stages)&&st.scan_funnel.stages.length===5)?st.scan_funnel:null;
  /* 審查 12/08：新後端有 scan_funnel 欄位但組裝失敗（null）時，不退回舊欄位拿別批數字湊——候選、最終顯示「—」 */
  const _fNew=!F&&!!st&&('scan_funnel' in st);window._s8FDate=F?(F.date||''):undefined;window._s8FRid=F?(a.run_id||null):null;   /* 有批次代號就用代號比對（Codex 第 2 輪） */
  const fn=F?F.stages.map(x=>[v5E(x.label),x.n==null?null:Number(x.n),v5E(x.note||'')])
    :_fNew?[['全市場',a.universe,'上市櫃股票清單'],['取得最新日線',a.examined,'日 K 是應有的最新交易日'],['日線初判通過',a.passed,'只看日線：方向成立、分數接近門檻'],['候選訊號',null,'暫時無法確認'],['最終訊號',null,'暫時無法確認']]
    :[['全市場',a.universe,'上市櫃股票清單'],['取得最新日線',a.examined,'日 K 是應有的最新交易日'],['日線初判通過',a.passed,'只看日線：方向成立、分數接近門檻'],['候選訊號',h.signals_found,'完整評分達門檻並通過技術關卡'],['最終訊號',h.signals_sent,'通過全部關卡與名額、資金上限']];
  const mx=Math.max(1,...fn.map(f=>f[1]||0)),nb=dayList.filter(x=>x.direction==='buy').length,last20=Object.keys(byD).filter(d=>d>=x7Add(t,-28)),avg=last20.length?last20.reduce((s2,d)=>s2+byD[d].length,0)/Math.max(1,last20.length):null;
  /* ★ 2026-12-03（第一眼觀察員）：批次代號（run_id）是內部除錯資訊，只給站主看；會員看白話說明 */
  const _own=document.documentElement.classList.contains('is-owner');
  const batchNotes=!_own?[
    (cardMatch===false||(cardMatch===null&&dayList.length>0&&a.date&&String(a.date).slice(0,10)!==String(_x8.sd)))?`漏斗是最近一次掃描${a.date?'（'+v5E(a.date)+'）':''}的統計；下方訊號卡是 ${v5E(_x8.sd)} 定案的訊號，兩者不是同一次掃描`:'',
    (!hMatch&&!F&&!_fNew)?'「候選／最終」兩格與前三格不是同一次掃描的數字，僅供參考':''
  ].filter(Boolean):[
    // 卡片 vs 漏斗：run_id 可判定時以 run_id 為準（同批不再因日期字串格式誤報）；無 run_id 退回日期
    cardMatch===false?`漏斗為掃描批次 ${v5E(aRid)}；下方訊號卡屬另一批次 ${v5E(sigRid)}，兩者非同一批`
      :(cardMatch===null&&dayList.length>0&&a.date&&String(a.date).slice(0,10)!==String(_x8.sd))?`漏斗為最近一次掃描（${v5E(a.date)}）；下方訊號卡為 ${v5E(_x8.sd)} 批次，兩者非同一批（舊資料無 run_id，依日期判斷）`:'',
    (!hMatch&&!F&&!_fNew)?(aRid&&hRid?`「候選/最終」屬批次 ${v5E(hRid)}，與前三階段（${v5E(aRid)}）非同一批，僅供參考`
      :`「候選/最終」來自 ${v5E(h.scan_date)} 掃描，與前三階段（${v5E(a.date)}）非同一批，僅供參考`):''
  ].filter(Boolean);
  const _fRole=F?(F.role==='preview'?'觀察名單場次（08:20 才定案）':F.role==='final'?'08:20 綜合定案場次':''):'';
  const _fBar=(f,i)=>{const v=f[1],na=v==null,z=v===0,r=na||z?0:v/mx;
    return `<div class="s8-fs${i===4?' last':''}${na?' na':''}${z?' zero':''}"><div class="bx"><b>${na?'—':v5F(v,0)}</b><i class="bn"><u style="width:${(r*100).toFixed(2)}%"></u></i></div><span><b>${f[0]}</b><br><small>${f[2]}</small></span></div>`;};
  const _fdSum=F&&Array.isArray(F.drops)?F.drops.reduce((x,d)=>x+(Number(d.n)||0),0):0,_fdMx=F&&Array.isArray(F.drops)?Math.max(1,...F.drops.map(d=>Number(d.n)||0)):1;
  const _fCand=F?F.stages[3].n:null;
  const _fd=!F?(_fNew?'<div class="s8-fdn">各關卡明細：—</div>':''):(F.breakdown_ok&&Array.isArray(F.drops))
    ?(F.drops.length?`<details class="s8-fd"${window._s8FdOpen?' open':''} ontoggle="window._s8FdOpen=this.open"><summary>候選訊號在哪一關被篩掉（${F.drops.length} 關，共 ${v5F(_fdSum,0)} 檔）</summary><div class="s8-fdl">${F.drops.map(d=>`<div class="s8-fdr"><div class="t"><b>${v5E(d.label)}</b><small>${v5E(d.note||'')}</small></div><span>${v5F(d.n,0)} 檔</span><i style="width:${((Number(d.n)||0)/_fdMx*100).toFixed(1)}%"></i></div>`).join('')}</div></details>`
      :(_fCand>0?'<div class="s8-fdn">候選訊號全部通過後續關卡</div>':''))
    :`<div class="s8-fdn">各關卡明細：—${_own&&F.breakdown_note?'（'+v5E(F.breakdown_note)+'）':''}</div>`;   /* 審查 12/08：對不上一律顯示「—」；原因只給站主 */
  const fnC=v5Card('o-c12','篩選漏斗',a.date?`${v5E(a.date)} 掃描${aRid&&_own?'　run '+v5E(aRid):''}${_fRole?'　'+_fRole:''}　全市場依序通過各道條件`:'最近一次盤後掃描',((F||_fNew)?fn[0][1]!=null:fn.every(f=>f[1]!=null))?`<div class="s8-fn">${fn.map(_fBar).join('')}</div>${_fd}${_own&&F?'<div id="s8-fops" class="s8-fops"></div><div id="s8-why-at"></div>':''}`:!st?failBox('掃描紀錄暫時無法讀取','這不代表沒有掃描。','s8Load()'):v5Empty('還沒有掃描紀錄','每個交易日從前一晚 16:30 到當天 08:20 共掃描 5 次，完成後顯示各階段檔數。'),
    `<div class="o-row" style="gap:8px;flex-wrap:wrap">${_na0?'<span class="o-tag">訊號檔數 —</span>':`<span class="o-tag up">多 ${nb}</span><span class="o-tag">空 ${dayList.length-nb}</span>`}${avg!=null?`<span class="o-tag">近期平均 ${v5F(avg,1)} 檔／日</span>`:''}</div>${batchNotes.length?`<div style="font-size:11px;color:var(--warn);margin-top:6px">${batchNotes.map(n=>''+n).join('<br>')}</div>`:''}`);
  // 主訊號卡
  const s=dayList[Math.min(_x8.si,dayList.length-1)];
  let main,calc;
  if(!s){
    // ★ LIVE07：0 訊號也明示原因（今日掃描已跑完沒選出 vs 尚未掃描），並指向仍在追蹤的舊訊號
    /* 審查 12/08：a.date 是「日期 時:分」，原本整串比日期永遠不相等；改用頁首同一個「今日是否已定案」判斷，兩處說法一致 */
    /* Codex 第 3 輪：只陳述已確認的定案結果——發出 0 檔才說「沒有發出新訊號」；檔數 >0 或無法讀取時不說成沒有訊號；
       不引用漏斗的檔數（定案狀態沒有批次代號，可能和漏斗不是同一批），只指向上方漏斗 */
    const scannedToday=_tf.state==='done',_sn=(_tf.sent==null||_tf.sent==='')?null:Number(_tf.sent),_trk='既有訊號仍持續追蹤（見下方近期訊號追蹤）。';
    /* 上方漏斗是今天的定案場次才指向它（Claude 審查：備援定案時上方可能是觀察名單場次） */
    const _fp=(F&&F.role==='final'&&F.breakdown_ok&&String(a.date||'').slice(0,10)===t)?'各關卡的檔數見上方篩選漏斗。':'';
    const [ttl,why]=_x8.s.sgErr&&_x8.sd!==t?['訊號紀錄暫時無法讀取','資料庫這次沒有回應，不代表沒有發出訊號。'+reBtn]:_x8.sd!==t?['這一天沒有訊號紀錄','這一天沒有發出訊號的紀錄；可以看看下方近期訊號的追蹤結果。']
      :_tf.state==='closed'?['今天休市','今天休市，不發新訊號；'+_trk]
      :(_tf.state==='unknown'||!_tf.state)?['今日訊號暫時無法確認','今日定案狀態暫時無法讀取；'+_trk+reBtn]
      :!scannedToday?['今日沒有新訊號','今日尚未定案（每交易日 08:20 綜合定案；前一晚的掃描只是觀察名單，不是正式訊號）；'+_trk]
      :_sn===0?['今日沒有新訊號','今日已定案，沒有發出新訊號；'+_fp+_trk]
      :_sn>0?['訊號清單暫時無法讀取',`今日已定案、發出 ${v5F(_sn,0)} 檔正式訊號，但訊號清單暫時無法讀取。`+reBtn]
      :['今日訊號暫時無法確認','今日已定案，但訊號檔數與清單暫時無法讀取；'+_trk+reBtn];
    main=`<section class="o-card o-c8"><div class="o-cb">${v5Empty(ttl,why)}</div></section>`;calc=`<section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>部位計算</h2><span class="o-mt">有訊號時依風險設定自動計算</span></div></div><div class="o-cb"><div class="o-lbl">—</div></div></section>`;}
  else{const code=s.code||String(s.ticker||'').split('.')[0],buy=s.direction==='buy';if(!_x8.inst[code])s8Inst(code);
    const tabs=dayList.length>1?`<div class="o-tabs" style="flex-wrap:wrap">${dayList.map((x,i)=>`<button class="tab${i===_x8.si?' on':''}" onclick="s8Pick(null,${i})" title="${v5E(x.name)}"><span>${v5E(x.name)}</span></button>`).join('')}</div>`:'';
    const cm=(Array.isArray(s.conditions_met)?s.conditions_met:[]),cf=(Array.isArray(s.conditions_fail)?s.conditions_fail:[]);
    const conds=cm.length||cf.length?`<details class="s8-cd"${window._s8CdOpen?' open':''} ontoggle="window._s8CdOpen=this.open"><summary>觸發條件　${cm.length} / ${cm.length+cf.length} 通過${cf.length?'（'+cf.length+' 項未過）':''}</summary><div class="s8-cg">${cm.map(c=>`<div class="s8-cond"><span class="m">${TS_IC.ck}</span><span><b>${v5E(c)}</b></span></div>`).join('')}${cf.map(c=>`<div class="s8-cond"><span class="m no">${TS_IC.xs}</span><span><b>${v5E(c)}</b></span></div>`).join('')}</div></details>`:'';
    const chase=s.chase_level==='high'?`<div class="s8-note"><div><b>追高風險高</b>：離 20 日線 ${v5F(s.ext_atr,1)} ATR，建議分批或等回檔進場。</div></div>`:'';
    main=`<section class="o-card o-c8"><div class="o-ch"><div style="display:flex;align-items:center;gap:12px"><div><h2 style="font-size:17px">${v5E(s.name)} <span class="o-mono" style="font-size:13px;color:var(--t3);font-weight:500">${v5E(code)}${s.sector?'　'+v5E(s.sector):''}</span></h2><span class="o-mt">${s8Pub(s)}觸發 ${v5E(toTaipeiStr(s.generated_at)||'')}${s.expire_days?'　有效 '+s.expire_days+' 個交易日':''}</span></div></div><div class="o-row" style="gap:8px"><span class="o-tag solid-${buy?'up':'dn'}">${buy?'做多':'做空'} ${v5E(s.score)}</span><span class="o-lk" onclick="goToInstrument('${jsA(v5E(code))}')">個股研究</span></div></div>
      <div class="o-cb" style="display:flex;flex-direction:column;gap:16px">${tabs}<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap"><span class="o-big">${v5F(s.current_price)}</span>${v4oTag(s.change_pct)}<span style="font-size:12px;color:var(--t3)">${[s.vol_ratio!=null?'量比 '+v5F(s.vol_ratio,1)+'x':'',s.rsi_value!=null?'RSI '+v5F(s.rsi_value,0):'',s.adx_value!=null?'ADX '+v5F(s.adx_value,0):'',s.weekly_bias?'週線'+v5E({bullish:'偏多',bearish:'偏空',neutral:'中性'}[s.weekly_bias]||' '+s.weekly_bias):''].filter(Boolean).join('　')}</span></div><div data-plan></div>
      <div class="sg s8-sg">${s8K(s,_x8.inst[code])}</div>${conds}${chase}${s.reason_brief?`<div class="s8-note" style="background:var(--s2);color:var(--t2)"><div>${v5E(s.reason_brief)}</div></div>`:''}${s8ExpBlock(s,code)}</div></section>`;
    // ★ 2026-11-06 單位修正：/api/state 的 active 訊號有 suggested_shares（股數，優先用）；
    // /api/signals 的歷史訊號無，且其 suggested_lots 欄位實際存的是「股數」（非張數），故 fallback
    // 直接當股數，不可再 ×1000（原本 ×1000 會把歷史卡建議股數放大 1000 倍）。
    /* 第一眼審查 #12：會員看不到系統本金與股數（隱私），原本整塊顯示 0。改成「輸入你的資金即可試算」：
       股數＝⌊你的資金 × 單筆風險% ÷ 每股風險⌋（且投入金額不超過資金），單筆風險% 讀系統公開設定；資金只存在這台裝置。沒輸入就顯示 —，不寫 0。 */
    const sysBal=s.risk_twd&&s.risk_pct?s.risk_twd/(s.risk_pct/100):null,mineCalc=!sysBal,px=+s.current_price,stp=+s.stop_loss,rps=Math.abs(px-stp);
    const myCap=mineCalc?s8Cap():null,myPct=mineCalc?s8RiskPct():null;
    const bal=mineCalc?myCap:sysBal;
    const sh=mineCalc?(myCap&&myPct&&rps>0&&px>0?Math.min(Math.floor(myCap*myPct/100/rps),Math.floor(myCap/px)):null):(s.suggested_shares||(s.suggested_lots||0)),inv=sh!=null?px*sh:null;
    const g=tp=>tp?Math.abs(tp-px)*sh:null,rr=tp=>tp&&rps?Math.abs(tp-px)/rps:null;
    const fld=(k,v,c)=>`<div class="b7-fld"><span>${k}</span><b${c?` class="${c}"`:''}>${v}</b></div>`,out=(k,v,c,t)=>`<div class="s8-out"${t?` title="${t}"`:''}><span>${k}</span><b${c?` style="color:${c}"`:''}>${v}</b></div>`;
    /* 12/26 UX-9：進場、停損、目標、股數放在卡片最上面，數字和下方部位計算同一份 */
    const plan=`<div class="s8-plan">${[s.entry_zone_low&&s.entry_zone_high?['進場區間',v5F(Math.min(s.entry_zone_low,s.entry_zone_high))+'–'+v5F(Math.max(s.entry_zone_low,s.entry_zone_high))]:['進場參考（收盤）',v5F(px)],['停損',v5F(stp)],['目標 1',s.tp1?v5F(s.tp1):'—'],['試算股數',sh!=null?v5F(sh,0):'—']].map(([k,v])=>`<div><span>${k}</span><b>${v}</b></div>`).join('')}</div>`;
    main=main.replace('<div data-plan></div>',()=>plan);
    calc=`<section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>部位計算</h2><span class="o-mt">依系統風險設定計算</span></div></div><div class="o-cb" style="display:flex;flex-direction:column;gap:14px">
      <div style="display:flex;flex-direction:column;gap:6px">${mineCalc?`<label class="b7-fld" style="align-items:center"><span>你的資金（元）</span><input id="s8-cap" inputmode="numeric" autocomplete="off" placeholder="輸入即可試算" value="${myCap?myCap:''}" onchange="s8CapSet(this.value)" onkeydown="if(event.key==='Enter')s8CapSet(this.value)" style="width:130px;text-align:right;background:transparent;border:1px solid var(--line2);border-radius:8px;color:inherit;padding:4px 8px;font:inherit"></label>${fld('單筆風險上限',myPct!=null?v5F(myPct,1)+'% 資金':'—')}`:`${fld('帳戶資金',bal?v5F(bal,0):'—')}${fld('本筆風險（實算）',s.risk_pct!=null?v5F(s.risk_pct,1)+'%　'+v5F(s.risk_twd,0):'—')}`}${fld('進場價（收盤）',v5F(px))}${fld('停損價',v5F(stp),'')}</div>
      <div style="padding:16px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)"><div class="o-lbl">規則試算股數</div><div style="display:flex;align-items:baseline;gap:6px"><span style="font:500 40px/44px var(--sans);letter-spacing:-.03em">${sh!=null?v5F(sh,0):'—'}</span><span style="font-size:14px;color:var(--t2)">${sh!=null?'股'+(sh&&sh<1000?'（零股）':(!mineCalc&&s.suggested_lots)?'（'+v5F(s.suggested_lots,1)+' 張）':''):''}</span></div><div style="font-size:12px;color:var(--t2);margin-top:2px">${sh!=null?`每股風險 ${v5F(rps)} × ${v5F(sh,0)} ＝ ${v5F(rps*sh,0)}`:'輸入你的資金即可試算股數（每股風險 '+v5F(rps)+'）'}</div></div>
      <div>${out('投入金額',sh!=null?v5F(inv,0)+(bal?'　占 '+v5FP(inv/bal*100,0):''):'—')}${out('停損估算損失（進場至停損）',sh!=null?(rps*sh>0?'−':'')+v5F(rps*sh,0)+(bal?'　'+v5FP(rps*sh/bal*100,2):''):'—','var(--down)','按停損價估算：進場價−停損價×股數，未含手續費/稅與跳空；實際跳空時可能超過')}${s.tp1?out('目標 1　'+v5F(s.tp1),(sh!=null?'+'+v5F(g(s.tp1),0)+'　':'')+'風報比 1 : '+v5F(rr(s.tp1),1),'#ff7a74'):''}${s.tp2?out('目標 2　'+v5F(s.tp2),(sh!=null?'+'+v5F(g(s.tp2),0)+'　':'')+'風報比 1 : '+v5F(rr(s.tp2),1),'#ff7a74'):''}${s.roundtrip_cost?out('來回手續費＋稅',v5F(s.roundtrip_cost,0)):''}</div>
      <div class="o-lbl" style="color:var(--t2)">${s.target_session?`價位依進場日前一個交易日的收盤計算，最早於進場日 ${v5E(String(s.target_session).replace(/-/g,'/'))} 開盤成交`:'訊號收盤後才產生，最早只能下一個交易日開盤成交'}，開盤跳空時實際風報比會不同。</div>
      <div style="display:flex;gap:8px;align-items:center"><button class="btn lg s8-go" style="flex:1;background:#fff;color:#111113;border-color:#fff" onclick="goToInstrument('${jsA(v5E(code))}')">看個股研究</button><span class="s8-star">${wlStar(s.ticker)}</span></div></div></section>`;}
  // 2026-10-28：「接近觸發」名單沒有資料來源，移除該卡
  // 近期訊號追蹤
  const recA=sg.filter(r=>x8Date(r.generated_at)>=x7Add(t,-30)),rec=recA.slice(0,10),hold=recA.filter(r=>r.result==='pending').length;
  const recC=v5Card('o-c7','近期訊號追蹤',_x8.s.sgErr?'近 30 天　—':`近 30 天　${recA.length} 筆　持有中 ${hold}${recA.length>rec.length?`　列出最近 ${rec.length} 筆`:''}`,rec.length?`<div style="overflow-x:auto"><table class="r-t s8-t"><thead><tr><th>訊號日</th><th>股票</th><th>進場</th><th>現價／出場</th><th>報酬</th><th>狀態</th></tr></thead><tbody>${rec.map(r=>{const pnl=r.pnl_pct;return `<tr><td class="o-mono">${v5E(x8Date(r.generated_at).slice(5).replace('-','/'))}</td><td style="color:var(--ink)">${v5E(r.name)} <span class="o-mono" style="color:var(--t3)">${v5E(r.code||'')}</span></td><td>${v5F(r.entry_price||r.current_price)}</td><td>${v5F(r.close_price)}</td><td>${pnl!=null?`<span class="o-tag ${v5C(pnl)}">${v5SP(pnl,1)}</span>`:'—'}</td><td><span class="o-tag${r.result==='pending'?'" style="background:#e9f5f0;color:#1c7a5e':r.profit_flag===true?' up':r.profit_flag===false?' down':''}">${v5E(x8ResL(r.result,r.pnl_pct))}</span></td></tr>`;}).join('')}</tbody></table></div><div style="font-size:11px;color:var(--t3);margin-top:6px">出場事件（達目標／停損）不等於淨獲利：是否賺錢看「報酬」欄；追蹤中未結案者無已實現報酬，顯示「—」。</div>`:_x8.s.sgErr?failBox('訊號紀錄暫時無法讀取','這不代表沒有訊號。','s8Load()'):v5Empty('近 30 天沒有訊號',''),`<span class="o-lk" onclick="go('history')">全部紀錄</span>`);
  // 策略績效
  const P=pf||{},rt=P.recent_trades||[],mon={};rt.forEach(r=>{const m=x8Date(r.generated_at).slice(0,7);if(!m)return;mon[m]=mon[m]||{w:0,n:0};if(r.profit_flag!=null?r.profit_flag===true:x9Sgn(r)>0){mon[m].w++;}mon[m].n++;});
  const ms=Object.keys(mon).sort().slice(-12);
  const pfC=v5Card('o-c5','策略績效',`實際追蹤　已平倉 ${pf?(P.closed||0)+' 筆':'—'}`,(P.closed||0)>0?`<div style="display:flex;flex-direction:column;gap:16px"><div class="s8-k6"><div class="o-inset"><div class="o-stat">勝率<b>${v5FP(P.win_rate,1)}</b></div></div><div class="o-inset"><div class="o-stat">勝／負<b>${P.wins||0} / ${P.losses||0}</b></div></div><div class="o-inset"><div class="o-stat">盈虧比<b>${P.avg_loss?v5F(Math.abs(P.avg_win/P.avg_loss),2):(P.pl_ratio!=null?v5F(P.pl_ratio,2):'—')}</b></div></div>${P.total_pnl!=null?`<div class="o-inset"><div class="o-stat">總損益<b class="${v5C(P.total_pnl)}">${v5S(P.total_pnl)}</b></div></div>`:`<div class="o-inset"><div class="o-stat">累計報酬<b class="${v5C(v5EqRet(P))}">${v5EqRet(P)==null?'—':v5SP(v5EqRet(P),1)}</b></div></div>`}<div class="o-inset"><div class="o-stat">最大回撤<b class="down">${P.max_drawdown?'−'+v5FP(Math.abs(P.max_drawdown),1):'—'}</b></div></div><div class="o-inset"><div class="o-stat" title="逐筆夏普：每筆已平倉損益÷當時帳戶資金的平均÷標準差，未年化、未扣除無風險利率；少於 10 筆不計算">夏普值（逐筆、未年化）<b>${P.sharpe==null?'樣本不足':v5F(P.sharpe,2)}</b></div></div></div>
    ${ms.length?`<div><div class="o-lbl" style="margin-bottom:8px">月勝率</div><div style="display:flex;gap:6px;height:100px;align-items:flex-end">${ms.map(m=>{const r=mon[m].w/mon[m].n*100;return `<div style="flex:1;max-width:40px;display:flex;flex-direction:column;align-items:center;gap:4px" title="${m} ${mon[m].w}/${mon[m].n}"><i style="display:block;width:100%;height:${(r*.7).toFixed(1)}px;border-radius:4px 4px 2px 2px;background:${r>=60?'var(--ink)':'var(--s3)'}"></i><span style="font-size:11px;color:var(--t3)">${+m.slice(5)}月</span></div>`;}).join('')}</div><div style="font-size:11px;color:var(--t3);margin-top:8px">實色為勝率 ≥ 60% 的月份（依近期已平倉紀錄）</div></div>`:''}</div>`:!pf?failBox('績效暫時無法讀取','這不代表沒有已平倉訊號。','s8Load()'):v5Empty('樣本累積中',`目前追蹤中 ${P.total||0} 筆、尚無已平倉訊號。`),`<span class="o-lk" onclick="go('perf')">績效分析</span>`);
  el.innerHTML=(_x8.s.sgErr?`<div class="o-c12 x6-fail" role="status"><b>訊號紀錄這次讀取失敗</b><span>過去幾天的訊號可能沒有列出來。</span>${reBtn}</div>`:'')+(s?main+calc+s8SumCard()+fnC:s8SumCard()+fnC+main+calc)+recC+pfC+'<p class="rs-no o-c12" id="sig-ctx"></p>';   /* 12/26 UX-9：有訊號時訊號卡排最前面 */
  tsCtx().then(()=>setEl('sig-ctx',tsCtxLine(`　批次 ${v5E(_x8.sd||'—')}`,sigRid))).catch(()=>{});   /* 研究脈絡：策略版本、生效日、批次 */
  if(_own&&F)s8FunnelOps();
  if(_own)s8WhyMount();
}

// ---------- 持倉追蹤 ----------
async function h8Load(){
  const [ps,pf,hist,st,sm]=await Promise.all([x6Get('/api/positions',60e3),x6Get('/api/performance',120e3),x6Get('/api/index/history?months=14',600e3),x6Get('/api/state',30e3),x6Get('/api/public/summary',600e3)]);
  _x8.h={ps:ps||{},psErr:!ps,pf:pf||{},hist,st,rk:(sm&&sm.risk)||{}};h8Draw();
}
function h8Draw(){
  const el=document.getElementById('h8-body');if(!el||!_x8.h)return;
  if(_x8.h.psErr){el.innerHTML='<section class="o-card o-c12"><div class="o-lbl">持倉資料暫時無法讀取。'+reBtn+'</div></section>';return;}   /* 12/05：讀取失敗不顯示成沒有持倉 */
  const {ps,pf,hist,st,rk}=_x8.h,op=ps.open||[],cl=ps.closed||[],bal=ps.account_balance||x8Bal([...op,...cl,...(((st||{}).active_signals)||[])]),cap=(rk.portfolio_hard_cap_pct||15)/100;/* ★ LIVE03：組合風險比對 15% 組合風險警示門檻（OD-D05：只警示、不擋單；實際硬閘是未平倉風險上限） */
  const own=document.documentElement.classList.contains('is-owner'),sh=p=>{const v=x8Sh(p);return v==null&&own?0:v;},dir=p=>p.direction==='buy'?1:-1,hid=op.some(p=>sh(p)==null),sum=f=>hid?null:op.reduce(f,0),isL=p=>p.direction==='buy',sumW=(pr,f)=>{const o=op.filter(pr);return o.some(p=>sh(p)==null)?null:o.reduce(f,0);};
  // ★ 2026-11-11 LIVE02：帳戶口徑以後端 account 聚合為準（多單資產/空單名目/現金分開，不混為淨權益）。
  const acc=ps.account||{},pm=op.some(p=>p.last==null);   /* 12/05 NEW-08：取不到現價不拿進場價代替 */
  /* 12/09（Codex 第 6 輪）：後端有回這個欄位（含 null＝缺股數、缺價等資料不齊）就照後端，不在前端把缺股數當 0 股重算 */
  const aH=k=>Object.prototype.hasOwnProperty.call(acc,k);
  const mvLong=aH('long_market_value')?acc.long_market_value:pm?null:sumW(isL,(a,p)=>a+(+p.last)*sh(p));
  const shortNotional=aH('short_notional')?acc.short_notional:pm?null:sumW(p=>!isL(p),(a,p)=>a+(+p.last)*sh(p));
  const longCost=aH('long_cost')?acc.long_cost:op.some(p=>isL(p)&&p.entry==null)?null:sumW(isL,(a,p)=>a+(+p.entry)*sh(p));   /* 12/06：進場價缺值不當 0（會高估可用現金） */
  const un=aH('unrealized_pnl')?acc.unrealized_pnl:pm||op.some(p=>p.entry==null)?null:sum((a,p)=>a+((+p.last)-p.entry)*dir(p)*sh(p));
  const curRisk=aH('cur_risk')?acc.cur_risk:pm||op.some(p=>!p.stop)?null:sum((a,p)=>a+Math.max(0,((+p.last)-p.stop)*dir(p))*sh(p));
  const cost=longCost;  // 資金佔用以多單成本計（空單名目不佔現金）
  /* 2026-12-09 站主回報「現金 79 萬＋持股市值，跟權益曲線對不起來」：可用現金要加上已實現損益（後端 account.cash_available＝
     帳戶資金＋已實現損益合計−多單成本）。後端沒回（讀取失敗）就顯示「—」，不退回只扣成本的算法。 */
  const cashA=acc.cash_available!=null?acc.cash_available:null,realA=acc.realized_pnl_total,eqA=acc.equity_total;
  const m=x7Today().slice(0,7),rl=cl.filter(p=>x8Date(p.closed_at||p.generated_at).slice(0,7)===m),rsum=rl.reduce((a,p)=>a+(p.pnl_twd||0),0),rw=rl.filter(p=>x9Sgn(p)>0).length,rlo=rl.filter(p=>x9Sgn(p)<0).length,rTwd=x9HasTwd(rl);
  const nL=acc.n_long!=null?acc.n_long:op.filter(p=>p.direction==='buy').length,nS=acc.n_short!=null?acc.n_short:op.filter(p=>p.direction!=='buy').length;
  const kpi=(l,v,s,c)=>`<div><div class="o-lbl">${l}</div><div class="h8-v ${c||''}">${v}</div><div class="h8-s">${s}</div></div>`;
  const mvSub=`多單 ${nL} 檔${bal&&longCost!=null?'　資金使用率 '+v5FP(longCost/bal*100,0):''}${nS&&shortNotional!=null?'　空單名目 '+v5F(shortNotional,0):''}`;
  const ks=`<section class="o-card o-c12 h8-ks" aria-label="帳戶概況">${kpi('帳戶淨值',eqA!=null?v5F(eqA,0):'—',bal?`起始資金 ${v5F(bal,0)}${realA!=null?'　已實現 '+v5S(realA):''}${eqA!=null?'　'+v5SP((eqA/bal-1)*100,1):''}`:'系統設定的帳戶資金',eqA!=null&&bal?v5C(eqA-bal):'')}${kpi('持股市值（多單）',v5F(mvLong,0),mvSub)}${/* 2026-12-06：多單成本未知（股數隱藏或缺值）時不當成 0，可用現金顯示「—」 */kpi('可用現金',cashA!=null?(cashA>=0?v5F(cashA,0):'超出 '+v5F(-cashA,0)):'—',cashA!=null&&cashA<0?'多單成本已超過帳戶資金':longCost==null&&bal?'多單成本暫時無法計算':cashA==null&&bal?'已實現損益暫時無法讀取':'起始資金＋已實現損益−多單成本（空單名目不佔現金）',cashA!=null&&cashA<0?'up':'')}${kpi('未實現損益',v5S(un),cost&&un!=null?`<span class="o-tag ${v5C(un)}">${v5SP(un/cost*100,2)}</span>`:pm?`${op.filter(p=>p.last==null).length} 檔暫時取不到現價`:'',v5C(un))}${kpi('組合風險',bal&&curRisk!=null?v5FP(curRisk/bal*100,2):'—',`上限 ${v5FP(cap*100,0)}`)}${kpi('本月已實現',rTwd?v5S(rsum):'—',`本月出場 ${rl.length} 筆，獲利 ${rw}、虧損 ${rlo}`,rTwd?v5C(rsum):'')}</section>`;
  {const nr=op.filter(p=>p.cushion_pct!=null).sort((a,b)=>a.cushion_pct-b.cushion_pct)[0],hit=op.filter(p=>p.breached).length;
    pgSay('positions',!op.length?'目前沒有追蹤中的部位':hdK('',[['追蹤中',op.length,'','檔'],hit&&['已觸及停損、待確認',`<span style="color:var(--alert)">${hit}</span>`,'','檔'],nr&&['最接近停損',v5E(nr.name||nr.code||''),'','尚餘 '+v5FP(nr.cushion_pct,1)]]));}
  if(!op.length){
    const act=((st||{}).active_signals)||[];
    el.innerHTML=ks+`<section class="o-card o-c8"><div class="o-cb">${v5Empty('目前沒有追蹤中的部位','訊號成立後，系統會依訊號價位與建議張數自動追蹤停損、目標與組合風險。')}${act.length?`<div style="margin-top:16px"><div class="o-lbl" style="margin-bottom:6px">今日訊號</div>${act.slice(0,3).map((s,i)=>`<div class="o-row2" style="align-items:center"><span style="flex:1;font:600 14px/18px var(--sans)">${v5E(s.name)} ${v5E(s.code||'')}<small style="display:block;font:400 11px/15px var(--sans);color:var(--t3)">${s.suggested_shares!=null?(+s.suggested_shares).toLocaleString()+' 股　':''}停損 ${v5F(s.stop_loss)}</small></span><button class="btn sm" onclick="go('signals')">查看</button></div>`).join('')}</div>`:`<div style="display:flex;justify-content:center;margin-top:12px"><button class="btn primary" onclick="go('signals')">看今日訊號</button></div>`}</div></section>
      <section class="o-card o-dark o-c4"><div class="o-ch"><div><h2>風險設定</h2><span class="o-mt">系統實際使用</span></div></div><div class="o-cb" style="display:flex;flex-direction:column;gap:6px"><div class="b7-fld"><span>帳戶資金</span><b>${bal?v5F(bal,0):'—'}</b></div><div class="b7-fld"><span>單筆預算</span><b>${rk.per_trade_pct!=null?rk.per_trade_pct+'%':'—'}</b></div><div class="b7-fld"><span>未平倉風險上限（實際硬閘）</span><b>${(rk.open_risk_cap_pct??rk.daily_new_pct)!=null?(rk.open_risk_cap_pct??rk.daily_new_pct)+'%':'—'}</b></div><div class="b7-fld"><span>組合風險警示（不擋單）</span><b>${rk.portfolio_hard_cap_pct!=null?rk.portfolio_hard_cap_pct+'%':'—'}</b></div><div style="font-size:11px;color:var(--t2);margin-top:4px">參數版本 ${rk.config_version?v5E(rk.config_version):'未取得'}${rk.effective_at?'（風控上限生效日 '+v5E(rk.effective_at)+'）':''}；歷史訊號依產生當時參數判讀</div></div></section>`+h8Trades(cl);
    return;
  }
  const f=_x8.hf||'all',rows=op.filter(p=>f==='win'?(p.r_now??p.pnl_now_pct??0)>0:f==='loss'?(p.r_now??p.pnl_now_pct??0)<0:true);
  // ★ 2026-11-11 LIVE01：現價已到/穿越停損＝「已觸停待確認」（盤後才正式結算），與「近停損」分開。
  const stt=p=>p.breached?['已觸停待確認','alert']:p.last==null?[!p.stop?'現價暫缺，缺停損價':'現價暫缺',!p.stop?'alert':'warn']:!p.stop?['缺停損價','alert']:(p.cushion_pct!=null&&p.cushion_pct<3?['接近停損','alert']:p.stop_suggest?['可上移停損','warn']:(p.r_now||0)>=1?['獲利 ≥ 1R','up']:['持有中','']);
  const tbl=v5Card('o-c8','持倉明細','位置圖：左端停損、右端目標 1；細線為進場價，粗線為現價',`<div style="overflow-x:auto"><table class="r-t h8-t"><thead><tr><th>股票</th><th>股數</th><th>進場</th><th>現價</th><th>損益</th><th>停損－目標</th><th>持有</th><th>狀態</th></tr></thead><tbody>${rows.map((p,i)=>{const pl=sh(p)==null||p.last==null?null:p.entry==null?null:((+p.last)-p.entry)*dir(p)*sh(p),[s,c]=stt(p);return `<tr onclick="goToInstrument('${jsA(v5E(p.code))}')" tabindex="0" onkeydown="rowKey(event)" style="cursor:pointer"><td><span style="display:inline-flex;align-items:center;gap:8px"><span style="font-weight:500;color:var(--ink)">${v5E(p.name)}<small style="display:block;font:400 11px var(--mono);color:var(--t3)">${v5E(p.code)}　${p.direction==='buy'?'多':'空'}</small></span></span></td><td>${v5F(x8Sh(p),0)}</td><td>${x9Px(p.entry)}</td><td>${v5F(p.last)}${p.last!=null&&p.last_date&&p.last_date!==x7Today()?`<small style="display:block;font-size:11px;color:var(--t3)">${v5E(String(p.last_date).slice(5).replace('-','/'))} 收盤</small>`:''}</td><td><span class="${v5C(pl)}" style="display:block;font-weight:500">${v5S(pl)}</span><span class="${v5C(p.pnl_now_pct)}" style="font-size:11px">${p.pnl_now_pct==null?'':v5SP(p.pnl_now_pct,2)}${p.r_now==null?'':'　'+v5S(p.r_now,2)+'R'}</span>${p.ex_rights?'<small style="display:block;font-size:11px;color:var(--t3)">持有期間除權息過，未計股利</small>':''}</td><td style="min-width:150px">${p.stop==null&&p.tp1==null?'—':`<div class="h8-prg">${p.entry_mark==null?'':`<b style="left:${Math.max(0,Math.min(100,p.entry_mark*100)).toFixed(0)}%"></b>`}${p.progress==null?'':`<i style="left:${Math.max(0,Math.min(100,p.progress*100)).toFixed(0)}%"></i>`}</div><div style="display:flex;justify-content:space-between;margin-top:6px;font:400 11px/12px var(--mono)"><span class="down">${x9Px(p.stop)}</span><span class="up">${x9Px(p.tp1)}</span></div>`}</td><td>${p.days_held==null?'—':p.days_held+' 天'}</td><td><span class="o-tag ${c}">${s}</span></td></tr>`;}).join('')}</tbody></table></div>`,
    `<div class="o-tabs">${[['all','全部 '+op.length],['win','獲利 '+op.filter(p=>(p.r_now??p.pnl_now_pct??0)>0).length],['loss','虧損 '+op.filter(p=>(p.r_now??p.pnl_now_pct??0)<0).length]].map(([k,n])=>`<button class="tab${k===f?' on':''}" onclick="_x8.hf='${k}';h8Draw()">${n}</button>`).join('')}</div>`);
  const rp=bal&&curRisk!=null?curRisk/bal*100:null,al=[];op.forEach(p=>{if(p.breached)al.push(['!','#ff7a74',`${p.name||''} 現價 ${v5F(p.last)} 已觸/穿越停損 ${x9Px(p.stop)}（穿越 ${v5FP(p.breach_pct,1)}），待盤後結算確認`]);else if(p.cushion_pct!=null&&p.cushion_pct<3)al.push(['','#ff7a74',`${p.name||''} 距停損 ${x9Px(p.stop)} 僅 ${v5FP(p.cushion_pct,1)}`]);if(p.stop_suggest)al.push(['','#e8c35a',`${escH(p.name)}：${escH(p.stop_suggest_why)}（${v5F(p.stop_suggest)}）`]);});
  const rkC=v5Card('o-c4 o-dark','風險監控','以停損價計算的潛在虧損',`<div style="display:flex;flex-direction:column;gap:16px"><div><div style="display:flex;justify-content:space-between;align-items:baseline"><span style="font:500 30px/34px var(--sans);letter-spacing:-.03em">${rp!=null?v5FP(rp,2):'—'}</span><span style="font-size:12px;color:var(--t2)">組合風險　警示門檻 ${v5FP(cap*100,0)}</span></div><div class="o-bar" style="height:8px;margin-top:10px;background:#2a2a2e"><i style="flex:${Math.min(rp||0,cap*100)};background:${(rp||0)>=cap*100?'#ff7a74':'#fff'}"></i><i style="flex:${Math.max(0,cap*100-(rp||0))}"></i></div><div style="font-size:12px;color:var(--t2);margin-top:8px">若全部從現價觸及停損，估計虧損 <b style="color:#fff">${curRisk!=null?v5F(curRisk,0)+' 元':'—'}</b><br><span style="font-size:11px">基準：（現價 − 停損價）× 股數，未含手續費/稅；跳空或流動性不足時實際損失可能超過，非實損上限</span>${rk.effective_at?`<br><span class="own-only" style="font-size:11px">風控上限自 ${v5E(rk.effective_at)} 起適用</span>`:''}</div></div>
    <div><div class="o-lbl" style="margin-bottom:8px">各部位風險占比</div>${op.map(p=>{const r=sh(p)==null||p.last==null||!p.stop?null:Math.max(0,((+p.last)-p.stop)*dir(p))*sh(p),w=curRisk&&r!=null?r/curRisk*100:null;return `<div class="h8-rk">${nm2(p.name)}<div class="o-bar" style="height:6px;background:#2a2a2e"><i style="flex:${w||0};background:#fff"></i><i style="flex:${100-(w||0)}"></i></div><span class="o-mono">${v5FP(w,0)}</span></div>`;}).join('')}</div>
    <div><div class="o-lbl" style="margin-bottom:8px">提醒</div>${al.length?al.slice(0,4).map(([i,c,t2])=>`<div class="h8-al" style="--ac:${c}"><span>${v5E(t2)}</span></div>`).join(''):'<div class="h8-al"><span>目前沒有需要處理的部位</span></div>'}</div></div>`);
  // 權益曲線：系統追蹤資金 vs 加權指數（同期間，起點＝100）
  const eq=(pf.equity_curve||[]).filter(x=>x&&x.date&&x.balance),eqB=x9Eq(pf,hist);   /* 12/28：和績效頁同一張圖（兩條線共用同一條日期軸、有刻度） */
  // ★ 2026-11-11 P2-D B05（圖表比較）：同期基準（起點=100）＋費後口徑＋最大回撤一起可讀；
  //   回撤取自績效彙總（不前端重算指標）；基準只疊同期間（H.filter(p=>p.d>=d0)），不同期間不疊加。
  const eqC=v5Card('o-c8','權益曲線',eq.length?`${(d=>d?v5E(d)+' 起，':'')((eq.find(x=>/^\d{4}-\d{2}-\d{2}/.test(String(x.date||'')))||{}).date)}起始日為 100，和加權指數同期比較。只計已平倉的已實現損益，已扣估列的滑價、手續費、證交稅（放空另含借券費）。最大回撤 ${!((pf.closed||0)>0)?'—':pf.max_drawdown!=null?(Math.abs(pf.max_drawdown)<0.05?'0.0%':'−'+v5FP(Math.abs(pf.max_drawdown),1)):'未取得'}${pf.equity_curve_undated>0?`　另有 ${pf.equity_curve_undated} 筆平倉缺日期（${v5S(pf.equity_curve_undated_pnl)}），已計入已實現損益、未畫進曲線`:''}`:'',eqB);
  const cols=['var(--acc)','var(--gold)','var(--t2)','var(--t3)','var(--s3)'],items=op.map(p=>({n:p.name,v:hid?1:(p.last??p.entry)*sh(p),amt:hid||p.last==null?null:(+p.last)*sh(p)})).sort((a,b)=>b.v-a.v),cash=cashA!=null?Math.max(0,cashA):0,tot=items.reduce((a,x)=>a+x.v,0)+cash||1;
  const noPx=!hid&&op.some(p=>p.last==null&&p.entry==null);   /* 12/06 Codex：有部位現價與進場價都缺 → 無法算配置，不把它當 0% */
  const al2=noPx?v5Card('o-c4','持股配置','',v5Empty('暫時無法計算配置比例','有部位缺少現價與進場價。')):v5Card('o-c4','持股配置',hid?'依持倉檔數':(pm?'依市值（缺現價的部位以進場價估算占比）':'依市值')+(bal&&cost==null?'　現金未列（有部位缺進場價）':bal&&cashA==null?'　現金未列（已實現損益暫時無法讀取）':''),`<div style="display:flex;flex-direction:column;gap:12px"><div class="o-bar" style="height:14px">${items.map((x,i)=>`<i style="flex:${x.v};background:${cols[i%cols.length]}"></i>`).join('')}${cash?`<i style="flex:${cash};background:var(--s3)"></i>`:''}</div>${items.map((x,i)=>`<div class="o-row2" style="align-items:center"><i style="width:10px;height:10px;border-radius:3px;background:${cols[i%cols.length]};flex:none"></i><span style="flex:1;font-size:13px">${v5E(x.n)}</span><b style="font-weight:500">${v5F(x.amt,0)}</b><span class="o-tag">${v5FP(x.v/tot*100,0)}</span></div>`).join('')}${cash?`<div class="o-row2" style="align-items:center"><i style="width:10px;height:10px;border-radius:3px;background:var(--s3);flex:none"></i><span style="flex:1;font-size:13px">現金</span><b style="font-weight:500">${v5F(cash,0)}</b><span class="o-tag">${v5FP(cash/tot*100,0)}</span></div>`:''}</div>`);
  el.innerHTML=ks+tbl+rkC+eqC+al2+h8Trades(cl);
}
function h8Trades(cl){
  return v5Card('o-c12','交易紀錄','已結案的系統追蹤部位',cl.length?`<div style="overflow-x:auto"><table class="r-t s8-t"><thead><tr><th>訊號日</th><th>股票</th><th>方向</th><th>股數</th><th>進場</th><th>停損</th><th>損益</th><th>報酬</th><th>結果</th></tr></thead><tbody>${cl.map(p=>`<tr><td class="o-mono">${v5E(x8Date(p.generated_at).slice(5).replace('-','/'))}</td><td style="color:var(--ink)">${v5E(p.name)} <span class="o-mono" style="color:var(--t3)">${v5E(p.code||'')}</span></td><td><span class="o-tag solid-${p.direction==='buy'?'up':'dn'}">${p.direction==='buy'?'多':'空'}</span></td><td>${v5F(x8Sh(p),0)}</td><td>${x9Px(p.entry)}</td><td>${x9Px(p.stop)}</td><td class="${v5C(p.pnl_twd)}" style="font-weight:500">${v5S(p.pnl_twd)}</td><td>${p.pnl_pct!=null?`<span class="o-tag ${v5C(p.pnl_pct)}">${v5SP(p.pnl_pct,2)}</span>`:'—'}</td><td>${v5E(x8ResL(p.result,p.pnl_twd))}</td></tr>`).join('')}</tbody></table></div>`:v5Empty('還沒有結案紀錄',''),`<span class="o-lk" onclick="go('history')">全部紀錄</span>`);
}

/*owner-only:end*/
// ===== 2026-10-28 v9：績效分析／交易歷史／風險管理／停損分析／通知中心，沿用定稿卡片語言（o-card、h8-ks、r-t） =====
var _x9={hf:'all',hq:'',ef:'all'};
/*owner-only:start*/
const x9Res={tp1:['目標 1','up'],tp2:['目標 2','up'],tp3:['目標 3','up'],sl:['停損','down'],expired:['到期出場','']};
/* ★ LIVE06：出場事件標籤依『實際淨損益』上色（達目標≠淨獲利），非依事件型別；pnl 省略或 0/空時中性。 */
function x9ResTag(r,pnl){const x=x9Res[r],lab=r==='sl'&&pnl>0?'停損觸發出場（費後淨獲利）':x?x[0]:'追蹤中';const c=(pnl==null||pnl===0)?'':(pnl>0?'up':'down');return `<span class="o-tag ${c}">${lab}</span>`;}
const x9Kpi=(l,v,s,c)=>`<div><div class="o-lbl">${l}</div><div class="h8-v ${c||''}">${v}</div><div class="h8-s">${s||''}</div></div>`;
const x9Dt=s=>{const d=x8Date(s);return d?(d.slice(0,4)===x7Today().slice(0,4)?d.slice(5):d).replace(/-/g,'/'):'—';};   /* 不是今年的帶年份 */
function x9Pnl(t){return +(t.pnl_twd!=null?t.pnl_twd:(t.pnl||0))||0;}
/* 2026-12-03 外行人首測 #9：會員的回應不含金額（pnl_twd 已移除），原本用金額判斷獲利／虧損，會員看到「獲利 0　虧損 0」。
   正負改用金額，沒有金額就用報酬率；金額加總只在有金額時顯示。 */
function x9Sgn(t){const v=t.pnl_twd!=null?t.pnl_twd:(t.pnl_pct!=null?t.pnl_pct:t.pnl);return +v||0;}
function x9HasTwd(a){return (a||[]).some(t=>t&&t.pnl_twd!=null);}
function x9Eq(pf,hist){
  if(pf&&pf.equity_curve_basis==='unavailable')return v5Empty('資金曲線暫時無法讀取','已平倉紀錄讀取失敗。'+reBtn);
  const eq=(pf.equity_curve||[]).filter(x=>x&&x.date&&x.balance&&/^\d{4}-/.test(x.date));
  if(eq.length<2)return v5Empty('資金曲線累積中','已平倉訊號累積到兩筆以上後，這裡會畫出系統追蹤資金與加權指數的對照。');
  const H=(hist&&hist.series)||[],d0=eq[0].date,ix=H.filter(p=>p.d>=d0),b0=ix[0]&&ix[0].c,W=760,e0=(((pf.equity_curve||[]).find(x=>x&&typeof x.balance==='number'&&x.balance>0))||eq[0]).balance;
  const ev=eq.map(x=>x.balance/e0*100),bv=b0?ix.map(p=>p.c/b0*100):[],all=[...ev,...bv],lo=Math.min(...all),hi=Math.max(...all),rg=(hi-lo)||1;
  /* 2026-12-03：兩條線改用「同一條日期軸」（原本各自依點數平均分布，資金曲線一筆一點、指數一天一點，時間對不上） */
  const ts=s=>Date.parse(String(s).slice(0,10)+'T00:00:00Z'),t0=ts(d0),t1=Math.max(ts(eq[eq.length-1].date),ix.length?ts(ix[ix.length-1].d):0),span=Math.max(864e5,t1-t0),xd=s=>((ts(s)-t0)/span*W).toFixed(1);
  const y=v=>(10+(1-(v-lo)/rg)*200).toFixed(1),ln=(a,ds)=>a.map((v,i)=>(i?'L':'M')+xd(ds[i])+','+y(v)).join(' ');
  const eD=eq.map(x=>x.date),bD=ix.map(p=>p.d);
  if(bD.length&&ts(bD[bD.length-1])>ts(eD[eD.length-1])){ev.push(ev[ev.length-1]);eD.push(bD[bD.length-1]);}   /* 最後一筆結案後沒有新的結案＝資金不變，水平延伸到指數最新一天 */
  const eL=ln(ev,eD);
  /* 2026-12-04 設計觀察員 #11：加上 Y 軸刻度（起點＝100 的指數，上中下三條格線）與起訖日期；SVG 會被拉伸，所以文字放在 HTML 疊層 */
  const yt=[hi,(hi+lo)/2,lo].map(v=>v5F(v,(hi-lo)<10?1:0)),yp=['calc(4.5% - 9px)','calc(50% - 9px)','calc(95.5% - 9px)'];
  const ax=yt.map((t,i)=>`<span style="position:absolute;right:-48px;width:40px;text-align:right;top:${yp[i]};font-size:12px;line-height:18px;color:var(--t2);font-variant-numeric:tabular-nums">${t}</span>`).join('');
  const dx=`<div style="display:flex;justify-content:space-between;font-size:12px;color:var(--t2);margin:4px 48px 0 0;font-variant-numeric:tabular-nums"><span>${v5E(String(d0).slice(0,10))}</span><span>${v5E(String(eD[eD.length-1]).slice(0,10))}</span></div>`;
  return `<div style="position:relative;margin-right:48px"><svg viewBox="0 0 ${W} 220" preserveAspectRatio="none" style="display:block;width:100%;height:220px" role="img" aria-label="資金曲線與加權指數，起始資金等於 100，第一筆出場 ${v5E(d0)}"><path d="M0 10H${W} M0 110H${W} M0 210H${W}" stroke="var(--line)" vector-effect="non-scaling-stroke"/>${bv.length>1?`<path d="${ln(bv,bD)}" fill="none" stroke="var(--t3)" stroke-width="1.5" vector-effect="non-scaling-stroke"/>`:''}<path d="${eL}" fill="none" stroke="var(--chart-line)" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>${ax}</div>${dx}
    <div style="display:flex;gap:14px;margin-top:8px;flex-wrap:wrap"><span class="o-leg"><i style="background:var(--chart-line)"></i>系統追蹤 ${v5SP(ev[ev.length-1]-100,1)}</span>${bv.length>1?`<span class="o-leg"><i style="background:var(--t3)"></i>加權指數 ${v5SP(bv[bv.length-1]-100,1)}</span>`:''}<span class="o-leg">起始資金 = 100　第一筆出場 ${v5E(eq[0].date)}</span></div>`;
}
async function p9Load(){
  const [pf,hist]=await Promise.all([x6Get('/api/performance',120e3),x6Get('/api/index/history?months=14',600e3)]);
  x6Get('/api/performance/quarters',600e3).then(q=>{_x9.qc=q&&!q.load_failed?q:null;p9Draw();}).catch(()=>{_x9.qc=null;p9Draw();});   /* 每季成績單另外讀，不拖慢這一頁 */
  _x9.pf=(!pf||pf.load_failed)?{_loadFailed:true}:pf;_x9.hist=hist;p9Draw();   /* UI-07：讀取失敗（含資料庫錯誤）不顯示成 0 */if(document.getElementById('hi9-body'))hi9Draw();
}
/* 沒有值的數字不列（不擺一排「—」）；each：[名稱, 值, 說明, 漲跌色] */
const x9Nums=a=>{const L=a.filter(x=>x&&x[1]!=null&&x[1]!=='—'&&x[1]!=='');return L.length?`<dl class="rs-ns">${L.map(x=>`<div><dt>${x[0]}</dt><dd class="${x[3]||''}">${x[1]}</dd>${x[2]?`<small>${x[2]}</small>`:''}</div>`).join('')}</dl>`:'';};
const rsSec=(t,mt,body,right)=>body?`<section class="rs-sec"><header><h2>${t}</h2>${mt?`<p>${mt}</p>`:''}${right||''}</header>${body}</section>`:'';
/* 12/29 每季成績單（只給站主）：已結案訊號的淨報酬，對照同一段期間持有 0050 的含息報酬；只是報告，不影響策略 */
function p9Qc(){
  const d=_x9.qc;if(d===undefined)return'';
  if(!d)return rsSec('每季成績單','','<p class="rs-no">每季成績單暫時無法讀取。'+reBtn+'</p>');
  const t=d.total,Q=[...(d.quarters||[])].reverse();if(!t||!Q.length)return'';
  const md=x=>`${+x.slice(5,7)}/${+x.slice(8)}`,df=(a,b)=>a==null||b==null?null:a-b,c=(v,n)=>`<td class="r ${v5C(v)}">${v==null?'—':v5SP(v,n)}</td>`,bn=(b,to)=>b.pct==null?'<td class="r">—</td>':`<td class="r ${v5C(b.pct)}">${v5SP(b.pct,2)}${b.to&&b.to<to?`<small style="white-space:nowrap">到 ${md(b.to)}</small>`:''}</td>`,pt=v=>`<td class="r ${v5C(v)}">${v==null?'—':v5S(v,2)}</td>`;
  const row=(nm,sub,n,r,ret,b,to)=>`<tr><td>${nm}<small>${sub}</small></td><td class="r">${n}</td><td class="r ${v5C(r)}">${r==null?'—':(r>0?'+':r<0?'–':'')+Math.abs(r).toFixed(2)}</td>${c(ret,2)}${bn(b,to)}${pt(df(ret,b.pct))}</tr>`;
  const nob=Q.filter(q=>q.bench.pct==null),why=t.verdict==='insufficient'?`結案 ${t.r_n} 筆，至少要 ${t.min_n} 筆才判斷。`:`每筆平均 ${t.avg_r>0?'+':''}${t.avg_r} R，95% 區間 ${t.lo}～${t.hi}${t.lo<=0?'，區間包含 0 或更低，賺錢可能只是運氣':t.verdict==='not_proven'?'，但累計報酬沒有高於 0050':''}。`;
  return rsSec('每季成績單','已結案訊號，扣掉成本後和 0050 比',`<p class="p9-vd"><b>${v5E(t.verdict_zh)}</b>${why}</p><div class="p9-qw"><table class="tbl p9-qt"><thead><tr><th>季</th><th class="r">結案</th><th class="r">平均 R</th><th class="r">系統報酬</th><th class="r">0050 含息</th><th class="r">差距<small>百分點</small></th></tr></thead><tbody>${Q.map(q=>row(q.q.replace('Q',' Q'),`${md(q.from)}～${q.open?'今天':md(q.to)}`,q.n,q.avg_r,q.ret,q.bench,q.open?d.asof:x7Add(q.to,-6))).join('')}${Q.length>1?row('全部',`${md(d.first)} 起`,t.n,t.avg_r,t.ret,t.bench,d.asof):''}</tbody></table></div>${nob.length?`<p class="rs-no">0050 沒有數字：${nob.map(q=>`${q.q.replace('Q',' Q')} ${v5E(q.bench.why||'')}`).join('；')}。補齊後自動算出。</p>`:''}<p class="rs-no">系統報酬是當季結案損益除以當季開始時的追蹤資金，還沒結案的不計；資金多半沒有全部投入，0050 則是全部投入。0050 用證交所收盤價加上官方配息逐日連乘。1 R 是一筆交易預設的最大虧損。${t.undated?`另有 ${t.undated} 筆沒有結案時間，未列入各季。`:''}</p>`);
}
function p9Draw(){
  const el=document.getElementById('p9-body');if(!el||!_x9.pf)return;
  if(_x9.pf._loadFailed){pgSay('perf','');el.innerHTML=failBox('績效資料讀取失敗','網路或伺服器暫時沒有回應。這不代表沒有交易紀錄。','_x9.pf=null;p9Load()');return;}
  const w=_x9.pf,own=document.documentElement.classList.contains('is-owner'),tr=[...(w.recent_trades||[])].sort((a,b)=>String(b.generated_at||'').localeCompare(String(a.generated_at||''))),has=(w.closed||0)>0;
  // 12/16 系統審查：後端在沒有獲利（或虧損）交易時把平均值寫成 0；沒有樣本就不列，不顯示盈虧比 0.00、平均獲利 +0
  const _noW=w.wins===0,_noL=w.losses===0,n=w.total||0;
  const pr=(_noW||_noL)?null:w.avg_loss?Math.abs(w.avg_win/w.avg_loss):(w.pl_ratio!=null?w.pl_ratio:null),ev=has&&w.avg_win!=null&&w.avg_loss!=null?(w.win_rate/100)*w.avg_win-(1-w.win_rate/100)*Math.abs(w.avg_loss):null,rt=has?v5EqRet(w):null;
  const d0=(w.equity_curve||[]).map(x=>x&&x.date).filter(d=>/^\d{4}-/.test(d||''))[0]||'';
  const fd=own&&w.pending?`，追蹤中 ${w.pending} 筆`:'';
  pgSay('perf',has?hdK(d0?`${ovWd(d0)}首筆出場起`:'',[['已結案',n,'','筆'],own&&w.pending&&['追蹤中',w.pending,'','筆'],['勝率',v5FP(w.win_rate,1)],rt!=null&&['累計報酬',v5SP(rt,1),v5C(rt)]]):`尚無結案交易${fd}，勝率與報酬於第一筆結案後計算。`);
  if(!has&&!tr.length){el.innerHTML=v5Empty('第一筆結案後，這裡會出現資金曲線','訊號碰到目標價或停損價、或持有到期，才算結案。之後會列出勝率、累計報酬、最大回撤，並和同期的加權指數比較。')+`<div class="rs-go"><button type="button" class="rs-lk" onclick="go('method')">績效計算方式</button>${own?`<button type="button" class="rs-lk" onclick="go('history')">完整交易歷史</button>`:''}</div>`;return;}
  const eq=rsSec('資金曲線','系統追蹤資金和加權指數，起點都是 100',x9Eq(w,_x9.hist));
  const ks=x9Nums([own?['訊號總數',v5F(n+(w.pending||0),0),`已結案 ${n}，追蹤中 ${w.pending||0}`]:['已結案',v5F(n,0)+' 筆','進行中的部位不公開'],['勝率',has?v5FP(w.win_rate,1):null,`碰到目標 ${w.wins}，停損 ${w.losses}${w.expired?`，到期 ${w.expired}（不計）`:''}`],
    w.total_pnl!=null?['累計損益',has?v5S(w.total_pnl||0,0)+' 元':null,'已扣成本估計',v5C(w.total_pnl)]:['累計報酬',rt!=null?v5SP(rt,1):null,'資金曲線起點到最新',v5C(rt)],
    ['盈虧比',pr!=null&&isFinite(pr)?v5F(pr,2):null,has&&w.avg_win!=null&&!_noW&&!_noL?`平均賺 ${v5F(w.avg_win,0)}，賠 ${v5F(Math.abs(w.avg_loss||0),0)}`:''],['最大回撤',w.max_drawdown?v5FP(w.max_drawdown,1):null,'從高點回落最深的一次'],['夏普值',w.sharpe==null?null:v5F(w.sharpe,2),'逐筆，未年化，未扣無風險利率'],
    ['平均獲利',has&&w.avg_win!=null&&!_noW?v5S(w.avg_win,0)+' 元':null,'每筆獲利的交易','up'],['平均虧損',has&&w.avg_loss!=null&&!_noL?v5S(-Math.abs(w.avg_loss),0)+' 元':null,'每筆虧損的交易','down'],['每筆期望值',ev!=null?v5S(ev,0)+' 元':null,'勝率乘平均獲利，減敗率乘平均虧損',v5C(ev)]]);
  const wl=(w.wins||0)+(w.losses||0),bar=wl?`<div class="rs-wl"><span><b class="up">${w.wins}</b> 勝</span><span class="b"><i style="flex:${w.wins||0};background:var(--chart-up)"></i><i style="flex:${w.losses||0};background:var(--chart-down)"></i></span><span><b class="down">${w.losses}</b> 負</span></div>`:'';
  const smp=n>0&&n<30?`<p class="rs-no">只有 ${n} 筆結案，樣本還少：一兩筆交易就可能讓勝率與報酬大幅變動，不具統計代表性。</p>`:'',sl=(own||(w.slippage_stats||{}).count)&&(w.slippage_stats||{}).note?`<p class="rs-no">${v5E(w.slippage_stats.note)}</p>`:'';
  const st=rsSec('勝負與報酬','已結案交易',bar+ks+smp+sl);
  /* 2026-12-06 隱私方案 B：會員只看已結案彙總（勝率、報酬、資金曲線）；逐筆交易與由逐筆算出的內容只給站主 */
  let ow='';
  const wb=Object.entries(w.winrate_by_weekly_bias||{}),wbC=rsSec('依週線方向','訊號發出時的週線方向',x9Nums(wb.map(([k,v])=>{const o=typeof v==='object'?v:{win_rate:v};return [v5E(({up:'週線偏多',down:'週線偏空',flat:'週線盤整'})[k]||k),o.win_rate!=null?v5FP(o.win_rate,1):null,o.total!=null?o.total+' 筆':''];})));
  if(own){
    const twd=x9HasTwd(tr),by={};tr.forEach(t=>{const k=t.result||'open';(by[k]=by[k]||{n:0,p:0}).n++;by[k].p+=x9Pnl(t);});
    const ord=['tp3','tp2','tp1','expired','sl','open'],mx=Math.max(1,...Object.values(by).map(x=>x.n));
    ow+=rsSec('依出場結果','近期交易',tr.length?`<div class="rs-bh">${ord.filter(k=>by[k]).map(k=>`<div><span>${x9Res[k]?x9Res[k][0]:'追蹤中'}</span><span class="b"><i style="width:${by[k].n/mx*100}%;background:${k==='sl'?'var(--chart-down)':k.startsWith('tp')?'var(--chart-up)':'var(--t3)'}"></i></span><b>${by[k].n} 筆</b><b class="${twd?v5C(by[k].p):''}">${twd?v5S(by[k].p,0)+' 元':''}</b></div>`).join('')}</div>`:'');
    const dirs=[['buy','做多'],['sell','做空']].map(([k,nm])=>{const a=tr.filter(t=>t.direction===k&&t.result&&t.result!=='expired'),wn=a.filter(t=>String(t.result).startsWith('tp')).length,p=a.reduce((s,t)=>s+x9Pnl(t),0);return {n:nm,c:a.length,wr:a.length?wn/a.length*100:null,p};}).filter(d=>d.c);
    ow+=rsSec('多空表現','已結案，勝率不含到期出場',(dirs.length?`<table class="tbl"><thead><tr><th>方向</th><th class="r">筆數</th><th class="r">勝率</th>${twd?'<th class="r">損益（元）</th>':''}</tr></thead><tbody>${dirs.map(d=>`<tr><td>${d.n}</td><td class="r">${d.c}</td><td class="r">${v5FP(d.wr,0)}</td>${twd?`<td class="r ${v5C(d.p)}">${v5S(d.p,0)}</td>`:''}</tr>`).join('')}</tbody></table>`:'')+(w.excluded_etf_short_count?`<p class="rs-no">另有 ${w.excluded_etf_short_count} 筆 ETF 放空僅供研究，未計入勝率與損益。</p>`:''));
    ow+=wbC+rsSec('近期交易',tr.length?`最新 ${Math.min(8,tr.length)} 筆`:'',tr.length?x9Tbl(tr.slice(0,8),true):'',`<button type="button" class="rs-lk" onclick="go('history')">完整交易歷史</button>`);
  }
  el.innerHTML=(own?p9Qc():'')+eq+st+(own?ow:wbC)+`<div class="rs-go"><button type="button" class="rs-lk" onclick="go('method')">績效計算方式</button></div>`;
}
/*owner-only:end*/
// 手機版表格→卡片：依表頭替每格加 data-l 標籤；含股票名稱的格子佔滿整列
const X9_CARD='table.x9-t,table.h8-t,table.s8-t,table.f7-t,table.m6-sec';
function x9LabT(tb){const hs=[...tb.querySelectorAll('thead th')].map(h=>h.textContent.trim());tb.querySelectorAll('tbody tr').forEach(tr=>[...tr.children].forEach((td,i)=>{if(td.dataset.l!=null||td.classList.contains('x9-full'))return;if(td.querySelector('.x9-stk,.o-av')||/^(股票|類股|名稱)$/.test(hs[i]||''))td.classList.add('x9-full');else if(td.querySelector('.h8-prg'))td.classList.add('x9-wide');if(hs[i]&&!td.classList.contains('x9-full'))td.setAttribute('data-l',hs[i]);}));}
try{new MutationObserver(ms=>{for(const m of ms)for(const n of m.addedNodes){if(n.nodeType!==1)continue;if(n.matches&&n.matches(X9_CARD))x9LabT(n);n.querySelectorAll&&n.querySelectorAll(X9_CARD).forEach(x9LabT);}}).observe(document.documentElement,{childList:true,subtree:true});}catch(e){}
function x9Lab(html){const t=document.createElement('template');t.innerHTML=html;t.content.querySelectorAll('table').forEach(tb=>{const hs=[...tb.querySelectorAll('thead th')].map(h=>h.textContent.trim());tb.querySelectorAll('tbody tr').forEach(tr=>[...tr.children].forEach((td,i)=>{if(td.querySelector('.x9-stk'))td.classList.add('x9-full');else if(hs[i])td.setAttribute('data-l',hs[i]);}));});return t.innerHTML;}
/* 外行人首測 #23：價格 0 或缺值一律顯示「—」（原本顯示 0.00，像是真的以 0 元進場） */
const x9Px=v=>(v==null||v===''||!(+v>0))?'—':v5F(v);
/*owner-only:start*/
function x9Tbl(rows,short){
  return x9Lab(`<div style="overflow-x:auto"><table class="r-t x9-t"><thead><tr><th>訊號日</th><th>股票</th><th>方向</th><th>進場</th><th>停損</th><th>目標 1</th>${short?'':'<th>評分</th><th>ADX　RSI　量比</th>'}<th>結果</th><th>損益 TWD</th></tr></thead><tbody>${rows.map((t,i)=>{const p=x9Pnl(t),c=t.code||String(t.ticker||'').split('.')[0];return `<tr onclick="goToInstrument('${jsA(v5E(c))}')" tabindex="0" onkeydown="rowKey(event)"><td class="o-mono">${x9Dt(t.generated_at)}</td><td><span class="x9-stk"><span><b>${v5E(t.name||c||'—')}</b><small>${v5E(c)}${t.sector?'　'+v5E(t.sector):''}${t.research_only?'　研究':''}</small></span></span></td><td><span class="o-tag solid-${t.direction==='buy'?'up':'dn'}">${t.direction==='buy'?'多':'空'}</span></td><td>${x9Px(t.entry_price||t.entry)}</td><td>${x9Px(t.stop_loss)}</td><td>${x9Px(t.tp1)}</td>${short?'':`<td>${t.score!=null?v5F(t.score,0):'—'}</td><td class="o-mono" style="color:var(--t3)">${v5F(t.adx_value,0)}　${v5F(t.rsi_value,0)}　${t.vol_ratio!=null?v5F(t.vol_ratio,1)+' 倍':'—'}</td>`}<td>${x9ResTag(t.result,p)}</td><td class="${v5C(p)}">${t.pnl_twd!=null||t.pnl!=null?v5S(p,0):'—'}</td></tr>`;}).join('')}</tbody></table></div>`);
}
function hi9Draw(){
  const el=document.getElementById('hi9-body');if(!el)return;
  if(!_x9.pf){p9Load();return;}
  if(_x9.pf._loadFailed){el.innerHTML=v5Empty('交易紀錄讀取失敗','網路、伺服器或資料庫暫時沒有回應。這不代表沒有交易紀錄。'+reBtn);_x9.pf=null;return;}   /* 清掉失敗狀態，下次進頁或切換篩選會重抓 */
  const all=[...(_x9.pf.recent_trades||[])].sort((a,b)=>String(b.generated_at||'').localeCompare(String(a.generated_at||''))),f=_x9.hf,q=_x9.hq.trim().toLowerCase();
  {const c=all.filter(t=>t.result),w=c.filter(t=>x9Sgn(t)>0).length,l=c.filter(t=>x9Sgn(t)<0).length;pgSay('history',all.length?hdK(`最近 ${all.length} 筆`,[['已結案',c.length,'','筆'],c.length&&['獲利',w,'','筆'],c.length&&['虧損',l,'','筆'],['最新一筆',v5E(all[0].name||all[0].code||''),'',ovWd(x8Date(all[0].generated_at))]]):'');}
  const fl={all:t=>true,win:t=>x9Sgn(t)>0,loss:t=>x9Sgn(t)<0,buy:t=>t.direction==='buy',sell:t=>t.direction!=='buy'};
  const rows=all.filter(fl[f]||fl.all).filter(t=>!q||String(t.name||'').toLowerCase().includes(q)||String(t.code||t.ticker||'').toLowerCase().includes(q));
  const done=rows.filter(t=>t.result&&t.result!=='expired'),wn=done.filter(t=>String(t.result).startsWith('tp')).length,sum=rows.reduce((a,t)=>a+x9Pnl(t),0),sc=rows.filter(t=>t.score!=null);
  const tabs=`<div class="o-tabs">${[['all','全部',all.length],['win','獲利',all.filter(fl.win).length],['loss','虧損',all.filter(fl.loss).length],['buy','做多',all.filter(fl.buy).length],['sell','做空',all.filter(fl.sell).length]].map(([k,n,c])=>`<button class="tab${k===f?' on':''}" onclick="_x9.hf='${k}';hi9Draw()">${n} ${c}</button>`).join('')}</div>`;
  const bar=`<div class="x6-bar o-c12">${tabs}<label class="is9-box x9-q"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg><input id="hi9-q" placeholder="篩選代號或名稱" value="${v5E(_x9.hq)}" oninput="_x9.hq=this.value;hi9Draw();const i=document.getElementById('hi9-q');i.focus();i.setSelectionRange(i.value.length,i.value.length)" aria-label="篩選股票"></label></div>`;
  const ks=`<section class="o-card o-c12 h8-ks x9-k4" aria-label="篩選結果摘要">${x9Kpi('筆數',rows.length,`已結案 ${rows.filter(t=>t.result).length}`)}${x9Kpi('勝率',done.length?v5FP(wn/done.length*100,1):'—',done.length?`${wn} 勝 / ${done.length-wn} 負`:'')}${x9Kpi('累計損益',rows.some(t=>t.pnl_twd!=null)?v5S(sum,0):'—','TWD',v5C(sum))}${x9Kpi('平均評分',sc.length?v5F(sc.reduce((a,t)=>a+t.score,0)/sc.length,0):'—','訊號進場時')}</section>`;
  const tb=v5Card('o-c12','交易紀錄',`${rows.length} 筆　點列可開啟個股研究`,rows.length?x9Tbl(rows,false):v5Empty(all.length?'沒有符合條件的交易':'尚無交易紀錄',all.length?'換個篩選條件試試。':'訊號結案後，每筆交易的進出場與損益會出現在這裡。'));
  el.innerHTML=all.length?bar+ks+tb:tb;   // 還沒有任何交易：不擺空的篩選鈕與四格「—」
}
// ---------- 風險管理 ----------
async function rk9Load(){
  const [ps,sm,st]=await Promise.all([x6Get('/api/positions',60e3),x6Get('/api/public/summary',600e3),x6Get('/api/state',30e3)]);
  const el=document.getElementById('rk9-body');if(!el)return;
  if(!ps){el.innerHTML='<section class="o-card o-c12"><div class="o-lbl">持倉資料暫時無法讀取。'+reBtn+'</div></section>';return;}   /* 12/05：讀取失敗不顯示成 0 風險 */
  const op=(ps&&ps.open)||[],rk=(sm&&sm.risk)||{},bal=(ps&&ps.account_balance)||x8Bal([...op,...((ps&&ps.closed)||[]),...(((st||{}).active_signals)||[])]);
  const own=document.documentElement.classList.contains('is-owner'),dir=p=>p.direction==='buy'?1:-1,sh=p=>{const v=x8Sh(p);return v==null&&own?0:v;};
  /* 12/05 會員審查：會員看不到股數與風險金額時，金額顯示 —（不當 0）；產業集中度改依持倉檔數 */
  /* 12/05 RISK-02：缺停損價的部位風險未知（不當 0，也不當整個市值） */
  const risk=op.map(p=>{const s=sh(p);return {p,r:!p.stop?null:+p.risk_twd||(s==null?null:Math.max(0,((p.entry||0)-p.stop)*dir(p))*s),cur:s==null||p.last==null||!p.stop?null:Math.max(0,((+p.last)-p.stop)*dir(p))*s};});
  const hidR=risk.some(x=>x.r==null),hidC=risk.some(x=>x.cur==null);
  const tot=hidR?null:risk.reduce((a,x)=>a+x.r,0),cur=hidC?null:risk.reduce((a,x)=>a+x.cur,0),tw=hidR?op.length:tot,by={};
  risk.forEach(x=>{const k=x.p.sector||'未分類';(by[k]=by[k]||{n:0,r:0}).n++;by[k].r+=hidR?1:x.r;});
  const sec=Object.entries(by).sort((a,b)=>b[1].r-a[1].r),top=sec[0],rn=op.map(p=>p.r_now).filter(x=>x!=null),avgR=rn.length?rn.reduce((a,b)=>a+b,0)/rn.length:null;
  const cap=rk.portfolio_hard_cap_pct||15,rp=bal&&cur!=null?cur/bal*100:null;/* ★ LIVE03／OD-D05：15% 組合風險警示門檻（只警示、不擋單） */
  pgSay('risk',!op.length?'目前沒有持倉。':hdK('',[['持倉',op.length,'','檔'],rp!=null&&['組合風險',`<span${rp>=cap?' style="color:var(--alert)"':''}>${v5FP(rp,2)}</span>`,'','門檻 '+v5FP(cap,0)],top&&tw&&top[1].r/tw>.5&&['風險最集中',v5E(top[0]),'','占一半以上']]));
  const ks=`<section class="o-card o-c12 h8-ks x9-k4" aria-label="風險概況">${x9Kpi('名義停損風險',v5F(tot,0),'從進場價到停損的金額；跳空與滑價可能更多')}${x9Kpi('目前風險金額',v5F(cur,0),'從現價到停損的金額')}${x9Kpi('最大產業占比',top&&tw?v5FP(top[1].r/tw*100,0):'—',top?v5E(top[0])+(hidR?'（依檔數）':''):'',top&&tw&&top[1].r/tw>.5?'up':'')}${x9Kpi('平均 R',avgR==null?'—':v5S(avgR,2),'目前未實現',v5C(avgR))}</section>`;
  const gauge=v5Card('o-c4 o-dark','組合風險','以目前價格到停損的距離計算',`<div style="display:flex;flex-direction:column;gap:14px"><div style="display:flex;justify-content:space-between;align-items:baseline"><span style="font:500 32px/36px var(--sans);letter-spacing:-.03em">${rp!=null?v5FP(rp,2):'—'}</span><span style="font-size:12px;color:var(--t2)">警示門檻 ${v5FP(cap,0)}</span></div><div class="o-bar" style="height:8px;background:#2a2a2e"><i style="flex:${Math.min(rp||0,cap)};background:${(rp||0)>=cap?'#ff7a74':'#fff'}"></i><i style="flex:${Math.max(0,cap-(rp||0))}"></i></div>
    <div class="o-lbl">全部部位同時停損的損失占帳戶資金的比例；超過門檻只警示，不擋新訊號。</div><div class="b7-fld"><span>帳戶資金</span><b>${bal?v5F(bal,0):'—'}</b></div></div>`);
  const secC=v5Card('o-c8','產業集中度',hidR?'依持倉檔數':'依停損風險金額',sec.length?sec.map(([k,v])=>{const pc=tw?v.r/tw*100:0;return `<div class="x9-hb x9-sec"><span>${v5E(k)}</span><div class="o-bar" style="height:8px;background:var(--s2)"><i style="flex:${pc};background:${pc>50?'#c33f3c':'var(--acc)'}"></i><i style="flex:${100-pc}"></i></div><b>${v5FP(pc,0)}</b><span>${v.n} 檔${hidR?'':'　'+v5F(v.r,0)}</span></div>`;}).join('')+(top&&tw&&top[1].r/tw>.5?`<div class="o-foot" style="margin-top:12px"><span class="o-tag alert">集中</span><span>${v5E(top[0])} 占${hidR?'持倉檔數':'總風險'}超過一半，同產業同時下跌時損失會疊加。</span></div>`:''):v5Empty('目前沒有持倉','有持倉後依產業計算風險占比。'));
  const posC=v5Card('o-c12','各持倉風險','距停損越近越需要留意',op.length?x9Lab(`<div style="overflow-x:auto"><table class="r-t x9-t rk"><thead><tr><th>股票</th><th>現價</th><th>停損</th><th>距停損</th><th>目前 R</th><th>風險金額</th><th>占總風險</th></tr></thead><tbody>${risk.sort((a,b)=>(a.p.cushion_pct??99)-(b.p.cushion_pct??99)).map((x,i)=>{const p=x.p,cu=p.cushion_pct;return `<tr onclick="goToInstrument('${jsA(v5E(p.code))}')" tabindex="0" onkeydown="rowKey(event)"><td><span class="x9-stk"><span><b>${v5E(p.name)}</b><small>${v5E(p.code)}　${v5E(p.sector||'—')}</small></span></span></td><td>${v5F(p.last)}</td><td>${x9Px(p.stop)}</td><td>${cu!=null?`<span class="o-tag ${cu<3?'alert':cu<6?'warn':''}">${v5FP(cu,1)}</span>`:'—'}</td><td class="${v5C(p.r_now)}">${p.r_now==null?'—':v5S(p.r_now,2)+'R'}</td><td>${v5F(x.r,0)}</td><td>${tot&&x.r!=null?v5FP(x.r/tot*100,0):'—'}</td></tr>`;}).join('')}</tbody></table></div>`):v5Empty('目前沒有持倉','訊號成立並追蹤後，這裡列出每檔的停損距離與風險金額。'));
  const pc=v=>v==null?'—':v+'% 資金';   /* 讀不到設定就留空，不用預設值代替 */
  const rule=v5Card('o-c12','風控規則','系統實際採用（詳見方法論）',`<div class="x9-rules">${[['單筆風險上限',pc(rk.per_trade_pct),'進場到停損的距離 × 張數'],['未平倉風險上限',pc(rk.open_risk_cap_pct??rk.daily_new_pct),'實際硬閘：全部未平倉＋新單的停損風險合計，超過時縮小股數或不發'],['單日虧損熔斷',pc(rk.daily_loss_cap_pct??rk.daily_new_pct),'單日已實現虧損達此比例即暫停新訊號，延續到下一個交易日盤前'],['同時持倉',rk.max_positions!=null?'最多 '+rk.max_positions+' 檔':'—','同產業另有上限'],['停損','ATR 為基礎','達目標 1 後移動停損'],['追高防護','漲停附近不發','高於 20MA 超過 3 倍 ATR 不發']].map(r=>`<div class="o-inset"><div class="o-lbl">${r[0]}</div><b>${r[1]}</b><span>${r[2]}</span></div>`).join('')}</div>`);
  el.innerHTML=ks+secC+gauge+posC+rule;
}
// ---------- 停損分析 ----------
async function au9Load(){
  const el=document.getElementById('au9-body');if(!el)return;
  let d;try{const r=await fetch('/api/autopsy',{cache:'no-store'});d=await r.json();if(!r.ok||d.error||d.load_failed)throw 0;}catch(e){pgSay('autopsy','');el.innerHTML='<div class="o-c12">'+failBox('停損分析暫時無法讀取','伺服器這次沒有回應，不代表沒有停損紀錄。','au9Load()')+'</div>';return;}   /* 失敗不可以當成 0 筆 */
  const tc=Object.entries(d.tag_counts||{}).sort((a,b)=>b[1]-a[1]),mx=Math.max(1,...tc.map(x=>x[1])),cs=d.cases||[];
  pgSay('autopsy',d.stop_count==null?'':d.stop_count?hdK('近 60 天',[['停損',d.stop_count,'','筆'],d.closed_count&&['占已結案',v5FP(d.stop_count/d.closed_count*100,0)],tc.length&&tc[0][0]!=='未命中可檢項目'&&['最常見原因',v5E(tc[0][0]),'',tc[0][1]+' 次']]):'近 60 天沒有停損出場。');
  const avg=d.avg_loss_pct??null;   // 後端以同一批停損列（近 60 天）計算，只算實際虧損的
  const ks=`<section class="o-card o-c12 h8-ks x9-k4" aria-label="停損概況">${x9Kpi('停損筆數',d.stop_count??0,d.closed_count?`占已結案 ${v5FP((d.stop_count||0)/d.closed_count*100,0)}`:'')}${x9Kpi('已結案',d.closed_count??0,'所有出場結果')}${x9Kpi('近 60 天訊號',d.total_signals??0,'')}${x9Kpi('平均停損幅度',avg==null?'—':v5SP(avg,2),d.avg_loss_n?`近 60 天最新 100 筆訊號內，實際虧損的 ${d.avg_loss_n} 筆（以各筆紀錄的報酬平均）`:'',avg!=null?'down':'')}</section>`;
  const note=d.note?`<div class="o-foot o-c12" style="margin-top:0"><span class="o-tag warn">樣本</span><span>${v5E(d.note)}</span></div>`:'';
  if(!cs.length){el.innerHTML=ks+note+v5Card('o-c12','逐筆分析','',v5Empty('近期沒有停損紀錄','有停損出場時，系統會逐筆列出可檢結構項（停損過窄／追高／跳空／隔日停損／停損後是否回到進場價），為描述性觀察、非因果判定。'));return;}
  const why=v5Card('o-c5','停損原因分類','依標籤次數',tc.map(([k,v])=>`<div class="x9-hb"><span>${v5E(k)}</span><div class="o-bar" style="height:8px;background:var(--s2)"><i style="flex:${v};background:${k==='未命中可檢項目'?'var(--t3)':'#c33f3c'}"></i><i style="flex:${mx-v}"></i></div><b>${v}</b></div>`).join(''));
  const list=v5Card('o-c7','逐筆分析',`${cs.length} 筆`,`<div class="x9-cases">${cs.map((c,i)=>`<article class="x9-case" onclick="goToInstrument('${jsA(v5E(c.code))}')"><div style="display:flex;align-items:center;gap:10px"><span style="flex:1;min-width:0"><b style="font:600 14px/18px var(--sans)">${v5E(c.name)}</b><small style="display:block;font:400 11px/15px var(--sans);color:var(--t3)">${v5E(c.code)}　${x9Dt(c.generated_at)}　評分 ${c.score??'—'}</small></span><b class="${v5C(c.pnl_pct)}" style="font:500 16px/20px var(--sans)">${v5SP(c.pnl_pct,1)}</b></div><div class="x9-px"><span>進場<b>${x9Px(c.entry)}</b></span><span>停損<b>${x9Px(c.stop)}</b></span><span>出場<b>${v5F(c.close_price)}</b></span></div><div style="display:flex;gap:6px;flex-wrap:wrap">${(c.tags||[]).map(t=>`<span class="o-tag ${t.tag==='未命中可檢項目'?'':'alert'}">${v5E(t.tag)}</span>`).join('')}</div><ul>${(c.tags||[]).map(t=>`<li>${v5E(t.why)}</li>`).join('')}</ul></article>`).join('')}</div>`);
  el.innerHTML=ks+note+why+list;
}
/*owner-only:end*/
// ---------- 通知中心 ----------
async function ev9Load(){await loadEvents();ev9Draw();mfDraw();}
/* 標題與內文開頭的符號（ℹ️⚠️🚨 等）不顯示，重要程度用左邊的分類文字表示 */
const evTx=s=>escH(String(s||'').replace(/(^|\n)[\p{Extended_Pictographic}\uFE0F\u200D\s]+/gu,'$1')).replace(/追高風險 (low|mid|high)/g,(m,x)=>'追高風險 '+({low:'低',mid:'中',high:'高'})[x]);
/* 1/2 系統通知：重點（內文第一行）放最前面，其餘照原文列在下面，超過 5 行先收起；同一天同一件事重複出現合成一列並寫明次數，內文不同的可展開逐則看 */
const evHead=e=>evIsSys(e)?String(e.title||'')+'\n'+String(e.body||'').split('\n')[0]:null;
function evMerge(a){const o=[],at={};a.forEach(e=>{const k=evHead(e);if(k!=null&&at[k]){at[k].n+=e._n||1;at[k].from=e._from||e.ts;if(e.body!==at[k].e.body)at[k].old.push(e);return;}const x={e,n:e._n||1,from:e._from||e.ts,old:[]};if(k!=null)at[k]=x;o.push(x);});return o;}
function evBody(e){
  const ls=String(e.body||'').split('\n'),sys=evIsSys(e)&&ls[0].trim(),rest=(sys?ls.slice(1):ls).filter((x,i,a)=>x.trim()||(i&&i<a.length-1));
  const more=rest.length>5?rest.splice(4):[];
  return (rest.length?`<p>${evTx(rest.join('\n'))}</p>`:'')+(more.length?`<details class="ev-more"><summary>其餘 ${more.length} 行</summary><p>${evTx(more.join('\n'))}</p></details>`:'');
}
function ev9Draw(){
  const el=document.getElementById('ev9-body');if(!el)return;
  const seen=evLastSeen(),K={result:'結算',news:'重大訊息',revenue:'月營收',system:'系統',signal:'訊號',risk:'風險',market:'市場公告',watch:'自選股異動'},kn=k=>K[k]||k;
  const own=document.documentElement.classList.contains('is-owner');   /* 會員：只有市場公告與自己的自選股，沒有 Telegram 推播 */
  const kinds=[...new Set(_events.map(e=>e.kind||'system'))],f=_x9.ef,unread=evUnreadMkt(seen),sysN=_events.filter(e=>e.ts>seen&&evIsSys(e)).length;   /* 12/24 P0-4：「未讀」只算非系統類，系統類另標 */
  const rows=_events.filter(e=>f==='all'?true:f==='unread'?(e.ts>seen&&!evIsSys(e)&&!evMine(e)):(e.kind||'system')===f),G=[];
  rows.forEach(e=>{const d=x8Date(e.ts);if(!G.length||G[G.length-1].d!==d)G.push({d,a:[]});G[G.length-1].a.push(e);});
  const t0=(_events[0]||{}).ts;
  pgSay('events',t0?hdK('',[['最新一則',ovWd(x8Date(t0)),'',toTaipeiHM(t0)||''],['未讀',unread||0,'','則']]):'');
  el.innerHTML=`<div class="rs-bar"><div class="o-tabs" role="group" aria-label="通知類別">${[['all','全部 '+_events.length],['unread','未讀 '+unread],...(kinds.length>1?kinds:[]).map(k=>[k,v5E(kn(k))+(k==='system'&&sysN?` ${sysN}`:'')])].map(([k,n])=>`<button type="button" class="tab${k===f?' on':''}" aria-pressed="${k===f}" onclick="_x9.ef='${jsA(k)}';ev9Draw()">${n}</button>`).join('')}</div>${_events.some(e=>e.ts>seen)?'<button type="button" class="btn" onclick="markEventsRead()">全部標為已讀</button>':''}</div>`
    +(G.length?G.map(g=>`<section class="rs-day"><h2>${g.d?`${+g.d.slice(5,7)}/${+g.d.slice(8)}<small>週${x7Wk(g.d)}</small>`:'—'}</h2><div>${evMerge(g.a).map(({e,n,from,old})=>{const c=String(e.ticker||'').split('.')[0],hl=evIsSys(e)?evTx(String(e.body||'').split('\n')[0]):'';
      return `<article class="ev-it${e.ts>seen?' new':''}"><span class="k${/news|risk|market/.test(e.kind)?' al':''}">${v5E(kn(e.kind||'system'))}</span><div>${hl?`<small class="ev-lv${/需要處理|警報/.test(e.title||'')?' al':''}">${evTx(e.title)}</small>`:''}<b>${hl||evTx(e.title)}${e.ts>seen?'<span class="sr-only">（未讀）</span>':''}</b>${n>1?`<small class="ev-n">${toTaipeiHM(from)||''} 起共 ${n} 次</small>`:''}${evBody(e)}${old.length?`<details class="ev-more"><summary>較早 ${old.length} 則的內容</summary>${old.map(o=>`<p>${toTaipeiHM(o.ts)||''}\n${evTx(String(o.body||'').split('\n').slice(1).join('\n'))}</p>`).join('')}</details>`:''}${c?`<button type="button" class="rs-lk" onclick="goToInstrument('${jsA(v5E(c))}')">看 ${v5E(c)}</button>`:''}</div><time>${toTaipeiHM(e.ts)||''}</time></article>`;}).join('')}</div></section>`).join('')
      :v5Empty(f==='unread'?'沒有未讀通知':'目前沒有通知',own?'訊號、結算、重大訊息與系統狀態會依時間排在這裡，換裝置也不會消失。':'全球市場重大波動公告，以及你的自選股重大訊息、收盤大漲大跌，會依時間排在這裡。'));
}
