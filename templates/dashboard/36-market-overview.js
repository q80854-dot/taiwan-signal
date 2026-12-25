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
  const lv=ds.intraday||(ds.quote_and_sector||{}).intraday;
  const tdateHtml=(lv&&lv.active)?`<div style="font-size:12px;line-height:1.6;color:var(--t2);font-weight:400;margin-bottom:4px"><b style="color:var(--t1);font-weight:600">${lv.final?'今日收盤最終資料':'盤中即時資料'}</b>（${_bkAny(lv)?`證交所 MIS；MIS 報價不足，其中 ${_bkList(lv)}備援補上`:'證交所 MIS'}，${lv.final?'定案於':'更新於'} ${new Date(lv.snapshot_at*1000).toLocaleTimeString('zh-TW',{timeZone:'Asia/Taipei',hour12:false})}${lv.final?'；官方日行情公布後會自動換成官方數字':'，約 5 分鐘更新一次'}；${lv.n_stock_req!=null?(lv.coverage!=null?`股票當日報價 ${lv.n_stock_today}／${lv.n_stock_req} 檔（${(Math.floor(lv.coverage*1000)/10).toFixed(1)}%）${lv.coverage<0.9?'，部分資料':''}`:`${lv.n_ok} 檔（這一輪沒有要求股票，股票涵蓋率不適用）`):`${lv.n_ok} 檔，回應率 ${lv.completeness!=null?(Math.floor(lv.completeness*1000)/10).toFixed(1)+'%'+(lv.completeness<0.9?'，部分資料':''):'—'}`}）。${_bkAny(lv)?'備援補上的個股取樣時間略有先後。':'上市／上櫃皆為同一時點。'}</div>`:tdate?`<div style="font-size:12px;color:var(--t1);font-weight:600;margin-bottom:4px">📅 以下統計為 <span style="color:var(--down)">${tdate}</span> 收盤後資料${tdate!==todayISO()?'（非今日，TWSE/TPEX 官方尚未公布更新的收盤資料，屬正常現象，不是張數算錯）':'（今日收盤後最新資料）'}</div>`:'<div style="color:var(--warn)">⚠ 無法判斷這份資料實際交易日期，請自行核對是否為最新收盤資料</div>';
  // ★ 新增：2026-09-29——使用者回報「市場總覽的上漲/下跌加起來的數字都有
  // 錯」，根因是 TWSE(上市)／TPEX(上櫃) 兩邊官方資料常常不是同一交易日
  // （見 stock_universe.get_market_breadth() 修正說明），把兩邊混在一起
  // 加總出來的「上漲家數/下跌家數」在這種情況下沒有意義。這裡兩邊日期不
  // 一致時明顯提示，讓使用者知道下方合計數字是「跨兩個交易日加總」，並
  // 附上各自實際的交易日，而不是讓使用者誤以為總數本身算錯了。
  const mismatchHtml=(qs.dates_mismatch&&!(lv&&lv.active))?`<div style="font-size:12px;color:var(--alert);font-weight:600;margin-bottom:4px">⚠ 上市(TWSE)與上櫃(TPEX)目前不是同一交易日的資料——上市：${safe(qs.tse_quote_date,'未知')}；上櫃：${safe(qs.otc_quote_date,'未知')}。兩邊不加總，「合計」暫不計算；請看下方「上市／上櫃分開統計」</div>`:'';
  el.innerHTML=`${tdateHtml}${mismatchHtml}<details class="src-note"><summary>資料來源與更新說明</summary>行情／產業分類來源：${safe(qs.quote_source)}；${safe(qs.sector_source)}${fetchedTxt?'　清單更新時間：'+fetchedTxt+'（每日收盤後刷新一次，非即時盤中）':''}　本頁統計涵蓋全部上市＋上櫃股票，不受每日訊號掃描的200張成交量門檻限制${qs.sector_data_ok===false?'　<span style="color:var(--warn)">⚠ 本次產業分類資料抓取失敗，「產業」欄位暫時一律顯示「其他」</span>':''}</details>`;
}
var _liveStripT=null,_liveStripMs=0;
// 12/06 系統檢查：缺值（null／undefined／非數字）顯示「—」，不再被 Number(null) 變成 0
const _fmtN=(n,d=0)=>(n==null||n===''||!isFinite(Number(n)))?'—':Number(n).toLocaleString('zh-TW',{minimumFractionDigits:d,maximumFractionDigits:d});
const _sg=(n,d=0)=>(n==null||n===''||!isFinite(Number(n)))?'—':(n>0?'+':'')+_fmtN(n,d);
const _col=n=>n>0?'var(--up)':n<0?'var(--down)':'var(--t3)';
function _mins(t){const m=/^(\d{1,2}):(\d{2})/.exec(t||'');return m?(+m[1])*60+(+m[2]):null;}
/* 當日走勢：x 軸固定 09:00–13:30，隨盤中逐步畫滿；虛線＝昨收 */
function sparkSvg(pts,prev,up){
  const W=240,H=56,x0=540,x1=810,pad=4;
  const P=(pts||[]).map(p=>[_mins(p[0]),p[1]]).filter(p=>p[0]!=null&&p[0]>=x0-5&&p[0]<=x1+5);
  if(P.length<2)return '';
  const vals=P.map(p=>p[1]).concat(prev!=null?[prev]:[]);
  let lo=Math.min(...vals),hi=Math.max(...vals);if(hi-lo<1e-9){hi+=1;lo-=1;}
  const r=(hi-lo)*.12;lo-=r;hi+=r;
  const X=m=>((Math.min(Math.max(m,x0),x1)-x0)/(x1-x0)*W).toFixed(1),Y=v=>(pad+(1-(v-lo)/(hi-lo))*(H-2*pad)).toFixed(1);
  const c=up?'var(--up)':'var(--down)';
  let g=prev!=null?`<line x1="0" x2="${W}" y1="${Y(prev)}" y2="${Y(prev)}" stroke="var(--line2)" stroke-dasharray="3 3" stroke-width="1"/>`:'';
  if(P.length>=2){
    const d=P.map((p,i)=>(i?'L':'M')+X(p[0])+' '+Y(p[1])).join(' ');
    const last=P[P.length-1];
    g+=`<path d="${d} L${X(last[0])} ${H} L${X(P[0][0])} ${H} Z" fill="${c}" opacity=".10"/><path d="${d}" fill="none" stroke="${c}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${X(last[0])}" cy="${Y(last[1])}" r="2.6" fill="${c}"/>`;
  }
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="當日走勢">${g}</svg>`;
}
let _txShown='',_txSeq=0,_txDone=0,_txLeg=['','',''],_txLD=[null,null,null];   /* 已顯示的期貨日期、請求序號、選擇權／P/C／大額交易人各自的資料日期與內容：較早發出、較慢回來的請求不蓋掉較新的畫面（Codex 12/08 第 8、9、11、12 輪） */
async function fetchTaifexStrip(){
  const el=document.getElementById('taifex-strip');if(!el)return;
  const my=++_txSeq;
  try{
    const d=await(await fetch('/api/taifex')).json();
    if(d.error||!d.date||!d.items){if(!_txShown&&my>=_txDone){el.hidden=true;fmMarketAppend(el,false);}return;}
    /* 先比交易日：較新一天一律採用；同一天才用請求序號淘汰較早發出的回應；較舊一天不採用（Codex 12/08 第 10 輪） */
    if(d.date>todayISO()||d.date<_txShown||(d.date===_txShown&&my<_txDone))return;
    /* 換到較新一天：序號從這次回應重新起算（只淘汰同一天較早發出的回應；Codex 12/08 第 11 輪） */
    _txDone=d.date!==_txShown?my:Math.max(_txDone,my);_txShown=d.date;
    /* 選擇權／P/C／大額交易人各自比日期：這次的比已顯示的舊（或沒帶）就沿用已顯示的那份，各項獨立、只進不退（Codex 12/08 第 12 輪） */
    /* 日期晚於今天的項目不採用；P/C 比與它的 5 日變化一起保存、一起沿用（Codex 12/08 第 13 輪） */
    const _td=todayISO(),_ok=x=>x&&x<=_td?x:'';
    const lg=[_ok(d.options&&d.options_date),_ok(d.pcr&&d.pcr.date),_ok(d.large&&d.large.date)];
    if(!lg[0]){d.options=null;d.options_date=null;}if(!lg[1]){d.pcr=null;delete d.pcr_chg_5d;}if(!lg[2])d.large=null;
    lg.forEach((x,i)=>{if(_txLD[i]&&(!x||x<_txLeg[i])){if(i===0){d.options=_txLD[0];d.options_date=_txLeg[0];}else if(i===1){d.pcr=_txLD[1].p;if(_txLD[1].c!==undefined)d.pcr_chg_5d=_txLD[1].c;else delete d.pcr_chg_5d;}else d.large=_txLD[2];}else if(x){_txLeg[i]=x;_txLD[i]=i===0?d.options:i===1?{p:d.pcr,c:d.pcr_chg_5d}:d.large;}});
    const o=(d.options||{})['外資及陸資']||{};
    const p=d.pcr,l=d.large;
    const cell=(lab,who,sub)=>{const x=d.items[who];if(!x)return '';const head=(x.tx_net_oi!=null?x.tx_net_oi:x.equiv_net_oi);const eq=(x.equiv_net_oi!=null&&x.tx_net_oi!=null&&x.equiv_net_oi!==x.tx_net_oi)?`大台等效 ${_sg(x.equiv_net_oi)}`:'';const ss=[eq,sub].filter(Boolean).join('　');return `<div><dt>${lab}</dt><dd class="num" style="color:${_col(head)}">${_sg(head)}<small>口</small></dd>${ss?`<em>${ss}</em>`:''}</div>`;};
    const _tp=new Date(Date.now()+8*3600e3),_late=_tp.getUTCDay()>=1&&_tp.getUTCDay()<=5&&_tp.getUTCHours()>=15&&d.date<todayISO();
    const stale=(d.stale||[]).length?`<span class="pill warn" title="期交所這次沒回資料，先沿用上一次成功取得的數字">沿用前次資料</span>`:_late?`<span class="pill warn" title="期交所今日資料尚未取得，系統每 10 分鐘重抓一次">今日資料尚未公布</span>`:'';
    el.hidden=false;
    el.innerHTML=`<header><h3>期交所籌碼</h3><span class="mut"><span>${d.date}</span><span>期貨：臺股期貨(TX)淨未平倉</span>${stale}${d.source==='finmind'?'<span class="pill" title="期交所開放資料還沒更新到最新交易日，改用 FinMind 的期貨三大法人">FinMind 較新</span>':''}</span></header>
    <dl>
      ${cell('外資','外資及陸資',d.foreign_chg_5d!==undefined?'5 日 '+_sg(d.foreign_chg_5d):'')}${cell('投信','投信')}${cell('自營商','自營商')}
      ${d.options_date&&(o.call_net_oi!==undefined||o.put_net_oi!==undefined)?`<div><dt>外資臺指選擇權淨未平倉</dt><dd class="num opt"><span><small>Call</small><b style="font-weight:inherit;color:${_col(o.call_net_oi)}">${o.call_net_oi!=null?_sg(o.call_net_oi):'—'}</b></span><span><small>Put</small><b style="font-weight:inherit;color:${_col(o.put_net_oi)}">${o.put_net_oi!=null?_sg(o.put_net_oi):'—'}</b></span></dd><em>單位：口${d.options_date&&d.options_date!==d.date?`（${escH(d.options_date.slice(5).replace('-','/'))} 資料，期交所選擇權尚未更新）`:''}</em></div>`:''}
      ${p?`<div><dt>Put/Call 未平倉比</dt><dd class="num">${p.oi_ratio}<small>%</small></dd>${(d.pcr_chg_5d!==undefined||(p.date&&p.date!==d.date))?`<em>${d.pcr_chg_5d!==undefined?`5 日 ${d.pcr_chg_5d>0?'+':''}${d.pcr_chg_5d}`:''}${p.date&&p.date!==d.date?`（${escH(String(p.date).slice(5).replace('-','/'))} 資料）`:''}</em>`:''}</div>`:''}
      ${l?`<div><dt>前十大交易人淨部位</dt><dd class="num" style="color:${_col(l.top10_net)}">${_sg(l.top10_net)}<small>口</small></dd><em>占市場 ${l.top10_net_pct}%${l.date&&l.date!==d.date?`（${escH(String(l.date).slice(5).replace('-','/'))} 資料）`:''}</em></div>`:''}
    </dl>
    <p class="mut">${d.foreign_note?d.foreign_note+'（僅描述部位，不影響訊號分數）。':''}主數字為臺股期貨(TX)淨未平倉口數，與券商／媒體口徑一致；括註的大台等效＝臺股期貨＋小型臺指÷4＋微型臺指÷20。來源：${d.source==='finmind'?'FinMind（期交所開放資料尚未更新）':'期交所 OpenAPI'}。</p>`;
    fmMarketAppend(el,true);
  }catch(e){if(!_txShown&&my>=_txDone)el.hidden=true;}   /* 已顯示過就保留（畫面帶資料日期），不因一次失敗整張隱藏 */
}
function _liveStripTick(){if(document.hidden||!['marketoverview','overview'].includes(window._curPage))return;fetchLiveStrip();}
async function fetchLiveStrip(){
  const el=document.getElementById('live-strip');if(!el)return;
  try{
    const [d,sr]=await Promise.all([
      fetch('/api/intraday/overview',{cache:'no-store'}).then(r=>r.json()),
      fetch('/api/intraday/series',{cache:'no-store'}).then(r=>r.ok?r.json():{_err:true}).catch(()=>({_err:true}))]);
    if(!!(d&&d.restricted)){     /* 12/22 OWNER-1222-MIS-OWNER-ONLY：會員與訪客不輪詢、不顯示盤中值，只留說明與官方連結 */
      if(_liveStripT){clearInterval(_liveStripT);_liveStripT=null;}
      el.hidden=false;el.innerHTML=iaNoteHTML(true);
      const w0=document.getElementById('ov-live-wrap');if(w0)w0.hidden=true;return;}
    const _hasIdx=!!(d.indices&&Object.keys(d.indices).length),_b0=d.breadth||{};
    /* 指數讀不到但廣度有資料（例如 Yahoo 補到個股）時，廣度照常顯示、指數區標「—」；盤中照常輪詢（Codex 12/08） */
    // 12/16 系統審查：原本收盤、週末也每 30 秒輪詢，離開頁面後仍持續。改為只在盤中、且停在會顯示它的頁面時更新
    // 盤中 15 秒一次（12/16 站主：指數改每 30 秒取點，畫面每 15 秒讀伺服器共用快取、不打 MIS）；非盤中改 5 分鐘一次（頁面開著跨過開盤時仍會接上盤中更新）
    {const want=(d.ok&&d.market_open)?15000:300000;if(_liveStripT&&_liveStripMs!==want){clearInterval(_liveStripT);_liveStripT=null;}
     if(!_liveStripT){_liveStripT=setInterval(_liveStripTick,want);_liveStripMs=want;}}
    if(!d.ok||(!_hasIdx&&!(_b0.up!=null&&(_b0.up+_b0.down+(_b0.flat||0))>0)&&!_bkAny(d))){el.hidden=true;const w0=document.getElementById('ov-live-wrap');if(w0)w0.hidden=true;return;}
    const ser=(sr&&sr.series)||{};
    /* 狀態：指數即時或廣度即時任一成立就是盤中即時；各指數另依自己的日期／日線備援標示（Codex 第 4 輪） */
    const _fr=!!(d.fresh||d.breadth_fresh);
    const st=d.market_open?(_fr?['live','盤中即時']:['late','資料延遲']):(d.final?['closed','今日收盤・最終']:['closed','休市']);
    const tiles=!_hasIdx?'<div class="mut" style="font-size:12px">加權／櫃買指數：—（這一輪指數讀不到）</div>':[['TAIEX','加權指數'],['OTC','櫃買指數']].map(([k,_nm])=>{
      /* 依加權、櫃買各自顯示：只缺一個時該卡片照實標「—」，不整張消失（Codex 12/08 第 14 輪） */
      const x=d.indices[k];
      if(!x||x.price==null)return `<div class="tile"><div class="tn">${_nm}</div><div class="tv num">—</div><div class="tm mut">這一輪讀不到</div></div>`;
      const up=x.change>=0,c=up?'var(--up)':'var(--down)';
      const pts=ser[k]||[];
      const chart=sparkSvg(pts,x.prev_close,up)||'';
      const note=pts.length<2?`<span class="spark-note">${sr&&sr._err?'走勢圖暫時讀不到':d.market_open?'走勢圖開始累積中':'當日走勢圖從下個盤中起累積'}</span>`:'';
      return `<div class="tile"><div class="tn">${safe(x.name)}</div>
        <div class="tv num">${_fmtN(x.price,2)}</div>
        <div class="tc num" style="color:${x.change==null?'var(--t3)':c}">${x.change==null?'—':`${up?'▲':'▼'} ${_fmtN(Math.abs(x.change),2)}`}　${_sg(x.change_pct,2)}%</div>
        <div class="tsp">${chart}${note}</div>
        <div class="tm num"${x.stale||(x.date&&x.date!==todayISO())?' style="color:var(--warn)"':''}>${x.date&&x.date!==todayISO()?x.date+' ':''}${x.stale&&x.data_date?safe(x.data_date)+' ':''}${x.time||''}${x.stale?`（${safe(x.source||'日線')}備援，非即時）`:x.source?'・'+safe(x.source):''}${!d.market_open&&d.final&&x.fresh!==false&&x.final_official===false&&x.date===todayISO()&&!x.stale?'（非官方收盤值）':''}${x.fresh===false&&x.date===todayISO()&&!x.stale?(d.market_open?'（延遲，非即時）':'（非收盤值）'):''}</div></div>`;}).join('');
    const b=d.breadth||{};let br='';
    /* 2026-12-03（MIS 限流事件）：快照沒抓到任何股票時不顯示 0／0。資料狀態另列一行、不依附在廣度條件內：
       股票今日報價涵蓋不到 9 成時標「部分資料」（每輪照實顯示最新一輪，不沿用舊報價） */
    const _bt=b.up!=null?(b.up+b.down+(b.flat||0)):0;
    if(b.up!=null&&_bt>0){
      const tot=_bt;
      /* 漲跌停價有缺時（MIS 回 "-"）家數未知，顯示 —，不寫成 0（舊快照沒有 limit_known 照舊顯示） */
      const _lmOk=b.limit_known==null||b.limit_known*10>=_bt*9;
      br=`<div class="breadth"><div class="bl"><span>市場廣度${b.scope?`<small style="color:var(--t3)">（${safe(b.scope)}）</small>`:''}</span><span class="num"><b style="color:var(--up)">上漲 ${b.up}</b>　<b style="color:var(--down)">下跌 ${b.down}</b>　平盤 ${b.flat}　漲停 <b style="color:var(--up)">${_lmOk?b.limit_up:'—'}</b>　跌停 <b style="color:var(--down)">${_lmOk?b.limit_down:'—'}</b></span></div>
        <div class="bb" role="img" aria-label="上漲${b.up}檔、平盤${b.flat}檔、下跌${b.down}檔"><i style="width:${b.up/tot*100}%;background:var(--up)"></i><i style="width:${(b.flat||0)/tot*100}%;background:var(--line2)"></i><i style="width:${b.down/tot*100}%;background:var(--down)"></i></div></div>`;
    }
    if(!br&&_bkAny(d))br='<div class="breadth"><div class="bl"><span>市場廣度</span><span class="num">—（這一輪能判定漲跌的股票不足）</span></div></div>';
    const _cv=d.coverage,_dn=[];
    if(_cv!=null&&_cv<0.9)_dn.push(d.n_stock_req!=null
      ?`部分資料：股票只取得 ${_fmtN(d.n_stock_today,0)}／${_fmtN(d.n_stock_req,0)} 檔的當日報價${_bt>0?'，上面的漲跌家數只算這些':''}`
      :`部分資料：這一輪只取得約 ${Math.floor(_cv*100)}% 的報價${_bt>0?'，上面的漲跌家數只算這些':''}`);
    if(_dn.length)br+=`<div class="mut" style="color:var(--warn);font-size:12px;margin-top:4px">${_dn.join('；')}</div>`;
    const ql=d.quality;
    const qn=(ql&&ql.mismatch_rate!=null)?`資料核對：昨收與官方吻合 ${((1-ql.mismatch_rate)*100).toFixed(1)}%（${ql.checked} 檔）`:'';
    el.hidden=false;
    el.innerHTML=`<header><span class="pill ${st[0]}">${st[1]}</span>${d.snap_time?`<span class="mut num"${d.snap_today===false?' style="color:var(--warn)"':''}>報價取樣 ${safe(d.snap_time)}${d.snap_today===false?'（非今日）':''}</span>`:''}<span class="mut">${qn}</span>${_bkAny(d)?`<span class="mut">MIS 報價不足，${_bkList(d)}備援補${_bkBr(d)?`（漲跌家數含其中 ${_bkBr(d)} 檔股票）`:''}</span>`:''}</header><div class="tiles">${tiles}</div>${br}`;
    {const ov=document.getElementById('ov-live'),w=document.getElementById('ov-live-wrap');if(ov&&w){ov.innerHTML=el.innerHTML;w.hidden=false;}}
  }catch(e){el.hidden=true;}
}
async function fetchMarketBreadth(){
  const el=document.getElementById('breadth-row');if(!el)return;
  try{
    const d=await(await fetch('/api/market/breadth',{cache:'no-store'})).json();
    if(d.error)throw new Error(d.error);
    renderMoSourceNote(d.data_sources);
    const warn=(!d.coverage_ok||(d.total&&d.covered<d.total*0.5))?`<div class="kpi-sub" style="color:var(--warn)">涵蓋 ${d.covered}/${d.total} 檔，資料可能不完整</div>`:'';
    /* 2026-12-08：家數中有部分股票的價格來自盤中備援（MIS 報價不足時），照實標示 */
    const _nbk=d.dates_mismatch?((+((d.tse||{}).n_backup)||0)+(+((d.otc||{}).n_backup)||0)):(+d.n_backup||0);
    const bkNote=_nbk?`<div class="kpi-sub" style="color:var(--t3)">其中 ${_nbk} 檔價格來自備援來源（證交所 MIS 報價不足時補上）</div>`:'';
    // ★ 新增：2026-09-29——原本這裡只顯示上市+上櫃「合計」的漲跌家數，使用者
    // 回報這個總數是錯的；根因是上市/上櫃兩邊常常不是同一交易日的資料（見
    // renderMoSourceNote 的 mismatchHtml 說明）。兩邊日期不一致時，額外把
    // 「上市」「上櫃」各自的漲跌家數＋各自日期分開列出來——這兩組才是真正
    // 同一天、可信的統計數字，合計只保留給日期一致時參考。
    const tse=d.tse||{}, otc=d.otc||{};
    const breakdownHtml=d.dates_mismatch?`
      <div style="grid-column:1/-1;margin-top:10px;padding-top:10px;border-top:1px dashed var(--line,#ddd);font-size:12px">
        <div style="font-weight:600;margin-bottom:6px">上市／上櫃分開統計（因日期或行情階段不同，才是正確可信的數字）</div>
        <div style="display:flex;gap:24px;flex-wrap:wrap">
          <div>上市（${safe(tse.quote_date,'未知')}${tse.phase==='intraday'?' 盤中':tse.phase==='close'?' 收盤':''}）：<span style="color:var(--up)">上漲 ${tse.advancers??'—'}</span>　<span style="color:var(--down)">下跌 ${tse.decliners??'—'}</span>　平盤 ${tse.unchanged??'—'}</div>
          <div>上櫃（${safe(otc.quote_date,'未知')}${otc.phase==='intraday'?' 盤中':otc.phase==='close'?' 收盤':''}）：<span style="color:var(--up)">上漲 ${otc.advancers??'—'}</span>　<span style="color:var(--down)">下跌 ${otc.decliners??'—'}</span>　平盤 ${otc.unchanged??'—'}</div>
        </div>
      </div>`:'';
    const pl=d.pool;
    const poolHtml=pl?`
      <div style="grid-column:1/-1;margin-top:10px;padding-top:10px;border-top:1px dashed var(--line,#ddd);font-size:12px">
        <div style="font-weight:600;margin-bottom:6px">同日口徑（掃描池 ${pl.n} 檔，上市＋上櫃皆為 ${safe(pl.date)} 收盤）</div>
        <div style="display:flex;gap:18px;flex-wrap:wrap"><span style="color:var(--up)">上漲 ${pl.advancers}</span><span style="color:var(--down)">下跌 ${pl.decliners}</span><span>平盤 ${pl.unchanged}</span><span>漲停約 ${pl.limit_up}</span><span>跌停約 ${pl.limit_down}</span><span>上漲占比 <b>${pl.adv_ratio}%</b></span></div>
        <div style="font-size:10.5px;color:var(--t3);margin-top:4px">用本系統自己的日線資料計算（還原價，除權息日可能與官方略有出入），僅含流動性達掃描門檻的股票；官方全市場統計在上方，上市常晚一天更新。</div>
      </div>`:'';
    el.innerHTML=`
      <div class="kpi" style="border-left:none"><div class="kpi-label">上漲家數${d.dates_mismatch?'（上市、上櫃日期或行情階段不同，不合計）':''}</div><div class="kpi-val" style="color:var(--up)">${d.advancers??'—'}</div></div>
      <div class="kpi"><div class="kpi-label">下跌家數</div><div class="kpi-val" style="color:var(--down)">${d.decliners??'—'}</div></div>
      <div class="kpi"><div class="kpi-label">平盤家數</div><div class="kpi-val">${d.unchanged??'—'}</div></div>
      <div class="kpi"><div class="kpi-label">漲停家數</div><div class="kpi-val" style="color:var(--up)">${d.limit_up??'—'}</div></div>
      <div class="kpi"><div class="kpi-label">跌停家數</div><div class="kpi-val" style="color:var(--down)">${d.limit_down??'—'}</div>${warn}${bkNote}</div>
      ${d.scope?`<div style="grid-column:1/-1;font-size:11px;color:var(--t3);padding-top:6px">統計範圍：上市＋上櫃${safe(d.scope)}；漲停／跌停以收盤價是否等於當日漲跌停價判定。</div>`:''}
      ${breakdownHtml}
      ${poolHtml}
    `;
  }catch(e){el.innerHTML='<div class="kpi" style="border-left:none"><div class="kpi-label">載入失敗</div></div>';}
}

async function fetchSectorPerf(){
  const tbody=document.getElementById('sector-perf-tbody');
  const sel=document.getElementById('scr-sector');
  try{
    const d=await(await fetch('/api/market/sectors',{cache:'no-store'})).json();
    if(d.error)throw new Error(d.error);
    renderMoSourceNote(d.data_sources);
    const sectors=d.sectors||[];
    if(!sectors.length){if(tbody)tbody.innerHTML='<tr><td colspan="5" style="text-align:center;padding:20px;color:var(--t3)">無資料</td></tr>';return;}
    if(tbody)tbody.innerHTML=sectors.map(s=>`<tr><td>${safe(s.sector)}</td><td>${s.n}</td><td style="color:${clr(s.avg_change_pct)}">${s.avg_change_pct>0?'+':''}${s.avg_change_pct}%</td><td style="color:var(--up)">${s.up}</td><td style="color:var(--down)">${s.down}</td></tr>`).join('');
    if(sel){
      const cur=sel.value;
      sel.innerHTML='<option value="">全部產業</option>'+sectors.map(s=>`<option value="${safe(s.sector)}">${safe(s.sector)}</option>`).join('');
      sel.value=cur;
    }
  }catch(e){if(tbody)tbody.innerHTML='<tr><td colspan="5" style="text-align:center;padding:20px;color:var(--t3)">載入失敗</td></tr>';}
}

async function runScreener(){
  const tbody=document.getElementById('screener-tbody');
  const info=document.getElementById('scr-info');
  const q=document.getElementById('scr-q').value.trim();
  const sector=document.getElementById('scr-sector').value;
  const size=document.getElementById('scr-size').value;
  const minchg=document.getElementById('scr-minchg').value;
  const maxchg=document.getElementById('scr-maxchg').value;
  const params=new URLSearchParams();
  if(q)params.set('q',q);
  if(sector)params.set('sector',sector);
  if(size)params.set('size_cat',size);
  if(minchg!=='')params.set('min_chg_pct',minchg);
  if(maxchg!=='')params.set('max_chg_pct',maxchg);
  tbody.innerHTML='<tr><td colspan="8" style="text-align:center;padding:20px;color:var(--t3)">查詢中…</td></tr>';
  try{
    const d=await(await fetch('/api/screener?'+params.toString(),{cache:'no-store'})).json();
    if(d.error)throw new Error(d.error);
    renderMoSourceNote(d.data_sources);
    const items=d.items||[];
    if(info)info.textContent=`共 ${d.total_matched!==undefined?d.total_matched:items.length} 檔符合（涵蓋全部上市＋上櫃股票）`;
    if(!items.length){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;padding:20px;color:var(--t3)">無符合條件的股票</td></tr>';return;}
    tbody.innerHTML=items.map(s=>{
      const notes=[];
      if(s.in_scan_universe===false)notes.push('<span style="color:var(--t3)">未達掃描門檻</span>');
      if(s.is_disposal_or_attention)notes.push('<span style="color:var(--alert)">處置/注意股</span>');
      return `
      <tr style="cursor:pointer" onclick="goToInstrument('${jsA(s.ticker||(s.code+'.TW'))}')">
        <td>${safe(s.code)}</td><td>${safe(s.name)}</td><td>${safe(s.sector)}</td>
        <td>${safeN(s.close,2)}</td>
        <td style="color:${clr(s.change_pct)}">${s.change_pct!==undefined&&s.change_pct!==null?(s.change_pct>0?'+':'')+s.change_pct+'%':'—'}</td>
        <td>${safe(s.volume_lots)}</td>
        <td class="own-only">${s.has_signal?'<span class="tag green">有訊號</span>':''}</td>
        <td style="font-size:10.5px">${notes.join('　')||'—'}</td>
      </tr>`;}).join('');
  }catch(e){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;padding:20px;color:var(--t3)">查詢失敗</td></tr>';}
}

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
    renderLatestSignals(_signals||[]);renderSignals();
  }catch(e){}
}
function isInWatchlist(ticker){const c=String(ticker).split('.')[0];return getWatchlist().some(w=>w.ticker===ticker||(_me.login_enabled&&w.code===c));}
function toggleWatchlistByTicker(ticker){
  if(_me.login_enabled){toggleMyStar(ticker);return;}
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
  saveWatchlist(list);
  renderLatestSignals(_signals||[]);renderSignals();
  if(document.getElementById('page-watchlist').classList.contains('on'))renderWatchlistPage();
}
function wlStar(ticker){
  const on=isInWatchlist(ticker);
  /* ★ 2026-12-02 外行人檢查：原本是 15×19px 的 <span>，手指很難點中、讀屏也不知道是按鈕；用語統一為「自選股」 */
  return `<button type="button" class="wl-star" onclick="event.stopPropagation();toggleWatchlistByTicker('${ticker}')" title="${on?'從自選股移除':'加入自選股'}" aria-label="${on?'從自選股移除':'加入自選股'}" aria-pressed="${on?'true':'false'}" style="cursor:pointer;color:${on?'var(--warn)':'var(--t3)'};font-size:15px;margin-left:4px;background:none;border:0;padding:4px 6px;line-height:1">${on?'★':'☆'}</button>`;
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
