/*lazy:start stk*/
function v5Chart(){
  const box=document.getElementById('v5-chart');if(!box)return;
  const per=_v5.per,ovs=_v5.ovs||[],all=v5Bars(per);
  if(all.length<10){const c0=box.closest('.o-card');if(c0)c0.classList.toggle('kl-fs',!!_v5._fs);_v5._r=null;box.innerHTML=v5Empty('K 線資料不足',per==='d'?'這檔股票的歷史日線不足，無法繪製。':`${{w:'週',m:'月',q:'季'}[per]} K 不到 10 根。<button type="button" class="btn sm" onclick="v5Set('per','d')">改看日 K</button>`);return;}
  const vo=_v5.vo||KlPrefs.DEF.vo;
  /* 2026-12-02（第三方審查：手機上 K 線座標文字縮到約 5px、右側「壓」標籤被切）：窄螢幕改用實際寬度當畫布寬度（1:1，不再縮小），
     K 棒改 40 根、右側標籤區 58px；電腦 66 根、右側 100px。
     2026-12-03：畫布寬度一律＝容器實際內寬（扣內距），高度固定 450，縮放比例 1:1，文字不再被拉寬或壓扁；手機不再硬塞進 320 高 */
  /* 12/27：全螢幕樣式要先套用再量寬度，不然離開全螢幕時還用舊寬度畫，整張圖被橫向壓扁 */
  const card=box.closest('.o-card'),fs=!!_v5._fs;if(card)card.classList.toggle('kl-fs',fs);
  const _bs=getComputedStyle(box),_cw=(box.clientWidth-(parseFloat(_bs.paddingLeft)||0)-(parseFloat(_bs.paddingRight)||0))||800,_nar=_cw<600;
  /* 2026-12-24 K1：副圖上限手機 3 個、桌機 4 個；設定裡多存的（桌機加的第 4 個）手機上不畫，控制列註明 */
  const subMax=_nar?KL_SUB_MAX:KL_SUB_MAX_D,_low=fs&&window.innerHeight<500,subs=(_v5.subs||[]).slice(0,_low?1:subMax),subHid=(_v5.subs||[]).slice(subMax);_v5._subMax=subMax;
  /* 2026-12-03：可縮放／拖曳／選區間。_v5.zn＝畫面上幾根（null＝預設 60，窄螢幕 40），_v5.zend＝從最新往回捲了幾根。
     指標用全部 K 棒算一次後快取（同一檔、同一週期不重算），拖曳時只重畫看得到的部分 */
  const _lb=all.length?all[all.length-1]:{};
  const ck=((_v5.d||{}).code||'')+':'+per+':'+all.length+':'+[_lb.d,_lb.o,_lb.h,_lb.l,_lb.c,_lb.v].join(',');
  /* 2026-12-24 K1：指標改由 35c 的 KLI 依個人參數計算（預設參數下與 v5Calc 逐根一致），每個「指標＋參數」各自快取 */
  if(!_v5._calc||_v5._calc.k!==ck)_v5._calc={k:ck,X:{}};
  const XS=(k,P)=>v5KlX(all,k,P),_mo=m=>{const t=moAgo(all[all.length-1].d,m),i=all.findLastIndex(x=>x.d<=t);return i<0?all.length:all.length-1-i;},defN=_nar?40:per==='d'&&_mo(3)<all.length?_mo(3):66;
  const n0=Math.max(Math.min(10,all.length),Math.min(_v5.zn||defN,all.length));
  /* 12/27：畫面固定 NS 格＝n0 根＋右邊留白 mg 格；zend＝往回捲幾格（0＝最新一根右邊剛好留 mg 格，負數＝再往右拖出空白）。
     格數固定，拖曳時每根寬度不變；空白處不推算未來日期。一目的先行帶就畫在這塊空白裡 */
  const mg=v5Mg(n0),NS=n0+mg;_v5.zend=v5ZCl(n0,_v5.zend||0,all.length);_v5._defN=defN;
  const off=all.length-n0-_v5.zend,bars=all.slice(off,off+NS),N=bars.length,sl=a=>a.slice(off,off+NS);
  const W=Math.max(300,Math.round(_cw)),PX=_nar?W-58:W-64,cx=i=>i*PX/NS+PX/NS/2,bw=Math.max(NS>300?0.8:2,PX/NS*0.6);
  const _mas=(_v5.mas&&_v5.mas.length?_v5.mas:KlPrefs.DEF.mas).slice().sort((a,b)=>a-b);
  const _mc=klMaCols(_mas);
  /* 疊圖線：[名稱, 可見段數值, 顏色, 虛線, 細線]；只算有開的疊圖 */
  const vis=id=>!(vo.x&&vo.x[id]),ovsV=ovs.filter(k=>klB(k)==='ma'||vis(k));
  const ovRaw=k=>{const b=klB(k),p=KL_PRM[b]?klP(k):null,r=b==='ma'?null:XS(k);switch(b){
    case 'sar':return [['SAR',sl(r),'var(--t2)']];
    case 'ma':return _mas.map((n,j)=>['MA'+n,sl(XS('ma',[n])),_mc[j]]);
    case 'ema':return [['EMA'+p[0],sl(r.a),'#7a4fa0'],['EMA'+p[1],sl(r.b),'#2f8f83']];
    case 'boll':return [['BB上',sl(r.u),'var(--kl-bb)'],['BB中',sl(r.m),'var(--kl-bb)',1],['BB下',sl(r.d),'var(--kl-bb)']];
    case 'ichi':return [['轉換',sl(r.t),'var(--kl-c1)'],['基準',sl(r.k),'var(--kl-c2)'],['先行A',sl(r.a),'var(--chart-up)',0,1],['先行B',sl(r.b),'var(--chart-down)',0,1],['遲行',sl(r.c),'var(--kl-c3)',1]];
    case 'dc':return [['DC上',sl(r.u),'var(--kl-c4)'],['DC中',sl(r.m),'var(--kl-c4)',1],['DC下',sl(r.d),'var(--kl-c4)']];
    case 'kc':return [['KC上',sl(r.u),'var(--kl-c5)'],['KC中',sl(r.m),'var(--kl-c5)',1],['KC下',sl(r.d),'var(--kl-c5)']];
    case 'env':return [['ENV上',sl(r.u),'var(--kl-c6)'],['ENV中',sl(r.m),'var(--kl-c6)',1],['ENV下',sl(r.d),'var(--kl-c6)']];}return klOv2(b,p,r,sl);};
  /* 套用個人的顏色與粗細；第 2、3 組在名稱後面帶參數，圖例才分得出是哪一組。通道的上下緣算同一條線 */
  const ovSet=k=>{const b=klB(k),tag=klN(k)>1&&b!=='ema'?`(${klP(k).join(',')})`:'';
    return ovRaw(k).map(([n,a,c,dash,thin,fl],j)=>{const st=b==='ma'?klSt('ma'+_mas[j],0):klSt(k,['boll','dc','kc','env'].includes(b)?(j===1?1:0):j);return [n+tag,a,st.c||c,dash,thin,st.w,fl,b==='ma'?'ma'+_mas[j]:k];});};
  /* 多個疊圖同時畫：線型（均線、EMA、布林、通道、一目）與點狀（SAR）分開；圖例依序列出全部 */
  const _on=k=>ovSet(k).filter(o=>vis(o[7])),ovl=ovsV.filter(k=>klB(k)!=='sar').flatMap(_on),sarL=ovsV.filter(k=>klB(k)==='sar').flatMap(_on),legL=ovl.concat(sarL);
  bars.raw=all.raw;const cmpD=v5CmpNow(bars);   /* 疊加比較（35e） */
  const volMain=!subs.includes('vol');   /* 下方已有成交量窗格時，主圖底部不再重複畫淡色量柱 */
  const sr=((_v5.d||{}).indicators||{}).support_resistance||{},sg=(_v5.d||{}).active_signal;
  /* 停損價是訊號當天的原始價；之後除權息過，還原價 K 線整段下移，兩者不能放在同一張圖 */
  const sgX=!!(sg&&sg.stop_loss&&(((_v5.fm||{}).dividend||{}).records||[]).some(r=>[r.ex_cash,r.ex_stock].some(t=>t&&String(t).slice(0,10)>String(sg.generated_at||'').slice(0,10)&&String(t).slice(0,10)<=all[all.length-1].d)));
  const lv=per==='d'&&!_v5.rp?[[sr.nearest_resistance,'壓','var(--chart-up)'],[sr.nearest_support,'撐','var(--ok)'],[sg&&!sgX&&sg.stop_loss,'損','var(--chart-down)']].filter(x=>x[0]&&isFinite(x[0])):[];
  const db=(vo.t==='ha'?klvX('ha',()=>KLV.ha(all)):all).slice(off,off+N),lnT=['line','area','base'].includes(vo.t);
  const vals=[...(lnT?bars.map(x=>x.c):[...bars.map(x=>x.h),...bars.map(x=>x.l),...(vo.t==='ha'?db.flatMap(x=>[x.h,x.l]):[])]),...legL.filter(o=>o[6]!=='r').flatMap(o=>o[1].filter(v=>v!=null)),...(cmpD.a||[]).filter(v=>v!=null)];
  const lo0=Math.min(...vals),hi0=Math.max(...vals),pad=(hi0-lo0)*.05||1;
  /* 主圖高度 MH（手機 300、桌機依視窗 360～560，可拖曳調整；全螢幕時把剩下的高度都給主圖），YB＝主圖底部座標 */
  const PH=_low?56:vo.s||(_nar?64:92),ST=PH+26,_ex=50+(volMain?42:0)+subs.length*ST,MH=fs?v5FsH(box,_ex,_low?140:240):vo.m?(_nar?Math.min(420,vo.m):vo.m):_nar?300:Math.max(360,Math.min(560,window.innerHeight-440)),YB=12+MH;
  /* 圖例疊在圖內左上角：上方多留它的高度，K 棒與最高價的字不會被蓋住 */
  const _lh=_low?30:_nar?80:72;let lo=Math.max(lo0-pad,lo0>0?lo0*0.5:lo0-pad),hi=hi0+Math.max(pad,(hi0-lo0)*_lh/Math.max(120,MH-_lh));
  /* 對數座標：長區間（例如 5 年）漲幅大時，用比例看比較不失真；價格須為正 */
  const _lg=!!_v5.log&&lo>0,ys=_v5.ys;
  /* 手動縮放價格軸（拖曳右側價格軸）：以自動範圍的中心為準放大縮小，再加上下平移 */
  if(ys){const a=_lg?Math.log(lo):lo,b=_lg?Math.log(hi):hi,c=(a+b)/2+ys.o*(b-a),h=(b-a)/2*ys.s;lo=_lg?Math.exp(c-h):c-h;hi=_lg?Math.exp(c+h):c+h;}
  const LL=_lg?Math.log(lo):0,LH=_lg?Math.log(hi):0;
  const y=_lg?(v=>12+(1-(Math.log(Math.max(v,lo*.1))-LL)/(LH-LL))*MH):(v=>12+(1-(v-lo)/(hi-lo))*MH);
  const yinv=yy=>{const f=1-(yy-12)/MH;return _lg?Math.exp(LL+f*(LH-LL)):lo+f*(hi-lo);};
  /* 畫線用的價→y：不夾在畫面範圍內（錨點在畫面外時斜率才正確） */
  const yd=_lg?(v=>12+(1-(Math.log(v)-LL)/(LH-LL))*MH):y;
  const pd=(a,f)=>{let s='',pen=false;a.forEach((v,i)=>{if(v==null||!isFinite(v)){pen=false;return;}s+=(pen?'L':'M')+cx(i).toFixed(1)+','+f(v).toFixed(1);pen=true;});return s;};
  const vmax=Math.max(...bars.map(x=>x.v))||1;
  /* 刻度取整數級距；價格軸可改成相對畫面第一根收盤的漲跌幅 */
  const pB=vo.pc&&bars[0].c>0?bars[0].c:0,nT=Math.max(3,Math.round(MH/58)),pT=pB?v5Ticks((lo/pB-1)*100,(hi/pB-1)*100,nT):KLV.pt(lo,hi,nT,_lg),pD=KLV.dg(pT);
  const G=pT.map(t=>{const v=pB?pB*(1+t/100):t;return [y(v),pB?v5SP(t,pD):v5F(t,pD)];}).filter(([v])=>v>=16&&v<=YB-4);
  const TT=KLV.tt(bars,cx,_nar?52:64,16,PX-14);
  const bg=`<path d="${G.map(([v])=>`M0 ${v.toFixed(1)}H${PX}`).join(' ')}${TT.filter(t=>t.w>2).map(t=>`M${cx(t.i).toFixed(1)} 12V${YB}`).join(' ')}" class="gl"/>`,mk=klvMarks(all,bars,off,vo,{cx,y,PX,YB,bw});
  let svg=mk.back,axS='',volS='';   /* svg＝主圖範圍內（超出範圍會裁掉）；axS＝價格軸標籤；volS＝主圖下方的淡色量柱 */
  ovsV.filter(k=>klB(k)==='boll').forEach(k=>{const r=XS(k);svg+=klBand(sl(r.u),sl(r.d),cx,y,klSt(k,0).c||'var(--kl-bb)',.08);});
  /* 通道底色（唐奇安、肯特納）與一目雲帶（先行帶 A 在上＝上漲色、B 在上＝下跌色，半透明） */
  [['dc','var(--kl-c4)'],['kc','var(--kl-c5)']].forEach(([k,col])=>{ovsV.filter(id=>klB(id)===k).forEach(id=>{const r=XS(id);svg+=klBand(sl(r.u),sl(r.d),cx,y,klSt(id,0).c||col,.06);});});
  if(ovsV.includes('ichi')){const r=XS('ichi');svg+=klCloud(sl(r.a),sl(r.b),cx,y);}
  /* 最新價橫線：價格軸上標出最新收盤（顏色依與前一根比漲跌，TradingView 式）；和壓力／支撐／停損一起排，不互相重疊 */
  const _lc=all[all.length-1].c,_pc=all.length>1?all[all.length-2].c:null;
  const lv2=[...lv.map(([v,t,c])=>[v,t,c,v5F(v,v>=100?0:1),'5 4']),[_lc,'',_pc==null||_lc===_pc?'var(--t2)':_lc>_pc?'var(--chart-up)':'var(--chart-down)',pB?v5SP((_lc/pB-1)*100,1):v5F(_lc,_lc>=1000?0:_lc>=100?1:2),'2 3']];
  {const tg=lv2.filter(([v])=>v>=lo&&v<=hi).map(([v,t,c,tx,da])=>({v,t,c,tx,da,yy:y(v),ty:y(v)})).sort((a,b)=>a.yy-b.yy);
   for(let i=1;i<tg.length;i++)if(tg[i].ty-tg[i-1].ty<18)tg[i].ty=tg[i-1].ty+18;   // 兩個價位太近就往下錯開
   for(let i=tg.length-1,mx=YB+4;i>=0;i--){if(tg[i].ty>mx)tg[i].ty=mx;mx=tg[i].ty-18;}   // 錯開後超出圖底就整串往上推，不被裁切（第三方 M5）
   /* 標籤字寬用實際字元估（中文約 9.5px、數字逗號約 5.7px）；超過框寬 52px 才壓縮，字不會跑出底色框 */
   const tw=t=>[...t].reduce((a,ch)=>a+(/[\u3000-\u9fff\uff00-\uffef]/.test(ch)?10.5:6.3),0);   // 等寬字型 10.5px：中文一格 10.5、其他 6.3
   tg.forEach(g=>{const lab=(g.t?g.t+' ':'')+g.tx;svg+=`<path d="M0 ${g.yy.toFixed(1)}H${PX}" style="stroke:${g.c};stroke-dasharray:${g.da}" class="nv"/>`;axS+=`<g data-ky="${g.ty.toFixed(1)}"><rect x="${W-58}" y="${(g.ty-8).toFixed(1)}" width="56" height="16" rx="4" style="fill:${g.c}"/><text x="${W-30}" y="${(g.ty+3.5).toFixed(1)}" text-anchor="middle"${tw(lab)>52?' textLength="52" lengthAdjust="spacingAndGlyphs"':''} class="kt" style="fill:#fff">${lab}</text></g>`;});
   axS+=G.filter(([v])=>!tg.some(g=>Math.abs(g.ty-v)<14)).map(([v,t])=>`<text data-ky="${v.toFixed(1)}" x="${PX+6}" y="${(v+4).toFixed(1)}" text-anchor="start">${t}</text>`).join('');}
  svg+=klvPrice(vo.t,db,off?all[off-1].c:null,{cx,bw,y,YB,PX});
  if(volMain){const P={u:'',d:''};bars.forEach((x,i)=>{const vh=x.v/vmax*44;P[kUp(x.o,x.c,i?bars[i-1].c:off?all[off-1].c:null)?'u':'d']+=`M${(cx(i)-bw/2).toFixed(1)} ${(YB+62-vh).toFixed(1)}h${bw.toFixed(1)}v${vh.toFixed(1)}h-${bw.toFixed(1)}Z`;});
    volS=`<path d="${P.u}" style="fill:var(--chart-up);opacity:.28"/><path d="${P.d}" style="fill:var(--chart-down);opacity:.28"/>`;}
  svg+=ovl.map(([n,a,c,dash,thin,w])=>`<path d="${dash===2?klStep(a,cx,y):pd(a,y)}" style="fill:none;stroke:${c};stroke-width:${w||(thin?1:1.5)}${dash===1?';stroke-dasharray:4 3':''}" class="nv"/>`).join('')
    +ovl.filter(o=>o[6]==='r'&&o[1][N-1]!=null).map(([n,a,c])=>`<text x="${PX-4}" y="${(y(a[N-1])-4).toFixed(1)}" text-anchor="end" class="kd kl-hl" style="fill:${c}">${n}</text>`).join('')
    +(cmpD.a?`<path d="${pd(cmpD.a,y)}" style="fill:none;stroke:var(--ink);stroke-width:1.6;stroke-dasharray:6 3" class="nv"/>`:'')
    +sarL.map(([n,a,c])=>`<path d="${a.map((v,i)=>v==null?'':`M${(cx(i)-1.6).toFixed(1)} ${y(v).toFixed(1)}a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0 -3.2 0`).join('')}" style="fill:${c}"/>`).join('');
  svg=bg+`<g clip-path="url(#v5-drc)">${svg}</g>${mk.front}`+axS+volS;
  // ★ 2026-11-11 P2-D B06（事件定位）：日 K 標本檔訊號事件（全為真實紀錄，無資料即不畫）。
  //   ▲/▼＝訊號日（多/空；價格＝訊號日收盤，來源：系統訊號紀錄）；◆＝結案日（依結算規則）。
  //   放在 hit 層之上才能 hover 出 <title> 定義；只佔小點、不擋十字線操作。
  let evSvg='',evn=0;
  try{if(per==='d'){
    const hist=(_v5.d&&_v5.d.signal_history)||[];
    const di={};bars.forEach((x,i)=>{di[x.d]=i;});
    /* 12/06 前端檢查：訊號根據的收盤日（盤前訊號＝前一日）若是週末或假日，取該日以前最後一根日 K（例如週一盤前訊號→上週五），
       原本直接找日曆前一天（週日）找不到 K 棒，週一的訊號就不畫 */
    const x8RefBar=s=>{const d=x8RefDate(s);if(!d)return null;if(di[d]!=null)return di[d];let k=null;for(let i=0;i<bars.length&&bars[i].d<=d;i++)k=i;return k;};
    const RES={tp1:'達目標 1',tp2:'達目標 2',tp3:'達目標 3',sl:'停損',expired:'到期出場',unfilled:'未成交'};
    const evs=[];
    hist.forEach(h=>{
      const i0=x8RefBar(h.generated_at);
      if(i0!=null)evs.push({i:i0,kind:'sig',h});
      const d1=String(h.exit_date||'').slice(0,10);
      if(di[d1]!=null&&h.result&&h.result!=='pending')evs.push({i:di[d1],kind:'exit',h});
    });
    evn=evs.length;
    evSvg=evs.map(e=>{
      const b=bars[e.i],x=cx(e.i),buy=e.h.direction==='buy';
      if(e.kind==='sig'){
        const yy=buy?Math.min(YB+54,y(b.l)+10):Math.max(18,y(b.h)-10);
        const tip=v5E(`${buy?'做多':'做空'}訊號 ${b.d}　評分 ${e.h.score??'—'}　價格 ${v5F(e.h.current_price)}＝訊號日收盤（來源：系統訊號紀錄）`);
        return `<path d="M${(x-4.5).toFixed(1)} ${(buy?yy+7:yy-7).toFixed(1)}H${(x+4.5).toFixed(1)}L${x.toFixed(1)} ${yy.toFixed(1)}Z" style="fill:${buy?'var(--chart-up)':'var(--chart-down)'}"><title>${tip}</title></path>`;
      }
      const yy=Math.max(18,y(b.h)-10);
      const tip=v5E(`${e.h.exit_estimated?(e.h.exit_estimated==='locked'?`估算取價日 ${String(e.h.exit_date||'').slice(0,10)}（一價鎖死無法成交，寬限期滿後以這天收盤價估算結算，不是實際出清日）`:`最後可得價格日 ${String(e.h.exit_date||'').slice(0,10)}（資料停更：以這天收盤價估算結算，不是實際出清日）`):`最後出場日 ${String(e.h.exit_date||'').slice(0,10)}（部位在這天全部出清）`}　整筆結果：${e.h.result==='sl'&&+e.h.pnl_pct>0?'停損觸發出場（費後淨獲利）':(RES[e.h.result]||e.h.result)}；分批出場可能跨日，損益為整筆費後合計（來源：訊號結算紀錄）`);
      return `<rect x="${(x-3.5).toFixed(1)}" y="${(yy-3.5).toFixed(1)}" width="7" height="7" transform="rotate(45 ${x.toFixed(1)} ${yy.toFixed(1)})" style="fill:var(--t2)"><title>${tip}</title></rect>`;
    }).join('');
  }}catch(e){evSvg='';evn=0;}   // 事件層失敗絕不影響主圖
  // 除權息日（日 K）：來源為 FinMind 股利紀錄的除息／除權交易日；K 線若為還原價，除權息當天不會出現缺口，標記讓使用者知道這天有發生
  let dvSvg='',dvN=0;
  try{if(per==='d'){
    const di={};bars.forEach((x,i)=>{di[x.d]=i;});
    const recs=(((_v5.fm||{}).dividend||{}).records)||[];dvN=recs.length;
    const ev={};   // 日期 → 該日的除息／除權說明（同一天兩者都有就合併成一個「權息」標記，不疊在一起）
    recs.forEach(r=>{[[r.ex_cash,'息',`除息　現金股利 ${v5U(r.cash,2,'元')}`],[r.ex_stock,'權',`除權　股票股利 ${v5U(r.stock,2,'元')}`]].forEach(([dt,t,tip])=>{
      if(!dt)return;const k=String(dt).slice(0,10);(ev[k]=ev[k]||{t:new Set(),tip:[]}).t.add(t);ev[k].tip.push(`${tip}（${r.period||''}）`);});});
    const pts=Object.keys(ev).sort().map(k=>{const i=di[k];return i==null?null:{x:cx(i),t:new Set(ev[k].t),tip:ev[k].tip.map(z=>`${k} ${z}`)};}).filter(Boolean),cl=[];
    const wOf=c=>c.t.size>1?24:14;
    pts.forEach(q=>{const c=cl[cl.length-1];if(c&&q.x-c.x<(wOf(c)+wOf(q))/2+3){q.t.forEach(z=>c.t.add(z));c.tip.push(...q.tip);c.n++;}else cl.push(Object.assign(q,{n:1}));});   // 間距不夠就併成一個，提示列出全部日期
    cl.forEach(c=>{const t=c.t.size>1?'權息':[...c.t][0],w=wOf(c);
      dvSvg+=`<g><rect x="${(c.x-w/2).toFixed(1)}" y="${YB+3}" width="${w}" height="13" rx="3" style="fill:var(--s2);stroke:var(--line2)"/><text x="${c.x.toFixed(1)}" y="${YB+12.5}" text-anchor="middle" class="kd" style="fill:var(--t2)">${t}</text><title>${v5E(`除權息交易日${c.n>1?`（${c.n} 筆，畫面太擠合併顯示）`:''}：${c.tip.join('；')}（來源：FinMind 股利資料）`)}</title></g>`;});
  }}catch(e){dvSvg='';}
  // 副圖（最多 3 個，由上往下堆疊；全部用畫面上那一段的 K 棒；刻度依可見範圍自動調整）。圖例 sleg＝[名稱, 逐根數值, 顏色, 格式]：十字線移到哪一根就顯示那一根的值
  const barsAt=(a,f,mid)=>a.map((v,i)=>v==null?'':`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${Math.min(f(v),mid).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.abs(f(v)-mid).toFixed(2)}" style="fill:${v>=0?'var(--chart-up)':'var(--chart-down)'};opacity:.75"/>`).join('');
  const guide=(v,t)=>`<path d="M0 ${v.toFixed(1)}H${PX}" class="gd"/><text x="${PX+6}" y="${(v+3).toFixed(1)}" text-anchor="start">${t}</text>`;
  const hiLo=(f,lo,hi,t)=>hi>lo?guide(f(hi),t(hi))+guide(f(lo),t(lo)):guide(f(lo),t(lo));   /* 自動縮放的副圖一定標出高低值 */
  const last=a=>{for(let i=a.length-1;i>=0;i--)if(a[i]!=null)return a[i];return null;};
  const ln0=(a,f,c,w)=>`<path d="${pd(a,f)}" style="fill:none;stroke:${c};stroke-width:${w||1.3}" class="nv"/>`;
  const nn=a=>a.filter(v=>v!=null&&isFinite(v));
  const F2=v=>v5F(v),F1=v=>v5F(v,1),F0=v=>v5F(v,0),F3=v=>v5F(v,3);
  const pane=(id,s0,s1)=>{const sub=klB(id),XS=k=>v5KlX(all,k===sub?id:k),sh=s1-s0,mid=(s0+s1)/2,p=KL_PRM[sub]?klP(id):[],pj=p.join(',');let sb='',sname='',sleg=[],li=0;const lc=new Map();
    /* 依畫線順序套用個人的顏色與粗細，圖例用同一個顏色 */
    const ln=(a,f,c)=>{const st=klSt(id,li++),col=st.c||c;lc.set(a,col);return ln0(a,f,col,st.w);};
    /* 以 0 為中線、依可見範圍最大絕對值縮放；0～100 類指標固定刻度 */
    const zc=(...arr)=>{const mm=Math.max(...arr.flatMap(a=>nn(a).map(Math.abs)))||1;return v=>mid-v/mm*(sh/2-4);},f100=v=>s1-v/100*sh;
    if(sub==='macd'){const M=XS('macd'),a=sl(M.dif),b=sl(M.dea),o=sl(M.osc),f=zc(a,o);sb=guide(mid,'0')+barsAt(o,f,mid)+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname=`MACD (${pj})`;sleg=[['DIF',a,'var(--ink)',F2],['DEA',b,'var(--amber)',F2],['OSC',o,'var(--chart-up)',F2]];}
    else if(sub==='kd'){const M=XS('kd'),a=sl(M.K),b=sl(M.D),f=f100;sb=guide(f(80),'80')+guide(f(20),'20')+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname=`KD (${pj})`;sleg=[['K',a,'var(--ink)',F1],['D',b,'var(--amber)',F1]];}
    else if(sub==='rsi'){const M=XS('rsi'),a=sl(M.a),b=sl(M.b),f=f100;sb=guide(f(70),'70')+guide(f(30),'30')+ln(a,f,'var(--ink)')+ln(b,f,'var(--acc)');sname='RSI';sleg=[['RSI'+p[0],a,'var(--ink)',F1],['RSI'+p[1],b,'var(--acc)',F1]];}
    else if(sub==='dmi'){const M=XS('dmi'),q=sl(M.p),n=sl(M.n),a=sl(M.a),mm=Math.max(40,...nn(q),...nn(n),...nn(a)),f=v=>s1-2-v/mm*(sh-6);sb=guide(f(20),'20')+guide(f(40),'40')+ln(q,f,'var(--chart-up)')+ln(n,f,'var(--chart-down)')+ln(a,f,'var(--ink)');sname=`DMI (${pj})`;sleg=[['+DI',q,'var(--chart-up)',F1],['−DI',n,'var(--chart-down)',F1],['ADX',a,'var(--ink)',F1]];}
    else if(sub==='wr'){const a=sl(XS('wr')),f=v=>s0+2+(-v)/100*(sh-4);sb=guide(f(-20),'−20')+guide(f(-80),'−80')+ln(a,f,'var(--ink)');sname=`威廉指標 %R (${pj})`;sleg=[['%R',a,'var(--ink)',F1]];}
    else if(sub==='bias'){const a=sl(XS('bias')),f=zc(a);sb=guide(mid,'0%')+barsAt(a,f,mid);sname=`乖離率 (${pj})`;sleg=[['BIAS'+p[0],a,'var(--chart-up)',v=>v5FP(v)]];}
    else if(sub==='cci'){const a=sl(XS('cci')),mm=Math.max(150,...nn(a).map(Math.abs)),f=v=>mid-v/mm*(sh/2-4);sb=guide(f(100),'100')+guide(mid,'0')+guide(f(-100),'−100')+ln(a,f,'var(--ink)');sname=`CCI (${pj})`;sleg=[['CCI',a,'var(--ink)',F1]];}
    else if(sub==='psy'){const a=sl(XS('psy')),f=v=>s1-2-v/100*(sh-4);sb=guide(f(75),'75')+guide(f(25),'25')+ln(a,f,'var(--ink)');sname=`心理線 PSY (${pj})`;sleg=[['PSY',a,'var(--ink)',F1]];}
    else if(sub==='atr'){const a=sl(XS('atr')),v=nn(a),lo1=Math.min(...v),hi1=Math.max(...v),rg=(hi1-lo1)||1,f=x=>s1-4-(x-lo1)/rg*(sh-8);sb=v.length?hiLo(f,lo1,hi1,F2)+ln(a,f,'var(--ink)'):'';sname=`真實波幅 ATR (${pj})`;sleg=[['ATR',a,'var(--ink)',F2],['佔收盤',a.map((x,i)=>x!=null&&bars[i]&&bars[i].c?x/bars[i].c*100:null),'var(--t3)',x=>v5FP(x,2)]];}
    else if(sub==='obv'){const a=sl(XS('obv')),v=nn(a),lo1=Math.min(...v),hi1=Math.max(...v),rg=(hi1-lo1)||1,f=x=>s1-4-(x-lo1)/rg*(sh-8);sb=v.length?hiLo(f,lo1,hi1,x=>Math.abs(x)>=1e5?v5F(x/1e4,0)+'萬':F0(x))+ln(a,f,'var(--ink)'):'';sname='能量潮 OBV（張）';sleg=[['OBV',a,'var(--ink)',F0]];}
    /* 2026-12-24 K1 新副圖 */
    else if(sub==='srsi'){const M=XS('srsi'),a=sl(M.K),b=sl(M.D),f=f100;sb=guide(f(80),'80')+guide(f(20),'20')+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname=`StochRSI (${pj})`;sleg=[['K',a,'var(--ink)',F1],['D',b,'var(--amber)',F1]];}
    else if(sub==='mfi'){const a=sl(XS('mfi')),f=f100;sb=guide(f(80),'80')+guide(f(20),'20')+ln(a,f,'var(--ink)');sname=`資金流量 MFI (${pj})`;sleg=[['MFI',a,'var(--ink)',F1]];}
    else if(sub==='roc'){const a=sl(XS('roc')),f=zc(a);sb=guide(mid,'0%')+ln(a,f,'var(--ink)');sname=`變動率 ROC (${pj})`;sleg=[['ROC',a,'var(--ink)',v=>v5FP(v)]];}
    else if(sub==='trix'){const M=XS('trix'),a=sl(M.t),b=sl(M.s),f=zc(a,b);sb=guide(mid,'0')+ln(a,f,'var(--ink)')+ln(b,f,'var(--amber)');sname=`TRIX (${pj})`;sleg=[['TRIX',a,'var(--ink)',F3],['訊號',b,'var(--amber)',F3]];}
    else if(sub==='aroon'){const M=XS('aroon'),u=sl(M.u),d=sl(M.d),f=v=>s1-2-v/100*(sh-4);sb=guide(f(70),'70')+guide(f(30),'30')+ln(u,f,'var(--chart-up)')+ln(d,f,'var(--chart-down)');sname=`Aroon (${pj})`;sleg=[['上',u,'var(--chart-up)',F1],['下',d,'var(--chart-down)',F1]];}
    else if(sub==='pb'){const a=sl(XS('pb')),v=nn(a),lo1=Math.min(0,...v),hi1=Math.max(1,...v),f=x=>s1-4-(x-lo1)/(hi1-lo1)*(sh-8);sb=guide(f(1),'1')+guide(f(0),'0')+ln(a,f,'var(--ink)');sname=`布林 %B (${pj})`;sleg=[['%B',a,'var(--ink)',F2]];}
    else if(sub==='bbw'){const a=sl(XS('bbw')),v=nn(a),lo1=Math.min(...v),hi1=Math.max(...v),rg=(hi1-lo1)||1,f=x=>s1-4-(x-lo1)/rg*(sh-8);sb=v.length?hiLo(f,lo1,hi1,x=>v5FP(x,1))+ln(a,f,'var(--ink)'):'';sname=`布林帶寬 BBW (${pj})`;sleg=[['BBW',a,'var(--ink)',v=>v5FP(v)]];}
    else if(sub!=='vol')({sb,sname,sleg}=klPane2(sub,{XS,sl,s0,s1,mid,sh,ln,barsAt,guide,zc,f100,nn,p,pj,bars,PX})||{sb,sname,sleg});   /* 第二批副圖在 35g */
    else{const vv=bars.map(x=>x.v),mv=sl(XS('mv5')),f=v=>s1-v/vmax*(sh-4);sb=bars.map((x,i)=>`<rect x="${(cx(i)-bw/2).toFixed(1)}" y="${f(x.v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(s1-f(x.v)).toFixed(1)}" style="fill:${kUp(x.o,x.c,i?bars[i-1].c:off?all[off-1].c:null)?'var(--chart-up)':'var(--chart-down)'};opacity:.75"/>`).join('')+ln(mv,f,'var(--acc)');sname='成交量（張）';sleg=[['量',vv,i=>bars[i]&&!kUp(bars[i].o,bars[i].c,i?bars[i-1].c:off?all[off-1].c:null)?'var(--chart-down)':'var(--chart-up)',F0],['MV5',mv,'var(--acc)',F0]];}
    sleg.forEach(x=>{if(lc.has(x[1]))x[2]=lc.get(x[1]);});
    return {sb,sname,sleg};};
  /* 版面：主圖價格 12–252；主圖量柱 270–314（副圖有成交量時不畫，副圖往上提）；每個副圖＝標題列 20＋圖 92＋間隔 6 */
  const D0=volMain?YB+66:YB+24,panes=subs.map((k,j)=>{const yd=D0+j*ST,s0=yd+20,s1=s0+PH;return Object.assign({k,yd,s0,s1},pane(k,s0,s1));});
  const yB=panes.length?panes[panes.length-1].s1:D0-6,yDate=yB+16,Ht=yB+20;
  const paneLegAt=(P,i)=>`<tspan style="fill:var(--ink);font-weight:500">${v5E(P.sname)}</tspan>`+P.sleg.map(([n,a,c,fm])=>`<tspan dx="10" style="fill:var(--t3)">${v5E(n)} </tspan><tspan style="fill:${typeof c==='function'?c(i):c};font-weight:500">${a[i]==null?'—':v5E(fm(a[i]))}</tspan>`).join('');
  panes.forEach((P,j)=>{svg+=`<path d="M0 ${P.yd}H${PX}" style="stroke:var(--line2)" class="nv"/><text id="v5-sl${j}" x="4" y="${P.yd+14}">${paneLegAt(P,N-1)}</text>`+P.sb;});
  const _yr=bars.length&&bars[0].d.slice(0,4)!==bars[bars.length-1].d.slice(0,4);   // 跨年就帶年份，避免 01/05 分不出是哪一年
  /* 12/27：時間軸標在年、季、月、週的起點（KLV.tt），不再平均切割 */
  svg+=TT.map(t=>`<text data-kx="${cx(t.i).toFixed(1)}" x="${cx(t.i).toFixed(1)}" y="${yDate}" text-anchor="middle"${t.w===5?' class="kl-yr"':''}>${KLV.tl(bars[t.i].d,t.w,per)}</text>`).join('');
  // 圖例：預設顯示畫面最右一根；十字線移動時改顯示游標那一根（開高低收、漲跌、各指標同一天）
  const dlab=d=>per==='q'?`${d.slice(0,4)} Q${Math.ceil(+d.slice(5,7)/3)}`:per==='m'?d.slice(0,7).replace('-','/'):(N>130||_yr?d.replace(/-/g,'/'):d.slice(5).replace('-','/'));
  /* 12/27：圖例就是控制台：每一組一顆按鈕，點了可以隱藏、調整、移除；隱藏的留灰色名稱。均線後面的箭頭＝比前一根高或低 */
  const lgs=ovs.flatMap(k=>klB(k)==='ma'?_mas.map(n=>['ma'+n,'MA'+n]):[[k,((KL_OVS.find(x=>x[0]===klB(k))||[])[1]||k)+(klN(k)>1?`(${klP(k).join(',')})`:'')]]);
  const legAt=i=>{const mx=(_nar||_low)&&!_v5._lgAll&&lgs.length>3?3:lgs.length,up=(id,a)=>{if(!/^ma\d/.test(id)||a[i]==null)return '';const p=XS('ma',[+id.slice(2)])[off+i-1];return p==null||p===a[i]?'':`<em class="${a[i]>p?'up':'down'}">${a[i]>p?'▲':'▼'}</em>`;};
    return lgs.slice(0,mx).map(([id,nm])=>{const L=legL.filter(o=>o[7]===id&&!(o[6]==='r'&&o[0]!=='樞紐')&&!(o[0].startsWith('超級趨勢')&&o[1][i]==null)),off_=!vis(id);
      return `<button type="button" class="kl-lg${off_?' off':''}" data-l="${id}" onclick="klLgMenu(this)" aria-haspopup="menu" title="${off_?'已隱藏，點一下可以打開':'隱藏、調整、移除'}">${off_||!L.length?nm:L.map(([n,a,c])=>`<span><i style="background:${c}"></i>${n} <b>${v5F(a[i])}</b>${up(id,a)}</span>`).join('')}</button>`;}).join('')
      +(mx<lgs.length?`<button type="button" class="kl-lg" onclick="_v5._lgAll=1;v5Chart()" aria-label="顯示全部圖例">＋${lgs.length-mx}</button>`:_nar&&_v5._lgAll&&lgs.length>3?`<button type="button" class="kl-lg" onclick="_v5._lgAll=0;v5Chart()">收合</button>`:'')
      +`<button type="button" class="kl-lg kl-lga" onclick="v5KliOpen()" aria-label="新增指標" title="新增指標">＋</button>`+cmpD.leg(i)+mk.leg(i);};
  const slegAt=i=>{panes.forEach((P,j)=>{const el=document.getElementById('v5-sl'+j);if(el)el.innerHTML=paneLegAt(P,i);});return '';};
  const _wd=d=>per==='d'?' 週'+'日一二三四五六'[new Date(d+'T00:00:00Z').getUTCDay()]:'';
  const ib=(i,all_)=>{const x=bars[i],pv=off+i>0?all[off+i-1].c:null,ch=pv!=null?x.c-pv:null,cc=ch==null||ch===0?'':ch>0?'up':'down',hc=v=>pv==null||v===pv?'':v>pv?'up':'down';   /* 高低和前一根收盤比，不是固定一紅一綠 */
    if(_nar&&!all_)return `<span>收 <b>${v5F(x.c)}</b></span>${ch==null?'':`<span><b class="${cc}">${v5S(ch,2)}（${v5SP(ch/pv*100,2)}）</b></span>`}<span>量 <b>${v5F(x.v,0)}</b> 張</span>`;
    return `<span>${v5E(dlab(x.d))}</span><span>開 <b>${v5F(x.o)}</b></span><span>高 <b class="${hc(x.h)}">${v5F(x.h)}</b></span><span>低 <b class="${hc(x.l)}">${v5F(x.l)}</b></span><span>收 <b>${v5F(x.c)}</b></span>${ch==null?'':`<span><b class="${cc}">${v5S(ch,2)}（${v5SP(ch/pv*100,2)}）</b></span>`}${volMain||subs.some(k=>klB(k)==='vol')?'':`<span>量 <b>${v5F(x.v,0)}</b> 張</span>`}`;};   /* 下面已經有成交量圖就不重複印 */
  const unit={d:'個交易日',w:'週',m:'個月',q:'季'}[per],pn={d:'日 K',w:'週 K',m:'月 K',q:'季 K'}[per];
  /* 副標題固定短字，拖曳時不會換行把圖往下推；日期範圍改放圖的下方 */
  const plab=`${pn}　${v5PxN(all.raw)}${_lg?'　對數座標':''}`,drng=`${bars[0].d.replace(/-/g,'/')}–${bars[N-1].d.replace(/-/g,'/')}，${N} ${unit}`;
  const mt=document.getElementById('v5-chart-mt'),h2=card&&card.querySelector('.o-ch h2'),inf0=(_v5.d||{}).info||{},_ra=all[all.length-1],_rb=all[all.length-2],inf=_v5.rp?{name:inf0.name,code:inf0.code,quote_date:_ra.d,close:_ra.c,change_pct:_rb&&_rb.c>0?(_ra.c/_rb.c-1)*100:null}:inf0;   /* 回放時標題也只用那一天為止的資料 */
  if(mt)mt.textContent=fs?`${_v5.rp?'回放到 ':''}${String(inf.quote_date||'').replace(/-/g,'/')||'—'}　${plab}`:plab;
  /* 全螢幕看不到頁首：標題改成是哪一檔、現在多少 */
  if(h2)h2.innerHTML=fs?`${v5E(inf.name||'—')} <small>${v5E(inf.code||'')}</small> <b>${v5F(inf.close)}</b> <small class="${v5C(inf.change_pct)}">${v5SP(inf.change_pct,2)}</small>`:'技術線圖';
  _v5._N=n0;_v5._tot=all.length;
  const RG={d:[[_mo(1),'1月'],[_mo(3),'3月'],[_mo(6),'半年'],[_mo(12),'1年'],[_mo(36),'3年'],[0,'全部']],w:[[26,'半年'],[52,'1年'],[156,'3年'],[0,'全部']],m:[[24,'2年'],[60,'5年'],[0,'全部']],q:[[0,'全部']]}[per].filter(([n])=>!n||n<all.length);
  const rgCur=_v5.zn==null?defN:_v5.zn>=all.length?0:_v5.zn;
  const btn=(on,lab,fn,ti,dis)=>`<button type="button" class="${on?'on':''}" onclick="${fn}"${ti?` title="${ti}" aria-label="${ti}"`:''}${dis?' disabled':''}>${lab}</button>`;
  const sel=(lab,aria,fn,items,cur)=>`<label class="r-sel"><span>${lab}</span><select onchange="${fn}" aria-label="${aria}">${items.map(([k,n])=>`<option value="${k}"${String(k)===String(cur)?' selected':''}>${n}</option>`).join('')}</select></label>`;
  /* 12/27 站主：「不要讓人家看得太眼花繚亂，有需要再去新增」→ 上面一列只留週期、圖形、指標、畫線、設定；
     區間和縮放放在圖的下面；回放、比較、範本、跳到日期收進「設定」；副圖的調整與移除放在各副圖標題右邊。 */
  const kliBtn=`<div class="r-tl"><button type="button" class="kli-open" onclick="v5KliOpen()" aria-haspopup="dialog" title="加入技術指標，調整參數">指標</button><button type="button" class="kl-drb${_dr.open?' on':''}" aria-pressed="${_dr.open}" onclick="v5DrOpen()" title="在圖上畫趨勢線、水平線等">畫線</button><button type="button" onclick="klvOpen()" aria-haspopup="dialog" title="價格軸、圖上標示、比較、回放、範本">設定</button><button type="button" class="kl-fsb${fs?' on':''}" aria-pressed="${fs}" onclick="v5Fs()" aria-label="${fs?'離開全螢幕':'全螢幕'}" title="${fs?'離開全螢幕':'全螢幕'}">${fs?'離開':`<svg class="kl-ico" viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`}</button></div>`;
  const zoom=`<div class="r-tl">${btn(0,'－','v5Zoom(1.5)','拉遠（多看幾根）',n0>=all.length)}${btn(0,'＋','v5Zoom(1/1.5)','拉近（少看幾根）',n0<=10)}</div>`;
  /* 2026-12-24 P0-1：選到的區間按鈕直接印該區間的漲跌（同一份還原價，最新一根對 n 根之前；「全部」對第一根）。
     算不出（缺價、基準為 0）就不印，不補值。 */
  const _rgRet=n=>{if(all.raw)return null;const L=all.length,a=all[L-1]&&all[L-1].c,b0=n?all[L-1-n]:all[0],b=b0&&b0.c;
    return (a!=null&&b!=null&&isFinite(a)&&isFinite(b)&&b>0&&L>1)?(a/b-1)*100:null;};
  const _rgLab=(n,t)=>{const r=_rgRet(n);return r==null?t:`${t}<span class="rg-r ${v5C(r)}">${v5SP(r,1)}</span>`;};
  const ctl=v5Tl('per',KL_PER,per)+(_nar?'':sel('圖形','圖形種類',"klvSet('t',this.value)",KL_TYPES,vo.t))+kliBtn;
  const foot=`<div class="r-tl" role="group" aria-label="顯示區間" title="${all.raw?'目前只有未還原股價，不計算區間漲跌':'區間漲跌用還原價計算，含除權息'}">${RG.map(([n,t])=>btn(rgCur===n,rgCur===n&&!_nar?_rgLab(n,t):t,`v5Rng(${n})`)).join('')}</div>${_nar?'':`<span class="kl-dr">${v5E(drng)}</span>`}${zoom}`,ftEl=document.getElementById('v5-foot');if(ftEl)ftEl.innerHTML=foot;
  document.querySelectorAll('.v5-ctl').forEach(c=>c.innerHTML=ctl);
  const more=n0<all.length,hint=_nar?'左右滑動平移，兩指縮放，點一下或長按看數值，長按後左右拖可以一根一根看':'拖曳平移，Ctrl／⌘＋滾輪縮放，Shift＋滾輪左右移動，拖曳價格軸或日期列可以拉長壓扁，雙擊回預設';
  const top=`<span id="v5-ibx" style="display:contents">${ib(N-1)}</span><i class="kl-br"></i><span id="v5-ovl" style="display:contents">${legAt(N-1)}</span>`,bot=hint,fl=`${_v5.zend>mg||_v5.zend<0?`<button type="button" class="kl-fl kl-now" style="top:${YB-44}px;right:${W-PX+8}px" onclick="v5Latest()">回到最新 ›</button>`:''}${ys?`<button type="button" class="kl-fl kl-au" style="top:${YB-34}px" onclick="klvAuto()" title="價格軸恢復自動範圍">自動</button>`:''}`;
  /* 圖上記號和操作方式的說明放在「設定」最下面，圖上不再重複印 */
  _v5._note=[sgX&&per==='d'&&!_v5.rp?`停損 ${v5F(sg.stop_loss)} 是除權息前的價位，和還原價 K 線不同基準，圖上不畫`:'',evn?'三角形為訊號日，菱形為結案日（點選看定義）':'',dvSvg?`息／權＝除息／除權日（近 ${dvN} 次股利紀錄）`:'',subHid.length?`${subHid.map(k=>(KL_SUBS.find(x=>x[0]===klB(k))||[])[1]||k).join('、')} 只在桌機顯示`:'',hint].filter(Boolean);
  const pf=v=>v5F(v,hi>1000?0:hi>100?1:2);
  _v5._r={MH,PH,axf:pB?v=>v5SP((v/pB-1)*100,2):pf,N,n0,mg,NS,wd:_wd,W,PX,cx,ib,legAt,slegAt,dlab,bars,yinv,pf,more,tot:all.length,all,off,yd,Ht,YB,panes:panes.map(P=>[P.s0,P.s1])};
  /* 2026-12-03（參考 TradingView 的操作）：圖已存在且寬度沒變時，只換圖形內容；操作層（滑鼠／觸控／鍵盤）保留，
     拖曳與兩指縮放途中不會因為重畫而中斷，也不必每次重掛監聽 */
  /* 分隔條：主圖下緣調主圖高度、副圖下緣調副圖高度。滑鼠整條都能拖，觸控只有中間的握把，不擋頁面捲動 */
  const hds=[...(fs?[]:[[0,panes.length?panes[0].yd:yB+2]]),...panes.map((P,j)=>[j+1,j+1<panes.length?panes[j+1].yd:P.s1+2])].map(([j,yy])=>`<rect data-j="${j}" data-y="${yy}" x="0" y="${yy-4}" width="${PX}" height="8" class="kl-hd"/><rect x="${(PX/2-16).toFixed(1)}" y="${yy-1.5}" width="32" height="3" rx="1.5" class="kl-hg"/><rect data-j="${j}" data-y="${yy}" data-t="1" x="${(PX/2-36).toFixed(1)}" y="${yy-10}" width="72" height="20" class="kl-hd kl-ht"/>`).join('');
  /* 副圖標題右邊：調整、移除 */
  const pBtn=(x,yy,fn,lab,d)=>`<g role="button" tabindex="0" class="kl-pb" aria-label="${lab}" onclick="${fn}" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();event.stopPropagation();${fn}}"><title>${lab}</title><rect x="${x-13}" y="${yy-2}" width="27" height="25"/><path d="${d}" transform="translate(${x-6} ${yy+4})"/></g>`;
  const hdx=hds+panes.map((P,j)=>{const n=(KL_SUBS.find(x=>x[0]===klB(P.k))||[])[1]||'';return `<g role="button" tabindex="0" class="kl-pt" data-j="${j}" aria-label="換掉 ${n}" onclick="klSubMenu(this,${j})" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();event.stopPropagation();klSubMenu(this,${j})}"><title>點一下換成別的指標</title><rect x="0" y="${P.yd-1}" width="${Math.min(PX-20,Math.round([...P.sname].reduce((a,ch)=>a+(/[\u3000-\u9fff]/.test(ch)?11:6.6),18)))}" height="24" rx="4"/></g>`+pBtn(PX+16,P.yd,`v5KliOpen('${P.k}')`,`調整 ${n}`,'M0 3H6M9 3H12M0 9H3M6 9H12M7.5 1.3V4.7M4.5 7.3V10.7')+pBtn(PX+43,P.yd,`v5SubDel(${j})`,`移除 ${n}`,'M2 2 10 10M10 2 2 10');}).join('');
  let sv=box.querySelector('svg.r-kx');
  if(sv&&+sv.dataset.w===W&&+sv.dataset.h===Ht){
    document.getElementById('v5-g').innerHTML=svg;document.getElementById('v5-hds').innerHTML=hdx;document.getElementById('v5-drcr').setAttribute('height',YB-12);document.getElementById('v5-axh').setAttribute('height',YB);document.getElementById('v5-ov').innerHTML=evSvg+dvSvg;
    document.getElementById('v5-top').innerHTML=top;document.getElementById('v5-fl').innerHTML=fl;document.getElementById('v5-bot').innerHTML=bot;
    sv.setAttribute('aria-label',`${(_v5.d.info||{}).name||''} K 線圖`);
  }else{
    box.innerHTML=`<div class="kl-w"><div class="r-ib" id="v5-top" style="max-width:${PX-8}px">${top}</div>
    <svg class="r-kx" data-w="${W}" data-h="${Ht}" viewBox="0 0 ${W} ${Ht}" style="height:${Ht}px" preserveAspectRatio="none" role="group" tabindex="0" aria-label="${v5E((_v5.d.info||{}).name)} K 線圖" aria-describedby="v5-bot"><g id="v5-g">${svg}</g><rect x="0" y="0" width="${PX}" height="${Ht-10}" fill="transparent" id="v5-hit"/><g id="v5-ov">${evSvg}${dvSvg}</g><clipPath id="v5-drc"><rect id="v5-drcr" x="0" y="12" width="${PX}" height="${YB-12}"/></clipPath><g id="v5-dr" clip-path="url(#v5-drc)"><g id="v5-drs"></g><g id="v5-drh"></g></g><rect id="v5-axh" x="${PX}" y="0" width="${W-PX}" height="${YB}" class="kl-ax"><title>上下拖曳可以拉高或壓扁，雙擊恢復自動</title></rect><rect id="v5-tax" x="0" y="${Ht-22}" width="${PX}" height="22" class="kl-tax"><title>左右拖曳可以拉長或壓縮時間，雙擊恢復預設</title></rect><g id="v5-hds">${hdx}</g><path id="v5-hdl" d="" class="nv kl-hl2"/>
      <g id="v5-xh" style="pointer-events:none"><path id="v5-cross" d="" style="stroke:var(--t3);stroke-dasharray:3 3" class="nv"/><path id="v5-crossh" d="" style="stroke:var(--t3);stroke-dasharray:3 3" class="nv"/>
      <g id="v5-xp" visibility="hidden"><rect x="${W-58}" y="0" width="56" height="16" rx="3" style="fill:var(--ink)"/><text x="${W-30}" y="11.5" text-anchor="middle" class="kt" style="fill:var(--s1)"></text></g>
      <g id="v5-xd" visibility="hidden"><rect x="0" y="${Ht-14}" width="70" height="14" rx="3" style="fill:var(--ink)"/><text x="0" y="${Ht-3.5}" text-anchor="middle" class="kd" style="fill:var(--s1)"></text></g></g></svg><div id="v5-fl">${fl}</div></div>
    <div id="v5-bot">${bot}</div>`;
    sv=box.querySelector('svg.r-kx');v5KlBind(sv,box);v5DrBind(sv);klvBind(sv);
  }
  sv.querySelector('#v5-hit').style.cursor='crosshair';
  v5XHide();v5DrDraw();klvRpBar();
  _v5._vw={per,zn:_v5.zn,a:bars[0].d,b:_v5.zend>mg?bars[N-1].d:null};
}
/* 十字線：直線＋橫線，價格軸浮出價格、時間軸浮出日期，圖例同步顯示那一根（TradingView 式）；只改幾個屬性，不重畫整張圖 */
function v5XAt(sv,cxp,cyp){const R=_v5._r;if(!R)return;const r=sv.getBoundingClientRect();if(!r.width)return;
  const px=(cxp-r.left)/r.width*R.W,py=(cyp-r.top)/r.height*R.Ht,i0=Math.floor(px/(R.PX/R.NS)),i=Math.max(0,Math.min(R.N-1,i0)),bl=i0>=R.N,x=R.cx(bl?Math.min(R.NS-1,i0):i);   /* bl＝游標在最新一根右邊的空白：只顯示價格，不推算日期 */
  const g=id=>document.getElementById(id);g('v5-cross').setAttribute('d',`M${x.toFixed(1)} 12V${R.Ht-20}`);
  const inP=py>=12&&py<=R.YB,inS=R.panes.some(([a,b])=>py>=a&&py<=b);g('v5-crossh').setAttribute('d',inP||inS?`M0 ${py.toFixed(1)}H${R.PX}`:'');
  const xp=g('v5-xp');if(inP){xp.setAttribute('visibility','visible');xp.firstChild.setAttribute('y',(py-8).toFixed(1));const t=xp.lastChild;t.setAttribute('y',(py+3.5).toFixed(1));t.textContent=R.axf(R.yinv(py));if(t.textContent.length*6.3>52)t.setAttribute('textLength','52');else t.removeAttribute('textLength');}else xp.setAttribute('visibility','hidden');
  /* 十字線的價格、日期標籤出現時，附近的最新價／壓力／支撐標籤和刻度先藏起來，絕不兩個價格疊在一起 */
  sv.querySelectorAll('#v5-g [data-ky]').forEach(el=>{el.style.visibility=inP&&Math.abs(+el.dataset.ky-py)<17?'hidden':'';});
  const dx0=Math.max(35,Math.min(R.PX-35,x));sv.querySelectorAll('#v5-g [data-kx]').forEach(el=>{el.style.visibility=Math.abs(+el.dataset.kx-dx0)<68?'hidden':'';});
  const xd=g('v5-xd'),dx=dx0;xd.setAttribute('visibility',bl?'hidden':'visible');xd.firstChild.setAttribute('x',(dx-35).toFixed(1));const dt=xd.lastChild;dt.setAttribute('x',dx.toFixed(1));dt.textContent=R.dlab(R.bars[i].d)+(R.dlab(R.bars[i].d).length<6?R.wd(R.bars[i].d):'');
  if(R._hi!==i){R._hi=i;g('v5-ibx').innerHTML=R.ib(i,1);g('v5-ovl').innerHTML=R.legAt(i);R.slegAt(i);}}
