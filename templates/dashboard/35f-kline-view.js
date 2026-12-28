/*lazy:start stk*/
/* 2026-12-27 K 線第 4 階段：圖形種類、價格軸與時間軸、成交量分布、K 線型態、跳空缺口、回放、窗格高度。
   只改顯示：全部用同一份還原日 K 在瀏覽器計算，不影響訊號與評分。 */
const KL_TYPES=[['k','K 棒'],['hk','空心 K'],['ha','平均 K'],['bar','美國線'],['line','收盤線'],['area','面積'],['base','基準線']];
const KL_PER=[['d','日'],['w','週'],['m','月'],['q','季']];
const KLV={
  /* 平均 K（Heikin Ashi）：收＝(開+高+低+收)/4，開＝前一根平均 K 的 (開+收)/2 */
  ha(b){const o=[];b.forEach((x,i)=>{const p=o[i-1],c=(x.o+x.h+x.l+x.c)/4,q=p?(p.o+p.c)/2:(x.o+x.c)/2;o.push({k:x.k,d:x.d,o:q,c,h:Math.max(x.h,q,c),l:Math.min(x.l,q,c),v:x.v});});return o;},
  /* 成交量分布：沒有逐筆成交，把每根的量平均攤在當根最低到最高價之間，所以是估算。
     poc＝量最多的一格；va＝從 poc 往量較大的一側擴，直到涵蓋七成的量 */
  vp(b,n){let lo=Infinity,hi=-Infinity,t=0;b.forEach(x=>{lo=Math.min(lo,x.l);hi=Math.max(hi,x.h);});if(!(hi>lo))return null;
    const st=(hi-lo)/n,u=new Array(n).fill(0),d=new Array(n).fill(0),at=v=>Math.max(0,Math.min(n-1,Math.floor((v-lo)/st)));
    b.forEach((x,i)=>{if(!(x.v>0))return;t+=x.v;const a=kUp(x.o,x.c,i?b[i-1].c:null)?u:d,i0=at(x.l),i1=at(x.h);if(i0===i1){a[i0]+=x.v;return;}
      for(let i=i0;i<=i1;i++){const w=Math.min(x.h,lo+(i+1)*st)-Math.max(x.l,lo+i*st);if(w>0)a[i]+=x.v*w/(x.h-x.l);}});
    if(!t)return null;const s=u.map((v,i)=>v+d[i]);let poc=0;s.forEach((v,i)=>{if(v>s[poc])poc=i;});
    let a=poc,z=poc,sum=s[poc];while(sum<t*.7&&(a>0||z<n-1)){const l=a>0?s[a-1]:-1,r=z<n-1?s[z+1]:-1;if(r>=l)sum+=s[++z];else sum+=s[--a];}
    return {lo,st,u,d,s,poc,a,z,mx:s[poc]};},
  /* 價格刻度：取整數級距；對數座標跨度大時改用 1、1.5、2、3、5、7 的倍數，間距才平均 */
  pt(lo,hi,n,lg){if(!(hi>lo))return [];if(!lg||hi/lo<2.5){let t=[];for(let k=n;k<n*3&&t.length<Math.max(3,n-2);k++)t=v5Ticks(lo,hi,k);return t;}const o=[];
    for(let e=Math.floor(Math.log10(lo));e<=Math.ceil(Math.log10(hi));e++)[1,1.5,2,3,5,7].forEach(m=>{const v=Number((m*Math.pow(10,e)).toPrecision(3));if(v>=lo&&v<=hi)o.push(v);});
    const k=Math.ceil(o.length/(n+2));return o.filter((_,i)=>i%k===0);},
  dg(t){return t.every(v=>Math.abs(v-Math.round(v))<1e-6)?0:t.every(v=>Math.abs(v*10-Math.round(v*10))<1e-6)?1:2;},
  /* 時間刻度：先放年初，再放季初、月初，位置還夠才放週初與其他日子，標籤不互相重疊 */
  tt(b,cx,gap,x0,x1){const w=b.map((x,i)=>{const p=b[i-1];if(!p)return 1;if(x.d.slice(0,4)!==p.d.slice(0,4))return 5;if(x.d.slice(0,7)!==p.d.slice(0,7))return (+x.d.slice(5,7)-1)%3?3:4;
      const wd=d=>(new Date(d+'T00:00:00Z').getUTCDay()+6)%7;return wd(x.d)<=wd(p.d)?2:1;}),out=[];
    for(let k=5;k>0;k--){if(k<3&&out.length>=3)break;w.forEach((v,i)=>{const x=cx(i);if(v===k&&x>=x0&&x<=x1&&out.every(o=>Math.abs(cx(o.i)-x)>=gap))out.push({i,w:k});});}
    return out.sort((a,b2)=>a.i-b2.i);},
  tl(d,w,per){const m=+d.slice(5,7);return w===5?d.slice(0,4):per==='q'?'Q'+Math.ceil(m/3):w>=3||per==='m'?m+'月':d.slice(5).replace('-','/');},
  /* K 線型態：只看實體與影線的相對大小；反轉型態要先有一段反方向走勢（10 根均線比 5 根前高或低）。
     bd＝實體、ab＝前 10 根平均實體。一根最多標一個，三根的優先 */
  pat(b){const out=[],m=v5Sma(b.map(x=>x.c),10),tr=i=>i<14||m[i]==null||m[i-5]==null?0:Math.sign(m[i]-m[i-5]),bd=x=>Math.abs(x.c-x.o),R=x=>x.c>x.o,G=x=>x.c<x.o,mid=x=>(x.o+x.c)/2;
    for(let i=14;i<b.length;i++){const x=b[i],p=b[i-1],q=b[i-2],rg=x.h-x.l;let ab=0;for(let j=i-10;j<i;j++)ab+=bd(b[j]);ab/=10;if(!(ab>0)||!(rg>0))continue;
      const big=z=>bd(z)>=ab,up=x.h-Math.max(x.o,x.c),dn=Math.min(x.o,x.c)-x.l,t1=tr(i-1),t2=tr(i-2);let r=null;
      if(t2<0&&G(q)&&big(q)&&bd(p)<=bd(q)*.4&&Math.max(p.o,p.c)<=mid(q)&&R(x)&&x.c>mid(q))r=[1,'晨','晨星'];
      else if(t2>0&&R(q)&&big(q)&&bd(p)<=bd(q)*.4&&Math.min(p.o,p.c)>=mid(q)&&G(x)&&x.c<mid(q))r=[-1,'夜','夜星'];
      else if([q,p,x].every(z=>R(z)&&bd(z)>=ab*.8)&&p.c>q.c&&x.c>p.c&&p.o>=q.o&&p.o<=q.c&&x.o>=p.o&&x.o<=p.c)r=[1,'兵','紅三兵'];
      else if([q,p,x].every(z=>G(z)&&bd(z)>=ab*.8)&&p.c<q.c&&x.c<p.c&&p.o<=q.o&&p.o>=q.c&&x.o<=p.o&&x.o>=p.c)r=[-1,'鴉','三隻烏鴉'];
      else if(t1<0&&G(p)&&R(x)&&big(x)&&bd(x)>bd(p)&&x.o<=p.c&&x.c>=p.o)r=[1,'吞','多頭吞噬'];
      else if(t1>0&&R(p)&&G(x)&&big(x)&&bd(x)>bd(p)&&x.o>=p.c&&x.c<=p.o)r=[-1,'吞','空頭吞噬'];
      else if(t1<0&&G(p)&&big(p)&&R(x)&&x.o<p.c&&x.c>mid(p)&&x.c<p.o)r=[1,'貫','貫穿線'];
      else if(t1>0&&R(p)&&big(p)&&G(x)&&x.o>p.c&&x.c<mid(p)&&x.c>p.o)r=[-1,'覆','烏雲罩頂'];
      else if(bd(x)>0&&rg>=ab&&dn>=bd(x)*2&&up<=rg*.1&&t1)r=t1<0?[1,'鎚','鎚子線']:[-1,'吊','吊人線'];
      else if(bd(x)>0&&rg>=ab&&up>=bd(x)*2&&dn<=rg*.1&&t1)r=t1<0?[1,'倒','倒鎚線']:[-1,'流','流星線'];
      if(r)out.push({i,s:r[0],t:r[1],n:r[2]});}
    return out;},
  /* 跳空缺口：今天最低高於昨天最高（或相反）。之後價格走回缺口另一側才算補上；只留還沒補的 */
  gap(b){const o=[];for(let i=1;i<b.length;i++){const x=b[i],p=b[i-1];if(x.l>p.h)o.push({i,lo:p.h,hi:x.l,s:1});else if(x.h<p.l)o.push({i,lo:x.h,hi:p.l,s:-1});
      for(let j=o.length-1;j>=0;j--){const g=o[j];if(g.i<i&&(g.s>0?x.l<=g.lo:x.h>=g.hi))o.splice(j,1);}}return o;}
};
/* 和指標一樣依同一份 K 棒快取 */
function klvX(k,f){const X=_v5._calc.X;return X['~'+k]||(X['~'+k]=f());}
/* 價格主體。相同顏色合併成一條路徑，根數多時也不會產生上千個節點 */
function klvPrice(t,b,pc,q){const {cx,bw,y,YB}=q,f=v=>v.toFixed(1),U='var(--chart-up)',D='var(--chart-down)',ln=(d,c,w)=>d?`<path d="${d}" style="fill:none;stroke:${c};stroke-width:${w}" class="nv"/>`:'';
  if(t==='line'||t==='area'||t==='base'){let d='';b.forEach((x,i)=>{d+=(i?'L':'M')+f(cx(i))+' '+f(y(x.c));});const a=f(cx(0)),z=f(cx(b.length-1));
    if(t==='line')return ln(d,'var(--ink)',1.8);if(t==='area')return `<path d="${d}L${z} ${YB}L${a} ${YB}Z" style="fill:var(--ink);opacity:.07"/>`+ln(d,'var(--ink)',1.8);
    const y0=Math.max(12,Math.min(YB,y(b[0].c))),k=`${d}L${z} ${f(y0)}L${a} ${f(y0)}Z`,g=(id,c,h,yy)=>`<clipPath id="${id}"><rect x="0" y="${f(yy)}" width="${f(q.PX)}" height="${f(Math.max(0,h))}"/></clipPath><g clip-path="url(#${id})"><path d="${k}" style="fill:${c};opacity:.14"/>${ln(d,c,2)}</g>`;
    return g('v5-bu',U,y0-12,12)+g('v5-bd',D,YB-y0,y0)+`<path d="M0 ${f(y0)}H${q.PX}" class="gd"/>`;}
  const w={u:'',d:''},r={u:'',d:'',hu:'',hd:''};
  b.forEach((x,i)=>{const X=cx(i),L=f(X-bw/2),B=f(bw),tp=y(Math.max(x.o,x.c)),bt=Math.max(tp+1,y(Math.min(x.o,x.c)));
    if(t==='bar'){w[kUp(x.o,x.c,i?b[i-1].c:pc)?'u':'d']+=`M${f(X)} ${f(y(x.h))}V${f(y(x.l))}M${L} ${f(y(x.o))}H${f(X)}M${f(X)} ${f(y(x.c))}H${f(X+bw/2)}`;return;}
    /* 空心 K：顏色比前一根收盤，空心＝收高於開 */
    const p=i?b[i-1].c:pc,k=t==='hk'&&p!=null?(x.c>=p?'u':'d'):kUp(x.o,x.c,p)?'u':'d';w[k]+=`M${f(X)} ${f(y(x.h))}V${f(tp)}M${f(X)} ${f(bt)}V${f(y(x.l))}`;
    r[(t==='hk'&&x.c>x.o?'h':'')+k]+=`M${L} ${f(tp)}h${B}v${f(bt-tp)}h-${B}Z`;});
  const wd=t==='bar'?Math.max(1,Math.min(2,bw/4)):1;
  return ln(w.u,U,wd)+ln(w.d,D,wd)+(r.u?`<path d="${r.u}" style="fill:${U}"/>`:'')+(r.d?`<path d="${r.d}" style="fill:${D}"/>`:'')+ln(r.hu,U,1.2)+ln(r.hd,D,1.2);}
