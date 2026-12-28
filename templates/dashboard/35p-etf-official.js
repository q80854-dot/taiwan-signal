/* 2026-12-28 個股頁（ETF）：官方淨值與折溢價、費用、配息。資料由 /api/instruments 的 etf_official 帶來（公會公布，本站每天存檔）。
   只顯示存到的；折溢價沒有值時照實寫原因，單月費用不換算成年費。 */
function etPart(o,k){return ((o.status||{})[k]||{}).stale?'<small>這次沒有更新，沿用上一份</small>':'';}
function etNav(o){const why=k=>v5E((o.why||{})[k]||'還沒有取得這項資料'),H=(o.nav_history||[]).filter(r=>r&&v5Num(r[1])!=null).slice(-120),by=Object.fromEntries(H.map(r=>[r[0],r])),L=(o.nav_days||[]).length?o.nav_days.map(d=>by[d]||[d,null,null]):H,miss=L.length-L.filter(r=>r[1]!=null).length,cc=o.nav_ccy&&o.nav_ccy!=='TWD'?v5E(o.nav_ccy):'元',pr=v5Num(o.premium_pct);
  const pt=v=>v==null?'—':v===0?'平價':`${v>0?'溢價':'折價'} ${v5FP(Math.abs(v),2)}`;
  let ch='';if(H.length>=5){const P=L.map(r=>v5Num(r[2])),hp=P.filter(v=>v!=null).length>=5;
    ch=rmSlot({n:L.length,xl:i=>x6Md(L[i][0]),aria:'淨值與折溢價走勢',rd:i=>`<b>${v5E(String(L[i][0]).replace(/-/g,'/'))}</b><span>淨值 <b>${L[i][1]==null?'—':v5F(L[i][1],2)+' '+cc}</b></span>${hp?`<span>折溢價 <b>${pt(P[i])}</b></span>`:''}`,
      P:[{h:170,cap:`淨值（${cc}）`,lines:[{v:L.map(r=>r[1]),c:'var(--ink)'}]},...(hp?[{h:110,cap:'折溢價（%，0 以上是溢價）',bars:[{v:P,c:'var(--acc)'}],zero:true}]:[])]});}
  return v5Card('o-c12','淨值與折溢價',o.nav_date?`淨值日 ${v5E(o.nav_date.replace(/-/g,'/'))}`:'',o.nav==null?v5Empty('沒有這一檔的淨值',why(o.premium_why)):
    `<div class="r-8"><div class="o-inset"><div class="o-stat">淨值<b>${v5F(o.nav,2)} ${cc}</b>${etPart(o,'nav')}</div></div><div class="o-inset"><div class="o-stat">折溢價<b>${pt(pr)}</b><small>${pr==null?why(o.premium_why):`同一天官方收盤 ${v5F(o.premium_close,2)}`}</small></div></div></div>${ch||`<div class="o-lbl">逐日紀錄累積中（目前 ${H.length} 天），滿 5 天後畫成走勢。</div>`}<div class="o-lbl">${v5E((o.notes||{}).premium||'')}${H.length>=5?miss?`其中 ${miss} 個交易日沒有存到淨值，圖上留空。`:(o.nav_days==null?'這次無法確認交易日曆，缺少的日子可能沒有標出來。':''):''}</div>`);}
function etFee(o){const F=(o.fee_history||[]).filter(r=>r&&v5Num(r.total)!=null),L=v5Gap(F,1,r=>r.month,m=>({month:m,total:null})),D=o.fee_detail||{};if(o.fee_pct==null&&!F.length)return v5Card('o-c12','費用','',v5Empty('還沒有這一檔的費用資料','投信投顧公會每月公布一次，取得後才顯示。'));
  const K=[['manage','經理費'],['custody','保管費'],['trade','交易成本'],['other','其他']].filter(k=>v5Num(D[k[0]])!=null),mx=Math.max(1e-9,...K.map(k=>D[k[0]])),f=v=>v5FP(v,3);
  return v5Card('o-c12','費用',`${v5E(etfMon(o.fee_month))} 實際費用率${o.fee_12m_pct!=null?`，近 12 個月合計 ${v5FP(o.fee_12m_pct,2)}`:''}`,
    `<div class="r-8"><div class="o-inset"><div class="o-stat">當月合計<b>${f(o.fee_pct)}</b>${etPart(o,'fee')}</div></div>${o.fee_12m_pct!=null?`<div class="o-inset"><div class="o-stat">近 12 個月<b>${v5FP(o.fee_12m_pct,2)}</b><small>逐月相加</small></div></div>`:''}</div>
    ${K.length?`<div class="et-f">${K.map(([k,n])=>`<div><span>${n}</span><i><u style="width:${(Math.max(0,D[k])/mx*100).toFixed(1)}%"></u></i><b>${f(D[k])}</b></div>`).join('')}</div>`:''}
    ${F.length>=3?rmBars({n:L.length,xl:i=>etfMon(L[i].month),rd:i=>`<b>${v5E(etfMon(L[i].month))}</b><span>實際費用率 <b>${f(L[i].total)}</b></span>`,aria:'逐月實際費用率',bars:[{v:L.map(r=>r.total),c:'var(--acc)'}]},120):''}
    <div class="o-lbl">${v5E((o.notes||{}).fee||'')}</div>`);}
/* 官方配息紀錄；站內還沒有存到時回空字串，由呼叫端用原本那一份 */
function etDiv(o){const L=(o.div_history||[]).filter(r=>r&&r.ex_date&&v5Num(r.cash)!=null).slice().sort((a,b)=>a.ex_date<b.ex_date?1:-1);const S=(o.status||{}).div||{};if(!L.length)return o.div_n===0&&S.from?v5Card('o-c12','配息','',v5Empty('這段期間沒有配息',`公會每月公布一次，${v5E(etfMon(S.from))} 至 ${v5E(etfMon(S.to))} 沒有這一檔的配息紀錄。`)):'';
  const cy=r=>r.ccy&&r.ccy!=='TWD'?v5E(r.ccy):'元',dt=s=>s?v5E(String(s).replace(/-/g,'/')):'—';
  return v5Card('o-c12','配息',`${o.div_sum!=null&&o.div_n?`${v5E((o.labels||{}).div||'累計')} ${v3Fmt(o.div_sum)} 元，${o.div_n} 次`:''}`,
    `<table class="r-t mp-t"><thead><tr><th>除息日</th><th>每單位配息</th><th>發放日</th></tr></thead><tbody>${L.slice(0,24).map(r=>`<tr><td>${dt(r.ex_date)}</td><td>${v3Fmt(r.cash)} ${cy(r)}</td><td>${dt(r.pay_date)}</td></tr>`).join('')}</tbody></table>
    <div class="o-lbl">${S.from?`公會每月公布一次，這裡收錄 ${v5E(etfMon(S.from))} 至 ${v5E(etfMon(S.to))}。`:''}${o.div_why?v5E((o.why||{})[o.div_why]||'')+'。':''}</div>`);}
function etTab(o,old){const d=etDiv(o);
  return etNav(o)+etFee(o)+(d||old)+`<div class="o-lbl o-c12">ETF、ETN 不是一般公司，沒有月營收、季報、EPS 與資產負債表，所以這裡不列。${o.history_failed?'逐日與逐月紀錄這次讀不到，先顯示最新一期。':''}</div><div class="o-lbl o-c12 et-src">${(o.attribution||[]).map(a=>`${v5E(a.t)} <a href="${escH(safeU(a.u))}" target="_blank" rel="noopener">${v5E(a.l)}</a>`).join('')}</div>`;}
