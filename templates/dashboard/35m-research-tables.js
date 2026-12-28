/*lazy:start stk*/
/* 2026-12-28 財報歷史表（站主：個股研究要一次查完）：近 36 個月營收、近 12 月合計、年營收、逐季損益、年度損益。
   資料＝後端 fin_series.revenue_table／quarters（fin_history.py）；金額一律千元進來，這裡換成元再選單位。缺的寫「—」，不推估。 */
const rfK=v=>{const n=v5Num(v);return n==null?null:n*1e3;};
/* 整張表共用一個單位：最大值 10 億以上用億元，小公司用百萬元（不會整欄都是 0.0） */
function rfUnit(vs){const m=Math.max(0,...vs.map(v=>Math.abs(v5Num(v)||0))),big=m>=1e9,k=big?1e8:1e6,dg=m/k>=1000?0:m/k>=100?1:2;
  return {n:big?'億元':'百萬元',f:v=>v5Num(v)==null?'—':v5F(v/k,dg).replace('-','−')};}
const rfT=()=>{const t=((_v5.d||{}).fin_series||{}).revenue_table;return t&&(t.months||[]).some(x=>v5Num(x.revenue)!=null)?t:null;};
const RF_NOTE={ly_neg:'去年同月營收是零或負數，不算年增率',pm_neg:'上月營收是零或負數，不算月增率'};
const rfTd=(v,note)=>v==null&&note?`<td title="${RF_NOTE[note]}">不計</td>`:`<td class="${v5C(v)}">${v5Yp(v,1)}</td>`;
function rfRevTable(){const T=rfT();if(!T)return '';
  const M=T.months.slice().reverse(),U=rfUnit(M.flatMap(x=>[rfK(x.revenue),rfK(x.cum)])),hd=`<thead><tr><th>月份</th><th>營收</th><th>月增</th><th>年增</th><th>今年累計</th><th>累計年增</th></tr></thead>`;
  const row=x=>`<tr><td class="o-mono">${rsYm(x.period)}</td><td>${U.f(rfK(x.revenue))}</td>${rfTd(x.mom,x.note==='pm_neg'&&x.note)}${rfTd(x.yoy,x.note==='ly_neg'&&x.note)}<td>${U.f(rfK(x.cum))}</td><td class="${v5C(x.cum_yoy)}">${v5Yp(x.cum_yoy,1)}</td></tr>`;
  const tb=a=>`<div class="x-sc"><table class="r-t rf-t">${hd}<tbody>${a.map(row).join('')}</tbody></table></div>`,bad=[...new Set(M.map(x=>x.note).filter(Boolean))];
  return `<div><h3 class="rf-h">每月營收<small>${U.n}</small></h3>${tb(M.slice(0,12))}${bad.map(k=>`<div class="o-lbl">不計：${RF_NOTE[k]}。</div>`).join('')}
    ${M.length>12?`<details class="r-more" data-k="rf-m"><summary>更早 ${M.length-12} 個月</summary>${tb(M.slice(12))}</details>`:`<div class="o-lbl">目前存有 ${M.length} 個月，會往前補到 36 個月。</div>`}</div>`;}
/* 近 12 月合計與年營收 */
function rfYearTable(){const T=rfT();if(!T||!T.ttm&&!(T.years||[]).length)return '';
  const Y=T.years||[],t=T.ttm,U=rfUnit([...Y.map(x=>rfK(x.revenue)),t&&rfK(t.revenue)]);
  return `<div><h3 class="rf-h">年營收<small>${U.n}</small></h3><div class="x-sc"><table class="r-t rf-t"><thead><tr><th>期間</th><th>營收</th><th>年增</th></tr></thead><tbody>
    ${t?`<tr><td>近 12 個月<small>${rsYm(t.from)}～${rsYm(t.to)}</small></td><td>${U.f(rfK(t.revenue))}</td><td class="${v5C(t.yoy)}">${v5Yp(t.yoy,1)}</td></tr>`:''}
    ${Y.map(x=>`<tr><td>${x.year}${x.months<12?`<small>1～${x.months} 月</small>`:''}</td><td>${U.f(rfK(x.revenue))}</td><td class="${v5C(x.yoy)}">${v5Yp(x.yoy,1)}</td></tr>`).join('')}</tbody></table></div></div>`;}
