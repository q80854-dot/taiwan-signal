/*lazy:start stk*/
// ★ 新增：2026-09-29——個股研究頁。整合 /api/instruments/<ticker>，把已經存在、
// 但分散在各模組的資料（行情、技術指標、基本面、重大訊息、目前訊號、歷史訊號）
// 集中顯示在一頁。技術指標直接沿用 indicators.py 的 calc_all_indicators()，
// 跟 scanner.py 產生即時訊號用的是同一套計算，避免這裡跟訊號卡數字對不上。
let _instSeq=0;   /* ★ 2026-12-03（程式審查 P0）：查 A 後又查 B，A 較晚回來時不可覆蓋 B 的頁面 */
async function fetchInstrument(){
  const my=++_instSeq;
  /* ★ 2026-12-03（程式審查 P0）：全形數字（中文輸入法全形模式）先轉半形，判斷與送出都用轉好的值 */
  const raw=(document.getElementById('inst-ticker').value||'').trim().replace(/[０-９Ａ-Ｚａ-ｚ．]/g,c=>String.fromCharCode(c.charCodeAt(0)-65248));
  if(!raw){toast('請輸入股票代號或名稱');return;}
  try{if(/^\d{4,6}[A-Z]?$/i.test(raw.split('.')[0]))is9Remember(raw.split('.')[0].toUpperCase());}catch(e){}
  // ★ 修正：2026-09-29——使用者回報「個股研究的資料有錯誤」，這裡找到另一個
  // 獨立的根因：前端原本不管使用者有沒有輸入後綴，只要沒帶「.」就一律自己補
  // 上「.TW」（假設是上市），但後端 /api/instruments/<ticker> 的
  // had_suffix（判斷「使用者是否自己指定後綴」）就是看網址裡有沒有「.」——
  // 前端補了「.TW」之後，後端看到的永遠是「使用者自己指定了 .TW」，導致
  // 後端原本專門為了處理「使用者只打代號、其實是上櫃股票」設計的.TW猜錯
  // 自動改猜.TWO 備援邏輯（見 app.py api_instrument() 說明）永遠不會被觸發
  // ——單純輸入代號查一檔上櫃股票（例如 6488 環球晶），會被誤判成「查無
  // 資料」，即使該股票的資料其實存在、也正確。修正：前端不再自己猜後綴，
  // 原始輸入（只 trim 不加「.TW」）直接交給後端做完整的上市/上櫃自動判斷。
  let ticker=raw;
  const el=document.getElementById('inst-result'),was=instShown();el.dataset.code='';
  /* ★ 2026-12-02：輸入的是名稱（例：安泰銀、台積電）而不是代號時，先用搜尋換成代號，不再直接拿名稱去查而「查無資料」 */
  const _codeLike=/^[0-9A-Za-z]{4,6}(\.TWO?)?$/i.test(raw);
  if(!_codeLike){
    el.innerHTML='<div class="empty ld"><i class="spin"></i>正在找「'+esc2(raw)+'」…</div>';
    const d=await _gsFetch(raw);const it=(d&&d.items)||[];
    if(my!==_instSeq)return;
    if(!d){el.innerHTML='<div class="empty">搜尋暫時沒有回應，請稍後再試，或直接輸入股票代號（例：2849）</div>';return;}
    if(!it.length){el.innerHTML='<div class="empty">找不到「'+esc2(raw)+'」。請輸入代號（例：2849）或名稱的一部分（例：安泰）</div>';return;}
    ticker=it[0].code;const inp=document.getElementById('inst-ticker');if(inp)inp.value=ticker;
    try{is9Remember(String(ticker).toUpperCase());}catch(e){}
  }
  /* 12/21 外部審查 E13：整區只有一行「查詢中」→ 加上代號價格列、K 線、分頁三段骨架，讓使用者知道版面會長怎樣 */
  el.innerHTML='<div class="empty ld" role="status"><i class="spin"></i>查詢中…<small id="ld-hint"></small></div><div class="skel-wrap inst-skel" aria-hidden="true"><i class="skel"></i><i class="skel s2"></i></div><div class="skel-wrap inst-skel" aria-hidden="true" style="min-height:220px"><i class="skel"></i><i class="skel s2"></i><i class="skel"></i></div><div class="skel-wrap inst-skel" aria-hidden="true"><i class="skel s2"></i></div>';
  setTimeout(()=>{const h=document.getElementById('ld-hint');if(h)h.textContent='首次查詢這檔股票需要下載歷史 K 線，約 10–30 秒，之後會很快。';},5000);
  try{
    /* 剛看過的直接用；停在同一檔按重新讀取一定重抓。走勢圖同時先抓，不必等這一份畫完 */
    const url='/api/instruments/'+encodeURIComponent(ticker),cd=ticker.split('.')[0].toUpperCase();if(cd===was){_rsC.delete(url);_rsC.delete('/api/timeline/'+cd);}
    let d=rsHave(url);if(!d){if(_codeLike)stPre(cd);d=await rsJson(url);}
    /* ★ 2026-12-20 載入效能：後端最多等約 8 秒，外部來源慢時回 pending（背景繼續組裝）；自動再查最多 3 次（間隔 4 秒），
       仍無法讀取才顯示可重試的訊息（不顯示空白或假值） */
    for(let k=0;k<3&&d&&d.pending&&my===_instSeq;k++){
      const h=document.getElementById('ld-hint');if(h)h.textContent='外部資料來源回應較慢，背景繼續讀取中，稍後自動再試（第 '+(k+1)+' 次）…';
      await new Promise(r=>setTimeout(r,4000));
      if(my!==_instSeq)return;
      d=await rsJson('/api/instruments/'+encodeURIComponent(ticker));
    }
    if(my!==_instSeq)return;            /* 使用者已改查別檔 */
    if(d.error){el.innerHTML=d.pending||d.load_failed||d._srv?failBox('這檔股票暫時無法讀取',esc2(d.error),'fetchInstrument()'):`<div class="empty">${esc2(d.error)}</div>`;return;}
    if(!d.stale&&!d.pending)rsKeep(url,d);
    renderInstrument(d);
    instSetHash(d.code);
    mountStockAIReport(d.code);
  }catch(e){console.error(e);if(my===_instSeq)el.innerHTML=failBox('這檔股票暫時無法讀取','連線或伺服器這次沒有回應，不代表沒有這檔資料。','fetchInstrument()');}
}
// ★ 2026-10-16：個股 AI 財報／基本面整理
function _rpNarrHtml(text){
  const esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  // 把【小標】轉成區段標題、其餘為段落；開頭在第一個小標之前的段落當「導言」強調顯示。
  let ledeDone=false,seenH=false;
  const para=t=>{const c=(!seenH&&!ledeDone)?' class="rp-lead"':'';if(!seenH&&!ledeDone)ledeDone=true;return `<p${c}>${esc(t)}</p>`;};
  return (text||'').split('\n').filter(x=>x.trim()).map(line=>{
    const m=line.match(/^【(.+?)】(.*)$/);
    if(m){seenH=true;ledeDone=true;return `<div class="rp-h">${esc(m[1])}</div>`+(m[2].trim()?`<p>${esc(m[2].trim())}</p>`:'');}
    return para(line);
  }).join('');
}
function mountStockAIReport(code){
  const el=document.getElementById('inst-result');if(!el||!code)return;
  const wrap=document.createElement('div');wrap.className='panel card';wrap.style.marginTop='14px';
  wrap.innerHTML=`<div class="panel-head"><div class="bar" style="background:#4d9eff"></div><span class="panel-title">AI 財報整理（基本面深度解讀）</span>
    <button class="btn" id="inst-ai-btn" style="margin-left:auto" onclick="loadStockReport('${jsA(code)}',true)">產生 AI 財報整理</button></div>
    <div class="panel-body" id="inst-ai-body" data-code="${v5E(String(code))}"><div class="empty">尚未產生。點右上『產生 AI 財報整理』，由 AI 根據本頁的月營收、獲利、估值與公告做整合分析。</div></div>`;
  (document.getElementById('v5-ai')||el).appendChild(wrap);
  loadStockReport(code,false);
}
async function loadStockReport(code,build){
  const body=document.getElementById('inst-ai-body'),btn=document.getElementById('inst-ai-btn');
  if(!body)return;
  if(build){body.innerHTML='<div class="empty ld"><i class="spin"></i>AI 整理中，通常 30 秒到 2 分鐘…</div>';if(btn)btn.disabled=true;}
  let d;try{d=await fetch('/api/stock_report/'+encodeURIComponent(code)+(build?'?build=1':''),{cache:'no-store',headers:build?{'X-TS':'1'}:{}}).then(r=>r.json());}
  catch(e){if(build&&body.isConnected&&body.dataset.code===String(code))body.innerHTML='<div class="empty">產生失敗，請稍後再試</div>';if(btn)btn.disabled=false;return;}
  if(!body.isConnected||body.dataset.code!==String(code))return;   /* ★ 2026-12-03：已改看別檔，不把 A 的報告寫進 B 的頁面 */
  if(btn)btn.disabled=false;
  /* ★ 2026-12-03：後端上限／忙碌訊息在 error 欄位（原本只讀 msg，使用者只看到「產生失敗」） */
  if(!d||!d.ok||!d.report){if(build)body.innerHTML='<div class="empty">'+esc2((d&&(d.error||d.msg))||'產生失敗')+'</div>';return;}
  const r=d.report,esc=x=>escH(x==null?'':x);  /* 2026-11-28 資安稽核：完整 HTML 實體轉義 */
  const badge=r.narrative_source==='ai'?`<span class="rp-badge rp-ai">AI 分析${r.model?'（'+esc(r.model)+'）':''}</span>`:'<span class="rp-badge rp-rule">規則式摘要（AI 這次沒有產生，可按「重新產生」再試）</span>';
  const miss=(r.missing&&r.missing.length)?`<div class="note-box" style="margin:8px 0">本次無法取得（已標示、未編造）：${r.missing.map(esc).join('、')}</div>`:'';
  body.innerHTML=`<div style="font-size:11.5px;color:var(--t3);margin-bottom:8px">產生時間 ${esc(r.generated_at)}（台北）　${badge}</div>
    <div class="rp-narr">${_rpNarrHtml(r.narrative)}</div>${miss}
    ${r.narrative_source==='ai'?'':`<div style="margin-top:8px"><button class="btn" onclick="loadStockReport('${jsA(code)}',true)">重新產生</button></div>`}`;   /* 12/17：AI 版當天快取，不顯示無作用的重新產生 */
  if(btn){btn.textContent=r.narrative_source==='ai'?'今日已產生':'重新產生';btn.disabled=r.narrative_source==='ai';}
}
/*lazy:end*/
