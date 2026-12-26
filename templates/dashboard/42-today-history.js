// ★ 2026-11-11 P1-C：總覽「今日狀態」卡——需處理（重用持倉頁同一套定義：breached 已觸停待確認
//   ／cushion_pct<3 近停損／stop_suggest 可上移停損）＋未讀通知＋資料可信狀態（/api/freshness 快取）。
//   各資料源載入後各自呼叫、閒置渲染；缺資料顯示「未取得」，不以 ✓ 假裝沒事、不造數字。
function v4oAttn(){
  const el=document.getElementById('v4o-attn'),mt=document.getElementById('v4o-attn-mt');if(!el)return;
  const op=window._v4oOpen;let need=[];
  if(op==='err')need.push(['warn','持倉資料未取得——無法確認是否有需處理部位','positions']);
  else if(Array.isArray(op))op.forEach(p=>{
    if(p.breached)need.push(['alert',`${p.name||''} 已觸/穿越停損 ${v3Fmt(p.stop)}（穿越 ${v3Fmt(p.breach_pct,1)}%），待盤後結算確認`,'positions']);
    else if(p.cushion_pct!=null&&p.cushion_pct<3)need.push(['alert',`${p.name} 距停損僅 ${v3Fmt(p.cushion_pct,1)}%`,'positions']);
    else if(p.stop_suggest)need.push(['warn',`${p.name} 可上移停損（${escH(p.stop_suggest_why||'保護既有獲利')}）`,'positions']);
  });
  if(window._v4oUnread)need.push(['brand',`${window._v4oUnread} 則未讀通知`,'events']);
  const dot=t=>t==='alert'?'var(--c-alert,var(--alert))':t==='warn'?'var(--c-warn,var(--warn))':'var(--c-brand,var(--acc))';
  /* 12/22 決策項 12：只縮間距（列距 12→2、去列間分隔線），文字不刪 */
  const R2='class="o-row2" style="padding:2px 0;border:0;gap:8px;';
  const nd=need.length?need.slice(0,4).map(([t,x,pg])=>`<div ${R2}align-items:flex-start;cursor:pointer" onclick="go('${pg}')"><span style="flex:none;width:8px;height:8px;border-radius:50%;margin-top:6px;background:${dot(t)}"></span><span style="flex:1;font-size:13px;line-height:20px">${v4oE(x)}</span></div>`).join('')
    :(op===undefined?'<div class="o-lbl" style="line-height:20px;padding:2px 0">載入中…</div>':'<div '+R2+'align-items:center"><span style="color:var(--c-ok,var(--ok))">✓</span><span style="font-size:13px;line-height:20px;color:var(--t2)">'+(document.documentElement.classList.contains('is-owner')?'你的持倉與通知':'你的通知')+'目前沒有需要處理的事</span></div>');
  let fr=null;try{fr=_frLast;}catch(e){}
  const it=(fr&&fr.items)||[],late=it.filter(i=>i.status==='late'),okN=it.filter(i=>i.status==='ok').length,unkN=it.filter(i=>i.status==='unknown').length,abN=it.filter(i=>i.status==='abnormal').length;
  const scanT=window._v4oScanT;
  const L0='<div class="o-lbl" style="line-height:20px;padding:2px 0">',iss=late.length||unkN||abN;
  /* 12/22 決策項 12：沒有延遲／異常／讀不到的項目時，資料狀態收成一行（最新筆數＋最後掃描＋檢查時間同一行）；有狀況照舊逐行列出 */
  const tmB=fr&&!fr._err?`<span style="font-size:12px;line-height:20px;color:var(--t3)">${scanT?'最後掃描 '+v4oE(scanT)+' · ':''}檢查時間 ${fr.now?v4oE(String(fr.now).slice(5,16)):'—'}</span>`:'';
  const frB=!fr?L0+'資料狀態載入中…</div>'
    :fr._err?L0+'資料狀態暫時讀不到，稍後會自動重試</div>'
    :(!it.length?L0+'資料狀態未取得</div>'
    :`<div style="display:flex;flex-direction:column;gap:2px;padding:2px 0">
      <div style="display:flex;align-items:center;flex-wrap:wrap;gap:0 8px"><span class="fresh-dot ${iss?'warn':'ok'}"></span><span style="font-size:13px;line-height:20px">${okN}/${it.length} 項資料已是最新</span>${iss?'':tmB}</div>
      ${late.length?`<div style="font-size:12px;line-height:17px;color:var(--c-warn,var(--warn))">尚未更新：${late.slice(0,3).map(i=>v4oE(i.name)).join('、')}${late.length>3?' 等 '+late.length+' 項':''}（多為官方尚未公布）</div>`:''}
      ${abN?`<div style="font-size:12px;line-height:17px;color:var(--c-warn,var(--warn))">${abN} 項資料日期不合理（超過今天或格式不對），不當成最新資料，系統會重抓</div>`:''}
      ${unkN?`<div style="font-size:12px;line-height:17px;color:var(--t3)">另有 ${unkN} 項${fr.calendar==='uncertain'?'應有日期暫時無法判斷，先不判定是否已更新':'目前讀不到資料日期（剛重啟或來源暫時讀不到）'}；缺的資料不會拿舊的充當今天的，詳見資料狀態頁</div>`:''}
      ${iss?`<div>${tmB}</div>`:''}</div>`);
  /* ★ 2026-12-02 Codex 實作規劃 U2 [10]：第一行固定回答「今天正式訊號定案了沒、幾檔」——合法零筆、未定案、休市各有文字，不用跨卡片拼湊 */
  /* Codex 第 5 輪：快取的定案狀態不是今天的（跨日沒重新整理）就不用，不把昨日定案說成今日；
     改顯示「暫時讀不到」而不是整列消失（Claude 第 6 輪） */
  const tf=(t0=>(t0&&t0.date&&t0.date!==x7Today())?{state:'unknown'}:t0)(window._v4oTF||(_state&&_state.today_final)||null);
  const tfAt=tf&&tf.at?(()=>{try{return toTaipeiHM(tf.at)||'';}catch(e){return '';}})():'';
  const TF={closed:['muted','今天休市，不發正式訊號'],pending:['muted','今天 08:20 定案正式訊號（尚未到時間）'],
    running:['warn',document.documentElement.classList.contains('is-owner')?'08:20 定案進行中…（08:55 有備援定案）':'今日正式訊號定案中…'],missing:['alert','今天的正式定案沒有完成——今日沒有正式訊號'],none:['muted','今日沒有正式訊號'],unknown:['muted','今日定案狀態暫時讀不到']};
  let tfRow='';
  if(tf&&document.documentElement.classList.contains('is-owner')){   /* 方案 B：今日訊號定案檔數只給站主 */
    let tone,txt,act='';
    if(tf.state==='done'){tone='ok';txt=(tf.sent==null||tf.sent==='')?`今日已定案（訊號檔數暫時讀不到）${tfAt?'（'+tfAt+'）':''}`:tf.sent>0?`今日正式訊號已定案：${tf.sent} 檔${tfAt?'（'+tfAt+'）':''}`:`今日已定案：沒有發出新訊號${tfAt?'（'+tfAt+'）':''}`;   /* 2026-12-08 Codex：檔數讀不到不說成 0；只陳述發出結果 */
      if(tf.mode&&String(tf.mode).startsWith('fallback'))txt+='・備援定案';
      if(tf.sent>0)act='<button type="button" class="btn sm" onclick="go(\'signals\')">查看訊號</button>';}
    else{[tone,txt]=TF[tf.state]||TF.unknown;}
    const col=tone==='ok'?'var(--c-ok,var(--ok))':tone==='warn'?'var(--c-warn,var(--warn))':tone==='alert'?'var(--c-alert,var(--alert))':'var(--t3)';
    tfRow=`<div class="o-row2" role="status" style="align-items:center;gap:10px;margin-bottom:8px;padding:0 0 8px;border-bottom:1px solid var(--line)"><span style="flex:none;width:10px;height:10px;border-radius:50%;background:${col}"></span><span style="flex:1;font-size:14px;font-weight:600;line-height:20px">${v4oE(txt)}</span>${act}</div>`;
  }
  /* 12/22：欄標題從「上方一行」改到「左側一欄」（標題｜內容），兩欄並排；窄螢幕各自換行成整列 */
  const colB=(lb,body,fb)=>`<div style="flex:1 1 ${fb}px;min-width:0;display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 12px;align-items:start"><div class="o-lbl" style="line-height:20px;padding:2px 0;white-space:nowrap">${lb}</div><div style="min-width:0">${body}</div></div>`;
  el.innerHTML=tfRow+`<div style="display:flex;gap:4px 28px;flex-wrap:wrap">${colB('你的待辦',nd,320)}${colB('資料可信狀態',frB,400)}</div>`;
  /* ★ 2026-12-02 外行人檢查：副標先講系統是否正常（與第一行同一件事），再講個人待辦，避免「無需處理」與「定案沒完成」互相矛盾 */
  const _tfBad=tf&&(tf.state==='missing'||tf.state==='unknown')&&document.documentElement.classList.contains('is-owner');   /* 方案 B：訊號定案狀態只給站主 */
  /* Codex 第 7 輪：讀不到（unknown）不能說成未完成；只有確認沒完成（missing）才說未完成 */
  if(mt)mt.textContent=`${_tfBad?(tf.state==='missing'?'今日正式訊號未完成':'今日定案狀態讀不到'):(tf&&tf.state==='done'?'今日已定案':'')}${_tfBad||(tf&&tf.state==='done')?' · ':''}${need.length?'你有 '+need.length+' 項需注意':(op===undefined?'載入中':(document.documentElement.classList.contains('is-owner')?'你的持倉與通知':'你的通知')+'：沒有待辦')}${it.length?` · 資料 ${okN}/${it.length} 已更新`:''}`;
}
// 今日訊號：第一檔有效訊號＋價位尺（停損／進場區／目標 1／目標 2）
function v4oSignal(d){
  const el=document.getElementById('v4o-sig'),mt=document.getElementById('v4o-sig-mt');if(!el)return;
  const sigs=(d&&d.active_signals)||[];
  try{if(d)window._v4oTF=d.today_final||null;window._v4oScanT=d&&d.last_scan_time?toTaipeiHM(d.last_scan_time):window._v4oScanT;v4oAttn();}catch(e){}
  const nb=sigs.filter(s=>s.direction==='buy').length,ns=sigs.length-nb;
  // ★ 2026-11-11 LIVE07：顯示中的有效訊號可能是較早批次（例如昨日盤後），不得以「今日訊號」
  // 的標題讓人誤以為是今天新發——副標明示批次日期與「最近有效訊號（非今日新發）」。
  const _bd=sigs.length?x8Date(sigs[0].generated_at):null,_isToday=_bd===x7Today();
  if(mt)mt.textContent=(sigs.length&&!_isToday?`${_bd} 批次（最近有效訊號，非今日新發） · `:(d&&d.last_scan_time?toTaipeiHM(d.last_scan_time)+' · ':''))+(sigs.length?[nb?nb+' 檔多方':'',ns?ns+' 檔空方':''].filter(Boolean).join('、'):'尚無訊號');
  if(!sigs.length){el.innerHTML=`<div class="o-empty"><span class="ic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M13 2L4 14h7l-1 8 9-12h-7z"/></svg></span><b>今日尚無訊號</b><p>每個交易日 08:20 開盤前定案正式訊號，有訊號會出現在這裡。</p></div>`;el.style.display='flex';return;}
  el.style.display='';
  const s=sigs[0],buy=s.direction==='buy',cd=s.code||s.ticker;
  const pts=[s.stop_loss,s.entry_zone_low,s.entry_zone_high,s.tp1,s.tp2,s.current_price].map(Number).filter(isFinite);
  const lo=Math.min(...pts),hi=Math.max(...pts),rg=(hi-lo)||1,P=v=>((Number(v)-lo)/rg*100).toFixed(1)+'%';
  const zl=Math.min(s.entry_zone_low,s.entry_zone_high),zh=Math.max(s.entry_zone_low,s.entry_zone_high);
  const lab=[['停損',s.stop_loss],['進場',(zl+zh)/2],['目標 1',s.tp1],['目標 2',s.tp2]].filter(x=>isFinite(Number(x[1])));
  el.innerHTML=`<div style="display:flex;flex-direction:column;gap:14px">
    <div style="display:flex;align-items:center;gap:10px;cursor:pointer" onclick="goToInstrument('${jsA(v4oE(cd))}')">${v4oAv(s.name,0)}<span class="o-nm">${v4oE(s.name)}<small>${v4oE(cd)} · ${v4oE(s.sector||'未分類')}</small></span><span class="o-tag solid-${buy?'up':'dn'}">${buy?'多':'空'} · ${v4oE(s.score)}</span></div>
    <div style="display:flex;align-items:baseline;gap:8px"><span class="o-big">${v3Fmt(s.current_price)}</span>${v4oTag(s.change_pct)}</div>
    ${s.reason_brief?`<div style="font-size:12px;line-height:18px;color:var(--t2)">${v4oE(s.reason_brief)}</div>`:''}
    <div><div class="o-lad"><div class="tk"></div><div class="zn" style="left:${P(zl)};width:${((zh-zl)/rg*100).toFixed(1)}%"></div>${lab.map(([k,v])=>{const f=(Number(v)-lo)/rg;return `<span class="lb" style="left:${P(v)};transform:translateX(${f<.08?'0':f>.92?'-100%':'-50%'})">${k}</span>`;}).join('')}<div class="pt" style="left:${P(s.current_price)}"></div></div>
      <div style="display:flex;justify-content:space-between;font:500 11px/14px var(--mono)"><span class="down">${v3Fmt(s.stop_loss)}</span><span style="color:var(--acc)">${v3Fmt(zl)}–${v3Fmt(zh)}</span><span class="up">${v3Fmt(s.tp1)}</span><span class="up">${v3Fmt(s.tp2)}</span></div></div>
    <div class="o-inset" style="display:grid;grid-template-columns:1fr 1fr;gap:10px"><div class="o-stat">規則試算股數<b>${s.suggested_shares>0?Number(s.suggested_shares).toLocaleString()+' 股':'—'}</b></div><div class="o-stat">單筆風險<b>${s.risk_pct!=null?safeN(s.risk_pct,2)+'%':'—'}</b></div></div>
    ${sigs.length>1?`<span class="o-lk" onclick="go('signals')">另有 ${sigs.length-1} 檔訊號 →</span>`:''}</div>`;
}

