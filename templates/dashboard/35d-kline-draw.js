/*lazy:start stk*/
/* 2026-12-26 K 線第 2 階段：自己畫線（趨勢線、射線、水平線、垂直線、平行通道、矩形、斐波那契、文字、量尺）。
   資料格式和繪圖方式無關：每個圖形只存「日期＋價格」的錨點，日／週／月切換、縮放、對數座標都由畫面當下的座標換算。
   登入後存在自己的帳號（其他人看不到，站主也看不到）；沒有登入功能時只存在這台瀏覽器。
   還原價會因除權息整段重算：r 記下畫的當下、第一個錨點那天的收盤，之後對不上就提醒，不自動移動使用者畫的線。 */
const DR_T=[['tl','趨勢線',2,'M3 15 15 3'],['ray','射線',2,'M3 14 16 5M12.6 4.6 16 5 14.4 8'],['h','水平線',1,'M2 9H16'],['v','垂直線',1,'M9 2V16'],['ch','通道',3,'M2 11 12 3M6 16 16 8'],
  ['rect','矩形',2,'M3 5H15V13H3Z'],['fib','斐波那契',2,'M2 3H16M2 7.6H16M2 10.4H16M2 15H16'],['txt','文字',1,'M4 4H14M9 4V15'],['rul','量尺',2,'M2 12 12 2 16 6 6 16ZM6 8 8 10M9 5 11 7']];
