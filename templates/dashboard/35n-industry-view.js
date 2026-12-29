/*lazy:start stk*/
/* 2026-12-28 不同產業看不同的數字（站主：金融股不適合用一般的營收、現金流來看）。要看哪些由後端 industry_view.py 依官方報表種類決定；
   這裡只負責對到畫面上的數字與期間。缺的寫「—」；不適用的列出名稱，不放一格空的。 */
const ivF=()=>((_v5.d||{}).industry_view||{}).focus||null,ivS=()=>((_v5.d||{}).industry_view||{}).structure||null;
const IV_NA={gross_margin:'毛利率',op_margin:'營業利益率',revenue_yoy:'營收年增',revenue_mom:'單月營收的月增',debt_ratio:'負債比',cash_flow:'現金流量'};
const ivPer=p=>{const m=/^(\d{4})Q([1-4])$/.exec(String(p||''));return !m?'':`${m[1]} ${m[2]==='1'?'第 1 季':m[2]==='4'?'全年':`前 ${m[2]} 季`}`;};
/* 鍵 → [名稱, 數字, 期間, 顏色 class] */
function ivStat(k){const d=_v5.d||{},Q=((d.fin_series||{}).quarters||{}),A=(Q.quarters||[]).slice().reverse(),I=rfPick(A,x=>(x.cum||{}).eps),c=I.cum||{},pk=k=>rfPick(A,x=>x[k]),pe=x=>x.period?`${String(x.period).slice(0,4)} 第 ${String(x.period).slice(5)} 季底`:'',s=ivS()||{},sp=ivPer(s.period),pq=d.profitability_quality||{},R=rsRev()||{},T=rfT()||{},t=T.ttm,v=rsVal();
  const pm=/^(\d{2,3})Q([1-4])$/.exec(String(pq.period||'')),pp=pm?ivPer(`${+pm[1]+1911}Q${pm[2]}`):'',ym=R.ym?`${rsYm(R.ym)}`:'',vd=v.date?v5Md(v.date):'';
  return ({eps:()=>Q.eps_ttm?['EPS',v5U(Q.eps_ttm.value,2,'元'),`到 ${rfQn(Q.eps_ttm.to)} 的近四季`]:['EPS',v5U(c.eps,2,'元'),ivPer(I.period)],
    roe:()=>['股東權益報酬率',v5FP(pk('roe_ytd').roe_ytd,1),ivPer(pk('roe_ytd').period)],bvps:()=>['每股淨值',v5U(pk('bvps').bvps,2,'元'),pe(pk('bvps'))],pb:()=>['股價淨值比',v5U(v.pb,2,'倍'),vd],
    oci:()=>['其他綜合損益',v5Yi(rfK(s.oci)),s.oci_equity==null?sp:`${sp}，占淨值 ${v5FP(s.oci_equity,1).replace('-','−')}`,v5C(s.oci)],
    provision:()=>['呆帳提存占收益',v5FP(s.provision_share,1),sp],cost_income:()=>['營業費用占收益',v5FP(s.cost_income,1),sp],
    gross_margin:()=>['毛利率',v5FP(pq.gross_margin_pct,1),pp],op_margin:()=>['營業利益率',v5FP(pq.operating_margin_pct,1),pp],
    revenue_yoy:()=>['營收年增',v5Yp(R.yoy,1),ym,v5C(R.yoy)],rev_cum_yoy:()=>['累計營收年增',v5Yp(R.cyoy,1),ym&&`到 ${ym}`,v5C(R.cyoy)],
    rev_ttm:()=>['近 12 個月營收',t?v5Yi(rfK(t.revenue)):'—',t&&t.yoy!=null?`年增 ${v5SP(t.yoy,1)}`:t?`到 ${rsYm(t.to)}`:''],
    debt_ratio:()=>['負債比',v5FP(pk('debt').debt,1),pe(pk('debt'))],current_ratio:()=>['流動比率',v5FP(pk('current').current,0),pe(pk('current'))],yield:()=>['殖利率',v5Yld(v.yl),vd]}[k]||(()=>null))();}
function ivFocusC(){const F=ivF();if(!F||_v5IsFund())return '';
  const A=F.keys.map(ivStat).filter(Boolean),na=(F.na||[]).map(k=>IV_NA[k]).filter(Boolean);if(!A.some(x=>x[1]!=='—'))return '';
  return v5Card('o-c12','重點數據',v5E(F.name),`<div class="rs-col"><dl class="iv-g">${A.map(([n,v,p,c])=>`<div><dt>${n}</dt><dd class="${c||''}">${v}</dd><dd class="iv-p">${p||''}</dd></div>`).join('')}</dl>
    ${F.why?`<p class="iv-w">${v5E(F.why)}</p>`:''}${na.length?`<p class="iv-w">不適用：${na.join('、')}。</p>`:''}</div>`);}
/* 金融業的獲利拆解：科目加總已在後端和官方稅前損益核對過 */
function ivFallRows(Y){const s=ivS(),P=(s||{}).parts,N=v5Num((Y||{}).net);if(!P||N==null||!(P.total>0)||P.interest<0)return null;
  const yq=/^(\d{4})-(\d{2})/.exec(String(Y.date||''));if(!yq||s.period!==`${yq[1]}Q${Math.ceil(+yq[2]/3)}`)return null;   /* 兩份資料分開抓：不是同一季就不拆，不拿 Q2 的稅前去減 Q3 的淨利 */
  const K=v=>(v||0)*1e3,R=K(P.total),T=v=>v5Yv(v),p=v=>v5FP(v/R*100,1).replace('-','−'),out=[];let at=0;
  const mv=(n,dv)=>{if(!dv)return;out.push({n,a:at,b:at+dv,t:(at&&dv>0?'+':'')+T(dv),p:p(dv),k:dv>0?'add':'cut'});at+=dv;},sum=(n,v)=>{out.push({n,a:0,b:v,t:T(v),p:p(v),k:'sum'});at=v;};
  mv('利息淨收益',K(P.interest));mv('非利息收益',K(P.other));sum('收益合計',R);mv('呆帳提存',-K(P.provision));mv('保險準備',-K(P.ins_reserve));mv('營業費用',-K(P.opex));sum('稅前淨利',K(P.pretax));mv('所得稅',N-K(P.pretax));sum('淨利',N);return out;}
/* 金融業的月營收：放在最後、收起來，說明為什麼不拿來判斷 */
const ivRevFold=()=>{const c=rsRevC();return c?`<details class="o-card o-c12 iv-rv" data-k="iv-rv"><summary><h2>月營收</h2><span>金融業的月營收含投資損益，起伏大，只供參考</span></summary>${c.replace(/<h2>[\s\S]*?<\/h2>/,'').replace('class="o-card','class="o-card st-fi')}</details>`:'';};
/*lazy:end*/