/* 標示層：缺口、量分布畫在 K 棒後面（back），型態與最高最低畫在前面（front） */
function klvMarks(all,bars,off,vo,q){const {cx,y,PX,YB,bw}=q,f=v=>v.toFixed(1),N=bars.length;let back='',front='',leg='',pm={};
  if(vo.gp){const L=klvX('gap',()=>KLV.gap(all)).filter(g=>g.i<off+N).slice(-8);let n=0;
    L.forEach(g=>{const x=g.i<off?0:Math.max(0,cx(g.i-off)-bw/2),a=y(g.hi),z=y(g.lo);if(z<12||a>YB)return;n++;back+=`<rect x="${f(x)}" y="${f(a)}" width="${f(PX-x)}" height="${f(Math.max(1,z-a))}" style="fill:${g.s>0?'var(--chart-up)':'var(--chart-down)'};opacity:.12"><title>${g.s>0?'向上':'向下'}缺口 ${all[g.i].d}：${v5F(g.lo)}～${v5F(g.hi)}，還沒補</title></rect>`;});
    leg+=`<span>未補缺口 <b>${n}</b> 個</span>`;}
  if(vo.vp){const p=KLV.vp(bars,Math.max(16,Math.min(48,Math.round((YB-12)/9))));
    if(p){const mw=PX*.28,S=['','','',''];p.s.forEach((v,i)=>{if(!v)return;const a=y(p.lo+(i+1)*p.st),h=Math.max(1,y(p.lo+i*p.st)-a-1),w=v/p.mx*mw,wu=p.u[i]/p.mx*mw,k=i>=p.a&&i<=p.z?0:2;
        S[k]+=`M${f(PX-w)} ${f(a)}h${f(wu)}v${f(h)}h-${f(wu)}Z`;S[k+1]+=`M${f(PX-w+wu)} ${f(a)}h${f(w-wu)}v${f(h)}h-${f(w-wu)}Z`;});
      back+=S.map((d,i)=>`<path d="${d}" style="fill:var(--chart-${i%2?'down':'up'});opacity:${i<2?.34:.15}"/>`).join('');const pc=p.lo+(p.poc+.5)*p.st;
      back+=`<path d="M0 ${f(y(pc))}H${PX}" style="stroke:var(--amber);stroke-dasharray:6 3" class="nv"/>`;
      leg+=`<span title="沒有逐筆成交資料：把每根的量平均攤在最低到最高價之間估算"><i style="background:var(--amber)"></i>量最多 <b>${v5F(pc)}</b>　七成量區 <b>${v5F(p.lo+p.a*p.st)}～${v5F(p.lo+(p.z+1)*p.st)}</b>（估算）</span>`;}
    else leg+='<span>這段期間沒有成交量，畫不出量分布</span>';}
  if(vo.pa){if(N>160)leg+='<span>型態：拉近到 160 根以內才顯示</span>';else klvX('pat',()=>KLV.pat(all)).forEach(p=>{const i=p.i-off;if(i<0||i>=N)return;pm[i]=p.n;const x=cx(i),yy=p.s>0?Math.min(YB-8,y(bars[i].l)+14):Math.max(20,y(bars[i].h)-13);
      front+=`<g><circle cx="${f(x)}" cy="${f(yy)}" r="7.5" style="fill:${p.s>0?'var(--chart-up)':'var(--chart-down)'}"/><text x="${f(x)}" y="${f(yy+3.6)}" text-anchor="middle" class="kd" style="fill:#fff">${p.t}</text><title>${bars[i].d} ${p.n}</title></g>`;});}
  if(vo.hl){let a=0,z=0;bars.forEach((x,i)=>{if(x.h>bars[a].h)a=i;if(x.l<bars[z].l)z=i;});
    [[a,bars[a].h,-6],[z,bars[z].l,13]].forEach(([i,v,dy])=>{const x=cx(i),e=x>PX/2,yy=y(v);   /* 左半邊上方是均線圖例，標籤不可以壓在它下面 */
      if(yy<8||yy>YB+4)return;front+=`<text x="${f(x+(e?-4:4))}" y="${f(Math.max(e?10:92,Math.min(YB-3,yy+dy)))}" text-anchor="${e?'end':'start'}" class="kd kl-hl">${v5F(v)}</text>`;});}
  return {back,front,leg:i=>(pm[i]?`<span>型態 <b>${pm[i]}</b></span>`:'')+leg};}