const DR_N=Object.fromEntries(DR_T.map(t=>[t[0],t[2]])),DR_NM=Object.fromEntries(DR_T.map(t=>[t[0],t[1]])),DR_MAX=50,DR_FIB=[0,.236,.382,.5,.618,.786,1];
const DR={
  /* 日期 → 第幾根。週／月 K 的一根涵蓋一段日期（k＝起點、d＝最後一天）；比第一根早或比最後一根晚就回 -1，不硬湊 */
  idx(bars,d){const n=bars.length;if(!n||d<(bars[0].k||bars[0].d))return -1;let a=0,b=n-1;if(d>bars[b].d)return -1;while(a<b){const m=(a+b)>>1;if(bars[m].d<d)a=m+1;else b=m;}return a;},
  /* 吸附：離開高低收最近的那個價位，超過 tol 像素就不吸 */
  snap(bar,py,Y,tol){let best=null,bd=tol;[bar.h,bar.l,bar.c,bar.o].forEach(v=>{const q=Math.abs(Y(v)-py);if(q<bd){bd=q;best=v;}});return best;},
  rp(v){return +Math.max(.01,Math.min(9999999,v)).toFixed(v<10?3:2);},
  wrap(s,max){const out=[];let l='',w=0;for(const ch of s){const k=/[\u2e80-\uffff]/.test(ch)?12:6.8;if(w+k>max&&l){out.push(l);l='';w=0;}l+=ch;w+=k;}if(l)out.push(l);return out;},
  /* 圖形 → 線段 L[x1,y1,x2,y2,虛線]、底色 F（多邊形點）、文字 T[x,y,字,對齊]。P＝錨點像素座標；R＝主圖範圍 x0,x1,y0,y1、Y（價→y）、f（價格格式） */
  geo(it,P,R){const L=[],T=[];let F=null;const [a,b,c]=P,ext=(p,q)=>{const dx=q[0]-p[0],dy=q[1]-p[1];if(Math.abs(dx)<.01)return [q[0],dy<0?R.y0:R.y1];const x=dx>0?R.x1:R.x0;return (x-q[0])*dx<=0?q:[x,p[1]+dy*(x-p[0])/dx];};
    if(it.t==='tl'&&b)L.push([...a,...b]);
    else if(it.t==='ray'&&b)L.push([...a,...ext(a,b)]);
    else if(it.t==='h'){L.push([R.x0,a[1],R.x1,a[1]]);T.push([R.x0+4,a[1]-4,R.f(it.p[0][1]),'start']);}
    else if(it.t==='v'){L.push([a[0],R.y0,a[0],R.y1]);const e=a[0]>R.x1-70;T.push([a[0]+(e?-4:4),R.y0+10,it.p[0][0].slice(2).replace(/-/g,'/'),e?'end':'start']);}
    else if(it.t==='ch'&&b){L.push([...a,...b]);if(c){const s=Math.abs(b[0]-a[0])<.01?0:(b[1]-a[1])/(b[0]-a[0]),o=c[1]-(a[1]+s*(c[0]-a[0]));L.push([a[0],a[1]+o,b[0],b[1]+o],[a[0],a[1]+o/2,b[0],b[1]+o/2,1]);F=[a,b,[b[0],b[1]+o],[a[0],a[1]+o]];}}
    else if(it.t==='rect'&&b){F=[a,[b[0],a[1]],b,[a[0],b[1]]];F.forEach((p,i)=>L.push([...p,...F[(i+1)%4]]));}
    else if(it.t==='fib'&&b){const x=Math.min(a[0],b[0]),p0=it.p[0][1],p1=it.p[1][1];L.push([...a,...b,1]);DR_FIB.forEach(k=>{const v=p1+(p0-p1)*k,y=R.Y(v);L.push([x,y,R.x1,y]);T.push([R.x1-4,y-3,`${(k*100).toFixed(1).replace('.0','')}%　${R.f(v)}`,'end']);});}
    else if(it.t==='rul'&&b){L.push([a[0],a[1],b[0],a[1],1],[b[0],a[1],b[0],b[1]]);F=[a,[b[0],a[1]],b,[a[0],b[1]]];}
    else if(it.t==='txt'){const e=a[0]>(R.x0+R.x1)/2;DR.wrap(it.x||'',Math.min(220,(R.x1-R.x0)*.48)).forEach((s,i)=>T.push([a[0]+(e?-6:6),a[1]+4+i*16,s,e?'end':'start']));}
    return {L,T,F};},
  /* 量尺：價差、漲跌幅、幾根、幾個日曆天 */
  rul(p,bars){const [a,b]=p,i=DR.idx(bars,a[0]),j=DR.idx(bars,b[0]);return {dv:b[1]-a[1],pc:a[1]>0?(b[1]/a[1]-1)*100:null,n:i<0||j<0?null:Math.abs(j-i),days:Math.abs(Math.round((Date.parse(b[0])-Date.parse(a[0]))/864e5))};},
  /* 兩點工具不收沒有意義的第二點（同一點、沒有高度的矩形與斐波那契） */
  ok2(t,a,b){return t==='rect'?a[0]!==b[0]&&a[1]!==b[1]:t==='fib'?a[1]!==b[1]:t==='ch'?a[0]!==b[0]:a[0]!==b[0]||a[1]!==b[1];},
  /* 還原價遇除權息會整段重算：用「第一個錨點那天（畫在最新一根時是前一根，記在 rd）的收盤，現在÷畫的當下」把價位換算過來。
     只換算早於除權息的圖形（錨點都在畫的那天之前，比例相同）；不需要換算、或比例不合理時原樣回傳 */
  adj(it,c){const k=it.r>0&&c>0?c/it.r:1;if(Math.abs(k-1)<=.002||k<.02||k>50)return it;
    return Object.assign({},it,{p:it.p.map(a=>[a[0],Math.round(a[1]*k*1e4)/1e4]),r:c});},
  key(items){return JSON.stringify((items||[]).map(o=>[o.t,o.p,o.c,o.w,o.x||'',o.r||0,o.rd||'']));}
};
/* 畫面狀態：每檔股票一份內容（_drS[代號]），工具列狀態共用 */
var _dr={open:false,tool:null,tmp:[],cur:null,sel:-1,hid:false,mag:true,c:1,w:2,meas:null,ask:null},_drS={};
const drCol=c=>(KL_PAL[c]&&KL_PAL[c][0])||'var(--kl-c1)',drW=w=>[0,1.2,2,3][w]||2;
function drSt(){return _drS[(_v5.d||{}).code||'']||null;}
function drReset(){Object.assign(_dr,{tool:null,tmp:[],cur:null,sel:-1,meas:null,ask:null,drag:null});}
function v5DrClear(){Object.values(_drS).forEach(s=>clearTimeout(s.tm));_drS={};drReset();_dr.open=false;}
/* 讀取：無法讀取就不給編輯，免得把帳號裡原本的畫線蓋掉 */
function drLoad(code,force){let st=_drS[code];if(st&&!force)return st;
  st=_drS[code]={code,items:[],rev:0,st:'load',undo:[],redo:[],dirty:false,busy:false,err:'',conf:null,local:false};const g=_sessGen;
  const done=()=>{if(_drS[code]===st&&g===_sessGen&&(_v5.d||{}).code===code)v5DrDraw();};
  Promise.resolve(loadMe()).then(async me=>{
    if(!me||me._err)throw 0;
    if(!me.user){st.local=true;let a=[];try{a=JSON.parse(localStorage.getItem('tsDraw:'+code)||'[]');}catch(e){}st.items=Array.isArray(a)?a.filter(o=>o&&DR_N[o.t]===(o.p||[]).length):[];}
    else{const r=await fetch('/api/my/drawings?code='+encodeURIComponent(code),{cache:'no-store'});if(!r.ok)throw 0;const j=await r.json();st.items=j.items||[];st.rev=j.rev||0;}
    st.st='ok';}).catch(()=>{st.st='err';}).then(done);
  return st;}
