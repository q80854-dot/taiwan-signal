/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-26 資料抓取監控 40d：資料品質與效率（正確率、完整度、錯誤原因、速度變化、無效抓取與節能建議、本站防爬）。
function _crwP(v){return v==null?'—':escH(String(v))+'%';}
function _crwQReasons(rs,total){if(!(rs||[]).length)return '<p class="crw-none">這段期間沒有失敗或無效抓取。</p>';
  return '<div class="crw-mini-wrap"><table class="crw-mini crw-qr"><thead><tr><th>原因</th><th class="crw-r">次數</th><th class="crw-r">占沒拿到的</th><th>可能原因</th><th>系統怎麼處理</th></tr></thead><tbody>'
    +rs.map(r=>`<tr><td><b>${escH(r.name)}</b></td><td class="crw-r">${escH(String(r.n))}</td><td class="crw-r">${_crwP(r.pct)}<span class="crw-qbar" aria-hidden="true"><i style="width:${Math.min(100,Number(r.pct)||0)}%"></i></span></td><td>${escH(r.why)}</td><td>${escH(r.action)}</td></tr>`).join('')
    +'</tbody></table></div>'+(total?`<p class="crw-help">沒拿到新資料的請求共 ${escH(String(total))} 次，依原因分開算。</p>`:'');}
// 12/26 抓取速度：每份資料×來源最近一天的耗時、和平常比、逾時次數；沒有紀錄顯示「—」
function _crwSpeedRow(name,r){const st=!r.n?_crwSt('none','還沒有紀錄'):r.slow?_crwSt('warn','變慢'):r.ok?_crwSt('ok','正常'):_crwSt('fail','沒有成功');
  const sub=r.n?[`平常 ${_crwMs(r.base)}`,`P90 ${_crwMs(r.p90)}`,`最慢 ${_crwMs(r.max)}`,`成功 ${r.ok}／${r.n} 次`,r.to?`逾時 ${r.to} 次`:'',r.day?String(r.day).slice(5).replace('-','/'):''].filter(Boolean).join('，'):'';
  return `<li><div class="crw-spd-n">${name==null?`<b>${escH(r.name)}</b>`:`<b>${escH(name)}</b><span>${escH(r.name)}</span>`}</div><strong>${r.p50==null?'—':escH(_crwMs(r.p50))}</strong>${st}${sub?`<small>${escH(sub)}</small>`:''}</li>`;}
function _crwSpeed(d){const el=document.getElementById('crw-speed'),n=document.getElementById('crw-s-n');if(!el)return;
  const rs=(d.items||[]).flatMap(i=>(i.speed||[]).map(r=>[i.name,r])),has=rs.filter(x=>x[1].n),slow=has.filter(x=>x[1].slow).length;
  if(n)n.textContent=has.length?`有紀錄 ${has.length}／${rs.length} 個來源，變慢 ${slow}`:'';
  if(!has.length){el.innerHTML='<p class="crw-none">還沒有紀錄；下一次抓取後就會出現。</p>';return;}
  has.sort((a,b)=>(b[1].slow-a[1].slow)||((b[1].p50??-1)-(a[1].p50??-1)));
  const no=rs.filter(x=>!x[1].n);
  el.innerHTML=`<ul class="crw-spd">${has.map(x=>_crwSpeedRow(x[0],x[1])).join('')}</ul>`
    +(no.length?`<details class="crw-help"><summary>還沒有紀錄的來源（${no.length}）</summary>${no.map(x=>escH(x[0]+'：'+x[1].name)).join('、')}。備援只有主來源失敗時才會用到。</details>`:'');}
/* 12/27 備援事後對帳：官方抓不到而改用 FinMind 的數字，事後和官方原始檔比；沒有官方檔就寫等待，不寫一致 */
const _CRW_FB={wait:'等官方檔',pass:'一致',fail:'不一致',no_official:'沒有官方檔可對'};
function _crwFb(f){
  if(!f||f.error)return '<p class="crw-none">對帳紀錄暫時無法讀取。</p>';
  const a=(f.items||[]).map(x=>`<li><time>${escH(_CRW_FB[x.status]||x.status)}</time><span><b>${escH(x.name)}</b> ${escH(x.date)}${x.text?'：'+escH(x.text):''}</span></li>`)
    .concat((f.bars||[]).map(x=>`<li><time>${x.diff?'不一致':x.same?'一致':'等官方檔'}</time><span><b>個股日 K</b> ${escH(x.date)}：用備援補的 ${escH(String(x.n))} 根，${escH(String(x.same))} 根一致、${escH(String(x.diff))} 根不同${x.wait?`、${escH(String(x.wait))} 根等官方檔`:''}${(x.bad||[]).length?'（'+x.bad.map(b=>escH(b.code)).join('、')+'）':''}</span></li>`));
  return a.length?`<ul class="crw-log">${a.join('')}</ul>`:'<p class="crw-none">近期沒有用到需要對帳的備援資料。</p>';}