/* ── 顯示設定 ── */
function klvSet(k,v){_v5.vo=Object.assign({},_v5.vo,{[k]:v});v5KlSave();v5Chart();if(document.getElementById('vo-b'))klvBody();}
function klvAuto(){_v5.ys=null;v5Chart();}
function klvBody(){const b=document.getElementById('vo-b');if(!b)return;const o=_v5.vo,tg=(k,n,d)=>`<button type="button" class="vo-t" role="switch" aria-checked="${!!o[k]}" onclick="klvSet('${k}',${o[k]?0:1})"><span><b>${n}</b><small>${d}</small></span><i aria-hidden="true"></i></button>`;
  const sg=(lab,L,cur,fn)=>`<div class="vo-g"><h4>${lab}</h4><div class="vo-s" role="group" aria-label="${lab}">${L.map(([k,n])=>`<button type="button" class="${k===cur?'on':''}" aria-pressed="${k===cur}" onclick="${fn(k)}">${n}</button>`).join('')}</div></div>`;
  const a=document.activeElement,i=b.contains(a)?[...b.querySelectorAll('button,input')].indexOf(a):-1;
  const R=_v5._r||{},all=R.all||[],cur=_v5.cmp&&_v5.cmp.id!==(_v5.d||{}).code?_v5.cmp.id:'';
  b.innerHTML=`<div class="vo-g"><h4>工具</h4><div class="vo-s"><button type="button" onclick="v5KliClose();klvRpOn()">${_v5.rp?'結束回放':'回放'}</button><button type="button" onclick="v5KliClose();v5LayOpen()">圖表範本</button></div>
    <label class="vo-l"><span>比較<small>疊上大盤或另一檔的走勢</small></span><select aria-label="疊加比較" onchange="v5CmpSet(this.value)">${v5CmpOpts().map(([k,n])=>`<option value="${v5E(k)}"${k===cur?' selected':''}>${n}</option>`).join('')}</select></label>
    <label class="vo-l"><span>跳到日期<small>把那一天放到畫面中間</small></span><input type="date" min="${(all[0]||{}).d||''}" max="${(all[all.length-1]||{}).d||''}" onchange="if(this.value){klvGoto(this.value);v5KliClose();}"></label></div>`+sg('圖形',KL_TYPES,o.t,k=>`klvSet('t','${k}')`)+(o.t==='ha'?'<p class="vo-n">平均 K 是計算值，看趨勢用；圖上方的開高低收仍是實際價格。</p>':'')
    +sg('價格軸',[[0,'價格'],[1,'漲跌幅 %']],o.pc?1:0,k=>`klvSet('pc',${k})`)+sg('座標',[[0,'一般'],[1,'對數']],_v5.log?1:0,k=>`if(!!_v5.log!==!!${k}){v5Log();klvBody();}`)
    +`<div class="vo-g"><h4>圖上標示</h4>${tg('hl','最高與最低價','標出畫面範圍內的最高價和最低價')+tg('vp','成交量分布','看哪些價位成交最多。沒有逐筆資料，用每根的高低價平均攤開估算')+tg('pa','K 線型態','吞噬、晨星、夜星、鎚子、流星等 12 種。只描述形狀，不代表買賣建議')+tg('gp','未補缺口','標出跳空後還沒走回去的價格區間')}</div>`
    +`<div class="vo-g"><h4>高度</h4><p class="vo-n">拖曳主圖和副圖中間的橫條可以調整高度。</p><button type="button" class="dr-a" onclick="_v5.vo=Object.assign({},_v5.vo,{m:0,s:0});v5KlSave();v5Chart();klvBody()"${o.m||o.s?'':' disabled'}>恢復預設高度</button></div>`
    +((_v5._note||[]).length?`<div class="vo-g"><h4>說明</h4>${_v5._note.map(t=>`<p class="vo-n">${v5E(t)}</p>`).join('')}</div>`:'');
  if(i>=0){const f=b.querySelectorAll('button,input')[i];if(f)f.focus();}}
