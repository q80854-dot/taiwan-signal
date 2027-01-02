/* 2026-12-08：盤中備援來源（鉅亨網、Yahoo 股市、富果）補了幾檔、其中算進漲跌家數幾檔；只列有補到的來源 */
function _bkAny(d){return !!(d&&(d.n_cnyes||d.n_yahoo||d.n_fugle));}
function _bkList(d){return [d.n_cnyes?`${+d.n_cnyes} 檔由鉅亨網`:'',d.n_yahoo?`${+d.n_yahoo} 檔由 Yahoo 股市`:'',d.n_fugle?`${+d.n_fugle} 檔由富果`:''].filter(Boolean).join('、');}
function _bkBr(d){return (+d.n_cnyes_breadth||0)+(+d.n_yahoo_breadth||0)+(+d.n_fugle_breadth||0);}
// ★ 新增：2026-09-29——市場總覽頁。漲跌家數／產業排行／股票篩選器現在都從
// build_full_universe() 算出（不設200張成交量門檻，涵蓋全部上市＋上櫃股票，
// 見 stock_universe.py 2026-09-29 修正說明），不對全市場即時算技術指標
// （成本太高），股票篩選器同理只用既有欄位（代號/名稱/產業/規模/價格/
// 漲跌幅/量），不支援技術指標篩選。
function renderMoSourceNote(ds){
  const el=document.getElementById('mo-source-note');if(!el||!ds)return;
  const qs=ds.quote_and_sector||ds; // /api/market/breadth 直接把 data_sources 塞在頂層是 get_universe_data_meta() 的原始結構
  const fetchedTxt=qs.fetched_at?toTaipeiStr(new Date(qs.fetched_at*1000).toISOString()):null;
  // ★ 新增：2026-09-29——同 renderInstrument()：明確標示這頁的漲跌家數／
  // 產業排行／篩選器背後的成交量、價格是「哪一個交易日」收盤後的資料，
  // 避免使用者把 TWSE/TPEX 官方尚未更新（非今日）誤會成張數算錯。
  const tdate=qs.quote_trading_date;
  const lv=document.documentElement.classList.contains('is-owner')?(ds.intraday||(ds.quote_and_sector||{}).intraday):null;   /* 盤中快照狀態只給站主 */
  const tdateHtml=(lv&&lv.active)?`<div style="font-size:12px;line-height:1.6;color:var(--t2);font-weight:400;margin-bottom:4px"><b style="color:var(--t1);font-weight:600">${lv.final?'今日收盤最終資料':'盤中即時資料'}</b>（${_bkAny(lv)?`證交所 MIS；其中 ${_bkList(lv)}備援補上（昨收逐檔核對官方，成交價抽樣核對）`:'證交所 MIS'}，${lv.final?'定案於':'更新於'} ${new Date(lv.snapshot_at*1000).toLocaleTimeString('zh-TW',{timeZone:'Asia/Taipei',hour12:false})}${lv.final?'；官方日行情公布後會自動換成官方數字':'，約 5 分鐘更新一次'}；${lv.n_stock_req!=null?(lv.coverage!=null?`股票當日報價 ${lv.n_stock_today}／${lv.n_stock_req} 檔（${(Math.floor(lv.coverage*1000)/10).toFixed(1)}%）${lv.coverage<0.9?'，部分資料':''}`:`${lv.n_ok} 檔（這一輪沒有要求股票，股票涵蓋率不適用）`):`${lv.n_ok} 檔，回應率 ${lv.completeness!=null?(Math.floor(lv.completeness*1000)/10).toFixed(1)+'%'+(lv.completeness<0.9?'，部分資料':''):'—'}`}）。${_bkAny(lv)?'備援補上的個股取樣時間略有先後。':'上市／上櫃皆為同一時點。'}</div>`:tdate?`<div style="font-size:12px;color:var(--t1);font-weight:600;margin-bottom:4px">本頁統計為 ${safe(tdate)} 收盤後資料${tdate!==todayISO()?(window._mktClosed?'（今天休市，這是官方目前最新的收盤資料）':lqClock()<810?'（今天還沒收盤）':'（官方還沒公布今天的收盤資料）'):'（今日收盤）'}</div>`:'<div style="color:var(--warn)">無法判斷這份資料的交易日期，請自行核對是否為最新收盤資料</div>';
  // ★ 新增：2026-09-29——使用者回報「市場總覽的上漲/下跌加起來的數字都有
  // 錯」，根因是 TWSE(上市)／TPEX(上櫃) 兩邊官方資料常常不是同一交易日
  // （見 stock_universe.get_market_breadth() 修正說明），把兩邊混在一起
  // 加總出來的「上漲家數/下跌家數」在這種情況下沒有意義。這裡兩邊日期不
  // 一致時明顯提示，讓使用者知道下方合計數字是「跨兩個交易日加總」，並
  // 附上各自實際的交易日，而不是讓使用者誤以為總數本身算錯了。
  const mismatchHtml=(qs.dates_mismatch&&!(lv&&lv.active))?`<div style="font-size:12px;color:var(--alert);font-weight:600;margin-bottom:4px">上市與上櫃目前不是同一個交易日的資料。上市：${safe(qs.tse_quote_date,'未知')}；上櫃：${safe(qs.otc_quote_date,'未知')}。兩邊不加總；請用上方「上市／上櫃」切換查看</div>`:'';
  el.innerHTML=`${tdateHtml}${mismatchHtml}<details class="src-note"><summary>資料來源與更新說明</summary>行情／產業分類來源：${safe(qs.quote_source)}；${safe(qs.sector_source)}${fetchedTxt?'　清單更新時間：'+fetchedTxt+'（每日收盤後刷新一次，非即時盤中）':''}　本頁統計涵蓋全部上市＋上櫃股票，不受每日訊號掃描的200張成交量門檻限制${qs.sector_data_ok===false?'　<span style="color:var(--warn)">本次產業分類資料抓取失敗，「產業」欄位暫時一律顯示「其他」</span>':''}</details>`;
}
// 12/06 系統檢查：缺值（null／undefined／非數字）顯示「—」，不再被 Number(null) 變成 0
const _fmtN=(n,d=0)=>(n==null||n===''||!isFinite(Number(n)))?'—':Number(n).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const _sg=(n,d=0)=>(n==null||n===''||!isFinite(Number(n)))?'—':(n>0?'+':'')+_fmtN(n,d);
// ★ 新增：2026-09-29——觀察清單（使用者要求，參考 Perplexity 規劃書「觀察清單」
// 章節，但先用 localStorage 做，不做真的會員/資料庫——見使用者本人指示：會員
// 系統留到最後。清單只存在使用者這台瀏覽器，不同步、不送後端。
let _wl=[];
function getWatchlist(){return _wl;}
function saveWatchlist(list){_wl=list;setEl('wl-count-badge',list.length);}
async function loadWatchlist(){
  await loadMe();
  if(_me.login_enabled){try{localStorage.removeItem('dashWatchlist');}catch(e){}   /* 舊版單人模式留在瀏覽器的清單：登入模式不再使用，移除 */
    await loadMyStarList();return;}
  try{
    const d=await(await fetch('/api/watchlist',{cache:'no-store'})).json();
    _wl=d.watchlist||[];
    // 舊版存在瀏覽器的清單：第一次載入時搬到伺服器
    let old=[];try{old=JSON.parse(localStorage.getItem('dashWatchlist')||'[]');}catch(e){}
    const have=new Set(_wl.map(w=>w.ticker));
    for(const w of old){if(w&&w.ticker&&!have.has(w.ticker)){
      await fetch('/api/watchlist',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify({ticker:w.ticker,code:w.code,name:w.name})});}}
    if(old.length){const d2=await(await fetch('/api/watchlist',{cache:'no-store'})).json();_wl=d2.watchlist||[];try{localStorage.removeItem('dashWatchlist');}catch(e){}}
    setEl('wl-count-badge',_wl.length);
    
  }catch(e){}
}
function isInWatchlist(ticker){const c=String(ticker).split('.')[0];if(_me.login_enabled&&_mw.mine)return !!_mw.mine[c];return getWatchlist().some(w=>w.ticker===ticker||(_me.login_enabled&&w.code===c));}
function toggleWatchlistByTicker(ticker,seen){
  if(_me.login_enabled){toggleMyStar(ticker,seen);return;}
  let list=getWatchlist();
  if(list.some(w=>w.ticker===ticker)){
    list=list.filter(w=>w.ticker!==ticker);
    fetch('/api/watchlist?ticker='+encodeURIComponent(ticker),{method:'DELETE',headers:{'X-TS':'1'}}).catch(()=>{});
  }else{
    const sig=(_signals||[]).find(s=>s.ticker===ticker);
    const it={ticker,code:sig?.code||ticker.split('.')[0],name:sig?.name||ticker,added_at:new Date().toISOString()};
    list.push(it);
    fetch('/api/watchlist',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(it)}).catch(()=>{});
  }
  saveWatchlist(list);starPaint();
  if(document.getElementById('page-watchlist').classList.contains('on'))renderWatchlistPage();
}
/* 清單讀完或改完後，把畫面上每一顆星號改成目前的狀態 */
function starPaint(){document.querySelectorAll('.wl-star[data-t]').forEach(b=>{const on=isInWatchlist(b.dataset.t),t=on?'從自選股移除':'加入自選股';
  b.textContent=on?'★':'☆';b.title=t;b.setAttribute('aria-label',t);b.setAttribute('aria-pressed',String(on));b.style.color=on?'var(--warn)':'var(--t3)';});}
