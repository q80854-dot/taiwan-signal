/*lazy:start stk*/
/* 2026-12-27 K 線第 4 階段：第二批指標（超級趨勢、樞紐點、三大法人、容量比率、歷史波動率、蔡金資金流量）。
   站主 12/27：「不要讓人家看得太眼花繚亂，有需要再去新增」→ 只收常用的，預設都不開，由使用者自己加。
   規則和 35c 相同：計算期不足、分母為 0、視窗內缺量的那一根一律 null，圖上不畫、圖例顯示「—」；只用來畫圖，不進評分。 */
Object.assign(KLI,{
  /* 超級趨勢（Olivier Seban；TradingView ta.supertrend 同義）：基本帶＝(高+低)/2 ± 倍數×ATR（Wilder），
     下緣只升不降、上緣只降不升，收盤穿越才翻轉。u＝多方時的下緣、d＝空方時的上緣 */
  st(C,H,L,n,m){const a=KLI.wild(KLI.tr(C,H,L),n),u=[],d=[];let fu=null,fl=null,dir=-1;C.forEach((c,i)=>{if(a[i]==null){u.push(null);d.push(null);return;}const h2=(H[i]+L[i])/2,b=h2+m*a[i],s=h2-m*a[i],first=fu==null;
      const nu=first||b<fu||C[i-1]>fu?b:fu,nl=first||s>fl||C[i-1]<fl?s:fl;if(!first)dir=dir<0?(c>nu?1:-1):(c<nl?-1:1);fu=nu;fl=nl;u.push(dir>0?nl:null);d.push(dir<0?nu:null);});return {u,d};},
  /* 樞紐點（古典公式）：用上一期的高低收算這一期。P＝(高+低+收)/3，壓1＝2P−低、撐1＝2P−高、壓2＝P+(高−低)、撐2＝P−(高−低)。
     key＝每根屬於哪一期（日 K 用月份，週、月、季 K 用年份）；資料開頭那一期不完整，不拿來算 */
  piv(C,H,L,key){const o={p:[],r1:[],s1:[],r2:[],s2:[]};let k=null,g=0,h=0,l=0,c=0,v=null;C.forEach((x,i)=>{if(key[i]!==k){if(k!=null&&g>1){const p=(h+l+c)/3;v={p,r1:2*p-l,s1:2*p-h,r2:p+h-l,s2:p-h+l};}g++;k=key[i];h=H[i];l=L[i];}else{h=Math.max(h,H[i]);l=Math.min(l,L[i]);}c=x;Object.keys(o).forEach(q=>o[q].push(v?v[q]:null));});return o;},
  /* 資金流量乘數：((收−低)−(高−收))/(高−低)；高低同價（一價到底）看不出買賣方向，依原始定義算 0 */
  mfm:(C,H,L)=>C.map((c,i)=>H[i]>L[i]?((c-L[i])-(H[i]-c))/(H[i]-L[i]):0),
  /* CMF 蔡金資金流量：n 根的 Σ(乘數×量)/Σ量 */
  cmf(C,H,L,V,n){const m=KLI.mfm(C,H,L);return C.map((_,i)=>{if(i<n-1)return null;let s=0,t=0;for(let j=i-n+1;j<=i;j++){if(!KLI.ok(V[j]))return null;s+=m[j]*V[j];t+=V[j];}return t>0?s/t:null;});},
  /* 歷史波動率：n 根對數報酬的標準差 × √一年根數，年化百分比 */
  hv(c,n,y){const r=c.map((x,i)=>i&&c[i-1]>0&&x>0?Math.log(x/c[i-1]):null);return r.map((_,i)=>{if(i<n)return null;let s=0;for(let j=i-n+1;j<=i;j++){if(r[j]==null)return null;s+=r[j];}const m=s/n;let e=0;for(let j=i-n+1;j<=i;j++)e+=(r[j]-m)**2;return Math.sqrt(e/n*y)*100;});},
  /* 容量比率 VR：(上漲日量＋平盤日量/2)/(下跌日量＋平盤日量/2)×100 */
  vr(C,V,n){return C.map((_,i)=>{if(i<n)return null;let u=0,d=0;for(let j=i-n+1;j<=i;j++){if(!KLI.ok(V[j]))return null;const s=C[j]-C[j-1];if(s>0)u+=V[j];else if(s<0)d+=V[j];else{u+=V[j]/2;d+=V[j]/2;}}return d>0?u/d*100:null;});}
});
/* 35c 的 v5KlX 遇到不認得的代號就轉到這裡 */
function klX2(b,p,A,all){const {C,H,L,V}=A;switch(b){
  case 'st':return KLI.st(C,H,L,p[0],p[1]);case 'piv':return KLI.piv(C,H,L,all.map(x=>x.d.slice(0,_v5.per==='d'?7:4)));
  case 'cmf':return KLI.cmf(C,H,L,V,p[0]);case 'hv':return KLI.hv(C,p[0],{d:252,w:52,m:12,q:4}[_v5.per]||252);case 'vr':return KLI.vr(C,V,p[0]);}return [];}