function klvOpen(){_kli.ret=document.activeElement;let dlg=document.getElementById('kli-dlg');
  if(!dlg){const bk=document.createElement('div');bk.id='kli-back';bk.className='kli-back';bk.onclick=v5KliClose;dlg=document.createElement('div');dlg.id='kli-dlg';dlg.className='kli-dlg';
    dlg.setAttribute('role','dialog');dlg.setAttribute('aria-modal','true');dlg.setAttribute('aria-labelledby','kli-h');dlg.addEventListener('keydown',v5KliKey);document.body.appendChild(bk);document.body.appendChild(dlg);}
  dlg.innerHTML='<div class="kli-hd"><h3 id="kli-h">圖表設定</h3><button type="button" class="kli-x" onclick="v5KliClose()" aria-label="關閉圖表設定">×</button></div><div class="kli-list vo-b" id="vo-b"></div>';
  document.body.classList.add('kli-on');klvBody();dlg.querySelector('#vo-b button').focus();}
/* ── 跳到日期：把那一天放在畫面中間 ── */
function klvGoto(d){if(!/^\d{4}-\d{2}-\d{2}$/.test(d||''))return;const all=v5Bars(_v5.per),L=all.length-1;if(L<9)return;let i=DR.idx(all,d);
  if(i<0){const old=d<all[0].d;i=old?0:L;toast(old?`資料從 ${all[0].d.replace(/-/g,'/')} 開始`:`最新一根是 ${all[L].d.replace(/-/g,'/')}`);}
  const n=_v5._N||60;_v5.zn=_v5.zn==null?n:_v5.zn;_v5.zend=Math.max(0,v5ZAt(n,i+.5,.5,L+1));v5Chart();}
