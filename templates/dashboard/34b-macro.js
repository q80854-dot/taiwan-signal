// ===== 2026-12-27 總經：指標小卡、美債殖利率曲線、詳細面板。資料是 /api/macro（官方來源、排程更新），沒有就顯示「—」 =====
/* key＝面板目前的指標、rng＝區間（年，0＝全部）、h＝各指標完整歷史、ten＝曲線選到的年期 */
var _mac={d:null,ec:null,rg:null,key:null,rng:5,h:{},ten:3,ret:null};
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
  ['usdtwd','美元兌新台幣','line0','1 美元可以換多少新台幣。數字上升代表台幣貶值，下降代表台幣升值。','較前一日']];
const macC=k=>MAC_C.find(c=>c[0]===k)||[k,k,'line0','',''];
const MAC_LT={'藍':'#2f6fd0','黃藍':'#4aa3a2','綠':'#2e9e5b','黃紅':'#e08a1e','紅':'#d23b34'};
const macT=p=>Date.parse((String(p).length===7?p+'-01':p)+'T00:00:00Z');
/* 期別：月資料「11 月」、日資料「12/24」；不是今年就帶年份 */
function macP(p){if(!p)return '—';p=String(p);const y=p.slice(0,4)===x7Today().slice(0,4)?'':p.slice(0,4);return p.length===7?`${y?y+' 年 ':''}${+p.slice(5)} 月`:`${y?y+'/':''}${c16Md(p)}`;}
const macN=(e,v)=>v==null?'—':v5F(v,e.digits||0);
const macU=e=>e.unit==='%'?' 百分點':e.unit?' '+e.unit:'';
/* 大數字：聯準會是區間；有效位數照官方 */
function macBig(k,e){if(!e||e.value==null)return '—';if(k==='fed_target'&&e.low!=null)return `${macN(e,e.low)}–${macN(e,e.value)}%`;return macN(e,e.value)+(e.unit==='%'?'%':'');}
function macDiff(e,a,b){if(a==null||b==null)return null;return Number((a-b).toFixed(e.digits||0));}
function macChg(k,e){const d=e&&macDiff(e,e.value,e.prev);if(d==null)return '';return `${macC(k)[4]} ${d===0?'持平':v5S(d,e.digits||0)+macU(e)}`;}
/* 下次公布：只用已查證的日程（會議日程、美國數據公布排程）；沒有可靠日期就不寫 */
function macNext(k){const t=x7Today(),hit=(a,ad)=>{const d=a.map(x=>ad?x7Add(x,1):x).find(x=>x>=t);return d?`下次 ${c16Md(d)}`:'';};
  if(k==='fed_target')return hit(C9_FOMC,1);if(k==='cbc_rate')return hit(C16_CBC,0);
  const re={us_cpi_yoy:/消費者物價指數（CPI）/,us_unemp:/^失業率/}[k];if(!re)return '';
  const e=(((_mac.ec||{}).events)||[]).filter(x=>re.test(x.zh||'')&&x.date>=t&&x.actual==null).sort((a,b)=>a.date<b.date?-1:1)[0];return e?`下次 ${c16Md(e.date)}`:'';}