// 持倉追蹤：系統追蹤中的訊號部位（/api/positions open）
async function v4oPositions(n){
  const el=document.getElementById('v4o-pos'),mt=document.getElementById('v4o-pos-mt');if(!el)return;
  /* 2026-12-06 隱私方案 B：持倉只給站主，會員不呼叫。12/07：登入身分晚到時（is-owner 尚未設好）最多再等 10 秒，避免站主持倉卡空白 */
  if(!document.documentElement.classList.contains('is-owner')){if(!n){window._v4oOpen=[];try{v4oAttn();}catch(e){}}if((n|0)<40)setTimeout(()=>v4oPositions((n|0)+1),250);return;}   /* 2026-12-06 隱私方案 B：持倉只給站主，會員不呼叫 */
  let op=[];try{const r=await fetch('/api/positions',{cache:'no-store'});if(!r.ok)throw new Error(r.status);const j=await r.json();op=j.open||[];}
  catch(e){el.innerHTML='<div class="o-lbl">持倉載入失敗</div>';if(mt)mt.textContent='—';window._v4oOpen='err';try{v4oAttn();}catch(e2){}return;}
  window._v4oOpen=op;try{v4oAttn();}catch(e){}
  if(mt)mt.textContent=`${op.length} 檔追蹤中`;
  if(!op.length){el.innerHTML=`<div class="o-empty"><span class="ic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M5 7h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2z M9 7V5h6v2 M3 12h18"/></svg></span><b>目前沒有持倉</b><p>訊號成立後系統會自動追蹤停損與目標，跌破停損時提醒。</p><button class="btn sm" onclick="go('signals')">看今日訊號</button></div>`;return;}
  el.innerHTML=op.slice(0,4).map((p,i)=>{const buy=p.direction==='buy',last=p.last==null?NaN:Number(p.last),en=Number(p.entry),pnl=(isFinite(last)&&en)?((buy?last-en:en-last)/en*100):null;
    return `<div class="o-row2" style="align-items:center;cursor:pointer" onclick="goToInstrument('${jsA(v4oE(p.code))}')">${v4oAv(p.name,i)}<span class="o-nm">${v4oE(p.name)}<small>${v4oE(p.code)} · ${buy?'多':'空'} · 持有 ${p.days_held??'—'} 日</small></span>
      <span style="text-align:right"><span style="display:block;font:500 14px/18px var(--sans);font-variant-numeric:tabular-nums">${v3Fmt(last)}</span><span class="${v3Cls(pnl)}" style="font-size:12px">${pnl==null?'—':(pnl>0?'+':'')+pnl.toFixed(2)+'%'}</span></span></div>`;}).join('');
}

// 通知：會員站內通知；登入功能關閉時改列系統事件
async function v4oNotes(){
  const el=document.getElementById('v4o-nt'),mt=document.getElementById('v4o-nt-mt');if(!el)return;
  /* 2026-12-03 外行人首測 #8：原本這張卡讀另一份資料（到價通知），鈴鐺顯示 45 則、這裡卻寫 0 則。
     改成與鈴鐺、通知中心同一份清單、同一個「已讀到哪裡」基準，三處數字一致。 */
  if(!_eventsOk)await loadEvents();
  if(!_eventsOk){el.innerHTML='<div class="o-lbl" style="padding:12px 0">通知暫時無法載入，稍後會自動重試</div>';if(mt)mt.textContent='—';return;}
  const seen=evLastSeen(),unread=evUnreadMkt(seen),sysN=_events.filter(e=>e.ts>seen&&evIsSys(e)).length;
  const rows=_events.filter(e=>!evIsSys(e)).slice(0,5).map(e=>({t:String(e.title||'').replace(/^[ℹ⚠️\s]+/,''),m:e.body||'',at:e.ts,c:e.ts>seen?'var(--acc)':'var(--t3)'}));
  window._v4oUnread=unread;try{v4oAttn();}catch(e){}
  if(mt)mt.textContent=`${unread} 則未讀${sysN?` · 系統 ${sysN}`:''}`;
  if(!rows.length){el.innerHTML='<div class="o-lbl" style="padding:12px 0">目前沒有通知</div>';return;}
  el.innerHTML=rows.map(n=>`<div class="o-row2"><i style="width:8px;height:8px;border-radius:50%;margin-top:6px;flex:none;background:${n.c}"></i><span style="flex:1;min-width:0"><span style="display:block;font:500 13px/18px var(--sans)">${v4oE(n.t)}</span><span style="display:block;font-size:12px;line-height:17px;color:var(--t3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${v4oE(n.m)}</span></span><span style="font:400 11px/18px var(--mono);color:var(--t3)">${n.at?toTaipeiHM(n.at)||'':''}</span></div>`).join('');
}