/* ── 回放：只用到某一天為止的日 K 重算整張圖（週、月、季也由那天以前的日 K 合成，不會看到之後的資料） ── */
function klvFull(per){const r=_v5.rp;_v5.rp=null;try{return v5Bars(per);}finally{_v5.rp=r;}}
function klvRpStop(){if(_v5.rp)clearInterval(_v5.rp.tm);}
function klvRpOn(){if(_v5.rp){klvRpOff();return;}const a=v5Bars(_v5.per),n=_v5._N||60;if(a.length<60){toast('資料不夠長，沒辦法回放');return;}
  const i=Math.max(30,_v5._r?Math.min(a.length-1,_v5._r.off+Math.floor(_v5._r.NS/2)):a.length-1-Math.floor(n/2));_v5.rp={d:a[i].d,sp:900};_v5.zend=0;v5Chart();}
function klvRpOff(){klvRpStop();_v5.rp=null;_v5.zend=0;v5Chart();}
function klvRpStep(k){const r=_v5.rp;if(!r)return false;const a=klvFull(_v5.per);let i=a.findIndex(x=>x.d>=r.d);if(i<0)i=a.length-1;i=Math.max(20,Math.min(a.length-1,i+k));const end=i>=a.length-1;r.d=a[i].d;if(end&&r.tm){klvRpStop();r.tm=0;}_v5.zend=0;v5Chart();return !end;}
function klvRpPlay(){const r=_v5.rp;if(!r)return;if(r.tm){klvRpStop();r.tm=0;v5Chart();return;}if(!klvRpStep(1))return;
  r.tm=setInterval(()=>{if(_v5.rp!==r||window._curPage!=='instrument'||!document.getElementById('v5-chart')){clearInterval(r.tm);r.tm=0;return;}if(!document.hidden)klvRpStep(1);},r.sp);klvRpBar();}
