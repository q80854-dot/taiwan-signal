/*owner-only:start*/
/* 2027-01-01 畫面出錯與實際載入秒數：只在站主自己的裝置記錄，切到背景時送出。只送錯誤種類、程式位置與頁名，不送錯誤訊息原文、網址或股票代號 */
const _ph={errs:[],lcp:0,n:0,sent:false};
function phErr(e,file,line,col){
  if(_ph.n>=20)return;_ph.n++;
  const f=String(file||'').split(/[?#]/)[0].split('/').pop()||'page';
  _ph.errs.push({name:String((e&&e.name)||'Error').replace(/[^A-Za-z]/g,'').slice(0,40)||'Error',at:`${/^[A-Za-z]/.test(f)?f.slice(0,60):'page'}:${+line||0}:${+col||0}`,page:window._curPage||'overview'});
}
addEventListener('error',e=>{if(e.message)phErr(e.error,e.filename,e.lineno,e.colno);});
addEventListener('unhandledrejection',e=>{const r=e.reason;if(!(r instanceof Error)||r.name==='AbortError'||r.name==='TimeoutError')return;
  const m=/(?:\(|@|at )?(https?:[^\s()]+):(\d+):(\d+)/.exec(r.stack||'')||[];phErr(r,m[1],m[2],m[3]);});
try{new PerformanceObserver(l=>{const x=l.getEntries().pop();if(x)_ph.lcp=x.startTime;}).observe({type:'largest-contentful-paint',buffered:true});}catch(e){}
function phSend(){
  if(!document.documentElement.classList.contains('is-owner'))return;
  const b={errs:_ph.errs.splice(0)},nav=performance.getEntriesByType('navigation')[0];
  if(!_ph.sent&&_ph.lcp&&nav&&nav.responseStart>0){_ph.sent=true;b.ttfb=Math.max(1,Math.round(nav.responseStart));b.lcp=Math.round(_ph.lcp);b.dev=innerWidth<700?'phone':innerWidth<1100?'tablet':'desktop';}
  if(!b.errs.length&&!b.lcp)return;
  fetch('/api/admin/page_health',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json','X-TS':'1'},body:JSON.stringify(b)}).catch(()=>{});
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)phSend();});
async function phLoad(){
  const el=document.getElementById('ph-box');if(!el)return;let d=null;
  try{const r=await fetch('/api/admin/page_health',{cache:'no-store'});if(r.ok)d=await r.json();}catch(e){}
  if(!d||!d.loads){el.innerHTML='<p class="rs-no">畫面紀錄暫時無法讀取，請稍後按「重新整理」。</p>';return;}
  if(!d.since){el.innerHTML='<p class="rs-no">還沒有紀錄。你用手機或電腦開過網站、再切到別的畫面後就會出現。</p>';return;}
  const s=v=>v3Fmt(v/1000,1)+' 秒',Z={phone:'手機',tablet:'平板',desktop:'電腦'};
  el.innerHTML=`${d.loads.length?`<div class="tw"><table class="r-t"><thead><tr><th>裝置</th><th>次數</th><th>一半</th><th>四分之三</th><th>伺服器</th></tr></thead><tbody>${d.loads.map(x=>`<tr><td>${Z[x.dev]||''}</td><td>${v5F(x.n,0)}</td><td>${s(x.p50)}</td><td>${s(x.p75)}</td><td>${s(x.ttfb)}</td></tr>`).join('')}</tbody></table></div>`:''}
    ${d.errs.length?`<div class="tw" style="margin-top:20px"><table class="r-t"><thead><tr><th>畫面錯誤</th><th>頁面</th><th>最近</th><th>次數</th></tr></thead><tbody>${d.errs.map(x=>`<tr><td>${escH(x.name)}<br><small>${escH(x.at)}</small></td><td>${escH(x.page==='overview'?'總覽':TITLES[x.page]||x.page)}</td><td>${escH(x.day.slice(5).replace('-','/'))}</td><td>${v5F(x.n,0)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="rs-no">沒有收到畫面錯誤。</p>'}
    <p class="rs-no">${escH(d.since.replace(/-/g,'/'))} 起，最近 ${+d.days} 天，只記你自己的裝置。「一半」是一半的次數在這個秒數內看到主要內容，「伺服器」是其中等伺服器回應的時間（取中間值）。iPhone、iPad 要較新的 Safari 才量得到。</p>`;
}
/*owner-only:end*/