/* 儲存：停手 0.8 秒後整份送出，帶版本號；另一台裝置先改過就停下來問，不互相覆蓋 */
function drSave(st){clearTimeout(st.tm);if(!st.dirty||st.busy||st.conf)return;
  if(st.local){try{localStorage.setItem('tsDraw:'+st.code,JSON.stringify(st.items));st.dirty=false;st.err='';}catch(e){st.err='這台瀏覽器不能儲存畫線';}v5DrBar();return;}
  st.busy=true;const sent=DR.key(st.items),g=_sessGen,end=()=>{if(st===drSt())v5DrBar();};
  fetch('/api/my/drawings',{method:'PUT',headers:TS_H,keepalive:true,body:JSON.stringify({code:st.code,rev:st.rev,items:st.items})}).then(async r=>{
    const j=await r.json().catch(()=>({}));st.busy=false;if(g!==_sessGen)return;
    if(r.ok||(r.status===409&&DR.key(j.items)===sent)){st.rev=j.rev;st.err='';if(DR.key(st.items)===sent)st.dirty=false;else drSave(st);}
    else if(r.status===409)st.conf={rev:j.rev,items:j.items||[]};
    else st.err=j.error||'畫線還沒存成功';
  }).catch(()=>{st.busy=false;st.err='畫線還沒存成功，請確認網路';}).then(end);}
document.addEventListener('visibilitychange',()=>{if(document.hidden)Object.values(_drS).forEach(drSave);});
function drChange(st,items){st.undo.push(st.items);if(st.undo.length>50)st.undo.shift();st.redo=[];drSet(st,items);}
function drSet(st,items){st.items=items;st.dirty=true;clearTimeout(st.tm);st.tm=setTimeout(()=>drSave(st),800);if(_dr.sel>=items.length)_dr.sel=-1;v5DrDraw();}
function v5DrUndo(k){const st=drSt();if(!st)return;if(!k&&_dr.tmp.length){_dr.tmp=[];_dr.cur=null;v5DrDraw();return;}const a=k?st.redo:st.undo,b=k?st.undo:st.redo;if(!a.length)return;b.push(st.items);_dr.sel=-1;drSet(st,a.pop());}
function v5DrResolve(mine){const st=drSt();if(!st||!st.conf)return;st.rev=st.conf.rev;if(mine){st.conf=null;st.dirty=true;drSave(st);}else{st.items=st.conf.items;st.conf=null;st.dirty=false;st.undo=[];st.redo=[];_dr.sel=-1;}v5DrDraw();}
/* 工具列操作 */
function v5DrOpen(){_dr.open=!_dr.open;drReset();v5Chart();if(_dr.open){const b=document.getElementById('v5-drbar');if(b&&(_v5._r||{}).W<600&&!_v5._fs)b.scrollIntoView({block:'start'});}}
function v5DrTool(t){const st=drSt();if(!st||st.st!=='ok')return;const same=_dr.tool===t;drReset();_dr.hid=false;if(!same){if(t!=='rul'&&st.items.length>=DR_MAX){toast(`每檔最多 ${DR_MAX} 個圖形，請先刪掉一些`);v5DrDraw();return;}_dr.tool=t;}v5DrDraw();}
function v5DrSty(k,v){const st=drSt();_dr[k]=v;if(!st||_dr.sel<0){v5DrDraw();return;}drChange(st,st.items.map((o,i)=>i===_dr.sel?Object.assign({},o,{[k]:v}):o));}
function v5DrDel(){const st=drSt(),i=_dr.sel;if(!st||i<0)return;_dr.sel=-1;drChange(st,st.items.filter((_,j)=>j!==i));}
function v5DrWipe(){const st=drSt();if(!st||!st.items.length)return;const n=st.items.length;drReset();drChange(st,[]);toast(`已清除 ${n} 個畫線，按「復原」可以找回`);}
function v5DrTog(k){_dr[k]=!_dr[k];if(k==='hid')drReset();v5DrDraw();}
function v5DrEsc(){if(_dr.ask||_dr.tmp.length){_dr.ask=null;_dr.tmp=[];_dr.cur=null;}else drReset();v5DrDraw();v5XHide();}
function v5DrTxt(){const st=drSt(),a=_dr.ask,e=document.getElementById('v5-drtx');if(!st||!a||!e)return;const x=e.value.trim().slice(0,80);if(!x){e.focus();return;}
  _dr.ask=null;if(a.i!=null)drChange(st,st.items.map((o,i)=>i===a.i?Object.assign({},o,{x}):o));else drAdd(st,Object.assign(a.it,{x}));}
