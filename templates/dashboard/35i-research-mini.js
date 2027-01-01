/* 2026-12-27 個股研究共用小圖：柱、正負堆疊、折線、位置條、拆解圖。自己畫 SVG，寬度取容器實際寬度（文字不拉伸）。
   缺值留空、不連線、不當 0；上方一行直接寫最新一期的數字與日期，點／滑／左右鍵可以看其他期。 */
let _rmQ=[],_rmRO=null,_rmEl=new Set();
const rmReset=()=>{_rmQ=[];};
/* o={n 期數, xl:i=>橫軸短標籤, rd:i=>讀值列內容, aria 說明, P:[{h 高, bars:[{v:[],c}], stack, lines:[{v:[],c,area,dash}], fy 刻度文字, zero 是否含 0}]} */
function rmSlot(o){const h=o.P.reduce((a,p)=>a+p.h,0)+(o.P.length-1)*RM_GAP+RM_X;
  return `<div class="rm${o.cls?' '+o.cls:''}" data-rm="${_rmQ.push(o)-1}"><div class="rm-rd" aria-live="polite">${o.rd(o.n-1)}</div><div class="rm-pl" style="height:${h}px" tabindex="0" role="group" aria-label="${v5E(o.aria)}。按左右鍵看每一期"></div></div>`;}
const RM_GAP=10,RM_X=20;
const rmBars=(o,h)=>rmSlot(Object.assign({P:[{h:h||130,bars:o.bars,fy:o.fy,zero:true}]},o));
const rmStack=(o,h,line)=>rmSlot(Object.assign({P:[...(line?[line]:[]),{h:h||150,bars:o.bars,stack:true,fy:o.fy,zero:true}]},o));
const rmLine=(o,h,sub)=>rmSlot(Object.assign({P:[{h:h||120,lines:o.lines,fy:o.fy},...(sub?[sub]:[])]},o));
function rmMount(root,keep){   /* keep：別頁的圖還掛著，不中斷它們的尺寸監看 */
  if(_rmRO){if(!keep)_rmRO.disconnect();}
  else if(window.ResizeObserver)_rmRO=new ResizeObserver(es=>es.forEach(e=>{const h=e.target,w=h.clientWidth;if(w&&h._w!==w)rmPaint(h);}));
  _rmEl.forEach(h=>{if(!h.isConnected){if(_rmRO)_rmRO.unobserve(h);_rmEl.delete(h);}});   /* 重繪後換掉的舊圖不再監看 */
  root.querySelectorAll('.rm').forEach(h=>{const q=+h.dataset.rm,o=h._o||_rmQ[q],pl=h.querySelector('.rm-pl');if(!o)return;if(!h._o)_rmQ[q]=null;h._o=o;h._i=null;rmPaint(h);_rmEl.add(h);if(_rmRO)_rmRO.observe(h);
    const at=e=>{const r=pl.getBoundingClientRect();rmPick(h,Math.floor((e.clientX-r.left-h._g)/((r.width-h._g)/o.n)));};
    pl.onpointerdown=at;pl.onpointermove=e=>{if(e.pointerType==='mouse')at(e);};
    pl.onpointerleave=e=>{if(e.pointerType==='mouse')rmPick(h,null);};pl.onblur=()=>rmPick(h,null);
    pl.onkeydown=e=>{const c=h._i==null?o.n-1:h._i,k={ArrowLeft:c-1,ArrowRight:c+1,Home:0,End:o.n-1}[e.key];if(k==null)return;e.preventDefault();e.stopPropagation();rmPick(h,k);};});
  while(_rmQ.length&&!_rmQ[_rmQ.length-1])_rmQ.pop();   /* 設定已交給各張圖，不留在共用清單 */
}
/* 跨零軸時上下至少各要有一個刻度，不然讀不出大小 */
function rmTicks(r,n){let t=v5Ticks(r[0],r[1],n);for(let k=n+1;k<9&&(t.length<2||r[0]<0&&r[1]>0&&t.length<3);k++)t=v5Ticks(r[0],r[1],k);return t;}
function rmRange(p,n){let lo=p.zero?0:Infinity,hi=p.zero?0:-Infinity;const add=v=>{if(v==null)return;lo=Math.min(lo,v);hi=Math.max(hi,v);};
  for(let i=0;i<n;i++){const vs=(p.bars||[]).map(b=>v5Num(b.v[i])).filter(v=>v!=null);
    if(p.stack){add(vs.filter(v=>v>0).reduce((a,v)=>a+v,0));add(vs.filter(v=>v<0).reduce((a,v)=>a+v,0));}else vs.forEach(add);
    (p.lines||[]).forEach(l=>add(v5Num(l.v[i])));}
  if(lo===Infinity)return null;const pad=(hi-lo||Math.abs(hi)||1)*.06;
  return p.zero?[lo<0?lo-pad:0,hi>0?hi+pad:lo<0?0:1]:[lo-pad,hi+pad];}
