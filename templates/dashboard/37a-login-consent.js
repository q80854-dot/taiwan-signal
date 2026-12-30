// 2026-12-26 登入前同意（站主要求：登入前要先知道隱私與 cookie 的使用方式，確認後才登入）。
// 所有「Google 登入」入口都走 loginConsent()：跳出確認視窗，勾選同意後才帶著目前的條款版本前往 /auth/google。
// 伺服器端另外檢查（沒帶版本、版本不對一律送回未登入頁，見 members.auth_google），所以這裡被繞過也登不進去。
// 勾選過的版本記在這台裝置的瀏覽器（localStorage，不是 cookie、不會傳到伺服器）；條款改版後要重新勾選。
function loginUrl(){const v=(typeof _me!=='undefined'&&_me&&_me.terms_version)||'';return '/auth/google'+(v?'?consent='+encodeURIComponent(v):'');}
function loginConsent(onOk){
  const ver=(typeof _me!=='undefined'&&_me&&_me.terms_version)||'';
  if(!ver){location.href='/auth/google';return;}   /* 讀不到條款版本：交給伺服器決定（會送回未登入頁並提示） */
  let d=document.getElementById('lg-consent');
  if(!d){
    d=document.createElement('dialog');d.id='lg-consent';d.setAttribute('aria-labelledby','lgc-h');d.setAttribute('aria-describedby','lgc-sub');
    d.innerHTML=`<style>
  #lg-consent{position:fixed;inset:0;margin:auto;height:fit-content;border:0;padding:0;border-radius:4px;width:100%;max-width:min(580px,calc(100vw - 24px));max-height:calc(100dvh - 24px);background:#fff;color:#0e1214;
    box-shadow:0 24px 64px rgba(0,0,0,.4);font:400 15px/1.7 "Noto Sans TC","PingFang TC","Microsoft JhengHei",system-ui,sans-serif;overflow:hidden}
  #lg-consent[open]{display:flex;flex-direction:column}
  #lg-consent::backdrop{background:rgba(0,0,0,.66)}
  #lg-consent .lgc-body{padding:26px 28px 6px;overflow-y:auto;overscroll-behavior:contain}
  #lg-consent h2{font:700 22px/1.35 "Noto Sans TC","PingFang TC",system-ui,sans-serif;margin:0 0 6px;color:#0e1214;letter-spacing:.01em;text-wrap:balance}
  #lg-consent .lgc-sub{margin:0 0 16px;color:#45576a;font-size:14px;line-height:1.65}
  #lg-consent dl{margin:0;border-top:1px solid #0e1214}
  #lg-consent dl>div{display:grid;grid-template-columns:7.2em minmax(0,1fr);gap:2px 16px;padding:11px 0;border-bottom:1px solid #e1e7ee}
  #lg-consent dt{font-weight:600;color:#0e1214;font-size:14px;line-height:1.65}
  #lg-consent dd{margin:0;font-size:14px;color:#2b3d51;line-height:1.7}
  #lg-consent a{color:#0e1214;text-underline-offset:3px;white-space:nowrap}
  #lg-consent .lgc-foot{padding:14px 28px 22px;border-top:1px solid #e1e7ee;background:#fff}
  #lg-consent .lgc-agree{display:flex;gap:11px;align-items:flex-start;margin:0;padding:12px 14px;background:#f4f6f9;border:1px solid #c9d4e0;border-radius:4px;cursor:pointer;font-size:14.5px;line-height:1.6;color:#0e1214}
  #lg-consent .lgc-agree:has(input:checked){border-color:#0e1214;background:#f1f3f4}
  #lg-consent .lgc-agree input{width:20px;height:20px;margin:2px 0 0;flex:none;accent-color:#0e1214;color-scheme:light;cursor:pointer}
  #lg-consent .lgc-act{display:flex;gap:10px;justify-content:flex-end;align-items:center;flex-wrap:wrap;margin-top:14px}
  #lg-consent .lgc-ver{margin:0 auto 0 0;font-size:12.5px;color:#53667c;font-variant-numeric:tabular-nums}
  #lg-consent button{font:600 15px/1 "Noto Sans TC",system-ui,sans-serif;min-height:46px;padding:0 20px;border-radius:4px;cursor:pointer;margin:0;box-shadow:none;text-transform:none;letter-spacing:0;width:auto}
  #lg-consent .lgc-x{background:transparent;border:1px solid transparent;color:#45576a}
  #lg-consent .lgc-x:hover{background:#f4f6f9}
  #lg-consent .lgc-go{background:#0e1214;border:1px solid #0e1214;color:#fff}
  #lg-consent .lgc-go:hover:not(:disabled){background:#2a3237}
  #lg-consent .lgc-go:disabled{background:#c5cfdb;border-color:#c5cfdb;color:#fff;cursor:not-allowed}
  #lg-consent :is(button,a,input):focus-visible{outline:3px solid #1762b0;outline-offset:2px}
  @media(max-width:520px){
    #lg-consent .lgc-body{padding:20px 18px 4px}#lg-consent .lgc-foot{padding:12px 18px calc(16px + env(safe-area-inset-bottom,0px))}
    #lg-consent h2{font-size:20px}
    #lg-consent dl>div{grid-template-columns:1fr;padding:10px 0}
    #lg-consent .lgc-act{flex-direction:column-reverse;align-items:stretch}#lg-consent .lgc-act button{width:100%}
    #lg-consent .lgc-ver{margin:0;text-align:center}
  }
  @media(prefers-reduced-motion:no-preference){#lg-consent[open]{animation:lgcIn .16s ease-out}@keyframes lgcIn{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}}
</style>
<div class="lgc-body">
  <h2 id="lgc-h">登入前請先確認</h2>
  <p class="lgc-sub" id="lgc-sub">本站只用 Google 帳號登入。下面是登入後會發生的事；完整內容在<a href="/privacy" target="_blank" rel="noopener">隱私說明</a>與<a href="/terms" target="_blank" rel="noopener">服務條款</a>。</p>
  <dl>
    <div><dt>取得的資料</dt><dd>Google 提供的帳號識別碼、名稱與電子郵件。本站拿不到、也不保存你的 Google 密碼。</dd></div>
    <div><dt>使用的 cookie</dt><dd>只有維持登入與安全所必需的三種：登入用（30 天，登出即刪除）、裝置代號（約 13 個月，只用來發現有人冒用你的帳號並寄信提醒你）、登入過程的暫時 cookie（完成即刪除）。沒有廣告或追蹤用的 cookie。</dd></div>
    <div><dt>誰看得到</dt><dd>你的自選股、畫線、個股筆記與持股成本只有你自己看得到，站主也看不到。本站不出售個人資料，也不提供給廣告業者。登入後可在「設定」頁自行刪除帳號與站內資料。</dd></div>
    <div><dt>使用規範</dt><dd>內容僅供研究參考，不構成投資建議。不得用程式大量擷取，不得用於訓練 AI 模型，也不得轉載或轉售。系統會統計每個帳號一天查了幾檔個股（只記數量）來發現大量擷取。</dd></div>
  </dl>
</div>
<div class="lgc-foot">
  <label class="lgc-agree"><input type="checkbox" id="lgc-ck"><span>我已閱讀並同意服務條款與隱私說明（含上述 cookie 的使用）。</span></label>
  <div class="lgc-act"><p class="lgc-ver">條款版本 <span id="lgc-ver"></span></p>
    <button type="button" class="lgc-x" id="lgc-x">先不登入</button>
    <button type="button" class="lgc-go" id="lgc-go" disabled>同意並前往 Google 登入</button></div>
</div>`;
    document.body.appendChild(d);
    const ck=d.querySelector('#lgc-ck'),go=d.querySelector('#lgc-go');
    ck.addEventListener('change',()=>{go.disabled=!ck.checked;});
    d.querySelector('#lgc-x').addEventListener('click',()=>d.close());
    d.addEventListener('click',e=>{if(e.target===d)d.close();});          /* 點視窗外的暗色區域＝關閉 */
    go.addEventListener('click',()=>{if(!ck.checked)return;
      const v=d.dataset.ver||'';try{localStorage.setItem('tsConsent',v);}catch(e){}
      window._lwAgreed=true;const cb=d._onOk;d._onOk=null;
      if(cb){d.close();cb();return;}
      go.disabled=true;go.textContent='前往 Google 登入…';location.href=loginUrl();});
  }
  d._onOk=typeof onOk==='function'?onOk:null;d.dataset.ver=ver;
  const ck=d.querySelector('#lgc-ck'),go=d.querySelector('#lgc-go');
  let seen=false;try{seen=localStorage.getItem('tsConsent')===ver;}catch(e){}   /* 這台裝置已同意過同一版：直接帶出勾選 */
  ck.checked=seen;go.disabled=!seen;go.textContent='同意並前往 Google 登入';
  d.querySelector('#lgc-ver').textContent=ver;
  if(typeof d.showModal==='function'){if(!d.open)d.showModal();}else d.setAttribute('open','');
  try{(seen?go:ck).focus();}catch(e){}
}
/* 12/27：條款改版後，已經登入的會員不會再經過上面的視窗 → 在頁面上方說一次改了什麼，按「知道了」後這台裝置不再出現 */
function termsNews(){
  const v=(_me&&_me.user&&!_me.user.owner&&_me.terms_version)||'',old=document.getElementById('terms-news');let ok=!v;
  try{ok=ok||localStorage.getItem('tsConsent')===v||localStorage.getItem('tsTermsSeen')===v;}catch(e){}
  if(ok){if(old)old.remove();return;}
  if(old)return;
  const b=document.createElement('div');b.id='terms-news';b.className='tn-bar';b.setAttribute('role','status');
  b.innerHTML='<span>隱私說明已更新（'+escH(v)+'）：新增各頁每天使用次數的統計（只有總數，不記帳號，也不記看了哪一檔），以及你自己寫的關注理由怎麼保存。</span><a href="/privacy" target="_blank" rel="noopener">查看</a><button type="button" class="btn sm">知道了</button>';
  b.querySelector('button').onclick=()=>{try{localStorage.setItem('tsTermsSeen',v);}catch(e){}b.remove();};
  const c=document.querySelector('.page')?.parentNode;if(c)c.insertBefore(b,c.firstChild);
}
