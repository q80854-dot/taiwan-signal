/*lazy:start mkt*/
// ===== 2026-12-27 總經：指標小卡、美債殖利率曲線、詳細面板。資料是 /api/macro（官方來源、排程更新），沒有就顯示「—」 =====
/* key＝面板目前的指標、rng＝區間（年，0＝全部）、h＝各指標完整歷史、ten＝曲線選到的年期 */
var _mac={d:void 0,ec:null,rg:void 0,key:null,rng:5,h:{},ten:3,ret:null};
/* [鍵, 小卡名稱, 圖形（step 階梯、bar 長條、line 折線＋2% 參考線、sig 燈號）, 這是什麼, 較前次的說法] */
const MAC_C=[
  ['fed_target','聯準會利率','step','聯準會訂的美國短期利率目標區間。升息會讓借錢變貴，美元與美債殖利率通常跟著變動。圖和歷史數字用區間上緣。','較上次'],
  ['ust_10y','美國 10 年期殖利率','line0','美國政府借 10 年的利率，全球股票與房貸的定價常拿它當基準。','較前一日'],
  ['us_cpi_yoy','美國通膨（CPI 年增）','line','美國消費者物價和一年前相比漲了多少。聯準會的長期通膨目標是 2%（以 PCE 物價指數衡量，和 CPI 略有不同）。','較前月'],
  ['us_unemp','美國失業率','bar','美國想工作但找不到工作的人占勞動力的比例，已做季節調整。','較前月'],
  ['cbc_rate','台灣央行利率','step','中央銀行的重貼現率，也就是銀行向央行借錢的利率，是台灣利率的基準。','較上次'],
  ['tw_cpi_yoy','台灣通膨（CPI 年增）','line','台灣消費者物價和一年前相比漲了多少，主計總處公布的總指數年增率。','較前月'],
  ['tw_unemp','台灣失業率','bar','台灣失業人數占勞動力的比例，未做季節調整，畢業季前後常會升高。','較前月'],
  ['tw_signal','台灣景氣燈號','sig','國發會用 9 項指標合成 9 到 45 分，分成五種燈：藍（低迷）、黃藍、綠（穩定）、黃紅、紅（熱絡）。','較前月'],
  ['us_pce','美國通膨（PCE 年增）','line','美國人實際花錢買的東西漲了多少。聯準會 2% 的長期目標看的就是這個數字。','較前月'],
  ['tw_gdp','台灣經濟成長率','bar0','台灣經濟和去年同一季相比成長多少，主計總處公布。先公布概估，之後可能修正。','較前季'],
  ['tw_export','台灣出口年增','bar0','以美元計，出口金額和去年同月相比增減多少，財政部公布。農曆年落在 1 月或 2 月，這兩個月常大起大落。','較前月'],
  ['tw_import','台灣進口年增','bar0','以美元計，進口金額和去年同月相比增減多少，財政部公布。原料與設備採購占大宗。','較前月'],
  ['tw_orders','外銷訂單年增','bar0','以美元計，台灣廠商接到的國外訂單和去年同月相比增減多少，經濟部公布。','較前月'],
  ['tw_ip','工業生產年增','bar0','台灣工廠、電力等的產出和去年同月相比增減多少，經濟部公布。','較前月'],
  ['tw_m1b','M1B 年增','line0','隨時可以動用的錢（現金加活期存款）和去年同月相比增減多少，中央銀行公布。','較前月'],
  ['tw_fxr','台灣外匯存底','line0','中央銀行持有的外匯。增減來自投資收益、各國貨幣兌美元的匯率變動，以及央行進出匯市。','較前月'],
  ['us_core_cpi','美國核心 CPI 年增','line','扣掉食物與能源的物價漲幅，起伏較小，用來看通膨的長期方向。','較前月'],
  ['tw_core_cpi','台灣核心 CPI 年增','line','扣掉蔬菜水果與能源的物價漲幅，起伏較小，用來看通膨的長期方向。','較前月'],
  ['usdtwd','美元兌新台幣','line0','1 美元可以換多少新台幣。數字上升代表台幣貶值，下降代表台幣升值。','較前一日']];
/* 總經分頁的兩段：先看錢的價格與物價，再看台灣的產出與接單 */
const MAC_G=[['利率、通膨與就業',['fed_target','ust_10y','us_cpi_yoy','us_pce','us_unemp','cbc_rate','tw_cpi_yoy','tw_unemp']],['台灣景氣與出口',['tw_signal','tw_gdp','tw_export','tw_orders','tw_ip','tw_import','tw_m1b','tw_fxr']]];
const macC=k=>MAC_C.find(c=>c[0]===k)||[k,k,'line0','',''];
const MAC_LT={'藍':'#2f6fd0','黃藍':'#4aa3a2','綠':'#2e9e5b','黃紅':'#e08a1e','紅':'#d23b34'};
const macT=p=>{p=String(p);return Date.parse((p[4]==='Q'?`${p.slice(0,4)}-${String(p[5]*3-2).padStart(2,'0')}-01`:p.length===7?p+'-01':p)+'T00:00:00Z');};
/* 期別：月資料「11 月」、日資料「12/24」；不是今年就帶年份 */
function macP(p){if(!p)return '—';p=String(p);const y=p.slice(0,4)===x7Today().slice(0,4)?'':p.slice(0,4);return p[4]==='Q'?`${y?y+' 年':''}第 ${p[5]} 季`:p.length===7?`${y?y+' 年 ':''}${+p.slice(5)} 月`:`${y?y+'/':''}${c16Md(p)}`;}
const macN=(e,v)=>v==null?'—':v5F(v,e.digits||0);
const macU=e=>e.unit==='%'?' 百分點':e.unit?' '+e.unit:'';
/* 大數字：聯準會是區間；有效位數照官方 */
function macBig(k,e){if(!e||e.value==null)return '—';if(k==='fed_target'&&e.low!=null)return `${macN(e,e.low)}–${macN(e,e.value)}%`;return macN(e,e.value)+(e.unit==='%'?'%':'');}
function macDiff(e,a,b){if(a==null||b==null)return null;return Number((a-b).toFixed(e.digits||0));}
/* 日資料中間缺了幾天（連假、來源缺漏）就寫出比較的日期，不寫「前一日」 */
function macChg(k,e){const d=e&&macDiff(e,e.value,e.prev);if(d==null)return '';const w=e.freq==='D'&&e.prev_period&&macT(e.period)-macT(e.prev_period)>4*864e5?`較 ${macP(e.prev_period)}`:macC(k)[4];return `${w} ${d===0?'持平':v5S(d,e.digits||0)+macU(e)}`;}
/* 下次公布：只用已查證的日程（會議日程、美國數據公布排程）；沒有可靠日期就不寫。今天的事件過了公布時刻就看下一次 */
function macNext(k){const t=x7Today(),hm=new Date(Date.now()+8*3600e3).toISOString().slice(11,16),up=(d,h)=>d>t||(d===t&&(!h||h>hm)),say=d=>d?`下次 ${c16Md(d)}`:'';
  if(k==='fed_target'){const m=C9_FOMC.find(d=>up(x7Add(d,1),c16Dst(d)?'02:00':'03:00'));return say(m&&x7Add(m,1));}
  if(k==='cbc_rate')return C16_CBC.includes(t)?'今日會後公布':say(C16_CBC.find(d=>d>t));
  const n=(((_mac.d||{}).series||{})[k]||{}).next;if(n&&n.d&&up(n.d,n.t))return n.by?`${c16Md(n.d)} 前公布`:say(n.d);
  const re={us_cpi_yoy:/消費者物價指數（CPI）/,us_core_cpi:/消費者物價指數（CPI）/,us_unemp:/^失業率/}[k];if(!re)return '';
  const e=(((_mac.ec||{}).events)||[]).filter(x=>re.test(x.zh||'')&&up(x.date,x.time)&&x.actual==null).sort((a,b)=>String(a.date).localeCompare(String(b.date)))[0];return say(e&&e.date);}
