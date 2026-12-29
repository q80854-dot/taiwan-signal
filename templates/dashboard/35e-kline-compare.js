/*lazy:start stk*/
/* 2026-12-26 K 線第 3 階段：疊加比較、圖表範本、換股換週期保留所選日期 */
/* 換週期或換股票：沿用原本看的區間與右緣日期。用「全部」或預設根數時照舊；新的那檔沒有那天的資料，就落在離它最近的一端 */
function v5Keep(){const w=_v5._vw,pv=_v5._pv||(_v5._pv={});_v5.zn=null;_v5.zend=0;if(!w)return;const all=v5Bars(_v5.per),L=all.length-1;if(L<9)return;
  const pos=d=>{const i=DR.idx(all,d);return i>=0?i:d>all[L].d?L:0;},e=w.b?pos(w.b):L;
  /* 12/27：換到較長的週期至少看 40 根（3 個月換成月 K 只有 3 根，看不出走勢）；換回來時恢復原本的根數 */
  if(w.per!==_v5.per)pv[w.per]={zn:w.zn,b:w.b};const p=pv[_v5.per],bk=w.per!==_v5.per&&p&&!p.b&&!w.b;
  if(bk)_v5.zn=p.zn;else if(w.zn!=null)_v5.zn=w.per===_v5.per||w.zn>=1e8?w.zn:Math.min(L+1,Math.max(40,e-pos(w.a)+1));
  if(w.b){const n=Math.min(L+1,_v5.zn||_v5._defN||66);_v5.zend=v5ZCl(n,L-e+v5Mg(n),L+1);}}
/* 畫面位置：n 根＋右邊留白 mg 格。留白是根數的 6%，看一目均衡表時至少留先行帶那幾格 */
function v5Mg(n){const x=(_v5.ovs||[]).includes('ichi')&&!(_v5.vo&&_v5.vo.x&&_v5.vo.x.ichi)?klP('ichi')[3]:0;return Math.max(2,Math.round(n*.06),x);}
/* 往回最多到最舊一根；往右最多拖到半個畫面空白 */
function v5ZCl(n,z,tot){const mg=v5Mg(n);return Math.max(Math.min(0,mg-Math.floor((n+mg)/2)),Math.min(tot-n,z));}
/* 讓第 A 格留在畫面的 fr 位置（0～1）時，要往回捲幾格 */
function v5ZAt(n,A,fr,tot){return v5ZCl(n,Math.round(tot-n-(A-fr*(n+v5Mg(n)))),tot);}
/* ── 疊加比較：另一檔股票或加權指數，換算成「從畫面上第一個共同日期起，漲跌幅相同時本檔會在的價位」，直接畫在主圖。
   只用兩邊同一天都有的收盤；沒有的日子留空，不補值。 */
const _cmpS={};
function cmpLoad(id,force){const c=_cmpS[id];if(c&&!force&&(c.st!=='err'))return c;const s=_cmpS[id]={st:'load',m:null},g=_sessGen;
  const go_=id==='TAIEX'?v3LoadHist().then(h=>((h&&h.series)||[]).map(x=>({d:x.d,c:v5Num(x.c)})))
    :fetch('/api/instruments/'+encodeURIComponent(id)).then(r=>{if(!r.ok)throw 0;return r.json();}).then(d=>v5Bars('d',d));
  go_.then(a=>{const m={};s.raw=a.raw;a.forEach(x=>{if(x.c>0)m[x.d]=x.c;});if(!Object.keys(m).length)throw 0;s.m=m;s.st='ok';}).catch(()=>{s.st='err';}).then(()=>{if(g===_sessGen&&_v5.cmp&&_v5.cmp.id===id&&_cmpS[id]===s)v5Chart();});
  return s;}
function cmpLine(bars,m){const b=bars.findIndex(x=>m[x.d]>0);if(b<0)return null;const c0=bars[b].c,k0=m[bars[b].d];
  return {b,d:bars[b].d,a:bars.map((x,i)=>i>=b&&m[x.d]>0?c0*m[x.d]/k0:null),pc:i=>i>=b&&m[bars[i].d]>0?(m[bars[i].d]/k0-1)*100:null,own:i=>i>=b?(bars[i].c/c0-1)*100:null};}
