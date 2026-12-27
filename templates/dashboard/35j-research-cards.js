/* 2026-12-27 個股研究：重做的卡片（法人堆疊、營收、獲利拆解、估值位置、重點整理、事件與公告、期間報酬、同業比較）。只改呈現，評分與檢查規則仍在 35b。 */
const RS_IN=[['foreign','外資','var(--acc)'],['trust','投信','var(--amber)'],['dealer','自營','var(--kl-c5)']];
/* 法人買賣超：最近 n 個交易日。交易日曆上有、卻沒有資料的日子留空，不補 0 */
function rsFlowDays(IV,n){const D=IV.days,by=new Map(D.map(x=>[String(x.date).slice(0,10),x])),td=(_v5.d||{}).trading_days,ks=[...by.keys()];if(!ks.length)return [];
  const last=ks[ks.length-1],a=Array.isArray(td)?td.filter(x=>x>=ks[0]&&x<=last):[];
  return [...new Set([...ks,...a])].sort().slice(-n).map(d=>by.get(d)||{date:d,miss:1});}
/* 還原收盤價，和技術線圖同一份日線 */
function rsClose(){const o=(_v5.d||{}).ohlcv||{},m=new Map();(o.dates||[]).forEach((x,i)=>{const c=v5Num((o.closes||[])[i]);if(c!=null&&c>0)m.set(String(x).slice(0,10),c);});return m;}
/* 一句話：連幾天買賣（合計張數）；只有一天就看和前一天是否反向 */
function rsFlowSay(IV){const D=IV.days,z=D[D.length-1],y=D[D.length-2];
  const one=([k,n])=>{const s=(IV.streak||{})[k]||0,v=v5Num(z[k]),u=y?v5Num(y[k]):null;if(v==null)return `${n} —`;if(v===0)return `${n} 今日持平`;
    if(Math.abs(s)>1){const a=D.slice(-Math.abs(s)).map(x=>v5Num(x[k])),t=a.length===Math.abs(s)&&a.every(x=>x!=null)?a.reduce((p,x)=>p+x,0):null;return `${n} <b class="${v5C(s)}">連 ${Math.abs(s)} ${s>0?'買':'賣'}</b>${t==null?'':`（${v5S(t)} 張）`}`;}
    return `${n} <b class="${v5C(v)}">${u!=null&&u!==0&&(u>0)!==(v>0)?(v>0?'賣轉買':'買轉賣'):v>0?'買超':'賣超'}</b>（${v5S(v)} 張）`;};
  const t=v5Num((IV.sum20||{}).total);return RS_IN.slice(0,2).map(one).join(' · ')+(t==null?'':` · 近 20 日三大法人合計 <b class="${v5C(t)}">${v5S(t)}</b> 張`);}
function rsFlowChart(D,off,h){const S=RS_IN.filter(x=>!off[x[0]]),C=rsClose(),px=D.map(x=>C.get(x.date)??null),hasP=px.filter(v=>v!=null).length>1,L=D[D.length-1];
  return rmStack({n:D.length,xl:i=>v5Md(D[i].date),bars:S.map(([k,,c])=>({v:D.map(x=>v5Num(x[k])),c})),
    rd:i=>{const x=D[i];return `<b>${v5Md(x.date)}</b>`+(x.miss?'<span>這天沒有法人資料</span>':S.map(([k,n,c])=>`<span class="rm-k">${rmDot(c)}${n} <b class="${v5C(x[k])}">${v5S(x[k])}</b></span>`).join(''))+(hasP?`<span>收盤 <b>${v5F(px[i])}</b></span>`:'');},
    aria:`近 ${D.length} 個交易日三大法人買賣超（張）${hasP?'與收盤價':''}，最新 ${v5Md(L.date)}`},h,hasP?{h:56,lines:[{v:px,c:'var(--ink)'}]}:null);}
const rsSet=(k,v)=>{_v5[k]=v;v5Draw();};
const rmDot=c=>`<i style="background:${c}"></i>`;
function rsFlowTog(k){const o=Object.assign({},_v5.cfOff);o[k]=!o[k];if(RS_IN.every(x=>o[x[0]]))return;_v5.cfOff=o;v5Draw();}
function rsHold(fm){const d=_v5.d||{},fh=(fm&&fm.foreign_hold)||{},x=d.foreign_holding||{};   /* 外資持股：逐日資料優先，沒有才用官方最新一期 */
  if(fh.latest&&v5Num(fh.latest.ratio)!=null)return {r:fh.latest.ratio,d:String(fh.date||'').slice(5).replace('-','/'),c:v5Num(fh.chg5)};
  if(v5Num(x.ratio)!=null&&x.source!=='finmind')return {r:x.ratio,d:v5Wd(x.date),c:null};return {r:null,d:'',c:null};}
