/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-27 資安風控「自我檢查與學習」（站主）：資料在 /api/admin/security 的 learn。只觀察與提醒；阻擋開關在 40n。
// 缺的一律「—」；查不到與沒有問題分開寫，不可把查不到顯示成 0。
const _SL_ST={ok:['on','正常'],fail:['off','沒通過'],warn:['off','要留意'],unk:['unverified','無法確認']};
function _slDay(t){return t?_secT(t).split(' ')[0]:'—';}
function slRender(L){
  const box=document.getElementById('sec-lr');if(!box)return;
  if(!L){box.innerHTML='<p class="sec-none">自我檢查與學習暫時無法讀取。</p>';return;}
  const was={};box.querySelectorAll('details[data-k]').forEach(x=>{was[x.dataset.k]=x.open;});
  const hd=document.getElementById('sl-hdr'),keep=hd?hd.innerHTML:'';
  const c=L.check,v=L.vuln,w=L.watch,W=L.weekly;
  const k=(lab,val,sub,lv)=>`<div class="sec-lk"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const dt=(key,name,sub,body)=>`<details class="sec-dt" data-k="${key}"${was[key]?' open':''}><summary>${name}<span>${sub}</span></summary><div>${body}</div></details>`;
  const I=(c&&c.items)||[],ok=I.filter(x=>x.s==='ok').length,bad=I.filter(x=>x.s==='fail').length;
  const t=(w&&w.today)||null,u=(w&&w.usual)||null,off=w&&w.on===false;
  let h='<div class="sec-lks sec-lks4">'
    +k('自我檢查',I.length?`${ok}／${I.length} 項正常`:'—',!c?'無法讀取':I.length?`${escH(_secT(c.at))} 檢查${bad?`，${bad} 項沒通過`:''}`:'還沒有檢查過，每天清晨會自動跑',bad?'alert':'')
    +k('套件弱點',v&&v.ok_at?`${escH(String(v.total))} 個待處理`:'—',!v?'無法讀取':v.ok?`已比對 ${escH(String(v.n))} 個項目${v.part&&v.part.length?'，部分清單無法讀取':''}`:v.ok_at?`今天沒查到，這是 ${escH(_slDay(v.ok_at))} 的結果`:'還沒有比對過',v&&v.items.some(x=>x.late)?'alert':v&&v.total?'warn':'')
    +k('可疑來源',t?`${escH(String(t.notice+t.high))} 筆`:'—',off?'觀察已關閉（SEC_AUTO=off）':t?`近 24 小時，其中「高」${escH(String(t.high))} 筆；${w.block?'「高」會暫時擋下':'只記錄，沒有封鎖'}`:'無法讀取',t&&t.high?'warn':'')
    +k('平常值',u?`${escH(String(u.slots))}／48 個時段`:'—',off?'觀察已關閉':u?(u.slots<48?'學習中：每個時段要累積 10 天':'每個時段都已學會'):'無法讀取','')
    +'</div>';
  h+=dt('chk','檢查明細',I.length?`${I.length} 項`:'—',
    (I.length?'<div class="sec-tw"><table><thead><tr><th>項目</th><th>結果</th></tr></thead><tbody>'
      +I.map(x=>{const s=_SL_ST[x.s]||_SL_ST.unk;return `<tr><td>${escH(x.name)}<small>${escH(x.d)}</small></td><td><span class="sec-st" data-s="${s[0]}">${s[1]}</span></td></tr>`;}).join('')
      +'</tbody></table></div>':'<p class="sec-none">還沒有檢查結果。</p>')
    +'<div class="sec-ctl" style="margin-top:10px"><button type="button" class="sec-btn" data-sl="check">現在檢查一次</button></div>');
  const V=(v&&v.items)||[];
  h+=dt('vul','套件弱點',v&&v.ok_at?`${escH(String(v.total))} 個`:'—',
    (V.length?'<ul class="sec-vl">'+V.map(x=>`<li><span>${escH(x.pkg)} ${escH(x.ver)}<small>${escH(x.scope_zh)}，${escH(x.sev_zh)}${x.kev===1?'，已有人實際利用':x.kev===2?'，利用情況未確認':''}${x.imported?'，執行中有用到':''}，${x.fixed_in?'升到 '+escH(x.fixed_in)+' 可修好':'目前沒有修好的版本'}</small>`
        +`<a href="${escH(safeU('https://osv.dev/vulnerability/'+encodeURIComponent(x.id)))}" target="_blank" rel="noopener noreferrer">${escH(x.id)}</a></span>`
        +`<span class="sec-lchip" data-lv="${x.late?'suspicious':'notice'}">${x.late?'已逾期':escH(_slDay(x.due))+' 前處理'}</span></li>`).join('')+'</ul>'
        +(v.total>V.length?`<p>另外還有 ${escH(String(v.total-V.length))} 個。</p>`:'')
      :`<p class="sec-none">${v&&v.ok?(v.part&&v.part.length?'已比對的部分沒有已知弱點。':'目前沒有已知弱點。'):v&&v.ok_at?'上次成功比對時沒有弱點；今天沒查到。':'還沒有比對結果。'}</p>`)
    +(v&&v.part&&v.part.length?`<p>本次無法讀取：${escH(v.part.join('、'))}。無法讀取的部分不會當成沒有弱點或已經修好。</p>`:'')
    +(v&&v.skip&&v.skip.length?`<p>看不出版本、沒有比對：${escH(v.skip.join('、'))}</p>`:'')
    +'<p>資料來源：OSV.dev 與美國 CISA「已被實際利用」清單。更新要開 PR、測試全過、你同意才上線。</p>');
  const E=(w&&w.events)||[],R=(u&&u.rows)||[];
  h+=dt('ev','可疑來源與平常值',off?'已關閉':w?`近 7 天 ${E.length>=12?'12 筆以上':E.length+' 筆'}`:'—',
    off?'<p class="sec-none">觀察已關閉。</p>':!w?'<p class="sec-none">無法讀取。</p>':
    (E.length?'<ul class="sec-vl">'+E.map(x=>`<li><span>${escH(x.rules.join('、')||'—')}<small>${escH(_secT(x.at))}，來源代號 ${escH(x.src||'已清除')}，${escH(String(x.points))} 分</small></span>`
        +(x.verdict==='fp'?'<span class="sec-lchip" data-lv="normal">已標誤報</span>':`<span class="sec-ctl"><span class="sec-lchip" data-lv="${x.lv==='high'?'suspicious':'notice'}">${escH(x.lv_name)}</span><button type="button" class="sec-btn" data-sl="fp" data-t="${escH(x.id)}">誤報</button></span>`)+'</li>').join('')+'</ul>'
      :'<p class="sec-none">近 7 天沒有可疑來源。</p>')
    +((w.advice||[]).map(x=>`<p>建議：${escH(x)}</p>`).join(''))
    +(R.length?`<div class="sec-tw" style="margin-top:10px"><table><thead><tr><th>${escH(u.hour.slice(5).replace('-','/'))} 點</th><th>實際</th><th>平常</th><th>提醒線</th></tr></thead><tbody>`
      +R.map(x=>`<tr><td>${escH(x.name)}${x.over?'<small>比平常多很多</small>':''}${x.all!=null&&x.all!==x.now?`<small>全部 ${_secN(x.all)} 次；同一來源最多計 600 次</small>`:''}</td><td>${_secN(x.now)}</td><td>${x.usual==null?'學習中':_secN(Math.round(x.usual))}</td><td>${_secN(x.limit)}</td></tr>`).join('')+'</tbody></table></div>':''));
  h+=dt('wk','資安週報',W==null?'無法讀取':W.length?`${W.length} 份`:'每週日上午',
    W==null?'<p class="sec-none">無法讀取。</p>':W.length?W.map(x=>`<ul class="sec-vl"><li><span><b>${escH(x.week.slice(5).replace('-','/'))}～${escH(x.to.slice(5).replace('-','/'))}　${escH(x.head)}</b>`
      +x.lines.map(l=>`<small>${escH(l[0])}：${escH(l[1])}</small>`).join('')+x.todo.map(l=>`<small>待處理：${escH(l)}</small>`).join('')+'</span></li></ul>').join('')
      :'<p class="sec-none">第一份會在下個週日上午 10:33 整理好，同時用 Telegram 給你。</p>');
  h+=dt('hdr','這次連線的標頭','診斷用',
    '<p>用來確認網站看到的是你真正的位址。只列名稱與遮掉後半段的位址，只反映你這一次連線，不保存。</p>'
    +'<div class="sec-ctl"><button type="button" class="sec-btn" data-sl="hdr">看這次連線</button></div><div id="sl-hdr" style="margin-top:10px"></div>');
  box.innerHTML=h;
  if(keep)document.getElementById('sl-hdr').innerHTML=keep;}
async function _slDo(b){
  const act=b.dataset.sl,msg=document.getElementById('sec-lr-msg'),lab=b.textContent;
  const say=(t,err)=>{if(msg){msg.textContent=t;if(err)msg.setAttribute('data-k','err');else msg.removeAttribute('data-k');}};
  b.disabled=true;b.textContent='處理中…';say('');
  try{
    const r=await (act==='hdr'?fetch('/api/admin/security/headers',{cache:'no-store'})
      :fetch('/api/admin/security/learn',{method:'POST',headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify({action:act,target:b.dataset.t||''})}));
    const j=await r.json().catch(()=>({}));
    if(r.status===401){_secClear();if(typeof adLock==='function')adLock('登入已逾時，請重新登入。');return;}
    if(!r.ok){say(j.error||'沒有完成，請稍後再試',true);return;}
    if(act==='hdr'){const o=document.getElementById('sl-hdr');
      if(o)o.innerHTML=`<p>網站認定的來源：${escH(j.used)}</p><p>經過的位址（由外到內）：${j.hops.length?j.hops.map(escH).join('、'):'沒有'}</p><p>標頭名稱：${escH(j.names.join('、'))}</p>`;}
    else{say(j.msg||'已完成');if(typeof toast==='function')toast(j.msg||'已完成');fetchSecurity(true);}
  }catch(e){say('連線不穩，請稍後再試。',true);}
  finally{b.disabled=false;b.textContent=lab;}}
document.addEventListener('click',e=>{const b=e.target.closest('#sec-lr [data-sl]');if(b&&!b.disabled)_slDo(b);});
/*owner-only:end*/