function v5XHide(){const R=_v5._r,g=id=>document.getElementById(id);if(!g('v5-cross'))return;
  document.querySelectorAll('#v5-g [data-ky],#v5-g [data-kx]').forEach(el=>{el.style.visibility='';});g('v5-cross').setAttribute('d','');g('v5-crossh').setAttribute('d','');
  g('v5-xp').setAttribute('visibility','hidden');g('v5-xd').setAttribute('visibility','hidden');
  if(R&&R._hi!=null){g('v5-ibx').innerHTML=R.ib(R.N-1);g('v5-ovl').innerHTML=R.legAt(R.N-1);R.slegAt(R.N-1);}if(R)R._hi=null;}
/* 操作層只在建立圖表時掛一次；每次都從 _v5._r 讀目前畫面的根數與座標，不會用到舊的值 */
function v5KlBind(sv,box){
  const hit=sv.querySelector('#v5-hit');let raf=0;const redraw=()=>{if(!raf)raf=requestAnimationFrame(()=>{raf=0;v5Chart();});};
  const setZ=nz=>{const R=_v5._r;nz=v5ZCl(R.n0,nz,R.tot);if(nz!==(_v5.zend||0)){_v5.zend=nz;redraw();}};
  /* 手機點一下後，瀏覽器會補送模擬的滑鼠事件；觸控後 800ms 內的滑鼠事件一律略過，免得十字線剛出現就被當成拖曳收掉 */
  const fromTouch=()=>Date.now()-(_v5._lt||0)<800;
  hit.addEventListener('mousemove',e=>{if(!_v5._drag&&!fromTouch())v5XAt(sv,e.clientX,e.clientY);});
  hit.addEventListener('mouseleave',()=>{if(!_v5._drag&&!fromTouch())v5XHide();});
  hit.addEventListener('dblclick',()=>{if(fromTouch())return;_v5.zn=null;_v5.zend=0;_v5.ys=null;v5Chart();});
  /* 滑鼠拖曳平移：只在按住時於 document 上監聽，放開即移除；下一幀合併重畫一次 */
  hit.addEventListener('mousedown',e=>{const R=_v5._r;if(e.button!==0||fromTouch())return;e.preventDefault();sv.focus({preventScroll:true});v5XHide();
    const r=sv.getBoundingClientRect(),ppb=r.width*(R.PX/R.W)/(R.NS||R.N),st={x:e.clientX,y:e.clientY,z:_v5.zend||0,o:(_v5.ys||{o:0}).o};_v5._drag=true;hit.style.cursor='grabbing';
    /* 手動縮放價格軸時，拖曳也能上下移動 */
    const onMv=ev=>{if(_v5.ys){_v5.ys={s:_v5.ys.s,o:st.o+(ev.clientY-st.y)/R.MH*_v5.ys.s};redraw();}setZ(st.z+Math.round((ev.clientX-st.x)/ppb));};
    const onUp=()=>{_v5._drag=false;hit.style.cursor='crosshair';document.removeEventListener('mousemove',onMv);document.removeEventListener('mouseup',onUp);};
    document.addEventListener('mousemove',onMv);document.addEventListener('mouseup',onUp);});
  /* 觸控：左右滑＝平移、兩指＝縮放（兩指中間那一根不動）、點一下＝叫出或收起十字線、長按後拖曳＝一根一根看數值；
     上下滑交給瀏覽器捲動頁面（CSS touch-action:pan-y） */
  let T=null;const dist=t=>Math.hypot(t[0].clientX-t[1].clientX,t[0].clientY-t[1].clientY),mid=t=>v5Fr(sv,(t[0].clientX+t[1].clientX)/2),
    off_=()=>{if(T)clearTimeout(T.lp);},shown=()=>!!sv.querySelector('#v5-cross').getAttribute('d');
  hit.addEventListener('touchstart',e=>{const R=_v5._r;_v5._lt=Date.now();off_();if(e.touches.length===2){const f=mid(e.touches);v5XHide();T={m:'pinch',d0:dist(e.touches)||1,n0:R.n0,A:R.off+f*R.NS};}
    else if(e.touches.length===1){const t=e.touches[0],q=T={m:null,x0:t.clientX,y0:t.clientY,z0:_v5.zend||0,ppb:sv.getBoundingClientRect().width*(R.PX/R.W)/R.NS};
      q.lp=setTimeout(()=>{if(T!==q||q.m)return;q.m='x';v5XAt(sv,q.x0,q.y0);try{if(navigator.vibrate)navigator.vibrate(10);}catch(x){}},350);}},{passive:true});
  hit.addEventListener('touchmove',e=>{if(!T)return;const R=_v5._r;
    if(T.m==='pinch'&&e.touches.length===2){e.preventDefault();const n=Math.max(10,Math.min(R.tot,Math.round(T.n0*T.d0/(dist(e.touches)||1)))),z=v5ZAt(n,T.A,mid(e.touches),R.tot);if(n!==R.n0||z!==_v5.zend){_v5.zn=n;_v5.zend=z;redraw();}return;}
    if(e.touches.length!==1)return;const t=e.touches[0],dx=t.clientX-T.x0,dy=t.clientY-T.y0;
    if(!T.m){if(Math.abs(dx)>8&&Math.abs(dx)>Math.abs(dy))T.m='pan';else if(Math.abs(dy)>8)T.m='scroll';if(T.m)off_();}
    if(T.m==='pan'){e.preventDefault();v5XHide();setZ(T.z0+Math.round(dx/T.ppb));}else if(T.m==='x'){e.preventDefault();v5XAt(sv,t.clientX,t.clientY);}},{passive:false});
  hit.addEventListener('touchend',e=>{_v5._lt=Date.now();off_();if(T&&!T.m&&e.changedTouches.length){const t=e.changedTouches[0];if(shown())v5XHide();else v5XAt(sv,t.clientX,t.clientY);}if(!e.touches.length)T=null;
    else if(T&&T.m==='pinch'&&e.touches.length===1){const t=e.touches[0],R=_v5._r;T={m:'pan',x0:t.clientX,y0:t.clientY,z0:_v5.zend||0,ppb:sv.getBoundingClientRect().width*(R.PX/R.W)/R.NS};}},{passive:true});   /* 兩指放開一指：剩下那指接著平移 */
  hit.addEventListener('touchcancel',()=>{off_();_v5._lt=Date.now();if(T&&T.m==='x')v5XHide();T=null;},{passive:true});
  hit.addEventListener('contextmenu',e=>{if(fromTouch()||T)e.preventDefault();});
  /* 拖曳日期列＝拉長或壓縮時間，往右拉近、往左拉遠；雙擊回預設。觸控只在全螢幕開放，一般畫面留給頁面捲動 */
  const tx=sv.querySelector('#v5-tax');let X=null;
  tx.addEventListener('pointerdown',e=>{if(e.button>0||(e.pointerType==='touch'&&!_v5._fs))return;e.preventDefault();X={x:e.clientX,n:_v5._r.n0};try{tx.setPointerCapture(e.pointerId);}catch(x){}});
  tx.addEventListener('pointermove',e=>{if(X)v5Zoom(X.n*Math.exp((X.x-e.clientX)*.005)/_v5._r.n0);});
  ['pointerup','pointercancel'].forEach(k=>tx.addEventListener(k,()=>{X=null;}));tx.addEventListener('dblclick',()=>{_v5.zn=null;_v5.zend=0;v5Chart();});
  /* 鍵盤（圖表取得焦點時）：← → 移一根、＋／－ 縮放、End 回最新、Esc 收起十字線 */
  sv.addEventListener('keydown',e=>{const k=e.key;
    if(k==='ArrowLeft'){setZ((_v5.zend||0)+1);}else if(k==='ArrowRight'){setZ((_v5.zend||0)-1);}
    else if(k==='+'||k==='='){v5Zoom(1/1.25);}else if(k==='-'||k==='_'){v5Zoom(1.25);}
    else if(k==='End'){v5Latest();}else if(k==='Escape'){if(_v5._fs)v5Fs(false);else v5XHide();}else return;e.preventDefault();});
  /* Ctrl／⌘＋滾輪（含觸控板捏合）以游標那一根為準縮放；左右滑或 Shift＋滾輪＝左右移動。
     一般滾輪照常捲動頁面，不攔截；全螢幕沒有頁面可捲，滾輪直接縮放、最新一根不動 */
  if(!box._klw){box._klw=1;let acc=1,wr=0,px=0,K=null;box.addEventListener('wheel',e=>{const m=e.ctrlKey||e.metaKey,hz=!m&&(e.shiftKey||Math.abs(e.deltaX)>Math.abs(e.deltaY)),R=_v5._r;
    if(!R||(!m&&!hz&&!_v5._fs))return;const s=box.querySelector('svg.r-kx');if(!s||!s.contains(e.target))return;e.preventDefault();v5XHide();const u=e.deltaMode?33:1;
    if(hz){px+=(e.deltaX||e.deltaY)*u;const w=R.PX/R.NS,k=Math.trunc(px/w);if(k){px-=k*w;const z=v5ZCl(R.n0,(_v5.zend||0)-k,R.tot);if(z!==_v5.zend){_v5.zend=z;K=null;v5Chart();}}return;}
    acc*=Math.exp(Math.max(-60,Math.min(60,e.deltaY*u))*0.004);const f=m?v5Fr(s,e.clientX):null;
    if(f!=null&&(!K||K.z!==_v5.zend||Math.abs(K.f-f)>.004||Date.now()-K.t>600))K={f,A:R.off+f*R.NS};if(K)K.t=Date.now();   /* 同一次縮放一直用同一個參考點，四捨五入不會累積成漂移 */
    if(!wr)wr=requestAnimationFrame(()=>{wr=0;const q=_v5._r;if(q&&Math.round(q.n0*acc)!==q.n0){if(f==null)v5Zoom(acc);else if(K){v5Zoom(acc,f,K.A);K.z=_v5.zend;}acc=1;}});},{passive:false});}
}
/* 2026-12-26 K 線第 1 階段：全螢幕（整張技術線圖卡鋪滿視窗，不用瀏覽器全螢幕，iPhone 也能用）。
   主圖吃掉扣除控制列、圖例與副圖後剩下的高度，最少 240；Esc、按鈕、上一頁或切到別頁都會離開 */
