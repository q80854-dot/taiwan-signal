/*lazy:start stk*/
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
/*lazy:end*/
