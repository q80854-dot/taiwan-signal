/*lazy:start stk*/
/* ===== 2026-12-24 K1：K 線技術指標庫與「指標」選單（站主：「像 TradingView 一樣可以選擇很多技術分析」） =====
  　全部用畫面上那一份 K 棒（v5Bars）在瀏覽器計算，不增加任何伺服器請求。
  　資料不可造假：計算期不足、分母為 0、視窗內有缺值（例如缺量）的那一根一律 null，圖上不畫、圖例顯示「—」，不補中性值。
  　既有指標（MA、EMA、布林、SAR、MACD、KD、RSI、DMI、威廉、乖離、CCI、PSY、ATR、OBV）的遞推方式與 v5Calc 相同，
     預設參數下數值逐根一致（tests/test_kline_indicators_1224.py 比對）；差別只在計算期不足的前幾根改顯示「—」。
  　這裡的指標只用來畫圖，不進 v5Score（評分照舊讀 indicator_reading 與 v5Calc）。 */
const KLI={
  ok:v=>v!=null&&isFinite(v),
  /* 視窗最高／最低（含當根，共 n 根）；計算期不足或視窗內有缺值 → null */
  hh(a,n){return a.map((_,i)=>{if(i<n-1)return null;let m=-Infinity;for(let j=i-n+1;j<=i;j++){if(!KLI.ok(a[j]))return null;if(a[j]>m)m=a[j];}return m;});},
  ll(a,n){return a.map((_,i)=>{if(i<n-1)return null;let m=Infinity;for(let j=i-n+1;j<=i;j++){if(!KLI.ok(a[j]))return null;if(a[j]<m)m=a[j];}return m;});},
  sma:(a,n)=>v5Sma(a,n),
  /* 母體標準差（÷n，布林通道 John Bollinger 原始定義，與 v5Calc 相同） */
  sd(a,n,m){return a.map((_,i)=>{if(m[i]==null)return null;let s=0;for(let j=i-n+1;j<=i;j++)s+=(a[j]-m[i])*(a[j]-m[i]);return Math.sqrt(s/n);});},
  /* EMA 遞推：k＝2/(n+1)，以第一筆有效值為起始值（與本站 v5Ema 相同）；raw 從起點起每根都有值，供 MACD、TRIX 再遞推 */
  emaRaw(a,n){const k=2/(n+1),o=new Array(a.length).fill(null);let e=null;for(let i=0;i<a.length;i++){const v=a[i];if(!KLI.ok(v)){e=null;continue;}e=e==null?v:v*k+e*(1-k);o[i]=e;}return o;},
  /* 對外的 EMA：從起點起第 n 根才顯示（前 n−1 根計算期不足 → null）；中途遇到缺值就重新起算 */
  ema(a,n){const k=2/(n+1),o=new Array(a.length).fill(null);let e=null,cnt=0;for(let i=0;i<a.length;i++){const v=a[i];if(!KLI.ok(v)){e=null;cnt=0;continue;}e=e==null?v:v*k+e*(1-k);cnt++;if(cnt>=n)o[i]=e;}return o;},
  mask(a,from){return a.map((v,i)=>i<from||!KLI.ok(v)?null:v);},
  /* Wilder 平滑（RMA）：前 n 筆有效值的平均為起點，之後 (前值×(n−1)+本值)/n（與 v5Calc 的 wild 相同） */
  wild(a,n){const o=new Array(a.length).fill(null);let s=0,cnt=0,prev=null;for(let i=0;i<a.length;i++){const v=a[i];if(v==null)continue;if(prev==null){s+=v;cnt++;if(cnt===n){prev=s/n;o[i]=prev;}}else{prev=(prev*(n-1)+v)/n;o[i]=prev;}}return o;},
  tr(C,H,L){return C.map((x,i)=>i?Math.max(H[i]-L[i],Math.abs(H[i]-C[i-1]),Math.abs(L[i]-C[i-1])):null);},
  /* RSI（Wilder 1978）：前 n 根平均漲幅／跌幅為起點，之後 Wilder 平滑；全平盤（漲跌都 0）無定義 → null（與 v5Calc 相同） */
  rsi(c,n){let ag=0,al=0;return c.map((x,i)=>{if(!i)return null;const ch=x-c[i-1],g=Math.max(ch,0),l=Math.max(-ch,0);if(i<=n){ag+=g/n;al+=l/n;return i<n?null:(al?100-100/(1+ag/al):ag?100:null);}ag=(ag*(n-1)+g)/n;al=(al*(n-1)+l)/n;return al?100-100/(1+ag/al):ag?100:null;});},
  boll(c,n,k){const m=KLI.sma(c,n),s=KLI.sd(c,n,m);return {m,u:m.map((v,i)=>v==null?null:v+k*s[i]),d:m.map((v,i)=>v==null?null:v-k*s[i])};},
  /* MACD（Appel）：DIF＝EMA快−EMA慢，DEA＝DIF 的 EMA（訊號），OSC＝DIF−DEA。遞推與 v5Calc 相同（從第一根起算），
     DIF 在慢線計算期滿（第 慢 根）前、DEA／OSC 在再加訊號期滿前顯示「—」 */
  macd(c,f,s,g){const ef=KLI.emaRaw(c,f),es=KLI.emaRaw(c,s),dif=c.map((_,i)=>ef[i]-es[i]),dea=KLI.emaRaw(dif,g),osc=dif.map((v,i)=>v-dea[i]),a=s-1,b=s+g-2;
    return {dif:KLI.mask(dif,a),dea:KLI.mask(dea,b),osc:KLI.mask(osc,b)};},
  /* KD（台灣常用的 Lane 隨機指標）：RSV＝(收−n 日最低)/(n 日最高−n 日最低)×100，K＝前 K×(平滑−1)/平滑＋RSV/平滑、D 同理，起始 50。
     n 日最高＝最低（分母 0）那根 RSV 無定義 → K、D 為 null，遞推沿用前值；前 n−1 根計算期不足 → null */
  kd(c,H,L,n,ks,ds){let k=50,d=50;const K=[],D=[];c.forEach((x,i)=>{const h=Math.max(...H.slice(Math.max(0,i-n+1),i+1)),l=Math.min(...L.slice(Math.max(0,i-n+1),i+1));
      if(!(h>l)){K.push(null);D.push(null);return;}const rsv=(x-l)/(h-l)*100;k=k*(ks-1)/ks+rsv/ks;d=d*(ds-1)/ds+k/ds;K.push(k);D.push(d);});
    return {K:KLI.mask(K,n-1),D:KLI.mask(D,n-1)};},
  /* DMI／ADX（Wilder 1978）：+DM、−DM、TR 以 Wilder 平滑，+DI＝+DM/TR×100，DX＝|+DI−−DI|/(+DI+−DI)×100，ADX＝DX 的 Wilder 平滑 */
  dmi(C,H,L,n){const tr=KLI.tr(C,H,L),pdm=C.map((_,i)=>{if(!i)return null;const u=H[i]-H[i-1],d=L[i-1]-L[i];return u>d&&u>0?u:0;}),ndm=C.map((_,i)=>{if(!i)return null;const u=H[i]-H[i-1],d=L[i-1]-L[i];return d>u&&d>0?d:0;});
    const atr=KLI.wild(tr,n),sp=KLI.wild(pdm,n),sn=KLI.wild(ndm,n);
    const p=atr.map((a,i)=>a&&sp[i]!=null?sp[i]/a*100:null),m=atr.map((a,i)=>a&&sn[i]!=null?sn[i]/a*100:null);
    const dx=p.map((x,i)=>x==null||m[i]==null||(x+m[i])===0?null:Math.abs(x-m[i])/(x+m[i])*100);return {p,n:m,a:KLI.wild(dx,n)};},
  /* 威廉 %R（Larry Williams）：(n 日最高−收)/(n 日最高−n 日最低)×−100；分母 0 → null */
  wr(C,H,L,n){const h=KLI.hh(H,n),l=KLI.ll(L,n);return C.map((x,i)=>h[i]!=null&&l[i]!=null&&h[i]>l[i]?(h[i]-x)/(h[i]-l[i])*-100:null);},
  bias(c,n){const m=KLI.sma(c,n);return c.map((x,i)=>m[i]?(x-m[i])/m[i]*100:null);},
  /* CCI（Lambert 1980）：典型價 TP＝(高+低+收)/3，(TP−TP 的 n 日均)/(0.015×平均絕對離差)；離差 0 → null */
  cci(C,H,L,n){const tp=C.map((x,i)=>(H[i]+L[i]+x)/3),m=KLI.sma(tp,n);return tp.map((x,i)=>{if(m[i]==null)return null;let md=0;for(let j=i-n+1;j<=i;j++)md+=Math.abs(tp[j]-m[i]);md/=n;return md?(x-m[i])/(0.015*md):null;});},
  /* 心理線 PSY：近 n 根裡收盤比前一根高的根數 ÷ n × 100 */
  psy(c,n){return c.map((x,i)=>{if(i<n)return null;let u=0;for(let j=i-n+1;j<=i;j++)if(c[j]>c[j-1])u++;return u/n*100;});},
  /* OBV（Granville）：收漲加當根量、收跌減、平盤不變；遇到缺量那根起無法累計 → 之後都 null（與 v5Calc 相同） */
  obv(c,V){let ob=0,bad=false;return c.map((x,i)=>{if(V[i]==null)bad=true;if(bad)return null;if(i){if(x>c[i-1])ob+=V[i];else if(x<c[i-1])ob-=V[i];}return ob;});},
  /* 拋物線 SAR（Wilder 1978）：加速因子從 step 起、每創新高／低加 step、上限 mx（與 v5Calc 相同，預設 0.02／0.2） */
  sar(c,H,L,step,mx){const o=new Array(c.length).fill(null);if(c.length>2){let up=c[1]>=c[0],af=step,ep=up?H[0]:L[0],s=up?L[0]:H[0];
    for(let i=1;i<c.length;i++){s=s+af*(ep-s);if(up){s=Math.min(s,L[i-1],i>1?L[i-2]:L[i-1]);if(L[i]<s){up=false;s=Math.max(ep,H[i],H[i-1]);ep=L[i];af=step;}else if(H[i]>ep){ep=H[i];af=Math.min(mx,af+step);}}
      else{s=Math.max(s,H[i-1],i>1?H[i-2]:H[i-1]);if(H[i]>s){up=true;s=Math.min(ep,L[i],L[i-1]);ep=H[i];af=step;}else if(L[i]<ep){ep=L[i];af=Math.min(mx,af+step);}}o[i]=s;}}return o;},
  /* ── 新指標 ── */
  /* 一目均衡表（細田悟一）：轉換線＝(t 日最高+t 日最低)/2、基準線＝(k 日)/2、先行帶 A＝(轉換+基準)/2、先行帶 B＝(b 日最高+最低)/2，
     先行帶 A、B 往未來推 dp 根（陣列長度＝K 棒數＋dp，多出來的是未來位置）；遲行帶＝收盤往過去推 dp 根（最後 dp 根沒有值） */
  ichi(C,H,L,t,k,b,dp){const mid=n=>{const h=KLI.hh(H,n),l=KLI.ll(L,n);return h.map((v,i)=>v!=null&&l[i]!=null?(v+l[i])/2:null);};
    const tk=mid(t),kj=mid(k),sb=mid(b),sa=tk.map((v,i)=>v!=null&&kj[i]!=null?(v+kj[i])/2:null),N=C.length,sh=a=>Array.from({length:N+dp},(_,i)=>i-dp>=0&&i-dp<N?a[i-dp]:null);
    return {t:tk,k:kj,a:sh(sa),b:sh(sb),c:C.map((_,i)=>i+dp<N?C[i+dp]:null)};},
  /* 唐奇安通道（Richard Donchian）：上緣＝n 日最高、下緣＝n 日最低、中線＝兩者平均 */
  dc(H,L,n){const u=KLI.hh(H,n),d=KLI.ll(L,n);return {u,d,m:u.map((v,i)=>v!=null&&d[i]!=null?(v+d[i])/2:null)};},
  /* 肯特納通道（Linda Raschke 修訂版，StockCharts／TradingView 預設）：中線＝收盤 EMA(n)、上下緣＝中線 ± 倍數 × ATR(m)（ATR 用 Wilder 平滑） */
  kc(C,H,L,n,m,x){const e=KLI.ema(C,n),a=KLI.wild(KLI.tr(C,H,L),m);return {m:e,u:e.map((v,i)=>v!=null&&a[i]!=null?v+x*a[i]:null),d:e.map((v,i)=>v!=null&&a[i]!=null?v-x*a[i]:null)};},
  /* 包絡線（Moving Average Envelope）：中線＝收盤 SMA(n)、上下緣＝中線 ×(1 ± p%) */
  env(c,n,p){const m=KLI.sma(c,n);return {m,u:m.map(v=>v==null?null:v*(1+p/100)),d:m.map(v=>v==null?null:v*(1-p/100))};},
  /* StochRSI（Chande & Kroll 1994；TradingView 版加 K、D 平滑）：
     st＝(RSI−s 日 RSI 最低)/(s 日 RSI 最高−最低)×100（分母 0 → null），K＝st 的 SMA(k)、D＝K 的 SMA(d) */
  srsi(c,r,s,k,d){const R=KLI.rsi(c,r),h=KLI.hh(R,s),l=KLI.ll(R,s),st=R.map((v,i)=>v!=null&&h[i]!=null&&l[i]!=null&&h[i]>l[i]?(v-l[i])/(h[i]-l[i])*100:null),K=KLI.sma(st,k);return {K,D:KLI.sma(K,d)};},
  /* MFI 資金流量指標（Quong & Soudack）：TP＝(高+低+收)/3、資金流＝TP×量；TP 比前一根高算正流、低算負流、相等不計；
     MFI＝100×正流合計/(正流+負流)（n 根）。視窗內缺量 → null；正負流都 0 → null */
  mfi(C,H,L,V,n){const tp=C.map((x,i)=>(H[i]+L[i]+x)/3);return C.map((_,i)=>{if(i<n)return null;let p=0,q=0;for(let j=i-n+1;j<=i;j++){if(!KLI.ok(V[j]))return null;const f=tp[j]*V[j];if(tp[j]>tp[j-1])p+=f;else if(tp[j]<tp[j-1])q+=f;}return p+q>0?p/(p+q)*100:null;});},
  /* ROC 變動率：(收−n 根前收)/n 根前收×100；基準 ≤ 0 → null */
  roc(c,n){return c.map((x,i)=>i>=n&&c[i-n]>0?(x-c[i-n])/c[i-n]*100:null);},
  /* TRIX（Jack Hutson）：收盤連做三次 EMA(n)，TRIX＝三重 EMA 的單根變化率 %；訊號線＝TRIX 的 EMA(g)（StockCharts 定義）。
     三次 EMA 計算期 3(n−1) 根＋前一根，之前 → null */
  trix(c,n,g){const e=KLI.emaRaw(KLI.emaRaw(KLI.emaRaw(c,n),n),n),t=KLI.mask(c.map((_,i)=>i&&e[i-1]?(e[i]-e[i-1])/e[i-1]*100:null),3*(n-1)+1);return {t,s:KLI.ema(t,g)};},
  /* Aroon（Tushar Chande 1995）：看最近 n+1 根（含當根），上＝(n−距最高價幾根)/n×100、下＝(n−距最低價幾根)/n×100；
     同價取最近的那一根（TradingView ta.highestbars 同義） */
  aroon(H,L,n){const up=[],dn=[];H.forEach((_,i)=>{if(i<n){up.push(null);dn.push(null);return;}let hi=i,lo=i;for(let j=i;j>=i-n;j--){if(H[j]>H[hi])hi=j;if(L[j]<L[lo])lo=j;}up.push((n-(i-hi))/n*100);dn.push((n-(i-lo))/n*100);});return {u:up,d:dn};},
  /* 布林 %B（Bollinger）：(收−下緣)/(上緣−下緣)；上下緣相同 → null。1＝在上緣、0＝在下緣 */
  pb(c,n,k){const B=KLI.boll(c,n,k);return c.map((x,i)=>B.u[i]!=null&&B.u[i]>B.d[i]?(x-B.d[i])/(B.u[i]-B.d[i]):null);},
  /* 布林帶寬 BandWidth（Bollinger）：(上緣−下緣)/中線×100（%）；中線 0 → null */
  bbw(c,n,k){const B=KLI.boll(c,n,k);return c.map((_,i)=>B.m[i]?(B.u[i]-B.d[i])/B.m[i]*100:null);}
};
/* 目前生效的參數（沒改過就是預設） */
function klP(k){const o=(_v5.prm||{})[k],S=KL_PRM[klB(k)];return o&&S&&o.length===S.d.length?o:S.d;}
/* 線的樣式：id＝指標代號（均線用 ma20）、i＝第幾條線；沒改過回傳空的，畫線的地方用原本的顏色和粗細。
   第 2、3 組沒指定顏色時各用一個不同的顏色，和第 1 組分得開 */
