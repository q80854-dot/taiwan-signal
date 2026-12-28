/*lazy:start stk*/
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
function etFee(o){const F=(o.fee_history||[]).filter(r=>r&&v5Num(r.total)!=null),L=v5Gap(F,1,r=>r.month,m=>({month:m,total:null})),D=o.fee_detail||{};if(o.fee_why==='fut')return v5Card('o-c12','費用','',v5Empty('官方開放資料沒有這一檔的費用','投信投顧公會的費用檔不含期貨信託基金，費用率請看投信的公開說明書。'));
  if(o.fee_pct==null&&!F.length)return v5Card('o-c12','費用','',v5Empty('還沒有這一檔的費用資料','投信投顧公會每月公布一次，取得後才顯示。'));
  const K=[['manage','經理費'],['custody','保管費'],['trade','交易成本'],['other','其他']].filter(k=>v5Num(D[k[0]])!=null),mx=Math.max(1e-9,...K.map(k=>D[k[0]])),f=v=>v5FP(v,3);
  return v5Card('o-c12','費用',`${v5E(etfMon(o.fee_month))} 實際費用率${o.fee_12m_pct!=null?`，近 12 個月合計 ${v5FP(o.fee_12m_pct,2)}`:''}`,
    `<div class="r-8"><div class="o-inset"><div class="o-stat">當月合計<b>${f(o.fee_pct)}</b>${etPart(o,'fee')}</div></div>${o.fee_12m_pct!=null?`<div class="o-inset"><div class="o-stat">近 12 個月<b>${v5FP(o.fee_12m_pct,2)}</b><small>逐月相加</small></div></div>`:''}</div>
    ${K.length?`<div class="et-f">${K.map(([k,n])=>`<div><span>${n}</span><i><u style="width:${(Math.max(0,D[k])/mx*100).toFixed(1)}%"></u></i><b>${f(D[k])}</b></div>`).join('')}</div>`:''}
    ${F.length>=3?rmBars({n:L.length,xl:i=>etfMon(L[i].month),rd:i=>`<b>${v5E(etfMon(L[i].month))}</b><span>實際費用率 <b>${f(L[i].total)}</b></span>`,aria:'逐月實際費用率',bars:[{v:L.map(r=>r.total),c:'var(--acc)'}]},120):''}
    <div class="o-lbl">${v5E((o.notes||{}).fee||'')}</div>`);}
/* 這檔怎麼運作：類型、倍數、靠什麼做到、和指數倍數的實際差距。現貨與期貨的比例沒有開放資料，只附公布頁，不寫數字 */
const etP=()=>(_v5.d||{}).etf_profile||null,etSp=p=>!!p&&(p.cat==='lev'||p.cat==='fut'||p.cat==='bond');
/* 各標的：[名稱, 價格主要看什麼]。只寫一般性的說明，不寫沒有資料的數字 */
const ET_AS={gold:['黃金','美元強弱、美國實質利率和避險需求。美元與利率走高時，金價通常比較有壓力。'],silver:['白銀','和黃金同向的時候多，但有不少是工業用途，漲跌幅度通常比黃金大。'],copper:['銅','製造業和建設的需求，以及礦場供應。常被當成景氣的參考。'],oil:['原油','產油國產量、庫存和全球需求。原油期貨各月份的價差變化大，換月的影響也比較明顯。'],soy:['黃豆','主要產地的天氣與收成、出口需求。有季節性。'],
  usd:['美元指數','美元對一籃子貨幣的強弱，歐元的比重最大。它不等於美元兌新臺幣。'],jpy:['日圓','日圓兌美元的匯率，主要受美日利差影響。它不等於日圓兌新臺幣。'],vix:['波動率','市場預期的波動。遠月期貨多半比近月貴，長期持有的換月成本很高。']},
 ET_BD={ust:['美國公債','違約風險低，價格主要看利率。'],corp:['公司債','除了利率，還要看公司信用。景氣轉差時，殖利率和公債的差距會拉大，價格下跌。'],junk:['非投資等級債','信用風險較高，景氣轉差時的走勢比較像股票，不能只看利率。'],em:['新興市場債','除了利率，還要看當地的信用狀況和資金流向。'],other:['債券','價格主要看利率和發行人的信用。']};