function macPer(k,e){if(!e||!e.period)return '尚未取得';if(e.pending)return `待確認 ${c16Md(e.pending)} 會議決議`;return e.freq==='S'?`${macP(e.since)} 起`:e.freq==='M'?`${macP(e.period)}資料`:macP(e.period);}
/* 小圖：100×34，寬度拉伸，線寬不變。長條從 0 起算；不足兩點就不畫 */
function macSpark(k,e){const ty=macC(k)[2],a=((e&&e.spark)||[]).filter(p=>p[1]!=null);if(a.length<2)return '<span class="mac-no">尚未取得</span>';
  const W=100,H=34;
  if(ty==='sig')return `<span class="mac-dots" aria-hidden="true">${a.slice(-12).map(p=>`<i style="background:${MAC_LT[p[2]]||'var(--s3)'}"></i>`).join('')}</span>`;
  if(ty==='bar'){const b=a.slice(-24),mx=Math.max(...b.map(p=>p[1]))||1,w=W/b.length;return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${b.map((p,i)=>{const h=p[1]/mx*(H-2);return `<rect x="${(i*w+.4).toFixed(2)}" y="${(H-h).toFixed(2)}" width="${(w-.8).toFixed(2)}" height="${h.toFixed(2)}" fill="var(--${i===b.length-1?'ink':'line2'})"/>`;}).join('')}</svg>`;}
  const v=a.map(p=>p[1]);if(ty==='line')v.push(2);const lo=Math.min(...v),hi=Math.max(...v),rg=(hi-lo)||1,t0=macT(a[0][0]),t1=ty==='step'?Math.max(macT(a[a.length-1][0]),macT(e.period)):macT(a[a.length-1][0]);
  const X=p=>((macT(p)-t0)/((t1-t0)||1)*W).toFixed(2),Y=n=>(2+(1-(n-lo)/rg)*(H-4)).toFixed(2);
  const d=a.map((p,i)=>i?(ty==='step'?`H${X(p[0])} V${Y(p[1])}`:`L${X(p[0])} ${Y(p[1])}`):`M${X(p[0])} ${Y(p[1])}`).join(' ')+(ty==='step'?` H${W}`:'');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true">${ty==='line'?`<path d="M0 ${Y(2)} H${W}" class="mac-ref"/>`:''}<path d="${d}" class="mac-ln"/></svg>`;}
function macCard(k){const e=((_mac.d||{}).series||{})[k]||null,c=macC(k),big=macBig(k,e),lt=k==='tw_signal'&&e&&e.light&&e.value!=null?e.light:'',nx=macNext(k),per=macPer(k,e),chg=e?macChg(k,e):'';
  return `<button type="button" class="mac-c" data-k="${k}" onclick="macOpen('${k}')" aria-haspopup="dialog" aria-label="${v5E(`${c[1]} ${big}${lt?' 分，'+lt+'燈':''}，${per}${chg?'，'+chg:''}${nx?'，'+nx:''}。看走勢`)}">
    <span class="mac-n">${c[1]}</span><span class="mac-v"><b>${big}</b>${lt?`<em style="--lt:${MAC_LT[lt]}">${lt}燈</em>`:''}</span><span class="mac-g">${chg||(e&&e.pending?`上次 ${macN(e,e.last_known)}%`:'—')}</span>
    <span class="mac-sp">${macSpark(k,e)}</span><span class="mac-f"><span>${per}${e&&e.stale?' · 沿用':''}</span>${nx?`<span>${nx}</span>`:''}</span></button>`;}
function macCards(){const d=_mac.d,bad=!d||!d.series,old=!bad&&MAC_C.some(c=>(d.series[c[0]]||{}).stale);
  const src=((d||{}).attribution||[]).map(a=>`<p>${v5E(a.t)} <a href="${escH(safeU(a.u))}" target="_blank" rel="noopener noreferrer">${v5E(a.l)}</a></p>`).join('');
  return v5Card('o-c12 mac-card','利率、通膨與景氣',`官方公布的數字，點一下看走勢${old?' · 標「沿用」的這次沒有更新到':''}`,`${bad?'<div class="x6-fail" role="status"><b>總經資料這次沒有載入</b><span>不代表沒有公布，稍後重新整理。</span></div>':''}<div class="mac-g8">${MAC_C.slice(0,8).map(c=>macCard(c[0])).join('')}</div>${src?`<details class="mac-src"><summary>資料來源與授權</summary>${src}</details>`:''}`,'',' data-e="mac" id="mac-cards"');}

// ---------- 殖利率曲線 ----------
const MAC_L=[['now','現在','mac-l0'],['m1','約 1 個月前','mac-l1'],['y1','約 1 年前','mac-l2']];
function macShape(v){return v==null?'—':v<0?'倒掛':v<=0.5?'平坦':'正斜率';}
function macCurve(){const c=(_mac.d||{}).curve,mt='美國政府借 3 個月到 30 年的利率';
  if(!c||!c.now)return v5Card('o-c12 mac-card','美債殖利率曲線',mt,v5Empty('殖利率資料尚未取得',''),'',' data-e="mac" id="mac-curve"');
  const L=MAC_L.filter(l=>c[l[0]]),sp=c.spread,f=v=>v==null?'—':v5F(v,2);
  const tb=`<div class="mac-tw"><table class="mac-t"><thead><tr><th scope="col">日期</th>${c.tenors.map((n,i)=>`<th scope="col" data-i="${i}">${v5E(n)}</th>`).join('')}</tr></thead><tbody>${L.map(l=>`<tr><th scope="row"><i class="mac-k ${l[2]}"></i>${v5E(macP(c[l[0]].date))}</th>${c[l[0]].v.map((v,i)=>`<td data-i="${i}">${f(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
  const s=(c.spread_y1||[]),lo=s.length?s.reduce((a,b)=>b[1]<a[1]?b:a):null;
  return v5Card('o-c12 mac-card','美債殖利率曲線',`${mt} · ${v5E(macP(c.now.date))}`,`<div class="mac-cv"><div class="mac-cl"><p class="mac-say">10 年減 3 個月 <b>${sp?v5S(sp[1],2)+' 個百分點':'—'}</b>，${sp?macShape(sp[1]):'資料未取得'}</p>
    <div class="mac-lg">${L.map(l=>`<span><i class="mac-k ${l[2]}"></i>${l[1]}（${v5E(macP(c[l[0]].date))}）</span>`).join('')}${L.length<3?'<span>較早日期的資料尚未取得</span>':''}</div><div id="mac-csvg" class="mac-csvg"></div>
    <div class="mac-ten" role="group" aria-label="選一個年期看三個日期的殖利率">${c.tenors.map((n,i)=>`<button type="button" aria-pressed="${i===_mac.ten}" onclick="macTen(${i})" onmouseenter="macTen(${i})">${v5E(n)}</button>`).join('')}</div><p class="mac-rd" id="mac-rd" role="status"></p></div>
    <div class="mac-cr">${tb}${s.length>1?`<div class="mac-sprd"><span class="o-lbl">近一年「10 年減 3 個月」，虛線是 0${lo?`；最低 ${v5S(lo[1],2)}（${v5E(macP(lo[0]))}）`:''}</span><div id="mac-ssvg"></div></div>`:''}
      <p class="mac-note">短天期高於長天期稱為倒掛。歷史上常出現在景氣轉弱之前，但時間不固定，不能拿來預測哪一天。</p></div></div>`,'',' data-e="mac" id="mac-curve"');}
function macTen(i){_mac.ten=i;const c=(_mac.d||{}).curve;if(!c)return;document.querySelectorAll('#mac-curve .mac-ten button').forEach((b,j)=>b.setAttribute('aria-pressed',j===i));
  document.querySelectorAll('#mac-curve [data-i]').forEach(x=>x.classList.toggle('on',+x.dataset.i===i));document.querySelectorAll('#mac-csvg circle').forEach(x=>x.setAttribute('r',+x.dataset.j===i?5:3));
  const r=document.getElementById('mac-rd');if(r)r.innerHTML=`<b>${v5E(c.tenors[i])}</b>${MAC_L.filter(l=>c[l[0]]).map(l=>`<span>${v5E(macP(c[l[0]].date))} ${v5FP(c[l[0]].v[i],2)}</span>`).join('')}`;}
/* 刻度：3～5 條、取 1／2／2.5／5 的倍數 */
function macTicks(lo,hi,n=4){const r=(hi-lo)||1,p=Math.pow(10,Math.floor(Math.log10(r/n))),s=[1,2,2.5,5,10].map(m=>m*p).find(x=>r/x<=n)||p*10,o=[];for(let v=Math.ceil(lo/s-1e-9)*s;v<=hi+s*1e-6;v+=s)o.push(+v.toFixed(6));return {t:o,dg:s>=1?0:Math.min(3,Math.ceil(-Math.log10(s)-1e-9)+(/25/.test(String(s))?1:0))};}
function macCurveDraw(){const el=document.getElementById('mac-csvg'),c=(_mac.d||{}).curve;if(!el||!c||!c.now)return;
  const W=Math.max(260,el.clientWidth||340),H=200,n=c.tenors.length,L=MAC_L.filter(l=>c[l[0]]),v=L.flatMap(l=>c[l[0]].v).filter(x=>x!=null),lo=Math.min(...v),hi=Math.max(...v),pd=(hi-lo)*.12||.2,a=lo-pd,b=hi+pd;
  const X=i=>(i+.5)*W/n,Y=x=>10+(1-(x-a)/(b-a))*(H-20),k=macTicks(a,b);
  el.innerHTML=`<svg width="${W}" height="${H}" role="img" aria-label="${v5E(`殖利率曲線，${macP(c.now.date)}：${c.tenors.map((t,i)=>t+' '+v5FP(c.now.v[i],2)).join('、')}`)}">${k.t.map(t=>`<path d="M0 ${Y(t).toFixed(1)} H${W}" class="mac-gr"/><text x="0" y="${(Y(t)-3).toFixed(1)}" class="mac-ax">${v5FP(t,k.dg)}</text>`).join('')}${L.slice().reverse().map(l=>{const p=c[l[0]].v.map((x,i)=>x==null?null:[X(i),Y(x),i]).filter(Boolean);return `<path d="${p.map((q,i)=>(i?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1)).join(' ')}" class="mac-p ${l[2]}"/>${l[0]==='now'?p.map(q=>`<circle cx="${q[0].toFixed(1)}" cy="${q[1].toFixed(1)}" r="3" data-j="${q[2]}" class="mac-pt"/>`).join(''):''}`;}).join('')}</svg>`;
  const s=document.getElementById('mac-ssvg'),d=c.spread_y1||[];if(s&&d.length>1){const w=Math.max(220,s.clientWidth||320),h=64,y=d.map(p=>p[1]).concat(0),l=Math.min(...y),u=Math.max(...y),rg=(u-l)||1,t0=macT(d[0][0]),t1=macT(d[d.length-1][0]),yy=z=>4+(1-(z-l)/rg)*(h-8);
    s.innerHTML=`<svg width="${w}" height="${h}" role="img" aria-label="近一年 10 年減 3 個月利差，最新 ${v5E(v5S(d[d.length-1][1],2))}"><path d="M0 ${yy(0).toFixed(1)} H${w}" class="mac-ref"/><path d="${d.map((p,i)=>(i?'L':'M')+((macT(p[0])-t0)/((t1-t0)||1)*w).toFixed(1)+' '+yy(p[1]).toFixed(1)).join(' ')}" class="mac-ln"/></svg>`;}
  macTen(_mac.ten);}

// ---------- 詳細面板（手機底部、桌機右側；一次一個） ----------
const macRngs=(e,k)=>{const p=(e&&e.points)||[],y=p.length?(macT(e.period)-macT(p[0][0]))/31557600e3:0;return [[1,'1 年'],[5,'5 年'],[0,'全部']].filter(r=>r[0]===0?y>5.3:r[0]===1||y>1.1);};
/* 區間內的點；不定期調整的利率在區間起點補上當時適用的那一筆 */
function macCut(e,rng){const p=e.points||[];if(!p.length)return [];const end=macT(e.period),a=rng?(()=>{const d=new Date(end);d.setUTCFullYear(d.getUTCFullYear()-rng);return d.getTime();})():-Infinity;
  const w=p.filter(x=>macT(x[0])>=a);if(e.freq!=='S'||!rng)return w;const b=p.filter(x=>macT(x[0])<a).pop();return b?[[new Date(a).toISOString().slice(0,10),b[1]],...w]:w;}
/* 一年前：月資料取同月；日資料取當天或之前 10 天內最近一筆；利率取當時適用的 */
function macYa(e){const p=e.points||[];if(!p.length||e.value==null)return null;const l=e.period;
  if(l.length===7)return p.find(x=>x[0]===(+l.slice(0,4)-1)+l.slice(4))||null;
  const d=(+l.slice(0,4)-1)+l.slice(4),c=p.filter(x=>x[0]<=d);const h=c[c.length-1];return !h?null:e.freq==='S'?h:macT(d)-macT(h[0])<=10*864e5?h:null;}
/* 規則算出的一句話：只描述現在和過去，不預測 */
function macSay(k,e,cut,rng){if(e.value==null)return e.pending?`${c16Md(e.pending)} 的會議結果還沒有對過央行新聞稿，先不顯示現值。`:'';
  const ya=macYa(e),d=ya?macDiff(e,e.value,ya[1]):null,u=macU(e),o=[];
  if(k==='usdtwd'&&d!=null)o.push(d===0?'和一年前相同':`比一年前${d>0?'貶值':'升值'} ${v5F(Math.abs(e.value/ya[1]-1)*100,1)}%`);
  else if(d!=null)o.push(d===0?'和一年前相同':`比一年前${d>0?'高':'低'} ${v5F(Math.abs(d),e.digits)}${u}`);
  if(k==='us_cpi_yoy'||k==='tw_cpi_yoy')o.push(e.value>2?'高於 2%':e.value<2?'低於 2%':'正好 2%');
  const v=cut.map(p=>p[1]);if(v.length>5||e.freq==='S'&&v.length>1){const lo=Math.min(...v),hi=Math.max(...v),nm=rng?`近 ${rng} 年`:'有資料以來';if(hi>lo)o.push(e.value===hi?`是${nm}最高`:e.value===lo?`是${nm}最低`:`在${nm}高低區間的 ${v5F((e.value-lo)/(hi-lo)*100,0)}% 位置`);}
  return o.length?`${k==='tw_signal'?`${e.light}燈，`:''}${o.join('，')}。`:'';}
function macOpen(k){let g=document.getElementById('mac-dlg');if(!g){_mac.ret=document.activeElement;const b=document.createElement('div');b.id='mac-back';b.className='kli-back';b.onclick=macClose;
    g=document.createElement('div');g.id='mac-dlg';g.className='mac-dlg';g.setAttribute('role','dialog');g.setAttribute('aria-modal','true');g.setAttribute('aria-labelledby','mac-h');g.addEventListener('keydown',macKey);document.body.appendChild(b);document.body.appendChild(g);document.body.classList.add('kli-on');}
  _mac.key=k;const e=((_mac.d||{}).series||{})[k];_mac.rng=e&&e.freq==='D'?1:5;macPanel();const x=g.querySelector('.kli-x');if(x)x.focus();
  if(!_mac.h[k])x6Get('/api/macro/'+k,600e3).then(h=>{if(h&&h.points)_mac.h[k]=h;else _mac.h[k]={bad:1};if(_mac.key===k)macPanel();if(_mac.h[k].bad)delete _mac.h[k];});}
function macClose(){['mac-dlg','mac-back'].forEach(i=>{const x=document.getElementById(i);if(x)x.remove();});document.body.classList.remove('kli-on');const k=_mac.key,r=_mac.ret;_mac.key=null;_mac.ret=null;
  try{(r&&r.isConnected?r:document.querySelector(`#e6-body .mac-c[data-k="${k}"]`)).focus();}catch(e){}}
function macKey(e){if(e.key==='Escape'){e.preventDefault();e.stopPropagation();macClose();return;}if(e.key!=='Tab')return;
  const f=[...document.querySelectorAll('#mac-dlg button,#mac-dlg a[href]')].filter(x=>x.offsetParent!==null),a=f[0],z=f[f.length-1];if(!a)return;
  if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}}
function macRng(r){_mac.rng=r;macPanel();const b=document.querySelector(`#mac-dlg [data-r="${r}"]`);if(b)b.focus();}
function macPanel(){const g=document.getElementById('mac-dlg'),k=_mac.key;if(!g||!k)return;const c=macC(k),e0=((_mac.d||{}).series||{})[k]||{},h=_mac.h[k],e=h&&h.points?h:e0,R=macRngs(e),had=g.contains(document.activeElement);if(e.points&&R.length&&!R.some(r=>r[0]===_mac.rng))_mac.rng=R[R.length-1][0];
  const cut=macCut(e,_mac.rng),ya=macYa(e),v=cut,hi=v.length?v.reduce((a,b)=>b[1]>a[1]?b:a):null,lo=v.length?v.reduce((a,b)=>b[1]<a[1]?b:a):null,u=e.unit==='%'?'%':'',row=(n,p,x)=>`<div><dt>${n}</dt><dd><b>${x!=null?x:p?macN(e,p[1])+u:'—'}</b><small>${p?v5E(macP(p[0])):''}</small></dd></div>`;
  const nm=_mac.rng?`近 ${_mac.rng} 年`:'有資料以來',at=e.fetched_at?new Date(e.fetched_at*1e3+8*3600e3).toISOString().slice(0,16).replace('T',' '):'—';
  g.innerHTML=`<div class="kli-hd"><h3 id="mac-h">${c[1]}</h3><button type="button" class="kli-x" onclick="macClose()" aria-label="關閉">×</button></div><div class="mac-bd">
    <div class="mac-top"><b>${macBig(k,e)}</b>${k==='tw_signal'&&e.light&&e.value!=null?`<em style="--lt:${MAC_LT[e.light]}">${v5E(e.light)}燈</em>`:''}<span>${[macChg(k,e),macPer(k,e),macNext(k)].filter(Boolean).join(' · ')}${e.stale?' · 這次沒有更新到，沿用上次的數字':''}</span></div>
    ${h&&h.points?`<div class="mac-rg" role="group" aria-label="圖表區間">${R.map(r=>`<button type="button" data-r="${r[0]}" aria-pressed="${r[0]===_mac.rng}" onclick="macRng(${r[0]})">${r[1]}</button>`).join('')}</div><p class="mac-hv" id="mac-hv" aria-hidden="true">在圖上滑動看每一期</p><div id="mac-big"></div>`:h&&h.bad?'<div class="x6-fail" role="status"><b>歷史資料這次沒有載入</b><span>關閉後再點一次重試。</span></div>':'<div class="skel-wrap"><i class="skel"></i><i class="skel s2"></i></div>'}
    <dl class="mac-dl">${row(e.freq==='S'?'目前':'本期',e.value!=null?[e.freq==='S'?e.since:e.period,e.value]:null,macBig(k,e))}${row(e.freq==='S'?'上次':'前期',e.prev!=null?[e.prev_period,e.prev]:null)}${h&&h.points?row('一年前',ya&&e.freq==='S'?[(+e.period.slice(0,4)-1)+e.period.slice(4),ya[1]]:ya)+row(nm+'最高',hi)+row(nm+'最低',lo):''}</dl>
    ${h&&h.points?`<p class="mac-say">${v5E(macSay(k,e,cut,_mac.rng))}</p>`:''}<p class="mac-what">${c[3]}</p>${e.freq==='M'||e.freq==='S'?'<p class="mac-note">市場預測值沒有可公開使用的來源，這裡只和前值比較。</p>':''}
    <dl class="mac-meta"><div><dt>來源</dt><dd>${e.source?`<a href="${escH(safeU(e.source_url))}" target="_blank" rel="noopener noreferrer">${v5E(e.source)}</a>`:'—'}</dd></div><div><dt>頻率</dt><dd>${{D:'每個交易日',M:'每月',S:'會議調整時'}[e.freq]||'—'}</dd></div><div><dt>單位</dt><dd>${e.unit==='%'?'百分比':v5E(e.unit||'—')}</dd></div><div><dt>取得時間</dt><dd>${v5E(at)}（台北）</dd></div></dl></div>`;
  if(had){const x=g.querySelector('.kli-x');if(x)x.focus();}
  macBigDraw(k,e,cut);}
function macBigDraw(k,e,cut){const el=document.getElementById('mac-big');if(!el)return;if(cut.length<2&&e.freq!=='S'||!cut.length){el.innerHTML=v5Empty('這個區間的資料不足','');return;}
  const ty=macC(k)[2],W=Math.max(260,el.clientWidth||340),H=210,B=20,G=34,PW=W-G,bar=ty==='bar'||ty==='sig',v=cut.map(p=>p[1]),t0=macT(cut[0][0]),t1=Math.max(macT(cut[cut.length-1][0]),e.freq==='S'?macT(e.period):0);
  let a=Math.min(...v),b=Math.max(...v);if(ty==='line'){a=Math.min(a,2);b=Math.max(b,2);}if(bar)a=0;const pd=(b-a)*.08||.2;b+=pd;if(!bar)a-=pd;
  const n=cut.length,bw=PW/n,X=p=>G+(macT(p)-t0)/((t1-t0)||1)*PW,Y=x=>8+(1-(x-a)/(b-a))*(H-8-B),q=macTicks(a,b),dg=Math.min(q.dg,3);
  const xs=bar?cut.map((p,i)=>G+(i+.5)*bw):cut.map(p=>X(p[0]));
  const body=bar?cut.map((p,i)=>`<rect x="${(G+i*bw+(bw>4?.8:0)).toFixed(2)}" y="${Y(p[1]).toFixed(1)}" width="${Math.max(.6,bw-(bw>4?1.6:0)).toFixed(2)}" height="${Math.max(0,H-B-Y(p[1])).toFixed(1)}" fill="${ty==='sig'?MAC_LT[p[2]]||'var(--s3)':i===n-1?'var(--ink)':'var(--t3)'}"/>`).join('')
    :`<path d="${cut.map((p,i)=>i?(ty==='step'?`H${xs[i].toFixed(1)} V${Y(p[1]).toFixed(1)}`:`L${xs[i].toFixed(1)} ${Y(p[1]).toFixed(1)}`):`M${xs[i].toFixed(1)} ${Y(p[1]).toFixed(1)}`).join(' ')}${ty==='step'?` H${W}`:''}" class="mac-ln"/>`;
  const lb=s=>s.length===7?s.replace('-','/'):s.slice(0,7).replace('-','/'),end=e.freq==='S'?e.period:cut[n-1][0];
  el.innerHTML=`<svg width="${W}" height="${H}" role="img" aria-label="${v5E(`${macC(k)[1]}走勢，${macP(cut[0][0])}到${macP(end)}，最新 ${macBig(k,e)}`)}">${q.t.map(t=>`<path d="M${G} ${Y(t).toFixed(1)} H${W}" class="mac-gr"/>`).join('')}${ty==='line'?`<path d="M${G} ${Y(2).toFixed(1)} H${W}" class="mac-ref"/>`:''}${body}${q.t.map(t=>`<text x="0" y="${(Y(t)+4).toFixed(1)}" class="mac-ax">${v5F(t,dg)}</text>`).join('')}<text x="${G}" y="${H-4}" class="mac-ax">${lb(cut[0][0])}</text><text x="${W}" y="${H-4}" text-anchor="end" class="mac-ax">${lb(end)}</text><path d="M0 8 V${H-B}" class="mac-cx" id="mac-cx" visibility="hidden"/></svg>`;
  const s=el.firstElementChild,cx=document.getElementById('mac-cx'),hv=document.getElementById('mac-hv');
  s.addEventListener('pointermove',ev=>{const x=ev.clientX-s.getBoundingClientRect().left;let i=0;if(ty==='step')xs.forEach((z,j)=>{if(z<=x)i=j;});else xs.forEach((z,j)=>{if(Math.abs(z-x)<Math.abs(xs[i]-x))i=j;});
    cx.setAttribute('d',`M${xs[i].toFixed(1)} 8 V${H-B}`);cx.setAttribute('visibility','visible');const p=cut[i];hv.textContent=`${macP(p[0])}${e.freq==='S'?' 起':''}　${macN(e,p[1])}${e.unit==='%'?'%':' '+(e.unit||'')}${p[2]?'　'+p[2]+'燈':''}`;});}
var _macRs=null;window.addEventListener('resize',()=>{clearTimeout(_macRs);_macRs=setTimeout(()=>{if(window._curPage==='market')macCurveDraw();if(_mac.key){const h=_mac.h[_mac.key];if(h&&h.points)macBigDraw(_mac.key,h,macCut(h,_mac.rng));}},150);});
