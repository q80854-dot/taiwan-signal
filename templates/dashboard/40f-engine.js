/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-26 資料引擎（只記錄）40f：每份官方資料有沒有到齊、官方事後改了什麼、資料庫盤點、掃描耗時分析。只給站主。
const _ENG_ST={complete:['齊全','ok'],gaps:['有缺漏','warn'],partial:['不完整','fail'],provisional:['待隔天複查','empty'],collecting:['還在申報期','empty'],
  unverified:['還無法判定','unknown'],not_published:['官方還沒公布','empty'],error:['抓取失敗','fail']};
const _engN=v=>v==null?'—':Number(v).toLocaleString();
function _engRow(d){const l=d.last;
  if(!l)return `<li class="eng-row"><div class="eng-line"><span class="crw-st" data-st="none">還沒有紀錄</span><b>${escH(d.name)}</b></div></li>`;
  const st=_ENG_ST[l.status]||[l.status,'unknown'],ex=Object.entries(l.explained||{});
  const cnt=l.n_rows==null?'—':l.n_expected!=null?`${_engN(l.n_rows)} 筆，應有 ${_engN(l.n_expected)}，缺 ${_engN(l.n_missing)}`:`${_engN(l.n_rows)} 筆`;
  const body=[(l.missing||[]).length?`<p><b>說不出原因的缺漏：</b>${l.missing.map(escH).join('、')}${l.n_missing>l.missing.length?` 等 ${_engN(l.n_missing)} 項`:''}</p>`:'',
    ex.length?`<p><b>有官方原因：</b>${ex.map(([k,n])=>`${escH(k)} ${_engN(n)} 項`).join('、')}</p>`:'',
    (l.notes||[]).length?`<p>${l.notes.map(escH).join('；')}</p>`:'',l.raw_skipped?`<p><b>原始檔沒有保存：</b>${escH(l.raw_skipped)}</p>`:'',
    l.last_miss?`<p><b>最近一次沒拿到：</b>${escH(l.last_miss)}</p>`:'',
    `<p>最後檢查 ${escH(String(l.checked_at||'—').slice(5,16).replace('T',' '))}；官方版本 ${_engN(l.versions)} 個；${l.settled?'隔天複查相同，視為定案':'還沒通過隔天複查'}。</p>`].join('');
  const hist=(d.recent||[]).map(r=>{const s=_ENG_ST[r.status]||[r.status,'unknown'];return `<i class="crw-dot" data-st="${{warn:'late',unknown:'none'}[s[1]]||s[1]}" title="${escH(r.date)} ${escH(s[0])}"></i>`;}).join('');
  return `<li class="eng-row"><details><summary><span class="eng-line"><span class="crw-st" data-st="${st[1]}">${escH(st[0])}</span><b>${escH(d.name)}</b></span>`
    +`<span class="eng-sub"><span>${escH(l.date)}　${cnt}</span><span class="eng-hist" role="img" aria-label="近 ${(d.recent||[]).length} 個資料日的狀態">${hist}</span></span></summary><div class="eng-more">${body}</div></details></li>`;}