function macPer(k,e){if(!e||!e.period)return '尚未取得';if(e.pending)return `待確認 ${c16Md(e.pending)} 會議決議`;return e.freq==='S'?`${macP(e.since)} 起`:e.freq==='M'||e.freq==='Q'?`${macP(e.period)}資料`:macP(e.period);}
/* 小圖：100×34，寬度拉伸，線寬不變。長條從 0 起算；不足兩點就不畫 */
/* 每月資料：官方有一個月沒公布，就留一個空格（值 null），不往前補位、不連過去 */
function macFill(a){if(a.length<2||a.some(p=>String(p[0]).length!==7))return a;const o=[];a.forEach(p=>{const n=o.length?o[o.length-1][0]:null;if(n){let [y,m]=n.split('-').map(Number);for(let g=0;g<60;g++){m++;if(m>12){m=1;y++;}const q=y+'-'+String(m).padStart(2,'0');if(q>=p[0])break;o.push([q,null]);}}o.push(p);});return o;}
/* 缺月的原因：年增率會因為去年同月沒有指數而算不出來，那不是官方這個月沒公布 */
function macWhy(k,ms){const yo=k==='us_cpi_yoy'?ms.filter(m=>ms.includes((+m.slice(0,4)-1)+m.slice(4))||m==='2026/10'):[],no=ms.filter(m=>!yo.includes(m));
  return (no.length?`${no.join('、')} 官方沒有公布${no.includes('2025/10')&&/^us_(cpi_yoy|unemp)$/.test(k)?'（美國政府停擺，當月沒有調查）':''}。`:'')+(yo.length?`${yo.join('、')} 缺去年同月的指數，算不出年增率。`:'');}