function klvRpSp(v){const r=_v5.rp;if(!r)return;r.sp=+v;if(r.tm){klvRpStop();r.tm=0;klvRpPlay();}}
function klvRpDate(d){const r=_v5.rp;if(!r||!/^\d{4}-\d{2}-\d{2}$/.test(d||''))return;const a=klvFull('d');if(a.length<60)return;r.d=d<a[30].d?a[30].d:d>a[a.length-1].d?a[a.length-1].d:d;_v5.zend=0;v5Chart();}
function klvRpBar(){const c=(document.getElementById('v5-chart')||{closest(){return null;}}).closest('.o-card'),h=c&&c.querySelector('.o-ch');if(!h)return;let b=document.getElementById('v5-rpbar');const r=_v5.rp;
  if(!r){if(b)b.remove();return;}if(!b){b=document.createElement('div');b.id='v5-rpbar';b.setAttribute('role','group');b.setAttribute('aria-label','K 線回放');}if(h.nextElementSibling!==b)h.after(b);
  const a=klvFull('d'),L=a[a.length-1].d,end=r.d>=L,x=document.activeElement,k=b.contains(x)?x.dataset.k:null;
  b.innerHTML=`<b>回放</b><input type="date" data-k="d" aria-label="回放到哪一天" min="${a[Math.min(30,a.length-1)].d}" max="${L}" value="${r.d}" onchange="klvRpDate(this.value)"><button type="button" data-k="p" onclick="klvRpStep(-1)">上一根</button><button type="button" data-k="y" class="on" onclick="klvRpPlay()"${end?' disabled':''}>${r.tm?'暫停':'播放'}</button><button type="button" data-k="n" onclick="klvRpStep(1)"${end?' disabled':''}>下一根</button><select data-k="s" aria-label="播放速度" onchange="klvRpSp(this.value)">${[[1600,'慢'],[900,'一般'],[350,'快']].map(([v,n])=>`<option value="${v}"${r.sp===v?' selected':''}>${n}</option>`).join('')}</select><button type="button" data-k="x" onclick="klvRpOff()">離開</button><span>${end?'已經到最新一天。':'圖上只有這天以前的資料。'}</span>`;
  if(k){const f=b.querySelector(`[data-k="${k}"]`);if(f)f.focus({preventScroll:true});}}