function _engAudit(a){if(!a)return '<p class="crw-none">還沒開始。每天 00:11～05:41 分段執行，只讀不改資料。</p>';
  const k=(lab,val,sub)=>`<div class="crw-qk"><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const b=a.bars||{},c=a.close||{},i=a.inst,rl=Object.entries(b.rules||{}).filter(x=>x[1]).map(([n,v])=>`${escH(n)} ${_engN(v)}`).join('、');
  const rv=(a.revenue||[]).map(r=>r.error?`<li>${escH(r.period)}：${escH(r.error)}</li>`:`<li>${escH(r.period)}：官方 ${_engN(r.official)} 筆，資料庫缺 ${_engN(r.missing)}、多 ${_engN(r.extra)}、數字不同 ${_engN(r.changed)}</li>`).join('');
  return `<p class="crw-help">${a.done?'全部完成。':'分段執行中，沒跑到的顯示「—」。'}只列出差異，沒有修改任何資料。</p><div class="crw-qk-row">`
    +k('不合理的日 K',b.error?'讀取失敗':_engN(b.distinct_bad),`共 ${_engN(b.total)} 根、${_engN(b.tickers)} 檔${rl?'；'+rl:''}`)
    +k('非交易日的日 K',b.error?'讀取失敗':_engN(b.non_trading_rows),'依官方休市表判斷')
    +k('缺少的日 K',c.error?'讀取失敗':_engN(c.missing_total),`近 ${_engN(c.days)} 個交易日，官方有成交、系統卻沒有`)
    +k('三大法人有差異',i?`${_engN(i.days_affected)} 天`:'—',i?`已比對 ${_engN(i.compared)} 天：缺 ${_engN(i.missing)}、差超過 1 張 ${_engN(i.real)}、只差 1 張 ${_engN(i.near)}、多 ${_engN(i.extra)}${i.failed?`；${_engN(i.failed)} 天沒比到`:''}${i.stopped?'；官方拒絕，已停手，下次再接著跑':''}`:'還沒跑到')
    +'</div><p><button type="button" class="btn" onclick="engBarDetail(this)">看異常日 K 明細</button></p><div id="eng-bd" aria-live="polite"></div>'+(i&&i.scope?`<p class="crw-help">有差異的股票與日期，對到影子紀錄 ${_engN(i.scope.shadow_rows)} 筆（已結案 ${_engN(i.scope.shadow_closed)}）、正式訊號 ${_engN(i.scope.signals)} 筆。</p>`:'')
    +(i&&i.near?'<p class="crw-help">只差 1 張多半是換算方式不同：10/08 以前把股換算成張時直接捨去小數，之後改為四捨五入。</p>':'')
    +(i&&(i.top||[]).length?`<p class="crw-help">差異最大項目日子：${i.top.map(x=>`${escH(x.date)}（缺 ${_engN(x.missing)}、不同 ${_engN(x.real)}）`).join('、')}</p>`:'')
    +(rv?`<h4 class="crw-h4">月營收</h4><ul class="eng-ul">${rv}</ul>`:'');}
const _ENG_OFF={same_prev:'和前一個交易日相同',same_next:'和後一個交易日相同',flat:'沒有成交量',other:'數字和前後交易日都不同'};
function _engBarDetail(d){const wd='一二三四五六日',ks=o=>Object.entries(_ENG_OFF).filter(([k])=>(o||{})[k]).map(([k,n])=>`${n} ${_engN(o[k])}`).join('、');
  return `<h4 class="crw-h4">價格或成交量不合理（${_engN(d.bad.length)}${d.bad_more?' 根以上':' 根'}）</h4>`
    +(d.bad.length?'<ul class="eng-ul">'+d.bad.map(x=>`<li><b>${escH(x.code)}　${escH(x.date)}</b>：${x.why.map(escH).join('、')}（開 ${_engN(x.v[0])}、高 ${_engN(x.v[1])}、低 ${_engN(x.v[2])}、收 ${_engN(x.v[3])}、量 ${_engN(x.v[4])}；${escH(x.source)}）</li>`).join('')+'</ul>':'<p class="crw-none">沒有。</p>')
    +`<h4 class="crw-h4">落在非交易日（${_engN(d.off_days)} 天、${_engN(d.off_total)} 根）</h4>`
    +(d.off.length?`<p class="crw-help">合計：${ks(d.kinds)}。同一天有很多檔「數字和前後交易日都不同」時，可能那天其實有開盤，是休市表要改，不是 K 棒錯。</p><ul class="eng-ul">`
      +d.off.map(x=>`<li><b>${escH(x.date)}（${wd[x.weekday]||''}）　${_engN(x.n)} 檔</b>：${ks(x.kinds)}；來源 ${x.sources.map(([s,n])=>`${escH(s)} ${_engN(n)}`).join('、')}${x.examples.length?`；例如 ${x.examples.map(escH).join('、')}`:''}</li>`).join('')+'</ul>':'<p class="crw-none">沒有。</p>')
    +(d.calendar_unknown_days?`<p class="crw-help">另有 ${_engN(d.calendar_unknown_days)} 天沒有休市表可以判斷。</p>`:'')
    +`<p class="crw-help">查詢時間 ${escH(String(d.at||'—').slice(5,16).replace('T',' '))}。只列出來，沒有修改任何資料。</p>`;}
async function engBarDetail(b){const el=document.getElementById('eng-bd');if(!el||b.disabled)return;b.disabled=true;el.innerHTML='<p class="crw-none">查詢中，約需數秒…</p>';
  try{const r=await fetch('/api/admin/engine/bars',{cache:'no-store',signal:AbortSignal.timeout(70000)}),d=await r.json().catch(()=>({}));
    el.innerHTML=r.ok&&!d.error?_engBarDetail(d):`<p class="crw-none">${escH(d.error||'明細暫時查不到，請稍後再試')}</p>`;
  }catch(e){el.innerHTML='<p class="crw-none">明細暫時查不到（網路或伺服器忙），請稍後再試。</p>';}finally{b.disabled=false;}}
function _engBars(w){if(!w||w.error)return '<p class="crw-none">紀錄暫時無法讀取。</p>';
  if(!w.total)return '<p class="crw-none">開始記錄後，還沒有寫入過不合理的 K 棒。</p>';
  return `<p class="crw-help">近 30 天 ${_engN(w.total)} 根，來源：${(w.by_source||[]).map(([s,n])=>`${escH(s)} ${_engN(n)}`).join('、')}。只記錄，資料照常寫入、沒有修改。</p><ul class="eng-ul">`
    +(w.items||[]).map(x=>`<li><b>${escH(x.code)}　${escH(x.date)}</b>：${(x.why||[]).map(escH).join('、')}（開 ${_engN(x.v[0])}、高 ${_engN(x.v[1])}、低 ${_engN(x.v[2])}、收 ${_engN(x.v[3])}、量 ${_engN(x.v[4])}；${escH(x.source)}）</li>`).join('')+'</ul>';}
function _engChanges(cs){if(!cs.length)return '<p class="crw-none">目前沒有記錄到官方事後更改。</p>';
  const kd={added:'新增',removed:'移除',changed:'修改'};
  return '<ul class="eng-ul">'+cs.map(c=>{const f=Object.entries(c.fields||{}),x=c.kind==='changed'?f.slice(0,3).map(([n,v])=>`${escH(n.replace(/^\d+ /,''))} 由 ${escH(String(v[0]??'—'))} 變為 ${escH(String(v[1]??'—'))}`).join('；')+(f.length>3?`；另 ${f.length-3} 欄`:''):'';
    return `<li><b>${escH(c.date)}　${escH(c.name)}　${escH(c.item)}</b>：${escH(kd[c.kind]||c.kind)}${x?'，'+x:''}</li>`;}).join('')+'</ul>';}
function _engProfile(p,on){if(!p)return `<p class="crw-none">${on?'下一次掃描時開始量，掃描後才有數字。':'沒有啟用。'}</p>`;
  return `<p class="crw-help">最近一次 ${escH(p.at||'—')}：掃描 ${escH(String(p.wall_sec))} 秒，其中運算 ${escH(String(p.cpu_sec))} 秒，其餘是等待（網路、資料庫、排隊）。</p>`
    +`<ul class="eng-ul">${p.threads.map(t=>`<li>${escH(t.name)}：運算 ${escH(String(t.cpu_sec))} 秒</li>`).join('')}</ul>`
    +(p.top.length?`<h4 class="crw-h4">停留時間最長的頁面</h4><ul class="eng-ul">${p.top.map(t=>`<li>${escH(t.where)}（${escH(t.thread)}）：${escH(String(t.thread_sec))} 秒</li>`).join('')}</ul>`:'');}
/* 較早的更新紀錄：點開才讀（內容是本站自己寫的固定檔案） */
async function siteLogOlder(d){const b=d.querySelector('.lg-old');if(!d.open||!b||d.dataset.ok)return;
  try{const r=await fetch('/api/admin/site-log'),j=await r.json();if(!r.ok||!j.html)throw 0;b.innerHTML=j.html;d.dataset.ok='1';}
  catch(e){b.innerHTML='<p>目前無法讀取，收起來再點開會重試。</p>';}}
/* 官方價格自己算的漲跌，對照資料庫的還原日 K（12/29，只記錄） */
function _engAdj(w){if(!w||w.error)return '<p class="crw-none">紀錄暫時無法讀取。</p>';const r=(w.runs||[])[0],pc=v=>v==null?'—':`${v>0?'+':''}${v}%`;if(!r)return '<p class="crw-none">還沒有比對過，下一個交易日早上會跑第一次。</p>';
  return `<p class="crw-help">${escH(String(r.at).slice(0,16).replace('T',' '))}，${_engN(r.tickers)} 檔，官方存檔上市 ${_engN((r.days||{}).TSE||0)} 天、上櫃 ${_engN((r.days||{}).OTC||0)} 天。每天的漲跌幅：相同 ${_engN(r.same)} 筆、除權息日不同 ${_engN(r.ex)} 筆、一般日不同 ${_engN(r.price)} 筆（共 ${_engN(r.bad_tickers)} 檔）、資料庫缺 ${_engN(r.missing)} 筆、無法判斷 ${_engN(r.unknown)} 筆。</p>`
    +((w.top||[]).length?`<h4 class="crw-h4">差異最大項目</h4><ul class="eng-ul">${w.top.slice(0,12).map(x=>`<li><b>${escH(x.date)}　${escH(x.ticker)}</b>（${x.kind==='ex'?'除權息日':'一般日'}）：官方 ${escH(pc(x.official))}，資料庫 ${escH(pc(x.stored))}</li>`).join('')}</ul>`:'');}
function _engImpact(v){if(!v||v.error)return '<p class="crw-none">紀錄暫時無法讀取。</p>';if(!v.at)return '<p class="crw-none">還沒有比對過，每天 07:27 比對一次。</p>';const h=v.hits||[];
  return `<p class="crw-help">官方更正某一檔的數字時，往後找同一檔、在更正之前就產生的正式訊號與影子紀錄。這些紀錄當時可能看過更正前的數字，不代表結果一定不同；只列出，不改歷史。回看天數為暫定值。更新到 ${escH(String(v.at).slice(0,16).replace('T',' '))}，累計看過 ${_engN(v.looked||0)} 筆更正${v.more?'，還有較舊的更正隔天接著看':''}。</p>`
    +(h.length?`<ul class="eng-ul">${h.map(x=>`<li><b>${escH(x.date)}　${escH(x.code)}</b>（${escH(x.name)}）：正式訊號 ${_engN(x.signals)} 筆、影子紀錄 ${_engN(x.shadow)} 筆</li>`).join('')}</ul>`:'<p class="crw-none">目前沒有對到任何紀錄。</p>');}
/* 資料成績單與掃描輸入（12/31，只記錄） */
function _engWeb(w){if(!w||w.error)return '<p class="crw-none">網站錯誤率暫時無法讀取。</p>';if(!w.n)return '<p class="crw-none">還沒有累積到請求。</p>';
  const k=(lab,val,sub)=>`<div class="crw-qk"><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`,d=(w.days||[])[0]||{};
  return `<div class="crw-qk-row q4">${k('網站錯誤率',w.pct==null?'—':w.pct.toFixed(3)+'%',`${_engN(w.n)} 次請求錯 ${_engN(w.err)} 次，目標 ${w.target_pct}% 以下`)}${k('判定',w.enough?(w.ok?'達標':'未達標'):'累積中',w.enough?'近 14 天':`滿 ${_engN(w.min_n)} 次請求才判定`)}`
    +`${k('自動再試後仍失敗',`${_engN(w.retry_err)} 次`,`瀏覽器再試過 ${_engN(w.retry)} 次`)}${k('回應時間',d.p95_ms==null?'—':`${_engN(d.p95_ms)} 毫秒`,`${escH(String(d.date||'').slice(5).replace('-','/'))} 95% 的請求在這之內`)}</div>`
    +((w.top||[]).length?`<ul class="eng-ul">${w.top.map(([n,c])=>`<li><b>${escH(n.replace('|','　'))}</b>：${_engN(c)} 次</li>`).join('')}</ul>`:'<p class="crw-help">近 14 天沒有伺服器錯誤。</p>')
    +'<p class="crw-help">不含健康檢查。網站重啟瞬間由平台回的 502 不會經過程式，這裡算不到。</p>';}
const _engP=v=>v==null?'—':`${v.toFixed(2)}%`,_ENG_IN={quote:'日行情',revenue:'月營收',value:'估值',exdiv:'除權息預告'};
function _engScore(s){if(!s||s.error)return '<p class="crw-none">成績單暫時無法讀取。</p>';const ds=s.days||[];if(!ds.length)return '<p class="crw-none">還沒有可以統計的資料日。</p>';
  const k=(lab,val,sub)=>`<div class="crw-qk"><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  return `<div class="crw-qk-row q4">${k('資料到齊率',_engP(s.complete_pct),`${_engN(s.n_days)} 個資料日合計，目標 ${s.target_pct}%`)}${k('達標天數',`${_engN(s.days_ok)}／${_engN(s.n_days)}`,`看滿 ${_engN(s.need_days)} 個資料日才下結論`)}`
    +`${k('項目取得率',_engP(s.items_pct),s.items?`${_engN(s.items)} 項次中拿到 ${_engN(s.items_ok)}`:'還沒有紀錄')}${k('收盤和官方不符',s.compared?`${_engN(s.diff)} 檔`:'—',s.compared?`核對 ${_engN(s.compared)} 檔次，除權息與還原價另計`:'還沒有核對紀錄')}</div>`
    +`<div class="crw-xs"><table class="eng-sc"><thead><tr><th>資料日</th><th>到齊</th><th>缺</th><th>沒拿齊</th><th>收盤不符</th><th>官方更正</th><th>請求成功</th><th>掃描輸入偏少</th></tr></thead><tbody>`
    +ds.map(d=>`<tr><th scope="row">${escH(d.date.slice(5).replace('-','/'))}</th><td>${_engP(d.complete_pct)}</td><td>${_engN(d.expected?d.missing:null)}</td><td>${_engN(d.sets_bad)} 份</td><td>${_engN(d.diff)}</td><td>${_engN(d.changed)}</td><td>${d.req?_engP(Math.floor(d.req_ok*10000/d.req)/100):'—'}</td><td>${d.scans?`${_engN(d.scans_short)}／${_engN(d.scans)} 場`:'—'}</td></tr>`).join('')
    +`</tbody></table></div><p class="crw-help">到齊只算有官方應有清單的資料，有官方原因的不算缺。請求成功＝拿到可讀的內容，重試會重複計算。「—」是當天沒有紀錄。${(s.failed||[]).length?`這次未取得：${s.failed.map(escH).join('、')}。`:''}</p>`;}
