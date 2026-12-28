// ===== 2026-12-27 全站共用元件（樣式在 15p-style-kit.html）=====
/* 用法（全部回傳 HTML 字串；文字都在這裡跳脫，呼叫端直接給原始值）
   tsList(列[], {n:欄數, cw:'92px', head:['股票','月營收','年增']})   head 可省略
   tsRow({code, name, sub:['上市','半導體'], cells:[{v:'529.15', s:'−0.15%', c:'down'}], ev:'12/30 除息', evw:true, badge:HTML, opt:0, act:'屬性字串'})
     沒給 act：點了就到個股頁。cells 的 c＝up／down，套在 s；要連 v 一起上色給 cv。opt＝320 寬時先藏第幾欄（三欄才需要）
   tsHead(標題, 日期與單位, {i:'名詞鍵', link:['文字','onclick 內容']})
   tsInfo('名詞鍵')   ⓘ 按鈕；內容在 TS_TERMS
   tsNone('原因', '最後成功日期')
   tsTabs／tsSeg／tsChips([[值,文字,檔數]], 目前值, '函式名')   點了呼叫 函式名(值)
   tsSheet(標題, HTML, {ok:['看 32 檔','onclick 內容'], alt:['清除','onclick 內容'], onclose:函式})、tsSheetClose() */
