/*lazy:start stk*/
/* 2026-12-27 同畫面多圖（比較頁）：每檔一張小 K 線，共用週期與十字線日期；只選一檔時，同一檔的日、週、月一起看。
   資料就是比較頁已經讀到的那一份，不另外發請求；沒有的期間留空，不補值。 */
const MC_PER={d:['日 K',80],w:['週 K',60],m:['月 K',48]};
const _mc={per:'d',d:null};
function mcCells(C){return C.length===1?['d','w','m'].map(p=>({c:C[0],p})):C.map(c=>({c,p:_mc.per}));}
/* 價格口徑照實際拿到的資料寫；還未取得就不寫 */
function mcAdj(C){const a=[...new Set(C.map(c=>_cp.s[c]).filter(s=>s&&s.st==='ok').map(s=>s.raw?'未還原價':'還原價'))];return a.length>1?'部分為未還原價':a[0]||'日 K 資料';}
function mcHtml(C){const one=C.length===1;
  return `<section class="o-card" id="mc"><div class="o-ch"><div><h2>${one?'日、週、月一起看':'K 線並排'}</h2><span class="o-mt">${mcAdj(C)}；移到任一張圖，其他圖會標出同一天</span></div>${one?'':`<div class="o-tabs" role="group" aria-label="K 線週期">${Object.entries(MC_PER).map(([k,v])=>`<button type="button" class="tab${k===_mc.per?' on':''}" aria-pressed="${k===_mc.per}" onclick="mcPer('${k}')">${v[0]}</button>`).join('')}</div>`}</div>
    <div class="o-cb"><div class="mc-g${one?' mc-3':''}">${mcCells(C).map((x,i)=>`<div class="mc-c"><div class="mc-h"><b>${one?MC_PER[x.p][0]:v5E(cpNm(x.c)||x.c)}</b>${one?'':` <small>${v5E(x.c)}</small>`}<span id="mc-r${i}"></span></div><div id="mc-s${i}"></div></div>`).join('')}</div></div></section>`;}