function _crwQuality(d){const el=document.getElementById('crw-q'),n=document.getElementById('crw-q-n');if(!el)return;const q=d.quality;
  if(!q){el.innerHTML='<p class="crw-none">—</p>';return;}
  if(n)n.textContent=`近 ${q.days||14} 天，${q.attempts||0} 次請求`;
  const sp=q.speed_change_pct;
  const spTxt=sp==null?'—':(sp<0?'快了 '+escH(String(-sp))+'%':sp>0?'慢了 '+escH(String(sp))+'%':'持平');
  const k=(lab,val,sub,lv)=>`<div class="crw-qk"${lv?` data-lv="${lv}"`:''}><small>${lab}</small><b>${val}</b><span>${sub}</span></div>`;
  const lv=(v,good,warn)=>v==null?'':v>=good?'ok':v>=warn?'warn':'fail';
  const sg=d.site_guard||{};
  el.innerHTML='<div class="crw-qk-row">'
    +k('正確率',_crwP(q.accuracy_pct),q.checked_days?`有校驗的 ${q.checked_days} 天裡沒有失敗的比例；全部通過 ${_crwP(q.pass_pct)}，需人工確認 ${q.warn_days||0} 天、失敗 ${q.fail_days||0} 天`:'還沒有校驗紀錄，不推定正確',lv(q.accuracy_pct,99,95))
    +k('完整度',_crwP(q.complete_pct),q.complete_items?`${q.complete_items} 份資料的平均：開始記錄後的交易日裡有拿到資料的比例`:'還沒有紀錄',lv(q.complete_pct,98,90))
    +k('抓取成功率',_crwP(q.success_pct),`${q.ok||0}／${q.attempts||0} 次請求拿到資料`,'')
    +k('無效抓取',_crwP(q.wasted_pct),`${q.wasted||0} 次沒拿到新資料（越低越省資源、越不打擾對方網站）`,q.wasted_pct==null?'':q.wasted_pct<=20?'ok':q.wasted_pct<=40?'warn':'fail')
    +k('速度變化',spTxt,q.speed_items?`${q.speed_items} 份資料耗時中位數，後 7 天對前 7 天`:'紀錄不足 14 天，還不能比',sp==null?'':sp<=5?'ok':sp<=30?'warn':'fail')
    +k('跨來源一致',_crwP(q.cross_pct),q.cross_days?`比對過 ${q.cross_days} 天`:'還沒有可比對的第二來源','')
    +'</div>'
    +'<div class="crw-split crw-split-even crw-q-split"><div><h4 class="crw-h4">錯誤原因分析</h4>'+_crwQReasons(q.reasons,q.wasted)+'</div>'
    +'<div><h4 class="crw-h4">可減少的請求</h4>'
    +((q.save_tips||[]).length?'<ul class="crw-log">'+q.save_tips.map(t=>`<li><time>${_crwP(t.wasted_pct)} 無效抓取</time><span><b>${escH(t.name)}</b>：${escH(String(t.attempts))} 次請求，最多是「${escH(t.reason||'—')}」。${escH(t.action||'')}</span></li>`).join('')+'</ul>'
      :'<p class="crw-none">沒有無效抓取超過 30% 的資料（請求少於 10 次的不算）。</p>')
    +'<h4 class="crw-h4">資料缺漏最多</h4>'
    +((q.incomplete||[]).length?'<ul class="crw-log">'+q.incomplete.map(t=>`<li><time>${_crwP(t.complete_pct)}</time><span><b>${escH(t.name)}</b>：缺 ${escH(String(t.missing_days))} 個交易日</span></li>`).join('')+'</ul>'
      :'<p class="crw-none">開始記錄後的交易日都有拿到。</p>')
    +'<h4 class="crw-h4">備援事後對帳</h4>'+_crwFb(d.fallback)
    +'<h4 class="crw-h4">本站自己的防爬保護</h4>'
    +(sg.rate_limit?`<p class="crw-help">每個 IP 每分鐘最多 ${escH(String(sg.rate_limit))} 次、重查詢 ${escH(String(sg.heavy_limit))} 次，超過回 429；反覆被拒的來源暫時封鎖。這次啟動後：限流 ${escH(String(sg.limited||0))} 次、封鎖 ${escH(String(sg.banned||0))} 次、參數不合格 ${escH(String(sg.bad_param||0))} 次。</p>`:'<p class="crw-none">—</p>')
    +'</div></div>';}
function _crwAudDetail(i){const a=i.audience;if(!a)return '<p class="mut">還沒登記。</p>';
  return '<div class="crw-tw"><table class="crw-audt"><tbody>'+['visitor','member','owner'].map(w=>{const x=a[w]||{};const on=x.on===1||x.on===true?'1':x.on==='i'?'i':'0';
    return `<tr><td>${_CRW_WHO[w]}</td><td><span class="crw-aud"><span data-on="${on}">${on==='1'?'可見':on==='i'?'間接（只看得到結果）':'不可見'}</span></span></td><td>${escH(x.where||'—')}</td></tr>`;}).join('')
    +'</tbody></table></div>';}
