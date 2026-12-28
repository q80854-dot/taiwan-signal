/* 2026-12-28 市場總覽「籌碼走勢」：外資期貨淨部位、P/C 未平倉比、上市融資餘額，三張圖共用同一條日期軸。
   只畫站內真的有的日子；中間缺的交易日留空，不連線也不補值。 */
function m6FlowRows(tx){const H=((tx||{}).history||[]).filter(x=>x&&x.d),M=((tx||{}).margin_history||[]).filter(x=>x&&x.d&&v5Num(x.v)!=null),by={};
  const at=d=>by[d]=by[d]||{d,f:null,p:null,m:null};
  H.forEach(x=>Object.assign(at(x.d),{f:v5Num(x.foreign),p:v5Num(x.pcr),fs:x.src}));
  M.forEach(x=>Object.assign(at(x.d),{m:v5Num(x.v),ms:x.src}));
  const D=Object.keys(by).sort(),miss=(tx||{}).history_missing;if(D.length)(miss||[]).forEach(d=>{if(d>D[0]&&d<D[D.length-1])at(d);});
  return Object.values(by).sort((a,b)=>a.d<b.d?-1:1).slice(-40);}
function m6Flow(tx){const R=m6FlowRows(tx),n=k=>R.filter(r=>r[k]!=null).length,G=[];if(!tx||R.length<5)return '';
  const C='var(--acc)',src=s=>s?`<small>${s==='finmind'?'FinMind 轉載':'來源未記錄'}</small>`:'';
  if(n('f')>=5)G.push({h:170,cap:'外資期貨淨部位（口，等效大台）',bars:[{v:R.map(r=>r.f),c:v=>v>0?'var(--chart-up)':'var(--chart-down)'}],zero:true});
  if(n('p')>=5)G.push({h:120,cap:'P/C 未平倉比（%）',lines:[{v:R.map(r=>r.p),c:C}]});
  if(n('m')>=5)G.push({h:120,cap:'上市融資餘額（億元）',lines:[{v:R.map(r=>r.m),c:'var(--ink)'}]});
  if(!G.length)return '';
  const rd=i=>{const r=R[i];return `<b>${v5E(ovWd(r.d))}</b>${n('f')>=5?`<span>外資期貨 <b class="${v5C(r.f)}">${v5S(r.f)}</b> 口${src(r.fs)}</span>`:''}${n('p')>=5?`<span>P/C 比 <b>${v5FP(r.p,1)}</b></span>`:''}${n('m')>=5?`<span>融資 <b>${r.m==null?'—':v5F(r.m,1)+' 億'}</b>${src(r.ms)}</span>`:''}`;};
  const gap=R.filter(r=>r.f==null&&r.p==null&&r.m==null).length,nt=['外資期貨淨部位為多單減空單，小台、微台折算成大台。P/C 未平倉比是賣權未平倉除以買權未平倉。'];
  if((tx||{}).history_missing==null)nt.push('這次無法確認交易日曆，缺少的日子可能沒有標出來。');else if(gap)nt.push(`其中 ${gap} 個交易日沒有存到資料，圖上留空。`);
  if(n('m')<5)nt.push((tx||{}).margin_history==null?'融資餘額走勢暫時讀不到。':`融資餘額的逐日紀錄累積中（目前 ${n('m')} 天），滿 5 天後畫出來。`);
  return v5Card('o-c12','籌碼走勢',`${v5E(x6Md(R[0].d))} 至 ${v5E(x6Md(R[R.length-1].d))}，${R.length} 個交易日。期交所${n('m')>=5?'、證交所':''}`,
    rmSlot({cls:'m6-fl',n:R.length,xl:i=>x6Md(R[i].d),rd,aria:'外資期貨淨部位、P/C 未平倉比與融資餘額走勢',P:G})+nt.map(x=>`<div class="o-lbl">${x}</div>`).join(''),'',' id="mo-flow"');}