/* ── 操作：拖曳價格軸縮放、拖曳分隔條調整高度 ── */
function klvBind(sv){const ax=sv.querySelector('#v5-axh'),hd=sv.querySelector('#v5-hds');let a=null,g=null;
  /* 觸控只在全螢幕開放拖曳價格軸：一般畫面手指從右側往下滑是要捲動頁面 */
  ax.addEventListener('pointerdown',e=>{if(e.button>0||(e.pointerType==='touch'&&!_v5._fs))return;e.preventDefault();a={y:e.clientY,s:(_v5.ys||{s:1}).s,o:(_v5.ys||{o:0}).o};try{ax.setPointerCapture(e.pointerId);}catch(x){}});
  ax.addEventListener('pointermove',e=>{if(!a)return;const d=e.clientY-a.y;if(!_v5.ys&&Math.abs(d)<3)return;_v5.ys={s:Math.max(.1,Math.min(10,a.s*Math.exp(d*.005))),o:a.o};v5Chart();});
  ['pointerup','pointercancel'].forEach(t=>ax.addEventListener(t,()=>{a=null;}));ax.addEventListener('dblclick',klvAuto);
  const ln=()=>sv.querySelector('#v5-hdl');
  hd.addEventListener('pointerdown',e=>{const t=e.target,j=t.dataset.j;if(j==null||e.button>0||(e.pointerType==='touch'&&!t.dataset.t))return;e.preventDefault();_v5._lt=Date.now();g={y:e.clientY,j:+j,y0:+t.dataset.y,dy:0};try{hd.setPointerCapture(e.pointerId);}catch(x){}});
  hd.addEventListener('pointermove',e=>{if(!g)return;const R=_v5._r;let d=e.clientY-g.y;d=g.j?Math.max(g.j*(60-R.PH),Math.min(g.j*(240-R.PH),d)):Math.max(160-R.MH,Math.min(900-R.MH,d));g.dy=d;ln().setAttribute('d',`M0 ${g.y0+d}H${R.W}`);});
  ['pointerup','pointercancel'].forEach(t=>hd.addEventListener(t,()=>{if(!g)return;const R=_v5._r,q=g;g=null;ln().setAttribute('d','');if(t==='pointercancel'||Math.abs(q.dy)<2)return;
    klvSet(q.j?'s':'m',Math.round(q.j?R.PH+q.dy/q.j:R.MH+q.dy));}));}