/* 主圖線：[名稱, 數值, 顏色, 虛線（2＝階梯線）, 細線, 旗標 r＝不影響價格範圍] */
function klOv2(b,p,r,sl){
  if(b==='st')return [['超級趨勢多',sl(r.u),'var(--chart-up)'],['超級趨勢空',sl(r.d),'var(--chart-down)']];
  if(b==='piv')return [['樞紐',sl(r.p),'var(--kl-c5)',2,0,'r'],['壓1',sl(r.r1),'var(--chart-up)',2,1,'r'],['撐1',sl(r.s1),'var(--ok)',2,1,'r'],['壓2',sl(r.r2),'var(--chart-up)',2,1,'r'],['撐2',sl(r.s2),'var(--ok)',2,1,'r']];
  return [];}
/* 階梯線：同一個價位畫水平段，換價位就斷開 */
function klStep(a,cx,f){let s='';const hw=a.length>1?(cx(1)-cx(0))/2:3;for(let i=0;i<a.length;i++){if(a[i]==null)continue;let j=i;while(j+1<a.length&&a[j+1]===a[i])j++;s+=`M${(cx(i)-hw).toFixed(1)} ${f(a[i]).toFixed(1)}H${(cx(j)+hw).toFixed(1)}`;i=j;}return s;}
/* 副圖。c＝35a 畫布工具；回傳 null 代表不是這一批的指標 */
function klPane2(sub,c){const {XS,sl,s0,s1,mid,sh,ln,barsAt,guide,zc,nn,p,pj,bars}=c,F1=v=>v5F(v,1),F3=v=>v5F(v,3),F0=v=>v5F(v,0),I='var(--ink)',U='var(--chart-up)',
    fit=(...a)=>{const v=a.flatMap(nn),lo=Math.min(...v),hi=Math.max(...v),g=(hi-lo)||1;return v.length?x=>s1-4-(x-lo)/g*(sh-8):()=>mid;};
  if(sub==='cmf'){const a=sl(XS('cmf')),m=Math.max(.25,...nn(a).map(Math.abs)),f=v=>mid-v/m*(sh/2-4);return {sb:guide(mid,'0')+ln(a,f,I),sname:`蔡金資金流量 CMF (${pj})`,sleg:[['CMF',a,I,F3]]};}
  if(sub==='hv'){const a=sl(XS('hv'));return {sb:ln(a,fit(a),I),sname:`歷史波動率 (${pj})`,sleg:[['年化',a,I,v=>v5FP(v,1)]]};}
  if(sub==='vr'){const a=sl(XS('vr')),v=[...nn(a),70,160],lo=Math.min(...v),hi=Math.max(...v),f=x=>s1-4-(x-lo)/(hi-lo)*(sh-8);return {sb:guide(f(160),'160')+guide(f(70),'70')+ln(a,f,I),sname:`容量比率 VR (${pj})`,sleg:[['VR',a,I,F0]]};}
  /* 三大法人：官方資料約近 60 個交易日，沒有資料的日子留空；只有日 K 對得上日期 */
  if(sub==='inst'){if(_v5.per!=='d')return {sb:`<text x="${c.PX/2}" y="${mid}" text-anchor="middle">三大法人只有日 K 可以看</text>`,sname:'三大法人（張）',sleg:[]};
    const m={};(v5Inst().days||[]).forEach(x=>{m[String(x.date).slice(0,10)]=x;});const g=k=>bars.map(b=>{const x=m[b.d];return x?v5Num(x[k]):null;}),t=g('total'),a=g('foreign'),b=g('trust'),f=zc(t,a,b),n=t.filter(v=>v!=null).length;
    return {sb:n?guide(mid,'0')+barsAt(t,f,mid)+ln(a,f,'var(--kl-c1)')+ln(b,f,'var(--kl-c2)'):`<text x="${c.PX/2}" y="${mid}" text-anchor="middle">這段期間沒有三大法人資料</text>`,sname:'三大法人（張）',sleg:[['合計',t,U,F0],['外資',a,'var(--kl-c1)',F0],['投信',b,'var(--kl-c2)',F0]]};}
  /* 月營收年增率（12/28）：放在股價下面對照。每個月的數字從申報期限的隔天起才畫（期限是次月 10 日，遇假日順延、金管會公告延長的照公告），不會把還沒公布的營收畫到更早的日子；
     那個月沒有資料就留空，不拿前一個月頂替 */
  if(sub==='rev'){const m={};(((((_v5.d||{}).fin_series||{}).revenue_table)||{}).months||[]).forEach(x=>{const v=v5Num(x.yoy);if(v!=null)m[x.period]=v;});
    const dl=klRevDl(klvFull('d')),P=bars.map(b=>klRevPer(b.d,dl)),t=P.map(k=>k in m?m[k]:null),q=P.map((k,i)=>t[i]==null?null:+k.replace('-','')),n=nn(t).length,lo=Math.min(0,...nn(t)),hi=Math.max(0,...nn(t)),f=v=>s1-4-(v-lo)/((hi-lo)||1)*(sh-8),z=f(0);   /* 刻度一定含 0，柱高和數字成比例 */
    return {sb:n?guide(z,'0')+barsAt(t,f,z):`<text x="${c.PX/2}" y="${mid}" text-anchor="middle">這段期間沒有月營收年增率</text>`,sname:'月營收年增率（申報期限隔天起畫）',sleg:[['年增',t,U,v=>v5SP(v,1)],['月份',q,'var(--t2)',v=>`${Math.floor(v/100)}/${v%100}`]]};}
  return null;}