function klSt(id,i){const v=(_v5.sty||{})[id+'/'+i]||[0,0],n=klN(id);
  return {c:v[0]?KL_PAL[v[0]][0]:n>1?KL_PAL[((n-2)*2+(['boll','dc','kc','env'].includes(klB(id))?0:i))%8+1][0]:'',w:v[1]?[0,1,2,3][v[1]]:0};}
/* 依代號算一個指標，結果快取在 _v5._calc.X（換股票、換週期、K 棒變動時 _v5._calc 整個重建） */
function v5KlX(all,k,P){const c=_v5._calc,X=c.X||(c.X={}),b=klB(k),p=P||(KL_PRM[b]?klP(k):[]),key=b+':'+p.join(',');if(X[key])return X[key];
  const A=c.A||(c.A={C:all.map(x=>x.c),H:all.map(x=>x.h),L:all.map(x=>x.l),V:all.map(x=>x.v)}),{C,H,L,V}=A;let r;
  switch(b){
    case 'ma':r=KLI.sma(C,p[0]);break;
    case 'ema':r={a:KLI.ema(C,p[0]),b:KLI.ema(C,p[1])};break;
    case 'boll':r=KLI.boll(C,p[0],p[1]);break;
    case 'sar':r=KLI.sar(C,H,L,p[0],p[1]);break;
    case 'ichi':r=KLI.ichi(C,H,L,p[0],p[1],p[2],p[3]);break;
    case 'dc':r=KLI.dc(H,L,p[0]);break;
    case 'kc':r=KLI.kc(C,H,L,p[0],p[1],p[2]);break;
    case 'env':r=KLI.env(C,p[0],p[1]);break;
    case 'macd':r=KLI.macd(C,p[0],p[1],p[2]);break;
    case 'kd':r=KLI.kd(C,H,L,p[0],p[1],p[2]);break;
    case 'rsi':r={a:KLI.rsi(C,p[0]),b:KLI.rsi(C,p[1])};break;
    case 'dmi':r=KLI.dmi(C,H,L,p[0]);break;
    case 'wr':r=KLI.wr(C,H,L,p[0]);break;
    case 'bias':r=KLI.bias(C,p[0]);break;
    case 'cci':r=KLI.cci(C,H,L,p[0]);break;
    case 'psy':r=KLI.psy(C,p[0]);break;
    case 'atr':r=KLI.wild(KLI.tr(C,H,L),p[0]);break;
    case 'obv':r=KLI.obv(C,V);break;
    case 'mv5':r=KLI.sma(V,5);break;
    case 'srsi':r=KLI.srsi(C,p[0],p[1],p[2],p[3]);break;
    case 'mfi':r=KLI.mfi(C,H,L,V,p[0]);break;
    case 'roc':r=KLI.roc(C,p[0]);break;
    case 'trix':r=KLI.trix(C,p[0],p[1]);break;
    case 'aroon':r=KLI.aroon(H,L,p[0]);break;
    case 'pb':r=KLI.pb(C,p[0],p[1]);break;
    case 'bbw':r=KLI.bbw(C,p[0],p[1]);break;
    default:r=klX2(b,p,A,all);}   /* 第二批指標在 35g */
  return X[key]=r;}
