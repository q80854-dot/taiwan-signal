/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
// 2026-12-31 勝率診斷（站主，/api/learning/winrate）。只讀影子紀錄；結論由後端依數字產生，這裡只負責顯示。
var _wrTry=0,_wrTm=null;
const _wrN=(v,d)=>v==null?'—':Number(v).toFixed(d);
const _wrR=v=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(2);
const _wrP=v=>v==null?'—':Number(v).toFixed(1)+'%';
const _wrCI=(c,f)=>c&&c[0]!=null?`<small>${f(c[0])}～${f(c[1])}</small>`:'<small>區間：天數不足</small>';
async function loadWinrate(again){
  const el=document.getElementById('ad-winrate');if(!el)return;
  clearTimeout(_wrTm);if(!again)_wrTry=0;
  const x=await lrnGet('/api/learning/winrate');
  if(x.r&&x.r.status===401)return;   /* 登入逾時由學習頁主要請求處理 */
  if(x.j&&x.j.code==='load_pending'&&_wrTry<LRN_RETRY_MAX){
    _wrTry++;if(!el.querySelector('table'))el.innerHTML='<div class="empty">勝率診斷計算中，完成後自動顯示。</div>';
    _wrTm=setTimeout(()=>{if(lrnOnPage())loadWinrate(1);},LRN_RETRY_MS);return;}
  const e=lrnErrOf(x);
  if(e){el.innerHTML=`<div class="empty">勝率診斷載入失敗：${esc2(e)} <button class="btn sm" type="button" onclick="loadWinrate()">重試</button></div>`;return;}
  if(x.j.stale&&_wrTry<LRN_RETRY_MAX){_wrTry++;_wrTm=setTimeout(()=>{if(lrnOnPage())loadWinrate(1);},LRN_RETRY_MS*2);}
  try{el.innerHTML=_wrHtml(x.j);}catch(ex){el.innerHTML=`<div class="empty">顯示失敗：${esc2(ex.message)}</div>`;}}
function _wrTable(head,rows){
  return `<div class="wk-sc"><table class="wk-tb"><thead><tr>${head.map((h,i)=>`<th${i?' class="r"':''}>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;}
function _wrRow(name,cells){return `<tr><th scope="row">${name}</th>${cells.map(c=>`<td class="r">${c}</td>`).join('')}</tr>`;}
/* 2027-01-01 策略有沒有優勢：全部合格候選減同一天的對照股；還沒滿期的訊號日不算 */
function _wrEdge(e){
  if(!e)return '';
  const p=e.power||{},nd=(p.days_needed||{})['0.2'];
  const t=e.n?_wrTable(['項目','平均 R'],[_wrRow('全部合格候選',[_wrR(e.avg_r)]),_wrRow('同一天的對照股',[_wrR(e.control_avg_r)]),_wrRow('候選減對照',[_wrR(e.diff)+_wrCI(e.ci95_block,_wrR)]),
    _wrRow('候選減同產業同規模的對照',[_wrR(e.matched.diff)+_wrCI(e.matched.ci95_block,_wrR)])]):'<p>還沒有滿期又有對照的訊號日，算不出來。</p>';
  return '<h4>選股有沒有比同一天的其他股票好</h4>'+t+`<p class="wk-n">訊號滿 65 天才算，避免先停損的單讓平均偏低。最後一列最能看出選股本身的好壞。目前 ${e.n} 筆、${e.days} 天，資料到 ${escH(e.last_day)}。`
    +(nd==null?'':`要分得出每筆 0.2R 的差別，大約需要 ${nd} 個訊號日${p.sd_source==='replay_plan'?'（用七年回放的波動估計）':''}。`)+'</p>';}