// 本週財經日曆：週一到週五，依日期分欄；高重要度加框
function v4oCal(){
  const el=document.getElementById('v4o-cal'),mt=document.getElementById('v4o-cal-mt');if(!el)return;
  const d=_econ.data;if(!d)return;
  if(d.status==='no_source'||d.status==='fetch_failed'){el.innerHTML=`<div class="o-lbl" style="padding:12px 0">${d.status==='fetch_failed'?'美國總經數據來源這次抓不到，稍後自動重試':'美國總經數據暫不提供'}；台股除權息、營收公布與期權結算請見「財經日曆」頁</div>`;if(mt)mt.textContent='';return;}
  /* 12/06：週六、週日改顯示下週一到週五（原本週末看到的是已過去的這一週） */
  const tw=new Date(Date.now()+8*3600e3),wd=(tw.getUTCDay()+6)%7,mon=new Date(Date.UTC(tw.getUTCFullYear(),tw.getUTCMonth(),tw.getUTCDate()-wd+(wd>=5?7:0)));
  const iso=x=>x.toISOString().slice(0,10),today=iso(tw);
  const days=[0,1,2,3,4].map(i=>{const x=new Date(mon.getTime()+i*864e5);return {iso:iso(x),n:x.getUTCDate(),wk:'週'+'一二三四五'[i]};});
  const evs=(d.events||[]).filter(e=>e.date>=days[0].iso&&e.date<=days[4].iso&&e.importance!=='低');
  const hi=evs.filter(e=>e.importance==='高').length;
  if(mt)mt.textContent=`${wd>=5?'下週 ':''}${days[0].iso.slice(5).replace('-','/')} – ${days[4].iso.slice(5).replace('-','/')} · 高重要度 ${hi} 則 · 時間為台北時間`;
  el.innerHTML=`<div class="o-week">${days.map(x=>{const de=evs.filter(e=>e.date===x.iso);return `<div class="o-day"><div class="o-dh${x.iso===today?' today':''}"><span>${x.wk}</span><b>${x.n}</b></div>
    ${de.length?de.slice(0,4).map(e=>`<div class="o-ev${e.importance==='高'?' hi':''}${x.iso<today?' past':''}"><div class="m"><span>${v4oE(e.time||'—')}</span><span class="o-cc">US</span>${e.importance==='高'?'<i class="c10-hi" style="--cc:var(--acc)">重要</i>':''}</div><div class="t">${v4oE(e.zh)}</div></div>`).join(''):'<div class="o-lbl" style="padding:4px 10px">—</div>'}</div>`;}).join('')}</div>`;
}

// 類股漲跌（等權平均）：/api/market/rankings 的產業平均漲跌（前 4＋後 4）；不是資金流（12/21 E06 改名）
function v4oSectors(heat,date){
  const el=document.getElementById('v4o-sec');if(!el)return;
  const h=heat||[];if(!h.length){el.innerHTML='<div class="o-lbl">暫無資料</div>';return;}
  const hs=[...h.slice(0,4),...h.slice(-4)].filter((x,i,a)=>a.indexOf(x)===i).sort((a,b)=>b.avg-a.avg);
  const mx=Math.max(...hs.map(x=>Math.abs(x.avg)))||1;
  const mt=document.getElementById('v4o-sec-mt');if(mt)mt.textContent=(date?date.slice(5).replace('-','/')+' · ':'')+'產業平均漲跌幅';
  el.innerHTML=hs.map(x=>{const w=(Math.abs(x.avg)/mx*100).toFixed(0)+'%';return `<div class="o-sb" onclick="goToInstrument('${jsA(v4oE((x.leader||{}).code))}')" title="領漲：${v4oE((x.leader||{}).name)}"><span>${v4oE(x.sector)}</span><span class="l"><i style="width:${x.avg<0?w:'0%'};background:var(--o-cd)"></i></span><span><i style="width:${x.avg>0?w:'0%'};background:var(--o-cu)"></i></span><span class="v ${v3Cls(x.avg)}">${(x.avg>0?'+':x.avg<0?'−':'')+Math.abs(x.avg).toFixed(2)}%</span></div>`;}).join('');
}

function renderLatestSignals(sigs){
  // 2026-10-23 v3：改為三欄訊號卡（名稱代號、現價與漲跌、評分、進場／停損／目標、規則試算股數、產生時間）
  const el=document.getElementById('latest-signals');
  if(!sigs||!sigs.length){el.innerHTML='<div class="panel" style="grid-column:1/-1"><div class="empty"><div class="empty-label">今日尚無訊號</div>每個交易日 08:20 開盤前定案正式訊號</div></div>';return;}
  el.innerHTML=sigs.slice(0,3).map(s=>{const buy=s.direction==='buy';const cd=s.code||s.ticker;return `
    <article class="v3-sig" onclick="go('signals')">
      <div class="v3s-head"><span class="v3-av">${safe((s.name||'').slice(0,1),'?')}</span><div class="v3s-nm">${safe(s.name)}<small>${safe(cd)} · ${safe(s.sector,'未分類')}</small></div>${wlStar(s.ticker)}<span class="v3s-dir ${buy?'':'sell'}">${buy?'多':'空'}</span></div>
      <div class="v3s-px"><b>${safeN(s.current_price,2)}</b><span class="v3-tag ${v3Cls(s.change_pct)}">${v3Arr(s.change_pct)}${safeN(Math.abs(s.change_pct),2)}%</span><span class="v3s-sc">評分 <b>${safe(s.score,0)}</b> · ${GRADE_ZH[s.grade]||safe(s.grade)}</span></div>
      <div class="v3s-grid"><div><label>進場區</label><span>${safeN(s.entry_zone_low,2)}–${safeN(s.entry_zone_high,2)}</span></div><div><label>停損</label><span class="${buy?'down':'up'}">${safeN(s.stop_loss,2)}</span></div><div><label>目標 1</label><span class="${buy?'up':'down'}">${safeN(s.tp1,2)}</span></div></div>
      ${chaseHtml(s)}${fundChip(s)}
      <div class="v3s-foot"><span>${s.suggested_shares!=null?'建議 '+(+s.suggested_shares).toLocaleString()+' 股 · ':''}RR 1:${safeN(s.rr1,1)}</span><span>${s.generated_at?toTaipeiHM(s.generated_at):''}</span></div>
      <div class="v3s-foot">${qnBadge(s.quality_check,'獲利品質')}${qnBadge(s.news_check,'重大訊息')}<button class="btn sm" onclick="event.stopPropagation();qcRun('${esc2(cd)}')">下單前質檢</button></div>
    </article>`;}).join('');
}