/* 均線顏色：常用週期沿用原本的顏色；自訂週期依序用沒被占用的顏色 */
function klMaCols(mas){const pal=['var(--acc)','#3d8fd1','var(--amber)','var(--t3)','#2f8f83','#b5651d'],used=new Set(mas.map(n=>KL_MA_COL[n]).filter(Boolean)),free=pal.filter(c=>!used.has(c));let j=0;
  return mas.map(n=>KL_MA_COL[n]||free[j++%Math.max(1,free.length)]||pal[0]);}
/* 「指標」選單的清單：w＝ov（主圖疊加）／sub（副圖）；c＝分類；kw＝搜尋關鍵字（中英文名稱、縮寫）；d＝一句白話說明 */
/* 12/27 站主：「有需要的話再去新增」→ 打開先看常用的和已加入的，其他依分類找 */
const KL_FAV=['ma','boll','vol','kd','macd','rsi','inst'];
const KL_CAT=[['fav','常用'],['on','已加入'],['trend','趨勢'],['mom','動能'],['vola','波動'],['vol','成交量'],['chip','籌碼'],['fund','基本面'],['all','全部']];
const KL_DEF=[
  {k:'ma',w:'ov',c:'trend',n:'移動平均線',ab:'MA',kw:'均線 移動平均 sma ma moving average 月線 季線 年線',d:'一段期間收盤價的平均，看趨勢方向與支撐壓力。'},
  {k:'ema',w:'ov',c:'trend',n:'指數移動平均',ab:'EMA',kw:'ema 指數平均 exponential moving average 均線',d:'越近的價格權重越大，比一般均線更快反應轉折。'},
  {k:'ichi',w:'ov',c:'trend',n:'一目均衡表',ab:'Ichimoku',kw:'一目 均衡表 ichimoku 雲 雲帶 cloud 轉換線 基準線 先行帶 遲行帶',d:'轉換線、基準線與往後推的雲帶，一張圖看趨勢、支撐與壓力。'},
  {k:'sar',w:'ov',c:'trend',n:'拋物線轉向',ab:'SAR',kw:'sar parabolic 拋物線 停損 轉向',d:'點在價格下方＝多頭、上方＝空頭，常拿來設移動停損。'},
  {k:'env',w:'ov',c:'trend',n:'包絡線',ab:'ENV',kw:'包絡 envelope env 通道 百分比',d:'均線上下固定百分比的通道，看價格偏離均線多遠。'},
  {k:'boll',w:'ov',c:'vola',n:'布林通道',ab:'BB',kw:'布林 通道 boll bollinger bands bb',d:'均線上下加減幾倍標準差，通道變寬代表波動變大。'},
  {k:'dc',w:'ov',c:'vola',n:'唐奇安通道',ab:'DC',kw:'唐奇安 donchian channel dc 通道 海龜 突破',d:'過去 N 根的最高價與最低價，突破上緣常被當成突破訊號。'},
  {k:'kc',w:'ov',c:'vola',n:'肯特納通道',ab:'KC',kw:'肯特納 keltner channel kc 通道 atr',d:'EMA 上下加減幾倍 ATR，用真實波幅畫出的通道。'},
  {k:'vol',w:'sub',c:'vol',n:'成交量',ab:'VOL',kw:'成交量 量 volume vol 均量',d:'每根 K 棒的成交張數與 5 日均量。'},
  {k:'obv',w:'sub',c:'vol',n:'能量潮',ab:'OBV',kw:'obv 能量潮 on balance volume 量能',d:'上漲那根加量、下跌那根減量的累計，看資金進出。從 K 線資料第一天起累計。'},
  {k:'mfi',w:'sub',c:'vol',n:'資金流量指標',ab:'MFI',kw:'mfi money flow index 資金流量 量價',d:'把成交量納入的 RSI，80 以上偏熱、20 以下偏冷。'},
  {k:'macd',w:'sub',c:'mom',n:'指數平滑異同',ab:'MACD',kw:'macd 指數平滑異同 dif dea osc 柱狀體',d:'快慢兩條 EMA 的差與其訊號線，看動能強弱與交叉。'},
  {k:'kd',w:'sub',c:'mom',n:'KD 隨機指標',ab:'KD',kw:'kd stochastic 隨機指標 stoch kdj',d:'收盤在近期高低區間的位置，80 以上偏熱、20 以下偏冷。'},
  {k:'rsi',w:'sub',c:'mom',n:'相對強弱指標',ab:'RSI',kw:'rsi relative strength 相對強弱',d:'一段期間漲幅占總漲跌的比例，70 以上偏熱、30 以下偏冷。'},
  {k:'srsi',w:'sub',c:'mom',n:'隨機 RSI',ab:'StochRSI',kw:'stochrsi stoch rsi 隨機rsi 隨機 rsi srsi',d:'把 RSI 再做一次隨機指標，對轉折反應更快。'},
  {k:'wr',w:'sub',c:'mom',n:'威廉指標',ab:'%R',kw:'威廉 williams wr %r 威廉指標',d:'收盤離近期最高價多遠，−20 以上偏熱、−80 以下偏冷。'},
  {k:'cci',w:'sub',c:'mom',n:'順勢指標',ab:'CCI',kw:'cci commodity channel index 順勢',d:'典型價偏離平均的程度，超過 ±100 代表走勢偏強或偏弱。'},
  {k:'roc',w:'sub',c:'mom',n:'變動率',ab:'ROC',kw:'roc rate of change 變動率 動量',d:'收盤和 N 根前相比漲跌了幾 %。'},
  {k:'trix',w:'sub',c:'mom',n:'三重指數平滑',ab:'TRIX',kw:'trix 三重指數 三重 指數平滑',d:'連做三次 EMA 後的變化率，濾掉小波動，看較長的動能。'},
  {k:'bias',w:'sub',c:'mom',n:'乖離率',ab:'BIAS',kw:'乖離 乖離率 bias',d:'收盤偏離均線的百分比，偏離太大常會拉回。'},
  {k:'psy',w:'sub',c:'mom',n:'心理線',ab:'PSY',kw:'心理線 psy psychological line 情緒',d:'近 N 根裡收盤上漲的比例，看市場情緒。'},
  {k:'dmi',w:'sub',c:'trend',n:'趨向指標',ab:'DMI／ADX',kw:'dmi adx di 趨向 趨勢強度 +di -di',d:'+DI、−DI 看多空哪邊強，ADX 看趨勢夠不夠明確。'},
  {k:'aroon',w:'sub',c:'trend',n:'阿隆指標',ab:'Aroon',kw:'aroon 阿隆',d:'距離近期最高價、最低價各過了幾根，看新趨勢是否開始。'},
  {k:'atr',w:'sub',c:'vola',n:'真實波幅',ab:'ATR',kw:'atr average true range 真實波幅 波動 停損',d:'每根平均的真實波動幅度，常用來設停損距離。'},
  {k:'pb',w:'sub',c:'vola',n:'布林 %B',ab:'%B',kw:'布林 %b percent b pb bb boll bollinger 位置',d:'收盤在布林通道裡的位置，1＝上緣、0＝下緣。'},
  {k:'bbw',w:'sub',c:'vola',n:'布林帶寬',ab:'BBW',kw:'布林 帶寬 bandwidth bbw bb boll bollinger 壓縮',d:'布林通道上下緣距離占中線的 %，越窄代表波動越壓縮。'}
];
/* 搜尋：名稱、縮寫、關鍵字都比對（不分大小寫、忽略空白）；空字串回傳全部 */
function klSearch(q,cat){const t=String(q||'').toLowerCase().replace(/\s+/g,'');
  return KL_DEF.filter(o=>(cat==='all'||!cat||(cat==='fav'?!!t||KL_FAV.includes(o.k)||klIsOn(o):cat==='on'?klIsOn(o):o.c===cat))&&(!t||(o.n+o.ab+' '+o.kw).toLowerCase().replace(/\s+/g,'').includes(t)));}