const macMiss=a=>a.filter(p=>p[1]==null).map(p=>p[0].replace('-','/'));
function macSpark(k,e){const ty=macC(k)[2],a0=((e&&e.spark)||[]).filter(p=>p[1]!=null),a=ty==='step'?a0:macFill(a0);if(a.length<2)return '<span class="mac-no">尚未取得</span>';
  const W=100,H=34;
  if(ty==='sig')return `<span class="mac-dots" aria-hidden="true">${a.slice(-12).map(p=>`<i style="background:${p[1]==null?'transparent':MAC_LT[p[2]]||'var(--s3)'}"></i>`).join('')}</span>`;
  if(ty==='bar0'){const b=a.slice(-24),v=b.map(p=>p[1]).filter(z=>z!=null),hi=Math.max(0,...v),lo=Math.min(0,...v),rg=(hi-lo)||1,w=W/b.length,z=hi/rg*(H-2)+1;return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><path d="M0 ${z.toFixed(2)} H${W}" class="mac-gr" vector-effect="non-scaling-stroke"/>${b.map((p,i)=>{if(p[1]==null)return '';const h=Math.abs(p[1])/rg*(H-2);return `<rect x="${(i*w+.4).toFixed(2)}" y="${(p[1]>=0?z-h:z).toFixed(2)}" width="${(w-.8).toFixed(2)}" height="${h.toFixed(2)}" fill="var(--${i===b.length-1?'ink':'line2'})"/>`;}).join('')}</svg>`;}
  if(ty==='bar'){const b=a.slice(-24),mx=Math.max(...b.map(p=>p[1]??0))||1,w=W/b.length;return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${b.map((p,i)=>{if(p[1]==null)return '';const h=p[1]/mx*(H-2);return `<rect x="${(i*w+.4).toFixed(2)}" y="${(H-h).toFixed(2)}" width="${(w-.8).toFixed(2)}" height="${h.toFixed(2)}" fill="var(--${i===b.length-1?'ink':'line2'})"/>`;}).join('')}</svg>`;}
  const v=a0.map(p=>p[1]);if(ty==='line')v.push(2);const lo=Math.min(...v),hi=Math.max(...v),rg=(hi-lo)||1,t0=macT(a[0][0]),t1=ty==='step'?Math.max(macT(a[a.length-1][0]),macT(e.period)):macT(a[a.length-1][0]);
  const X=p=>((macT(p)-t0)/((t1-t0)||1)*W).toFixed(2),Y=n=>(2+(1-(n-lo)/rg)*(H-4)).toFixed(2);
  const d=a.map((p,i)=>i?(ty==='step'?`H${X(p[0])} V${Y(p[1])}`:p[1]==null?'':`L${X(p[0])} ${Y(p[1])}`):`M${X(p[0])} ${Y(p[1])}`).join(' ')+(ty==='step'?` H${W}`:'');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${ty==='line'?`<path d="M0 ${Y(2)} H${W}" class="mac-ref"/>`:''}<path d="${d}" class="mac-ln"/></svg>`;}
/* 小圖的起訖期別：畫幾期就標幾期（長條與燈號只畫最後幾期），不讓人猜橫軸有多長 */
function macAxis(k,e){const ty=macC(k)[2],a0=((e&&e.spark)||[]).filter(p=>p[1]!=null),a=ty==='step'?a0:macFill(a0);if(a.length<2)return '';
  const b=ty==='sig'?a.slice(-12):ty==='bar0'||ty==='bar'?a.slice(-24):a,z=ty==='step'&&e.period&&macT(e.period)>macT(b[b.length-1][0])?e.period:b[b.length-1][0];return `<span class="mac-x"><span>${v5E(macP(b[0][0]))}</span><span>${v5E(macP(z))}</span></span>`;}
function macCard(k){const e=((_mac.d||{}).series||{})[k]||null,c=macC(k),big=macBig(k,e),lt=k==='tw_signal'&&e&&e.light&&e.value!=null?e.light:'',nx=macNext(k),per=macPer(k,e),chg=e?macChg(k,e):'';
  return `<button type="button" class="mac-c" data-k="${k}" onclick="macOpen('${k}')" aria-haspopup="dialog" aria-label="${v5E(`${c[1]} ${big}${e&&e.value!=null&&e.unit==='億美元'?' 億美元':''}${lt?' 分，'+lt+'燈':''}，${per}${chg?'，'+chg:''}${nx?'，'+nx:''}。看走勢`)}">
    <span class="mac-n">${c[1]}</span><span class="mac-v"><b>${big}</b>${e&&e.value!=null&&e.unit==='億美元'?'<small>億美元</small>':''}${lt?`<em style="--lt:${MAC_LT[lt]}">${lt}燈</em>`:''}</span><span class="mac-g">${chg||(e&&e.pending?`上次 ${macN(e,e.last_known)}%`:'—')}</span>
    <span class="mac-sp">${macSpark(k,e)}</span>${macAxis(k,e)}<span class="mac-f"><span>${e&&e.period?per:''}${e&&e.stale?'　沿用':''}</span>${nx?`<span>${nx}</span>`:''}</span></button>`;}
function macCards(){const d=_mac.d,ld=d===void 0,bad=!ld&&(!d||!d.series),old=!ld&&!bad&&MAC_C.some(c=>(d.series[c[0]]||{}).stale);
  const src=((d||{}).attribution||[]).map(a=>`<p>${v5E(a.t)} <a href="${escH(safeU(a.u))}" target="_blank" rel="noopener noreferrer">${v5E(a.l)}</a></p>`).join('');
  /* 沒有取得的不排一整排「—」，合成一行講清楚 */
  const has=k=>{const e=((d||{}).series||{})[k];return !!e&&(e.value!=null||!!e.pending);},no=MAC_G.flatMap(g=>g[1]).filter(k=>!has(k)).map(k=>macC(k)[1]);
  return v5Card('o-c12 mac-card','官方經濟數字',`點一下看走勢與歷史數字${old?'　標「沿用」的這次沒有更新到':''}`,`${ld?'<div class="mac-note" role="status">資料讀取中</div>':bad?'<div class="x6-fail" role="status"><b>總經資料這次沒有載入</b><span>不代表沒有公布。</span>'+reBtn+'</div>':''}${MAC_G.map(([n,K])=>{const h=K.filter(has);return h.length?`<h3 class="mac-h3">${n}</h3><div class="mac-g8">${h.map(macCard).join('')}</div>`:'';}).join('')}${!ld&&!bad&&no.length?`<p class="mp-no">${v5E(no.join('、'))}：尚未取得，不代表沒有公布。</p>`:''}${src?`<details class="mac-src"><summary>資料來源與授權</summary>${src}</details>`:''}`,'',' id="mac-cards"');}

// ---------- 台美對照：同一件事、同一期才相減；圖上每個點都是官方數字 ----------
/* [鍵, 名稱, 台灣, 美國, 差距的小數位, 比較時要知道的事] */
const MAC_TU=[['rate','政策利率','cbc_rate','fed_target',3,'美國是聯準會目標區間的上緣，台灣是中央銀行重貼現率，兩者都是各國的政策利率，但操作方式不同。圖上每個月取月底適用的利率，本月取到今天為止。'],
  ['cpi','通膨（CPI 年增）','tw_cpi_yoy','us_cpi_yoy',1,'兩國的消費內容與權重不同，適合看方向與高低，不適合當成生活成本的差別。'],
  ['core','核心通膨','tw_core_cpi','us_core_cpi',1,'台灣扣掉蔬菜水果與能源，美國扣掉食物與能源，範圍不完全一樣。'],
  ['une','失業率','tw_unemp','us_unemp',1,'美國已做季節調整，台灣沒有，所以台灣在畢業季前後會自然升高。']];
const macYm=(p,n)=>{const t=+p.slice(0,4)*12+ +p.slice(5,7)-1+n;return `${Math.floor(t/12)}-${String(t%12+1).padStart(2,'0')}`;};
/* 月份 → 值。會議才調整的利率：那個月底適用的利率；只算到最後確認過的日期，會議結果待確認時不往後延伸 */
function macMo(e){const m=new Map();if(!e)return m;const a=(e.spark||[]).filter(p=>p[1]!=null);if(e.freq!=='S'){a.forEach(p=>m.set(String(p[0]).slice(0,7),p[1]));return m;}
  if(!a.length)return m;const end=[x7Today().slice(0,7),e.pending&&macYm(e.pending,-1),e.stale&&e.period&&String(e.period).slice(0,7)].filter(Boolean).sort()[0];
  for(let k=String(a[0][0]).slice(0,7),i=0,g=0;k<=end&&g<400;k=macYm(k,1),g++){while(i+1<a.length&&String(a[i+1][0]).slice(0,7)<=k)i++;m.set(k,a[i][1]);}return m;}
/* 差距＝美國減台灣。月資料取兩邊都有的最近一個月；利率取現在各自適用的。不能算就說原因（w），不拿別的數字代替 */
function macTuGap(r){const S=(_mac.d||{}).series||{},a=S[r[2]],b=S[r[3]];const no=k=>{const e=S[k];return !e||e.value==null&&!e.pending;};if(no(r[2])||no(r[3]))return {w:no(r[2])&&no(r[3])?'兩邊都尚未取得':'缺一邊，不計算'};const f=x=>Number(x.toFixed(r[4]));
  if(r[0]==='rate')return a.pending||b.pending?{w:'會議結果待確認，不計算'}:a.stale||b.stale?{w:'有一邊沿用舊資料，不計算'}:{d:f(b.value-a.value),p:''};
  const A=macMo(a),B=macMo(b),k=[...A.keys()].filter(x=>B.has(x)).sort().pop();return k?{d:f(B.get(k)-A.get(k)),p:k,near:B.get(k)!==A.get(k)}:{w:'沒有共同月份，不計算'};}
const macTuN=(r,d)=>v5F(Math.abs(d),r[0]==='rate'?(Number(Math.abs(d).toFixed(2))===Math.abs(d)?2:3):r[4]);
const macTuS=(r,g)=>g.d===0?g.near?`相差不到 ${v5F(.1,r[4])}`:'相同':`${g.d>0?'美國':'台灣'}高 ${macTuN(r,g.d)}`;
function macTwus(){const d=_mac.d,S=(d||{}).series||{},W=(c,b)=>v5Card('o-c12 mac-card','台美對照',c,b,'',' id="mac-tu"');if(d===void 0)return W('','<div class="mac-note" role="status">資料讀取中</div>');
  const has=k=>S[k]&&(S[k].value!=null||S[k].pending),R=MAC_TU;if(!R.some(r=>has(r[2])||has(r[3])))return W('',v5Empty(d&&d.series?'兩國的官方數字都尚未取得':'總經資料這次沒有載入','不代表沒有公布。'));
  const cell=k=>{const e=S[k];if(!has(k))return '<span class="mac-tu0">尚未取得</span>';const c=macChg(k,e);
      return `<button type="button" data-k="${k}" onclick="macOpen('${k}')" aria-haspopup="dialog" aria-label="${v5E(`${macC(k)[1]} ${macBig(k,e)}，${macPer(k,e)}${c?'，'+c:''}${e.stale?'，沿用上次的數字':''}。看走勢`)}"><b>${macBig(k,e)}</b><small>${v5E(macPer(k,e))}${e.stale?'（沿用）':''}</small>${c?`<small>${v5E(c)}</small>`:''}</button>`;},
    nx=k=>macNext(k).replace(/^下次 /,'')||'未列日程';
  const row=r=>{const g=macTuGap(r);return `<tr><th scope="row">${r[1]}</th><td data-l="台灣">${cell(r[2])}</td><td data-l="美國">${cell(r[3])}</td><td class="g" data-l="差距">${!g.w?`<b>${macTuS(r,g)}</b><small>${g.d===0&&!g.near?'':'個百分點'}${g.p?`${g.d===0&&!g.near?'':'，'}都用 ${v5E(macP(g.p))}`:''}</small>`:`<span class="mac-tu0">${g.w}</span>`}</td><td class="n" data-l="下次公布"><span>台灣 ${v5E(nx(r[2]))}</span><span>美國 ${v5E(nx(r[3]))}</span></td></tr>`;};
  const c=macTuCur(R);
  return W('差距是美國減台灣；點數字看完整歷史',`<table class="mac-tu"><thead><tr><th scope="col">項目</th><th scope="col">台灣</th><th scope="col">美國</th><th scope="col">差距</th><th scope="col">下次公布</th></tr></thead><tbody>${R.map(row).join('')}</tbody></table>
    <div class="mac-rg" role="group" aria-label="圖表要看哪一項">${R.map(r=>`<button type="button" data-k="tu-${r[0]}" aria-pressed="${r===c}" onclick="macTuSet('${r[0]}')">${r[1].replace('（CPI 年增）','')}</button>`).join('')}</div>
    <div id="mac-tuc">${macTuChart(c)}</div><details class="mac-src"><summary>比較時要注意的事</summary>${R.map(r=>`<p>${r[1]}：${r[5]}</p>`).join('')}<p>經濟成長率沒有放進來：台灣公布的是和去年同季相比，美國公布的是季增年率，兩個算法不能直接相減。</p></details>`);}
const macTuCur=R=>R.find(r=>r[0]===_mac.tu)||R[0];
/* 近 60 個月；缺的月份斷開，不補值、不連線 */
function macTuData(r){const S=(_mac.d||{}).series||{},A=macMo(S[r[2]]),B=macMo(S[r[3]]),K=[...new Set([...A.keys(),...B.keys()])].sort();if(!K.length)return null;const z=K[K.length-1],a=[];for(let k=macYm(z,-59);k<=z;k=macYm(k,1))a.push(k);
  while(a.length&&!A.has(a[0])&&!B.has(a[0]))a.shift();return {k:a,a:a.map(x=>A.has(x)?A.get(x):null),b:a.map(x=>B.has(x)?B.get(x):null)};}
function macTuChart(r){const q=macTuData(r),S=(_mac.d||{}).series||{};if(!q||q.k.length<2)return v5Empty('歷史數字還不夠，畫不出走勢','');
  const dg=k=>(S[k]||{}).digits||0,f=(v,k)=>v==null?'—':v5FP(v,dg(k));
  return `<p class="mac-lg"><span><i class="mac-k"></i>台灣</span><span><i class="mac-k mac-tul"></i>美國</span><span>${q.k[0].replace('-','/')}～${q.k[q.k.length-1].replace('-','/')}，${r[0]==='rate'?(q.k[q.k.length-1]===x7Today().slice(0,7)?'每月月底適用的利率，本月是到今天為止':'每月月底適用的利率'):'每月一點，缺的月份斷開'}</span></p>`+rmLine({n:q.k.length,xl:i=>`${q.k[i].slice(2,4)}/${+q.k[i].slice(5)}`,rd:i=>`<b>台灣 ${f(q.a[i],r[2])}　美國 ${f(q.b[i],r[3])}</b><small>${q.k[i].replace('-','/')}</small>`,
    aria:`台灣與美國的${r[1]}，近 ${q.k.length} 個月`,lines:[{v:q.a,c:'var(--ink)',step:r[0]==='rate'},{v:q.b,c:'var(--acc)',step:r[0]==='rate'}],fy:v=>v5F(v,[1,2,3].find(n=>Math.abs(v-Number(v.toFixed(n)))<1e-6)||3)},170);}
function macTuRm(){const b=document.getElementById('mac-tuc');if(b&&b.querySelector('.rm')&&!b.querySelector('.rm-pl svg'))rmMount(b,1);}
function macTuSet(k){_mac.tu=k;const R=MAC_TU.find(r=>r[0]===k),b=document.getElementById('mac-tuc');if(!R||!b)return;document.querySelectorAll('#mac-tu .mac-rg button').forEach(x=>x.setAttribute('aria-pressed',x.dataset.k==='tu-'+k));const q=_rmQ.length;b.innerHTML=macTuChart(R);macTuRm();_rmQ.length=q;}

// ---------- 殖利率曲線 ----------
const MAC_L=[['now','現在','mac-l0'],['m1','約 1 個月前','mac-l1'],['y1','約 1 年前','mac-l2']];
function macShape(v){return v==null?'—':v<0?'倒掛':v<=0.5?'平坦':'正斜率';}
function macCurve(){const c=(_mac.d||{}).curve,mt='美國政府借 3 個月到 30 年的利率';
  if(!c||!c.now)return v5Card('o-c8 mac-card','美債殖利率曲線',mt,v5Empty(_mac.d===void 0?'資料讀取中':'殖利率資料尚未取得',''),'',' id="mac-curve"');
  const L=MAC_L.filter(l=>c[l[0]]).map(l=>c.stale&&l[0]==='now'?['now','最近一筆',l[2]]:l),sp=c.spread,f=v=>v==null?'—':v5F(v,2);
  const tb=`<div class="mac-tw"><table class="mac-t"><thead><tr><th scope="col">日期</th>${c.tenors.map((n,i)=>`<th scope="col" data-i="${i}">${v5E(n)}</th>`).join('')}</tr></thead><tbody>${L.map(l=>`<tr><th scope="row"><i class="mac-k ${l[2]}"></i>${v5E(macP(c[l[0]].date))}</th>${c[l[0]].v.map((v,i)=>`<td data-i="${i}">${f(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  const s=(c.spread_y1||[]),lo=c.spread_min||null;
  return v5Card('o-c8 mac-card','美債殖利率曲線',`${mt}　${v5E(macP(c.now.date))}${c.stale?'　沿用':''}`,`<div class="mac-cv"><div class="mac-cl"><p class="mac-say">10 年減 3 個月 <b>${sp?v5S(sp[1],2)+' 個百分點':'—'}</b>，${sp?macShape(sp[1]):'資料未取得'}</p>
    <div class="mac-lg">${L.map(l=>`<span><i class="mac-k ${l[2]}"></i>${l[1]}（${v5E(macP(c[l[0]].date))}）</span>`).join('')}${L.length<3?'<span>較早日期的資料尚未取得</span>':''}</div><div id="mac-csvg" class="mac-csvg"></div>
    <div class="mac-ten" role="group" aria-label="選一個年期看三個日期的殖利率">${c.tenors.map((n,i)=>`<button type="button" aria-pressed="${i===_mac.ten}" onclick="macTen(${i})" onmouseenter="macTen(${i})">${v5E(n)}</button>`).join('')}</div><p class="mac-rd" id="mac-rd" role="status"></p></div>
    <div class="mac-cr">${tb}${s.length>1?`<div class="mac-sprd"><span class="o-lbl">近一年「10 年減 3 個月」，圖上每週一點，虛線是 0${lo?`；每日資料最低 ${v5S(lo[1],2)}（${v5E(macP(lo[0]))}）`:''}</span><div id="mac-ssvg"></div></div>`:''}
      <p class="mac-note">短天期高於長天期稱為倒掛。歷史上常出現在景氣轉弱之前，但時間不固定，不能拿來預測哪一天。</p></div></div>`,'',' id="mac-curve"');}
function macTen(i){_mac.ten=i;const c=(_mac.d||{}).curve;if(!c)return;document.querySelectorAll('#mac-curve .mac-ten button').forEach((b,j)=>b.setAttribute('aria-pressed',j===i));
  document.querySelectorAll('#mac-curve [data-i]').forEach(x=>x.classList.toggle('on',+x.dataset.i===i));document.querySelectorAll('#mac-csvg circle').forEach(x=>x.setAttribute('r',+x.dataset.j===i?5:3));
  const r=document.getElementById('mac-rd');if(r)r.innerHTML=`<b>${v5E(c.tenors[i])}</b>${MAC_L.filter(l=>c[l[0]]).map(l=>`<span>${v5E(macP(c[l[0]].date))} ${v5FP(c[l[0]].v[i],2)}</span>`).join('')}`;}
/* 刻度：3～5 條、取 1／2／2.5／5 的倍數 */
function macTicks(lo,hi,n=4){const r=(hi-lo)||1,p=Math.pow(10,Math.floor(Math.log10(r/n))),s=[1,2,2.5,5,10].map(m=>m*p).find(x=>r/x<=n)||p*10,o=[];for(let v=Math.ceil(lo/s-1e-9)*s;v<=hi+s*1e-6;v+=s)o.push(+v.toFixed(6));return {t:o,dg:s>=1?0:Math.min(3,Math.ceil(-Math.log10(s)-1e-9)+(/25/.test(String(s))?1:0))};}
function macCurveDraw(){const el=document.getElementById('mac-csvg'),c=(_mac.d||{}).curve;if(!el||!c||!c.now)return;
  const W=Math.max(260,el.clientWidth||340),H=200,n=c.tenors.length,L=MAC_L.filter(l=>c[l[0]]),v=L.flatMap(l=>c[l[0]].v).filter(x=>x!=null),lo=Math.min(...v),hi=Math.max(...v),pd=(hi-lo)*.12||.2,a=lo-pd,b=hi+pd;
  const X=i=>(i+.5)*W/n,Y=x=>10+(1-(x-a)/(b-a))*(H-20),k=macTicks(a,b);
  el.innerHTML=`<svg width="${W}" height="${H}" role="img" aria-label="${v5E(`殖利率曲線，${macP(c.now.date)}：${c.tenors.map((t,i)=>t+' '+v5FP(c.now.v[i],2)).join('、')}`)}">${k.t.map(t=>`<path d="M0 ${Y(t).toFixed(1)} H${W}" class="mac-gr"/><text x="0" y="${(Y(t)-3).toFixed(1)}" class="mac-ax">${v5FP(t,k.dg)}</text>`).join('')}${L.slice().reverse().map(l=>{const p=c[l[0]].v.map((x,i)=>x==null?null:[X(i),Y(x),i]).filter(Boolean);return `<path d="${gapPath(c[l[0]].v,i=>X(i).toFixed(1),v=>Y(v).toFixed(1))}" class="mac-p ${l[2]}"/>${l[0]==='now'?p.map(q=>`<circle cx="${q[0].toFixed(1)}" cy="${q[1].toFixed(1)}" r="3" data-j="${q[2]}" class="mac-pt"/>`).join(''):''}`;}).join('')}</svg>`;
  const s=document.getElementById('mac-ssvg'),d=c.spread_y1||[];if(s&&d.length>1){const w=Math.max(220,s.clientWidth||320),h=64,y=d.map(p=>p[1]).concat(0),l=Math.min(...y),u=Math.max(...y),rg=(u-l)||1,t0=macT(d[0][0]),t1=macT(d[d.length-1][0]),yy=z=>4+(1-(z-l)/rg)*(h-8);
    s.innerHTML=`<svg width="${w}" height="${h}" role="img" aria-label="近一年 10 年減 3 個月利差，最新 ${v5E(v5S(d[d.length-1][1],2))}"><path d="M0 ${yy(0).toFixed(1)} H${w}" class="mac-ref"/><path d="${d.map((p,i)=>(i?'L':'M')+((macT(p[0])-t0)/((t1-t0)||1)*w).toFixed(1)+' '+yy(p[1]).toFixed(1)).join(' ')}" class="mac-ln"/></svg>`;}
  macTen(_mac.ten);}

// ---------- 新台幣匯率（近一年） ----------
const macPos=(e)=>{const y=e&&e.y1;return e&&e.value!=null&&y&&y.lo&&y.hi&&y.hi[1]>y.lo[1]?Math.max(0,Math.min(100,(e.value-y.lo[1])/(y.hi[1]-y.lo[1])*100)):null;};
const macPct20=e=>e&&e.value!=null&&e.d20&&e.d20[1]?(e.value/e.d20[1]-1)*100:null;   /* 不先四捨五入，門檻用原值比 */
/* 比門檻（1e-9 只抵銷浮點誤差）；四捨五入後看起來剛好到門檻、其實沒到時，文字多給一位小數 */
const macGe=(v,m)=>Math.abs(v)>=m-1e-9;
const macDg=(v,m,dg)=>!macGe(v,m)&&Number(Math.abs(v).toFixed(dg))>=m?dg+1:dg;
function macFx(){const e=((_mac.d||{}).series||{}).usdtwd,ok=e&&e.value!=null,c=macPct20(e),p=macPos(e);
  return v5Card('o-c4 mac-card','美元兌新台幣',`數字上升＝台幣貶值${ok?'　'+v5E(macP(e.period))+(e.stale?'　沿用':''):''}`,ok?`<div class="mac-cl"><div class="mac-top"><b>${macBig('usdtwd',e)}</b><span>20 個交易日 ${c==null?'—':v5SP(c,macDg(c,1,2))}</span></div><p class="mac-hv" id="mac-fxg-hv" aria-hidden="true">近一年，每週一點</p><div id="mac-fxg"></div>
    ${p==null?'':`<div><div class="o-pos"><i style="${oDot(p)}"></i></div><div class="mac-f" style="margin-top:8px"><span>一年最低 ${macN(e,e.y1.lo[1])}（${macP(e.y1.lo[0])}）</span><span>最高 ${macN(e,e.y1.hi[1])}（${macP(e.y1.hi[0])}）</span></div></div>`}<button type="button" class="mac-more" data-k="usdtwd" onclick="macOpen('usdtwd')" aria-haspopup="dialog">看完整走勢</button></div>`:v5Empty(_mac.d===void 0?'資料讀取中':'匯率資料尚未取得',''),'',' id="mac-fx"');}
function macDraw(){macCurveDraw();macTuRm();const e=((_mac.d||{}).series||{}).usdtwd;if(e&&e.value!=null&&document.getElementById('mac-fxg'))macBigDraw('usdtwd',e,(e.spark||[]).filter(p=>p[1]!=null),'mac-fxg');}

// ---------- 目前市場環境：全部由數字算出；門檻只影響這裡的文字，不接訊號、風控與大盤判斷 ----------
/* 通膨：最新年增率減「前 3 個月」平均；前 3 個月缺任何一個月就不判斷升降溫 */
function macInf(e){if(!e||e.value==null||!e.period)return null;const m=new Map(e.spark||[]),y=+e.period.slice(0,4),n=+e.period.slice(5),v=[1,2,3].map(i=>{const t=y*12+n-1-i;return m.get(`${Math.floor(t/12)}-${String(t%12+1).padStart(2,'0')}`);});
  const d=v.some(x=>x==null)?null:e.value-v.reduce((a,b)=>a+b,0)/3;return {d,t:d==null?'':!macGe(d,.2)?'持平':d>0?'升溫':'降溫',lv:e.value>2?'高於 2%':e.value<2?'低於 2%':'正好 2%'};}
/* 回傳各面向：n 面向、tag 標籤、why 依據、at 資料日、go 點了捲到哪裡、s 句子裡的說法；沒資料的 tag 是 null。
   old＝這次沒有更新到（或太久以前）的舊數字：照列數字與日期，不拿來判斷「現在」 */
function macEnv(d,rg,vix){const S=(d||{}).series||{},r=[],add=(n,go,o,old)=>r.push(Object.assign({n,go,tag:null,why:'資料未取得',at:'',s:''},o||{},o&&old?{tag:null,s:'',old:true,why:`這次沒有更新到，不判斷；上次：${o.why}`}:{}));
  const far=d=>!d||macT(x7Today())-macT(String(d).slice(0,10))>12*864e5;   /* 春節連假最長約 10 天 */
  const u=S.ust_10y,du=u&&u.value!=null&&u.d20?macDiff(u,u.value,u.d20[1]):null;
  add('資金成本','.mac-c[data-k=ust_10y]',du==null?null:(t=>({tag:t,why:`美 10 年期 ${v5FP(u.value,2)}，20 個交易日 ${v5S(du,2)} 百分點`,at:u.period,s:`美債殖利率近一個月${t==='持平'?'大致持平':t}`}))(!macGe(du,.15)?'持平':du>0?'上升':'下降'),u&&u.stale);
  const c=((d||{}).curve||{}).spread;add('殖利率曲線','#mac-curve',!c||c[1]==null?null:{tag:macShape(c[1]),why:`10 年減 3 個月 ${v5S(c[1],2)} 百分點`,at:c[0],s:`殖利率曲線${macShape(c[1])}`},((d||{}).curve||{}).stale);
  [['美國通膨','us_cpi_yoy'],['台灣通膨','tw_cpi_yoy']].forEach(([n,k])=>{const e=S[k],i=macInf(e);add(n,`.mac-c[data-k=${k}]`,!i?null:{tag:i.t||i.lv,why:`年增 ${v5FP(e.value,e.digits)}，${i.lv}；${i.d==null?'前 3 個月資料不全，不判斷升降':`比前 3 個月平均 ${v5S(i.d,macDg(i.d,.2,2))} 百分點`}`,at:e.period,s:`${n}${i.t?i.t+'、':''}${i.lv}`},e&&e.stale);});
  const x=S.usdtwd,p=macPct20(x),q=macPos(x);add('新台幣','#mac-fx',p==null?null:(t=>({tag:t,why:`1 美元 ${macN(x,x.value)}，20 日 ${v5SP(p,macDg(p,1,2))}${q==null?'':`，一年區間 ${v5FP(q,0)}`}`,at:x.period,s:`新台幣${t}${q==null?'':q>=80?'，在一年內偏弱的位置':q<=20?'，在一年內偏強的位置':''}`}))(!macGe(p,1)?'穩定':p>0?'走貶':'走升'),x&&x.stale);
  const v=((rg||{}).components||{}).volatility;add('台股波動','.e9',!v||v.annualized_pct==null||v.state==='unknown'?null:{tag:v.label,why:`加權指數近 20 日年化波動 ${v5FP(v.annualized_pct,1)}`,at:v.asof||'',s:`台股${v.label}`},v&&far(v.asof));
  if(vix!==void 0)add('美國 VIX','.e9',!vix||vix.price==null?null:{tag:vix.price<20?'平穩':vix.price<30?'偏高':'恐慌',why:v5F(vix.price,1),at:String(vix.asof||'').slice(0,10),s:''},vix&&far(vix.asof));
  return r;}
function macEnvSay(r){const ok=r.filter(x=>x.tag&&x.s),no=r.filter(x=>!x.tag&&!x.old).map(x=>x.n),od=r.filter(x=>x.old).map(x=>x.n);if(ok.length<3)return '資料不足，先看下方各項。';
  return ok.map(x=>x.s).join('；')+'。'+(no.length?`${no.join('、')}：資料未取得。`:'')+(od.length?`${od.join('、')}：這次沒有更新到，不判斷。`:'');}
function macEnvCard(){const own=document.documentElement.classList.contains('is-owner'),mo=((_x6.e||{}).st||{}).market_overview||{},ld=_mac.d===void 0||_mac.rg===void 0,r=macEnv(_mac.d,_mac.rg,own?(mo.index||{}).vix||null:void 0);
  const S=(_mac.d||{}).series||{},K={'資金成本':'ust_10y','美國通膨':'us_cpi_yoy','台灣通膨':'tw_cpi_yoy','新台幣':'usdtwd'},cv=((_mac.d||{}).curve||{}).spread_y1||[],vs=((((_mac.rg||{}).components||{}).volatility||{}).spark)||[],
    sp=x=>K[x.n]?macSpark(K[x.n],S[K[x.n]]):x.n==='殖利率曲線'&&cv.length>1?macSpark('ust_10y',{spark:cv}):x.n==='台股波動'&&vs.length>1?macSpark('ust_10y',{spark:vs}):'',W=r.filter(x=>x.tag||x.old),no=r.filter(x=>!x.tag&&!x.old).map(x=>x.n);
  return v5Card('o-c12 mac-card','目前市場環境','依官方數字與固定規則判讀，不作預測',`${ld?'<p class="mac-say mac-lead" role="status">資料讀取中</p>':''}${W.length?`<div class="mac-env">${W.map(x=>`<button type="button" class="mac-er" onclick="macGo('${x.go}')"><span class="mac-en">${x.n}</span><span class="mac-tg">${x.tag?v5E(x.tag):'—'}</span><span class="mac-es">${sp(x)}</span><span class="mac-ew">${v5E(x.why)}</span><span class="mac-ea">${x.at?v5E(macP(x.at)):''}</span></button>`).join('')}</div>`:''}${!ld&&no.length?`<p class="mp-no" role="status">${v5E(no.join('、'))}：資料未取得，這次不判斷。</p>`:''}
    <details class="mac-src"><summary>計算方式</summary><p>資金成本：美國 10 年期殖利率和 20 個交易日前相比，差 0.15 個百分點以上才算上升或下降。</p><p>殖利率曲線：10 年減 3 個月，小於 0 是倒掛，0 到 0.5 是平坦，超過 0.5 是正斜率。</p><p>通膨：最新年增率和前 3 個月平均相比，差 0.2 個百分點以上才算升溫或降溫。</p><p>新台幣：美元兌台幣 20 個交易日變動 1% 以上才算走貶或走升。</p><p>台股波動：加權指數近 20 日報酬換算成一年的波動，低於 12% 是低，超過 22% 是高。</p></details>`,'',' id="mac-env"');}
/* 點一列：數字在「總經」分頁，切過去再捲到那一張 */
function macGo(q){const f=()=>document.querySelector('#e6-body '+q);let x=f();if(!x&&typeof e6Tab==='function'){e6Tab('mac');x=f();}if(!x)return;
  x.scrollIntoView({block:'center',behavior:window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});if(x.tagName!=='BUTTON')x.setAttribute('tabindex','-1');x.focus({preventScroll:true});}
/* 三份資料各自到、各自補畫，不擋整頁 */
function macSec(){if(typeof moGo==='function'){moGo('mo-sector');return;}window._moTo='mo-sector';go('marketoverview');const x=document.getElementById('mo-sector');if(x)x.scrollIntoView({block:'start'});}
function macLoad(){const set=(k,u)=>x6Get(u,600e3).then(v=>{_mac[k]=v||null;macRe();}).catch(()=>{_mac[k]=null;macRe();});set('d','/api/macro');set('rg','/api/regime');set('ec','/api/econ-calendar');}
function macRe(){if(!document.getElementById('mac-env'))return;const a=document.activeElement,k=a&&a.closest&&a.closest('#e6-body')?a.dataset.k:null,op=[...document.querySelectorAll('#e6-body details[open]')].map(d=>d.closest('.o-card').id);
  [['mac-env',macEnvCard],['mac-cards',macCards],['mac-tu',macTwus],['mac-curve',macCurve],['mac-fx',macFx]].forEach(([id,f])=>{const o=document.getElementById(id);if(!o)return;const h=o.style.display;o.outerHTML=f();const n=document.getElementById(id);if(n){n.style.display=h;if(op.includes(id)){const d=n.querySelector('details');if(d)d.open=true;}}});
  macDraw();if(k){const n=document.querySelector(`#e6-body [data-k="${k}"]`);if(n)n.focus({preventScroll:true});}}

// ---------- 總覽的「利率、物價與景氣」表（12/30）：同一份官方資料，點一列開走勢面板 ----------
const MAC_OV=['fed_target','ust_10y','us_cpi_yoy','cbc_rate','tw_cpi_yoy','tw_signal','usdtwd'];
function macOv(){const el=document.getElementById('v4o-mac');if(!el)return;
  const draw=()=>{const d=_mac.d;if(d===void 0)return;const S=(d||{}).series||{},L=MAC_OV.filter(k=>S[k]&&(S[k].value!=null||S[k].pending));
    if(!L.length){el.innerHTML='<p class="ovk-no" role="status">總經數字這次沒有載入。'+reBtn+'</p>';return;}
    el.innerHTML=`<table class="ov-mac"><thead><tr><th>指標</th><th>最新</th><th>變動</th><th class="x">下次公布</th></tr></thead><tbody>${L.map(k=>{const e=S[k],lt=k==='tw_signal'&&e.light&&e.value!=null?e.light:'',c=macChg(k,e),nx=macNext(k).replace(/^下次 /,'');
      return `<tr><td><button type="button" data-k="${k}" onclick="macOpen('${k}')" aria-haspopup="dialog">${macC(k)[1]}</button><small>${macPer(k,e)}${e.stale?'（沿用）':''}</small></td><td class="v">${macBig(k,e)}${lt?`<small><i style="background:${MAC_LT[lt]}"></i>${lt}燈</small>`:''}</td><td>${c?c.replace(/^(較.*?) ([^ ]+(?: 百分點| 元| 分)?)$/,(m,a,b)=>`${b}<small>${a}</small>`):'—'}</td><td class="x">${nx||'—'}</td></tr>`;}).join('')}</tbody></table>`;};
  draw();x6Get('/api/macro',600e3).then(v=>{_mac.d=v||null;}).catch(()=>{if(_mac.d===void 0)_mac.d=null;}).then(draw);x6Get('/api/econ-calendar',600e3).then(v=>{_mac.ec=v||null;draw();}).catch(()=>{});}

// ---------- 詳細面板（手機底部、桌機右側；一次一個） ----------
/* 可選區間：歷史夠長才給 1 年、5 年；資料比最長的固定區間更長（或都不夠）才給「全部」 */
const macRngs=e=>{const p=(e&&e.points)||[],y=p.length?(macT(e.period)-macT(p[0][0]))/31557600e3:0,r=[[1,'1 年'],[5,'5 年']].filter(x=>y>=x[0]-.05);if(!r.length||y>r[r.length-1][0]+.3)r.push([0,'全部']);return r;};
const macSpan=(e,rng)=>rng?`近 ${rng} 年`:`${macP(String((e.points||[[e.period]])[0][0]).slice(0,7))}以來`;
/* 區間內的點；不定期調整的利率在區間起點補上當時適用的那一筆 */
function macCut(e,rng){const p=e.points||[];if(!p.length)return [];const end=macT(e.period),a=rng?(()=>{const d=new Date(end);d.setUTCFullYear(d.getUTCFullYear()-rng);return d.getTime();})():-Infinity;
  const w=p.filter(x=>macT(x[0])>=a);if(e.freq!=='S'||!rng)return w;const b=p.filter(x=>macT(x[0])<a).pop();return b?[[new Date(a).toISOString().slice(0,10),b[1]],...w]:w;}
/* 一年前：月資料取同月；日資料取當天或之前 10 天內最近一筆；利率取當時適用的 */
function macYa(e){const p=e.points||[];if(!p.length||e.value==null)return null;const l=e.period;
  if(l.length===7||l[4]==='Q')return p.find(x=>x[0]===(+l.slice(0,4)-1)+l.slice(4))||null;
  const d=(+l.slice(0,4)-1)+l.slice(4),c=p.filter(x=>x[0]<=d);const h=c[c.length-1];return !h?null:e.freq==='S'?h:macT(d)-macT(h[0])<=10*864e5?h:null;}
/* 規則算出的一句話：只描述現在和過去，不預測 */
function macSay(k,e,cut,rng){if(e.value==null)return e.pending?`${c16Md(e.pending)} 的會議結果還沒有對過央行新聞稿，先不顯示現值。`:'';
  const ya=macYa(e),d=ya?macDiff(e,e.value,ya[1]):null,u=macU(e),o=[];
  if(k==='usdtwd'&&d!=null)o.push(d===0?'和一年前相同':`比一年前${d>0?'貶值':'升值'} ${v5FP(Math.abs(e.value/ya[1]-1)*100,1)}`);
  else if(d!=null)o.push(d===0?'和一年前相同':`比一年前${d>0?'高':'低'} ${v5F(Math.abs(d),e.digits)}${u}`);
  if(k==='us_cpi_yoy'||k==='tw_cpi_yoy')o.push(e.value>2?'高於 2%':e.value<2?'低於 2%':'正好 2%');
  const v=cut.map(p=>p[1]);if(v.length>5||e.freq==='S'&&v.length>1){const lo=Math.min(...v),hi=Math.max(...v),nm=macSpan(e,rng);if(hi>lo)o.push(e.value===hi?`是${nm}最高`:e.value===lo?`是${nm}最低`:`在${nm}高低區間的 ${v5FP((e.value-lo)/(hi-lo)*100,0)} 位置`);}
  return o.length?`${k==='tw_signal'?`${e.light}燈，`:''}${o.join('，')}。`:'';}
/* 面板外殼（日曆共用）：sel＝關閉後焦點要回到哪裡（原按鈕已重畫時用） */
function macShell(sel){let g=document.getElementById('mac-dlg');_mac.sel=sel;if(!g){_mac.ret=document.activeElement;const b=document.createElement('div');b.id='mac-back';b.className='kli-back';b.onclick=macClose;
    g=document.createElement('div');g.id='mac-dlg';g.className='mac-dlg';g.setAttribute('role','dialog');g.setAttribute('aria-modal','true');g.setAttribute('aria-labelledby','mac-h');g.addEventListener('keydown',macKey);document.body.appendChild(b);document.body.appendChild(g);document.body.classList.add('kli-on');}return g;}
/* 小卡已經是新的一期、面板的歷史還是舊的：丟掉重抓，兩邊數字才會一致 */
const macOld=(h,e)=>!!(h&&e&&['period','value','fetched_at','pending','stale'].some(f=>(h[f]==null?null:h[f])!==(e[f]==null?null:e[f])));
function macOpen(k){const old=macOld(_mac.h[k],((_mac.d||{}).series||{})[k]);if(old)delete _mac.h[k];const g=macShell(`#page-${window._curPage} [data-k="${k}"]`);
  _mac.key=k;const e=((_mac.d||{}).series||{})[k];_mac.rng=e&&e.freq==='D'?1:5;macPanel();const x=g.querySelector('.kli-x');if(x)x.focus();
  if(!_mac.h[k])x6Get('/api/macro/'+k,old?0:600e3).then(h=>{if(h&&h.points&&h.points.length&&h.period)_mac.h[k]=h;else _mac.h[k]={bad:1};if(_mac.key===k)macPanel();if(_mac.h[k].bad)delete _mac.h[k];});}
function macClose(){['mac-dlg','mac-back'].forEach(i=>{const x=document.getElementById(i);if(x)x.remove();});document.body.classList.remove('kli-on');const s=_mac.sel,r=_mac.ret;_mac.key=null;_mac.ret=null;
  try{(r&&r!==document.body&&r.isConnected?r:document.querySelector(s)).focus();}catch(e){}}
function macKey(e){if(e.key==='Escape'){e.preventDefault();e.stopPropagation();macClose();return;}if(e.key!=='Tab')return;
  const f=[...document.querySelectorAll('#mac-dlg button,#mac-dlg a[href]')].filter(x=>x.offsetParent!==null),a=f[0],z=f[f.length-1];if(!a)return;
  if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}
function macRng(r){_mac.rng=r;macPanel();const b=document.querySelector(`#mac-dlg [data-r="${r}"]`);if(b)b.focus();}
function macPanel(){const g=document.getElementById('mac-dlg'),k=_mac.key;if(!g||!k)return;const c=macC(k),e0=((_mac.d||{}).series||{})[k]||{},h=_mac.h[k],e=h&&h.points?h:e0,R=macRngs(e),had=g.contains(document.activeElement);if(e.points&&R.length&&!R.some(r=>r[0]===_mac.rng))_mac.rng=R[R.length-1][0];
  const cut=macCut(e,_mac.rng),ya=macYa(e),v=cut,hi=v.length?v.reduce((a,b)=>b[1]>a[1]?b:a):null,lo=v.length?v.reduce((a,b)=>b[1]<a[1]?b:a):null,u=e.unit==='%'?'%':'',row=(n,p,x)=>`<div><dt>${n}</dt><dd><b>${x!=null?x:p?macN(e,p[1])+u:'—'}</b><small>${p?v5E(macP(p[0])):''}</small></dd></div>`;
  const nm=h&&h.points?macSpan(e,_mac.rng):'',at=e.fetched_at>0?new Date(e.fetched_at*1e3+8*3600e3).toISOString().slice(0,16).replace('T',' '):'—';
  g.innerHTML=`<div class="kli-hd"><h3 id="mac-h">${c[1]}</h3><button type="button" class="kli-x" onclick="macClose()" aria-label="關閉">×</button></div><div class="mac-bd">
    <div class="mac-top"><b>${macBig(k,e)}</b>${k==='tw_signal'&&e.light&&e.value!=null?`<em style="--lt:${MAC_LT[e.light]}">${v5E(e.light)}燈</em>`:''}<span>${[macChg(k,e),macPer(k,e),macNext(k)].filter(Boolean).join('　')}${e.stale?'　這次沒有更新到，沿用上次的數字':''}</span></div>
    ${h&&h.points?`<div class="mac-rg" role="group" aria-label="圖表區間">${R.map(r=>`<button type="button" data-r="${r[0]}" aria-pressed="${r[0]===_mac.rng}" onclick="macRng(${r[0]})">${r[1]}</button>`).join('')}</div><p class="mac-hv" id="mac-hv" aria-hidden="true">在圖上滑動看每一期</p><div id="mac-big"></div>`:h&&h.bad?'<div class="x6-fail" role="status"><b>歷史資料這次沒有載入</b><span>關閉後再點一次重試。</span></div>':'<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i></div>'}
    <dl class="mac-dl">${row(e.freq==='S'?'目前':'本期',e.value!=null?[e.freq==='S'?e.since:e.period,e.value]:null,macBig(k,e))}${row(e.freq==='S'?'上次':'前期',e.prev!=null?[e.prev_period,e.prev]:null)}${h&&h.points?row('一年前',ya&&e.freq==='S'?[(+e.period.slice(0,4)-1)+e.period.slice(4),ya[1]]:ya)+row((_mac.rng?nm:'區間')+'最高',hi)+row((_mac.rng?nm:'區間')+'最低',lo):''}</dl>
    ${h&&h.points?`<p class="mac-say">${v5E(macSay(k,e,cut,_mac.rng))}</p>`:''}<p class="mac-what">${c[3]}</p>${e.freq!=='D'?'<p class="mac-note">市場預測值沒有可公開使用的來源，這裡只和前值比較。</p>':''}
    <dl class="mac-meta"><div><dt>來源</dt><dd>${e.source?`<a href="${escH(safeU(e.source_url))}" target="_blank" rel="noopener noreferrer">${v5E(e.source)}</a>${e.source_from?`<br>${v5E(macP(e.source_from.since))} 起；之前取自${v5E(e.source_from.before)}`:''}`:'—'}</dd></div><div><dt>頻率</dt><dd>${{D:'每個交易日',M:'每月',Q:'每季',S:'會議調整時'}[e.freq]||'—'}</dd></div><div><dt>單位</dt><dd>${e.unit==='%'?'百分比':v5E(e.unit||'—')}</dd></div><div><dt>取得時間</dt><dd>${v5E(at)}（台北）</dd></div></dl></div>`;
  if(had){const x=g.querySelector('.kli-x');if(x)x.focus();}
  macBigDraw(k,e,cut);}
function macBigDraw(k,e,cut,id='mac-big'){const el=document.getElementById(id);if(!el)return;if(cut.length<2&&e.freq!=='S'||!cut.length){el.innerHTML=v5Empty('這個區間的資料不足','');return;}
  if(e.freq==='M')cut=macFill(cut);const mis=macMiss(cut),ty=macC(k)[2],W=Math.max(260,el.clientWidth||340),H=210,B=20,G=34,PW=W-G,bar=ty==='bar'||ty==='bar0'||ty==='sig',v=cut.map(p=>p[1]).filter(z=>z!=null),t0=macT(cut[0][0]),t1=Math.max(macT(cut[cut.length-1][0]),e.freq==='S'?macT(e.period):0);
  let a=Math.min(...v),b=Math.max(...v);if(ty==='line'){a=Math.min(a,2);b=Math.max(b,2);}if(bar){a=Math.min(0,a);b=Math.max(0,b);}const pd=(b-a)*.08||.2;b+=pd;if(!bar||a<0)a-=pd;
  const n=cut.length,bw=PW/n,X=p=>G+(macT(p)-t0)/((t1-t0)||1)*PW,Y=x=>8+(1-(x-a)/(b-a))*(H-8-B),q=macTicks(a,b),dg=Math.min(q.dg,3);
  const xs=bar?cut.map((p,i)=>G+(i+.5)*bw):cut.map(p=>X(p[0]));
  const body=bar?cut.map((p,i)=>p[1]==null?'':`<rect x="${(G+i*bw+(bw>4?.8:0)).toFixed(2)}" y="${Y(Math.max(0,p[1])).toFixed(1)}" width="${Math.max(.6,bw-(bw>4?1.6:0)).toFixed(2)}" height="${Math.abs(Y(0)-Y(p[1])).toFixed(1)}" fill="${ty==='sig'?MAC_LT[p[2]]||'var(--s3)':i===n-1?'var(--ink)':'var(--t3)'}"/>`).join('')
    :`<path d="${cut.map((p,i)=>i?(ty==='step'?`H${xs[i].toFixed(1)} V${Y(p[1]).toFixed(1)}`:p[1]==null?'':`L${xs[i].toFixed(1)} ${Y(p[1]).toFixed(1)}`):`M${xs[i].toFixed(1)} ${Y(p[1]).toFixed(1)}`).join(' ')}${ty==='step'?` H${W}`:''}" class="mac-ln"/>`;
  const lb=s=>s[4]==='Q'?s.replace('Q',' Q'):s.length===7?s.replace('-','/'):s.slice(0,7).replace('-','/'),end=e.freq==='S'?e.period:cut[n-1][0];
  el.innerHTML=`<svg width="${W}" height="${H}" role="img" aria-label="${v5E(`${macC(k)[1]}走勢，${macP(cut[0][0])}到${macP(end)}，最新 ${macBig(k,e)}`)}">${q.t.map(t=>`<path d="M${G} ${Y(t).toFixed(1)} H${W}" class="mac-gr"/>`).join('')}${ty==='line'?`<path d="M${G} ${Y(2).toFixed(1)} H${W}" class="mac-ref"/>`:''}${body}${q.t.map(t=>`<text x="0" y="${(Y(t)+4).toFixed(1)}" class="mac-ax">${v5F(t,dg)}</text>`).join('')}<text x="${G}" y="${H-4}" class="mac-ax">${lb(cut[0][0])}</text><text x="${W}" y="${H-4}" text-anchor="end" class="mac-ax">${lb(end)}</text><path d="M0 8 V${H-B}" class="mac-cx" visibility="hidden"/></svg>${mis.length?`<p class="mac-note">${macWhy(k,mis.slice(-6))}${bar?'空著的格子就是這幾個月。':'線直接接到下一個有數字的月份。'}</p>`:''}`;
  const s=el.firstElementChild,cx=s.querySelector('.mac-cx'),hv=document.getElementById(id==='mac-big'?'mac-hv':id+'-hv');
  s.addEventListener('pointermove',ev=>{const x=ev.clientX-s.getBoundingClientRect().left;let i=0;if(ty==='step')xs.forEach((z,j)=>{if(z<=x)i=j;});else xs.forEach((z,j)=>{if(Math.abs(z-x)<Math.abs(xs[i]-x))i=j;});
    cx.setAttribute('d',`M${xs[i].toFixed(1)} 8 V${H-B}`);cx.setAttribute('visibility','visible');const p=cut[i];hv.textContent=p[1]==null?macWhy(k,[p[0].replace('-','/')]):`${macP(p[0])}${e.freq==='S'?' 起':''}　${macN(e,p[1])}${e.unit==='%'?'%':' '+(e.unit||'')}${p[2]?'　'+p[2]+'燈':''}`;});}
var _macRs=null;window.addEventListener('resize',()=>{clearTimeout(_macRs);_macRs=setTimeout(()=>{if(window._curPage==='market')macDraw();if(_mac.key){const h=_mac.h[_mac.key];if(h&&h.points)macBigDraw(_mac.key,h,macCut(h,_mac.rng));}},150);});
/*lazy:end*/