function v5CmpNow(bars){const q=_v5.cmp;if(!q||q.id===(_v5.d||{}).code)return {leg:()=>''};const s=cmpLoad(q.id),n=v5E(q.n);
  if(s.st==='load')return {leg:()=>`<span>比較 ${n}：讀取中…</span>`};
  if(s.st==='err')return {leg:()=>`<span>比較 ${n}：暫時無法讀取 <button type="button" class="kl-re" onclick="cmpLoad('${v5E(q.id)}',1);v5Chart()">重試</button></span>`};
  const r=cmpLine(bars,s.m);if(!r)return {leg:()=>`<span>比較 ${n}：這段期間沒有共同的交易日</span>`};
  return {a:r.a,leg:i=>`<span title="${bars.raw||s.raw?'有一檔目前只有未還原股價，跨過除權息或分割時漲跌會失真':q.id==='TAIEX'?'本檔為還原價（含除權息），加權指數不含息':'兩檔都用還原價（含除權息）'}"><i style="background:var(--ink)"></i>${n} <b>${v5SP(r.pc(i),1)}</b>　本檔 <b>${v5SP(r.own(i),1)}</b>（自 ${r.d.slice(2).replace(/-/g,'/')}）</span>`};}
function v5CmpOpts(){const me=(_v5.d||{}).code,seen=new Set([me]),L=[['','不比較'],['TAIEX','加權指數']];let rc=[];try{rc=JSON.parse(localStorage.getItem('v5-recent')||'[]').map(x=>({code:x.c,name:x.n}));}catch(e){}
  const q=_v5.cmp;[...(q&&q.id!=='TAIEX'?[{code:q.id,name:q.n}]:[]),...rc,...(_wl||[])].forEach(x=>{if(/^[0-9A-Z]{4,7}$/.test(x.code||'')&&!seen.has(x.code)&&L.length<42){seen.add(x.code);L.push([x.code,v5E(`${x.name||''} ${x.code}`.trim())]);}});return L;}
function v5CmpSet(id){const o=v5CmpOpts().find(x=>x[0]===id);if(!id||!o)_v5.cmp=null;else{let n=id==='TAIEX'?'加權':null;if(!n){const w=(_wl||[]).find(x=>x.code===id);n=w?w.name:null;try{n=n||(JSON.parse(localStorage.getItem('v5-recent')||'[]').find(x=>x.c===id)||{}).n;}catch(e){}}_v5.cmp={id,n:n||id};}v5Chart();}
/* ── 圖表範本：把週期、區間、均線、疊圖、副圖、參數、顏色、比較對象存成一組，最多 10 組；存在自己的帳號 ── */
var _lay={st:'',items:[],rev:0,local:false,msg:'',busy:false};const LAY_MAX=10;
function layLoad(){_lay.st='load';const g=_sessGen;return Promise.resolve(loadMe()).then(async me=>{if(!me||me._err)throw 0;
    if(!me.user){_lay.local=true;let a=[];try{a=JSON.parse(localStorage.getItem('tsLayouts')||'[]');}catch(e){}_lay.items=Array.isArray(a)?a:[];}
    else{const r=await fetch('/api/my/layouts',{cache:'no-store'});if(!r.ok)throw 0;const j=await r.json();if(g!==_sessGen)return;_lay.local=false;_lay.items=j.items||[];_lay.rev=j.rev||0;}
    _lay.st='ok';}).catch(()=>{_lay.st='err';}).then(layDraw);}
async function laySave(items,ok){if(_lay.busy)return;if(_lay.local){try{localStorage.setItem('tsLayouts',JSON.stringify(items));_lay.items=items;_lay.msg=ok;}catch(e){_lay.msg='這台瀏覽器不能儲存';}layDraw();return;}
  _lay.busy=true;const g=_sessGen;layDraw();
  try{const r=await fetch('/api/my/layouts',{method:'PUT',headers:TS_H,body:JSON.stringify({rev:_lay.rev,items})}),j=await r.json().catch(()=>({}));if(g!==_sessGen)return;
    if(r.ok){_lay.items=items;_lay.rev=j.rev;_lay.msg=ok;}
    else if(r.status===409){_lay.items=j.items||[];_lay.rev=j.rev;_lay.msg='另一台裝置剛改過範本，已換成最新內容，請再操作一次';}
    else _lay.msg=j.error||'沒有存成功，請稍後再試';}catch(e){_lay.msg='沒有存成功，請確認網路';}
  _lay.busy=false;layDraw();}
function v5LayNow(n){return {n,k:KlPrefs.str(Object.assign(KlPrefs.get(),{mas:_v5.mas,ovs:_v5.ovs,subs:_v5.subs,log:!!_v5.log,prm:_v5.prm,sty:_v5.sty,vo:_v5.vo})),per:_v5.per,zn:_v5.zn==null?null:_v5.zn>=1e8?0:_v5.zn,cmp:_v5.cmp?{id:_v5.cmp.id,n:_v5.cmp.n}:null};}
function v5LayAdd(){const e=document.getElementById('lay-n'),n=((e||{}).value||'').trim().slice(0,20);if(!n){if(e)e.focus();return;}
  const i=_lay.items.findIndex(x=>x.n===n),a=_lay.items.slice();if(i>=0)a[i]=v5LayNow(n);else{if(a.length>=LAY_MAX){_lay.msg=`最多 ${LAY_MAX} 組，請先刪掉一組`;layDraw();return;}a.push(v5LayNow(n));}
  laySave(a,i>=0?`已更新「${n}」`:`已存成「${n}」`);}
