/*owner-only:start（只送給站主，見 assets.strip_owner_only）*/
/* 2026-12-31 系統工具的「設定」分區：開放前驗收、可調設定、站內公告（/api/admin/settings、/api/admin/notice） */
const _SET_ST={ok:['on','成立'],todo:['off','還沒有'],unk:['unverified','查不到']};
const _setSay=(t,bad)=>{const m=document.getElementById('set-msg');if(m){m.textContent=t;m.dataset.k=bad?'err':'';}};
function setReady(r){
  const el=document.getElementById('set-rd');if(!el)return;
  if(!r||!r.rows){el.innerHTML='<p class="sec-none">無法讀取。</p>';return;}
  const ok=r.must-r.left.length;
  el.innerHTML=`<p class="set-sum">必要項目 <b>${ok}</b>／${r.must} 成立${r.left.length?'，正式環境的全自動不會送單':'，可以進入正式環境的全自動'}</p>`
    +['登入','下單','系統'].map(g=>`<table><caption>${g}</caption><tbody>${r.rows.filter(x=>x.g===g).map(x=>{const s=_SET_ST[x.s]||_SET_ST.unk;
      return `<tr><td>${escH(x.name)}${x.s==='ok'?'':`<small>${escH(x.how)}</small>`}</td><td>${x.need==='must'?'必要':'建議'}</td><td><span class="sec-st" data-s="${s[0]}">${s[1]}</span></td></tr>`;}).join('')}</tbody></table>`).join('');
}
function setDraw(d){
  const it=document.getElementById('set-it'),nt=document.getElementById('set-nt');if(!it||!nt)return;
  it.innerHTML=d.items.map(x=>`<div class="set-r"><div><b>${escH(x.name)}</b><p>${escH(x.d)}${x.changed?`原本是 ${escH(String(x.base))} ${escH(x.unit)}。`:''}</p></div><select aria-label="${escA(x.name)}" data-k="${escA(x.k)}" data-v="${escA(String(x.v))}" onchange="setPut(this)">${x.choices.map(v=>`<option value="${v}"${v===x.v?' selected':''}>${v===0?'不限制':v+' '+escH(x.unit)}</option>`).join('')}</select></div>`).join('');
  nt.innerHTML=d.notices.length?d.notices.map(x=>`<div class="set-r"><div><b>${escH(x.t)}</b><p>${escH(x.b)}</p><small>${escH(x.at)} 張貼，${x.on?'顯示到':'已在'} ${escH(x.until)}${x.on?'':' 結束'}</small></div>${x.on?`<button type="button" class="btn" onclick="setEnd('${jsA(x.id)}',this)">收回</button>`:''}</div>`).join(''):'<p class="sec-none">還沒有張貼過公告。</p>';
}
async function _setApi(u,body){
  const r=await fetch(u,body?{method:'POST',headers:TS_H,body:JSON.stringify(body)}:{cache:'no-store'}),j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.error||(r.status===401?'後台登入已逾時，請重新登入':'暫時無法讀取'));return j;
}
async function setLoad(){try{setDraw(await _setApi('/api/admin/settings'));_setSay('');}catch(e){_setSay(e.message||'暫時無法讀取',1);}}
async function setPut(s){
  s.disabled=true;
  try{setDraw(await _setApi('/api/admin/settings',{k:s.dataset.k,v:+s.value}));_setSay('已變更，馬上生效。');}
  catch(e){s.value=s.dataset.v;s.disabled=false;_setSay(e.message||'沒有存成功',1);}
}
async function setNotice(e){
  e.preventDefault();const f=e.target,b=f.querySelector('button'),g=i=>document.getElementById(i);b.disabled=true;
  try{setDraw(await _setApi('/api/admin/notice',{t:g('set-nt-t').value,b:g('set-nt-b').value,days:+g('set-nt-d').value}));f.reset();_setSay('已張貼，會員下次打開或重新整理時會看到。');}
  catch(x){_setSay(x.message||'沒有張貼成功',1);}finally{b.disabled=false;}
}
async function setEnd(id,b){b.disabled=true;try{setDraw(await _setApi('/api/admin/notice',{act:'end',id}));_setSay('已收回。');}catch(e){b.disabled=false;_setSay(e.message||'沒有收回成功',1);}}
/*owner-only:end*/