function klIsOn(o){return o.w==='ov'?(_v5.ovs||[]).includes(o.k):(_v5.subs||[]).includes(o.k);}
/* ── 「指標」選單（參考 TradingView 的 Indicators 對話框：搜尋＋分類＋一鍵加入；外觀用本站設計語言） ── */
/* 「參數」圖示（三條滑桿）：控制列副圖標籤與選單共用 */
const KL_TUNE='<svg class="kl-ico" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="M2 4h6.7M12.3 4H14M2 8h1.7M7.3 8H14M2 12h8.5M14 12h0" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><g fill="none" stroke="currentColor" stroke-width="1.5"><circle cx="10.5" cy="4" r="1.8"/><circle cx="5.5" cy="8" r="1.8"/><circle cx="12.3" cy="12" r="1.8"/></g></svg>';
var _kli={q:'',cat:'fav',open:'',ret:null,err:{},msg:''};
function v5KliOpen(k){
  const dlg=v5KliDlg();_kli.err={};_kli.msg='';
  _kli.q='';_kli.cat='fav';if(k)_kli.open=k;
  dlg.innerHTML=`<div class="kli-hd"><h3 id="kli-h">技術指標</h3><span class="kli-cnt" id="kli-cnt"></span><button type="button" class="kli-x" onclick="v5KliClose()" aria-label="關閉指標選單">×</button></div>
    <div class="kli-sr"><input id="kli-q" type="search" autocomplete="off" spellcheck="false" placeholder="${_v5._subMax===KL_SUB_MAX?'搜尋：布林、BB、KD…':'搜尋：名稱或縮寫，例如 布林、BB、KD、一目'}" aria-label="搜尋技術指標" aria-controls="kli-list" value="${v5E(_kli.q)}" oninput="_kli.q=this.value;v5KliList()"></div>
    <div class="kli-cat" role="group" aria-label="指標分類">${KL_CAT.map(([c,n])=>`<button type="button" data-cat="${c}" aria-pressed="${_kli.cat===c}" class="${_kli.cat===c?'on':''}" onclick="v5KliCat('${c}')">${n}</button>`).join('')}</div>
    <div class="kli-list" id="kli-list" role="list"></div>
    <div class="kli-ft" id="kli-ft"></div>`;
  document.body.classList.add('kli-on');v5KliList();
  const f=k?dlg.querySelector(`[data-k="${k}"] .kli-pf input`):null;(f||document.getElementById('kli-q')).focus();}
