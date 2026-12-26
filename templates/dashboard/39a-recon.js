// 2026-12-26 數字對照（站主唯讀 /api/admin/recon）：掃描場次、待結算、兩種 R 值各自算的是什麼、差在哪裡。
const _rcN=v=>v==null?'—':Number(v).toLocaleString();
const _rcR=v=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(3)+' R';
const _rcD=s=>s?escH(String(s).slice(5,16).replace('-','/')):'—';
function _rcScan(s){
  const row=(lab,x,why)=>`<tr><th scope="row">${lab}</th><td>${x?escH(x.slot):'還沒有紀錄'}</td><td>${x?_rcD(x.bar_date):'—'}</td><td>${x?_rcD(x.finished_at):'—'}</td><td class="rc-why">${why}</td></tr>`;
  const rec=(s.recent||[]).map(h=>`<li>${_rcD(h.finished_at)}　${escH(h.slot)}　掃描 ${_rcN(h.scanned)} 檔、候選 ${_rcN(h.found)} 檔</li>`).join('');
  return `<h4>最後掃描是哪一場</h4><div class="rc-sc"><table class="rc-t"><thead><tr><th>用在哪裡</th><th>場次</th><th>資料日</th><th>完成時間</th><th>說明</th></tr></thead><tbody>`
    +row('網站「最後掃描」',s.site,'每一場掃描完成都會更新')+row('學習資料',s.learning,'一天只寫一場，預設夜間 22:00；那一場沒完成才由隔天 06:00 代替')
    +`</tbody></table></div>${rec?`<details><summary>最近 ${s.recent.length} 場掃描</summary><ul class="rc-l">${rec}</ul></details>`:''}`;}
function _rcPend(p,at){
  const rep=_lrn.d&&_lrn.d.progress,li=(t,a,f)=>a&&a.length?`<details><summary>${t}：${a.length} 檔</summary><ul class="rc-l">${a.map(x=>`<li>${escH(x.name||'')} ${escH(x.code||'')}（訊號日 ${_rcD(x.date)}）${f?f(x):''}</li>`).join('')}</ul></details>`:'';
  const rz={sl:'停損',tp1:'目標 1',tp2:'目標 2',tp3:'目標 3',expired:'到期'};
  const d=rep&&rep.pending!=null?p.shadow_total-rep.pending:null;
  return `<h4>待結算有幾筆</h4><p>影子追蹤現在 <b>${_rcN(p.shadow_total)}</b> 筆：${(p.by_kind||[]).map(k=>`${escH(k.name)} ${_rcN(k.n)}`).join('、')||'沒有'}${p.oldest?`；最早 ${escH(p.oldest)}`:''}。`
    +`維運中心的「待結算」和上方的「追蹤中」都是這個數字。${d==null?'':d===0?'上方報告的數字相同。':`上方報告是 ${escH(String(_lrn.d.generated_at||'').slice(5,16))} 產生的 ${_rcN(rep.pending)} 筆，和現在差 ${_rcN(Math.abs(d))} 筆，是讀取時間不同。`}</p>`
    +`<p>正式訊號進行中 <b>${_rcN(p.formal_total)}</b> 檔，是另一份紀錄。其中 ${_rcN(p.both)} 檔在影子追蹤裡也還沒結束。</p>`
    +li('影子已結束、正式還在進行',p.shadow_closed,x=>`，影子以${escH(rz[x.result]||x.result||'—')}結束`)
    +(p.shadow_closed&&p.shadow_closed.length?'<p class="rc-why">影子碰到第一個價位就結束；正式訊號分三批出場，會比較晚結束，屬於正常差異。</p>':'')
    +li('影子標為無法結算',p.shadow_unresolved)+li('影子追蹤裡找不到',p.no_shadow)
    +(p.no_shadow&&p.no_shadow.length?'<p class="rc-why">找不到只代表沒有對應紀錄，可能是那天的學習資料沒有寫入，不代表訊號遺失。</p>':'');}
function _rcRsec(r,t){
  if(!r||!r.paired)return `<h5>${t}</h5><p class="rc-why">還沒有兩種算法都定案的訊號${r&&r.closed?`（已結束 ${_rcN(r.closed)} 筆）`:''}。</p>`;
  return `<h5>${t}：同一批 ${_rcN(r.paired)} 筆</h5><div class="rc-sc"><table class="rc-t"><thead><tr><th>結束方式</th><th class="r">筆數</th><th class="r">一次出場</th><th class="r">分三批出場</th><th class="r">對總差距的影響</th></tr></thead><tbody>`
    +r.by_result.map(x=>`<tr><th scope="row">${escH(x.result)}</th><td class="r">${_rcN(x.n)}</td><td class="r">${_rcR(x.research_avg_r)}</td><td class="r">${_rcR(x.staged_avg_r)}</td><td class="r">${_rcR(x.contrib)}</td></tr>`).join('')
    +`</tbody><tfoot><tr><th scope="row">全部</th><td class="r">${_rcN(r.paired)}</td><td class="r">${_rcR(r.research_avg_r)}</td><td class="r">${_rcR(r.staged_avg_r)}</td><td class="r">${_rcR(r.diff)}</td></tr></tfoot></table></div>`
    +(r.unpaired.length?`<p class="rc-why">沒有放進比較：${r.unpaired.map(u=>`${escH(u.reason)} ${_rcN(u.n)} 筆`).join('、')}。連這些一起算，一次出場的平均是 ${_rcR(r.all_research_avg_r)}。</p>`:'');}
async function loadRecon(){
  const el=document.getElementById('ad-recon');if(!el)return;
  if(!el.dataset.ok)el.innerHTML='<div class="empty" role="status">讀取中…</div>';
  const x=await lrnGet('/api/admin/recon');
  if(x.r&&x.r.status===401)return;   /* 登入逾時由學習頁主要請求處理 */
  const e=lrnErrOf(x);
  if(e){el.dataset.ok='';el.innerHTML=`<div class="empty">數字對照載入失敗：${esc2(e)} <button class="btn sm" type="button" onclick="loadRecon()">重試</button></div>`;return;}
  _rcLast=x.j;_rcDraw();
}
var _rcLast=null;
function _rcDraw(){
  const el=document.getElementById('ad-recon'),j=_rcLast;if(!el||!j)return;
  el.dataset.ok='1';
  el.innerHTML=`<p class="rc-why">${escH(String(j.at).slice(5,16))} 讀取。只做對照，不會改動任何資料。</p>${_rcScan(j.scans||{})}${_rcPend(j.pending||{},j.at)}`
    +`<h4>兩種 R 值差在哪裡</h4><p>「一次出場」是碰到第一個價位就全部賣出（研究用）；「分三批出場」和正式訊號相同。兩者的成本算法一樣，差距只來自出場方式。</p>`
    +_rcRsec(j.r_recent,`近 ${j.days} 天的訊號`)+_rcRsec(j.r_all,'全部訊號');
}
