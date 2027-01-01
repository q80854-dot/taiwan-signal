/*lazy:start stk*/
/* 2026-12-28 個股頁走勢圖下面的各段：只放圖上看不到的。桌機兩兩配對；手機每段先給一行重點，點開才看內容（<details>，開合狀態由 rsUiKeep 保留）。 */
/*lazy:end*/
const stM=()=>{const h=document.documentElement;return !!window.matchMedia&&!(h.classList&&h.classList.contains('force-desktop'))&&window.matchMedia('(max-width:640px)').matches;};
/*lazy:start stk*/
function stFold(card,line,k){_v5.stm=stM();if(!card||!_v5.stm)return card;const m=/<h2>([\s\S]*?)<\/h2>/.exec(card);
  return `<details class="o-card o-c12 st-fold" data-k="st-${k}"><summary><h2>${m?m[1]:''}</h2><span>${line||''}</span></summary>${card.replace(/<h2>[\s\S]*?<\/h2>/,'').replace('class="o-card','class="o-card st-fi')}</details>`;}
/* 沒有內容的段落只留一行 */
const stNil=(t,x,c)=>`<section class="o-card ${c||'o-c12'} st-nil"><h2>${t}</h2><p>${x}</p></section>`;
function stStatC(o){const v=rsVal(),b=`<div class="st-q">${(_v5.src=o.I).map(([n,x,t],i)=>t?`<button type="button" class="o-stat st-src" data-tsf="stSrc" data-tsv="${i}" aria-haspopup="dialog"><span>${n}</span><b>${x}</b></button>`:`<div class="o-stat">${n}<b>${x}</b></div>`).join('')}</div>${o.live?'<div class="o-lbl" style="margin-top:10px">價格為盤中即時；本益比、淨值比、殖利率是官方收盤後估值（非盤中同一時點），成交值為暫定值，收盤後以官方日線為準。</div>':''}`;
  return stFold(v5Card('o-c12','行情與估值',o.mt,b),_v5IsFund()?`殖利率 <b>${v5Yld(v.yl)}</b>`:`本益比 <b class="v5-hpe">${v5F(v.pe,1)}</b>　殖利率 <b>${v5Yld(v.yl)}</b>`,'stat');}
/* 點數字看出處：這個數字、資料日期、來源、怎麼算（名詞白話說明用 TS_TERMS） */
function stSrc(i){const r=(_v5.src||[])[+i];if(!r)return;const m=typeof r[2]==='function'?r[2]():r[2],t=TS_TERMS[m.t],w=x=>x?v5E(String(x).slice(0,10).replace(/-/g,'/')):'沒有標示日期';
  tsSheet(String(r[0]).replace(/<small>[\s\S]*?<\/small>/g,''),`<p class="st-sv">${r[1]}</p>${t?`<p>${v5E(t[1])}</p>`:''}<dl><dt>資料日期</dt><dd>${w(m.d)}</dd><dt>來源</dt><dd>${v5E(m.s)}</dd>${m.h?`<dt>計算方式</dt><dd>${v5E(m.h)}</dd>`:''}</dl>`);}
/* 月營收：金額在走勢圖的日期軸，這裡看年增率怎麼變 */
function stRevC(){const R=rsRev(),S=rsYoySeries(12),has=S.filter(x=>v5Num(x.yoy_pct)!=null).length>1,lk=`<span class="o-lk" onclick="v5Set('tab','fin')">財報</span>`;if(!R)return stNil('月營收年增率','目前沒有這檔的官方月營收。','o-c6');
  const t=`${+R.ym.slice(5)} 月年增 <b class="${v5C(R.yoy)}">${v5SP(R.yoy,1)}</b>`;
  return stFold(v5Card('o-c6','月營收年增率',`到 ${rsYm(R.ym)}　官方每月公布`,`<div class="rs-col">${has?rsYoyChart(S,150):`<p class="rs-say">${t}、月增 <b class="${v5C(R.mom)}">${v5SP(R.mom,1)}</b>。年增率歷史從本站開始累積，兩個月以上才畫圖。</p>`}${R.cyoy==null?'':`<div class="rs-ft"><span>今年${R.ym.slice(5)==='01'?' 1 月':` 1～${+R.ym.slice(5)} 月`}累計年增 <b class="${v5C(R.cyoy)}">${v5SP(R.cyoy,1)}</b></span></div>`}</div>`,lk),t,'rev');}