function v5DrTxEd(){const st=drSt(),i=_dr.sel;if(!st||i<0||st.items[i].t!=='txt')return;_dr.ask={i,x:st.items[i].x};v5DrBar();}
function drAdd(st,it){drBase(it);
  _dr.tool=null;_dr.tmp=[];_dr.cur=null;_dr.sel=st.items.length;drChange(st,[...st.items,it]);}
/* 每日收盤對照（日期 → 收盤），同一份個股資料只建一次 */
function drDay(){if(_dr._d!==_v5.d){_dr._d=_v5.d;const m={};let l='',q='';klvFull('d').forEach(b=>{m[b.d]=b.c;q=l;l=b.d;});m._last=l;m._prev=q;_dr._m=m;}return _dr._m;}
/* 換算基準：第一個錨點那天的收盤。最新一根的收盤可能還會變，改用前一根的收盤，並記下日期 rd */
function drBase(it){const d=drDay(),a=it.p[0][0],k=a===d._last?d._prev:a;delete it.r;delete it.rd;if(k&&d[k]>0){it.r=d[k];if(k!==a)it.rd=k;}return it;}
function drPut(a){const st=drSt(),t=_dr.tool;if(!st||!t)return;const n=DR_N[t],p=_dr.tmp;
  if(p.length===1&&!DR.ok2(t,p[0],a)){toast(t==='ch'?'第二點請選不同日期':'第二點和第一點太近，請換個位置');_dr.cur=null;v5DrDraw();return;}
  p.push(a);_dr.cur=null;if(p.length<n){v5DrDraw();return;}
  if(t==='rul'){_dr.meas=p.slice();_dr.tool=null;_dr.tmp=[];v5DrDraw();return;}
  const it={t,p:p.slice(),c:_dr.c,w:_dr.w};
  if(t==='txt'){_dr.ask={it};_dr.tool=null;_dr.tmp=[];v5DrDraw();const e=document.getElementById('v5-drtx');if(e)e.focus();return;}
  drAdd(st,it);}