// 資料新鮮度／完整度橫幅（第三方 brief §4#2）：醒目標示訊號的資料基準時間與市場資料是否完整/失敗
function renderSigFreshness(){
  const el=document.getElementById('sig-fresh-banner');if(!el)return;
  const st=_state||{},sys=st.system_status||{},issues=sys.data_issues||[];
  const scan=st.last_scan_time;
  let when='—';
  if(scan){const d=new Date(scan);if(!isNaN(d)){
    const mins=Math.floor((Date.now()-d.getTime())/60000);
    const ago=mins<1?'剛剛':mins<60?mins+' 分鐘前':mins<1440?Math.floor(mins/60)+' 小時前':Math.floor(mins/1440)+' 天前';
    when=d.toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false})+'（'+ago+'）';
  }}
  // 資料不完整：大盤/VIX/風控資料缺漏（data_issues），或大盤資料異常使環境分數為空
  const incomplete=issues.length>0||sys.env_score===null||sys.env_score===undefined;
  const c=incomplete?'var(--warn)':'var(--up)';
  const bg=incomplete?'rgba(234,179,8,.10)':'rgba(34,197,94,.08)';
  let html='<div style="border:1px solid '+c+';background:'+bg+';border-radius:10px;padding:10px 14px;font-size:12.5px;color:var(--t1)">';
  html+='<b>資料基準</b>：最後掃描 '+safe(when);
  if(incomplete){
    html+='　<span style="color:var(--down)">⚠️ 市場資料不完整</span>';
    if(issues.length)html+='<div style="margin-top:6px;color:var(--down)">'+issues.map(x=>'• '+safe(x)).join('<br>')+'</div>';
    else html+='<div style="margin-top:6px;color:var(--down)">• 大盤環境資料異常，環境評分暫不可用</div>';
  }else{
    html+='　<span style="color:var(--up)">✓ 市場資料完整</span>';
  }
  html+='<div style="font-size:11px;color:var(--t3);margin-top:6px">訊號以收盤為基準、收盤後產生，最早下一交易日開盤成交；此處標示資料新鮮度與完整度，資料缺漏時請降低對訊號的信賴。</div></div>';
  el.innerHTML=html;el.style.display='';
}
// ★ 2026-11-11 P2-C B04（研究脈絡）：策略版本/凍結日取自單一事實來源 risk_basis
//   （/api/public/summary risk.config_version＝strategy_version.config_hash[:12]），全頁一致、
//   不前端猜值；run_id 後端未記錄→誠實列缺口（scan_run_id 綁定為既宣告的資料契約缺口）。
async function tsCtx(){
  if(window._tsCtx)return window._tsCtx;
  try{const s=await pubJSON('/api/public/summary',10000);
    window._tsCtx={cfg:(s.risk||{}).config_version||null,eff:(s.risk||{}).effective_at||null};}
  catch(e){window._tsCtx={cfg:null,eff:null};}
  return window._tsCtx;
}
function tsCtxLine(extra,rid){
  // ★ 2026-11-12：scan_run_id 已落盤（LIVE07 完整版）——有 rid 顯示本批 run_id；
  //   無 rid（跨批頁面或舊資料）改指向逐筆紀錄，不再標「後端未記錄」。
  const c=window._tsCtx||{};
  /* 2026-12-03 隱私觀察員：批次代號只給站主看 */
  const _own=document.documentElement.classList.contains('is-owner');
  return `研究脈絡：策略版本 ${c.cfg?('champion-'+c.cfg):'未取得'}${c.eff?'（風控上限生效日 '+esc2(String(c.eff))+'）':''}${extra||''}${_own?` · run_id：${rid?esc2(String(rid)):'逐筆見訊號紀錄（2026-11-12 起記錄，舊訊號無）'}`:''}`;
}
// P2-B B03：移除單一篩選或重置全部（只動 select 值與重繪，不保存、不動資料）
function sigClearFilter(k){
  if(k==='dir'||k==='all')document.getElementById('sig-filter-dir').value='';
  if(k==='grade'||k==='all')document.getElementById('sig-filter-grade').value='';
  renderSignals();
}
function renderSignals(){
  const container=document.getElementById('signals-container');
  const fd=document.getElementById('sig-filter-dir').value;
  const fg=document.getElementById('sig-filter-grade').value;
  let sigs=[..._signals];
  if(fd)sigs=sigs.filter(s=>s.direction===fd);
  if(fg)sigs=sigs.filter(s=>s.grade===fg);
  document.getElementById('sig-filter-info').textContent=`顯示 ${sigs.length} / 共 ${_signals.length} 檔`;
  // ★ 2026-11-11 P2-B B03（篩選脈絡）：已選條件 chips＋一鍵重置；結果數在左側 info。純顯示、不保存檢視。
  {const ch=document.getElementById('sig-chips');
   if(ch){const chips=[];
     if(fd)chips.push([`方向：${fd==='buy'?'做多':'做空'}`,'dir']);
     if(fg)chips.push([`等級：${fg} 級`,'grade']);
     ch.innerHTML=chips.map(([t,k])=>`<button type="button" class="o-tag" style="cursor:pointer;border:0" onclick="sigClearFilter('${k}')" aria-label="移除篩選：${t}">${t} ✕</button>`).join('')
       +(chips.length?`<button type="button" style="border:0;background:none;cursor:pointer;font-size:11px;color:var(--c-brand,var(--acc))" onclick="sigClearFilter('all')">重置篩選</button>`:'');}}
  renderSigFreshness();
  const _sd=(_state&&_state.last_scan_time)?new Date(_state.last_scan_time):null;
  const scanDateStr=(_sd&&!isNaN(_sd))?_sd.toLocaleDateString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric'}):'—';
  // P2-C B04：研究脈絡行（策略版本/凍結日/批次 as_of；2026-11-12 起附本批 run_id）
  {const cx=document.getElementById('sig-ctx');
   if(cx){const _rid=((_signals||[]).find(s=>s&&s.scan_run_id)||{}).scan_run_id||null;
     if(window._tsCtx)cx.textContent=tsCtxLine(` · 批次 ${scanDateStr}${_sd?' '+_sd.toLocaleTimeString('zh-TW',{hour12:false,timeZone:'Asia/Taipei',hour:'2-digit',minute:'2-digit'}):''}`,_rid);
     else tsCtx().then(()=>{try{if(window._curPage==='signals')renderSignals();}catch(e){}});}}
  if(!sigs.length){container.innerHTML='<div class="empty"><div class="empty-label">訊號</div>無符合條件訊號</div>';return;}
  container.innerHTML=sigs.map(s=>{
    const isBuy=s.direction==='buy';
    const gc={A:'var(--up)',B:'var(--warn)',C:'var(--t3)'}[s.grade||'C'];
    const cMet=(s.conditions_met||[]).slice(0,5).map(c=>`<span style="color:var(--up);font-size:10px">• ${c}</span>`).join('<br>');
    const cFail=(s.conditions_fail||[]).slice(0,3).map(c=>`<span style="color:var(--warn);font-size:10px">• ${c}</span>`).join('<br>');
    return `<div class="sig-card ${isBuy?'':'sell'}">
      <div class="sig-head">
        <div style="display:flex;align-items:center;gap:0">
          <div><div class="sig-name">${escH(s.name||'')}${(s.code||s.ticker)?'（'+escH(s.code||s.ticker)+'）':''}</div><div class="sig-sub">${safe(s.sector)} · ${safe(s.size_cat)}</div></div>
          <span class="sig-badge ${s.direction}">${isBuy?'做多':'做空'}</span>${wlStar(s.ticker)}
        </div>
        ${sealHtml(s)}
      </div>
      <div class="sig-grid" style="grid-template-columns:repeat(5,1fr);margin-bottom:12px">
        <div class="sig-item"><label>現價</label><span>${safeN(s.current_price,2)}</span></div>
        <div class="sig-item"><label>進場區</label><span>${safeN(s.entry_zone_low,2)}~${safeN(s.entry_zone_high,2)}</span></div>
        <div class="sig-item"><label style="color:var(--down)">停損</label><span style="color:var(--down)">${safeN(s.stop_loss,2)}(-${safeN(s.sl_pct,1)}%)</span></div>
        <div class="sig-item"><label style="color:var(--up)">目標 1</label><span style="color:var(--up)">${safeN(s.tp1,2)}(+${safeN(s.tp1_pct,1)}%)</span></div>
        <div class="sig-item"><label style="color:var(--up)">目標 2</label><span style="color:var(--up)">${safeN(s.tp2,2)}(+${safeN(s.tp2_pct,1)}%)</span></div>
      </div>
      <div style="font-size:11px;color:var(--t3);margin:-6px 0 10px;line-height:1.5">※ 以上價位以<b>${s.target_session?'進場日前一個交易日的收盤':'當日收盤'}</b>為參考基準；${s.target_session?`最早於進場日 <b>${safe(s.target_session)}</b> 開盤成交`:'訊號收盤後才產生，實際最早只能<b>下一個交易日開盤</b>成交'}，開盤跳空時實際風報比會與此略有出入。</div>
      ${chaseHtml(s)}${fundChip(s)}
      <div class="note-box" style="margin:10px 0">
        建議 <b style="color:var(--t1)">${safe(s.suggested_lots,1)} 張</b>
        　風險 <b style="color:var(--down)">TWD ${(s.risk_twd||0).toLocaleString()}(${safeN(s.risk_pct,1)}%)</b>
        　費稅 TWD ${(s.roundtrip_cost||0).toLocaleString()}
      </div>
      <div style="font-size:11px;margin-bottom:10px;display:flex;gap:14px;flex-wrap:wrap;color:var(--t2)">
        <span>ADX <b style="color:var(--t1)">${safeN(s.adx_value,0)}</b></span><span>RSI <b style="color:var(--t1)">${safeN(s.rsi_value,0)}</b></span>
        <span>量比 <b style="color:var(--t1)">${safeN(s.vol_ratio,1)}x</b></span><span>週線 <b style="color:var(--t1)">${safe({strong_bullish:'強烈偏多',bullish:'偏多',neutral:'中性',bearish:'偏空',strong_bearish:'強烈偏空'}[s.weekly_bias]||s.weekly_bias,'—')}</b></span>
        ${s.inst_signal?`<span style="color:var(--accent)">${s.inst_signal}</span>`:''}
      </div>
      <div style="font-size:11px;margin-bottom:10px;display:flex;gap:14px;flex-wrap:wrap">${qnBadge(s.quality_check,'獲利品質')}${qnBadge(s.news_check,'重大訊息')}</div>
      ${cMet?`<details style="margin-bottom:8px"><summary style="cursor:pointer;font-size:10px;color:var(--t3);letter-spacing:.3px">條件詳情</summary><div style="margin-top:8px;line-height:2">${cMet}${cFail?'<br>'+cFail:''}</div></details>`:''}
      <div class="note-box" style="border-left-color:var(--line2);color:var(--t2)">${safe(s.reason_brief,'—')}</div>
      <div style="font-size:10.5px;color:var(--t3);margin-top:10px;display:flex;justify-content:space-between"><span>${s.grade&&GRADE_ZH[s.grade]?'評級 '+GRADE_ZH[s.grade]+'（規則強度，非獲利保證）':''}</span><span>資料基準 ${scanDateStr} · 有效 ${safe(s.expire_days,3)} 個交易日</span></div>
    </div>`;
  }).join('');
}

function renderMarketSummary(mo){
  const el=document.getElementById('market-summary');
  const fnRaw=mo.foreign?.net_buy_twd,fnOk=typeof fnRaw==='number'&&isFinite(fnRaw),fn=fnOk?fnRaw:0;   // 取不到顯示「—」，不當成 0
  el.innerHTML=`
    <div>
      <div class="kv"><span>市場狀態</span><span style="color:${mo.market_status==='stop'?'var(--alert)':mo.market_status==='caution'?'var(--warn)':'var(--t1)'}">${{stop:'重挫，暫停多單',caution:'偏弱，謹慎',normal:'正常'}[mo.market_status]||'—'}</span></div>
      <div class="kv"><span>情緒分數</span><span style="color:var(--accent)">${safeN(mo.sentiment_score,0)} / 100（${safe(mo.sentiment_zh)}）</span></div>
      ${roHas(mo,'vix')?'':`<div class="kv"><span>VIX</span><span style="color:${(mo.index?.vix?.price||20)>30?'var(--alert)':(mo.index?.vix?.price||20)>20?'var(--warn)':'var(--t1)'}">${safeN(mo.index?.vix?.price,1)}</span></div>`}
      <div class="kv"><span>外資動向</span><span style="color:${!fnOk?'var(--t3)':fn>=0?'var(--up)':'var(--down)'}">${!fnOk?'—':(fn>=0?'買超':'賣超')+' '+Math.abs(fn/1e8).toFixed(0)+' 億'}</span></div>
      <div class="kv"><span>數據更新</span><span style="color:var(--t3);font-weight:400">${toTaipeiHM(mo.fetched_at)||'—'} 台北（${ageLabel(ageMinutes(mo.fetched_at))}）</span></div>
    </div>`;
}

function renderMarket(d){
  const sys=d.system_status||{};
  document.getElementById('market-env-body').innerHTML=`
    <div>
      <div class="kv"><span>環境評分</span><span style="color:${sys.env_score==null?'var(--t3)':sys.env_score>=70?'var(--up)':sys.env_score>=40?'var(--warn)':'var(--alert)'}">${sys.env_score==null?'—':sys.env_score}/100</span></div>
      <div class="kv"><span>大盤狀態</span><span>${safe(sys.env_status)}</span></div>
      <div class="kv"><span>可交易</span><span style="color:${sys.can_trade?'var(--ok)':'var(--alert)'}">${sys.can_trade?'是':'否'}</span></div>
      <div class="kv"><span>外資訊號</span><span>${safe(sys.foreign_signal)}</span></div>
    </div>`;
  document.getElementById('cat-advice-body').innerHTML=Object.entries(sys.category_advice||{}).map(([cat,adv])=>
    `<div class="kv"><span>${cat}</span><span>${adv}</span></div>`
  ).join('');
}