/* 對話框外框（指標選單、圖表設定、圖表範本共用）：沒有就建立，並記住關閉後焦點要回到哪裡 */
function v5KliDlg(){_kli.ret=document.activeElement;let dlg=document.getElementById('kli-dlg');
  if(!dlg){const bk=document.createElement('div');bk.id='kli-back';bk.className='kli-back';bk.onclick=v5KliClose;
    dlg=document.createElement('div');dlg.id='kli-dlg';dlg.className='kli-dlg';dlg.setAttribute('role','dialog');dlg.setAttribute('aria-modal','true');dlg.setAttribute('aria-labelledby','kli-h');
    dlg.addEventListener('keydown',v5KliKey);document.body.appendChild(bk);document.body.appendChild(dlg);}
  return dlg;}
function v5KliClose(){const d=document.getElementById('kli-dlg'),b=document.getElementById('kli-back');if(d)d.remove();if(b)b.remove();document.body.classList.remove('kli-on');
  _kli.open='';const r=_kli.ret;_kli.ret=null;try{if(r&&r.isConnected)r.focus();else{const o=document.querySelector('.v5-ctl .kli-open');if(o)o.focus();}}catch(e){}}
function v5KliCat(c){_kli.cat=c;document.querySelectorAll('#kli-dlg .kli-cat button').forEach(b=>{const on=b.dataset.cat===c;b.classList.toggle('on',on);b.setAttribute('aria-pressed',on);});v5KliList();}
/* Esc 關閉；Tab／Shift+Tab 只在對話框內循環 */
function v5KliKey(e){if(e.key==='Escape'){e.preventDefault();e.stopPropagation();v5KliClose();return;}
  if(e.key!=='Tab')return;const fs=[...document.querySelectorAll('#kli-dlg button:not([disabled]),#kli-dlg input:not([disabled])')].filter(x=>x.offsetParent!==null);if(!fs.length)return;
  const a=fs[0],z=fs[fs.length-1];if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}