// 12/26 使用範圍：A 可給會員、B 改管道後可給會員、C 只做站主研究（站主指示：沒有對外授權的來源只做研究與訓練、不轉傳、不做商業用途、要驗證）
function _crwLicOther(d){const el=document.getElementById('crw-lic-other');if(!el)return;const o=(d||{}).member_c_other||[];
  el.innerHTML=o.length?'<p class="crw-help">不在上表、會員也看得到的研究級內容（等你決定）：</p><ul class="crw-lic-list">'+o.map(t=>`<li>${escH(t)}</li>`).join('')+'</ul>':'';}
const _CRW_MC={primary:'會員現在看得到的內容，來自「只做站主研究」的來源',fallback:'主來源失敗時，會員會看到來自「只做站主研究」來源的內容',guarded:'已擋住'};
function _crwVerify(v){if(!v)return '';const r=v.result;let res;
  if(v.method==='none')res='目前沒有比對。';
  else if(v.method==='later')res='結果在下方「非官方來源審查」。';
  else if(!r)res='還沒有比對紀錄。';
  else if(v.method==='scan')res=`最近一場掃描（${escH(String(r.at||'—'))}）核對 ${escH(String(r.checked))} 檔，${r.diff?`${escH(String(r.diff))} 檔差超過 0.3%，已改用官方收盤價`:'沒有差超過 0.3% 的'}。`
    +((r.samples||[]).length?'例：'+r.samples.map(x=>`${escH(String(x.ticker))} 研究來源 ${escH(String(x.research))}、官方 ${escH(String(x.official))}`).join('；')+'。':'');
  else res=`${escH(String(r.at||'—'))}：`+({pass:'一致',warn:'比對不完整，需人工確認',fail:'不一致',skip:'沒有共同欄位，無法比對'}[r.status]||'—')+((r.diffs||[]).length?'（'+r.diffs.map(escH).join('；')+'）':'')+'。';
  return `<p class="crw-lic-vf" data-m="${escH(v.method)}"><b>正確性驗證：</b>${escH(v.how||'')}。${res}</p>`;}
function _crwLicDetail(i){const ss=i.sources||[];if(!ss.length)return '<p class="mut">—</p>';
  const mc=i.member_c;
  return '<ul class="crw-licl">'+ss.map(s=>{const l=s.licence||{};
    return `<li><div class="crw-licl-h"><b>${escH(s.name)}</b><span class="crw-lic" data-g="${escH(l.grade||'')}">${escH(l.grade?l.grade+'　'+l.label:'未登記')}</span></div><p>${escH(l.basis||'—')}</p></li>`;}).join('')
    +'</ul>'
    +(mc?`<p class="crw-lic-note" data-s="${escH(mc.state)}"><b>${escH(_CRW_MC[mc.state]||mc.state)}：</b>${escH(mc.why||'')}${mc.state==='guarded'?'':'。怎麼處理等你決定（見 12/26 交給你的分析文件）。'}</p>`
        :'<p class="crw-none">會員看到的內容都來自可給會員的來源，或要改管道的官方來源。</p>')+_crwVerify(i.verify);}
function _crwQDetail(i){const q=i.quality;if(!q)return '<p class="mut">—</p>';
  return `<dl class="crw-kv"><dt>正確率</dt><dd>${_crwP(q.accuracy_pct)}${q.checked_days?`（校驗 ${q.checked_days} 天：需人工確認 ${q.warn_days||0}、失敗 ${q.fail_days||0}）`:'（還沒有校驗紀錄）'}</dd>`
    +`<dt>完整度</dt><dd>${_crwP(q.complete_pct)}${q.trade_days?`（${q.got_days}／${q.trade_days} 個交易日）`:''}</dd>`
    +`<dt>請求</dt><dd>${escH(String(q.attempts||0))} 次，成功 ${_crwP(q.success_pct)}；平均 ${q.per_ok==null?'—':escH(String(q.per_ok))} 次請求拿到一次</dd>`
    +`<dt>無效抓取</dt><dd>${_crwP(q.wasted_pct)}（尚未公布 ${_crwP(q.empty_pct)}）</dd>`
    +`<dt>耗時中位數</dt><dd>${escH(_crwMs(q.ms_p50))}${q.ms_p50_prev!=null?'，前 7 天 '+escH(_crwMs(q.ms_p50_prev)):''}${q.speed_change_pct!=null?'（'+(q.speed_change_pct<0?'快了 '+escH(String(-q.speed_change_pct)):'慢了 '+escH(String(q.speed_change_pct)))+'%）':''}</dd></dl>`
    +_crwQReasons(q.reasons,q.wasted);}
/*owner-only:end*/