/* 1/1 資料正確率：網站存的數字和官方隔天再抓的原始檔逐檔比 */
function _engAcc(a){if(!a)return '<p class="crw-none">還沒有核對過，每天 07:27 核對一次。</p>';if(a.error)return '<p class="crw-none">正確率暫時無法讀取。</p>';
  const k=(lab,val,sub)=>`<div class="crw-qk"><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`,it=a.items||[],bad=it.filter(x=>!x.skip&&(x.samples||[]).length);
  return `<div class="crw-qk-row q4">${k('正確率',_engP(a.pct),`和官方相同的數字，目標 ${a.target_pct}%`)}${k('和官方不同',a.n?`${_engN(a.bad)} 個`:'—',a.n?`比了 ${_engN(a.n)} 個數字`:'還沒有比對')}${k('有比成的資料',`${_engN(a.done)}／${_engN(a.all)}`,'沒有比成的不算通過')}${k('判定',a.n?(a.ok?'達標':'未達標'):'—','每一項各自都要達到目標')}</div>`
    +`<div class="crw-xs"><table class="eng-sc"><thead><tr><th>資料</th><th>資料日</th><th>正確率</th><th>比對</th><th>不同</th><th>缺</th></tr></thead><tbody>`
    +it.map(x=>`<tr><th scope="row">${escH(x.name)}</th><td>${escH(x.day||'—')}</td><td>${x.skip?escH(x.skip):_engP(x.pct)}</td><td>${x.skip?'—':_engN(x.n)}</td><td>${x.skip?'—':_engN(x.bad)}${x.fixed?`（已改正 ${_engN(x.fixed)} 檔）`:''}</td><td>${x.skip?'—':_engN(x.miss)}</td></tr>`).join('')
    +'</tbody></table></div>'+(bad.length?`<ul class="eng-ul">${bad.map(x=>`<li><b>${escH(x.name)}</b>：${x.samples.slice(0,5).map(escH).join('；')}</li>`).join('')}</ul>`:'')
    +'<p class="crw-help">缺：官方有、我們沒存的普通股檔數，不算進正確率。盤中報價沒有同一秒的官方檔可以對，不在這張表裡。</p>';}