function rsFlowC(){const fm=_v5.fm,IV=v5Inst(),n=_v5.cfN===60?60:20,D=rsFlowDays(IV,n),off=_v5.cfOff||{},z=IV.days[IV.days.length-1],s20=IV.sum20||{},H=rsHold(fm),ch=(fm&&fm.chips)||{};
  const hold=`<div class="o-stat">外資持股${H.d?`（${H.d}）`:''}<b>${v5FP(H.r,2)}${H.c!=null?` <small class="${v5C(H.c)}" title="近 5 日變化（百分點）">${v5S(H.c,2)}</small>`:''}</b></div>`;
  if(!z)return v5Card('o-c12','三大法人買賣超','',v5Empty('沒有法人資料','目前沒有這檔的三大法人買賣超資料（部分上櫃股票不在來源內，或今日尚未公布）。')+(H.r!=null?`<div class="o-inset rs-g4">${hold}</div>`:''));
  const mt=`單位：張 · 資料到 ${v5Md(IV.latest)}${ch.stale&&(ch.days||[]).length?' · 部分沿用前次取得的資料'+v5Stale(ch).replace(' · 沿用前次取得',''):''}`;
  if(D.length<2)return v5Card('o-c12','三大法人買賣超',mt,`<div class="rs-col"><div class="o-inset rs-g4">${RS_IN.map(([k,nm])=>`<div class="o-stat">${nm}<b class="${v5C(z[k])}">${v5S(z[k])}</b></div>`).join('')}${hold}</div><div class="o-lbl">${(_v5.d.ticker||'').includes('.TWO')&&fm&&fm.public_only?'櫃買中心的公開資料只提供最新一日，沒有歷史，所以不畫圖。':'目前只有一個交易日的資料，兩日以上才畫圖。'}</div></div>`);
  const miss=v=>`<b style="font-size:12px;font-weight:400;color:var(--t3)">${v}</b>`,why=IV.days.length<20?`只有 ${IV.days.length} 日資料`:'資料不連續';
  const row=x=>`<tr><td class="o-mono">${v5Md(x.date)}</td>${['foreign','trust','dealer','total'].map(k=>`<td class="${v5C(x[k])}">${v5S(x[k])}</td>`).join('')}</tr>`;
  return v5Card('o-c12','三大法人買賣超',mt,`<div class="rs-col"><p class="rs-say">${rsFlowSay(IV)}</p>
    <div class="rm-lg" role="group" aria-label="顯示哪些法人">${RS_IN.map(([k,nm,c])=>`<button type="button" aria-pressed="${!off[k]}" onclick="rsFlowTog('${k}')"><span class="rm-k">${rmDot(c)}${nm}</span></button>`).join('')}</div>
    ${rsFlowChart(D,off,170)}
    <div class="o-lbl">柱在零線上是買超、線下是賣超；上方細線是還原收盤價。${D.some(x=>x.miss)?`其中 ${D.filter(x=>x.miss).length} 個交易日沒有法人資料，留空。`:''}${D.length<n?`目前只有 ${D.length} 個交易日。`:''}</div>
    <div class="o-inset rs-g4">${RS_IN.map(([k,nm])=>`<div class="o-stat">${nm} 20 日合計${s20.n&&s20[k]!=null?`<b class="${v5C(s20[k])}">${v5S(s20[k])}</b>`:miss(why)}</div>`).join('')}${hold}</div>
    <details class="r-more"><summary>看每日明細（${D.filter(x=>!x.miss).length} 日）</summary><div class="x-sc"><table class="r-t"><thead><tr><th>日期</th><th>外資</th><th>投信</th><th>自營</th><th>合計</th></tr></thead><tbody>${D.filter(x=>!x.miss).reverse().map(row).join('')}</tbody></table></div></details></div>`,
    `<div class="o-tabs" role="group" aria-label="期間">${[20,60].map(k=>`<button type="button" class="tab${k===n?' on':''}" aria-pressed="${k===n}" onclick="rsSet('cfN',${k})">${k} 日</button>`).join('')}</div>`);}
