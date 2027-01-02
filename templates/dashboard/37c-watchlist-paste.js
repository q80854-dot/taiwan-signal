/* 2026-12-27：自選股一次貼上多個代號（從券商 App 或試算表複製）。先查名稱給人確認，按「加入」才寫入 */
const mwCodes=t=>[...new Set((String(t||'').toUpperCase().match(/(?<![0-9A-Z.])[0-9]{4,6}[A-Z]?(?![0-9A-Z]|[.][0-9])/g)||[]))].slice(0,300);
function mwPaste(e){
  const t=(e.clipboardData&&e.clipboardData.getData('text'))||'',c=mwCodes(t);if(c.length<2)return;
  e.preventDefault();const i=e.target;i.value=c.join(' ');i.parentElement.classList.add('has');clearTimeout(_mwT);_mw.q=i.value;_mw.open=true;mwBkCheck(i.value);
}
async function mwBkCheck(q){
  const codes=mwCodes(q),k=_mw.bk={q:String(q).trim()};mwRenderRes();
  try{const r=await fetch('/api/my/watchlist',{method:'POST',headers:TS_H,body:JSON.stringify({codes,check:true})});const d=r.ok?await r.json():null;
    if(_mw.bk!==k)return;if(!d)throw 0;const have=new Set((_mw.data?_mw.data.items:[]).map(i=>i.code));
    k.items=d.items.map(x=>({...x,have:have.has(x.code),on:!have.has(x.code)}));k.unknown=d.unknown;
  }catch(e){if(_mw.bk!==k)return;k.err=true;}
  mwRenderRes();
}
function mwBkTog(c){const x=((_mw.bk||{}).items||[]).find(x=>x.code===c);if(!x||x.have)return;x.on=!x.on;mwRenderRes();const b=document.getElementById('bk-'+c);if(b)b.focus();}
function mwBkDraw(box){
  const k=_mw.bk,L=k.items,n=(L||[]).filter(x=>x.on).length;
  const hd=k.err?'讀取失敗，請稍後再試':!L?'核對代號中…':L.length?`找到 ${L.length} 檔，按一下可取消`:'沒有找到可以加入的股票';
  box.innerHTML=`<div class="wl-res"><div class="wl-res-h"><span>${hd}</span><button onclick="mwOpen(false)">收起</button></div>${L&&L.length?`<div class="wl-sug bk">${L.map(x=>`<button type="button" id="bk-${escA(x.code)}" class="wl-chip${x.on||x.have?' on':''}" aria-pressed="${x.on||x.have}" ${x.have?'disabled':`onclick="mwBkTog('${jsA(esc2(x.code))}')"`}><i>${x.on||x.have?TS_IC.ck:TS_IC.pl}</i>${esc2(x.name)}<span class="mut"> ${esc2(x.code)}${x.have?' 已在清單':''}</span></button>`).join('')}</div>`:''}
    ${k.unknown?`<p class="mut bk-un">另有 ${k.unknown} 個數字不是目前上市櫃的股票代號，沒有列出。</p>`:''}
    ${L&&L.length?`<div class="bk-ft"><button type="button" class="btn primary" ${n?'':'disabled'} onclick="mwBkAdd()">加入 ${n} 檔</button></div>`:''}</div>`;
}
async function mwBkAdd(){
  const k=_mw.bk,codes=((k&&k.items)||[]).filter(x=>x.on).map(x=>x.code);if(!codes.length||k.busy)return;k.busy=true;
  let d=null;try{const r=await fetch('/api/my/watchlist',{method:'POST',headers:TS_H,body:JSON.stringify({codes,grp:_mw.grp})});d=await r.json().catch(()=>({}));if(!r.ok){toast(d.error||'加入失敗');k.busy=false;return;}}catch(e){toast('加入失敗，請檢查網路後再試');k.busy=false;return;}
  toast(`已加入 ${d.added.length} 檔${d.full.length?`；清單已滿 100 檔，${d.full.length} 檔沒有加入`:''}`);
  mwClear();_mw.open=false;_wlx.newsAt=0;wlnLoad();_mw.serX=true;try{_v4o.wlDirty=true;}catch(e){}await mwFetch();mwDraw(true);loadMyStarList();
}