function stMgC(){const c=rsMarC('o-c6'),p=x=>parseInt(x.period)*4+ +String(x.period).slice(-1);if(!c)return '';
  const L=(((_v5.d||{}).fin_series||{}).margin||[]).filter(x=>/^\d{2,3}Q[1-4]$/.test(String(x.period))).sort((a,b)=>p(a)-p(b)).pop()||{},g=v5Num(L.gross_margin_pct);
  return stFold(c,`${parseInt(L.period)+1911} 第 ${String(L.period).slice(-1)} 季${g==null?`營業利益率 <b>${v5FP(L.operating_margin_pct,1)}</b>`:`毛利率 <b>${v5FP(g,1)}</b>`}`,'mar');}
/* 法人逐日在走勢圖上；這裡只留一行合計、外資持股與大戶 */
function stFlowL(){const fm=_v5.fm,IV=v5Inst(),H=rsHold(fm),dp=(_v5.d||{}).dispersion||{},x=[];
  if(IV.days.length)x.push(`${rsFlowSay(IV)}（${rsFlowMt(IV).replace('單位：張　','')}）`);if(H.r!=null)x.push(`外資持股 <b>${v5FP(H.r,2)}</b>${H.d?`（${H.d}）`:''}`);if(dp.big_pct!=null)x.push(`400 張以上大戶 <b>${v5FP(dp.big_pct,1)}</b>${dp.date?`（${v5Wd(dp.date)}${dp.stale?'，沿用前次':''}）`:''}`);
  return `<section class="o-card o-c12 st-nil"><h2>籌碼</h2><p>${x.length?x.map(t=>`<span>${t}</span>`).join(' '):fm?(fm.failed||[]).includes('chips')?'法人買賣超暫時無法讀取。':'目前沒有這檔的法人買賣超資料。':_v5.fmE?'暫時無法讀取。':'載入中…'}</p><button type="button" class="o-lk" onclick="v5Set('tab','chip')">法人與大戶明細</button></section>`;}
function stFallL(){const i=((_v5.fm||{}).income)||{},Y=i.fallback==='official'&&i.ytd?i.ytd:(i.quarters||[]).filter(x=>v5QEnd(x.date)).slice(-1)[0]||{},r=v5Num(Y.revenue),n=v5Num(Y.net);
  return !_v5.fm?(_v5.fmE?'暫時無法讀取':'載入中…'):r>0&&n!=null?`每 100 元${v5E(i.revenue_label||'營收')}${n<0?'虧損':'留下'} <b>${v5F(Math.abs(n/r*100),1)} 元</b>`:((_v5.fm||{}).failed||[]).includes('income')?'暫時無法讀取':'沒有可拆解的數字';}
function stValL(){const p=(_v5.d||{}).peers||{},r=p.rank_by_pe,v=rsVal();return Array.isArray(r)&&v5Num(r[0])!=null?`本益比由低到高第 <b>${r[0]}</b>／${r[1]}`:v.pe!=null&&rsPmed()!=null?`本益比 <b>${v5F(v.pe,1)}</b>，同業中位 ${v5F(rsPmed(),1)}`:'沒有可比較的同業';}
function stEvtC(){const n=(((_v5.d||{}).announcements||{}).items||[])[0];return stFold(rsEventC(),n?`${v5Md(String(n.date||'').replace(/\//g,'-'))} ${v5E(n.subject)}`:'近期沒有查到重大訊息','evt');}
/*lazy:end*/