/* 逐季損益：官方只公布今年累計，單季＝這一季累計減上一季累計；缺上一季就留空 */
const rfQn=p=>`${p.slice(0,4)} Q${p.slice(5)}`;
/* 損益表和資產負債表不一定同一天公布：每個數字各找「最新一個有值的季度」，並寫明是哪一季 */
const rfPick=(A,g)=>A.find(x=>v5Num(g(x))!=null)||A[0]||{},rfSpan=x=>{const q=+String(x.period||'').slice(5);return q===1?'第 1 季':q===4?'全年':`前 ${q} 季累計`;};
/* 單季每股盈餘（從 0 起算）與利潤率；缺的季度留空，不連線 */
function rfQChart(one,fin){const N=p=>+p.slice(0,4)*4+ +p.slice(5)-1,A=one.slice().sort((a,b)=>N(a.period)-N(b.period)),by=new Map(A.map(x=>[N(x.period),x]));if(A.length<4)return '';
  const S=[];for(let k=N(A[0].period);k<=N(A[A.length-1].period);k++)S.push(by.get(k)||{period:`${Math.floor(k/4)}Q${k%4+1}`});
  const col=k=>S.map(x=>v5Num(x[k])),has=k=>col(k).filter(v=>v!=null).length>1,L=[...(fin?[]:[['gm','毛利率','var(--acc)',''],['om','營業利益率','var(--kl-c5)','5 4']]),['nm','淨利率','var(--ink)','']].filter(x=>has(x[0])),E=has('eps');if(!E&&!L.length)return '';
  return rmSlot({n:S.length,cls:'rq',peer:i=>[i-4,i-8].filter(j=>j>=0),xl:i=>+S[i].period.slice(5)===1?S[i].period.slice(0,4):'Q'+S[i].period.slice(5),yr:i=>+S[i].period.slice(5)===1,
    rd:i=>`<b>${rfQn(S[i].period)}</b>${E?`<span>每股盈餘 <b>${v5U(S[i].eps,2,'元')}</b></span>`:''}${L.map(([k,n,c])=>rmKey(c,`${n} <b>${v5FP(S[i][k],1)}</b>`,1)).join('')}`,aria:`近 ${S.length} 季每股盈餘${L.length?'與利潤率':''}`,
    P:[...(E?[{h:150,zero:true,cap:'單季每股盈餘（元）',bars:[{v:col('eps'),c:v=>v<0?'var(--chart-down)':'var(--acc)'}],fy:v=>v5F(v,2).replace(/\.?0+$/,'').replace('-','−')}]:[]),...(L.length?[{h:110,cap:'利潤率',lines:L.map(([k,,c,d])=>({v:col(k),c,dash:d})),fy:v=>v+'%'}]:[])]});}