function mcPer(p){_mc.per=p;_mc.d=null;cpBody();const b=document.querySelector('#mc .tab.on');if(b)b.focus();}
/* 十字線日期 → 同一天（日 K）或同一週、同一月的那一根；那段期間沒有交易（停牌、還沒上市）就是沒有，不套用下一根 */
function mcKey(p,d){if(p==='d')return d;if(p==='m')return d.slice(0,7);const t=new Date(d+'T00:00:00Z');return new Date(t.getTime()-(t.getUTCDay()+6)%7*864e5).toISOString().slice(0,10);}
function mcAt(b,d,p){const k=mcKey(p,d);return b.findIndex(x=>mcKey(p,x.d)===k);}
function mcDraw(C){const L=mcCells(C).map((x,i)=>({x,i,el:document.getElementById('mc-s'+i),rd:document.getElementById('mc-r'+i)})).filter(o=>o.el);
  L.forEach(o=>{const s=_cp.s[o.x.c]||{st:'load'};if(s.st!=='ok'){o.el.innerHTML=`<p class="cp-none">${s.st==='err'?'暫時無法讀取這一檔':'讀取中…'}</p>`;return;}
    const all=v5Bars(o.x.p,s.d),W=Math.max(240,o.el.clientWidth||320),n=Math.min(all.length,Math.round(MC_PER[o.x.p][1]*(W<360?.75:1)));if(n<2){o.el.innerHTML='<p class="cp-none">這個週期的資料不足，無法顯示。</p>';return;}
    const ma=v5Sma(all.map(x=>x.c),20),k0=all.length-n,b=all.slice(k0).map((x,i)=>({...x,m:ma[k0+i],pc:k0+i?all[k0+i-1].c:null}));
    const H=220,T=8,VH=34,B=20,R=50,hi=Math.max(...b.map(x=>Math.max(x.h,x.m||0))),lo=Math.min(...b.map(x=>Math.min(x.l,x.m||Infinity))),pd=(hi-lo||hi*.02)*.05,h1=hi+pd,l1=lo-pd,PB=H-B-VH-6;
    const st=(W-R)/n,X=i=>st*(i+.5),Y=v=>T+(h1-v)/(h1-l1)*(PB-T),mv=Math.max(1,...b.map(x=>x.v||0)),w=Math.max(1,Math.min(9,st*.66)),dg=hi<100?1:0,tk=v5Ticks(l1,h1,4).filter(v=>v>l1&&v<h1);
    const col=x=>kUp(x.o,x.c,x.pc)?'var(--up)':'var(--down)',fd=d=>o.x.p==='d'?d.slice(5).replace('-','/'):d.slice(0,7).replace('-','/');
    const q=b[n-1],aria=`${cpNm(o.x.c)||o.x.c} ${MC_PER[o.x.p][0]}，${b[0].d} 到 ${q.d}，最新收盤 ${v5F(q.c)}`;
    o.el.innerHTML=`<svg class="mc-v" viewBox="0 0 ${W} ${H}" width="100%" height="${H}" tabindex="0" role="img" aria-label="${v5E(aria)}。可用左右鍵逐根查看" style="touch-action:pan-y">
      ${tk.map(v=>`<line x1="0" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${W-R+5}" y="${Y(v)+4}" class="cp-ax">${v5F(v,dg)}</text>`).join('')}
      ${b.map((x,i)=>{const c=col(x),t=Y(Math.max(x.o,x.c)),e=Y(Math.min(x.o,x.c)),vh=x.v==null?0:x.v/mv*VH;return `<path d="M${X(i).toFixed(1)} ${Y(x.h).toFixed(1)}V${Y(x.l).toFixed(1)}" stroke="${c}"/><rect x="${(X(i)-w/2).toFixed(1)}" y="${t.toFixed(1)}" width="${w.toFixed(1)}" height="${Math.max(1,e-t).toFixed(1)}" fill="${c}"/>${vh?`<rect x="${(X(i)-w/2).toFixed(1)}" y="${(H-B-vh).toFixed(1)}" width="${w.toFixed(1)}" height="${vh.toFixed(1)}" fill="${c}" opacity=".32"/>`:''}`;}).join('')}
      <path d="${b.map((x,i)=>x.m==null?'':(i&&b[i-1].m!=null?'L':'M')+X(i).toFixed(1)+' '+Y(x.m).toFixed(1)).join('')}" fill="none" stroke="var(--kl-c1)" stroke-width="1.5"/>
      ${[0,Math.floor((n-1)/2),n-1].map((i,k)=>`<text x="${k===2?W-R:k?X(i):0}" y="${H-5}" class="cp-ax" text-anchor="${['start','middle','end'][k]}">${fd(b[i].d)}</text>`).join('')}<g class="mc-x"></g></svg>`;
    Object.assign(o,{b,X,Y,st,W,R,H,B,T,n,sv:o.el.firstElementChild});});
  const D=L.filter(o=>o.b),show=()=>D.forEach(o=>{const j=_mc.d==null?o.n-1:mcAt(o.b,_mc.d,o.x.p),x=o.b[j],g=o.sv.querySelector('.mc-x');
    if(!x){g.innerHTML='';o.rd.textContent='這一天沒有資料';return;}
    const p=x.pc?(x.c/x.pc-1)*100:null;o.rd.innerHTML=`${x.d.replace(/-/g,'/')}　${v5F(x.c)}　<b class="${v5C(p)}">${v5SP(p,2)}</b>`;
    o.rd.title=`開 ${v5F(x.o)}　高 ${v5F(x.h)}　低 ${v5F(x.l)}　收 ${v5F(x.c)}　20 期均線 ${v5F(x.m)}`;
    g.innerHTML=_mc.d==null?'':`<line x1="${o.X(j)}" x2="${o.X(j)}" y1="${o.T}" y2="${o.H-o.B}" stroke="var(--t2)" stroke-dasharray="3 3"/><circle cx="${o.X(j)}" cy="${o.Y(x.c)}" r="3.5" fill="var(--ink)" stroke="var(--s1)" stroke-width="1.5"/>`;});
  D.forEach(o=>{const at=e=>{const r=o.sv.getBoundingClientRect(),j=Math.max(0,Math.min(o.n-1,Math.floor((e.clientX-r.left)/r.width*o.W/o.st)));_mc.d=o.b[j].d;show();};
    o.sv.onpointermove=at;o.sv.onpointerdown=at;o.sv.onpointerleave=e=>{if(e.pointerType==='mouse'){_mc.d=null;show();}};
    o.sv.onkeydown=e=>{const k={ArrowLeft:-1,ArrowRight:1}[e.key];if(!k){if(e.key==='Escape'&&_mc.d!=null){_mc.d=null;show();}return;}e.preventDefault();const j=_mc.d==null?o.n-1:mcAt(o.b,_mc.d,o.x.p);_mc.d=o.b[Math.max(0,Math.min(o.n-1,(j<0?o.n-1:j)+k))].d;show();};
    o.sv.onblur=()=>{if(_mc.d!=null){_mc.d=null;show();}};});
  show();}
/*lazy:end*/