const tsE=v=>escH(v==null?'':v);
const TS_IC={i:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6.3"/><path d="M8 7.2v3.6M8 5v.1"/></svg>',
  x:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 3l10 10M13 3L3 13"/></svg>',
  f:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M2 4h12M4.5 8h7M7 12h2"/></svg>'};
const tsUd=v=>{const n=Number(v);return v==null||v===''||!isFinite(n)||n===0?'':n>0?'up':'down';};
function tsCell(c,o){if(c&&c.html!=null)return `<span class="ts-v ts-sk${o?' ts-o':''}">${c.html}</span>`;const v=c&&c.v!=null&&c.v!==''?c.v:'—';
  return `<span class="ts-v${o?' ts-o':''}"><b${c&&c.cv?` class="${c.cv}"`:''}>${tsE(v)}</b>${c&&c.s!=null&&c.s!==''?`<small${c.c?` class="${c.c}"`:''}>${tsE(c.s)}</small>`:''}</span>`;}
function tsRow(r){const nm=r.name==null||r.name===''?r.code:r.name,act=r.act||`data-stk="${jsA(r.code)}"`;
  return `<button type="button" class="ts-row" ${act}><span class="ts-nm"><b title="${tsE(nm)}">${tsE(nm)}</b><small><i>${tsE(String(r.code==null?'':r.code).replace(/\.TWO?$/,''))}</i>${(r.sub||[]).filter(x=>x!=null&&x!=='').map(x=>`<i>${tsE(x)}</i>`).join('')}${r.badge||''}</small></span>`+
    (r.cells||[]).map((c,i)=>tsCell(c,r.opt===i)).join('')+(r.ev?`<span class="ts-ev${r.evw?' w':''}">${tsE(r.ev)}</span>`:'')+'</button>';}
function tsList(rows,o){o=o||{};const n=o.n||1,h=o.head;
  return `<div class="ts-list n${n}" style="--n:${n}${o.cw?`;--cw:${o.cw}`:''}">${h?`<div class="ts-lh">${h.map((x,i)=>`<span${o.opt!=null&&i===o.opt+1?' class="ts-o"':''}>${x&&x.html!=null?x.html:tsE(x)}</span>`).join('')}</div>`:''}${rows.join('')}</div>`;}
function tsInfo(k){const t=TS_TERMS[k];return t?`<button type="button" class="ts-i" data-tsi="${tsE(k)}" aria-label="${tsE(t[0])}是什麼">${TS_IC.i}</button>`:'';}
function tsHead(t,sub,o){o=o||{};return `<div class="ts-h"><div><h2>${tsE(t)}${o.i?tsInfo(o.i):''}</h2>${sub?`<p>${tsE(sub)}</p>`:''}</div>${o.link?`<button type="button" onclick="${o.link[1]}">${tsE(o.link[0])}</button>`:''}</div>`;}
function tsNone(why,last){return `<p class="ts-0">${tsE(why)}${last?`，最後一次成功是 ${tsE(last)}`:''}。</p>`;}
const _tsOpt=(cls,a,cur,fn,role)=>`<div class="${cls} x-rs" role="${role?'tablist':'group'}">${a.map(([v,t,n])=>`<button type="button" class="${String(v)===String(cur)?'on':''}" ${role?'role="tab" aria-selected':'aria-pressed'}="${String(v)===String(cur)}" data-tsv="${tsE(v)}" data-tsf="${tsE(fn)}">${tsE(t)}${n!=null?`<small>${tsE(n)}</small>`:''}</button>`).join('')}</div>`;
const tsTabs=(a,cur,fn)=>_tsOpt('ts-tabs',a,cur,fn,1),tsSeg=(a,cur,fn)=>_tsOpt('ts-seg',a,cur,fn),tsChips=(a,cur,fn)=>_tsOpt('ts-chips',a,cur,fn);
const tsFilterBtn=(n,act,t)=>`<button type="button" class="ts-fb" onclick="${act}" aria-haspopup="dialog">${TS_IC.f}${tsE(t||'篩選')}${n?`<b>${n}</b>`:''}</button>`;

var _tsDlg=null;
function tsSheet(title,html,o){o=o||{};let d=document.getElementById('ts-dlg');
  if(!d){d=document.createElement('dialog');d.id='ts-dlg';d.className='ts-dlg';d.setAttribute('aria-labelledby','ts-dlg-h');document.body.appendChild(d);
    d.addEventListener('click',e=>{if(e.target===d)tsSheetClose();});   /* 點背景關掉：背景的點擊目標是 dialog 本身 */
    d.addEventListener('close',()=>{const c=_tsDlg;_tsDlg=null;if(c&&c.onclose)c.onclose();if(c&&c.ret&&c.ret.isConnected)try{c.ret.focus({preventScroll:true});}catch(e){}});}
  const ret=d.open&&_tsDlg?_tsDlg.ret:document.activeElement,b=(x,c)=>x?`<button type="button" class="btn${c}" onclick="${x[1]}">${tsE(x[0])}</button>`:'';
  d.innerHTML=`<header><h2 id="ts-dlg-h">${tsE(title)}</h2><button type="button" class="ts-x" onclick="tsSheetClose()" aria-label="關閉">${TS_IC.x}</button></header><div class="ts-db" tabindex="-1">${html}</div>${o.ok||o.alt?`<footer>${b(o.alt,'')}${b(o.ok,' primary')}</footer>`:''}`;
  _tsDlg={ret,onclose:o.onclose};if(!d.open){if(d.showModal)d.showModal();else d.setAttribute('open','');}
  const bd=d.querySelector('.ts-db');bd.scrollTop=0;bd.focus({preventScroll:true});}
function tsSheetClose(){const d=document.getElementById('ts-dlg');if(!d||!d.open)return;if(d.close)d.close();else{d.removeAttribute('open');_tsDlg=null;}}
function tsTerm(k){const t=TS_TERMS[k];if(!t)return;tsSheet(t[0],`<p>${tsE(t[1])}</p>${(t[2]||[]).length?`<dl>${t[2].map(x=>`<dt>${tsE(x[0])}</dt><dd>${tsE(x[1])}</dd>`).join('')}</dl>`:''}`);}
document.addEventListener('click',e=>{const t=e.target&&e.target.closest?e.target.closest('[data-tsi],[data-tsf],[data-stk]'):null;if(!t)return;
  if(t.dataset.tsi){e.preventDefault();e.stopPropagation();return tsTerm(t.dataset.tsi);}
  if(t.dataset.tsf){const f=window[t.dataset.tsf];if(typeof f==='function')f(t.dataset.tsv);return;}
  if(t.dataset.stk)goToInstrument(t.dataset.stk);},true);

/* 名詞：[標題, 一兩句白話, [[欄,值]…]（怎麼算、資料來源、什麼時候更新）]。只寫查得到的事，不寫買賣建議 */
const TS_TERMS={
  adv:['漲跌家數','當天上漲、下跌和平盤的檔數。指數漲但上漲家數少，代表是少數權值股在撐。',[['資料','證交所、櫃買中心收盤行情']]],
  turnover:['成交金額','當天買賣的總金額。和近 20 日平均相比，才看得出今天是熱還是冷。',[['單位','億元'],['資料','證交所、櫃買中心']]],
  inst:['三大法人','外資、投信、自營商三種大型機構。買賣超是買進減賣出，正數代表買得比賣得多。',[['更新','每個交易日傍晚'],['資料','證交所、櫃買中心']]],
  contrib:['帶盤的權值股','每檔個股讓加權指數漲或跌了幾點。市值越大的股票影響越大。',[['怎麼算','用市值占比和漲跌幅推算，和指數實際漲跌核對過才顯示']]],
  ma20:['20 日均線（月線）','近 20 個交易日收盤價的平均。',[['怎麼算','用還原權息後的收盤價']]],
  bias:['乖離','股價離均線多遠。數字越大，代表短期漲跌越多，不代表一定會拉回。',[['怎麼算','（收盤價 − 均線）÷ 均線']]],
  volr:['量比','今天的成交量是近 20 日平均的幾倍。1 倍代表和平常一樣。',[]],
  pe:['本益比','股價是每股一年獲利的幾倍。虧損的公司沒有本益比。',[['資料','證交所、櫃買中心每日公布'],['注意','不同產業的水準差很多，適合和同業比']]],
  pb:['股價淨值比','股價是每股淨值的幾倍。',[['資料','證交所、櫃買中心每日公布']]],
  yield:['殖利率','最近一次公告的現金股利除以股價。股利每年會變，不代表明年也有這麼多。',[['資料','證交所、櫃買中心每日公布']]],
  rev:['月營收','公司每月 10 日前公布上個月的營業收入。年增是和去年同一個月比，月增是和上個月比。',[['資料','公開資訊觀測站'],['注意','單月會受出貨時間和工作天數影響，可以搭配累計年增一起看']]],
  peers:['同業位置','在同一個產業裡，由小到大排在哪個位置。',[['注意','同業少於 5 檔時不計算']]],
  score:['系統評分','依技術、籌碼、財報的固定規則算出來的分數，不是買賣建議，也不代表未來漲跌。',[['缺資料時','不給總分，只列出算得出來的部分']]],
  health:['市場體質','把大盤站上均線的比例、上漲家數和量能整理成一個 0 到 100 的分數，描述現在的狀態，不預測之後。',[]],
  light:['景氣燈號','國發會每月公布的景氣對策信號，由 9 項指標加總，9 到 45 分。',[['藍燈','9～16'],['黃藍燈','17～22'],['綠燈','23～31'],['黃紅燈','32～37'],['紅燈','38～45'],['資料','國家發展委員會']]],
  curve:['殖利率曲線','不同年期公債的利率連成一條線。長天期低於短天期叫「倒掛」。',[['資料','美國財政部、聯準會']]],
  pp:['百分點','兩個百分比相減的單位。例如從 2% 變成 3%，是增加 1 個百分點。',[]],
  pc:['賣權買權比','賣權未平倉口數除以買權未平倉口數。大於 100% 代表賣權未平倉較多。',[['資料','臺灣期貨交易所']]],
  margin:['融資融券','融資是借錢買股票，融券是借股票來賣。餘額是還沒還的數量。',[['更新','每個交易日晚上']]],
  attn:['注意股與處置股','注意：交易出現異常，交易所提醒投資人。處置：撮合變慢、買賣限制較多，有起訖日期。',[['資料','證交所、櫃買中心公告']]],
  exdiv:['除權息','公司發股利那天，股價會先扣掉股利的價值，扣完的價格就是當天的參考價。',[]],
  adj:['還原價','把除權息造成的跳空補回去後的價格，適合看長期走勢；和當時實際成交價不同。',[]],
  nav:['淨值與折溢價','淨值是 ETF 每一單位實際值多少錢。股價高於淨值叫溢價，低於淨值叫折價。',[['怎麼算','（收盤價 − 淨值）÷ 淨值，只在兩者同一天時計算'],['資料','投信投顧公會']]],
  lev:['槓桿與反向 ETF','目標是「單日」報酬的倍數。持有超過一天，因為每天重新計算，結果會和指數累積報酬的倍數不同。',[]],
  atr:['平均波動（ATR）','這檔股票平常一天大約波動多少元。',[]],
  vola:['年化波動','把每天漲跌的起伏換算成一年的幅度，數字越大代表起伏越大。',[]]
};