// ★ 新增：2026-09-29——「交易歷史」跟「績效分析」兩頁的結果欄原本各自寫一份
// tp1/tp2/sl 才有對應標籤，其餘（尤其是到期強制平倉的 'expired'，見
// scanner.py _resolve_pending_signals 的說明）一律落到看不出意義的「—」，
// 讓使用者以為那筆交易的結果資料遺失了，其實只是沒有對應到標籤。這裡統一
// 一份完整映射，兩個表格共用。
const RESULT_LABEL={
  tp1:'<span class="tag green">目標 1</span>', tp2:'<span class="tag green">目標 2</span>',
  tp3:'<span class="tag green">TP3</span>', sl:'<span class="tag red">SL</span>',
  expired:'<span class="tag blue">到期出場</span>',
  unfilled:'<span class="tag" title="進場當日買不到或計畫已失效，不計入績效">未成交</span>',
};
function resultTag(result, pendingLabel){
  return RESULT_LABEL[result] || `<span class="tag blue">${pendingLabel}</span>`;
}
function renderHistory(d){
  const tbody=document.getElementById('history-tbody');
  // ★ 修正：2026-09-29——使用者回報「交易歷史頁顯示尚無記錄，但績效頁明明有
  // 交易資料」。根因：這裡原本讀的是 d.active_signals（「今日訊號」頁在用的
  // 「目前有效訊號」清單，隨時可能是空的——沒有未平倉部位時就是空陣列），
  // 跟「交易歷史」字面意思完全無關；已平倉的歷史交易其實一直都在
  // d.win_rate.recent_trades 裡（跟績效分析頁同一個母體，見
  // state_store.get_closed_trades()），只是這個頁面沒有去讀它。改成讀那裡。
  const sigs=(d.win_rate&&d.win_rate.recent_trades)||[];
  if(!sigs.length){tbody.innerHTML='<tr><td colspan="13" style="text-align:center;padding:30px;color:var(--t3)">尚無記錄</td></tr>';return;}
  tbody.innerHTML=sigs.map(s=>{
    const res=resultTag(s.result,'待結算');
    const pnl=s.pnl_twd||0;
    const genP=s.generated_at?taipeiParts(s.generated_at):null;
    const genDate=genP?`${genP.year}/${genP.month}/${genP.day}`:'—';   // 年月日都取台北時間（跨年時不混用瀏覽器年份）
    return `<tr>
      <td>${genDate}</td>
      <td><b>${escH(s.name||'')}</b>${s.code?'（'+escH(s.code)+'）':''}${s.research_only?' <span class="tag blue" style="font-size:9.5px">研究</span>':''}</td>
      <td style="color:var(--t3)">${safe(s.sector)}</td>
      <td><span class="tag ${s.direction==='buy'?'green':'red'}">${s.direction==='buy'?'多':'空'}</span></td>
      <td>${safeN(s.entry_price,2)}</td><td style="color:var(--down)">${safeN(s.stop_loss,2)}</td>
      <td style="color:var(--up)">${safeN(s.tp1,2)}</td>
      <td style="color:${s.score>=80?'var(--up)':s.score>=65?'var(--warn)':'var(--t3)'}">${safe(s.score,0)}</td>
      <td>${safeN(s.adx_value,0)}</td><td>${safeN(s.rsi_value,0)}</td><td>${safeN(s.vol_ratio,1)}x</td>
      <td>${res}</td>
      <td style="color:${clr(pnl)}">${pnl===0?'—':(pnl>0?'+':'')+pnl.toLocaleString()}</td>
    </tr>`;
  }).join('');
}

function renderPerf(wr){
  // ★ 修正：2026-09-29——跟上面 renderKPIs() 同一個 falsy-0 bug：0%勝率（有
  // 已平倉交易、只是全輸）被誤判成「沒有資料」。同樣改用 wr.closed 判斷。
  const hasClosedTrades=(wr.closed||0)>0;
  setEl('p-total',safe(wr.total,0));setEl('p-wr',hasClosedTrades?safeN(wr.win_rate,1)+'%':'—%');
  // ★ 2026-11-11 LIVE05：明確分母。勝率＝觸及停利/分出勝負(排除逾期)；另列淨獲利/所有終止交易(含逾期)。
  const _dec=(wr.decided!==undefined?wr.decided:wr.closed)||0, _ct=(wr.closed_total!==undefined?wr.closed_total:wr.total)||0,
        _th=(wr.target_hit!==undefined?wr.target_hit:wr.wins);
  setEl('p-wr-sub', _th!==undefined
    ? `觸及停利 ${_th}/${_dec}（排除逾期 ${wr.expired||0}）`+(wr.net_profitable!==undefined?`　｜　淨獲利 ${wr.net_profitable}/${_ct}（${safeN(wr.net_profitable_rate,1)}%）`:'')
    : (wr.wins!==undefined?`${wr.wins}勝 / ${wr.losses}負`:''));
  setEl('p-dd',wr.max_drawdown?safeN(wr.max_drawdown,1)+'%':'—%');setEl('p-sharpe',wr.sharpe==null?'樣本不足':safeN(wr.sharpe,2));
  const pnl=wr.total_pnl||0;setEl('p-pnl',pnl===0?'—':(pnl>0?'+':'')+pnl.toLocaleString());setColor('p-pnl',clr(pnl));
  const trades=wr.recent_trades||[];
  // ★ 新增：2026-09-29——ETF 空單不計入上面「勝率」加總（見
  // state_store.get_performance_summary() 說明），但列表這裡仍然顯示，用
  // 「研究」標籤明確標出來，讓使用者自己判斷要不要參考，同時知道它沒有
  // 被算進上面的勝率數字，而不是誤以為勝率統計漏了這幾筆。
  setEl('recent-trades-note', wr.excluded_etf_short_count?`有 ${wr.excluded_etf_short_count} 筆 ETF 放空交易未計入上方勝率/損益（多數券商無法對 ETF、尤其債券 ETF 融券放空，僅供研究參考，見下方標「研究」的列）`:'');
  document.getElementById('recent-trades').innerHTML=trades.length?trades.map(t=>{
    const p=t.pnl_twd||t.pnl||0;
    const researchTag=t.research_only?' <span class="tag blue" style="font-size:9.5px">研究</span>':'';
    return `<tr><td>${safe(t.name||t.ticker)}${researchTag}</td><td><span class="tag ${t.direction==='buy'?'green':'red'}">${t.direction==='buy'?'多':'空'}</span></td>
      <td>${safeN(t.entry_price||t.entry,2)}</td>
      <td>${resultTag(t.result,'—')}</td>
      <td style="color:${clr(p)}">${p===0?'—':(p>0?'+':'')+p.toLocaleString()}</td></tr>`;
  }).join(''):'<tr><td colspan="5" style="text-align:center;padding:20px;color:var(--t3)">尚無記錄</td></tr>';
  const curve=(wr.equity_curve||[]).map(p=>typeof p==='object'?p.balance:p).filter(Boolean);
  {const cv=document.getElementById('equity-chart'),ph=document.getElementById('eq-empty');if(cv){cv.style.display=curve.length>1?'':'none';}
   if(!ph&&cv&&curve.length<=1){const d=document.createElement('div');d.id='eq-empty';d.className='eq-empty';d.textContent='已平倉交易累積到足夠筆數後，這裡會顯示資金曲線。';cv.parentNode.appendChild(d);}else if(ph&&curve.length>1){ph.remove();}}
  if(curve.length>1)eqChartLib().then(ok=>{if(!ok||!document.getElementById('equity-chart'))return;   /* 12/27：圖表套件用到才下載；外部 CDN 被擋時頁面其餘照常 */
    const ctx=document.getElementById('equity-chart').getContext('2d');
    if(_eqChart)_eqChart.destroy();
    _eqChart=new Chart(ctx,{type:'line',data:{labels:(wr.equity_curve||[]).map((p,i)=>(p.date||'').slice(5)||'起始'),datasets:[{data:curve,borderColor:_cv('--ink'),backgroundColor:_cv('--ink')+'12',borderWidth:1.5,pointRadius:0,fill:true,tension:0.25}]},
      options:{responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},plugins:{legend:{display:false},tooltip:{callbacks:{label:c=>'資金 TWD '+Math.round(c.parsed.y).toLocaleString()}}},scales:{x:{display:true,ticks:{color:_cv('--t3'),font:{size:12},maxTicksLimit:6},grid:{display:false}},y:{ticks:{color:_cv('--t3'),font:{size:12},callback:v=>v.toLocaleString()},grid:{color:_cv('--line')}}}}});
  });
}

/* 資金曲線用的圖表套件（60 KB）：只有這張圖用到，第一次要畫時才載入；載入失敗下次再試 */
let _eqLib=null;
function eqChartLib(){
  if(typeof Chart!=='undefined')return Promise.resolve(true);
  return _eqLib||(_eqLib=new Promise(ok=>{const e=document.createElement('script');e.src='https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.js';
    e.integrity='sha512-ZwR1/gSZM3ai6vCdI+LVF1zSq/5HznD3ZSTk7kajkaj4D292NLuduDCO1c/NT8Id+jE58KYLKT7hXnbtryGmMg==';e.crossOrigin='anonymous';e.referrerPolicy='no-referrer';
    e.onload=()=>ok(true);e.onerror=()=>{_eqLib=null;e.remove();ok(false);};document.head.appendChild(e);}));
}

function renderSidebar(d){
  setEl('market-session-side',d.market_session?.session_zh||'—');
  const scanStr=toTaipeiStr(d.last_scan_time);
  setEl('last-scan-side',scanStr?'最後掃描 '+scanStr:'尚未掃描');setEl('sb9-ago',scanStr?ageLabel(ageMinutes(d.last_scan_time)):'');
}

/* 2026-10-08 資料新鮮度：每分鐘查 /api/freshness，任一資料日期變新就自動重新載入相關畫面 */
let _frLast=null;
/* 12/20 工程審查 D01～D03：abnormal＝日期本身有問題（未來日期、格式不合法）；detail 細分提前公布、停滯、日曆不確定 */
const _FR_ST={ok:['最新','var(--ok,#16a34a)','ok'],late:['尚未更新','var(--warn,#d97706)','warn'],unknown:['無資料','var(--t3)',''],abnormal:['日期異常','var(--alert,#dc2626)','alert']};
const _FR_DT={early:'提前公布',stalled:'盤中快照停止更新',calendar_uncertain:'交易日曆無法確認',invalid:'日期格式不合法',future:'日期超過今天'};
function fr9Sum(d){const el=document.getElementById('fr9-body');if(!el)return;const it=d.items||[],c=k=>it.filter(i=>i.status===k);const late=c('late'),ab=c('abnormal');
  el.innerHTML=`<section class="o-card o-c12 h8-ks x9-k4" aria-label="資料狀態摘要">${x9Kpi('資料項目',it.length,'檢查時間 '+escH(String(d.now||'').slice(5,16)))}${x9Kpi('已是最新',c('ok').length,'日期符合應有日期')}${x9Kpi('尚未更新',late.length,late.length?late.slice(0,3).map(i=>escH(i.name)).join('、')+(late.length>3?' 等':''):'全部到位',late.length?'warn':'')}${x9Kpi(ab.length?'無資料／日期異常':'無資料',c('unknown').length+ab.length,ab.length?'日期異常：'+ab.slice(0,3).map(i=>escH(i.name)).join('、'):(d.calendar==='uncertain'?'交易日曆暫時無法確認':'來源尚未提供'),ab.length?'warn':'')}</section>`;}
