/* 2026-12-27：大戶持股每週變化。資料是集保每週公布的股權分散表；中間缺週就照實寫比較的是哪一天，不內插 */
const v5Wd=d=>{d=String(d||'');return d.length===8?d.slice(4,6)+'/'+d.slice(6):'—';};
const v5Pp=v=>v==null?'—':(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(2);
function v5Weeks(w){
  w=(Array.isArray(w)?w:[]).filter(x=>x&&x.date);if(w.filter(x=>x.big!=null).length<2)return '';   /* 某週缺值就顯示「—」，不拿別週頂替 */
  const L=w[w.length-1],P=w[w.length-2],F=w[0],dif=(a,b,k)=>a[k]==null||b[k]==null?null:Math.round((a[k]-b[k])*100)/100;
  const st=(t,v,u)=>`<div class="o-stat">${t}<b class="${v5C(v)}">${u==='p'?v5S(v):v5Pp(v)}</b></div>`;
  const rows=w.slice().reverse().map((x,i,a)=>{const p=a[i+1];return `<tr><td class="o-mono">${v5Wd(x.date)}</td><td>${v5FP(x.big,2)}</td><td class="${p?v5C(dif(x,p,'big')):''}">${p?v5Pp(dif(x,p,'big')):'—'}</td><td>${v5FP(x.k1000,2)}</td><td>${v5F(x.holders,0)}</td></tr>`;}).join('');
  return `<div><div class="o-lbl" style="margin-bottom:8px">大戶持股變化（百分點）</div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px">${st('400 張以上<br>較 '+v5Wd(P.date),dif(L,P,'big'))}${w.length>2?st('400 張以上<br>較 '+v5Wd(F.date),dif(L,F,'big')):st('千張以上<br>較 '+v5Wd(P.date),dif(L,P,'k1000'))}${st('股東人數<br>較 '+v5Wd(P.date),dif(L,P,'holders'),'p')}</div>
    <details class="r-more"><summary>看近 ${w.length} 週明細</summary><div style="overflow-x:auto"><table class="r-t"><thead><tr><th>資料日</th><th>400 張以上</th><th>增減</th><th>千張以上</th><th>股東人數</th></tr></thead><tbody>${rows}</tbody></table></div></details></div>`;
}
