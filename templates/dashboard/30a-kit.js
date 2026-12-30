// ===== 2026-12-27 全站共用元件（樣式在 15p-style-kit.html）=====
/* 用法（全部回傳 HTML 字串；文字都在這裡跳脫，呼叫端直接給原始值）
   tsSheet(標題, HTML, {ok:['看 32 檔','onclick 內容'], alt:['清除','onclick 內容'], onclose:函式})、tsSheetClose() */
const tsE=v=>escH(v==null?'':v);
const TS_IC={ck:'<svg class="tsi" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" aria-hidden="true"><path d="M3 8.5l3.2 3.2L13 5"/></svg>',
  xs:'<svg class="tsi" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg>',
  up:'<svg class="tsi" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M3 11l5-5 5 5"/></svg>',
  wn:'<svg class="tsi" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M8 3v6M8 11.5v1.5"/></svg>',
  pl:'<svg class="tsi" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" aria-hidden="true"><path d="M8 3v10M3 8h10"/></svg>',
  i:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" aria-hidden="true"><circle cx="8" cy="8" r="6.3"/><path d="M8 7.2v3.6M8 5v.1"/></svg>',
  x:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 3l10 10M13 3L3 13"/></svg>',
  f:'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="M2 4h12M4.5 8h7M7 12h2"/></svg>'};
const tsUd=v=>{const n=Number(v);return v==null||v===''||!isFinite(n)||n===0?'':n>0?'up':'down';};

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
  adv:['漲跌家數','當天上漲、下跌和平盤的檔數。指數上漲而上漲家數偏少，表示漲勢集中於權值股。',[['資料','證交所、櫃買中心收盤行情']]],
  turnover:['成交金額','當日成交總金額，通常與近 20 日平均比較，衡量市場交易熱度。',[['單位','億元'],['資料','證交所、櫃買中心']]],
  inst:['三大法人','外資、投信與自營商。買賣超為買進減賣出，正數為買超，負數為賣超。',[['更新','每個交易日傍晚'],['資料','證交所、櫃買中心']]],
  contrib:['影響指數較大的權值股','個股漲跌對加權指數造成的點數變動，市值越大影響越大。',[['計算方式','以市值占比與漲跌幅推算，與指數實際漲跌核對後才顯示']]],
  ma20:['20 日均線（月線）','近 20 個交易日收盤價的平均。',[['計算方式','用還原權息後的收盤價']]],
  bias:['乖離','股價與均線的差距。乖離擴大表示短期漲跌幅較大，不代表必然回檔。',[['計算方式','（收盤價 − 均線）÷ 均線']]],
  volr:['量比','當日成交量除以前數日平均量，1 倍為平均水準。',[['排行榜','與前 20 個交易日平均比較'],['自選股、加權指數','標示「5 日」者，與前 5 個交易日平均比較']]],
  pe:['本益比','股價除以每股一年獲利的倍數；虧損公司無本益比。',[['資料','證交所、櫃買中心每日公布'],['注意','各產業水準差異大，宜與同業比較']]],
  pb:['股價淨值比','股價除以每股淨值的倍數。',[['資料','證交所、櫃買中心每日公布']]],
  yield:['殖利率','最近一次公告的現金股利除以股價。股利逐年變動，不代表未來配發水準。',[['資料','證交所、櫃買中心每日公布']]],
  rev:['月營收','公司每月 10 日前公布上個月的營業收入。年增率與去年同月比較，月增率與上月比較。',[['資料','公開資訊觀測站'],['注意','單月數字受出貨時間與工作天數影響，可搭配累計年增率判讀']]],
  peers:['同業位置','在同產業中由小到大的排序位置。',[['注意','同業少於 5 檔時不計算']]],
  score:['系統評分','依技術面、籌碼面與財報的固定規則計算，不是買賣建議，亦不代表未來漲跌。',[['缺資料時','不計總分，僅列出可計算的項目']]],
  health:['市場結構','綜合均線位置、上漲家數與成交量能，以 0 至 100 分描述目前市場狀態，不作預測。',[]],
  light:['景氣燈號','國發會每月公布的景氣對策信號，由 9 項指標加總，9 到 45 分。',[['藍燈','9～16'],['黃藍燈','17～22'],['綠燈','23～31'],['黃紅燈','32～37'],['紅燈','38～45'],['資料','國家發展委員會']]],
  curve:['殖利率曲線','不同年期公債殖利率的連線；長天期低於短天期稱為「倒掛」。',[['資料','美國財政部、聯準會']]],
  pp:['百分點','兩個百分比相減的單位。例如由 2% 升至 3%，為增加 1 個百分點。',[]],
  pc:['賣權買權比','賣權未平倉口數除以買權未平倉口數。大於 100% 代表賣權未平倉較多。',[['資料','臺灣期貨交易所']]],
  margin:['融資融券','融資為借款買進股票，融券為借入股票賣出；餘額為尚未償還的數量。',[['更新','每個交易日晚上']]],
  attn:['注意股與處置股','注意股：交易出現異常，由交易所公告提醒。處置股：採分盤撮合並限制交易條件，訂有起訖日期。',[['資料','證交所、櫃買中心公告']]],
  exdiv:['除權息','除權息當日，股價先扣除股利價值，扣除後的價格為當日參考價。',[]],
  adj:['還原價','還原除權息缺口後的價格，適合觀察長期走勢，與當時實際成交價不同。',[]],
  nav:['淨值與折溢價','淨值為 ETF 每單位資產價值；市價高於淨值為溢價，低於淨值為折價。',[['計算方式','（收盤價 − 淨值）÷ 淨值，只在兩者同一天時計算'],['資料','投信投顧公會']]],
  lev:['槓桿與反向 ETF','以「單日」報酬的倍數為目標。因每日重新調整，持有超過一日時，累積報酬與指數累積報酬的倍數不同。',[]],
  atr:['平均波動（ATR）','近期每日平均波動幅度，以元表示。',[]],
  vola:['年化波動','將每日漲跌的標準差換算為年化數值，數值越大波動越大。',[]]
};