function v5FsH(box,ex,mn){const c=box.closest('.o-card'),cs=c?getComputedStyle(c):null;
  /* 卡片裡圖以外的高度＝標題、工具列等區塊的高度＋圖的內距（圖的區塊會被撐滿，不能量它現在的高度）；手機的工具列固定在底部，已算在卡片的下內距 */
  const bs=getComputedStyle(box),used=c?[...c.children].reduce((a,x)=>a+(x===box?(parseFloat(bs.paddingTop)||0)+(parseFloat(bs.paddingBottom)||0)+16:x.id==='kl-menu'?0:x.offsetHeight),0)+(parseFloat(cs.paddingTop)||0)+(parseFloat(cs.paddingBottom)||0):160;
  return Math.max(mn,Math.round(window.innerHeight-used-ex));}
/* 進全螢幕多記一格瀏覽紀錄：按上一頁只關掉全螢幕，不會離開個股；用按鈕或 Esc 關掉時把那一格退掉 */
function v5Fs(on,byPop){const v=on==null?!_v5._fs:!!on;if(v===!!_v5._fs)return;_v5._fs=v;
  try{if(v)history.pushState({p:'instrument',fs:1},'',location.href);else if(!byPop&&history.state&&history.state.fs)history.back();}catch(e){}
  document.body.classList.toggle('kl-fson',v);v5Chart();v5Chart();
  const b=document.querySelector('.v5-ctl .kl-fsb');if(b)b.focus({preventScroll:true});if(!v){const c=document.getElementById('v5-chart');if(c)c.closest('.o-card').scrollIntoView({block:'start'});}}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&_v5._fs&&!document.getElementById('kli-dlg'))v5Fs(false);});