/* ── 12/27 就地小選單：點圖例＝隱藏、調整、移除；點副圖名稱＝換成別的指標 ── */
function klMenuX(back){const m=document.getElementById('kl-menu');if(!m)return;const r=m._ret;document.removeEventListener('pointerdown',m._out,true);m.remove();
  if(back&&r){const f=document.querySelector(r);if(f)f.focus({preventScroll:true});}}
/* 選完會重畫，按鈕是新的：重新找到它，沒了（移除）就交給「＋」；開了設定視窗就不搶焦點 */
function klBack(ret){if(document.getElementById('kli-dlg'))return;const f=document.querySelector(ret)||document.querySelector('#v5-ovl .kl-lga')||document.querySelector('svg.r-kx');if(f)f.focus({preventScroll:true});}
function klMenu(an,lab,items,ret){klMenuX();const m=document.createElement('div');m.id='kl-menu';m.className='kl-menu';m.setAttribute('role','menu');m.setAttribute('aria-label',lab);m._ret=ret;
  m.innerHTML=items.map(([t,on],i)=>`<button type="button" role="menuitem${on==null?'':'radio'}" data-i="${i}"${on==null?'':` aria-checked="${on}"`} class="${on?'on':''}">${v5E(t)}</button>`).join('');
  /* 放在全螢幕卡片裡才不會被蓋住；位置跟著被點的東西，超出畫面就往回收 */
  (an.closest('.o-card')||document.body).appendChild(m);const r=an.getBoundingClientRect(),h=m.offsetHeight,w=m.offsetWidth;
  m.style.left=Math.max(8,Math.min(window.innerWidth-w-8,r.left))+'px';m.style.top=(r.bottom+4+h<=window.innerHeight-8?r.bottom+4:Math.max(8,r.top-4-h))+'px';
  const bs=[...m.querySelectorAll('button')];bs.forEach((b,i)=>b.onclick=()=>{klMenuX();items[i][2]();klBack(ret);});
  m.addEventListener('keydown',e=>{const i=bs.indexOf(document.activeElement),go=j=>{e.preventDefault();e.stopPropagation();bs[(j+bs.length)%bs.length].focus();};
    if(e.key==='ArrowDown')go(i+1);else if(e.key==='ArrowUp')go(i-1);else if(e.key==='Home')go(0);else if(e.key==='End')go(-1);else if(e.key==='Escape'||e.key==='Tab'){e.preventDefault();e.stopPropagation();klMenuX(true);}});
  m._out=e=>{if(!m.contains(e.target))klMenuX();};document.addEventListener('pointerdown',m._out,true);
  (bs.find(b=>b.classList.contains('on'))||bs[0]).focus({preventScroll:true});}
/* 隱藏＝指標留著、線先不畫；存進會員自己的圖表設定 */
function klVis(id){const x=Object.assign({},(_v5.vo||{}).x);if(x[id])delete x[id];else x[id]=1;_v5.vo=Object.assign({},_v5.vo,{x});v5KlSave();v5Chart();}
function klLgMenu(b){const id=b.dataset.l,ma=+(/^ma(\d+)$/.exec(id)||[])[1]||0,k=ma?'ma':id,cur=_v5.mas&&_v5.mas.length?_v5.mas:KlPrefs.DEF.mas,off=!!((_v5.vo||{}).x||{})[id];
  klMenu(b,b.textContent,[[off?'顯示':'隱藏',null,()=>klVis(id)],['調整參數與顏色',null,()=>v5KliOpen(k)],
    ['移除',null,()=>{if(ma&&cur.length>1)v5KliMa(cur.filter(n=>n!==ma));else v5OvToggle(k);v5KlSave();}]],`#v5-ovl [data-l="${id}"]`);}
function klSubMenu(g,j){const s=_v5.subs||[],now=klB(s[j]||'');
  klMenu(g,'換成別的副圖',KL_SUBS.filter(([k])=>k===now||!s.some(x=>klB(x)===k)).map(([k,n])=>[n,k===now,()=>{if(k===now)return;const a=(_v5.subs||[]).slice();a[j]=k;_v5.subs=a;v5KlSave();v5Chart();}]),`#v5-hds .kl-pt[data-j="${j}"]`);}
/*lazy:end*/