function _engWorst(s){const d=((s||{}).days||[]).find(x=>(x.worst||[]).length);return d?`<p class="crw-help">${escH(d.date.slice(5).replace('-','/'))} 請求失敗最多的來源：${d.worst.map(w=>`${escH(w.source)} ${_engN(w.bad)}／${_engN(w.n)} 次`).join('、')}。失敗後會改用備援或稍後再問，不代表資料沒有拿到。</p>`:'';}
function _engInputs(v){if(!v||v.error)return '<p class="crw-none">紀錄暫時無法讀取。</p>';const r=(v.runs||[])[0];if(!r)return '<p class="crw-none">下一場掃描結束後開始記錄。</p>';
  return `<p class="crw-help">最近一場 ${escH(String(r.at).slice(5,16).replace('T',' '))}（${escH(r.slot)}）。${_engN(v.n_runs)} 場中有 ${_engN(v.short_runs)} 場偏少。只通知，沒有改動掃描名單。</p><ul class="eng-ul">`
    +(r.rows||[]).map(x=>`<li><b>${escH(x.m)}${escH(_ENG_IN[x.k]||x.k)}</b>：${_engN(x.n)} ${x.k==='exdiv'?'筆':'檔'}${x.base==null?'，第一次記錄':x.k==='exdiv'?`，還沒到期卻消失 ${_engN(x.lost)} 筆`:`，平常 ${_engN(x.base)} 檔`}${x.short?'（偏少）':''}</li>`).join('')+'</ul>';}