function rmPaint(h){
  const o=h._o,pl=h.querySelector('.rm-pl'),W=pl.clientWidth,n=o.n;if(!W)return;h._w=h.clientWidth;
  const Q=o.P.map(p=>{const r=rmRange(p,n)||[0,1],t=rmTicks(r,p.h<90?2:p.h<140?3:4),f=p.fy||v5TkF(t);return {p,r,t,L:t.map(f)};});
  const g=h._g=Math.ceil(Math.max(24,...Q.flatMap(q=>q.L).map(s=>[...s].reduce((a,c)=>a+(c.charCodeAt(0)>255?11.5:6.8),0)))+8),sw=(W-g)/n,X=i=>g+(i+.5)*sw;
  let y0=0,s='';h._dot=[];
  Q.forEach(({p,r,t,L})=>{const hd=p.cap?20:0,T=y0+hd,ph=p.h-hd,Y=v=>T+(r[1]-v)/(r[1]-r[0])*ph;   /* 有小標的圖留 20px 給小標，不壓到柱子 */
    t.forEach((v,k)=>{const y=Y(v);if(v!==0&&y<T+5||y>T+ph+1)return;s+=`<line x1="${g}" x2="${W}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" class="${v===0?'rm-z':'rm-g'}"/><text x="${g-6}" y="${(y+4).toFixed(1)}" text-anchor="end" class="rm-ax">${v5E(L[k])}</text>`;});
    if(p.cap)s+=`<text x="${g}" y="${y0+11}" class="rm-ax rm-cp">${v5E(p.cap)}</text>`;
    const B=p.bars||[],m=p.stack?1:Math.max(1,B.length),bw=Math.max(1.5,Math.min(p.stack?22:26,(sw*.74-(m-1)*2)/m));
    for(let i=0;i<n;i++){let up=0,dn=0;B.forEach((b,k)=>{const v=v5Num(b.v[i]);if(v==null||v===0)return;
      const a=p.stack?(v>0?up:dn):0,z=a+v,x=p.stack?X(i)-bw/2:X(i)-(m*bw+(m-1)*2)/2+k*(bw+2);if(p.stack){if(v>0)up=z;else dn=z;}
      const ya=Y(Math.max(a,z)),yb=Y(Math.min(a,z)),hh=yb-ya;   /* 柱長＝數值，不加最小高度、不為了留縫減掉 1px */
      s+=`<rect x="${x.toFixed(1)}" y="${ya.toFixed(1)}" width="${bw.toFixed(1)}" height="${hh.toFixed(2)}" rx="${bw>6?1.5:0}" fill="${typeof b.c==='function'?b.c(v,i):b.c}"${o.peer?` data-i="${i}"`:''}/>`;});}
    (p.lines||[]).forEach(l=>{const vs=l.v.map(v5Num);let d='',seg=[];const flush=()=>{if(!seg.length)return;
        d+=seg.map((q,j)=>(j?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1)).join('');if(seg.length===1)d+='l.01 0';
        if(l.area&&seg.length>1)s+=`<path d="${seg.map((q,j)=>(j?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1)).join('')}L${seg[seg.length-1][0].toFixed(1)} ${T+ph}L${seg[0][0].toFixed(1)} ${T+ph}Z" fill="${l.area}"/>`;seg=[];};
      /* join：來源休市、本來就沒有數字的日子（最多連續 l.join 天）直接連到下一個真實的點；其他缺的斷開，等補抓 */
      let nul=0;vs.forEach((v,i)=>{if(v==null){nul++;return;}if(nul>(l.join||0))flush();nul=0;if(l.step&&seg.length)seg.push([X(i),seg[seg.length-1][1]]);seg.push([X(i),Y(v)]);});flush();   /* step：只在會議才調整的利率，兩次調整之間是水平線 */
      s+=`<path d="${d}" fill="none" stroke="${l.c}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"${l.dash?` stroke-dasharray="${l.dash}"`:''}/>`;
      h._dot.push(i=>vs[i]==null?'':`<circle cx="${X(i).toFixed(1)}" cy="${Y(vs[i]).toFixed(1)}" r="4" fill="${l.c}" stroke="var(--s1)" stroke-width="2"/>`);});
    y0+=p.h+RM_GAP;});
  /* 橫軸標籤由最新一期往回等距取，頭尾貼齊圖框不被切掉 */
  const H=y0-RM_GAP;if(o.yr){let ml='';   /* 最新一期和年份太近會疊字：年份併進最後一格 */
    for(let i=0;i<n-1;i++)if(o.yr(i)&&W-(X(i)-sw/2)<72)ml=o.xl(i)+'/';
    for(let i=0;i<n;i++)if(i<n-1&&o.yr(i)&&W-(X(i)-sw/2)<72)continue;else if(o.yr(i)||i===n-1||i===0&&!o.yr(Math.min(n-1,1))&&!o.yr(Math.min(n-1,2)))s+=`<text x="${(i===n-1?W:X(i)-sw/2).toFixed(1)}" y="${H+15}" text-anchor="${i===n-1?'end':'start'}" class="rm-ax">${v5E(i===n-1&&ml?ml+o.xl(i).replace(' 月',''):o.xl(i))}</text>`;}
  const step=Math.max(1,Math.ceil(n/Math.max(2,Math.floor((W-g)/58))));
  if(!o.yr)for(let i=n-1;i>=0;i-=step){const e=sw<44;s+=`<text x="${(e&&i===0?g:e&&i===n-1?W:X(i)).toFixed(1)}" y="${H+15}" text-anchor="${e&&i===0?'start':e&&i===n-1?'end':'middle'}" class="rm-ax">${v5E(o.xl(i))}</text>`;}
  pl.innerHTML=`<svg width="${W}" height="${H+RM_X}" viewBox="0 0 ${W} ${H+RM_X}" aria-hidden="true"><g class="rm-x"></g>${s}<g class="rm-d"></g></svg>`;
  h._X=X;h._H=H;h._sw=sw;if(h._i!=null)rmPick(h,h._i);
}
function rmPick(h,i){const o=h._o,sv=h.querySelector('svg');if(!o||!sv)return;const n=i==null?null:Math.max(0,Math.min(o.n-1,i));if(n===h._i&&n==null)return;h._i=n;
  h.querySelector('.rm-rd').innerHTML=o.rd(n==null?o.n-1:n);
  sv.querySelector('.rm-x').innerHTML=n==null?'':`<rect x="${(h._X(n)-Math.max(3,h._sw/2)).toFixed(1)}" y="0" width="${Math.max(6,h._sw).toFixed(1)}" height="${h._H}" class="rm-hi"/>`;
  if(o.peer){const P=n==null?[]:[n,...o.peer(n)];sv.classList.toggle('pk',n!=null);sv.querySelectorAll('rect[data-i]').forEach(r=>r.classList.toggle('on',P.includes(+r.dataset.i)));}
  sv.querySelector('.rm-d').innerHTML=n==null?'':h._dot.map(f=>f(n)).join('');}
