/* 2026-12-27 未登入頁「圖表先給你試」：加權指數日 K（證交所官方日線，來自 /api/public/summary 的 index），可滑動、可用左右鍵逐根看。
   只畫實際拿到的日線：少於 5 根就說明暫時無法讀取，不畫示意圖；均線根數不夠的日子留空。漲跌顏色跟著同一區的配色按鈕換。 */
function lpChart(w){
  const box=w.querySelector('#lp-see-c'),rd=w.querySelector('#lp-see-r'),src=w.querySelector('#lp-see-d');
  if(!box||!rd)return ()=>{};
  let P=[],sel=-1,on={5:true,20:true},geo=null,lastW=0;
  const f=v=>Number(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
  const ma=n=>P.map((_,i)=>i<n-1?null:P.slice(i-n+1,i+1).reduce((a,x)=>a+x.c,0)/n);
  const wd=d=>'日一二三四五六'[new Date(d+'T00:00:00Z').getUTCDay()];
  function read(i){
    const x=P[i],p=P[i-1],ch=p?x.c-p.c:null,c=ch==null?'':ch>0?'up':ch<0?'down':'flat';
    const m=[5,20].filter(n=>on[n]).map(n=>{const v=ma(n)[i];return `<span class="lp-see-m m${n}">${n} 日均線 <b>${v==null?'—':f(v)}</b></span>`;}).join('');
    rd.innerHTML=`<div class="lp-see-dt num">${x.d.replace(/-/g,'/')}（${wd(x.d)}）</div>`
      +`<dl class="num"><div><dt>開盤</dt><dd>${f(x.o)}</dd></div><div><dt>最高</dt><dd>${f(x.h)}</dd></div><div><dt>最低</dt><dd>${f(x.l)}</dd></div><div><dt>收盤</dt><dd>${f(x.c)}</dd></div>`
      +`<div><dt>漲跌</dt><dd class="${c}">${ch==null?'—':`${ch>0?'▲':ch<0?'▼':''} ${f(Math.abs(ch))}（${ch>0?'+':ch<0?'−':''}${(Math.abs(ch)/p.c*100).toFixed(2)}%）`}</dd></div></dl>${m?`<p class="num">${m}</p>`:''}`;
  }
  function mark(i){
    sel=i;read(i);
    const g=box.querySelector('.lp-see-x');if(!g||!geo)return;
    const x=geo.x(i),y=geo.y(P[i].c);
    box.querySelectorAll('text[data-y]').forEach(e=>{e.style.visibility=Math.abs(+e.dataset.y-y)<19?'hidden':'';});   /* 價格標籤蓋到刻度時先收起刻度 */
    g.innerHTML=`<path d="M${x} ${geo.t}V${geo.b}M${geo.l} ${y}H${geo.r}" stroke="#53667c" stroke-width="1" stroke-dasharray="3 3" fill="none"/><rect x="${geo.r+1}" y="${y-10}" width="${geo.ax-1}" height="20" fill="#0e1214"/><text x="${geo.r+geo.ax/2}" y="${y+4.5}" text-anchor="middle" fill="#fff">${Math.round(P[i].c).toLocaleString('en-US')}</text>`;
  }
  function draw(){
    if(P.length<5)return;
    const W=Math.max(280,Math.round(box.clientWidth)),H=W<520?260:400,ax=54,l=2,r=W-ax,t=10,b=H-26;lastW=W;
    let lo=Math.min(...P.map(x=>x.l)),hi=Math.max(...P.map(x=>x.h));const pad=(hi-lo)*.05||1;lo-=pad;hi+=pad;
    const st=(r-l)/P.length,x=i=>+(l+st*(i+.5)).toFixed(1),y=v=>+(t+(b-t)*(1-(v-lo)/(hi-lo))).toFixed(1),bw=Math.max(3,Math.min(13,st*.62));
    geo={x,y,l,r,t,b,ax,st};
    const raw=(hi-lo)/4,e=Math.pow(10,Math.floor(Math.log10(raw))),stp=[1,2,2.5,5,10].map(k=>k*e).find(k=>k>=raw)||raw;
    let grid='',body='';
    for(let v=Math.ceil(lo/stp)*stp;v<hi;v+=stp)grid+=`<path d="M${l} ${y(v)}H${r}" stroke="#e8ebed"/><text data-y="${y(v)}" x="${r+ax/2}" y="${y(v)+4.5}" text-anchor="middle">${Math.round(v).toLocaleString('en-US')}</text>`;
    const every=Math.max(1,Math.ceil(58/st));
    P.forEach((k,i)=>{
      if((P.length-1-i)%every===0&&x(i)>18&&x(i)<r-6)grid+=`<text x="${x(i)}" y="${H-7}" text-anchor="middle">${+k.d.slice(5,7)}/${+k.d.slice(8)}</text>`;
      const c=kUp(k.o,k.c,i?P[i-1].c:null)?'var(--up)':'var(--down)',a=y(Math.max(k.o,k.c)),h=Math.max(1.4,y(Math.min(k.o,k.c))-a);
      body+=`<path d="M${x(i)} ${y(k.h)}V${y(k.l)}" style="stroke:${c}" stroke-width="1.2"/><rect x="${(x(i)-bw/2).toFixed(1)}" y="${a}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" style="fill:${c}"/>`;});
    const line=(n,c)=>{if(!on[n])return '';let d='';ma(n).forEach((v,i)=>{if(v!=null)d+=(d?'L':'M')+x(i)+' '+y(v);});return d?`<path d="${d}" fill="none" stroke="${c}" stroke-width="1.8" stroke-linejoin="round"/>`:'';};
    box.innerHTML=`<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="加權指數日 K，${P[0].d} 到 ${P[P.length-1].d} 共 ${P.length} 個交易日，區間最高 ${f(Math.max(...P.map(k=>k.h)))}，最低 ${f(Math.min(...P.map(k=>k.l)))}">${grid}${body}${line(5,'#b7820e')}${line(20,'#1c6fa8')}<g class="lp-see-x"></g></svg>`;
    mark(sel<0||sel>=P.length?P.length-1:sel);
  }
  const at=e=>{if(!geo||!P.length)return;const q=box.getBoundingClientRect();mark(Math.max(0,Math.min(P.length-1,Math.floor((e.clientX-q.left-geo.l)/geo.st))));};
  box.addEventListener('pointermove',at);box.addEventListener('pointerdown',at);
  box.addEventListener('keydown',e=>{if(!P.length)return;const k={ArrowLeft:sel-1,ArrowRight:sel+1,Home:0,End:P.length-1}[e.key];
    if(k==null)return;e.preventDefault();mark(Math.max(0,Math.min(P.length-1,k)));});
  w.querySelectorAll('#lp-see [data-ma]').forEach(b=>b.addEventListener('click',()=>{const n=+b.dataset.ma;on[n]=!on[n];b.setAttribute('aria-pressed',String(on[n]));draw();}));
  const rs=()=>{if(!w.isConnected){window.removeEventListener('resize',rs);return;}if(Math.round(box.clientWidth)!==lastW)draw();};
  window.addEventListener('resize',rs);
  return s=>{
    const n=v=>typeof v==='number'&&isFinite(v)&&v>0,k=(s&&Array.isArray(s.index)?s.index:[]).filter(x=>x&&/^\d{4}-\d{2}-\d{2}$/.test(String(x.d))&&n(x.o)&&n(x.h)&&n(x.l)&&n(x.c));
    if(k.length<5){if(!P.length){box.innerHTML='<p class="lp-see-e">加權指數日線暫時無法讀取，稍後會自動再試。</p>';rd.innerHTML='';}return;}
    const keep=sel>=0&&P[sel]&&sel<P.length-1?P[sel].d:null;P=k;sel=keep?P.findIndex(x=>x.d===keep):-1;
    if(src)src.textContent=`資料到 ${k[k.length-1].d.replace(/-/g,'/')}，來源：臺灣證券交易所${s.index_stale?'（目前無法讀取更新的，這是上一次取得的）':''}`;
    draw();
  };
}