/* 畫出全部圖形。only＝拖曳中只更新圖形，不動感應區（手指還壓在上面） */
function v5DrDraw(only){const R=_v5._r,g=document.getElementById('v5-drs'),h=document.getElementById('v5-drh');if(!R||!g||!h)return;
  const code=(_v5.d||{}).code||'';if(!code)return;const st=drLoad(code),bx={x0:0,x1:R.PX,y0:12,y1:R.YB,Y:R.yd,f:R.pf};
  const px=p=>{const i=DR.idx(R.all,p[0]);return i<0?null:[R.cx(i-R.off),R.yd(p[1])];};
  let s='',ht='',miss=0;const edit=_dr.open&&!_dr.tool&&!_dr.ask;
  if(!_dr.drag&&st.st==='ok'){const day=drDay(),a=st.items.map(it=>DR.adj(it,day[it.rd||it.p[0][0]])),n=a.filter((o,i)=>o!==st.items[i]).length;
    if(n){st.items=a;st.shift=Math.max(n,st.shift||0);}}   /* 只換算畫面；下次你改動畫線時才一起存回去 */
  const one=(it,i,ghost)=>{const P=it.p.map(p=>it.t==='h'?[R.PX/2,R.yd(p[1])]:px(p));if(P.some(x=>!x)){miss++;return;}
    const G=DR.geo(it,P,bx),c=it.t==='rul'?'var(--ink)':drCol(it.c),w=drW(it.w),on=i===_dr.sel&&!ghost,q=v=>v.toFixed(1);
    if(G.F)s+=`<path d="M${G.F.map(p=>q(p[0])+' '+q(p[1])).join('L')}Z" style="fill:${c};opacity:.1"/>`;
    s+=G.L.map(l=>`<path d="M${q(l[0])} ${q(l[1])}L${q(l[2])} ${q(l[3])}" class="nv" style="stroke:${c};stroke-width:${it.t==='fib'?Math.min(w,1.2):w}${l[4]?';stroke-dasharray:4 4;opacity:.7':''}"/>`).join('');
    s+=G.T.map(t=>`<text x="${q(t[0])}" y="${q(t[1])}" text-anchor="${t[3]}" class="${it.t==='txt'?'dr-tx':'dr-lb'}" style="fill:${c}">${v5E(t[2])}</text>`).join('');
    if(it.t==='txt'||ghost&&P.length===1&&it.t!=='h'&&it.t!=='v')s+=`<circle cx="${q(P[0][0])}" cy="${q(P[0][1])}" r="2.5" style="fill:${c}"/>`;
    if(ghost||!edit)return;
    ht+=G.L.map(l=>`<path d="M${q(l[0])} ${q(l[1])}L${q(l[2])} ${q(l[3])}" class="dr-hit" data-i="${i}"/>`).join('');
    if(it.t==='txt'){const n=G.T.length,wd=Math.max(...G.T.map(t=>[...t[2]].reduce((a,ch)=>a+(/[\u2e80-\uffff]/.test(ch)?12:6.8),0)))+12,e=G.T[0][3]==='end';ht+=`<rect x="${q(P[0][0]-(e?wd:4))}" y="${q(P[0][1]-14)}" width="${q(wd+4)}" height="${n*16+12}" class="dr-hit dr-hf" data-i="${i}"/>`;}
    if(on)P.forEach((p,k)=>{s+=`<circle cx="${q(p[0])}" cy="${q(p[1])}" r="5.5" class="dr-hd" style="stroke:${c}"/>`;ht+=`<circle cx="${q(p[0])}" cy="${q(p[1])}" r="22" class="dr-hit dr-hf" data-i="${i}" data-k="${k}"/>`;});};
  if(!_dr.hid)(_dr.drag?_dr.drag.items:st.items).forEach((it,i)=>one(it,i));
  if(_dr.tool){const p=_dr.cur?[..._dr.tmp,_dr.cur]:_dr.tmp;if(p.length)one({t:_dr.tool,p,c:_dr.c,w:_dr.w,x:'文字'},-1,1);ht+=`<rect x="0" y="0" width="${R.PX}" height="${R.Ht-10}" class="dr-hit dr-hf" data-new="1"/>`;}
  if(_dr.ask&&_dr.ask.it)one(Object.assign({},_dr.ask.it,{x:'文字'}),-1,1);
  if(_dr.meas)one({t:'rul',p:_dr.meas,w:1},-1,1);
  const cl=document.getElementById('v5-drcr');if(cl)cl.setAttribute('height',R.YB-12);
  g.innerHTML=s;if(only)return;h.innerHTML=ht;st.miss=miss;v5DrBar();}
