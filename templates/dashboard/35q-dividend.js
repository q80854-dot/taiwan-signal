/*lazy:start stk*/
/* 2026-12-28 個股頁股利：年度合計（現金、股票、配發率）＋逐次紀錄（除息、除權、發放日）。
   配發率＝那一年度現金股利 ÷ 同年度每股盈餘；還沒配完的年度、虧損或缺每股盈餘的年度不算。 */
function dvYears(fm){const D=(fm||{}).dividend||{},E={};((((((_v5.d||{}).fin_series||{}).quarters)||{}).years)||[]).forEach(y=>{E[y.year]=v5Num(y.eps);});
  let Y=(D.years||[]).slice(0,8);
  if(!Y.length&&D.recent_only)Y=(D.records||[]).map(r=>({m:/^(\d{3})年?$/.exec(String(r.period||'').trim()),r})).filter(x=>x.m).map(x=>({year:+x.m[1]+1911,cash:x.r.cash,stock:x.r.stock,n:1,done:true}));   /* 官方表只有今年決議：一年一次的才能當全年 */
  return Y.map(y=>{const e=E[y.year]??null,c=v5Num(y.cash);return {...y,eps:e,pay:y.done&&c!=null&&e>0?c/e*100:null};});}
function dvCard(fm,dr){const D=(fm||{}).dividend||{},dt=s=>s?v5E(String(s).replace(/-/g,'/')):'—',Y=dvYears(fm);
  if(!dr.length)return v5Card('o-c12','股利','',v5Empty('沒有股利紀錄',''));
  const hx=dr.some(r=>r.ex_cash||r.ex_stock),hp=dr.some(r=>r.pay),st=dr.some(r=>v5Num(r.stock)>0),ex=r=>(+r.cash>0?r.ex_cash:r.ex_stock)||r.ex_cash||r.ex_stock,he=Y.some(y=>y.eps!=null),open=Y.some(y=>!y.done);
  const yT=Y.length?`<table class="r-t mp-t"><thead><tr><th>盈餘年度</th><th>現金股利</th>${st?'<th>股票股利</th>':''}${he?'<th>每股盈餘</th><th>配發率</th>':''}</tr></thead><tbody>${Y.map(y=>`<tr><td>${y.year}${y.done?'':'<small>還沒配完</small>'}</td><td>${v5F(y.cash,2)} 元${y.n>1?`<small>${y.n} 次</small>`:''}</td>${st?`<td>${v5F(y.stock,2)} 元</td>`:''}${he?`<td>${y.eps==null?'—':v5F(y.eps,2).replace('-','−')+' 元'}</td><td>${y.pay==null?'—':v5FP(y.pay,0)}</td>`:''}</tr>`).join('')}</tbody></table>`:'';
  const rT=hx||hp||!Y.length?`<table class="r-t mp-t"><thead><tr><th>期別</th><th>現金</th>${st?'<th>股票</th>':''}${hx?'<th>除權息日</th>':''}${hp?'<th>發放日</th>':''}</tr></thead><tbody>${dr.map(r=>`<tr><td>${v5E(rocP(r.period))}</td><td>${v5F(r.cash,2)}</td>${st?`<td>${v5F(r.stock,2)}</td>`:''}${hx?`<td>${dt(ex(r))}</td>`:''}${hp?`<td>${dt(r.pay)}</td>`:''}</tr>`).join('')}</tbody></table>`:'';
  const nt=[he?`配發率是現金股利除以同一年度的每股盈餘${open?'，還沒配完的年度不算':''}；虧損年度不適用。`:'',D.recent_only?'官方彙總表只有今年董事會決議的股利，過去年度與除權息日不在表裡。':''].filter(Boolean);
  return v5Card('o-c12','股利',`單位：元${v5Stale(D)}`,(yT&&rT?`<div class="dv-2"><div><h3>年度合計</h3>${yT}</div><div><h3>逐次紀錄，近 ${dr.length} 次</h3>${rT}</div></div>`:yT||rT)+nt.map(x=>`<div class="o-lbl">${x}</div>`).join(''));}
/*lazy:end*/