function rfQuarterC(){const Q=((_v5.d||{}).fin_series||{}).quarters;if(!Q||!(Q.quarters||[]).length||_v5IsFund())return '';
  const A=Q.quarters.slice().reverse(),one=A.filter(x=>['revenue','net','net_parent','eps'].some(k=>v5Num(x[k])!=null)),L=rfPick(A,x=>(x.cum||{}).net??(x.cum||{}).eps),fin=rsFin();
  const st=(n,v)=>`<div class="o-stat">${n}<b>${v}</b></div>`,c=L.cum||{},U=rfUnit([...one.flatMap(x=>[rfK(x.revenue),rfK(x.net_parent)]),...(one.length?[]:[rfK(c.revenue)])]);
  const span=rfSpan(L),lb=x=>(x.period===L.period?'':x.period.slice(0,4)+' ')+rfSpan(x),B=rfPick(A,x=>x.bvps),E=rfPick(A,x=>x.roe_ytd),R=rfPick(A,x=>x.roa_ytd);
  const seen=new Set((ivF()||{}).keys||[]),top=`<div class="o-inset rs-g4">${st('EPS（'+span+'）',v5U(c.eps,2,'元'))}${Q.eps_ttm&&!seen.has('eps')?st('EPS（近四季）',v5U(Q.eps_ttm.value,2,'元')):''}${st('屬於母公司的淨利',v5Yi(rfK(c.net_parent)))}${seen.has('bvps')?'':st('每股淨值'+(B.period===L.period?'':`（${rfQn(B.period)} 季底）`),v5U(B.bvps,2,'元'))}${seen.has('roe')?'':st('股東權益報酬率（'+lb(E)+'）',v5FP(E.roe_ytd,1))}${st('資產報酬率（'+lb(R)+'）',v5FP(R.roa_ytd,2))}</div>`;
  const tb=(hd,f)=>`<div class="x-sc"><table class="r-t rf-t"><thead><tr><th>季度</th>${hd.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${one.map(x=>`<tr><td class="o-mono">${rfQn(x.period)}</td>${f(x).join('')}</tr>`).join('')}</tbody></table></div>`,
    td=v=>`<td>${v}</td>`,up=v=>`<td class="${v5C(v)}">${v5Yp(v,1)}</td>`,a=(x,k)=>td(U.f(rfK(x[k])));
  /* 各業別的欄位：金控、銀行看收益來源、呆帳與費用；保險沒有可比的營收；證券沒有毛利 */
  const kd=(ivF()||{}).type,eps=x=>td(v5F(x.eps,2).replace('-','−')),FC={fh:[['收益','revenue'],['呆帳提存','provision'],['營業費用','opex']],ins:[['淨利','net']],bd:[['收益','revenue'],['營業利益','op']]};FC.basi=FC.fh;
  const fc=FC[kd],fh=fc&&[...fc.map(z=>z[0]),'母公司淨利','其他綜合損益','EPS'],fr=(x,W)=>[...fc.map(z=>z[1]),'net_parent','oci'].map(k=>td(W.f(rfK(x[k])))).concat(eps(x));
  const main=one.length&&fc?`<div><h3 class="rf-h">單季<small>${U.n}</small></h3>${tb(fh,x=>fr(x,U))}</div>`:one.length?`<div><h3 class="rf-h">單季<small>${U.n}</small></h3>${tb(['營收','營收年增',...(fin?[]:['毛利率','營業利益率']),'淨利率','母公司淨利','EPS'],x=>[a(x,'revenue'),up(x.rev_yoy),...(fin?[]:[td(v5FP(x.gm,1)),td(v5FP(x.om,1))]),td(v5FP(x.nm,1)),a(x,'net_parent'),td(v5F(x.eps,2).replace('-','−'))])}</div>
    ${fin||!one.some(x=>v5Num(x.pretax)!=null)?'':`<details class="r-more" data-k="rf-q"><summary>損益科目金額</summary>${tb(['成本','毛利','營業費用','營業利益','業外','稅前淨利','所得稅','淨利'],x=>['cost','gross','opex','op','nonop','pretax','tax','net'].map(k=>a(x,k)))}</details>`}`
    :`<div class="o-lbl">官方每季只公布今年累計，要有上一季才能算單季。本站從 ${rfQn(Q.since||L.period)} 開始每季保存，下一季公布後就會出現。</div>`;
  const Y=Q.years||[],V=rfUnit(Y.flatMap(x=>[rfK(x.revenue),rfK(x.net_parent)])),yr=Y.length?`<div><h3 class="rf-h">年度<small>${V.n}</small></h3><div class="x-sc"><table class="r-t rf-t"><thead><tr><th>年度</th>${fc?fh.map(h=>`<th>${h}</th>`).join(''):`<th>營收</th><th>年增</th>${fin?'':'<th>毛利率</th><th>營業利益率</th>'}<th>淨利率</th><th>母公司淨利</th><th>EPS</th>`}<th>股東權益報酬率</th></tr></thead><tbody>${Y.map(x=>fc?`<tr><td>${x.year}</td>${fr(x,V).join('')}${td(v5FP(x.roe,1))}</tr>`:`<tr><td>${x.year}</td>${td(V.f(rfK(x.revenue)))}${up(x.rev_yoy)}${fin?'':td(v5FP(x.gm,1))+td(v5FP(x.om,1))}${td(v5FP(x.nm,1))}${td(V.f(rfK(x.net_parent)))}${td(v5F(x.eps,2).replace('-','−'))}${td(v5FP(x.roe,1))}</tr>`).join('')}</tbody></table></div></div>`:'';
  return v5Card('o-c12','逐季獲利',`${rfQn(L.period)} · 官方財報`,`<div class="rs-col">${top}${rfQChart(one,fin)}${one.length>3?`<details class="rv-tb" data-k="rf-qa"><summary>每季與年度的完整數字</summary><div class="rs-col">${main}${yr}</div></details>`:main+yr}<div class="o-lbl">股東權益報酬率＝屬於母公司的淨利 ÷ 期末母公司權益；資產報酬率＝合併淨利 ÷ 期末總資產。兩者都是該期間的數字，沒有換算成一年。${one.some(x=>x.eps_note)?'單季 EPS 留空的季度，是增資或減資讓股數變動太大，不能用兩季累計相減。':''}</div></div>`);}
/* 自己的估值歷史：滿 20 個交易日才畫，滿 120 天才寫百分位 */
function rfValHist(skipPe){const V=((_v5.d||{}).fin_series||{}).valuation;if(!V)return '';
  const it=[['pe','本益比',v=>v5F(v,1)],['pb','股價淨值比',v=>v5F(v,2)],['yield_pct','殖利率',v=>v5FP(v,2)]].filter(([k])=>!(k==='pe'&&skipPe)&&V[k]&&V[k].n>=20&&V[k].cur!=null);
  return it.map(([k,n,f])=>{const x=V[k];return `<div><div class="rs-vh"><span>${n}，和自己比</span><small>${v5Md(V.from)} 起 ${x.n} 個交易日${x.pctile==null?'':`，高於其中 ${x.pctile}% 的日子`}</small></div>${rmStrip([x.min,null,x.median,null,x.max,x.max],x.cur,f)}</div>`;}).join('');}
/* 顯示前核對沒通過的欄位：數字已經先拿掉，這裡說明原因 */
function rfChk(){const L=[...((_v5.d||{}).checking||[]),...((_v5.fm||{}).checking||[])].map(x=>x.label).filter((x,i,a)=>x&&a.indexOf(x)===i);
  return L.length?`<div class="rf-chk" role="status"><b>核對中：${L.map(v5E).join('、')}</b><span>這些數字和官方的其他資料對不上，核對完才會顯示。</span></div>`:'';}
/*lazy:end*/