/* 工具列與說明列放在圖的正上方：副圖很高，放下方時手機看不到主圖 */
function v5DrBar(){const box=document.getElementById('v5-chart'),st=drSt();if(!box||!st)return;let b=document.getElementById('v5-drbar');
  if(!b){b=document.createElement('div');b.id='v5-drbar';}
  const nar=(_v5._r||{}).W<600;if(box.previousElementSibling!==b)box.before(b);
  const note=st.shift?`<p class="dr-note">有 ${st.shift} 個畫線是在除權息之前畫的，價位已經跟著還原價換算。</p>`:'';
  if(!_dr.open){const h=st.conf||st.err?`<p class="dr-note">畫線還沒存成功。<button type="button" onclick="v5DrOpen()">查看</button></p>`:note;if(b.innerHTML!==h)b.innerHTML=h;return;}
  const dis=st.st!=='ok',ic=d=>`<svg viewBox="0 0 18 18" aria-hidden="true"><path d="${d}"/></svg>`,bt=(on,l,d,fn,off,tog)=>`<button type="button" class="${on?'on':''}"${tog?` aria-pressed="${!!on}"`:''} onclick="${fn}"${off?' disabled':''}>${ic(d)}<span>${l}</span></button>`;
  const tools=DR_T.map(t=>bt(_dr.tool===t[0],t[1],t[3],`v5DrTool('${t[0]}')`,dis,1)).join('')+bt(_dr.mag,'吸附','M4 3V9A5 5 0 0 0 14 9V3H11V9A2 2 0 0 1 7 9V3Z',"v5DrTog('mag')",dis,1)
    +bt(0,'復原','M6 4 3 7 6 10M3 7H11A4 4 0 0 1 11 15H7','v5DrUndo()',dis||!(st.undo.length||_dr.tmp.length))+bt(0,'重做','M12 4 15 7 12 10M15 7H7A4 4 0 0 0 7 15H11','v5DrUndo(1)',dis||!st.redo.length)
    +bt(_dr.hid,'隱藏','M2 9C5 4 13 4 16 9 13 14 5 14 2 9ZM3 15 15 3',"v5DrTog('hid')",dis||!st.items.length,1)+bt(0,'清除','M4 5H14M7 5V3H11V5M5 5 6 15H12L13 5','v5DrWipe()',dis||!st.items.length)+bt(0,'完成','M3 9 7 13 15 4','v5DrOpen()');
  const it=_dr.sel>=0?st.items[_dr.sel]:null,act=(l,fn,c)=>`<button type="button" class="dr-a${c?' '+c:''}" onclick="${fn}">${l}</button>`;
  const sty=()=>`<span class="dr-sw" role="group" aria-label="顏色">${KL_PAL.slice(1).map((c,i)=>`<button type="button" class="${(it||_dr).c===i+1?'on':''}" aria-label="${c[1]}" aria-pressed="${(it||_dr).c===i+1}" onclick="v5DrSty('c',${i+1})"><i style="background:${c[0]}"></i></button>`).join('')}</span><span class="dr-sw" role="group" aria-label="粗細">${['細','中','粗'].map((n,i)=>`<button type="button" class="${(it||_dr).w===i+1?'on':''}" aria-pressed="${(it||_dr).w===i+1}" onclick="v5DrSty('w',${i+1})">${n}</button>`).join('')}</span>`;
  let m;
  if(st.st==='load')m='<span>讀取你的畫線…</span>';
  else if(st.st==='err')m='<span>無法讀取你存的畫線，先不開放編輯，避免蓋掉原本的內容。</span>'+act('重新讀取',`drLoad('${v5E(st.code)}',1);v5DrDraw()`);
  else if(st.conf)m='<span>另一台裝置改過這檔的畫線，要留哪一份？</span>'+act('留另一台的','v5DrResolve(0)')+act('留這一台的','v5DrResolve(1)');
  else if(st.err)m=`<span>${v5E(st.err)}</span>`+act('再存一次','drSave(drSt())');
  else if(_dr.ask)m=`<input id="v5-drtx" maxlength="80" placeholder="輸入文字（最多 80 字）" aria-label="標註文字" value="${v5E(_dr.ask.x||'')}" onkeydown="if(event.key==='Enter'&&!event.isComposing)v5DrTxt()">`+act('確定','v5DrTxt()','dr-ok')+act('取消','v5DrEsc()');
  else if(_dr.tool){const n=DR_N[_dr.tool],k=_dr.tmp.length;m=`<span><b>${DR_NM[_dr.tool]}</b>：${n===1?'點圖上要放的位置':k===0?'點第一個點':k===1?'點第二個點':'點通道另一側經過的位置'}${nar?'（按住移動可以微調，放開就定位）':''}</span>`+act('取消','v5DrEsc()');}
  else if(_dr.meas){const q=DR.rul(_dr.meas,_v5._r.all);m=`<span><b>量尺</b>：${q.dv>0?'+':''}${v5F(q.dv)}${q.pc==null?'':`（${v5SP(q.pc,2)}）`}${q.n==null?'':`，${q.n} 根`}，${q.days} 天</span>`+act('關閉','v5DrEsc()');}
  else if(it)m=`<span><b>${DR_NM[it.t]}</b></span>`+sty()+(it.t==='txt'?act('改文字','v5DrTxEd()'):'')+act('刪除','v5DrDel()','dr-x');
  else m=`<span>${st.items.length?`點一下畫好的線可以移動、改顏色或刪除`:'選一個工具，再到圖上點位置'}${st.local?'。只存在這台裝置':''}</span>`;
  const h=`<div class="dr-t" role="toolbar" aria-label="畫線工具">${tools}</div><div class="dr-m" aria-live="polite">${m}</div>${note}${st.miss&&!_dr.hid?`<p class="dr-note">${st.miss} 個畫線的日期不在這張圖的資料範圍內，沒有顯示。</p>`:''}`;
  const f=document.getElementById('v5-drtx');if(f&&_dr.ask&&document.activeElement===f)return;   /* 正在打字時不重畫工具列 */
  if(b._h!==h||!b.firstChild){b.innerHTML=h;b._h=h;}}