function klSubMaxNow(){return _v5._subMax||KL_SUB_MAX;}
/* 清單：每列＝名稱＋縮寫＋白話說明＋位置（主圖／副圖）＋狀態；主按鈕切換加入／移除，齒輪展開參數 */
function v5KliList(){const box=document.getElementById('kli-list');if(!box)return;const L=klSearch(_kli.q,_kli.cat),subs=_v5.subs||[],mx=klSubMaxNow(),full=subs.length>=mx;
  /* 同一指標的第 2、3 組各自一列，接在第 1 組下面 */
  const rows=L.flatMap(o=>[o,...[2,3].map(n=>o.k+'.'+n).filter(id=>klIsOn({k:id,w:o.w})).map(id=>Object.assign({},o,{k:id,n:`${o.n} 第 ${klN(id)} 組`,x:1}))]);
  const nOv=(_v5.ovs||[]).length,cnt=document.getElementById('kli-cnt');if(cnt)cnt.textContent=`主圖 ${nOv} 個　副圖 ${Math.min(subs.length,mx)}／${mx}`;
  box.innerHTML=rows.length?rows.map(o=>{const on=klIsOn(o),dis=!on&&o.w==='sub'&&full,hasP=!!KL_LN[klB(o.k)]&&(on||o.k==='ma'||!!KL_PRM[klB(o.k)]),op=_kli.open===o.k;
    return `<div class="kli-row${on?' on':''}${dis?' dis':''}" role="listitem" data-k="${o.k}">
      <button type="button" class="kli-tg" aria-pressed="${on}"${dis?' aria-disabled="true"':''} onclick="v5KliTg('${o.k}')" aria-label="${v5E(o.n)}（${v5E(o.ab)}）：${on?'已加入，按一下移除':dis?`副圖已滿 ${mx} 個，請先移除一個`:'按一下加入'}${o.w==='ov'?'主圖':'副圖'}">
        <span class="kli-ck" aria-hidden="true">${on?TS_IC.ck:TS_IC.pl}</span><span class="kli-tx"><b>${v5E(o.n)}</b><em>${v5E(o.ab)}</em><small>${o.x?`參數 ${v5E(klP(o.k).join('、'))}`:v5E(o.d)}</small></span>
        <span class="kli-wh">${o.w==='ov'?'主圖':'副圖'}${on?'<i>已加入</i>':''}</span></button>
      ${hasP?`<button type="button" class="kli-gear${op?' on':''}" aria-expanded="${op}" aria-controls="kli-pf-${o.k}" onclick="v5KliGear('${o.k}')" aria-label="${v5E(o.n)} 參數、顏色與粗細" title="參數、顏色與粗細">${KL_TUNE}</button>`:'<span class="kli-gap" aria-hidden="true"></span>'}
      ${op?v5KliForm(o):''}</div>`;}).join(''):`<p class="kli-none">找不到「${v5E(_kli.q)}」。試試中文名稱（布林、威廉）或縮寫（BB、KD、RSI）。</p>`;
  const ft=document.getElementById('kli-ft'),msg=_kli.msg?`<b role="status">${v5E(_kli.msg)}</b>`:'';if(ft)ft.innerHTML=(full?`<span>副圖已滿：${mx<KL_SUB_MAX_D?`手機最多 ${mx} 個（桌機可到 ${KL_SUB_MAX_D} 個）`:`最多 ${mx} 個`}，要加別的副圖請先移除一個。</span>`:`<span>主圖疊加不限數量；副圖最多 ${mx} 個${mx<KL_SUB_MAX_D?`（手機；桌機 ${KL_SUB_MAX_D} 個）`:''}。全部在瀏覽器用同一份 K 線計算。</span>`)+msg;}