function wlStar(ticker){
  const on=isInWatchlist(ticker);
  /* ★ 2026-12-02 外行人檢查：原本是 15×19px 的 <span>，手指很難點中、讀屏也不知道是按鈕；用語統一為「自選股」 */
  return `<button type="button" class="wl-star" data-t="${ticker}" onclick="event.stopPropagation();toggleWatchlistByTicker('${ticker}',this.getAttribute('aria-pressed')==='true')" title="${on?'從自選股移除':'加入自選股'}" aria-label="${on?'從自選股移除':'加入自選股'}" aria-pressed="${on?'true':'false'}" style="cursor:pointer;color:${on?'var(--warn)':'var(--t3)'};font-size:15px;margin-left:4px;background:none;border:0;padding:4px 6px;line-height:1">${on?'★':'☆'}</button>`;
}
function renderWatchlistPage(){
  const el=document.getElementById('watchlist-container');if(!el)return;
  /* 第一眼審查 #10：手機直接開 /#watchlist 時身分還沒回來，_me.login_enabled 未定 → 誤走單人模式畫出空白。先等身分。 */
  if(!_meLoaded){loadMe().then(()=>{if(window._curPage==='watchlist')renderWatchlistPage();}).catch(()=>{});return;}
  try{renderMyAlerts();}catch(e){}   // 我的到價提醒清單（登入會員）
  if(_me.login_enabled){renderMyWatch();return;}
  const list=getWatchlist();
  if(!list.length){el.innerHTML='<div class="empty"><div class="empty-label">自選股</div>目前是空的，在訊號卡上按 ☆ 加入</div>';return;}
  el.innerHTML=list.map(w=>{
    const live=(_signals||[]).find(s=>s.ticker===w.ticker);
    if(live){
      return `<div class="sig-card ${live.direction==='buy'?'':'sell'}">
        <div class="sig-head">
          <div><span class="sig-name">${safe(live.name)}${live.code?'（'+safe(live.code)+'）':''}</span><span class="sig-badge ${live.direction}">${live.direction==='buy'?'做多':'做空'}</span>${wlStar(w.ticker)}</div>
          <div class="sig-score" style="color:${live.score>=85?'var(--up)':live.score>=75?'var(--warn)':'var(--t3)'}">${live.score||0}</div>
        </div>
        <div class="sig-grid">
          <div class="sig-item"><label>現價</label><span>${safeN(live.current_price,2)}</span></div>
          <div class="sig-item"><label>停損</label><span style="color:var(--down)">${safeN(live.stop_loss,2)}</span></div>
          <div class="sig-item"><label>目標 1</label><span style="color:var(--up)">${safeN(live.tp1,2)}</span></div>
          <div class="sig-item"><label>張數</label><span>${safe(live.suggested_lots,1)}</span></div>
        </div>
        <div class="sig-footer">目前有效訊號</div>
      </div>`;
    }
    return `<div class="sig-card" style="border-left-color:var(--line2)">
      <div class="sig-head"><div><span class="sig-name">${safe(w.name)}${w.code?'（'+safe(w.code)+'）':''}</span></div>${wlStar(w.ticker)}</div>
      <div style="font-size:11px;color:var(--t3)">目前無有效訊號　加入時間：${toTaipeiStr(w.added_at)||'—'}</div>
    </div>`;
  }).join('');
}