/* 圖上的操作：選了工具＝放點；沒選工具＝點線選取、拖曳移動或拖控制點。掛在固定的群組上，重畫不會中斷 */
function v5DrBind(sv){const g=sv.querySelector('#v5-dr');let dn=null;
  const at=(e,lift)=>{const R=_v5._r,r=sv.getBoundingClientRect(),x=(e.clientX-r.left)/r.width*R.W,y=Math.max(12,Math.min(R.YB,(e.clientY-r.top)/r.height*R.Ht-(lift||0))),w=R.PX/(R.NS||R.N),i=Math.max(0,Math.min(R.N-1,Math.floor(x/w))),b=R.bars[i];
    const s=_dr.mag?DR.snap(b,y,R.yd,e.pointerType==='touch'?20:12):null,v=s==null?DR.rp(R.yinv(y)):+s.toFixed(4);
    return {a:[b.d,v],i:R.off+i,bl:Math.floor(x/w)>=R.N,x,y,cx:r.left+R.cx(i)/R.W*r.width,cy:r.top+R.yd(v)/R.Ht*r.height};};
  /* 最新一根右邊的空白沒有日期，不能放點：不偷偷貼到最後一根 */
  const noBl=()=>{try{toast('這裡還沒有日期，請點在 K 棒的範圍內');}catch(e){}};
  const far=e=>Math.hypot(e.clientX-dn.x,e.clientY-dn.y)>8,lift=e=>e.pointerType==='touch'&&dn&&dn.mv?44:0;
  /* 觸控放開後瀏覽器會補送滑鼠點擊，這時畫面可能已經捲動，會誤觸到別的按鈕：一開始就擋掉 */
  g.addEventListener('touchstart',e=>{if(e.cancelable)e.preventDefault();},{passive:false});
  g.addEventListener('pointerdown',e=>{if(e.button>0)return;const el=e.target,d=el.dataset||{};if(d.new==null&&d.i==null)return;
    if(dn){dn=null;_dr.cur=null;_dr.drag=null;v5DrDraw();return;}   /* 第二根手指：取消這次操作 */
    e.preventDefault();_v5._lt=Date.now();dn={x:e.clientX,y:e.clientY,id:e.pointerId,mv:false,t:d.new!=null?'new':'ed'};try{g.setPointerCapture(e.pointerId);}catch(x){}
    if(dn.t==='new'){dn.a=at(e);if(dn.a.bl){dn=null;_dr.cur=null;v5DrDraw(1);noBl();return;}_dr.cur=dn.a.a;v5DrDraw(1);v5XAt(sv,dn.a.cx,dn.a.cy);return;}
    const st=drSt();dn.i=+d.i;dn.k=d.k==null?null:+d.k;dn.a=at(e);dn.o=st.items[dn.i];});
  g.addEventListener('pointermove',e=>{
    if(!dn){if(_dr.tool&&e.pointerType!=='touch'){const p=at(e);_dr.cur=p.bl?null:p.a;v5DrDraw(1);v5XAt(sv,p.bl?e.clientX:p.cx,p.cy);}return;}
    if(e.pointerId!==dn.id)return;e.preventDefault();if(!dn.mv&&!far(e))return;dn.mv=true;const p=at(e,lift(e)),R=_v5._r;
    if(dn.t==='new'){_dr.cur=p.a;v5DrDraw(1);v5XAt(sv,p.cx,p.cy);return;}
    const st=drSt();let q;
    if(dn.k!=null){q=dn.o.p.map((a,k)=>k===dn.k?p.a:a);v5XAt(sv,p.cx,p.cy);}
    else{const y=(e.clientY-dn.y)/sv.getBoundingClientRect().height*R.Ht,ix=dn.o.p.map(a=>DR.idx(R.all,a[0])),di=Math.max(-Math.min(...ix),Math.min(R.all.length-1-Math.max(...ix),p.i-dn.a.i));
      q=dn.o.p.map((a,k)=>[di?R.all[ix[k]+di].d:a[0],DR.rp(R.yinv(R.yd(a[1])+y))]);}
    if(q.length===2&&!DR.ok2(dn.o.t,q[0],q[1])||dn.o.t==='ch'&&q[0][0]===q[1][0])return;
    const it=drBase(Object.assign({},dn.o,{p:q}));
    _dr.sel=dn.i;_dr.drag={items:st.items.map((o,i)=>i===dn.i?it:o)};v5DrDraw(1);});
  const up=e=>{if(!dn||e.pointerId!==dn.id)return;const o=dn,st=drSt();_v5._lt=Date.now();
    if(o.t==='new'){const p=at(e,lift(e));dn=null;if(p.bl){_dr.cur=null;v5DrDraw();v5XHide();noBl();return;}if(e.pointerType!=='touch'&&o.mv&&!_dr.tmp.length&&DR_N[_dr.tool]>1)drPut(o.a.a);   /* 滑鼠：按住拉到第二點再放開也可以 */
      if(_dr.tool)drPut(p.a);if(e.pointerType==='touch')v5XHide();return;}
    dn=null;const dr=_dr.drag;_dr.drag=null;if(dr){drChange(st,dr.items);v5XHide();}else{_dr.sel=o.i;v5DrDraw();}};
  g.addEventListener('pointerup',up);
  g.addEventListener('pointercancel',()=>{dn=null;_dr.cur=null;_dr.drag=null;v5DrDraw();v5XHide();});
  g.addEventListener('pointerleave',()=>{if(!dn&&_dr.tool){_dr.cur=null;v5DrDraw(1);v5XHide();}});
  sv.querySelector('#v5-hit').addEventListener('click',()=>{if(_dr.open&&_dr.sel>=0){_dr.sel=-1;v5DrDraw();}});}
/* 鍵盤：Esc 先取消畫到一半的線或選取（再按才離開全螢幕）、Delete 刪除、Ctrl／⌘＋Z 復原、加 Shift 或 Ctrl＋Y 重做 */
document.addEventListener('keydown',e=>{if(!_dr.open||!document.getElementById('v5-drbar')||document.getElementById('kli-dlg'))return;const p=document.getElementById('page-instrument');if(p&&!p.offsetParent&&!_v5._fs)return;
  const inp=/^(INPUT|TEXTAREA|SELECT)$/.test((e.target||{}).tagName||''),k=e.key,mod=e.ctrlKey||e.metaKey;
  if(k==='Escape'&&(_dr.tool||_dr.sel>=0||_dr.ask||_dr.meas))v5DrEsc();
  else if(inp)return;else if((k==='Delete'||k==='Backspace')&&_dr.sel>=0)v5DrDel();
  else if(mod&&(k==='z'||k==='Z'))v5DrUndo(e.shiftKey?1:0);else if(mod&&(k==='y'||k==='Y'))v5DrUndo(1);else return;
  e.preventDefault();e.stopImmediatePropagation();},true);
/*lazy:end*/
