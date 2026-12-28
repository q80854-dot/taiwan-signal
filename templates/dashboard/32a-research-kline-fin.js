function revStatusHtml(st){
  if(!st||st.error)return '';
  const e=fmtMinguoYM(st.expected_period),t=st.fetched_at?toTaipeiStr(new Date(st.fetched_at*1000).toISOString()):'—';
  const prog=st.n_total?`（全市場 ${st.n_expected}／${st.n_total} 檔已有 ${e}）`:'';
  const msg=st.is_latest?`<span style="color:var(--up)">✓ 已是最新一期（${e}）</span>`:`<span style="color:var(--warn)">尚未取得 ${e} 營收</span>${st.in_window?`：公司須於 ${st.deadline} 公布，系統公告期內每 10 分鐘自動更新${prog}`:''}`;
  return `<div class="kv"><span>營收新鮮度</span><span>${msg}　<button class="btn own-only" style="padding:2px 8px;font-size:11px" onclick="revRefresh(this)">立即更新營收</button></span></div><div style="font-size:10.5px;color:var(--t3)">來源：證交所／櫃買 OpenAPI，尚未更新時以公開資訊觀測站補上；資料取得時間 ${t}</div>`;
}
async function revRefresh(btn){
  btn.disabled=true;btn.textContent='更新中…';
  try{const r=await fetch('/api/revenue/refresh',{method:'POST',headers:{'X-TS':'1'}});const j=await r.json();toast(j.ok?`已更新，${j.changed} 檔有新一期營收`:(j.error||'更新失敗'));if(j.ok)fetchInstrument();}catch(e){toast('更新失敗');}
  btn.disabled=false;btn.textContent='立即更新營收';
}
/* 2026-10-08 個股研究補強：區間績效、三大法人近 20 日、融資融券 */
// 2026-10-11：個股研究延伸區塊——公司概況、技術指標解讀、籌碼結構（外資持股／集保大戶）、
// 賣空分析。全部優雅降級：對應資料缺就整塊不顯示（抓不到就不放空區塊）。
function _ciToneC(t){return t==='up'?'var(--up)':t==='down'?'var(--down)':t==='warn'?'var(--warn,#e0a63c)':'var(--t2)';}
function _companyProfileHtml(d){
  const CP=d.company_profile;if(!CP)return '';
  const cap=CP.capital?(CP.capital>=1e8?(CP.capital/1e8).toFixed(1)+' 億元':_fmtN(CP.capital,0)+' 元'):'';
  const kv=(l,v)=>v?`<div class="kv"><span>${l}</span><span>${safe(v)}</span></div>`:'';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">公司概況</div></div>
  <div class="panel card"><div class="panel-body">
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:0 26px">
      ${kv('董事長',CP.chairman)}${kv('總經理',CP.ceo)}${kv('發言人',CP.spokesman)}
      ${kv('成立日期',CP.established)}${kv('上市／上櫃日',CP.listed)}${kv('實收資本額',cap)}
    </div>
    ${CP.business?`<div style="font-size:12px;color:var(--t2);margin-top:8px;line-height:1.6"><b style="color:var(--t3)">主要業務</b>　${safe(CP.business)}</div>`:''}
    ${CP.website?`<div style="font-size:11px;margin-top:6px"><a class="lnk" href="${escH(safeU(CP.website))}" target="_blank" rel="noopener">公司官網 →</a></div>`:''}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所／櫃買中心 上市櫃公司基本資料（每日更新）</div>
  </div></div>`;
}
function _indicatorReadingHtml(d){
  const IR=d.indicator_reading;if(!IR||!IR.items||!IR.items.length)return '';
  const dot=t=>`<span style="color:${_ciToneC(t)}">${t==='up'?'▲':t==='down'?'▼':t==='warn'?'!':'•'}</span>`;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">技術指標解讀</div></div>
  <div class="panel card"><div class="panel-body">
    <div class="note-box" style="border-left-color:${_ciToneC(IR.overall.tone)};margin-bottom:10px"><b style="color:${_ciToneC(IR.overall.tone)}">總評</b>　${safe(IR.overall.text)}</div>
    ${IR.items.map(it=>`<div class="kv" style="align-items:flex-start"><span style="flex:0 0 108px">${dot(it.tone)} ${safe(it.label)}</span><span style="color:var(--t2);font-weight:400;text-align:left;flex:1;margin-left:12px">${safe(it.reading)}</span></div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">解讀由系統依本頁技術指標（與掃描同一套 indicators.py）自動生成，僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
function _ownershipHtml(d){
  // 只顯示「真的有資料」的項目；完全沒有就整塊不顯示（不留空白「—」卡片）。
  const FH=d.foreign_holding,DP=d.dispersion,BD=d.board_holding;
  const cards=[];
  if(FH&&FH.ratio!=null)cards.push(['外資及陸資持股比率',FH.ratio+'%',(FH.date?String(FH.date).replace(/^(\d{4})(\d{2})(\d{2})$/,'$2/$3')+' ':'')+(FH.ceiling!=null?'投資上限 '+FH.ceiling+'%':'')+(FH.stale?'（沿用前次資料）':'')]);
  if(BD&&BD.ratio!=null)cards.push(['董監事持股比率',BD.ratio+'%',BD.pledge_pct!=null?'設質 '+BD.pledge_pct+'%':'內部人']);
  if(DP&&DP.big_pct!=null)cards.push(['集保大戶持股（≥400 張）',DP.big_pct+'%',(DP.date?DP.date+' 集保結算所':'資料來源：集保結算所')+(DP.stale?'（沿用前次資料）':'')]);
  if(DP&&DP.small_pct!=null)cards.push(['散戶持股（≤10 張）',DP.small_pct+'%',DP.holders?_fmtN(DP.holders,0)+' 股東人數':'']);
  if(!cards.length)return '';
  const cols=cards.length;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">籌碼結構</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">
    ${cards.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">外資持股：${FH&&FH.market==='OTC'?'櫃買中心外資及陸資持股統計':FH&&FH.source==='finmind'?'證交所外資持股統計（經 FinMind 取得）':'證交所外資持股統計'}。董監持股：證交所／櫃買中心內部人持股申報，董事＋獨立董事＋監察人本人持股加總 ÷ 已發行股數（每月）。大戶／散戶：集保股權分散表（每週；大戶＝≥400 張級距合計）。僅供研究參考，不構成投資建議。</div>`;
}
function _analystHtml(d){
  // 法人目標價與評等（Yahoo 分析師共識）。無覆蓋就整塊不顯示（不留空殼、不編造）。
  const A=d.analyst_consensus;if(!A||A.target_mean==null)return '';
  const cur=A.current,up=(cur&&A.target_mean)?((A.target_mean-cur)/cur*100):null;
  const kpis=[['目標均價',_fmtN(A.target_mean,1),(A.n_analysts?A.n_analysts+' 位分析師':'')]];
  if(A.target_high!=null&&A.target_low!=null)kpis.push(['目標區間',_fmtN(A.target_low,1)+'–'+_fmtN(A.target_high,1),'']);
  if(A.rating_zh||A.rating_mean!=null)kpis.push(['綜合評等',safe(A.rating_zh||'—'),A.rating_mean!=null?'均值 '+A.rating_mean+'（1買–5賣）':'']);
  if(up!=null)kpis.push(['距現價',_sg(+up.toFixed(1))+'%',cur!=null?'現價 '+_fmtN(cur,1):'']);
  const cols=kpis.length;
  return `<div class="sec-label"><div class="bar"></div><div class="tx">法人目標價與評等</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(${cols},minmax(0,1fr))">
    ${kpis.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：${safe(A.source)}（彙整分析師估計；台股僅部分個股有覆蓋，無覆蓋即不顯示）。僅供研究參考，不構成投資建議。</div>`;
}
function _efficiencyHtml(d){
  // 經營效率天數（FinMind 官方財報，TTM）。必要科目不齊就整塊不顯示。
  const E=d.efficiency_days;if(!E||E.ccc==null)return '';
  const kpis=[['存貨週轉天數',_fmtN(E.dio,1)+' 天',''],['應收週轉天數',_fmtN(E.dso,1)+' 天',''],
              ['應付週轉天數',_fmtN(E.dpo,1)+' 天',''],['現金轉換循環',_fmtN(E.ccc,1)+' 天',E.period||'']];
  return `<div class="sec-label"><div class="bar"></div><div class="tx">經營效率天數</div></div>
  <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr))">
    ${kpis.map((c,i)=>`<div class="kpi"${i===0?' style="border-left:none"':''}><div class="kpi-label">${safe(c[0])}</div><div class="kpi-val" style="font-size:20px">${safe(c[1])}</div><div class="kpi-sub">${safe(c[2])}</div></div>`).join('')}
  </div>
  <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(E.source)}；資料截至 ${safe(E.as_of||'')}。現金轉換循環＝存貨＋應收−應付，天數越短周轉越快。僅供研究參考。</div>`;
}
function _shortAnalysisHtml(d){
  const M=d.margin,SH=(d.flags||{}).short;if(!M&&!SH)return '';
  const parts=[];
  if(M&&M.short_balance!=null)parts.push(`融券餘額 ${_fmtN(M.short_balance,0)} 張`+(M.short_balance_chg!=null?`（較前日 ${_sg(M.short_balance_chg)}）`:''));
  if(SH&&SH.sbl_short_lots!=null)parts.push(`借券賣出 ${_fmtN(SH.sbl_short_lots,0)} 張`+(SH.sbl_short_chg_lots!=null?`（${SH.chg_days} 日 ${_sg(SH.sbl_short_chg_lots)}）`:''));
  const ratio=(M&&M.margin_balance>0&&M.short_balance!=null)?(M.short_balance/M.margin_balance*100):null;
  const sVd=SH&&SH.short_vs_volume_days;
  let read,tone;
  if(sVd!=null&&sVd>=3){read=`空單餘額約為當日成交量的 ${sVd} 倍，水位偏高：看空力道強，但一旦回補／軋空可能快速助漲，雙面刃。`;tone='warn';}
  else if(ratio!=null&&ratio>30){read=`券資比偏高（${ratio.toFixed(1)}%），籌碼面對多方較不利，留意融券回補與軋空風險。`;tone='warn';}
  else if(!parts.length){read='暫無融券／借券資料（部分個股或上櫃股未涵蓋）。';tone='neutral';}
  else{read='融券與借券水位不高，空方壓力有限。';tone='neutral';}
  return `<div class="sec-label"><div class="bar"></div><div class="tx">賣空數據分析（融券＋借券）</div></div>
  <div class="panel card"><div class="panel-body">
    <div style="font-size:12.5px;color:var(--t2);line-height:1.7">${parts.join('；')||'—'}${ratio!=null?`；券資比 ${ratio.toFixed(1)}%`:''}。</div>
    <div class="note-box" style="margin-top:8px;border-left-color:${_ciToneC(tone)}">${read}</div>
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所融資融券餘額（MI_MARGN）、借券賣出餘額（TWT93U）、當日沖銷交易（TWTB4U）。空單「倍數」＝空單餘額 ÷ 當日成交量。</div>
  </div></div>`;
}
function instExtraHtml(d){
  let h='';h+=_companyProfileHtml(d);const L=d.ohlcv_long&&d.ohlcv_long.closes&&d.ohlcv_long.closes.length?d.ohlcv_long:d.ohlcv;
  const fmtPct=v=>v==null||!isFinite(v)?'—':`<span style="color:${clr(v)}">${v>0?'+':''}${v.toFixed(2)}%</span>`;
  const lots=v=>v==null?'—':`<span style="color:${_col(v)}">${_sg(v)}</span>`;
  if(L&&L.closes&&L.closes.length>5){
    // 只用同一條 K 線序列（還原價）計算，避免把未還原的即時價跟還原歷史混算；長歷史少了今天那根時，用一年日線補上同一根
    const c=L.closes.slice(),dts=(L.dates||[]).slice(),o1=d.ohlcv;
    if(o1&&o1.dates&&o1.dates.length&&dts.length&&o1.dates[o1.dates.length-1]>dts[dts.length-1]){c.push(o1.closes[o1.closes.length-1]);dts.push(o1.dates[o1.dates.length-1]);}
    const last=c[c.length-1];
    const n=c.length,ret=k=>n>k?(last/c[n-1-k]-1)*100:null;
    const y=String((d.info&&d.info.quote_date)||dts[dts.length-1]||'').slice(0,4);let ytd=null;
    for(let i=0;i<dts.length;i++){if(String(dts[i]).slice(0,4)===y){ytd=i>0?(last/c[i-1]-1)*100:null;break;}}
    const w=c.slice(-240),hi=Math.max(...w),lo=Math.min(...w);
    const v=(L.volumes||[]).slice(-20),av=v.length===20&&v.every(x=>x!=null&&isFinite(x)&&x>=0)?v.reduce((a,b)=>a+(+b),0)/20:null;   /* 20 日都有量才算（真零量計入、缺量就留空；Codex 第 9 輪） */
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">區間績效與價格位置</div></div>
    <div class="hero-row inst-perf" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="kpi" style="border-left:none"><div class="kpi-label">近 1 週／1 月</div><div class="kpi-val" style="font-size:17px">${fmtPct(ret(5))}　${fmtPct(ret(20))}</div></div>
      <div class="kpi"><div class="kpi-label">近 3 月／今年以來</div><div class="kpi-val" style="font-size:17px">${fmtPct(ret(60))}　${fmtPct(ytd)}</div></div>
      <div class="kpi"><div class="kpi-label">52 週高／低</div><div class="kpi-val" style="font-size:17px">${_fmtN(hi,2)}／${_fmtN(lo,2)}</div><div class="kpi-sub">距高點 ${fmtPct((last/hi-1)*100)}</div></div>
      <div class="kpi"><div class="kpi-label">20 日均量</div><div class="kpi-val" style="font-size:17px">${av==null?'—':_fmtN(av,0)}</div><div class="kpi-sub">張</div></div>
    </div>`;
  }
  const I=d.inst;
  if(I&&I.days&&I.days.length){
    const st=k=>{const v=I.streak[k]||0;return v?`<span style="color:${_col(v)}">連${v>0?'買':'賣'} ${Math.abs(v)} 日</span>`:'—';};
    const late=I.days[0].date<I.latest_market_date?`<div style="font-size:11px;color:var(--warn);margin-top:6px">${safe(I.latest_market_date)} 這天沒有這檔的資料</div>`:'';
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">三大法人買賣超（近 ${I.days.length} 日）</div></div>
    <div class="panel card"><div class="panel-body">
      <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:10px">
        <div class="kpi" style="border-left:none"><div class="kpi-label">外資 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.foreign)}／${lots(I.sum20.foreign)}</div><div class="kpi-sub">${st('foreign')}</div></div>
        <div class="kpi"><div class="kpi-label">投信 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.trust)}／${lots(I.sum20.trust)}</div><div class="kpi-sub">${st('trust')}</div></div>
        <div class="kpi"><div class="kpi-label">自營商 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.dealer)}／${lots(I.sum20.dealer)}</div></div>
        <div class="kpi"><div class="kpi-label">合計 5 日／20 日</div><div class="kpi-val" style="font-size:16px">${lots(I.sum5.total)}／${lots(I.sum20.total)}</div></div>
      </div>
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>日期</th><th style="text-align:right">外資</th><th style="text-align:right">投信</th><th style="text-align:right">自營商</th><th style="text-align:right">合計</th></tr></thead><tbody>
      ${I.days.slice(0,10).map(x=>`<tr><td>${safe(x.date)}</td><td style="text-align:right">${lots(x.foreign)}</td><td style="text-align:right">${lots(x.trust)}</td><td style="text-align:right">${lots(x.dealer)}</td><td style="text-align:right">${lots(x.total)}</td></tr>`).join('')}
      </tbody></table></div>${late}
      <div style="font-size:11px;color:var(--t3);margin-top:6px">${safe(I.source)}</div>
    </div></div>`;
  }else if((d.ticker||'').includes('.TWO')){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">三大法人買賣超</div></div><div class="panel card"><div class="panel-body"><div class="empty">暫時取不到這檔的三大法人逐日資料（上市來源為證交所 T86；上櫃與備援來源為 FinMind，需啟用且該檔有資料時才顯示）</div></div></div>`;
  }
  // 2026-10-16：全體法人資金流向改只放在「總覽」頁，個股研究頁不再重複顯示（使用者要求）。
  const P=d.peers;
  if(P&&P.rows&&P.rows.length>1){
    const n2=v=>v==null?'—':_fmtN(v,2);
    // 同業定位：本檔在整個產業中的相對排名（本益比越前面＝越便宜、殖利率越前面＝越高），母體 n 標清楚
    const posChip=(label,self,unit,rk,med,hint)=>{
      if(self==null||!rk)return '';
      const pct=Math.round(rk[0]/rk[1]*100);
      return `<div class="peer-pos"><div class="pp-k">${label}</div><div class="pp-v">${n2(self)}${unit}</div>`
        +`<div class="pp-r">同業第 <b>${rk[0]}</b>/${rk[1]}（前 ${pct}%，${hint}）</div>`
        +`<div class="pp-m">中位數 ${med==null?'—':n2(med)+unit}</div></div>`;
    };
    const posHtml=[posChip('本益比',P.self_pe,'',P.rank_by_pe,P.median_pe,'越前面越便宜'),
                   posChip('殖利率',P.self_yield,'%',P.rank_by_yield,P.median_yield,'越前面越高')].filter(Boolean).join('');
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">同產業比較（${safe(P.sector)}，共 ${P.n} 檔）</div></div>
    <div class="panel card"><div class="panel-body">
      <div style="font-size:12.5px;color:var(--t2);margin-bottom:8px">產業平均漲跌 ${P.avg_change_pct==null?'—':fmtPct(P.avg_change_pct)}${P.rank_by_change?`；本檔今日漲跌排第 <b>${P.rank_by_change}</b> / ${P.n_change||P.n}`:''}</div>
      ${posHtml?`<div class="peer-posrow">${posHtml}</div>`:''}
      <div style="overflow-x:auto"><table class="tbl"><thead><tr><th>股票</th><th style="text-align:right">股價</th><th style="text-align:right">漲跌</th><th style="text-align:right">成交金額(億)</th><th style="text-align:right">本益比</th><th style="text-align:right">殖利率</th><th style="text-align:right">淨值比</th></tr></thead><tbody>
      ${P.rows.map(x=>`<tr style="${x.self?'background:var(--accent-soft,rgba(37,99,235,.08));font-weight:600':''}"><td><a href="#" onclick="document.getElementById('inst-ticker').value='${jsA(x.code)}';fetchInstrument();return false" style="color:inherit">${safe(x.name)} <span style="color:var(--t3)">${safe(x.code)}</span></a></td><td style="text-align:right">${n2(x.close)}</td><td style="text-align:right">${x.change_pct==null?'—':fmtPct(x.change_pct)}</td><td style="text-align:right">${n2(x.value_yi)}</td><td style="text-align:right">${x.pe?n2(x.pe):'—'}</td><td style="text-align:right">${v5Yld(x.yield_pct)}</td><td style="text-align:right">${n2(x.pb)}</td></tr>`).join('')}
      </tbody></table></div>
      <div style="font-size:11px;color:var(--t3);margin-top:6px">同產業依成交金額取前 8 名；本益比／殖利率／淨值比來源：證交所個股本益比、殖利率及股價淨值比（BWIBBU_ALL）、櫃買中心本益比分析（每日收盤後更新，虧損公司本益比顯示「—」）</div>
    </div></div>`;
  }
  const X=d.ex_dividend||[];
  if(X.length){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">近期除權息（未來 60 天）</div></div>
    <div class="panel card"><div class="panel-body">${X.map(x=>`<div class="kv"><span>${safe(x.date)}</span><span>${safe(x.type||'除權息')}${x.cash?`　現金股利 ${safe(x.cash)}`:''}</span></div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：證交所 TWT48U／櫃買中心除權息預告</div></div></div>`;
  }
  const M=d.margin;
  if(M){
    h+=`<div class="sec-label"><div class="bar"></div><div class="tx">融資融券</div></div>
    <div class="hero-row" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="kpi" style="border-left:none"><div class="kpi-label">融資餘額</div><div class="kpi-val" style="font-size:17px">${M.margin_balance==null?'—':_fmtN(M.margin_balance,0)}</div><div class="kpi-sub">張${M.margin_quota?`，使用率 ${(M.margin_balance/M.margin_quota*100).toFixed(1)}%`:''}</div></div>
      <div class="kpi"><div class="kpi-label">融券餘額</div><div class="kpi-val" style="font-size:17px">${M.short_balance==null?'—':_fmtN(M.short_balance,0)}</div><div class="kpi-sub">較前日 ${M.short_balance_chg==null?'—':_sg(M.short_balance_chg)} 張</div></div>
      <div class="kpi"><div class="kpi-label">券資比</div><div class="kpi-val" style="font-size:17px">${(M.margin_balance>0&&M.short_balance!=null)?(M.short_balance/M.margin_balance*100).toFixed(1)+'%':'—'}</div></div>
      <div class="kpi"><div class="kpi-label">資券互抵</div><div class="kpi-val" style="font-size:17px">${M.offsetting==null?'—':_fmtN(M.offsetting,0)}</div><div class="kpi-sub">張</div></div>
    </div><div style="font-size:11px;color:var(--t3);margin-top:6px">來源：${M.source==='tpex_openapi'?'櫃買中心 OpenAPI':'證交所融資融券餘額（MI_MARGN）'}（每日收盤後更新）</div>`;
  }
  h+=_analystHtml(d);
  h+=_shortAnalysisHtml(d);
  h+=_ownershipHtml(d);
  h+=_efficiencyHtml(d);
  h+=_finChartHtml(d);
  h+=_indicatorReadingHtml(d);
  h+=_newsHtml(d);
  return h;
}
// 全體法人資金流向（上市整體）——非個股，載入後填入指定容器（預設 #mkt-inst-flow）。
function _newsHtml(d){
  const N=d.news_items;if(!N||!N.length)return '';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">相關新聞</div></div>
  <div class="panel card"><div class="panel-body">
    ${N.map(x=>`<div class="kv" style="align-items:flex-start;gap:12px">
      <span style="flex:0 0 82px;color:var(--t3);font-variant-numeric:tabular-nums">${safe(x.date)}</span>
      <span style="flex:1;text-align:left;font-weight:400">${x.link?`<a class="lnk" href="${escH(safeU(x.link))}" target="_blank" rel="noopener">${safe(x.title)}</a>`:safe(x.title)}${x.source?` <small style="color:var(--t3)">${safe(x.source)}</small>`:''}</span>
    </div>`).join('')}
    <div style="font-size:11px;color:var(--t3);margin-top:6px">來源：FinMind 新聞彙整（需啟用 FinMind）；僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
// 2026-10-11 財務指標圖：月營收年增率（近 24 月）＋季毛利率／營業利益率（近 12 季），資料取自 DB 已累積歷史。
// 財務指標頁籤定義（有資料才顯示）。FinMind（選用）補齊 EPS／ROE／ROA／淨利率等完整季度歷史。
// 只保留本系統自官方 TWSE 資料驗證過的指標（月營收年增率＝MOPS 官方年增；毛利率／營益率＝自綜合損益表推算）。
// FinMind 衍生比率在欄位確認無誤前不顯示，避免錯誤數字。
const _FIN_TABS=[
  {key:'revyoy',label:'月營收年增率',kind:'bar',unit:'%'},
  {key:'gross',label:'毛利率',kind:'line',unit:'%'},
  {key:'op',label:'營業利益率',kind:'line',unit:'%'},
];
function _finRows(d,key){
  const F=(d&&d.fin_series)||{};
  if(key==='revyoy')return (F.revenue||[]).map(x=>({period:x.period,value:x.yoy_pct})).filter(x=>x.value!=null);
  if(key==='gross')return (F.margin||[]).map(x=>({period:x.period,value:x.gross_margin_pct})).filter(x=>x.value!=null);
  if(key==='op')return (F.margin||[]).map(x=>({period:x.period,value:x.operating_margin_pct})).filter(x=>x.value!=null);
  return [];
}
function _finAvail(d){return _FIN_TABS.filter(t=>(_finRows(d,t.key)||[]).some(r=>r.value!=null));}
function _finChartHtml(d){
  const tabs=_finAvail(d);if(!tabs.length)return '';
  return `<div class="sec-label"><div class="bar"></div><div class="tx">財務指標</div></div>
  <div class="panel card"><div class="panel-body">
    <div class="tabs" id="fin-tabs">
      ${tabs.map((t,i)=>`<button class="${i===0?'on':''}" onclick="finTab('${t.key}',this)">${t.label}</button>`).join('')}
    </div>
    <div class="kl-info" id="fin-info" style="padding:2px 2px 6px">移動游標查看每期數值</div>
    <div style="height:240px;margin-top:4px"><canvas id="fin-cv"></canvas></div>
    <div style="font-size:11px;color:var(--t3);margin-top:8px">月營收年增率：公開資訊觀測站月營收「去年同月增減%」（紅＝正、綠＝負）。毛利率／營業利益率：自官方綜合損益表（季報）推算單季、系統逐期累積。僅供研究參考，不構成投資建議。</div>
  </div></div>`;
}
// 以原生 canvas 繪製（與 K 線同手法，不依賴外部 CDN，離線也能顯示）。
let _finD=null,_finMetric='revyoy',_finHover=-1;
function _finSeries(m){
  const meta=_FIN_TABS.find(t=>t.key===m)||{kind:'line',unit:'%',label:m};
  const rows=_finRows(_finD,m)||[];
  return {labels:rows.map(x=>x.period),data:rows.map(x=>x.value),kind:meta.kind,name:meta.label,unit:meta.unit};
}
function finChartInit(d){
  _finD=d;const av=_finAvail(d);_finMetric=av.length?av[0].key:'revyoy';_finHover=-1;
  const cv=document.getElementById('fin-cv');
  if(cv){const mv=e=>{const r=cv.getBoundingClientRect();finHover(((e.touches?e.touches[0].clientX:e.clientX)-r.left)/r.width);};
    cv.addEventListener('mousemove',mv);cv.addEventListener('touchmove',mv,{passive:true});cv.addEventListener('touchstart',mv,{passive:true});
    cv.addEventListener('mouseleave',()=>{_finHover=-1;finChartDraw(_finMetric);});}
  finChartDraw(_finMetric);
}
function finTab(m,btn){if(!_finD)return;_finMetric=m;_finHover=-1;document.querySelectorAll('#fin-tabs button').forEach(b=>b.classList.remove('on'));btn.classList.add('on');finChartDraw(m);}
function finHover(fx){const s=_finSeries(_finMetric);if(!s.data.length)return;_finHover=Math.max(0,Math.min(s.data.length-1,Math.floor(fx*s.data.length)));finChartDraw(_finMetric);}
function finChartDraw(m){
  const cv=document.getElementById('fin-cv');if(!cv||!_finD)return;
  const s=_finSeries(m),n=s.data.length;
  const cs=getComputedStyle(document.documentElement);
  const UP=cs.getPropertyValue('--up').trim()||'#e5484d',DN=cs.getPropertyValue('--down').trim()||'#16a34a',AC=cs.getPropertyValue('--accent').trim()||'#e0a63c',TX=cs.getPropertyValue('--t3').trim()||'#888',GR='rgba(120,110,90,.18)';
  const wrap=cv.parentElement,W=wrap.clientWidth,H=wrap.clientHeight||240,dpr=window.devicePixelRatio||1;
  cv.width=W*dpr;cv.height=H*dpr;cv.style.width=W+'px';cv.style.height=H+'px';
  const c=cv.getContext('2d');c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,W,H);c.font='10px sans-serif';c.textBaseline='middle';
  const info=document.getElementById('fin-info');
  if(!n){if(info)info.textContent='（尚無足夠歷史資料，系統逐期累積中）';return;}
  const padL=42,padR=8,padT=12,padB=26,plotW=W-padL-padR,plotH=H-padT-padB;
  const vals=s.data.filter(v=>v!=null&&isFinite(v));
  let mn=Math.min(...vals,0),mx=Math.max(...vals,0);if(mn===mx){mn-=1;mx+=1;}const padv=(mx-mn)*.08;mn-=padv;mx+=padv;
  const X=i=>padL+(i+.5)*plotW/n,Y=v=>padT+(mx-v)/(mx-mn)*plotH;
  c.strokeStyle=GR;c.fillStyle=TX;c.lineWidth=1;
  const U=s.unit||'%',dec=U==='元'?1:0;
  for(let g=0;g<=4;g++){const v=mn+(mx-mn)*g/4,y=Y(v);c.beginPath();c.moveTo(padL,y);c.lineTo(W-padR,y);c.stroke();c.textAlign='right';c.fillText(v.toFixed(dec)+(U==='%'?'%':''),padL-4,y);}
  const zy=Y(0);if(mn<0&&mx>0){c.strokeStyle='rgba(120,110,90,.45)';c.beginPath();c.moveTo(padL,zy);c.lineTo(W-padR,zy);c.stroke();}
  if(s.kind==='bar'){
    const bw=Math.max(2,Math.min(22,plotW/n*.64));
    for(let i=0;i<n;i++){const v=s.data[i];if(v==null)continue;const x=X(i),y=Y(v);c.fillStyle=v>=0?UP:DN;c.globalAlpha=(_finHover<0||_finHover===i)?.9:.5;c.fillRect(x-bw/2,Math.min(y,zy),bw,Math.abs(y-zy)||1);c.globalAlpha=1;}
  }else{
    c.strokeStyle=AC;c.lineWidth=2;c.beginPath();let on=false;for(let i=0;i<n;i++){const v=s.data[i];if(v==null){on=false;continue;}const x=X(i),y=Y(v);on?c.lineTo(x,y):c.moveTo(x,y);on=true;}c.stroke();
    c.fillStyle=AC;for(let i=0;i<n;i++){const v=s.data[i];if(v==null)continue;c.beginPath();c.arc(X(i),Y(v),(_finHover===i?3.5:2),0,7);c.fill();}
  }
  c.fillStyle=TX;c.textAlign='center';
  const step=Math.max(1,Math.ceil(n/7));
  for(let i=0;i<n;i++){if(i%step!==0&&i!==n-1)continue;const lab=String(s.labels[i]||'');c.fillText(lab.length>7?lab.slice(2):lab,X(i),H-padB/2+2);}
  if(_finHover>=0){const x=X(_finHover);c.strokeStyle='rgba(120,110,90,.5)';c.setLineDash([3,3]);c.beginPath();c.moveTo(x,padT);c.lineTo(x,H-padB);c.stroke();c.setLineDash([]);}
  const hi=_finHover>=0?_finHover:n-1,hv=s.data[hi];
  if(info)info.innerHTML=`<b>${safe(s.labels[hi]||'')}</b>　${safe(s.name)} <b style="color:${s.kind==='bar'?(hv>=0?UP:DN):AC}">${hv==null?'—':(hv>=0&&s.kind==='bar'?'+':'')+hv.toFixed(2)+(U==='%'?'%':' '+U)}</b>`;
}
// ★ 新增：2026-10-12——FinMind 補充資料（個股深度分析、大盤法人、台指期）。後端 finmind_data.py 自己做額度保護與快取，
// 取不到時沿用前次資料並標記 stale；這裡把「資料日期」「沿用前次」都明確顯示，不假裝是最新。
const fmE=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmN=(v,d=0)=>(v===null||v===undefined||v!==v)?'—':Number(v).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const fmS=(v,d=0)=>(v===null||v===undefined||v!==v)?'—':`<span style="color:${clr(v)}">${v>0?'+':''}${fmN(v,d)}</span>`;
const fmSP=(v,d=0)=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmS(n,d)+'%':'—';};
/* 比率（%）：只接受有限數字，其他一律「—」 */
const fmPct1=v=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmE(String(n))+'%':'—';};
const fmYi=v=>{const n=(typeof v==='number'||(typeof v==='string'&&v.trim()!==''))?Number(v):NaN;return isFinite(n)?fmN(n/1e8,1):'—';};   /* 空字串、非數字不會變成 0（Codex 第 7 輪 #16） */
const fmSec=t=>`<div class="sec-label"><div class="bar"></div><div class="tx">${t}</div></div>`;
const fmMiss=t=>`<div class="panel card"><div class="panel-body"><div class="empty">${t}：這項資料暫時取不到，稍後重新整理會再試</div></div></div>`;
function fmTbl(head,rows){return `<div class="panel card"><div style="overflow-x:auto"><table class="tbl"><thead><tr>${head.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div></div>`;}
function fmKv(rows){return `<div class="panel card"><div class="panel-body">${rows.filter(Boolean).map(r=>`<div class="kv"><span>${r[0]}</span><span>${r[1]}</span></div>`).join('')}</div></div>`;}
function fmPos(x,label){if(!x)return null;
  if(x.pctile==null||x.min==null||x.max==null)return [label,`<span class="num">${fmN(x.cur,2)}</span>　<small style="color:var(--t3)">官方最新一期（沒有近一年區間）</small>`];   // #67 官方補位只有當期值
  const w=Math.max(2,Math.min(98,x.pctile));
  return [label,`<span class="num">${fmN(x.cur,2)}</span>　<small style="color:var(--t3)">近一年 ${fmN(x.min,1)}～${fmN(x.max,1)}，位置 ${x.pctile}%</small><div style="height:4px;background:var(--line2);border-radius:2px;margin-top:5px;position:relative"><i style="position:absolute;left:${w}%;top:-3px;width:3px;height:10px;background:var(--t1);border-radius:1px"></i></div>`];}
/* ───── 財務指標（單季）：手機優先版 ───── */
const _FI_G=[['profit','獲利能力',['eps','eps_ttm','gross','op','net','opex_ratio','roe','roa']],
  ['scale','成長與規模',['revenue','net_income','op_income']],
  ['cash','現金流',['ocf','fcf','ocf_ni']],
  ['bs','財務結構',['current_ratio','equity_ratio','debt_ratio']]];
const _FI_FLOW={eps:1,revenue:1,net_income:1,op_income:1,ocf:1,fcf:1};
const _FI_SUM_PCT={roe:1,roa:1};
const _FI_AVG={gross:1,op:1,net:1,opex_ratio:1,ocf_ni:1};
let _fmI={m:null,key:'eps',g:'profit'};
const _fmDefs={eps:'損益表單季每股盈餘（EPS）。',eps_ttm:'近四季單季 EPS 加總（需連續四季）。',revenue:'損益表單季營業收入。',net_income:'損益表單季稅後淨利（含非控制權益）。',op_income:'損益表單季營業利益。',
  gross:'毛利 ÷ 營業收入。',op:'營業利益 ÷ 營業收入。',net:'稅後淨利 ÷ 營業收入。',opex_ratio:'（毛利 − 營業利益）÷ 營業收入，即營業費用率。',
  roe:'單季歸屬母公司淨利 ÷ 期末歸屬母公司權益（單季數，未年化；近四季相加約等於年度 ROE）。',roa:'單季稅後淨利 ÷ 期末資產總額（單季數，未年化）。',
  ocf:'營業活動現金流；現金流量表為年度累計，已相減還原為單季。',fcf:'營業活動現金流 − 購置不動產廠房及設備；現金流量表為年度累計，已相減還原為單季。',ocf_ni:'單季營業現金流 ÷ 稅後淨利；僅在淨利為正時計算。',
  current_ratio:'流動資產 ÷ 流動負債。',equity_ratio:'權益總額 ÷ 資產總額。',debt_ratio:'負債總額 ÷ 資產總額（金融業天生偏高）。'};
function fiN(v,d){return Number(v).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d})}
function fiS(v,d){return (v>0?'+':'')+fiN(v,d)}
function fiFmt(v,unit){if(v===null||v===undefined)return '—';if(unit==='%')return fiN(v,2)+'%';if(unit==='億')return Math.abs(v)>=10000?fiN(v/10000,2)+' 兆':fiN(v,1)+' 億';return fiN(v,2)}
function fiShort(v,unit){if(v===null||v===undefined)return '';if(unit==='%')return fiN(v,1)+'%';if(unit==='億')return Math.abs(v)>=10000?fiN(v/10000,2)+'兆':fiN(Math.abs(v)>=1000?Math.round(v):v,Math.abs(v)>=1000?0:1);return fiN(v,2)}
function fiQi(d){return parseInt(d.slice(0,4),10)*4+Math.floor((parseInt(d.slice(5,7),10)-1)/3)}
function fiSeg(rows,i,n){if(i-n+1<0)return false;for(let j=i-n+2;j<=i;j++){if(fiQi(rows[j].date)-fiQi(rows[j-1].date)!==1)return false}return true}
function fiQoq(cur,rows,i){if(i<1||!fiSeg(rows,i,2))return null;const p=rows[i-1].value,c=rows[i].value;if(cur.unit==='%')return {v:c-p,t:'pp'};if(p>0)return {v:(c/p-1)*100,t:'%'};return null}
function fiCls(v){return v>0?'var(--up)':v<0?'var(--down)':'var(--t3)'}
function fiMetric(k){return (_fmI.m||[]).find(x=>x.key===k)}
function fiGroupOf(k){const g=_FI_G.find(x=>x[2].includes(k));return g?g[0]:'profit'}
function fiCss(){return `<style>
.fi{min-width:0;overflow-x:hidden}
.fi button{font:inherit;cursor:pointer}
.fi-meta{font-size:11.5px;color:var(--t3);margin-bottom:10px;line-height:1.6}
.fi-seg{display:grid;grid-template-columns:repeat(4,1fr);border:1px solid var(--line2);border-radius:6px;overflow:hidden}
.fi-seg button{padding:9px 2px;font-size:12.5px;background:var(--s1);color:var(--t2);border:0;border-right:1px solid var(--line2)}
.fi-seg button:last-child{border-right:0}
.fi-seg button[aria-pressed=true]{background:var(--t1);color:var(--s1);font-weight:600}
.fi-chips{display:flex;gap:8px;overflow-x:auto;padding:10px 1px 6px;scrollbar-width:none;-webkit-overflow-scrolling:touch;scroll-snap-type:x proximity}
.fi-chips::-webkit-scrollbar{display:none}
.fi-chips button{flex:0 0 auto;scroll-snap-align:start;padding:6px 13px;border:1px solid var(--line2);border-radius:16px;background:var(--s1);color:var(--t1);font-size:12.5px;white-space:nowrap}
.fi-chips button[aria-pressed=true]{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
.fi-top{display:flex;justify-content:space-between;align-items:flex-end;gap:10px 16px;flex-wrap:wrap;margin-top:12px}
.fi-name{font-size:12.5px;color:var(--t3)}
.fi-big{font-size:30px;line-height:1.15;font-weight:700;color:var(--t1);letter-spacing:-.5px}
.fi-big small{font-size:13px;font-weight:400;color:var(--t3);margin-left:4px;letter-spacing:0}
.fi-sub{font-size:12px;color:var(--t2);margin-top:2px}
.fi-chg{display:flex;gap:14px}
.fi-chg div{text-align:right}
.fi-chg b{display:block;font-size:15px}
.fi-chg span{font-size:11px;color:var(--t3)}
.fi-chart{margin-top:10px;width:100%}
.fi-chart svg{display:block;width:100%;height:auto}
.fi-leg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:11px;color:var(--t3);margin-top:4px}
.fi-leg i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.fi-stats{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin-top:12px}.fi-stats div:last-child:nth-child(odd){grid-column:1/-1}
.fi-stats div{background:var(--s2);border-radius:6px;padding:8px 10px}
.fi-stats span{display:block;font-size:11px;color:var(--t3)}
.fi-stats b{font-size:13.5px;color:var(--t1)}
.fi-tbl{width:100%;max-width:820px;border-collapse:collapse;margin-top:14px;font-size:12.5px}
.fi-tbl th{font-size:11px;font-weight:400;color:var(--t3);text-align:right;padding:6px 4px;border-bottom:1px solid var(--line2)}
.fi-tbl th:first-child,.fi-tbl td:first-child{text-align:left}
.fi-tbl td{text-align:right;padding:7px 4px;border-bottom:1px solid var(--line);color:var(--t1)}
.fi-tbl tr:first-child td{font-weight:600}
.fi-note{margin-top:10px;font-size:11.5px;color:var(--t3);line-height:1.65}
.fi-note summary{cursor:pointer;color:var(--t2)}
.fi-gt{font-size:12.5px;color:var(--t1);font-weight:600;margin:20px 0 8px}
.fi-gh{font-size:11.5px;color:var(--t3);margin:12px 0 6px}
.fi-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:8px}
.fi-card{display:block;text-align:left;padding:9px 10px 7px;border:1px solid var(--line2);border-radius:8px;background:var(--s1);color:var(--t1);min-width:0}
.fi-card[aria-pressed=true]{border-color:var(--accent);box-shadow:0 0 0 1px var(--accent) inset}
.fi-card .l{font-size:11.5px;color:var(--t3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fi-card .v{font-size:16px;font-weight:700;margin-top:1px}
.fi-card .y{font-size:11px}
.fi-card svg{display:block;width:100%;height:20px;margin-top:3px}
@media(min-width:760px){.fi-stats{grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}.fi-stats div:last-child:nth-child(odd){grid-column:auto}.fi-big{font-size:36px}.fi-grid{grid-template-columns:repeat(auto-fill,minmax(170px,1fr))}}
</style>`}
function fmIndHtml(ind){
  if(!ind||!ind.ok||!(ind.metrics||[]).length)return fmSec('財務指標（單季）')+fmMiss('財務指標');
  _fmI.m=ind.metrics;_fmI.date=ind.date;_fmI.stale=ind.stale;_fmI.industry=ind.industry;
  if(!fiMetric(_fmI.key))_fmI.key=ind.metrics[0].key;
  _fmI.g=fiGroupOf(_fmI.key);
  setTimeout(fiDraw,30);setTimeout(fiDraw,400);
  return fmSec('財務指標（單季）')+`<div class="panel card"><div class="panel-body" id="fm-ind">${fmIndInner()}</div></div>`;
}
function fmIndInner(){
  const ms=_fmI.m,cur=fiMetric(_fmI.key)||ms[0];
  const have=new Set(ms.map(x=>x.key));
  const gs=_FI_G.filter(g=>g[2].some(k=>have.has(k)));
  const g0=gs.find(g=>g[0]===_fmI.g)||gs[0];
  const seg=`<div class="fi-seg" role="group" aria-label="指標類別">${gs.map(g=>`<button type="button" aria-pressed="${g[0]===g0[0]}" onclick="fmIndGrp('${g[0]}')">${g[1]}</button>`).join('')}</div>`;
  const chips=`<div class="fi-chips" id="fi-chips">${g0[2].filter(k=>have.has(k)).map(k=>`<button type="button" aria-pressed="${k===cur.key}" onclick="fmIndSel('${k}')">${fmE(fiMetric(k).label)}</button>`).join('')}</div>`;
  const rows=cur.rows,n=rows.length,last=rows[n-1],qoq=fiQoq(cur,rows,n-1);
  const yTxt=cur.unit==='%'?(last.yoy_pp==null?null:{v:last.yoy_pp,t:'pp'}):(last.yoy==null?null:{v:last.yoy,t:'%'});
  const chg=`<div class="fi-chg">${yTxt?`<div><b style="color:${fiCls(yTxt.v)}">${fiS(yTxt.v,2)}${yTxt.t==='pp'?' pp':'%'}</b><span>同比（去年同季）</span></div>`:''}${qoq?`<div><b style="color:${fiCls(qoq.v)}">${fiS(qoq.v,2)}${qoq.t==='pp'?' pp':'%'}</b><span>較上一季</span></div>`:''}</div>`;
  const vs=rows.map(r=>r.value);const mx=Math.max(...vs),mn=Math.min(...vs);
  const stats=[];
  if(n>=4&&fiSeg(rows,n-1,4)){const l4=rows.slice(-4).map(r=>r.value);const s=l4.reduce((a,b)=>a+b,0);
    if(_FI_FLOW[cur.key]&&cur.key!=='eps_ttm')stats.push(['近四季合計',fiFmt(s,cur.unit)]);
    else if(_FI_SUM_PCT[cur.key])stats.push(['近四季合計（約年度值）',fiFmt(s,cur.unit)]);
    else if(_FI_AVG[cur.key])stats.push(['近四季平均',fiFmt(s/4,cur.unit)]);}
  stats.push(['近 '+n+' 季最高',fiFmt(mx,cur.unit)+'（'+fmE(rows[vs.indexOf(mx)].period)+'）']);
  stats.push(['近 '+n+' 季最低',fiFmt(mn,cur.unit)+'（'+fmE(rows[vs.indexOf(mn)].period)+'）']);
  const top=`<div class="fi-top" id="fi-detail"><div><div class="fi-name">${fmE(cur.label)}　${fmE(last.period)}</div><div class="fi-big num">${fiFmt(last.value,cur.unit).replace(/ (億|兆)$/,'<small>$1</small>')}${cur.unit==='元'?'<small>元</small>':''}</div></div>${chg}</div>`;
  const tbl=`<table class="fi-tbl"><thead><tr><th>季度</th><th>${fmE(cur.label)}</th><th>同比</th><th>${cur.unit==='%'?'同比(pp)':'較上季'}</th></tr></thead><tbody>${rows.slice().reverse().map((r,ri)=>{const i=n-1-ri;const q=fiQoq(cur,rows,i);
    const yy=r.yoy==null?'—':`<span style="color:${fiCls(r.yoy)}">${fiS(r.yoy,2)}%</span>`;
    const c4=cur.unit==='%'?(r.yoy_pp==null?'—':`<span style="color:${fiCls(r.yoy_pp)}">${fiS(r.yoy_pp,2)}</span>`):(q?`<span style="color:${fiCls(q.v)}">${fiS(q.v,2)}%</span>`:'—');
    return `<tr><td>${fmE(r.period)}</td><td class="num">${fiFmt(r.value,cur.unit)}</td><td class="num">${yy}</td><td class="num">${c4}</td></tr>`}).join('')}</tbody></table>`;
  const note=`<details class="fi-note"><summary>算法與資料來源</summary><div style="margin-top:6px">${fmE(_fmDefs[cur.key]||'')}　全部數字由 FinMind 財報原始科目計算（損益表為單季、資產負債表為期末、現金流量表由年度累計還原），缺科目的季度留空、不推估。同比＝與去年同季相比；去年同期為 0 或負值時，同比不計算。紅＝上升、綠／藍＝下降，是台股漲跌慣例，不代表好壞。</div></details>`;
  const grid=_FI_G.map(g=>{const ks=g[2].filter(k=>have.has(k));if(!ks.length)return '';
    return `<div class="fi-gh">${g[1]}</div><div class="fi-grid">${ks.map(k=>{const m=fiMetric(k),rr=m.rows,l=rr[rr.length-1];
      const y=m.unit==='%'?(l.yoy_pp==null?null:{v:l.yoy_pp,t:' pp'}):(l.yoy==null?null:{v:l.yoy,t:'%'});
      const sp=rr.slice(-8).map(r=>r.value),a=Math.min(...sp),b=Math.max(...sp),sd=(b-a)||1;
      const pts=sp.map((v,i)=>`${(i/(Math.max(1,sp.length-1))*80).toFixed(1)},${(20-(v-a)/sd*18).toFixed(1)}`).join(' ');
      return `<button type="button" class="fi-card" aria-pressed="${k===cur.key}" onclick="fmIndSel('${k}',true)"><div class="l">${fmE(m.label)}</div><div class="v num">${fiFmt(l.value,m.unit)}</div><div class="y num" style="color:${y?fiCls(y.v):'var(--t3)'}">${y?fiS(y.v,1)+y.t:'—'}</div><svg viewBox="0 0 80 22" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="var(--accent)" stroke-width="1.6" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg></button>`}).join('')}</div>`}).join('');
  const meta=`<div class="fi-meta">最新財報：${fmE(_fmI.date||last.date||'')}${_fmI.industry?'　產業：'+fmE(_fmI.industry):''}${_fmI.stale?'　<span style="color:var(--warn)">（沿用前次資料，可能非最新）</span>':''}</div>`;
  return fiCss()+`<div class="fi">${meta}${seg}${chips}${top}<div class="fi-chart" id="fi-chart"></div><div class="fi-leg"><span><i style="background:var(--accent)"></i>${fmE(cur.label)}${cur.unit==='億'?'（億元；≥1 萬億以兆表示）':cur.unit==='元'?'（元）':'（%）'}</span><span><i style="background:var(--warn);border-radius:50%"></i>同比增長率（與去年同季相比）</span></div><div class="fi-stats">${stats.map(s=>`<div><span>${s[0]}</span><b class="num">${s[1]}</b></div>`).join('')}</div>${tbl}${note}<div class="fi-gt">全部指標一覽（點選查看）</div>${grid}</div>`;
}
function fiDraw(){
  const box=document.getElementById('fi-chart');if(!box||!_fmI.m)return;
  const cur=fiMetric(_fmI.key);if(!cur)return;
  const W=Math.max(260,Math.floor(box.clientWidth||320));
  const N=W<520?8:12,rows=cur.rows.slice(-N),k=rows.length;
  const padL=4,padR=4,yTop=8,yH=50,gap=14,bTop=yTop+yH+gap+16,bBot=bTop+(W<520?120:150),H=bBot+26;
  const sw=(W-padL-padR)/k,bw=Math.max(9,Math.min(36,sw*0.5)),cx=i=>padL+sw*(i+.5);
  const vals=rows.map(r=>r.value),vmax=Math.max(0,...vals),vmin=Math.min(0,...vals),span=(vmax-vmin)||1;
  const y=v=>bTop+(vmax-v)/span*(bBot-bTop);
  const yo=rows.map(r=>r.yoy),yv=yo.filter(v=>v!=null);
  let lmax=yv.length?Math.max(0,...yv):1,lmin=yv.length?Math.min(0,...yv):-1;if(lmax===lmin){lmax+=1;lmin-=1}
  const yy=v=>yTop+8+(lmax-v)/(lmax-lmin)*(yH-16);
  let s=`<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${fmE(cur.label)}近 ${k} 季走勢">`;
  s+=`<line x1="${padL}" x2="${W-padR}" y1="${yy(0).toFixed(1)}" y2="${yy(0).toFixed(1)}" stroke="var(--line2)" stroke-dasharray="3 3"/>`;
  let path='',prev=false;
  rows.forEach((r,i)=>{if(r.yoy==null){prev=false;return}path+=(prev?'L':'M')+cx(i).toFixed(1)+' '+yy(r.yoy).toFixed(1)+' ';prev=true});
  if(path)s+=`<path d="${path}" fill="none" stroke="var(--warn)" stroke-width="1.8" stroke-linejoin="round"/>`;
  rows.forEach((r,i)=>{if(r.yoy==null)return;const px=cx(i),py=yy(r.yoy);
    s+=`<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3" fill="var(--warn)"/>`;
    if(sw<44&&((k-1-i)%2))return;
    const t=(r.yoy>0?'+':'')+(Math.abs(r.yoy)>=100?r.yoy.toFixed(0):r.yoy.toFixed(1))+'%';
    s+=`<text x="${px.toFixed(1)}" y="${(py+(r.yoy>=0?-7:15)).toFixed(1)}" font-size="${W<520?9.5:11}" text-anchor="middle" fill="${r.yoy>0?'var(--up)':'var(--down)'}">${t}</text>`});
  s+=`<line x1="${padL}" x2="${W-padR}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" stroke="var(--line2)"/>`;
  rows.forEach((r,i)=>{const v=r.value,y0=y(0),yv2=y(v),h=Math.max(1,Math.abs(yv2-y0)),top=v>=0?yv2:y0;
    s+=`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${v<0?'var(--down)':'var(--accent)'}" opacity="${i===k-1?1:.55}"/>`;
    s+=`<text x="${cx(i).toFixed(1)}" y="${(v>=0?top-5:top+h+11).toFixed(1)}" font-size="${W<520?9.5:11}" text-anchor="middle" fill="var(--t1)">${fiShort(v,cur.unit)}</text>`;
    s+=`<text x="${cx(i).toFixed(1)}" y="${H-8}" font-size="${W<520?10:11.5}" text-anchor="middle" fill="var(--t2)">${fmE(r.period.slice(2,4)+'Q'+r.period.slice(-1))}</text>`});
  s+='</svg>';
  box.innerHTML=s;
  if(!window._fiRs){window._fiRs=1;let w0=window.innerWidth;window.addEventListener('resize',()=>{if(window.innerWidth!==w0){w0=window.innerWidth;clearTimeout(window._fiT);window._fiT=setTimeout(fiDraw,120)}})}
}
function fmIndSel(k,scroll){_fmI.key=k;_fmI.g=fiGroupOf(k);const el=document.getElementById('fm-ind');if(!el)return;el.innerHTML=fmIndInner();fiDraw();
  const a=el.querySelector('.fi-chips [aria-pressed=true]');if(a&&a.scrollIntoView)a.scrollIntoView({inline:'center',block:'nearest'});
  if(scroll){const d=document.getElementById('fi-detail');if(d&&d.scrollIntoView)d.scrollIntoView({block:'start',behavior:'smooth'})}}
function fmIndGrp(g){const gr=_FI_G.find(x=>x[0]===g);if(!gr)return;const k=gr[2].find(x=>fiMetric(x));if(k)fmIndSel(k)}
function fmStockHtml(p){
  if(!p||p.error)return fmSec('FinMind 深度分析')+`<div class="panel card"><div class="panel-body"><div class="empty">${fmE((p&&p.error)||'資料暫時無法取得')}</div></div></div>`;
  let h=fmSec('深度分析（FinMind）');
  const warn=[];
  if(p.any_stale)warn.push('部分資料是沿用前次成功取得的版本');
  if((p.failed||[]).length)warn.push(p.failed.length+' 項暫時取不到');
  h+=`<div style="font-size:10.5px;color:var(--t3);margin-bottom:10px">來源：FinMind 開放資料。籌碼最新資料日 <b style="color:var(--t1)">${fmE(p.latest_date||'—')}</b>${warn.length?'　<span style="color:var(--warn)">'+warn.join('；')+'</span>':''}。以下只描述數字，僅供研究參考，不構成投資建議。</div>`;
  const ins=p.insights||[];
  if(ins.length)h+=`<div class="panel card"><div class="panel-body">${ins.map(x=>`<div style="padding:7px 0 7px 10px;border-left:3px solid ${x.level==='good'?'var(--up)':x.level==='warn'?'var(--warn,#c80)':'var(--line2)'};margin:4px 0;font-size:13px;line-height:1.6">${fmE(x.text)}</div>`).join('')}</div></div>`;
  const _na=k=>!!(p[k]&&p[k].na);
  if(!_na('indicators'))h+=fmIndHtml(p.indicators);
  const c=p.chips;
  h+=fmSec('三大法人買賣超（張）');
  h+=(c&&c.ok)?fmKv([c.sum5?['近 5 日合計',`外資 ${fmS(c.sum5.foreign)}　投信 ${fmS(c.sum5.trust)}　自營 ${fmS(c.sum5.dealer)}`]:((c.days||[]).length>=5&&!c.fallback?['近 5 日合計','最近 5 筆不是連續的 5 個交易日（或無法確認交易日曆），不計算合計']:['資料天數',`只取得近 ${c.n_days||(c.days||[]).length} 日，不足以計算 5 日合計`]),c.sum20?['近 20 日合計',`外資 ${fmS(c.sum20.foreign)}　投信 ${fmS(c.sum20.trust)}　自營 ${fmS(c.sum20.dealer)}`]:null].filter(Boolean))+fmTbl(['日期','外資','投信','自營商','合計'],c.days.slice().reverse().map(x=>[fmE(x.date),fmS(x.foreign),fmS(x.trust),fmS(x.dealer),fmS(x.total)])):fmMiss('法人買賣超');
  const m=p.margin,fh=p.foreign_hold,lend=p.lending,dt=p.daytrade;
  const fmOff=x=>x&&x.fallback==='official'?`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">FinMind 暫時取不到，改用官方資料（${fmE(x.source||'')}）；只有最新一期${x.date?'，資料日 '+fmE(x.date):'，官方未附日期'}。重新整理會重新載入；暫時無法取得歷史時，仍顯示官方資料。</div>`:'';
  h+=fmSec('融資融券・借券・外資持股・當沖');
  if(m&&m.ok){const l=m.latest;
    h+=fmKv([['融資餘額（張）',`${fmN(l.margin)}　${fmS(l.margin_chg)}`],['融券餘額（張）',`${fmN(l.short)}　${fmS(l.short_chg)}`],['券資比',l.ratio==null?'—':l.ratio+'%'],m.margin_use_pct!=null?['融資使用率',m.margin_use_pct+'%']:null,['資料日期',fmE(m.date)]]);
    if(m.fallback!=='official')h+=fmTbl(['日期','融資餘額','增減','融券餘額','增減'],m.days.slice().reverse().map(x=>[fmE(x.date),fmN(x.margin),fmS(x.margin_chg),fmN(x.short),fmS(x.short_chg)]));
    h+=fmOff(m);
  }else h+=fmMiss('融資融券');
  const rows2=[];
  if(fh&&fh.ok)rows2.push(['外資持股比率',`${fh.latest.ratio}%${fh.chg5!=null?`　近 5 日 ${fmS(fh.chg5,2)} 個百分點`:''}`]);
  if(lend&&lend.ok)rows2.push(['借券成交（張）',lend.days.map(x=>`${fmE(x.date.slice(5))} ${fmN(x.lots)}`).join('　')]);
  if(dt&&dt.ok)rows2.push(['當沖比率',dt.days.map(x=>`${fmE(x.date.slice(5))} ${x.ratio==null?'—':x.ratio+'%'}`).join('　')]);
  if(rows2.length)h+=fmKv(rows2)+fmOff(fh&&fh.ok?fh:null);
  const v=p.valuation;
  if(!_na('valuation')){h+=fmSec('估值位置');
  h+=(v&&v.ok&&(v.per||v.pbr))?fmKv([fmPos(v.per,'本益比 PER'),fmPos(v.pbr,'股價淨值比 PBR'),v.yield!=null?['殖利率',v.yield+'%']:null,['資料日期',fmE(v.date)]])+fmOff(v):fmMiss('估值');}
  const r=p.revenue;
  if(!_na('revenue')){h+=fmSec('月營收（億元）');
  h+=(r&&r.ok)?fmTbl(['月份','營收','年增','月增'],r.months.slice().reverse().map(x=>[fmE(x.ym),fmYi(x.revenue),fmSP(x.yoy,1),fmSP(x.mom,1)]))+`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">今年累計年增 ${fmSP(r.ytd_yoy,1)}　近 3 個月平均年增 ${fmSP(r.yoy_3m_avg,1)}</div>`:fmMiss('月營收');}
  const q=p.income;
  if(!_na('income')){h+=fmSec('每季獲利（億元）');
  h+=(q&&q.ok)?fmTbl(['季末',fmE(q.revenue_label||'營收'),'毛利率','營益率','淨利率','EPS',fmE(q.revenue_label||'營收')+'年增','EPS 年增'],q.quarters.slice().reverse().map(x=>[fmE(x.date.slice(0,7)),fmYi(x.revenue),fmPct1(x.gm),fmPct1(x.om),fmPct1(x.nm),x.eps==null?'—':fmN(x.eps,2),fmSP(x.rev_yoy,1),fmSP(x.eps_yoy,1)]))+(q.eps_ttm!=null?`<div style="font-size:11px;color:var(--t3);margin:6px 0 0">近四季 EPS 合計 ${fmN(q.eps_ttm,2)}（四個單季直接相加；期間若有增資或配股，會與官方用全年加權股數算的累計 EPS 有些微差異）</div>`:'')+(q.revenue_label?`<div style="font-size:11px;color:var(--t3);margin:4px 0 0">銀行業沒有一般「營收」，這裡用淨收益（利息淨收益＋利息以外淨收益）；毛利率、營益率不適用銀行業，以「—」表示。</div>`:''):fmMiss('財報');}
  const b=p.balance,cf=p.cashflow,fr=[];
  if(b&&b.ok){const l=b.latest;fr.push(['資產負債表日期',fmE(b.date)],['負債比',fmPct1(l.debt_ratio)],['流動比',fmPct1(l.current_ratio)],['速動比',fmPct1(l.quick_ratio)],['現金及約當現金（億）',fmYi(l.cash)],['股東權益（億）',fmYi(l.equity)]);}
  if(cf&&cf.ok){const l=cf.latest;fr.push(['營業現金流（億，單季）',l.ocf==null?'—':fmS(l.ocf/1e8,1)],['投資現金流（億）',l.icf==null?'—':fmS(l.icf/1e8,1)],['籌資現金流（億）',l.fin==null?'—':fmS(l.fin/1e8,1)]);}
  if(!(_na('balance')&&_na('cashflow'))){h+=fmSec('財務體質');
  h+=fr.length?fmKv(fr):fmMiss('資產負債與現金流');}
  if(p.is_fund)h+=`<div style="font-size:11px;color:var(--t3);margin:8px 0 0">ETF／ETN 沒有月營收、財報與本益比，這些區塊不適用、已省略。</div>`;
  const dv=p.dividend;
  h+=fmSec('股利政策（配息）');
  if(dv&&dv.ok){
    const s=dv.summary||{},sm=[];
    if(s.consecutive_cash)sm.push(['連續配息年數',`<b style="color:var(--up)">${s.consecutive_cash}</b> 年`]);
    if(s.latest_year)sm.push(['最近配發年度',`${fmE(s.latest_year)}　現金 ${fmN(s.latest_cash,2)} 元${s.latest_stock?`　股票 ${fmN(s.latest_stock,2)} 元`:''}`]);
    if(s.avg_cash_recent!=null)sm.push([`近 ${s.avg_years} 年平均現金股利`,`${fmN(s.avg_cash_recent,2)} 元`]);
    if(sm.length)h+=fmKv(sm);
    h+=fmTbl(['所屬期間','現金股利','股票股利','除息日','除權日'],dv.records.slice().reverse().map(x=>[fmE(rocP(x.period)),fmN(x.cash,2),fmN(x.stock,2),fmE(x.ex_cash||'—'),fmE(x.ex_stock||'—')]));
  }else h+=fmMiss('股利');
  const nw=p.news;
  h+=fmSec('近期新聞');
  h+=(nw&&nw.ok&&nw.items.length)?`<div class="panel card"><div class="panel-body">${nw.items.map(x=>`<div style="padding:7px 0;border-bottom:1px solid var(--line);font-size:13px;line-height:1.55">${x.link?`<a href="${fmE(safeU(x.link))}" target="_blank" rel="noopener noreferrer nofollow" style="color:var(--t1)">${fmE(x.title)}</a>`:fmE(x.title)}<div style="font-size:10.5px;color:var(--t3)">${fmE(x.date)}　${fmE(x.source)}</div></div>`).join('')}</div></div>`:(nw&&nw.ok&&nw.complete)?`<div class="panel card"><div class="panel-body"><div class="empty">近 ${nw.days_checked||7} 天沒有這檔的相關新聞（已逐日查過，不是取不到）</div></div></div>`:(nw&&nw.ok)?`<div class="panel card"><div class="panel-body"><div class="empty">目前查到的日期裡沒有這檔的新聞，但有部分日期暫時查不到，稍後重新整理會再試</div></div></div>`:fmMiss('新聞');
  return h;
}
function fundQualityHtml(q){
  if(!q)return '';
  if(!q.ok)return fmSec('財報體質體檢（FinMind）')+fmMiss('財報體質體檢');
  const grp={};(q.items||[]).forEach(i=>{(grp[i.group]=grp[i.group]||[]).push(i)});
  const ST={good:['優','#4cc38a'],warn:['普通','#e5a23c'],bad:['偏弱','#e5645a'],unknown:['資料不足','var(--t3)'],na:['不適用','var(--t3)']};
  const rows=Object.keys(grp).map(g=>`<div style="margin-top:12px"><div style="font-size:11.5px;color:var(--t3);margin-bottom:4px">${fmE(g)}</div>`+grp[g].map(i=>{const s=ST[i.status]||ST.warn;return `<div style="display:flex;gap:10px;align-items:baseline;padding:6px 0;border-top:1px solid rgba(128,128,128,.18)"><span style="flex:0 0 58px;font-size:11px;color:${s[1]};font-weight:600">● ${s[0]}</span><span style="flex:1;min-width:0"><b style="font-size:12.5px;color:var(--t1)">${fmE(i.label)}</b>　<span style="font-size:12.5px">${fmE(i.value)}</span><div style="font-size:10.5px;color:var(--t3)">${fmE(i.note)}</div></span></div>`}).join('')+'</div>').join('');
  // ★ 2026-11-11 LIVE11：顯示有效分母與覆蓋信心；資料不足(unknown)/不適用(na) 另列、不計分、不算未通過。
  const cov=q.coverage||{},confTx={high:'高',medium:'中',low:'低',none:'無'}[cov.confidence]||'—';
  const covLine=`有效評分 ${q.n} 項`+(cov.unknown?`・資料不足 ${cov.unknown} 項`:'')+(cov.not_applicable?`・不適用 ${cov.not_applicable} 項`:'')+`（覆蓋信心：${confTx}）`;
  const lowWarn=q.low_coverage?`<div style="font-size:11px;color:var(--warn);margin-top:8px">ⓘ 有效評分項偏少，體質結論為暫定；缺資料項不計分、也不代表「未通過」。</div>`:'';
  return fmSec('財報體質體檢（FinMind）')+`<div class="panel card"><div class="panel-body"><div style="display:flex;gap:14px;align-items:baseline;flex-wrap:wrap"><span style="font-size:28px;font-weight:700">${q.score==null?'—':q.score}</span><span style="font-size:12px;color:var(--t3)">財報體質：${fmE(q.grade||'資料不足')}${q.industry?'　產業：'+fmE(q.industry):''}　${covLine}${q.stale?'　（沿用前次資料，可能非最新）':''}</span></div>${lowWarn}${(q.notes||[]).map(n=>`<div style="font-size:11px;color:var(--warn);margin-top:8px">ⓘ ${fmE(n)}</div>`).join('')}${rows}<div style="font-size:10.5px;color:var(--t3);margin-top:10px">分數＝（優×1＋普通×0.5）÷ 有效評分項數；資料不足(unknown)與不適用(na)的項目不計分、不推估、不算未通過。門檻為一般參考值，金融、營建等產業的負債結構不同，請另行判讀。僅供研究，不構成投資建議。</div></div></div>`;
}
async function loadFundQuality(code){
  const el=document.getElementById('fund-quality');if(!el)return;
  el.dataset.code=code;
  try{
    const p=await(await fetch('/api/fundamentals/'+encodeURIComponent(code)+'?deep=1',{cache:'no-store'})).json();
    const e2=document.getElementById('fund-quality');
    if(e2&&e2.dataset.code===code)e2.innerHTML=fundQualityHtml(p&&p.quality);
  }catch(e){}
}
async function loadFmStock(code){
  loadFundQuality(code);
  const el=document.getElementById('fm-stock');if(!el)return;
  el.dataset.code=code;
  try{
    const p=await rsJson('/api/finmind/stock/'+encodeURIComponent(code));
    const e2=document.getElementById('fm-stock');
    if(e2&&e2.dataset.code===code)e2.innerHTML=fmStockHtml(p);
  }catch(e){const e2=document.getElementById('fm-stock');if(e2)e2.innerHTML=fmSec('深度分析（FinMind）')+'<div class="panel card"><div class="panel-body"><div class="empty">暫時無法載入，請稍後再試</div></div></div>';}
}
function renderInstrument(d){
  const el=document.getElementById('inst-result');if(!el)return;
  if(!d.info&&d.info_failed){el.innerHTML='<div class="x6-fail" role="status"><b>這一檔的資料這次沒有讀到</b><span>請稍後再試一次。</span></div>';return;}
  if(!d.info){   /* 查無這個代號或興櫃：直接說明，也不留在「最近查詢」 */
    try{is9Forget(String(d.code||'').toUpperCase());}catch(e){}
    const em=(d.emerging||[])[0];
    el.innerHTML=`<div class="panel card"><div class="panel-body"><div class="empty">${em?`${safe(d.code)} ${safe(em.name)} 是興櫃股票（尚未上市櫃）。本站目前只分析上市、上櫃股票與 ETF，興櫃暫無行情與分析資料。`:`查無 ${safe(d.code)}——上市、上櫃與 ETF 清單中都沒有這個代號（可能是代號輸入錯誤，或該股票已下市）`}</div></div></div>`;return;
  }
  // 12/28 站主：圖表照實畫。版面出錯時直接說畫不出來，不再退回舊版（舊圖缺季會直接連線、刻度取整數，和現在的圖不一致）。
  try{v5Render(el,d);}catch(e){console.error('v5 research',e);el.innerHTML='<div class="x6-fail" role="status"><b>這一頁暫時畫不出來</b><span>資料已經讀到，但版面出錯。請重新整理再試一次。</span></div>';}
}