/* 顏色與粗細：每條線一列，點了立刻套用 */
function v5KliStyRow(id,i,lab){const v=(_v5.sty||{})[id+'/'+i]||[0,0],nm=v5E(lab);
  return `<div class="kli-ln"><span>${nm}</span><div class="kli-sw" role="group" aria-label="${nm} 顏色">${KL_PAL.map(([c,n],j)=>`<button type="button" class="${v[0]===j?'on':''}${j?'':' df'}" aria-pressed="${v[0]===j}" aria-label="${n}" title="${n}" onclick="v5KliSty('${id}',${i},${j},${v[1]})">${j?`<i style="background:${c}"></i>`:'預設'}</button>`).join('')}</div>
    <div class="kli-wd" role="group" aria-label="${nm} 粗細">${['預設','細','中','粗'].map((n,j)=>`<button type="button" class="${v[1]===j?'on':''}" aria-pressed="${v[1]===j}" onclick="v5KliSty('${id}',${i},${v[0]},${j})">${n}</button>`).join('')}</div></div>`;}
function v5KliStyBox(o){if(!klIsOn(o))return '';const b=klB(o.k),L=KL_LN[b];if(!L)return '';
  const rows=b==='ma'?(_v5.mas&&_v5.mas.length?_v5.mas:KlPrefs.DEF.mas).map(n=>v5KliStyRow('ma'+n,0,'MA'+n)):L.map((n,i)=>v5KliStyRow(o.k,i,n));
  return `<div class="kli-sty"><h4>顏色與粗細</h4>${rows.join('')}</div>`;}
function v5KliSty(id,i,c,w){const s=Object.assign({},_v5.sty||{}),k=id+'/'+i,a=document.activeElement,lab=a&&a.closest&&a.closest('[role=group]')?a.closest('[role=group]').getAttribute('aria-label'):'',tx=a?a.getAttribute('aria-label')||a.textContent:'';
  if(c||w)s[k]=[c,w];else delete s[k];_v5.sty=s;v5KlSave();v5Chart();_kli.msg='已套用';v5KliList();
  const g=[...document.querySelectorAll('#kli-dlg .kli-ln [role=group]')].find(x=>x.getAttribute('aria-label')===lab),f=g&&[...g.querySelectorAll('button')].find(x=>(x.getAttribute('aria-label')||x.textContent)===tx);if(f)f.focus();}
/* 再加一組同樣的指標（最多 3 組），加好直接打開參數 */
function klNextId(b){return [2,3].map(n=>b+'.'+n).find(id=>!(_v5.ovs||[]).includes(id)&&!(_v5.subs||[]).includes(id));}
function v5KliDup(b){const o=KL_DEF.find(x=>x.k===b),id=klMulti(b)?klNextId(b):null;if(!o||!id)return;
  if(o.w==='ov')v5OvToggle(id);else{if((_v5.subs||[]).length>=klSubMaxNow()){_kli.msg=`副圖已滿 ${klSubMaxNow()} 個`;v5KliList();return;}v5SubAdd(id);}
  _kli.open=id;_kli.err={};_kli.msg=`已加入第 ${klN(id)} 組，請改成不同的參數`;v5KliList();v5KliRefocus(id,'.kli-pf input');}
function v5KliForm(o){const er=_kli.err[o.k]||'';
  if(o.k==='ma'){const m=(_v5.mas&&_v5.mas.length?_v5.mas:KlPrefs.DEF.mas);
    return `<div class="kli-pf" id="kli-pf-ma"><div class="kli-in">${Array.from({length:KL_MA_MAX},(_,i)=>`<label><span>第 ${i+1} 條</span><input type="number" inputmode="numeric" min="2" max="400" step="1" value="${m[i]!=null?m[i]:''}" placeholder="—" aria-label="第 ${i+1} 條均線週期（2～400，留空＝不畫）"></label>`).join('')}</div>
      <p class="kli-hint">週期 2～400 的整數，最多 ${KL_MA_MAX} 條、至少 1 條；留空＝不畫。</p>${er?`<p class="kli-err" role="alert">${v5E(er)}</p>`:''}
      <div class="kli-act"><button type="button" class="kli-ok" onclick="v5KliApply('ma')">套用</button><button type="button" onclick="v5KliReset('ma')">恢復預設（${KlPrefs.DEF.mas.join('／')}）</button></div>${v5KliStyBox(o)}</div>`;}
  /* 副圖的上下順序在這裡調 */
  const sj=o.w==='sub'?(_v5.subs||[]).indexOf(o.k):-1,mv=sj>=0&&_v5.subs.length>1?[[-1,'往上移',sj===0],[1,'往下移',sj===_v5.subs.length-1]].map(([d,n,x])=>`<button type="button" onclick="v5SubMove(${sj},${d});v5KliList()"${x?' disabled':''}>${n}</button>`).join(''):'';
  if(!KL_PRM[klB(o.k)])return `<div class="kli-pf" id="kli-pf-${o.k}">${mv?`<div class="kli-act" style="margin-top:0">${mv}</div>`:''}${v5KliStyBox(o)}</div>`;
  const b=klB(o.k),S=KL_PRM[b],v=klP(o.k),dup=klMulti(b)&&klIsOn(o)&&klNextId(b);
  return `<div class="kli-pf" id="kli-pf-${o.k}"><div class="kli-in">${S.p.map(([lab,lo,hi,st],i)=>`<label><span>${v5E(lab)}</span><input type="number" inputmode="decimal" min="${lo}" max="${hi}" step="${st}" value="${v[i]}" aria-label="${v5E(o.n)} ${v5E(lab)}（${lo}～${hi}）"></label>`).join('')}</div>
    <p class="kli-hint">範圍：${S.p.map(([lab,lo,hi])=>`${v5E(lab)} ${lo}～${hi}`).join('、')}。</p>${er?`<p class="kli-err" role="alert">${v5E(er)}</p>`:''}
    <div class="kli-act"><button type="button" class="kli-ok" onclick="v5KliApply('${o.k}')">套用</button><button type="button" onclick="v5KliReset('${o.k}')">恢復預設（${S.d.join('、')}）</button>${dup?`<button type="button" onclick="v5KliDup('${b}')">＋再加一組</button>`:''}${mv}</div>${v5KliStyBox(o)}</div>`;}