/* 1/1 當時看得到什麼：只查存下來的官方版本，沒有就說沒有 */
function _engAsofForm(ds){return `<form class="eng-asof" onsubmit="event.preventDefault();engAsof(this)"><label>資料<select name="ds">${ds.map(x=>`<option value="${escH(x.key)}">${escH(x.name)}</option>`).join('')}</select></label><label>資料日<input name="day" placeholder="20261230，月營收填 202611" inputmode="numeric" autocomplete="off" required></label><label>那時的時間（台北）<input name="at" type="datetime-local" required></label><label>代號（可不填）<input name="code" autocomplete="off" maxlength="12"></label><button class="btn sm" type="submit">查詢</button></form><div id="eng-asof" role="status"></div>`;}
function _engAsof(d){
  if(d.state==='none')return `<p class="crw-none">${escH(d.name)} ${escH(d.day)} 沒有存檔紀錄。</p>`;
  if(d.state==='not_yet')return `<p class="crw-none">${escH(d.at)} 時還沒有取得這份資料，第一次取得是 ${escH(d.first)}。</p>`;
  const T=d.then,N=d.now,cd=d.code,f=n=>String(n).replace(/^\d+ /,'');
  let h=`<p class="crw-help">${escH(d.name)}，資料日 ${escH(d.day)}。那時手上的版本在 ${escH(T.since)} 取得，共 ${_engN(T.n_rows)} 列，來源 ${escH(T.source)}。${d.same?'和目前的版本相同。':`官方後來改過，目前的版本在 ${escH(N.since)} 取得。`}</p>`;
  if(!cd)return h;
  if(!T.kept)return h+'<p class="crw-none">那個版本的原始檔沒有保存，無法列出數字。</p>';
  if(!T.row)return h+`<p class="crw-none">那個版本裡沒有 ${escH(cd)}${N.row?'，目前的版本才有':''}。</p>`;
  const ch=Object.fromEntries((d.changed||[]).map(x=>[x.field,x]));
  return h+`<div class="tblw" style="overflow-x:auto"><table class="tbl"><thead><tr><th>欄位</th><th>那時</th><th>現在</th></tr></thead><tbody>${Object.entries({...Object.fromEntries((d.changed||[]).map(x=>[x.field,x.then])),...T.row}).map(([k,v])=>`<tr><td>${escH(f(k))}</td><td>${escH(String(v??'—'))}</td><td>${N.row?(ch[k]?`<b>${escH(String(ch[k].now??'—'))}</b>`:'相同'):N.kept?'已移除':'—'}</td></tr>`).join('')}</tbody></table></div>`;}