const rmKey=(c,t,line)=>`<span class="rm-k"><i${line?' class="l"':''} style="background:${c}"></i>${t}</span>`;
/* 位置條：q=[最低,25%,中位,75%,95%,最高]，軸到 95% 為止（極端值會把其他人擠成一團），超出的放在邊界並標「>」 */
function rmStrip(q,cur,f){if(!Array.isArray(q)||q.length<6||[0,2,4,5].some(k=>v5Num(q[k])==null)||!(q[4]>q[0]))return '';
  const P=v=>Math.max(0,Math.min(100,(v-q[0])/(q[4]-q[0])*100)),c=v5Num(cur),ov=c!=null&&c>q[4],x=c==null?null:P(c);
  return `<div class="rm-st" role="img" aria-label="${v5E(`同業最低 ${f(q[0])}、中位 ${f(q[2])}、第 95 百分位 ${f(q[4])}${c==null?'':`；本檔 ${f(c)}`}`)}"><div class="rm-sb">${q[1]==null||q[3]==null?'':`<i style="left:${P(q[1]).toFixed(1)}%;width:${(P(q[3])-P(q[1])).toFixed(1)}%"></i>`}<u style="left:${P(q[2]).toFixed(1)}%"></u>${x==null?'':`<b style="left:${x.toFixed(1)}%"></b><em style="${x>70?`right:${(100-x).toFixed(1)}%`:x<30?`left:${x.toFixed(1)}%`:`left:${x.toFixed(1)}%;transform:translateX(-50%)`}">${ov?'&gt; ':''}本檔 ${f(c)}</em>`}</div>
    <div class="rm-sl${P(q[2])<28||P(q[2])>48?' two':''}"><span style="left:${P(q[2]).toFixed(1)}%;transform:translateX(${P(q[2])<12?0:P(q[2])>88?-100:-50}%)">中位 ${f(q[2])}</span><span>低 ${f(q[0])}</span><span>${ov||q[5]>q[4]?'第 95 百分位':'高'} ${f(q[4])}</span></div></div>`;}
/* 拆解圖（橫向）：rows=[{n 名稱, a 起點, b 終點, t 顯示金額, p 占比文字, k:'sum'|'cut'|'add'}] */
function rmFall(rows){const vs=rows.flatMap(r=>[r.a,r.b]),lo=Math.min(0,...vs),hi=Math.max(0,...vs),W=hi-lo||1,P=v=>(v-lo)/W*100;
  return `<div class="rm-f">${rows.map(r=>{const l=P(Math.min(r.a,r.b)),w=P(Math.max(r.a,r.b))-l;return `<div class="rm-fr ${r.k}"><span>${r.n}</span><div><u style="left:${P(0).toFixed(1)}%"></u><i style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%"></i></div><b>${r.t}</b><small>${r.p}</small></div>`;}).join('')}</div>`;}