function v5LayDel(i){const x=_lay.items[i];if(x)laySave(_lay.items.filter((_,j)=>j!==i),`已刪除「${x.n}」`);}
function v5LayUse(i){const x=_lay.items[i];if(!x)return;KlPrefs.set(KlPrefs.parse(x.k));_v5.per=KL_PER.some(q=>q[0]===x.per)?x.per:'d';_v5._vw=null;v5KlInit();_v5.zn=x.zn==null?null:x.zn===0?1e9:x.zn;_v5.cmp=x.cmp||null;v5KliClose();v5Chart();toast(`已套用「${x.n}」`);}
function layDesc(x){const p=KlPrefs.parse(x.k),nm=(L,a)=>a.map(k=>(L.find(z=>z[0]===klB(k))||[])[1]).filter(Boolean).join('、')||'無';
  return `${{d:'日',w:'週',m:'月',q:'季'}[x.per]||'日'} K，主圖 ${nm(KL_OVS,p.ovs)}，副圖 ${nm(KL_SUBS,p.subs)}${p.vo.t!=='k'?'，'+(KL_TYPES.find(t=>t[0]===p.vo.t)||[])[1]:''}${x.cmp?`，比較 ${x.cmp.n}`:''}`;}
function v5LayOpen(){_kli.ret=document.activeElement;_lay.msg='';let dlg=document.getElementById('kli-dlg');
  if(!dlg){const bk=document.createElement('div');bk.id='kli-back';bk.className='kli-back';bk.onclick=v5KliClose;dlg=document.createElement('div');dlg.id='kli-dlg';dlg.className='kli-dlg';
    dlg.setAttribute('role','dialog');dlg.setAttribute('aria-modal','true');dlg.setAttribute('aria-labelledby','kli-h');dlg.addEventListener('keydown',v5KliKey);document.body.appendChild(bk);document.body.appendChild(dlg);}
  dlg.innerHTML=`<div class="kli-hd"><h3 id="kli-h">圖表範本</h3><button type="button" class="kli-x" onclick="v5KliClose()" aria-label="關閉圖表範本">×</button></div>
    <div class="lay-add"><input id="lay-n" maxlength="20" placeholder="範本名稱，例如 短線、長期" aria-label="範本名稱" onkeydown="if(event.key==='Enter'&&!event.isComposing)v5LayAdd()"><button type="button" class="dr-a dr-ok" onclick="v5LayAdd()">存目前設定</button></div>
    <div class="kli-list" id="lay-list" role="list"></div><div class="kli-ft" id="lay-ft"></div>`;
  document.body.classList.add('kli-on');layDraw();document.getElementById('lay-n').focus();layLoad();}
function layDraw(){const b=document.getElementById('lay-list'),f=document.getElementById('lay-ft');if(!b||!f)return;const L=_lay.items;
  b.innerHTML=_lay.st==='err'?`<p class="kli-none">無法讀取你的範本。<button type="button" class="dr-a" onclick="layLoad()">重新讀取</button></p>`:_lay.st!=='ok'?'<p class="kli-none">讀取中…</p>'
    :L.length?L.map((x,i)=>`<div class="lay-row" role="listitem"><div><b>${v5E(x.n)}</b><small>${v5E(layDesc(x))}</small></div><button type="button" class="dr-a" onclick="v5LayUse(${i})">套用</button><button type="button" class="dr-a dr-x" onclick="v5LayDel(${i})" aria-label="刪除範本 ${v5E(x.n)}">刪除</button></div>`).join('')
    :'<p class="kli-none">還沒有範本。把圖調成你習慣的樣子，取個名字存起來，之後換任何股票都能一鍵套用。</p>';
  document.querySelectorAll('#kli-dlg .lay-add button,#lay-list button').forEach(e=>{e.disabled=_lay.busy||_lay.st==='load';});if(_lay.st==='err'){const a=document.querySelector('#kli-dlg .lay-add button');if(a)a.disabled=true;}
  f.innerHTML=`<span>存週期、區間、指標、參數、顏色與比較對象；最多 ${LAY_MAX} 組，同名會更新。${_lay.local?'只存在這台裝置。':''}</span>${_lay.msg?`<b role="status">${v5E(_lay.msg)}</b>`:''}`;}
/*lazy:end*/
