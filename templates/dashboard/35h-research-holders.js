/*lazy:start stk*/
/* 2026-12-27：大戶持股每週變化。資料是集保每週公布的股權分散表；中間缺週就照實寫比較的是哪一天，不內插 */
const v5Wd=d=>{d=String(d||'');return d.length===8?d.slice(4,6)+'/'+d.slice(6):'—';};
const v5Pp=v=>v==null?'—':(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(2);
/* 每週一格；中間缺週就補空格（線在那裡斷開）。收盤價取該週資料日當天或之前 7 天內最近一個交易日 */
function v5WkSlots(w,cl){const T=d=>Date.UTC(+d.slice(0,4),+d.slice(4,6)-1,+d.slice(6)),K=cl?[...cl.keys()].sort():[],out=[];
  w.forEach((x,i)=>{const d=String(x.date),g=i?Math.round((T(d)-T(String(w[i-1].date)))/6048e5)-1:0;for(let k=0;k<g;k++)out.push({miss:1});
    const iso=d.slice(0,4)+'-'+d.slice(4,6)+'-'+d.slice(6),b=K.filter(q=>q<=iso).pop();out.push(Object.assign({px:b&&T(d)-Date.parse(b)<6048e5?cl.get(b):null},x));});return out;}
function v5WkChart(w,cl){const S=v5WkSlots(w,cl),P=S.map(x=>x.px??null),has=P.filter(v=>v!=null).length>1,k=S.some(x=>v5Num(x.k1000)!=null),cs=['var(--acc)','var(--kl-c5)'],L=w[w.length-1];
  return rmLine({n:S.length,xl:i=>S[i].miss?'缺':v5Wd(S[i].date),lines:[{v:S.map(x=>v5Num(x.big)),c:cs[0]},...(k?[{v:S.map(x=>v5Num(x.k1000)),c:cs[1],dash:'5 4'}]:[])],
    rd:i=>{const x=S[i];return x.miss?'<span>這一週沒有資料</span>':`<b>${v5Wd(x.date)}</b>${rmKey(cs[0],`400 張以上 <b>${v5FP(x.big,2)}</b>`,1)}${k?rmKey(cs[1],`千張以上 <b>${v5FP(x.k1000,2)}</b>`,1):''}${x.px!=null?`<span>收盤 <b>${v5F(x.px)}</b></span>`:''}`;},
    aria:`近 ${w.length} 週大戶持股比率，最新 ${v5Wd(L.date)} 400 張以上 ${v5FP(L.big,2)}`},130,has?{h:50,lines:[{v:P,c:'var(--t3)',area:'var(--s2)'}]}:null)
    +`<div class="o-lbl" style="margin-top:6px">比率依區間高低縮放，不是從 0 起算${S.some(x=>x.miss)?'；缺資料的週線條斷開':''}${has?'。下方是'+rsPxN():''}。</div>`;}
function v5Weeks(w,cl){
  w=(Array.isArray(w)?w:[]).filter(x=>x&&x.date);if(w.filter(x=>x.big!=null).length<2)return '';   /* 某週缺值就顯示「—」，不拿別週頂替 */
  const L=w[w.length-1],P=w[w.length-2],F=w[0],dif=(a,b,k)=>a[k]==null||b[k]==null?null:Math.round((a[k]-b[k])*100)/100;
  const st=(t,v,u)=>`<div class="o-stat">${t}<b class="${v5C(v)}">${u==='p'?v5S(v):v5Pp(v)}</b></div>`;
  const rows=w.slice().reverse().map((x,i,a)=>{const p=a[i+1];return `<tr><td class="o-mono">${v5Wd(x.date)}</td><td>${v5FP(x.big,2)}</td><td class="${p?v5C(dif(x,p,'big')):''}">${p?v5Pp(dif(x,p,'big')):'—'}</td><td>${v5FP(x.k1000,2)}</td><td>${v5F(x.holders,0)}</td></tr>`;}).join('');
  return `<div>${v5WkChart(w,cl)}<div class="o-lbl" style="margin:14px 0 8px">變化（比率為百分點，股東為人數）</div>
    <div class="o-inset" style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px">${st('400 張以上<br>較 '+v5Wd(P.date),dif(L,P,'big'))}${w.length>2?st('400 張以上<br>較 '+v5Wd(F.date),dif(L,F,'big')):st('千張以上<br>較 '+v5Wd(P.date),dif(L,P,'k1000'))}${st('股東人數<br>較 '+v5Wd(P.date),dif(L,P,'holders'),'p')}</div>
    <details class="r-more"><summary>看近 ${w.length} 週明細</summary><div style="overflow-x:auto"><table class="r-t"><thead><tr><th>資料日</th><th>400 張以上</th><th>增減</th><th>千張以上</th><th>股東人數</th></tr></thead><tbody>${rows}</tbody></table></div></details></div>`;
}
/*lazy:end*/