window.addEventListener('popstate',()=>{if(_v5._fs)v5Fs(false,1);});
window.addEventListener('resize',()=>{clearTimeout(_v5._fst);if(_v5._fs)_v5._fst=setTimeout(()=>{if(_v5._fs)v5Chart();},120);});
function v5Latest(){if(!_v5.zend)return;_v5.zend=0;v5Chart();}
function v5Rng(n){_v5.zn=n||1e9;_v5.zend=0;v5Chart();}
/* 游標在圖上的位置（0＝左緣、1＝價格軸） */
function v5Fr(sv,cx){const r=sv.getBoundingClientRect(),R=_v5._r;return Math.max(0,Math.min(1,(cx-r.left)/r.width*R.W/R.PX));}
/* fr、A＝要固定不動的位置和那一根；沒給時：看得到最新一根就固定最新，否則固定畫面中間 */
function v5Zoom(f,fr,A){const tot=_v5._tot||0,cur=_v5._N||60,z=_v5.zend||0;if(!tot)return;const n=Math.max(10,Math.min(tot,Math.round(cur*f)));if(n===cur)return;
  const R=_v5._r,at=fr==null?.5:fr;
  _v5.zend=fr==null&&z<=R.mg?v5ZCl(n,Math.round(z*n/cur),tot):v5ZAt(n,A==null?R.off+at*R.NS:A,at,tot);_v5.zn=n;v5Chart();}
function v5Log(){_v5.log=!_v5.log;v5KlSave();v5Chart();}
/*lazy:end*/