/* 盤中報價逐一列出各指數日期（最舊的決定狀態）與最近一次成功更新時間 */
function frParts(i){const p=Array.isArray(i.parts)?i.parts:[];if(!p.length&&!i.last_success)return '';
  return '<br><small style="color:var(--t3);font-size:11px;font-weight:400">'+p.map(x=>safe(x.name)+' '+(x.date?safe(String(x.date).slice(5)):'—')+(x.time?' '+safe(String(x.time).slice(0,5)):'')).join('・')+(i.last_success?'；最近成功 '+safe(String(i.last_success).slice(5)):'')+'</small>';}
async function pollFreshness(render){
  let d;try{d=await(await fetch('/api/freshness',{cache:'no-store'})).json();}catch(e){d=null;}
  if(!d||!d.items){   /* 12/06：讀取失敗不能讓首頁一直停在「載入中…」；已有上一次資料就沿用 */
    if(!_frLast||_frLast._err){_frLast={_err:true,items:[]};try{v4oAttn();}catch(e){}
      if(render||window._curPage==='freshness'){const tb=document.getElementById('fr-tbody');if(tb)tb.innerHTML='<tr><td colspan="6" style="text-align:center;padding:20px;color:var(--t3)">資料狀態暫時讀不到，稍後會自動重試</td></tr>';}}
    return;}
  const late=(d.late||[]).length;const b=document.getElementById('fr-late-badge');if(b)b.textContent=late?String(late):'';try{sb9Fresh(late,d);}catch(e){}
  if(_frLast&&!_frLast._err&&d.version!==_frLast.version){   /* 只和上一次「成功」的結果比較 */
    const prev={};(_frLast.items||[]).forEach(i=>prev[i.key]=i.date);
    const changed=d.items.filter(i=>i.date&&i.date!==prev[i.key]);
    if(changed.length){
      try{fetchState();fetchOverviewDash();}catch(e){}
      if(typeof _marketOverviewLoaded!=='undefined'&&_marketOverviewLoaded){try{fetchLiveStrip();fetchTaifexStrip();fetchMarketBreadth();fetchSectorPerf();}catch(e){}}
      if(window._curPage==='instrument'){try{const c=(document.getElementById('inst-ticker')||{}).value;if(c&&document.getElementById('inst-result')&&document.getElementById('inst-result').innerHTML)fetchInstrument();}catch(e){}}
      if(typeof toast==='function')toast('已更新最新資料：'+changed.map(i=>i.name+' '+i.date.slice(5)).join('、'));
    }
  }
  _frLast=d;
  try{v4oAttn();}catch(e){}
  if(render||window._curPage==='freshness'){
    try{fr9Sum(d);}catch(e){}
    const tb=document.getElementById('fr-tbody');
    const sm=window.innerWidth<640,dd=v=>v?(sm?v.slice(5):v):null;
    if(tb)tb.innerHTML=d.items.map(i=>{const st=_FR_ST[i.status]||_FR_ST.unknown,dt=_FR_DT[i.detail];return `<tr><td><b>${safe(i.name)}</b>${frParts(i)}</td><td class="num">${safe(dd(i.date))}</td><td class="num" style="color:var(--t3)">${safe(dd(i.expected))}</td><td style="white-space:nowrap"><span class="o-tag ${st[2]}">${st[0]}</span>${dt?'<br><small style="color:var(--t3);font-size:11px">'+dt+'</small>':''}</td><td class="fr-x" style="color:var(--t3);white-space:normal">${safe(i.source)}</td><td class="num fr-x" style="color:var(--t3)">${safe(i.publish)}</td></tr>`;}).join('');
    const n=document.getElementById('fr-note');
    if(n)n.innerHTML=`${d.calendar==='uncertain'?'<b style="color:var(--warn,#d97706)">各資料的應有日期暫時無法判斷，先顯示「—」，不會當成交易日硬判。</b><br>':''}檢查時間：${safe(d.now)}（台北）。「應有日期」＝今天若是交易日且已過官方公布時間，否則為上一個交易日；比應有日期新、但沒超過今天的資料標「提前公布」，超過今天或格式不對的標「日期異常」。<br>排程檢查：平日 14:00～24:00 每 5 分鐘、0:00～14:00 每 20 分鐘（週六上午也會補查週五深夜才公布的資料，週日不排程）；有人開啟網頁時若發現資料落後，符合條件時也會在背景補抓。以還沒更新或還沒有資料的項目為主重抓（部分資料會在公布前提前試抓，上市與上櫃日行情會在同一輪嘗試抓取）；網頁分頁在前景時每分鐘確認一次，有新資料會自動重新載入並提示。<br>「尚未更新」表示系統目前還沒拿到應有日期的資料：可能是官方還沒公布（各資料公布時間不同），也可能是抓取暫時失敗，系統會持續重試。`;
    pollSourceHealth();
  }
}
const _SH_ST={ok:['正常','var(--ok,#16a34a)','ok'],warn:['不穩','var(--warn,#d97706)','warn'],down:['異常','var(--alert,#dc2626)','alert'],limited:['額度達上限','var(--warn,#d97706)','warn'],unknown:['未測','var(--t3)','']};
function _agoTxt(s){if(s==null)return '—';if(s<60)return s+' 秒前';if(s<3600)return Math.round(s/60)+' 分前';if(s<86400)return Math.round(s/3600)+' 時前';return Math.round(s/86400)+' 天前';}
async function pollSourceHealth(){
  if(!(await _ownerNow())){const w=document.getElementById('sh-wrap');if(w)w.hidden=true;return;}   // 一般會員不發站主專用請求（避免 403）
  let d;try{d=await(await fetch('/api/source_health',{cache:'no-store'})).json();}catch(e){return;}
  /* 2026-12-03 隱私：資料來源連線狀態屬系統內部資訊，只有站主看得到（會員端點回 403） */
  const shw=document.getElementById('sh-wrap');if(shw)shw.hidden=!(d&&Array.isArray(d.sources));if(!(d&&Array.isArray(d.sources)))return;
  const tb=document.getElementById('sh-tbody');if(!tb)return;
  const rows=(d&&d.sources)||[];
  if(!rows.length){tb.innerHTML='<tr><td colspan="6" style="text-align:center;padding:20px;color:var(--t3)">本次啟動後尚未對外抓取任何來源（盤後掃描或有人瀏覽時會開始累積）</td></tr>';return;}
  tb.innerHTML=rows.map(r=>{const st=_SH_ST[r.state]||_SH_ST.unknown;
    const lat=(r.p50_ms!=null?Math.round(r.p50_ms):'—')+' / '+(r.last_ms!=null?Math.round(r.last_ms):'—')+' ms';
    const rate=r.success_rate!=null?(r.success_rate+'%'):'—';
    const rateC=r.success_rate==null?'var(--t3)':(r.success_rate>=90?'var(--t1)':(r.success_rate>=60?'var(--warn)':'var(--alert)'));
    return `<tr><td><b>${safe(r.name)}</b><br><small style="color:var(--t3);font-size:11px">${safe(r.host)}</small></td>`+
      `<td style="white-space:nowrap"><span class="o-tag ${st[2]}">${st[0]}</span></td>`+
      `<td class="num" style="color:${rateC}">${rate}<small style="color:var(--t3);font-size:11px">（${r.attempts} 次）</small></td>`+
      `<td class="num" style="color:var(--t3)">${lat}</td>`+
      `<td class="num fr-x" style="color:var(--t3)">${_agoTxt(r.last_success_ago)}</td>`+
      `<td class="fr-x" style="color:var(--alert);white-space:normal;font-size:11px">${r.last_err?safe(r.last_err):''}</td></tr>`;}).join('');
}
/* 2026-10-08 總覽市場儀表板：排行速覽、籌碼速覽、產業熱度；底部狀態列 */
const _ovdPct=v=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(2)+'%';
const _ovdBg=v=>v>0?'background:color-mix(in srgb,var(--up) 12%,transparent);color:var(--up)':v<0?'background:color-mix(in srgb,var(--down) 12%,transparent);color:var(--down)':'color:var(--t3)';
function _ovdRows(list,valFn){
  if(!list||!list.length)return '<div class="empty" style="padding:18px">暫無資料</div>';
  return list.map(r=>`<div class="ovd-row" onclick="goToInstrument('${jsA(escH(r.code))}')"><span class="nm">${safe(r.name)}<small>${safe(r.code)}${r.market==='OTC'?'・櫃':''}${r.backup?'・'+safe(r.backup_src||'Yahoo')+' 備援':''}</small></span><span class="px">${r.close!=null?_fmtN(r.close,2):'—'}</span><span class="ch" style="${_ovdBg(valFn?0:r.change_pct)}">${valFn?valFn(r):_ovdPct(r.change_pct)}</span></div>`).join('');
}
async function fetchOverviewDash(){
  try{
    const d=await(await fetch('/api/market/rankings',{cache:'no-store'})).json();if(d.error)throw 0;
    /* 兩市場日期或行情階段不同時不跨市場混排：各取前 3 名（Codex 排行榜審查） */
    const M=d.markets||{},_sp=!!d.dates_mismatch,all=(k,f)=>_sp?[...((M.TSE||{})[k]||[]).slice().sort(f).slice(0,3),...((M.OTC||{})[k]||[]).slice().sort(f).slice(0,3)]:[...((M.TSE||{})[k]||[]),...((M.OTC||{})[k]||[])].sort(f).slice(0,6);
    const g=all('gain',(a,b)=>b.change_pct-a.change_pct),l=all('loss',(a,b)=>a.change_pct-b.change_pct),v=all('value',(a,b)=>b.value_yi-a.value_yi);
    setHtml('ovd-gain',_ovdRows(g));setHtml('ovd-loss',_ovdRows(l));
    setHtml('ovd-value',_ovdRows(v,r=>`<span style="color:var(--t1)"${r.value_est?' title="盤中估算＝成交價×成交量；收盤後改用官方成交金額"':''}>${r.value_est?'≈':''}${_fmtN(r.value_yi,1)} 億</span>`));
    setEl('ovd-date',d.date?`${d.date}${d.phase==='intraday'?' 盤中':''}　上市＋上櫃；漲跌幅排除 ETF 與成交量未滿 500 張，成交值含 ETF`:(_sp?`${x6RkLbl(d,'ALL')}　上市、上櫃各前 3 名（行情時間不同，不混排）`:''));
    const _xo=x6Sec(d),h=_xo.heat,hs=[...h.slice(0,4),...h.slice(-4).reverse()];
    try{v4oSectors(h,d.date||(_xo.only&&((d.sectors_by_market||{})[_xo.only]||{}).date));}catch(e){}
    setHtml('ovd-heat',hs.length?`<div class="ovd-heat">${hs.map(x=>`<div class="hr" onclick="goToInstrument('${jsA(escH(x.leader.code))}')" title="領漲：${escH(x.leader.name)}"><span>${safe(x.sector)}</span><b style="color:${_col(x.avg)}">${_ovdPct(x.avg)}</b></div>`).join('')}</div>`:'<div class="empty" style="padding:18px">暫無資料</div>');
  }catch(e){['ovd-gain','ovd-loss','ovd-value','ovd-heat'].forEach(id=>setHtml(id,'<div class="empty" style="padding:18px">載入失敗，稍後自動重試</div>'));}
  try{
    const t=await(await fetch('/api/taifex',{cache:'no-store'})).json();
    const it=t.items||{},_tx=w=>{const x=it[w]||{};return x.tx_net_oi!=null?x.tx_net_oi:(x.equiv_net_oi!=null?x.equiv_net_oi:null);},f=_tx('外資及陸資'),tr=_tx('投信'),dl=_tx('自營商');
    const fn=(_state&&_state.market_overview&&_state.market_overview.foreign)||{};const fv=typeof fn.net_buy_twd==='number'?fn.net_buy_twd:null;
    const cell=(lab,v,u)=>`<div><dt>${lab}</dt><dd style="color:${v==null?'var(--t3)':_col(v)}">${v==null?'—':_sg(v)}<small style="font-size:11px;color:var(--t3);margin-left:3px">${u}</small></dd></div>`;
    setHtml('ovd-chip',`<dl class="ovd-kv" style="margin:0">${cell('外資期貨淨部位',f,'口')}${cell('投信期貨淨部位',tr,'口')}${cell('自營商期貨淨部位',dl,'口')}
      <div><dt>Put/Call 未平倉比</dt><dd>${t.pcr?t.pcr.oi_ratio+'<small style="font-size:11px;color:var(--t3);margin-left:3px">%</small>':'—'}</dd></div>
      <div><dt>前十大交易人淨部位</dt><dd style="color:${t.large?_col(t.large.top10_net):'var(--t3)'}">${t.large?_sg(t.large.top10_net):'—'}<small style="font-size:11px;color:var(--t3);margin-left:3px">口</small></dd></div>
      <div><dt>外資現貨買賣超</dt><dd style="color:${fv==null?'var(--t3)':_col(fv)}">${fv==null?'—':_sg(fv/1e8,1)}<small style="font-size:11px;color:var(--t3);margin-left:3px">億</small></dd></div></dl>`);
    setEl('ovd-chip-date',t.date?`期貨 ${t.date}・臺股期貨(TX)`:'');
  }catch(e){setHtml('ovd-chip','<div class="empty" style="padding:18px">載入失敗，稍後自動重試</div>');}
  try{loadMarketInstFlow('ovd-inst-flow');}catch(e){}
  try{loadWorld();}catch(e){}
  try{loadEcon();}catch(e){}
}
// 全球市場看板（指數期貨／全球指數／商品·外匯·債券）——資料來自 /api/world（yfinance，排程預熱）
var _world={data:null,tab:'futures'};
async function loadWorld(){
  try{const r=await fetch('/api/world',{cache:'no-store'});if(!r.ok)return;_world.data=await r.json();worldDraw();}catch(e){}
}
function _wcard(it){
  const c=it.chg,up=c>0,down=c<0,col=(!it.ok||c==null)?'var(--t3)':up?'var(--up)':down?'var(--down)':'var(--t2)';
  const arrow=(!it.ok||c==null)?'':up?'▲':down?'▼':'';
  const val=(it.ok&&it.price!=null)?_fmtN(it.price,2):'<span style="color:var(--t3);font-size:13px;font-weight:500">暫無</span>';
  const chg=(it.ok&&c!=null)?`${arrow} ${it.chg_pt!=null?_sg(it.chg_pt,2):''}（${_sg(c,2)}%）`:'';
  // LIVE08 資料契約：逐項顯示來源資料日（該標的最後一根日線的交易日），後端沒給就不顯示、不以全板時間冒充
  const asof=it.asof?`<div class="wc" style="color:var(--t3);font-size:10px" title="此標的資料自身最後交易日（日線，延遲）">資料日 ${escH(_wAd(it.asof))}</div>`:'';
  return `<div class="wcard"><div class="wn" title="${escH(it.name)}">${escH(it.name)}</div>`
    +`<div class="wp" style="color:${col}">${val}</div><div class="wc" style="color:${col}">${chg}</div>${asof}</div>`;
}
const _wAd=a=>a?String(a).slice(5).replace('-','/'):'';
const _wgrid=list=>`<div class="wgrid">${(list||[]).map(_wcard).join('')}</div>`;
function worldDraw(){
  try{v4oWorld();}catch(e){}
  const el=document.getElementById('world-body');if(!el||!_world.data)return;
  const d=_world.data;let html='';
  if(roOnly(d)){el.innerHTML=roNoteHTML('國際行情');return;}   /* 12/26 OWNER-1226-DATA-SCOPE */
  if(_world.tab==='futures')html=_wgrid(d.futures);
  else if(_world.tab==='indices')html=_wgrid(d.indices);
  else html=`<div class="wsub">商品</div>${_wgrid(d.commodities)}<div class="wsub">外匯</div>${_wgrid(d.fx)}<div class="wsub">債券殖利率（%）</div>${_wgrid(d.bonds)}`;
  el.innerHTML=html||'<div class="empty" style="padding:18px">暫無資料</div>';
  try{setEl('world-at',d.at?('更新 '+(toTaipeiStr(new Date(d.at*1000).toISOString())||'')):'');}catch(e){}
}
// 美國財經日曆（FMP＋FRED，兩者結合）——/api/econ-calendar（排程預熱）。時間為台北時間。
var _econ={data:null,filter:'key'};
async function loadEcon(){
  try{const r=await fetch('/api/econ-calendar',{cache:'no-store'});if(!r.ok)return;_econ.data=await r.json();econDraw();}catch(e){}
}
function econDraw(){
  try{v4oCal();}catch(e){}
  const el=document.getElementById('econ-body');if(!el||!_econ.data)return;
  const d=_econ.data;
  if(d.status==='fetch_failed'){el.innerHTML='<div class="empty" style="padding:20px">美國總經數據來源這次抓不到，稍後自動重試</div>';return;}
  if(d.status==='no_source'){
    const owner=_me&&_me.user&&_me.user.owner;
    el.innerHTML=`<div class="empty" style="padding:20px">${owner?'財經日曆尚未設定資料來源':'美國總經數據暫不提供'}${owner?'<br><span style="font-size:12px;color:var(--t3)">站主請到 Render 環境變數設定 FMP_API_KEY（必要）與 FRED_API_KEY（備援）</span>':''}</div>`;
    return;
  }
  // 2026-12-16：後端時間窗加寬到前 3 週、後 6 週（財經日曆頁要翻週）；這張卡維持原本的昨天起 14 天
  const _t0=new Date(Date.now()+8*3600e3),_lo=new Date(_t0-864e5).toISOString().slice(0,10),_hi=new Date(+_t0+14*864e5).toISOString().slice(0,10);
  let evs=(d.events||[]).filter(e=>e.date>=_lo&&e.date<=_hi);
  if(_econ.filter==='key')evs=evs.filter(e=>e.importance==='高'||e.importance==='中');
  if(!evs.length){el.innerHTML='<div class="empty" style="padding:20px">近期暫無符合條件的事件</div>';return;}
  const dot=i=>`<span class="econ-imp" style="background:${i==='高'?'var(--alert)':i==='中'?'var(--warn)':'var(--t3)'}" title="重要度：${i}"></span>`;
  const fmt=v=>v==null?'—':_fmtN(v,2);
  let html='',last='';
  evs.forEach(e=>{
    if(e.date!==last){last=e.date;html+=`<div class="econ-day">${escH(e.date)}（${escH(e.weekday||'')}）</div>`;}
    const u=e.unit?escH(e.unit):'';
    const uv=v=>v==null?'—':fmt(v)+u;   // 有值才帶單位，缺值顯示 —
    const actual=e.actual!=null?`　<b>公佈 ${uv(e.actual)}</b>`:'';
    html+=`<div class="econ-row"><div class="econ-tm">${escH(e.time||'—')}</div>`
      +`<div class="econ-ev"><div class="nm">${dot(e.importance)}${escH(e.zh)}</div>`
      +`<div class="mt">前值 ${uv(e.prev)}　預測 ${fmt(e.estimate)}${actual}</div></div></div>`;
  });
  if((d.sources||{}).fred&&typeof _FRED_NOTE!=='undefined')html+=`<p class="econ-src">${_FRED_NOTE}</p>`;   // 12/26 FRED 指定聲明
  el.innerHTML=html;
}
function updateStatusBar(){
  const tw=new Date(Date.now()+8*3600e3),h=tw.getUTCHours()*60+tw.getUTCMinutes(),wd=tw.getUTCDay(),open=wd>=1&&wd<=5&&h>=540&&h<=810;
  const pad=n=>String(n).padStart(2,'0');
  setEl('sb-time',`${tw.getUTCFullYear()}-${pad(tw.getUTCMonth()+1)}-${pad(tw.getUTCDate())} ${pad(tw.getUTCHours())}:${pad(tw.getUTCMinutes())}:${pad(tw.getUTCSeconds())} 台北`);
  // 以頂部市場標籤為準（已含國定假日判斷），抓不到才用時間推算
  const side=(document.getElementById('market-session-side')||{}).textContent||'',top=(document.getElementById('mkt-txt')||{}).textContent||'';
  const holiday=/假日|休市/.test(side)||top.trim()==='休市';
  setEl('sb-mkt',holiday?'休市':open?'盤中交易':(wd>=1&&wd<=5&&h<540?'盤前':'已收盤'));
  const dot=document.getElementById('sb-dot');if(dot)dot.classList.toggle('open',open&&!holiday);
  if(typeof _frLast!=='undefined'&&_frLast&&_frLast.items){const ok=_frLast.items.filter(i=>i.status==='ok').length;setEl('sb-fresh',`資料 ${_frLast.items.length} 項中 ${ok} 項已更新`);}   /* 12/21 E12：只代表資料日期，不代表來源健康 */
  if(_state&&_state.last_scan_time){setEl('sb-scan',toTaipeiStr(_state.last_scan_time)||'—');}
}
/* 2026-10-09 問題回報 */
const _fbTime=t=>{try{return toTaipeiStr(t)||t;}catch(e){return t;}};
function fbItemHtml(x,admin){
  return `<div class="fb-item"><div class="h"><span class="fb-st ${escH(x.status)}">${safe(x.status_zh)}</span><span class="fb-cat">${safe(x.category_zh)}</span><span>${safe(_fbTime(x.at))}</span>${x.page?`<span>頁面：${safe(TITLES[x.page]||x.page)}</span>`:''}${admin?`<span>${safe(x.name)}（${safe(x.email)}）</span>`:''}</div>
    <div class="m">${escH(x.message)}</div>${x.note?`<div class="n">站主回覆：${escH(x.note)}</div>`:''}
    ${admin?`<div class="mut" style="margin-top:6px">${safe((x.ctx||{}).ua)}　${(x.ctx||{}).vw||'?'}×${(x.ctx||{}).vh||'?'}　${safe((x.ctx||{}).theme)}</div>
    <div class="fb-adm-act"><select data-id="${escH(x.id)}" class="fb-sel">${Object.entries(window._fbStatuses||{}).map(([k,v])=>`<option value="${k}"${k===x.status?' selected':''}>${v}</option>`).join('')}</select><input class="fb-note" data-id="${escH(x.id)}" maxlength="500" placeholder="回覆會員（選填）" value="${escH(x.note||'')}"><button class="btn" onclick="fbSave('${escH(x.id)}')">儲存</button></div>`:''}</div>`;
}
async function fbLoadMine(){
  const el=document.getElementById('fb-mine');if(!el)return;
  try{const r=await fetch('/api/my/feedback',{cache:'no-store'});if(r.status===401){el.innerHTML='<div class="empty"><div class="empty-label">需要登入</div>登入後才能送出與查看回報</div>';return;}
    const d=await r.json();
    el.innerHTML=(d.items||[]).length?d.items.map(x=>fbItemHtml(x,false)).join(''):'<div class="empty"><div class="empty-label">還沒有回報</div>送出後會在這裡看到處理進度</div>';
  }catch(e){el.innerHTML='<div class="empty">載入失敗，請稍後再試</div>';}
}
(function(){document.addEventListener('input',e=>{if(e.target&&e.target.id==='fb-msg')setEl('fb-cnt',e.target.value.length+' / 2000');});})();
async function fbSubmit(ev){
  ev.preventDefault();
  const msg=document.getElementById('fb-msg').value.trim(),cat=(document.querySelector('input[name=fbcat]:checked')||{}).value;
  if(msg.length<5){toast('請至少描述 5 個字');return;}
  const btn=document.getElementById('fb-btn');btn.disabled=true;btn.textContent='送出中…';
  try{
    const r=await fetch('/api/my/feedback',{method:'POST',headers:TS_H,body:JSON.stringify({category:cat,message:msg,page:window._fbFrom||'',
      ctx:{ua:navigator.userAgent,vw:window.innerWidth,vh:window.innerHeight,theme:document.documentElement.getAttribute('data-theme')||'',mode:document.documentElement.classList.contains('force-mobile')?'mobile':'',dev:(()=>{try{return devInfoLines().map(([k,v])=>k+'：'+v).join('；');}catch(e){return '';}})()}})});
    const j=await r.json().catch(()=>({}));
    if(!r.ok){toast(j.error||'送出失敗');return;}
    document.getElementById('fb-msg').value='';setEl('fb-cnt','0 / 2000');setEl('fb-msg-st','已送出，感謝你的回報！');toast('已送出回報');fbLoadMine();
  }catch(e){toast('送出失敗，請稍後再試');}
  finally{btn.disabled=false;btn.textContent='送出回報';}
}
let _fbFilter='';
async function fbLoadAdmin(){
  const el=document.getElementById('fb-adm');if(!el)return;
  if(!(await adGuard(fbLoadAdmin)))return;   // 12/24：後台第二層密碼開啟時先登入後台（原本 401 顯示「需要站主身分」）
  try{const r=await fetch('/api/admin/feedback'+(_fbFilter?'?status='+_fbFilter:''),{cache:'no-store'});
    if(r.status===401){adLock('後台登入已逾時，請重新輸入後台密碼。');return;}
    if(r.status===403){el.innerHTML='<div class="empty">這個帳號不是站主帳號</div>';return;}
    if(!r.ok)throw 0;const d=await r.json();
    window._fbStatuses=d.statuses||{};
    const c=d.counts||{};setEl('fb-open-badge',c.open?String(c.open):'');
    setHtml('fb-adm-tabs',[['','全部'],...Object.entries(d.statuses||{})].map(([k,v])=>`<button class="${k===_fbFilter?'on':''}" onclick="_fbFilter='${k}';fbLoadAdmin()">${v}${k&&c[k]!=null?' '+c[k]:''}</button>`).join(''));
    el.innerHTML=(d.items||[]).length?d.items.map(x=>fbItemHtml(x,true)).join(''):'<div class="empty"><div class="empty-label">沒有回報</div>目前沒有符合條件的回報</div>';
  }catch(e){el.innerHTML='<div class="empty">暫時讀不到回報，請稍後重新整理</div>';}
}
async function fbSave(id){
  const sel=document.querySelector(`.fb-sel[data-id="${id}"]`),note=document.querySelector(`.fb-note[data-id="${id}"]`);
  const r=await fetch('/api/admin/feedback/status',{method:'POST',headers:TS_H,body:JSON.stringify({id,status:sel.value,note:note.value})});
  const j=await r.json().catch(()=>({}));toast(r.ok?'已更新':(j.error||'更新失敗'));if(r.ok)fbLoadAdmin();
}
function toast(msg){
  const t=document.createElement('div');t.className='toast';t.setAttribute('role','status');t.setAttribute('aria-live','polite');t.textContent=msg;
  document.body.appendChild(t);setTimeout(()=>t.remove(),3000);
}