function _wrHtml(d){
  const rd=d.readiness,g=d.groups,a=d.attribution,b=d.breakeven,s=d.stops,f=d.factors,sd=d.sent_detail,sp=s.loss_split;
  const grp=(k,t)=>{const v=g[k];return _wrRow(t,[`${v.n}<small>${v.days} 天</small>`,_wrP(v.win_rate)+_wrCI(v.win_rate_ci95,_wrP),_wrR(v.avg_r)+_wrCI(v.avg_r_ci95,_wrR),_wrR(v.median_r)]);};
  const part=(k,t)=>_wrRow(t,[_wrR(a[k].avg_r)+_wrCI(a[k].ci95,_wrR)]);
  const line=(t,v)=>_wrRow(t,[v]);
  let h=`<p class="wk-t">資料到 ${escH(d.data_through||'—')}。已結算的發出訊號分布在 ${rd.signal_days} 個交易日，約 ${_wrN(rd.segments,1)} 段獨立行情${rd.enough?'，達到判斷門檻':''}。`
    +(d.stale?`這是 ${escH(String(d.computed_at||'').slice(5,16))} 算好的結果，新的正在背景計算。`:'')+'</p>'
    +`<ul class="wk-ch wr-c">${d.conclusions.map(c=>`<li>${escH(c.text)}</li>`).join('')}</ul>`;
  if(!g.sent.n)return h;
  h+='<h4>同一天的四組比較</h4>'+_wrTable(['組別','筆數','勝率','平均 R','中位 R'],
      [grp('sent','真的發出的訊號'),grp('pool','通過門檻但沒選上'),grp('control','隨機對照'),grp('rejected','被規則擋下')])
    +`<p class="wk-n">只看做多，四組都只取「有發出訊號」的那些天。勝是指扣成本後賺錢。小字是 95% 區間，已考慮相鄰幾天持有期重疊。發出的訊號還有 ${g.sent.pending} 筆沒結案。</p>`
    +'<h4>每筆平均結果的來源</h4>'+(a.n?_wrTable(['來源','平均 R'],[part('market','大盤：同一天隨機買'),part('screening','策略篩選：候選減隨機'),part('selection','最後挑選：發出減候選'),part('total','合計')])
      +`<p class="wk-n">${a.n} 筆可以拆解${a.n_missing?`，另有 ${a.n_missing} 筆當天缺候選或對照，沒有算進來`:''}。前三項相加等於合計。</p>`:'<p>沒有任何一天同時有候選與對照，無法拆解。</p>')
    +'<h4>損平勝率</h4>'+_wrTable(['項目','數值'],[line('平均賺',_wrN(b.avg_win_r,2)+'R'),line('平均賠',_wrN(b.avg_loss_r,2)+'R'),line('打平需要的勝率',_wrP(b.need_win_rate)),line('實際勝率',_wrP(b.actual_win_rate)),
      line('實際減需要',b.gap_pp==null?'—':(b.gap_pp>0?'+':'')+_wrN(b.gap_pp,1)+' 個百分點')]);
  h+=_wrEdge(d.edge);
  h+=`<details><summary>停損結構（${s.n} 筆停損）</summary>`+_wrTable(['項目','數值'],[line('停損占全部已結算',_wrP(s.share)),line('停損前曾到 +0.5R',_wrP(s.reached_half_r)),line('停損前曾到 +1R',_wrP(s.reached_one_r)),
      line('停損天數中位',s.median_days==null?'—':s.median_days+' 天'),line('買進時跳空造成',_wrR(sp.entry_gap)+'R'),line('跳空跌破停損造成',_wrR(sp.through_stop)+'R'),line('手續費、稅與滑價',_wrR(sp.cost)+'R'),line('停損平均結果',_wrR(sp.total)+'R')])
    +`<p class="wk-n">最高漲幅含停損當天，日 K 看不出當天先漲還是先跌。後四列用 ${sp.n} 筆計算${sp.n_price_basis_mismatch?`，${sp.n_price_basis_mismatch} 筆因除權息還原後價格對不上而排除`:''}${sp.n_missing_fields?`，${sp.n_missing_fields} 筆缺欄位`:''}。</p></details>`;
  const fr=x=>_wrRow(escH(x.factor)+(x.passed?' <b>通過</b>':''),[x.days,_wrN(x.ic,3)+(x.ci95&&x.ci95[0]!=null?`<small>${_wrN(x.ci95[0],3)}～${_wrN(x.ci95[1],3)}</small>`:''),_wrN(x.p,3),`${_wrN(x.first_half,3)}<small>後半 ${_wrN(x.second_half,3)}</small>`]);
  h+=`<details><summary>因子檢定（${f.n_tested} 個，${f.enough?`通過 ${f.n_passed} 個`:'天數不足，不判定'}）</summary>`+(f.items.length?_wrTable(['因子','天數','每日 IC','p 值','前後半期'],f.items.map(fr)):'<p>天數還不夠計算。</p>')
    +`<p class="wk-n">用全部已結算的做多候選（${f.n} 筆、${f.days} 天，約 ${_wrN(f.segments,1)} 段獨立行情）。通過的條件是多重比較校正後仍顯著，而且前後半期方向相同。</p></details>`;
  const c=sd.current_rule,m=sd.mature;
  h+=`<details><summary>補充數字</summary>`+_wrTable(['範圍','筆數','勝率','平均 R'],[_wrRow('符合現行門檻的發出訊號',[c.n,_wrP(c.win_rate),_wrR(c.avg_r)]),_wrRow('當天全部結案的發出訊號',[m.n,_wrP(m.win_rate),_wrR(m.avg_r)]),
      _wrRow('分批出場算法（發出訊號）',[g.sent.staged_n,_wrP(g.sent.staged_win_rate),_wrR(g.sent.staged_avg_r)])])
    +`<p class="wk-n">${sd.n_old_rule} 筆是舊門檻時期發出的。${sd.n_unfillable} 筆開盤已超過第一目標或已跌破停損，照正式規則不會成交，已從本頁所有數字排除${d.fill_v1&&d.fill_v1.sent.n!==g.sent.n?`（算進去的話是 ${d.fill_v1.sent.n} 筆、勝率 ${_wrP(d.fill_v1.sent.win_rate)}、平均 ${_wrR(d.fill_v1.sent.avg_r)}R）`:''}。計算時間 ${escH(d.computed_at)}。</p></details>`;
  return h;}
/*owner-only:end*/