const etGoal=p=>p.cat==='bond'?`持有${(ET_BD[(p.bond||{}).type]||ET_BD.other)[0]}，殖利率上升時價格下跌`:p.cat==='fut'?`持有${p.asset&&ET_AS[p.asset]?ET_AS[p.asset][0]:''}期貨，追蹤期貨指數`:p.mult?`目標是${p.index&&p.base?v5E(p.base==='taiex'?'加權指數':p.index):'追蹤指數'}單日漲跌的${p.mult<0?'反向':''} ${Math.abs(p.mult)} 倍`:'目標是追蹤指數單日漲跌的倍數';
function etHow(){const p=etP();if(!p)return '';const L=(p.links||[]).map(a=>`<a href="${escH(safeU(a.u))}" target="_blank" rel="noopener">${v5E(a.l)}</a>`).join('');
  const F=[['官方類型',p.kind],['追蹤指數',p.index],['上市日期',p.listed?p.listed.replace(/-/g,'/'):null],['發行單位',p.units?`${v5F(p.units/1e8,p.units<1e9?2:1)} 億`:null]].filter(x=>x[1]);
  if(!F.length&&!etSp(p))return '';
  const lev=p.cat==='lev',N=lev?Math.abs(p.mult||0):0,tw=p.base==='taiex'||p.base==='0050',A=ET_AS[p.asset],B=p.cat==='bond'?ET_BD[(p.bond||{}).type]||ET_BD.other:null,W=lev?[['主要持有期貨',`多半用期貨做到${N>1?`約 ${N} 倍的曝險`:'反向的曝險'}${A?'':'，有的也會搭配股票現貨'}。比例每天調整，請看投信公布的當日成分。`],...(A?[[`${A[0]}看什麼`,A[1]]]:[]),...(A||(p.index&&/債|bond/i.test(p.index))?[]:[['成分股權重不能照搬','指數成分股的權重不等於這檔的持股。期貨以契約金額計算，和現貨相加才是總曝險，所以合計會超過 100%。'].map((t,i)=>i&&N<2?'指數成分股的權重不等於這檔的持股。反向部位主要是賣出期貨，不是持有那些股票。':t)]),['只對「一天」負責','倍數每天重新計算。持有越久、來回震盪越多，和指數累積漲跌的倍數差得越多。'],['期貨要換月','合約到期前要換到下一期，兩期的價差會影響報酬。'],...(tw?[['收盤時間不同','臺股期貨日盤 13:45 收盤，ETF 是 13:30，當天折溢價可能含有這 15 分鐘的差異。']]:[])]
    :p.cat==='fut'?[...(A?[[`${A[0]}看什麼`,A[1]]]:[]),['持有的是期貨',`不是持有${/^(usd|jpy)$/.test(p.asset)?'外幣':'實物'}，走勢可能和現貨報價不同。`],['期貨要換月','合約到期前要換到下一期；下一期比較貴時，長期持有會持續吃掉報酬。'],['交易時間不同','標的多半在海外交易，台股收盤後還會變動。隔天開盤可能直接跳到新的價位，買賣前先看折溢價。'],['沒有成分股','權重看的是期貨合約與保證金，不是股票持股。']]
    :B?[[`${B[0]}看什麼`,B[1]],['殖利率和價格相反','市場殖利率上升，手上的舊債券就比較不值錢；殖利率下降時相反。剩餘年期越長，漲跌越大。'],['匯率會影響報酬','持有海外債券、用新臺幣買賣時，新臺幣升值會吃掉一部分報酬，貶值則會增加。'],['配息不等於賺到','配息來自債券利息，除息後淨值會跟著減少。要看漲跌加上配息的總報酬。'],['淨值會慢一步','海外債券用當地時間的價格計算淨值，和台股收盤不是同一個時間。折溢價偏大時，先確認是不是時間差。']]:[];
  return v5Card('o-c12',etSp(p)?'這檔 ETF 怎麼運作':'基本資料',p.info_date&&(p.kind||p.index)?`證交所資料 ${v5E(p.info_date.replace(/-/g,'/'))}`:'',
    `${etSp(p)?`<p class="et-g">${etGoal(p)}</p>`:''}${F.length?`<dl class="et-k">${F.map(([k,v])=>`<div><dt>${k}</dt><dd>${v5E(v)}</dd></div>`).join('')}</dl>`:''}${W.length?`<dl class="et-w">${W.map(([k,v])=>`<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>`:''}${L?`<div class="et-src">${etSp(p)&&p.cat!=='bond'?'當日部位與現金的比例：':'每日成分：'}${L}</div>`:''}`)+etDrv(p)+etCmp(p);}
/* 美國公債 ETF：同一段期間的殖利率與匯率變化。三欄都是官方數字，不推估存續期間 */
function etDrv(p){const D=p.drivers;if(!D)return '';const R=D.rows||[],S=D.series||[],g=R.filter(r=>r.rate!=null&&r.etf!=null).slice(-1)[0]||R.filter(r=>r.rate!=null).slice(-1)[0]||R[0],pc=v=>v==null?'—':v5SP(v,2),pt=v=>v==null?'—':v===0?'持平':`${v5S(v,2)} 點`,dy=s=>v5E(String(s).replace(/-/g,'/')),E=S.map(r=>r[1]),he=E.filter(v=>v!=null).length>5,hr=S.filter(r=>r[2]!=null).length>5,lr=S.reduce((a,r,i)=>r[2]!=null?i:a,-1);
  const P=[...(hr?[{h:150,cap:`美債 ${v5E(D.tenor)}殖利率（%）`,lines:[{v:S.map(r=>r[2]),c:'var(--ink)',join:3}]}]:[]),...(he?[{h:150,cap:'這檔 ETF 累積漲跌（%）',lines:[{v:E,c:'var(--acc)'}],zero:true}]:[])];
  return v5Card('o-c12','殖利率與匯率怎麼影響這檔',`至 ${dy(D.date)}`,`<p class="et-g">近 ${g.days} 個交易日，美債 ${v5E(D.tenor)}殖利率${g.rate==null?'沒有資料':g.rate===0?'持平':`${g.rate>0?'上升':'下降'} ${v5F(Math.abs(g.rate),2)} 個百分點`}${g.etf==null?'':`，這檔${g.etf===0?'持平':`${g.etf>0?'上漲':'下跌'} ${v5FP(Math.abs(g.etf),2)}`}`}</p>
    ${P.length?rmSlot({n:S.length,xl:i=>x6Md(S[i][0]),aria:'美債殖利率與這檔 ETF 的走勢',rd:i=>`<b>${dy(S[i][0])}</b><span>殖利率 <b>${S[i][2]==null?(i<lr?'美國休市':'尚未公布'):v5FP(S[i][2],2)}</b></span>${he?`<span>這檔 <b>${pc(S[i][1])}</b></span>`:''}`,P}):''}
    <table class="r-t mp-t"><thead><tr><th>交易日</th><th>這檔 ETF</th><th>殖利率變化</th><th>美元兌新臺幣</th></tr></thead><tbody>${R.map(r=>`<tr><td>近 ${r.days} 日</td><td class="${v5C(r.etf)}">${pc(r.etf)}</td><td>${pt(r.rate)}</td><td>${pc(r.fx)}</td></tr>`).join('')}</tbody></table>
    <div class="o-lbl">${D.rate?`殖利率最新是 ${dy(D.rate[0])} 的 ${v5FP(D.rate[1],2)}，`:''}${D.fx?`匯率最新是 ${dy(D.fx[0])} 的 ${v5F(D.fx[1],3)} 元。`:''}殖利率變化的「點」是百分點；美元兌新臺幣正數代表美元變貴。圖上每一點都是當天公布的殖利率，美國休市那天沒有數字，線直接連到下一個公布日；還沒公布的留空。表格比的是台股收盤時已經知道的數字，也就是前一個美國交易日。美債 ${v5E(D.tenor)}是最接近的公布天期，和這檔持有的債券不完全相同。</div>${(D.attribution||[]).map(a=>`<div class="o-lbl et-src">${v5E(a.t)} <a href="${escH(safeU(a.u))}" target="_blank" rel="noopener">${v5E(a.l)}</a></div>`).join('')}`);}
function etCmp(p){if(p.cat!=='lev'||!p.mult)return '';const C=p.compare,m=p.mult,T=`指數 × ${m<0?'−':''}${Math.abs(m)}`;
  if(!C)return p.why==='no_index'?'':v5Card('o-c12','和指數倍數的差距','',v5Empty('目前算不出來','連續的官方收盤還不到 5 天。資料每天累積，足夠後自動顯示。'));
  const S=C.series||[],g=C.rows[C.rows.length-1],pc=v=>v5SP(v,2);
  return v5Card('o-c12','和指數倍數的差距',`收盤價，至 ${v5E(C.date.replace(/-/g,'/'))}`,`<p class="et-g">近 ${g.days} 個交易日，${v5E(p.base_name)} ${pc(g.base)}，這檔 ${pc(g.etf)}</p>
    ${S.length>5?`<div class="et-lg"><span><i style="background:var(--acc)"></i>這檔 ETF</span><span><i class="d"></i>${T}</span></div>`+rmLine({n:S.length,xl:i=>x6Md(S[i][0]),aria:'這檔 ETF 與指數倍數的累積漲跌',rd:i=>`<b>${v5E(S[i][0].replace(/-/g,'/'))}</b><span>這檔 <b>${pc(S[i][1])}</b></span><span>${T} <b>${pc(S[i][2])}</b></span>`,lines:[{v:S.map(r=>r[2]),c:'var(--t3)',dash:'5 4'},{v:S.map(r=>r[1]),c:'var(--acc)'}]},210):''}
    <table class="r-t mp-t"><thead><tr><th>交易日</th><th>這檔 ETF</th><th>指數</th><th>${T}</th><th>差距</th></tr></thead><tbody>${C.rows.map(r=>`<tr><td>近 ${r.days} 日</td><td class="${v5C(r.etf)}">${pc(r.etf)}</td><td class="${v5C(r.base)}">${pc(r.base)}</td><td>${pc(r.times)}</td><td>${v5S(r.gap,2)} 點</td></tr>`).join('')}</tbody></table>
    <div class="o-lbl">「差距」是這檔的累積漲跌減去指數累積漲跌的 ${m<0?'−':''}${Math.abs(m)} 倍，單位是百分點。來源包括每天重新調整、期貨價差、費用與折溢價。${p.base==='0050'?'臺灣50指數沒有每日開放資料，這裡用追蹤同一指數的 0050 對照（除息已還原），含 0050 自己的費用與折溢價，只能當近似值。':p.base!=='taiex'?`期貨指數沒有每日開放資料，這裡用追蹤同一個指數的 ${v5E(p.base)} 對照，含它自己的費用與折溢價，只能當近似值。`:'加權指數不含股利，除息旺季時和期貨的走勢會有落差。'}</div>`);}
/* 總覽分頁的一行提醒 */
function etHint(){const p=etP();if(!etSp(p))return stNil('基金類商品','ETF、ETN 沒有營收、獲利、本益比，這些項目不適用。淨值、費用與配息在「淨值與費用」分頁。');
  return v5Card('o-c12',p.cat==='bond'?'債券 ETF':p.cat==='fut'?'商品與期貨 ETF':p.mult<0?'反向型 ETF':'槓桿型 ETF','',`<p class="et-g">${etGoal(p)}</p><p class="et-h">${p.cat==='bond'?'剩餘年期越長，價格對利率越敏感。用新臺幣買賣，匯率也會影響報酬。':'主要持有期貨，不能用一般 ETF 的成分股權重來看。'}${p.cat==='lev'?'持有超過一天，結果會和指數累積漲跌的倍數不同。':''}</p><button type="button" class="btn" onclick="v5Set('tab','fin')">看怎麼運作</button>`);}
/* 官方配息紀錄；站內還沒有存到時回空字串，由呼叫端用原本那一份 */
function etDiv(o){const L=(o.div_history||[]).filter(r=>r&&r.ex_date&&v5Num(r.cash)!=null).slice().sort((a,b)=>a.ex_date<b.ex_date?1:-1);const S=(o.status||{}).div||{};if(!L.length)return o.div_n===0&&S.from?v5Card('o-c12','配息','',v5Empty('這段期間沒有配息',`公會每月公布一次，${v5E(etfMon(S.from))} 至 ${v5E(etfMon(S.to))} 沒有這一檔的配息紀錄。`)):'';
  const cy=r=>r.ccy&&r.ccy!=='TWD'?v5E(r.ccy):'元',dt=s=>s?v5E(String(s).replace(/-/g,'/')):'—';
  return v5Card('o-c12','配息',`${o.div_sum!=null&&o.div_n?`${v5E((o.labels||{}).div||'累計')} ${v3Fmt(o.div_sum)} 元，${o.div_n} 次`:''}`,
    `<table class="r-t mp-t"><thead><tr><th>除息日</th><th>每單位配息</th><th>發放日</th></tr></thead><tbody>${L.slice(0,24).map(r=>`<tr><td>${dt(r.ex_date)}</td><td>${v3Fmt(r.cash)} ${cy(r)}</td><td>${dt(r.pay_date)}</td></tr>`).join('')}</tbody></table>
    <div class="o-lbl">${S.from?`公會每月公布一次，這裡收錄 ${v5E(etfMon(S.from))} 至 ${v5E(etfMon(S.to))}。`:''}${o.div_why?v5E((o.why||{})[o.div_why]||'')+'。':''}</div>`);}
function etTab(o,old){const d=etDiv(o);
  return etHow()+etNav(o)+etFee(o)+(d||old)+`<div class="o-lbl o-c12">ETF、ETN 不是一般公司，沒有月營收、季報、EPS 與資產負債表，所以這裡不列。${o.history_failed?'逐日與逐月紀錄這次讀不到，先顯示最新一期。':''}</div><div class="o-lbl o-c12 et-src">${(o.attribution||[]).map(a=>`${v5E(a.t)} <a href="${escH(safeU(a.u))}" target="_blank" rel="noopener">${v5E(a.l)}</a>`).join('')}</div>`;}
/*lazy:end*/