document.addEventListener('DOMContentLoaded',()=>{
  fetchState();setInterval(()=>{if(!document.hidden)fetchState();},30000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)fetchState();});  /* 2026-12-03 稽核：背景分頁不再每 30 秒打 /api/state，切回來立刻補一次 */
  pollFreshness();setInterval(()=>{if(!document.hidden)pollFreshness();},60000);
  fetchOverviewDash();setInterval(()=>{if(!document.hidden&&window._curPage!=='marketoverview')fetchOverviewDash();},120000);
  updateStatusBar();setInterval(()=>{if(!document.hidden)updateStatusBar();},1000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)updateStatusBar();});  /* 2026-11-29：背景分頁不再每秒更新時鐘 */
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollFreshness();});
  /* 2026-12-03 自選股隱私：回到這個分頁時重新確認身分；若其他分頁已登出或換了帳號，清掉上一位的私人資料並重新載入 */
  document.addEventListener('visibilitychange',async()=>{
    if(document.hidden)return;
    try{await loadMe(true);}catch(e){}   /* 身分若已改變，loadMe 會清畫面並整頁重新載入 */
  });
  fetchMaterialNews();setInterval(()=>{if(!document.hidden)fetchMaterialNews();},600000);
});
/* 2026-11-29 無障礙（WCAG 2.1.1）：沒有 href 的 <a onclick>（報告目錄、首頁導覽、頁尾等）不在 Tab 順序內，
   既有的 a11yClickables 刻意排除 <a>，所以這裡只補這一類：tabindex＋role=link，Enter／空白鍵觸發點擊。
   側欄 .nav 等 div/span 已由 a11yClickables 處理，這裡不重複（避免一次按鍵觸發兩次）。當前頁 aria-current 見 go()。 */
(function(){
  const SEL='a[onclick]:not([href])';
  function enhance(){document.querySelectorAll(SEL).forEach(el=>{if(!el.hasAttribute('tabindex'))el.tabIndex=0;if(!el.hasAttribute('role'))el.setAttribute('role','link');});}
  document.addEventListener('keydown',e=>{
    if(e.key!=='Enter'&&e.key!==' ')return;
    const el=e.target;if(!el||!el.matches||!el.matches(SEL))return;
    e.preventDefault();el.click();
  });
  document.addEventListener('DOMContentLoaded',()=>{
    enhance();
    let q=false;
    new MutationObserver(ms=>{if(q)return;for(const m of ms)for(const n of m.addedNodes)if(n.nodeType===1){q=true;setTimeout(()=>{q=false;enhance();},60);return;}})
      .observe(document.body,{childList:true,subtree:true});
  });
})();