async function engAsof(fm){const el=document.getElementById('eng-asof'),b=fm.querySelector('button');if(!el||b.disabled)return;b.disabled=true;el.innerHTML='<p class="crw-none">查詢中…</p>';
  const q=new URLSearchParams(new FormData(fm));q.set('day',String(q.get('day')||'').trim().replace(/^(\d{4})(\d\d)(\d\d)?$/,(m,y,a,b)=>y+'-'+a+(b?'-'+b:'')));      /* 手機數字鍵盤沒有連字號 */
  try{const r=await fetch('/api/admin/engine/asof?'+q,{cache:'no-store'}),d=await r.json().catch(()=>({}));
    el.innerHTML=r.ok&&!d.error?_engAsof(d):`<p class="crw-none">${escH(d.error||'紀錄暫時查不到，請稍後再試')}</p>`;
  }catch(e){el.innerHTML='<p class="crw-none">紀錄暫時查不到（網路或伺服器忙），請稍後再試。</p>';}finally{b.disabled=false;}}
async function fetchEngine(){const el=document.getElementById('eng-body'),n=document.getElementById('eng-n');if(!el)return;
  try{const r=await fetch('/api/admin/engine',{cache:'no-store'});
    if(r.status===401||r.status===403){el.innerHTML='';if(n)n.textContent='';return;}
    const d=await r.json().catch(()=>({}));
    if(!r.ok||d.error){el.innerHTML='<p class="crw-none">資料引擎紀錄暫時無法讀取，請稍後按「重新整理」。</p>';return;}
    if(!d.enabled&&!d.profile_enabled){if(n)n.textContent='未啟用';el.innerHTML='<p class="crw-none">還沒啟用。啟用後會從下一個排程時段開始記錄。</p>';return;}
    const ds=d.datasets||[],bad=ds.filter(x=>x.last&&['gaps','partial','error'].includes(x.last.status)).length,rec=ds.filter(x=>x.last).length;
    if(n)n.textContent=rec?`${ds.length} 份資料，${bad?bad+' 份要看':'目前沒有要看的'}`:'等第一次記錄';
    el.innerHTML=`<h4 class="crw-h4">網站錯誤率與速度</h4>${_engWeb(d.web)}<h4 class="crw-h4">資料成績單</h4>${_engScore(d.score)}${_engWorst(d.score)}<h4 class="crw-h4">資料正確率</h4>${_engAcc(d.accuracy)}<details class="crw-more"><summary>掃描用的資料有沒有偏少</summary>${_engInputs(d.inputs)}</details><h4 class="crw-h4">每份資料</h4><ul class="eng-list">${ds.map(_engRow).join('')}</ul><p class="crw-help">原始檔用了 ${escH(String(d.raw_mb))} MB（上限 ${escH(String(d.raw_max_mb))} MB，到上限就停止新增，不刪舊檔）${d.raw_full_in!=null?`，照最近 14 天的用量約 ${_engN(d.raw_full_in)} 天後會滿`:''}。</p>`
      +`<details class="crw-more"><summary>資料庫盤點</summary>${_engAudit(d.audit)}</details>`
      +`<details class="crw-more"><summary>寫入時發現的不合理 K 棒${d.bar_watch&&d.bar_watch.total?`（${_engN(d.bar_watch.total)} 根）`:''}</summary>${_engBars(d.bar_watch)}</details>`
      +`<details class="crw-more"><summary>還原日 K 和官方對照</summary>${_engAdj(d.adj_compare)}</details>`
      +`<details class="crw-more"><summary>官方事後更改（最近 ${(d.changes||[]).length} 筆）</summary>${_engChanges(d.changes||[])}</details>`
      +`<details class="crw-more"><summary>當時看得到什麼</summary>${_engAsofForm(ds)}</details>`
      +`<details class="crw-more"><summary>官方更正對到的訊號</summary>${_engImpact(d.impact)}</details>`
      +`<details class="crw-more"><summary>掃描耗時分析</summary>${_engProfile(d.profile,d.profile_enabled)}</details>`;
  }catch(e){el.innerHTML='<p class="crw-none">資料引擎紀錄暫時無法讀取（網路或伺服器忙），請稍後按「重新整理」。</p>';}
  finally{if(typeof dgFoldInit==='function')dgFoldInit();}}
/*owner-only:end*/