/* 重畫清單後把焦點放回同一個按鈕（鍵盤使用者不會跳回開頭） */
function v5KliRefocus(k,sel){const el=document.querySelector(`#kli-dlg [data-k="${k}"] ${sel}`);if(el)el.focus();}
function v5KliTg(k){const o=KL_DEF.find(x=>x.k===klB(k));if(!o)return;
  if(o.w==='ov')v5OvToggle(k);
  else{const a=_v5.subs||[],i=a.indexOf(k);if(i>=0)v5SubDel(i);else{if(a.length>=klSubMaxNow()){_kli.msg=`副圖已滿 ${klSubMaxNow()} 個`;v5KliList();v5KliRefocus(k,'.kli-tg');return;}v5SubAdd(k);}}
  _kli.msg='';v5KliList();v5KliRefocus(k,'.kli-tg');}
function v5KliGear(k){_kli.open=_kli.open===k?'':k;_kli.err={};v5KliList();const f=document.querySelector(`#kli-dlg [data-k="${k}"] .kli-pf input`);(f||document.querySelector(`#kli-dlg [data-k="${k}"] .kli-gear`)||{focus(){}}).focus();}
/* 套用：先驗證，不合法就不套用、在欄位下方說明原因；合法才存設定並重畫 K 線 */
function v5KliApply(k){const row=document.querySelector(`#kli-dlg [data-k="${k}"]`);if(!row)return;const ins=[...row.querySelectorAll('.kli-pf input')];
  const raw=ins.map(x=>String(x.value).trim());let err='';
  if(k==='ma'){const vs=raw.filter(x=>x!=='');const v=vs.map(Number);
    if(!v.length)err='至少要有 1 條均線';else if(v.some(n=>!Number.isInteger(n)||n<2||n>400))err='均線週期要在 2～400 之間的整數';else if(new Set(v).size!==v.length)err='均線週期不可重複';
    if(err){_kli.err={ma:err};v5KliList();v5KliRefocus('ma','.kli-pf input');return;}
    v5KliMa(v);}
  else{const v=raw.map(x=>/^\d+(\.\d+)?$/.test(x)?Number(x):NaN);err=KlPrefs.chk(k,v);
    if(err){_kli.err={[k]:err};v5KliList();v5KliRefocus(k,'.kli-pf input');return;}
    const p=Object.assign({},_v5.prm||{});if(KlPrefs.isDef(k,v))delete p[k];else p[k]=v;_v5.prm=p;v5KlSave();v5Chart();}
  _kli.err={};_kli.msg='已套用參數';v5KliList();v5KliRefocus(k,'.kli-ok');}
function v5KliReset(k){_kli.err={};_kli.msg='已恢復預設';if(k==='ma')v5KliMa(KlPrefs.DEF.mas.slice());else{const p=Object.assign({},_v5.prm||{});delete p[k];_v5.prm=p;v5KlSave();v5Chart();}
  v5KliList();v5KliRefocus(k,'.kli-ok');}
/* 均線週期：寫進設定第 1 段（設定頁的均線按鈕讀同一份） */
function v5KliMa(v){const m=[...new Set(v)].sort((a,b)=>a-b).slice(0,KL_MA_MAX);_v5.mas=m;const p=KlPrefs.get();p.mas=m.slice();if(_v5.vo&&_v5.vo.x){v5VoFix(_v5.vo.x,m,_v5.ovs||[]);p.vo=Object.assign({},_v5.vo);}KlPrefs.set(p);v5Chart();}
/* 通道底色：上下緣都有值的那幾根圍成一塊；X＝根序→座標、Y＝價格→座標 */
function klBand(u,d,X,Y,col,op){const ix=u.map((v,i)=>KLI.ok(v)&&KLI.ok(d[i])?i:-1).filter(i=>i>=0);if(ix.length<2)return '';
  return `<path d="${ix.map((i,j)=>(j?'L':'M')+X(i).toFixed(1)+','+Y(u[i]).toFixed(1)).join(' ')} ${ix.slice().reverse().map(i=>'L'+X(i).toFixed(1)+','+Y(d[i]).toFixed(1)).join(' ')} Z" style="fill:${col};opacity:${op}"/>`;}
/* 一目雲帶：每兩根之間畫一塊，A 在上＝上漲色、B 在上＝下跌色；A、B 交叉的那一段在交點切開，不畫錯顏色。任一端缺值那段不畫 */
function klCloud(a,b,X,Y){let up='',dn='';const P=(xs,ys)=>'M'+xs.map((x,j)=>x.toFixed(1)+','+ys[j].toFixed(1)).join('L')+'Z';
  for(let i=0;i+1<a.length;i++){const a0=a[i],a1=a[i+1],b0=b[i],b1=b[i+1];if(![a0,a1,b0,b1].every(KLI.ok))continue;
    const x0=X(i),x1=X(i+1),d0=a0-b0,d1=a1-b1;
    if(d0*d1>=0){const q=P([x0,x1,x1,x0],[Y(a0),Y(a1),Y(b1),Y(b0)]);if(d0+d1>=0)up+=q;else dn+=q;}
    else{const t=d0/(d0-d1),xm=x0+(x1-x0)*t,ym=Y(a0+(a1-a0)*t),q1=P([x0,xm,x0],[Y(a0),ym,Y(b0)]),q2=P([xm,x1,x1],[ym,Y(a1),Y(b1)]);if(d0>0){up+=q1;dn+=q2;}else{dn+=q1;up+=q2;}}}
  return (up?`<path d="${up}" style="fill:var(--chart-up);opacity:.13"/>`:'')+(dn?`<path d="${dn}" style="fill:var(--chart-down);opacity:.13"/>`:'');}
/*lazy:end*/
