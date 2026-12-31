/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-31 站內打開下單台（站主）：先確認後台登入與開通設定，齊全才在同一個分頁打開；缺哪一步就直接說，不會只看到 Not Found。
// 下單台是獨立的一頁，不嵌在這裡：嵌入會讓這一頁的程式碰得到它。
let _dkBusy=false;
async function deskOpen(ev){
  if(ev&&ev.preventDefault)ev.preventDefault();
  if(_dkBusy)return;_dkBusy=true;
  const wait=setTimeout(()=>tsSheet('正在打開下單台','<p>正在確認後台登入與開通設定。</p>'),400);   /* 首頁還在載入時可能要等幾秒，不讓人以為沒按到 */
  try{
    if(typeof closeSide==='function')closeSide();
    let d=null,r=null;
    if(await adSettleLogout()){try{r=await fetch('/api/admin/trading/ready',{cache:'no-store'});d=r.ok?await r.json():null;}catch(e){}}
    clearTimeout(wait);
    if(!r||r.status===401||r.status===403){tsSheetClose();if(!(await adGuard(()=>deskOpen())))return;}
    if(d&&d.ok){location.href='/trading';return;}
    if(!d){tsSheet('下單台暫時無法確認','<p>沒有收到伺服器的回應，請稍後再試。</p>',{ok:['再試一次','tsSheetClose();deskOpen()']});return;}
    tsSheet('下單台還沒開通',`<p>下面標「還沒」的完成後就能打開。</p><dl>${(d.steps||[]).map(x=>`<dt>${tsE(x.name)}：${x.ok?'完成':'還沒'}</dt><dd>${tsE(x.ok?'':x.how)}</dd>`).join('')}</dl>`);
  }finally{clearTimeout(wait);_dkBusy=false;}
}
/*owner-only:end*/