/* 每個月的營收申報期限：10 日；10 日沒有開盤就順延到之後第一個交易日（寧可晚一天，不提早）；公告延長的月份和 34 的 C16_REVX 相同（測試比對） */
const KL_REVX={'2027-02':'2027-02-15'};
function klRevDl(all){const o={};all.forEach(x=>{const k=x.d.slice(0,7);if(+x.d.slice(8,10)>=10&&!o[k])o[k]=x.d;});return Object.assign(o,KL_REVX);}
/* 那一天應該看得到哪個月的營收：期限過了是上個月，之前是上上個月 */
function klRevPer(d,dl){const y=+d.slice(0,4),m=+d.slice(5,7),e=(dl||{})[d.slice(0,7)]||d.slice(0,7)+'-10',k=y*12+m-1-(d>e?1:2);return `${Math.floor(k/12)}-${String(k%12+1).padStart(2,'0')}`;}
KL_DEF.push(
  {k:'st',w:'ov',c:'trend',n:'超級趨勢',ab:'SuperTrend',kw:'超級趨勢 supertrend atr 停損 追蹤',d:'用波動幅度畫出跟著走的一條線，收盤穿過去就翻多或翻空。'},
  {k:'piv',w:'ov',c:'trend',n:'樞紐點',ab:'Pivot',kw:'樞紐 pivot points 支撐 壓力 壓1 撐1',d:'用上個月（週 K 以上用去年）的高低收，算出這一期的參考支撐與壓力。'},
  {k:'inst',w:'sub',c:'chip',n:'三大法人買賣超',ab:'Inst',kw:'三大法人 外資 投信 自營商 籌碼 買超 賣超',d:'每天外資、投信與三大法人合計買賣超幾張。目前有近 60 個交易日左右。'},
  {k:'rev',w:'sub',c:'fund',n:'月營收年增率',ab:'Rev',kw:'月營收 營收 年增 年增率 基本面 revenue yoy',d:'公司每月營收比去年同月增減多少，直接和股價走勢對照。每個月的數字從申報期限（次月 10 日，遇假日順延）的隔天起畫。'},
  {k:'hv',w:'sub',c:'vola',n:'歷史波動率',ab:'HV',kw:'歷史 波動率 historical volatility hv 年化',d:'近一段時間漲跌幅的標準差，換算成一年。'},
  {k:'cmf',w:'sub',c:'vol',n:'蔡金資金流量',ab:'CMF',kw:'蔡金 資金流量 chaikin money flow cmf',d:'收盤靠近高點或低點，搭配成交量看買賣壓。大於 0 偏買盤。'},
  {k:'vr',w:'sub',c:'vol',n:'容量比率',ab:'VR',kw:'容量 比率 volume ratio vr 成交量 量能',d:'上漲日與下跌日的成交量比。高於 160 偏熱，低於 70 偏冷。'}
);
/*lazy:end*/
