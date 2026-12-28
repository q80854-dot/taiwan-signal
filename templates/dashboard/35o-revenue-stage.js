/*lazy:start stk*/
/* 2026-12-28 月營收主圖：近 36 個月的實際金額（從 0 起算），下面對齊每個月的年增率。
   點一個月，去年、前年同月會一起亮，上方數字跟著換；完整數字表收在圖下面。資料與 35m 的表同一份（fin_series.revenue_table）。 */
function rvStage(){const T=rfT();if(!T||T.months.length<6||rsFin())return '';
  const M=T.months,n=M.length,U=rfUnit(M.map(x=>rfK(x.revenue))),R=rsRev(),yl=+M[n-1].period.slice(0,4),R0=M.map(x=>rfK(x.revenue)),Yy=M.map(x=>v5Num(x.yoy)),hasY=Yy.some(v=>v!=null);
  /* 前 12、24 個月不一定剛好在陣列的第 i-12 格（中間可能缺月），用年月對 */
  const by=new Map(M.map((x,i)=>[x.period,i])),pr=(i,k)=>by.get(`${+M[i].period.slice(0,4)-k}${M[i].period.slice(4)}`);
  const big=(v,u,c)=>`<b class="${c||''}">${v}</b>${u?`<small>${u}</small>`:''}`,pc=(v,nt)=>v==null&&nt?'<b title="'+RF_NOTE[nt]+'">不計</b>':big(v5Yp(v,1),'',v5C(v));
  const rd=i=>{const x=M[i],a=pr(i,1);return `<div class="rv-m"><span>${+x.period.slice(0,4)} 年 ${+x.period.slice(5)} 月營收</span><div>${big(U.f(R0[i]),U.n)}</div></div>
    <div class="rv-k"><div><span>和去年同月比</span>${pc(x.yoy,x.note==='ly_neg'&&x.note)}<em>${(x.ly??(a==null?null:R0[a]))==null?'':`去年 ${U.f(x.ly!=null?rfK(x.ly):R0[a])}`}</em></div><div><span>和上個月比</span>${pc(x.mom,x.note==='pm_neg'&&x.note)}<em>${i&&R0[i-1]!=null?`上月 ${U.f(R0[i-1])}`:''}</em></div><div><span>${+x.period.slice(5)===1?'1 月':'1～'+ +x.period.slice(5)+' 月'}累計</span>${big(U.f(rfK(x.cum)),'')}<em>${x.cum_yoy==null?'':`年增 ${v5SP(x.cum_yoy,1)}`}</em></div></div>`;};
  const ch=rmSlot({n,cls:'rv',peer:i=>[pr(i,1),pr(i,2)].filter(j=>j!=null),xl:i=>+M[i].period.slice(5)===1?M[i].period.slice(0,4):+M[i].period.slice(5)+' 月',yr:i=>+M[i].period.slice(5)===1,rd,
    aria:`近 ${n} 個月營收，最新 ${rsYm(M[n-1].period)} ${U.f(R0[n-1])} ${U.n}`,
    P:[{h:226,zero:true,cap:`營收（${U.n}）`,bars:[{v:R0,c:(v,i)=>`var(--rv${Math.min(2,yl-+M[i].period.slice(0,4))})`}],fy:v=>U.f(v).replace(/(\.\d*?)0+$/,'$1').replace(/\.$/,'')},...(hasY?[{h:92,zero:true,cap:'年增率',bars:[{v:Yy,c:rsPm}],fy:v=>v5F(v,0).replace('-','−')+'%'}]:[])]});
  const v=M.map(x=>[v5Num(x.yoy),x.period]).filter(x=>x[0]!=null),hi=v.length&&v.reduce((a,x)=>x[0]>a[0]?x:a),lo=v.length&&v.reduce((a,x)=>x[0]<a[0]?x:a),t=T.ttm,Uy=t&&rfUnit([rfK(t.revenue)]);
  const ft=[t?`近 12 個月合計 <b>${Uy.f(rfK(t.revenue))}</b> ${Uy.n}${t.yoy==null?'':`，年增 <b>${v5SP(t.yoy,1)}</b>`}`:'',v.length>5?`年增率最高 <b>${v5SP(hi[0],1)}</b>（${rsYm(hi[1])}），最低 <b>${v5SP(lo[0],1)}</b>（${rsYm(lo[1])}）`:''].filter(Boolean);
  return `<section class="o-c12 rv-s sg"><h2>月營收</h2>${ch}<div class="rv-ft">${ft.map(x=>`<span>${x}</span>`).join('')}</div>${R&&R.neg?`<p class="hs-ms">${R.neg}</p>`:''}
    <details class="rv-tb" data-k="rf-all"><summary>每月與年度的完整數字</summary><div class="rf-2">${rfRevTable()}${rfYearTable()}</div></details></section>`;}
/*lazy:end*/
